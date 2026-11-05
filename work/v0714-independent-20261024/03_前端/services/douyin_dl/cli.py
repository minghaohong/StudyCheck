"""CLI 入口：独立运行 F 板块（可被客户端嵌入）。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import load_config
from .cookie import load_cookie_dict
from .engine.base import DouyinTask
from .engine.b_contract import BContractAdapter
from .engine.third_party import ThirdPartySourceAdapter
from .engine.yt_dlp_source import YtDlpSourceAdapter
from .errors import describe
from .scheduler import SourceScheduler
from .tasks import DouyinTaskRunner


def _build_adapters(cfg: dict) -> dict:
    sources = cfg["sources"]
    adapters: dict = {}
    adapters["b_contract"] = BContractAdapter()
    yt_cfg = sources.get("yt_dlp", {})
    if yt_cfg.get("enabled", True):
        adapters["yt_dlp"] = YtDlpSourceAdapter()
    tp_cfg = sources.get("third_party_api", {})
    adapters["third_party_api"] = ThirdPartySourceAdapter(
        endpoint=str(tp_cfg.get("endpoint", "")),
        timeout_seconds=int(tp_cfg.get("timeout_seconds", 15)),
        url_param=str(tp_cfg.get("url_param", "url")),
        field_path=tp_cfg.get("field_path") or ["data", "video_url"],
        enabled=bool(tp_cfg.get("enabled", False)),
    )
    return adapters


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="douyin_dl", description="StudyCheck F 板块：抖音下载（多源可插拔）")
    parser.add_argument("urls", nargs="*", help="抖音视频链接（可多个）")
    parser.add_argument("--file", help="包含链接的文本文件（每行一个）")
    parser.add_argument("--output-dir", default="Downloaded", help="下载输出目录")
    parser.add_argument("--source", choices=["b_contract", "yt_dlp", "third_party_api"], help="只使用指定源")
    parser.add_argument("--config", help="配置文件（json/yaml）")
    parser.add_argument("--cookie-source", choices=["config", "browser", "file"], default="config")
    parser.add_argument("--cookie-file", help="cookie 来源为 file 时的路径")
    parser.add_argument("--cookies-json", help="直接以 JSON 字符串传入 Cookie")
    parser.add_argument("--concurrency", type=int, default=None)
    parser.add_argument("--timeout", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true", help="只跑解析/校验链，不真正下载文件")
    parser.add_argument("--version", action="version", version=f"douyin_dl {__version__}")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    adapters = _build_adapters(cfg)
    order = [args.source] if args.source else list(cfg["sources"]["order"])
    # 指定源时只保留该源
    if args.source:
        adapters = {args.source: adapters[args.source]}
        order = [args.source]

    cookies = load_cookie_dict(
        cookies=json.loads(args.cookies_json) if args.cookies_json else None,
        cookies_file=args.cookie_file if args.cookie_source == "file" else None,
    )

    urls = list(args.urls)
    if args.file:
        p = Path(args.file)
        if p.exists():
            urls += [line.strip() for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    if not urls:
        parser.error("请提供至少一个链接（位置参数或 --file）")

    scheduler = SourceScheduler(adapters, order=order)
    runner = DouyinTaskRunner(
        scheduler,
        concurrency=args.concurrency or int(cfg["tasks"].get("concurrency", 2)),
        default_timeout=args.timeout or int(cfg["tasks"].get("default_timeout_seconds", 120)),
    )

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def emit(msg: str) -> None:
        print(f"  {msg}")

    summary = {"total": 0, "ok": 0, "failed": 0, "results": []}
    for url in urls:
        summary["total"] += 1
        if args.dry_run:
            # dry-run：只跑 verify-first（scheduler.run 的 verify 前置会拦截下载）
            r = scheduler.run(
                DouyinTask(url=url, output_dir=out_dir, cookies=cookies,
                           timeout_seconds=args.timeout or 120, max_attempts=1),
                emit=emit, verify_first=True,
            )
            # dry-run 模式下即使 verify 通过也标记为 ok 但不落盘
            if r.ok:
                r = type(r)(
                    ok=True, url=r.url, source=r.source, title=r.title, files=[],
                    source_trace=r.source_trace, attempts=r.attempts,
                )
        else:
            r = runner.submit(url, out_dir, cookies, timeout=args.timeout)
        info = describe(r.failure_reason)
        summary["results"].append(r.to_dict())
        if r.ok:
            summary["ok"] += 1
            print(f"[OK] {url}  <- {r.source}  files={len(r.files)}")
        else:
            summary["failed"] += 1
            print(f"[FAIL] {url}  reason={r.failure_reason}  msg={info.message}  sources={r.source_trace}")

    print(json.dumps({"summary": {k: summary[k] for k in ("total", "ok", "failed")}},
                     ensure_ascii=False, indent=2))
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
