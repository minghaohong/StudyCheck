"""解析与下载分离：真实桌面入口、工作流、下载服务及落盘状态验证。"""
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import desktop_app
from desktop_app import HomeworkDesktopApp
from desktop.download_controller import DownloadController
from learning import md_parser, video_items
from services import video_service
from workflows import course_view, download_video, runtime_context, task_config_generate
from studycheck.course_workflow import _write_task_config


class Value:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Button:
    def configure(self, **kwargs):
        self.__dict__.update(kwargs)


class Runner:
    @staticmethod
    def call_soon(callback, *args, **kwargs):
        return callback(*args, **kwargs)

    run_thread = call_soon
    set_attr = staticmethod(setattr)

    @staticmethod
    def set_var(var, value):
        var.set(value)


class App:
    # 使用实际桌面业务方法；仅替换窗口控件、线程调度和对话框边界。
    _learning_task_ready = HomeworkDesktopApp._learning_task_ready
    _learning_item_openable = staticmethod(HomeworkDesktopApp._learning_item_openable)
    _refresh_learning_action_buttons = HomeworkDesktopApp._refresh_learning_action_buttons
    _refresh_next_step_text = HomeworkDesktopApp._refresh_next_step_text
    _learning_md_load_worker = HomeworkDesktopApp._learning_md_load_worker
    _finish_learning_md_load = HomeworkDesktopApp._finish_learning_md_load
    start_video_download = HomeworkDesktopApp.start_video_download
    parse_selected_learning_md = HomeworkDesktopApp.parse_selected_learning_md
    choose_learning_md = HomeworkDesktopApp.choose_learning_md

    def __init__(self, path):
        self.learning_md_path = Value(str(path))
        self.learning_day_scope = Value(video_items.LEARNING_ALL_DAYS_KEY)
        self.learning_storage_dir = Value(str(video_service.downloads_dir()))
        self.video_cookie_mode = Value("")
        self.video_download_status = Value()
        self.next_step_text = Value()
        self.learning_progress_text = Value()
        self.learning_md_loading = False
        self.learning_md_pending_parse = True
        self.learning_md_cancel_event = threading.Event()
        self.video_download_running = False
        self.douyin_cookie_capture_running = False
        self.codex_probe_timeout_seconds = 1
        self.task_runner = Runner()
        self.messages = []
        self.logs = []
        self.course = None
        self.download_controller = DownloadController(self)
        for name in ("learning_video_download_button", "learning_md_parse_button", "learning_play_button", "student_submit_button", "learning_md_cancel_button"):
            setattr(self, name, Button())

    def _current_learning_md(self):
        return Path(self.learning_md_path.get())

    def _update_blocks_core_actions(self, **kwargs):
        return False

    def _selected_learning_item(self, **kwargs):
        return None

    def _current_video_cookie_value(self):
        return ""

    def _current_video_cookies_file(self):
        return ""

    def refresh_learning_video_list_from_course(self, course):
        self.course = course

    def schedule_learning_video_list_refresh(self, **kwargs):
        self.course = course_view.get_learning_course(self._current_learning_md(), sync=True)

    def _finish_learning_md_load_failed(self, exc, path=None):
        raise AssertionError(f"解析失败：{exc}") from exc

    def _show_warning(self, *args):
        self.messages.append(args)

    _show_info = _show_warning

    def _show_error(self, *args):
        raise AssertionError(args)

    def _append_log(self, message):
        self.logs.append(message)

    _append_user_log = _append_log

    def __getattr__(self, name):
        if name in {"_set_learning_error", "_refresh_learning_day_options", "_refresh_learning_requirements_summary", "_save_ui_state", "refresh_current_result_availability", "_set_busy", "refresh_learning_storage_text", "after_cancel"}:
            return lambda *args, **kwargs: None
        if name == "after":
            return lambda *args: "timer"
        raise AttributeError(name)


@pytest.fixture
def scenario(isolated_runtime, monkeypatch):
    path = isolated_runtime / "任务.md"
    douyin = "https://www.douyin.com/video/7641831765677460776"
    bili = "https://www.bilibili.com/video/BV1sqNb6TEss/"
    path.write_text(f"# 测试课程\n\nDay01\n\n{douyin}\n\n{bili}\n\n作业填写项：\n- 学习总结：写出核心内容。\n", encoding="utf-8")
    state = {"offline": True, "codex": 0, "bili": 0, "douyin": 0, "verify": 0}

    def generate(markdown_path, **kwargs):
        state["codex"] += 1
        # 模拟 Codex 返回数据，随后仍经过正式 write_task_config/课程初始化。
        _write_task_config(markdown_path, "测试课程")
        config_path = runtime_context.task_config_path_for_markdown(markdown_path)
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config_path.unlink()
        return config

    def verify(url, cookies):
        state["verify"] += 1
        if state["offline"]:
            return {"ok": False, "failure_reason": "temporary_network_error", "error": "网络连接失败", "detail": "代理不可用", "suggestion": "关闭代理后点击下载视频", "needs_cookie_refresh": False}
        return {"ok": True, "download_url": url}

    def douyin_download(url, folder, *args, **kwargs):
        state["douyin"] += 1
        target = folder / "video.mp4"
        target.write_bytes(b"isolated douyin media")
        return {"ok": True, "files": [str(target)], "title": "抖音测试"}

    class Downloader:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=True):
            state["bili"] += 1
            target = Path(self.options["outtmpl"].replace("%(ext)s", "mp4"))
            target.write_bytes(b"isolated bili media")
            return {"title": "B站测试", "filepath": str(target)}

    monkeypatch.setattr(task_config_generate, "generate_with_codex", generate)
    monkeypatch.setattr(desktop_app.codex_setup, "require_structured_json_ready", lambda **kwargs: {"ok": True})
    monkeypatch.setattr(video_service, "load_douyin_cookie_dict_with_source", lambda *args, **kwargs: {"cookies": {"test": "isolated"}})
    monkeypatch.setattr(video_service, "validate_douyin_cookies", lambda cookies: (True, []))
    monkeypatch.setattr(video_service, "verify_douyin_download_ready", verify)
    monkeypatch.setattr(video_service, "download_douyin_learning_item", douyin_download)
    monkeypatch.setattr(video_service, "check_downloader_available", lambda: {"ok": True})
    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=Downloader))
    monkeypatch.setattr(download_video, "count_running_processes", lambda *args: 0)
    monkeypatch.setattr("desktop.download_controller._douyin_capture_ui_log", lambda *args: None)
    monkeypatch.setattr(desktop_app.messagebox, "showinfo", lambda *args: None)
    app = App(path)
    return app, state, douyin, bili


def test_parse_then_partial_failure_cache_retry_and_missing_file(scenario, monkeypatch):
    app, state, douyin, bili = scenario
    app._learning_md_load_worker(app._current_learning_md(), True)
    assert state["codex"] == 1
    assert state["verify"] == state["bili"] == state["douyin"] == 0
    assert app._learning_task_ready()
    assert app.learning_video_download_button.state == "normal"
    assert "下载视频" in app.video_download_status.get()
    assert not list(video_service.downloads_dir().rglob("*.mp4"))

    app.start_video_download()
    assert not app.video_download_running
    assert state["bili"] == 1 and state["douyin"] == 0
    assert app.learning_video_download_button.state == "normal"
    assert any("网络连接失败" in str(message) for message in app.messages)
    items = {item["url"]: item for item in app.course["items"]}
    assert not items[douyin].get("inactive_reason")
    media = Path(items[bili]["files"][0])
    before = (media.read_bytes(), media.stat().st_mtime_ns)
    answer = Path(items[bili]["task_dir"]) / "homework" / "student_work.json"
    answer.parent.mkdir(exist_ok=True)
    answer.write_text('{"学习总结":"已填写的答案"}', encoding="utf-8")
    answer_before = answer.read_bytes()

    def forbidden(*args, **kwargs):
        raise AssertionError("缓存解析/下载不允许调用 Codex")

    monkeypatch.setattr(task_config_generate, "generate_with_codex", forbidden)
    monkeypatch.setattr(desktop_app.codex_setup, "require_structured_json_ready", forbidden)
    app._learning_md_load_worker(app._current_learning_md(), True)
    assert state["bili"] == 1 and state["douyin"] == 0
    state["offline"] = False
    app.start_video_download()
    assert state["bili"] == 1 and state["douyin"] == 1
    assert (media.read_bytes(), media.stat().st_mtime_ns) == before
    assert answer.read_bytes() == answer_before
    assert len(list(video_service.downloads_dir().rglob("*.mp4"))) == 2
    assert all(item.get("files") for item in app.course["items"])
    assert any(message[0] == "视频下载完成" for message in app.messages)

    # 本地成功文件应跳过平台预检；删掉 B 站文件后只补 B 站。
    monkeypatch.setattr(video_service, "verify_douyin_download_ready", forbidden)
    monkeypatch.setattr(video_service, "load_douyin_cookie_dict_with_source", forbidden)
    app.start_video_download()
    assert state["bili"] == state["douyin"] == 1
    media.unlink()
    app.start_video_download()
    assert state["bili"] == 2 and state["douyin"] == 1
    assert media.is_file() and answer.read_bytes() == answer_before


def test_download_requires_current_parse_and_busy_blocks_parse(scenario, monkeypatch):
    app, state, _, _ = scenario
    messages = []
    monkeypatch.setattr(desktop_app.messagebox, "showinfo", lambda *args: messages.append(args))
    app.start_video_download()
    assert state["verify"] == 0 and messages[-1][0] == "请先解析 md"
    app._learning_md_load_worker(app._current_learning_md(), True)
    app.video_download_running = True
    app._refresh_learning_action_buttons()
    assert app.learning_video_download_button.state == "disabled"
    assert app.learning_md_parse_button.state == "disabled"
    app.parse_selected_learning_md()
    app.choose_learning_md()
    assert state["codex"] == 1
    app.video_download_running = False
    path = app._current_learning_md()
    path.write_text(path.read_text(encoding="utf-8") + "\n新增要求\n", encoding="utf-8")
    app.start_video_download()
    assert messages[-1][0] == "请先解析 md" and state["verify"] == 0


def test_pending_items_retain_cleanup_and_inactive_protection(scenario):
    app, state, douyin, bili = scenario
    app._learning_md_load_worker(app._current_learning_md(), True)
    course = app.course
    items = md_parser.extract_video_items(app._current_learning_md())
    course["items"][0]["inactive_reason"] = "invalid_video_link"
    pending = video_service.pending_download_items(app._current_learning_md(), course, items, video_items.LEARNING_ALL_DAYS_KEY)
    assert douyin not in [item["url"] for item in pending]
    course["cleanup_protected_urls"] = [bili]
    assert video_service.pending_download_items(app._current_learning_md(), course, items, video_items.LEARNING_ALL_DAYS_KEY) == []
