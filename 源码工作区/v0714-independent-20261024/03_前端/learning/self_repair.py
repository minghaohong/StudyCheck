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
import subprocess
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

# ---- 片长修复（Codex 兜底）的分批与超时口径（2026-11-29，体检事故复盘）----
# 报告原话：单次修复批量过大触发 180 秒固定超时；一条链接变慢就拖住整批。
# 改成按平台分批、每批最多 10 条；超时按「单条 / 单批 / 总任务」三档算，
# 超时后 run_codex_process 负责杀掉整棵进程树（见 services/codex_cli_runtime）。
DURATION_REPAIR_BATCH_SIZE = 10
DURATION_REPAIR_PER_ITEM_SECONDS = 30
DURATION_REPAIR_BATCH_TIMEOUT_MIN = 60
DURATION_REPAIR_BATCH_TIMEOUT_MAX = 300
DURATION_REPAIR_TOTAL_TIMEOUT_SECONDS = 900
# Codex 兜底的工作目录：主程序预先创建，解析器要写的缓存也落在这里，
# 不要让只读沙箱里的 Codex 任务自己建目录（2026-11-22 现场 WinError 5 的根因）。
DURATION_REPAIR_WORK_DIR_NAME = "duration-repair"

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
            # 图文链接没有片长这个概念：2026-11-22 体检里 16 条图文异常
            # 就是这么被算进「片长缺失」的。标记过的跳过，没标记过的按 URL 认。
            if item.get("duration_not_applicable") or duration_backfill.is_graphic_url(item.get("url")):
                continue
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
            if item.get("duration_not_applicable") or duration_backfill.is_graphic_url(url):
                continue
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


def _sync_config_durations_to_cards(course: dict[str, Any], declared_by_url: dict[str, float]) -> int:
    """把课程配置里的片长声明同步回卡片（只补空值），返回同步了几张。

    md/平台补片长是写 task_config 的，卡片上的值还是 0；不同步回卡，
    体检的 ``_known_duration`` 虽然认配置值，但卡片缓存仍是旧的，
    下次体检还会把同一批报出来。只补空值，已有正数片长的卡一律不动。
    """
    from learning import repair_durations

    synced = 0
    for _video_id, card in _iter_item_pairs(course):
        if not _item_is_video(card) or card.get("active") is False:
            continue
        url = str(card.get("url") or "").strip()
        if not url:
            continue
        if card.get("duration_not_applicable") or duration_backfill.is_graphic_url(url):
            continue
        if _as_float(card.get("video_duration_seconds")) > 0:
            continue
        seconds = repair_durations.declared_seconds_for_url(declared_by_url, url)
        if seconds <= 0:
            continue
        card["video_duration_seconds"] = (
            int(seconds) if float(seconds) == int(seconds) else round(float(seconds), 2)
        )
        synced += 1
    return synced


def _fill_config_from_deterministic_sources(
    markdown: Path,
    course: dict[str, Any],
    *,
    progress_callback: ProgressCallback = None,
) -> tuple[int, int]:
    """对一门课的 task_config 走「md 明示 → 平台接口」两档确定性补片长。

    只抄录原文写明的时长、只调 B 站公开接口，都不猜；取不到留 0。
    写回配置后把声明同步回卡片。返回 ``(md 补了几条, 平台补了几条)``。
    任何一步失败都返回已补的数量，不抛错（调用方按总数记账）。
    """
    config_path = duration_backfill.resolve_task_config_path(markdown)
    try:
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return 0, 0
    tasks = config.get("video_tasks")
    if not isinstance(tasks, list) or not tasks:
        return 0, 0
    try:
        md_text = markdown.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        md_text = ""
    try:
        md_stats = duration_backfill.fill_missing_durations_from_markdown(tasks, md_text)
    except Exception:  # noqa: BLE001 - md 补失败不影响平台档
        md_stats = {"filled": 0}
    try:
        platform_stats = duration_backfill.fill_missing_durations_from_platform(tasks)
    except Exception:  # noqa: BLE001 - 平台补失败不影响已补的 md 档
        platform_stats = {"filled": 0}
    md_filled = int(md_stats.get("filled") or 0)
    platform_filled = int(platform_stats.get("filled") or 0)
    if md_filled + platform_filled:
        try:
            runtime_utils.write_json_if_changed(config_path, config)
        except OSError:
            return 0, 0
        try:
            declared = _config_declared_by_url(course)
            _sync_config_durations_to_cards(course, declared)
        except Exception:  # noqa: BLE001 - 同步卡片失败不影响配置落盘
            pass
    return md_filled, platform_filled


def _platform_of_url(url: str) -> str:
    """按链接分平台：Codex 兜底按平台分批，B 站与抖音不混在一批里。"""
    text = str(url or "").lower()
    if "bilibili.com" in text or "b23.tv" in text:
        return "bilibili"
    if "douyin.com" in text:
        return "douyin"
    return "other"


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


def _persist_dirty_watch_corrections(
    progress_path: Path,
    session_changes_by_course: dict[str, list[dict[str, Any]]],
    summary_overrides: list[dict[str, Any]],
) -> tuple[int, str | None]:
    """把 dirty_watch 的改正绕开 save_progress 写盘（Z3，P10）。

    ``save_progress`` 的合并对度量键取 max()，磁盘上的 1200 会把内存里
    修好的值抬回去；所以会话变更走 ``repair_durations.patch_progress_file``
   （只按 video_id + session_id 精确改那几个键），无会话卡的 summary
    单改走下面的锁内写盘。返回 (改动卡数, 失败原因或 None)。
    """
    from learning import repair_durations

    # 会话变更与 summary 单改走同一次锁内写盘：不要拆成两次各拿一把锁，
    # 也不要在锁内再调会自己加锁的写盘函数——flock 下同一进程两次加锁
    # 会自己卡死自己（实测 10 秒超时）。
    by_course: dict[str, dict[str, Any]] = {}
    for course_key, changes in session_changes_by_course.items():
        by_course.setdefault(course_key, {"course_key": course_key, "changes": []})
        by_course[course_key]["changes"] = list(changes)
    for override in summary_overrides:
        entry = by_course.setdefault(
            str(override.get("course_key") or ""), {"course_key": str(override.get("course_key") or ""), "changes": []}
        )
        entry.setdefault("summary_overrides", []).append({
            "video_id": override.get("video_id"),
            "summary": override.get("summary"),
        })
    if not by_course:
        return 0, None
    report = {
        "revision": repair_durations.DATA_REPAIR_REVISION,
        "courses": list(by_course.values()),
    }
    try:
        result = repair_durations.patch_progress_file(progress_path, report)
    except Exception as exc:  # noqa: BLE001 - 写盘失败要如实报给调用方
        return 0, f"{type(exc).__name__}: {exc}"
    if not result.get("ok"):
        return 0, str(result.get("reason") or result.get("error") or "patch_progress_file 失败")
    return int(result.get("patched_items") or 0), None


def repair(
    *,
    scan_result: dict[str, Any] | None = None,
    use_codex: bool = True,
    only: list[str] | None = None,
    course_keys: list[str] | None = None,
    progress_callback: ProgressCallback = None,
) -> dict[str, Any]:
    """按体检结论逐项修复。每项独立 try，失败只记账不中断。

    ``only`` 给了就只跑这几项（界面上的「只修这一项」按钮），
    避免学生点一次就把 94 门课程全部重解析一遍。
    ``course_keys`` 给了就只修这几门课（「仅修复当前课程」兜底），
    不给则修全部在用课程。
    """
    result = scan_result or scan(progress_callback)
    wanted = {str(item) for item in only} if only else None
    wanted_courses = {str(key) for key in course_keys} if course_keys else None
    steps: list[dict[str, Any]] = []
    touched_progress = False
    # Z3（P10）：dirty_watch 的会话变更与 summary 单改记在这里。收尾的
    # save_progress 会把磁盘 1200 按 max() 合并回来，所以必须在它之后
    # 再直接写盘（见 _persist_dirty_watch_corrections）。
    dirty_watch_session_changes: dict[str, list[dict[str, Any]]] = {}
    dirty_watch_summary_overrides: list[dict[str, Any]] = []
    progress_saved = False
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
    after_counts: dict[str, int] | None = None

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
                            if codex_repair_course(markdown, progress_callback=progress_callback).get("ok"):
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
                # 片长获取顺序（2026-11-29，体检事故复盘后定死）：
                #   课程配置声明 → 本地媒体 ffprobe → md 明示时长 → 平台接口
                #   → Codex 仅作最后辅助（第三档兜底，不在这里调）。
                # 每一档只补空值；图文链接先标 duration_not_applicable 再跳过。
                probed_filled = 0
                probed = 0
                no_media = 0
                md_filled = 0
                platform_filled = 0
                graphic_marked = 0
                hit_round_cap = False
                for _key, course in _active_courses(courses):
                    if wanted_courses is not None and _key not in wanted_courses:
                        continue
                    markdown = _course_markdown(course)
                    if markdown is None or not markdown.is_file():
                        continue
                    _emit(progress_callback, f"正在补片长：{markdown.stem[:26]}…")
                    graphic_marked += duration_backfill.mark_graphic_items(course)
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
                    # 再走 md 明示与平台接口两档：只抄录原文写明的时长、
                    # 只调 B 站公开接口，都不猜；取不到留 0，等第三档 Codex。
                    md_n, platform_n = _fill_config_from_deterministic_sources(
                        markdown, course, progress_callback=progress_callback,
                    )
                    md_filled += md_n
                    platform_filled += platform_n
                total_filled = probed_filled + md_filled + platform_filled
                step["fixed"] = total_filled
                remaining = int(_check_durations(courses).get("count") or 0)
                parts = [f"已补回 {total_filled} 个视频的片长"]
                breakdown = []
                if probed_filled:
                    breakdown.append(f"本地媒体探测 {probed_filled} 个")
                if md_filled:
                    breakdown.append(f"任务文件明示 {md_filled} 个")
                if platform_filled:
                    breakdown.append(f"平台接口 {platform_filled} 个")
                if breakdown:
                    parts.append(f"（{'、'.join(breakdown)}）")
                if graphic_marked:
                    parts.append(f"；{graphic_marked} 个图文链接已标为不适用，不再计入缺失")
                if remaining:
                    parts.append(f"；仍有 {remaining} 个缺片长（需先下载视频，或等 Codex 兜底）")
                if hit_round_cap:
                    parts.append("；已达单次修复 10 轮上限，仍有未补完的片长，再点一次可继续")
                if not total_filled and not graphic_marked:
                    return (
                        "没补上任何片长：课程配置里没有声明，本地也还没有视频文件"
                        f"（{no_media} 个视频没有本地文件）。先下载视频再体检一次即可补上。"
                    )
                return "。".join(parts) + "。" if parts else f"已补回 {total_filled} 个视频的片长。"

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
                # Z3（P10，2026-12-03 郑仰博报告）：旧实现只改内存里
                # ``watch_summary`` 的字段，从不动 ``watch_sessions[]``；
                # 而 repair() 收尾的 ``save_progress`` 会把磁盘值按 max()
                # 合并回来（有会话时按会话重算 summary，无会话时只认更新的
                # last_event_at），于是接口报完成、盘上还是 1200，独立复检
                # 必然还报同一批异常。这里改三处：
                # ① 逐卡先修会话（``repair_durations``，含受保护字段指纹），
                #    再重算 summary；② 只有会话里确实没有脏值的卡才走
                #    summary 单改（否则下一次重算又会把 summary 抬回去）；
                # ③ 会话变更与 summary 单改都记下来，由 repair() 收尾在
                #    save_progress 之后直接写盘（见 _persist_dirty_watch_…）。
                from learning import repair_durations

                corrected = 0
                clamped = 0
                failed_cards: list[str] = []
                for course_key, course in _active_courses(courses):
                    declared = _declared_by_url(course)
                    for video_id, card in _iter_item_pairs(course):
                        summary = card.get("watch_summary")
                        if not isinstance(summary, dict):
                            continue
                        duration = _as_float(summary.get("duration_seconds"))
                        position = _as_float(summary.get("max_position_seconds"))
                        real = _real_duration(card, declared)
                        session_changes: list[dict[str, Any]] = []
                        if real > 0:
                            try:
                                session_changes = repair_durations.repair_item_watch_durations(
                                    card, int(real), video_id=video_id
                                )
                            except Exception:  # noqa: BLE001 - 单卡修失败走 summary 兜底，不连累其它卡
                                failed_cards.append(str(card.get("title") or video_id)[:16])
                                session_changes = []
                        if session_changes:
                            dirty_watch_session_changes.setdefault(course_key, []).extend(session_changes)
                            for change in session_changes:
                                for plan in change.get("sessions") or []:
                                    before = plan.get("before") or {}
                                    after = plan.get("after") or {}
                                    if _as_float(after.get("duration_seconds")) != _as_float(before.get("duration_seconds")):
                                        corrected += 1
                                        break
                                else:
                                    clamped += 1
                            continue
                        sessions = card.get("watch_sessions")
                        sessions = sessions if isinstance(sessions, dict) else {}
                        # 容差内的 1200 兜底值（例如声明 1199 的卡）：会话修复
                        # 按 5%/30 秒容差会跳过，但 1200 是兜底脏值、不是探针
                        # 误差，必须强制改成分母真实值，否则复检永远报这一条。
                        exact_fallback = [
                            session for session in sessions.values()
                            if isinstance(session, dict)
                            and abs(_as_float(session.get("duration_seconds")) - LEGACY_FALLBACK_SECONDS) < 0.5
                        ]
                        if exact_fallback and real > 0 and abs(real - LEGACY_FALLBACK_SECONDS) >= 0.5:
                            plans: list[dict[str, Any]] = []
                            for session in exact_fallback:
                                session_id = str(session.get("session_id") or "")
                                before = {
                                    "duration_seconds": session.get("duration_seconds"),
                                    "max_position_seconds": session.get("max_position_seconds"),
                                    "last_position_seconds": session.get("last_position_seconds"),
                                }
                                session["duration_seconds"] = round(real, 2)
                                for key in ("max_position_seconds", "last_position_seconds"):
                                    if _as_float(session.get(key)) > real:
                                        session[key] = round(real, 2)
                                plans.append({
                                    "session_id": session_id,
                                    "before": before,
                                    "after": {
                                        "duration_seconds": round(real, 2),
                                        "max_position_seconds": session.get("max_position_seconds"),
                                        "last_position_seconds": session.get("last_position_seconds"),
                                    },
                                })
                            card["watch_summary"] = progress_io.compute_watch_summary(card)
                            dirty_watch_session_changes.setdefault(course_key, []).append({
                                "video_id": video_id,
                                "title": str(card.get("title") or ""),
                                "url": str(card.get("url") or ""),
                                "declared_seconds": int(real),
                                "sessions": plans,
                            })
                            corrected += 1
                            continue
                        # summary 单改：只在会话里没有更大的脏值时才记盘，
                        # 否则下一次按会话重算 summary 又会把脏值抬回去。
                        max_session_duration = max(
                            (_as_float(session.get("duration_seconds")) for session in sessions.values()
                             if isinstance(session, dict)),
                            default=0.0,
                        )
                        if real > 0 and max_session_duration > real + 0.5:
                            continue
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
                            dirty_watch_summary_overrides.append({
                                "course_key": course_key,
                                "video_id": video_id,
                                "summary": dict(summary),
                            })
                step["fixed"] = corrected + clamped
                if not corrected and not clamped:
                    return "没有可改正的观看数据。"
                message = (
                    f"改正了 {corrected} 张卡的分母（1200 秒 → 真实片长），"
                    f"钳制了 {clamped} 张卡的播放位置。相关卡片的完成比例已按真实片长重算。"
                )
                if failed_cards:
                    message += f"（{len(failed_cards)} 张卡会话修复失败，已只改 summary：{'、'.join(failed_cards[:3])}）"
                return message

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
                from workflows import course_view, task_config_generate

                healed = 0
                reparsed = 0
                failed: list[str] = []
                for _key, course in _active_courses(courses):
                    markdown = _course_markdown(course)
                    if markdown is None or not markdown.is_file():
                        continue
                    _emit(progress_callback, f"正在归位下载目录：{markdown.stem[:24]}…")
                    try:
                        view = course_view.get_learning_course(markdown, sync=True)
                    except ValueError as exc:
                        # Z2（P09）：配置还在，但是旧解析器版本——load_task_config
                        # 在版本门禁那步直接抛「课程册解析器已升级，请重新导入
                        # md」，归位根本走不到重算 download_dir 的
                        # _sync_course_structure。旧配置不能直接复用：整本重解析
                        # （课程册走本地确定性拆卡，不走 Codex、不动学习记录），
                        # 再用重解析返回的视图归位。
                        if "重新导入 md" not in str(exc):
                            raise
                        try:
                            view = task_config_generate.initialize_course(markdown)
                        except Exception as exc2:
                            failed.append(f"{markdown.stem[:20]}（重解析失败：{type(exc2).__name__}）")
                            continue
                        reparsed += 1
                    if view.get("download_dir"):
                        # Z2 补环：get_learning_course(sync=True) /
                        # initialize_course 已把修好的 download_dir 写盘，
                        # 但 repair() 收尾 save_progress 用的是开始时读入
                        # 内存的旧 progress；progress_io 合并课程级字段
                        # 用 setdefault，内存旧值会把盘上新值盖回去。
                        # 先把视图里的新值写回内存课程，再由收尾 save 落盘。
                        course["download_dir"] = str(view["download_dir"])
                        healed += 1
                step["fixed"] = healed
                if failed and not healed:
                    raise ValueError("下载目录归位失败：" + "；".join(failed[:3]))
                message = f"已重新归位 {healed} 门课程的下载目录。"
                if reparsed:
                    message += f"其中 {reparsed} 门的任务配置是旧解析器版本，已重新解析后再归位。"
                if failed:
                    message += f"{len(failed)} 门仍未归位：{'、'.join(failed[:3])}。"
                return message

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
            progress_saved = True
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

    # Z3（P10）：dirty_watch 的磁盘补丁。save_progress 的合并（磁盘值按
    # max() 抬回）已经跑完，这里再按 (course_key, video_id, session_id)
    # 精确改那几个度量键 —— 这正是 repair_durations.patch_progress_file
    # 存在的理由（它的文档明确写了「不能走 save_progress 落盘」）。
    # 补丁落在最终复检之前，after_counts 读到的就是修好的盘。
    if progress_saved and (dirty_watch_session_changes or dirty_watch_summary_overrides):
        _patched, patch_error = _persist_dirty_watch_corrections(
            progress_store.LEARNING_PROGRESS_PATH,
            dirty_watch_session_changes,
            dirty_watch_summary_overrides,
        )
        if patch_error:
            for step in steps:
                if step.get("id") == "dirty_watch" and step.get("fixed"):
                    step["status"] = "failed"
                    step["message"] = f"观看数据已在内存中改正，但写回磁盘失败：{patch_error}"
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
            codex_patched = 0
            codex_failure_reasons: list[str] = []
            # 硬上限：一门课一次 Codex 调用要几十秒，94 门课串下去就是几小时。
            # 学生坐在那里等不到结果只会以为软件卡死，所以每轮最多处理 CODEX_BATCH 门，
            # 剩下的明说「再点一次继续」，把长任务切成可中断的小步。
            wanted_ids = {item["id"] for item in left}
            for _key, course in _active_courses(courses):
                if wanted_courses is not None and _key not in wanted_courses:
                    continue
                if tried >= CODEX_BATCH:
                    break
                markdown = _course_markdown(course)
                if markdown is None or not markdown.is_file():
                    continue
                if "duration_gap" not in wanted_ids:
                    break
                tried += 1
                # 结构化结果：ok 才算修成；失败要带具体原因，界面不能只显示「正在修复」。
                # 单门课抛错也不能拖垮整轮兜底，记账后继续下一门。
                try:
                    codex_result = codex_repair_course(markdown, progress_callback=progress_callback)
                except Exception as exc:  # noqa: BLE001 - 单门失败记账，不中断兜底
                    codex_result = {"ok": False, "patched": 0, "reason": f"exception:{type(exc).__name__}"}
                codex_patched += int(codex_result.get("patched") or 0)
                if codex_result.get("ok"):
                    repaired += 1
                else:
                    reason = str(codex_result.get("reason") or "unknown")
                    if reason not in codex_failure_reasons:
                        codex_failure_reasons.append(reason)
            step["fixed"] = repaired
            remaining = sum(int(i["count"]) for i in left)
            # 兜底成败以复检为准：跑完 Codex 必须重数 duration_gap，数字没降
            # 就算失败，不许只按「调了 Codex」报成功（2026-11-22 事故复盘）。
            gap_after_codex = int(_check_durations(courses).get("count") or 0)
            gap_before_codex = int(
                next((int(item.get("count") or 0) for item in left if item.get("id") == "duration_gap"), 0)
            )
            if tried and repaired == 0:
                # 交给 Codex 了但一门都没修成：绝不能显示「修复完成」，
                # 否则学生以为好了、实际数据没变（9.21 标准：失败即显式失败）。
                step["status"] = "failed"
                step["message"] = (
                    f"程序修复后仍有 {remaining} 处未解决；本轮交给本地 Codex 处理 {tried} 门课程，"
                    "全部未成功。Codex 命令本身是通的（状态：Codex 可用），失败出在模型调用这一层："
                    "请检查是否已登录、额度是否用尽、配置的模型是否可用，然后重试。"
                    + (f"（失败原因：{'、'.join(codex_failure_reasons[:3])}）" if codex_failure_reasons else "")
                )
            elif not tried:
                step["status"] = "manual"
                step["skipped"] = True
                step["message"] = (
                    f"程序修复后仍有 {remaining} 处未解决，但没有找到可交给 Codex 处理的课程文件，"
                    "需要重新导入对应课程。"
                )
            elif gap_after_codex >= gap_before_codex and gap_before_codex > 0:
                # 调了 Codex 也报了成功门数，但复检数字没降：按失败算。
                step["status"] = "failed"
                step["message"] = (
                    f"Codex 兜底处理 {tried} 门课程、补回 {codex_patched} 个片长，"
                    f"但复检片长缺失仍为 {gap_after_codex} 个（修复前 {gap_before_codex} 个），"
                    "数字没有下降，视为未修好。请重试或手动在任务文件里补上时长。"
                )
            else:
                step["status"] = "done"
                step["message"] = (
                    f"程序修复后仍有 {remaining} 处未解决；本轮交给本地 Codex 处理 {tried} 门课程，"
                    f"成功 {repaired} 门，补回 {codex_patched} 个片长；"
                    f"复检片长缺失 {gap_before_codex} → {gap_after_codex} 个。"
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
    # 收尾复检：只要跑过任何修复步骤都要重数一遍，不能只在「动了进度」时才数——
    # Codex 兜底只写 task_config、不动进度，旧条件会跳过复检，界面就看不到
    # 数字到底降没降（2026-11-22 事故：修完问题还在，却显示修复完成）。
    # 成功标准就是异常数是否下降，复检的数字以这里为准。
    if steps:
        try:
            after_counts = {
                str(item.get("id")): int(item.get("count") or 0)
                for item in scan(progress_callback).get("items") or []
                if item.get("needs_repair")
            }
        except Exception:  # noqa: BLE001 - 复检失败不影响已经修好的结果
            after_counts = None
    # 没跑任何步骤（或复检抛错）就等于没复检：after 按修前数报，绝不能写 0
    # 冒充修好了——否则界面会显示「1 → 0」，实际一个字没动。
    after_for_report = after_counts if after_counts is not None else dict(before_counts)
    dropped = [
        f"{labels.get(key, key)} {count} → {after_for_report.get(key, 0)}"
        for key, count in before_counts.items()
        if after_for_report.get(key, 0) < count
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
            "after": after_for_report,
            # 片长缺失是本次修复的核心指标：成功与否以它是否下降为准。
            "duration_gap": {
                "before": before_counts.get("duration_gap", 0),
                "after": after_for_report.get("duration_gap", 0),
            },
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


def codex_repair_course(markdown_path: Path, *, progress_callback: ProgressCallback = None) -> dict[str, Any]:
    """用**本地 Codex CLI** 兜底补课程片长（最后手段）。

    流程（2026-11-29，体检事故复盘后重定）：

    1. 只处理 task_config 里仍缺片长、且不是图文链接的任务；
    2. 按平台（bilibili / douyin / other）分批，每批最多 10 条；
    3. 每批先在 ``user_data/runtime/duration-repair/<task-id>/`` 下建好工作
       目录（主程序预先创建，不让沙箱里的 Codex 自己建目录），再调 Codex；
    4. Codex 以 ``--sandbox workspace-write`` + ``cwd=工作目录`` 运行，
       解析器要写的缓存只能落在工作目录里；``--output-last-message`` 把
       结果写进独立 JSON，不从可能被截断的控制台尾部提取；
    5. 每批结果用 ``validate_duration_seconds`` 校验：``<= 0`` 一律算失败、
       不写盘、记原因；通过的立即写回 task_config（断点续修：下一批
       失败也不丢已补的）；
    6. 全部跑完重读配置核对缺失数是否下降，下降才算成功。

    返回结构化结果（绝不抛错，调用方按 ``ok`` 记账、按 ``reason`` 给界面看）：

    ``{"ok", "patched", "batches", "failed_batches", "remaining_missing",
    "marked_not_applicable", "reason", "work_dir", "result_files"}``
    """
    import uuid

    from services import codex_service
    from storage import path_context

    failure: dict[str, Any] = {
        "ok": False, "patched": 0, "batches": 0, "failed_batches": 0,
        "remaining_missing": 0, "marked_not_applicable": 0,
        "reason": "", "work_dir": "", "result_files": [],
    }

    def fail(reason: str, **extra: Any) -> dict[str, Any]:
        failure["reason"] = reason
        failure.update(extra)
        return failure

    command = codex_service.find_codex_command()
    if not command:
        return fail("codex_unavailable")
    markdown = Path(markdown_path)
    if not markdown.is_file():
        return fail("markdown_missing")
    try:
        config_path = runtime_context.task_config_path_for_markdown(markdown)
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return fail("config_unreadable")
    tasks = config.get("video_tasks")
    if not isinstance(tasks, list) or not tasks:
        return fail("config_without_tasks")

    # 缺片长的任务：只要原值 <= 0、有链接、不是图文。图文没有片长可言，
    # 标成不适用后不再送 Codex（送了也只能返回 0，还占一批次）。
    missing: list[dict[str, Any]] = []
    marked = 0
    for task in tasks:
        if not isinstance(task, dict):
            continue
        if int(task.get("video_duration_seconds") or 0) > 0:
            continue
        url = str(task.get("url") or "").strip()
        if not url:
            continue
        if task.get("duration_not_applicable") or duration_backfill.is_graphic_url(url):
            if not task.get("duration_not_applicable"):
                task["duration_not_applicable"] = True
                marked += 1
            continue
        missing.append(task)
    if marked:
        try:
            runtime_utils.write_json_if_changed(config_path, config)
        except OSError:
            pass
    if not missing:
        return fail(
            "no_missing_durations" if not marked else "only_graphic_links",
            marked_not_applicable=marked,
        )

    try:
        text = markdown.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return fail("markdown_unreadable", marked_not_applicable=marked)
    # 取链接前后文而非只给一行 URL。旧实现把片长所在的相邻元信息丢掉，
    # Codex 即使命令执行成功也只能返回 0，形成「修复跑了但修不好」。
    source_lines = text.splitlines()
    blocks_by_url: dict[str, str] = {}
    for position, line in enumerate(source_lines):
        if "bilibili.com" not in line and "douyin.com" not in line:
            continue
        for url in re.findall(r"https?://\S+", line):
            url = url.rstrip(")]}>,\"'")
            if url not in blocks_by_url:
                start = max(0, position - 2)
                end = min(len(source_lines), position + 3)
                blocks_by_url[url] = "\n".join(source_lines[start:end])
    # 分组：先按平台分，再每批最多 10 条。B 站与抖音不混在一批里，
    # 一条链接变慢也只拖住自己那批。
    grouped: dict[str, list[dict[str, Any]]] = {}
    for task in missing:
        grouped.setdefault(_platform_of_url(str(task.get("url") or "")), []).append(task)
    batches: list[tuple[str, list[dict[str, Any]]]] = []
    for platform in ("bilibili", "douyin", "other"):
        group = grouped.get(platform) or []
        for index in range(0, len(group), DURATION_REPAIR_BATCH_SIZE):
            batches.append((platform, group[index:index + DURATION_REPAIR_BATCH_SIZE]))
    if not batches:
        return fail("no_batches", marked_not_applicable=marked)

    # 工作目录由主程序预先创建：Codex 任务只负责在里面读写，不负责建目录。
    # 抖音解析工具要写的 imports/douyin-results 也一并预建，免得沙箱里的
    # 进程因「目录不存在」报 WinError 5（2026-11-22 现场根因）。
    task_id = f"{markdown.stem[:24]}-{uuid.uuid4().hex[:8]}"
    work_dir = path_context.USER_RUNTIME_DIR / DURATION_REPAIR_WORK_DIR_NAME / task_id
    try:
        work_dir.mkdir(parents=True, exist_ok=True)
        (path_context.IMPORTS_DIR / "douyin-results").mkdir(parents=True, exist_ok=True)
    except OSError:
        return fail("work_dir_unwritable", marked_not_applicable=marked)

    missing_before = len(missing)
    patched_total = 0
    failed_batches = 0
    batch_reasons: list[str] = []
    result_files: list[str] = []
    started_all = time.time()

    for batch_index, (platform, batch) in enumerate(batches):
        if time.time() - started_all > DURATION_REPAIR_TOTAL_TIMEOUT_SECONDS:
            batch_reasons.append("total_timeout")
            break
        # 这批的 md 上下文：只要这批链接所在的行，绝不把整门课 200 行塞进去。
        batch_urls = [str(task.get("url") or "").strip() for task in batch]
        blocks = [blocks_by_url[url] for url in batch_urls if url in blocks_by_url]
        if not blocks:
            failed_batches += 1
            batch_reasons.append("no_md_context")
            continue
        excerpt = "\n---\n".join(blocks)
        prompt = (
            "下面是一份学习任务文件里的视频分集行。请只输出一个 JSON 数组，不要 Markdown、不要解释。\n"
            '每个元素形如 {"url": "原链接", "duration_seconds": 41}。'
            "只能抄录原文明确标注的片长并换算为秒；看不出来就填 0，禁止猜测。\n"
            "不要调用任何下载/解析工具去联网查询片长，只抄录原文。\n\n"
            + excerpt
        )
        # 单批超时按条数算：每条 30 秒打底，整批 60 秒起、300 秒封顶。
        batch_timeout = max(
            DURATION_REPAIR_BATCH_TIMEOUT_MIN,
            min(DURATION_REPAIR_BATCH_TIMEOUT_MAX, DURATION_REPAIR_PER_ITEM_SECONDS * len(batch)),
        )
        result_file = work_dir / f"result-{platform}-{batch_index}.json"
        exec_command = command + [
            "exec", "--skip-git-repo-check", "--sandbox", "workspace-write",
            "--output-last-message", str(result_file), "-",
        ]
        _emit(progress_callback, f"正在调用本地 Codex 补齐片长（{platform}，第 {batch_index + 1}/{len(batches)} 批，{len(batch)} 条）…")
        try:
            completed = codex_service.run_codex_process(
                exec_command,
                cwd=work_dir,
                timeout=batch_timeout,
                input_text=prompt,
            )
        except subprocess.TimeoutExpired:
            failed_batches += 1
            batch_reasons.append(f"batch_timeout:{platform}")
            _emit(progress_callback, f"本地 Codex 第 {batch_index + 1} 批超时（{batch_timeout} 秒），已停止该批，之前补好的不受影响。")
            continue
        except Exception as exc:  # noqa: BLE001 - 单批失败记账，不中断后续批次
            failed_batches += 1
            batch_reasons.append(f"codex_call_failed:{type(exc).__name__}")
            _emit(progress_callback, f"调用本地 Codex 失败：{type(exc).__name__}: {exc}")
            continue
        returncode = getattr(completed, "returncode", 0)
        if returncode not in (0, None):
            failed_batches += 1
            stderr = (getattr(completed, "stderr", "") or "").strip()
            batch_reasons.append(f"codex_exit_{returncode}")
            _emit(
                progress_callback,
                f"本地 Codex 退出码 {returncode}，第 {batch_index + 1} 批未执行。"
                + (f"错误输出：{stderr[:200]}" if stderr else ""),
            )
            continue
        raw = ""
        if result_file.exists():
            try:
                raw = result_file.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                raw = ""
        if not raw:
            # 结果文件没落盘才回退到控制台输出；控制台尾部可能被截断，
            # 解析失败按失败记，不猜。
            raw = (getattr(completed, "stdout", "") or "").strip()
        try:
            start = raw.index("[")
            end = raw.rindex("]") + 1
            payload = json.loads(raw[start:end])
        except (ValueError, json.JSONDecodeError):
            failed_batches += 1
            batch_reasons.append("result_unparseable")
            continue
        if not isinstance(payload, list) or not payload:
            failed_batches += 1
            batch_reasons.append("result_empty")
            continue
        # 逐条校验：<= 0 一律算失败、不写盘；URL 必须属于本批；超 4 小时不要。
        by_url: dict[str, int] = {}
        invalid: list[dict[str, Any]] = []
        for row in payload:
            if not isinstance(row, dict):
                invalid.append({"row": str(row)[:80], "reason": "not_an_object"})
                continue
            url = str(row.get("url") or "").strip()
            ok, seconds, reason = duration_backfill.validate_duration_seconds(row.get("duration_seconds"))
            if url not in batch_urls:
                invalid.append({"url": url[:80], "reason": "url_not_in_batch"})
                continue
            if not ok:
                invalid.append({"url": url[:80], "reason": reason})
                continue
            by_url[url] = seconds
        # 本批立即落盘：写 task_config，失败的批次不影响已补好的。
        patched = 0
        if by_url:
            try:
                live = json.loads(config_path.read_text(encoding="utf-8-sig"))
                live_tasks = live.get("video_tasks")
                if isinstance(live_tasks, list):
                    for task in live_tasks:
                        if not isinstance(task, dict):
                            continue
                        url = str(task.get("url") or "").strip()
                        seconds = by_url.get(url)
                        if not seconds:
                            continue
                        if int(task.get("video_duration_seconds") or 0) > 0:
                            continue
                        task["video_duration_seconds"] = seconds
                        patched += 1
                    if patched:
                        runtime_utils.write_json_if_changed(config_path, live)
            except (OSError, ValueError):
                patched = 0
        # 每批的独立结果文件：成功/失败、补了几条、为什么失败，全留档。
        batch_result = {
            "batch": batch_index,
            "platform": platform,
            "urls": batch_urls,
            "patched": patched,
            "invalid": invalid,
            "return_code": returncode,
        }
        batch_result_path = work_dir / f"batch-{platform}-{batch_index}.json"
        try:
            batch_result_path.write_text(json.dumps(batch_result, ensure_ascii=False, indent=2), encoding="utf-8")
            result_files.append(str(batch_result_path))
        except OSError:
            pass
        if patched:
            patched_total += patched
        else:
            failed_batches += 1
            batch_reasons.append("no_valid_durations" if by_url else "all_rows_invalid")
        if patched:
            _emit(progress_callback, f"本地 Codex 第 {batch_index + 1} 批补回 {patched} 个片长。")

    try:
        verified = runtime_context.load_task_config(markdown)
        missing_after = sum(
            1 for task in (verified.get("video_tasks") or [])
            if isinstance(task, dict) and int(task.get("video_duration_seconds") or 0) <= 0
            and str(task.get("url") or "").strip()
            and not task.get("duration_not_applicable")
            and not duration_backfill.is_graphic_url(str(task.get("url") or ""))
        )
    except (OSError, ValueError):
        missing_after = missing_before
    ok = patched_total > 0 and missing_after < missing_before
    if ok:
        reason = "success"
    elif patched_total > 0:
        reason = "partial_success"
    elif batch_reasons:
        reason = batch_reasons[0]
    else:
        reason = "no_valid_durations"
    return {
        "ok": ok,
        "patched": patched_total,
        "batches": len(batches),
        "failed_batches": failed_batches,
        "remaining_missing": missing_after,
        "marked_not_applicable": marked,
        "reason": reason,
        "work_dir": str(work_dir),
        "result_files": result_files,
    }
