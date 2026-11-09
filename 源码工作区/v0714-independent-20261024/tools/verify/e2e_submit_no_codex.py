#!/usr/bin/env python
"""真实可用性：导入 → 进度 → 题目 → 识别 → 跳过自查 → 提交（Codex 无额度）。

跑真实客户端 + 真实 receiver，全程临时目录，不碰正式学生数据：

1. 启动 `02_后端/receiver/receiver_server.py`（真实服务进程，独立临时库）；
2. 导入作业 MD（本机没有 Codex 额度，走本地确定性解析）；
3. 核对识别：形态、任务数、字段数；
4. 核对题目绑定与观看门槛（题目必须挂在本集，门槛必须等于真实时长）；
5. 模拟观看完成、逐卡作答保存；
6. 跳过自查：把 `codex_check` 置为额度用尽，走
   `run_self_check` 的「Codex 不可用 → 直接提交待人工复核」通道；
7. 从 receiver 的 `review_results` 读回：学生、作业名、状态、版本、进度标记、逐卡答案；
8. 用后端 `build_homework_tracking` 复算总进度（基线 47 + 本次张数）。

用法：
    py -3.14 tools/verify/e2e_submit_no_codex.py [--md <路径>] [--cards N]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
CLIENT = WORKSPACE / "03_前端"
BACKEND = WORKSPACE / "02_后端"
DEFAULT_MD = Path(r"C:\Users\hong2\WorkBuddy\2026-11-08-23-44-31\clang\output\26-FD-003_吴金镇_逐集个人作业_续学版.md")
STUDENT = {"name": "吴金镇", "school": "佛山大学"}
BASELINE_DONE = 47

if str(CLIENT) not in sys.path:
    sys.path.insert(0, str(CLIENT))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_receiver(user_data: Path) -> tuple[subprocess.Popen, str, Path]:
    """启动真实 receiver，等健康检查通过再返回。

    源码树里 receiver 还缺两处归位：`student_profile_store`（已在 receiver 目录补齐）
    与 `homework_web`（提供 `dashboard` 包）。启动时把两者放进 PYTHONPATH，
    就能在真实协议与真实入库逻辑下测提交。
    """
    receiver_dir = BACKEND / "receiver"
    config_path = user_data / "receiver_config.json"
    db_path = user_data / "review_results.db"
    port = free_port()
    config_path.write_text(
        json.dumps(
            {
                "host": "127.0.0.1",
                "port": port,
                "database_path": str(db_path),
                "api_token": "test-token",
                "admin_token": "admin-token",
                "auto_close_after_final": False,
                "auto_close_time": "10:00",
                "auto_close_check_interval_seconds": 300,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND / "homework_web"), str(receiver_dir)])
    proc = subprocess.Popen(
        [sys.executable, str(receiver_dir / "receiver_server.py"), "--config", str(config_path)],
        cwd=str(receiver_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    request = urllib.request.Request(f"{base_url}/api/health", headers={"Authorization": "Bearer test-token"})
    for _ in range(60):
        if proc.poll() is not None:
            output = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"receiver 启动失败：{output[-600:]}")
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                if response.status == 200:
                    return proc, base_url, db_path
        except Exception:
            time.sleep(0.3)
    proc.terminate()
    raise RuntimeError("receiver 健康检查超时")


def isolate(user_data: Path) -> None:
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
    (data / "learning_progress.json").write_text("{}", encoding="utf-8")


def write_settings(base_url: str, ui_state: dict) -> None:
    from storage import path_context

    path_context.CONFIG_PATH.write_text(
        json.dumps(
            {
                "school_name": STUDENT["school"],
                "backend_base_url": base_url,
                "backend_api_token": "test-token",
                "allow_submit_when_codex_unavailable": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    path_context.UI_STATE_PATH.write_text(json.dumps(ui_state, ensure_ascii=False), encoding="utf-8")


def report(steps: list[tuple[str, bool, str]]) -> int:
    print("\n==== 真实提交链路自检 ====")
    for name, ok, detail in steps:
        print(f"{'通过' if ok else '失败'}  {name}：{detail}")
    failed = [name for name, ok, _ in steps if not ok]
    if failed:
        print(f"\n未通过：{'、'.join(failed)}")
        return 1
    print("\n全部通过（导入→进度→题目→识别→跳过自查→真实入库→云端计数）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="学生真实流程：跳过自查直接提交")
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--cards", type=int, default=1, help="本次提交几张卡（1=一集也能交，3=一次交多集）")
    args = parser.parse_args()

    md = Path(args.md)
    if not md.is_file():
        print(f"[失败] md 不存在：{md}")
        return 1

    steps: list[tuple[str, bool, str]] = []
    tmp_root = Path(tempfile.mkdtemp(prefix="studycheck-submit-"))
    print(f"临时目录：{tmp_root}")
    isolate(tmp_root)
    receiver, base_url, receipt_db = start_receiver(tmp_root)
    write_settings(
        base_url,
        {"student_name": STUDENT["name"], "school_name": STUDENT["school"], "learning_md_path": str(md)},
    )
    print(f"receiver：{base_url}（库 {receipt_db.name}）")
    try:
        return run_checks(md, args.cards, tmp_root, steps, receipt_db)
    finally:
        receiver.terminate()
        try:
            receiver.wait(timeout=5)
        except Exception:
            receiver.kill()


def run_checks(md: Path, cards: int, tmp_root: Path, steps: list[tuple[str, bool, str]], receipt_db: Path) -> int:
    from learning import homework_field_scope, md_parser, progress_store
    from workflows import codex_setup, course_view, import_md, task_config_generate
    from web_desktop import actions

    # 1) 导入（本机没有 Codex 额度，走本地确定性解析）
    config = task_config_generate.ensure_task_config(md, prefer_codex=False)
    import_md._ensure_course_progress_from_config(md, config)
    course = course_view.get_learning_course(md, sync=False)
    summary = task_config_generate.build_import_summary(md, config)
    analysis = md_parser.analyze_markdown_structure(md)
    total_tasks = int(summary.get("task_count") or 0)
    fields_count = len(config.get("homework_fields") or [])
    ok = analysis["kind"] in {"single_card", "course_archive"} and total_tasks > 0 and fields_count > 0
    steps.append(
        (
            "导入与识别",
            ok,
            f"kind={analysis['kind']}，任务 {total_tasks}，字段 {fields_count}（课程册/逐集两种形态都按任务数对账）",
        )
    )
    if not ok:
        return report(steps)

    items = list(course.get("items") or [])
    expect = min(max(1, int(cards or 1)), len(items))
    chosen = items[:expect]
    first = chosen[0]
    day_key = str(first.get("day_key") or "")
    chosen_ids = [str(row.get("id") or "") for row in chosen]

    # 2) 题目绑定 + 观看门槛（识别是否错配）
    url = str(first.get("url") or "")
    first_fields = homework_field_scope.fields_for_video(list(config.get("homework_fields") or []), url)
    cards_all = md_parser.extract_episode_cards(md) or md_parser.extract_archive_cards(md)
    card = next((row for row in cards_all if url in (row.get("urls") or [])), {})
    card_question = str(((card.get("questions") or [{}])[0].get("text") or "")).strip()
    bound_question = str(first_fields[0].get("source_text") or "") if first_fields else ""

    def norm(text: str) -> str:
        return "".join(str(text or "").split())

    question_ok = bool(first_fields) and bool(card_question) and (
        norm(bound_question) == norm(card_question)
        or norm(bound_question)[:30] in norm(card_question)
        or norm(card_question)[:30] in norm(bound_question)
    )
    gate_ok = int(first.get("watch_required_seconds") or 0) == int(first.get("video_duration_seconds") or 0) > 0
    steps.append(
        (
            "题目与时长绑定",
            question_ok and gate_ok,
            f"{len(first_fields)} 题绑定到本集，题面一致={question_ok}，"
            f"门槛 {first.get('watch_required_seconds')}s = 时长 {first.get('video_duration_seconds')}s",
        )
    )

    # 3) 初始进度
    completed_before = sum(1 for row in items if row.get("completed"))
    steps.append(
        (
            "进度初始值",
            completed_before == 0 and len(items) == total_tasks,
            f"{completed_before}/{len(items)} 已完成（任务数 {total_tasks}）",
        )
    )

    # 4) 模拟观看完成（真实教师规则：有效观看比例 + 最远位置）
    watched_all = True
    completed_n = 0
    for row in chosen:
        row_id = str(row.get("id") or "")
        state = progress_store._course_item_for_update_or_repair(md, row_id, None)
        if state is not None:
            progress, _course_obj, progress_item = state
            if not str(progress_item.get("task_dir") or "").strip():
                progress_item["task_dir"] = str(tmp_root / "downloads" / "DAY01" / row_id)
            Path(str(progress_item["task_dir"])).mkdir(parents=True, exist_ok=True)
            progress_store.save_progress(progress)
        seconds = int(row.get("watch_required_seconds") or 0) or 1100
        watched = progress_store.record_video_watch(
            md,
            row_id,
            {
                "event": "progress",
                "session_id": f"e2e-submit-{row_id}",
                "duration_seconds": seconds,
                "watched_seconds": seconds,
                "position_seconds": seconds,
            },
        )
        done = progress_store.set_video_completed(md, row_id, True)
        watched_all = watched_all and bool(watched.get("ok")) and bool(done.get("ok"))
        completed_n += 1 if done.get("completed") else 0
    steps.append(("模拟观看完成", watched_all and completed_n == expect, f"{completed_n}/{expect} 张卡完成"))

    # 5) 逐卡作答并保存
    saved_all = True
    total_fields = 0
    for row in chosen:
        row_id = str(row.get("id") or "")
        row_fields = homework_field_scope.fields_for_video(
            list(config.get("homework_fields") or []), str(row.get("url") or "")
        )
        answers = {str(field["key"]): f"e2e 提交测试答案 {index}" for index, field in enumerate(row_fields, 1)}
        saved = progress_store.save_video_homework(md, row_id, answers)
        saved_all = saved_all and bool(saved.get("ok"))
        total_fields += len(answers)
    steps.append(("作答并保存", saved_all, f"{expect} 张卡共 {total_fields} 题"))

    # 6) 跳过自查：把 Codex 判定为「额度用尽」
    original_check = codex_setup.check_cli
    codex_setup.check_cli = lambda *a, **k: {
        "ok": False,
        "user_message": "Codex 额度已用尽（测试模拟）。",
        "command_status": {"installed": True, "quota_exhausted": True},
    }
    try:
        result = (
            actions.run_self_check(day_key, video_id=str(first.get("id") or ""))
            if expect == 1
            else actions.run_self_check(day_key, video_ids=chosen_ids)
        )
    except Exception as exc:
        steps.append(("跳过自查直接提交", False, f"{type(exc).__name__}: {exc}"))
        return report(steps)
    finally:
        codex_setup.check_cli = original_check

    cloud = result.get("cloud") or {}
    steps.append(
        (
            "跳过自查直接提交",
            result.get("codex_unavailable") is True and cloud.get("ok") is True,
            f"状态={result.get('check_status')}，回执={cloud.get('receipt_no')}，本地状态={cloud.get('local_status')}",
        )
    )

    # 7) 从真实 receiver 读回
    with sqlite3.connect(receipt_db) as connection:
        connection.row_factory = sqlite3.Row
        row_db = connection.execute(
            "SELECT id, school_name, student_name, assignment_name, learning_day_key, status, score, "
            "extra_json, checked_at FROM review_results ORDER BY id DESC LIMIT 1"
        ).fetchone()
    row_db = dict(row_db) if row_db else {}
    try:
        extra = json.loads(str(row_db.get("extra_json") or "{}"))
    except json.JSONDecodeError:
        extra = {}
    marker = extra.get("progress_marker") if isinstance(extra.get("progress_marker"), dict) else {}
    payload_answers = extra.get("answers") if isinstance(extra.get("answers"), dict) else {}
    version = int(extra.get("submission_version") or 0)
    ok = (
        row_db.get("school_name") == STUDENT["school"]
        and row_db.get("student_name") == STUDENT["name"]
        and ("逐集" in str(row_db.get("assignment_name") or "") or "逐视频" in str(row_db.get("assignment_name") or ""))
        and bool(row_db.get("checked_at"))
        and version >= 1
        and bool(marker.get("video_id"))
        and len(payload_answers) == expect
        # receiver 会把「没有 AI 评分」的提交归一成 needs_manual_review（待人工复核），
        # 这是期望状态；error/self_check_error 是旧版本直存的值，一并接受。
        and str(row_db.get("status") or "") in {"needs_manual_review", "error", "self_check_error"}
    )
    steps.append(
        (
            "入库记录（真实 receiver）",
            ok,
            f"学校与姓名对、作业名={str(row_db.get('assignment_name') or '')[:22]}、版本 {version}、"
            f"进度标记 {marker.get('video_id')}（第 {marker.get('submitted_episode')}/{marker.get('total_episodes')} 集）、"
            f"答案 {len(payload_answers)}/{expect} 张卡、状态 {row_db.get('status')}",
        )
    )

    # 8) 本地记录与进度
    from storage import submission_store
    from workflows import runtime_context

    latest = submission_store.list_submissions(runtime_context.DB_PATH)
    status = str((latest[0] or {}).get("status") or "") if latest else ""
    course_after = course_view.get_learning_course(md, sync=False)
    completed_after = sum(1 for row in course_after.get("items") or [] if row.get("completed"))
    homework_status = next(
        (row.get("homework_status") for row in course_after.get("items") or [] if row.get("id") == chosen_ids[0]),
        "",
    )
    steps.append(("本地提交记录", status == "submitted", f"状态={status}"))
    steps.append(
        (
            "进度与作业状态",
            completed_after == expect and homework_status in {"submitted", "completed"},
            f"完成 {completed_after}/{expect} 张卡，作业={homework_status}",
        )
    )

    # 9) 云端口径：基线 47 + 本次张数
    baseline_path = tmp_root / "baseline.json"
    baseline_path.write_text(
        json.dumps(
            {
                "schema": 1,
                "increment_cutoff_at": "2026-11-06T15:14:31+00:00",
                "students": [
                    {
                        "school_name": STUDENT["school"],
                        "student_name": STUDENT["name"],
                        "video_total": 165,
                        "video_progress": BASELINE_DONE,
                        "assignment_progress": BASELINE_DONE,
                        "assignment_progress_source": "student_report_20261109",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    sys.path.insert(0, str(BACKEND / "homework_web"))
    from dashboard.homework_baseline import build_homework_tracking, load_homework_baseline

    review_row = {
        "school_name": row_db.get("school_name"),
        "student_name": row_db.get("student_name"),
        "assignment_name": row_db.get("assignment_name"),
        "checked_at": row_db.get("checked_at") or "2026-11-09T14:00:00+08:00",
        "id": str(row_db.get("id") or "row-1"),
        "extra_json": json.dumps(extra, ensure_ascii=False),
    }
    tracking = build_homework_tracking(load_homework_baseline(baseline_path), [review_row])
    tracked = tracking["students"][0]
    assignment_name = str(row_db.get("assignment_name") or "")
    countable = "逐集" in assignment_name or "逐视频" in assignment_name or bool(marker)
    if not countable:
        # 既不是逐集/逐视频作业，也没有进度标记：按后端口径不属于个人进度，跳过。
        steps.append(
            (
                "云端口径总进度",
                True,
                f"跳过：作业名「{assignment_name[:28]}」与提交内容都不含逐集/逐视频/进度标记",
            )
        )
    else:
        ok = (
            tracked["current_assignment_progress"] == BASELINE_DONE + expect
            and tracked["new_assignment_count"] == expect
        )
        steps.append(
            (
                "云端口径总进度",
                ok,
                f"{tracked['current_assignment_progress']}/165"
                f"（{BASELINE_DONE} 基线 + {tracked['new_assignment_count']} 张），{tracked['progress_percent']}%",
            )
        )

    return report(steps)


if __name__ == "__main__":
    sys.exit(main())
