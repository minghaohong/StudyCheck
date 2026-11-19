from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from learning import md_parser, task_requirements, task_store
from services import video_service
from storage import config_store, path_context, report_store, runtime_utils, submission_store


ROOT = path_context.ROOT
PACKAGE_DIR = path_context.PACKAGE_DIR
SYSTEM_DIR = path_context.SYSTEM_DIR
USER_DATA_DIR = path_context.USER_DATA_DIR
DATA_DIR = path_context.DATA_DIR
CONFIG_DIR = path_context.CONFIG_DIR
RULES_DIR = path_context.RULES_DIR
REPORTS_DIR = path_context.REPORTS_DIR
LOGS_DIR = path_context.LOGS_DIR
USER_RUNTIME_DIR = path_context.USER_RUNTIME_DIR
SYSTEM_RUNTIME_DIR = path_context.SYSTEM_RUNTIME_DIR
SCHEMAS_DIR = path_context.SCHEMAS_DIR
VENDOR_DIR = path_context.VENDOR_DIR
DOWNLOADS_DIR = path_context.DOWNLOADS_DIR
LEARNING_TASK_CONFIG_DIR = path_context.LEARNING_TASK_CONFIG_DIR
DB_PATH = path_context.DB_PATH
SYSTEM_CONFIG_PATH = path_context.SYSTEM_CONFIG_PATH
CONFIG_PATH = path_context.CONFIG_PATH
CLIENT_CONFIG_PATH = path_context.CLIENT_CONFIG_PATH
UI_STATE_PATH = path_context.UI_STATE_PATH
STUDENT_RULES_PATH = RULES_DIR / "student_check.md"
LEARNING_TASK_CONFIG_NAME = "task_config.json"
LEARNING_REVIEW_REQUIREMENTS_NAME = "review_requirements.md"
LEARNING_TASK_CONFIG_SOURCE_POLICY = "md-codex-explicit-v3"


def ensure_dirs() -> None:
    for directory in (
        USER_DATA_DIR,
        DATA_DIR,
        CONFIG_DIR,
        REPORTS_DIR,
        LOGS_DIR,
        USER_RUNTIME_DIR,
        DOWNLOADS_DIR,
        LEARNING_TASK_CONFIG_DIR,
    ):
        directory.mkdir(parents=True, exist_ok=True)


def task_config_path_for_markdown(markdown_path: Path) -> Path:
    return LEARNING_TASK_CONFIG_DIR / f"{runtime_utils.learning_course_key(markdown_path)}_{LEARNING_TASK_CONFIG_NAME}"


def task_store_context() -> task_store.TaskStoreContext:
    return task_store.TaskStoreContext(
        downloads_dir=video_service.downloads_dir(),
        task_config_dir=LEARNING_TASK_CONFIG_DIR,
        task_config_name=LEARNING_TASK_CONFIG_NAME,
        review_requirements_name=LEARNING_REVIEW_REQUIREMENTS_NAME,
        safe_filename=runtime_utils.safe_filename,
        learning_course_key=runtime_utils.learning_course_key,
        learning_course_content_key=lambda path: runtime_utils.learning_course_content_key(path, submission_store.file_sha256),
        now_text=runtime_utils.now_text,
        format_requirement_item=task_requirements.format_requirement_item,
        learning_task_requirements_from_config=task_requirements.requirements_from_config,
        load_valid_task_config_cache=load_valid_task_config_cache,
    )


def load_valid_task_config_cache(markdown_path: Path, config_path: Path) -> dict[str, Any] | None:
    if not config_path.exists():
        return None
    raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        return None
    if raw.get("source_policy") != LEARNING_TASK_CONFIG_SOURCE_POLICY or str(raw.get("generated_by") or "") == "local-md-parser":
        raise ValueError("任务配置不是当前 Codex 解析结果，需要重新导入 md。")
    expected_content_key = runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)
    if str(raw.get("source_content_key") or "") != expected_content_key:
        raise ValueError("任务配置缓存不是当前 md 内容，需要重新导入 md。")
    # 课程册解析器升级后，旧缓存里的 duration / 候选备用卡 / 分天结果都是错的，
    # 必须整本重解析，否则学生升级后仍按「0 秒时长 → 1200 秒观看门槛」判进度。
    # 判据用 `"archive" in generated_by` 而不是等于 "local-archive"：生成路径有
    # "local-archive" 与 "codex+local-archive" 两种，写死等号会漏掉后者。
    if (
        "archive" in str(raw.get("generated_by") or "")
        and int(raw.get("archive_parser_version") or 0) < md_parser.MD_PARSER_VERSION
    ):
        raise ValueError("课程册解析器已升级，请重新导入 md 以生成逐卡作业。")
    # v0.7.12：旧版对「完整课程册」只解析了前 4.4% 节选，配置里没有 video_tasks，
    # 179 张卡全被当成一天（自查要求一天看完所有视频）。大文件上的这种旧缓存必须
    # 失效，否则老用户升级后仍然是「今天交不了」。按文件大小判断，避免每次刷新都
    # 重新解析整本 md。
    if not (raw.get("video_tasks") or []):
        try:
            if markdown_path.stat().st_size > 200_000:
                raise ValueError("旧版课程册缓存缺少分天任务，需要重新导入 md。")
        except OSError:
            pass
    return raw


def load_task_config(markdown_path: Path) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    ctx = task_store_context()
    for candidate_path in (
        task_store.task_config_path_for_markdown(ctx, markdown_path),
        task_store.task_config_sidecar_path_for_markdown(ctx, markdown_path),
    ):
        config = load_valid_task_config_cache(markdown_path, candidate_path)
        if config:
            return config
    raise FileNotFoundError("缺少当前 md 对应的有效 task_config.json，请重新导入 md。")


def restore_task_config_from_progress(markdown_path: Path, recovered: dict[str, Any]) -> dict[str, Any]:
    """把进度文件里的有效配置恢复为正式配置，杜绝各接口读取不同来源。

    进度只作为灾备副本。恢复前后都走与正常导入相同的校验，写入使用原子替换；
    不能通过校验的旧配置绝不伪装成可用配置。
    """
    markdown_path = Path(markdown_path).resolve()
    payload = {
        key: value for key, value in dict(recovered or {}).items()
        if not str(key).startswith("_runtime_")
    }
    if payload.get("source_policy") != LEARNING_TASK_CONFIG_SOURCE_POLICY:
        raise ValueError("进度中的任务配置版本过旧，需要重新导入 md。")
    if str(payload.get("generated_by") or "") == "local-md-parser":
        raise ValueError("进度中的任务配置不是可用的 Codex 解析结果。")
    expected = runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)
    if str(payload.get("source_content_key") or "") != expected:
        raise ValueError("进度中的任务配置不属于当前 md。")
    if not isinstance(payload.get("video_tasks"), list) or not payload.get("video_tasks"):
        raise ValueError("进度中的任务配置缺少视频任务。")
    if not isinstance(payload.get("homework_fields"), list):
        raise ValueError("进度中的任务配置缺少作业字段。")
    destination = task_config_path_for_markdown(markdown_path)
    runtime_utils.write_json_if_changed(destination, payload)
    # 写完重新从正式入口读取；只有真正可供作业、自查接口使用才算恢复成功。
    return load_task_config(markdown_path)


def ensure_review_requirements(markdown_path: Path) -> Path:
    config = load_task_config(markdown_path)
    return task_store.ensure_review_requirements(task_store_context(), markdown_path, config=config)


def learning_task_requirements(markdown_path: Path) -> dict[str, Any]:
    config = load_task_config(markdown_path)
    return task_requirements.requirements_from_config(config)


def format_learning_task_requirements(markdown_path: Path, max_items: int = 12) -> str:
    return task_requirements.format_requirements(learning_task_requirements(markdown_path), max_items=max_items)


def format_learning_review_requirements(markdown_path: Path, max_items: int = 12) -> str:
    return task_requirements.format_requirements(
        learning_task_requirements(markdown_path),
        max_items=max_items,
        include_operational_rules=False,
    )


def load_config() -> config_store.AppConfig:
    return config_store.load_config(CONFIG_PATH, CLIENT_CONFIG_PATH, SYSTEM_CONFIG_PATH)


def report_context() -> report_store.ReportStoreContext:
    return report_store.ReportStoreContext(
        reports_dir=REPORTS_DIR,
        student_rules_path=STUDENT_RULES_PATH,
        ensure_dirs=ensure_dirs,
        now_text=runtime_utils.now_text,
        now_iso_text=runtime_utils.now_iso_text,
        safe_filename=runtime_utils.safe_filename,
        short_hash=runtime_utils.short_hash,
        format_bytes=video_service.format_bytes,
        file_sha256=submission_store.file_sha256,
        source_content_sha256=submission_store.source_content_sha256,
        task_config_path_for_markdown=task_config_path_for_markdown,
    )
