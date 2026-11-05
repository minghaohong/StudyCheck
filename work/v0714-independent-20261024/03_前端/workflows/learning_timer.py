"""学习计时工作流胶水（authoritative_timer）。

把桌面端播放/学习流程与 LearningTimerClient 连接起来：
- 进入学习或播放 -> start_session / restore_session（开或恢复会话）；
- 窗口失焦或暂停 -> 心跳携带 foreground=False / playing=False；
- 退出学习 -> finish。

所有函数都做了静默降级：云端未配置或出错时绝不抛到 UI 层。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from learning import timer_client as timer_client_mod
from workflows import runtime_context


_client: timer_client_mod.LearningTimerClient | None = None


def _session_store_path() -> Path:
    return runtime_context.DATA_DIR / "learning_timer_session.json"


def build_client(student_id: str, *, assignment_key: str = "") -> timer_client_mod.LearningTimerClient:
    config = runtime_context.load_config()
    return timer_client_mod.LearningTimerClient(
        base_url=config.backend_base_url,
        token=config.backend_api_token,
        student_id=student_id,
        assignment_key=assignment_key,
        session_store_path=_session_store_path(),
    )


def get_client(student_id: str, *, assignment_key: str = "") -> timer_client_mod.LearningTimerClient:
    global _client
    if _client is None or _client.student_id != student_id or _client.assignment_key != assignment_key:
        _client = build_client(student_id, assignment_key=assignment_key)
    return _client


def on_learning_start(student_id: str, required_seconds: float, *, assignment_key: str = "") -> dict[str, Any]:
    """进入学习/播放：恢复已有会话或新建会话。"""
    client = get_client(student_id, assignment_key=assignment_key)
    try:
        restored = client.restore_session()
        if restored is not None and client.status == "active":
            return {"ok": True, "resumed": True, **restored}
        result = client.start_session(required_seconds)
        return {"ok": True, "resumed": False, **result}
    except timer_client_mod.TimerNetworkError:
        return {"ok": False, "offline": True, "message": "计时暂停（离线）"}
    except Exception:
        return {"ok": False, "offline": False, "message": "计时模块不可用"}


def on_window_focus(student_id: str, foreground: bool) -> dict[str, Any]:
    """窗口失焦 -> foreground=False（不计有效时长）。"""
    try:
        client = get_client(student_id)
        return client.set_foreground(foreground=foreground)
    except timer_client_mod.TimerNetworkError:
        return {"offline": True, "message": "计时暂停（离线）"}
    except Exception:
        return {"offline": False}


def on_pause(student_id: str) -> dict[str, Any]:
    try:
        return get_client(student_id).pause()
    except timer_client_mod.TimerNetworkError:
        return {"offline": True, "message": "计时暂停（离线）"}
    except Exception:
        return {"offline": False}


def on_resume(student_id: str) -> dict[str, Any]:
    try:
        return get_client(student_id).resume()
    except timer_client_mod.TimerNetworkError:
        return {"offline": True, "message": "计时暂停（离线）"}
    except Exception:
        return {"offline": False}


def on_learning_exit(student_id: str) -> dict[str, Any]:
    try:
        return get_client(student_id).finish()
    except timer_client_mod.TimerNetworkError:
        return {"offline": True, "message": "计时暂停（离线）"}
    except Exception:
        return {"offline": False}


def on_learning_event(
    student_id: str,
    *,
    event: str,
    video_key: str,
    position_seconds: float,
    assignment_key: str = "",
) -> dict[str, Any]:
    """Forward real player events to the server-authoritative timer."""
    try:
        client = get_client(student_id, assignment_key=assignment_key)
        playing = event not in {"pause", "close", "complete"}
        return client.heartbeat(
            foreground=True,
            playing=playing,
            video_key=video_key,
            position_seconds=position_seconds,
        )
    except timer_client_mod.TimerNetworkError:
        return {"ok": False, "offline": True, "message": "计时暂停（离线）"}
    except Exception:
        return {"ok": False, "offline": False, "message": "计时模块不可用"}
