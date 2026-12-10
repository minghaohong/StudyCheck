from __future__ import annotations

import base64
import json
import re
import uuid
import zipfile
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover - optional dependency in source mode
    PdfReader = None


REVIEW_DOC_KEYWORDS = (
    "评审书",
    "评审",
    "审核",
    "自查",
    "要求",
    "规则",
    "评分",
    "说明",
    "任务",
    "rubric",
    "review",
    "check",
    "requirement",
)
REVIEW_DOC_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".md",
    ".txt",
    ".rtf",
    ".wps",
    ".xls",
    ".xlsx",
}
CODEX_TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".json",
    ".xml",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".ts",
    ".py",
    ".m",
    ".zmx",
    ".seq",
    ".cfg",
    ".ini",
    ".log",
}
CODEX_DOCUMENT_EXTENSIONS = CODEX_TEXT_EXTENSIONS | {".pdf", ".docx"}
CODEX_BINARY_EVIDENCE_EXTENSIONS = {".ppt", ".pptx"}
VIDEO_MEDIA_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".webm",
    ".flv",
    ".mov",
    ".avi",
    ".m4v",
}
LEARNING_IMAGE_ASSET_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
INTERNAL_DIR_NAMES = {".codex_self_check", "__pycache__"}
INTERNAL_FILE_NAMES = {
    "download_log.txt",
    "task_config.json",
    "video_index.json",
    "rules_index.md",
}
EVIDENCE_FILE_NAMES = {
    "task.json",
    "video_notes.md",
    "watch_log.json",
    "self_check_report.json",
    "submission_manifest.json",
}
SUBMIT_DIR_NAME = "05_submit"
HOMEWORK_DIR_NAME = "homework"

# P1-1：单文件摘录上限。20 题提交 MD 约 1.1 万字，旧值 5000 会在第 9 题
# “关键操作”处截断、10–20 题直接缺失，Codex 拿半份材料判 failed。
PER_FILE_MAX_CHARS = 20000

QUESTION_NUMBER_RE = re.compile(r"第\s*(\d+)\s*题")

# P 编号标题（2026-12-10 樊浩轩报告，黑马 C 语言 157 题，v0.12.1）：
# 单条任务作业 MD 由 learning/homework_store.py 生成，标题行是
# ``# P001 关键字``、字段行是 ``## <label>``，既无“第 N 题”、也无 T 编号、
# 也无评分块，旧守卫报 no_recognizable_question_ids，自查在调 Codex 之前
# 就以 incomplete_input_index 失败。只认 Markdown 标题（``^#{1,6}``）：
# 正文里顺便提到 P001 不是题目，不能凭空生成题号。
P_HEADING_RE = re.compile(r"^#{1,6}\s+P(\d+)\b", re.MULTILINE)

# 逐集 MD（P001/T001 格式）：每题以 STUDENT_ANSWER_START/END:Tnnn 标记答案
# 区，并在题后附一个 STUDYCHECK_EVAL_V1 评分块（urlsafe base64 的 JSON，
# 内含 task_id:"Tnnn"）。这类 MD 一个“第 N 题”都没有，旧守卫只数第 N 题，
# 截掉 121/143 题仍报 complete=True，静默送 Codex。
TASK_ID_RE = re.compile(r"STUDENT_ANSWER_(?:START|END):(T\d+)")
EVAL_BLOCK_RE = re.compile(r"STUDYCHECK_EVAL_V1:")
# 评分块载荷是 urlsafe base64；它后面紧跟 HTML 注释收尾 "-->"，而 "-" 本身
# 也是 urlsafe 字符，所以用 (?=-->|\s|$) 截断，不直接把 "-" 排除在外。
EVAL_PAYLOAD_RE = re.compile(r"STUDYCHECK_EVAL_V1:([A-Za-z0-9_=\-]+?)(?=-->|\s|$)")


def extract_question_numbers(text: str) -> list[int]:
    """Return sorted question numbers (第 N 题) found in ``text``."""
    return sorted({int(match) for match in QUESTION_NUMBER_RE.findall(text or "")})


def extract_p_question_numbers(text: str) -> list[int]:
    """Return sorted P numbers (``# P001`` headings) found in ``text``.

    Only Markdown headings count: a bare ``P001`` mention in body text is
    not a question and must not create a phantom id.
    """
    return sorted({int(match) for match in P_HEADING_RE.findall(text or "")})


def _task_id_sort_key(task_id: str) -> tuple[int, str]:
    digits = re.sub(r"\D", "", task_id)
    return (int(digits) if digits else 0, task_id)


def _eval_task_ids(text: str) -> list[str]:
    """Best-effort task_ids decoded from STUDYCHECK_EVAL_V1 payloads."""
    ids: list[str] = []
    for match in EVAL_PAYLOAD_RE.finditer(text or ""):
        payload = match.group(1)
        try:
            raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            continue
        task_id = data.get("task_id") if isinstance(data, dict) else None
        if isinstance(task_id, str) and re.fullmatch(r"T\d+", task_id):
            ids.append(task_id)
    return sorted(set(ids), key=_task_id_sort_key)


def extract_task_ids(text: str) -> list[str]:
    """Return sorted T task ids (T001…) found in ``text``.

    Two sources describe the same questions in the real 143-question MD:
    ``STUDENT_ANSWER_START/END:Tnnn`` markers and the ``task_id`` inside
    each ``STUDYCHECK_EVAL_V1`` block. Either source alone is enough.
    """
    ids = set(TASK_ID_RE.findall(text or ""))
    ids.update(_eval_task_ids(text or ""))
    return sorted(ids, key=_task_id_sort_key)


def count_eval_blocks(text: str) -> int:
    """Return how many STUDYCHECK_EVAL_V1 blocks ``text`` contains."""
    return len(EVAL_BLOCK_RE.findall(text or ""))


def format_task_id_ranges(task_ids: list[str]) -> str:
    """Compress consecutive T ids: T023…T143 -> "T023–T143"."""
    if not task_ids:
        return ""
    ordered = sorted(task_ids, key=_task_id_sort_key)
    ranges: list[str] = []
    start = prev = ordered[0]

    def _close(first: str, last: str) -> str:
        return first if first == last else f"{first}–{last}"

    for current in ordered[1:]:
        if _task_id_sort_key(current)[0] == _task_id_sort_key(prev)[0] + 1:
            prev = current
            continue
        ranges.append(_close(start, prev))
        start = prev = current
    ranges.append(_close(start, prev))
    return "、".join(ranges)


def _read_full_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _submission_markdown_files(meta: dict[str, str], files: list[Path]) -> list[Path]:
    """Submission MDs: the explicit submit snapshot first, then indexed .md files."""
    ordered: list[Path] = []
    seen: set[str] = set()

    def _add(candidate: Path) -> None:
        key = str(candidate.resolve(strict=False))
        if key not in seen:
            seen.add(key)
            ordered.append(candidate)

    explicit = str(meta.get("learning_submit_markdown") or "").strip()
    if explicit:
        submit_path = Path(explicit).resolve(strict=False)
        if submit_path.is_file() and submit_path.suffix.lower() == ".md":
            _add(submit_path)
    for file_path in files:
        if file_path.suffix.lower() == ".md":
            _add(file_path)
    return ordered


def check_index_completeness(
    meta: dict[str, str],
    files: list[Path],
    index_text: str,
) -> dict[str, Any]:
    """Compare question ids in submission MDs against the excerpt.

    Only the excerpt section (after ``## 可读文本摘录``) counts: question
    numbers in the task/episode scopes above it are requirements, not
    evidence that the answers were included.

    Question identity is recognised by any of four schemes, unioned:
    ``第 N 题`` numbers, ``Tnnn`` task ids (STUDENT_ANSWER markers and/or
    the task_id inside STUDYCHECK_EVAL_V1 blocks), ``# P001`` Markdown
    headings, and — when no ids can be extracted at all — the raw count
    of STUDYCHECK_EVAL_V1 blocks.
    A scheme only judges completeness if the source MDs actually use it.

    Conservative rule: when the submission MDs carry no recognisable
    question identity under any scheme, the guard reports incomplete
    instead of defaulting to complete=True. An index whose coverage
    cannot be proven must not silently send a truncated submission to
    Codex. The one vacuous exception is having no submission MDs at
    all (e.g. attachment-only submissions): there is no MD whose
    completeness is in question, so the guard stays out of the way.
    """
    excerpt = index_text.split("## 可读文本摘录", 1)[1] if "## 可读文本摘录" in index_text else ""
    source_questions: set[int] = set()
    source_task_ids: set[str] = set()
    source_p_questions: set[int] = set()
    source_eval_blocks = 0
    submission_md_total_chars = 0
    for md_path in _submission_markdown_files(meta, files):
        full_text = _read_full_text(md_path)
        submission_md_total_chars += len(full_text)
        source_questions.update(extract_question_numbers(full_text))
        source_task_ids.update(extract_task_ids(full_text))
        source_p_questions.update(extract_p_question_numbers(full_text))
        source_eval_blocks += count_eval_blocks(full_text)
    excerpt_questions = set(extract_question_numbers(excerpt))
    excerpt_task_ids = set(extract_task_ids(excerpt))
    excerpt_p_questions = set(extract_p_question_numbers(excerpt))
    excerpt_eval_blocks = count_eval_blocks(excerpt)
    missing = sorted(source_questions - excerpt_questions)
    missing_task_ids = sorted(source_task_ids - excerpt_task_ids, key=_task_id_sort_key)
    missing_p_questions = sorted(source_p_questions - excerpt_p_questions)
    missing_eval_blocks = max(0, source_eval_blocks - excerpt_eval_blocks)
    detected_schemes = [
        scheme
        for scheme, present in (
            ("question_number", bool(source_questions)),
            ("task_id", bool(source_task_ids)),
            ("p_heading", bool(source_p_questions)),
            ("eval_block", source_eval_blocks > 0),
        )
        if present
    ]
    if missing:
        incomplete_reason = "missing_questions"
    elif missing_task_ids:
        incomplete_reason = "missing_task_ids"
    elif missing_p_questions:
        incomplete_reason = "missing_p_questions"
    elif not source_task_ids and source_eval_blocks and missing_eval_blocks:
        incomplete_reason = "missing_eval_blocks"
    elif not detected_schemes and submission_md_total_chars > 0:
        incomplete_reason = "no_recognizable_question_ids"
    else:
        incomplete_reason = ""
    return {
        "source_questions": sorted(source_questions),
        "excerpt_questions": sorted(excerpt_questions),
        "missing_questions": missing,
        "source_task_ids": sorted(source_task_ids, key=_task_id_sort_key),
        "excerpt_task_ids": sorted(excerpt_task_ids, key=_task_id_sort_key),
        "missing_task_ids": missing_task_ids,
        "missing_task_id_ranges": format_task_id_ranges(missing_task_ids),
        "source_p_questions": sorted(source_p_questions),
        "excerpt_p_questions": sorted(excerpt_p_questions),
        "missing_p_questions": missing_p_questions,
        "source_eval_blocks": source_eval_blocks,
        "excerpt_eval_blocks": excerpt_eval_blocks,
        "missing_eval_blocks": missing_eval_blocks,
        "detected_schemes": detected_schemes,
        "incomplete_reason": incomplete_reason,
        "complete": not incomplete_reason,
        "submission_md_total_chars": submission_md_total_chars,
    }


def is_likely_review_document(name: str) -> bool:
    path = Path(name)
    lowered = name.lower()
    if path.suffix.lower() not in REVIEW_DOC_EXTENSIONS:
        return False
    return any(keyword.lower() in lowered for keyword in REVIEW_DOC_KEYWORDS)


def find_review_documents(source_path: Path) -> list[str]:
    if source_path.is_file():
        if source_path.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(source_path) as zf:
                    return sorted(
                        name
                        for name in zf.namelist()
                        if not name.endswith("/") and is_likely_review_document(name)
                    )
            except zipfile.BadZipFile:
                return []
        return [source_path.name] if is_likely_review_document(source_path.name) else []

    matches: list[str] = []
    for file_path in source_path.rglob("*"):
        if not file_path.is_file():
            continue
        if ".git" in file_path.parts or ".omx" in file_path.parts:
            continue
        relative = file_path.relative_to(source_path).as_posix()
        if is_likely_review_document(relative):
            matches.append(relative)
    return sorted(matches)


def read_text_file(path: Path, max_chars: int) -> str:
    raw = path.read_bytes()[: max_chars * 4]
    for encoding in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            return raw.decode(encoding, errors="strict")[:max_chars]
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")[:max_chars]


def extract_docx_text(path: Path, max_chars: int) -> str:
    chunks: list[str] = []
    with zipfile.ZipFile(path) as zf:
        xml_data = zf.read("word/document.xml")
    root = ET.fromstring(xml_data)
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for paragraph in root.iter(f"{namespace}p"):
        texts = [node.text or "" for node in paragraph.iter(f"{namespace}t")]
        line = "".join(texts).strip()
        if line:
            chunks.append(line)
        if sum(len(chunk) for chunk in chunks) >= max_chars:
            break
    return "\n".join(chunks)[:max_chars]


def extract_pdf_text(path: Path, max_chars: int, max_pages: int = 30) -> str:
    if PdfReader is None:
        return "PDF 文本提取失败：当前环境缺少 pypdf。"

    chunks: list[str] = []
    try:
        reader = PdfReader(str(path))
        for page_index, page in enumerate(reader.pages[:max_pages], start=1):
            text = page.extract_text() or ""
            if text.strip():
                chunks.append(f"\n[第 {page_index} 页]\n{text.strip()}")
            if sum(len(chunk) for chunk in chunks) >= max_chars:
                break
    except Exception as exc:
        return f"PDF 文本提取失败：{exc}"
    text = "\n".join(chunks).strip()
    return text[:max_chars] if text else "未从 PDF 中提取到可读文字；如果是扫描版 PDF，需要 OCR。"


def extract_document_text(path: Path, max_chars: int = 8000) -> str:
    suffix = path.suffix.lower()
    if path.name == "watch_log.json":
        return summarize_watch_log(path, max_chars)
    if path.name == "task.json":
        return summarize_task_json(path, max_chars)
    if suffix in CODEX_TEXT_EXTENSIONS:
        return read_text_file(path, max_chars)
    if suffix == ".docx":
        return extract_docx_text(path, max_chars)
    if suffix == ".pdf":
        return extract_pdf_text(path, max_chars)
    return ""


def _format_percent(value: Any) -> str:
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return "未记录"


def _format_seconds(value: Any) -> str:
    try:
        return f"{float(value):.2f} 秒"
    except (TypeError, ValueError):
        return "未记录"


def summarize_watch_log(path: Path, max_chars: int) -> str:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception as exc:
        return f"观看日志摘要生成失败：{exc}"

    if not isinstance(payload, dict):
        return "观看日志摘要生成失败：watch_log.json 不是 JSON 对象。"

    summary = payload.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    events = payload.get("events")
    if not isinstance(events, list):
        events = []

    event_counts: dict[str, int] = {}
    seek_events = 0
    speed_events = 0
    suspicious_events = 0
    for event in events:
        if not isinstance(event, dict):
            continue
        event_name = str(event.get("event") or "unknown")
        event_counts[event_name] = event_counts.get(event_name, 0) + 1
        lowered = event_name.lower()
        if "seek" in lowered:
            seek_events += 1
        if "speed" in lowered or "rate" in lowered:
            speed_events += 1
        if any(keyword in lowered for keyword in ("skip", "jump", "suspicious", "fast")):
            suspicious_events += 1

    first_event = next((event for event in events if isinstance(event, dict)), {})
    last_event = next((event for event in reversed(events) if isinstance(event, dict)), {})
    event_summary = ", ".join(f"{name}={count}" for name, count in sorted(event_counts.items())) or "无逐条事件"

    lines = [
        "观看日志摘要（已省略逐条 progress 流水，避免把无关明细发送给 Codex）：",
        f"- 视频 ID：{payload.get('video_id', '')}",
        f"- 标题：{payload.get('title', '')}",
        f"- 观看会话数：{summary.get('session_count', '未记录')}",
        f"- 视频总时长：{_format_seconds(summary.get('duration_seconds'))}",
        f"- 有效观看时长：{_format_seconds(summary.get('effective_watch_seconds'))}",
        f"- 有效观看比例：{_format_percent(summary.get('effective_watch_ratio'))}",
        f"- 最大播放位置：{_format_seconds(summary.get('max_position_seconds'))}",
        f"- 最大播放比例：{_format_percent(summary.get('max_position_ratio'))}",
        f"- 最后播放位置：{_format_seconds(summary.get('last_position_seconds'))}",
        f"- 最后记录时间：{summary.get('last_event_at', '未记录')}",
        f"- 事件总数：{len(events)}",
        f"- 事件类型统计：{event_summary}",
        f"- 跳转/拖动事件数：{seek_events}",
        f"- 倍速相关事件数：{speed_events}",
        f"- 可疑跳播相关事件数：{suspicious_events}",
        f"- 第一条事件：{first_event.get('event', '未记录')} at {first_event.get('at', '未记录')}",
        f"- 最后一条事件：{last_event.get('event', '未记录')} at {last_event.get('at', '未记录')}",
    ]
    return "\n".join(lines)[:max_chars]


def _compact_json_block(payload: Any, max_chars: int) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if len(text) > max_chars:
        return text[:max_chars] + "\n... 已截断，仅保留前半部分摘要。"
    return text


def summarize_task_json(path: Path, max_chars: int) -> str:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception as exc:
        return f"任务摘要生成失败：{exc}"

    if not isinstance(payload, dict):
        return "任务摘要生成失败：task.json 不是 JSON 对象。"

    task_config = payload.get("task_config")
    if not isinstance(task_config, dict):
        task_config = {}
    watch_summary = payload.get("watch_summary")
    if not isinstance(watch_summary, dict):
        watch_summary = {}

    kept_task_config = {
        "course_title": task_config.get("course_title"),
        "subject": task_config.get("subject"),
        "homework_fields": task_config.get("homework_fields") or [],
        "student_check_rule": task_config.get("student_check_rule") or "",
        "teacher_review_rule": task_config.get("teacher_review_rule") or "",
        "review_requirements_text": task_config.get("review_requirements_text") or "",
    }
    summary_payload = {
        "说明": "任务摘要已移除本机绝对路径和文件目录清单。",
        "video_id": payload.get("video_id"),
        "video_number": payload.get("video_number"),
        "title": payload.get("title"),
        "url": payload.get("url"),
        "day_key": payload.get("day_key"),
        "day_label": payload.get("day_label"),
        "status": payload.get("status"),
        "completed": payload.get("completed"),
        "completed_at": payload.get("completed_at"),
        "homework_status": payload.get("homework_status"),
        "homework_updated_at": payload.get("homework_updated_at"),
        "watch_summary": {
            "session_count": watch_summary.get("session_count"),
            "duration_seconds": watch_summary.get("duration_seconds"),
            "effective_watch_seconds": watch_summary.get("effective_watch_seconds"),
            "effective_watch_ratio": watch_summary.get("effective_watch_ratio"),
            "max_position_seconds": watch_summary.get("max_position_seconds"),
            "max_position_ratio": watch_summary.get("max_position_ratio"),
            "last_position_seconds": watch_summary.get("last_position_seconds"),
            "last_event_at": watch_summary.get("last_event_at"),
        },
        "task_config": kept_task_config,
    }
    return "任务摘要（已移除本地路径和文件目录清单）：\n" + _compact_json_block(summary_payload, max_chars)


def _day_prefix_from_meta(meta: dict[str, str]) -> str:
    day_text = str(meta.get("learning_day_key") or meta.get("learning_day_label") or "").strip()
    digits = "".join(ch for ch in day_text if ch.isdigit())
    return f"Day{int(digits):02d}" if digits else ""


def _relative_path(file_path: Path, work_dir: Path) -> str:
    try:
        return file_path.relative_to(work_dir).as_posix() if work_dir.is_dir() else file_path.name
    except ValueError:
        return str(file_path)


def _is_internal_path(relative: str, file_path: Path) -> bool:
    parts = tuple(Path(relative).parts)
    lowered_parts = {part.lower() for part in parts}
    if lowered_parts & INTERNAL_DIR_NAMES:
        return True
    if file_path.name.lower() in INTERNAL_FILE_NAMES:
        return True
    return False


def _is_submission_scope_file(relative: str, file_path: Path, day_prefix: str) -> bool:
    parts = tuple(Path(relative).parts)
    lowered_parts = [part.lower() for part in parts]
    if lowered_parts and lowered_parts[0] == SUBMIT_DIR_NAME.lower():
        if day_prefix and not file_path.name.startswith(day_prefix):
            return False
        return file_path.suffix.lower() in CODEX_DOCUMENT_EXTENSIONS | CODEX_BINARY_EVIDENCE_EXTENSIONS
    if HOMEWORK_DIR_NAME.lower() in lowered_parts:
        return file_path.suffix.lower() in (
            CODEX_DOCUMENT_EXTENSIONS
            | CODEX_BINARY_EVIDENCE_EXTENSIONS
            | LEARNING_IMAGE_ASSET_EXTENSIONS
            | {".zip", ".7z", ".rar"}
        )
    if file_path.name in EVIDENCE_FILE_NAMES:
        return file_path.suffix.lower() in CODEX_DOCUMENT_EXTENSIONS
    return False


def _submitted_dir_filter(meta: dict[str, str]) -> list[Path]:
    raw = str(meta.get("learning_submitted_task_dirs") or "").strip()
    if not raw:
        return []
    return [Path(part).resolve(strict=False) for part in raw.split(";") if part.strip()]


def _safe_submitted_roots(work_dir: Path, meta: dict[str, str]) -> list[Path]:
    """Return submitted task roots that are confined to the active course.

    A multi-day submission can run Codex from ``Day06`` while the selected
    task and its attachments live in ``Day01/Video002``.  The old collector
    only walked ``work_dir`` and then used submitted roots as a filter, so an
    out-of-day root could never contribute files.  Scan those roots directly,
    but only after proving they are inside the current course directory.
    """
    raw_roots = _submitted_dir_filter(meta)
    if not raw_roots:
        return []
    course_text = str(meta.get("course_source_path") or "").strip()
    course_root = Path(course_text).resolve(strict=False) if course_text else work_dir.resolve(strict=False)
    safe: list[Path] = []
    for root in raw_roots:
        try:
            root.relative_to(course_root)
        except ValueError:
            continue
        if root.exists():
            safe.append(root)
    return sorted(set(safe), key=lambda path: str(path).casefold())


def _inside_any(path: Path, roots: list[Path]) -> bool:
    resolved = path.resolve(strict=False)
    for root in roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _collect_submission_files(work_dir: Path, meta: dict[str, str]) -> list[Path]:
    if work_dir.is_file():
        return [work_dir]

    day_prefix = _day_prefix_from_meta(meta)
    submitted_roots = _safe_submitted_roots(work_dir, meta)
    selected: list[Path] = []
    scan_roots = [work_dir, *submitted_roots]
    candidates: set[Path] = set()
    for scan_root in scan_roots:
        if scan_root.is_file():
            candidates.add(scan_root)
            continue
        if scan_root.is_dir():
            candidates.update(path for path in scan_root.rglob("*") if path.is_file())
    for file_path in sorted(candidates, key=lambda path: str(path).casefold()):
        relative = _relative_path(file_path, work_dir)
        if ".git" in file_path.parts or ".omx" in file_path.parts:
            continue
        if _is_internal_path(relative, file_path):
            continue
        if submitted_roots:
            # 有明确提交范围时，只收这批视频目录 + 本次生成的 05_submit 材料。
            # 同一天其它视频属于以前提交过或还没开始，不参与本次自查。
            in_submit_dir = str(Path(relative).parts[0]).lower() == SUBMIT_DIR_NAME.lower()
            if not in_submit_dir and not _inside_any(file_path, submitted_roots):
                continue
        if _is_submission_scope_file(relative, file_path, day_prefix):
            selected.append(file_path)
    # 单卡自查时 work_dir 可能是 ``DayXX/VideoXXX``，而程序生成的正式提交
    # Markdown 位于相邻的 ``05_submit``，不在 work_dir 的递归范围内。它是本次
    # 自查最权威的答案快照，必须显式加入；不存在/不是允许文档则安全忽略。
    explicit_submit = str(meta.get("learning_submit_markdown") or "").strip()
    if explicit_submit:
        submit_path = Path(explicit_submit).resolve(strict=False)
        if submit_path.is_file() and submit_path.suffix.lower() in CODEX_DOCUMENT_EXTENSIONS:
            selected.append(submit_path)
    return sorted(set(selected), key=lambda path: str(path).casefold())


def build_input_index(
    work_dir: Path,
    meta: dict[str, str],
    max_total_chars: int = 100000,
    *,
    reports_dir: Path,
) -> dict[str, Any]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = _collect_submission_files(work_dir, meta)
    image_evidence: list[dict[str, str]] = []

    # Preserve the question-to-image relationship stored by the homework UI.
    # A bare --image argument is insufficient: the reviewer must know which
    # answer owns the image and whether it is student evidence or a reference.
    for json_path in [path for path in files if path.suffix.lower() == ".json"]:
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("attachments"), dict):
            continue
        labels = {
            str(field.get("key") or ""): str(field.get("label") or field.get("question") or field.get("key") or "")
            for field in payload.get("homework_fields") or []
            if isinstance(field, dict)
        }
        for field_key, entries in payload["attachments"].items():
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                saved_path = str(entry.get("saved_path") or "").strip()
                candidate = (json_path.parent / saved_path).resolve(strict=False)
                if saved_path and candidate.is_file() and candidate.suffix.lower() in LEARNING_IMAGE_ASSET_EXTENSIONS:
                    if candidate not in files:
                        files.append(candidate)
                    image_evidence.append({
                        "path": str(candidate),
                        "role": "学生答案附件",
                        "field_key": str(field_key),
                        "question": labels.get(str(field_key), str(field_key)),
                        "file_name": str(entry.get("file_name") or candidate.name),
                    })

    # Images referenced by the teacher's task markdown are reference evidence.
    learning_md_text = str(meta.get("learning_md_path") or "").strip()
    if learning_md_text:
        learning_md = Path(learning_md_text)
        try:
            markdown = learning_md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            markdown = ""
        for alt, target in re.findall(r"!\[([^\]]*)\]\(([^)]+)\)", markdown):
            raw_target = target.strip().split(maxsplit=1)[0].strip("<>\"'")
            if raw_target.startswith(("http://", "https://", "data:")):
                continue
            candidate = (learning_md.parent / raw_target).resolve(strict=False)
            if candidate.is_file() and candidate.suffix.lower() in LEARNING_IMAGE_ASSET_EXTENSIONS:
                if candidate not in files:
                    files.append(candidate)
                image_evidence.append({
                    "path": str(candidate),
                    "role": "教师参考图片",
                    "field_key": "",
                    "question": alt.strip() or "学习任务参考图",
                    "file_name": candidate.name,
                })
    files = sorted(set(files), key=lambda path: str(path).casefold())
    total_size = 0
    media_count = 0
    media_size = 0
    image_count = 0
    image_size = 0
    for file_path in files:
        try:
            size = file_path.stat().st_size
            total_size += size
            suffix = file_path.suffix.lower()
            if suffix in VIDEO_MEDIA_EXTENSIONS:
                media_count += 1
                media_size += size
            elif suffix in LEARNING_IMAGE_ASSET_EXTENSIONS:
                image_count += 1
                image_size += size
        except OSError:
            pass

    learning_requirements = str(meta.get("learning_task_requirements", "") or "").strip()
    if len(learning_requirements) > 4000:
        learning_requirements = learning_requirements[:4000] + "\n... 已截断，仅保留前 4000 字核心结构化要求。"
    learning_audit_scope = str(meta.get("learning_audit_scope", "") or "").strip()
    episode_scope = str(meta.get("learning_episode_scope", "") or "").strip()
    if len(episode_scope) > 12000:
        episode_scope = episode_scope[:12000] + "\n... 已截断，仅保留前 12000 字逐集题目与判分口径。"
    review_requirements_path_text = str(meta.get("review_requirements_path", "") or "").strip()
    review_requirements_text = str(meta.get("review_requirements_text", "") or "").strip()
    if review_requirements_path_text and not review_requirements_text:
        try:
            review_requirements_path = Path(review_requirements_path_text)
            if review_requirements_path.exists():
                review_requirements_text = review_requirements_path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            review_requirements_text = f"review_requirements.md 读取失败：{exc}"
    if len(review_requirements_text) > 6000:
        review_requirements_text = review_requirements_text[:6000] + "\n... 已截断，仅保留前 6000 字老师自查评审要求。"

    lines = [
        "# Codex 自查输入索引",
        "",
        "## 学生信息",
        f"- 姓名：{meta.get('student_name', '')}",
        f"- 学号：{meta.get('student_id', '')}",
        f"- 班级：{meta.get('class_name', '')}",
        f"- 学校：{meta.get('school_name', '')}",
        f"- 作业：{meta.get('assignment_name', '')}",
        f"- 本次提交范围：{meta.get('learning_day_label', '') or meta.get('learning_day_key', '') or '未指定'}",
        "",
        "## 本次视频审核口径",
        "",
        learning_audit_scope or "未单独记录。按正式提交材料和当前提交范围审核。",
        "",
        "## 本次提交的逐集题目与判分口径",
        "",
        episode_scope or "本次提交没有逐集题目（不是逐集作业 md）。",
        "",
        "## 学习任务 md 结构化要求",
        "",
        learning_requirements or "未提供",
        "",
        "## review_requirements.md 自查评审要求",
        "",
        f"- 文件路径：{review_requirements_path_text or '未提供'}",
        "",
        review_requirements_text or "未提供",
        "",
        "## 文件概览",
        "- 工作目录：已由程序本地索引。不要把本地绝对路径写入最终结论。",
        f"- 文件数量：{len(files)}",
        f"- 文件总大小：{total_size} bytes",
        f"- 视频媒体文件：{media_count} 个，合计 {media_size} bytes。不要读取视频二进制原文件。",
        f"- 图片证据文件：{image_count} 个，合计 {image_size} bytes。图片将作为视觉输入提供，必须核对图片内容、所属题目与文字答案是否一致。",
        f"- 评审/要求文件：\n{meta.get('review_docs', '') or '未记录'}",
        "",
    ]
    lines.extend(["", "## 图片证据与题目映射"])
    if image_evidence:
        for evidence in image_evidence:
            lines.append(
                f"- [{evidence['role']}] 题目={evidence['question'] or evidence['field_key'] or '未标明'}；"
                f"文件={evidence['file_name']}；视觉输入={evidence['path']}"
            )
    else:
        lines.append("- 本次未发现已建立题目映射的图片附件。")
    lines.extend(["", "## 文件清单"])
    for file_path in files[:200]:
        try:
            relative = file_path.relative_to(work_dir).as_posix() if work_dir.is_dir() else file_path.name
        except ValueError:
            relative = str(file_path)
        lines.append(f"- {relative} ({file_path.stat().st_size} bytes)")
    if len(files) > 200:
        lines.append(f"- ... 还有 {len(files) - 200} 个文件未列出")

    lines.extend(["", "## 可读文本摘录"])
    extracted_count = 0
    skipped_count = 0
    excerpt_chars = 0
    truncated_files: list[str] = []
    remaining = max_total_chars
    for file_path in files:
        if remaining <= 0:
            break
        if file_path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS | LEARNING_IMAGE_ASSET_EXTENSIONS:
            skipped_count += 1
            continue
        if file_path.suffix.lower() in CODEX_BINARY_EVIDENCE_EXTENSIONS:
            skipped_count += 1
            continue
        if file_path.suffix.lower() not in CODEX_DOCUMENT_EXTENSIONS:
            skipped_count += 1
            continue
        relative = _relative_path(file_path, work_dir)
        try:
            text = extract_document_text(file_path, min(PER_FILE_MAX_CHARS, remaining))
        except Exception as exc:
            text = f"提取失败：{exc}"
        if not text.strip():
            skipped_count += 1
            continue
        extracted_count += 1
        excerpt_chars += len(text)
        remaining -= len(text)
        if len(text) >= PER_FILE_MAX_CHARS and len(_read_full_text(file_path)) > len(text):
            truncated_files.append(relative)
        lines.extend(
            [
                "",
                f"### {relative}",
                "",
                "```text",
                text[:PER_FILE_MAX_CHARS],
                "```",
            ]
        )

    index_text = "\n".join(lines)
    index_path = reports_dir / f"codex-input-index-{uuid.uuid4().hex}.md"
    index_path.write_text(index_text, encoding="utf-8")
    completeness = check_index_completeness(meta, files, index_text)
    return {
        "path": str(index_path),
        "text": index_text,
        "file_count": len(files),
        "total_size": total_size,
        "extracted_count": extracted_count,
        "skipped_count": skipped_count,
        "excerpt_chars": excerpt_chars,
        "index_chars": len(index_text),
        "truncated_files": truncated_files,
        "index_completeness": completeness,
        "image_paths": [
            str(path.resolve())
            for path in files
            if path.suffix.lower() in LEARNING_IMAGE_ASSET_EXTENSIONS
        ],
        "image_evidence": image_evidence,
    }
