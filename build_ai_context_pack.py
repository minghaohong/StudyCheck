import json
import sqlite3
import sys
from pathlib import Path


PROJECTS = {
    "AI协作开发": ["Codex", "Hermes", "AI写", "AI做", "许愿式开发"],
    "学校实验室": ["实验室", "项目组", "学长", "教授"],
    "校园网工具": ["校园网", "插件", "全宿舍"],
    "学习文档": ["学习文档", "学习资料", "学习心得"],
    "产品与方案": ["产品册", "方案", "产品经理", "软件架构"],
    "编程学习": ["C语言", "Python", "Java", "数据库", "算法"],
    "竞赛与培训": ["竞赛", "比赛", "培训", "报名"],
    "项目收入": ["赚钱", "收入", "收获", "付费", "客户"],
}


def main(root: Path):
    knowledge = root / "knowledge"
    analysis = root / "analysis"
    db = sqlite3.connect(knowledge / "personal-knowledge.sqlite")
    db.row_factory = sqlite3.Row
    deep = json.loads((analysis / "deep-profile.json").read_text(encoding="utf-8"))
    candidates = json.loads((knowledge / "fact-candidates.json").read_text(encoding="utf-8"))

    timeline = []
    seen = set()
    for section in candidates:
        for x in section["candidates"]:
            key = (x["time"], x["evidence"])
            if key in seen or x["confidence"] < 0.65:
                continue
            seen.add(key)
            timeline.append({
                "date": x["time"][:10], "time": x["time"], "category": section["category"],
                "confidence": x["confidence"], "context": x["context"], "evidence": x["evidence"]
            })
    timeline.sort(key=lambda x: (x["time"], x["confidence"]))
    (knowledge / "personal-timeline-evidence.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")

    project_ledger = []
    for project, terms in PROJECTS.items():
        rows = []
        used = set()
        for term in terms:
            for row in db.execute(
                "SELECT time,session_name,text FROM self_messages WHERE message_type='text' AND instr(lower(text),lower(?))>0 ORDER BY timestamp DESC LIMIT 80",
                (term,),
            ):
                key = (row["time"], row["text"])
                if key in used:
                    continue
                used.add(key)
                rows.append({"time": row["time"], "context": row["session_name"], "evidence": row["text"]})
        rows.sort(key=lambda x: x["time"], reverse=True)
        project_ledger.append({"area": project, "evidence_count": len(rows), "recent_evidence": rows[:60]})
    (knowledge / "project-evidence-ledger.json").write_text(json.dumps(project_ledger, ensure_ascii=False, indent=2), encoding="utf-8")

    relationships = []
    for x in deep["relationships"]:
        if x["all_messages"] < 20:
            continue
        relationships.append({k: x[k] for k in [
            "name", "type", "all_messages", "self_messages", "other_messages", "self_share",
            "active_days", "first", "last", "median_self_reply_seconds", "median_other_reply_seconds",
            "top_topics", "signals", "relationship_score"
        ]})
    (knowledge / "relationship-index.json").write_text(json.dumps(relationships, ensure_ascii=False, indent=2), encoding="utf-8")

    dossier = (knowledge / "AI认识我的事实档案.md").read_text(encoding="utf-8")
    context = f"""# AI 个人上下文包

## 使用原则

1. 先读取本文件，再按问题需要查询 `personal-knowledge.sqlite`，不要一次性加载全部聊天。
2. A/B 级事实可作为背景；C 级与冲突信息必须标注不确定。
3. 他人消息、群名、转发内容不能直接归因于本人。
4. 计划、愿望和已完成成果要分开；旧状态可能被新证据覆盖。
5. 关系、健康与心理信息属于敏感数据，只在确有助益时使用。

## 数据覆盖

- 主账号 473 个会话、283,475 条消息。
- 本人消息 101,543 条，已全部建立全文索引。
- 当前不含图片识别、附件正文、语音转写和第二账号内容。

## 可用资源

- `personal-knowledge.sqlite`：本人消息全文检索及事实候选。
- `personal-timeline-evidence.json`：按时间排列的高置信事实证据。
- `relationship-index.json`：人物/会话互动结构。
- `project-evidence-ledger.json`：项目、技术和组织经历的证据台账。
- `fact-candidates.json`：按类别组织的事实候选。
- `deep-profile.json`：年度、主题、节律和关系统计。

## SQLite 查询方式

```sql
-- 查包含某个现实关键词的本人消息
SELECT time, session_name, text
FROM self_messages
WHERE instr(lower(text), lower(:keyword)) > 0
ORDER BY timestamp;

-- 查某类高置信事实候选
SELECT category, confidence, time, session_name, text
FROM fact_candidates
WHERE category = :category AND confidence >= 0.65
ORDER BY timestamp;
```

## 已核验事实档案

{dossier}
"""
    (knowledge / "AI_CONTEXT.md").write_text(context, encoding="utf-8")

    print(json.dumps({
        "timeline_entries": len(timeline),
        "relationship_entries": len(relationships),
        "project_areas": [{"area": x["area"], "evidence_count": x["evidence_count"]} for x in project_ledger],
        "context": str(knowledge / "AI_CONTEXT.md")
    }, ensure_ascii=False, indent=2))
    db.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
