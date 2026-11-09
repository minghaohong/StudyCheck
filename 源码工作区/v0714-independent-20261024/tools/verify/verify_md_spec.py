"""校验逐集作业 MD 的「隐藏规格块」与本地解析结果是否一致。

用途（2026-11-09 起）：课程 MD 由脚本生成，脚本同时写入一段
``<!--STUDYCHECK_MD_SPEC:...-->`` 隐藏规格（集数、URL、时长、题面摘要）。
导入前跑本脚本，就能在不启动 Codex 的情况下确认：

1. 解析器识别到的集数、顺序、URL 与生成时的规格完全相同（不会错配）；
2. 每集时长与规格一致（观看门槛按实际时长，不会退化成全局 1200 秒）；
3. 每集题面摘要一致（不会把 A 集的题挂到 B 集）；
4. 每集隐藏评分块的 ``watch_required_seconds`` 等于该集实际时长。

可选 ``--config``：额外校验由本地解析生成的 task_config 与规格一致，
用来确认「本地解析 == 规格 == MD」三方对齐。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

CLIENT_ROOT = Path(__file__).resolve().parents[2] / "03_前端"
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

SPEC_RE = re.compile(r"<!--\s*STUDYCHECK_MD_SPEC:([A-Za-z0-9_\-=]+)\s*-->")


def decode_spec(encoded: str) -> dict[str, Any]:
    padding = "=" * (-len(encoded) % 4)
    raw = base64.urlsafe_b64decode(encoded + padding)
    return json.loads(raw.decode("utf-8"))


def load_spec(markdown_path: Path) -> dict[str, Any] | None:
    text = Path(markdown_path).read_text(encoding="utf-8-sig")
    match = SPEC_RE.search(text)
    if not match:
        return None
    try:
        return decode_spec(match.group(1))
    except Exception:
        return None


def digest(question: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", "", question).encode("utf-8")).hexdigest()[:16]


def verify(markdown_path: Path, config: dict[str, Any] | None = None) -> dict[str, Any]:
    from learning import md_parser

    markdown_path = Path(markdown_path)
    problems: list[str] = []
    spec = load_spec(markdown_path)
    if not spec:
        return {"ok": False, "problems": ["缺少 STUDYCHECK_MD_SPEC 隐藏规格块"], "stats": {}}

    cards = md_parser.extract_episode_cards(markdown_path)
    expected = spec.get("episodes") or []
    if len(cards) != len(expected):
        problems.append(f"集数不一致：解析器 {len(cards)} 集，规格 {len(expected)} 集")

    durations = {item["p"]: item["sec"] for item in expected}
    by_url = {item["url"]: item for item in expected}
    for index, card in enumerate(cards):
        url = (card.get("urls") or [""])[0]
        item = by_url.get(url)
        if item is None:
            problems.append(f"第 {index + 1} 条 URL 不在规格里：{url}")
            continue
        questions = [str(entry.get("text") or "") for entry in (card.get("questions") or [])]
        if not questions:
            problems.append(f"P{item['p']:03d} 没有解析到题面")
        elif digest(questions[0]) != item.get("question_sha256"):
            problems.append(f"P{item['p']:03d} 题面与规格不一致")
        payload = card.get("eval_payload") or {}
        required = int(payload.get("watch_required_seconds") or 0)
        if required and required != int(item["sec"]):
            problems.append(
                f"P{item['p']:03d} 观看门槛 {required}s ≠ 实际时长 {item['sec']}s"
            )
        if required != int(durations.get(item["p"], 0)):
            problems.append(f"P{item['p']:03d} 门槛与规格时长不一致")
        card_duration = str(payload.get("video_duration_seconds") or "")
        if card_duration and int(card_duration) != int(item["sec"]):
            problems.append(f"P{item['p']:03d} 密文块时长与规格不一致")

    if config:
        tasks = [task for task in (config.get("video_tasks") or []) if isinstance(task, dict)]
        if len(tasks) != len(expected):
            problems.append(f"task_config 任务数 {len(tasks)} ≠ 规格 {len(expected)}")
        for index, (task, item) in enumerate(zip(tasks, expected)):
            if str(task.get("url") or "").strip() != item["url"]:
                problems.append(f"task_config 第 {index + 1} 条 URL 与规格不一致")
                break
            seconds = int(task.get("watch_required_seconds") or 0)
            if seconds != int(item["sec"]):
                problems.append(
                    f"task_config P{item['p']:03d} 观看门槛 {seconds}s ≠ 实际时长 {item['sec']}s"
                )
                break

    return {
        "ok": not problems,
        "problems": problems,
        "stats": {
            "cards": len(cards),
            "spec_episodes": len(expected),
            "spec_total_seconds": spec.get("total_seconds"),
            "student": spec.get("student_id"),
            "bvid": spec.get("bvid"),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验逐集 MD 规格与本地解析是否一致")
    parser.add_argument("markdown", type=Path)
    parser.add_argument("--config", type=Path, help="可选：task_config.json，用于三方对齐")
    args = parser.parse_args(argv)

    config = None
    if args.config and args.config.is_file():
        config = json.loads(args.config.read_text(encoding="utf-8-sig"))

    result = verify(args.markdown, config)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
