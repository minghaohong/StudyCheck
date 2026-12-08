const root = document.documentElement;
const toast = document.querySelector('#toast');
if (toast) {
  const toastCloseButton = toast.querySelector('.toast-close');
  if (toastCloseButton) toastCloseButton.addEventListener('click', hideToast);
}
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
// ==== 主题偏好双写：localStorage 快，服务端才是权威（P03）====
// localStorage 按 origin 隔离，端口一变就整库丢失；底图是 base64，撞配额还会静默失败。
// 所以每次改主题都同步一份到 user_data/data/ui_preferences.json，启动时再拿它补齐。
let preferencesHydrated = false;
let preferenceSaveTimer = null;
function collectPreferences() {
  const accents = {};
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index) || '';
      if (key.startsWith('studycheck-accent:')) {
        accents[key.slice('studycheck-accent:'.length)] = localStorage.getItem(key) || '';
      }
    }
  } catch {}
  return {
    theme: root.dataset.theme || '',
    accent: localStorage.getItem('studycheck-accent') || '',
    accents,
    custom_themes: customThemes,
  };
}
function syncPreferences() {
  if (!preferencesHydrated) return; // 还没跟服务端对齐，别用本地空值把它覆盖掉
  clearTimeout(preferenceSaveTimer);
  preferenceSaveTimer = setTimeout(() => {
    try {
      fetch('/api/ui/preferences', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-StudyCheck-Session': sessionToken},
        body: JSON.stringify(collectPreferences()),
      }).catch(() => {});
    } catch {}
  }, 800);
}
async function hydratePreferencesFromServer() {
  try {
    const response = await fetch('/api/ui/preferences', {cache: 'no-store', headers: {'X-StudyCheck-Session': sessionToken}});
    const payload = await response.json();
    const prefs = (payload && payload.ok && payload.result) || null;
    if (!prefs || typeof prefs !== 'object') return;
    const serverThemes = prefs.custom_themes && typeof prefs.custom_themes === 'object' ? prefs.custom_themes : {};
    if (Object.keys(serverThemes).length && !Object.keys(customThemes).length) {
      Object.assign(customThemes, serverThemes);
      try { localStorage.setItem('studycheck-custom-themes', JSON.stringify(customThemes)); } catch {}
      renderCustomThemes();
    }
    const accents = prefs.accents && typeof prefs.accents === 'object' ? prefs.accents : {};
    Object.entries(accents).forEach(([key, value]) => {
      try { if (!localStorage.getItem(`studycheck-accent:${key}`)) localStorage.setItem(`studycheck-accent:${key}`, String(value)); } catch {}
    });
    if (!localStorage.getItem('studycheck-accent') && prefs.accent) {
      try { localStorage.setItem('studycheck-accent', String(prefs.accent)); } catch {}
    }
    const localTheme = localStorage.getItem('studycheck-theme');
    const serverTheme = String(prefs.theme || '');
    if (serverTheme && (serverTheme !== localTheme || !localTheme)) {
      // 重新应用一次：既补回丢失的选择，也强制浏览器重绘合成层
      // （现场「看一会儿视频回来才变色」就是旧背景停在合成层里没失效）。
      setTheme(serverTheme);
    }
  } catch {} finally {
    preferencesHydrated = true;
  }
}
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
  syncPreferences();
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
  syncPreferences();
}

const TOAST_DEFAULT_MS = 5000;
const TOAST_IMPORTANT_MS = 8000;

function hideToast() {
  clearTimeout(showToast.timer);
  toast.classList.remove('show');
}

function showToast(message, durationMs, options) {
  const textNode = toast.querySelector ? toast.querySelector('.toast-text') : null;
  if (textNode) textNode.textContent = message;
  else toast.textContent = message;
  const important = durationMs === 'important' || Boolean(options && options.important);
  const closeButton = toast.querySelector ? toast.querySelector('.toast-close') : null;
  if (closeButton) closeButton.hidden = !important;
  toast.classList.toggle('toast-important', important);
  toast.classList.add('show');
  clearTimeout(showToast.timer);
  const delay = important
    ? TOAST_IMPORTANT_MS
    : (typeof durationMs === 'number' ? Math.max(durationMs, TOAST_DEFAULT_MS) : TOAST_DEFAULT_MS);
  showToast.timer = setTimeout(hideToast, delay);
}

function formatMinutes(seconds) {
  const minutes = Math.floor(Number(seconds || 0) / 60);
  if (minutes < 60) return `${minutes} 分钟`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

function formatDateTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString('zh-CN', {year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false});
}

function courseActionLabel(item) {
  if (item.no_video) return '填写作业';
  if (item.online) return item.completed ? '再次在线学习' : '在线学习';
  if (!item.downloaded && item.needs_download) return '先下载这条';
  return item.completed ? '再次学习' : '播放并作业';
}

function courseRowsHtml(items) {
  return items.map(item => `
    <div class="course-row" data-item-id="${String(item.id).replaceAll('"', '&quot;')}">
      <span class="course-row-index" title="本课程第 ${item.position || item.index || 0} 个视频">${item.position || item.index || '—'}</span>
      <div><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(item.day_label)} · 已学习 ${Math.round(item.watch_ratio * 100)}%${item.duration_missing ? ' · <span class="tag-missing-duration" title="任务文件没有写时长，本地也还没下到视频；此时观看门槛会按兜底值计算">片长未知</span>' : ''}${item.audio_missing ? ` · <button type="button" class="tag-missing-duration tag-audio-missing" data-force-download="${String(item.id).replaceAll('"', '&quot;')}" title="这个文件下载时就没有音轨，点这里重新下载一遍">无声 · 点此重下</button>` : ''}</small></div>
      <button class="course-state ${item.completed ? '' : 'pending'}" data-play-item="${String(item.id).replaceAll('"', '&quot;')}">${courseActionLabel(item)}</button>
      <button class="secondary small" data-note-item="${String(item.id).replaceAll('"', '&quot;')}" title="给这一集记一条笔记">记笔记</button>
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

/* 数据完整度提示：源文件丢失 / 缺配置 / 缺片长，都必须说清楚下一步做什么 */
function renderDataHealth(course) {
  const node = document.querySelector('#dataHealthNotice');
  if (!node) return;
  const notices = [];
  if (course.markdown_missing) {
    notices.push({
      level: 'error',
      text: `任务源文件已不在原位置（${course.markdown_path || '路径未知'}），课程内容无法继续读取。请重新导入这份 .md 任务文件。`,
    });
  }
  if (course.task_config_missing && String(course.markdown_path || '').trim()) {
    notices.push({
      level: 'warning',
      text: '这门课的分天与题目配置缺失，观看门槛只能按兜底值计算。点击「重新解析课程」可以从任务文件重建。',
    });
  }
  const missing = Number(course.duration_missing_count || 0);
  if (missing > 0) {
    notices.push({
      level: 'warning',
      text: `有 ${missing} 个视频没有时长（共 ${course.total_count || 0} 个）。缺时长时观看门槛按兜底值算，容易出现「看完了进度不动」。点击「重新解析课程」可以按本地视频文件补回。`,
    });
  }
  const lostCourses = Array.isArray(course.missing_markdown_courses) ? course.missing_markdown_courses : [];
  if (lostCourses.length) {
    const names = lostCourses.slice(0, 3).map(item => item.title).join('、');
    notices.push({
      level: 'warning',
      text: `还有 ${lostCourses.length} 门课的记录在，但任务文件已经找不到了（${names}${lostCourses.length > 3 ? ' 等' : ''}）。这些课程的作业与进度仍保留，重新导入同一份任务文件即可接回。`,
    });
  }
  if (!notices.length) {
    node.hidden = true;
    node.textContent = '';
    node.dataset.level = '';
    return;
  }
  node.hidden = false;
  node.dataset.level = notices.some(item => item.level === 'error') ? 'error' : 'warning';
  node.innerHTML = notices.map(item => `<p data-level="${item.level}">${escapeHtml(item.text)}</p>`).join('');
}

/* Y02：打开课程时自动重扫下载状态。下载数是后端每次快照按磁盘现态现算的
 * （course.download_summary），不再沿用上次下载跑出来的旧文案；重扫失败时
 * error 非空，必须把失败原样展示，不静默显示旧数。无课程 / 无视频时不碰
 * 这两行（下载 / 重新解析动作自己会写状态）。 */
function renderDownloadSummary(summary) {
  const nodes = [document.querySelector('#homeDownloadStatus'), document.querySelector('#tasksDownloadStatus')].filter(Boolean);
  if (!summary || typeof summary !== 'object') return;
  if (summary.error) {
    const message = `下载状态重扫失败：${summary.error}。当前显示的仍是旧数，请点“重新体检”。`;
    nodes.forEach(node => { node.textContent = message; node.dataset.state = 'error'; });
    return;
  }
  const total = Number(summary.total_videos || 0);
  if (!total) return;
  const downloaded = Number(summary.downloaded || 0);
  const failed = Number(summary.failed || 0);
  const pending = Number(summary.pending || 0);
  const errorCount = Number(summary.rescan_error_count || 0);
  const message = `已下载 ${downloaded} 项，${failed} 项失败，${pending} 项待下载（共 ${total} 个视频；打开课程时已自动重扫本地文件${errorCount ? `，其中 ${errorCount} 项重扫失败、数字可能不全` : ''}）。`;
  nodes.forEach(node => { node.textContent = message; node.dataset.state = failed || errorCount ? 'warning' : 'success'; });
}

let reparseRunning = false;

async function reparseCourse() {
  if (reparseRunning) {
    showToast('正在重新解析，请稍候。');
    return;
  }
  const button = document.querySelector('#reparseCourseButton');
  reparseRunning = true;
  const originalText = button ? button.textContent : '重新解析课程';
  if (button) { button.disabled = true; button.textContent = '正在解析…'; }
  const setStatus = (message, kind = 'running') => {
    const node = document.querySelector('#homeDownloadStatus');
    if (!node) return;
    node.textContent = message;
    node.dataset.state = kind;
    node.style.whiteSpace = 'pre-line';
  };
  setStatus('正在准备重新解析课程……');
  try {
    const response = await fetchWithTimeout('/api/course/reparse', {
      method: 'POST',
      headers: {'X-StudyCheck-Session': sessionToken},
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.error || '无法开始重新解析');
    const result = await pollJob(payload.job_id, message => setStatus(message));
    await loadLocalState();
    const filled = Number(result?.duration_filled || 0);
    const left = Number(result?.duration_missing_count || 0);
    const summary = String(result?.message || '重新解析完成。');
    const state = left > 0 ? 'warning' : 'success';
    setStatus(summary, state);
    showToast(summary, 9000);
    const warnings = Array.isArray(result?.import_warnings) ? result.import_warnings : [];
    if (warnings.length) {
      showInfo('重新解析提示', [`补回片长 ${filled} 个，仍缺 ${left} 个。`, ...warnings].join('\n'));
    }
  } catch (error) {
    const message = `${error.message || '重新解析失败'}`;
    setStatus(message, 'error');
    showToast(message, 'important');
  } finally {
    reparseRunning = false;
    if (button) { button.disabled = false; button.textContent = originalText; }
  }
}

function showInfo(title, content, htmlContent) {
  document.querySelector('#infoDialogTitle').textContent = title;
  const node = document.querySelector('#infoDialogContent');
  if (htmlContent) node.innerHTML = htmlContent;
  else node.textContent = content || '暂无内容。';
  // D1：其余 showModal 调用点都判了 !dialog.open，这里没判——对话框已开
  // 时 showModal() 抛 InvalidStateError，一次成功的详情加载会被 catch
  // 成“课程详情加载失败”。已开时只换内容，不再调 showModal。
  if (!infoDialog.open) infoDialog.showModal();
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
  } catch (error) { showToast(error.message, 'important'); }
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
  } catch (error) { showToast(error.message, 'important'); }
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
  if (!response.ok || !payload.ok) {
    const detail = payload.error;
    // 404 不贴原文：服务端没给中文说明时，给一句人话；状态码与路径仍挂在
    // error 对象上供诊断（buildDiagnosticText 会带上），不进界面文案。
    const fallback = response.status === 404 ? '这个功能找不到了，请稍后再试。' : `操作失败（HTTP ${response.status}）`;
    const message = typeof detail === 'string' ? detail : detail?.message || fallback;
    // 把错误码、HTTP 状态、请求路径一起带出去：只有一句中文提示时，
    // 学生说不清、老师也查不到，最后只能「再试一次」。
    const failure = new Error(message);
    failure.code = (typeof detail === 'object' && detail && detail.code) || payload.error_code || `HTTP_${response.status}`;
    failure.status = response.status;
    failure.path = path;
    throw failure;
  }
  return payload;
}

function buildDiagnosticText(error, context) {
  const profile = currentData?.profile || {};
  const course = currentData?.course || {};
  return [
    'StudyCheck 操作诊断',
    '时间：' + new Date().toLocaleString(),
    '操作：' + (context || '操作失败'),
    '错误码：' + (error?.code || '无'),
    '错误：' + (error?.message || String(error || '')),
    '请求：' + (error?.path || ''),
    'HTTP：' + (error?.status || ''),
    '学生：' + (profile.student_name || '') + ' @ ' + (profile.school_name || ''),
    '课程：' + (course.title || '') + (course.markdown_path ? '（' + course.markdown_path + '）' : ''),
    '最近同步：' + (document.querySelector('#syncPillText')?.textContent || '未知'),
    '版本：' + (currentData?.app?.version || '未知'),
  ].join('\n');
}

async function showActionError(title, error, context) {
  const text = buildDiagnosticText(error, context);
  const mutedStyle = 'color:var(--muted);font-size:12px;margin-top:6px';
  const body = `<p>${escapeHtml(error?.message || '操作失败')}</p>`
    + `<p style="${mutedStyle}">错误码：${escapeHtml(error?.code || '无')}</p>`
    + `<p style="${mutedStyle}">复制下面这段发给老师，能直接定位问题；不要只发“失败了”。</p>`
    + `<textarea class="diagnostic-text" readonly rows="8">${escapeHtml(text)}</textarea>`;
  try {
    await showConfirm(title, body, '关闭');
  } catch {
    showToast(error?.message || '操作失败');
  }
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

let renderedDayCourseKey = '';
function renderDays(days, items = [], course = {}, profile = {}) {
  const select = document.querySelector('#daySelect');
  const previous = String(select.value || '');
  const courseKey = [profile.school_name || '', profile.student_name || '', course.title || ''].join('|');
  let remembered = '';
  try { remembered = localStorage.getItem(`studycheck-day:${courseKey}`) || ''; } catch (_) {}
  select.innerHTML = days.length
    ? '<option value="">请选择具体学习日</option>' + days.map(day => `<option value="${escapeHtml(day.key)}">${escapeHtml(day.label)}</option>`).join('')
    : '<option value="">请先导入任务</option>';
  const available = new Set(days.map(day => String(day.key)));
  const firstUnfinished = items.find(item => !item.completed && available.has(String(item.day_key || '')))?.day_key || '';
  const selected = (renderedDayCourseKey === courseKey && available.has(previous) && previous)
    || (available.has(remembered) && remembered)
    || firstUnfinished || days[days.length - 1]?.key || '';
  select.value = selected;
  renderedDayCourseKey = courseKey;
}

function selfCheckCardStatusText(item) {
  if (String(item.homework_status || 'not_started') === 'not_started') return '尚未保存作业';
  if (item.self_check_status === 'checked') return '已自查';
  if (item.self_check_status === 'stale') return '答案已修改，需重查';
  return '未自查';
}

function updateSelfCheckCount() {
  const counter = document.querySelector('#selfCheckCardsCount');
  const select = document.querySelector('#selfCheckVideoSelect');
  if (!counter || !select) return;
  const total = [...select.options].filter(option => option.value).length;
  const picked = [...select.selectedOptions].filter(option => option.value).length;
  counter.textContent = total ? `已选 ${picked} / ${total} 张` : '已选 0 张';
  counter.classList.toggle('warn', total > 0 && picked === 0);
}

function syncSelfCheckSelectionFromSelect() {
  const select = document.querySelector('#selfCheckVideoSelect');
  if (!select) return;
  const picked = new Set([...select.selectedOptions].map(option => option.value));
  document.querySelectorAll('#selfCheckCards .selfcheck-card').forEach(card => {
    const input = card.querySelector('input[type="checkbox"]');
    if (!input) return;
    const on = picked.has(input.value);
    input.checked = on;
    card.classList.toggle('is-selected', on);
  });
  updateSelfCheckCount();
}

function renderSelfCheckVideos(dayKey) {
  const select = document.querySelector('#selfCheckVideoSelect');
  const cards = document.querySelector('#selfCheckCards');
  if (!select) return;
  select.multiple = true;
  // select 仍是要提交的数据源（其它逻辑都读 selectedOptions），
  // 界面上换成逐卡复选框：原生多选要按 Ctrl，学生根本不知道要按。
  const previous = new Set([...select.selectedOptions].map(option => option.value));
  const items = Array.isArray(currentData?.course?.items) ? currentData.course.items : [];
  // 严格按 day_key 过滤会因「自由安排（单池、不设学习日）」的课程出现空列表：
  // 这类 MD 的 daySelect 选中值可能与 items 的 day_key 不一致，学生就会看到
  // 「有卡但一张都不显示、选不了」。已选了具体学习日却过滤不到任何卡时，
  // 回退为显示全部（保证永远能选）；没选学习日时仍按设计提示先选。
  let videos = dayKey
    ? items.filter(item => String(item.day_key || '') === String(dayKey))
    : [];
  if (dayKey && !videos.length) videos = items.slice();
  select.innerHTML = videos.length
    ? videos.map(item => `<option value="${escapeHtml(item.id)}">${escapeHtml(item.title)}（${selfCheckCardStatusText(item)}）</option>`).join('')
    : '<option value="">该学习日没有可选视频</option>';
  [...select.options].forEach(option => { option.selected = previous.has(option.value); });
  if (!cards) return;
  if (!videos.length) {
    cards.innerHTML = `<p class="selfcheck-cards-empty">${dayKey ? (items.length ? '该学习日没有可选的作业卡。' : '请先导入学习任务。') : '先选择具体学习日，再挑要自查的卡。'}</p>`;
    updateSelfCheckCount();
    return;
  }
  cards.innerHTML = videos.map(item => {
    const status = String(item.self_check_status || 'unchecked');
    const checked = previous.has(String(item.id));
    const saved = String(item.homework_status || 'not_started') !== 'not_started';
    return `<label class="selfcheck-card${checked ? ' is-selected' : ''}${saved ? '' : ' is-unsaved'}">
      <input type="checkbox" value="${escapeHtml(item.id)}"${checked ? ' checked' : ''}>
      <span class="selfcheck-card-title"><b>${escapeHtml(String(item.index || ''))}</b>${escapeHtml(item.title)}</span>
      <small class="selfcheck-card-state" data-state="${escapeHtml(status)}">${escapeHtml(selfCheckCardStatusText(item))}</small>
    </label>`;
  }).join('');
  updateSelfCheckCount();
}

document.querySelector('#selfCheckCards')?.addEventListener('change', event => {
  const input = event.target.closest('input[type="checkbox"]');
  if (!input) return;
  const select = document.querySelector('#selfCheckVideoSelect');
  const option = select ? [...select.options].find(item => item.value === input.value) : null;
  if (option) option.selected = input.checked;
  input.closest('.selfcheck-card')?.classList.toggle('is-selected', input.checked);
  updateSelfCheckCount();
  if (select) select.dispatchEvent(new Event('change', { bubbles: true }));
});

document.querySelector('#selfCheckSelectAll')?.addEventListener('click', () => {
  const select = document.querySelector('#selfCheckVideoSelect');
  if (!select) return;
  let picked = 0;
  [...select.options].forEach(option => {
    if (!option.value) return;
    option.selected = true;
    picked += 1;
  });
  syncSelfCheckSelectionFromSelect();
  select.dispatchEvent(new Event('change', { bubbles: true }));
});

document.querySelector('#selfCheckClearAll')?.addEventListener('click', () => {
  const select = document.querySelector('#selfCheckVideoSelect');
  if (!select) return;
  [...select.options].forEach(option => { option.selected = false; });
  syncSelfCheckSelectionFromSelect();
  select.dispatchEvent(new Event('change', { bubbles: true }));
});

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
  // 首屏卡同步成失败态：否则它还停在「待导入」，学生会在两个地方看到两种说法。
  const card = document.querySelector('#homeReadiness');
  if (card) {
    card.classList.remove('is-ready');
    card.classList.add('is-blocked');
    const badge = document.querySelector('#homeReadinessBadge');
    if (badge) { badge.textContent = '读取失败'; badge.className = 'badge failed'; }
    const list = document.querySelector('#homeReadinessList');
    if (list) list.innerHTML = `<li class="fail"><span class="hr-mark">!</span><span>提交条件读取失败<small>${escapeHtml(readinessError.slice(0, 56))}</small></span></li>`;
    const hint = document.querySelector('#homeReadinessHint');
    if (hint) hint.textContent = '点右侧按钮可重试';
  }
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
    renderHomeReadiness(null);
    renderAnswerWindow(null);
    return null;
  }
  try {
    // 虚拟机的动态磁盘/安全扫描会让首次读取慢于实机。后端已改为
    // 只读缓存，这里仍为该项操作保留 90 秒的虚拟机容忍，不影响其他 API。
    const query = new URLSearchParams({day_key: dayKey});
    const selectedIds = Array.isArray(videoId) ? videoId : (videoId ? [videoId] : []);
    selectedIds.forEach(id => query.append('video_ids', id));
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
  renderHomeReadiness(data);
}

/* 首屏「提交前检查」（2026-11-20）
   和作业页的 #readinessPanel 同一份数据（/api/submit-readiness），不另算口径。
   学生一进来就能看到「还差什么才能交」，不必先想到去点「结果反馈」。
   只展示前 3 条硬条件；明细仍在作业页，避免首屏变成第二张清单。 */
function renderHomeReadiness(data) {
  const card = document.querySelector('#homeReadiness');
  if (!card) return;
  const badge = document.querySelector('#homeReadinessBadge');
  const list = document.querySelector('#homeReadinessList');
  const hint = document.querySelector('#homeReadinessHint');
  const go = document.querySelector('#homeReadinessGo');
  if (!badge || !list || !hint) return;
  if (!data) {
    card.classList.remove('is-ready', 'is-blocked');
    badge.textContent = '待导入';
    badge.className = 'badge';
    list.innerHTML = '<li class="waiting"><span class="hr-mark">·</span><span>导入任务后显示三项硬条件<small>有效观看、作业填写、附件齐全，缺一项就交不了。</small></span></li>';
    hint.textContent = '还没有学习日可检查';
    // 没有学习日时「去提交页」是死路：那里也只有一句「请先导入任务」。
    // 直接把出口换成真正的下一步，省一次来回。
    if (go) { go.textContent = '导入任务'; go.dataset.go = 'import'; }
    return;
  }
  if (go) { go.textContent = '去提交页'; go.dataset.go = 'submit'; }
  const checks = Array.isArray(data.checks) ? data.checks : [];
  const failed = checks.filter(item => !item.passed);
  const ready = data.ready === true;
  badge.textContent = ready ? '可以提交' : (failed.length ? `${failed.length} 项待处理` : '待补齐');
  badge.className = `badge ${ready ? 'passed' : 'failed'}`;
  card.classList.toggle('is-ready', ready);
  card.classList.toggle('is-blocked', !ready);
  const rows = checks.slice(0, 3).map(item => {
    const detail = String(item.detail || '').slice(0, 56);
    return `<li class="${item.passed ? 'pass' : 'fail'}"><span class="hr-mark">${item.passed ? '✓' : '!'}</span><span>${escapeHtml(item.label)}${detail ? `<small>${escapeHtml(detail)}</small>` : ''}</span></li>`;
  });
  list.innerHTML = rows.join('') || '<li class="waiting"><span class="hr-mark">·</span><span>这门课没有硬性条件<small>可以直接自查提交。</small></span></li>';
  const count = Number(data.submitted_video_count || 0);
  hint.textContent = ready
    ? (count ? `本次覆盖 ${count} 个视频，随时可交` : '条件已满足')
    : `${failed.length} 项没过，现在交会被退回`;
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

/* 3.5) 提交前自评（2026-11-20）
   老版本在提交前弹一句「这轮学得怎么样」，随提交一起交给老师；留空也放行，
   但老师端会显示「学生未填写自评」，不拿模型结论顶替学生的判断。
   返回 null = 学生取消；返回字符串（可为空）= 继续提交。 */
function askSelfAssessment() {
  return new Promise(resolve => {
    const dialog = document.querySelector('#selfAssessDialog');
    const input = document.querySelector('#selfAssessmentInput');
    const counter = document.querySelector('#selfAssessmentCount');
    const confirmBtn = document.querySelector('#selfAssessConfirm');
    const cancelBtn = document.querySelector('#selfAssessCancel');
    if (!dialog || !input || !confirmBtn || !cancelBtn) { resolve(''); return; }
    input.value = '';
    if (counter) counter.textContent = '0 / 300';
    let settled = false;
    const finish = value => {
      if (settled) return;
      settled = true;
      input.removeEventListener('input', onInput);
      confirmBtn.removeEventListener('click', onOk);
      cancelBtn.removeEventListener('click', onCancel);
      dialog.removeEventListener('close', onClose);
      if (dialog.open) dialog.close();
      resolve(value);
    };
    function onInput() { if (counter) counter.textContent = `${input.value.length} / 300`; }
    function onOk() { finish(input.value.trim()); }
    function onCancel() { finish(null); }
    function onClose() { finish(null); }
    input.addEventListener('input', onInput);
    confirmBtn.addEventListener('click', onOk);
    cancelBtn.addEventListener('click', onCancel);
    dialog.addEventListener('close', onClose);
    if (!dialog.open) dialog.showModal();
    requestAnimationFrame(() => input.focus());
  });
}

/* 3.6) 首启引导（2026-11-20）
   老版本这一步是四行静态说明，看完还是不知道点哪。这里四步都挂真实状态：
   身份、任务、观看、提交分别从 /api/state 的口径判断，主按钮直接跳到
   「下一件没做的事」。看过一次就不再弹，避免每次开软件都挡在面前。 */
const ONBOARD_KEY = 'studycheck:onboard-v1';
let onboardShown = false;
function onboardProgress() {
  const profile = (currentData && currentData.profile) || {};
  const course = (currentData && currentData.course) || {};
  const items = Array.isArray(course.items) ? course.items : [];
  const results = (currentData && currentData.results) || [];
  const identityDone = !!(String(profile.student_name || '').trim() && String(profile.school_name || '').trim());
  const taskDone = items.length > 0;
  const studyDone = Number(course.completed_count || 0) > 0 || items.some(item => item && item.completed);
  const submitDone = results.some(row => {
    const cloud = String((row && row.cloud_status) || '').toLowerCase();
    const check = String((row && row.check_status) || '').toLowerCase();
    return ['received', 'submitted', 'pending_teacher', 'approved'].includes(cloud) || check === 'passed';
  });
  return {identity: identityDone, task: taskDone, study: studyDone, submit: submitDone};
}
const ONBOARD_ORDER = ['identity', 'task', 'study', 'submit'];
function onboardNextStep(progress) {
  return ONBOARD_ORDER.find(step => !progress[step]) || '';
}
const ONBOARD_ACTIONS = {
  identity: {label: '确认身份', hint: '先确认身份，后面的进度才会记到你名下。', run: () => openIdentityDialog((currentData && currentData.profile) || {})},
  task: {label: '导入学习任务', hint: '导入老师发的 .md 任务文件，视频和题目会自动拆出来。', run: () => document.querySelector('#taskFileInput').click()},
  study: {label: '去课程任务', hint: '打开任意一条课程，看完视频并保存作业。', run: () => document.querySelector('.nav-item[data-view="tasks"]').click()},
  submit: {label: '去自查提交', hint: '选好学习日，点「自查并提交」，通过后会提交云端。', run: () => document.querySelector('.nav-item[data-view="homework"]').click()},
};
function paintOnboard() {
  const progress = onboardProgress();
  const next = onboardNextStep(progress);
  document.querySelectorAll('#onboardSteps li').forEach(li => {
    const done = !!progress[li.dataset.step];
    const isNext = !done && li.dataset.step === next;
    li.classList.toggle('is-done', done);
    li.classList.toggle('is-next', isNext);
    const stateNode = li.querySelector('.onboard-state');
    if (stateNode) stateNode.textContent = done ? '已完成' : (isNext ? '下一步' : '待完成');
  });
  const hint = document.querySelector('#onboardHint');
  const nextButton = document.querySelector('#onboardNext');
  if (hint) hint.textContent = next ? ONBOARD_ACTIONS[next].hint : '四步都走完了。以后遇到问题，点页脚「填表备注」找管理员。';
  if (nextButton) nextButton.textContent = next ? ONBOARD_ACTIONS[next].label : '知道了';
  return next;
}
function markOnboardSeen() {
  try { localStorage.setItem(ONBOARD_KEY, new Date().toISOString()); } catch (_) {}
}
function maybeShowOnboard() {
  if (onboardShown) return;
  let seen = '';
  try { seen = localStorage.getItem(ONBOARD_KEY) || ''; } catch (_) {}
  if (seen) return;
  // 身份弹窗优先：两个 modal 叠在一起，学生会先关掉引导再看身份，等于白弹。
  if (identityRequired) return;
  const dialog = document.querySelector('#onboardDialog');
  if (!dialog) return;
  onboardShown = true;
  paintOnboard();
  if (typeof dialog.showModal === 'function') { if (!dialog.open) dialog.showModal(); }
  else dialog.setAttribute('open', '');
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
  codex_model_unavailable: ['接口', '当前接口不支持配置的模型，请在 Codex 中切换可用模型。'],
  codex_model_incompatible: ['接口', '当前模型不支持图片证据，不能跳过图片检查；请切换支持图片的模型。'],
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
  // 「这是多少个视频以内的第几个」：后端 progress_marker 已经按展示顺序算好，
  // 这里只负责显示。之前这个数只上云，学生自己看不到，于是总觉得进度对不上。
  const marker = result.progress_marker || {};
  if (Number(marker.submitted_episode) && Number(marker.total_episodes)) {
    lines.push(`进度对齐：本次交到第 ${marker.submitted_episode} / 共 ${marker.total_episodes} 个视频。`);
  }
  if (status === 'error' && result.technical_error) {
    lines.push(`技术错误码：${String(result.technical_error.code || 'unknown')}`);
    if (result.technical_error.message) lines.push(String(result.technical_error.message));
  }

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
  if (renderedDayCourseKey && dayKey) {
    try { localStorage.setItem(`studycheck-day:${renderedDayCourseKey}`, dayKey); } catch (_) {}
  }
  renderSelfCheckVideos(dayKey);
  loadReadiness(dayKey, '');
});
document.querySelector('#selfCheckVideoSelect').addEventListener('change', event => {
  loadReadiness(String(document.querySelector('#daySelect').value || ''), [...event.target.selectedOptions].map(option => option.value).filter(Boolean));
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

let lastResultsSignature = '';
/* 云端轮询会在同一份数据上反复触发渲染；签名不变就不重绘，
   避免整页 innerHTML 重建造成滚动/输入卡顿。 */
function renderResultsIfChanged(results) {
  const rows = results || [];
  let signature = '';
  try {
    signature = JSON.stringify(rows);
  } catch (error) {
    signature = '';
  }
  if (signature && signature === lastResultsSignature) return false;
  lastResultsSignature = signature;
  renderResults(rows);
  renderStatusOverview(rows);
  renderJourneyAction(rows);
  return true;
}
function renderResults(results) {
  const container = document.querySelector('#resultList');
  if (!results.length) {
    container.innerHTML = '<article class="panel empty"><div class="empty-art">✓</div><h3>暂无自查结果</h3><p>完成一次自查后，详细结论会显示在这里。</p><div class="empty-actions"><button type="button" class="primary small" data-empty-action="selfcheck">去自查提交</button><button type="button" class="secondary small" data-empty-action="results-refresh">刷新云端状态</button></div></article>';
    renderFeedbackIsland([]);
    return;
  }
  renderFeedbackIsland(results);
  container.innerHTML = results.map(row => {
    const withdrawn = String(row.status || '') === 'withdrawn';
    const statusText = withdrawn ? '已撤销' : (row.check_status === 'warning' ? '基本通过' : (row.passed ? '自查通过' : '需要修改'));
    const badgeClass = withdrawn ? 'pending' : ((row.passed || row.check_status === 'warning') ? 'passed' : 'failed');
    const cloud = String(row.cloud_status || row.status || '').toLowerCase();
    const cloudText = withdrawn
      ? (row.previous_cloud_status && row.previous_cloud_status !== 'withdrawn' ? '已撤销（云端曾收件）' : '已撤销')
      : (['received', 'submitted', 'pending_teacher'].includes(cloud) ? '云端已收件' : cloud.includes('failed') ? '云端提交失败' : cloud === 'approved' ? '教师已确认' : '云端待确认');
    const teacher = teacherPresentation(row);
    const note = String(row.teacher_note || row.comment || '').trim();
    const reviewer = String(row.teacher_reviewer || '').trim();
    const reviewedAt = String(row.teacher_updated_at || row.teacher_reviewed_at || '').trim();
    const reviewerMeta = reviewer || reviewedAt ? `<p class="result-meta">评价教师：${escapeHtml(reviewer || '未署名')}${reviewedAt ? ` · ${escapeHtml(reviewedAt)}` : ''}</p>` : '';
    const scoreMeta = scoreMetaSection(row);
    const withdrawnMeta = withdrawn ? `<p class="result-meta">已于 ${escapeHtml(row.withdrawn_at || '')} 撤销，相关视频已回到「未自查」，可以改完答案重新自查提交。</p>` : '';
    const withdrawButton = withdrawn ? '' : `<button class="secondary small" data-withdraw-submission="${escapeHtml(row.id)}" title="撤销这次误传的提交，相关视频回到「未自查」">撤销提交</button>`;
    return `<article class="panel result-card${withdrawn ? ' is-withdrawn' : ''}"><div class="panel-head"><div><p class="eyebrow">${escapeHtml(row.updated_at)}</p><h2>${escapeHtml(row.assignment_name)}</h2></div><span class="badge ${badgeClass}">${statusText}</span></div><p class="result-summary">${escapeHtml(row.summary)}</p><div class="result-state-row"><span>云端：${escapeHtml(cloudText)}</span><span class="teacher-state ${teacher.kind}">教师结论：${escapeHtml(teacher.label)}</span></div>${reviewerMeta}${note ? `<div class="teacher-feedback"><strong>教师反馈</strong><p>${escapeHtml(note)}</p></div>` : ''}${scoreMeta}${withdrawnMeta}<div class="result-actions"><button class="secondary small" data-result-detail="${escapeHtml(row.id)}">查看详细结论</button>${['self_check_passed','cloud_submit_skipped','cloud_submit_failed'].includes(row.status) ? `<button class="secondary small" data-retry-cloud="${escapeHtml(row.id)}">重试云端提交</button>` : ''}${withdrawButton}${row.report_path ? `<button class="text-button" data-open-report="${escapeHtml(row.report_path)}">打开报告目录</button>` : ''}</div></article>`;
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
  plan.textContent=next?`今日建议：优先完成“${next.title}”${next.deadline_at?`，${next._deadline<now?'已截止':`截止 ${formatDateTime(next.deadline_at)}`}`:''}${next.estimated_minutes?`，预计 ${next.estimated_minutes} 分钟`:''}。`:'当前没有进行中的老师任务，可以查看待开放任务或复习弱项。';
  list.innerHTML=(rows.length?rows.map(item=>{const claim=libraryClaimFor(item);const priority=priorityRank(item.priority);const level=priority>=80?'high':priority>=60?'medium':'normal';const label=priority>=80?'紧急':priority>=60?'重要':'普通';const stateLabel=item._state==='closed'?'已截止':item._state==='upcoming'?'未开放':'进行中';const stateClass=item._state;const deadlineText=item._state==='upcoming'&&Number.isFinite(item._opensAt)?`开放于 ${escapeHtml(formatDateTime(item.opens_at))}`:item.deadline_at?`${item._state==='closed'?'已截止':'截止'} ${escapeHtml(formatDateTime(item.deadline_at))}`:'未设置截止时间';return `<div class="task-center-row ${stateClass}"><span class="task-priority ${level}">${label}</span>${claim?`<span class="badge self-pick-badge">自选${claimRemainText(claim)?` · ${claimRemainText(claim)}`:''}</span>`:''}<div><strong>${escapeHtml(item.title)}</strong><small>版本 v${escapeHtml(item.task_version||1)} · ${stateLabel}${item.estimated_minutes?` · 预计 ${escapeHtml(item.estimated_minutes)} 分钟`:''}</small></div><time class="task-deadline ${(item._state==='closed'||(claim&&claim.status==='overdue'))?'overdue':''}">${deadlineText}</time><button class="task-focus-button" data-focus-assignment="${escapeHtml(item.title)}">加入番茄钟</button>${item.local_path&&item._state==='open'?`<button class="primary small" data-start-assignment="${escapeHtml(item.local_path)}" data-assignment-id="${escapeHtml(item.assignment_id)}">开始作业</button>`:''}</div>`}).join(''):'<div class="empty"><div class="empty-art">▣</div><h3>暂无老师任务</h3><p>点击“同步任务”获取截止时间、优先级和版本。</p><div class="empty-actions"><button type="button" class="primary small" data-empty-action="sync-tasks">同步任务</button><button type="button" class="secondary small" data-empty-action="import">导入本地任务</button></div></div>')+libraryWithdrawnRowsHtml(rows);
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
    const payload = await api('/api/state');
    const data = payload.data;
    currentData = data;
    identityRequired = !(data.profile.student_name || '').trim() || !(data.profile.school_name || '').trim();
    const course = data.course;
    document.querySelector('#profileName').textContent = data.profile.student_name || '学生用户';
    document.querySelector('#profileSchool').textContent = data.profile.school_name || '本地安全模式';
    const avatarNode = document.querySelector('#profileButton .avatar');
    const avatarUrl = String(data.profile.avatar_data_url || '');
    if (avatarNode) {
      avatarNode.textContent = avatarUrl ? '' : '学';
      avatarNode.style.backgroundImage = avatarUrl.startsWith('data:image/jpeg;base64,') ? `url("${avatarUrl}")` : '';
      avatarNode.style.backgroundSize = 'cover';
      avatarNode.style.backgroundPosition = 'center';
    }
    document.querySelector('#courseTitle').textContent = course.title || '导入老师发布的学习任务';
    document.querySelector('#courseDescription').textContent = course.markdown_path ? `已连接本地任务：${course.markdown_path}` : '从任务文件开始，视频、学习记录、作业和提交状态会集中显示在这里。';
    document.querySelector('#progressPercent').textContent = `${course.percent}%`;
    document.querySelector('#courseCount').textContent = `${course.completed_count} / ${course.total_count}`;
    // 「第几个 / 共几个」由后端算（learning.progress_authority），前端不再自己数，
    // 免得又多出一个和教师端对不上的口径。
    const authority = course.authority || {};
    document.querySelector('#courseCountHint').textContent = authority.position_text
      || (course.total_count ? '已读取真实本地进度' : '等待导入任务');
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
    renderDownloadSummary(course.download_summary || null);
    applyCourseUnlockLocks(course);
    renderDataHealth(course);
    renderDays(course.days || [], course.items || [], course, data.profile || {});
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
    else maybeShowOnboard();
    if (selectedDayKey) emitLearningEvent('LEARNING_DAY_SELECTED', {learning_day_key: selectedDayKey});
  } catch (error) {
    const status = Number(error?.status || 0);
    let message = '本地业务层连接失败 · 点击“体检修复”重试';
    if (status === 401 || status === 403) message = '本地会话已失效 · 请重新打开 StudyCheck';
    else if (status >= 500) message = `本地服务异常（HTTP ${status}）· 点击“体检修复”查看诊断`;
    else if (String(error?.message || '').includes('格式异常')) message = '本地服务响应格式异常 · 请复制诊断信息反馈';
    document.querySelector('#appVersion').textContent = message;
    console.error('loadLocalState failed', error);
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
    if (onUpdate) {
      // 有进度回调就交给调用方渲染（页面上一直显示最新阶段），不要再弹 toast：
      // 自查要跑几分钟，逐条弹窗会把屏幕刷满，学生反而看不到当前卡在哪一步。
      onUpdate(message, payload.job);
    } else if (message !== lastMessage) {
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
  // 未下载的卡要先下载：以前这里直接打 /api/course/play，B 站的卡必被后端拒绝
  // （后端只对抖音放行在线播放），学生看到的就是「视频尚未下载，请先使用下载功能」。
  // 现在按钮文案就已经说明「先下载这条」，点击就地下载，不再让学生自己找入口。
  const courseItems = ((currentData && currentData.course && currentData.course.items) || []);
  const target = courseItems.find(item => String(item.id) === String(itemId)) || {};
  if (!target.no_video && !target.downloaded && target.needs_download) {
    const downloaded = await downloadCourseItem(itemId, target.title || '');
    // 下载完直接接着播：以前这里 return，学生点一下只看到「下载完成」，
    // 播放器一直不出来，再点一次又重新下载 —— 现场说的「下载完卡住」。
    const items = ((currentData && currentData.course && currentData.course.items) || []);
    const refreshed = items.find(item => String(item.id) === String(itemId)) || {};
    if (!downloaded || !refreshed.downloaded) {
      showToast('视频还没有就绪，请稍后再点一次，或点「下载缺失内容」重试。');
      return;
    }
  }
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
    showToast(error.message || '无法打开课程', 'important');
  }
}

let singleDownloadRunning = false;

async function downloadCourseItem(itemId, title = '') {
  if (singleDownloadRunning) {
    showToast('正在下载，请稍候。');
    return false;
  }
  singleDownloadRunning = true;
  const setStatus = (message, kind = 'running') => {
    const node = document.querySelector('#homeDownloadStatus');
    if (!node) return;
    node.textContent = message;
    node.dataset.state = kind;
  };
  setStatus(`正在下载：${title || '这条视频'}……`);
  showToast(`开始下载：${title || '这条视频'}`, 5000);
  try {
    const response = await fetchWithTimeout('/api/course/download-item', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-StudyCheck-Session': sessionToken},
      body: JSON.stringify({item_id: itemId}),
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.error || '无法开始下载');
    const result = await pollJob(payload.job_id, message => setStatus(message));
    await loadLocalState();
    const message = String((result && (result.summary || result.message)) || '下载完成。');
    const saved = Number((result && (result.downloaded_count ?? (result.video_path ? 1 : 0))) || 0);
    setStatus(message, result && result.ok === false ? 'warning' : (saved ? 'success' : 'warning'));
    showToast(message, 8000);
    // 只有真下到文件才返回 true：skip 行（在线播放/失效/图文）不能当下载成功，
    // 否则调用方会以为「可以开始学习了」而实际上什么都播不了。
    return saved > 0 || Boolean(result && result.skipped === false && result.video_path);
  } catch (error) {
    const message = String((error && error.message) || '下载失败');
    setStatus(message, 'error');
    showToast(message, 'important');
    return false;
  } finally {
    singleDownloadRunning = false;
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
  } catch (error) { showToast(error.message, 'important'); }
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
    // 后端原来只回 failed_count，前端却读 success_count（从来不存在），于是
    // 「好了 118 个、只差 3 个」也被渲染成红色失败。这里按真实字段兜底。
    const successCount = Number(result?.success_count ?? result?.downloaded_or_existing_count ?? 0);
    const state = failedCount ? (successCount ? 'warning' : 'error') : 'success';
    const scopeText = failedCount && successCount
      ? ` 已就绪 ${successCount} 个，只差 ${failedCount} 个；重试只会补这几个，不会重新下载已完成的。`
      : '';
    // 「再点也没用」的那几条要单独说：不说，学生就会一直点重试、看着像卡死
    // （现场「第 63 条一直在下」）。这些已经停止自动重试，只能换链接/换网络。
    const exhausted = Number(result?.failure_summary?.exhausted_count || 0);
    const exhaustedText = exhausted
      ? ` 其中 ${exhausted} 个已经连续失败多次，自动重试已暂停，需要换链接或联系老师。`
      : '';
    const message = result?.suggestion
      ? `${summary} ${result.suggestion}${scopeText}${exhaustedText}`
      : `${summary}${scopeText}${exhaustedText}`;
    setStatus(message, state);
    showToast(message, 8000);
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
      try {saveCustomTheme(key,{...entry,palette:extractGlassPalette(img)}); if(root.dataset.theme===key) applyCustomGlass(key);} catch {showToast('底图取色保存失败，原设置已保留。', 'important');}
    }; img.onerror=()=>{delete entry.paletteLoading;}; img.src=entry.image;
  }
}
function updateCustomGlass(patch) {
  const key = root.dataset.theme; if (!isCustomTheme(key)) return;
  try {saveCustomTheme(key,{...customThemes[key],...patch}); applyCustomGlass(key);}
  catch {showToast('保存失败：设备存储空间不足。', 'important'); applyCustomGlass(key);}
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
  try { localStorage.setItem('studycheck-custom-themes', JSON.stringify(updated)); }
  catch (error) {
    // base64 底图撞配额时 localStorage 会抛 QuotaExceededError，以前是静默失败：
    // 学生以为存上了，重启就没了。至少把原因说出来，并继续往服务端存一份。
    showToast('本机主题存储已满，底图将只保存在数据目录里。');
  }
  customThemes[key] = entry;
  renderCustomThemes();
  syncPreferences();
}
renderCustomThemes();
document.querySelector('#customThemeName').addEventListener('input', event => {
  const key = root.dataset.theme;
  if (!isCustomTheme(key)) return;
  try {
    saveCustomTheme(key, {...customThemes[key], name:event.target.value.trim().slice(0,20) || `待定主题${key.slice(-1)}`});
    const shortcut = document.querySelector('#topThemeButton');
    shortcut.replaceChildren(Object.assign(document.createElement('span'), {textContent:'◐'}), document.createTextNode(customThemes[key].name));
  } catch { showToast('保存失败：设备存储空间不足，原主题已保留。', 'important'); }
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
// 先用 localStorage 抢首帧，再跟服务端对齐（端口换了 localStorage 会是空的）。
hydratePreferencesFromServer();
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
    try { localStorage.setItem('studycheck-cat-hint-never', '1'); } catch { showToast('无法保存偏好；提示下次仍会显示。', 'important'); }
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
// 播放页（内嵌 iframe）点「去自查」会 postMessage 过来：关掉播放器弹窗并切到
// 「结果反馈」（自查）视图。这样学生不用自己回主界面找入口。
// 播放页跑在另一个随机端口上（跨域），所以发送侧必须用 '*'；接收侧因此要自己
// 校验来源，避免任何页面都能伪造消息关掉播放器。
window.addEventListener('message', event => {
  const data = event.data;
  if (!data || data.type !== 'studycheck-go-selfcheck') return;
  const frame = document.querySelector('#playerFrame');
  if (!frame || event.source !== frame.contentWindow) return;
  if (!/^http:\/\/127\.0\.0\.1:\d+\/?$/.test(String(event.origin || ''))) return;
  const playerDialog = document.querySelector('#playerDialog');
  if (playerDialog && playerDialog.open) playerDialog.close();
  document.querySelector('.nav-item[data-view="homework"]')?.click();
});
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

/* 引导卡的两个出口（2026-11-20）：「先逛逛」只关掉并记住；主按钮直接执行
   下一件没做的事，不再让学生回到首页自己找入口。 */
(function bindOnboard() {
  const dialog = document.querySelector('#onboardDialog');
  if (!dialog) return;
  const later = document.querySelector('#onboardLater');
  const nextButton = document.querySelector('#onboardNext');
  const advance = () => {
    markOnboardSeen();
    if (dialog.open) dialog.close(); else dialog.removeAttribute('open');
    const step = paintOnboard();
    if (step && ONBOARD_ACTIONS[step]) setTimeout(() => ONBOARD_ACTIONS[step].run(), 120);
  };
  if (nextButton) nextButton.addEventListener('click', advance);
  if (later) later.addEventListener('click', () => {
    markOnboardSeen();
    if (dialog.open) dialog.close();
  });
  dialog.addEventListener('close', markOnboardSeen);
})();

/* 首屏「提交前检查」的去处（2026-11-20）
   直接落到结果反馈页的学习日选择上：这才是「还差什么」的决策点，
   停在页顶让学生自己往下找，等于把问题又丢回去一次。 */
document.querySelector('#homeReadinessGo')?.addEventListener('click', event => {
  // 没导入任务时这个按钮是「导入任务」，有学习日才是「去提交页」。
  if ((event.currentTarget.dataset.go || 'submit') === 'import') {
    document.querySelector('#taskFileInput').click();
    return;
  }
  document.querySelector('.nav-item[data-view="homework"]')?.click();
  const day = document.querySelector('#daySelect');
  if (!day) return;
  try { day.scrollIntoView({block: 'center', behavior: 'smooth'}); day.focus({preventScroll: true}); }
  catch { day.scrollIntoView(); }
});

/* 空状态里的「下一步」（2026-11-20）
   以前每个空状态只有一句「暂无」，学生知道缺东西但不知道点哪。
   统一用 data-empty-action 委托，后续加空状态不用再接线。 */
document.addEventListener('click', event => {
  const button = event.target.closest ? event.target.closest('[data-empty-action]') : null;
  if (!button) return;
  const action = button.dataset.emptyAction;
  if (action === 'import') document.querySelector('#taskFileInput').click();
  else if (action === 'sync-tasks') document.querySelector('#syncTaskCenter').click();
  else if (action === 'guide') document.querySelector('[data-demo="查看使用指南"]').click();
  else if (action === 'selfcheck') document.querySelector('.nav-item[data-view="homework"]').click();
  else if (action === 'plan-sync') document.querySelector('#planSync')?.click();
  else if (action === 'results-refresh') document.querySelector('#refreshResultsButton')?.click();
  else if (action === 'download') document.querySelector('#downloadVideosButton')?.click();
});
document.querySelector('#downloadVideosButton').addEventListener('click', downloadCourse);
const reparseButtonNode = document.querySelector('#reparseCourseButton');
if (reparseButtonNode) reparseButtonNode.addEventListener('click', reparseCourse);
document.querySelector('#taskFileInput').addEventListener('change', event => {
  const file = event.target.files[0];
  if (file) importTaskFile(file);
  event.target.value = '';
});
['#courseList', '#tasksCourseList'].forEach(selector => document.querySelector(selector).addEventListener('click', event => { const button = event.target.closest('[data-play-item]'); if (button) openCourseItem(button.dataset.playItem); }));

/* 无声/坏文件强制重下：这是「没声音」唯一能自救的入口。
   下载侧命中 local_exists 就永远跳过，不强制覆盖的话这条视频一辈子静音。 */
['#courseList', '#tasksCourseList'].forEach(selector => document.querySelector(selector).addEventListener('click', async event => {
  const button = event.target.closest('[data-force-download]');
  if (!button) return;
  event.preventDefault();
  event.stopPropagation();
  const itemId = button.dataset.forceDownload;
  const row = ((currentData && currentData.course && currentData.course.items) || []).find(item => String(item.id) === String(itemId)) || {};
  const confirmed = await showConfirm(
    '重新下载这条视频？',
    `《${escapeHtml(row.title || '这条视频')}》当前文件没有音轨（无声）。重新下载会替换现有文件，已填写的作业不会丢失。`,
    '重新下载',
  );
  if (!confirmed) return;
  button.disabled = true;
  const originalText = button.textContent;
  button.textContent = '正在重下…';
  try {
    const response = await fetchWithTimeout('/api/course/download-item', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-StudyCheck-Session': sessionToken},
      body: JSON.stringify({item_id: itemId, force: true}),
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.error || '无法开始重新下载');
    const result = await pollJob(payload.job_id, message => {
      const node = document.querySelector('#homeDownloadStatus');
      if (node) { node.textContent = message; node.dataset.state = 'running'; }
    });
    await loadLocalState();
    showToast(String((result && (result.message || result.summary)) || '已重新下载。'), 9000);
  } catch (error) {
    showToast(String((error && error.message) || '重新下载失败'), 'important');
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}));
document.querySelector('#tasksDownloadButton').addEventListener('click', downloadCourse);
document.querySelector('#daySelect').addEventListener('change', event => emitLearningEvent('LEARNING_DAY_SELECTED', {learning_day_key: event.target.value}));
document.querySelector('#refreshResultsButton').addEventListener('click', async () => { await loadLocalState(); const node=document.querySelector('#cloudStatusText'); node.textContent='正在查询云端状态……'; try { const result=await startJob('/api/cloud/status',{},node); const items=result.items||[]; if (currentData && items.length) { currentData.results = mergeCloudResults(currentData.results || [], items); renderResultsIfChanged(currentData.results); } const latestTeacher=items.length?teacherPresentation(items[0]):null; node.textContent=items.length?`云端返回 ${items.length} 条状态记录。教师结论：${latestTeacher.label}`:(result.identity_warning&&result.identity_warning.message?result.identity_warning.message:'云端暂无该学生的提交记录。'); } catch(error){node.textContent=`云端状态暂不可用：${error.message}`;} });
let teacherFeedbackSyncInFlight = false;
async function refreshTeacherFeedbackSilently(){
  if (teacherFeedbackSyncInFlight) return;
  teacherFeedbackSyncInFlight = true;
  try {
    const result = await startJob('/api/cloud/status', {}, null);
    const items = result.items || [];
    if (currentData && items.length) {
      currentData.results = mergeCloudResults(currentData.results || [], items);
      renderResultsIfChanged(currentData.results);
    }
    return items;
  } catch (error) {
    /* keep local results available offline */
    return [];
  } finally {
    teacherFeedbackSyncInFlight = false;
  }
}
// P2：同步弹窗只说「部分完成」，学生不知道下一步怎么办。按失败项给处置：
// 身份同步失败且原因是云端档案过大读超时（CloudProfileReadTimeout；
// 前端拿不到异常类名，只有 _job_failure 原样透传的文案，认「云端档案较大」
// 这个标记）→ 重试也一样读不完，找管理员整理档案；其他项多半是网络
// 抖动 → 点「同步云端」重试一次。
function cloudSyncNextStep(failedItem) {
  const text = String(failedItem || '');
  if (text.startsWith('身份：') && text.includes('云端档案较大')) return '下一步：档案过大，请联系管理员整理云端档案。';
  return '下一步：点「同步云端」重试一次。';
}
// 身份同步：网络类失败退避重试（最多 2 次，间隔 2s / 5s）。
// 只认传输层异常：fetch 断网（TypeError / Failed to fetch）、等待超时、
// 本地业务层 5xx 暂不可用。任务本身失败（如 CloudProfileReadTimeout，
// 文案含「云端档案较大」）不重试——重试也一样读不完，走失败项提示
// 整理档案。身份同步是只读拉取，重复跑同一份数据是幂等的；重试仍在
// 同一次点击内，按钮全程禁用，不会和手动重入撞上。
function isProfileSyncNetworkError(error) {
  if (error?.name === 'TypeError' || error?.name === 'AbortError') return true;
  const text = String(error?.message || '');
  return text.includes('操作等待超时') || text.includes('Failed to fetch')
    || text.includes('NetworkError') || text.includes('本地业务层暂时不可用');
}
async function syncProfileWithRetry() {
  let lastError = null;
  for (let attempt = 0; attempt <= 2; attempt++) {
    try {
      return await startJob('/api/profile/sync', {}, null);
    } catch (error) {
      lastError = error;
      if (String(error?.message || '').includes('云端档案较大')) break;
      if (!isProfileSyncNetworkError(error)) break;
      if (attempt < 2) await new Promise(resolve => setTimeout(resolve, attempt === 0 ? 2000 : 5000));
    }
  }
  throw lastError;
}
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
    try { await syncProfileWithRetry(); } catch (error) { failed.push(`身份：${error.message}`); }
    // 用户主动点「同步云端」：允许弹「有新作业，是否导入」的确认框。
    const assignments = await syncTeacherAssignments({silent:true, allowPrompt:true});
    if (!assignments || assignments.ok === false) failed.push(`任务：${assignments?.error || '同步失败'}`);
    try {
      await api('/api/plan/sync', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    } catch (error) { failed.push(`学习计划：${error.message}`); }
    try {
      const schedule = (await api('/api/schedule/status', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'})).result;
      if (schedule?.has_confirmed && schedule.needs_upload) {
        await api('/api/schedule/push', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      }
    } catch (error) { failed.push(`课表：${error.message}`); }
    let offlineResult = null;
    try { offlineResult = await flushOfflineQueue({silent:true}); } catch (error) { failed.push(`补交：${error.message}`); }
    if (offlineResult && Number(offlineResult.remaining) > 0) failed.push(`补交：本次补传 ${Number(offlineResult.sent) || 0} 条，还剩 ${Number(offlineResult.remaining)} 条待补传`);
    try { await refreshTeacherFeedbackSilently(); } catch (error) { failed.push(`评分：${error.message}`); }
    const reminders = await refreshStudentReminders({silent:true});
    if (!reminders || (reminders.ok !== true && reminders.success !== true)) failed.push(`提醒：${reminders?.error || '同步失败'}`);
    await loadLocalState();
    window.dispatchEvent(new Event('studycheck:cloud-synced'));
    if (failed.length) showInfo('云端同步部分完成', `已保留本地数据，以下项目暂未完成：\n\n${failed.map(item => `${item}\n${cloudSyncNextStep(item)}`).join('\n\n')}`);
    else showToast('云端同步完成：任务、提醒、提交与教师反馈已刷新。', 4200);
  } finally {
    button.disabled = false;
    button.classList.remove('syncing');
    button.innerHTML = original;
  }
}
document.querySelector('#cloudSyncButton').addEventListener('click', event => syncCloudNow(event.currentTarget));
const UPDATE_SNOOZE_KEY = 'studycheck:update-snooze';

// 「稍后提醒」只压 24 小时，不永久静音：安全修复类版本必须还能再弹一次。
function updateSnoozed(version) {
  try {
    const saved = JSON.parse(localStorage.getItem(UPDATE_SNOOZE_KEY) || 'null');
    if (!saved || String(saved.version) !== String(version)) return false;
    return Date.now() - Number(saved.at || 0) < 24 * 3600 * 1000;
  } catch { return false; }
}

function snoozeUpdate(version) {
  try {
    localStorage.setItem(UPDATE_SNOOZE_KEY, JSON.stringify({version: String(version || ''), at: Date.now()}));
  } catch { /* 存不下就下次再弹，不影响更新本身 */ }
}

/* 新版本大提醒（2026-11-20）。
   原来只有原生 confirm 的一行字，学生看不出「更新了什么、点完会怎样」。
   这里把版本对比、更新日志、生效方式一次说清，返回 true 表示「现在就更新」。 */
function showUpdateReminder(info) {
  return new Promise(resolve => {
    const dialog = document.querySelector('#updateDialog');
    if (!dialog || typeof dialog.showModal !== 'function') {
      resolve(window.confirm(`发现新版本 v${info.remote}\n\n${info.notes || ''}\n\n是否立即更新？`));
      return;
    }
    const ready = info.stage === 'ready';
    document.querySelector('#updateDialogTitle').textContent = ready ? '新版本已准备好' : '发现新版本';
    document.querySelector('#updateCurrentVersion').textContent = `v${info.current || '—'}`;
    document.querySelector('#updateRemoteVersion').textContent = `v${info.remote || '—'}`;
    document.querySelector('#updateNotes').textContent = String(info.notes || '').trim();
    const pill = document.querySelector('#updateStatePill');
    if (pill) {
      pill.textContent = ready ? '已下载' : '可更新';
      pill.dataset.state = ready ? 'ready' : '';
    }
    const hint = document.querySelector('#updateHint');
    if (hint) {
      hint.dataset.state = ready ? 'ready' : '';
      hint.textContent = ready
        ? (info.text || '更新包已在后台下载并校验完成。关掉 StudyCheck 再打开就是新版本，当前学习进度不受影响。')
        : '更新会先下载完整安装包并校验；下载期间可以继续学习，安装时会重启软件。';
    }
    const ok = document.querySelector('#updateNowButton');
    const later = document.querySelector('#updateLaterButton');
    ok.textContent = ready ? '好，下次启动生效' : '立即更新';
    later.textContent = ready ? '稍后再说' : '稍后提醒';
    let settled = false;
    const finish = value => {
      if (settled) return;
      settled = true;
      ok.removeEventListener('click', onOk);
      later.removeEventListener('click', onLater);
      dialog.removeEventListener('close', onClose);
      if (dialog.open) dialog.close();
      resolve(value);
    };
    function onOk() { finish(true); }
    function onLater() {
      if (!ready) snoozeUpdate(info.remote);
      finish(false);
    }
    function onClose() { finish(false); }
    ok.addEventListener('click', onOk);
    later.addEventListener('click', onLater);
    dialog.addEventListener('close', onClose);
    if (!dialog.open) dialog.showModal();
  });
}

document.querySelector('#updateButton').addEventListener('click', async event => {
  const button=event.currentTarget; button.disabled=true; button.textContent='检查中…';
  try {
    // 后台自动更新已经把新版本备好时，点按钮不该再查一遍，直接告诉学生怎么生效。
    const auto = await api('/api/update/status').catch(() => null);
    if (auto && auto.result && auto.result.stage === 'ready') {
      await showUpdateReminder({
        stage: 'ready',
        current: auto.result.current_version,
        remote: auto.result.ready_version,
        notes: '',
        text: auto.result.text,
      });
      return;
    }
    const manifest=await startJob('/api/update/check',{},null);
    if(!manifest.newer){showToast(`当前已是最新版本 v${manifest.current_version}`);return;}
    const proceed = await showUpdateReminder({
      stage: 'available',
      current: manifest.current_version,
      remote: manifest.remote_version,
      notes: manifest.changelog,
    });
    if(!proceed) return;
    button.textContent='下载中…';
    const downloaded=await startJob('/api/update/download',manifest,null);
    if(downloaded && downloaded.mode === 'hot'){
      await showUpdateReminder({
        stage: 'ready',
        current: manifest.current_version,
        remote: manifest.remote_version,
        notes: '',
        text: `v${manifest.remote_version} 已在后台准备好，下次启动 StudyCheck 自动生效，当前学习不受影响。`,
      });
      return;
    }
    if(!window.confirm('更新包已下载并通过 SHA-256 校验。现在启动安装并关闭 StudyCheck 吗？')) return;
    const result=await api('/api/update/install',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(downloaded)});
    showInfo('准备更新',result.result.message);
  } catch(error){showInfo('更新未完成',error.message);} finally {button.disabled=false;button.textContent='检查更新';}
});
// 启动时读一次后台更新状态：已下载好就把按钮改成「更新待生效 vX」，并弹一次大提醒（2026-11-20）。
// 「稍后提醒」过的同一版本 24 小时内不再弹；读不到状态就保持原样，不影响任何功能。
(async () => {
  try {
    const auto = await api('/api/update/status');
    const data = auto && auto.result;
    if (!data || data.stage !== 'ready' || !data.ready_version) return;
    const button = document.querySelector('#updateButton');
    if (button) {
      button.textContent = `更新待生效 v${data.ready_version}`;
      button.title = data.text || '';
    }
    if (updateSnoozed(data.ready_version)) return;
    await showUpdateReminder({
      stage: 'ready',
      current: data.current_version,
      remote: data.ready_version,
      notes: '',
      text: data.text,
    });
  } catch (error) { /* 状态文件还没写出来是正常的（首次启动），静默跳过 */ }
})();
document.querySelector('#saveProfileButton').addEventListener('click', async () => {
  try {
    const result = await saveIdentity(document.querySelector('#studentNameInput').value, document.querySelector('#schoolNameInput').value, document.querySelector('#recoveryCodeInput').value);
    if (result.result.cloud_recovery_required) showInfo('已进入学习平台', result.result.cloud_message);
    else if (result.result.cloud_pending) showInfo('已保存本地身份', `${result.result.cloud_message}\n\n当前可继续本地学习；联网后请再次点击“保存资料”完成云端绑定。`);
    else showInfo('云端档案已同步', `恢复码：${result.result.recovery_code}\n已恢复课程：${result.result.restored_course_count} 个\n历史提交：${result.result.history_count} 条\n\n请妥善保存恢复码，换电脑时使用。`);
    await loadLocalState();
  } catch (error) { showToast(error.message, 'important'); }
});
// 一键导入云端进度：先下载云端档案，再恢复到本地
document.querySelector('#importCloudProgressButton')?.addEventListener('click', async () => {
  const btn = document.querySelector('#importCloudProgressButton');
  const status = document.querySelector('#cloudImportStatus');
  const studentName = document.querySelector('#studentNameInput').value.trim();
  const schoolName = document.querySelector('#schoolNameInput').value.trim();
  const recoveryCode = document.querySelector('#recoveryCodeInput').value.trim();
  if (!studentName || !schoolName) {
    showToast('请先填写姓名和学校，再导入云端进度。');
    return;
  }
  btn.disabled = true; btn.textContent = '⏳ 正在下载云端档案…';
  if (status) status.textContent = '正在从云端下载你的学习档案…';
  try {
    // 第一步：从云端下载档案
    const exportData = await api('/api/v06/profile/export', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({student_name: studentName, school_name: schoolName, recovery_code: recoveryCode}),
    }, 90000);
    const bundle = exportData.data?.profile || exportData.result || exportData.data;
    if (!bundle || (typeof bundle === 'object' && Object.keys(bundle).length === 0)) {
      throw new Error('云端没有找到你的学习档案，请确认姓名和学校是否正确。');
    }
    btn.textContent = '⏳ 正在导入到本地…';
    if (status) status.textContent = '档案已下载，正在导入到本地…';
    // 第二步：恢复到本地
    const restoreData = await api('/api/v06/profile/restore', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({bundle: bundle, device_state: {imported_at: new Date().toISOString()}}),
    }, 90000);
    const r = restoreData.result || restoreData.data?.restore || {};
    if (status) status.textContent = `✅ 导入成功！已恢复课程 ${r.restored_course_count ?? '?'} 个，历史提交 ${r.history_count ?? '?'} 条。`;
    showToast('云端进度导入成功！');
    await loadLocalState();
  } catch (error) {
    if (status) status.textContent = `❌ ${error.message}`;
    showToast(error.message, 'important');
  } finally {
    btn.disabled = false; btn.textContent = '📥 一键导入云端进度';
  }
});
// 导出本地进度到云端
document.querySelector('#exportCloudProgressButton')?.addEventListener('click', async () => {
  const btn = document.querySelector('#exportCloudProgressButton');
  const status = document.querySelector('#cloudImportStatus');
  const studentName = document.querySelector('#studentNameInput').value.trim();
  const schoolName = document.querySelector('#schoolNameInput').value.trim();
  const recoveryCode = document.querySelector('#recoveryCodeInput').value.trim();
  if (!studentName || !schoolName) {
    showToast('请先填写姓名和学校，再导出进度。');
    return;
  }
  btn.disabled = true; btn.textContent = '⏳ 正在导出…';
  if (status) status.textContent = '正在把本地进度同步到云端…';
  try {
    // /api/profile/sync 是异步 job：后端立刻返回 202 + job_id，裸 fetch 只看
    // data.ok 会把「已接收」误报成「已成功」。走 startJob 会 pollJob 等到真正
    // completed/failed，网络或身份失败会抛错，不再假成功。
    const result = await startJob('/api/profile/sync', {
      student_name: studentName, school_name: schoolName, recovery_code: recoveryCode,
    }, null);
    if (status) status.textContent = `✅ ${result.message || '本地进度已同步到云端！'}`;
    showToast(result.message || '进度已导出到云端');
  } catch (error) {
    if (status) status.textContent = `❌ ${error.message}`;
    showToast(error.message, 'important');
  } finally {
    btn.disabled = false; btn.textContent = '📤 导出本地进度';
  }
});
// ==== SC-08 snapshot restore begin ====
// 本地数据快照「从快照恢复」：JS 动态挂进提交身份面板（云端导入/导出旁边），
// 不动 index.html。Django 服务地址也放在这里填——后端激活接口要求 base_url，
// 见 SC-05 REQ-1；地址只存在这台电脑的 localStorage，不上传；可靠性中心的
// 激活表单读同一个 key（studycheck.djangoBaseUrl）。
(function initSnapshotRestore() {
  const panel = document.querySelector('#importCloudProgressButton')?.closest('.panel');
  if (!panel || document.querySelector('#snapshotRestoreSection')) return;
  function mk(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, ch => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));
  }
  const section = mk('div', '');
  section.id = 'snapshotRestoreSection';
  section.appendChild(mk('strong', '', '本地数据快照'));
  section.appendChild(mk('p', 'body-copy', '本机自动留的 user_data 快照。恢复会覆盖同名本地文件，未跟踪的文件不会删除；恢复前请确认选对了快照。'));
  const djangoLabel = mk('label', 'field-label', 'Django 服务地址（设备令牌失效时重新激活要用，由老师提供）');
  const djangoInput = document.createElement('input');
  djangoInput.id = 'djangoBaseUrlInput';
  djangoInput.type = 'text';
  djangoInput.placeholder = '例如：https://studycheck.example.com';
  djangoInput.autocomplete = 'off';
  try { djangoInput.value = window.localStorage.getItem('studycheck.djangoBaseUrl') || ''; } catch (e) { /* 存取失败也不拦 */ }
  djangoInput.addEventListener('change', () => {
    try { window.localStorage.setItem('studycheck.djangoBaseUrl', djangoInput.value.trim()); } catch (e) { /* 存不下也不拦 */ }
  });
  djangoLabel.appendChild(djangoInput);
  section.appendChild(djangoLabel);
  const btn = mk('button', 'secondary full', '从快照恢复');
  btn.id = 'snapshotRestoreButton';
  btn.type = 'button';
  section.appendChild(btn);
  const list = mk('div', '');
  list.id = 'snapshotRestoreList';
  section.appendChild(list);
  const status = mk('p', '', '');
  status.id = 'snapshotRestoreStatus';
  status.setAttribute('role', 'status');
  status.style.margin = '8px 0 0';
  status.style.fontSize = '12px';
  status.style.color = 'var(--muted)';
  section.appendChild(status);
  panel.appendChild(section);

  async function restoreSnapshot(item) {
    const ok = await showConfirm('从快照恢复',
      `<p>将用快照 <strong>${escapeHtml(item.name)}</strong>恢复本地数据，同名文件会被覆盖，未跟踪的文件不会删除。恢复后建议重新打开本页。</p>`,
      '确认恢复');
    if (!ok) return;
    status.textContent = '正在恢复…';
    try {
      const payload = await api('/api/v06/snapshots/restore', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: item.name}),
      });
      const result = (payload && payload.result) || {};
      status.textContent = `恢复完成：${result.matched_snapshot || item.name}，恢复 ${result.restored ?? '?'} 个文件，跳过 ${result.skipped ?? '?'} 个。`;
      showToast('已从快照恢复');
      await loadLocalState();
    } catch (error) {
      status.textContent = `恢复失败：${error.message || '未知错误'}`;
    }
  }

  btn.addEventListener('click', async () => {
    btn.disabled = true;
    btn.textContent = '正在读取…';
    status.textContent = '正在读取本地快照…';
    list.replaceChildren();
    try {
      const payload = await api('/api/v06/snapshots');
      const items = (payload && payload.items) || [];
      if (!items.length) {
        status.textContent = '没有可恢复的本地快照。';
        return;
      }
      status.textContent = `共 ${items.length} 个快照，选一个恢复。`;
      items.forEach(item => {
        const row = mk('div', 'v06-item');
        const head = mk('div', 'v06-item-head');
        head.appendChild(mk('strong', '', item.name || ''));
        const restoreBtn = mk('button', 'secondary small v06-action', '恢复');
        restoreBtn.type = 'button';
        restoreBtn.addEventListener('click', () => restoreSnapshot(item));
        head.appendChild(restoreBtn);
        row.appendChild(head);
        const meta = [];
        if (item.created_at) meta.push(`创建时间 ${item.created_at}`);
        meta.push(`文件 ${item.file_count ?? 0} 个`);
        row.appendChild(mk('p', '', meta.join(' · ')));
        list.appendChild(row);
      });
    } catch (error) {
      status.textContent = `恢复列表读取失败：${error.message || '未知错误'}`;
    } finally {
      btn.disabled = false;
      btn.textContent = '从快照恢复';
    }
  });
})();
// ==== SC-08 snapshot restore end ====
document.querySelector('#profileButton').addEventListener('click', () => openIdentityDialog(currentData?.profile || {}));
document.querySelector('#avatarUploadButton').addEventListener('click', () => document.querySelector('#avatarUploadInput').click());
document.querySelector('#avatarUploadInput').addEventListener('change', async event => {
  const file = event.target.files?.[0];
  if (!file) return;
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024) {
    showToast('请选择小于 5 MB 的 JPG、PNG 或 WebP 图片');
    return;
  }
  try {
    const bitmap = await createImageBitmap(file);
    const canvas = document.createElement('canvas');
    const size = Math.min(bitmap.width, bitmap.height);
    canvas.width = canvas.height = 256;
    canvas.getContext('2d').drawImage(bitmap, (bitmap.width - size) / 2, (bitmap.height - size) / 2, size, size, 0, 0, 256, 256);
    bitmap.close();
    const avatar_data_url = canvas.toDataURL('image/jpeg', .78);
    await api('/api/profile/avatar', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({avatar_data_url})});
    showToast('头像已同步到云端');
    await loadLocalState();
  } catch (error) { showToast(`头像同步失败：${error.message}`, 'important'); }
  finally { event.target.value = ''; }
});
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
document.querySelectorAll('[data-action="requirements"]').forEach(button => button.addEventListener('click', async () => { try { const payload = await api('/api/task/requirements'); showInfo(payload.result.title, payload.result.text); } catch (error) { showToast(error.message, 'important'); } }));
document.querySelectorAll('[data-action="source-preview"]').forEach(button => button.addEventListener('click', async () => { try { const payload = await api('/api/task/source'); showInfo(`任务原文 · ${payload.result.title}`, payload.result.text); } catch (error) { showToast(error.message, 'important'); } }));
document.querySelectorAll('[data-action="evidence"]').forEach(button => button.addEventListener('click', async () => {
  try {
    const payload = await api('/api/evidence'); const result=payload.result||{}; const items=Array.isArray(result.items)?result.items:[];
    const lines=items.map((item,index)=>`${index+1}. ${item.title}\n   学习日：${item.day_label}｜有效观看：${formatMinutes(item.watch_seconds)}｜进度：${Math.round(Number(item.watch_ratio||0)*100)}%｜作业：${item.homework_status}`);
    showInfo(`学习证据 · ${result.title||'当前任务'}`,lines.length?lines.join('\n\n'):'当前任务还没有学习证据。');
  } catch(error) { showToast(error.message, 'important'); }
}));
document.querySelectorAll('[data-action="logs"]').forEach(button => button.addEventListener('click', async () => { try { const payload=await api('/api/logs/recent'); showInfo('最近运行日志',payload.result.text); } catch(error) { showToast(error.message, 'important'); } }));
document.querySelectorAll('[data-action="open-course"]').forEach(button => button.addEventListener('click', () => openLocation('course')));
async function openLocation(kind) { try { const payload = await api('/api/open-location', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind})}); showToast(`已打开：${payload.result.path}`); } catch(error) { showToast(error.message, 'important'); } }
async function startJob(path, body, statusNode) {
  const payload = await api(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body || {})});
  // P07：以前这里不传 onUpdate，状态文字永远停在「正在启动自查……」，
  // 学生分不清「在跑」还是「卡死」，只能反复点。现在把后端 job.message
  // 实时写回状态行，并带秒数，一眼能看出还在动。
  const startedAt = Date.now();
  const onUpdate = statusNode ? message => {
    const elapsed = Math.max(0, Math.round((Date.now() - startedAt) / 1000));
    statusNode.textContent = `${message}（已等待 ${elapsed} 秒）`;
    statusNode.dataset.state = 'running';
  } : null;
  const result = await pollJob(payload.job_id, onUpdate);
  if (statusNode) {
    statusNode.dataset.state = 'done';
    statusNode.textContent = result.summary || result.message || '处理完成。';
  }
  return result;
}
// 顶部状态栏：本地 Codex 状态（2026-11-20）
// 学生原话：「把 codex 自查的状态写明确一点」「搞一条 ui 设计相同的，在顶端的状态栏」。
// 四类状态各有各的处置动作，不能一律显示「已检测到本地 Codex」：
//   可用         → 绿：需要模型兜底的项会自动处理
//   未安装       → 琥珀：需要重新解析的课只能重新导入
//   装了起不来   → 红：点「修复 Codex」重装
//   检测本身出错 → 红：这是「没判断出来」，不是「没装」
const CODEX_PILL_VISUAL = { ready: 'ok', missing: 'warn', launch_failed: 'error', probe_error: 'error' };

async function refreshCodexPill(force) {
  const pill = document.getElementById('codexPill');
  const label = document.getElementById('codexPillText');
  if (!pill || !label) return null;
  try {
    const payload = await api(`/api/codex/status${force ? '?refresh=1' : ''}`);
    const info = (payload && payload.result) || {};
    const text = info.label || 'Codex 状态未知';
    label.textContent = text;
    pill.dataset.state = CODEX_PILL_VISUAL[info.state] || 'unknown';
    // 悬停就能看到「这一状态会导致什么」，不用点进体检面板才知道。
    pill.title = info.detail ? `${text}｜${info.detail}` : text;
    return info;
  } catch (error) {
    // 状态读不到，也别让学生以为「没装」跑去重装。
    label.textContent = 'Codex 状态读取失败';
    pill.dataset.state = 'unknown';
    pill.title = String((error && error.message) || error);
    return null;
  }
}

async function runCodexCheck(statusNode) {
  const node = statusNode || null;
  const pillLabel = document.getElementById('codexPillText');
  if (node) node.textContent = '正在检测 Codex CLI……';
  if (pillLabel) pillLabel.textContent = 'Codex 检测中…';
  try {
    const result = await startJob('/api/codex/check', {}, node);
    if (node) node.textContent = result.message;
    await refreshCodexPill(true);
    showToast(result.message);
  } catch (error) {
    if (node) node.textContent = error.message;
    await refreshCodexPill(true);
    showToast(error.message, 'important');
  }
}

document.querySelector('#codexPill')?.addEventListener('click', () => runCodexCheck(null));
document.querySelector('#codexPill')?.addEventListener('keydown', event => {
  if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); runCodexCheck(null); }
});
document.querySelector('#codexCheckButton').addEventListener('click', () => runCodexCheck(document.querySelector('#selfCheckStatus')));
document.querySelector('#codexRepairButton').addEventListener('click', async event => { const node=document.querySelector('#selfCheckStatus'); event.currentTarget.disabled=true; node.textContent='正在修复 Codex 环境……'; try { const result=await startJob('/api/codex/repair',{},node); node.textContent=result.message; showInfo('Codex 修复结果',result.message); } catch(error){node.textContent=error.message;showInfo('Codex 修复失败',error.message);} finally {event.currentTarget.disabled=false; await refreshCodexPill(true);} });
document.querySelector('#selfCheckButton').addEventListener('click', async event => {
  const dayKey = document.querySelector('#daySelect').value;
  const videoIds = [...document.querySelector('#selfCheckVideoSelect').selectedOptions].map(option => option.value).filter(Boolean);
  const node = document.querySelector('#selfCheckStatus');
  const button = event.currentTarget;
  if (!dayKey) { showToast('请先选择具体学习日'); return; }
  if (!videoIds.length) { showToast('请选择本次要自查的作业卡'); return; }
  button.disabled = true;
  try {
    const data = await loadReadiness(dayKey, videoIds);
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
    const selectedLabel = [...document.querySelector('#selfCheckVideoSelect').selectedOptions].map(option => option.textContent).join('、');
    // 说清「这批是整门课里的第几个」：学生反馈的原问题就是不知道自己在第几个视频上。
    const courseItems = ((currentData && currentData.course && currentData.course.items) || []);
    const pickedPositions = videoIds
      .map(id => (courseItems.find(item => String(item.id) === String(id)) || {}).position)
      .filter(value => Number(value) > 0);
    const courseTotal = Number((currentData && currentData.course && currentData.course.authority && currentData.course.authority.video_total) || (currentData && currentData.course && currentData.course.total_count) || 0);
    const positionLine = pickedPositions.length && courseTotal
      ? `<p>本次覆盖：第 ${pickedPositions.join('、')} 个视频（本课程共 ${courseTotal} 个）。</p>`
      : '';
    const body = `<p>本次只检查并提交 ${videoIds.length} 张作业卡：${escapeHtml(selectedLabel)}。</p>${positionLine}<p>未选择的作业卡不参与本次自查。</p><p>自查通常需要几分钟，开始后请不要关闭窗口。</p>${deadlineLine}`;
    const confirmed = await showConfirm('确认开始自查', body, '开始自查');
    if (!confirmed) { node.textContent = '已取消，可以继续修改后再自查。'; return; }
    // 自评放在「确认开始」之后、「启动自查」之前：学生已经确认了范围，
    // 这时写一句自己的判断最自然；取消则整件事都不发生。
    const assessment = await askSelfAssessment();
    if (assessment === null) { node.textContent = '已取消，可以继续修改后再自查。'; return; }
    node.textContent = '正在启动自查……';
    const result = await startJob('/api/self-check', { day_key: dayKey, video_ids: videoIds, self_assessment: assessment }, node);
    renderSelfCheckResult(result, node);
    await loadLocalState();
  } catch (error) {
    node.textContent = error.message;
    // 自查失败往往只留一句中文，学生转述不出来，老师也查不到。
    // 这里给出错误码 + 一键复制诊断（含课程、学号、版本、请求路径）。
    await showActionError('自查没有启动成功', error, '开始自查');
  } finally {
    button.disabled = false;
  }
});
document.querySelector('#resultList').addEventListener('click', async event => { const detail=event.target.closest('[data-result-detail]'); if(detail && currentData){ const row=(currentData.results||[]).find(item=>item.id===detail.dataset.resultDetail); if(row) { emitLearningEvent('FEEDBACK_VIEWED',{submission_id:row.submission_id||row.id||''}); const teacher=teacherPresentation(row); const teacherNote=String(row.teacher_note||row.comment||'').trim(); showInfo('提交详细结论', `AI 初评：\n${row.summary}\n\n问题：\n${(row.issues||[]).join('\n')||'无'}\n\n建议：\n${(row.suggestions||[]).join('\n')||'无'}\n\n教师结论：${teacher.label}${teacherNote?`\n教师反馈：${teacherNote}`:''}`); } } const retry=event.target.closest('[data-retry-cloud]'); if(retry){retry.disabled=true;try{const result=await startJob('/api/cloud/retry',{submission_id:retry.dataset.retryCloud},null);showInfo(result.ok?'云端提交成功':'云端提交未完成',result.error||result.message||'处理完成');await loadLocalState();}catch(error){showInfo('重试失败',error.message);}finally{retry.disabled=false;}} const report=event.target.closest('[data-open-report]'); if(report) openLocation('records'); });

/* 撤销误传的提交：学生原话「每个视频自查上传后能删除上传」。
   只撤销本机记录并把这些卡退回「未自查」，不物理删除（版本号要连续）。 */
document.querySelector('#resultList').addEventListener('click', async event => {
  const button = event.target.closest('[data-withdraw-submission]');
  if (!button) return;
  const submissionId = button.dataset.withdrawSubmission;
  const row = ((currentData && currentData.results) || []).find(item => String(item.id) === String(submissionId)) || {};
  const cloudReceived = row.previous_cloud_status && row.previous_cloud_status !== 'withdrawn';
  const lines = [
    '撤销这次提交？',
    `作业：${row.assignment_name || '（未命名）'}`,
    '相关视频会回到「未自查」，改完答案可以重新自查提交。',
    cloudReceived ? '注意：云端已经收到过这份提交，撤销只影响本机记录，需要老师那边也忽略请联系老师。' : '',
  ].filter(Boolean);
  if (!window.confirm(lines.join('\n'))) return;
  const statusNode = document.querySelector('#selfCheckStatus');
  button.disabled = true;
  button.textContent = '正在撤销…';
  try {
    const result = await startJob('/api/submission/withdraw', {submission_id: submissionId, reason: '学生撤销误传'}, statusNode);
    const message = String((result && (result.message || result.summary)) || '已撤销这条提交。');
    if (statusNode) statusNode.textContent = message;
    showToast(message, 9000);
    await loadLocalState();
  } catch (error) {
    const message = String((error && error.message) || '撤销失败，请稍后重试。');
    if (statusNode) { statusNode.textContent = message; statusNode.dataset.state = 'error'; }
    showToast(message, 'important');
  } finally {
    button.disabled = false;
    button.textContent = '撤销提交';
  }
});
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
async function flushOfflineQueue({silent=false}={}) { if(offlineFlushRunning)return null; offlineFlushRunning=true; try { const result=await startJob('/api/cloud/retry-pending',{},null); if(!silent) showInfo(result.ok?'离线队列已处理':'部分任务仍待补交',typeof result.remaining==='number'?`本次补传 ${Number(result.sent)||0} 条，还剩 ${result.remaining} 条待补传。`:(result.processed?`本次处理 ${result.processed} 条。`:'当前没有待补交任务。')); await loadLocalState(); return result; } catch(error) { if(!silent)showInfo('补交未完成',error.message); return null; } finally { offlineFlushRunning=false; } }
document.querySelector('#flushOfflineQueue').addEventListener('click',()=>flushOfflineQueue({silent:false}));
document.querySelector('#taskCenterList').addEventListener('click',async event=>{const start=event.target.closest('[data-start-assignment]');if(start){start.disabled=true;emitLearningEvent('ASSIGNMENT_SELECTED',{assignment_id:start.dataset.assignmentId||'',path:start.dataset.startAssignment});try{await api('/api/assignments/activate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:start.dataset.startAssignment})});await loadLocalState();showToast('作业已载入，可开始学习。');}catch(error){showInfo('作业载入失败',error.message);}finally{start.disabled=false;}return;}const button=event.target.closest('[data-focus-assignment]');if(!button)return;const input=document.querySelector('#focusTask');input.value=button.dataset.focusAssignment;input.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('.focus-studio').scrollIntoView({behavior:'smooth',block:'center'});showToast('已关联到番茄钟，不影响作业提交门禁。');});
const ASSIGNMENT_PROMPT_KEY = 'studycheck:prompted-assignments';
function assignmentPromptKey(item){
  // 同一份作业重复出现在 new_assignments 里时，path#version 是稳定标识；
  // 没有 path 的退回标题，避免同一条被当成新事件反复提示。
  const path = String(item?.path || '').trim();
  const title = String(item?.title || '').trim();
  const version = Number(item?.task_version || 1);
  return `${path || title}#${version}`;
}
function loadPromptedAssignments(){
  try {
    const raw = JSON.parse(localStorage.getItem(ASSIGNMENT_PROMPT_KEY) || '[]');
    return Array.isArray(raw) ? raw.filter(item => typeof item === 'string') : [];
  } catch { return []; }
}
function rememberPromptedAssignments(keys){
  try {
    const next = [...new Set([...loadPromptedAssignments(), ...keys.filter(Boolean)])].slice(-200);
    localStorage.setItem(ASSIGNMENT_PROMPT_KEY, JSON.stringify(next));
  } catch { /* 存不下就下次再提示一次：宁可多一次，也不能因此阻断同步 */ }
}
function selectUnpromptedAssignments(items, prompted){
  // 已提示过的跳过；同一批里重复出现的同一条也只留一条。
  const seen = new Set(prompted || []);
  const result = [];
  for (const item of items || []) {
    const key = assignmentPromptKey(item);
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(item);
  }
  return result;
}
const SYNC_PILL_KEY = 'studycheck:last-sync';
function syncClockText(date){
  const moment = date || new Date();
  return `${String(moment.getHours()).padStart(2, '0')}:${String(moment.getMinutes()).padStart(2, '0')}`;
}
function setSyncPill(text, state){
  const label = document.getElementById('syncPillText');
  const pill = document.getElementById('syncPill');
  if (label) label.textContent = text;
  if (!pill) return;
  pill.dataset.state = state || 'ok';
  pill.title = text;
}
function rememberSync(state, detail){
  // 显式同步才弹 toast；静默同步的唯一痕迹就是这里——
  // 页面内始终能看到「最后一次同步几点、成功还是失败」，静默不等于不可观察。
  const text = state === 'error' ? `同步失败 ${syncClockText()}` : `最近同步 ${syncClockText()}`;
  setSyncPill(text, state);
  try {
    localStorage.setItem(SYNC_PILL_KEY, JSON.stringify({
      state, at: new Date().toISOString(), detail: String(detail || ''),
    }));
  } catch { /* 存不下就只在本次会话里显示 */ }
}
function restoreSyncPill(){
  try {
    const saved = JSON.parse(localStorage.getItem(SYNC_PILL_KEY) || 'null');
    if (!saved || !saved.at) return;
    const time = syncClockText(new Date(saved.at));
    setSyncPill(saved.state === 'error' ? `上次同步失败 ${time}` : `最近同步 ${time}`, saved.state || 'ok');
  } catch { /* 数据坏了就当没有记录 */ }
}
async function syncTeacherAssignments({silent=false, allowPrompt=false}={}) {
  // 并发去重：已有同步在跑时返回「跳过」而不是 null——null 会被
  // syncCloudNow 当成失败，弹出误报的「任务：同步失败」。
  if (assignmentSyncRunning) return {ok: true, skipped: true, source: 'inflight'};
  assignmentSyncRunning = true;
  try {
    const result = await startJob('/api/assignments/sync',{},null);
    // The sync job writes the assignment cache/documents on disk. Refresh the
    // task centre even when the version was seen before; otherwise teacher
    // edits and a newly downloaded MD remain invisible until app restart.
    await loadLocalState();
    const syncErrors = Array.isArray(result?.errors) ? result.errors : [];
    if (result?.ok === false && result?.source !== 'cache') {
      rememberSync('error', result?.error || '同步失败');
      if (!silent) showInfo('作业同步失败', result?.error || '暂时无法连接老师发布服务。');
      return result;
    }
    rememberSync('ok');
    const fresh = Array.isArray(result?.new_assignments) ? result.new_assignments : [];
    if (!fresh.length) {
      if (!silent) showToast(syncErrors.length ? `已同步，但有 ${syncErrors.length} 份作业原文未能保存。` : '已同步，暂无老师新发布的作业。');
      return result;
    }
    // 同一批新作业会被 30 秒轮询反复返回。以前这里无条件 window.confirm：
    // 后台轮询也弹，学生什么都没做也会被一遍遍打断。现在按「path#版本」去重，
    // 只有用户主动点「同步云端」（allowPrompt）才弹对话框；
    // 后台轮询最多 toast 一次，不再反复提示。
    const prompted = loadPromptedAssignments();
    const unseen = selectUnpromptedAssignments(fresh, prompted);
    if (!unseen.length) return result;
    const unseenKeys = unseen.map(assignmentPromptKey);
    if (silent && !allowPrompt) {
      rememberPromptedAssignments(unseenKeys);
      showToast(`老师发布了 ${unseen.length} 项新作业，点“同步云端”可导入。`, 6000);
      return result;
    }
    const lines = unseen.map((item,index) => `${index + 1}. ${item.title}（v${item.task_version || 1}）`);
    const newest = unseen.find(item => item.path) || null;
    const shouldOpen = window.confirm(`老师发布了 ${unseen.length} 项新作业：\n\n${lines.join('\n')}\n\n是否现在导入最新作业？`);
    rememberPromptedAssignments(unseenKeys);
    if (shouldOpen && newest) {
      await api('/api/assignments/activate', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path:newest.path}),
      });
      await loadLocalState();
      showToast(`已导入：${newest.title}`, 4200);
    }
    return result;
  } catch(error) {
    rememberSync('error', (error && error.message) || '同步失败');
    if (!silent) showInfo('作业同步失败',error.message);
    // 把真实原因带回给调用方；返回 null 会被 syncCloudNow 显示成笼统的「同步失败」。
    return {ok: false, source: 'none', error: (error && error.message) || '同步失败'};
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
  } catch(error){ await showActionError('作业没有保存成功', error, '保存作业'); } finally {saveButton.disabled = false; saveButton.textContent = '保存作业';}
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
document.querySelector('#homeworkFields').addEventListener('change', async event => { const input=event.target.closest('[data-attach-input]'); if(!input||!input.files[0])return; const file=input.files[0]; if(file.size>20*1024*1024){showToast('单个附件不能超过 20 MB');return;} try { const content=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]||'');reader.onerror=reject;reader.readAsDataURL(file);}); await api('/api/homework/attachment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_id:document.querySelector('#homeworkForm').dataset.itemId,field_key:input.dataset.attachInput,file_name:file.name,content_type:file.type,content})}); showToast('附件已保存'); await openHomework(document.querySelector('#homeworkForm').dataset.itemId); } catch(error){showToast(error.message, 'important');} });
document.querySelector('.study-compass').addEventListener('click', event => {
  const compass = event.currentTarget;
  const paused = compass.classList.toggle('paused');
  compass.setAttribute('aria-label', paused ? '学习罗盘，动画已暂停' : '学习罗盘，动画播放中');
  showToast(paused ? '学习罗盘已暂停' : '学习罗盘继续旋转');
});
let firstRunNoticeShown = false;

// 升级后第一次打开：说明「软件已经读过你本机的旧记录」，并把识别结果摊开。
// 只弹一次，确认后 POST ack；迁移本身的备份与明细都在数据目录里，可追溯。
function firstRunLines(notice) {
  const before = notice.before || {};
  const after = notice.after || {};
  const migrated = notice.migrated || {};
  const lines = [];
  if (notice.is_first_install) {
    lines.push('这是本机第一次使用 StudyCheck，还没有导入学习任务。导入老师发的 .md 任务文件即可开始。');
  } else {
    lines.push(`已识别 ${after.courses || 0} 门课程、${after.cards || 0} 张视频卡。`);
    if (before.cards && before.cards !== after.cards) {
      lines.push(`卡片数量：${before.cards} → ${after.cards}，学习记录内容未改动。`);
    }
    if (migrated.items_fixed) {
      lines.push(`补齐了 ${migrated.items_fixed} 处旧版结构字段（缺 id、缺学习日等），不影响已有的观看与作业记录。`);
    }
    if (migrated.backup) {
      lines.push(`迁移前已备份原文件：${migrated.backup}`);
    }
  }
  if (migrated.duplicate_groups) {
    lines.push(`发现 ${migrated.duplicate_groups} 组同名课程，出于「不丢卡」的考虑没有自动合并，请让老师确认后再处理。`);
  }
  if (notice.health && notice.health.damaged) {
    lines.push(`发现 ${notice.health.damaged} 个曾经写坏的文件，已保留现场（.damaged），可在数据目录查看。`);
  }
  if (notice.error) {
    lines.push(`适配时出错：${notice.error}。学习记录保持原样，可以继续使用；如反复出现请把这段发给老师。`);
  }
  return lines;
}

async function maybeShowFirstRunNotice() {
  const notice = currentData?.first_run;
  if (!notice || firstRunNoticeShown) return;
  firstRunNoticeShown = true;
  const lines = firstRunLines(notice);
  // 升级完成这一屏是学生唯一一定会看到的地方，所以「开始修复」必须放在这里。
  // 启动阶段不自动改 25MB 进度文件（太慢，也容易让学生以为卡死），
  // 但要把入口递到手上：一次点击 = 体检 + 修复，全程有逐项进度。
  const repairCta = notice.is_first_install
    ? ''
    : `<div class="repair-cta"><button class="primary" id="firstRunRepairButton">开始体检并修复</button>`
      + `<span>会先体检再自动修复；没有问题的项目不会被改动。</span></div>`;
  const html = `<p>${notice.is_first_install ? '欢迎使用 StudyCheck。' : '本次更新已完成，软件已经读过你本机已有的学习记录。'}</p>`
    + `<ul style="margin:10px 0 0 18px;line-height:1.7">${lines.map(line => `<li>${escapeHtml(line)}</li>`).join('')}</ul>`;
  showInfo('升级完成：学习记录已适配', '', html + repairCta);
  const firstRunRepair = document.querySelector('#firstRunRepairButton');
  if (firstRunRepair) {
    firstRunRepair.addEventListener('click', async () => {
      firstRunRepair.disabled = true;
      firstRunRepair.textContent = '正在体检并修复……';
      const dialog = document.querySelector('#infoDialog');
      if (dialog && dialog.open) dialog.close();
      const panel = document.querySelector('#repairPanel');
      if (panel) {
        panel.hidden = false;
        panel.scrollIntoView({behavior: 'smooth', block: 'center'});
      }
      await runRepairNow(null);
    });
  }
  try {
    await api('/api/first-run/ack', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
  } catch { /* 记录失败最多下次再提示一次，不影响使用 */ }
}

loadLocalState().then(() => {
  maybeShowFirstRunNotice();
  restoreSyncPill();
  refreshCodexPill();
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
// 教师评分与审批结果要在页面内实时可见：15 秒一轮，标签页不可见时不跑。
setInterval(() => { if (!identityRequired && navigator.onLine && !document.hidden) refreshTeacherFeedbackSilently(); }, 15 * 1000);
document.addEventListener('visibilitychange', () => { if (!document.hidden && !identityRequired && navigator.onLine) refreshTeacherFeedbackSilently(); });
setInterval(() => { if (!identityRequired && navigator.onLine && currentData?.sync_queue?.pending_count) flushOfflineQueue({silent:true}); }, 2 * 60 * 1000);
window.addEventListener('online',()=>{if(!identityRequired)flushOfflineQueue({silent:true});});
updateClockHands();
setInterval(updateClockHands, 30000);

/* ============================================================================
   数据体检与修复（学生原话 2026-11-13：更新后打开软件要有一次全量扫描，
   有问题就调用本地 Codex 修复）

   规矩：
   1. 体检只读，不动学生任何数据；
   2. 修复逐项做、逐项打勾，一项失败不影响下一项；
   3. 「只能人工」的项（md 丢了）不给修复按钮，只说清怎么办；
   4. 每个版本首次打开自动体检一次，之后不再打扰 —— 结果放 localStorage。
   ========================================================================== */
const REPAIR_SCAN_KEY = 'studycheckRepairScanVersion';
let repairScanResult = null;

function repairLevelClass(level) {
  return level === 'error' ? 'is-error' : (level === 'warn' ? 'is-warn' : 'is-ok');
}

function renderRepairPanel(result) {
  const panel = document.querySelector('#repairPanel');
  const list = document.querySelector('#repairList');
  const hint = document.querySelector('#repairHint');
  const runButton = document.querySelector('#repairRunButton');
  if (!panel || !list || !hint) return;
  repairScanResult = result;
  const summary = (result && result.summary) || {};
  const items = Array.isArray(result && result.items) ? result.items : [];
  panel.hidden = false;
  list.innerHTML = '';
  const needs = Number(summary.needs_repair || 0);
  const codex = (result && result.codex) || {};
  const title = document.querySelector('#repairTitle');
  if (title) {
    title.textContent = needs
      ? `数据体检 · ${needs} 项需要处理`
      : '数据体检 · 没发现问题';
  }
  if (!needs) {
    hint.textContent = `共检查 ${summary.total || 0} 项，没有发现问题。`;
    if (runButton) runButton.hidden = true;
    return;
  }
  // 只有真有「Codex 才修得了」的项时，才说 Codex 状态 —— 否则这句是噪音。
  // 说法必须是四分类里的那一句，不再用「已检测到」含糊带过。
  const codexNeeded = Number(summary.codex || 0);
  const codexLine = codexNeeded
    ? ` 本机 Codex 状态：${codex.label || '未知'}${codex.detail || codex.note ? `（${codex.detail || codex.note}）` : ''}`
    : '';
  hint.textContent = `${summary.total || 0} 项里 ${needs} 项需要处理`
    + `：先由程序自动修复 ${summary.auto || 0} 项，`
    + `修不了的再交给本地 Codex（${codexNeeded} 项），`
    + `最后 ${summary.manual || 0} 项只能重新导入任务文件。`
    + codexLine;
  if (runButton) {
    runButton.hidden = false;
    runButton.disabled = false;
    runButton.textContent = '一键修复';
  }
  items.forEach(item => {
    const li = document.createElement('li');
    li.className = `repair-item ${repairLevelClass(item.level)}`;
    const samples = (item.samples || []).slice(0, 3).map(text => `<span>${escapeHtml(text)}</span>`).join('');
    const badge = item.needs_repair
      ? `<b>${item.count}</b>`
      : '<b class="ok">✓</b>';
    const action = item.needs_repair && item.kind !== 'manual'
      ? `<button class="text-button" data-repair-item="${escapeHtml(item.id)}">只修这一项</button>`
      : (item.kind === 'manual' && item.needs_repair ? '<span class="repair-manual">需重新导入</span>' : '');
    li.innerHTML = `<div class="repair-line"><strong>${escapeHtml(item.title)}</strong>${badge}${action}</div>`
      + `<p>${escapeHtml(item.detail)}</p>`
      + (samples ? `<div class="repair-samples">${samples}</div>` : '');
    list.appendChild(li);
  });
}

function renderRepairSteps(result) {
  const list = document.querySelector('#repairList');
  const hint = document.querySelector('#repairHint');
  const runButton = document.querySelector('#repairRunButton');
  if (!list || !hint) return;
  const steps = Array.isArray(result && result.steps) ? result.steps : [];
  const summary = (result && result.summary) || {};
  hint.textContent = String(result && result.message || '修复完成。');
  if (runButton) { runButton.hidden = true; }
  list.innerHTML = '';
  steps.forEach(step => {
    const li = document.createElement('li');
    const ok = step.status === 'done';
    const manual = step.status === 'manual';
    li.className = `repair-item ${ok ? 'is-ok' : (manual ? 'is-warn' : 'is-error')}`;
    const mark = ok ? '✓' : (manual ? '!' : '×');
    li.innerHTML = `<div class="repair-line"><strong>${escapeHtml(step.title)}</strong><b class="${ok ? 'ok' : ''}">${mark}</b></div>`
      + `<p>${escapeHtml(step.message || '')}</p>`;
    list.appendChild(li);
  });
  if (!steps.length) hint.textContent = '没有需要修复的项目。';
  if (summary.fixed) showToast(`已修复 ${summary.fixed} 项`);
}

async function runRepairScan(options) {
  const silent = Boolean(options && options.silent);
  const hint = document.querySelector('#repairHint');
  const button = document.querySelector('#repairScanButton');
  if (!silent) {
    if (button) button.disabled = true;
    if (hint) hint.textContent = '正在体检，请稍候……';
  }
  try {
    const result = await startJob('/api/repair/scan', {}, silent ? null : hint);
    renderRepairPanel(result);
    if (silent && !Number((result.summary || {}).needs_repair || 0)) {
      const panel = document.querySelector('#repairPanel');
      if (panel) panel.hidden = true;
    }
    return result;
  } catch (error) {
    if (!silent && hint) hint.textContent = `体检失败：${error.message}`;
    return null;
  } finally {
    if (button) button.disabled = false;
  }
}

async function runRepairNow(only) {
  const runButton = document.querySelector('#repairRunButton');
  const hint = document.querySelector('#repairHint');
  if (runButton) { runButton.disabled = true; runButton.textContent = '正在修复……'; }
  if (hint) hint.textContent = '正在修复，请不要关闭软件……';
  try {
    const body = only ? {only: [only]} : {use_codex: true};
    const result = await startJob('/api/repair/run', body, hint);
    renderRepairSteps(result);
    await loadLocalState();
    // 修完再体检一次，让学生看到「还剩几项」
    await runRepairScan({silent: true});
    return result;
  } catch (error) {
    if (hint) hint.textContent = `修复没有完成：${error.message}`;
    return null;
  } finally {
    if (runButton) { runButton.disabled = false; runButton.textContent = '一键修复'; }
  }
}

document.querySelector('#repairScanButton')?.addEventListener('click', () => runRepairScan());
document.querySelector('#repairRunButton')?.addEventListener('click', () => runRepairNow(null));
document.querySelector('#topRepairButton')?.addEventListener('click', () => {
  document.querySelector('.nav-item[data-view="home"]')?.click();
  const panel = document.querySelector('#repairPanel');
  if (!panel) return;
  panel.hidden = false;
  if (!repairScanResult) runRepairScan();
  requestAnimationFrame(() => panel.scrollIntoView({behavior: 'smooth', block: 'start'}));
});
document.querySelector('#repairList')?.addEventListener('click', event => {
  const button = event.target.closest('[data-repair-item]');
  if (!button) return;
  runRepairNow(button.dataset.repairItem);
});

/* 每个版本首次打开自动体检一次：学生刚更新完，最需要知道「有没有要修的」。 */
async function autoScanAfterUpdate() {
  const version = String((currentData && currentData.app && currentData.app.version) || '');
  if (!version) return;
  let seen = '';
  try { seen = localStorage.getItem(REPAIR_SCAN_KEY) || ''; } catch { seen = ''; }
  if (seen === version) return;
  try { localStorage.setItem(REPAIR_SCAN_KEY, version); } catch { /* 隐私模式忽略 */ }
  await runRepairScan({silent: true});
}
setTimeout(() => { autoScanAfterUpdate(); }, 2500);

/* R3 / T-C1C2C3：全局错误转发到 telemetry sink（纯新增监听，不改既有逻辑）。
 * 只上报错误摘要与来源，不带访问凭据、作答正文或评分类内容；上报失败静默。 */
(function () {
  'use strict';
  function newCorrelationId() {
    try {
      if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID().replace(/-/g, '');
    } catch (e) { /* 隐私模式忽略 */ }
    return String(Date.now()) + Math.random().toString(16).slice(2);
  }
  function forward(kind, message) {
    try {
      var event = {
        event_type: 'log',
        payload: {
          level: 'ERROR',
          message: String(kind) + ': ' + String(message || 'unknown').slice(0, 200),
          context: { source: 'web_ui', kind: String(kind) }
        },
        correlation_id: newCorrelationId()
      };
      // 本地服务注入的桥优先；无桥时走本地上报端点（路由见 client-integration.md 的 REQ）。
      if (window.__studycheckTelemetry && typeof window.__studycheckTelemetry.reportEvent === 'function') {
        window.__studycheckTelemetry.reportEvent(event);
        return;
      }
      fetch('/api/telemetry/report', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(event),
        keepalive: true
      }).catch(function () {});
    } catch (e) { /* 上报绝不影响学生 */ }
  }

  var previousOnError = window.onerror;
  window.onerror = function (message, source, lineno, colno, error) {
    forward('window.onerror', message || (error && error.message) || 'unknown');
    if (typeof previousOnError === 'function') return previousOnError.apply(this, arguments);
    return false;
  };
  window.addEventListener('unhandledrejection', function (event) {
    var reason = event && event.reason;
    forward('unhandledrejection', (reason && (reason.message || String(reason))) || 'unknown');
  });
})();

/* R3 / T-D2D3：难度三档徽标（纯新增，不改既有 UI 结构）。
 * 由 DOM 的 data-difficulty 属性驱动：容器写 data-difficulty="A|B|C"，
 * 本函数往容器内追加 .difficulty-badge（档位）与 .difficulty-desc（档位说明）。 */
const DIFFICULTY_LEVELS = {
  A: {label: 'A 档', desc: '基础巩固：按任务顺序完成即可，适合打好基础。'},
  B: {label: 'B 档', desc: '进阶提升：需要理解知识点并能迁移应用。'},
  C: {label: 'C 档', desc: '挑战冲刺：综合多个知识点，鼓励拓展与探究。'}
};

function renderDifficultyBadge() {
  document.querySelectorAll('[data-difficulty]').forEach(host => {
    const level = String(host.dataset.difficulty || '').toUpperCase();
    const meta = DIFFICULTY_LEVELS[level];
    if (!meta) return;
    let badge = host.querySelector(':scope > .difficulty-badge');
    if (!badge) {
      badge = document.createElement('span');
      badge.className = 'difficulty-badge';
      host.appendChild(badge);
    }
    badge.dataset.level = level;
    badge.textContent = meta.label;
    badge.title = meta.desc;
    let desc = host.querySelector(':scope > .difficulty-desc');
    if (!desc) {
      desc = document.createElement('span');
      desc.className = 'difficulty-desc';
      host.appendChild(desc);
    }
    desc.textContent = meta.desc;
  });
}
renderDifficultyBadge();

/* ---- SC-24 可交互难度选择器（PDF 严口径 SC-24-5，2026-12-01）---- */
/* ui-req.md §5 第 4 条：前端/数据层把档位写入 #difficultyBadgeHost 的
   data-difficulty（A/B/C），动态更新后调用 window.renderDifficultyBadge()。
   选择器为 A/B/C 按钮组，渲染进 host；切换后写 data-difficulty、
   localStorage 持久化（与 app.js 其他用户偏好同一模式）、重渲染徽标与说明。
   后端目前无 difficulty 接口（web_desktop_app.py 为红级文件，未加路由），
   档位只存本机 localStorage；如需后端存档，需主控另立 REQ 落盘路由。 */
const DIFFICULTY_STORAGE_KEY = 'studycheck.difficultyLevel';
function readSavedDifficulty() {
  try {
    const v = String(localStorage.getItem(DIFFICULTY_STORAGE_KEY) || '').toUpperCase();
    return DIFFICULTY_LEVELS[v] ? v : null;
  } catch (_) { return null; }
}
function setDifficultyLevel(level) {
  const host = document.querySelector('#difficultyBadgeHost');
  if (!host) return false;
  const v = String(level || '').toUpperCase();
  if (!DIFFICULTY_LEVELS[v]) return false;
  host.dataset.difficulty = v;
  try { localStorage.setItem(DIFFICULTY_STORAGE_KEY, v); } catch (_) { /* 隐私模式等，忽略 */ }
  window.renderDifficultyBadge();
  syncDifficultySelector(v);
  return true;
}
function syncDifficultySelector(active) {
  document.querySelectorAll('.difficulty-selector [data-level]').forEach(btn => {
    const on = btn.dataset.level === active;
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.classList.toggle('is-active', on);
  });
}
function initDifficultySelector() {
  const host = document.querySelector('#difficultyBadgeHost');
  if (!host) return;
  const saved = readSavedDifficulty();
  if (saved) host.dataset.difficulty = saved;
  if (!host.querySelector(':scope > .difficulty-selector')) {
    const group = document.createElement('div');
    group.className = 'difficulty-selector';
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', '难度档位');
    Object.keys(DIFFICULTY_LEVELS).forEach(level => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'difficulty-option';
      btn.dataset.level = level;
      btn.textContent = DIFFICULTY_LEVELS[level].label;
      btn.title = DIFFICULTY_LEVELS[level].desc;
      btn.setAttribute('aria-pressed', 'false');
      btn.addEventListener('click', () => setDifficultyLevel(level));
      group.appendChild(btn);
    });
    host.appendChild(group);
  }
  window.renderDifficultyBadge();
  syncDifficultySelector(String(host.dataset.difficulty || 'A').toUpperCase());
}
window.setDifficultyLevel = setDifficultyLevel;
initDifficultySelector();

/* ==== 0.14.0 Phase 1 学习库 begin ====
 * 学生端学习库（只新增，不改现有逻辑）：
 * - 列表/筛选/排序/详情弹窗/认领，全部走本地 8765 的 /api/library/* 代理；
 * - 认领成功后沿用现有链路：sync -> activate -> 提交/出分，一点不动；
 * - renderTaskCenter 里的自选分支（徽章/剩余天数/退回行）调用本节的三个
 *   函数：libraryClaimFor / claimRemainText / libraryWithdrawnRowsHtml。
 * - 上限 3 门 = 进行中认领数（服务端 my-claims）+ 本地进行中的下发任务数。
 */
let libraryState = {items: [], myClaims: [], activeCount: 0, online: true, fetchedAt: '', error: ''};
let libraryFilter = {difficulty: '', school: '', episodes: '', keyword: ''};
let librarySort = 'recommend';
let libraryLoaded = false;
let libraryUnlocksCache = {};

function invalidateLibraryUnlocks(libraryItemId) {
  if (libraryItemId) { delete libraryUnlocksCache[String(libraryItemId)]; return; }
  libraryUnlocksCache = {};
}

const LIBRARY_MAX_ACTIVE = 3;
const LIBRARY_DAYS_OPTIONS = [7, 14, 21, 28];

function libraryItemById(libraryItemId) {
  return (libraryState.items || []).find(item => String(item.library_item_id || item.id || '') === String(libraryItemId || '')) || null;
}

function libraryClaimFor(item) {
  const assignmentId = String((item && (item.assignment_id || item.id)) || '');
  if (!assignmentId) return null;
  const found = (libraryState.myClaims || []).find(claim => String(claim.assignment_id || '') === assignmentId);
  return found || null;
}

function claimRemainText(claim) {
  if (!claim) return '';
  // 服务端认领状态是英文码（active/extended/overdue/...），中文只在 status_label 里。
  if (String(claim.status || '') === 'overdue') return '已逾期';
  const deadline = Date.parse(claim.deadline_at || '');
  if (!Number.isFinite(deadline)) return '';
  const days = Math.ceil((deadline - Date.now()) / 86400000);
  if (days > 0) return '剩余 ' + days + ' 天';
  if (days === 0) return '今天截止';
  return '已逾期 ' + (-days) + ' 天';
}

function libraryWithdrawnRowsHtml(rows) {
  const known = new Set((rows || []).map(item => String(item.assignment_id || '')));
  const withdrawn = (libraryState.myClaims || []).filter(claim =>
    (claim.status === 'withdrawn' || claim.status === 'abandoned') &&
    String(claim.assignment_id || '') && !known.has(String(claim.assignment_id || '')));
  if (!withdrawn.length) return '';
  return withdrawn.map(claim => {
    const item = libraryItemById(claim.library_item_id);
    const title = (item && item.title) || claim.title || claim.library_item_id || '自选任务';
    return '<div class="task-center-row library-withdrawn"><span class="task-priority normal">自选</span><div><strong>' + escapeHtml(title) + '</strong><small>' + escapeHtml(claim.status_label || claim.status) + ' · 可再领一次</small></div><button class="secondary small" data-library-reclaim="' + escapeHtml(claim.library_item_id || '') + '">再领一次</button></div>';
  }).join('');
}

function libraryOpenAssignedCount() {
  const assignments = (currentData && currentData.assignments) || [];
  const now = Date.now();
  return assignments.filter(item => {
    const status = String(item.status || 'published').toLowerCase();
    if (status === 'archived' || status === 'closed') return false;
    const opensAt = Date.parse(item.opens_at);
    if (Number.isFinite(opensAt) && opensAt > now) return false;
    const deadline = Date.parse(item.deadline_at);
    if (Number.isFinite(deadline) && deadline < now) return false;
    return true;
  }).length;
}

function libraryLimitReached() {
  return (Number(libraryState.activeCount || 0) + libraryOpenAssignedCount()) >= LIBRARY_MAX_ACTIVE;
}

function libraryOffline() {
  return navigator.onLine === false || libraryState.online === false;
}

function libraryClaimBlockReason(item) {
  const id = String(item.library_item_id || item.id || '');
  const claimed = (libraryState.myClaims || []).find(claim => String(claim.library_item_id || '') === id && (claim.status === 'active' || claim.status === 'extended'));
  if (claimed) return '已认领进行中';
  if (libraryLimitReached()) return '已同时进行 3 门，先完成或退回一门再领';
  if (libraryOffline()) return '离线时不能认领，请联网后再领';
  return '';
}

async function loadLibraryState() {
  invalidateLibraryUnlocks();
  try {
    const payload = await api('/api/library/state');
    const result = payload.result || {};
    libraryState = {
      items: Array.isArray(result.items) ? result.items : [],
      myClaims: Array.isArray(result.my_claims) ? result.my_claims : [],
      activeCount: Number(result.active_count || 0),
      online: result.online !== false,
      fetchedAt: String(result.fetched_at || ''),
      error: String(result.error || '')
    };
    libraryLoaded = true;
    syncLibrarySchoolOptions();
    renderLibraryList();
    renderLibraryClaims();
    refreshLibraryUnlockBadges();
    applyCourseUnlockLocks();
    if (currentData) renderTaskCenter(currentData.assignments || [], currentData.sync_queue || {});
  } catch (error) {
    libraryState.error = (error && error.message) || '学习库加载失败。';
    renderLibraryList();
  }
}

function syncLibrarySchoolOptions() {
  const select = document.querySelector('#libraryFilterSchool');
  if (!select) return;
  const current = select.value;
  const schools = [...new Set((libraryState.items || []).map(item => String(item.visibility_school || item.school || '').trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'zh-CN'));
  select.innerHTML = '<option value="">全部</option>' + schools.map(school => '<option value="' + escapeHtml(school) + '">' + escapeHtml(school) + '</option>').join('');
  if (schools.includes(current)) select.value = current;
  else { select.value = ''; libraryFilter.school = ''; }
}

function libraryFilteredItems() {
  const keyword = String(libraryFilter.keyword || '').trim().toLowerCase();
  const items = (libraryState.items || []).filter(item => {
    if (String(item.status || '') === 'delisted') return false;
    const difficulty = String(item.difficulty || '未分档');
    if (libraryFilter.difficulty && difficulty !== libraryFilter.difficulty) return false;
    if (libraryFilter.school) {
      const school = String(item.visibility_school || item.school || '').trim();
      if (school && school !== libraryFilter.school) return false;
    }
    const episodes = Number(item.episode_count || 0);
    if (libraryFilter.episodes === 'lt50' && episodes >= 50) return false;
    if (libraryFilter.episodes === '50-150' && (episodes < 50 || episodes > 150)) return false;
    if (libraryFilter.episodes === 'gt150' && episodes <= 150) return false;
    if (keyword) {
      const hay = ((item.title || '') + ' ' + (item.course_key || '') + ' ' + (item.audience_text || '')).toLowerCase();
      if (!hay.includes(keyword)) return false;
    }
    return true;
  });
  const byTitle = (a, b) => String(a.title || '').localeCompare(String(b.title || ''), 'zh-CN');
  if (librarySort === 'episodes') items.sort((a, b) => Number(b.episode_count || 0) - Number(a.episode_count || 0) || byTitle(a, b));
  else if (librarySort === 'title') items.sort(byTitle);
  else items.sort((a, b) => (Number(b.recommended || 0) - Number(a.recommended || 0)) || (Number(b.episode_count || 0) - Number(a.episode_count || 0)) || byTitle(a, b));
  return items;
}

function renderLibraryList() {
  const list = document.querySelector('#libraryList');
  if (!list) return;
  const badge = document.querySelector('#libraryCountBadge');
  if (badge) badge.textContent = libraryLoaded ? ('共 ' + libraryState.items.length + ' 个课程包 · 进行中 ' + libraryState.activeCount + ' 门') : '未加载';
  if (!libraryLoaded) {
    list.innerHTML = '<div class="empty"><div class="empty-art">▣</div><h3>学习库还没加载</h3><p>' + escapeHtml(libraryState.error || '点“刷新学习库”拉取可认领的课程包。') + '</p></div>';
    return;
  }
  const items = libraryFilteredItems();
  if (!items.length) {
    list.innerHTML = '<div class="empty"><div class="empty-art">▣</div><h3>没有符合条件的课程包</h3><p>换个筛选条件试试。</p></div>';
    return;
  }
  list.innerHTML = items.map(item => {
    const id = String(item.library_item_id || item.id || '');
    const difficulty = String(item.difficulty || '未分档');
    const reason = libraryClaimBlockReason(item);
    const claimable = !reason;
    const hours = Number(item.estimated_hours || 0);
    return '<div class="task-center-row library-row"><span class="task-priority normal">' + escapeHtml(item.course_key || '课程包') + '</span><div><strong>' + escapeHtml(item.title || '未命名课程包') + '</strong><small>' + escapeHtml(item.episode_count || 0) + ' 集' + (hours ? ' · 预计 ' + hours + ' 小时' : '') + ' · 默认 ' + escapeHtml(item.default_days || 14) + ' 天</small><small>' + escapeHtml(item.audience_text || '') + '</small><span data-difficulty="' + escapeHtml(difficulty === '未分档' ? '' : difficulty) + '"></span>' + (difficulty === '未分档' ? '<span class="badge">未分档</span>' : '') + '</div><button class="secondary small" data-library-detail="' + escapeHtml(id) + '">查看详情</button><button class="primary small" data-library-claim="' + escapeHtml(id) + '"' + (claimable ? '' : ' disabled title="' + escapeHtml(reason) + '"') + '>' + (reason === '已认领进行中' ? '已认领进行中' : '认领') + '</button>' + (reason && reason !== '已认领进行中' ? '<small>' + escapeHtml(reason) + '</small>' : '') + '</div>';
  }).join('');
  renderDifficultyBadge();
}

function renderLibraryClaims() {
  const badge = document.querySelector('#libraryClaimsBadge');
  const list = document.querySelector('#libraryClaimsList');
  if (!list) return;
  const claims = libraryState.myClaims || [];
  const active = claims.filter(claim => claim.status === 'active' || claim.status === 'extended').length;
  if (badge) badge.textContent = active + ' 门进行中';
  if (!claims.length) {
    list.innerHTML = '<p class="muted">还没有认领记录。</p>';
    return;
  }
  list.innerHTML = claims.map(claim => {
    const item = libraryItemById(claim.library_item_id);
    const title = (item && item.title) || claim.title || claim.library_item_id || '自选任务';
    const remain = claimRemainText(claim);
    const statusLabel = claim.status_label || claim.status || '';
    const actions = [];
    if (claim.status === 'active' || claim.status === 'extended') {
      actions.push('<button class="secondary small" data-library-withdraw="' + escapeHtml(claim.claim_id || '') + '">退回</button>');
      actions.push('<button class="secondary small" data-library-extend="' + escapeHtml(claim.claim_id || '') + '">延期 7 天</button>');
    }
    if (claim.status === 'withdrawn' || claim.status === 'abandoned') {
      actions.push('<button class="secondary small" data-library-reclaim="' + escapeHtml(claim.library_item_id || '') + '">再领一次</button>');
    }
    return '<div class="task-center-row"><span class="task-priority normal">自选</span><div><strong>' + escapeHtml(title) + '</strong><small>' + escapeHtml(statusLabel) + (remain ? ' · ' + escapeHtml(remain) : '') + '</small><span data-library-unlock-badge="' + escapeHtml(claim.claim_id || '') + '"></span></div>' + actions.join('') + '</div>';
  }).join('');
}


async function loadLibraryUnlocks(libraryItemId) {
  const id = String(libraryItemId || '');
  if (!id) return null;
  if (libraryUnlocksCache[id]) return libraryUnlocksCache[id];
  try {
    const payload = await api('/api/library/' + encodeURIComponent(id) + '/unlocks/');
    const result = payload.result || null;
    if (result) libraryUnlocksCache[id] = result;
    return result;
  } catch (error) {
    return null;
  }
}

function libraryUnlocksHtml(unlocks) {
  if (!unlocks) return '';
  const episodes = Array.isArray(unlocks.episodes) ? unlocks.episodes : [];
  if (!unlocks.sequential_unlock) {
    return '<p>本课程未开启闯关模式，可按任意顺序学习。</p>';
  }
  if (!episodes.length) {
    return '<p>闯关模式已开启，但暂无分集信息（课程 MD 未解析出视频卡）。</p>';
  }
  const shown = episodes.slice(0, 200);
  const rows = shown.map(episode => {
    const num = Number(episode.episode_number || 0);
    const state = episode.locked ? '🔒 ' + (episode.unlock_reason || '未解锁') : (episode.completed ? '✓ 已完成' : '▶ 可学习');
    const title = episode.title || ('第 ' + num + ' 集');
    return '<li>' + escapeHtml(title) + ' <span>' + escapeHtml(state) + '</span></li>';
  }).join('');
  const note = unlocks.progress_available ? '' : '<p>学习进度暂不可用（服务端谱系/评审数据未就绪），暂不锁定；同步进度后刷新即可。</p>';
  return '<details open><summary>闯关进度（已解锁 ' + escapeHtml(unlocks.unlocked_count || 0) + ' / ' + episodes.length + ' 集）</summary><ol>' + rows + '</ol>' + (episodes.length > 200 ? '<p>仅显示前 200 集。</p>' : '') + '</details>' + note;
}

async function refreshLibraryUnlockBadges() {
  const claims = (libraryState.myClaims || []).filter(claim => claim.status === 'active' || claim.status === 'extended');
  for (const claim of claims) {
    const unlocks = await loadLibraryUnlocks(claim.library_item_id);
    const badge = document.querySelector('[data-library-unlock-badge="' + String(claim.claim_id || '').replace(/"/g, '') + '"]');
    if (!badge || !unlocks || !unlocks.sequential_unlock) continue;
    badge.textContent = ' · 闯关模式 · 已解锁 ' + (unlocks.unlocked_count || 0) + '/' + (unlocks.episode_count || 0) + ' 集';
  }
}

async function applyCourseUnlockLocks(course) {
  const notice = document.querySelector('#courseUnlockNotice');
  try {
    const current = course || (currentData && currentData.course) || {};
    const items = current.items || [];
    if (!items.length || !libraryLoaded) { if (notice) notice.hidden = true; return; }
    const firstId = String(items[0].id || '');
    if (!firstId) { if (notice) notice.hidden = true; return; }
    const claims = (libraryState.myClaims || []).filter(claim => claim.status === 'active' || claim.status === 'extended');
    for (const claim of claims) {
      const unlocks = await loadLibraryUnlocks(claim.library_item_id);
      if (!unlocks || !Array.isArray(unlocks.episodes) || !unlocks.episodes.length) continue;
      // 课程页没有 library_item_id：用首集 video_id 锚定（认领建的作业与本地课程同出一份 MD，首集视频身份一致）。
      if (String(unlocks.episodes[0].video_id || '') !== firstId) continue;
      if (!unlocks.sequential_unlock) {
        if (notice) { notice.hidden = false; notice.textContent = '本课程未开启闯关模式，可按任意顺序学习。'; }
        return;
      }
      const lockedByNumber = {};
      unlocks.episodes.forEach(episode => { lockedByNumber[Number(episode.episode_number)] = episode; });
      ['#courseList', '#tasksCourseList'].forEach(selector => {
        const rows = document.querySelectorAll(selector + ' .course-row');
        rows.forEach((row, index) => {
          const item = items[index] || {};
          const episodeNumber = Number(item.position || item.index || index + 1);
          const episode = lockedByNumber[episodeNumber];
          if (!episode || !episode.locked) return;
          const button = row.querySelector('[data-play-item]');
          if (button) { button.disabled = true; button.textContent = '🔒 ' + (episode.unlock_reason || '未解锁'); button.title = episode.unlock_reason || '未解锁'; }
        });
      });
      if (notice) {
        notice.hidden = false;
        notice.textContent = '闯关模式：完成上一集才能解锁下一集（已解锁 ' + (unlocks.unlocked_count || 0) + '/' + (unlocks.episode_count || 0) + ' 集）。进度以服务端为准，刚看完一集请先同步任务再刷新。';
      }
      return;
    }
    if (notice) notice.hidden = true;
  } catch (error) {
    if (notice) notice.hidden = true;
  }
}

async function openLibraryDetail(libraryItemId) {
  try {
    const payload = await api('/api/library/' + encodeURIComponent(libraryItemId) + '/');
    const item = payload.result || {};
    const id = String(item.library_item_id || libraryItemId);
    const reason = libraryClaimBlockReason(item);
    // 服务端详情不下发 episodes/rubric_text 数组：分集清单用 source_markdown
    //（学生版正文）+ cards（卡数）兜底；rubric_text 缺省时不显示评分规则行。
    const episodes = Array.isArray(item.episodes) ? item.episodes : (Array.isArray(item.episode_list) ? item.episode_list : []);
    const shown = episodes.slice(0, 200);
    const sourceMarkdown = String(item.source_markdown || '');
    const cardCount = Number(item.cards || item.episode_count || episodes.length || 0);
    const daysOptionsRaw = (Array.isArray(item.days_choices) && item.days_choices.length ? item.days_choices : LIBRARY_DAYS_OPTIONS).map(value => Number(value)).filter(value => LIBRARY_DAYS_OPTIONS.includes(value));
    const daysOptions = daysOptionsRaw.length ? daysOptionsRaw : LIBRARY_DAYS_OPTIONS;
    const days = daysOptions.map(value => '<label><input type="radio" name="library-days" value="' + value + '"' + (Number(item.default_days || 14) === value ? ' checked' : '') + '> ' + value + ' 天</label>').join(' ');
    const episodeBlock = shown.length
      ? '<details><summary>分集清单（' + episodes.length + ' 集）</summary><ol>' + shown.map(episode => '<li>' + escapeHtml(typeof episode === 'string' ? episode : (episode.title || episode.name || '')) + '</li>').join('') + '</ol>' + (episodes.length > 200 ? '<p>仅显示前 200 集。</p>' : '') + '</details>'
      : (sourceMarkdown ? '<details><summary>分集内容（' + cardCount + ' 集）</summary><pre style="white-space:pre-wrap;word-break:break-word">' + escapeHtml(sourceMarkdown.slice(0, 20000)) + '</pre>' + (sourceMarkdown.length > 20000 ? '<p>内容较长，仅显示前 20000 字。</p>' : '') + '</details>' : '');
    invalidateLibraryUnlocks(id);
    const unlocks = await loadLibraryUnlocks(id);
    const unlockBlock = libraryUnlocksHtml(unlocks);
    const html = '<div>'
      + '<p>' + escapeHtml(item.description || item.audience_text || '') + '</p>'
      + '<p>集数 ' + escapeHtml(item.episode_count || cardCount || 0) + ' · 预计 ' + escapeHtml(item.estimated_hours || '') + ' 小时 · 难度 ' + escapeHtml(item.difficulty || '未分档') + '</p>'
      + (item.defense_note ? '<p>答辩：' + escapeHtml(item.defense_note) + '</p>' : '<p>答辩：无答辩要求（答辩同学选填，领后可在“我的任务”里补选）。</p>')
      + (item.rubric_text ? '<p>评分规则：' + escapeHtml(item.rubric_text) + '</p>' : '')
      + episodeBlock
      + unlockBlock
      + '<p class="library-days">期限：' + days + '</p>'
      + '<p class="library-start">开始时间：<label><input type="radio" name="library-start" value="now" checked> 立即开始</label> <label><input type="radio" name="library-start" value="scheduled"> 预约</label> <input type="date" id="libraryStartDate"></p>'
      + (reason ? '<p>' + escapeHtml(reason) + '</p>' : '')
      + '<p><button type="button" class="primary" data-library-claim="' + escapeHtml(id) + '"' + (reason ? ' disabled' : '') + '>认领</button></p>'
      + '</div>';
    showInfo(item.title || '课程详情', '', html);
    const dateInput = document.querySelector('#libraryStartDate');
    if (dateInput) {
      const today = new Date();
      const max = new Date(Date.now() + 7 * 86400000);
      dateInput.min = today.toISOString().slice(0, 10);
      dateInput.max = max.toISOString().slice(0, 10);
      dateInput.value = today.toISOString().slice(0, 10);
    }
  } catch (error) {
    showToast((error && error.message) || '课程详情加载失败。', 'important');
  }
}

async function claimLibraryItem(libraryItemId, days, startAt) {
  if (navigator.onLine === false) { showToast('请联网后再领。'); return; }
  try {
    const payload = await api('/api/library/claim', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({library_item_id: libraryItemId, days: days || 14, start_at: startAt || ''})
    });
    const result = payload.result || {};
    showToast('认领成功，已加入我的任务。');
    const dialog = document.querySelector('#infoDialog');
    if (dialog && dialog.open) dialog.close();
    await loadLibraryState();
    await syncTeacherAssignments({silent: true});
    await loadLocalState();
    jumpToTaskCenter(String(result.assignment_id || ''));
  } catch (error) {
    showInfo('认领失败', (error && error.message) || '认领失败，请稍后重试。');
  }
}

function jumpToTaskCenter(assignmentId) {
  const homeButton = document.querySelector('.nav-item[data-view="home"]');
  if (homeButton) homeButton.click();
  requestAnimationFrame(() => {
    const center = document.querySelector('.smart-task-center');
    if (center) center.scrollIntoView({behavior: 'smooth', block: 'start'});
    if (!assignmentId) return;
    const button = document.querySelector('[data-assignment-id="' + String(assignmentId).replace(/"/g, '') + '"]');
    const card = button ? button.closest('.task-center-row') : null;
    if (card) {
      card.style.outline = '2px solid var(--accent, #e66f9e)';
      setTimeout(() => { card.style.outline = ''; }, 5000);
      card.scrollIntoView({behavior: 'smooth', block: 'center'});
    }
  });
}

async function libraryWithdrawClaim(claimId) {
  if (!window.confirm('确定退回这门自选任务吗？领后 24 小时内退回不计逾期。')) return;
  try {
    await api('/api/library/claims/' + encodeURIComponent(claimId) + '/withdraw', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    showToast('已退回。');
    await loadLibraryState();
    await loadLocalState();
  } catch (error) {
    showToast((error && error.message) || '退回失败。', 'important');
  }
}

async function libraryExtendClaim(claimId) {
  if (!window.confirm('首次延期自动批 7 天，第二次起须教师审批。确定申请延期吗？')) return;
  try {
    await api('/api/library/claims/' + encodeURIComponent(claimId) + '/extend', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    showToast('延期申请已提交。');
    await loadLibraryState();
    await loadLocalState();
  } catch (error) {
    showToast((error && error.message) || '延期失败。', 'important');
  }
}

function initLibraryPanel() {
  const openButton = document.querySelector('#libraryOpenButton');
  if (openButton) openButton.addEventListener('click', () => {
    const panel = document.querySelector('#libraryPanel');
    if (panel) panel.scrollIntoView({behavior: 'smooth', block: 'start'});
    loadLibraryState();
  });
  const refreshButton = document.querySelector('#libraryRefreshButton');
  if (refreshButton) refreshButton.addEventListener('click', () => loadLibraryState());
  const difficulty = document.querySelector('#libraryFilterDifficulty');
  if (difficulty) difficulty.addEventListener('change', () => { libraryFilter.difficulty = difficulty.value; renderLibraryList(); });
  const school = document.querySelector('#libraryFilterSchool');
  if (school) school.addEventListener('change', () => { libraryFilter.school = school.value; renderLibraryList(); });
  const episodes = document.querySelector('#libraryFilterEpisodes');
  if (episodes) episodes.addEventListener('change', () => { libraryFilter.episodes = episodes.value; renderLibraryList(); });
  const sort = document.querySelector('#librarySort');
  if (sort) sort.addEventListener('change', () => { librarySort = sort.value; renderLibraryList(); });
  const keyword = document.querySelector('#libraryFilterKeyword');
  if (keyword) keyword.addEventListener('input', () => { libraryFilter.keyword = keyword.value; renderLibraryList(); });
  const list = document.querySelector('#libraryList');
  if (list) list.addEventListener('click', event => {
    const detail = event.target.closest('[data-library-detail]');
    if (detail) { openLibraryDetail(detail.dataset.libraryDetail); return; }
    const claim = event.target.closest('[data-library-claim]');
    if (claim && !claim.disabled) claimLibraryItem(claim.dataset.libraryClaim, 14, '');
  });
  const claims = document.querySelector('#libraryClaimsList');
  if (claims) claims.addEventListener('click', event => {
    const reclaim = event.target.closest('[data-library-reclaim]');
    if (reclaim) { openLibraryDetail(reclaim.dataset.libraryReclaim); return; }
    const withdraw = event.target.closest('[data-library-withdraw]');
    if (withdraw) { libraryWithdrawClaim(withdraw.dataset.libraryWithdraw); return; }
    const extend = event.target.closest('[data-library-extend]');
    if (extend) libraryExtendClaim(extend.dataset.libraryExtend);
  });
  const taskCenter = document.querySelector('#taskCenterList');
  if (taskCenter) taskCenter.addEventListener('click', event => {
    const reclaim = event.target.closest('[data-library-reclaim]');
    if (reclaim) openLibraryDetail(reclaim.dataset.libraryReclaim);
  });
  const infoContent = document.querySelector('#infoDialogContent');
  if (infoContent) infoContent.addEventListener('click', event => {
    const claim = event.target.closest('[data-library-claim]');
    if (!claim || claim.disabled) return;
    const daysNode = document.querySelector('#infoDialogContent input[name="library-days"]:checked');
    const startNode = document.querySelector('#infoDialogContent input[name="library-start"]:checked');
    const days = daysNode ? Number(daysNode.value) : 14;
    let startAt = '';
    if (startNode && startNode.value === 'scheduled') {
      const dateInput = document.querySelector('#libraryStartDate');
      startAt = dateInput ? String(dateInput.value || '') : '';
      if (!startAt) { showToast('请先选一个开始日期。'); return; }
      // 服务端 parse_datetime 不接受裸日期，补成完整 ISO 时间（本地午夜 +08:00）。
      startAt = startAt + 'T00:00:00+08:00';
      const picked = Date.parse(startAt);
      if (!Number.isFinite(picked) || picked < Date.now() - 86400000 || picked > Date.now() + 7 * 86400000) {
        showToast('预约开始只能选未来 7 天内。');
        return;
      }
    }
    claimLibraryItem(claim.dataset.libraryClaim, days, startAt);
  });
}
initLibraryPanel();
loadLibraryState();
/* ==== 0.14.0 Phase 1 学习库 end ==== */
/* ==== 0.15.0 O2 徽章 begin ==== */
let studentBadgesLoaded = false;
let studentBadges = [];

function renderStudentBadges() {
  const list = document.querySelector('#studentBadgesList');
  const count = document.querySelector('#studentBadgesCount');
  if (!list) return;
  if (count) count.textContent = studentBadges.length + ' 枚';
  if (!studentBadges.length) {
    list.innerHTML = '<p class="muted">' + (studentBadgesLoaded ? '还没有徽章。完成一门课程或满分通过某集测验后，徽章会出现在这里。' : '徽章还没加载，同步一次云端后再看。') + '</p>';
    return;
  }
  list.innerHTML = studentBadges.map(badge => {
    const title = badge.course_title || badge.description || '';
    return '<div class="task-center-row"><span class="task-priority normal">' + escapeHtml(badge.icon || '🏅') + '</span><div><strong>' + escapeHtml(badge.name || '徽章') + '</strong><small>' + escapeHtml(title) + '</small></div></div>';
  }).join('');
}

async function loadStudentBadges() {
  try {
    const payload = await api('/api/student/badges');
    const result = payload.result || {};
    studentBadges = Array.isArray(result.badges) ? result.badges : [];
    studentBadgesLoaded = true;
  } catch (error) {
    studentBadges = [];
    studentBadgesLoaded = false;
  }
  renderStudentBadges();
}

loadStudentBadges();
/* ==== 0.15.0 O2 徽章 end ==== */


/* ==== 0.15.0 第一批 O4 学习日历 begin ====
 * 截止日历 / 截止总览（只读视图）：
 * - 数据走本地 8765 的 /api/student/calendar 代理（服务端聚合接口
 *   GET /api/student/calendar/，只返回该学生自己的截止）；
 * - 月网格复用学习日历（renderStudyCalendar）的形态：上月/下月、点某天
 *   展开当天清单；临近 3 天与已逾期由服务端算好（is_soon / is_overdue），
 *   前端只按 flag 上红，不自己算日期口径；
 * - 离线时用上次缓存（代理返回 online:false + 缓存 days），没缓存就提示联网。
 */
let deadlineCalendarState = {days: [], today: '', total: 0, online: true, fetchedAt: '', error: ''};
let deadlineCalendarCursor = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
let deadlineCalendarSelected = '';

function deadlineCalendarDayMap() {
  return new Map((deadlineCalendarState.days || []).map(day => [day.date, day]));
}

function deadlineCalendarEntryFlagText(entry) {
  if (entry.is_overdue) return '已逾期 ' + (-Number(entry.days_until || 0)) + ' 天';
  if (Number(entry.days_until) === 0) return '今天截止';
  if (entry.is_soon) return '临近 · 剩余 ' + Number(entry.days_until) + ' 天';
  return '剩余 ' + Number(entry.days_until) + ' 天';
}

function deadlineCalendarEntriesHtml(day) {
  if (!day || !(day.entries || []).length) return '<p class="muted">当天没有要交的任务。</p>';
  return day.entries.map(entry => {
    const flag = deadlineCalendarEntryFlagText(entry);
    const kind = entry.source === 'claim' ? '自选' : '下发';
    const stateClass = entry.is_overdue ? 'overdue' : (entry.is_soon ? 'due-soon' : '');
    const deadlineText = entry.deadline_at ? formatDateTime(entry.deadline_at) : '';
    const defense = entry.defense_note ? `<small>答辩说明：${escapeHtml(entry.defense_note)}</small>` : '';
    return `<div class="deadline-calendar-entry ${stateClass}"><span class="task-priority ${entry.is_overdue || entry.is_soon ? 'high' : 'normal'}">${escapeHtml(kind)}</span><div><strong>${escapeHtml(entry.title)}</strong><small>${escapeHtml(entry.status_label || entry.status || '')} · ${escapeHtml(flag)}${deadlineText ? ` · 截止 ${escapeHtml(deadlineText)}` : ''}</small>${defense}</div></div>`;
  }).join('');
}

function renderDeadlineCalendar() {
  const grid = document.querySelector('#deadlineCalendarDays');
  const monthLabel = document.querySelector('#deadlineCalendarMonth');
  const detail = document.querySelector('#deadlineCalendarDetail');
  const badge = document.querySelector('#deadlineCalendarBadge');
  if (!grid || !monthLabel || !detail) return;
  const year = deadlineCalendarCursor.getFullYear();
  const month = deadlineCalendarCursor.getMonth();
  monthLabel.textContent = `${year} 年 ${month + 1} 月`;
  const byDate = deadlineCalendarDayMap();
  const firstOffset = (new Date(year, month, 1).getDay() + 6) % 7;
  const count = new Date(year, month + 1, 0).getDate();
  const today = new Date().toISOString().slice(0, 10);
  const cells = Array.from({length: firstOffset}, () => '<span class="blank"></span>');
  for (let day = 1; day <= count; day += 1) {
    const key = `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
    const row = byDate.get(key);
    const dueCount = row ? Number(row.count || 0) : 0;
    const soon = row ? Number(row.soon_count || 0) > 0 : false;
    const over = row ? Number(row.overdue_count || 0) > 0 : false;
    const classes = ['calendar-day', 'deadline-cal-day'];
    if (dueCount) classes.push('has-due');
    if (soon) classes.push('due-soon');
    if (over) classes.push('overdue');
    if (key === today) classes.push('today');
    if (key === deadlineCalendarSelected) classes.push('selected');
    cells.push(`<button class="${classes.join(' ')}" data-deadline-date="${key}" title="${dueCount ? dueCount + ' 个截止' : '当天没有截止'}"><span>${day}</span>${dueCount ? `<b>${dueCount}</b>` : ''}</button>`);
  }
  grid.innerHTML = cells.join('');
  const hasDays = (deadlineCalendarState.days || []).length > 0;
  if (badge) badge.textContent = deadlineCalendarState.error && !hasDays ? '加载失败' : (deadlineCalendarState.online === false ? `离线缓存 · 共 ${deadlineCalendarState.total || 0} 个截止` : `共 ${deadlineCalendarState.total || 0} 个截止`);
  if (!deadlineCalendarSelected) {
    const todayRow = byDate.get(deadlineCalendarState.today || today);
    if (todayRow) deadlineCalendarSelected = todayRow.date;
    else {
      const upcoming = (deadlineCalendarState.days || []).find(day => !(day.entries || []).every(entry => entry.is_overdue));
      if (upcoming) deadlineCalendarSelected = upcoming.date;
    }
  }
  const selected = byDate.get(deadlineCalendarSelected);
  detail.innerHTML = (deadlineCalendarState.error && !hasDays)
    ? `<p class="muted">${escapeHtml(deadlineCalendarState.error)}</p>`
    : (selected
      ? `<h3>${escapeHtml(deadlineCalendarSelected)} · ${selected.entries.length} 个截止</h3>` + deadlineCalendarEntriesHtml(selected)
      : '<p class="muted">这个月没有截止日；点有数字的日期查看当天要交什么。</p>');
}

async function loadDeadlineCalendar() {
  try {
    const payload = await api('/api/student/calendar');
    const result = payload.result || {};
    deadlineCalendarState = {
      days: Array.isArray(result.days) ? result.days : [],
      today: String(result.today || ''),
      total: Number(result.total || 0),
      online: result.online !== false,
      fetchedAt: String(result.fetched_at || ''),
      error: String(result.error || '')
    };
    renderDeadlineCalendar();
  } catch (error) {
    deadlineCalendarState.error = (error && error.message) || '截止日历加载失败。';
    renderDeadlineCalendar();
  }
}

function initDeadlineCalendarPanel() {
  const openButton = document.querySelector('#deadlineCalendarOpenButton');
  if (openButton) openButton.addEventListener('click', () => {
    const panel = document.querySelector('#deadlineCalendarPanel');
    if (panel) panel.scrollIntoView({behavior: 'smooth', block: 'start'});
    loadDeadlineCalendar();
  });
  const refreshButton = document.querySelector('#deadlineCalendarRefreshButton');
  if (refreshButton) refreshButton.addEventListener('click', () => loadDeadlineCalendar());
  const prev = document.querySelector('#deadlineCalendarPrev');
  if (prev) prev.addEventListener('click', () => { deadlineCalendarCursor = new Date(deadlineCalendarCursor.getFullYear(), deadlineCalendarCursor.getMonth() - 1, 1); renderDeadlineCalendar(); });
  const next = document.querySelector('#deadlineCalendarNext');
  if (next) next.addEventListener('click', () => { deadlineCalendarCursor = new Date(deadlineCalendarCursor.getFullYear(), deadlineCalendarCursor.getMonth() + 1, 1); renderDeadlineCalendar(); });
  const grid = document.querySelector('#deadlineCalendarDays');
  if (grid) grid.addEventListener('click', event => {
    const button = event.target.closest('[data-deadline-date]');
    if (!button) return;
    deadlineCalendarSelected = button.dataset.deadlineDate || '';
    renderDeadlineCalendar();
  });
}
initDeadlineCalendarPanel();
loadDeadlineCalendar();
/* ==== 0.15.0 第一批 O4 学习日历 end ==== */

/* ==== 0.15.0 L4 逐集笔记 begin ====
 * 学生端逐集笔记（只新增；唯一改动现有函数的一处是 courseRowsHtml 里多一个
 * “记笔记”按钮，不动原有按钮与文案）：
 * - 逐集视频页：每集一行一个“记笔记”按钮，点开编辑器自动带当前课程包与
 *   集号（行号 position）；时间点 MM:SS 手填，默认 00:00——播放器是 iframe，
 *   不向页面暴露 currentTime，读不到实时播放位置；编辑器里显示本集已学习
 *   百分比作参考（见 VERIFICATION.md）。
 * - “我的笔记”汇总页：全部课程的笔记，按课程 / 集筛选；“回看”跳到对应集
 *   （当前打开的正是该课时直接打开播放器，否则提示先打开那门课）。
 * - 全部走本地 8765 的 /api/notes/* 代理；写操作要求在线 + DeviceToken，
 *   离线不进队列、直接报“联网后再记”。
 */
let notesState = {notes: [], courses: [], total: 0, loaded: false, error: ''};
let notesFilter = {course: '', episode: ''};
let notesEditingItem = null;

function notesCurrentCourse() {
  const course = (currentData && currentData.course) || {};
  const title = String(course.title || '').trim();
  return {course_key: String(course.course_key || title || '').trim(), course_title: title};
}

function notesFormatPosition(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds || 0)));
  const mm = String(Math.floor(total / 60)).padStart(2, '0');
  const ss = String(total % 60).padStart(2, '0');
  return mm + ':' + ss;
}

function notesParsePosition(text) {
  const raw = String(text || '').trim();
  if (!raw) return 0;
  if (/^\d+$/.test(raw)) return Math.max(0, parseInt(raw, 10));
  const match = raw.match(/^(\d+):([0-5]?\d)$/);
  if (!match) return null;
  return parseInt(match[1], 10) * 60 + parseInt(match[2], 10);
}

function notesCourseMatches(note) {
  const current = notesCurrentCourse();
  return String(note.course_key || '') === current.course_key
    || (current.course_title && String(note.course_title || '') === current.course_title);
}

function openNoteEditor(item) {
  const course = notesCurrentCourse();
  const episode = Number(item.position || item.index || 0);
  if (!episode) { showToast('这一集没有集号，无法记笔记。'); return; }
  notesEditingItem = item;
  document.querySelector('#notesDialogTitle').textContent = '记笔记 · 第 ' + episode + ' 集';
  document.querySelector('#notesDialogMeta').textContent = (course.course_title || course.course_key || '当前课程') + ' · 第 ' + episode + ' 集' + (item.title ? ' · ' + item.title : '') + ' · 本集已学习约 ' + Math.round(Number(item.watch_ratio || 0) * 100) + '%';
  document.querySelector('#notesPositionInput').value = '00:00';
  document.querySelector('#notesContentInput').value = '';
  document.querySelector('#notesDialog').showModal();
  document.querySelector('#notesContentInput').focus();
}

async function saveNoteFromDialog(event) {
  event.preventDefault();
  const item = notesEditingItem;
  if (!item) return;
  const course = notesCurrentCourse();
  const episode = Number(item.position || item.index || 0);
  const position = notesParsePosition(document.querySelector('#notesPositionInput').value);
  if (position === null) { showToast('时间点格式不对，请填 MM:SS，例如 02:05。'); return; }
  const content = String(document.querySelector('#notesContentInput').value || '').trim();
  if (!content) { showToast('笔记内容不能为空。'); return; }
  const button = document.querySelector('#notesSaveButton');
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    await api('/api/notes', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({course_key: course.course_key, course_title: course.course_title, episode_number: episode, position_seconds: position, content})});
    document.querySelector('#notesDialog').close();
    showToast('笔记已保存。');
    await loadNotesState();
  } catch (error) {
    showToast((error && error.message) || '笔记没有保存成功。', 'important');
  } finally {
    button.disabled = false;
    button.textContent = '保存笔记';
  }
}

async function loadNotesState() {
  const params = new URLSearchParams();
  if (notesFilter.course) params.set('course_key', notesFilter.course);
  if (notesFilter.episode) params.set('episode_number', notesFilter.episode);
  try {
    const payload = await api('/api/notes?' + params.toString());
    const result = payload.result || {};
    notesState = {notes: Array.isArray(result.notes) ? result.notes : [], courses: Array.isArray(result.courses) ? result.courses : [], total: Number(result.total || 0), loaded: true, error: ''};
  } catch (error) {
    notesState = {notes: [], courses: [], total: 0, loaded: false, error: (error && error.message) || '笔记加载失败。'};
  }
  syncNotesCourseOptions();
  renderNotesList();
}

function syncNotesCourseOptions() {
  const select = document.querySelector('#notesFilterCourse');
  if (!select) return;
  const previous = select.value || notesFilter.course;
  const options = (notesState.courses || []).map(course => '<option value="' + escapeHtml(course.course_key || '') + '">' + escapeHtml((course.course_title || course.course_key || '') + '（' + (course.count || 0) + '）') + '</option>').join('');
  select.innerHTML = '<option value="">全部课程</option>' + options;
  select.value = (notesState.courses || []).some(course => String(course.course_key || '') === String(previous || '')) ? previous : '';
  notesFilter.course = select.value || '';
}

function renderNotesList() {
  const list = document.querySelector('#notesList');
  const badge = document.querySelector('#notesCountBadge');
  if (!list) return;
  if (badge) badge.textContent = notesState.loaded ? ('共 ' + notesState.total + ' 条') : (notesState.error || '未加载');
  if (!notesState.loaded) {
    list.innerHTML = '<div class="empty"><div class="empty-art">✎</div><h3>笔记还没加载</h3><p>' + escapeHtml(notesState.error || '点“刷新笔记”重试。') + '</p></div>';
    return;
  }
  if (!notesState.notes.length) {
    list.innerHTML = '<div class="empty"><div class="empty-art">✎</div><h3>还没有笔记</h3><p>在课程清单里点某一集的“记笔记”，随时记一条。</p></div>';
    return;
  }
  list.innerHTML = notesState.notes.map(note => '<div class="task-center-row"><span class="task-priority normal">第 ' + escapeHtml(note.episode_number) + ' 集</span><div><strong>' + escapeHtml(note.course_title || note.course_key || '课程') + '</strong><small>' + escapeHtml(note.position_label || notesFormatPosition(note.position_seconds)) + ' · ' + escapeHtml(new Date(note.created_at || '').toLocaleString('zh-CN')) + '</small><p>' + escapeHtml(note.content || '') + '</p></div><button class="secondary small" data-notes-jump="' + escapeHtml(note.note_id) + '">回看这一集</button><button class="secondary small" data-notes-delete="' + escapeHtml(note.note_id) + '">删除</button></div>').join('');
}

function jumpToNote(noteId) {
  const note = (notesState.notes || []).find(item => String(item.note_id) === String(noteId));
  if (!note) { showToast('这条笔记找不到了，刷新后再试。'); return; }
  if (!notesCourseMatches(note)) {
    showToast('这条笔记属于《' + (note.course_title || note.course_key || '') + '》，请先打开那门课，再回看第 ' + note.episode_number + ' 集。');
    return;
  }
  const items = ((currentData && currentData.course && currentData.course.items) || []);
  const target = items.find(item => Number(item.position || item.index || 0) === Number(note.episode_number));
  if (!target) { showToast('当前课程里没有第 ' + note.episode_number + ' 集。'); return; }
  const row = document.querySelector('.course-row[data-item-id="' + CSS.escape(String(target.id)) + '"]');
  if (row) row.scrollIntoView({block: 'center'});
  showToast('已定位到第 ' + note.episode_number + ' 集（' + (note.position_label || notesFormatPosition(note.position_seconds)) + '）。');
  openCourseItem(target.id);
}

async function deleteNote(noteId) {
  const note = (notesState.notes || []).find(item => String(item.note_id) === String(noteId));
  if (!note) return;
  if (!window.confirm('确定删除这条笔记吗？第 ' + note.episode_number + ' 集 ' + (note.position_label || '') + ' 的笔记将无法恢复。')) return;
  try {
    await api('/api/notes/' + encodeURIComponent(noteId) + '/delete', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    showToast('笔记已删除。');
    await loadNotesState();
  } catch (error) {
    showToast((error && error.message) || '笔记没有删除成功。', 'important');
  }
}

function initNotesPanel() {
  const refresh = document.querySelector('#notesRefreshButton');
  if (refresh) refresh.addEventListener('click', loadNotesState);
  const course = document.querySelector('#notesFilterCourse');
  if (course) course.addEventListener('change', () => { notesFilter.course = course.value; loadNotesState(); });
  const episode = document.querySelector('#notesFilterEpisode');
  if (episode) episode.addEventListener('change', () => { notesFilter.episode = episode.value; loadNotesState(); });
  const list = document.querySelector('#notesList');
  if (list) list.addEventListener('click', event => {
    const jump = event.target.closest('[data-notes-jump]');
    if (jump) { jumpToNote(jump.dataset.notesJump); return; }
    const del = event.target.closest('[data-notes-delete]');
    if (del) deleteNote(del.dataset.notesDelete);
  });
  ['#courseList', '#tasksCourseList'].forEach(selector => {
    const container = document.querySelector(selector);
    if (container) container.addEventListener('click', event => {
      const button = event.target.closest('[data-note-item]');
      if (!button) return;
      const items = ((currentData && currentData.course && currentData.course.items) || []);
      const item = items.find(entry => String(entry.id) === String(button.dataset.noteItem)) || {};
      openNoteEditor(item);
    });
  });
  const form = document.querySelector('#notesForm');
  if (form) form.addEventListener('submit', saveNoteFromDialog);
  const close = document.querySelector('#notesDialogClose');
  if (close) close.addEventListener('click', () => document.querySelector('#notesDialog').close());
}
initNotesPanel();
loadNotesState();
/* ==== 0.15.0 L4 逐集笔记 end ==== */

/* ==== 课程册一期 begin ==== */
let catalogState = {entries: [], totalCourses: 0, totalDownloadedText: '', totalResidueText: '', downloading: false, error: ''};
let catalogFilter = {status: '', favorite: false, keyword: '', sort: 'last_accessed'};
let catalogDetailKey = '';
let catalogStorage = null;

function catalogStatusLabel(status) {
  const labels = {completed: '已完成', in_progress: '进行中', not_started: '未开始', overdue: '已逾期', withdrawn: '已退回', abandoned: '已放弃'};
  return labels[status] || status || '未开始';
}

function catalogWatchLabel(state) {
  if (state === '看完') return '已看完';
  if (state === '在看') return '在看';
  return '未看';
}

function catalogDurationText(seconds) {
  const total = Number(seconds || 0);
  if (!total) return '';
  const minutes = Math.round(total / 60);
  if (minutes < 60) return minutes + ' 分钟';
  return Math.floor(minutes / 60) + ' 小时 ' + (minutes % 60) + ' 分钟';
}

function catalogListParams() {
  const params = new URLSearchParams();
  if (catalogFilter.status) params.set('status', catalogFilter.status);
  if (catalogFilter.favorite) params.set('favorite', '1');
  if (catalogFilter.keyword) params.set('q', catalogFilter.keyword);
  params.set('sort', catalogFilter.sort);
  return params.toString();
}

async function loadCatalogState() {
  const list = document.querySelector('#catalogList');
  const summary = document.querySelector('#catalogSummary');
  try {
    const payload = await api('/api/catalog/?' + catalogListParams());
    catalogState = (payload && payload.result) || {};
    if (summary) {
      summary.textContent = '共 ' + (catalogState.total_courses || 0) + ' 门课 · 已下载 ' + (catalogState.total_downloaded_text || '0 B') + ' · 残留 ' + (catalogState.total_residue_text || '0 B');
    }
    renderCatalogList();
  } catch (error) {
    if (summary) summary.textContent = '课程册加载失败：' + ((error && error.message) || '未知错误');
    if (list) list.innerHTML = '<p class="muted">课程册加载失败，点“刷新”再试一次。</p>';
  }
}

function catalogEntryMeta(entry) {
  const bits = [];
  if (entry.teacher) bits.push(escapeHtml(entry.teacher));
  if (entry.school) bits.push(escapeHtml(entry.school));
  bits.push((entry.episode_count || 0) + ' 集');
  if (entry.estimated_hours) bits.push('约 ' + entry.estimated_hours + ' 小时');
  bits.push('难度 ' + escapeHtml(entry.difficulty || '未分档'));
  return bits.join(' · ');
}

function catalogBookCoverMeta(entry) {
  // 书封内容宽约 174px，一行放不下“教师 · 学校 · 集数 · 时长 · 难度”
  // （约 27 字）；拆成两行定长槽：第一行校名（教师/学校，可截断）+
  // 集数（定长不截），第二行时长 + 难度（都不截）。全部字段都在，
  // 只是换了排布；打开书的详情页仍用 catalogEntryMeta 的一行版。
  const name = [entry.teacher, entry.school].filter(Boolean).map(escapeHtml).join(' · ');
  const nameSpan = name ? '<span class="book-meta-name">' + name + '</span>' : '';
  const line1 = '<span class="book-meta-line">' + nameSpan + '<span>' + (entry.episode_count || 0) + ' 集</span></span>';
  const hoursSpan = entry.estimated_hours ? '<span>约 ' + entry.estimated_hours + ' 小时</span>' : '';
  const line2 = '<span class="book-meta-line">' + hoursSpan + '<span>难度 ' + escapeHtml(entry.difficulty || '未分档') + '</span></span>';
  return '<p class="book-meta">' + line1 + line2 + '</p>';
}

function catalogDeleteButton(key, label) {
  const disabled = catalogState.downloading ? ' disabled' : '';
  return '<button class="button secondary" type="button" data-catalog-delete="' + key + '"' + disabled + '>' + label + '</button>';
}

function catalogBookCover(entry) {
  const key = escapeHtml(entry.course_key || '');
  const progress = Number(entry.progress_percent || 0);
  const downloaded = (entry.downloaded_count || 0) + '/' + (entry.total_videos || entry.episode_count || 0) + ' 集';
  const termBadge = entry.term_ended ? ' <span class="badge">已结课·复习模式</span>' : '';
  const favStar = entry.favorite ? '★ 已收藏' : '☆ 收藏';
  const selected = !!entry.selected;
  const libraryId = escapeHtml(entry.library_item_id || '');
  const claimId = escapeHtml(entry.claim_id || '');
  const selectButton = selected
    ? (claimId ? '<button class="button secondary" type="button" data-catalog-deselect="' + claimId + '" data-title="' + escapeHtml(entry.title || '') + '">取消选课</button>' : '')
    : (libraryId ? '<button class="button primary" type="button" data-catalog-select="' + libraryId + '" data-title="' + escapeHtml(entry.title || '') + '">选这门课</button>' : '<span class="muted">仅本地</span>');
  return '<div class="book-cover' + (selected ? ' book-selected' : '') + '" data-course-key="' + key + '">' +
    '<div class="book-spine"></div>' +
    '<div class="book-face" data-catalog-open="' + key + '" role="button" tabindex="0">' +
    (selected ? '<span class="book-ribbon">在学</span>' : '') +
    '<h3>' + escapeHtml(entry.title || '未命名课程') + '</h3>' +
    catalogBookCoverMeta(entry) +
    '<div class="catalog-progress"><i style="width:' + progress + '%"></i></div>' +
    '<p class="book-progress"><span>进度 ' + progress + '%</span><span>已下载 ' + downloaded + '</span></p>' +
    '<p class="book-size">已占 ' + escapeHtml(entry.downloaded_text || '0 B') + '</p>' +
    '<p><span class="badge">' + escapeHtml(catalogStatusLabel(entry.status)) + '</span>' + termBadge + '</p>' +
    '<p class="muted book-last">上次学习：<span>' + escapeHtml(formatDateTime(entry.last_accessed_at)) + '</span></p>' +
    '</div>' +
    '<div class="book-actions">' +
    '<button class="button secondary" type="button" data-catalog-open="' + key + '">打开</button>' +
    selectButton +
    '<button class="button secondary" type="button" data-catalog-favorite="' + key + '">' + favStar + '</button>' +
    '</div></div>';
}

function renderCatalogList() {
  const myShelf = document.querySelector('#myShelf');
  const libraryShelf = document.querySelector('#libraryShelf');
  if (!myShelf || !libraryShelf) return;
  const entries = catalogState.entries || [];
  const mine = entries.filter(entry => entry.selected);
  const library = entries.filter(entry => !entry.selected);
  const myCount = document.querySelector('#myShelfCount');
  if (myCount) myCount.textContent = '已选 ' + (catalogState.selected_count != null ? catalogState.selected_count : mine.length) + ' 门（同时最多 ' + (catalogState.select_limit || 3) + ' 门）';
  myShelf.innerHTML = mine.length ? mine.map(entry => catalogBookCover(entry)).join('') : '<p class="muted">书架还是空的，去下面的书库选一本课。</p>';
  libraryShelf.innerHTML = library.length ? library.map(entry => catalogBookCover(entry)).join('') : '<p class="muted">没有符合条件的课程。</p>';
}

async function loadCatalogDetail(courseKey) {
  const detail = document.querySelector('#catalogDetail');
  if (!detail) return;
  try {
    const payload = await api('/api/catalog/' + encodeURIComponent(courseKey) + '/');
    const data = (payload && payload.result) || {};
    catalogDetailKey = courseKey;
    renderCatalogDetail(data);
    detail.hidden = false;
    detail.scrollIntoView({block: 'start'});
  } catch (error) {
    showToast((error && error.message) || '课程详情加载失败。', 'important');
  }
}

function catalogHomeworkLabel(status) {
  const labels = {not_started: '作业未开始', draft: '作业草稿', filled: '作业已填', submitted: '作业已交', graded: '作业已批'};
  return labels[status] || '作业未开始';
}

function catalogEpisodeRow(entry, episode, disabled) {
  const key = escapeHtml(entry.course_key || '');
  const id = escapeHtml(String(episode.id || ''));
  const duration = catalogDurationText(episode.declared_seconds);
  const action = episode.downloaded
    ? '<button class="button secondary" type="button" data-catalog-delete-episode="' + key + '" data-episode-id="' + id + '"' + disabled + '>删除本集</button>'
    : '<span class="muted">未下载</span>';
  return '<div class="catalog-episode-row">' +
    '<div><strong>第 ' + Number(episode.position || 0) + ' 集 ' + escapeHtml(episode.title || '') + '</strong>' +
    '<p class="muted">' + (duration ? duration + ' · ' : '') + catalogWatchLabel(episode.watch_state) + ' · ' + escapeHtml(episode.download_state || '') + ' · ' + escapeHtml(episode.size_text || '0 B') + ' · ' + escapeHtml(catalogHomeworkLabel(episode.homework_status)) + '</p></div>' +
    '<div class="panel-actions">' + action + '</div></div>';
}

function renderCatalogDetail(data) {
  const detail = document.querySelector('#catalogDetail');
  if (!detail) return;
  const entry = data.entry || {};
  const episodes = data.episodes || [];
  const disabled = data.downloading ? ' disabled' : '';
  const key = escapeHtml(entry.course_key || '');
  const selected = !!entry.selected;
  const claimId = escapeHtml(entry.claim_id || '');
  const markdownPath = entry.markdown_path || '';
  const selectButton = selected
    ? (claimId ? '<button class="button secondary" type="button" data-catalog-deselect="' + claimId + '" data-title="' + escapeHtml(entry.title || '') + '">取消选课</button>' : '')
    : (entry.library_item_id ? '<button class="button primary" type="button" data-catalog-select="' + escapeHtml(entry.library_item_id) + '" data-title="' + escapeHtml(entry.title || '') + '">选这门课</button>' : '');
  // D2：认领课没有本地 MD 时 markdownPath 为空，旧代码直接渲染 disabled
  // 按钮——点 disabled 按钮不发任何事件，看起来就是“死按钮”。有进行中认
  // 领时改走 start-library：服务端用详情原文物化本地课，再正常开始作业。
  const homeworkButton = markdownPath
    ? '<button class="button primary" type="button" data-catalog-homework="' + escapeHtml(markdownPath) + '">开始作业</button>'
    : (claimId
      ? '<button class="button primary" type="button" data-catalog-start-library="' + key + '">开始作业</button>'
      : '<button class="button secondary" type="button" disabled title="这门课尚未同步到本机">开始作业</button>');
  let html = '<div class="book-open">' +
    '<div class="book-page book-page-left">' +
    '<div class="book-mini-cover"><div class="book-spine"></div><div class="book-face"><h3>' + escapeHtml(entry.title || '未命名课程') + '</h3>' +
    '<p class="book-meta">' + catalogEntryMeta(entry) + '</p></div></div>' +
    '<div class="catalog-progress"><i style="width:' + Number(entry.progress_percent || 0) + '%"></i></div>' +
    '<p class="muted">进度 ' + Number(entry.progress_percent || 0) + '% · 已下载 ' + (entry.downloaded_count || 0) + '/' + (entry.total_videos || entry.episode_count || 0) + ' 集 · 已占 ' + escapeHtml(entry.downloaded_text || '0 B') + '</p>' +
    '<p><span class="badge">' + escapeHtml(catalogStatusLabel(entry.status)) + '</span>' + (entry.term_ended ? ' <span class="badge">已结课·复习模式</span>' : '') + (entry.deadline_at ? ' <span class="muted">截止 ' + escapeHtml(formatDateTime(entry.deadline_at)) + '</span>' : '') + '</p>' +
    '<div class="panel-actions">' +
    '<button class="button secondary" type="button" data-catalog-notes="' + key + '">查看笔记</button>' +
    homeworkButton + selectButton +
    '</div><div class="panel-actions">' +
    '<button class="button secondary" type="button" id="catalogDetailBack">返回课程册</button>' +
    catalogDeleteButton(key, '删除本课全部视频') +
    '</div></div>' +
    '<div class="book-page book-page-right"><h3>目录</h3>';
  if (!episodes.length) {
    html += '<p class="muted">这门课尚未同步到本机（没有本地课程记录），分集清单不可用。</p>';
  } else {
    html += episodes.map(episode => catalogEpisodeRow(entry, episode, disabled)).join('');
  }
  html += '</div></div>';
  detail.innerHTML = html;
  const back = detail.querySelector('#catalogDetailBack');
  if (back) back.addEventListener('click', () => { detail.hidden = true; catalogDetailKey = ''; });
}

async function catalogDeleteVideos(courseKey, episodeIds) {
  if (catalogState.downloading) { showToast('正在下载中，稍后再删。'); return; }
  const body = episodeIds ? {episode_ids: episodeIds} : {};
  let plan;
  try {
    const payload = await api('/api/catalog/' + encodeURIComponent(courseKey) + '/delete-videos/dry-run', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    plan = (payload && payload.result) || {};
  } catch (error) {
    showToast((error && error.message) || '删除前预估失败。', 'important');
    return;
  }
  const scope = episodeIds ? ('选中 ' + episodeIds.length + ' 集') : '整门课';
  let message = '确定删除《' + (plan.title || '') + '》' + scope + '的视频吗？\n将删除 ' + (plan.file_count || 0) + ' 个文件，释放 ' + (plan.freed_text || '0 B');
  if (plan.residue_count) message += '，另清理 ' + plan.residue_count + ' 个残留文件（' + (plan.residue_freed_text || '0 B') + '）';
  message += '。\n视频会先放进回收站，保留 7 天；' + (plan.kept || '') + '。';
  const entry = (catalogState.entries || []).find(item => String(item.course_key) === String(courseKey));
  if (entry && entry.status === 'in_progress') message += '\n注意：这门课正在进行中。';
  if (!window.confirm(message)) return;
  try {
    const payload = await api('/api/catalog/' + encodeURIComponent(courseKey) + '/delete-videos', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const result = (payload && payload.result) || {};
    showToast('已删除 ' + (result.deleted_count || 0) + ' 个文件，释放 ' + (result.freed_text || '0 B') + '。');
    await loadCatalogState();
    await loadCatalogStorage();
    if (catalogDetailKey) await loadCatalogDetail(catalogDetailKey);
  } catch (error) {
    showToast((error && error.message) || '删除失败。', 'important');
  }
}

async function catalogToggleFavorite(courseKey) {
  const entry = (catalogState.entries || []).find(item => String(item.course_key) === String(courseKey));
  const next = !(entry && entry.favorite);
  try {
    await api('/api/catalog/' + encodeURIComponent(courseKey) + '/favorite', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({favorite: next})});
    await loadCatalogState();
  } catch (error) {
    showToast((error && error.message) || '收藏切换失败。', 'important');
  }
}

async function catalogSelectBook(libraryItemId, title) {
  if (!libraryItemId) { showToast('这门课不在学习库里，选不了。'); return; }
  if (navigator.onLine === false) { showToast('请联网后再选。'); return; }
  try {
    await api('/api/library/claim', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({library_item_id: libraryItemId, days: 14, start_at: ''})});
    showToast('已选《' + (title || '') + '》，在我的书架上。');
    await loadLibraryState();
    await loadCatalogState();
    await loadLocalState();
    if (catalogDetailKey) await loadCatalogDetail(catalogDetailKey);
  } catch (error) {
    showInfo('选课失败', (error && error.message) || '选课失败，请稍后重试。');
  }
}

async function catalogDeselectBook(claimId, title) {
  if (!claimId) { showToast('这门课没有认领记录，取消不了。'); return; }
  if (!window.confirm('确定把《' + (title || '') + '》放回书库吗？\n进度和已交作业都会保留，之后可以再选。')) return;
  try {
    await api('/api/library/claims/' + encodeURIComponent(claimId) + '/withdraw', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    showToast('已放回书库。');
    await loadLibraryState();
    await loadLocalState();
    await loadCatalogState();
    if (catalogDetailKey) await loadCatalogDetail(catalogDetailKey);
  } catch (error) {
    showToast((error && error.message) || '取消选课失败。');
  }
}

async function catalogOpenNotes(courseKey) {
  if (!courseKey) return;
  notesFilter.course = courseKey;
  const select = document.querySelector('#notesFilterCourse');
  if (select) {
    const hasOption = Array.from(select.options || []).some(option => option.value === courseKey);
    if (hasOption) select.value = courseKey;
  }
  await loadNotesState();
  // loadNotesState 末尾的 syncNotesCourseOptions 会把没有笔记的课从筛
  // 选里清掉（选项里没有这门课就把 notesFilter.course 置空），这里把
  // 入口指定的课重新钉住；列表本身已按这门课过滤过，无需重刷。
  notesFilter.course = courseKey;
  const panel = document.querySelector('#notesPanel');
  if (panel) panel.scrollIntoView({behavior: 'smooth', block: 'start'});
}

async function catalogStartHomework(markdownPath) {
  if (!markdownPath) { showToast('这门课尚未同步到本机，作业入口不可用。'); return; }
  try {
    await api('/api/assignments/activate', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path: markdownPath})});
    await loadLocalState();
    showToast('作业已载入，可开始学习。');
    document.querySelector('.nav-item[data-view="tasks"]').click();
  } catch (error) {
    showInfo('作业载入失败', (error && error.message) || '作业载入失败。');
  }
}

async function catalogStartLibrary(courseKey) {
  // D2：认领课的书页“开始作业”——本地没有 MD，先物化再进任务页。
  // 与 catalogStartHomework 同一成功路径（载入 → 刷新 → 跳任务页）。
  if (!courseKey) { showToast('这门课尚未同步到本机，作业入口不可用。'); return; }
  try {
    await api('/api/catalog/' + encodeURIComponent(courseKey) + '/start-library', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    await loadLocalState();
    await loadCatalogState();
    showToast('作业已载入，可开始学习。');
    document.querySelector('.nav-item[data-view="tasks"]').click();
  } catch (error) {
    showInfo('作业载入失败', (error && error.message) || '作业载入失败。');
  }
}

async function loadCatalogStorage() {
  const summary = document.querySelector('#storageSummary');
  try {
    const payload = await api('/api/catalog/storage/');
    catalogStorage = (payload && payload.result) || {};
    renderCatalogStorage();
    if (summary) summary.textContent = '下载根目录：' + (catalogStorage.downloads_root || '—');
  } catch (error) {
    if (summary) summary.textContent = '存储总览加载失败：' + ((error && error.message) || '未知错误');
  }
}

function renderCatalogStorage() {
  const data = catalogStorage || {};
  const cards = document.querySelector('#storageCards');
  if (cards) {
    cards.innerHTML = '<div class="catalog-storage-card"><strong>已下载总大小</strong><p>' + escapeHtml(data.total_downloaded_text || '0 B') + '</p></div>' +
      '<div class="catalog-storage-card"><strong>磁盘可用空间</strong><p>' + escapeHtml(data.free_text || '—') + '</p></div>' +
      '<div class="catalog-storage-card"><strong>残留文件</strong><p>' + escapeHtml(data.total_residue_text || '0 B') + '</p></div>' +
      '<div class="catalog-storage-card"><strong>回收站占用</strong><p>' + escapeHtml(data.trash_text || '0 B') + '</p></div>';
  }
  const ranking = document.querySelector('#storageRanking');
  if (ranking) {
    const rows = (data.ranking || []).filter(entry => Number(entry.downloaded_bytes || 0) > 0).slice(0, 20);
    ranking.innerHTML = rows.length ? rows.map(entry => '<div class="catalog-row"><div><strong>' + escapeHtml(entry.title || '') + '</strong><p class="muted">' + escapeHtml(entry.downloaded_text || '0 B') + ' · 已下载 ' + (entry.downloaded_count || 0) + '/' + (entry.total_videos || entry.episode_count || 0) + ' 集</p></div><div class="panel-actions"><button class="button secondary" type="button" data-catalog-open="' + escapeHtml(entry.course_key || '') + '">打开</button>' + catalogDeleteButton(escapeHtml(entry.course_key || ''), '删视频') + '</div></div>').join('') : '<p class="muted">还没有已下载的视频。</p>';
  }
  const completed = document.querySelector('#storageCompletedList');
  if (completed) {
    const done = (data.ranking || []).filter(entry => entry.status === 'completed' && Number(entry.downloaded_bytes || 0) > 0);
    completed.innerHTML = done.length ? done.map(entry => '<label class="catalog-check"><input type="checkbox" data-storage-completed="' + escapeHtml(entry.course_key || '') + '"> ' + escapeHtml(entry.title || '') + '（' + escapeHtml(entry.downloaded_text || '0 B') + '）</label>').join('') : '<p class="muted">没有已完成且还占着空间的课程。</p>';
  }
  const residue = document.querySelector('#storageResidueText');
  if (residue) residue.textContent = '当前残留约 ' + (data.total_residue_text || '0 B') + '（.alt* 与 .part 文件）。清理只删残留，不动已下载的正片、任务书、进度与作业。';
  const trash = document.querySelector('#storageTrashList');
  if (trash) {
    const groups = data.trash || [];
    trash.innerHTML = groups.length ? groups.map(group => '<div class="catalog-row"><div><strong>' + escapeHtml(group.name || '') + '</strong><p class="muted">' + escapeHtml(group.size_text || '0 B') + ' · ' + escapeHtml(group.created_at || '') + ' · 还剩 ' + Number(group.expires_in_days || 0) + ' 天' + (group.has_manifest ? '' : ' · 无恢复记录') + '</p></div><div class="panel-actions"><button class="button secondary" type="button" data-catalog-restore="' + escapeHtml(group.name || '') + '"' + (group.has_manifest ? '' : ' disabled') + '>恢复</button></div></div>').join('') : '<p class="muted">回收站是空的。</p>';
  }
}

async function catalogCleanupResidue() {
  let plan;
  try {
    const payload = await api('/api/catalog/cleanup-residue', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({dry_run: true})});
    plan = (payload && payload.result) || {};
  } catch (error) {
    showToast((error && error.message) || '残留预估失败。', 'important');
    return;
  }
  if (!plan.deleted_count) { showToast('没有可清理的残留文件。'); return; }
  if (!window.confirm('确定清理残留文件吗？\n将删除 ' + (plan.deleted_count || 0) + ' 个残留文件，释放 ' + (plan.freed_text || '0 B') + '。\n只删 .alt* 与 .part 残留，不动正片、任务书、进度与作业。')) return;
  try {
    const payload = await api('/api/catalog/cleanup-residue', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})});
    const result = (payload && payload.result) || {};
    showToast('已清理 ' + (result.deleted_count || 0) + ' 个残留文件，释放 ' + (result.freed_text || '0 B') + '。');
    await loadCatalogState();
    await loadCatalogStorage();
  } catch (error) {
    showToast((error && error.message) || '残留清理失败。', 'important');
  }
}

async function catalogDeleteCompletedSelected() {
  const boxes = Array.from(document.querySelectorAll('[data-storage-completed]:checked'));
  if (!boxes.length) { showToast('请先勾选要删除的已完成课程。'); return; }
  const keys = boxes.map(box => box.dataset.storageCompleted);
  let totalFiles = 0;
  let totalFreed = '';
  try {
    for (const key of keys) {
      const payload = await api('/api/catalog/' + encodeURIComponent(key) + '/delete-videos/dry-run', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})});
      const plan = (payload && payload.result) || {};
      totalFiles += Number(plan.file_count || 0);
      totalFreed = plan.freed_text || totalFreed;
    }
  } catch (error) {
    showToast((error && error.message) || '批量删除前预估失败。', 'important');
    return;
  }
  if (!window.confirm('确定删除所选 ' + keys.length + ' 门已完成课程的视频吗？\n共 ' + totalFiles + ' 个文件，视频会先放进回收站，保留 7 天；任务书、进度与作业不受影响。')) return;
  try {
    const payload = await api('/api/catalog/delete-batch', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({course_keys: keys})});
    const result = (payload && payload.result) || {};
    showToast('批量删除完成：共删除 ' + (result.deleted_count || 0) + ' 个文件，释放 ' + (result.freed_text || '0 B') + '。');
    await loadCatalogState();
    await loadCatalogStorage();
  } catch (error) {
    showToast((error && error.message) || '批量删除失败。', 'important');
  }
}

async function catalogEmptyTrash() {
  let plan;
  try {
    const payload = await api('/api/catalog/trash/empty', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({dry_run: true})});
    plan = (payload && payload.result) || {};
  } catch (error) {
    showToast((error && error.message) || '清空回收站预估失败。', 'important');
    return;
  }
  if (!plan.deleted_count) { showToast('回收站已经是空的。'); return; }
  if (!window.confirm('确定清空回收站吗？\n将删除 ' + (plan.deleted_count || 0) + ' 组，释放 ' + (plan.freed_text || '0 B') + '，清空后不可恢复。')) return;
  try {
    const payload = await api('/api/catalog/trash/empty', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})});
    const result = (payload && payload.result) || {};
    showToast('回收站已清空，删除 ' + (result.deleted_count || 0) + ' 组，释放 ' + (result.freed_text || '0 B') + '。');
    await loadCatalogStorage();
  } catch (error) {
    showToast((error && error.message) || '清空回收站失败。', 'important');
  }
}

async function catalogRestoreTrash(name) {
  try {
    const payload = await api('/api/catalog/trash/restore', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name: name})});
    const result = (payload && payload.result) || {};
    showToast('已恢复 ' + (result.restored_count || 0) + ' 个文件。');
    await loadCatalogState();
    await loadCatalogStorage();
  } catch (error) {
    showToast((error && error.message) || '恢复失败。', 'important');
  }
}

function initCatalogPanel() {
  const refresh = document.querySelector('#catalogRefreshButton');
  if (refresh) refresh.addEventListener('click', loadCatalogState);
  const status = document.querySelector('#catalogStatusFilter');
  if (status) status.addEventListener('change', () => { catalogFilter.status = status.value; loadCatalogState(); });
  const fav = document.querySelector('#catalogFavoriteFilter');
  if (fav) fav.addEventListener('change', () => { catalogFilter.favorite = fav.checked; loadCatalogState(); });
  const keyword = document.querySelector('#catalogKeyword');
  if (keyword) keyword.addEventListener('input', () => { catalogFilter.keyword = keyword.value.trim(); loadCatalogState(); });
  const sort = document.querySelector('#catalogSort');
  if (sort) sort.addEventListener('change', () => { catalogFilter.sort = sort.value; loadCatalogState(); });
  const list = document.querySelector('#catalogList');
  if (list) list.addEventListener('click', event => {
    const open = event.target.closest('[data-catalog-open]');
    if (open) { loadCatalogDetail(open.dataset.catalogOpen); return; }
    const favBtn = event.target.closest('[data-catalog-favorite]');
    if (favBtn) { catalogToggleFavorite(favBtn.dataset.catalogFavorite); return; }
    const select = event.target.closest('[data-catalog-select]');
    if (select) { catalogSelectBook(select.dataset.catalogSelect, select.dataset.title || ''); return; }
    const deselect = event.target.closest('[data-catalog-deselect]');
    if (deselect) { catalogDeselectBook(deselect.dataset.catalogDeselect, deselect.dataset.title || ''); return; }
    const del = event.target.closest('[data-catalog-delete]');
    if (del) catalogDeleteVideos(del.dataset.catalogDelete);
  });
  const detail = document.querySelector('#catalogDetail');
  if (detail) detail.addEventListener('click', event => {
    const notes = event.target.closest('[data-catalog-notes]');
    if (notes) { catalogOpenNotes(notes.dataset.catalogNotes); return; }
    const homework = event.target.closest('[data-catalog-homework]');
    if (homework) { catalogStartHomework(homework.dataset.catalogHomework); return; }
    const startLibrary = event.target.closest('[data-catalog-start-library]');
    if (startLibrary) { catalogStartLibrary(startLibrary.dataset.catalogStartLibrary); return; }
    const select = event.target.closest('[data-catalog-select]');
    if (select) { catalogSelectBook(select.dataset.catalogSelect, select.dataset.title || ''); return; }
    const deselect = event.target.closest('[data-catalog-deselect]');
    if (deselect) { catalogDeselectBook(deselect.dataset.catalogDeselect, deselect.dataset.title || ''); return; }
    const delEp = event.target.closest('[data-catalog-delete-episode]');
    if (delEp) { catalogDeleteVideos(delEp.dataset.catalogDeleteEpisode, [delEp.dataset.episodeId]); return; }
    const del = event.target.closest('[data-catalog-delete]');
    if (del) catalogDeleteVideos(del.dataset.catalogDelete);
  });
  const storageRefresh = document.querySelector('#storageRefreshButton');
  if (storageRefresh) storageRefresh.addEventListener('click', loadCatalogStorage);
  const residueBtn = document.querySelector('#storageCleanupResidueButton');
  if (residueBtn) residueBtn.addEventListener('click', catalogCleanupResidue);
  const completedBtn = document.querySelector('#storageCleanupCompletedButton');
  if (completedBtn) completedBtn.addEventListener('click', catalogDeleteCompletedSelected);
  const emptyBtn = document.querySelector('#storageEmptyTrashButton');
  if (emptyBtn) emptyBtn.addEventListener('click', catalogEmptyTrash);
  const trashList = document.querySelector('#storageTrashList');
  if (trashList) trashList.addEventListener('click', event => {
    const restore = event.target.closest('[data-catalog-restore]');
    if (restore) catalogRestoreTrash(restore.dataset.catalogRestore);
  });
  const ranking = document.querySelector('#storageRanking');
  if (ranking) ranking.addEventListener('click', event => {
    const open = event.target.closest('[data-catalog-open]');
    if (open) { loadCatalogDetail(open.dataset.catalogOpen); return; }
    const del = event.target.closest('[data-catalog-delete]');
    if (del) catalogDeleteVideos(del.dataset.catalogDelete);
  });
  loadCatalogState();
  loadCatalogStorage();
}
initCatalogPanel();
/* ==== 课程册一期 end ==== */

