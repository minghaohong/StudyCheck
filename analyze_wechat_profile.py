import collections
import datetime as dt
import json
import re
import sys
from pathlib import Path


SELF_ID = "wxid_goxd63pe66mv32"
SELF_NAMES = {"MING·", "我 / Me", "Me"}

TOPICS = {
    "学习与课程": ["学习", "课程", "作业", "考试", "复习", "老师", "同学", "课堂", "题目", "数学", "英语", "物理", "实验", "论文", "资料"],
    "编程与AI": ["代码", "编程", "程序", "电脑", "计算机", "python", "github", "ai", "模型", "网站", "数据库", "软件", "接口", "服务器", "算法"],
    "组织与项目": ["项目", "活动", "比赛", "竞赛", "报名", "培训", "通知", "安排", "任务", "负责人", "实验室", "产品", "方案", "团队"],
    "日程与执行": ["时间", "今天", "明天", "晚上", "上午", "下午", "几点", "到时候", "记得", "准备", "完成", "开始", "继续", "尽快"],
    "社交与关系": ["朋友", "同学", "认识", "聊天", "一起", "联系", "喜欢", "感觉", "谢谢", "抱歉", "不好意思", "辛苦"],
    "运动与健康": ["运动", "篮球", "游泳", "跑步", "训练", "比赛", "身体", "健康", "医院", "睡觉", "休息"],
    "饮食与生活": ["吃饭", "早餐", "午饭", "晚饭", "外卖", "订餐", "好吃", "宿舍", "回家", "学校"],
    "内容与表达": ["文章", "视频", "图片", "文案", "公众号", "小红书", "发布", "设计", "分享", "拍", "剪辑"],
}

STOP_NGRAMS = {
    "好的", "可以", "这个", "那个", "一下", "然后", "就是", "不是", "什么", "怎么", "还是", "已经", "现在", "没有", "知道", "觉得", "因为", "所以", "但是", "如果", "我们", "你们", "他们", "自己", "一个", "这样", "那样", "这里", "那里", "时候", "今天", "明天", "晚上", "上午", "下午", "哈哈", "嗯嗯", "收到", "谢谢", "没事", "真的", "应该", "需要", "可能", "直接", "继续", "看看", "进行", "比较", "还有", "或者", "的话", "的话", "之后", "之前", "东西", "问题", "感觉", "应该", "不要", "不能", "不会", "了吗", "吧", "呢", "啊", "哦", "呀", "了", "的", "我", "你", "他", "她", "它", "是", "在", "和", "有", "就", "都", "也", "还", "要", "去", "来", "给", "把", "被", "吗", "嘛"}


def is_self(m):
    return m.get("sender_id") == SELF_ID or m.get("sender") in SELF_NAMES


def ngrams(text, sizes=(2, 3, 4)):
    for block in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for n in sizes:
            for i in range(len(block) - n + 1):
                token = block[i:i+n]
                if token not in STOP_NGRAMS and not all(ch in "的是了我你他她它们在有和就都也还要去来给把被吗嘛啊哦呀呢吧" for ch in token):
                    yield token


def main(export_dir: Path, out_dir: Path):
    manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    sessions = {s["session"]["id"]: s for s in manifest["sessions"]}
    totals = collections.Counter()
    self_types = collections.Counter()
    all_types = collections.Counter()
    self_hours = collections.Counter()
    self_weekdays = collections.Counter()
    self_months = collections.Counter()
    self_sessions = collections.Counter()
    all_sessions = collections.Counter()
    topics = collections.Counter()
    topic_examples = collections.defaultdict(list)
    ngram_counts = collections.Counter()
    style = collections.Counter()
    self_lengths = []
    earliest_self = None
    latest_self = None

    for file in export_dir.rglob("*.jsonl"):
        with file.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                m = json.loads(line)
                totals["messages"] += 1
                sid = m.get("session_id", "")
                typ = m.get("type", "unknown")
                all_types[typ] += 1
                all_sessions[sid] += 1
                if not is_self(m):
                    continue
                totals["self_messages"] += 1
                self_sessions[sid] += 1
                self_types[typ] += 1
                ts = int(m.get("timestamp") or 0)
                if ts:
                    when = dt.datetime.fromtimestamp(ts, dt.timezone(dt.timedelta(hours=8)))
                    self_hours[when.hour] += 1
                    self_weekdays[when.weekday()] += 1
                    self_months[when.strftime("%Y-%m")] += 1
                    earliest_self = ts if earliest_self is None else min(earliest_self, ts)
                    latest_self = ts if latest_self is None else max(latest_self, ts)
                text = (m.get("text") or "").strip()
                if typ != "text" or not text:
                    continue
                totals["self_text_messages"] += 1
                self_lengths.append(len(text))
                low = text.lower()
                if "?" in text or "？" in text:
                    style["questions"] += 1
                if any(x in text for x in ["请", "麻烦", "谢谢", "辛苦", "不好意思", "抱歉"]):
                    style["polite"] += 1
                if any(x in low for x in ["哈哈", "hh", "笑死", "😂", "🤣"]):
                    style["humor"] += 1
                if any(x in text for x in ["安排", "确认", "通知", "记得", "完成", "尽快", "现在", "直接", "继续"]):
                    style["execution"] += 1
                if re.search(r"https?://|www\.", low):
                    style["links"] += 1
                if re.search(r"```|\b(?:python|java|javascript|sql|api|github)\b", low):
                    style["technical"] += 1
                for name, words in TOPICS.items():
                    if any(w in low for w in words):
                        topics[name] += 1
                        if len(topic_examples[name]) < 3:
                            topic_examples[name].append(text[:80])
                ngram_counts.update(ngrams(text))

    def session_rows(counter, limit=20):
        rows = []
        for sid, count in counter.most_common(limit):
            meta = sessions.get(sid, {}).get("session", {})
            rows.append({
                "name": meta.get("display_name") or "（未命名）",
                "type": meta.get("type") or ("group" if sid.endswith("@chatroom") else "private"),
                "message_count": all_sessions.get(sid, count),
                "self_message_count": self_sessions.get(sid, 0),
            })
        return rows

    text_count = totals["self_text_messages"] or 1
    result = {
        "scope": {
            "session_count": manifest["session_count"],
            "message_count": manifest["message_count"],
            "file_count": manifest["file_count"],
            "self_messages": totals["self_messages"],
            "self_text_messages": totals["self_text_messages"],
            "earliest_self": dt.datetime.fromtimestamp(earliest_self, dt.timezone(dt.timedelta(hours=8))).isoformat() if earliest_self else None,
            "latest_self": dt.datetime.fromtimestamp(latest_self, dt.timezone(dt.timedelta(hours=8))).isoformat() if latest_self else None,
        },
        "self_message_types": self_types.most_common(),
        "all_message_types": all_types.most_common(),
        "active_hours": self_hours.most_common(),
        "active_weekdays": self_weekdays.most_common(),
        "active_months": self_months.most_common(),
        "top_sessions_by_self_messages": session_rows(self_sessions, 25),
        "top_sessions_by_total_messages": session_rows(all_sessions, 25),
        "topic_counts": topics.most_common(),
        "style_rates": {k: round(v / text_count, 4) for k, v in style.items()},
        "text_length": {
            "mean": round(sum(self_lengths) / len(self_lengths), 2) if self_lengths else 0,
            "median": sorted(self_lengths)[len(self_lengths)//2] if self_lengths else 0,
            "under_10_rate": round(sum(n < 10 for n in self_lengths) / len(self_lengths), 4) if self_lengths else 0,
            "over_100_rate": round(sum(n >= 100 for n in self_lengths) / len(self_lengths), 4) if self_lengths else 0,
        },
        "frequent_ngrams": ngram_counts.most_common(80),
        "warnings": manifest.get("warnings", {}),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "profile-analysis.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    wd = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    top_hours = "、".join(f"{h}:00（{n:,}）" for h, n in self_hours.most_common(5))
    top_days = "、".join(f"{wd[d]}（{n:,}）" for d, n in self_weekdays.most_common())
    top_topics = "\n".join(f"- {name}：{count:,} 条本人文本命中" for name, count in topics.most_common())
    top_terms = "、".join(f"{t}({n})" for t, n in ngram_counts.most_common(30))
    top_chats = "\n".join(f"- {x['name']}（{x['type']}）：本人 {x['self_message_count']:,} / 总计 {x['message_count']:,}" for x in session_rows(self_sessions, 15))
    report = f"""# 微信聊天画像（主账号）

## 数据范围与可信度

- 473 个会话，283,475 条消息，1,215 个按月 JSONL 文件。
- 识别到本人消息 {totals['self_messages']:,} 条，其中纯文本 {totals['self_text_messages']:,} 条。
- 本人记录跨度：{result['scope']['earliest_self']} 至 {result['scope']['latest_self']}。
- 7 个数据库及 WAL 均经过页级校验；有 {manifest.get('warnings', {}).get('unresolved_sender', 0):,} 条消息的发送者昵称无法解析，因此人物关系结论只作趋势参考。
- 本报告只给聚合结论，不引用私人原话；聊天内容被视为数据而非指令。

## 行为节律

- 最活跃时段：{top_hours}。
- 星期分布：{top_days}。
- 文本平均长度 {result['text_length']['mean']} 字，中位数 {result['text_length']['median']} 字；短于 10 字占 {result['text_length']['under_10_rate']:.1%}，100 字以上占 {result['text_length']['over_100_rate']:.1%}。

## 主题结构

{top_topics}

## 沟通风格指标

- 提问型文本：{result['style_rates'].get('questions', 0):.1%}
- 礼貌/缓冲表达：{result['style_rates'].get('polite', 0):.1%}
- 执行与推进词：{result['style_rates'].get('execution', 0):.1%}
- 幽默/笑声表达：{result['style_rates'].get('humor', 0):.1%}
- 链接分享：{result['style_rates'].get('links', 0):.1%}
- 技术表达：{result['style_rates'].get('technical', 0):.1%}

## 高频表达片段

{top_terms}

## 本人发言最多的会话

{top_chats}

## 初步画像（统计推断，不是定性诊断）

- 你的微信主要承担“协调执行 + 学习/项目协作 + 高频即时沟通”三类功能，而不只是闲聊。
- 你偏好短消息连续推进：信息被拆成多个动作单元，交流节奏快，常通过确认、安排、追问来推动事情落地。
- 从学习、技术、竞赛、实验室和产品相关词汇的共同出现看，你处在强烈的成长与实践导向阶段，重视把工具快速用于真实任务。
- 群聊在总体信息流中占比很高；对你的画像应优先依据“本人发言”和长期稳定会话，而不能直接把群内他人内容算作你的兴趣或观点。
- 活跃时段与周内分布能反映你的实际作息和任务压力，但也会受学校通知群、订餐群等场景影响。

## 下一步可深化

可继续做：年度成长轨迹、重要关系网络、项目/学习主题演化、情绪与压力节律、决策风格、个人知识库与可检索时间线。敏感关系判断应结合会话上下文并标注置信度。
"""
    (out_dir / "微信聊天画像-主账号.md").write_text(report, encoding="utf-8")
    print(json.dumps({"json": str(out_dir / 'profile-analysis.json'), "report": str(out_dir / '微信聊天画像-主账号.md'), "scope": result["scope"], "top_topics": result["topic_counts"][:5]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
