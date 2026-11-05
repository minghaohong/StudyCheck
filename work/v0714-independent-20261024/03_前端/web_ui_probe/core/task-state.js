/* StudyCheck core · 任务状态机（v0.6.0）
 *
 * 目标：所有页面共用同一套状态来源，避免“学习中心说完成、提交页说未完成”。
 * 状态优先级按“越靠近当前动作越优先”排列，第一个命中的即为展示状态。
 *
 * 同时兼容浏览器（window.StudyCheckCore）与 Node（module.exports），便于单元测试。
 */
(function (global) {
  'use strict';

  var STATES = [
    {code: 'teacher_scored', label: '教师已评分', tone: 'done'},
    {code: 'returned', label: '退回修改', tone: 'warn'},
    {code: 'submitted', label: '已提交', tone: 'done'},
    {code: 'submitting', label: '提交中', tone: 'busy'},
    {code: 'ready', label: '可提交', tone: 'ok'},
    {code: 'check_failed', label: '自查未达标', tone: 'warn'},
    {code: 'to_check', label: '待自查', tone: 'todo'},
    {code: 'to_answer', label: '待作答', tone: 'todo'},
    {code: 'learning', label: '学习中', tone: 'busy'},
    {code: 'to_learn', label: '待学习', tone: 'todo'},
    {code: 'expired', label: '已超时', tone: 'danger'},
    {code: 'locked', label: '未开放', tone: 'muted'}
  ];

  var BY_CODE = {};
  STATES.forEach(function (item) { BY_CODE[item.code] = item; });

  function labelOf(code) {
    return (BY_CODE[code] || {}).label || '待学习';
  }

  /**
   * 根据一份统一输入推导状态。
   * input: {
   *   locked, expired, submitted, submitting,
   *   teacherScored, returned,
   *   selfChecked, selfCheckPassed,
   *   started, ready
   * }
   */
  function derive(input) {
    var data = input || {};
    var code;
    if (data.teacherScored) code = 'teacher_scored';
    else if (data.returned) code = 'returned';
    else if (data.submitted) code = 'submitted';
    else if (data.submitting) code = 'submitting';
    else if (data.expired) code = 'expired';
    else if (data.ready) code = 'ready';
    else if (data.selfChecked && !data.selfCheckPassed) code = 'check_failed';
    else if (data.selfChecked) code = 'ready';
    else if (data.selfCheckRunning) code = 'to_check';
    else if (data.started) code = 'to_answer';
    else if (data.learning) code = 'learning';
    else if (data.locked) code = 'locked';
    else code = 'to_learn';
    return {code: code, label: labelOf(code), tone: (BY_CODE[code] || {}).tone || 'todo'};
  }

  /** 从诊断结果推导：直接按错误码落状态，避免缺少上下文时误判成“待学习”。 */
  function deriveFromDiagnosis(diagnosis, extra) {
    var data = extra || {};
    var payload = diagnosis && diagnosis.data ? diagnosis.data : (diagnosis || {});
    // 只有 block 级才算「卡住提交」。warn 级（例如 20 分钟作答时间用完）只是提示：
    // 答案不能再改，但已保存的内容照常可以提交，不能再把人挡在提交按钮外面。
    var blockers = (payload.blockers || []).filter(function (item) { return item.level === 'block'; });
    var codes = blockers.map(function (item) { return item.code; });
    function has(code) { return codes.indexOf(code) !== -1; }
    var code;
    if (data.teacherScored) code = 'teacher_scored';
    else if (has('TEACHER_RETURNED') || has('REDO_DEADLINE_PASSED')) code = 'returned';
    else if (has('ANSWER_WINDOW_EXPIRED')) code = 'expired';
    else if (blockers.length === 0) code = payload.submission ? 'submitted' : 'ready';
    else if (has('SELF_CHECK_BELOW_THRESHOLD') || has('MANUAL_REVIEW_REQUIRED') || has('TECH_ERROR')) code = 'check_failed';
    else if (has('SELF_CHECK_NOT_RUN')) code = 'to_check';
    else if (has('MIN_LEARNING_TIME_NOT_MET') || has('VIDEO_REQUIREMENT_NOT_MET')) code = 'learning';
    else if (has('ASSIGNMENT_NOT_OPEN') || has('ASSIGNMENT_CLOSED') || has('ASSIGNMENT_DEADLINE_PASSED')) code = 'locked';
    else code = 'to_answer';
    return {
      state: {code: code, label: labelOf(code), tone: (BY_CODE[code] || {}).tone || 'todo'},
      blockerCount: blockers.length,
      codes: codes,
      blockers: blockers
    };
  }

  /** 诊断列表转成一句“还差什么”，用于任务卡副标题。 */
  function summaryLine(blockers) {
    var list = (blockers || []).filter(function (item) { return item.level !== 'info'; });
    if (!list.length) return '全部条件已满足，可以提交。';
    if (list.length === 1) return list[0].title;
    return list[0].title + '，另有 ' + (list.length - 1) + ' 项待处理';
  }

  var api = {
    STATES: STATES,
    labelOf: labelOf,
    derive: derive,
    deriveFromDiagnosis: deriveFromDiagnosis,
    summaryLine: summaryLine
  };

  global.StudyCheckCore = global.StudyCheckCore || {};
  global.StudyCheckCore.taskState = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
