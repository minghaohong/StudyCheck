"""示例验证：演示多源降级机制是否有效（完全离线，本地假服务）。

场景：
  S1 主源 b_contract 成功            → 不降级，source=b_contract
  S2 b_contract 网络错误             → yt_dlp 不可用 → third_party 假服务成功（降级）
  S3 b_contract 视频不可用           → 不换源（video_unavailable）
  S4 b_contract cookie 缺失          → 尝试无需 Cookie 的 third_party 成功
  S5 全源失败                       → all_sources_failed
运行：python demo_verify.py
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from douyin_dl.engine.b_contract import BContractAdapter
from douyin_dl.engine.third_party import ThirdPartySourceAdapter
from douyin_dl.engine.yt_dlp_source import YtDlpSourceAdapter
from douyin_dl.scheduler import SourceScheduler
from douyin_dl.engine.base import DouyinTask


class FakeDouyinService:
    def __init__(self):
        self.verify_result = None

    def resolve_douyin_download_target(self, url):
        if self.verify_result is not None and not self.verify_result.get("ok"):
            return self.verify_result
        return {"ok": True, "url": url, "download_url": "https://www.douyin.com/video/123",
                "resolve_reason": "", "video_id": "123"}

    def verify_download_ready(self, url, cookies):
        return self.verify_result or {"ok": True, "title": "示例视频"}

    def download_learning_item(self, url, task_dir, cookies, emit, max_attempts=2):
        task_dir = Path(task_dir)
        task_dir.mkdir(parents=True, exist_ok=True)
        f = task_dir / "b_contract_video.mp4"
        f.write_bytes(b"demo")
        return {"ok": True, "engine": "douyin-downloader", "title": "示例视频",
                "files": [str(f)], "success_count": 1, "skipped_count": 0,
                "failed_count": 0, "attempts": 1, "cleaned_partial_files": []}


class _TPHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        # video_url 指向假服务自身（动态端口），使 download 阶段也可达
        video_url = f"http://127.0.0.1:{self.server.server_port}/video.mp4"
        body = json.dumps({"status": 0, "data": {"video_url": video_url}}).encode()
        self.wfile.write(body)


def _fake_yt_dlp_none():
    return None  # 模拟未安装 yt-dlp


def main():
    server = HTTPServer(("127.0.0.1", 0), _TPHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    tp_endpoint = f"http://127.0.0.1:{server.server_port}/parse"

    SAMPLE = "https://www.douyin.com/video/1234567890"
    out = Path("demo_downloads")

    def mk_sched(b_fake, yt=None):
        return SourceScheduler({
            "b_contract": BContractAdapter(ds=b_fake),
            "yt_dlp": YtDlpSourceAdapter(yt_dlp=yt),
            "third_party_api": ThirdPartySourceAdapter(endpoint=tp_endpoint, enabled=True),
        })

    cases = []

    # S1 主源成功
    b = FakeDouyinService()
    r = mk_sched(b).run(DouyinTask(url=SAMPLE, output_dir=out / "s1"), emit=lambda m: None)
    cases.append(("S1 b_contract 成功", r.ok, f"source={r.source}", r.source == "b_contract"))

    # S2 网络错误 → 降级 third_party
    b = FakeDouyinService()
    b.verify_result = {"ok": False, "failure_reason": "temporary_network_error",
                       "retryable": True, "needs_cookie_refresh": False,
                       "error": "网络异常", "suggestion": "重试"}
    r = mk_sched(b, yt=_fake_yt_dlp_none()).run(DouyinTask(url=SAMPLE, output_dir=out / "s2"), emit=lambda m: None)
    cases.append(("S2 主源网络错误→降级", r.ok, f"source={r.source} trace={r.source_trace}", r.source == "third_party_api"))

    # S3 视频不可用 → 不换源
    b = FakeDouyinService()
    b.verify_result = {"ok": False, "failure_reason": "video_unavailable",
                       "retryable": False, "needs_cookie_refresh": False,
                       "error": "视频失效", "suggestion": "换链接"}
    r = mk_sched(b).run(DouyinTask(url=SAMPLE, output_dir=out / "s3"), emit=lambda m: None)
    cases.append(("S3 视频不可用→不换源", not r.ok and r.failure_reason == "video_unavailable",
                  f"reason={r.failure_reason} trace={r.source_trace}",
                  r.source_trace == ["b_contract"]))

    # S4 cookie 缺失 → 无 Cookie 的源成功
    b = FakeDouyinService()
    b.verify_result = {"ok": False, "failure_reason": "cookie_missing",
                       "retryable": True, "needs_cookie_refresh": True,
                       "error": "缺 cookie", "suggestion": "导入"}
    r = mk_sched(b, yt=_fake_yt_dlp_none()).run(DouyinTask(url=SAMPLE, output_dir=out / "s4"), emit=lambda m: None)
    cases.append(("S4 cookie缺失→无Cookie源成功", r.ok, f"source={r.source}", r.source == "third_party_api"))

    # S5 全源失败
    b = FakeDouyinService()
    b.verify_result = {"ok": False, "failure_reason": "temporary_network_error",
                       "retryable": True, "needs_cookie_refresh": False, "error": "x"}
    r = mk_sched(b, yt=_fake_yt_dlp_none()).run(DouyinTask(url=SAMPLE, output_dir=out / "s5"), emit=lambda m: None)
    tp_off = SourceScheduler({
        "b_contract": BContractAdapter(ds=b),
        "yt_dlp": YtDlpSourceAdapter(yt_dlp=None),
        "third_party_api": ThirdPartySourceAdapter(enabled=False),  # 未配置
    })
    r = tp_off.run(DouyinTask(url=SAMPLE, output_dir=out / "s5"), emit=lambda m: None)
    cases.append(("S5 全源失败", not r.ok and r.failure_reason == "all_sources_failed",
                  f"reason={r.failure_reason} trace={r.source_trace}",
                  r.failure_reason == "all_sources_failed"))

    server.shutdown()
    print("=" * 72)
    print("多源降级机制 · 示例验证报告（完全离线）")
    print("=" * 72)
    all_ok = True
    for name, passed, detail, _ in cases:
        mark = "PASS" if passed else "FAIL"
        all_ok = all_ok and passed
        print(f"[{mark}] {name}\n       {detail}")
    print("=" * 72)
    print(f"结果：{sum(1 for _, p, _, _ in cases if p)}/{len(cases)} 通过 → {'机制有效' if all_ok else '机制存在缺陷'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
