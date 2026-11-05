import collections
import json
import statistics
import sys
from pathlib import Path

SELF_ID = "wxid_goxd63pe66mv32"
SELF_NAMES = {"MING·", "我 / Me", "Me"}

SIGNALS = {
    "亲密表达": "爱你 宝宝 宝贝 想你 亲亲 抱抱 晚安 喜欢 陪你 见面 女朋友 男朋友".split(),
    "矛盾冲突": "生气 吵架 难受 委屈 不理 冷战 失望 烦 讨厌 分手 骗我 不相信".split(),
    "道歉修复": "对不起 抱歉 我的错 原谅 和好 不生气 哄你 改掉 沟通".split(),
    "共同计划": "一起 明天 到时候 计划 安排 见面 回去 出去 吃饭 旅游 以后".split(),
    "学习学校": "学校 学习 作业 考试 老师 同学 专业 大学 高考 实验室".split(),
    "项目协作": "项目 代码 软件 方案 文档 任务 会议 开发 测试 产品 比赛".split(),
    "家庭议题": "爸爸 妈妈 我爸 我妈 家里 家人 爷爷 奶奶 弟弟 妹妹".split(),
    "健康照顾": "生病 不舒服 医院 吃药 睡觉 休息 头痛 肚子痛 累 受伤".split(),
    "金钱事务": "钱 付款 收款 转账 收入 赚钱 买 单 价格 工资".split(),
    "情绪支持": "加油 没事 别怕 陪你 支持你 相信你 辛苦 安慰 开心".split(),
}


def mine(m):
    return m.get("sender_id") == SELF_ID or m.get("sender") in SELF_NAMES


def score(text, words):
    low = text.lower()
    return sum(1 for w in words if w in low)


def main(export_dir: Path, knowledge_dir: Path):
    manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    evo = json.loads((knowledge_dir / "relationship-evolution.json").read_text(encoding="utf-8"))
    chosen = {r["name"] for r in evo["relationships"]}
    meta = {x["session"]["id"]: x["session"] for x in manifest["sessions"]}
    ids = {sid for sid, s in meta.items() if s.get("display_name") in chosen}
    data = collections.defaultdict(lambda: collections.defaultdict(lambda: {
        "all": 0, "self": 0, "other": 0, "types": collections.Counter(),
        "self_signals": collections.Counter(), "other_signals": collections.Counter(),
        "active_days": set(), "timestamps": []
    }))
    for fp in export_dir.rglob("*.jsonl"):
        with fp.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip(): continue
                m = json.loads(line); sid = m.get("session_id", "")
                if sid not in ids: continue
                name = meta[sid].get("display_name", "")
                month = (m.get("time") or "")[:7]
                d = data[name][month]; d["all"] += 1
                own = mine(m); d["self" if own else "other"] += 1
                d["types"][m.get("type", "unknown")] += 1
                if m.get("time"): d["active_days"].add(m["time"][:10])
                if m.get("timestamp"): d["timestamps"].append(int(m["timestamp"]))
                if m.get("type") == "text":
                    text = m.get("text", "")
                    target = d["self_signals"] if own else d["other_signals"]
                    for k, words in SIGNALS.items():
                        n = score(text, words)
                        if n: target[k] += n

    output = []
    for name in sorted(chosen):
        months=[]
        counts=[d["all"] for d in data[name].values()]
        baseline=statistics.median(counts) if counts else 0
        for month in sorted(data[name]):
            d=data[name][month]
            combined=d["self_signals"]+d["other_signals"]
            dominant=combined.most_common(3)
            intensity="常态"
            if d["all"] >= baseline*2 and d["all"] >= 100: intensity="高峰"
            elif d["all"] <= baseline*0.35: intensity="低谷"
            if combined["矛盾冲突"] >= 10 and combined["道歉修复"] >= 5:
                phase="冲突与修复并存"
            elif combined["亲密表达"] >= max(15, combined["项目协作"]*2):
                phase="亲密关系强化"
            elif combined["项目协作"] >= max(8, combined["亲密表达"]):
                phase="共同任务/项目协作"
            elif combined["家庭议题"] >= 8:
                phase="家庭与现实事务"
            elif combined["学习学校"] >= 8:
                phase="学习与学校事务"
            elif d["all"] < 20:
                phase="低频维持"
            else:
                phase="日常稳定互动"
            months.append({
                "month": month, "messages": d["all"], "self_share": round(d["self"]/d["all"],3),
                "active_days": len(d["active_days"]), "voice": d["types"]["voice"], "image": d["types"]["image"],
                "intensity": intensity, "phase": phase, "top_signals": dominant,
                "self_signals": dict(d["self_signals"]), "other_signals": dict(d["other_signals"])
            })
        output.append({"name": name, "baseline_monthly_messages": baseline, "months": months})
    (knowledge_dir / "relationship-phase-atlas.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")

    lines=["# 核心关系阶段图谱", "", "> 阶段名称来自消息量与关键词信号，只描述可观察互动，不构成对关系质量或心理状态的诊断。", ""]
    for rel in output:
        lines += [f"## {rel['name']}", "", "| 月份 | 消息 | 活跃天 | 本人占比 | 阶段 | 强度 | 主要信号 |", "|---|---:|---:|---:|---|---|---|"]
        for m in rel["months"]:
            sig="、".join(f"{k}({v})" for k,v in m["top_signals"]) or "无明显文本信号"
            lines.append(f"| {m['month']} | {m['messages']:,} | {m['active_days']} | {m['self_share']:.0%} | {m['phase']} | {m['intensity']} | {sig} |")
        peaks=sorted(rel["months"], key=lambda x:x["messages"], reverse=True)[:3]
        lines += ["", "高峰月份："+"、".join(f"{x['month']}（{x['messages']:,}）" for x in peaks), ""]
    (knowledge_dir / "核心关系阶段图谱.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"relationships": len(output), "months": sum(len(x["months"]) for x in output), "report": str(knowledge_dir/'核心关系阶段图谱.md')}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
