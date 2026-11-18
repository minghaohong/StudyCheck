from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from storage import write_guard
from storage.runtime_utils import learning_course_key


@dataclass(frozen=True)
class TaskStoreContext:
    downloads_dir: Path
    task_config_dir: Path
    task_config_name: str
    review_requirements_name: str
    safe_filename: Callable[[str], str]
    learning_course_key: Callable[[Path], str]
    learning_course_content_key: Callable[[Path], str]
    now_text: Callable[[], str]
    format_requirement_item: Callable[[dict[str, Any], str], str]
    learning_task_requirements_from_config: Callable[[dict[str, Any]], dict[str, Any]]
    load_valid_task_config_cache: Callable[[Path, Path], dict[str, Any] | None]


def course_download_dir(ctx: TaskStoreContext, markdown_path: Path) -> Path:
    # 目录名长度上限与 storage.runtime_utils.course_dir_name 保持一致，
    # 避免 task_store 与 course_view 指向不同目录。
    return ctx.downloads_dir / learning_course_key(markdown_path)


def task_config_path_for_markdown(ctx: TaskStoreContext, markdown_path: Path) -> Path:
    markdown_path = markdown_path.resolve()
    return ctx.task_config_dir / f"{ctx.learning_course_key(markdown_path)}_{ctx.task_config_name}"


def task_config_sidecar_path_for_markdown(ctx: TaskStoreContext, markdown_path: Path) -> Path:
    return course_download_dir(ctx, markdown_path.resolve()) / ctx.task_config_name


def review_requirements_path_for_markdown(ctx: TaskStoreContext, markdown_path: Path) -> Path:
    markdown_path = markdown_path.resolve()
    return ctx.task_config_dir / f"{ctx.learning_course_key(markdown_path)}_{ctx.review_requirements_name}"


def review_requirements_sidecar_path_for_markdown(ctx: TaskStoreContext, markdown_path: Path) -> Path:
    return course_download_dir(ctx, markdown_path.resolve()) / ctx.review_requirements_name


def markdown_section(title: str, lines: list[str]) -> list[str]:
    cleaned = [line for line in lines if str(line).strip()]
    if not cleaned:
        return []
    return ["", f"## {title}", "", *cleaned]


def _is_submission_instruction(text: str) -> bool:
    compact = str(text or "").lower()
    patterns = (
        "05_submit",
        "正式提交",
        "自查评审成绩",
        ".docx",
        "上交",
        "上传",
        "提交文件",
        "提交规则",
        "提交成功",
        "云端",
    )
    return any(pattern in compact for pattern in patterns)


def _review_snapshot_lines(text: str, max_chars: int = 12000) -> str:
    kept: list[str] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line or _is_submission_instruction(line):
            continue
        kept.append(raw_line)
    return "\n".join(kept).strip()[:max_chars]


def generate_review_requirements_markdown(
    ctx: TaskStoreContext,
    markdown_path: Path,
    config: dict[str, Any],
) -> str:
    requirements = ctx.learning_task_requirements_from_config(config)
    lines = [
        "# 自查评审要求",
        "",
        f"- 来源 md：{markdown_path.name}",
        f"- 来源指纹：{ctx.learning_course_content_key(markdown_path)}",
        f"- 课程：{requirements.get('course_title') or markdown_path.stem}",
        f"- 学科：{requirements.get('subject') or '未标注'}",
        f"- 生成时间：{ctx.now_text()}",
        "",
        "> 本文件由导入 md 时生成，供本地 Codex 自查读取；本系统只提交 JSON 评价结果，因此本文件不保留如何上交、打包、生成提交文件等流程要求。",
    ]

    question_lines = []
    for entry in requirements.get("questions") or []:
        if isinstance(entry, dict):
            item_text = ctx.format_requirement_item(entry, "question")
        else:
            item_text = str(entry).strip()
        if item_text:
            question_lines.append(f"- {item_text}")
    lines.extend(markdown_section("作业问题", question_lines))

    red_flag_lines = []
    for entry in requirements.get("red_flags") or []:
        if isinstance(entry, dict):
            item_text = ctx.format_requirement_item(entry, "rule")
        else:
            item_text = str(entry).strip()
        if item_text:
            red_flag_lines.append(f"- {item_text}")
    lines.extend(markdown_section("红线/退回规则", red_flag_lines))

    grading_lines = []
    for entry in requirements.get("grading_rules") or []:
        if isinstance(entry, dict):
            item_text = ctx.format_requirement_item(entry, "rule")
        else:
            item_text = str(entry).strip()
        if item_text:
            grading_lines.append(f"- {item_text}")
    lines.extend(markdown_section("评分/审核规则", grading_lines))

    student_check_rule = str(requirements.get("student_check_rule") or "").strip()
    rule_lines = []
    if student_check_rule:
        rule_lines.append(f"- 学生自查：{student_check_rule}")
    lines.extend(markdown_section("补充审查指令", rule_lines))

    review_requirements_text = str(
        requirements.get("review_requirements_text") or config.get("review_requirements_text") or ""
    ).strip()
    review_snapshot = _review_snapshot_lines(review_requirements_text)
    if review_snapshot:
        lines.extend(["", "## 老师原始测评要求摘要", "", review_snapshot])

    if len(lines) <= 8:
        lines.extend([
            "",
            "## 未解析到明确评审规则",
            "",
            "- 请检查原始 md 是否包含评分规则、退回规则或审查规则。",
        ])
    return "\n".join(lines).strip() + "\n"


def write_review_requirements_for_markdown(
    ctx: TaskStoreContext,
    markdown_path: Path,
    config: dict[str, Any],
) -> Path:
    r"""写 review_requirements.md，并**返回权威副本**（user_data 下的 canonical）。

    2026-11-09 现场：两名学生点「开始自查」直接失败在 ``[Errno 13] Permission denied``。
    原因之一就是这里——课程目录（md 常从微信/共享盘/只读课程包导入）不可写时，
    sidecar 的 ``write_text`` 会把整条自查链路拦死；而调用方拿到的返回值又是 sidecar，
    于是「读正文」这一步也被绑在只读目录上。

    现在的契约：
    * canonical（``user_data\data\learning_task_configs``）是权威副本，写失败才算真失败；
    * sidecar（课程目录里的同名文件）只是给老师和人工排查看的提示物，写不进去就跳过；
    * **返回值恒为 canonical**，调用方永远不会拿到一个「写不进去的路径」。
    """
    content = generate_review_requirements_markdown(ctx, markdown_path, config)
    canonical_path = review_requirements_path_for_markdown(ctx, markdown_path)
    sidecar_path = review_requirements_sidecar_path_for_markdown(ctx, markdown_path)
    write_guard.write_text(canonical_path, content, what="review_requirements.md")
    try:
        # 内容没变就不重写：每次刷新课程都往只读目录撞一次 EACCES 没有任何收益。
        write_guard.write_text(sidecar_path, content, what="review_requirements.md 课程目录副本")
    except write_guard.WriteGuardError as exc:
        write_guard.note_warning(f"review_requirements.md 课程目录副本写入失败，已跳过（不影响自查）：{exc}")
    return canonical_path


def ensure_review_requirements(
    ctx: TaskStoreContext,
    markdown_path: Path,
    config: dict[str, Any] | None = None,
) -> Path:
    markdown_path = markdown_path.resolve()
    if config is None:
        for candidate_path in (
            task_config_path_for_markdown(ctx, markdown_path),
            task_config_sidecar_path_for_markdown(ctx, markdown_path),
        ):
            if not candidate_path.exists():
                continue
            try:
                config = ctx.load_valid_task_config_cache(markdown_path, candidate_path)
            except ValueError:
                continue
            if config:
                break
    if config is None:
        raise FileNotFoundError("缺少当前 md 对应的有效 task_config.json，无法生成 review_requirements.md。")
    return write_review_requirements_for_markdown(ctx, markdown_path, config)
