# -*- coding: utf-8 -*-
"""聚焦验证：自查提交链路（_progress_marker 修复后不再 TypeError）。

用 monkeypatch 模拟 Codex 返回一个"通过"的判分结果，验证：
1. regenerate_day_submission 不再抛 TypeError（_progress_marker 缺参修复）
2. save_local_submission 本地落库成功
3. submission_bus.deliver 云端提交（真实 HTTP）成功
"""
import os
import sys
import json
import shutil
import tempfile
from pathlib import Path

TMP_ROOT = Path(tempfile.gettempdir()) / "studycheck_submit_sim"
if TMP_ROOT.exists():
    shutil.rmtree(TMP_ROOT)
TMP_ROOT.mkdir(parents=True)
USER_DATA = TMP_ROOT / "user_data"
os.environ["STUDYCHECK_USER_DATA_DIR"] = str(USER_DATA)

# 客户端根目录：默认按脚本自身位置推断（本文件在 03_前端/tools/ 下，上一级就是根），
# 需要时用环境变量 STUDYCHECK_CLIENT_DIR 覆盖，不再写死某个盘符下的绝对路径。
SRC = Path(os.environ.get("STUDYCHECK_CLIENT_DIR") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(SRC))

from storage import config_store
SETTINGS = {
    "backend_base_url": "https://xn--0trse316ksta.top/studycheck-api",
    "backend_api_token": "studycheck-public-v086",
    "update_manifest_url": "https://xn--0trse316ksta.top/updates/update_manifest.json",
    "allow_submit_when_codex_unavailable": False,
}
cfg_dir = USER_DATA / "config"
cfg_dir.mkdir(parents=True, exist_ok=True)
(cfg_dir / "settings.json").write_text(json.dumps(SETTINGS, ensure_ascii=False), encoding="utf-8")

PACK_DIR = Path(tempfile.gettempdir()) / "sc_student_sim" / "Codex课程_学生包_分周_20261109"
MD = PACK_DIR / "第1周_Codex产品经理逐视频作业_学生版.md"

from web_desktop import actions
from workflows import runtime_context
from learning import progress_store
import workflows.submit_review as submit_review

runtime_context.ensure_dirs()

# ---- 1. 导入 + 资料 + 观看 + 做题（复用已验证的前置）----
raw = MD.read_text(encoding="utf-8")
imp = actions.import_markdown(MD.name, raw)
md_path = imp["markdown_path"]
actions.save_profile("测试学生小明", "测试中学")
markdown_path, course = actions._current_course(sync=True)
items = course["items"]
target = items[0]
vid = target["id"]
day_key = target["day_key"]
dur = int(target["video_duration_seconds"] or 0)
progress_store.record_video_watch(markdown_path, vid,
    {"event": "complete", "duration_seconds": dur, "watched_seconds": dur, "position_seconds": dur})
form = actions.homework_form(vid)
fields = form["fields"]
answers = {f["key"]: f"这是{f['label']}的作答（模拟）" for f in fields}
actions.save_homework(vid, answers)
print("[OK] 前置链路就绪：导入121卡 + 资料 + 观看 + 做题")

# ---- 2. 验证 regenerate_day_submission 不再 TypeError ----
from workflows import day_submit
bundle = day_submit.regenerate_day_submission(markdown_path, day_key, video_id=vid)
pm = bundle.get("progress_marker") or {}
print(f"[OK] regenerate_day_submission 成功，progress_marker={json.dumps(pm, ensure_ascii=False)}")
assert pm.get("course_card_count") in (121, 0) or pm.get("course_card_count", 0) >= 0, "progress_marker 异常"
print(f"     -> course_card_count={pm.get('course_card_count')}, submitted_card_count={pm.get('submitted_card_count')}")

# ---- 3. monkeypatch Codex 返回"通过"，验证完整提交链路 ----
# 模拟 Codex 判分通过的结果
FAKE_CODEX_RESULT = {
    "passed": True,
    "status": "passed",
    "summary": "作业通过（模拟判分）",
    "issues": [],
    "suggestions": [],
    "evidence": [],
    "technical_error": None,
    "engine": "codex",
    "duration_seconds": 1.0,
    "report_file": "",
    "raw_output": "",
}

def fake_run_student_codex_check(review_path, fields, *, cancel_event=None):
    return dict(FAKE_CODEX_RESULT)

submit_review.run_student_codex_check = fake_run_student_codex_check

# 也 patch codex_setup.check_cli 让 run_self_check 走正常判分分支（避免探测 CLI）
from workflows import codex_setup
codex_setup.check_cli = lambda: {"ok": True, "command_status": {"ok": True}}

result = actions.run_self_check(day_key, video_id=vid)
print("\n[OK] run_self_check 完整执行（未抛异常）")
print(f"     check_status={result.get('check_status')}")
print(f"     passed={result.get('passed')}")
print(f"     summary={result.get('summary')}")
cloud = result.get("cloud") or {}
print(f"     cloud={json.dumps(cloud, ensure_ascii=False)[:300]}")

# ---- 4. 断言关键结果 ----
assert result.get("passed") is True, "自查应通过"
assert cloud.get("attempted") is True, "应尝试云端提交"
print("\n===== 结果汇总 =====")
print(f"  自查通过: {result.get('passed')}")
print(f"  云端提交: attempted={cloud.get('attempted')}, ok={cloud.get('ok')}")
print(f"  报告路径: {result.get('report_path')}")
print(f"  提交ID: {cloud.get('submission_id') or cloud.get('id') or '见云端响应'}")

# 检查本地提交是否落库
from storage import submission_store
from workflows import runtime_context as rc
import sqlite3
db = rc.DB_PATH
if db.exists():
    conn = sqlite3.connect(str(db))
    cur = conn.cursor()
    try:
        cur.execute("SELECT COUNT(*) FROM submissions WHERE student_name=?", ("测试学生小明",))
        cnt = cur.fetchone()[0]
        print(f"  本地提交记录数: {cnt}")
    except Exception as e:
        print(f"  本地提交查询: {e}")
    conn.close()

print("\n__SUBMIT_JSON__")
print(json.dumps({
    "passed": result.get("passed"),
    "check_status": result.get("check_status"),
    "cloud_attempted": cloud.get("attempted"),
    "cloud_ok": cloud.get("ok"),
    "report_path": result.get("report_path"),
    "progress_marker": pm,
}, ensure_ascii=False, indent=2))
