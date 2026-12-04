from __future__ import annotations

import os
import re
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


def update_runtime_dir(base: str | Path) -> Path:
    """Runtime dir for the update supervisor under a given install base.

    ``update/startup_supervisor.py`` keeps ``launch.lock`` and
    ``recovery_result.json`` here. Startup state is user runtime state,
    so this mirrors ``USER_RUNTIME_DIR`` (``user_data/runtime``) and
    ``update/version_manager.Layout.user_data_dir`` (``base/user_data``):
    it is the supervised base's own user-data runtime dir, not the
    system runtime dir and not the current process's ``USER_RUNTIME_DIR``
    (the supervisor may run from another install than the base it
    supervises, and tests use throwaway bases).
    """
    return Path(base) / "user_data" / "runtime"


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
    return _prefer_existing(resolved, remap_foreign_user_data(resolved))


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


def remap_foreign_user_data(path: Path | str) -> Path:
    """把「别的机器 / 别的用户名」留下的 user_data 绝对路径接回本机。

    现场（2026-11-20，学生截图）：升级或换机后课程记录里存的是

        ``C:\\Users\\Lenovo\\AppData\\Local\\StudyCheck\\user_data\\imports\\xxx.md``

    可当前登录用户根本不是 ``Lenovo``，这条绝对路径永远不存在，界面就直接报
    「任务源文件已不在原位置，请重新导入」——而文件其实好好躺在 ``imports/`` 里，
    学生却以为数据丢了。

    判定只认结构、不认用户名：路径里出现相邻的 ``StudyCheck/user_data`` 两段，
    后面的部分按 user_data 子目录归位（``imports/x.md`` → ``IMPORTS_DIR/x.md``）。
    找不到这两段就原样返回，绝不猜。
    """
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        return candidate
    parts = candidate.parts
    lowered = [part.lower() for part in parts]
    for index in range(len(lowered) - 1, 0, -1):
        if lowered[index - 1] != "studycheck" or lowered[index] != "user_data":
            continue
        relative = parts[index + 1:]
        if not relative:
            return candidate
        target_root = _USER_DATA_SUBDIRS.get(str(relative[0]).lower())
        if target_root is None:
            return candidate
        return target_root.joinpath(*relative[1:]).resolve(strict=False)
    return candidate


def _prefer_existing(original: Path, remapped: Path) -> Path:
    """原路径存在就用原路径；原路径不在、重映射后有东西，才改用重映射。

    学生真有两个 user_data（比如同时装了稳定版和测试版）时，不能把能读到的
    那份"纠正"到别处去 —— 只救「已经读不到」的那种。
    """
    if remapped == original:
        return original
    if original.exists():
        return original
    return remapped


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
        resolved = candidate.resolve(strict=False)
        return _prefer_existing(resolved, remap_foreign_user_data(resolved))
    parts = candidate.parts
    if parts:
        target_root = _USER_DATA_SUBDIRS.get(parts[0].lower())
        if target_root is not None:
            return target_root.joinpath(*parts[1:]).resolve(strict=False)
    root = USER_DATA_DIR if base is None else base
    return (root / candidate).resolve(strict=False)


def _strip_import_suffix(stem: str) -> str:
    return _IMPORT_SUFFIX_RE.sub("", stem)


_IMPORT_SUFFIX_RE = re.compile(r"-[0-9a-f]{8,}$", re.IGNORECASE)


def locate_imported_markdown(name_or_path: str | Path) -> Path | None:
    """在 ``imports/`` 里按文件名找同一份任务文件。

    导入时会把 md 复制成 ``<原名>-<内容哈希前10位>.md``，换一份同名课程再导入
    后缀就变了。先精确匹配，再退化成「去掉后缀后同名」。

    同名多份时**不猜**：不同课程可能同名（两个学期都叫「第 1 周作业」），
    认错会把别人的答案读进来，比认不出更糟。
    """
    name = Path(str(name_or_path or "")).name
    if not name:
        return None
    try:
        candidates = sorted(IMPORTS_DIR.glob("*.md"))
    except OSError:
        return None
    for candidate in candidates:
        if candidate.name == name:
            return candidate
    base_stem = _strip_import_suffix(Path(name).stem)
    relaxed = [p for p in candidates if _strip_import_suffix(p.stem) == base_stem]
    return relaxed[0] if len(relaxed) == 1 else None


def locate_markdown(raw: str | Path) -> Path:
    """课程 md 的真实位置 —— 三处（体检 / 状态快照 / 课程视图）共用这一个口径。

    顺序：原路径 → 按 user_data 结构重映射 → 按文件名在 ``imports/`` 兜底。
    换机器、换用户名、重新导入同名文件，都能接回来；实在找不到才返回原路径，
    让调用方如实报「源文件缺失」。
    """
    text = str(raw or "").strip()
    if not text:
        return Path("")
    path = normalize_runtime_path(text)
    if path.is_file():
        return path
    located = locate_imported_markdown(path.name)
    return located or path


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
