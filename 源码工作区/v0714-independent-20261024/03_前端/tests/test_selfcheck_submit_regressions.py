"""2026-11-11 端到端学生模拟发现的真实 bug 回归护栏。

模拟真实学生「导入→观看→做题→自查→提交」全链路时，自查提交被两个
漏实现/漏参数的函数阻断，真实环境所有学生都会中招：

1. ``_progress_marker`` 调用漏传 ``task_config`` 位置参数 → 自查一开始就
   ``TypeError: missing 1 required positional argument: 'course_card_count'``。
2. ``day_submit_store.remember_progress_marker`` 从未实现，``workflows.day_submit``
   一直转发到一个不存在的函数 → 自查通过后写进度标记时
   ``AttributeError: module has no attribute 'remember_progress_marker'``。
"""
from __future__ import annotations

from pathlib import Path

from learning import day_submit_store


def _minimal_course_md(tmp_path: Path) -> Path:
    md = tmp_path / "course.md"
    md.write_text(
        "# 课程\n\n"
        "## 作业填写项\n\n1. 本集学到了什么\n\n"
        "01 设置与界面｜第1周｜L001｜00:00:41｜主责A\n"
        "https://www.bilibili.com/video/BV1nkpm6bEPJ/\n",
        encoding="utf-8",
    )
    return md


def test_progress_marker_signature_has_task_config_param() -> None:
    """_progress_marker 的前四个参数必须是必填的（submitted, id_by_item, task_config, course_card_count）。

    旧代码在 regenerate_day_submission 里漏传 task_config、又漏了 course_card_count，
    自查一调就 TypeError: missing 1 required positional argument: 'course_card_count'。

    2026-11-12 之后追加了可选参数 ``course``（用来按展示顺序算「第几个/共几个」），
    它必须带默认值——否则老调用点会重新踩同一个 TypeError。
    """
    import inspect

    sig = inspect.signature(day_submit_store._progress_marker)
    params = list(sig.parameters.keys())
    assert params[:4] == ["submitted", "id_by_item", "task_config", "course_card_count"], params
    required = [
        name
        for name, param in sig.parameters.items()
        if param.default is inspect.Parameter.empty
    ]
    assert required == ["submitted", "id_by_item", "task_config", "course_card_count"], required

    # 空提交也要能正常返回空 dict（不因缺参崩溃）
    marker = day_submit_store._progress_marker([], {}, {"homework_fields": []}, 121)
    assert marker == {}

    # 有提交时 course_card_count 必须写进 marker（供云端/教师端核对综合进度）
    item = {"video_number": 3, "index": 3}
    marker = day_submit_store._progress_marker(
        [item], {id(item): "vid3"}, {"homework_fields": []}, 121
    )
    assert marker.get("course_card_count") == 121
    assert marker.get("submitted_episode") == 3


def test_progress_marker_uses_display_order_when_course_given() -> None:
    """给了 course 就必须按展示顺序算「第几个/共几个」，不再信 video_number=0 的脏值。

    现场：接续/历史数据的 ``video_number`` 与 ``index`` 都是 0，云端收到的
    ``submitted_episode = 0``，教师端综合进度退回「交了 1 张」。
    """
    course = {
        "items": {
            "v1": {"index": 0, "title": "第 1 集", "video_number": 0},
            "v2": {"index": 0, "title": "第 2 集", "video_number": 0},
            "v3": {"index": 0, "title": "第 10 集", "video_number": 0},
        }
    }
    target = course["items"]["v2"]
    marker = day_submit_store._progress_marker(
        [target], {id(target): "v2"}, {"homework_fields": []}, 3, course
    )
    # 自然序：第 1 集 / 第 2 集 / 第 10 集 → v2 是第 2 个，共 3 个
    assert marker.get("submitted_episode") == 2, marker
    assert marker.get("total_episodes") == 3, marker
    assert marker.get("course_video_total") == 3
    assert marker.get("course_watch_completed") == 0


def test_remember_progress_marker_exists_and_writes(tmp_path: Path, monkeypatch) -> None:
    """remember_progress_marker 必须存在且能写进 course.last_progress_marker。

    旧代码 workflows.day_submit 转发到一个 day_submit_store 里不存在的函数，
    自查通过后写进度标记直接 AttributeError，学生提交被拦在最后一步。
    """
    assert callable(day_submit_store.remember_progress_marker), "函数缺失（会 AttributeError）"

    from learning import progress_store
    from storage import runtime_utils

    md = _minimal_course_md(tmp_path)
    progress_path = tmp_path / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)

    # 构造一份最小进度，含一个 course
    progress = {
        "courses": {
            runtime_utils.learning_course_key(md): {
                "markdown_path": str(md),
                "title": "课程",
                "items": {},
            }
        }
    }
    progress_store.save_progress(progress)

    marker = {
        "video_id": "vid1",
        "position_index": 1,
        "submitted_episode": 1,
        "course_card_count": 121,
        "total_episodes": 121,
    }
    ok = day_submit_store.remember_progress_marker(md, marker)
    assert ok is True

    reloaded = progress_store.load_progress()
    course = reloaded["courses"][runtime_utils.learning_course_key(md)]
    saved_marker = course.get("last_progress_marker") or {}
    assert saved_marker.get("video_id") == "vid1"
    assert saved_marker.get("course_card_count") == 121
    assert saved_marker.get("marked_at")  # 补了时间戳


def test_remember_progress_marker_noop_without_marker(tmp_path: Path) -> None:
    """空 marker 直接返回 False，不抛异常。"""
    assert day_submit_store.remember_progress_marker(Path("x.md"), {}) is False
    assert day_submit_store.remember_progress_marker(Path("x.md"), None) is False  # type: ignore
