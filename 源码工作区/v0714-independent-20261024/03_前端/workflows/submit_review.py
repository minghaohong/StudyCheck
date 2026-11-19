from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from services import codex_service, playback_service
from storage import report_store, runtime_utils, submission_store, write_guard
from workflows import course_view, runtime_context


def ensure_learning_window_open(fields: dict[str, str]) -> None:
    """提交门禁只看「这个视频有没有通过观看核验」，**不再看 20 分钟是否用尽**。

    业务口径（v0.8.7 起）：

    * 20 分钟限制的是**单个视频的作答/保存**：窗口用尽后，这个视频的答案和附件
      不能再改（防作弊语义不变，由 ``PlaybackController`` 和播放页把关）。
    * **提交不受这个时间限制**。多视频场景下，学生看完第一个视频那一刻窗口就开始
      倒计时，等他学完后面几个视频再统一提交时，第一个视频的 20 分钟早就用完了。
      以前这里也用 ``frozen`` 拦提交，结果就是「前面的视频看得越早，越交不上去」，
      整份作业直接被卡死。

    仍然保留的底线：该视频从未通过观看核验（窗口从未开启）时不允许提交，
    避免「不看视频直接交作业」。
    """
    video_id = str(fields.get("learning_video_id") or "").strip()
    if not video_id:
        return
    markdown_value = str(fields.get("learning_md_path") or "").strip()
    if not markdown_value:
        return
    window = playback_service.answer_window_state(
        runtime_context.DATA_DIR / "playback_sessions.json",
        markdown_value,
        str(fields.get("learning_day_key") or ""),
        video_id=video_id,
    )
    if not window.get("enabled"):
        raise ValueError("当前视频还没有通过观看核验，请先完整观看该视频，系统开启作答窗口后再提交。")


def format_size(size: int) -> str:
    value = float(size)
    for unit in ["B", "KB", "MB", "GB"]:
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


def build_review_input_summary(review_path: Path, fields: dict[str, str]) -> str:
    files: list[Path] = []
    total_size = 0
    if review_path.is_file():
        files = [review_path]
        total_size = review_path.stat().st_size
        shown_names = [review_path.name]
    else:
        for file_path in review_path.rglob("*"):
            if not file_path.is_file():
                continue
            if ".git" in file_path.parts or ".omx" in file_path.parts:
                continue
            files.append(file_path)
            try:
                total_size += file_path.stat().st_size
            except OSError:
                pass
        shown_names = [path.relative_to(review_path).as_posix() for path in files[:30]]

    review_docs = fields.get("review_docs", "").strip() or "未记录"
    lines = [
        "正式自查输入摘要：",
        f"- 待检查路径：{review_path}",
        f"- 文件数量：{len(files)}",
        f"- 文件总大小：{format_size(total_size)}",
        f"- 已识别评审要求文件：\n{review_docs}",
    ]
    learning_requirements = fields.get("learning_task_requirements", "").strip()
    if learning_requirements:
        lines.append(f"- 学习任务 md 结构化要求：\n{learning_requirements[:2500]}")
    review_requirements_path = fields.get("review_requirements_path", "").strip()
    if review_requirements_path:
        lines.append(f"- review_requirements.md：{review_requirements_path}")
    learning_day_label = fields.get("learning_day_label", "").strip()
    if learning_day_label:
        lines.append(f"- 本次提交范围：{learning_day_label}（只检查当前天数目录）")
    if shown_names:
        lines.append("- 前 30 个文件：")
        lines.extend(f"  {name}" for name in shown_names)
    if len(files) > len(shown_names):
        lines.append(f"  ... 还有 {len(files) - len(shown_names)} 个文件未显示")
    return "\n".join(lines)


def _reference_points_from_payload(payload: dict[str, Any]) -> list[str]:
    """把隐藏评分块摊平成参考要点：兼容扁平的 reference_points 与逐题 questions[]。"""
    points = [str(point) for point in (payload.get("reference_points") or []) if str(point).strip()]
    if points:
        return points
    flattened: list[str] = []
    for entry in payload.get("questions") or []:
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or f"题{entry.get('no')}").strip()
        answer = str(entry.get("reference_answer") or entry.get("answer") or "").strip()
        if answer:
            flattened.append(f"{kind}（{entry.get('points')} 分）参考答案：{answer}")
    return flattened


def _rubric_lines_from_payload(payload: dict[str, Any]) -> list[str]:
    """把隐藏评分块摊平成评分标准行：兼容扁平 rubric 与逐题 rubric。

    旧版评分块把 rubric 写成 ``{"criterion": ..., "points": N}``。直接 ``str(dict)``
    会把 Python 字面量原样喂给判分模型（``{'criterion': '...', 'points': 5}``），
    可读性差、还容易让模型误判字段含义。这里显式摊平成「要点 N 分」。
    """
    lines: list[str] = []
    for item in payload.get("rubric") or []:
        if isinstance(item, dict):
            criterion = str(item.get("criterion") or item.get("point") or "").strip()
            score = item.get("points", item.get("score"))
            if criterion:
                lines.append(f"{criterion} {score} 分" if score is not None else criterion)
        elif str(item).strip():
            lines.append(str(item))
    if lines:
        return lines
    flattened: list[str] = []
    for entry in payload.get("questions") or []:
        if not isinstance(entry, dict):
            continue
        parts: list[str] = []
        for item in entry.get("rubric") or []:
            if isinstance(item, dict):
                # 逐题 rubric 也会出现 criterion/points 与 point/score 两种写法，
                # 只认一种就会摊出「None None 分」这种脏文本喂给判分模型。
                point = str(item.get("point") or item.get("criterion") or "").strip()
                score = item.get("score", item.get("points"))
                if point:
                    parts.append(f"{point} {score} 分" if score is not None else point)
            else:
                parts.append(str(item))
        if parts:
            kind = str(entry.get("kind") or f"题{entry.get('no')}").strip()
            flattened.append(f"{kind}{entry.get('points')} 分：" + "；".join(parts))
    return flattened


def build_episode_question_scope(
    markdown_path: Path,
    submitted_ids: set[str] | None,
) -> str:
    """告诉 Codex「本次每一集到底问了什么、按什么口径判分」。

    逐集作业 md 里每集有专属题目，卡尾还有一段隐藏评分块（参考要点 + 评分标准）。
    这两样必须在自查输入里，否则 AI 只能按通用规则判分，既不知道这一集问了什么，
    也不知道「参考答案与评分标准」藏在 md 里——隐藏块就等于白藏。

    同时兼容两种 md 形态（2026-11-09）：
    * 逐集形态：``- P026 标题｜23:18｜url`` + ``- 题目：`` + 隐藏块，一集一题；
    * 课程册形态：``L001 / 标题`` + ``1./2./3.`` 三道题 + 卡尾隐藏块，一卡多题。

    评分口径**只在这里现场从 md 解析**，不写进 task_config：task_config 会随课程
    视图返回前端，落进去等于把参考答案摆到学生眼前。
    """
    from learning import md_parser

    try:
        cards = md_parser.extract_episode_cards(markdown_path)
    except Exception:
        cards = []
    if not cards:
        try:
            cards = md_parser.extract_archive_cards(markdown_path)
        except Exception:
            cards = []
    if not cards:
        return ""
    rubric_by_url: dict[str, dict[str, Any]] = {}
    question_by_url: dict[str, list[str]] = {}
    for card in cards:
        urls = [str(url) for url in (card.get("urls") or []) if str(url).strip()]
        if not urls:
            continue
        url = urls[0]
        questions = [
            str(entry.get("text") or "").strip()
            for entry in (card.get("questions") or [])
            if str(entry.get("text") or "").strip()
        ]
        if questions:
            question_by_url.setdefault(url, questions)
        payload = card.get("eval_payload") if isinstance(card.get("eval_payload"), dict) else {}
        if payload:
            rubric_by_url[url] = {
                "card_id": str(card.get("card_id") or ""),
                "episode_label": str(card.get("episode_label") or card.get("card_id") or ""),
                "title": str(card.get("title") or "")[:120],
                "reference_points": _reference_points_from_payload(payload),
                "rubric": _rubric_lines_from_payload(payload),
                "total": payload.get("total"),
            }
    if not question_by_url and not rubric_by_url:
        return ""
    try:
        course = course_view.get_learning_course(markdown_path, sync=False)
    except Exception:
        course = {}
    items = [item for item in (course.get("items") or []) if isinstance(item, dict)]
    if submitted_ids:
        items = [item for item in items if str(item.get("id") or "") in submitted_ids]
    lines = [
        "本次提交涉及每一集的题目与判分口径（逐集作业 md）。",
        "请按每一集自己的题目判分，不要用通用题目代替；参考要点与评分标准仅供判分使用，"
        "不要在结论里复述答案或评分标准原文。",
        "",
    ]
    used = 0
    for item in items:
        url = str(item.get("url") or "").strip()
        rubric = rubric_by_url.get(url)
        question_list = question_by_url.get(url) or []
        if not question_list and not rubric:
            continue
        number = item.get("video_number") or item.get("index") or ""
        title = str(item.get("title") or url or "未命名视频")
        lines.append(f"- 视频 {number}《{title}》")
        if len(question_list) == 1:
            lines.append(f"  本集题目：{question_list[0]}")
        elif question_list:
            lines.append(f"  本集题目（共 {len(question_list)} 题，逐题判分）：")
            lines.extend(f"    {index}. {text}" for index, text in enumerate(question_list, 1))
        if rubric:
            points = [str(point) for point in (rubric.get("reference_points") or [])]
            if points:
                lines.append("  判分参考要点（内部参考）：")
                lines.extend(f"    - {point}" for point in points)
            rubric_items = [str(item_text) for item_text in (rubric.get("rubric") or [])]
            if rubric_items:
                lines.append("  评分标准（内部参考）：" + "；".join(rubric_items))
            total = rubric.get("total")
            if total:
                lines.append(f"  本集满分：{total}")
        used += 1
        if used >= 40:
            lines.append("- …（其余分集的题目未列出，按实际提交材料判分）")
            break
    if used == 0:
        return ""
    return "\n".join(lines)


def attach_learning_requirements(fields: dict[str, str]) -> tuple[dict[str, str], str]:
    """Add review_requirements.md and structured task requirements to Codex input."""
    learning_md_value = fields.get("learning_md_path", "").strip()
    if not learning_md_value:
        return fields, ""
    try:
        learning_md_path = Path(learning_md_value)
        fields["learning_task_requirements"] = runtime_context.format_learning_review_requirements(learning_md_path, max_items=50)
        submitted_raw = str(fields.get("learning_submitted_video_ids") or "").strip()
        submitted_ids = {part for part in submitted_raw.split(",") if part} if submitted_raw else None
        fields["learning_audit_scope"] = build_learning_audit_scope(
            learning_md_path, fields.get("learning_day_key", ""), submitted_ids=submitted_ids
        )
        episode_scope = build_episode_question_scope(learning_md_path, submitted_ids)
        if episode_scope:
            fields["learning_episode_scope"] = episode_scope
        review_requirements_path = runtime_context.ensure_review_requirements(learning_md_path)
        fields["review_requirements_path"] = str(review_requirements_path)
        fields["review_requirements_text"] = review_requirements_path.read_text(encoding="utf-8", errors="replace")
        return fields, f"已把学习任务 md 的结构化要求和 review_requirements.md 加入 Codex 自查输入：{review_requirements_path}"
    except Exception as exc:
        fields["learning_task_requirements"] = f"学习任务要求读取失败：{exc}"
        fields["review_requirements_text"] = f"review_requirements.md 读取失败：{exc}"
        return fields, f"学习任务要求或 review_requirements.md 读取失败，仍继续自查：{exc}"


def build_learning_audit_scope(
    markdown_path: Path,
    day_key: str,
    submitted_ids: set[str] | None = None,
) -> str:
    """告诉 Codex 本次到底该审多少视频。

    ``submitted_ids`` 由 ``regenerate_day_submission`` 给出（实际保存了作业的视频）。
    传入时只按这批视频评分，未提交的视频明确写成「还没开始、不算缺交、不扣分」，
    否则单池模式下 Codex 会拿 192 个视频当分母，只做几个的学生必然低分卡在通过线外。
    """
    try:
        course = course_view.get_learning_course(markdown_path, sync=True)
    except Exception:
        return ""
    target_day = str(day_key or "").strip()
    active_items: list[dict[str, Any]] = []
    excluded_items: list[dict[str, Any]] = []
    for item in course.get("items") or []:
        if not isinstance(item, dict):
            continue
        if target_day and item.get("day_key") != target_day:
            continue
        if item.get("active", True):
            active_items.append(item)
        else:
            excluded_items.append(item)
    if submitted_ids is not None:
        submitted = [item for item in active_items if str(item.get("id") or "") in submitted_ids]
        not_submitted = [item for item in active_items if str(item.get("id") or "") not in submitted_ids]
        lines = [
            f"本次实际提交视频数量：{len(submitted)}（本学习日有效视频共 {len(active_items)} 个）。",
            "评分只依据本次提交的正式材料：只审这 %d 个已提交视频的答案与学习记录。" % len(submitted),
            "学生可以「做了几个就交几个」，因此**不得把未提交的视频计为缺交、不得因此扣分**，"
            "也不要在结论里要求补齐全部视频。",
        ]
        if not_submitted:
            lines.append(f"以下 {len(not_submitted)} 个视频本次未提交（属于还没开始，不计入缺交）：")
            for item in not_submitted[:200]:
                label = item.get("title") or item.get("url") or item.get("id") or "未命名视频"
                number = item.get("video_number") or item.get("index") or ""
                prefix = f"第 {number} 个：" if number else ""
                lines.append(f"- {prefix}{label}")
        if excluded_items:
            lines.append("另外，以下视频已由软件判定失效，既不计入提交数量，也不作为缺交项：")
            for item in excluded_items[:20]:
                reason = str(item.get("inactive_detail") or item.get("inactive_reason") or "视频不可用").strip()
                label = item.get("title") or item.get("url") or item.get("id") or "未命名视频"
                lines.append(f"- {label}；原因：{reason}")
        return "\n".join(lines)

    lines = [
        f"本学习日共有 {len(active_items)} 个视频，但**本次提交范围以正式提交材料为准**：",
        "只审本次正式提交作业里实际列出的视频（材料里每条视频一节，标题写「视频 N《标题》」）。",
        "材料里没有列出的视频属于「这次还没做」，不计入缺交、不扣分，也不要在结论里要求补齐。",
        "因此不要用整个学习日的视频数量当作分母来打分。",
    ]
    if excluded_items:
        lines.append("以下视频已由软件排除，不计入提交数量，也不作为缺交项：")
        for item in excluded_items[:20]:
            reason = str(item.get("inactive_detail") or item.get("inactive_reason") or "视频不可用").strip()
            label = item.get("title") or item.get("url") or item.get("id") or "未命名视频"
            number = item.get("video_number") or item.get("index") or ""
            prefix = f"第 {number} 个：" if number else ""
            lines.append(f"- {prefix}{label}；原因：{reason}")
    return "\n".join(lines)


def _relative_path_text(path: Path, start: Path) -> str:
    try:
        return os.path.relpath(path.resolve(), start.resolve())
    except Exception:
        return "无法生成稳定相对路径；请以本文件中的规则正文快照为准。"


def write_rules_index(review_path: Path, fields: dict[str, str]) -> Path | None:
    """在当前自查目录里写一个「规则入口文件」，让 Codex 在沙箱内也能读到规则。

    2026-11-09：这个方法以前有任何一处写不进去就抛异常，直接把整次自查拦死。
    但它是**提示物**——真正的规则正文已经由 prompt 全文快照带入
    （见 ``codex_input_index`` 的「老师规则书正文快照」「学习任务结构化要求快照」）。
    课程目录只读（md 从微信/共享盘导入）时，跳过这个文件不影响 Codex 判分，
    因此现在改成尽力而为：写失败只记 warning 并返回 ``None``。
    """
    if not review_path.exists() or not review_path.is_dir():
        raise RuntimeError("自查目录不存在，无法生成 Codex 规则入口文件。")

    rules_dir = review_path / ".codex_self_check"
    index_path = rules_dir / "rules_index.md"

    learning_md_path = Path(fields["learning_md_path"]) if fields.get("learning_md_path") else None
    task_config_path = runtime_context.task_config_path_for_markdown(learning_md_path) if learning_md_path else None
    review_requirements_path = Path(fields["review_requirements_path"]) if fields.get("review_requirements_path") else None
    student_rules_path = runtime_context.STUDENT_RULES_PATH
    review_requirements_text = str(fields.get("review_requirements_text") or "").strip()
    learning_requirements = str(fields.get("learning_task_requirements") or "").strip()

    lines = [
        "# Codex 自查规则入口",
        "",
        "本文件由软件在每次自查前自动覆盖生成，供 Codex 在当前自查目录内读取规则。",
        "",
        "## 本次自查范围",
        "",
        f"- 当前作业目录：..",
        f"- 作业名称：{fields.get('assignment_name', '')}",
        f"- 学习天数：{fields.get('learning_day_label', '') or fields.get('learning_day_key', '')}",
        "",
        "## 规则文件相对路径",
        "",
    ]
    if review_requirements_path:
        lines.append(f"- 老师规则书：{_relative_path_text(review_requirements_path, rules_dir)}")
    if task_config_path:
        lines.append(f"- 任务结构配置：{_relative_path_text(task_config_path, rules_dir)}")
    lines.append(f"- 通用学生自查规则：{_relative_path_text(student_rules_path, rules_dir)}")
    lines.extend(
        [
            "",
            "如果上面的相对路径不可访问，请直接使用下面的规则正文快照进行审核。",
            "",
            "## 老师规则书正文快照",
            "",
            review_requirements_text or "未读取到老师规则书正文。",
            "",
            "## 学习任务结构化要求快照",
            "",
            learning_requirements or "未读取到学习任务结构化要求。",
            "",
        ]
    )
    try:
        write_guard.write_text(index_path, "\n".join(lines).strip() + "\n", what="自查规则入口文件")
    except write_guard.WriteGuardError as exc:
        write_guard.note_warning(f"自查规则入口文件写入失败，已跳过（不影响判分）：{exc}")
        return None
    return index_path


def run_student_codex_check(review_path: Path, fields: dict[str, str], *, cancel_event: Any | None = None) -> dict[str, Any]:
    ensure_learning_window_open(fields)
    content_sha256 = submission_store.review_content_sha256(review_path)
    answer_sha256 = submission_store.answer_content_sha256(review_path)
    before_digests = submission_store.review_file_digests(review_path)
    binding = submission_store.reserve_review_attempt(
        runtime_context.DB_PATH,
        student_id=fields.get("student_id", ""),
        assignment_name=fields.get("assignment_name", ""),
        source_path=str(review_path.resolve()),
        content_sha256=content_sha256,
        now_text=runtime_utils.now_text(),
    )
    result = codex_service.run_student_check(review_path, fields, cancel_event=cancel_event)
    result.update(
        {
            "attempt_id": binding["attempt_id"],
            "submission_version": binding["submission_version"],
            "content_sha256": binding["content_sha256"],
        }
    )
    after_digests = submission_store.review_file_digests(review_path)
    changed_paths = sorted(
        path
        for path in set(before_digests) | set(after_digests)
        if before_digests.get(path) != after_digests.get(path)
    )
    changed_hint = "、".join(changed_paths[:5]) if changed_paths else "本次未能定位到具体文件"
    current_hash = submission_store.review_content_sha256(review_path)
    current_answer_hash = submission_store.answer_content_sha256(review_path)
    binding_is_current = submission_store.is_current_review_attempt(runtime_context.DB_PATH, binding)
    # 只有「学生作答内容变了」或「并发起了更新的自查请求」才作废本次结果。
    # 05_submit 下由程序自动再生的正式提交文件变化不算学生改作业 —— 以前它被
    # 一并算进哈希，导致学生什么都没动也会被判「作业在自查期间已更新」。
    answers_changed = current_answer_hash != answer_sha256
    generated_changed = current_hash != binding["content_sha256"]
    if answers_changed or not binding_is_current:
        result.update(
            {
                "passed": False,
                "status": "error",
                "binding_status": "stale",
                "summary": "作业在 AI 自查期间已更新，本次旧结果未应用。",
                "issues": [],
                "warnings": [
                    "检测到学生作答内容变化或更新的自查请求。",
                    f"变化的文件：{changed_hint}",
                ],
                "suggestions": ["请基于当前最新作业重新点击“自查并提交”。"],
                "technical_error": {
                    "code": "stale_review_result",
                    "message": "AI 结果与当前作业版本不匹配。",
                    "retryable": True,
                },
                "retryable": True,
            }
        )
    else:
        result["binding_status"] = "current"
        if generated_changed:
            warnings = result.get("warnings")
            if not isinstance(warnings, list):
                warnings = []
            warnings.append(
                f"自查期间正式提交文件被程序重新生成，已忽略，不影响本次结论：{changed_hint}"
            )
            result["warnings"] = warnings
    return result


def find_review_documents(source_path: Path) -> list[str]:
    return codex_service.find_review_documents(source_path)


def bind_unavailable_attempt(fields: dict[str, str], result: dict[str, Any]) -> dict[str, Any]:
    """BUG-009：给「Codex 不可用」兜底结果补上评审版本绑定。

    正常路径靠 reserve_review_attempt() 拿到 submission_version / content_sha256 /
    attempt_id 三项；兜底路径以前完全跳过这一步，导致生成的评审结果 JSON 里
    submission_version 恒为 0，服务端 submit_review 校验必然拒收。这里补同一套
    版本绑定，保证兜底产物的字段与正常路径完全一致。
    """
    source_text = str(fields.get("source_path") or "").strip()
    if not source_text:
        return result
    source_path = Path(source_text).resolve()
    try:
        content_sha256 = submission_store.review_content_sha256(source_path)
        binding = submission_store.reserve_review_attempt(
            runtime_context.DB_PATH,
            student_id=str(fields.get("student_id") or ""),
            assignment_name=str(fields.get("assignment_name") or ""),
            source_path=str(source_path),
            content_sha256=content_sha256,
            now_text=runtime_utils.now_text(),
        )
    except (OSError, ValueError, sqlite3.Error) as exc:
        # 版本绑定失败不能让「报告已保存」这条兜底链路整条中断；
        # 但必须显式标记出来，避免调用方误以为拿到的是可提交载荷。
        result["binding_status"] = "unavailable"
        result["binding_error"] = f"{type(exc).__name__}: {exc}"
        return result
    result.update(
        {
            "attempt_id": binding["attempt_id"],
            "submission_version": binding["submission_version"],
            "content_sha256": binding["content_sha256"],
            "binding_status": "current",
        }
    )
    return result


def codex_unavailable_submit_allowed() -> bool:
    """是否允许「Codex 不可用」时仍然提交（默认关闭，由配置显式打开）。"""
    try:
        return bool(runtime_context.load_config().allow_submit_when_codex_unavailable)
    except Exception:
        return False


def save_unavailable_report(
    submission_id: str,
    fields: dict[str, str],
    command_status: dict[str, Any],
    *,
    progress_marker: dict[str, Any] | None = None,
    answers: dict[str, str] | None = None,
    summary: str = "",
) -> tuple[dict[str, Any], Path, Path]:
    """生成「Codex 不可用」的结果与上传载荷。

    跳过 AI 自查也要把「学到第几张」和「每题答了什么」带上：这两个字段必须在
    **生成上传 JSON 之前**塞进 result，否则载荷里永远是空的（教师端只能看到一条
    self_check_error，看不到任何作答内容）。
    """
    result = codex_service.unavailable_result(command_status)
    if progress_marker:
        result["progress_marker"] = dict(progress_marker)
    if answers:
        result["answers"] = dict(answers)
    if summary:
        result["summary"] = summary
    fields = dict(fields)
    bind_unavailable_attempt(fields, result)
    report_path = report_store.save_self_check_report(runtime_context.report_context(), submission_id, fields, result)
    fields["submission_version"] = str(int(result.get("submission_version") or 0))
    fields["parent_submission_id"] = last_submitted_submission_id(
        runtime_context.DB_PATH,
        str(fields.get("student_id") or ""),
        str(fields.get("assignment_name") or ""),
        str(fields.get("learning_day_key") or ""),
    )
    markdown_path = Path(fields["learning_md_path"]) if fields.get("learning_md_path") else None
    upload_json_path = report_store.save_review_result_upload_payload(
        runtime_context.report_context(),
        submission_id,
        fields,
        result,
        Path(fields["source_path"]).resolve() if fields.get("source_path") else Path("."),
        markdown_path=markdown_path,
        report_path=report_path,
    )
    return result, report_path, upload_json_path


def save_review_outputs(
    submission_id: str,
    fields: dict[str, str],
    result: dict[str, Any],
    review_path: Path,
) -> dict[str, Any]:
    # 报告目录属于「必然可写」的 user_data，写不进去说明数据目录整体有问题：
    # 这时必须让学生看到**具体路径**，而不是一句 Permission denied。
    try:
        report_path = report_store.save_self_check_report(
            runtime_context.report_context(), submission_id, fields, result
        )
        markdown_path = Path(fields["learning_md_path"]) if fields.get("learning_md_path") else None
        fields = dict(fields)
        fields["submission_version"] = str(int(result.get("submission_version") or 0))
        fields["parent_submission_id"] = last_submitted_submission_id(
            runtime_context.DB_PATH,
            str(fields.get("student_id") or ""),
            str(fields.get("assignment_name") or ""),
            str(fields.get("learning_day_key") or ""),
        )
        upload_json_path = report_store.save_review_result_upload_payload(
            runtime_context.report_context(),
            submission_id,
            fields,
            result,
            review_path,
            markdown_path=markdown_path,
            report_path=report_path,
        )
    except OSError as exc:
        raise write_guard.from_oserror(exc, runtime_context.REPORTS_DIR, what="自查报告") from exc
    return {
        "report_path": report_path,
        "upload_json_path": upload_json_path,
    }


SELF_CHECK_STATUS_TO_SUBMISSION = {
    "passed": "self_check_passed",
    "warning": "self_check_passed",
    "failed": "self_check_failed",
    "error": "self_check_error",
    "needs_manual_review": "self_check_review_needed",
}


def last_submitted_submission_id(db_path: Path, student_id: str, assignment_name: str, learning_day_key: str = "") -> str:
    if not student_id or not assignment_name:
        return ""
    import sqlite3

    try:
        with sqlite3.connect(db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, self_check_json FROM submissions
                WHERE student_id = ? AND TRIM(assignment_name) = ? AND status = 'submitted'
                ORDER BY updated_at DESC, created_at DESC
                """,
                (student_id, assignment_name),
            ).fetchall()
            for row in rows:
                try:
                    payload = json.loads(str(row[1] or "{}"))
                except (TypeError, json.JSONDecodeError):
                    payload = {}
                if not learning_day_key or str(payload.get("learning_day_key") or "") == learning_day_key:
                    return str(row[0])
            return ""
    except sqlite3.Error:
        return ""


def save_local_submission(
    submission_id: str,
    fields: dict[str, str],
    result: dict[str, Any],
    source_path: Path,
    review_path: Path,
    upload_json_path: Path,
) -> tuple[dict[str, Any], bool]:
    # 本地五值（passed/failed/warning/error/needs_manual_review）映射到提交状态：
    # 技术故障（error）与待人工复核（needs_manual_review）不能显示成“自查未通过”。
    if result.get("binding_status") == "stale":
        existing = submission_store.find_duplicate_submission(
            runtime_context.DB_PATH,
            fields["student_id"],
            fields["assignment_name"],
            source_path=str(source_path),
        )
        if existing:
            # 晚到的旧结果只能留在独立报告中，不能覆盖或解锁当前（可能已冻结）记录。
            return existing, True
    status = SELF_CHECK_STATUS_TO_SUBMISSION.get(
        str(result.get("status") or ""),
        "self_check_passed" if result.get("passed") is True else "self_check_failed",
    )
    submission = {
        "id": submission_id,
        "student_name": fields["student_name"],
        "student_id": fields["student_id"],
        "class_name": fields["class_name"],
        "school_name": fields["school_name"],
        "assignment_name": fields["assignment_name"],
        "source_path": str(source_path),
        "zip_path": "",
        "shared_path": "",
        "package_size": 0,
        "package_sha256": "",
        "content_sha256": submission_store.source_content_sha256(review_path),
        "status": status,
        "self_check_json": json.dumps(result, ensure_ascii=False, indent=2),
        "teacher_check_json": "",
        "teacher_note": "",
        "created_at": runtime_utils.now_text(),
        "updated_at": runtime_utils.now_text(),
        "review_upload_json_path": str(upload_json_path),
        "cloud_receipt_json": "",
        "cloud_status": "",
        "cloud_submitted_at": "",
    }
    return submission_store.save_submission_dedup(runtime_context.DB_PATH, submission)


def update_local_submission_with_receipt(submission_id: str, remote_result: dict[str, Any]) -> dict[str, Any] | None:
    receipts = remote_result.get("receipts") if isinstance(remote_result, dict) else None
    receipt = receipts[0] if isinstance(receipts, list) and receipts and isinstance(receipts[0], dict) else None
    if not receipt or not receipt.get("submission_id"):
        return submission_store.get_submission(runtime_context.DB_PATH, submission_id)
    submission_store.update_submission(
        runtime_context.DB_PATH,
        submission_id,
        runtime_utils.now_text,
        status="submitted",
        cloud_receipt_json=json.dumps(receipt, ensure_ascii=False, indent=2),
        cloud_status=str(receipt.get("status") or "received"),
        cloud_submitted_at=str(receipt.get("received_at") or ""),
    )
    return submission_store.get_submission(runtime_context.DB_PATH, submission_id)


def update_local_submission_status(submission_id: str, status: str) -> dict[str, Any] | None:
    """Update the local attempt after the cloud request has a definitive result."""
    submission_store.update_submission(
        runtime_context.DB_PATH,
        submission_id,
        runtime_utils.now_text,
        status=status,
    )
    return submission_store.get_submission(runtime_context.DB_PATH, submission_id)
