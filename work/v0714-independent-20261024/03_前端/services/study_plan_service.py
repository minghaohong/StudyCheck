"""学生端学习计划：从云端拉取已发布的排期，落到本地缓存并给界面用。

和补时、课表一样，网络只在这一层；界面不直接连服务端。
云端只返回教师**已发布**的方案项，草稿对学生不可见。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from services.http_compat import urlopen as compat_urlopen
from services import cloud_identity
from storage import path_context
from workflows import runtime_context


class PlanSyncError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _cache_path() -> Path:
    return path_context.DATA_DIR / "study_plan.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _context() -> dict[str, Any]:
    from services import resubmit_gate

    return resubmit_gate.current_context()


def load_cache() -> dict[str, Any]:
    try:
        payload = json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    items = payload.get("items")
    batches = payload.get("batches")
    batch_ids = payload.get("batch_ids")
    return {
        "synced_at": payload.get("synced_at") or "",
        "items": items if isinstance(items, list) else [],
        "batches": batches if isinstance(batches, list) else [],
        "batch_ids": batch_ids if isinstance(batch_ids, list) else [],
    }


def _save_cache(items: list[dict[str, Any]], batches: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    batches = batches or []
    payload = {
        "synced_at": _now_iso(),
        "items": items,
        "batches": batches,
        "batch_ids": [str(item.get("batch_id") or "") for item in batches],
    }
    temporary = path.with_name(path.name + f".{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    for attempt in range(6):
        try:
            os.replace(temporary, path)
            break
        except PermissionError:
            # Windows 上另一个线程偶尔仍持有目标文件；短暂重试比直接失败更安全。
            if attempt == 5:
                raise
            time.sleep(0.02 * (attempt + 1))
    return payload


def _post(
    payload: dict[str, Any],
    *,
    allow_missing_code: bool = False,
    self_heal_attempted: bool = False,
) -> dict[str, Any]:
    context = _context()
    name = str(context.get("student_name") or "").strip()
    school = str(context.get("school_name") or "").strip()
    code = str(context.get("recovery_code") or "").strip()
    # allow_missing_code 只用于「云端说没有这个人的档案」之后的自愈重建：
    # 那次请求就是首次建档，本来就不该带恢复码。
    if not name or not school or (not code and not allow_missing_code):
        raise PlanSyncError("IDENTITY_REQUIRED", "请先在首页完成学校、姓名和云端身份同步。")
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        raise PlanSyncError("CLOUD_NOT_CONFIGURED", "尚未配置学习平台云端地址。")
    token = config.backend_api_token.strip()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers.update({"Authorization": f"Bearer {token}", "X-Homework-Token": token})
    request = urllib.request.Request(
        config.backend_base_url.rstrip("/") + "/api/study-plan",
        data=json.dumps({
            **payload, "student_name": name, "school_name": school, "recovery_code": code,
        }, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    try:
        with compat_urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            error = json.loads(exc.read().decode("utf-8"))
        except (ValueError, OSError):
            error = {}
        # 身份自愈：云端说「没有这个姓名+学校的档案」时清码重建并重试一次。
        # 云端对这个错误返回的是 400（不是 403），所以必须按 error_code 判断。
        if (
            not self_heal_attempted
            and cloud_identity.is_identity_not_found(cloud_identity.error_code_of(error))
        ):
            # 只自愈一次：云端若在「无码建档」时仍回同一个错误码，再递归下去会死循环。
            cloud_identity.forget_recovery_code()
            return _post(
                cloud_identity.without_recovery_code(payload),
                allow_missing_code=True,
                self_heal_attempted=True,
            )
        if exc.code in (404, 501):
            raise PlanSyncError("CLOUD_UNSUPPORTED", "老师的后台还没开通学习计划，请联系老师。") from exc
        if exc.code in (401, 403):
            # 云端说「没有这个人的档案」→ 清掉本地恢复码按首次建档重试一次
            # （否则学生会卡在「重同步也是同一个被拒的码」的死循环里）。
            raise PlanSyncError(
                "CLOUD_AUTH_REQUIRED",
                cloud_identity.guidance_for(cloud_identity.error_code_of(error)),
            ) from exc
        raise PlanSyncError(str(error.get("error_code") or "CLOUD_ERROR"),
                            str(error.get("message") or f"学习计划获取失败（HTTP {exc.code}）。")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PlanSyncError("CLOUD_OFFLINE", "暂时连不上云端，先显示上次同步的计划。") from exc
    if not isinstance(result, dict) or not result.get("ok"):
        raise PlanSyncError("CLOUD_RESPONSE_INVALID", "云端学习计划返回格式无效。")
    # 首次建档时云端会把恢复码随响应带回，立刻存好，否则下一次请求就被 403 挡住。
    if result.get("recovery_code"):
        try:
            from services import resubmit_gate
            resubmit_gate.remember_recovery_code(str(result.get("recovery_code")))
        except Exception:
            pass
    return result


def sync() -> dict[str, Any]:
    """拉取已发布计划并写本地缓存；离线时保留旧缓存。

    同时比对「上次见过的方案」，把新发布的方案单独返回，界面才能提示
    「老师发布了新计划」——而不是让学生自己发现清单变了。
    """
    result = _post({"action": "fetch"})
    items = [item for item in (result.get("items") or []) if isinstance(item, dict)]
    batches = [item for item in (result.get("batches") or []) if isinstance(item, dict)]
    known = set(load_cache()["batch_ids"])
    new_batches = [batch for batch in batches if str(batch.get("batch_id") or "") not in known]
    cached = _save_cache(items, batches)
    return {
        "ok": True,
        "items": items,
        "synced_at": cached["synced_at"],
        "days": result.get("days") or [],
        "batches": batches,
        "new_batches": new_batches,
    }


def today(today_text: str = "") -> dict[str, Any]:
    """今日计划：只读本地缓存，不联网（打开首页不应被网络卡住）。"""
    target = today_text or time.strftime("%Y-%m-%d")
    items = [item for item in load_cache()["items"] if str(item.get("date") or "") == target]
    items.sort(key=lambda item: str(item.get("start") or ""))
    return {
        "date": target,
        "items": items,
        "minutes": sum(int(item.get("minutes") or 0) for item in items),
        "done": sum(1 for item in items if item.get("status") == "done"),
    }


def upcoming(days: int = 7, start: str = "") -> list[dict[str, Any]]:
    """按天汇总未来若干天，给「本周计划」用。"""
    begin = start or time.strftime("%Y-%m-%d")
    try:
        start_date = date.fromisoformat(begin)
    except ValueError:
        start_date = date.today()
    wanted = {(start_date.toordinal() + offset) for offset in range(max(1, min(30, int(days))))}
    buckets: dict[str, dict[str, Any]] = {}
    for item in load_cache()["items"]:
        text = str(item.get("date") or "")
        try:
            current = date.fromisoformat(text)
        except ValueError:
            continue
        if current.toordinal() not in wanted:
            continue
        bucket = buckets.setdefault(text, {"date": text, "minutes": 0, "items": []})
        bucket["minutes"] += int(item.get("minutes") or 0)
        bucket["items"].append(item)
    for bucket in buckets.values():
        bucket["items"].sort(key=lambda item: str(item.get("start") or ""))
    return [buckets[key] for key in sorted(buckets)]


def mark_item(item_id: str, status: str) -> dict[str, Any]:
    """回写某一项的完成状态；云端失败则本地不改，避免界面说谎。"""
    if status not in {"planned", "done", "missed", "skipped"}:
        raise PlanSyncError("INVALID_STATUS", "计划状态无效。")
    _post({"action": "item-status", "item_id": str(item_id), "status": status})
    items = load_cache()["items"]
    for item in items:
        if str(item.get("item_id") or "") == str(item_id):
            item["status"] = status
    _save_cache(items)
    return {"ok": True, "item_id": item_id, "status": status}


def summary() -> dict[str, Any]:
    cache = load_cache()
    items = cache["items"]
    return {
        "synced_at": cache["synced_at"],
        "batch_count": len(cache["batches"]),
        "item_count": len(items),
        "done": sum(1 for item in items if item.get("status") == "done"),
        "minutes": sum(int(item.get("minutes") or 0) for item in items),
        "has_plan": bool(items),
    }


# --------------------------------------------------------------------------- #
# 报备与周日补课
#
# 这两个动作都会**改云端计划**，所以必须联网成功才算数：
# 本地假装成功会让界面显示「已报备」，而云端那天的任务还挂着，
# 学生以为系统会帮他挪，结果欠了一整周。
# --------------------------------------------------------------------------- #

def report_absence(dates: list[str], reason: str = "") -> dict[str, Any]:
    """报备若干天不在校。不需要审批，云端收到就重排。"""
    cleaned = [str(item).strip() for item in (dates or []) if str(item).strip()]
    if not cleaned:
        raise PlanSyncError("EMPTY_DATES", "请至少选择一天。")
    result = _post({"action": "report-absence", "dates": cleaned, "reason": str(reason or "")[:200]})
    items = [item for item in (result.get("items") or []) if isinstance(item, dict)]
    cached = _save_cache(items, load_cache()["batches"])
    return {
        "ok": True,
        "dates": result.get("dates") or cleaned,
        "moved": int(result.get("moved") or 0),
        "unscheduled": result.get("unscheduled") or [],
        "notes": result.get("notes") or [],
        "absences": result.get("absences") or [],
        "synced_at": cached["synced_at"],
    }


def absences() -> list[dict[str, Any]]:
    """该学生的报备记录（云端为准，本地不缓存：报备是低频操作，不必为它做离线）。"""
    result = _post({"action": "absences"})
    return [item for item in (result.get("absences") or []) if isinstance(item, dict)]


def fill_sunday(date: str, item_ids: list[str] | None = None) -> dict[str, Any]:
    """用周日补没做完的内容。只允许周日，且只动未完成的项。"""
    payload: dict[str, Any] = {"action": "fill-sunday", "date": str(date or "").strip()}
    if item_ids:
        payload["item_ids"] = [str(item) for item in item_ids]
    result = _post(payload)
    items = [item for item in (result.get("items") or []) if isinstance(item, dict)]
    cached = _save_cache(items, load_cache()["batches"])
    return {
        "ok": True,
        "moved": int(result.get("moved") or 0),
        "unscheduled": result.get("unscheduled") or [],
        "reason": str(result.get("reason") or ""),
        "date": str(result.get("date") or date or ""),
        "synced_at": cached["synced_at"],
    }
