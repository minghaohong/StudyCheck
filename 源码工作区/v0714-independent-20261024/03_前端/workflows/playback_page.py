from __future__ import annotations

import html
import json
import urllib.parse
from pathlib import Path
from typing import Any

from learning import homework_field_scope, progress_store
from storage import path_context, runtime_utils
from workflows import course_view, learning_progress, runtime_context


def build_page_context(token: str, record: dict[str, Any]) -> dict[str, Any]:
    markdown_path = Path(str(record["markdown_path"]))
    if not markdown_path.is_file():
        # G1（P11）第三个 choke point：播放页把记录里的 markdown_path
        # 原样传给 load_task_config / homework_output_files；旧用户目录
        # 路径会让 progress_store._load_task_config（作业保存链路的自愈
        # 加载器）按旧路径算摘要、文件不存在必然 FileNotFoundError。
        # 入口处用同一口径 locate_markdown 归一化一次，后面三处调用
        # （load_video_homework、get_learning_course、load_task_config、
        # homework_output_files）就都拿到真实路径；找不到时保持原路径。
        # 不改 _load_task_config 本身：它是作业保存链路的自愈加载器，
        # 改它影响面比入口归一化大。
        markdown_path = path_context.locate_markdown(markdown_path)
    video_id = str(record["video_id"])
    try:
        existing_homework = learning_progress.load_video_homework(markdown_path, video_id)
    except Exception:
        existing_homework = {}
    try:
        course = course_view.get_learning_course(markdown_path, sync=False)
        current_item = next((entry for entry in course.get("items", []) if entry.get("id") == video_id), {})
    except Exception:
        current_item = {}
    watch_summary = progress_store.watch_summary(current_item)
    task_config = runtime_context.load_task_config(markdown_path)
    output_files = progress_store.homework_output_files(markdown_path)
    homework_dir_name = str(task_config.get("homework_dir") or "homework")
    homework_fields = []
    question_jump_buttons = []
    attachments = existing_homework.get("attachments") if isinstance(existing_homework.get("attachments"), dict) else {}
    item_fields = homework_field_scope.fields_for_video(progress_store.homework_fields(markdown_path), str(current_item.get("url") or ""))
    for index, field in enumerate(item_fields, start=1):
        key = str(field.get("key") or "")
        label = str(field.get("label") or key)
        field_id = f"field_{html.escape(key)}"
        upload_id = f"upload_{html.escape(key)}"
        value = html.escape(str(existing_homework.get(key) or ""))
        field_attachments = attachments.get(key) if isinstance(attachments, dict) else []
        if not isinstance(field_attachments, list):
            field_attachments = []
        attachment_rows = []
        for entry in field_attachments:
            if not isinstance(entry, dict):
                continue
            file_name = html.escape(str(entry.get("file_name") or entry.get("saved_name") or "未命名附件"))
            saved_path = html.escape(str(entry.get("saved_path") or ""), quote=True)
            size = int(entry.get("size") or 0) if str(entry.get("size") or "").isdigit() else 0
            size_text = f" · {size} bytes" if size > 0 else ""
            attachment_rows.append(
                f'<li class="attachment-item" data-saved-path="{saved_path}">'
                f'<span>{file_name}{html.escape(size_text)}</span>'
                f'<button class="attachment-delete" type="button" data-field-key="{html.escape(key, quote=True)}" data-saved-path="{saved_path}">删除</button>'
                f'</li>'
            )
        attachment_list = "\n".join(attachment_rows)
        question_jump_buttons.append(
            f'<button class="jump-chip" type="button" data-target="{field_id}">题 {index}</button>'
        )
        homework_fields.append(
            f'<section class="question-item">'
            f'<label for="{field_id}"><span class="question-index">题 {index}</span><span class="question-title">{html.escape(label)}</span></label>'
            f'<textarea id="{field_id}" name="{html.escape(key, quote=True)}" data-key="{html.escape(key, quote=True)}" rows="5">{value}</textarea>'
            f'<div class="attachment-box" data-field-key="{html.escape(key, quote=True)}">'
            f'<div class="attachment-head">'
            f'<span>照片 / 文件</span>'
            f'<label class="attachment-button" for="{upload_id}">选择附件</label>'
            f'<input id="{upload_id}" class="attachment-input" type="file" data-field-key="{html.escape(key, quote=True)}" multiple>'
            f'</div>'
            f'<ul class="attachment-list" data-field-key="{html.escape(key, quote=True)}">{attachment_list}</ul>'
            f'<p class="attachment-status" data-field-key="{html.escape(key, quote=True)}"></p>'
            f'</div>'
            f'</section>'
        )
    draft_seed = f"{record.get('markdown_path', '')}|{record.get('video_id', '')}"
    has_homework_fields = bool(homework_fields)
    return {
        "title": html.escape(str(record.get("title") or "学习视频")),
        # 播放页的「重试 / 系统播放器 / 复制诊断」都要带上这条视频的 id。
        # 用 JSON 编码而不是裸插，避免 id 里的引号破坏 script。
        "item_id_json": json.dumps(video_id),
        "video_url": f"/video?token={urllib.parse.quote(token)}",
        "complete_url": f"/complete?token={urllib.parse.quote(token)}",
        "progress_url": f"/progress?token={urllib.parse.quote(token)}",
        "homework_save_url": f"/homework-save?token={urllib.parse.quote(token)}",
        "attachment_upload_url": f"/attachment-upload?token={urllib.parse.quote(token)}",
        "attachment_delete_url": f"/attachment-delete?token={urllib.parse.quote(token)}",
        "resubmit_request_url": f"/resubmit-request?token={urllib.parse.quote(token)}",
        "resubmit_status_url": f"/resubmit-status?token={urllib.parse.quote(token)}",
        "resubmit_activate_url": f"/resubmit-activate?token={urllib.parse.quote(token)}",
        "output_hint": html.escape(f"{homework_dir_name}/{output_files['json']} 和 {output_files['markdown']}"),
        "homework_fields_html": "\n".join(homework_fields) if has_homework_fields else (
            '<section class="homework-empty" role="status">'
            '<strong>本视频没有书面作业</strong>'
            '<span>完成视频学习后即可继续，无需保存空作业或进入自查。</span>'
            '</section>'
        ),
        "question_jump_html": "\n".join(question_jump_buttons) if question_jump_buttons else '<span class="jump-empty">暂无可填写题目</span>',
        "homework_tools_attrs": "" if has_homework_fields else 'hidden aria-hidden="true"',
        "homework_hint": (
            "草稿会自动保存；需要交照片或文件时，在对应题目下方选择附件，单个文件不要超过 20MB。"
            if has_homework_fields
            else "本视频未设置书面题目，不需要填写、保存或自查。"
        ),
        "has_homework_fields": json.dumps(has_homework_fields),
        "draft_key": f"studycheck-draft-{runtime_utils.short_hash(draft_seed)}",
        "session_id": html.escape(str(record.get("session_id") or "")),
        "initial_watched_seconds": json.dumps(max(0.0, float(watch_summary.get("effective_watch_seconds") or 0))),
        "initial_last_position_seconds": json.dumps(max(0.0, float(watch_summary.get("last_position_seconds") or 0))),
        "initial_completed": json.dumps(bool(current_item.get("completed"))),
        "online_mode": json.dumps(bool(record.get("online_mode"))),
        # D4：本地无可用文件时页面只提示「先拉取视频」，不显示外部链接/在线播放。
        "needs_download": json.dumps(bool(record.get("needs_download"))),
        # P1（2026-11-29 播放卡顿修复）：本地文件缺失的显性标记。解析出在线流
        # 后 needs_download 会变 False，但这个标记一直保留，播放页据此在在线
        # 播放时仍提示「先下载」，而不是静默回退到在线流。
        "local_file_missing": json.dumps(bool(record.get("local_file_missing"))),
        "online_url": json.dumps(str(record.get("source_url") or record.get("url") or "")),
        "learning_session_expires_at": json.dumps(record.get("learning_session_expires_at")),
        "learning_session_duration_seconds": json.dumps(record.get("learning_session_duration_seconds") or 0),
        "declared_video_duration_seconds": json.dumps(int(record.get("declared_video_duration_seconds") or 0)),
    }
