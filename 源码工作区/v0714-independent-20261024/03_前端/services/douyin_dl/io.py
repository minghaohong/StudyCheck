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


def cleanup_partials(task_dir: Path, before_files: Optional[set[Path]] = None) -> list[str]:
    """删除半成品文件（.part/.tmp/.download/.ytdl），返回已删路径。"""
    deleted: list[str] = []
    if not task_dir.exists():
        return deleted
    for path in task_dir.rglob("*"):
        if path.is_file() and path.suffix.lower() in PARTIAL_EXTENSIONS:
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


def is_partial_file(path: Path) -> bool:
    return path.suffix.lower() in PARTIAL_EXTENSIONS
