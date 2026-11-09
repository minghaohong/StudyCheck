"""v0.9.9 身份归一与身份告警（服务端）。

两个真实缺陷（2026-10-29 线上链路测试发现）：

1. **写法不一致就查不到。** 客户端在本地没有 student_id 时会拼
   ``姓名@学校`` 去请求，而提交落库用的是纯姓名。同一个学生在
   ``/api/status`` 里因此查不到自己的提交 —— 「交了看不见」会以新形态复发。
2. **占位身份静默 200。** 未绑定身份时客户端用「学生用户@本地安全模式」请求，
   服务端照样 200 回一份空数据，学生分不清「没作业」和「没绑定」。

修复边界（测试即契约）：
- 精确匹配永远优先，补位只在「精确为空」时发生；
- 补位必须留痕（``identity.normalized_from`` / ``identity_warning``）；
- 学校写法差异只有在判为同一所学校时才放宽，独立学院一律不放宽、不回显数据。
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from tests._layout import client_root


ROOT = client_root().parent
RECEIVER = ROOT / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

from receiver_server import (  # noqa: E402
    PUBLIC_CLIENT_KEY,
    ReceiverConfig,
    ReceiverHandler,
    ReceiverHTTPServer,
    _review_data_is_empty,
    init_db,
    schools_are_compatible,
    student_identity_variants,
)


def _payload(*, submission_id: str = "idn-test-0001", school: str = "广州新华学院") -> dict:
    return {
        "upload_id": f"upload-{submission_id}",
        "source": "local-codex-reviewer",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "batch-identity",
            "school_name": school,
            "assignment_name": "V11 自由安排",
            "assignment_id": "A-V11",
            "learning_day_key": "day07",
            "checked_at": "2026-10-28T22:03:00+08:00",
        },
        "results": [
            {
                "student_id": "梁培杰",
                "student_name": "梁培杰",
                "score": 88,
                "max_score": 100,
                "status": "passed",
                "issues": [],
                "extra": {"submission_id": submission_id, "submission_version": 1, "school_name": school},
            }
        ],
    }


@pytest.fixture()
def receiver(tmp_path: Path):
    database = tmp_path / "review.sqlite3"
    init_db(database)
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1",
        port=0,
        database_path=database,
        api_token="private-test-token",
        admin_token="admin-test-token",
        auto_close_after_final=False,
        auto_close_time="00:00",
        auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield database, base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _submit(base: str, payload: dict) -> dict:
    request = urllib.request.Request(
        base + "/api/review-results",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + PUBLIC_CLIENT_KEY},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def _status(base: str, **params: str) -> dict:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v})
    request = urllib.request.Request(
        base + "/api/status?" + query,
        headers={"Authorization": "Bearer " + PUBLIC_CLIENT_KEY},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


# ==== 纯函数 ====


def test_variants_keep_exact_match_first() -> None:
    assert student_identity_variants("梁培杰@广州新华学院", "梁培杰") == ["梁培杰@广州新华学院", "梁培杰"]


def test_variants_without_at_do_not_invent_ids() -> None:
    """纯姓名身份不该凭空多出候选，避免把补位变成模糊匹配。"""
    assert student_identity_variants("梁培杰", "") == ["梁培杰"]
    assert student_identity_variants("梁培杰", "梁培杰") == ["梁培杰"]


def test_variants_empty_identity_returns_empty() -> None:
    assert student_identity_variants("", "") == []
    assert student_identity_variants("", "梁培杰") == ["梁培杰"]


def test_schools_compatible_accepts_campus_suffix() -> None:
    assert schools_are_compatible("广州新华学院", "广州新华学院东莞校区") is True
    assert schools_are_compatible("广州新华学院", "广州新华学院") is True


def test_schools_compatible_rejects_independent_college() -> None:
    """独立学院不能并进母体 —— 这是学校归一化的红线。"""
    assert schools_are_compatible("广州新华学院", "广州新华学院天河学院") is False
    assert schools_are_compatible("广州工商学院", "广州工商学院三水校区") is True


def test_schools_compatible_rejects_unrelated() -> None:
    assert schools_are_compatible("广州新华学院", "广州工商学院") is False
    assert schools_are_compatible("", "广州新华学院") is False


def test_review_data_empty_detection() -> None:
    assert _review_data_is_empty({}) is True
    assert _review_data_is_empty({"items": [], "points": []}) is True
    assert _review_data_is_empty({"items": [{"a": 1}]}) is False
    assert _review_data_is_empty({"topics": {"x": 1}}) is False


# ==== /api/status 端到端 ====


def test_exact_identity_is_untouched(receiver) -> None:
    """精确匹配是主路径：不得出现补位标记，也不该冒被告警。"""
    _, base = receiver
    _submit(base, _payload())

    result = _status(base, student_id="梁培杰", school_name="广州新华学院")

    assert result["ok"] is True
    assert result["count"] == 1
    assert result["identity"]["normalized"] is False
    assert result["identity"]["requested_student_id"] == "梁培杰"
    assert "identity_normalized" not in result
    assert "identity_warning" not in result


def test_at_suffix_identity_finds_the_same_records(receiver) -> None:
    """旧客户端拼的「姓名@学校」要能查到同一批提交，并且留痕。"""
    _, base = receiver
    _submit(base, _payload())

    result = _status(base, student_id="梁培杰@广州新华学院", school_name="广州新华学院")

    assert result["count"] == 1, "补位失败就等于学生交完还是看不见"
    assert result["items"][0]["student_id"] == "梁培杰"
    assert result["identity"]["normalized"] is True
    assert result["identity"]["matched_student_id"] == "梁培杰"
    assert result["identity_normalized"] is True
    assert result["identity_warning"]["code"] == "IDENTITY_NORMALIZED"


def test_placeholder_identity_is_flagged_not_silent(receiver) -> None:
    """未绑定身份必须给明确告警，不能只回一份空数据。"""
    _, base = receiver
    _submit(base, _payload())

    result = _status(base, student_id="学生用户@本地安全模式", school_name="本地安全模式")

    assert result["ok"] is True
    assert result["count"] == 0
    assert result["identity_warning"]["code"] == "IDENTITY_PLACEHOLDER"
    assert "个人资料" in result["identity_warning"]["message"]


def test_missing_identity_keeps_old_error_code_and_adds_hint(receiver) -> None:
    """0.9.0 依赖 MISSING_STUDENT_ID；新字段只能是加法。"""
    _, base = receiver
    with pytest.raises(urllib.error.HTTPError) as denied:
        _status(base, school_name="广州新华学院")
    assert denied.value.code == 400
    body = json.loads(denied.value.read().decode())
    assert body["error_code"] == "MISSING_STUDENT_ID"
    assert body["identity_warning"]["code"] == "IDENTITY_PLACEHOLDER"


def test_compatible_school_spelling_is_relaxed(receiver) -> None:
    _, base = receiver
    _submit(base, _payload())

    result = _status(base, student_id="梁培杰", school_name="广州新华学院东莞校区")

    assert result["count"] == 1
    assert result["identity"]["school_relaxed"] is True
    assert result["identity"]["matched_school_name"] == "广州新华学院"
    assert result["identity_warning"]["code"] == "SCHOOL_RELAXED"


def test_independent_college_does_not_leak_records(receiver) -> None:
    """同名学生在别校有记录时，只告诉学校名，不回显任何成绩。"""
    _, base = receiver
    _submit(base, _payload())

    result = _status(base, student_id="梁培杰", school_name="广州新华学院天河学院")

    assert result["count"] == 0
    assert result["items"] == []
    assert result["identity_warning"]["code"] == "SCHOOL_MISMATCH"
    assert result["identity_warning"]["schools"] == ["广州新华学院"]
    assert result["identity"]["school_relaxed"] is False


def test_unrelated_school_gets_no_record_message(receiver) -> None:
    _, base = receiver
    _submit(base, _payload())

    result = _status(base, student_id="查无此人", school_name="广州新华学院")

    assert result["count"] == 0
    assert result["identity_warning"]["code"] == "NO_RECORD"


def test_unknown_identity_does_not_invent_results(receiver) -> None:
    """补位不是模糊匹配：前缀不同的人不能被当成同一个人。"""
    _, base = receiver
    _submit(base, _payload())

    result = _status(base, student_id="梁培@广州新华学院", school_name="广州新华学院")

    assert result["count"] == 0


def test_same_name_in_two_schools_never_mixes_without_school(receiver) -> None:
    """不带学校查同名：两校都有记录时必须拒绝回显，不能把两校数据混在一起。"""
    _, base = receiver
    _submit(base, _payload(submission_id="idn-a", school="广州新华学院"))
    _submit(base, _payload(submission_id="idn-b", school="广州工商学院"))

    result = _status(base, student_id="梁培杰")

    assert result["count"] == 0, "跨校同名不能合并回显"
    assert result["items"] == []
    assert result["identity_warning"]["code"] == "AMBIGUOUS_IDENTITY"
    assert set(result["identity_warning"]["schools"]) == {"广州新华学院", "广州工商学院"}
