/* 我的课表 · 纯逻辑层（阶段①）
 *
 * 课表页原有逻辑全部长在 schedule.js 的 IIFE 里，直接读 DOM、直接改 draft，
 * 所以只能用浏览器点一遍才知道对不对。这一层把「草稿怎么建、改一格怎么改、
 * 删一节怎么删、问题怎么分级、角标显示什么」抽出来，不碰 DOM、不发请求，
 * 浏览器和 node --test 都能直接用。
 *
 * 数据结构见 00_课表接口契约_20261029.md 第 1 节：schema_version 1.0，
 * 星期 1–7，时间 HH:MM，weeks {from,to,parity}，parity ∈ all/odd/even。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ScheduleCore = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const SCHEMA_VERSION = '1.0';
  const PARITIES = ['all', 'odd', 'even'];
  const EDITABLE_KEYS = ['course', 'weekday', 'start', 'end', 'location', 'parity'];

  const DEFAULT_SEMESTER = { name: '', start_date: '', weeks: 18, timezone: 'Asia/Shanghai' };
  // 偏好权重的键与 services/schedule_model.py 的 PREFERENCE_WEIGHTS 必须一致，
  // 改名会让学生填的偏好在服务端静默失效（引擎只认这套键）。
  const WEIGHT_KEYS = ['morning', 'afternoon', 'evening', 'weekend', 'spread'];
  const WEIGHT_MIN = 0;
  const WEIGHT_MAX = 5;
  const WEIGHT_LABELS = {
    morning: '上午',
    afternoon: '下午',
    evening: '晚上',
    weekend: '周末',
    spread: '分散安排',
  };
  const NOTES_LIMIT = 200;

  const DEFAULT_PREFERENCES = {
    daily_minutes: 60,
    earliest: '08:00',
    latest: '22:30',
    weekend_ok: true,
    notes: '',
    weights: { morning: 3, afternoon: 3, evening: 3, weekend: 3, spread: 3 },
  };

  function isObject(value) {
    return !!value && typeof value === 'object' && !Array.isArray(value);
  }

  function text(value) {
    return value === undefined || value === null ? '' : String(value);
  }

  function int(value, fallback) {
    const parsed = Number(value);
    return Number.isFinite(parsed) && Math.floor(parsed) === parsed ? parsed : fallback;
  }

  function cloneWeeks(weeks, semesterWeeks) {
    const source = isObject(weeks) ? weeks : {};
    const from = int(source.from, 1);
    const to = int(source.to, semesterWeeks);
    const parity = PARITIES.indexOf(source.parity) >= 0 ? source.parity : 'all';
    return { from: from, to: to, parity: parity };
  }

  function cloneEntry(raw, index, semesterWeeks) {
    const source = isObject(raw) ? raw : {};
    const entry = {
      id: source.id ? text(source.id) : `e${index + 1}`,
      course: text(source.course),
      weekday: int(source.weekday, 0),
      start: text(source.start),
      end: text(source.end),
      weeks: cloneWeeks(source.weeks, semesterWeeks),
      location: text(source.location),
    };
    if (source.source !== undefined) entry.source = text(source.source);
    if (source.confidence !== undefined) entry.confidence = source.confidence;
    if (source.evidence !== undefined) entry.evidence = text(source.evidence);
    return entry;
  }

  /* 从解析结果/云端载荷生成一份独立草稿。入参不会被改写，返回的对象也不与入参共享引用。 */
  function clampWeight(value, fallback) {
    const fallbackValue = fallback === undefined ? 3 : fallback;
    if (value === undefined || value === null || value === '') return fallbackValue;
    const number = Number(value);
    if (!Number.isFinite(number)) return fallbackValue;
    return Math.max(WEIGHT_MIN, Math.min(WEIGHT_MAX, Math.round(number)));
  }

  /** 把任意权重输入收敛成 5 个固定键，未给的默认 3（中立）。 */
  function normalizeWeights(raw) {
    const source = isObject(raw) ? raw : {};
    const out = {};
    WEIGHT_KEYS.forEach((key) => {
      out[key] = clampWeight(source[key], DEFAULT_PREFERENCES.weights[key]);
    });
    return out;
  }

  /** 不可变更新偏好：只改传进来的字段，其余原样保留。 */
  function applyPreference(draft, patch) {
    const base = isObject(draft) ? draft : {};
    const current = isObject(base.preferences) ? base.preferences : {};
    const change = isObject(patch) ? patch : {};
    const next = Object.assign({}, current, {
      notes: change.notes === undefined ? text(current.notes) : text(change.notes).slice(0, NOTES_LIMIT),
      weights: normalizeWeights(
        change.weights === undefined ? current.weights : Object.assign({}, current.weights, change.weights)
      ),
    });
    if (change.weekend_ok !== undefined) next.weekend_ok = !!change.weekend_ok;
    if (change.daily_minutes !== undefined) {
      next.daily_minutes = Math.max(0, Math.min(720, int(change.daily_minutes, 60)));
    }
    return Object.assign({}, base, { preferences: next });
  }

  /**
   * 把权重翻译成一句人话，用在确认前的摘要里。
   * 只描述「明显偏离中立」的维度：全中立时返回「无特别偏好」，
   * 否则学生会以为系统默认给他排了一堆自己没要求的规则。
   */
  function describeWeights(raw) {
    const weights = normalizeWeights(raw);
    const parts = [];
    ['morning', 'afternoon', 'evening'].forEach((key) => {
      if (weights[key] >= 4) parts.push(WEIGHT_LABELS[key] + '优先');
      else if (weights[key] <= 1) parts.push('尽量避开' + WEIGHT_LABELS[key]);
    });
    if (weights.weekend >= 4) parts.push('周末优先');
    else if (weights.weekend <= 1) parts.push('尽量不占周末');
    if (weights.spread >= 4) parts.push('每天少排一点');
    else if (weights.spread <= 2) parts.push('集中几天做完');
    return parts.length ? parts.join(' · ') : '无特别偏好';
  }

  function createDraft(preview) {
    const source = isObject(preview) ? preview : {};
    const semester = isObject(source.semester) ? source.semester : {};
    const preferences = isObject(source.preferences) ? source.preferences : {};
    const weeks = int(semester.weeks, DEFAULT_SEMESTER.weeks) || DEFAULT_SEMESTER.weeks;
    const entries = Array.isArray(source.entries) ? source.entries : [];
    const unavailable = Array.isArray(source.unavailable) ? source.unavailable : [];

    return Object.assign({}, source, {
      schema_version: text(source.schema_version) || SCHEMA_VERSION,
      semester: {
        name: text(semester.name !== undefined ? semester.name : DEFAULT_SEMESTER.name),
        start_date: text(semester.start_date !== undefined ? semester.start_date : DEFAULT_SEMESTER.start_date),
        weeks: weeks,
        timezone: text(semester.timezone) || DEFAULT_SEMESTER.timezone,
      },
      preferences: {
        daily_minutes: int(preferences.daily_minutes, DEFAULT_PREFERENCES.daily_minutes),
        earliest: text(preferences.earliest) || DEFAULT_PREFERENCES.earliest,
        latest: text(preferences.latest) || DEFAULT_PREFERENCES.latest,
        weekend_ok: preferences.weekend_ok === undefined ? DEFAULT_PREFERENCES.weekend_ok : !!preferences.weekend_ok,
        notes: text(preferences.notes).slice(0, NOTES_LIMIT),
        weights: normalizeWeights(preferences.weights),
      },
      entries: entries.map((entry, index) => cloneEntry(entry, index, weeks)),
      unavailable: unavailable.map((slot) => (isObject(slot) ? Object.assign({}, slot) : slot)),
    });
  }

  function validIndex(draft, index) {
    if (!isObject(draft) || !Array.isArray(draft.entries)) return false;
    const parsed = Number(index);
    return Number.isFinite(parsed) && Math.floor(parsed) === parsed && parsed >= 0 && parsed < draft.entries.length;
  }

  /* 改一格：返回新草稿，旧草稿与旧条目都不动。weekday 存数字，parity 写进 weeks。 */
  function applyCellChange(draft, index, key, value) {
    if (!validIndex(draft, index) || EDITABLE_KEYS.indexOf(key) < 0) return draft;
    const position = Number(index);
    const current = isObject(draft.entries[position]) ? draft.entries[position] : {};
    const next = Object.assign({}, current);
    if (key === 'parity') {
      const semesterWeeks = int(isObject(draft.semester) ? draft.semester.weeks : null, DEFAULT_SEMESTER.weeks) || DEFAULT_SEMESTER.weeks;
      const weeks = isObject(current.weeks) ? current.weeks : {};
      next.weeks = Object.assign({ from: 1, to: semesterWeeks }, weeks, {
        parity: PARITIES.indexOf(value) >= 0 ? value : text(value) || 'all',
      });
    } else if (key === 'weekday') {
      next.weekday = int(value, int(current.weekday, 0));
    } else {
      next[key] = text(value);
    }
    const entries = draft.entries.slice();
    entries[position] = next;
    return Object.assign({}, draft, { entries: entries });
  }

  function removeEntry(draft, index) {
    if (!validIndex(draft, index)) return draft;
    const position = Number(index);
    const entries = draft.entries.slice();
    entries.splice(position, 1);
    return Object.assign({}, draft, { entries: entries });
  }

  /* 问题分级：error 是结构性问题（不修不能确认），其余都按 warning 让用户确认。 */
  function summarizeIssues(issues) {
    const list = Array.isArray(issues) ? issues : [];
    const errors = [];
    const warnings = [];
    const blocking = [];
    list.forEach((item) => {
      const source = isObject(item) ? item : { message: item };
      const message = text(source.message);
      if (!message) return;
      if (source.level === 'error') {
        errors.push(`必须修正：${message}`);
        blocking.push(message);
      } else {
        warnings.push(`请确认：${message}`);
      }
    });
    return { errors: errors, warnings: warnings, blocking: blocking };
  }

  function countOf(value) {
    if (Array.isArray(value)) return value.length;
    const parsed = Number(value);
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
  }

  /* 角标四态：没条目 → 未确认；有必改项 → 需要修正；有冲突 → 请核对；否则 → 待确认。 */
  function badgeFor(summary) {
    const source = isObject(summary) ? summary : {};
    if (countOf(source.entryCount) === 0) return { text: '未确认', tone: 'warn' };
    if (countOf(source.blocking) > 0) return { text: '需要修正', tone: 'error' };
    if (countOf(source.conflicts) > 0) return { text: '请核对', tone: 'warn' };
    return { text: '待确认', tone: 'ok' };
  }

  function formatCount(n) {
    const parsed = Number(n);
    const value = Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : 0;
    return `${value} 节`;
  }

  function signature(entry) {
    return [text(entry.course), text(entry.weekday), text(entry.start), text(entry.end), text(entry.location)].join('|');
  }

  /* 解析结果落地：带了完整 schedule 就整份替换；只给了 entries 就并进当前草稿（同内容不重复追加）。 */
  function mergeParsed(preview, currentDraft) {
    const source = isObject(preview) ? preview : {};
    if (isObject(source.schedule)) return createDraft(source.schedule);
    const base = createDraft(currentDraft);
    const incoming = createDraft({ entries: Array.isArray(source.entries) ? source.entries : [] });
    if (!incoming.entries.length) return base;
    const seen = {};
    base.entries.forEach((entry) => { seen[signature(entry)] = true; });
    const merged = base.entries.slice();
    incoming.entries.forEach((entry) => {
      const key = signature(entry);
      if (seen[key]) return;
      seen[key] = true;
      merged.push(entry);
    });
    return Object.assign({}, base, { entries: merged });
  }

  /* ============ 空白格子填课表（0.9.14） ============
   * 学生只标「这个时段有没有课」，不填课名。排期引擎只需要 busy 区间，
   * 格子 → 合并连续小时 → entries（course 固定「有课」），下游不用改。
   * 数据形状：grid = { "d-h": true/false }，d ∈ 1..7（星期），h ∈ GRID_HOURS。
   */
  const GRID_START_HOUR = 8;
  const GRID_END_HOUR = 22;   // 不含：最后一格是 21:00-22:00
  const GRID_HOURS = [];
  for (let h = GRID_START_HOUR; h < GRID_END_HOUR; h += 1) GRID_HOURS.push(h);
  const GRID_BUSY_COURSE = '有课';

  function gridKey(day, hour) { return `${day}-${hour}`; }

  function createGrid() {
    const grid = {};
    for (let d = 1; d <= 7; d += 1) {
      for (const h of GRID_HOURS) grid[gridKey(d, h)] = false;
    }
    return grid;
  }

  function setCell(grid, day, hour, on) {
    const key = gridKey(day, hour);
    if (!(key in grid)) return grid;
    if (Boolean(grid[key]) === Boolean(on)) return grid;
    return Object.assign({}, grid, { [key]: Boolean(on) });
  }

  function toggleCell(grid, day, hour) {
    return setCell(grid, day, hour, !grid[gridKey(day, hour)]);
  }

  function countBusy(grid) {
    return Object.values(grid).filter(Boolean).length;
  }

  function hourLabel(hour) {
    return `${String(hour).padStart(2, '0')}:00–${String(hour + 1).padStart(2, '0')}:00`;
  }

  /* 连续有课的小时合并成一条 entry：08,09 → 08:00-10:00 一节「有课」。 */
  function gridToEntries(grid) {
    const entries = [];
    for (let d = 1; d <= 7; d += 1) {
      let runStart = null;
      for (const h of GRID_HOURS.concat([GRID_END_HOUR])) {
        const busy = h < GRID_END_HOUR && Boolean(grid[gridKey(d, h)]);
        if (busy && runStart === null) runStart = h;
        if (!busy && runStart !== null) {
          entries.push({
            course: GRID_BUSY_COURSE,
            weekday: d,
            start: `${String(runStart).padStart(2, '0')}:00`,
            end: `${String(h).padStart(2, '0')}:00`,
            location: '',
            parity: 'all',
          });
          runStart = null;
        }
      }
    }
    return entries;
  }

  /* 反向：已有 entries（文本/照片解析来的）→ 格子，供学生在格子上改。 */
  function entriesToGrid(entries, base) {
    const grid = base || createGrid();
    const out = Object.assign({}, grid);
    (entries || []).forEach((entry) => {
      const day = Number(entry.weekday);
      if (!(day >= 1 && day <= 7)) return;
      const s = parseClock(entry.start);
      const e = parseClock(entry.end);
      if (s === null || e === null || e <= s) return;
      for (let h = GRID_START_HOUR; h < GRID_END_HOUR; h += 1) {
        const blockStart = h * 60;
        const blockEnd = (h + 1) * 60;
        if (s < blockEnd && e > blockStart) out[gridKey(day, h)] = true;
      }
    });
    return out;
  }

  function parseClock(value) {
    const m = /^(\d{1,2}):(\d{2})$/.exec(String(value || '').trim());
    if (!m) return null;
    const hh = Number(m[1]);
    const mm = Number(m[2]);
    if (!(hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59)) return null;
    return hh * 60 + mm;
  }

  return {
    SCHEMA_VERSION: SCHEMA_VERSION,
    PARITIES: PARITIES,
    createDraft: createDraft,
    applyCellChange: applyCellChange,
    removeEntry: removeEntry,
    summarizeIssues: summarizeIssues,
    badgeFor: badgeFor,
    formatCount: formatCount,
    mergeParsed: mergeParsed,
    WEIGHT_KEYS: WEIGHT_KEYS,
    WEIGHT_LABELS: WEIGHT_LABELS,
    NOTES_LIMIT: NOTES_LIMIT,
    normalizeWeights: normalizeWeights,
    applyPreference: applyPreference,
    describeWeights: describeWeights,
    GRID_START_HOUR: GRID_START_HOUR,
    GRID_END_HOUR: GRID_END_HOUR,
    GRID_HOURS: GRID_HOURS,
    GRID_BUSY_COURSE: GRID_BUSY_COURSE,
    createGrid: createGrid,
    setCell: setCell,
    toggleCell: toggleCell,
    countBusy: countBusy,
    hourLabel: hourLabel,
    gridToEntries: gridToEntries,
    entriesToGrid: entriesToGrid,
  };
});
