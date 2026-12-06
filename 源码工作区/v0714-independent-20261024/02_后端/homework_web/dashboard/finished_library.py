# -*- coding: utf-8 -*-
"""教师端成品库（0.15.0 新增）：已批准任务书 MD 的只读浏览。

只读页：列表/搜索/筛选 + 渲染阅读（教师版全文）+ 版本与发布去向。
0 张新表、0 个新迁移、0 个新写接口；只读 MarkdownLibraryItem、
Assignment、LibraryItem、ClaimRecord 的已有数据。

渲染注意：后端自包含实现，不 import 前端解析器（生产部署未挂载
03_前端 源码树；与 md_library.py 的 ARCHIVE_* 自包含口径一致）。
渲染规则与前端 03_前端/learning/md_parser.py 对齐：逐集卡行、
EVAL 隐藏评分块（解码后以“参考答案（仅教师可见）”标出）、标题/
表格/代码块/链接按文档形态渲染；改动须两处同步。
"""
import base64
import json
import re

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render
from django.utils.html import escape
from django.utils.safestring import mark_safe

from accounts.models import Profile
from .access import roles_required
from .md_library import CARD_RE, EVAL_RE
from .models import (
    Assignment,
    ClaimRecord,
    LibraryItem,
    MarkdownLibraryItem,
)

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.*)$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*\|?\s*$")
_LIST_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\((https?://[^\s)]+)\)")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
_CODE_RE = re.compile(r"`([^`]+)`")


def _decode_eval_payload(encoded):
    """解码 EVAL 隐藏评分块（Base64URL 的 JSON）；坏数据返回空 dict。

    与前端 md_parser.decode_eval_payload 同一口径。
    """
    text = str(encoded or "").strip()
    if not text:
        return {}
    try:
        padding = "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(text + padding)
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _inline_html(text):
    """行内渲染：先转义，再套链接/图片/粗体/斜体/行内代码。"""
    out = escape(text)
    out = _IMAGE_RE.sub(r'<img src="\2" alt="\1">', out)
    out = _LINK_RE.sub(r'<a href="\2" target="_blank" rel="noopener">\1</a>', out)
    out = _BOLD_RE.sub(r"<strong>\1</strong>", out)
    out = _ITALIC_RE.sub(r"<em>\1</em>", out)
    out = _CODE_RE.sub(r"<code>\1</code>", out)
    return out


def _card_html(match):
    """逐集卡行（- P001 标题｜时长｜url）渲染成结构化卡片行。

    用 md_library.CARD_RE 做匹配（分组名 number/duration/url，以该
    模块为准）；标题是 CARD_RE 里未命名的 .+? 段，从已匹配文本里按
    ｜切分后去掉“- P数字”前缀得到。
    """
    number = "P" + match.group("number")
    duration = escape(match.group("duration").strip())
    url = escape(match.group("url").strip())
    head = match.group(0).split("｜", 1)[0]
    title = escape(re.sub(r"^\s*-\s*P\d{3}\s*", "", head).strip())
    return (
        '<div class="md-card"><span class="md-card-no">{}</span>'
        '<span class="md-card-title">{}</span>'
        '<span class="md-card-dur">{}</span>'
        '<a href="{}" target="_blank" rel="noopener">播放链接</a></div>'
    ).format(number, title, duration, url)


def _eval_html(payload):
    """EVAL 评分块渲染成“参考答案（仅教师可见）”段；无题则不渲染。"""
    questions = payload.get("questions") or []
    rows = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        text = escape(str(question.get("question") or ""))
        answer = escape(str(question.get("reference_answer") or ""))
        points = question.get("points")
        suffix = "（{} 分）".format(points) if points else ""
        rows.append(
            '<div class="md-answer-item"><p class="md-answer-q">题目{}：{}</p>'
            '<p class="md-answer-a">参考答案：{}</p></div>'.format(suffix, text, answer)
        )
    if not rows:
        return ""
    return (
        '<section class="teacher-answer">'
        '<p class="teacher-answer-label">参考答案（仅教师可见）</p>{}</section>'
    ).format("".join(rows))


def _split_table_row(line):
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return cells


def _render_markdown_html(text):
    """把任务书 MD 渲染成文档形态 HTML（标题/表格/代码块/链接/卡片行）。

    只做展示：全文转义后套标签，不执行任何内容；EVAL 块解码后标为
    教师可见答案，原注释本身不输出。
    """
    lines = (text or "").splitlines()
    blocks = []
    paragraph = []

    def flush_paragraph():
        if paragraph:
            blocks.append("<p>{}</p>".format("<br>".join(_inline_html(line) for line in paragraph)))
            paragraph.clear()

    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if line.startswith("```"):
            flush_paragraph()
            code_lines = []
            index += 1
            while index < len(lines) and not lines[index].startswith("```"):
                code_lines.append(lines[index])
                index += 1
            index += 1
            blocks.append("<pre><code>{}</code></pre>".format(escape("\n".join(code_lines))))
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            blocks.append("<h{}>{}</h{}>".format(level, _inline_html(heading.group(2).strip()), level))
            index += 1
            continue
        if stripped in ("---", "***"):
            flush_paragraph()
            blocks.append("<hr>")
            index += 1
            continue
        eval_match = EVAL_RE.search(line)
        if eval_match:
            flush_paragraph()
            remainder = EVAL_RE.sub("", line).strip()
            if remainder:
                blocks.append("<p>{}</p>".format(_inline_html(remainder)))
            answer = _eval_html(_decode_eval_payload(eval_match.group(1)))
            if answer:
                blocks.append(answer)
            index += 1
            continue
        card = CARD_RE.match(line)
        if card:
            flush_paragraph()
            blocks.append(_card_html(card))
            index += 1
            continue
        if stripped.startswith("|") and index + 1 < len(lines) and _TABLE_SEP_RE.match(lines[index + 1]):
            flush_paragraph()
            header = _split_table_row(line)
            rows = []
            index += 2
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(_split_table_row(lines[index]))
                index += 1
            head = "".join("<th>{}</th>".format(_inline_html(cell)) for cell in header)
            body = "".join(
                "<tr>{}</tr>".format("".join("<td>{}</td>".format(_inline_html(cell)) for cell in row))
                for row in rows
            )
            blocks.append("<table><thead><tr>{}</tr></thead><tbody>{}</tbody></table>".format(head, body))
            continue
        if _LIST_RE.match(line):
            flush_paragraph()
            items = []
            while index < len(lines) and _LIST_RE.match(lines[index]):
                items.append(_LIST_RE.match(lines[index]).group(3))
                index += 1
            blocks.append("<ul>{}</ul>".format("".join("<li>{}</li>".format(_inline_html(item)) for item in items)))
            continue
        if not stripped:
            flush_paragraph()
            index += 1
            continue
        paragraph.append(line)
        index += 1
    flush_paragraph()
    return "".join(blocks)


def _question_count(item):
    """题数：课程册取 validation.questions；逐集取正文 EVAL 块数。"""
    validation = item.validation or {}
    if "questions" in validation:
        return validation.get("questions")
    return len(EVAL_RE.findall(item.source_markdown or ""))


def _status_of(item, publish_count):
    if item.status == MarkdownLibraryItem.Status.VALIDATED:
        return "待复核"
    if publish_count > 0:
        return "已发布"
    return "已批准未发布"


def _load_annotations(items):
    """批量取发布去向/可认领包/认领数，避免逐条 N+1。"""
    shas = [item.source_sha256 for item in items]
    assignments_by_sha = {}
    for assignment in Assignment.objects.filter(source_sha256__in=shas).order_by("-created_at"):
        assignments_by_sha.setdefault(assignment.source_sha256, []).append(assignment)
    packages_by_md = {}
    for package in LibraryItem.objects.filter(source_md__in=items).order_by("title"):
        packages_by_md.setdefault(package.source_md_id, []).append(package)
    claims_by_md = {}
    for row in (
        ClaimRecord.objects.filter(library_item__source_md__in=items)
        .values("library_item__source_md")
        .annotate(total=Count("id"))
    ):
        claims_by_md[row["library_item__source_md"]] = row["total"]
    return assignments_by_sha, packages_by_md, claims_by_md


def _item_row(item, assignments_by_sha, packages_by_md, claims_by_md):
    assignments = assignments_by_sha.get(item.source_sha256, [])
    packages = packages_by_md.get(item.id, [])
    return {
        "item": item,
        "format_label": "课程册" if (item.validation or {}).get("format") == "course_archive" else "逐集",
        "cards": (item.validation or {}).get("cards"),
        "videos": (item.validation or {}).get("videos"),
        "questions": _question_count(item),
        "status_label": _status_of(item, len(assignments)),
        "publish_count": len(assignments),
        "latest_publish_at": assignments[0].created_at if assignments else None,
        "destinations": [
            {
                "school_name": assignment.school_name,
                "task_version": assignment.task_version,
                "created_at": assignment.created_at,
                "status": assignment.get_status_display(),
            }
            for assignment in assignments
        ],
        "packages": packages,
        "claim_count": claims_by_md.get(item.id, 0),
    }


def _page_params(request):
    """分页参数：grading.build_queue 口径，默认 50，夹到 1..100。"""
    try:
        page_size = int(request.GET.get("page_size", 50))
    except (TypeError, ValueError):
        page_size = 50
    page_size = max(1, min(100, page_size))
    try:
        page = int(request.GET.get("page", 1))
    except (TypeError, ValueError):
        page = 1
    return max(1, page), page_size


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def finished_library(request):
    """成品库列表：成品 tab（已批准）/ 待复核 tab（已验证未批准）。

    搜索查标题/文件名/全文（DB LIKE，不建索引）；形态在内存里按
    validation.format 筛（不依赖 JSONField 键查询）；学校按发布去向
    的 Assignment.school_name 筛。
    """
    tab = request.GET.get("tab", "finished")
    if tab not in ("finished", "pending"):
        tab = "finished"
    status = (
        MarkdownLibraryItem.Status.APPROVED
        if tab == "finished"
        else MarkdownLibraryItem.Status.VALIDATED
    )
    queryset = MarkdownLibraryItem.objects.filter(status=status)
    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(
            Q(title__icontains=query)
            | Q(source_filename__icontains=query)
            | Q(source_markdown__icontains=query)
        )
    school_filter = (request.GET.get("school") or "").strip()
    if school_filter:
        shas = Assignment.objects.filter(school_name__icontains=school_filter).values_list(
            "source_sha256", flat=True
        )
        queryset = queryset.filter(source_sha256__in=list(shas))
    queryset = queryset.order_by("-created_at", "-id")
    items = list(queryset)
    format_filter = (request.GET.get("format") or "").strip()
    if format_filter in ("single_card", "course_archive"):
        items = [item for item in items if (item.validation or {}).get("format") == format_filter]
    page, page_size = _page_params(request)
    total = len(items)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, total_pages)
    page_items = items[(page - 1) * page_size : page * page_size]
    assignments_by_sha, packages_by_md, claims_by_md = _load_annotations(page_items)
    rows = [_item_row(item, assignments_by_sha, packages_by_md, claims_by_md) for item in page_items]
    context = {
        "tab": tab,
        "finished_count": MarkdownLibraryItem.objects.filter(
            status=MarkdownLibraryItem.Status.APPROVED
        ).count(),
        "pending_count": MarkdownLibraryItem.objects.filter(
            status=MarkdownLibraryItem.Status.VALIDATED
        ).count(),
        "rows": rows,
        "q": query,
        "format_filter": format_filter,
        "school_filter": school_filter,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "total": total,
    }
    return render(request, "dashboard/teacher_finished_library.html", context)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def finished_library_detail(request, item_id):
    """成品库详情：教师版全文渲染 + 版本与发布去向。"""
    item = get_object_or_404(MarkdownLibraryItem, pk=item_id)
    assignments_by_sha, packages_by_md, claims_by_md = _load_annotations([item])
    row = _item_row(item, assignments_by_sha, packages_by_md, claims_by_md)
    context = {
        "detail": True,
        "row": row,
        "rendered_html": mark_safe(_render_markdown_html(item.source_markdown or "")),
    }
    return render(request, "dashboard/teacher_finished_library.html", context)
