#!/usr/bin/env python3
"""SQLite/WAL 后端并发读写压测（SC-06 #3）。

对 SQLite（WAL 模式）后端做并发读写压测，检测 "database is locked"。

安全红线：
- 默认在 --workdir（缺省为系统临时目录下新建的临时目录）里建一个全新的
  临时 SQLite 库做压测，绝不碰生产库。
- --dsn 指向已存在的数据库文件时，除非该文件位于 --workdir（或系统临时
  目录）内，否则直接拒绝；路径含 prod/production 字样一律拒绝。
- 本脚本只做压测，不改任何业务代码与配置。

用法示例：
    python backend_wal_stress.py                       # 默认 50 workers / 120s
    python backend_wal_stress.py --workers 10 --seconds 20 --json out.json --report out.md
    STUDYCHECK_STRESS_DSN=C:\\temp\\test.db python backend_wal_stress.py --workers 20 --seconds 60

输出：并发数、持续时间、成功请求、失败请求、locked 次数、p95/p99 延迟。
退出码：0 = 完成且 locked == 0；2 = 完成但出现过 locked；1 = 参数/运行错误。
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

LOCKED_MARK = "database is locked"
FORBIDDEN_SUBSTRINGS = ("prod", "production", "live", "real")


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def resolve_dsn(dsn_arg: str | None, workdir: Path) -> Path:
    """确定压测库路径，并做生产库防护。"""
    if dsn_arg:
        dsn = Path(dsn_arg).expanduser()
        lowered = dsn.name.lower()
        if any(s in lowered for s in FORBIDDEN_SUBSTRINGS):
            raise ValueError(f"拒绝：DSN 文件名含禁用字样（疑似生产库）：{dsn}")
        if dsn.exists():
            allowed_roots = [workdir, Path(tempfile.gettempdir())]
            if not any(_is_within(dsn, root) for root in allowed_roots):
                raise ValueError(
                    f"拒绝：--dsn 指向已存在的库文件，但不在 --workdir 或系统临时目录内：{dsn}。"
                    "压测只允许使用测试库/临时库。"
                )
        else:
            dsn.parent.mkdir(parents=True, exist_ok=True)
        return dsn
    return workdir / "wal_stress_test.db"


def init_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS stress_rows ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  worker_id INTEGER NOT NULL,"
            "  payload TEXT NOT NULL,"
            "  updated_at REAL NOT NULL)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_stress_worker ON stress_rows(worker_id)")
        conn.commit()
    finally:
        conn.close()


def worker_loop(worker_id: int, db_path: Path, stop_at: float,
                latencies: "queue.Queue[float]", counters: dict, lock: threading.Lock) -> None:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        n = 0
        while time.monotonic() < stop_at:
            t0 = time.perf_counter()
            try:
                if n % 5 == 4:
                    # 读操作：聚合查询
                    conn.execute("SELECT COUNT(*), MAX(updated_at) FROM stress_rows").fetchone()
                elif n % 5 == 3:
                    # 写操作：更新
                    conn.execute(
                        "UPDATE stress_rows SET payload=?, updated_at=? "
                        "WHERE worker_id=? AND id=(SELECT MAX(id) FROM stress_rows WHERE worker_id=?)",
                        (f"w{worker_id}-u{n}", time.time(), worker_id, worker_id),
                    )
                    conn.commit()
                else:
                    # 写操作：插入
                    conn.execute(
                        "INSERT INTO stress_rows (worker_id, payload, updated_at) VALUES (?, ?, ?)",
                        (worker_id, f"w{worker_id}-{n}", time.time()),
                    )
                    conn.commit()
                latencies.put(time.perf_counter() - t0)
                with lock:
                    counters["success"] += 1
            except sqlite3.OperationalError as exc:
                latencies.put(time.perf_counter() - t0)
                with lock:
                    counters["failed"] += 1
                    if LOCKED_MARK in str(exc):
                        counters["locked"] += 1
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
            except sqlite3.Error:
                latencies.put(time.perf_counter() - t0)
                with lock:
                    counters["failed"] += 1
                    try:
                        conn.rollback()
                    except sqlite3.Error:
                        pass
            n += 1
    finally:
        conn.close()


def percentile(sorted_values: list, pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def run_stress(workers: int, seconds: float, db_path: Path) -> dict:
    init_db(db_path)
    latencies: queue.Queue[float] = queue.Queue()
    counters = {"success": 0, "failed": 0, "locked": 0}
    lock = threading.Lock()
    start = time.monotonic()
    stop_at = start + seconds
    threads = [
        threading.Thread(target=worker_loop,
                         args=(wid, db_path, stop_at, latencies, counters, lock),
                         daemon=True)
        for wid in range(workers)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.monotonic() - start

    samples = []
    while not latencies.empty():
        samples.append(latencies.get())
    samples.sort()

    total = counters["success"] + counters["failed"]
    result = {
        "workers": workers,
        "requested_seconds": seconds,
        "elapsed_seconds": round(elapsed, 3),
        "db_path": str(db_path),
        "total_requests": total,
        "success": counters["success"],
        "failed": counters["failed"],
        "locked": counters["locked"],
        "locked_rate": round(counters["locked"] / total, 6) if total else 0.0,
        "throughput_rps": round(total / elapsed, 2) if elapsed > 0 else 0.0,
        "latency_ms": {
            "mean": round(statistics.mean(samples) * 1000, 3) if samples else 0.0,
            "p50": round(percentile(samples, 50) * 1000, 3),
            "p95": round(percentile(samples, 95) * 1000, 3),
            "p99": round(percentile(samples, 99) * 1000, 3),
            "max": round(samples[-1] * 1000, 3) if samples else 0.0,
        },
    }
    return result


def render_report(result: dict) -> str:
    lat = result["latency_ms"]
    verdict = "PASS：未出现 database is locked" if result["locked"] == 0 else (
        f"FAIL：出现 {result['locked']} 次 database is locked")
    lines = [
        "# 后端 WAL 并发压测报告",
        "",
        f"- 并发数：{result['workers']} workers",
        f"- 请求持续时间：{result['requested_seconds']} 秒（实测 {result['elapsed_seconds']} 秒）",
        f"- 压测库：`{result['db_path']}`（临时/测试库，未碰生产库）",
        f"- 总请求：{result['total_requests']}",
        f"- 成功请求：{result['success']}",
        f"- 失败请求：{result['failed']}",
        f"- database is locked 次数：{result['locked']}（占比 {result['locked_rate']:.4%}）",
        f"- 吞吐：{result['throughput_rps']} req/s",
        f"- 延迟（毫秒）：mean {lat['mean']} / p50 {lat['p50']} / p95 {lat['p95']} / p99 {lat['p99']} / max {lat['max']}",
        "",
        f"## 结论：{verdict}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description="SQLite/WAL 后端并发读写压测")
    parser.add_argument("--workers", type=int, default=50, help="并发 worker 数（默认 50）")
    parser.add_argument("--seconds", type=float, default=120.0, help="压测持续秒数（默认 120）")
    parser.add_argument("--dsn", default=None,
                        help="SQLite 库路径；也可用环境变量 STUDYCHECK_STRESS_DSN。缺省用临时库")
    parser.add_argument("--workdir", default=None,
                        help="工作目录：临时库建在这里；缺省为系统临时目录下新建目录")
    parser.add_argument("--json", default=None, help="把 JSON 结果写到该路径")
    parser.add_argument("--report", default=None, help="把 Markdown 报告写到该路径")
    args = parser.parse_args(argv)

    if args.workers < 1:
        print("错误：--workers 必须 >= 1", file=sys.stderr)
        return 1
    if args.seconds <= 0:
        print("错误：--seconds 必须 > 0", file=sys.stderr)
        return 1

    dsn_env = os.environ.get("STUDYCHECK_STRESS_DSN")
    dsn_arg = args.dsn or dsn_env

    if args.workdir:
        workdir = Path(args.workdir).expanduser()
        workdir.mkdir(parents=True, exist_ok=True)
        temp_created = False
    else:
        workdir = Path(tempfile.mkdtemp(prefix="wal_stress_"))
        temp_created = True

    try:
        db_path = resolve_dsn(dsn_arg, workdir)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    print(f"压测库：{db_path}")
    print(f"并发：{args.workers} workers，持续：{args.seconds} 秒")
    result = run_stress(args.workers, args.seconds, db_path)

    lat = result["latency_ms"]
    print(f"总请求：{result['total_requests']}，成功：{result['success']}，"
          f"失败：{result['failed']}，locked：{result['locked']}")
    print(f"延迟（毫秒）：mean {lat['mean']} / p50 {lat['p50']} / "
          f"p95 {lat['p95']} / p99 {lat['p99']} / max {lat['max']}")
    print(f"吞吐：{result['throughput_rps']} req/s，实测耗时：{result['elapsed_seconds']} 秒")

    if args.json:
        json_path = Path(args.json)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"JSON 已写：{json_path}")
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_report(result), encoding="utf-8")
        print(f"报告已写：{report_path}")

    if result["locked"] > 0:
        print(f"结论：FAIL——出现 {result['locked']} 次 database is locked", file=sys.stderr)
        return 2
    print("结论：PASS——未出现 database is locked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
