"""v0.9.9 直接读 0.9.0 的本地数据（0.9.0 → 0.9.9 一步升级）。

真实升级路径是 **0.9.0 直接升 0.9.9**，不是逐版本升。学生机器上留着 0.9.0
写的 `user_data/data/homework.db`，升级后 0.9.9 必须能原样打开、继续读写，
否则「装完新版作业记录全没了」。

这个用例用 0.9.0 真机跑出来的库（`compat_run/v090/user_data/data/homework.db`）
做输入：
* 0.9.9 的 `init_db` 能在它上面跑通（不重建、不丢表）；
* 列集合与当前代码一致（少列会被静默丢弃，多列会插入失败）；
* 已有数据能读出来，新数据能写进去。
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from storage import submission_store  # noqa: E402

# 0.9.0 真机跑出来的空库（40KB），随测试一起存档，保证换机器也能复现
V090_DB = CLIENT_ROOT.parent / "04_测试与联调" / "fixtures" / "upgrade" / "v090_homework.db"

needs_v090_data = pytest.mark.skipif(
    not V090_DB.exists(), reason="缺少 0.9.0 夹具库 04_测试与联调/fixtures/upgrade/v090_homework.db"
)


@needs_v090_data
def test_099_opens_090_database_without_migration(tmp_path: Path) -> None:
    db = tmp_path / "homework.db"
    shutil.copy2(V090_DB, db)

    with sqlite3.connect(db) as conn:
        tables_before = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cols_before = [row[1] for row in conn.execute("PRAGMA table_info(submissions)")]

    # 0.9.9 的建表/补列逻辑直接跑在 0.9.0 的库上
    submission_store.init_db(db, lambda: None)

    with sqlite3.connect(db) as conn:
        tables_after = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cols_after = [row[1] for row in conn.execute("PRAGMA table_info(submissions)")]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]

    assert integrity == "ok"
    assert tables_before <= tables_after, "升级不能丢掉 0.9.0 已有的表"
    assert cols_after == submission_store.SUBMISSION_COLUMNS, (
        "列集合必须与当前代码一致，否则旧库读不全新字段"
    )
    # 升级只允许「补列」，不允许「少列」。
    # 这里曾经写的是 ``len(cols_before) == len(cols_after)``——那等于要求升级
    # 一个字段都不许加，和 ``_ensure_schema`` 的 ``ALTER TABLE ... ADD COLUMN``
    # 机制正好相反：老库缺 withdrawn_* 三列时必然 22 != 25 假红，把「补列成功」
    # 报成「升级失败」。
    assert set(cols_before) <= set(cols_after), "升级不能丢掉 0.9.0 已有的列"


@needs_v090_data
def test_099_reads_and_writes_rows_in_090_database(tmp_path: Path) -> None:
    db = tmp_path / "homework.db"
    shutil.copy2(V090_DB, db)
    submission_store.init_db(db, lambda: None)

    row = {
        "id": "upgrade-090-row",
        "student_name": "E2E升级学生",
        "student_id": "E2E升级学生",
        "class_name": "",
        "school_name": "E2E兼容测试学校",
        "assignment_name": "E2E-CMP_版本兼容回归_请忽略",
        "source_path": "/course/Day01/Video001",
        "zip_path": "",
        "shared_path": "",
        "package_size": 0,
        "package_sha256": "",
        "content_sha256": "d" * 64,
        "status": "self_check_passed",
        "self_check_json": '{"passed": true, "score": 90}',
        "teacher_check_json": "",
        "teacher_note": "",
        "created_at": "2026-10-29 08:20:00",
        "updated_at": "2026-10-29 08:20:00",
        "review_upload_json_path": "",
        "cloud_receipt_json": "",
        "cloud_status": "submitted",
        "cloud_submitted_at": "",
    }
    submission_store.save_submission_dedup(db, row)

    rows = submission_store.list_submissions_by_student(db, "E2E升级学生")
    assert len(rows) == 1
    assert rows[0]["id"] == "upgrade-090-row"
    assert rows[0]["content_sha256"] == "d" * 64
    assert rows[0]["cloud_status"] == "submitted"
