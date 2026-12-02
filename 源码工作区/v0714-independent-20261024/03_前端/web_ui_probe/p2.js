/* StudyCheck v0.7.2 · 学习复盘面板
 *
 * 照 v06.js 的做法：动态建一个独立的 workspace-view，再往侧边栏补一个按钮，
 * 不改 index.html 的既有结构，也不碰 app.js / v06.js / p1.js。
 * 纯逻辑（脏输入兜底、分组、折线坐标）全在 core/review.js，这里只负责取数与渲染。
 *
 * v0.7.2：错题本的「已掌握」标记改成服务端持久化（/api/v1/wrong-book/mastered），
 * localStorage 退化成离线兜底 —— 服务端读不到时仍用本地标记，服务端明确表态时
 * 一律以服务端为准。
 */
(function () {
  'use strict';

  var core = window.StudyCheckCore || {};
  var reviewCore = core.review || window.StudyCheckReview;
  if (!reviewCore) return;

  var MASTERED_KEY = 'studycheck.review.mastered';
  /* 走本地服务的复盘路由（和四个 GET 同一前缀），由本地桥再转发到
   * receiver 的 /api/v1/wrong-book/mastered。 */
  var MASTERED_ENDPOINT = '/api/v06/review/mastered';

  var TABS = [
    {key: 'wrong', label: '错题本'},
    {key: 'weak', label: '薄弱点'},
    {key: 'calendar', label: '学习日历'},
    {key: 'trend', label: '成绩趋势'}
  ];

  var view = null;
  var activeTab = 'wrong';
  var calendarMonth = '';
  var pending = 0;

  var state = {
    wrong: {loaded: false, busy: false, model: null},
    weak: {loaded: false, busy: false, model: null},
    calendar: {loaded: false, busy: false, model: null},
    trend: {loaded: false, busy: false, model: null}
  };

  // 与 app.js / p1.js 一致：本地会话令牌来自地址栏 ?session=，所有本地 API 都要带
  var sessionToken = new URLSearchParams(window.location.search).get('session') || '';

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function panelOf(key) {
    return view ? view.querySelector('.p2-panel[data-panel="' + key + '"]') : null;
  }

  function bodyOf(key) {
    var panel = panelOf(key);
    return panel ? panel.querySelector('.p2-body') : null;
  }

  function badgeOf(key) {
    var panel = panelOf(key);
    return panel ? panel.querySelector('.p2-badge') : null;
  }

  function alertOf(key) {
    var panel = panelOf(key);
    return panel ? panel.querySelector('.p2-alert') : null;
  }

  function setBadge(key, text) {
    var badge = badgeOf(key);
    if (badge) badge.textContent = text;
  }

  function setAlert(key, message) {
    var box = alertOf(key);
    if (!box) return;
    box.hidden = !message;
    box.textContent = message || '';
  }

  function clearBody(key) {
    var body = bodyOf(key);
    if (body) body.replaceChildren();
    return body;
  }

  function statGrid(cards) {
    var grid = el('div', 'p2-stats');
    cards.forEach(function (card) {
      var node = el('div', 'p2-stat');
      node.appendChild(el('strong', null, String(card.value)));
      if (card.unit) node.appendChild(el('span', null, card.unit));
      node.appendChild(el('em', null, card.label));
      if (card.hint) node.appendChild(el('small', null, card.hint));
      grid.appendChild(node);
    });
    return grid;
  }

  /* ------------------------------------------------------------------ */
  /* 本地「已掌握」状态：v0.7.2 起只做离线兜底（服务端是真源）           */
  /* ------------------------------------------------------------------ */

  function readMastered() {
    try {
      var raw = window.localStorage.getItem(MASTERED_KEY);
      var parsed = raw ? JSON.parse(raw) : null;
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (error) {
      return {};
    }
  }

  function saveMastered(map) {
    try {
      window.localStorage.setItem(MASTERED_KEY, JSON.stringify(map));
    } catch (error) {
      /* 隐私模式下写不进去也不该拦住渲染 */
    }
  }

  /* ------------------------------------------------------------------ */
  /* 「已掌握」纯逻辑（不碰 DOM、不发请求，node 里可直接断言）           */
  /* ------------------------------------------------------------------ */

  function asObject(value) {
    return value && typeof value === 'object' ? value : {};
  }

  function asText(value) {
    return value === undefined || value === null ? '' : String(value).trim();
  }

  /* 错题键：优先用服务端下发的 topic_key（与 review_hub._topic_key 同一套算法），
   * 老服务端没这个字段时依次退回 topic / message / location，服务端会再归一一次。
   * assignment_key + issue_key 才是「哪一条错题」。 */
  function masteredKeyOf(entry) {
    var item = asObject(entry);
    return {
      assignment_key: asText(item.assignment_key),
      issue_key: asText(item.topic_key) || asText(item.topic) || asText(item.message) || asText(item.location)
    };
  }

  /* 服务端信封 + 本地标记 → 每条错题的「已掌握」视图模型。
   *
   * 优先级：
   * 1. 服务端可用（mastered_available !== false）且下发了 mastered 布尔值 →
   *    以服务端为准，本地标记不参与（服务端说没掌握就是没掌握）；
   * 2. 服务端不可用（缺表 / 老版本没这个字段）→ 退回本地标记；
   * 3. 两边都没有 → false。
   */
  function masteredModel(payload, localMap) {
    var data = asObject(payload && payload.data ? payload.data : payload);
    var items = Array.isArray(data.items) ? data.items : [];
    var local = asObject(localMap);
    var serverTrusted = data.mastered_available !== false;
    var rows = [];
    var byId = {};
    items.forEach(function (entry, index) {
      var item = asObject(entry);
      var id = asText(item.id) || 'item-' + index;
      var key = masteredKeyOf(item);
      var serverKnown = typeof item.mastered === 'boolean';
      var mastered = false;
      var source = 'none';
      if (serverTrusted && serverKnown) {
        mastered = item.mastered;
        source = 'server';
      } else if (local[id]) {
        mastered = true;
        source = 'local';
      }
      var row = {
        id: id,
        assignment_key: key.assignment_key,
        issue_key: key.issue_key,
        issue_message: asText(item.message) || asText(item.topic),
        mastered: mastered,
        source: source
      };
      rows.push(row);
      byId[id] = row;
    });
    return {
      serverTrusted: serverTrusted,
      rows: rows,
      byId: byId,
      identity: asObject(data.identity),
      masteredCount: rows.filter(function (row) { return row.mastered; }).length,
      localOnlyCount: rows.filter(function (row) { return row.source === 'local'; }).length
    };
  }

  /* 按服务端口径回写本地兜底表：服务端能表态的条目以服务端为准，
   * 不在当前列表里的历史标记原样保留（列表只下发最近 N 条）。 */
  function masteredLocalMap(model, localMap) {
    var local = asObject(localMap);
    var next = {};
    var rows = model && Array.isArray(model.rows) ? model.rows : [];
    var byId = model && model.byId ? model.byId : {};
    var trusted = !!(model && model.serverTrusted);
    rows.forEach(function (row) {
      if (trusted && row.source === 'server') {
        if (row.mastered) next[row.id] = true;
        return;
      }
      if (local[row.id]) next[row.id] = true;
    });
    Object.keys(local).forEach(function (id) {
      if (local[id] && !byId[id]) next[id] = true;
    });
    return next;
  }

  /* 视图模型 → POST 请求体；缺作业编号或错题键时返回 null（只能存本机）。 */
  function masteredRequest(model, rowId, mastered) {
    var row = model && model.byId ? model.byId[rowId] : null;
    if (!row || !row.assignment_key || !row.issue_key) return null;
    var identity = asObject(model.identity);
    return {
      student_id: asText(identity.student_id),
      school_name: asText(identity.school_name),
      student_name: asText(identity.student_name),
      assignment_key: row.assignment_key,
      issue_key: row.issue_key,
      issue_message: row.issue_message,
      mastered: !!mastered
    };
  }

  /* ------------------------------------------------------------------ */
  /* 建视图                                                              */
  /* ------------------------------------------------------------------ */

  function ensureView() {
    if (view) return view;
    var content = document.querySelector('.content');
    if (!content) return null;
    view = el('section', 'workspace-view');
    view.dataset.page = 'review';
    view.innerHTML = [
      '<div class="page-title"><div><p class="eyebrow">REVIEW &amp; REFLECT</p><h2>学习复盘</h2>',
      '<p>把老师评过的每一条问题攒起来看：错在哪、哪一类反复出现、最近有没有变好。</p></div>',
      '<div class="page-actions"><button class="secondary small" id="p2Refresh">刷新</button></div></div>',
      '<div class="p2-tabs" role="tablist" aria-label="学习复盘分栏">',
      '<button class="p2-tab is-active" data-tab="wrong" role="tab" aria-selected="true">错题本</button>',
      '<button class="p2-tab" data-tab="weak" role="tab" aria-selected="false">薄弱点</button>',
      '<button class="p2-tab" data-tab="calendar" role="tab" aria-selected="false">学习日历</button>',
      '<button class="p2-tab" data-tab="trend" role="tab" aria-selected="false">成绩趋势</button>',
      '</div>',
      '<article class="panel p2-panel is-active" data-panel="wrong" role="tabpanel">',
      '<div class="panel-head"><div><p class="eyebrow">WRONG BOOK</p><h2>错题本</h2></div>',
      '<span class="badge p2-badge">未读取</span></div>',
      '<p class="p2-lead">每一条老师标出的问题都单独列一条，勾选「已掌握」后这条会置灰。标记会同步到服务端，换台电脑、清缓存也还在。</p>',
      '<div class="p2-alert" hidden></div><div class="p2-body"></div></article>',
      '<article class="panel p2-panel" data-panel="weak" role="tabpanel">',
      '<div class="panel-head"><div><p class="eyebrow">WEAK POINTS</p><h2>薄弱点</h2></div>',
      '<span class="badge p2-badge">未读取</span></div>',
      '<p class="p2-lead">同一类问题反复出现才叫薄弱点。这里按「最近一段时间 vs 之前一段时间」判断它在变好还是变差。</p>',
      '<div class="p2-alert" hidden></div><div class="p2-body"></div></article>',
      '<article class="panel p2-panel" data-panel="calendar" role="tabpanel">',
      '<div class="panel-head"><div><p class="eyebrow">STUDY CALENDAR</p><h2>学习日历</h2></div>',
      '<span class="badge p2-badge">未读取</span></div>',
      '<p class="p2-lead">每天学多久、交几次，一眼看出哪天断了。颜色越深表示那天学得越多。</p>',
      '<div class="p2-alert" hidden></div><div class="p2-body"></div></article>',
      '<article class="panel p2-panel" data-panel="trend" role="tabpanel">',
      '<div class="panel-head"><div><p class="eyebrow">SCORE TREND</p><h2>成绩趋势</h2></div>',
      '<span class="badge p2-badge">未读取</span></div>',
      '<p class="p2-lead">按提交时间排列的自查得分曲线，配合教师评分对照，看进步是不是真的。</p>',
      '<div class="p2-alert" hidden></div><div class="p2-body"></div></article>'
    ].join('');
    content.appendChild(view);

    view.querySelector('#p2Refresh').addEventListener('click', function () { refresh(); });
    view.querySelectorAll('.p2-tab').forEach(function (button) {
      button.addEventListener('click', function () { switchTab(button.dataset.tab); });
    });
    return view;
  }

  function ensureNav() {
    var sidebar = document.querySelector('.sidebar nav');
    if (!sidebar || sidebar.querySelector('[data-view="review"]')) return;
    var button = el('button', 'nav-item');
    button.dataset.view = 'review';
    button.innerHTML = '<span>◎</span>学习复盘';
    button.addEventListener('click', function () {
      document.querySelectorAll('.nav-item[data-view]').forEach(function (item) { item.classList.remove('active'); });
      button.classList.add('active');
      document.querySelectorAll('.workspace-view').forEach(function (item) {
        item.classList.toggle('active', item.dataset.page === 'review');
      });
      window.scrollTo({top: 0, behavior: 'auto'});
      load(activeTab, false);
    });
    sidebar.appendChild(button);
  }

  function switchTab(key) {
    var known = TABS.some(function (tab) { return tab.key === key; });
    if (!known) return;
    activeTab = key;
    view.querySelectorAll('.p2-tab').forEach(function (button) {
      var on = button.dataset.tab === key;
      button.classList.toggle('is-active', on);
      button.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    view.querySelectorAll('.p2-panel').forEach(function (panel) {
      panel.classList.toggle('is-active', panel.dataset.panel === key);
    });
    load(key, false);
  }

  /* ------------------------------------------------------------------ */
  /* 取数                                                                */
  /* ------------------------------------------------------------------ */

  function apiPath(key) {
    if (key === 'wrong') return '/api/v06/review/wrong-book';
    if (key === 'weak') return '/api/v06/review/weak-points';
    if (key === 'trend') return '/api/v06/review/score-trend';
    var month = calendarMonth;
    return month ? '/api/v06/review/calendar?month=' + encodeURIComponent(month) : '/api/v06/review/calendar';
  }

  async function readJson(response) {
    var raw = await response.text();
    try {
      return JSON.parse(raw);
    } catch (error) {
      return {ok: false, error: {code: 'INVALID_RESPONSE', message: '返回内容不是合法 JSON。'}};
    }
  }

  function errorText(payload) {
    if (!payload) return '未知错误';
    if (typeof payload.error === 'string' && payload.error) return payload.error;
    var error = payload.error || {};
    return error.message || error.code || '未知错误';
  }

  function buildModel(key, payload) {
    if (key === 'wrong') return reviewCore.wrongBookModel(payload);
    if (key === 'weak') return reviewCore.weakPointModel(payload);
    if (key === 'calendar') return reviewCore.calendarModel(payload);
    return reviewCore.scoreTrendModel(payload);
  }

  async function load(key, force) {
    var slot = state[key];
    if (!slot) return;
    if (slot.busy) return;
    if (slot.loaded && !force) return;
    slot.busy = true;
    slot.loaded = false;
    pending += 1;
    updateRefreshState();
    showLoading(key);
    try {
      var response = await fetch(apiPath(key), {
        cache: 'no-store',
        headers: {Accept: 'application/json', 'X-StudyCheck-Session': sessionToken}
      });
      var payload = await readJson(response);
      var model = buildModel(key, payload);
      slot.model = model;
      slot.loaded = true;
      setAlert(key, model.dataError);
      render(key, model, payload);
    } catch (error) {
      slot.model = null;
      slot.loaded = false;
      setAlert(key, '');
      renderFailure(key, error && error.message ? error.message : '网络错误');
    } finally {
      slot.busy = false;
      pending -= 1;
      updateRefreshState();
    }
  }

  function updateRefreshState() {
    var button = view && view.querySelector('#p2Refresh');
    if (!button) return;
    button.disabled = pending > 0;
    button.textContent = pending > 0 ? '正在读取…' : '刷新';
  }

  function refresh() {
    calendarMonth = '';
    load('wrong', true);
    load('weak', true);
    load('calendar', true);
    load('trend', true);
  }

  function retryNote(key, message) {
    var body = clearBody(key);
    if (!body) return;
    var box = el('div', 'p2-failure');
    box.appendChild(el('strong', null, '读取失败'));
    box.appendChild(el('span', null, message));
    var again = el('button', 'secondary small', '重试');
    again.addEventListener('click', function () { load(key, true); });
    box.appendChild(again);
    body.appendChild(box);
  }

  function showLoading(key) {
    if (state[key].model) return;
    var body = clearBody(key);
    if (body) body.appendChild(el('p', 'p2-empty', '正在读取复盘数据…'));
  }

  function renderFailure(key, message) {
    setBadge(key, '读取失败');
    retryNote(key, '暂时拿不到这块数据（' + message + '）。云端恢复后点重试即可。');
  }

  function showEmpty(key, message) {
    setBadge(key, '暂无数据');
    var body = clearBody(key);
    if (body) body.appendChild(el('p', 'p2-empty', message));
  }

  function render(key, model, payload) {
    if (model.error) {
      setBadge(key, '读取失败');
      retryNote(key, model.error);
      return;
    }
    if (key === 'wrong') renderWrong(model, payload);
    else if (key === 'weak') renderWeak(model);
    else if (key === 'calendar') renderCalendar(model);
    else renderTrend(model);
  }

  /* ------------------------------------------------------------------ */
  /* 错题本                                                              */
  /* ------------------------------------------------------------------ */

  var GROUP_EMPTY = {
    high: '没有反复出现的问题，这一块保持住了。',
    medium: '暂时没有需要注意的问题。',
    low: '连轻微问题也没有，很干净。'
  };

  function renderWrong(model, payload) {
    var total = model.counts.items;
    var shown = 0;
    model.groups.forEach(function (group) { shown += group.items.length; });
    setBadge('wrong', total ? total + ' 条' : '暂无错题');
    var body = clearBody('wrong');
    if (!body) return;

    if (!total && !shown) {
      body.appendChild(el('p', 'p2-empty', '还没有错题记录，先完成一次提交再来。老师评分之后，这里会按严重程度把问题分组。'));
      return;
    }

    body.appendChild(statGrid([
      {label: '错题条目', value: model.counts.items, unit: '条'},
      {label: '涉及主题', value: model.counts.topics, unit: '类'},
      {label: '涉及作业', value: model.counts.assignments, unit: '份'},
      {label: '重复出现', value: model.counts.repeat, unit: '条', hint: '同一条问题在不同作业里再次出现'}
    ]));

    var data = payload && payload.data && typeof payload.data === 'object' ? payload.data : {};
    var hidden = Number(data.counts && data.counts.shown);
    if (Number.isFinite(hidden) && hidden > 0 && total > hidden) {
      body.appendChild(el('p', 'p2-lead', '为保持列表轻量，只显示最近 ' + hidden + ' 条，共 ' + total + ' 条。'));
    }

    var mastered = masteredModel(payload, readMastered());
    /* 渲染顺手把本地兜底表对齐服务端：服务端说没掌握的旧标记会被清掉，
     * 服务端说已掌握的写进本地，下次离线打开也能看到。 */
    saveMastered(masteredLocalMap(mastered, readMastered()));
    model.groups.forEach(function (group) {
      var block = el('section', 'p2-group');
      block.dataset.tone = group.tone;
      var head = el('div', 'p2-group-head');
      head.appendChild(el('h3', null, group.title));
      head.appendChild(el('span', 'p2-count', group.items.length + ' 条'));
      block.appendChild(head);

      if (!group.items.length) {
        block.appendChild(el('p', 'p2-empty', GROUP_EMPTY[group.key] || '这一类暂时是空的。'));
        body.appendChild(block);
        return;
      }

      var list = el('ul', 'p2-list');
      group.items.forEach(function (item) {
        var mark = mastered.byId[item.id] || {mastered: false};
        var row = el('li', 'p2-item');
        row.dataset.tone = item.severity;
        row.dataset.id = item.id;
        if (mark.mastered) row.classList.add('is-mastered');

        var label = el('label', 'p2-check');
        var box = document.createElement('input');
        box.type = 'checkbox';
        box.checked = !!mark.mastered;
        box.setAttribute('aria-label', '标记已掌握：' + item.title);
        box.addEventListener('change', function () {
          pushMastered(mastered, item.id, box.checked, row, box);
        });
        label.appendChild(box);
        label.appendChild(el('span', null, '已掌握'));
        row.appendChild(label);

        var main = el('div', 'p2-item-main');
        main.appendChild(el('strong', 'p2-item-title', item.title));
        main.appendChild(el('span', 'p2-item-meta', item.meta));
        if (item.hint) main.appendChild(el('small', 'p2-item-hint', item.hint));
        var tags = el('div', 'p2-tags');
        tags.appendChild(el('span', 'p2-pill', item.severityLabel));
        if (item.appearances > 1) tags.appendChild(el('span', 'p2-pill', '出现 ' + item.appearances + ' 次'));
        main.appendChild(tags);
        row.appendChild(main);
        list.appendChild(row);
      });
      block.appendChild(list);
      body.appendChild(block);
    });
  }

  /* 勾选 / 取消「已掌握」：先落本地（离线也有反馈），再同步服务端。
   * 同步失败不静默：乐观更新保留，但用提示条说清「只记在这台机器上」。 */
  async function pushMastered(model, rowId, wanted, row, box) {
    row.classList.toggle('is-mastered', wanted);
    var map = readMastered();
    if (wanted) map[rowId] = true;
    else delete map[rowId];
    saveMastered(map);
    var mark = model && model.byId ? model.byId[rowId] : null;
    if (mark) {
      mark.mastered = wanted;
      mark.source = 'local';
    }
    var request = masteredRequest(model, rowId, wanted);
    if (!request) {
      setAlert('wrong', '这条错题缺少作业编号，只能记在这台机器上。');
      return;
    }
    if (box) box.disabled = true;
    try {
      var response = await fetch(MASTERED_ENDPOINT, {
        method: 'POST',
        cache: 'no-store',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'application/json',
          'X-StudyCheck-Session': sessionToken
        },
        body: JSON.stringify(request)
      });
      var payload = await readJson(response);
      if (!response.ok || !payload || payload.ok === false) {
        setAlert('wrong', '这条「已掌握」还没同步到服务端（' + errorText(payload) + '），先记在这台机器上。');
        return;
      }
      if (mark) mark.source = 'server';
      setAlert('wrong', '');
    } catch (error) {
      setAlert('wrong', '网络断了，这条「已掌握」只记在这台机器上；恢复网络后再点一次就能同步。');
    } finally {
      if (box) box.disabled = false;
    }
  }

  /* ------------------------------------------------------------------ */
  /* 薄弱点                                                              */
  /* ------------------------------------------------------------------ */

  function renderWeak(model) {
    setBadge('weak', model.summary.topics ? model.summary.topics + ' 类' : '暂无薄弱点');
    var body = clearBody('weak');
    if (!body) return;

    if (model.empty) {
      body.appendChild(el('p', 'p2-empty', '还没有薄弱点。同一类问题出现两次以上才会进这个列表，先完成一次提交再来。'));
      return;
    }

    body.appendChild(statGrid([
      {label: '薄弱主题', value: model.summary.topics, unit: '类'},
      {label: '最近好转', value: model.summary.improving, unit: '类'},
      {label: '最近变差', value: model.summary.worsening, unit: '类'},
      {label: '没有变化', value: model.summary.steady, unit: '类'}
    ]));

    var meta = el('p', 'p2-lead', '比较窗口：最近 ' + model.summary.windowDays + ' 天 vs 之前 ' + model.summary.windowDays + ' 天' +
      (model.summary.referenceDate ? ' · 参照日期 ' + model.summary.referenceDate : ''));
    body.appendChild(meta);

    var list = el('ul', 'p2-topics');
    model.topics.forEach(function (topic) {
      var row = el('li', 'p2-topic');
      row.dataset.tone = topic.tone;
      var head = el('div', 'p2-topic-head');
      head.appendChild(el('strong', 'p2-topic-name', topic.topic));
      head.appendChild(el('span', 'p2-pill', topic.countLabel));
      head.appendChild(el('span', 'p2-pill p2-pill-trend', topic.trendLabel));
      if (topic.severityLabel) head.appendChild(el('span', 'p2-pill', topic.severityLabel));
      row.appendChild(head);
      row.appendChild(el('span', 'p2-topic-meta', topic.hint));
      if (topic.assignmentsText) row.appendChild(el('small', 'p2-topic-meta', '出现在：' + topic.assignmentsText));
      list.appendChild(row);
    });
    body.appendChild(list);
  }

  /* ------------------------------------------------------------------ */
  /* 学习日历                                                            */
  /* ------------------------------------------------------------------ */

  function shiftMonth(step) {
    var model = state.calendar.model;
    var base = calendarMonth || (model && model.month) || '';
    var matched = /^(\d{4})-(\d{2})$/.exec(base);
    if (!matched) return;
    var year = Number(matched[1]);
    var month = Number(matched[2]) + step;
    if (month < 1) { month = 12; year -= 1; }
    if (month > 12) { month = 1; year += 1; }
    calendarMonth = year + '-' + (month < 10 ? '0' + month : String(month));
    load('calendar', true);
  }

  function renderCalendar(model) {
    setBadge('calendar', model.cells.length ? model.monthLabel : '暂无记录');
    var body = clearBody('calendar');
    if (!body) return;

    var head = el('div', 'p2-cal-head');
    var nav = el('div', 'p2-month-nav');
    var prev = el('button', 'p2-month-step', '‹');
    prev.type = 'button';
    prev.setAttribute('aria-label', '上一个月');
    prev.addEventListener('click', function () { shiftMonth(-1); });
    var next = el('button', 'p2-month-step', '›');
    next.type = 'button';
    next.setAttribute('aria-label', '下一个月');
    next.addEventListener('click', function () { shiftMonth(1); });
    nav.appendChild(prev);
    nav.appendChild(el('strong', 'p2-month-label', model.monthLabel));
    nav.appendChild(next);
    head.appendChild(nav);
    head.appendChild(el('span', 'p2-cal-legend', '颜色越深学得越多'));
    body.appendChild(head);

    body.appendChild(statGrid([
      {label: '学习天数', value: model.summary.activeDays, unit: '天'},
      {label: '累计时长', value: reviewCore.formatMinutes(model.summary.totalMinutes)},
      {label: '提交次数', value: model.summary.totalSubmissions, unit: '次'},
      {label: '通过', value: model.summary.passed, unit: '次'},
      {label: '日均分', value: model.summary.avgScore === null ? '—' : model.summary.avgScore + '%'},
      {label: '连续学习', value: model.summary.streakCurrent, unit: '天', hint: '最长 ' + model.summary.streakLongest + ' 天'}
    ]));

    if (!model.cells.length) {
      body.appendChild(el('p', 'p2-empty', '这个月还没有学习记录，换一段学习之后这里就会有热力格。'));
      return;
    }

    var weekdays = el('div', 'p2-cal-weekdays');
    model.weekdays.forEach(function (name) {
      weekdays.appendChild(el('span', 'p2-weekday', name));
    });
    body.appendChild(weekdays);

    var grid = el('div', 'p2-cal-grid');
    for (var i = 0; i < model.leading; i += 1) {
      var blank = el('div', 'p2-day p2-day-blank');
      blank.setAttribute('aria-hidden', 'true');
      grid.appendChild(blank);
    }
    model.cells.forEach(function (cell) {
      var node = el('div', 'p2-day');
      node.dataset.level = String(cell.level);
      if (cell.active) node.classList.add('is-active');
      node.title = cell.hint;
      node.appendChild(el('span', 'p2-day-num', String(cell.day)));
      if (cell.minutes >= 1) node.appendChild(el('span', 'p2-day-meta', Math.round(cell.minutes) + ' 分'));
      grid.appendChild(node);
    });
    body.appendChild(grid);
    body.appendChild(el('p', 'p2-lead', '悬停格子可以看到当天的具体时长与提交次数。'));
  }

  /* ------------------------------------------------------------------ */
  /* 成绩趋势                                                            */
  /* ------------------------------------------------------------------ */

  function chartCoords(model) {
    if (model.polyline) {
      return model.polyline.split(' ').map(function (pair) {
        var parts = pair.split(',');
        return {x: Number(parts[0]), y: Number(parts[1])};
      });
    }
    if (model.points.length === 1) {
      var only = model.points[0];
      return [{x: 0, y: Math.max(0, Math.min(40, 40 - only.percent * 0.4))}];
    }
    return [];
  }

  function buildChart(model) {
    var wrap = el('div', 'p2-chart');
    var dots = chartCoords(model);
    var parts = [
      '<svg class="p2-chart-svg" viewBox="0 0 100 40" role="img" aria-label="成绩趋势折线图">',
      '<line class="p2-chart-grid" x1="0" y1="20" x2="100" y2="20" vector-effect="non-scaling-stroke"></line>',
      '<line class="p2-chart-grid" x1="0" y1="40" x2="100" y2="40" vector-effect="non-scaling-stroke"></line>'
    ];
    if (model.areaPolyline) {
      parts.push('<polygon class="p2-chart-area" points="' + model.areaPolyline + '"></polygon>');
    }
    if (model.polyline) {
      parts.push('<polyline class="p2-chart-line" points="' + model.polyline + '" vector-effect="non-scaling-stroke"></polyline>');
    }
    dots.forEach(function (dot, index) {
      var tone = model.points[index] ? model.points[index].tone : 'muted';
      parts.push('<circle class="p2-chart-dot" data-tone="' + tone + '" cx="' + dot.x.toFixed(1) +
        '" cy="' + dot.y.toFixed(1) + '" r="1.6" vector-effect="non-scaling-stroke"></circle>');
    });
    parts.push('</svg>');
    wrap.innerHTML = parts.join('');
    return wrap;
  }

  function renderTrend(model) {
    setBadge('trend', model.points.length ? model.points.length + ' 次提交' : '暂无成绩');
    var body = clearBody('trend');
    if (!body) return;

    if (model.empty) {
      body.appendChild(el('p', 'p2-empty', '还没有成绩记录，先完成一次提交并等老师评分。'));
      return;
    }

    body.appendChild(statGrid([
      {label: '提交次数', value: model.summary.count, unit: '次'},
      {label: '平均分', value: model.summary.average === null ? '—' : model.summary.average + '%'},
      {label: '最高', value: model.summary.best === null ? '—' : model.summary.best + '%'},
      {label: '最低', value: model.summary.worst === null ? '—' : model.summary.worst + '%'},
      {label: '通过率', value: model.summary.passRate + '%', hint: '按 60% 计'}
    ]));

    body.appendChild(buildChart(model));

    var line = el('div', 'p2-trend-line');
    line.dataset.tone = model.summary.trend === 'up' ? 'good' : model.summary.trend === 'down' ? 'warn' : 'muted';
    line.appendChild(el('strong', null, model.summary.trendLabel));
    line.appendChild(el('span', null, '平均 ' + (model.summary.average === null ? '—' : model.summary.average + '%') +
      ' · 最高 ' + (model.summary.best === null ? '—' : model.summary.best + '%') +
      ' · 最低 ' + (model.summary.worst === null ? '—' : model.summary.worst + '%')));
    if (model.summary.delta !== null) {
      var sign = model.summary.delta > 0 ? '+' : '';
      line.appendChild(el('small', null, '首次 ' + (model.summary.first === null ? '—' : model.summary.first + '%') +
        ' → 最近 ' + (model.summary.last === null ? '—' : model.summary.last + '%') + '（' + sign + model.summary.delta + '）'));
    }
    body.appendChild(line);

    var list = el('ul', 'p2-points');
    model.points.slice(-8).forEach(function (point) {
      var row = el('li', 'p2-point');
      row.dataset.tone = point.tone;
      row.appendChild(el('span', 'p2-point-date', point.label));
      row.appendChild(el('strong', null, point.percent + '%'));
      if (point.teacherPercent !== null) row.appendChild(el('span', 'p2-point-meta', '教师 ' + point.teacherPercent + '%'));
      if (point.finalPercent !== null) row.appendChild(el('span', 'p2-point-meta', '最终 ' + point.finalPercent + '%'));
      list.appendChild(row);
    });
    body.appendChild(list);
    if (model.points.length > 8) {
      body.appendChild(el('p', 'p2-lead', '只列出最近 8 次提交，曲线包含全部 ' + model.points.length + ' 次。'));
    }
  }

  /* ------------------------------------------------------------------ */
  /* 启动                                                                */
  /* ------------------------------------------------------------------ */

  function boot() {
    if (!ensureView()) return;
    ensureNav();
    /* 复盘数据按需取：没切到这个页签就不打扰后端 */
    if (view.classList.contains('active')) load(activeTab, false);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.StudyCheckP2 = {
    refresh: refresh,
    switchTab: switchTab,
    state: state,
    view: function () { return view; },
    /* 纯逻辑出口：给 node 单测用，不依赖 DOM */
    masteredModel: masteredModel,
    masteredLocalMap: masteredLocalMap,
    masteredRequest: masteredRequest,
    masteredKeyOf: masteredKeyOf,
    masteredEndpoint: MASTERED_ENDPOINT
  };
})();
