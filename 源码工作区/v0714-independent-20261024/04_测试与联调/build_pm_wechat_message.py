import json
import sqlite3
from collections import defaultdict
from pathlib import Path

base = Path(__file__).parent
db = sqlite3.connect(base / "studycheck-review-complete-20261101.sqlite3")
db.row_factory = sqlite3.Row
members = [
    ("张智文", "广州工商学院"), ("李洁梅", "广州工商学院"), ("梁文铨", "广州工商学院"),
    ("吕雨书", "广州新华学院"), ("吴奕枫", "广州新华学院"), ("李宇航", "广州新华学院"),
    ("梁培杰", "广州新华学院"), ("许炜昊", "广州新华学院"), ("郭良玺", "广州新华学院"),
    ("龙静怡", "广州新华学院"), ("廖晓熙", "广州理工学院"), ("樊浩轩", "广州理工学院"),
]
rows = defaultdict(list)
for row in db.execute("SELECT student_name, assignment_name, score, status, created_at FROM review_results WHERE assignment_name LIKE '%V11%' OR assignment_name LIKE '%第1周_自由安排%'"):
    rows[str(row["student_name"]).strip()].append(row)

lines = []
matched = 0
for name, school in members:
    records = rows.get(name, [])
    if records:
        matched += 1
        latest = max(records, key=lambda r: str(r["created_at"] or ""))
        raw_status = str(latest["status"] or "已提交")
        status = {"needs_manual_review": "待教师确认", "reviewed": "教师已阅", "approved": "已确认"}.get(raw_status, raw_status)
        when = str(latest["created_at"] or "").replace("T", " ")[:16]
        lines.append(f"{name}｜已提交1/1｜差0｜{when or '时间未记录'}｜{status}｜请关注教师最终确认")
    else:
        lines.append(f"{name}｜未匹配到V11提交｜差1｜暂无｜待核实｜请同步云端并确认提交回执")

header = f"【产品经理学习小组｜V11进度】\n截止：2026-11-01 17:00｜截止日期：2026-11-07\n应统计12人，已匹配{matched}人，待核实{12-matched}人。\n逐人情况："
message = header + "\n" + "\n".join(lines) + "\n\n说明：已提交不等于教师已确认；云端无记录不等于没有学习。"
output = base / "wechat_pm_message_20261101.json"
output.write_text(json.dumps({"message": message, "matched": matched}, ensure_ascii=False, indent=2), encoding="utf-8")
print(output)
