"""「开始自查」写盘失败的可行动性测试（2026-11-09 现场 P0）。

复现方式不用假的 mock：真的把目录 ACL 里的写权限拒掉（icacls /deny），
让 Windows 自己抛 ``[Errno 13] Permission denied``，再看程序给出什么。

验收口径：
1. 课程目录只读时，review_requirements.md 的 sidecar 写不进去 → **自查链路不中断**；
2. 真需要写却写不进去时 → 异常消息里**有绝对路径**，且带**中文可行动提示**；
3. 纯提示性的状态文件（连败计数）写失败 → 不影响自查结论。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from learning import task_store  # noqa: E402
from storage import runtime_utils, write_guard  # noqa: E402

USER = os.environ.get("USERNAME", "")
ICACLS = shutil.which("icacls")


def _deny_write(path: Path) -> None:
    subprocess.run(
        [ICACLS, str(path), "/deny", f"{USER}:(OI)(CI)(W)"],
        check=True,
        capture_output=True,
    )


def _restore_write(path: Path) -> None:
    subprocess.run(
        [ICACLS, str(path), "/remove:d", USER],
        check=False,
        capture_output=True,
    )


@pytest.fixture()
def workdir() -> Path:
    base = Path(tempfile.mkdtemp(prefix="sc-writeguard-"))
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _ctx(downloads_dir: Path, config_dir: Path) -> task_store.TaskStoreContext:
    return task_store.TaskStoreContext(
        downloads_dir=downloads_dir,
        task_config_dir=config_dir,
        task_config_name="task_config.json",
        review_requirements_name="review_requirements.md",
        safe_filename=runtime_utils.safe_filename,
        learning_course_key=runtime_utils.learning_course_key,
        learning_course_content_key=lambda path: "content-key",
        now_text=runtime_utils.now_text,
        format_requirement_item=lambda entry, kind: str(entry.get("text") or ""),
        learning_task_requirements_from_config=lambda config: dict(config.get("requirements") or {}),
        load_valid_task_config_cache=lambda path, cache_path: None,
    )


def _course(workdir: Path) -> tuple[Path, Path]:
    """建一个「课程下载目录 + md」的最小现场。"""
    course_dir = workdir / "downloads" / "课程A"
    course_dir.mkdir(parents=True)
    markdown = workdir / "imports" / "课程A.md"
    markdown.parent.mkdir(parents=True)
    markdown.write_text("# 课程A\n\n第一集\n", encoding="utf-8")
    return course_dir, markdown


@pytest.mark.skipif(not ICACLS, reason="需要 icacls 才能构造真的拒绝写权限")
def test_readonly_course_dir_does_not_block_review_requirements(workdir, monkeypatch):
    """课程目录只读：sidecar 被跳过，返回值指向 user_data 下的权威副本。"""
    _, markdown = _course(workdir)
    config_dir = workdir / "data" / "learning_task_configs"
    ctx = _ctx(workdir / "downloads", config_dir)
    # sidecar 真正落点是 downloads/<course_key>/review_requirements.md，
    # 所以要把这个目录设成只读，而不是随手建的那个课程目录。
    sidecar = task_store.review_requirements_sidecar_path_for_markdown(ctx, markdown)
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    monkeypatch.setattr(write_guard, "note_warning", notes.append)

    _deny_write(sidecar.parent)
    try:
        path = task_store.write_review_requirements_for_markdown(
            ctx, markdown, {"requirements": {"course_title": "课程A"}}
        )
    finally:
        _restore_write(sidecar.parent)

    assert path == config_dir / f"{runtime_utils.learning_course_key(markdown)}_review_requirements.md"
    assert path.is_file(), "权威副本必须落在 user_data 下"
    assert "课程A" in path.read_text(encoding="utf-8")
    assert not sidecar.exists(), "只读目录里不该有写成功的 sidecar"
    assert any("已跳过" in note for note in notes), "跳过 sidecar 必须留一条警告"


def test_sidecar_path_is_a_directory_is_skipped(workdir, monkeypatch):
    """极端现场：课程目录里 review_requirements.md 被手工建成了同名文件夹。"""
    _, markdown = _course(workdir)
    config_dir = workdir / "data" / "learning_task_configs"
    ctx = _ctx(workdir / "downloads", config_dir)
    sidecar = task_store.review_requirements_sidecar_path_for_markdown(ctx, markdown)
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.mkdir()  # 现场被手工建成了同名文件夹
    notes: list[str] = []
    monkeypatch.setattr(write_guard, "note_warning", notes.append)

    path = task_store.write_review_requirements_for_markdown(ctx, markdown, {"requirements": {}})

    assert path.is_file()
    assert notes, "sidecar 写失败也要留下记录"


@pytest.mark.skipif(not ICACLS, reason="需要 icacls 才能构造真的拒绝写权限")
def test_canonical_write_failure_reports_path_and_hint(workdir, monkeypatch):
    """权威副本也写不进去时：异常必须带绝对路径 + 中文可行动提示。"""
    _, markdown = _course(workdir)
    config_dir = workdir / "data" / "learning_task_configs"
    config_dir.mkdir(parents=True)
    monkeypatch.setattr(write_guard, "note_warning", lambda text: None)

    _deny_write(config_dir)
    try:
        with pytest.raises(write_guard.WriteGuardError) as excinfo:
            task_store.write_review_requirements_for_markdown(
                _ctx(workdir / "downloads", config_dir), markdown, {"requirements": {}}
            )
    finally:
        _restore_write(config_dir)

    message = str(excinfo.value)
    assert str(config_dir) in message, "报错必须带具体路径"
    assert "修复权限" in message and "重试" in message, "报错必须带中文可行动提示"
    assert excinfo.value.code == write_guard.CODE_PERMISSION


def test_job_failure_message_carries_path(workdir):
    """任务出口：前端只渲染 message，所以 message 必须自带路径。"""
    from web_desktop_app import _job_failure

    path = workdir / "05_submit" / "Day01_正式提交作业.md"
    payload = _job_failure(write_guard.WriteGuardError(path, "Permission denied", code="EACCES_WRITE"))

    assert payload["status"] == "failed"
    assert str(path) in str(payload["message"])
    assert payload["error"]["code"] == "EACCES_WRITE"
    assert payload["error"]["path"] == str(path)


@pytest.mark.skipif(not ICACLS, reason="需要 icacls 才能构造真的拒绝写权限")
def test_review_state_write_failure_does_not_fail_self_check(workdir, monkeypatch):
    """连败计数只是提示性状态：写失败不能把已经跑完的自查判失败。"""
    from services import codex_service

    notes: list[str] = []
    monkeypatch.setattr(write_guard, "note_warning", notes.append)

    state_dir = workdir / "reports" / "state"
    state_dir.mkdir(parents=True)
    target = state_dir / "codex_review_state.json"

    _deny_write(state_dir)
    try:
        codex_service._save_failure_counters({"C:/x": 1}, target)
    finally:
        _restore_write(state_dir)

    assert notes, "写失败要留记录，但不能抛异常"
    assert not target.exists()


def test_self_check_job_runner_puts_path_into_message(workdir, monkeypatch):
    """真正跑一次任务入口：/api/self-check 失败时 JOBS 里的 message 必须带路径。"""
    import web_desktop_app

    received: dict[str, object] = {}

    def boom(day_key, progress_callback=None, video_id="", video_ids=None, self_assessment=""):
        received.update(
            day_key=day_key,
            video_id=video_id,
            video_ids=video_ids,
            self_assessment=self_assessment,
        )
        raise PermissionError(13, "Permission denied", str(workdir / "05_submit" / "Day01_正式提交作业.md"))

    monkeypatch.setattr(web_desktop_app.actions, "run_self_check", boom)
    monkeypatch.setattr(web_desktop_app, "_job_failure", web_desktop_app._job_failure)
    job_id = "test-job"
    web_desktop_app._run_self_check_job(
        job_id, "day01", "vid-1", ["vid-1", "vid-2"], "我认为要点已掌握"
    )

    # 任务入口必须用关键字把自评传到底；否则学生在弹窗写的话会丢在半路。
    assert received["self_assessment"] == "我认为要点已掌握", received
    assert received["video_ids"] == ["vid-1", "vid-2"], received

    job = web_desktop_app.JOBS[job_id]
    assert job["status"] == "failed"
    message = str(job["message"])
    assert "Day01_正式提交作业.md" in message
    assert "修复权限" in message
    assert job["error"]["code"] == "EACCES_WRITE"


# ==== course_view：只读课程目录下「导入/刷新清单」不能整页失败 ====


@pytest.mark.skipif(not ICACLS, reason="需要 icacls 才能构造真的拒绝写权限")
def test_best_effort_write_skips_when_dir_denied(workdir, monkeypatch):
    """course_view 的尽力写：只读目录下返回 False + 留痕，不抛异常。"""
    from workflows import course_view

    notes: list[str] = []
    monkeypatch.setattr(write_guard, "note_warning", notes.append)
    denied = workdir / "downloads" / "课程A"
    denied.mkdir(parents=True)

    _deny_write(denied)
    try:
        ok = course_view._best_effort_write(
            "task.json ", (denied / "task.json").write_text, "{}", encoding="utf-8"
        )
    finally:
        _restore_write(denied)

    assert ok is False
    assert notes and "task.json" in notes[-1]
    assert not (denied / "task.json").exists()


@pytest.mark.skipif(not ICACLS, reason="需要 icacls 才能构造真的拒绝写权限")
def test_sync_course_structure_survives_readonly_course_dir(workdir, monkeypatch):
    """课程目录只读：_sync_course_structure 不抛，清单照常返回。"""
    from workflows import course_view

    notes: list[str] = []
    monkeypatch.setattr(write_guard, "note_warning", notes.append)

    markdown = workdir / "imports" / "课程A.md"
    markdown.parent.mkdir(parents=True)
    markdown.write_text("# 课程A\n", encoding="utf-8")
    course: dict = {"title": "课程A", "items": {}, "updated_at": "2026-11-10 10:00:00"}

    # 目录名必须与 _sync_course_structure 传入的 course_key 一致：
    # 那里用的是「解析后的课程键」（course_adoption.resolve_course_key 的结果），
    # 可能和 md 路径裸键不同，测试要按同一口径先算出来再设成只读。
    download_dir = course_view._download_dir_for_course(markdown, course, course_key="course-a")
    download_dir.mkdir(parents=True, exist_ok=True)

    # 审查内容本身可写（user_data 侧），只把课程目录设成只读。
    requirements = workdir / "data" / "review_requirements.md"
    requirements.parent.mkdir(parents=True)
    requirements.write_text("# 自查评审要求\n", encoding="utf-8")
    monkeypatch.setattr(
        course_view.runtime_context, "ensure_review_requirements", lambda path: requirements
    )

    _deny_write(download_dir)
    try:
        changed = course_view._sync_course_structure(markdown, course, "course-a", {})
    finally:
        _restore_write(download_dir)

    assert isinstance(changed, bool)
    assert not (download_dir / "video_index.json").exists()
    assert not (download_dir / "task_config.json").exists()
    assert any("video_index.json" in note for note in notes)
    assert any("task_config.json" in note for note in notes)


# ==== course_view × 存量时长自愈：只读课程目录 + 脏数据的组合场景 ====

_DIRTY_URL = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"   # 41 秒


def _dirty_course(workdir: Path):
    from learning import progress_io

    task_dir = workdir / "course" / "Day01" / "V001"
    task_dir.mkdir(parents=True)
    session = {
        "session_id": "s1",
        "started_at": "2026-11-09 20:00:00",
        "updated_at": "2026-11-09 20:56:00",
        "last_event": "progress",
        "duration_seconds": 1200,          # 被作答窗口污染
        "watched_seconds": 1200.0,
        "max_position_seconds": 701.29,    # 墙钟累计
        "last_position_seconds": 701.29,
    }
    item = {
        "url": _DIRTY_URL,
        "title": "41 秒卡",
        "active": True,
        "index": 1,
        "video_number": 1,
        "day_key": "day01",
        "day_label": "第 1 天",
        "completed": False,
        "completed_at": "",
        "task_dir": str(task_dir),
        "watch_sessions": {"s1": session},
        "answers": {"learning_summary": "学生原话"},
        "attachments": {"practice_result": [{"name": "shot.png"}]},
        "homework_status": "completed",
    }
    item["watch_summary"] = progress_io.compute_watch_summary(item)
    course = {"content_key": "demo", "title": "demo", "items": {"v1": item}}
    task_config = {"video_tasks": [{"url": _DIRTY_URL, "video_duration_seconds": 41}]}
    return course, task_config, task_dir


@pytest.mark.skipif(not ICACLS, reason="需要 icacls 才能构造真的拒绝写权限")
def test_course_view_repairs_duration_in_readonly_course_dir(workdir, monkeypatch):
    """只读课程目录 + 脏时长：视图照常出，且内存里已修回声明片长。"""
    from workflows import course_view

    notes: list[str] = []
    monkeypatch.setattr(write_guard, "note_warning", notes.append)
    course, task_config, task_dir = _dirty_course(workdir)
    patched: list[tuple] = []
    monkeypatch.setattr(
        course_view.repair_durations,
        "patch_course_changes",
        lambda *args, **kwargs: patched.append(args) or {"ok": True, "patched_items": 1},
    )

    _deny_write(task_dir)
    try:
        view, changed = course_view._build_course_view(workdir / "demo.md", course, "demo", task_config)
    finally:
        _restore_write(task_dir)

    repaired = view["items"][0]["watch_summary"]
    assert repaired["duration_seconds"] == 41.0, "视图里必须已经是修好的分母"
    assert repaired["max_position_ratio"] == 1.0
    assert changed is True, "修到就要让调用方 save_progress"
    assert patched and patched[0][1] == "demo" and len(patched[0][2]) == 1
    assert course["items"]["v1"]["answers"] == {"learning_summary": "学生原话"}
    assert not any("回写失败" in note for note in notes)


@pytest.mark.skipif(not ICACLS, reason="需要 icacls 才能构造真的拒绝写权限")
def test_course_view_survives_repair_write_failure(workdir, monkeypatch):
    """自愈回写失败：页面照常出，学生照常看到修好的比例，只记一条 warning。"""
    from workflows import course_view

    notes: list[str] = []
    monkeypatch.setattr(write_guard, "note_warning", notes.append)
    course, task_config, task_dir = _dirty_course(workdir)

    def boom(*args, **kwargs):
        raise OSError(13, "Permission denied", "learning_progress.json")

    monkeypatch.setattr(course_view.repair_durations, "patch_course_changes", boom)

    _deny_write(task_dir)
    try:
        view, changed = course_view._build_course_view(workdir / "demo.md", course, "demo", task_config)
    finally:
        _restore_write(task_dir)

    assert view["items"][0]["watch_summary"]["duration_seconds"] == 41.0
    assert changed is False, "回写失败不能声称已保存"
    assert any("回写失败" in note for note in notes)
