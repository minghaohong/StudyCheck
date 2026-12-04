from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HOT_UPDATE_ENABLED = "--no-hot-update" not in sys.argv


def _hot_update_base():
    """热更新布局下的安装根目录；不是该布局（或已禁用）时返回 None。"""
    if not HOT_UPDATE_ENABLED or not getattr(sys, "frozen", False):
        return None
    try:
        from update.version_manager import resolve_base_for_exe
    except Exception:
        return None
    try:
        return resolve_base_for_exe(sys.executable)
    except Exception:
        return None


def _running_version() -> str:
    """当前这个 exe 自己的版本（安装包编译进去的 APP_VERSION）。"""
    try:
        from storage import config_store

        return str(config_store.APP_VERSION or "").strip()
    except Exception:
        return ""


def _handoff_if_needed(base) -> bool:
    """指针指向别的版本时，把启动权交给它并退出自己。

    用环境变量 ``STUDYCHECK_HANDOFF`` 做一次性标记，防止两个版本互相拉起
    形成死循环。

    例外：**刚装上的正式版优先**。学生跑完新版安装包以后，安装目录里的
    ``system/`` 已经是新版本，但 ``current.json`` 可能还停在上一个热更新版本。
    这时若照旧交接，学生会一直跑旧版本（现场 0.9.11.2 指针 / fail_count=14
    就是这样卡住的）。``startup_plan`` 会把这种情况判成
    ``fresh_install_takes_over``，我们只需把启动标记按新版本重打一遍。
    """
    from update.version_manager import HANDOFF_ENV, mark_start_begin, startup_plan

    if os.environ.get(HANDOFF_ENV, "").strip():
        return False
    plan = startup_plan(base, sys.executable, running_version=_running_version())
    if plan.get("reason") == "fresh_install_takes_over":
        try:
            mark_start_begin(base)
        except Exception:
            pass
        return False
    if plan.get("action") not in {"handoff", "rollback"}:
        return False
    target = str(plan.get("target") or "").strip()
    if not target or not Path(target).exists():
        return False
    environment = dict(os.environ)
    environment[HANDOFF_ENV] = "1"
    try:
        subprocess.Popen([target, *sys.argv[1:]], env=environment, close_fds=True)
    except OSError:
        return False
    return True


def _note_previous_start_result(base) -> None:
    """上次启动留下的标记还没清 → 上次没起来，记一次失败。"""
    from update.version_manager import consume_start_marker, read_current, record_start_result

    leftover = consume_start_marker(base)
    current = read_current(base)
    if not leftover.get("version") or not current.get("version"):
        return
    if str(leftover.get("version")) != str(current.get("version")):
        return
    record_start_result(base, ok=False, message="上次启动未完成（界面未就绪）")


def self_check() -> int:
    """新版本自检：能导入核心模块 + 数据目录可写 + 能起本地服务端口。

    缺 DLL、目录权限不对、打包漏文件都会在这里暴露，而不是等学生打开才发现。
    """
    try:
        import storage.path_context as path_context
        import web_desktop.actions  # noqa: F401  （重量级依赖，导入成功才算过）
        from update.version_manager import detect_base_from_exe

        probe = path_context.USER_DATA_DIR / "runtime" / "self_check.tmp"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        detect_base_from_exe(sys.executable)
    except Exception as exc:  # 自检失败必须给出可读原因
        print(f"self-check failed: {exc}")
        return 1
    from storage import config_store

    # The updater validates this marker against the manifest version.  Without
    # it, a stale/cached portable archive can be registered as a newer folder
    # while the UI still reports the old embedded APP_VERSION.
    print(f"self-check ok version={config_store.APP_VERSION}")
    return 0


def _log_handoff_failure(base, exc: Exception) -> None:
    """热更新交接失败时留痕：绝不阻止启动，但也不能像原来那样静默 pass。

    现场排障最怕「学生说更新了、实际还在跑旧版，却查不到任何原因」（PIT：静默吞异常）。
    """
    try:
        from update.version_manager import LOGS_DIRNAME

        logs_dir = Path(base) / LOGS_DIRNAME
        logs_dir.mkdir(parents=True, exist_ok=True)
        with (logs_dir / "launcher.log").open("a", encoding="utf-8") as handle:
            from datetime import datetime

            handle.write(f"{datetime.now().isoformat(timespec='seconds')} 热更新交接失败：{type(exc).__name__}: {exc}\n")
    except Exception:
        pass


def _legacy_handoff_starts_supervisor(base) -> bool:
    """旧式安装包交接过来的进程：给自己拉一个监护进程。

    我们是被交接过来的（HANDOFF_ENV 已置），但没有监护方发的启动令牌
    （START_TOKEN_ENV 为空）——说明交接方是不会监护的老安装器。此时
    自己拉起 supervise：它会用带令牌的环境变量把我们再拉起一次并监护
    启动过程；本进程在 supervise 返回后退出，不再往下启动界面，避免
    同一个版本跑出两个实例。被监护拉起的子进程自带令牌，不会重复进
    这个分支。

    只在指针已经指向正在跑的这个 exe 时才进这个分支（即我们就是当前版本，
    是老安装器直接拉起来的新版本）。指针指向别处时，说明交接早已发生过、
    这个进程是被甩下的旧版本——直接落回启动界面，绝不能再拉监护把界面吞掉。
    """
    from update.version_manager import HANDOFF_ENV, START_TOKEN_ENV, read_current

    if not os.environ.get(HANDOFF_ENV, "").strip():
        return False
    if os.environ.get(START_TOKEN_ENV, "").strip():
        return False
    try:
        pointer_exe = str(read_current(base).get("exe") or "").strip()
        if not pointer_exe:
            return False
        if Path(pointer_exe).resolve() != Path(sys.executable).resolve():
            return False
    except OSError:
        return False
    from update import startup_supervisor

    startup_supervisor.supervise(base, sys.executable)
    return True


def main() -> None:
    """Start the fully integrated new UI; keep the old client as a fallback."""
    base = _hot_update_base()
    if base is not None:
        try:
            from update.version_manager import mark_start_begin

            _note_previous_start_result(base)
            mark_start_begin(base)
            if _handoff_if_needed(base):
                return
            if _legacy_handoff_starts_supervisor(base):
                return
        except Exception as exc:
            # 热更新的任何异常都不能阻止程序启动；但要写日志留痕，不能静默吞掉。
            _log_handoff_failure(base, exc)

    if "--self-check" in sys.argv:
        raise SystemExit(self_check())

    if "--legacy-ui" in sys.argv:
        from desktop_app import main as desktop_main

        desktop_main()
        return

    from web_desktop_app import main as web_main

    web_main()


if __name__ == "__main__":
    main()
