/* v0.6.0 成绩回流与提交队列前端模型测试（node --test） */
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const fs = require('node:fs');

const legacy = path.resolve(__dirname, '..', '..', 'source', 'debug');
const PROBE = path.join(fs.existsSync(legacy) ? legacy : path.resolve(__dirname, '..', '..', '..', '03_前端'), 'web_ui_probe');
const grade = require(path.join(PROBE, 'core', 'grade.js'));

function envelope(data) {
  return {ok: true, data: data};
}

test('成绩卡同时给出 AI 分、教师分、权重、最终分', () => {
  const model = grade.gradeModel(envelope({
    ai: {percent: 80, checked_at: '2026-10-22T01:00:00+00:00'},
    teacher: {score: 90, name: '李晓明', comment: '思路清楚', updated_at: '2026-10-22T03:00:00+00:00', decided: true, decision: 'approved'},
    weights: {ai_percent: 40, teacher_percent: 60},
    final_score: 86,
    final_score_source: 'teacher_final',
    receipt_no: 'SC-20261022-7F3A1B'
  }));
  assert.strictEqual(model.ok, true);
  assert.strictEqual(model.grid.length, 4);
  const labels = model.grid.map((item) => item.label);
  assert.deepStrictEqual(labels, ['AI 初评', '教师评分', '权重', '最终成绩']);
  assert.strictEqual(model.grid[0].value, '80 分');
  assert.strictEqual(model.grid[1].value, '90 分');
  assert.strictEqual(model.grid[2].value, '40 / 60');
  assert.strictEqual(model.grid[3].value, '86 分');
});

test('教师姓名、评语、更新时间和提交编号都能透出', () => {
  const model = grade.gradeModel(envelope({
    ai: {percent: 70},
    teacher: {score: 88, name: '李晓明', comment: '第三题再细化', updated_at: '2026-10-22T03:00:00+00:00', decided: true},
    weights: {ai_percent: 40, teacher_percent: 60},
    final_score: 80.8,
    receipt_no: 'SC-20261022-ABCDEF'
  }));
  assert.strictEqual(model.teacherName, '李晓明');
  assert.strictEqual(model.comment, '第三题再细化');
  assert.ok(model.updatedAt.startsWith('2026-10-22'));
  assert.strictEqual(model.receiptNo, 'SC-20261022-ABCDEF');
});

test('未评分时标签为待评分并给出说明', () => {
  const model = grade.gradeModel(envelope({
    ai: {percent: 75},
    teacher: {score: null, decided: false},
    weights: {ai_percent: 40, teacher_percent: 60},
    final_score: null
  }));
  assert.strictEqual(model.label, '待评分');
  assert.strictEqual(model.decided, false);
  assert.ok(model.message.includes('还没有评分'));
  assert.strictEqual(model.grid[1].value, '—');
});

test('退回状态标签为已退回', () => {
  const model = grade.gradeModel(envelope({
    ai: {percent: 50},
    teacher: {score: 60, decided: true, decision: 'returned'},
    weights: {ai_percent: 40, teacher_percent: 60},
    final_score: 56
  }));
  assert.strictEqual(model.label, '已退回');
  assert.strictEqual(model.returned, true);
});

test('云端不可用时返回可读的错误说明而不是崩溃', () => {
  const model = grade.gradeModel({ok: false, error: {code: 'CLOUD_DISABLED', message: '还没配置云端地址。'}});
  assert.strictEqual(model.ok, false);
  assert.strictEqual(model.message, '还没配置云端地址。');
  assert.deepStrictEqual(model.grid, []);
});

test('权重缺失时默认 40 / 60', () => {
  const model = grade.gradeModel(envelope({
    ai: {percent: 80},
    teacher: {score: 90, decided: true},
    final_score: 86
  }));
  assert.strictEqual(model.grid[2].value, '40 / 60');
});

test('队列统计四个计数卡齐全', () => {
  const model = grade.queueModel({
    ok: true,
    stats: {pending: 2, uploading: 1, sent: 5, dead: 1},
    items: []
  });
  assert.strictEqual(model.ok, true);
  assert.strictEqual(model.stats.length, 4);
  assert.strictEqual(model.stats[0].value, 2);
  assert.strictEqual(model.stats[2].value, 5);
  assert.strictEqual(model.stats[3].tone, 'warn');
});

test('回执编号只在服务器收妥后出现', () => {
  const model = grade.queueModel({
    ok: true,
    stats: {pending: 1, sent: 1},
    items: [
      {submission_id: 'a', state: 'sent', receipt_no: 'SC-20261022-111111', assignment_name: '第一次作业'},
      {submission_id: 'b', state: 'failed', last_error: '连接超时', attempt_count: 2, max_attempts: 5, retryable: true}
    ]
  });
  assert.strictEqual(model.items[0].receiptNo, 'SC-20261022-111111');
  assert.strictEqual(model.items[0].tone, 'info');
  assert.strictEqual(model.items[1].receiptNo, '');
  assert.strictEqual(model.items[1].tone, 'warn');
  assert.strictEqual(model.items[1].retryable, true);
  assert.strictEqual(model.items[1].attemptCount, 2);
});

test('死信条目标记为 block 色调且仍需人工处理', () => {
  const model = grade.queueModel({
    ok: true,
    stats: {dead: 1},
    items: [{submission_id: 'x', state: 'dead', state_label: '多次失败，需人工处理'}]
  });
  assert.strictEqual(model.items[0].tone, 'block');
  assert.strictEqual(model.items[0].stateLabel, '多次失败，需人工处理');
});

test('队列为空时返回空列表而不是报错', () => {
  const model = grade.queueModel({ok: true, stats: {}, items: []});
  assert.strictEqual(model.ok, true);
  assert.deepStrictEqual(model.items, []);
  assert.strictEqual(model.stats[0].value, 0);
});

test('分数文本统一保留一位小数', () => {
  assert.strictEqual(grade.scoreText(86.44), '86.4 分');
  assert.strictEqual(grade.scoreText(100), '100 分');
  assert.strictEqual(grade.scoreText(null), '—');
});
