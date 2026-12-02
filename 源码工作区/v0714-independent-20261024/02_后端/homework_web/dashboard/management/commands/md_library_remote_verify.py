# -*- coding: utf-8 -*-
"""对教师 MD 库的一条条目跑远端分 P 核对，并把结果记进库（SC-41-5）。

教师后台的 approve（``dashboard/md_library.py``）有一道远端核验门：
只有 ``validation["remote_verification"]`` 为 passed、且绑定的内容摘要与
当前条目一致时，才能标记可下发。本命令就是跑那道核对、写那条记录的入口：

* 核对本身复用 ``tools/verify/check_episode_md.py`` 的 ``check_file`` +
  ``RemoteResolver``（--verify-remote 同款逻辑：链接合法性 + 时长偏差 ±2 秒，
  24h 缓存；CI 走固定 fixture，不联网）；
* 结果只写 ``validation["remote_verification"]`` 一个 JSON 字段，不动
  status、不新增模型字段、不跑迁移；
* 核对未通过时：记录照样写（status=failed），命令以退出码 1 结束，
  这样脚本/CI 能区分“核对跑完了但没通过”和“命令本身炸了”。

用法（在 ``02_后端/homework_web`` 下跑）：

    python manage.py md_library_remote_verify 12 --fixture ../../docs/evidence/SC-41/remote-fixture.json
    python manage.py md_library_remote_verify 12 --offline   # 禁止联网，无缓存即报错
    python manage.py md_library_remote_verify 12 --dry-run   # 只打印，不写库

逐集与课程册两种形态都可核：工具无逐集卡时退回课程册卡再核。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from dashboard.md_library import record_remote_verification
from dashboard.models import MarkdownLibraryItem


def _load_check_tool():
    """按文件路径装载 tools/verify/check_episode_md（工具自身会把 03_前端
    插进 sys.path 以便 import learning）。

    不用 import 定位源码树：sys.path 上的 `homework_web` 是内层 settings 包，
    没有 project_layout（2026-12-01 实查）。改为从本文件向上逐级找
    tools/verify/check_episode_md.py。
    """
    tool_path = None
    for base in [Path(__file__).resolve().parent, *Path(__file__).resolve().parents]:
        candidate = base / "tools" / "verify" / "check_episode_md.py"
        if candidate.is_file():
            tool_path = candidate
            break
    if tool_path is None:
        raise CommandError("找不到远端核对工具 tools/verify/check_episode_md.py")
    spec = importlib.util.spec_from_file_location("sc41_check_episode_md", tool_path)
    if spec is None or spec.loader is None:
        raise CommandError(f"无法装载远端核对工具：{tool_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["sc41_check_episode_md"] = module
    spec.loader.exec_module(module)
    return module


class Command(BaseCommand):
    help = "对教师 MD 库条目跑远端分 P 核对（±2s、24h 缓存），结果记进 validation。"

    def add_arguments(self, parser):
        parser.add_argument("item_id", type=int, help="MarkdownLibraryItem 主键")
        parser.add_argument("--fixture", type=Path, default=None,
                            help="离线远端 JSON fixture（CI 用，不联网）")
        parser.add_argument("--offline", action="store_true",
                            help="禁止联网；无缓存/fixture 即判失败")
        parser.add_argument("--cache-dir", type=Path, default=None,
                            help="远端缓存目录（默认 tools/verify/.cache）")
        parser.add_argument("--dry-run", action="store_true", help="只打印，不写库")

    def handle(self, *args, **options):
        try:
            item = MarkdownLibraryItem.objects.get(pk=options["item_id"])
        except MarkdownLibraryItem.DoesNotExist:
            raise CommandError(f"找不到 MD 库条目 #{options['item_id']}")
        tool = _load_check_tool()
        fixture = options["fixture"]
        if fixture is not None and not Path(fixture).is_file():
            raise CommandError(f"fixture 不存在：{fixture}")

        with tempfile.TemporaryDirectory(prefix="md-remote-verify-") as tmp:
            md_path = Path(tmp) / f"item-{item.pk}.md"
            md_path.write_text(item.source_markdown, encoding="utf-8")
            remote = tool.RemoteResolver(
                cache_dir=options["cache_dir"] or tool.DEFAULT_CACHE_DIR,
                fixture=fixture,
                offline=bool(options["offline"]),
            )
            result = tool.check_file(md_path, remote)

        checks = result.get("remote_checks") or []
        remote_errors = [e for e in result.get("errors") or [] if "远端" in e]
        ok_checks = sum(1 for c in checks if c.get("ok"))
        checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        source = "fixture" if fixture else ("offline" if options["offline"] else "live+cache")
        if checks and not remote_errors:
            status = "passed"
        elif not checks:
            status = "failed"
            remote_errors = ["远端核对没有跑出任何分 P 记录（链接无法解析或无视频卡）"] + remote_errors
        else:
            status = "failed"
        summary = {
            "item_id": item.pk,
            "title": item.title,
            "status": status,
            "remote_checks": f"{ok_checks}/{len(checks)}",
            "remote_errors": remote_errors,
            "local_errors": len(result.get("errors") or []) - len(remote_errors),
            "source": source,
            "checked_at": checked_at,
        }
        self.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2))
        if options["dry_run"]:
            # stdout 只留机器可读的 JSON 摘要，人话走 stderr。
            self.stderr.write("预演（--dry-run）：未写库。")
            return
        record_remote_verification(
            item, status=status, errors=remote_errors,
            checked_at=checked_at, source=source, mismatches=len(remote_errors),
        )
        self.stderr.write(
            f"已记录：条目 #{item.pk} 远端核对 {status}（绑定内容摘要 {item.source_sha256[:12]}…）。"
        )
        if status != "passed":
            raise CommandError(
                f"远端核对未通过（{len(remote_errors)} 项），记录已写入，approve 仍会被拦截。"
            )
