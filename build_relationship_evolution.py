import collections
import datetime as dt
import html
import json
import math
import sys
from pathlib import Path

SELF_ID = "wxid_goxd63pe66mv32"
SELF_NAMES = {"MING·", "我 / Me", "Me"}
COLORS = ["#e63946", "#457b9d", "#2a9d8f", "#f4a261", "#8d5cf6", "#e76f51", "#118ab2", "#6a994e", "#ff70a6", "#7f5539"]


def is_self(m):
    return m.get("sender_id") == SELF_ID or m.get("sender") in SELF_NAMES


def month_range(start, end):
    y, m = map(int, start.split("-")); ey, em = map(int, end.split("-"))
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13: y, m = y + 1, 1
    return out


def main(export_dir: Path, knowledge_dir: Path):
    manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    rel_index = json.loads((knowledge_dir / "relationship-index.json").read_text(encoding="utf-8"))
    sessions = {x["session"]["id"]: x["session"] for x in manifest["sessions"]}
    by_name = collections.defaultdict(list)
    for sid, meta in sessions.items():
        by_name[meta.get("display_name", "")].append(sid)

    excluded = {"微信ClawBot", "闪购外卖助手TH210", "瑞幸首席幸运官lucky"}
    selected_names = []
    for r in rel_index:
        if r["type"] != "private" or r["name"] in excluded or r["self_messages"] < 250:
            continue
        selected_names.append(r["name"])
        if len(selected_names) == 10:
            break
    selected_ids = {sid for name in selected_names for sid in by_name[name]}
    monthly = collections.defaultdict(collections.Counter)
    monthly_self = collections.defaultdict(collections.Counter)
    monthly_text = collections.defaultdict(lambda: collections.defaultdict(list))
    for fp in export_dir.rglob("*.jsonl"):
        with fp.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip(): continue
                msg = json.loads(line)
                sid = msg.get("session_id", "")
                if sid not in selected_ids: continue
                name = sessions[sid].get("display_name", "")
                month = (msg.get("time") or "")[:7]
                monthly[name][month] += 1
                if is_self(msg):
                    monthly_self[name][month] += 1
                    if msg.get("type") == "text" and len(monthly_text[name][month]) < 40:
                        monthly_text[name][month].append(msg.get("text", ""))

    nonempty = [m for name in selected_names for m, n in monthly[name].items() if n]
    months = month_range(min(nonempty), max(nonempty))
    matrix = []
    for name in selected_names:
        values = [monthly[name][m] for m in months]
        peak_i = max(range(len(values)), key=values.__getitem__)
        active = [i for i, v in enumerate(values) if v]
        recent3 = sum(values[-3:]); previous3 = sum(values[-6:-3])
        trend = "稳定"
        if previous3 and recent3 >= previous3 * 1.5: trend = "明显升温"
        elif recent3 and previous3 >= recent3 * 1.5: trend = "明显降温"
        elif not recent3 and previous3: trend = "近期沉寂"
        elif recent3 and not previous3: trend = "近期新出现"
        matrix.append({
            "name": name, "values": dict(zip(months, values)),
            "first_active": months[min(active)], "last_active": months[max(active)],
            "peak_month": months[peak_i], "peak_messages": values[peak_i],
            "recent_3m": recent3, "previous_3m": previous3, "trend": trend,
            "total": sum(values), "self": sum(monthly_self[name].values()),
        })
    (knowledge_dir / "relationship-evolution.json").write_text(json.dumps({"months": months, "relationships": matrix}, ensure_ascii=False, indent=2), encoding="utf-8")

    width, height = 1500, 820
    left, right, top, bottom = 110, 320, 70, 110
    pw, ph = width-left-right, height-top-bottom
    maxv = max(v for row in matrix for v in row["values"].values())
    ymax = math.log10(maxv + 1)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="#fbfaf7"/>',
             '<text x="110" y="35" font-size="24" font-family="Segoe UI,Microsoft YaHei" fill="#222">重要私聊关系月度变化（对数刻度）</text>',
             '<text x="110" y="58" font-size="13" font-family="Segoe UI,Microsoft YaHei" fill="#666">消息量反映互动强度，不直接等同于关系质量；数据截至 2026-10-25</text>']
    for tick in [1, 10, 100, 1000, 10000, 100000]:
        if tick > maxv: continue
        y = top + ph * (1 - math.log10(tick+1)/ymax)
        parts += [f'<line x1="{left}" y1="{y:.1f}" x2="{left+pw}" y2="{y:.1f}" stroke="#ddd"/>',
                  f'<text x="{left-12}" y="{y+4:.1f}" text-anchor="end" font-size="12" fill="#666">{tick}</text>']
    for i, month in enumerate(months):
        x = left + (pw * i / max(1, len(months)-1))
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top+ph}" stroke="#eee"/>')
        parts.append(f'<text x="{x:.1f}" y="{top+ph+25}" text-anchor="end" transform="rotate(-45 {x:.1f},{top+ph+25})" font-size="12" fill="#555">{month}</text>')
    for idx, row in enumerate(matrix):
        color = COLORS[idx]
        pts=[]
        for i, month in enumerate(months):
            v=row["values"][month]
            x=left+(pw*i/max(1,len(months)-1)); y=top+ph*(1-math.log10(v+1)/ymax)
            pts.append(f"{x:.1f},{y:.1f}")
        parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{color}" stroke-width="3" opacity="0.88"/>')
        ly=top+idx*42
        parts.append(f'<line x1="{left+pw+30}" y1="{ly}" x2="{left+pw+65}" y2="{ly}" stroke="{color}" stroke-width="4"/>')
        parts.append(f'<text x="{left+pw+75}" y="{ly+5}" font-size="15" font-family="Segoe UI,Microsoft YaHei" fill="#222">{html.escape(row["name"])} · {row["trend"]}</text>')
    parts.append('</svg>')
    (knowledge_dir / "人际关系变化图.svg").write_text("\n".join(parts), encoding="utf-8")

    lines=["# 人际关系变化说明", "", "> 消息量衡量互动强度，不等同于感情质量。‘升温/降温’只描述最近三个月与此前三个月的数量变化。", "", "![人际关系变化图](人际关系变化图.svg)", "", "## 关系变化", ""]
    for row in matrix:
        lines.append(f"- **{row['name']}**：{row['first_active']} 至 {row['last_active']}；高峰 {row['peak_month']}（{row['peak_messages']:,} 条）；最近三个月 {row['recent_3m']:,} 条，趋势：{row['trend']}；本人发送占 {row['self']/row['total']:.0%}。")
    lines += ["", "## 解读原则", "", "- 长期高频私聊通常代表生活核心关系，但不能仅凭数量判断亲密程度。", "- 突然升高可能来自共同项目、冲突、旅行或重大事件，需要结合当月内容。", "- 群聊、商家和自动账号已从主图剔除。", "- 当前未转写语音，因此大量使用语音的关系会被低估。", ""]
    (knowledge_dir / "人际关系变化说明.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"selected": selected_names, "months": months, "chart": str(knowledge_dir/'人际关系变化图.svg'), "report": str(knowledge_dir/'人际关系变化说明.md')}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
