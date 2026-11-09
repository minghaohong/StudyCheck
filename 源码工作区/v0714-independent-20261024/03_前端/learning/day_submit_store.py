from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

from learning import homework_deadline, homework_field_scope, homework_store, progress_store, video_items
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
            "progress_marker": _progress_marker(submitted, id_by_item, len(items_dict)),
            "submitted_answers": _submitted_answers(submitted, task_config, id_by_item),
            "submitted_video_ids": [id_by_item.get(id(item), "") for item in submitted if id_by_item.get(id(item), "")],
        }
    except Exception:
        return {"progress_marker": {}, "submitted_answers": {}, "submitted_video_ids": []}


def _progress_marker(
    submitted: list[dict[str, Any]],
    id_by_item: dict[int, str],
    course_card_count: int,
) -> dict[str, Any]:
    """本次提交的进度标记：以编号最大的一张卡为准，供云端与教师端核对综合进度。"""
    if not submitted:
        return {}
    last = max(submitted, key=lambda item: int(item.get("video_number") or item.get("index") or 0))
    position = int(last.get("video_number") or last.get("index") or 0)
    return {
        "video_id": id_by_item.get(id(last), ""),
        "position_index": position,
        "submitted_episode": position,
        "submitted_card_count": len(submitted),
        "course_card_count": course_card_count,
        "total_episodes": course_card_count,
    }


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
    course_key = runtime_utils.learning_course_key(markdown_path)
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
                return candidate
        raise RuntimeError("没有找到当前 md 的学习记录，请先导入 md 并刷新学习清单。")
    return course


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
    return {}


def _homework_json_candidates(item: dict[str, Any], task_config: dict[str, Any]) -> list[Path]:
    """Return the canonical homework JSON and the supported 1.4 legacy fallback."""
    task_dir_text = str(item.get("task_dir") or "").strip()
    if not task_dir_text:
        return []
    task_dir = path_context.normalize_runtime_path(task_dir_text)
    output_files = homework_store.output_files_from_config(task_config)
    configured_homework_dir = homework_store.homework_dir_from_config(
        task_config,
        task_dir,
        safe_filename=runtime_utils.safe_filename,
    )
    configured_json = configured_homework_dir / output_files["json"]
    candidates: list[Path] = [configured_json]
    legacy_json = configured_homework_dir / "student_work.json"
    if legacy_json != configured_json:
        candidates.append(legacy_json)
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
        task_dir = path_context.normalize_runtime_path(task_dir_text)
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
    if path is None or not content_hash:
        return False
    payload = {
        "passed": True,
        "content_sha256": content_hash,
        "checked_at": runtime_utils.now_text(),
        "submission_id": str(submission_id or ""),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def mark_day_self_check_passed(
    markdown_path: Path,
    day_key: str,
    video_ids: list[str] | None = None,
    submission_id: str = "",
) -> list[str]:
    """自查通过后，记下「这批视频是带着什么内容通过的」。

    下次提交同一天时，内容没改的视频会整条跳过，不再被拉进自查重判
    （「翻旧账」）；改过的视频指纹变了，会照常重新核验。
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
    wanted = {str(value) for value in (video_ids or []) if str(value)}
    marked: list[str] = []
    for key, item in items_dict.items():
        if not isinstance(item, dict) or str(item.get("day_key") or "") != day_key:
            continue
        video_id = str(item.get("id") or key)
        if wanted and video_id not in wanted:
            continue
        video_fields = homework_field_scope.fields_for_video(day_fields, str(item.get("url") or ""))
        if mark_self_check_passed(
            item, task_config, submission_id=submission_id, video_fields=video_fields
        ):
            marked.append(video_id)
    return marked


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


def _item_readiness(item: dict[str, Any], day_fields: list[dict[str, Any]], task_config: dict[str, Any]) -> dict[str, Any]:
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
    entry["watch"] = _watch_readiness(item)
    return entry


def _watch_readiness(item: dict[str, Any]) -> dict[str, Any]:
    summary = item.get("watch_summary") if isinstance(item.get("watch_summary"), dict) else {}
    if isinstance(summary, dict) and summary.get("supervision_mode") == "official_page_low":
        effective = float(summary.get("low_supervision_seconds") or 0)
        required = float(summary.get("low_supervision_required_seconds") or 0)
        ok = bool(summary.get("low_supervision_eligible")) and required > 0 and effective >= required
        return {"ok": ok, "detail": f"低监管有效观看 {effective:.0f}/{required:.0f} 秒"}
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
    per_item = [
        _item_readiness(item, homework_field_scope.fields_for_video(day_fields, str(item.get("url") or "")), task_config)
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
            return path_context.normalize_runtime_path(task_dir_text).resolve().parent
    raise RuntimeError(f"没有找到 {video_items.day_label(day_key)} 的任务目录，请先下载或刷新该天视频。")


def _resolve_day_dir(course: dict[str, Any], items: list[dict[str, Any]], day_key: str) -> Path:
    """把提交文件放到该天视频真正所在的目录里。

    历史课程的目录名可能和重新识别出来的天数不一致（例如 ``第一天`` 曾被当成
    day01），此时按“视频实际在哪”落盘，提交文件才不会跑到别的天的目录里。
    """
    from learning import file_locator

    course_root_text = str(course.get("download_dir") or "").strip()
    if course_root_text:
        course_root = path_context.normalize_runtime_path(course_root_text).resolve()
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
    for field in fields:
        if _is_summary_field(field):
            continue
        key = str(field.get("key") or "").strip()
        if not key:
            continue
        label = _field_label(field)
        value = answers.get(key, "").strip()
        field_attachments = attachments.get(key, [])
        lines.extend([f"**{label}：** {value or ('见附件' if field_attachments else '未填写')}", ""])
        if field_attachments:
            lines.append("附件：")
            lines.extend(f"- {_attachment_text(entry)}" for entry in field_attachments)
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
        docx_path.rename(stale_path)
        renamed.append(str(stale_path))
    return renamed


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
    selected_ids = {str(value).strip() for value in (video_ids or []) if str(value).strip()}
    if selected_ids:
        day_items = [
            item for item in day_items
            if id_by_item.get(id(item), "") in selected_ids
        ]
        if not day_items:
            raise RuntimeError("没有找到本次勾选的视频作业，请刷新学习任务后重试。")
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
    submit_dir.mkdir(parents=True, exist_ok=True)
    day_num = _day_number(day_key)
    day_prefix = f"Day{day_num:02d}" if day_num else runtime_utils.safe_filename(day_key)
    submit_md = submit_dir / f"{day_prefix}_正式提交作业.md"
    stale_docx = _mark_stale_docx(submit_dir, day_prefix)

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
                "submit_dir": str(day_dir / "05_submit"),
                "submitted_video_count": 0,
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
    submit_md.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return {
        "ok": True,
        "day_dir": str(day_dir),
        "submit_dir": str(submit_dir),
        "submit_markdown": str(submit_md),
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
        "progress_marker": _progress_marker(submitted, id_by_item, len(items_dict)),
        "submitted_answers": _submitted_answers(submitted, task_config, id_by_item),
    }


def course_day_readiness(
    markdown_path: Path,
    day_key: str,
    video_id: str = "",
) -> dict[str, Any]:
    """Course-level entry point used by the desktop UI before running a self-check."""
    if not day_key or day_key == video_items.LEARNING_ALL_DAYS_KEY:
        raise RuntimeError("请先选择具体天数。")
    markdown_path = markdown_path.resolve()
    course = _course_for_markdown(markdown_path)
    task_config = _task_config_for_course(markdown_path, course)
    items_dict = course.get("items") if isinstance(course.get("items"), dict) else {}
    selected_video_id = str(video_id or "").strip()
    items = [
        item
        for item_id, item in items_dict.items()
        if isinstance(item, dict)
        and str(item.get("day_key") or "") == day_key
        and item.get("active", True)
        and not video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason"))
        and (not selected_video_id or str(item.get("id") or item_id) == selected_video_id)
    ]
    if selected_video_id and not items:
        raise RuntimeError("没有找到当前选择的视频作业，请刷新学习任务后重试。")
    items.sort(key=lambda item: int(item.get("video_number") or item.get("index") or 0))
    fields = list(task_config.get("homework_fields") or [])
    field_days = homework_field_scope.resolve_field_days(
        homework_field_scope.read_markdown_text(markdown_path),
        fields,
        default_day_key=day_key,
    )
    return day_readiness(items, fields, task_config, day_key, field_days)
