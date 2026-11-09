"""Run the shipped Codex self-check on controlled L005/L007 local submission sets."""
import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLIENT = ROOT / "work" / "v074-full-audit-20261022" / "StudyCheck_v0.7.4_全量交接_20261022" / "03_前端"
sys.path.insert(0, str(CLIENT))

from services import codex_service  # noqa: E402
from storage import report_store  # noqa: E402
from workflows import runtime_context  # noqa: E402

BASE = Path(__file__).resolve().parent / "variable-card-e2e"
CARDS = {
    "L005": {
        "title": "Luna、Sol、Astra 怎么选",
        "q1": "本片讨论按任务难度选择模型与思考强度。简短文案先用快速配置，复杂调研再提高思考强度，并比较耗时与结果。依据约 00:20 的配置界面。",
        "q2": "先列出文案和调研的验收要求，分别试用配置，把输出质量与耗时记入表格，再按任务是否满足验收条件决定。",
        "work": "简短文案：Luna、低思考强度；复杂调研：Astra、高思考强度。材料是同一份需求说明；比较输出准确性、耗时和可复核来源后决定。",
    },
    "L007": {
        "title": "看懂审批卡片",
        "q1": "本片讨论审批前看清命令、影响范围与授权后果，不能只看允许按钮。依据约 00:30 的审批弹窗示例。",
        "q2": "先读命令和受影响对象，再核对工作目录与文件，若范围不明就拒绝并要求补充说明；确认执行后检查实际改动。",
        "work": "模拟卡一：读取项目文件，范围明确，允许。卡二：删除整个目录，影响过大，拒绝。卡三：联网安装依赖，来源不明，先补证据。逐项记录理由。",
    },
}


def make_case(name: str, cards: list[str]) -> Path:
    source = BASE / name / "Day01"
    submit = source / "05_submit"
    submit.mkdir(parents=True, exist_ok=True)
    lines = ["# Day01 正式提交作业", "", "- 课程：V11 第1周 自由安排", "- 提交规则：做几个交几个", f"- 本次提交视频数量：{len(cards)}", "", "## 每条视频作业汇总", ""]
    for card in cards:
        data = CARDS[card]
        homework = source / card / "homework"
        homework.mkdir(parents=True, exist_ok=True)
        answers = {"q1": data["q1"], "q2": data["q2"], "work1": data["work"]}
        (homework / "student_work.json").write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
        (homework / "README.md").write_text(f"# {card} {data['title']}\n\n" + "\n\n".join(answers.values()), encoding="utf-8")
        lines += [f"### {card} {data['title']}", "", f"题1：{data['q1']}", "", f"题2：{data['q2']}", "", f"作业1：{data['work']}", ""]
    (submit / "Day01_正式提交作业.md").write_text("\n".join(lines), encoding="utf-8")
    if "with_L007_unsubmitted" in name:
        with (submit / "Day01_正式提交作业.md").open("a", encoding="utf-8") as handle:
            handle.write("\n## 未提交说明\n\nL007 本次未做、未提交，不计缺交。\n")
    return source


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    cases = {
        "only_L005": ["L005"],
        "only_L007": ["L007"],
        "L005_and_L007": ["L005", "L007"],
        "only_L005_with_L007_unsubmitted": ["L005"],
    }
    for name, cards in cases.items():
        if (BASE / name / "summary.json").exists():
            continue
        source = make_case(name, cards)
        meta = {
            "student_name": f"变量测试_{name}", "student_id": f"variable-{name}",
            "school_name": "隔离测试学校", "assignment_name": "V11 第1周 自由安排",
            "learning_day_key": "day01", "learning_day_label": "第1天",
            "learning_audit_scope": "自由安排：只核对本次正式提交文件列出的卡号和对应作业；未列出的卡不计缺交。",
            "learning_task_requirements": "本次测试限定 L005 和 L007。只完成其中一张时可单张提交，完成两张时可同批提交。",
        }
        result = codex_service.run_student_check(source, meta, reports_dir=BASE / name / "reports")
        ctx = dataclasses.replace(
            runtime_context.report_context(),
            reports_dir=BASE / name / "reports",
            ensure_dirs=lambda: (BASE / name / "reports").mkdir(parents=True, exist_ok=True),
        )
        payload = report_store.build_review_result_upload_payload(
            ctx, f"variable-{name}", meta, result, source,
        )
        evidence = payload["results"][0]["extra"]["evidence"]
        summary = {
            "case": name, "expected_cards": cards,
            "self_check_status": result.get("status"), "passed": result.get("passed"),
            "grade": result.get("grade"), "summary": result.get("summary"),
            "review_evidence": evidence.get("review_evidence"),
            "sample_files": evidence.get("sample_files"),
            "completed_questions": evidence.get("completed_questions"),
            "issues": result.get("issues"),
            "technical_error": result.get("technical_error"),
            "duration_seconds": result.get("duration_seconds"),
        }
        (BASE / name / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        (BASE / name / "upload.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
