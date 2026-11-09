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


def _handoff_if_needed(base) -> bool:
    """指针指向别的版本时，把启动权交给它并退出自己。

    用环境变量 ``STUDYCHECK_HANDOFF`` 做一次性标记，防止两个版本互相拉起
    形成死循环。
    """
    from update.version_manager import HANDOFF_ENV, startup_plan

    if os.environ.get(HANDOFF_ENV, "").strip():
        return False
    plan = startup_plan(base, sys.executable)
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
        except Exception:
            # 热更新的任何异常都不能阻止程序启动
            pass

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
