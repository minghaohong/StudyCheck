"""Row-by-row, person-by-person, item-by-item audit of 视频自学进度统计表 vs 课程谱系映射."""

from __future__ import annotations

import json
import re
from pathlib import Path

import openpyxl

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024")
T = ROOT / "04_测试与联调"
SHEET = Path(r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-11"
             r"\cea83a30eeccbe60f71c1f6e0b070128\视频自学进度统计表.xlsx")
MANIFEST = json.loads((T / "续学MD_候选_20261101" / "课程谱系映射.json").read_text(encoding="utf-8"))
STUDENTS = MANIFEST["students"]

BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")
SHORT_RE = re.compile(r"b23\.tv/[A-Za-z0-9]+")
NUM_RE = re.compile(r"\d+")
CHANGE_KEYS = ("更换", "换课", "换了", "改学", "换成", "换视频", "换了个")


def norm_bv(code: str) -> str:
    return code[:2].upper() + code[2:]


def manifest_bvs(student: dict) -> set[str]:
    out = set()
    for ep in student["episodes"]:
        key = ep.get("key", "")
        if ":" in key:
            out.add(norm_bv(key.split(":")[0]))
        m = BV_RE.search(ep.get("url", "") or "")
        if m:
            out.add(norm_bv(m.group(0)))
    return out


def sheet_bvs(text: str) -> set[str]:
    return {norm_bv(m.group(0)) for m in BV_RE.finditer(text or "")}


def sheet_shorts(text: str) -> list[str]:
    return SHORT_RE.findall(text or "")


def implied_count(progress: str, count_cell: str) -> str:
    """Best-effort reading of the reported completed count, for side-by-side review."""
    parts = []
    if count_cell:
        nums = NUM_RE.findall(str(count_cell))
        if nums:
            parts.append("+".join(nums) + f"={sum(int(n) for n in nums)}")
    if progress:
        cn = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
        m = re.search(r"([一二两三四五六七八九十\d]+)\s*个", str(progress))
        if m:
            raw = m.group(1)
            parts.append(f"“{raw}个”={cn.get(raw, raw)}")
    return "；".join(parts) if parts else "—"


def main() -> None:
    wb = openpyxl.load_workbook(SHEET, data_only=True)
    ws = wb[wb.sheetnames[0]]

    by_name_school = {}
    by_name = {}
    for s in STUDENTS:
        by_name_school.setdefault((s["name"], s.get("school", "")), []).append(s)
        by_name.setdefault(s["name"], []).append(s)

    rows = []
    matched_ids = set()
    for r in range(2, ws.max_row + 1):
        school = str(ws.cell(r, 1).value or "").strip()
        name = str(ws.cell(r, 2).value or "").strip()
        progress = str(ws.cell(r, 3).value or "").strip()
        link = str(ws.cell(r, 4).value or "").strip()
        count_cell = str(ws.cell(r, 5).value or "").strip()
        remark = str(ws.cell(r, 6).value or "").strip()
        if not name:
            continue

        cand = by_name_school.get((name, school)) or by_name.get(name) or []
        if len(cand) == 1:
            st = cand[0]
            matched_ids.add(st["student_id"])
            sid = st["student_id"]
            target, base, rem = st["target_count"], st["baseline_count"], st["remaining_count"]
            status = st["candidate_status"]
            mbv = manifest_bvs(st)
            sbv = sheet_bvs(link)
            short = sheet_shorts(link)
            issues = list(st.get("issues") or [])
            override = bool(st.get("course_override"))
            basis = st.get("basis", "")
        else:
            sid = "未匹配" if not cand else "重名多命中"
            target = base = rem = None
            status = ""
            mbv, sbv, short, issues, override, basis = set(), sheet_bvs(link), sheet_shorts(link), [], False, ""

        # judgments
        flags = []
        if sid in ("未匹配", "重名多命中"):
            flags.append(f"⚠ {sid}")
        else:
            if sbv and mbv and not (sbv & mbv):
                flags.append("⚠ 表内BV与映射课程不一致")
            if not sbv and not short:
                flags.append("· 表内无可识别BV（仅文字/短链）")
            if short:
                flags.append("· 短链需302解析")
            if any(k in remark for k in CHANGE_KEYS):
                flags.append("✅已按换课重建" if override else "⚠ 疑似换课未处理")
            if any(k in progress for k in CHANGE_KEYS):
                flags.append("✅已按换课重建" if override else "⚠ 疑似换课未处理")
            if issues:
                flags.append("· 备注歧义（已按云端认定）" if "cloud" in basis else "⚠ 备注歧义")

        rows.append({
            "row": r, "school": school, "name": name, "sid": sid,
            "progress": progress, "count": count_cell, "remark": remark,
            "sheet_bv": ",".join(sorted(sbv)) or ("短链:" + short[0] if short else "—"),
            "manifest_bv": ",".join(sorted(mbv)) or "—",
            "target": target, "base": base, "rem": rem,
            "status": {"ready": "可发放", "review_required": "待核对",
                       "unchanged": "原版不改"}.get(status, status),
            "basis": basis,
            "implied": implied_count(progress, count_cell),
            "flags": "；".join(flags) or "✅ 一致",
            "link_head": link[:60],
        })

    missing = [s for s in STUDENTS if s["student_id"] not in matched_ids]

    out = [ "# 视频自学进度统计表 × 课程谱系映射 · 逐行逐人逐项校对",
            "",
            f"- 表文件：`{SHEET.name}`（SHA `0929de1e…`，与 `源数据备份_20261101` 同一份）",
            f"- 表数据行：**{len(rows)}**（第 2–{ws.max_row} 行）｜名册学员：79",
            f"- 映射：`04_测试与联调/续学MD_候选_20261101/课程谱系映射.json`（SHA `6356f589…`）",
            "",
            "## 一、逐行逐项核对表",
            "",
            "| 行 | 学校 | 姓名 | 学员编号 | 表·视频自学进度 | 表·集数 | 解析参考 | 表内BV/短链 | 映射课程BV | 目标 | 基线 | 续学 | 状态 | 认定依据 | 备注(表F列) | 判定 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|" ]
    for x in rows:
        def c(v):
            return "—" if v in (None, "") else str(v)
        out.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            x["row"], x["school"], x["name"], x["sid"],
            (x["progress"] or "—").replace("|", "/"), (x["count"] or "—").replace("|", "/"),
            x["implied"], x["sheet_bv"], x["manifest_bv"],
            c(x["target"]), c(x["base"]), c(x["rem"]), c(x["status"]), c(x["basis"]),
            (x["remark"] or "—").replace("|", "/"), x["flags"]))

    out += ["", "## 二、表内未出现自报行的学员", ""]
    if missing:
        out += ["| 学员编号 | 姓名 | 学校 | 目标 | 基线 | 续学 | 状态 | 认定依据 |", "|---|---|---|---|---|---|---|---|"]
        for s in missing:
            out.append("| {} | {} | {} | {} | {} | {} | {} | {} |".format(
                s["student_id"], s["name"], s.get("school", ""), s["target_count"],
                s["baseline_count"], s["remaining_count"],
                {"ready": "可发放", "review_required": "待核对", "unchanged": "原版不改"}[s["candidate_status"]],
                s.get("basis", "")))
    else:
        out.append("（无）")

    warn = [x for x in rows if x["flags"].startswith("⚠")]
    out += ["", "## 三、需人工判读的差异（⚠）", ""]
    if warn:
        out += ["| 行 | 姓名 | 判定 | 表·进度 | 表·集数 | 备注 | 表内BV | 映射BV |", "|---|---|---|---|---|---|---|---|"]
        for x in warn:
            out.append("| {} | {} | {} | {} | {} | {} | {} | {} |".format(
                x["row"], x["name"], x["flags"],
                (x["progress"] or "—").replace("|", "/"), (x["count"] or "—").replace("|", "/"),
                (x["remark"] or "—").replace("|", "/"), x["sheet_bv"], x["manifest_bv"]))
    else:
        out.append("（无）")

    out += ["", "## 四、合计", "",
            "| 项 | 值 |", "|---|---|",
            f"| 表数据行 | {len(rows)} |",
            f"| 匹配到名册 | {len(matched_ids)} |",
            f"| 名册中无自报行 | {len(missing)} |",
            f"| ⚠ 差异行 | {len(warn)} |",
            f"| 原目标 | {sum(s['target_count'] for s in STUDENTS)} |",
            f"| 已认定基线 | {sum(s['baseline_count'] for s in STUDENTS)} |",
            f"| 本版续学 | {sum(s['remaining_count'] for s in STUDENTS)} |",
            ""]

    path = T / "视频自学进度统计表_逐行逐人逐项校对_20261102.md"
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"rows={len(rows)} matched={len(matched_ids)} missing={len(missing)} warn={len(warn)}")
    print(path)


if __name__ == "__main__":
    main()
