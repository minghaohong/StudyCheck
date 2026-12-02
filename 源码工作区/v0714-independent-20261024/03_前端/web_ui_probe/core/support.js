/* StudyCheck · 反馈提交（R3 / T-D2D3）
 *
 * 复用后端 telemetry_sink.report_feedback()：
 * 本文件只按 docs/contracts/client_event.md §5 组装字段，并调用本地桥接端点
 * /api/feedback/submit（该端点内部执行 report_feedback(**payload)）。
 * 令牌、待发队列、脱敏、429 退避全部留在 Python sink，前端不复制 HTTP 实现。
 *
 * 依赖：index.html 在 app.js 之后加载本文件（复用 app.js 的全局 api() 与 showToast()）。
 */
(function () {
  'use strict';

  // 8 类封闭枚举，取值与契约 §5 / telemetry_sink.FEEDBACK_CATEGORIES 一致。
  // 每行一个值：验收 V3 按 grep -c 计行数，必须 ≥ 8。
  var FEEDBACK_CATEGORIES = [
    'video_playback',
    'download',
    'ai_check',
    'submission',
    'login_sync',
    'ui_display',
    'performance',
    'other'
  ];

  var CATEGORY_LABELS = {
    video_playback: '视频播放',
    download: '下载与文件',
    ai_check: 'AI 自查',
    submission: '作业提交',
    login_sync: '登录与同步',
    ui_display: '界面显示',
    performance: '卡顿与性能',
    other: '其他'
  };

  var FEEDBACK_ENDPOINT = '/api/feedback/submit';

  function byId(id) { return document.getElementById(id); }

  function newCorrelationId() {
    try {
      if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return window.crypto.randomUUID().replace(/-/g, '');
      }
    } catch (ignore) { /* 非安全上下文不支持 crypto.randomUUID */ }
    return 'fb' + Date.now().toString(36) + Math.random().toString(36).slice(2);
  }

  // app.js 的 currentData 是顶层 let（全局词法绑定，不是 window 属性）；
  // 用 try/catch 兜住脚本加载顺序造成的暂时性死区。
  function safeData() {
    try { return typeof currentData !== 'undefined' && currentData ? currentData : null; }
    catch (ignore) { return null; }
  }

  // context 只带契约 §5 白名单字段，绝不带作答正文 / 隐藏评分块 / 凭据。
  function collectContext() {
    var data = safeData() || {};
    var course = data.course || {};
    var firstItem = (course.items && course.items[0]) || {};
    var appVersion = String((data.app && data.app.version) || '');
    if (!appVersion) {
      var vNode = byId('appVersion');
      appVersion = vNode ? String(vNode.textContent || '').replace(/^v/, '') : '';
    }
    var page = document.querySelector('.nav-item.active');
    return {
      app_version: appVersion,
      assignment_id: String(firstItem.assignment_id || document.querySelector('[data-assignment-id]')?.dataset.assignmentId || ''),
      p: Number(firstItem.p || document.querySelector('[data-video-p]')?.dataset.videoP || 0),
      bvid: String(firstItem.bvid || document.querySelector('[data-bvid]')?.dataset.bvid || ''),
      correlation_id: newCorrelationId(),
      recent_logs: [],
      current_page: String((page && page.dataset.view) || location.hash || 'home')
    };
  }

  function setStatus(message, kind) {
    var node = byId('feedbackStatus');
    if (node) {
      node.textContent = message || '';
      node.dataset.state = kind || 'info';
    }
    if (typeof showToast === 'function') showToast(message, kind === 'error' ? 4000 : 2600);
  }

  function openFeedbackDialog() {
    var dialog = byId('feedbackDialog');
    if (!dialog) {
      setStatus('反馈弹窗尚未就绪，请联系管理员。', 'error');
      return;
    }
    setStatus('', 'info');
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  }

  function closeFeedbackDialog() {
    var dialog = byId('feedbackDialog');
    if (!dialog) return;
    if (typeof dialog.close === 'function') dialog.close();
    else dialog.removeAttribute('open');
  }

  // 弹窗提交：非法分类直接拒绝，绝不静默回退 other（sink 会对非法 category 抛 ValueError）。
  async function submitFeedback(event) {
    if (event) event.preventDefault();

    var categoryNode = byId('feedbackCategory');
    var contentNode = byId('feedbackContent');
    var category = String((categoryNode && categoryNode.value) || 'other');
    if (FEEDBACK_CATEGORIES.indexOf(category) === -1) {
      setStatus('反馈分类不合法，请从列表中选择。', 'error');
      return false;
    }

    var content = String((contentNode && contentNode.value) || '').trim();
    var submitButton = byId('feedbackSubmitButton');
    if (submitButton) submitButton.disabled = true;
    setStatus('正在提交反馈…', 'info');

    var payload = {
      category: category,
      content: content,
      context: collectContext(),
      student_id: String((safeData() && safeData().profile && safeData().profile.student_id) || '')
    };

    try {
      // 本地服务注入的桥内部调用 telemetry_sink.report_feedback(**payload)；
      // 无桥时回落到本地端点（同样由 sink 处理，前端不复制 HTTP 实现）。
      // api() 是 app.js 既有封装（自动带 session 头、统一解析 {ok:true} 响应）。
      var bridge = window.__studycheckTelemetry;
      if (bridge && typeof bridge.reportFeedback === 'function') {
        await bridge.reportFeedback(payload);
      } else {
        await api(FEEDBACK_ENDPOINT, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload)
        });
      }
      setStatus('反馈已提交，感谢你帮助我们改进。', 'success');
      if (contentNode) contentNode.value = '';
      return true;
    } catch (error) {
      setStatus('反馈提交失败：' + (error && error.message ? error.message : '请稍后重试'), 'error');
      return false;
    } finally {
      if (submitButton) submitButton.disabled = false;
    }
  }

  byId('submitFeedbackButton')?.addEventListener('click', openFeedbackDialog);
  byId('feedbackCancelButton')?.addEventListener('click', closeFeedbackDialog);
  byId('feedbackCancelButtonBottom')?.addEventListener('click', closeFeedbackDialog);
  byId('feedbackForm')?.addEventListener('submit', submitFeedback);

  window.StudyCheckFeedback = {
    categories: FEEDBACK_CATEGORIES.slice(),
    labels: Object.assign({}, CATEGORY_LABELS),
    open: openFeedbackDialog,
    close: closeFeedbackDialog,
    submit: submitFeedback,
    collectContext: collectContext
  };
})();
