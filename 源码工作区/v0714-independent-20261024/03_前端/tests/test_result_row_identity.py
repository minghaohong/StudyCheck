"""结果卡片字段语义回归护栏（真实 HTTP 复测 2026-11-13 抓到）。

发现过程：起真服务打 ``GET /api/state``，拿 ``results[0].submission_id`` 去
``POST /api/submission/withdraw``，后端报
**「找不到这条提交记录，刷新后再试。」**

根因：``state`` 把 ``submission_id`` 取成了 ``cloud_receipt.submission_id``
（云端下发的一串 hex），而撤销 / 重试 / 补传接口一律按本地 ``submissions.id``
查库。两个 id 长得像，前端按钮侥幸用的是 ``row.id`` 所以学生侧没炸，但接口
语义是错的 —— 任何按快照字段调接口的调用方都会踩。

同时发现 ``report_path`` 读的是**不存在的列** ``review_report_path``（真实列名
``review_upload_json_path``），导致「打开报告目录」按钮从来没渲染过。
"""
from __future__ import annotations

import json

from web_desktop import state


def _row(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "abc123def456",
        "assignment_name": "第1周 Day01",
        "status": "submitted",
        "cloud_status": "received",
        "cloud_submitted_at": "2026-11-12 21:00:00",
        "cloud_receipt_json": json.dumps({"submission_id": "9681a59e318c", "version": 3}),
        "self_check_json": json.dumps({"passed": True, "summary": "通过", "submission_version": 3}),
        "review_upload_json_path": r"D:\x\reports\upload_abc.json",
        "withdrawn_at": "",
        "withdrawn_reason": "",
        "previous_cloud_status": "",
        "updated_at": "2026-11-12 21:00:00",
        "created_at": "2026-11-12 21:00:00",
    }
    base.update(overrides)
    return base


def test_submission_id_is_local_id_not_cloud_receipt() -> None:
    """``submission_id`` 必须是本地 id —— 撤销/重试接口认的是它。"""
    rows = state._result_rows([_row()])
    assert rows[0]["id"] == "abc123def456"
    assert rows[0]["submission_id"] == "abc123def456", "不能再下发云端回执 id"


def test_cloud_receipt_id_exposed_separately() -> None:
    """云端回执 id 单独给一个字段，供诊断与教师端对账。"""
    rows = state._result_rows([_row()])
    assert rows[0]["cloud_submission_id"] == "9681a59e318c"


def test_cloud_submission_id_empty_when_no_receipt() -> None:
    rows = state._result_rows([_row(cloud_receipt_json="")])
    assert rows[0]["cloud_submission_id"] == ""
    assert rows[0]["submission_id"] == "abc123def456"


def test_report_path_uses_real_column() -> None:
    """``review_report_path`` 这列不存在，读它永远是空串 → 按钮不出现。"""
    rows = state._result_rows([_row()])
    assert rows[0]["report_path"].endswith("upload_abc.json")


def test_report_path_empty_when_column_missing() -> None:
    rows = state._result_rows([_row(review_upload_json_path="")])
    assert rows[0]["report_path"] == ""


def test_withdraw_accepts_cloud_receipt_id(tmp_path) -> None:
    """容错：调用方误传云端回执 id 时，撤销要能反查到本地记录。"""
    from storage import submission_store

    db = tmp_path / "homework.db"
    submission_store.init_db(db, lambda: None)
    saved, _dup = submission_store.save_submission_dedup(
        db,
        {
            "id": "abc123def456",
            "student_name": "1",
            "student_id": "1",
            "class_name": "测试班",
            "school_name": "测试校",
            "assignment_name": "第1周 Day01",
            "source_path": "x.md",
            "zip_path": "",
            "shared_path": "",
            "package_size": 0,
            "package_sha256": "",
            "content_sha256": "",
            "status": "submitted",
            "self_check_json": "{}",
            "teacher_check_json": "",
            "teacher_note": "",
            "created_at": "2026-11-12 21:00:00",
            "updated_at": "2026-11-12 21:00:00",
            "review_upload_json_path": "",
            "cloud_receipt_json": json.dumps({"submission_id": "deadbeefcafe"}),
            "cloud_status": "received",
            "cloud_submitted_at": "2026-11-12 21:00:00",
        },
    )
    local_id = str(saved["id"])
    found = submission_store.find_submission_by_cloud_id(db, "deadbeefcafe")
    assert found is not None
    assert str(found["id"]) == local_id
    assert submission_store.find_submission_by_cloud_id(db, "不存在") is None
