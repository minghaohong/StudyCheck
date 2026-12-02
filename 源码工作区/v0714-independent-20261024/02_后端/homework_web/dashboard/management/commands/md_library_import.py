# -*- coding: utf-8 -*-
"""把一批标准 MD 批量收进教师 MD 库（结构校验 → 入库 → 可选内容复核）。

设计约束（和后台页面完全一致，不另立规矩）：

* 走同一个 ``validate_markdown``，逐集与课程册两种形态都认；
* ``source_sha256`` 与后台入库口径一致：**去 BOM 后** ``text.encode("utf-8")``；
* 内容摘要唯一，重复上传自动跳过，不会造出重复条目；
* 默认 **只打印不写库**，加 ``--apply`` 才真的入库；
* 只入到"结构已验证"，加 ``--approve-note`` 才标记"可下发"；
* **不发布**：发给哪个学校/哪些学生属于教学决策，留给教师页面点。

用法：

    python manage.py md_library_import ./待上传后台库/最终入库_8份
    python manage.py md_library_import ./待上传后台库/最终入库_8份 --apply
    python manage.py md_library_import ./x --apply --approve-note "结构抽检通过，题目依据已核对"
    python manage.py md_library_import ./x --apply --title-from-filename

``--approve-note`` 少于 5 个字会被拒（和页面上的必填规则一致）。
``--exclude`` 默认跳过 ``00_*`` 之类的清单/说明文件，避免把说明文档当作业 MD 校验。
``--approve-existing`` 用于补复核：把库里"结构已验证"的同摘要条目标成可下发。
"""

from __future__ import annotations

import fnmatch
import hashlib
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from dashboard.md_library import validate_markdown
from dashboard.models import MarkdownLibraryItem

MIN_NOTE = 5


def read_markdown(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pick_title(text: str, path: Path) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            title = stripped[2:].strip()
            if title:
                return title[:160]
    return path.stem[:160]


class Command(BaseCommand):
    help = "批量把标准 MD 收入教师 MD 库（默认只打印，--apply 才写库；不发布）。"

    def add_arguments(self, parser):
        parser.add_argument("paths", nargs="+", help="MD 文件或目录（目录递归）")
        parser.add_argument("--apply", action="store_true", help="真的写库；不加只打印")
        parser.add_argument("--approve-note", default="", help="内容复核备注；给了就把条目标为可下发")
        parser.add_argument("--author", default="", help="入库人用户名；默认取第一个教师账号")
        parser.add_argument("--out", default="", help="把结果写成 Markdown 清单")
        parser.add_argument(
            "--exclude", default="00_*,上传清单.md",
            help="按文件名通配排除（逗号分隔），默认排除清单/说明类文件",
        )
        parser.add_argument(
            "--title-from-filename", action="store_true",
            help="用文件名（去扩展名）当资料名，而不是文件内的 H1 标题",
        )
        parser.add_argument(
            "--approve-existing", action="store_true",
            help="配合 --approve-note：把库里已有的同摘要条目也标为可下发",
        )

    def handle(self, *args, **options):
        note = str(options["approve_note"] or "").strip()
        if note and len(note) < MIN_NOTE:
            raise CommandError(f"内容复核备注至少 {MIN_NOTE} 个字（当前 {len(note)} 个）。")

        files: list[Path] = []
        for raw in options["paths"]:
            p = Path(raw)
            if p.is_dir():
                files.extend(sorted(p.rglob("*.md")))
            elif p.is_file():
                files.append(p)
            else:
                self.stderr.write(f"跳过：路径不存在 {p}")
        patterns = [x.strip() for x in str(options["exclude"] or "").split(",") if x.strip()]
        excluded = [p for p in files if any(fnmatch.fnmatch(p.name, pat) for pat in patterns)]
        files = [p for p in files if p.suffix.lower() == ".md" and p not in excluded]
        for p in excluded:
            self.stdout.write(f"按 --exclude 跳过：{p.name}")
        if not files:
            raise CommandError("没有找到 .md 文件。")

        author = self._resolve_author(options["author"])
        apply = bool(options["apply"])
        use_filename = bool(options["title_from_filename"])
        approve_existing = bool(options["approve_existing"])

        rows = []
        created = skipped_dup = rejected = 0
        for path in files:
            try:
                text = read_markdown(path)
            except (OSError, UnicodeDecodeError) as exc:
                # 一份坏文件不该让整批失败：记下来继续跑，最后在汇总里如实计数。
                rows.append({
                    "file": path.name, "title": path.stem[:160], "sha": "",
                    "format": None, "cards": None, "videos": None, "ok": False,
                    "action": "读取失败",
                    "problems": [f"{type(exc).__name__}: {exc}"[:200]],
                })
                rejected += 1
                continue
            sha = digest(text)
            result = validate_markdown(text)
            row = {
                "file": path.name,
                "title": (path.stem if use_filename else pick_title(text, path))[:160],
                "sha": sha,
                "format": result.get("format"),
                "cards": result.get("cards"),
                "videos": result.get("videos"),
                "ok": bool(result.get("ok")),
                "action": "",
                "problems": result.get("problems") or [],
            }
            # 同一 H1 出现在多份资料里时补上文件名，避免库中两条同名分不清。
            if not use_filename:
                clash = (
                    MarkdownLibraryItem.objects.filter(title=row["title"]).exclude(source_sha256=sha).exists()
                    or any(r["title"] == row["title"] and r["sha"] != sha for r in rows)
                )
                if clash:
                    row["title"] = f"{row['title']}（{path.stem}）"[:160]
            existing = MarkdownLibraryItem.objects.filter(source_sha256=sha).first()
            if existing:
                if apply and note and approve_existing and existing.status != MarkdownLibraryItem.Status.APPROVED:
                    existing.status = MarkdownLibraryItem.Status.APPROVED
                    existing.review_note = note
                    existing.save(update_fields=["status", "review_note"])
                    row["action"] = f"已有 #{existing.pk} 补标可下发"
                else:
                    row["action"] = f"跳过：库中已有（#{existing.pk} {existing.get_status_display()}）"
                skipped_dup += 1
                rows.append(row)
                continue
            if not result.get("ok"):
                row["action"] = "未通过结构校验"
                rejected += 1
                rows.append(row)
                continue
            if not apply:
                row["action"] = "将入库" + ("（并标记可下发）" if note else "")
                rows.append(row)
                continue
            item = MarkdownLibraryItem.objects.create(
                title=row["title"],
                source_filename=path.name[:255],
                source_sha256=sha,
                source_markdown=text,
                validation=result,
                status=(MarkdownLibraryItem.Status.APPROVED if note else MarkdownLibraryItem.Status.VALIDATED),
                review_note=note,
                created_by=author,
            )
            row["action"] = f"已入库 #{item.pk}" + ("（可下发）" if note else "")
            created += 1
            rows.append(row)

        self._print_table(rows)
        mode = "已写入" if apply else "预演（未写库，加 --apply 生效）"
        self.stdout.write("")
        self.stdout.write(
            f"{mode}：扫描 {len(rows)} 份 · 新增 {created} · 跳过重复 {skipped_dup} · 结构未过 {rejected}"
        )
        if options["out"]:
            self._write_report(Path(options["out"]), rows, mode)

    def _resolve_author(self, username: str):
        users = get_user_model().objects
        if username:
            user = users.filter(username=username).first()
            if not user:
                raise CommandError(f"找不到用户 {username}")
            return user
        from accounts.models import Profile
        teacher = (
            users.filter(profile__role=Profile.Role.TEACHER).order_by("id").first()
            or users.filter(is_staff=True).order_by("id").first()
            or users.order_by("id").first()
        )
        if not teacher:
            raise CommandError("库里还没有任何用户，无法确定入库人（可用 --author 指定）。")
        return teacher

    def _print_table(self, rows):
        self.stdout.write(f"{'结果':<34}{'形态':<15}{'卡':>5}{'视频':>6}  文件")
        self.stdout.write("-" * 108)
        for r in rows:
            cards = r["cards"] if r["cards"] is not None else "-"
            videos = r["videos"] if r["videos"] is not None else "-"
            self.stdout.write(
                f"{str(r['action'])[:32]:<34}{(r['format'] or '-'):<15}{cards:>5}{videos:>6}  {r['file']}"
            )
            for problem in r["problems"][:2]:
                self.stdout.write(f"      ! {str(problem)[:100]}")

    def _write_report(self, out: Path, rows, mode: str):
        lines = [
            "# MD 库批量入库清单",
            "",
            f"- 执行模式：{mode}",
            f"- 份数：{len(rows)}",
            "",
            "| 结果 | 形态 | 卡 | 视频 | 文件 | 内容摘要 |",
            "|---|---|---|---|---|---|",
        ]
        for r in rows:
            lines.append(
                f"| {r['action']} | {r['format'] or '-'} | {r['cards'] or '-'} | {r['videos'] or '-'} | "
                f"{r['file']} | `{str(r['sha'])[:12]}` |"
            )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.stdout.write(f"清单已写入 {out}")
