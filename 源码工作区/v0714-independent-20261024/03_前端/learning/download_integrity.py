# -*- coding: utf-8 -*-
"""下载完整性校验（X20 口径草案，I11-20）。

现状（2026-12-04 00:35 核实，release/0.14.0 HEAD 42ee847）：
``services/video_service.py``、``services/douyin_service.py``、
``services/douyin_dl/io.py`` 三处均无任何完整性校验（hashlib / 期望大小 /
Content-Length 校验 0 命中）。本模块是第一份实现，但**不接入任何下载链路**：
校验失败后删残留重下还是记失败不重试、校验跑在下载完成时还是体检时，
都要等口径确认后才定。本模块只提供可独立调用、可单测的校验原语，
供下载/体检链路在口径定稿后接入。

口径（草案，待铭浩确认）：
- 校验输入：本地文件路径 + 可选的期望大小（字节）+ 可选的期望 SHA-256。
- 期望大小优先比：大小不对即判失败，不再算哈希（省一次全文件读）。
- 期望 SHA-256 用标准库 hashlib 算整文件 SHA-256 比对；期望值非法
  （非 64 位十六进制）属调用方配置错，直接抛 ValueError，不静默判失败。
- 两项期望都没给时，只做“文件存在且非空”检查：缺文件判 missing，
  0 字节判 empty_file；存在且非空判 ok（reason 为 size_only）。
- 期望大小为 0 且文件确实 0 字节时判 ok（调用方明确声明了空文件）；
  期望大小为 0 但文件非空时判 size_mismatch。
- 本模块不读网络、不读配置、不写文件、不删文件；只读目标文件一次
  （算哈希时按 1MB 分块流读）。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

__all__ = ["IntegrityResult", "sha256_file", "verify_file"]

_CHUNK_SIZE = 1024 * 1024
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class IntegrityResult:
    """一次校验的结果。ok 为 False 时 reason 说明失败原因。"""

    ok: bool
    reason: str
    path: str
    expected_size: int | None = None
    actual_size: int | None = None
    expected_sha256: str | None = None
    actual_sha256: str | None = None


def sha256_file(path, *, chunk_size: int = _CHUNK_SIZE) -> str:
    """算一个文件的 SHA-256（十六进制小写）。文件不存在时抛 FileNotFoundError。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path, *, expected_size: int | None = None,
                expected_sha256: str | None = None) -> IntegrityResult:
    """校验一个已下载文件。

    先比大小（给了期望大小时），再比 SHA-256（给了期望哈希时）。
    两项期望都没给时，只检查文件存在且非空。
    """
    target = Path(path)
    expected_sha = None
    if expected_sha256 is not None:
        expected_sha = str(expected_sha256).strip().lower()
        if not _SHA256_RE.fullmatch(expected_sha):
            raise ValueError(f"expected_sha256 不是合法 SHA-256：{expected_sha256!r}")
    if not target.is_file():
        return IntegrityResult(ok=False, reason="missing", path=str(target),
                               expected_size=expected_size, expected_sha256=expected_sha)
    actual_size = target.stat().st_size
    if expected_size is not None and actual_size != int(expected_size):
        return IntegrityResult(ok=False, reason="size_mismatch", path=str(target),
                               expected_size=int(expected_size), actual_size=actual_size,
                               expected_sha256=expected_sha)
    if expected_sha is not None:
        actual_sha = sha256_file(target)
        if actual_sha != expected_sha:
            return IntegrityResult(ok=False, reason="sha256_mismatch", path=str(target),
                                   expected_size=expected_size, actual_size=actual_size,
                                   expected_sha256=expected_sha, actual_sha256=actual_sha)
        return IntegrityResult(ok=True, reason="ok", path=str(target),
                               expected_size=expected_size, actual_size=actual_size,
                               expected_sha256=expected_sha, actual_sha256=actual_sha)
    if expected_size is None and actual_size == 0:
        return IntegrityResult(ok=False, reason="empty_file", path=str(target),
                               actual_size=0, expected_sha256=expected_sha)
    return IntegrityResult(ok=True, reason="size_only", path=str(target),
                           expected_size=expected_size, actual_size=actual_size,
                           expected_sha256=expected_sha)
