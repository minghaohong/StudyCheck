# SC-24 界面补齐 REQ（R3 / T-D2D3）

> 提交人：r3-ui（T-D2D3）｜日期：2026-12-01｜分支：`release/0.13.0`
> 性质：本文件只写 REQ，**未改任何红级文件**。以下 4 段 old/new 均为 `03_前端/web_ui_probe/index.html` 的精确原文，主控可直接据此替换。
> 配套非红级改动已落盘：`03_前端/web_ui_probe/core/support.js`（新建）、`03_前端/web_ui_probe/app.js`（末尾追加 `renderDifficultyBadge()`）。
> 反馈提交复用 `telemetry_sink.report_feedback()`：前端只组装契约 §5 字段并调用本地桥/端点，令牌、队列、脱敏、429 退避全在 Python sink。

---

## 1. 顶栏「更多」抽屉：新增「提交反馈」按钮

**插入点**：`index.html` 第 85 行，`.topbar-more-menu` 内，紧接 `#topRepairButton` 之后。

**old**（原文片段，精确匹配）：

```html
<button type="button" class="secondary small health-shortcut" id="topRepairButton" title="打开数据体检，选择重新体检或修复" aria-controls="repairPanel"><span aria-hidden="true">✚</span><span class="health-shortcut-label">体检修复</span></button><button class="secondary small" id="updateButton">检查更新</button>
```

**new**：

```html
<button type="button" class="secondary small health-shortcut" id="topRepairButton" title="打开数据体检，选择重新体检或修复" aria-controls="repairPanel"><span aria-hidden="true">✚</span><span class="health-shortcut-label">体检修复</span></button><button type="button" class="secondary small" id="submitFeedbackButton" title="提交使用反馈；不会附带作答正文、隐藏评分块或凭据"><span aria-hidden="true">✎</span>提交反馈</button><button class="secondary small" id="updateButton">检查更新</button>
```

**对应 JS 监听器**（已在 `core/support.js` 实现，无需主控再写）：`#submitFeedbackButton` → `StudyCheckFeedback.open()`。

---

## 2. 反馈弹窗 DOM：在 toast 之前插入 dialog

**插入点**：`index.html` 第 507–509 行，论文报告弹窗结束之后、`<div class="toast">` 之前。

**old**（原文片段，精确匹配）：

```html
    <div class="dialog-actions"><button type="button" class="secondary" id="thesisReportCopy">复制全文</button><button class="primary" value="done">关闭</button></div>
  </form></dialog>
  <div class="toast" id="toast" role="status"></div>
```

**new**：

```html
    <div class="dialog-actions"><button type="button" class="secondary" id="thesisReportCopy">复制全文</button><button class="primary" value="done">关闭</button></div>
  </form></dialog>
  <dialog id="feedbackDialog" aria-labelledby="feedbackDialogTitle">
    <form id="feedbackForm" method="dialog">
      <div class="dialog-head"><div><p class="eyebrow">FEEDBACK</p><h2 id="feedbackDialogTitle">提交反馈</h2></div><button type="button" class="icon-button" id="feedbackCancelButton" value="cancel">×</button></div>
      <p class="dialog-copy">反馈只带定位信息（版本、任务编号、集号、当前页面），不会附带作答正文、隐藏评分块或凭据。未登录也能提交。</p>
      <label>反馈分类<select id="feedbackCategory">
        <option value="video_playback">视频播放</option>
        <option value="download">下载与文件</option>
        <option value="ai_check">AI 自查</option>
        <option value="submission">作业提交</option>
        <option value="login_sync">登录与同步</option>
        <option value="ui_display">界面显示</option>
        <option value="performance">卡顿与性能</option>
        <option value="other">其他</option>
      </select></label>
      <label>问题描述<textarea id="feedbackContent" rows="5" maxlength="2000" placeholder="简单描述你遇到的问题，可留空（只带上下文也算有效反馈）"></textarea></label>
      <p class="feedback-status" id="feedbackStatus" role="status" aria-live="polite"></p>
      <div class="dialog-actions"><button type="button" class="secondary" id="feedbackCancelButtonBottom">取消</button><button type="submit" class="primary" id="feedbackSubmitButton">提交反馈</button></div>
    </form>
  </dialog>
  <div class="toast" id="toast" role="status"></div>
```

> 注：`method="dialog"` 下提交按钮的 `type="submit"` 会被 `submitFeedback()` 的 `preventDefault()` 截住，弹窗不自动关闭；成功/失败均在 `#feedbackStatus` 与 `#toast` 可见提示。`#feedbackCancelButtonBottom` 如主控需要可一并绑到 `StudyCheckFeedback.close()`，非必需。

---

## 3. script 引用：在 app.js 之后加载 support.js

**插入点**：`index.html` 第 517–519 行。`core/support.js` 复用 `app.js` 的全局 `api()` / `showToast()`，必须排在 `app.js` 之后。

**old**（原文片段，精确匹配）：

```html
  <script src="core/review.js?v=20261120-v016"></script>
  <script src="app.js?v=20261120-v016"></script>  <link rel="stylesheet" href="thesis.css?v=20261123-thesis">
  <script src="thesis_core.js?v=20261123-thesis"></script>
```

**new**：

```html
  <script src="core/review.js?v=20261120-v016"></script>
  <script src="app.js?v=20261120-v016"></script>  <link rel="stylesheet" href="thesis.css?v=20261123-thesis">
  <script src="core/support.js?v=20261120-v016"></script>
  <script src="thesis_core.js?v=20261123-thesis"></script>
```

---

## 4. 难度徽标容器：课程 hero 内追加 data-difficulty 节点

**插入点**：`index.html` 第 93 行，`#courseTitle` 之后、`#courseDescription` 之前。

**old**（原文片段，精确匹配）：

```html
            <div><span class="tag">当前任务</span><h2 id="courseTitle">导入老师发布的学习任务</h2><p id="courseDescription">从任务文件开始，视频、学习记录、作业和提交状态会集中显示在这里。</p>
```

**new**：

```html
            <div><span class="tag">当前任务</span><h2 id="courseTitle">导入老师发布的学习任务</h2><div id="difficultyBadgeHost" data-difficulty="A" aria-live="polite"></div><p id="courseDescription">从任务文件开始，视频、学习记录、作业和提交状态会集中显示在这里。</p>
```

**说明**：`renderDifficultyBadge()` 在 `app.js` 末尾已定义并自调用一次；它扫描所有 `[data-difficulty]`，按 `A/B/C` 注入 `.difficulty-badge`（档位文字）与 `.difficulty-desc`（档位说明）。主控把 `data-difficulty` 改成 `B` 或 `C` 即切换档位；数据层动态赋值后可调用 `window.renderDifficultyBadge()` 重渲染。该改动只追加节点，不改既有 UI 结构。

---

## 5. 给主控的 REQ 原文（可直接复制执行）

```text
REQ-SC24-R3（红级，主控执行；r3-ui 未改这些文件）：

1) index.html 按 ui-req.md 第 1–4 段 old/new 精确替换：
   - 顶栏「更多」抽屉加 <button id="submitFeedbackButton">提交反馈</button>；
   - toast 前加 <dialog id="feedbackDialog"> 反馈弹窗（8 类 category 的 <select id="feedbackCategory">、textarea#feedbackContent、p#feedbackStatus、submit#feedbackSubmitButton）；
   - app.js 之后加 <script src="core/support.js?v=20261120-v016"></script>；
   - hero 内 #courseTitle 之后加 <div id="difficultyBadgeHost" data-difficulty="A"></div>。

2) web_desktop_app.py（红级）新增本地桥接端点 POST /api/feedback/submit：
   - 入参 JSON：{category, content, context, student_id}；
   - 直接调用 telemetry_sink.report_feedback(category=..., content=..., context=..., student_id=...)，
     非法 category 由 sink 抛 ValueError → 返回 400；sink 返回 None（关闭上报）→ 返回 {ok:true, skipped:true}；
     成功 → 返回 {ok:true, ticket: event}；
   - 响应统一 {ok:true/false, error?} 以兼容 app.js 的 api()；
   - 令牌、队列、脱敏、429 退避全部复用 sink，端点内不得自行实现 HTTP 上报。

3) 桥对象（与 r3-client 的 REQ-local-telemetry-route 已对齐）：本地服务注入
   window.__studycheckTelemetry.reportEvent(event)（事件上报）与
   window.__studycheckTelemetry.reportFeedback(payload)（反馈提交），
   桥内任何异常静默成功；回落端点分别为 /api/telemetry/report 与 /api/feedback/submit。
   support.js 已做「桥优先、无桥走端点」双路径，不注入也能工作；透传 §5 工单字段
   （student_id/category/content/context/correlation_id），不带 dedup_key，
   脱敏与 context 白名单全部由 sink 负责，前端不重复实现。

4) 难度档位数据：后端/数据层把档位写入 #difficultyBadgeHost 的 data-difficulty（A/B/C）；
   动态变更后调用 window.renderDifficultyBadge()。

5) 样式（若需要）：为 .difficulty-badge / .difficulty-desc / #feedbackStatus[data-state] 补一条 CSS；
   非红级样式文件可由主控决定落点，r3-ui 未创建样式文件。

验收：node --check core/support.js = 0；node --check app.js = 0；
      grep -c "video_playback\|download\|ai_check\|submission\|login_sync\|ui_display\|performance\|other" core/support.js ≥ 8；
      本文件含 ≥3 段 old/new 精确插入上下文（实为 4 段）。
```

---

## 6. 复核记录

| 项 | 值 |
|---|---|
| 复核人 | r3-ui（T-D2D3 执行 agent） |
| 日期 | 2026-12-01 |
| 红级文件改动 | 无（本文件仅为 REQ） |
| 非红级改动 | `core/support.js`（新建）、`app.js`（末尾追加函数）、本文件 |
