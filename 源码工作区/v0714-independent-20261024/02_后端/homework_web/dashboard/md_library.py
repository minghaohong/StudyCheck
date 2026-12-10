"""Teacher-owned vetted Markdown catalogue and assignment publication."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Profile
from . import audience, selectors
from .access import roles_required
from .models import Assignment, MarkdownLibraryItem, StudentGroup


MAX_BYTES = 2 * 1024 * 1024
CARD_RE = re.compile(r"(?m)^-\s+P(?P<number>\d{3})\s+.+?｜(?P<duration>\d{1,2}:\d{2}(?::\d{2})?)｜(?P<url>https?://\S+)")
EVAL_RE = re.compile(r"<!--STUDYCHECK_EVAL_V1:([A-Za-z0-9_\-=]+)-->")
SUPPORTED_HOSTS = ("bilibili.com", "b23.tv", "douyin.com", "iesdouyin.com")

# 课程册（course_archive）形态：与前端 learning/md_parser.py 的 ARCHIVE_* 规则对齐。
# 后端自包含实现，不 import 前端解析器（生产部署未挂载 03_前端 源码树）。
ARCHIVE_CARD_RE = re.compile(r"^\s*([A-Z]{1,3})(\d{2,3})\s*/\s*(.+?)\s*$")
ARCHIVE_INDEX_ROW_RE = re.compile(r"^\s*[A-Z]\d{2}\s*/\s*\d+\s+L\d{3}")
ARCHIVE_HOMEWORK_RE = re.compile(r"^\s*作业\s*([12])\s*[｜|：:]\s*(.*)$")
ARCHIVE_QUESTION_RE = re.compile(r"^\s*([123])\s*[.、)]\s*(.+)$")
ARCHIVE_MIN_CARDS = 5
_VIDEO_URL_RE = re.compile(r"https?://[^\s）)>]+")

# 难度分档（SC-43，2026-12-01）：与前端 learning/md_parser.py 的 DIFFICULTY_LINE_RE /
# normalize_difficulty 同口径（行形态 ``- 难度：B``，全角/半角冒号、大小写、
# 尾部「档/级」都接受，值非法时该行不计入）。后端自包含实现，不 import 前端解析器
# （生产部署未挂载 03_前端 源码树），与 ARCHIVE_* 正则的复制口径一致；改动须两处同步。
# 档位含义与前端难度选择器（web_ui_probe/app.js DIFFICULTY_LEVELS）同一套。
DIFFICULTY_LEVELS = {
    "A": {"label": "A 档", "desc": "基础巩固：按任务顺序完成即可，适合打好基础。"},
    "B": {"label": "B 档", "desc": "进阶提升：需要理解知识点并能迁移应用。"},
    "C": {"label": "C 档", "desc": "挑战冲刺：综合多个知识点，鼓励拓展与探究。"},
}
DIFFICULTY_ORDER = ("A", "B", "C")
DIFFICULTY_LINE_RE = re.compile(r"^\s*[-*+]?\s*难度\s*[：:]\s*([A-Za-z])\s*(?:档|级)?\s*$")


def normalize_difficulty(value) -> str | None:
    """把任意写法归一成档位 ``A``/``B``/``C``；认不出返回 None（= 未分档）。"""
    text = re.sub(r"\s+", "", str(value or "")).upper().rstrip("档级")
    if len(text) == 1 and text in DIFFICULTY_LEVELS:
        return text
    return None


def count_difficulty_lines(text: str) -> dict[str, int]:
    """数正文里的有效档位行（逐行扫描；非法值如 ``- 难度：D`` 不计入）。"""
    counts = {"A": 0, "B": 0, "C": 0}
    for line in str(text or "").splitlines():
        match = DIFFICULTY_LINE_RE.match(line)
        if match:
            level = normalize_difficulty(match.group(1))
            if level:
                counts[level] += 1
    return counts


def difficulty_summary_from_text(text: str, total_cards: int) -> dict[str, int]:
    """档位汇总：A/B/C 为档位行数，ungraded = 卡数 − 已分档数（兜底为 0）。

    后端按行计数（不重建卡解析，与 CARD_RE 的行级口径一致）；前端按卡计数，
    合规 MD 里两者一致（每张卡最多一行档位行）。total_cards 取校验出的卡数。
    """
    counts = count_difficulty_lines(text)
    tiered = sum(counts.values())
    return {**counts, "ungraded": max(0, int(total_cards or 0) - tiered)}


def _url_host_ok(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in SUPPORTED_HOSTS)


def _archive_card_ids(text: str) -> set[str]:
    """课程册卡号集合：去重、跳过 PDF 索引行与纯数字行。

    形态识别（``validate_markdown``）与课程册校验（``_validate_archive``）必须数
    同一批卡，否则会出现"识别成课程册、校验却说卡不够"的自相矛盾结果。
    """
    ids: set[str] = set()
    for line in text.splitlines():
        if ARCHIVE_INDEX_ROW_RE.match(line):
            continue
        match = ARCHIVE_CARD_RE.match(line)
        if not match:
            continue
        rest = match.group(3).strip()
        if not rest or re.fullmatch(r"[0-9\s/]+", rest):
            continue
        ids.add(f"{match.group(1)}{match.group(2)}")
    return ids


def _validate_archive(text: str) -> dict:
    """Validate a whole-course-book markdown with a self-contained rule set.

    Mirrors the front-end ``extract_archive_cards`` contract without importing
    it (the desktop source tree is not available on the production web host):
    a course book is a single H1 plus several ``L121/title``-style card blocks,
    each carrying a real video url, a duration token and a visible question.
    Course books intentionally have no STUDYCHECK_EVAL_V1 blocks.
    """
    problems: list[str] = []
    lines = text.splitlines()
    if not re.search(r"(?m)^#\s+\S", text):
        problems.append("缺少课程标题。")

    # 同一卡号只算一次（前端也会去重，防止 PDF 索引页多出一个幽灵卡）。
    cards = len(_archive_card_ids(text))
    if cards < ARCHIVE_MIN_CARDS:
        problems.append(f"课程册卡片不足 {ARCHIVE_MIN_CARDS} 张（识别到 {cards} 张）。")

    questions = sum(1 for line in lines if ARCHIVE_QUESTION_RE.match(line))
    homework = sum(1 for line in lines if ARCHIVE_HOMEWORK_RE.match(line))
    durations = sum(1 for line in lines if re.search(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", line))
    urls = [u for u in _VIDEO_URL_RE.findall(text) if _url_host_ok(u)]

    if questions < cards:
        problems.append(f"题目行 {questions} 条，少于卡片 {cards} 张。")
    if durations < cards:
        problems.append(f"时长字段 {durations} 处，少于卡片 {cards} 张。")
    if len(urls) < cards:
        problems.append(f"受支持视频链接 {len(urls)} 个，少于卡片 {cards} 张。")

    return {
        "ok": not problems,
        "problems": problems[:30],
        "format": "course_archive",
        "cards": cards,
        "videos": len(set(urls)),
        "questions": questions,
        "homework": homework,
        "difficulties": difficulty_summary_from_text(text, cards),
    }


def validate_markdown(text: str) -> dict:
    """Validate one StudyCheck markdown, auto-detecting its shape.

    Two mutually exclusive shapes exist (see knowledge-base 01_格式契约):
      * ``single_card``  - ``- P001 title｜HH:MM:SS 或 M:SS｜url`` + hidden EVAL blocks
      * ``course_archive`` - a whole course book of ``L121/title`` cards, no EVAL blocks
    The two parsers are NOT interchangeable; detecting the shape first avoids
    the old bug where a valid course book was reported as "0 cards parsed".
    Never silently mixes the two shapes in one document.
    """
    has_single_cards = bool(CARD_RE.search(text))
    archive_card_count = len(_archive_card_ids(text))
    if has_single_cards:
        result = _validate_single_card(text)
        result["format"] = "single_card"
        return result
    if archive_card_count >= ARCHIVE_MIN_CARDS:
        return _validate_archive(text)
    # Neither shape: return a single-card-shaped failure so the upload form can
    # show a readable reason instead of crashing on a missing format key.
    result = _validate_single_card(text)
    result["format"] = "single_card"
    return result


def _duration_text_to_seconds(duration: str) -> int | None:
    """把卡行时长文本换算成秒；格式非法返回 None。

    认 ``HH:MM:SS`` 与 ``M:SS``（``6:29``、``02:53``）两种写法——前端解析器
    ``md_parser.parse_duration_text`` 早就认 M:SS，且在用续学 md 的
    写法就是 M:SS；后端只认 HH:MM:SS 是校验器错、不是 MD 错。
    分/秒必须 < 60：``00:64:06`` 这种写法后端旧口径会按 3846s 算进门槛、
    前端却按 0 算（QB-U05/U06 实测），两边对不上，必须拦下来改 MD。
    """
    parts = str(duration or "").strip().split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        values = [int(part) for part in parts]
    except ValueError:
        return None
    if any(value < 0 for value in values):
        return None
    if len(values) == 2:
        minutes, seconds = values
        if minutes >= 60 or seconds >= 60:
            return None
        return minutes * 60 + seconds
    hours, minutes, seconds = values
    if minutes >= 60 or seconds >= 60:
        return None
    return hours * 3600 + minutes * 60 + seconds


def _validate_single_card(text: str) -> dict:
    """Fail closed on the single-card StudyCheck format."""
    problems = []
    cards = list(CARD_RE.finditer(text))
    blocks = EVAL_RE.findall(text)
    if not re.search(r"(?m)^#\s+\S", text):
        problems.append("缺少课程标题。")
    if not cards:
        problems.append("未识别到标准 P001 视频卡。")
    if len(cards) != len(blocks):
        problems.append(f"视频卡 {len(cards)} 张，评分块 {len(blocks)} 个，数量不一致。")
    numbers = [card.group("number") for card in cards]
    if len(numbers) != len(set(numbers)):
        problems.append("存在重复视频卡编号。")
    urls = [card.group("url").rstrip("/.,，。") for card in cards]
    if len(urls) != len(set(urls)):
        problems.append("存在重复主视频链接。")
    for i, card in enumerate(cards, 1):
        host = (urlparse(card.group("url")).hostname or "").lower()
        if not any(host == domain or host.endswith("." + domain) for domain in SUPPORTED_HOSTS):
            problems.append(f"第 {i} 卡视频域名不受支持。")
    for i, encoded in enumerate(blocks, 1):
        try:
            payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        except (ValueError, UnicodeError, TypeError):
            problems.append(f"第 {i} 卡评分块无法解码。")
            continue
        if not isinstance(payload, dict) or payload.get("schema") != "STUDYCHECK_EVAL_V1":
            problems.append(f"第 {i} 卡评分块版本错误。")
            continue
        questions = payload.get("questions")
        if not isinstance(questions, list) or not questions:
            problems.append(f"第 {i} 卡没有评分题。")
            continue
        section = text[cards[i-1].end():cards[i].start() if i < len(cards) else len(text)] if i <= len(cards) else ""
        if not re.search(r"(?m)^\s*-\s*题目：", section):
            problems.append(f"第 {i} 卡缺可见题目。")
        points = 0
        for q in questions:
            if not isinstance(q, dict) or not str(q.get("question") or "").strip() or not str(q.get("reference_answer") or "").strip():
                problems.append(f"第 {i} 卡有空题目或空参考要点。")
                continue
            try:
                value = int(q.get("points"))
                rubric = q.get("rubric") or []
                if value <= 0 or not isinstance(rubric, list) or sum(int(item["score"]) for item in rubric) != value:
                    raise ValueError
                points += value
            except (KeyError, TypeError, ValueError):
                problems.append(f"第 {i} 卡评分细则与题目分数不一致。")
        if points != payload.get("total"):
            problems.append(f"第 {i} 卡总分与各题不一致。")
        if i <= len(cards):
            seconds = _duration_text_to_seconds(cards[i-1].group("duration"))
            if seconds is None:
                problems.append(f"第 {i} 卡时长格式非法（{cards[i-1].group('duration')}，分/秒须 < 60）。")
            elif int(payload.get("video_duration_seconds") or 0) != seconds or int(payload.get("watch_required_seconds") or 0) != seconds:
                problems.append(f"第 {i} 卡视频片长与观看门槛不一致。")
    return {"ok": not problems, "problems": problems[:30], "cards": len(cards), "videos": len(set(re.findall(r"https?://(?:www\.)?(?:bilibili\.com|b23\.tv|douyin\.com|iesdouyin\.com)/[^\s）)>]+", text))), "format": "single_card", "difficulties": difficulty_summary_from_text(text, len(cards))}


REMOTE_VERIFICATION_KEY = "remote_verification"


def remote_verification_record(item) -> dict:
    """取库条目上一次远端核对的记录（存在 validation JSON 里，不新增字段/迁移）。"""
    record = (item.validation or {}).get(REMOTE_VERIFICATION_KEY)
    return record if isinstance(record, dict) else {}


def record_remote_verification(item, *, status: str, errors=None, checked_at=None,
                                source: str = "", mismatches: int = 0) -> dict:
    """把一次远端核对结果写进 validation（绑定当前内容摘要，内容变了就得重核）。

    status 取值：passed（远端核对通过）/ failed（未通过）/ not_checked。
    只改 validation 一个 JSON 字段，不动 status、不新增模型字段。
    """
    validation = dict(item.validation or {})
    validation[REMOTE_VERIFICATION_KEY] = {
        "status": status,
        "source": source,
        "checked_at": checked_at,
        "errors": list(errors or [])[:30],
        "mismatches": int(mismatches),
        "source_sha256": item.source_sha256,
    }
    item.validation = validation
    item.save(update_fields=["validation"])
    return validation[REMOTE_VERIFICATION_KEY]


def remote_verification_ok(item) -> tuple[bool, str]:
    """远端核验门：记录须为 passed，且绑定的内容摘要与当前条目一致。

    课程册与逐集两种形态都走这道门：远端校验工具两种卡都认（无逐集卡时退回
    课程册卡），没有“某形态免核”的口子。返回 (是否放行, 拦截原因)。
    """
    record = remote_verification_record(item)
    if not record:
        return False, "尚未做远端核对"
    if record.get("status") != "passed":
        return False, f"远端核对未通过（{record.get('status') or '未知'}）"
    if record.get("source_sha256") != item.source_sha256:
        return False, "远端核对绑定的内容摘要与当前不一致，请重新核对"
    return True, ""


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library(request):
    if request.method == "POST":
        upload = request.FILES.get("markdown")
        if not upload or Path(upload.name).suffix.lower() not in {".md", ".markdown"} or upload.size > MAX_BYTES:
            messages.error(request, "请选择不超过 2 MB 的 Markdown 文件。")
            return redirect("teacher-md-library")
        raw = upload.read(MAX_BYTES + 1)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            messages.error(request, "文件必须使用 UTF-8 编码。")
            return redirect("teacher-md-library")
        check = validate_markdown(text)
        if len(raw) > MAX_BYTES or not check["ok"]:
            messages.error(request, "标准校验未通过：" + "；".join(check["problems"][:5]))
            return redirect("teacher-md-library")
        # UTF-8 BOM is removed before storing the document. Hash exactly the
        # bytes sent to the desktop client, or its integrity check will fail.
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        item, created = MarkdownLibraryItem.objects.get_or_create(
            source_sha256=digest,
            defaults={"title": str(request.POST.get("title") or "").strip()[:160] or Path(upload.name).stem[:160],
                      "source_filename": Path(upload.name).name[:255], "source_markdown": text,
                      "validation": check, "created_by": request.user},
        )
        shape_label = "课程册" if check.get("format") == "course_archive" else "逐集"
        messages.success(
            request,
            f"已入库（{shape_label} {check.get('cards', 0)} 张卡），等待内容复核。" if created
            else f"库中已有相同内容：《{item.title}》。",
        )
        return redirect("teacher-md-library")
    return render(request, "dashboard/teacher_md_library.html", {
        "items": MarkdownLibraryItem.objects.select_related("created_by"),
        # [exclusions] 学习库学生名单改走统一口径。
        "students": selectors.active_students(),
        "groups": StudentGroup.objects.filter(is_active=True).order_by("school_name", "name"),
    })


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def approve(request, item_id: int):
    item = get_object_or_404(MarkdownLibraryItem, pk=item_id)
    note = str(request.POST.get("review_note") or "").strip()[:2000]
    if not item.validation.get("ok"):
        messages.error(request, "标准校验未通过，不能标记可下发。")
    elif len(note) < 5:
        # 内容复核必须留下可追溯依据，空备注无法证明"结构通过"之外的核实。
        messages.error(request, "内容复核备注必填（至少 5 个字），请写明抽查的视频卡与题目依据。")
    elif not (remote_ok := remote_verification_ok(item))[0]:
        # SC-41-5 远端核验门：本地结构通过 + 有备注还不够，必须远端核对通过
        # （且核对绑定的内容摘要与当前一致），否则不许标记可下发。
        # 核对本身由管理命令 md_library_remote_verify 跑，结果记在 validation 里。
        messages.error(request, f"远端核对未通过，不能标记可下发：{remote_ok[1]}。请先跑远端核对（manage.py md_library_remote_verify）。")
    else:
        item.status = MarkdownLibraryItem.Status.APPROVED
        item.review_note = note
        item.save(update_fields=["status", "review_note"])
        messages.success(request, f"《{item.title}》已标记可下发。")
    return redirect("teacher-md-library")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def publish(request, item_id: int):
    item = get_object_or_404(MarkdownLibraryItem, pk=item_id, status=MarkdownLibraryItem.Status.APPROVED)
    school = str(request.POST.get("school_name") or "").strip()
    student_ids = [value for value in request.POST.getlist("student_ids") if value.isdigit()]
    group_ids = [value for value in request.POST.getlist("group_ids") if value.isdigit()]
    students = list(Profile.objects.filter(pk__in=student_ids, role=Profile.Role.STUDENT, user__is_active=True, school_name=school))
    groups = list(StudentGroup.objects.filter(pk__in=group_ids, school_name=school, is_active=True))
    if not school or (not students and not groups) or len(students) != len(set(student_ids)) or len(groups) != len(set(group_ids)):
        messages.error(request, "请选定学校及该校的有效学生或分组。")
        return redirect("teacher-md-library")
    # SC-26 命名校验：测试名不许在正式服下发。只拦基本不可能是正式课的
    # 写法（强标记 +  observed 测试名 + 纯数字名），不用看板宽口径——
    # 宽口径会把「示例课」「软件测试技术」这类正式名也误拦。
    from .assignment_names import looks_like_test_name

    if looks_like_test_name(item.title):
        messages.error(request, f"《{item.title}》疑似测试作业名，不能在正式服下发；请改名后重新发布。")
        return redirect("teacher-md-library")
    with transaction.atomic():
        assignment = Assignment.objects.create(
            title=item.title, school_name=school, created_by=request.user,
            status=Assignment.Status.PUBLISHED, opens_at=timezone.now(),
            source_markdown=item.source_markdown, source_filename=item.source_filename,
            source_sha256=item.source_sha256,
            instructions=f"教师 MD 库 #{item.pk} 下发；{item.validation.get('cards', 0)} 张任务卡"
                         f"（{ '课程册' if item.validation.get('format') == 'course_archive' else '逐集' }形态）。",
        )
        assignment.target_students.set(students)
        assignment.target_groups.set(groups)
        assignment.publish_scope = audience.scope_snapshot(audience.resolve_for_assignment(assignment))
        assignment.save(update_fields=["publish_scope"])
        from .views import _ensure_assignment_snapshot
        _ensure_assignment_snapshot(assignment, created_by=request.user, change_reason=f"从 MD 库 #{item.pk} 发布")
    messages.success(request, f"已发布《{item.title}》，目标 {assignment.publish_scope.get('count', 0)} 人。")
    return redirect("teacher-md-library")
