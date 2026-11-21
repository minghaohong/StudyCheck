"""v0.12.0 学生端四条新流程的静态契约（2026-11-20）。

这一轮从 0.3.2 老版本搬了四件事，每一件都必须「能用」，不能只摆个样子：

1. **首启引导**：四步卡片，每步状态来自 /api/state 的真实口径，主按钮直接执行
   下一件没做的事；只弹一次。
2. **番茄钟前移 + 完成提醒**：完成阶段不再静默切走，而是停下来给两个出口。
3. **首屏提交前检查**：状态与作业页同源（/api/submit-readiness），一键跳到提交区。
4. **提交前自评**：随 /api/self-check 上云，落进 extra.student_self_assessment，
   教师端详情页能读到。

本用例不启动服务、不执行 JS，只对当前工作区源码做结构断言：以后有人把这些
片段删掉或改坏（尤其是「按钮留着但事件没接」这种），测试会立刻变红。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent            # 03_前端
PROJECT = ROOT.parent                                     # 仓库根
INDEX = ROOT / "web_ui_probe" / "index.html"
APP_JS = ROOT / "web_ui_probe" / "app.js"
POMODORO = ROOT / "web_ui_probe" / "pomodoro.js"
ACTIONS = ROOT / "web_desktop" / "actions.py"
REPORT_STORE = ROOT / "storage" / "report_store.py"
DETAIL_TEMPLATE = (
    PROJECT / "02_后端" / "homework_web" / "templates" / "dashboard" / "submission_detail.html"
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---- 1. 首启引导 ---------------------------------------------------------


def test_onboard_dialog_has_four_real_steps():
    html = _read(INDEX)
    assert 'id="onboardDialog"' in html, "首启引导弹窗被删了"
    for step in ("identity", "task", "study", "submit"):
        assert f'data-step="{step}"' in html, f"引导步骤 {step} 缺失"
    assert 'id="onboardLater"' in html and 'id="onboardNext"' in html, "引导缺两个出口按钮"


def test_onboard_state_is_driven_by_real_data_and_shown_once():
    js = _read(APP_JS)
    assert "function onboardProgress" in js, "引导状态计算函数缺失"
    # 四步必须从 /api/state 的真实字段判断，不能写死成「全部已完成」。
    for token in ("student_name", "school_name", "items.length", "completed_count", "cloud_status"):
        assert token in js, f"引导状态没有读取真实字段：{token}"
    assert "ONBOARD_KEY" in js and "markOnboardSeen" in js, "引导缺「只弹一次」的本地标记"
    assert "maybeShowOnboard()" in js, "引导没有被调用，等于不存在"


# ---- 2. 番茄钟前移与完成提醒 ---------------------------------------------


def test_focus_studio_is_moved_above_task_center():
    html = _read(INDEX)
    focus_at = html.index('class="panel focus-studio"')
    task_center_at = html.index('class="panel smart-task-center"')
    assert focus_at < task_center_at, "番茄钟必须排在智能任务中心之前（首屏可见）"


def test_pomodoro_completion_offers_next_actions():
    html = _read(INDEX)
    js = _read(POMODORO)
    assert 'id="focusDoneCard"' in html, "完成提醒卡缺失"
    assert 'id="focusDonePrimary"' in html and 'id="focusDoneSecondary"' in html, "完成卡缺两个出口"
    assert "function showDoneCard" in js, "pomodoro.js 没有完成卡逻辑"
    assert "showDoneCard(finished" in js, "completeStage 没有调用完成卡"
    # 提示音失败必须说出来，不能静默吞掉
    assert "提示音暂不可用" in js, "提示音失败没有可读提示"


# ---- 3. 首屏提交前检查 ---------------------------------------------------


def test_home_readiness_card_is_present_and_wired():
    html = _read(INDEX)
    js = _read(APP_JS)
    assert 'id="homeReadiness"' in html, "首屏就绪卡缺失"
    assert 'id="homeReadinessGo"' in html, "首屏就绪卡缺「去提交页」"
    assert "function renderHomeReadiness" in js, "首屏就绪卡没有渲染函数"
    # 必须同步自真实的 readiness 渲染，而不是自己另算一套口径
    assert "renderHomeReadiness(data)" in js, "renderReadiness 没有同步首屏卡"
    assert "renderHomeReadiness(null)" in js, "未选学习日时首屏卡没有回退态"


# ---- 4. 提交前自评（前端 → 上传载荷 → 教师端） ---------------------------


def test_self_assessment_dialog_and_payload():
    html = _read(INDEX)
    js = _read(APP_JS)
    assert 'id="selfAssessDialog"' in html, "自评弹窗缺失"
    assert 'id="selfAssessmentInput"' in html, "自评输入框缺失"
    assert "function askSelfAssessment" in js, "自评弹窗没有交互函数"
    # 关键：自评要真的进请求体，不能只在界面上收集
    assert "self_assessment: assessment" in js, "/api/self-check 没有携带 self_assessment"


def test_self_assessment_reaches_upload_payload():
    actions = _read(ACTIONS)
    store = _read(REPORT_STORE)
    assert "self_assessment: str = \"\"" in actions, "run_self_check 没有接收自评参数"
    assert 'result["student_self_assessment"]' in actions, "自评没有写进自查结果"
    assert '"student_self_assessment"' in store, "上传载荷 extra 里没有自评字段"


def test_teacher_detail_shows_self_assessment_or_says_missing():
    template = _read(DETAIL_TEMPLATE)
    assert "record.student_self_assessment" in template, "教师端详情页没有显示学生自评"
    assert "学生未填写自评" in template, "学生没写时没有明确说「未填写」"
