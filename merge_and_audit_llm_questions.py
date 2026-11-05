from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发")
SOURCE = ROOT / "个人链接清单_20261104" / "视频对应题目_大模型快速版_20261104.md"
BATCH_DIR = ROOT / "llm_question_batches"
REVIEW_DIR = ROOT / "llm_question_review"
OUTPUT = ROOT / "个人链接清单_20261104" / "视频对应题目_Codex精校版_20261104.md"

source_rows: dict[int, list[str]] = {}
for line in SOURCE.read_text(encoding="utf-8").splitlines():
    if re.match(r"^\| \d+ \|", line):
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        source_rows[int(cells[0])] = cells

generated: dict[int, dict] = {}
for path in sorted(BATCH_DIR.glob("batch_*_result.json")):
    data = json.loads(path.read_text(encoding="utf-8"))
    for item in data["questions"]:
        if item["id"] in generated:
            raise ValueError(f"Duplicate id {item['id']}")
        generated[item["id"]] = item

review_actions = Counter()
reviewed_ids = set()
for path in sorted(REVIEW_DIR.glob("review_*_result.json")):
    data = json.loads(path.read_text(encoding="utf-8"))
    for review in data["reviews"]:
        item_id = review["id"]
        if item_id in reviewed_ids:
            raise ValueError(f"Duplicate review id {item_id}")
        reviewed_ids.add(item_id)
        review_actions[review["action"]] += 1
        generated[item_id]["question"] = review["final_question"]
        generated[item_id]["needs_transcript"] = review["needs_transcript"]
        generated[item_id]["reason"] = review["reason"]

missing = sorted(set(source_rows) - set(generated))
extra = sorted(set(generated) - set(source_rows))
if missing or extra:
    raise ValueError(f"coverage error missing={missing} extra={extra}")

questions = [generated[i]["question"].strip() for i in sorted(generated)]
counts = Counter(questions)
duplicate_ids = [i for i, item in generated.items() if counts[item["question"].strip()] > 1]
choice_ids = [i for i, item in generated.items() if re.search(r"(?:^|\s)[A-D][\.、．]", item["question"])]
answer_ids = [i for i, item in generated.items() if re.search(r"参考答案|正确答案|答案[:：]", item["question"])]
length_ids = [i for i, item in generated.items() if not 55 <= len(item["question"].strip()) <= 220]
transcript_ids = [i for i, item in generated.items() if item["needs_transcript"]]

lines = [
    "# 视频一一对应题目（Codex 精校版）",
    "",
    "- 命题方式：Codex 大模型结合当前分集、课程来源及前后分集逐题生成。",
    "- 题型：开放式概念题、程序推演题、设计/调试题或条件完整的计算题。",
    "- 不含参考答案，不含选择题；标题不足的条目已标记为“建议音轨复核”。",
    f"- 视频总数：{len(source_rows)}；建议音轨复核：{len(transcript_ids)}。",
    "",
    "| 序号 | 视频标题 | 题目 | 视频链接 | 质量标记 |",
    "|---:|---|---|---|---|",
]
for item_id in sorted(source_rows):
    source = source_rows[item_id]
    item = generated[item_id]
    flag = "建议音轨复核" if item["needs_transcript"] else "标题与上下文可可靠命题"
    lines.append(f"| {item_id} | {source[1]} | {item['question'].strip()} | {source[3]} | {flag} |")

OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
audit = {
    "total": len(source_rows),
    "needs_transcript": len(transcript_ids),
    "exact_duplicate_questions": len(duplicate_ids),
    "choice_pattern_questions": len(choice_ids),
    "answer_pattern_questions": len(answer_ids),
    "length_outliers": len(length_ids),
    "review_actions": dict(review_actions),
    "duplicate_ids": duplicate_ids,
    "choice_ids": choice_ids,
    "answer_ids": answer_ids,
    "length_ids": length_ids,
}
(BATCH_DIR / "audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(audit, ensure_ascii=False))
print(OUTPUT)
