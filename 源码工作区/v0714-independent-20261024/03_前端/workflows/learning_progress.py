from __future__ import annotations

from pathlib import Path
from typing import Any

from learning import progress_store
from workflows import course_view


def repair_course_structure(markdown_path: Path) -> None:
    course_view.get_learning_course(markdown_path, sync=True)


def load_video_homework(markdown_path: Path, video_id: str) -> dict[str, Any]:
    return progress_store.load_video_homework(markdown_path, video_id, repair_callback=repair_course_structure)


def save_video_homework(markdown_path: Path, video_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return progress_store.save_video_homework(markdown_path, video_id, payload, repair_callback=repair_course_structure)


def upload_homework_attachment(
    markdown_path: Path,
    video_id: str,
    field_key: str,
    file_name: str,
    content: bytes,
    content_type: str = "",
) -> dict[str, Any]:
    return progress_store.upload_homework_attachment(
        markdown_path,
        video_id,
        field_key,
        file_name,
        content,
        content_type=content_type,
        repair_callback=repair_course_structure,
    )


def delete_homework_attachment(markdown_path: Path, video_id: str, field_key: str, saved_path: str) -> dict[str, Any]:
    return progress_store.delete_homework_attachment(
        markdown_path,
        video_id,
        field_key,
        saved_path,
        repair_callback=repair_course_structure,
    )


def record_video_watch(markdown_path: Path, video_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return progress_store.record_video_watch(markdown_path, video_id, payload, repair_callback=repair_course_structure)


def set_video_completed(markdown_path: Path, video_id: str, completed: bool) -> dict[str, Any]:
    return progress_store.set_video_completed(markdown_path, video_id, completed, repair_callback=repair_course_structure)
