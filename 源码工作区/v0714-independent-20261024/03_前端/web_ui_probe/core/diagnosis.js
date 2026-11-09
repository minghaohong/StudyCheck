/* StudyCheck core · 诊断与追踪展示模型（v0.6.0）
 *
 * 服务端只回答“服务端知道的阻塞项”（视频、时长、计时窗口、自查分数、教师退回）。
 * 客户端还要补充“本机才知道的阻塞项”（必填题未写、附件缺失、图片未读取）。
 * 两边合并时必须按错误码去重，否则同一个问题会列两遍。
 */
(function (global) {
  'use strict';

  var ACTION_LABELS = {
    run_self_check: '去自查',
    revise_answer: '去修改答案',
    open_video: '去补视频',
    open_redo: '查看退回意见',
    contact_teacher: '联系老师',
    wait: '等开放',
    request_extension: '申请补时'
  };

  var LEVEL_ORDER = {block: 0, warn: 1, info: 2};

  function normalize(item) {
    var source = item || {};
    var fix = source.fix || {};
    return {
      code: source.code || 'UNKNOWN',
      level: source.level || 'block',
      title: source.title || source.code || '未知问题',
      detail: source.detail || '',
      action: fix.action || '',
      actionLabel: ACTION_LABELS[fix.action] || '',
      fix: fix
    };
  }

  function merge(serverBlockers, localBlockers) {
    var seen = {};
    var merged = [];
    (serverBlockers || []).concat(localBlockers || []).forEach(function (item) {
      var normalized = normalize(item);
      if (Object.prototype.hasOwnProperty.call(seen, normalized.code)) {
        // 同一错误码保留信息更完整的一条（服务端优先）。
        var index = seen[normalized.code];
        if (!merged[index].detail && normalized.detail) merged[index] = normalized;
        return;
      }
      seen[normalized.code] = merged.length;
      merged.push(normalized);
    });
    merged.sort(function (a, b) {
      return (LEVEL_ORDER[a.level] === undefined ? 9 : LEVEL_ORDER[a.level]) -
             (LEVEL_ORDER[b.level] === undefined ? 9 : LEVEL_ORDER[b.level]);
    });
    return merged;
  }

  function renderModel(payload) {
    var data = payload && payload.data ? payload.data : (payload || {});
    var blockers = merge(data.blockers || [], data.local_blockers || []);
    // 只有 block 级才真正卡住提交；warn（例如「20 分钟作答时间已用完」）只提示，
    // 已保存的内容照常可以提交。以前这里用 level !== 'info'，等于把 warn 也当阻塞。
    // warn 项从 blockers 里挑出来单独展示：既不拦提交，也不至于连提示都看不到。
    var warnings = merge(
      (data.warnings || []).concat(blockers.filter(function (item) { return item.level === 'warn'; })),
      []
    ).filter(function (item) { return item.level === 'info' || item.level === 'warn'; });
    var blocking = blockers.filter(function (item) { return item.level === 'block'; });
    var canSubmit = blocking.length === 0 && data.can_submit !== false;
    var headline;
    if (canSubmit) headline = '全部条件已满足，可以提交。';
    else if (blocking.length === 1) headline = blocking[0].title;
    else headline = blocking[0].title + '，另有 ' + (blocking.length - 1) + ' 项待处理';
    return {
      canSubmit: canSubmit,
      headline: headline,
      items: blockers,
      warnings: warnings,
      blockingCount: blocking.length,
      window: data.answer_window || null,
      videos: data.videos || null,
      selfCheck: data.self_check || null,
      teacher: data.teacher || null
    };
  }

  function formatDuration(seconds) {
    var value = Math.max(0, Math.round(Number(seconds) || 0));
    var minutes = Math.floor(value / 60);
    var rest = value % 60;
    if (minutes >= 60) {
      var hours = Math.floor(minutes / 60);
      return hours + ' 小时 ' + (minutes % 60) + ' 分';
    }
    return minutes + ' 分 ' + (rest < 10 ? '0' + rest : rest) + ' 秒';
  }

  /** 提交追踪：把步骤数组转成可直接渲染的进度条模型。 */
  function trackingModel(payload) {
    var data = payload && payload.data ? payload.data : (payload || {});
    var steps = (data.steps || []).map(function (step) {
      return {
        key: step.key,
        label: step.label,
        state: step.state || 'pending',
        at: step.at || '',
        note: step.note || '',
        tone: step.state === 'done' ? 'done' : step.state === 'current' ? 'current' : 'pending'
      };
    });
    var current = steps.filter(function (step) { return step.state === 'current'; })[0] ||
                  steps.filter(function (step) { return step.state === 'pending'; })[0] || null;
    return {
      steps: steps,
      current: current,
      finalScore: data.final_score === undefined ? null : data.final_score,
      settled: Boolean(data.settled),
      headline: data.settled ? '已出最终成绩' : (current ? current.label : '等待服务器回执')
    };
  }

  var api = {
    ACTION_LABELS: ACTION_LABELS,
    normalize: normalize,
    merge: merge,
    renderModel: renderModel,
    trackingModel: trackingModel,
    formatDuration: formatDuration
  };

  global.StudyCheckCore = global.StudyCheckCore || {};
  global.StudyCheckCore.diagnosis = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
