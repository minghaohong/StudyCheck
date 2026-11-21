"""「撤销误传提交」与「权威进度对齐」的回归测试（2026-11-12 学生原话诉求）。

学生原话：

    每个视频自查上传后能删除上传，这是多少个视频以内的第几个视频，
    或者是有什么方案能对齐真正的进度，在后端对齐。

两件事分别固定在这里：

A. **撤销**：提交记录不物理删除（版本号必须连续），只翻成 ``withdrawn``；
   关联卡片回到「未自查」，且**下一次保存不会把它复活**——这是最容易踩的坑：
   ``progress_io._merge_self_check_state`` 会拿磁盘上更新的时间戳回填。
B. **第几个/共几个**：按展示顺序（index + 标题自然序）算，只数视频卡，
   绝不拿 ``video_number`` / ``index`` 充当（接续/历史数据这两个字段常常是 0）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from learning import day_submit_store, progress_authority, progress_io
from storage import submission_store


def _db(tmp_path: Path) -> Path:
    db = tmp_path / "homework.db"
    submission_store.init_db(db, lambda: tmp_path.mkdir(parents=True, exist_ok=True))
    return db


def _row(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": "sub-1",
        "student_name": "张三",
        "student_id": "张三",
        "class_name": "一班",
        "school_name": "测试校",
        "assignment_name": "第 1 天作业",
        "source_path": "D:/x/course.md",
        "status": "self_check_passed",
        "cloud_receipt_json": "",
        "cloud_status": "received",
        "cloud_submitted_at": "2026-11-12 10:00:00",
        "created_at": "2026-11-12 09:00:00",
        "updated_at": "2026-11-12 10:00:00",
    }
    base.update(overrides)
    return base


def test_withdraw_marks_status_without_deleting_row(tmp_path: Path) -> None:
    db = _db(tmp_path)
    submission_store.save_submission(db, _row())
    marked = submission_store.mark_submission_withdrawn(db, "sub-1", lambda: "2026-11-12 11:00:00")

    assert marked["status"] == "withdrawn"
    assert marked["cloud_status"] == "withdrawn"
    assert marked["previous_cloud_status"] == "received"
    assert marked["withdrawn_at"] == "2026-11-12 11:00:00"
    # 行还在：版本号、教师端回查都靠它
    assert submission_store.get_submission(db, "sub-1") is not None
    # 已不属于「待补交队列」
    assert submission_store.list_submissions_by_student(db, "张三")[0]["status"] == "withdrawn"


def test_withdraw_is_idempotent(tmp_path: Path) -> None:
    db = _db(tmp_path)
    submission_store.save_submission(db, _row())
    submission_store.mark_submission_withdrawn(db, "sub-1", lambda: "2026-11-12 11:00:00")
    again = submission_store.mark_submission_withdrawn(db, "sub-1", lambda: "2026-11-12 12:00:00")
    assert again["withdrawn_at"] == "2026-11-12 11:00:00", "重复撤销不该改写时间"


def test_withdraw_unknown_id_raises(tmp_path: Path) -> None:
    db = _db(tmp_path)
    try:
        submission_store.mark_submission_withdrawn(db, "nope", lambda: "2026-11-12 11:00:00")
    except ValueError as exc:
        assert "找不到" in str(exc)
    else:  # pragma: no cover - 明确失败比沉默好
        raise AssertionError("不存在的提交应当报错")


def test_resave_after_withdraw_keeps_revocation_marks(tmp_path: Path) -> None:
    """撤销之后再保存同一行，撤销留痕不许被整行 REPLACE 清掉。

    现场路径：学生撤销 → 发现只是名字写错 → 改完重新自查。重新自查构造的
    记录里没有 ``withdrawn_at`` / ``previous_cloud_status``，而
    ``save_submission`` 是 ``INSERT OR REPLACE`` 逐列全给，缺键就等于写 NULL：
    撤销标记消失、``previous_cloud_status`` 丢失，重新提交拿不到 v+1。
    """
    db = _db(tmp_path)
    submission_store.save_submission(db, _row())
    submission_store.mark_submission_withdrawn(db, "sub-1", lambda: "2026-11-12 11:00:00", "传错文件")

    resaved = _row(status="self_check_passed", updated_at="2026-11-12 13:00:00")
    submission_store.save_submission(db, resaved)

    row = submission_store.get_submission(db, "sub-1")
    assert row is not None
    assert row["withdrawn_at"] == "2026-11-12 11:00:00", "撤销时间不能被重存清空"
    assert row["withdrawn_reason"] == "传错文件"
    assert row["previous_cloud_status"] == "received", "原云端状态是 v+1 的依据，不能丢"


def test_explicit_empty_revocation_marks_still_clear(tmp_path: Path) -> None:
    """反过来：调用方显式给了空串，就按调用方为准（重新提交要能清标记）。"""
    db = _db(tmp_path)
    submission_store.save_submission(db, _row())
    submission_store.mark_submission_withdrawn(db, "sub-1", lambda: "2026-11-12 11:00:00")

    submission_store.save_submission(
        db, _row(withdrawn_at="", withdrawn_reason="", previous_cloud_status="")
    )
    row = submission_store.get_submission(db, "sub-1")
    assert row is not None
    assert row["withdrawn_at"] == ""


def test_save_submission_tolerates_missing_optional_columns(tmp_path: Path) -> None:
    """最小记录（不带云端/撤销字段）也必须能写进去，不能撞 NOT NULL 约束。

    ``withdrawn_*`` / ``cloud_*`` 在建表语句里是 ``NOT NULL DEFAULT ''``，
    而 SQLite 的 DEFAULT 只对「INSERT 里没出现这一列」生效；整行写入时缺键
    会传 NULL 直接触发 ``IntegrityError``，学生看到的是「保存记录失败」。
    """
    db = _db(tmp_path)
    submission_store.save_submission(
        db,
        {
            "id": "sub-min",
            "student_name": "李四",
            "student_id": "李四",
            "class_name": "",
            "assignment_name": "第 1 天作业",
            "source_path": "D:/x/course.md",
            "status": "self_check_failed",
            "created_at": "2026-11-12 09:00:00",
            "updated_at": "2026-11-12 09:00:00",
        },
    )
    row = submission_store.get_submission(db, "sub-min")
    assert row is not None
    assert row["withdrawn_at"] == ""
    assert row["cloud_status"] == ""


def test_clear_self_check_state_writes_fresh_timestamp(tmp_path: Path, monkeypatch) -> None:
    """撤销后卡片回到「未自查」，且时间戳必须比磁盘更**新**。

    写成空串的话，``progress_io._merge_self_check_state`` 会把磁盘上的旧时间戳
    判为「更新」并回填，下一次保存就把「已通过」复活了。
    """
    item = {
        "self_check_status": "checked",
        "self_check_updated_at": "2026-11-12 10:00:00",
        "self_check_submission_id": "sub-1",
        "self_check_content_sha256": "abc123",
        "task_dir": "",
    }
    cleared = day_submit_store.clear_self_check_state(item, {})
    assert cleared is True
    assert item["self_check_status"] == "unchecked"
    assert item["self_check_submission_id"] == ""
    assert item["self_check_content_sha256"] == ""
    assert item["self_check_updated_at"] > "2026-11-12 10:00:00"


def test_merge_does_not_resurrect_withdrawn_self_check(tmp_path: Path, monkeypatch) -> None:
    """跑一次真实的 save_progress：磁盘上的「已通过」不许盖回内存里的「未自查」。"""
    progress_path = tmp_path / "learning_progress.json"
    monkeypatch.setattr(progress_io, "_PROGRESS_SAVE_LOCK", progress_io._PROGRESS_SAVE_LOCK)

    disk_item = {
        "index": 1,
        "title": "第一集",
        "self_check_status": "checked",
        "self_check_updated_at": "2026-11-12 10:00:00",
        "self_check_submission_id": "sub-1",
    }
    progress_path.write_text(
        progress_io.json.dumps(
            {"courses": {"k1": {"title": "课程", "items": {"v1": disk_item}}}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    memory_item = dict(disk_item)
    day_submit_store.clear_self_check_state(memory_item, {})
    memory_item["self_check_updated_at"] = "2030-01-01 00:00:00"  # 保证比磁盘新
    progress = {"courses": {"k1": {"title": "课程", "items": {"v1": memory_item}}}}
    progress_io.save_progress(progress_path, progress)

    saved = progress_io.json.loads(progress_path.read_text(encoding="utf-8"))["courses"]["k1"]["items"]["v1"]
    assert saved["self_check_status"] == "unchecked", saved
    assert saved["self_check_submission_id"] == "", saved


def test_authority_counts_only_video_items_in_display_order() -> None:
    course = {
        "items": {
            "v1": {"index": 1, "title": "第 1 集", "completed": True, "homework_status": "completed"},
            "v2": {"index": 2, "title": "第 2 集", "completed": False, "self_check_status": "checked"},
            "v3": {"index": 10, "title": "第 10 集", "completed": False},
            "hw": {"index": 3, "title": "作业卡", "no_video": True},
            "old": {"index": 4, "title": "停用", "active": False},
        }
    }
    authority = progress_authority.course_progress_authority(course)
    assert authority["video_total"] == 3
    assert authority["video_completed"] == 1
    assert authority["homework_done"] == 1
    assert authority["self_check_done"] == 1
    # 下一个没看完的是自然序第 2 个
    assert authority["next_video_number"] == 2
    assert authority["next_video_id"] == "v2"
    assert "第 2 / 共 3" in authority["position_text"]


def test_authority_ignores_zero_index_legacy_cards() -> None:
    """接续来的卡 index 全是 0：位置必须仍按自然序给出 1..N，而不是一律 0。"""
    course = {
        "items": {
            "a": {"index": 0, "title": "视频 2"},
            "b": {"index": 0, "title": "视频 10"},
            "c": {"index": 0, "title": "视频 1"},
        }
    }
    assert progress_authority.item_position(course, "a")["number"] == 2
    assert progress_authority.item_position(course, "b")["number"] == 3
    assert progress_authority.item_position(course, "c")["number"] == 1
    assert progress_authority.item_position(course, "c")["total"] == 3


def test_item_position_unknown_id_is_zero() -> None:
    course = {"items": {"a": {"index": 1, "title": "唯一"}}}
    result = progress_authority.item_position(course, "missing")
    assert result["number"] == 0
    assert result["total"] == 1


def test_authority_all_done_text() -> None:
    course = {"items": {"a": {"index": 1, "title": "唯一", "completed": True}}}
    authority = progress_authority.course_progress_authority(course)
    assert authority["next_video_number"] == 0
    assert "已全部看完" in authority["position_text"]


def test_submission_item_ids_reads_self_check_payload() -> None:
    """提交记录里的 ``submitted_video_ids`` 是撤销时定位卡片的唯一线索。"""
    from web_desktop import actions

    row = {
        "self_check_json": '{"submitted_video_ids": ["v1", "v2", "v1"], "video_id": "v3"}'
    }
    assert actions._submission_item_ids(row) == ["v1", "v2", "v3"]
    assert actions._submission_item_ids({"self_check_json": "not json"}) == []
    assert actions._submission_item_ids({}) == []


def test_legacy_withdraw_respects_newer_card_state(tmp_path: Path) -> None:
    """旧记录按「同一天」回退时必须尊重时间护栏。

    学生撤销一条两天前的提交，不能把今天刚重查通过的卡一起清掉——
    那等于用一次撤销毁掉最新的自查结果。
    """
    from web_desktop import actions

    items = {
        "old_card": {
            "id": "old_card",
            "day_key": "day01",
            "self_check_status": "checked",
            "self_check_updated_at": "2026-11-10 09:00:00",
            "self_check_submission_id": "legacy",
            "task_dir": "",
        },
        "fresh_card": {
            "id": "fresh_card",
            "day_key": "day01",
            "self_check_status": "checked",
            "self_check_updated_at": "2026-11-12 20:00:00",
            "self_check_submission_id": "newer",
            "task_dir": "",
        },
        "other_day": {
            "id": "other_day",
            "day_key": "day02",
            "self_check_status": "checked",
            "self_check_updated_at": "2026-11-09 09:00:00",
            "task_dir": "",
        },
    }
    submission = {
        "self_check_json": '{"learning_day_key": "day01"}',
        "updated_at": "2026-11-11 12:00:00",
    }
    cleared = actions._clear_day_cards_for_legacy_submission(submission, items, {})
    assert cleared == ["old_card"]
    assert items["fresh_card"]["self_check_status"] == "checked"
    assert items["other_day"]["self_check_status"] == "checked"
    assert items["old_card"]["self_check_status"] == "unchecked"

