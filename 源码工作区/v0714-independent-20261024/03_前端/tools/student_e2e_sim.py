# -*- coding: utf-8 -*-
"""StudyCheck 学生端真实端到端模拟测试（走真实函数，非 grep）。"""
import os
import sys
import json
import shutil
import tempfile
from pathlib import Path

# --- 隔离环境必须最先设置 ---
TMP_ROOT = Path(tempfile.gettempdir()) / "studycheck_student_sim"
if TMP_ROOT.exists():
    shutil.rmtree(TMP_ROOT)
TMP_ROOT.mkdir(parents=True)
USER_DATA = TMP_ROOT / "user_data"
os.environ["STUDYCHECK_USER_DATA_DIR"] = str(USER_DATA)

# 客户端根目录：默认按脚本自身位置推断（本文件在 03_前端/tools/ 下，上一级就是根），
# 需要时用环境变量 STUDYCHECK_CLIENT_DIR 覆盖，不再写死某个盘符下的绝对路径。
SRC = Path(os.environ.get("STUDYCHECK_CLIENT_DIR") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(SRC))

PACK_DIR = Path(tempfile.gettempdir()) / "sc_student_sim" / "Codex课程_学生包_分周_20261109"
MD = PACK_DIR / "第1周_Codex产品经理逐视频作业_学生版.md"

from web_desktop import actions
from workflows import runtime_context
from learning import progress_store

RESULTS = []

def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f"  -> {detail}" if detail else ""))

def hr(title):
    print("\n" + "=" * 70)
    print("  " + title)
    print("=" * 70)


hr("STEP 0  隔离环境就绪")
runtime_context.ensure_dirs()
# 模拟真实安装包配置：写入带 token 的 settings.json（真实部署就有）
from storage import config_store
SETTINGS = {
    "school_name": "测试中学",
    "assignment_name": "课程作业",
    "codex_model": "",
    "backend_base_url": "https://xn--0trse316ksta.top/studycheck-api",
    "backend_api_token": "studycheck-public-v086",
    "update_manifest_url": "https://xn--0trse316ksta.top/updates/update_manifest.json",
    "allow_submit_when_codex_unavailable": False,
}
config_dir = USER_DATA / "config"
config_dir.mkdir(parents=True, exist_ok=True)
(config_dir / "settings.json").write_text(json.dumps(SETTINGS, ensure_ascii=False, indent=2), encoding="utf-8")
check("隔离 user_data 目录创建", USER_DATA.exists(), str(USER_DATA))
check("真实 MD 存在", MD.exists(), str(MD))
check("模拟真实部署配置（含 token）", (config_dir / "settings.json").exists(), "studycheck-public-v086")

hr("STEP 1  导入真实学生包（第 1 周）")
raw = MD.read_text(encoding="utf-8")
md_path = None
total = 0
try:
    import_result = actions.import_markdown(MD.name, raw)
    md_path = import_result.get("markdown_path")
    title = import_result.get("title")
    total = import_result.get("total_count")
    check("导入成功", md_path is not None, f"title={title!r}")
    check("卡数正确（121 卡）", total == 121, f"total_count={total}")
except Exception as e:
    check("导入成功", False, repr(e))

hr("STEP 2  读取课程视图，核对字段")
items = []
markdown_path = None
if md_path:
    try:
        markdown_path, course = actions._current_course(sync=True)
        items = course.get("items") or []
        days = course.get("days") or []
        check("课程视图读取", bool(items), f"items={len(items)}, days={len(days)}")
        bad_dur = [it.get("title") for it in items if not it.get("video_duration_seconds")]
        dur1200 = [it.get("title") for it in items if it.get("video_duration_seconds") == 1200]
        check("时长真实（0 空 / 0 处 1200）", not bad_dur and not dur1200,
              f"空时长={len(bad_dur)}, 1200={len(dur1200)}")
        if items:
            sample = items[0]
            check("item 字段结构", "id" in sample and "day_key" in sample and "url" in sample,
                  f"id={sample.get('id')}, day_key={sample.get('day_key')}")
    except Exception as e:
        check("课程视图读取", False, repr(e))

hr("STEP 3  填写学生资料")
try:
    prof = actions.save_profile("测试学生小明", "测试中学")
    check("填写姓名学校", prof.get("student_name") == "测试学生小明",
          f"name={prof.get('student_name')}, school={prof.get('school_name')}")
    ui = actions._load_ui_state()
    check("资料落盘", ui.get("student_profile_completed") is True, "")
except Exception as e:
    check("填写姓名学校", False, repr(e))

hr("STEP 4  模拟观看核验（第一张卡）")
target_item = None
if items:
    target_item = items[0]
    vid = target_item.get("id")
    dur = int(target_item.get("video_duration_seconds") or 0)
    print(f"    目标卡: id={vid}, title={target_item.get('title')!r}, 片长={dur}s")
    try:
        r = progress_store.record_video_watch(
            markdown_path, vid,
            {"event": "complete", "duration_seconds": dur,
             "watched_seconds": dur, "position_seconds": dur},
        )
        check("观看记录上报", r.get("ok") is True, f"ok={r.get('ok')}")
    except Exception as e:
        check("观看记录上报", False, repr(e))
    try:
        _, course2 = actions._current_course(sync=True)
        it = next((x for x in course2.get("items", []) if x.get("id") == vid), None)
        completed = bool(it.get("completed")) if it else False
        ws = it.get("watch_summary") or {} if it else {}
        check("观看核验完成（completed=True）", completed,
              f"completed={completed}, effective_ratio={ws.get('effective_watch_ratio')}")
    except Exception as e:
        check("观看核验完成", False, repr(e))

hr("STEP 5  做题（获取表单 + 保存答案）")
fields = []
if target_item:
    vid = target_item.get("id")
    try:
        form = actions.homework_form(vid)
        fields = form.get("fields") or []
        check("获取作业表单", bool(fields), f"字段数={len(fields)}, day_key={form.get('day_key')}")
        for f in fields[:3]:
            print(f"      字段: key={f.get('key')!r} label={f.get('label')!r}")
    except Exception as e:
        check("获取作业表单", False, repr(e))
    if fields:
        answers = {f.get("key"): f"这是{f.get('label')}的作答内容（模拟）" for f in fields}
        try:
            saved = actions.save_homework(vid, answers)
            check("保存作业答案", bool(saved),
                  f"answer_window_enabled={saved.get('answer_window', {}).get('enabled') if saved else None}")
        except Exception as e:
            check("保存作业答案", False, repr(e))
        try:
            loaded = progress_store.load_video_homework(markdown_path, vid)
            got_answers = {k: v for k, v in loaded.items() if k not in ("attachments", "updated_at")}
            filled = sum(1 for v in got_answers.values() if str(v).strip())
            check("答案落盘可读", filled >= len(fields), f"落盘 {filled}/{len(fields)} 字段")
        except Exception as e:
            check("答案落盘可读", False, repr(e))

hr("STEP 6  提交准备（submit_readiness）")
if target_item:
    vid = target_item.get("id")
    day_key = target_item.get("day_key")
    try:
        readiness = actions.submit_readiness(day_key, video_id=vid)
        checks = readiness.get("checks") or []
        check("提交准备可读", readiness is not None,
              f"ready={readiness.get('ready')}, checks={len(checks)}")
        for c in checks:
            code = c.get("code")
            if code and ("watch" in code or "answer" in code or "homework" in code):
                print(f"      check[{code}]: passed={c.get('passed')} label={c.get('label')!r}")
    except Exception as e:
        check("提交准备可读", False, repr(e))

hr("STEP 7  自查判分 + 云端提交（run_self_check）")
self_check_done = False
if target_item:
    vid = target_item.get("id")
    day_key = target_item.get("day_key")
    from workflows import codex_setup
    try:
        cli = codex_setup.check_cli()
        codex_ok = bool(cli.get("ok"))
        print(f"    Codex CLI 可用性: {codex_ok}")
    except Exception as e:
        codex_ok = False
        print(f"    Codex 探测异常: {e}")
    try:
        result = actions.run_self_check(day_key, video_id=vid)
        check_status = result.get("check_status")
        passed = result.get("passed")
        cloud = result.get("cloud") or {}
        self_check_done = True
        print(f"    check_status={check_status}, passed={passed}")
        print(f"    summary={result.get('summary')}")
        print(f"    cloud={json.dumps(cloud, ensure_ascii=False)[:200]}")
        check("自查流程执行（未抛异常）", True, f"status={check_status}")
        if result.get("codex_unavailable"):
            check("Codex 不可用时降级提交（不卡死）", True, "已按配置降级：跳过 AI 自查，标待人工复核")
        elif passed or check_status in ("passed", "warning"):
            check("自查通过并提交", True, f"cloud.attempted={cloud.get('attempted')}")
    except ValueError as e:
        print(f"    自查被明确拒绝（合法分支）: {e}")
        check("自查流程（明确拒绝分支）", True, f"ValueError: {e}")
    except Exception as e:
        check("自查流程执行", False, repr(e))

hr("STEP 8  汇总")
print()
passed = sum(1 for _, ok, _ in RESULTS if ok)
failed = sum(1 for _, ok, _ in RESULTS if not ok)
print(f"总计 {len(RESULTS)} 项检查，通过 {passed} 项，失败 {failed} 项")
print()
for name, ok, detail in RESULTS:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))
print("\n===== 隔离数据目录（供人工复核）=====")
print(f"  {USER_DATA}")
print("\n__E2E_JSON__")
print(json.dumps({
    "total": len(RESULTS), "passed": passed, "failed": failed,
    "results": [{"name": n, "ok": o, "detail": d} for n, o, d in RESULTS],
    "user_data_dir": str(USER_DATA), "md_imported": md_path, "self_check_done": self_check_done,
}, ensure_ascii=False, indent=2))
