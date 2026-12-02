from __future__ import annotations

from pathlib import Path
from types import ModuleType


def test_reporter_builds_dry_run_from_synthetic_data(
    tmp_path: Path,
    receiver_module: ModuleType,
    reporter_module: ModuleType,
    review_payload: dict[str, object],
) -> None:
    database = tmp_path / "reporter" / "review_results.db"
    receiver_module.init_db(database)
    receiver_module.save_payload(database, review_payload, "127.0.0.1")

    roster = tmp_path / "synthetic_roster.csv"
    roster.write_text(
        "student_id,student_name,class_name,school_name\n"
        "SMOKE-001,测试学生,测试班,测试学校\n"
        "SMOKE-002,未提交学生,测试班,测试学校\n",
        encoding="utf-8-sig",
    )
    output_dir = tmp_path / "reports"
    config = reporter_module.ReporterConfig(
        database_path=database,
        poll_interval_seconds=1,
        limit=50,
        roster_csv_path=roster,
        output_dir=output_dir,
        task_start_date=None,
        task_end_date=None,
        report_mode="daily",
        total_review_model="synthetic-model",
        total_review_api_key="",
        total_review_base_url="",
        total_review_api_type="auto",
        wecom_send_mode="webhook",
        wecom_corp_id="",
        wecom_agent_id="",
        wecom_agent_secret="",
        wecom_to_user="",
        wecom_webhook_url="",
        mark_reported_without_webhook=False,
        receiver_base_url="",
        receiver_admin_token="",
        close_assignment_after_final=False,
        delete_results_after_close=False,
    )

    rows = reporter_module.list_pending_results(database, 50, "reminded_at")
    assert len(rows) == 1
    summary = reporter_module.build_summary_payload(rows, reporter_module.load_roster(roster))
    assert summary["total_submitted"] == 1
    assert summary["batches"][0]["assignment_name"] == "隔离冒烟作业"
    assert reporter_module.run_once(config, dry_run=True, mark_dry_run=False, skip_total_review=True) is True
    assert output_dir.is_dir()
    assert any(output_dir.iterdir())
