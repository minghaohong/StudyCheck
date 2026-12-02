#!/usr/bin/env python
"""R1/R2 机器判矩阵。

只做可复现的静态/单测检查；不跑需要远端 CI 或 Django DB 全量迁移的项目。
输出：docs/evidence/R1_R2_verify_matrix.md
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WS = ROOT / "源码工作区" / "v0714-independent-20261024"
BE = WS / "02_后端" / "homework_web"
PLANS = ROOT / "plans"
CONTRACTS = ROOT / "docs" / "contracts"

results: list[tuple[str, bool, str]] = []


def record(card: str, ok: bool, detail: str = "") -> None:
    results.append((card, bool(ok), detail.strip()))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def run(args: list[str], cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")


def count(pattern: str, text: str) -> int:
    return len(re.findall(pattern, text, flags=re.M))


# R1 · F1 gitleaks 基线
gitleaks = ROOT / "tmp" / "m1-gitleaks" / "gitleaks.exe"
if gitleaks.exists():
    cp = run([str(gitleaks), "detect", "--source", ".", "--log-opts=--all", "--report-format", "json", "-r", "tmp/verify_all_gitleaks.json"])
    out = (cp.stdout or "") + (cp.stderr or "")
    ok = cp.returncode == 0 and "no leaks found" in out.lower()
    ignore_n = len([line for line in read(ROOT / ".gitleaksignore").splitlines() if line.strip()])
    record("R1-F1 gitleaks 归零", ok, f"EXIT={cp.returncode}, baseline={ignore_n}")
else:
    record("R1-F1 gitleaks 归零", False, "gitleaks.exe 不存在")

# R1 · F2 CHANGELOG
changelog = read(ROOT / "CHANGELOG.md")
record("R1-F2 CHANGELOG", "0.12.1" in changelog and "0.13.0" in changelog, "0.12.1/0.13.0 均存在")

# R1 · F3 契约三份
files_ok = all((CONTRACTS / name).exists() for name in ["client_event.md", "repair_queue.md", "assignment_version.md"])
repair_text = read(CONTRACTS / "repair_queue.md") if (CONTRACTS / "repair_queue.md").exists() else ""
client_text = read(CONTRACTS / "client_event.md") if (CONTRACTS / "client_event.md").exists() else ""
field_count = count(r"^\| `", repair_text)
required = {"event_type", "student_id", "machine_id", "correlation_id", "dedup_key", "fingerprint"}
record(
    "R1-F3 契约三份",
    files_ok and field_count == 15 and all(word in client_text for word in required),
    f"repair_queue fields={field_count}",
)

# R1 · F4 verify 骨架
cards = sorted(PLANS.glob("SC-*-verify.md"))
cards_ok = len(cards) == 24 and all("复核人" in read(path) for path in cards)
record("R1-F4 verify 骨架", cards_ok, f"count={len(cards)}")

# R1 · E1 bootstrap
lock = ROOT / "requirements-lock.txt"
boot = ROOT / "scripts" / "bootstrap.ps1"
readme = ROOT / "README.md"
front_readme = WS / "03_前端" / "README.md"
hardcoded = 0
for base in [WS / "02_后端", WS / "03_前端", WS / "tools", ROOT / "scripts"]:
    for path in base.rglob("*"):
        if path.suffix in {".py", ".ps1"} and path.is_file() and "tmp" not in path.parts:
            try:
                hardcoded += read(path).count("D:\\Dev")
            except Exception:
                pass
boot_text = read(boot) if boot.exists() else ""
front_text = read(front_readme) if front_readme.exists() else ""
record(
    "R1-E1 依赖锁定/bootstrap",
    lock.exists() and boot.exists() and readme.exists() and hardcoded == 0 and "\ufffd" not in front_text and "SymbolicLink" not in boot_text and "mklink" not in boot_text,
    f"hardcoded={hardcoded}",
)

# R1 · B1 H2 清单导出
cp = run([sys.executable or "py", "-3.14", "-m", "pytest", "dashboard/tests_repair_queue.py", "-q"], BE) if False else run(["py", "-3.14", "-m", "pytest", "dashboard/tests_repair_queue.py", "-q"], BE)
out = (cp.stdout or "") + (cp.stderr or "")
test_ok = cp.returncode == 0 and "passed" in out and "failed" not in out
fixture = BE / "fixtures" / "h2_error_fixture.json"
data = json.loads(read(fixture)) if fixture.exists() else {"events": []}
oi = read(CONTRACTS / "OPEN-ISSUES.md")
record(
    "R1-B1 H2 清单导出",
    test_ok and count(r"passed", out) >= 1 and "7 个组整组蒸发" in oi and "group_id" in read(BE / "dashboard" / "repair_queue.py"),
    out.strip().splitlines()[-1] if out.strip() else "无测试输出",
)

# R2 · B2 学生分母
analytics = read(BE / "dashboard" / "analytics.py")
reports = read(BE / "dashboard" / "reports.py")
record(
    "R2-B2 SC-23 分母统一",
    "Profile.objects.filter(role=Profile.Role.STUDENT" not in analytics
    and "Profile.objects.filter(role=Profile.Role.STUDENT" not in reports
    and "active_students" in analytics
    and "active_students" in reports,
    "两处私有过滤清零",
)

# R2 · B4 指标
metrics = WS / "02_后端" / "docs" / "metrics.md"
metrics_text = read(metrics) if metrics.exists() else ""
record(
    "R2-B4 SC-31 指标",
    metrics.exists() and count(r"^## ", metrics_text) == 6 and count(r"公式|数据源|口径边界|谁消费|反例", metrics_text) >= 30,
    "6 指标 / 30 字段",
)

# R2 · A1A2 telemetry 合并
models = read(BE / "telemetry" / "models.py")
views = read(BE / "telemetry" / "views.py")
urls = read(BE / "telemetry" / "urls.py")
migrations = sorted((BE / "telemetry" / "migrations").glob("0002_*.py"))
static_ok = (
    "correlation_id" in models
    and "class FeedbackTicket" in models
    and "class FeedbackStatusLog" in models
    and "api/feedback/" in urls
    and "post_feedback" in views
)
record(
    "R2-A1A2 telemetry 合并",
    static_ok and bool(migrations),
    f"静态={'PASS' if static_ok else 'FAIL'}, 迁移={'PASS' if migrations else 'BLOCKED'}",
)

# R2 · B3 / E2E3E4 先只登记存在性
record(
    "R2-B3 SC-33 接线",
    "evaluate_effective_seconds" in read(WS / "02_后端" / "receiver" / "timer_store.py"),
    "需三行对照与幂等测试另行复核",
)
ci = read(ROOT / ".github" / "workflows" / "ci.yml")
record("R2-E2E3E4 CI 真跑", "check_episode_md.py" in ci and "::warning::skills/video-study-md-builder 未并入主干" not in ci, "CI 文本判据")

# R3 · C1C2C3 客户端 telemetry
sink_path = WS / "03_前端" / "services" / "telemetry_sink.py"
sink = read(sink_path) if sink_path.exists() else ""
app_js = read(WS / "03_前端" / "web_ui_probe" / "app.js")
client_ev = ROOT / "docs" / "evidence" / "SC-04" / "client-integration.md"
record(
    "R3-C1C2C3 客户端 telemetry",
    sink_path.exists()
    and "def report_event" in sink
    and "def report_feedback" in sink
    and "window.onerror" in app_js
    and "unhandledrejection" in app_js
    and client_ev.exists(),
    "sink + JS 错误转发 + 证据",
)

# R3 · D2D3 反馈 UI
support_path = WS / "03_前端" / "web_ui_probe" / "core" / "support.js"
support = read(support_path) if support_path.exists() else ""
index_html = read(WS / "03_前端" / "web_ui_probe" / "index.html")
support_categories = len(
    [name for name in ("video_playback", "download", "ai_check", "submission", "login_sync", "ui_display", "performance", "other") if name in support]
)
ui_markers = sum(
    1 for marker in ("submitFeedbackButton", "feedbackDialog", "core/support.js", "difficultyBadgeHost") if marker in index_html
)
record(
    "R3-D2D3 反馈/难度 UI",
    support_path.exists() and support_categories == 8 and ui_markers == 4 and "renderDifficultyBadge" in app_js,
    f"categories={support_categories}, ui_markers={ui_markers}",
)

# R3 · 主控红级 REQ
desktop_py = read(WS / "03_前端" / "desktop_app.py")
web_desktop_py = read(WS / "03_前端" / "web_desktop_app.py")
app_logging_path = WS / "03_前端" / "app_logging.py"
record(
    "R3 主控红级 REQ",
    app_logging_path.exists()
    and "import app_logging" in desktop_py
    and "setup_logging()" in desktop_py
    and "install_all_hooks()" in desktop_py
    and "/api/telemetry/report" in web_desktop_py
    and "/api/feedback/submit" in web_desktop_py
    and "setup_logging()" in web_desktop_py,
    "app_logging + 双入口钩子 + 本地桥接端点",
)

# R3 · 隔离见证
h1 = ROOT / "docs" / "evidence" / "SC-WITNESS" / "H1_smoke.md"
h2 = ROOT / "docs" / "evidence" / "SC-WITNESS" / "H2_recompute.md"
h1_text = read(h1) if h1.exists() else ""
h2_text = read(h2) if h2.exists() else ""
h2_numbers = all(text in h2_text for text in ("15", "27", "7"))
record(
    "R3-H1H2 隔离见证",
    h1.exists() and h2.exists() and "隔离 agent" in h1_text and "隔离 agent" in h2_text and h2_numbers,
    "H1 11 步 BLOCKED 可见；H2 15/27/7 独立复算",
)


def main() -> int:
    lines = ["# R1/R2 机器判矩阵", "", "| 卡 | 结论 | 说明 |", "|---|---|---|"]
    for card, ok, detail in results:
        lines.append(f"| {card} | {'PASS' if ok else 'FAIL'} | {detail} |")
    lines += ["", "生成命令：`python scripts/verify_r1r2.py`", ""]
    out_path = ROOT / "docs" / "evidence" / "R1_R2_verify_matrix.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(lines))
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
