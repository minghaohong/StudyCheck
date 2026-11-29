"""IO 工具：流保存、下载清单、半成品清理（对齐 B 板块约定）。"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

PARTIAL_EXTENSIONS = {".part", ".tmp", ".download", ".ytdl"}
MANIFEST_NAME = "download_manifest.jsonl"


def save_stream(url: str, dest: Path, timeout: float = 15, chunk_size: int = 1 << 16) -> Path:
    """下载 URL 流到 dest（通用；第三方源使用）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(chunk_size)
            if not chunk:
                break
            out.write(chunk)
    return dest


def is_partial_file(path: Path) -> bool:
    """是否半成品文件。

    注意 ``Path.suffix`` 只取最后一段：``x.mp4.part.alt1`` 的 suffix 是
    ``.alt1``，不是 ``.part``。多候选切换产生的 ``.part.alt1/.alt2`` 残留
    因此逃过了旧清理。改为检查全部后缀段，任一段命中即算半成品。
    """
    return any(suffix.lower() in PARTIAL_EXTENSIONS for suffix in Path(path).suffixes)


def cleanup_partials(task_dir: Path, before_files: Optional[set[Path]] = None) -> list[str]:
    """删除半成品文件（.part/.tmp/.download/.ytdl，含 .part.alt*），返回已删路径。"""
    deleted: list[str] = []
    if not task_dir.exists():
        return deleted
    for path in task_dir.rglob("*"):
        if path.is_file() and is_partial_file(path):
            try:
                path.unlink()
                deleted.append(str(path))
            except OSError:
                pass
    return deleted


def cleanup_candidate_parts(task_dir: Path, video_id: str, keep: Optional[Path] = None) -> list[str]:
    """删除指定视频的多候选残留分片（``<video_id>.mp4.part.alt*``）。

    多候选下载时，较慢的候选即使下载成功也会被丢弃，但它的 ``.part.altN``
    文件之前没人删（现场 16 个目录、33 个文件、约 1.29GB）。``keep`` 指定的
    文件（胜出的候选）保留；最终 ``.mp4`` 成品和 ``task.json`` 等绝不动。
    """
    deleted: list[str] = []
    if not video_id or not task_dir.exists():
        return deleted
    keep_resolved = Path(keep).resolve() if keep is not None else None
    for path in task_dir.rglob("*"):
        if not path.is_file():
            continue
        name = path.name
        if not name.startswith(f"{video_id}.mp4.part.alt"):
            continue
        if keep_resolved is not None and path.resolve() == keep_resolved:
            continue
        try:
            path.unlink()
            deleted.append(str(path))
        except OSError:
            pass
    return deleted


def append_manifest(manifest_path: Path, entry: dict[str, Any]) -> None:
    """追加一行下载清单（append-only，兼容 B 板块 download_manifest.jsonl 约定）。"""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(entry)
    record.setdefault("recorded_at", datetime.now().isoformat(timespec="seconds"))
    with manifest_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
