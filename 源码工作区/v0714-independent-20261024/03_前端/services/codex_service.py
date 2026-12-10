from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable


ProgressCallback = Callable[[str], None]


from storage import path_context, write_guard
from services import codex_cli_runtime
from services import codex_input_index
from services import codex_result_parser


ROOT = path_context.ROOT
REPORTS_DIR = path_context.REPORTS_DIR
RULES_DIR = path_context.RULES_DIR
NODEJS_DOWNLOAD_URL = codex_cli_runtime.NODEJS_DOWNLOAD_URL
STUDENT_RULES_PATH = RULES_DIR / "student_check.md"
TEACHER_RULES_PATH = RULES_DIR / "teacher_review.md"
REVIEW_RESULT_SCHEMA_PATH = path_context.SCHEMAS_DIR / "codex_review_result.schema.json"
PROBE_SCHEMA_PATH = path_context.SCHEMAS_DIR / "codex_probe.schema.json"
REVIEW_DOC_KEYWORDS = codex_input_index.REVIEW_DOC_KEYWORDS
REVIEW_DOC_EXTENSIONS = codex_input_index.REVIEW_DOC_EXTENSIONS
CODEX_TEXT_EXTENSIONS = codex_input_index.CODEX_TEXT_EXTENSIONS
CODEX_DOCUMENT_EXTENSIONS = codex_input_index.CODEX_DOCUMENT_EXTENSIONS
VIDEO_MEDIA_EXTENSIONS = codex_input_index.VIDEO_MEDIA_EXTENSIONS
LEARNING_IMAGE_ASSET_EXTENSIONS = codex_input_index.LEARNING_IMAGE_ASSET_EXTENSIONS


def _codex_candidate_paths() -> list[Path]:
    return codex_cli_runtime.codex_candidate_paths()


def _subprocess_window_options() -> dict[str, Any]:
    return codex_cli_runtime.subprocess_window_options()


def _codex_process_options() -> dict[str, Any]:
    return codex_cli_runtime.codex_process_options()


def find_codex_command() -> list[str] | None:
    return codex_cli_runtime.find_codex_command()


def find_npm_command() -> list[str] | None:
    return codex_cli_runtime.find_npm_command()


def check_npm_available(root: Path = ROOT, nodejs_url: str = NODEJS_DOWNLOAD_URL) -> dict[str, Any]:
    return codex_cli_runtime.check_npm_available(root=root, nodejs_url=nodejs_url)


def check_available(root: Path = ROOT) -> dict[str, Any]:
    return codex_cli_runtime.check_available(root=root)


def setup_status(root: Path = ROOT, nodejs_url: str = NODEJS_DOWNLOAD_URL) -> dict[str, Any]:
    return codex_cli_runtime.setup_status(root=root, nodejs_url=nodejs_url)


def install_cli_with_npm(
    progress_callback: ProgressCallback | None = None,
    timeout: int = 300,
    root: Path = ROOT,
    nodejs_url: str = NODEJS_DOWNLOAD_URL,
) -> dict[str, Any]:
    return codex_cli_runtime.install_cli_with_npm(
        progress_callback=progress_callback,
        timeout=timeout,
        root=root,
        nodejs_url=nodejs_url,
    )


CodexProcessCancelled = codex_cli_runtime.CodexProcessCancelled


def run_codex_process(
    command: list[str],
    *,
    cwd: Path,
    timeout: int,
    input_text: str | None = None,
    cancel_event: Any | None = None,
) -> subprocess.CompletedProcess[str]:
    return codex_cli_runtime.run_codex_process(
        command,
        cwd=cwd,
        timeout=timeout,
        input_text=input_text,
        cancel_event=cancel_event,
    )


def connection_note() -> str:
    return (
        "本软件优先调用命令行 Codex CLI（codex.cmd / codex.exe / codex），"
        "因为 CLI 支持 codex exec 自动化，最容易、最快接上。"
        "Codex 桌面应用和 VSCode 插件主要是交互界面，不提供比 CLI 更稳定的外部自动调用入口。"
    )


# Codex 服务端在模型不可用时返回的错误特征（例如：
#   404 Not Found: Model "gpt-5.6-luna" is not available for this group）
MODEL_UNAVAILABLE_MARKERS: tuple[str, ...] = (
    "is not available for this group",
    "model_not_found",
    "model not found",
    "model is not available",
    "model is not supported",
    "unknown model",
    "invalid model",
    "unsupported model",
    "model does not exist",
    "no such model",
    "模型不存在",
    "模型不可用",
)

_MODEL_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r'model\s+"([^"\r\n]+)"\s+(?:is\s+)?not\s+available', re.IGNORECASE),
    re.compile(r"['\"]([A-Za-z0-9._\-/]+)['\"]\s+model\s+is\s+not\s+supported", re.IGNORECASE),
    re.compile(r'model\s+"([^"\r\n]+)"\s+(?:was\s+)?not\s+found', re.IGNORECASE),
    re.compile(r'unknown\s+model\s*[:：]?\s*["\']?([A-Za-z0-9._\-/]+)', re.IGNORECASE),
    re.compile(r'模型\s*["\']?([A-Za-z0-9._\-/]+)["\']?\s*(?:不可用|不存在)', re.IGNORECASE),
)


def unavailable_model_from_text(*parts: Any) -> tuple[bool, str]:
    """Detect the "model is not available" failure and return its model name.

    Returns ``(matched, model_name)``. ``matched`` is True when the combined
    Codex output clearly indicates the configured model cannot be used
    (HTTP 404 / model not available); ``model_name`` may be empty when the
    service response did not include the model name.
    """
    text = "\n".join(str(part or "") for part in parts if part is not None)
    lowered = text.lower()
    if not lowered.strip():
        return False, ""
    matched = any(marker in lowered for marker in MODEL_UNAVAILABLE_MARKERS)
    if not matched and ("404" in lowered and "model" in lowered):
        matched = True
    if not matched:
        return False, ""
    for pattern in _MODEL_NAME_PATTERNS:
        match = pattern.search(text)
        if match:
            return True, str(match.group(1) or "").strip()
    return True, ""


def is_model_unavailable_error(*parts: Any) -> bool:
    return unavailable_model_from_text(*parts)[0]


def without_model_argument(command: list[str]) -> list[str]:
    """Return ``command`` with ``--model <name>`` (and ``-m <name>``) removed."""
    cleaned: list[str] = []
    skip_next = False
    for part in command:
        if skip_next:
            skip_next = False
            continue
        text = str(part)
        if text in {"--model", "-m"}:
            skip_next = True
            continue
        if text.startswith("--model=") or text.startswith("-m="):
            continue
        cleaned.append(text)
    return cleaned


def command_has_model_override(command: list[str]) -> bool:
    return any(str(part) in {"--model", "-m"} or str(part).startswith(("--model=", "-m=")) for part in command)



def unavailable_result(status: dict[str, Any]) -> dict[str, Any]:
    issue = status.get("error") or status.get("summary") or "Codex CLI 不可用。"
    suggestion = status.get("suggestion") or "请先点击“检测”或“修复 Codex CLI”；如果是模型调用失败，请检查 cc-switch/API 配置。"
    command_text = str(status.get("command") or "").strip()
    technical_error = {
        "code": "codex_missing" if not command_text else "codex_launch_failed",
        "message": str(issue),
        "retryable": False,
    }
    return {
        "passed": False,
        "status": "error",
        # 2026-11-09：这条结果也可能出现在「已跳过 AI 自查、提交待人工复核」的载荷里，
        # 原文案「作业不会提交」与事实相反，教师端会误判。改成中性描述。
        "summary": "本机 Codex 不可用，本次没有进行 AI 自查。",
        "issues": [str(issue)],
        "suggestions": [str(suggestion)],
        "evidence": [f"检测命令：{command_text}"],
        "raw_output": json.dumps(status, ensure_ascii=False, indent=2),
        "engine": "codex",
        "duration_seconds": 0,
        "return_code": None,
        "technical_error": technical_error,
        "retryable": False,
    }


def _json_parse_variants(text: str) -> list[str]:
    return codex_result_parser.json_parse_variants(text)


def _extract_balanced_json_object(text: str) -> str:
    return codex_result_parser.extract_balanced_json_object(text)


def parse_json_result(raw: str) -> dict[str, Any]:
    return codex_result_parser.parse_json_result(raw)


def failure_result(
    raw_output: str,
    return_code: int | None,
    duration: float,
    command: list[str],
    output_file: Path | None = None,
) -> dict[str, Any]:
    return codex_result_parser.failure_result(raw_output, return_code, duration, command, output_file)


def normalize_review_result(parsed: dict[str, Any]) -> dict[str, Any]:
    return codex_result_parser.normalize_review_result(parsed)


def normalize_review_result_v2(
    parsed: dict[str, Any],
    *,
    rule_version: str = "",
    input_snapshot_id: str = "",
    technical_error: dict[str, Any] | None = None,
    retryable: bool = False,
    eval_total: float | None = None,
) -> dict[str, Any]:
    return codex_result_parser.normalize_review_result_v2(
        parsed,
        rule_version=rule_version,
        input_snapshot_id=input_snapshot_id,
        technical_error=technical_error,
        retryable=retryable,
        eval_total=eval_total,
    )


def _eval_total_from_rules(rules_path: Path) -> float | None:
    """从老师规则文本抠本题满分（只认“每单元 N 分”/“满分 N 分”，抠不到返回 None）。

    老师规则（review_requirements.md / task_config.grading_rules）里本来就写着
    “每单元 30 分每题 10 分”；这里只把它读出来传给 normalize 做 max_score 兜底，
    不改任何规则内容。抠不到、非法值一律返回 None（调用方行为与改前一致）。
    """
    try:
        text = rules_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for pattern in (r"每单元\s*(\d+(?:\.\d+)?)\s*分", r"满分\s*(\d+(?:\.\d+)?)\s*分"):
        match = re.search(pattern, text)
        if match:
            try:
                total = float(match.group(1))
            except ValueError:
                return None
            if 0 < total <= 1000:
                return total
            return None
    return None


def _rules_version(rules_path: Path) -> str:
    """Short sha256 of the rule file used for this review (rule_version)."""
    try:
        if not rules_path.exists():
            return ""
        return hashlib.sha256(rules_path.read_bytes()).hexdigest()[:8]
    except OSError:
        return ""


def _input_snapshot_id(input_index: dict[str, Any]) -> str:
    """Return a deterministic id for the exact review input content."""
    text = input_index.get("text")
    if isinstance(text, str):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    path_text = str(input_index.get("path") or "")
    if path_text:
        try:
            return hashlib.sha256(Path(path_text).read_bytes()).hexdigest()[:16]
        except OSError:
            pass
    return ""


def _validate_probe_result(parsed: dict[str, Any]) -> list[str]:
    expected = {
        "passed": True,
        "summary": "OK",
        "issues": [],
        "warnings": [],
        "suggestions": [],
        "evidence": ["codex-json-probe"],
    }
    issues: list[str] = []
    for key, expected_value in expected.items():
        if parsed.get(key) != expected_value:
            issues.append(f"{key} 字段不符合预期")
    return issues


def probe_engine(
    timeout: int = 60,
    root: Path = ROOT,
    reports_dir: Path = REPORTS_DIR,
    *,
    cancel_event: Any | None = None,
    command_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    status = command_status or check_available(root=root)
    if not status.get("ok"):
        return status

    command_list = status.get("command_list")
    command = [str(part) for part in command_list] if isinstance(command_list, list) else find_codex_command()
    if not command:
        return status

    probe_dir = reports_dir / "_codex_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    output_file = reports_dir / f"codex-probe-{uuid.uuid4().hex}.json"
    prompt = (
        "请只输出一个 JSON 对象，不要输出 Markdown，不要解释。\n"
        "JSON 必须严格等于："
        '{"passed":true,"summary":"OK","issues":[],"warnings":[],"suggestions":[],"evidence":["codex-json-probe"]}'
    )
    exec_command = command + [
        "exec",
        "--cd",
        str(probe_dir),
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
    ]
    if PROBE_SCHEMA_PATH.exists():
        exec_command.extend(["--output-schema", str(PROBE_SCHEMA_PATH)])
    exec_command.extend(["--output-last-message", str(output_file), "-"])

    started = time.time()
    try:
        completed = run_codex_process(
            exec_command,
            cwd=root,
            timeout=timeout,
            input_text=prompt,
            cancel_event=cancel_event,
        )
    except CodexProcessCancelled:
        raise
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "summary": "Codex 模型连接检测超时。",
            "command": " ".join(command),
            "version": status.get("version", ""),
            "error": f"检测超过 {timeout} 秒仍未完成。",
            "suggestion": "请检查网络或 Codex 模型服务配置后重试。",
        }
    except OSError as exc:
        return {
            "ok": False,
            "summary": "Codex CLI 无法启动。",
            "command": " ".join(command),
            "version": status.get("version", ""),
            "error": str(exc),
            "suggestion": "请确认命令行可以运行 codex.cmd --version。",
        }

    raw = ""
    if output_file.exists():
        raw = output_file.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        raw = (completed.stdout or completed.stderr or "").strip()
    try:
        parsed = parse_json_result(raw)
    except json.JSONDecodeError:
        failure = failure_result(raw, completed.returncode, time.time() - started, exec_command, output_file)
        return {
            "ok": False,
            "summary": failure["summary"],
            "command": " ".join(command),
            "version": status.get("version", ""),
            "error": "\n".join(failure["issues"]),
            "suggestion": "\n".join(failure["suggestions"]),
            "duration_seconds": failure["duration_seconds"],
        }

    validation_issues = _validate_probe_result(parsed)
    ok = completed.returncode == 0 and not validation_issues
    return {
        "ok": ok,
        "summary": "Codex CLI、模型连接和结构化 JSON 输出均可用。" if ok else "Codex 结构化 JSON 能力检测未通过。",
        "command": " ".join(command),
        "version": status.get("version", ""),
        "error": "" if ok else "; ".join(validation_issues) or json.dumps(parsed, ensure_ascii=False),
        "suggestion": "" if ok else "请点击“检测”复查；如果连续失败，请检查 cc-switch/API 配置、网络和模型服务状态。",
        "duration_seconds": round(time.time() - started, 2),
        "raw_output": raw[-2000:],
    }


def _index_stats(input_index: dict[str, Any]) -> dict[str, Any]:
    """P1-1：自查结果附索引统计——摘录字数 vs 提交 MD 总字数，一眼看出材料全不全。"""
    completeness = input_index.get("index_completeness") or {}
    excerpt_chars = int(input_index.get("excerpt_chars") or 0)
    total_chars = int(completeness.get("submission_md_total_chars") or 0)
    missing = completeness.get("missing_questions") or []
    missing_task_ids = completeness.get("missing_task_ids") or []
    missing_task_ranges = completeness.get("missing_task_id_ranges") or ""
    missing_p_questions = completeness.get("missing_p_questions") or []
    missing_eval_blocks = int(completeness.get("missing_eval_blocks") or 0)
    incomplete_reason = str(completeness.get("incomplete_reason") or "")
    coverage_text = f"索引摘录 {excerpt_chars} 字 / 提交 MD {total_chars} 字"
    if missing:
        coverage_text += f"；缺第 {', '.join(str(n) for n in missing)} 题"
    if missing_task_ids:
        coverage_text += (
            f"；缺 {missing_task_ranges or '、'.join(str(t) for t in missing_task_ids)}"
            f"（{len(missing_task_ids)} 题）"
        )
    elif missing_p_questions:
        coverage_text += f"；缺 P{', '.join(f'{n:03d}' for n in missing_p_questions)} 题"
    elif missing_eval_blocks:
        coverage_text += f"；缺 {missing_eval_blocks} 个评分块"
    elif incomplete_reason == "no_recognizable_question_ids":
        coverage_text += "；提交 MD 无可识别题号，无法确认摘录完整"
    return {
        "file_count": input_index.get("file_count", 0),
        "total_size": input_index.get("total_size", 0),
        "extracted_count": input_index.get("extracted_count", 0),
        "skipped_count": input_index.get("skipped_count", 0),
        "index_chars": input_index.get("index_chars", 0),
        "excerpt_chars": excerpt_chars,
        "submission_md_total_chars": total_chars,
        "truncated_files": input_index.get("truncated_files") or [],
        "index_complete": bool(completeness.get("complete", True)),
        "missing_questions": missing,
        "missing_task_ids": missing_task_ids,
        "missing_task_id_ranges": missing_task_ranges,
        "missing_p_questions": missing_p_questions,
        "missing_eval_blocks": missing_eval_blocks,
        "incomplete_reason": incomplete_reason,
        "coverage_text": coverage_text,
    }


def call_codex(
    work_dir: Path,
    rules_path: Path,
    role: str,
    submission_meta: dict[str, str],
    *,
    codex_model: str = "",
    reports_dir: Path = REPORTS_DIR,
    root: Path = ROOT,
    cancel_event: Any | None = None,
) -> dict[str, Any]:
    # 报告目录写不进去时要说清路径（D 光盘/只读重定向盘的情况现场出现过）。
    write_guard.ensure_dir(reports_dir, what="自查报告目录")
    codex_command = find_codex_command()
    if not codex_command:
        return unavailable_result(check_available(root=root))

    role_slug = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in role.strip())[:80] or "role"
    output_file = reports_dir / f"codex-{role_slug}-{uuid.uuid4().hex}.json"
    input_index = build_input_index(work_dir, submission_meta, reports_dir=reports_dir)
    completeness = input_index.get("index_completeness") or {}
    if completeness and not completeness.get("complete", True):
        # P1-1：索引不完整——提交 MD 里的题号在摘录里对不上，缺题就直接报错，
        # 别让 Codex 拿半份材料判 failed。题号口径见
        # codex_input_index.check_index_completeness（第 N 题 / T 编号 /
        # P 编号标题 / STUDYCHECK_EVAL_V1 块四路并集；无任何可识别题号时
        # 按保守原则拦下）。
        missing = completeness.get("missing_questions") or []
        missing_task_ids = completeness.get("missing_task_ids") or []
        missing_task_ranges = completeness.get("missing_task_id_ranges") or ""
        missing_p_questions = completeness.get("missing_p_questions") or []
        missing_eval_blocks = int(completeness.get("missing_eval_blocks") or 0)
        incomplete_reason = str(completeness.get("incomplete_reason") or "")
        source_total = (
            len(completeness.get("source_questions") or [])
            or len(completeness.get("source_task_ids") or [])
            or len(completeness.get("source_p_questions") or [])
            or int(completeness.get("source_eval_blocks") or 0)
        )
        if missing_task_ids:
            missing_text = f"缺 {missing_task_ranges}（{len(missing_task_ids)} 题）"
        elif missing:
            missing_text = f"缺第 {', '.join(str(n) for n in missing)} 题"
        elif missing_p_questions:
            missing_text = f"缺 P{', '.join(f'{n:03d}' for n in missing_p_questions)} 题"
        elif missing_eval_blocks:
            missing_text = f"缺 {missing_eval_blocks} 个评分块"
        elif incomplete_reason == "no_recognizable_question_ids":
            missing_text = "提交 MD 无可识别题号（既无“第 N 题”，也无 T 编号/P 编号标题/评分块），无法确认摘录是否含全部题目"
        else:
            missing_text = "摘录不完整"
        excerpt_chars = int(input_index.get("excerpt_chars") or 0)
        total_chars = int(completeness.get("submission_md_total_chars") or 0)
        stats = _index_stats(input_index)
        return {
            "passed": False,
            "status": "error",
            "summary": f"索引不完整：提交 MD 共 {source_total} 题，"
                f"索引摘录{missing_text}，"
                f"摘录 {excerpt_chars} 字 / 提交 MD {total_chars} 字，未调用 Codex。",
            "issues": [f"索引不完整，{missing_text}。"],
            "suggestions": ["请缩小提交范围或检查提交 MD 是否完整后重试；如问题持续请转人工复核。"],
            "evidence": [f"索引摘录 {excerpt_chars} 字 / 提交 MD {total_chars} 字。"],
            "raw_output": "",
            "engine": "codex",
            "duration_seconds": 0,
            "return_code": None,
            "input_index_file": str(input_index.get("path", "")),
            "input_index_stats": stats,
            "index_coverage": stats.get("coverage_text", ""),
            "technical_error": {
                "code": "incomplete_input_index",
                "message": f"索引不完整：{missing_text}。",
                "retryable": False,
            },
            "retryable": False,
        }
    prompt = f"""
你是作业自查助手。只根据下面的“自查输入索引”判断本次提交是否通过；不要读取目录里的其他文件，不要修改、删除或创建文件。

角色：{role}

{input_index.get("text", "")}

只输出一个 JSON 对象，不要 Markdown，不要解释。字段必须包含：
passed:boolean; grade:string; score:number; max_score:number; grade_reason:string; summary:string; issues:string[]; warnings:string[]; suggestions:string[]; evidence:string[]。

判定要求：
1. 优先按索引中的老师规则、学习任务要求和正式提交文件内容判断。
2. 如果提供了图片，必须按“图片证据与题目映射”逐张检查实际内容，并核对学生答案附件、所属题目、文字答案及教师参考图片。图片错误、无关、无法证明答案或与文字/参考图矛盾时必须扣分且不得给满分；关键答案矛盾应判不通过。不得仅凭文字答案正确而忽略错误图片。
3. issues 只放会导致不通过或必须修改的问题；轻微说明放 warnings。
4. 索引中的老师规则若给出满分（如每单元 30 分），score 按该满分打，并同时返回 max_score=该满分；没有分数规则时才按百分制，通过填 score=100，不通过填 score=0，此时 max_score=100。
5. 没有等级规则时，通过填 grade="A"，不通过按严重程度填 C/D/E。
6. 不要因为统一提交文件名不含姓名、学号而判不通过；需要说明时放 warnings。
"""
    command = codex_command + [
        "exec",
        "--cd",
        ".",
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
    ]
    command.extend(["--output-last-message", str(output_file)])
    for image_path in input_index.get("image_paths") or []:
        command.extend(["--image", str(image_path)])
    if codex_model:
        command.extend(["--model", codex_model])
    command.append("-")

    started = time.time()
    parsed = _call_codex_once(
        command=command,
        cwd=work_dir,
        prompt=prompt,
        output_file=output_file,
        input_index=input_index,
        rules_path=rules_path,
        root=root,
        cancel_event=cancel_event,
        started=started,
    )
    if (
        parsed.get("status") == "error"
        and (parsed.get("technical_error") or {}).get("code") == "schema_or_output_failed"
        and parsed.get("retryable")
    ):
        # 相同解析错误最多自动重试一次（防无限重试；超时/取消不自动重试）
        parsed = _call_codex_once(
            command=command,
            cwd=work_dir,
            prompt=prompt,
            output_file=output_file,
            input_index=input_index,
            rules_path=rules_path,
            root=root,
            cancel_event=cancel_event,
            started=started,
        )
    parsed["engine"] = "codex"
    parsed["duration_seconds"] = round(time.time() - started, 2)
    parsed["report_file"] = str(output_file)
    parsed["codex_command"] = " ".join(codex_command)
    parsed["input_index_file"] = str(input_index.get("path", ""))
    parsed["input_index_stats"] = _index_stats(input_index)
    parsed["index_coverage"] = parsed["input_index_stats"].get("coverage_text", "")
    return parsed


def _call_codex_once(
    *,
    command: list[str],
    cwd: Path,
    prompt: str,
    output_file: Path,
    input_index: dict[str, Any],
    rules_path: Path,
    root: Path,
    cancel_event: Any | None,
    started: float,
) -> dict[str, Any]:
    """Run Codex once and return the D-module unified result (run metadata added by caller)."""
    try:
        completed = run_codex_process(
            command,
            cwd=cwd,
            timeout=600,
            input_text=prompt,
            cancel_event=cancel_event,
        )
    except FileNotFoundError:
        status = check_available(root=root)
        result = unavailable_result(status)
        result["return_code"] = None
        result["duration_seconds"] = round(time.time() - started, 2)
        return result
    except OSError as exc:
        executable = str(command[0]) if command else ""
        # Windows 上「拒绝访问」既可能是权限，也可能是安全策略/杀软直接拦进程创建。
        # 把 exe 路径带出来，学生/老师才知道该给谁加白名单。
        result = unavailable_result(
            {
                "ok": False,
                "summary": "Codex CLI 启动失败。",
                "command": " ".join(command),
                "error": str(exc),
                "suggestion": (
                    "请确认本机命令行可以运行 codex.cmd --version，并重新打开本软件。"
                    + (f" 如果提示拒绝访问，多半是安全策略或杀毒软件拦截了 {executable}，"
                       "请把 StudyCheck 和 Codex 加入白名单后重试。" if executable else "")
                ),
            }
        )
        result["return_code"] = None
        result["duration_seconds"] = round(time.time() - started, 2)
        return result
    except subprocess.TimeoutExpired:
        return {
            "passed": False,
            "status": "error",
            "summary": "Codex 审核超时。",
            "issues": ["审核超过 10 分钟仍未完成。"],
            "suggestions": ["缩小作业目录，确认没有大体积无关文件后重试。"],
            "evidence": [],
            "raw_output": "",
            "engine": "codex",
            "duration_seconds": round(time.time() - started, 2),
            "return_code": None,
            "input_index_file": str(input_index.get("path", "")),
            "technical_error": {
                "code": "network_timeout",
                "message": "Codex 审核超过 10 分钟仍未完成。",
                "retryable": True,
            },
            "retryable": True,
        }
    except CodexProcessCancelled:
        return {
            "passed": False,
            "status": "error",
            "cancelled": True,
            "summary": "Codex 自查已取消。",
            "issues": ["用户手动取消了本次 Codex 自查。"],
            "suggestions": ["确认问题处理好后，可以重新点击“自查并提交”。"],
            "evidence": [],
            "raw_output": "",
            "engine": "codex",
            "duration_seconds": round(time.time() - started, 2),
            "return_code": None,
            "input_index_file": str(input_index.get("path", "")),
            "technical_error": {
                "code": "cancelled",
                "message": "用户手动取消了本次 Codex 自查。",
                "retryable": True,
            },
            "retryable": True,
        }

    raw = ""
    if output_file.exists():
        raw = output_file.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        raw = (completed.stdout or completed.stderr or "").strip()

    parsed: dict[str, Any]
    try:
        parsed = normalize_review_result_v2(
            parse_json_result(raw),
            rule_version=_rules_version(rules_path),
            input_snapshot_id=_input_snapshot_id(input_index),
            technical_error=None,
            eval_total=_eval_total_from_rules(rules_path),
        )
    except json.JSONDecodeError:
        parsed = failure_result(raw, completed.returncode, time.time() - started, command, output_file)

    if completed.returncode != 0:
        diagnostic = (completed.stderr or completed.stdout or "")[-4000:]
        parsed["raw_output"] = diagnostic or str(parsed.get("raw_output") or "")
        parsed["passed"] = False
        parsed["status"] = "error"
        parsed["technical_error"] = codex_result_parser.classify_failure(
            parsed.get("raw_output") or "", completed.returncode
        )
        parsed["summary"] = str(parsed["technical_error"].get("message") or "Codex 审核命令执行失败。")
        parsed["retryable"] = bool(parsed["technical_error"].get("retryable"))
    parsed["return_code"] = completed.returncode
    parsed["duration_seconds"] = round(time.time() - started, 2)
    return parsed


def _is_likely_review_document(name: str) -> bool:
    return codex_input_index.is_likely_review_document(name)


def find_review_documents(source_path: Path) -> list[str]:
    return codex_input_index.find_review_documents(source_path)


def _read_text_file(path: Path, max_chars: int) -> str:
    return codex_input_index.read_text_file(path, max_chars)


def _extract_docx_text(path: Path, max_chars: int) -> str:
    return codex_input_index.extract_docx_text(path, max_chars)


def _extract_pdf_text(path: Path, max_chars: int, max_pages: int = 30) -> str:
    return codex_input_index.extract_pdf_text(path, max_chars, max_pages=max_pages)


def _extract_document_text(path: Path, max_chars: int = 8000) -> str:
    return codex_input_index.extract_document_text(path, max_chars)


def build_input_index(
    work_dir: Path,
    meta: dict[str, str],
    max_total_chars: int = 100000,
    *,
    reports_dir: Path = REPORTS_DIR,
) -> dict[str, Any]:
    return codex_input_index.build_input_index(
        work_dir,
        meta,
        max_total_chars=max_total_chars,
        reports_dir=reports_dir,
    )


def nodejs_download_url() -> str:
    return NODEJS_DOWNLOAD_URL


def student_rules_path() -> Path:
    return STUDENT_RULES_PATH


def teacher_rules_path() -> Path:
    return TEACHER_RULES_PATH


_consecutive_retryable_failures: dict[str, int] = {}


def _failure_state_path(reports_dir: Path | None = None) -> Path:
    # REPORTS_DIR is the centrally managed writable D-module runtime location.
    return (reports_dir or REPORTS_DIR) / "codex_review_state.json"


def _load_failure_counters(state_path: Path) -> dict[str, int]:
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    counters = raw.get("consecutive_retryable_failures", {}) if isinstance(raw, dict) else {}
    if not isinstance(counters, dict):
        return {}
    return {
        str(key): max(0, int(value))
        for key, value in counters.items()
        if isinstance(value, int) and not isinstance(value, bool)
    }


def _save_failure_counters(counters: dict[str, int], state_path: Path) -> None:
    """尽力记录「连续技术性失败」次数；写不进去绝不能影响本次自查结果。

    2026-11-09 现场排查发现的真 bug：这里原来只有 try/finally。
    Codex 已经跑完、结论已经拿到，只因写 ``reports\\codex_review_state.json``
    失败（只读/被占用/杀软）就抛 OSError，把一次**成功**的自查判成失败。
    连败计数只用于「连续失败后建议转人工复核」，是提示性状态，不是判定依据。
    """
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = state_path.with_name(f".{state_path.name}.{uuid.uuid4().hex}.tmp")
        payload = {"schema_version": 1, "consecutive_retryable_failures": counters}
        try:
            temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temp_path.replace(state_path)
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError as exc:
        write_guard.note_warning(f"连续失败计数写入失败，已忽略（不影响自查结论）：{exc}")


def _count_consecutive_failures(
    work_dir: Path,
    result: dict[str, Any],
    *,
    reports_dir: Path | None = None,
) -> int:
    """Count consecutive retryable technical failures per homework directory.

    Resets to 0 as soon as any other outcome (passed/failed/warning/
    needs_manual_review/error with a non-retryable code) appears.
    """
    key = str(work_dir.resolve(strict=False))
    state_path = _failure_state_path(reports_dir)
    counters = _load_failure_counters(state_path)
    if result.get("status") == "error" and (result.get("technical_error") or {}).get("code") in codex_result_parser.MANUAL_REVIEW_TRIGGER_CODES:
        counters[key] = counters.get(key, 0) + 1
    else:
        counters.pop(key, None)
    _consecutive_retryable_failures.clear()
    _consecutive_retryable_failures.update(counters)
    _save_failure_counters(counters, state_path)
    return counters.get(key, 0)


def _reset_failure_counter(work_dir: Path, *, reports_dir: Path | None = None) -> None:
    key = str(work_dir.resolve(strict=False))
    state_path = _failure_state_path(reports_dir)
    counters = _load_failure_counters(state_path)
    counters.pop(key, None)
    _consecutive_retryable_failures.clear()
    _consecutive_retryable_failures.update(counters)
    _save_failure_counters(counters, state_path)


def run_student_check(
    work_dir: Path,
    submission_meta: dict[str, str],
    *,
    cancel_event: Any | None = None,
    reports_dir: Path = REPORTS_DIR,
    root: Path = ROOT,
) -> dict[str, Any]:
    result = call_codex(
        work_dir,
        STUDENT_RULES_PATH,
        "学生自查",
        submission_meta,
        cancel_event=cancel_event,
        reports_dir=reports_dir,
        root=root,
    )
    consecutive = _count_consecutive_failures(work_dir, result, reports_dir=reports_dir)
    return codex_result_parser.apply_manual_review_fallback(result, consecutive)


def run_teacher_review(
    work_dir: Path,
    submission_meta: dict[str, str],
    *,
    reports_dir: Path = REPORTS_DIR,
    root: Path = ROOT,
) -> dict[str, Any]:
    result = call_codex(
        work_dir,
        TEACHER_RULES_PATH,
        "老师审核",
        submission_meta,
        reports_dir=reports_dir,
        root=root,
    )
    consecutive = _count_consecutive_failures(work_dir, result, reports_dir=reports_dir)
    return codex_result_parser.apply_manual_review_fallback(result, consecutive)
