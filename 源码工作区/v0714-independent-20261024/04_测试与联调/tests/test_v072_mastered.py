# -*- coding: utf-8 -*-
"""v0.7.2 错题「已掌握」服务端持久化测试（不依赖 Django 运行环境）。

历史问题：v0.7.1 勾选「已掌握」只写浏览器 localStorage，换机、清缓存、
重装后标记全丢，学习档案也带不走。

本组用例锁死四件事：

1. ``issue_key`` 必须和错题本去重用的 ``_topic_key()`` 同一套算法，
   否则前端标记的键和服务端算出来的对不上；
2. 写入幂等（唯一约束 upsert），取消勾选是真删除；
3. 表缺失 / 库不存在 / 库只读时只降级，不抛异常、不伪造标记；
4. ``wrong_book()`` 把服务端标记回填进每一条错题，读不到时退化成
   ``mastered_available=False``（前端据此用本地标记兜底）。
"""

import io
import json
import sqlite3
import sys
import types
from pathlib import Path

import pytest
from tests._layout import backend_root

RECEIVER_DIR = backend_root() / "receiver"
if str(RECEIVER_DIR) not in sys.path:
    sys.path.insert(0, str(RECEIVER_DIR))

import review_hub  # noqa: E402


SCHOOL = "示例学校"
STUDENT = "张三"
SID = "张三@示例学校"
OTHER_STUDENT = "李四"
OTHER_SID = "李四@示例学校"
ASSIGNMENT = "A-1"
ISSUE = "分数加减"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _make_django_db(path: Path) -> None:
    """与 dashboard/migrations/0012_masteredissue.py 生成的表结构一致。"""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE dashboard_masteredissue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_ref TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL,
            issue_key TEXT NOT NULL,
            issue_message TEXT NOT NULL DEFAULT '',
            mastered_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX unique_mastered_issue
            ON dashboard_masteredissue (student_ref, assignment_key, issue_key);
        """
    )
    conn.commit()
    conn.close()


def _make_review_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE review_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            learning_day_label TEXT NOT NULL DEFAULT '',
            checked_at TEXT NOT NULL DEFAULT '',
            score REAL NOT NULL DEFAULT 0,
            max_score REAL NOT NULL DEFAULT 100,
            status TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            issues_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.commit()
    conn.close()


def _insert_review(path: Path, *, issues: list, assignment_key: str = ASSIGNMENT) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        """
        INSERT INTO review_results (
            school_name, student_name, student_id, assignment_name, assignment_key,
            learning_day_key, learning_day_label, checked_at, score, max_score,
            status, summary, issues_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            SCHOOL, STUDENT, SID, "光学作业", assignment_key,
            "day-1", "第 1 天", "2026-10-01T09:00:00+08:00", 80, 100,
            "passed", "", json.dumps(issues, ensure_ascii=False), "2026-10-01T09:00:00+08:00",
        ),
    )
    conn.commit()
    conn.close()


def _rows(path: Path) -> list[dict]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM dashboard_masteredissue ORDER BY id"
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


@pytest.fixture()
def dbs(tmp_path: Path) -> tuple[Path, Path]:
    django_db = tmp_path / "accounts.sqlite3"
    review_db = tmp_path / "review_results.db"
    _make_django_db(django_db)
    _make_review_db(review_db)
    return django_db, review_db


def _set(django_db: Path, **overrides):
    payload = {
        "student_id": SID,
        "school_name": SCHOOL,
        "student_name": STUDENT,
        "assignment_key": ASSIGNMENT,
        "issue_key": ISSUE,
        "issue_message": "同分母相加忘记约分。",
        "mastered": True,
    }
    payload.update(overrides)
    return review_hub.set_mastered(django_db, **payload)


def _keys(django_db: Path, **overrides):
    payload = {"student_id": SID, "school_name": SCHOOL, "student_name": STUDENT}
    payload.update(overrides)
    return review_hub.mastered_keys(django_db, **payload)


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------


def test_set_mastered_writes_one_row(dbs):
    django_db, _ = dbs
    outcome = _set(django_db)
    assert outcome["ok"] is True
    assert outcome["mastered"] is True
    assert outcome["issue_key"] == ISSUE
    rows = _rows(django_db)
    assert len(rows) == 1
    assert rows[0]["student_ref"] == SID
    assert rows[0]["assignment_key"] == ASSIGNMENT
    assert rows[0]["issue_key"] == ISSUE
    assert rows[0]["issue_message"] == "同分母相加忘记约分。"
    assert rows[0]["mastered_at"]


def test_set_mastered_is_idempotent(dbs):
    django_db, _ = dbs
    first = _set(django_db)
    second = _set(django_db)
    assert first["ok"] is True and second["ok"] is True
    assert len(_rows(django_db)) == 1


def test_unmastered_deletes_row(dbs):
    django_db, _ = dbs
    _set(django_db)
    outcome = _set(django_db, mastered=False)
    assert outcome["ok"] is True
    assert outcome["mastered"] is False
    assert _rows(django_db) == []


def test_unmastered_on_missing_row_is_ok(dbs):
    django_db, _ = dbs
    outcome = _set(django_db, mastered=False)
    assert outcome["ok"] is True
    assert _rows(django_db) == []


def test_same_issue_in_two_assignments_coexist(dbs):
    django_db, _ = dbs
    _set(django_db)
    _set(django_db, assignment_key="A-2")
    assert len(_rows(django_db)) == 2


def test_blank_identity_is_rejected(dbs):
    django_db, _ = dbs
    outcome = _set(django_db, student_id="", school_name="", student_name="")
    assert outcome["ok"] is False
    assert outcome["reason"] == "no_identity"
    assert _rows(django_db) == []


def test_missing_assignment_is_rejected(dbs):
    django_db, _ = dbs
    outcome = _set(django_db, assignment_key="")
    assert outcome["ok"] is False
    assert outcome["reason"] == "no_assignment"


def test_missing_issue_key_is_rejected(dbs):
    django_db, _ = dbs
    outcome = _set(django_db, issue_key="", issue_message="")
    assert outcome["ok"] is False
    assert outcome["reason"] == "no_issue_key"


# ---------------------------------------------------------------------------
# 键算法：必须与错题本 _topic_key() 完全一致
# ---------------------------------------------------------------------------


def test_issue_key_matches_topic_key_algorithm(dbs):
    django_db, review_db = dbs
    message = "标点符号错误。"
    _insert_review(review_db, issues=[{"level": "warn", "message": message}])
    book = review_hub.wrong_book(review_db=review_db, django_db=django_db, student_id=SID)
    item = book["items"][0]
    # 服务端下发的 topic_key 就是错题本去重用的键
    assert item["topic_key"] == review_hub._topic_key(item["topic"])

    # 前端把 topic 原文回传，服务端归一后仍然是同一个键
    outcome = _set(django_db, issue_key="", issue_message=item["topic"])
    assert outcome["issue_key"] == item["topic_key"]
    refreshed = review_hub.wrong_book(review_db=review_db, django_db=django_db, student_id=SID)
    assert refreshed["items"][0]["mastered"] is True


def test_issue_key_normalizes_whitespace_and_case(dbs):
    django_db, _ = dbs
    # _topic_key 会去掉所有空白并转小写，前端传原文也能和服务端对上
    outcome = _set(django_db, issue_key="  Missing Units  ")
    assert outcome["issue_key"] == review_hub._topic_key("Missing Units")
    assert outcome["issue_key"] == "missingunits"
    same = _set(django_db, issue_key="missingunits")
    assert same["issue_key"] == outcome["issue_key"]
    assert len(_rows(django_db)) == 1


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------


def test_mastered_keys_returns_written_keys(dbs):
    django_db, _ = dbs
    _set(django_db)
    keys, available = _keys(django_db)
    assert available is True
    assert keys == {(ASSIGNMENT, ISSUE)}


def test_mastered_keys_isolates_students(dbs):
    django_db, _ = dbs
    _set(django_db)
    _set(
        django_db,
        student_id=OTHER_SID,
        student_name=OTHER_STUDENT,
        issue_key="单位换算",
    )
    mine, _ = _keys(django_db)
    assert mine == {(ASSIGNMENT, ISSUE)}
    theirs, _ = _keys(django_db, student_id=OTHER_SID, student_name=OTHER_STUDENT)
    assert theirs == {(ASSIGNMENT, "单位换算")}


def test_mastered_keys_without_identity_is_empty(dbs):
    django_db, _ = dbs
    _set(django_db)
    keys, available = _keys(django_db, student_id="", school_name="", student_name="")
    assert keys == set()
    # 没有身份不等于读不到表，不该触发前端的降级提示
    assert available is True


# ---------------------------------------------------------------------------
# 降级路径
# ---------------------------------------------------------------------------


def test_table_missing_degrades(dbs, tmp_path: Path):
    _, _ = dbs
    empty = tmp_path / "empty.sqlite3"
    sqlite3.connect(empty).close()
    keys, available = _keys(empty)
    assert keys == set()
    assert available is False
    outcome = _set(empty)
    assert outcome["ok"] is False
    assert outcome["reason"] == "table_missing"


def test_database_missing_degrades(tmp_path: Path):
    missing = tmp_path / "nope.sqlite3"
    keys, available = _keys(missing)
    assert keys == set()
    assert available is False
    outcome = _set(missing)
    assert outcome["ok"] is False
    assert outcome["reason"] in {"db_unavailable", "no_db"}
    # 绝不因为标记而新建空库
    assert not missing.exists()


def test_read_only_database_degrades(dbs, monkeypatch):
    django_db, _ = dbs
    real = review_hub._write_connection

    def _readonly(path):
        connection = real(path)
        if connection is not None:
            connection.execute("PRAGMA query_only = ON")
        return connection

    monkeypatch.setattr(review_hub, "_write_connection", _readonly)
    outcome = _set(django_db)
    assert outcome["ok"] is False
    assert outcome["reason"] in {"db_readonly", "db_error"}
    assert _rows(django_db) == []


def test_corrupt_database_degrades(tmp_path: Path):
    broken = tmp_path / "broken.sqlite3"
    broken.write_bytes(b"not a sqlite database at all")
    keys, available = _keys(broken)
    assert keys == set()
    assert available is False
    outcome = _set(broken)
    assert outcome["ok"] is False
    assert outcome["reason"] in {"db_readonly", "db_error", "table_missing"}


# ---------------------------------------------------------------------------
# 错题本回填
# ---------------------------------------------------------------------------


def _book(review_db: Path, django_db: Path | None = None):
    return review_hub.wrong_book(
        review_db=review_db,
        django_db=django_db,
        student_id=SID,
        school_name=SCHOOL,
        student_name=STUDENT,
    )


def test_wrong_book_marks_mastered_items(dbs):
    django_db, review_db = dbs
    _insert_review(
        review_db,
        issues=[{"level": "warn", "message": "分数加减"}, {"level": "info", "message": "书写工整"}],
    )
    _set(django_db, issue_key="分数加减")
    book = _book(review_db, django_db)
    assert book["mastered_available"] is True
    flags = {item["topic"]: item["mastered"] for item in book["items"]}
    assert flags == {"分数加减": True, "书写工整": False}
    assert book["counts"]["mastered"] == 1


def test_wrong_book_without_django_db_keeps_v071_shape(dbs):
    """老调用方不传 django_db 时，错题本行为与 v0.7.1 完全一致。"""
    django_db, review_db = dbs
    _insert_review(review_db, issues=[{"level": "warn", "message": "分数加减"}])
    _set(django_db)
    book = _book(review_db)
    assert book["mastered_available"] is False
    assert book["items"][0]["mastered"] is False
    assert book["counts"]["items"] == 1


def test_wrong_book_survives_mastered_table_failure(dbs, tmp_path: Path):
    """已掌握表坏掉，错题本仍然要给得出结果（不能整页挂掉）。"""
    _, review_db = dbs
    broken = tmp_path / "broken.sqlite3"
    broken.write_bytes(b"not a sqlite database at all")
    _insert_review(review_db, issues=[{"level": "warn", "message": "分数加减"}])
    book = _book(review_db, broken)
    assert book["mastered_available"] is False
    assert len(book["items"]) == 1
    assert book["items"][0]["mastered"] is False
    assert book["data_error"] == ""


# ---------------------------------------------------------------------------
# receiver 接线：POST /api/v1/wrong-book/mastered 的契约
# ---------------------------------------------------------------------------


class _FakeHandler:
    """只实现 _handle_mastered_issue 真正用到的那几个属性。"""

    def __init__(self, body: dict, django_db: Path, review_db: Path):
        import receiver_server

        raw = json.dumps(body).encode("utf-8")
        self.headers = {"Content-Type": "application/json", "Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.responses: list[tuple[int, dict]] = []
        self._timer_read_json_body = types.MethodType(
            receiver_server.ReceiverHandler._timer_read_json_body, self
        )
        self.server = types.SimpleNamespace(
            config=types.SimpleNamespace(
                teacher_feedback_db_path=django_db,
                database_path=review_db,
            )
        )

    def respond(self, *args):
        self.responses.append((args[0], json.loads(args[-1].decode("utf-8"))))

    def _v1_paths(self):
        return {
            "review_db": self.server.config.database_path,
            "django_db": self.server.config.teacher_feedback_db_path,
            "learning_db": self.server.config.database_path.parent / "learning_sessions.db",
        }

    @property
    def status(self) -> int:
        return self.responses[0][0]

    @property
    def payload(self) -> dict:
        return self.responses[0][1]


def _post(body: dict, django_db: Path, review_db: Path) -> _FakeHandler:
    import receiver_server

    handler = _FakeHandler(body, django_db, review_db)
    receiver_server.ReceiverHandler._handle_mastered_issue(handler)
    return handler


def test_post_mastered_returns_envelope(dbs):
    django_db, review_db = dbs
    handler = _post(
        {
            "student_id": SID,
            "school_name": SCHOOL,
            "student_name": STUDENT,
            "assignment_key": ASSIGNMENT,
            "issue_key": " 分数加减。",
            "issue_message": "分数加减。",
            "mastered": True,
        },
        django_db,
        review_db,
    )
    assert handler.status == 200
    assert handler.payload["ok"] is True
    assert handler.payload["data"] == {"mastered": True, "issue_key": ISSUE}
    assert len(_rows(django_db)) == 1


def test_post_mastered_requires_identity(dbs):
    django_db, review_db = dbs
    handler = _post({"assignment_key": ASSIGNMENT, "issue_key": ISSUE}, django_db, review_db)
    assert handler.status == 400
    assert handler.payload["error"]["code"] == "INVALID_PAYLOAD"
    assert _rows(django_db) == []


def test_post_mastered_requires_issue_key(dbs):
    django_db, review_db = dbs
    handler = _post({"student_id": SID, "assignment_key": ASSIGNMENT}, django_db, review_db)
    assert handler.status == 400
    assert handler.payload["error"]["code"] == "INVALID_PAYLOAD"


def test_post_mastered_reports_unavailable_instead_of_500(dbs, tmp_path: Path):
    _, review_db = dbs
    empty = tmp_path / "empty.sqlite3"
    sqlite3.connect(empty).close()
    handler = _post(
        {"student_id": SID, "assignment_key": ASSIGNMENT, "issue_key": ISSUE, "mastered": True},
        empty,
        review_db,
    )
    assert handler.status == 503
    assert handler.payload["ok"] is False
    assert handler.payload["error"]["code"] == "MASTERED_UNAVAILABLE"
    assert handler.payload["reason"] == "table_missing"


# ---------------------------------------------------------------------------
# 学习档案：导出带得走，恢复回得来
# ---------------------------------------------------------------------------


def _export(django_db: Path, review_db: Path) -> dict:
    import student_flow

    return student_flow.profile_export(
        review_db=review_db,
        django_db=django_db,
        learning_db=django_db.parent / "learning_sessions.db",
        student_id=SID,
        school_name=SCHOOL,
        student_name=STUDENT,
    )


def test_profile_export_includes_mastered_issues(dbs):
    django_db, review_db = dbs
    _set(django_db)
    profile = _export(django_db, review_db)
    assert profile["counts"]["mastered_issues"] == 1
    assert len(profile["mastered_issues"]) == 1
    assert profile["mastered_issues"][0]["issue_key"] == ISSUE
    assert profile["mastered_issues"][0]["student_ref"] == SID


def test_profile_export_isolates_other_students(dbs):
    django_db, review_db = dbs
    _set(django_db)
    _set(django_db, student_id=OTHER_SID, student_name=OTHER_STUDENT, issue_key="单位换算")
    profile = _export(django_db, review_db)
    assert profile["counts"]["mastered_issues"] == 1
    assert profile["mastered_issues"][0]["issue_key"] == ISSUE


def test_profile_restore_plans_mastered_issues(dbs):
    import student_flow

    django_db, review_db = dbs
    _set(django_db)
    bundle = _export(django_db, review_db)
    result = student_flow.profile_restore(bundle=bundle, device_state={})
    assert result["counts"]["mastered_issues"] == 1
    entry = result["plan"]["mastered_issues"][0]
    assert entry["assignment_key"] == ASSIGNMENT
    assert entry["issue_key"] == ISSUE


def test_profile_restore_skips_new_machine_marks(dbs):
    import student_flow

    django_db, review_db = dbs
    _set(django_db)
    bundle = _export(django_db, review_db)
    result = student_flow.profile_restore(
        bundle=bundle,
        device_state={"mastered_issues": [{"assignment_key": ASSIGNMENT, "issue_key": ISSUE}]},
    )
    assert result["counts"]["mastered_issues"] == 0
    assert result["plan"]["mastered_issues"] == []


def test_profile_restore_rejects_other_students_marks(dbs):
    """档案是学生自己保存的文件，里面塞别人的标记不能恢复到自己名下。"""
    import student_flow

    django_db, review_db = dbs
    _set(django_db)
    bundle = _export(django_db, review_db)
    bundle["mastered_issues"] = [
        {
            "student_ref": OTHER_SID,
            "school_name": SCHOOL,
            "student_name": OTHER_STUDENT,
            "assignment_key": ASSIGNMENT,
            "issue_key": "单位换算",
            "issue_message": "米和厘米混淆。",
            "mastered_at": "2026-10-20T09:00:00+00:00",
        }
    ]
    result = student_flow.profile_restore(bundle=bundle, device_state={})
    assert result["counts"]["mastered_issues"] == 0
