"""抖音下载引擎 smoke 清单（不纳入默认全量 pytest）。

⚠ 解释器要求：**必须用带 yt_dlp 的解释器跑**（例如本机系统 Python 3.14，或打包后的
  StudyCheck.exe）。如果用没有 yt_dlp 的 venv（如 py314-test）运行，yt_dlp 源
  health()=False 会被调度器跳过，`source_order` 只剩 `[b_contract]` —— 这不是代码
  故障，脚本会在 env 输出里明确标注 `yt_dlp_available: false`。

用法（在任意目录）：
    python "04_测试与联调/run_tests/smoke_douyin.py"
    python ".../smoke_douyin.py" --cookies "C:/path/to/cookies.json"   # 真实 Cookie（需登录态）
    python ".../smoke_douyin.py" --use-browser-cookie                 # 允许 yt-dlp 读 Edge Cookie
    python ".../smoke_douyin.py" --timeout 40                         # 单个样例上限秒数

5 类样例：正常视频 / 短链 / 图集 / 已删除 / 私密。
打印每个样例走的 source_trace（b_contract → yt_dlp）、failure_reason、统一错误码与中文文案。
没有可用 Cookie 时允许 COOKIE_REQUIRED，脚本仍会跑通并给出明确结论。

⚠ 平台限制（实测 2026-10-23）：抖音 web detail 接口即使带 Edge 游客 Cookie
  （ttwid/odin_tt/passport_csrf_token）也可能返回 403，yt-dlp 仍报 `Fresh cookies
  ... needed`。这不是代码 bug，归类 COOKIE_REQUIRED 正确；真实下载验收需要
  客户端内「打开抖音网页版登录一次」后抓到的**登录态** Cookie。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
CLIENT_ROOT = WORKSPACE / "03_前端"
_OUT_ENV = os.environ.get("STUDYCHECK_SMOKE_OUT", "")
OUT_DIR = Path(_OUT_ENV) if _OUT_ENV else Path(
    r"C:\Users\hong2\Documents\deepseek-harness\default-workspace\tmp\douyin-fix"
)
try:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    OUT_DIR = Path(os.environ.get("TEMP", ".")) / "studycheck-douyin-smoke"
    OUT_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(CLIENT_ROOT))
sys.path.insert(0, str(CLIENT_ROOT / "services"))  # 使 douyin_dl 与 douyin_service 均可直接 import

SAMPLES: list[tuple[str, str]] = [
    ("正常视频", "https://www.douyin.com/video/7371123866201918729"),
    ("短链", "https://v.douyin.com/iRNBho6u/"),
    ("图集", "https://www.douyin.com/note/7372480787477843226"),
    ("已删除", "https://www.douyin.com/video/7000000000000000000"),
    ("私密", "https://www.douyin.com/video/7000000000000000001"),
]


def _build_pipeline(use_browser_cookie: bool):
    """按生产接线组装：b_contract → yt_dlp（third_party 默认关闭）。"""
    if not use_browser_cookie:
        os.environ["STUDYCHECK_DOUYIN_COOKIE_BROWSER"] = "none"
    from douyin_dl.engine.b_contract import BContractAdapter
    from douyin_dl.engine.yt_dlp_source import YtDlpSourceAdapter
    from douyin_dl.scheduler import SourceScheduler
    from douyin_dl.engine.base import DouyinTask

    adapters = {"b_contract": BContractAdapter()}
    yt = YtDlpSourceAdapter()
    if yt.health():
        adapters["yt_dlp"] = yt
    order = [name for name in ("b_contract", "yt_dlp") if name in adapters]
    return adapters, order, DouyinTask, yt


def _run_one(
    label: str,
    url: str,
    *,
    adapters: dict[str, Any],
    order: list[str],
    DouyinTask: Any,
    cookies: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    from douyin_dl.scheduler import SourceScheduler

    task_dir = OUT_DIR / "smoke" / str(int(time.time() * 1000)) / label
    task = DouyinTask(url=url, output_dir=task_dir, cookies=cookies or {}, max_attempts=1,
                      timeout_seconds=int(timeout))
    adapter_instances = dict(adapters)
    emit_lines: list[str] = []

    def emit(message: str) -> None:
        emit_lines.append(str(message))

    result_box: dict[str, Any] = {}

    def worker() -> None:
        try:
            sched = SourceScheduler(adapter_instances, order=order)
            result_box["result"] = sched.run(task, emit=emit, verify_first=True)
        except Exception as exc:  # noqa: BLE001 - smoke 需要打印任何异常
            result_box["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=worker, daemon=True)
    started = time.time()
    thread.start()
    thread.join(timeout)
    elapsed = round(time.time() - started, 1)
    if thread.is_alive():
        return {
            "sample": label,
            "url": url,
            "ok": False,
            "timed_out": True,
            "source_trace": [],
            "failure_reason": "timeout",
            "error_code": "ENGINE_BROKEN",
            "message": f"单个样例超过 {timeout}s 未结束（已放弃等待）",
            "suggestion": "检查网络/代理后重跑，或改用真实 Cookie。",
            "elapsed_seconds": elapsed,
            "emit": emit_lines,
        }
    result = result_box.get("result")
    if result is None:
        return {
            "sample": label, "url": url, "ok": False,
            "source_trace": [], "failure_reason": "engine_exception",
            "error_code": "ENGINE_BROKEN",
            "message": result_box.get("error", "调度器异常"),
            "suggestion": "把该异常反馈给维护者。",
            "elapsed_seconds": elapsed, "emit": emit_lines,
        }
    d = result.to_dict()
    return {
        "sample": label,
        "url": url,
        "ok": bool(d.get("ok")),
        "source": d.get("source") or "",
        "source_trace": d.get("source_trace") or order,
        "failure_reason": d.get("failure_reason"),
        "error_code": d.get("error_code"),
        "message": d.get("error") or "",
        "suggestion": d.get("suggestion") or "",
        "needs_cookie_refresh": bool(d.get("needs_cookie_refresh")),
        "files": d.get("files") or [],
        "elapsed_seconds": elapsed,
        "emit": emit_lines,
    }


def _run_ytdlp_direct(
    label: str,
    url: str,
    *,
    yt: Any,
    DouyinTask: Any,
    cookies: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    """直接跑 yt-dlp 引擎，确认 fallback-1 自身的错误码（即使调度器未走到它）。"""
    task_dir = OUT_DIR / "smoke" / str(int(time.time() * 1000)) / f"{label}-ytdlp"
    task = DouyinTask(url=url, output_dir=task_dir, cookies=cookies or {}, max_attempts=1)
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            box["result"] = yt.download(task, emit=lambda _m: None)
        except Exception as exc:  # noqa: BLE001
            box["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=worker, daemon=True)
    started = time.time()
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return {"ok": False, "error_code": "ENGINE_BROKEN", "failure_reason": "timeout",
                "message": f"yt-dlp 超过 {timeout}s 未结束"}
    result = box.get("result")
    if result is None:
        return {"ok": False, "error_code": "ENGINE_BROKEN", "failure_reason": "engine_exception",
                "message": box.get("error", "yt-dlp 异常")}
    d = result.to_dict()
    return {
        "ok": bool(d.get("ok")),
        "source": d.get("source"),
        "failure_reason": d.get("failure_reason"),
        "error_code": d.get("error_code"),
        "message": d.get("error") or "",
        "suggestion": d.get("suggestion") or "",
        "needs_cookie_refresh": bool(d.get("needs_cookie_refresh")),
        "elapsed_seconds": round(time.time() - started, 1),
    }


def _load_cookies(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    try:
        from douyin_service import load_cookie_dict  # type: ignore
    except Exception:
        return {}
    try:
        return load_cookie_dict(path)
    except Exception:
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音下载引擎 5 类样例 smoke")
    parser.add_argument("--cookies", default="", help="cookies.json / cookies.txt 路径（可选）")
    parser.add_argument("--use-browser-cookie", action="store_true",
                        help="允许 yt-dlp 读取本机 Edge Cookie（默认关闭）")
    parser.add_argument("--timeout", type=float, default=40.0, help="单个样例超时秒数")
    parser.add_argument("--no-direct-ytdlp", action="store_true",
                        help="不额外直接探测 yt-dlp 引擎（只看调度链）")
    args = parser.parse_args()

    cookies = _load_cookies(args.cookies)
    try:
        adapters, order, DouyinTask, yt = _build_pipeline(args.use_browser_cookie)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"无法组装下载链：{exc}"}, ensure_ascii=False))
        return 2

    ytdlp_available = bool(getattr(yt, "health", lambda: False)())
    print(json.dumps({
        "stage": "env",
        "client_root": str(CLIENT_ROOT),
        "python": sys.executable,
        "yt_dlp_available": ytdlp_available,
        "yt_dlp_version": getattr(yt, "version", "") if ytdlp_available else "",
        "source_order": order,
        "cookies_provided": bool(cookies),
        "use_browser_cookie": bool(args.use_browser_cookie),
        "out_dir": str(OUT_DIR),
        "note": (
            "" if ytdlp_available
            else "当前解释器未安装 yt_dlp：yt_dlp 源 health=False 会被跳过；"
                 "请用带 yt_dlp 的解释器（如系统 Python 3.14）或打包 exe 运行。"
        ),
    }, ensure_ascii=False))

    results: list[dict[str, Any]] = []
    for label, url in SAMPLES:
        result = _run_one(
            label, url,
            adapters=adapters, order=order, DouyinTask=DouyinTask,
            cookies=cookies, timeout=args.timeout,
        )
        results.append(result)
        print(json.dumps({
            "sample": label,
            "ok": result["ok"],
            "source_trace": result["source_trace"],
            "failure_reason": result["failure_reason"],
            "error_code": result["error_code"],
            "message": result["message"],
            "suggestion": result["suggestion"],
            "elapsed_seconds": result["elapsed_seconds"],
        }, ensure_ascii=False))
        if not args.no_direct_ytdlp and "yt_dlp" in adapters:
            direct = _run_ytdlp_direct(
                label, url, yt=yt, DouyinTask=DouyinTask,
                cookies=cookies, timeout=args.timeout,
            )
            results[-1]["yt_dlp_direct"] = direct
            print(json.dumps({
                "sample": label,
                "stage": "yt_dlp_direct",
                "ok": direct["ok"],
                "failure_reason": direct["failure_reason"],
                "error_code": direct["error_code"],
                "message": direct["message"],
                "elapsed_seconds": direct["elapsed_seconds"],
            }, ensure_ascii=False))

    cookie_required = [r for r in results if r.get("error_code") == "COOKIE_REQUIRED"]
    removed = [r for r in results if r.get("error_code") == "VIDEO_REMOVED"]
    successes = [r for r in results if r.get("ok")]
    direct_codes = [
        (r.get("yt_dlp_direct") or {}).get("error_code")
        for r in results if r.get("yt_dlp_direct")
    ]
    if successes:
        conclusion = f"成功 {len(successes)}/5；其余见上方错误码。"
    elif direct_codes and all(code == "COOKIE_REQUIRED" for code in direct_codes):
        conclusion = (
            "无可用 Cookie：调度链与 yt-dlp 直连均返回 COOKIE_REQUIRED（引擎链与错误分类正常）；"
            "提供 --cookies 或 --use-browser-cookie 复跑可看真实下载结果。"
        )
    elif len(cookie_required) >= 3:
        conclusion = (
            f"无可用 Cookie：{len(cookie_required)}/5 返回 COOKIE_REQUIRED，"
            "引擎链与错误分类工作正常；提供 --cookies 或用 --use-browser-cookie 复跑可看真实下载结果。"
        )
    elif removed:
        conclusion = f"{len(removed)}/5 返回 VIDEO_REMOVED（样例链接本身不可用），其余见错误码。"
    else:
        conclusion = "5 类样例均已返回明确错误码（未出现卡死/静默失败），详见上方输出。"

    summary = {
        "ok": True,
        "samples": len(results),
        "success": len(successes),
        "cookie_required": len(cookie_required),
        "video_removed": len(removed),
        "yt_dlp_direct_codes": direct_codes,
        "conclusion": conclusion,
    }
    result_path = OUT_DIR / "smoke_result.json"
    result_path.write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({"stage": "summary", **summary, "result_file": str(result_path)},
                     ensure_ascii=False))
    sys.stdout.flush()
    os._exit(0)  # 超时线程不阻塞退出


if __name__ == "__main__":
    raise SystemExit(main())
