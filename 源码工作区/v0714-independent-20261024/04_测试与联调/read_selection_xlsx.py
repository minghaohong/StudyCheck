"""Read 课程选择.xlsx by parsing the OOXML directly.

openpyxl cannot open this workbook: its style table is malformed (read_only
drops every column past C, and the normal reader raises IndexError on styles).
The cell values are intact, so they are read straight from sheet XML.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
SHEET_RE = re.compile(r"xl/worksheets/sheet(\d+)\.xml")
BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")

COLUMNS = ["学员编号", "学校", "姓名", "备注方向", "已有基础", "唯一课程编号", "课程名与作者",
           "完整课程链接", "明确分集范围", "视频总小时", "AI怎样辅助学习", "设备与软件环境",
           "两周可用学习时段", "选课类型", "需要补的知识或帮助", "确认状态"]


def _col_index(ref: str) -> int:
    letters = re.match(r"([A-Z]+)", ref).group(1)
    value = 0
    for ch in letters:
        value = value * 26 + ord(ch) - 64
    return value - 1


def read_selection(path: str | Path, sheet_index: int = 0) -> list[dict[str, str]]:
    """Return one dict per data row, keyed by the Chinese column names."""
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall(f"{NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{NS}t")))
        sheets = sorted((int(SHEET_RE.match(n).group(1)), n)
                        for n in z.namelist() if SHEET_RE.match(n))
        target = sheets[sheet_index][1]
        ws = ET.fromstring(z.read(target))

        rows: dict[int, dict[int, str]] = {}
        for row in ws.iter(f"{NS}row"):
            idx = int(row.get("r")) - 1
            for cell in row.findall(f"{NS}c"):
                v = cell.find(f"{NS}v")
                inline = cell.find(f"{NS}is")
                if cell.get("t") == "s" and v is not None:
                    text = shared[int(v.text)]
                elif v is not None:
                    text = v.text or ""
                elif inline is not None:
                    text = "".join(t.text or "" for t in inline.iter(f"{NS}t"))
                else:
                    text = ""
                if text:
                    rows.setdefault(idx, {})[_col_index(cell.get("r"))] = text

    header = rows.get(0, {})
    out = []
    for idx in sorted(rows):
        if idx == 0:
            continue
        cells = rows[idx]
        record = {COLUMNS[i]: cells.get(i, "") for i in range(len(COLUMNS))}
        if not record["姓名"]:
            continue
        record["_row"] = str(idx + 1)
        record["_bvs"] = sorted({m.group(0) for m in BV_RE.finditer(record["完整课程链接"])} |
                                {m.group(0) for m in BV_RE.finditer(record["课程名与作者"])})
        out.append(record)
    return out


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else (
        r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-10"
        r"\e141e9589c32cc2e1259fd5e0df75706\课程选择.xlsx")
    data = read_selection(target)
    print(f"rows={len(data)}")
    for r in data[:2]:
        print(r["学员编号"], r["姓名"], r["_bvs"], r["明确分集范围"][:60])
