"""樊浩轩 2026-12-10 修复报告回归：黑马 C 语言 157 题（QB-U01），v0.12.1。

症状①：视频已下载，课程进度页仍显示“先下载这条”，点一下瞬间能看。
症状②：第一条“关键字”任务看完填好保存后，自查连报两次错
  （incomplete_input_index / no_recognizable_question_ids，duration 0）。

根因（均在 0.15.0 HEAD 925ca72 上复现确认，见
``~/workspace/fix-fanhao-xuan-20261210/repro_0150.py``）：
1. 自查索引守卫只认“第 N 题”/T 编号/评分块；单条任务作业 MD 由
   learning/homework_store.py 生成，标题行是 ``# P001 关键字``，三种
   都没有 → 保守拦下，Codex 一次都没调。
2. 进度合并（learning/progress_io._merge_current_item_state）卡级
   不补本地定位字段：云端形态保存一次就把磁盘已有的 files/task_dir
   抹掉；课程页 Y02 重扫只认规范目录，标题改过就认不出来。

修复：
- services/codex_input_index.py：第四路题号——Markdown 标题 P 编号
  （只认 ``^#{1,6} P(\\d+)``，正文提到不算）。
- learning/progress_io.py：合并时补回磁盘验证存在的 files/asset_files/
  task_dir（已清理/待清理的卡不恢复；出方向已有值不动）。
- learning/file_locator.py：重建目录查不到时，按编号在同天目录找唯一
  的 VideoNNN_* 同名目录（task.json 身份冲突时排除，多个时不猜）。

本文件全部用 pytest 临时目录与合成数据，无真实网络访问。
"""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mock_codex
from learning import file_locator, homework_store, progress_io, video_items
from learning.video_items import notes_template
from services import codex_input_index, codex_service
from storage import runtime_utils
from web_desktop import state as wd_state

BILI = "https://www.bilibili.com/video/BV1xx411c7mD/"


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _check(md_path: Path, excerpt: str) -> dict:
    return codex_input_index.check_index_completeness(
        {}, [md_path], "## 可读文本摘录\n" + excerpt
    )


def _p_md() -> str:
    """单条任务作业 MD 的最小形态：只有 P 编号标题，没有其他题号。"""
    return (
        "# P001 关键字\n"
        "\n"
        "- 视频编号：V001\n"
        "- 所属天数：第一天\n"
        "\n"
        "## 关键字\n"
        "\n"
        "关键字是 C 语言保留给系统使用的标识符，共 32 个，不能用作变量名。\n"
    )


# ---------------------------------------------------------------------------
# A. P 编号标题守卫
# ---------------------------------------------------------------------------


def test_p_heading_only_md_passes_gate(tmp_path: Path) -> None:
    """只有 P 编号标题的提交 MD 不再报 no_recognizable_question_ids。"""
    md_path = _write(tmp_path, "p001.md", _p_md())
    result = _check(md_path, _p_md())

    assert result["complete"] is True
    assert result["incomplete_reason"] == ""
    assert result["detected_schemes"] == ["p_heading"]
    assert result["source_p_questions"] == [1]
    assert result["excerpt_p_questions"] == [1]
    assert result["missing_p_questions"] == []


def test_p_heading_truncated_excerpt_reports_missing_p(tmp_path: Path) -> None:
    """摘录缺了 P002：按 missing_p_questions 拦下，不静默放行。"""
    full = "# P001 关键字\n\n答案一。\n\n# P002 标识符\n\n答案二。\n"
    md_path = _write(tmp_path, "p12.md", full)
    result = _check(md_path, "# P001 关键字\n\n答案一。\n")

    assert result["complete"] is False
    assert result["incomplete_reason"] == "missing_p_questions"
    assert result["missing_p_questions"] == [2]
    assert result["source_p_questions"] == [1, 2]


def test_body_mention_of_p_number_creates_no_question(tmp_path: Path) -> None:
    """正文里顺便提到 P001 不是题目：不能凭空生成题号。"""
    md_path = _write(tmp_path, "plain.md", "正文里提到 P001 和 P002，但没有标题。\n" * 3)
    result = _check(md_path, "正文里提到 P001 和 P002，但没有标题。\n")

    assert result["complete"] is False
    assert result["incomplete_reason"] == "no_recognizable_question_ids"
    assert result["detected_schemes"] == []


def test_p_number_list_item_is_not_a_question(tmp_path: Path) -> None:
    """``- P001 xxx`` 列表项不是标题：不能算题号。

    逐集 MD 的题目行就是这种列表项（见 test_codex_index_completeness.py
    的 _question_block），它们靠 T 编号/评分块识别；一旦列表项也算 P 题号，
    旧测试的 detected_schemes 会变，且正文列表会凭空造题。
    """
    md_path = _write(tmp_path, "list.md", "- P001 视频标题 1\n- P002 视频标题 2\n")
    result = _check(md_path, "- P001 视频标题 1\n- P002 视频标题 2\n")

    assert result["complete"] is False
    assert result["incomplete_reason"] == "no_recognizable_question_ids"
    assert result["detected_schemes"] == []


def _p001_task_dir(tmp_path: Path) -> Path:
    """用真实生成器造一条 P001 任务目录（6 个相关文件，与报告一致）。"""
    task_dir = tmp_path / "Day01" / "Video001_P001 关键字"
    hw_dir = task_dir / "homework"
    hw_dir.mkdir(parents=True)
    item = {"video_number": 1, "index": 1, "title": "P001 关键字",
            "day_label": "第一天", "url": BILI}
    payload = {"updated_at": "2026-12-10 21:00:00",
               "P001_q1": "关键字是 C 语言保留给系统使用的标识符，共 32 个，不能用作变量名。"}
    text = homework_store.homework_markdown(
        item, payload, [{"key": "P001_q1", "label": "关键字"}],
        format_requirements=lambda req, n: "", now_text=lambda: "2026-12-10 21:00:00",
    )
    (hw_dir / "student_work.md").write_text(text, encoding="utf-8")
    (task_dir / "task.json").write_text(json.dumps(
        {"video_id": "v001", "video_number": 1, "title": "P001 关键字",
         "url": BILI, "day_key": "day01"}, ensure_ascii=False), encoding="utf-8")
    (task_dir / "video_notes.md").write_text(
        notes_template("P001 关键字", BILI), encoding="utf-8")
    (task_dir / "watch_log.json").write_text(json.dumps(
        {"video_id": "v001", "summary": {"session_count": 1, "duration_seconds": 600,
         "effective_watch_seconds": 600, "effective_watch_ratio": 1.0}}, ensure_ascii=False),
        encoding="utf-8")
    (task_dir / "self_check_report.json").write_text("{}", encoding="utf-8")
    (task_dir / "submission_manifest.json").write_text("{}", encoding="utf-8")
    return task_dir


def test_single_task_student_work_passes_gate_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全链路：P001 单条任务自查，索引门禁过 → mock Codex 真被调用 → 通过。"""
    task_dir = _p001_task_dir(tmp_path)
    index = codex_input_index.build_input_index(
        task_dir, {}, reports_dir=tmp_path / "reports")
    assert index["file_count"] == 6
    assert index["index_completeness"]["complete"] is True
    assert index["index_completeness"]["detected_schemes"] == ["p_heading"]

    mock = mock_codex.install_mock(monkeypatch, "pass")
    result = codex_service.run_student_check(task_dir, {}, reports_dir=tmp_path / "reports2")

    assert result["passed"] is True
    assert mock.calls, "mock 从未被调用：生产代码根本没走到 Codex 调用点"
    assert result.get("technical_error") is None


# ---------------------------------------------------------------------------
# B. 进度合并：本地定位字段防抹除
# ---------------------------------------------------------------------------


def _progress_with_locator(tmp_path: Path) -> tuple[Path, dict[str, Any], Path, Path]:
    """磁盘进度：v001 带真实存在的 files/task_dir。"""
    video = tmp_path / "dl" / "Day01" / "Video001_P001 关键字" / "video.mp4"
    video.parent.mkdir(parents=True)
    # 40 KB：过 video_service.is_non_empty_media_file 的 32 KB 下限。
    # 小于 32 KB 的 mp4 按本项目口径就是“没下载完”的残骸，不算已下载
    # （见 test_save_progress_does_not_resurrect_broken_media）。
    video.write_bytes(b"\x00" * (40 * 1024))
    progress_path = tmp_path / "progress.json"
    progress = {"courses": {"qb-u01": {
        "title": "黑马 C 语言 157 题", "download_dir": str(tmp_path / "dl"),
        "content_key": "qb-u01_v1",
        "items": {"v001": {
            "video_number": 1, "title": "P001 关键字", "day_key": "day01",
            "url": BILI, "files": [str(video)], "asset_files": [],
            "task_dir": str(video.parent),
            "video_duration_seconds": 600, "completed": False,
        }},
    }}}
    progress_path.write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")
    return progress_path, progress, video, video.parent


def _cloud_shaped(progress: dict[str, Any]) -> dict[str, Any]:
    """云端快照形态：不带本机字段（task_dir / files / task_config）。"""
    outgoing = deepcopy(progress)
    item = outgoing["courses"]["qb-u01"]["items"]["v001"]
    for key in ("files", "asset_files", "task_dir"):
        item.pop(key, None)
    return outgoing


def test_save_progress_preserves_verified_local_locator(tmp_path: Path) -> None:
    """云端形态保存后，磁盘已有的 files/task_dir 必须还在。"""
    progress_path, progress, video, task_dir = _progress_with_locator(tmp_path)
    progress_io.save_progress(progress_path, _cloud_shaped(progress))

    kept = json.loads(progress_path.read_text(encoding="utf-8"))["courses"]["qb-u01"]["items"]["v001"]
    assert kept.get("files") == [str(video)]
    assert kept.get("task_dir") == str(task_dir)


def test_save_progress_keeps_outgoing_locator_when_present(tmp_path: Path) -> None:
    """出方向自己有定位值时不动它：不拿磁盘值无条件覆盖。"""
    progress_path, progress, video, task_dir = _progress_with_locator(tmp_path)
    outgoing = _cloud_shaped(progress)
    other_video = tmp_path / "dl" / "Day01" / "Video001_P001 关键字" / "video2.mp4"
    other_video.write_bytes(b"\x00" * 64)
    item = outgoing["courses"]["qb-u01"]["items"]["v001"]
    item["files"] = [str(other_video)]
    item["task_dir"] = str(task_dir)
    progress_io.save_progress(progress_path, outgoing)

    kept = json.loads(progress_path.read_text(encoding="utf-8"))["courses"]["qb-u01"]["items"]["v001"]
    assert kept.get("files") == [str(other_video)]
    assert kept.get("task_dir") == str(task_dir)


def test_save_progress_ignores_deleted_local_files(tmp_path: Path) -> None:
    """磁盘上已不存在的路径不复活：只补验证存在的文件。

    视频删了、任务目录还在（作业文件都在）：files 不恢复；task_dir 仍恢复，
    因为目录本身存在且是作业文件的真实位置——定位器进目录扫不到视频，
    仍会正确报“先下载这条”。
    """
    progress_path, progress, video, task_dir = _progress_with_locator(tmp_path)
    video.unlink()
    progress_io.save_progress(progress_path, _cloud_shaped(progress))

    kept = json.loads(progress_path.read_text(encoding="utf-8"))["courses"]["qb-u01"]["items"]["v001"]
    assert not kept.get("files")
    assert kept.get("task_dir") == str(task_dir)


def test_save_progress_ignores_deleted_task_dir(tmp_path: Path) -> None:
    """整个任务目录都没了：files 和 task_dir 都不恢复。"""
    progress_path, progress, video, task_dir = _progress_with_locator(tmp_path)
    video.unlink()
    task_dir.rmdir()
    progress_io.save_progress(progress_path, _cloud_shaped(progress))

    kept = json.loads(progress_path.read_text(encoding="utf-8"))["courses"]["qb-u01"]["items"]["v001"]
    assert not kept.get("files")
    assert not kept.get("task_dir")


@pytest.mark.parametrize("size", [0, 4 * 1024])
def test_save_progress_does_not_resurrect_broken_media(tmp_path: Path, size: int) -> None:
    """0 字节空壳 / 4 KB 半截视频不复活：自查修复刚清掉的坏登记不能补回来。

    回归：合并初版只看 is_file()，self_repair.unplayable_media 清掉 files=[]
    后，save_progress 又从磁盘把它补回去，体检复检永远报同一条。
    """
    progress_path, progress, video, _ = _progress_with_locator(tmp_path)
    video.write_bytes(b"\x00" * size)
    progress_io.save_progress(progress_path, _cloud_shaped(progress))

    kept = json.loads(progress_path.read_text(encoding="utf-8"))["courses"]["qb-u01"]["items"]["v001"]
    assert not kept.get("files")


def test_save_progress_does_not_restore_pending_cleanup_locator(tmp_path: Path) -> None:
    """待清理的卡不恢复定位：清理分支优先，定位合并跑不到。"""
    progress_path, progress, video, task_dir = _progress_with_locator(tmp_path)
    on_disk = json.loads(progress_path.read_text(encoding="utf-8"))
    on_disk["courses"]["qb-u01"]["items"]["v001"]["local_data_cleanup_pending"] = True
    progress_path.write_text(json.dumps(on_disk, ensure_ascii=False), encoding="utf-8")
    progress_io.save_progress(progress_path, _cloud_shaped(progress))

    kept = json.loads(progress_path.read_text(encoding="utf-8"))["courses"]["qb-u01"]["items"]["v001"]
    assert not kept.get("files")
    assert not kept.get("task_dir")
    assert kept.get("local_data_cleanup_pending") is True
    assert kept.get("active") is False


# ---------------------------------------------------------------------------
# C. 定位器：标题改过后的同名目录兜底
# ---------------------------------------------------------------------------


def _rebuilt_dir(download_dir: Path, *, day_key: str, number: int, title: str) -> Path:
    return (
        download_dir
        / video_items.day_dir_name(day_key, safe_filename=runtime_utils.safe_filename)
        / video_items.video_dir_name(number, title, safe_filename=runtime_utils.safe_filename)
    )


def _c2_course(tmp_path: Path) -> tuple[dict[str, Any], Path, Path]:
    """C2 夹具：磁盘目录是旧标题建的，当前标题已改过，卡上无定位字段。"""
    download_dir = tmp_path / "dl"
    old_dir = _rebuilt_dir(download_dir, day_key="day01", number=1, title="P001 关键字精讲")
    video = old_dir / "video.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00" * 1024)
    item = {"index": 1, "video_number": 1, "title": "P001 关键字", "day_key": "day01",
            "url": BILI, "files": [],
            "task_dir": str(tmp_path / "old-machine" / "Video001_x")}
    course = {"title": "黑马 C 语言 157 题", "download_dir": str(download_dir),
              "items": {"v001": item}}
    return course, download_dir, video


def test_rebuilt_lookup_finds_renamed_title_dir(tmp_path: Path) -> None:
    """标题改过：同名目录兜底找到旧标题目录里的视频。"""
    _, download_dir, video = _c2_course(tmp_path)
    item = {"index": 1, "video_number": 1, "title": "P001 关键字", "day_key": "day01",
            "url": BILI, "files": [],
            "task_dir": str(tmp_path / "old-machine" / "Video001_x")}
    assert file_locator.first_existing_video_file_in_rebuilt_dir(item, download_dir) == video


def test_rebuilt_lookup_ambiguous_siblings_returns_none(tmp_path: Path) -> None:
    """同名目录有两个且都有视频：不猜，返回 None。"""
    course, download_dir, _ = _c2_course(tmp_path)
    other = _rebuilt_dir(download_dir, day_key="day01", number=1, title="P001 关键字重录")
    (other / "video.mp4").parent.mkdir(parents=True, exist_ok=True)
    (other / "video.mp4").write_bytes(b"\x00" * 512)
    item = course["items"]["v001"]
    assert file_locator.first_existing_video_file_in_rebuilt_dir(item, download_dir) is None
    snap = wd_state._course_items(course)
    assert snap[0]["downloaded"] is False
    assert snap[0]["needs_download"] is True


def test_rebuilt_lookup_task_json_mismatch_excluded(tmp_path: Path) -> None:
    """同名目录的 task.json 身份冲突（别的任务）：排除它，不算到这张卡上。"""
    course, download_dir, video = _c2_course(tmp_path)
    old_dir = video.parent
    (old_dir / "task.json").write_text(json.dumps(
        {"video_id": "v999", "url": "https://www.bilibili.com/video/BV_other/"},
        ensure_ascii=False), encoding="utf-8")
    item = dict(course["items"]["v001"], video_id="v001")
    assert file_locator.first_existing_video_file_in_rebuilt_dir(item, download_dir) is None

    # 身份一致的同名目录仍可认。
    (old_dir / "task.json").write_text(json.dumps(
        {"video_id": "v001", "url": BILI}, ensure_ascii=False), encoding="utf-8")
    assert file_locator.first_existing_video_file_in_rebuilt_dir(item, download_dir) == video


def test_zero_byte_shell_in_sibling_not_counted(tmp_path: Path) -> None:
    """同名目录里只有 0 字节空壳：不算已下载。"""
    course, download_dir, video = _c2_course(tmp_path)
    video.write_bytes(b"")
    item = course["items"]["v001"]
    assert file_locator.first_existing_video_file_in_rebuilt_dir(item, download_dir) is None
    snap = wd_state._course_items(course)
    assert snap[0]["downloaded"] is False
    assert snap[0]["needs_download"] is True


def test_course_items_title_changed_still_downloaded(tmp_path: Path) -> None:
    """课程页：标题改过、卡上无定位字段，视频在旧标题目录里仍显示已下载。"""
    course, _, _ = _c2_course(tmp_path)
    snap = wd_state._course_items(course)
    assert snap[0]["downloaded"] is True
    assert snap[0]["needs_download"] is False
    assert snap[0]["playback_mode"] == "local"
