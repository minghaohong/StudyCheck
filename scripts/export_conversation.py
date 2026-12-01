#!/usr/bin/env python3
"""把 WorkBuddy 会话 JSONL 转录导出为可读 Markdown。

用途：AI 全权接管时，让接管者拿到「此对话全套长文本」，而不只是状态摘要。

产物（默认写入 docs/handover/）：
  1. <stem>-full.md      机械全量转录：message / reasoning / function_call /
                          function_call_result 全部文本，逐条带序号与时间戳。
  2. <stem>-dialogue.md  对话主干：仅 user 与 assistant 的文本消息原文，
                          供主交接 MD 内嵌引用。
  3. <stem>-index.md     按小时分段的时间索引 + 关键节点（提交/用户指令/agent 结果）。

注意：full 与 raw JSONL **不得提交 Git**——会话内含验收样例假令牌与内部推理文本，
入库会触发 gitleaks 并污染历史。主交接 MD 内嵌的是脱敏后的对话主干。

用法：
    py -3.14 scripts/export_conversation.py
    py -3.14 scripts/export_conversation.py --jsonl <path> --out-dir <dir>
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

DEFAULT_JSONL = Path(
    r"C:\Users\hong2\.workbuddy\projects"
    r"\c-Users-hong2-WorkBuddy-2026-11-24-21-24-11"
    r"\430f53b6-1aa2-4088-bed3-bb78dae4b6a9.jsonl"
)
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "docs" / "handover"
STEM = "20261201-conversation"
CST = timezone(timedelta(hours=8))

# 仅用于「可提交进 Git 的对话主干」脱敏；full 副本不脱敏、不入 Git。
REDACTIONS = [
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{6,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(token[=:]\s*)[A-Za-z0-9._\-]{6,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(api[_-]?token[\"'\s:=]+)[A-Za-z0-9._\-]{6,}"), r"\1[REDACTED]"),
    (re.compile(r"\babcdef123456\b"), "[REDACTED]"),
    (re.compile(r"\bZZZZ9999\b"), "[REDACTED]"),
    (re.compile(r"\bdedup-sc34-neg-[A-Za-z0-9\-]+\b"), "[REDACTED]"),
]


def redact(text: str) -> str:
    for pattern, repl in REDACTIONS:
        text = pattern.sub(repl, text)
    return text


def ts(ms: int) -> str:
    try:
        return datetime.fromtimestamp(ms / 1000, CST).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError):
        return "?"


def text_of(content) -> str:
    """从 message.content / reasoning.rawContent / output 抽文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if "text" in content:
            return text_of(content["text"])
        return json.dumps(content, ensure_ascii=False)
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text", item.get("content", ""))))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p)
    return "" if content is None else str(content)


def load(path: Path) -> list[dict]:
    records = []
    with path.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            d["_lineno"] = lineno
            records.append(d)
    records.sort(key=lambda d: (d.get("timestamp", 0), d.get("_lineno", 0)))
    return records


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--jsonl", type=Path, default=DEFAULT_JSONL)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--include-reasoning", action="store_true", default=True)
    args = ap.parse_args()

    if not args.jsonl.is_file():
        print(f"ERROR: JSONL 不存在: {args.jsonl}")
        return 2
    args.out_dir.mkdir(parents=True, exist_ok=True)
    records = load(args.jsonl)

    counts = Counter(d.get("type", "?") for d in records)
    full: list[str] = []
    dialogue: list[str] = []
    index: list[str] = []

    full.append(f"# 本对话全套逐条转录 · {STEM}\n")
    full.append(f"> 来源：`{args.jsonl}`  \n> 原始规模：{args.jsonl.stat().st_size:,} 字节 / {len(records):,} 条记录  ")
    full.append(f"> 导出时间：{datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S %z')}  ")
    full.append("> 记录类型计数：" + "、".join(f"{k}={v}" for k, v in sorted(counts.items())) + "  ")
    full.append("> 说明：`session-meta` / `file-history-snapshot` / `credit-usage` / `model-usage` / `ai-title` 为元数据，未逐条展开（数量见上）；其余所有记录的文本一字不删。  ")
    full.append("> **本文件不提交 Git**（含验收样例假令牌与内部推理文本，入库会触发 gitleaks 并污染历史）。\n")
    full.append("---\n")

    dialogue.append("# 本对话主干长文本（user / assistant 原文）\n")
    dialogue.append("> 由 `scripts/export_conversation.py` 从会话 JSONL 机械导出；")
    dialogue.append("> 主交接 MD 内嵌的是本文件的**脱敏版**（假令牌类字符串替换为 `[REDACTED]`），")
    dialogue.append("> 未脱敏全文见同目录 `-full.md`。\n")
    dialogue.append("---\n")

    index.append("# 本对话时间索引\n")
    index.append("> 按小时分段，标出每段的用户指令、提交与 agent 结果；用于快速定位 `-full.md` 中的详细记录。\n")

    hour_buckets: dict[str, list[str]] = {}
    seq = 0
    for d in records:
        t = d.get("type", "?")
        stamp = ts(d.get("timestamp", 0))
        bucket = stamp[:13] + ":00" if stamp != "?" else "unknown"
        hour_buckets.setdefault(bucket, [])

        if t == "message":
            role = d.get("role", "?")
            body = text_of(d.get("content"))
            seq += 1
            full.append(f"## [{seq:04d}] {stamp} · MESSAGE · {role}\n")
            full.append(body.rstrip() + "\n")
            if role in ("user", "assistant"):
                dialogue.append(f"### [{seq:04d}] {stamp} · {role.upper()}\n")
                dialogue.append(redact(body.rstrip()) + "\n")
                preview = " ".join(body.split())[:160]
                hour_buckets[bucket].append(f"- `{stamp}` **{role}**：{preview}  [{seq:04d}]")

        elif t == "reasoning":
            body = text_of(d.get("rawContent") or d.get("content"))
            if body.strip():
                seq += 1
                full.append(f"## [{seq:04d}] {stamp} · REASONING\n")
                full.append(body.rstrip() + "\n")

        elif t == "function_call":
            seq += 1
            name = d.get("name", "?")
            arguments = d.get("arguments", "")
            if isinstance(arguments, str):
                try:
                    arguments = json.dumps(json.loads(arguments), ensure_ascii=False, indent=2)
                except (ValueError, TypeError):
                    pass
            else:
                arguments = json.dumps(arguments, ensure_ascii=False, indent=2)
            full.append(f"## [{seq:04d}] {stamp} · TOOL CALL · `{name}`\n")
            full.append("```json\n" + str(arguments).rstrip() + "\n```\n")
            preview = " ".join(str(arguments).split())[:120]
            hour_buckets[bucket].append(f"- `{stamp}` TOOL `{name}`：{preview}  [{seq:04d}]")

        elif t == "function_call_result":
            seq += 1
            name = d.get("name", "?")
            out = text_of(d.get("output"))
            full.append(f"## [{seq:04d}] {stamp} · TOOL RESULT · `{name}` · {d.get('status','')}\n")
            full.append("```text\n" + out.rstrip() + "\n```\n")

    index.append("| 时段 | 条目数 | 关键节点 |\n|---|---:|---|\n")
    for bucket in sorted(hour_buckets):
        items = hour_buckets[bucket]
        # 用户指令单独列，其余压缩为计数
        users = [x for x in items if "**user**" in x]
        tools = [x for x in items if "TOOL `" in x]
        index.append(f"| {bucket} | {len(items)} | 用户指令 {len(users)} 条、工具调用 {len(tools)} 次 |")
    index.append("\n## 全部用户指令（按时间）\n")
    for bucket in sorted(hour_buckets):
        users = [x for x in hour_buckets[bucket] if "**user**" in x]
        if users:
            index.append(f"\n### {bucket}\n")
            index.extend(users)

    full_path = args.out_dir / f"{STEM}-full.md"
    dialogue_path = args.out_dir / f"{STEM}-dialogue.md"
    index_path = args.out_dir / f"{STEM}-index.md"
    full_path.write_text("\n".join(full), encoding="utf-8", newline="\n")
    dialogue_path.write_text("\n".join(dialogue), encoding="utf-8", newline="\n")
    index_path.write_text("\n".join(index), encoding="utf-8", newline="\n")

    print(f"records={len(records)}  entries={seq}")
    for p in (full_path, dialogue_path, index_path):
        print(f"  {p}  {p.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
