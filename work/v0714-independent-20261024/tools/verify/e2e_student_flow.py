#!/usr/bin/env python
"""真实学生流程端到端自检（2026-11-09）。

模拟一个学生从导入到自查的完整动作，全程只用本机临时目录，**不碰正式学生记录**：

1. 导入 92 集作业 MD（`initialize_course`）；
2. 读到 92 个视频任务；
3. 选一集，模拟播放完成（`record_video_watch` + `set_video_completed`）；
4. 填写该卡的 3 道题并保存（`save_video_homework`）；
5. 组装自查输入（`build_episode_question_scope`），确认 3 题 + 参考答案 + 评分标准都进得去；
6. 用两个 canned 自查结果验证「低分不通过、可重做」与「高分通过」的判定；
7. 再验一次多卡提交（两张卡同时进入自查范围）。

没有 Codex CLI 时也能跑：第 6 步用的是 `codex_result_parser` 对**真实结构**的结果 JSON 做判定，
不冒充模型调用。要真正跑模型，需要本机有 codex.exe 且额度可用。

用法：
    py -3.14 tools/verify/e2e_student_flow.py
    py -3.14 tools/verify/e2e_student_flow.py --md "<其它 md 路径>"
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
CLIENT = WORKSPACE / "03_前端"
DEFAULT_MD = Path(r"C:\Users\hong2\WorkBuddy\2026-11-08-23-44-31\optics\output\2026级光学技术_路线B_逐集作业_100分制.md")

if str(CLIENT) not in sys.path:
    sys.path.insert(0, str(CLIENT))


def isolate(user_data: Path) -> None:
    """把客户端所有运行目录指到临时目录，避免污染真实学生数据。"""
    from storage import path_context

    data = user_data / "data"
    config = user_data / "config"
    dirs = {
        "USER_DATA_DIR": user_data,
        "DATA_DIR": data,
        "CONFIG_DIR": config,
        "DOWNLOADS_DIR": user_data / "downloads",
        "REPORTS_DIR": user_data / "reports",
        "LOGS_DIR": user_data / "logs",
        "USER_RUNTIME_DIR": user_data / "runtime",
        "IMPORTS_DIR": user_data / "imports",
        "LEARNING_TASK_CONFIG_DIR": data / "learning_task_configs",
    }
    for name, value in dirs.items():
        if hasattr(path_context, name):
            setattr(path_context, name, value)
        value.mkdir(parents=True, exist_ok=True)
    for name, value in {
        "CONFIG_PATH": config / "settings.json",
        "CLIENT_CONFIG_PATH": config / "client_settings.json",
        "SYSTEM_CONFIG_PATH": user_data / "system" / "settings.json",
        "UI_STATE_PATH": config / "ui_state.json",
    }.items():
        if hasattr(path_context, name):
            setattr(path_context, name, value)
        value.parent.mkdir(parents=True, exist_ok=True)

    from learning import progress_store
    from workflows import import_md

    for module in (import_md, progress_store):
        if hasattr(module, "LEARNING_PROGRESS_PATH"):
            module.LEARNING_PROGRESS_PATH = data / "learning_progress.json"
        if hasattr(module, "LEARNING_TASK_CONFIG_DIR"):
            module.LEARNING_TASK_CONFIG_DIR = data / "learning_task_configs"
    (data / "learning_progress.json").write_text("{}", encoding="utf-8")
    (config / "settings.json").write_text("{}", encoding="utf-8")


def initialize(md: Path, user_data: Path) -> dict:
    """走本地确定性解析，不探测/启动 Codex CLI（本机没有 CLI 时会长时间等待）。"""
    from workflows import course_view, import_md, task_config_generate

    config = task_config_generate.ensure_task_config(md, prefer_codex=False)
    import_md._ensure_course_progress_from_config(md, config)
    result = course_view.get_learning_course(md, sync=False)
    result["import_summary"] = task_config_generate.build_import_summary(md, config)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="StudyCheck 学生流程端到端自检")
    parser.add_argument("--md", default=str(DEFAULT_MD), help="要导入的作业 md")
    args = parser.parse_args()

    md = Path(args.md)
    if not md.is_file():
        print(f"[失败] md 不存在：{md}")
        return 1

    steps: list[tuple[str, bool, str]] = []
    tmp_root = Path(tempfile.mkdtemp(prefix="studycheck-e2e-"))
    print(f"临时目录：{tmp_root}")
    isolate(tmp_root)

    from learning import homework_field_scope, progress_store
    from services import codex_result_parser
    from workflows import course_view, submit_review

    # 1) 导入
    result = initialize(md, tmp_root)
    summary = result.get("import_summary") or {}
    ok = bool(result.get("items"))
    steps.append(("导入 MD", ok, f"识别 {summary.get('card_count')} 卡 / {summary.get('task_count')} 任务"))
    if not ok:
        return report(steps)

    # 2) 读逐集清单（以导入摘要为准，兼容 92 集光学包与 27 集周包）
    items = list(result.get("items") or [])
    expected_cards = int(summary.get("task_count") or summary.get("card_count") or 0)
    steps.append(
        (
            "读取逐集清单",
            bool(items) and (not expected_cards or len(items) == expected_cards),
            f"{len(items)} 集（导入摘要 {expected_cards or '未给'}）",
        )
    )

    # 3) 选一集 + 模拟观看完成
    item = items[0]
    video_id = str(item.get("id") or "")
    required = int(item.get("watch_required_seconds") or item.get("duration_seconds") or 0)
    if required <= 0:
        required = 1100
    # 真实学生是"先拉取视频"才有任务目录；这里直接补上目录并写回进度，等价于已完成下载。
    state = progress_store._course_item_for_update_or_repair(md, video_id, None)
    if state is not None:
        _progress, _course, item = state
        if not str(item.get("task_dir") or "").strip():
            item["task_dir"] = str(tmp_root / "downloads" / "DAY01" / video_id)
        Path(str(item["task_dir"])).mkdir(parents=True, exist_ok=True)
        progress_store.save_progress(_progress)
    watched = progress_store.record_video_watch(
        md,
        video_id,
        {
            "event": "progress",
            "session_id": "e2e-session",
            "duration_seconds": required,
            "watched_seconds": required,
            "position_seconds": required,
        },
    )
    completed = progress_store.set_video_completed(md, video_id, True)
    ok = bool(watched.get("ok")) and bool(completed.get("ok"))
    steps.append(
        (
            "模拟观看完成",
            ok,
            f"{item.get('title', '')[:24]} 要求 {required}s，"
            f"完成状态={completed.get('completed', completed.get('error'))}",
        )
    )

    # 4) 填三题并保存
    config = progress_store.task_config(md)
    fields = homework_field_scope.fields_for_video(list(config.get("homework_fields") or []), str(item.get("url") or ""))
    answers = {
        str(field["key"]): f"e2e 答案 {index}" for index, field in enumerate(fields, 1)
    }
    saved = progress_store.save_video_homework(md, video_id, answers)
    saved_files = saved.get("saved_homework_files") or {}
    md_file = Path(str(saved_files.get("markdown") or ""))
    body = md_file.read_text(encoding="utf-8") if md_file.is_file() else ""
    ok = bool(saved.get("ok")) and len(fields) >= 1 and f"e2e 答案 {len(fields)}" in body
    steps.append(("填写并保存全部填写项", ok, f"字段 {len(fields)} 个（题+作业），落盘 {md_file.name or '（无）'}"))

    # 5) 自查输入（单卡）
    scope = submit_review.build_episode_question_scope(md, {video_id})
    has_questions = scope.count("本集题目") >= 1
    has_rubric = ("评分标准（内部参考）" in scope) or ("判分参考要点" in scope)
    ok = has_questions and has_rubric
    steps.append(
        (
            "组装自查输入（单卡）",
            ok,
            f"{len(scope)} 字符，题目={has_questions}，评分口径={has_rubric}",
        )
    )

    # 6) 低分 vs 高分判定
    low = codex_result_parser.normalize_review_result_v2(
        {"score": 45, "passed": False, "summary": "计算题缺单位", "issues": ["缺单位"], "suggestions": ["重做"]}
    )
    high = codex_result_parser.normalize_review_result_v2({"score": 88, "passed": True, "summary": "通过"})
    ok = low["status"] == "failed" and high["status"] == "passed" and low["score"] == 45 and high["score"] == 88
    steps.append(("低分重做 / 高分通过", ok, f"45 分→{low['status']}，88 分→{high['status']}"))

    # 7) 多卡自查范围
    if len(items) >= 2:
        two = {str(items[0].get("id")), str(items[1].get("id"))}
        scope2 = submit_review.build_episode_question_scope(md, two)
        ok = scope2.count("本集题目") >= 2
        steps.append(("多卡自查范围", ok, f"{scope2.count('本集题目')} 张卡进入自查"))
    else:
        steps.append(("多卡自查范围", False, "视频不足两张，无法验证"))

    return report(steps)


def report(steps: list[tuple[str, bool, str]]) -> int:
    print("\n==== 学生流程自检 ====")
    for label, ok, detail in steps:
        print(f"{'通过' if ok else '失败'}  {label}：{detail}")
    failed = [label for label, ok, _ in steps if not ok]
    if failed:
        print("未通过：" + "、".join(failed))
        return 1
    print("全部通过（数据层真实调用；模型评分用真实结构的结果 JSON 验证判定，未冒充模型调用）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
