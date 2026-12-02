"""模块外置加载：优先使用在线更新下载的模块目录，回退程序区内置。

配合 workflows/module_update.py 使用。所有需要"读取当前生效板块内容"
的调用方（规则文件、D 板块自查服务等）都应先经本模块解析目录，
而不是写死程序区内置路径。

约定：
- 外置模块目录：<updates_root>/modules/<MODULE>-v<ver>/
- 生效版本记录：<user_data_root>/config/module_versions.json
- 无外置记录或目录自检失败 → 返回 None，调用方使用内置（程序区内）路径。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from workflows import module_update

logger = logging.getLogger(__name__)


def module_root(
    module: str,
    updates_root: Path,
    user_data_root: Path,
) -> Path | None:
    """返回当前生效的模块根目录；无外置模块返回 None（用内置）。"""
    module = module.upper()
    version = module_update.current_module_version(module, user_data_root)
    candidate = updates_root / "modules" / f"{module}-{version}"
    if not candidate.is_dir():
        # 记录存在但目录缺失（被手动清理）→ 视为未安装外置版
        if version in module_update.BUILTIN_MODULE_VERSIONS.values():
            return None
        return None
    if not _minimal_self_check(module, candidate):
        logger.warning("module %s v%s self-check failed, falling back to builtin", module, version)
        return None
    return candidate


def debug_dir_for(module: str, updates_root: Path, user_data_root: Path) -> Path | None:
    """外置模块内的 debug/ 源码目录；无则 None。"""
    root = module_root(module, updates_root, user_data_root)
    if root is None:
        return None
    debug_dir = root / "debug"
    return debug_dir if debug_dir.is_dir() else None


def rules_dir_for(
    module: str,
    updates_root: Path,
    user_data_root: Path,
    builtin_rules: Path,
) -> Path:
    """返回当前生效的规则目录：外置模块 debug/system/rules 优先，回退内置。"""
    debug_dir = debug_dir_for(module, updates_root, user_data_root)
    if debug_dir is not None:
        rules = debug_dir / "system" / "rules"
        if rules.is_dir():
            return rules
    return builtin_rules


def _minimal_self_check(module: str, module_dir: Path) -> bool:
    """最小自检：模块根有 manifest.json 且 debug/ 存在。"""
    if not (module_dir / "manifest.json").is_file():
        return False
    if not (module_dir / "debug").is_dir():
        return False
    return True


def load_d_services_path(
    updates_root: Path,
    user_data_root: Path,
    builtin_debug: Path,
) -> Path:
    """D 板块自查服务代码目录：外置优先，回退内置 debug/。"""
    debug_dir = debug_dir_for("D", updates_root, user_data_root)
    if debug_dir is not None:
        return debug_dir
    return builtin_debug


def check_and_prepare_import(module: str, updates_root: Path, user_data_root: Path) -> Any:
    """供 apply_module_zip 注入的导入自检：验证外置模块 debug 可导入关键服务。"""
    def _check(staging_dir: Path) -> None:
        debug_dir = staging_dir / "debug"
        if not debug_dir.is_dir():
            raise module_update.ModuleUpdateError("bad_package", f"{module} 模块缺少 debug/ 源码目录")
        # 关键文件存在性（不实际 import，避免副作用；真实加载由启动链路执行）
        if module == "D":
            for required in (
                "services/codex_service.py",
                "services/codex_result_parser.py",
                "desktop/result_controller.py",
                "workflows/submit_review.py",
            ):
                if not (debug_dir / required).is_file():
                    raise module_update.ModuleUpdateError(
                        "bad_package", f"D 模块缺少关键文件：{required}"
                    )
    return _check
