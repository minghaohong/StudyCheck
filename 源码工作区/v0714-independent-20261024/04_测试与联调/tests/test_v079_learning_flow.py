"""v0.7.9 学习流程三连问题回归（视频完成闪烁 / 20 分钟作答窗口 / 提交条件读不到）。

对应三条用户报告：
1. 播放页状态栏在「已累计有效播放…」与「自动标记失败…」之间整段闪烁；
2. 视频核验完成后没有 20 分钟倒计时，作业区可直接作答；
3. 点「自查并提交」只提示「暂时无法读取提交条件」，诊断面板永远「暂无诊断数据」。

全部用例把 user_data / downloads 指到 tmp_path，绝不写真实
``%LOCALAPPDATA%\\StudyCheck``；HTTP 用例只监听 127.0.0.1 随机端口。
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import progress_store  # noqa: E402
from services import playback_service, video_service  # noqa: E402
from storage import path_context, runtime_utils, submission_store  # noqa: E402
from workflows import course_view, import_md, runtime_context  # noqa: E402

MARKDOWN = """# 第1天 电路基础

## 学习目标
理解电阻的基本作用。

## 学习材料
- 观看视频：https://www.bilibili.com/video/BV1nkpm6bEPJ/

## 作业填写项
1. 解释电阻作用
2. 画出整流电路

问题：解释电阻作用
问题：画出整流电路
"""


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """隔离 user_data，并按「已导入 md」的状态铺好课程、题面与身份。"""
    user_data = tmp_path / "user_data"
    data_dir = user_data / "data"
    config_dir = user_data / "config"
    downloads_dir = user_data / "downloads"
    reports_dir = user_data / "reports"
    logs_dir = user_data / "logs"
    imports_dir = user_data / "imports"
    task_config_dir = data_dir / "learning_task_configs"
    for directory in (data_dir, config_dir, downloads_dir, reports_dir, logs_dir, imports_dir, task_config_dir):
        directory.mkdir(parents=True, exist_ok=True)

    for name, value in {
        "USER_DATA_DIR": user_data,
        "DATA_DIR": data_dir,
        "CONFIG_DIR": config_dir,
        "DOWNLOADS_DIR": downloads_dir,
        "REPORTS_DIR": reports_dir,
        "LOGS_DIR": logs_dir,
        "IMPORTS_DIR": imports_dir,
        "LEARNING_TASK_CONFIG_DIR": task_config_dir,
        "USER_RUNTIME_DIR": user_data / "runtime",
        "DB_PATH": data_dir / "homework.db",
        "CONFIG_PATH": config_dir / "settings.json",
        "CLIENT_CONFIG_PATH": config_dir / "client_settings.json",
        "SYSTEM_CONFIG_PATH": tmp_path / "system" / "settings.json",
        "UI_STATE_PATH": config_dir / "ui_state.json",
    }.items():
        monkeypatch.setattr(path_context, name, value)
        monkeypatch.setattr(runtime_context, name, value, raising=False)

    progress_path = data_dir / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(video_service, "DEFAULT_DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads_dir)

    markdown_path = imports_dir / "电路基础.md"
    markdown_path.write_text(MARKDOWN, encoding="utf-8")
    task_config = {
        "schema_version": 2,
        "generated_by": "codex",
        "source_policy": "md-codex-explicit-v3",
        "source_content_key": runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256),
        "course_title": "电路基础",
        "subject": "general",
        "homework_dir": "homework",
        "output_files": {"json": "电路基础.json", "markdown": "电路基础.md"},
        "homework_fields": [
            {"key": "question_1", "label": "解释电阻作用", "source_text": "问题：解释电阻作用"},
            {"key": "question_2", "label": "画出整流电路", "source_text": "问题：画出整流电路"},
        ],
    }
    (task_config_dir / f"{runtime_utils.learning_course_key(markdown_path)}_task_config.json").write_text(
        json.dumps(task_config, ensure_ascii=False), encoding="utf-8"
    )
    (config_dir / "ui_state.json").write_text(
        json.dumps(
            {
                "learning_md_path": str(markdown_path),
                "learning_storage_dir": str(downloads_dir),
                "learning_day_scope": "__all__",
                "student_name": "洪铭浩",
                "school_name": "广州新华学院",
                "student_profile_completed": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # 云端地址留空：用例不触网，云端调用统一降级成 CLOUD_DISABLED。
    (config_dir / "settings.json").write_text("{}", encoding="utf-8")

    view = course_view.get_learning_course(markdown_path, sync=True)
    item = next(entry for entry in view["items"] if entry["day_key"] == "day01")
    return {
        "user_data": user_data,
        "markdown_path": markdown_path,
        "item": item,
        "video_id": str(item["id"]),
        "day_key": "day01",
        "data_dir": data_dir,
    }


def _controller(fixture: dict):
    from desktop.playback_controller import PlaybackController

    return PlaybackController(
        sessions_path=fixture["data_dir"] / "playback_sessions.json",
        log_callback=lambda _message: None,
        run_on_ui=lambda callback, *args: callback(*args),
        refresh_learning_list=lambda: None,
        student_context_provider=lambda: {
            "student_id": "洪铭浩@广州新华学院",
            "assignment_name": "课程作业",
        },
    )


def _open(controller, fixture: dict) -> tuple[str, dict]:
    controller.open_player(
        fixture["markdown_path"],
        {"id": fixture["video_id"], "title": "电阻", "day_key": fixture["day_key"], "day_label": "第 1 天"},
        None,
        open_browser=False,
    )
    token = list(controller.sessions.tokens.keys())[-1]
    return token, controller.sessions.tokens[token]


# ---------------------------------------------------------------- 问题③
def test_submit_readiness_returns_checklist_instead_of_attribute_error(isolated: dict) -> None:
    """回归：曾调用不存在的 workflows.day_submit.course_day_readiness → 每次 400。"""
    from web_desktop import actions

    result = actions.submit_readiness("day01")
    assert result["day_key"] == "day01"
    assert result["video_count"] == 1
    assert [check["code"] for check in result["checks"]][:4] == ["scope", "answers", "watch", "attachments"]
    assert result["ready"] is False
    # 每个视频一条作答窗口记录（v0.7.14：不再有整日共用的 answer_window 字段）。
    windows = result["answer_windows"]
    assert [window["video_id"] for window in windows] == [isolated["video_id"]]
    assert windows[0]["enabled"] is False


def test_submit_readiness_rejects_all_days_scope_with_clear_message(isolated: dict) -> None:
    from web_desktop import actions

    for day_key in ("", "__all__"):
        with pytest.raises(ValueError) as excinfo:
            actions.submit_readiness(day_key)
        assert "学习日" in str(excinfo.value)


def test_readiness_reports_frozen_window_per_video_without_blocking_day(isolated: dict) -> None:
    from web_desktop import actions

    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0})
    record["learning_session_expires_at"] = time.time() - 5  # 模拟窗口已过
    controller.sessions.write_sessions()

    result = actions.submit_readiness("day01")
    # v0.7.14：过期只冻结「这个视频」的编辑；已保存答案仍可参加按天自查与提交，
    # 所以窗口状态只做信息展示，不再把整天的自查/提交判死。
    window = next(item for item in result["answer_windows"] if item["video_id"] == isolated["video_id"])
    assert window["enabled"] is True and window["frozen"] is True
    entry = next(check for check in result["checks"] if check["code"] == f"answer_window:{isolated['video_id']}")
    assert entry["level"] == "info"
    assert "已结束" in entry["detail"]
    assert not any(
        str(check.get("code") or "").startswith("answer_window") and check.get("passed") is False
        for check in result["checks"]
    ), "过期窗口不应成为整日提交的阻塞项"


# ---------------------------------------------------------------- 问题②
def test_answer_window_starts_only_after_video_verification(isolated: dict) -> None:
    """核验前可暂存草稿，但倒计时必须由视频核验完成后开启。"""
    controller = _controller(isolated)
    _token, record = _open(controller, isolated)

    assert controller.save_homework(record, {"question_1": "电阻限制电流"})["ok"] is not False
    assert controller.answer_window(record)["enabled"] is False
    assert controller.sessions.read_sessions()  # 会话记录存在，但还没有作答窗口

    result = controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0})
    window = result["answer_window"]
    assert window["enabled"] is True
    assert 0 < window["remaining_seconds"] <= playback_service.LEARNING_SESSION_SECONDS
    assert window["duration_seconds"] == playback_service.LEARNING_SESSION_SECONDS == 20 * 60
    # 核验之后同一个视频才允许保存
    assert controller.save_homework(record, {"question_1": "电阻限制电流"})["ok"] is not False


def test_expired_answer_window_freezes_homework_but_not_video_verification(isolated: dict) -> None:
    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0})
    record["learning_session_expires_at"] = time.time() - 1
    controller.sessions.write_sessions()

    with pytest.raises(ValueError) as excinfo:
        controller.save_homework(record, {"question_1": "窗口过后改答案"})
    assert "冻结" in str(excinfo.value)

    with pytest.raises(ValueError):
        controller.upload_attachment(
            record, {"field_key": "question_1", "file_name": "a.txt", "content": b"x", "content_type": "text/plain"}
        )

    # 核验本身不受窗口限制：窗口正是由核验开启的，不能反过来把核验卡死。
    controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0})


def test_main_app_save_homework_is_frozen_after_window_expires(isolated: dict) -> None:
    """主界面作业区（不经过播放页）也必须冻结。"""
    from web_desktop import actions

    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0})
    record["learning_session_expires_at"] = time.time() - 1
    controller.sessions.write_sessions()

    with pytest.raises(ValueError) as excinfo:
        actions.save_homework(isolated["video_id"], {"question_1": "主界面改答案"})
    assert "冻结" in str(excinfo.value)


def test_main_app_save_homework_draft_before_verification(isolated: dict) -> None:
    """主界面在核验前允许暂存，仍不能因此开启作答窗口或提交。"""
    from web_desktop import actions

    assert actions.save_homework(isolated["video_id"], {"question_1": "先写草稿"})["ok"] is not False
    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    assert controller.answer_window(record)["enabled"] is False


# ---------------------------------------------------------------- 问题①
def test_complete_endpoint_returns_reason_and_window_over_real_http(isolated: dict) -> None:
    """/complete 走真实本地 HTTP：成功 200 且带回作答窗口，失败给出可读原因。"""
    controller = _controller(isolated)
    token, record = _open(controller, isolated)
    base = controller.ensure_server()
    try:
        def post(path: str, payload: dict) -> tuple[int, dict]:
            request = urllib.request.Request(
                f"{base}{path}?token={urllib.parse.quote(token)}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    return response.status, json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        full = {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0}
        # 1) 观看证据不足 → 服务端必须明确拒绝（409 + 原因），且不能假装成功
        status, body = post("/complete", {"event": "complete", "duration_seconds": 100.0})
        assert status == 409 and body["ok"] is False and body["error"]
        assert body["answer_window"]["enabled"] is False  # 拒绝时窗口不开启

        # 2) 核验完成 → 200，并立刻带回 20 分钟作答窗口
        status, body = post("/complete", full)
        assert status == 200 and body["ok"] is True
        assert body["answer_window"]["enabled"] is True
        assert body["learning_session_expires_at"] > time.time()
        assert body["answer_window"]["remaining_seconds"] == 1200

        # 3) 窗口过期后保存作业 → 400 + 中文原因（前端直接把 error 显示出来）
        record["learning_session_expires_at"] = time.time() - 1
        controller.sessions.write_sessions()
        status, body = post("/homework-save", {"event": "progress", "question_1": "窗口之后"})
        assert status == 400 and body["ok"] is False
        assert "冻结" in body["error"]
    finally:
        controller.shutdown_server()


def test_player_page_stops_flashing_and_surfaces_completion_error(isolated: dict) -> None:
    """播放页必须退避重试并保留失败原因，不能每秒把状态栏改回进度文案。"""
    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    html = controller.render_player_page(list(controller.sessions.tokens.keys())[-1], record)
    assert "let completeError = '';" in html
    assert "let completeRetryAt = 0;" in html
    assert "if (completeError) {{" not in html  # 模板已展开成单花括号
    assert "if (completeError) {" in html
    assert "completeRetryAt = Date.now() + 15000" in html
    assert "自动标记失败：" in html
    # 失败原因来自服务端 error 字段，而不是写死的文案
    assert "data && data.error" in html
    assert "15 秒后自动重试" in html


# ---------------------------------------------------------------- 问题③（前端契约）
def test_v06_assets_send_local_session_header() -> None:
    """v06.js 曾经裸 fetch → 本地服务 401 → 「暂无诊断数据」。"""
    source = (CLIENT_ROOT / "web_ui_probe" / "v06.js").read_text(encoding="utf-8")
    assert "X-StudyCheck-Session" in source
    assert "localHeaders(" in source
    assert "fetch('/api/state', {headers: localHeaders()})" in source
    assert "fetch('/api/v06/overview?' + query.toString(), {headers: localHeaders()})" in source
    assert "{headers: {'Accept': 'application/json'}}" not in source


def test_app_js_surfaces_readiness_error_instead_of_silently_hiding_panel() -> None:
    source = (CLIENT_ROOT / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    assert "renderReadinessError" in source
    assert "暂时无法读取提交条件：${readinessError" in source
    assert "ensureAnswerWindowBadge" in source
    assert "querySelector('#answerWindowBadge')" in source
    # v0.7.14：每个视频一个窗口，界面按列表渲染；过期只提示「已结束」，
    # 不再把整日自查/提交按钮禁用（已保存答案仍可参加按天自查）。
    assert "renderAnswerWindow(data.answer_windows || [])" in source
    badge_block = source.split("function paintAnswerWindow()")[1].split("function renderAnswerWindow")[0]
    assert "个视频作答已结束" in badge_block
    assert "已保存答案仍可参加按天自查" in badge_block
    assert "视频学习时间不计入作答时限" in badge_block
    # 倒计时徽章必须真的存在于页面上，否则界面拿到 null 就不显示
    html = (CLIENT_ROOT / "web_ui_probe" / "index.html").read_text(encoding="utf-8")
    assert 'id="answerWindowBadge"' in html


# ---------------------------------------------------------------- 真实本地 HTTP
@pytest.fixture()
def local_server(isolated: dict, monkeypatch: pytest.MonkeyPatch):
    """起真实的 web_desktop_app 本地服务（只监听 127.0.0.1 随机端口）。"""
    import web_desktop_app

    controller = _controller(isolated)
    token = "test-session-token"
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_desktop_app.StudyCheckHandler)
    server.session_token = token  # type: ignore[attr-defined]
    server.playback = controller  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield {"base": base, "token": token, "controller": controller}
    finally:
        server.shutdown()
        server.server_close()
        controller.shutdown_server()


def _get(base: str, path: str, token: str | None = None) -> tuple[int, dict]:
    headers = {"Accept": "application/json"}
    if token:
        headers["X-StudyCheck-Session"] = token
    url = base + urllib.parse.quote(path, safe="/?=&")
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_local_http_readiness_is_200_with_session_header(isolated: dict, local_server: dict) -> None:
    base, token = local_server["base"], local_server["token"]
    status, payload = _get(base, "/api/submit-readiness?day_key=day01", token)
    assert status == 200 and payload["ok"] is True
    assert payload["result"]["day_key"] == "day01"
    assert payload["result"]["checks"]
    # 主界面倒计时就靠这份字段渲染：未核验前 enabled=False，核验后带 expires_at 供本地走秒
    windows = payload["result"]["answer_windows"]
    assert [window["video_id"] for window in windows] == [isolated["video_id"]]
    assert windows[0]["enabled"] is False

    controller = local_server["controller"]
    now = time.time()
    controller.sessions.remember(
        "w" * 32,
        {
            "markdown_path": str(isolated["markdown_path"]),
            "video_id": isolated["video_id"],
            "video_path": "",
            "title": "电阻",
            "day_key": "day01",
            "learning_session_duration_seconds": 1200,
            "learning_session_started_at": now,
            "learning_session_expires_at": now + 1180,
        },
    )
    status, payload = _get(base, "/api/submit-readiness?day_key=day01", token)
    window = next(item for item in payload["result"]["answer_windows"] if item["video_id"] == isolated["video_id"])
    assert status == 200 and window["enabled"] is True
    assert window["expires_at"] > time.time() and window["remaining_seconds"] > 0
    assert window["remaining_text"].startswith("作答剩余")


def test_local_http_endpoints_require_session_header(isolated: dict, local_server: dict) -> None:
    """v06.js 不带会话头就必然 401 —— 这就是「暂无诊断数据」的直接原因。"""
    base = local_server["base"]
    for path in (
        "/api/state",
        "/api/submit-readiness?day_key=day01",
        "/api/v06/overview?student_name=洪铭浩&day_key=day01",
    ):
        status, payload = _get(base, path)
        assert status == 401 and payload["ok"] is False
        status, payload = _get(base, path, local_server["token"])
        assert status == 200 and payload["ok"] is True


def test_v06_overview_returns_diagnosis_branch_with_session(isolated: dict, local_server: dict) -> None:
    base, token = local_server["base"], local_server["token"]
    status, payload = _get(base, "/api/v06/overview?student_name=洪铭浩&day_key=day01", token)
    assert status == 200
    # 有关键字 diagnosis，前端才不会再落到「暂无诊断数据」这句兜底文案
    assert "diagnosis" in payload and payload["diagnosis"] is not None
    # 本地清单现在能算出真实的阻塞项（以前是 AttributeError 被吞成空列表）
    assert isinstance(payload["local"], dict)
    assert payload["local"]["checked"] is True
    assert payload["local"]["blockers"]


def test_answer_window_state_helper_reads_single_source_of_truth(isolated: dict) -> None:
    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    assert playback_service.answer_window_state(
        controller.sessions.sessions_path, isolated["markdown_path"], "day01"
    )["enabled"] is False
    controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0})
    window = playback_service.answer_window_state(
        controller.sessions.sessions_path, isolated["markdown_path"], "day01"
    )
    assert window["enabled"] is True and window["frozen"] is False
    assert window["remaining_text"].startswith("作答剩余")
    expired = playback_service.answer_window_state(
        controller.sessions.sessions_path,
        isolated["markdown_path"],
        "day01",
        now=window["expires_at"] + 1,
    )
    assert expired["frozen"] is True
    assert "冻结" in expired["frozen_text"]

# ---------------------------------------------------------------- 更新下载绕过系统代理
def test_update_download_bypasses_dead_system_proxy(isolated: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """学生机开着 127.0.0.1:7897 代理而代理不通时，更新下载不能卡 0 字节。

    A/B 证据：同样的环境变量下，``urllib.request.urlopen`` 会去连那个死代理
    （失败），而更新链路用的 opener（ProxyHandler({})）直连成功。
    """
    import functools
    import hashlib
    import http.server
    import threading as _threading

    from storage import path_context as pc
    from web_desktop import actions

    payload = b"PK\x05\x06" + b"0" * 22  # 最小合法 zip 空目录
    package_dir = tmp_path / "serve"
    package_dir.mkdir()
    (package_dir / "pkg.zip").write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(package_dir))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    _threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        updates_root = tmp_path / "user_data" / "updates"
        new_user_data = tmp_path / "user_data"
        for name, value in {"USER_DATA_DIR": new_user_data}.items():
            monkeypatch.setattr(pc, name, value)
            monkeypatch.setattr(runtime_context, name, value, raising=False)

        # 指向一个必然不通的代理，模拟「系统代理开着但代理没起」
        for key in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(key, "http://127.0.0.1:9")
        monkeypatch.setenv("NO_PROXY", "")
        monkeypatch.setenv("no_proxy", "")

        url = f"http://127.0.0.1:{port}/pkg.zip"
        manifest = {"download_url": url, "sha256": sha, "file_name": "pkg.zip"}

        # A：默认 opener（等价旧写法，会读系统/环境代理）在死代理下失败，
        #    证明这批环境变量确实会被 urllib 采纳（环境本身是真实的）。
        with pytest.raises(Exception):
            urllib.request.build_opener().open(url, timeout=5).read()

        # B：更新链路直连成功，且文件与哈希一致
        result = actions.download_update(manifest)
        assert result["sha256"] == sha
        assert Path(result["installer_path"]).is_file()
        assert Path(result["installer_path"]).read_bytes() == payload
        assert Path(result["installer_path"]).resolve().parent == updates_root.resolve()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_missing_video_file_returns_json_404_instead_of_crashing(isolated: dict) -> None:
    """视频文件被删/被移动时，/video 必须回 UTF-8 JSON 404。

    旧实现调用 ``handler.send_error(404, "本地视频文件不存在…")``，而
    ``BaseHTTPRequestHandler`` 会把中文 reason 按 latin-1 编码 → UnicodeEncodeError，
    连接直接被掐断，播放页只看到「Remote end closed connection without response」。
    """
    controller = _controller(isolated)
    token, record = _open(controller, isolated)
    record["video_path"] = str(isolated["user_data"] / "gone.mp4")
    controller.sessions.write_sessions()
    base = controller.ensure_server()
    try:
        status, payload = _get(base, f"/video?token={token}")
    finally:
        controller.shutdown_server()
    assert status == 404
    assert payload["ok"] is False and "不存在" in payload["error"]
