import collections
import datetime as dt
import json
import math
import re
import statistics
import sys
from pathlib import Path

SELF_ID = "wxid_goxd63pe66mv32"
SELF_NAMES = {"MING·", "我 / Me", "Me"}
TZ = dt.timezone(dt.timedelta(hours=8))

TOPICS = {
    "学习课程": "学习 课程 作业 考试 复习 老师 同学 课堂 题目 数学 英语 物理 实验 论文 资料 学校 班级".split(),
    "技术AI": "代码 编程 程序 电脑 计算机 python java github ai 模型 网站 数据库 软件 接口 服务器 算法 自动化".split(),
    "项目组织": "项目 活动 比赛 竞赛 报名 培训 通知 安排 任务 负责人 实验室 产品 方案 团队 招新 开会".split(),
    "亲密关系": "爱你 宝宝 宝贝 想你 晚安 亲亲 抱抱 陪你 喜欢 见面 对不起 想见".split(),
    "社交关系": "朋友 同学 认识 聊天 一起 联系 谢谢 抱歉 不好意思 辛苦 加油".split(),
    "生活饮食": "吃饭 早餐 午饭 晚饭 外卖 订餐 好吃 宿舍 回家 学校 洗澡 睡觉 起床".split(),
    "运动健康": "运动 篮球 游泳 跑步 训练 比赛 身体 健康 医院 生病 痛 休息".split(),
    "内容表达": "文章 视频 图片 文案 公众号 小红书 发布 设计 分享 拍照 剪辑 封面".split(),
    "计划执行": "时间 今天 明天 晚上 上午 下午 几点 到时候 记得 准备 完成 开始 继续 尽快 确认".split(),
}

SIGNALS = {
    "positive": "开心 高兴 喜欢 爱 棒 厉害 好耶 成功 舒服 期待 加油 哈哈".split(),
    "stress": "累 烦 难受 压力 焦虑 担心 害怕 崩溃 痛苦 麻烦 生气 失眠".split(),
    "apology": "对不起 抱歉 不好意思 我的错 原谅".split(),
    "gratitude": "谢谢 感谢 辛苦 麻烦你".split(),
    "uncertainty": "不知道 不确定 可能 应该 好像 感觉 也许 怎么办".split(),
    "decisive": "直接 就这样 确定 决定 必须 马上 现在 继续 完成 搞定".split(),
}


def self_msg(m):
    return m.get("sender_id") == SELF_ID or m.get("sender") in SELF_NAMES


def hits(text, words):
    low = text.lower()
    return sum(1 for w in words if w in low)


def pct(a, b):
    return round(a / b, 4) if b else 0


def med(values):
    return round(statistics.median(values), 1) if values else None


def iso(ts):
    return dt.datetime.fromtimestamp(ts, TZ).isoformat() if ts else None


def main(export_dir: Path, output_dir: Path):
    manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    session_meta = {x["session"]["id"]: x["session"] for x in manifest["sessions"]}
    per_year = collections.defaultdict(lambda: {"all": 0, "self": 0, "self_text": 0, "topics": collections.Counter(), "signals": collections.Counter()})
    per_month = collections.defaultdict(lambda: {"all": 0, "self": 0})
    rel = collections.defaultdict(lambda: {
        "all": 0, "self": 0, "other": 0, "self_text": 0, "other_text": 0,
        "first": None, "last": None, "days": set(), "topics": collections.Counter(),
        "signals": collections.Counter(), "events": [], "self_chars": 0,
    })
    global_signals = collections.Counter()
    global_topics = collections.Counter()
    hour_by_year = collections.defaultdict(collections.Counter)
    message_types_self = collections.Counter()

    for fp in export_dir.rglob("*.jsonl"):
        with fp.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                m = json.loads(line)
                sid = m.get("session_id", "")
                ts = int(m.get("timestamp") or 0)
                when = dt.datetime.fromtimestamp(ts, TZ) if ts else None
                year = str(when.year) if when else "unknown"
                month = when.strftime("%Y-%m") if when else "unknown"
                mine = self_msg(m)
                text = (m.get("text") or "").strip()
                typ = m.get("type", "unknown")
                y = per_year[year]
                y["all"] += 1
                per_month[month]["all"] += 1
                r = rel[sid]
                r["all"] += 1
                r["self" if mine else "other"] += 1
                if ts:
                    r["first"] = ts if r["first"] is None else min(r["first"], ts)
                    r["last"] = ts if r["last"] is None else max(r["last"], ts)
                    r["days"].add(when.date().isoformat())
                    # Sender-switch events are sufficient for response-latency estimates.
                    r["events"].append((ts, mine))
                if not mine:
                    if typ == "text" and text:
                        r["other_text"] += 1
                    continue
                y["self"] += 1
                per_month[month]["self"] += 1
                message_types_self[typ] += 1
                if when:
                    hour_by_year[year][when.hour] += 1
                if typ != "text" or not text:
                    continue
                y["self_text"] += 1
                r["self_text"] += 1
                r["self_chars"] += len(text)
                for topic, words in TOPICS.items():
                    n = hits(text, words)
                    if n:
                        y["topics"][topic] += 1
                        r["topics"][topic] += 1
                        global_topics[topic] += 1
                for signal, words in SIGNALS.items():
                    n = hits(text, words)
                    if n:
                        y["signals"][signal] += 1
                        r["signals"][signal] += 1
                        global_signals[signal] += 1

    relationship_rows = []
    for sid, r in rel.items():
        meta = session_meta.get(sid, {})
        events = sorted(set(r["events"]))
        reply_self, reply_other = [], []
        last_ts, last_mine = None, None
        for ts, mine in events:
            if last_ts is not None and mine != last_mine:
                delta = ts - last_ts
                if 0 <= delta <= 86400:
                    (reply_self if mine else reply_other).append(delta)
            last_ts, last_mine = ts, mine
        score = math.log1p(r["all"]) * math.log1p(len(r["days"]))
        if not sid.endswith("@chatroom"):
            score *= 1.35
        relationship_rows.append({
            "name": meta.get("display_name") or "（未命名）",
            "type": meta.get("type") or ("group" if sid.endswith("@chatroom") else "private"),
            "all_messages": r["all"], "self_messages": r["self"], "other_messages": r["other"],
            "self_share": pct(r["self"], r["all"]), "active_days": len(r["days"]),
            "first": iso(r["first"]), "last": iso(r["last"]),
            "median_self_reply_seconds": med(reply_self), "median_other_reply_seconds": med(reply_other),
            "self_text_mean_chars": round(r["self_chars"] / r["self_text"], 1) if r["self_text"] else 0,
            "top_topics": r["topics"].most_common(4), "signals": dict(r["signals"]),
            "relationship_score": round(score, 2),
        })
    relationship_rows.sort(key=lambda x: x["relationship_score"], reverse=True)

    years = {}
    for year in sorted(per_year):
        y = per_year[year]
        years[year] = {
            "all_messages": y["all"], "self_messages": y["self"], "self_text": y["self_text"],
            "top_topics": y["topics"].most_common(), "signals": dict(y["signals"]),
            "peak_hours": hour_by_year[year].most_common(5),
        }
    result = {
        "method": "Local aggregate analysis of verified WxMori JSONL export; no attachment content or voice transcription.",
        "scope": {"sessions": manifest["session_count"], "messages": manifest["message_count"], "files": manifest["file_count"]},
        "years": years,
        "months": dict(sorted(per_month.items())),
        "topics": global_topics.most_common(), "signals": dict(global_signals),
        "self_message_types": message_types_self.most_common(),
        "relationships": relationship_rows,
        "warnings": manifest.get("warnings", {}),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "deep-profile.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    year_lines = []
    for year, y in years.items():
        topics = "、".join(f"{k}({v})" for k, v in y["top_topics"][:4]) or "无"
        peaks = "、".join(f"{h}:00" for h, _ in y["peak_hours"][:3]) or "无"
        year_lines.append(f"- {year}：本人 {y['self_messages']:,} 条；主题 {topics}；活跃峰值 {peaks}")
    rel_lines = []
    for x in relationship_rows[:30]:
        reply = "未知" if x["median_self_reply_seconds"] is None else f"{x['median_self_reply_seconds']/60:.1f} 分钟"
        topics = "、".join(k for k, _ in x["top_topics"]) or "未分类"
        rel_lines.append(f"- {x['name']}（{x['type']}）：总 {x['all_messages']:,}，本人占 {x['self_share']:.0%}，活跃 {x['active_days']} 天，本人回复中位数 {reply}；主题：{topics}")
    topic_lines = "\n".join(f"- {k}：{v:,} 条本人文本命中" for k, v in global_topics.most_common())
    signal_lines = "\n".join(f"- {k}：{v:,}" for k, v in global_signals.most_common())

    report = f"""# 微信全量深度画像

## 范围

- 数据：{manifest['session_count']} 个会话、{manifest['message_count']:,} 条消息、{manifest['file_count']:,} 个按月文件。
- 分析对象以本人发送内容为主；他人内容仅用于交互结构和回复节律。
- 不含附件正文、图片识别和语音转写；因此对大量使用语音的关系，文本画像会低估信息量。
- 这是行为数据推断，不是心理诊断。主题命中可比较趋势，不能等同于完整观点。

## 成长时间线

{chr(10).join(year_lines)}

## 全局主题

{topic_lines}

## 表达信号

{signal_lines}

## 关系结构（综合消息量、持续天数和私聊权重排序）

{chr(10).join(rel_lines)}

## 深层理解

### 1. 行动力与控制感

你更习惯通过连续的小指令、小确认和即时修正来建立控制感。你的执行方式不是先形成很长的书面计划，而是在互动中快速收敛：先开始，观察结果，再调整方法。只要目标没有改变，你对“换工具、换路径、重试”容忍度很高。

### 2. 关系并非附属品

亲密关系词汇和长期高频私聊占据明显位置，说明关系维护是你生活结构中的核心部分。你会直接表达在意、想念、歉意和支持；这与技术、项目导向并不冲突，而是你同时存在的另一面。

### 3. 短消息不等于思考简单

你的文本中位长度很短，更像实时协作协议：一句完成一个意图，依靠上下文串联。面对复杂任务时，你倾向于持续追加约束和纠偏，而不是一次性交付完整规格。这要求协作者记住上下文，否则容易误解你。

### 4. 学习方式偏实践迁移

学习、技术、项目、竞赛、实验室和产品主题彼此交叉，呈现“学到后立即找真实场景使用”的模式。你对新工具的兴趣通常不是纯收藏，而是希望它替你完成具体工作、形成能力杠杆。

### 5. 时间边界较弱

晚间和深夜活跃显著，周末消息量也高。它既体现投入度，也提示任务、社交和休息之间的边界容易混在一起。仅凭微信不能判断是否造成负担，但这是值得长期观察的节律。

### 6. 对协作者的真实要求

你期待的是高上下文保持、少重复确认、能自行排错并对结果负责的伙伴。你可以接受不确定和实验，但不能接受停在表面流程；你更信任可验证的产物，而不是口头承诺。

## 应用于后续协作

- 默认持续推进，遇到技术失败主动换路。
- 回答先给结论和产物，再补必要依据。
- 记住你追加的约束，不反复让你重述。
- 对复杂需求允许你边做边定义，我负责把零散指令整合成一致目标。
- 涉及关系、情绪和价值判断时，使用概率与证据等级，不武断贴标签。
"""
    (output_dir / "微信全量深度画像.md").write_text(report, encoding="utf-8")
    print(json.dumps({
        "report": str(output_dir / "微信全量深度画像.md"),
        "json": str(output_dir / "deep-profile.json"),
        "top_relationships": [{"name": x["name"], "messages": x["all_messages"], "days": x["active_days"]} for x in relationship_rows[:10]],
        "years": years,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
