/* StudyCheck v0.7.0 · 换机恢复 / 学习档案面板
 *
 * 挂在既有「提交追踪」页下方，不改动 v0.6.0 的三个面板。
 * 纯展示逻辑放在 core/profile.js，这里只负责取数、渲染、收文件。
 */
(function () {
  'use strict';

  var core = window.StudyCheckCore || {};
  var profileCore = core.profile || window.StudyCheckProfile;
  if (!profileCore) return;

  var host = null;
  var busy = false;
  var lastBundle = null;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function ensureHost() {
    if (host) return host;
    var view = document.querySelector('.workspace-view[data-page="track"]');
    if (!view) return null;
    host = el('article', 'panel p1-panel');
    host.innerHTML = [
      '<div class="panel-head"><div><p class="eyebrow">DEVICE MIGRATION</p><h2>换机恢复与学习档案</h2></div>',
      '<span class="badge" id="p1Badge">未读取</span></div>',
      '<p class="p1-lead">换电脑、重装系统、清理缓存之后，云端仍然存着你的提交、答题窗口、成绩和补做记录。这里可以把档案导出来备份，也可以在新机器上按清单恢复。</p>',
      '<div class="p1-actions">',
      '<button class="secondary small" id="p1Export">导出学习档案</button>',
      '<label class="secondary small p1-file">选择旧机器的档案文件<input type="file" id="p1File" accept=".json,application/json"></label>',
      '<button class="secondary small" id="p1Restore" disabled>开始恢复</button>',
      '</div>',
      '<div id="p1Notice" class="p1-notice" hidden></div>',
      '<div id="p1Cards" class="p1-cards"></div>',
      '<div id="p1Plan" class="p1-plan"></div>'
    ].join('');
    view.appendChild(host);
    host.querySelector('#p1Export').addEventListener('click', exportProfile);
    host.querySelector('#p1File').addEventListener('change', pickFile);
    host.querySelector('#p1Restore').addEventListener('click', runRestore);
    return host;
  }

  function notice(message, tone) {
    var box = host && host.querySelector('#p1Notice');
    if (!box) return;
    box.hidden = !message;
    box.textContent = message || '';
    box.dataset.tone = tone || 'info';
  }

  function setBusy(value) {
    busy = value;
    var button = host && host.querySelector('#p1Restore');
    if (button) button.disabled = value || !lastBundle;
  }

  function renderCards(model) {
    var box = host.querySelector('#p1Cards');
    box.innerHTML = '';
    if (!model.ok) {
      box.appendChild(el('p', 'p1-empty', '还没有可导出的学习档案，先完成一次提交后再来。'));
      return;
    }
    var identity = el('p', 'p1-identity',
      '档案归属：' + (model.identity.name || '未命名') +
      (model.identity.school ? ' · ' + model.identity.school : '') +
      (model.identity.exportedAt ? ' · 导出于 ' + model.identity.exportedAt.replace('T', ' ').slice(0, 19) : ''));
    box.appendChild(identity);
    var grid = el('div', 'p1-card-grid');
    model.cards.forEach(function (card) {
      var node = el('div', 'p1-card');
      node.appendChild(el('strong', null, String(card.value)));
      node.appendChild(el('span', null, card.unit));
      node.appendChild(el('em', null, card.label));
      node.appendChild(el('small', null, card.hint));
      grid.appendChild(node);
    });
    box.appendChild(grid);
  }

  function renderPlan(model) {
    var box = host.querySelector('#p1Plan');
    box.innerHTML = '';
    var summary = el('div', 'p1-summary');
    summary.dataset.tone = model.safe ? 'good' : 'warn';
    summary.appendChild(el('strong', null, model.safeLabel));
    summary.appendChild(el('span', null, model.summary));
    box.appendChild(summary);

    model.groups.forEach(function (group) {
      if (!group.items.length) return;
      var block = el('section', 'p1-group');
      block.dataset.tone = group.tone;
      block.appendChild(el('h3', null, group.title + '（' + group.items.length + '）'));
      var list = el('ul', 'p1-items');
      group.items.slice(0, 12).forEach(function (item) {
        var row = el('li');
        row.appendChild(el('strong', null, item.title));
        row.appendChild(el('span', null, item.meta));
        if (item.hint) row.appendChild(el('small', null, item.hint));
        list.appendChild(row);
      });
      if (group.items.length > 12) {
        list.appendChild(el('li', 'p1-more', '另有 ' + (group.items.length - 12) + ' 条未展开。'));
      }
      block.appendChild(list);
      box.appendChild(block);
    });
  }

  async function readJson(response) {
    var text = await response.text();
    try {
      return JSON.parse(text);
    } catch (error) {
      return {ok: false, error: {code: 'INVALID_RESPONSE', message: '返回内容不是合法 JSON。'}};
    }
  }

  // 与 app.js 一致：本地会话令牌来自地址栏 ?session=，所有本地 API 都要带
  var sessionToken = new URLSearchParams(window.location.search).get('session') || '';

  function errorText(payload) {
    if (!payload) return '未知错误';
    if (typeof payload.error === 'string' && payload.error) return payload.error;
    var error = payload.error || {};
    return error.message || error.code || '未知错误';
  }

  async function exportProfile() {
    if (busy) return;
    setBusy(true);
    notice('正在从云端读取学习档案…', 'info');
    try {
      var response = await fetch('/api/v06/profile/export', {
        headers: {Accept: 'application/json', 'X-StudyCheck-Session': sessionToken}
      });
      var payload = await readJson(response);
      if (!payload.ok) {
        notice('导出失败：' + errorText(payload), 'warn');
        return;
      }
      lastBundle = payload.data || {};
      var model = profileCore.exportModel(lastBundle);
      renderCards(model);
      var badge = host.querySelector('#p1Badge');
      if (badge) badge.textContent = model.ok ? '档案已就绪' : '暂无档案';
      var filename = profileCore.exportFilename(model);
      var blob = new Blob([JSON.stringify(lastBundle, null, 2)], {type: 'application/json'});
      var link = el('a');
      link.href = URL.createObjectURL(blob);
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setTimeout(function () { URL.revokeObjectURL(link.href); }, 2000);
      notice('档案已导出为 ' + filename + '，请妥善保存；换机后在这里选它即可恢复。', 'good');
    } catch (error) {
      notice('导出失败：' + (error && error.message ? error.message : '网络错误'), 'warn');
    } finally {
      setBusy(false);
    }
  }

  async function pickFile(event) {
    var file = event.target.files && event.target.files[0];
    if (!file) return;
    if (file.size > 16 * 1024 * 1024) {
      notice('档案文件过大（超过 16 MB），请确认选对了文件。', 'warn');
      return;
    }
    try {
      var text = await file.text();
      lastBundle = JSON.parse(text);
    } catch (error) {
      lastBundle = null;
      notice('这个文件不是合法的档案 JSON，请重新选择。', 'warn');
      return;
    }
    var model = profileCore.exportModel(lastBundle);
    renderCards(model);
    var restore = host.querySelector('#p1Restore');
    if (restore) restore.disabled = false;
    notice('已读取档案：' + (model.identity.name || '未命名') + '。点“开始恢复”让服务端算一份清单。', 'info');
  }

  async function runRestore() {
    if (busy || !lastBundle) return;
    setBusy(true);
    notice('正在比对服务端记录与本机记录…', 'info');
    try {
      var response = await fetch('/api/v06/profile/restore', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-StudyCheck-Session': sessionToken},
        body: JSON.stringify({bundle: lastBundle})
      });
      var payload = await readJson(response);
      if (!payload.ok) {
        notice('恢复失败：' + errorText(payload), 'warn');
        return;
      }
      var model = profileCore.restoreModel(payload.data || {});
      renderPlan(model);
      notice(model.summary, model.safe ? 'good' : 'warn');
    } catch (error) {
      notice('恢复失败：' + (error && error.message ? error.message : '网络错误'), 'warn');
    } finally {
      setBusy(false);
    }
  }

  function boot() {
    if (!ensureHost()) return;
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.StudyCheckP1 = {
    exportProfile: exportProfile,
    runRestore: runRestore,
    model: function () { return lastBundle; }
  };
})();
