from __future__ import annotations

import os
import sys
from pathlib import Path


def system_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1] / "system"


def package_dir() -> Path:
    return system_dir().parent


def hot_update_base() -> Path | None:
    """热更新布局下的安装根目录。

    程序装在 ``<base>/versions/<版本>/system/`` 时，版本目录每次更新都会变。
    如果还按「exe 的上一级」找数据，换一次版本学生数据就换一次地方——
    表现为作业、答案、下载的视频全没了。这里认出 ``versions`` 这一层，
    把数据固定到 ``<base>/user_data``。
    """
    if not getattr(sys, "frozen", False):
        return None
    try:
        from update.version_manager import detect_base_from_exe
    except Exception:
        return None
    try:
        return detect_base_from_exe(sys.executable)
    except Exception:
        return None


SYSTEM_DIR = system_dir()
PACKAGE_DIR = package_dir()
HOT_UPDATE_BASE = hot_update_base()


def _has_student_data(root: Path) -> bool:
    if (root / "data" / "learning_progress.json").is_file() or (root / "data" / "homework.db").is_file():
        return True
    if (root / "config" / "ui_state.json").is_file():
        return True
    for folder in (root / "imports", root / "downloads"):
        try:
            if folder.is_dir() and any(folder.iterdir()):
                return True
        except OSError:
            continue
    return False


def _registered_install_dir() -> Path | None:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\StudyCheck") as key:
            value, _ = winreg.QueryValueEx(key, "InstallDir")
        return Path(str(value)).expanduser().resolve(strict=False) if str(value).strip() else None
    except (ImportError, OSError, ValueError):
        return None


def _hot_user_data_dir(base: Path, registered_install: Path | None = None) -> Path:
    current = base / "user_data"
    if _has_student_data(current):
        return current
    old_install = registered_install if registered_install is not None else _registered_install_dir()
    if old_install is None or old_install == base or not (old_install / "system" / "StudyCheck.exe").is_file():
        return current
    old_data = old_install / "user_data"
    return old_data if _has_student_data(old_data) else current


# 热更新版本沿用原学生数据；自定义安装位置以已登记且确有学习数据的目录为准。
#
# STUDYCHECK_USER_DATA_DIR 是**排障与隔离测试**用的显式覆盖：真实端到端测试
# 需要一个完全独立的 user_data 才能在不碰学生数据的前提下跑完整链路；现场
# 排查「数据到底写在哪」时也能用它把软件指到一个空目录复现。生产不设置，
# 行为与以前完全一致。
_OVERRIDE_USER_DATA = os.environ.get("STUDYCHECK_USER_DATA_DIR", "").strip()
if _OVERRIDE_USER_DATA:
    USER_DATA_DIR = Path(_OVERRIDE_USER_DATA).expanduser().resolve(strict=False)
elif HOT_UPDATE_BASE is not None:
    USER_DATA_DIR = _hot_user_data_dir(HOT_UPDATE_BASE)
else:
    USER_DATA_DIR = PACKAGE_DIR / "user_data"

CONFIG_DIR = USER_DATA_DIR / "config"
DATA_DIR = USER_DATA_DIR / "data"
DOWNLOADS_DIR = USER_DATA_DIR / "downloads"
REPORTS_DIR = USER_DATA_DIR / "reports"
LOGS_DIR = USER_DATA_DIR / "logs"
USER_RUNTIME_DIR = USER_DATA_DIR / "runtime"
IMPORTS_DIR = USER_DATA_DIR / "imports"

RULES_DIR = SYSTEM_DIR / "rules"
SCHEMAS_DIR = SYSTEM_DIR / "schemas"
VENDOR_DIR = SYSTEM_DIR / "vendor"
SYSTEM_RUNTIME_DIR = SYSTEM_DIR / "runtime"

# Compatibility alias for older modules. New code should prefer SYSTEM_DIR,
# PACKAGE_DIR, or USER_DATA_DIR depending on intent.
ROOT = PACKAGE_DIR
LEARNING_TASK_CONFIG_DIR = DATA_DIR / "learning_task_configs"
DB_PATH = DATA_DIR / "homework.db"
SYSTEM_CONFIG_PATH = SYSTEM_DIR / "config" / "settings.json"
CONFIG_PATH = CONFIG_DIR / "settings.json"
CLIENT_CONFIG_PATH = CONFIG_DIR / "client_settings.json"
UI_STATE_PATH = CONFIG_DIR / "ui_state.json"
# Startup checks are user runtime state. Keep them outside the read-only system
# directory so updates can replace system files without losing user data.
STARTUP_STATE_PATH = CONFIG_DIR / "startup_state.json"


def app_root() -> Path:
    return PACKAGE_DIR


def normalize_runtime_path(path: str | Path) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = PACKAGE_DIR / candidate
    resolved = candidate.resolve(strict=False)
    for legacy_name, target_root in (
        ("config", CONFIG_DIR),
        ("data", DATA_DIR),
        ("downloads", DOWNLOADS_DIR),
        ("reports", REPORTS_DIR),
        ("logs", LOGS_DIR),
    ):
        legacy_root = (PACKAGE_DIR / legacy_name).resolve(strict=False)
        try:
            return target_root / resolved.relative_to(legacy_root)
        except ValueError:
            pass
    return resolved


# user_data 下的目录名 → 实际根目录。存盘里若带着这层前缀，按前缀归位，
# 避免拼成 user_data/downloads/downloads/... 这种双层目录。
_USER_DATA_SUBDIRS: dict[str, Path] = {
    "config": CONFIG_DIR,
    "data": DATA_DIR,
    "downloads": DOWNLOADS_DIR,
    "reports": REPORTS_DIR,
    "logs": LOGS_DIR,
    "imports": IMPORTS_DIR,
    "runtime": USER_RUNTIME_DIR,
}


def resolve_user_data_path(path: str | Path, *, base: Path | None = None) -> Path:
    """把**用户数据侧**的相对路径解析到 USER_DATA_DIR（或显式指定的 base）。

    为什么要和 ``normalize_runtime_path`` 分开：后者把相对路径拼到
    ``PACKAGE_DIR``（程序安装目录），那是给程序资源用的；用户数据不能这么拼
    ——热更新换一个版本目录，PACKAGE_DIR 就变了，学生已下载的视频会「找不到」。
    下载清单里的 ``Day01/Video001_xxx/video.mp4``、``imports/xxx.md`` 这类
    相对路径，基准是用户数据目录。

    - 绝对路径原样返回（不动学生已有的历史绝对路径）；
    - ``base`` 用于明确指定基准（例如解析下载目录时传 ``DOWNLOADS_DIR``），
      不做任何「以 Day 开头就猜是下载目录」的启发式判断；
    - 首段恰好是 user_data 子目录名（downloads/data/config/…）时按前缀归位。
    """
    candidate = Path(path).expanduser()
    if candidate.is_absolute():
        return candidate.resolve(strict=False)
    parts = candidate.parts
    if parts:
        target_root = _USER_DATA_SUBDIRS.get(parts[0].lower())
        if target_root is not None:
            return target_root.joinpath(*parts[1:]).resolve(strict=False)
    root = USER_DATA_DIR if base is None else base
    return (root / candidate).resolve(strict=False)


def resolve_task_path(path: str | Path) -> Path:
    """解析进度里存的 ``task_dir``：绝对路径按老规则搬迁归位，相对路径按用户数据根。

    进度里既有历史绝对路径（``D:\\ToolData\\...``、``C:\\Users\\55119\\...``），
    也有 0.10.x 新写的相对路径（``downloads/<课程>/Day01/Video001``）。以前两者都
    塞给 ``normalize_runtime_path``，相对路径会被拼到**程序目录**下——热更新换一个
    ``versions/<ver>/system``，课程目录就整体「消失」，学生看到「视频没了、作业也没了」。
    """
    text = str(path or "").strip()
    if not text:
        return USER_DATA_DIR
    candidate = Path(text).expanduser()
    if candidate.is_absolute():
        return normalize_runtime_path(candidate)
    return resolve_user_data_path(candidate)
