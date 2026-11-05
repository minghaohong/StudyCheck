"""Full health check: every student's links, MD internals, baselines and requests."""

from __future__ import annotations

import json
import re
import sys
import zipfile
from pathlib import Path

import openpyxl

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024")
T = ROOT / "04_测试与联调"
CAND = T / "续学MD_候选_20261101"
READY = CAND / "已核对候选MD"
OLD_V2 = T / "个人逐集续学MD_最终包_v2_20261102" / "02_继续使用原版MD"
SHEET = Path(r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-11"
             r"\cea83a30eeccbe60f71c1f6e0b070128\视频自学进度统计表.xlsx")
SOURCE_ZIP = T / "源数据备份_20261101" / "个人作业MD汇总_逐集版_20261030.zip"

BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")
SHORT_RE = re.compile(r"b23\.tv/([A-Za-z0-9]+)")
P_RE = re.compile(r"[?&]p=(\d+)")
VROW = re.compile(r"^- P(\d+) (.+?)｜(\d+):(\d{2})｜(https://\S+)\s*$")
DAY_RE = re.compile(r"^### Day(\d+)｜")
ENTRY_RE = re.compile(r"^- (.+?)（(BV[A-Za-z0-9]+)）：选定 P(\d+)[–~-]P(\d+)，实际计入 (\d+) 集；合集目录共 (\d+) 集。")
COUNT_RE = re.compile(r"本版剩余 (\d+) 集")

# Resolved live over HTTP 302 on 2026-11-02; kept with the audit for traceability.
SHORT_TARGETS = {
    "1Q04B9B": "BV1Y84y1L7Nn", "pdJJprx": "BV1th411z7sn", "oZOyDvq": "BV1th411z7sn",
    "sDL6VoV": "BV1th411z7sn", "cb8S1iQ": "BV1th411z7sn",
    "pKMWtDr": "BV11X4y1j7si", "8Avdzc8": "BV1uTnP62Eu1",
}
# Original-cased BV ids: the upper-cased form is only a match key, never a link.
CANONICAL_BV = {
    "26-GL-015": {"BV11X4Y1J7SI": "BV11X4y1j7si"},
    "26-GH-006": {"BV1Y84Y1L7NN": "BV1Y84y1L7Nn"},
    "26-GH-009": {"BV1Y84Y1L7NN": "BV1Y84y1L7Nn"},
}
CHANGE_KEYS = ("更换", "换课", "换了", "改学", "换成", "换视频")
ORDER_KEYS = ("前面", "后面", "调到", "放到", "顺序", "调换", "排在", "提到", "优先")


def norm(code: str) -> str:
    return code[:2].upper() + code[2:]


def main() -> None:
    manifest = json.loads((CAND / "课程谱系映射.json").read_text(encoding="utf-8"))
    students = manifest["students"]
    by_id = {s["student_id"]: s for s in students}

    wb = openpyxl.load_workbook(SHEET, data_only=True)
    ws = wb[wb.sheetnames[0]]
    report = {}
    for r in range(2, ws.max_row + 1):
        name = str(ws.cell(r, 2).value or "").strip()
        if name:
            report[name] = {"row": r, "school": str(ws.cell(r, 1).value or "").strip(),
                            "progress": str(ws.cell(r, 3).value or "").strip(),
                            "link": str(ws.cell(r, 4).value or "").strip(),
                            "count": str(ws.cell(r, 5).value or "").strip(),
                            "remark": str(ws.cell(r, 6).value or "").strip()}

    archive = zipfile.ZipFile(SOURCE_ZIP)
    originals = {Path(n).name.split("_", 1)[0]: n for n in archive.namelist() if n.endswith(".md")}

    findings: list[dict] = []
    link_cross: list[dict] = []

    for s in students:
        sid, name = s["student_id"], s["name"]
        effects = [READY / s["continuation_md"]] if s["continuation_md"] else []
        paths = effects + sorted(OLD_V2.glob(f"{sid}_*.md"))
        if not paths:
            findings.append({"sid": sid, "name": name, "kind": "文件", "detail": "无 MD 文件"})
            continue
        path = paths[0]
        text = path.read_text(encoding="utf-8")
        rows = [VROW.match(l) for l in text.splitlines()]
        rows = [m for m in rows if m]
        urls = re.findall(r"https?://", text)
        keys = []
        for m in rows:
            bv = BV_RE.search(m.group(5))
            keys.append(f"{norm(bv.group(0))}:P{int(P_RE.search(m.group(5)).group(1))}" if bv and P_RE.search(m.group(5)) else "?")
        declared = {}
        for l in text.splitlines():
            e = ENTRY_RE.match(l)
            if e:
                declared[norm(e.group(2))] = (int(e.group(3)), int(e.group(4)), int(e.group(5)), int(e.group(6)))

        # --- MD internal consistency
        if len(urls) != len(rows):
            findings.append({"sid": sid, "name": name, "kind": "链接",
                             "detail": f"URL 数 {len(urls)} != 分集数 {len(rows)}"})
        if len(set(keys)) != len(keys):
            findings.append({"sid": sid, "name": name, "kind": "链接", "detail": "存在重复分集 key"})
        per_bv: dict[str, list[int]] = {}
        for k in keys:
            bv, p = k.split(":P")
            per_bv.setdefault(bv, []).append(int(p))
        if declared:
            is_continuation = bool(s["continuation_md"])
            alive = {bv: len(v) for bv, v in per_bv.items()}
            if not is_continuation and sum(v[2] for v in declared.values()) != len(rows):
                findings.append({"sid": sid, "name": name, "kind": "入口声明",
                                 "detail": f"原版：入口声明合计 {sum(v[2] for v in declared.values())} != 分集 {len(rows)}"})
            for bv, (lo, hi, actual, total) in declared.items():
                got = per_bv.get(bv, [])
                # A continuation MD legitimately drops completed episodes, so the
                # remaining set is a subset of the declared range, never equal.
                if is_continuation:
                    if len(got) > actual:
                        findings.append({"sid": sid, "name": name, "kind": "入口声明",
                                         "detail": f"{bv} 剩余 {len(got)} 超过声明 {actual}"})
                    if got and (min(got) < lo or max(got) > hi):
                        findings.append({"sid": sid, "name": name, "kind": "范围",
                                         "detail": f"{bv} 剩余 P{min(got)}-P{max(got)} 越出声明 P{lo}-P{hi}"})
                    if not got and actual:
                        findings.append({"sid": sid, "name": name, "kind": "进度",
                                         "detail": f"{bv} 全部 {actual} 集已认定完成，续学 MD 不含该课"})
                else:
                    if len(got) != actual:
                        findings.append({"sid": sid, "name": name, "kind": "入口声明",
                                         "detail": f"{bv} 声明 {actual} 集，实际 {len(got)} 集"})
                    if got and (min(got) != lo or max(got) != hi):
                        findings.append({"sid": sid, "name": name, "kind": "范围",
                                         "detail": f"{bv} 声明 P{lo}-P{hi}，实际 P{min(got)}-P{max(got)}"})
                if got and len(set(got)) != len(got):
                    findings.append({"sid": sid, "name": name, "kind": "范围", "detail": f"{bv} 存在重复 P 号"})
            extra = set(per_bv) - set(declared)
            if extra:
                findings.append({"sid": sid, "name": name, "kind": "入口声明",
                                 "detail": f"分集含未声明课程 {sorted(extra)}"})
        else:
            findings.append({"sid": sid, "name": name, "kind": "入口声明", "detail": "未找到课程入口声明行"})
        # Bilibili BV ids are case-sensitive and a wrong-cased id still returns
        # HTTP 200 (soft 404), so compare against the casings actually seen in
        # the source pack / caches rather than any upper-cased form.
        canonical = CANONICAL_BV.get(sid, {})
        for bv in per_bv:
            if bv in canonical and bv != canonical[bv]:
                findings.append({"sid": sid, "name": name, "kind": "链接",
                                 "detail": f"BV 大小写与原始不符：MD 用 {bv}，应为 {canonical[bv]}（链接会失效）"})
                break
        days = [int(DAY_RE.match(l).group(1)) for l in text.splitlines() if DAY_RE.match(l)]
        if days != list(range(1, len(days) + 1)):
            findings.append({"sid": sid, "name": name, "kind": "结构", "detail": f"Day 编号不连续: {days[:16]}"})
        if s["continuation_md"]:
            head = COUNT_RE.search(text)
            if head and int(head.group(1)) != len(rows):
                findings.append({"sid": sid, "name": name, "kind": "结构",
                                 "detail": f"头部「剩余 {head.group(1)} 集」!= 实际 {len(rows)} 集"})
            if len(rows) != s["remaining_count"]:
                findings.append({"sid": sid, "name": name, "kind": "基线",
                                 "detail": f"MD 分集 {len(rows)} != 映射剩余 {s['remaining_count']}"})
        if s["baseline_count"] + s["remaining_count"] != s["target_count"]:
            findings.append({"sid": sid, "name": name, "kind": "基线",
                             "detail": f"{s['baseline_count']}+{s['remaining_count']} != {s['target_count']}"})
        if s["baseline_count"] > s["target_count"]:
            findings.append({"sid": sid, "name": name, "kind": "基线", "detail": "基线超过目标"})

        # --- sheet link cross-check
        rep = report.get(name)
        if rep and rep["link"]:
            sheet_bv = {norm(b) for b in BV_RE.findall(rep["link"])}
            for code in SHORT_RE.findall(rep["link"]):
                if code in SHORT_TARGETS:
                    sheet_bv.add(norm(SHORT_TARGETS[code]))
                else:
                    findings.append({"sid": sid, "name": name, "kind": "链接",
                                     "detail": f"表内短链 b23.tv/{code} 未解析"})
            md_bv = set(per_bv)
            if sheet_bv and md_bv and not (sheet_bv & md_bv):
                findings.append({"sid": sid, "name": name, "kind": "链接",
                                 "detail": f"表内 BV {sorted(sheet_bv)} 与 MD 课程 {sorted(md_bv)} 完全不符"})
            pm = P_RE.search(rep["link"])
            if pm and rep["link"].strip():
                link_cross.append({"sid": sid, "name": name, "row": rep["row"], "p": int(pm.group(1)),
                                   "baseline": s["baseline_count"], "target": s["target_count"],
                                   "progress": rep["progress"], "remark": rep["remark"]})

        # --- request handling
        text_req = " ".join([rep.get("progress", ""), rep.get("remark", "")]) if rep else ""
        if any(k in text_req for k in CHANGE_KEYS) and not s.get("course_override"):
            findings.append({"sid": sid, "name": name, "kind": "诉求", "detail": "表内报备换课但未重建"})
        if any(k in text_req for k in ORDER_KEYS) and not s.get("course_order_override"):
            findings.append({"sid": sid, "name": name, "kind": "诉求",
                             "detail": f"表内含调序诉求未处理：{text_req[:40]}"})

    archive.close()

    out = ["# 全量体检：链接 / MD 结构 / 基线 / 诉求", "",
           f"- 学员 {len(students)}｜问题 {len(findings)}", ""]
    if findings:
        out += ["| 学员编号 | 姓名 | 类别 | 问题 |", "|---|---|---|---|"]
        for f in findings:
            out.append(f"| {f['sid']} | {f['name']} | {f['kind']} | {f['detail']} |")
    else:
        out.append("✅ **0 问题**")
    out += ["", "## 表内链接 p=N 与基线交叉对照", "",
            "> 学生粘贴的链接常带 `p=N`，通常指向「当前正在看的位置」。下表用 `p-1` 与已认定基线对照，供判读。",
            "", "| 学员编号 | 姓名 | 表行 | 链接 p=N | p-1 | 已认定基线 | 提示 |", "|---|---|---|---|---|---|---|"]
    for c in sorted(link_cross, key=lambda x: x["row"]):
        gap = c["p"] - 1 - c["baseline"]
        hint = "一致" if gap == 0 else (f"链接位置比基线多 {gap} 集" if gap > 0 else f"链接位置比基线少 {-gap} 集")
        out.append(f"| {c['sid']} | {c['name']} | {c['row']} | P{c['p']} | {c['p'] - 1} | {c['baseline']} | {hint} |")

    path = T / "全量体检_链接与结构_20261102.md"
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"findings={len(findings)}")
    for f in findings[:40]:
        print(" ", f["sid"], f["name"], f["kind"], f["detail"])


if __name__ == "__main__":
    main()
