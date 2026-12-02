/* 我的课表纯逻辑层测试（node --test）
 *
 * 课表页原来只能靠浏览器点：解析 → 改表格 → 删一节 → 看角标，全靠肉眼。
 * 这里把 schedule_core.js 的出口逐个断言，覆盖不可变、越界、问题分级和合并分支。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const core = require(path.resolve(__dirname, '..', '..', '..', '03_前端', 'web_ui_probe', 'schedule_core.js'));

function samplePreview() {
  return {
    schema_version: '1.0',
    semester: { name: '2026 秋', start_date: '2026-09-01', weeks: 16, timezone: 'Asia/Shanghai' },
    preferences: { daily_minutes: 90, earliest: '07:30', latest: '22:00', weekend_ok: false, notes: '周三下午有事' },
    entries: [
      {
        id: 'e1',
        course: '高等数学',
        weekday: 1,
        start: '08:00',
        end: '09:40',
        weeks: { from: 1, to: 16, parity: 'all' },
        location: 'A101',
        source: 'text',
        confidence: 0.9,
        evidence: '周一 08:00-09:40 高等数学 A101',
      },
      {
        id: 'e2',
        course: '大学英语',
        weekday: 3,
        start: '14:00',
        end: '15:40',
        weeks: { from: 1, to: 16, parity: 'odd' },
        location: 'B203',
      },
    ],
    unavailable: [{ weekday: 5, start: '19:00', end: '21:00', reason: '社团' }],
  };
}

test('createDraft：不改入参，且不与入参共享引用', () => {
  const preview = samplePreview();
  const snapshot = JSON.stringify(preview);

  const draft = core.createDraft(preview);

  assert.equal(JSON.stringify(preview), snapshot, '入参必须原样不动');
  assert.equal(draft.entries.length, 2);
  assert.equal(draft.entries[0].course, '高等数学');
  assert.equal(draft.semester.weeks, 16);
  assert.equal(draft.preferences.daily_minutes, 90);

  draft.entries[0].course = '被改了';
  draft.entries[0].weeks.parity = 'even';
  draft.semester.name = '被改了';
  assert.equal(preview.entries[0].course, '高等数学', '改草稿不能回流入参');
  assert.equal(preview.entries[0].weeks.parity, 'all');
  assert.equal(preview.semester.name, '2026 秋');
  assert.notEqual(draft.entries[1], preview.entries[1], '条目必须是新对象');
});

test('createDraft：空入参补默认值', () => {
  [undefined, null, {}, { entries: null, semester: null }].forEach((input) => {
    const draft = core.createDraft(input);
    assert.equal(draft.schema_version, '1.0');
    assert.deepEqual(draft.entries, []);
    assert.deepEqual(draft.unavailable, []);
    assert.equal(draft.semester.weeks, 18);
    assert.equal(draft.semester.timezone, 'Asia/Shanghai');
    assert.equal(draft.preferences.daily_minutes, 60);
    assert.equal(draft.preferences.earliest, '08:00');
    assert.equal(draft.preferences.latest, '22:30');
    assert.equal(draft.preferences.weekend_ok, true);
  });
});

test('createDraft：缺字段的条目补 id 与 weeks 默认', () => {
  const draft = core.createDraft({ semester: { weeks: 20 }, entries: [{ course: '线性代数', weekday: 2 }] });
  const entry = draft.entries[0];
  assert.equal(entry.id, 'e1');
  assert.equal(entry.weeks.from, 1);
  assert.equal(entry.weeks.to, 20, '默认周次跟随学期周数');
  assert.equal(entry.weeks.parity, 'all');
  assert.equal(entry.start, '');
  assert.equal(entry.location, '');
});

test('applyCellChange：不可变，改的是新草稿', () => {
  const draft = core.createDraft(samplePreview());
  const before = JSON.stringify(draft);

  const next = core.applyCellChange(draft, 0, 'course', '高等数学（上）');
  const withTime = core.applyCellChange(next, 0, 'start', '08:30');
  const withWeekday = core.applyCellChange(withTime, 1, 'weekday', '5');
  const withLocation = core.applyCellChange(withWeekday, 1, 'location', 'C404');

  assert.equal(JSON.stringify(draft), before, '原草稿必须原样不动');
  assert.equal(next.entries[0].course, '高等数学（上）');
  assert.equal(next.entries[1].course, '大学英语');
  assert.equal(draft.entries[0].course, '高等数学', '旧条目不能被串联修改');
  assert.equal(withTime.entries[0].start, '08:30');
  assert.equal(withWeekday.entries[1].weekday, 5);
  assert.equal(typeof withWeekday.entries[1].weekday, 'number', '星期存数字');
  assert.equal(withLocation.entries[1].location, 'C404');
  assert.notEqual(next.entries, draft.entries, 'entries 数组必须是新的');
});

test('applyCellChange：parity 写进 entries[index].weeks.parity', () => {
  const draft = core.createDraft(samplePreview());

  const next = core.applyCellChange(draft, 1, 'parity', 'even');

  assert.equal(next.entries[1].weeks.parity, 'even');
  assert.equal(next.entries[1].weeks.from, 1, '其它周次字段保留');
  assert.equal(next.entries[1].weeks.to, 16);
  assert.equal(draft.entries[1].weeks.parity, 'odd', '原草稿不受影响');
  assert.equal(draft.entries[1].weeks.parity, 'odd');
});

test('applyCellChange：没有 weeks 的条目也能写 parity', () => {
  const draft = core.createDraft({ entries: [{ course: '体育', weekday: 4, start: '10:00', end: '11:40' }] });
  const next = core.applyCellChange(draft, 0, 'parity', 'odd');
  assert.equal(next.entries[0].weeks.parity, 'odd');
  assert.equal(next.entries[0].weeks.to, 18);
});

test('applyCellChange：越界/脏参数原样返回且不抛异常', () => {
  const draft = core.createDraft(samplePreview());

  assert.equal(core.applyCellChange(draft, 2, 'course', 'x'), draft, '索引等于长度属越界');
  assert.equal(core.applyCellChange(draft, -1, 'course', 'x'), draft);
  assert.equal(core.applyCellChange(draft, 1.5, 'course', 'x'), draft);
  assert.equal(core.applyCellChange(draft, 'abc', 'course', 'x'), draft);
  assert.equal(core.applyCellChange(draft, 0, 'unknown', 'x'), draft, '不支持的 key 不动草稿');
  assert.equal(core.applyCellChange(null, 0, 'course', 'x'), null);
  assert.equal(core.applyCellChange({}, 0, 'course', 'x').entries, undefined);
  assert.equal(core.applyCellChange(core.createDraft({}), 0, 'course', 'x').entries.length, 0);
});

test('removeEntry：删掉指定一节，其余顺序不变', () => {
  const draft = core.createDraft(samplePreview());

  const next = core.removeEntry(draft, 0);

  assert.equal(next.entries.length, 1);
  assert.equal(next.entries[0].course, '大学英语');
  assert.equal(draft.entries.length, 2, '原草稿不能被删');
  assert.equal(draft.entries[0].course, '高等数学');
  assert.equal(core.removeEntry(draft, 5), draft, '越界原样返回');
  assert.equal(core.removeEntry(draft, -1), draft);
  assert.equal(core.removeEntry(null, 0), null);
});

test('removeEntry：删到空表', () => {
  let draft = core.createDraft({ entries: [{ course: '只有一节', weekday: 1 }] });
  draft = core.removeEntry(draft, 0);
  assert.deepEqual(draft.entries, []);
});

test('summarizeIssues：error 与 warning 分开加前缀，blocking 只装 error', () => {
  const result = core.summarizeIssues([
    { level: 'error', code: 'INVALID_ENTRY', message: '第 1 行缺少课程名' },
    { level: 'warning', code: 'TIME_OVERLAP', message: '周一 08:00 与高等数学重叠' },
    { level: 'info', message: '已自动补齐周次' },
    { level: 'error', message: '结束时间早于开始时间' },
  ]);

  assert.deepEqual(result.errors, ['必须修正：第 1 行缺少课程名', '必须修正：结束时间早于开始时间']);
  assert.deepEqual(result.warnings, ['请确认：周一 08:00 与高等数学重叠', '请确认：已自动补齐周次']);
  assert.deepEqual(result.blocking, ['第 1 行缺少课程名', '结束时间早于开始时间']);
  assert.equal(result.blocking.length, result.errors.length, 'blocking 与 error 一一对应');
});

test('summarizeIssues：空/脏输入返回空结构', () => {
  [undefined, null, [], 'x', [null, { message: '没写级别' }]].forEach((input, index) => {
    const result = core.summarizeIssues(input);
    assert.ok(Array.isArray(result.errors));
    assert.ok(Array.isArray(result.warnings));
    assert.ok(Array.isArray(result.blocking));
    if (index === 4) {
      assert.deepEqual(result.errors, []);
      assert.deepEqual(result.warnings, ['请确认：没写级别'], '没标级别的按 warning');
    } else {
      assert.deepEqual(result.errors, []);
      assert.deepEqual(result.warnings, []);
    }
  });
});

test('badgeFor：四种分支', () => {
  assert.deepEqual(core.badgeFor({ blocking: [], conflicts: 0, entryCount: 0 }), { text: '未确认', tone: 'warn' });
  assert.deepEqual(core.badgeFor({ blocking: ['缺课程名'], conflicts: 0, entryCount: 3 }), { text: '需要修正', tone: 'error' });
  assert.deepEqual(core.badgeFor({ blocking: [], conflicts: 2, entryCount: 3 }), { text: '请核对', tone: 'warn' });
  assert.deepEqual(core.badgeFor({ blocking: [], conflicts: 0, entryCount: 3 }), { text: '待确认', tone: 'ok' });
});

test('badgeFor：无条目优先于 error，脏入参不炸', () => {
  assert.equal(core.badgeFor({ blocking: ['缺课程名'], conflicts: 0, entryCount: 0 }).text, '未确认');
  assert.equal(core.badgeFor({ entryCount: undefined, blocking: undefined, conflicts: undefined }).text, '未确认');
  assert.equal(core.badgeFor(null).text, '未确认');
  assert.ok(['ok', 'warn', 'error'].includes(core.badgeFor({ entryCount: 1 }).tone));
});

test('formatCount：节数文案', () => {
  assert.equal(core.formatCount(0), '0 节');
  assert.equal(core.formatCount(7), '7 节');
  assert.equal(core.formatCount(2.9), '2 节');
  assert.equal(core.formatCount(undefined), '0 节');
  assert.equal(core.formatCount('12'), '12 节');
  assert.equal(core.formatCount(-3), '0 节');
});

test('mergeParsed：带 schedule 时整份替换', () => {
  const current = core.createDraft(samplePreview());

  const merged = core.mergeParsed(
    { schedule: { semester: { weeks: 18 }, entries: [{ course: '只留这一节', weekday: 6, start: '09:00', end: '10:00' }] } },
    current,
  );

  assert.equal(merged.entries.length, 1);
  assert.equal(merged.entries[0].course, '只留这一节');
  assert.equal(merged.semester.weeks, 18, '学期信息跟着解析结果走');
  assert.equal(current.entries.length, 2, '当前草稿不被替换动作改写');
});

test('mergeParsed：只有 entries 时并入当前草稿并去重', () => {
  const current = core.createDraft(samplePreview());

  const merged = core.mergeParsed(
    {
      entries: [
        { course: '高等数学', weekday: 1, start: '08:00', end: '09:40', location: 'A101' },
        { course: '大学物理', weekday: 2, start: '10:00', end: '11:40', location: 'C301' },
      ],
      issues: [],
    },
    current,
  );

  assert.equal(merged.entries.length, 3, '重复的高等数学不再追加');
  assert.equal(merged.entries[2].course, '大学物理');
  assert.equal(merged.entries[0].course, '高等数学');
  assert.equal(merged.semester.weeks, 16, '并入时保留当前学期设置');
  assert.equal(current.entries.length, 2, '当前草稿保持不变');
});

test('mergeParsed：解析结果为空时保持当前草稿', () => {
  const current = core.createDraft(samplePreview());
  const merged = core.mergeParsed({ entries: [] }, current);
  assert.equal(merged.entries.length, 2);
  assert.deepEqual(core.mergeParsed(null, null).entries, []);
});

test('导出清单固定', () => {
  ['createDraft', 'applyCellChange', 'removeEntry', 'summarizeIssues', 'badgeFor', 'formatCount', 'mergeParsed'].forEach((name) => {
    assert.equal(typeof core[name], 'function', `${name} 必须是函数`);
  });
});

/* schedule.js 只是 DOM 壳，但「ScheduleCore 不存在时原地降级不报错」这一条
   可以在 node 里用最小 DOM 桩验证：加载不抛异常，空态照常渲染。 */
test('schedule.js：没有 ScheduleCore 时降级加载，不抛异常', () => {
  const store = new Map();
  function stubElement(extra) {
    return Object.assign(
      {
        textContent: '',
        innerHTML: '',
        className: '',
        hidden: true,
        style: {},
        dataset: {},
        addEventListener() {},
        querySelectorAll() {
          return [];
        },
        appendChild() {},
        setAttribute() {},
        closest() {
          return null;
        },
      },
      extra || {},
    );
  }
  const previousDocument = global.document;
  const previousWindow = global.window;
  global.document = {
    querySelector() {
      return stubElement();
    },
    getElementById(id) {
      if (!store.has(id)) store.set(id, stubElement());
      return store.get(id);
    },
    createElement() {
      return stubElement();
    },
    head: stubElement(),
  };
  global.window = { addEventListener() {} };

  try {
    const script = path.resolve(__dirname, '..', '..', '..', '03_前端', 'web_ui_probe', 'schedule.js');
    delete require.cache[require.resolve(script)];
    require(script);

    assert.equal(global.window.ScheduleCore, undefined, '没有 core 时不应该凭空造一个全局');
    assert.match(store.get('scheduleList').innerHTML, /还没有课表内容/, '空态照常渲染');
    assert.equal(store.get('scheduleCount').textContent, '0 节');
  } finally {
    if (previousDocument === undefined) delete global.document;
    else global.document = previousDocument;
    if (previousWindow === undefined) delete global.window;
    else global.window = previousWindow;
  }
});

test('课表解析请求携带本地会话，接口拒绝时显示具体原因', async () => {
  const fs = require('node:fs');
  const vm = require('node:vm');
  const handlers = new Map();
  const nodes = new Map();
  const element = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      value: '', textContent: '', innerHTML: '', style: {}, dataset: {}, hidden: true,
      querySelectorAll: () => [], appendChild() {}, setAttribute() {},
      addEventListener(type, handler) { handlers.set(`${id}:${type}`, handler); },
    });
    return nodes.get(id);
  };
  let captured;
  const sandbox = {
    URLSearchParams, console,
    window: { location: { search: '?session=test-session' }, addEventListener() {} },
    document: {
      querySelector(selector) { return element(selector); },
      getElementById(id) { return element(id); },
      createElement() { return element('created'); },
      head: element('head'),
    },
    fetch: async (url, options) => {
      captured = { url, options };
      return { ok: false, status: 401, json: async () => ({ ok: false, error: '本地会话无效，请重新打开 StudyCheck。' }) };
    },
  };
  const script = path.resolve(__dirname, '..', '..', '..', '03_前端', 'web_ui_probe', 'schedule.js');
  vm.runInNewContext(fs.readFileSync(script, 'utf8'), sandbox);
  await handlers.get('scheduleParse:click')();
  assert.equal(captured.url, '/api/schedule/preview');
  assert.equal(captured.options.headers['X-StudyCheck-Session'], 'test-session');
  assert.match(nodes.get('scheduleStatus').textContent, /本地会话无效/);
});

test('课表格子点击立即汇总条目，离线重开可从本机恢复', async () => {
  const fs = require('node:fs');
  const vm = require('node:vm');
  const handlers = new Map();
  const nodes = new Map();
  const element = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      value: '', textContent: '', innerHTML: '', style: {}, dataset: {}, hidden: true,
      querySelectorAll: () => [], appendChild() {}, setAttribute() {},
      addEventListener(type, handler) { handlers.set(`${id}:${type}`, handler); },
    });
    return nodes.get(id);
  };
  let calls = [];
  const sandbox = {
    URLSearchParams, console,
    window: { location: { search: '?session=local' }, addEventListener() {} },
    document: {
      querySelector(selector) { return element(selector); },
      getElementById(id) { return element(id); },
      createElement() { return element('created'); }, head: element('head'),
    },
    fetch: async (url, options) => {
      calls.push(url);
      assert.equal(options.headers['X-StudyCheck-Session'], 'local');
      if (url === '/api/schedule/status') return {
        ok: true, json: async () => ({ ok: true, result: {
          has_confirmed: true, local_revision: 1, cloud_revision: 0, needs_upload: true,
          summary: { entry_count: 1 }, schedule: { entries: [
            { course: '高等数学', weekday: 1, start: '08:00', end: '10:00' },
          ] },
        } }),
      };
      throw new Error('离线时不应请求云端课表');
    },
  };
  const script = path.resolve(__dirname, '..', '..', '..', '03_前端', 'web_ui_probe', 'schedule.js');
  vm.runInNewContext(fs.readFileSync(script, 'utf8'), sandbox);
  const cell = {
    dataset: { day: '2', hour: '11' },
    classList: { toggle() {} },
  };
  handlers.get('scheduleGrid:click')({ target: { closest: () => cell } });
  assert.match(nodes.get('scheduleList').innerHTML, /有课/);
  handlers.get('scheduleGrid:click')({ target: { closest: () => cell } });
  await handlers.get('.nav-item[data-view="schedule"]:click')();
  assert.deepEqual(calls, ['/api/schedule/status']);
  assert.match(nodes.get('scheduleList').innerHTML, /高等数学/);
  assert.equal(nodes.get('scheduleGridCount').textContent, '2');
});

/* UMD 的浏览器分支：没有 module 时挂到全局 ScheduleCore 上。 */
test('schedule_core.js：浏览器分支挂到全局 ScheduleCore', () => {
  const vm = require('node:vm');
  const fs = require('node:fs');
  const source = fs.readFileSync(
    path.resolve(__dirname, '..', '..', '..', '03_前端', 'web_ui_probe', 'schedule_core.js'),
    'utf8',
  );
  const sandbox = { console };
  vm.runInNewContext(source, sandbox);

  assert.equal(typeof sandbox.ScheduleCore, 'object');
  assert.equal(typeof sandbox.ScheduleCore.createDraft, 'function');
  assert.equal(typeof sandbox.ScheduleCore.badgeFor, 'function');
  assert.equal(sandbox.ScheduleCore.formatCount(3), '3 节');
  assert.equal(sandbox.module, undefined, '沙箱里没有 module，走浏览器分支');
});

test('createDraft：不认识的扩展字段原样带上，避免回存时丢数据', () => {
  const draft = core.createDraft({ entries: [], draft_updated_at: '2026-10-29T10:00:00' });
  assert.equal(draft.draft_updated_at, '2026-10-29T10:00:00');
  assert.equal(draft.schema_version, '1.0');
});


// ---------------------------------------------------------------------------
// 学习偏好权重（阶段② 软偏好）
// ---------------------------------------------------------------------------

test('createDraft 补全五个权重且默认中立', () => {
  const draft = core.createDraft({});
  assert.deepEqual(draft.preferences.weights, {
    morning: 3, afternoon: 3, evening: 3, weekend: 3, spread: 3,
  });
});

test('createDraft 保留学生已填的描述与权重', () => {
  const draft = core.createDraft({
    preferences: { notes: '晚上效率高', weights: { evening: 5, weekend: 0 } },
  });
  assert.equal(draft.preferences.notes, '晚上效率高');
  assert.equal(draft.preferences.weights.evening, 5);
  assert.equal(draft.preferences.weights.weekend, 0);
  assert.equal(draft.preferences.weights.morning, 3, '没填的维度要补中立');
});

test('normalizeWeights 夹紧越界与非数字', () => {
  const weights = core.normalizeWeights({ evening: 9, morning: -4, afternoon: 'abc', weekend: '4.6' });
  assert.equal(weights.evening, 5);
  assert.equal(weights.morning, 0);
  assert.equal(weights.afternoon, 3);
  assert.equal(weights.weekend, 5, '字符串数字要能收下并四舍五入');
});

test('normalizeWeights 丢弃拼错的键', () => {
  const weights = core.normalizeWeights({ night: 5, evening: 2 });
  assert.deepEqual(Object.keys(weights).sort(), ['afternoon', 'evening', 'morning', 'spread', 'weekend']);
  assert.equal(weights.evening, 2);
});

test('applyPreference 不可变：原 draft 的偏好不被改动', () => {
  const draft = core.createDraft({ preferences: { notes: '原本' } });
  const next = core.applyPreference(draft, { notes: '改过', weights: { evening: 5 } });
  assert.equal(draft.preferences.notes, '原本');
  assert.equal(draft.preferences.weights.evening, 3);
  assert.equal(next.preferences.notes, '改过');
  assert.equal(next.preferences.weights.evening, 5);
  assert.notEqual(next, draft);
});

test('applyPreference 合并权重而不是整体替换', () => {
  const draft = core.createDraft({ preferences: { weights: { morning: 1, evening: 2 } } });
  const next = core.applyPreference(draft, { weights: { evening: 5 } });
  assert.equal(next.preferences.weights.morning, 1, '没提到的维度要保留');
  assert.equal(next.preferences.weights.evening, 5);
});

test('applyPreference 只传 notes 时不动权重', () => {
  const draft = core.createDraft({ preferences: { weights: { evening: 5 } } });
  const next = core.applyPreference(draft, { notes: '只改描述' });
  assert.equal(next.preferences.weights.evening, 5);
  assert.equal(next.preferences.notes, '只改描述');
});

test('applyPreference 截断超长描述而不是报错', () => {
  const next = core.applyPreference(core.createDraft({}), { notes: '晚'.repeat(500) });
  assert.equal(next.preferences.notes.length, core.NOTES_LIMIT);
});

test('applyPreference 处理空输入不炸', () => {
  assert.doesNotThrow(() => core.applyPreference(null, null));
  const next = core.applyPreference(undefined, { notes: 'x' });
  assert.equal(next.preferences.notes, 'x');
  assert.equal(next.preferences.weights.morning, 3);
});

test('describeWeights 全中立时明确说没有偏好', () => {
  assert.equal(core.describeWeights({}), '无特别偏好');
  assert.equal(core.describeWeights({ morning: 3, evening: 3, spread: 3 }), '无特别偏好');
});

test('describeWeights 把偏离中立的维度说成人话', () => {
  const text = core.describeWeights({ evening: 5, morning: 0, weekend: 1, spread: 4 });
  assert.match(text, /晚上优先/);
  assert.match(text, /尽量避开上午/);
  assert.match(text, /尽量不占周末/);
  assert.match(text, /每天少排一点/);
});

test('describeWeights 低 spread 说成集中', () => {
  assert.match(core.describeWeights({ spread: 0 }), /集中几天做完/);
});
