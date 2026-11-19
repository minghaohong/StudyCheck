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
from . import audience
from .access import roles_required
from .models import Assignment, MarkdownLibraryItem, StudentGroup


MAX_BYTES = 2 * 1024 * 1024
CARD_RE = re.compile(r"(?m)^-\s+P(?P<number>\d{3})\s+.+?｜(?P<duration>\d{2}:\d{2}:\d{2})｜(?P<url>https?://\S+)")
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
    }


def validate_markdown(text: str) -> dict:
    """Validate one StudyCheck markdown, auto-detecting its shape.

    Two mutually exclusive shapes exist (see knowledge-base 01_格式契约):
      * ``single_card``  - ``- P001 title｜HH:MM:SS｜url`` + hidden EVAL blocks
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
            hh, mm, ss = (int(part) for part in cards[i-1].group("duration").split(":"))
            seconds = hh * 3600 + mm * 60 + ss
            if int(payload.get("video_duration_seconds") or 0) != seconds or int(payload.get("watch_required_seconds") or 0) != seconds:
                problems.append(f"第 {i} 卡视频片长与观看门槛不一致。")
    return {"ok": not problems, "problems": problems[:30], "cards": len(cards), "videos": len(set(re.findall(r"https?://(?:www\.)?(?:bilibili\.com|b23\.tv|douyin\.com|iesdouyin\.com)/[^\s）)>]+", text))), "format": "single_card"}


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
        "students": Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True).order_by("school_name", "student_name"),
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
