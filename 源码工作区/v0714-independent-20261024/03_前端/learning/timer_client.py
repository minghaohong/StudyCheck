"""桌面端学习计时客户端（authoritative_timer）。

有效时长与达标状态（eligible）一律以服务端返回为准，客户端只负责：
- 建立 / 恢复学习会话（session_id 持久化，支持重启恢复）；
- 按固定间隔心跳，携带前台/播放/位置/序号/客户端时间戳；
- 暂停 / 恢复 / 结束会话；
- 断网时显示"计时暂停（离线）"，绝不伪造有效时长。

本模块尽量轻依赖（urllib），便于在冒烟测试中对本地真实 receiver 做消费测试。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from services.http_compat import urlopen as compat_urlopen


_log = logging.getLogger(__name__)


DEFAULT_HEARTBEAT_INTERVAL = 5.0
DEFAULT_TIMEOUT = 10.0


class TimerClientError(Exception):
    """计时客户端基础错误。"""


class TimerNetworkError(TimerClientError):
    """网络错误（离线）。客户端不得据此伪造有效时长。"""


class LearningTimerClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        student_id: str,
        *,
        assignment_key: str = "",
        session_store_path: str | Path | None = None,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.token = (token or "").strip()
        self.student_id = (student_id or "").strip()
        self.assignment_key = assignment_key or ""
        self.session_store_path = Path(session_store_path) if session_store_path else None
        self.heartbeat_interval = float(heartbeat_interval)
        self.timeout = float(timeout)

        self.session_id: str | None = None
        self.required_seconds: float = 0.0
        self.effective_seconds: float = 0.0
        self.eligible: bool = False
        self.status: str = ""
        self.online: bool = True
        self._seq: int = 0
        self._playing: bool = True
        self._foreground: bool = True

    # ---------- HTTP helpers ----------
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        token = self.token
        if token:
            headers["Authorization"] = f"Bearer {token}"
            headers["X-Homework-Token"] = token
        return headers

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.base_url:
            raise TimerNetworkError("未配置云端地址")
        url = self.base_url + path
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers=self._headers())
        try:
            with compat_urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            # HTTPError 是 URLError 的子类，必须先接：404 不贴原文。
            self.online = False
            if exc.code == 404:
                raise TimerNetworkError("这个功能在当前云端还没开通，请稍后再试。") from exc
            raise TimerNetworkError(f"服务端拒绝（HTTP {exc.code}）") from exc
        except urllib.error.URLError as exc:
            self.online = False
            raise TimerNetworkError(str(exc)) from exc
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise TimerClientError(f"服务端返回不是 JSON：{exc}") from exc
        if not isinstance(parsed, dict):
            raise TimerClientError("服务端返回不是 JSON 对象")
        self.online = True
        return parsed

    # ---------- session persistence ----------
    def _load_store(self) -> dict[str, Any]:
        if not self.session_store_path or not self.session_store_path.exists():
            return {}
        try:
            raw = json.loads(self.session_store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _save_store(self) -> None:
        if not self.session_store_path:
            return
        try:
            self.session_store_path.parent.mkdir(parents=True, exist_ok=True)
            self.session_store_path.write_text(
                json.dumps(
                    {
                        "session_id": self.session_id,
                        "student_id": self.student_id,
                        "required_seconds": self.required_seconds,
                        "assignment_key": self.assignment_key,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _clear_store(self) -> None:
        if self.session_store_path and self.session_store_path.exists():
            try:
                self.session_store_path.unlink()
            except OSError:
                pass

    def _apply_view(self, view: dict[str, Any]) -> None:
        self.effective_seconds = float(view.get("effective_seconds", 0) or 0)
        self.eligible = bool(view.get("eligible", False))
        self.status = str(view.get("status", "") or "")
        req = view.get("required_seconds")
        if req is not None:
            self.required_seconds = float(req or 0)
        # 重启恢复后续号：服务端已知的最大 seq 必须跳过，避免被当作重放。
        last_seq = view.get("last_heartbeat_seq")
        if last_seq is not None:
            try:
                self._seq = max(self._seq, int(last_seq))
            except (TypeError, ValueError):
                pass

    # ---------- lifecycle ----------
    def start_session(
        self,
        required_seconds: float,
        *,
        video_key: str = "",
        video_title: str = "",
        video_url: str = "",
        video_duration_seconds: float = 0.0,
        learning_day_key: str = "",
    ) -> dict[str, Any]:
        # prof-batch2 附 B：会话创建时把 video_key + 标题/URL/要求时长一起
        # 上报，接收端记入 video_key_map；老字段原样保留，平滑升级。
        payload = {
            "student_id": self.student_id,
            "required_seconds": float(required_seconds),
            "assignment_key": self.assignment_key,
            "video_key": video_key or "",
            "video_title": video_title or "",
            "video_url": video_url or "",
            "video_duration_seconds": float(video_duration_seconds or 0),
            "learning_day_key": learning_day_key or "",
        }
        result = self._request("POST", "/api/learning-sessions", payload)
        self.session_id = result.get("session_id")
        self._apply_view(result)
        self._seq = 0
        self._save_store()
        return result

    def restore_session(self) -> dict[str, Any] | None:
        """重启后按持久化的 session_id 查询服务端状态。无有效会话返回 None。"""
        stored = self._load_store()
        sid = stored.get("session_id")
        if not sid:
            return None
        # 计时凭据只能在同一学生、同一作业内恢复。旧实现会把上一份
        # 作业的活动会话恢复到新作业，造成所需时长/达标权限长期不匹配。
        if str(stored.get("student_id") or "").strip() != self.student_id:
            self._clear_store()
            return None
        if str(stored.get("assignment_key") or "") != self.assignment_key:
            self._clear_store()
            return None
        try:
            result = self.fetch_status(str(sid))
        except TimerNetworkError:
            self.online = False
            return None
        except TimerClientError:
            return None
        if result.get("status") == "finished":
            self._clear_store()
            return result
        self.session_id = str(sid)
        self._apply_view(result)
        return result

    def heartbeat(
        self,
        *,
        foreground: bool | None = None,
        playing: bool | None = None,
        video_key: str = "",
        position_seconds: float = 0.0,
        client_timestamp: float | None = None,
    ) -> dict[str, Any]:
        if not self.session_id:
            raise TimerClientError("尚未建立学习会话")
        if foreground is not None:
            self._foreground = bool(foreground)
        if playing is not None:
            self._playing = bool(playing)
        self._seq += 1
        payload = {
            "student_id": self.student_id,
            "video_key": video_key or "",
            "position_seconds": float(position_seconds or 0),
            "foreground": self._foreground,
            "playing": self._playing,
            "client_timestamp": time.time() if client_timestamp is None else float(client_timestamp),
            "heartbeat_seq": self._seq,
        }
        result = self._request(
            "POST", f"/api/learning-sessions/{self.session_id}/heartbeat", payload
        )
        self._apply_view(result)
        return result

    def pause(self) -> dict[str, Any]:
        return self.heartbeat(playing=False)

    def resume(self) -> dict[str, Any]:
        return self.heartbeat(playing=True)

    def set_foreground(self, foreground: bool) -> dict[str, Any]:
        return self.heartbeat(foreground=foreground)

    def finish(self) -> dict[str, Any]:
        if not self.session_id:
            raise TimerClientError("尚未建立学习会话")
        result = self._request(
            "POST",
            f"/api/learning-sessions/{self.session_id}/finish",
            {"student_id": self.student_id},
        )
        self._apply_view(result)
        self._clear_store()
        self.session_id = None
        return result

    def fetch_status(self, session_id: str | None = None) -> dict[str, Any]:
        sid = session_id or self.session_id
        if not sid:
            raise TimerClientError("尚未建立学习会话")
        query = urllib.parse.urlencode({"student_id": self.student_id})
        result = self._request("GET", f"/api/learning-sessions/{sid}?{query}")
        self._apply_view(result)
        return result

    # ---------- heartbeat loop ----------
    def run_heartbeat_loop(
        self,
        state_provider: Callable[[], dict[str, Any]],
        *,
        on_tick: Callable[[dict[str, Any]], None] | None = None,
    ) -> "HeartbeatLoop":
        loop = HeartbeatLoop(self, state_provider, on_tick=on_tick)
        loop.start()
        return loop


class HeartbeatLoop:
    """后台固定间隔心跳。断网时回调显示离线，不伪造有效时长。"""

    def __init__(
        self,
        client: LearningTimerClient,
        state_provider: Callable[[], dict[str, Any]],
        *,
        on_tick: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.client = client
        self.state_provider = state_provider
        self.on_tick = on_tick
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.client.heartbeat_interval):
            try:
                state = self.state_provider() or {}
            except Exception as exc:
                # 状态提供方异常不能杀死心跳循环：跳过本次，下个周期继续。
                _log.warning("学习计时心跳取状态失败，已跳过本次：%s", exc)
                continue
            if not self.client.session_id:
                # 会话已结束（finish 后）：不再发心跳，循环退出。
                break
            try:
                result = self.client.heartbeat(
                    foreground=bool(state.get("foreground", True)),
                    playing=bool(state.get("playing", True)),
                    video_key=str(state.get("video_key", "") or ""),
                    position_seconds=float(state.get("position_seconds", 0) or 0),
                )
            except TimerNetworkError:
                result = {"online": False, "offline": True, "message": "计时暂停（离线）"}
            except TimerClientError as exc:
                # P0-2：单次服务端错误（4xx/5xx/非 JSON）以前直接 break，
                # 整个心跳循环退出，服务端 15 秒无心跳就丢会话。
                # 现在只记日志、跳过本次，下个周期继续。
                _log.warning("学习计时心跳失败，已跳过本次：%s", exc)
                continue
            except Exception as exc:
                # 状态里的脏数据（如 position_seconds 不是数字）同样不能杀死循环。
                _log.warning("学习计时心跳异常，已跳过本次：%s", exc)
                continue
            if self.on_tick is not None:
                try:
                    self.on_tick(result)
                except Exception:
                    pass
