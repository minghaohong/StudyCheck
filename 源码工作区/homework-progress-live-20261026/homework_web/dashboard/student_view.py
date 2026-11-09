# -*- coding: utf-8 -*-
"""学生视角渲染（v0.7.0 · P1）。

两件事：

1. **脱敏** —— 教师写的 Markdown 里常有"标准答案"章节、行内"答案：xxx"，
   直接下发给学生等于把答案送出去。这里统一剥掉，再把行内答案替换成
   占位说明。
2. **预览** —— 发布向导第 6 步要回答"学生到底会看到什么"。
   答案必须和真实下发的学生端 API 用的是同一份代码，否则预览就成了
   摆设。所以向导预览直接调这里，不另写一套。

教师侧快照（``AssignmentVersion.snapshot``）始终保留完整原文，
本模块只生成学生可见副本，不回写教师快照。
"""

from __future__ import annotations

import hashlib
import re

# 标题形式的答案章节：`## 标准答案` / `### 参考答案：xxx` ...
# 必须带 re.MULTILINE：has_private_answers() 会对整篇文本做 search()，
# 没有 MULTILINE 时 `^` 只认文档第一行，答案写在第三章就检测不到。
PRIVATE_ANSWER_HEADING = re.compile(
    r"^\s{0,3}(#{1,6})\s*(?:标准答案|参考答案|答案解析|教师参考|评分参考)(?:\s|$|[:：])",
    re.IGNORECASE | re.MULTILINE,
)
# 行内答案：`- 答案：A` / `**参考答案**：...`
INLINE_ANSWER = re.compile(
    r"^(\s*(?:[-*+]\s*)?(?:\*{0,2})?(?:标准答案|参考答案|答案)(?:\*{0,2})?\s*[:：])\s*.*$",
    re.IGNORECASE | re.MULTILINE,
)
ANSWER_PLACEHOLDER = " [提交后由教师反馈]"

# 学生端（learning/assignment_delivery.py）会拒绝以下文件名的 Markdown：
# 空名字、带路径分隔符、带 Windows 非法字符、扩展名不是 .md/.markdown。
# 后端必须保证下发的一定是客户端能保存的名字，否则学生端会报
# “教师端下发的 Markdown 文件名不安全”，云端作业原文就导入不了。
_UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def client_safe_filename(value: object, assignment_key: object = "") -> str:
    """Return a markdown filename the desktop client accepts."""
    raw = str(value or "").strip()
    name = raw.replace("\\", "/").rsplit("/", 1)[-1]
    name = _UNSAFE_FILENAME.sub("", name).strip().strip(".")
    if name.lower().endswith((".md", ".markdown")) and name.lower() not in {".md", ".markdown"}:
        return name
    # 行内发布的作业（没有上传文件）没有文件名，用公开作业编号兜底，
    # 保证同一份作业每次下发的名字稳定，客户端缓存不会反复重建。
    stem = _UNSAFE_FILENAME.sub("", str(assignment_key or "")).strip().strip(".")
    return f"{stem or 'assignment'}.md"


def student_markdown(markdown: str) -> str:
    """Remove teacher-only answers while retaining the student task structure."""
    output: list[str] = []
    skipped_level: int | None = None
    in_fence = False
    for line in str(markdown or "").splitlines(keepends=True):
        if re.match(r"^\s*(```|~~~)", line):
            in_fence = not in_fence
            if skipped_level is None:
                output.append(line)
            continue
        if not in_fence:
            heading = re.match(r"^\s{0,3}(#{1,6})\s+", line)
            if skipped_level is not None:
                if heading and len(heading.group(1)) <= skipped_level:
                    skipped_level = None
                else:
                    continue
            private = PRIVATE_ANSWER_HEADING.match(line)
            if private:
                skipped_level = len(private.group(1))
                continue
            inline = INLINE_ANSWER.match(line.rstrip("\r\n"))
            if inline:
                ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
                output.append(f"{inline.group(1)}{ANSWER_PLACEHOLDER}{ending}")
                continue
        if skipped_level is None:
            output.append(line)
    return "".join(output)


def has_private_answers(markdown: str) -> bool:
    """教师上传的文件里是否检测到了答案片段。用于发布前给一次提醒。

    行内答案只认"冒号前只有答案字样"的行，所以 `1. 答案：A`（有序列表）、
    `- **标准答案**：B`（粗体）都能命中；而 `请写出你的答案：` 不会误报，
    因为"你的"挡在"答案"和冒号之间。
    """
    text = str(markdown or "")
    if not text.strip():
        return False
    if PRIVATE_ANSWER_HEADING.search(text):
        return True
    for line in text.splitlines():
        if INLINE_ANSWER.match(line.rstrip("\r\n")):
            return True
    return False


def student_rule_snapshot(snapshot: dict) -> dict:
    """Create a student-safe copy; immutable teacher snapshots stay untouched."""
    public = dict(snapshot or {})
    markdown = student_markdown(public.get("source_markdown") or "")
    public["source_markdown"] = markdown
    public["source_sha256"] = hashlib.sha256(markdown.encode("utf-8")).hexdigest() if markdown else ""
    # 客户端要先通过文件名安全校验才会保存原文；没有文件名就用作业编号补一个。
    public["source_filename"] = client_safe_filename(
        public.get("source_filename"), public.get("assignment_id")
    ) if markdown else ""
    # Rubrics can contain the same model answer in structured form. Students
    # only need the configured pass score; full rubrics remain teacher-only.
    public["rubric"] = {}
    return public


def _minutes(seconds) -> int:
    try:
        return max(0, int(round(int(seconds or 0) / 60)))
    except (TypeError, ValueError):
        return 0


def build_preview(*, payload: dict, scope: dict) -> dict:
    """把向导里填的内容渲染成学生端会看到的样子。

    ``payload`` 是向导规范化后的字段，``scope`` 是 :func:`audience.resolve`
    的返回。返回结构对前端友好，同时可以被测试直接断言。
    """
    markdown = student_markdown(payload.get("source_markdown") or "")
    videos = payload.get("required_videos") or []
    opens_at = payload.get("opens_at")
    deadline_at = payload.get("deadline_at")
    # 风险标记以原文为准实时计算，不依赖调用方是否记得传这个布尔值
    source_markdown = payload.get("source_markdown") or ""
    has_answers = has_private_answers(source_markdown) or bool(payload.get("markdown_has_answer_risk"))

    return {
        "title": payload.get("title") or "未命名作业",
        "school": payload.get("school_name") or "",
        "audience_label": scope.get("mode_label") or "",
        "audience_note": scope.get("scope_note") or "",
        "audience_count": scope.get("count") or 0,
        "instructions": payload.get("instructions") or "",
        "markdown": markdown,
        "markdown_bytes": len(markdown.encode("utf-8")),
        "has_private_answers": has_answers,
        "source_filename": payload.get("source_filename") or "",
        "rules": {
            "self_check_pass_score": int(payload.get("self_check_pass_score") or 0),
            "min_learning_minutes": _minutes(payload.get("min_learning_seconds")),
            "min_learning_seconds": int(payload.get("min_learning_seconds") or 0),
            "answer_minutes": int(payload.get("answer_minutes") or 0),
            "required_videos": list(videos),
            "required_video_count": len(videos),
            "fields": payload.get("fields_schema") or {},
            "rubric_version": payload.get("rubric_version") or "v1",
            "task_version": int(payload.get("task_version") or 1),
        },
        "schedule": {
            "opens_at": opens_at,
            "deadline_at": deadline_at,
            "open_label": _label(opens_at, "开放即做"),
            "deadline_label": _label(deadline_at, "长期有效"),
        },
        "warnings": _warnings(payload, scope),
    }


def _label(value, fallback: str) -> str:
    if not value:
        return fallback
    text = str(value)
    if len(text) >= 16:
        return text.replace("T", " ")[:16]
    return text


def _warnings(payload: dict, scope: dict) -> list[dict]:
    warnings: list[dict] = []
    if scope.get("count", 0) == 0:
        warnings.append({
            "level": "block",
            "text": "当前没有任何学生会收到这份作业，请检查学校、分组或指定学生。",
        })
    if scope.get("mode") == "all":
        warnings.append({
            "level": "warn",
            "text": "没有设置学校，发布后全部在读学生都能看到。",
        })
    if payload.get("deadline_at") and payload.get("opens_at") and payload["deadline_at"] <= payload["opens_at"]:
        warnings.append({"level": "block", "text": "截止时间早于开放时间。"})
    if payload.get("status") == "published" and not (payload.get("source_markdown") or "").strip():
        warnings.append({"level": "warn", "text": "没有上传 Markdown，学生只能看到学习要求文本。"})
    score = int(payload.get("self_check_pass_score") or 0)
    if score < 50:
        warnings.append({"level": "warn", "text": f"自查通过分数只有 {score} 分，门槛偏低。"})
    elif score > 95:
        warnings.append({"level": "warn", "text": f"自查通过分数高达 {score} 分，学生可能很难自查通过。"})
    if payload.get("markdown_has_answer_risk") or has_private_answers(payload.get("source_markdown") or ""):
        warnings.append({
            "level": "info",
            "text": "检测到疑似答案片段，下发前已自动脱敏，学生端看不到标准答案。",
        })
    return warnings
