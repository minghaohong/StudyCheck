"""SC-08：升级前 user_data 快照与恢复（不含视频大文件）。

对应验收（plans/SC-08-verify.md #1/#3/#4、PDF_COVERAGE SC-08-1/3/4）：

- 升级（热更新预置、安装包覆盖）前，把 ``user_data`` 里的**小文件数据**
  打成一份可读快照，落在 ``<user_data>/backups/``，失败自动回退后可据此恢复。
- **排除规则**（写死在代码里，测试锁住）：
    - 整个目录排除：``downloads``（下载的视频/课件，体积大且可重新下载）、
      ``logs``、``runtime``（进程运行时垃圾）、``backups``（快照自身，防递归）、
      ``__pycache__``；
    - 按扩展名排除视频/大媒体：``.mp4 .mkv .avi .mov .flv .wmv .webm .m4v .ts .mpg .mpeg``；
    - 单文件超过 ``MAX_FILE_BYTES``（默认 64 MB）的小数据文件也不进快照
      （比如误放进 data 的大附件），在 manifest 里记为 skipped。
  学习进度（data/）、作答记录（reports/）、配置（config/）、导入的任务 md
  （imports/）都进快照——这些才是回退后必须原样恢复的东西。
- **manifest**：记录每个文件的相对路径、大小、sha256、快照时间。恢复时逐项
  对比哈希，作为「升级前后数据一致」的证据。
- **磁盘空间检查**：快照前查目标盘剩余空间，不够就跳过快照、记 warning、
  返回 ``skipped_low_disk``——绝不阻塞升级流程。
- **只覆盖、不删除**：恢复只写快照里登记的文件；期间新产生的大文件
  （视频等未跟踪文件）一律不动，绝不 ``rmtree`` 用户根目录。
- **错误上报**：回退触发处的错误事件经 :func:`report_rollback_error` 走
  ``services.telemetry_sink`` 的安全接口；遥测被禁用（``STUDYCHECK_TELEMETRY_ENABLED=0``）
  或任何异常时静默返回 None——零采集、零请求、绝不影响启动。

本模块不碰网络、不碰 GUI，所有路径可注入；测试只用临时目录，不写真实 user_data。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_KEEP",
    "MANIFEST_NAME",
    "MIN_FREE_MARGIN_BYTES",
    "SNAPSHOT_PREFIX",
    "create_snapshot",
    "prune_old_snapshots",
    "report_rollback_error",
    "restore_snapshot",
    "snapshot_dir_for",
]

SNAPSHOT_PREFIX = "user_data_snapshot_"
MANIFEST_NAME = "manifest.json"
DEFAULT_KEEP = 3
# 空间余量：估计快照体积之外再要求的剩余空间下限，防止打快照把盘打满。
MIN_FREE_MARGIN_BYTES = 50 * 1024 * 1024
# 单文件上限：超过它的小数据文件不进快照（视频等大文件由目录/扩展名规则拦）。
MAX_FILE_BYTES = 64 * 1024 * 1024

# 整目录排除：下载内容（视频为主）、日志、运行时、快照自身、缓存。
EXCLUDED_DIR_NAMES = frozenset({"downloads", "logs", "runtime", "backups", "__pycache__"})

# 视频与大媒体扩展名：一律不进快照（体积大、可由 downloads 清单重新定位）。
EXCLUDED_SUFFIXES = frozenset(
    {".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg"}
)

_SNAPSHOT_NAME_RE = re.compile(r"^" + SNAPSHOT_PREFIX + r"\d{8}-\d{6}$")


def _now() -> float:
    return time.time()


def _stamp(moment: float) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(moment))


def _is_excluded(relative: Path, *, is_dir: bool = False) -> bool:
    """排除判定。``relative`` 是相对 user_data 根的路径。"""
    parts = [part.lower() for part in relative.parts]
    # 文件：任意一段路径组件（含文件名）命中排除目录名即排除；
    # 目录：组件里出现排除目录名即排除（walk 剪枝已拦，这里兜底）。
    if any(part in EXCLUDED_DIR_NAMES for part in parts):
        return True
    if not is_dir and relative.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    return False


def _sha256(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def backups_dir_for(user_data_dir: Path | str) -> Path:
    return Path(user_data_dir) / "backups"


def snapshot_dir_for(user_data_dir: Path | str, moment: float | None = None) -> Path:
    """本次快照的目标目录：``<user_data>/backups/user_data_snapshot_<时间戳>``。"""
    stamp = _stamp(_now() if moment is None else float(moment))
    return backups_dir_for(user_data_dir) / (SNAPSHOT_PREFIX + stamp)


def _iter_candidate_files(user_data_dir: Path) -> list[Path]:
    candidates: list[Path] = []
    for root, dirs, names in os.walk(user_data_dir):
        root_path = Path(root)
        # 剪枝：被排除的目录整棵跳过，不进去枚举（视频目录可能几万个文件）。
        dirs[:] = [d for d in dirs if d.lower() not in EXCLUDED_DIR_NAMES]
        for name in names:
            candidates.append(root_path / name)
    return sorted(candidates)


def check_disk_space(target_dir: Path | str, required_bytes: int) -> tuple[bool, int]:
    """目标盘剩余空间够不够。返回 ``(够不够, 实际剩余字节数)``。"""
    probe = Path(target_dir)
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            break
        probe = parent
    try:
        free = shutil.disk_usage(str(probe)).free
    except OSError:
        return False, 0
    return free >= required_bytes, int(free)


def create_snapshot(
    user_data_dir: Path | str,
    *,
    backups_dir: Path | str | None = None,
    keep: int = DEFAULT_KEEP,
    min_free_margin_bytes: int = MIN_FREE_MARGIN_BYTES,
    now: float | None = None,
) -> dict[str, Any]:
    """给 user_data 打一份快照。任何失败都收敛成状态返回，绝不抛异常阻塞升级。

    返回::

        {"status": "created"|"skipped_low_disk"|"skipped_empty"|"failed",
         "path": 快照目录, "file_count": n, "total_bytes": n,
         "manifest": {...}|None, "reason": str, "pruned": [旧快照名]}
    """
    source = Path(user_data_dir)
    moment = _now() if now is None else float(now)
    result: dict[str, Any] = {
        "status": "failed",
        "path": "",
        "file_count": 0,
        "total_bytes": 0,
        "manifest": None,
        "reason": "",
        "pruned": [],
    }
    try:
        if not source.is_dir():
            result["reason"] = "user_data 目录不存在"
            return result

        included: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        for path in _iter_candidate_files(source):
            relative = path.relative_to(source)
            try:
                size = path.stat().st_size
            except OSError as exc:
                skipped.append({"path": relative.as_posix(), "reason": f"stat_failed: {exc}"})
                continue
            if _is_excluded(relative):
                continue
            if size > MAX_FILE_BYTES:
                skipped.append({"path": relative.as_posix(), "reason": "file_too_large"})
                continue
            included.append({"path": relative.as_posix(), "size": size})

        total = sum(int(item["size"]) for item in included)
        if not included:
            result["status"] = "skipped_empty"
            result["reason"] = "没有可快照的数据文件"
            return result

        target_backups = Path(backups_dir) if backups_dir else backups_dir_for(source)
        required = total + max(0, int(min_free_margin_bytes))
        enough, free = check_disk_space(target_backups, required)
        if not enough:
            # SC-08-4：空间不足 → 跳过快照、记 warning、不阻塞升级。
            logger.warning(
                "user_data 快照跳过：磁盘剩余 %d 字节，快照需要约 %d 字节（user_data=%s）",
                free,
                required,
                source,
            )
            result["status"] = "skipped_low_disk"
            result["reason"] = f"磁盘剩余空间不足（free={free}, required={required}）"
            return result

        target = target_backups / (SNAPSHOT_PREFIX + _stamp(moment))
        if target.exists():  # 同一秒重复调用：追加秒内序号，不覆盖旧快照
            index = 1
            while (target_backups / (SNAPSHOT_PREFIX + _stamp(moment) + f"-{index}")).exists():
                index += 1
            target = target_backups / (SNAPSHOT_PREFIX + _stamp(moment) + f"-{index}")
        (target / "files").mkdir(parents=True, exist_ok=True)

        manifest_files: list[dict[str, Any]] = []
        for item in included:
            src = source / item["path"]
            dst = target / "files" / item["path"]
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(dst))
            except OSError as exc:
                skipped.append({"path": item["path"], "reason": f"copy_failed: {exc}"})
                continue
            digest = _sha256(dst)
            if digest is None:
                skipped.append({"path": item["path"], "reason": "hash_failed"})
                continue
            manifest_files.append({"path": item["path"], "size": item["size"], "sha256": digest})

        manifest = {
            "schema": 1,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(moment)),
            "created_ts": moment,
            "source_dir": str(source),
            "file_count": len(manifest_files),
            "total_bytes": sum(int(x["size"]) for x in manifest_files),
            "files": manifest_files,
            "skipped": skipped,
        }
        (target / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        pruned = prune_old_snapshots(target_backups, keep=max(1, int(keep)))
        result.update(
            {
                "status": "created",
                "path": str(target),
                "file_count": len(manifest_files),
                "total_bytes": manifest["total_bytes"],
                "manifest": manifest,
                "pruned": pruned,
            }
        )
        return result
    except Exception as exc:  # noqa: BLE001 - 快照失败绝不能挡住升级
        logger.warning("user_data 快照失败（不影响升级继续）：%s", exc)
        result["status"] = "failed"
        result["reason"] = f"{type(exc).__name__}: {exc}"
        return result


def prune_old_snapshots(backups_dir: Path | str, *, keep: int = DEFAULT_KEEP) -> list[str]:
    """按时间保留最近 ``keep`` 份快照，其余删除。

    **白名单约束**：只删 ``backups_dir`` 直属、且目录名严格匹配
    ``user_data_snapshot_YYYYMMDD-HHMMSS`` 的条目；其余任何路径一概不碰。
    绝不对 user_data 根或其他目录调 ``rmtree``。
    """
    root = Path(backups_dir)
    if not root.is_dir() or keep <= 0:
        return []
    try:
        entries = [p for p in root.iterdir() if p.is_dir() and _SNAPSHOT_NAME_RE.match(p.name)]
    except OSError:
        return []
    entries.sort(key=lambda p: p.name)
    removed = []
    for stale in entries[:-keep] if len(entries) > keep else []:
        shutil.rmtree(str(stale), ignore_errors=True)
        removed.append(stale.name)
    return removed


def list_snapshots(backups_dir: Path | str) -> list[Path]:
    """列出有效快照目录（按名字=时间升序）。"""
    root = Path(backups_dir)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and _SNAPSHOT_NAME_RE.match(p.name))


def restore_snapshot(
    snapshot_path: Path | str,
    target_user_data_dir: Path | str,
) -> dict[str, Any]:
    """从快照恢复到目标 user_data。

    - 只写快照 manifest 里登记的文件（快照目录里 ``files/`` 下的内容）；
    - 不删除目标目录里任何未跟踪文件（升级期间新下的视频等大文件原样保留）；
    - 返回恢复前后哈希对比，作为「升级前后数据一致」的证据。
    """
    snapshot = Path(snapshot_path)
    target = Path(target_user_data_dir)
    result: dict[str, Any] = {
        "status": "failed",
        "restored": [],
        "skipped": [],
        "hashes_before": {},
        "hashes_after": {},
        "matched_snapshot": False,
        "reason": "",
    }
    try:
        manifest_path = snapshot / MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest.get("files") or []
        if not isinstance(entries, list):
            result["reason"] = "manifest 格式不合法"
            return result

        before: dict[str, str] = {}
        after: dict[str, str] = {}
        restored: list[str] = []
        skipped: list[dict[str, str]] = []
        for entry in entries:
            relative = str(entry.get("path") or "")
            expect = str(entry.get("sha256") or "")
            if not relative or not expect:
                skipped.append({"path": relative, "reason": "bad_entry"})
                continue
            src = snapshot / "files" / relative
            dst = target / relative
            # 防路径穿越：拼出来的目标必须仍在 user_data 树内。
            try:
                dst.resolve(strict=False).relative_to(target.resolve(strict=False))
            except ValueError:
                skipped.append({"path": relative, "reason": "path_escape"})
                continue
            snapshot_digest = _sha256(src)
            if snapshot_digest is None or snapshot_digest != expect:
                # 快照本身损坏（拷贝到一半断电等）：不把坏文件写进 user_data。
                skipped.append({"path": relative, "reason": "snapshot_file_corrupt"})
                continue
            existing = _sha256(dst)
            if existing is not None:
                before[relative] = existing
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(dst))
            except OSError as exc:
                skipped.append({"path": relative, "reason": f"restore_failed: {exc}"})
                continue
            new_digest = _sha256(dst)
            if new_digest is None:
                skipped.append({"path": relative, "reason": "verify_failed"})
                continue
            after[relative] = new_digest
            restored.append(relative)

        matched = bool(after) and all(after.get(str(e.get("path"))) == str(e.get("sha256")) for e in entries)
        result.update(
            {
                "status": "restored" if matched else "partial",
                "restored": restored,
                "skipped": skipped,
                "hashes_before": before,
                "hashes_after": after,
                "matched_snapshot": matched,
            }
        )
        return result
    except Exception as exc:  # noqa: BLE001
        result["reason"] = f"{type(exc).__name__}: {exc}"
        return result


# --------------------------------------------------------------------------- #
# 回退错误上报（SC-08-2 的"上报一条错误事件"）
# --------------------------------------------------------------------------- #

_SINK: Any = None
_SINK_LOADED = False


def _load_sink() -> Any:
    """懒加载 telemetry sink；导入失败返回 None（独立脚本/打包场景不许炸）。"""
    global _SINK, _SINK_LOADED
    if not _SINK_LOADED:
        _SINK_LOADED = True
        try:
            from services import telemetry_sink as _module
        except Exception:
            try:
                import telemetry_sink as _module  # type: ignore
            except Exception:
                _module = None  # type: ignore
        _SINK = _module
    return _SINK


def report_rollback_error(
    *,
    source: str,
    detail: str,
    from_version: str = "",
    to_version: str = "",
) -> dict[str, Any] | None:
    """回退触发处上报一条错误事件；禁用/异常时静默返回 None，零请求。

    - 遥测关闭（环境变量或 ``set_enabled(False)``）→ sink 直接返回 None，
      不采集、不落盘、不发请求；
    - sink 异常 → 本函数吞掉，绝不影响回退与启动流程。
    ``dedup_key`` 按天 + 版本对去重，避免连启失败刷屏。
    """
    try:
        sink = _load_sink()
        if sink is None or not sink.is_enabled():
            return None
        day = time.strftime("%Y%m%d")
        dedup = f"rollback-{source}-{from_version}-{to_version}-{day}"
        return sink.report_event(
            "log",
            {
                "kind": "auto_rollback",
                "level": "error",
                "source": str(source)[:100],
                "from_version": str(from_version)[:50],
                "to_version": str(to_version)[:50],
                "detail": sink.redact(str(detail))[:500],
            },
            dedup_key=dedup,
        )
    except Exception:
        return None
