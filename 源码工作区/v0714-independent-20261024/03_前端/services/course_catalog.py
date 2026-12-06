"""课程册（Course Catalog）一期：课程总览 + 每课空间 + 整课/批量删 + 存储管理。

只做派生视图与本地文件操作，不新增服务端表、不新增服务端接口：

- 条目来源：学习库快照（LibraryItem + ClaimRecord）+ 本地进度
  （learning_progress.json）+ 本地下载现态（磁盘实测）；
- 删除是纯本地操作：媒体文件移进课程下载目录下的 ``_trash``（复用单集删
  ``delete_local_video_files`` 的路线），``.alt*`` / ``.part`` 残留直接删；
  进度、作业、任务书、草稿、自查报告绝不动；
- 收藏与最后学习时间只存本地 ``catalog_prefs.json``，不上服务端。

口径（不另发明，全取自现有实现）：

- 进度：``learning.progress_authority.course_progress_authority``；
- 已下载：``services.video_service.is_non_empty_media_file``（>= 32 KB）；
- 已看三态：``completed`` 为看完；观看秒数/比例 > 0 为在看；否则未看；
- 已完成：全部集数已看完且作业全部已填（progress_authority 的
  ``video_completed`` / ``homework_done`` 口径）或认领状态为 completed。
  这里的“作业已填”指 ``homework_status`` 已离开未开始/草稿（与
  progress_authority._homework_done 同口径），不是云端已提交——
  云端提交状态不在本地进度里，见 VERIFICATION.md；
- 教师名：服务端学生侧条目（``_item_dict``）当前不带教师字段，卡片上该
  栏只在服务端以后给出时才显示，不编；
- 回收站保留 7 天，到期由客户端启动时顺带清理（不弹窗）。
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from learning import file_locator, progress_authority
from storage import path_context, runtime_utils
from services import video_service

TRASH_RETENTION_DAYS = 7
TRASH_DIRNAME = "_trash"
PREFS_FILENAME = "catalog_prefs.json"
RESTORE_MANIFEST_FILENAME = ".catalog_restore.json"

STATUS_IN_PROGRESS = "进行中"
STATUS_COMPLETED = "已完成"
STATUS_OVERDUE = "已逾期"
STATUS_WITHDRAWN = "已退回"
STATUS_ABANDONED = "已放弃"
STATUS_NOT_STARTED = "未开始"

# 选课上限：与学习库 app.js 的 LIBRARY_MAX_ACTIVE 同值 3（同时进行上限 =
# 进行中认领数 + 本地进行中的下发任务数）。书架只展示这个数，上限本身由
# 服务端认领接口卡，课程册不另算。
SELECT_LIMIT = 3

# 确认框与汇总里写清的保留清单：删视频永远不动这些。
KEPT_NOTE = "进度、作业答案、草稿、任务书、自查报告不受影响，7 天内可在回收站恢复。"

_RESIDUE_SUFFIXES = {".part", ".tmp", ".download", ".ytdl"}


# --------------------------------------------------------------------- 小工具


def _as_int(value: Any) -> int:
    try:
        number = int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _text(value: Any) -> str:
    return str(value or "").strip()


def _norm_title(title: Any) -> str:
    """标题归一化（去空白折叠 + 小写）：只用于课程册本地的库条目-本地课程配对。"""
    return " ".join(_text(title).split()).casefold()


def _parse_moment(text: Any) -> datetime | None:
    raw = _text(text)
    if not raw:
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso_now() -> str:
    return _now().isoformat(timespec="seconds")


def _is_path_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def _path_has_symlink_component(path: Path) -> bool:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = path_context.PACKAGE_DIR / candidate
    for current in (candidate, *candidate.parents):
        if current.is_symlink():
            return True
    return False


def _contains_symlink(path: Path) -> bool:
    if not path.exists() or not path.is_dir():
        return False
    try:
        return any(candidate.is_symlink() for candidate in path.rglob("*"))
    except OSError:
        return False


# --------------------------------------------------------------------- 本地偏好


def prefs_path() -> Path:
    return Path(path_context.DATA_DIR) / PREFS_FILENAME


def load_catalog_prefs() -> dict[str, Any]:
    """读本地偏好（收藏 / 最后学习时间）。文件损坏时回空偏好，不抛错。"""
    try:
        raw = json.loads(prefs_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"favorites": {}, "last_accessed": {}}
    if not isinstance(raw, dict):
        return {"favorites": {}, "last_accessed": {}}
    favorites = raw.get("favorites") if isinstance(raw.get("favorites"), dict) else {}
    last_accessed = raw.get("last_accessed") if isinstance(raw.get("last_accessed"), dict) else {}
    return {"favorites": favorites, "last_accessed": last_accessed}


def save_catalog_prefs(prefs: dict[str, Any]) -> dict[str, Any]:
    cleaned = {
        "favorites": prefs.get("favorites") if isinstance(prefs.get("favorites"), dict) else {},
        "last_accessed": prefs.get("last_accessed") if isinstance(prefs.get("last_accessed"), dict) else {},
    }
    path = prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
    return cleaned


def set_favorite(course_key: str, favorite: bool) -> dict[str, Any]:
    key = _text(course_key)
    if not key:
        raise ValueError("缺少课程。")
    prefs = load_catalog_prefs()
    favorites = dict(prefs.get("favorites") or {})
    if favorite:
        favorites[key] = True
    else:
        favorites.pop(key, None)
    prefs["favorites"] = favorites
    return save_catalog_prefs(prefs)


def record_access(course_key: str) -> None:
    """记一次最后学习时间（打开课程详情时调用）。失败静默，不影响详情返回。"""
    key = _text(course_key)
    if not key:
        return
    try:
        prefs = load_catalog_prefs()
        last_accessed = dict(prefs.get("last_accessed") or {})
        last_accessed[key] = _iso_now()
        prefs["last_accessed"] = last_accessed
        save_catalog_prefs(prefs)
    except Exception:
        pass


# --------------------------------------------------------------------- 本地课程与磁盘现态


def _local_courses(progress: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """progress 里的 courses（跳过已归档的重复课）。"""
    if not isinstance(progress, dict):
        return {}
    raw = progress.get("courses")
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): course
        for key, course in raw.items()
        if isinstance(course, dict) and not course.get("archived_at")
    }


def _course_video_items(course: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """视频卡（排除 no_video 与 inactive），按 progress_authority 的展示序排。"""
    raw = course.get("items")
    pairs: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict):
                pairs.append((str(value.get("id") or key), value))
    elif isinstance(raw, list):
        for value in raw:
            if isinstance(value, dict):
                pairs.append((str(value.get("id") or ""), value))
    videos = [
        (identifier, item)
        for identifier, item in pairs
        if item.get("active") is not False and not item.get("no_video")
    ]
    return sorted(
        videos,
        key=lambda pair: (
            _as_int(pair[1].get("index")),
            runtime_utils.natural_sort_key(_text(pair[1].get("title"))),
        ),
    )


def _course_download_dir(course: dict[str, Any]) -> Path | None:
    markdown_path = _text(course.get("markdown_path"))
    if not markdown_path:
        return None
    try:
        return video_service.course_download_dir(Path(markdown_path), course)
    except Exception:
        return None


def _episode_video_file(item: dict[str, Any], download_dir: Path | None) -> Path | None:
    """某集的已下载视频文件（Y02 重扫口径 + >= 32 KB 口径）。

    ``file_locator`` 只认“存在且是视频后缀”，不管大小；课程册按设计
    §5.2 只认 ``is_non_empty_media_file``（>= 32 KB），0 字节空壳与几 KB
    半截文件不算已下载。file_locator 找到的文件太小时，再扫一遍该卡的
    task_dir（同一目录里可能同时有小残件与真成片）。
    """
    candidates: list[Path] = []
    try:
        found = file_locator.first_existing_video_file(item)
    except Exception:
        found = None
    if found is not None:
        candidates.append(found)
    if download_dir is not None:
        try:
            rebuilt = file_locator.first_existing_video_file_in_rebuilt_dir(item, Path(download_dir))
        except Exception:
            rebuilt = None
        if rebuilt is not None:
            candidates.append(rebuilt)
    task_dir_text = _text(item.get("task_dir"))
    if task_dir_text:
        try:
            task_dir = path_context.normalize_runtime_path(task_dir_text)
        except Exception:
            task_dir = None
        if task_dir is not None and task_dir.is_dir():
            try:
                for path in sorted(task_dir.rglob("*")):
                    if (
                        path.is_file()
                        and path.suffix.lower() in video_service.VIDEO_MEDIA_EXTENSIONS
                    ):
                        candidates.append(path)
            except OSError:
                pass
    for candidate in candidates:
        if video_service.is_non_empty_media_file(candidate):
            return candidate
    return None


def _is_residue_file(path: Path) -> bool:
    """残留判定（与两个现成清理函数的并集同口径，见 VERIFICATION  parity 测试）。

    - ``.part.alt*``（多候选落选分片）：``cleanup_stale_candidate_parts`` 删它；
    - ``.part`` / ``.tmp`` / ``.download`` / ``.ytdl``：
      ``cleanup_course_download_partials`` 删它，但规范 ``.mp4.part`` 只有在
      最终 ``.mp4`` 已存在且非空时才算陈旧残留（否则保留供断点续传）。
    """
    name = path.name
    if ".part.alt" in name:
        return True
    suffixes = {suffix.lower() for suffix in path.suffixes}
    if not (suffixes & _RESIDUE_SUFFIXES):
        return False
    if name.endswith(".mp4.part") and not name.startswith("."):
        final = path.with_name(name[: -len(".part")])
        try:
            return final.is_file() and final.stat().st_size >= 1024
        except OSError:
            return False
    return True


def _scan_course_downloads(course: dict[str, Any]) -> dict[str, Any]:
    """按磁盘现态现算某课的下载数与占用（每次调用都重扫，不缓存）。

    - ``downloaded_count``：有 >= 32 KB 视频文件的集数；
    - ``downloaded_bytes``：课程下载目录下全部 >= 32 KB 媒体文件之和
      （含未登记的外部补齐文件；不含 ``_trash`` 里的已删文件）；
    - ``residue_bytes``：该课的 ``.alt*`` + ``.part`` 残留之和。
    """
    download_dir = _course_download_dir(course)
    items = _course_video_items(course)
    episode_files: dict[str, Path] = {}
    episode_sizes: dict[str, int] = {}
    downloaded = 0
    for item_id, item in items:
        found = _episode_video_file(item, download_dir)
        if found is None:
            continue
        downloaded += 1
        episode_files[item_id] = found
        try:
            episode_sizes[item_id] = found.stat().st_size
        except OSError:
            episode_sizes[item_id] = 0
    downloaded_bytes = 0
    residue_bytes = 0
    if download_dir is not None and download_dir.is_dir():
        try:
            all_paths = list(download_dir.rglob("*"))
        except OSError:
            all_paths = []
        for path in all_paths:
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(download_dir)
            except ValueError:
                continue
            if rel.parts and rel.parts[0] == TRASH_DIRNAME:
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if (
                path.suffix.lower() in video_service.VIDEO_MEDIA_EXTENSIONS
                and video_service.is_non_empty_media_file(path)
            ):
                downloaded_bytes += size
            elif _is_residue_file(path):
                residue_bytes += size
    return {
        "download_dir": str(download_dir) if download_dir is not None else "",
        "total_videos": len(items),
        "downloaded_count": downloaded,
        "downloaded_bytes": downloaded_bytes,
        "downloaded_text": video_service.format_bytes(downloaded_bytes),
        "residue_bytes": residue_bytes,
        "residue_text": video_service.format_bytes(residue_bytes),
        "episode_files": episode_files,
        "episode_sizes": episode_sizes,
    }


# --------------------------------------------------------------------- 条目聚合


def _match_local_course(
    library_item: dict[str, Any],
    local_courses: dict[str, dict[str, Any]],
) -> tuple[str | None, dict[str, Any] | None]:
    """库条目配对本地课程。

    本地 course_key 是 md 文件名 + 绝对路径的哈希（course_adoption），与
    库条目的 course_key（如 ``cpp-qt-124``）不是同一个命名空间，不能直接
    按 key 相等配对。配对顺序：本地记录自带的库 key → 标题归一化相等。
    认不出就返回 (None, None)，条目按“未同步到本机”展示，不编造配对。
    """
    course_key = _text(library_item.get("course_key")) or _text(library_item.get("library_item_id"))
    if course_key and course_key in local_courses:
        return course_key, local_courses[course_key]
    for local_key, course in local_courses.items():
        if not isinstance(course, dict):
            continue
        for field in ("library_course_key", "course_key", "library_item_id"):
            if _text(course.get(field)) and _text(course.get(field)) == course_key:
                return local_key, course
    wanted = _norm_title(library_item.get("title"))
    if wanted:
        for local_key, course in local_courses.items():
            if not isinstance(course, dict):
                continue
            if _norm_title(course.get("title")) == wanted:
                return local_key, course
    return None, None


def _safe_hours(value: Any) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return number if number > 0 else 0.0


def _is_completed(authority: dict[str, Any], claim: dict[str, Any] | None) -> bool:
    """“已完成”：全部集数已看完且作业全部已填，或认领状态为 completed。

    作业口径取 progress_authority（homework_done：homework_status 已离开
    未开始/草稿/未知），不是云端已提交——本地进度里没有云端提交态。
    """
    total = _as_int(authority.get("video_total"))
    if total > 0:
        watched_all = _as_int(authority.get("video_completed")) >= total
        homework_all = _as_int(authority.get("homework_done")) >= total
        if watched_all and homework_all:
            return True
    if claim is not None and _text(claim.get("status")) == "completed":
        return True
    return False


def _entry_status(
    claim: dict[str, Any] | None,
    authority: dict[str, Any],
    has_local: bool,
) -> tuple[str, bool]:
    """返回 (状态徽章, 是否已结课·复习模式)。"""
    claim_status = _text(claim.get("status")) if claim else ""
    term_ended = False
    if claim:
        deadline = _parse_moment(claim.get("deadline_at"))
        if deadline is not None and deadline < _now():
            term_ended = True
    if claim_status == "withdrawn":
        return STATUS_WITHDRAWN, term_ended
    if claim_status == "abandoned":
        return STATUS_ABANDONED, term_ended
    if _is_completed(authority, claim):
        return STATUS_COMPLETED, False
    if claim_status == "overdue":
        return STATUS_OVERDUE, term_ended
    # 进行中只看实际学习进度（看过 / 交过作业），不只看认领状态：
    # 只认领、一次没打开的课是“未开始”，不是“进行中”。
    watched = _as_int(authority.get("video_completed"))
    homework = _as_int(authority.get("homework_done"))
    if watched > 0 or homework > 0:
        return STATUS_IN_PROGRESS, term_ended
    return STATUS_NOT_STARTED, term_ended


def build_entry(
    library_item: dict[str, Any] | None,
    claim: dict[str, Any] | None,
    local_course: dict[str, Any] | None,
    *,
    prefs: dict[str, Any] | None = None,
    downloading: bool = False,
    course_key: str = "",
    active_claim: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """一门课的课程册条目（派生视图，不建表、不写服务端）。

    ``course_key`` 是调用方已知的本地 key（progress 里 courses 的键）时
    传入：本地-only 的课没有任何库字段能推出 key，不传就是空串。
    它只是兜底：库条目自带的 course_key / library_item_id 优先。
    """
    prefs = prefs or {}
    favorites = prefs.get("favorites") if isinstance(prefs.get("favorites"), dict) else {}
    last_accessed = prefs.get("last_accessed") if isinstance(prefs.get("last_accessed"), dict) else {}
    item = library_item or {}
    local = local_course or {}
    course_key = (
        _text(item.get("course_key"))
        or _text(item.get("library_item_id"))
        or _text(course_key)
        or _text(local.get("library_course_key"))
        or ""
    )
    title = _text(item.get("title")) or _text(local.get("title")) or course_key or "未命名课程"
    authority = (
        progress_authority.course_progress_authority(local)
        if local
        else {"video_total": 0, "video_completed": 0, "homework_done": 0, "self_check_done": 0}
    )
    scan = _scan_course_downloads(local) if local else {
        "download_dir": "",
        "total_videos": 0,
        "downloaded_count": 0,
        "downloaded_bytes": 0,
        "downloaded_text": video_service.format_bytes(0),
        "residue_bytes": 0,
        "residue_text": video_service.format_bytes(0),
    }
    total_videos = _as_int(authority.get("video_total")) or _as_int(scan.get("total_videos"))
    episode_total = _as_int(item.get("episode_count")) or total_videos
    completed = _as_int(authority.get("video_completed"))
    percent = int(completed / total_videos * 100) if total_videos else 0
    status, term_ended = _entry_status(claim, authority, bool(local))
    # 选课判定：有认领且状态不是 withdrawn/abandoned = 已选。
    # active/extended/overdue/completed 都算已选（completed 是学完了还留在架上）。
    claim_status = _text((claim or {}).get("status"))
    # 已选与 claim_id 看“当前认领”（active_claim）：退回后重选会留下多条
    # 记录，最新那条才是状态章（_entry_status 用 claim），已选与 claim_id
    # 看 active 那条。没传 active_claim 的直接调用沿用旧口径（= claim）。
    _effective_claim = active_claim if active_claim is not None else claim
    _effective_status = _text((_effective_claim or {}).get("status"))
    selected = _effective_claim is not None and _effective_status not in ("withdrawn", "abandoned", "")
    last = _text(last_accessed.get(course_key)) or _text(local.get("updated_at"))
    teacher = (
        _text(item.get("teacher"))
        or _text(item.get("teacher_name"))
        or _text(item.get("published_by_name"))
    )
    school = (
        _text(item.get("visibility_school"))
        or _text(item.get("school"))
        or _text((claim or {}).get("school_name"))
    )
    return {
        "course_key": course_key,
        "library_item_id": _text(item.get("library_item_id")),
        "title": title,
        "teacher": teacher,
        "school": school,
        "episode_count": episode_total,
        "estimated_hours": _safe_hours(item.get("estimated_hours")),
        "difficulty": _text(item.get("difficulty")) or "未分档",
        "status": status,
        "term_ended": term_ended,
        "claim_status": _text((claim or {}).get("status")),
        "claim_status_label": _text((claim or {}).get("status_label")),
        "claim_id": _text((_effective_claim or {}).get("claim_id")),
        "deadline_at": _text((claim or {}).get("deadline_at")),
        "progress_completed": completed,
        "progress_total": total_videos,
        "progress_percent": percent,
        "homework_done": _as_int(authority.get("homework_done")),
        "homework_total": total_videos,
        "is_completed": _is_completed(authority, claim),
        "downloaded_count": _as_int(scan.get("downloaded_count")),
        "total_videos": total_videos,
        "downloaded_bytes": _as_int(scan.get("downloaded_bytes")),
        "downloaded_text": _text(scan.get("downloaded_text")),
        "residue_bytes": _as_int(scan.get("residue_bytes")),
        "residue_text": _text(scan.get("residue_text")),
        "last_accessed_at": last,
        "favorite": bool(favorites.get(course_key)),
        "selected": selected,
        "has_local_course": bool(local),
        "downloading": bool(downloading),
        "markdown_path": _text(local.get("markdown_path")),
    }


def _active_claim_for_item(
    claim_list: list[dict[str, Any]], library_item_id: str
) -> dict[str, Any] | None:
    """同一门课的当前认领：退回后重选会留下多条记录，只认未终结的那条。

    退回（withdrawn）/放弃（abandoned）的认领不算已选；重选后新起的
    active/extended/overdue/completed 认领才算。按 claimed_at 取最新，
    未带时间戳时以后出现的为准，不依赖调用方列表顺序。
    """
    target = _text(library_item_id)
    if not target:
        return None
    best: dict[str, Any] | None = None
    best_stamp = ""
    for claim in claim_list or []:
        if not isinstance(claim, dict):
            continue
        if _text(claim.get("library_item_id")) != target:
            continue
        if _text(claim.get("status")) in ("withdrawn", "abandoned", ""):
            continue
        stamp = _text(claim.get("claimed_at"))
        if best is None or stamp >= best_stamp:
            best = claim
            best_stamp = stamp
    return best


def _latest_claim_for_item(
    claim_list: list[dict[str, Any]], library_item_id: str
) -> dict[str, Any] | None:
    """同一门课的最新一条认领（任意状态）：状态章/截止时间看它。

    退回后重选会留下多条记录，状态章要跟最新那条走（只有 withdrawn 时
    才是“已退回”），不能只看 active 那条。按 claimed_at 取最新，未带
    时间戳时以后出现的为准。
    """
    target = _text(library_item_id)
    if not target:
        return None
    best: dict[str, Any] | None = None
    best_stamp = ""
    for claim in claim_list or []:
        if not isinstance(claim, dict):
            continue
        if _text(claim.get("library_item_id")) != target:
            continue
        stamp = _text(claim.get("claimed_at"))
        if best is None or stamp >= best_stamp:
            best = claim
            best_stamp = stamp
    return best


def build_catalog(
    library_items: list[dict[str, Any]] | None,
    claims: list[dict[str, Any]] | None,
    progress: dict[str, Any] | None,
    *,
    prefs: dict[str, Any] | None = None,
    downloading: bool = False,
) -> dict[str, Any]:
    """课程册列表：库条目（有认领的在前按认领）+ 未配对的本地课程。"""
    prefs = prefs if prefs is not None else load_catalog_prefs()
    items = [item for item in (library_items or []) if isinstance(item, dict)]
    claim_list = [claim for claim in (claims or []) if isinstance(claim, dict)]
    local_courses = _local_courses(progress)
    entries: list[dict[str, Any]] = []
    used_local: set[str] = set()
    for item in items:
        if _text(item.get("status")) == "delisted":
            continue
        claim = _latest_claim_for_item(claim_list, _text(item.get("library_item_id")))
        active_claim = _active_claim_for_item(claim_list, _text(item.get("library_item_id")))
        local_key, local = _match_local_course(item, local_courses)
        if local_key:
            used_local.add(local_key)
        entries.append(build_entry(item, claim, local, prefs=prefs, downloading=downloading,
                                 active_claim=active_claim))
    for local_key, local in local_courses.items():
        if local_key in used_local:
            continue
        entries.append(build_entry(None, None, local, prefs=prefs, downloading=downloading,
                                   course_key=local_key))
    total_downloaded = sum(entry["downloaded_bytes"] for entry in entries)
    total_residue = sum(entry["residue_bytes"] for entry in entries)
    selected_count = sum(1 for entry in entries if entry.get("selected"))
    return {
        "entries": entries,
        "total_courses": len(entries),
        "total_downloaded_bytes": total_downloaded,
        "total_downloaded_text": video_service.format_bytes(total_downloaded),
        "total_residue_bytes": total_residue,
        "total_residue_text": video_service.format_bytes(total_residue),
        "selected_count": selected_count,
        "select_limit": SELECT_LIMIT,
    }


def filter_catalog(
    entries: list[dict[str, Any]],
    *,
    status: str = "",
    favorite_only: bool = False,
    keyword: str = "",
    sort: str = "last_accessed",
) -> list[dict[str, Any]]:
    """筛选 + 排序（服务端侧，与 GET /api/catalog/ 的查询参数同口径）。"""
    wanted_status = _text(status)
    wanted_keyword = _text(keyword).casefold()
    kept: list[dict[str, Any]] = []
    for entry in entries:
        if wanted_status and _text(entry.get("status")) != wanted_status:
            continue
        if favorite_only and not entry.get("favorite"):
            continue
        if wanted_keyword:
            hay = " ".join(
                _text(entry.get(field)) for field in ("title", "course_key", "teacher", "school")
            ).casefold()
            if wanted_keyword not in hay:
                continue
        kept.append(entry)
    if sort == "progress":
        kept.sort(key=lambda e: (-_as_int(e.get("progress_percent")), _text(e.get("title"))))
    elif sort == "size":
        kept.sort(key=lambda e: (-_as_int(e.get("downloaded_bytes")), _text(e.get("title"))))
    elif sort == "title":
        kept.sort(key=lambda e: _text(e.get("title")))
    else:  # last_accessed：最近学习在前；没有记录的（空串）排后面。
        kept.sort(key=lambda e: _text(e.get("last_accessed_at")), reverse=True)
    return kept


def split_shelves(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """把课程册条目分进两层架子：我的书架（已选）与书库（未选）。

    分架规则与前端共用：selected 为真进我的书架，其余进书库（含本地-only
    的课——没有认领，进不了书架）。顺序保持调用方给的顺序（已按排序排好）。
    """
    mine = [entry for entry in entries if entry.get("selected")]
    library = [entry for entry in entries if not entry.get("selected")]
    return {"mine": mine, "library": library}


# --------------------------------------------------------------------- 课程详情


def _resolve_entry(
    course_key: str,
    library_items: list[dict[str, Any]] | None,
    claims: list[dict[str, Any]] | None,
    progress: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, str | None]:
    """按课程册 course_key 解出 (库条目, 认领, 本地课程, 本地 key)。

    本地-only 的课直接用本地 key；库条目用 course_key / library_item_id
    匹配，本地课程再经 _match_local_course 配对。
    """
    key = _text(course_key)
    if not key:
        return None, None, None, None
    items = [item for item in (library_items or []) if isinstance(item, dict)]
    claim_list = [claim for claim in (claims or []) if isinstance(claim, dict)]
    local_courses = _local_courses(progress)
    if key in local_courses:
        return None, None, local_courses[key], key
    for item in items:
        if _text(item.get("course_key")) == key or _text(item.get("library_item_id")) == key:
            claim = _latest_claim_for_item(claim_list, _text(item.get("library_item_id")))
            local_key, local = _match_local_course(item, local_courses)
            return item, claim, local, local_key
    return None, None, None, None


def course_detail(
    course_key: str,
    library_items: list[dict[str, Any]] | None,
    claims: list[dict[str, Any]] | None,
    progress: dict[str, Any] | None,
    *,
    prefs: dict[str, Any] | None = None,
    downloading: bool = False,
) -> dict[str, Any]:
    """单门课详情：条目 + 分集清单（每集标题、时长、已看三态、下载态、大小）。"""
    prefs = prefs if prefs is not None else load_catalog_prefs()
    item, claim, local, _local_key = _resolve_entry(course_key, library_items, claims, progress)
    if item is None and local is None:
        raise ValueError("课程不存在或尚未同步到本机。")
    _active = _active_claim_for_item(claims, _text((item or {}).get("library_item_id"))) if item else None
    entry = build_entry(item, claim, local, prefs=prefs, downloading=downloading,
                        course_key=_local_key or course_key, active_claim=_active)
    episodes: list[dict[str, Any]] = []
    if local is not None:
        from learning import progress_store as _progress_store

        download_dir = _course_download_dir(local)
        position = 0
        for item_id, raw in _course_video_items(local):
            position += 1
            summary = _progress_store.watch_summary(raw)
            watch_seconds = _as_int(summary.get("effective_watch_seconds"))
            watch_ratio = 0.0
            try:
                watch_ratio = float(summary.get("effective_watch_ratio") or 0)
            except (TypeError, ValueError):
                watch_ratio = 0.0
            if raw.get("completed"):
                watch_state = "看完"
            elif watch_seconds > 0 or watch_ratio > 0:
                watch_state = "在看"
            else:
                watch_state = "未看"
            found = _episode_video_file(raw, download_dir)
            size = 0
            if found is not None:
                try:
                    size = found.stat().st_size
                except OSError:
                    size = 0
            declared = _as_int(raw.get("video_duration_seconds")) or _as_int(
                raw.get("declared_seconds")
            )
            episodes.append(
                {
                    "id": item_id,
                    "position": position,
                    "index": _as_int(raw.get("index")),
                    "title": _text(raw.get("title")) or f"视频 {position}",
                    "day_key": _text(raw.get("day_key")),
                    "day_label": _text(raw.get("day_label")),
                    "declared_seconds": declared,
                    "completed": bool(raw.get("completed")),
                    "homework_status": _text(raw.get("homework_status")) or "not_started",
                    "watch_state": watch_state,
                    "watch_seconds": watch_seconds,
                    "downloaded": found is not None,
                    "download_state": "已下载" if found is not None else "未下载",
                    "size_bytes": size,
                    "size_text": video_service.format_bytes(size),
                }
            )
    return {"entry": entry, "episodes": episodes, "downloading": bool(downloading)}


# --------------------------------------------------------------------- 整课删 / 批量删


def _validate_course_download_dir(download_dir: Path, markdown_path: Path) -> None:
    """整课删的校验清单：照搬 delete_learning_course_videos 的校验（只取校验，
    不取它的 rmtree 删除方式——整课删走回收站路线）。"""
    downloads_root = video_service.downloads_dir().resolve()
    resolved = download_dir.resolve()
    reports_root = Path(getattr(path_context, "REPORTS_DIR", "") or "").resolve()
    if resolved == downloads_root or not _is_path_inside(resolved, downloads_root):
        raise ValueError(f"课程下载目录不是当前下载根目录下的子目录，已拒绝删除：{resolved}")
    if _is_path_inside(markdown_path, resolved):
        raise ValueError(f"课程下载目录与老师原始 md 冲突，已拒绝删除：{resolved}")
    if _path_has_symlink_component(resolved) or _contains_symlink(resolved):
        raise ValueError(f"删除目标包含符号链接，已拒绝删除：{resolved}")
    if str(reports_root) and (
        _is_path_inside(resolved, reports_root) or _is_path_inside(reports_root, resolved)
    ):
        raise ValueError(f"删除目标与自查报告目录冲突：{resolved}")
    if resolved.exists() and not resolved.is_dir():
        raise ValueError(f"删除目标不是目录：{resolved}")


def _task_dir_of(item: dict[str, Any]) -> Path | None:
    task_dir_text = _text(item.get("task_dir"))
    if not task_dir_text:
        return None
    try:
        task_dir = path_context.normalize_runtime_path(task_dir_text)
    except Exception:
        return None
    return task_dir if task_dir.is_dir() else None


def _episode_delete_candidates(
    item: dict[str, Any], download_dir: Path
) -> list[Path]:
    """某集删除时会动的文件（与 delete_local_video_files 的收集口径一致）：
    卡上记的 files（存在即收）+ task_dir 内的媒体文件；只收课程下载目录内的，
    跨课文件绝不收。"""
    candidates: list[Path] = []
    for raw in item.get("files") or []:
        try:
            path = path_context.normalize_runtime_path(str(raw))
        except Exception:
            continue
        if path.is_file() and _is_path_inside(path, download_dir):
            candidates.append(path)
    task_dir = _task_dir_of(item)
    if task_dir is not None:
        try:
            for path in task_dir.rglob("*"):
                if (
                    path.is_file()
                    and path.suffix.lower() in video_service.VIDEO_MEDIA_EXTENSIONS
                    and _is_path_inside(path, download_dir)
                ):
                    candidates.append(path)
        except OSError:
            pass
    return list(dict.fromkeys(candidates))


def _plan_course_deletion(
    course_key: str,
    episode_ids: list[str] | None,
    library_items: list[dict[str, Any]] | None,
    claims: list[dict[str, Any]] | None,
    progress: dict[str, Any] | None,
) -> dict[str, Any]:
    _item, _claim, local, _local_key = _resolve_entry(
        course_key, library_items, claims, progress
    )
    if local is None:
        raise ValueError("这门课尚未同步到本机，没有本地视频可删。")
    markdown_text = _text(local.get("markdown_path"))
    if not markdown_text:
        raise ValueError("这门课没有本地任务记录，无法定位下载目录。")
    markdown_path = Path(markdown_text).resolve()
    download_dir = _course_download_dir(local)
    if download_dir is None:
        raise ValueError("无法定位这门课的下载目录。")
    if download_dir.is_dir():
        _validate_course_download_dir(download_dir, markdown_path)
    wanted = {_text(value) for value in (episode_ids or []) if _text(value)}
    selected: list[tuple[str, dict[str, Any]]] = []
    for item_id, raw in _course_video_items(local):
        if wanted and item_id not in wanted:
            continue
        selected.append((item_id, raw))
    if wanted:
        found_ids = {item_id for item_id, _raw in selected}
        missing = sorted(wanted - found_ids)
        if missing:
            raise ValueError(f"找不到以下集：{', '.join(missing)}。")
    files: list[str] = []
    residue_files: list[str] = []
    for _item_id, raw in selected:
        for path in _episode_delete_candidates(raw, download_dir):
            files.append(str(path))
        task_dir = _task_dir_of(raw)
        if task_dir is not None:
            try:
                for path in sorted(task_dir.rglob("*")):
                    if not path.is_file():
                        continue
                    if ".part.alt" in path.name:
                        residue_files.append(str(path))
                    elif path.name.endswith(".mp4.part") and not path.name.startswith("."):
                        final = path.with_name(path.name[: -len(".part")])
                        if str(final) in files:
                            residue_files.append(str(path))
            except OSError:
                pass
    files = sorted(set(files), key=str.lower)
    residue_files = sorted(set(residue_files) - set(files), key=str.lower)
    freed = 0
    for raw_path in files:
        try:
            freed += Path(raw_path).stat().st_size
        except OSError:
            pass
    residue_freed = 0
    for raw_path in residue_files:
        try:
            residue_freed += Path(raw_path).stat().st_size
        except OSError:
            pass
    title = _text(local.get("title")) or course_key
    return {
        "course_key": course_key,
        "title": title,
        "download_dir": str(download_dir),
        "episode_ids": [item_id for item_id, _raw in selected],
        "episode_count": len(selected),
        "files": files,
        "file_count": len(files),
        "freed_bytes": freed,
        "freed_text": video_service.format_bytes(freed),
        "residue_files": residue_files,
        "residue_count": len(residue_files),
        "residue_freed_bytes": residue_freed,
        "residue_freed_text": video_service.format_bytes(residue_freed),
        "kept": KEPT_NOTE,
    }


def _write_restore_manifest(trash_dir: Path, course_key: str, moved: list[str]) -> None:
    """往回收站分组里写恢复记录（没有它，恢复时无法确定文件原来的位置）。"""
    manifest_path = trash_dir / RESTORE_MANIFEST_FILENAME
    data: dict[str, Any] = {"course_key": course_key, "files": []}
    try:
        if manifest_path.is_file():
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("files"), list):
                data = loaded
    except (OSError, ValueError):
        pass
    seen = {str(entry.get("path")) for entry in data["files"] if isinstance(entry, dict)}
    for raw_path in moved:
        if raw_path in seen:
            continue
        data["files"].append({"path": raw_path, "name": Path(raw_path).name})
        seen.add(raw_path)
    data["course_key"] = course_key
    data["deleted_at"] = _iso_now()
    try:
        manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def delete_course_videos(
    course_key: str,
    episode_ids: list[str] | None = None,
    *,
    library_items: list[dict[str, Any]] | None = None,
    claims: list[dict[str, Any]] | None = None,
    progress: dict[str, Any] | None = None,
    downloading: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """整课删（episode_ids 为空 = 全课；否则只删选中集）。

    删前必须先调 dry-run 拿数字，界面二次确认框显示的数字以它为准。
    媒体文件一律移进 ``_trash``（复用 delete_local_video_files），残留
    （``.alt*`` / 已删集的 ``.part``）直接删；幂等（已删过的再调返回已清理）。
    """
    if downloading:
        raise ValueError("有下载任务正在进行，请等下载完成后再删除。")
    plan = _plan_course_deletion(course_key, episode_ids, library_items, claims, progress)
    if dry_run:
        return {"ok": True, "dry_run": True, **plan}
    _item, _claim, local, _local_key = _resolve_entry(
        course_key, library_items, claims, progress
    )
    assert local is not None  # _plan_course_deletion 已校验过
    markdown_path = Path(_text(local.get("markdown_path"))).resolve()
    deleted_files: list[str] = []
    trash_dirs: list[str] = []
    errors: list[str] = []
    for item_id in plan["episode_ids"]:
        try:
            result = video_service.delete_local_video_files(markdown_path, item_id)
        except Exception as exc:  # noqa: BLE001 - 单集失败记下来，不中断其余集
            errors.append(f"第 {item_id} 集删除失败：{exc}")
            continue
        moved = [str(path) for path in (result.get("deleted") or [])]
        deleted_files.extend(moved)
        trash_dir = _text(result.get("trash_dir"))
        if trash_dir:
            if trash_dir not in trash_dirs:
                trash_dirs.append(trash_dir)
            _write_restore_manifest(Path(trash_dir), course_key, moved)
    residue_deleted: list[str] = []
    residue_freed = 0
    for raw_path in plan["residue_files"]:
        try:
            size = Path(raw_path).stat().st_size
            Path(raw_path).unlink()
            residue_deleted.append(raw_path)
            residue_freed += size
        except OSError:
            continue
    deleted_files = sorted(set(deleted_files), key=str.lower)
    # 释放字节以 dry-run 的 plan 数为准：文件已移进回收站，原路径已不存在，
    # 事后按原路径再 stat 只能得到 0。
    freed = plan["freed_bytes"]
    title = plan["title"]
    if not deleted_files and not residue_deleted and not errors:
        summary = f"《{title}》本地视频已清理（没有可删的文件）。"
    else:
        summary = (
            f"已删除《{title}》本地视频 {len(deleted_files)} 个，释放 "
            f"{video_service.format_bytes(freed)}。{KEPT_NOTE}"
        )
    if errors:
        summary += f" 有 {len(errors)} 集失败。"
    # 删后按磁盘现态重算（Y02 重扫口径）：返回里直接带刷新后的数字。
    fresh_progress = None
    try:
        from learning import progress_store as _progress_store

        fresh_progress = _progress_store.load_progress()
    except Exception:
        fresh_progress = progress
    fresh_entry: dict[str, Any] | None = None
    try:
        fresh_item, fresh_claim, fresh_local, _fk = _resolve_entry(
            course_key, library_items, claims, fresh_progress
        )
        if fresh_item is not None or fresh_local is not None:
            _fresh_active = _active_claim_for_item(claims, _text((fresh_item or {}).get("library_item_id"))) if fresh_item else None
            fresh_entry = build_entry(fresh_item, fresh_claim, fresh_local,
                                      course_key=_fk or course_key, active_claim=_fresh_active)
    except Exception:
        fresh_entry = None
    result: dict[str, Any] = {
        "ok": not errors,
        "dry_run": False,
        "course_key": course_key,
        "title": title,
        "deleted_count": len(deleted_files),
        "deleted_files": deleted_files,
        "deleted_dirs": trash_dirs,
        "trash_dirs": trash_dirs,
        "freed_bytes": freed,
        "freed_text": video_service.format_bytes(freed),
        "residue_deleted": residue_deleted,
        "residue_freed_bytes": residue_freed,
        "residue_freed_text": video_service.format_bytes(residue_freed),
        "errors": errors,
        "summary": summary,
        "entry": fresh_entry,
    }
    if errors:
        result["error"] = errors[0]
    return result


def delete_batch(
    course_keys: list[str],
    *,
    library_items: list[dict[str, Any]] | None = None,
    claims: list[dict[str, Any]] | None = None,
    progress: dict[str, Any] | None = None,
    downloading: bool = False,
) -> dict[str, Any]:
    """批量删：逐门执行整课删，任一门失败不中断其余门，汇总里逐门写清。"""
    if downloading:
        raise ValueError("有下载任务正在进行，请等下载完成后再删除。")
    results: list[dict[str, Any]] = []
    total_deleted = 0
    total_freed = 0
    for key in course_keys:
        course_key = _text(key)
        if not course_key:
            continue
        try:
            result = delete_course_videos(
                course_key,
                library_items=library_items,
                claims=claims,
                progress=progress,
                downloading=False,
            )
            results.append(
                {
                    "course_key": course_key,
                    "ok": bool(result.get("ok")),
                    "title": result.get("title") or course_key,
                    "deleted_count": result.get("deleted_count") or 0,
                    "freed_bytes": result.get("freed_bytes") or 0,
                    "freed_text": result.get("freed_text") or "",
                    "error": result.get("error") or "",
                }
            )
            total_deleted += int(result.get("deleted_count") or 0)
            total_freed += int(result.get("freed_bytes") or 0)
        except Exception as exc:  # noqa: BLE001 - 单门失败不中断其余门
            results.append(
                {
                    "course_key": course_key,
                    "ok": False,
                    "title": course_key,
                    "deleted_count": 0,
                    "freed_bytes": 0,
                    "freed_text": video_service.format_bytes(0),
                    "error": str(exc),
                }
            )
    return {
        "ok": all(entry["ok"] for entry in results),
        "results": results,
        "deleted_count": total_deleted,
        "freed_bytes": total_freed,
        "freed_text": video_service.format_bytes(total_freed),
        "summary": f"批量删除完成：{len(results)} 门课，共删除 {total_deleted} 个文件，释放 {video_service.format_bytes(total_freed)}。",
    }


# --------------------------------------------------------------------- 残留清理与存储总览


def _scan_residue_files(root: Path) -> list[Path]:
    """全树扫描残留文件（只读，与 _is_residue_file 同口径；不含 _trash 内）。"""
    found: list[Path] = []
    if not root.is_dir():
        return found
    try:
        candidates = list(root.rglob("*"))
    except OSError:
        return found
    for path in candidates:
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if rel.parts and rel.parts[0] == TRASH_DIRNAME:
            continue
        if _is_residue_file(path):
            found.append(path)
    return sorted(found, key=str)


def cleanup_residue(
    *,
    dry_run: bool = False,
    downloading: bool = False,
    downloads_root: Path | None = None,
) -> dict[str, Any]:
    """一键清理残留：全树 ``.alt*`` + ``.part``（X18 第 1+10 项）。

    删前须确认当时没有下载在跑（downloading 时直接拒绝）；规范 ``.mp4.part``
    只有最终成品已在时才删，断点续传用的 ``.part`` 保留。
    dry-run 只算不删，确认框显示的数字以它为准。
    """
    if downloading:
        raise ValueError("有下载任务正在进行，请等下载完成后再清理残留。")
    root = Path(downloads_root) if downloads_root is not None else video_service.downloads_dir()
    targets = _scan_residue_files(root)
    freed = 0
    for path in targets:
        try:
            freed += path.stat().st_size
        except OSError:
            pass
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "deleted": [],
            "deleted_count": len(targets),
            "freed_bytes": freed,
            "freed_text": video_service.format_bytes(freed),
            "scanned": len(targets),
            "summary": f"将清理下载残留 {len(targets)} 个文件，释放 {video_service.format_bytes(freed)}。",
        }
    deleted: list[str] = []
    deleted_freed = 0
    for path in targets:
        try:
            size = path.stat().st_size
            path.unlink()
            deleted.append(str(path))
            deleted_freed += size
        except OSError:
            continue
    return {
        "ok": True,
        "dry_run": False,
        "deleted": deleted,
        "deleted_count": len(deleted),
        "freed_bytes": deleted_freed,
        "freed_text": video_service.format_bytes(deleted_freed),
        "scanned": len(targets),
        "summary": f"已清理下载残留 {len(deleted)} 个文件，释放 {video_service.format_bytes(deleted_freed)}。",
    }


def storage_overview(
    library_items: list[dict[str, Any]] | None,
    claims: list[dict[str, Any]] | None,
    progress: dict[str, Any] | None,
    *,
    prefs: dict[str, Any] | None = None,
    downloading: bool = False,
) -> dict[str, Any]:
    """存储总览：总占用 + 磁盘可用空间 + 下载根目录 + 按课程占用排行。"""
    catalog = build_catalog(library_items, claims, progress, prefs=prefs, downloading=downloading)
    ranking = sorted(
        catalog["entries"], key=lambda e: -_as_int(e.get("downloaded_bytes"))
    )
    info = video_service.downloads_dir_info()
    trash = trash_list()
    return {
        "downloads_root": _text(info.get("path")),
        "free_bytes": _as_int(info.get("free_bytes")),
        "free_text": _text(info.get("free_text")),
        "total_bytes": _as_int(info.get("total_bytes")),
        "total_text": _text(info.get("total_text")),
        "total_downloaded_bytes": catalog["total_downloaded_bytes"],
        "total_downloaded_text": catalog["total_downloaded_text"],
        "total_residue_bytes": catalog["total_residue_bytes"],
        "total_residue_text": catalog["total_residue_text"],
        "ranking": ranking,
        "trash": trash,
        "trash_bytes": sum(_as_int(group.get("size_bytes")) for group in trash),
        "trash_text": video_service.format_bytes(
            sum(_as_int(group.get("size_bytes")) for group in trash)
        ),
        "downloading": bool(downloading),
    }


# --------------------------------------------------------------------- 回收站


def _trash_root() -> Path:
    return video_service.downloads_dir() / TRASH_DIRNAME


def _trash_roots() -> list[Path]:
    """全部回收站目录：下载根下的 _trash + 每门课下载目录下的 _trash。

    delete_local_video_files 把删掉的视频移进“该课下载目录/_trash”，
    所以回收站是按课分散的，只扫根 _trash 会漏掉全部。课程下载目录
    是下载根的直接子目录，只扫一层，不做全树 rglob。
    """
    roots: list[Path] = []
    try:
        base = video_service.downloads_dir()
    except Exception:
        return roots
    if not base.is_dir():
        return roots
    roots.append(base / TRASH_DIRNAME)
    try:
        children = list(base.iterdir())
    except OSError:
        children = []
    for child in children:
        if not child.is_dir() or child.name == TRASH_DIRNAME:
            continue
        candidate = child / TRASH_DIRNAME
        if candidate.is_dir():
            roots.append(candidate)
    return roots


def _find_trash_group(name: str) -> Path | None:
    """按分组名在全部回收站目录里找一组（恢复用）。"""
    for root in _trash_roots():
        candidate = root / name
        if candidate.is_dir():
            return candidate
    return None


def _trash_group_size(group: Path) -> int:
    total = 0
    try:
        for path in group.rglob("*"):
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def trash_list() -> list[dict[str, Any]]:
    """回收站分组：课程/时间/大小/剩余保留天数（按创建时间倒序）。"""
    now = _now()
    groups: list[dict[str, Any]] = []
    for root in _trash_roots():
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name, reverse=True)
        except OSError:
            continue
        for child in children:
            try:
                mtime = datetime.fromtimestamp(child.stat().st_mtime, tz=timezone.utc).astimezone()
            except OSError:
                continue
            age_days = max(0.0, (now - mtime).total_seconds() / 86400)
            try:
                size = _trash_group_size(child) if child.is_dir() else child.stat().st_size
            except OSError:
                size = 0
            groups.append(
                {
                    "name": child.name,
                    "is_dir": child.is_dir(),
                    "size_bytes": size,
                    "size_text": "",
                    "created_at": mtime.isoformat(timespec="seconds"),
                    "age_days": round(age_days, 1),
                    "expires_in_days": max(0, TRASH_RETENTION_DAYS - int(age_days)),
                    "expired": age_days >= TRASH_RETENTION_DAYS,
                    "has_manifest": (child / RESTORE_MANIFEST_FILENAME).is_file() if child.is_dir() else False,
                }
            )
    for group in groups:
        group["size_text"] = video_service.format_bytes(_as_int(group.get("size_bytes")))
    return groups


def empty_trash(*, dry_run: bool = False) -> dict[str, Any]:
    """清空回收站：删 ``_trash`` 下全部内容，真删、不可恢复，须二次确认。"""
    groups = trash_list()
    total_bytes = sum(_as_int(group.get("size_bytes")) for group in groups)
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "deleted_count": len(groups),
            "freed_bytes": total_bytes,
            "freed_text": video_service.format_bytes(total_bytes),
            "summary": f"将清空回收站 {len(groups)} 组，释放 {video_service.format_bytes(total_bytes)}，清空后不可恢复。",
        }
    removed = 0
    freed = 0
    errors: list[str] = []
    for root in _trash_roots():
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            children = []
        for child in children:
            try:
                size = _trash_group_size(child) if child.is_dir() else child.stat().st_size
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                removed += 1
                freed += size
            except OSError as exc:
                errors.append(f"删除 {child.name} 失败：{exc}")
    return {
        "ok": not errors,
        "dry_run": False,
        "deleted_count": removed,
        "freed_bytes": freed,
        "freed_text": video_service.format_bytes(freed),
        "errors": errors,
        "summary": f"回收站已清空，删除 {removed} 组，释放 {video_service.format_bytes(freed)}。",
    }


def restore_trash(name: str) -> dict[str, Any]:
    """从回收站恢复一组：按恢复记录移回原位置。

    原位置已有同名文件时改名恢复（``<名>_恢复<时间戳><后缀>``）并提示。
    没有恢复记录的分组（非课程册删的旧分组）无法确定原位置，直接报错，
    不猜、不乱放。
    """
    group_name = _text(name)
    if not group_name or "/" in group_name or "\\" in group_name or group_name in (".", ".."):
        raise ValueError("回收站分组名不正确。")
    group = _find_trash_group(group_name)
    if group is None:
        raise ValueError("回收站里没有这个分组。")
    manifest_path = group / RESTORE_MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise ValueError("该分组没有恢复记录，无法确定文件原来的位置，请手动从回收站找回。")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"恢复记录已损坏，无法恢复：{exc}") from exc
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list) or not files:
        raise ValueError("恢复记录里没有文件，无法恢复。")
    restored: list[str] = []
    renamed: list[str] = []
    errors: list[str] = []
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for entry in files:
        if not isinstance(entry, dict):
            continue
        original = _text(entry.get("path"))
        stored_name = _text(entry.get("name"))
        if not original or not stored_name:
            continue
        source = group / stored_name
        if not source.is_file():
            errors.append(f"{stored_name} 在回收站里找不到了。")
            continue
        target = Path(original)
        if target.exists():
            target = target.with_name(f"{target.stem}_恢复{stamp}{target.suffix}")
            renamed.append(str(target))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.replace(target)
            restored.append(str(target))
        except OSError as exc:
            errors.append(f"恢复 {stored_name} 失败：{exc}")
    try:
        manifest_path.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        if group.is_dir() and not any(group.iterdir()):
            group.rmdir()
    except OSError:
        pass
    return {
        "ok": not errors,
        "restored": restored,
        "restored_count": len(restored),
        "renamed": renamed,
        "errors": errors,
        "summary": f"已恢复 {len(restored)} 个文件回原位置。"
        + (f" 其中 {len(renamed)} 个因原位置已有同名文件而改名恢复。" if renamed else ""),
    }


def prune_expired_trash(now: datetime | None = None) -> dict[str, Any]:
    """清掉超过 7 天保留期的回收站分组（客户端启动时顺带调用，不弹窗）。

    只动 ``_trash`` 下的内容；任何单项失败都不抛错、不阻断启动。
    """
    moment = now or _now()
    pruned = 0
    freed = 0
    for root in _trash_roots():
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            try:
                mtime = datetime.fromtimestamp(child.stat().st_mtime, tz=timezone.utc).astimezone()
            except OSError:
                continue
            if (moment - mtime).total_seconds() < TRASH_RETENTION_DAYS * 86400:
                continue
            try:
                size = _trash_group_size(child) if child.is_dir() else child.stat().st_size
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                pruned += 1
                freed += size
            except OSError:
                continue
    return {
        "ok": True,
        "pruned": pruned,
        "freed_bytes": freed,
        "freed_text": video_service.format_bytes(freed),
    }
