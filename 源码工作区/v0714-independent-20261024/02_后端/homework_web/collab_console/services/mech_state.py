"""机制状态只读读取服务（E 总览数据源）。

读取 OPS_STATUS_DIR（机制 runtime）下的 state/state.json、events、reports，
全部只读；P0 不执行任何写操作。Hermes 结果通过测试任务获取（P1 runner）。
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings


class MechStateError(Exception):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_state_summary() -> dict:
    """读取机制 state.json，返回脱敏摘要；文件缺失时返回空壳。"""
    state_path = Path(settings.OPS_STATUS_DIR) / "state" / "state.json"
    if not state_path.is_file():
        return {"available": False, "reason": "state.json 不存在", "checked_at": _now_iso()}
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise MechStateError(f"state.json 解析失败: {exc}") from exc
    return {
        "available": True,
        "checked_at": _now_iso(),
        "release_id": raw.get("current") or raw.get("release_id") or "",
        "previous_release": raw.get("previous") or raw.get("previous_release") or "",
        "candidate": raw.get("candidate") or "",
        "status": raw.get("status") or "",
        "modules": raw.get("usable") or raw.get("modules") or {},
        "run_counter": raw.get("run_counter"),
        "fail_counts": raw.get("fail_counts") or {},
        "updated_at": raw.get("updated_at") or "",
    }


def list_events(limit: int = 30) -> list[dict]:
    """列出最近事件（events/<event_id>/manifest.json，只读）。"""
    events_dir = Path(settings.OPS_STATUS_DIR) / "events"
    if not events_dir.is_dir():
        return []
    paths = sorted(
        events_dir.glob("*/manifest.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    items = []
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        items.append(
            {
                "event_id": payload.get("event_id") or path.parent.name,
                "status": payload.get("status") or "",
                "module_id": payload.get("module_id") or "",
                "received_at": payload.get("received_at") or "",
                "report": payload.get("report") or "",
            }
        )
    return items


def read_report(report_path: str) -> dict | None:
    """读取机制报告（脱敏展示）；路径必须限定在 OPS_STATUS_DIR/reports 内。"""
    root = Path(settings.OPS_STATUS_DIR) / "reports"
    candidate = (root / report_path).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    try:
        return json.loads(candidate.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def disk_usage() -> str:
    """根分区磁盘占用百分比（只读）。"""
    try:
        import shutil

        total, used, free = shutil.disk_usage("/")
        return f"{used * 100 // total}%"
    except OSError:
        return "未知"
