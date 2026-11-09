from __future__ import annotations

from pathlib import Path
from typing import Any, Callable


def output_files_from_config(config: dict[str, Any]) -> dict[str, str]:
    output_files = config.get("output_files") if isinstance(config.get("output_files"), dict) else {}
    return {
        "json": str(output_files.get("json") or "student_work.json"),
        "markdown": str(output_files.get("markdown") or "student_work.md"),
    }


def homework_dir_from_config(
    config: dict[str, Any],
    task_dir: Path,
    *,
    safe_filename: Callable[[str], str],
) -> Path:
    dirname = safe_filename(str(config.get("homework_dir") or "homework"))
    return task_dir / (dirname or "homework")


def _attachments_for_field(payload: dict[str, Any], key: str) -> list[dict[str, Any]]:
    attachments = payload.get("attachments") if isinstance(payload.get("attachments"), dict) else {}
    entries = attachments.get(key) if isinstance(attachments, dict) else []
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _attachment_line(entry: dict[str, Any]) -> str:
    file_name = str(entry.get("file_name") or entry.get("saved_name") or "未命名附件")
    saved_path = str(entry.get("saved_path") or "")
    size = entry.get("size")
    try:
        size_text = f"，{int(size)} bytes" if int(size or 0) > 0 else ""
    except Exception:
        size_text = ""
    return f"- {file_name}（{saved_path}{size_text}）" if saved_path else f"- {file_name}{size_text}"


def homework_markdown(
    item: dict[str, Any],
    payload: dict[str, Any],
    fields: list[dict[str, str]],
    *,
    task_requirements: dict[str, Any] | None = None,
    format_requirements: Callable[[dict[str, Any], int], str],
    now_text: Callable[[], str],
) -> str:
    lines = [
        f"# {item.get('title') or '视频作业'}",
        "",
        f"- 视频编号：V{int(item.get('video_number') or item.get('index') or 0):03d}",
        f"- 所属天数：{item.get('day_label') or ''}",
        f"- 视频链接：{item.get('url') or ''}",
        f"- 保存时间：{payload.get('updated_at') or now_text()}",
        "",
    ]
    if task_requirements:
        requirement_text = format_requirements(task_requirements, 20)
        if requirement_text:
            lines.extend(["## 任务要求", "", requirement_text, ""])
    for field in fields:
        key = str(field.get("key") or "")
        label = str(field.get("label") or key)
        value = str(payload.get(key) or "").strip()
        lines.extend([f"## {label}", "", value or "未填写", ""])
        attachments = _attachments_for_field(payload, key)
        if attachments:
            lines.extend(["附件：", ""])
            lines.extend(_attachment_line(entry) for entry in attachments)
            lines.append("")
    return "\n".join(lines).strip() + "\n"
