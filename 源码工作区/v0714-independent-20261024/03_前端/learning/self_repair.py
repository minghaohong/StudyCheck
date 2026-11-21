# -*- coding: utf-8 -*-
"""升级后开机全量体检与自动修复。

学生原话（2026-11-13）：
> 「前端有一个更新后打开软件的修复，要全量扫，有问题就调用他本地的 codex 修复」

设计约束（每一条都对应一次现场事故）：

1. **扫描绝不写盘**。学生点「体检」不该改变任何数据；只有点「开始修复」才动。
2. **修复分三档，不许含糊**：
   - ``auto``  —— 本地算得出来，当场修；
   - ``codex`` —— 需要重新解析课程结构，本地解析不出来时调**本地 Codex CLI**；
   - ``manual`` —— 只能人来（md 已经不在磁盘上了）。
3. **失败不阻断、不静默**。每一项单独 try，失败写进结果给学生看，
   绝不因为第 3 项失败就不做第 4 项，也绝不假装成功。
4. **只补不覆盖**。片长、url、配置项一律「原值为空才写」，
   学生已经能用的东西一个字节都不改。
5. 全程 ``progress_callback`` 上报，前端逐条打勾。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from learning import course_adoption, duration_backfill, progress_io, progress_store
from storage import submission_store
from workflows import runtime_context
from storage import runtime_utils

ProgressCallback = Callable[[str], None] | None

LEVEL_INFO = "info"
LEVEL_WARN = "warn"
LEVEL_ERROR = "error"

KIND_AUTO = "auto"
KIND_CODEX = "codex"
KIND_MANUAL = "manual"

# 一轮最多交给 Codex 处理几门课程：单门要几十秒，串行太久学生只会以为卡死。
CODEX_BATCH = 8

# Codex 状态检测要跑一次 ``codex --version``，缓存起来避免体检多探一遍。
_CODEX_STATUS_CACHE: dict[str, Any] = {}
_CODEX_STATUS_TTL_SECONDS = 60.0

# 历史兜底值：没片长时拿作答窗口（20 分钟）冒充媒体时长留下的脏数据。
LEGACY_FALLBACK_SECONDS = 1200.0


def _emit(progress_callback: ProgressCallback, message: str) -> None:
    if not progress_callback:
        return
    try:
        progress_callback(str(message))
    except Exception:  # noqa: BLE001 - 进度上报失败不能影响修复
        pass


def _load_courses() -> tuple[dict[str, Any], dict[str, Any]]:
    progress = progress_io.load_progress(progress_store.LEARNING_PROGRESS_PATH)
    courses = progress.get("courses")
    if not isinstance(courses, dict):
        courses = {}
    return progress, courses


def _active_courses(courses: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """在用课程（跳过已归档的重复项）。"""
    return [
        (str(key), course)
        for key, course in courses.items()
        if isinstance(course, dict) and not course.get("archived_at")
    ]


def _course_markdown(course: dict[str, Any]) -> Path | None:
    """课程 md 的真实位置 —— 换机器 / 换用户名留下的旧绝对路径也要能接回来。

    现场（2026-11-20，学生截图）：课程记录里存的是
    ``C:////Users////Lenovo////AppData////Local////StudyCheck////user_data////imports////xxx.md``，
    当前用户不是 ``Lenovo``，`is_file()` 为假，体检就报「任务源文件已不在原位置」，
    而文件其实就在本机 ``imports/`` 里。

    解析口径统一在 :func:`storage.path_context.locate_markdown`：
    原路径 → 按 user_data 结构重映射 → 按文件名兜底。三处调用方（体检、状态快照、
    课程视图）必须走同一个，否则会出现「体检说能找到、界面说文件丢了」。
    """
    from storage import path_context

    raw = str(course.get("markdown_path") or "").strip()
    if not raw:
        return None
    return path_context.locate_markdown(raw)


def _item_is_video(item: dict[str, Any]) -> bool:
    return not bool(item.get("no_video"))


def _iter_items(course: dict[str, Any]) -> list[dict[str, Any]]:
    items = course.get("items")
    if isinstance(items, dict):
        return [dict(value) for value in items.values() if isinstance(value, dict)]
    if isinstance(items, list):
        return [value for value in items if isinstance(value, dict)]
    return []


def _iter_item_pairs(course: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """同 :func:`_iter_items`，但要带上 id。

    修复必须改**真身**（``course["items"][id]``），不能改 :func:`_iter_items`
    返回的拷贝——那是给只读体检用的，改拷贝等于没修。
    """
    items = course.get("items")
    if isinstance(items, dict):
        return [(str(key), value) for key, value in items.items() if isinstance(value, dict)]
    if isinstance(items, list):
        return [(str(index), value) for index, value in enumerate(items) if isinstance(value, dict)]
    return []


def _known_duration(item: dict[str, Any], declared_by_url: dict[str, float]) -> float:
    """这张卡「声明的片长」，按可信度从高到低取第一个正数。

    顺序对应 0.11.x 的字段迁移：课程配置声明 → 卡上声明 →
    卡上的 ``video_duration_seconds``。只读最后一项，就会把「片长只在课程配置里」
    的整门课判成「一集都没有片长」——现场 281 条假异常就是这么来的。

    刻意**不读** ``watch_summary.duration_seconds``：那是观看记录里的分母，
    不是声明。它能证明「学生看过」，却撑不起播放门槛（门槛读的是声明），
    拿它当片长只会让体检说「没事」而门槛照样回退 20 分钟。
    """
    from learning import repair_durations

    seconds = repair_durations.declared_seconds_for_url(declared_by_url, item.get("url"))
    if seconds > 0:
        return float(seconds)
    for key in ("declared_seconds", "declared_video_duration_seconds", "video_duration_seconds"):
        seconds = _as_float(item.get(key))
        if seconds > 0:
            return seconds
    return 0.0


# --------------------------------------------------------------------------- #
# 扫描
# --------------------------------------------------------------------------- #


def _check_version_pointer() -> dict[str, Any]:
    """安装包已换成新版，但热更新指针还停在旧版本 —— 会交接回旧版本。"""
    from storage import config_store
    from update import version_manager

    app_version = str(config_store.APP_VERSION or "").strip()
    base = version_manager.default_base_dir()
    current = version_manager.read_current(base)
    pointer_version = str(current.get("version") or "").strip()
    if not pointer_version or not app_version:
        return _item("version_pointer", "启动版本指针", LEVEL_INFO, 0, KIND_AUTO, "没有热更新指针，无需处理。")
    if not version_manager.is_newer(app_version, pointer_version):
        return _item(
            "version_pointer", "启动版本指针", LEVEL_INFO, 0, KIND_AUTO,
            f"指针 {pointer_version}，当前程序 {app_version}，一致。",
        )
    return _item(
        "version_pointer", "启动版本指针", LEVEL_WARN, 1, KIND_AUTO,
        f"热更新指针还停在 {pointer_version}，当前程序是 {app_version}。"
        "不修的话下次启动会被交接回旧版本（「更新了还是旧版」）。",
        samples=[f"{pointer_version} → {app_version}"],
    )


def _check_duplicate_courses(courses: dict[str, Any]) -> dict[str, Any]:
    """同一份教材被导入多次 → 多门课、进度各算各的。"""
    groups: dict[str, list[str]] = {}
    for key, course in _active_courses(courses):
        content_key = str(course.get("content_key") or "")
        digest = content_key.rsplit("_", 1)[-1] if "_" in content_key else content_key
        if len(digest) < 8:
            continue
        groups.setdefault(digest, []).append(key)
    dupes = {digest: keys for digest, keys in groups.items() if len(keys) > 1}
    count = sum(len(keys) - 1 for keys in dupes.values())
    samples = [f"{len(keys)} 门：{keys[0][:28]}…" for keys in list(dupes.values())[:3]]
    return _item(
        "duplicate_courses", "重复导入的课程", LEVEL_WARN if count else LEVEL_INFO, count, KIND_AUTO,
        f"{count} 门课程与其它课程是同一份教材（内容摘要相同）。会多占课程列表、进度分开算。"
        if count else "没有重复导入的课程。",
        samples=samples,
    )


def _check_task_config(courses: dict[str, Any]) -> dict[str, Any]:
    """有 md 但没有可用 task_config —— 课程打不开、题面与片长全空。"""
    missing: list[str] = []
    for _key, course in _active_courses(courses):
        markdown = _course_markdown(course)
        if markdown is None or not markdown.is_file():
            continue
        config_path = runtime_context.task_config_path_for_markdown(markdown)
        if not config_path.is_file():
            missing.append(markdown.name)
    return _item(
        "task_config_gap", "课程结构配置", LEVEL_ERROR if missing else LEVEL_INFO,
        len(missing), KIND_CODEX,
        f"{len(missing)} 门课程的解析配置缺失，需要重新解析（本地解析不出来时调用本地 Codex）。"
        if missing else "在用课程的解析配置齐全。",
        samples=missing[:5],
    )


def _check_durations(courses: dict[str, Any]) -> dict[str, Any]:
    """片长缺失：会被 1200 秒兜底，短片永远「看不完」。

    统计口径（2026-11-20 重定，现场 281 条假异常）：

    * **按视频去重**。同一集在课程配置、视频索引、分集 ``task.json`` 里各出现
      一次，按「磁盘记录」数就会翻两三倍；
    * **兼容读取**（见 :func:`_known_duration`）。0.11.x 之后片长只存在
      ``task_config.video_tasks`` 里，卡上那份常年是空的，只读卡等于「整门课
      都没有片长」；
    * **不适用不计**。``no_video`` 卡、没有链接的卡没有「片长」这个概念，
      算进来只会把数字撑大，学生却一条都修不了。
    """
    missing = 0
    total = 0
    samples: list[str] = []
    seen: set[str] = set()
    for course_key, course in _active_courses(courses):
        declared = _declared_by_url(course)
        local = 0
        for video_id, item in _iter_item_pairs(course):
            if not _item_is_video(item) or item.get("active") is False:
                continue
            if not str(item.get("url") or "").strip():
                continue  # 没有链接就没有片长可言，计进缺失会误导
            unique = f"{course_key}:{video_id}"
            if unique in seen:
                continue
            seen.add(unique)
            total += 1
            if _known_duration(item, declared) > 0:
                continue
            local += 1
        if local:
            missing += local
            if len(samples) < 5:
                samples.append(f"{str(course.get('title') or '课程')[:18]}：{local} 个视频")
    detail = (
        f"{missing} / {total} 个视频没有片长（按视频去重；课程配置已声明的算有效）。"
        "没有片长时播放门槛会回退 20 分钟，短片永远达不到完成标准。"
        if missing else f"在用视频都有片长（{total} 个）。"
    )
    return _item(
        "duration_gap", "视频片长", LEVEL_WARN if missing else LEVEL_INFO, missing, KIND_AUTO,
        detail, samples=samples,
    )


def _check_duration_mismatch(courses: dict[str, Any]) -> dict[str, Any]:
    """卡片片长与课程配置声明不一致：卡上是 0，配置里已有正数声明。

    这是 2026-11-21 体检验证挖出的旧快照清零 bug（v0.12.1 收尾④-②）的
    唯一可见信号：旧进度副本一保存就把磁盘卡片从 284 清回 3，而配置没动，
    所以 ``duration_gap`` 仍报 6、清零完全不可见。

    口径（与 ``duration_gap`` 是不同的问题数，不要混着数）：

    * 只数「配置已声明、卡上却是 0」的卡。反向（卡有值、配置 0）是媒体回填
      写完卡、还没同步配置的中间态，``_known_duration`` 本来就认卡值，
      不影响任何判定，不报；
    * 无视频卡、停用的卡、没链接的卡不计，与 ``_check_durations`` 同口径；
    * 0.11.x 之后「片长只存在 task_config 里」是正常形态，这项报的正是
      「卡上那份缓存还是空的」——本身不影响播放门槛（门槛读配置），
      但它是旧快照清零的信号；修复只是把配置声明同步回卡片，不改任何判定。
    """
    from learning import repair_durations

    mismatched = 0
    samples: list[str] = []
    seen: set[str] = set()
    for course_key, course in _active_courses(courses):
        declared = _config_declared_by_url(course)
        local = 0
        for video_id, item in _iter_item_pairs(course):
            if not _item_is_video(item) or item.get("active") is False:
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue  # 没有链接就没有可比的声明
            unique = f"{course_key}:{video_id}"
            if unique in seen:
                continue
            seen.add(unique)
            if _as_float(item.get("video_duration_seconds")) > 0:
                continue
            if repair_durations.declared_seconds_for_url(declared, url) <= 0:
                continue
            local += 1
        if local:
            mismatched += local
            if len(samples) < 5:
                samples.append(f"{str(course.get('title') or '课程')[:18]}：{local} 张卡")
    detail = (
        f"{mismatched} 张卡的片长与课程配置不一致：卡上是 0，课程配置里已有声明。"
        "通常是旧进度副本保存时把卡上片长清零了（配置没动，所以片长缺失体检看不出来）。"
        "修复会把配置里的声明同步回卡片，不动已有片长的卡。"
        if mismatched else "卡片片长与课程配置声明一致。"
    )
    return _item(
        "duration_mismatch", "卡片与配置片长不一致", LEVEL_WARN if mismatched else LEVEL_INFO,
        mismatched, KIND_AUTO, detail, samples=samples,
    )


def _check_download_dir(courses: dict[str, Any]) -> dict[str, Any]:
    """下载目录指向已失效的绝对路径（换盘 / 换机器 / 换安装位置）。"""
    root = runtime_context.DOWNLOADS_DIR
    drifted: list[str] = []
    for _key, course in _active_courses(courses):
        raw = str(course.get("download_dir") or "").strip()
        if not raw:
            continue
        path = Path(raw)
        try:
            path.resolve(strict=False).relative_to(root.resolve(strict=False))
        except (ValueError, OSError):
            drifted.append(str(course.get("title") or path.name)[:20])
    return _item(
        "download_dir_drift", "下载目录", LEVEL_WARN if drifted else LEVEL_INFO,
        len(drifted), KIND_AUTO,
        f"{len(drifted)} 门课程的下载目录不在当前数据目录下（换机器/换安装位置导致），"
        "会显示「需要重新下载」。"
        if drifted else "下载目录都在当前数据目录下。",
        samples=drifted[:5],
    )


def _candidate_task_dirs(card: dict[str, Any], course: dict[str, Any]) -> list[Path]:
    """这张卡「视频可能在哪」的候选目录：卡上记的那一个，加上按课程目录重建的那个。

    换过盘 / 换过安装位置 / 搬过数据目录之后，卡上的 ``task_dir`` 是旧机器的
    绝对路径，重建出来的才是当前真实目录。
    """
    from services import video_service
    from storage import path_context

    dirs: list[Path] = []
    raw = str(card.get("task_dir") or "").strip()
    if raw:
        dirs.append(path_context.normalize_runtime_path(raw))
    download_dir = str(course.get("download_dir") or "").strip()
    if download_dir:
        try:
            rebuilt = video_service.learning_task_dir(
                path_context.normalize_runtime_path(download_dir),
                card,
                card,
                int(card.get("index") or card.get("video_number") or 1),
            )
        except Exception:  # noqa: BLE001 - 重建失败就只查卡上那个
            rebuilt = None
        if isinstance(rebuilt, Path):
            dirs.append(rebuilt)
    unique: list[Path] = []
    for path in dirs:
        if all(str(path) != str(other) for other in unique):
            unique.append(path)
    return unique


def _unregistered_media(card: dict[str, Any], course: dict[str, Any]) -> tuple[Path, list[Path]] | None:
    """文件已经在本地、但进度卡认不出来的视频。

    返回 ``(任务目录, 媒体文件列表)``；认得出或本来就没下载就返回 ``None``。
    """
    from learning import file_locator

    if card.get("active") is False or card.get("no_video"):
        return None
    if file_locator.first_existing_video_file(card) is not None:
        return None
    for task_dir in _candidate_task_dirs(card, course):
        if not task_dir.is_dir():
            continue
        media = sorted(
            (
                path
                for path in task_dir.rglob("*")
                if path.is_file() and path.suffix.lower() in file_locator.VIDEO_EXTENSIONS
            ),
            key=lambda path: (path.stat().st_mtime, path.stat().st_size),
            reverse=True,
        )
        if media:
            return task_dir, media
    return None


def _check_download_unrecognized(courses: dict[str, Any]) -> dict[str, Any]:
    """视频已经下到本地，进度卡却认不出来 —— 卡片一直显示「在线学习 / 先下载这条」。

    现场（2026-11-20）：下载完成后卡片文案不变，学生再点一次又重新下载，
    看起来就是「下载完了卡住、不出播放器」。根因是判定「能不能播」只看
    ``files`` / ``task_dir`` 两个字段，而它们指向的是上一台机器 / 上一个
    数据目录的绝对路径，磁盘上其实躺着能播的文件。
    """
    drifted: list[str] = []
    for _key, course in _active_courses(courses):
        for _video_id, card in _iter_item_pairs(course):
            found = _unregistered_media(card, course)
            if found is None:
                continue
            task_dir, media = found
            drifted.append(f"{str(card.get('title') or '视频')[:16]}：{len(media)} 个文件在 {task_dir.name}")
    count = len(drifted)
    return _item(
        "download_unrecognized", "已下载但未登记的视频",
        LEVEL_WARN if count else LEVEL_INFO, count, KIND_AUTO,
        f"{count} 个视频的文件已经在本地，但进度记录没记上（换盘 / 换安装位置 / 搬过数据目录后最常见）。"
        "界面会一直显示「在线学习 / 先下载这条」，点了又重新下载一遍。"
        if count else "本地视频文件与进度记录一致。",
        samples=drifted[:5],
    )


def _check_download_failures(courses: dict[str, Any]) -> dict[str, Any]:
    """反复下载仍然失败的视频 —— 再点「下载」也没用，得换链接或换网络。

    现场（2026-11-20，谢尧明 / 汤锵华）：「第 63 条一直下载不成功」「下完之后
    突然跳到 63，一直在下」。批处理只按「有没有本地文件」挑待下载项，
    失败不计数，同一条每批都被重新挑中，整批永远结束不了。
    现在连续失败到上限就停下来，并在体检里点名，学生才知道卡在哪一条。
    """
    from services import video_service

    failed: list[str] = []
    for _key, course in _active_courses(courses):
        for _video_id, card in _iter_item_pairs(course):
            if card.get("active") is False or card.get("no_video"):
                continue
            if not video_service.is_exhausted_download_attempt(card):
                continue
            error = str(card.get("download_last_error") or "").strip()[:24]
            failed.append(f"{str(card.get('title') or '视频')[:16]}：{error or '多次失败'}")
    count = len(failed)
    return _item(
        "download_repeated_failure", "反复下载失败的视频",
        LEVEL_ERROR if count else LEVEL_INFO, count, KIND_MANUAL,
        f"{count} 个视频连续下载多次都失败，已经停止自动重试（否则整批下载会一直卡在它们上面）。"
        "这些需要换链接、换网络，或点「无声·点此重下」手动再试一次。"
        if count else "没有反复失败的视频。",
        samples=failed[:5],
    )


def _broken_media(card: dict[str, Any]) -> list[Path] | None:
    """卡片**登记为已下载**、点开却播不出来的坏文件（0 字节空壳）。

    只看 ``files`` 里登记过的东西：登记了、文件也在，大小却是 0，就是下载
    被打断留下的壳。只要还有**一个**非空文件就返回 ``None`` —— 多文件任务
    不许因为一个坏件被整卡重下。

    刻意不扫任务目录：没登记过的空文件本来就该由下载流程自己重下
    （``existing_local_files_for_item`` 已经不把 0 字节当「已下载」）。
    """
    from services import video_service
    from storage import path_context

    if card.get("active") is False or card.get("no_video"):
        return None
    broken: list[Path] = []
    for raw in card.get("files") or []:
        if not str(raw).strip():
            continue
        path = path_context.normalize_runtime_path(str(raw))
        if not path.is_file():
            continue
        if video_service.is_non_empty_media_file(path):
            return None
        broken.append(path)
    return broken or None


def _check_unplayable_media(courses: dict[str, Any]) -> dict[str, Any]:
    """文件在本地、但小得根本播不了 —— 卡片显示已下载，点开一个画面都没有。

    现场（2026-11-20，刘家志「部分视频无法观看」/ 廖奕桢「一直下载不完全、
    视频点不进去」）。下载被打断会留下两种残骸，旧逻辑都算「已下载」：

    * **0 字节空壳**：mp4 还没写头；
    * **半截文件**：断在几 KB，大小非零，播放器打开就是黑屏。

    判据见 ``video_service.is_non_empty_media_file()``。
    """
    broken: list[str] = []
    for _key, course in _active_courses(courses):
        for _video_id, card in _iter_item_pairs(course):
            found = _broken_media(card)
            if not found:
                continue
            broken.append(f"{str(card.get('title') or '视频')[:16]}：{_media_size_label(found[0])}")
    count = len(broken)
    return _item(
        "unplayable_media", "打不开的视频文件",
        LEVEL_WARN if count else LEVEL_INFO, count, KIND_AUTO,
        f"{count} 个视频的文件是空的或只有几 KB（下载被打断留下的残骸），在软件里点开会播不出来。"
        "修复会清掉这些坏记录，让它们重新下载。"
        if count else "本地视频文件都完整。",
        samples=broken[:5],
    )


def _media_size_label(path: Path) -> str:
    """把「这个文件坏成什么样」说清楚：空壳和半截要能分开。"""
    try:
        size = path.stat().st_size
    except OSError:
        return f"{path.name} 已经读不到了"
    if size <= 0:
        return f"{path.name} 是 0 字节空壳"
    return f"{path.name} 只有 {max(1, size // 1024)} KB，没下载完"


def _check_self_check_orphans() -> dict[str, Any]:
    """自查状态文件指向已被去重删掉的提交 id —— 「未改动」路径必然报错。"""
    db_path = runtime_context.DB_PATH
    state_dir = Path(db_path).parent / "self_check_state"
    if not state_dir.is_dir():
        return _item("self_check_orphan", "自查状态指针", LEVEL_INFO, 0, KIND_AUTO, "没有自查状态文件。")
    try:
        known = {
            str(row.get("id") or "")
            for row in submission_store.list_submissions(db_path)
        }
    except Exception:
        known = set()
    orphans = 0
    for path in state_dir.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        submission_id = str((payload or {}).get("submission_id") or "").strip()
        if submission_id and submission_id not in known:
            orphans += 1
    return _item(
        "self_check_orphan", "自查状态指针", LEVEL_WARN if orphans else LEVEL_INFO,
        orphans, KIND_AUTO,
        f"{orphans} 份自查状态指向已经不存在的历史提交。点「重试云端提交」会报「找不到本地记录」。"
        if orphans else "自查状态指针都有效。",
    )


def _check_dirty_watch(courses: dict[str, Any]) -> dict[str, Any]:
    """观看数据里的**错误值**：1200 秒脏分母、播放位置超出片长。

    现场实测（2026-11-13 真实数据）：2 张卡的 ``duration_seconds`` 恰好 1200，
    其中一张真实片长 41 秒、落库位置 31.07 秒 → 2.6%，永远够不到 85%。
    这不是"没看"，是**分母被作答窗口冒充了**。

    读取侧已经会单向校正，但存量的错误值不改正，换台机器/降级版本又会犯；
    所以这里把错误值真正写回正确值。
    """
    dirty_duration = 0
    overflow = 0
    samples: list[str] = []
    for _key, course in _active_courses(courses):
        declared = _declared_by_url(course)
        for item in _iter_items(course):
            summary = item.get("watch_summary")
            if not isinstance(summary, dict):
                continue
            duration = _as_float(summary.get("duration_seconds"))
            position = _as_float(summary.get("max_position_seconds"))
            real = _real_duration(item, declared)
            if duration and abs(duration - LEGACY_FALLBACK_SECONDS) < 0.5 and real > 0:
                dirty_duration += 1
                if len(samples) < 5:
                    samples.append(f"{str(item.get('title') or '卡片')[:16]}：1200 秒 → {int(real)} 秒")
            if duration > 0 and position > duration * 1.02:
                overflow += 1
    total = dirty_duration + overflow
    return _item(
        "dirty_watch", "观看数据错误值", LEVEL_WARN if total else LEVEL_INFO, total, KIND_AUTO,
        f"{dirty_duration} 张卡的分母被 1200 秒兜底值冒充，{overflow} 张卡的播放位置超出片长。"
        "不改正的话，这些卡永远显示「看完了没达标」。"
        if total else "观看数据没有发现错误值。",
        samples=samples,
    )


def _check_placeholder_cards(courses: dict[str, Any]) -> dict[str, Any]:
    """整门课都是占位卡：没有标题、没有链接、没有顺序 —— 不是真课程。

    现场实测：一门 2200 条记录的课程，每张卡只有 ``completed/files/note`` 三个字段，
    连标题都没有，md 也已经不在了。它会一直占着课程列表、撑大进度文件，
    但学生打开只能看到一片空白。
    """
    placeholders: list[str] = []
    for _key, course in _active_courses(courses):
        items = _iter_items(course)
        if not items:
            continue
        hollow = [
            item for item in items
            if not str(item.get("url") or "").strip() and not str(item.get("title") or "").strip()
        ]
        if len(hollow) == len(items) and len(items) >= 20:
            placeholders.append(f"{str(course.get('title') or '未命名课程')[:20]}（{len(items)} 条）")
    return _item(
        "placeholder_course", "空壳课程", LEVEL_WARN if placeholders else LEVEL_INFO,
        len(placeholders), KIND_AUTO,
        f"{len(placeholders)} 门课整门都是占位数据（无标题/无链接），不可能是真课程。"
        "会占用课程列表并撑大进度文件；修复会把它们移出列表（数据保留，可回滚）。"
        if placeholders else "没有空壳课程。",
        samples=placeholders[:5],
    )


def _config_declared_by_url(course: dict[str, Any]) -> dict[str, float]:
    """只读 task_config 的「url → 声明片长」映射（不含卡片自身的声明字段）。

    体检 `_check_duration_mismatch` 必须拿纯配置声明去比卡片值：卡片自己的
    ``declared_seconds`` 一旦混进来，「卡上是 0、配置里有数」这条就再也
    分辨不出来了。
    """
    mapping: dict[str, float] = {}
    markdown = _course_markdown(course)
    config: dict[str, Any] = {}
    if markdown is not None and markdown.is_file():
        try:
            config = runtime_context.load_task_config(markdown) or {}
        except Exception:
            config = {}
    tasks = config.get("video_tasks") if isinstance(config.get("video_tasks"), list) else []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        url = str(task.get("url") or "").strip()
        seconds = _as_float(task.get("video_duration_seconds"))
        if url and seconds > 0:
            mapping[url] = seconds
    return mapping


def _declared_by_url(course: dict[str, Any]) -> dict[str, float]:
    """课程里「url → 真实片长」的映射，来自卡片自身与 task_config 声明。"""
    mapping = _config_declared_by_url(course)
    for item in _iter_items(course):
        url = str(item.get("url") or "").strip()
        seconds = _as_float(item.get("declared_seconds")) or _as_float(
            item.get("declared_video_duration_seconds")
        )
        if url and seconds > 0:
            mapping.setdefault(url, seconds)
    return mapping


def _real_duration(item: dict[str, Any], declared_by_url: dict[str, float]) -> float:
    """这张卡的真实片长（声明 > 本地探测 > 0）。取不到就是 0，绝不拿 1200 冒充。"""
    from learning import repair_durations

    seconds = repair_durations.declared_seconds_for_url(declared_by_url, item.get("url"))
    if seconds > 0:
        return float(seconds)
    for key in ("declared_seconds", "declared_video_duration_seconds", "video_duration_seconds"):
        seconds = _as_float(item.get(key))
        if 0 < seconds < LEGACY_FALLBACK_SECONDS:
            return seconds
    return 0.0


def _as_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _check_markdown_missing(courses: dict[str, Any]) -> dict[str, Any]:
    """md 真丢了 —— 程序造不出来，只能人工重新导入。"""
    missing: list[str] = []
    for _key, course in _active_courses(courses):
        markdown = _course_markdown(course)
        if markdown is None:
            continue
        if not markdown.is_file():
            missing.append(str(course.get("title") or markdown.name)[:24])
    return _item(
        "markdown_missing", "课程源文件", LEVEL_ERROR if missing else LEVEL_INFO,
        len(missing), KIND_MANUAL,
        f"{len(missing)} 门课程的 md 已不在磁盘上。需要学生重新导入同一份任务文件（不会再新增课程）。"
        if missing else "所有课程的 md 都在。",
        samples=missing[:5],
    )


def _item(
    item_id: str,
    title: str,
    level: str,
    count: int,
    kind: str,
    detail: str,
    *,
    samples: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "title": title,
        "level": level,
        "count": int(count),
        "kind": kind,
        "detail": str(detail),
        "samples": list(samples or []),
        "needs_repair": bool(count),
    }


def scan(progress_callback: ProgressCallback = None) -> dict[str, Any]:
    """全量体检（只读）。返回逐项结论 + 汇总。"""
    _emit(progress_callback, "正在读取本地学习记录…")
    progress, courses = _load_courses()
    checks = (
        ("正在检查启动版本…", _check_version_pointer, ()),
        ("正在检查重复导入的课程…", _check_duplicate_courses, (courses,)),
        ("正在检查课程解析配置…", _check_task_config, (courses,)),
        ("正在检查视频片长…", _check_durations, (courses,)),
        ("正在检查卡片与配置片长是否一致…", _check_duration_mismatch, (courses,)),
        ("正在检查下载目录…", _check_download_dir, (courses,)),
        ("正在检查已下载的视频…", _check_download_unrecognized, (courses,)),
        ("正在检查视频文件是否完整…", _check_unplayable_media, (courses,)),
        ("正在检查下载失败记录…", _check_download_failures, (courses,)),
        ("正在检查自查状态指针…", _check_self_check_orphans, ()),
        ("正在检查观看数据错误值…", _check_dirty_watch, (courses,)),
        ("正在检查空壳课程…", _check_placeholder_cards, (courses,)),
        ("正在检查课程源文件…", _check_markdown_missing, (courses,)),
    )
    items: list[dict[str, Any]] = []
    for message, func, args in checks:
        _emit(progress_callback, message)
        try:
            items.append(func(*args))
        except Exception as exc:  # noqa: BLE001 - 单项体检失败不能中断整体
            items.append(
                _item(
                    str(getattr(func, "__name__", "check")).replace("_check_", ""),
                    "体检项执行失败", LEVEL_WARN, 0, KIND_MANUAL,
                    f"{type(exc).__name__}: {exc}",
                )
            )
    codex = _codex_status()
    needs = [item for item in items if item["needs_repair"]]
    return {
        "ok": True,
        "items": items,
        "codex": codex,
        "summary": {
            "total": len(items),
            "needs_repair": len(needs),
            "auto": sum(1 for i in needs if i["kind"] == KIND_AUTO),
            "codex": sum(1 for i in needs if i["kind"] == KIND_CODEX),
            "manual": sum(1 for i in needs if i["kind"] == KIND_MANUAL),
            "active_courses": len(_active_courses(courses)),
            # 顶部状态栏只读这两个字段，不必再为了「能不能用 Codex」发一次探测。
            "codex_state": str(codex.get("state") or ""),
            "codex_label": str(codex.get("label") or ""),
            "codex_detail": str(codex.get("detail") or ""),
            "scanned_at": runtime_utils.now_text(),
            "progress_bytes": progress_store.LEARNING_PROGRESS_PATH.stat().st_size
            if progress_store.LEARNING_PROGRESS_PATH.is_file() else 0,
        },
    }


def _codex_status(force: bool = False) -> dict[str, Any]:
    """本地 Codex 到底能不能用 —— 四种状态，不许用「检测到」糊过去。

    学生原话（2026-11-20）：「把 codex 自查的状态写明确一点」。

    旧实现只判「命令路径找不找得到」，于是三种完全不同的处境被压成一句话：
    装好了能用、装了一半起不来、检测本身出错，界面上都是「已检测到本地 Codex」。
    学生按这句话去点「一键修复」，直到最后一档兜底才发现跑不通，
    只能看到一句「请检查是否已登录、额度是否用尽」——排查方向全错。

    现在复用 ``codex_setup.check_cli()`` 的细分结论（它会真的执行
    ``codex --version``），并把「这一状态会导致什么」写进 ``detail``：

    ============ ================================================
    ``ready``      能用；需要模型兜底的项会被自动处理
    ``missing``    没装；需要重新解析的课程只能重新导入任务文件
    ``launch_failed`` 装了但起不来（半装 / PATH 里是不可执行文件）
    ``probe_error``  检测过程本身出错，**无法判断**，不是「没装」
    ============ ================================================

    ``check_cli()`` 会跑一次子进程，所以带 60 秒进程内缓存：一次体检只探一遍。
    """
    global _CODEX_STATUS_CACHE
    now = time.time()
    if (
        not force
        and _CODEX_STATUS_CACHE.get("result")
        and now - float(_CODEX_STATUS_CACHE.get("at") or 0) < _CODEX_STATUS_TTL_SECONDS
    ):
        return dict(_CODEX_STATUS_CACHE["result"])

    result = _probe_codex_status()
    _CODEX_STATUS_CACHE = {"at": now, "result": dict(result)}
    return result


def codex_status(force: bool = False) -> dict[str, Any]:
    """给界面用的公开入口：顶部状态栏、体检面板、修复结论都读这一份。

    只有这一个口径 —— 别处再写一套「命令在不在」的判断，就会出现
    「状态栏说可用、点进去说没装」这种自相矛盾。
    """
    return _codex_status(force=force)


def _probe_codex_status() -> dict[str, Any]:
    """真正去问一次 Codex CLI，把结论翻成四种状态。"""
    try:
        from workflows import codex_setup

        check = codex_setup.check_cli()
    except Exception as exc:  # noqa: BLE001
        # 检测本身出错（权限/配置损坏）与「确实没装」是两码事，不能一律说成
        # 「没有找到 Codex CLI」，否则用户按错误提示去装也没用（9.21：可诊断）。
        error = f"{type(exc).__name__}: {exc}"
        return {
            "available": False,
            "state": "probe_error",
            "label": "Codex 检测出错",
            "note": f"检测本地 Codex CLI 时出错，无法确认是否可用：{error}",
            "detail": "这次没判断出能不能用，不等于没装。点「检测 Codex」再试一次。",
            "command": "",
            "version": "",
            "status_code": "",
            "error": error,
        }

    status_code = str(check.get("status_code") or "")
    command_status = check.get("command_status") or {}
    command = str(command_status.get("command") or "")
    version = str(command_status.get("version") or "").strip()
    error = str(command_status.get("error") or "")

    if check.get("ok") or status_code == "codex_command_ok":
        return {
            "available": True,
            "state": "ready",
            "label": "Codex 可用",
            "note": "",
            "detail": "需要模型兜底的项会在「一键修复」里自动处理。",
            "command": command,
            "version": version.splitlines()[0][:60] if version else "",
            "status_code": status_code,
            "error": "",
        }
    if status_code == "codex_launch_failed":
        return {
            "available": False,
            "state": "launch_failed",
            "label": "Codex 起不来",
            "note": f"Codex 命令入口存在，但无法正常启动：{error or '版本检测未通过'}",
            "detail": "装了一半或 PATH 里是不可执行的 codex 文件；点「修复 Codex」重装，这期间模型兜底不会生效。",
            "command": command,
            "version": "",
            "status_code": status_code,
            "error": error,
        }
    # codex_missing / nodejs_missing / nodejs_incomplete 都归「没装」：
    # 从学生视角都指向同一个动作 —— 先把 Codex 装上。
    return {
        "available": False,
        "state": "missing",
        "label": "Codex 未安装",
        "note": str(check.get("user_message") or "没有找到本地 Codex CLI。"),
        "detail": "需要重新解析的课程不会自动处理，只能重新导入任务文件；点「修复 Codex」可以装上。",
        "command": command,
        "version": "",
        "status_code": status_code,
        "error": error,
    }


# --------------------------------------------------------------------------- #
# 修复
# --------------------------------------------------------------------------- #


def _step(step_id: str, title: str) -> dict[str, Any]:
    return {"id": step_id, "title": title, "status": "running", "message": "", "fixed": 0, "skipped": False}


def repair(
    *,
    scan_result: dict[str, Any] | None = None,
    use_codex: bool = True,
    only: list[str] | None = None,
    progress_callback: ProgressCallback = None,
) -> dict[str, Any]:
    """按体检结论逐项修复。每项独立 try，失败只记账不中断。

    ``only`` 给了就只跑这几项（界面上的「只修这一项」按钮），
    避免学生点一次就把 94 门课程全部重解析一遍。
    """
    result = scan_result or scan(progress_callback)
    wanted = {str(item) for item in only} if only else None
    steps: list[dict[str, Any]] = []
    touched_progress = False
    progress, courses = _load_courses()
    # 修复前后的异常数：学生要能一眼看出「点了这一下，数字真的降了」。
    # 只有数字不降时才最容易被当成「修复无效」——现场 281 条就是这么来的。
    labels = {
        str(item.get("id")): str(item.get("title") or item.get("id"))
        for item in result.get("items") or []
    }
    before_counts = {
        str(item.get("id")): int(item.get("count") or 0)
        for item in result.get("items") or []
        if item.get("needs_repair")
    }
    after_counts: dict[str, int] = {}

    def run(step_id: str, title: str, worker: Callable[[dict[str, Any]], str]) -> None:
        nonlocal touched_progress
        step = _step(step_id, title)
        steps.append(step)
        _emit(progress_callback, f"{title}…")
        try:
            message = worker(step)
            step["status"] = "done"
            step["message"] = message
        except Exception as exc:  # noqa: BLE001 - 单项失败不能拖垮整体
            step["status"] = "failed"
            step["message"] = f"{type(exc).__name__}: {exc}"
        if step["fixed"]:
            touched_progress = True

    for item in result.get("items") or []:
        if not item.get("needs_repair"):
            continue
        item_id = str(item.get("id") or "")
        if wanted is not None and item_id not in wanted:
            continue

        if item_id == "version_pointer":
            def fix_pointer(step: dict[str, Any]) -> str:
                import sys

                from storage import config_store
                from update import version_manager

                if not getattr(sys, "frozen", False):
                    # 源码运行没有安装布局，改指针只会把学生机器指到 python.exe 上
                    step["skipped"] = True
                    return "源码运行模式，不改动启动指针。"
                base = version_manager.default_base_dir()
                payload = version_manager.activate_installed(
                    base, str(config_store.APP_VERSION), exe_path=str(Path(_exe_path())),
                )
                step["fixed"] = 1
                return f"已把启动指针改到 {payload.get('version')}，下次启动直接进新版本。"

            run(item_id, "修正启动版本指针", fix_pointer)

        elif item_id == "duplicate_courses":
            def fix_duplicates(step: dict[str, Any]) -> str:
                groups: dict[str, list[str]] = {}
                for key, course in _active_courses(courses):
                    content_key = str(course.get("content_key") or "")
                    digest = content_key.rsplit("_", 1)[-1] if "_" in content_key else content_key
                    if len(digest) < 8:
                        continue
                    groups.setdefault(digest, []).append(key)
                archived = 0
                now_text = runtime_utils.now_text()
                for digest, keys in groups.items():
                    if len(keys) < 2:
                        continue
                    # 不同副本可能各有独有作答。自动归档前必须确认保留项
                    # 已覆盖所有有数据的卡；否则留下副本供人工核对。
                    def evidence_ids(key: str) -> set[str]:
                        return {
                            str(video_id)
                            for video_id, card in (courses[key].get("items") or {}).items()
                            if course_adoption._has_data(card)
                        }

                    def evidence_covers(keep: str, other: str) -> bool:
                        kept = (courses[keep].get("items") or {})
                        old = (courses[other].get("items") or {})
                        for video_id in evidence_ids(other):
                            source = old.get(video_id) or {}
                            target = kept.get(video_id) or {}
                            if source.get("completed") and not target.get("completed"):
                                return False
                            for field in ("homework_status", "submission_status", "self_check_status"):
                                if source.get(field) and not target.get(field):
                                    return False
                            if source.get("homework_files") and not target.get("homework_files"):
                                return False
                            if source.get("watch_summary") and not target.get("watch_summary"):
                                return False
                        return True

                    keep_key = max(keys, key=lambda k: (len(evidence_ids(k)), len(_iter_items(courses[k]))))
                    if any(not evidence_covers(keep_key, k) for k in keys if k != keep_key):
                        continue
                    # 这里要传**课程自己的 content_key**（正文摘要），不是课程 key：
                    # 归档函数按摘要末段比对，传 key 进去一个都匹配不上（第一版就踩了）。
                    content_key = str(courses[keep_key].get("content_key") or "")
                    archived += len(
                        course_adoption.archive_duplicate_content_courses(
                            courses, keep_key=keep_key, content_key=content_key, now_text=now_text,
                        )
                    )
                step["fixed"] = archived
                return f"已把 {archived} 门重复课程移出列表（数据未删，可回滚）。"

            run(item_id, "归并重复导入的课程", fix_duplicates)

        elif item_id == "task_config_gap":
            def fix_config(step: dict[str, Any]) -> str:
                from workflows import task_config_generate

                fixed = 0
                failed: list[str] = []
                for _key, course in _active_courses(courses):
                    markdown = _course_markdown(course)
                    if markdown is None or not markdown.is_file():
                        continue
                    if runtime_context.task_config_path_for_markdown(markdown).is_file():
                        continue
                    _emit(progress_callback, f"正在重新解析：{markdown.stem[:26]}…")
                    try:
                        task_config_generate.initialize_course(markdown)
                    except Exception:
                        if use_codex and _codex_status()["available"]:
                            _emit(progress_callback, f"本地解析失败，改用本地 Codex：{markdown.stem[:20]}…")
                            if codex_repair_course(markdown, progress_callback=progress_callback):
                                fixed += 1
                                continue
                        failed.append(markdown.stem[:20])
                        continue
                    fixed += 1
                step["fixed"] = fixed
                if failed:
                    return (
                        f"已重新解析 {fixed} 门；{len(failed)} 门本地与 Codex 都没解析成功，"
                        f"请重新导入：{'、'.join(failed[:3])}"
                    )
                return f"已重新解析 {fixed} 门课程。"

            run(item_id, "重新解析课程结构", fix_config)

        elif item_id == "duration_gap":
            def fix_durations(step: dict[str, Any]) -> str:
                probed_filled = 0
                probed = 0
                no_media = 0
                hit_round_cap = False
                for _key, course in _active_courses(courses):
                    markdown = _course_markdown(course)
                    if markdown is None or not markdown.is_file():
                        continue
                    _emit(progress_callback, f"正在补片长：{markdown.stem[:26]}…")
                    # 必须改 ``repair`` 手上这份 progress 里的 course 对象：
                    # 老实现调的是 ``backfill_course_progress``，它自己再 load 一份
                    # 进度存盘，然后 ``repair`` 收尾那次整份保存又把旧快照写回去，
                    # 刚补好的片长当场丢失 —— 这是「修了等于没修」的直接原因。
                    # 单轮最多探 200 个文件（MAX_PROBES_PER_RUN），281 张卡一轮探不完，
                    # 0.12.1 之前要点两次「一键修复」。这里在内存里循环多轮，直到
                    # 某轮一个都补不上（剩下的是探坏/没文件的卡，再探也一样），
                    # 或达到 MAX_BACKFILL_ROUNDS（10 轮，与多轮回填同上限）；
                    # 到上限仍有剩的如实报，不谎称补完。
                    filled_by_url: dict[str, int] = {}
                    course_no_media = 0
                    for _round in range(max(1, int(duration_backfill.MAX_BACKFILL_ROUNDS))):
                        stats = duration_backfill.backfill_course_from_media(
                            course, progress_callback=progress_callback,
                        )
                        probed_filled += int(stats.get("filled") or 0)
                        probed += int(stats.get("probed") or 0)
                        # 没文件的卡每轮都会被数一次：只取最后一轮的数，不累加。
                        course_no_media = int(stats.get("no_media") or 0)
                        filled_by_url.update(stats.get("filled_by_url") or {})
                        if not stats.get("filled"):
                            break
                        if int(stats.get("filled") or 0) >= int(stats.get("candidates") or 0):
                            break
                    else:
                        # for-else：循环跑满上限仍未收敛（最后一轮还在补）。
                        hit_round_cap = True
                    no_media += course_no_media
                    if filled_by_url:
                        try:
                            duration_backfill.patch_task_config_durations(
                                duration_backfill.resolve_task_config_path(markdown),
                                filled_by_url,
                            )
                        except Exception:  # noqa: BLE001 - 写配置失败不影响进度回填
                            pass
                step["fixed"] = probed_filled
                if not probed_filled:
                    return (
                        "没补上任何片长：课程配置里没有声明，本地也还没有视频文件"
                        f"（{no_media} 个视频没有本地文件）。先下载视频再体检一次即可补上。"
                    )
                if probed:
                    message = f"已补回 {probed_filled} 个视频的片长（探测了 {probed} 个本地文件）。"
                    if hit_round_cap:
                        message += "已达单次修复 10 轮上限，仍有未补完的片长，再点一次可继续。"
                    return message
                return f"已补回 {probed_filled} 个视频的片长。"

            run(item_id, "补齐视频片长", fix_durations)

        elif item_id == "duration_mismatch":
            def fix_mismatch(step: dict[str, Any]) -> str:
                from learning import repair_durations

                synced = 0
                for _key, course in _active_courses(courses):
                    declared = _config_declared_by_url(course)
                    if not declared:
                        continue
                    for _video_id, card in _iter_item_pairs(course):
                        if not _item_is_video(card) or card.get("active") is False:
                            continue
                        url = str(card.get("url") or "").strip()
                        if not url:
                            continue
                        # 只补空值：卡上已有正数片长一律不动。
                        if _as_float(card.get("video_duration_seconds")) > 0:
                            continue
                        seconds = repair_durations.declared_seconds_for_url(declared, url)
                        if seconds <= 0:
                            continue
                        card["video_duration_seconds"] = (
                            int(seconds) if float(seconds) == int(seconds) else round(float(seconds), 2)
                        )
                        synced += 1
                step["fixed"] = synced
                if not synced:
                    return "没有可同步的片长声明。"
                return f"已把课程配置里的片长同步回 {synced} 张卡（卡上原本是 0，已有片长的卡一律不动）。"

            run(item_id, "同步配置片长到卡片", fix_mismatch)

        elif item_id == "dirty_watch":
            def fix_dirty_watch(step: dict[str, Any]) -> str:
                corrected = 0
                clamped = 0
                for _key, course in _active_courses(courses):
                    declared = _declared_by_url(course)
                    for card in _iter_items(course):
                        summary = card.get("watch_summary")
                        if not isinstance(summary, dict):
                            continue
                        duration = _as_float(summary.get("duration_seconds"))
                        position = _as_float(summary.get("max_position_seconds"))
                        real = _real_duration(card, declared)
                        changed = False
                        if duration and abs(duration - LEGACY_FALLBACK_SECONDS) < 0.5 and real > 0:
                            summary["duration_seconds"] = round(real, 2)
                            duration = real
                            corrected += 1
                            changed = True
                        # 位置不能超过片长：越界通常是旧版按作答窗口记的，
                        # 不钳制就会一直显示「看了 701 秒 / 共 41 秒」。
                        if duration > 0 and position > duration:
                            summary["max_position_seconds"] = round(duration, 2)
                            position = duration
                            clamped += 1
                            changed = True
                        if changed and duration > 0:
                            watched = _as_float(summary.get("watched_seconds"))
                            summary["effective_watch_ratio"] = round(min(1.0, watched / duration), 4) if watched else summary.get("effective_watch_ratio", 0)
                            summary["max_position_ratio"] = round(min(1.0, position / duration), 4)
                step["fixed"] = corrected + clamped
                if not corrected and not clamped:
                    return "没有可改正的观看数据。"
                return (
                    f"改正了 {corrected} 张卡的分母（1200 秒 → 真实片长），"
                    f"钳制了 {clamped} 张卡的播放位置。相关卡片的完成比例已按真实片长重算。"
                )

            run(item_id, "改正观看数据错误值", fix_dirty_watch)

        elif item_id == "placeholder_course":
            def fix_placeholder(step: dict[str, Any]) -> str:
                now_text = runtime_utils.now_text()
                archived = 0
                for key, course in list(courses.items()):
                    if not isinstance(course, dict) or course.get("archived_at"):
                        continue
                    cards = _iter_items(course)
                    if len(cards) < 20:
                        continue
                    if any(str(c.get("url") or "").strip() or str(c.get("title") or "").strip() for c in cards):
                        continue
                    # 只打归档标记，绝不删数据：万一判断错了，把 archived_at 去掉就回来了
                    course["archived_at"] = now_text
                    course["archived_reason"] = "placeholder_cards"
                    archived += 1
                step["fixed"] = archived
                return (
                    f"已把 {archived} 门空壳课程移出列表（数据保留，可回滚）。"
                    if archived else "没有需要处理空壳课程。"
                )

            run(item_id, "移出空壳课程", fix_placeholder)

        elif item_id == "download_dir_drift":
            def fix_download_dir(step: dict[str, Any]) -> str:
                from workflows import course_view

                healed = 0
                for _key, course in _active_courses(courses):
                    markdown = _course_markdown(course)
                    if markdown is None or not markdown.is_file():
                        continue
                    _emit(progress_callback, f"正在归位下载目录：{markdown.stem[:24]}…")
                    view = course_view.get_learning_course(markdown, sync=True)
                    if view.get("download_dir"):
                        healed += 1
                step["fixed"] = healed
                return f"已重新归位 {healed} 门课程的下载目录。"

            run(item_id, "归位下载目录", fix_download_dir)

        elif item_id == "download_unrecognized":
            def fix_unrecognized(step: dict[str, Any]) -> str:
                healed = 0
                for _key, course in _active_courses(courses):
                    for _video_id, card in _iter_item_pairs(course):
                        found = _unregistered_media(card, course)
                        if found is None:
                            continue
                        task_dir, media = found
                        # 只登记「当前活着的那个文件」：files 里混着死路径时，
                        # 读取侧要逐个 stat 才发现不存在，判定链会一直慢且一直错。
                        card["files"] = [str(media[0])]
                        card["task_dir"] = str(task_dir)
                        healed += 1
                step["fixed"] = healed
                if not healed:
                    return "没有需要登记的本地视频。"
                return f"已把 {healed} 个本地视频登记回进度记录，卡片会直接显示「开始学习」。"

            run(item_id, "登记已下载的视频", fix_unrecognized)

        elif item_id == "unplayable_media":
            def fix_unplayable(step: dict[str, Any]) -> str:
                cleared = 0
                for _key, course in _active_courses(courses):
                    for _video_id, card in _iter_item_pairs(course):
                        broken = _broken_media(card)
                        if not broken:
                            continue
                        # 只清登记，不动磁盘：0 字节的空壳会被下一次下载原地覆盖，
                        # 而擅自删学生磁盘上的文件是不可接受的（万一判错了呢）。
                        card["files"] = []
                        card.pop("video_quality", None)
                        cleared += 1
                step["fixed"] = cleared
                if not cleared:
                    return "没有发现打不开的视频文件。"
                return (
                    f"已清掉 {cleared} 个空壳视频的记录，这些视频会重新下载；"
                    "下载完成后再体检一次即可确认。"
                )

            run(item_id, "修复打不开的视频", fix_unplayable)

        elif item_id == "self_check_orphan":
            def fix_orphans(step: dict[str, Any]) -> str:
                db_path = runtime_context.DB_PATH
                state_dir = Path(db_path).parent / "self_check_state"
                if not state_dir.is_dir():
                    return "没有需要处理的状态文件。"
                known = {str(row.get("id") or "") for row in submission_store.list_submissions(db_path)}
                cleared = 0
                now_text = runtime_utils.now_text()
                for path in state_dir.glob("*.json"):
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if not isinstance(payload, dict):
                        continue
                    submission_id = str(payload.get("submission_id") or "").strip()
                    if not submission_id or submission_id in known:
                        continue
                    # 只清指针，保留指纹：这样下次自查不会因为「内容没变」被整段跳过，
                    # 也不会把「已通过」误判成有效。
                    payload["submission_id"] = ""
                    payload["orphan_cleared_at"] = now_text
                    try:
                        # 用统一的原子写（.bak 备份 + 临时文件替换）替代裸 write_text：
                        # 否则写一半断电就留下截断的自查状态，且原内容没了（9.21：可回滚）。
                        runtime_utils.write_json_if_changed(path, payload)
                    except OSError:
                        continue
                    cleared += 1
                step["fixed"] = cleared
                return f"已清理 {cleared} 份失效的自查状态指针。"

            run(item_id, "清理失效的自查状态指针", fix_orphans)

        elif item_id == "markdown_missing":
            step = _step(item_id, "课程源文件缺失")
            step["skipped"] = True
            step["status"] = "manual"
            step["message"] = (
                f"{int(item.get('count') or 0)} 门课程的 md 已不在磁盘上，程序无法凭空生成。"
                "重新导入同一份任务文件即可接回（不会再新增一门课）。"
            )
            steps.append(step)

    if touched_progress:
        try:
            progress_io.save_progress(progress_store.LEARNING_PROGRESS_PATH, progress)
        except Exception as exc:  # noqa: BLE001
            _emit(progress_callback, f"保存进度失败：{exc}")
            for step in steps:
                if step.get("fixed") and step.get("id") in {
                    "duplicate_courses", "dirty_watch", "placeholder_course",
                    "duration_gap", "download_unrecognized", "unplayable_media",
                }:
                    step["status"] = "failed"
                    step["message"] = f"进度保存失败，修改未确认落盘：{exc}"
                    step["fixed"] = 0

    # ---- 第三档：程序修完仍不达标的，交给本地 Codex 兜底 -------------------
    # 学生原话：「体检，然后用程序修复对齐平滑更新，再有解决不了的用 codex 修复」。
    # 顺序必须是这样：先让程序把能算出来的都修好（快、确定、可回滚），
    # 剩下的才交给 Codex —— 不要一上来就动用模型，既慢又不可预期。
    if use_codex and wanted is None:
        try:
            residual = scan(progress_callback)
            left = [
                item for item in residual.get("items") or []
                if item.get("needs_repair") and item.get("kind") in {KIND_AUTO, KIND_CODEX}
            ]
        except Exception as exc:  # noqa: BLE001
            # 二次体检失败不能静默当作「没有剩余项」，否则 Codex 兜底会被悄悄跳过、
            # 界面仍报完成。至少把原因说给用户听（9.21：失败即显式）。
            _emit(progress_callback, f"程序修复后的二次体检失败，跳过 Codex 兜底：{type(exc).__name__}: {exc}")
            left = []
        # 学生可能刚点过「修复 Codex」，这里必须重新探一次，不能吃 60 秒缓存。
        codex_state = _codex_status(force=True)
        codex_available = bool(codex_state.get("available"))
        if left and codex_available:
            step = _step("codex_fallback", "Codex 兜底修复")
            steps.append(step)
            _emit(progress_callback, "程序修复后仍有未解决项，正在调用本地 Codex…")
            repaired = 0
            tried = 0
            # 硬上限：一门课一次 Codex 调用要几十秒，94 门课串下去就是几小时。
            # 学生坐在那里等不到结果只会以为软件卡死，所以每轮最多处理 CODEX_BATCH 门，
            # 剩下的明说「再点一次继续」，把长任务切成可中断的小步。
            wanted_ids = {item["id"] for item in left}
            for _key, course in _active_courses(courses):
                if tried >= CODEX_BATCH:
                    break
                markdown = _course_markdown(course)
                if markdown is None or not markdown.is_file():
                    continue
                if "duration_gap" not in wanted_ids:
                    break
                tried += 1
                if codex_repair_course(markdown, progress_callback=progress_callback):
                    repaired += 1
            step["fixed"] = repaired
            remaining = sum(int(i["count"]) for i in left)
            if tried and repaired == 0:
                # 交给 Codex 了但一门都没修成：绝不能显示「修复完成」，
                # 否则学生以为好了、实际数据没变（9.21 标准：失败即显式失败）。
                step["status"] = "failed"
                step["message"] = (
                    f"程序修复后仍有 {remaining} 处未解决；本轮交给本地 Codex 处理 {tried} 门课程，"
                    "全部未成功。Codex 命令本身是通的（状态：Codex 可用），失败出在模型调用这一层："
                    "请检查是否已登录、额度是否用尽、配置的模型是否可用，然后重试。"
                )
            elif not tried:
                step["status"] = "manual"
                step["skipped"] = True
                step["message"] = (
                    f"程序修复后仍有 {remaining} 处未解决，但没有找到可交给 Codex 处理的课程文件，"
                    "需要重新导入对应课程。"
                )
            else:
                step["status"] = "done"
                step["message"] = (
                    f"程序修复后仍有 {remaining} 处未解决；本轮交给本地 Codex 处理 {tried} 门课程，"
                    f"成功 {repaired} 门。"
                    + ("剩下的可以再点一次「一键修复」继续。" if tried >= CODEX_BATCH else "")
                )
        elif left and not codex_available:
            step = _step("codex_fallback", "Codex 兜底修复")
            step["status"] = "manual"
            step["skipped"] = True
            # 说清是「没装」还是「装了起不来」——两种情况该做的事完全不同，
            # 一律说成「没有找到 Codex CLI」会让已经装过的人反复重装。
            step["message"] = (
                f"还有项目程序修不了（本机 Codex 状态：{codex_state.get('label') or '不可用'}）。"
                f"{codex_state.get('detail') or ''}"
                "按下面的提示重新导入课程文件也可以绕过这一档。"
            )
            steps.append(step)

    fixed_total = sum(int(step.get("fixed") or 0) for step in steps)
    failed = [step for step in steps if step["status"] == "failed"]
    if touched_progress:
        try:
            after_counts = {
                str(item.get("id")): int(item.get("count") or 0)
                for item in scan(progress_callback).get("items") or []
                if item.get("needs_repair")
            }
        except Exception:  # noqa: BLE001 - 复检失败不影响已经修好的结果
            after_counts = {}
    dropped = [
        f"{labels.get(key, key)} {count} → {after_counts.get(key, 0)}"
        for key, count in before_counts.items()
        if after_counts.get(key, 0) < count
    ]
    return {
        "ok": not failed,
        "steps": steps,
        "summary": {
            "fixed": fixed_total,
            "steps": len(steps),
            "failed": len(failed),
            "manual": len([s for s in steps if s["status"] == "manual"]),
            "before": before_counts,
            "after": after_counts,
        },
        "message": (
            f"修复完成：处理 {fixed_total} 项"
            + (f"；{('、'.join(dropped[:3]))}" if dropped else "")
            + (f"，{len(failed)} 项没成功（已在下方列出原因）" if failed else "")
        ),
    }


def _exe_path() -> str:
    import sys

    return sys.executable


def codex_repair_course(markdown_path: Path, *, progress_callback: ProgressCallback = None) -> bool:
    """用**本地 Codex CLI** 兜底补课程片长。

    只做一件很小的事：把 md 里分集卡片那几行交给 Codex，要求它输出
    ``[{"index": 1, "duration_seconds": 41}, …]``，校验通过后交给
    ``duration_backfill.patch_task_config_durations`` 写入 —— 那个函数本身就
    「只在原值 ≤0 时写」，所以即使 Codex 给出离谱数字也覆盖不了已有片长。

    任何一步不放心就直接返回 False（调用方会保留原配置并给出人工指引），
    绝不让 LLM 的输出无条件落到学生数据上。
    """
    from services import codex_service

    command = codex_service.find_codex_command()
    if not command:
        return False
    markdown = Path(markdown_path)
    if not markdown.is_file():
        return False
    try:
        text = markdown.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    # 取链接前后文而非只给一行 URL。旧实现把片长所在的相邻元信息丢掉，
    # Codex 即使命令执行成功也只能返回 0，形成「修复跑了但修不好」。
    source_lines = text.splitlines()
    blocks: list[str] = []
    for position, line in enumerate(source_lines):
        if "bilibili.com" not in line and "douyin.com" not in line:
            continue
        start = max(0, position - 2)
        end = min(len(source_lines), position + 3)
        blocks.append("\n".join(source_lines[start:end]))
        if len(blocks) >= 200:
            break
    if not blocks:
        return False
    excerpt = "\n---\n".join(blocks)
    prompt = (
        "下面是一份学习任务文件里的视频分集行。请只输出一个 JSON 数组，不要 Markdown、不要解释。\n"
        '每个元素形如 {"url": "原链接", "duration_seconds": 41}。'
        "只能抄录原文明确标注的片长并换算为秒；看不出来就填 0，禁止猜测。\n\n"
        + excerpt
    )
    _emit(progress_callback, "正在调用本地 Codex 补齐片长…")
    try:
        completed = codex_service.run_codex_process(
            command + ["exec", "--skip-git-repo-check", "--sandbox", "read-only", "-"],
            cwd=markdown.parent,
            timeout=180,
            input_text=prompt,
        )
    except Exception as exc:
        _emit(progress_callback, f"调用本地 Codex 失败：{type(exc).__name__}: {exc}")
        return False
    # 只看 stdout 不看退出码是假成功的高发点：CLI 报错/被杀但残留一段 JSON
    # 也会被当成结果写盘。9.21 标准要求「退出码 + 输出」都过才算成功。
    returncode = getattr(completed, "returncode", 0)
    if returncode not in (0, None):
        stderr = (getattr(completed, "stderr", "") or "").strip()
        _emit(
            progress_callback,
            f"本地 Codex 退出码 {returncode}，补齐片长未执行。"
            + (f"错误输出：{stderr[:200]}" if stderr else ""),
        )
        return False
    raw = (completed.stdout or "").strip()
    if not raw:
        return False
    try:
        start = raw.index("[")
        end = raw.rindex("]") + 1
        payload = json.loads(raw[start:end])
    except (ValueError, json.JSONDecodeError):
        return False
    if not isinstance(payload, list) or not payload:
        return False
    try:
        config_path = runtime_context.task_config_path_for_markdown(markdown)
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    tasks = config.get("video_tasks")
    if not isinstance(tasks, list):
        return False
    by_url: dict[str, int] = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        try:
            seconds = int(row.get("duration_seconds") or 0)
        except (TypeError, ValueError):
            continue
        url = str(row.get("url") or "").strip()
        if url and 0 < seconds <= 4 * 3600:
            by_url[url] = seconds
    if not by_url:
        return False
    missing_before = sum(
        1 for task in tasks
        if isinstance(task, dict) and int(task.get("video_duration_seconds") or 0) <= 0
    )
    patched = 0
    for task in tasks:
        if not isinstance(task, dict):
            continue
        seconds = by_url.get(str(task.get("url") or "").strip())
        if not seconds:
            continue
        if int(task.get("video_duration_seconds") or 0) > 0:
            continue
        task["video_duration_seconds"] = seconds
        patched += 1
    if not patched:
        return False
    try:
        runtime_utils.write_json_if_changed(config_path, config)
        verified = runtime_context.load_task_config(markdown)
        missing_after = sum(
            1 for task in (verified.get("video_tasks") or [])
            if isinstance(task, dict) and int(task.get("video_duration_seconds") or 0) <= 0
        )
    except (OSError, ValueError):
        return False
    if missing_after >= missing_before:
        return False
    _emit(progress_callback, f"本地 Codex 补回 {patched} 个片长。")
    return True
