from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from learning import course_adoption, homework_deadline, homework_field_scope, homework_store, progress_authority, progress_io, progress_store, video_items
from services import video_service
from storage import path_context
from storage import runtime_utils


def submission_extras(
    markdown_path: Path,
    day_key: str,
    video_ids: list[str] | None = None,
) -> dict[str, Any]:
    """给「桌面向导提交」补上进度标记与逐卡答案。

    桌面端的提交流程（`desktop/submit_controller`）不像网页端会拿到
    `regenerate_day_submission()` 的完整 bundle，于是历史上桌面提交的载荷里
    `progress_marker`、`answers` 全是空的：教师端只能看到「交了一次」，
    看不到学到第几集、每题答了什么。这里按同一套口径现场算一份。
    """
    try:
        markdown_path = markdown_path.resolve()
        course = _course_for_markdown(markdown_path)
        task_config = _task_config_for_course(markdown_path, course)
        items_dict = course.get("items") if isinstance(course.get("items"), dict) else {}
        id_by_item = {id(value): str(value.get("id") or key) for key, value in items_dict.items() if isinstance(value, dict)}
        day_items = [
            item for item in items_dict.values()
            if isinstance(item, dict) and str(item.get("day_key") or "") == day_key
        ]
        selected = {str(value).strip() for value in (video_ids or []) if str(value).strip()}
        if selected:
            day_items = [item for item in day_items if id_by_item.get(id(item), "") in selected]
        fields = list(task_config.get("homework_fields") or [])
        field_days = homework_field_scope.resolve_field_days(
            homework_field_scope.read_markdown_text(markdown_path),
            fields,
            default_day_key=day_key,
        )
        day_fields = homework_field_scope.fields_for_day(fields, day_key, field_days)
        submitted = _submitted_items(day_items, task_config, day_fields)
        return {
            "progress_marker": _progress_marker(submitted, id_by_item, task_config, len(items_dict), course),
            "submitted_answers": _submitted_answers(submitted, task_config, id_by_item),
            "submitted_video_ids": [id_by_item.get(id(item), "") for item in submitted if id_by_item.get(id(item), "")],
        }
    except Exception:
        return {"progress_marker": {}, "submitted_answers": {}, "submitted_video_ids": []}


def md_video_total(task_config: dict[str, Any]) -> int:
    """MD 里声明的视频数（= 逐卡任务条数），用作「交了 1/122」的分母。

    分母只能来自 md。`len(course["items"])` 会把候选备用卡、同一视频的多 P 分段、
    以及「导入多次留下的重复项」一起算进去，于是学生看到 `1/133`，而他实际只需要
    交 122 条 —— 分母永远凑不齐，教师端也判不出真实完成度。
    """
    tasks = task_config.get("video_tasks")
    if not isinstance(tasks, list) or not tasks:
        return 0
    ids: set[str] = set()
    for task in tasks:
        if not isinstance(task, dict):
            continue
        key = str(task.get("video_id") or task.get("id") or "").strip()
        if key:
            ids.add(key)
    if ids:
        return len(ids)
    return len(tasks)


def _progress_marker(
    submitted: list[dict[str, Any]],
    id_by_item: dict[int, str],
    task_config: dict[str, Any],
    course_card_count: int,
    course: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """本次提交的进度标记：以编号最大的一张卡为准，供云端与教师端核对综合进度。

    「第几集 / 共几集」必须和界面展示顺序一致。旧实现拿 ``video_number`` 或
    ``index`` 当位置，而接续/历史数据的这两个字段常常是 0——于是云端收到的
    ``submitted_episode = 0``，教师端看到的综合进度退回到「交了 1 张」，
    学生自己也算不出「这是第几个」。有 ``course`` 时一律以
    :mod:`learning.progress_authority` 的口径为准（按展示顺序、只数视频卡）。
    """
    if not submitted:
        return {}
    total = md_video_total(task_config) or course_card_count
    last = max(submitted, key=lambda item: int(item.get("video_number") or item.get("index") or 0))
    video_id = id_by_item.get(id(last), "")
    position = int(last.get("video_number") or last.get("index") or 0)
    authority: dict[str, Any] = {}
    if isinstance(course, dict) and course.get("items"):
        measured = progress_authority.item_position(course, video_id)
        if measured.get("number"):
            position = int(measured["number"])
            total = int(measured["total"]) or total
        authority = progress_authority.course_progress_authority(course)
    day_key = str(last.get("day_key") or "")
    # 这一天的卡数只在算得出来时给：教师端拿它判断「这一天是不是交齐了」。
    day_card_count = 0
    if day_key and isinstance(course, dict) and isinstance(course.get("items"), dict):
        day_card_count = sum(
            1
            for item in course["items"].values()
            if isinstance(item, dict) and str(item.get("day_key") or "") == day_key
        )
    marker = {
        "video_id": video_id,
        # 下面这几个字段是云端载荷白名单（report_store._progress_marker_payload）
        # 与教师端摘要（dashboard/progress.py）都在读的契约字段。
        # 曾经只写 video_id / position_index，白名单取不到 day_key、card_title、
        # video_number，教师端就只能显示「第 2 个」，显示不出「第 1 天·整流」。
        "day_key": day_key,
        "day_label": str(last.get("day_label") or video_items.day_label(day_key) or ""),
        "video_number": position,
        "card_title": str(last.get("title") or ""),
        "day_card_count": day_card_count,
        "position_index": position,
        "submitted_episode": position,
        "submitted_card_count": len(submitted),
        "course_card_count": total,
        "total_episodes": total,
        "total_source": "md" if md_video_total(task_config) else "items",
        # 时间戳必须在生成这一刻就写进 marker：这份 marker 会随自查结果上云，
        # 教师端的「学生最后上报时间」直接读它。只靠本地落盘时补，云端那份
        # 永远是空串，后端只能拿收件时间冒充。
        "marked_at": runtime_utils.now_text(),
    }
    if authority:
        # 四个口径一起上云：观看完成 / 作业填写 / 自查通过 / 全部视频。
        # 教师端不用再自己数已完成卡，也不会把「作业写了但没看完」算成看完。
        marker["course_video_total"] = int(authority.get("video_total") or 0)
        marker["course_watch_completed"] = int(authority.get("video_completed") or 0)
        marker["course_homework_done"] = int(authority.get("homework_done") or 0)
        marker["course_self_check_done"] = int(authority.get("self_check_done") or 0)
    return marker


def _submitted_answers(
    submitted: list[dict[str, Any]],
    task_config: dict[str, Any],
    id_by_item: dict[int, str] | None = None,
) -> dict[str, Any]:
    """本次提交的逐卡答案：``{video_id: {video_number, title, answers, attachments}}``。

    上云载荷的白名单只认这个结构（`report_store._answers_payload`）；摊平成一维
    ``{字段键: 答案}`` 会被整段丢掉，教师端只看得到「已填写」看不到内容。
    """
    id_by_item = id_by_item or {}
    payload: dict[str, Any] = {}
    for item in submitted:
        homework = _load_homework_json(item, task_config)
        answers = {key: value for key, value in _answer_map(homework).items() if value}
        attachments: list[dict[str, Any]] = []
        for field_key, entries in _attachment_map(homework).items():
            for entry in entries[:20]:
                attachments.append(
                    {
                        "field": str(field_key)[:64],
                        "name": str(entry.get("name") or entry.get("file_name") or "")[:120],
                        "size": int(entry.get("size") or entry.get("size_bytes") or 0),
                    }
                )
        if not answers and not attachments:
            continue
        video_id = id_by_item.get(id(item), str(item.get("id") or ""))
        if not video_id:
            continue
        payload[video_id] = {
            "video_number": int(item.get("video_number") or item.get("index") or 0),
            "title": str(item.get("title") or "")[:120],
            "answers": answers,
            "attachments": attachments,
        }
    return payload


def _course_for_markdown(markdown_path: Path) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    try:
        from workflows import course_view

        # 提交条件是本地只读查询。导入阶段已经建好课程与解析缓存，
        # 此处不得重新解析 MD、调用 Codex 或扫描整份课程目录。
        course_view.get_learning_course(markdown_path, sync=False)
    except Exception:
        pass
    progress = progress_store.load_progress()
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    # 与首页/播放页共用同一个键解析口径，否则「首页有 121 张卡、自查说找不到记录」。
    course_key = course_adoption.resolve_course_key(courses, markdown_path)
    course = courses.get(course_key) if isinstance(courses, dict) else None
    if not isinstance(course, dict):
        expected_name = runtime_utils.assignment_name_from_markdown_path(markdown_path)
        for candidate in courses.values() if isinstance(courses, dict) else []:
            if not isinstance(candidate, dict):
                continue
            candidate_path_text = str(candidate.get("markdown_path") or "")
            if not candidate_path_text:
                continue
            candidate_name = runtime_utils.assignment_name_from_markdown_path(Path(candidate_path_text))
            if candidate_name == expected_name:
                course = candidate
                break
        else:
            raise RuntimeError("没有找到当前 md 的学习记录，请先导入 md 并刷新学习清单。")
    # 自愈历史数据：部分课程被「本地数据清理」清洗过，item 的 task_dir /
    # markdown_path 被清空，但磁盘答案还在。给视图里的 item 补上溯源字段，
    # 让 _homework_json_candidates 能按课程目录重建答案路径；不回写 progress。
    _annotate_items_for_homework_lookup(course, markdown_path)
    return course


def _annotate_items_for_homework_lookup(course: dict[str, Any], markdown_path: Path) -> None:
    """给缺溯源字段的 item 补上课程 md / 下载目录，便于找回磁盘上的作业文件。

    只补空字段，不覆盖真实值；只改内存里的 course，不回写 progress。
    """
    course_md = str(course.get("markdown_path") or markdown_path).strip() or str(markdown_path)
    course_download = str(course.get("download_dir") or "").strip()
    items = course.get("items")
    if not isinstance(items, dict):
        return
    for item in items.values():
        if not isinstance(item, dict):
            continue
        if not str(item.get("markdown_path") or "").strip():
            item["markdown_path"] = course_md
        if course_download and not str(item.get("download_dir") or "").strip():
            item["download_dir"] = course_download


def _task_config_for_course(markdown_path: Path, course: dict[str, Any]) -> dict[str, Any]:
    try:
        return progress_store.task_config(markdown_path)
    except Exception:
        course_path_text = str(course.get("markdown_path") or "").strip()
        if course_path_text:
            return progress_store.task_config(Path(course_path_text))
        raise


def _read_homework_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    # 主文件是截断 JSON（写到一半断电 / 进程被杀 / 磁盘满）时，直接返回 {}
    # 就等于告诉自查「这一天还没保存任何视频作业」：学生看到的是红字
    # 「第 1 天 还没有保存任何视频作业」，而他刚填的答案其实还在 .bak 里。
    # 原子写（write_json_if_changed）留下 .bak 就是为这一刻，读的时候必须用上。
    # progress_store 早就是这么读的，只有自查这条链路漏了。
    return runtime_utils.read_json_with_backup(path)


def _course_download_dir_for_item(item: dict[str, Any]) -> Path | None:
    """按 item 自己的 ``markdown_path`` 反查课程下载根目录。

    用于自愈「进度里 task_dir 丢失、但磁盘答案还在」的历史数据（现场 P：
    143 个视频 task_dir 全空，答案 JSON 却都在 downloads/<课程>/DayNN/VideoNNN/…）。
    只读路径不跑 ``_sync_course_structure``，task_dir 不会自动重建，所以判定链必须
    能自己按课程目录找到答案，否则已保存的作业会被误判成「还没保存任何作业」。
    拿不到就返回 None，绝不瞎猜一个目录。
    """
    # 优先用调用方（_course_for_markdown）补好的课程下载目录，免去重复 load_progress。
    item_download = str(item.get("download_dir") or "").strip()
    if item_download:
        try:
            return path_context.resolve_task_path(item_download).resolve()
        except Exception:
            return None
    md_text = str(item.get("markdown_path") or "").strip()
    if not md_text:
        return None
    try:
        markdown_path = Path(md_text).resolve()
        progress = progress_store.load_progress()
        courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
        course_key = course_adoption.resolve_course_key(courses, markdown_path)
        course = courses.get(course_key) if isinstance(courses, dict) else None
        if not isinstance(course, dict):
            return None
        download_dir_text = str(course.get("download_dir") or "").strip()
        if not download_dir_text:
            return None
        return path_context.resolve_task_path(download_dir_text).resolve()
    except Exception:
        return None


def _reconstructed_task_dirs(item: dict[str, Any], task_config: dict[str, Any]) -> list[Path]:
    """task_dir 丢失时，按课程目录 + 学习日 + 视频序号重建候选任务目录。

    目录命名与 course_view 落盘时一致（``DayNN/VideoNNN_标题``）。除规范目录外，
    还扫描该学习日下 ``VideoNNN_*`` 前缀目录，兼容标题被截断/改名过的老数据。
    """
    download_dir = _course_download_dir_for_item(item)
    if download_dir is None:
        return []
    day_key = video_items.day_key(
        item.get("day_key"), safe_filename=runtime_utils.safe_filename
    )
    if day_key == video_items.LEARNING_ALL_DAYS_KEY:
        day_dirs = [download_dir]
    else:
        day_dir = download_dir / video_items.day_dir_name(
            day_key, safe_filename=runtime_utils.safe_filename
        )
        day_dirs = [day_dir]
        # 历史课程的学习日目录名可能不规范（第一天 / Day1 等），扫一层兜底。
        if download_dir.is_dir():
            for child in download_dir.iterdir():
                if child.is_dir() and child not in day_dirs:
                    day_dirs.append(child)
    try:
        video_number = int(item.get("video_number") or item.get("index") or 0)
    except (TypeError, ValueError):
        video_number = 0
    prefix = f"Video{video_number:03d}_" if video_number > 0 else ""
    found: list[Path] = []
    for day_dir in day_dirs:
        if not day_dir.is_dir():
            continue
        if prefix:
            for child in day_dir.iterdir():
                if child.is_dir() and child.name.startswith(prefix) and child not in found:
                    found.append(child)
        # 规范名（VideoNNN_标题）也在扫出的结果里；没有则补一个精确目录名尝试。
        canonical = day_dir / video_items.video_dir_name(
            video_number, str(item.get("title") or ""), safe_filename=runtime_utils.safe_filename
        )
        if canonical.is_dir() and canonical not in found:
            found.append(canonical)
    return found


def _homework_json_candidates(item: dict[str, Any], task_config: dict[str, Any]) -> list[Path]:
    """Return the canonical homework JSON and the supported 1.4 legacy fallback."""
    output_files = homework_store.output_files_from_config(task_config)
    candidates: list[Path] = []

    def _from_task_dir(task_dir: Path) -> None:
        configured_homework_dir = homework_store.homework_dir_from_config(
            task_config,
            task_dir,
            safe_filename=runtime_utils.safe_filename,
        )
        configured_json = configured_homework_dir / output_files["json"]
        candidates.append(configured_json)
        legacy_json = configured_homework_dir / "student_work.json"
        if legacy_json != configured_json:
            candidates.append(legacy_json)

    task_dir_text = str(item.get("task_dir") or "").strip()
    if task_dir_text:
        _from_task_dir(path_context.resolve_task_path(task_dir_text))
    else:
        # task_dir 丢失（历史数据/迁移残留）：按课程目录重建，避免把已保存作业
        # 误判成「还没保存任何视频作业」。只认存在的目录，不会凭空造路径。
        for rebuilt in _reconstructed_task_dirs(item, task_config):
            _from_task_dir(rebuilt)
    return [candidate.resolve(strict=False) for candidate in candidates]


def _load_homework_json(item: dict[str, Any], task_config: dict[str, Any]) -> dict[str, Any]:
    for candidate in _homework_json_candidates(item, task_config):
        if candidate.exists():
            data = _read_homework_json(candidate)
            if data:
                return data
    return {}


def _has_saved_homework(
    item: dict[str, Any],
    task_config: dict[str, Any],
    video_fields: list[dict[str, Any]] | None = None,
) -> bool:
    """该视频是否已经保存过「可提交」的作业。

    提交范围按「实际做了几个就交几个」执行（2026-10-25 口径）：没有保存过作业的
    视频一律算「本次不提交」，既不要求补齐、也不算缺交，因此必须和「保存了但内容
    为空」区分开 —— 前者直接跳过，后者同样视为没做。

    ``video_fields`` 给出这条视频自己的填写项。传入时会要求作业文件里至少有 1 个
    答案/附件**属于这条视频**，否则视为「这份作业不是它的」。这一步专门防一种会
    放大成「必须全部做完才能交」的脏数据：多个视频共用同一份作业 JSON 时，只要
    有人填了其中一条，所有视频都会被判成"已提交"，接着 132 个没看过的视频一起报
    「观看未达到提交标准」，学生就再也交不上了。
    """
    homework = _load_homework_json(item, task_config)
    if not homework:
        return False
    answers = _answer_map(homework)
    attachments = _attachment_map(homework)
    if not answers and not attachments:
        return False
    own_keys = {
        str(field.get("key") or "").strip()
        for field in (video_fields or [])
        if str(field.get("key") or "").strip()
    }
    if own_keys:
        return bool(own_keys & set(answers)) or bool(own_keys & set(attachments))
    return True


def _submitted_items(
    items: list[dict[str, Any]],
    task_config: dict[str, Any],
    day_fields: list[dict[str, Any]] | None = None,
    *,
    skip_unchanged_passed: bool = False,
) -> list[dict[str, Any]]:
    """本次提交实际涵盖的视频（已保存可提交作业的那些）。

    ``skip_unchanged_passed`` 打开时，会跳过「上次已自查通过、且之后一个字都没改」
    的视频：这就是 v0.9.9 修的「翻旧账」——学生交第二个任务时，第一个任务又被
    拉进自查重判一遍，已经通过的内容被判不合格。改了内容的任务仍然会重新核验。
    """
    submitted: list[dict[str, Any]] = []
    for item in items:
        fields = (
            homework_field_scope.fields_for_video(day_fields, str(item.get("url") or ""))
            if day_fields
            else None
        )
        if not _has_saved_homework(item, task_config, fields):
            continue
        if skip_unchanged_passed and _passed_and_unchanged(item, task_config, fields):
            continue
        submitted.append(item)
    return submitted


SELF_CHECK_STATE_FILENAME = "self_check_state.json"


def _self_check_state_path(item: dict[str, Any], task_config: dict[str, Any]) -> Path | None:
    """状态文件放在数据目录，**不能**放进作业目录。

    作业目录会被打包进 Codex 的输入索引；多一个 ``self_check_state.json``
    等于多塞一份来路不明的材料给模型，既可能影响判定，也会让「输入清单」
    说不清。这里按任务目录路径取稳定 key，路径变了就当作没通过（重查一次）。
    """
    task_dir_text = str(item.get("task_dir") or "").strip()
    if not task_dir_text:
        return None
    try:
        task_dir = path_context.resolve_task_path(task_dir_text)
    except (OSError, ValueError):
        return None
    key = hashlib.sha256(str(task_dir).encode("utf-8")).hexdigest()[:24]
    return path_context.DATA_DIR / "self_check_state" / f"{key}.json"


def homework_content_hash(
    item: dict[str, Any],
    task_config: dict[str, Any],
    video_fields: list[dict[str, Any]] | None = None,
) -> str:
    """这条视频「作业内容」的指纹：答案文本 + 附件实际内容。

    只用于判断「通过之后有没有再改过」，不参与评分，也不上传云端。绝对路径不进
    指纹，换盘符/移动硬盘不会把已通过的任务重判一遍。
    """
    homework = _load_homework_json(item, task_config)
    if not isinstance(homework, dict) or not homework:
        return ""
    own_keys = {
        str(field.get("key") or "").strip()
        for field in (video_fields or [])
        if str(field.get("key") or "").strip()
    }
    answers = _answer_map(homework)
    attachments = _attachment_map(homework)
    if own_keys:
        answers = {key: value for key, value in answers.items() if key in own_keys}
        attachments = {key: value for key, value in attachments.items() if key in own_keys}
    homework_path = next(
        (candidate for candidate in _homework_json_candidates(item, task_config) if candidate.is_file()),
        None,
    )
    homework_dir = homework_path.parent.resolve() if homework_path is not None else None

    def attachment_fingerprint(entry: dict[str, Any]) -> tuple[str, int, str]:
        """附件路径不入指纹，但真实字节必须入指纹。

        这样移动整个作业目录不会要求重查；同名同大小却替换了图片时一定会重查。
        丢失或越界的附件使用明确标记，使其不能沿用旧的通过状态。
        """
        name = str(entry.get("file_name") or entry.get("saved_name") or "")
        try:
            declared_size = int(entry.get("size") or 0)
        except (TypeError, ValueError):
            declared_size = 0
        saved_path = str(entry.get("saved_path") or "").strip()
        if homework_dir is None or not saved_path:
            return name, declared_size, "missing"
        attachment_path = (homework_dir / saved_path).resolve(strict=False)
        try:
            attachment_path.relative_to(homework_dir)
        except ValueError:
            return name, declared_size, "outside-homework-dir"
        if not attachment_path.is_file():
            return name, declared_size, "missing"
        digest = hashlib.sha256()
        try:
            with attachment_path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            return name, attachment_path.stat().st_size, digest.hexdigest()
        except OSError:
            return name, declared_size, "unreadable"

    normalized = {
        "answers": {key: answers[key] for key in sorted(answers)},
        "attachments": {
            key: sorted(
                attachment_fingerprint(entry)
                for entry in entries
            )
            for key, entries in sorted(attachments.items())
        },
    }
    return hashlib.sha256(
        json.dumps(normalized, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _read_self_check_state(item: dict[str, Any], task_config: dict[str, Any]) -> dict[str, Any]:
    path = _self_check_state_path(item, task_config)
    if path is None or not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def clear_self_check_state(item: dict[str, Any], task_config: dict[str, Any]) -> bool:
    """把一张卡的自查判定彻底撤回：状态文件删掉，进度卡上的三个字段也清掉。

    只有「撤销误传」会走到这里。学生上传了错的答案之后，界面必须先回到
    「未自查」，否则他会一直看到「已自查通过」，重查也被跳过——那正是
    「改答案重查后依旧显示答案已修改」的另一面。

    返回是否真的清掉了东西（便于界面说「已撤销」还是「本来就没自查」）。
    """
    cleared = False
    path = _self_check_state_path(item, task_config)
    if path is not None and path.is_file():
        try:
            path.unlink()
            cleared = True
        except OSError:
            pass
    # 时间戳必须写成「现在」而不是清空：``progress_io._merge_self_check_state``
    # 会拿磁盘上的旧时间戳回填——清空的话下一次保存就把「已通过」整个复活了。
    # 写新时间戳等于声明「这条状态刚刚被更新为未自查」，合并时磁盘值更旧，不回填。
    if item.get("self_check_status") != "unchecked" or item.get("self_check_submission_id"):
        cleared = True
    item["self_check_status"] = "unchecked"
    item["self_check_updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
    item["self_check_submission_id"] = ""
    item["self_check_content_sha256"] = ""
    return cleared


def _passed_and_unchanged(
    item: dict[str, Any],
    task_config: dict[str, Any],
    video_fields: list[dict[str, Any]] | None = None,
) -> bool:
    state = _read_self_check_state(item, task_config)
    if state.get("passed") is not True:
        return False
    recorded = str(state.get("content_sha256") or "").strip()
    if not recorded:
        return False
    current = homework_content_hash(item, task_config, video_fields)
    return bool(current) and current == recorded


def mark_self_check_passed(
    item: dict[str, Any],
    task_config: dict[str, Any],
    *,
    submission_id: str = "",
    video_fields: list[dict[str, Any]] | None = None,
) -> bool:
    """记下「这条视频这次是带着什么内容通过自查的」。

    只有真正通过时才写；失败不写，避免下次误跳过。写入失败不影响提交主流程。
    """
    path = _self_check_state_path(item, task_config)
    content_hash = homework_content_hash(item, task_config, video_fields)
    if path is None:
        return False
    payload = {
        "passed": True,
        "content_sha256": content_hash,
        "checked_at": runtime_utils.now_text(),
        "submission_id": str(submission_id or ""),
    }
    # 没有指纹也要记下「这次确实通过了」。
    # 以前 ``not content_hash`` 直接 return False：作业文件在自查那一刻读不出来
    # （任务目录是别的机器的死路径、被安全软件锁住、附件刚被移走……）就一个字都不写，
    # 界面上那张卡于是永远停在「答案已修改，需重查」，改多少次、重启多少次都一样。
    # 指纹为空只会让 ``_passed_and_unchanged`` 拒绝「跳过重查」，不会误放行——
    # 跳过重查要求指纹匹配，空指纹永远匹配不上，这个安全阀保持不变。
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def _course_key_for_markdown(markdown_path: Path) -> str:
    progress = progress_store.load_progress()
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    if not isinstance(courses, dict):
        return ""
    key = course_adoption.resolve_course_key(courses, markdown_path)
    return key if isinstance(courses.get(key), dict) else ""


def mark_day_self_check_passed(
    markdown_path: Path,
    day_key: str,
    video_ids: list[str] | None = None,
    submission_id: str = "",
) -> list[str]:
    """自查通过后，记下「这批视频是带着什么内容通过的」。

    下次提交同一天时，内容没改的视频会整条跳过，不再被拉进自查重判
    （「翻旧账」）；改过的视频指纹变了，会照常重新核验。

    两处都要写，缺一个就会出现「改答案重查后依旧显示答案已修改」：
    ``self_check_state/<hash>.json`` 的文件名是 **task_dir 路径**的哈希，
    学生换机器、挪目录、或路径里的用户名变了（现场就有一批
    ``C:\\Users\\55119\\...`` 的死路径），这份文件就再也找不回来了，
    界面只能退回看进度卡上的字段——而那些字段以前根本没人写，于是永久卡在
    「需重查」。所以进度卡上的 ``self_check_status`` / ``self_check_updated_at``
    必须一起写：它跟着课程走，重启、换盘、换机器都还在。
    """
    if not day_key:
        return []
    try:
        markdown_path = Path(markdown_path).resolve()
        course = _course_for_markdown(markdown_path)
        task_config = _task_config_for_course(markdown_path, course)
        fields = list(task_config.get("homework_fields") or [])
        field_days = homework_field_scope.resolve_field_days(
            homework_field_scope.read_markdown_text(markdown_path),
            fields,
            default_day_key=day_key,
        )
        day_fields = homework_field_scope.fields_for_day(fields, day_key, field_days)
    except Exception:
        return []
    items_dict = course.get("items") if isinstance(course.get("items"), dict) else {}
    # 显式传空列表 = 这次一张卡都没真的提交，那就一个都不许标。
    # 以前这里和 ``video_ids=None``（整天口径）走同一分支，空列表会把当天
    # 所有卡记成「已自查」：学生在多选面板取消全部勾选，反而凭空多出几张
    # 「已通过」，下次再自查还会被「内容没改」跳过 —— 相当于永久免检。
    if video_ids is not None and not any(str(value).strip() for value in video_ids):
        return []
    wanted = {str(value).strip() for value in (video_ids or []) if str(value).strip()}
    marked: list[str] = []
    content_hashes: dict[str, str] = {}
    for key, item in items_dict.items():
        if not isinstance(item, dict):
            continue
        video_id = str(item.get("id") or key)
        if wanted:
            # 调用方已经把「这次实际提交了哪些视频」算好了，就按 id 直接认。
            # 再拿 day_key / url 二次匹配会在这些情况下漏标：卡片的 day_key 与所选
            # 学习日写法不同、item 带了一个和进度键不一致的 id。漏标的后果就是那张卡
            # 永远显示「答案已修改，需重查」，重查多少次都清不掉。
            if video_id not in wanted and str(key) not in wanted:
                continue
        elif str(item.get("day_key") or "") != day_key:
            continue
        video_fields = homework_field_scope.fields_for_video(day_fields, str(item.get("url") or ""))
        if mark_self_check_passed(
            item, task_config, submission_id=submission_id, video_fields=video_fields
        ):
            marked.append(video_id)
            fingerprint = homework_content_hash(item, task_config, video_fields)
            if fingerprint:
                content_hashes[video_id] = fingerprint
    if marked:
        try:
            progress_io.mark_items_self_check_state(
                progress_store.LEARNING_PROGRESS_PATH,
                _course_key_for_markdown(markdown_path),
                marked,
                status="checked",
                submission_id=submission_id,
                content_hashes=content_hashes,
            )
        except Exception:
            # 进度卡写失败不能挡住已经通过的自查：状态文件那份还在，界面最多显示旧状态。
            pass
    return marked


def reset_day_self_check(
    markdown_path: Path,
    day_key: str,
    video_ids: list[str] | None = None,
) -> list[str]:
    """清掉这批视频的「已通过自查」标记，让它们重新走一遍完整自查。

    存在的理由：本地提交记录会被 ``save_submission_dedup`` 按
    (学生, 作业名, 来源路径) 去重物理删除，而 ``self_check_state/*.json``
    里记的 ``submission_id`` 没人回写。于是学生再点「自查」时走
    「答案没改动，重试云端提交」分支，拿到一个已经被删掉的 id →
    报「找不到这条本地提交记录」，**彻底卡死且无法自救**。

    清掉标记后重新自查会生成新的提交记录，学生就能交上。
    只动自查状态，不碰答案、附件、评分结论。
    """
    if not day_key:
        return []
    try:
        markdown_path = Path(markdown_path).resolve()
        course = _course_for_markdown(markdown_path)
        task_config = _task_config_for_course(markdown_path, course)
    except Exception:
        return []
    items_dict = course.get("items") if isinstance(course.get("items"), dict) else {}
    wanted = {str(value) for value in (video_ids or []) if str(value)}
    cleared: list[str] = []
    for key, item in items_dict.items():
        if not isinstance(item, dict) or str(item.get("day_key") or "") != day_key:
            continue
        video_id = str(item.get("id") or key)
        if wanted and video_id not in wanted:
            continue
        path = _self_check_state_path(item, task_config)
        if path is None or not path.is_file():
            continue
        try:
            path.unlink()
        except OSError:
            continue
        cleared.append(video_id)
    return cleared


def _marker_episode_pair(marker: dict[str, Any]) -> tuple[int, int]:
    """从进度标记里取「第几集 / 共几集」。

    取字段时**按名字存在与否**取第一个，而不是 ``a or b``：``a`` 明确写成 0
    与「没有这个字段」是两件事。课程解析异常时 ``total_episodes`` 真的会是 0，
    用 ``or`` 会掉到 ``course_card_count`` 上，把一个"分母缺失"的坏数据伪装成
    正常值，教师端反而看不出问题（``test_bundle_flags_impossible_marker`` 就是
    按这个口径断言的）。

    负值一律抹成 0：``-3`` 这种值只可能来自脏数据或手工改档。
    """

    def _int(value: Any) -> int:
        try:
            return max(0, int(float(value)))
        except (TypeError, ValueError):
            return 0

    def _first(mapping: dict[str, Any], keys: tuple[str, ...]) -> int:
        for key in keys:
            if key in mapping and mapping[key] not in (None, ""):
                return _int(mapping[key])
        return 0

    episode = _first(marker, ("submitted_episode", "position_index", "video_number"))
    total = _first(marker, ("total_episodes", "course_card_count", "course_video_total"))
    return episode, total


def remember_progress_marker(markdown_path: Path, marker: dict[str, Any]) -> bool:
    """把本次提交的进度标记写到课程进度上（course.last_progress_marker）。

    与 ``report_store.build_review_result_upload_payload`` 里的逐次提交
    progress_marker 不同：那份只随单次自查结果上云；这里把「学生学到第几张卡」
    落到本地课程进度，云档案同步（cloud_profile）后，即使教师端暂时读不到
    提交记录，也能在档案里看到综合进度。

    这曾是整条自查链路里唯一漏实现的一环：``workflows/day_submit.py`` 转发到
    ``day_submit_store.remember_progress_marker``，但本模块从未实现，于是自查
    通过后写进度标记时抛 ``AttributeError``，学生提交被拦在最后一步。
    """
    if not isinstance(marker, dict) or not marker:
        return False
    try:
        markdown_path = Path(markdown_path).resolve()
        progress = progress_store.load_progress()
        courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
        if not isinstance(courses, dict):
            return False
        course = courses.get(course_adoption.resolve_course_key(courses, markdown_path))
        if not isinstance(course, dict):
            for candidate in courses.values():
                if not isinstance(candidate, dict):
                    continue
                candidate_path = str(candidate.get("markdown_path") or "").strip()
                if not candidate_path:
                    continue
                try:
                    if Path(candidate_path).resolve() == markdown_path:
                        course = candidate
                        break
                except OSError:
                    continue
        if not isinstance(course, dict):
            return False
        # 只保留云端白名单需要的字段，避免把任意结构塞进档案。
        clean = dict(marker)
        # 调用方自己带了时间（批量补记、云端回填）就以它为准；这里只兜底补齐。
        # 以前无条件覆盖成 now()：回填一条 11-04 的历史提交，时间戳变成今天，
        # 「补交」和「刚学到这里」就再也分不出来了。
        clean.setdefault("marked_at", runtime_utils.now_text())
        episode, _total = _marker_episode_pair(clean)
        previous = course.get("last_progress_marker")
        previous = previous if isinstance(previous, dict) else {}
        previous_episode, _ = _marker_episode_pair(previous)
        if previous and previous_episode and episode and episode < previous_episode:
            # 补交旧卡：位置不能倒退（学生是在补历史作业，不是学回去了），
            # 但这次动作必须留痕——教师端要能区分「学到第 2 集」和
            # 「已学到第 2 集，今天回头补交第 1 集」。
            stored = dict(previous)
            stored["latest_backfill"] = clean
            course["last_progress_marker"] = stored
        else:
            if (
                isinstance(previous.get("latest_backfill"), dict)
                and episode > previous_episode
            ):
                # 往前推进了：补交痕迹保留下来供追溯，但「本次」不再是补交。
                clean["latest_backfill"] = previous["latest_backfill"]
            course["last_progress_marker"] = clean
        progress_store.save_progress(progress)
        return True
    except Exception:
        # 进度标记是「锦上添花」，写失败不能连累已经成功的自查与提交。
        return False


def _homework_validation_issue(item: dict[str, Any], code: str, detail: str) -> dict[str, str]:
    number = int(item.get("video_number") or item.get("index") or 0)
    title = str(item.get("title") or "未命名视频")
    return {
        "code": code,
        "video": f"视频 {number}《{title}》",
        "message": f"视频 {number}《{title}》{detail}",
    }


def validate_day_submission(
    items: list[dict[str, Any]],
    fields: list[dict[str, Any]],
    task_config: dict[str, Any],
    day_key: str = "",
    field_days: dict[str, set[str]] | None = None,
) -> list[dict[str, str]]:
    """Validate persisted source data before Codex self-check starts.

    ``fields`` is a course-level list. When ``day_key``/``field_days`` are supplied
    the check is narrowed to the questions that actually belong to that learning
    day, so a day can be submitted without answering other days' questions.

    提交口径（2026-10-25 起）：**做了几个就交几个**。

    * 没保存过作业的视频 → 本次不提交，既不报错也不算缺交（直接跳过）。
    * 保存过但少填了某道题 → 允许提交，不再拦（只在提交材料里标「未填写」）。
    * 仍然会拦的是「真错误」：作业文件损坏读不出、附件丢失或路径越界、
      观看时长没达到平台要求。

    这样学生不必等整份课程全部做完才能交，老师收到的也一定是真实做过的部分。
    """
    issues: list[dict[str, str]] = []
    day_fields = homework_field_scope.fields_for_day(fields, day_key, field_days) if day_key else list(fields)
    declared_by_url = _declared_seconds_by_url(task_config)
    # 只校验「本次真的要交」的作业：没做的视频不报错、不算缺交；损坏的 JSON 仍要报出来。
    submitted_refs = {
        id(item)
        for item in _submitted_items(items, task_config, day_fields, skip_unchanged_passed=True)
    }
    for item in items:
        candidates = _homework_json_candidates(item, task_config)
        existing_candidates = [path for path in candidates if path.exists()]
        homework: dict[str, Any] = {}
        homework_path: Path | None = None
        for candidate in existing_candidates:
            homework = _read_homework_json(candidate)
            if homework:
                homework_path = candidate
                break
        if not existing_candidates:
            # 本次没做这个视频：不提交、不报错、不算缺交。
            continue
        if not homework:
            issues.append(_homework_validation_issue(item, "invalid_file", "作业 JSON 无法读取，请重新保存作业后再提交。"))
            continue

        answers = _answer_map(homework)
        attachments = _attachment_map(homework)
        if not answers and not attachments:
            # 文件在、但一个字都没填：等同于没做，同样不算缺交。
            continue
        if id(item) not in submitted_refs:
            # 文件里没有任何属于这条视频的答案（典型：多个视频共用同一份作业 JSON）。
            # 这不是它做过的东西，不参与观看/附件校验，避免「一份文件让全部视频都算交了」。
            continue
        if homework_path is not None:
            homework_dir = homework_path.parent.resolve()
            for entries in attachments.values():
                for entry in entries:
                    saved_path = str(entry.get("saved_path") or "").strip()
                    attachment_path = (homework_dir / saved_path).resolve(strict=False)
                    try:
                        attachment_path.relative_to(homework_dir)
                    except ValueError:
                        issues.append(
                            _homework_validation_issue(
                                item,
                                "invalid_attachment_path",
                                f"附件“{entry.get('file_name') or Path(saved_path).name}”路径不在当前作业目录内，请删除后重新上传。",
                            )
                        )
                        continue
                    if not attachment_path.is_file() or attachment_path.is_symlink():
                        issues.append(
                            _homework_validation_issue(
                                item,
                                "missing_attachment",
                                f"附件“{entry.get('file_name') or attachment_path.name}”文件不存在，请重新上传后再提交。",
                            )
                        )
        summary = item.get("watch_summary")
        if isinstance(summary, dict) and summary.get("supervision_mode") == "official_page_low":
            effective = float(summary.get("low_supervision_seconds") or 0)
            required = float(summary.get("low_supervision_required_seconds") or 0)
            eligible = bool(summary.get("low_supervision_eligible")) and required > 0 and effective >= required
            if not eligible:
                issues.append(
                    _homework_validation_issue(
                        item,
                        "low_supervision_incomplete",
                        f"抖音低监管有效观看 {effective:.0f}/{required:.0f} 秒，尚未达到服务端计时要求。请继续观看后再提交。",
                    )
                )
            continue
        # 硬校验曾经只按「落库比例」判，而提交前清单采信的是「播放器 completed」。
        # 两条口径一分叉就出现现场那句「清单显示已达标、一自查就说没看完」：
        # 播放器按真实 video.duration 判完成，落库分母却被 1200 秒兜底污染。
        # 这里先按同一套「completed + 片长可信」判定放行，判不过才回退到比例。
        if _completed_is_trustworthy(
            item,
            summary if isinstance(summary, dict) else {},
            declared_seconds=_declared_seconds_for(item, declared_by_url),
        ):
            continue
        effective_ratio = _watch_ratio(summary, "effective_watch_ratio")
        position_ratio = _watch_ratio(summary, "max_position_ratio")
        if effective_ratio is None or position_ratio is None:
            issues.append(_homework_validation_issue(item, "missing_watch", "没有完整的观看记录，请先完成观看后再提交。"))
        else:
            incomplete_parts: list[str] = []
            if effective_ratio < progress_store.WATCH_COMPLETE_EFFECTIVE_RATIO:
                incomplete_parts.append(
                    f"有效观看比例 {effective_ratio * 100:.0f}%（需要至少 {progress_store.WATCH_COMPLETE_EFFECTIVE_RATIO * 100:.0f}%）"
                )
            if position_ratio < progress_store.WATCH_COMPLETE_POSITION_RATIO:
                incomplete_parts.append(
                    f"最远观看位置 {position_ratio * 100:.0f}%（需要至少 {progress_store.WATCH_COMPLETE_POSITION_RATIO * 100:.0f}%）"
                )
            if incomplete_parts:
                issues.append(
                    _homework_validation_issue(
                        item,
                        "watch_incomplete",
                        "观看未达到提交标准：" + "，".join(incomplete_parts) + "。请继续观看后再提交。",
                    )
                )
    return issues


def _item_readiness(
    item: dict[str, Any],
    day_fields: list[dict[str, Any]],
    task_config: dict[str, Any],
    declared_by_url: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Per-video readiness used by the pre-submit checklist."""
    candidates = _homework_json_candidates(item, task_config)
    existing = [path for path in candidates if path.exists()]
    homework: dict[str, Any] = {}
    homework_path: Path | None = None
    for candidate in existing:
        homework = _read_homework_json(candidate)
        if homework:
            homework_path = candidate
            break
    answers = _answer_map(homework)
    attachments = _attachment_map(homework)
    number = int(item.get("video_number") or item.get("index") or 0)
    title = str(item.get("title") or "未命名视频")
    entry: dict[str, Any] = {
        "video": f"视频 {number}《{title}》",
        "saved": bool(homework),
        "missing_fields": [],
        "watch": {"ok": True, "detail": "未记录"},
        "attachments_ok": True,
        "attachment_problems": [],
    }
    required_labels = [_field_label(field) or str(field.get("key")) for field in day_fields if not _is_summary_field(field)]
    entry["required_labels"] = required_labels
    if not homework:
        entry["missing_fields"] = required_labels
    else:
        for field in day_fields:
            if _is_summary_field(field):
                continue
            key = str(field.get("key") or "").strip()
            if not key:
                continue
            if not answers.get(key, "").strip() and not attachments.get(key):
                entry["missing_fields"].append(_field_label(field) or key)
        if homework_path is not None:
            homework_dir = homework_path.parent.resolve()
            for entries in attachments.values():
                for one in entries:
                    saved_path = str(one.get("saved_path") or "").strip()
                    attachment_path = (homework_dir / saved_path).resolve(strict=False)
                    label = str(one.get("file_name") or Path(saved_path).name)
                    try:
                        attachment_path.relative_to(homework_dir)
                    except ValueError:
                        entry["attachments_ok"] = False
                        entry["attachment_problems"].append(f"{label} 路径不在作业目录内")
                        continue
                    if not attachment_path.is_file():
                        entry["attachments_ok"] = False
                        entry["attachment_problems"].append(f"{label} 文件已丢失")
    entry["watch"] = _watch_readiness(item, _declared_seconds_for(item, declared_by_url))
    return entry


def _declared_seconds_by_url(task_config: dict[str, Any]) -> dict[str, int]:
    """从 task_config.video_tasks 取每张卡声明的真实片长（按 url 索引）。

    ``validate_day_submission`` / ``day_readiness`` 拿到的 item 可能缺
    ``video_duration_seconds``（0.10.1 之前导入的课程普遍没有这个字段），
    但 task_config 里有。缺了它 ``_completed_is_trustworthy`` 一律返回 False，
    自查就退回「用 1200 脏分母算出来的比例」——学生明明看完了却交不上。
    """
    result: dict[str, int] = {}
    if not isinstance(task_config, dict):
        return result
    for task in task_config.get("video_tasks") or []:
        if not isinstance(task, dict):
            continue
        url = str(task.get("url") or "").strip()
        if not url:
            continue
        try:
            seconds = int(float(task.get("video_duration_seconds") or 0))
        except (TypeError, ValueError):
            seconds = 0
        if seconds > 0:
            result[url] = seconds
    return result


def _declared_seconds_for(item: dict[str, Any], by_url: dict[str, int] | None = None) -> float:
    try:
        declared = float(item.get("video_duration_seconds") or 0)
    except (TypeError, ValueError):
        declared = 0.0
    if declared > 0:
        return declared
    if by_url:
        url = str(item.get("url") or "").strip()
        if url:
            return float(by_url.get(url) or 0)
    return 0.0


def _completed_is_trustworthy(
    item: dict[str, Any],
    summary: dict[str, Any],
    *,
    declared_seconds: float | None = None,
) -> bool:
    """播放器写的 ``completed`` 能不能直接采信。

    背景：播放器按真实 ``video.duration`` 判 completed（0.85/0.90 双阈值），而自查
    读的是落库的 ``watch_summary``，分母曾被 1200 秒兜底污染。两边口径一分叉，
    就出现「播放器显示看完了、自查说没有完整观看记录、学生永远交不上」。

    这里把 ``completed`` 接进自查，但要挡住历史脏数据造出来的**假 true**：
    落库的 ``duration_seconds`` 必须和 md 声明的真实片长对得上。容差取
    ``max(声明*5%, 30 秒)``，与 ``repair_durations.py`` / ``verify_task_config.py``
    同一套约定，避免短卡上的比例容差被压成 0。

    注意：``declared`` 只用 ``video_duration_seconds``（真实片长），**不退回**
    ``watch_required_seconds`` —— 后者是门槛（常见是 0.85 倍，也可能是老师设的
    1200 秒固定值），拿它比会刚好把「1200 门槛 vs 1200 落库」的脏对放过去。

    :param declared_seconds: item 上没有片长时，由调用方从 task_config 查出来传入。
    """
    if not item.get("completed"):
        return False
    try:
        declared = float(declared_seconds) if declared_seconds is not None else float(item.get("video_duration_seconds") or 0)
        recorded = float(summary.get("duration_seconds") or 0)
    except (TypeError, ValueError):
        return False
    if declared <= 0 or recorded <= 0:
        return False
    return abs(recorded - declared) <= max(declared * 0.05, 30.0)


def _watch_readiness(item: dict[str, Any], declared_seconds: float | None = None) -> dict[str, Any]:
    summary = item.get("watch_summary") if isinstance(item.get("watch_summary"), dict) else {}
    if isinstance(summary, dict) and summary.get("supervision_mode") == "official_page_low":
        effective = float(summary.get("low_supervision_seconds") or 0)
        required = float(summary.get("low_supervision_required_seconds") or 0)
        ok = bool(summary.get("low_supervision_eligible")) and required > 0 and effective >= required
        return {"ok": ok, "detail": f"低监管有效观看 {effective:.0f}/{required:.0f} 秒"}
    if _completed_is_trustworthy(item, summary if isinstance(summary, dict) else {}, declared_seconds=declared_seconds):
        return {"ok": True, "detail": "播放器已判定完成（落库时长与 md 声明一致）"}
    effective_ratio = _watch_ratio(summary, "effective_watch_ratio")
    position_ratio = _watch_ratio(summary, "max_position_ratio")
    if effective_ratio is None or position_ratio is None:
        return {"ok": False, "detail": "没有完整观看记录"}
    parts: list[str] = []
    ok = True
    if effective_ratio < progress_store.WATCH_COMPLETE_EFFECTIVE_RATIO:
        ok = False
        parts.append(
            f"有效观看 {effective_ratio * 100:.0f}%（需 ≥{progress_store.WATCH_COMPLETE_EFFECTIVE_RATIO * 100:.0f}%）"
        )
    if position_ratio < progress_store.WATCH_COMPLETE_POSITION_RATIO:
        ok = False
        parts.append(
            f"最远位置 {position_ratio * 100:.0f}%（需 ≥{progress_store.WATCH_COMPLETE_POSITION_RATIO * 100:.0f}%）"
        )
    if not parts:
        return {"ok": True, "detail": f"有效观看 {effective_ratio * 100:.0f}%，最远位置 {position_ratio * 100:.0f}%"}
    return {"ok": False, "detail": "；".join(parts)}


def day_readiness(
    items: list[dict[str, Any]],
    fields: list[dict[str, Any]],
    task_config: dict[str, Any],
    day_key: str,
    field_days: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Structured pre-submit checklist shown before the self-check starts.

    提交口径（2026-10-25 起）：**做了几个就交几个**。

    清单只针对「已经保存过作业」的视频；没做的视频算「本次不提交」，既不是待办
    也不算缺交，因此不会把提交按钮卡住。少填几道题同样不挡提交，只在明细里标出。
    唯一的硬底线是「一个视频都没做」——那时没有可提交的内容。
     """
    day_fields = homework_field_scope.fields_for_day(fields, day_key, field_days) if day_key else list(fields)
    required_fields = [field for field in day_fields if not _is_summary_field(field)]
    generic = homework_field_scope.generic_fields(fields, field_days) if day_key else []
    generic_keys = {str(field.get("key") or "").strip() for field in generic}
    generic_required = [field for field in required_fields if str(field.get("key") or "").strip() in generic_keys]
    submitted = _submitted_items(items, task_config, day_fields)
    skipped_count = max(len(items) - len(submitted), 0)
    declared_by_url = _declared_seconds_by_url(task_config)
    per_item = [
        _item_readiness(
            item,
            homework_field_scope.fields_for_video(day_fields, str(item.get("url") or "")),
            task_config,
            declared_by_url,
        )
        for item in submitted
    ]

    missing_answers = [(one["video"], one["missing_fields"]) for one in per_item if one["missing_fields"]]
    watch_failed = [(one["video"], one["watch"]["detail"]) for one in per_item if not one["watch"]["ok"]]
    attachment_failed = [(one["video"], one["attachment_problems"]) for one in per_item if not one["attachments_ok"]]
    deadline = homework_deadline.status_for(task_config)

    total = sum(
        len(homework_field_scope.fields_for_video(required_fields, str(item.get("url") or "")))
        for item in submitted
    )

    if not submitted:
        scope_detail = f"还没有保存任何视频作业；本学习日共 {len(items)} 个视频，完成任意 1 个即可提交。"
        answers_detail = "暂无可提交内容。"
    else:
        scope_detail = f"本次提交 {len(submitted)} 个视频，本学习日共 {len(items)} 个视频，做几个交几个、不限数量。"
        if skipped_count:
            scope_detail += f"其余 {skipped_count} 个本次未提交，不算缺交，之后随时可补交。"
        if missing_answers:
            answers_detail = f"已完成 {len(submitted)} 个视频；其中 {len(missing_answers)} 个还有未填题目，不挡提交，可随时补写后再交。"
        else:
            answers_detail = f"已完成 {len(submitted)} 个视频，题目均已填写。"
    if generic_required:
        answers_detail += f"（全课程通用题目 {len(generic_required)} 道，随视频一起提交）"
    checks: list[dict[str, Any]] = [
        {
            "code": "scope",
            "label": "本次提交的视频",
            "passed": bool(submitted),
            "detail": scope_detail,
        },
        {
            "code": "answers",
            "label": f"题目填写情况（已完成视频共 {total} 道必填）",
            "passed": True,
            "detail": answers_detail,
        },
        {
            "code": "watch",
            "label": "已提交视频的观看达到标准",
            "passed": not watch_failed,
            "detail": "已提交视频均已达标" if not watch_failed else f"{len(watch_failed)} 个已提交视频未达标",
        },
        {
            "code": "attachments",
            "label": "附件文件完整",
            "passed": not attachment_failed,
            "detail": "无异常附件" if not attachment_failed else f"{len(attachment_failed)} 个视频附件异常",
        },
    ]
    if deadline.get("enabled"):
        checks.append(
            {
                "code": "deadline",
                "label": "未超过作业截止时间",
                "passed": not deadline.get("overdue"),
                "detail": deadline.get("remaining_text") or deadline.get("deadline_text"),
            }
        )

    return {
        "day_key": day_key,
        "day_label": video_items.day_label(day_key),
        "video_count": len(items),
        "submitted_video_count": len(submitted),
        "skipped_video_count": skipped_count,
        "required_field_count": len(required_fields),
        "course_field_count": len([field for field in fields if not _is_summary_field(field)]),
        "generic_field_count": len(generic_required),
        "generic_labels": [_field_label(field) for field in generic_required][:20],
        "required_labels": [_field_label(field) for field in required_fields],
        "checks": checks,
        "per_item": per_item,
        "missing_answers": missing_answers,
        "watch_failed": watch_failed,
        "attachment_failed": attachment_failed,
        "deadline": deadline,
        "ready": all(bool(check.get("passed")) for check in checks),
    }


def _watch_ratio(summary: Any, key: str) -> float | None:
    if not isinstance(summary, dict):
        return None
    value = summary.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    ratio = float(value)
    return ratio if math.isfinite(ratio) and 0 <= ratio <= 1 else None


def _answer_map(homework: dict[str, Any]) -> dict[str, str]:
    answers = homework.get("answers") if isinstance(homework.get("answers"), dict) else homework
    return {str(key): str(value or "").strip() for key, value in answers.items()} if isinstance(answers, dict) else {}


def _attachment_map(homework: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    attachments = homework.get("attachments") if isinstance(homework.get("attachments"), dict) else {}
    if not isinstance(attachments, dict):
        return {}
    result: dict[str, list[dict[str, Any]]] = {}
    for key, entries in attachments.items():
        if not isinstance(entries, list):
            continue
        cleaned = [entry for entry in entries if isinstance(entry, dict)]
        if cleaned:
            result[str(key)] = cleaned
    return result


def _field_label(field: dict[str, Any]) -> str:
    return str(field.get("label") or field.get("key") or "").strip()


# S07 自查守卫（services/codex_input_index.py）认四种题号：`第 N 题`、
# `STUDENT_ANSWER_START/END:Tnnn` 标记、STUDYCHECK_EVAL_V1 评分块里的
# task_id，以及 Markdown 标题里的 P 编号（`# P001`，2026-12-10 樊浩轩
# 报告补上：单条任务作业 MD 只有 P 编号标题）。提交 MD 以前四者一个都
# 没有（只有“第 N 讲”与“视频 N”），自查在调 Codex 之前就以
# incomplete_input_index 失败（2026-12-01 真机 S07）。
# 这里按索引器的原样格式补齐前两种：题面行带“第 N 题”（有 T 卡号时前缀
# T 编号），答案包进 STUDENT_ANSWER 标记。评分块不补：生成器手里没有评分
# 口径（task_config 刻意不含 STUDYCHECK_EVAL_V1 载荷，见
# task_config_generate.generate_local_config），且前两种任一已足够让守卫
# 通过；伪造一个只有 task_id 的空评分块反而会误导 Codex。
_TASK_ID_FROM_KEY_RE = re.compile(r"^(T\d+)_")
_QUESTION_INDEX_FROM_KEY_RE = re.compile(r"_q(\d+)$")
_QUESTION_NUMBER_IN_LABEL_RE = re.compile(r"第\s*\d+\s*题")


def _task_id_from_field_key(key: str) -> str:
    """Field key `{card_id}_q{n}` / `{card_id}_work{n}` 里的 T 卡号。"""
    match = _TASK_ID_FROM_KEY_RE.match(key)
    return match.group(1) if match else ""


def _question_number_from_field_key(key: str, fallback: int) -> int:
    """题序：优先 key 尾缀 `_q{n}`，否则用本视频内的渲染序。

    `_work{n}`（实践作业）不用尾缀数字：同一卡的 q 题与 work 项会撞号，
    work 项按渲染序顺延。
    """
    match = _QUESTION_INDEX_FROM_KEY_RE.search(key)
    if match:
        try:
            number = int(match.group(1))
        except ValueError:
            number = 0
        if number > 0:
            return number
    return fallback


def _question_heading(label: str, task_id: str, question_number: int) -> str:
    """题面行：`T001 第 1 题：<label>`；label 自带“第 N 题”时不再重复加。"""
    prefix = ""
    if task_id:
        prefix += f"{task_id} "
    if not _QUESTION_NUMBER_IN_LABEL_RE.search(label):
        prefix += f"第 {question_number} 题："
    return f"**{prefix}{label}：**"


def _attachment_text(entry: dict[str, Any]) -> str:
    file_name = str(entry.get("file_name") or entry.get("saved_name") or "未命名附件")
    saved_path = str(entry.get("saved_path") or "")
    size = entry.get("size")
    try:
        size_text = f"，{int(size)} bytes" if int(size or 0) > 0 else ""
    except Exception:
        size_text = ""
    return f"{file_name}（{saved_path}{size_text}）" if saved_path else f"{file_name}{size_text}"


def _day_number(day_key: str) -> int:
    match = re.search(r"(\d{1,3})", day_key)
    return int(match.group(1)) if match else 0


def _day_dir_from_items(items: list[dict[str, Any]], day_key: str) -> Path:
    for item in items:
        task_dir_text = str(item.get("task_dir") or "").strip()
        if task_dir_text:
            return path_context.resolve_task_path(task_dir_text).resolve().parent
    raise RuntimeError(f"没有找到 {video_items.day_label(day_key)} 的任务目录，请先下载或刷新该天视频。")


def _resolve_day_dir(course: dict[str, Any], items: list[dict[str, Any]], day_key: str) -> Path:
    """把提交文件放到该天视频真正所在的目录里。

    历史课程的目录名可能和重新识别出来的天数不一致（例如 ``第一天`` 曾被当成
    day01），此时按“视频实际在哪”落盘，提交文件才不会跑到别的天的目录里。
    """
    from learning import file_locator

    course_root_text = str(course.get("download_dir") or "").strip()
    if course_root_text:
        course_root = path_context.resolve_task_path(course_root_text).resolve()
        resolved = file_locator.day_video_dir(course, day_key, course_root)
        if resolved != course_root:
            return resolved
    return _day_dir_from_items(items, day_key)


def _watch_line(item: dict[str, Any]) -> str:
    summary = item.get("watch_summary") if isinstance(item.get("watch_summary"), dict) else {}
    ratio = summary.get("effective_watch_ratio")
    ratio_text = f"{float(ratio) * 100:.0f}%" if isinstance(ratio, int | float) else "未记录"
    max_position_ratio = summary.get("max_position_ratio")
    max_position_text = f"{float(max_position_ratio) * 100:.0f}%" if isinstance(max_position_ratio, int | float) else "未记录"
    return (
        f"- 视频 {int(item.get('video_number') or item.get('index') or 0)}《{item.get('title') or '未命名视频'}》："
        f"有效观看比例 {ratio_text}，最远观看位置 {max_position_text}。"
    )


def _is_summary_field(field: dict[str, Any]) -> bool:
    text = (str(field.get("key") or "") + " " + _field_label(field)).lower()
    return any(marker in text for marker in ("总结", "summary", "收获", "下一次"))


def _homework_sections(item: dict[str, Any], fields: list[dict[str, Any]], task_config: dict[str, Any]) -> list[str]:
    homework = _load_homework_json(item, task_config)
    answers = _answer_map(homework)
    attachments = _attachment_map(homework)
    lines = [
        f"### 视频 {int(item.get('video_number') or item.get('index') or 0)}：{item.get('title') or '未命名视频'}",
        "",
    ]
    if not answers and not attachments:
        lines.extend(["未保存本视频作业。", ""])
        return lines
    rendered = 0
    for field in fields:
        if _is_summary_field(field):
            continue
        key = str(field.get("key") or "").strip()
        if not key:
            continue
        rendered += 1
        label = _field_label(field)
        value = answers.get(key, "").strip()
        field_attachments = attachments.get(key, [])
        task_id = _task_id_from_field_key(key)
        question_number = _question_number_from_field_key(key, rendered)
        heading = _question_heading(label, task_id, question_number)
        if value:
            lines.extend([heading, ""])
            if task_id:
                lines.extend(
                    [
                        f"<!-- STUDENT_ANSWER_START:{task_id} -->",
                        value,
                        f"<!-- STUDENT_ANSWER_END:{task_id} -->",
                        "",
                    ]
                )
            else:
                lines.extend([value, ""])
        else:
            lines.extend([f"{heading} {('见附件' if field_attachments else '未填写')}", ""])
        if field_attachments:
            lines.append("附件：")
            lines.extend(f"- {_attachment_text(entry)}" for entry in field_attachments)
            lines.append("")
    # 课程重新解析后题号（field key）会变，学生填过的答案会「对不上号」。
    # 这些内容不能静默消失：学生看到的是「明明填了却说缺少答案」（2026-11-20
    # 方梓霖现场）。原样附在后面并明确告诉判分方「不是没填」。
    current_keys = {str(field.get("key") or "").strip() for field in fields}
    leftovers = [
        (key, value)
        for key, value in answers.items()
        if key not in current_keys and str(value or "").strip()
    ]
    if leftovers:
        lines.extend([
            f"> 说明：本视频另有 {len(leftovers)} 条历史答案，题号与当前任务文件对不上"
            "（课程重新解析过），已原样保留。**不得据此判定「缺少答案」**。",
            "",
        ])
        for key, value in leftovers[:10]:
            lines.append(f"> - {key}：{str(value)[:200]}")
        lines.append("")
    return lines


def _summary_sections(items: list[dict[str, Any]], fields: list[dict[str, Any]], task_config: dict[str, Any]) -> list[str]:
    summary: dict[str, str] = {}
    for item in items:
        homework = _load_homework_json(item, task_config)
        answers = _answer_map(homework)
        for field in fields:
            key = str(field.get("key") or "")
            if _is_summary_field(field):
                value = answers.get(key, "").strip()
                if value and key not in summary:
                    summary[key] = value
    if not summary:
        return []
    lines = ["## 当天总结", ""]
    for field in fields:
        key = str(field.get("key") or "")
        if key in summary:
            lines.extend([f"### {_field_label(field)}", "", summary[key], ""])
    return lines


def _mark_stale_docx(submit_dir: Path, day_prefix: str) -> list[str]:
    renamed: list[str] = []
    for docx_path in submit_dir.glob(f"{day_prefix}_*.docx"):
        stale_path = docx_path.with_suffix(docx_path.suffix + ".stale")
        counter = 1
        while stale_path.exists():
            stale_path = docx_path.with_name(f"{docx_path.name}.stale{counter}")
            counter += 1
        try:
            docx_path.rename(stale_path)
        except OSError:
            # 旧 docx 正被 Word / WPS 打开时 rename 会 Errno 13；
            # 一个过期副本不该把整次自查拦死，跳过即可。
            continue
        renamed.append(str(stale_path))
    return renamed


def _explicit_selected_ids(video_ids: list[str] | None) -> set[str] | None:
    """把「没传 video_ids」和「传了一个空列表」严格分开。

    * ``None``：老界面 / 整天口径，返回 ``None`` 表示不按 id 过滤；
    * ``["video-1", ...]``：只把这几张卡纳入本次范围；
    * ``[]``（或全是空白）：学生在多选面板里把勾选全取消了 —— 必须直接报错。

    第三种情况曾经和第一种共用 ``if selected_ids:`` 一个分支，结果学生取消
    全部勾选后仍然按整天提交了所有卡（2026-11-04 修过一次，后来在多选/单选
    合并入口里又退化回去）。这类「静默扩大范围」的 bug 不会有任何报错，
    只能靠这道显式校验挡住。
    """
    if video_ids is None:
        return None
    selected = {str(value).strip() for value in video_ids if str(value).strip()}
    if not selected:
        raise RuntimeError("请至少选择一张作业卡后再自查提交。")
    return selected


_SELECTION_MISSING_MSG = "没有找到当前选择的视频作业"


def _filter_day_items_by_selection(
    day_items: list[dict[str, Any]],
    id_by_item: dict[int, str],
    selected_ids: set[str],
    day_key: str,
) -> list[dict[str, Any]]:
    """按勾选缩小到「这一天里被选中的那几张卡」。

    关键点：勾选里有不属于这一天的卡（或已经不存在）时必须**报错**。
    以前的写法是「过滤后还剩至少一张就继续」，于是学生勾了第 1 天两张 +
    第 2 天一张，第 2 天那张被默默丢掉，界面照旧显示「自查通过」——学生
    以为交了三张，实际只交了两张，谁都没收到提示。少交作业比报错难查得多。

    两种情况共用同一句前缀（``没有找到当前选择的视频作业``），方便前端按文案
    做统一提示；后半句再说清是「一张都不属于这天」还是「其中几张不属于」。
    """
    matched = [item for item in day_items if id_by_item.get(id(item), "") in selected_ids]
    if not matched:
        raise RuntimeError(f"{_SELECTION_MISSING_MSG}，请刷新学习任务后重试。")
    found = {id_by_item.get(id(item), "") for item in matched}
    missing = sorted(selected_ids - found)
    if missing:
        raise RuntimeError(
            f"{_SELECTION_MISSING_MSG}：勾选里的 {('、'.join(missing))} 不属于"
            f"{video_items.day_label(day_key)}（可能已经被移动或删除），"
            "请刷新学习任务后重新勾选。"
        )
    return matched


def regenerate_day_submission(
    markdown_path: Path,
    day_key: str,
    video_id: str = "",
    video_ids: list[str] | None = None,
) -> dict[str, Any]:
    if not day_key or day_key == video_items.LEARNING_ALL_DAYS_KEY:
        raise RuntimeError("请先选择具体天数。Codex 自查范围与学习范围相同。")
    markdown_path = markdown_path.resolve()
    course = _course_for_markdown(markdown_path)
    task_config = _task_config_for_course(markdown_path, course)
    items_dict = course.get("items") if isinstance(course.get("items"), dict) else {}
    # items 是 {video_id: item} 的字典，item 自身不一定带 id 字段；
    # 自查范围要和提交范围对上，必须把 key 也当成 id 的来源。
    id_by_item: dict[int, str] = {
        id(value): str(value.get("id") or key)
        for key, value in items_dict.items()
        if isinstance(value, dict)
    }
    day_items = [
        item
        for item in items_dict.values()
        if isinstance(item, dict) and str(item.get("day_key") or "") == day_key
    ]
    selected_video_id = str(video_id or "").strip()
    if selected_video_id:
        day_items = [
            item for item in day_items
            if id_by_item.get(id(item), "") == selected_video_id
        ]
        if not day_items:
            raise RuntimeError("没有找到当前选择的视频作业，请刷新学习任务后重试。")
    # 多选提交：「做了几个就交几个」，只把勾选的卡纳入本次提交范围。
    # ``None`` 才是整天口径；空列表必须报错，不能退回整天（详见 ``_explicit_selected_ids``）。
    selected_ids = _explicit_selected_ids(video_ids)
    if selected_ids is not None:
        day_items = _filter_day_items_by_selection(day_items, id_by_item, selected_ids, day_key)
    inactive_items = [
        item
        for item in day_items
        if not item.get("active", True)
        or video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason"))
    ]
    items = [
        item
        for item in day_items
        if item.get("active", True)
        and not video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason"))
    ]
    if not items:
        raise RuntimeError(f"没有找到 {video_items.day_label(day_key)} 的视频任务，请先导入 md 并刷新学习清单。")
    items.sort(key=lambda item: int(item.get("video_number") or item.get("index") or 0))

    day_dir = _resolve_day_dir(course, items, day_key)
    submit_dir = day_dir / "05_submit"
    day_num = _day_number(day_key)
    day_prefix = f"Day{day_num:02d}" if day_num else runtime_utils.safe_filename(day_key)
    # 课程目录经常是只读的（md 从微信目录 / 只读盘 / 受保护目录导入），而
    # 「正式提交作业.md」只是给学生确认的副本，不是判定依据。写不进去就落到
    # user_data 下的兜底目录——绝不因为一个目录权限把整次自查拦死：
    # 学生侧只会看到 `[Errno 13] Permission denied`，连哪个文件都不知道，无法自救。
    submit_dir_fallback = False
    write_warnings: list[str] = []
    try:
        submit_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        submit_dir = path_context.REPORTS_DIR / "fallback_submit" / runtime_utils.safe_filename(day_prefix)
        submit_dir.mkdir(parents=True, exist_ok=True)
        submit_dir_fallback = True
        write_warnings.append(f"课程目录不可写（{exc}），正式提交稿已改存到 {submit_dir}")
    submit_md = submit_dir / f"{day_prefix}_正式提交作业.md"
    # 标记旧 docx 过期只是清理动作：目录里有被 Word 占用的文件（OSError /
    # PermissionError）时，绝不能让它把整次自查拦死。清理失败就跳过，
    # 旧 docx 顶多是"看起来没过期"，不影响学生把作业交上来。
    try:
        stale_docx = _mark_stale_docx(submit_dir, day_prefix)
    except OSError as exc:
        stale_docx = []
        write_warnings.append(f"旧提交稿标记过期失败（{exc}），已跳过，不影响本次自查")

    fields = list(task_config.get("homework_fields") or [])
    field_days = homework_field_scope.resolve_field_days(
        homework_field_scope.read_markdown_text(markdown_path),
        fields,
        default_day_key=day_key,
    )
    day_fields = homework_field_scope.fields_for_day(fields, day_key, field_days)
    validation_issues = validate_day_submission(items, fields, task_config, day_key=day_key, field_days=field_days)
    course_title = str(task_config.get("course_title") or runtime_utils.assignment_name_from_markdown_path(markdown_path))
    generated_at = runtime_utils.now_text()
    submitted = _submitted_items(items, task_config, day_fields, skip_unchanged_passed=True)
    submitted_refs = {id(item) for item in submitted}
    unchanged = [
        item
        for item in _submitted_items(items, task_config, day_fields)
        if id(item) not in submitted_refs
    ]
    if not submitted:
        if unchanged:
            previous_submission_ids = sorted({
                str(_read_self_check_state(item, task_config).get("submission_id") or "").strip()
                for item in unchanged
                if str(_read_self_check_state(item, task_config).get("submission_id") or "").strip()
            })
            # 本次真的没有新内容：已经通过、且一个字都没改。不重判、不算失败。
            return {
                "ok": True,
                "unchanged_only": True,
                "day_dir": str(day_dir),
                "submit_dir": str(submit_dir),
                "unchanged_video_count": len(unchanged),
                "unchanged_video_ids": [
                    id_by_item.get(id(item), "") for item in unchanged if id_by_item.get(id(item), "")
                ],
                "previous_submission_ids": previous_submission_ids,
                "message": (
                    "这些视频上次已经自查通过，之后内容没有改动，本次不需要重复自查。"
                    "要重新检查，请先修改答案或附件。"
                ),
            }
        raise RuntimeError(
            f"{video_items.day_label(day_key)} 还没有保存任何视频作业。"
            "请至少完成 1 个视频的作业并保存，再开始自查。"
        )
    skipped = [item for item in items if id(item) not in submitted_refs]

    lines = [
        f"# {day_prefix} 正式提交作业",
        "",
        f"- 课程：{course_title}",
        f"- 天数：{video_items.day_label(day_key)}",
        f"- 本次提交视频数量：{len(submitted)}",
        f"- 本学习日视频总数：{len(items)}",
        f"- 本次未提交视频数量：{len(skipped)}（不计入缺交，不要求补齐）",
        f"- 已排除失效视频数量：{len(inactive_items)}",
        f"- 生成时间：{generated_at}",
        "- 生成方式：软件把「已保存作业的视频」汇总成这一份提交材料，做了几个就交几个；"
        "每次自查前都会覆盖更新。",
        "",
        "## 观看日志汇总（仅已提交视频）",
        "",
    ]
    lines.extend(_watch_line(item) for item in submitted)
    lines.extend(["", "## 本次提交范围", ""])
    required_fields = [field for field in day_fields if not _is_summary_field(field)]
    course_fields = [field for field in fields if not _is_summary_field(field)]
    lines.append(
        f"本次提交包含 **{len(submitted)}** 个已保存作业的视频，涉及必填题 {len(required_fields)} 道。"
        f"其余 {len(skipped)} 个视频本次没有提交，属于「还没开始」，"
        "不计入缺交，也不影响本次评分；之后做完可以再次提交覆盖。"
    )
    lines.append("")
    lines.extend(["## 每条视频作业汇总", ""])
    for item in submitted:
        lines.extend(_homework_sections(item, homework_field_scope.fields_for_video(day_fields, str(item.get("url") or "")), task_config))
    if skipped:
        lines.extend(["## 本次未提交的视频（不计入缺交）", ""])
        for item in skipped:
            number = int(item.get("video_number") or item.get("index") or 0)
            lines.append(f"- 视频 {number}：{item.get('title') or '未命名视频'}")
        lines.append("")
    lines.extend(_summary_sections(submitted, fields, task_config))
    lines.extend(
        [
            "## 学生确认",
            "",
            f"我确认以上内容来自 {video_items.day_label(day_key)} 当前保存的学习记录和作业答案。",
            "",
        ]
    )
    body = "\n".join(lines).strip() + "\n"
    try:
        submit_md.write_text(body, encoding="utf-8")
    except OSError as exc:
        if submit_dir_fallback:
            raise RuntimeError(
                f"无法写入正式提交稿 {submit_md}（{exc}）。请关闭占用该目录的程序后重试。"
            ) from exc
        # 课程目录写不进，落到 user_data 兜底目录再写一次；仍要让学生把作业交上去。
        submit_dir = path_context.REPORTS_DIR / "fallback_submit" / runtime_utils.safe_filename(day_prefix)
        submit_dir.mkdir(parents=True, exist_ok=True)
        submit_md = submit_dir / f"{day_prefix}_正式提交作业.md"
        submit_md.write_text(body, encoding="utf-8")
        submit_dir_fallback = True
        write_warnings.append(f"原提交目录不可写（{exc}），已改存到 {submit_md}")
    return {
        "ok": True,
        "day_dir": str(day_dir),
        "submit_dir": str(submit_dir),
        "submit_markdown": str(submit_md),
        "submit_dir_fallback": submit_dir_fallback,
        "write_warnings": write_warnings,
        "stale_docx": stale_docx,
        "video_count": len(items),
        "submitted_video_count": len(submitted),
        "submitted_video_ids": [id_by_item.get(id(item), "") for item in submitted if id_by_item.get(id(item), "")],
        # 自查只该看这批目录。以前只给了 video_id，Codex 仍会读到同一天
        # 其它视频目录里"上次已通过"的旧答案，于是翻旧账、误报。
        "submitted_task_dirs": [
            str(item.get("task_dir") or "") for item in submitted if str(item.get("task_dir") or "")
        ],
        "skipped_video_count": len(skipped),
        "inactive_video_count": len(inactive_items),
        "total_video_count": len(day_items),
        "validation_issues": validation_issues,
        "field_scope": homework_field_scope.scope_report(fields, field_days),
        "day_field_count": len(required_fields),
        "course_field_count": len(course_fields),
        "deadline": homework_deadline.status_for(task_config),
        "generated_at": generated_at,
        # 提交记录要能说明「学生学到第几张」和「每题答了什么」：
        # 云端综合进度靠 progress_marker，教师后台逐卡看答案靠 answers。
        "progress_marker": _progress_marker(submitted, id_by_item, task_config, len(items_dict), course),
        "submitted_answers": _submitted_answers(submitted, task_config, id_by_item),
    }


def course_day_readiness(
    markdown_path: Path,
    day_key: str,
    video_id: str = "",
    video_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Course-level entry point used by the desktop UI before running a self-check.

    ``video_ids`` 是 web 端多选面板用的口径（``None`` = 老的整天/单卡口径）。
    这个形参曾经漏加，而 ``web_desktop/actions.py`` 一直按 4 个位置参数调用，
    于是每次自查前置检查都抛 ``TypeError``——学生点「开始自查」直接失败。
    """
    if not day_key or day_key == video_items.LEARNING_ALL_DAYS_KEY:
        raise RuntimeError("请先选择具体天数。")
    markdown_path = markdown_path.resolve()
    course = _course_for_markdown(markdown_path)
    task_config = _task_config_for_course(markdown_path, course)
    items_dict = course.get("items") if isinstance(course.get("items"), dict) else {}
    selected_video_id = str(video_id or "").strip()
    # 多选与单选合并成一个「要看哪些卡」的集合；``None`` 代表整天。
    # 空列表不是整天：学生取消全部勾选后条件清单还照整天算，等于没拦。
    wanted = _explicit_selected_ids(video_ids) or set()
    if selected_video_id:
        wanted.add(selected_video_id)
    items = [
        item
        for item in items_dict.values()
        if isinstance(item, dict)
        and str(item.get("day_key") or "") == day_key
        and item.get("active", True)
        and not video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason"))
    ]
    if wanted:
        id_by_item = {
            id(value): str(value.get("id") or key).strip()
            for key, value in items_dict.items()
            if isinstance(value, dict)
        }
        # 与 regenerate_day_submission 共用同一套「勾了哪几张」判定：混进别的
        # 学习日的卡要当场报错，不能静默丢掉（条件清单与实际提交必须看同一批卡）。
        items = _filter_day_items_by_selection(items, id_by_item, wanted, day_key)
    items.sort(key=lambda item: int(item.get("video_number") or item.get("index") or 0))
    fields = list(task_config.get("homework_fields") or [])
    field_days = homework_field_scope.resolve_field_days(
        homework_field_scope.read_markdown_text(markdown_path),
        fields,
        default_day_key=day_key,
    )
    return day_readiness(items, fields, task_config, day_key, field_days)
