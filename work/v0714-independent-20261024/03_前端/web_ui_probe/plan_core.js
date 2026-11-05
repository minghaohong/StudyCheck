/* 今日计划的纯逻辑：分组、汇总、状态流转、下一项。
   浏览器挂 window.PlanCore，Node 直接 require，便于回归测试。 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PlanCore = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const STATUS_LABEL = {
    planned: '待完成',
    done: '已完成',
    missed: '未完成',
    skipped: '已跳过',
  };

  function asItems(items) {
    return Array.isArray(items) ? items.filter((item) => item && typeof item === 'object') : [];
  }

  function sortByStart(items) {
    return asItems(items).slice().sort((left, right) => {
      const a = String(left.start || '');
      const b = String(right.start || '');
      if (a !== b) return a < b ? -1 : 1;
      return String(left.title || '').localeCompare(String(right.title || ''));
    });
  }

  function groupByDay(items) {
    const buckets = {};
    asItems(items).forEach((item) => {
      const day = String(item.date || '');
      if (!day) return;
      if (!buckets[day]) buckets[day] = { date: day, minutes: 0, items: [] };
      buckets[day].minutes += Number(item.minutes || 0);
      buckets[day].items.push(item);
    });
    return Object.keys(buckets).sort().map((key) => {
      buckets[key].items = sortByStart(buckets[key].items);
      return buckets[key];
    });
  }

  function summarize(items) {
    const list = asItems(items);
    const done = list.filter((item) => item.status === 'done').length;
    return {
      total: list.length,
      done,
      minutes: list.reduce((sum, item) => sum + Number(item.minutes || 0), 0),
      remaining: list.length - done,
      ratio: list.length ? Math.round((done / list.length) * 100) : 0,
    };
  }

  function applyStatus(items, itemId, status) {
    return asItems(items).map((item) => (
      String(item.item_id) === String(itemId) ? { ...item, status } : item
    ));
  }

  function formatItem(item) {
    const start = String((item && item.start) || '');
    const end = String((item && item.end) || '');
    return {
      time: start && end ? `${start}–${end}` : start || end || '',
      title: String((item && item.title) || '未命名任务'),
      minutes: Number((item && item.minutes) || 0),
      status: String((item && item.status) || 'planned'),
      statusLabel: STATUS_LABEL[(item && item.status) || 'planned'] || '待完成',
    };
  }

  function statusTone(status) {
    if (status === 'done') return 'ok';
    if (status === 'missed') return 'error';
    if (status === 'skipped') return 'muted';
    return 'warn';
  }

  function nextItem(items, now) {
    const clock = String(now || '').slice(0, 5);
    if (!/^\d{2}:\d{2}$/.test(clock)) return null;
    const pending = sortByStart(items).filter((item) => (item.status || 'planned') === 'planned');
    return pending.find((item) => String(item.end || item.start || '') >= clock) || null;
  }

  // ------------------------------------------------------------------ 报备 / 补课

  function toDate(value) {
    if (value instanceof Date) return new Date(value.getTime());
    const text = String(value || '').trim();
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
    if (!match) return null;
    // 用本地时间构造，避免 new Date('2026-11-02') 按 UTC 解析后在东八区差一天。
    const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function isoDate(date) {
    if (!(date instanceof Date) || Number.isNaN(date.getTime())) return '';
    const pad = (value) => String(value).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  /** 展开「从…到…」的报备区间，含首尾。最多 30 天（与后端一致）。 */
  function absenceDates(from, until, limit) {
    const max = Number.isFinite(limit) ? limit : 30;
    const start = toDate(from);
    if (!start) return [];
    const end = toDate(until) || start;
    if (end < start) return [];
    const days = [];
    const cursor = new Date(start.getTime());
    while (cursor <= end && days.length < max) {
      days.push(isoDate(cursor));
      cursor.setDate(cursor.getDate() + 1);
    }
    return days;
  }

  /** 从某天起最近的周日（当天就是周日则返回当天）。 */
  function nextSunday(from) {
    const base = toDate(from) || new Date();
    const offset = (7 - base.getDay()) % 7; // getDay(): 0=周日
    const target = new Date(base.getTime());
    target.setDate(target.getDate() + offset);
    return isoDate(target);
  }

  function isSunday(value) {
    const date = toDate(value);
    return !!date && date.getDay() === 0;
  }

  /**
   * 报备结果的文案。必须说清「挪了几个」和「哪些没挪成」：
   * 只报「报备成功」会让学生以为任务已经安顿好了。
   */
  function summarizeAbsence(result) {
    const source = result || {};
    const moved = Number(source.moved) || 0;
    const unscheduled = Array.isArray(source.unscheduled) ? source.unscheduled : [];
    const notes = Array.isArray(source.notes) ? source.notes : [];
    const dates = Array.isArray(source.dates) ? source.dates : [];
    const lines = [];
    const head = dates.length > 1 ? `已报备 ${dates.length} 天` : '已报备';
    lines.push(moved ? `${head}，${moved} 个学习时段已挪到后面的空闲日。` : `${head}。`);
    if (!moved && !unscheduled.length) {
      lines.push('这些天没有待做的任务，不用调整。');
    }
    if (unscheduled.length) {
      lines.push(`还有 ${unscheduled.length} 个任务这几天排不下，需要你或老师手工安排。`);
    }
    notes.forEach((note) => lines.push(String(note)));
    return {
      text: lines.join(' '),
      moved,
      pending: unscheduled.length,
      tone: unscheduled.length || notes.length ? 'warn' : 'ok',
    };
  }

  function summarizeFillSunday(result) {
    const source = result || {};
    const moved = Number(source.moved) || 0;
    const unscheduled = Array.isArray(source.unscheduled) ? source.unscheduled : [];
    if (!moved) {
      return {
        text: source.reason || '没有可以挪到周日的任务。',
        tone: 'muted',
        moved: 0,
        pending: unscheduled.length,
      };
    }
    const tail = unscheduled.length ? `另有 ${unscheduled.length} 个放不下，留在原处。` : '';
    return {
      text: `已把 ${moved} 个学习时段挪到 ${source.date || '周日'}。${tail}`.trim(),
      tone: unscheduled.length ? 'warn' : 'ok',
      moved,
      pending: unscheduled.length,
    };
  }

  return {
    STATUS_LABEL,
    groupByDay,
    sortByStart,
    summarize,
    applyStatus,
    formatItem,
    statusTone,
    nextItem,
    absenceDates,
    nextSunday,
    isSunday,
    summarizeAbsence,
    summarizeFillSunday,
  };
});
