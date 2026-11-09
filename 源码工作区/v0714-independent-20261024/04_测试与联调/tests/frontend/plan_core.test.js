const test = require('node:test');
const assert = require('node:assert/strict');
const core = require('../../../03_前端/web_ui_probe/plan_core.js');

test('今日计划同步请求带会话并刷新本地清单', async () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const handlers = new Map();
  const nodes = new Map();
  const element = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      value: '', textContent: '', innerHTML: '', style: {}, hidden: true,
      addEventListener(type, handler) { handlers.set(`${id}:${type}`, handler); },
    });
    return nodes.get(id);
  };
  const calls = [];
  const sandbox = {
    URLSearchParams, Date, console,
    window: { location: { search: '?session=plan-session' }, addEventListener() {} },
    document: {
      querySelector(selector) { return element(selector); },
      getElementById(id) { return element(id); },
    },
    fetch: async (url, options) => {
      calls.push(url);
      assert.equal(options.headers['X-StudyCheck-Session'], 'plan-session');
      const result = url.endsWith('/sync') ? { new_batches: [], items: [] }
        : url.endsWith('/today') ? { items: [] } : { days: [] };
      return { ok: true, json: async () => ({ ok: true, result }) };
    },
  };
  const script = path.resolve(__dirname, '../../../03_前端/web_ui_probe/plan.js');
  vm.runInNewContext(fs.readFileSync(script, 'utf8'), sandbox);
  await handlers.get('planSync:click')();
  assert.deepEqual(calls, ['/api/plan/sync', '/api/plan/today', '/api/plan/upcoming']);
  assert.match(nodes.get('planStatus').textContent, /已同步/);
});

const ITEMS = [
  { item_id: 'b', date: '2026-11-02', start: '10:00', end: '11:00', title: '视频二', minutes: 60, status: 'planned' },
  { item_id: 'a', date: '2026-11-02', start: '08:00', end: '08:45', title: '视频一', minutes: 45, status: 'done' },
  { item_id: 'c', date: '2026-11-03', start: '09:00', end: '09:30', title: '视频三', minutes: 30, status: 'planned' },
];

test('groupByDay 按日期分组并按开始时间排序', () => {
  const days = core.groupByDay(ITEMS);
  assert.equal(days.length, 2);
  assert.equal(days[0].date, '2026-11-02');
  assert.deepEqual(days[0].items.map((item) => item.item_id), ['a', 'b']);
  assert.equal(days[0].minutes, 105);
});

test('groupByDay 忽略脏数据与缺日期项', () => {
  const days = core.groupByDay([null, 'x', { item_id: 'z', start: '08:00' }, ...ITEMS]);
  assert.equal(days.length, 2);
});

test('summarize 统计总项、完成数、分钟与比例', () => {
  const summary = core.summarize(ITEMS);
  assert.equal(summary.total, 3);
  assert.equal(summary.done, 1);
  assert.equal(summary.remaining, 2);
  assert.equal(summary.minutes, 135);
  assert.equal(summary.ratio, 33);
});

test('summarize 空列表不除零', () => {
  assert.deepEqual(core.summarize([]), { total: 0, done: 0, minutes: 0, remaining: 0, ratio: 0 });
});

test('applyStatus 不可变地改状态', () => {
  const next = core.applyStatus(ITEMS, 'b', 'done');
  assert.equal(next.find((item) => item.item_id === 'b').status, 'done');
  assert.equal(ITEMS.find((item) => item.item_id === 'b').status, 'planned');
  assert.equal(next.length, ITEMS.length);
});

test('applyStatus 未知 id 不新增也不报错', () => {
  const next = core.applyStatus(ITEMS, 'nope', 'done');
  assert.equal(next.length, ITEMS.length);
  assert.equal(next.filter((item) => item.status === 'done').length, 1);
});

test('formatItem 给出时间区间与中文状态', () => {
  assert.deepEqual(core.formatItem(ITEMS[0]), {
    time: '10:00–11:00', title: '视频二', minutes: 60, status: 'planned', statusLabel: '待完成',
  });
  assert.equal(core.formatItem(ITEMS[1]).statusLabel, '已完成');
  assert.equal(core.formatItem(null).title, '未命名任务');
});

test('statusTone 四种状态映射', () => {
  assert.equal(core.statusTone('done'), 'ok');
  assert.equal(core.statusTone('missed'), 'error');
  assert.equal(core.statusTone('skipped'), 'muted');
  assert.equal(core.statusTone('planned'), 'warn');
});

test('nextItem 只在当天列表里找当前时间之后的第一项待办', () => {
  const today = ITEMS.filter((item) => item.date === '2026-11-02');
  assert.equal(core.nextItem(today, '09:00').item_id, 'b');  // 08:00 已完成，跳到 10:00
  assert.equal(core.nextItem(today, '10:30').item_id, 'b');  // 进行中仍算下一项
  assert.equal(core.nextItem(today, '11:30'), null);         // 当天已排完
});

test('nextItem 时间格式不对时返回 null', () => {
  assert.equal(core.nextItem(ITEMS, ''), null);
  assert.equal(core.nextItem(ITEMS, 'abc'), null);
});


// ---------------------------------------------------------------------------
// 报备与周日补课
// ---------------------------------------------------------------------------

test('absenceDates 展开含首尾的日期区间', () => {
  assert.deepEqual(core.absenceDates('2026-11-02', '2026-11-04'),
    ['2026-11-02', '2026-11-03', '2026-11-04']);
});

test('absenceDates 只给开始日期时算一天', () => {
  assert.deepEqual(core.absenceDates('2026-11-02', ''), ['2026-11-02']);
});

test('absenceDates 结束早于开始返回空', () => {
  assert.deepEqual(core.absenceDates('2026-11-04', '2026-11-02'), []);
});

test('absenceDates 拒绝非法日期', () => {
  assert.deepEqual(core.absenceDates('明天', ''), []);
  assert.deepEqual(core.absenceDates('', ''), []);
});

test('absenceDates 最多 30 天，防止一次报备半个学期', () => {
  assert.equal(core.absenceDates('2026-11-01', '2026-12-31').length, 30);
});

test('absenceDates 跨月不出错', () => {
  assert.deepEqual(core.absenceDates('2026-10-30', '2026-11-02'),
    ['2026-10-30', '2026-10-31', '2026-11-01', '2026-11-02']);
});

test('nextSunday 找到最近的周日，当天是周日就是当天', () => {
  // 2026-11-02 是周一；2026-11-08 是周日。
  assert.equal(core.nextSunday('2026-11-02'), '2026-11-08');
  assert.equal(core.nextSunday('2026-11-08'), '2026-11-08');
  assert.equal(core.nextSunday('2026-11-07'), '2026-11-08');
});

test('isSunday 只认周日', () => {
  assert.equal(core.isSunday('2026-11-08'), true);
  assert.equal(core.isSunday('2026-11-07'), false);
  assert.equal(core.isSunday('2026-11-09'), false);
  assert.equal(core.isSunday(''), false);
  assert.equal(core.isSunday('周日'), false);
});

test('summarizeAbsence 说清挪了几个', () => {
  const summary = core.summarizeAbsence({ dates: ['2026-11-03'], moved: 2, unscheduled: [] });
  assert.match(summary.text, /2 个学习时段/);
  assert.equal(summary.tone, 'ok');
  assert.equal(summary.moved, 2);
});

test('summarizeAbsence 有挪不动的项时降级为警告并写明数量', () => {
  const summary = core.summarizeAbsence({
    dates: ['2026-11-03'], moved: 1, unscheduled: [{ task_id: 'a' }, { task_id: 'b' }],
  });
  assert.match(summary.text, /2 个任务/);
  assert.equal(summary.tone, 'warn');
  assert.equal(summary.pending, 2);
});

test('summarizeAbsence 当天没任务时明确说不用调整', () => {
  const summary = core.summarizeAbsence({ dates: ['2026-11-03'], moved: 0, unscheduled: [] });
  assert.match(summary.text, /不用调整/);
});

test('summarizeAbsence 带出后端给的原因', () => {
  const summary = core.summarizeAbsence({
    dates: ['2026-11-03'], moved: 0, unscheduled: [],
    notes: ['2026-11-03：后面几天排不下，已保留原计划'],
  });
  assert.match(summary.text, /后面几天排不下/);
});

test('summarizeAbsence 多天报备说天数', () => {
  const summary = core.summarizeAbsence({ dates: ['2026-11-03', '2026-11-04'], moved: 3 });
  assert.match(summary.text, /2 天/);
});

test('summarizeFillSunday 报告挪了几个', () => {
  const summary = core.summarizeFillSunday({ moved: 2, date: '2026-11-08' });
  assert.match(summary.text, /2026-11-08/);
  assert.equal(summary.tone, 'ok');
});

test('summarizeFillSunday 没得补时说明原因而不是装作成功', () => {
  const summary = core.summarizeFillSunday({ moved: 0, reason: '没有需要补的内容' });
  assert.match(summary.text, /没有需要补的内容/);
  assert.equal(summary.tone, 'muted');
});

test('summarizeFillSunday 放不下的部分留在原处', () => {
  const summary = core.summarizeFillSunday({ moved: 1, unscheduled: [{ task_id: 'x' }], date: '2026-11-08' });
  assert.match(summary.text, /留在原处/);
  assert.equal(summary.tone, 'warn');
});
