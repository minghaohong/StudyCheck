/* v0.7.2 错题「已掌握」前端模型测试（node --test）
 *
 * 被测：source/debug/web_ui_probe/p2.js 里抽出来的纯函数
 * （masteredModel / masteredLocalMap / masteredRequest / masteredKeyOf）。
 *
 * 这一层不碰 DOM、不发请求，只负责「服务端标记 + 本地兜底 → 每条错题的勾选状态」，
 * 所以直接在 node 里断言。p2.js 是 IIFE，加载时会摸 window / document，
 * 这里给一份最小的假宿主即可（boot() 因为找不到 .content 会自己退出）。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const legacy = path.resolve(__dirname, '..', '..', 'source', 'debug');
const PROBE = path.join(fs.existsSync(legacy) ? legacy : path.resolve(__dirname, '..', '..', '..', '03_前端'), 'web_ui_probe');

/* 最小假宿主：只提供 p2.js 加载期会读到的几个字段 */
global.window = {
  location: {search: ''},
  localStorage: {
    _data: {},
    getItem(key) { return Object.prototype.hasOwnProperty.call(this._data, key) ? this._data[key] : null; },
    setItem(key, value) { this._data[key] = String(value); }
  },
  /* p2.js 顶部会取模型层；这里只要是个真值就能继续加载 */
  StudyCheckReview: {}
};
global.document = {
  readyState: 'complete',
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  createElement() {
    return {
      classList: {add() {}, remove() {}, toggle() {}},
      dataset: {},
      style: {},
      appendChild() {},
      setAttribute() {},
      addEventListener() {}
    };
  }
};

/* p2.js 是挂到 window 上的 IIFE，require 本身没有导出 */
require(path.join(PROBE, 'p2.js'));
const p2 = global.window.StudyCheckP2;

test('p2.js 把纯函数挂到了 window.StudyCheckP2', () => {
  assert.ok(p2, 'StudyCheckP2 未定义');
  ['masteredModel', 'masteredLocalMap', 'masteredRequest', 'masteredKeyOf'].forEach((name) => {
    assert.equal(typeof p2[name], 'function', name + ' 未导出');
  });
});

function envelope(data) {
  return {ok: true, data: data};
}

/* --------------------------------------------------------------------- */
/* 1. 键的口径                                                            */
/* --------------------------------------------------------------------- */

test('错题键优先用服务端下发的 topic_key', () => {
  const key = p2.masteredKeyOf({
    id: '1:0',
    assignment_key: 'A-1',
    topic: '标点符号错误。',
    topic_key: '标点符号错误',
    message: '标点符号错误。'
  });
  assert.deepEqual(key, {assignment_key: 'A-1', issue_key: '标点符号错误'});
});

test('老服务端没有 topic_key 时退回 topic / message / location', () => {
  assert.equal(p2.masteredKeyOf({assignment_key: 'A-1', topic: '审题'}).issue_key, '审题');
  assert.equal(p2.masteredKeyOf({assignment_key: 'A-1', message: '漏看至少'}).issue_key, '漏看至少');
  assert.equal(p2.masteredKeyOf({assignment_key: 'A-1', location: '第 3 题'}).issue_key, '第 3 题');
  assert.equal(p2.masteredKeyOf({assignment_key: 'A-1'}).issue_key, '');
});

/* --------------------------------------------------------------------- */
/* 2. 服务端为准 / 本地兜底                                                */
/* --------------------------------------------------------------------- */

test('服务端可用时一律以服务端为准，本地旧标记不参与', () => {
  const model = p2.masteredModel(envelope({
    mastered_available: true,
    items: [
      {id: 'w1', assignment_key: 'A-1', topic_key: '分数加减', message: '分数加减', mastered: true},
      {id: 'w2', assignment_key: 'A-1', topic_key: '单位换算', message: '单位换算', mastered: false}
    ]
  }), {w1: false, w2: true});

  const rows = model.rows;
  assert.equal(model.serverTrusted, true);
  assert.equal(rows[0].mastered, true);
  assert.equal(rows[0].source, 'server');
  /* 服务端明确说没掌握，本地那句 true 必须让位 */
  assert.equal(rows[1].mastered, false);
  assert.equal(rows[1].source, 'server');
  assert.equal(model.masteredCount, 1);
  assert.equal(model.localOnlyCount, 0);
});

test('服务端读不到表时退回本地标记', () => {
  const model = p2.masteredModel(envelope({
    mastered_available: false,
    items: [
      {id: 'w1', assignment_key: 'A-1', topic_key: '分数加减', mastered: false},
      {id: 'w2', assignment_key: 'A-1', topic_key: '单位换算', mastered: false}
    ]
  }), {w2: true});

  assert.equal(model.serverTrusted, false);
  assert.equal(model.byId.w1.mastered, false);
  assert.equal(model.byId.w1.source, 'none');
  assert.equal(model.byId.w2.mastered, true);
  assert.equal(model.byId.w2.source, 'local');
  assert.equal(model.localOnlyCount, 1);
});

test('老服务端根本没下发 mastered 时也退回本地', () => {
  const model = p2.masteredModel(envelope({
    items: [{id: 'w1', assignment_key: 'A-1', topic_key: '分数加减'}]
  }), {w1: true});
  assert.equal(model.byId.w1.mastered, true);
  assert.equal(model.byId.w1.source, 'local');
});

test('脏信封与脏条目都不抛异常', () => {
  [null, undefined, {}, [], 'oops', 0, {ok: false}].forEach((payload) => {
    const model = p2.masteredModel(payload, null);
    assert.equal(model.rows.length, 0);
    assert.equal(model.masteredCount, 0);
  });
  const model = p2.masteredModel(envelope({items: [null, 3, 'x', {id: 'w9'}]}), undefined);
  assert.equal(model.rows.length, 4);
  assert.equal(model.byId['item-0'].mastered, false);
  assert.equal(model.byId.w9.issue_key, '');
});

/* --------------------------------------------------------------------- */
/* 3. 本地兜底表的回写                                                    */
/* --------------------------------------------------------------------- */

test('服务端可信时清掉过期的本地标记，未下发的历史条目保留', () => {
  const model = p2.masteredModel(envelope({
    mastered_available: true,
    items: [
      {id: 'w1', assignment_key: 'A-1', topic_key: '分数加减', mastered: true},
      {id: 'w2', assignment_key: 'A-1', topic_key: '单位换算', mastered: false}
    ]
  }), {w1: true, w2: true, w0: true});

  const next = p2.masteredLocalMap(model, {w1: true, w2: true, w0: true});
  assert.deepEqual(next, {w1: true, w0: true});
});

test('服务端不可用时本地标记原样保留', () => {
  const model = p2.masteredModel(envelope({
    mastered_available: false,
    items: [{id: 'w1', assignment_key: 'A-1', topic_key: '分数加减'}]
  }), {w1: true, w2: true});
  assert.deepEqual(p2.masteredLocalMap(model, {w1: true, w2: true}), {w1: true, w2: true});
});

/* --------------------------------------------------------------------- */
/* 4. 请求体                                                              */
/* --------------------------------------------------------------------- */

test('请求体带上身份与错题键', () => {
  const model = p2.masteredModel(envelope({
    identity: {student_id: '张三@示例学校', school_name: '示例学校', student_name: '张三'},
    items: [{id: 'w1', assignment_key: 'A-1', topic_key: '分数加减', message: '分数加减'}]
  }), {});

  assert.deepEqual(p2.masteredRequest(model, 'w1', true), {
    student_id: '张三@示例学校',
    school_name: '示例学校',
    student_name: '张三',
    assignment_key: 'A-1',
    issue_key: '分数加减',
    issue_message: '分数加减',
    mastered: true
  });
  assert.equal(p2.masteredRequest(model, 'w1', false).mastered, false);
});

test('缺作业编号或错题键时不发请求，只存本机', () => {
  const noAssignment = p2.masteredModel(envelope({
    items: [{id: 'w1', assignment_key: '', topic_key: '分数加减'}]
  }), {});
  assert.equal(p2.masteredRequest(noAssignment, 'w1', true), null);

  const noKey = p2.masteredModel(envelope({
    items: [{id: 'w1', assignment_key: 'A-1'}]
  }), {});
  assert.equal(p2.masteredRequest(noKey, 'w1', true), null);
  assert.equal(p2.masteredRequest(noKey, 'unknown', true), null);
});

test('接口路径与四个复盘 GET 同一前缀', () => {
  assert.equal(p2.masteredEndpoint, '/api/v06/review/mastered');
});
