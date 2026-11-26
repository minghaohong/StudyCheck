# -*- coding: utf-8 -*-
"""M5 SC-04b：错误指纹。

指纹口径（任务书 M5）：``sha1(事件类型 + 堆栈前 5 帧去掉行号)``。
同一异常报 10 次 → 同一个指纹、计数 10；只改行号不改指纹。
"""

from __future__ import annotations

import hashlib
import re

MAX_FRAMES = 5

_FILE_LINE_RE = re.compile(r'File\s+"([^"]+)",\s*line\s+\d+,\s*in\s+(\S+)')
_FILE_LINE_RE2 = re.compile(r"File\s+'([^']+)',\s*line\s+\d+,\s*in\s+(\S+)")


def _normalize_frame(frame: str) -> str:
    """一帧归一化为 ``文件:函数名``，行号丢掉。"""
    frame = (frame or "").strip()
    for pattern in (_FILE_LINE_RE, _FILE_LINE_RE2):
        match = pattern.search(frame)
        if match:
            return f"{match.group(1)}:{match.group(2)}"
    return frame


def extract_frames(payload: dict) -> list[str]:
    """从 payload 里取堆栈帧（前 5 帧之后由调用方截断）。

    接受三种形状，L2 崩溃包与手工上报都能进：
    - ``payload["stack"]``：list，每项是字符串或 ``{"file","function"}`` dict；
    - ``payload["frames"]``：同上；
    - ``payload["traceback"]``：标准 traceback 文本，取 ``File ...`` 行。
    """
    if not isinstance(payload, dict):
        return []
    frames: list[str] = []
    for key in ("stack", "frames"):
        value = payload.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    file = item.get("file") or item.get("filename") or ""
                    func = item.get("function") or item.get("name") or ""
                    if file or func:
                        frames.append(f"{file}:{func}")
                elif isinstance(item, str):
                    frames.append(_normalize_frame(item))
            if frames:
                return frames[:MAX_FRAMES]
    traceback_text = payload.get("traceback")
    if isinstance(traceback_text, str):
        for line in traceback_text.splitlines():
            line = line.strip()
            if line.startswith("File "):
                frames.append(_normalize_frame(line))
        return frames[:MAX_FRAMES]
    return []


def compute_fingerprint(event_type: str, payload: dict) -> str:
    """``sha1(事件类型 + 堆栈前 5 帧去行号)``；无堆栈时退化为类型 + 错误摘要。"""
    frames = extract_frames(payload or {})
    if frames:
        material = event_type + "\n" + "\n".join(frames)
    else:
        summary = ""
        if isinstance(payload, dict):
            summary = str(
                payload.get("message")
                or payload.get("error_type")
                or payload.get("error")
                or payload.get("reason")
                or ""
            )[:200]
        material = event_type + "\n" + summary
    return hashlib.sha1(material.encode("utf-8")).hexdigest()
