#!/usr/bin/env python
r"""逐集作业 MD 体检（2026-11-09 起）。

一份合规的逐集 MD 由四部分组成：

1. **分集行**：``- P048 标题｜00:18:57｜https://www.bilibili.com/video/BVxxx/?p=48``
   —— 集号、标题、真实时长、链接，四缺一软件就判不出这一集。
2. **题面**：分集行下面的 ``- 题目：…`` —— 学生答题窗口里显示的就是它。
3. **隐藏评分块**：``<!--STUDYCHECK_EVAL_V1:base64url-->`` —— 自查（Codex 判分）的依据。
4. **隐藏规格块**（可选）：``<!--STUDYCHECK_MD_SPEC:base64url-->`` —— 生成端的真实意图，
   用来自动对账集数/URL/时长/题面摘要。

本脚本按这四部分逐份体检，支持单文件与目录批量：

```powershell
# 单份
py -3.14 tools\verify\check_episode_md.py 某学生包.md

# 批量（递归扫描目录下的 md），并出报告
py -3.14 tools\verify\check_episode_md.py D:\Dev\StudyCheck\文件库\学生作业 --report 体检报告.md --json 体检.json
```

退出码：0 = 没有 ERROR；1 = 有 ERROR（``--strict`` 时 WARN 也算失败）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

CLIENT_ROOT = Path(__file__).resolve().parents[2] / "03_前端"
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import md_parser  # noqa: E402
from learning import md_spec  # noqa: E402


def _episode_rows(markdown_path: Path) -> tuple[list[dict[str, Any]], str]:
    """取出逐集卡；没有逐集卡就退回课程册卡。返回（卡列表，形态名）。"""
    cards = md_parser.extract_episode_cards(markdown_path)
    if cards:
        return cards, "episode"
    return md_parser.extract_archive_cards(markdown_path), "archive"


def _card_duration(card: dict[str, Any]) -> int:
    """卡片的真实时长（秒）：逐集卡取分集行，课程册卡取卡片时长字段。"""
    seconds = int(card.get("duration_seconds") or 0)
    if seconds:
        return seconds
    duration_text = str(card.get("duration") or "").strip()
    return md_parser.parse_duration_text(duration_text)


def _course_key(url: str) -> str:
    """取链接里的课程标识（B 站 BV 号 / 抖音作品 id），用于按课程分组统计集号。"""
    text = str(url or "")
    match = re.search(r"/video/(BV[0-9A-Za-z]+)", text)
    if match:
        return match.group(1)
    match = re.search(r"/(?:video|note)/(\d{6,20})", text)
    if match:
        return "DY-" + match.group(1)
    return "其他"


def check_file(markdown_path: Path) -> dict[str, Any]:
    """体检一份 md，返回结构化结果。"""
    errors: list[str] = []
    warnings: list[str] = []
    result: dict[str, Any] = {
        "path": str(markdown_path),
        "name": markdown_path.name,
        "errors": errors,
        "warnings": warnings,
        "episodes": [],
    }
    try:
        cards, form = _episode_rows(markdown_path)
    except Exception as error:  # 解析器炸了也算体检失败
        errors.append(f"解析失败：{error}")
        result["form"] = "unknown"
        return result

    result["form"] = form
    result["episode_count"] = len(cards)
    if not cards:
        warnings.append("没有识别到逐集卡，也没有识别到课程册卡（既不是逐集形态也不是课程册形态）")
        return result

    spec = md_parser.extract_md_spec(markdown_path)
    result["spec"] = {
        "present": bool(spec),
        "episode_count": int(spec.get("episode_count") or 0) if spec else 0,
        "total_seconds": int(spec.get("total_seconds") or 0) if spec else 0,
    }
    if not spec:
        warnings.append("缺少 STUDYCHECK_MD_SPEC 隐藏规格块：无法自动对账（不影响导入）")
    else:
        spec_problems = md_spec.reconcile(spec, cards)
        for problem in spec_problems:
            errors.append(f"规格块对账失败：{problem}")

    seen_labels: dict[tuple[str, str], int] = {}
    groups: dict[str, list[int]] = {}
    for index, card in enumerate(cards, start=1):
        label = str(card.get("episode_label") or card.get("card_id") or f"#{index}")
        url = str((card.get("urls") or [""])[0])
        # 集号按「课程（BV 号）」分别编号：同一门课里 P001 只能出现一次，
        # 但两门课各自都有 P001 是正常的（多课程合订本）。
        course = _course_key(url)
        duration = _card_duration(card)
        questions = [str(entry.get("text") or "") for entry in (card.get("questions") or []) if str(entry.get("text") or "").strip()]
        payload = card.get("eval_payload") or {}
        required = int(payload.get("watch_required_seconds") or 0)
        row = {
            "label": label,
            "url": url,
            "duration_seconds": duration,
            "question": questions[0] if questions else "",
            "question_count": len(questions),
            "has_eval": bool(payload),
            "eval_required_seconds": required,
        }
        result["episodes"].append(row)

        if not url:
            errors.append(f"{label} 没有视频链接")
        elif not md_parser.is_supported_video_url(url):
            errors.append(f"{label} 链接不是可播放的作品页：{url}")
        if duration <= 0:
            errors.append(f"{label} 解析不出真实时长（观看门槛会退化成全局规则）")
        if not questions:
            warnings.append(f"{label} 没有题面（学生答题窗口只有标题，自查无从下手）")
        if not payload:
            warnings.append(f"{label} 没有隐藏评分块（自查没有判分依据）")
        else:
            if required and duration and required != duration:
                errors.append(f"{label} 评分块门槛 {required}s ≠ 真实时长 {duration}s")
        dedup_key = (course, label)
        if dedup_key in seen_labels:
            errors.append(
                f"{label} 集号重复（{course} 内第 {seen_labels[dedup_key]} 集与第 {index} 集同号）"
            )
        else:
            seen_labels[dedup_key] = index
        digits = "".join(char for char in label if char.isdigit())
        if digits:
            groups.setdefault(course, []).append(int(digits))

    for course, numbers in groups.items():
        if len(numbers) < 2:
            continue
        missing = sorted(set(range(min(numbers), max(numbers) + 1)) - set(numbers))
        if missing:
            warnings.append(
                f"{course} 集号不连续，缺 " + "、".join(str(item) for item in missing[:10])
                + "（续学包按已完成集跳号属正常；整本课程包出现则说明漏集）"
            )
    return result


def build_spec_for_file(markdown_path: Path) -> dict[str, Any]:
    """按本地解析结果生成规格 dict（生成端与校验端同源，摘要天然一致）。"""
    cards, _form = _episode_rows(markdown_path)
    return md_spec.build_spec_from_cards(
        cards,
        source=markdown_path.name,
        generated_at=datetime.now().isoformat(timespec="seconds"),
    )


def write_spec_block(markdown_path: Path) -> tuple[bool, str]:
    """给一份 md 写入（或刷新）隐藏规格块。

    只动规格块本身：先删掉旧的规格块，再按本地解析结果重新写一份，正文一字不改。
    """
    try:
        raw = markdown_path.read_bytes()
    except Exception as error:
        return False, f"读取失败：{error}"
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="replace")
    payload = build_spec_for_file(markdown_path)
    if not payload.get("episodes"):
        return False, "没有识别到可写规格的卡"
    updated = md_spec.attach_to_text(text, payload)
    markdown_path.write_bytes(updated.encode("utf-8-sig" if has_bom else "utf-8"))
    return True, f"已写入 {len(payload['episodes'])} 集规格（{payload.get('total_seconds')} 秒）"


def collect_paths(targets: list[str]) -> list[Path]:
    paths: list[Path] = []
    for raw in targets:
        path = Path(raw)
        if path.is_dir():
            paths.extend(sorted(item for item in path.rglob("*.md") if item.is_file()))
        elif path.is_file():
            paths.append(path)
        else:
            paths.append(path)
    return paths


def render_markdown(results: list[dict[str, Any]], *, summary: bool = False) -> str:
    """把结果渲染成人看的体检报告。

    ``summary=True`` 时只出结论（每份文件一行），适合上百份 md 的批量体检。
    """
    lines: list[str] = ["# 逐集作业 MD 体检报告", ""]
    total_errors = sum(len(item["errors"]) for item in results)
    total_warnings = sum(len(item["warnings"]) for item in results)
    lines.append(f"- 体检文件：{len(results)} 份")
    lines.append(f"- ERROR：{total_errors} 项；WARN：{total_warnings} 项")
    lines.append("")
    for item in results:
        status = "❌ 不合规" if item["errors"] else ("⚠️ 有提醒" if item["warnings"] else "✅ 合规")
        lines.append(f"## {item['name']} —— {status}")
        lines.append("")
        lines.append(f"- 路径：{item['path']}")
        lines.append(f"- 形态：{item.get('form')}；集数：{item.get('episode_count', 0)}")
        spec = item.get("spec") or {}
        lines.append(
            f"- 规格块：{'有' if spec.get('present') else '无'}"
            + (f"（{spec.get('episode_count')} 集 / {spec.get('total_seconds')} 秒）" if spec.get("present") else "")
        )
        lines.append("")
        if item["errors"]:
            lines.append("### ERROR")
            lines.extend(f"- {text}" for text in item["errors"])
            lines.append("")
        if item["warnings"]:
            lines.append("### WARN")
            shown = item["warnings"][:5] if summary else item["warnings"]
            lines.extend(f"- {text}" for text in shown)
            if summary and len(item["warnings"]) > len(shown):
                lines.append(f"- …另有 {len(item['warnings']) - len(shown)} 条同类提醒")
            lines.append("")
        episodes = item.get("episodes") or []
        if summary:
            with_question = sum(1 for row in episodes if row["question_count"])
            with_eval = sum(1 for row in episodes if row["has_eval"])
            lines.append(
                f"- 集数 {len(episodes)}；有题面 {with_question}；有评分块 {with_eval}；"
                f"规格块 {'有' if spec.get('present') else '无'}；"
                f"ERROR {len(item['errors'])}；WARN {len(item['warnings'])}"
            )
            lines.append("")
            continue
        if episodes:
            lines.append("### 逐集明细")
            lines.append("")
            lines.append("| 集 | 时长 | 题面 | 评分块 | URL |")
            lines.append("|---|---|---|---|---|")
            for row in episodes[:200]:
                lines.append(
                    "| {label} | {dur}s | {q} | {ev} | {url} |".format(
                        label=row["label"],
                        dur=row["duration_seconds"],
                        q="有" if row["question_count"] else "缺",
                        ev=("门槛 %ss" % row["eval_required_seconds"]) if row["has_eval"] else "缺",
                        url=row["url"][:80],
                    )
                )
            if len(episodes) > 200:
                lines.append("")
                lines.append(f"（其余 {len(episodes) - 200} 集见 JSON 报告）")
            lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="逐集作业 MD 体检")
    parser.add_argument("targets", nargs="+", help="md 文件或目录（目录会递归扫描）")
    parser.add_argument("--report", type=Path, help="写 Markdown 报告")
    parser.add_argument("--json", dest="json_path", type=Path, help="写 JSON 报告")
    parser.add_argument("--strict", action="store_true", help="把 WARN 也当失败")
    parser.add_argument("--summary", action="store_true", help="只出结论（不写逐集明细，报告体积小）")
    parser.add_argument(
        "--write-spec",
        action="store_true",
        help="按本地解析结果写入/刷新隐藏规格块（只动规格块，正文不改）",
    )
    args = parser.parse_args(argv)

    paths = collect_paths(args.targets)
    if args.write_spec:
        for path in paths:
            ok, detail = write_spec_block(path)
            print(f"[{'写入' if ok else '跳过'}] {path.name}：{detail}")
        # 写完再体检一遍，确认写入没有引入新的不一致
        paths = collect_paths(args.targets)

    results = [check_file(path) for path in paths]
    total_errors = sum(len(item["errors"]) for item in results)
    total_warnings = sum(len(item["warnings"]) for item in results)

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render_markdown(results, summary=args.summary), encoding="utf-8")
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        payload_results = results
        if args.summary:
            payload_results = []
            for item in results:
                trimmed = {key: value for key, value in item.items() if key != "episodes"}
                warnings = list(item.get("warnings") or [])
                if len(warnings) > 5:
                    trimmed["warnings"] = warnings[:5]
                    trimmed["warnings_truncated"] = len(warnings) - 5
                payload_results.append(trimmed)
        args.json_path.write_text(
            json.dumps({"files": payload_results, "errors": total_errors, "warnings": total_warnings}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )

    for item in results:
        status = "失败" if item["errors"] else ("提醒" if item["warnings"] else "通过")
        print(f"[{status}] {item['name']}：{item.get('episode_count', 0)} 集，"
              f"ERROR {len(item['errors'])}，WARN {len(item['warnings'])}")
        for text in item["errors"]:
            print(f"    ✗ {text}")
        for text in item["warnings"]:
            print(f"    ! {text}")
    print(f"\n合计：{len(results)} 份，ERROR {total_errors}，WARN {total_warnings}")
    if total_errors:
        return 1
    if args.strict and total_warnings:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
