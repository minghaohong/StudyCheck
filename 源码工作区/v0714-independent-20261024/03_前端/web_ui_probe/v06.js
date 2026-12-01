/* StudyCheck v0.6.0 · 新 UI 层：任务诊断 / 提交追踪 / 退回补做
 *
 * 设计原则：不重写现有页面，只在既有骨架上加三块可独立工作的小面板，
 * 这样即使云端不可用，原有学习流程也不受影响。
 */
(function () {
  'use strict';

  var core = window.StudyCheckCore || {};
  var diag = core.diagnosis;
  var taskState = core.taskState;
  var themeCore = core.theme;

  // 本地 HTTP 服务（web_desktop_app）对每个业务接口都校验
  // X-StudyCheck-Session。v06 这几个面板以前用裸 fetch，一律 401 →
  // payload.diagnosis 为空 → 界面上永远显示「暂无诊断数据」。
  var sessionToken = new URLSearchParams(window.location.search).get('session') || '';

  function localHeaders(extra) {
    var headers = {Accept: 'application/json', 'X-StudyCheck-Session': sessionToken};
    if (extra) {
      Object.keys(extra).forEach(function (key) { headers[key] = extra[key]; });
    }
    return headers;
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function textOf(selector) {
    var node = document.querySelector(selector);
    return node ? String(node.textContent || '').trim() : '';
  }

  function deepFind(source, keys, depth) {
    if (!source || (depth || 0) > 6) return '';
    if (typeof source !== 'object') return '';
    for (var i = 0; i < keys.length; i += 1) {
      var value = source[keys[i]];
      if (typeof value === 'string' && value.trim()) return value.trim();
    }
    var entries = Object.keys(source);
    for (var j = 0; j < entries.length; j += 1) {
      var found = deepFind(source[entries[j]], keys, (depth || 0) + 1);
      if (found) return found;
    }
    return '';
  }

  var view = null;
  var diagnosisHost = null;
  var overview = null;
  var busy = false;

  function ensureView() {
    if (view) return view;
    var content = document.querySelector('.content');
    if (!content) return null;
    view = el('section', 'workspace-view');
    view.dataset.page = 'track';
    view.innerHTML = [
      '<div class="page-title"><div><p class="eyebrow">TRACK &amp; DIAGNOSE</p><h2>提交追踪</h2>',
      '<p>这里回答三个问题：为什么还不能交、服务器收到没有、老师处理到哪一步。</p></div>',
      '<div class="page-actions"><button class="secondary small" id="v06Refresh">刷新状态</button></div></div>',
      '<div id="v06Notice" class="v06-notice" hidden></div>',
      '<article class="panel v06-panel"><div class="panel-head"><div><p class="eyebrow">WHY BLOCKED</p><h2>为什么不能提交</h2></div>',
      '<span class="badge" id="v06DiagBadge">待检查</span></div><div id="v06DiagList" class="v06-list"></div></article>',
      '<article class="panel v06-panel"><div class="panel-head"><div><p class="eyebrow">SUBMISSION TRACK</p><h2>提交进度</h2></div>',
      '<span class="badge" id="v06TrackBadge">未提交</span></div><div id="v06TrackSteps" class="v06-steps"></div></article>',
      '<article class="panel v06-panel"><div class="panel-head"><div><p class="eyebrow">REDO</p><h2>待补做</h2></div>',
      '<span class="badge" id="v06RedoBadge">0 项</span></div><div id="v06RedoList" class="v06-list"></div></article>',
      '<article class="panel v06-panel"><div class="panel-head"><div><p class="eyebrow">DELIVERY QUEUE</p><h2>提交可靠性中心</h2></div>',
      '<div class="page-actions"><button class="secondary small" id="v06Flush">立即补传</button></div></div>',
      '<div id="v06QueueStats" class="v06-stats"></div><div id="v06ReactivateHost"></div><div id="v06QueueList" class="v06-list"></div></article>',
      '<article class="panel v06-panel"><div class="panel-head"><div><p class="eyebrow">SCORE RETURN</p><h2>成绩回流</h2></div>',
      '<span class="badge" id="v06GradeBadge">待评分</span></div><div id="v06GradeBody" class="v06-grade"></div></article>'
    ].join('');
    content.appendChild(view);
    view.querySelector('#v06Refresh').addEventListener('click', function () { refresh(true); });
    view.querySelector('#v06Flush').addEventListener('click', function () { flushQueue(); });
    return view;
  }

  function ensureNav() {
    var sidebar = document.querySelector('.sidebar nav');
    if (!sidebar || sidebar.querySelector('[data-view="track"]')) return;
    var button = el('button', 'nav-item');
    button.dataset.view = 'track';
    button.innerHTML = '<span>◈</span>提交追踪';
    button.addEventListener('click', function () {
      document.querySelectorAll('.nav-item[data-view]').forEach(function (item) { item.classList.remove('active'); });
      button.classList.add('active');
      document.querySelectorAll('.workspace-view').forEach(function (item) {
        item.classList.toggle('active', item.dataset.page === 'track');
      });
      window.scrollTo({top: 0, behavior: 'auto'});
      refresh(false);
    });
    sidebar.appendChild(button);
  }

  function ensureHomeworkDiagnosis() {
    if (diagnosisHost) return;
    var homework = document.querySelector('.workspace-view[data-page="homework"]');
    if (!homework) return;
    diagnosisHost = el('article', 'panel v06-panel v06-inline');
    diagnosisHost.innerHTML = '<div class="panel-head"><div><p class="eyebrow">QUICK DIAGNOSIS</p><h2>还差什么才能提交</h2></div>' +
      '<button class="secondary small" id="v06DiagRefresh">检查</button></div><div id="v06InlineDiag" class="v06-list"></div>';
    homework.insertBefore(diagnosisHost, homework.firstChild);
    diagnosisHost.querySelector('#v06DiagRefresh').addEventListener('click', function () { refresh(true); });
  }

  function notice(message, tone) {
    var host = document.querySelector('#v06Notice');
    if (!host) return;
    host.hidden = !message;
    host.textContent = message || '';
    host.dataset.tone = tone || 'info';
  }

  function renderDiagnosis(payload) {
    var targets = [document.querySelector('#v06DiagList'), document.querySelector('#v06InlineDiag')].filter(Boolean);
    if (!targets.length) return;
    if (!payload || payload.ok === false) {
      var reason = (payload && payload.error && payload.error.message) || '暂时拿不到云端诊断结果，请检查网络后重试。';
      targets.forEach(function (host) {
        host.replaceChildren(el('p', 'v06-empty', reason));
      });
      var badge = document.querySelector('#v06DiagBadge');
      if (badge) badge.textContent = '云端不可用';
      return;
    }
    var model = diag.renderModel(payload);
    targets.forEach(function (host) {
      host.replaceChildren();
      if (!model.items.length) {
        host.appendChild(el('p', 'v06-empty ok', '全部条件已满足，可以提交。'));
        return;
      }
      model.items.forEach(function (item) {
        var row = el('div', 'v06-item');
        row.dataset.level = item.level;
        var head = el('div', 'v06-item-head');
        head.appendChild(el('strong', '', item.title));
        if (item.actionLabel) {
          var action = el('button', 'secondary small v06-action', item.actionLabel);
          action.addEventListener('click', function () { handleAction(item); });
          head.appendChild(action);
        }
        row.appendChild(head);
        if (item.detail) row.appendChild(el('p', '', item.detail));
        host.appendChild(row);
      });
    });
    var badge = document.querySelector('#v06DiagBadge');
    if (badge) badge.textContent = model.canSubmit ? '可以提交' : model.blockingCount + ' 项阻塞';
    var stateInfo = taskState.deriveFromDiagnosis(payload, {});
    var trackBadge = document.querySelector('#v06TrackBadge');
    if (trackBadge && payload.data && payload.data.submission) trackBadge.textContent = '已提交';
    var panelState = document.querySelector('#v06PanelState');
    if (panelState) panelState.textContent = stateInfo.state.label;
  }

  function handleAction(item) {
    var action = item.action;
    if (action === 'run_self_check') {
      var button = document.querySelector('#selfCheckStepButton');
      if (button) { button.click(); return; }
    }
    if (action === 'open_video') {
      document.querySelector('.nav-item[data-view="tasks"]')?.click();
      return;
    }
    if (action === 'open_redo') {
      document.querySelector('.nav-item[data-view="track"]')?.click();
      return;
    }
    if (action === 'revise_answer') {
      document.querySelector('.nav-item[data-view="homework"]')?.click();
      return;
    }
    if (action === 'contact_teacher') {
      notice('请联系任课老师说明情况，老师端可以重新开放或批准补做。', 'warn');
    }
  }

  function renderTracking(payload) {
    var host = document.querySelector('#v06TrackSteps');
    if (!host) return;
    if (!payload || payload.ok === false) {
      host.replaceChildren(el('p', 'v06-empty', (payload && payload.error && payload.error.message) || '暂时拿不到提交记录。'));
      return;
    }
    var model = diag.trackingModel(payload);
    host.replaceChildren();
    model.steps.forEach(function (step) {
      var row = el('div', 'v06-step');
      row.dataset.state = step.tone;
      row.appendChild(el('i', '', ''));
      var body = el('div', 'v06-step-body');
      body.appendChild(el('strong', '', step.label));
      if (step.note) body.appendChild(el('small', '', step.note));
      if (step.at) body.appendChild(el('small', 'v06-time', step.at));
      row.appendChild(body);
      host.appendChild(row);
    });
    var badge = document.querySelector('#v06TrackBadge');
    if (badge) badge.textContent = model.headline;
  }

  // ==== v0.7.2 补做次数展示 begin ====
  var REDO_STATUS_LABELS = {
    todo: '待补做',
    resubmitted: '已重新提交',
    exhausted: '补做次数已用完',
    expired: '已过期'
  };

  function redoAttemptText(item) {
    var max = Number(item && item.redo_max_attempts) || 0;
    if (!max) return '';
    var used = Number(item && item.attempts_used) || 0;
    var left = Number(item && item.attempts_left);
    if (isNaN(left)) left = Math.max(0, max - used);
    return '补做次数 ' + used + '/' + max + '，剩余 ' + left + ' 次';
  }
  // ==== v0.7.2 补做次数展示 end ====

  function renderRedo(payload) {
    var host = document.querySelector('#v06RedoList');
    if (!host) return;
    var data = payload && payload.data ? payload.data : {};
    var items = data.items || [];
    host.replaceChildren();
    var badge = document.querySelector('#v06RedoBadge');
    if (badge) badge.textContent = (data.todo_count || 0) + ' 项待补做';
    if (!items.length) {
      host.appendChild(el('p', 'v06-empty ok', '没有被退回的作业。'));
      return;
    }
    items.forEach(function (item) {
      var row = el('div', 'v06-item');
      row.dataset.level = item.status === 'todo' ? 'block' : 'info';
      var head = el('div', 'v06-item-head');
      head.appendChild(el('strong', '', item.assignment_name || item.assignment_key));
      head.appendChild(el('span', 'v06-chip', REDO_STATUS_LABELS[item.status] || '已过期'));
      row.appendChild(head);
      if (item.reason) row.appendChild(el('p', '', '老师要求：' + item.reason));
      var attempts = redoAttemptText(item);
      if (attempts) row.appendChild(el('small', 'v06-time', attempts));
      if (item.redo_deadline_at) row.appendChild(el('small', 'v06-time', '补做截止 ' + item.redo_deadline_at));
      host.appendChild(row);
    });
  }

  function renderQueue(payload) {
    var statsHost = document.querySelector('#v06QueueStats');
    var listHost = document.querySelector('#v06QueueList');
    if (!statsHost || !listHost) return;
    // SC-05：令牌失效横幅与激活表单不走队列列表（列表每次刷新都会清空），
    // 挂在独立的 #v06ReactivateHost 里，表单里已填的内容不会被刷新冲掉。
    renderReactivation(payload);
    var grade = core.grade;
    var model = grade ? grade.queueModel(payload) : {ok: false, message: '缺少队列模型', stats: [], items: []};
    statsHost.replaceChildren();
    listHost.replaceChildren();
    if (!model.ok) {
      listHost.appendChild(el('p', 'v06-empty', model.message || '暂时读不到本地发件箱。'));
      return;
    }
    model.stats.forEach(function (item) {
      var box = el('div', 'v06-stat');
      box.dataset.tone = item.tone;
      box.appendChild(el('strong', '', String(item.value)));
      box.appendChild(el('small', '', item.label));
      statsHost.appendChild(box);
    });
    if (!model.items.length) {
      listHost.appendChild(el('p', 'v06-empty ok', '还没有提交记录。提交后这里会显示服务器回执编号。'));
      return;
    }
    model.items.slice(0, 12).forEach(function (item) {
      var row = el('div', 'v06-item');
      row.dataset.level = item.tone === 'warn' ? 'warn' : item.tone;
      var head = el('div', 'v06-item-head');
      head.appendChild(el('strong', '', item.assignmentName));
      head.appendChild(el('span', 'v06-chip', item.stateLabel));
      if (item.retryable) {
        var retry = el('button', 'secondary small v06-action', '重试');
        retry.addEventListener('click', function () { retryOne(item.submissionId); });
        head.appendChild(retry);
      }
      row.appendChild(head);
      if (item.receiptNo) {
        row.appendChild(el('p', 'v06-receipt', '服务器回执编号：' + item.receiptNo));
      } else if (item.lastError) {
        row.appendChild(el('p', '', item.lastError));
      }
      if (item.attemptCount) {
        row.appendChild(el('small', 'v06-time', '已尝试 ' + item.attemptCount + ' / ' + item.maxAttempts + ' 次'));
      }
      if (item.nextAttemptAt && item.retryable) {
        row.appendChild(el('small', 'v06-time', '下次自动补传 ' + item.nextAttemptAt));
      }
      listHost.appendChild(row);
    });
  }

  function gradeCell(item) {
    var box = el('div', 'v06-grade-item');
    box.appendChild(el('small', '', item.label));
    box.appendChild(el('strong', '', item.value));
    if (item.hint) box.appendChild(el('small', 'v06-time', item.hint));
    return box;
  }

  function renderGrade(payload) {
    var host = document.querySelector('#v06GradeBody');
    var badge = document.querySelector('#v06GradeBadge');
    if (!host) return;
    var grade = core.grade;
    var model = grade ? grade.gradeModel(payload) : {ok: false, message: '缺少成绩模型', grid: []};
    host.replaceChildren();
    if (!model.ok) {
      host.appendChild(el('p', 'v06-empty', model.message));
      if (badge) badge.textContent = '云端不可用';
      return;
    }
    if (badge) badge.textContent = model.label;
    var grid = el('div', 'v06-grade-grid');
    model.grid.forEach(function (item) { grid.appendChild(gradeCell(item)); });
    host.appendChild(grid);
    if (model.comment) host.appendChild(el('p', 'v06-teacher-note', '教师评语：' + model.comment));
    if (model.updatedAt) host.appendChild(el('small', 'v06-time', '评分更新时间：' + model.updatedAt));
    if (model.receiptNo) host.appendChild(el('small', 'v06-time', '提交编号：' + model.receiptNo));
    if (model.message) host.appendChild(el('p', 'v06-empty', model.message));
  }

  async function flushQueue() {
    var button = document.querySelector('#v06Flush');
    if (button) button.disabled = true;
    notice('正在补传排队的提交…', 'info');
    try {
      var response = await fetch('/api/v06/outbox/flush', {
        method: 'POST',
        headers: localHeaders({'Content-Type': 'application/json'}),
        body: JSON.stringify({})
      });
      var created = await response.json();
      if (created && created.job_id) {
        notice('补传已开始，稍后刷新可看到回执编号。', 'info');
      } else {
        notice((created && created.error) || '补传任务没能启动。', 'warn');
      }
      await refresh(false);
    } catch (error) {
      notice('补传失败：' + (error && error.message ? error.message : '未知错误'), 'warn');
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function retryOne(submissionId) {
    if (!submissionId) return;
    notice('正在重新提交…', 'info');
    try {
      await fetch('/api/v06/outbox/retry', {
        method: 'POST',
        headers: localHeaders({'Content-Type': 'application/json'}),
        body: JSON.stringify({submission_id: submissionId})
      });
      await refresh(false);
    } catch (error) {
      notice('重试失败：' + (error && error.message ? error.message : '未知错误'), 'warn');
    }
  }

  // ==== SC-05 device reactivation begin ====
  // 可靠性中心「重新激活设备」：后端在 submission-center 里给 needs_reactivation
  // 时才挂横幅；Django 服务地址目前没有服务端定值（backend_base_url 指向的是
  // 接收端，不是 Django），不编地址——由学生在表单里填一次，记在本地
  // localStorage（studycheck.djangoBaseUrl），下次自动带出来；设置页里也有
  // 同一个地址输入框，两边共用这一个 key。
  var DJANGO_BASE_URL_KEY = 'studycheck.djangoBaseUrl';
  var reactivationBox = null;

  function readDjangoBaseUrl() {
    try { return String(localStorage.getItem(DJANGO_BASE_URL_KEY) || '').trim(); }
    catch (error) { return ''; }
  }

  function saveDjangoBaseUrl(value) {
    try { localStorage.setItem(DJANGO_BASE_URL_KEY, String(value || '').trim()); }
    catch (error) { /* 本地存不下也不拦激活 */ }
  }

  function reactivationInputValue(selector, trim) {
    var node = document.querySelector(selector);
    if (!node) return '';
    var value = String(node.value || '');
    return trim === false ? value : value.trim();
  }

  function reactivationField(labelText, id, type, placeholder, hint) {
    var label = el('label', 'field-label', labelText);
    var input = document.createElement('input');
    input.id = id;
    input.type = type || 'text';
    if (placeholder) input.placeholder = placeholder;
    label.appendChild(input);
    if (hint) {
      var note = el('small', 'v06-time', hint);
      label.appendChild(note);
    }
    return input;
  }

  function buildReactivationForm() {
    var form = el('div', 'v06-item');
    form.id = 'v06ReactivateForm';
    form.hidden = true;
    form.appendChild(el('p', '', '填好下面几项就能领一个新令牌。本地作业数据不会删除，也不会自动登录。'));
    var baseUrlInput = reactivationField('Django 服务地址', 'v06ReactivateBaseUrl', 'text',
      '例如：https://studycheck.example.com', '由老师提供；填一次后会记住在这台电脑上。');
    baseUrlInput.value = readDjangoBaseUrl();
    reactivationField('账号', 'v06ReactivateUsername', 'text', '请输入账号');
    reactivationField('密码', 'v06ReactivatePassword', 'password', '请输入密码');
    reactivationField('一次性激活码（没有密码时填）', 'v06ReactivateCode', 'text', '有密码可留空');
    reactivationField('设备备注（选填）', 'v06ReactivateLabel', 'text', '例如：宿舍小米笔记本');
    var actions = el('div', 'page-actions');
    var submit = el('button', 'primary small', '激活并重试');
    submit.id = 'v06ReactivateSubmit';
    submit.type = 'button';
    submit.addEventListener('click', function () { submitReactivation(); });
    actions.appendChild(submit);
    var cancel = el('button', 'secondary small', '收起');
    cancel.type = 'button';
    cancel.addEventListener('click', function () {
      form.hidden = true;
      var toggle = document.querySelector('#v06ReactivateBtn');
      if (toggle) toggle.textContent = '重新激活设备';
    });
    actions.appendChild(cancel);
    form.appendChild(actions);
    var status = el('small', 'v06-time', '');
    status.id = 'v06ReactivateStatus';
    form.appendChild(status);
    return form;
  }

  function buildReactivationBox() {
    if (reactivationBox) return reactivationBox;
    var host = document.querySelector('#v06ReactivateHost');
    if (!host) {
      // 兜底：ensureView 还没建出 host 时（极少见），挂在队列列表前面。
      var list = document.querySelector('#v06QueueList');
      if (!list || !list.parentNode) return null;
      host = document.createElement('div');
      host.id = 'v06ReactivateHost';
      list.parentNode.insertBefore(host, list);
    }
    var box = el('div', 'v06-item');
    box.dataset.level = 'warn';
    box.id = 'v06ReactivateBox';
    var head = el('div', 'v06-item-head');
    head.appendChild(el('strong', '', '设备令牌已失效'));
    var toggle = el('button', 'secondary small v06-action', '重新激活设备');
    toggle.id = 'v06ReactivateBtn';
    toggle.addEventListener('click', function () {
      var form = document.querySelector('#v06ReactivateForm');
      if (!form) return;
      form.hidden = !form.hidden;
      toggle.textContent = form.hidden ? '重新激活设备' : '收起';
    });
    head.appendChild(toggle);
    box.appendChild(head);
    var message = el('p', '', '');
    message.id = 'v06ReactivateMessage';
    box.appendChild(message);
    box.appendChild(buildReactivationForm());
    host.appendChild(box);
    reactivationBox = box;
    return box;
  }

  function renderReactivation(payload) {
    var needs = !!(payload && payload.needs_reactivation);
    if (!needs) {
      if (reactivationBox) reactivationBox.hidden = true;
      return;
    }
    var box = buildReactivationBox();
    if (!box) return;
    box.hidden = false;
    var info = (payload && payload.reactivation) || {};
    var message = document.querySelector('#v06ReactivateMessage');
    if (message) {
      var text = String(info.message || '设备令牌已失效，请重新激活设备。本地作业数据不会删除，也不会自动登录。');
      if (info.count) text += '（共 ' + info.count + ' 条提交因此无法重试）';
      message.textContent = text;
    }
    var baseUrlInput = document.querySelector('#v06ReactivateBaseUrl');
    if (baseUrlInput && !baseUrlInput.value) baseUrlInput.value = readDjangoBaseUrl();
  }

  async function submitReactivation() {
    var status = document.querySelector('#v06ReactivateStatus');
    var submitBtn = document.querySelector('#v06ReactivateSubmit');
    function fail(message) {
      if (status) status.textContent = message;
      notice(message, 'warn');
    }
    var baseUrl = reactivationInputValue('#v06ReactivateBaseUrl');
    var username = reactivationInputValue('#v06ReactivateUsername');
    var password = reactivationInputValue('#v06ReactivatePassword', false);
    var code = reactivationInputValue('#v06ReactivateCode');
    var label = reactivationInputValue('#v06ReactivateLabel');
    if (!baseUrl) { fail('请先填写 Django 服务地址（由老师提供）。'); return; }
    if (!username) { fail('请填写账号。'); return; }
    if (!password && !code) { fail('请填写账号密码或一次性激活码。'); return; }
    saveDjangoBaseUrl(baseUrl);
    if (submitBtn) submitBtn.disabled = true;
    if (status) status.textContent = '正在激活…';
    try {
      var response = await fetch('/api/v06/device/reactivate', {
        method: 'POST',
        headers: localHeaders({'Content-Type': 'application/json'}),
        body: JSON.stringify({
          base_url: baseUrl,
          username: username,
          password: password,
          activation_code: code,
          device_label: label
        })
      });
      var created = await response.json();
      if (created && created.ok) {
        if (status) status.textContent = '设备已重新激活，可以点「立即补传」重试队列。';
        notice('设备已重新激活，可以点「立即补传」重试队列。', 'info');
        var form = document.querySelector('#v06ReactivateForm');
        if (form) form.hidden = true;
        var toggle = document.querySelector('#v06ReactivateBtn');
        if (toggle) toggle.textContent = '重新激活设备';
        await loadQueue();
      } else {
        fail((created && created.error) || '激活失败，请检查账号与地址后重试。');
      }
    } catch (error) {
      fail('激活失败：' + (error && error.message ? error.message : '未知错误'));
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  }
  // ==== SC-05 device reactivation end ====

  async function loadSnapshot() {
    try {
      var response = await fetch('/api/state', {headers: localHeaders()});
      var payload = await response.json();
      return payload && payload.data ? payload.data : {};
    } catch (error) {
      return {};
    }
  }

  async function loadQueue() {
    try {
      var response = await fetch('/api/v06/submission-center?limit=50', {headers: localHeaders()});
      var payload = await response.json();
      renderQueue(payload);
      return payload;
    } catch (error) {
      renderQueue({ok: false});
      return null;
    }
  }

  async function refresh(showToastWhenDone) {
    if (busy) return;
    busy = true;
    notice('正在检查云端状态…', 'info');
    try {
      var snapshot = await loadSnapshot();
      // v0.9.9：身份只能取真实档案，不能读界面文案。
      // 旧写法用 textOf('#profileName') / textOf('#profileSchool')，未绑定身份时
      // 这两处显示的是占位文案「学生用户 / 本地安全模式」，于是客户端拿着
      // 「学生用户@本地安全模式」去请求云端，服务端 200 回一份空数据 —— 学生看到
      // 一片空白，分不清「没作业」和「没绑身份」。
      var profile = (snapshot && snapshot.profile) || {};
      var studentName = String(profile.student_name || '').trim();
      var schoolName = String(profile.school_name || '').trim();
      if (!studentName || !schoolName) {
        overview = {ok: true, identity_required: true};
        notice('这台电脑还没有绑定学生身份，云端作业和老师回执不会显示。请先在个人资料里填写真实姓名和学校。', 'warn');
        renderDiagnosis({ok: false, error: {message: '尚未绑定学生身份'}});
        renderTracking({ok: false, error: {message: '尚未绑定学生身份'}});
        renderRedo({ok: true, data: {items: [], todo_count: 0}});
        renderGrade({ok: false, error: {message: '尚未绑定学生身份'}});
        return;
      }
      var query = new URLSearchParams({
        student_name: studentName,
        school_name: schoolName,
        // 服务端身份键是姓名；提交时用的也是姓名，这里必须一致。
        student_id: studentName,
        assignment_key: deepFind(snapshot, ['assignment_id', 'assignment_key', 'active_assignment_id']),
        day_key: deepFind(snapshot, ['day_key', 'learning_day_key'])
      });
      var response = await fetch('/api/v06/overview?' + query.toString(), {headers: localHeaders()});
      var payload = await response.json();
      overview = payload;
      if (!payload.ok) {
        notice((payload.error && payload.error.message) || '云端状态暂时不可用，本地学习不受影响。', 'warn');
      } else if (payload.local && payload.local.blockers && payload.local.blockers.length) {
        notice('本机还有 ' + payload.local.blockers.length + ' 项未完成，已在下面列出。', 'warn');
      } else {
        notice('', 'info');
      }
      renderDiagnosis(payload.diagnosis || {ok: false, error: {message: '暂无诊断数据'}});
      renderTracking(payload.tracking || {ok: false, error: {message: '暂无提交记录'}});
      renderRedo(payload.redo || {ok: true, data: {items: [], todo_count: 0}});
      renderGrade(payload.grade || {ok: false, error: {message: '暂无成绩数据'}});
      await loadQueue();
      if (showToastWhenDone && window.showToast) window.showToast('状态已刷新。');
    } catch (error) {
      notice('刷新失败：' + (error && error.message ? error.message : '未知错误'), 'warn');
    } finally {
      busy = false;
    }
  }

  function boot() {
    if (!diag || !taskState) return;
    ensureNav();
    ensureView();
    ensureHomeworkDiagnosis();
    // 主题标签统一走注册表，兼容 v0.4.8 旧值。
    if (themeCore) {
      var saved = localStorage.getItem('studycheck-theme');
      if (saved && themeCore.has(saved) && saved !== localStorage.getItem('studycheck-theme')) {
        localStorage.setItem('studycheck-theme', saved);
      }
    }
    refresh(false);
    setInterval(function () { refresh(false); }, 60000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.StudyCheckV06 = {
    refresh: refresh,
    flushQueue: flushQueue,
    retryOne: retryOne,
    renderQueue: renderQueue,
    state: function () { return overview; }
  };
})();
