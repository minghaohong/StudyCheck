/* 我的课表（阶段①）：粘贴文本 → 预览逐项核对 → 确认 → 上传云端。
   只操作本地服务接口，原图与草稿不出本机。

   纯逻辑（建草稿 / 改一格 / 删一节 / 问题分级 / 角标）在 schedule_core.js，
   这一层只管 DOM 和请求；core 是 UMD，node --test 可以直接 require。 */
(function scheduleModule() {
  const nav = document.querySelector('.nav-item[data-view="schedule"]');
  const page = document.querySelector('[data-page="schedule"]');
  if (!nav || !page) return;

  const WEEKDAYS = [
    [1, '周一'], [2, '周二'], [3, '周三'], [4, '周四'], [5, '周五'], [6, '周六'], [7, '周日'],
  ];
  const PARITY = [['all', '每周'], ['odd', '单周'], ['even', '双周']];

  /* 页面没引 schedule_core.js 时补一个；加载完成前用下面的兜底实现。 */
  function ensureCore() {
    if (typeof window === 'undefined' || window.ScheduleCore) return;
    if (typeof document === 'undefined') return;
    if (!document.head || document.querySelector('script[data-schedule-core]')) return;
    const el = document.createElement('script');
    el.src = 'schedule_core.js';
    el.async = false;
    el.setAttribute('data-schedule-core', '1');
    el.onerror = () => { /* 单文件打开时拿不到就算了，走兜底 */ };
    document.head.appendChild(el);
  }

  function fallbackCore() {
    const empty = () => ({
      schema_version: '1.0',
      semester: { name: '', start_date: '', weeks: 18, timezone: 'Asia/Shanghai' },
      preferences: {
        daily_minutes: 60, earliest: '08:00', latest: '22:30', weekend_ok: true, notes: '',
        weights: { morning: 3, afternoon: 3, evening: 3, weekend: 3, spread: 3 },
      },
      entries: [],
      unavailable: [],
    });
    return {
      createDraft(preview) {
        const source = preview && typeof preview === 'object' ? preview : {};
        const base = empty();
        return {
          schema_version: source.schema_version || base.schema_version,
          semester: Object.assign({}, base.semester, source.semester || {}),
          preferences: Object.assign({}, base.preferences, source.preferences || {}),
          entries: Array.isArray(source.entries) ? source.entries.slice() : [],
          unavailable: Array.isArray(source.unavailable) ? source.unavailable.slice() : [],
        };
      },
      applyCellChange(draft, index, key, value) {
        const entry = draft && Array.isArray(draft.entries) ? draft.entries[index] : null;
        if (!entry) return draft;
        if (key === 'parity') {
          const weeks = entry.weeks || { from: 1, to: (draft.semester && draft.semester.weeks) || 18 };
          entry.weeks = Object.assign({}, weeks, { parity: value });
        } else if (key === 'weekday') {
          entry.weekday = Number(value);
        } else if (key) {
          entry[key] = value;
        }
        return draft;
      },
      removeEntry(draft, index) {
        if (draft && Array.isArray(draft.entries) && index >= 0 && index < draft.entries.length) {
          draft.entries.splice(index, 1);
        }
        return draft;
      },
      summarizeIssues(issues) {
        const list = Array.isArray(issues) ? issues : [];
        const errors = list.filter((item) => item && item.level === 'error');
        const warnings = list.filter((item) => !item || item.level !== 'error');
        return {
          errors: errors.map((item) => `必须修正：${item.message}`),
          warnings: warnings.map((item) => `请确认：${(item && item.message) || ''}`),
          blocking: errors.map((item) => item.message),
        };
      },
      badgeFor(summary) {
        const source = summary || {};
        const count = Array.isArray(source.entryCount) ? source.entryCount.length : Number(source.entryCount) || 0;
        const blocking = Array.isArray(source.blocking) ? source.blocking.length : Number(source.blocking) || 0;
        if (!count) return { text: '未确认', tone: 'warn' };
        if (blocking) return { text: '需要修正', tone: 'error' };
        if (Number(source.conflicts) > 0) return { text: '请核对', tone: 'warn' };
        return { text: '待确认', tone: 'ok' };
      },
      formatCount(n) {
        const value = Number(n);
        return `${Number.isFinite(value) && value > 0 ? Math.floor(value) : 0} 节`;
      },
      mergeParsed(preview, current) {
        const source = preview && typeof preview === 'object' ? preview : {};
        if (source.schedule) return this.createDraft(source.schedule);
        return current;
      },
      normalizeWeights(raw) {
        const source = raw && typeof raw === 'object' ? raw : {};
        const clamp = (value) => {
          const number = Number(value);
          if (!Number.isFinite(number)) return 3;
          return Math.max(0, Math.min(5, Math.round(number)));
        };
        return {
          morning: clamp(source.morning), afternoon: clamp(source.afternoon),
          evening: clamp(source.evening), weekend: clamp(source.weekend), spread: clamp(source.spread),
        };
      },
      applyPreference(draft, patch) {
        const base = draft && typeof draft === 'object' ? draft : {};
        const current = base.preferences && typeof base.preferences === 'object' ? base.preferences : {};
        const change = patch && typeof patch === 'object' ? patch : {};
        return Object.assign({}, base, {
          preferences: Object.assign({}, current, {
            notes: change.notes === undefined ? (current.notes || '') : String(change.notes || '').slice(0, 200),
            weights: this.normalizeWeights(
              change.weights === undefined ? current.weights : Object.assign({}, current.weights, change.weights)
            ),
          }),
        });
      },
      describeWeights(raw) {
        const w = this.normalizeWeights(raw);
        const labels = { morning: '上午', afternoon: '下午', evening: '晚上' };
        const parts = [];
        ['morning', 'afternoon', 'evening'].forEach((key) => {
          if (w[key] >= 4) parts.push(labels[key] + '优先');
          else if (w[key] <= 1) parts.push('尽量避开' + labels[key]);
        });
        if (w.weekend >= 4) parts.push('周末优先');
        else if (w.weekend <= 1) parts.push('尽量不占周末');
        if (w.spread >= 4) parts.push('每天少排一点');
        else if (w.spread <= 2) parts.push('集中几天做完');
        return parts.length ? parts.join(' · ') : '无特别偏好';
      },
      // ---- 格子填课表的降级实现（与 ScheduleCore 同契约，够渲染用）----
      GRID_START_HOUR: 8,
      GRID_END_HOUR: 22,
      GRID_HOURS: Array.from({ length: 14 }, (_, i) => 8 + i),
      GRID_BUSY_COURSE: '有课',
      createGrid() {
        const g = {};
        for (let d = 1; d <= 7; d += 1) for (let h = 8; h < 22; h += 1) g[`${d}-${h}`] = false;
        return g;
      },
      toggleCell(g, d, h) {
        const key = `${d}-${h}`;
        if (!(key in g)) return g;
        return Object.assign({}, g, { [key]: !g[key] });
      },
      setCell(g, d, h, on) {
        const key = `${d}-${h}`;
        if (!(key in g)) return g;
        return Object.assign({}, g, { [key]: Boolean(on) });
      },
      countBusy(g) { return Object.values(g).filter(Boolean).length; },
      hourLabel(h) { return `${String(h).padStart(2, '0')}:00–${String(h + 1).padStart(2, '0')}:00`; },
      gridToEntries(g) {
        const entries = [];
        for (let d = 1; d <= 7; d += 1) {
          let run = null;
          for (let h = 8; h <= 22; h += 1) {
            const busy = h < 22 && Boolean(g[`${d}-${h}`]);
            if (busy && run === null) run = h;
            if (!busy && run !== null) {
              entries.push({
                course: '有课', weekday: d,
                start: `${String(run).padStart(2, '0')}:00`,
                end: `${String(h).padStart(2, '0')}:00`,
                location: '', parity: 'all',
              });
              run = null;
            }
          }
        }
        return entries;
      },
      entriesToGrid(entries, base) {
        const out = Object.assign({}, base || this.createGrid());
        (entries || []).forEach((e) => {
          const d = Number(e.weekday);
          if (!(d >= 1 && d <= 7)) return;
          const toMin = (v) => {
            const m = /^(\d{1,2}):(\d{2})$/.exec(String(v || ''));
            return m ? Number(m[1]) * 60 + Number(m[2]) : null;
          };
          const s = toMin(e.start);
          const x = toMin(e.end);
          if (s === null || x === null || x <= s) return;
          for (let h = 8; h < 22; h += 1) {
            if (s < (h + 1) * 60 && x > h * 60) out[`${d}-${h}`] = true;
          }
        });
        return out;
      },
    };
  }

  let fallback = null;
  function core() {
    if (typeof window !== 'undefined' && window.ScheduleCore) return window.ScheduleCore;
    if (!fallback) fallback = fallbackCore();
    return fallback;
  }
  ensureCore();

  const els = {
    text: document.getElementById('scheduleText'),
    parse: document.getElementById('scheduleParse'),
    draft: document.getElementById('scheduleDraft'),
    confirm: document.getElementById('scheduleConfirm'),
    push: document.getElementById('schedulePush'),
    pull: document.getElementById('schedulePull'),
    status: document.getElementById('scheduleStatus'),
    issues: document.getElementById('scheduleIssues'),
    unparsed: document.getElementById('scheduleUnparsed'),
    list: document.getElementById('scheduleList'),
    badge: document.getElementById('scheduleBadge'),
    count: document.getElementById('scheduleCount'),
    note: document.getElementById('scheduleNote'),
    weights: document.getElementById('scheduleWeights'),
    prefSummary: document.getElementById('schedulePrefSummary'),
    prefHint: document.getElementById('schedulePrefHint'),
    dropZone: document.getElementById('scheduleDropZone'),
    photoInput: document.getElementById('schedulePhotoInput'),
    grid: document.getElementById('scheduleGrid'),
    gridCount: document.getElementById('scheduleGridCount'),
    prefill: document.getElementById('schedulePrefill'),
    thumbs: document.getElementById('evidenceThumbs'),
    analysis: document.getElementById('timetableAnalysis'),
    analysisBadge: document.getElementById('timetableAnalysisBadge'),
    analysisStatus: document.getElementById('timetableAnalysisStatus'),
  };

  let draft = core().createDraft({});
  let busy = false;

  /* 权重下拉的措辞。spread 语义与其余四项相反（低=集中），单独一套，
     否则学生看到「0 · 尽量避开」会以为是在关掉「分散安排」这个功能。 */
  const BAND_CHOICES = [
    ['0', '0 · 尽量避开'], ['1', '1 · 不太想'], ['2', '2 · 少一点'],
    ['3', '3 · 都可以'], ['4', '4 · 比较想'], ['5', '5 · 优先'],
  ];
  const SPREAD_CHOICES = [
    ['0', '0 · 集中几天做完'], ['1', '1 · 偏向集中'], ['2', '2 · 稍微集中'],
    ['3', '3 · 都可以'], ['4', '4 · 每天少排一点'], ['5', '5 · 尽量平均分摊'],
  ];

  function weightSelects() {
    if (!els.weights) return [];
    return Array.from(els.weights.querySelectorAll('select[data-weight]'));
  }

  function initWeights() {
    weightSelects().forEach((select) => {
      if (select.options.length) return;
      const choices = select.dataset.weight === 'spread' ? SPREAD_CHOICES : BAND_CHOICES;
      choices.forEach(([value, label]) => {
        const option = document.createElement('option');
        option.value = value;
        option.textContent = label;
        select.appendChild(option);
      });
      select.value = '3';
    });
  }

  /* DOM → draft：只写偏好，不动课表条目。 */
  function readPreference(current) {
    const api = core();
    if (!els.weights) return current;
    const weights = {};
    weightSelects().forEach((select) => {
      weights[select.dataset.weight] = select.value;
    });
    return api.applyPreference(current, {
      notes: els.note ? els.note.value : '',
      weights: weights,
    });
  }

  /* draft → DOM：从云端读回或换机后，界面要显示学生上次填的偏好。 */
  function renderPreference() {
    const api = core();
    const prefs = (draft && draft.preferences) || {};
    if (els.note && els.note.value !== (prefs.notes || '')) {
      els.note.value = prefs.notes || '';
    }
    const weights = api.normalizeWeights(prefs.weights);
    weightSelects().forEach((select) => {
      const key = select.dataset.weight;
      if (weights[key] !== undefined) select.value = String(weights[key]);
    });
    if (els.prefSummary) {
      const summary = api.describeWeights(weights);
      els.prefSummary.textContent = summary;
      els.prefSummary.className = summary === '无特别偏好' ? 'badge' : 'badge accent';
    }
  }

  function setStatus(text, kind) {
    if (!els.status) return;
    els.status.textContent = text || '';
    els.status.style.color = kind === 'error' ? '#b91c1c' : kind === 'ok' ? '#15803d' : '#64748b';
  }

  async function post(action, body) {
    const session = new URLSearchParams(window.location.search).get('session') || '';
    const response = await fetch(`/api/schedule/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-StudyCheck-Session': session },
      body: JSON.stringify(body || {}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      const detail = data.error || {};
      const error = new Error(detail.message || (typeof data.error === 'string' ? data.error : `课表操作失败（HTTP ${response.status}）`));
      error.code = detail.code || '';
      error.detail = detail;
      throw error;
    }
    return data.result;
  }

  function optionList(pairs, value) {
    return pairs.map(([key, label]) => `<option value="${key}"${String(key) === String(value) ? ' selected' : ''}>${label}</option>`).join('');
  }

  function renderIssues(issues) {
    if (!els.issues) return;
    const summary = core().summarizeIssues(issues);
    const items = [
      ...summary.errors.map((message) => ({ message, color: '#b91c1c' })),
      ...summary.warnings.map((message) => ({ message, color: '#b45309' })),
    ];
    if (!items.length) {
      els.issues.hidden = true;
      els.issues.innerHTML = '';
      return;
    }
    els.issues.hidden = false;
    els.issues.innerHTML = items
      .map((item) => `<li style="color:${item.color}">${item.message}</li>`)
      .join('');
  }

  function renderUnparsed(lines) {
    if (!els.unparsed) return;
    if (!lines || !lines.length) {
      els.unparsed.hidden = true;
      els.unparsed.innerHTML = '';
      return;
    }
    els.unparsed.hidden = false;
    els.unparsed.innerHTML = lines.map((line) => `<li>没读懂：${line}</li>`).join('');
  }

  let viewMode = 'grid'; // 'grid' = 周视图, 'table' = 列表

  function renderEntries() {
    if (els.count) els.count.textContent = core().formatCount(draft.entries.length);
    if (!draft.entries.length) {
      els.list.className = 'empty';
      els.list.innerHTML = `<div class="empty-art">📋</div><h3>还没有课表内容</h3>
        <p>拖微信截图到左边的框里，或粘贴文本，一键识别。</p>
        <div class="empty-tips">
          <div class="empty-tip"><span>📷</span><p><strong>拖入图片</strong><br>从微信/相册拖课表截图</p></div>
          <div class="empty-tip"><span>📋</span><p><strong>Ctrl+V 粘贴</strong><br>截图后直接粘贴</p></div>
          <div class="empty-tip"><span>✏️</span><p><strong>手动粘贴</strong><br>一节课一行文本</p></div>
        </div>`;
      return;
    }
    els.list.className = '';

    // 视图切换栏
    const toggleBar = `
      <div class="view-toggle">
        <button class="view-toggle-btn${viewMode === 'grid' ? ' active' : ''}" data-view="grid">📅 周视图</button>
        <button class="view-toggle-btn${viewMode === 'table' ? ' active' : ''}" data-view="table">📋 列表</button>
      </div>`;

    // 检测冲突
    const conflicts = findConflicts(draft.entries);

    if (viewMode === 'grid') {
      els.list.innerHTML = toggleBar + renderWeeklyGrid(draft.entries, conflicts);
    } else {
      els.list.innerHTML = toggleBar + renderTable(draft.entries, conflicts);
    }

    // 绑定视图切换
    els.list.querySelectorAll('[data-view]').forEach((btn) => {
      btn.addEventListener('click', () => {
        viewMode = btn.dataset.view;
        renderEntries();
      });
    });
    // 绑定删除
    els.list.querySelectorAll('[data-remove]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.dataset.remove);
        readDom();
        draft = core().removeEntry(draft, idx);
        renderEntries();
        setStatus('已删除一节课。', 'ok');
      });
    });
    // 表格模式：绑定输入
    if (viewMode === 'table') {
      els.list.querySelectorAll('tr[data-index]').forEach((row) => {
        const index = Number(row.dataset.index);
        row.querySelectorAll('[data-k]').forEach((field) => {
          field.addEventListener('change', () => {
            draft = core().applyCellChange(draft, index, field.dataset.k, field.value);
            renderEntries();
          });
        });
      });
    }
    // 周视图：点击色块跳到列表编辑
    els.list.querySelectorAll('[data-grid-index]').forEach((block) => {
      block.addEventListener('click', () => {
        viewMode = 'table';
        renderEntries();
      });
    });
  }

  function findConflicts(entries) {
    const set = new Set();
    for (let i = 0; i < entries.length; i++) {
      for (let j = i + 1; j < entries.length; j++) {
        const a = entries[i], b = entries[j];
        if (a.weekday === b.weekday && a.start < b.end && b.start < a.end) {
          set.add(i); set.add(j);
        }
      }
    }
    return set;
  }

  function renderWeeklyGrid(entries, conflicts) {
    const DAYS = [1, 2, 3, 4, 5, 6, 7];
    const DAY_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
    // 找时间范围
    let minH = 23, maxH = 0;
    entries.forEach((e) => {
      const s = parseInt(e.start, 10) || 8;
      const en = parseInt(e.end, 10) || 22;
      if (s < minH) minH = s;
      if (en > maxH) maxH = en;
    });
    if (minH > maxH) { minH = 8; maxH = 22; }
    minH = Math.max(0, minH - 1);
    maxH = Math.min(24, maxH + 1);

    const hours = [];
    for (let h = minH; h < maxH; h++) hours.push(h);

    // 颜色分配
    const courseColors = {};
    const palette = ['rgba(var(--accent-rgb),.16)', 'rgba(21,148,197,.14)', 'rgba(21,149,104,.14)', 'rgba(180,83,9,.14)', 'rgba(185,28,28,.12)', 'rgba(124,58,237,.14)', 'rgba(14,165,164,.14)'];
    let ci = 0;

    let gridHTML = '<div class="weekly-grid">';
    // 表头
    gridHTML += '<div class="wg-cell wg-corner"></div>';
    DAY_LABELS.forEach((label, i) => {
      gridHTML += `<div class="wg-cell wg-day${i >= 5 ? ' wg-weekend' : ''}">${label}</div>`;
    });
    // 时间行
    hours.forEach((h) => {
      gridHTML += `<div class="wg-cell wg-time">${String(h).padStart(2, '0')}:00</div>`;
      DAYS.forEach((day) => {
        gridHTML += `<div class="wg-cell wg-slot${day >= 6 ? ' wg-weekend' : ''}" data-day="${day}" data-hour="${h}"></div>`;
      });
    });
    gridHTML += '</div>';

    // 浮动课块（绝对定位）
    gridHTML += '<div class="weekly-overlay">';
    entries.forEach((entry, index) => {
      const startH = parseInt(entry.start, 10) || 8;
      const startM = parseInt((entry.start || '08:00').split(':')[1], 10) || 0;
      const endH = parseInt(entry.end, 10) || 9;
      const endM = parseInt((entry.end || '09:00').split(':')[1], 10) || 0;
      const topPct = ((startH - minH) * 60 + startM) / ((maxH - minH) * 60) * 100;
      const heightPct = ((endH - startH) * 60 + (endM - startM)) / ((maxH - minH) * 60) * 100;
      const leftPct = (entry.weekday - 1) / 7 * 100;
      const widthPct = 100 / 7;

      if (!courseColors[entry.course]) {
        courseColors[entry.course] = palette[ci % palette.length];
        ci++;
      }
      const bg = courseColors[entry.course];
      const isConflict = conflicts.has(index);
      const parityLabel = entry.weeks && entry.weeks.parity !== 'all' ? (entry.weeks.parity === 'odd' ? '单周' : '双周') : '';

      gridHTML += `
        <div class="wg-course${isConflict ? ' wg-conflict' : ''}" data-grid-index="${index}"
             style="top:${topPct}%;height:${heightPct}%;left:${leftPct}%;width:${widthPct}%;background:${bg}">
          <strong>${escapeAttr(entry.course)}</strong>
          <small>${entry.start}-${entry.end}${entry.location ? ' · ' + escapeAttr(entry.location) : ''}${parityLabel ? ' · ' + parityLabel : ''}</small>
        </div>`;
    });
    gridHTML += '</div>';
    return gridHTML;
  }

  function renderTable(entries, conflicts) {
    const rows = entries.map((entry, index) => `
      <tr data-index="${index}" class="${conflicts.has(index) ? 'row-conflict' : ''}">
        <td><input data-k="course" value="${escapeAttr(entry.course)}" style="width:120px"></td>
        <td><select data-k="weekday">${optionList(WEEKDAYS, entry.weekday)}</select></td>
        <td><input data-k="start" type="time" value="${escapeAttr(entry.start)}"></td>
        <td><input data-k="end" type="time" value="${escapeAttr(entry.end)}"></td>
        <td><input data-k="location" value="${escapeAttr(entry.location || '')}" style="width:80px"></td>
        <td><select data-k="parity">${optionList(PARITY, entry.weeks ? entry.weeks.parity : 'all')}</select></td>
        <td><button class="secondary small" data-remove="${index}" title="删除这一节">✕</button></td>
      </tr>`).join('');
    return `
      <div style="overflow-x:auto">
        <table class="schedule-table">
          <thead><tr>
            <th>课程</th><th>星期</th>
            <th>开始</th><th>结束</th>
            <th>地点</th><th>周次</th><th></th>
          </tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
      ${conflicts.size ? `<p class="conflict-note">⚠️ 有 ${Math.floor(conflicts.size / 2)} 处时间重叠（已标红），请调整后确认。</p>` : ''}`;
  }

  function escapeAttr(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  }

  function readDom() {
    if (!els.list) return;
    const api = core();
    els.list.querySelectorAll('tr[data-index]').forEach((row) => {
      const index = Number(row.dataset.index);
      row.querySelectorAll('[data-k]').forEach((field) => {
        draft = api.applyCellChange(draft, index, field.dataset.k, field.value);
      });
    });
    draft = readPreference(draft);
  }

  function applyPreview(result) {
    const api = core();
    const payload = result || {};
    // 照片认出了文字但没整理成条目：把文字回填文本框，让学生手工修，不能干瞪眼。
    const parsedCount = (payload.entries || []).length;
    if (!parsedCount && payload.extracted_text && els.text && !els.text.value.trim()) {
      els.text.value = payload.extracted_text;
    }
    draft = api.mergeParsed(payload, draft);
    // 带课名条目与格子同步：认出来的课也把对应格子点亮，忙时一致。
    namedEntries = draft.entries.filter((e) => e.course !== api.GRID_BUSY_COURSE);
    if (parsedCount) {
      grid = api.entriesToGrid(draft.entries, grid);
      renderGrid();
      draft = Object.assign({}, draft, { entries: composeEntries() });
    }
    if (!draft.semester) draft.semester = { weeks: 18 };
    const summary = api.summarizeIssues(payload.issues);
    const blocking = payload.blocking && payload.blocking.length ? payload.blocking : summary.blocking;
    const conflicts = payload.conflicts || 0;
    renderEntries();
    renderPreference();
    renderIssues(payload.issues);
    if (payload.unparsed) renderUnparsed(payload.unparsed);
    if (els.badge) {
      els.badge.textContent = api.badgeFor({
        blocking: blocking,
        conflicts: conflicts,
        entryCount: draft.entries.length,
      }).text;
    }
    setStatus(
      blocking.length
        ? `有 ${blocking.length} 处必须修正，改完才能确认。`
        : conflicts
          ? `解析出 ${draft.entries.length} 节，有 ${conflicts} 处时间重叠，请核对后确认。`
          : `解析出 ${draft.entries.length} 节，没有发现冲突，可以确认。`,
      blocking.length ? 'error' : 'ok',
    );
  }

  async function withBusy(button, task) {
    if (busy) return;
    busy = true;
    const label = button ? button.textContent : '';
    if (button) button.textContent = '处理中…';
    try {
      await task();
    } finally {
      busy = false;
      if (button) button.textContent = label;
    }
  }

  initWeights();
  renderPreference();
  weightSelects().forEach((select) => {
    select.addEventListener('change', () => {
      draft = readPreference(draft);
      renderPreference();
    });
  });
  els.note?.addEventListener('input', () => {
    draft = readPreference(draft);
    if (els.prefSummary) els.prefSummary.textContent = core().describeWeights(draft.preferences.weights);
  });

  /* ---------------------------------------------------------------
     格子填课表（0.9.14）：点格子标「有课」；照片=凭证（可选预填）
     --------------------------------------------------------------- */
  let grid = core().createGrid();
  let namedEntries = [];   // 文本/照片解析出的带课名条目（与格子互补）
  let evidenceItems = [];  // [{data_url, name, mime}] 最多 3 张凭证

  function composeEntries() {
    // 格子产生的「有课」块与带课名条目时间重叠时，让位给课名条目（避免假冲突）
    const named = namedEntries;
    const overlaps = (a, b) => a.weekday === b.weekday && a.start < b.end && a.end > b.start;
    const busy = core().gridToEntries(grid).filter((g) => !named.some((n) => overlaps(g, n)));
    return busy.concat(named);
  }

  function applyGrid() {
    draft = Object.assign({}, draft, { entries: composeEntries() });
    renderEntries();
    if (els.gridCount) els.gridCount.textContent = String(core().countBusy(grid));
  }

  function renderGrid() {
    if (!els.grid) return;
    const hours = core().GRID_HOURS;
    const days = [['一', 1], ['二', 2], ['三', 3], ['四', 4], ['五', 5], ['六', 6], ['日', 7]];
    let html = '<div class="bg-corner"></div>';
    days.forEach(([label, d]) => {
      html += `<div class="bg-day${d >= 6 ? ' bg-weekend' : ''}">周${label}</div>`;
    });
    hours.forEach((h) => {
      html += `<div class="bg-hour">${String(h).padStart(2, '0')}–${String(h + 1).padStart(2, '0')}</div>`;
      days.forEach(([, d]) => {
        const on = grid[`${d}-${h}`];
        html += `<div class="bg-cell${on ? ' on' : ''}" role="gridcell" data-day="${d}" data-hour="${h}" title="周${days[d - 1][0]} ${core().hourLabel(h)}"></div>`;
      });
    });
    els.grid.innerHTML = html;
    if (els.gridCount) els.gridCount.textContent = String(core().countBusy(grid));
  }

  els.grid?.addEventListener('click', (e) => {
    const cell = e.target.closest('.bg-cell');
    if (!cell) return;
    grid = core().toggleCell(grid, Number(cell.dataset.day), Number(cell.dataset.hour));
    cell.classList.toggle('on', Boolean(grid[`${cell.dataset.day}-${cell.dataset.hour}`]));
    if (els.gridCount) els.gridCount.textContent = String(core().countBusy(grid));
    applyGrid();
  });

  /* ---------------- 课表照片凭证（上传给老师核对） ---------------- */
  function compressImage(file, cb) {
    const reader = new FileReader();
    reader.onload = (e) => {
      const img = new Image();
      img.onload = () => {
        const max = 1600;
        const scale = Math.min(1, max / Math.max(img.width, img.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(img.width * scale);
        canvas.height = Math.round(img.height * scale);
        canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
        // PNG 截图转 JPEG 体积小很多；带透明的也照转（课表截图不需要透明）。
        cb(canvas.toDataURL('image/jpeg', 0.82));
      };
      img.onerror = () => cb(String(e.target.result || ''));
      img.src = String(e.target.result || '');
    };
    reader.readAsDataURL(file);
  }

  function renderEvidence() {
    if (!els.thumbs) return;
    els.thumbs.innerHTML = evidenceItems.map((item, i) => `
      <div class="evidence-thumb">
        <img src="${item.data_url}" alt="课表凭证 ${i + 1}">
        <button data-remove-evidence="${i}" title="移除">×</button>
      </div>`).join('');
  }

  function addEvidenceFile(file) {
    if (!file || !file.type.startsWith('image/')) return;
    if (evidenceItems.length >= 3) {
      setStatus('凭证最多 3 张，先移除一张再添加。', 'error');
      return;
    }
    compressImage(file, (dataUrl) => {
      if (!String(dataUrl).startsWith('data:image')) {
        setStatus('这张图片读不出来，换一张试试。', 'error');
        return;
      }
      evidenceItems.push({ data_url: dataUrl, name: file.name || 'photo', mime: 'image/jpeg' });
      renderEvidence();
      // 本地先存一份，push 时随课表上传
      post('evidence', { evidence: evidenceItems }).catch(() => {});
      setStatus(`已添加凭证 ${evidenceItems.length}/3。`, 'ok');
    });
  }

  els.thumbs?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-remove-evidence]');
    if (!btn) return;
    evidenceItems.splice(Number(btn.dataset.removeEvidence), 1);
    renderEvidence();
    post('evidence', { evidence: evidenceItems }).catch(() => {});
  });

  if (els.dropZone) {
    els.dropZone.addEventListener('click', (e) => {
      if (e.target.closest('[data-remove-evidence]') || e.target.closest('#schedulePrefill')) return;
      els.photoInput?.click();
    });
    els.dropZone.addEventListener('dragover', (e) => {
      e.preventDefault();
      e.stopPropagation();
      els.dropZone.classList.add('drag-over');
    });
    els.dropZone.addEventListener('dragleave', (e) => {
      e.preventDefault();
      e.stopPropagation();
      els.dropZone.classList.remove('drag-over');
    });
    els.dropZone.addEventListener('drop', (e) => {
      e.preventDefault();
      e.stopPropagation();
      els.dropZone.classList.remove('drag-over');
      const files = Array.from(e.dataTransfer?.files || []).filter((f) => f.type.startsWith('image/'));
      files.slice(0, 3 - evidenceItems.length).forEach(addEvidenceFile);
      // 从微信/浏览器拖入的图片（clipboardData 里是 URL）
      const html = e.dataTransfer?.getData('text/html');
      if (html && evidenceItems.length < 3) {
        const imgMatch = html.match(/<img[^>]+src="([^"]+)"/i);
        if (imgMatch && imgMatch[1]) {
          fetch(imgMatch[1])
            .then((r) => r.blob())
            .then((blob) => addEvidenceFile(new File([blob], 'wechat-image.png', { type: blob.type || 'image/png' })))
            .catch(() => setStatus('图片读取失败，请换一张试试。', 'error'));
        }
      }
    });
  }
  els.photoInput?.addEventListener('change', () => {
    Array.from(els.photoInput.files || []).slice(0, 3 - evidenceItems.length).forEach(addEvidenceFile);
    els.photoInput.value = '';
  });

  // 全局拖拽保护 + Ctrl+V 粘贴截图（也进凭证）
  if (typeof document.addEventListener === 'function') {
    ['dragover', 'drop'].forEach((type) => {
      document.addEventListener(type, (e) => {
        if (!els.dropZone?.contains(e.target)) e.preventDefault();
      });
    });
    document.addEventListener('paste', (e) => {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const item of items) {
        if (item.type.startsWith('image/')) {
          e.preventDefault();
          const file = item.getAsFile();
          if (file) {
            addEvidenceFile(file);
            setStatus('检测到粘贴的截图，已加入凭证。', 'ok');
          }
          break;
        }
      }
    });
  }

  /* 「用照片填格子」：识别 → entriesToGrid 预填 → 学生手改。识别不准不影响上传。 */
  els.prefill?.addEventListener('click', () => withBusy(els.prefill, async () => {
    const photo = evidenceItems[0];
    if (!photo) {
      setStatus('先拖一张课表照片进来。', 'error');
      return;
    }
    try {
      const result = await post('preview', { text: '', schedule: draft, image: photo.data_url, source: 'photo' });
      const entries = result.entries || [];
      // 把识别文字挂到凭证上，随课表上传供教师端 AI 交叉核对
      if (result.extracted_text) {
        evidenceItems[0] = Object.assign({}, evidenceItems[0], { extracted_text: result.extracted_text });
        renderEvidence();
        post('evidence', { evidence: evidenceItems }).catch(() => {});
      }
      if (!entries.length) {
        setStatus('这张照片没认出课表，可以在文本框里手打，或直接点格子。', 'error');
        return;
      }
      grid = core().entriesToGrid(entries, core().createGrid());
      // 照片里认出的课名一并保留（可改）；重叠处让位给课名条目
      namedEntries = entries;
      renderGrid();
      applyGrid();
      setStatus(`已按照片预填 ${entries.length} 节课的格子，请核对后确认。`, 'ok');
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }));

  els.parse?.addEventListener('click', () => withBusy(els.parse, async () => {
    try {
      const result = await post('preview', { text: els.text.value, schedule: draft });
      applyPreview(result);
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }));

  // 初始渲染格子与凭证（必须在 grid/evidenceItems 声明之后调用）
  renderGrid();
  renderEvidence();

  els.draft?.addEventListener('click', () => withBusy(els.draft, async () => {
    readDom();
    namedEntries = draft.entries.filter((e) => e.course !== core().GRID_BUSY_COURSE);
    try {
      const status = await post('draft', { schedule: draft });
      if (els.badge) els.badge.textContent = '已存草稿';
      setStatus(`草稿已保存在本机（${status.has_draft ? '有' : '无'}未确认内容）。`, 'ok');
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }));

  els.confirm?.addEventListener('click', () => withBusy(els.confirm, async () => {
    readDom();
    namedEntries = draft.entries.filter((e) => e.course !== core().GRID_BUSY_COURSE);
    try {
      // 凭证先落本地，push 时随课表上传
      if (evidenceItems.length) await post('evidence', { evidence: evidenceItems });
      const status = await post('confirm', { schedule: draft });
      if (els.badge) els.badge.textContent = '已确认';
      const summary = core().describeWeights(draft.preferences.weights);
      setStatus(
        `课表已确认（第 ${status.local_revision} 次），偏好：${summary}。可以上传云端。`,
        'ok',
      );
      renderIssues(status.issues || []);
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }));

  els.push?.addEventListener('click', () => withBusy(els.push, async () => {
    try {
      const result = await post('push', {});
      const revision = result.schedule ? result.schedule.revision : 0;
      setStatus(result.unchanged ? '云端内容没变化，不需要新版本。' : `已上传，云端第 ${revision} 版。`, 'ok');
      if (els.badge) els.badge.textContent = '已上传';
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }));

  els.pull?.addEventListener('click', () => withBusy(els.pull, async () => {
    try {
      const result = await post('pull', { adopt: true });
      if (!result.schedule) {
        setStatus('云端还没有你确认过的课表。', '');
        return;
      }
      draft = core().createDraft(result.schedule.payload || draft);
      namedEntries = draft.entries.filter((entry) => entry.course !== core().GRID_BUSY_COURSE);
      grid = core().entriesToGrid(draft.entries, core().createGrid());
      renderGrid();
      renderEntries();
      renderPreference();
      if (els.badge) els.badge.textContent = '已同步';
      setStatus(`已读取云端第 ${result.schedule.revision} 版课表。`, 'ok');
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }));

  els.list?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-remove]');
    if (!button) return;
    readDom();
    draft = core().removeEntry(draft, Number(button.dataset.remove));
    namedEntries = draft.entries.filter((entry) => entry.course !== core().GRID_BUSY_COURSE);
    grid = core().entriesToGrid(draft.entries, core().createGrid());
    renderGrid();
    renderEntries();
    setStatus('已删除一节，记得重新确认。', '');
  });

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /* 空闲分析（课表真机 UI）：只读已确认课表的后端分析结果。
     has_timetable 为 false 时只显示“未导入课表”，不编任何空闲时段。 */
  const ANALYSIS_WEEKDAYS = { 1: '周一', 2: '周二', 3: '周三', 4: '周四', 5: '周五', 6: '周六', 7: '周日' };

  function renderTimetableAnalysis(data) {
    if (!els.analysis) return;
    const analysis = (data && data.analysis) || {};
    if (!data || !data.has_timetable) {
      if (els.analysisBadge) els.analysisBadge.textContent = '未导入课表';
      els.analysis.innerHTML = '<div class="empty"><div class="empty-art">▤</div><h3>未导入课表</h3><p>先在上面粘贴课表文本并确认，或者点「从云端读取」拉取已确认的版本，分析才会出现。</p></div>';
      return;
    }
    if (els.analysisBadge) {
      els.analysisBadge.textContent = data.revision ? `已确认 · 第 ${data.revision} 版` : '已确认';
    }
    const days = Array.isArray(analysis.days) ? analysis.days : [];
    const conflicts = Array.isArray(analysis.conflicts) ? analysis.conflicts : [];
    const issues = Array.isArray(analysis.issues) ? analysis.issues : [];
    const fmtMinutes = (value) => {
      const minutes = Number(value) || 0;
      const hours = Math.floor(minutes / 60);
      return hours ? `${hours} 小时 ${minutes % 60} 分钟` : `${minutes} 分钟`;
    };
    const dayRows = days.map((day) => {
      const name = ANALYSIS_WEEKDAYS[Number(day.weekday)] || `第 ${day.weekday} 天`;
      const classes = Array.isArray(day.classes) ? day.classes : [];
      const classText = classes.length
        ? classes.map((entry) => `${escapeHtml(entry.start || '')}–${escapeHtml(entry.end || '')} ${escapeHtml(entry.course || '有课')}`).join('；')
        : '没课';
      const free = Array.isArray(day.free) ? day.free : [];
      const freeText = free.length
        ? free.map((slot) => `${escapeHtml(slot.start || '')}–${escapeHtml(slot.end || '')}`).join('、')
        : '无空闲';
      return `<div style="padding:8px 0;border-top:1px solid #eef2f7;">
        <strong style="font-size:13px;">${escapeHtml(name)}</strong>
        <span style="color:#64748b;font-size:12px;"> · 上课 ${fmtMinutes(day.busy_minutes)} · 空闲 ${fmtMinutes(day.free_minutes)}</span>
        <div style="color:#475569;font-size:13px;margin-top:2px;">${classText}</div>
        <div style="color:#64748b;font-size:13px;">空闲：${freeText}</div>
      </div>`;
    }).join('');
    const conflictBlock = conflicts.length
      ? `<p style="margin:10px 0 0;color:#b45309;font-size:13px;">时间冲突 ${conflicts.length} 处：${conflicts.map((item) => escapeHtml(item.message || `${item.weekday || ''} ${item.start || ''}–${item.end || ''}`)).join('；')}</p>`
      : '';
    const issueBlock = issues.length
      ? `<p style="margin:6px 0 0;color:#64748b;font-size:13px;">${issues.map((item) => escapeHtml(item.message || item)).join('；')}</p>`
      : '';
    const busiest = analysis.busiest_day ? ` · 最忙 ${escapeHtml(ANALYSIS_WEEKDAYS[Number(analysis.busiest_day)] || analysis.busiest_day)}` : '';
    const freest = analysis.freest_day ? ` · 最闲 ${escapeHtml(ANALYSIS_WEEKDAYS[Number(analysis.freest_day)] || analysis.freest_day)}` : '';
    els.analysis.innerHTML = `
      <p style="margin:0 0 4px;color:#475569;font-size:13px;">每周上课 ${fmtMinutes(analysis.weekly_class_minutes)} · 空闲 ${fmtMinutes(analysis.free_minutes_total)}${busiest}${freest}</p>
      ${dayRows}
      ${conflictBlock}
      ${issueBlock}`;
  }

  async function loadTimetableAnalysis() {
    if (!els.analysis) return;
    try {
      const session = new URLSearchParams(window.location.search).get('session') || '';
      const response = await fetch('/api/student/timetable', { headers: { 'X-StudyCheck-Session': session } });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) {
        const message = (data && data.error) || '读取课表分析失败。';
        if (els.analysisStatus) els.analysisStatus.textContent = typeof message === 'string' ? message : '读取课表分析失败。';
        return;
      }
      renderTimetableAnalysis(data.result || {});
      if (els.analysisStatus) els.analysisStatus.textContent = '';
    } catch (error) {
      if (els.analysisStatus) els.analysisStatus.textContent = '离线，暂时读不到课表分析。';
    }
  }

  async function refreshFromLocal() {
    try {
      const status = await post('status', {});
      if (els.badge) {
        els.badge.textContent = status.has_confirmed ? `已确认 · 第 ${status.local_revision} 次` : status.has_draft ? '草稿' : '未确认';
      }
      if (status.has_confirmed) {
        setStatus(
          status.needs_upload
            ? '课表已确认但还没上传云端，点右上角「上传到云端」。'
            : `课表已同步（云端第 ${status.cloud_revision} 版）。`,
          status.needs_upload ? 'error' : 'ok',
        );
      }
      if (status.summary) {
        if (els.count) els.count.textContent = core().formatCount(status.summary.entry_count);
      }
      if (!draft.entries.length && status.schedule) {
        draft = core().createDraft(status.schedule);
        namedEntries = draft.entries.filter((entry) => entry.course !== core().GRID_BUSY_COURSE);
        grid = core().entriesToGrid(draft.entries, core().createGrid());
        renderGrid();
        renderEntries();
        renderPreference();
      }
      if (!draft.entries.length && !status.schedule) {
          try {
            const remote = await post('pull', { adopt: false });
            if (remote.schedule && remote.schedule.payload) {
              draft = core().createDraft(remote.schedule.payload);
              namedEntries = draft.entries.filter((entry) => entry.course !== core().GRID_BUSY_COURSE);
              grid = core().entriesToGrid(draft.entries, core().createGrid());
              renderGrid();
              renderEntries();
              renderPreference();
            }
          } catch (error) {
            /* 离线时只显示本地状态 */
          }
      }
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }
  nav.addEventListener('click', () => {
    refreshFromLocal();
    loadTimetableAnalysis();
  });
  window.addEventListener('studycheck:cloud-synced', () => {
    refreshFromLocal();
    loadTimetableAnalysis();
  });

  renderEntries();
})();
