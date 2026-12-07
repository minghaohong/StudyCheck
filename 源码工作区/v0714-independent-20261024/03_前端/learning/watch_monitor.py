# -*- coding: utf-8 -*-
"""摄像头监测客户端（0.15.0 C 轨，C1 + C4 显示）。

取像栈实测结论（2026-12-07，见交回报告）：
- QCamera 不可行：仓库没有任何 PySide6/Qt 代码，桌面壳是 tkinter +
  pywebview；引入 Qt Multimedia 意味着新增整个 Qt 栈（数百 MB），且
  QCamera 本身没有面孔检测，只能做弱提醒。
- OpenCV：``opencv-python-headless==4.10.0.84``（钉死 4.10）——实测
  ``CascadeClassifier`` 与 haarcascade XML 自带，无摄像头机器上
  ``VideoCapture(0)`` 干净返回 False；5.1.0 的 headless 轮子已删
  ``CascadeClassifier`` 与 Haar XML，人脸检测不可用。
- cv2 只在函数内懒导入：没装 cv2 的机器照常跑，只是不启动监测
  （按偏严规则，该时段观看时长不计入门禁，不静默放行）。

隐私底线（与服务端 watch_evidence.py 同一套）：
- 只在看视频时拍：播放页 + 正在播放才拍照；暂停 / 切到答题页即停；
- 拍照节奏默认每 10 分钟一张，拍照前 3 秒界面给小提示，不搞偷拍；
- 拍照失败不阻断播放，只记日志 + 停累计；
- 同意可撤回；监测进行中播放页常驻“正在监测”标识，不可隐藏。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

# 默认值与服务端 watch_evidence.py 保持一致（服务端是最终裁决）。
CAPTURE_INTERVAL_SECONDS = 600
CAPTURE_WARNING_SECONDS = 3
ABSENCE_GRACE_SECONDS = 120
PRESENCE_CHECK_INTERVAL_SECONDS = 30
CAPTURE_WIDTH = 640
CAPTURE_JPEG_QUALITY = 70
CONSENT_TEXT_VERSION = "2026-12-07-v1"

CONSENT_TEXT = (
    "摄像头监测知情提示\n"
    "拍什么：只在您看视频时，每 10 分钟拍一张照片，作为“在看视频”的辅助证据。\n"
    "什么时候拍：仅播放页正在播放视频时拍；视频暂停、切到答题页、退出播放即停。每次拍照前 3 秒会提示“即将拍照留证”。\n"
    "存哪：照片传到学习平台服务器独立目录保存，不进代码库、不进评审库；数据库只存时间、播放位置等索引。\n"
    "存多久：自拍摄日起 90 天自动清除；有争议被老师标记“保留”的，延长至争议解决。\n"
    "谁能看：仅教师/管理员可在复核页查看；学生之间互相不可见；每次查看都会记审计日志。\n"
    "怎么撤回：设置页与播放页标识旁随时可撤回；撤回后立即停止拍照，已拍照片仍按 90 天规则清理。\n"
    "注意：照片是弱证据，只能作辅助复核，不能当作“看了”的铁证。"
)

PAGE_PLAYBACK = "playback"
PAGE_ANSWER = "answer"


def format_duration(seconds: float) -> str:
    """秒数 → “2小时3分” / “12分34秒” / “45秒”，给播放页与任务页显示用。"""
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}小时{minutes}分"
    if minutes:
        return f"{minutes}分{secs}秒"
    return f"{secs}秒"


def durations_summary(watch_seconds: float, homework_seconds: float, *,
                      required_seconds: float = 0) -> dict[str, Any]:
    """C4 两行实时数字：看视频总时长（服务端 accepted 有效观看累计）与
    做作业总时长（作业页打开且前台聚焦的累计秒数）。"""
    required = max(0.0, float(required_seconds or 0))
    return {
        "watch_seconds": float(watch_seconds or 0),
        "watch_text": format_duration(watch_seconds),
        "homework_seconds": float(homework_seconds or 0),
        "homework_text": format_duration(homework_seconds),
        "required_seconds": required,
        "watch_met": bool(required > 0 and float(watch_seconds or 0) >= required),
    }


# ---------------------------------------------------------------------------
# 同意记录（本地一份；服务端另有一份，见 watch_client.send_consent）
# ---------------------------------------------------------------------------

class ConsentStore:
    """本地同意记录：user_data 下的 JSON；损坏/缺失一律按“未同意”处理。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"granted": False, "granted_at": "", "revoked_at": "",
                    "text_version": ""}
        if not isinstance(raw, dict):
            return {"granted": False, "granted_at": "", "revoked_at": "",
                    "text_version": ""}
        return {
            "granted": bool(raw.get("granted")),
            "granted_at": str(raw.get("granted_at") or ""),
            "revoked_at": str(raw.get("revoked_at") or ""),
            "text_version": str(raw.get("text_version") or ""),
        }

    def save(self, granted: bool, *, now: float | None = None) -> dict[str, Any]:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now if now is not None else time.time()))
        current = self.load()
        record = {
            "granted": bool(granted),
            "granted_at": stamp if granted else current.get("granted_at", ""),
            "revoked_at": stamp if not granted else "",
            "text_version": CONSENT_TEXT_VERSION,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        return record

    @property
    def granted(self) -> bool:
        return bool(self.load().get("granted"))


# ---------------------------------------------------------------------------
# 取像后端（懒导入 cv2；测试用 FakeCamera 注入）
# ---------------------------------------------------------------------------

class OpenCVCamera:
    """OpenCV 取像：VideoCapture 抓帧 + 下采样 640px + JPEG 质量 70。

    cv2 只在方法内 import；没装 cv2 时 open() 返回 False（无摄像头口径），
    绝不在 import 阶段炸掉整个客户端。
    """

    def __init__(self, index: int = 0) -> None:
        self.index = index
        self._capture: Any = None
        self._cv2: Any = None
        self._error: str = ""

    def _import_cv2(self) -> Any:
        if self._cv2 is None:
            try:
                import cv2  # type: ignore
            except ImportError as exc:
                self._error = f"未安装 opencv-python-headless：{exc}"
                return None
            self._cv2 = cv2
        return self._cv2

    def open(self) -> bool:
        cv2 = self._import_cv2()
        if cv2 is None:
            return False
        try:
            capture = cv2.VideoCapture(self.index)
        except Exception as exc:  # 驱动层异常也不能炸播放
            self._error = str(exc)
            return False
        if not capture.isOpened():
            self._error = "摄像头打不开（无摄像头或权限被拒）"
            capture.release()
            return False
        self._capture = capture
        return True

    def grab_frame(self) -> Any | None:
        if self._capture is None:
            return None
        try:
            ok, frame = self._capture.read()
        except Exception:
            return None
        return frame if ok and frame is not None else None

    def encode_jpeg(self, frame: Any) -> bytes | None:
        cv2 = self._import_cv2()
        if cv2 is None or frame is None:
            return None
        try:
            height, width = frame.shape[:2]
            if width > CAPTURE_WIDTH:
                frame = cv2.resize(frame, (CAPTURE_WIDTH, int(height * CAPTURE_WIDTH / width)))
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, CAPTURE_JPEG_QUALITY])
        except Exception:
            return None
        return bytes(buf) if ok else None

    def close(self) -> None:
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:
                pass
            self._capture = None

    @property
    def error(self) -> str:
        return self._error


def camera_available(index: int = 0) -> bool:
    """探一下本机有没有可用摄像头：打开即关，不保持占用。"""
    camera = OpenCVCamera(index)
    try:
        return camera.open()
    finally:
        camera.close()


class HaarFaceDetector:
    """Haar 级联面孔检测（cv2 4.10 自带 XML）。

    count_faces 返回 None 表示检测器不可用（cv2 5.x 之类）：调用方按弱模式
    处理——帧能正常抓到即算“在场信号”，不做面孔断言，并在报告里写明。
    """

    def __init__(self) -> None:
        self._cascade: Any = None
        self._unavailable = False

    def _load(self) -> Any:
        if self._cascade is not None or self._unavailable:
            return self._cascade
        try:
            import cv2  # type: ignore
            path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
            cascade = cv2.CascadeClassifier(path)
            if cascade.empty():
                raise ValueError("haarcascade 为空")
            self._cascade = cascade
        except Exception:
            self._unavailable = True
            self._cascade = None
        return self._cascade

    def count_faces(self, frame: Any) -> int | None:
        cascade = self._load()
        if cascade is None or frame is None:
            return None
        try:
            import cv2  # type: ignore
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, 1.1, 4)
            return len(faces)
        except Exception:
            return None


# ---------------------------------------------------------------------------
# 监测状态机（可注入时钟/摄像头/检测器，便于测试；不依赖 Qt、不依赖 cv2）
# ---------------------------------------------------------------------------

class WatchMonitor:
    """一次播放会话的摄像头监测。

    状态：idle / monitoring / paused（暂停或答题页）/ no_consent /
    camera_unavailable / absent（连续无面孔超宽限期）。
    只有 monitoring 且 counted(now) 时，观看时长才可计入门禁；其余状态
    一律停累计（偏严规则）。
    """

    def __init__(self, *, camera: Any | None = None, detector: Any | None = None,
                 clock: Callable[[], float] | None = None,
                 capture_interval: float = CAPTURE_INTERVAL_SECONDS,
                 capture_warning: float = CAPTURE_WARNING_SECONDS,
                 presence_check_interval: float = PRESENCE_CHECK_INTERVAL_SECONDS,
                 absence_grace: float = ABSENCE_GRACE_SECONDS,
                 on_event: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.camera = camera if camera is not None else OpenCVCamera()
        self.detector = detector if detector is not None else HaarFaceDetector()
        self.clock = clock if clock is not None else time.time
        self.capture_interval = float(capture_interval)
        self.capture_warning = float(capture_warning)
        self.presence_check_interval = float(presence_check_interval)
        self.absence_grace = float(absence_grace)
        self.on_event = on_event or (lambda _event: None)

        self.state = "idle"
        self.session_id = ""
        self.video_key = ""
        self.position_seconds = 0.0
        self.counted_watch_seconds = 0.0
        self.last_face_at: float | None = None
        self.absence_alerted = False
        self.camera_error = ""
        self._playing = False
        self._page = PAGE_PLAYBACK
        self._next_capture_at = 0.0
        self._warned_for_capture = False
        self._next_presence_check_at = 0.0
        self._last_tick_at: float | None = None
        self._weak_mode = False  # 检测器不可用：帧正常即算在场（弱提醒）

    # -- 生命周期 ------------------------------------------------------
    def start(self, *, session_id: str, video_key: str = "", consented: bool = False) -> str:
        """开始监测：未同意直接进 no_consent（不初始化摄像头、不申请权限）。"""
        self.session_id = str(session_id or "")
        self.video_key = str(video_key or "")
        self._playing = True
        self._page = PAGE_PLAYBACK
        now = self.clock()
        self._last_tick_at = now
        self._next_capture_at = now + self.capture_interval
        self._next_presence_check_at = now
        self._warned_for_capture = False
        self.absence_alerted = False
        self.last_face_at = None
        if not consented:
            self.state = "no_consent"
            self._emit({"type": "no_consent", "session_id": self.session_id})
            return self.state
        if not self.camera.open():
            self.state = "camera_unavailable"
            self.camera_error = getattr(self.camera, "error", "") or "摄像头不可用"
            self._emit({"type": "camera_unavailable", "session_id": self.session_id,
                        "detail": self.camera_error})
            return self.state
        self.state = "monitoring"
        self._check_presence(now)
        self._emit({"type": "started", "session_id": self.session_id,
                    "weak_mode": self._weak_mode})
        return self.state

    def stop(self) -> None:
        if self.state == "idle":
            return
        try:
            self.camera.close()
        except Exception:
            pass
        self.state = "idle"
        self._playing = False
        self._emit({"type": "stopped", "session_id": self.session_id})

    def set_playing(self, playing: bool, position_seconds: float | None = None) -> None:
        self._playing = bool(playing)
        if position_seconds is not None:
            self.position_seconds = float(position_seconds or 0)

    def set_page(self, page: str) -> None:
        """切到答题页即停拍、停累计；切回播放页恢复（不重置计时）。"""
        self._page = page if page in (PAGE_PLAYBACK, PAGE_ANSWER) else PAGE_PLAYBACK

    # -- 主循环 --------------------------------------------------------
    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        """推进一次：返回本次产生的事件（调用方负责发提示/上传照片）。"""
        now = self.clock() if now is None else float(now)
        events: list[dict[str, Any]] = []
        if self.state in ("idle", "no_consent", "camera_unavailable"):
            self._last_tick_at = now
            return events
        if self._last_tick_at is not None and self.counted(now):
            self.counted_watch_seconds += max(0.0, now - self._last_tick_at)
        self._last_tick_at = now
        if not self._playing or self._page != PAGE_PLAYBACK:
            return events
        if now >= self._next_presence_check_at:
            self._next_presence_check_at = now + self.presence_check_interval
            presence_event = self._check_presence(now)
            if presence_event is not None:
                events.append(presence_event)
        if self.state == "absent":
            return events
        if not self._warned_for_capture and now >= self._next_capture_at - self.capture_warning:
            self._warned_for_capture = True
            events.append({"type": "warn_capture", "session_id": self.session_id,
                           "in_seconds": self.capture_warning})
            self._emit(events[-1])
        if now >= self._next_capture_at:
            self._warned_for_capture = False
            self._next_capture_at = now + self.capture_interval
            captured = self._capture(now)
            if captured is not None:
                events.append(captured)
                self._emit(captured)
        return events

    def counted(self, now: float | None = None) -> bool:
        """该时刻的观看是否可计入门禁（偏严：任一条件不满足即 False）。"""
        if self.state != "monitoring":
            return False
        if not self._playing or self._page != PAGE_PLAYBACK:
            return False
        if self.last_face_at is None:
            return False
        now = self.clock() if now is None else float(now)
        return now - self.last_face_at < self.absence_grace

    def monitoring_state(self, now: float | None = None) -> str:
        """上报给服务端的会话监测状态（门禁联动的输入）。"""
        if self.state == "no_consent":
            return "no_consent"
        if self.state == "camera_unavailable":
            return "camera_unavailable"
        if self.state == "idle":
            return "monitoring_off"
        if self.counted(now):
            return "ok"
        if self.state == "absent":
            return "absent"
        return "camera_unavailable"

    def status(self, now: float | None = None) -> dict[str, Any]:
        now = self.clock() if now is None else float(now)
        return {
            "monitoring": self.state in ("monitoring", "absent"),
            "state": self.state,
            "badge_text": "正在监测" if self.state in ("monitoring", "absent") else "",
            "counted": self.counted(now),
            "counted_watch_seconds": round(self.counted_watch_seconds, 1),
            "weak_mode": self._weak_mode,
            "absence_seconds": round(now - self.last_face_at, 1) if self.last_face_at else 0,
            "next_capture_in": max(0, round(self._next_capture_at - now, 1)) if self.state == "monitoring" else 0,
            "camera_error": self.camera_error,
        }

    # -- 内部 ----------------------------------------------------------
    def _emit(self, event: dict[str, Any]) -> None:
        try:
            self.on_event(event)
        except Exception:
            pass

    def _check_presence(self, now: float) -> dict[str, Any] | None:
        frame = self.camera.grab_frame()
        if frame is None:
            self.state = "camera_unavailable"
            self.camera_error = "拍照时摄像头取帧失败"
            event = {"type": "camera_unavailable", "session_id": self.session_id,
                     "detail": self.camera_error}
            self._emit(event)
            return event
        faces = self.detector.count_faces(frame)
        if faces is None:
            # 检测器不可用（cv2 5.x 等）：弱模式——帧正常即算在场信号。
            self._weak_mode = True
            self.last_face_at = now
            return None
        self._weak_mode = False
        if faces > 0:
            self.last_face_at = now
            if self.state == "absent":
                self.state = "monitoring"
                self.absence_alerted = False
                event = {"type": "presence_restored", "session_id": self.session_id}
                self._emit(event)
                return event
        elif self.last_face_at is None:
            self.last_face_at = now
        elif now - self.last_face_at >= self.absence_grace and not self.absence_alerted:
            self.state = "absent"
            self.absence_alerted = True
            event = {"type": "absence_alert", "session_id": self.session_id,
                     "message": "请回到屏幕前",
                     "absence_seconds": round(now - self.last_face_at, 1)}
            self._emit(event)
            return event
        return None

    def _capture(self, now: float) -> dict[str, Any] | None:
        frame = self.camera.grab_frame()
        if frame is None:
            self.state = "camera_unavailable"
            self.camera_error = "拍照时摄像头取帧失败"
            self._emit({"type": "camera_unavailable", "session_id": self.session_id,
                        "detail": self.camera_error})
            return None
        faces = self.detector.count_faces(frame)
        if faces is None:
            self._weak_mode = True
            self.last_face_at = now
            face_present = True  # 弱模式：帧正常即留证，不做面孔断言
        else:
            self._weak_mode = False
            face_present = faces > 0
            if face_present:
                self.last_face_at = now
        jpeg = self.camera.encode_jpeg(frame)
        if jpeg is None:
            return None
        return {"type": "captured", "session_id": self.session_id,
                "video_key": self.video_key, "position_seconds": self.position_seconds,
                "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now)),
                "face_present": bool(face_present), "jpeg_bytes": jpeg}


class WatchMonitorRunner:
    """后台线程驱动：每秒 tick 一次；拍照/上传失败只记日志，不阻断播放。"""

    def __init__(self, monitor: WatchMonitor, *, interval: float = 1.0,
                 on_error: Callable[[Exception], None] | None = None) -> None:
        self.monitor = monitor
        self.interval = float(interval)
        self.on_error = on_error or (lambda _exc: None)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="studycheck-watch-monitor")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.monitor.tick()
            except Exception as exc:  # 监测线程绝不能炸掉播放
                self.on_error(exc)
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


# ---------------------------------------------------------------------------
# 做作业时长（C4）：作业页打开且前台聚焦的累计秒数
# ---------------------------------------------------------------------------

class HomeworkFocusTracker:
    """做作业总时长：只累计“作业页打开且前台聚焦”的时间。

    没有现成活动记录时，调用方用打开/提交事件差驱动（open/submit 之间
    的聚焦累计）；失焦期间不累计。
    """

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self.clock = clock if clock is not None else time.time
        self.total_seconds = 0.0
        self._focused_since: float | None = None
        self._started = False

    def start(self, now: float | None = None) -> None:
        now = self.clock() if now is None else float(now)
        self._started = True
        self._focused_since = now

    def set_focused(self, focused: bool, now: float | None = None) -> None:
        now = self.clock() if now is None else float(now)
        if not self._started:
            return
        if focused and self._focused_since is None:
            self._focused_since = now
        elif not focused and self._focused_since is not None:
            self.total_seconds += max(0.0, now - self._focused_since)
            self._focused_since = None

    def stop(self, now: float | None = None) -> float:
        now = self.clock() if now is None else float(now)
        self.set_focused(False, now)
        self._started = False
        return self.total_seconds

    def elapsed(self, now: float | None = None) -> float:
        now = self.clock() if now is None else float(now)
        total = self.total_seconds
        if self._focused_since is not None:
            total += max(0.0, now - self._focused_since)
        return total
