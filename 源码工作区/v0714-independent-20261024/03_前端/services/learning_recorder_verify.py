# -*- coding: utf-8 -*-
"""SC-14 学习记录校验工具：逐行重算 jsonl 哈希链。

用法：``python learning_recorder_verify.py records/<学生>/<日期>.jsonl``
- 链完整：打印"链完整，共 N 行"，退出 0。
- 第 N 行断裂：打印"第 N 行链断裂（期望 <前 12 位>，实际 <前 12 位>）"，退出 1。
  行号从 1 起；期望 = 上一行 hash（首行期望全 0 链头），实际 = 该行 prev_hash；
  若本行自身 hash 对不上内容，同样报该行断裂（期望 = 重算出的 hash 前缀）。
- 空文件：链完整，共 0 行，退出 0。文件不存在：退出 2。
"""
from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.learning_recorder import GENESIS_PREV_HASH  # noqa: E402


@dataclass
class VerifyResult:
    ok: bool
    total: int
    broken_line: int | None = None
    expected_prefix: str = ""
    actual_prefix: str = ""
    message: str = ""


def _canonical(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _line_hash(record: dict) -> str:
    body = {key: value for key, value in record.items() if key != "hash"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def verify_file(path: str | Path) -> VerifyResult:
    target = Path(path)
    if not target.exists():
        return VerifyResult(False, 0, message=f"文件不存在：{target}")
    lines = [line for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
    prev_hash = GENESIS_PREV_HASH
    for index, line in enumerate(lines, start=1):
        try:
            record = json.loads(line)
        except ValueError:
            return VerifyResult(
                False, len(lines), index, prev_hash[:12], "无法解析",
                f"第 {index} 行链断裂",
            )
        if not isinstance(record, dict) or "hash" not in record or "prev_hash" not in record:
            return VerifyResult(
                False, len(lines), index, prev_hash[:12], "缺少字段",
                f"第 {index} 行链断裂",
            )
        if record["prev_hash"] != prev_hash:
            return VerifyResult(
                False, len(lines), index, prev_hash[:12], str(record["prev_hash"])[:12],
                f"第 {index} 行链断裂",
            )
        if record["hash"] != _line_hash(record):
            return VerifyResult(
                False, len(lines), index, _line_hash(record)[:12], str(record["hash"])[:12],
                f"第 {index} 行链断裂",
            )
        prev_hash = record["hash"]
    return VerifyResult(True, len(lines), message=f"链完整，共 {len(lines)} 行")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("用法：python learning_recorder_verify.py <xxx.jsonl>")
        return 2
    result = verify_file(args[0])
    if result.ok:
        print(result.message)
        return 0
    if result.broken_line is not None:
        print(
            f"第 {result.broken_line} 行链断裂"
            f"（期望 {result.expected_prefix}，实际 {result.actual_prefix}）"
        )
        return 1
    print(result.message)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
