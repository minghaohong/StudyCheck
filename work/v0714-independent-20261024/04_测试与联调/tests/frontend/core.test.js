/* v0.6.0 前端核心模块测试（node --test） */
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const fs = require('node:fs');

const legacy = path.resolve(__dirname, '..', '..', 'source', 'debug');
const PROBE = path.join(fs.existsSync(legacy) ? legacy : path.resolve(__dirname, '..', '..', '..', '03_前端'), 'web_ui_probe');
const taskState = require(path.join(PROBE, 'core', 'task-state.js'));
const diagnosis = require(path.join(PROBE, 'core', 'diagnosis.js'));
const theme = require(path.join(PROBE, 'core', 'theme.js'));

test('状态机共 12 个状态且都有中文标签', () => {
  assert.strictEqual(taskState.STATES.length, 12);
  taskState.STATES.forEach((item) => {
    assert.ok(item.code && item.label, '缺少 code 或 label');
    assert.ok(/[\u4e00-\u9fa5]/.test(item.label), item.code + ' 标签不是中文');
  });
});

test('状态优先级：教师评分 > 退回 > 已提交 > 可提交', () => {
  assert.strictEqual(taskState.derive({teacherScored: true, returned: true, submitted: true}).code, 'teacher_scored');
  assert.strictEqual(taskState.derive({returned: true, submitted: true}).code, 'returned');
  assert.strictEqual(taskState.derive({submitted: true, ready: true}).code, 'submitted');
  assert.strictEqual(taskState.derive({ready: true}).code, 'ready');
});

test('超时优先于可提交，未达标归为自查未达标', () => {
  assert.strictEqual(taskState.derive({expired: true, ready: true}).code, 'expired');
  assert.strictEqual(taskState.derive({selfChecked: true, selfCheckPassed: false}).code, 'check_failed');
});

test('诊断推导：有阻塞项时不显示可提交', () => {
  const payload = {
    ok: true,
    data: {
      can_submit: false,
      blockers: [
        {code: 'SELF_CHECK_BELOW_THRESHOLD', level: 'block', title: '自查分数不够'},
      ],
    },
  };
  const result = taskState.deriveFromDiagnosis(payload, {});
  assert.strictEqual(result.state.code, 'check_failed');
  assert.strictEqual(result.blockerCount, 1);
});

test('诊断推导：退回与超时能被识别', () => {
  const returned = taskState.deriveFromDiagnosis({data: {blockers: [{code: 'TEACHER_RETURNED', level: 'block'}]}}, {});
  assert.strictEqual(returned.state.code, 'returned');
  const expired = taskState.deriveFromDiagnosis({data: {blockers: [{code: 'ANSWER_WINDOW_EXPIRED', level: 'block'}]}}, {});
  assert.strictEqual(expired.state.code, 'expired');
});

test('合并诊断：同错误码只留一条，阻塞项排在前面', () => {
  const merged = diagnosis.merge(
    [{code: 'B', level: 'info', title: '提示'}],
    [{code: 'A', level: 'block', title: '阻塞', detail: '缺 3 题'}, {code: 'B', level: 'block', title: '重复'}]
  );
  assert.strictEqual(merged.length, 2);
  assert.strictEqual(merged[0].code, 'A');
  assert.strictEqual(merged[1].code, 'B');
});

test('渲染模型：单一阻塞项时标题就是那一项', () => {
  const model = diagnosis.renderModel({
    data: {can_submit: false, blockers: [{code: 'X', level: 'block', title: '还有必看视频没完成'}]},
  });
  assert.strictEqual(model.canSubmit, false);
  assert.strictEqual(model.headline, '还有必看视频没完成');
  assert.strictEqual(model.blockingCount, 1);
});

test('渲染模型：无阻塞项时可提交', () => {
  const model = diagnosis.renderModel({data: {can_submit: true, blockers: []}});
  assert.strictEqual(model.canSubmit, true);
  assert.match(model.headline, /可以提交/);
});

test('时长格式化覆盖分钟与小时', () => {
  assert.strictEqual(diagnosis.formatDuration(45), '0 分 45 秒');
  assert.strictEqual(diagnosis.formatDuration(125), '2 分 05 秒');
  assert.strictEqual(diagnosis.formatDuration(3725), '1 小时 2 分');
});

test('追踪模型给出当前阶段与是否已结算', () => {
  const model = diagnosis.trackingModel({
    data: {
      steps: [
        {key: 'server_received', label: '服务器已接收', state: 'done'},
        {key: 'teacher_pending', label: '教师待审核', state: 'current'},
        {key: 'teacher_scored', label: '教师已评分', state: 'pending'},
      ],
      final_score: null,
      settled: false,
    },
  });
  assert.strictEqual(model.current.key, 'teacher_pending');
  assert.strictEqual(model.settled, false);
  assert.strictEqual(model.headline, '教师待审核');
});

test('主题注册表包含 v0.4.8 经典主题', () => {
  const legacy = theme.legacyThemes().map((item) => item.key).sort();
  assert.deepStrictEqual(legacy, ['classic', 'indigo']);
  assert.strictEqual(theme.label('classic'), '经典樱花');
  assert.strictEqual(theme.label('indigo'), '经典靛蓝');
});

test('主题解析兼容旧值并兜底', () => {
  assert.strictEqual(theme.resolve('light'), 'lily');
  assert.strictEqual(theme.resolve('dark'), 'paris');
  assert.strictEqual(theme.resolve('classic'), 'classic');
  assert.strictEqual(theme.resolve('不存在的主题'), 'lily');
  assert.strictEqual(theme.isLegacy('classic'), true);
  assert.strictEqual(theme.isLegacy('lily'), false);
});
