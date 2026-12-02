/* v0.7.1 学习复盘前端模型测试（node --test）
 *
 * 被测：source/debug/web_ui_probe/core/review.js
 * 这一层是纯逻辑（不碰 DOM、不发请求），所以直接断言服务端信封 → 视图模型的转换。
 * 服务端在数据库没就绪时回空数组 + data_error，因此每个 model 都必须能吞脏输入。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const legacy = path.resolve(__dirname, '..', '..', 'source', 'debug');
const PROBE = path.join(fs.existsSync(legacy) ? legacy : path.resolve(__dirname, '..', '..', '..', '03_前端'), 'web_ui_probe');
const review = require(path.join(PROBE, 'core', 'review.js'));

function envelope(data) {
  return {ok: true, data: data};
}

/* 每条都跑一遍，确认「脏信封不抛异常」而不是只看返回值 */
function dirtyEnvelopes() {
  return [null, undefined, {ok: false}, {ok: true, data: {}}, [], 'oops', 0];
}

/* --------------------------------------------------------------------- */
/* 1. 错题本                                                              */
/* --------------------------------------------------------------------- */

test('错题本给出 ok、counts 与 high/medium/low 三档分组', () => {
  const model = review.wrongBookModel(envelope({
    items: [
      {id: 'w1', topic: '分数加减', message: '同分母相加忘记约分', severity: 'high', appearances: 3, date: '2026-10-20', assignment_name: '第三单元练习'},
      {id: 'w2', topic: '单位换算', message: '米和厘米混淆', severity: 'medium', appearances: 1, date: '2026-10-19', assignment_name: '第三单元练习'},
      {id: 'w3', topic: '审题', message: '漏看「至少」', severity: 'low', appearances: 1, date: '2026-10-18', assignment_name: '随堂测'}
    ],
    topics: [],
    counts: {items: 12, topics: 7, assignments: 3, repeat: 4}
  }));

  assert.equal(model.ok, true);
  assert.deepEqual(model.groups.map((group) => group.key), ['high', 'medium', 'low']);
  assert.equal(model.groups.length, 3);
  /* counts 是服务端全量口径，有就用服务端的，不能被已下发条目覆盖 */
  assert.equal(model.counts.items, 12);
  assert.equal(model.counts.topics, 7);
  assert.equal(model.counts.assignments, 3);
  assert.equal(model.counts.repeat, 4);
  assert.equal(model.groups[0].items.length, 1);
  assert.equal(model.groups[1].items.length, 1);
  assert.equal(model.groups[2].items.length, 1);
  assert.equal(model.groups[0].items[0].title, '同分母相加忘记约分');
});

test('错题本里 severity 为 high 的条目落在 tone 为 warn 的组里', () => {
  const model = review.wrongBookModel(envelope({
    items: [
      {id: 'w1', message: '高频错', severity: 'high'},
      {id: 'w2', message: '中等错', severity: 'medium'},
      {id: 'w3', message: '轻微错', severity: 'low'},
      /* 没写 severity 的按「轻微问题」兜底，不能凭空进高频组 */
      {id: 'w4', message: '没标级别'}
    ],
    counts: {}
  }));

  const warn = model.groups.find((group) => group.tone === 'warn');
  assert.ok(warn, '必须存在 tone 为 warn 的分组');
  assert.equal(warn.key, 'high');
  assert.deepEqual(warn.items.map((item) => item.id), ['w1']);
  assert.ok(warn.items.every((item) => item.severity === 'high'));
  assert.equal(model.groups.find((group) => group.key === 'low').items.length, 2);
  assert.equal(model.groups.find((group) => group.key === 'medium').tone, 'info');
  assert.equal(model.groups.find((group) => group.key === 'low').tone, 'muted');
});

test('错题本 items 为空时 ok 仍可判断，各组 items 都是空数组', () => {
  const model = review.wrongBookModel(envelope({items: [], topics: [], counts: {items: 0, topics: 0}}));

  assert.equal(model.ok, true);
  assert.equal(model.error, '');
  assert.equal(model.groups.length, 3);
  model.groups.forEach((group) => {
    assert.ok(Array.isArray(group.items), group.key + ' 的 items 必须是数组');
    assert.equal(group.items.length, 0);
  });
  assert.equal(model.counts.items, 0);
  assert.equal(model.counts.topics, 0);
});

test('错题本对 null / undefined / ok:false / 空 data / 混 null 条目不抛异常', () => {
  dirtyEnvelopes().forEach((payload) => {
    assert.doesNotThrow(() => review.wrongBookModel(payload), 'payload=' + JSON.stringify(payload));
    const model = review.wrongBookModel(payload);
    assert.equal(model.groups.length, 3);
    assert.equal(typeof model.ok, 'boolean');
  });

  /* 数组里混 null 和其他非对象，只能被丢掉，不能让 map 崩掉 */
  const mixed = review.wrongBookModel(envelope({
    items: [null, undefined, 'x', 42, {id: 'w1', message: '好条目', severity: 'high'}],
    counts: {}
  }));
  assert.equal(mixed.groups[0].items.length, 1);
  assert.equal(mixed.groups[0].items[0].id, 'w1');
  assert.equal(mixed.counts.items, 1);

  /* ok:false 要给出可显示的错误文案，而不是渲染一张空表 */
  const failed = review.wrongBookModel({ok: false, error: {message: '数据库未就绪'}});
  assert.equal(failed.ok, false);
  assert.equal(failed.error, '数据库未就绪');
});

test('错题本 counts 缺失时按已下发条目现算', () => {
  const model = review.wrongBookModel(envelope({
    items: [
      {id: 'w1', topic: '分数', severity: 'high', appearances: 2, assignment_name: '练习A', date: '2026-10-20'},
      {id: 'w2', topic: '分数', severity: 'low', appearances: 1, assignment_name: '练习A', date: '2026-10-19'}
    ]
  }));
  assert.equal(model.counts.items, 2);
  assert.equal(model.counts.topics, 1);
  assert.equal(model.counts.assignments, 1);
  assert.equal(model.counts.repeat, 1);
  assert.equal(model.dataError, '');
});

/* --------------------------------------------------------------------- */
/* 2. 薄弱点                                                              */
/* --------------------------------------------------------------------- */

test('薄弱点 trend 映射到 tone：worsening→warn、improving→good、steady→muted', () => {
  const model = review.weakPointModel(envelope({
    topics: [
      {topic: '分数加减', trend: 'worsening', count: 6, recent_count: 4, earlier_count: 2, severity: 'high'},
      {topic: '单位换算', trend: 'improving', count: 3, recent_count: 1, earlier_count: 2, severity: 'medium'},
      {topic: '审题', trend: 'steady', count: 2, recent_count: 1, earlier_count: 1, severity: 'low'},
      /* 没给 trend 的按 steady 处理 */
      {topic: '书写', count: 1}
    ],
    summary: {topics: 4, improving: 1, worsening: 1, steady: 2, window_days: 14}
  }));

  const byTopic = {};
  model.topics.forEach((entry) => { byTopic[entry.topic] = entry; });
  assert.equal(byTopic['分数加减'].tone, 'warn');
  assert.equal(byTopic['单位换算'].tone, 'good');
  assert.equal(byTopic['审题'].tone, 'muted');
  assert.equal(byTopic['书写'].tone, 'muted');
  assert.equal(byTopic['书写'].trend, 'steady');
  assert.equal(byTopic['分数加减'].countLabel, '出现 6 次');
});

test('薄弱点 summary 的数字原样透出', () => {
  const model = review.weakPointModel(envelope({
    topics: [{topic: '分数', trend: 'worsening', count: 3}],
    summary: {topics: 9, improving: 4, worsening: 3, steady: 2, window_days: 30, reference_date: '2026-10-22'}
  }));

  assert.equal(model.summary.topics, 9);
  assert.equal(model.summary.improving, 4);
  assert.equal(model.summary.worsening, 3);
  assert.equal(model.summary.steady, 2);
  assert.equal(model.summary.windowDays, 30);
  assert.equal(model.summary.referenceDate, '2026-10-22');
});

test('薄弱点 hint 同时给出「最近」与窗口天数', () => {
  const model = review.weakPointModel(envelope({
    topics: [{topic: '分数', trend: 'worsening', count: 5, recent_count: 3, earlier_count: 1}],
    summary: {window_days: 7}
  }));
  const hint = model.topics[0].hint;
  assert.match(hint, /最近/);
  assert.match(hint, /7/);
  assert.match(hint, /3 次/);

  /* 窗口天数缺失时用默认 14 天，hint 里仍要写出来 */
  const fallback = review.weakPointModel(envelope({topics: [{topic: '分数'}]}));
  assert.equal(fallback.summary.windowDays, 14);
  assert.match(fallback.topics[0].hint, /最近/);
  assert.match(fallback.topics[0].hint, /14/);
});

test('薄弱点空列表 empty 为 true，脏输入不抛异常', () => {
  const empty = review.weakPointModel(envelope({topics: [], summary: {}}));
  assert.equal(empty.empty, true);
  assert.deepEqual(empty.topics, []);
  assert.equal(empty.summary.topics, 0);
  assert.equal(empty.ok, true);

  dirtyEnvelopes().forEach((payload) => {
    assert.doesNotThrow(() => review.weakPointModel(payload), 'payload=' + JSON.stringify(payload));
    const model = review.weakPointModel(payload);
    assert.equal(model.empty, true);
  });

  /* 混 null 条目 + 数字型字符串字段 */
  const mixed = review.weakPointModel(envelope({
    topics: [null, 'x', {topic: '分数', trend: 'WORSENING', count: '4', recent_count: '3', earlier_count: 1}],
    summary: {window_days: '0'}
  }));
  assert.equal(mixed.topics.length, 1);
  /* trend 大小写不敏感 */
  assert.equal(mixed.topics[0].tone, 'warn');
  assert.equal(mixed.topics[0].countLabel, '出现 4 次');
  /* window_days 非法时回落默认值 */
  assert.equal(mixed.summary.windowDays, 14);
});

/* --------------------------------------------------------------------- */
/* 3. 学习日历                                                            */
/* --------------------------------------------------------------------- */

test('日历 weekdays 为 7 个，以「一」开头「日」结尾', () => {
  const model = review.calendarModel(envelope({month: '2026-10', days: []}));
  assert.equal(model.weekdays.length, 7);
  assert.equal(model.weekdays[0], '一');
  assert.equal(model.weekdays[6], '日');
  assert.deepEqual(model.weekdays, ['一', '二', '三', '四', '五', '六', '日']);
  assert.equal(model.month, '2026-10');
  assert.equal(model.monthLabel, '2026 年 10 月');
});

test('日历 leading 按 0=周一 … 6=周日 计算', () => {
  const day = (value, weekday) => ({day: value, weekday: weekday, date: '2026-10-0' + value, level: 0});

  /* weekday: 3 表示周四，1 号前面要留 3 个空位 */
  const thursday = review.calendarModel(envelope({month: '2026-10', days: [day(1, 3), day(2, 4)]}));
  assert.equal(thursday.leading, 3);

  /* 1 号是周一 → 不留空位 */
  const monday = review.calendarModel(envelope({month: '2026-10', days: [day(1, 0)]}));
  assert.equal(monday.leading, 0);

  /* 1 号是周日 → 留 6 个空位（JS 的 getDay()=0 不能直接当 leading） */
  const sunday = review.calendarModel(envelope({month: '2026-10', days: [day(1, 6)]}));
  assert.equal(sunday.leading, 6);

  /* 缺 weekday 时按月份自己算：2026-10-01 是周四 */
  const derived = review.calendarModel(envelope({month: '2026-10', days: [day(1, undefined)]}));
  assert.equal(derived.leading, 3);
});

test('日历 cells 数量与 days 一致，level 越界被夹到 0–4', () => {
  const model = review.calendarModel(envelope({
    month: '2026-10',
    days: [
      {day: 1, date: '2026-10-01', level: 0, minutes: 0, submissions: 0},
      {day: 2, date: '2026-10-02', level: 2, minutes: 30, submissions: 1},
      {day: 3, date: '2026-10-03', level: 9, minutes: 120, submissions: 2},
      {day: 4, date: '2026-10-04', level: -5, minutes: 0, submissions: 0},
      {day: 5, date: '2026-10-05', level: '4', minutes: '45', submissions: '1'}
    ],
    summary: {}
  }));

  assert.equal(model.cells.length, 5);
  assert.deepEqual(model.cells.map((cell) => cell.day), [1, 2, 3, 4, 5]);
  model.cells.forEach((cell) => {
    assert.ok(cell.level >= 0 && cell.level <= 4, 'level 越界: ' + cell.level);
  });
  assert.equal(model.cells[2].level, 4);
  assert.equal(model.cells[3].level, 0);
  assert.equal(model.cells[4].level, 4);
  assert.equal(model.cells[4].minutes, 45);
  assert.equal(model.cells[1].active, true);
  assert.equal(model.cells[0].active, false);
  assert.match(model.cells[1].hint, /30 分钟/);
  assert.match(model.cells[0].hint, /还没有学习记录/);
});

test('日历 summary 的连续天数取自 data.streak', () => {
  const model = review.calendarModel(envelope({
    month: '2026-10',
    days: [{day: 1, date: '2026-10-01', level: 1, minutes: 10, submissions: 1, passed: 1}],
    streak: {current: 4, longest: 11},
    summary: {active_days: 1, total_minutes: 10, total_submissions: 1, passed: 1, avg_score: 88}
  }));

  assert.equal(model.summary.streakCurrent, 4);
  assert.equal(model.summary.streakLongest, 11);
  assert.equal(model.summary.activeDays, 1);
  assert.equal(model.summary.totalMinutes, 10);
  assert.equal(model.summary.passed, 1);
  assert.equal(model.summary.avgScore, 88);
});

test('日历 days 为空时 cells 为空数组，脏输入不抛异常', () => {
  const empty = review.calendarModel(envelope({month: '2026-10', days: [], summary: {}, streak: {}}));
  assert.deepEqual(empty.cells, []);
  assert.equal(empty.leading, 3);
  assert.equal(empty.summary.streakCurrent, 0);
  assert.equal(empty.summary.streakLongest, 0);

  dirtyEnvelopes().forEach((payload) => {
    assert.doesNotThrow(() => review.calendarModel(payload), 'payload=' + JSON.stringify(payload));
    const model = review.calendarModel(payload);
    assert.deepEqual(model.cells, []);
    assert.equal(model.weekdays.length, 7);
  });

  const mixed = review.calendarModel(envelope({
    days: [null, 'x', {day: 1, date: '2026-10-01', level: 'abc', minutes: '', submissions: null}],
    streak: {current: '3', longest: null}
  }));
  assert.equal(mixed.cells.length, 1);
  assert.equal(mixed.cells[0].level, 0);
  assert.equal(mixed.cells[0].minutes, 0);
  assert.equal(mixed.cells[0].active, false);
  assert.equal(mixed.summary.streakCurrent, 3);
  assert.equal(mixed.summary.streakLongest, 0);
});

/* --------------------------------------------------------------------- */
/* 4. 成绩趋势                                                            */
/* --------------------------------------------------------------------- */

test('成绩趋势少于 2 个点时 polyline 为空字符串', () => {
  const none = review.scoreTrendModel(envelope({points: [], summary: {}}));
  assert.equal(none.polyline, '');
  assert.equal(none.areaPolyline, '');
  assert.equal(none.empty, true);

  const single = review.scoreTrendModel(envelope({points: [{date: '2026-10-20', percent: 90}], summary: {}}));
  assert.equal(single.points.length, 1);
  assert.equal(single.polyline, '');
  assert.equal(single.areaPolyline, '');
  assert.equal(single.summary.count, 1);
});

test('成绩趋势 2 个点以上 polyline 与 points 等长且落在 viewBox 内', () => {
  const model = review.scoreTrendModel(envelope({
    points: [
      {date: '2026-10-18', percent: 55},
      {date: '2026-10-19', percent: 72},
      {date: '2026-10-20', percent: 100}
    ],
    summary: {}
  }));

  const coords = model.polyline.split(' ');
  assert.equal(coords.length, model.points.length);
  coords.forEach((pair) => {
    assert.match(pair, /^\d+(\.\d)?,\d+(\.\d)?$/, '点格式应为 x,y：' + pair);
    const [x, y] = pair.split(',').map(Number);
    assert.ok(x >= 0 && x <= 100, 'x 越界: ' + x);
    assert.ok(y >= 0 && y <= 40, 'y 越界: ' + y);
  });
  /* 首点贴左、末点贴右，纵向反向（100 分在顶） */
  assert.equal(coords[0].split(',')[0], '0.0');
  assert.equal(coords[2].split(',')[0], '100.0');
  assert.equal(coords[2].split(',')[1], '0.0');
  assert.match(model.areaPolyline, /^0\.0,40\.0 /);
});

test('成绩趋势 tone 按 85 / 60 两条线切分', () => {
  const model = review.scoreTrendModel(envelope({
    points: [
      {percent: 85}, {percent: 92}, {percent: 60}, {percent: 84.9}, {percent: 59.9}, {percent: 0}
    ],
    summary: {}
  }));
  assert.deepEqual(model.points.map((point) => point.tone), ['good', 'good', 'info', 'info', 'warn', 'warn']);
});

test('成绩趋势 summary 透出 count/first/last/delta/trend/trendLabel/average/best/worst/passRate', () => {
  const model = review.scoreTrendModel(envelope({
    points: [
      {date: '2026-10-18', percent: 50},
      {date: '2026-10-19', percent: 70},
      {date: '2026-10-20', percent: 90}
    ],
    summary: {
      count: 3, first: 50, last: 90, delta: 40, trend: 'up', trend_label: '稳步上升',
      average_percent: 70, best_percent: 90, worst_percent: 50, pass_rate: 66.7
    }
  }));

  assert.equal(model.summary.count, 3);
  assert.equal(model.summary.first, 50);
  assert.equal(model.summary.last, 90);
  assert.equal(model.summary.delta, 40);
  assert.equal(model.summary.trend, 'up');
  assert.equal(model.summary.trendLabel, '稳步上升');
  assert.equal(model.summary.average, 70);
  assert.equal(model.summary.best, 90);
  assert.equal(model.summary.worst, 50);
  assert.equal(model.summary.passRate, 66.7);

  /* summary 缺失时四个统计量要能从 points 现算出来 */
  const derived = review.scoreTrendModel(envelope({
    points: [{percent: 50}, {percent: 70}, {percent: 90}],
    summary: {}
  }));
  assert.equal(derived.summary.average, 70);
  assert.equal(derived.summary.best, 90);
  assert.equal(derived.summary.worst, 50);
  assert.equal(derived.summary.delta, 40);
  assert.equal(derived.summary.trend, 'up');
  assert.equal(derived.summary.trendLabel, '比第一次提交有进步');
  /* 3 个点里 ≥60 的有 2 个 */
  assert.equal(derived.summary.passRate, 66.7);
  assert.equal(derived.axis.max, 100);
});

test('成绩趋势遇到 null 条目、字符串 percent、NaN 时不抛异常', () => {
  dirtyEnvelopes().forEach((payload) => {
    assert.doesNotThrow(() => review.scoreTrendModel(payload), 'payload=' + JSON.stringify(payload));
    const model = review.scoreTrendModel(payload);
    assert.deepEqual(model.points, []);
    assert.equal(model.polyline, '');
    assert.equal(model.summary.trend, 'unknown');
    assert.equal(model.summary.delta, null);
  });

  const mixed = review.scoreTrendModel(envelope({
    points: [
      null,
      'x',
      {date: '2026-10-20', percent: '80'},
      {date: '2026-10-21', percent: NaN},
      {date: '2026-10-22', percent: 120}
    ],
    summary: {}
  }));
  /* null / 'x' 被丢掉，剩下 3 个点 */
  assert.equal(mixed.points.length, 3);
  assert.equal(mixed.points[0].percent, 80);
  /* NaN → 回落 0，不产生 NaN 坐标 */
  assert.equal(mixed.points[1].percent, 0);
  /* 越界被夹到 100 */
  assert.equal(mixed.points[2].percent, 100);
  assert.equal(mixed.points[2].tone, 'good');
  assert.doesNotMatch(mixed.polyline, /NaN/);
  /* 有 date 时 label 取 MM-DD，没有 date 才回落到「第 N 次」 */
  assert.equal(mixed.points[1].label, '10-21');

  const undated = review.scoreTrendModel(envelope({points: [{percent: 70}, {percent: 80}], summary: {}}));
  assert.equal(undated.points[1].label, '第 2 次');
});

/* --------------------------------------------------------------------- */
/* 5. 时长格式化 / 模块导出                                               */
/* --------------------------------------------------------------------- */

test('formatMinutes：0 显示未学习，90 显示 1 小时 30 分', () => {
  const zero = review.formatMinutes(0);
  assert.match(zero, /未学习/);

  const ninety = review.formatMinutes(90);
  assert.match(ninety, /1/);
  assert.match(ninety, /30/);
  assert.equal(ninety, '1 小时 30 分');

  assert.equal(review.formatMinutes(45), '45 分钟');
  assert.equal(review.formatMinutes(60), '1 小时');
  assert.equal(review.formatMinutes('120'), '2 小时');
});

test('formatMinutes 对负数、null、脏值不抛异常', () => {
  [null, undefined, -5, -0.4, '', 'abc', NaN, {}].forEach((value) => {
    assert.doesNotThrow(() => review.formatMinutes(value), 'value=' + String(value));
    assert.equal(review.formatMinutes(value), '未学习');
  });
  /* 0.4 分钟不足一分钟，不能被说成「未学习」也不能报错 */
  assert.equal(review.formatMinutes(0.4), '不到 1 分钟');
});

test('模块既支持 module.exports 也挂到全局，四个 model 都导出', () => {
  assert.equal(review.VERSION, 1);
  ['wrongBookModel', 'weakPointModel', 'calendarModel', 'scoreTrendModel', 'formatMinutes', 'percentText']
    .forEach((name) => assert.equal(typeof review[name], 'function', name + ' 未导出'));
  assert.equal(review.percentText(85.44), '85.4%');
  assert.equal(review.percentText(null), '—');
});

test('四个 model 对数组 / 字符串 / 数字这类非对象 payload 都不抛异常', () => {
  [null, undefined, [], ['x'], '...', 0, 42, true].forEach((payload) => {
    const label = 'payload=' + JSON.stringify(payload);
    assert.doesNotThrow(() => review.wrongBookModel(payload), label);
    assert.doesNotThrow(() => review.weakPointModel(payload), label);
    assert.doesNotThrow(() => review.calendarModel(payload), label);
    assert.doesNotThrow(() => review.scoreTrendModel(payload), label);
  });
});
