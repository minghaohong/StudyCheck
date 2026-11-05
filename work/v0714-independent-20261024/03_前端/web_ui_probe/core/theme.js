/* StudyCheck core · 主题注册表（v0.6.0）
 *
 * v0.4.8 的两套经典主题（樱花 / 靛蓝）在这里成为一等公民，
 * 与 v0.5 的花漾玻璃、忧郁巴黎、自定义主题共存。
 * 旧版本存下来的主题值（light / dark）会迁移到最接近的新主题，避免升级后突然换脸。
 */
(function (global) {
  'use strict';

  var THEMES = [
    {key: 'lily', label: '粉百合', origin: 'v0.5', kind: 'glass', description: '百合花影 · 清透粉玻璃'},
    {key: 'paris', label: '忧郁巴黎', origin: 'v0.5', kind: 'glass', description: '巴黎街景 · 银灰玻璃'},
    {key: 'classic', label: '经典樱花', origin: 'v0.4.8', kind: 'flat', description: 'v0.4.8 原版 · 平色清爽'},
    {key: 'indigo', label: '经典靛蓝', origin: 'v0.4.8', kind: 'flat', description: 'v0.4.8 基础配色'},
    {key: 'custom1', label: '自定义 1', origin: 'v0.5', kind: 'custom', description: '导入底图后自动配色'},
    {key: 'custom2', label: '自定义 2', origin: 'v0.5', kind: 'custom', description: '导入底图后自动配色'}
  ];

  var BY_KEY = {};
  THEMES.forEach(function (item) { BY_KEY[item.key] = item; });

  var MIGRATION = {
    'light': 'lily',
    'dark': 'paris',
    'sakura': 'classic',
    'classic-pink': 'classic',
    'indigo-flat': 'indigo',
    '': 'lily'
  };

  function resolve(theme) {
    var key = String(theme || '').trim();
    if (BY_KEY[key]) return key;
    if (MIGRATION[key]) return MIGRATION[key];
    return 'lily';
  }

  function label(theme) {
    var item = BY_KEY[resolve(theme)];
    return item ? item.label : '粉百合';
  }

  function isLegacy(theme) {
    var item = BY_KEY[resolve(theme)];
    return Boolean(item && item.origin === 'v0.4.8');
  }

  function legacyThemes() {
    return THEMES.filter(function (item) { return item.origin === 'v0.4.8'; });
  }

  var api = {
    THEMES: THEMES,
    MIGRATION: MIGRATION,
    resolve: resolve,
    label: label,
    isLegacy: isLegacy,
    legacyThemes: legacyThemes,
    has: function (key) { return Boolean(BY_KEY[key]); }
  };

  global.StudyCheckCore = global.StudyCheckCore || {};
  global.StudyCheckCore.theme = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
