/* v0.9.9 结果合并测试（node --test）
 *
 * 真实反馈（CvBN 2026-10-28）：第一个任务的评分消失了。
 *
 * 根因：同一天先交任务一、再交任务二，两行本地记录的 assignment_name 一样，
 * 云端只回了一条。旧合并逻辑「提交号匹配不上就按作业名匹配」，于是两条本地记录
 * 都套上了同一条云端记录 —— 后交那份失败，先交那份的「通过 + 评分」就被显示成
 * 失败/待确认。
 *
 * 现在的口径：提交号命中才合并；作业名只在本地唯一时作退路；匹配不到保持原样。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const legacy = path.resolve(__dirname, '..', '..', 'source', 'debug');
const PROBE = path.join(fs.existsSync(legacy) ? legacy : path.resolve(__dirname, '..', '..', '..', '03_前端'), 'web_ui_probe');
const review = require(path.join(PROBE, 'core', 'review.js'));

function localRow(overrides) {
  return Object.assign(
    {
      id: 'local-1',
      submission_id: 'sub-1',
      assignment_name: 'V11 自由安排',
      check_status: 'passed',
      passed: true,
      score: 92,
      cloud_status: 'received',
    },
    overrides || {}
  );
}

test('同一天两行同名作业：只有提交号命中的那行合并', () => {
  const first = localRow({id: 'local-1', submission_id: 'sub-1', score: 92});
  const second = localRow({id: 'local-2', submission_id: 'sub-2', score: null, check_status: 'failed', passed: false});

  const merged = review.mergeResults([first, second], [
    {submission_id: 'sub-2', status: 'cloud_submit_failed', teacher_status: 'returned'},
  ]);

  assert.equal(merged[0].cloud_status, 'received', '先交那行不能被后交的状态覆盖');
  assert.equal(merged[0].score, 92, '先交那行的评分必须还在');
  assert.equal(merged[1].cloud_status, 'cloud_submit_failed');
  assert.equal(merged[1].teacher_status, 'returned');
});

test('本地两行同名、云端一条且提交号都对不上：两条都不合并', () => {
  const first = localRow({submission_id: 'sub-1', score: 92});
  const second = localRow({submission_id: 'sub-2', score: 60});

  const merged = review.mergeResults([first, second], [
    {submission_id: 'sub-unknown', status: 'cloud_submit_failed'},
  ]);

  assert.equal(merged[0].cloud_status, 'received');
  assert.equal(merged[1].cloud_status, 'received');
  assert.equal(merged[0].teacher_status, undefined);
});

test('只有一行时仍可按作业名合并（兼容老记录没有提交号）', () => {
  const only = localRow({submission_id: '', id: 'local-only', cloud_status: ''});

  const merged = review.mergeResults([only], [
    {assignment_name: 'V11 自由安排', status: 'received', teacher_score: 85, final_score: 88},
  ]);

  assert.equal(merged[0].cloud_status, 'received');
  assert.equal(merged[0].teacher_score, 85);
  assert.equal(merged[0].final_score, 88);
});

test('教师分只跟被评的那个版本走，不回流到别行', () => {
  const graded = localRow({submission_id: 'sub-old', score: 70});
  const fresh = localRow({submission_id: 'sub-new', score: 95});

  const merged = review.mergeResults([graded, fresh], [
    {submission_id: 'sub-new', teacher_score: 80, final_score: 80},
  ]);

  assert.equal(merged[0].teacher_score, undefined, '旧版本不能继承新版本的教师分');
  assert.equal(merged[1].teacher_score, 80);
});

test('脏输入不抛异常', () => {
  assert.deepEqual(review.mergeResults(null, null), []);
  assert.deepEqual(review.mergeResults([], [{submission_id: 'x'}]), []);
  assert.equal(review.mergeResults([null], [{}]).length, 1);
});
