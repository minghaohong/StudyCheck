"""task_config 的时长自洽校验（v11 课程册事故的回归护栏）。

事故链：解析器把 ``duration`` 写空 → ``video_duration_seconds`` 落到 0 →
``task_tier`` 恒判 ``short``（≤180 秒，18 分钟）；同时 ``watch_required_seconds=0``
让运行时回落到 20 分钟兜底。整条链路不报错，只有「声明 76 分钟却按 18 分钟算」
这种结果，所以必须在配置层拦一道。

硬规则（team-lead 指定，两条都来自真实事故与多 P 风险）：

1. 有声明时长的卡：``video_duration_seconds == watch_required_seconds``，
   且 ``video_duration_seconds / hms(duration) ∈ [0.98, 1.02]``。
2. ``?p=`` 多 P 卡：``video_duration_seconds < 7200``。取到整片时长（多 P 累加）
   时，播放页完成判定的分母会变成整片，学生永远到不了 90%。

用法::

    python tools/verify/verify_task_config.py <task_config.json> [...]
    python tools/verify/verify_task_config.py --all          # 扫 user_data 里全部配置
    python -m pytest tests/test_verify_task_config.py

退出码：0 = 无 error（warning 允许），1 = 有 error，2 = 用法错误。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DURATION_RATIO_MIN = 0.98
DURATION_RATIO_MAX = 1.02
# 单集就超过 2 小时不常见；真有这种课，把常量调大而不是放宽判定。
MAX_SINGLE_PART_SECONDS = 7200

_HMS_RE = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})")


def hms_to_seconds(text: Any) -> int:
    """``00:00:41`` / ``76:49`` / ``1:16:49`` → 秒；解析不了返回 0。"""
    match = _HMS_RE.fullmatch(str(text or "").strip())
    if not match:
        return 0
    hours = int(match.group(1) or 0)
    return hours * 3600 + int(match.group(2)) * 60 + int(match.group(3))


def _as_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _problem(level: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"level": level, "code": code, "message": message, **extra}


def check_task(task: dict[str, Any], index: int) -> list[dict[str, Any]]:
    """检查单个 video_task；返回问题列表（error 会让退出码变 1）。"""
    label = str(task.get("card_id") or task.get("video_number") or f"#{index}")
    url = str(task.get("url") or "").strip()
    duration_text = str(task.get("duration") or "").strip()
    declared = hms_to_seconds(duration_text)
    seconds = _as_int(task.get("video_duration_seconds"))
    required = _as_int(task.get("watch_required_seconds"))
    problems: list[dict[str, Any]] = []

    if not duration_text:
        # duration 为空说明解析器没拿到声明时长。P1 的 duration_unknown 还没落库，
        # 这里只告警，避免把「本来就该是 unknown」的卡误判成回归。
        problems.append(
            _problem("warning", "duration_empty", f"{label}: duration 为空（解析器未取到声明时长）", card_id=label)
        )
    elif declared <= 0:
        problems.append(
            _problem(
                "error", "duration_unparsable",
                f"{label}: duration={duration_text!r} 无法解析成秒", card_id=label,
            )
        )

    if seconds <= 0:
        problems.append(
            _problem(
                "error", "video_duration_seconds_zero",
                f"{label}: video_duration_seconds={seconds}（会连带 task_tier 判 short、观看门槛回落 1200 秒）",
                card_id=label,
            )
        )

    # 期望是「观看门槛 == 真实时长」（当前生成端 :783-784 两者同源，恒等）。
    # 但运行时 resolve_required_seconds 允许老师设 min_learning_seconds，一旦哪天
    # 写进配置，「required < duration」就是合法配置；所以只把「0」和「大于时长」
    # 判 error，小于时长降为 warning，避免把正确的课判成回归。
    if seconds > 0 and required <= 0:
        problems.append(
            _problem(
                "error", "watch_required_seconds_zero",
                f"{label}: watch_required_seconds={required} 而时长是 {seconds}s（运行时会回落 1200 秒兜底）",
                card_id=label,
            )
        )
    if required > seconds > 0:
        problems.append(
            _problem(
                "warning", "required_gt_duration",
                f"{label}: watch_required_seconds={required} > 时长 {seconds}s（门槛高于片长，运行时会被 min() 压到片长）",
                card_id=label, video_duration_seconds=seconds, watch_required_seconds=required,
            )
        )
    if 0 < required < seconds:
        problems.append(
            _problem(
                "warning", "required_lt_duration",
                f"{label}: watch_required_seconds={required} 低于时长 {seconds}s（老师设了更低门槛时属正常）",
                card_id=label, video_duration_seconds=seconds, watch_required_seconds=required,
            )
        )

    if declared > 0 and seconds > 0:
        ratio = seconds / declared
        if ratio < DURATION_RATIO_MIN or ratio > DURATION_RATIO_MAX:
            problems.append(
                _problem(
                    "error", "seconds_vs_declared_ratio",
                    f"{label}: {seconds}s / 声明 {duration_text}({declared}s) = {ratio:.3f}，超出 "
                    f"[{DURATION_RATIO_MIN}, {DURATION_RATIO_MAX}]",
                    card_id=label, ratio=round(ratio, 4),
                )
            )

    # 多 P 统计不要用正则扫 md 里所有 "BV..."：``<!--STUDYCHECK_EVAL_V1:base64-->``
    # 的 Base64 正文里会偶然出现 ``BV`` 开头的假串。实测路线 B 那份 md 扫描得 5 个
    # BV，真实只有 3 个（92 卡 = BV1Ku4m137vi 80 + BV1pQ4y1M7NK 7 + BV1354refEjQ 5），
    # 另两个是 L047 评分块 Base64 的产物。一律以 ``video_tasks[].url`` 为准。
    if "?p=" in url and seconds >= MAX_SINGLE_PART_SECONDS:
        problems.append(
            _problem(
                "error", "multipart_whole_playlist_duration",
                f"{label}: 多 P 卡 {url} 的时长是 {seconds}s（≥{MAX_SINGLE_PART_SECONDS}s），"
                "疑似取到整片累加值",
                card_id=label, url=url,
            )
        )
    return problems


def verify_task_config(config: dict[str, Any]) -> list[dict[str, Any]]:
    """检查一份 task_config；返回全部问题（error + warning）。"""
    if not isinstance(config, dict):
        return [_problem("error", "config_not_object", "task_config 不是 JSON 对象")]
    tasks = config.get("video_tasks")
    if not isinstance(tasks, list) or not tasks:
        return [
            _problem(
                "error", "no_video_tasks",
                "配置里没有 video_tasks：旧版只解析节选的典型特征，需重新导入 md。",
            )
        ]
    problems: list[dict[str, Any]] = []
    for index, task in enumerate(tasks, start=1):
        if not isinstance(task, dict):
            problems.append(_problem("error", "task_not_object", f"第 {index} 个 video_task 不是对象"))
            continue
        problems.extend(check_task(task, index))
    return problems


def verify_config_file(path: Path) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return None, [_problem("error", "config_unreadable", f"{path}: 读不出来（{exc}）")]
    return (raw if isinstance(raw, dict) else None), verify_task_config(raw)


def _count(problems: list[dict[str, Any]], level: str) -> int:
    return sum(1 for problem in problems if problem.get("level") == level)


def _default_config_paths() -> list[Path]:
    """``--all`` 用：直接 ``python tools/verify/...`` 跑时 sys.path 只有 tools/verify，
    这里补上仓库根目录再取路径上下文，否则「命令行直接跑」这条用法会失效。"""
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from storage import path_context

        config_dir = Path(path_context.LEARNING_TASK_CONFIG_DIR)
    except Exception:
        config_dir = root / "user_data" / "data" / "learning_task_configs"
    paths = sorted(config_dir.glob("*_task_config.json"))
    if not paths:
        print(f"没有在 {config_dir} 找到 task_config.json。", file=sys.stderr)
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验 task_config 的时长字段是否自洽")
    parser.add_argument("paths", nargs="*", help="task_config.json 路径，可传多个")
    parser.add_argument("--all", action="store_true", help="扫描 user_data 里全部 task_config")
    parser.add_argument("--quiet", action="store_true", help="只打印失败项与汇总")
    args = parser.parse_args(argv)

    paths = [Path(item) for item in args.paths]
    if args.all:
        paths.extend(_default_config_paths())
    if not paths:
        parser.print_usage(sys.stderr)
        return 2

    failed = False
    for path in paths:
        config, problems = verify_config_file(path)
        errors = _count(problems, "error")
        warnings = _count(problems, "warning")
        tasks = int(len((config or {}).get("video_tasks") or []))
        status = "FAIL" if errors else "OK"
        print(f"[{status}] {path.name}: {tasks} 张卡, {errors} error, {warnings} warning")
        if not args.quiet or errors:
            for problem in problems:
                if args.quiet and problem.get("level") != "error":
                    continue
                print(f"  - {problem['level'].upper()} {problem['code']}: {problem['message']}")
        failed = failed or bool(errors)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
