from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest
from tests._layout import backend_root, client_root

BACKEND = backend_root() / "homework_web"
DEBUG = client_root()
for path in (str(BACKEND), str(DEBUG)):
    if path not in sys.path:
        sys.path.insert(0, path)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")

# 这份用例要同时驱动服务端 views 与客户端 school/playback 逻辑，因此依赖 Django。
# 没有 Django 的机器上必须优雅跳过，而不是让整个 04_测试与联调 在收集阶段就崩掉——
# 那会让接管人误以为客户端测试全挂。缺失时显式报出原因，但不阻塞其余用例。
django = pytest.importorskip(
    "django",
    reason="需要 Django 才能跑这份服务端+客户端联动用例（pip install django==5.2.17）；"
           "服务端侧回归请用 manage.py test dashboard",
)

django.setup()

from dashboard.views import _student_markdown, _student_rule_snapshot
from desktop.submit_controller import apply_self_check_threshold
from services.playback_service import PlaybackSessionStore, answer_window_seconds
from workflows import submit_review


def test_student_markdown_hides_answer_sections_and_keeps_questions():
    original = """# 第一日\n请解释变量。\n答案：变量是容器\n## 标准答案\n绝密正文\n### 评分细则\n命中即满分\n## 第二题\n继续作答。\n```python\n答案：代码里的文字不能改\n```\n"""
    student = _student_markdown(original)
    assert "请解释变量" in student
    assert "第二题" in student
    assert "绝密正文" not in student
    assert "命中即满分" not in student
    assert "变量是容器" not in student
    assert "答案：代码里的文字不能改" in student
    assert "[提交后由教师反馈]" in student


def test_student_snapshot_rehashes_redacted_document_and_hides_rubric():
    public = _student_rule_snapshot({
        "source_markdown": "# 题目\n回答它\n## 参考答案\n不能泄露\n",
        "source_sha256": "old",
        "rubric": {"answer": "不能泄露"},
        "self_check_pass_score": 70,
    })
    assert "不能泄露" not in public["source_markdown"]
    assert public["rubric"] == {}
    assert public["source_sha256"] == hashlib.sha256(public["source_markdown"].encode("utf-8")).hexdigest()
    assert public["self_check_pass_score"] == 70


def test_teacher_threshold_controls_submission_without_bypassing_errors():
    result = {"status": "failed", "passed": False, "score": 70, "max_score": 100, "summary": "有改进项"}
    allowed, threshold = apply_self_check_threshold(result, 70)
    assert allowed is True and threshold == 70 and result["status"] == "warning"

    result = {"status": "failed", "passed": False, "score": 69, "max_score": 100}
    assert apply_self_check_threshold(result, 70)[0] is False

    result = {"status": "failed", "passed": False, "score": 80, "max_score": 100}
    assert apply_self_check_threshold(result, 90)[0] is False
    assert apply_self_check_threshold(result, 60)[0] is True

    for status in ("error", "needs_manual_review"):
        result = {"status": status, "passed": True, "score": 100, "max_score": 100}
        assert apply_self_check_threshold(result, 0)[0] is False


def test_answer_window_defaults_to_20_minutes_and_accepts_explicit_40(tmp_path):
    default_md = tmp_path / "default.md"
    default_md.write_text("# 作业\n视频时长：40 分钟\n", encoding="utf-8")
    custom_md = tmp_path / "custom.md"
    custom_md.write_text("# 作业\n作答时限：40分钟\n", encoding="utf-8")
    assert answer_window_seconds(default_md) == 20 * 60
    assert answer_window_seconds(custom_md) == 40 * 60


def test_same_video_reuses_absolute_window_after_store_restart(tmp_path):
    """同一视频重启后复用原绝对窗口；同一天的另一视频另开自己的窗口（不共用）。"""
    sessions_path = tmp_path / "playback_sessions.json"
    markdown = tmp_path / "task.md"
    markdown.write_text("# 作业", encoding="utf-8")
    base = {
        "markdown_path": str(markdown), "video_id": "v1", "video_path": "v.mp4",
        "day_key": "day-1", "learning_session_duration_seconds": 1200,
    }
    first_store = PlaybackSessionStore(sessions_path)
    first = first_store.create_learning_session(base)
    first_store.remember("a" * 32, first)
    second_store = PlaybackSessionStore(sessions_path)
    again = second_store.create_learning_session(dict(base))
    assert again["learning_session_started_at"] == first["learning_session_started_at"]
    assert again["learning_session_expires_at"] == first["learning_session_expires_at"]

    # v0.7.14：窗口按视频独立，同日第二个视频不再继承第一个视频的时间。
    other = second_store.create_learning_session({**base, "video_id": "v2"})
    assert other["learning_session_started_at"] >= first["learning_session_started_at"]
    assert other["learning_session_expires_at"] > first["learning_session_expires_at"]
    assert other["learning_session_duration_seconds"] == 1200


def test_submit_window_is_scoped_per_video(tmp_path, monkeypatch):
    markdown = tmp_path / "task.md"
    markdown.write_text("# 多日作业", encoding="utf-8")
    now = time.time()
    sessions = {
        "sessions": {
            "a" * 32: {
                "markdown_path": str(markdown), "video_id": "v1", "day_key": "day-1",
                "learning_session_started_at": now - 2000,
                "learning_session_expires_at": now - 800,
                "learning_session_duration_seconds": 1200,
            },
            "b" * 32: {
                "markdown_path": str(markdown), "video_id": "v2", "day_key": "day-1",
                "learning_session_started_at": now - 10,
                "learning_session_expires_at": now + 1190,
                "learning_session_duration_seconds": 1200,
            },
        }
    }
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "playback_sessions.json").write_text(json.dumps(sessions), encoding="utf-8")
    monkeypatch.setattr(submit_review.runtime_context, "DATA_DIR", data_dir)
    # v0.7.14：作答窗口按「每个视频独立」计量 —— 同一学习日里 v2 还在窗口内就放行，
    # v1 已过期则只冻结 v1，不再按整日共用一段时间。
    submit_review.ensure_learning_window_open(
        {"learning_md_path": str(markdown), "learning_day_key": "day-1", "learning_video_id": "v2"}
    )
    # v0.8.7：20 分钟只冻结「作答/保存」，不再拦提交。v1 窗口过期也要放行 ——
    # 多视频场景下先看完的视频必然超时，拿它拦提交会让整份作业交不上去。
    submit_review.ensure_learning_window_open(
        {"learning_md_path": str(markdown), "learning_day_key": "day-1", "learning_video_id": "v1"}
    )
