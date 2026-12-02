"""把发布机制的脱敏事件、报告与版本摘要同步到 E 独立数据库。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.utils import timezone as tz
from django.utils.dateparse import parse_datetime

from ..models import ModuleVersionSummary, SubmissionRecord, TestReportLink


def _aware_datetime(value: object, fallback_timestamp: float) -> datetime:
    parsed = parse_datetime(str(value or ""))
    if parsed is None:
        parsed = datetime.fromtimestamp(fallback_timestamp, timezone.utc)
    if tz.is_naive(parsed):
        parsed = tz.make_aware(parsed, timezone.utc)
    return parsed


def _latest_event_report(root: Path, event_id: str) -> tuple[Path | None, dict | None]:
    found: list[tuple[float, Path, dict]] = []
    for path in (root / "reports").glob("run-*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("event_id") == event_id:
                found.append((path.stat().st_mtime, path, payload))
        except (OSError, json.JSONDecodeError):
            continue
    if not found:
        return None, None
    _mtime, path, payload = max(found, key=lambda item: item[0])
    return path, payload


def sync_mechanism_records() -> dict[str, int]:
    """幂等同步，不读取 module.zip，不修改机制目录。"""
    root = Path(settings.OPS_STATUS_DIR).resolve()
    report_count = version_count = 0
    submission_ids: set[str] = set()
    release_events: dict[str, tuple[SubmissionRecord, dict, Path]] = {}

    # 上传包可能在进入 events/ 前就被格式或安全校验拒绝。先同步投递区
    # metadata，确保 E 后台能看到“已收到/早期拒绝”及具体原因。
    for metadata_path in sorted((root / "incoming" / "collaboration").glob("*/metadata.json")):
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        submission_id = str(metadata.get("submission_id") or metadata_path.parent.name)
        if not submission_id:
            continue
        received_at = _aware_datetime(
            metadata.get("received_at"), metadata_path.stat().st_mtime
        )
        record, _created = SubmissionRecord.objects.update_or_create(
            submission_id=submission_id,
            defaults={
                "module_id": str(metadata.get("module_id") or ""),
                "author": str(metadata.get("uploader_name") or metadata.get("account") or ""),
                "archive_sha256": str(metadata.get("sha256") or ""),
                "original_filename": str(metadata.get("original_filename") or ""),
                "size_bytes": int(metadata.get("size_bytes") or 0),
                "received_at": received_at,
                "status": str(metadata.get("status") or "RECEIVED"),
                "base_release": "",
                "changed_paths": "[]",
                "report_path": "",
            },
        )
        submission_ids.add(submission_id)
        reason = str(metadata.get("reason") or "").strip()
        if reason:
            TestReportLink.objects.update_or_create(
                submission=record,
                report_id=f"intake-{submission_id}",
                defaults={
                    "gate_result": str(metadata.get("status") or "REJECTED"),
                    "summary": reason,
                    "report_path": "",
                },
            )
            report_count += 1

    for manifest_path in sorted((root / "events").glob("*/manifest.json")):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        event_id = str(manifest.get("event_id") or manifest_path.parent.name)
        received_at = _aware_datetime(
            manifest.get("created_at") or manifest.get("received_at"), manifest_path.stat().st_mtime
        )
        report_path, report = _latest_event_report(root, event_id)
        existing = SubmissionRecord.objects.filter(submission_id=event_id).first()
        record, _created = SubmissionRecord.objects.update_or_create(
            submission_id=event_id,
            defaults={
                "module_id": str(manifest.get("module_id") or ""),
                "author": str(manifest.get("author") or ""),
                "archive_sha256": str(manifest.get("archive_sha256") or ""),
                "original_filename": existing.original_filename if existing else "",
                "size_bytes": existing.size_bytes if existing else 0,
                "received_at": received_at,
                "status": str(manifest.get("status") or ""),
                "base_release": str(manifest.get("base_release") or ""),
                "changed_paths": json.dumps(manifest.get("changed_paths") or [], ensure_ascii=False),
                "report_path": report_path.name if report_path else "",
            },
        )
        submission_ids.add(event_id)
        release_id = str(manifest.get("release_id") or "")
        if release_id:
            release_events[release_id] = (record, manifest, manifest_path)
        if report_path and report:
            TestReportLink.objects.update_or_create(
                submission=record,
                report_id=str(report.get("run_id") or report_path.stem),
                defaults={
                    "gate_result": str(report.get("result") or ""),
                    "summary": str(report.get("exit_message") or report.get("result") or ""),
                    "report_path": report_path.name,
                },
            )
            report_count += 1

    state_path = root / "state" / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}
    current = str(state.get("current") or "")
    previous = str(state.get("previous") or "")
    for module_id, versions in (state.get("usable") or {}).items():
        for release_id in versions if isinstance(versions, list) else []:
            linked = release_events.get(str(release_id))
            submission = linked[0] if linked else None
            manifest = linked[1] if linked else {}
            manifest_path = linked[2] if linked else state_path
            status = "STABLE" if release_id == current else "ROLLBACK" if release_id == previous else "USABLE"
            ModuleVersionSummary.objects.update_or_create(
                module_id=str(module_id),
                version=str(release_id),
                defaults={
                    "submission": submission,
                    "status": status,
                    "published_at": _aware_datetime(
                        manifest.get("created_at"), manifest_path.stat().st_mtime
                    ),
                },
            )
            version_count += 1
    return {"events": len(submission_ids), "reports": report_count, "versions": version_count}
