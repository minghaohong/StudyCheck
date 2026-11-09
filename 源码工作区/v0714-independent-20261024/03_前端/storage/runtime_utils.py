from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from storage.file_lock import exclusive_file_lock


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def now_iso_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def safe_filename(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in str(value).strip())
    return cleaned[:80] or "unknown"


# Windows 单条路径上限 260。课程目录名下面还要拼「DayNN / VideoNNN_标题 / 子目录 / 文件名」，
# 用满 80 会让整条路径在深目录（长用户名、OneDrive 重定向）下越界并抛 WinError 206。
# 48 足够区分课程，同时给下游留出余量。
COURSE_DIR_NAME_LIMIT = 48


def course_dir_name(markdown_path: Path) -> str:
    """课程下载根目录名：全项目唯一口径。

    原先 ``video_service.course_download_dir``、``task_store``、``course_view``、
    ``import_md`` 各自写 ``safe_filename(markdown_path.stem)``，改长度要同时改 6 处，
    容易再次出现「下载和首页指向不同目录」。统一收敛到这里。
    """
    return safe_filename(markdown_path.stem)[:COURSE_DIR_NAME_LIMIT] or "unknown"


def assignment_name_from_markdown_path(markdown_path: Path) -> str:
    name = str(markdown_path.stem).strip()
    patterns = [
        r"\s*[\(\uff08]\d+[\)\uff09]\s*$",
        r"\s*[-_\uff0d]\s*\u526f\u672c\s*$",
        r"\s+\u526f\u672c\s*$",
        r"\s*-\s*copy\s*$",
        r"\s+copy\s*$",
    ]
    previous = ""
    while previous != name:
        previous = name
        for pattern in patterns:
            name = re.sub(pattern, "", name, flags=re.IGNORECASE).strip()
    return name or str(markdown_path.stem).strip() or "课程作业"


def short_hash(value: str) -> str:
    return hashlib.sha1(str(value).encode("utf-8", errors="ignore")).hexdigest()[:10]


def learning_course_key(markdown_path: Path) -> str:
    resolved = str(markdown_path.resolve()).lower()
    return f"{safe_filename(markdown_path.stem)}_{short_hash(resolved)}"


def learning_course_content_key(markdown_path: Path, file_sha256: Callable[[Path], str]) -> str:
    try:
        digest = file_sha256(markdown_path)
    except Exception:
        digest = short_hash(str(markdown_path.resolve()).lower())
    return f"{safe_filename(markdown_path.stem)}_{digest[:12]}"


def learning_video_id(url: str) -> str:
    return short_hash(str(url).strip())


_JSON_WRITE_LOCK = threading.RLock()


def write_json_if_changed(path: Path, payload: dict[str, Any] | list[Any]) -> None:
    """内容变了才写；写入必须是「要么旧内容、要么新内容」，不能留半份。

    这份函数写的是学生的作业答案（``student_work.json``）。原来是直接
    ``path.write_text``：进程在写一半时被杀、机器断电、盘满，都会留下截断的
    JSON，学生打开作业看到空白，而且旧内容已经没了。

    现在的顺序是：写临时文件 → fsync → 把现有有效内容备份成 ``.bak``
    （现有文件已经读不出来则留成 ``.damaged``）→ 原子替换。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    with _JSON_WRITE_LOCK:
        # 两个窗口同时保存同一份作业时，进程内锁没有用；这里再加跨进程文件锁。
        with exclusive_file_lock(path):
            _atomic_write_json_text(path, text)


def _atomic_write_json_text(path: Path, text: str) -> None:
    """调用方必须已持有 ``_JSON_WRITE_LOCK`` 与文件锁。"""
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return
        except (OSError, UnicodeError):
            pass
    tmp_path = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    backup_path = path.with_name(f"{path.name}.bak")
    try:
        with tmp_path.open("w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            try:
                if isinstance(json.loads(path.read_text(encoding="utf-8-sig")), (dict, list)):
                    shutil.copy2(path, backup_path)
                else:
                    raise ValueError("不是 JSON 对象")
            except (OSError, ValueError, UnicodeError):
                # 现有主文件已经坏了：保留现场供事后取回，不要直接覆盖掉。
                try:
                    shutil.copy2(path, path.with_name(f"{path.name}.damaged"))
                except OSError:
                    pass
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def read_json_with_backup(path: Path) -> dict[str, Any]:
    """读 JSON；主文件损坏时用同目录的 ``.bak`` 恢复，都读不出来返回 ``{}``。

    恢复会把坏文件留成 ``.damaged`` 再把备份写回主文件——否则下一次保存
    又是以"坏文件"为基准合并，学生刚恢复的答案会再次丢掉。
    """
    path = Path(path)
    backup_path = path.with_name(f"{path.name}.bak")
    for candidate in (path, backup_path):
        try:
            if not candidate.is_file():
                continue
            raw = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError):
            continue
        if not isinstance(raw, dict):
            continue
        if candidate == backup_path:
            try:
                if path.exists():
                    shutil.copy2(path, path.with_name(f"{path.name}.damaged"))
                shutil.copy2(backup_path, path)
            except OSError:
                # 恢复不了也要把读到的内容交出去，至少这次能正常显示/保存。
                pass
        return raw
    return {}


def read_text_smart(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def json_or_empty(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        data = json.loads(value)
    except json.JSONDecodeError:
        return {"raw": value}
    return data if isinstance(data, dict) else {"raw": data}


def compact_text_for_match(value: str) -> str:
    return re.sub(r"\s+", "", value).strip()
