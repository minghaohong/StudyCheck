from __future__ import annotations

import json
import re
import shutil
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Any

from learning import video_items
from services import video_service
from storage import path_context
from workflows import course_view, download_video


DOWNLOAD_PROGRESS_DOWNLOAD_START = 24
DOWNLOAD_PROGRESS_DOWNLOAD_END = 94


def _format_download_issue_summary(result: dict[str, Any]) -> str:
    result_items = list(result.get("results") or [])
    unavailable_lines: list[str] = []
    failed_lines: list[str] = []
    for position, item in enumerate(result_items, start=1):
        if not isinstance(item, dict):
            continue
        number = int(item.get("video_number") or position)
        url = str(item.get("url") or "未提供链接")
        if str(item.get("failure_reason") or "") == "temporary_network_error":
            reason = str(item.get("error") or "网络不稳定，视频下载失败。")
        else:
            reason = str(item.get("detail") or item.get("error") or "未返回具体原因")
        if item.get("inactive"):
            unavailable_lines.append(f"{number}. 视频 {number}\n   链接：{url}\n   原因：{reason}\n   处理：已跳过，不影响后续视频。")
        elif not item.get("ok"):
            suggestion = str(item.get("suggestion") or "请检查网络或登录状态后重试。")
            failed_lines.append(f"{number}. 视频 {number}\n   链接：{url}\n   原因：{reason}\n   建议：{suggestion}")

    sections = [str(result.get("summary") or "视频处理完成。").strip()]
    if unavailable_lines:
        sections.append("失效视频：\n" + "\n\n".join(unavailable_lines))
    if failed_lines:
        sections.append("下载失败视频：\n" + "\n\n".join(failed_lines))
    return "\n\n".join(section for section in sections if section)


def _clear_transient_download_issue_records(result: dict[str, Any]) -> None:
    unavailable_items = result.get("unavailable_items")
    if isinstance(unavailable_items, list):
        unavailable_items.clear()


def _douyin_capture_ui_log(message: str) -> None:
    try:
        path_context.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with (path_context.LOGS_DIR / "douyin_cookie_capture_ui.log").open("a", encoding="utf-8") as file:
            file.write(f"[{timestamp}] {message}\n")
    except Exception:
        pass


def _progress_message_percent(message: str, current_percent: int = 0) -> tuple[int | None, str]:
    text = str(message or "").strip().replace("\n", " ")
    if not text:
        return None, ""

    index_match = re.search(r"\[(\d+)/(\d+)\]", text)
    if not index_match:
        return None, text
    index = max(1, int(index_match.group(1)))
    total = max(1, int(index_match.group(2)))
    item_span = (DOWNLOAD_PROGRESS_DOWNLOAD_END - DOWNLOAD_PROGRESS_DOWNLOAD_START) / total
    item_base = DOWNLOAD_PROGRESS_DOWNLOAD_START + (index - 1) * item_span
    item_fraction = 0.05

    if "本地已存在" in text or "已保存：" in text or "已跳过：" in text:
        item_fraction = 1.0
    elif "下载完成" in text or "正在整理文件" in text:
        item_fraction = 0.92
    elif "下载失败：" in text:
        item_fraction = 0.9
    elif "正在解析抖音真实视频地址" in text:
        item_fraction = 0.16
    elif "正在检查抖音登录状态" in text:
        item_fraction = 0.3
    elif "正在下载抖音视频" in text:
        item_fraction = 0.42
    elif "开始下载" in text:
        item_fraction = 0.08

    percent_match = re.search(r"下载中[：:，, ]+(\d+(?:\.\d+)?)%", text)
    if percent_match:
        download_percent = max(0.0, min(100.0, float(percent_match.group(1))))
        item_fraction = 0.42 + 0.48 * (download_percent / 100.0)

    percent = int(item_base + item_span * item_fraction)
    return max(current_percent, min(99, percent)), text


def _compact_download_progress_detail(detail: str, max_chars: int = 16) -> str:
    text = str(detail or "").strip().replace("\n", " ")
    text = re.sub(r"^\[\d+/\d+\]\s*", "", text)
    text = re.sub(r"https?://\S+", "视频链接", text)
    if "正在解析抖音真实视频地址" in text:
        text = "正在解析抖音视频地址"
    elif "正在检查抖音登录状态" in text:
        text = "正在检查抖音登录状态"
    elif "正在下载抖音视频" in text:
        text = "正在下载抖音视频"
    elif "下载中" in text:
        text = "正在下载视频"
    elif "已保存：" in text:
        text = "已保存视频"
    elif "本地已存在" in text:
        text = "本地已有视频"
    elif "已跳过：" in text:
        text = "已跳过不可下载链接"
    elif "下载失败：" in text:
        text = "下载失败，正在判断原因"
    elif "正在整理文件" in text:
        text = "正在整理视频文件"
    elif "下载完成" in text:
        text = "当前视频下载完成"
    elif "开始下载" in text:
        text = "开始下载视频"
    text = re.sub(r"\s+", " ", text).strip(" ：:")
    if len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."
    return text


class DownloadController:
    """Owns video download/delete UI flow for the desktop app."""

    DOWNLOAD_MONITOR_EXCLUDED_NAMES = {
        "download_log.txt",
        "video_index.json",
        "task.json",
        "watch_log.json",
        "video_notes.md",
        "learning_task_config.json",
        "review_requirements.md",
    }
    DOWNLOAD_MONITOR_EXCLUDED_DIRS = {"homework", "05_submit"}

    def __init__(self, app: tk.Misc) -> None:
        self.app = app

    def _apply_download_progress(self, percent: int, detail: str) -> None:
        app = self.app
        percent = max(0, min(100, int(percent)))
        if getattr(app, "learning_progress", None) is not None:
            app.learning_progress["value"] = percent
        detail = _compact_download_progress_detail(detail)
        text = f"{percent}% {detail}" if detail else f"{percent}%"
        if getattr(app, "learning_progress_text", None) is not None:
            app.learning_progress_text.set(text)

    def _set_download_progress(self, context: dict[str, Any], percent: int, detail: str, *, allow_decrease: bool = False) -> None:
        current = int(context.get("download_flow_percent") or 0)
        value = max(0, min(100, int(percent)))
        if not allow_decrease:
            value = max(current, value)
        context["download_flow_percent"] = value
        context["download_flow_detail"] = detail
        self.app.task_runner.call_soon(self._apply_download_progress, value, detail)

    def _bump_download_progress(self, context: dict[str, Any], cap: int, detail: str) -> None:
        current = int(context.get("download_flow_percent") or 0)
        if current < cap:
            self._set_download_progress(context, current + 1, detail)
        elif detail:
            self._set_download_progress(context, current, detail)

    def _update_download_progress_from_message(self, context: dict[str, Any], message: str) -> None:
        current = int(context.get("download_flow_percent") or 0)
        percent, detail = _progress_message_percent(message, current)
        if percent is not None:
            self._set_download_progress(context, percent, detail)

    def _refresh_download_ui_state(self) -> None:
        refresh = getattr(self.app, "_refresh_learning_action_buttons", None)
        if callable(refresh):
            self.app.task_runner.call_soon(refresh)

    def delete_after_submit(self, markdown_path_text: str, day_key: str) -> dict[str, Any] | None:
        app = self.app
        if not markdown_path_text:
            app._append_user_log("已勾选提交后删除本地作业数据，但当前没有选择学习任务 md，跳过清理。")
            return None
        markdown_path = Path(markdown_path_text)
        try:
            result = download_video.delete_learning_course_videos(markdown_path, day_key=day_key)
            app._append_log("提交成功后本地作业数据清理结果：\n" + json.dumps(result, ensure_ascii=False, indent=2))
            message = str(result.get("summary") or result.get("error") or "本地作业数据清理完成。")
            if not result.get("ok") and result.get("error"):
                message = f"本地作业数据清理失败：{result['error']}"
            app._append_user_log(message)
            if result.get("ok"):
                app.task_runner.call_soon(app.schedule_learning_video_list_refresh, sync=False)
            summary = message
            app.task_runner.set_var(app.video_download_status, summary)
            return result
        except Exception as exc:
            app._append_user_log(f"提交成功后本地作业数据清理失败：{exc}")
            app._append_log(f"提交成功后本地作业数据清理失败：{exc}")
            return {"ok": False, "error": str(exc)}

    def start_video_download(
        self,
        *,
        day_key: str | None = None,
        scope_label: str | None = None,
        auto: bool = False,
    ) -> None:
        app = self.app
        if getattr(app, "video_download_requires_restart", False):
            if not auto:
                messagebox.showwarning(
                    "请重新打开软件",
                    "上一次视频下载长时间没有进展。\n\n请关闭软件后重新打开，读取解析结果后点击“下载视频”重试。",
                )
            return
        if app.video_download_running:
            if not auto:
                messagebox.showinfo("正在下载", "学习视频正在下载中，请稍等。")
            return
        md_path = app.learning_md_path.get().strip()
        if not md_path:
            if not auto:
                messagebox.showwarning("未选择 md", "请先选择老师给的学习任务 md 文件。")
            return
        path = Path(md_path)
        try:
            download_video.validate_markdown_for_download(path)
        except FileNotFoundError:
            if not auto:
                messagebox.showwarning("文件不存在", f"md 文件不存在：\n{path}")
            return
        except Exception as exc:
            if not auto:
                app._append_log(f"学习任务文件格式不对：{exc}")
                messagebox.showwarning("文件格式不对", "请选择老师发的 .md 学习任务文件。")
            return
        day_key = day_key or app._current_learning_day_key()
        scope_label = scope_label or app._current_learning_day_label()
        cookie_mode = app._current_video_cookie_value()
        cookie_label = app.video_cookie_mode.get()
        cookies_file = app._current_video_cookies_file()
        try:
            download_video.validate_cookie_file(cookie_mode, cookies_file)
        except FileNotFoundError:
            if not auto:
                messagebox.showwarning("登录信息文件不存在", f"文件不存在：\n{cookies_file}")
            return
        except Exception as exc:
            if not auto:
                app._append_log(f"登录信息文件不可用：{exc}")
                messagebox.showwarning("未选择登录信息文件", "请先选择从浏览器导出的登录信息文件。")
            return
        app.task_runner.set_attr(app, "video_download_running", True)
        self._refresh_download_ui_state()
        context = {
            "path": path,
            "day_key": day_key,
            "scope_label": scope_label,
            "cookie_mode": cookie_mode,
            "cookie_label": cookie_label,
            "cookies_file": cookies_file,
            "storage_dir": app.learning_storage_dir.get().strip(),
            "auto": auto,
            "cookie_capture_attempted": False,
            "bilibili_cookie_retry_attempted": False,
            "download_flow_percent": 0,
        }
        self._set_download_progress(context, 2, "正在进行下载前自检...", allow_decrease=True)
        app.task_runner.set_var(app.video_download_status, f"正在进行下载前自检：{scope_label}...")
        app._set_busy("正在检查视频下载条件...")
        app.task_runner.run_thread(self._preflight_worker, context)

    def _preflight_worker(self, context: dict[str, Any]) -> None:
        app = self.app
        result = download_video.preflight(context, app._append_log)
        app.task_runner.call_soon(self._finish_preflight, result)

    def _finish_preflight(self, result: dict[str, Any]) -> None:
        app = self.app
        context = result.get("context") if isinstance(result.get("context"), dict) else {}
        if not app.video_download_running:
            return
        app.refresh_learning_storage_text()
        self._set_download_progress(context, 8, "正在检查保存位置和视频链接...")
        if not result.get("ok"):
            app.task_runner.set_attr(app, "video_download_running", False)
            self._refresh_download_ui_state()
            app._set_busy("就绪")
            self._set_download_progress(context, 100, "保存位置不可用，下载已停止")
            app.task_runner.set_var(app.video_download_status, "保存位置不可用，请检查软件所在磁盘")
            app._show_warning(
                "保存位置不可用",
                f"无法读取当前保存位置的磁盘空间：\n{context.get('storage_dir') or app.learning_storage_dir.get()}\n\n"
                "请把整个软件文件夹移动到有写入权限、剩余空间足够的磁盘后重试。",
            )
            return
        storage_info = result.get("storage_info") if isinstance(result.get("storage_info"), dict) else {}
        free_bytes = int(storage_info.get("free_bytes") or 0)
        if free_bytes < 500 * 1024 * 1024:
            app.task_runner.set_attr(app, "video_download_running", False)
            self._refresh_download_ui_state()
            app._set_busy("就绪")
            self._set_download_progress(context, 100, "磁盘空间不足，下载已停止")
            app.task_runner.set_var(app.video_download_status, "磁盘空间不足，请移动软件文件夹")
            app._show_warning(
                "磁盘空间不足",
                f"当前保存位置剩余空间只有 {storage_info.get('free_text', '未知')}，低于 500 MB。\n\n"
                "为避免下载一半失败，请把整个软件文件夹移动到空间更大的磁盘后重试。",
            )
            return
        if free_bytes < 2 * 1024 * 1024 * 1024:
            confirmed = messagebox.askyesno(
                "磁盘空间偏低",
                f"当前保存位置剩余空间为 {storage_info.get('free_text', '未知')}。\n\n"
                "多个视频同时下载时可能失败。是否继续下载？\n\n"
                "选择“否”后，可以把整个软件文件夹移动到空间更大的磁盘。",
            )
            if not confirmed:
                app.task_runner.set_attr(app, "video_download_running", False)
                self._refresh_download_ui_state()
                app._set_busy("就绪")
                self._set_download_progress(context, 100, "已取消下载")
                app.task_runner.set_var(app.video_download_status, "已取消下载")
                return
        process_names = tuple(result.get("process_names") or ())
        running_count = int(result.get("running_count") or 0)
        if process_names and running_count > 0:
            process_name_set = {str(name).lower() for name in process_names}
            if "msedge.exe" in process_name_set and "chrome.exe" in process_name_set:
                browser_label = "Edge/Chrome"
            elif "msedge.exe" in process_name_set:
                browser_label = "Edge"
            elif "chrome.exe" in process_name_set:
                browser_label = "Chrome"
            else:
                browser_label = "浏览器"
            confirmed = messagebox.askyesno(
                f"{browser_label} 仍在运行",
                f"检测到 {running_count} 个 {browser_label} 进程仍在运行。\n\n"
                "这会导致视频平台登录信息读取失败。\n\n"
                f"是否让软件自动关闭 {browser_label} 后重新读取登录信息？",
            )
            if not confirmed:
                app.task_runner.set_attr(app, "video_download_running", False)
                self._refresh_download_ui_state()
                app._set_busy("就绪")
                self._set_download_progress(context, 100, "已取消下载")
                app.task_runner.set_var(app.video_download_status, "已取消下载")
                app._append_user_log(f"已取消下载：未关闭 {browser_label}。")
                app._append_log(f"用户取消关闭 {browser_label}，本次未开始拉取视频。")
                return
            self._set_download_progress(context, 12, f"正在关闭 {browser_label} 后重新读取登录信息...")
            app.task_runner.set_var(app.video_download_status, f"正在关闭 {browser_label} 后重新读取登录信息...")
            app._append_user_log(f"正在关闭 {browser_label} 后重新读取登录信息。")
            app._append_log(f"准备自动关闭 {browser_label} 后重新读取登录信息。")
            app.task_runner.run_thread(self._browser_close_worker, context, process_names, browser_label)
            return
        if int(result.get("douyin_link_count") or 0) > 0 and not result.get("douyin_cookie_ok"):
            missing = ", ".join(str(item) for item in result.get("douyin_cookie_missing") or [])
            source = str(result.get("douyin_cookie_source") or "")
            errors = "\n".join(str(item) for item in result.get("douyin_cookie_errors") or [])
            context["force_cookie_capture"] = bool(result.get("force_cookie_capture") or result.get("douyin_cookie_live_ok") is False)
            _douyin_capture_ui_log(
                "preflight_needs_cookie "
                f"missing={missing!r} source={source!r} errors={errors!r} "
                f"video_download_running={getattr(self.app, 'video_download_running', None)!r}"
            )
            if result.get("douyin_cookie_not_refreshable"):
                # 网络或单个链接问题不应阻止其他平台下载，也不应触发重新登录。
                context["force_cookie_capture"] = False
                app._append_user_log("抖音暂时无法连接，将逐个处理视频并在结束后汇总失败原因；调整网络后可点击“下载视频”重试。")
                self._begin_download(context)
                return
            if context.get("cookie_capture_attempted"):
                app.task_runner.set_attr(app, "video_download_running", False)
                self._refresh_download_ui_state()
                app._set_busy("就绪")
                self._set_download_progress(context, 100, "抖音登录状态仍不可用")
                app.task_runner.set_var(app.video_download_status, "抖音登录状态仍不可用，视频未下载完成")
                reason = errors or (f"缺少登录状态：{missing}" if missing else "刷新后仍无法获取抖音视频详情。")
                app._append_user_log(f"抖音登录状态刷新后仍不可用：{reason}")
                app._show_warning(
                    "抖音登录状态仍不可用",
                    f"软件已经尝试重新获取抖音登录状态，但刷新后仍未通过下载前校验。\n\n原因：{reason}\n\n"
                    "建议：确认弹出的 Edge 窗口里能正常打开并播放这个抖音视频；如果仍失败，请换网络或让老师提供 B 站替代链接。",
                )
                return
            context["retry_after_cookie_capture"] = True
            if context["force_cookie_capture"]:
                messagebox.showinfo(
                    "需要刷新抖音登录状态",
                    "本次任务包含抖音视频，软件已读取到登录信息，但校验发现它无法获取视频详情，可能已经过期。\n\n"
                    "点击确定后，软件会打开一个专用的 Edge 抖音窗口。\n\n"
                    "请在弹出的窗口中确认已登录抖音，软件读取到新的登录状态后会自动继续下载。",
                )
            else:
                messagebox.showinfo(
                    "需要抖音登录信息",
                    "本次任务包含抖音视频，但没有读取到可用的抖音登录信息。\n\n"
                    "点击确定后，软件会打开一个专用的 Edge 抖音窗口。\n\n"
                    "请在弹出的窗口中确认已登录抖音，软件读取到登录状态后会自动继续下载。",
                )
            self._start_cookie_capture_then_retry(context, result)
            return
        self._begin_download(context)

    def _browser_close_worker(self, context: dict[str, Any], process_names: tuple[str, ...], browser_label: str) -> None:
        app = self.app
        result = download_video.close_browser_then_check(context, process_names, browser_label, app._append_log)
        app.task_runner.call_soon(self._finish_browser_close, result)

    def _finish_browser_close(self, result: dict[str, Any]) -> None:
        app = self.app
        context = result.get("context") if isinstance(result.get("context"), dict) else {}
        browser_label = str(result.get("browser_label") or "浏览器")
        if not app.video_download_running:
            return
        if not result.get("ok"):
            app.task_runner.set_attr(app, "video_download_running", False)
            self._refresh_download_ui_state()
            app._set_busy("就绪")
            self._set_download_progress(context, 100, "浏览器未关闭，下载已停止")
            app.task_runner.set_var(app.video_download_status, "浏览器未关闭，已取消下载")
            error_text = str(result.get("error") or "未知错误")
            app._append_user_log(f"自动关闭 {browser_label} 失败，请手动关闭后重试。")
            app._append_log(f"自动关闭 {browser_label} 失败：{error_text}")
            app._show_warning("浏览器未关闭", f"自动关闭 {browser_label} 失败，请手动关闭后重试。")
            return
        remaining = int(result.get("remaining") or 0)
        if remaining > 0:
            app._append_user_log(f"{browser_label} 仍在运行，登录信息读取可能失败。")
            app._append_log(f"{browser_label} 自动关闭后仍检测到 {remaining} 个进程，cookies 读取可能仍会失败。")
        else:
            app._append_user_log(f"已关闭 {browser_label}，继续拉取视频。")
            app._append_log(f"已自动关闭 {browser_label} 进程，继续读取浏览器 cookies。")
        self._set_download_progress(context, 14, "正在重新检查登录信息...")
        app.task_runner.run_thread(self._preflight_worker, context)

    def _begin_download(self, context: dict[str, Any]) -> None:
        app = self.app
        path = Path(str(context["path"]))
        day_key = str(context.get("day_key") or video_items.LEARNING_ALL_DAYS_KEY)
        scope_label = str(context.get("scope_label") or app._current_learning_day_label())
        cookie_mode = str(context.get("cookie_mode") or "")
        video_cookie_mode = getattr(app, "video_cookie_mode", None)
        cookie_label = str(
            context.get("cookie_label")
            or (video_cookie_mode.get() if video_cookie_mode is not None else "")
            or "自动下载"
        )
        cookies_file = str(context.get("cookies_file") or "")
        app.video_download_requires_restart = False
        self._set_download_progress(context, 20, f"正在开始下载{scope_label}...")
        app.task_runner.set_var(app.video_download_status, f"正在解析并下载{scope_label}...")
        app._set_busy("正在拉取学习视频...")
        app._append_user_log(f"开始拉取学习视频。范围：{scope_label}。")
        app._append_log(f"开始拉取学习视频：{path}\n范围：{scope_label}\n下载方式：{cookie_label}")
        if cookie_mode == "file":
            app._append_log(f"本次使用 cookies.txt 文件，不读取 Edge/Chrome 数据库：{cookies_file}")
        elif cookie_mode:
            app._append_log("浏览器 cookies 不会弹出登录窗口；软件只会读取已经登录过的浏览器 cookies。若读取失败，请先登录对应视频平台网页并关闭浏览器后重试。")
        now = time.time()
        context["download_started_at"] = now
        context["download_last_progress_at"] = now
        context["download_last_activity_at"] = now
        context["download_last_message"] = f"正在解析并下载{scope_label}..."
        context["download_last_heartbeat_log_at"] = 0.0
        monitor_root = self._download_monitor_root(path)
        context["download_monitor_root"] = str(monitor_root)
        context["download_last_fs_progress_at"] = now
        context["download_last_fs_snapshot"] = self._snapshot_download_tree(monitor_root)
        context["download_diagnostics_checked"] = False
        context["download_stall_reported"] = False
        context["download_heartbeat_token"] = str(now)
        self._tick_download_heartbeat(context, str(now))
        app.task_runner.run_thread(self._download_worker, context)

    def _download_monitor_root(self, markdown_path: Path) -> Path:
        try:
            course = course_view.get_learning_course(markdown_path, sync=False)
            configured = str(course.get("download_dir") or "").strip()
            if configured:
                return Path(configured).expanduser().resolve()
        except Exception:
            pass
        return video_service.downloads_dir().resolve()

    def _snapshot_download_tree(self, root: Path) -> dict[str, int]:
        file_count = 0
        total_size = 0
        latest_mtime_ns = 0
        try:
            if not root.exists():
                return {"file_count": 0, "total_size": 0, "latest_mtime_ns": 0}
            for path in root.rglob("*"):
                try:
                    if not path.is_file():
                        continue
                    if path.name in self.DOWNLOAD_MONITOR_EXCLUDED_NAMES:
                        continue
                    if any(parent.name in self.DOWNLOAD_MONITOR_EXCLUDED_DIRS for parent in path.parents):
                        continue
                    stat = path.stat()
                except OSError:
                    continue
                file_count += 1
                total_size += int(stat.st_size)
                latest_mtime_ns = max(latest_mtime_ns, int(stat.st_mtime_ns))
        except OSError:
            return {"file_count": file_count, "total_size": total_size, "latest_mtime_ns": latest_mtime_ns}
        return {"file_count": file_count, "total_size": total_size, "latest_mtime_ns": latest_mtime_ns}

    @staticmethod
    def _snapshot_changed(before: dict[str, int], after: dict[str, int]) -> bool:
        return any(before.get(key) != after.get(key) for key in ("file_count", "total_size", "latest_mtime_ns"))

    def _diagnose_download_blocker(self, context: dict[str, Any]) -> dict[str, str] | None:
        root = Path(str(context.get("download_monitor_root") or video_service.downloads_dir())).expanduser()
        try:
            root.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            return {
                "title": "保存位置不可用",
                "status": "保存位置不可用，请移动软件文件夹",
                "message": f"当前保存位置无法创建或写入：\n{root}\n\n请把整个软件文件夹移动到桌面或 D 盘普通文件夹后重新打开。",
            }
        try:
            probe = root / ".write_test.tmp"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
        except Exception as exc:
            return {
                "title": "保存位置无写入权限",
                "status": "保存位置无写入权限，请移动软件文件夹",
                "message": f"当前保存位置无法写入文件：\n{root}\n\n请把整个软件文件夹移动到桌面或 D 盘普通文件夹后重新打开。",
            }
        try:
            usage = shutil.disk_usage(str(root))
            if int(usage.free) < 500 * 1024 * 1024:
                return {
                    "title": "磁盘空间不足",
                    "status": "磁盘空间不足，请移动软件文件夹",
                    "message": "当前保存位置剩余空间低于 500 MB。\n\n请把整个软件文件夹移动到空间更大的磁盘后重新打开。",
                }
        except Exception as exc:
            return {
                "title": "无法读取磁盘空间",
                "status": "无法读取磁盘空间",
                "message": f"无法读取当前保存位置的磁盘空间：\n{root}\n\n请把整个软件文件夹移动到有写入权限、剩余空间足够的磁盘后重新打开。",
            }
        last_message = str(context.get("download_last_message") or "")
        cookie_error_markers = (
            "Could not copy Chrome cookie database",
            "Cookie 不完整",
            "Cookie 获取失败",
            "Cookie 失效",
            "cookies expired",
            "cookie database",
            "cookies 数据库",
        )
        if any(marker in last_message for marker in cookie_error_markers):
            return {
                "title": "登录信息读取失败",
                "status": "登录信息读取失败，请关闭浏览器后重试",
                "message": "视频平台登录信息读取失败。\n\n请关闭 Edge/Chrome 后重新打开软件，再点击“解析 md 文件”重新下载。如果仍然失败，请重新登录对应的视频平台。",
            }
        process_names = download_video.browser_process_names(str(context.get("cookie_mode") or ""))
        if process_names:
            running_count = download_video.count_running_processes(process_names, self.app._append_log)
            if running_count > 0:
                browser_label = "Edge" if context.get("cookie_mode") == "edge" else "Chrome"
                return {
                    "title": f"{browser_label} 仍在运行",
                    "status": f"{browser_label} 仍在运行，请关闭后重试",
                    "message": f"检测到 {running_count} 个 {browser_label} 进程仍在运行，可能导致登录信息读取失败。\n\n请关闭 {browser_label} 后重新打开软件，再点击“解析 md 文件”重新下载。",
                }
        return None

    def _tick_download_heartbeat(self, context: dict[str, Any], token: str) -> None:
        app = self.app
        if not app.video_download_running or context.get("download_heartbeat_token") != token:
            return
        now = time.time()
        started_at = float(context.get("download_started_at") or now)
        monitor_root = Path(str(context.get("download_monitor_root") or video_service.downloads_dir()))
        previous_snapshot = context.get("download_last_fs_snapshot")
        if not isinstance(previous_snapshot, dict):
            previous_snapshot = self._snapshot_download_tree(monitor_root)
            context["download_last_fs_snapshot"] = previous_snapshot
        current_snapshot = self._snapshot_download_tree(monitor_root)
        if self._snapshot_changed(previous_snapshot, current_snapshot):
            context["download_last_fs_snapshot"] = current_snapshot
            context["download_last_fs_progress_at"] = now
            context["download_last_activity_at"] = now
            context["download_diagnostics_checked"] = False
        last_fs_progress_at = float(context.get("download_last_fs_progress_at") or started_at)
        last_activity_at = max(
            last_fs_progress_at,
            float(context.get("download_last_activity_at") or started_at),
            float(context.get("download_last_progress_at") or started_at),
        )
        idle_seconds = max(0, int(now - last_activity_at))
        elapsed_seconds = max(0, int(now - started_at))
        if idle_seconds >= 10 and not context.get("download_diagnostics_checked"):
            context["download_diagnostics_checked"] = True
            blocker = self._diagnose_download_blocker(context)
            if blocker:
                self._stop_download_with_blocker(context, blocker)
                return
        if idle_seconds >= 8:
            scope_label = str(context.get("scope_label") or app._current_learning_day_label())
            minutes, seconds = divmod(elapsed_seconds, 60)
            status = f"正在下载{scope_label}，已等待 {minutes:02d}:{seconds:02d}"
            self._bump_download_progress(context, 88, status)
            app.video_download_status.set(status)
            app._set_busy("正在拉取学习视频...")
            last_log_at = float(context.get("download_last_heartbeat_log_at") or 0.0)
            if now - last_log_at >= 30:
                context["download_last_heartbeat_log_at"] = now
                app._append_user_log(status)
        app.after(5000, lambda: self._tick_download_heartbeat(context, token))

    @staticmethod
    def _stop_download_heartbeat(context: dict[str, Any]) -> None:
        context["download_heartbeat_token"] = ""

    def _stop_download_with_blocker(self, context: dict[str, Any], blocker: dict[str, str]) -> None:
        app = self.app
        context["download_stall_reported"] = True
        self._stop_download_heartbeat(context)
        app.video_download_running = False
        app.video_download_requires_restart = True
        self._refresh_download_ui_state()
        self._set_download_progress(context, 100, blocker.get("status") or "视频下载已停止")
        app.video_download_status.set(blocker.get("status") or "视频下载已停止")
        app._set_busy("就绪")
        app._append_user_log(blocker.get("status") or blocker.get("title") or "视频下载已停止。")
        app._append_log("视频下载已停止，检测到明确问题：\n" + json.dumps(blocker, ensure_ascii=False, indent=2))
        app._show_warning(blocker.get("title") or "视频下载已停止", blocker.get("message") or "视频下载已停止，请按提示处理。")

    def _stop_download_with_stall_message(self, context: dict[str, Any]) -> None:
        app = self.app
        context["download_stall_reported"] = True
        self._stop_download_heartbeat(context)
        app.video_download_running = True
        app.video_download_requires_restart = False
        self._refresh_download_ui_state()
        self._set_download_progress(context, 100, "视频下载长时间没有进展")
        app.video_download_status.set("视频下载长时间没有进展，正在等待下载器退出")
        app._set_busy("就绪")
        message = (
            "视频下载长时间没有进展，软件已停止本次下载。\n\n"
            "请等待按钮恢复后，检查网络并重新点击“解析 md 文件”继续下载。\n"
            "如果重新打开后仍然失败，请检查网络，或联系老师确认视频链接是否可用。"
        )
        app._append_user_log("视频下载长时间没有进展，正在等待下载器退出；按钮恢复后可点击“下载视频”重试。")
        app._append_log(
            "视频下载长时间没有进展，已提示用户等待下载按钮恢复后重试。\n"
            + json.dumps(
                {
                    "monitor_root": context.get("download_monitor_root"),
                    "last_snapshot": context.get("download_last_fs_snapshot"),
                    "scope_label": context.get("scope_label"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        app._show_warning("视频下载没有进展", message)

    def _download_worker(self, context: dict[str, Any]) -> None:
        app = self.app
        try:
            markdown_path = Path(str(context["path"]))
            day_key = str(context.get("day_key") or video_items.LEARNING_ALL_DAYS_KEY)
            cookie_mode = str(context.get("cookie_mode") or "")
            cookies_file = str(context.get("cookies_file") or "")
            last_storage_refresh_at = 0.0

            def progress(message: str) -> None:
                nonlocal last_storage_refresh_at
                if context.get("download_stall_reported"):
                    return
                app._append_log(message)
                shown = message.strip().replace("\n", " ")
                if len(shown) > 120:
                    shown = shown[:117] + "..."
                context["download_last_progress_at"] = time.time()
                context["download_last_activity_at"] = context["download_last_progress_at"]
                context["download_last_message"] = shown
                self._update_download_progress_from_message(context, shown)
                app.task_runner.set_var(app.video_download_status, shown)
                if "已保存：" in message or "本地已存在" in message or "下载失败：" in message:
                    app._append_user_log(shown)
                    now = time.time()
                    if now - last_storage_refresh_at >= 3:
                        last_storage_refresh_at = now
                        app.task_runner.call_soon(app.refresh_learning_storage_text)

            result = download_video.download_learning_videos(
                markdown_path,
                day_key=day_key,
                cookie_mode=cookie_mode,
                cookies_file=cookies_file,
                progress_callback=progress,
            )
            app._append_log(
                "学习视频拉取结果："
                + str(result.get("summary") or "未返回汇总")
                + f"；failed={int(result.get('failed_count') or 0)}"
                + f"；unavailable={int(result.get('unavailable_count') or 0)}"
            )
            if context.get("download_stall_reported"):
                return
            app.task_runner.call_soon(app.schedule_learning_video_list_refresh, sync=True, delay_ms=100)
            if result.get("ok"):
                download_dir = result.get("download_dir", "")
                issue_summary = _format_download_issue_summary(result)
                self._set_download_progress(context, 100, "视频下载完成")
                app.task_runner.set_var(app.video_download_status, result.get("summary", "下载完成"))
                app._append_user_log(str(result.get("summary") or "视频下载完成。"))
                if int(result.get("unavailable_count") or 0) > 0:
                    app._append_user_log(issue_summary)
                    app._show_warning("部分视频已失效", issue_summary)
                elif not context.get("auto"):
                    app._show_info("视频下载完成", f"{result.get('summary', '')}\n\n保存目录：{download_dir}")
                _clear_transient_download_issue_records(result)
            else:
                if context.get("auto") and result.get("no_video_links"):
                    summary = str(result.get("summary") or "当前任务没有视频链接，已跳过自动下载。")
                    self._set_download_progress(context, 100, "当前任务没有需要下载的视频")
                    app.task_runner.set_var(app.video_download_status, summary)
                    app._append_user_log(summary)
                    app._append_log("自动下载已跳过：\n" + json.dumps(result, ensure_ascii=False, indent=2))
                    return
                if self._needs_douyin_cookie_capture(result) and not context.get("cookie_capture_attempted"):
                    context["retry_after_cookie_capture"] = True
                    context["force_cookie_capture"] = True
                    self._stop_download_heartbeat(context)
                    app.task_runner.call_soon(self._start_cookie_capture_then_retry, context, result)
                    return
                if (
                    self._needs_bilibili_edge_cookie_retry(result)
                    and not context.get("bilibili_cookie_retry_attempted")
                ):
                    context["retry_after_browser_cookie"] = True
                    self._stop_download_heartbeat(context)
                    app.task_runner.call_soon(self._retry_bilibili_with_edge_cookies, context, result)
                    return
                self._set_download_progress(context, 100, "视频下载未完成")
                app.task_runner.set_var(app.video_download_status, "视频下载未完成，请按弹窗建议重试")
                issue_summary = _format_download_issue_summary(result)
                app._append_user_log(issue_summary)
                app._show_warning(
                    "视频下载失败",
                    issue_summary,
                )
                _clear_transient_download_issue_records(result)
        except Exception as exc:
            if context.get("download_stall_reported"):
                return
            self._set_download_progress(context, 100, "视频下载异常")
            app.task_runner.set_var(app.video_download_status, "视频下载异常，请关闭软件后重新打开再试")
            app._append_user_log("视频下载异常，请关闭软件后重新打开再试。")
            app._append_log(f"学习视频下载异常：{exc}")
            app._show_error("视频下载异常", "下载过程中出现异常，请关闭软件后重新打开再试。")
        finally:
            if not context.get("retry_after_cookie_capture") and not context.get("retry_after_browser_cookie"):
                self._stop_download_heartbeat(context)
                app.task_runner.set_attr(app, "video_download_running", False)
                if context.get("download_stall_reported") and not getattr(app, "video_download_requires_restart", False):
                    app.task_runner.set_var(app.video_download_status, "下载器已退出，可点击“下载视频”重试")
                    app._append_user_log("下载器已退出，可点击“下载视频”重试。")
                self._refresh_download_ui_state()
                app._set_busy("就绪")

    @staticmethod
    def _needs_douyin_cookie_capture(result: dict[str, Any]) -> bool:
        for item in result.get("results", []):
            if item.get("ok"):
                continue
            if item.get("needs_douyin_cookie_refresh"):
                return True
            text = " ".join(
                str(item.get(key) or "")
                for key in ("engine", "error", "detail", "suggestion")
            )
            if "douyin-downloader" in text and ("Cookie" in text or "登录状态" in text):
                return True
            if "抖音 Cookie" in text or "抖音登录状态" in text:
                return True
        return False

    @staticmethod
    def _needs_bilibili_edge_cookie_retry(result: dict[str, Any]) -> bool:
        for item in result.get("results", []):
            if item.get("ok"):
                continue
            if str(item.get("retry_with_browser_cookies") or "").lower() == "edge":
                return True
            text = " ".join(
                str(item.get(key) or "")
                for key in ("url", "error", "detail", "suggestion")
            )
            if ("bilibili.com" in text or "b23.tv" in text or "B 站" in text) and (
                "HTTP Error 412" in text or "Precondition Failed" in text or "B 站拒绝了下载器请求" in text
            ):
                return True
        return False

    def _retry_bilibili_with_edge_cookies(self, context: dict[str, Any], result: dict[str, Any]) -> None:
        app = self.app
        if not app.video_download_running:
            return
        context["bilibili_cookie_retry_attempted"] = True
        context["retry_after_browser_cookie"] = False
        context["cookie_mode"] = "edge"
        context["cookie_label"] = "使用 Edge 登录信息"
        context["cookies_file"] = ""
        app.video_cookie_mode.set("使用 Edge 登录信息")
        app.task_runner.set_var(app.video_download_status, "B 站需要登录信息，正在改用 Edge 登录信息重试...")
        app._set_busy("正在用 Edge 登录信息重试 B 站下载...")
        app._append_user_log("B 站拒绝匿名下载，软件正在改用 Edge 登录信息重试。")
        app._append_log("B 站下载遇到 412，准备改用 Edge cookies 重试。\n" + json.dumps(result, ensure_ascii=False, indent=2, default=str))
        app.task_runner.run_thread(self._preflight_worker, context)

    def _start_cookie_capture_then_retry(self, context: dict[str, Any], result: dict[str, Any]) -> None:
        app = self.app
        _douyin_capture_ui_log(
            "start_cookie_capture_enter "
            f"video_download_running={getattr(app, 'video_download_running', None)!r} "
            f"context_day={context.get('day_key')!r} result_keys={sorted(result.keys())}"
        )
        if not app.video_download_running:
            _douyin_capture_ui_log("start_cookie_capture_abort video_download_running_false")
            return
        context["cookie_capture_attempted"] = True
        context["cookie_mode"] = ""
        context["cookie_label"] = "自动下载，失败时引导登录"
        context["cookies_file"] = ""
        if result.get("force_cookie_capture") or result.get("douyin_cookie_live_ok") is False:
            context["force_cookie_capture"] = True
        app.video_cookie_mode.set("自动下载，失败时引导登录")
        app.task_runner.set_attr(app, "douyin_cookie_capture_running", True)
        refreshing = bool(context.get("force_cookie_capture"))
        progress_text = "正在刷新抖音登录状态..." if refreshing else "正在打开抖音登录窗口..."
        status_text = "抖音登录状态需要刷新，正在打开 Edge 获取登录状态..." if refreshing else "抖音需要登录信息，正在打开 Edge 获取登录状态..."
        self._set_download_progress(context, 16, progress_text)
        app.task_runner.set_var(app.video_download_status, status_text)
        app._set_busy("正在获取抖音登录状态...")
        app._append_user_log("检测到抖音登录状态需要刷新，正在打开 Edge 获取登录状态。" if refreshing else "检测到抖音需要登录信息，正在打开 Edge 获取登录状态。首次使用需要登录，后续会自动复用。")
        app._append_log("抖音登录状态需要获取或刷新，准备打开 Edge 后继续下载。\n" + json.dumps(result, ensure_ascii=False, indent=2, default=str))
        _douyin_capture_ui_log("start_cookie_capture_thread_scheduled")
        app.task_runner.run_thread(self._cookie_capture_retry_worker, context)

    def _cookie_capture_retry_worker(self, context: dict[str, Any]) -> None:
        app = self.app
        _douyin_capture_ui_log("cookie_capture_worker_enter")
        context["cookie_capture_started_at"] = time.time()
        try:
            def progress(message: str) -> None:
                app._append_log(message)
                shown = message.strip().replace("\n", " ")
                if len(shown) > 120:
                    shown = shown[:117] + "..."
                if shown:
                    elapsed = max(0.0, time.time() - float(context.get("cookie_capture_started_at") or time.time()))
                    percent = min(23, 16 + int(elapsed / 8))
                    self._set_download_progress(context, percent, app._student_friendly_text(shown))
                    app.task_runner.set_var(app.video_download_status, app._student_friendly_text(shown))

            result = video_service.capture_douyin_cookies_with_edge(
                progress_callback=progress,
                force_refresh=bool(context.get("force_cookie_capture")),
            )
        except Exception as exc:
            _douyin_capture_ui_log(f"cookie_capture_worker_exception error={exc!r}")
            result = {"ok": False, "error": str(exc)}
        _douyin_capture_ui_log(f"cookie_capture_worker_result ok={result.get('ok')!r} keys={sorted(result.keys())}")
        app.task_runner.call_soon(self._finish_cookie_capture_retry, context, result)

    def _finish_cookie_capture_retry(self, context: dict[str, Any], result: dict[str, Any]) -> None:
        app = self.app
        _douyin_capture_ui_log(
            "finish_cookie_capture "
            f"ok={result.get('ok')!r} video_download_running={getattr(app, 'video_download_running', None)!r}"
        )
        app.task_runner.set_attr(app, "douyin_cookie_capture_running", False)
        app._append_log("自动抖音 Cookie 获取结果：\n" + json.dumps(result, ensure_ascii=False, indent=2, default=str))
        if not app.video_download_running:
            return
        if result.get("ok"):
            summary = str(result.get("summary") or "抖音登录状态已保存。")
            app._append_user_log(summary + "继续下载视频。")
            self._set_download_progress(context, 23, "抖音登录状态已保存，正在校验...")
            app.task_runner.set_var(app.video_download_status, "抖音登录状态已保存，正在重新校验后继续下载...")
            context["retry_after_cookie_capture"] = False
            context["force_cookie_capture"] = False
            app.task_runner.run_thread(self._preflight_worker, context)
            return
        app.task_runner.set_attr(app, "video_download_running", False)
        self._refresh_download_ui_state()
        app._set_busy("就绪")
        message = str(result.get("error") or "抖音登录状态获取失败。")
        suggestion = str(result.get("suggestion") or "请确认 Edge 窗口里已登录抖音，然后点击“下载视频”重试。")
        self._set_download_progress(context, 100, "抖音登录状态获取失败")
        app.task_runner.set_var(app.video_download_status, "抖音登录状态获取失败，视频未下载完成")
        app._append_user_log(f"抖音登录状态获取失败：{message}")
        app._show_warning("抖音登录状态获取失败", f"{message}\n\n建议：{suggestion}")
