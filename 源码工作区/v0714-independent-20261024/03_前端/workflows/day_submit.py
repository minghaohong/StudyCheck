from __future__ import annotations

from pathlib import Path
from typing import Any

from learning import day_submit_store


def regenerate_day_submission(markdown_path: Path, day_key: str, video_id: str = "", video_ids: list[str] | None = None) -> dict[str, Any]:
    """Regenerate the formal day submission from current saved homework answers."""
    return day_submit_store.regenerate_day_submission(markdown_path, day_key, video_id, video_ids)


def mark_day_self_check_passed(markdown_path: Path, day_key: str, video_ids: list[str] | None = None, submission_id: str = "") -> list[str]:
    """Record which cards passed this self-check, so unchanged ones are skipped next time.

    这个转发曾经漏掉：`web_desktop.actions.run_self_check` 一直调用
    `workflows.day_submit.mark_day_self_check_passed`，但本模块只导出了
    `regenerate_day_submission`，于是每次都抛 AttributeError，被调用处
    `except Exception: pass` 吞掉 —— 逐卡「已自查」记录从来没写成功过：
    界面永远显示未自查，下次提交会把没改过的卡全部重判一遍。
    """
    return day_submit_store.mark_day_self_check_passed(markdown_path, day_key, video_ids, submission_id)


def submission_extras(
    markdown_path: Path,
    day_key: str,
    video_ids: list[str] | None = None,
) -> dict[str, Any]:
    """桌面端提交用：现场算进度标记与逐卡答案（口径与网页端一致）。"""
    return day_submit_store.submission_extras(markdown_path, day_key, video_ids)


def remember_progress_marker(markdown_path: Path, marker: dict[str, Any]) -> bool:
    """记住这次上传的最新卡位置，供云端与教师端核对综合进度。"""
    return day_submit_store.remember_progress_marker(markdown_path, marker)
