from __future__ import annotations

"""Compatibility facade for older scripts.

The desktop app now uses workflows/, services/, learning/, storage/ directly.
Keep this module thin: do not add real business logic here.
"""

from pathlib import Path
from typing import Any

from learning import homework_store, md_parser, progress_io, progress_store, task_requirements, task_store, video_items
from services import codex_service, douyin_service, video_service
from storage import config_store, report_store, runtime_utils, submission_store
from workflows import course_view, download_video, import_md, learning_progress, runtime_context, submit_review, task_config_generate


ROOT = runtime_context.ROOT
PACKAGE_DIR = runtime_context.PACKAGE_DIR
SYSTEM_DIR = runtime_context.SYSTEM_DIR
USER_DATA_DIR = runtime_context.USER_DATA_DIR
DATA_DIR = runtime_context.DATA_DIR
CONFIG_DIR = runtime_context.CONFIG_DIR
RULES_DIR = runtime_context.RULES_DIR
REPORTS_DIR = runtime_context.REPORTS_DIR
LOGS_DIR = runtime_context.LOGS_DIR
SCHEMAS_DIR = runtime_context.SCHEMAS_DIR
DEFAULT_DOWNLOADS_DIR = video_service.default_downloads_dir()
LEARNING_PROGRESS_PATH = course_view.LEARNING_PROGRESS_PATH
LEARNING_TASK_CONFIG_DIR = runtime_context.LEARNING_TASK_CONFIG_DIR
LEARNING_TASK_CONFIG_NAME = runtime_context.LEARNING_TASK_CONFIG_NAME
LEARNING_TASK_CONFIG_SOURCE_POLICY = runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY
DB_PATH = runtime_context.DB_PATH
CONFIG_PATH = runtime_context.CONFIG_PATH
CLIENT_CONFIG_PATH = runtime_context.CLIENT_CONFIG_PATH
UI_STATE_PATH = runtime_context.UI_STATE_PATH
APP_VERSION = config_store.APP_VERSION
NODEJS_DOWNLOAD_URL = codex_service.NODEJS_DOWNLOAD_URL


def app_root() -> Path:
    return ROOT


def ensure_dirs() -> None:
    runtime_context.ensure_dirs()


def now_text() -> str:
    return runtime_utils.now_text()


def now_iso_text() -> str:
    return runtime_utils.now_iso_text()


def safe_filename(value: str, max_length: int = 80) -> str:
    return runtime_utils.safe_filename(value, max_length=max_length)


def short_hash(text: str, length: int = 10) -> str:
    return runtime_utils.short_hash(text, length=length)


def learning_course_key(markdown_path: Path) -> str:
    return runtime_utils.learning_course_key(markdown_path)


def learning_course_content_key(markdown_path: Path) -> str:
    return runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)


def learning_video_id(url: str) -> str:
    return runtime_utils.learning_video_id(url)


def read_text_smart(path: Path) -> str:
    return runtime_utils.read_text_smart(path)


def set_downloads_dir(path: str | Path | None) -> Path:
    return video_service.set_downloads_dir(path)


def downloads_dir_info(path: str | Path | None = None) -> dict[str, Any]:
    return video_service.downloads_dir_info(path)


def format_bytes(size: int) -> str:
    return video_service.format_bytes(size)


def initialize_learning_course(markdown_path: Path) -> dict[str, Any]:
    return import_md.initialize_course(markdown_path)


def get_learning_course(markdown_path: Path, sync: bool = True) -> dict[str, Any]:
    return course_view.get_learning_course(markdown_path, sync=sync)


def ensure_learning_task_config(markdown_path: Path, prefer_codex: bool = True) -> dict[str, Any]:
    return task_config_generate.ensure_task_config(markdown_path, prefer_codex=prefer_codex)


def generate_learning_task_config(markdown_path: Path, prefer_codex: bool = True) -> dict[str, Any]:
    if prefer_codex:
        return task_config_generate.generate_with_codex(markdown_path)
    return task_config_generate.ensure_task_config(markdown_path, prefer_codex=False)


def load_learning_task_config(markdown_path: Path) -> dict[str, Any]:
    return runtime_context.load_task_config(markdown_path)


def task_config_path_for_markdown(markdown_path: Path) -> Path:
    return runtime_context.task_config_path_for_markdown(markdown_path)


def task_config_sidecar_path_for_markdown(markdown_path: Path) -> Path:
    return task_store.task_config_sidecar_path_for_markdown(runtime_context.task_store_context(), markdown_path)


def review_requirements_path_for_markdown(markdown_path: Path) -> Path:
    return task_store.review_requirements_path_for_markdown(runtime_context.task_store_context(), markdown_path)


def review_requirements_sidecar_path_for_markdown(markdown_path: Path) -> Path:
    return task_store.review_requirements_sidecar_path_for_markdown(runtime_context.task_store_context(), markdown_path)


def ensure_review_requirements(markdown_path: Path) -> Path:
    return runtime_context.ensure_review_requirements(markdown_path)


def learning_homework_fields(markdown_path: Path) -> list[dict[str, str]]:
    return progress_store.homework_fields(markdown_path)


def learning_homework_output_files(markdown_path: Path) -> dict[str, str]:
    return progress_store.homework_output_files(markdown_path)


def learning_homework_dir(markdown_path: Path, task_dir: Path) -> Path:
    return progress_store.homework_dir(markdown_path, task_dir)


def learning_task_requirements(markdown_path: Path) -> dict[str, Any]:
    return runtime_context.learning_task_requirements(markdown_path)


def format_learning_task_requirements(markdown_path: Path, max_items: int = 50) -> str:
    return runtime_context.format_learning_task_requirements(markdown_path, max_items=max_items)


def extract_video_items_from_markdown(markdown_path: Path) -> list[dict[str, Any]]:
    return md_parser.extract_video_items(markdown_path)


def extract_video_links_from_markdown(markdown_path: Path) -> list[str]:
    return md_parser.extract_video_links(markdown_path)


def learning_day_key(value: Any, safe_filename=runtime_utils.safe_filename) -> str:
    return video_items.day_key(value, safe_filename=safe_filename)


def learning_day_label(day_key: str) -> str:
    return video_items.day_label(day_key)


def filter_learning_items_by_day(items: list[dict[str, Any]], day_key: str | None) -> list[dict[str, Any]]:
    normalized = video_items.day_key(day_key, safe_filename=runtime_utils.safe_filename)
    if normalized == video_items.LEARNING_ALL_DAYS_KEY:
        return list(items)
    return [item for item in items if video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == normalized]


def record_learning_video_watch(markdown_path: Path, video_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return learning_progress.record_video_watch(markdown_path, video_id, payload)


def set_learning_video_completed(markdown_path: Path, video_id: str, completed: bool) -> dict[str, Any]:
    return learning_progress.set_video_completed(markdown_path, video_id, completed)


def load_learning_video_homework(markdown_path: Path, video_id: str) -> dict[str, Any]:
    return learning_progress.load_video_homework(markdown_path, video_id)


def save_learning_video_homework(markdown_path: Path, video_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return learning_progress.save_video_homework(markdown_path, video_id, payload)


def load_learning_progress() -> dict[str, Any]:
    return progress_io.load_progress(LEARNING_PROGRESS_PATH)


def save_learning_progress(progress: dict[str, Any]) -> None:
    progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)


def check_video_downloader_available() -> dict[str, Any]:
    return video_service.check_downloader_available()


def bundled_ffmpeg_path() -> str | None:
    return video_service.bundled_ffmpeg_path()


def is_bilibili_url(url: str) -> bool:
    return video_service.is_bilibili_url(url)


def is_douyin_url(url: str) -> bool:
    return video_service.is_douyin_url(url)


def normalize_video_download_error(url: str, exc: Exception, cookies_from_browser: str = "") -> dict[str, str]:
    return video_service.normalize_video_download_error(url, exc, cookies_from_browser)


def download_learning_videos_from_markdown(
    markdown_path: Path,
    *,
    day_key: str,
    cookies_from_browser: str = "",
    cookies_file: str | Path | None = None,
    progress_callback=None,
) -> dict[str, Any]:
    cookie_mode = "file" if cookies_file else cookies_from_browser
    return download_video.download_learning_videos(
        markdown_path,
        day_key=day_key,
        cookie_mode=cookie_mode,
        cookies_file=str(cookies_file or ""),
        progress_callback=progress_callback,
    )


def delete_learning_course_videos(markdown_path: Path, day_key: str | None = None) -> dict[str, Any]:
    return download_video.delete_learning_course_videos(markdown_path, day_key=day_key)


def load_douyin_cookie_dict(cookies_file: str | Path | None = None) -> dict[str, str]:
    return douyin_service.load_cookie_dict(cookies_file)


def validate_douyin_cookies(cookies: dict[str, str]) -> tuple[bool, list[str]]:
    return douyin_service.validate_cookies(cookies)


def capture_douyin_cookies_with_edge(
    timeout_seconds: int = 90,
    progress_callback=None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    return douyin_service.capture_cookies_with_edge(
        timeout_seconds=timeout_seconds,
        progress_callback=progress_callback,
        force_refresh=force_refresh,
    )


def download_douyin_learning_item(url: str, task_dir: Path, cookies: dict[str, str], emit, max_attempts: int = 2) -> dict[str, Any]:
    return douyin_service.download_learning_item(url, task_dir, cookies, emit, max_attempts=max_attempts)


def file_sha256(path: Path) -> str:
    return submission_store.file_sha256(path)


def source_content_sha256(path: Path) -> str:
    return submission_store.source_content_sha256(path)


def load_config() -> config_store.AppConfig:
    return runtime_context.load_config()


def init_db() -> None:
    submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)


row_to_dict = submission_store.row_to_dict
get_submission = lambda submission_id: submission_store.get_submission(runtime_context.DB_PATH, submission_id)
list_submissions = lambda: submission_store.list_submissions(runtime_context.DB_PATH)
list_submissions_by_student = lambda student_id: submission_store.list_submissions_by_student(runtime_context.DB_PATH, student_id)
find_duplicate_submission = lambda submission: submission_store.find_duplicate_submission(runtime_context.DB_PATH, submission)
save_submission_dedup = lambda submission: submission_store.save_submission_dedup(runtime_context.DB_PATH, submission)
derive_submission_content_sha256 = submission_store.derive_submission_content_sha256
normalize_duplicate_submissions = lambda: submission_store.normalize_duplicate_submissions(runtime_context.DB_PATH)
save_submission = lambda submission: submission_store.save_submission(runtime_context.DB_PATH, submission)
update_submission = lambda submission_id, **updates: submission_store.update_submission(runtime_context.DB_PATH, submission_id, **updates)
json_or_empty = runtime_utils.json_or_empty


find_codex_command = codex_service.find_codex_command
find_npm_command = codex_service.find_npm_command
check_npm_available = codex_service.check_npm_available
codex_cli_setup_status = codex_service.setup_status
install_codex_cli_with_npm = codex_service.install_cli_with_npm
run_codex_process = codex_service.run_codex_process
check_codex_available = codex_service.check_available
codex_connection_note = codex_service.connection_note
codex_unavailable_result = codex_service.unavailable_result
parse_json_result = codex_service.parse_json_result
codex_failure_result = codex_service.failure_result
normalize_review_result = codex_service.normalize_review_result
probe_codex_engine = codex_service.probe_engine
call_codex = codex_service.call_codex
find_review_documents = codex_service.find_review_documents
build_codex_input_index = codex_service.build_input_index


def save_self_check_report(submission_id: str, fields: dict[str, str], result: dict[str, Any]) -> Path:
    return report_store.save_self_check_report(runtime_context.report_context(), submission_id, fields, result)


def build_review_result_upload_payload(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return report_store.build_review_result_upload_payload(runtime_context.report_context(), *args, **kwargs)


def save_review_result_upload_payload(*args: Any, **kwargs: Any) -> Path:
    return report_store.save_review_result_upload_payload(runtime_context.report_context(), *args, **kwargs)


def __getattr__(name: str) -> Any:
    raise AttributeError(
        f"app.{name} 已从真实实现中移除。请改用 workflows/services/learning/storage 中的对应模块；"
        f"旧完整实现已从当前 debug 版本中移除。"
    )


def main() -> None:
    print("当前请运行：python desktop_app.py")


if __name__ == "__main__":
    main()
