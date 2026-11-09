"""下载完成前的媒体质量检查（2026-11-04）。

用户反馈「视频没声音 / 播不动」时，需要能区分：
- 源文件本来就没有音轨（静音素材，正常）；
- 文件损坏或只有错误页（必须判失败、不能标成下载完成）。

这里用真实 ffmpeg 生成样本，验证 `probe_video` / `_validate_video` 的事实采集，
覆盖 ffprobe 与 ffmpeg -i 两条解析路径。没有 ffmpeg 的机器自动跳过。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import douyin_browser_download as media  # noqa: E402


@pytest.fixture()
def ffmpeg_exe() -> str:
    try:
        path = media._ffmpeg_exe()
    except Exception:  # pragma: no cover - 依赖本机二进制
        pytest.skip("本机没有 imageio-ffmpeg，跳过媒体校验测试")
    if not Path(path).is_file():
        pytest.skip("ffmpeg 可执行文件不存在")
    return path


def _make_video(path: Path, ffmpeg: str, *, with_audio: bool) -> Path:
    command = [ffmpeg, "-y", "-loglevel", "error",
               "-f", "lavfi", "-i", "color=c=black:s=320x240:d=5"]
    if with_audio:
        command += ["-f", "lavfi", "-i", "sine=frequency=440:duration=5",
                    "-c:a", "aac", "-shortest"]
    command += ["-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True, capture_output=True)
    return path


def test_probe_reports_audio_stream(ffmpeg_exe, tmp_path) -> None:
    clip = _make_video(tmp_path / "with_audio.mp4", ffmpeg_exe, with_audio=True)
    info = media.probe_video(clip)

    assert info["has_video"] is True
    assert info["has_audio"] is True
    assert info["audio_codec"], "有音轨就要记下编码，学生报无声时才有依据"
    assert info["duration"] > 0


def test_silent_source_is_detected_without_being_treated_as_broken(ffmpeg_exe, tmp_path) -> None:
    clip = _make_video(tmp_path / "silent.mp4", ffmpeg_exe, with_audio=False)
    info = media._validate_video(clip)

    assert info["has_video"] is True
    assert info["has_audio"] is False
    assert "no_audio_stream" in info["warnings"]
    # 静音素材是正常文件：校验必须通过，只留一条警告。
    assert info["quality"]["result"] == "ok"
    assert info["quality"]["has_audio"] is False


def test_corrupted_file_is_rejected(ffmpeg_exe, tmp_path) -> None:
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"<html>403 Forbidden</html>" * 200)

    info = media.probe_video(broken)
    assert info["has_video"] is False
    with pytest.raises(media.VerifyFailedError):
        media._validate_video(broken)


def test_ffprobe_and_ffmpeg_paths_agree(ffmpeg_exe, tmp_path, monkeypatch) -> None:
    clip = _make_video(tmp_path / "both.mp4", ffmpeg_exe, with_audio=True)

    fallback = media.probe_video(clip)  # 默认：没有同目录 ffprobe 时走 ffmpeg -i
    system_probe = shutil.which("ffprobe")
    if not system_probe:
        pytest.skip("本机没有 ffprobe，无法比对两条解析路径")
    monkeypatch.setenv("STUDYCHECK_FFPROBE", system_probe)
    probed = media.probe_video(clip)

    assert probed["probe_engine"] == "ffprobe"
    assert probed["has_video"] is True
    assert probed["has_audio"] is True
    # 两条路径对「有没有音轨」的结论必须一致，否则不同机器会给出不同诊断。
    assert fallback["has_audio"] == probed["has_audio"]


def _require_ffprobe(monkeypatch) -> None:
    probe = shutil.which("ffprobe")
    if not probe:
        pytest.skip("本机没有 ffprobe，无法读取流时间戳")
    monkeypatch.setenv("STUDYCHECK_FFPROBE", probe)


def test_av_timing_is_recorded_from_stream_timestamps(ffmpeg_exe, tmp_path, monkeypatch) -> None:
    """记录音视频两条流各自的起点，供「是源文件错位还是播放器问题」的排查。"""
    _require_ffprobe(monkeypatch)
    clip = _make_video(tmp_path / "av.mp4", ffmpeg_exe, with_audio=True)

    timing = media.probe_video(clip)["av_timing"]

    assert timing["video_start"] is not None
    assert timing["audio_start"] is not None
    assert abs(timing["offset_seconds"]) < 0.5, "正常样本的音画起点应基本对齐"
    assert timing["video_stream_duration"] and timing["audio_stream_duration"]


def test_delayed_audio_start_is_reported_as_fact(ffmpeg_exe, tmp_path, monkeypatch) -> None:
    """音频整体后移 0.5s 的样本：offset 必须如实反映，不能四舍五入成 0。"""
    _require_ffprobe(monkeypatch)
    clip = tmp_path / "delayed_audio.mp4"
    subprocess.run(
        [ffmpeg_exe, "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=black:s=320x240:d=5",
         "-itsoffset", "0.5", "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
         "-c:v", "mpeg4", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip)],
        check=True, capture_output=True,
    )

    timing = media.probe_video(clip)["av_timing"]

    assert timing["offset_seconds"] >= 0.3, f"实际 offset={timing['offset_seconds']}"


def test_short_audio_track_raises_warning_but_keeps_file(ffmpeg_exe, tmp_path, monkeypatch) -> None:
    """音轨明显短于画面：记警告但保留文件，让学生自己决定重下还是继续看。"""
    _require_ffprobe(monkeypatch)
    clip = tmp_path / "short_audio.mp4"
    subprocess.run(
        [ffmpeg_exe, "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=black:s=320x240:d=10",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-c:v", "mpeg4", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip)],
        check=True, capture_output=True,
    )

    info = media._validate_video(clip)

    assert "stream_duration_mismatch" in info["warnings"]
    assert info["quality"]["result"] == "ok", "时长不匹配只提示，不当作坏文件"
    assert info["quality"]["av_timing"]["duration_gap_seconds"] < -1


def test_player_page_reports_av_timing_and_dropped_frames() -> None:
    """播放页的「复制诊断」要把音画时间戳和丢帧一起带上。"""
    from services import playback_page_service

    page = {
        "title": "t", "video_url": "/video?token=t", "complete_url": "/complete?token=t",
        "progress_url": "/progress?token=t", "homework_save_url": "/homework-save?token=t",
        "attachment_upload_url": "/attachment-upload?token=t",
        "attachment_delete_url": "/attachment-delete?token=t",
        "output_hint": "h", "homework_fields_html": "", "question_jump_html": "",
        "item_id_json": '"video-0001"', "draft_key": "k", "session_id": "s",
        "initial_watched_seconds": "0", "initial_last_position_seconds": "0",
        "initial_completed": "false", "online_mode": "false", "needs_download": "false",
        "online_url": '""', "learning_session_expires_at": "0",
        "learning_session_duration_seconds": "0",
    }
    html = playback_page_service.render_player_page(page)

    assert "音画时间戳" in html
    assert "getVideoPlaybackQuality" in html
    assert "丢帧" in html
