/* StudyCheck v0.7.2 · 分数展示口径（AI 分 / 教师分 / 最终成绩）
 *
 * 背景：服务端 review_results.score 是原始得分，满分是 max_score（可能是
 * 50 分卷、10 分卷）；而 teacher_score 与 final_score 都是百分制。
 * v0.7.2 起服务端在列表接口里同时给出 score_percent（AI 分百分制），
 * 前端必须"优先百分制、回落原始分"，否则同一行里
 * 「AI初评：40」（原始分）会和「最终成绩：80」（百分制）并排显示却不同量纲。
 *
 * 只做数据整形，不碰 DOM，方便用 node --test 直接覆盖：
 *   - aiScoreModel():      AI 分（百分制优先，原始分与满分供 title 使用）
 *   - scoreMetaModel():    整行「AI初评｜教师评分｜最终成绩｜AI占比」展示文案
 *   - displayScoreModel(): 单值展示（最终分 → 教师分 → AI百分制 → AI原始分带分母）
 */
(function (global) {
  'use strict';

  function num(value) {
    if (value === null || value === undefined || value === '') return null;
    var parsed = Number(value);
    return isFinite(parsed) ? parsed : null;
  }

  /* 有没有值：null / undefined / 空白串都算没有（后端旧响应会回空串） */
  function present(value) {
    return value !== null && value !== undefined && String(value).trim() !== '';
  }

  /* AI 分：score_percent 存在就用它，否则回落到原始分 score */
  function aiScoreModel(row) {
    var data = row || {};
    var percent = num(data.score_percent);
    var score = num(data.score);
    var max = num(data.max_score);
    var usePercent = percent !== null;
    return {
      value: usePercent ? percent : score,
      percent: percent,
      rawScore: score,
      maxScore: max,
      unit: usePercent ? 'percent' : 'raw',
      /* 原始分只放进 title，保证"40 / 50"这类信息不丢 */
      title: score !== null && max !== null ? 'AI 原始分 ' + score + ' / ' + max : ''
    };
  }

  /* 单个"最该显示的那个分"：最终分 → 教师分 → AI百分制 → AI原始分。
   * 前三个都是百分制，只有最后一级是原始分，此时必须带上分母，
   * 不能把 40/50 显示成裸的 40（那正是 v0.7.2 要修的 bug）。
   */
  function displayScoreModel(row) {
    var data = row || {};
    var final = num(data.final_score);
    var teacher = num(data.teacher_score);
    var percent = num(data.score_percent);
    var raw = num(data.score);
    var max = num(data.max_score);
    if (final !== null) return {value: final, unit: 'final', text: String(final), title: ''};
    if (teacher !== null) return {value: teacher, unit: 'teacher', text: String(teacher), title: ''};
    if (percent !== null) {
      return {value: percent, unit: 'percent', text: String(percent), title: aiScoreModel(data).title};
    }
    if (raw !== null) {
      /* 没有分母可带时只能显示原始分本身，但仍标出 unit 供调用方判断 */
      return {
        value: raw,
        unit: 'raw',
        text: max !== null ? raw + ' / ' + max : String(raw),
        title: max !== null ? 'AI 原始分 ' + raw + ' / ' + max : ''
      };
    }
    return {value: null, unit: 'none', text: '—', title: ''};
  }

  function scoreMetaModel(row) {
    var data = row || {};
    var ai = aiScoreModel(data);
    /* 是否显示这一行：三个分至少有一个有值（空串按"没有"处理） */
    var hasAny = present(data.final_score) || present(data.teacher_score) || present(data.score);
    var weight = num(data.ai_weight_percent);
    var text = 'AI初评：' + (ai.value === null ? '—' : String(ai.value))
      + '｜教师评分：' + (present(data.teacher_score) ? String(data.teacher_score) : '待评分')
      + '｜最终成绩：' + (present(data.final_score) ? String(data.final_score) : '待确认')
      + (weight === null ? '' : '｜AI占比 ' + weight + '%');
    return {
      hasAny: hasAny,
      text: text,
      title: ai.title,
      ai: ai,
      weightPercent: weight
    };
  }

  var api = {aiScoreModel: aiScoreModel, displayScoreModel: displayScoreModel, scoreMetaModel: scoreMetaModel};
  global.StudyCheckScore = api;
  var registry = global.StudyCheckCore || (global.StudyCheckCore = {});
  registry.score = api;

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
