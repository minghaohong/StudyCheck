from __future__ import annotations

import os
import json
import re
import shutil
import subprocess
import time
import uuid
import queue
import threading
from pathlib import Path
from typing import Any, Callable

from storage import path_context


ProgressCallback = Callable[[str], None]
NODEJS_DOWNLOAD_URL = "https://nodejs.org/"
CODEX_INVOCATION_LOG_PATH = path_context.LOGS_DIR / "codex_invocations.jsonl"
CODEX_NPM_PACKAGE = "@openai/codex"
NPM_REGISTRY_URL = "https://registry.npmjs.org"
PORTABLE_NODE_DIR = path_context.SYSTEM_RUNTIME_DIR / "node"
APP_CODEX_PREFIX = path_context.USER_RUNTIME_DIR / "codex-cli"


class CodexProcessCancelled(RuntimeError):
    """Raised when the user cancels a running Codex CLI process."""


def _version_tuple(text: str) -> tuple[int, int, int] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", str(text or ""))
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def _version_text(parts: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in parts)

def _latest_version_warning(version_output: str, latest_output: str) -> str:
    version = _version_tuple(version_output)
    latest = _version_tuple(latest_output)
    if version is None or latest is None:
        return ""
    if version < latest:
        return f"当前 Codex CLI 版本 {_version_text(version)} 不是最新版本，npm 当前最新版本是 {_version_text(latest)}。请点击“修复 Codex CLI”升级后再检测。"
    return ""


def check_codex_latest_version(root: Path) -> dict[str, Any]:
    npm_command = find_npm_command()
    if not npm_command:
        return {
            "ok": False,
            "version": "",
            "error": "npm not found",
            "command": "",
        }
    command = npm_command + ["view", CODEX_NPM_PACKAGE, "version", f"--registry={NPM_REGISTRY_URL}"]
    try:
        completed = subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=20,
            encoding="utf-8",
            errors="replace",
            env=_subprocess_env(),
            **subprocess_window_options(),
        )
    except OSError as exc:
        return {
            "ok": False,
            "version": "",
            "error": str(exc),
            "command": " ".join(command),
        }
    output = (completed.stdout or completed.stderr or "").strip()
    return {
        "ok": completed.returncode == 0 and _version_tuple(output) is not None,
        "version": output,
        "error": "" if completed.returncode == 0 else output,
        "command": " ".join(command),
    }


def _safe_command_for_log(command: list[str]) -> list[str]:
    safe = list(command)
    for index, value in enumerate(safe):
        lowered = str(value).lower()
        if lowered in {"--api-key", "--token", "--auth-token"} and index + 1 < len(safe):
            safe[index + 1] = "<redacted>"
    return safe


def _write_codex_invocation_log(entry: dict[str, Any]) -> None:
    try:
        CODEX_INVOCATION_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with CODEX_INVOCATION_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _terminate_process_tree(process: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **subprocess_window_options(),
        )
    else:
        process.kill()


def codex_candidate_paths() -> list[Path]:
    candidates: list[Path] = []
    if os.name == "nt":
        home = Path.home()
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        localappdata = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        candidates.extend(
            [
                appdata / "npm" / "codex.cmd",
                appdata / "npm" / "codex.exe",
                localappdata / "Microsoft" / "WindowsApps" / "codex.exe",
                localappdata / "Microsoft" / "WindowsApps" / "codex.cmd",
            ]
        )
        # Codex Desktop ships a native CLI in a versioned user-local folder.
        # Prefer it over stale npm shims (for example a Hermes-owned codex.cmd
        # whose optional win32 package was removed during an npm upgrade).
        try:
            candidates.extend((localappdata / "OpenAI" / "Codex" / "bin").glob("*/codex.exe"))
        except OSError:
            pass
        # StudyCheck 自带的 hermes node 目录也放了一份 codex.cmd（运行日志里出现过）。
        candidates.append(localappdata / "hermes" / "node" / "codex.cmd")
        candidates.extend([APP_CODEX_PREFIX / "codex.exe", APP_CODEX_PREFIX / "codex.cmd"])
        windows_apps = program_files / "WindowsApps"
        try:
            candidates.extend(windows_apps.glob("OpenAI.Codex_*\\app\\resources\\codex.exe"))
            candidates.extend(windows_apps.glob("OpenAI.Codex_*\\app\\resources\\codex.cmd"))
        except OSError:
            pass
        # 新版 Codex CLI（Rust 版）真实安装位置：用户目录内的 .codex
        candidates.extend(
            [
                home / ".codex" / ".sandbox-bin" / "codex.exe",
                home / ".codex" / "bin" / "codex.exe",
            ]
        )
        try:
            candidates.extend((home / ".codex" / "versions").glob("*/codex.exe"))
        except OSError:
            pass
    return candidates


def subprocess_window_options() -> dict[str, Any]:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _nodejs_dir_from_npm() -> Path | None:
    npm_command = find_npm_command()
    if npm_command:
        npm_path = Path(npm_command[0])
        if (npm_path.parent / "node.exe").exists():
            return npm_path.parent
    return None


def _windows_nodejs_dirs() -> list[Path]:
    if os.name == "nt":
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        return [program_files / "nodejs", program_files_x86 / "nodejs"]
    return []


def _nodejs_runtime_dir() -> Path | None:
    node_command = find_node_command()
    if node_command:
        node_path = Path(node_command[0])
        if node_path.exists():
            return node_path.parent
    npm_dir = _nodejs_dir_from_npm()
    if npm_dir is not None:
        return npm_dir
    for candidate in _windows_nodejs_dirs():
        if (candidate / "node.exe").exists():
            return candidate
    return None


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    nodejs_dir = _nodejs_runtime_dir()
    if nodejs_dir is None:
        return env
    path_parts = [part for part in env.get("PATH", "").split(os.pathsep) if part]
    existing = {part.lower() for part in path_parts}
    nodejs_text = str(nodejs_dir)
    if nodejs_text.lower() not in existing:
        env["PATH"] = os.pathsep.join([nodejs_text, *path_parts])
    env["npm_config_prefix"] = str(APP_CODEX_PREFIX)
    return env


def codex_process_options() -> dict[str, Any]:
    options = subprocess_window_options()
    if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        options["creationflags"] = options.get("creationflags", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
    return options


def find_codex_command() -> list[str] | None:
    """Return a Windows-safe Codex command."""
    if os.name == "nt":
        for candidate_path in codex_candidate_paths():
            if candidate_path.exists() and _codex_candidate_works(candidate_path):
                return [str(candidate_path)]
    candidates = ["codex.cmd", "codex.exe", "codex"] if os.name == "nt" else ["codex"]
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return [found]
    for candidate_path in codex_candidate_paths():
        if candidate_path.exists():
            return [str(candidate_path)]
    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["where.exe", "codex"],
                capture_output=True,
                text=True,
                timeout=10,
                encoding="utf-8",
                errors="replace",
                **subprocess_window_options(),
            )
            for line in (completed.stdout or "").splitlines():
                path = Path(line.strip())
                if path.suffix.lower() in {".cmd", ".exe"} and path.exists():
                    return [str(path)]
        except OSError:
            pass
    return None


def _codex_candidate_works(path: Path) -> bool:
    """Reject stale command shims before selecting the CLI used for real work."""
    try:
        completed = subprocess.run(
            [str(path), "--version"],
            capture_output=True,
            text=True,
            timeout=12,
            encoding="utf-8",
            errors="replace",
            **subprocess_window_options(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def find_node_command() -> list[str] | None:
    portable_node = PORTABLE_NODE_DIR / ("node.exe" if os.name == "nt" else "bin/node")
    if portable_node.exists():
        return [str(portable_node)]
    candidates = ["node.exe", "node"] if os.name == "nt" else ["node"]
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return [found]
    npm_dir = _nodejs_dir_from_npm()
    if npm_dir is not None:
        node_path = npm_dir / ("node.exe" if os.name == "nt" else "node")
        if node_path.exists():
            return [str(node_path)]
    for candidate_dir in _windows_nodejs_dirs():
        node_path = candidate_dir / "node.exe"
        if node_path.exists():
            return [str(node_path)]
    return None


def find_npm_command() -> list[str] | None:
    portable_npm = PORTABLE_NODE_DIR / ("npm.cmd" if os.name == "nt" else "bin/npm")
    if portable_npm.exists():
        return [str(portable_npm)]
    candidates = ["npm.cmd", "npm.exe", "npm"] if os.name == "nt" else ["npm"]
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return [found]
    if os.name == "nt":
        home = Path.home()
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        candidates_paths = [
            appdata / "npm" / "npm.cmd",
            program_files / "nodejs" / "npm.cmd",
            program_files_x86 / "nodejs" / "npm.cmd",
        ]
        for candidate_path in candidates_paths:
            if candidate_path.exists():
                return [str(candidate_path)]
    return None


def check_node_available(root: Path, nodejs_url: str = NODEJS_DOWNLOAD_URL) -> dict[str, Any]:
    command = find_node_command()
    if not command:
        return {
            "ok": False,
            "summary": "未找到 Node.js。",
            "command": "",
            "version": "",
            "suggestion": "请先安装 Node.js LTS。安装完成后重新打开本软件，再安装或升级 Codex CLI。",
            "nodejs_url": nodejs_url,
        }
    try:
        completed = subprocess.run(
            command + ["--version"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=20,
            encoding="utf-8",
            errors="replace",
            env=_subprocess_env(),
            **subprocess_window_options(),
        )
    except OSError as exc:
        return {
            "ok": False,
            "summary": "Node.js 无法启动。",
            "command": " ".join(command),
            "version": "",
            "error": str(exc),
            "suggestion": "请重新安装 Node.js LTS，或确认 node 可以在命令行运行。",
            "nodejs_url": nodejs_url,
        }
    output = (completed.stdout or completed.stderr or "").strip()
    return {
        "ok": completed.returncode == 0,
        "summary": "Node.js 可用。" if completed.returncode == 0 else "Node.js 返回异常。",
        "command": " ".join(command),
        "version": output,
        "error": "" if completed.returncode == 0 else output,
        "suggestion": "" if completed.returncode == 0 else "请重新安装 Node.js LTS，或确认 node 可以在命令行运行。",
        "nodejs_url": nodejs_url,
    }


def check_npm_available(root: Path, nodejs_url: str = NODEJS_DOWNLOAD_URL) -> dict[str, Any]:
    command = find_npm_command()
    if not command:
        return {
            "ok": False,
            "summary": "Node.js 环境不完整：未找到 npm。",
            "command": "",
            "version": "",
            "suggestion": "请先安装 Node.js LTS。安装完成后重新打开本软件，再安装或升级 Codex CLI。",
            "nodejs_url": nodejs_url,
        }
    try:
        completed = subprocess.run(
            command + ["--version"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=20,
            encoding="utf-8",
            errors="replace",
            env=_subprocess_env(),
            **subprocess_window_options(),
        )
    except OSError as exc:
        return {
            "ok": False,
            "summary": "Node.js 环境不完整：npm 无法启动。",
            "command": " ".join(command),
            "version": "",
            "error": str(exc),
            "suggestion": "请重新安装 Node.js LTS，或确认 npm 已加入 PATH。",
            "nodejs_url": nodejs_url,
        }
    output = (completed.stdout or completed.stderr or "").strip()
    return {
        "ok": completed.returncode == 0,
        "summary": "Node.js 安装工具可用。" if completed.returncode == 0 else "Node.js 安装工具返回异常。",
        "command": " ".join(command),
        "version": output,
        "error": "" if completed.returncode == 0 else output,
        "suggestion": "" if completed.returncode == 0 else "请重新安装 Node.js LTS，或确认 npm 可以在命令行运行。",
        "nodejs_url": nodejs_url,
    }


def check_available(root: Path) -> dict[str, Any]:
    command = find_codex_command()
    if not command:
        searched = [str(path) for path in codex_candidate_paths()]
        return {
            "ok": False,
            "summary": "未找到 Codex CLI。",
            "command": "",
            "version": "",
            "searched": searched,
            "suggestion": "请先安装 Codex CLI，并确认命令行里可以运行 codex --version。若刚安装过，请重新打开本软件或重启电脑刷新 PATH。",
        }
    try:
        completed = subprocess.run(
            command + ["--version"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=20,
            encoding="utf-8",
            errors="replace",
            env=_subprocess_env(),
            **subprocess_window_options(),
        )
    except OSError as exc:
        return {
            "ok": False,
            "summary": "Codex CLI 无法启动。",
            "command": " ".join(command),
            "command_list": command,
            "version": "",
            "error": str(exc),
            "suggestion": "如果命令行可以运行，请检查 PATH 中是否存在不可执行的 codex 文件；程序会优先尝试 codex.cmd。",
        }
    output = (completed.stdout or completed.stderr or "").strip()
    version_warning = ""
    return {
        "ok": completed.returncode == 0,
        "summary": "Codex CLI 可用。" if completed.returncode == 0 else "Codex CLI 返回异常。",
        "command": " ".join(command),
        "command_list": command,
        "version": output,
        "version_warning": version_warning,
        "version_below_recommended": bool(version_warning),
        "latest_version": "",
        "error": "" if completed.returncode == 0 else output,
        "suggestion": "" if completed.returncode == 0 else "Codex 命令入口存在但版本检测失败，请点击“修复 Codex CLI”重新安装或升级。",
    }


def setup_status(root: Path, nodejs_url: str = NODEJS_DOWNLOAD_URL) -> dict[str, Any]:
    codex_status = check_available(root=root)
    node_status = check_node_available(root=root, nodejs_url=nodejs_url)
    npm_status = check_npm_available(root=root, nodejs_url=nodejs_url)
    latest_status = check_codex_latest_version(root=root) if codex_status.get("ok") and npm_status.get("ok") else {}
    if codex_status.get("ok") and latest_status.get("ok"):
        version_warning = _latest_version_warning(
            str(codex_status.get("version") or ""),
            str(latest_status.get("version") or ""),
        )
        codex_status = dict(codex_status)
        codex_status["version_warning"] = version_warning
        codex_status["version_below_recommended"] = bool(version_warning)
        codex_status["latest_version"] = str(latest_status.get("version") or "")
    nodejs_environment_ok = bool(node_status.get("ok") and npm_status.get("ok"))
    can_install = (not codex_status.get("ok")) and nodejs_environment_ok
    can_upgrade = bool(codex_status.get("ok") and nodejs_environment_ok)
    needs_node = not nodejs_environment_ok
    return {
        "ok": bool(codex_status.get("ok")),
        "codex": codex_status,
        "node": node_status,
        "npm": npm_status,
        "codex_latest": latest_status,
        "nodejs_environment_ok": nodejs_environment_ok,
        "can_install_codex": can_install,
        "can_upgrade_codex": can_upgrade,
        "needs_nodejs": needs_node,
        "nodejs_url": nodejs_url,
        "install_command": (
            "npm install -g @openai/codex@latest "
            f"--prefix={APP_CODEX_PREFIX} --registry=https://registry.npmjs.org"
        ),
        "summary": codex_status.get("summary")
        if codex_status.get("ok")
        else (
            "未找到 Codex CLI，但 Node.js 环境可用，可以安装 Codex CLI 最新版。"
            if can_install
            else "未找到 Codex CLI，且 Node.js 环境不可用或不完整，需要先安装 Node.js。"
        ),
    }


def install_cli_with_npm(
    progress_callback: ProgressCallback | None = None,
    timeout: int = 300,
    root: Path | None = None,
    nodejs_url: str = NODEJS_DOWNLOAD_URL,
) -> dict[str, Any]:
    root = root or Path.cwd()
    timeout_seconds = max(1, int(timeout))
    npm_command = find_npm_command()
    if not npm_command:
        return {
            "ok": False,
            "summary": "无法安装或升级 Codex CLI：Node.js 环境不完整，未找到 npm。",
            "command": "",
            "stdout": "",
            "stderr": "",
            "suggestion": "请先安装 Node.js LTS，安装完成后重新打开本软件。",
            "nodejs_url": nodejs_url,
        }
    command = npm_command + [
        "install",
        "-g",
        "@openai/codex@latest",
        f"--prefix={APP_CODEX_PREFIX}",
        "--registry=https://registry.npmjs.org",
    ]
    if progress_callback:
        progress_callback(f"开始执行：{' '.join(command)}；最长等待 {timeout_seconds} 秒。")
    try:
        process = subprocess.Popen(
            command,
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_subprocess_env(),
            **subprocess_window_options(),
        )
    except OSError as exc:
        return {
            "ok": False,
            "summary": "Node.js 安装工具启动失败，无法安装或升级 Codex CLI。",
            "command": " ".join(command),
            "stdout": "",
            "stderr": str(exc),
            "suggestion": "请确认 npm 可以在命令行运行，或重新安装 Node.js LTS。",
            "nodejs_url": nodejs_url,
        }
    output_lines: list[str] = []
    started = time.time()
    last_output_at = started
    last_wait_notice_at = started
    output_queue: queue.Queue[str] = queue.Queue()

    def reader() -> None:
        try:
            assert process.stdout is not None
            while True:
                line = process.stdout.readline()
                if line == "":
                    break
                output_queue.put(line)
        except Exception as exc:
            output_queue.put(f"\n[read npm output failed: {exc}]\n")

    stdout_thread = threading.Thread(target=reader, daemon=True)
    stdout_thread.start()

    def drain_output() -> None:
        nonlocal last_output_at
        while True:
            try:
                line = output_queue.get_nowait()
            except queue.Empty:
                break
            clean_line = line.rstrip()
            if not clean_line:
                continue
            output_lines.append(clean_line)
            last_output_at = time.time()
            if progress_callback:
                progress_callback(clean_line)

    try:
        while True:
            drain_output()
            now = time.time()
            if process.poll() is not None:
                stdout_thread.join(timeout=1)
                drain_output()
                break
            if now - started > timeout_seconds:
                _terminate_process_tree(process)
                try:
                    process.wait(timeout=5)
                except Exception:
                    pass
                stdout_thread.join(timeout=1)
                drain_output()
                return {
                    "ok": False,
                    "summary": "安装或升级 Codex CLI 超时。",
                    "command": " ".join(command),
                    "stdout": "\n".join(output_lines),
                    "stderr": "",
                    "suggestion": f"安装已超过 {timeout_seconds} 秒，软件已自动停止本次更新。请检查网络是否能访问 npm，或稍后重试。",
                }
            if now - last_output_at >= 30 and now - last_wait_notice_at >= 30:
                last_wait_notice_at = now
                if progress_callback:
                    elapsed = int(now - started)
                    progress_callback(
                        f"仍在等待 Node.js 安装工具返回结果，已等待 {elapsed} 秒；"
                        "如果网络较慢，这是正常的，请不要关闭软件。"
                    )
                continue
            else:
                time.sleep(0.2)
        return_code = process.wait(timeout=5)
    except Exception as exc:
        return {
            "ok": False,
            "summary": "安装或升级 Codex CLI 过程中发生异常。",
            "command": " ".join(command),
            "stdout": "\n".join(output_lines),
            "stderr": str(exc),
            "suggestion": "请检查网络、npm 配置和系统权限后重试。",
        }
    final_status = check_available(root=root)
    ok = return_code == 0 and bool(final_status.get("ok"))
    return {
        "ok": ok,
        "summary": "Codex CLI 安装或升级成功。" if ok else "Node.js 安装工具执行完成，但 Codex CLI 仍不可用。",
        "command": " ".join(command),
        "return_code": return_code,
        "stdout": "\n".join(output_lines),
        "stderr": "",
        "codex": final_status,
        "suggestion": "" if ok else "请关闭并重新打开本软件；如果仍失败，请在命令行运行 npm install -g @openai/codex@latest --registry=https://registry.npmjs.org 查看完整错误。",
    }


def run_codex_process(
    command: list[str],
    *,
    cwd: Path,
    timeout: int,
    input_text: str | None = None,
    cancel_event: Any | None = None,
) -> subprocess.CompletedProcess[str]:
    invocation_id = uuid.uuid4().hex[:12]
    started = time.time()
    _write_codex_invocation_log(
        {
            "event": "start",
            "id": invocation_id,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "cwd": str(cwd),
            "command": _safe_command_for_log(command),
            "timeout": timeout,
            "input_chars": len(input_text or ""),
            "executable": command[0] if command else "",
            "userprofile": os.environ.get("USERPROFILE", ""),
            "appdata": os.environ.get("APPDATA", ""),
            "codex_home_set": bool(os.environ.get("CODEX_HOME")),
            "openai_api_key_set": bool(os.environ.get("OPENAI_API_KEY")),
        }
    )
    process = subprocess.Popen(
        command,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.PIPE if input_text is not None else None,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_subprocess_env(),
        **codex_process_options(),
    )
    if input_text is not None and process.stdin is not None:
        try:
            process.stdin.write(input_text)
            process.stdin.close()
            process.stdin = None
        except BrokenPipeError:
            pass

    output_queue: queue.Queue[tuple[str, str]] = queue.Queue()
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def reader(stream: Any, name: str) -> None:
        if stream is None:
            return
        try:
            while True:
                chunk = stream.readline()
                if chunk == "":
                    break
                output_queue.put((name, chunk))
        except Exception as exc:
            output_queue.put((name, f"\n[read {name} failed: {exc}]\n"))

    stdout_thread = threading.Thread(target=reader, args=(process.stdout, "stdout"), daemon=True)
    stderr_thread = threading.Thread(target=reader, args=(process.stderr, "stderr"), daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    def drain_output() -> None:
        while True:
            try:
                name, chunk = output_queue.get_nowait()
            except queue.Empty:
                break
            if name == "stdout":
                stdout_chunks.append(chunk)
            else:
                stderr_chunks.append(chunk)

    def captured_output() -> tuple[str, str]:
        drain_output()
        return "".join(stdout_chunks), "".join(stderr_chunks)

    while True:
        if cancel_event is not None and cancel_event.is_set():
            _terminate_process_tree(process)
            try:
                process.wait(timeout=5)
            except Exception:
                pass
            stdout, stderr = captured_output()
            _write_codex_invocation_log(
                {
                    "event": "cancelled",
                    "id": invocation_id,
                    "duration_seconds": round(time.time() - started, 2),
                    "pid": process.pid,
                    "stdout_tail": stdout[-3000:],
                    "stderr_tail": stderr[-3000:],
                    "has_503": "503" in (stdout + stderr),
                }
            )
            raise CodexProcessCancelled("用户已取消本次 Codex 自查。")

        remaining = timeout - (time.time() - started)
        if remaining <= 0:
            _terminate_process_tree(process)
            try:
                process.wait(timeout=5)
            except Exception:
                pass
            stdout, stderr = captured_output()
            _write_codex_invocation_log(
                {
                    "event": "timeout",
                    "id": invocation_id,
                    "duration_seconds": round(time.time() - started, 2),
                    "pid": process.pid,
                    "return_code": process.returncode,
                    "stdout_tail": (stdout or "")[-3000:],
                    "stderr_tail": (stderr or "")[-3000:],
                    "has_503": "503" in ((stdout or "") + (stderr or "")),
                }
            )
            raise subprocess.TimeoutExpired(command, timeout, output=stdout, stderr=stderr)
        if process.poll() is not None:
            try:
                process.wait(timeout=5)
            except Exception:
                pass
            stdout_thread.join(timeout=1)
            stderr_thread.join(timeout=1)
            stdout, stderr = captured_output()
            break
        time.sleep(min(0.2, remaining))
    _write_codex_invocation_log(
        {
            "event": "finish",
            "id": invocation_id,
            "duration_seconds": round(time.time() - started, 2),
            "pid": process.pid,
            "return_code": process.returncode,
            "stdout_tail": (stdout or "")[-3000:],
            "stderr_tail": (stderr or "")[-3000:],
            "has_503": "503" in ((stdout or "") + (stderr or "")),
        }
    )
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
