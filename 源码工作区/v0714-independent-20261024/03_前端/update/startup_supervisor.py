"""由旧启动器监护候选进程；新版本崩溃也不影响恢复执行。"""
from __future__ import annotations
import os
import subprocess
import time
import uuid
from pathlib import Path
from . import version_manager as vm
from storage.path_context import update_runtime_dir


def acquire_start_lock(base):
    """只允许一个启动器处理 pending/失败标记；子进程交接不重复拿锁。"""
    path = update_runtime_dir(base) / "launch.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    handle.seek(0)
    if path.stat().st_size == 0:
        handle.write(b"0")
        handle.flush()
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None



def supervise(base, target, arguments=(), *, popen=None, timeout=120, settle_seconds=3):
    popen = popen or subprocess.Popen
    candidate = vm.read_current(base)
    version = candidate.get("version")
    token = uuid.uuid4().hex
    env = dict(os.environ)
    env[vm.HANDOFF_ENV] = "1"
    env[vm.START_TOKEN_ENV] = token
    env[vm.BASE_ENV] = str(base)
    marker = {"version": version, "token": token, "at": vm._now_iso()}
    vm.atomic_write_json(Path(base) / vm.START_MARKER_FILE, marker)
    child = None
    error = "新版本界面在规定时间内未就绪"
    try:
        child = popen([str(target), *arguments], env=env, close_fds=True)
        until = time.monotonic() + timeout
        ready_at = None
        while time.monotonic() < until:
            if child.poll() is not None:
                error = "新版本在启动验证期间退出"
                break
            current = vm.read_current(base)
            if current.get("version") != version:
                return {"action": "superseded"}
            if current.get("last_start_token") == token:
                ready_at = ready_at or time.monotonic()
                if time.monotonic() - ready_at >= settle_seconds:
                    vm.atomic_write_json(Path(base) / vm.LAST_GOOD_FILE, current)
                    vm.clear_start_marker(base)
                    vm.cleanup_versions(base)
                    return {"action": "ready", "version": version}
            time.sleep(0.1)
    except OSError as exc:
        error = "无法启动新版本：" + str(exc)
    if child is not None and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
    try:
        restored = vm.rollback(base)
        result = {"action": "rollback", "from": version, "to": restored["version"], "error": error}
        vm.atomic_write_json(update_runtime_dir(base) / "recovery_result.json", result)
        fallback_token = uuid.uuid4().hex
        env[vm.START_TOKEN_ENV] = fallback_token
        vm.atomic_write_json(Path(base) / vm.START_MARKER_FILE, {
            "version": restored["version"], "token": fallback_token, "at": vm._now_iso(),
        })
        # One fallback launch only, with its own marker so a newer old version
        # does not create a second supervisor and collide with our startup lock.
        recovered = popen([restored["exe"], *arguments], env=env, close_fds=True)
        until = time.monotonic() + timeout
        recovered_ready_at = None
        while time.monotonic() < until:
            if recovered.poll() is not None:
                raise OSError("旧版本启动后立即退出，需要人工检查")
            state = vm.read_current(base)
            # Legacy releases acknowledge readiness by clearing the marker;
            # current releases additionally bind the acknowledgement to a token.
            ready = (state.get("version") == restored["version"] and
                     (state.get("last_start_token") == fallback_token or
                      (not (Path(base) / vm.START_MARKER_FILE).exists() and state.get("last_start_ok_at"))))
            if ready:
                recovered_ready_at = recovered_ready_at or time.monotonic()
                if time.monotonic() - recovered_ready_at >= settle_seconds:
                    return result
            time.sleep(0.1)
        recovered.terminate()
        try:
            recovered.wait(timeout=5)
        except subprocess.TimeoutExpired:
            recovered.kill()
            recovered.wait(timeout=5)
        raise OSError("旧版本未完成启动验证，需要人工检查")
    except (vm.VersionManagerError, OSError) as exc:
        result = {"action": "recovery_failed", "from": version, "error": error + "；" + str(exc)}
        vm.atomic_write_json(update_runtime_dir(base) / "recovery_result.json", result)
        return result
