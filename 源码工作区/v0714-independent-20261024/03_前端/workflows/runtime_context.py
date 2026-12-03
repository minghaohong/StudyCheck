from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from app_logging import log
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


def _restore_task_config_from_backup(markdown_path: Path) -> dict[str, Any] | None:
    """正式配置缺失时，从最新的匹配自动备份恢复（P08，2026-12-03 连梓浩 STM32）。

    背景：重新解析流程（``web_desktop/actions.py`` 的 ``_task_config_backup``）
    会先把旧配置改名成 ``*.bak-时间戳`` 再写新配置；新配置一旦没落下来，
    正式文件就没了、只剩备份。播放页走 ``load_task_config``，它只查正式文件与
    sidecar、没有自愈，于是直接报「缺少当前 md 对应的有效 task_config.json」。
    另一条加载器（``learning/progress_store._load_task_config``）早有同款恢复，
    但只服务作业保存链路，播放页走不到。

    安全条件（缺一不可，不满足就跳过该备份、试更旧的；一个都没有就返回 None，
    调用方保持原报错）：
    1. 备份可解析为有效 JSON 对象；
    2. ``source_policy`` 为当前策略、``generated_by`` 不是 local-md-parser；
    3. ``source_content_key`` 与当前 md 的内容标识全串一致（文件名 + 正文摘要）；
    4. ``video_tasks`` 为非空列表（零任务的备份恢复了也没用）；
    5. 解析器版本闸门与正常加载一致（archive 生成的旧版备份不恢复）；
    6. 备份里若记了 ``source_markdown_path``、且该文件还在，其内容须与当前 md
       一致（md 挪了位置但正文相同仍可恢复；同名不同内容的不行）；
    7. 原备份只复制不改名、不删除；恢复后校验 SHA-256、重读解析与任务数；
    8. 成功、跳过、无匹配都记日志。

    只在正式文件与 sidecar 都不存在时由 ``load_task_config`` 调用；
    正式文件存在但损坏/不匹配时不走这里（保持现有报错，不扩大范围）。
    另外只扫规范目录下的 ``*.bak-*``（与 ``progress_store`` 的恢复同口径），
    sidecar 目录与 ``write_json_if_changed`` 的无时间戳 ``.bak`` 不在此列。
    """
    config_path = task_config_path_for_markdown(markdown_path)
    parent = config_path.parent
    if not parent.is_dir():
        return None
    expected_content_key = runtime_utils.learning_course_content_key(
        markdown_path, submission_store.file_sha256
    )
    try:
        candidates = sorted(parent.glob(config_path.name + ".bak-*"), reverse=True)
    except OSError:
        return None
    for backup_path in candidates:
        try:
            backup_bytes = backup_path.read_bytes()
        except OSError:
            continue
        backup_sha = hashlib.sha256(backup_bytes).hexdigest()
        try:
            raw = json.loads(backup_bytes.decode("utf-8-sig"))
        except (ValueError, UnicodeError):
            log.info("task_config 备份跳过：%s 解析失败", backup_path.name)
            continue
        if not isinstance(raw, dict):
            log.info("task_config 备份跳过：%s 不是 JSON 对象", backup_path.name)
            continue
        if raw.get("source_policy") != LEARNING_TASK_CONFIG_SOURCE_POLICY:
            log.info("task_config 备份跳过：%s source_policy 不匹配", backup_path.name)
            continue
        if str(raw.get("generated_by") or "") == "local-md-parser":
            log.info("task_config 备份跳过：%s 不是 Codex 解析结果", backup_path.name)
            continue
        if str(raw.get("source_content_key") or "") != expected_content_key:
            log.info("task_config 备份跳过：%s 内容标识与当前 md 不一致", backup_path.name)
            continue
        video_tasks = raw.get("video_tasks")
        if not isinstance(video_tasks, list) or not video_tasks:
            log.info("task_config 备份跳过：%s 没有视频任务", backup_path.name)
            continue
        try:
            archive_version = int(raw.get("archive_parser_version") or 0)
        except (TypeError, ValueError):
            archive_version = 0
        if (
            "archive" in str(raw.get("generated_by") or "")
            and archive_version < md_parser.MD_PARSER_VERSION
        ):
            log.info("task_config 备份跳过：%s 解析器版本过旧", backup_path.name)
            continue
        recorded_md = str(raw.get("source_markdown_path") or "").strip()
        if recorded_md:
            try:
                recorded_path = Path(recorded_md)
                if recorded_path.is_file() and submission_store.file_sha256(
                    recorded_path
                ) != submission_store.file_sha256(markdown_path):
                    log.info("task_config 备份跳过：%s 记录的 md 与当前 md 内容不同", backup_path.name)
                    continue
            except OSError:
                log.info("task_config 备份跳过：%s 记录的 md 无法读取", backup_path.name)
                continue
        # 全部条件通过：复制恢复（原备份保留），再按正常入口重读校验。
        try:
            shutil.copy2(backup_path, config_path)
        except OSError as exc:
            log.warning("task_config 备份恢复失败：%s 复制失败：%s", backup_path.name, exc)
            return None
        try:
            restored_bytes = config_path.read_bytes()
            if hashlib.sha256(restored_bytes).hexdigest() != backup_sha:
                raise ValueError("恢复后文件 SHA-256 与备份不一致")
            config = load_valid_task_config_cache(markdown_path, config_path)
            if config is None or len(config.get("video_tasks") or []) != len(video_tasks):
                raise ValueError("恢复后重读校验失败")
        except (OSError, ValueError) as exc:
            # 校验没过的恢复文件是本函数刚写的，删掉它、恢复调用前状态；
            # 绝不留一份正常入口会拒绝的文件在规范位置上。
            try:
                config_path.unlink()
            except OSError:
                pass
            log.warning("task_config 备份恢复失败：%s 校验未通过：%s", backup_path.name, exc)
            continue
        log.info(
            "task_config 已从自动备份恢复：%s -> %s（%d 个视频任务，SHA-256 %s…）",
            backup_path.name,
            config_path.name,
            len(video_tasks),
            backup_sha[:12],
        )
        return config
    log.info("task_config 缺失且无匹配自动备份：%s", config_path.name)
    return None


def load_task_config(markdown_path: Path) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    if not markdown_path.is_file():
        # G1（P11）：进度里存的 markdown_path 可能指向旧机器/旧用户目录
        # （如 D:\Users\牧馬\...），文件已不在该处。直接按原路径算 key
        # 找不到配置。用共用口径 locate_markdown 归一化到真实文件；
        # 找不到时保持原路径，让调用方如实报「源文件缺失」。
        markdown_path = path_context.locate_markdown(markdown_path)
    ctx = task_store_context()
    for candidate_path in (
        task_store.task_config_path_for_markdown(ctx, markdown_path),
        task_store.task_config_sidecar_path_for_markdown(ctx, markdown_path),
    ):
        config = load_valid_task_config_cache(markdown_path, candidate_path)
        if config:
            return config
    # 正式文件与 sidecar 都不存在：试试自动备份自愈（P08）。自愈本身绝不能
    # 把原来的报错变成别的异常；任何意外都落回原 FileNotFoundError。
    try:
        restored = _restore_task_config_from_backup(markdown_path)
    except Exception:
        restored = None
    if restored is not None:
        return restored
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
