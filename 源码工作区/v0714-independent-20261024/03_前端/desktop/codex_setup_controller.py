from __future__ import annotations

import json
import tkinter as tk
import webbrowser
from tkinter import messagebox
from typing import Any

from workflows import codex_setup


MANUAL_CODEX_CHECK_GUIDE = (
    "\n\n手动检查方法：\n"
    "1. 按 Win + R。\n"
    "2. 输入 cmd 后回车。\n"
    "3. 在黑色命令行窗口输入 codex --version 后回车。\n"
    "4. 如果能看到版本号，关闭并重新打开本软件，再点“检测”。\n"
    "5. 如果提示不是内部或外部命令，请先点击“修复 Codex CLI”，或安装 Node.js 后再修复。"
)

NODEJS_STATUS_CODES = {"nodejs_missing", "nodejs_incomplete"}
NODEJS_NEXT_ACTIONS = {"install_nodejs", "click_detect_or_install_nodejs"}
REPAIRABLE_STATUS_CODES = {"codex_missing", "codex_launch_failed"}


def _status_code(result: dict[str, Any]) -> str:
    return str(result.get("status_code") or "")


def _next_action(result: dict[str, Any]) -> str:
    return str(result.get("next_allowed_action") or "")


def _user_message(result: dict[str, Any], fallback: str) -> str:
    return str(result.get("user_message") or result.get("final_progress_text") or fallback)


def _software_action(result: dict[str, Any]) -> str:
    return str(result.get("software_action") or "")


def _needs_nodejs(result: dict[str, Any]) -> bool:
    return _status_code(result) in NODEJS_STATUS_CODES or _next_action(result) in NODEJS_NEXT_ACTIONS


class CodexSetupController:
    """Owns Codex CLI detection and repair flow for the desktop app."""

    def __init__(self, app: tk.Misc) -> None:
        self.app = app

    def start_codex_check(self) -> None:
        app = self.app
        if app.codex_check_running:
            messagebox.showinfo("正在检测", "Codex 检测正在进行中，请稍等。")
            return
        app._start_codex_progress("准备检测 Codex CLI 命令...")
        app.task_runner.run_thread(self._check_worker)

    def _check_worker(self) -> None:
        app = self.app
        app._set_busy("正在检测 Codex CLI...")
        final_progress_text = "检测中断，请重试。"
        try:
            app._set_codex_progress(15, "正在检查 Node.js 环境和 Codex CLI...")
            setup_result = codex_setup.repair_status()
            setup_status = setup_result["setup_status"]
            setup_status_code = _status_code(setup_result)
            setup_user_message = _user_message(setup_result, "Codex 环境未就绪。")
            setup_action = _software_action(setup_result)
            command_status = setup_status.get("codex") or {}
            app._set_codex_progress(35, "正在汇总 Codex 环境状态...")
            app._append_log("Codex 环境检测结果：\n" + json.dumps(setup_status, ensure_ascii=False, indent=2))
            app._append_log(f"Codex 环境状态码：{setup_status_code}\n软件动作：{setup_action}")
            app._append_log(str(codex_setup.connection_note()))
            if not command_status.get("ok"):
                final_progress_text = setup_user_message
                if setup_status_code in REPAIRABLE_STATUS_CODES:
                    final_progress_text = f"{setup_user_message} 可点击“修复 Codex CLI”处理。"
                    app._append_user_log(final_progress_text)
                elif _needs_nodejs(setup_result):
                    app._append_user_log(setup_user_message)
                    app.task_runner.call_soon(self.prompt_nodejs_install, setup_status, from_startup=False)
                else:
                    app._append_user_log(setup_user_message)
                app._append_log(
                    f"Codex 命令不可用：{command_status.get('summary', '')}\n"
                    f"{command_status.get('error') or command_status.get('suggestion') or ''}"
                )
            else:
                app._set_codex_progress(65, "正在调用 codex exec 做一次轻量检测...")
                check_result = codex_setup.probe_cli(
                    timeout=app.codex_probe_timeout_seconds,
                    command_status=command_status,
                )
                probe_status = check_result.get("probe_status") or {}
                check_status_code = _status_code(check_result)
                check_user_message = _user_message(check_result, "Codex 调用检测未通过。")
                check_action = _software_action(check_result)
                app._append_log("Codex 调用检测结果：\n" + json.dumps(probe_status, ensure_ascii=False, indent=2))
                app._append_log(f"Codex 调用状态码：{check_status_code}\n软件动作：{check_action}")
                final_progress_text = check_user_message
                if check_status_code == "codex_exec_ok":
                    app._append_user_log(check_user_message)
                    if _needs_nodejs(setup_result):
                        final_progress_text = "Codex CLI 可用；Node.js 环境不完整，升级前需先安装 Node.js。"
                        app._append_user_log("当前 Codex CLI 可用，但 Node.js 环境不完整，以后安装或升级 Codex CLI 需要先安装 Node.js。")
                        app.task_runner.call_soon(self.prompt_nodejs_install, setup_status, from_startup=False)
                    app._append_log(
                        f"Codex CLI 可用：{command_status.get('version', '')}；"
                        f"命令：{command_status.get('command', '')}"
                    )
                elif check_status_code == "cc_switch_api_failed":
                    app._append_user_log("Codex 命令能启动，但 cc-switch/API 配置未通过；请检查 API、模型服务或 cc-switch 配置后重新检测。")
                elif check_status_code == "schema_or_output_failed":
                    app._append_user_log("Codex 已返回结果，但格式不符合软件要求；请重新检测，连续失败时联系管理员检查 schema 或提示词。")
                elif check_status_code == "network_or_model_failed":
                    app._append_user_log("Codex 命令能启动，但网络或模型服务暂时不可用；请稍后重新检测。")
                elif check_status_code in REPAIRABLE_STATUS_CODES:
                    app._append_user_log(f"{check_user_message} 可点击“修复 Codex CLI”处理。")
                else:
                    app._append_user_log(check_user_message)
                if not probe_status.get("ok"):
                    app._append_log(
                        f"Codex 调用检测未通过：{probe_status.get('summary', '')}\n"
                        f"{probe_status.get('error') or probe_status.get('suggestion') or ''}"
                    )
        except Exception as exc:
            final_progress_text = "检测过程异常，请重试；如果仍失败，请联系管理员。"
            app._append_user_log(final_progress_text)
            app._append_log(f"Codex 检测异常：{exc}")
        finally:
            app._finish_codex_progress(final_progress_text)
            app._set_busy("就绪")

    def start_startup_codex_check(self) -> None:
        app = self.app
        if app.startup_codex_check_done or app.codex_check_running or app.codex_install_running:
            return
        app.task_runner.set_attr(app, "startup_codex_check_done", True)
        app._start_codex_progress("启动检测 Codex CLI...")
        app.task_runner.run_thread(self._startup_check_worker)

    def _startup_check_worker(self) -> None:
        app = self.app
        app._set_busy("启动检测 Codex CLI...")
        try:
            app._set_codex_progress(20, "正在查找 Codex CLI...")
            setup_result = codex_setup.startup_status()
            setup_status = setup_result["setup_status"]
            setup_status_code = _status_code(setup_result)
            setup_user_message = _user_message(setup_result, "Codex CLI 未就绪。")
            setup_action = _software_action(setup_result)
            app._append_log("启动 Codex CLI 检测结果：\n" + json.dumps(setup_status, ensure_ascii=False, indent=2))
            app._append_log(f"启动检测状态码：{setup_status_code}\n软件动作：{setup_action}")
            if setup_status.get("ok"):
                codex_status = setup_status.get("codex") or {}
                version_warning = str(codex_status.get("version_warning") or "").strip()
                if version_warning:
                    app._finish_codex_progress("Codex CLI 版本偏旧，建议点击“修复 Codex CLI”升级。")
                    app._append_user_log(version_warning)
                    app._append_log(
                        f"启动检测发现 Codex CLI 版本风险：{version_warning}\n"
                        f"版本：{codex_status.get('version', '')}；命令：{codex_status.get('command', '')}"
                    )
                    return
                app._finish_codex_progress("Codex CLI 已就绪。")
                app._append_user_log("Codex CLI 已就绪。")
                app._append_log(
                    f"启动检测通过：Codex CLI 可用；版本：{codex_status.get('version', '')}；"
                    f"命令：{codex_status.get('command', '')}"
                )
                return
            if setup_status_code in REPAIRABLE_STATUS_CODES:
                progress_text = f"{setup_user_message} 可点击“修复 Codex CLI”处理。"
            elif _needs_nodejs(setup_result):
                progress_text = "Node.js 环境不可用或不完整，请先安装 Node.js。"
            else:
                progress_text = setup_user_message
            app._finish_codex_progress(progress_text)
            app._append_user_log(progress_text)
        except Exception as exc:
            app._finish_codex_progress("启动检测异常，请重试；如果仍失败，请联系管理员。")
            app._append_user_log("启动检测 Codex CLI 异常，请重试；如果仍失败，请联系管理员。")
            app._append_log(f"启动检测 Codex CLI 异常：{exc}")
        finally:
            app._set_busy("就绪")

    def start_repair(self) -> None:
        app = self.app
        if app.codex_check_running or app.codex_install_running:
            messagebox.showinfo("正在处理", "Codex 检测或修复正在进行中，请稍等。")
            return
        app._start_codex_progress("正在检查 Codex CLI 修复条件...")
        app.task_runner.run_thread(self._repair_prepare_worker)

    def _repair_prepare_worker(self) -> None:
        app = self.app
        app._set_busy("正在检查 Codex CLI 修复条件...")
        try:
            app._set_codex_progress(20, "正在检查 Codex CLI 和 Node.js 环境...")
            setup_result = codex_setup.repair_status()
            setup_status = setup_result["setup_status"]
            setup_status_code = _status_code(setup_result)
            setup_user_message = _user_message(setup_result, "Codex CLI 修复条件未满足。")
            setup_action = _software_action(setup_result)
            app._append_log("Codex CLI 修复检查结果：\n" + json.dumps(setup_status, ensure_ascii=False, indent=2))
            app._append_log(f"修复检查状态码：{setup_status_code}\n软件动作：{setup_action}")
            if _needs_nodejs(setup_result):
                app._finish_codex_progress("需要先安装 Node.js。")
                app._append_user_log(setup_user_message)
                app.task_runner.call_soon(self.prompt_nodejs_install, setup_status, from_startup=False)
                return
            if setup_status_code in REPAIRABLE_STATUS_CODES or setup_status.get("can_upgrade_codex") or setup_status.get("can_install_codex"):
                app._finish_codex_progress("可安装或升级 Codex CLI。")
                app._append_user_log("Codex CLI 可安装或升级，请按弹窗提示处理。")
                app.task_runner.call_soon(self.prompt_repair, setup_status, from_startup=False, status_code=setup_status_code)
                return
            app._finish_codex_progress(setup_user_message)
            app._append_user_log(setup_user_message)
        except Exception as exc:
            app._finish_codex_progress("修复检查异常，请重试；如果仍失败，请联系管理员。")
            app._append_user_log("Codex CLI 修复检查异常，请重试；如果仍失败，请联系管理员。")
            app._append_log(f"Codex CLI 修复检查异常：{exc}")
        finally:
            app._set_busy("就绪")

    def prompt_repair(self, setup_status: dict[str, Any], from_startup: bool = False, status_code: str = "") -> None:
        app = self.app
        if app.codex_install_running:
            return
        if not status_code:
            status_code = str(codex_setup.classify_setup_status(setup_status).get("status_code") or "")
        if status_code in NODEJS_STATUS_CODES:
            self.prompt_nodejs_install(setup_status, from_startup=from_startup)
            return
        if setup_status.get("can_upgrade_codex") or setup_status.get("can_install_codex") or status_code in REPAIRABLE_STATUS_CODES:
            npm_status = setup_status.get("npm") or {}
            codex_status = setup_status.get("codex") or {}
            has_codex = bool(codex_status.get("ok"))
            title = "升级 Codex CLI" if has_codex else "安装 Codex CLI"
            action = "升级" if has_codex else "安装"
            current = (
                f"当前 Codex：{codex_status.get('version', '')}\n"
                f"当前路径：{codex_status.get('command', '')}\n\n"
                if has_codex
                else ""
            )
            confirmed = messagebox.askyesno(
                title,
                f"{current}"
                "软件将通过 Node.js 安装工具执行以下命令，安装/升级到当前最新版：\n"
                "npm install -g @openai/codex@latest --registry=https://registry.npmjs.org\n\n"
                f"安装工具：{npm_status.get('command', '')}\n"
                f"是否现在{action}？",
            )
            if confirmed:
                self.start_install()
            else:
                app._append_user_log(f"已取消{action} Codex CLI。")
                app._append_log(f"用户取消{action} Codex CLI。")
                if from_startup:
                    app.task_runner.set_var(app.codex_progress_text, "Codex CLI 未安装；自查前需要修复。")
            return
        self.prompt_nodejs_install(setup_status, from_startup=from_startup)

    def prompt_nodejs_install(self, setup_status: dict[str, Any], from_startup: bool = False) -> None:
        app = self.app
        message = (
            "软件内置的 Codex 运行环境缺失或损坏，无法继续安装 Codex CLI。\n\n"
            "请重新安装完整的 StudyCheck 安装包；你的学习记录和配置会保留。"
        )
        app._show_error("Codex 运行环境需要修复", message)
        app._append_user_log("Codex 内置运行环境缺失，请重新安装 StudyCheck。")
        app._append_log("未找到软件内置 Node.js/npm，已停止 Codex CLI 安装流程。")
        if from_startup:
            app.task_runner.set_var(app.codex_progress_text, "Codex 运行环境缺失；请重新安装 StudyCheck。")

    def start_install(self) -> None:
        app = self.app
        if app.codex_install_running:
            messagebox.showinfo("正在处理", "Codex CLI 正在安装或升级中，请稍等。")
            return
        app.task_runner.set_attr(app, "codex_install_running", True)
        app._start_codex_progress("正在准备安装或升级 Codex CLI...")
        app.task_runner.run_thread(self._install_worker)

    def _install_worker(self) -> None:
        app = self.app
        app._set_busy("正在安装或升级 Codex CLI...")
        try:
            app._set_codex_progress(15, "正在通过 Node.js 安装工具更新 Codex CLI，预计 1-5 分钟...")

            def install_progress(message: str) -> None:
                if str(message).startswith("仍在等待"):
                    app._set_codex_progress(45, str(message))
                    app._append_user_log(str(message))
                else:
                    app._append_log(message)

            install_result = codex_setup.install_cli(progress_callback=install_progress)
            result = install_result["install_result"]
            install_status_code = _status_code(install_result)
            install_user_message = _user_message(install_result, "Codex CLI 安装/升级未完成。")
            install_action = _software_action(install_result)
            app._append_log("Codex CLI 安装/升级结果：\n" + json.dumps(result, ensure_ascii=False, indent=2))
            app._append_log(f"安装/升级状态码：{install_status_code}\n软件动作：{install_action}")
            if install_status_code in NODEJS_STATUS_CODES:
                app._finish_codex_progress("Node.js 环境不完整，请先安装 Node.js。")
                app._append_user_log(install_user_message)
                app.task_runner.call_soon(self.prompt_nodejs_install, result, from_startup=False)
            elif result.get("ok"):
                app._set_codex_progress(90, "安装/升级完成，正在复检 Codex CLI...")
                status = install_result["post_check"]
                app._append_log("Codex CLI 安装/升级后复检：\n" + json.dumps(status, ensure_ascii=False, indent=2))
                if install_status_code == "codex_command_ok":
                    app._finish_codex_progress(install_user_message)
                    app._append_user_log(install_user_message)
                    app._show_info("Codex CLI 安装/升级成功", "Codex CLI 已安装或升级，并通过命令检测。现在可以重新点击“检测”，确认 Codex 调用是否正常。")
                elif install_status_code == "codex_install_done_but_unusable":
                    app._finish_codex_progress(install_user_message)
                    app._append_user_log(install_user_message)
                    app._show_warning(
                        "安装/升级后仍不可用",
                        f"{status.get('summary', 'Codex CLI 仍不可用')}\n\n{status.get('suggestion', '')}{MANUAL_CODEX_CHECK_GUIDE}",
                    )
                else:
                    app._finish_codex_progress(install_user_message)
                    app._append_user_log(install_user_message)
                    app._show_warning("Codex CLI 安装/升级未完成", f"{install_user_message}{MANUAL_CODEX_CHECK_GUIDE}")
            else:
                app._finish_codex_progress(install_user_message)
                app._append_user_log(install_user_message)
                app._show_warning(
                    "Codex CLI 安装/升级失败",
                    f"{result.get('summary', '安装/升级失败')}\n\n"
                    f"{result.get('suggestion', '请检查网络和 Node.js 环境是否可用。')}{MANUAL_CODEX_CHECK_GUIDE}",
                )
        except Exception as exc:
            app._finish_codex_progress("安装/升级异常，请按提示处理。")
            app._append_user_log("Codex CLI 安装/升级异常，请检查网络后重试；如果仍失败，请联系管理员。")
            app._append_log(f"Codex CLI 安装/升级异常：{exc}")
            app._show_error("Codex CLI 安装/升级异常", "安装或升级过程中出现异常，请检查网络后重试；如果仍失败，请联系老师。")
        finally:
            app.task_runner.set_attr(app, "codex_install_running", False)
            app._set_busy("就绪")
