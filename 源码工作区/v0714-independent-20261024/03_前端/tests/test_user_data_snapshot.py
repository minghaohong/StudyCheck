"""SC-08：user_data 快照/恢复/空间检查/回退错误上报的回归护栏。

对应 plans/SC-08-verify.md #1/#3/#4 与 PDF_COVERAGE SC-08-1/2/3/4。
全部用临时目录，绝不写真实 user_data。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest

from services import user_data_snapshot as snap


def _make_user_data(root: Path) -> dict[str, bytes]:
    """造一份最小 user_data：进度、作答、配置各一份，外加一个视频和一个大日志。"""
    files = {
        "data/learning_progress.json": b'{"course": "math", "p": 3}',
        "reports/20261130/answer.md": "# 答案\n2+2=4".encode("utf-8"),
        "config/client_settings.json": b'{"theme": "light"}',
        "imports/week01-abcdef1234.md": "# 第1周作业".encode("utf-8"),
        "downloads/math/Day01/video.mp4": b"V" * 4096,
        "logs/app.log": b"L" * 1024,
        "runtime/probe.tmp": b"junk",
    }
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return files


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- #
# 1. 创建快照（SC-08-1）
# --------------------------------------------------------------------------- #


def test_create_snapshot_writes_backups_with_manifest(tmp_path: Path) -> None:
    user_data = tmp_path / "user_data"
    _make_user_data(user_data)

    result = snap.create_snapshot(user_data, now=1764500000.0)

    assert result["status"] == "created", result
    snapshot = Path(result["path"])
    assert snapshot.parent == user_data / "backups"
    # 文件名可读且含时间戳
    assert snapshot.name.startswith("user_data_snapshot_")
    assert re.fullmatch(r"user_data_snapshot_\d{8}-\d{6}", snapshot.name), snapshot.name
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    recorded = {item["path"] for item in manifest["files"]}
    # 学习进度/作答/配置/导入的 md 都在快照里
    assert {
        "data/learning_progress.json",
        "reports/20261130/answer.md",
        "config/client_settings.json",
        "imports/week01-abcdef1234.md",
    } <= recorded
    # manifest 逐条记录大小与 sha256
    for item in manifest["files"]:
        assert item["size"] == (snapshot / "files" / item["path"]).stat().st_size
        assert item["sha256"] == _sha(snapshot / "files" / item["path"])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", manifest["created_at"])


def test_snapshot_excludes_videos_logs_runtime_and_backups(tmp_path: Path) -> None:
    user_data = tmp_path / "user_data"
    files = _make_user_data(user_data)
    # 快照目录自身也不能被递归快进去
    (user_data / "backups" / "user_data_snapshot_20260101-000000").mkdir(parents=True)
    (user_data / "backups" / "user_data_snapshot_20260101-000000" / "x.json").write_text("{}")

    result = snap.create_snapshot(user_data, now=1764500000.0)
    assert result["status"] == "created"

    manifest = json.loads((Path(result["path"]) / "manifest.json").read_text(encoding="utf-8"))
    recorded = {item["path"] for item in manifest["files"]}
    for excluded in ("downloads/math/Day01/video.mp4", "logs/app.log", "runtime/probe.tmp"):
        assert excluded not in recorded, f"{excluded} 不应进快照"
        assert not (Path(result["path"]) / "files" / excluded).exists()
    # 也排除同名扩展名的视频，无论放在哪个目录
    (user_data / "data" / "clip.mkv").write_bytes(b"V" * 100)
    result2 = snap.create_snapshot(user_data, now=1764500060.0)
    manifest2 = json.loads((Path(result2["path"]) / "manifest.json").read_text(encoding="utf-8"))
    assert "data/clip.mkv" not in {item["path"] for item in manifest2["files"]}
    # 被排除的原始文件原样还在
    assert (user_data / "downloads/math/Day01/video.mp4").read_bytes() == files["downloads/math/Day01/video.mp4"]


def test_snapshot_keep_limit_prunes_oldest(tmp_path: Path) -> None:
    user_data = tmp_path / "user_data"
    _make_user_data(user_data)
    backups = user_data / "backups"

    created: list[str] = []
    for index in range(5):
        result = snap.create_snapshot(user_data, keep=3, now=1764500000.0 + index * 60)
        assert result["status"] == "created", result
        created.append(Path(result["path"]).name)

    names = sorted(p.name for p in backups.iterdir() if p.is_dir())
    assert len(names) == 3, f"应只保留最近 3 份，实际 {names}"
    # 保留的是最新 3 份，最老的两份已被清
    assert names == sorted(created[-3:])
    assert created[0] not in names and created[1] not in names
    # 白名单约束：非快照命名的目录绝不被清
    stray = backups / "not-a-snapshot"
    stray.mkdir()
    snap.prune_old_snapshots(backups, keep=1)
    assert stray.exists()


# --------------------------------------------------------------------------- #
# 2. 恢复（SC-08-3）
# --------------------------------------------------------------------------- #


def test_restore_hashes_match_baseline_and_keep_untracked_files(tmp_path: Path) -> None:
    user_data = tmp_path / "user_data"
    files = _make_user_data(user_data)
    result = snap.create_snapshot(user_data, now=1764500000.0)
    snapshot = Path(result["path"])

    baseline = {
        relative: _sha(user_data / relative)
        for relative in files
        if not relative.startswith(("downloads/", "logs/", "runtime/"))
    }
    # 升级把数据弄坏了 + 新产生了一个未跟踪的大视频
    (user_data / "data/learning_progress.json").write_bytes(b'{"corrupted": true}')
    (user_data / "reports/20261130/answer.md").unlink()
    (user_data / "downloads/math/Day01/new_video.mp4").write_bytes(b"N" * 2048)

    restore = snap.restore_snapshot(snapshot, user_data)
    assert restore["status"] == "restored", restore
    assert restore["matched_snapshot"] is True
    # 恢复后哈希与升级前基线一致
    for relative, expect in baseline.items():
        assert _sha(user_data / relative) == expect, relative
        assert restore["hashes_after"][relative] == expect
    # 只覆盖快照内文件：未跟踪的新视频不被删除
    assert (user_data / "downloads/math/Day01/new_video.mp4").read_bytes() == b"N" * 2048


def test_restore_rejects_corrupt_snapshot_files(tmp_path: Path) -> None:
    user_data = tmp_path / "user_data"
    _make_user_data(user_data)
    result = snap.create_snapshot(user_data, now=1764500000.0)
    snapshot = Path(result["path"])
    # 快照里的某个文件坏了（拷贝中断场景）
    (snapshot / "files/data/learning_progress.json").write_bytes(b"broken")
    (user_data / "data/learning_progress.json").unlink()

    restore = snap.restore_snapshot(snapshot, user_data)
    assert restore["status"] == "partial"
    assert "data/learning_progress.json" in {x["path"] for x in restore["skipped"]}
    assert (user_data / "data/learning_progress.json").exists() is False, "坏快照文件不写回"


def test_restore_blocks_path_escape(tmp_path: Path) -> None:
    user_data = tmp_path / "user_data"
    _make_user_data(user_data)
    result = snap.create_snapshot(user_data, now=1764500000.0)
    snapshot = Path(result["path"])
    manifest_path = snapshot / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"].append({"path": "../../evil.json", "size": 2, "sha256": "x"})
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    restore = snap.restore_snapshot(snapshot, user_data)
    assert "../../evil.json" in {x["path"] for x in restore["skipped"]}
    assert not (tmp_path / "evil.json").exists()
    assert not (user_data / "evil.json").exists()


# --------------------------------------------------------------------------- #
# 3. 磁盘空间检查（SC-08-4）
# --------------------------------------------------------------------------- #


def test_low_disk_skips_snapshot_without_blocking(tmp_path: Path, monkeypatch) -> None:
    user_data = tmp_path / "user_data"
    _make_user_data(user_data)

    warnings: list[str] = []
    monkeypatch.setattr(
        snap.logger, "warning", lambda msg, *args: warnings.append(str(msg) % args if args else str(msg))
    )
    real_usage = shutil.disk_usage

    def fake_usage(path):
        usage = real_usage(path)
        # 剩余空间只有 100 字节
        return usage._replace(free=100)

    monkeypatch.setattr(snap.shutil, "disk_usage", fake_usage)

    result = snap.create_snapshot(user_data, now=1764500000.0)
    assert result["status"] == "skipped_low_disk"
    assert "不足" in result["reason"]
    assert not (user_data / "backups").exists() or not any((user_data / "backups").iterdir())
    assert warnings, "空间不足必须记 warning"
    # user_data 原样，升级流程不被阻塞（函数正常返回、不抛异常）
    assert (user_data / "data/learning_progress.json").exists()


def test_disk_usage_error_skips_snapshot(tmp_path: Path, monkeypatch) -> None:
    user_data = tmp_path / "user_data"
    _make_user_data(user_data)

    def broken_usage(path):
        raise OSError("disk gone")

    monkeypatch.setattr(snap.shutil, "disk_usage", broken_usage)
    result = snap.create_snapshot(user_data, now=1764500000.0)
    assert result["status"] == "skipped_low_disk"


# --------------------------------------------------------------------------- #
# 4. 回退错误上报（SC-08-2 代码层）
# --------------------------------------------------------------------------- #


def test_rollback_report_silent_when_telemetry_disabled(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "0")
    sink = snap._load_sink()
    assert sink is not None
    # 隔离 pending 队列到临时目录
    monkeypatch.setattr(sink, "_data_dir", lambda: tmp_path)

    event = snap.report_rollback_error(source="start_failed_twice", detail="boom", from_version="0.13.0", to_version="0.12.1")

    assert event is None, "遥测禁用时必须静默返回 None"
    # 零采集零落盘零请求：pending 队列没有被创建
    assert not (tmp_path / sink.PENDING_FILENAME).exists()


def test_rollback_report_enqueues_when_enabled(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "1")
    sink = snap._load_sink()
    monkeypatch.setattr(sink, "_data_dir", lambda: tmp_path)

    event = snap.report_rollback_error(source="start_failed_twice", detail="token=abcdef123456", from_version="0.13.0", to_version="0.12.1")

    assert event is not None
    assert event["event_type"] == "log"
    assert event["payload"]["kind"] == "auto_rollback"
    # detail 会被脱敏
    assert "abcdef123456" not in event["payload"]["detail"]
    pending = json.loads((tmp_path / sink.PENDING_FILENAME).read_text(encoding="utf-8"))
    assert len(pending) == 1


def test_rollback_report_survives_sink_crash(monkeypatch) -> None:
    class Boom:
        @staticmethod
        def is_enabled():
            return True

        @staticmethod
        def report_event(*args, **kwargs):
            raise RuntimeError("sink exploded")

    monkeypatch.setattr(snap, "_SINK", Boom())
    monkeypatch.setattr(snap, "_SINK_LOADED", True)
    assert snap.report_rollback_error(source="x", detail="y") is None


# --------------------------------------------------------------------------- #
# 5. version_manager 回退触发处接线
# --------------------------------------------------------------------------- #


def _write_current(base: Path, version: str, previous: str) -> None:
    versions = base / "versions"
    for item in (version, previous):
        directory = versions / item
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "StudyCheck.exe").write_bytes(b"MZ")
    (base / "current.json").write_text(
        json.dumps({"version": version, "exe": str(versions / version / "StudyCheck.exe"), "previous": {"version": previous}, "fail_count": 0}),
        encoding="utf-8",
    )


def test_two_start_failures_trigger_rollback_and_report(tmp_path: Path, monkeypatch) -> None:
    from update import version_manager

    base = tmp_path / "app"
    _write_current(base, "0.13.0", "0.12.1")
    reported: list[dict] = []

    def fake_report(**kwargs):
        reported.append(kwargs)
        return {"dedup_key": "x"}

    monkeypatch.setattr(
        "services.user_data_snapshot.report_rollback_error", fake_report
    )

    first = version_manager.record_start_result(base, ok=False, message="crash on boot")
    assert first["action"] == "retry"
    second = version_manager.record_start_result(base, ok=False, message="crash on boot")
    assert second["action"] == "rollback"
    assert second["to"] == "0.12.1"
    # 第 2 次启动失败 → 自动回退 + 上报一条错误事件
    assert len(reported) == 1
    assert reported[0]["from_version"] == "0.13.0"
    assert reported[0]["to_version"] == "0.12.1"
    assert version_manager.read_current(base)["version"] == "0.12.1"


def test_inline_rollback_reports_through_real_sink(tmp_path: Path, monkeypatch) -> None:
    """SC-08-2（0.12.1 内联回滚补上报）：内联回滚走真实上报链，不用 mock。

    v0.12.1 tag 的 record_start_result 内联回滚根本不调上报；HEAD 已接线。
    本测试直接断言 telemetry_pending.json 里出现 kind=auto_rollback 的事件，
    锁住这条真实链路（mock 版见上一个测试）。
    """
    from update import version_manager

    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "1")
    sink = snap._load_sink()
    user_data_dir = tmp_path / "user_data"
    (user_data_dir / "data").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sink, "_data_dir", lambda: user_data_dir / "data")

    base = tmp_path / "app"
    _write_current(base, "0.13.0", "0.12.1")

    first = version_manager.record_start_result(base, ok=False, message="crash on boot")
    assert first["action"] == "retry"
    second = version_manager.record_start_result(base, ok=False, message="crash on boot")
    assert second["action"] == "rollback"
    assert second["to"] == "0.12.1"

    pending = json.loads(
        (user_data_dir / "data" / sink.PENDING_FILENAME).read_text(encoding="utf-8")
    )
    assert len(pending) == 1
    assert pending[0]["event_type"] == "log"
    assert pending[0]["payload"]["kind"] == "auto_rollback"
    assert pending[0]["payload"]["from_version"] == "0.13.0"
    assert pending[0]["payload"]["to_version"] == "0.12.1"


def test_startup_plan_rollback_reports_through_real_sink(tmp_path: Path, monkeypatch) -> None:
    """SC-08-2（startup_plan 回滚上报）：fail_count 到上限时走真实上报链。

    与 Gate 4 R3 同一条路径（第 3 次启动由 startup_plan 触发回退）：事件必须
    落进真实队列文件，且 launcher.log 里留一行 reported 记录。
    """
    from update import version_manager

    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "1")
    sink = snap._load_sink()
    user_data_dir = tmp_path / "user_data"
    (user_data_dir / "data").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sink, "_data_dir", lambda: user_data_dir / "data")

    base = tmp_path / "app"
    _write_current(base, "0.13.0", "0.12.1")
    current = json.loads((base / "current.json").read_text(encoding="utf-8"))
    current["fail_count"] = 2
    (base / "current.json").write_text(json.dumps(current), encoding="utf-8")

    plan = version_manager.startup_plan(
        base, base / "versions" / "0.13.0" / "StudyCheck.exe"
    )
    assert plan["action"] == "rollback"
    assert plan["version"] == "0.12.1"

    pending = json.loads(
        (user_data_dir / "data" / sink.PENDING_FILENAME).read_text(encoding="utf-8")
    )
    assert len(pending) == 1
    assert pending[0]["payload"]["kind"] == "auto_rollback"
    launcher_log = (base / "logs" / "launcher.log").read_text(encoding="utf-8")
    assert "rollback notify reported: 0.13.0 -> 0.12.1" in launcher_log


def test_rollback_notifies_before_renaming_bad_version(tmp_path: Path, monkeypatch) -> None:
    """SC-08-2（根因锁定）：上报必须发生在 rollback() 改名之前。

    rollback() 会把运行中 exe 所在的版本目录改名成 .bad；PyInstaller onefile
    的 bootloader 在 exe 被挪走后，下一次从 PYZ 懒加载新模块就会直接杀掉
    进程（Gate 4 R3 / 2026-12-01 repro7 实证：parent.err "appears to have
    been moved or deleted"）。所以 _notify_rollback 必须先于 rollback() 被
    调用——本测试用调用顺序锁住这一点。
    """
    from update import version_manager

    base = tmp_path / "app"
    _write_current(base, "0.13.0", "0.12.1")
    order: list[str] = []
    real_rollback = version_manager.rollback
    real_notify = version_manager._notify_rollback

    def spy_rollback(b):
        order.append("rollback")
        return real_rollback(b)

    def spy_notify(b, **kwargs):
        order.append("notify")
        return real_notify(b, **kwargs)

    monkeypatch.setattr(version_manager, "rollback", spy_rollback)
    monkeypatch.setattr(version_manager, "_notify_rollback", spy_notify)
    monkeypatch.setattr(
        "services.user_data_snapshot.report_rollback_error",
        lambda **kwargs: {"dedup_key": "x"},
    )

    version_manager.record_start_result(base, ok=False, message="crash")
    result = version_manager.record_start_result(base, ok=False, message="crash")
    assert result["action"] == "rollback"
    assert order == ["notify", "rollback"]


def test_startup_plan_notifies_before_renaming_bad_version(tmp_path: Path, monkeypatch) -> None:
    """同上，startup_plan 的回滚分支也必须先上报、再改名。"""
    from update import version_manager

    base = tmp_path / "app"
    _write_current(base, "0.13.0", "0.12.1")
    current = json.loads((base / "current.json").read_text(encoding="utf-8"))
    current["fail_count"] = 2
    (base / "current.json").write_text(json.dumps(current), encoding="utf-8")
    order: list[str] = []
    real_rollback = version_manager.rollback
    real_notify = version_manager._notify_rollback

    def spy_rollback(b):
        order.append("rollback")
        return real_rollback(b)

    def spy_notify(b, **kwargs):
        order.append("notify")
        return real_notify(b, **kwargs)

    monkeypatch.setattr(version_manager, "rollback", spy_rollback)
    monkeypatch.setattr(version_manager, "_notify_rollback", spy_notify)
    monkeypatch.setattr(
        "services.user_data_snapshot.report_rollback_error",
        lambda **kwargs: {"dedup_key": "x"},
    )

    plan = version_manager.startup_plan(
        base, base / "versions" / "0.13.0" / "StudyCheck.exe"
    )
    assert plan["action"] == "rollback"
    assert order == ["notify", "rollback"]


def test_rollback_report_failure_never_breaks_rollback(tmp_path: Path, monkeypatch) -> None:
    from update import version_manager

    base = tmp_path / "app"
    _write_current(base, "0.13.0", "0.12.1")

    def exploding_report(**kwargs):
        raise RuntimeError("telemetry down")

    monkeypatch.setattr(
        "services.user_data_snapshot.report_rollback_error", exploding_report
    )
    result = version_manager.record_start_result(base, ok=False, message="crash")
    assert result["action"] == "retry"
    result = version_manager.record_start_result(base, ok=False, message="crash")
    # 上报炸了也不能影响回退本身
    assert result["action"] == "rollback"
    assert version_manager.read_current(base)["version"] == "0.12.1"
