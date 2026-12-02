"""客户端事件 sink：事件/反馈入本地队列，联网后批量补传。

设计约束（R3 / T-C1C2C3）：

- 上报绝不影响学生：先入本地队列，失败/断网/限速一律保留，下次启动 ``flush()`` 补传。
- ``correlation_id`` 是事件与反馈工单的顶层串联字段，每条都生成。
- 批量按 ``BATCH_SIZE``（≤50）切片，服务端 ``TELEMETRY_MAX_BATCH_EVENTS=50``。
- 429/5xx/网络异常保留待发送；400/401 等永久失败丢弃，避免毒化队列。
- 访问令牌只从配置读取，绝不写进代码、日志或上报包；反馈包只带白名单定位字段。
- ``STUDYCHECK_TELEMETRY_ENABLED=0`` 或 ``set_enabled(False)`` 可彻底关闭：零采集、零请求。
  持久化开关 ``set_enabled_persisted()`` / ``is_enabled_persisted()`` 落在 user_data；
  优先级：环境变量 > 持久化开关 > 运行时开关。
- ``start_periodic_flush()`` / ``stop_periodic_flush()``：daemon 线程 5 分钟定时补报，
  单进程只允许一个定时器，失败静默，状态见 ``periodic_flush_status()``。
- ``start_connectivity_watch()`` / ``stop_connectivity_watch()``：daemon 线程每 10 秒探一次
  后端是否可达，离线→在线跳变时立即 ``flush()`` 一次（SC-13-1 B1），状态见
  ``connectivity_watch_status()``。
- 反馈包打包见 ``services.feedback_bundle``（最近 3 份日志 + update_state.json + 环境摘要）。

契约：`docs/contracts/client_event.md` §3/§5/§6/§9。
"""
from __future__ import annotations

import json
import logging
import os
import platform
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

try:
    from storage import path_context
except Exception:  # 独立脚本场景
    path_context = None  # type: ignore

try:
    from storage import config_store
except Exception:  # 独立脚本场景
    config_store = None  # type: ignore

PENDING_FILENAME = "telemetry_pending.json"
MAX_PENDING = 500
BATCH_SIZE = 50
HTTP_TIMEOUT = 10.0

EVENT_TYPES = ("log", "crash", "video_error")
# SC-14 学习事件类型（与服务端 telemetry.models.LEARNING_EVENT_TYPES 同步）。
LEARNING_EVENT_TYPES = (
    "learning_heartbeat",
    "video_start",
    "video_end",
    "submit",
    "page_stay",
    "paste",
)
FEEDBACK_CATEGORIES = (
    "video_playback",
    "download",
    "ai_check",
    "submission",
    "login_sync",
    "ui_display",
    "performance",
    "other",
)

# 反馈 context 白名单（契约 §5）：只带定位信息，不带任何作答/评分/凭据内容。
_CONTEXT_WHITELIST = (
    "app_version",
    "assignment_id",
    "p",
    "bvid",
    "correlation_id",
    "recent_logs",
    "current_page",
)

# 字符串脱敏：访问凭据、隐藏评分块标记、答案段落。
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization\s*:\s*)(?:bearer\s+)?[^\s]+"), r"\1[已隐藏]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1[已隐藏]"),
    (
        re.compile(
            r"(?i)(['\"]?(?:token|api[_-]?key|secret|password)['\"]?\s*[:=]\s*['\"]?)"
            r"[A-Za-z0-9._~+/=-]{4,}"
        ),
        r"\1[已隐藏]",
    ),
    (re.compile(r"(?i)([?&](?:token|api_key)=)[^&\s]+"), r"\1[已隐藏]"),
    (re.compile(r"STUDYCHECK_EVAL_V1[\s\S]*"), "[已隐藏评分块]"),
    (re.compile(r"STUDYCHECK_MD_SPEC[\s\S]*"), "[已隐藏评分块]"),
    (re.compile(r"(参考答案|隐藏评分|作答正文)\s*[:：][\s\S]*"), r"\1：[已隐藏]"),
)

_ENABLED = True

# 持久化开关落点：user_data/data/telemetry_config.json（经 path_context 解析，
# 测试用 STUDYCHECK_USER_DATA_DIR 覆盖，不硬编码绝对路径）。
_PERSISTED_CONFIG_FILENAME = "telemetry_config.json"


def _persisted_config_path() -> Path:
    return _data_dir() / _PERSISTED_CONFIG_FILENAME


def is_enabled_persisted() -> bool | None:
    """读持久化开关：True/False；无文件、损坏或未设置返回 None。"""
    try:
        raw = json.loads(_persisted_config_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("telemetry_enabled"), bool):
            return bool(raw["telemetry_enabled"])
    except Exception:
        pass
    return None


def set_enabled_persisted(value: bool) -> bool:
    """写持久化开关；落盘失败返回 False（不抛错、不影响学生）。"""
    path = _persisted_config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"telemetry_enabled": bool(value)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return True
    except Exception:
        return False


def is_enabled() -> bool:
    """遥测开关：环境变量 > 持久化开关 > 运行时开关（默认开启）。"""
    value = os.environ.get("STUDYCHECK_TELEMETRY_ENABLED", "").strip().lower()
    if value in {"0", "false", "no", "off", "disabled"}:
        return False
    if value in {"1", "true", "yes", "on", "enabled"}:
        return True
    persisted = is_enabled_persisted()
    if persisted is not None:
        return persisted
    return bool(_ENABLED)


def set_enabled(value: bool) -> None:
    """运行时切换（测试/学生隐私设置用）；仍受环境变量覆盖。"""
    global _ENABLED
    _ENABLED = bool(value)


def redact(text: Any) -> str:
    """把一段文本里的凭据 / 答案 / 隐藏评分块替换成占位符。"""
    result = str(text if text is not None else "")
    for pattern, replacement in _REDACTIONS:
        result = pattern.sub(replacement, result)
    return result


def _data_dir() -> Path:
    if path_context is not None:
        return Path(path_context.DATA_DIR)
    override = os.environ.get("STUDYCHECK_USER_DATA_DIR", "").strip()
    return Path(override) if override else Path("user_data").resolve(strict=False)


def _log_dir() -> Path:
    if path_context is not None:
        return Path(path_context.LOGS_DIR)
    return _data_dir() / "logs"


def _app_config() -> Any:
    if config_store is None or path_context is None:
        return None
    try:
        return config_store.load_config(
            path_context.CONFIG_PATH,
            path_context.CLIENT_CONFIG_PATH,
            path_context.SYSTEM_CONFIG_PATH,
        )
    except Exception:
        return None


def _backend_base_url() -> str:
    cfg = _app_config()
    if cfg is None:
        return ""
    return str(getattr(cfg, "backend_base_url", "") or "").rstrip("/")


def _api_token() -> str:
    """访问令牌只从配置读，调用方只把它塞进请求头，绝不进 payload/日志。"""
    cfg = _app_config()
    return str(getattr(cfg, "backend_api_token", "") or "") if cfg is not None else ""


def _app_version() -> str:
    if config_store is not None:
        return str(getattr(config_store, "APP_VERSION", "") or "")
    return ""


def machine_id() -> str:
    """匿名机器 ID：本地 uuid4 落盘，清数据即失效，非硬件指纹。"""
    target = _data_dir() / "machine_id.txt"
    try:
        if target.exists():
            value = target.read_text(encoding="utf-8").strip()
            if value:
                return value
        value = uuid.uuid4().hex
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")
        return value
    except Exception:
        return ""


def _pending_path() -> Path:
    return _data_dir() / PENDING_FILENAME


# pending 队列文件（telemetry_pending.json）的读写互斥锁：enqueue() 的读-改-写
# 与 flush() 的快照/回写都走这把锁；网络 POST 在锁外，不阻塞入队。
_PENDING_LOCK = threading.Lock()


def _load_pending() -> list[dict[str, Any]]:
    path = _pending_path()
    try:
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_pending(items: list[dict[str, Any]]) -> None:
    path = _pending_path()
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def enqueue(item: dict[str, Any], *, dedup: bool = True) -> bool:
    """把一条事件/反馈放进 pending 队列（本地先存，联网后补传）。

    同 ``dedup_key`` 的未发送事件只留一条，避免重发放大。返回是否真的入队。

    读-改-写在 ``_PENDING_LOCK`` 内，与 flush() 的快照/回写互斥。
    """
    with _PENDING_LOCK:
        items = _load_pending()
        key = str(item.get("dedup_key") or "")
        if dedup and key and any(str(x.get("dedup_key") or "") == key for x in items):
            return False
        if len(items) >= MAX_PENDING:
            items = items[-(MAX_PENDING - 1):]
        items.append(item)
        _save_pending(items)
        return True


def report_event(
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    student_id: str = "",
    assignment_id: str = "",
    dedup_key: str | None = None,
    correlation_id: str | None = None,
    client_event_at: str | None = None,
) -> dict[str, Any] | None:
    """上报一条 ClientEvent（关闭时返回 None，不采集、不落盘）。"""
    if not is_enabled():
        return None
    if event_type not in EVENT_TYPES:
        raise ValueError(f"invalid event_type: {event_type}")
    if not isinstance(payload, dict):
        payload = {}
    event: dict[str, Any] = {
        "event_type": event_type,
        "student_id": student_id or "anonymous",
        "assignment_id": assignment_id,
        "app_version": _app_version(),
        "payload": dict(payload),
        "dedup_key": dedup_key or uuid.uuid4().hex,
        "correlation_id": correlation_id or uuid.uuid4().hex,
        "machine_id": machine_id(),
    }
    if client_event_at:
        event["client_event_at"] = client_event_at
    enqueue(event)
    return event


def report_learning_event(
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    student_id: str = "",
    assignment_id: str = "",
    client_event_at: str | None = None,
) -> dict[str, Any] | None:
    """SC-14：上报一条学习事件。

    两路并行：先写客户端本地 jsonl 审计副本（带 prev_hash 链，见
    ``services.learning_recorder``，5 秒合并窗口与单日 2MB 封顶都在那一侧），
    再把同一事件（未合并的原始事件）进 pending 队列，由 ``flush()`` 走
    ``/api/telemetry/events/`` 补传服务端。服务端限流单独桶 600 条/小时/机。
    关闭时返回 None，不采集、不落盘。
    """
    if not is_enabled():
        return None
    if event_type not in LEARNING_EVENT_TYPES:
        raise ValueError(f"invalid learning event_type: {event_type}")
    try:
        from services.learning_recorder import sanitize_payload, write_learning_event
    except Exception:
        try:
            import learning_recorder as _lr  # type: ignore

            sanitize_payload = _lr.sanitize_payload  # type: ignore
            write_learning_event = _lr.write_learning_event  # type: ignore
        except Exception:
            sanitize_payload = None  # type: ignore
            write_learning_event = None  # type: ignore
    clean_payload = sanitize_payload(event_type, payload) if sanitize_payload else dict(payload or {})
    if write_learning_event is not None:
        try:
            write_learning_event(
                event_type, payload, student_id=student_id or "anonymous",
                assignment_id=assignment_id,
            )
        except Exception:
            pass
    event: dict[str, Any] = {
        "event_type": event_type,
        "student_id": student_id or "anonymous",
        "assignment_id": assignment_id,
        "app_version": _app_version(),
        "payload": clean_payload,
        "dedup_key": uuid.uuid4().hex,
        "correlation_id": uuid.uuid4().hex,
        "machine_id": machine_id(),
    }
    if client_event_at:
        event["client_event_at"] = client_event_at
    enqueue(event)
    return event


def write_crash_report(
    exc_type: Any,
    exc_value: Any,
    tb: Any,
    *,
    recent_actions: list[str] | None = None,
    student_id: str = "",
    assignment_id: str = "",
) -> dict[str, Any] | None:
    """崩溃时落 JSON 崩溃包，并把事件入 pending 队列。"""
    import traceback as _tb

    stack = "".join(_tb.format_exception(exc_type, exc_value, tb)) if tb else str(exc_value or "")
    label = getattr(getattr(exc_value, "__class__", None), "__name__", None) or str(exc_type or "Exception")
    event = report_event(
        "crash",
        {
            "app_version": _app_version(),
            "os": platform.platform(),
            "traceback": redact(stack),
            "recent_actions": [redact(x) for x in (recent_actions or [])],
            "exception": label,
        },
        student_id=student_id,
        assignment_id=assignment_id,
    )
    if event is None:
        return None
    try:
        crash_dir = _log_dir() / "crashes"
        crash_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (crash_dir / f"crash-{stamp}-{event['dedup_key'][:8]}.json").write_text(
            json.dumps(event, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    return event


def report_video_error(
    *,
    course: str,
    bvid: str,
    p: int,
    failure_reason: str,
    student_id: str = "",
    assignment_id: str = "",
) -> dict[str, Any] | None:
    """视频错误走事件同一接口；集号键统一用 p，不用 episode。"""
    return report_event(
        "video_error",
        {
            "course": course,
            "bvid": bvid,
            "p": int(p),
            "failure_reason": failure_reason,
        },
        student_id=student_id,
        assignment_id=assignment_id,
    )


def _sanitize_context(context: dict[str, Any] | None) -> dict[str, Any]:
    """反馈包只保留白名单定位字段，并逐项脱敏。"""
    source = context or {}
    out: dict[str, Any] = {}
    for key in _CONTEXT_WHITELIST:
        if key not in source:
            continue
        value = source[key]
        if key == "recent_logs":
            if isinstance(value, list):
                out[key] = [redact(x)[:500] for x in value[:20]]
            continue
        if isinstance(value, str):
            out[key] = redact(value)[:500]
        else:
            out[key] = value
    return out


def report_feedback(
    *,
    category: str,
    content: str = "",
    context: dict[str, Any] | None = None,
    student_id: str = "",
) -> dict[str, Any] | None:
    """反馈入 pending；category 非法直接拒绝，绝不静默回退。"""
    if category not in FEEDBACK_CATEGORIES:
        raise ValueError(f"invalid feedback category: {category}")
    if not is_enabled():
        return None
    ctx = _sanitize_context(context)
    correlation_id = str(ctx.get("correlation_id") or uuid.uuid4().hex)
    ctx["correlation_id"] = correlation_id
    event: dict[str, Any] = {
        "kind": "feedback",
        "dedup_key": uuid.uuid4().hex,  # 客户端去重键，不进工单载荷
        "student_id": student_id or "anonymous",
        "category": category,
        "content": redact(content)[:2000],
        "context": ctx,
        "correlation_id": correlation_id,
    }
    enqueue(event)
    return event


def _post(path: str, payload: dict[str, Any]) -> int | None:
    """POST 一次，返回 HTTP 状态码；网络异常返回 None。令牌只走请求头。"""
    if not is_enabled():
        return None
    base = _backend_base_url()
    if not base:
        return None
    headers = {"Content-Type": "application/json"}
    token = _api_token()
    if token:
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base + path, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return int(getattr(resp, "status", 200))
    except urllib.error.HTTPError as exc:
        return int(getattr(exc, "code", 0))
    except Exception:
        return None


def _feedback_payload(event: dict[str, Any]) -> dict[str, Any]:
    """构造反馈工单载荷：只含契约 §5 字段，不含客户端去重键或任何敏感内容。"""
    return {
        "student_id": event.get("student_id", ""),
        "category": event.get("category", "other"),
        "content": event.get("content", ""),
        "context": _sanitize_context(event.get("context") or {}),
        "correlation_id": event.get("correlation_id", ""),
    }


_FLUSH_RUNNING_LOCK = threading.Lock()


def flush() -> dict[str, int]:
    """批量补传。事件按 ≤50 切片；429/5xx/断网保留，返回计数。

    并发安全：同一时刻只允许一个 flush 在跑（其余调用直接返回当前 left 数，
    不排队、不重试——触发方是定时器/联网探测这类后台线程，漏掉的一次由下一次
    触发补上）；快照与回写都在 ``_PENDING_LOCK`` 内做，flush 进行中入队的事件
    不会被回写覆盖；成功项按 ``dedup_key`` 回删，未识别项永不删除。
    """
    if not _FLUSH_RUNNING_LOCK.acquire(blocking=False):
        logger.info("telemetry flush skipped: another flush in progress")
        return {"sent": 0, "left": len(_load_pending()), "batches": 0}
    try:
        with _PENDING_LOCK:
            items = _load_pending()
        if not items or not is_enabled():
            return {"sent": 0, "left": len(items), "batches": 0}

        events = [x for x in items if x.get("kind") != "feedback"]
        feedbacks = [x for x in items if x.get("kind") == "feedback"]
        done_keys: set[str] = set()
        sent = 0
        batches = 0

        for start in range(0, len(events), BATCH_SIZE):
            chunk = events[start:start + BATCH_SIZE]
            status = _post("/api/telemetry/events/", {"events": chunk})
            batches += 1
            if status is not None and 200 <= status < 300:
                sent += len(chunk)
                done_keys.update(str(x.get("dedup_key") or "") for x in chunk)
            elif status in (400, 401, 403):
                # 永久失败：整批丢弃，避免毒化队列反复重试。
                done_keys.update(str(x.get("dedup_key") or "") for x in chunk)

        for event in feedbacks:
            status = _post("/api/feedback/", _feedback_payload(event))
            batches += 1
            if status is not None and 200 <= status < 300:
                sent += 1
                done_keys.add(str(event.get("dedup_key") or ""))
            elif status in (400, 401, 403):
                done_keys.add(str(event.get("dedup_key") or ""))

        done_keys.discard("")
        with _PENDING_LOCK:
            current = _load_pending()
            remaining = [
                x for x in current
                if str(x.get("dedup_key") or "") not in done_keys
            ]
            _save_pending(remaining)
            left = len(remaining)
        return {"sent": sent, "left": left, "batches": batches}
    finally:
        _FLUSH_RUNNING_LOCK.release()


def flush_pending() -> dict[str, int]:
    """兼容别名：启动钩子按老名字调用。"""
    return flush()


# ---- 5 分钟定时补报（SC-13 三件套之一定时 flush）---------------------------
_FLUSH_LOCK = threading.Lock()
_FLUSH_THREAD: threading.Thread | None = None
_FLUSH_STOP = threading.Event()
_FLUSH_INTERVAL_SECONDS: float | None = None
_FLUSH_STARTED_AT: float | None = None
_FLUSH_LAST_AT: float | None = None
_FLUSH_LAST_RESULT: dict[str, int] | None = None
_FLUSH_FAILURES = 0


def _periodic_flush_loop(interval_seconds: float) -> None:
    """daemon 线程主循环：到点调一次 flush()；任何异常只记数、不影响学生。"""
    global _FLUSH_LAST_AT, _FLUSH_LAST_RESULT, _FLUSH_FAILURES
    while not _FLUSH_STOP.wait(timeout=interval_seconds):
        try:
            result = flush()
            _FLUSH_LAST_AT = time.time()
            _FLUSH_LAST_RESULT = dict(result)
            logger.info("telemetry periodic flush: %s", result)
        except Exception:
            _FLUSH_FAILURES += 1
            logger.warning("telemetry periodic flush failed", exc_info=True)


def start_periodic_flush(interval_seconds: float = 300) -> dict[str, Any]:
    """启动定时补报（默认 300 秒）。

    daemon 线程，进程退出不阻塞；同一进程只允许一个 flush 定时器，
    重复调用返回已运行状态，不另起线程。
    """
    global _FLUSH_THREAD, _FLUSH_INTERVAL_SECONDS, _FLUSH_STARTED_AT
    if interval_seconds is None or float(interval_seconds) <= 0:
        raise ValueError("interval_seconds must be positive")
    with _FLUSH_LOCK:
        if _FLUSH_THREAD is not None and _FLUSH_THREAD.is_alive():
            return periodic_flush_status()
        _FLUSH_STOP.clear()
        thread = threading.Thread(
            target=_periodic_flush_loop,
            args=(float(interval_seconds),),
            name="telemetry-periodic-flush",
            daemon=True,
        )
        _FLUSH_THREAD = thread
        _FLUSH_INTERVAL_SECONDS = float(interval_seconds)
        _FLUSH_STARTED_AT = time.time()
        thread.start()
        return periodic_flush_status()


def stop_periodic_flush(timeout: float = 2.0) -> dict[str, Any]:
    """停掉定时补报；最多等 ``timeout`` 秒，不阻塞进程退出。"""
    global _FLUSH_THREAD
    _FLUSH_STOP.set()
    thread = _FLUSH_THREAD
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)
    with _FLUSH_LOCK:
        if thread is not None and not thread.is_alive():
            _FLUSH_THREAD = None
    return periodic_flush_status()


def periodic_flush_status() -> dict[str, Any]:
    """定时补报状态：运行中/间隔/启动时间/上次补报时间与结果/失败次数，可审计。"""
    thread = _FLUSH_THREAD
    return {
        "running": bool(thread is not None and thread.is_alive()),
        "interval_seconds": _FLUSH_INTERVAL_SECONDS,
        "started_at": _FLUSH_STARTED_AT,
        "last_flush_at": _FLUSH_LAST_AT,
        "last_flush_result": dict(_FLUSH_LAST_RESULT) if _FLUSH_LAST_RESULT is not None else None,
        "failures": _FLUSH_FAILURES,
    }


# ---- 联网恢复即补报（SC-13-1 B1）-------------------------------------------
_CONNECTIVITY_POLL_SECONDS = 10.0
_CONNECTIVITY_PROBE_TIMEOUT = 2.0
_WATCH_LOCK = threading.Lock()
_WATCH_THREAD: threading.Thread | None = None
_WATCH_STOP = threading.Event()
_WATCH_STARTED_AT: float | None = None
_WATCH_POLL_SECONDS: float | None = None
_WATCH_LAST_PROBE_AT: float | None = None
_WATCH_ONLINE: bool | None = None
_WATCH_TRANSITIONS = 0


def _probe_online() -> bool:
    """探一次后端是否可达：任何 HTTP 响应（含 4xx/5xx）都算在线。

    关遥测时直接返回 False，不发任何请求（SC-13-4 零请求契约）；
    未配后端地址时同样返回 False，不触网。异常/超时一律视为离线。
    """
    if not is_enabled():
        return False
    base = _backend_base_url()
    if not base:
        return False
    req = urllib.request.Request(base, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=_CONNECTIVITY_PROBE_TIMEOUT):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def _connectivity_watch_loop(poll_seconds: float) -> None:
    """daemon 线程主循环：每 poll_seconds 探一次，离线→在线跳变时 flush() 一次。

    首次观测（状态未知）不触发——启动时的补传由 startup_attach() 负责，
    避免一次恢复发两次。任何异常只记数、不影响学生。
    """
    global _WATCH_LAST_PROBE_AT, _WATCH_ONLINE, _WATCH_TRANSITIONS
    while not _WATCH_STOP.wait(timeout=poll_seconds):
        try:
            online = _probe_online()
            _WATCH_LAST_PROBE_AT = time.time()
            previous = _WATCH_ONLINE
            _WATCH_ONLINE = online
            if online and previous is False:
                _WATCH_TRANSITIONS += 1
                logger.info("telemetry connectivity restored, flushing")
                flush()
        except Exception:
            logger.warning("telemetry connectivity watch failed", exc_info=True)


def start_connectivity_watch(poll_seconds: float = 10.0) -> dict[str, Any]:
    """启动联网恢复探测（默认每 10 秒探一次）。

    daemon 线程，进程退出不阻塞；同一进程只允许一个探测线程，
    重复调用返回已运行状态，不另起线程。
    """
    global _WATCH_THREAD, _WATCH_STARTED_AT, _WATCH_POLL_SECONDS
    if poll_seconds is None or float(poll_seconds) <= 0:
        raise ValueError("poll_seconds must be positive")
    with _WATCH_LOCK:
        if _WATCH_THREAD is not None and _WATCH_THREAD.is_alive():
            return connectivity_watch_status()
        _WATCH_STOP.clear()
        thread = threading.Thread(
            target=_connectivity_watch_loop,
            args=(float(poll_seconds),),
            name="telemetry-connectivity-watch",
            daemon=True,
        )
        _WATCH_THREAD = thread
        _WATCH_STARTED_AT = time.time()
        _WATCH_POLL_SECONDS = float(poll_seconds)
        thread.start()
        return connectivity_watch_status()


def stop_connectivity_watch(timeout: float = 2.0) -> dict[str, Any]:
    """停掉联网恢复探测；最多等 ``timeout`` 秒，不阻塞进程退出。"""
    global _WATCH_THREAD
    _WATCH_STOP.set()
    thread = _WATCH_THREAD
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)
    with _WATCH_LOCK:
        if thread is not None and not thread.is_alive():
            _WATCH_THREAD = None
    return connectivity_watch_status()


def connectivity_watch_status() -> dict[str, Any]:
    """联网探测状态：运行中/轮询间隔/启动时间/上次探测时间/当前在线状态/跳变触发次数，可审计。"""
    thread = _WATCH_THREAD
    return {
        "running": bool(thread is not None and thread.is_alive()),
        "poll_seconds": _WATCH_POLL_SECONDS,
        "started_at": _WATCH_STARTED_AT,
        "last_probe_at": _WATCH_LAST_PROBE_AT,
        "online": _WATCH_ONLINE,
        "transitions": _WATCH_TRANSITIONS,
    }


def startup_attach() -> dict[str, Any]:
    """启动时调用一次：装日志/崩溃钩子 + 补传上次未发出的事件。绝不影响启动。"""
    result: dict[str, Any] = {"hooks": {}, "flush": {"sent": 0, "left": 0, "batches": 0}}
    if not is_enabled():
        result["disabled"] = True
        return result
    try:
        import app_logging

        result["hooks"] = app_logging.install_all_hooks()
    except Exception:
        pass
    try:
        result["flush"] = flush()
    except Exception:
        pass
    return result


__all__ = [
    "BATCH_SIZE",
    "FEEDBACK_CATEGORIES",
    "connectivity_watch_status",
    "enqueue",
    "flush",
    "flush_pending",
    "is_enabled",
    "is_enabled_persisted",
    "machine_id",
    "periodic_flush_status",
    "redact",
    "report_event",
    "report_feedback",
    "report_learning_event",
    "report_video_error",
    "set_enabled",
    "set_enabled_persisted",
    "start_connectivity_watch",
    "start_periodic_flush",
    "startup_attach",
    "stop_connectivity_watch",
    "stop_periodic_flush",
    "write_crash_report",
]
