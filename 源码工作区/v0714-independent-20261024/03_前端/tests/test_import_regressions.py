"""2026-11-11 深挖修复的回归测试：选卡、重复课程、降级时长、提交记录复活。

对应台账 20 个问题里此前仍漏的 4 条：
- #3 选卡区空白（day_key 不一致时过滤为空）
- #1 云端提交「找不到这条本地提交记录」
- #2 同一份 MD 导入多次变多门课
- #5 本地降级路径 video_tasks 缺时长（回退 1200 的最后漏网路径）
"""

from __future__ import annotations

from pathlib import Path

import pytest

from learning import course_adoption
from workflows import task_config_generate as tcg


def test_archive_duplicate_content_courses_keeps_one_visible() -> None:
    """同一 content_key 的重复课程只保留当前 key 可见，数据只打标记不删。"""
    courses = {
        "k_wechat": {"content_key": "SAME", "items": {"v1": {"completed": True}}},
        "k_download": {"content_key": "SAME", "items": {}},
        "k_desktop": {"content_key": "SAME", "items": {}},
        "k_other": {"content_key": "DIFFERENT", "items": {}},
    }
    archived = course_adoption.archive_duplicate_content_courses(
        courses, keep_key="k_desktop", content_key="SAME", now_text="2026-11-11 01:00:00"
    )
    assert set(archived) == {"k_wechat", "k_download"}
    visible = {key for key, value in courses.items() if not value.get("archived_at")}
    assert visible == {"k_desktop", "k_other"}
    assert all(key in courses for key in archived)          # 数据一行不删
    assert courses["k_other"].get("archived_at") is None     # 不同内容不误伤


def test_archive_duplicates_noop_without_content_key() -> None:
    assert course_adoption.archive_duplicate_content_courses(
        {"a": {"content_key": ""}, "b": {"content_key": ""}},
        keep_key="b", content_key="", now_text="x",
    ) == []


def test_local_config_video_tasks_get_archive_card_durations(tmp_path: Path) -> None:
    """V11 课程册卡片行 `L001｜00:00:41｜主责A` 的时长要进降级路径的 video_tasks。

    _apply_episode_durations 只认 `- P048 标题｜00:18:57｜url`，这类卡片行
    拿不到时长 → 播放器回退 1200 秒。补上投影后每张卡都带真实片长。
    """
    md = tmp_path / "course.md"
    md.write_text(
        "# 课程\n\n"
        "## 作业填写项\n\n1. 本集学到了什么\n\n"
        "01 设置与界面｜第1周｜L001｜00:00:41｜主责A\n"
        "https://www.bilibili.com/video/BV1nkpm6bEPJ/\n\n"
        "02 第二阶段｜第1周｜L002｜00:04:06｜主责B\n"
        "https://www.bilibili.com/video/BV1nkpm6bEBR/\n",
        encoding="utf-8",
    )
    cfg = tcg.generate_local_config(md)
    assert cfg is not None
    tasks = cfg.get("video_tasks") or []
    assert len(tasks) == 2
    got = {str(t.get("url")): t.get("video_duration_seconds") for t in tasks}
    assert any(v == 41 for v in got.values())
    assert any(v == 246 for v in got.values())
    assert all(t.get("watch_required_seconds") == t.get("video_duration_seconds") for t in tasks)
    assert all(t.get("video_duration_seconds") != 1200 for t in tasks)


def test_unknown_duration_card_has_no_bogus_1200(tmp_path: Path) -> None:
    """时长读不到时留空，绝不写 1200 冒充片长。"""
    md = tmp_path / "course.md"
    md.write_text(
        "# 课程\n\n"
        "## 作业填写项\n\n1. 本集学到了什么\n\n"
        "01 无时长卡｜第1周｜L001｜主责A\n"
        "https://www.bilibili.com/video/BV1nkpm6bEPJ/\n",
        encoding="utf-8",
    )
    cfg = tcg.generate_local_config(md)
    assert cfg is not None
    tasks = cfg.get("video_tasks") or []
    for task in tasks:
        assert task.get("video_duration_seconds") not in (1200, 20 * 60)
        assert task.get("watch_required_seconds") not in (1200, 20 * 60)


def test_old_download_dir_with_videos_is_reused(tmp_path: Path) -> None:
    """换过安装目录/跨盘的旧下载目录，只要还装着视频就继续用（不要求重下）。"""
    from workflows import course_view as cv

    old = tmp_path / "old_downloads" / "CourseA"
    (old / "Day01" / "Video001").mkdir(parents=True)
    (old / "Day01" / "Video001" / "lesson.mp4").write_bytes(b"fake")
    md = tmp_path / "course.md"
    md.write_text("# 课", encoding="utf-8")
    assert cv._download_dir_for_course(md, {"download_dir": str(old)}).resolve() == old.resolve()

    empty = tmp_path / "empty_old"
    empty.mkdir()
    assert cv._download_dir_for_course(md, {"download_dir": str(empty)}).resolve() != empty.resolve()


def test_retry_cloud_submission_revives_lost_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """旧 submission_id 被去重删掉时，回查同学生可重试的最新记录复活，不再直接卡死。"""
    from storage import submission_store
    from web_desktop import actions
    from workflows import submission_bus, runtime_context as rc

    db = tmp_path / "sub.sqlite3"
    monkeypatch.setattr(rc, "DB_PATH", db)
    submission_store.init_db(db, ensure_dirs=lambda: None)
    submission_store.save_submission(db, {
        "id": "fresh", "student_name": "小明", "student_id": "小明",
        "class_name": "", "school_name": "广州",
        "assignment_name": "第1周",
        "status": "cloud_submit_failed", "content_sha256": "abc",
        "source_path": "x.md", "review_upload_json_path": "",
        "created_at": "2026-11-10 22:00:00", "updated_at": "2026-11-10 22:05:00",
    })
    monkeypatch.setattr(actions, "_load_ui_state", lambda: {"student_name": "小明"})
    monkeypatch.setattr(submission_bus, "retry", lambda sid: {"ok": True, "submission_id": sid})

    result = actions.retry_cloud_submission("deleted_old_id")
    assert result.get("ok") is True
    assert result.get("revived_submission_id") == "fresh"
    assert result.get("revived_from") == "deleted_old_id"

# 2026-12-05 点按轮：认领过的纯视频课点“开始作业”报 md 导入失败。
# 根因：generate_local_config 的成功门禁只认书面项（fields/deliverables/
# grading_rules），纯视频 MD（有 video_tasks、无作业填写项）也被判 None；
# 认领链路下发的成品 MD 就是这种形态（“看完算做完”），而 Codex 提示词本身
# 也要求“没有明确作业填写项就回 ok:false”，所以模型修好也救不了这一例。
VIDEO_ONLY_MD = (
    "# 闯关测试课\n\n"
    "- P001 第一集｜00:10:00｜https://www.bilibili.com/video/BV1aa4111111?p=1\n"
    "- P002 第二集｜00:12:00｜https://www.bilibili.com/video/BV1bb4111111?p=2\n"
    "- P003 第三集｜00:15:00｜https://www.bilibili.com/video/BV1cc4111111?p=1\n"
)


def _video_only_md(tmp_path: Path) -> Path:
    md = tmp_path / "click-l2.md"
    md.write_text(VIDEO_ONLY_MD, encoding="utf-8")
    return md


def test_local_config_video_only_md_is_importable(tmp_path: Path) -> None:
    """纯视频 MD 也要能导入：有 video_tasks 就算可用配置，不再返回 None。"""
    cfg = tcg.generate_local_config(_video_only_md(tmp_path))
    assert cfg is not None
    tasks = cfg.get("video_tasks") or []
    assert len(tasks) == 3
    assert cfg.get("homework_fields") == []
    assert cfg.get("course_title") == "闯关测试课"


def test_local_config_empty_md_still_returns_none(tmp_path: Path) -> None:
    """反向护栏：既无视频也无书面项的 MD 仍返回 None，不把空壳当课程。"""
    md = tmp_path / "empty.md"
    md.write_text("# 课\n\n只有一句话，没有视频也没有作业。\n", encoding="utf-8")
    assert tcg.generate_local_config(md) is None


def test_ensure_task_config_video_only_md_survives_codex_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """点按轮复现：Codex 挂了（模型不支持）时，纯视频课仍要能开始作业。"""
    from workflows import runtime_context as rc

    md = _video_only_md(tmp_path)
    monkeypatch.setattr(rc, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(tcg, "_fill_platform_durations", lambda config: {})
    monkeypatch.setattr(
        tcg,
        "generate_with_codex",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError(
                "The 'gpt-6-astra' model is not supported when using Codex with a ChatGPT account."
            )
        ),
    )
    config = tcg.ensure_task_config(md, prefer_codex=True)
    assert config is not None
    assert len(config.get("video_tasks") or []) == 3


def test_ensure_task_config_video_only_md_teacher_vetted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """点按轮原链路：教师下发（带 sidecar 标记）的纯视频课直接走本地，不报 md 导入失败。"""
    import hashlib

    from learning.assignment_delivery import _mark_teacher_vetted
    from workflows import runtime_context as rc

    md = _video_only_md(tmp_path)
    monkeypatch.setattr(rc, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(tcg, "_fill_platform_durations", lambda config: {})
    monkeypatch.setattr(
        tcg,
        "generate_with_codex",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("Codex 不应被调用：教师成品应走本地解析。")
        ),
    )
    sha = hashlib.sha256(md.read_bytes()).hexdigest()
    _mark_teacher_vetted(md, {"assignment_id": "A-test"}, sha)
    config = tcg.ensure_task_config(md, prefer_codex=True)
    assert config is not None
    assert len(config.get("video_tasks") or []) == 3
