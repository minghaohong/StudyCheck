/* 今日计划：教师按课表排好的学习任务，落到学生每天看到的一张清单。 */
(function planModule() {
  const nav = document.querySelector('.nav-item[data-view="plan"]');
  const page = document.querySelector('[data-page="plan"]');
  if (!nav || !page) return;

  const els = {
    date: document.getElementById('planDate'),
    summary: document.getElementById('planSummary'),
    list: document.getElementById('planList'),
    week: document.getElementById('planWeek'),
    sync: document.getElementById('planSync'),
    status: document.getElementById('planStatus'),
    next: document.getElementById('planNext'),
    absenceDate: document.getElementById('absenceDate'),
    absenceUntil: document.getElementById('absenceUntil'),
    absenceReason: document.getElementById('absenceReason'),
    absenceSubmit: document.getElementById('absenceSubmit'),
    absenceStatus: document.getElementById('absenceStatus'),
    absenceList: document.getElementById('absenceList'),
    absenceBadge: document.getElementById('absenceBadge'),
    fillSundayDate: document.getElementById('fillSundayDate'),
    fillSundaySubmit: document.getElementById('fillSundaySubmit'),
    fillSundayStatus: document.getElementById('fillSundayStatus'),
    smartPlan: document.getElementById('smartPlanContent'),
    smartPlanBadge: document.getElementById('smartPlanBadge'),
    smartPlanStatus: document.getElementById('smartPlanStatus'),
  };

  let items = [];
  let busy = false;

  function core() {
    if (typeof window !== 'undefined' && window.PlanCore) return window.PlanCore;
    // 极简兜底：只在 core 未加载时保证页面不崩，行为与 core 一致。
    return {
      nextSunday(from) {
        const base = /^\d{4}-\d{2}-\d{2}$/.test(String(from || '')) ? new Date(from + 'T00:00:00') : new Date();
        const offset = (7 - base.getDay()) % 7;
        base.setDate(base.getDate() + offset);
        const pad = (value) => String(value).padStart(2, '0');
        return `${base.getFullYear()}-${pad(base.getMonth() + 1)}-${pad(base.getDate())}`;
      },
      isSunday(value) {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(String(value || ''))) return false;
        return new Date(value + 'T00:00:00').getDay() === 0;
      },
      absenceDates(from, until) {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(String(from || ''))) return [];
        const end = /^\d{4}-\d{2}-\d{2}$/.test(String(until || '')) ? until : from;
        const days = [];
        const cursor = new Date(from + 'T00:00:00');
        const last = new Date(end + 'T00:00:00');
        while (cursor <= last && days.length < 30) {
          const pad = (value) => String(value).padStart(2, '0');
          days.push(`${cursor.getFullYear()}-${pad(cursor.getMonth() + 1)}-${pad(cursor.getDate())}`);
          cursor.setDate(cursor.getDate() + 1);
        }
        return days;
      },
      summarizeAbsence(result) {
        const moved = Number(result && result.moved) || 0;
        const pending = (result && result.unscheduled) || [];
        return {
          text: moved ? `已报备，${moved} 个学习时段已重排。` : '已报备。',
          tone: pending.length ? 'warn' : 'ok',
        };
      },
      summarizeFillSunday(result) {
        const moved = Number(result && result.moved) || 0;
        return {
          text: moved ? `已把 ${moved} 个学习时段挪到周日。` : ((result && result.reason) || '没有可补的内容。'),
          tone: moved ? 'ok' : 'muted',
        };
      },
      summarize(list) {
        const total = (list || []).length;
        const done = (list || []).filter((item) => item.status === 'done').length;
        return { total, done, remaining: total - done, ratio: total ? Math.round(done / total * 100) : 0 };
      },
      groupByDay(list) {
        const buckets = {};
        (list || []).forEach((item) => {
          const day = String(item.date || '');
          if (!buckets[day]) buckets[day] = { date: day, minutes: 0, items: [] };
          buckets[day].items.push(item);
          buckets[day].minutes += Number(item.minutes || 0);
        });
        return Object.keys(buckets).sort().map((key) => buckets[key]);
      },
      formatItem(item) {
        const start = String((item && item.start) || '');
        const end = String((item && item.end) || '');
        return {
          time: start && end ? `${start}–${end}` : start,
          title: String((item && item.title) || '未命名任务'),
          minutes: Number((item && item.minutes) || 0),
          statusLabel: item && item.status === 'done' ? '已完成' : '待完成',
        };
      },
      statusTone() { return 'warn'; },
      nextItem() { return null; },
    };
  }

  function setStatus(text, kind) {
    if (!els.status) return;
    els.status.textContent = text || '';
    els.status.style.color = kind === 'error' ? '#b91c1c' : kind === 'ok' ? '#15803d' : '#64748b';
  }

  async function post(action, body) {
    const session = new URLSearchParams(window.location.search).get('session') || '';
    const response = await fetch(`/api/plan/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-StudyCheck-Session': session },
      body: JSON.stringify(body || {}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      const detail = data.error || {};
      const error = new Error(detail.message || (typeof data.error === 'string' ? data.error : `计划操作失败（HTTP ${response.status}）`));
      error.code = detail.code || '';
      throw error;
    }
    return data.result;
  }

  function toneColor(tone) {
    if (tone === 'ok') return '#15803d';
    if (tone === 'error') return '#b91c1c';
    if (tone === 'muted') return '#94a3b8';
    return '#b45309';
  }

  function render() {
    const api = core();
    const summary = api.summarize(items);
    if (els.summary) {
      els.summary.textContent = summary.total
        ? `今天 ${summary.total} 项 · 已完成 ${summary.done} 项 · 进度 ${summary.ratio}%`
        : '今天没有安排任务';
    }
    if (els.date && !els.date.textContent) {
      els.date.textContent = new Date().toLocaleDateString('zh-CN');
    }
    if (els.next) {
      const now = new Date();
      const clock = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
      const next = api.nextItem(items, clock);
      els.next.textContent = next ? `下一项：${next.start} ${next.title}` : '今天剩余任务已排完';
    }
    if (!els.list) return;
    if (!items.length) {
      els.list.className = 'empty';
      els.list.innerHTML = '<div class="empty-art">◷</div><h3>今天还没有计划</h3><p>老师按你的课表排好任务并发布后，会出现在这里。点右上角「同步」可手动拉取。</p><div class="empty-actions"><button type="button" class="primary small" data-empty-action="plan-sync">同步计划</button><button type="button" class="secondary small" data-empty-action="guide">看使用指南</button></div>';
      return;
    }
    els.list.className = '';
    els.list.innerHTML = items.map((item) => {
      const view = api.formatItem(item);
      const tone = api.statusTone(view.status);
      const locked = view.status !== 'planned';
      return `
        <article class="panel" style="padding:14px;display:flex;justify-content:space-between;gap:12px;align-items:center;margin-bottom:10px;">
          <div>
            <strong style="font-size:15px;">${escapeHtml(view.time)} · ${escapeHtml(view.title)}</strong>
            <div style="color:#64748b;font-size:13px;margin-top:4px;">
              ${view.minutes} 分钟 ·
              <span style="color:${toneColor(tone)}">${escapeHtml(view.statusLabel)}</span>
            </div>
          </div>
          <div style="display:flex;gap:8px;">
            <button class="secondary small" data-done="${escapeHtml(item.item_id)}" ${locked ? 'disabled' : ''}>完成</button>
            <button class="secondary small" data-skip="${escapeHtml(item.item_id)}" ${locked ? 'disabled' : ''}>跳过</button>
          </div>
        </article>`;
    }).join('');
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /** 本地日期（不能用 toISOString：那是 UTC，东八区早上 8 点前会差一天）。 */
  function todayIso() {
    const now = new Date();
    const pad = (value) => String(value).padStart(2, '0');
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  }

  function setAbsenceStatus(text, tone) {
    if (!els.absenceStatus) return;
    els.absenceStatus.textContent = text || '';
    els.absenceStatus.style.color = toneColor(tone);
  }

  function renderAbsences(list) {
    if (!els.absenceList) return;
    const records = Array.isArray(list) ? list : [];
    if (els.absenceBadge) {
      els.absenceBadge.textContent = records.length ? `已报备 ${records.length} 天` : '无报备';
    }
    if (!records.length) {
      els.absenceList.hidden = true;
      els.absenceList.innerHTML = '';
      return;
    }
    els.absenceList.hidden = false;
    els.absenceList.innerHTML = records.slice(0, 8).map((entry) => {
      const reason = entry.reason ? `｜${escapeHtml(entry.reason)}` : '';
      const moved = entry.moved ? `（已挪 ${entry.moved} 项）` : '';
      return `<li>${escapeHtml(entry.date)}${reason}${moved}</li>`;
    }).join('');
  }

  async function loadAbsences() {
    try {
      renderAbsences(await post('absences', {}));
    } catch (error) {
      // 离线时看不到报备记录不影响主要功能，静默即可。
    }
  }

  async function loadToday() {
    const result = await post('today', {});
    items = result.items || [];
    render();
  }

  async function loadWeek() {
    if (!els.week) return;
    const result = await post('upcoming', { days: 7 });
    const days = result.days || [];
    if (!days.length) {
      els.week.innerHTML = '<p style="margin:0;color:#64748b;">未来 7 天暂无安排。</p>';
      return;
    }
    els.week.innerHTML = days.map((day) => `
      <div style="padding:8px 0;border-top:1px solid #eef2f7;">
        <strong style="font-size:13px;">${escapeHtml(day.date)}</strong>
        <span style="color:#64748b;font-size:12px;"> · ${day.minutes} 分钟</span>
        <div style="color:#475569;font-size:13px;margin-top:2px;">
          ${day.items.map((item) => `${escapeHtml(item.start)} ${escapeHtml(item.title)}`).join('　')}
        </div>
      </div>`).join('');
  }

  async function withBusy(button, task) {
    if (busy) return;
    busy = true;
    const label = button ? button.textContent : '';
    if (button) button.textContent = '处理中…';
    try {
      await task();
    } finally {
      busy = false;
      if (button) button.textContent = label;
    }
  }

  els.list?.addEventListener('click', (event) => {
    const done = event.target.closest('[data-done]');
    const skip = event.target.closest('[data-skip]');
    const button = done || skip;
    if (!button) return;
    const itemId = done ? done.dataset.done : skip.dataset.skip;
    const status = done ? 'done' : 'skipped';
    withBusy(button, async () => {
      try {
        await post('item-status', { item_id: itemId, status });
        items = items.map((item) => (item.item_id === itemId ? { ...item, status } : item));
        render();
        setStatus(status === 'done' ? '已标记完成。' : '已跳过这一项。', 'ok');
      } catch (error) {
        setStatus(error.message, 'error');
      }
    });
  });

  // 报备：默认填今天；补课默认填最近的周日，省得学生自己算。
  if (els.absenceDate && !els.absenceDate.value) {
    els.absenceDate.value = todayIso();
  }
  if (els.fillSundayDate && !els.fillSundayDate.value) {
    const api = core();
    els.fillSundayDate.value = api.nextSunday ? api.nextSunday(todayIso()) : '';
  }

  els.absenceSubmit?.addEventListener('click', () => withBusy(els.absenceSubmit, async () => {
    const api = core();
    const dates = api.absenceDates
      ? api.absenceDates(els.absenceDate.value, els.absenceUntil.value)
      : [els.absenceDate.value];
    if (!dates.length) {
      setAbsenceStatus('请先选择要报备的日期。', 'error');
      return;
    }
    setAbsenceStatus('正在报备并重排…', 'muted');
    try {
      const result = await post('absence', {
        dates: dates,
        reason: els.absenceReason ? els.absenceReason.value : '',
      });
      const summary = api.summarizeAbsence ? api.summarizeAbsence(result) : { text: '已报备。', tone: 'ok' };
      setAbsenceStatus(summary.text, summary.tone);
      renderAbsences(result.absences);
      await loadToday();
      loadWeek().catch(() => {});
    } catch (error) {
      setAbsenceStatus(error.message, 'error');
    }
  }));

  els.fillSundaySubmit?.addEventListener('click', () => withBusy(els.fillSundaySubmit, async () => {
    const api = core();
    const date = els.fillSundayDate ? els.fillSundayDate.value : '';
    if (!date) {
      if (els.fillSundayStatus) els.fillSundayStatus.textContent = '请选择补课日期。';
      return;
    }
    if (api.isSunday && !api.isSunday(date)) {
      // 前端先拦一次：默认不排周日，只有明确选周日才是「补课」。
      if (els.fillSundayStatus) {
        els.fillSundayStatus.textContent = '只能选周日。周日是留给你休息的，想补再自己挑。';
        els.fillSundayStatus.style.color = '#b91c1c';
      }
      return;
    }
    try {
      const result = await post('fill-sunday', { date });
      const summary = api.summarizeFillSunday ? api.summarizeFillSunday(result) : { text: '已处理。', tone: 'ok' };
      if (els.fillSundayStatus) {
        els.fillSundayStatus.textContent = summary.text;
        els.fillSundayStatus.style.color = toneColor(summary.tone);
      }
      await loadToday();
      loadWeek().catch(() => {});
    } catch (error) {
      if (els.fillSundayStatus) {
        els.fillSundayStatus.textContent = error.message;
        els.fillSundayStatus.style.color = '#b91c1c';
      }
    }
  }));

  els.sync?.addEventListener('click', () => withBusy(els.sync, async () => {
    setStatus('正在从云端同步计划…', '');
    try {
      const result = await post('sync', {});
      const fresh = result.new_batches || [];
      if (fresh.length) {
        // 老师刚发的方案要直接说清楚是哪一份，别让学生自己发现清单变了。
        setStatus(`老师发布了「${fresh[0].title}」，共 ${fresh[0].item_count} 个时段。`, 'ok');
      } else {
        setStatus(`已同步 ${(result.items || []).length} 项。`, 'ok');
      }
      await loadToday();
      await loadWeek();
    } catch (error) {
      setStatus(error.message, 'error');
    }
  }));

  /* 智能排档（课表真机 UI）：只读后端按课表排好的任务与时段。
     时长一律标“估算”——后端给的是推算值，不是承诺。没导入课表时
     后端排不出东西，这里只显示提示，不编任务。 */
  function renderSmartPlan(data) {
    if (!els.smartPlan) return;
    const tasks = Array.isArray(data.tasks) ? data.tasks : [];
    const plan = Array.isArray(data.plan) ? data.plan : [];
    const unscheduled = Array.isArray(data.unscheduled) ? data.unscheduled : [];
    if (!tasks.length && !plan.length) {
      if (els.smartPlanBadge) els.smartPlanBadge.textContent = '未排档';
      els.smartPlan.innerHTML = '<div class="empty"><div class="empty-art">◷</div><h3>还没有智能排档</h3><p>老师按你的课表排好任务后会出现在这里。还没导入课表时排不出东西，先去「我的课表」确认课表。</p></div>';
      return;
    }
    if (els.smartPlanBadge) {
      els.smartPlanBadge.textContent = `已排 ${tasks.length} 项`;
    }
    const basisLabel = (task) => {
      const basis = String(task.estimate_basis || '');
      if (basis === 'video_duration') return '按视频时长估算';
      if (basis === 'historical') return '按过往用时估算';
      if (basis === 'default') return '按默认时长估算';
      return basis ? `估算（${escapeHtml(basis)}）` : '估算';
    };
    const taskRows = tasks.map((task) => {
      const deadline = task.deadline ? ` · 截止 ${escapeHtml(task.deadline)}` : '';
      const status = task.status ? ` · ${escapeHtml(task.status)}` : '';
      return `<div style="padding:8px 0;border-top:1px solid #eef2f7;">
        <strong style="font-size:13px;">${escapeHtml(task.title || task.course || '未命名任务')}</strong>
        <div style="color:#64748b;font-size:13px;margin-top:2px;">${Number(task.minutes) || 0} 分钟（${basisLabel(task)}）${deadline}${status}</div>
      </div>`;
    }).join('');
    const planRows = plan.map((day) => {
      const items = Array.isArray(day.items) ? day.items : [];
      if (!items.length) return '';
      const label = day.date || day.weekday || '';
      return `<div style="padding:8px 0;border-top:1px solid #eef2f7;">
        <strong style="font-size:13px;">${escapeHtml(label)}</strong>
        <span style="color:#64748b;font-size:12px;"> · ${Number(day.minutes) || 0} 分钟（估算）</span>
        <div style="color:#475569;font-size:13px;margin-top:2px;">
          ${items.map((item) => `${escapeHtml(item.start || '')}${item.end ? `–${escapeHtml(item.end)}` : ''} ${escapeHtml(item.title || '')}`).join('　')}
        </div>
      </div>`;
    }).join('');
    const unscheduledBlock = unscheduled.length
      ? `<p style="margin:10px 0 0;color:#b45309;font-size:13px;">没排上的 ${unscheduled.length} 项：${unscheduled.map((item) => `${escapeHtml(item.title || '')}（${escapeHtml(item.reason || '课表里没空')})`).join('；')}</p>`
      : '';
    els.smartPlan.innerHTML = `${taskRows}${planRows}${unscheduledBlock}`;
  }

  async function loadSmartPlan() {
    if (!els.smartPlan) return;
    try {
      const session = new URLSearchParams(window.location.search).get('session') || '';
      const response = await fetch('/api/student/smart-plan', { headers: { 'X-StudyCheck-Session': session } });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) {
        const message = (data && data.error) || '读取智能排档失败。';
        if (els.smartPlanStatus) els.smartPlanStatus.textContent = typeof message === 'string' ? message : '读取智能排档失败。';
        return;
      }
      renderSmartPlan(data.result || {});
      if (els.smartPlanStatus) els.smartPlanStatus.textContent = '';
    } catch (error) {
      if (els.smartPlanStatus) els.smartPlanStatus.textContent = '离线，暂时读不到智能排档。';
    }
  }

  nav.addEventListener('click', async () => {
    try {
      await loadToday();
      loadWeek().catch(() => {});
      loadSmartPlan();
      loadAbsences();
      const summary = await post('upcoming', { days: 7 });
      if (!summary.days || !summary.days.length) {
        setStatus('本地还没有计划，点右上角「同步」拉取。', '');
      }
    } catch (error) {
      setStatus(error.message, 'error');
    }
  });

  window.addEventListener('studycheck:cloud-synced', () => {
    loadToday().catch((error) => setStatus(error.message, 'error'));
    loadWeek().catch(() => {});
  });

  render();
})();
