// 论文计数刷新探针（E7 回归，release 074）。
// 真实 thesis.js + thesis_core.js，最小 DOM stub + 桩 /api/thesis/* 后端。
// 桩后端按真实后端口径算 stats：total = papers.length。
// 断言：添加后 #statTotal 立即 0->1（不离页、不调 refresh）；删除后立即 1->0。
// 用法：node test_thesis_stats_refresh.cjs <web_ui_probe 目录>
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const FE = process.argv[2] || path.join(__dirname, '..', 'web_ui_probe');
const coreJs = fs.readFileSync(path.join(FE, 'thesis_core.js'), 'utf8');
const thesisJs = fs.readFileSync(path.join(FE, 'thesis.js'), 'utf8');

// ---------- 最小 DOM stub ----------
function escapeHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function makeEl() {
  const listeners = {};
  const el = {
    _text: '', _html: '', _value: '', _checked: false,
    disabled: false, hidden: false, className: '', id: '',
    style: {}, dataset: {}, parentNode: null, nextSibling: null,
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    removeEventListener() {},
    click() { (listeners.click || []).slice().forEach((fn) => fn.call(el, { target: el, preventDefault() {} })); },
    setAttribute() {}, getAttribute() { return null; }, removeAttribute() {},
    appendChild(c) { c.parentNode = el; return c; },
    insertBefore(c) { c.parentNode = el; return c; },
    remove() {},
    focus() {}, scrollIntoView() {},
    querySelector(s) { return documentStub.querySelector(s); },
    querySelectorAll() { return []; },
    closest() { return null; },
  };
  Object.defineProperty(el, 'textContent', {
    get() { return el._text; },
    set(v) { el._text = String(v == null ? '' : v); },
  });
  Object.defineProperty(el, 'innerHTML', {
    get() { return el._html !== '' ? el._html : escapeHtml(el._text); },
    set(v) { el._html = String(v == null ? '' : v); },
  });
  Object.defineProperty(el, 'value', {
    get() { return el._value; },
    set(v) { el._value = String(v == null ? '' : v); },
  });
  Object.defineProperty(el, 'checked', {
    get() { return el._checked; },
    set(v) { el._checked = !!v; },
  });
  return el;
}
const els = {};
const documentStub = {
  querySelector(sel) { if (!els[sel]) els[sel] = makeEl(); return els[sel]; },
  querySelectorAll() { return []; },
  createElement() { return makeEl(); },
};

// ---------- 桩后端（stats 口径与真实后端一致） ----------
let papers = [];
let seq = 0;
const DEFAULT_CONFIG = {
  rubric: [
    { key: 'topic', name: '选题', weight: 20, hint: '' },
    { key: 'structure', name: '结构', weight: 20, hint: '' },
    { key: 'argument', name: '论证', weight: 25, hint: '' },
    { key: 'citation', name: '引用规范', weight: 15, hint: '' },
    { key: 'language', name: '语言表达', weight: 20, hint: '' },
  ],
  chapters: ['摘要', '引言', '正文', '结论', '参考文献'],
  aiDeclarationRequired: true, passScore: 60,
};
function stats() { return { total: papers.length, chaptersDone: 0, passed: 0, dueSoon: 0 }; }
function makePaper(title) {
  seq += 1;
  return {
    id: 'p' + seq, title: title || '', course: '', deadline: '',
    chapters: { '摘要': false, '引言': false, '正文': false, '结论': false, '参考文献': false },
    scores: { topic: null, structure: null, argument: null, citation: null, language: null },
    aiDecl: { used: false, tool: '', ownWork: '' }, body: '', note: '',
    createdAt: new Date().toISOString(),
  };
}
const fetchCalls = [];
async function stubFetch(url, options) {
  const action = String(url).split('/api/thesis/')[1] || '';
  const body = options && options.body ? JSON.parse(options.body) : {};
  fetchCalls.push(action);
  let result = {};
  if (action === 'list') {
    result = { papers: papers.slice(), config: DEFAULT_CONFIG, stats: stats() };
  } else if (action === 'add') {
    const p = makePaper(body.title);
    papers.push(p);
    result = { papers: papers.slice(), paper: p };
  } else if (action === 'delete') {
    papers = papers.filter((p) => p.id !== body.id);
    result = { papers: papers.slice() };
  } else if (action === 'update') {
    const p = papers.find((x) => x.id === body.id);
    if (p) Object.assign(p, body.changes || {});
    result = { papers: papers.slice() };
  } else if (action === 'analyses') {
    result = { items: [] };
  }
  return { ok: true, status: 200, json: async () => ({ ok: true, result }) };
}

// ---------- 沙箱 ----------
const sandbox = {
  console,
  setTimeout, clearTimeout,
  URLSearchParams, AbortController,
  fetch: stubFetch,
  location: { search: '' },
  navigator: {},
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  document: documentStub,
};
sandbox.window = sandbox;
sandbox.alert = () => {};
sandbox.confirm = () => true;
vm.createContext(sandbox);
vm.runInContext(coreJs, sandbox);
vm.runInContext(thesisJs, sandbox);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const statTotal = () => documentStub.querySelector('#statTotal').textContent;
const listCalls = () => fetchCalls.filter((a) => a === 'list').length;

let failures = 0;
function check(name, ok, extra) {
  console.log((ok ? 'PASS' : 'FAIL') + ': ' + name + (extra !== undefined ? ' | ' + extra : ''));
  if (!ok) failures += 1;
}

(async () => {
  await sleep(300); // 初始化 refresh() 走完
  check('init: statTotal is 0', statTotal() === '0', 'got=' + statTotal());
  check('init: list called once', listCalls() === 1, 'list=' + listCalls());

  documentStub.querySelector('#thesisNewTitle').value = '探针论文';
  documentStub.querySelector('#thesisAddBtn').click();
  await sleep(500);
  check('add: statTotal becomes 1 immediately', statTotal() === '1', 'got=' + statTotal());
  check('add: stats re-fetched via list', listCalls() >= 2, 'list=' + listCalls());

  const addOk = statTotal() === '1';
  documentStub.querySelector('#thesisDeleteBtn').click();
  await sleep(500);
  check('delete: statTotal back to 0 immediately', addOk && statTotal() === '0', 'got=' + statTotal() + (addOk ? '' : ' (add did not bump, vacuous)'));
  check('delete: stats re-fetched via list', listCalls() >= 3, 'list=' + listCalls());

  console.log(JSON.stringify({ passed: failures === 0, failures, listCalls: listCalls() }));
  process.exit(failures ? 1 : 0);
})();
