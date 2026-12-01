# -*- coding: utf-8 -*-
"""SC-05 设备重新激活入口 + SC-08 快照恢复入口 · 前端接线（2026-12-01）。
后端入口已由主控落盘（见 docs/evidence/SC-05/sc05-sc08-red-ui-entries-20261201.md），
本测试覆盖前端两处可见按钮：
  1. v06.js 可靠性中心：submission-center 返回 needs_reactivation 时挂
     「重新激活设备」横幅 + 内联表单，调 POST /api/v06/device/reactivate。
     Django 服务地址没有服务端定值，不编地址——表单里填一次，记在本地
     localStorage（studycheck.djangoBaseUrl），设置页共用同一个 key。
  2. app.js 提交身份面板：动态挂「从快照恢复」区，GET /api/v06/snapshots
     列快照，逐条「恢复」前走 showConfirm 确认，再调
     POST /api/v06/snapshots/restore；同一区里放 Django 服务地址输入框。
测试分三段（与 test_difficulty_selector.py 同款结构）：
  A. JS 源码断言；B. node --check 语法；C. node + 最小 DOM stub 跑真实代码。
"""
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAILED = []


def check(name, ok, extra=""):
    print(("  PASS " if ok else "  FAIL ") + name + ((" | " + str(extra)) if extra else ""))
    if not ok:
        FAILED.append(name)


NODE_SCRIPT = r"""
const fs = require('fs');
const v06Path = process.argv[2];
const appPath = process.argv[3];
const v06Js = fs.readFileSync(v06Path, 'utf8');
const appJs = fs.readFileSync(appPath, 'utf8');

const results = [];
function check(name, ok, extra) {
  results.push({name, ok: !!ok, extra: extra || ''});
  console.log((ok ? 'CHECK-PASS ' : 'CHECK-FAIL ') + name + (extra ? ' | ' + extra : ''));
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ---------- 最小 DOM stub（与 difficulty selector 同款 El，加 id 注册/查找） ----------
class El {
  constructor(tag, doc) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.dataset = {};
    this._attrs = {};
    this._listeners = {};
    this._text = '';
    this.title = '';
    this.type = '';
    this.value = '';
    this.placeholder = '';
    this.autocomplete = '';
    this.disabled = false;
    this.hidden = false;
    this.parentNode = null;
    this.style = {};
    this._doc = doc || null;
    this._id = '';
    const cls = new Set();
    this.classList = {
      add: c => cls.add(c),
      remove: c => cls.delete(c),
      toggle: (c, force) => {
        if (force === undefined) { if (cls.has(c)) cls.delete(c); else cls.add(c); }
        else if (force) cls.add(c); else cls.delete(c);
      },
      contains: c => cls.has(c),
    };
    Object.defineProperty(this, 'className', {
      get: () => [...cls].join(' '),
      set: v => { cls.clear(); String(v || '').split(/\s+/).filter(Boolean).forEach(c => cls.add(c)); },
    });
    Object.defineProperty(this, 'textContent', {
      get: () => this._text,
      set: v => { this._text = String(v === undefined || v === null ? '' : v); },
    });
    Object.defineProperty(this, 'id', {
      get: () => this._id,
      set: v => { this._id = String(v || ''); if (this._doc && this._id) this._doc._register(this); },
    });
  }
  appendChild(child) { this.children.push(child); child.parentNode = this; return child; }
  insertBefore(child, ref) {
    const i = ref ? this.children.indexOf(ref) : -1;
    if (i >= 0) this.children.splice(i, 0, child); else this.children.push(child);
    child.parentNode = this; return child;
  }
  replaceChildren(...kids) { this.children = []; kids.forEach(k => this.appendChild(k)); }
  setAttribute(k, v) { this._attrs[k] = String(v); }
  getAttribute(k) { return this._attrs[k]; }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  removeEventListener(type, fn) {
    const arr = this._listeners[type] || [];
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }
  dispatch(type) { (this._listeners[type] || []).slice().forEach(fn => fn({target: this})); }
  click() { this.dispatch('click'); }
  closest(sel) {
    let n = this;
    while (n) {
      if (sel.startsWith('.') && n.classList && n.classList.contains(sel.slice(1))) return n;
      n = n.parentNode;
    }
    return null;
  }
  _walk(fn) {
    for (const ch of this.children) { fn(ch); ch._walk(fn); }
  }
  querySelector(sel) {
    const all = this.querySelectorAll(sel);
    return all.length ? all[0] : null;
  }
  querySelectorAll(sel) {
    const out = [];
    const mId = sel.match(/^#([\w-]+)$/);
    const mCls = sel.match(/^\.([\w-]+)$/);
    const mScope = sel.match(/^:scope\s*>\s*\.([\w-]+)$/);
    const test = el => {
      if (mId) return el.id === mId[1];
      if (mCls) return el.classList && el.classList.contains(mCls[1]);
      if (mScope) return el.parentNode === this && el.classList && el.classList.contains(mScope[1]);
      return false;
    };
    if (mScope) {
      for (const ch of this.children) if (test(ch)) out.push(ch);
      return out;
    }
    this._walk(el => { if (test(el)) out.push(el); });
    return out;
  }
}

function makeStore(initial) {
  const store = Object.assign({}, initial || {});
  return {
    _store: store,
    getItem: k => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: k => { delete store[k]; },
  };
}

function makeDocument() {
  const byId = {};
  const roots = [];
  const doc = {
    _byId: byId,
    _roots: roots,
    _register(el) { if (el.id) byId[el.id] = el; },
    readyState: 'loading',
    _listeners: {},
    addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); },
    createElement(tag) { return new El(tag, doc); },
    querySelector(sel) {
      const mId = sel.match(/^#([\w-]+)$/);
      if (mId) return byId[mId[1]] || null;
      for (const r of roots) {
        const found = r.querySelector(sel);
        if (found) return found;
      }
      return null;
    },
    querySelectorAll(sel) {
      let out = [];
      for (const r of roots) out = out.concat(r.querySelectorAll(sel));
      return out;
    },
  };
  return doc;
}

(async () => {
// ================= C1. v06.js：整文件 eval，renderQueue 驱动 =================
{
  const store = makeStore({'studycheck.djangoBaseUrl': 'https://django.example.test'});
  const doc = makeDocument();
  const panel = new El('article', doc);
  panel.className = 'panel v06-panel';
  const statsHost = new El('div', doc); statsHost.id = 'v06QueueStats';
  const listHost = new El('div', doc); listHost.id = 'v06QueueList';
  const noticeHost = new El('div', doc); noticeHost.id = 'v06Notice';
  panel.appendChild(statsHost); panel.appendChild(listHost);
  doc._roots.push(panel, noticeHost);
  const fetchLog = [];
  global.window = {
    location: {search: '?session=test'},
    StudyCheckCore: {grade: {queueModel: () => ({ok: true, stats: [], items: []})}},
    showToast: () => {},
  };
  global.document = doc;
  global.localStorage = store;
  global.fetch = async (url, opts) => {
    fetchLog.push({url: String(url), opts: opts || {}});
    if (String(url).includes('/api/v06/device/reactivate')) {
      return {ok: true, json: async () => ({ok: true, device_id: 'dev-1'})};
    }
    if (String(url).includes('/api/v06/submission-center')) {
      return {ok: true, json: async () => ({ok: true, needs_reactivation: false, items: []})};
    }
    return {ok: true, json: async () => ({ok: false})};
  };
  eval(v06Js);
  const v06 = global.window.StudyCheckV06;
  check('v06 exposes renderQueue', typeof v06.renderQueue === 'function');

  // 无失效：不挂横幅
  v06.renderQueue({ok: true, needs_reactivation: false, items: []});
  check('no reactivation box when not needed', !doc.querySelector('#v06ReactivateBox'));

  // 有失效：横幅出现，文案带条数
  v06.renderQueue({ok: true, needs_reactivation: true,
    reactivation: {count: 2, message: '设备令牌已失效，请重新激活设备。本地作业数据不会删除，也不会自动登录。', submission_ids: ['s1', 's2']},
    items: []});
  const box = doc.querySelector('#v06ReactivateBox');
  check('reactivation box appears when needed', !!box && box.hidden === false);
  const msg = doc.querySelector('#v06ReactivateMessage');
  check('banner message carries count', !!msg && msg.textContent.indexOf('2 条提交') >= 0, msg && msg.textContent);
  const toggle = doc.querySelector('#v06ReactivateBtn');
  check('reactivate toggle button exists', !!toggle && toggle.textContent === '重新激活设备');

  // 点开表单：地址从 localStorage 预填
  toggle.click();
  const form = doc.querySelector('#v06ReactivateForm');
  check('form shows after toggle', !!form && form.hidden === false);
  const baseInput = doc.querySelector('#v06ReactivateBaseUrl');
  check('base_url prefilled from localStorage', !!baseInput && baseInput.value === 'https://django.example.test', baseInput && baseInput.value);

  // 缺账号：不发请求，行内报错
  const before = fetchLog.length;
  doc.querySelector('#v06ReactivateSubmit').click();
  await sleep(30);
  check('missing username blocks submit (no fetch)', fetchLog.length === before, fetchLog.length - before);
  const statusEl = doc.querySelector('#v06ReactivateStatus');
  check('missing username shows inline error', !!statusEl && statusEl.textContent.indexOf('请填写账号') >= 0, statusEl && statusEl.textContent);

  // 填好提交：POST 体正确，成功后横幅消失
  doc.querySelector('#v06ReactivateUsername').value = 'hongminghao';
  doc.querySelector('#v06ReactivatePassword').value = 'pw-123';
  doc.querySelector('#v06ReactivateSubmit').click();
  await sleep(50);
  const call = fetchLog.find(c => c.url === '/api/v06/device/reactivate');
  check('reactivate POST called', !!call);
  let body = {};
  try { body = JSON.parse(call.opts.body); } catch (e) { /* ignore */ }
  check('POST body has base_url', body.base_url === 'https://django.example.test', body.base_url);
  check('POST body has username', body.username === 'hongminghao', body.username);
  check('POST body has password', body.password === 'pw-123');
  check('POST body has activation_code key', 'activation_code' in body);
  check('base_url saved to localStorage', store._store['studycheck.djangoBaseUrl'] === 'https://django.example.test');
  check('success status shown', !!statusEl && statusEl.textContent.indexOf('已重新激活') >= 0, statusEl && statusEl.textContent);
  check('banner hidden after queue reload', !!(box && box.hidden === true));

  // 缺地址：不发请求
  v06.renderQueue({ok: true, needs_reactivation: true, reactivation: {count: 1, message: 'x'}, items: []});
  doc.querySelector('#v06ReactivateBtn').click();
  doc.querySelector('#v06ReactivateBaseUrl').value = '';
  doc.querySelector('#v06ReactivateUsername').value = 'u1';
  doc.querySelector('#v06ReactivatePassword').value = 'p1';
  const before2 = fetchLog.length;
  doc.querySelector('#v06ReactivateSubmit').click();
  await sleep(30);
  check('missing base_url blocks submit (no fetch)', fetchLog.length === before2, fetchLog.length - before2);
  check('missing base_url shows inline error', !!statusEl && statusEl.textContent.indexOf('Django 服务地址') >= 0, statusEl && statusEl.textContent);
}

// ================= C2. app.js 快照块：只抽 SC-08 段 eval =================
{
  const start = appJs.indexOf('// ==== SC-08 snapshot restore begin ====');
  const end = appJs.indexOf('// ==== SC-08 snapshot restore end ====');
  if (start < 0 || end <= start) {
    check('SC-08 block markers found', false, start + '/' + end);
  } else {
    const code = appJs.slice(start, end);
    const store = makeStore({'studycheck.djangoBaseUrl': 'https://django.example.test'});
    const doc = makeDocument();
    const panel = new El('article', doc);
    panel.className = 'panel';
    const importBtn = new El('button', doc);
    importBtn.id = 'importCloudProgressButton';
    panel.appendChild(importBtn);
    doc._roots.push(panel);
    const apiLog = [];
    const toastLog = [];
    let localStateCalls = 0;
    let confirmCalls = 0;
    global.document = doc;
    global.window = {localStorage: store};
    global.localStorage = store;
    global.api = async (path, opts) => {
      apiLog.push({path, opts: opts || {}});
      if (path === '/api/v06/snapshots') {
        return {ok: true, items: [
          {name: 'user_data_snapshot_20261201-100000', created_at: '2026-12-01 10:00:00', file_count: 12},
          {name: 'user_data_snapshot_20261130-090000', created_at: '2026-11-30 09:00:00', file_count: 11},
        ]};
      }
      if (path === '/api/v06/snapshots/restore') {
        return {ok: true, result: {matched_snapshot: 'user_data_snapshot_20261201-100000', restored: 12, skipped: 0}};
      }
      throw new Error('unexpected api ' + path);
    };
    global.showConfirm = async () => { confirmCalls += 1; return true; };
    global.showToast = msg => { toastLog.push(msg); };
    global.loadLocalState = async () => { localStateCalls += 1; };
    eval(code);

    const section = doc.querySelector('#snapshotRestoreSection');
    check('snapshot section mounted in profile panel', !!section);
    const djangoInput = doc.querySelector('#djangoBaseUrlInput');
    check('django input prefilled from localStorage', !!djangoInput && djangoInput.value === 'https://django.example.test', djangoInput && djangoInput.value);
    djangoInput.value = 'https://django2.example.test';
    djangoInput.dispatch('change');
    check('django input change saves localStorage', store._store['studycheck.djangoBaseUrl'] === 'https://django2.example.test', store._store['studycheck.djangoBaseUrl']);

    const btn = doc.querySelector('#snapshotRestoreButton');
    check('snapshot restore button exists', !!btn && btn.textContent === '从快照恢复');
    btn.click();
    await sleep(30);
    check('snapshots list API called', apiLog.some(c => c.path === '/api/v06/snapshots'));
    const list = doc.querySelector('#snapshotRestoreList');
    check('2 snapshot rows rendered', !!list && list.children.length === 2, list && list.children.length);
    const statusEl = doc.querySelector('#snapshotRestoreStatus');
    check('list status carries count', !!statusEl && statusEl.textContent.indexOf('共 2 个快照') >= 0, statusEl && statusEl.textContent);

    // 点第一条的「恢复」：先确认，再 POST，最后刷新本地状态
    const firstRow = list.children[0];
    const restoreBtn = firstRow.querySelectorAll('.v06-action')[0];
    check('row restore button exists', !!restoreBtn && restoreBtn.textContent === '恢复');
    restoreBtn.click();
    await sleep(30);
    check('restore asks confirm first', confirmCalls === 1, confirmCalls);
    const restoreCall = apiLog.find(c => c.path === '/api/v06/snapshots/restore');
    check('restore POST called', !!restoreCall);
    let rbody = {};
    try { rbody = JSON.parse(restoreCall.opts.body); } catch (e) { /* ignore */ }
    check('restore POST body has snapshot name', rbody.name === 'user_data_snapshot_20261201-100000', rbody.name);
    check('restore status shows result', !!statusEl && statusEl.textContent.indexOf('恢复完成') >= 0 && statusEl.textContent.indexOf('12 个文件') >= 0, statusEl && statusEl.textContent);
    check('loadLocalState called after restore', localStateCalls === 1, localStateCalls);
  }
}

const failed = results.filter(r => !r.ok);
console.log('SUMMARY ' + (results.length - failed.length) + '/' + results.length + ' passed');
process.exit(failed.length ? 1 : 0);
})();
"""


def test_sc05_sc08_frontend_entries():
    print("=== A. v06.js source: reactivation entry ===")
    v06 = (ROOT / "web_ui_probe" / "v06.js").read_text(encoding="utf-8")
    check("v06 posts to /api/v06/device/reactivate", "'/api/v06/device/reactivate'" in v06)
    check("v06 reads needs_reactivation", "needs_reactivation" in v06)
    check("v06 renders reactivation banner", "renderReactivation(payload)" in v06)
    check("v06 reactivation box id", "v06ReactivateBox" in v06)
    check("v06 toggle button id", "v06ReactivateBtn" in v06)
    check("v06 form id", "v06ReactivateForm" in v06)
    check("v06 status id", "v06ReactivateStatus" in v06)
    check("v06 django base_url localStorage key", "studycheck.djangoBaseUrl" in v06)
    check("v06 POST body carries base_url/username/password/activation_code",
          all(k in v06 for k in ("base_url: baseUrl", "username: username", "password: password", "activation_code: code")))
    check("v06 exposes renderQueue for tests/debug", "renderQueue: renderQueue" in v06)
    check("v06 reactivation block markers", "SC-05 device reactivation begin" in v06 and "SC-05 device reactivation end" in v06)
    block = v06.split("SC-05 device reactivation begin")[1].split("SC-05 device reactivation end")[0]
    check("no alert() in reactivation block", "alert(" not in block)
    check("no hardcoded django origin in v06", "studycheck.example.com" not in v06.replace("https://studycheck.example.com", ""))

    print("=== A2. app.js source: snapshot restore entry ===")
    app = (ROOT / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    check("app.js lists snapshots", "'/api/v06/snapshots'" in app)
    check("app.js restores snapshot", "'/api/v06/snapshots/restore'" in app)
    check("app.js snapshot section id", "snapshotRestoreSection" in app)
    check("app.js snapshot button id", "snapshotRestoreButton" in app)
    check("app.js snapshot list id", "snapshotRestoreList" in app)
    check("app.js snapshot status id", "snapshotRestoreStatus" in app)
    check("app.js restore goes through showConfirm", "showConfirm('从快照恢复'" in app)
    check("app.js django input id", "djangoBaseUrlInput" in app)
    check("app.js shares django base_url key", "studycheck.djangoBaseUrl" in app)
    check("app.js snapshot block markers", "SC-08 snapshot restore begin" in app and "SC-08 snapshot restore end" in app)
    check("app.js mounts into profile panel", "closest('.panel')" in app)

    print("=== B. node --check ===")
    for name in ("web_ui_probe/v06.js", "web_ui_probe/app.js"):
        proc = subprocess.run(["node", "--check", str(ROOT / name)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        check("node --check " + name, proc.returncode == 0, (proc.stderr or "")[:200])

    print("=== C. Behaviour: node + minimal DOM stub runs real code ===")
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "sc05_sc08_entries_check.js"
        script.write_text(NODE_SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(script), str(ROOT / "web_ui_probe" / "v06.js"), str(ROOT / "web_ui_probe" / "app.js")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120,
        )
        print(proc.stdout.strip())
        if proc.stderr.strip():
            print("node stderr: " + proc.stderr.strip()[:800])
        check("node script exit 0", proc.returncode == 0, proc.returncode)
        check("no CHECK-FAIL lines", "CHECK-FAIL" not in proc.stdout)
        m = [line for line in proc.stdout.splitlines() if line.startswith("SUMMARY")]
        check("summary line present", bool(m), m[0] if m else "")

    if FAILED:
        raise AssertionError("failed checks: " + "; ".join(FAILED))
    print("ALL SC-05/SC-08 FRONTEND ENTRY CHECKS PASSED")
