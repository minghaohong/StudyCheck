"""客户端热更新的版本管理（多版本并存 + 原子指针 + 自检 + 回滚）。

设计目标（对应《StudyCheck 热更新系统设计方案 v1.0》的 G2–G5）：

- **G2 切换瞬时**：激活只做一件事——把 ``current.json`` 原子替换掉，
  ``os.replace`` 在同一分区是原子操作，断电只会得到「旧指针」或「新指针」。
- **G3 免管理员**：默认装在 ``%LOCALAPPDATA%\\StudyCheck``，不写 Program Files。
- **G4 失败自动回滚**：新版本连续 2 次启动自检失败 → 指针指回 previous，
  坏版本目录改名 ``<ver>.bad`` 防止再次误激活。
- **G5 数据零丢失**：``user_data`` 在版本目录之外（``<base>/user_data``），
  换版本、回滚都不碰。

目录布局::

    %LOCALAPPDATA%\\StudyCheck\\
    ├─ versions\\
    │   ├─ 0.7.3\\StudyCheck.exe        # 只读版本目录，运行中不改动
    │   └─ 0.7.4.bad\\                  # 自检失败的坏版本，永不激活
    ├─ current.json                     # 指针：当前该启动哪个版本
    ├─ pending.json                     # 已下载并通过自检、待激活的版本
    ├─ user_data\\                       # 学生数据，与版本无关
    └─ updates\\staging\\                 # 下载缓存

本模块**不碰网络、不碰 GUI**，所有路径都可通过 ``base`` 参数注入，
因此在 Linux 上也跑得起来（测试直接用 tmp_path）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BASE_ENV = "STUDYCHECK_APP_BASE"
HANDOFF_ENV = "STUDYCHECK_HANDOFF"
MAX_START_FAILURES = 2
KEEP_VERSIONS = 3

CURRENT_FILE = "current.json"
PENDING_FILE = "pending.json"
START_MARKER_FILE = "start_marker.json"
START_TOKEN_ENV = "STUDYCHECK_START_TOKEN"
LAST_GOOD_FILE = "last_good.json"
FAILED_FILE = "failed.json"
SNAPSHOTS_DIRNAME = "snapshots"
VERSIONS_DIRNAME = "versions"
USER_DATA_DIRNAME = "user_data"
STAGING_DIRNAME = "updates/staging"
LOGS_DIRNAME = "logs"
BAD_SUFFIX = ".bad"


class VersionManagerError(Exception):
    """版本管理基础错误。"""


class InvalidVersionError(VersionManagerError):
    """版本号不合法（可能含路径穿越或控制字符）。"""


class VersionNotFoundError(VersionManagerError):
    """指定版本目录不存在。"""


class NothingToRollbackError(VersionManagerError):
    """没有可回滚的上一个版本。"""


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def safe_version(version: str) -> str:
    """校验版本号，杜绝 ``../../`` 之类的路径穿越。

    只允许数字、点、连字符、下划线，且不能以点开头（避免 ``.`` / ``..``）。
    """
    text = str(version or "").strip()
    if not text or text in {".", ".."} or text.startswith("."):
        raise InvalidVersionError(version)
    # 允许字母是为了 1.0.0-rc1 这类预发布号；斜杠、反斜杠、空格一律拒绝，
    # 所以拼出来的路径不会跳出 versions 目录。
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._+-")
    if not all(ch in allowed for ch in text):
        raise InvalidVersionError(version)
    return text


def version_tuple(version: str) -> tuple:
    """把 ``0.7.4`` 变成可比较的元组 ``(0, 7, 4, 1, 0)``，非数字段按 0 处理。

    SC-15 通道感知排序：尾部两段是 (是否正式版, dev 号)。
    正式版 ``0.13.0`` -> (0, 13, 0, 1, 0)；开发者版 ``0.13.0-dev.2`` ->
    (0, 13, 0, 0, 2)。同基线时正式版永远大于开发者版（dev 是未发布的
    预览），dev 号越大越新；不同基线时基线说了算。旧的三段比较
    （如 >= (0, 9, 21)）不受影响，因为前三段不变。
    """
    # 注意顺序：先拆 -dev.N 后缀，再去掉 leading "v"——因为 "dev" 里就有个 v，
    # 先 replace("v", "") 会把 "-dev." 变成 "-de."，后缀就再也认不出来了。
    text = str(version or "")
    stable, dev = 1, 0
    head, sep, tail = text.rpartition("-dev.")
    if sep and tail.isdigit():
        stable, dev = 0, int(tail)
        text = head
    parts = []
    for chunk in text.replace("v", "").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    parts = parts or [0]
    return tuple(parts) + (stable, dev)


def is_newer(candidate: str, current: str) -> bool:
    return version_tuple(candidate) > version_tuple(current)


def default_base_dir() -> Path:
    """默认安装根目录。

    优先读环境变量（测试与便携模式），否则用 ``%LOCALAPPDATA%``。
    """
    override = os.environ.get(BASE_ENV, "").strip()
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "StudyCheck"
    return Path.home() / ".studycheck"


@dataclass
class Layout:
    base: Path
    versions_dir: Path
    current_json: Path
    pending_json: Path
    user_data_dir: Path
    staging_dir: Path
    logs_dir: Path
    created: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, str]:
        return {
            "base": str(self.base),
            "versions_dir": str(self.versions_dir),
            "current_json": str(self.current_json),
            "pending_json": str(self.pending_json),
            "user_data_dir": str(self.user_data_dir),
            "staging_dir": str(self.staging_dir),
            "logs_dir": str(self.logs_dir),
        }


def ensure_layout(base: Path | str) -> Layout:
    """创建（若缺失）并返回目录布局。只会建目录，不会动已有内容。"""
    root = Path(base)
    layout = Layout(
        base=root,
        versions_dir=root / VERSIONS_DIRNAME,
        current_json=root / CURRENT_FILE,
        pending_json=root / PENDING_FILE,
        user_data_dir=root / USER_DATA_DIRNAME,
        staging_dir=root / STAGING_DIRNAME,
        logs_dir=root / LOGS_DIRNAME,
    )
    for name in ("versions_dir", "user_data_dir", "staging_dir", "logs_dir"):
        path = getattr(layout, name)
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
            layout.created.append(name)
    return layout


def read_json(path: Path | str) -> dict[str, Any]:
    """读 JSON；文件缺失或内容损坏都返回空字典，不抛异常。

    指针文件坏了必须能自愈——否则一次断电就让客户端永远启动不了。
    """
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def atomic_write_json(path: Path | str, payload: dict[str, Any]) -> None:
    """原子写 JSON：先写 ``.tmp`` + fsync，再 ``os.replace`` 覆盖。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)


def version_dir(base: Path | str, version: str) -> Path:
    return Path(base) / VERSIONS_DIRNAME / safe_version(version)


def list_versions(base: Path | str) -> list[dict[str, Any]]:
    """列出已安装版本（含坏版本），按版本号升序。"""
    root = Path(base) / VERSIONS_DIRNAME
    if not root.exists():
        return []
    items = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        name = entry.name
        bad = name.endswith(BAD_SUFFIX)
        version = name[: -len(BAD_SUFFIX)] if bad else name
        items.append(
            {
                "version": version,
                "dir_name": name,
                "path": str(entry),
                "bad": bad,
                "order": version_tuple(version),
                "exe": str(_find_exe(entry) or ""),
            }
        )
    return sorted(items, key=lambda item: item["order"])


def _find_exe(directory: Path) -> Path | None:
    """在版本目录里找可执行入口。

    优先 ``system/StudyCheck.exe``（现有安装结构），其次任意 ``*.exe``，
    再退回目录根下的同名文件。找不到就返回 None（该版本不可用）。
    """
    for relative in ("system/StudyCheck.exe", "StudyCheck.exe", "StudyCheck"):
        candidate = directory / relative
        if candidate.exists():
            return candidate
    for candidate in sorted(directory.rglob("*.exe")):
        return candidate
    return None


def register_version(base: Path | str, version: str, source: Path | str) -> dict[str, Any]:
    """把一个已解压好的版本目录登记到 ``versions/<version>``。

    先放到 ``versions/<version>.staging`` 再改名，避免半解开的目录被激活。

    **绝不覆盖正在使用的版本目录。** 同名版本重新下载时，如果它就是
    ``current`` 或 ``previous``（回滚目标），原地 ``rmtree`` + 改名会把
    学生正在跑的程序文件抽走，表现就是「更新到一半软件打不开了」。
    这种情况直接拒绝，让上层提示「请退出软件后再更新」。
    """
    safe = safe_version(version)
    root = Path(base)
    target = version_dir(root, safe)
    staging = root / VERSIONS_DIRNAME / (safe + ".staging")

    current = read_current(root)
    current_path = root / CURRENT_FILE
    # current.json 存在却读不出内容，说明指针损坏：此时无法确认哪些版本正在使用，
    # 若还照常 rmtree 已存在的 target，可能把学生正在跑的版本目录删掉。
    # 保守做法：指针损坏时不覆盖任何已存在目录（9.21：不确定就拒绝）。
    pointer_corrupt = current_path.exists() and not current
    in_use = {str(current.get("version") or "")}
    previous = current.get("previous") if isinstance(current.get("previous"), dict) else {}
    in_use.add(str(previous.get("version") or ""))
    in_use.discard("")
    if pointer_corrupt and target.exists():
        raise VersionManagerError(
            "当前版本指针（current.json）已损坏，无法确认哪些版本正在使用，已拒绝覆盖已存在的版本目录。"
            "请重启软件后重试；若仍失败，请联系老师。"
        )
    if safe in in_use and target.exists():
        raise VersionManagerError(
            f"版本 {safe} 正在使用（或作为回滚目标），不能原地覆盖。请退出软件后重试。"
        )

    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(str(source), str(staging))
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    os.replace(str(staging), str(target))
    return {
        "version": safe,
        "path": str(target),
        "exe": str(_find_exe(target) or ""),
        "ready": _find_exe(target) is not None,
    }


def write_pending(base: Path | str, version: str, *, ok: bool, message: str = "") -> dict[str, Any]:
    """记录「待激活版本 + 自检结果」。只有 ok=True 才会在启动时被激活。"""
    safe = safe_version(version)
    payload = {
        "version": safe,
        "ok": bool(ok),
        "message": str(message or ""),
        "verified_at": _now_iso(),
        "path": str(version_dir(base, safe)),
    }
    atomic_write_json(Path(base) / PENDING_FILE, payload)
    return payload


def read_pending(base: Path | str) -> dict[str, Any]:
    return read_json(Path(base) / PENDING_FILE)


def clear_pending(base: Path | str) -> None:
    try:
        (Path(base) / PENDING_FILE).unlink()
    except OSError:
        pass


def read_current(base: Path | str) -> dict[str, Any]:
    return read_json(Path(base) / CURRENT_FILE)


def activate(base: Path | str, version: str, *, exe_path: str = "") -> dict[str, Any]:
    """把指针切到指定版本。原子写，并把旧版本记进 previous 供回滚。

    切换前必须确认目标里有可执行文件：把指针指向一个只有半份文件的目录，
    等于让下次启动直接失败。目录缺 exe 时报错并由调用方保持原指针。
    """
    safe = safe_version(version)
    directory = version_dir(base, safe)
    if not directory.exists():
        raise VersionNotFoundError(safe)
    exe = str(exe_path or _find_exe(directory) or "")
    if not exe or not Path(exe).exists():
        raise InvalidVersionError(f"版本 {safe} 里没有可执行的 StudyCheck.exe，拒绝切换。")
    current = read_current(base)
    # 重新激活同一版本时保留原 previous，否则会把回滚目标抹掉
    # （例如 pending 激活后又触发一次 activate，previous 变空就再也回滚不了）。
    previous = current.get("previous") if isinstance(current.get("previous"), dict) else {}
    if current.get("version") and current.get("version") != safe:
        previous = {
            "version": str(current.get("version")),
            "path": str(current.get("path") or ""),
        }
        # 指针马上要离开旧版本：先把旧版本树快照下来，回滚时靠它校验/恢复。
        _snapshot_previous(base, previous)
    payload = {
        "version": safe,
        "path": str(directory),
        "exe": exe,
        "activated_at": _now_iso(),
        "previous": previous,
        "fail_count": 0,
    }
    atomic_write_json(Path(base) / CURRENT_FILE, payload)
    return payload


def mark_bad(base: Path | str, version: str) -> str:
    """把坏版本目录改名 ``<version>.bad``，防止再次被选中。"""
    safe = safe_version(version)
    directory = version_dir(base, safe)
    if not directory.exists():
        return ""
    target = directory.with_name(directory.name + BAD_SUFFIX)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    try:
        os.replace(str(directory), str(target))
    except OSError:
        return ""
    return str(target)


def _hash_file(path: Path) -> str:
    """sha256 of a file (streamed, so big version trees do not load fully)."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_manifest_path(base: Path | str, version: str) -> Path:
    return Path(base) / SNAPSHOTS_DIRNAME / (safe_version(version) + ".manifest.json")


def _snapshot_tree_path(base: Path | str, version: str) -> Path:
    return Path(base) / SNAPSHOTS_DIRNAME / safe_version(version)


def _snapshot_previous(base: Path | str, previous: dict[str, Any]) -> dict[str, Any] | None:
    """Snapshot the previous version's tree before the pointer moves away.

    The manifest records sha256 per file. Version-directory trees are
    immutable by design, so only the manifest is kept; an installed tree
    (path outside ``versions/``) is mutable, so its files are copied too —
    rollback restores them from the copy. Any failure here is swallowed:
    snapshotting must never break activation; rollback then falls back to
    the legacy checks (directory + exe exist).
    """
    version = str(previous.get("version") or "").strip()
    source = Path(str(previous.get("path") or ""))
    if not version or not source.is_dir():
        return None
    try:
        files: dict[str, str] = {}
        for path in sorted(source.rglob("*")):
            if path.is_file():
                files[path.relative_to(source).as_posix()] = _hash_file(path)
        manifest: dict[str, Any] = {
            "version": version,
            "source_path": str(source),
            "files": files,
            "at": _now_iso(),
            "copied": False,
        }
        try:
            in_versions = source.resolve() == version_dir(base, version).resolve()
        except OSError:
            in_versions = str(source) == str(version_dir(base, version))
        if not in_versions:
            target = _snapshot_tree_path(base, version)
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(str(source), str(target))
            manifest["copied"] = True
        atomic_write_json(_snapshot_manifest_path(base, version), manifest)
        return manifest
    except Exception:
        return None


def _verify_previous_tree(base: Path | str, version: str, live_dir: Path) -> None:
    """Raise VersionManagerError if the recorded previous tree is unusable.

    With a snapshot manifest, every recorded file must exist with a matching
    hash — a corrupted snapshot must not silently become the running version.
    Without a manifest (pointer predates snapshots), at least require an
    executable entry point.
    """
    manifest = read_json(_snapshot_manifest_path(base, version))
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict):
        if _find_exe(live_dir) is None:
            raise VersionManagerError(
                f"回滚目标版本 {version} 里没有可执行的 StudyCheck.exe，拒绝回滚。")
        return
    for rel, digest in files.items():
        path = live_dir / rel
        if not path.is_file():
            raise VersionManagerError(
                f"回滚目标版本 {version} 缺少文件：{rel}，拒绝回滚。")
        if _hash_file(path) != digest:
            raise VersionManagerError(
                f"回滚目标版本 {version} 的文件已损坏：{rel}，拒绝回滚。")


def _restore_previous_tree(base: Path | str, version: str, live_dir: Path) -> None:
    """Restore an installed-tree previous version from its snapshot copy.

    The installed tree is mutable (installers replace it), so rollback
    copies the snapshot files back and verifies the result. A missing or
    corrupted snapshot raises instead of switching the pointer.
    """
    manifest = read_json(_snapshot_manifest_path(base, version))
    files = manifest.get("files") if isinstance(manifest, dict) else None
    tree = _snapshot_tree_path(base, version)
    if not isinstance(files, dict) or not manifest.get("copied") or not tree.is_dir():
        raise VersionNotFoundError(version)
    for rel, digest in files.items():
        source = tree / rel
        if not source.is_file() or _hash_file(source) != digest:
            raise VersionManagerError(f"回滚快照已损坏：{rel}，拒绝回滚。")
        target = live_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(source), str(target))
    for rel, digest in files.items():
        if _hash_file(live_dir / rel) != digest:
            raise VersionManagerError(f"回滚恢复后校验失败：{rel}，拒绝回滚。")


def _read_failed(base: Path | str) -> dict[str, Any]:
    """Versions recorded as failed by a rollback ({version: {...}})."""
    data = read_json(Path(base) / FAILED_FILE)
    return data if isinstance(data, dict) else {}


def _record_failed(base: Path | str, version: str) -> None:
    """Record a rolled-back version as failed (best-effort, never raises)."""
    version = str(version or "").strip()
    if not version:
        return
    try:
        failed = _read_failed(base)
        failed[version] = {"at": _now_iso(), "reason": "rollback"}
        atomic_write_json(Path(base) / FAILED_FILE, failed)
    except Exception:
        pass


def rollback(base: Path | str) -> dict[str, Any]:
    """回滚到 ``current.json`` 里记录的 previous 版本，并把坏版本标记掉。"""
    current = read_current(base)
    previous = current.get("previous") or {}
    previous_version = str(previous.get("version") or "").strip()
    if not previous_version:
        raise NothingToRollbackError("current.json 没有记录上一个版本")
    prev_path_raw = str(previous.get("path") or "").strip()
    prev_path = Path(prev_path_raw) if prev_path_raw else None
    try:
        is_installed_tree = bool(prev_path) and prev_path.resolve() != version_dir(base, previous_version).resolve()
    except OSError:
        is_installed_tree = bool(prev_path) and str(prev_path) != str(version_dir(base, previous_version))
    if is_installed_tree:
        # previous 指向安装目录里的主程序（不在 versions/ 下）：安装目录
        # 会被安装包替换，所以从快照把文件恢复回来再切指针。
        assert prev_path is not None
        _restore_previous_tree(base, previous_version, prev_path)
        exe = str(previous.get("exe") or "") or str(_find_exe(prev_path) or "")
        path = str(prev_path)
    else:
        directory = version_dir(base, previous_version)
        if not directory.exists():
            raise VersionNotFoundError(previous_version)
        # 版本目录本应只读：先校验快照（缺失/损坏都拒绝回滚），再切指针，
        # 损坏的快照绝不能悄悄变成正在运行的版本。
        _verify_previous_tree(base, previous_version, directory)
        exe = str(_find_exe(directory) or "")
        path = str(directory)

    bad_version = str(current.get("version") or "").strip()
    if bad_version:
        mark_bad(base, bad_version)

    payload = {
        "version": previous_version,
        "path": path,
        "exe": exe,
        "activated_at": _now_iso(),
        "previous": {},
        "fail_count": 0,
        "rolled_back_from": bad_version,
    }
    atomic_write_json(Path(base) / CURRENT_FILE, payload)
    if bad_version:
        _record_failed(base, bad_version)
    return payload


def _rollback_target(base: Path | str) -> tuple[str, str] | None:
    """回滚目标 ``(from_version, to_version)``；无目标时返回 None。

    与 ``rollback()`` 的前置判定完全一致（有 previous 记录、目标目录存在），
    供上报先行时复用：上报必须发生在 ``rollback()`` 改名之前（见
    ``_notify_rollback`` 的说明），所以调用方要先拿到目标版本再上报。
    """
    current = read_current(base)
    previous = current.get("previous") or {}
    to_version = str(previous.get("version") or "").strip()
    if not to_version:
        return None
    if not version_dir(base, to_version).exists():
        return None
    return (str(current.get("version") or "").strip(), to_version)


def _append_launcher_log(base: Path | str, message: str) -> None:
    """往 ``<base>/logs/launcher.log`` 追记一行；任何失败都静默（绝不影响启动）。

    2026-12-01 SC-08-2：回退上报链原来全程静默吞异常，Gate 4 R3 回退成功但
    队列里没有 auto_rollback 事件、查不到任何原因。关键节点（上报成败）必须
    留痕，否则下次丢事件还是只能靠猜。
    """
    try:
        logs_dir = Path(base) / LOGS_DIRNAME
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with (logs_dir / "launcher.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
    except Exception:
        pass


def _notify_rollback(
    base: Path | str,
    *,
    from_version: str,
    to_version: str,
    reason: str,
) -> None:
    """SC-08-2：自动回退触发处上报一条错误事件（遥测禁用/异常时静默）。

    懒加载 ``services.user_data_snapshot.report_rollback_error``：本模块保持
    「不碰网络、不碰 GUI」的独立脚本可用性——services 导不进来就什么都不做。

    成败都写一行到 ``<base>/logs/launcher.log``（只追加、不阻塞、不抛错）：
    reported=事件已入队（带 dedup_key）、skipped=遥测关闭未上报、
    failed=上报过程抛错（带 traceback 末尾）。回退本身不受上报成败影响。

    调用顺序铁律：必须在 ``rollback()`` 之前调用。``rollback()`` 会把运行中
    exe 所在的版本目录改名成 ``.bad``；PyInstaller onefile 的 bootloader 在
    exe 被挪走后，下一次从 PYZ 懒加载新模块就会直接杀掉进程（Gate 4 R3 与
    2026-12-01 repro7 实证：parent.err ``appears to have been moved or
    deleted since this application was launched``），上报代码根本跑不到。
    先上报、再回滚，才能让事件真正入队。
    """
    outcome = "skipped"
    detail = ""
    try:
        from services import user_data_snapshot

        event = user_data_snapshot.report_rollback_error(
            source=str(reason)[:100],
            detail=f"auto rollback at {base}",
            from_version=str(from_version),
            to_version=str(to_version),
        )
        if event is not None:
            outcome = "reported"
            detail = str((event or {}).get("dedup_key") or "")
    except Exception:
        outcome = "failed"
        detail = traceback.format_exc(limit=5).replace("\n", " | ")
    _append_launcher_log(
        base,
        f"rollback notify {outcome}: {from_version} -> {to_version} "
        f"reason={reason} {detail}".rstrip(),
    )


def record_start_result(base: Path | str, *, ok: bool, message: str = "") -> dict[str, Any]:
    """记录一次启动自检结果。

    - 成功：清 ``fail_count``；若本次是刚激活的 pending 版本，清掉 pending。
    - 失败：``fail_count + 1``；达到 ``MAX_START_FAILURES`` 自动回滚。
    """
    current = read_current(base)
    if not current.get("version"):
        return {"action": "noop", "reason": "no_current_version"}
    if ok:
        current["fail_count"] = 0
        current["last_start_ok_at"] = _now_iso()
        atomic_write_json(Path(base) / CURRENT_FILE, current)
        pending = read_pending(base)
        if pending.get("version") == current.get("version"):
            clear_pending(base)
        return {"action": "continue", "version": current.get("version"), "fail_count": 0}

    fail_count = int(current.get("fail_count") or 0) + 1
    current["fail_count"] = fail_count
    current["last_start_error"] = str(message or "")
    current["last_start_error_at"] = _now_iso()
    atomic_write_json(Path(base) / CURRENT_FILE, current)
    if fail_count >= MAX_START_FAILURES:
        target = _rollback_target(base)
        if target is None:
            return {"action": "stay", "reason": "no_previous_version", "fail_count": fail_count}
        from_version, to_version = target
        # SC-08-2：先上报、再回滚（见 _notify_rollback 的调用顺序铁律）。
        # rollback() 改名 .bad 后，bootloader 会在下一次 PYZ 懒加载时杀进程，
        # 上报若放在回滚之后永远跑不到。
        _notify_rollback(
            base,
            from_version=from_version,
            to_version=to_version,
            reason="start_failed_twice",
        )
        try:
            rolled = rollback(base)
            return {
                "action": "rollback",
                "from": current.get("version"),
                "to": rolled.get("version"),
                "fail_count": fail_count,
            }
        except (NothingToRollbackError, VersionNotFoundError):
            return {"action": "stay", "reason": "no_previous_version", "fail_count": fail_count}
    return {
        "action": "retry",
        "version": current.get("version"),
        "fail_count": fail_count,
        "remaining": MAX_START_FAILURES - fail_count,
    }


def mark_start_begin(base: Path | str) -> dict[str, Any]:
    """启动前落下「正在启动」标记。

    光看 fail_count 分不清「上次没起来」和「压根没启动过」。这里用标记文件：
    启动前写、界面就绪后清。下次启动时标记还在 → 上次一定是失败了。
    """
    current = read_current(base)
    # 令牌来自监护方发的环境变量：就绪方凭它认领这次启动，令牌对不上
    # 的就绪信号一律视为过期标记，不予采信。
    payload = {
        "version": str(current.get("version") or ""),
        "token": os.environ.get(START_TOKEN_ENV, "").strip(),
        "at": _now_iso(),
    }
    atomic_write_json(Path(base) / START_MARKER_FILE, payload)
    return payload


def mark_start_ready(base: Path | str) -> dict[str, Any]:
    """界面已就绪：清标记 + 归零失败计数。

    标记带令牌时必须验令牌：环境变量里的令牌与标记里的不一致，说明这
    是上一次启动残留的过期标记——返回 noop，不清标记、不记成功。
    验过之后把令牌写进 current.json 的 ``last_start_token``，监护方凭
    它确认候选版本真的起来了。
    """
    marker = read_json(Path(base) / START_MARKER_FILE)
    marker_token = str(marker.get("token") or "")
    env_token = os.environ.get(START_TOKEN_ENV, "").strip()
    if marker_token and env_token != marker_token:
        return {"action": "noop", "reason": "stale_start_token"}
    try:
        (Path(base) / START_MARKER_FILE).unlink()
    except OSError:
        pass
    result = record_start_result(base, ok=True)
    token = marker_token or env_token
    if token:
        current = read_current(base)
        if current.get("version"):
            current["last_start_token"] = token
            try:
                atomic_write_json(Path(base) / CURRENT_FILE, current)
            except OSError:
                pass
    return result


def consume_start_marker(base: Path | str) -> dict[str, Any]:
    """读取并清除启动标记；返回空字典表示上次是正常退出的。"""
    payload = read_json(Path(base) / START_MARKER_FILE)
    clear_start_marker(base)
    return payload


def clear_start_marker(base: Path | str) -> None:
    try:
        (Path(base) / START_MARKER_FILE).unlink()
    except OSError:
        pass


def activate_installed(base: Path | str, version: str, *, exe_path: str) -> dict[str, Any]:
    """把指针指向**安装目录里的主程序**（它不在 ``versions/<版本>/`` 下）。

    现场根因（2026-11-13）：学生装了新版安装包，``{app}\\system`` 已被整目录替换成
    新版本，但 ``{app}\\current.json``（热更新层指针）还停在上一个热更新版本。
    启动器 ``_handoff_if_needed`` 读到「指针指向别处」就把启动权交给那个旧版本
    并退出自己 —— 学生看到的就是**「更新了，怎么还是旧版本」**，而且每装一次
    都会再发生一次。这是「更新有差错」里最难自己恢复的一种。

    与 ``activate()`` 的区别只有一条：**不要求目标在 ``versions/<版本>/`` 下**。
    正式安装目录里的主程序本来就不在那个树里，所以不能复用 ``activate()``。

    指针仍按原来的结构写（``version`` / ``path`` / ``exe`` / ``previous``），
    回滚逻辑不需要任何改动：新版本要是起不来，``previous`` 里的旧热更新版本
    照样能接回去。
    """
    safe = safe_version(version)
    exe = Path(str(exe_path or ""))
    if not exe.is_file():
        raise InvalidVersionError(f"安装目录里的主程序不存在：{exe}")
    current = read_current(Path(base))
    previous = current.get("previous") if isinstance(current.get("previous"), dict) else {}
    if current.get("version") and str(current.get("version")) != safe:
        previous = {
            "version": str(current.get("version")),
            "path": str(current.get("path") or ""),
        }
        # 指针马上要离开旧版本：先把旧版本树快照下来，回滚时靠它校验/恢复。
        _snapshot_previous(base, previous)
    payload = {
        "version": safe,
        "path": str(exe.parent),
        "exe": str(exe),
        "activated_at": _now_iso(),
        "previous": previous,
        "fail_count": 0,
    }
    atomic_write_json(Path(base) / CURRENT_FILE, payload)
    return payload


def startup_plan(
    base: Path | str,
    current_exe: Path | str,
    *,
    running_version: str = "",
) -> dict[str, Any]:
    """启动时该干什么：继续、交接给指定版本、还是回滚。

    返回 ``{"action": ..., "target": ..., "reason": ...}``，由调用方执行。
    ``action`` 取值：

    - ``continue``：当前 exe 就是指针指向的版本，正常启动；
    - ``handoff``：指针指向别的版本且该版本可用 → 启动它并退出自己；
    - ``rollback``：当前版本已连续失败到上限 → 回滚后按 ``target`` 启动；
    - ``activate_pending``：有通过自检的待激活版本 → 先激活再交接。

    ``running_version`` 是**当前这个 exe 自己的版本**（安装包编译进去的
    ``APP_VERSION``）。给了它才能判断「我比指针还新」，从而让刚装上的正式版
    接管指针，而不是被交接回旧版本。只允许**向新接管**，永不把指针改小。
    """
    root = Path(base)
    layout = ensure_layout(root)
    current = read_current(root)
    exe = Path(current_exe)

    # 指针文件损坏（存在但读不出版本）时，用上一次确认可用的指针恢复；
    # 文件根本不存在是全新安装，不恢复。
    if not current.get("version") and (root / CURRENT_FILE).exists():
        last_good = read_json(root / LAST_GOOD_FILE)
        if last_good.get("version"):
            atomic_write_json(root / CURRENT_FILE, last_good)
            current = last_good

    # 正在跑的 exe 就是指针指向的版本：它已经起来了，这个指针就是
    # “上一次确认可用”的指针，刷新 last_good。必须在 pending 激活之前
    # 做，否则会把还没验证过的新版本记成 last_good；连续失败已到上限
    # 的版本也不记——它正要被回滚。
    if current.get("version") and int(current.get("fail_count") or 0) < MAX_START_FAILURES:
        try:
            pointer_exe = str(current.get("exe") or "")
            if pointer_exe and Path(pointer_exe).resolve() == exe.resolve():
                atomic_write_json(root / LAST_GOOD_FILE, current)
        except OSError:
            pass

    pending = read_pending(root)
    if pending.get("ok") and pending.get("version"):
        pending_exe = _find_exe(version_dir(root, str(pending["version"])))
        if pending_exe is not None:
            activate(root, str(pending["version"]), exe_path=str(pending_exe))
            clear_pending(root)
            current = read_current(root)
        else:
            # pending 指向的版本里没有可执行文件（下载残缺、被清理或被杀毒删了）。
            # 清掉它，否则每次启动都要拿这个坏目标试一遍，日志里还会反复出现
            # 「新版本已就绪」的假象。
            clear_pending(root)

    if not current.get("version"):
        return {"action": "continue", "target": str(exe), "reason": "no_pointer"}

    if int(current.get("fail_count") or 0) >= MAX_START_FAILURES:
        target = _rollback_target(root)
        if target is None:
            return {"action": "continue", "target": str(exe), "reason": "rollback_unavailable"}
        from_version, to_version = target
        # SC-08-2：先上报、再回滚（见 _notify_rollback 的调用顺序铁律）。
        _notify_rollback(
            root,
            from_version=from_version,
            to_version=to_version,
            reason="start_failed_twice",
        )
        try:
            rolled = rollback(root)
            return {
                "action": "rollback",
                "target": rolled.get("exe") or "",
                "version": rolled.get("version"),
                "reason": "start_failed_twice",
            }
        except (NothingToRollbackError, VersionNotFoundError):
            return {"action": "continue", "target": str(exe), "reason": "rollback_unavailable"}

    target_exe = str(current.get("exe") or "")
    if not target_exe or not Path(target_exe).exists():
        target_exe = str(_find_exe(version_dir(root, str(current["version"]))) or "")
    if not target_exe:
        return {"action": "continue", "target": str(exe), "reason": "pointer_target_missing"}

    same = False
    try:
        same = Path(target_exe).resolve() == exe.resolve()
    except OSError:
        same = False
    if same:
        return {
            "action": "continue",
            "target": target_exe,
            "version": str(current.get("version")),
            "reason": "at_current_version",
        }

    # 正式安装版接管：我刚从安装包装上（exe 不在 versions/ 下），版本又比指针新
    # → 把指针改指我自己，不要把启动权交回旧版本。
    # 只在「更新」方向上生效，永远不把指针改小，所以不会把学生退回旧版。
    fresh = str(running_version or "").strip()
    if fresh and detect_base_from_exe(exe) is None and is_newer(fresh, str(current.get("version") or "")):
        if fresh in _read_failed(root):
            # 这个版本上次启动失败被回滚过：刚装上的同版本安装包不能直接
            # 接管指针，否则回滚完一重启又回到坏版本。交接回当前可用版本。
            return {
                "action": "handoff",
                "target": target_exe,
                "version": str(current.get("version")),
                "reason": "failed_version_blocked",
            }
        try:
            activated = activate_installed(root, fresh, exe_path=str(exe))
        except (InvalidVersionError, VersionNotFoundError, OSError):
            activated = {}
        if activated:
            return {
                "action": "continue",
                "target": str(exe),
                "version": str(activated.get("version")),
                "previous_version": str(current.get("version") or ""),
                "reason": "fresh_install_takes_over",
            }

    return {
        "action": "handoff",
        "target": target_exe,
        "version": str(current.get("version")),
        "reason": "pointer_points_elsewhere",
    }


def resolve_base_for_exe(exe_path: Path | str | None = None) -> Path | None:
    """为当前 exe 找到它该听命于哪个安装根目录。

    两种情况：

    1. exe 本身就在 ``<base>/versions/<版本>/`` 里 —— 直接返回该 base；
    2. 老式安装（比如装在 Program Files），但用户目录下已经装过热更新版本
       且指针有效 —— 返回用户目录下的 base。这是一次性迁移：旧 exe 下次
       启动时会把自己交接给新版本，学生不用手动找新快捷方式。
    """
    path = Path(exe_path or sys.executable).resolve(strict=False)
    base = detect_base_from_exe(path)
    if base is not None:
        return base
    candidate = default_base_dir()
    current = read_current(candidate)
    target = str(current.get("exe") or "").strip()
    if current.get("version") and target and Path(target).exists():
        return candidate
    # v0.7.8：老式默认目录安装（没有 current.json）但如果已经预置了通过自检的
    # pending 版本，也要返回该 base，否则下次启动永远不会激活新版本，
    # 学生就卡在“下载成功但版本没变”。
    pending = read_pending(candidate)
    if pending.get("ok") and pending.get("version"):
        return candidate
    return None


def report_ready_for_exe(exe_path: Path | str | None = None) -> bool:
    """界面已起来：清启动标记、归零失败计数、顺手清理旧版本。

    由客户端在「服务已监听 + 窗口已创建」之后调用。不在热更新布局下
    （老式单目录安装）时直接返回 False，什么都不做。
    """
    path = Path(exe_path or sys.executable).resolve(strict=False)
    base = detect_base_from_exe(path)
    if base is None:
        return False
    mark_start_ready(base)
    try:
        cleanup_versions(base)
    except Exception:
        pass
    return True


def detect_base_from_exe(exe_path: Path | str) -> Path | None:
    """从一个 exe 路径反推安装根目录。

    命中 ``<base>/versions/<ver>/...`` 时返回 ``<base>``，否则返回 None
    （说明还是老式的单目录安装，不做热更新交接）。
    """
    path = Path(exe_path).resolve()
    for parent in path.parents:
        if parent.name == VERSIONS_DIRNAME:
            return parent.parent
    return None


def cleanup_versions(base: Path | str, *, keep: int = KEEP_VERSIONS) -> list[str]:
    """清理旧版本：保留当前版本、previous、以及最近 ``keep`` 个；坏版本优先删。

    没有有效的 ``current.json``（老式单目录安装、或指针文件被误删）时
    **一个都不删**：这时候谁也说不清哪个版本正在跑，删错就等于让学生下次
    启动找不到程序。宁可占几百 MB。
    """
    root = Path(base)
    current = read_current(root)
    current_version = str(current.get("version") or "")
    if not current_version:
        return []
    protected = {current_version}
    previous = current.get("previous") or {}
    protected.add(str(previous.get("version") or ""))
    protected.discard("")

    versions = list_versions(root)
    removed = []
    for item in [v for v in versions if v["bad"]]:
        if item["version"] in protected:
            continue
        shutil.rmtree(item["path"], ignore_errors=True)
        removed.append(item["dir_name"])
    live = [v for v in versions if not v["bad"]]
    for item in live[:-max(1, keep)] if len(live) > keep else []:
        if item["version"] in protected:
            continue
        shutil.rmtree(item["path"], ignore_errors=True)
        removed.append(item["dir_name"])
    return removed
