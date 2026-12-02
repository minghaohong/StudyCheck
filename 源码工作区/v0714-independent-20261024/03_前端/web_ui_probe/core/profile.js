/* StudyCheck v0.7.0 · 学习档案与换机恢复（纯逻辑层）
 *
 * 这一层不碰 DOM，只把服务端返回的档案 / 恢复清单转成前端好渲染的结构，
 * 所以可以直接用 node --test 断言。UI 层（p1.js）只负责显示和收集文件。
 */
(function (global) {
  'use strict';

  var VERSION = 1;
  var MAX_PREVIEW = 8;

  function asArray(value) {
    return Array.isArray(value) ? value : [];
  }

  function text(value) {
    return value === undefined || value === null ? '' : String(value);
  }

  function scoreText(item) {
    var score = item && item.score;
    var max = item && item.max_score;
    if (score === undefined || score === null || score === '') return '未评分';
    if (max === undefined || max === null || max === '') return text(score);
    return text(score) + ' / ' + text(max);
  }

  /* 兼容两种输入：直接喂档案对象，或喂 {ok, data} 信封 */
  function unwrap(payload) {
    if (!payload || typeof payload !== 'object') return {};
    if (payload.data && typeof payload.data === 'object') return payload.data;
    return payload;
  }

  /* 档案摘要：学生一眼看懂"服务端存了我什么" */
  function exportModel(payload) {
    var profile = unwrap(payload);
    var counts = profile.counts || {};
    var learning = profile.learning_summary || {};
    var identity = profile.identity || {};
    return {
      ok: !!(identity.student_id || identity.student_name),
      identity: {
        studentId: text(identity.student_id),
        school: text(identity.school_name),
        name: text(identity.student_name),
        exportedAt: text(identity.exported_at)
      },
      cards: [
        { key: 'submissions', label: '云端提交', value: counts.submissions || 0, unit: '份', hint: '已上传并被服务器接收的作业' },
        { key: 'windows', label: '答题窗口', value: counts.answer_windows || 0, unit: '个', hint: '含已用完的时间，换机后不会重置' },
        { key: 'grades', label: '教师评分', value: counts.grades || 0, unit: '条', hint: '老师给过的分数与评语' },
        { key: 'redos', label: '补做记录', value: counts.redos || 0, unit: '条', hint: '老师退回后你用掉的补做次数' },
        { key: 'notices', label: '老师通知', value: counts.notifications || 0, unit: '条', hint: '老师发给你的提醒' },
        { key: 'learning', label: '累计学习', value: learning.accumulated_minutes || 0, unit: '分钟', hint: '共 ' + (learning.session_count || 0) + ' 个学习时段' }
      ],
      schemaVersion: profile.schema_version || VERSION
    };
  }

  /* 恢复清单：可恢复 / 已存在 / 有冲突 三组，冲突要学生自己拍板 */
  function restoreModel(payload) {
    var restore = unwrap(payload);
    var plan = restore.plan || {};
    var conflicts = asArray(plan.conflicts);
    var safe = restore.safe_to_restore !== false && conflicts.length === 0;
    return {
      ok: !!restore.counts,
      summary: text(restore.summary) || '还没有可恢复的内容。',
      safe: safe,
      safeLabel: safe ? '可以安全恢复' : '有 ' + conflicts.length + ' 处冲突，需要你先确认',
      counts: {
        restore: (restore.counts || {}).restore || 0,
        already: (restore.counts || {}).already_present || 0,
        conflicts: (restore.counts || {}).conflicts || 0,
        windows: (restore.counts || {}).answer_windows || 0
      },
      groups: [
        {
          key: 'restore',
          tone: 'good',
          title: '可以直接恢复',
          emptyText: '没有需要恢复的提交。',
          items: asArray(plan.restore).map(function (item) {
            return {
              title: (item.assignment_key || '未命名作业') + (item.learning_day_key ? ' · ' + item.learning_day_key : ''),
              meta: scoreText(item) + ' · ' + text(item.status),
              hint: '服务器提交编号 ' + text(item.server_submission_id)
            };
          })
        },
        {
          key: 'already',
          tone: 'muted',
          title: '这台机器上已经有了',
          emptyText: '新机器还没有任何提交记录。',
          items: asArray(plan.already_present).map(function (item) {
            return {
              title: (item.assignment_key || '未命名作业') + (item.learning_day_key ? ' · ' + item.learning_day_key : ''),
              meta: scoreText(item),
              hint: '内容一致，无需重复恢复'
            };
          })
        },
        {
          key: 'conflicts',
          tone: 'warn',
          title: '内容冲突，需要你确认',
          emptyText: '没有冲突。',
          items: conflicts.map(function (item) {
            return {
              title: (item.assignment_key || '未命名作业') + (item.learning_day_key ? ' · ' + item.learning_day_key : ''),
              meta: '服务端 ' + scoreText(item) + ' · 本机编号 ' + text(item.device_submission_id),
              hint: text(item.reason),
              serverSha: text(item.server_content_sha256),
              deviceSha: text(item.device_content_sha256)
            };
          })
        },
        {
          key: 'windows',
          tone: 'info',
          title: '会一起恢复的答题窗口',
          emptyText: '没有需要恢复的答题窗口。',
          items: asArray(plan.answer_windows).map(function (item) {
            return {
              title: (item.assignment_key || '未命名作业') + (item.learning_day_key ? ' · ' + item.learning_day_key : ''),
              meta: item.expired ? '已用完' : '剩余可用至 ' + text(item.deadline_at),
              hint: '限时 ' + text(item.limit_minutes) + ' 分钟'
            };
          })
        }
      ]
    };
  }

  /* 把本地提交库压成服务端能对比的精简结构 */
  function deviceStateFromLocal(local) {
    local = local || {};
    var submissions = asArray(local.submissions).map(function (item) {
      return {
        assignment_key: text(item.assignment_key || item.assignment_name),
        learning_day_key: text(item.learning_day_key),
        submission_id: text(item.id || item.submission_id),
        content_sha256: text(item.content_sha256)
      };
    });
    var windows = asArray(local.answerWindows).map(function (item) {
      return {
        assignment_key: text(item.assignment_key),
        learning_day_key: text(item.learning_day_key)
      };
    });
    return { submissions: submissions, answer_windows: windows };
  }

  /* 档案文件下载名，带学生名与日期，避免一堆 profile.json 分不清 */
  function exportFilename(model) {
    var identity = model.identity || {};
    var name = identity.name || identity.studentId || 'student';
    var stamp = new Date().toISOString().slice(0, 10);
    return 'StudyCheck-学习档案-' + name + '-' + stamp + '.json';
  }

  var api = {
    VERSION: VERSION,
    exportModel: exportModel,
    restoreModel: restoreModel,
    deviceStateFromLocal: deviceStateFromLocal,
    exportFilename: exportFilename,
    scoreText: scoreText
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  var registry = global.StudyCheckCore || (global.StudyCheckCore = {});
  registry.profile = api;
  global.StudyCheckProfile = api;
})(typeof window !== 'undefined' ? window : globalThis);
