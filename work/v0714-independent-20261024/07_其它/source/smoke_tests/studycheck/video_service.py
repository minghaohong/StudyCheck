from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from services import douyin_service
from desktop.download_controller import (
    DownloadController,
    _clear_transient_download_issue_records,
    _compact_download_progress_detail,
    _format_download_issue_summary,
    _progress_message_percent,
)
from learning import day_submit_store
from learning import file_locator
from learning import md_parser
from learning import progress_io
from learning import video_items
from services import video_service
from storage import path_context, runtime_utils, submission_store
from workflows import course_view, download_video, import_md, runtime_context


def _touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _assert_error_shape(result: dict[str, str], detail: str) -> None:
    assert result.get("detail") == detail
    assert result.get("error")
    assert result.get("suggestion")
    assert result.get("error") != detail


def _smoke_paths_and_disk_info(root: Path) -> None:
    default_dir = root / "default-downloads"
    assert video_service.resolve_downloads_dir("", default_dir) == default_dir
    resolved = video_service.resolve_downloads_dir(root / "custom", default_dir)
    assert resolved == (root / "custom").resolve()

    info = video_service.downloads_dir_info_for_path(root / "missing" / "nested")
    assert info["path"].endswith(str(Path("missing") / "nested"))
    assert isinstance(info["free_bytes"], int) and info["free_bytes"] >= 0
    assert isinstance(info["total_bytes"], int) and info["total_bytes"] > 0
    assert info["free_text"]
    assert info["total_text"]


def _smoke_url_detection() -> None:
    assert video_service.is_bilibili_url("https://www.bilibili.com/video/BV1xx411c7mD")
    assert video_service.is_bilibili_url("https://b23.tv/abc123")
    assert not video_service.is_bilibili_url("https://fakebilibili.com/video/BV1xx411c7mD")
    assert not video_service.is_bilibili_url("https://bilibili.com.example.org/video/BV1xx411c7mD")
    assert not video_service.is_bilibili_url("https://www.douyin.com/video/123")

    assert video_service.is_douyin_url("https://www.douyin.com/video/123")
    assert video_service.is_douyin_url("https://www.iesdouyin.com/share/video/123")
    assert not video_service.is_douyin_url("https://notdouyin.com/video/123")
    assert not video_service.is_douyin_url("https://douyin.com.example.org/video/123")
    assert not video_service.is_douyin_url("https://www.bilibili.com/video/BV1xx411c7mD")


def _smoke_markdown_ignores_non_video_links(root: Path) -> None:
    markdown_path = root / "mixed-links.md"
    markdown_path.write_text(
        "\n".join(
            [
                "# mixed links",
                "文档链接：https://github.com/openai/codex",
                "伪 B 站：https://fakebilibili.com/video/BVfake",
                "伪抖音：https://notdouyin.com/video/12345678901",
                "B站视频：https://www.bilibili.com/video/BV1xx411c7mD",
                "抖音页面：https://www.douyin.com/user/not-a-video",
            ]
        ),
        encoding="utf-8",
    )
    links = md_parser.extract_video_links(markdown_path)
    assert links == [
        "https://www.bilibili.com/video/BV1xx411c7mD",
        "https://www.douyin.com/user/not-a-video",
    ]


def _smoke_douyin_url_resolution(root: Path) -> None:
    direct = "https://www.douyin.com/video/12345678901?from=search"
    assert douyin_service.resolve_douyin_download_url(direct) == (direct, "")

    resolved, reason = douyin_service.resolve_douyin_download_url(
        "https://www.iesdouyin.com/share/video/12345678902?region=CN"
    )
    assert resolved == "https://www.iesdouyin.com/video/12345678902"
    assert reason == "path_video"

    resolved, reason = douyin_service.resolve_douyin_download_url(
        "https://www.douyin.com/search/test?modal_id=12345678903"
    )
    assert resolved == "https://www.douyin.com/video/12345678903"
    assert reason == "query_video"

    original_build_opener = douyin_service.urllib.request.build_opener

    class FakeDouyinResponse:
        def __init__(self, final_url: str, html: bytes = b"<html></html>") -> None:
            self.final_url = final_url
            self.html = html

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback) -> bool:
            return False

        def geturl(self) -> str:
            return self.final_url

        def read(self) -> bytes:
            return self.html

    class FakeDouyinOpener:
        def __init__(self, response_factory):
            self.response_factory = response_factory

        def open(self, request, timeout=15):
            return self.response_factory(request, timeout)

    def use_fake_response(response_factory) -> None:
        douyin_service.urllib.request.build_opener = (  # type: ignore[assignment]
            lambda *_handlers: FakeDouyinOpener(response_factory)
        )

    try:
        use_fake_response(
            lambda request, timeout=15: FakeDouyinResponse("https://www.douyin.com/video/12345678906?previous_page=web_code_link")
        )
        resolved, reason = douyin_service.resolve_douyin_download_url("https://v.douyin.com/test/")
        assert resolved == "https://www.douyin.com/video/12345678906"
        assert reason == "non_video_page"

        use_fake_response(
            lambda request, timeout=15: FakeDouyinResponse("https://www.douyin.com/video/12345678907")
        )
        resolved, reason = douyin_service.resolve_douyin_download_url("https://www.douyin.com/shipin/test")
        assert resolved == "https://www.douyin.com/video/12345678907"
        assert reason == "non_video_page"

        use_fake_response(
            lambda request, timeout=15: FakeDouyinResponse(
                "https://www.douyin.com/shipin/test",
                b'<a href="/video/12345678908">video</a>',
            )
        )
        resolved, reason = douyin_service.resolve_douyin_download_url("https://www.douyin.com/shipin/test")
        assert resolved == "https://www.douyin.com/video/12345678908"
        assert reason == "non_video_page"
    finally:
        douyin_service.urllib.request.build_opener = original_build_opener  # type: ignore[assignment]

    original_extract = douyin_service._extract_douyin_video_ids_from_page
    try:
        douyin_service._extract_douyin_video_ids_from_page = lambda url: ["12345678904"]  # type: ignore[assignment]
        resolved, reason = douyin_service.resolve_douyin_download_url("https://www.douyin.com/shipin/abc")
        assert resolved == "https://www.douyin.com/video/12345678904"
        assert reason == "non_video_page"

        douyin_service._extract_douyin_video_ids_from_page = lambda url: []  # type: ignore[assignment]
        unresolved, reason = douyin_service.resolve_douyin_download_url("https://www.douyin.com/user/test")
        assert unresolved == "https://www.douyin.com/user/test"
        assert reason == "non_video_unresolved"
        result = douyin_service.download_learning_item(
            "https://www.douyin.com/user/test",
            root / "douyin-task",
            {},
            lambda message: None,
        )
        assert not result["ok"]
        assert result["failure_reason"] == "video_link_unresolved"
        assert result["retryable"]
        assert "视频编号" in result["error"]
    finally:
        douyin_service._extract_douyin_video_ids_from_page = original_extract  # type: ignore[assignment]


def _smoke_douyin_download_ready_validation() -> None:
    original_extract = douyin_service._extract_douyin_video_ids_from_page
    original_fetch = douyin_service._fetch_douyin_video_detail

    async def fake_fetch_ok(video_id: str, cookies: dict[str, str]) -> dict[str, str]:
        return {"aweme_id": video_id, "desc": "ok"}

    async def fake_fetch_empty(video_id: str, cookies: dict[str, str]) -> None:
        return None

    async def fake_fetch_network_error(video_id: str, cookies: dict[str, str]) -> None:
        raise TimeoutError("network timeout")

    async def fake_fetch_auth_error(video_id: str, cookies: dict[str, str]) -> None:
        raise RuntimeError("cookie expired")

    try:
        douyin_service._extract_douyin_video_ids_from_page = lambda url: ["12345678905"]  # type: ignore[assignment]
        cookies = {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}

        missing = douyin_service.verify_download_ready("https://www.douyin.com/shipin/test", {})
        assert not missing["ok"]
        assert missing["needs_cookie_refresh"]
        assert missing["cookie_missing"]

        douyin_service._fetch_douyin_video_detail = fake_fetch_ok  # type: ignore[assignment]
        ready = douyin_service.verify_download_ready("https://www.douyin.com/shipin/test", cookies)
        assert ready["ok"]
        assert ready["download_url"] == "https://www.douyin.com/video/12345678905"
        assert ready["video_id"] == "12345678905"

        douyin_service._fetch_douyin_video_detail = fake_fetch_empty  # type: ignore[assignment]
        stale = douyin_service.verify_download_ready("https://www.douyin.com/shipin/test", cookies)
        assert not stale["ok"]
        assert not stale["needs_cookie_refresh"]
        assert stale["failure_reason"] == "video_unavailable"
        assert stale["inactive"]
        assert not stale["retryable"]

        douyin_service._fetch_douyin_video_detail = fake_fetch_network_error  # type: ignore[assignment]
        network_error = douyin_service.verify_download_ready("https://www.douyin.com/shipin/test", cookies)
        assert not network_error["ok"]
        assert not network_error["needs_cookie_refresh"]

        douyin_service._fetch_douyin_video_detail = fake_fetch_auth_error  # type: ignore[assignment]
        auth_error = douyin_service.verify_download_ready("https://www.douyin.com/shipin/test", cookies)
        assert not auth_error["ok"]
        assert auth_error["needs_cookie_refresh"]

        douyin_service._extract_douyin_video_ids_from_page = lambda url: []  # type: ignore[assignment]
        unresolved = douyin_service.verify_download_ready("https://www.douyin.com/shipin/test", cookies)
        assert not unresolved["ok"]
        assert unresolved["failure_reason"] == "video_link_unresolved"
        assert unresolved["retryable"]
    finally:
        douyin_service._extract_douyin_video_ids_from_page = original_extract  # type: ignore[assignment]
        douyin_service._fetch_douyin_video_detail = original_fetch  # type: ignore[assignment]


def _smoke_douyin_media_network_failure(root: Path) -> None:
    task_dir = root / "douyin-network-failure"
    task_dir.mkdir(parents=True, exist_ok=True)
    original_resolve = douyin_service.resolve_douyin_download_url
    original_capture = douyin_service._run_with_log_capture
    try:
        douyin_service.resolve_douyin_download_url = lambda url: (url, "")  # type: ignore[assignment]

        def fake_capture(runner, captured_logs):
            captured_logs.append(
                "Cannot connect to host v26-web.douyinvod.com:443 ssl:default "
                "[Timeout while contacting DNS servers]"
            )
            return SimpleNamespace(success=0, skipped=0, failed=1)

        douyin_service._run_with_log_capture = fake_capture  # type: ignore[assignment]
        result = douyin_service.download_learning_item(
            "https://www.douyin.com/video/12345678901",
            task_dir,
            {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"},
            lambda message: None,
            max_attempts=2,
        )
    finally:
        douyin_service.resolve_douyin_download_url = original_resolve  # type: ignore[assignment]
        douyin_service._run_with_log_capture = original_capture  # type: ignore[assignment]

    assert not result["ok"]
    assert result["failure_reason"] == "temporary_network_error"
    assert result["retryable"]
    assert not result["needs_cookie_refresh"]
    assert result["error"] == "网络不稳定，抖音视频下载失败。"
    assert "登录" not in result["suggestion"]
    assert not DownloadController._needs_douyin_cookie_capture({"results": [result]})
    shown = _format_download_issue_summary(
        {"summary": "下载未完成", "results": [{**result, "url": "https://www.douyin.com/video/12345678901"}]}
    )
    assert "网络不稳定，抖音视频下载失败" in shown
    assert "douyinvod.com" not in shown


def _smoke_preflight_uses_later_working_douyin_link(root: Path) -> None:
    first_url = "https://www.douyin.com/video/11111111111"
    second_url = "https://www.douyin.com/video/22222222222"
    markdown_path = root / "preflight-later-working-link.md"
    markdown_path.write_text(
        f"第一个视频：{first_url}\n第二个视频：{second_url}\n",
        encoding="utf-8",
    )
    cookies_file = _touch(root / "douyin-cookies.txt")
    cookies = {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}
    checked_links: list[str] = []

    original_load = video_service.load_douyin_cookie_dict_with_source
    original_validate = video_service.validate_douyin_cookies
    original_verify = video_service.verify_douyin_download_ready

    def fake_verify(url: str, loaded_cookies: dict[str, str]) -> dict[str, object]:
        assert loaded_cookies == cookies
        checked_links.append(url)
        if url == first_url:
            return {
                "ok": False,
                "needs_cookie_refresh": False,
                "failure_reason": "video_unavailable",
                "inactive": True,
                "retryable": False,
                "error": "抖音登录状态可能已过期。",
                "detail": "抖音接口没有返回该视频详情，可能是视频不可见。",
            }
        return {"ok": True, "video_id": "22222222222", "title": "可下载视频"}

    try:
        video_service.load_douyin_cookie_dict_with_source = (  # type: ignore[assignment]
            lambda *args, **kwargs: {"cookies": cookies, "source": "smoke-test", "errors": []}
        )
        video_service.validate_douyin_cookies = lambda value: (True, [])  # type: ignore[assignment]
        video_service.verify_douyin_download_ready = fake_verify  # type: ignore[assignment]
        result = download_video.preflight(
            {
                "path": str(markdown_path),
                "day_key": video_items.LEARNING_ALL_DAYS_KEY,
                "cookie_mode": "file",
                "cookies_file": str(cookies_file),
                "storage_dir": str(root),
            }
        )
    finally:
        video_service.load_douyin_cookie_dict_with_source = original_load  # type: ignore[assignment]
        video_service.validate_douyin_cookies = original_validate  # type: ignore[assignment]
        video_service.verify_douyin_download_ready = original_verify  # type: ignore[assignment]

    assert result["ok"], result
    assert checked_links == [first_url, second_url]
    assert result["douyin_cookie_ok"]
    assert result["douyin_cookie_live_ok"]
    assert result["douyin_cookie_live_result"]["video_id"] == "22222222222"
    assert result["douyin_cookie_errors"] == []
    assert len(result["douyin_unavailable_results"]) == 1
    assert result["douyin_unavailable_results"][0]["url"] == first_url
    assert not result.get("force_cookie_capture")
    assert not result.get("douyin_cookie_not_refreshable")


def _smoke_preflight_all_unavailable_does_not_refresh_cookie(root: Path) -> None:
    first_url = "https://www.douyin.com/video/33333333333"
    second_url = "https://www.douyin.com/video/44444444444"
    markdown_path = root / "preflight-all-unavailable.md"
    markdown_path.write_text(f"{first_url}\n{second_url}\n", encoding="utf-8")
    cookies_file = _touch(root / "all-unavailable-cookies.txt")
    cookies = {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}

    original_load = video_service.load_douyin_cookie_dict_with_source
    original_validate = video_service.validate_douyin_cookies
    original_verify = video_service.verify_douyin_download_ready
    try:
        video_service.load_douyin_cookie_dict_with_source = (  # type: ignore[assignment]
            lambda *args, **kwargs: {"cookies": cookies, "source": "smoke-test", "errors": []}
        )
        video_service.validate_douyin_cookies = lambda value: (True, [])  # type: ignore[assignment]
        video_service.verify_douyin_download_ready = lambda url, loaded: {  # type: ignore[assignment]
            "ok": False,
            "url": url,
            "needs_cookie_refresh": False,
            "failure_reason": "video_unavailable",
            "inactive": True,
            "retryable": False,
            "error": "视频已失效",
            "detail": "视频已删除、下架、私密或当前账号不可见。",
        }
        result = download_video.preflight(
            {
                "path": str(markdown_path),
                "day_key": video_items.LEARNING_ALL_DAYS_KEY,
                "cookie_mode": "file",
                "cookies_file": str(cookies_file),
                "storage_dir": str(root),
            }
        )
    finally:
        video_service.load_douyin_cookie_dict_with_source = original_load  # type: ignore[assignment]
        video_service.validate_douyin_cookies = original_validate  # type: ignore[assignment]
        video_service.verify_douyin_download_ready = original_verify  # type: ignore[assignment]

    assert result["ok"], result
    assert result["douyin_cookie_ok"]
    assert result["douyin_cookie_live_ok"]
    assert result["douyin_all_links_unavailable"]
    assert len(result["douyin_unavailable_results"]) == 2
    assert not result.get("force_cookie_capture")
    assert not result.get("douyin_cookie_not_refreshable")


def _smoke_download_progress_mapping() -> None:
    first, detail = _progress_message_percent("[1/4] 第一天 开始下载：https://example.com", 0)
    checking, _ = _progress_message_percent("[1/4] 正在检查抖音登录状态是否可用...", first or 0)
    downloading, _ = _progress_message_percent("[1/4] 抖音下载：下载中 50%", checking or 0)
    saved, _ = _progress_message_percent("[1/4] 已保存：video.mp4", downloading or 0)
    second, _ = _progress_message_percent("[2/4] 开始下载：https://example.com", saved or 0)
    assert first is not None and 20 <= first < 40
    assert checking is not None and checking >= first
    assert downloading is not None and downloading > checking
    assert saved is not None and saved > downloading
    assert second is not None and second >= saved
    assert "开始下载" in detail
    compact = _compact_download_progress_detail("[1/4] 第一天 开始下载：https://www.douyin.com/video/1234567890")
    compact_downloading = _compact_download_progress_detail("[1/4] 抖音下载：下载中 50%")
    assert "http" not in compact
    assert len(compact) <= 16
    assert compact_downloading == "正在下载视频"


def _smoke_course_refresh_waits_for_saved_download_results(root: Path) -> None:
    events: list[str] = []

    class ImmediateTaskRunner:
        @staticmethod
        def call_soon(callback, *args, **kwargs) -> None:
            callback(*args, **kwargs)

        @staticmethod
        def set_var(variable, value) -> None:
            variable.set(value)

        @staticmethod
        def set_attr(target, name: str, value) -> None:
            setattr(target, name, value)

    class Value:
        def __init__(self) -> None:
            self.value = ""

        def set(self, value) -> None:
            self.value = value

    app = SimpleNamespace(
        task_runner=ImmediateTaskRunner(),
        video_download_status=Value(),
        video_download_running=True,
        video_download_requires_restart=False,
        schedule_learning_video_list_refresh=lambda **kwargs: events.append("course_refresh"),
        refresh_learning_storage_text=lambda: events.append("storage_refresh"),
        _append_log=lambda message: None,
        _append_user_log=lambda message: None,
        _show_warning=lambda title, message: None,
        _show_info=lambda title, message: None,
        _show_error=lambda title, message: None,
        _set_busy=lambda message: None,
    )
    controller = DownloadController(app)
    controller._set_download_progress = lambda *args, **kwargs: None  # type: ignore[method-assign]
    controller._update_download_progress_from_message = lambda *args, **kwargs: None  # type: ignore[method-assign]
    controller._stop_download_heartbeat = lambda *args, **kwargs: None  # type: ignore[method-assign]
    controller._refresh_download_ui_state = lambda: None  # type: ignore[method-assign]

    original_download = download_video.download_learning_videos

    def fake_download(*args, progress_callback=None, **kwargs):
        assert progress_callback is not None
        progress_callback("[1/2] 已保存：video.mp4")
        progress_callback("[2/2] 下载失败：视频已失效")
        events.append("results_saved")
        return {
            "ok": True,
            "summary": "有效视频 1 个，失效视频 1 个。",
            "download_dir": str(root),
            "failed_count": 0,
            "unavailable_count": 1,
            "unavailable_items": [{"url": "https://www.douyin.com/video/1"}],
            "results": [
                {
                    "url": "https://www.douyin.com/video/1",
                    "ok": True,
                    "skipped": True,
                    "inactive": True,
                    "skip_reason": "video_unavailable",
                }
            ],
        }

    try:
        download_video.download_learning_videos = fake_download  # type: ignore[assignment]
        controller._download_worker(
            {
                "path": str(root / "course.md"),
                "day_key": video_items.LEARNING_ALL_DAYS_KEY,
                "cookie_mode": "",
                "cookies_file": "",
                "auto": True,
            }
        )
    finally:
        download_video.download_learning_videos = original_download  # type: ignore[assignment]

    assert events.count("course_refresh") == 1, events
    assert events.index("results_saved") < events.index("course_refresh"), events
    assert not app.video_download_running


def _smoke_unified_download_issue_display_and_cleanup() -> None:
    result = {
        "summary": "共识别 2 个视频，视频失效 1 个，实际可提交视频 1 个。",
        "unavailable_items": [{"url": "https://www.douyin.com/video/1"}],
        "results": [
            {
                "url": "https://www.douyin.com/video/1",
                "ok": True,
                "skipped": True,
                "inactive": True,
                "detail": "视频已删除、下架、私密或当前账号不可见。",
            },
            {"url": "https://www.douyin.com/video/2", "ok": True, "files": ["video.mp4"]},
        ],
    }
    shown = _format_download_issue_summary(result)
    assert "失效视频" in shown
    assert "https://www.douyin.com/video/1" in shown
    assert "视频已删除、下架、私密或当前账号不可见" in shown
    assert "实际可提交视频 1 个" in shown
    _clear_transient_download_issue_records(result)
    assert result["unavailable_items"] == []


def _smoke_error_normalization() -> None:
    cases = [
        ("https://www.bilibili.com/video/BV1", "login required", "edge"),
        ("https://www.bilibili.com/video/BV1", "ffmpeg not found", ""),
        ("https://www.douyin.com/video/1", "fresh cookies required", ""),
        ("https://www.douyin.com/video/1", "Failed to decrypt with DPAPI", "edge"),
        ("https://www.douyin.com/note/1", "Unsupported URL: https://www.douyin.com/note/1", ""),
    ]
    for url, error, browser in cases:
        normalized = video_service.normalize_video_download_error(url, RuntimeError(error), browser)
        _assert_error_shape(normalized, error)

    fallback = video_service.normalize_video_download_error("https://example.com/video", "plain failure", "")
    assert fallback["error"] == "视频下载失败。"
    assert fallback["detail"] == "plain failure"
    assert fallback["suggestion"]


def _smoke_non_retryable_video_failures(root: Path) -> None:
    assert video_service.non_retryable_video_failure_reason(
        "https://www.bilibili.com/video/BVmissing",
        RuntimeError("HTTP Error 404: Not Found"),
    ) == "invalid_video_link"
    assert video_service.non_retryable_video_failure_reason(
        "https://www.bilibili.com/video/BV1",
        RuntimeError("ffmpeg not found"),
    ) == ""
    assert video_service.non_retryable_video_failure_reason(
        "https://www.douyin.com/video/1",
        RuntimeError("network timeout"),
    ) == ""

    original_downloads_dir = video_service.downloads_dir()
    downloads_root = root / "non-retryable-downloads"
    markdown_path = root / "non-retryable.md"
    markdown_path.write_text(
        "B站视频：https://www.bilibili.com/video/BVmissing\n",
        encoding="utf-8",
    )
    course = {
        "title": "non-retryable",
        "items": [
            {
                "url": "https://www.bilibili.com/video/BVmissing",
                "inactive_reason": "invalid_video_link",
                "inactive_detail": "missing",
                "inactive_suggestion": "replace link",
            }
        ],
    }
    markdown_items = [
        {
            "url": "https://www.bilibili.com/video/BVmissing",
            "day_key": "day01",
            "day_label": "Day01",
            "title": "missing",
            "video_number": 1,
        }
    ]
    try:
        video_service.set_downloads_dir(downloads_root)
        result = video_service.download_learning_videos(
            markdown_path,
            course=course,
            markdown_video_items=markdown_items,
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
        )
    finally:
        video_service.set_downloads_dir(original_downloads_dir)
    assert result["ok"], result
    assert result["skipped_count"] == 1
    item = result["results"][0]
    assert item["inactive"]
    assert item["skip_reason"] == "invalid_video_link"
    assert item["attempts"] == 0
    assert item["files"] == []


def _smoke_first_unavailable_second_downloads(root: Path) -> None:
    protected_url = "https://www.douyin.com/video/44444444444"
    existing_url = "https://www.douyin.com/video/44444444445"
    first_url = "https://www.douyin.com/video/55555555555"
    second_url = "https://www.douyin.com/video/66666666666"
    markdown_path = root / "first-unavailable-second-downloads.md"
    markdown_path.write_text(
        f"{protected_url}\n{existing_url}\n{first_url}\n{second_url}\n",
        encoding="utf-8",
    )
    downloads_root = root / "continue-downloads"
    existing_video = _touch(downloads_root / "existing" / "video.mp4", b"existing-video")
    markdown_items = [
        {"url": protected_url, "day_key": "day01", "day_label": "第 1 天", "title": "已清理", "video_number": 1},
        {"url": existing_url, "day_key": "day01", "day_label": "第 1 天", "title": "本地已有", "video_number": 2},
        {"url": first_url, "day_key": "day01", "day_label": "第 1 天", "title": "失效", "video_number": 3},
        {"url": second_url, "day_key": "day01", "day_label": "第 1 天", "title": "有效", "video_number": 4},
    ]
    course = {
        "title": "continue",
        "cleanup_protected_urls": [protected_url],
        "items": [
            {"url": existing_url, "files": [str(existing_video)]},
            {"url": first_url},
            {"url": second_url},
        ],
    }
    cookies = {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}

    original_downloads_dir = video_service.downloads_dir()
    original_load = video_service.load_douyin_cookie_dict_with_source
    original_verify = video_service.verify_douyin_download_ready
    original_download = video_service.download_douyin_learning_item
    downloaded_urls: list[str] = []
    verified_urls: list[str] = []

    def fake_verify(url: str, loaded_cookies: dict[str, str]) -> dict[str, object]:
        assert loaded_cookies == cookies
        verified_urls.append(url)
        if url == first_url:
            return {
                "ok": False,
                "url": url,
                "failure_reason": "video_unavailable",
                "inactive": True,
                "retryable": False,
                "needs_cookie_refresh": False,
                "error": "视频已失效",
                "detail": "视频已删除、下架、私密或当前账号不可见。",
                "suggestion": "请更换链接。",
            }
        return {"ok": True, "url": url, "download_url": url, "title": "有效"}

    def fake_download(url: str, task_dir: Path, loaded_cookies: dict[str, str], progress_callback, max_attempts: int = 2):
        downloaded_urls.append(url)
        video_path = _touch(task_dir / "video.mp4", b"smoke-video")
        return {"ok": True, "files": [str(video_path)], "title": "有效", "attempts": 1}

    try:
        video_service.set_downloads_dir(downloads_root)
        video_service.load_douyin_cookie_dict_with_source = (  # type: ignore[assignment]
            lambda *args, **kwargs: {"cookies": cookies, "source": "smoke-test", "errors": []}
        )
        video_service.verify_douyin_download_ready = fake_verify  # type: ignore[assignment]
        video_service.download_douyin_learning_item = fake_download  # type: ignore[assignment]
        result = video_service.download_learning_videos(
            markdown_path,
            course=course,
            markdown_video_items=markdown_items,
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
        )
    finally:
        video_service.set_downloads_dir(original_downloads_dir)
        video_service.load_douyin_cookie_dict_with_source = original_load  # type: ignore[assignment]
        video_service.verify_douyin_download_ready = original_verify  # type: ignore[assignment]
        video_service.download_douyin_learning_item = original_download  # type: ignore[assignment]

    assert result["ok"], result
    assert verified_urls == [first_url, second_url]
    assert downloaded_urls == [second_url]
    assert result["unavailable_count"] == 1
    assert result["submittable_count"] == 2
    assert result["downloaded_or_existing_count"] == 2
    assert result["local_existing_count"] == 1
    assert result["other_skipped_count"] == 0
    assert "成功下载/本地已有 2 个" in result["summary"]
    assert "其他跳过 0 个" in result["summary"]
    assert result["results"][0]["skip_reason"] == "local_exists"
    assert result["results"][0]["files"] == [str(existing_video)]
    assert result["results"][1]["inactive"]
    assert not Path(result["results"][1]["task_dir"]).exists()
    assert result["results"][2]["files"]


def _smoke_delete_day_directories(root: Path) -> None:
    original_downloads_dir = video_service.downloads_dir()
    downloads_root = root / "downloads-root"
    try:
        video_service.set_downloads_dir(downloads_root)
        markdown_path = _touch(root / "course.md", b"# course\n")
        course_dir = downloads_root / "course"
        day01_task_dir = course_dir / "Day01" / "Video001"
        day02_task_dir = course_dir / "Day02" / "Video001"

        day01_video = _touch(day01_task_dir / "video.mp4", b"v1")
        day01_cover = _touch(day01_task_dir / "cover.jpg", b"image")
        day01_notes = _touch(day01_task_dir / "video_notes.md", b"notes")
        day02_video = _touch(day02_task_dir / "video.webm", b"v2")
        root_config = _touch(course_dir / "task_config.json", b"{}")
        root_review = _touch(course_dir / "review_requirements.md", b"rules")
        root_resource = _touch(course_dir / "handout.pdf", b"pdf")

        course = {
            "download_dir": str(course_dir),
            "items": [
                {
                    "url": "https://www.bilibili.com/video/BVday01",
                    "day_key": "day01",
                    "task_dir": str(day01_task_dir),
                    "files": [str(day01_video), str(day01_cover), str(day01_notes)],
                },
                {
                    "url": "https://www.bilibili.com/video/BVday02",
                    "day_key": "day02",
                    "task_dir": str(day02_task_dir),
                    "files": [str(day02_video)],
                },
            ],
        }

        day_result = video_service.delete_learning_course_videos(
            markdown_path,
            course=course,
            day_key="day01",
        )
        assert day_result["ok"], day_result
        assert day_result["deleted_count"] == 3
        assert not day01_video.exists()
        assert not day01_cover.exists()
        assert not day01_notes.exists()
        assert not day01_task_dir.parent.exists()
        assert day02_video.exists()
        assert root_config.exists()
        assert root_review.exists()
        assert root_resource.exists()

        for invalid_day in (None, "", video_items.LEARNING_ALL_DAYS_KEY, "all", "全部"):
            all_result = video_service.delete_learning_course_videos(
                markdown_path,
                course=course,
                day_key=invalid_day,
            )
            assert not all_result["ok"], all_result
            assert all_result["error"] == "提交后清理只支持具体天数，请先选择要提交的日期。"
            assert day02_video.exists()
            assert day02_task_dir.parent.exists()

        orphan_day99 = _touch(course_dir / "Day99" / "orphan.txt", b"keep")
        unknown_day_result = video_service.delete_learning_course_videos(
            markdown_path,
            course=course,
            day_key="day99",
        )
        assert not unknown_day_result["ok"], unknown_day_result
        assert "没有找到" in str(unknown_day_result.get("error") or "")
        assert orphan_day99.exists()
        assert day02_video.exists()
        assert not day01_cover.exists()
        assert not day01_notes.exists()
        assert root_config.exists()
        assert root_review.exists()
        assert root_resource.exists()
    finally:
        video_service.set_downloads_dir(original_downloads_dir)


def _smoke_douyin_vendor_storage_import_context() -> None:
    import storage as app_storage

    before_storage = sys.modules.get("storage")
    assert before_storage is app_storage
    assert Path(str(app_storage.__file__)).resolve() == (path_context.PACKAGE_DIR / "storage" / "__init__.py").resolve()

    with douyin_service._douyin_downloader_import_context():
        from storage import Database, FileManager  # type: ignore

        assert Database.__module__.startswith("storage.")
        assert FileManager.__module__.startswith("storage.")
        active_storage = sys.modules.get("storage")
        assert active_storage is not None
        assert "vendor" in str(getattr(active_storage, "__file__", ""))

    restored_storage = sys.modules.get("storage")
    assert restored_storage is before_storage


def _smoke_day_dir_resolution(root: Path) -> None:
    download_dir = root / "downloads" / "course"
    day_dir = download_dir / "Day01"
    video_dir = day_dir / "Video001_title"
    video_dir.mkdir(parents=True, exist_ok=True)
    course = {
        "download_dir": str(download_dir),
        "items": [
            {
                "day_key": "day01",
                "task_dir": str(video_dir),
            }
        ],
    }
    assert file_locator.day_video_dir(course, "day01", download_dir) == day_dir
    assert file_locator.day_video_dir(course, video_items.LEARNING_ALL_DAYS_KEY, download_dir) == download_dir


def main() -> int:
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        _smoke_paths_and_disk_info(root)
        _smoke_url_detection()
        _smoke_markdown_ignores_non_video_links(root)
        _smoke_douyin_url_resolution(root)
        _smoke_douyin_download_ready_validation()
        _smoke_douyin_media_network_failure(root)
        _smoke_preflight_uses_later_working_douyin_link(root)
        _smoke_preflight_all_unavailable_does_not_refresh_cookie(root)
        _smoke_download_progress_mapping()
        _smoke_course_refresh_waits_for_saved_download_results(root)
        _smoke_unified_download_issue_display_and_cleanup()
        _smoke_error_normalization()
        _smoke_non_retryable_video_failures(root)
        _smoke_first_unavailable_second_downloads(root)
        _smoke_delete_day_directories(root)
        _smoke_douyin_vendor_storage_import_context()
        _smoke_day_dir_resolution(root)

    print(json.dumps({"ok": True, "service": "video_service"}, ensure_ascii=False))
    return 0


def test_video_service(isolated_runtime: Path) -> None:
    assert main() == 0


def test_douyin_request_errors_are_not_misreported_as_unavailable() -> None:
    class FakeResponse:
        def __init__(self, status: int, body: bytes) -> None:
            self.status = status
            self.body = body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            return None

        async def read(self) -> bytes:
            return self.body

    class FakeSession:
        def __init__(self, response: FakeResponse) -> None:
            self.response = response
            self.closed = False

        def get(self, *_args, **_kwargs) -> FakeResponse:
            return self.response

    with douyin_service._douyin_downloader_import_context():
        from core.api_client import DouyinAPIClient  # type: ignore

        async def run_case(status: int, body: bytes) -> str:
            client = object.__new__(DouyinAPIClient)
            client._session = FakeSession(FakeResponse(status, body))
            client.proxy = ""
            client.headers = {"User-Agent": "test"}
            client.build_signed_path = lambda *_args: ("https://local.invalid", "test")
            try:
                await client._request_json("/detail", {}, suppress_error=False, max_retries=1)
            except RuntimeError as exc:
                return str(exc)
            raise AssertionError("明确请求错误不应被吞成空结果")

        assert "Empty 200 response" in asyncio.run(run_case(200, b""))
        assert "HTTP 403" in asyncio.run(run_case(403, b"denied"))

        async def run_detail_case(payload: dict[str, object]):
            client = object.__new__(DouyinAPIClient)
            client._default_query = lambda: asyncio.sleep(0, result={})
            client._request_json = lambda *_args, **_kwargs: asyncio.sleep(0, result=payload)
            return await client.get_video_detail("123")

        try:
            asyncio.run(run_detail_case({"status_code": 0}))
        except RuntimeError as exc:
            assert "missing aweme_detail" in str(exc)
        else:
            raise AssertionError("缺少 aweme_detail 的响应不能被判为视频失效")
        assert asyncio.run(run_detail_case({"status_code": 0, "aweme_detail": None})) is None


def test_previous_unavailable_video_is_checked_again(tmp_path: Path) -> None:
    url = "https://www.douyin.com/video/77777777777"
    markdown_path = tmp_path / "retry-unavailable.md"
    markdown_path.write_text(url, encoding="utf-8")
    downloads_root = tmp_path / "downloads"
    course = {
        "title": "retry-unavailable",
        "items": [
            {
                "url": url,
                "inactive_reason": "video_unavailable",
                "inactive_detail": "上次没有返回详情",
                "active": False,
            }
        ],
    }
    markdown_items = [
        {"url": url, "day_key": "day01", "day_label": "第 1 天", "title": "恢复视频", "video_number": 1}
    ]
    cookies = {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}
    checked: list[str] = []
    original_downloads_dir = video_service.downloads_dir()
    original_load = video_service.load_douyin_cookie_dict_with_source
    original_verify = video_service.verify_douyin_download_ready
    original_download = video_service.download_douyin_learning_item

    def fake_download(download_url, task_dir, *_args, **_kwargs):
        video_path = _touch(Path(task_dir) / "video.mp4", b"recovered")
        return {"ok": True, "files": [str(video_path)], "title": "恢复视频", "attempts": 1}

    try:
        video_service.set_downloads_dir(downloads_root)
        video_service.load_douyin_cookie_dict_with_source = lambda *args, **kwargs: {  # type: ignore[assignment]
            "cookies": cookies,
            "source": "test",
            "errors": [],
        }
        video_service.verify_douyin_download_ready = lambda checked_url, _cookies: (  # type: ignore[assignment]
            checked.append(checked_url) or {"ok": True, "download_url": checked_url, "title": "恢复视频"}
        )
        video_service.download_douyin_learning_item = fake_download  # type: ignore[assignment]
        result = video_service.download_learning_videos(
            markdown_path,
            course=course,
            markdown_video_items=markdown_items,
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
        )
    finally:
        video_service.set_downloads_dir(original_downloads_dir)
        video_service.load_douyin_cookie_dict_with_source = original_load  # type: ignore[assignment]
        video_service.verify_douyin_download_ready = original_verify  # type: ignore[assignment]
        video_service.download_douyin_learning_item = original_download  # type: ignore[assignment]

    assert checked == [url]
    assert result["ok"]
    assert result["results"][0]["files"]


def test_unavailable_state_survives_refresh_submission_and_recovers(isolated_runtime: Path) -> None:
    unavailable_url = "https://www.douyin.com/video/77777777771"
    available_url = "https://www.douyin.com/video/77777777772"
    markdown_path = runtime_context.DATA_DIR / "unavailable-refresh.md"
    markdown_path.write_text(
        "\n".join(
            [
                f"视频 01：待恢复的视频 {unavailable_url}",
                f"视频 02：正常视频 {available_url}",
            ]
        ),
        encoding="utf-8",
    )
    task_config = {
        "schema_version": 2,
        "generated_by": "unavailable_state_test",
        "source_policy": import_md.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "source_markdown_path": str(markdown_path.resolve()),
        "source_content_key": runtime_utils.learning_course_content_key(
            markdown_path.resolve(), submission_store.file_sha256
        ),
        "course_title": "失效状态刷新测试",
        "homework_dir": "homework",
        "output_files": {"json": "作业.json", "markdown": "作业.md"},
        "homework_fields": [{"key": "question_1", "label": "学习答案"}],
    }
    config_path = runtime_context.task_config_path_for_markdown(markdown_path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(task_config, ensure_ascii=False), encoding="utf-8")
    assert import_md._ensure_course_progress_from_config(markdown_path, task_config) is True

    available_task_dir = runtime_context.DOWNLOADS_DIR / "unavailable-refresh" / "Day01" / "Video002"
    available_video = _touch(available_task_dir / "video.mp4", b"available")
    course = download_video.record_learning_download_results(
        markdown_path,
        {
            "results": [
                {
                    "url": unavailable_url,
                    "ok": True,
                    "skipped": True,
                    "inactive": True,
                    "skip_reason": "video_unavailable",
                    "detail": "视频已删除、下架、私密或当前账号不可见。",
                    "files": [],
                },
                {
                    "url": available_url,
                    "ok": True,
                    "task_dir": str(available_task_dir),
                    "files": [str(available_video)],
                },
            ]
        },
    )
    items_by_url = {item["url"]: item for item in course["items"]}
    unavailable_item = items_by_url[unavailable_url]
    assert unavailable_item["active"] is False
    assert unavailable_item["inactive_reason"] == "video_unavailable"
    assert "已删除" in unavailable_item["inactive_detail"]

    progress = progress_io.load_progress(course_view.LEARNING_PROGRESS_PATH)
    course_key = runtime_utils.learning_course_key(markdown_path.resolve())
    stored_items = progress["courses"][course_key]["items"]
    available_id = runtime_utils.learning_video_id(available_url)
    available_item = stored_items[available_id]
    available_item["watch_summary"] = {"effective_watch_ratio": 1.0, "max_position_ratio": 1.0}
    homework_dir = available_task_dir / "homework"
    homework_dir.mkdir(parents=True, exist_ok=True)
    (homework_dir / "作业.json").write_text(
        json.dumps({"answers": {"question_1": "有效视频答案"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    progress_io.save_progress(course_view.LEARNING_PROGRESS_PATH, progress)

    submission = day_submit_store.regenerate_day_submission(markdown_path, "day01")
    submission_text = Path(submission["submit_markdown"]).read_text(encoding="utf-8")
    assert submission["video_count"] == 1
    assert submission["inactive_video_count"] == 1
    assert submission["total_video_count"] == 2
    assert "待恢复的视频" not in submission_text
    assert "正常视频" in submission_text

    recovered_task_dir = runtime_context.DOWNLOADS_DIR / "unavailable-refresh" / "Day01" / "Video001"
    recovered_video = _touch(recovered_task_dir / "video.mp4", b"recovered")
    recovered_course = download_video.record_learning_download_results(
        markdown_path,
        {
            "results": [
                {
                    "url": unavailable_url,
                    "ok": True,
                    "title": "恢复后的视频",
                    "task_dir": str(recovered_task_dir),
                    "files": [str(recovered_video)],
                }
            ]
        },
    )
    recovered_item = next(item for item in recovered_course["items"] if item["url"] == unavailable_url)
    assert recovered_item["active"] is True
    assert not recovered_item.get("inactive_reason")
    assert not recovered_item.get("inactive_detail")


def test_bilibili_412_retries_once_with_edge(tmp_path: Path, monkeypatch) -> None:
    callbacks: list[tuple[object, tuple[object, ...]]] = []

    class Value:
        def __init__(self, value="") -> None:
            self.value = value

        def get(self):
            return self.value

        def set(self, value) -> None:
            self.value = value

    class Runner:
        def call_soon(self, callback, *args, **kwargs) -> None:
            if kwargs:
                callbacks.append((callback, (*args, kwargs)))
                return
            callbacks.append((callback, args))

        @staticmethod
        def set_var(variable, value) -> None:
            variable.set(value)

        @staticmethod
        def set_attr(target, name, value) -> None:
            setattr(target, name, value)

        @staticmethod
        def run_thread(*_args) -> None:
            return None

    app = SimpleNamespace(
        task_runner=Runner(),
        video_download_status=Value(),
        video_cookie_mode=Value("自动下载"),
        video_download_running=True,
        video_download_requires_restart=False,
        schedule_learning_video_list_refresh=lambda **_kwargs: None,
        refresh_learning_storage_text=lambda: None,
        _append_log=lambda _message: None,
        _append_user_log=lambda _message: None,
        _show_warning=lambda *_args: (_ for _ in ()).throw(AssertionError("重试前不应显示最终失败")),
        _show_info=lambda *_args: None,
        _show_error=lambda *_args: None,
        _set_busy=lambda _message: None,
    )
    controller = DownloadController(app)
    controller._set_download_progress = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    controller._refresh_download_ui_state = lambda: None  # type: ignore[method-assign]
    failure = video_service.normalize_video_download_error(
        "https://www.bilibili.com/video/BVtest",
        RuntimeError("HTTP Error 412: Precondition Failed"),
    )
    assert failure["retry_with_browser_cookies"] == "edge"
    result = {
        "ok": False,
        "failed_count": 1,
        "unavailable_count": 0,
        "results": [{"url": "https://www.bilibili.com/video/BVtest", "ok": False, **failure}],
    }
    monkeypatch.setattr(download_video, "download_learning_videos", lambda *_args, **_kwargs: result)
    context = {
        "path": str(tmp_path / "course.md"),
        "day_key": "all",
        "cookie_mode": "",
        "cookies_file": "",
    }

    controller._download_worker(context)

    retry_callbacks = [entry for entry in callbacks if entry[0] == controller._retry_bilibili_with_edge_cookies]
    assert len(retry_callbacks) == 1
    assert context["retry_after_browser_cookie"] is True
    assert app.video_download_running is True


def test_thirty_seconds_without_progress_keeps_waiting(monkeypatch) -> None:
    scheduled: list[tuple[int, object]] = []
    warnings: list[tuple[str, str]] = []

    class Value:
        def __init__(self) -> None:
            self.value = ""

        def set(self, value) -> None:
            self.value = value

    app = SimpleNamespace(
        video_download_running=True,
        video_download_status=Value(),
        _current_learning_day_label=lambda: "全部",
        _set_busy=lambda _message: None,
        _append_user_log=lambda _message: None,
        _append_log=lambda _message: None,
        _show_warning=lambda title, message: warnings.append((title, message)),
        after=lambda delay, callback: scheduled.append((delay, callback)),
    )
    controller = DownloadController(app)
    controller._snapshot_download_tree = lambda _root: {"file_count": 0, "total_size": 0, "latest_mtime_ns": 0}  # type: ignore[method-assign]
    controller._set_download_progress = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    monkeypatch.setattr("desktop.download_controller.time.time", lambda: 100.0)
    context = {
        "download_heartbeat_token": "token",
        "download_started_at": 60.0,
        "download_last_activity_at": 60.0,
        "download_last_progress_at": 60.0,
        "download_last_fs_progress_at": 60.0,
        "download_last_fs_snapshot": {"file_count": 0, "total_size": 0, "latest_mtime_ns": 0},
        "download_monitor_root": ".",
        "download_diagnostics_checked": True,
        "download_stall_reported": False,
        "download_last_heartbeat_log_at": 0.0,
        "scope_label": "全部",
    }

    controller._tick_download_heartbeat(context, "token")

    assert not warnings
    assert context["download_heartbeat_token"] == "token"
    assert context["download_stall_reported"] is False
    assert "已等待" in app.video_download_status.value
    assert scheduled


def test_douyin_cookie_edge_is_closed_on_every_exit(tmp_path: Path, monkeypatch) -> None:
    edge_root = tmp_path / "program-files-x86"
    edge_path = edge_root / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    edge_path.parent.mkdir(parents=True)
    edge_path.write_bytes(b"fake-edge")
    profile_dir = tmp_path / "profile"

    class FakeProcess:
        pid = 12345

        @staticmethod
        def poll():
            return None

    closed: list[tuple[int, int, Path]] = []
    monkeypatch.setenv("PROGRAMFILES(X86)", str(edge_root))
    monkeypatch.setattr(douyin_service, "DOUYIN_BROWSER_PROFILE_DIR", profile_dir)
    monkeypatch.setattr(douyin_service, "DOUYIN_COOKIE_CAPTURE_LOG_PATH", tmp_path / "logs" / "capture.log")
    monkeypatch.setattr(
        douyin_service,
        "load_cookie_dict_with_source",
        lambda **_kwargs: {"cookies": {}, "source": "test", "errors": []},
    )
    monkeypatch.setattr(douyin_service.subprocess, "Popen", lambda *_args, **_kwargs: FakeProcess())
    monkeypatch.setattr(
        douyin_service,
        "_close_cookie_capture_edge",
        lambda process, port, profile: closed.append((process.pid, port, profile)),
    )
    valid_cookies = {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}

    cookie_path = tmp_path / "success" / "cookies.json"
    monkeypatch.setattr(douyin_service, "DOUYIN_COOKIES_PATH", cookie_path)
    monkeypatch.setattr(douyin_service, "load_cookie_dict_from_edge_debugging", lambda _port: valid_cookies)
    success = douyin_service.capture_cookies_with_edge(timeout_seconds=20)
    assert success["ok"] is True

    monkeypatch.setattr(douyin_service, "DOUYIN_COOKIES_PATH", tmp_path / "timeout" / "cookies.json")
    times = iter((0.0, 0.0, 21.0))
    monkeypatch.setattr(
        douyin_service,
        "time",
        SimpleNamespace(time=lambda: next(times), sleep=lambda _seconds: None),
    )
    monkeypatch.setattr(douyin_service, "load_cookie_dict_from_edge_debugging", lambda _port: {})
    failed = douyin_service.capture_cookies_with_edge(timeout_seconds=20)
    assert failed["ok"] is False

    monkeypatch.setattr(
        douyin_service,
        "time",
        SimpleNamespace(time=lambda: 0.0, sleep=lambda _seconds: None),
    )
    monkeypatch.setattr(douyin_service, "load_cookie_dict_from_edge_debugging", lambda _port: valid_cookies)
    invalid_cookie_path = tmp_path / "write-error" / "cookies.json"
    invalid_cookie_path.mkdir(parents=True)
    monkeypatch.setattr(douyin_service, "DOUYIN_COOKIES_PATH", invalid_cookie_path)
    errored = douyin_service.capture_cookies_with_edge(timeout_seconds=20)
    assert errored["ok"] is False
    assert "获取异常" in errored["error"]

    assert len(closed) == 3
    assert all(entry[0] == 12345 and entry[2] == profile_dir for entry in closed)


if __name__ == "__main__":
    raise SystemExit(main())
