from datetime import datetime, timezone, timedelta
from learning import homework_deadline
from workflows import assignment_sync


def test_personal_cached_rule_overrides_expired_md_and_restores_default(monkeypatch):
    now=datetime(2026,11,25,12,tzinfo=timezone.utc)
    config={"course_title":"作业A","homework_deadline":{"enabled":True,"deadline_iso":"2026-11-24T20:00:00"}}
    rule={"deadline_at":"2026-11-26T20:00:00+08:00","deadline_source":"personal"}
    monkeypatch.setattr(assignment_sync,"cached_rule_for_assignment",lambda name: rule)
    state=homework_deadline.status_for(config,now)
    assert not state["overdue"] and state["source_text"]=="教师个人截止时间"
    rule.update(deadline_at="2026-11-24T20:00:00+08:00",deadline_source="assignment")
    assert homework_deadline.status_for(config,now)["overdue"]
    rule["deadline_at"]=None
    assert not homework_deadline.status_for(config,now)["enabled"]


def test_local_deadline_boundary_and_timezone(monkeypatch):
    monkeypatch.setattr(assignment_sync,"cached_rule_for_assignment",lambda name:{})
    now=datetime(2026,11,25,12,tzinfo=timezone.utc)
    config={"homework_deadline":{"enabled":True,"deadline_iso":now.isoformat()}}
    assert not homework_deadline.status_for(config,now)["overdue"]
    assert homework_deadline.status_for(config,now+timedelta(seconds=1))["overdue"]
    assert isinstance(homework_deadline.status_for(config)["overdue"],bool)
