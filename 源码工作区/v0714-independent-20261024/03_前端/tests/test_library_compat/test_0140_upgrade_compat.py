"""StudyCheck 0.14.0 Phase 1: 旧版 user_data 升级兼容实测（PLAN §7.1，6 步）。

fixture 是一份手造的“旧版” user_data：2 门进行中课程的部分进度、2 份
Codex 解析的 task_config（source_policy 为当前策略、generated_by 为旧版
Codex 值）、imports 下 2 份旧 MD、homework.db 里 1 条已提交记录、1 份旧版
Assignment 缓存。学生姓名/学校一律用合成值（测试学生甲 / 测试学校），
不含任何真实学生姓名学号；81 份真实学生作业 zip 与续学作业 MD 不进本文件。

6 步与用例的对应关系：
1. 旧版快照 —— test_old_snapshot_values_recorded
2. 模拟更新 —— 本文件跑在 0.14.0 代码上，只换代码、不动 user_data
3. 打开 —— test_open_state_returns_old_data_unchanged（/api/state 的
   载荷就是 web_desktop.state.snapshot() 的返回值，do_GET 只做 json 透传）
4. 接着做 —— test_continue_watch_marks_progress_plus_one、
   test_continue_submit_self_check_local_and_queued
5. 认领新链 —— test_claim_cppqt_via_client_stub（客户端侧，桩服务按已落盘
   的服务端契约应答；真后端全链路见落盘联调重跑 http-test.py + proxy-test.py）
   与 test_library_cache_separate_from_state_cache
6. 改名/移动回归 —— test_rename_relinks_old_progress_by_content

硬约束（PLAN §6.2-6.3）：本文件不改 LEARNING_TASK_CONFIG_SOURCE_POLICY、
learning_course_key / learning_course_content_key 算法、task_config 文件名
与目录；不删 learning_task_configs/ 下任何文件；不给旧 task_config 补默认值。
"""
from __future__ import annotations

import hashlib
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from learning import course_adoption, day_submit_store, progress_io, progress_store
from learning.library_client import LibraryClient, LibraryClientError
from services import video_service
from storage import path_context, runtime_utils, submission_store
from web_desktop import state as desktop_state
from workflows import assignment_sync, course_view, runtime_context

STUDENT = "测试学生甲"
SCHOOL = "测试学校"

MD_A_TEXT = """# 旧版课程甲：仪器上位机入门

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

MD_B_TEXT = """# 旧版课程乙：焊接基础

### Day01

V001 / 第一集：认识烙铁
学习视频｜V001｜00:10:00｜测试
https://www.douyin.com/video/7674453311713529140
1. 烙铁使用前要检查什么？

V002 / 第二集：第一道焊点
学习视频｜V002｜00:10:00｜测试
https://www.douyin.com/video/7633086428796694258
1. 合格焊点长什么样？
"""

URL_A1 = "https://www.douyin.com/video/7674453311713529139"
URL_A2 = "https://www.douyin.com/video/7633086428796694257"
URL_B1 = "https://www.douyin.com/video/7674453311713529140"
URL_B2 = "https://www.douyin.com/video/7633086428796694258"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _video_id(url: str) -> str:
    return runtime_utils.learning_video_id(url)


def _full_session() -> dict[str, object]:
    return {
        "session_id": "s1",
        "started_at": "2026-12-01 10:00:00",
        "updated_at": "2026-12-01 10:10:00",
        "last_event": "complete",
        "duration_seconds": 600,
        "watched_seconds": 600,
        "max_position_seconds": 600,
        "last_position_seconds": 600,
        "completed_at": "2026-12-01 10:10:00",
    }


def _item(url: str, index: int, task_dir: Path, completed: bool) -> dict[str, object]:
    sessions = {"s1": _full_session()} if completed else {}
    item: dict[str, object] = {
        "url": url,
        "title": "第 %d 集" % index,
        "index": index,
        "video_number": index,
        "day_key": "Day01",
        "day_label": "第 1 天",
        "task_dir": str(task_dir),
        "completed": completed,
        "completed_at": "2026-12-01 10:10:00" if completed else "",
        "watch_sessions": sessions,
        "homework_status": "not_started",
    }
    item["watch_summary"] = progress_io.compute_watch_summary(item)
    return item


def _config_payload(md: Path, tasks: list[dict[str, object]]) -> dict[str, object]:
    return {
        "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "generated_by": "codex",
        "source_content_key": runtime_utils.learning_course_content_key(
            md, submission_store.file_sha256
        ),
        "source_markdown_path": str(md),
        "video_tasks": tasks,
        "homework_fields": [
            {"key": "Day01_q1", "label": "第 1 题"},
            {"key": "Day01_q2", "label": "第 2 题"},
        ],
    }


def _build_old_user_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """造一份“旧版” user_data，全部指到临时目录，绝不碰真实 user_data。"""
    root = tmp_path / "user_data"
    subdirs = {
        "imports": root / "imports",
        "downloads": root / "downloads",
        "data": root / "data",
        "config": root / "config",
        "reports": root / "reports",
        "logs": root / "logs",
        "runtime": root / "runtime",
    }
    for folder in subdirs.values():
        folder.mkdir(parents=True, exist_ok=True)
    config_dir = subdirs["data"] / "learning_task_configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    constants = {
        "imports": "IMPORTS_DIR",
        "downloads": "DOWNLOADS_DIR",
        "data": "DATA_DIR",
        "config": "CONFIG_DIR",
        "reports": "REPORTS_DIR",
        "logs": "LOGS_DIR",
        "runtime": "USER_RUNTIME_DIR",
    }
    for name, constant in constants.items():
        monkeypatch.setattr(path_context, constant, subdirs[name])
        monkeypatch.setitem(path_context._USER_DATA_SUBDIRS, name, subdirs[name])
    monkeypatch.setattr(path_context, "USER_DATA_DIR", root)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", subdirs["config"] / "ui_state.json")
    data_dir = subdirs["data"]
    progress_path = data_dir / "learning_progress.json"
    db_path = data_dir / "homework.db"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(runtime_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(runtime_context, "DB_PATH", db_path)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", subdirs["downloads"])

    md_a = subdirs["imports"] / "old-course-a-aaaaaaaaaa.md"
    md_b = subdirs["imports"] / "old-course-b-bbbbbbbbbb.md"
    md_a.write_text(MD_A_TEXT, encoding="utf-8")
    md_b.write_text(MD_B_TEXT, encoding="utf-8")

    key_a = runtime_utils.learning_course_key(md_a)
    key_b = runtime_utils.learning_course_key(md_b)
    tasks_a = [
        {"video_id": _video_id(URL_A1), "title": "第 1 集", "url": URL_A1, "duration_seconds": 600},
        {"video_id": _video_id(URL_A2), "title": "第 2 集", "url": URL_A2, "duration_seconds": 600},
    ]
    tasks_b = [
        {"video_id": _video_id(URL_B1), "title": "第 1 集", "url": URL_B1, "duration_seconds": 600},
        {"video_id": _video_id(URL_B2), "title": "第 2 集", "url": URL_B2, "duration_seconds": 600},
    ]
    cfg_a_path = config_dir / ("%s_%s" % (key_a, runtime_context.LEARNING_TASK_CONFIG_NAME))
    cfg_b_path = config_dir / ("%s_%s" % (key_b, runtime_context.LEARNING_TASK_CONFIG_NAME))
    cfg_a_path.write_text(json.dumps(_config_payload(md_a, tasks_a), ensure_ascii=False), encoding="utf-8")
    cfg_b_path.write_text(json.dumps(_config_payload(md_b, tasks_b), ensure_ascii=False), encoding="utf-8")

    def _course(md: Path, key: str, title: str, updated_at: str, first_done: bool) -> dict[str, object]:
        url1 = URL_A1 if md == md_a else URL_B1
        url2 = URL_A2 if md == md_a else URL_B2
        vid1 = _video_id(url1)
        vid2 = _video_id(url2)
        base = data_dir / "tasks" / key
        task1 = base / vid1
        task2 = base / vid2
        task1.mkdir(parents=True, exist_ok=True)
        task2.mkdir(parents=True, exist_ok=True)
        return {
            "title": title,
            "markdown_path": str(md),
            "content_key": runtime_utils.learning_course_content_key(md, submission_store.file_sha256),
            "updated_at": updated_at,
            "items": {
                vid1: _item(url1, 1, task1, first_done),
                vid2: _item(url2, 2, task2, False),
            },
        }

    progress = {
        "version": 2,
        "courses": {
            key_a: _course(md_a, key_a, "旧版课程甲", "2026-12-01 10:00:00", True),
            key_b: _course(md_b, key_b, "旧版课程乙", "2026-11-30 10:00:00", False),
        },
    }
    progress_path.write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")

    (subdirs["config"] / "ui_state.json").write_text(
        json.dumps(
            {"student_name": STUDENT, "school_name": SCHOOL, "learning_md_path": str(md_a)},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cache_path = assignment_sync.default_cache_path()
    assert cache_path is not None
    cache_path.write_text(
        json.dumps(
            {
                "student_id": STUDENT,
                "school_name": SCHOOL,
                "assignments": [
                    {
                        "assignment_id": "ASG-OLD-001",
                        "title": "必修：仪器上位机C++与Qt",
                        "task_version": 1,
                        "priority": 50,
                        "deadline_at": "2026-12-20T00:00:00+08:00",
                        "opens_at": "2026-11-20T00:00:00+08:00",
                        "status": "published",
                        "estimated_minutes": 120,
                        "local_path": "",
                        "groups": [],
                    },
                    {
                        "assignment_id": "ASG-OLD-002",
                        "title": "必修：焊接基础",
                        "task_version": 1,
                        "priority": 50,
                        "deadline_at": "2026-12-21T00:00:00+08:00",
                        "opens_at": "2026-11-20T00:00:00+08:00",
                        "status": "published",
                        "estimated_minutes": 90,
                        "local_path": "",
                        "groups": [],
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    submission_store.init_db(db_path, lambda: None)
    saved, _dup = submission_store.save_submission_dedup(
        db_path,
        {
            "id": "oldsub0001",
            "student_name": STUDENT,
            "student_id": STUDENT,
            "class_name": "测试班",
            "school_name": SCHOOL,
            "assignment_name": "第1周 Day01",
            "source_path": str(md_a),
            "zip_path": "",
            "shared_path": "",
            "package_size": 0,
            "package_sha256": "",
            "content_sha256": "",
            "status": "submitted",
            "self_check_json": json.dumps({"passed": True, "summary": "通过"}),
            "teacher_check_json": "",
            "teacher_note": "",
            "created_at": "2026-12-01 10:20:00",
            "updated_at": "2026-12-01 10:20:00",
            "review_upload_json_path": str(data_dir / "reports" / "upload_oldsub0001.json"),
            "cloud_receipt_json": json.dumps({"submission_id": "9681a59e318c", "version": 3}),
            "cloud_status": "received",
            "cloud_submitted_at": "2026-12-01 10:21:00",
        },
    )
    return {
        "root": root,
        "data_dir": data_dir,
        "config_dir": config_dir,
        "md_a": md_a,
        "md_b": md_b,
        "key_a": key_a,
        "key_b": key_b,
        "cfg_a_path": cfg_a_path,
        "cfg_b_path": cfg_b_path,
        "progress_path": progress_path,
        "db_path": db_path,
        "cache_path": cache_path,
        "vid_a1": _video_id(URL_A1),
        "vid_a2": _video_id(URL_A2),
        "old_submission_id": str(saved["id"]),
        "content_key_a": runtime_utils.learning_course_content_key(md_a, submission_store.file_sha256),
    }


# --------------------------------------------------------------------------- #
# 步骤 1：旧版快照（哈希 / 数值）
# --------------------------------------------------------------------------- #


def test_old_snapshot_values_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """步骤 1：旧版 user_data 的关键值先记下来，后面每一步都拿它对照。"""
    env = _build_old_user_data(tmp_path, monkeypatch)

    progress = progress_store.load_progress()
    course_a = progress["courses"][env["key_a"]]
    completed = sum(1 for item in course_a["items"].values() if item.get("completed"))
    assert completed == 1, "课程甲旧进度应为 1/2 完成"
    assert len(course_a["items"]) == 2
    assert len(progress["courses"]) == 2, "旧进度含 2 门进行中课程"
    config = runtime_context.load_task_config(env["md_a"])
    assert config["source_content_key"] == env["content_key_a"]
    assert len(config["video_tasks"]) == 2
    assert sorted(p.name for p in env["root"].joinpath("imports").iterdir()) == [
        "old-course-a-aaaaaaaaaa.md",
        "old-course-b-bbbbbbbbbb.md",
    ]
    assert env["old_submission_id"] == "oldsub0001"


# --------------------------------------------------------------------------- #
# 步骤 3：打开（/api/state 载荷 = state.snapshot()）
# --------------------------------------------------------------------------- #


def test_open_state_returns_old_data_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """步骤 3：打开后旧进度、旧配置、旧课程清单、进行中任务、旧提交都在原位。"""
    env = _build_old_user_data(tmp_path, monkeypatch)
    progress_before = _sha(env["progress_path"])
    cfg_a_before = _sha(env["cfg_a_path"])
    cfg_b_before = _sha(env["cfg_b_path"])

    snap = desktop_state.snapshot()

    assert snap["course"]["completed_count"] == 1
    assert snap["course"]["total_count"] == 2
    assert snap["course"]["percent"] == 50
    assert snap["course"]["markdown_missing"] is False
    assert snap["course"]["task_config_missing"] is False
    assert [item["id"] for item in snap["course"]["items"]] == [env["vid_a1"], env["vid_a2"]]
    titles = [a["assignment_id"] for a in snap["assignments"]]
    assert titles == ["ASG-OLD-001", "ASG-OLD-002"], "进行中必修任务仍在“我的任务”里"
    assert all(a["status"] == "published" for a in snap["assignments"])
    assert any(
        row["submission_id"] == "oldsub0001" and row["assignment_name"] == "第1周 Day01"
        for row in snap["results"]
    ), "旧提交仍在结果卡片里，且 submission_id 是本地 id"
    assert _sha(env["progress_path"]) == progress_before, "只读打开不许改 learning_progress.json"
    assert _sha(env["cfg_a_path"]) == cfg_a_before
    assert _sha(env["cfg_b_path"]) == cfg_b_before


# --------------------------------------------------------------------------- #
# 步骤 4：接着做（看一集 +1、自查、本地落库、待上传队列）
# --------------------------------------------------------------------------- #


def test_continue_watch_marks_progress_plus_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """步骤 4a：看完一集，进度 +1 且落盘（1/2 → 2/2）。"""
    env = _build_old_user_data(tmp_path, monkeypatch)

    result = progress_store.record_video_watch(
        env["md_a"],
        env["vid_a2"],
        {
            "event": "complete",
            "session_id": "s2",
            "duration_seconds": 600,
            "watched_seconds": 600,
            "position_seconds": 600,
        },
    )
    assert result["ok"] is True, result
    assert result["completed"] is True
    assert result["watch_summary"]["effective_watch_ratio"] == 1.0
    assert result["watch_summary"]["max_position_ratio"] == 1.0

    on_disk = json.loads(env["progress_path"].read_text(encoding="utf-8"))
    course_a = on_disk["courses"][env["key_a"]]
    assert course_a["items"][env["vid_a2"]]["completed"] is True
    assert sum(1 for item in course_a["items"].values() if item.get("completed")) == 2
    snap = desktop_state.snapshot()
    assert snap["course"]["completed_count"] == 2
    assert snap["course"]["percent"] == 100


def test_continue_submit_self_check_local_and_queued(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """步骤 4b：交一次作业——自查 → 本地落库 → 进待上传队列；旧提交原样不动。"""
    env = _build_old_user_data(tmp_path, monkeypatch)

    old_homework = progress_store.save_video_homework(
        env["md_a"], env["vid_a1"], {"Day01_q1": "旧答案一", "Day01_q2": "旧答案二"}
    )
    old_json_path = Path(old_homework["saved_homework_files"]["json"])
    assert old_json_path.is_file()
    old_json_bytes = old_json_path.read_bytes()

    config = runtime_context.load_task_config(env["md_a"])
    progress = progress_store.load_progress()
    item_a2 = progress["courses"][env["key_a"]]["items"][env["vid_a2"]]

    saved = progress_store.save_video_homework(
        env["md_a"], env["vid_a2"], {"Day01_q1": "新答案一", "Day01_q2": "新答案二"}
    )
    assert saved["ok"] is True, saved
    new_json = json.loads(Path(saved["saved_homework_files"]["json"]).read_text(encoding="utf-8"))
    assert new_json["answers"]["Day01_q1"] == "新答案一"
    assert Path(saved["saved_homework_files"]["markdown"]).is_file()

    assert day_submit_store.mark_self_check_passed(item_a2, config) is True
    state_files = list(env["data_dir"].glob("self_check_state/*.json"))
    assert len(state_files) == 1
    assert json.loads(state_files[0].read_text(encoding="utf-8"))["passed"] is True

    submission_store.save_submission_dedup(
        env["db_path"],
        {
            "id": "newsub0002",
            "student_name": STUDENT,
            "student_id": STUDENT,
            "class_name": "测试班",
            "school_name": SCHOOL,
            "assignment_name": "第1周 Day02",
            "source_path": str(env["md_a"]),
            "zip_path": "",
            "shared_path": "",
            "package_size": 0,
            "package_sha256": "",
            "content_sha256": "",
            "status": "self_check_passed",
            "self_check_json": json.dumps({"passed": True, "summary": "通过"}),
            "teacher_check_json": "",
            "teacher_note": "",
            "created_at": "2026-12-04 01:00:00",
            "updated_at": "2026-12-04 01:00:00",
            "review_upload_json_path": "",
            "cloud_receipt_json": "",
            "cloud_status": "",
            "cloud_submitted_at": "",
        },
    )
    snap = desktop_state.snapshot()
    assert snap["sync_queue"]["pending_count"] == 1, "新提交应进待上传队列"
    assert snap["sync_queue"]["submission_ids"] == ["newsub0002"]
    assert any(row["submission_id"] == "oldsub0001" for row in snap["results"])
    assert old_json_path.read_bytes() == old_json_bytes, "旧作业文件不许被新提交覆盖"


# --------------------------------------------------------------------------- #
# 步骤 5：认领新链（客户端侧，桩服务按已落盘服务端契约应答）
# --------------------------------------------------------------------------- #

CPP_QT = {
    "library_item_id": "cpp-qt-124",
    "title": "仪器上位机C++与Qt",
    "course_key": "cpp-qt-124",
    "episode_count": 124,
    "estimated_hours": 8.0,
    "difficulty": "B",
    "audience_text": "测试学生",
    "default_days": 14,
    "status": "listed",
}
OTHER_ITEMS = [
    dict(CPP_QT, library_item_id="laser-oct-276", title="激光焊接到OCT", course_key="laser-oct-276", episode_count=276),
    dict(CPP_QT, library_item_id="optics-b-92", title="光学路线B", course_key="optics-b-92", episode_count=92),
    dict(CPP_QT, library_item_id="pcb-143", title="PCB143", course_key="pcb-143", episode_count=143),
]


def _make_stub_server():
    """按已落盘服务端契约应答的桩：认领 201、重复认领幂等、第 4 门 409。"""
    stub_state: dict[str, object] = {"claims": [], "last_claim_body": None, "claimed": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def _send(self, status: int, payload: dict[str, object]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/library/":
                self._send(200, {"items": [CPP_QT] + OTHER_ITEMS})
            elif path == "/api/library/cpp-qt-124/":
                self._send(200, {"item": dict(CPP_QT, source_markdown="# C++Qt", cards=124, days_choices=[7, 14, 21, 28])})
            elif path == "/api/library/my-claims/":
                self._send(200, {"claims": stub_state["claims"]})
            else:
                self._send(404, {"error": {"code": "not_found", "message": "无此条目"}})

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length else {}
            if self.headers.get("Authorization") != "Bearer tok-test":
                self._send(401, {"error": {"code": "unauthorized", "message": "缺少令牌"}})
                return
            if path == "/api/library/cpp-qt-124/claim":
                stub_state["last_claim_body"] = body
                if stub_state["claimed"]:
                    self._send(200, {"already_claimed": True, "claim_id": "CLM-TEST-0001", "assignment_id": "ASG-TEST-0001"})
                    return
                stub_state["claimed"] = True
                claim = {
                    "claim_id": "CLM-TEST-0001",
                    "assignment_id": "ASG-TEST-0001",
                    "library_item_id": "cpp-qt-124",
                    "status": "active",
                    "status_label": "进行中",
                    "deadline_at": "2026-12-19T00:00:00+08:00",
                }
                claims = stub_state["claims"]
                assert isinstance(claims, list)
                claims.append(claim)
                self._send(201, claim)
            elif path.startswith("/api/library/") and path.endswith("/claim"):
                self._send(409, {"error": {"code": "claim_limit_reached", "message": "同时进行中任务已达 3 门上限"}})
            else:
                self._send(404, {"error": {"code": "not_found", "message": "无此接口"}})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, stub_state


@pytest.fixture()
def stub_library():
    server, stub_state = _make_stub_server()
    yield "http://127.0.0.1:%d" % server.server_address[1], stub_state
    server.shutdown()
    server.server_close()


def test_claim_cppqt_via_client_stub(tmp_path: Path, stub_library) -> None:
    """步骤 5：认领 P0-4 C++Qt → 我的认领可见 → 重复认领幂等 → 第 4 门被拦 → 离线不排队。"""
    base_url, stub_state = stub_library
    cache_path = tmp_path / "library_cache.json"
    client = LibraryClient(
        base_url, STUDENT, cache_path=cache_path,
        school_name=SCHOOL, device_token="tok-test",
    )

    items = client.fetch_library()
    assert len(items) == 4
    cpp = next(item for item in items if item["library_item_id"] == "cpp-qt-124")
    assert cpp["episode_count"] == 124

    claimed = client.claim("cpp-qt-124", days=14, start_at="2026-12-05")
    assert claimed["claim_id"] == "CLM-TEST-0001"
    assert claimed["assignment_id"] == "ASG-TEST-0001"
    assert claimed["status"] == "active"
    assert stub_state["last_claim_body"]["start_at"] == "2026-12-05T00:00:00+08:00", "裸日期须归一化为完整 ISO"

    mine = client.fetch_my_claims()
    assert len(mine) == 1 and mine[0]["claim_id"] == "CLM-TEST-0001"

    again = client.claim("cpp-qt-124", days=14)
    assert again.get("already_claimed") is True
    assert again["claim_id"] == "CLM-TEST-0001"
    assert len(client.fetch_my_claims()) == 1, "重复认领不许建第二条"

    try:
        client.claim("pcb-143", days=14)
    except LibraryClientError as exc:
        assert exc.code == "claim_limit_reached" and exc.status == 409
    else:
        raise AssertionError("第 4 门认领应被 409 拦下")

    offline = LibraryClient("http://127.0.0.1:1", STUDENT, cache_path=tmp_path / "offline.json", school_name=SCHOOL)
    try:
        offline.claim("cpp-qt-124", days=14)
    except LibraryClientError as exc:
        assert exc.code == "network" and "请联网后再领" in exc.message
    else:
        raise AssertionError("离线认领应报 network")
    assert not (tmp_path / "offline.json").exists(), "离线认领不许写任何本地状态"


def test_library_cache_separate_from_state_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_library) -> None:
    """步骤 5（续）：学习库缓存与 /api/state 缓存分开存，互不干扰。"""
    env = _build_old_user_data(tmp_path, monkeypatch)
    state_cache_before = _sha(env["cache_path"])
    base_url, _stub_state = stub_library
    cache_path = tmp_path / "library_cache.json"
    client = LibraryClient(
        base_url, STUDENT, cache_path=cache_path,
        school_name=SCHOOL, device_token="tok-test",
    )

    payload = client.refresh_library_cache(
        items=[CPP_QT] + OTHER_ITEMS,
        my_claims=[{"claim_id": "CLM-TEST-0001", "status": "active"}],
    )
    assert payload["student_id"] == STUDENT
    cached = client.read_library_cache()
    assert len(cached["items"]) == 4
    assert cached["my_claims"][0]["claim_id"] == "CLM-TEST-0001"
    assert _sha(env["cache_path"]) == state_cache_before, "写学习库缓存不许动 /api/state 缓存"


# --------------------------------------------------------------------------- #
# 步骤 6：改名 / 移动回归（按内容哈希重链旧进度）
# --------------------------------------------------------------------------- #


def test_rename_relinks_old_progress_by_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """步骤 6：旧 MD 改名后，正文哈希把旧进度接回来，不丢进度、不逼重导。"""
    env = _build_old_user_data(tmp_path, monkeypatch)
    cfg_before = _sha(env["cfg_a_path"])

    renamed = env["root"].joinpath("imports", "renamed-course-a.md")
    env["md_a"].rename(renamed)
    new_key = runtime_utils.learning_course_content_key(renamed, submission_store.file_sha256)
    assert course_adoption.content_digest_matches(env["content_key_a"], new_key), "只比末段正文摘要，与文件名无关"

    progress = progress_store.load_progress()
    reused = course_adoption.reuse_course_key_by_content(
        progress["courses"], course_key="does-not-exist", content_key=new_key
    )
    assert reused == env["key_a"], "改名后仍认领回旧课程 key，进度不丢"

    config = progress_store._load_task_config(renamed)
    assert config["source_content_key"] == env["content_key_a"]
    assert len(config["video_tasks"]) == 2
    assert _sha(env["cfg_a_path"]) == cfg_before, "重链不许改写旧 task_config"
