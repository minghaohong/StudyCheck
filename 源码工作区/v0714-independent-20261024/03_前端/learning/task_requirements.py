from __future__ import annotations

from typing import Any


def requirements_from_config(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": int(config.get("schema_version") or 2),
        "source_policy": str(config.get("source_policy") or ""),
        "course_title": str(config.get("course_title") or ""),
        "subject": str(config.get("subject") or ""),
        "homework_dir": str(config.get("homework_dir") or "homework"),
        "output_files": config.get("output_files") if isinstance(config.get("output_files"), dict) else {},
        "homework_fields": list(config.get("homework_fields") or []),
        "deliverables": list(config.get("deliverables") or []),
        "questions": list(config.get("questions") or []),
        "red_flags": list(config.get("red_flags") or []),
        "grading_rules": list(config.get("grading_rules") or []),
        "status_flow": list(config.get("status_flow") or []),
        "parse_warnings": list(config.get("parse_warnings") or []),
        "submission_rule": config.get("submission_rule") if isinstance(config.get("submission_rule"), dict) else {},
        "student_check_rule": str(config.get("student_check_rule") or ""),
        "teacher_review_rule": str(config.get("teacher_review_rule") or ""),
    }


def format_requirement_item(entry: dict[str, Any], primary_key: str) -> str:
    primary = str(entry.get(primary_key) or entry.get("name") or entry.get("rule") or entry.get("question") or "").strip()
    parts = [primary] if primary else []
    if entry.get("required") is False:
        parts.append("可选")
    accept = entry.get("accept")
    if isinstance(accept, list) and accept:
        parts.append("格式：" + "、".join(str(item) for item in accept[:5]))
    for key, label in (
        ("score", "分值"),
        ("category", "维度"),
        ("severity", "级别"),
        ("min_words", "最低字数"),
    ):
        value = entry.get(key)
        if value not in (None, "", 0):
            parts.append(f"{label}：{value}")
    rule = str(entry.get("rule") or "").strip()
    if primary_key != "rule" and rule and rule != primary:
        parts.append(f"规则：{rule}")
    return "；".join(parts)


def format_requirements(
    requirements: dict[str, Any],
    max_items: int = 12,
    *,
    include_operational_rules: bool = True,
) -> str:
    lines: list[str] = []
    title = str(requirements.get("course_title") or "").strip()
    if title:
        lines.append(f"- 课程：{title}")
    subject = str(requirements.get("subject") or "").strip()
    if subject:
        lines.append(f"- 学科：{subject}")
    parse_warnings = requirements.get("parse_warnings")
    if isinstance(parse_warnings, list) and parse_warnings:
        lines.extend(["", "### 提醒"])
        lines.extend(f"- {str(item).strip()}" for item in parse_warnings if str(item).strip())

    output_files = requirements.get("output_files") if include_operational_rules and isinstance(requirements.get("output_files"), dict) else {}
    if output_files:
        output_text = "、".join(str(value) for value in output_files.values() if value)
        if output_text:
            lines.append(f"- 作业输出文件：{output_text}")

    sections = []
    if include_operational_rules:
        sections.append(("交付物", requirements.get("deliverables") or [], "name"))
    sections.extend(
        [
            ("作业问题", requirements.get("questions") or [], "question"),
            ("红线/退回规则", requirements.get("red_flags") or [], "rule"),
            ("评分/审核规则", requirements.get("grading_rules") or [], "rule"),
        ]
    )
    for title_text, items, primary_key in sections:
        if not isinstance(items, list) or not items:
            continue
        lines.extend(["", f"### {title_text}"])
        for entry in items[:max_items]:
            if isinstance(entry, dict):
                item_text = format_requirement_item(entry, primary_key)
            else:
                item_text = str(entry).strip()
            if item_text:
                lines.append(f"- {item_text}")
        if len(items) > max_items:
            lines.append(f"- ... 还有 {len(items) - max_items} 条未显示")

    status_flow = requirements.get("status_flow") if include_operational_rules else []
    if isinstance(status_flow, list) and status_flow:
        flow_text = " -> ".join(str(item) for item in status_flow if str(item).strip())
        if flow_text:
            lines.extend(["", "### 状态流程", f"- {flow_text}"])

    submission_rule = requirements.get("submission_rule") if include_operational_rules else {}
    if isinstance(submission_rule, dict) and submission_rule:
        rule_parts = [
            str(
                submission_rule.get("can_submit_when")
                or submission_rule.get("rule")
                or submission_rule.get("description")
                or ""
            ).strip()
        ]
        if submission_rule.get("requires_student_confirm") is True:
            rule_parts.append("需要学生确认")
        if submission_rule.get("delete_local_video_after_successful_upload") is True:
            rule_parts.append("提交成功后可删除本地视频")
        if submission_rule.get("keep_evidence_after_video_delete") is True:
            rule_parts.append("删除视频后保留学习证据")
        rule_text = "；".join(part for part in rule_parts if part)
        if rule_text:
            lines.extend(["", "### 提交规则", f"- {rule_text}"])

    for key, title_text in (("student_check_rule", "学生自查规则"),):
        value = str(requirements.get(key) or "").strip()
        if value:
            lines.extend(["", f"### {title_text}", f"- {value}"])
    return "\n".join(lines).strip()
