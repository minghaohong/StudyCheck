/* 论文板块配置核心：评分维度与章节清单的默认值、读写与校验。
 * 只暴露 window.ThesisCore，不修改任何现有模块。
 * 用户可在界面「评分标准设置」里改维度名/分值，等价于改 localStorage 里的配置。 */
(function thesisCoreModule() {
  'use strict';

  var STORAGE_KEY = 'studycheck-thesis-config-v1';

  // 默认配置：不懂论文也能用——这是通用模板，以后按老师要求改即可。
  var DEFAULT_CONFIG = {
    rubric: [
      { key: 'topic', name: '选题', weight: 20, hint: '题目有价值、范围合适' },
      { key: 'structure', name: '结构', weight: 20, hint: '摘要/引言/正文/结论完整，逻辑顺' },
      { key: 'argument', name: '论证', weight: 25, hint: '观点有证据、分析充分' },
      { key: 'citation', name: '引用规范', weight: 15, hint: '标注正确、格式统一' },
      { key: 'language', name: '语言表达', weight: 20, hint: '表述清晰、无语病' }
    ],
    chapters: ['摘要', '引言', '正文', '结论', '参考文献'],
    aiDeclarationRequired: true,
    passScore: 60
  };

  function deepClone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function isObject(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
  }

  function safeRead() {
    try {
      var raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      return isObject(parsed) ? parsed : null;
    } catch (e) {
      return null;
    }
  }

  // 归一化：容错处理用户手改 localStorage 造成的坏数据，避免板块崩溃。
  function normalize(input) {
    var base = deepClone(DEFAULT_CONFIG);
    if (!isObject(input)) return base;

    if (Array.isArray(input.rubric) && input.rubric.length) {
      base.rubric = input.rubric.map(function (item, index) {
        var src = isObject(item) ? item : {};
        var weight = Number(src.weight);
        if (!Number.isFinite(weight) || weight < 0) weight = 0;
        weight = Math.min(100, Math.round(weight));
        return {
          key: typeof src.key === 'string' && src.key ? src.key : ('dim' + (index + 1)),
          name: typeof src.name === 'string' && src.name ? src.name : ('维度' + (index + 1)),
          weight: weight,
          hint: typeof src.hint === 'string' ? src.hint : ''
        };
      });
    }

    if (Array.isArray(input.chapters) && input.chapters.length) {
      base.chapters = input.chapters
        .filter(function (x) { return typeof x === 'string' && x.trim(); })
        .map(function (x) { return x.trim(); });
    }

    if (typeof input.aiDeclarationRequired === 'boolean') {
      base.aiDeclarationRequired = input.aiDeclarationRequired;
    }
    if (Number.isFinite(Number(input.passScore))) {
      base.passScore = Math.min(100, Math.max(0, Math.round(Number(input.passScore))));
    }
    return base;
  }

  function load() {
    return normalize(safeRead());
  }

  function save(config) {
    var normalized = normalize(config);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(normalized));
      return true;
    } catch (e) {
      return false;
    }
  }

  function reset() {
    try { localStorage.removeItem(STORAGE_KEY); } catch (e) {}
    return deepClone(DEFAULT_CONFIG);
  }

  // 权重合计是否为 100；不是则给出差额提示，不强制阻止保存。
  function weightSummary(config) {
    var cfg = normalize(config);
    var total = cfg.rubric.reduce(function (sum, item) { return sum + item.weight; }, 0);
    return { total: total, ok: total === 100, diff: 100 - total };
  }

  window.ThesisCore = {
    STORAGE_KEY: STORAGE_KEY,
    DEFAULT_CONFIG: deepClone(DEFAULT_CONFIG),
    load: load,
    save: save,
    reset: reset,
    normalize: normalize,
    weightSummary: weightSummary
  };
})();
