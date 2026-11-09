"""Read-only dump of the self-report and course-selection workbooks.

Used to re-verify the 79-person roster against the raw teacher-collected
report. Prints every row so the review can be done person by person.
"""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import openpyxl.reader.excel as excel_reader

BASE = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调\源数据备份_20261101")


def load(path: Path, sheet: int = 0):
    previous = excel_reader.apply_stylesheet
    excel_reader.apply_stylesheet = lambda archive, workbook: None
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[sheet]
        rows = [list(r) for r in ws.values]
        names = wb.sheetnames
        wb.close()
        return rows, names
    finally:
        excel_reader.apply_stylesheet = previous


def show(label, path, sheet=0):
    rows, names = load(path, sheet)
    print(f"\n{'=' * 100}\n### {label}  file={path.name}  sheets={names}  sheet#{sheet}  rows={len(rows)}")
    for i, row in enumerate(rows):
        cells = ["" if c is None else str(c).replace("\n", "\\n") for c in row]
        while cells and cells[-1] == "":
            cells.pop()
        print(f"R{i:03d}| " + " | ".join(cells))
    return rows


report = show("自报表 视频自学进度统计表", BASE / "视频自学进度统计表.xlsx")
sel = show("选课表 课程选择", BASE / "课程选择.xlsx")

Path(__file__).with_name("source_rows_dump.json").write_text(
    json.dumps({"report": report, "selection": sel}, ensure_ascii=False, default=str), encoding="utf-8")
print("\nwrote source_rows_dump.json")
