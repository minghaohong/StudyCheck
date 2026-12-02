# -*- coding: utf-8 -*-
"""`dashboard.repair_queue` 的契约测试（无需数据库）。

跑法：
    cd 02_后端/homework_web
    python -m pytest dashboard/tests_repair_queue.py -q
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from dashboard.repair_queue import (
    ITEM_FIELDS,
    ITEM_REQUIRED_FIELDS,
    MAX_SAMPLE_EVENTS,
    build_queue_document,
    build_repair_queue,
    count_groups,
    group_id_of,
    main,
)

COURSE = "计算机网络"

# 黄恩琪 H2 真聚合器出的 fixture（234 事件 / 34 个视频问题组；2026-12-01 契约化修正后）。
REAL_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "h2_error_fixture.json"
# 非法原因码负例 fixture：3 条视频事件的原因码全不在三值白名单，仅用于演示整批拒收/告警。
NEGATIVE_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "h2_error_fixture_negative.json"


def real_events() -> list[dict]:
    data = json.loads(REAL_FIXTURE.read_text(encoding="utf-8-sig"))
    return data["events"] if isinstance(data, dict) else data


# 用仓库内临时目录，不依赖系统 Temp（沙箱下 pytest 的 tmp_path 清理会 PermissionError）。
_SANDBOX = Path(__file__).resolve().parent / "_tb1_sandbox"


@pytest.fixture(scope="module", autouse=True)
def _sandbox_cleanup():
    yield
    shutil.rmtree(_SANDBOX, ignore_errors=True)


def write_sample(events) -> Path:
    _SANDBOX.mkdir(exist_ok=True)
    path = _SANDBOX / "sample.json"
    path.write_text(json.dumps({"events": events}, ensure_ascii=False), encoding="utf-8")
    return path


def make_event(
    *,
    assignment_id="CS-NET-2026-A",
    bvid="BV1xx411c7mD",
    part=5,
    reason="invalid_video_link",
    student_id="stu-001",
    dedup_key="evt-0001",
    at="2026-11-24T09:12:00+08:00",
    event_type="video_error",
    uploader="王道计算机考研",
    duration=1874,
    url=None,
    extra=None,
):
    payload = {
        "bvid": bvid,
        "p": part,
        "failure_reason": reason,
        "course": COURSE,
        "uploader": uploader,
        "duration_seconds": duration,
    }
    if url is not None:
        payload["url"] = url
    if extra:
        payload.update(extra)
    return {
        "event_type": event_type,
        "assignment_id": assignment_id,
        "student_id": student_id,
        "payload": payload,
        "dedup_key": dedup_key,
        "client_event_at": at,
    }


# 1 ------------------------------------------------------------------------- #
def test_empty_input_yields_empty_list():
    assert build_repair_queue([]) == []


# 2 ------------------------------------------------------------------------- #
def test_single_event_has_exactly_contract_fields():
    items = build_repair_queue([make_event()])
    assert len(items) == 1
    item = items[0]
    assert set(item) == set(ITEM_FIELDS)
    assert len(item) == 15
    assert set(ITEM_REQUIRED_FIELDS).issubset(item)
    assert item["assignment_id"] == "CS-NET-2026-A"
    assert item["bvid"] == "BV1xx411c7mD"
    assert item["p"] == 5
    assert isinstance(item["p"], int) and not isinstance(item["p"], bool)
    assert item["reason_code"] == "invalid_video_link"
    assert item["reason_codes_extra"] == []
    assert item["uploader"] == "王道计算机考研"
    assert item["affected_students"] == 1
    assert item["first_seen"] == "2026-11-24T09:12:00+08:00"
    assert item["last_seen"] == "2026-11-24T09:12:00+08:00"
    assert item["sample_event_ids"] == ["evt-0001"]
    assert item["old_url"] == "https://www.bilibili.com/video/BV1xx411c7mD/?p=5"
    assert item["duration_seconds"] == 1874
    assert item["other_bvids"] == []


# 3 ------------------------------------------------------------------------- #
def test_same_key_is_deduped_into_one_item():
    events = [
        make_event(student_id="stu-001", dedup_key="evt-1", at="2026-11-24T09:00:00+08:00"),
        make_event(student_id="stu-002", dedup_key="evt-2", at="2026-11-25T10:00:00+08:00"),
        make_event(student_id="stu-001", dedup_key="evt-3", at="2026-11-26T11:00:00+08:00"),
    ]
    items = build_repair_queue(events)
    assert len(items) == 1
    item = items[0]
    # 去重学生数，不是事件数
    assert item["affected_students"] == 2
    assert item["sample_event_ids"] == ["evt-1", "evt-2", "evt-3"]
    assert item["first_seen"] == "2026-11-24T09:00:00+08:00"
    assert item["last_seen"] == "2026-11-26T11:00:00+08:00"


# 4 ------------------------------------------------------------------------- #
def test_multi_reason_keeps_one_main_and_puts_rest_in_extra():
    events = [
        make_event(reason="invalid_video_link", dedup_key="e1"),
        make_event(reason="non_video_direct_link", dedup_key="e2"),
        make_event(reason="video_unavailable", dedup_key="e3"),
    ]
    item = build_repair_queue(events)[0]
    # 主因按契约 §5.2 优先级：video_unavailable > non_video_direct_link > invalid_video_link
    assert item["reason_code"] == "video_unavailable"
    assert item["reason_codes_extra"] == ["non_video_direct_link", "invalid_video_link"]
    assert len(build_repair_queue(events)) == 1


# 5 ------------------------------------------------------------------------- #
def test_default_does_not_truncate_and_cap_is_opt_in(caplog):
    events = [
        make_event(bvid=f"BV{i:010d}", part=i + 1, dedup_key=f"e{i}", student_id=f"s{i}")
        for i in range(13)
    ]
    # 契约无组数上限，默认必须全出
    assert len(build_repair_queue(events, max_groups=None)) == 13
    assert len(build_repair_queue(events)) == 13
    with caplog.at_level(logging.WARNING):
        capped = build_repair_queue(events, max_groups=10)
    assert len(capped) == 10
    assert "TRUNCATED" in caplog.text
    assert "dropped 3" in caplog.text
    assert len(build_repair_queue(events, max_groups=0)) == 0


# 6 ------------------------------------------------------------------------- #
def test_group_id_rule_has_no_reason_code():
    bvid = "BV1xx411c7mD"
    assert group_id_of("CS-NET-2026-A", bvid, 5) == f"VID-CS-NET-2026-A-{bvid}-p5"
    events = [
        make_event(reason="invalid_video_link", dedup_key="a"),
        make_event(reason="video_unavailable", dedup_key="b"),
    ]
    item = build_repair_queue(events)[0]
    assert item["group_id"] == f"VID-CS-NET-2026-A-{bvid}-p5"
    for code in ("invalid_video_link", "video_unavailable", "non_video_direct_link"):
        assert code not in item["group_id"]


# 7 ------------------------------------------------------------------------- #
def test_skips_non_video_and_malformed_rows():
    events = [
        make_event(),                                        # 唯一合法
        make_event(event_type="log", dedup_key="x1"),        # 非视频事件
        make_event(bvid="not-a-bvid", dedup_key="x2"),       # bvid 非法
        make_event(part=0, dedup_key="x3"),                  # p < 1
        make_event(part=True, dedup_key="x4"),               # p 是布尔
        make_event(reason="synthetic_wrong_part", dedup_key="x5"),  # 非白名单原因码
        make_event(at=None, dedup_key="x6"),                 # 无时间戳
    ]
    items = build_repair_queue(events, max_groups=None)
    assert len(items) == 1
    assert items[0]["sample_event_ids"] == ["evt-0001"]


# 8 ------------------------------------------------------------------------- #
def test_sample_event_ids_capped_at_twenty():
    events = [
        make_event(student_id=f"s{i}", dedup_key=f"e{i}")
        for i in range(MAX_SAMPLE_EVENTS + 5)
    ]
    item = build_repair_queue(events)[0]
    assert len(item["sample_event_ids"]) == MAX_SAMPLE_EVENTS
    assert item["affected_students"] == MAX_SAMPLE_EVENTS + 5


# 9 ------------------------------------------------------------------------- #
def test_document_top_level_shape():
    doc = build_queue_document([make_event()], generated_at="2026-11-30T22:30:00+08:00")
    assert set(doc) == {
        "schema",
        "contract_version",
        "queue_kind",
        "course",
        "generated_at",
        "source",
        "items",
    }
    assert doc["schema"] == "studycheck.video_repair_queue.v1"
    assert doc["contract_version"] == doc["schema"]
    assert doc["queue_kind"] == "video"
    assert doc["course"] == COURSE
    assert doc["generated_at"].endswith("+08:00")
    assert "Z" not in doc["generated_at"]
    assert set(doc["source"]) == {"producer", "pipeline_version", "h2_table", "batch_id"}
    assert len(doc["items"]) == 1


# 10 ------------------------------------------------------------------------ #
def test_accepts_model_like_objects_and_orders_by_affected_students():
    def obj(**kwargs):
        return SimpleNamespace(**kwargs)

    many = [
        obj(
            event_type="video_error",
            assignment_id="A",
            student_id=f"s{i}",
            dedup_key=f"e{i}",
            client_event_at="2026-11-30T20:00:00+08:00",
            created_at=None,
            payload={"bvid": "BV1yy411c7mE", "p": 9, "failure_reason": "video_unavailable"},
        )
        for i in range(3)
    ]
    one = [
        obj(
            event_type="video_error",
            assignment_id="A",
            student_id="solo",
            dedup_key="z1",
            client_event_at="2026-11-30T21:00:00+08:00",
            created_at=None,
            payload={"bvid": "BV1zz411c7mF", "p": 2, "failure_reason": "non_video_direct_link"},
        )
    ]
    items = build_repair_queue(many + one)
    assert [item["bvid"] for item in items] == ["BV1yy411c7mE", "BV1zz411c7mF"]
    assert items[0]["affected_students"] == 3
    assert items[0]["uploader"] == ""  # 缺失时为空串，键不得省略
    assert items[0]["duration_seconds"] == 0


# 11 ------------------------------------------------------------------------ #
def test_affected_students_may_be_zero_for_automatic_probe():
    """契约 §3.1 #7：下界是 >= 0，0 表示仅自动巡检触发，允许入队。"""
    item = build_repair_queue([make_event(student_id="")])[0]
    assert item["affected_students"] == 0
    item = build_repair_queue([make_event(student_id=None)])[0]
    assert item["affected_students"] == 0


# 12 ------------------------------------------------------------------------ #
def test_assignment_bvid_p_is_unique_across_whole_queue():
    """任务卡 V4：同一 (assignment_id, bvid, p) 不得重复（K3 重复即整份拒收）。"""
    events = [
        make_event(student_id=f"s{i}", dedup_key=f"e{i}", at=f"2026-11-24T09:{i:02d}:00+08:00")
        for i in range(5)
    ] + [
        make_event(bvid="BV1yy411c7mE", part=9, student_id="x", dedup_key="y"),
        make_event(bvid="BV1yy411c7mE", part=10, student_id="x", dedup_key="z"),
    ]
    items = build_repair_queue(events, max_groups=None)
    triples = [(i["assignment_id"], i["bvid"], i["p"]) for i in items]
    quads = [(i["assignment_id"], i["bvid"], i["p"], i["reason_code"]) for i in items]
    assert len(triples) == len(set(triples)) == 3
    assert len(quads) == len(set(quads))
    assert not any("status" in item for item in items)


# 13 ------------------------------------------------------------------------ #
def test_old_url_is_normalized_not_byte_compared():
    """契约 §3.6.2：scheme→https、host→www、路径→/{BV}/、p 不补零、丢 t/vd_source。"""
    raw = "http://m.bilibili.com/video/BV1xx411c7mD?p=05&t=10&vd_source=abc"
    item = build_repair_queue([make_event(url=raw)])[0]
    assert item["old_url"] == "https://www.bilibili.com/video/BV1xx411c7mD/?p=5"


def test_non_video_direct_link_outputs_empty_old_url_and_zero_duration():
    """契约 §3.1 #12 豁免：合集页/专栏页合成不出分 P，old_url 必须是空串且不报错。"""
    item = build_repair_queue([make_event(reason="non_video_direct_link")])[0]
    assert item["old_url"] == ""
    assert item["duration_seconds"] == 0
    assert len(item) == 15


def test_non_video_as_secondary_reason_still_synthesizes():
    """多原因时按**主因**判断：主因 video_unavailable + 附加 non_video 不豁免。"""
    events = [
        make_event(reason="non_video_direct_link", dedup_key="a"),
        make_event(reason="video_unavailable", dedup_key="b"),
    ]
    item = build_repair_queue(events)[0]
    assert item["reason_code"] == "video_unavailable"
    assert item["reason_codes_extra"] == ["non_video_direct_link"]
    assert item["old_url"] == "https://www.bilibili.com/video/BV1xx411c7mD/?p=5"


def test_explicit_space_url_is_kept_not_rewritten():
    """显式给出的非视频 URL 原样保留：规范化只抹写法差异，不改 host 与路径结构。"""
    raw = "https://space.bilibili.com/123456789/channel/collectiondetail?sid=998877"
    item = build_repair_queue([make_event(reason="non_video_direct_link", url=raw)])[0]
    assert item["old_url"] == raw


# 14 ------------------------------------------------------------------------ #
def test_real_fixture_default_mode_keeps_all_34_groups():
    """真数据回归：默认不截断，34 组一条不许丢（修正前 27 组：12 条 9 位 bvid + 1 条非法原因码被挡）。"""
    events = real_events()
    assert len(events) == 234
    assert count_groups(events) == 34
    items = build_repair_queue(events)
    assert len(items) == 34
    triples = [(i["assignment_id"], i["bvid"], i["p"]) for i in items]
    assert len(triples) == len(set(triples)) == 34
    for item in items:
        assert set(item) == set(ITEM_FIELDS)
        assert item["group_id"] == f"VID-{item['assignment_id']}-{item['bvid']}-p{item['p']}"


# 15 ------------------------------------------------------------------------ #
def test_real_fixture_explicit_cap_must_warn_not_silent(caplog):
    """显式截断必须留告警原文，不许静默丢组（任务卡 V4 的反面要求）。"""
    events = real_events()
    with caplog.at_level(logging.WARNING):
        items = build_repair_queue(events, max_groups=10)
    assert len(items) == 10
    assert "TRUNCATED" in caplog.text
    assert "kept 10 of 34 groups" in caplog.text
    assert "dropped 24" in caplog.text


# 16 ------------------------------------------------------------------------ #
def test_real_fixture_triggers_no_key_fallback(caplog):
    """修正后 64 条视频事件全写契约键 failure_reason，正式 fixture 不得触发兜底。

    兜底逻辑本身保留（见 test_key_fallback_counts_single_degraded_event），
    只是正式 fixture 不再命中它；KEY_FALLBACK 一出现即表示上游又写错了键。
    """
    with caplog.at_level(logging.WARNING):
        items = build_repair_queue(real_events())
    assert len(items) == 34
    assert "KEY_FALLBACK" not in caplog.text


# 16b ----------------------------------------------------------------------- #
def test_real_fixture_has_no_lost_groups(caplog):
    """修正后正式 fixture 不应有整组消失：64 条视频事件全部进清单。

    整组消失的告警逻辑本身保留（见 test_bad_bvid_loses_whole_group），
    只是正式 fixture 不再命中它。
    """
    with caplog.at_level(logging.WARNING):
        items = build_repair_queue(real_events())
    assert len(items) == 34
    assert "整组消失" not in caplog.text


# 16c ----------------------------------------------------------------------- #
def test_bad_bvid_loses_whole_group(caplog):
    """小 fixture：bad bvid 导致整组消失时必须告警（修正前正式 fixture 的 7 组就是这么丢的）。"""
    events = [
        make_event(bvid="BV1XXXXXXXX", dedup_key="bad1"),  # 9 位 bvid，非合法
        make_event(bvid="BV1XXXXXXXX", student_id="stu-002", dedup_key="bad2"),
        make_event(dedup_key="good1"),  # 对照：合法组正常进清单
    ]
    with caplog.at_level(logging.WARNING):
        items = build_repair_queue(events)
    assert len(items) == 1
    assert items[0]["sample_event_ids"] == ["good1"]
    assert "invalid_key 涉及 1 个组整组消失" in caplog.text


# 16d ----------------------------------------------------------------------- #
def test_negative_fixture_illegal_reason_rejected_as_batch(caplog):
    """负例 fixture：非法原因码整批拒收、告警，不产出任何条目。"""
    data = json.loads(NEGATIVE_FIXTURE.read_text(encoding="utf-8-sig"))
    events = data["events"]
    assert len(events) == 3
    with caplog.at_level(logging.WARNING):
        items = build_repair_queue(events)
    assert items == []
    assert "SKIPPED_EVENTS" in caplog.text
    assert "'invalid_reason': 3" in caplog.text


# 17 ------------------------------------------------------------------------ #
def test_key_fallback_counts_single_degraded_event(caplog):
    event = make_event()
    event["payload"].pop("failure_reason")
    event["payload"]["reason_code"] = "invalid_video_link"
    with caplog.at_level(logging.WARNING):
        items = build_repair_queue([event])
    assert len(items) == 1
    assert "KEY_FALLBACK: 1/1" in caplog.text


# 18 ------------------------------------------------------------------------ #
def test_course_mixed_refuses_to_export(capsys):
    """不带 --course 且多课程时，必须 exit 2，且不得落盘半合规文档。"""
    sample = write_sample(real_events())
    out = _SANDBOX / "mixed.json"
    code = main([f"--sample={sample}", f"--out={out}"])
    assert code == 2
    err = capsys.readouterr().err
    assert "ERROR COURSE_MIXED" in err
    assert "3 个课程" in err
    assert "§3.1 #3" in err
    assert not out.exists()


# 19 ------------------------------------------------------------------------ #
def test_course_flag_filters_instead_of_relabelling(capsys):
    sample = write_sample(real_events())
    out = _SANDBOX / "english.json"
    code = main([f"--sample={sample}", f"--out={out}", "--course=英语精读（造数据）"])
    assert code == 0
    capsys.readouterr()
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["course"] == "英语精读（造数据）"
    assert {item["course"] for item in doc["items"]} == {"英语精读（造数据）"}
    assert len(doc["items"]) == 7  # 修正前 4：该课 12 条视频事件里 8 条因 9 位 bvid 被挡


# 20 ------------------------------------------------------------------------ #
def test_course_flag_with_unknown_course_fails(capsys):
    sample = write_sample(real_events())
    out = _SANDBOX / "empty.json"
    code = main([f"--sample={sample}", f"--out={out}", "--course=不存在的课"])
    assert code == 2
    assert "ERROR COURSE_EMPTY" in capsys.readouterr().err
    assert not out.exists()
