"""v0.9.9 旧成绩不被新失败覆盖（客户端本地库）。

真实反馈（CvBN 2026-10-28）：
    第一个任务的评分消失了。截图只能证明「结果页显示失败」，不能证明服务端丢了
    数据；本地这边确实存在一条能把成绩清掉的路径：

    ``save_submission_dedup`` 遇到「同一次提交、同样内容」时会用同一个 id
    ``INSERT OR REPLACE``。学生原样再点一次自查、或换网络重试时，Codex 偶发判
    失败，整行就被替换成「未通过」，评分随之清零 —— 旧成绩被新失败覆盖。

口径（《方向纠正与验收方案》P0 第二条）：
* 同内容重查失败 → 保留原来已通过的行（评分、状态都不动）；
* 内容变了再失败 → 允许产生新记录，旧通过记录仍然在；
* 先失败后通过 → 允许覆盖（这是升级，不是丢失）。
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from storage import submission_store  # noqa: E402


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "homework.db"
    submission_store.init_db(path, lambda: None)
    return path


def _row(**overrides) -> dict:
    row = {
        "id": "sub-1",
        "student_name": "梁培杰",
        "student_id": "梁培杰",
        "class_name": "",
        "school_name": "广州新华学院",
        "assignment_name": "V11 自由安排",
        "source_path": "/course/Day01/Video001",
        "zip_path": "",
        "shared_path": "",
        "package_size": 0,
        "package_sha256": "",
        "content_sha256": "a" * 64,
        "status": "self_check_passed",
        "self_check_json": '{"passed": true, "score": 92}',
        "teacher_check_json": "",
        "teacher_note": "",
        "created_at": "2026-10-28 18:00:00",
        "updated_at": "2026-10-28 18:00:00",
        "review_upload_json_path": "",
        "cloud_receipt_json": "",
        "cloud_status": "submitted",
    }
    row.update(overrides)
    return row


def test_failed_recheck_of_same_content_keeps_passed_row(tmp_path: Path) -> None:
    db = _db(tmp_path)
    submission_store.save_submission_dedup(db, _row())

    saved, replaced = submission_store.save_submission_dedup(
        db,
        _row(id="sub-2", status="self_check_failed", self_check_json='{"passed": false}', updated_at="2026-10-28 19:00:00"),
    )

    assert replaced is True
    assert saved["id"] == "sub-1", "同内容复用同一行，不新增版本"
    rows = submission_store.list_submissions_by_student(db, "梁培杰")
    assert len(rows) == 1
    assert rows[0]["status"] == "self_check_passed", "旧成绩不能被新失败覆盖"
    assert "92" in str(rows[0]["self_check_json"])


def test_failed_recheck_of_changed_content_keeps_old_row(tmp_path: Path) -> None:
    """改了内容但这次没通过：本地仍保留上一条通过记录，不被失败顶掉。"""
    db = _db(tmp_path)
    submission_store.save_submission_dedup(db, _row())

    submission_store.save_submission_dedup(
        db,
        _row(id="sub-2", content_sha256="b" * 64, status="self_check_failed",
             self_check_json='{"passed": false}', source_path="/course/Day01/Video001"),
    )

    rows = submission_store.list_submissions_by_student(db, "梁培杰")
    assert len(rows) == 1, "本地按「学生+作业+视频目录」只存最新一条，服务端才保留全部版本"
    assert rows[0]["status"] == "self_check_passed"
    assert rows[0]["content_sha256"] == "a" * 64, "失败的修改不能顶掉通过的旧内容"


def test_passing_later_overwrites_failed_row(tmp_path: Path) -> None:
    db = _db(tmp_path)
    submission_store.save_submission_dedup(
        db, _row(status="self_check_failed", self_check_json='{"passed": false}')
    )

    saved, replaced = submission_store.save_submission_dedup(
        db, _row(status="self_check_passed", self_check_json='{"passed": true, "score": 90}')
    )

    assert replaced is True
    rows = submission_store.list_submissions_by_student(db, "梁培杰")
    assert len(rows) == 1
    assert saved["status"] == "self_check_passed"
    assert rows[0]["status"] == "self_check_passed"


def test_new_content_that_passes_updates_same_row(tmp_path: Path) -> None:
    """真修改并通过：同一行更新，不产生重复记录（版本历史由服务端保存）。"""
    db = _db(tmp_path)
    submission_store.save_submission_dedup(db, _row(id="sub-1", content_sha256="a" * 64))
    saved, replaced = submission_store.save_submission_dedup(
        db, _row(id="sub-2", content_sha256="c" * 64, status="self_check_passed")
    )

    rows = submission_store.list_submissions_by_student(db, "梁培杰")
    assert len(rows) == 1
    assert replaced is True
    assert saved["id"] == "sub-1", "复用原记录 id，学生看到的是同一条作业的最新结果"
    assert rows[0]["content_sha256"] == "c" * 64
