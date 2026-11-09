/* v0.7.2 分数展示口径测试（node --test）
 *
 * 服务端 score 是原始分（满分可能是 50 / 10），teacher_score 与 final_score
 * 是百分制。这里锁住"优先 score_percent、回落 score"，以及原始分只进 title。
 */
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const fs = require('node:fs');

const legacy = path.resolve(__dirname, '..', '..', 'source', 'debug');
const PROBE = path.join(fs.existsSync(legacy) ? legacy : path.resolve(__dirname, '..', '..', '..', '03_前端'), 'web_ui_probe');
const score = require(path.join(PROBE, 'core', 'score.js'));

test('有 score_percent 时 AI 初评用百分制，原始分只进 title', () => {
  const model = score.scoreMetaModel({
    score: 40,
    max_score: 50,
    score_percent: 80,
    teacher_score: 80,
    final_score: 80,
    ai_weight_percent: 40
  });
  assert.strictEqual(model.hasAny, true);
  assert.strictEqual(model.ai.unit, 'percent');
  assert.strictEqual(model.ai.value, 80);
  assert.ok(model.text.includes('AI初评：80'));
  assert.ok(!model.text.includes('AI初评：40'), '不能再用原始分当 AI 初评');
  assert.strictEqual(model.title, 'AI 原始分 40 / 50');
});

test('老服务端没有 score_percent 时回落原始分，不显示 undefined', () => {
  const model = score.scoreMetaModel({score: 40, max_score: 50, teacher_score: 80, final_score: 64});
  assert.strictEqual(model.ai.unit, 'raw');
  assert.ok(model.text.includes('AI初评：40'));
  assert.ok(!model.text.includes('undefined'));
  assert.strictEqual(model.title, 'AI 原始分 40 / 50');
});

test('AI 分缺失时显示破折号且不产生原始分 title', () => {
  const model = score.scoreMetaModel({score: null, max_score: 50, teacher_score: 80, final_score: 80});
  assert.ok(model.text.includes('AI初评：—'));
  assert.strictEqual(model.title, '');
});

test('教师分与最终分缺失时给出待评分 / 待确认', () => {
  const model = score.scoreMetaModel({score: 40, max_score: 50, score_percent: 80});
  assert.ok(model.text.includes('教师评分：待评分'));
  assert.ok(model.text.includes('最终成绩：待确认'));
  assert.ok(!model.text.includes('AI占比'));
});

test('AI 占比为 0 时仍然显示 0%（0 是有效权重，不能被当缺失）', () => {
  const model = score.scoreMetaModel({score_percent: 80, teacher_score: 92, final_score: 92, ai_weight_percent: 0});
  assert.ok(model.text.includes('AI占比 0%'));
});

test('三个分全部缺失且没有等级时整行不显示', () => {
  assert.strictEqual(score.scoreMetaModel({}).hasAny, false);
  assert.strictEqual(score.scoreMetaModel(null).hasAny, false);
});

test('教师分留空串时按缺失处理，显示待评分', () => {
  const model = score.scoreMetaModel({score: 40, max_score: 50, teacher_score: '', final_score: null});
  assert.ok(model.text.includes('教师评分：待评分'));
  assert.ok(model.text.includes('最终成绩：待确认'));
});

test('三个分全是空串时整行不显示，回落到等级文案', () => {
  const model = score.scoreMetaModel({score: '', teacher_score: '', final_score: '', grade: 'A'});
  assert.strictEqual(model.hasAny, false);
});

test('aiScoreModel 直接给百分制与原始分两个口径', () => {
  const ai = score.aiScoreModel({score: 8, max_score: 10, score_percent: 80});
  assert.strictEqual(ai.percent, 80);
  assert.strictEqual(ai.rawScore, 8);
  assert.strictEqual(ai.maxScore, 10);
  assert.strictEqual(ai.value, 80);
});

test('score_percent 是字符串数字时也能识别', () => {
  const ai = score.aiScoreModel({score: '40', max_score: '50', score_percent: '80'});
  assert.strictEqual(ai.value, 80);
  assert.strictEqual(ai.unit, 'percent');
  assert.strictEqual(ai.title, 'AI 原始分 40 / 50');
});

/* ---- 反馈岛的单值展示：最终分 → 教师分 → AI百分制 → AI原始分(带分母) ---- */

test('反馈岛：有最终分时直接用最终分', () => {
  const model = score.displayScoreModel({
    final_score: 80, teacher_score: 90, score_percent: 60, score: 30, max_score: 50
  });
  assert.strictEqual(model.unit, 'final');
  assert.strictEqual(model.text, '80');
});

test('反馈岛：最终分为空时退到教师分', () => {
  const model = score.displayScoreModel({final_score: null, teacher_score: 88, score: 40, max_score: 50});
  assert.strictEqual(model.unit, 'teacher');
  assert.strictEqual(model.text, '88');
});

test('反馈岛：最终分与教师分都空时用百分制的 score_percent', () => {
  const model = score.displayScoreModel({
    final_score: null, teacher_score: '', score_percent: 80, score: 40, max_score: 50
  });
  assert.strictEqual(model.unit, 'percent');
  assert.strictEqual(model.text, '80');
  assert.ok(!model.text.includes('40'), '不能把 40/50 的原始分当百分制显示');
  assert.strictEqual(model.title, 'AI 原始分 40 / 50');
});

test('反馈岛：只有原始分时必须带上分母', () => {
  const model = score.displayScoreModel({score: 40, max_score: 50});
  assert.strictEqual(model.unit, 'raw');
  assert.strictEqual(model.text, '40 / 50');
  assert.strictEqual(model.title, 'AI 原始分 40 / 50');
});

test('反馈岛：只有原始分且没有满分时只显示原始分，不出 NaN', () => {
  const model = score.displayScoreModel({score: 40, max_score: null});
  assert.strictEqual(model.text, '40');
  assert.ok(!model.text.includes('NaN'));
});

test('反馈岛：三者全空时退回占位符（等价于等级文案分支）', () => {
  const model = score.displayScoreModel({final_score: '', teacher_score: '', score_percent: '', score: '', grade: 'A'});
  assert.strictEqual(model.unit, 'none');
  assert.strictEqual(model.text, '—');
  assert.strictEqual(score.displayScoreModel(null).text, '—');
});

test('反馈岛：老服务端响应（无 score_percent）不显示 undefined / NaN', () => {
  const model = score.displayScoreModel({score: 40, max_score: 50, teacher_score: undefined});
  assert.ok(!model.text.includes('undefined'));
  assert.ok(!model.text.includes('NaN'));
  assert.strictEqual(model.text, '40 / 50');
});
