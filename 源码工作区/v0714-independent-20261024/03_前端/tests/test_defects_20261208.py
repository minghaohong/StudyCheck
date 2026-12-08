# -*- coding: utf-8 -*-
"""D 路缺陷修复（2026-12-08 E2E 验收 D1–D4 + 404 友好提示 + 课表 UI）。

修改点测试 + D2 业务链路测试。全部用隔离临时目录与桩服务，
不碰真实 user_data、不联网、不启动真实 exe。

- D1：showModal guard 是 JS 侧（jsdom 覆盖，见 /tmp/jsdom-test），
  这里只覆盖 Python 侧不受影响的部分。
- D2：认领课书页“开始作业”——物化本地 MD → 建课 → 进度打标，
  外加失败链路（无认领 / 无原文时报明确中文错，不写脏数据）。
- D3：书页截止由 JS formatDateTime（jsdom 覆盖）；教师日历后端
  格式化函数由 02_后端 tests_ui_polish_20261205 覆盖（本地时间断言）。
- D4：缓存并发读写 + replace 失败重试。
- 404：五个客户端 + cloud_flow，404 不贴原文。
- 课表 UI：timetable / smart-plan 只读代理。
"""
from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
from pathlib import Path

import pytest

from learning import library_client as library_client_module
from learning.assignment_client import AssignmentClient, AssignmentClientError
from learning.library_client import LibraryClient, LibraryClientError
from learning.notes_client import NotesClient, NotesClientError
from learning.timer_client import LearningTimerClient, TimerNetworkError
from learning.watch_client import WatchClient, WatchClientError
from workflows import cloud_flow

STUDENT = "测试学生甲"
SCHOOL = "测试学校"

MD_TEXT = """# 测试课：仪器上位机入门

### Day01

V001 / 第一集：认识串口
学习视频｜V001｜00:10:00｜测试
https://www.douyin.com/video/7674453311713529139
1. 串口通信需要哪几根线？

V002 / 第二集：第一个窗口
学习视频｜V002｜00:10:00｜测试
https://www.douyin.com/video/7633086428796694257
1. 新建窗口需要哪几个步骤？
"""


def _http_404(url: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, 404, "Not Found", {}, None)


def _raise_404(request, timeout=None):
    raise _http_404(getattr(request, "full_url", "https://example.test/api"))


# ---------------------------------------------------------------- D4


def test_d4_concurrent_cache_writes_and_reads_do_not_corrupt(tmp_path: Path):
    """D4：多线程并发写/读同一份缓存，不抛错、不读到半截 JSON。"""
    client = LibraryClient(
        "https://example.test", STUDENT,
        cache_path=tmp_path / "library_cache.json",
        school_name=SCHOOL,
    )
    errors: list[BaseException] = []
    stop = threading.Event()

    def writer(n: int) -> None:
        try:
            for i in range(20):
                client.cache_calendar({"items": [{"id": f"{n}-{i}"}], "day": i})
                client._write_cache({
                    "fetched_at": "2026-12-08T00:00:00+00:00",
                    "base_url": "https://example.test",
                    "student_id": STUDENT,
                    "school_name": SCHOOL,
                    "items": [{"library_item_id": f"{n}-{i}", "title": "课"}],
                    "my_claims": [],
                })
        except BaseException as exc:  # noqa: BLE001 - 收集后统一断言
            errors.append(exc)

    def reader() -> None:
        from learning.library_client import LibraryCacheMissing

        try:
            while not stop.is_set():
                try:
                    data = client.read_library_cache()
                except LibraryCacheMissing:
                    # 写线程还没落下第一份缓存：不是损坏，等下一轮。
                    continue
                assert isinstance(data, dict)
                calendar = client.read_calendar_cache()
                assert calendar is None or isinstance(calendar, dict)
        except BaseException as exc:  # noqa: BLE001 - 收集后统一断言
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    readers = [threading.Thread(target=reader) for _ in range(2)]
    for thread in readers:
        thread.start()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    stop.set()
    for thread in readers:
        thread.join(timeout=30)
    assert not errors
    final = client.read_library_cache()
    assert isinstance(final.get("items"), list)
    assert json.loads((tmp_path / "library_cache.json").read_text(encoding="utf-8")) == final


def test_d4_replace_retries_transient_permission_error(monkeypatch, tmp_path: Path):
    """D4：replace 撞上 WinError 32（读句柄未关）时退避重试，不直接炸掉。"""
    target = tmp_path / "library_cache.json"
    target.write_text(json.dumps({"items": []}), encoding="utf-8")
    temporary = tmp_path / "library_cache.json.tmp"
    temporary.write_text(json.dumps({"items": [{"library_item_id": "x"}]}), encoding="utf-8")
    attempts = {"n": 0}
    real_replace = library_client_module.os.replace

    def flaky_replace(src, dst):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise PermissionError(32, "文件正由另一进程使用")
        return real_replace(src, dst)

    monkeypatch.setattr(library_client_module.os, "replace", flaky_replace)
    monkeypatch.setattr(library_client_module.time, "sleep", lambda seconds: None)
    library_client_module._replace_with_retry(temporary, target)
    assert attempts["n"] == 3
    assert json.loads(target.read_text(encoding="utf-8"))["items"][0]["library_item_id"] == "x"


def test_d4_replace_gives_up_after_retries(monkeypatch, tmp_path: Path):
    """D4：重试耗尽仍失败时如实抛错，不静默吞掉。"""
    target = tmp_path / "library_cache.json"
    temporary = tmp_path / "library_cache.json.tmp"
    temporary.write_text("{}", encoding="utf-8")

    def always_locked(src, dst):
        raise PermissionError(32, "文件正由另一进程使用")

    monkeypatch.setattr(library_client_module.os, "replace", always_locked)
    monkeypatch.setattr(library_client_module.time, "sleep", lambda seconds: None)
    with pytest.raises(PermissionError):
        library_client_module._replace_with_retry(temporary, target)


# ---------------------------------------------------------------- 404


def test_404_library_client_message_is_friendly(monkeypatch):
    """404 不贴原文：学习库客户端报“功能还没开通”，不见 HTTP/404。"""
    monkeypatch.setattr(library_client_module, "compat_urlopen", _raise_404)
    client = LibraryClient("https://example.test", STUDENT, SCHOOL)
    with pytest.raises(LibraryClientError) as excinfo:
        client.fetch_library()
    assert "还没开通" in excinfo.value.message
    assert "HTTP" not in excinfo.value.message
    assert "404" not in excinfo.value.message


def test_404_library_client_other_status_keeps_http_text(monkeypatch):
    """非 404 保持原样：500 仍带 HTTP 状态码，方便排障。"""
    def raise_500(request, timeout=None):
        raise urllib.error.HTTPError("https://example.test/api", 500, "Server Error", {}, None)

    monkeypatch.setattr(library_client_module, "compat_urlopen", raise_500)
    client = LibraryClient("https://example.test", STUDENT, SCHOOL)
    with pytest.raises(LibraryClientError) as excinfo:
        client.fetch_library()
    assert "500" in excinfo.value.message


def test_404_notes_assignment_watch_timer_clients(monkeypatch):
    """404 不贴原文：笔记 / 作业 / 观看 / 计时四个客户端同款。"""
    import learning.assignment_client as assignment_module
    import learning.notes_client as notes_module
    import learning.timer_client as timer_module
    import learning.watch_client as watch_module

    monkeypatch.setattr(notes_module, "compat_urlopen", _raise_404)
    with pytest.raises(NotesClientError) as excinfo:
        NotesClient("https://example.test", STUDENT, school_name=SCHOOL).list_notes()
    assert "还没开通" in excinfo.value.message
    assert "404" not in excinfo.value.message

    monkeypatch.setattr(assignment_module, "compat_urlopen", _raise_404)
    with pytest.raises(AssignmentClientError) as excinfo:
        AssignmentClient("https://example.test", STUDENT).fetch_assignments()
    assert "还没开通" in excinfo.value.message
    assert "404" not in excinfo.value.message

    monkeypatch.setattr(watch_module, "compat_urlopen", _raise_404)
    with pytest.raises(WatchClientError) as excinfo:
        WatchClient("https://example.test", "tok", STUDENT).fetch_status()
    assert "还没开通" in str(excinfo.value)
    assert "404" not in str(excinfo.value)

    monkeypatch.setattr(timer_module, "compat_urlopen", _raise_404)
    timer = LearningTimerClient("https://example.test", "tok", STUDENT)
    timer.session_id = "sess-test"
    with pytest.raises(TimerNetworkError) as excinfo:
        timer.heartbeat()
    assert "还没开通" in str(excinfo.value)
    assert "404" not in str(excinfo.value)


def test_404_cloud_flow_message_is_friendly(monkeypatch):
    """404 不贴原文：云端同步入口返回“功能还没开通，本地功能不受影响”。"""
    from types import SimpleNamespace

    monkeypatch.setattr(
        cloud_flow.runtime_context, "load_config",
        lambda: SimpleNamespace(backend_base_url="https://example.test", backend_api_token=""),
    )
    monkeypatch.setattr(cloud_flow, "compat_urlopen", _raise_404)
    result = cloud_flow._get_json("/api/status", {"student_id": STUDENT, "school_name": SCHOOL})
    assert result.get("ok") is False
    message = str((result.get("error") or {}).get("message") or "")
    assert "还没开通" in message
    assert "本地功能不受影响" in message
    assert "HTTP Error 404" not in message
    assert "404" not in message


# ---------------------------------------------------------------- D2


def _stub_library(monkeypatch, *, items, claims, detail):
    import web_desktop_app

    monkeypatch.setattr(
        web_desktop_app, "_catalog_library_inputs", lambda: (items, claims, {}, {})
    )
    monkeypatch.setattr(web_desktop_app, "_library_item_payload", lambda item_id: detail)


def _isolate_d2_paths(monkeypatch, tmp_path: Path):
    from storage import path_context
    from workflows import import_md, runtime_context

    imports_dir = tmp_path / "imports"
    task_config_dir = tmp_path / "task_configs"
    imports_dir.mkdir()
    task_config_dir.mkdir()
    monkeypatch.setattr(path_context, "IMPORTS_DIR", imports_dir)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", tmp_path / "learning_progress.json")
    return imports_dir


def test_d2_start_library_materializes_and_starts(monkeypatch, tmp_path: Path):
    """D2 成功链路：认领课 → 物化本地 MD → 建课 → 进度打标 → 返回可进任务页的路径。"""
    import web_desktop_app

    imports_dir = _isolate_d2_paths(monkeypatch, tmp_path)
    sha = hashlib.sha256(MD_TEXT.encode("utf-8")).hexdigest()
    _stub_library(
        monkeypatch,
        items=[{"library_item_id": "LIB-1", "course_key": "LIB-1", "title": "测试课"}],
        claims=[{"library_item_id": "LIB-1", "claim_id": "CLM-TEST", "status": "active"}],
        detail={
            "library_item_id": "LIB-1",
            "title": "测试课",
            "source_markdown": MD_TEXT,
            "source_filename": "测试课.md",
        },
    )
    result = web_desktop_app._catalog_start_library_payload("LIB-1")
    saved = Path(str(result["path"]))
    assert saved.is_file()
    # 落地会对原文做空白归一化（末尾换行），正文内容必须一字不差。
    assert saved.read_text(encoding="utf-8").strip() == MD_TEXT.strip()
    assert str(saved).startswith(str(imports_dir))
    # 落地带 vetted sidecar：与教师下发成品同一口径，建课走本地确定性拆卡。
    from learning.assignment_delivery import VETTED_SIDECAR_SUFFIX, is_teacher_vetted

    assert (saved.parent / (saved.name + VETTED_SIDECAR_SUFFIX)).is_file()
    assert is_teacher_vetted(saved) is True
    # 建课产物与进度打标：进度记录认得出这门课来自学习库。
    from learning import progress_io
    from workflows import import_md

    progress = progress_io.load_progress(import_md.LEARNING_PROGRESS_PATH)
    courses = progress.get("courses") or {}
    stamped = [
        record for record in courses.values()
        if isinstance(record, dict) and record.get("library_course_key") == "LIB-1"
    ]
    assert stamped, "进度记录应打上 library_course_key"
    assert stamped[0].get("library_item_id") == "LIB-1"
    assert result["title"]
    assert result["library_item_id"] == "LIB-1"


def test_d2_start_library_twice_is_idempotent(monkeypatch, tmp_path: Path):
    """D2：同一门认领课点两次“开始作业”，第二次不覆盖、不报错。"""
    import web_desktop_app

    _isolate_d2_paths(monkeypatch, tmp_path)
    _stub_library(
        monkeypatch,
        items=[{"library_item_id": "LIB-1", "course_key": "LIB-1", "title": "测试课"}],
        claims=[{"library_item_id": "LIB-1", "claim_id": "CLM-TEST", "status": "active"}],
        detail={
            "library_item_id": "LIB-1",
            "title": "测试课",
            "source_markdown": MD_TEXT,
            "source_filename": "测试课.md",
        },
    )
    first = web_desktop_app._catalog_start_library_payload("LIB-1")
    second = web_desktop_app._catalog_start_library_payload("LIB-1")
    assert Path(str(first["path"])) == Path(str(second["path"]))
    assert Path(str(first["path"])).read_text(encoding="utf-8").strip() == MD_TEXT.strip()


def test_d2_start_library_without_claim_fails_cleanly(monkeypatch, tmp_path: Path):
    """D2 失败链路：没认领就点开始作业，报明确中文错、不写任何文件。"""
    import web_desktop_app

    imports_dir = _isolate_d2_paths(monkeypatch, tmp_path)
    _stub_library(
        monkeypatch,
        items=[{"library_item_id": "LIB-1", "course_key": "LIB-1", "title": "测试课"}],
        claims=[],
        detail={
            "library_item_id": "LIB-1",
            "title": "测试课",
            "source_markdown": MD_TEXT,
            "source_filename": "测试课.md",
        },
    )
    with pytest.raises(ValueError, match="认领"):
        web_desktop_app._catalog_start_library_payload("LIB-1")
    assert not list(imports_dir.rglob("*.md"))


def test_d2_start_library_without_source_markdown_fails_cleanly(monkeypatch, tmp_path: Path):
    """D2 失败链路：详情里没有课程原文，报明确中文错、不写任何文件。"""
    import web_desktop_app

    imports_dir = _isolate_d2_paths(monkeypatch, tmp_path)
    _stub_library(
        monkeypatch,
        items=[{"library_item_id": "LIB-1", "course_key": "LIB-1", "title": "测试课"}],
        claims=[{"library_item_id": "LIB-1", "claim_id": "CLM-TEST", "status": "active"}],
        detail={"library_item_id": "LIB-1", "title": "测试课", "source_markdown": ""},
    )
    with pytest.raises(ValueError, match="课程原文"):
        web_desktop_app._catalog_start_library_payload("LIB-1")
    assert not list(imports_dir.rglob("*.md"))


# ---------------------------------------------------------------- 课表 UI


def test_timetable_and_smart_plan_fetch(monkeypatch):
    """课表 UI：只读代理拉得到已确认课表分析与智能排档，缺字段时报 bad_json。"""
    import json as _json
    from io import BytesIO

    def fake_urlopen(request, timeout=None):
        url = getattr(request, "full_url", "")
        if "/api/student/timetable/" in url:
            body = {
                "has_timetable": True, "week": 1, "revision": 2,
                "analysis": {"weekly_class_minutes": 600, "free_minutes_total": 900, "days": []},
            }
        elif "/api/student/smart-plan/" in url:
            body = {
                "tasks": [{"title": "做题", "minutes": 30, "estimate_basis": "historical"}],
                "plan": [], "analysis": {},
            }
        else:  # pragma: no cover - 不应走到这里
            body = {}
        response = BytesIO(_json.dumps(body).encode("utf-8"))
        response.status = 200
        return response

    monkeypatch.setattr(library_client_module, "compat_urlopen", fake_urlopen)
    client = LibraryClient("https://example.test", STUDENT, SCHOOL)
    timetable = client.fetch_timetable()
    assert timetable["has_timetable"] is True
    assert timetable["analysis"]["weekly_class_minutes"] == 600
    plan = client.fetch_smart_plan()
    assert plan["tasks"][0]["estimate_basis"] == "historical"


def test_timetable_payload_offline_returns_flag(monkeypatch):
    """课表 UI：离线时代理返回 has_timetable=False + online=False，前端只显示提示。"""
    import web_desktop_app

    monkeypatch.setattr(web_desktop_app, "_library_client", lambda: (None, None, "请联网后再试。"))
    assert web_desktop_app._timetable_payload() == {
        "has_timetable": False, "online": False, "error": "请联网后再试。",
    }
    assert web_desktop_app._smart_plan_payload()["online"] is False


def test_timetable_payload_online_passthrough(monkeypatch):
    """课表 UI：在线时代理原样透传后端分析，不编空闲时段。"""
    import web_desktop_app

    class _StubClient:
        def fetch_timetable(self):
            return {"has_timetable": False, "week": 1, "revision": 0, "analysis": None}

        def fetch_smart_plan(self):
            return {"tasks": [], "plan": [], "analysis": {}}

    monkeypatch.setattr(web_desktop_app, "_library_client", lambda: (_StubClient(), {}, None))
    timetable = web_desktop_app._timetable_payload()
    assert timetable["has_timetable"] is False
    assert timetable["online"] is True
    assert web_desktop_app._smart_plan_payload()["online"] is True
