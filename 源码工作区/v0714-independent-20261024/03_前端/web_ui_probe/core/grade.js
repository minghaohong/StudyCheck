/* StudyCheck v0.6.0 · 成绩回流与提交队列的模型层
 *
 * 只做数据整形，不碰 DOM，方便用 node --test 直接覆盖：
 *   - gradeModel():   AI 分 / 教师分 / 权重 / 最终分 / 教师姓名 / 评语 / 更新时间
 *   - queueModel():   发件箱统计 + 每条提交的服务器回执编号
 */
(function (global) {
  'use strict';

  function num(value) {
    if (value === null || value === undefined || value === '') return null;
    var parsed = Number(value);
    return isFinite(parsed) ? parsed : null;
  }

  function text(value) {
    return value === null || value === undefined ? '' : String(value).trim();
  }

  function scoreText(value) {
    var parsed = num(value);
    return parsed === null ? '—' : (Math.round(parsed * 10) / 10) + ' 分';
  }

  function gradeModel(payload) {
    var empty = {
      ok: false,
      label: '暂无成绩',
      message: '',
      grid: [],
      teacherName: '',
      comment: '',
      updatedAt: '',
      receiptNo: '',
      decided: false,
      returned: false,
      finalScore: null
    };
    if (!payload || payload.ok === false) {
      empty.message = (payload && payload.error && payload.error.message) || '暂时拿不到成绩，请检查网络。';
      return empty;
    }
    var data = payload.data || {};
    var ai = data.ai || {};
    var teacher = data.teacher || {};
    var weights = data.weights || {};
    var aiPercent = num(ai.percent);
    var teacherScore = num(teacher.score);
    var finalScore = num(data.final_score);
    var aiWeight = num(weights.ai_percent);
    var teacherWeight = num(weights.teacher_percent);
    if (aiWeight === null) aiWeight = 40;
    if (teacherWeight === null) teacherWeight = 100 - aiWeight;
    var decided = teacher.decided === true;
    var returned = text(teacher.decision) === 'returned';

    var grid = [
      {label: 'AI 初评', value: scoreText(aiPercent), hint: text(ai.checked_at) ? '检查于 ' + text(ai.checked_at) : ''},
      {label: '教师评分', value: scoreText(teacherScore),
        hint: text(teacher.name) ? '评分教师：' + text(teacher.name) : ''},
      {label: '权重', value: Math.round(aiWeight) + ' / ' + Math.round(teacherWeight),
        hint: text(weights.explain) || ('AI 占 ' + Math.round(aiWeight) + '%，教师占 ' + Math.round(teacherWeight) + '%')},
      {label: '最终成绩', value: scoreText(finalScore),
        hint: data.final_score_source === 'computed' ? '按权重实时计算' : ''}
    ];

    return {
      ok: true,
      label: decided ? (returned ? '已退回' : '已评分') : '待评分',
      message: decided ? '' : '老师还没有评分，提交已在服务器保存。',
      grid: grid,
      teacherName: text(teacher.name),
      comment: text(teacher.comment),
      updatedAt: text(teacher.updated_at),
      receiptNo: text(data.receipt_no),
      decided: decided,
      returned: returned,
      finalScore: finalScore
    };
  }

  var STATE_LABELS = {
    queued: '排队待传',
    uploading: '正在上传',
    sent: '服务器已接收',
    failed: '等待重试',
    dead: '多次失败，需人工处理'
  };

  function queueModel(payload) {
    var empty = {ok: false, message: '', stats: [], items: [], pending: 0, sent: 0, dead: 0};
    if (!payload || payload.ok === false) {
      empty.message = (payload && payload.error && typeof payload.error === 'string')
        ? payload.error
        : ((payload && payload.error && payload.error.message) || '暂时读不到本地发件箱。');
      return empty;
    }
    var stats = payload.stats || {};
    var items = (payload.items || []).map(function (item) {
      var state = text(item.state);
      var retryable = item.retryable === true;
      return {
        submissionId: text(item.submission_id),
        assignmentName: text(item.assignment_name) || text(item.assignment_key) || '本次提交',
        state: state,
        stateLabel: text(item.state_label) || STATE_LABELS[state] || state,
        receiptNo: text(item.receipt_no),
        lastError: text(item.last_error),
        attemptCount: num(item.attempt_count) || 0,
        maxAttempts: num(item.max_attempts) || 5,
        nextAttemptAt: text(item.next_attempt_at),
        sentAt: text(item.sent_at),
        retryable: retryable,
        tone: state === 'dead' ? 'block' : (state === 'sent' ? 'info' : 'warn')
      };
    });
    return {
      ok: true,
      message: '',
      stats: [
        {label: '待传', value: num(stats.pending) || 0, tone: 'info'},
        {label: '正在上传', value: num(stats.uploading) || 0, tone: 'info'},
        {label: '已收妥', value: num(stats.sent) || 0, tone: 'ok'},
        {label: '需处理', value: num(stats.dead) || 0, tone: (num(stats.dead) || 0) > 0 ? 'warn' : 'info'}
      ],
      items: items,
      pending: num(stats.pending) || 0,
      sent: num(stats.sent) || 0,
      dead: num(stats.dead) || 0,
      autoFlushSeconds: num(payload.auto_flush_seconds) || 0
    };
  }

  var api = {gradeModel: gradeModel, queueModel: queueModel, scoreText: scoreText, STATE_LABELS: STATE_LABELS};

  global.StudyCheckGrade = api;
  var registry = global.StudyCheckCore || (global.StudyCheckCore = {});
  registry.grade = api;

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
