const root = document.documentElement;
const toast = document.querySelector('#toast');
const dialog = document.querySelector('#themeDialog');
const infoDialog = document.querySelector('#infoDialog');
const homeworkDialog = document.querySelector('#homeworkDialog');
const identityDialog = document.querySelector('#identityDialog');
const headerLily = document.querySelector('.header-lily');
const sessionToken = new URLSearchParams(window.location.search).get('session') || '';
// v0.7.10：开发环境标识默认隐藏（曾以 fixed 悬浮遮挡右下角检查状态）。
// 仅调试模式显示：URL 带 ?debug=1，或 localStorage.studycheck.devBanner === '1'。
const devBanner = document.querySelector('#moduleDevBanner');
const devBannerEnabled = (() => {
  try {
    if (new URLSearchParams(window.location.search).has('debug')) return true;
    return window.localStorage.getItem('studycheck.devBanner') === '1';
  } catch { return false; }
})();
if (devBanner) devBanner.hidden = !devBannerEnabled;
let currentData = null;
let calendarCursor = new Date();
let studyActivity = new Map();
let homeworkDirty = false;
let homeworkDraftTimer = null;
let identityRequired = false;
let downloadRunning = false;
let downloadStartedAt = 0;
let downloadProgress = { done: 0, total: 0, currentMb: 0 };

// D8：把下载任务消息整理成「下载进度：已完成 X/Y · 预计剩余 … · 当前条已下载 X MB」。
// 课程进度（#progressPercent，按已完成视频数算）与下载进度（本条）刻意分成两栏，
// 避免学生把「下载了 3/200」误读成「课程学完 3/200」。
function formatDownloadStatus(message) {
  const text = String(message || '').trim();
  const countMatch = text.match(/\[(\d+)\s*\/\s*(\d+)\]/)
    || text.match(/(?:已完成|正在下载|进度)\D{0,6}(\d+)\s*\/\s*(\d+)/);
  if (countMatch) {
    const index = Number(countMatch[1]);
    const total = Number(countMatch[2]);
    downloadProgress.done = Math.max(0, index - 1);
    if (total > 0) downloadProgress.total = total;
  } else if (downloadProgress.total && /已完成/.test(text)) {
    const doneMatch = text.match(/已完成\D{0,6}(\d+)/);
    if (doneMatch) downloadProgress.done = Number(doneMatch[1]);
  }
  const mbMatch = text.match(/(?:已下载|下载中)\D{0,4}([\d.]+)\s*(MB|GB|KB)/i);
  if (mbMatch) {
    const unit = mbMatch[2].toUpperCase();
    const value = Number(mbMatch[1]) * (unit === 'GB' ? 1024 : unit === 'KB' ? 1 / 1024 : 1);
    downloadProgress.currentMb = Math.round(value * 10) / 10;
  }
  const done = downloadProgress.done;
  const total = downloadProgress.total;
  const parts = [];
  if (total > 0) {
    parts.push(`已完成 ${Math.min(done, total)}/${total}`);
    const elapsed = downloadStartedAt ? (Date.now() - downloadStartedAt) / 1000 : 0;
    if (done >= 3 && elapsed > 0) {
      const remain = Math.max(0, Math.round((elapsed / done) * (total - done)));
      parts.push(`预计剩余 ${remain >= 60 ? `${Math.floor(remain / 60)} 分 ${remain % 60} 秒` : `${remain} 秒`}`);
    } else {
      parts.push('预计剩余 计算中…');
    }
  }
  if (downloadProgress.currentMb > 0) parts.push(`当前条已下载 ${downloadProgress.currentMb} MB（本条）`);
  if (!parts.length) return `下载进度：${text || '正在准备下载…'}`;
  return `下载进度：${parts.join(' · ')}${text ? `｜${text}` : ''}`;
}
let offlineFlushRunning = false;
let assignmentSyncRunning = false;

function emitLearningEvent(name, detail = {}) {
  window.dispatchEvent(new CustomEvent(name, {detail, bubbles: false}));
}

function homeworkDraftKey(itemId) { return `studycheck-homework-draft:${String(itemId || '')}`; }
function readHomeworkDraft(itemId) {
  try { const value = JSON.parse(localStorage.getItem(homeworkDraftKey(itemId)) || 'null'); return value && typeof value === 'object' ? value : null; }
  catch { return null; }
}
function writeHomeworkDraft(form) {
  const answers = {};
  form.querySelectorAll('[data-homework-key]').forEach(field => { answers[field.dataset.homeworkKey] = field.value; });
  try { localStorage.setItem(homeworkDraftKey(form.dataset.itemId), JSON.stringify({answers, saved_at: new Date().toISOString()})); } catch { /* storage may be unavailable */ }
}

function hexToRgb(hex) {
  const value = hex.replace('#', '');
  return `${parseInt(value.slice(0,2),16)},${parseInt(value.slice(2,4),16)},${parseInt(value.slice(4,6),16)}`;
}

const customThemes = (() => {
  try { return JSON.parse(localStorage.getItem('studycheck-custom-themes') || '{}') || {}; }
  catch { return {}; }
})();
const isCustomTheme = theme => theme === 'custom1' || theme === 'custom2';
function paintAccent(color) {
  root.style.setProperty('--accent', color);
  root.style.setProperty('--accent-rgb', hexToRgb(color));
}
function setAccent(color) {
  if (isCustomTheme(root.dataset.theme)) return;
  paintAccent(color);
  localStorage.setItem('studycheck-accent', color);
  localStorage.setItem(`studycheck-accent:${root.dataset.theme || 'lily'}`, color);
  document.querySelector('#colorPicker').value = color;
}

// v0.6.0：v0.4.8 的两套经典主题并入新版主题系统，与花漾玻璃主题并存。
const LEGACY_THEMES = {classic:'经典樱花', indigo:'经典靛蓝'};
const THEME_DEFAULT_ACCENTS = {lily:'#e0d0d8', paris:'#686868', classic:'#e66f9e', indigo:'#7259e8'};
function isLegacyTheme(theme) { return Object.prototype.hasOwnProperty.call(LEGACY_THEMES, theme); }
function setTheme(theme) {
  const legacy = isLegacyTheme(theme);
  theme = isCustomTheme(theme) ? theme : legacy ? theme : theme === 'dark' || theme === 'paris' ? 'paris' : 'lily';
  root.dataset.theme = theme;
  localStorage.setItem('studycheck-theme', theme);
  headerLily.hidden = theme !== 'lily';
  const custom = isCustomTheme(theme);
  const entry = customThemes[theme] || {};
  const name = custom ? entry.name || `待定主题${theme.slice(-1)}` : theme === 'paris' ? '忧郁巴黎' : LEGACY_THEMES[theme] || '粉百合';
  const shortcut = document.querySelector('#topThemeButton');
  shortcut.replaceChildren(Object.assign(document.createElement('span'), {textContent:'◐'}), document.createTextNode(name));
  root.style.setProperty('--custom-background', entry.image ? `url("${entry.image}")` : 'none');
  document.querySelectorAll('[data-color], #colorPicker').forEach(control => { control.disabled = custom || legacy; });
  document.querySelector('#customThemeEditor').hidden = !custom;
  document.querySelector('#customThemeName').value = custom ? name : '';
  const savedThemeAccent = localStorage.getItem(`studycheck-accent:${theme}`);
  const activeAccent = custom ? '#707070' : savedThemeAccent || THEME_DEFAULT_ACCENTS[theme] || '#e0d0d8';
  if (legacy) {
    // 经典主题的强调色由样式表固定，避免被历史自定义色覆盖导致观感不一致。
    root.style.removeProperty('--accent');
    root.style.removeProperty('--accent-rgb');
  } else {
    paintAccent(activeAccent);
    document.querySelector('#colorPicker').value = activeAccent;
  }
  if (custom) applyCustomGlass(theme);
  document.querySelectorAll('.mode-card').forEach(button => {
    button.classList.toggle('selected', button.dataset.theme === theme);
  });
}

function showToast(message, durationMs) {
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.remove('show'), durationMs || 2200);
}

function formatMinutes(seconds) {
  const minutes = Math.floor(Number(seconds || 0) / 60);
  if (minutes < 60) return `${minutes} 分钟`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

function courseRowsHtml(items) {
  return items.map(item => `
    <div class="course-row" data-item-id="${String(item.id).replaceAll('"', '&quot;')}">
      <span class="course-row-index">${item.index || '—'}</span>
      <div><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(item.day_label)} · 已学习 ${Math.round(item.watch_ratio * 100)}%</small></div>
      <button class="course-state ${item.completed ? '' : 'pending'}" data-play-item="${String(item.id).replaceAll('"', '&quot;')}">${item.completed ? '再次学习' : (item.no_video ? '填写作业' : (item.online ? '在线学习' : (item.downloaded ? '播放并作业' : '待下载')))}</button>
    </div>`).join('');
}

function renderCourseItems(items) {
  ['#courseList', '#tasksCourseList'].forEach(selector => {
    const container = document.querySelector(selector);
    if (!items.length) return;
    container.className = 'course-rows';
    container.innerHTML = courseRowsHtml(items);
  });
}

function showInfo(title, content, htmlContent) {
  document.querySelector('#infoDialogTitle').textContent = title;
  const node = document.querySelector('#infoDialogContent');
  if (htmlContent) node.innerHTML = htmlContent;
  else node.textContent = content || '暂无内容。';
  infoDialog.showModal();
}

/* 附件预览与删除 */
function decodeBase64Text(value) {
  try { return decodeURIComponent(escape(atob(value || ''))); }
  catch { return ''; }
}

async function previewAttachment(button) {
  const itemId = document.querySelector('#homeworkForm').dataset.itemId;
  const query = new URLSearchParams({
    item_id: itemId,
    field_key: button.dataset.attachPreview || '',
    saved_path: button.dataset.attachPath || ''
  });
  try {
    const payload = await api(`/api/homework/attachment/preview?${query}`);
    const result = payload.result;
    const isImage = String(result.content_type || '').startsWith('image/');
    const html = isImage
      ? `<div style="text-align:center"><img src="data:${escapeHtml(result.content_type)};base64,${result.content_base64}" alt="${escapeHtml(result.file_name)}" style="max-width:100%;max-height:58vh;border-radius:10px"><p style="margin-top:10px">${escapeHtml(result.file_name)} · ${result.size} 字节</p></div>`
      : `<p>${escapeHtml(result.file_name)} · ${result.size} 字节</p><hr><pre style="white-space:pre-wrap;word-break:break-all">${escapeHtml(decodeBase64Text(result.content_base64).slice(0, 4000))}</pre>`;
    showInfo('附件预览', '', html);
  } catch (error) { showToast(error.message); }
}

async function deleteAttachment(button) {
  const confirmed = await showConfirm('删除附件', '<p>删除后需要重新上传。确定删除这个附件吗？</p>', '确认删除');
  if (!confirmed) return;
  try {
    await api('/api/homework/attachment/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        item_id: document.querySelector('#homeworkForm').dataset.itemId,
        field_key: button.dataset.attachDelete || '',
        saved_path: button.dataset.attachPath || ''
      })
    });
    showToast('附件已删除');
    await openHomework(document.querySelector('#homeworkForm').dataset.itemId);
  } catch (error) { showToast(error.message); }
}

async function fetchWithTimeout(path, options = {}, timeoutMs = 30000) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await window.fetch(path, {...options, signal: controller.signal});
  } catch (error) {
    if (error?.name === 'AbortError') throw new Error('操作等待超时，请稍后重试。');
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}

async function api(path, options = {}, timeoutMs = 30000) {
  const headers = {...(options.headers || {}), 'X-StudyCheck-Session': sessionToken};
  const response = await fetchWithTimeout(path, {...options, headers, cache: 'no-store'}, timeoutMs);
  let payload;
  try { payload = await response.json(); }
  catch { throw new Error(response.status >= 500 ? '本地业务层暂时不可用，请稍后重试。' : '服务返回格式异常，请重试。'); }
  if (!response.ok || !payload.ok) throw new Error(payload.error || '操作失败');
  return payload;
}

function openIdentityDialog(profile = {}) {
  document.querySelector('#identityStudentName').value = profile.student_name || '';
  document.querySelector('#identitySchoolName').value = profile.school_name || '';
  document.querySelector('#identityRecoveryCode').value = profile.recovery_code || '';
  document.querySelector('#identityError').textContent = '';
  document.querySelector('#identityCancelButton').hidden = identityRequired;
  if (!identityDialog.open) identityDialog.showModal();
  requestAnimationFrame(() => document.querySelector('#identityStudentName').focus());
}

async function saveIdentity(studentName, schoolName, recoveryCode = '') {
  const result = await api('/api/profile', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({student_name: studentName.trim(), school_name: schoolName.trim(), recovery_code: recoveryCode.trim()}),
  });
  identityRequired = false;
  return result;
}

function renderDays(days) {
  const select = document.querySelector('#daySelect');
  const previous = String(select.value || '');
  select.innerHTML = days.length
    ? '<option value="">请选择具体学习日</option>' + days.map(day => `<option value="${escapeHtml(day.key)}">${escapeHtml(day.label)}</option>`).join('')
    : '<option value="">请先导入任务</option>';
  if ([...select.options].some(option => option.value === previous)) select.value = previous;
}

function renderSelfCheckVideos(dayKey) {
  const select = document.querySelector('#selfCheckVideoSelect');
  if (!select) return;
  const previous = String(select.value || '');
  const items = Array.isArray(currentData?.course?.items) ? currentData.course.items : [];
  const videos = items.filter(item => String(item.day_key || '') === String(dayKey || ''));
  select.innerHTML = videos.length
    ? '<option value="">请选择本次自查的视频作业</option>' + videos.map(item => {
        const status = String(item.homework_status || '') === 'not_started' ? '（尚未保存作业）' : '';
        return `<option value="${escapeHtml(item.id)}">${escapeHtml(item.title)}${status}</option>`;
      }).join('')
    : '<option value="">该学习日没有可选视频</option>';
  if ([...select.options].some(option => option.value === previous)) select.value = previous;
}

/* ===== 作业与智能自查板块新增能力 ===== */

/* 1) 本地草稿：自动恢复，不再用原生确认框打断填写 */
let homeworkServerAnswers = {};

function draftAgeText(iso) {
  if (!iso) return '未知时间';
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (!Number.isFinite(minutes)) return '未知时间';
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}

function restoreHomeworkDraft(form) {
  homeworkServerAnswers = {};
  form.querySelectorAll('[data-homework-key]').forEach(field => {
    homeworkServerAnswers[field.dataset.homeworkKey] = field.value;
  });
  const draft = readHomeworkDraft(form.dataset.itemId);
  if (!draft || !draft.answers || !Object.keys(draft.answers).length) return;
  document.querySelectorAll('#homeworkFields [data-homework-key]').forEach(field => {
    if (draft.answers[field.dataset.homeworkKey] != null) field.value = draft.answers[field.dataset.homeworkKey];
  });
  homeworkDirty = true;
  const banner = document.createElement('div');
  banner.className = 'draft-banner';
  banner.innerHTML = `<span>已自动恢复 <b>${escapeHtml(draftAgeText(draft.saved_at))}</b> 的本地草稿。</span>`;
  const revert = document.createElement('button');
  revert.type = 'button';
  revert.className = 'text-button';
  revert.textContent = '还原为已保存版本';
  revert.addEventListener('click', () => {
    form.querySelectorAll('[data-homework-key]').forEach(field => {
      field.value = homeworkServerAnswers[field.dataset.homeworkKey] || '';
    });
    homeworkDirty = false;
    banner.remove();
    showToast('已还原为上次保存的内容');
  });
  banner.appendChild(revert);
  document.querySelector('#homeworkFields').prepend(banner);
}

/* 2) 提交前达标清单 + 作业截止时间 */
let readinessCache = null;
let readinessError = '';
let answerWindowState = null;
let answerWindowTimer = null;

function ensureAnswerWindowBadge() {
  // index.html 里已有 #answerWindowBadge（SUBMIT SCOPE 标题栏），
  // 找不到时才兜底动态补一个，避免旧模板下倒计时无处显示。
  const existing = document.querySelector('#answerWindowBadge');
  if (existing) return existing;
  const anchor = document.querySelector('#deadlineBadge');
  const head = anchor ? anchor.parentElement : null;
  if (!head) return null;
  const badge = document.createElement('span');
  badge.id = 'answerWindowBadge';
  badge.className = 'badge';
  badge.hidden = true;
  head.appendChild(badge);
  return badge;
}

function paintAnswerWindow() {
  const badge = ensureAnswerWindowBadge();
  if (!badge) return;
  const windows = Array.isArray(answerWindowState) ? answerWindowState.filter(item => item && item.enabled && item.expires_at) : [];
  if (!windows.length) {
    badge.hidden = true;
    return;
  }
  const active = windows.filter(item => Number(item.expires_at) > Date.now() / 1000);
  badge.hidden = false;
  if (!active.length) {
    badge.textContent = `${windows.length} 个视频作答已结束`;
    badge.className = 'badge deadline-over';
    badge.title = '已结束的视频不能修改答案；已保存答案仍可参加按天自查。';
    return;
  }
  const nearest = active.reduce((a, b) => Number(a.expires_at) < Number(b.expires_at) ? a : b);
  const remaining = Math.max(0, Math.round(Number(nearest.expires_at) - Date.now() / 1000));
  badge.textContent = `${active.length} 个视频作答中｜最近剩余 ${Math.floor(remaining / 60)} 分 ${String(remaining % 60).padStart(2, '0')} 秒`;
  badge.className = `badge ${remaining <= 300 ? 'deadline-warn' : 'deadline-ok'}`;
  badge.title = `${nearest.title || nearest.video_id || '视频'}：观看核验后单独计时，视频学习时间不计入作答时限。`;
}

function renderAnswerWindow(windows) {
  answerWindowState = Array.isArray(windows) ? windows : (windows ? [windows] : []);
  paintAnswerWindow();
  if (!answerWindowTimer) answerWindowTimer = setInterval(paintAnswerWindow, 1000);
}

function renderReadinessError(message) {
  readinessError = String(message || '未知错误');
  const panel = document.querySelector('#readinessPanel');
  if (!panel) return;
  panel.hidden = false;
  const summary = document.querySelector('#readinessSummary');
  summary.textContent = '读取失败';
  summary.className = 'blocked';
  document.querySelector('#readinessList').innerHTML =
    `<li class="fail"><span class="readiness-mark">!</span><span>提交条件读取失败<small>${escapeHtml(readinessError)}</small></span></li>`;
  document.querySelector('#readinessDetail').innerHTML =
    '<p>请先确认已导入任务并选中具体学习日；如果仍然失败，请查看「最近运行日志」定位原因。</p>';
  renderAnswerWindow(null);
}

async function loadReadiness(dayKey, videoId = '') {
  const panel = document.querySelector('#readinessPanel');
  const badge = document.querySelector('#deadlineBadge');
  readinessError = '';
  if (!dayKey) {
    panel.hidden = true;
    badge.textContent = '未设置截止时间';
    badge.className = 'badge';
    readinessCache = null;
    renderAnswerWindow(null);
    return null;
  }
  try {
    // 虚拟机的动态磁盘/安全扫描会让首次读取慢于实机。后端已改为
    // 只读缓存，这里仍为该项操作保留 90 秒的虚拟机容忍，不影响其他 API。
    const query = new URLSearchParams({day_key: dayKey});
    if (videoId) query.set('video_id', videoId);
    const payload = await api(`/api/submit-readiness?${query.toString()}`, {}, 90000);
    readinessCache = payload.result;
    renderReadiness(readinessCache);
    return readinessCache;
  } catch (error) {
    // 之前这里静默 return null，界面只能显示一句通用提示、面板还是空的，
    // 学生根本不知道卡在哪。现在把服务端给的真实原因显示出来。
    readinessCache = null;
    renderReadinessError(error && error.message ? error.message : '未知错误');
    return null;
  }
}


function renderReadiness(data) {
  const panel = document.querySelector('#readinessPanel');
  panel.hidden = false;
  const blocked = !data.ready;
  const summary = document.querySelector('#readinessSummary');
  const summaryBits = [];
  const submittedCount = Number(data.submitted_video_count || 0);
  if (blocked) summaryBits.push(submittedCount ? `${(data.checks || []).filter(item => !item.passed).length} 项待处理` : '还没有可提交的作业');
  else summaryBits.push(submittedCount ? `本次提交 ${submittedCount} 个视频，可随时提交` : '已满足全部条件');
  // 作答窗口过期只是 warn：答案只读，不挡自查/提交（v0.7.11）。
  const warnings = Array.isArray(data.warnings) ? data.warnings : [];
  if (warnings.length) summaryBits.push(`${warnings.length} 项提醒`);
  summary.textContent = summaryBits.join('｜');
  summary.className = blocked ? 'blocked' : '';
  const checkRows = (data.checks || []).map(item =>
    `<li class="${item.passed ? 'pass' : 'fail'}"><span class="readiness-mark">${item.passed ? '✓' : '!'}</span><span>${escapeHtml(item.label)}<small>${escapeHtml(item.detail)}</small></span></li>`
  );
  const warnRows = warnings.map(item =>
    `<li class="pass warn"><span class="readiness-mark">!</span><span>${escapeHtml(item.label)}<small>${escapeHtml(item.detail)}</small></span></li>`
  );
  document.querySelector('#readinessList').innerHTML = checkRows.concat(warnRows).join('');
  const detailLines = (data.per_item || []).map(item => {
    const bits = [];
    if (item.missing_fields && item.missing_fields.length) bits.push('缺题：' + item.missing_fields.join('、'));
    if (item.watch && !item.watch.ok) bits.push('观看：' + item.watch.detail);
    if (!item.attachments_ok) bits.push('附件：' + (item.attachment_problems || []).join('、'));
    return `<p><strong>${escapeHtml(item.video)}</strong><br>${bits.length ? escapeHtml(bits.join('｜')) : '已完成'}</p>`;
  });
  if (Number(data.generic_field_count || 0) > 0) {
    detailLines.unshift(`<p class="readiness-note">全课程通用题目 ${data.generic_field_count} 道（${(data.generic_labels || []).map(escapeHtml).join('、')}）：这些题没有和某个学习日绑定，每一天提交都会要求填写。</p>`);
  }
  document.querySelector('#readinessDetail').innerHTML = detailLines.join('') || '<p>暂无明细。</p>';
  renderDeadlineBadge(data.deadline);
  renderAnswerWindow(data.answer_windows || []);
}

function renderDeadlineBadge(deadline) {
  const badge = document.querySelector('#deadlineBadge');
  if (!deadline || !deadline.enabled) {
    badge.textContent = '未设置截止时间';
    badge.className = 'badge';
    return;
  }
  badge.textContent = `截止 ${deadline.deadline_text}｜${deadline.remaining_text}`;
  badge.className = `badge ${deadline.overdue ? 'deadline-over' : (deadline.warning ? 'deadline-warn' : 'deadline-ok')}`;
}

function readinessDayScopeText(data) {
  const total = Number(data.course_field_count || 0);
  const generic = Number(data.generic_field_count || 0);
  const required = Number(data.required_field_count || 0);
  const submitted = Number(data.submitted_video_count || 0);
  const skipped = Number(data.skipped_video_count || 0);
  let text = `${data.day_label}：共 ${data.video_count} 个视频，本次已做 ${submitted} 个（做几个交几个）；已完成视频含必填 ${required} 道（全课程 ${total} 道）。`;
  if (skipped > 0) {
    text += ` 其余 ${skipped} 个本次未提交，不算缺交，做完可再交。`;
  }
  if (generic > 0 && total > 0) {
    text += ` 其中 ${generic} 道无法归属到具体学习日，按全课程通用题处理。`;
  }
  return text;
}

function readinessText(data) {
  const lines = [
    readinessDayScopeText(data),
    ''
  ];
  (data.checks || []).forEach(item => { lines.push(`${item.passed ? '✓' : '!'} ${item.label}：${item.detail}`); });
  if (data.deadline && data.deadline.enabled) {
    lines.push('', `截止时间 ${data.deadline.deadline_text}，${data.deadline.remaining_text}`);
  }
  return lines.join('\n');
}

/* 3) 提交前确认对话框（替代原生 confirm） */
function showConfirm(title, bodyHtml, okText) {
  return new Promise(resolve => {
    const dialogNode = document.querySelector('#confirmDialog');
    document.querySelector('#confirmDialogTitle').textContent = title;
    document.querySelector('#confirmDialogBody').innerHTML = bodyHtml || '';
    const okButton = document.querySelector('#confirmOkButton');
    const cancelButton = document.querySelector('#confirmCancelButton');
    okButton.textContent = okText || '继续';
    let settled = false;
    const finish = value => {
      if (settled) return;
      settled = true;
      okButton.removeEventListener('click', onOk);
      cancelButton.removeEventListener('click', onCancel);
      dialogNode.removeEventListener('close', onClose);
      if (dialogNode.open) dialogNode.close();
      resolve(value);
    };
    function onOk() { finish(true); }
    function onCancel() { finish(false); }
    function onClose() { finish(false); }
    okButton.addEventListener('click', onOk);
    cancelButton.addEventListener('click', onCancel);
    dialogNode.addEventListener('close', onClose);
    if (!dialogNode.open) dialogNode.showModal();
  });
}

/* 4) 自查五态：每一态都给出下一步该做什么 */
const SELF_CHECK_STATES = {
  passed: { label: '自查通过', hint: '可以继续提交云端，最终成绩以教师确认为准。' },
  warning: { label: '自查基本通过', hint: '还有可改进项，建议修改后重新自查。' },
  failed: { label: '自查未通过', hint: '请根据下方问题修改作业后重新自查。' },
  error: { label: '自查执行出错', hint: '通常是 Codex 环境或网络问题，可以直接重试。' },
  needs_manual_review: { label: '需人工复核', hint: '自查无法自动判定，已保留本地记录等待教师确认。' }
};

const ISSUE_EXPLAIN = {
  codex_missing: ['环境', '本机没有找到 Codex CLI，自查没法真正跑起来。点“检测 Codex”或“修复 Codex”后再试。'],
  codex_launch_failed: ['环境', 'Codex CLI 启动失败。通常是安装不完整或路径没进 PATH，点“修复 Codex”重装一次。'],
  codex_auth_required: ['环境', 'Codex 需要登录授权。先在终端跑一次 codex login，完成后再自查。'],
  network_timeout: ['环境', '自查超时。可能是网络慢或本次内容太长，稍等一会儿重试。'],
  cancelled: ['环境', '本次自查被取消，没有产生结论。重新点击自查即可。'],
  schema_or_output_failed: ['环境', 'AI 返回的结果格式不符合约定，没能解析。重试一次；反复出现请报告这个问题。'],
  stale_review_result: ['数据', '作业在你自查期间又被改过了，这次的旧结论已作废。请基于最新作业重新自查。'],
  answers: ['内容', '还有题目的答案没填，或者填得太短。补完再提交。'],
  watch: ['内容', '有视频的观看时长没达标。看完后再提交。'],
  attachments: ['内容', '有题目要求附文件但没上传。补传附件。'],
  deadline: ['时间', '已超过作业截止时间。系统仍允许提交，但会标记为逾期。'],
  DETAIL_MISSING: ['内容', '答案缺少具体细节或例子，补上一个实际例子更容易通过。'],
};

function explainIssue(text) {
  const raw = String(text || '');
  const hit = Object.keys(ISSUE_EXPLAIN).find(code => raw.includes(code));
  if (!hit) return null;
  return { code: hit, kind: ISSUE_EXPLAIN[hit][0], why: ISSUE_EXPLAIN[hit][1] };
}

function renderSelfCheckResult(result, node) {
  const status = String(result.check_status || '');
  const state = SELF_CHECK_STATES[status] || SELF_CHECK_STATES.failed;
  const cloud = result.cloud || {};
  // attempted===false 表示这次压根没调用云端（通常是自查未通过），
  // 不能和「云端未配置」混为一谈 —— 那是两种完全不同的问题。
  const cloudText = cloud.ok === true ? '已提交云端'
    : (cloud.attempted === false ? `未提交云端（${cloud.reason || '本次自查未通过'}${cloud.skipped ? ' · 云端未配置' : ''}）`
    : (cloud.skipped ? '未提交云端（云端未配置）' : '云端提交未完成'));
  const overdueChip = result.overdue ? ' <span class="status-chip error">已超过截止时间</span>' : '';
  node.innerHTML = `<span class="status-chip ${status || 'failed'}">${escapeHtml(state.label)}</span>${overdueChip} <span>${escapeHtml(state.hint)}<br>提交状态：${escapeHtml(cloudText)}</span>`;
  const button = document.querySelector('#selfCheckButton');
  if (status === 'failed' || status === 'error') button.textContent = '修改后重试自查';

  const lines = [];
  const score = result.score != null ? result.score : (result.self_check || {}).score;
  const maxScore = result.max_score != null ? result.max_score : (result.self_check || {}).max_score;
  if (score != null) lines.push(maxScore != null ? `本次 AI 初评：${score} / ${maxScore} 分` : `本次 AI 初评：${score} 分`);
  lines.push(String(result.summary || '自查完成'));

  const issues = (result.issues || []).map(String);
  if (issues.length) {
    lines.push('需要改的地方：');
    issues.forEach((text, index) => {
      const info = explainIssue(text);
      lines.push(`  ${index + 1}. ${text}`);
      if (info) lines.push(`     [${info.kind}] ${info.code} — ${info.why}`);
    });
  }
  const suggestions = (result.suggestions || []).map(String);
  if (suggestions.length) lines.push('建议：\n' + suggestions.map(s => '  · ' + s).join('\n'));

  lines.push(`提交状态：${cloudText}`);
  if (result.overdue) lines.push('注意：本次提交已超过作业截止时间，会被标记为逾期。');
  if (!(cloud.ok === true) && !cloud.skipped && cloud.attempted !== false) lines.push(`错误：${cloud.error || ''}`);
  showInfo(state.label, lines.join('\n'));
}

document.querySelector('#daySelect').addEventListener('change', event => {
  const dayKey = String(event.target.value || '');
  renderSelfCheckVideos(dayKey);
  loadReadiness(dayKey, '');
});
document.querySelector('#selfCheckVideoSelect').addEventListener('change', event => {
  loadReadiness(String(document.querySelector('#daySelect').value || ''), String(event.target.value || ''));
});

/* ==== v0.7.2 分数口径归一 begin ====
 * AI 分优先用服务端折算好的 score_percent，其次回落原始分 score；
 * 原始分 "X / Y" 放进 title，避免和百分制的教师分/最终成绩并排却不同量纲。
 * 取数与文案都在 core/score.js 里，便于 node --test 覆盖。
 */
function scoreMetaSection(row) {
  const core = window.StudyCheckCore && window.StudyCheckCore.score;
  const model = core ? core.scoreMetaModel(row) : null;
  if (!model || !model.hasAny) {
    return row.grade ? `<p class="result-meta">等级：${escapeHtml(row.grade)}</p>` : '';
  }
  const titleAttr = model.title ? ` title="${escapeHtml(model.title)}"` : '';
  return `<p class="result-meta"${titleAttr}>${escapeHtml(model.text)}</p>`;
}
/* ==== v0.7.2 分数口径归一 end ==== */

function renderResults(results) {
  const container = document.querySelector('#resultList');
  if (!results.length) {
    container.innerHTML = '<article class="panel empty"><div class="empty-art">✓</div><h3>暂无自查结果</h3><p>完成一次自查后，详细结论会显示在这里。</p></article>';
    renderFeedbackIsland([]);
    return;
  }
  renderFeedbackIsland(results);
  container.innerHTML = results.map(row => {
    const statusText = row.check_status === 'warning' ? '基本通过' : (row.passed ? '自查通过' : '需要修改');
    const badgeClass = (row.passed || row.check_status === 'warning') ? 'passed' : 'failed';
    const cloud = String(row.cloud_status || row.status || '').toLowerCase();
    const cloudText = ['received', 'submitted', 'pending_teacher'].includes(cloud) ? '云端已收件' : cloud.includes('failed') ? '云端提交失败' : cloud === 'approved' ? '教师已确认' : '云端待确认';
    const teacher = teacherPresentation(row);
    const note = String(row.teacher_note || row.comment || '').trim();
    const reviewer = String(row.teacher_reviewer || '').trim();
    const reviewedAt = String(row.teacher_updated_at || row.teacher_reviewed_at || '').trim();
    const reviewerMeta = reviewer || reviewedAt ? `<p class="result-meta">评价教师：${escapeHtml(reviewer || '未署名')}${reviewedAt ? ` · ${escapeHtml(reviewedAt)}` : ''}</p>` : '';
    const scoreMeta = scoreMetaSection(row);
    return `<article class="panel result-card"><div class="panel-head"><div><p class="eyebrow">${escapeHtml(row.updated_at)}</p><h2>${escapeHtml(row.assignment_name)}</h2></div><span class="badge ${badgeClass}">${statusText}</span></div><p class="result-summary">${escapeHtml(row.summary)}</p><div class="result-state-row"><span>云端：${escapeHtml(cloudText)}</span><span class="teacher-state ${teacher.kind}">教师结论：${escapeHtml(teacher.label)}</span></div>${reviewerMeta}${note ? `<div class="teacher-feedback"><strong>教师反馈</strong><p>${escapeHtml(note)}</p></div>` : ''}${scoreMeta}<div class="result-actions"><button class="secondary small" data-result-detail="${escapeHtml(row.id)}">查看详细结论</button>${['self_check_passed','cloud_submit_skipped','cloud_submit_failed'].includes(row.status) ? `<button class="secondary small" data-retry-cloud="${escapeHtml(row.id)}">重试云端提交</button>` : ''}${row.report_path ? `<button class="text-button" data-open-report="${escapeHtml(row.report_path)}">打开报告目录</button>` : ''}</div></article>`;
  }).join('');
}

/* ==== v0.7.2 分数口径归一 begin ====
 * 反馈岛的"一个分"也要按 最终分 → 教师分 → AI百分制 → AI原始分(带分母) 回落，
 * 老写法 final_score ?? teacher_score ?? score 会把原始分当百分制显示。
 */
function displayScoreOf(row) {
  const core = window.StudyCheckCore && window.StudyCheckCore.score;
  return core ? core.displayScoreModel(row) : {text: '—', title: '', unit: 'none'};
}
/* ==== v0.7.2 分数口径归一 end ==== */

function renderFeedbackIsland(results = []) {
  const island = document.querySelector('#feedbackIsland');
  if (!island) return;
  const getMessageId = row => String(row.submission_id || row.id || (row.assignment_name || 'feedback') + '|' + (row.updated_at || ''));
  let dismissed = [];
  try { dismissed = JSON.parse(localStorage.getItem('studycheck-dismissed-feedbacks') || '[]'); } catch {}
  const visible = results.filter(row => !dismissed.includes(getMessageId(row)));
  const latest = visible[0] || results[0] || {};
  const teacher = teacherPresentation(latest);
  const note = String(latest.teacher_note || latest.comment || '').trim();
  const latestScore = displayScoreOf(latest);
  const scoreText = latestScore.text;
  const statusText = teacher.kind === 'approved' ? '教师已确认' : teacher.kind === 'returned' ? '需要修改' : '等待教师反馈';
  const summary = latest.assignment_name ? (visible.length > 1 ? visible.length + ' 条未处理评价' : String(latest.assignment_name) + ' · ' + statusText) : '暂无新评价';
  document.querySelector('#feedbackIslandTitle').textContent = latest.assignment_name ? '作业评价' : '教师反馈';
  document.querySelector('#feedbackIslandSummary').textContent = summary;
  document.querySelector('#feedbackIslandScore').textContent = scoreText;
  document.querySelector('#feedbackIslandScore').title = latestScore.title || '';
  const messages = document.querySelector('#feedbackIslandMessages');
  messages.innerHTML = visible.length ? visible.map(row => {
    const id = getMessageId(row);
    const rowTeacher = teacherPresentation(row);
    const rowScore = displayScoreOf(row);
    const rowScoreTitle = rowScore.title ? ' title="' + escapeHtml(rowScore.title) + '"' : '';
    const rowNote = String(row.teacher_note || row.comment || row.summary || '具体评分和改进要求请进入结果反馈查看。');
    return '<article class="feedback-message" data-feedback-id="' + escapeHtml(id) + '" tabindex="0"><div class="feedback-message-head"><strong>' + escapeHtml(row.assignment_name || '作业评价') + '</strong><span' + rowScoreTitle + '>' + escapeHtml(rowScore.text) + '</span></div><small>' + escapeHtml(rowTeacher.label) + (row.updated_at ? ' · ' + escapeHtml(row.updated_at) : '') + '</small><p>' + escapeHtml(rowNote) + '</p><button type="button" class="feedback-message-dismiss" data-dismiss-feedback="' + escapeHtml(id) + '" aria-label="删除这条消息">删除</button></article>';
  }).join('') : '<p class="feedback-message-empty">暂无未处理评价，历史结果仍保留在结果反馈中。</p>';
  island.dataset.state = teacher.kind;
  island.dataset.count = String(visible.length);
  if (!visible.length) island.dataset.empty = 'true'; else delete island.dataset.empty;
}

function teacherPresentation(row = {}) {
  const feedback = row.feedback && typeof row.feedback === 'object' ? row.feedback : {};
  const explicit = row.teacher_status || row.teacher_decision || feedback.decision || row.decision || row.override_status || row.review_status;
  const value = String(explicit || (['approved', 'teacher_confirmed', 'rejected', 'teacher_check_failed', 'manual_rejected'].includes(String(row.status || '').toLowerCase()) ? row.status : '') || '').toLowerCase();
  if (['approved', 'teacher_approved', 'teacher_confirmed'].includes(value)) return {kind: 'approved', label: '确认通过'};
  if (['returned', 'returned_for_revision', 'rejected', 'teacher_check_failed', 'manual_rejected'].includes(value)) return {kind: 'returned', label: '退回修改'};
  if (value === 'note') return {kind: 'noted', label: '仅备注'};
  return {kind: 'pending', label: '待处理'};
}

function mergeCloudResults(localRows, cloudRows) {
  // v0.9.9：合并规则搬到 core/review.js（纯逻辑、可用 node --test 断言）。
  // 关键变化：只有提交号命中才合并；作业名只在本地唯一时才作为退路，
  // 避免同一天两份提交互相串状态（先交那份的评分被后交的失败覆盖）。
  const core = window.StudyCheckCore && window.StudyCheckCore.review;
  if (core && typeof core.mergeResults === 'function') {
    return core.mergeResults(localRows, cloudRows);
  }
  return localRows || [];
}

function renderStatusOverview(results = []) {
  const container = document.querySelector('#statusOverview');
  if (!container) return;
  const latest = results[0] || {};
  const selfStatus = String(latest.check_status || '').toLowerCase();
  const cloudStatus = String(latest.cloud_status || latest.status || '').toLowerCase();
  const teacherStatus = teacherPresentation(latest);
  const state = (value, good, label, fallback) => {
    if (good.includes(value)) return ['ready', label];
    if (value === 'error' || value === 'failed' || value.includes('failed')) return ['failed', label];
    return ['waiting', fallback];
  };
  const ai = state(selfStatus, ['passed', 'warning'], selfStatus === 'warning' ? '基本通过' : '自查通过', '尚未开始');
  const cloud = state(cloudStatus, ['received', 'submitted', 'pending_teacher', 'approved'], cloudStatus === 'pending_teacher' ? '云端已收件，待教师确认' : (['received', 'submitted'].includes(cloudStatus) ? '云端已收件' : '等待提交'), '等待提交');
  const teacher = [teacherStatus.kind === 'approved' ? 'ready' : (teacherStatus.kind === 'returned' ? 'failed' : 'waiting'), teacherStatus.label];
  container.innerHTML = [['AI 自查', ai], ['云端收件', cloud], ['教师确认', teacher]].map(([title, item]) => `<div><i class="${item[0]}"></i><span><strong>${title}</strong><small>${escapeHtml(item[1])}</small></span></div>`).join('');
}

function renderJourneyAction(results = []) {
  const button = document.querySelector('#selfCheckStepButton');
  const description = document.querySelector('#selfCheckStepDescription');
  if (!button || !description) return;
  const latest = results[0] || {};
  const checkStatus = String(latest.check_status || '').toLowerCase();
  const cloudStatus = String(latest.cloud_status || '').toLowerCase();
  if (['received', 'submitted', 'pending_teacher', 'approved'].includes(cloudStatus)) {
    button.textContent = '查看提交结果';
    button.dataset.demo = '查看提交结果';
    description.textContent = '自查已完成，作业已送达云端，可查看教师结论。';
  } else if (['passed', 'warning'].includes(checkStatus)) {
    button.textContent = '查看自查结果';
    button.dataset.demo = '查看提交结果';
    description.textContent = '自查已完成，云端提交尚未确认，请查看详情或重试。';
  } else {
    button.textContent = '开始自查';
    button.dataset.demo = '开始自查';
    description.textContent = '运行本地 AI 自查，通过后提交云端。';
  }
}

function updateCompass(percent, total) {
  const safePercent = Math.max(0, Math.min(Number(percent || 0), 100));
  const stage = !total ? '等待任务' : safePercent >= 100 ? '抵达终点' : safePercent >= 60 ? '稳步推进' : safePercent > 0 ? '正在启程' : '准备出发';
  document.querySelector('#compassStep').textContent = total ? `${stage} · ${Math.round(safePercent)}%` : stage;
}

function renderStudyCalendar(activity = {}) {
  studyActivity = new Map((activity.days || []).map(row => [row.date, row]));
  document.querySelector('#studyDayCount').textContent = activity.total_days || 0;
  document.querySelector('#studyStreak').textContent = activity.streak_days || 0;
  const year = calendarCursor.getFullYear();
  const month = calendarCursor.getMonth();
  document.querySelector('#calendarMonth').textContent = `${year} 年 ${month + 1} 月`;
  const firstOffset = (new Date(year, month, 1).getDay() + 6) % 7;
  const count = new Date(year, month + 1, 0).getDate();
  const today = new Date().toISOString().slice(0, 10);
  const cells = Array.from({length: firstOffset}, () => '<span class="blank"></span>');
  for (let day = 1; day <= count; day += 1) {
    const key = `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
    const row = studyActivity.get(key);
    const level = row ? Math.min(4, 1 + Math.floor(Number(row.watch_seconds || 0) / 1200)) : 0;
    cells.push(`<button class="calendar-day ${row ? `active level-${level}` : ''} ${key === today ? 'today' : ''}" data-study-date="${key}" title="${row ? '查看当天学习记录' : '当天暂无学习记录'}"><span>${day}</span>${row ? '<i></i>' : ''}</button>`);
  }
  document.querySelector('#calendarDays').innerHTML = cells.join('');
}

function renderTaskCenter(assignments = [], queue = {}) {
  const badge=document.querySelector('#offlineQueueBadge'); if(badge) badge.textContent=`离线队列 ${Number(queue.pending_count||0)}`;
  const list=document.querySelector('#taskCenterList'); const plan=document.querySelector('#smartPlan'); if(!list||!plan)return;
  assignments = assignments.map(item => { const groups=Array.isArray(item.groups)?item.groups.map(group=>group.name).filter(Boolean):[]; return {...item, title:groups.length?`[${groups.join(' / ')}] ${item.title}`:item.title}; });
  const now=Date.now(); const priorityRank=value=>Number(value||50); const rows=[...assignments].map(item => {
    const status = String(item.status || 'published').toLowerCase();
    const opensAt = Date.parse(item.opens_at);
    const deadline = Date.parse(item.deadline_at);
    const state = status === 'archived' || status === 'closed' || (Number.isFinite(deadline) && deadline < now)
      ? 'closed'
      : Number.isFinite(opensAt) && opensAt > now ? 'upcoming' : 'open';
    return {...item, _state: state, _deadline: deadline, _opensAt: opensAt};
  }).sort((a,b)=> (a._state === 'open' ? 0 : a._state === 'upcoming' ? 1 : 2) - (b._state === 'open' ? 0 : b._state === 'upcoming' ? 1 : 2) || priorityRank(b.priority)-priorityRank(a.priority) || (a._deadline||Infinity)-(b._deadline||Infinity));
  const active=rows.filter(item=>item._state==='open'); const next=active[0];
  plan.textContent=next?`今日建议：优先完成“${next.title}”${next.deadline_at?`，${next._deadline<now?'已截止':`截止 ${new Date(next.deadline_at).toLocaleString('zh-CN')}`}`:''}${next.estimated_minutes?`，预计 ${next.estimated_minutes} 分钟`:''}。`:'当前没有进行中的老师任务，可以查看待开放任务或复习弱项。';
  list.innerHTML=rows.length?rows.map(item=>{const priority=priorityRank(item.priority);const level=priority>=80?'high':priority>=60?'medium':'normal';const label=priority>=80?'紧急':priority>=60?'重要':'普通';const stateLabel=item._state==='closed'?'已截止':item._state==='upcoming'?'未开放':'进行中';const stateClass=item._state;const deadlineText=item._state==='upcoming'&&Number.isFinite(item._opensAt)?`开放于 ${escapeHtml(new Date(item.opens_at).toLocaleString('zh-CN'))}`:item.deadline_at?`${item._state==='closed'?'已截止':'截止'} ${escapeHtml(new Date(item.deadline_at).toLocaleString('zh-CN'))}`:'未设置截止时间';return `<div class="task-center-row ${stateClass}"><span class="task-priority ${level}">${label}</span><div><strong>${escapeHtml(item.title)}</strong><small>版本 v${escapeHtml(item.task_version||1)} · ${stateLabel}${item.estimated_minutes?` · 预计 ${escapeHtml(item.estimated_minutes)} 分钟`:''}</small></div><time class="task-deadline ${item._state==='closed'?'overdue':''}">${deadlineText}</time><button class="task-focus-button" data-focus-assignment="${escapeHtml(item.title)}">加入番茄钟</button>${item.local_path&&item._state==='open'?`<button class="primary small" data-start-assignment="${escapeHtml(item.local_path)}" data-assignment-id="${escapeHtml(item.assignment_id)}">开始作业</button>`:''}</div>`}).join(''):'<div class="empty"><div class="empty-art">▣</div><h3>暂无老师任务</h3><p>点击“同步任务”获取截止时间、优先级和版本。</p></div>';
}

function updateClockHands() {
  const now = new Date();
  const minuteAngle = (now.getMinutes() + now.getSeconds() / 60) * 6;
  const hourAngle = ((now.getHours() % 12) + now.getMinutes() / 60) * 30;
  document.querySelector('#minuteHand').style.transform = `rotate(${minuteAngle}deg)`;
  document.querySelector('#hourHand').style.transform = `rotate(${hourAngle}deg)`;
  document.querySelector('#compassTime').textContent = `${String(now.getHours()).padStart(2, '0')} : ${String(now.getMinutes()).padStart(2, '0')}`;
}

function escapeHtml(value) {
  const node = document.createElement('span');
  node.textContent = String(value || '');
  return node.innerHTML;
}

async function loadLocalState() {
  try {
    const response = await fetchWithTimeout('/api/state', {cache: 'no-store', headers: {'X-StudyCheck-Session': sessionToken}});
    let payload;
    try { payload = await response.json(); }
    catch { throw new Error('学习任务状态返回格式异常，请重试。'); }
    if (!response.ok || !payload.ok) throw new Error(payload.error || '本地业务层无响应');
    const data = payload.data;
    currentData = data;
    identityRequired = !(data.profile.student_name || '').trim() || !(data.profile.school_name || '').trim();
    const course = data.course;
    document.querySelector('#profileName').textContent = data.profile.student_name || '学生用户';
    document.querySelector('#profileSchool').textContent = data.profile.school_name || '本地安全模式';
    document.querySelector('#courseTitle').textContent = course.title || '导入老师发布的学习任务';
    document.querySelector('#courseDescription').textContent = course.markdown_path ? `已连接本地任务：${course.markdown_path}` : '从任务文件开始，视频、学习记录、作业和提交状态会集中显示在这里。';
    document.querySelector('#progressPercent').textContent = `${course.percent}%`;
    document.querySelector('#courseCount').textContent = `${course.completed_count} / ${course.total_count}`;
    document.querySelector('#courseCountHint').textContent = course.total_count ? '已读取真实本地进度' : '等待导入任务';
    document.querySelector('#watchTime').textContent = formatMinutes(course.watch_seconds);
    document.querySelector('#tasksCourseTitle').textContent = course.title || '尚未导入任务';
    document.querySelector('#tasksProgressBadge').textContent = `${course.percent}%`;
    document.querySelector('#studentNameInput').value = data.profile.student_name || '';
    document.querySelector('#schoolNameInput').value = data.profile.school_name || '';
    document.querySelector('#recoveryCodeInput').value = data.profile.recovery_code || '';
    updateCompass(course.percent, course.total_count);
    document.querySelector('#appVersion').textContent = `v${data.app.version} · 本地业务层已连接`;
    // 调试标识里的版本号读真实版本，避免写死导致版本判断混淆。
    if (devBanner && devBannerEnabled) {
      const devVersion = document.querySelector('#moduleDevVersion');
      if (devVersion) devVersion.textContent = `v${data.app.version}`;
    }
    renderCourseItems(course.items || []);
    renderDays(course.days || []);
    renderSelfCheckVideos(String(document.querySelector('#daySelect')?.value || ''));
    renderResults(data.results || []);
    renderStatusOverview(data.results || []);
    renderJourneyAction(data.results || []);
    renderStudyCalendar(data.study_activity || {});
    renderTaskCenter(data.assignments || [], data.sync_queue || {});
    const selfCheckButton = document.querySelector('#selfCheckButton');
    const hasDays = (course.days || []).length > 0;
    const selectedDayKey = String(document.querySelector('#daySelect')?.value || '');
    const latestResult = (data.results || []).find(row => String(row.learning_day_key || '') === selectedDayKey) || {};
    const latestCloudStatus = String(latestResult.cloud_status || '').toLowerCase();
    const alreadySubmitted = ['received', 'submitted', 'pending_teacher', 'approved'].includes(latestCloudStatus);
    selfCheckButton.disabled = !hasDays;
    selfCheckButton.textContent = hasDays ? (alreadySubmitted ? '重新自查并提交新版本' : '自查并提交') : '请先导入任务';
    const statusNode = document.querySelector('#selfCheckStatus');
    if (alreadySubmitted) {
      statusNode.textContent = `最新作业已完成自查并提交云端${latestResult.cloud_submitted_at ? `（${latestResult.cloud_submitted_at}）` : ''}。`;
    } else if (hasDays && (!statusNode.textContent || statusNode.textContent === '尚未开始自查。' || statusNode.textContent.includes('请先导入任务'))) {
      statusNode.textContent = '已就绪：保存作业后即可自查并提交。';
    }
    if (String((readinessCache && readinessCache.day_key) || '') !== selectedDayKey) {
      loadReadiness(selectedDayKey, String(document.querySelector('#selfCheckVideoSelect')?.value || ''));
    }
    if (identityRequired) openIdentityDialog(data.profile);
    if (selectedDayKey) emitLearningEvent('LEARNING_DAY_SELECTED', {learning_day_key: selectedDayKey});
  } catch (error) {
    document.querySelector('#appVersion').textContent = '界面体验模式 · 尚未连接本地业务层';
  }
}

async function pollJob(jobId, onUpdate) {
  const startedAt = Date.now();
  const JOB_TIMEOUT_MS = 20 * 60 * 1000;
  let lastMessage = '';
  for (;;) {
    await new Promise(resolve => setTimeout(resolve, 900));
    const response = await fetchWithTimeout(`/api/jobs/${jobId}`, {cache: 'no-store', headers: {'X-StudyCheck-Session': sessionToken}});
    let payload;
    try { payload = await response.json(); }
    catch { throw new Error('本地业务层返回格式异常'); }
    if (!response.ok || !payload.ok) throw new Error(payload.error || '无法读取任务状态');
    const message = payload.job.message || '正在处理……';
    if (onUpdate) onUpdate(message, payload.job);
    if (message !== lastMessage) {
      lastMessage = message;
      showToast(message);
    }
    if (payload.job.status === 'completed') return payload.job.result;
    if (payload.job.status === 'failed') throw new Error(payload.job.message || '任务处理失败');
    if (Date.now() - startedAt > JOB_TIMEOUT_MS) throw new Error('任务处理时间过长，已停止等待。请稍后重新点击，或关闭软件后重新打开再试。');
  }
}

async function importTaskFile(file) {
  const button = document.querySelector('#importTaskButton');
  button.disabled = true;
  button.textContent = '正在导入…';
  try {
    const response = await fetchWithTimeout('/api/task/import', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-StudyCheck-Session': sessionToken},
      body: JSON.stringify({filename: file.name, content: await file.text()}),
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.error || '无法开始导入');
    const result = await pollJob(payload.job_id);
    const source = (result && result.task_config_source) || '';
    const sourceText = source === 'local-archive' ? '完整课程册拆分'
      : (source === 'local' ? '本地解析' : (source === 'cache' ? '缓存' : 'Codex 解析'));
    await loadLocalState();
    const course = (currentData && currentData.course) || {};
    const courseItems = Array.isArray(course.items) ? course.items : [];
    const courseConfig = (course && course.task_config && typeof course.task_config === 'object') ? course.task_config : {};
    let summary = (result && result.import_summary)
      || (courseConfig.import_summary && typeof courseConfig.import_summary === 'object' ? courseConfig.import_summary
        : {});
    if (!Number(summary.video_count || summary.task_count)) {
      const videos = courseItems.filter(item => item && item.active !== false && !item.no_video);
      summary = Object.assign({}, summary, {
        video_count: videos.length,
        task_count: Number(course.total_count || courseItems.length || 0),
        expected_download_count: videos.filter(item => String(item.url || '').trim()
          && !((item.files || []).length || (item.asset_files || []).length)).length,
      });
    }
    const stats = importSummaryText(summary);
    const warnings = Array.isArray(summary.warnings) ? summary.warnings
      : (Array.isArray(courseConfig.parse_warnings) ? courseConfig.parse_warnings
        : (Array.isArray(result && result.import_warnings) ? result.import_warnings : []));
    const catalogNotice = (summary.mode === 'course_catalog' || source === 'local-archive')
      ? '这是完整课程册：已按视频拆分为独立任务，未自动下载视频；建议先选择单个专题/单卡，再下载对应视频。'
      : '';
    const detail = [`学习任务已导入（${sourceText}）`, stats, catalogNotice, ...warnings].filter(Boolean).join('\n');
    showToast(`学习任务已导入（${sourceText}）${stats ? `：${stats}` : ''}`, 8000);
    showImportStatus(detail, 'success');
  } catch (error) {
    const message = String(error.message || '学习任务导入失败');
    showImportStatus(message, 'error');
    const firstLine = message.split('\n').map(line => line.trim()).filter(Boolean)[0] || '学习任务导入失败';
    showToast(`${firstLine}（详细原因与处理建议已显示在页面状态栏）`, 12000);
  } finally {
    button.disabled = false;
    button.textContent = '选择学习任务';
  }
}

function importSummaryText(summary) {
  if (!summary || typeof summary !== 'object') return '';
  const parts = [];
  if (Number(summary.video_count)) parts.push(`视频 ${summary.video_count} 个`);
  if (Number(summary.task_count)) parts.push(`任务 ${summary.task_count} 个`);
  if (Number(summary.expected_download_count)) parts.push(`预计下载 ${summary.expected_download_count} 个`);
  if (Number(summary.excluded_count)) parts.push(`排除链接 ${summary.excluded_count} 个`);
  return parts.join(' / ');
}

function showImportStatus(message, kind = 'success') {
  const nodes = [document.querySelector('#homeDownloadStatus'), document.querySelector('#tasksDownloadStatus')].filter(Boolean);
  nodes.forEach(node => {
    node.textContent = message || '';
    node.dataset.state = kind;
    node.style.whiteSpace = 'pre-line';
  });
}

async function confirmDownloadCount() {
  const course = (currentData && currentData.course) || {};
  const items = Array.isArray(course.items) ? course.items : [];
  const videos = items.filter(item => item && item.active !== false && !item.no_video);
  const pending = videos.filter(item => String(item.url || '').trim()
    && !((item.files || []).length || (item.asset_files || []).length));
  if (!pending.length) return true;
  const totalVideos = Number(course.video_count || videos.length || 0);
  const lines = [
    `即将下载 ${pending.length} 个视频（本课程共 ${totalVideos} 个视频任务）。`,
    '下载会占用磁盘空间和网络带宽。',
  ];
  if (pending.length > 40) {
    lines.push('注意：数量较多，可能是完整课程册。建议先只导入一个专题或单卡，再下载对应视频。');
  }
  lines.push('确认开始下载？');
  return window.confirm(lines.join('\n'));
}

async function openCourseItem(itemId) {
  try {
    const response = await fetchWithTimeout('/api/course/play', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-StudyCheck-Session': sessionToken},
      body: JSON.stringify({item_id: itemId}),
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.error || '无法打开课程');
    if (payload.result.homework_only) await openHomework(itemId);
    else if (payload.result.player_url) {
      const playerDialog = document.querySelector('#playerDialog');
      const playerFrame = document.querySelector('#playerFrame');
      const playerLoadStatus = document.querySelector('#playerLoadStatus');
      // Show the shell first so slow local video/API startup does not look like
      // a frozen click. The iframe is reset on close below.
      playerFrame.title = payload.result.title ? `视频学习与作业：${payload.result.title}` : '视频学习与作业';
      playerLoadStatus.textContent = '正在加载…';
      playerFrame.src = 'about:blank';
      if (!playerDialog.open) playerDialog.showModal();
      requestAnimationFrame(() => { playerFrame.src = payload.result.player_url; });
    } else showToast(`已打开：${payload.result.title}`);
  } catch (error) {
    showToast(error.message || '无法打开课程');
  }
}

async function openHomework(itemId) {
  try {
    const payload = await api(`/api/homework?item_id=${encodeURIComponent(itemId)}`);
    const form = payload.result;
    document.querySelector('#homeworkDialogTitle').textContent = form.title;
    document.querySelector('#homeworkForm').dataset.itemId = form.item_id;
    homeworkDirty = false;
    const scope = form.field_scope || {};
    const scopeNote = scope.hidden_count > 0
      ? `<div class="scope-note">本学习日共 <b>${scope.day_field_count}</b> 道题，其余 ${scope.hidden_count} 题属于其他学习日，会在对应那天出现。</div>`
      : (scope.course_field_count ? `<div class="scope-note">本学习日共 <b>${scope.day_field_count}</b> 道题。</div>` : '');
    document.querySelector('#homeworkFields').innerHTML = scopeNote + form.fields.map(field => {
      const list = (form.attachments || {})[field.key] || [];
      const chips = list.length
        ? list.map(att => `<span class="attachment-chip">${escapeHtml(att.original_name || att.file_name || att.saved_name || '附件')}<button type="button" class="text-button" data-attach-preview="${escapeHtml(field.key)}" data-attach-path="${escapeHtml(att.saved_path || '')}">预览</button><button type="button" class="text-button" data-attach-delete="${escapeHtml(field.key)}" data-attach-path="${escapeHtml(att.saved_path || '')}">删除</button></span>`).join('')
        : '<span class="attachment-empty">无</span>';
      return `<label class="homework-field"><strong>${escapeHtml(field.label)}</strong><textarea data-homework-key="${escapeHtml(field.key)}">${escapeHtml(form.answers[field.key] || '')}</textarea><span class="attachment-line">附件：${chips} <button type="button" class="text-button" data-attach-field="${escapeHtml(field.key)}">添加附件</button><input type="file" data-attach-input="${escapeHtml(field.key)}" hidden></span></label>`;
    }).join('');
    restoreHomeworkDraft(document.querySelector('#homeworkForm'));
    if (!homeworkDialog.open) homeworkDialog.showModal();
  } catch (error) { showToast(error.message); }
}

async function downloadCourse() {
  if (downloadRunning) {
    showToast('下载任务正在进行，请稍候。');
    return;
  }
  // 下载前先确认数量，避免在「完整课程册」课程上误下载全部视频。
  if (!(await confirmDownloadCount())) return;
  downloadRunning = true;
  const buttons = [...document.querySelectorAll('.download-trigger')];
  const statuses = [...document.querySelectorAll('.download-status')];
  const setStatus = (message, kind = 'running') => {
    statuses.forEach(node => { node.textContent = message; node.dataset.state = kind; });
  };
  buttons.forEach(button => { button.disabled = true; button.dataset.originalText = button.textContent; button.textContent = '正在检查…'; });
  downloadStartedAt = Date.now();
  downloadProgress = { done: 0, total: 0, currentMb: 0 };
  const pendingTotal = [...document.querySelectorAll('.course-state[data-play-item]')].length;
  if (pendingTotal) downloadProgress.total = pendingTotal;
  setStatus('正在检查本地文件和缺失内容……');
  try {
    const response = await fetchWithTimeout('/api/course/download', {method: 'POST', headers: {'X-StudyCheck-Session': sessionToken}});
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.error || '无法开始下载');
    if (payload.reused) setStatus('已接管正在进行的下载任务……');
    const result = await pollJob(payload.job_id, message => {
      setStatus(formatDownloadStatus(message));
      buttons.forEach(button => { button.textContent = '正在下载…'; });
    });
    await loadLocalState();
    const summary = result?.summary || (result?.skipped ? '当前任务无需下载。' : '课程下载完成。');
    const failedCount = Number(result?.failed_count || 0);
    const state = failedCount ? (result?.success_count ? 'warning' : 'error') : 'success';
    setStatus(result?.suggestion ? `${summary} ${result.suggestion}` : summary, state);
    showToast(summary, 8000);
  } catch (error) {
    const message = `${error.message || '课程下载失败'} 可点击按钮重试。`;
    setStatus(message, 'error');
    showToast(message, 8000);
  } finally {
    downloadRunning = false;
    buttons.forEach(button => { button.disabled = false; button.textContent = button.dataset.originalText || '下载缺失内容'; });
  }
}

function extractGlassPalette(source) {
  const canvas = document.createElement('canvas'); canvas.width = 48; canvas.height = 48;
  const ctx = canvas.getContext('2d', {willReadFrequently:true});
  ctx.drawImage(source, 0, 0, 48, 48);
  const pixels = ctx.getImageData(0,0,48,48).data;
  const bins = new Map();
  for (let i=0; i<pixels.length; i+=4) {
    if (pixels[i+3] < 128) continue;
    const rgb = [pixels[i],pixels[i+1],pixels[i+2]];
    const key = rgb.map(v => Math.floor(v/32)).join(',');
    const bin = bins.get(key) || {count:0,sum:[0,0,0]};
    bin.count++; rgb.forEach((v,j) => {bin.sum[j]+=v;}); bins.set(key,bin);
  }
  const colors = [];
  for (const bin of [...bins.values()].sort((a,b) => b.count-a.count)) {
    const rgb = bin.sum.map(v => Math.round(v/bin.count));
    if (colors.every(color => Math.hypot(...color.map((v,j)=>v-rgb[j]))>45)) colors.push(rgb);
    if (colors.length===3) break;
  }
  return colors.map(rgb => '#'+rgb.map(v=>v.toString(16).padStart(2,'0')).join(''));
}
const customGlassPreview = document.createElement('section');
customGlassPreview.className = 'custom-glass-preview';
customGlassPreview.setAttribute('aria-label', '自定义主题实时效果预览');
customGlassPreview.innerHTML = '<div class="custom-glass-preview-heading"><strong>效果预览</strong><span>调整时即时更新</span></div><div class="custom-glass-preview-stage"><div class="custom-glass-preview-panel"><small>STUDYCHECK · 学习空间</small><strong>今日学习</strong><div class="custom-glass-preview-actions"><button type="button" class="custom-glass-preview-button is-primary">开始学习</button><button type="button" class="custom-glass-preview-button">查看任务</button></div></div></div>';
document.querySelector('#customThemeEditor').insertBefore(customGlassPreview, document.querySelector('#glassColorOptions'));
function applyCustomGlass(key) {
  const entry = customThemes[key] || {};
  const transparency = Math.max(0, Math.min(100, Number(entry.transparency ?? 84)));
  const depth = Math.max(-50, Math.min(50, Number(entry.depth ?? 0)));
  const color = /^#[0-9a-f]{6}$/i.test(entry.glassColor || '') ? entry.glassColor : '#f5f7f9';
  const rgb = [1,3,5].map(i=>parseInt(color.slice(i,i+2),16));
  const adjusted = rgb.map(v=>Math.round(depth<0 ? v*(1+depth/70) : v+(255-v)*depth/50));
  root.style.setProperty('--custom-glass-rgb', adjusted.join(','));
  root.style.setProperty('--custom-glass-alpha', String(1-transparency/100));
  const previewStage = customGlassPreview.querySelector('.custom-glass-preview-stage');
  previewStage.style.backgroundImage = entry.image
    ? `linear-gradient(120deg,rgba(30,35,40,.08),rgba(30,35,40,.02)),url("${entry.image}")`
    : '';
  customGlassPreview.dataset.hasImage = String(Boolean(entry.image));
  document.querySelector('#glassTransparency').value = transparency;
  document.querySelector('#glassDepth').value = depth;
  document.querySelector('#glassTransparencyValue').textContent = `${transparency}%`;
  document.querySelector('#glassDepthValue').textContent = depth===0 ? '原色' : `${depth<0?'偏深':'偏浅'} ${Math.abs(depth)}`;
  const options = document.querySelector('#glassColorOptions'); options.replaceChildren();
  [null,...(entry.palette || [])].forEach((value,index)=>{
    const button = document.createElement('button'); button.type='button';
    button.className='glass-color-choice'; button.title=index?`底图取色 ${index}`:'初始透明色';
    button.setAttribute('aria-label',button.title);
    button.setAttribute('aria-pressed',String((entry.glassColor || null)===value));
    button.style.setProperty('--sample-color',value || 'rgba(255,255,255,.2)');
    button.addEventListener('click',()=>updateCustomGlass({glassColor:value})); options.append(button);
  });
  if (entry.image && !entry.palette && !entry.paletteLoading) {
    entry.paletteLoading = true;
    const img = new Image(); img.onload=()=>{
      delete entry.paletteLoading;
      if (customThemes[key] !== entry) return;
      try {saveCustomTheme(key,{...entry,palette:extractGlassPalette(img)}); if(root.dataset.theme===key) applyCustomGlass(key);} catch {showToast('底图取色保存失败，原设置已保留。');}
    }; img.onerror=()=>{delete entry.paletteLoading;}; img.src=entry.image;
  }
}
function updateCustomGlass(patch) {
  const key = root.dataset.theme; if (!isCustomTheme(key)) return;
  try {saveCustomTheme(key,{...customThemes[key],...patch}); applyCustomGlass(key);}
  catch {showToast('保存失败：设备存储空间不足。'); applyCustomGlass(key);}
}
document.querySelector('#glassTransparency').addEventListener('input',event=>updateCustomGlass({transparency:Number(event.target.value)}));
document.querySelector('#glassDepth').addEventListener('input',event=>updateCustomGlass({depth:Number(event.target.value)}));
const resetCustomGlassButton = document.createElement('button');
resetCustomGlassButton.type = 'button';
resetCustomGlassButton.id = 'resetCustomGlass';
resetCustomGlassButton.className = 'secondary small custom-glass-reset';
resetCustomGlassButton.title = '恢复底图适配的按钮颜色与玻璃参数';
resetCustomGlassButton.textContent = '↺ 一键恢复推荐初始值';
document.querySelector('#customThemeEditor').append(resetCustomGlassButton);
resetCustomGlassButton.addEventListener('click',()=>{
  const key = root.dataset.theme; if (!isCustomTheme(key)) return;
  const entry = customThemes[key] || {};
  updateCustomGlass({glassColor:entry.palette?.[0] || null, transparency:84, depth:0});
  showToast(entry.palette?.length ? '已恢复默认玻璃效果，并按底图选择按钮颜色。' : '已恢复默认玻璃效果；导入底图后将自动提供协调色。');
});
function renderCustomThemes() {
  ['custom1', 'custom2'].forEach((key, index) => {
    const entry = customThemes[key] || {};
    const card = document.querySelector(`.mode-card[data-theme="${key}"]`);
    card.querySelector('strong').textContent = entry.name || `待定主题${index + 1}`;
    card.querySelector('.mode-preview').style.backgroundImage = entry.image ? `url("${entry.image}")` : 'none';
  });
}
function saveCustomTheme(key, entry) {
  const updated = {...customThemes, [key]:entry};
  localStorage.setItem('studycheck-custom-themes', JSON.stringify(updated));
  customThemes[key] = entry;
  renderCustomThemes();
}
renderCustomThemes();
document.querySelector('#customThemeName').addEventListener('input', event => {
  const key = root.dataset.theme;
  if (!isCustomTheme(key)) return;
  try {
    saveCustomTheme(key, {...customThemes[key], name:event.target.value.trim().slice(0,20) || `待定主题${key.slice(-1)}`});
    const shortcut = document.querySelector('#topThemeButton');
    shortcut.replaceChildren(Object.assign(document.createElement('span'), {textContent:'◐'}), document.createTextNode(customThemes[key].name));
  } catch { showToast('保存失败：设备存储空间不足，原主题已保留。'); }
});
let themeImageBusy = false;
document.querySelector('#customThemeImage').addEventListener('change', async event => {
  const input = event.target;
  const file = input.files[0];
  const key = root.dataset.theme;
  if (!file || !isCustomTheme(key) || themeImageBusy) return;
  const status = document.querySelector('#themeImportStatus');
  if (!['image/jpeg','image/png','image/webp'].includes(file.type) || file.size > 20 * 1024 * 1024) {
    status.textContent = '请选择 20MB 以内的 JPG、PNG 或 WebP 图片。'; input.value = ''; return;
  }
  themeImageBusy = true; input.disabled = true; status.textContent = '正在导入…';
  const url = URL.createObjectURL(file);
  try {
    const img = new Image(); img.src = url; await img.decode();
    const scale = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#edf0f2'; ctx.fillRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(img,0,0,canvas.width,canvas.height);
    saveCustomTheme(key, {...customThemes[key], image:canvas.toDataURL('image/jpeg', .82), palette:extractGlassPalette(canvas), glassColor:null});
    if (root.dataset.theme === key) setTheme(key);
    status.textContent = '底图已保存。';
  } catch { status.textContent = '导入失败：图片无法读取或设备存储已满，原主题已保留。'; }
  finally { URL.revokeObjectURL(url); themeImageBusy = false; input.disabled = false; input.value = ''; }
});
const savedTheme = localStorage.getItem('studycheck-theme') || 'light';
setTheme(savedTheme);
const savedAccent = localStorage.getItem('studycheck-accent');
if (!isLegacyTheme(root.dataset.theme)) {
  const themeAccent = localStorage.getItem(`studycheck-accent:${root.dataset.theme}`);
  setAccent(themeAccent || savedAccent || THEME_DEFAULT_ACCENTS[root.dataset.theme] || '#e0d0d8');
}
document.querySelector('#themeButton').addEventListener('click', () => dialog.showModal());
document.querySelector('#topThemeButton').addEventListener('click', () => dialog.showModal());
let catHintDismissedThisRun = false;
document.querySelector('#feedbackIsland').addEventListener('click', event => {
  if (event.target.closest('#feedbackIslandLink') || event.target.closest('[data-dismiss-feedback]') || event.target.closest('.feedback-message')) return;
  const island = event.currentTarget;
  const panel = document.querySelector('#feedbackIslandPanel');
  const expanded = island.getAttribute('aria-expanded') === 'true';
  island.setAttribute('aria-expanded', String(!expanded));
  panel.hidden = expanded;
  if (!expanded) {
    let neverHint = false;
    try { neverHint = localStorage.getItem('studycheck-cat-hint-never') === '1'; } catch {}
    document.querySelector('#catHint').hidden = neverHint || catHintDismissedThisRun;
  }
});
document.querySelector('#feedbackIslandLink').textContent = '查看评分详情';
document.querySelector('#feedbackIsland').addEventListener('keydown', event => {
  if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); event.currentTarget.click(); }
});
document.querySelector('#feedbackIsland').addEventListener('dblclick', () => {
  document.querySelector('.nav-item[data-view="results"]').click();
});
document.querySelector('#feedbackIslandMessages').addEventListener('dblclick', event => {
  if (event.target.closest('[data-dismiss-feedback]')) return;
  if (event.target.closest('.feedback-message')) document.querySelector('.nav-item[data-view="results"]').click();
});
document.querySelector('#feedbackIslandMessages').addEventListener('keydown', event => {
  if ((event.key === 'Enter' || event.key === ' ') && event.target.closest('.feedback-message')) {
    event.preventDefault();
    document.querySelector('.nav-item[data-view="results"]').click();
  }
});
document.querySelector('#feedbackIslandMessages').addEventListener('click', event => {
  const dismiss = event.target.closest('[data-dismiss-feedback]');
  if (!dismiss) return;
  event.stopPropagation();
  let dismissed = [];
  try { dismissed = JSON.parse(localStorage.getItem('studycheck-dismissed-feedbacks') || '[]'); } catch {}
  const id = dismiss.dataset.dismissFeedback;
  if (!dismissed.includes(id)) dismissed.push(id);
  localStorage.setItem('studycheck-dismissed-feedbacks', JSON.stringify(dismissed));
  renderFeedbackIsland(currentData?.results || []);
});
document.querySelector('#feedbackIslandPanel').addEventListener('click', event => event.stopPropagation());
document.querySelector('#catHint').addEventListener('click', event => {
  const action = event.target.closest('[data-cat-hint]')?.dataset.catHint;
  if (!action) return;
  event.stopPropagation();
  if (action === 'never') {
    try { localStorage.setItem('studycheck-cat-hint-never', '1'); } catch { showToast('无法保存偏好；提示下次仍会显示。'); }
  } else {
    catHintDismissedThisRun = true;
  }
  document.querySelector('#catHint').hidden = true;
});
document.querySelector('#feedbackIslandLink').addEventListener('click', event => {
  event.stopPropagation();
  document.querySelector('.nav-item[data-view="results"]').click();
});
function centerFeedbackIsland() {
  const island = document.querySelector('#feedbackIsland');
  const topbar = island?.closest('.topbar');
  if (!island || !topbar) return;
  const topbarRect = topbar.getBoundingClientRect();
  island.style.left = `${window.innerWidth / 2 - topbarRect.left}px`;
}
centerFeedbackIsland();
window.addEventListener('resize', centerFeedbackIsland);
(() => {
  const bar = headerLily.closest('.topbar');
  const saved = Number(localStorage.getItem('studycheck-lily-x'));
  let offset = Number.isFinite(saved) ? saved : null;
  let drag = null;
  const clamp = value => Math.max(0, Math.min(value, bar.clientWidth - headerLily.offsetWidth));
  const apply = value => {
    const x = clamp(value);
    offset = x;
    headerLily.style.left = `${x}px`;
    headerLily.style.right = 'auto';
  };
  if (offset !== null) apply(offset);
  headerLily.addEventListener('pointerdown', event => {
    event.preventDefault();
    const rect = headerLily.getBoundingClientRect();
    drag = {pointerId:event.pointerId, dx:event.clientX-rect.left, dy:event.clientY-rect.top};
    headerLily.setPointerCapture(event.pointerId);
  });
  headerLily.addEventListener('pointermove', event => {
    if (!drag || drag.pointerId !== event.pointerId) return;
    const rect = bar.getBoundingClientRect();
    const x = clamp(event.clientX - rect.left - drag.dx);
    const y = Math.max(0, Math.min(event.clientY - rect.top - drag.dy, bar.clientHeight-headerLily.offsetHeight));
    headerLily.style.left = `${x}px`;
    headerLily.style.top = `${y}px`;
    headerLily.style.right = 'auto';
    headerLily.style.transform = 'none';
    offset = x;
  });
  const endDrag = event => {
    if (!drag || drag.pointerId !== event.pointerId) return;
    drag = null;
    try { localStorage.setItem('studycheck-lily-x', String(clamp(offset ?? bar.clientWidth-headerLily.offsetWidth))); } catch {}
  };
  headerLily.addEventListener('pointerup', endDrag);
  headerLily.addEventListener('pointercancel', endDrag);
  headerLily.addEventListener('keydown', event => {
    const step = event.shiftKey ? 20 : 6;
    const delta = event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0;
    if (!delta) return;
    event.preventDefault();
    apply((offset ?? headerLily.offsetLeft) + delta);
    try { localStorage.setItem('studycheck-lily-x', String(offset)); } catch {}
  });
  window.addEventListener('resize', () => { if (offset !== null) apply(offset); });
})();
document.querySelectorAll('.mode-card').forEach(button => button.addEventListener('click', () => setTheme(button.dataset.theme)));
document.querySelectorAll('[data-color]').forEach(button => button.addEventListener('click', () => setAccent(button.dataset.color)));
document.querySelector('#colorPicker').addEventListener('input', event => setAccent(event.target.value));
document.querySelector('#fullscreenButton').addEventListener('click', async event => {
  const button = event.currentTarget;
  try {
    if (!document.fullscreenElement) await document.documentElement.requestFullscreen();
    else await document.exitFullscreen();
  } catch (error) {
    // WebView2 can reject fullscreen when the window is not focused. Keep the
    // page usable and provide an actionable message instead of an unhandled
    // promise rejection.
    showToast('当前窗口不允许全屏，请先点击页面后重试。');
  }
  button.setAttribute('aria-label', document.fullscreenElement ? '退出全屏' : '全屏');
});
document.querySelector('#menuButton').addEventListener('click', () => document.querySelector('.sidebar').classList.toggle('open'));
document.querySelector('#calendarPrev').addEventListener('click', () => { calendarCursor = new Date(calendarCursor.getFullYear(), calendarCursor.getMonth() - 1, 1); renderStudyCalendar(currentData?.study_activity || {}); });
document.querySelector('#calendarNext').addEventListener('click', () => { calendarCursor = new Date(calendarCursor.getFullYear(), calendarCursor.getMonth() + 1, 1); renderStudyCalendar(currentData?.study_activity || {}); });
document.querySelector('#calendarDays').addEventListener('click', event => {
  const button = event.target.closest('[data-study-date]');
  if (!button) return;
  const row = studyActivity.get(button.dataset.studyDate);
  document.querySelector('#calendarDetail').textContent = row
    ? `${button.dataset.studyDate} · 学习 ${formatMinutes(row.watch_seconds)} · 完成 ${row.completed || 0} 项 · 提交 ${row.submissions || 0} 次`
    : `${button.dataset.studyDate} · 暂无学习记录`;
});
document.querySelectorAll('.nav-item[data-view]').forEach(button => button.addEventListener('click', () => {
  document.querySelectorAll('.nav-item[data-view]').forEach(item => item.classList.remove('active'));
  button.classList.add('active');
  document.querySelectorAll('.workspace-view').forEach(view => view.classList.toggle('active', view.dataset.page === button.dataset.view));
  window.scrollTo({top: 0, behavior: 'auto'});
  document.querySelector('.sidebar').classList.remove('open');
}));
const requestedDevView = new URLSearchParams(window.location.search).get('dev_view');
if (requestedDevView && ['home', 'tasks', 'homework', 'results'].includes(requestedDevView)) {
  document.querySelector(`.nav-item[data-view="${requestedDevView}"]`)?.click();
}
document.querySelectorAll('[data-demo]').forEach(button => button.addEventListener('click', async () => {
  const action = button.dataset.demo;
  if (action === '查看使用指南') showInfo('使用指南', '1. 填写并保存姓名、学校。\n2. 导入老师发布的 Markdown 学习任务。\n3. 下载课程并完整观看视频，在播放器中保存作业。\n4. 选择具体学习日，运行 Codex 自查。\n5. 自查通过后软件自动提交云端；最终结果以教师确认为准。');
  else if (action === '刷新状态') { await loadLocalState(); showToast('状态已刷新'); }
  else if (action === '解析学习任务') document.querySelector('#taskFileInput').click();
  else if (action === '查看课程列表') document.querySelector('[data-view="tasks"]').click();
  else if (action === '开始自查') document.querySelector('[data-view="homework"]').click();
  else if (action === '查看提交结果') document.querySelector('[data-view="results"]').click();
  else if (action === '打开记录目录') openLocation('records');
}));
document.querySelector('#importTaskButton').addEventListener('click', () => document.querySelector('#taskFileInput').click());
document.querySelector('#downloadVideosButton').addEventListener('click', downloadCourse);
document.querySelector('#taskFileInput').addEventListener('change', event => {
  const file = event.target.files[0];
  if (file) importTaskFile(file);
  event.target.value = '';
});
['#courseList', '#tasksCourseList'].forEach(selector => document.querySelector(selector).addEventListener('click', event => { const button = event.target.closest('[data-play-item]'); if (button) openCourseItem(button.dataset.playItem); }));
document.querySelector('#tasksDownloadButton').addEventListener('click', downloadCourse);
document.querySelector('#daySelect').addEventListener('change', event => emitLearningEvent('LEARNING_DAY_SELECTED', {learning_day_key: event.target.value}));
document.querySelector('#refreshResultsButton').addEventListener('click', async () => { await loadLocalState(); const node=document.querySelector('#cloudStatusText'); node.textContent='正在查询云端状态……'; try { const result=await startJob('/api/cloud/status',{},node); const items=result.items||[]; if (currentData && items.length) { currentData.results = mergeCloudResults(currentData.results || [], items); renderResults(currentData.results); renderStatusOverview(currentData.results); renderJourneyAction(currentData.results); } const latestTeacher=items.length?teacherPresentation(items[0]):null; node.textContent=items.length?`云端返回 ${items.length} 条状态记录。教师结论：${latestTeacher.label}`:(result.identity_warning&&result.identity_warning.message?result.identity_warning.message:'云端暂无该学生的提交记录。'); } catch(error){node.textContent=`云端状态暂不可用：${error.message}`;} });
async function refreshTeacherFeedbackSilently(){try{const result=await startJob('/api/cloud/status',{},null);const items=result.items||[];if(currentData&&items.length){currentData.results=mergeCloudResults(currentData.results||[],items);renderResults(currentData.results);renderStatusOverview(currentData.results);renderJourneyAction(currentData.results);}}catch{/* keep local results available offline */}}
async function syncCloudNow(button) {
  if (button.disabled) return;
  const profile = currentData?.profile || {};
  if (!String(profile.student_name || '').trim() || !String(profile.school_name || '').trim()) {
    openIdentityDialog(profile);
    showToast('请先确认姓名和学校，再同步云端。');
    return;
  }
  button.disabled = true;
  button.classList.add('syncing');
  const original = button.innerHTML;
  button.innerHTML = '<span>↻</span>同步中';
  const failed = [];
  try {
    try { await startJob('/api/profile/sync', {}, null); } catch (error) { failed.push(`身份：${error.message}`); }
    const assignments = await syncTeacherAssignments({silent:true});
    if (!assignments || assignments.ok === false) failed.push(`任务：${assignments?.error || '同步失败'}`);
    try { await flushOfflineQueue({silent:true}); } catch (error) { failed.push(`补交：${error.message}`); }
    try { await refreshTeacherFeedbackSilently(); } catch (error) { failed.push(`评分：${error.message}`); }
    const reminders = await refreshStudentReminders({silent:true});
    if (!reminders || (reminders.ok !== true && reminders.success !== true)) failed.push(`提醒：${reminders?.error || '同步失败'}`);
    await loadLocalState();
    if (failed.length) showInfo('云端同步部分完成', `已保留本地数据，以下项目暂未完成：\n\n${failed.join('\n')}`);
    else showToast('云端同步完成：任务、提醒、提交与教师反馈已刷新。', 4200);
  } finally {
    button.disabled = false;
    button.classList.remove('syncing');
    button.innerHTML = original;
  }
}
document.querySelector('#cloudSyncButton').addEventListener('click', event => syncCloudNow(event.currentTarget));
document.querySelector('#updateButton').addEventListener('click', async event => {
  const button=event.currentTarget; button.disabled=true; button.textContent='检查中…';
  try {
    const manifest=await startJob('/api/update/check',{},null);
    if(!manifest.newer){showToast(`当前已是最新版本 v${manifest.current_version}`);return;}
    const detail=`当前版本：v${manifest.current_version}\n最新版本：v${manifest.remote_version}\n\n${manifest.changelog||'该版本包含功能与稳定性更新。'}\n\n是否立即下载并安装？`;
    if(!window.confirm(detail)) return;
    button.textContent='下载中…';
    const downloaded=await startJob('/api/update/download',manifest,null);
    if(downloaded && downloaded.mode === 'hot'){
      showInfo('新版本已就绪', `v${manifest.remote_version} 已在后台准备好，下次启动 StudyCheck 自动生效，当前学习不受影响。`);
      return;
    }
    if(!window.confirm('更新包已下载并通过 SHA-256 校验。现在启动安装并关闭 StudyCheck 吗？')) return;
    const result=await api('/api/update/install',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(downloaded)});
    showInfo('准备更新',result.result.message);
  } catch(error){showInfo('更新未完成',error.message);} finally {button.disabled=false;button.textContent='检查更新';}
});
document.querySelector('#saveProfileButton').addEventListener('click', async () => {
  try {
    const result = await saveIdentity(document.querySelector('#studentNameInput').value, document.querySelector('#schoolNameInput').value, document.querySelector('#recoveryCodeInput').value);
    if (result.result.cloud_recovery_required) showInfo('已进入学习平台', result.result.cloud_message);
    else if (result.result.cloud_pending) showInfo('已保存本地身份', `${result.result.cloud_message}\n\n当前可继续本地学习；联网后请再次点击“保存资料”完成云端绑定。`);
    else showInfo('云端档案已同步', `恢复码：${result.result.recovery_code}\n已恢复课程：${result.result.restored_course_count} 个\n历史提交：${result.result.history_count} 条\n\n请妥善保存恢复码，换电脑时使用。`);
    await loadLocalState();
  } catch (error) { showToast(error.message); }
});
document.querySelector('#profileButton').addEventListener('click', () => openIdentityDialog(currentData?.profile || {}));
document.querySelector('#identityCancelButton').addEventListener('click', () => identityDialog.close());
identityDialog.addEventListener('cancel', event => {
  if (identityRequired) event.preventDefault();
});
document.querySelector('#identityForm').addEventListener('submit', async event => {
  event.preventDefault();
  const button = document.querySelector('#identitySubmitButton');
  const errorNode = document.querySelector('#identityError');
  const studentName = document.querySelector('#identityStudentName').value.trim();
  const schoolName = document.querySelector('#identitySchoolName').value.trim();
  const recoveryCode = document.querySelector('#identityRecoveryCode').value.trim();
  if (!studentName || !schoolName) { errorNode.textContent = '请完整填写姓名和学校。'; return; }
  button.disabled = true; button.textContent = '正在保存…'; errorNode.textContent = '';
  try {
    const saved = await saveIdentity(studentName, schoolName, recoveryCode);
    identityDialog.close();
    if (saved.result.cloud_recovery_required) showInfo('已进入学习平台', saved.result.cloud_message);
    else if (saved.result.cloud_pending) showInfo('已进入离线模式', `${saved.result.cloud_message}\n\n联网后请在个人资料中重试同步。`);
    else showInfo('身份与云端档案已同步', `恢复码：${saved.result.recovery_code}\n历史提交：${saved.result.history_count} 条\n\n请保存该恢复码。`);
    await loadLocalState();
    await syncTeacherAssignments({silent:true});
    await refreshStudentReminders({silent:true});
  } catch (error) { errorNode.textContent = error.message || '身份保存失败，请重试。'; }
  finally { button.disabled = false; button.textContent = '进入学习平台'; }
});
document.querySelectorAll('[data-action="requirements"]').forEach(button => button.addEventListener('click', async () => { try { const payload = await api('/api/task/requirements'); showInfo(payload.result.title, payload.result.text); } catch (error) { showToast(error.message); } }));
document.querySelectorAll('[data-action="source-preview"]').forEach(button => button.addEventListener('click', async () => { try { const payload = await api('/api/task/source'); showInfo(`任务原文 · ${payload.result.title}`, payload.result.text); } catch (error) { showToast(error.message); } }));
document.querySelectorAll('[data-action="evidence"]').forEach(button => button.addEventListener('click', async () => {
  try {
    const payload = await api('/api/evidence'); const result=payload.result||{}; const items=Array.isArray(result.items)?result.items:[];
    const lines=items.map((item,index)=>`${index+1}. ${item.title}\n   学习日：${item.day_label}｜有效观看：${formatMinutes(item.watch_seconds)}｜进度：${Math.round(Number(item.watch_ratio||0)*100)}%｜作业：${item.homework_status}`);
    showInfo(`学习证据 · ${result.title||'当前任务'}`,lines.length?lines.join('\n\n'):'当前任务还没有学习证据。');
  } catch(error) { showToast(error.message); }
}));
document.querySelectorAll('[data-action="logs"]').forEach(button => button.addEventListener('click', async () => { try { const payload=await api('/api/logs/recent'); showInfo('最近运行日志',payload.result.text); } catch(error) { showToast(error.message); } }));
document.querySelectorAll('[data-action="open-course"]').forEach(button => button.addEventListener('click', () => openLocation('course')));
async function openLocation(kind) { try { const payload = await api('/api/open-location', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind})}); showToast(`已打开：${payload.result.path}`); } catch(error) { showToast(error.message); } }
async function startJob(path, body, statusNode) {
  const payload = await api(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body || {})});
  const result = await pollJob(payload.job_id);
  if (statusNode) statusNode.textContent = result.summary || result.message || '处理完成。';
  return result;
}
document.querySelector('#codexCheckButton').addEventListener('click', async () => { const node=document.querySelector('#selfCheckStatus'); node.textContent='正在检测 Codex CLI……'; try { const result=await startJob('/api/codex/check',{},node); node.textContent=result.message; showToast(result.message); } catch(error){ node.textContent=error.message; showToast(error.message); } });
document.querySelector('#codexRepairButton').addEventListener('click', async event => { const node=document.querySelector('#selfCheckStatus'); event.currentTarget.disabled=true; node.textContent='正在修复 Codex 环境……'; try { const result=await startJob('/api/codex/repair',{},node); node.textContent=result.message; showInfo('Codex 修复结果',result.message); } catch(error){node.textContent=error.message;showInfo('Codex 修复失败',error.message);} finally {event.currentTarget.disabled=false;} });
document.querySelector('#selfCheckButton').addEventListener('click', async event => {
  const dayKey = document.querySelector('#daySelect').value;
  const videoId = document.querySelector('#selfCheckVideoSelect').value;
  const node = document.querySelector('#selfCheckStatus');
  const button = event.currentTarget;
  if (!dayKey) { showToast('请先选择具体学习日'); return; }
  if (!videoId) { showToast('请选择本次要自查的一条视频作业'); return; }
  button.disabled = true;
  try {
    const data = await loadReadiness(dayKey, videoId);
    if (!data) {
      node.textContent = `暂时无法读取提交条件：${readinessError || '请刷新后重试'}`;
      showToast(node.textContent);
      return;
    }
    if (!data.ready) {
      const body = `<ul class="readiness-list">${(data.checks || []).map(item => `<li class="${item.passed ? 'pass' : 'fail'}"><span class="readiness-mark">${item.passed ? '✓' : '!'}</span><span>${escapeHtml(item.label)}<small>${escapeHtml(item.detail)}</small></span></li>`).join('')}</ul>`;
      await showConfirm('还不能开始自查', body, '返回继续修改');
      node.textContent = '提交条件未满足，请先补齐上方清单。';
      return;
    }
    const deadlineLine = (data.deadline && data.deadline.enabled)
      ? `<p>截止时间 ${escapeHtml(data.deadline.deadline_text)}，${escapeHtml(data.deadline.remaining_text)}；逾期提交会被标记。</p>`
      : '';
    const submittedCount = Number(data.submitted_video_count || 0);
    const selectedLabel = document.querySelector('#selfCheckVideoSelect').selectedOptions[0]?.textContent || '当前视频';
    const body = `<p>本次只检查并提交：${escapeHtml(selectedLabel)}。</p><p>前面已通过的视频不会再次送入 Codex，也不会影响本次结论。</p><p>自查通常需要几分钟，开始后请不要关闭窗口。</p>${deadlineLine}`;
    const confirmed = await showConfirm('确认开始自查', body, '开始自查');
    if (!confirmed) { node.textContent = '已取消，可以继续修改后再自查。'; return; }
    node.textContent = '正在启动自查……';
    const result = await startJob('/api/self-check', { day_key: dayKey, video_id: videoId }, node);
    renderSelfCheckResult(result, node);
    await loadLocalState();
  } catch (error) {
    node.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
document.querySelector('#resultList').addEventListener('click', async event => { const detail=event.target.closest('[data-result-detail]'); if(detail && currentData){ const row=(currentData.results||[]).find(item=>item.id===detail.dataset.resultDetail); if(row) { emitLearningEvent('FEEDBACK_VIEWED',{submission_id:row.submission_id||row.id||''}); const teacher=teacherPresentation(row); const teacherNote=String(row.teacher_note||row.comment||'').trim(); showInfo('提交详细结论', `AI 初评：\n${row.summary}\n\n问题：\n${(row.issues||[]).join('\n')||'无'}\n\n建议：\n${(row.suggestions||[]).join('\n')||'无'}\n\n教师结论：${teacher.label}${teacherNote?`\n教师反馈：${teacherNote}`:''}`); } } const retry=event.target.closest('[data-retry-cloud]'); if(retry){retry.disabled=true;try{const result=await startJob('/api/cloud/retry',{submission_id:retry.dataset.retryCloud},null);showInfo(result.ok?'云端提交成功':'云端提交未完成',result.error||result.message||'处理完成');await loadLocalState();}catch(error){showInfo('重试失败',error.message);}finally{retry.disabled=false;}} const report=event.target.closest('[data-open-report]'); if(report) openLocation('records'); });
function formatReminderResult(result) {
  const date = String(result?.date || '今天');
  const missing = Array.isArray(result?.missing_assignments) ? result.missing_assignments : [];
  const notifications = Array.isArray(result?.notifications) ? result.notifications : [];
  if (!result || (result.ok !== true && result.success !== true)) {
    return `提醒读取失败：${String(result?.message || result?.error || '请稍后重试')}`;
  }
  if (notifications.length || missing.length) {
    const teacherLines = notifications.map((item, index) => `${index + 1}. ${String(item?.message || '老师发来一条作业提醒')}`);
    const names = missing.map((item) => String(item?.assignment_name || item?.title || item || '未命名作业'));
    const sections = [];
    if (teacherLines.length) sections.push(`老师提醒：\n${teacherLines.join('\n')}`);
    if (names.length) sections.push(`${date} 还有 ${names.length} 项作业未提交：\n${names.map((name, index) => `${index + 1}. ${name}`).join('\n')}`);
    sections.push('请完成学习、保存作业并通过自查后提交。');
    return sections.join('\n\n');
  }
  const submitted = Number(result.submitted_today_count || 0);
  const expected = Number(result.expected_count || 0);
  if (expected > 0) return `${date} 今日应提交 ${expected} 项，已提交 ${submitted} 项；当前没有缺交项。`;
  if (submitted > 0) return `${date} 已提交 ${submitted} 项，当前没有缺交项。`;
  return `${date} 暂无需要提醒的作业。老师发布任务后，这里会自动显示今日待办。`;
}
let reminderPolling = false;
async function refreshStudentReminders({silent=false}={}) {
  if (reminderPolling) return null;
  reminderPolling = true;
  try {
    const result = await startJob('/api/reminders',{},null);
    const notifications = Array.isArray(result?.notifications) ? result.notifications : [];
    const seenKey = 'studycheck:shown-reminders';
    let shown = [];
    try { shown = JSON.parse(localStorage.getItem(seenKey) || '[]'); } catch (_) { shown = []; }
    if (!Array.isArray(shown)) shown = [];
    const fresh = notifications.filter(item => item?.notification_id && !shown.includes(item.notification_id));
    if (fresh.length) {
      const next = [...new Set([...shown, ...fresh.map(item => item.notification_id)])].slice(-200);
      localStorage.setItem(seenKey, JSON.stringify(next));
      showInfo('老师发来作业提醒', fresh.map(item => String(item.message || '请查看作业任务')).join('\n'));
      showToast(`收到 ${fresh.length} 条老师提醒，点击“今日提醒”可查看。`, 7000);
      if ('Notification' in window && Notification.permission === 'granted') {
        const latest = fresh[0];
        const popup = new Notification('StudyCheck · 作业提醒', {body: String(latest.message || '老师发来作业提醒'), tag: latest.notification_id});
        popup.onclick = () => { window.focus(); document.querySelector('#reminderButton')?.click(); popup.close(); };
      }
    }
    if (!silent && !fresh.length) showInfo(notifications.length ? '老师提醒' : '今日提交提醒', formatReminderResult(result));
    if (!silent && notifications.length) {
      await api('/api/reminders/ack', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({notification_ids:notifications.map(item=>item.notification_id).filter(Boolean)}),
      });
      emitLearningEvent('REMINDER_READ', {notification_ids: notifications.map(item => item.notification_id).filter(Boolean)});
    }
    return result;
  } catch(error) {
    if (!silent) showInfo('提醒刷新失败',error.message);
    return null;
  } finally {
    reminderPolling = false;
  }
}
document.querySelector('#reminderButton').addEventListener('click', () => {
  if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission().catch(() => {});
  refreshStudentReminders();
});
setInterval(() => { if (!document.hidden) refreshStudentReminders({silent:true}); }, 60000);
document.querySelector('#syncTaskCenter').addEventListener('click', async event => { event.currentTarget.disabled=true; try { await syncTeacherAssignments({silent:false}); await loadLocalState(); } finally { event.currentTarget.disabled=false; } });
async function flushOfflineQueue({silent=false}={}) { if(offlineFlushRunning)return; offlineFlushRunning=true; try { const result=await startJob('/api/cloud/retry-pending',{},null); if(!silent) showInfo(result.ok?'离线队列已处理':'部分任务仍待补交',result.processed?`本次处理 ${result.processed} 条。`:'当前没有待补交任务。'); await loadLocalState(); } catch(error) { if(!silent)showInfo('补交未完成',error.message); } finally { offlineFlushRunning=false; } }
document.querySelector('#flushOfflineQueue').addEventListener('click',()=>flushOfflineQueue({silent:false}));
document.querySelector('#taskCenterList').addEventListener('click',async event=>{const start=event.target.closest('[data-start-assignment]');if(start){start.disabled=true;emitLearningEvent('ASSIGNMENT_SELECTED',{assignment_id:start.dataset.assignmentId||'',path:start.dataset.startAssignment});try{await api('/api/assignments/activate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:start.dataset.startAssignment})});await loadLocalState();showToast('作业已载入，可开始学习。');}catch(error){showInfo('作业载入失败',error.message);}finally{start.disabled=false;}return;}const button=event.target.closest('[data-focus-assignment]');if(!button)return;const input=document.querySelector('#focusTask');input.value=button.dataset.focusAssignment;input.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('.focus-studio').scrollIntoView({behavior:'smooth',block:'center'});showToast('已关联到番茄钟，不影响作业提交门禁。');});
async function syncTeacherAssignments({silent=false}={}) {
  if (assignmentSyncRunning) return null;
  assignmentSyncRunning = true;
  try {
    const result = await startJob('/api/assignments/sync',{},null);
    // The sync job writes the assignment cache/documents on disk. Refresh the
    // task centre even when the version was seen before; otherwise teacher
    // edits and a newly downloaded MD remain invisible until app restart.
    await loadLocalState();
    const syncErrors = Array.isArray(result?.errors) ? result.errors : [];
    if (result?.ok === false && result?.source !== 'cache') {
      if (!silent) showInfo('作业同步失败', result?.error || '暂时无法连接老师发布服务。');
      return result;
    }
    const fresh = Array.isArray(result?.new_assignments) ? result.new_assignments : [];
    if (!fresh.length) {
      if (!silent) showToast(syncErrors.length ? `已同步，但有 ${syncErrors.length} 份作业原文未能保存。` : '已同步，暂无老师新发布的作业。');
      return result;
    }
    const lines = fresh.map((item,index) => `${index + 1}. ${item.title}（v${item.task_version || 1}）`);
    const newest = fresh.find(item => item.path) || null;
    const shouldOpen = window.confirm(`老师发布了 ${fresh.length} 项新作业：\n\n${lines.join('\n')}\n\n是否现在导入最新作业？`);
    if (shouldOpen && newest) {
      await api('/api/assignments/activate', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:newest.path}),
      });
      await loadLocalState();
      showToast(`已导入：${newest.title}`, 4200);
    }
    return result;
  } catch(error) {
    if (!silent) showInfo('作业同步失败',error.message);
    return null;
  } finally {
    assignmentSyncRunning = false;
  }
}
document.querySelector('#cancelHomeworkButton').addEventListener('click', () => {
  if (!homeworkDirty || window.confirm('作业有未保存内容，确定关闭吗？')) homeworkDialog.close();
});
const playerDialog = document.querySelector('#playerDialog');
const playerFrame = document.querySelector('#playerFrame');
const playerLoadStatus = document.querySelector('#playerLoadStatus');
function closeEmbeddedPlayer() {
  // Stop media/network work when the modal is closed; merely hiding an iframe
  // leaves the video and progress timers running in the background.
  playerFrame.src = 'about:blank';
}
playerDialog.addEventListener('close', closeEmbeddedPlayer);
playerDialog.addEventListener('cancel', closeEmbeddedPlayer);
document.querySelector('#playerFullscreenButton').addEventListener('click', async event => {
  try {
    if (document.fullscreenElement === playerDialog) await document.exitFullscreen();
    else if (playerDialog.requestFullscreen) await playerDialog.requestFullscreen();
    else await playerFrame.requestFullscreen();
    event.currentTarget.setAttribute('aria-label', document.fullscreenElement ? '退出视频全屏' : '放大视频');
  } catch { showToast('当前环境不支持视频全屏，请使用播放器内的全屏按钮。'); }
});
playerFrame.addEventListener('load', () => {
  if (playerFrame.src && playerFrame.src !== 'about:blank') playerLoadStatus.textContent = '已加载';
});
playerFrame.addEventListener('error', () => { playerLoadStatus.textContent = '加载失败，请关闭后重试'; });
document.querySelector('#closeHomeworkButton').addEventListener('click', () => {
  if (homeworkDirty && !window.confirm('作业有未保存内容，确定关闭吗？')) return;
  homeworkDialog.close();
});
document.querySelector('#homeworkFields').addEventListener('input', () => { homeworkDirty = true; });
document.querySelector('#homeworkFields').addEventListener('input', () => {
  clearTimeout(homeworkDraftTimer);
  homeworkDraftTimer = setTimeout(() => writeHomeworkDraft(document.querySelector('#homeworkForm')), 350);
});
homeworkDialog.addEventListener('cancel', event => {
  if (homeworkDirty && !window.confirm('作业有未保存内容，确定关闭吗？')) event.preventDefault();
});
document.querySelector('#homeworkForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form=event.currentTarget; const answers={};
  form.querySelectorAll('[data-homework-key]').forEach(field=>answers[field.dataset.homeworkKey]=field.value);
  const saveButton = form.querySelector('button[type="submit"]');
  saveButton.disabled = true; saveButton.textContent = '保存中…';
  try {
    await api('/api/homework',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_id:form.dataset.itemId,answers})});
    homeworkDirty = false; clearTimeout(homeworkDraftTimer);
    try { localStorage.removeItem(homeworkDraftKey(form.dataset.itemId)); } catch { /* storage may be unavailable */ }
    homeworkDialog.close(); showToast('作业已保存'); await loadLocalState();
    await loadReadiness(
      String(document.querySelector('#daySelect').value || ''),
      String(document.querySelector('#selfCheckVideoSelect').value || '')
    );
  } catch(error){showToast(error.message);} finally {saveButton.disabled = false; saveButton.textContent = '保存作业';}
});
window.addEventListener('beforeunload', event => {
  if (!homeworkDirty) return;
  event.preventDefault(); event.returnValue = '';
});
document.querySelector('#homeworkFields').addEventListener('click', async event => {
  const addButton = event.target.closest('[data-attach-field]');
  if (addButton) { document.querySelector(`[data-attach-input="${CSS.escape(addButton.dataset.attachField)}"]`).click(); return; }
  const previewButton = event.target.closest('[data-attach-preview]');
  if (previewButton) { await previewAttachment(previewButton); return; }
  const deleteButton = event.target.closest('[data-attach-delete]');
  if (deleteButton) await deleteAttachment(deleteButton);
});
document.querySelector('#homeworkFields').addEventListener('change', async event => { const input=event.target.closest('[data-attach-input]'); if(!input||!input.files[0])return; const file=input.files[0]; if(file.size>20*1024*1024){showToast('单个附件不能超过 20 MB');return;} try { const content=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]||'');reader.onerror=reject;reader.readAsDataURL(file);}); await api('/api/homework/attachment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_id:document.querySelector('#homeworkForm').dataset.itemId,field_key:input.dataset.attachInput,file_name:file.name,content_type:file.type,content})}); showToast('附件已保存'); await openHomework(document.querySelector('#homeworkForm').dataset.itemId); } catch(error){showToast(error.message);} });
document.querySelector('.study-compass').addEventListener('click', event => {
  const compass = event.currentTarget;
  const paused = compass.classList.toggle('paused');
  compass.setAttribute('aria-label', paused ? '学习罗盘，动画已暂停' : '学习罗盘，动画播放中');
  showToast(paused ? '学习罗盘已暂停' : '学习罗盘继续旋转');
});
loadLocalState().then(() => {
  if (!identityRequired) {
    startJob('/api/profile/sync', {}, null).then(() => loadLocalState()).catch(() => {});
    syncTeacherAssignments({silent:true});
    refreshStudentReminders({silent:true});
  }
});
// Teacher publishing is expected to feel immediate. A 30-second read-only
// poll is cheap and also runs when the window becomes active again.
setInterval(() => { if (!identityRequired && navigator.onLine) syncTeacherAssignments({silent:true}); }, 30 * 1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!identityRequired&&navigator.onLine)syncTeacherAssignments({silent:true});});
window.addEventListener('focus',()=>{if(!identityRequired&&navigator.onLine)syncTeacherAssignments({silent:true});});
setInterval(() => { if (!identityRequired) startJob('/api/profile/sync', {}, null).then(() => loadLocalState()).catch(() => {}); }, 5 * 60 * 1000);
setInterval(() => { if (!identityRequired) refreshStudentReminders({silent:true}); }, 2 * 60 * 1000);
setInterval(() => { if (!identityRequired && navigator.onLine) refreshTeacherFeedbackSilently(); }, 60 * 1000);
setInterval(() => { if (!identityRequired && navigator.onLine && currentData?.sync_queue?.pending_count) flushOfflineQueue({silent:true}); }, 2 * 60 * 1000);
window.addEventListener('online',()=>{if(!identityRequired)flushOfflineQueue({silent:true});});
updateClockHands();
setInterval(updateClockHands, 30000);
