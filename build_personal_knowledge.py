import collections
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path

SELF_ID = "wxid_goxd63pe66mv32"
SELF_NAMES = {"MING·", "我 / Me", "Me"}

CATEGORIES = {
    "身份与背景": [r"我(?:是|叫|来自|出生|今年|现在是|以前是)", r"我的(?:名字|生日|家乡|籍贯|年龄)"],
    "学校与专业": [r"我(?:在|读|学|选|报|考|上).{0,12}(?:学校|大学|学院|高中|专业|计算机|计科|课程|班)", r"我的(?:学校|专业|班级|课程|老师|同学)"],
    "项目与职责": [r"我(?:负责|参加|报名|组织|做|开发|设计|写|带|管理|准备).{0,25}(?:项目|比赛|竞赛|活动|实验室|产品|程序|网站|系统|方案|材料|文档|培训)", r"我的(?:项目|任务|工作|职责|比赛|作品)"],
    "技能与工具": [r"我(?:会|能|学过|用过|正在学|擅长|不太会).{0,20}(?:代码|编程|软件|电脑|AI|模型|Python|Java|数据库|设计|剪辑|写作|篮球|游泳)", r"我用.{0,18}(?:做|写|开发|生成|分析)"],
    "目标与计划": [r"我(?:想|要|打算|计划|准备|希望|决定|目标是|以后想).{2,60}", r"我的(?:目标|计划|理想|方向|打算)"],
    "偏好与观点": [r"我(?:喜欢|不喜欢|更喜欢|讨厌|习惯|一般会|通常|比较喜欢|觉得).{2,60}", r"对我来说.{2,60}"],
    "家庭与关系": [r"我(?:爸|妈|爸爸|妈妈|家里|家人|姐姐|哥哥|弟弟|妹妹|对象|女朋友|男朋友)", r"我的(?:爸爸|妈妈|家人|家庭|对象|朋友|同学)"],
    "地点与经历": [r"我(?:在|去过|到过|住在|回|来|从).{1,20}(?:广东|汕头|广州|深圳|东莞|学校|家|宿舍|医院|公司|店)", r"我(?:去年|前年|以前|小时候|高一|高二|高三|大学).{2,60}"],
    "健康与身体": [r"我(?:身体|生病|感冒|发烧|头痛|肚子痛|不舒服|睡不着|失眠|过敏|受伤|去医院)", r"我的(?:身体|病|症状|睡眠|作息)"],
    "现实资源": [r"我(?:有|买了|用了|带了|借了|拿了).{1,30}(?:电脑|手机|相机|车|卡|账号|设备|软件|会员)", r"我的(?:电脑|手机|设备|账号|文件|资料)"],
}

EXCLUDE = re.compile(r"^(?:我知道|我不知道|我看看|我觉得可以|我也是|我没有|我有点|我要睡了|我到了|我回来了|我先|我去|我来|我在呢|我的天)[！!。,.，？?]*$")


def is_self(m):
    return m.get("sender_id") == SELF_ID or m.get("sender") in SELF_NAMES


def clean(text):
    text = re.sub(r"\s+", " ", text).strip()
    return text[:500]


def classify(text):
    found = []
    for cat, patterns in CATEGORIES.items():
        if any(re.search(p, text, re.I) for p in patterns):
            found.append(cat)
    return found


def confidence(text, cats):
    score = 0.45
    if re.search(r"我(?:是|叫|来自|在|读|学|负责|参加|会|喜欢|打算|计划|住在)", text):
        score += 0.2
    if 8 <= len(text) <= 120:
        score += 0.15
    if len(cats) >= 2:
        score += 0.05
    if re.search(r"(?:可能|好像|也许|听说|应该|不知道|不确定)", text):
        score -= 0.18
    if re.search(r"[？?]", text):
        score -= 0.12
    return max(0.2, min(0.95, round(score, 2)))


def main(export_dir: Path, out_dir: Path):
    manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    session_names = {x["session"]["id"]: x["session"].get("display_name", "") for x in manifest["sessions"]}
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "personal-knowledge.sqlite"
    if db_path.exists():
        db_path.unlink()
    db = sqlite3.connect(db_path)
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE self_messages(
            id INTEGER PRIMARY KEY, timestamp INTEGER, time TEXT, session_id TEXT,
            session_name TEXT, message_type TEXT, text TEXT, server_id TEXT UNIQUE
        );
        CREATE VIRTUAL TABLE self_messages_fts USING fts5(text, session_name, content='self_messages', content_rowid='id', tokenize='unicode61');
        CREATE TABLE fact_candidates(
            id INTEGER PRIMARY KEY, category TEXT, confidence REAL, timestamp INTEGER,
            time TEXT, session_name TEXT, text TEXT, message_id INTEGER REFERENCES self_messages(id)
        );
        CREATE INDEX facts_category_confidence ON fact_candidates(category, confidence DESC);
    """)
    seen = set()
    category_counts = collections.Counter()
    message_count = 0
    candidate_count = 0
    for fp in export_dir.rglob("*.jsonl"):
        with fp.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                m = json.loads(line)
                if not is_self(m):
                    continue
                text = clean(m.get("text") or "")
                if not text:
                    continue
                sid = m.get("session_id", "")
                cur = db.execute(
                    "INSERT OR IGNORE INTO self_messages(timestamp,time,session_id,session_name,message_type,text,server_id) VALUES(?,?,?,?,?,?,?)",
                    (int(m.get("timestamp") or 0), m.get("time", ""), sid, session_names.get(sid, ""), m.get("type", ""), text, m.get("server_id") or f"{sid}:{m.get('timestamp')}:{message_count}")
                )
                if cur.rowcount == 0:
                    continue
                mid = cur.lastrowid
                db.execute("INSERT INTO self_messages_fts(rowid,text,session_name) VALUES(?,?,?)", (mid, text, session_names.get(sid, "")))
                message_count += 1
                if m.get("type") != "text" or len(text) < 4 or EXCLUDE.match(text):
                    continue
                cats = classify(text)
                if not cats:
                    continue
                norm = re.sub(r"[^\w\u4e00-\u9fff]", "", text.lower())
                if norm in seen:
                    continue
                seen.add(norm)
                conf = confidence(text, cats)
                for cat in cats:
                    db.execute(
                        "INSERT INTO fact_candidates(category,confidence,timestamp,time,session_name,text,message_id) VALUES(?,?,?,?,?,?,?)",
                        (cat, conf, int(m.get("timestamp") or 0), m.get("time", ""), session_names.get(sid, ""), text, mid)
                    )
                    category_counts[cat] += 1
                    candidate_count += 1
    db.commit()

    facts = []
    for cat in CATEGORIES:
        rows = db.execute(
            "SELECT confidence,time,session_name,text FROM fact_candidates WHERE category=? ORDER BY confidence DESC,timestamp DESC LIMIT 120",
            (cat,)
        ).fetchall()
        facts.append({"category": cat, "candidates": [
            {"confidence": c, "time": t, "context": s, "evidence": x} for c, t, s, x in rows
        ]})
    (out_dir / "fact-candidates.json").write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# 个人事实候选库", "",
        "> 这是从本人发言中抽取的现实信息候选，不等于全部已确认事实。每项保留日期、会话语境和置信度，供后续人工/AI交叉核验。", "",
        f"- 已索引本人消息：{message_count:,}",
        f"- 事实候选记录：{candidate_count:,}",
        f"- SQLite 支持全文检索，可按人物、地点、项目或关键词回查原始本人发言。", ""
    ]
    for item in facts:
        lines += [f"## {item['category']}", ""]
        for x in item["candidates"][:35]:
            evidence = x["evidence"].replace("\n", " ")
            lines.append(f"- [{x['confidence']:.0%}] {x['time'][:10]} · {x['context']}：{evidence}")
        lines.append("")
    (out_dir / "个人事实候选库.md").write_text("\n".join(lines), encoding="utf-8")

    summary = {
        "indexed_self_messages": message_count,
        "fact_candidate_rows": candidate_count,
        "category_counts": category_counts,
        "database": str(db_path),
        "facts_json": str(out_dir / "fact-candidates.json"),
        "review": str(out_dir / "个人事实候选库.md"),
    }
    (out_dir / "knowledge-build-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=dict))
    db.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
