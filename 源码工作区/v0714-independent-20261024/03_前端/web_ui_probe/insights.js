(() => {
  const button = document.querySelector('.insights-nav');
  const refresh = document.querySelector('#insightsRefresh');
  if (!button || !refresh) return;
  let loading = false;
  let requestId = 0;
  const labels = {on_time:'按时完成',late:'超期提交',missed:'未按时提交',incomplete:'视频未完成',pending:'待核实',ongoing:'进行中',unset:'未设置截止'};
  const set = (id, value) => { document.getElementById(id).textContent = value; };
  const date = value => {
    const parsed = value ? new Date(value) : null;
    return parsed && !Number.isNaN(parsed.getTime()) ? parsed.toLocaleString('zh-CN', {hour12:false}) : '未设置';
  };
  function paragraph(text) { const node = document.createElement('p'); node.textContent = text; return node; }
  async function load() {
    if (loading) return;
    loading = true;
    const id = ++requestId;
    refresh.disabled = true;
    refresh.textContent = '正在核验…';
    set('insightsSummary', '正在读取服务端提交与观看记录…');
    try {
      const response = await api('/api/learning/insights', {}, 18000);
      const data = response.data;
      if (!data || !Array.isArray(data.tasks)) throw new Error('分析数据暂时不可用。');
      if (id !== requestId) return;
      set('insightsGreeting', `${data.student_name || '同学'}，这是你的学习节奏。`);
      set('insightsRate', data.rate == null ? (data.pending_count ? '待核实' : '未设置') : `${data.rate}%`);
      set('insightsDenominator', `按 ${data.eligible_count || 0} 项已到期或已提交任务计算`);
      set('insightsOnTime', `${data.on_time_count || 0} 项`);
      set('insightsPending', `${data.pending_count || 0} 项`);
      set('insightsSummary', data.pending_count ? '部分记录仍待核实，证据齐全后再展示按时率。' : data.task_count ? '按服务端记录核验，个人延期已纳入。' : '老师尚未为你配置可统计的任务。');
      set('insightsUpdated', `更新于 ${date(data.generated_at)}`);
      set('insightsSource', '服务端核验');
      const list = document.getElementById('insightsTasks'); list.replaceChildren();
      if (!data.tasks.length) list.append(paragraph('暂时没有可分析的任务。请先同步老师发布的作业；已导入的个人任务需由老师配置名单和截止时间。'));
      for (const task of data.tasks) {
        const row = document.createElement('article'); row.className = 'insights-task';
        const body = document.createElement('div');
        const title = document.createElement('h3'); title.textContent = task.title; body.append(title);
        body.append(paragraph(`${task.deadline_source === 'personal' ? '你的个人截止' : '截止时间'}：${date(task.deadline_at)}`));
        if (task.received_at) body.append(paragraph(`服务端收件：${date(task.received_at)}`));
        body.append(paragraph(task.detail || '等待核验'));
        const tag = document.createElement('span'); tag.className = 'insights-tag'; tag.dataset.status = task.status; tag.textContent = labels[task.status] || '待核实';
        row.append(body, tag); list.append(row);
      }
    } catch (error) {
      ['insightsRate','insightsOnTime','insightsPending'].forEach(id => set(id,'—'));
      set('insightsSource','暂未连接'); set('insightsUpdated','本次刷新未完成');
      set('insightsSummary','暂时无法获取分析，学习与提交可以继续。');
      const message = paragraph(error.message || '请检查网络后重试。'); message.className = 'insights-error';
      document.getElementById('insightsTasks').replaceChildren(message);
    } finally { loading=false; refresh.disabled=false; refresh.textContent='刷新分析'; }
  }
  button.addEventListener('click',load);
  refresh.addEventListener('click',load);
})();
