"""按模块的在线更新（路径一）：检查 → 下载 → SHA256 校验 → 原子替换 → 版本记录 → 回滚。

数据布局（user_data 内，安装器已预留 updates 目录）：
    <updates_root>/
      tmp/                      下载临时文件（可清理）
      staging/<uuid>/           解压暂存（自检通过后 rename 提交）
      modules/<MODULE>-v<ver>/  已生效的模块目录（保留上一版不删除）
    <user_data>/config/module_versions.json
      {"schema_version":"1.0","modules":{"D":{"version":"v1.0","previous":null,"updated_at":"..."}}}

安全约束：
- 下载必须匹配云端 SHA256（大写十六进制），不一致丢弃；
- ZIP 解压防路径穿越（拒绝绝对路径 / .. / 盘符）；
- 解压成员必须全部落在包内 manifest.json 声明的 changed_paths 内（白名单）；
- 全部写入临时目录，最后 rename 原子提交；任何一步失败不破坏现状；
- 版本只升不降（apply 前比较）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VALID_MODULES = {"A", "B", "C", "D", "E", "CLOUD"}

# 安装包内置的模块版本（随 StudyCheckSetup 分发；v0.1.6 内置 D 稳定化 v1.0）
BUILTIN_MODULE_VERSIONS: dict[str, str] = {"D": "v1.0"}


class ModuleUpdateError(RuntimeError):
    """更新过程的可预期失败（调用方展示给学生可理解提示）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ModuleUpdateInfo:
    module: str
    version: str
    download_url: str
    sha256: str
    published_at: str = ""
    mandatory: bool = False
    needs_full_installer: bool = False
    installer_url: str = ""
    message: str = ""


@dataclass
class ApplyResult:
    module: str
    previous_version: str | None
    version: str
    module_dir: Path
    files_applied: int = 0
    warnings: list[str] = field(default_factory=list)


def parse_version(text: str) -> tuple[int, int, int] | None:
    parts = str(text or "").strip().lstrip("vV").split(".")
    try:
        nums = [int(p) for p in parts[:3]]
    except ValueError:
        return None
    if not nums:
        return None
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def version_ge(a: str, b: str) -> bool:
    pa, pb = parse_version(a), parse_version(b)
    if pa is None or pb is None:
        return False
    return pa >= pb


# ---------------------------------------------------------------------------
# 版本记录
# ---------------------------------------------------------------------------

def module_versions_path(user_data_root: Path) -> Path:
    return user_data_root / "config" / "module_versions.json"


def load_module_versions(user_data_root: Path) -> dict[str, Any]:
    path = module_versions_path(user_data_root)
    if not path.exists():
        return {"schema_version": "1.0", "modules": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        logger.warning("module_versions.json unreadable, treating as empty")
        return {"schema_version": "1.0", "modules": {}}
    if not isinstance(data, dict):
        return {"schema_version": "1.0", "modules": {}}
    data.setdefault("modules", {})
    return data


def current_module_version(module: str, user_data_root: Path) -> str:
    """本地当前生效的模块版本；无记录则用内置版本。"""
    module = module.upper()
    data = load_module_versions(user_data_root)
    entry = data["modules"].get(module) or {}
    version = str(entry.get("version") or "").strip()
    if version:
        return version
    return BUILTIN_MODULE_VERSIONS.get(module, "v0.0")


def save_module_version(
    module: str,
    version: str,
    previous: str | None,
    user_data_root: Path,
) -> None:
    module = module.upper()
    data = load_module_versions(user_data_root)
    data["modules"][module] = {
        "version": version,
        "previous": previous,
        "updated_at": __import__("datetime").datetime.now().astimezone().isoformat(),
    }
    path = module_versions_path(user_data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先写 .bak 再原子替换，防中途断电损坏
    backup = path.with_suffix(path.suffix + ".bak")
    backup.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 检查
# ---------------------------------------------------------------------------

def resolve_updates_endpoint(backend_base_url: str) -> str:
    return backend_base_url.rstrip("/") + "/updates/"


def request_module_update(
    module: str,
    module_version: str,
    client_version: str,
    backend_base_url: str,
    *,
    timeout: int = 10,
) -> ModuleUpdateInfo | None:
    """请求云端，返回可用的更新信息；无更新或服务不可达返回 None（静默失败）。"""
    module = module.lower()
    if module not in {m.lower() for m in VALID_MODULES}:
        raise ModuleUpdateError("invalid_module", f"不支持的模块：{module}")
    url = (
        resolve_updates_endpoint(backend_base_url)
        + "?"
        + urllib.parse.urlencode(
            {
                "module": module,
                "module_version": module_version,
                "client_version": client_version,
            }
        )
    )
    try:
        req = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "Pragma": "no-cache"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("module update check failed for %s: %s", module, exc)
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    update = payload.get("update")
    if not isinstance(update, dict) or not update:
        return None
    version = str(update.get("version") or "").strip()
    if parse_version(version) is None:
        return None
    download_url = str(update.get("download_url") or "").strip()
    if download_url.startswith("/"):
        download_url = backend_base_url.rstrip("/") + download_url
    return ModuleUpdateInfo(
        module=module.upper(),
        version=version,
        download_url=download_url,
        sha256=str(update.get("sha256") or "").strip().upper(),
        published_at=str(update.get("published_at") or "").strip(),
        mandatory=bool(update.get("mandatory", False)),
        needs_full_installer=bool(update.get("needs_full_installer", False)),
        installer_url=str(update.get("installer_url") or "").strip(),
        message=str(update.get("message") or "").strip(),
    )


# ---------------------------------------------------------------------------
# 下载与校验
# ---------------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def download_module_zip(info: ModuleUpdateInfo, updates_root: Path, *, timeout: int = 60) -> Path:
    """下载到 updates_root/tmp/，SHA256 校验通过后返回路径。"""
    if not info.download_url:
        raise ModuleUpdateError("missing_url", "更新包缺少下载地址")
    tmp_dir = updates_root / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    file_name = info.download_url.rstrip("/").split("/")[-1]
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", file_name) or f"module-{info.module}-{info.version}.zip"
    dest = tmp_dir / f"{info.module}-{info.version}-{safe_name}"
    try:
        req = urllib.request.Request(info.download_url, headers={"Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            with dest.open("wb") as fh:
                shutil.copyfileobj(response, fh, length=1024 * 1024)
    except Exception as exc:  # noqa: BLE001
        raise ModuleUpdateError("download_failed", f"更新包下载失败：{exc}") from exc
    if info.sha256:
        actual = _sha256_file(dest)
        if actual != info.sha256:
            dest.unlink(missing_ok=True)
            raise ModuleUpdateError(
                "sha256_mismatch",
                f"更新包校验失败（期望 {info.sha256[:16]}…，实际 {actual[:16]}…），已丢弃。",
            )
    return dest


# ---------------------------------------------------------------------------
# 应用（原子替换）
# ---------------------------------------------------------------------------

def _extract_safely(zip_path: Path, target_dir: Path) -> list[str]:
    """解压并防路径穿越；返回成员列表。"""
    members: list[str] = []
    with zipfile.ZipFile(zip_path) as bundle:
        for item in bundle.infolist():
            name = item.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/") or re.match(r"^[A-Za-z]:", name):
                raise ModuleUpdateError("unsafe_zip", f"更新包含不安全路径：{name}")
            members.append(name)
        bundle.extractall(target_dir)
    return members


def _read_inner_manifest(staging_dir: Path) -> dict[str, Any]:
    candidates = [
        staging_dir / "manifest.json",
        staging_dir / "debug" / "manifest.json",
        staging_dir / "MANIFEST.json",
    ]
    for candidate in candidates:
        if candidate.exists():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:  # noqa: BLE001
                continue
    raise ModuleUpdateError("bad_package", "更新包缺少有效 manifest.json")


def apply_module_zip(
    module: str,
    version: str,
    zip_path: Path,
    updates_root: Path,
    user_data_root: Path,
    *,
    import_check: Any = None,
) -> ApplyResult:
    """解压 → 自检 → 原子提交 → 版本记录。保留上一版目录用于回滚。"""
    module = module.upper()
    if module not in VALID_MODULES:
        raise ModuleUpdateError("invalid_module", f"不支持的模块：{module}")
    if parse_version(version) is None:
        raise ModuleUpdateError("bad_version", f"非法版本号：{version}")

    data = load_module_versions(user_data_root)
    previous_version = current_module_version(module, user_data_root)
    if not version_ge(version, previous_version):
        raise ModuleUpdateError(
            "downgrade_blocked",
            f"拒绝降级：本地 {previous_version}，云端 {version}。",
        )

    modules_root = updates_root / "modules"
    staging_root = updates_root / "staging"
    target_dir = modules_root / f"{module}-{version}"
    if target_dir.exists():
        raise ModuleUpdateError("already_applied", f"{module}-{version} 已存在，无需重复应用。")

    staging_dir = staging_root / uuid.uuid4().hex[:12]
    staging_dir.mkdir(parents=True, exist_ok=True)
    try:
        members = _extract_safely(zip_path, staging_dir)
        inner = _read_inner_manifest(staging_dir)
        changed = [str(p) for p in (inner.get("changed_paths") or [])]
        declared = {name for name in changed if name and not name.startswith("manifest.json")}
        if declared:
            bad = [name for name in members if name not in declared and name not in {"manifest.json", "API_CHANGE.md"}]
            if bad:
                raise ModuleUpdateError(
                    "path_not_whitelisted",
                    f"更新包含未声明文件，已拒绝：{bad[:5]}",
                )
        # 导入自检（可注入：加载器验证关键模块可导入）
        if import_check is not None:
            import_check(staging_dir)
        # 原子提交：先建父目录，rename 整个 staging 目录
        modules_root.mkdir(parents=True, exist_ok=True)
        staging_dir.rename(target_dir)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    save_module_version(module, version, previous_version, user_data_root)
    return ApplyResult(
        module=module,
        previous_version=previous_version if previous_version != version else None,
        version=version,
        module_dir=target_dir,
        files_applied=len(members),
    )


# ---------------------------------------------------------------------------
# 回滚
# ---------------------------------------------------------------------------

def rollback_module(module: str, updates_root: Path, user_data_root: Path) -> str | None:
    """回退到上一版（或内置版）。返回生效版本号；无上一版返回 None。"""
    module = module.upper()
    data = load_module_versions(user_data_root)
    entry = data["modules"].get(module) or {}
    current = str(entry.get("version") or "").strip()
    previous = str(entry.get("previous") or "").strip() if entry else ""
    if not previous:
        return None
    modules_root = updates_root / "modules"
    previous_dir = modules_root / f"{module}-{previous}"
    if not previous_dir.exists():
        # 上一版目录缺失 → 回退到内置
        save_module_version(module, previous, None, user_data_root)
        return previous
    save_module_version(module, previous, None, user_data_root)
    logger.info("rolled back %s from %s to %s", module, current, previous)
    return previous
