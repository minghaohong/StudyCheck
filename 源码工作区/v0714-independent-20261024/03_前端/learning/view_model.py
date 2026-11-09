from __future__ import annotations

import urllib.parse
from typing import Any

from learning import progress_store
from services import video_service


def source_label(item: dict[str, Any]) -> str:
    if item.get("no_video"):
        return "无需下载"
    if video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason")):
        return "此链接找不到视频"
    if item.get("files"):
        return f"本地视频（{len(item.get('files') or [])}）"
    if video_service.is_douyin_url(str(item.get("url", ""))):
        return "在线视频（抖音）"
    host = urllib.parse.urlparse(str(item.get("url", ""))).netloc
    return host or "链接"


def format_seconds(value: Any) -> str:
    try:
        seconds = int(float(value or 0))
    except (TypeError, ValueError):
        seconds = 0
    if seconds <= 0:
        return "0秒"
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}小时{minutes:02d}分{secs:02d}秒"
    if minutes:
        return f"{minutes}分{secs:02d}秒"
    return f"{secs}秒"


def format_ratio(value: Any) -> str:
    try:
        ratio = float(value or 0)
    except (TypeError, ValueError):
        ratio = 0.0
    return f"{max(0.0, min(ratio, 1.0)) * 100:.0f}%"


def homework_status_text(item: dict[str, Any] | None) -> str:
    return progress_store.homework_status_text(item)


def evidence_summary_text(item: dict[str, Any] | None) -> str:
    if not item:
        return "学习证据：请选择一个视频"
    if video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason")):
        return "学习证据：此链接找不到视频，视频可能已删除、下架或链接不是具体作品页。请更换可正常打开的作品链接后重新解析。"
    if item.get("no_video"):
        return f"学习证据：本任务无需视频 / 作业 {homework_status_text(item)}"
    summary = progress_store.watch_summary(item)
    effective = float(summary.get("effective_watch_seconds") or 0)
    has_local_video = bool(item.get("files"))
    has_local_assets = bool(item.get("asset_files"))
    homework_text = homework_status_text(item)
    if not has_local_video and has_local_assets:
        return f"学习证据：本地资料已保存 / 作业 {homework_text}"
    if not has_local_video and not item.get("completed"):
        if video_service.is_douyin_url(str(item.get("url") or "")):
            return f"学习证据：在线观看未开始 / 作业 {homework_text}"
        return f"学习证据：未下载到本地 / 作业 {homework_text}"
    if effective <= 0 and not item.get("completed"):
        return f"学习证据：未开始观看 / 作业 {homework_text}"
    return (
        "学习证据："
        f"有效观看 {format_seconds(effective)} / "
        f"观看比例 {format_ratio(summary.get('effective_watch_ratio'))} / "
        f"最大进度 {format_ratio(summary.get('max_position_ratio'))} / "
        f"最近记录 {summary.get('last_event_at') or '暂无'} / "
        f"作业 {homework_text}"
    )
