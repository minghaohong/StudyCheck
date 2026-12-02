"""片长自动修复流程的回归护栏（2026-11-29，黄品溢体检事故复盘）。

锁住事故报告第五节的十条修复：

1. 片长来源顺序：配置明确值 → 本地媒体 ffprobe → md 明确时长 →
   平台元数据 → Codex 仅作最后辅助。
2. ``duration_seconds <= 0`` 一律算失败，绝不写盘。
3. 图文链接标 ``duration_not_applicable``，不计入片长缺失。
4. （后台收尾在 ``web_desktop_app.py``，见 ``test_self_repair_and_version_takeover``）
5. 修复后自动重体检，缺失数是否下降是最终成功标准。
6. 按平台分批，每批最多 10 条。
7. 每批成功立即落盘（断点续修）。
8. 解析器工作目录 ``user_data/runtime/duration-repair/<task-id>`` 由主程序预建。
9. 单条/单批/总任务分别超时（进程树终止见 ``codex_cli_runtime`` 测试）。
10. 独立结果 JSON，不从控制台尾部提取。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from learning import duration_backfill, progress_store, self_repair
from services import codex_service
from storage import path_context
from workflows import runtime_context


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """与 test_self_repair_and_version_takeover.py 同款隔离数据目录。"""
    data = tmp_path / "data"
    data.mkdir()
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    db = data / "homework.db"
    progress = data / "learning_progress.json"
    progress.write_text(json.dumps({"version": 2, "courses": {}}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress)
    monkeypatch.setattr(runtime_context, "DB_PATH", db)
    monkeypatch.setattr(runtime_context, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(runtime_context, "DATA_DIR", data)
    return {"data": data, "progress": progress, "db": db, "downloads": downloads}


# --------------------------------------------------------------------------- #
# 2. duration_seconds <= 0 必须判定为失败
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("value", "ok", "seconds", "reason"),
    [
        (0, False, 0, "zero_or_negative"),
        (-5, False, 0, "zero_or_negative"),
        ("0", False, 0, "zero_or_negative"),
        (None, False, 0, "not_a_number"),
        ("abc", False, 0, "not_a_number"),
        (4 * 3600 + 1, False, 0, "exceeds_max"),
        (41, True, 41, ""),
        ("227", True, 227, ""),
        (30.5, True, 30, ""),
    ],
)
def test_validate_duration_seconds(value: Any, ok: bool, seconds: int, reason: str) -> None:
    """0/负数/非数字/超 4 小时一律失败；正数才算成功。"""
    assert duration_backfill.validate_duration_seconds(value) == (ok, seconds, reason)


# --------------------------------------------------------------------------- #
# 3. 图文链接不纳入片长缺失统计
# --------------------------------------------------------------------------- #


def test_graphic_url_marked_not_applicable() -> None:
    """抖音图文链接标成不适用，视频链接不动。"""
    assert duration_backfill.is_graphic_url("https://www.douyin.com/note/1234567890123456789")
    assert not duration_backfill.is_graphic_url("https://www.douyin.com/video/1234567890123456789")
    assert not duration_backfill.is_graphic_url("https://www.bilibili.com/video/BV1xx")

    course = {
        "items": {
            "v1": {"url": "https://www.douyin.com/note/123", "video_duration_seconds": 0},
            "v2": {"url": "https://www.bilibili.com/video/BV1xx", "video_duration_seconds": 0},
            "v3": {"url": "https://www.douyin.com/note/456", "video_duration_seconds": 0,
                   "duration_not_applicable": True},
        }
    }
    assert duration_backfill.mark_graphic_items(course) == 1
    assert course["items"]["v1"]["duration_not_applicable"] is True
    assert "duration_not_applicable" not in course["items"]["v2"]
    # 再标一次不重复计
    assert duration_backfill.mark_graphic_items(course) == 0


def test_check_durations_excludes_graphic(isolated: dict[str, Path], tmp_path: Path) -> None:
    """体检：图文卡不算缺片长，真正缺的才算。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {"index": 1, "title": "图文", "url": "https://www.douyin.com/note/123",
                       "video_duration_seconds": 0},
                "v2": {"index": 2, "title": "视频", "url": "https://www.bilibili.com/video/BV1xx",
                       "video_duration_seconds": 0},
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.scan()
    gap = next(item for item in result["items"] if item["id"] == "duration_gap")
    assert gap["count"] == 1, "图文那张不该算进缺片长"


# --------------------------------------------------------------------------- #
# 1. md 明确写出的时长才抄录（确定性来源，排在 Codex 之前）
# --------------------------------------------------------------------------- #


def test_fill_missing_durations_from_markdown() -> None:
    """只抄录 md 原文明确标的时长；没标的留 0；图文跳过。"""
    tasks = [
        {"url": "https://www.bilibili.com/video/BV1aa", "video_duration_seconds": 0},
        {"url": "https://www.bilibili.com/video/BV1bb", "video_duration_seconds": 0},
        {"url": "https://www.douyin.com/note/123", "video_duration_seconds": 0},
        {"url": "https://www.bilibili.com/video/BV1cc", "video_duration_seconds": 99},
    ]
    markdown = (
        "- [P001](https://www.bilibili.com/video/BV1aa) 30:09\n"
        "- [图文](https://www.douyin.com/note/123) 12:34\n"
    )
    stats = duration_backfill.fill_missing_durations_from_markdown(tasks, markdown)
    assert stats["filled"] == 1
    assert tasks[0]["video_duration_seconds"] == 30 * 60 + 9
    assert tasks[1]["video_duration_seconds"] == 0, "md 没写时长就留 0，不猜"
    assert tasks[2]["video_duration_seconds"] == 0, "图文不补片长"
    assert tasks[3]["video_duration_seconds"] == 99, "已有片长的不覆盖"


# --------------------------------------------------------------------------- #
# 6/7/8/10. Codex 兜底：按平台分批、每批立即落盘、预建工作目录、独立结果 JSON
# --------------------------------------------------------------------------- #


def _make_course(tmp_path: Path, n_bilibili: int) -> tuple[Path, Path, list[str]]:
    """造一门课：n 条 B 站缺片长 + 1 条抖音图文。返回 (md, config_path, bilibili_urls)。"""
    md = tmp_path / "c.md"
    lines = []
    tasks: list[dict[str, Any]] = []
    urls: list[str] = []
    for i in range(n_bilibili):
        url = f"https://www.bilibili.com/video/BV1xx{i:03d}"
        urls.append(url)
        lines.append(f"- [第{i + 1}集]({url})")
        tasks.append({"index": i + 1, "title": f"第{i + 1}集", "url": url,
                      "video_duration_seconds": 0})
    note_url = "https://www.douyin.com/note/1234567890123456789"
    lines.append(f"- [图文]({note_url})")
    tasks.append({"index": n_bilibili + 1, "title": "图文", "url": note_url,
                  "video_duration_seconds": 0})
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    config_path = tmp_path / "task_config.json"
    config_path.write_text(
        json.dumps({"video_tasks": tasks}, ensure_ascii=False), encoding="utf-8"
    )
    return md, config_path, urls


@pytest.fixture()
def codex_patched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """把 Codex 兜底的外部依赖全部换成临时目录/假命令。"""
    monkeypatch.setattr(path_context, "USER_RUNTIME_DIR", tmp_path / "user_data" / "runtime")
    monkeypatch.setattr(path_context, "IMPORTS_DIR", tmp_path / "user_data" / "imports")
    return {"tmp": tmp_path}


def _fake_codex(return_seconds: int) -> Any:
    """假 Codex：把 --output-last-message 写成结果 JSON，prompt 里出现的 URL 全给同一片长。"""
    def fake_run(command: list[str], *, cwd: Path | None = None, timeout: float | None = None,
                 input_text: str | None = None, **_kwargs: Any) -> subprocess.CompletedProcess:
        idx = command.index("--output-last-message")
        result_file = Path(command[idx + 1])
        urls = list(dict.fromkeys(re.findall(r"https?://\S+", input_text or "")))
        rows = [
            {"url": url.rstrip(")]}>,\"'"), "duration_seconds": return_seconds}
            for url in urls
        ]
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
    return fake_run


def test_codex_repair_batches_by_platform_and_persists_per_batch(
    codex_patched: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """12 条 B 站 → 2 批（10+2），图文标不适用不进 Codex，每批结果独立落盘。"""
    md, config_path, urls = _make_course(tmp_path, 12)
    monkeypatch.setattr(codex_service, "find_codex_command", lambda *a, **k: ["codex"])
    monkeypatch.setattr(codex_service, "run_codex_process", _fake_codex(41))
    monkeypatch.setattr(runtime_context, "task_config_path_for_markdown", lambda _md: config_path)
    monkeypatch.setattr(
        runtime_context, "load_task_config",
        lambda _md: json.loads(config_path.read_text(encoding="utf-8-sig")),
    )

    result = self_repair.codex_repair_course(md)

    assert result["ok"] is True
    assert result["patched"] == 12
    assert result["batches"] == 2, "12 条按每批 10 条应拆成 2 批"
    assert result["failed_batches"] == 0
    assert result["remaining_missing"] == 0
    assert result["marked_not_applicable"] == 1
    # 工作目录是主程序预建的，独立结果文件每批一份
    work_dir = Path(result["work_dir"])
    assert work_dir.is_dir()
    assert (work_dir / "batch-bilibili-0.json").is_file()
    assert (work_dir / "batch-bilibili-1.json").is_file()
    assert len(result["result_files"]) == 2
    # 配置里 12 条全补上，图文标了不适用
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    by_url = {t["url"]: t for t in saved["video_tasks"]}
    assert all(by_url[u]["video_duration_seconds"] == 41 for u in urls)
    assert by_url["https://www.douyin.com/note/1234567890123456789"]["duration_not_applicable"] is True


def test_codex_repair_rejects_zero_durations(
    codex_patched: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex 返回 0 也算失败：不写盘、patched 为 0、原因记清楚。"""
    md, config_path, urls = _make_course(tmp_path, 3)
    monkeypatch.setattr(codex_service, "find_codex_command", lambda *a, **k: ["codex"])
    monkeypatch.setattr(codex_service, "run_codex_process", _fake_codex(0))
    monkeypatch.setattr(runtime_context, "task_config_path_for_markdown", lambda _md: config_path)
    monkeypatch.setattr(
        runtime_context, "load_task_config",
        lambda _md: json.loads(config_path.read_text(encoding="utf-8-sig")),
    )

    result = self_repair.codex_repair_course(md)

    assert result["ok"] is False
    assert result["patched"] == 0
    assert result["reason"] == "all_rows_invalid"
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    by_url = {t["url"]: t for t in saved["video_tasks"]}
    assert all(by_url[u]["video_duration_seconds"] == 0 for u in urls), "0 不能写盘"


# --------------------------------------------------------------------------- #
# 5. 修复后自动重体检：缺失数是否下降是最终成功标准
# --------------------------------------------------------------------------- #


def test_repair_summary_reports_duration_gap_before_after(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """repair() 的汇总里必须有 duration_gap 前后数，调用方按它判断成功。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {"index": 1, "title": "第一集",
                       "url": "https://www.bilibili.com/video/BV1aa",
                       "video_duration_seconds": 0},
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    # duration_gap 步骤真跑了：没媒体、md 也没写时长，补不上 0 条；
    # 收尾复检照常跑，前后数应一致、如实报。
    result = self_repair.repair(only=["duration_gap"], use_codex=False)
    assert len(result["steps"]) == 1, "duration_gap 步骤必须真跑"
    gap = result["summary"].get("duration_gap")
    assert gap is not None, "汇总必须带 duration_gap 前后数"
    assert gap["before"] == 1
    assert gap["after"] == 1, "这轮没修片长，前后数应一致、如实报"
    assert result["summary"]["after"].get("duration_gap") == 1


def test_repair_with_no_steps_reports_after_as_before(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """一个步骤都没跑（没复检）时，after 不许写 0 冒充修好了。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {"index": 1, "title": "第一集",
                       "url": "https://www.bilibili.com/video/BV1aa",
                       "video_duration_seconds": 0},
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    # duplicate_courses 没被体检标出需要修复，所以一个步骤都不会跑。
    result = self_repair.repair(only=["duplicate_courses"], use_codex=False)
    assert result["steps"] == []
    gap = result["summary"].get("duration_gap")
    assert gap["before"] == 1
    assert gap["after"] == 1, "没复检就按修前数报，不能写 0"
    assert "1 → 0" not in result["message"], "消息里不许出现没发生的下降"
