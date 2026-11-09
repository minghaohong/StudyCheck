/* StudyCheck v0.7.1 · 学习复盘（纯逻辑层）
 *
 * 四个只读接口各对应一个 model 函数：错题本 / 薄弱点 / 学习日历 / 成绩趋势。
 * 这一层不碰 DOM，也不发请求，只把服务端信封整成前端好渲染的结构，
 * 所以可以直接用 node --test 断言。UI 层（p2.js）只负责显示。
 *
 * 服务端（source/cloud_services/receiver/review_hub.py）在数据库没就绪时
 * 不会报 500，而是回空数组加一条 data_error，因此这里所有的 model 都必须
 * 容忍字段缺失、数组里混 null、时间是空串这些情况。
 */
(function (global) {
  'use strict';

  var VERSION = 1;
  var WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日'];
  var DEFAULT_WINDOW_DAYS = 14;
  var SEVERITY_LABELS = {high: '高频错误', medium: '需要注意', low: '轻微问题'};

  function asArray(value) {
    return Array.isArray(value) ? value : [];
  }

  function text(value) {
    return value === undefined || value === null ? '' : String(value).trim();
  }

  function num(value) {
    if (value === null || value === undefined || value === '') return null;
    var parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function int(value, fallback) {
    var parsed = num(value);
    return parsed === null ? fallback : Math.round(parsed);
  }

  /* 兼容两种输入：直接喂 data 对象，或喂 {ok, data} 信封 */
  function unwrap(payload) {
    if (!payload || typeof payload !== 'object') return {};
    if (payload.data && typeof payload.data === 'object') return payload.data;
    return payload;
  }

  function errorText(payload) {
    if (!payload || typeof payload !== 'object') return '暂时拿不到复盘数据，请检查网络后重试。';
    if (typeof payload.error === 'string' && payload.error) return payload.error;
    var error = payload.error;
    if (error && typeof error === 'object') return text(error.message) || text(error.code);
    return '';
  }

  /* 信封失败（或压根没数据）时统一给一句人话，UI 直接显示 */
  function failure(payload) {
    if (!payload || typeof payload !== 'object') return '暂时拿不到复盘数据，请检查网络后重试。';
    if (payload.ok === false) return errorText(payload) || '暂时拿不到复盘数据，请检查网络后重试。';
    return '';
  }

  function isOk(payload) {
    return !!payload && typeof payload === 'object' && payload.ok !== false && !!payload.data;
  }

  function dataError(payload) {
    var data = unwrap(payload);
    return text(data.data_error);
  }

  function round1(value) {
    return Math.round(value * 10) / 10;
  }

  /* 90 → 「1 小时 30 分」，0 / 脏值 → 「未学习」 */
  function formatMinutes(minutes) {
    var value = num(minutes);
    if (value === null || value <= 0) return '未学习';
    var whole = Math.round(value);
    if (whole <= 0) return '不到 1 分钟';
    if (whole < 60) return whole + ' 分钟';
    var hours = Math.floor(whole / 60);
    var rest = whole % 60;
    return rest ? hours + ' 小时 ' + rest + ' 分' : hours + ' 小时';
  }

  function percentText(value) {
    var parsed = num(value);
    return parsed === null ? '—' : round1(parsed) + '%';
  }

  /* --------------------------------------------------------------------- */
  /* 1. 错题本                                                              */
  /* --------------------------------------------------------------------- */

  /* 三个分组的顺序、配色与标题由这里定死，前端只按顺序渲染 */
  var WRONG_GROUPS = [
    {key: 'high', tone: 'warn', title: '高频重复', severity: 'high'},
    {key: 'medium', tone: 'info', title: '需要注意', severity: 'medium'},
    {key: 'low', tone: 'muted', title: '轻微问题', severity: 'low'}
  ];

  function bucketOf(severity) {
    var key = text(severity).toLowerCase();
    if (key === 'high') return 'high';
    if (key === 'medium') return 'medium';
    return 'low';
  }

  function wrongItem(item, index) {
    item = item && typeof item === 'object' ? item : {};
    var topic = text(item.topic);
    var message = text(item.message);
    var severity = bucketOf(item.severity);
    var appearances = int(item.appearances, 1);
    var date = text(item.date);
    var assignment = text(item.assignment_name) || '未命名作业';
    var meta = assignment + (date ? ' · ' + date : '');
    if (appearances > 1) meta += ' · 已出现 ' + appearances + ' 次';
    return {
      id: text(item.id) || 'item-' + index,
      title: message || topic || text(item.location) || '未命名问题',
      meta: meta,
      hint: text(item.suggestion) || text(item.location),
      severity: severity,
      severityLabel: text(item.severity_label) || SEVERITY_LABELS[severity] || '',
      appearances: appearances,
      date: date,
      topic: topic || message
    };
  }

  function wrongBookModel(payload) {
    var data = unwrap(payload);
    var items = asArray(data.items).filter(function (entry) {
      return entry && typeof entry === 'object';
    }).map(wrongItem);

    var groups = WRONG_GROUPS.map(function (group) {
      return {
        key: group.key,
        tone: group.tone,
        title: group.title,
        items: items.filter(function (entry) { return entry.severity === group.key; })
      };
    });

    /* 服务端 counts 是「全量」口径（含未下发的），没有就按已下发的条目现算 */
    var rawCounts = data.counts && typeof data.counts === 'object' ? data.counts : {};
    var topics = {};
    var assignments = {};
    items.forEach(function (entry) {
      if (entry.topic) topics[entry.topic] = true;
      if (entry.meta) assignments[entry.meta.split(' · ')[0]] = true;
    });
    var counts = {
      items: int(rawCounts.items, items.length) || 0,
      topics: int(rawCounts.topics, Object.keys(topics).length) || 0,
      assignments: int(rawCounts.assignments, Object.keys(assignments).length) || 0,
      repeat: int(rawCounts.repeat, items.filter(function (entry) { return entry.appearances > 1; }).length) || 0
    };

    return {
      ok: isOk(payload),
      error: failure(payload),
      dataError: dataError(payload),
      counts: counts,
      groups: groups
    };
  }

  /* --------------------------------------------------------------------- */
  /* 2. 薄弱点                                                              */
  /* --------------------------------------------------------------------- */

  var TREND_TONES = {improving: 'good', worsening: 'warn', steady: 'muted'};

  function weakTopic(entry, windowDays) {
    entry = entry && typeof entry === 'object' ? entry : {};
    var count = int(entry.count, 0) || 0;
    var trend = text(entry.trend).toLowerCase();
    if (trend !== 'improving' && trend !== 'worsening') trend = 'steady';
    var recent = int(entry.recent_count, 0) || 0;
    var earlier = int(entry.earlier_count, 0) || 0;
    var severity = bucketOf(entry.severity);
    var names = asArray(entry.assignments).map(text).filter(Boolean);
    var assignmentCount = int(entry.assignment_count, names.length) || 0;
    var assignmentsText = names.length
      ? names.slice(0, 3).join('、') + (assignmentCount > 3 ? ' 等 ' + assignmentCount + ' 份' : '')
      : (assignmentCount ? '涉及 ' + assignmentCount + ' 份作业' : '');
    return {
      topic: text(entry.topic) || '未命名问题',
      countLabel: '出现 ' + count + ' 次',
      trend: trend,
      trendLabel: text(entry.trend_label) || {improving: '最近好转了', worsening: '最近更频繁了', steady: '没有明显变化'}[trend],
      tone: TREND_TONES[trend],
      hint: '最近 ' + windowDays + ' 天 ' + recent + ' 次 / 之前 ' + earlier + ' 次',
      assignmentsText: assignmentsText,
      severityLabel: text(entry.severity_label) || SEVERITY_LABELS[severity] || ''
    };
  }

  function weakPointModel(payload) {
    var data = unwrap(payload);
    var rawSummary = data.summary && typeof data.summary === 'object' ? data.summary : {};
    var windowDays = int(rawSummary.window_days, DEFAULT_WINDOW_DAYS);
    if (!windowDays || windowDays < 1) windowDays = DEFAULT_WINDOW_DAYS;
    var topics = asArray(data.topics).filter(function (entry) {
      return entry && typeof entry === 'object';
    }).map(function (entry) {
      return weakTopic(entry, windowDays);
    });
    var improving = topics.filter(function (entry) { return entry.trend === 'improving'; }).length;
    var worsening = topics.filter(function (entry) { return entry.trend === 'worsening'; }).length;
    return {
      ok: isOk(payload),
      error: failure(payload),
      dataError: dataError(payload),
      summary: {
        topics: int(rawSummary.topics, topics.length) || 0,
        improving: int(rawSummary.improving, improving) || 0,
        worsening: int(rawSummary.worsening, worsening) || 0,
        steady: int(rawSummary.steady, topics.length - improving - worsening) || 0,
        windowDays: windowDays,
        referenceDate: text(rawSummary.reference_date)
      },
      topics: topics,
      empty: topics.length === 0
    };
  }

  /* --------------------------------------------------------------------- */
  /* 3. 学习日历                                                            */
  /* --------------------------------------------------------------------- */

  function monthLabelOf(month) {
    var matched = /^(\d{4})-(\d{2})$/.exec(month);
    if (!matched) return month;
    return Number(matched[1]) + ' 年 ' + Number(matched[2]) + ' 月';
  }

  /* 服务端 weekday 已经是 0=周一…6=周日，直接用；只有缺字段时才自己算 */
  function leadingOf(month, days) {
    for (var i = 0; i < days.length; i += 1) {
      var entry = days[i];
      if (entry && typeof entry === 'object' && int(entry.day, 0) === 1) {
        var weekday = int(entry.weekday, -1);
        if (weekday !== null && weekday >= 0 && weekday <= 6) return weekday;
        break;
      }
    }
    var matched = /^(\d{4})-(\d{2})$/.exec(month);
    if (!matched) return 0;
    var first = new Date(Date.UTC(Number(matched[1]), Number(matched[2]) - 1, 1));
    return (first.getUTCDay() + 6) % 7;
  }

  function calendarCell(entry) {
    entry = entry && typeof entry === 'object' ? entry : {};
    var minutes = num(entry.minutes);
    var submissions = int(entry.submissions, 0) || 0;
    var level = int(entry.level, 0) || 0;
    if (level < 0) level = 0;
    if (level > 4) level = 4;
    var active = entry.active === true || submissions > 0 || (minutes !== null && minutes > 0);
    return {
      date: text(entry.date),
      day: int(entry.day, 0) || 0,
      level: level,
      minutes: minutes === null ? 0 : round1(minutes),
      submissions: submissions,
      avgScore: num(entry.avg_score),
      active: active,
      hint: active
        ? formatMinutes(minutes) + ' · ' + submissions + ' 次提交'
        : '这一天还没有学习记录'
    };
  }

  function calendarModel(payload) {
    var data = unwrap(payload);
    var rawDays = asArray(data.days).filter(function (entry) {
      return entry && typeof entry === 'object';
    });
    var cells = rawDays.map(calendarCell);
    var month = text(data.month);
    if (!month && cells.length && cells[0].date) month = cells[0].date.slice(0, 7);
    var rawSummary = data.summary && typeof data.summary === 'object' ? data.summary : {};
    var streak = data.streak && typeof data.streak === 'object' ? data.streak : {};
    var activeDays = cells.filter(function (entry) { return entry.active; });
    var totalMinutes = 0;
    var totalSubmissions = 0;
    var passed = 0;
    rawDays.forEach(function (entry) { passed += int(entry.passed, 0) || 0; });
    var scoreSum = 0;
    var scoreCount = 0;
    cells.forEach(function (entry) {
      totalMinutes += entry.minutes;
      totalSubmissions += entry.submissions;
      if (entry.avgScore !== null) {
        scoreSum += entry.avgScore;
        scoreCount += 1;
      }
    });
    return {
      ok: isOk(payload),
      error: failure(payload),
      dataError: dataError(payload),
      month: month,
      monthLabel: monthLabelOf(month) || '本月',
      weekdays: WEEKDAYS.slice(),
      leading: leadingOf(month, rawDays),
      cells: cells,
      summary: {
        activeDays: int(rawSummary.active_days, activeDays.length) || 0,
        totalMinutes: int(rawSummary.total_minutes, totalMinutes) || 0,
        totalSubmissions: int(rawSummary.total_submissions, totalSubmissions) || 0,
        passed: int(rawSummary.passed, passed) || 0,
        avgScore: num(rawSummary.avg_score) !== null
          ? round1(num(rawSummary.avg_score))
          : (scoreCount ? round1(scoreSum / scoreCount) : null),
        streakCurrent: int(streak.current, 0) || 0,
        streakLongest: int(streak.longest, 0) || 0
      }
    };
  }

  /* --------------------------------------------------------------------- */
  /* 4. 成绩趋势                                                            */
  /* --------------------------------------------------------------------- */

  /* viewBox 固定 0 0 100 40：percent 0–100 直接对应高度，纵向反向 */
  var CHART_WIDTH = 100;
  var CHART_HEIGHT = 40;

  function pointTone(percent) {
    if (percent >= 85) return 'good';
    if (percent >= 60) return 'info';
    return 'warn';
  }

  function trendPoint(entry, index) {
    entry = entry && typeof entry === 'object' ? entry : {};
    var percent = num(entry.percent);
    if (percent === null) percent = num(entry.ai_percent);
    if (percent === null) percent = 0;
    if (percent < 0) percent = 0;
    if (percent > 100) percent = 100;
    var date = text(entry.date);
    return {
      date: date,
      label: date ? date.slice(5) : '第 ' + (index + 1) + ' 次',
      percent: round1(percent),
      teacherPercent: num(entry.teacher_percent),
      finalPercent: num(entry.final_percent),
      tone: pointTone(percent)
    };
  }

  function polylineOf(points) {
    if (!points || points.length < 2) return '';
    var step = CHART_WIDTH / (points.length - 1);
    return points.map(function (entry, index) {
      var x = Math.round(index * step * 10) / 10;
      var y = CHART_HEIGHT - entry.percent * (CHART_HEIGHT / 100);
      if (y < 0) y = 0;
      if (y > CHART_HEIGHT) y = CHART_HEIGHT;
      return x.toFixed(1) + ',' + y.toFixed(1);
    }).join(' ');
  }

  function averageOf(values) {
    var usable = values.filter(function (value) { return num(value) !== null; });
    if (!usable.length) return null;
    var sum = 0;
    usable.forEach(function (value) { sum += Number(value); });
    return round1(sum / usable.length);
  }

  var TREND_LABELS = {up: '比第一次提交有进步', down: '比第一次提交退步了', flat: '整体持平', unknown: '暂无数据'};

  function scoreTrendModel(payload) {
    var data = unwrap(payload);
    var points = asArray(data.points).filter(function (entry) {
      return entry && typeof entry === 'object';
    }).map(function (entry, index) {
      return trendPoint(entry, index);
    });
    var rawSummary = data.summary && typeof data.summary === 'object' ? data.summary : {};
    var percents = points.map(function (entry) { return entry.percent; });
    var first = percents.length ? percents[0] : null;
    var last = percents.length ? percents[percents.length - 1] : null;
    var rawDelta = num(rawSummary.delta);
    var delta = rawDelta !== null ? round1(rawDelta) : (first !== null && last !== null ? round1(last - first) : null);
    var trend = text(rawSummary.trend).toLowerCase();
    if (trend !== 'up' && trend !== 'down' && trend !== 'flat') {
      if (delta === null) trend = 'unknown';
      else if (delta >= 5) trend = 'up';
      else if (delta <= -5) trend = 'down';
      else trend = 'flat';
    }
    var passRate = percents.length
      ? round1(100 * percents.filter(function (value) { return value >= 60; }).length / percents.length)
      : 0;
    var polyline = polylineOf(points);
    return {
      ok: isOk(payload),
      error: failure(payload),
      dataError: dataError(payload),
      points: points,
      polyline: polyline,
      areaPolyline: polyline ? '0.0,' + CHART_HEIGHT.toFixed(1) + ' ' + polyline + ' ' + CHART_WIDTH.toFixed(1) + ',' + CHART_HEIGHT.toFixed(1) : '',
      summary: {
        count: int(rawSummary.count, points.length) || 0,
        first: first,
        last: last,
        delta: delta,
        trend: trend,
        trendLabel: text(rawSummary.trend_label) || TREND_LABELS[trend],
        average: num(rawSummary.average_percent) !== null ? round1(num(rawSummary.average_percent)) : averageOf(percents),
        best: num(rawSummary.best_percent) !== null ? round1(num(rawSummary.best_percent)) : (percents.length ? Math.max.apply(null, percents) : null),
        worst: num(rawSummary.worst_percent) !== null ? round1(num(rawSummary.worst_percent)) : (percents.length ? Math.min.apply(null, percents) : null),
        passRate: num(rawSummary.pass_rate) !== null ? round1(num(rawSummary.pass_rate)) : passRate
      },
      axis: {min: 0, max: 100},
      empty: points.length === 0
    };
  }

  /* 把云端状态合并到本地结果行。
   *
   * v0.9.9 修复：以前「作业名相同」也会合并。同一天里先交任务一、再交任务二时，
   * 两行本地记录的 assignment_name 完全一样，云端只回一条，于是两条都套上了
   * 同一条状态 —— 后交的那份失败，会把先交那份的「已通过 + 评分」显示成失败，
   * 学生看到的就是「评分消失了」。
   *
   * 现在的规则：
   * 1. 提交号命中 → 合并（唯一可靠口径）；
   * 2. 没有提交号时才退回按作业名，且该作业名在本地只能有一行；
   * 3. 匹配不到就原样返回，绝不跨行串数据。
   */
  function mergeResults(localRows, cloudRows) {
    var rows = asArray(localRows);
    var clouds = asArray(cloudRows);
    var nameCounts = {};
    rows.forEach(function (row) {
      var key = text(row && row.assignment_name);
      if (key) nameCounts[key] = (nameCounts[key] || 0) + 1;
    });
    return rows.map(function (local) {
      var row = local || {};
      var localId = text(row.submission_id || row.id);
      var remote = null;
      if (localId) {
        remote = clouds.find(function (item) {
          return text(item && (item.submission_id || item.id)) === localId;
        }) || null;
      }
      if (!remote) {
        var name = text(row.assignment_name);
        if (name && nameCounts[name] === 1) {
          remote = clouds.find(function (item) {
            return item && text(item.assignment_name) === name;
          }) || null;
        }
      }
      if (!remote) return row;
      var feedback = remote.feedback && typeof remote.feedback === 'object' ? remote.feedback : {};
      return Object.assign({}, row, {
        cloud_status: remote.cloud_status || remote.status || remote.review_status || row.cloud_status,
        teacher_status: remote.teacher_status || remote.teacher_decision || feedback.decision || remote.decision
          || remote.override_status || remote.review_status || row.teacher_status,
        teacher_note: remote.teacher_note || feedback.comment || remote.comment
          || (typeof remote.feedback === 'string' ? remote.feedback : '') || row.teacher_note || '',
        teacher_updated_at: remote.teacher_updated_at || feedback.updated_at
          || remote.teacher_reviewed_at || row.teacher_updated_at || '',
        teacher_reviewer: remote.teacher_reviewer || feedback.reviewer || row.teacher_reviewer || '',
        teacher_score: remote.teacher_score !== undefined && remote.teacher_score !== null
          ? remote.teacher_score : (feedback.teacher_score !== undefined && feedback.teacher_score !== null
            ? feedback.teacher_score : row.teacher_score),
        ai_weight_percent: remote.ai_weight_percent !== undefined && remote.ai_weight_percent !== null
          ? remote.ai_weight_percent : (feedback.ai_weight_percent !== undefined && feedback.ai_weight_percent !== null
            ? feedback.ai_weight_percent : row.ai_weight_percent),
        final_score: remote.final_score !== undefined && remote.final_score !== null
          ? remote.final_score : (feedback.final_score !== undefined && feedback.final_score !== null
            ? feedback.final_score : row.final_score)
      });
    });
  }

  var api = {
    VERSION: VERSION,
    wrongBookModel: wrongBookModel,
    weakPointModel: weakPointModel,
    calendarModel: calendarModel,
    scoreTrendModel: scoreTrendModel,
    mergeResults: mergeResults,
    formatMinutes: formatMinutes,
    percentText: percentText
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  var registry = global.StudyCheckCore || (global.StudyCheckCore = {});
  registry.review = api;
  global.StudyCheckReview = api;
})(typeof window !== 'undefined' ? window : globalThis);
