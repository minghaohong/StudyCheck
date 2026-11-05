from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from storage import config_store, path_context


CHECK_CONTENT = b"StudyCheck storage check"


class StartupStorageCheckError(RuntimeError):
    pass


def _normalized_install_dir(value: str | Path) -> str:
    return os.path.normcase(str(Path(value).resolve(strict=False)))


def _load_check_passed(
    state_path: Path,
    app_version: str | None = None,
    install_dir: str | Path | None = None,
) -> bool:
    try:
        state: Any = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(state, dict) or state.get("storage_check_passed") is not True:
        return False
    # Older builds stored only the boolean. They are no longer read from the
    # old system path, but remain readable when an explicit legacy path is used
    # by migration/tests.
    stored_version = str(state.get("app_version") or "").strip()
    if app_version:
        if stored_version != app_version:
            return False
    if install_dir is not None:
        stored_install_dir = str(state.get("install_dir") or "").strip()
        if not stored_install_dir:
            return False
        return _normalized_install_dir(stored_install_dir) == _normalized_install_dir(install_dir)
    return True


def _message(summary: str, user_data_dir: Path) -> str:
    return (
        f"{summary}，软件暂时不能启动。\n\n"
        f"数据目录：{user_data_dir}\n\n"
        "请关闭可能正在使用此目录的程序后重新打开软件；如果仍然失败，请联系管理员。"
    )


def ensure_startup_storage_ready(
    user_data_dir: Path | None = None,
    state_path: Path | None = None,
    app_version: str | None = None,
    install_dir: str | Path | None = None,
) -> bool:
    """Check one basic file round trip once per version and install location.

    The default production state path includes the current app version. An
    explicitly supplied state path keeps the legacy boolean-only format for
    compatibility with older callers and isolated tests.
    """
    state_path_was_explicit = state_path is not None
    user_data_dir = Path(user_data_dir or path_context.USER_DATA_DIR)
    state_path = Path(state_path or path_context.STARTUP_STATE_PATH)
    effective_version = str(app_version or config_store.APP_VERSION or "").strip()
    check_version = effective_version if (not state_path_was_explicit or app_version is not None) else None
    effective_install_dir = _normalized_install_dir(install_dir or path_context.PACKAGE_DIR)
    check_install_dir = effective_install_dir if (not state_path_was_explicit or install_dir is not None) else None
    if _load_check_passed(state_path, check_version, check_install_dir):
        return False

    check_path = user_data_dir / f".studycheck-storage-check-{uuid.uuid4().hex}.tmp"
    try:
        try:
            user_data_dir.mkdir(parents=True, exist_ok=True)
            check_path.touch(exist_ok=False)
        except OSError as exc:
            raise StartupStorageCheckError(_message("软件无法在数据目录创建测试文件", user_data_dir)) from exc

        try:
            check_path.write_bytes(CHECK_CONTENT)
        except OSError as exc:
            raise StartupStorageCheckError(_message("软件无法在数据目录写入测试文件", user_data_dir)) from exc

        try:
            saved_content = check_path.read_bytes()
        except OSError as exc:
            raise StartupStorageCheckError(_message("软件无法读取刚刚保存的测试文件", user_data_dir)) from exc
        if saved_content != CHECK_CONTENT:
            raise StartupStorageCheckError(_message("软件保存的数据与读取结果不一致", user_data_dir))

        try:
            check_path.unlink()
        except OSError as exc:
            raise StartupStorageCheckError(_message("软件无法清理数据目录中的测试文件", user_data_dir)) from exc

        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state = {"storage_check_passed": True}
            if not state_path_was_explicit or app_version is not None:
                state["app_version"] = effective_version
            if not state_path_was_explicit or install_dir is not None:
                state["install_dir"] = effective_install_dir
            state_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            raise StartupStorageCheckError("软件无法保存启动检查结果，暂时不能启动。请联系管理员。") from exc
        return True
    finally:
        if check_path.exists():
            try:
                check_path.unlink()
            except OSError:
                pass
