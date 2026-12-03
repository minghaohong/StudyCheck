# -*- coding: utf-8 -*-
"""Seed LibraryItem rows from the vetted seed manifest (0.14.0 Phase 1).

Only reuses the existing入库 chain, never writes raw SQL and never writes
"sync to production" logic: the command only writes to the database it is
run against (local test DB first, staging next, production only when
Minghao says so and only by the person he names).

Per package, in order:
  1. read the MD bytes (``--root-map`` may remap a MING root for test runs);
  2. size must be <= 2 MB (``md_library.MAX_BYTES``);
  3. raw-file SHA256 must match the manifest ``file_sha256``;
  4. decode as UTF-8-SIG (exactly like ``library()``) and hash the decoded
     text as UTF-8 -> must match ``library_sha256`` (this is the
     ``MarkdownLibraryItem.source_sha256`` key);
  5. ``md_library.validate_markdown(text)`` must be ok, otherwise the whole
     package is skipped with an error and nothing is inserted;
  6. ``MarkdownLibraryItem.objects.get_or_create(source_sha256=...)``
     (same call as ``library()``) -- SHA dedup, re-runs never duplicate;
  7. remote verification: reuse the existing management command
     ``md_library_remote_verify`` for the item (skipped when a ``passed``
     record is already bound to the same SHA); must pass before continuing;
  8. approve-equivalent flip: same three gates as ``approve()``
     (``validation.ok`` + ``--review-note`` >= 5 chars + remote
     verification ok) -> ``status=APPROVED``;
  9. ``LibraryItem.objects.get_or_create(course_key=...)`` with
     ``status=LISTED`` (``LibraryItem.Status.LISTED``; the landed 0019 uses
     the English code ``listed``, not the Chinese label); re-runs only
     report "already exists" and never modify an existing row (edits go
     through the teacher admin page). The item code comes from
     ``library_claims.next_library_item_id()`` (same as the teacher admin
     page); ``source_md`` takes the instance (``source_md_id`` takes a pk).

``--check-only`` runs steps 1-5 only (no DB writes at all) and is the
mandatory pre-check for every package.

``LibraryItem`` / ``ClaimRecord`` come from migration 0019 (backend line).
If the import fails the command stops with a clear error -- run the
backend migration first. Field names / choice values follow the design
doc section 4.1; if 0019 lands with different spellings, adjust this file
to models.py (do not guess).

Usage (inside ``02_后端/homework_web`` on the machine holding the repo):

    python manage.py seed_library_items --check-only
    python manage.py seed_library_items --review-note "抽查第 1/10/50 卡与题目依据，通过"
    python manage.py seed_library_items --review-note "..." --only codex-pm-4w-w1
    python manage.py seed_library_items --check-only --root-map "D:\\Dev\\StudyCheck\\文件库\\课程资料=/tmp/test-lib"
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path, PureWindowsPath


def _cross_platform_path(s):
    """Build a Path from a possibly-Windows path string.

    On Windows this is just ``Path(s)``. On a Linux test box a MING path
    (``D:\\...``) cannot resolve, so it fails with a clear message asking
    for ``--root-map``; a remapped POSIX prefix plus a Windows remainder
    (``/tmp/lib\\sub\\file.md``) is split on both separators and rejoined.
    """
    if os.name == "nt":
        return Path(s)
    if re.match(r"^[A-Za-z]:", s):
        raise CommandError(
            "Windows 路径 %s 在 Linux 上无法直接解析，请用 --root-map 重映射。" % s)
    parts = [p for p in re.split(r"[\\/]+", s) if p]
    if s.startswith("/") or s.startswith("\\"):
        return Path("/" + "/".join(parts))
    return Path(*parts)

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from dashboard.library_claims import next_library_item_id
from dashboard.md_library import (
    MAX_BYTES,
    remote_verification_ok,
    validate_markdown,
)

MANIFEST_NAME = "library_seed_manifest.json"


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Command(BaseCommand):
    help = "Seed LibraryItem rows from dashboard/library_seed_manifest.json (0.14.0)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--manifest", type=Path, default=None,
            help="Manifest JSON path (default: dashboard/library_seed_manifest.json).")
        parser.add_argument(
            "--check-only", action="store_true",
            help="Only run the per-package pre-checks (steps 1-5); write nothing.")
        parser.add_argument(
            "--review-note", default="",
            help="Content-review note, >= 5 chars (same bar as approve()). Required unless --check-only.")
        parser.add_argument(
            "--only", action="append", default=[],
            help="Only seed these course_keys (repeatable).")
        parser.add_argument(
            "--username", default=None,
            help="User used as created_by / published_by (default: first superuser).")
        parser.add_argument(
            "--root-map", action="append", default=[],
            help="Remap a path prefix OLD=NEW (repeatable; for test runs off MING).")
        parser.add_argument(
            "--fixture", type=Path, default=None,
            help="Passed through to md_library_remote_verify (offline fixture).")
        parser.add_argument(
            "--offline", action="store_true",
            help="Passed through to md_library_remote_verify (no network).")

    def handle(self, *args, **options):
        # LibraryItem / ClaimRecord land with migration 0019 (backend line).
        try:
            from dashboard.models import LibraryItem, MarkdownLibraryItem
        except ImportError as exc:  # pragma: no cover - missing migration
            raise CommandError(
                "LibraryItem 表未建（dashboard.models 导入失败：%s）。"
                "先跑后端 0019 迁移再跑本命令。" % exc)
        from django.contrib.auth import get_user_model

        manifest_path = options["manifest"]
        if manifest_path is None:
            manifest_path = Path(__file__).resolve().parents[2] / MANIFEST_NAME
        if not manifest_path.is_file():
            raise CommandError("清单不存在：%s" % manifest_path)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest.get("items", [])

        check_only = bool(options["check_only"])
        note = str(options["review_note"] or "").strip()
        if not check_only and len(note) < 5:
            raise CommandError("内容复核备注必填（至少 5 个字），请写明抽查的视频卡与题目依据。")
        only = set(options["only"] or [])
        root_maps = []
        for mapping in options["root_map"]:
            if "=" not in mapping:
                raise CommandError("--root-map 须为 OLD=NEW 形式：%s" % mapping)
            old, new = mapping.split("=", 1)
            root_maps.append((old, new))

        user = None
        if not check_only:
            User = get_user_model()
            if options["username"]:
                try:
                    user = User.objects.get(username=options["username"])
                except User.DoesNotExist:
                    raise CommandError("找不到用户：%s" % options["username"])
            else:
                user = User.objects.filter(is_superuser=True).order_by("id").first()
                if user is None:
                    raise CommandError("库里没有超级管理员，请用 --username 指定上架人。")

        summary = {"seeded": [], "existed": [], "skipped": [], "failed": []}

        for entry in entries:
            course_key = entry["course_key"]
            if only and course_key not in only:
                continue
            label = "%s (%s)" % (course_key, entry.get("package", ""))
            if entry.get("seedable") is False:
                # Known validate FAIL, recorded in the manifest with cause.
                # Skipped (not failed): the command re-checks nothing here,
                # the gate is the live validate in _run_package for the rest.
                reason = (entry.get("validate") or {}).get("cause") or "清单标为不可种子"
                self.stdout.write("SKIP %s：%s" % (label, reason))
                summary["skipped"].append({"course_key": course_key, "reason": reason})
                continue
            try:
                md_item = self._run_package(
                    entry, label, manifest_path, root_maps, check_only,
                    note, user, LibraryItem, MarkdownLibraryItem, options,
                )
            except CommandError as exc:
                self.stderr.write("FAIL %s：%s" % (label, exc))
                summary["failed"].append({"course_key": course_key, "reason": str(exc)})
                continue
            if md_item is None:  # check-only pass
                summary["seeded"].append(course_key)
            elif md_item == "existed":
                summary["existed"].append(course_key)
            else:
                summary["seeded"].append(course_key)

        self.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2))
        if summary["failed"]:
            raise CommandError(
                "%d 包失败（%s），其余已处理；失败包未入库，请修好后重跑。" % (
                    len(summary["failed"]),
                    "、".join(f["course_key"] for f in summary["failed"])))

    def _resolve_path(self, entry, root_maps):
        raw = entry["md_path"]
        for old, new in root_maps:
            if raw.startswith(old):
                return _cross_platform_path(new + raw[len(old):])
        return _cross_platform_path(raw)

    def _run_package(self, entry, label, manifest_path, root_maps, check_only,
                     note, user, LibraryItem, MarkdownLibraryItem, options):
        """Returns None (check-only pass), "existed", or the LibraryItem."""
        course_key = entry["course_key"]
        path = self._resolve_path(entry, root_maps)
        if not path.is_file():
            raise CommandError("文件不存在：%s" % path)
        raw = path.read_bytes()
        if len(raw) > MAX_BYTES:
            raise CommandError("文件 %d 字节，超过 2 MB 上限。" % len(raw))
        if entry.get("size_bytes") is not None and len(raw) != entry["size_bytes"]:
            raise CommandError(
                "文件大小 %d 字节，与清单 %s 字节不一致。" % (len(raw), entry["size_bytes"]))
        if _sha256_hex(raw) != entry["file_sha256"]:
            raise CommandError(
                "原始文件 SHA 与清单不一致（实测 %s…，清单 %s…）。"
                % (_sha256_hex(raw)[:12], entry["file_sha256"][:12]))
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise CommandError("文件不是 UTF-8 编码。")
        digest = _sha256_hex(text.encode("utf-8"))
        if digest != entry["library_sha256"]:
            raise CommandError(
                "入库 SHA 与清单不一致（实测 %s…，清单 %s…）；"
                "文件可能带 BOM 或被改过。" % (digest[:12], entry["library_sha256"][:12]))
        check = validate_markdown(text)
        if not check.get("ok"):
            raise CommandError(
                "标准校验未通过：%s" % "；".join(check.get("problems", [])[:5]))
        if check_only:
            self.stdout.write(
                "OK %s：%s，%d 字节，校验 %s %d 卡，SHA %s…"
                % (label, path, len(raw), check.get("format"),
                   check.get("cards", 0), digest[:12]))
            return None

        # Steps 6-9 touch the database (the DB this command runs against).
        filename = Path(entry["md_path"]).name
        title = str(entry["title"] or "").strip()[:160] or Path(filename).stem[:160]
        md_item, created = MarkdownLibraryItem.objects.get_or_create(
            source_sha256=digest,
            defaults={
                "title": title,
                "source_filename": filename[:255],
                "source_markdown": text,
                "validation": check,
                "created_by": user,
            },
        )
        self.stdout.write(
            "%s MD 库行 #%s《%s》（%s）"
            % ("新建" if created else "已有", md_item.pk, md_item.title,
               "新行" if created else "SHA 去重命中"))

        # Step 7: remote verification (existing command), unless a passed
        # record is already bound to this exact SHA.
        remote_ok, remote_why = remote_verification_ok(md_item)
        if not remote_ok:
            self.stdout.write("远端核对：%s，开始跑 md_library_remote_verify…" % remote_why)
            kwargs = {}
            if options.get("fixture"):
                kwargs["fixture"] = options["fixture"]
            if options.get("offline"):
                kwargs["offline"] = True
            try:
                call_command("md_library_remote_verify", md_item.pk, **kwargs)
            except CommandError as exc:
                raise CommandError("远端核对未通过：%s" % exc)
            # call_command runs against its own freshly fetched instance, so
            # this md_item still holds the pre-check validation in memory;
            # refresh it or the re-check below always sees "not checked".
            md_item.refresh_from_db()
            remote_ok, remote_why = remote_verification_ok(md_item)
            if not remote_ok:
                raise CommandError("远端核对仍未通过：%s" % remote_why)

        # Step 8: approve-equivalent flip (same three gates as approve()).
        if not md_item.validation.get("ok"):
            raise CommandError("标准校验未通过，不能标记可下发。")
        if md_item.status != MarkdownLibraryItem.Status.APPROVED:
            md_item.status = MarkdownLibraryItem.Status.APPROVED
            md_item.review_note = note
            md_item.save(update_fields=["status", "review_note"])
            self.stdout.write("已标记可下发：MD 库行 #%s" % md_item.pk)

        # Step 9: LibraryItem (idempotent; never modify an existing row).
        existing = LibraryItem.objects.filter(course_key=course_key).first()
        if existing is not None:
            self.stdout.write("已存在：%s（LibraryItem #%s），不改已有条目。" % (
                course_key, existing.pk))
            return "existed"
        item = LibraryItem.objects.create(
            library_item_id=next_library_item_id(),
            source_md=md_item,
            title=title,
            course_key=course_key,
            episode_count=int(entry["episode_count"]),
            estimated_hours=entry.get("estimated_hours") or 0,
            difficulty=entry.get("difficulty") or "未分档",
            audience_text=entry.get("audience_text") or "",
            defense_note=entry.get("defense_note") or "",
            default_days=int(entry.get("default_days") or 14),
            fixed_deadline=entry.get("fixed_deadline"),
            max_active_claims=int(entry.get("max_active_claims") or 3),
            visibility_school=entry.get("visibility_school") or "",
            visibility_groups=entry.get("visibility_groups") or "",
            status=LibraryItem.Status.LISTED,
            published_by=user,
            published_at=timezone.now(),
        )
        self.stdout.write("已上架：%s（LibraryItem #%s，源 MD 行 #%s）" % (
            course_key, item.pk, md_item.pk))
        return item
