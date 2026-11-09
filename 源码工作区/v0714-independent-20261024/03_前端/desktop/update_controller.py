from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
import tkinter as tk
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from storage import config_store, path_context
from workflows import update_check


SLOW_DOWNLOAD_NOTICE_SECONDS = 30
MAX_UPDATE_PACKAGE_BYTES = 512 * 1024 * 1024
PRIMARY_SOURCE_TIMEOUT_SECONDS = 8
FALLBACK_SOURCE_TIMEOUT_SECONDS = 20


class UpdateController:
    """Owns update check, download, verification, and installer launch."""

    def __init__(self, app: tk.Misc) -> None:
        self.app = app
        self.download_cancelled = False
        self.progress_dialog: tk.Toplevel | None = None
        self.progress_bar: ttk.Progressbar | None = None
        self.progress_text: tk.StringVar | None = None
        self.download_network_hint = ""

    def start_update_check(self, force: bool = False) -> None:
        app = self.app
        if app.update_check_running:
            if force:
                messagebox.showinfo("正在检查更新", "更新检查正在进行中，请稍等。")
            return
        try:
            update_request = update_check.resolve_manifest_url()
            manifest_url = update_request.manifest_url
            if update_request.note:
                app._append_log(update_request.note)
        except Exception as exc:
            app.task_runner.set_var(app.update_status_text, f"版本：v{config_store.APP_VERSION} | 更新：读取失败")
            app._append_user_log("更新配置读取失败，请联系管理员。")
            app._append_log(f"读取更新配置失败：{exc}")
            if force:
                messagebox.showwarning("更新配置读取失败", "无法读取更新配置，请联系老师或管理员获取最新版软件。")
            return
        if not manifest_url:
            app.task_runner.set_var(app.update_status_text, f"版本：v{config_store.APP_VERSION} | 更新：未配置")
            app._append_log("未配置更新检查地址。")
            if force:
                messagebox.showinfo(
                    "未配置更新检查",
                    "当前没有配置更新检查地址。\n\n请联系老师或管理员获取最新版软件。",
                )
            return
        today_text = datetime.now().date().isoformat()
        if not force and app.update_last_checked_date == today_text and not getattr(app, "update_required", False):
            if app.update_last_notified_version:
                app.task_runner.set_var(app.update_status_text, f"版本：v{config_store.APP_VERSION} | 上次提醒：v{app.update_last_notified_version}")
            return
        app.task_runner.set_attr(app, "update_check_running", True)
        app.task_runner.set_var(app.update_status_text, f"版本：v{config_store.APP_VERSION} | 更新：检查中...")
        if force:
            app._append_user_log("正在检查软件更新。")
        app._append_log(f"开始检查更新：{manifest_url}")
        app.task_runner.run_thread(self._check_worker, manifest_url, today_text, force)

    def _check_worker(self, manifest_url: str, checked_date: str, user_requested: bool = False) -> None:
        app = self.app
        try:
            manifest = update_check.fetch_update_manifest(manifest_url)
            app.task_runner.call_soon(self._finish_check, checked_date, manifest, user_requested)
        except Exception as exc:
            app.task_runner.call_soon(self._finish_failed, checked_date, str(exc), user_requested)
        finally:
            app.task_runner.set_attr(app, "update_check_running", False)

    def _finish_check(self, checked_date: str, manifest: update_check.UpdateManifest, user_requested: bool = False) -> None:
        app = self.app
        app.update_last_checked_date = checked_date
        app._save_ui_state()
        if not manifest.newer:
            app.update_required = False
            app._refresh_learning_action_buttons()
            app.task_runner.set_var(app.update_status_text, f"版本：v{config_store.APP_VERSION} | 更新：已是最新 v{manifest.remote_version}")
            if user_requested:
                app._append_user_log("当前已是最新版本。")
                messagebox.showinfo("已是最新版本", f"当前版本：v{config_store.APP_VERSION}\n云端版本：v{manifest.remote_version}")
            app._append_log(f"更新检查完成：当前已是最新版本 v{manifest.remote_version}。")
            return

        app.update_required = True
        app.update_manifest = manifest
        app.update_last_notified_version = manifest.remote_version
        app._save_ui_state()
        app._refresh_learning_action_buttons()
        app.task_runner.set_var(app.update_status_text, f"版本：v{config_store.APP_VERSION} | 需要更新 v{manifest.remote_version}")
        app._append_user_log(f"发现新版本：v{manifest.remote_version}，请更新后继续使用。")
        details = [
            f"当前版本：v{config_store.APP_VERSION}",
            f"最新版本：v{manifest.remote_version}",
            "",
            "当前版本较旧，为避免解析、下载、自查或提交结果不一致，请先更新后再使用。",
        ]
        if manifest.changelog:
            details.extend(["", f"更新内容：{manifest.changelog}"])
        details.extend(["", "是否立即下载并安装新版？"])
        if messagebox.askyesno("发现新版本", "\n".join(details)):
            self.start_update_download(manifest)

    def start_update_download(self, manifest: update_check.UpdateManifest | None = None) -> None:
        app = self.app
        manifest = manifest or getattr(app, "update_manifest", None)
        if manifest is None:
            messagebox.showinfo("没有可用更新", "当前没有可下载的更新包，请先点击“检查更新”。")
            return
        if not manifest.download_url:
            messagebox.showwarning("更新包地址缺失", "更新清单里没有配置下载地址，请联系老师或管理员。")
            return
        if not manifest.sha256:
            messagebox.showwarning("更新包校验码缺失", "更新清单里没有配置校验码，软件不会自动安装这个更新包。")
            return
        self.download_cancelled = False
        updates_dir = path_context.USER_DATA_DIR / "updates"
        updates_dir.mkdir(parents=True, exist_ok=True)
        file_name = manifest.file_name or f"StudyCheckSetup-v{manifest.remote_version}.exe"
        target_path = updates_dir / Path(file_name).name
        self._open_progress_dialog(manifest.remote_version, manifest.download_url)
        app.task_runner.run_thread(self._download_worker, manifest, target_path)

    @staticmethod
    def _download_network_hint(download_url: str) -> str:
        host = str(urllib.parse.urlparse(download_url).hostname or "").lower()
        if host == "github.com" or host.endswith(".github.com") or "githubusercontent.com" in host:
            return "更新包来自 GitHub。若长时间没有进度，请确认系统代理已开启，或联系管理员获取离线安装包。"
        return "更新包较大或网络较慢时请不要关闭软件；若长时间没有进度，请检查网络或代理。"

    def _open_progress_dialog(self, version: str, download_url: str) -> None:
        self._close_progress_dialog()
        self.download_network_hint = self._download_network_hint(download_url)
        dialog = tk.Toplevel(self.app)
        dialog.title("正在更新 StudyCheck")
        dialog.geometry("440x170")
        dialog.resizable(False, False)
        dialog.transient(self.app)
        dialog.protocol("WM_DELETE_WINDOW", self.cancel_update_download)
        dialog.columnconfigure(0, weight=1)
        ttk.Label(dialog, text=f"正在下载 StudyCheck v{version}", font=("Microsoft YaHei UI", 11, "bold")).grid(
            row=0, column=0, sticky=tk.W, padx=18, pady=(16, 6)
        )
        self.progress_text = tk.StringVar(value=f"正在连接下载地址。{self.download_network_hint}")
        ttk.Label(dialog, textvariable=self.progress_text, wraplength=400).grid(row=1, column=0, sticky=tk.W, padx=18)
        self.progress_bar = ttk.Progressbar(dialog, mode="determinate", maximum=100)
        self.progress_bar.grid(row=2, column=0, sticky=tk.EW, padx=18, pady=(12, 10))
        ttk.Button(dialog, text="取消更新", command=self.cancel_update_download).grid(row=3, column=0, sticky=tk.E, padx=18)
        self.progress_dialog = dialog

    def _close_progress_dialog(self) -> None:
        if self.progress_dialog is not None:
            try:
                self.progress_dialog.destroy()
            except Exception:
                pass
        self.progress_dialog = None
        self.progress_bar = None
        self.progress_text = None
        self.download_network_hint = ""

    def cancel_update_download(self) -> None:
        self.download_cancelled = True
        if self.progress_text is not None:
            self.progress_text.set("正在取消更新下载...")

    def _download_worker(self, manifest: update_check.UpdateManifest, target_path: Path) -> None:
        app = self.app
        temp_path = target_path.with_suffix(target_path.suffix + ".part")
        errors: list[str] = []
        for index, source_url in enumerate(manifest.download_urls()):
            try:
                self.download_network_hint = self._download_network_hint(source_url)
                if index:
                    app.task_runner.call_soon(self._show_source_switch, source_url)
                self._download_source(source_url, temp_path, app, index)
                actual_sha256 = self._sha256_file(temp_path)
                if actual_sha256 != manifest.sha256.lower():
                    temp_path.unlink(missing_ok=True)
                    raise RuntimeError("更新包 SHA-256 校验失败。")
                if manifest.file_size_bytes and temp_path.stat().st_size != manifest.file_size_bytes:
                    temp_path.unlink(missing_ok=True)
                    raise RuntimeError("更新包大小与清单不一致。")
                target_path.unlink(missing_ok=True)
                temp_path.replace(target_path)
                app.task_runner.call_soon(self._finish_download, manifest, target_path)
                return
            except Exception as exc:
                errors.append(f"{urllib.parse.urlparse(source_url).netloc or source_url}: {exc}")
                if self.download_cancelled:
                    break
        app.task_runner.call_soon(self._finish_download_failed, "；".join(errors) or "没有可用下载地址。")

    def _download_source(self, source_url: str, temp_path: Path, app: object, source_index: int) -> None:
        existing = temp_path.stat().st_size if temp_path.exists() else 0
        if existing > MAX_UPDATE_PACKAGE_BYTES:
            temp_path.unlink(missing_ok=True)
            existing = 0
        headers = {"Cache-Control": "no-cache", "Pragma": "no-cache"}
        if existing:
            headers["Range"] = f"bytes={existing}-"
        request = urllib.request.Request(source_url, headers=headers)
        timeout = PRIMARY_SOURCE_TIMEOUT_SECONDS if source_index == 0 else FALLBACK_SOURCE_TIMEOUT_SECONDS
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None) or getattr(response, "getcode", lambda: 200)()
            resumed = bool(existing and status == 206)
            if existing and not resumed:
                existing = 0
            response_size = int(response.headers.get("Content-Length") or 0)
            total = existing + response_size if response_size else 0
            if total > MAX_UPDATE_PACKAGE_BYTES:
                raise RuntimeError("更新包超过 512 MiB 安全上限。")
            downloaded = existing
            started_at = time.monotonic()
            last_slow_notice_at = started_at
            with temp_path.open("ab" if resumed else "wb") as file:
                while True:
                    if self.download_cancelled:
                        raise RuntimeError("用户已取消更新下载。")
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    file.write(chunk)
                    downloaded += len(chunk)
                    if downloaded > MAX_UPDATE_PACKAGE_BYTES:
                        raise RuntimeError("更新包超过 512 MiB 安全上限。")
                    app.task_runner.call_soon(self._update_progress, downloaded, total)
                    now = time.monotonic()
                    if now - started_at >= SLOW_DOWNLOAD_NOTICE_SECONDS and now - last_slow_notice_at >= SLOW_DOWNLOAD_NOTICE_SECONDS:
                        last_slow_notice_at = now
                        app.task_runner.call_soon(self._update_progress, downloaded, total, int(now - started_at))

    @staticmethod
    def _sha256_file(path: Path) -> str:
        hasher = hashlib.sha256()
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                hasher.update(chunk)
        return hasher.hexdigest().lower()

    def _show_source_switch(self, source_url: str) -> None:
        if self.progress_text is not None:
            host = urllib.parse.urlparse(source_url).netloc or "备用服务器"
            self.progress_text.set(f"主下载源不可用，正在自动切换到 {host} 并继续下载……")

    def _update_progress(self, downloaded: int, total: int, slow_elapsed_seconds: int = 0) -> None:
        if self.progress_bar is not None and total > 0:
            self.progress_bar["value"] = int(downloaded * 100 / total)
        if self.progress_text is not None:
            downloaded_mb = downloaded / 1024 / 1024
            slow_text = ""
            if slow_elapsed_seconds > 0:
                minutes, seconds = divmod(slow_elapsed_seconds, 60)
                slow_text = f"\n已等待 {minutes:02d}:{seconds:02d}。{self.download_network_hint}"
            if total > 0:
                total_mb = total / 1024 / 1024
                percent = int(downloaded * 100 / total)
                self.progress_text.set(f"下载进度：{percent}%    {downloaded_mb:.1f} MB / {total_mb:.1f} MB{slow_text}")
            else:
                self.progress_text.set(f"已下载：{downloaded_mb:.1f} MB{slow_text}")

    def _finish_download(self, manifest: update_check.UpdateManifest, installer_path: Path) -> None:
        self._close_progress_dialog()
        self.app._append_user_log(f"更新包已下载并校验通过：v{manifest.remote_version}")
        self.app._append_log(f"更新包校验通过：{installer_path}")
        messagebox.showinfo("准备安装新版", "更新包已准备好。\n\n点击确定后，软件会启动安装包并自动关闭。")
        self._launch_installer_and_exit(installer_path)

    def _finish_download_failed(self, error_text: str) -> None:
        network_hint = self.download_network_hint
        self._close_progress_dialog()
        self.app._append_user_log("更新包下载失败，请检查网络或系统代理后重试。")
        self.app._append_log(f"更新包下载或校验失败：{error_text}")
        messagebox.showwarning(
            "更新失败",
            "更新包下载或校验失败。\n\n"
            f"{network_hint or '请检查网络或代理是否正常。'}\n\n"
            "处理好网络后，请重新点击“检查更新”。",
        )

    def _launch_installer_and_exit(self, installer_path: Path) -> None:
        install_dir = str(path_context.PACKAGE_DIR)
        try:
            if os.name == "nt":
                helper_path = path_context.USER_DATA_DIR / "updates" / "run_update.cmd"
                helper_path.parent.mkdir(parents=True, exist_ok=True)
                pid = os.getpid()
                exe_path = Path(sys.executable).resolve()
                helper_path.write_text(
                    "@echo off\r\n"
                    f"set \"APP_PID={pid}\"\r\n"
                    f"set \"APP_EXE={exe_path}\"\r\n"
                    f"set \"INSTALLER={installer_path}\"\r\n"
                    f"set \"INSTALL_DIR={install_dir}\"\r\n"
                    ":wait_pid\r\n"
                    "tasklist /FI \"PID eq %APP_PID%\" | find \"%APP_PID%\" >nul\r\n"
                    "if not errorlevel 1 (\r\n"
                    "  timeout /t 1 /nobreak >nul\r\n"
                    "  goto wait_pid\r\n"
                    ")\r\n"
                    ":wait_exe\r\n"
                    "tasklist /FI \"IMAGENAME eq StudyCheck.exe\" | find /I \"StudyCheck.exe\" >nul\r\n"
                    "if not errorlevel 1 (\r\n"
                    "  timeout /t 1 /nobreak >nul\r\n"
                    "  goto wait_exe\r\n"
                    ")\r\n"
                    "\"%INSTALLER%\" /AUTOUPDATE /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=\"%INSTALL_DIR%\"\r\n",
                    encoding="utf-8",
                )
                subprocess.Popen(
                    ["cmd.exe", "/c", str(helper_path)],
                    close_fds=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                )
            else:
                args = [
                    str(installer_path),
                    "/AUTOUPDATE",
                    "/VERYSILENT",
                    "/SUPPRESSMSGBOXES",
                    "/NORESTART",
                    f"/DIR={install_dir}",
                ]
                subprocess.Popen(args)
        except Exception as exc:
            self.app._append_log(f"启动更新安装包失败：{installer_path}；{exc}")
            messagebox.showerror("启动安装包失败", "无法启动更新安装包，请关闭软件后重新打开再试。")
            return
        self.app.after(100, self.app.on_close)

    def _finish_failed(self, checked_date: str, error_text: str, user_requested: bool = False) -> None:
        app = self.app
        # A failed request is not a completed daily check.  Keep the previous
        # successful date so a later launch can retry automatically.
        app._save_ui_state()
        app.task_runner.set_var(app.update_status_text, f"版本：v{config_store.APP_VERSION} | 更新：检查失败")
        app._append_user_log("检查更新失败，请检查网络或联系管理员获取最新版软件。")
        app._append_log(f"更新检查失败：{error_text}")
        if user_requested:
            messagebox.showwarning(
                "检查更新失败",
                "没有获取到可用的更新清单。\n\n"
                "请检查网络或代理是否正常。",
            )
