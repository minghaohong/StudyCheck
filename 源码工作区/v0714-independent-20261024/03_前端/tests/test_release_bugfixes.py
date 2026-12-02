"""发布前专项 bug 修复的回归测试。

覆盖 2026-11-10 晚间全面测试 agent 发现的 bug 修复：
  1. 作业冒号（全角/半角）识别
  2. B 站 62002 死链识别
  3. mm:ss 两段式时长不再丢 0
  4. 同一视频多种 URL 写法去重
  5. 有任务章节但无视频的 MD 判 unsupported
  6. 非法时长（分钟/秒 >= 60）按 0 处理
  7. 无 scheme 的 URL 识别
  8. 固定端口（壁纸持久化）
  9. 删除/重下链路回调字段默认 None（未绑定返回 404 语义而非 500）
"""

from __future__ import annotations

from pathlib import Path
import tempfile

from learning import md_parser
from services import video_service


def test_homework_regex_accepts_colon() -> None:
    """发现 1：作业项分隔符要认全角冒号：和半角冒号:。"""
    assert md_parser.ARCHIVE_HOMEWORK_RE.match("作业1：冒号作业")
    assert md_parser.ARCHIVE_HOMEWORK_RE.match("作业2:半角冒号")
    assert md_parser.ARCHIVE_HOMEWORK_RE.match("作业1｜竖线")
    assert md_parser.ARCHIVE_HOMEWORK_RE.match("作业2|半角竖线")
    assert md_parser.ARCHIVE_HOMEWORK_RE.match("作业1：这是作业").group(1) == "1"
    assert md_parser.ARCHIVE_HOMEWORK_RE.match("作业2:这是作业").group(2) == "这是作业"


def test_bilibili_62002_detected_as_dead_link() -> None:
    """发现 2：B 站 62002「稿件不可见」要判成不可重试死链。"""
    url = "https://www.bilibili.com/video/BV1svpm6PEKM"
    assert video_service.non_retryable_video_failure_reason(url, "62002 稿件不可见") == "video_unavailable"
    assert video_service.non_retryable_video_failure_reason(url, "稿件不可见") == "video_unavailable"
    assert video_service.non_retryable_video_failure_reason(url, "视频不可见") == "video_unavailable"
    # 仍然是死链的 404 不被影响
    assert video_service.non_retryable_video_failure_reason(url, "404 not found") == "invalid_video_link"
    # ffmpeg 错误仍可重试
    assert video_service.non_retryable_video_failure_reason(url, "ffmpeg error") == ""


def test_two_part_duration_not_dropped() -> None:
    """发现 3：mm:ss 两段式时长不能丢成 0。"""
    assert md_parser.parse_duration_text("23:06") == 1386
    assert md_parser.parse_duration_text("6:29") == 389
    assert md_parser.parse_duration_text("00:18:57") == 1137
    assert md_parser.parse_duration_text("1:02:03") == 3723


def test_invalid_duration_rejected() -> None:
    """发现 6：分钟/秒 >= 60 的非法时长按 0 处理。"""
    assert md_parser.parse_duration_text("00:60:00") == 0
    assert md_parser.parse_duration_text("00:00:60") == 0
    assert md_parser.parse_duration_text("00:59:59") == 3599
    assert md_parser.parse_duration_text("01:00:00") == 3600


def test_url_dedup_normalizes_variants() -> None:
    """发现 4：同一视频的 scheme/host 大小写/尾斜杠写法归一成同一去重键。"""
    keys = {
        md_parser._url_dedup_key(u)
        for u in [
            "https://www.bilibili.com/video/BV1nkpm6bEPJ",
            "http://www.bilibili.com/video/BV1nkpm6bEPJ",
            "https://WWW.BILIBILI.COM/video/BV1nkpm6bEPJ",
            "https://www.bilibili.com/video/BV1nkpm6bEPJ/",
        ]
    }
    assert len(keys) == 1
    # ?p= 参数保留（不同分 P 不合并）
    p1 = md_parser._url_dedup_key("https://www.bilibili.com/video/BV1nkpm6bEPJ?p=1")
    p2 = md_parser._url_dedup_key("https://www.bilibili.com/video/BV1nkpm6bEPJ?p=2")
    assert p1 != p2
    assert p1 != next(iter(keys))


def test_no_scheme_url_recognized() -> None:
    """发现 7：无 scheme 的 URL 补齐 https 后识别。"""
    assert md_parser.is_supported_video_url("www.bilibili.com/video/BV1xx")
    assert md_parser.is_supported_video_url("https://www.bilibili.com/video/BV1xx")


def test_task_sections_without_video_is_unsupported() -> None:
    """发现 5：有任务章节但无视频的 MD 判 unsupported，不生成空课程。"""
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "empty.md"
        path.write_text("# 学习任务\n\n## 学习目标\n看完\n\n## 必做任务\n完成作业\n", encoding="utf-8")
        result = md_parser.analyze_markdown_structure(path)
        assert result["kind"] == "unsupported_structure"
        assert result["ok"] is False
        assert result["video_count"] == 0


def test_playback_callbacks_video_action_fields_default_none() -> None:
    """发现（链路）：删除/重下回调字段默认 None，未绑定返回 404 语义而非 500。"""
    from services import playback_http_service

    fields = playback_http_service.PlaybackCallbacks.__dataclass_fields__
    assert "delete_video" in fields
    assert "redownload_video" in fields
    assert fields["delete_video"].default is None
    assert fields["redownload_video"].default is None


def test_fixed_port_helper_binds_expected_port() -> None:
    """壁纸持久化：固定端口，避免 localStorage 因随机端口每次清空。"""
    from web_desktop_app import _DESKTOP_UI_PORT, _bind_server_with_fixed_port, StudyCheckHandler

    assert _DESKTOP_UI_PORT == 8765
    server = _bind_server_with_fixed_port(StudyCheckHandler)
    try:
        assert server.server_address[1] == 8765
    finally:
        server.server_close()
