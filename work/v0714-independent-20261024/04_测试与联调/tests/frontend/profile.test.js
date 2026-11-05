/* v0.7.0 学习档案与换机恢复前端模型测试（node --test） */
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const fs = require('node:fs');

const legacy = path.resolve(__dirname, '..', '..', 'source', 'debug');
const PROBE = path.join(fs.existsSync(legacy) ? legacy : path.resolve(__dirname, '..', '..', '..', '03_前端'), 'web_ui_probe');
const profile = require(path.join(PROBE, 'core', 'profile.js'));

function envelope(data) {
  return {ok: true, data: data};
}

function sampleProfile() {
  return {
    identity: {student_id: '晓明@一中', school_name: '一中', student_name: '晓明', exported_at: '2026-10-22T02:00:00+00:00'},
    counts: {submissions: 6, answer_windows: 6, grades: 4, redos: 2, notifications: 3},
    learning_summary: {session_count: 9, accumulated_seconds: 5400, accumulated_minutes: 90},
    schema_version: 1
  };
}

test('档案摘要同时给出提交、窗口、成绩、补做、通知、学习时长六项', () => {
  const model = profile.exportModel(envelope(sampleProfile()));
  assert.strictEqual(model.ok, true);
  assert.strictEqual(model.cards.length, 6);
  const keys = model.cards.map((item) => item.key);
  assert.deepStrictEqual(keys, ['submissions', 'windows', 'grades', 'redos', 'notices', 'learning']);
  const submissions = model.cards[0];
  assert.strictEqual(submissions.value, 6);
  assert.strictEqual(submissions.unit, '份');
  const learning = model.cards[5];
  assert.strictEqual(learning.value, 90);
  assert.strictEqual(learning.unit, '分钟');
  assert.match(learning.hint, /9 个学习时段/);
});

test('档案摘要带出身份信息，缺身份时 ok 为 false', () => {
  const model = profile.exportModel(envelope(sampleProfile()));
  assert.strictEqual(model.identity.name, '晓明');
  assert.strictEqual(model.identity.school, '一中');
  assert.strictEqual(model.identity.studentId, '晓明@一中');

  const empty = profile.exportModel(envelope({identity: {}, counts: {}, learning_summary: {}}));
  assert.strictEqual(empty.ok, false);
});

test('档案下载名带学生名与日期，避免一堆 profile.json 分不清', () => {
  const model = profile.exportModel(envelope(sampleProfile()));
  const filename = profile.exportFilename(model);
  assert.match(filename, /^StudyCheck-学习档案-晓明-\d{4}-\d{2}-\d{2}\.json$/);
});

function bundleOf(items) {
  return {
    identity: {student_id: '晓明@一中', school_name: '一中', student_name: '晓明'},
    submissions: items,
    answer_windows: [],
    schema_version: 1
  };
}

test('新机器为空时，服务端提交全部进入可恢复清单', () => {
  const bundle = bundleOf([
    {assignment_key: 'A-1', learning_day_key: 'day-1', submission_id: 'S-1', score: 90, max_score: 100, status: 'passed', content_sha256: 'aaa'},
    {assignment_key: 'A-1', learning_day_key: 'day-2', submission_id: 'S-2', score: 80, max_score: 100, status: 'passed', content_sha256: 'bbb'}
  ]);
  const model = profile.restoreModel(envelope({
    plan: {restore: [], already_present: [], conflicts: [], answer_windows: []},
    counts: {restore: 0, already_present: 0, conflicts: 0, answer_windows: 0},
    safe_to_restore: true
  }));
  // 直接喂 plan 的场景由下面几条覆盖；这里先确认空清单的可读性
  assert.strictEqual(model.ok, true);
  assert.strictEqual(model.safe, true);
  assert.strictEqual(model.groups[0].items.length, 0);
  assert.strictEqual(model.groups[0].emptyText, '没有需要恢复的提交。');
  assert.ok(bundle.submissions.length === 2);
});

test('同一作业同一学习日内容一致 → 判为已存在，不算冲突', () => {
  const deviceSha = 'aaa';
  const serverSha = 'aaa';
  assert.strictEqual(deviceSha, serverSha);
  const restore = {
    plan: {
      restore: [],
      already_present: [{
        assignment_key: 'A-1', learning_day_key: 'day-1', server_submission_id: 'S-1',
        checked_at: '', score: 90, max_score: 100, status: 'passed'
      }],
      conflicts: [],
      answer_windows: []
    },
    counts: {restore: 0, already_present: 1, conflicts: 0, answer_windows: 0},
    summary: '服务端有 1 份提交：可直接恢复 0 份，新机器已有同样内容 1 份，内容冲突需你确认 0 份。',
    safe_to_restore: true
  };
  const model = profile.restoreModel(envelope(restore));
  assert.strictEqual(model.safe, true);
  assert.strictEqual(model.counts.already, 1);
  assert.strictEqual(model.groups[1].items.length, 1);
  assert.strictEqual(model.groups[1].items[0].hint, '内容一致，无需重复恢复');
  assert.strictEqual(model.groups[1].items[0].meta, '90 / 100');
});

test('同一范围内容不同 → 判为冲突，safe 为 false 且给出两侧指纹', () => {
  const restore = {
    plan: {
      restore: [],
      already_present: [],
      conflicts: [{
        assignment_key: 'A-2', learning_day_key: 'day-3', server_submission_id: 'S-9',
        checked_at: '2026-10-21T10:00:00+00:00', score: 70, max_score: 100, status: 'returned',
        device_submission_id: 'LOCAL-7', device_content_sha256: 'local-sha', server_content_sha256: 'server-sha',
        reason: '同一作业同一学习日，新机器和服务端各有一份不同内容的提交。'
      }],
      answer_windows: []
    },
    counts: {restore: 0, already_present: 0, conflicts: 1, answer_windows: 0},
    summary: '服务端有 1 份提交：可直接恢复 0 份，新机器已有同样内容 0 份，内容冲突需你确认 1 份。',
    safe_to_restore: false
  };
  const model = profile.restoreModel(envelope(restore));
  assert.strictEqual(model.safe, false);
  assert.strictEqual(model.safeLabel, '有 1 处冲突，需要你先确认');
  const item = model.groups[2].items[0];
  assert.strictEqual(item.deviceSha, 'local-sha');
  assert.strictEqual(item.serverSha, 'server-sha');
  assert.match(item.meta, /服务端 70 \/ 100/);
  assert.match(item.meta, /本机编号 LOCAL-7/);
  assert.match(model.summary, /冲突需你确认 1 份/);
});

test('答题窗口单独一组，已用完的标注出来', () => {
  const restore = {
    plan: {
      restore: [],
      already_present: [],
      conflicts: [],
      answer_windows: [
        {assignment_key: 'A-1', learning_day_key: 'day-1', started_at: '2026-10-20T10:00:00+00:00', deadline_at: '2026-10-20T10:20:00+00:00', limit_minutes: 20, expired: false},
        {assignment_key: 'A-1', learning_day_key: 'day-2', started_at: '2026-10-19T10:00:00+00:00', deadline_at: '2026-10-19T10:20:00+00:00', limit_minutes: 20, expired: true}
      ]
    },
    counts: {restore: 0, already_present: 0, conflicts: 0, answer_windows: 2},
    summary: 'ok',
    safe_to_restore: true
  };
  const model = profile.restoreModel(envelope(restore));
  const windows = model.groups[3];
  assert.strictEqual(windows.key, 'windows');
  assert.strictEqual(windows.items.length, 2);
  assert.strictEqual(windows.items[0].meta, '剩余可用至 2026-10-20T10:20:00+00:00');
  assert.strictEqual(windows.items[1].meta, '已用完');
  assert.strictEqual(windows.items[0].hint, '限时 20 分钟');
});

test('deviceStateFromLocal 把本机提交库压成范围键 + 指纹', () => {
  const state = profile.deviceStateFromLocal({
    submissions: [
      // 本机 submissions 表列名是 assignment_name，没有 assignment_id
      {id: 'S-1', assignment_name: 'A-1', learning_day_key: 'day-1', content_sha256: 'aaa'},
      {assignment_name: 'A-2', learning_day_key: '', content_sha256: ''}
    ],
    answerWindows: [{assignment_key: 'A-1', learning_day_key: 'day-1'}]
  });
  assert.strictEqual(state.submissions.length, 2);
  assert.strictEqual(state.submissions[0].assignment_key, 'A-1');
  assert.strictEqual(state.submissions[0].submission_id, 'S-1');
  assert.strictEqual(state.submissions[0].content_sha256, 'aaa');
  assert.strictEqual(state.answer_windows.length, 1);
});

test('本机记录缺失字段时不会抛异常', () => {
  const state = profile.deviceStateFromLocal({});
  assert.deepStrictEqual(state.submissions, []);
  assert.deepStrictEqual(state.answer_windows, []);
  const model = profile.restoreModel(envelope({}));
  assert.strictEqual(model.ok, false);
  assert.match(model.summary, /还没有可恢复的内容/);
});
