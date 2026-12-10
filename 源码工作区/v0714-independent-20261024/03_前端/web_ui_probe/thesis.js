/* 论文板块（正式功能版）：走软件本地业务层 /api/thesis/*，数据落 user_data/data。
 * 完全自包含：独立 DOM、独立事件、独立 fetch 封装（照 plan.js 模式），找不到入口则静默退出。
 * 不调用任何现有板块的函数，不改动任何现有数据，不影响其他板块。
 * 功能：论文增删改、章节进度、Rubric 打分、AI 使用声明、自查提醒、配置可改、
 *       AI 论文分析（优点/缺点/可借鉴方法）、分析历史、导出报告、进度统计。 */
(function thesisModule() {
  'use strict';

  var nav = document.querySelector('.nav-item[data-view="thesis"]');
  var page = document.querySelector('[data-page="thesis"]');
  // 自我保护：入口不存在（老版本页面）时直接退出，绝不影响其他板块。
  if (!nav || !page) return;
  var Core = window.ThesisCore;
  if (!Core) return;

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  function escapeText(text) {
    var node = document.createElement('span');
    node.textContent = String(text == null ? '' : text);
    return node.innerHTML;
  }
  function nl2br(text) {
    return escapeText(text).replace(/\n/g, '<br>');
  }
  function session() {
    return new URLSearchParams(window.location.search).get('session') || '';
  }

  // 统一的后端请求封装（照 plan.js 的模式，不依赖 app.js 的局部 api 函数）
  async function post(action, body, timeoutMs) {
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = null;
    if (controller && timeoutMs) {
      timer = window.setTimeout(function () { controller.abort(); }, timeoutMs);
    }
    try {
      var options = {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-StudyCheck-Session': session() },
        body: JSON.stringify(body || {})
      };
      if (controller) options.signal = controller.signal;
      var response = await fetch('/api/thesis/' + action, options);
      var data = await response.json().catch(function () { return {}; });
      if (!response.ok || !data.ok) {
        var detail = data.error || {};
        var message = detail && detail.message ? detail.message
          : (typeof data.error === 'string' ? data.error : '操作失败（HTTP ' + response.status + '）');
        var err = new Error(message);
        err.code = (detail && detail.code) || '';
        throw err;
      }
      // 兜底：异步启动类接口若把 job_id 放在顶层而未包 result，也能正常读到。
      if (data.result === undefined && data.job_id !== undefined) {
        return { job_id: data.job_id };
      }
      return data.result;
    } finally {
      if (timer) window.clearTimeout(timer);
    }
  }

  // 轮询异步 job（与 app.js 的 startJob 等价，但自包含）
  async function runJob(jobId, statusNode) {
    var startedAt = Date.now();
    while (true) {
      var payload = await new Promise(function (resolve, reject) {
        fetch('/api/jobs/' + encodeURIComponent(jobId), {
          cache: 'no-store', headers: { 'X-StudyCheck-Session': session() }
        }).then(function (r) { return r.json(); }).then(resolve).catch(reject);
      });
      if (!payload.ok) throw new Error('任务状态读取失败。');
      var job = payload.job || {};
      if (statusNode) {
        var elapsed = Math.max(0, Math.round((Date.now() - startedAt) / 1000));
        statusNode.textContent = (job.message || '处理中') + '（已等待 ' + elapsed + ' 秒）';
      }
      if (job.status === 'completed') return job.result || {};
      if (job.status === 'failed') throw new Error((job.error && job.error.message) || job.message || '任务失败，请重试。');
      await new Promise(function (resolve) { window.setTimeout(resolve, 900); });
    }
  }

  var papers = [];
  var config = Core.load();   // UI 默认值（后端返回配置后会被覆盖）
  var searchTerm = '';        // 论文库搜索词，只影响列表显示，不改动任何数据
  var stats = { total: 0, chaptersDone: 0, passed: 0, dueSoon: 0 };
  var currentId = null;
  var currentAnalysis = null;

  function current() {
    for (var i = 0; i < papers.length; i++) if (papers[i].id === currentId) return papers[i];
    return null;
  }

  function totalScore(paper) {
    var got = 0, full = 0;
    config.rubric.forEach(function (dim) {
      full += dim.weight;
      var value = paper.scores ? paper.scores[dim.key] : null;
      if (value !== null && value !== undefined && value !== '') {
        var n = Number(value);
        if (Number.isFinite(n)) got += Math.min(dim.weight, Math.max(0, n));
      }
    });
    var percent = full ? Math.round((got / full) * 100) : 0;
    return { got: got, full: full, percent: percent };
  }

  function chapterDone(paper) {
    var done = 0, all = 0;
    Object.keys(paper.chapters || {}).forEach(function (k) { all++; if (paper.chapters[k]) done++; });
    return { done: done, all: all };
  }

  // ---------- 从后端刷新 ----------
  async function refresh(silent) {
    try {
      var result = await post('list', {}, 20000);
      papers = result.papers || [];
      config = result.config || config;
      stats = result.stats || stats;
      if (currentId && !papers.some(function (p) { return p.id === currentId; })) currentId = null;
      if (!currentId && papers.length) currentId = papers[0].id;
      render();
      if (!silent) await loadAnalyses();
    } catch (e) {
      var s = $('#thesisSelfCheckStatus');
      if (s) { s.textContent = '读取论文数据失败：' + e.message; s.className = 'thesis-check-warn'; }
    }
  }

  async function loadAnalyses() {
    var p = current();
    var box = $('#thesisAnalysisSection');
    if (!box) return;
    if (!p) { box.hidden = true; return; }
    try {
      var result = await post('analyses', { id: p.id }, 20000);
      var items = result.items || [];
      if (currentAnalysis && items.length) {
        // 保留当前正在显示的分析
      }
      renderHistory(items);
    } catch (e) {
      // 历史读取失败不弹错，静默
    }
  }

  // ---------- 渲染 ----------
  function renderStats() {
    var map = { statTotal: stats.total, statChapters: stats.chaptersDone, statPassed: stats.passed, statDue: stats.dueSoon };
    Object.keys(map).forEach(function (id) {
      var el = $('#' + id);
      if (el) el.textContent = map[id];
    });
  }

  function renderList() {
    var list = $('#thesisList');
    if (!list) return;
    if (!papers.length) {
      list.innerHTML = '<div class="empty"><div class="empty-art">📖</div><h3>还没有论文</h3><p>在上方填入题目，或从文件导入一篇，开始读论文。</p></div>';
      return;
    }
    // 搜索只过滤显示；排序按最近添加在前，跟"我的论文库"的直觉一致。
    var q = searchTerm.toLowerCase();
    var shown = papers.filter(function (p) {
      if (!q) return true;
      return (String(p.title || '') + ' ' + String(p.course || '')).toLowerCase().indexOf(q) >= 0;
    }).sort(function (a, b) {
      return String(b.createdAt || '').localeCompare(String(a.createdAt || ''));
    });
    if (!shown.length) {
      list.innerHTML = '<div class="empty"><div class="empty-art">🔎</div><h3>没找到匹配的论文</h3><p>换个题目或课程名试试，按 Esc 清空搜索。</p></div>';
      return;
    }
    list.innerHTML = shown.map(function (p) {
      var t = totalScore(p);
      var c = chapterDone(p);
      var progress = c.all ? Math.round(c.done / c.all * 100) : 0;
      var active = p.id === currentId ? ' active' : '';
      var due = '';
      if (p.deadline) {
        var days = Math.round((new Date(p.deadline + 'T00:00:00') - new Date(new Date().toDateString())) / 86400000);
        if (days < 0) due = ' · <span class="thesis-due-late">已截止</span>';
        else if (days <= 7) due = ' · <span class="thesis-due-soon">' + days + '天后截止</span>';
      }
      return '<button type="button" class="thesis-item' + active + '" data-thesis-id="' + escapeText(p.id) + '">' +
        '<strong>' + escapeText(p.title) + '</strong>' +
        '<small>' + escapeText(p.course || '未填课程') + ' · 章节 ' + c.done + '/' + c.all + ' · 评分 ' + t.percent + '%' + due + '</small>' +
        '<span class="thesis-progress" aria-hidden="true"><i style="width:' + progress + '%"></i></span>' +
        '</button>';
    }).join('');
  }

  function renderDetail() {
    var box = $('#thesisDetail');
    if (!box) return;
    var p = current();
    if (!p) { box.hidden = true; return; }
    box.hidden = false;
    var t = totalScore(p);

    var titleEl = $('#thesisDetailTitle');
    if (titleEl) titleEl.textContent = p.title;

    var chapterBox = $('#thesisChapterList');
    if (chapterBox) {
      chapterBox.innerHTML = config.chapters.map(function (name) {
        var checked = p.chapters[name] ? ' checked' : '';
        return '<label class="thesis-check"><input type="checkbox" data-thesis-chapter="' + escapeText(name) + '"' + checked + '><span>' + escapeText(name) + '</span></label>';
      }).join('');
    }

    var rubricBox = $('#thesisRubricList');
    if (rubricBox) {
      rubricBox.innerHTML = config.rubric.map(function (dim) {
        var val = p.scores[dim.key];
        var valStr = (val === null || val === undefined) ? '' : val;
        return '<label class="thesis-rubric-row"><span class="thesis-rubric-name">' + escapeText(dim.name) +
          '<small>满分 ' + dim.weight + (dim.hint ? ' · ' + escapeText(dim.hint) : '') + '</small></span>' +
          '<input type="number" min="0" max="' + dim.weight + '" step="1" placeholder="0-' + dim.weight + '" data-thesis-score="' + escapeText(dim.key) + '" value="' + escapeText(valStr) + '"></label>';
      }).join('');
    }

    var totalEl = $('#thesisTotalScore');
    if (totalEl) totalEl.textContent = t.got + ' / ' + t.full + '（' + t.percent + '%）';
    var badge = $('#thesisPassBadge');
    if (badge) {
      var pass = t.percent >= config.passScore;
      badge.textContent = pass ? '达标（≥' + config.passScore + '%）' : '未达标（<' + config.passScore + '%）';
      badge.className = 'badge ' + (pass ? 'thesis-pass' : 'thesis-fail');
    }

    var usedBox = $('#aiDeclUsed'); if (usedBox) usedBox.checked = !!p.aiDecl.used;
    var toolEl = $('#aiDeclTool'); if (toolEl) toolEl.value = p.aiDecl.tool || '';
    var ownEl = $('#aiDeclOwnWork'); if (ownEl) ownEl.value = p.aiDecl.ownWork || '';
    var noteEl = $('#thesisNote'); if (noteEl) noteEl.value = p.note || '';
    var bodyEl = $('#thesisBody'); if (bodyEl) bodyEl.value = p.body || '';

    var status = $('#thesisSelfCheckStatus');
    if (status) {
      var c = chapterDone(p);
      var issues = [];
      if (c.done < c.all) issues.push('章节未完成（' + c.done + '/' + c.all + '）');
      if (t.percent < config.passScore) issues.push('评分未达标（' + t.percent + '%）');
      if (config.aiDeclarationRequired && !p.aiDecl.ownWork.trim()) issues.push('未填写 AI 使用记录');
      status.textContent = issues.length ? ('阅读提示：' + issues.join('；')) : '已就绪：结构、评分与记录均已完成';
      status.className = issues.length ? 'thesis-check-warn' : 'thesis-check-ok';
    }
  }

  function renderConfig() {
    var box = $('#thesisConfigRubric');
    if (box) {
      box.innerHTML = config.rubric.map(function (dim, i) {
        return '<div class="thesis-config-row" data-cfg-index="' + i + '">' +
          '<input type="text" data-cfg-name="' + i + '" value="' + escapeText(dim.name) + '" aria-label="维度名">' +
          '<input type="number" min="0" max="100" data-cfg-weight="' + i + '" value="' + dim.weight + '" aria-label="分值">' +
          '<input type="text" data-cfg-hint="' + i + '" value="' + escapeText(dim.hint || '') + '" aria-label="说明" placeholder="评分说明（可选）">' +
          '</div>';
      }).join('');
    }
    var chaptersEl = $('#thesisConfigChapters'); if (chaptersEl) chaptersEl.value = config.chapters.join('\n');
    var passEl = $('#thesisConfigPass'); if (passEl) passEl.value = config.passScore;
    var reqEl = $('#thesisConfigAiRequired'); if (reqEl) reqEl.checked = !!config.aiDeclarationRequired;
    var sum = Core.weightSummary(config);
    var sumEl = $('#thesisConfigWeightSum');
    if (sumEl) sumEl.textContent = '当前分值合计 ' + sum.total + (sum.ok ? '（=100，标准）' : '（差 ' + sum.diff + '，建议凑满 100）');
  }

  function renderResult(result) {
    var box = $('#thesisAnalysisResult');
    if (!box) return;
    if (!result || !result.ok) {
      box.innerHTML = result && result.summary
        ? '<p class="thesis-check-warn">' + escapeText(result.summary) + '</p>' : '';
      return;
    }
    var html = '';
    // 内容概要：一眼看懂这篇论文讲了什么
    if (result.content_summary) {
      html += '<div class="thesis-an-block thesis-an-overview"><strong>📄 内容概要</strong><p>' + nl2br(result.content_summary) + '</p></div>';
    }
    // AI 参考评分：逐维度分数 + 理由 + 总分 + 一键采纳
    var aiScores = result.ai_scores || {};
    var scoreKeys = Object.keys(aiScores);
    if (scoreKeys.length) {
      var reasons = result.score_reasons || {};
      var rubric = result.rubric || [];
      var nameOf = {};
      rubric.forEach(function (d) { nameOf[d.key] = d.name; });
      var pct = (result.ai_percent !== undefined && result.ai_percent !== null) ? result.ai_percent : null;
      var badge = pct === null ? '' :
        ' <span class="badge ' + (result.ai_pass ? 'badge-ok' : 'badge-warn') + '">' + pct + '% · ' +
        (result.ai_pass ? '达标' : '未达标') + '</span>';
      html += '<div class="thesis-an-block thesis-an-score"><strong>🤖 AI 参考评分' + badge + '</strong>' +
        '<p class="field-hint">AI 按当前评分维度打分，合计 ' +
        (result.ai_total !== undefined ? result.ai_total : '') + ' / ' +
        (result.ai_full !== undefined ? result.ai_full : '') + '，仅供参考。</p><ul>';
      rubric.forEach(function (d) {
        if (aiScores[d.key] === undefined) return;
        var rsn = reasons[d.key] ? '<small>' + nl2br(reasons[d.key]) + '</small>' : '';
        html += '<li><strong>' + escapeText(d.name) + '：' + escapeText(String(aiScores[d.key])) +
          ' / ' + escapeText(String(d.weight)) + '</strong>' + rsn + '</li>';
      });
      html += '</ul><button type="button" class="secondary small" id="thesisAdoptScores">采纳到我的评分</button></div>';
    }
    var sections = [
      ['summary_text', '总体评价', 'thesis-an-summary'],
      ['strengths', '✅ 写得好的地方', 'thesis-an-good'],
      ['weaknesses', '⚠️ 需要改进', 'thesis-an-bad'],
      ['methods', '💡 可借鉴的方法', 'thesis-an-method'],
      ['suggestions', '📌 改进建议', 'thesis-an-tip']
    ];
    sections.forEach(function (sec) {
      var key = sec[0], label = sec[1], cls = sec[2];
      var val = result[key];
      if (key === 'summary_text') {
        if (val) html += '<div class="thesis-an-block ' + cls + '"><strong>' + label + '</strong><p>' + nl2br(val) + '</p></div>';
        return;
      }
      if (Array.isArray(val) && val.length) {
        html += '<div class="thesis-an-block ' + cls + '"><strong>' + label + '</strong><ul>' +
          val.map(function (x) { return '<li>' + nl2br(x) + '</li>'; }).join('') + '</ul></div>';
      }
    });
    if (result.truncated) html += '<p class="field-hint">提示：正文较长，本次只分析了前 12000 字。</p>';
    html += '<p class="field-hint">以上由 AI 生成，帮你学习借鉴，具体内容和结论请以论文原文与老师讲解为准。</p>';
    box.innerHTML = html;
  }

  function renderGuide(result) {
    var box = $('#thesisGuideResult');
    if (!box) return;
    if (!result || !result.ok) {
      box.innerHTML = result && result.summary
        ? '<p class="thesis-check-warn">' + nl2br(result.summary) + '</p>' : '';
      return;
    }
    var html = '';
    if (result.one_liner) {
      html += '<div class="thesis-an-block thesis-an-overview"><strong>一句话说清</strong><p style="font-size:15px;font-weight:600;">' + nl2br(result.one_liner) + '</p></div>';
    }
    if (result.background) {
      html += '<div class="thesis-an-block thesis-an-summary"><strong>为什么要研究这个</strong><p>' + nl2br(result.background) + '</p></div>';
    }
    if (result.structure && result.structure.length) {
      html += '<div class="thesis-an-block thesis-an-method"><strong>🗺️ 结构地图（每部分讲什么）</strong><ol>' +
        result.structure.map(function (s) {
          return '<li><strong>' + escapeText(s.heading || '（未命名部分）') + '</strong>：' + nl2br(s.meaning || '') + '</li>';
        }).join('') + '</ol></div>';
    }
    if (result.concepts && result.concepts.length) {
      html += '<div class="thesis-an-block thesis-an-good"><strong>🔑 关键术语 / 公式（大白话）</strong><ul>' +
        result.concepts.map(function (c) {
          return '<li><strong>' + escapeText(c.term || '') + '</strong>：' + nl2br(c.plain || '') + '</li>';
        }).join('') + '</ul></div>';
    }
    if (result.reading_path && result.reading_path.length) {
      html += '<div class="thesis-an-block thesis-an-tip"><strong>🧭 建议怎么读（顺序）</strong><ol>' +
        result.reading_path.map(function (x) { return '<li>' + nl2br(x) + '</li>'; }).join('') + '</ol></div>';
    }
    if (result.takeaways && result.takeaways.length) {
      html += '<div class="thesis-an-block thesis-an-bad"><strong>✅ 最该记住的结论</strong><ul>' +
        result.takeaways.map(function (x) { return '<li>' + nl2br(x) + '</li>'; }).join('') + '</ul></div>';
    }
    if (result.summary_text) {
      html += '<div class="thesis-an-block thesis-an-summary"><strong>学长建议</strong><p>' + nl2br(result.summary_text) + '</p></div>';
    }
    if (result.truncated) html += '<p class="field-hint">提示：正文较长，本次只导读了前 12000 字。</p>';
    html += '<p class="field-hint">导读由 AI 生成，帮你快速看懂，不能代替你读原文；有疑问以论文原文和老师讲解为准。</p>';
    box.innerHTML = html;
  }

  // 分析结果里的「采纳 AI 评分」按钮（事件委托到结果区）
  function adoptScoresClick(e) {
    var btn = e.target.closest && e.target.closest('#thesisAdoptScores');
    if (!btn) return;
    var r = currentAnalysis || {};
    var ai = r.ai_scores || {};
    var keys = Object.keys(ai);
    if (!keys.length) { window.alert('这次分析没有给出 AI 评分。'); return; }
    if (!window.confirm('把 AI 的 ' + keys.length + ' 项评分填入上面的「评分维度（学习参考）」？你会看到并可以再改，最终分数自己把关。')) return;
    var scores = {};
    keys.forEach(function (k) {
      var v = Number(ai[k]);
      scores[k] = Number.isFinite(v) ? v : null;
    });
    queueSave({ scores: scores });
    var p = current();
    if (p) {
      var detail = $('#thesisDetail');
      if (detail && detail.scrollIntoView) detail.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    btn.textContent = '已采纳，可在上方修改';
    btn.disabled = true;
  }

  function renderHistory(items) {
    var box = $('#thesisAnalysisHistory');
    if (!box) return;
    if (!items || !items.length) { box.innerHTML = '<p class="field-hint">暂无分析记录。</p>'; return; }
    box.innerHTML = items.map(function (a) {
      var r = a.result || {};
      var summary = r.summary_text || r.summary || '（无摘要）';
      return '<div class="thesis-history-item">' +
        '<div class="thesis-history-head"><span>' + escapeText(a.createdAt || '') + '</span>' +
        '<button type="button" class="link-button" data-view-analysis="' + escapeText(a.id) + '">查看</button>' +
        '<button type="button" class="link-button" data-del-analysis="' + escapeText(a.id) + '">删除</button></div>' +
        '<p>' + escapeText(summary) + '</p></div>';
    }).join('');
  }

  function renderExplain(result, mode) {
    var box = $('#thesisExplainResult');
    if (!box) return;
    box.hidden = false;
    if (!result || !result.ok) {
      box.innerHTML = '<p class="thesis-check-warn">' + escapeText((result && result.summary) || '讲解失败，请重试。') + '</p>';
      return;
    }
    var html = '';
    if (mode === 'resources') {
      if (result.topic) html += '<div class="thesis-an-block thesis-an-summary"><strong>核心知识点</strong><p>' + nl2br(result.topic) + '</p></div>';
      if (result.summary_text) html += '<p>' + nl2br(result.summary_text) + '</p>';
      if (result.keywords && result.keywords.length) {
        html += '<div class="thesis-an-block thesis-an-method"><strong>🔑 搜索关键词（复制去搜）</strong><ul>' +
          result.keywords.map(function (x) { return '<li>' + nl2br(x) + '</li>'; }).join('') + '</ul></div>';
      }
      if (result.where && result.where.length) {
        html += '<div class="thesis-an-block thesis-an-good"><strong>📚 去哪找</strong><ul>' +
          result.where.map(function (x) { return '<li>' + nl2br(x) + '</li>'; }).join('') + '</ul></div>';
      }
      if (result.prerequisites && result.prerequisites.length) {
        html += '<div class="thesis-an-block thesis-an-tip"><strong>🧱 先看懂这些基础</strong><ul>' +
          result.prerequisites.map(function (x) { return '<li>' + nl2br(x) + '</li>'; }).join('') + '</ul></div>';
      }
      html += '<p class="field-hint">以上只给搜索线索，不含真实网址——照关键词自己去搜，避免点到编造的链接。</p>';
    } else {
      if (result.plain) html += '<div class="thesis-an-block thesis-an-summary"><strong>大白话解释</strong><p>' + nl2br(result.plain) + '</p></div>';
      if (result.breakdown && result.breakdown.length) {
        html += '<div class="thesis-an-block thesis-an-method"><strong>分步拆解</strong><ol>' +
          result.breakdown.map(function (x) { return '<li>' + nl2br(x) + '</li>'; }).join('') + '</ol></div>';
      }
      if (result.terms && result.terms.length) {
        html += '<div class="thesis-an-block thesis-an-good"><strong>关键术语</strong><ul>' +
          result.terms.map(function (t) { return '<li><strong>' + escapeText(t.term) + '</strong>：' + nl2br(t.meaning) + '</li>'; }).join('') + '</ul></div>';
      }
      if (result.example) html += '<div class="thesis-an-block thesis-an-tip"><strong>举个例子</strong><p>' + nl2br(result.example) + '</p></div>';
      if (result.summary_text) html += '<p><strong>一句话总结：</strong>' + nl2br(result.summary_text) + '</p>';
    }
    if (result.truncated) html += '<p class="field-hint">内容较长，本次只分析了前 6000 字。</p>';
    html += '<p class="field-hint">AI 讲解仅供参考，重要公式和结论请再对照教材核实。</p>';
    box.innerHTML = html;
  }

  async function doExplain(mode) {
    var textEl = $('#thesisExplainText');
    var text = textEl ? textEl.value.trim() : '';
    if (text.length < 4) { window.alert('请先粘贴或输入要解释的内容。'); if (textEl) textEl.focus(); return; }
    var btn = mode === 'resources' ? $('#thesisResourcesBtn') : $('#thesisExplainBtn');
    var statusNode = $('#thesisExplainStatus');
    if (btn) btn.disabled = true;
    if (statusNode) statusNode.textContent = '正在启动 AI……';
    var resBox = $('#thesisExplainResult'); if (resBox) resBox.hidden = false;
    try {
      var payload = await post('explain', { text: text, mode: mode }, 20000);
      var result = await runJob(payload.job_id, statusNode);
      renderExplain(result, mode);
      if (statusNode) statusNode.textContent = result.ok ? '完成。' : (result.summary || '未完成');
    } catch (e) {
      if (statusNode) statusNode.textContent = '失败：' + e.message;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function render() {
    renderStats();
    renderList();
    renderDetail();
  }

  // ---------- 局部保存（防抖：把改动写回后端）----------
  var saveTimer = null;
  function queueSave(changes) {
    var p = current();
    if (!p) return;
    // 立即本地更新，保证界面不闪
    Object.keys(changes).forEach(function (key) {
      if (key === 'aiDecl' || key === 'chapters' || key === 'scores') {
        Object.keys(changes[key]).forEach(function (k) { p[key][k] = changes[key][k]; });
      } else {
        p[key] = changes[key];
      }
    });
    renderList();
    if (changes.chapters || changes.scores || changes.aiDecl) renderDetail();
    if (saveTimer) window.clearTimeout(saveTimer);
    saveTimer = window.setTimeout(function () {
      post('update', { id: p.id, changes: changes }, 20000).then(function (result) {
        if (result && result.papers) { papers = result.papers; }
        refreshStatsOnly();
      }).catch(function (e) {
        var s = $('#thesisSelfCheckStatus');
        if (s) s.textContent = '保存失败：' + e.message;
      });
    }, 400);
  }

  async function refreshStatsOnly() {
    try {
      var result = await post('list', {}, 20000);
      stats = result.stats || stats;
      renderStats();
    } catch (e) {}
  }

  // ---------- 事件 ----------
  function bind() {
    var searchEl = $('#thesisSearch');
    if (searchEl) {
      searchEl.addEventListener('input', function () {
        searchTerm = String(searchEl.value || '').trim();
        renderList();
      });
      searchEl.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && searchEl.value) {
          searchEl.value = '';
          searchTerm = '';
          renderList();
        }
      });
    }
    var addBtn = $('#thesisAddBtn');
    if (addBtn) addBtn.addEventListener('click', async function () {
      var titleEl = $('#thesisNewTitle');
      var title = titleEl && titleEl.value.trim();
      if (!title) { if (titleEl) titleEl.focus(); return; }
      addBtn.disabled = true;
      try {
        var course = $('#thesisNewCourse');
        var deadline = $('#thesisNewDeadline');
        var result = await post('add', {
          title: title,
          course: course ? course.value.trim() : '',
          deadline: deadline ? deadline.value : ''
        }, 20000);
        papers = result.papers || [];
        currentId = result.paper && result.paper.id;
        currentAnalysis = null;
        if (titleEl) titleEl.value = '';
        if (course) course.value = '';
        if (deadline) deadline.value = '';
        render();
        refreshStatsOnly();
        await loadAnalyses();
      } catch (e) { window.alert('添加失败：' + e.message); }
      finally { addBtn.disabled = false; }
    });

    // 从文件导入论文：选 docx/txt/md → 后端解析 → 自动建论文并写入正文
    var importBtn = $('#thesisImportBtn');
    var fileInput = $('#thesisFileInput');
    var importHint = $('#thesisImportHint');
    function setImportHint(text, isError) {
      if (!importHint) return;
      importHint.textContent = text;
      importHint.classList.toggle('thesis-text-error', !!isError);
    }
    if (importBtn && fileInput) {
      importBtn.addEventListener('click', function () { fileInput.value = ''; fileInput.click(); });
      fileInput.addEventListener('change', async function () {
        var file = fileInput.files && fileInput.files[0];
        if (!file) return;
        var ext = (file.name.split('.').pop() || '').toLowerCase();
        if (['docx', 'txt', 'md', 'markdown', 'pdf'].indexOf(ext) < 0) {
          window.alert('只支持 Word（.docx）、文本（.txt / .md）和 PDF（.pdf）文件。');
          return;
        }
        importBtn.disabled = true;
        setImportHint('正在读取「' + file.name + '」……', false);
        try {
          // FileReader → base64（去掉 data: 前缀）
          var dataUrl = await new Promise(function (resolve, reject) {
            var reader = new FileReader();
            reader.onload = function () { resolve(String(reader.result || '')); };
            reader.onerror = function () { reject(new Error('读取文件失败。')); };
            reader.readAsDataURL(file);
          });
          var comma = dataUrl.indexOf(',');
          var base64 = comma >= 0 ? dataUrl.slice(comma + 1) : '';
          setImportHint('正在解析内容……', false);
          var parsed = await post('import-file', { filename: file.name, data: base64 }, 60000);
          if (!parsed || !parsed.body) throw new Error('没读出正文内容。');

          var title = parsed.title || file.name;
          var body = parsed.body;
          var pageInfo = parsed.page_count ? ('\n页数：' + parsed.page_count + ' 页' + (parsed.truncated ? '（仅提取前 100 页）' : '')) : '';
          var ok = window.confirm(
            '已读出「' + file.name + '」：\n\n题目：' + title + pageInfo + '\n正文：约 ' + (parsed.char_count || body.length) +
            ' 字\n\n确定把它放进论文库开始学习吗？'
          );
          if (!ok) { setImportHint('已取消导入。', false); return; }

          // 复用现有的 add + update，不引入新数据格式
          setImportHint('正在创建论文……', false);
          var added = await post('add', {
            title: title,
            course: $('#thesisNewCourse') ? $('#thesisNewCourse').value.trim() : '',
            deadline: $('#thesisNewDeadline') ? $('#thesisNewDeadline').value : ''
          }, 20000);
          var newId = added.paper && added.paper.id;
          if (newId) {
            // 关键：update 返回的 papers 才是写入正文后的最新数据。
            // 之前误用 add 的旧快照（正文为空），导致要刷新/二次导入正文才显示。
            var updated = await post('update', { id: newId, changes: { body: body } }, 20000);
            papers = (updated && updated.papers) || added.papers || papers;
            currentId = newId;
            currentAnalysis = null;
            render();
            refreshStatsOnly();
            await loadAnalyses();
            setImportHint('已导入「' + file.name + '」，正文约 ' + (parsed.char_count || body.length) + ' 字，已自动填入正文框。', false);
          }
        } catch (e) {
          setImportHint('导入失败：' + e.message, true);
          window.alert('导入失败：' + e.message);
        } finally {
          importBtn.disabled = false;
        }
      });
    }

    var list = $('#thesisList');
    if (list) list.addEventListener('click', async function (e) {
      var btn = e.target.closest('[data-thesis-id]');
      if (!btn) return;
      currentId = btn.getAttribute('data-thesis-id');
      currentAnalysis = null;
      var resBox = $('#thesisAnalysisResult'); if (resBox) resBox.innerHTML = '';
      render();
      await loadAnalyses();
    });

    var delBtn = $('#thesisDeleteBtn');
    if (delBtn) delBtn.addEventListener('click', async function () {
      if (!currentId || !window.confirm('确定删除这篇论文记录吗？相关分析记录也会删除，不可撤销。')) return;
      delBtn.disabled = true;
      try {
        var result = await post('delete', { id: currentId }, 20000);
        papers = result.papers || [];
        currentId = papers.length ? papers[0].id : null;
        currentAnalysis = null;
        render();
        refreshStatsOnly();
        await loadAnalyses();
      } catch (e) { window.alert('删除失败：' + e.message); }
      finally { delBtn.disabled = false; }
    });

    var detail = $('#thesisDetail');
    if (detail) {
      detail.addEventListener('change', function (e) {
        var p = current(); if (!p) return;
        var target = e.target;
        var chapter = target.getAttribute && target.getAttribute('data-thesis-chapter');
        if (chapter !== null && chapter !== undefined) {
          var ch = {}; ch[chapter] = target.checked; queueSave({ chapters: ch }); return;
        }
        var scoreKey = target.getAttribute && target.getAttribute('data-thesis-score');
        if (scoreKey !== null && scoreKey !== undefined) {
          var val = target.value === '' ? null : Number(target.value);
          var sc = {}; sc[scoreKey] = (val === null || !Number.isFinite(val)) ? null : val;
          queueSave({ scores: sc }); return;
        }
        if (target.id === 'aiDeclUsed') queueSave({ aiDecl: { used: target.checked } });
      });
      detail.addEventListener('input', function (e) {
        var p = current(); if (!p) return;
        var target = e.target;
        if (target.id === 'aiDeclTool') queueSave({ aiDecl: { tool: target.value } });
        else if (target.id === 'aiDeclOwnWork') queueSave({ aiDecl: { ownWork: target.value } });
        else if (target.id === 'thesisNote') queueSave({ note: target.value });
        else if (target.id === 'thesisBody') queueSave({ body: target.value });
      });
    }

    var cfgToggle = $('#thesisConfigToggle');
    var cfgPanel = $('#thesisConfigPanel');
    if (cfgToggle && cfgPanel) cfgToggle.addEventListener('click', function () {
      cfgPanel.hidden = !cfgPanel.hidden;
      if (!cfgPanel.hidden) renderConfig();
    });

    var cfgSave = $('#thesisConfigSave');
    if (cfgSave) cfgSave.addEventListener('click', async function () {
      var cfg = JSON.parse(JSON.stringify(config));
      $$('[data-cfg-index]').forEach(function (row) {
        var i = row.getAttribute('data-cfg-index');
        var nameEl = $('[data-cfg-name="' + i + '"]', row);
        var weightEl = $('[data-cfg-weight="' + i + '"]', row);
        var hintEl = $('[data-cfg-hint="' + i + '"]', row);
        if (cfg.rubric[i]) {
          if (nameEl && nameEl.value.trim()) cfg.rubric[i].name = nameEl.value.trim();
          if (hintEl) cfg.rubric[i].hint = hintEl.value;
          if (weightEl) {
            var w = Number(weightEl.value);
            cfg.rubric[i].weight = Number.isFinite(w) ? Math.min(100, Math.max(0, Math.round(w))) : 0;
          }
        }
      });
      var chaptersEl = $('#thesisConfigChapters');
      if (chaptersEl) {
        var names = chaptersEl.value.split('\n').map(function (x) { return x.trim(); }).filter(Boolean);
        if (names.length) cfg.chapters = names;
      }
      var passEl = $('#thesisConfigPass');
      if (passEl) {
        var pv = Number(passEl.value);
        cfg.passScore = Number.isFinite(pv) ? Math.min(100, Math.max(0, Math.round(pv))) : 60;
      }
      var reqEl = $('#thesisConfigAiRequired');
      if (reqEl) cfg.aiDeclarationRequired = reqEl.checked;
      cfgSave.disabled = true;
      try {
        config = await post('config-save', { config: cfg }, 20000);
        await refresh(true);
        renderConfig();
        var st = $('#thesisConfigStatus');
        if (st) {
          var sum = Core.weightSummary(config);
          st.textContent = '已保存配置' + (sum.ok ? '。' : '，但分值合计为 ' + sum.total + '，建议改为 100。');
        }
      } catch (e) {
        var st2 = $('#thesisConfigStatus'); if (st2) st2.textContent = '保存失败：' + e.message;
      } finally { cfgSave.disabled = false; }
    });

    var cfgReset = $('#thesisConfigReset');
    if (cfgReset) cfgReset.addEventListener('click', async function () {
      if (!window.confirm('恢复默认评分标准？自定义维度将被清除（论文记录不会删除）。')) return;
      try {
        config = await post('config-reset', {}, 20000);
        await refresh(true);
        renderConfig();
        var st = $('#thesisConfigStatus'); if (st) st.textContent = '已恢复默认配置。';
      } catch (e) { window.alert('重置失败：' + e.message); }
    });

    // 分析结果里的「采纳 AI 评分」（事件委托，按钮由 renderResult 动态生成）
    var anBox = $('#thesisAnalysisResult');
    if (anBox) anBox.addEventListener('click', adoptScoresClick);

    // AI 导读：论文太长读不懂时，让 AI 带着读
    var guideBtn = $('#thesisGuideBtn');
    if (guideBtn) guideBtn.addEventListener('click', async function () {
      var p = current();
      if (!p) { window.alert('请先添加或选择一篇论文。'); return; }
      var bodyEl = $('#thesisBody');
      if (bodyEl && bodyEl.value.trim().length < 30) {
        window.alert('请先确保「论文正文」里有至少 30 个字，AI 才能带你读。');
        if (bodyEl) bodyEl.focus();
        return;
      }
      if (bodyEl) await post('update', { id: p.id, changes: { body: bodyEl.value } }, 20000).catch(function () {});
      var gSection = $('#thesisGuideSection'); if (gSection) gSection.hidden = false;
      var gResult = $('#thesisGuideResult');
      if (gResult) gResult.innerHTML = '<p class="field-hint">正在通读你的论文，请稍候……</p>';
      var statusNode = $('#thesisAnalyzeStatus');
      guideBtn.disabled = true;
      try {
        var payload = await post('guide', { id: p.id }, 20000);
        var guide = await runJob(payload.job_id, statusNode);
        renderGuide(guide);
        if (statusNode) statusNode.textContent = guide.ok ? '导读完成。' : (guide.summary || '未完成');
        var gSec2 = $('#thesisGuideSection'); if (gSec2) gSec2.scrollIntoView({ behavior: 'smooth', block: 'start' });
      } catch (e) {
        if (gResult) gResult.innerHTML = '<p class="thesis-check-warn">导读失败：' + escapeText(e.message) + '</p>';
        if (statusNode) statusNode.textContent = '导读失败：' + e.message;
      } finally { guideBtn.disabled = false; }
    });

    // AI 分析
    var analyzeBtn = $('#thesisAnalyzeBtn');
    if (analyzeBtn) analyzeBtn.addEventListener('click', async function () {
      var p = current();
      if (!p) { window.alert('请先添加或选择一篇论文。'); return; }
      var bodyEl = $('#thesisBody');
      if (bodyEl && bodyEl.value.trim().length < 30) {
        window.alert('请先在「论文正文」里粘贴至少 30 个字，AI 才有内容可分析。');
        if (bodyEl) bodyEl.focus();
        return;
      }
      // 先把正文保存
      if (bodyEl) await post('update', { id: p.id, changes: { body: bodyEl.value } }, 20000).catch(function () {});
      var statusNode = $('#thesisAnalyzeStatus');
      analyzeBtn.disabled = true;
      var section = $('#thesisAnalysisSection'); if (section) section.hidden = false;
      if (statusNode) statusNode.textContent = '正在启动 AI 分析……';
      try {
        var payload = await post('analyze', { id: p.id }, 20000);
        var result = await runJob(payload.job_id, statusNode);
        currentAnalysis = result;
        renderResult(result);
        if (statusNode) statusNode.textContent = result.ok ? '分析完成。' : (result.summary || '未完成');
        await loadAnalyses();
      } catch (e) {
        if (statusNode) statusNode.textContent = '分析失败：' + e.message;
      } finally { analyzeBtn.disabled = false; }
    });

    // 导出报告
    var exportBtn = $('#thesisExportBtn');
    if (exportBtn) exportBtn.addEventListener('click', async function () {
      var p = current();
      if (!p) { window.alert('请先添加或选择一篇论文。'); return; }
      exportBtn.disabled = true;
      try {
        var result = await post('export', { id: p.id }, 20000);
        // 后端同时回传全文，直接给预览，别让学生去 user_data/reports 里翻文件。
        var dlg = $('#thesisReportDialog');
        if (dlg && result.content && dlg.showModal) {
          var pre = $('#thesisReportContent'); if (pre) pre.textContent = result.content;
          var pathEl = $('#thesisReportPath'); if (pathEl) pathEl.textContent = result.path || '';
          dlg.showModal();
        } else {
          window.alert(result.summary || '报告已导出。');
        }
      } catch (e) { window.alert('导出失败：' + e.message); }
      finally { exportBtn.disabled = false; }
    });

    // 提交→回执（SC-11 #3）：把实际观看程度/观看进度提交到后台，返回回执。
    // 按钮是动态创建的（index.html 是红级文件，不动），插到导出按钮后面；
    // 回执显示在同一行下方。路由 submit / receipt / receipts 需主控在
    // web_desktop_app.py 的 /api/thesis/* 里落盘（见证据文件）。
    var submitBtn = document.createElement('button');
    submitBtn.className = 'primary small';
    submitBtn.type = 'button';
    submitBtn.id = 'thesisSubmitBtn';
    submitBtn.textContent = '提交学习进度';
    submitBtn.title = '把当前论文的观看进度提交到后台，返回回执';
    var exportBtnEl = $('#thesisExportBtn');
    if (exportBtnEl && exportBtnEl.parentNode) {
      exportBtnEl.parentNode.insertBefore(submitBtn, exportBtnEl.nextSibling);
    }
    var receiptBox = document.createElement('div');
    receiptBox.id = 'thesisReceiptBox';
    receiptBox.className = 'thesis-receipt-box';
    receiptBox.setAttribute('role', 'status');
    if (exportBtnEl && exportBtnEl.parentNode && exportBtnEl.parentNode.parentNode) {
      exportBtnEl.parentNode.parentNode.appendChild(receiptBox);
    }
    submitBtn.addEventListener('click', async function () {
      var p = current();
      if (!p) { window.alert('请先添加或选择一篇论文。'); return; }
      submitBtn.disabled = true;
      try {
        var receipt = await post('submit', { id: p.id }, 20000);
        var line = '已提交：' + (receipt.paper_title || p.title)
          + '｜提交时间 ' + (receipt.submitted_at || '')
          + '｜观看进度 ' + receipt.progress_percent + '%（'
          + receipt.chapters_done + '/' + receipt.chapters_total + ' 章）'
          + '｜' + (receipt.meets_standard ? '达标' : '未达标')
          + '（达标线 ' + receipt.pass_score + '%）'
          + '｜回执号 ' + receipt.submission_id;
        receiptBox.textContent = line;
        var statusNode = $('#thesisAnalyzeStatus');
        if (statusNode) statusNode.textContent = line;
      } catch (e) { window.alert('提交失败：' + e.message); }
      finally { submitBtn.disabled = false; }
    });

    var reportCopy = $('#thesisReportCopy');
    if (reportCopy) reportCopy.addEventListener('click', async function () {
      var pre = $('#thesisReportContent');
      var text = pre ? pre.textContent : '';
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
          reportCopy.textContent = '已复制';
        } else {
          var range = document.createRange(); range.selectNodeContents(pre);
          var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
          reportCopy.textContent = '已选中，请按 Ctrl+C';
        }
      } catch (e) {
        reportCopy.textContent = '复制失败，请手动选择';
      }
      window.setTimeout(function () { reportCopy.textContent = '复制全文'; }, 2000);
    });

    // 分析历史：查看 / 删除
    var historyBox = $('#thesisAnalysisHistory');
    if (historyBox) historyBox.addEventListener('click', async function (e) {
      var viewBtn = e.target.closest('[data-view-analysis]');
      var delBtn2 = e.target.closest('[data-del-analysis]');
      if (viewBtn) {
        var id = viewBtn.getAttribute('data-view-analysis');
        try {
          var result = await post('analyses', { id: currentId }, 20000);
          var found = (result.items || []).filter(function (a) { return a.id === id; })[0];
          if (found) {
            currentAnalysis = found.result;
            var section = $('#thesisAnalysisSection'); if (section) section.hidden = false;
            renderResult(found.result);
            var sectionEl = $('#thesisAnalysisResult'); if (sectionEl) sectionEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }
        } catch (err) {}
      }
      if (delBtn2) {
        if (!window.confirm('删除这条分析记录？')) return;
        try {
          await post('analysis-delete', { id: delBtn2.getAttribute('data-del-analysis') }, 20000);
          await loadAnalyses();
        } catch (err) { window.alert('删除失败：' + err.message); }
      }
    });

    // AI 解释选中内容
    var explainBtn = $('#thesisExplainBtn');
    if (explainBtn) explainBtn.addEventListener('click', function () { doExplain('explain'); });
    var resourcesBtn = $('#thesisResourcesBtn');
    if (resourcesBtn) resourcesBtn.addEventListener('click', function () { doExplain('resources'); });
  }

  bind();
  refresh();
})();
