"""多卡自查链路的隔离业务测试（2026-11-04）。

背景：本周把「按天自查」改成「学生自选任意数量的作业卡自查，界面明确标已自查/未自查」。
改动横跨 `learning/day_submit_store.py`、`workflows/day_submit.py`、`web_desktop/actions.py`
和前端多选控件，但接管时只记录了 59 项局部通过，多卡选择仅在
`test_v0910_single_video_self_check.py` 里有一个参数化分支（且把 store 的取数全部打桩）。

本文件按真实调用关系走完整链路：

    选卡 → 提交条件清单 → 正式提交材料生成 → 逐卡自查通过记录 → 云端提交

除 Codex CLI（外部进程）与云端 HTTP 之外，`validate_day_submission`、`_submitted_items`、
`mark_day_self_check_passed`、`_read_self_check_state` 全部用真实现，落盘文件都写在
pytest 临时目录里，不触碰真实 `user_data`。

覆盖边界：空列表、重复 ID、别的学习日的卡、已通过且未修改的卡与新卡混选、
选了没保存作业的卡。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import day_submit_store  # noqa: E402
from web_desktop import actions, state  # noqa: E402


COURSE_MARKDOWN = """# 电路基础

题目清单：解释电阻的作用；画出整流电路

## 第一天

- 观看视频：https://www.bilibili.com/video/BV1aa41111
- 问题：解释电阻的作用

## 第二天

- 观看视频：https://www.bilibili.com/video/BV1bb42222
- 问题：画出整流电路
"""

FIELDS = [
    {"key": "question_1", "label": "解释电阻的作用", "source_text": "解释电阻的作用", "day_key": "day01"},
    {"key": "question_2", "label": "画出整流电路", "source_text": "画出整流电路", "day_key": "day02"},
]

V1_ANSWER = "电阻限制电流大小"
V2_ANSWER = "整流把交流变成直流"


@pytest.fixture(autouse=True)
def _isolate_state_dir(tmp_path, monkeypatch):
    """自查状态文件必须落在临时目录，不能写进真实数据目录。"""
    monkeypatch.setattr(day_submit_store.path_context, "DATA_DIR", tmp_path / "data")


def _write_homework(task_dir: Path, answers: dict[str, str]) -> None:
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True, exist_ok=True)
    (homework_dir / "student_work.json").write_text(
        json.dumps({"answers": answers}, ensure_ascii=False),
        encoding="utf-8",
    )


def _make_item(
    root: Path,
    *,
    video_id: str,
    number: int,
    day_key: str,
    day_folder: str,
    title: str,
    answers: dict[str, str] | None = None,
    index: int | None = None,
) -> dict:
    task_dir = root / day_folder / f"Video{number:03d}_{title}"
    if answers is not None:
        _write_homework(task_dir, answers)
    return {
        "id": video_id,
        # 真实课程里 ``import_md`` / ``course_view`` 一定会写 ``index``（全课程
        # 1-based 展示序号），而 ``progress_authority`` 的「第几个」就是按它排的。
        # 以前夹具只给 ``video_number``：第 2 天的第一张卡和第一天第一张撞号，
        # 排序只能掉到中文标题的码位序上，「第 2 个」于是算成「第 1 个」。
        "index": number if index is None else index,
        "day_key": day_key,
        "video_number": number,
        "title": title,
        "task_dir": str(task_dir),
        "active": True,
        "watch_summary": {
            "effective_watch_ratio": 0.98,
            "max_position_ratio": 0.99,
            "effective_watch_seconds": 600,
            "duration_seconds": 610,
        },
    }


@pytest.fixture
def course_env(tmp_path, monkeypatch):
    """第一天 3 张卡（2 张有作业、1 张没做）+ 第二天 1 张卡。"""
    root = tmp_path / "downloads"
    markdown = tmp_path / "电路基础.md"
    markdown.write_text(COURSE_MARKDOWN, encoding="utf-8")

    v1 = _make_item(root, video_id="video-0001", number=1, day_key="day01",
                    day_folder="Day01", title="电阻", answers={"question_1": V1_ANSWER})
    v2 = _make_item(root, video_id="video-0002", number=2, day_key="day01",
                    day_folder="Day01", title="整流", answers={"question_1": V2_ANSWER})
    v3 = _make_item(root, video_id="video-0003", number=3, day_key="day01",
                    day_folder="Day01", title="电容")  # 没保存作业
    v9 = _make_item(root, video_id="video-0009", number=1, day_key="day02",
                    day_folder="Day02", title="整流的图", answers={"question_2": "画图"},
                    index=4)  # 全课程第 4 张

    items = {item["id"]: item for item in (v1, v2, v3, v9)}
    course = {
        "title": "电路基础",
        "markdown_path": str(markdown),
        "download_dir": str(root),
        "items": items,
    }
    task_config = {"course_title": "电路基础", "homework_fields": FIELDS}
    monkeypatch.setattr(day_submit_store, "_course_for_markdown", lambda path: course)
    monkeypatch.setattr(day_submit_store, "_task_config_for_course", lambda path, c: task_config)
    return SimpleNamespace(
        root=root,
        markdown=markdown,
        course=course,
        task_config=task_config,
        items=items,
        v1=v1,
        v2=v2,
        v3=v3,
        v9=v9,
    )


def _state_of(item: dict, task_config: dict) -> dict:
    return day_submit_store._read_self_check_state(item, task_config)


# ---------------------------------------------------------------------------
# 一、选卡 → 条件清单 → 正式提交材料
# ---------------------------------------------------------------------------

def test_selected_cards_drive_readiness_and_submit_material(course_env) -> None:
    """选 2 张卡：条件清单按这 2 张算，提交材料也只含这 2 张。"""
    selected = ["video-0001", "video-0002"]

    readiness = day_submit_store.course_day_readiness(
        course_env.markdown, "day01", "", selected
    )
    assert readiness["ready"] is True
    assert readiness["submitted_video_count"] == 2, "条件清单必须只统计选中的卡"

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=selected
    )

    assert bundle["submitted_video_ids"] == selected
    # 选了卡之后 total/skipped 都按「本次范围」统计：没选的卡不参与、也不算缺交。
    assert bundle["total_video_count"] == 2
    assert bundle["skipped_video_count"] == 0
    assert bundle["validation_issues"] == []

    submit_text = Path(bundle["submit_markdown"]).read_text(encoding="utf-8")
    assert V1_ANSWER in submit_text and V2_ANSWER in submit_text
    assert submit_text.count("### 视频 ") == 2, "不能把没选的卡也写进提交材料"
    assert "本次提交视频数量：2" in submit_text

    # 提交材料确实落在那一天目录的 05_submit 下，不是临时拼出来的假路径
    assert Path(bundle["submit_markdown"]).is_file()
    assert Path(bundle["submit_markdown"]).parent.name == "05_submit"


def test_selecting_only_unfinished_card_blocks_self_check(course_env) -> None:
    """选了一张没保存作业的卡：条件不通过，自查被明确阻止。"""
    readiness = day_submit_store.course_day_readiness(
        course_env.markdown, "day01", "", ["video-0003"]
    )
    assert readiness["ready"] is False
    scope_check = next(check for check in readiness["checks"] if check["code"] == "scope")
    assert scope_check["passed"] is False

    with pytest.raises(RuntimeError) as excinfo:
        day_submit_store.regenerate_day_submission(
            course_env.markdown, "day01", video_ids=["video-0003"]
        )
    assert "还没有保存任何视频作业" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 二、边界：空列表 / 重复 ID / 跨学习日
# ---------------------------------------------------------------------------

def test_empty_selection_is_rejected_instead_of_covering_whole_day(course_env) -> None:
    """一张卡都没勾：必须拒绝，不能静默退回「整天自查」。

    修复前 video_ids=[] 与 None 走同一分支，会把当天所有已保存作业的卡一起交上去，
    学生在多选面板里取消全部勾选后仍会触发全天提交。
    """
    with pytest.raises(RuntimeError) as excinfo:
        day_submit_store.regenerate_day_submission(course_env.markdown, "day01", video_ids=[])
    assert "请至少选择一张作业卡" in str(excinfo.value)

    with pytest.raises(RuntimeError) as excinfo:
        day_submit_store.course_day_readiness(course_env.markdown, "day01", "", [])
    assert "请至少选择一张作业卡" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        actions.run_self_check("day01", None, "", [])
    assert "请至少选择一张作业卡" in str(excinfo.value)


def test_empty_selection_marks_nothing_as_checked(course_env) -> None:
    """空列表调用「标记通过」不能把整天记成已自查。"""
    marked = day_submit_store.mark_day_self_check_passed(
        course_env.markdown, "day01", [], "SUB-EMPTY"
    )
    assert marked == []
    for item in (course_env.v1, course_env.v2, course_env.v3):
        assert _state_of(item, course_env.task_config) == {}


def test_duplicate_ids_are_deduplicated(course_env) -> None:
    """重复/带空格的 ID 不该让同一张卡被算两次或被拒绝。"""
    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown,
        "day01",
        video_ids=["video-0001", "video-0001", " video-0001 "],
    )
    assert bundle["submitted_video_ids"] == ["video-0001"]
    submit_text = Path(bundle["submit_markdown"]).read_text(encoding="utf-8")
    assert submit_text.count("### 视频 ") == 1
    assert "本次提交视频数量：1" in submit_text


def test_card_from_another_day_is_rejected(course_env) -> None:
    """混进别的学习日的卡：明确拒绝，不能把第二天那张悄悄并进来。"""
    with pytest.raises(RuntimeError) as excinfo:
        day_submit_store.regenerate_day_submission(
            course_env.markdown, "day01", video_ids=["video-0001", "video-0009"]
        )
    assert "没有找到当前选择的视频作业" in str(excinfo.value)

    with pytest.raises(RuntimeError) as excinfo:
        day_submit_store.course_day_readiness(
            course_env.markdown, "day01", "", ["video-0001", "video-0009"]
        )
    assert "没有找到当前选择的视频作业" in str(excinfo.value)


def test_unknown_card_is_rejected(course_env) -> None:
    with pytest.raises(RuntimeError) as excinfo:
        day_submit_store.regenerate_day_submission(
            course_env.markdown, "day01", video_ids=["video-9999"]
        )
    assert "没有找到当前选择的视频作业" in str(excinfo.value)


def test_actions_readiness_keeps_legacy_and_multi_semantics_apart(course_env, monkeypatch) -> None:
    """actions 层：video_ids=None 是老界面（整天），空列表才是「一张都没选」。"""
    monkeypatch.setattr(actions, "_current_course", lambda *a, **k: (course_env.markdown, course_env.course))
    monkeypatch.setattr(actions, "answer_window_status", lambda *a, **k: {"frozen": False, "granted": False})

    legacy = actions.submit_readiness("day01", "", None)
    assert legacy["submitted_video_count"] == 2, "老界面不带 video_ids 时仍按整天算"

    multi = actions.submit_readiness("day01", "", ["video-0001"])
    assert multi["submitted_video_count"] == 1, "多选时条件清单只算选中的卡"

    with pytest.raises(RuntimeError) as excinfo:
        actions.submit_readiness("day01", "", [])
    assert "请至少选择一张作业卡" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 三、已通过且未修改的卡 + 新卡混选
# ---------------------------------------------------------------------------

def test_passed_unchanged_card_is_skipped_when_mixed_with_new_card(course_env) -> None:
    """1 号卡上次已通过且没改，2 号卡是新内容：只交 2 号，不翻旧账。"""
    marked = day_submit_store.mark_day_self_check_passed(
        course_env.markdown, "day01", ["video-0001"], "SUB-OLD"
    )
    assert marked == ["video-0001"]

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001", "video-0002"]
    )

    assert bundle.get("unchanged_only") is not True, "有新卡时必须真的走自查"
    assert bundle["submitted_video_ids"] == ["video-0002"]
    submit_text = Path(bundle["submit_markdown"]).read_text(encoding="utf-8")
    assert V2_ANSWER in submit_text
    assert V1_ANSWER not in submit_text, "已通过且未修改的卡不应被重新送进自查"

    # 已通过的卡仍然显示为已自查，新卡仍是未自查
    statuses = {
        item["id"]: item["self_check_status"]
        for item in state._course_items(course_env.course)
    }
    assert statuses["video-0001"] == "checked"
    assert statuses["video-0002"] == "unchecked"


def test_all_selected_cards_already_passed_returns_unchanged_only(course_env) -> None:
    """两张都通过且没改：不重复自查，返回 unchanged_only 让上层直接重试云端。"""
    day_submit_store.mark_day_self_check_passed(
        course_env.markdown, "day01", ["video-0001", "video-0002"], "SUB-OLD"
    )
    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001", "video-0002"]
    )
    assert bundle["unchanged_only"] is True
    assert bundle["previous_submission_ids"] == ["SUB-OLD"]
    assert bundle["unchanged_video_ids"] == ["video-0001", "video-0002"]


# ---------------------------------------------------------------------------
# 四、完整链路：选卡 → 条件 → Codex → 本地逐卡记录 → 云端提交
# ---------------------------------------------------------------------------

def _patch_self_check_chain(monkeypatch, course_env, delivered: list, checked_fields: list) -> None:
    """只替换外部依赖（Codex CLI、云端 HTTP、档案推送），业务逻辑保持真实现。"""
    course_dir = course_env.root
    view_course = {
        "markdown_path": str(course_env.markdown),
        "download_dir": str(course_dir),
        "items": [
            {**item, "day_label": "第 1 天" if item["day_key"] == "day01" else "第 2 天"}
            for item in course_env.items.values()
        ],
    }
    monkeypatch.setattr(actions, "_load_ui_state", lambda: {"student_name": "张三", "school_name": "测试学校"})
    monkeypatch.setattr(actions, "_current_course", lambda *a, **k: (course_env.markdown, view_course))
    monkeypatch.setattr(actions.codex_setup, "check_cli", lambda: {"ok": True})
    monkeypatch.setattr(actions.runtime_context, "ensure_review_requirements",
                        lambda path: course_env.markdown)
    monkeypatch.setattr(actions.submit_review, "find_review_documents", lambda path: [])
    monkeypatch.setattr(actions.submit_review, "attach_learning_requirements",
                        lambda fields: (fields, []))
    monkeypatch.setattr(actions, "answer_window_evidence", lambda *a, **k: [])
    monkeypatch.setattr(actions, "_push_profile_best_effort", lambda *a, **k: None)

    def fake_codex(source_path, fields):
        checked_fields.append(dict(fields))
        return {
            "passed": True,
            "status": "passed",
            "summary": "作业符合要求",
            "issues": [],
            "suggestions": [],
            "grade": "A",
            "score": 92,
        }

    monkeypatch.setattr(actions.submit_review, "run_student_codex_check", fake_codex)
    monkeypatch.setattr(
        actions.submit_review,
        "save_review_outputs",
        lambda submission_id, fields, result, source: {
            "upload_json_path": str(course_env.root / f"{submission_id}_upload.json"),
            "report_path": str(course_env.root / f"{submission_id}_report.md"),
        },
    )
    monkeypatch.setattr(
        actions.submit_review,
        "save_local_submission",
        lambda *a, **k: ({"id": "SUB-LOCAL-1", "status": "self_check_passed"}, False),
    )

    def fake_deliver(submission):
        delivered.append(dict(submission))
        return {"ok": True, "receipt_no": "SC-20261104-AAAA01"}

    monkeypatch.setattr(actions.submission_bus, "deliver", fake_deliver)


def test_multi_card_self_check_chain_marks_only_selected_cards(course_env, monkeypatch) -> None:
    """两位卡混选的完整链路：只交选中的卡，只给选中的卡记「已自查」。"""
    delivered: list = []
    checked_fields: list = []
    _patch_self_check_chain(monkeypatch, course_env, delivered, checked_fields)

    result = actions.run_self_check(
        "day01", None, "", ["video-0001", "video-0002"]
    )

    assert result["passed"] is True
    assert result["check_status"] == "passed"
    assert result["cloud"]["ok"] is True
    assert result["self_check_state_error"] == "", (
        "逐卡通过记录必须真的写成功；写入链路报错时要带出来，不能静默"
    )

    assert len(checked_fields) == 1, "一次多卡自查只应触发一次 Codex 判定"
    fields = checked_fields[0]
    assert fields["learning_submitted_video_ids"] == "video-0001,video-0002"
    assert fields["learning_day_key"] == "day01"
    dirs = fields["learning_submitted_task_dirs"].split(";")
    assert dirs == [course_env.v1["task_dir"], course_env.v2["task_dir"]], (
        "交给自查的目录必须只有选中的两张卡，否则 Codex 会读进同一天别的卡"
    )

    assert len(delivered) == 1, "云端只应收到一次提交"
    assert delivered[0]["id"] == "SUB-LOCAL-1"

    # 逐卡本地记录：选中的两张记下通过，没选的卡和别的学习日都不能被标记
    for item in (course_env.v1, course_env.v2):
        record = _state_of(item, course_env.task_config)
        assert record.get("passed") is True
        assert record.get("content_sha256")
        assert record.get("submission_id")
    assert _state_of(course_env.v3, course_env.task_config) == {}
    assert _state_of(course_env.v9, course_env.task_config) == {}

    statuses = {
        item["id"]: item["self_check_status"]
        for item in state._course_items(course_env.course)
    }
    assert statuses["video-0001"] == "checked"
    assert statuses["video-0002"] == "checked"
    assert statuses["video-0003"] == "unchecked"
    assert statuses["video-0009"] == "unchecked"


def test_second_run_after_answer_change_rechecks_that_card(course_env, monkeypatch) -> None:
    """改过答案的卡必须重新自查——「已自查」不能变成永久免检。"""
    delivered: list = []
    checked_fields: list = []
    _patch_self_check_chain(monkeypatch, course_env, delivered, checked_fields)

    actions.run_self_check("day01", None, "", ["video-0001"])
    assert _state_of(course_env.v1, course_env.task_config)["passed"] is True

    _write_homework(
        Path(course_env.v1["task_dir"]), {"question_1": "改过的答案：电阻分流"}
    )

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001"]
    )
    assert bundle.get("unchanged_only") is not True
    assert bundle["submitted_video_ids"] == ["video-0001"]
    # 权威信号是指纹：内容变了就不能沿用上次通过记录。
    assert day_submit_store._passed_and_unchanged(course_env.v1, course_env.task_config) is False
    # 已知限制（接管文档 §3.B）：界面状态只看 homework_updated_at 与自查时间的先后，
    # 直接改文件不会更新该时间字段，所以这里仍可能显示「已自查」。这一条不做断言，
    # 避免把「暂时显示已自查」固化成预期行为；统一用指纹做状态版本是下一步工作。
