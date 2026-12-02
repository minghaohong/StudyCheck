# -*- coding: utf-8 -*-
"""SC-24 interactive difficulty selector (PDF strict SC-24-5).
Tests the A/B/C selector added to app.js + styles.css:
  A. JS source: selector exists, writes data-difficulty, calls renderDifficultyBadge,
     localStorage persistence, window.setDifficultyLevel exposed.
  B. CSS: .difficulty-selector / .difficulty-option styles exist.
  C. Behaviour (node + minimal DOM stub): runs the real difficulty block
     extracted from app.js; click B/C updates data-difficulty, badge, desc,
     localStorage and pressed states; invalid level rejected; reload restores.
"""
import json
import subprocess
import sys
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
const path = require('path');
const appJs = fs.readFileSync(process.argv[2], 'utf8');
const start = appJs.indexOf('const DIFFICULTY_LEVELS');
if (start < 0) { console.error('DIFFICULTY_LEVELS not found'); process.exit(2); }
const code0 = appJs.slice(start);
// Browser parity: a top-level function declaration in a classic script is a
// window property from the start, so expose it right after the initial call,
// before initDifficultySelector() runs (it calls window.renderDifficultyBadge()).
const code = code0.replace('renderDifficultyBadge();', 'renderDifficultyBadge();\nwindow.renderDifficultyBadge = renderDifficultyBadge;');

class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.dataset = {};
    this._attrs = {};
    this._listeners = {};
    this.textContent = '';
    this.title = '';
    this.type = '';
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
  }
  appendChild(child) { this.children.push(child); child.parentNode = this; return child; }
  setAttribute(k, v) { this._attrs[k] = String(v); }
  getAttribute(k) { return this._attrs[k]; }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  click() { (this._listeners.click || []).forEach(fn => fn()); }
  querySelector(sel) {
    const m = sel.match(/^\s*(?::scope\s*>\s*)?\.([\w-]+)\s*$/);
    if (!m) return null;
    for (const ch of this.children) {
      if (ch.classList && ch.classList.contains(m[1])) return ch;
    }
    return null;
  }
}

function makeEnv(savedLevel) {
  const store = {};
  if (savedLevel) store['studycheck.difficultyLevel'] = savedLevel;
  const localStorage = {
    getItem: k => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: k => { delete store[k]; },
  };
  const host = new El('div');
  host.dataset.difficulty = 'A';
  const document = {
    querySelector: sel => (sel === '#difficultyBadgeHost' ? host : null),
    querySelectorAll: sel => {
      if (sel === '[data-difficulty]') return [host];
      if (sel === '.difficulty-selector [data-level]') {
        const out = [];
        const walk = el => {
          for (const ch of el.children) {
            if (ch.dataset && ch.dataset.level !== undefined) out.push(ch);
            walk(ch);
          }
        };
        for (const ch of host.children) {
          if (ch.classList && ch.classList.contains('difficulty-selector')) walk(ch);
        }
        return out;
      }
      return [];
    },
    createElement: tag => new El(tag),
  };
  const window = {};
  global.document = document;
  global.localStorage = localStorage;
  global.window = window;
  return { host, store, window, document };
}

const results = [];
function check(name, ok, extra) {
  results.push({ name, ok: !!ok, extra: extra || '' });
  console.log((ok ? 'CHECK-PASS ' : 'CHECK-FAIL ') + name + (extra ? ' | ' + extra : ''));
}

// --- run 1: fresh load, no saved level ---
let env = makeEnv(null);
eval(code);
const host = env.host;
const badge = () => host.querySelector(':scope > .difficulty-badge');
const desc = () => host.querySelector(':scope > .difficulty-desc');
const buttons = () => env.document.querySelectorAll('.difficulty-selector [data-level]');
check('initial level A', host.dataset.difficulty === 'A', host.dataset.difficulty);
check('initial badge A', badge() && badge().textContent === 'A 档', badge() && badge().textContent);
check('initial desc A', desc() && desc().textContent.indexOf('基础巩固') >= 0, desc() && desc().textContent);
check('3 selector buttons', buttons().length === 3, buttons().length);
check('A button pressed initially', buttons()[0].getAttribute('aria-pressed') === 'true');
check('B button not pressed initially', buttons()[1].getAttribute('aria-pressed') === 'false');

// click B
buttons()[1].click();
check('click B writes data-difficulty=B', host.dataset.difficulty === 'B', host.dataset.difficulty);
check('badge updates to B', badge().textContent === 'B 档', badge().textContent);
check('desc updates to B', desc().textContent.indexOf('进阶提升') >= 0, desc().textContent);
check('localStorage saved B', env.store['studycheck.difficultyLevel'] === 'B', env.store['studycheck.difficultyLevel']);
check('B button pressed after click', buttons()[1].getAttribute('aria-pressed') === 'true');
check('A button released after click', buttons()[0].getAttribute('aria-pressed') === 'false');
check('B button is-active', buttons()[1].classList.contains('is-active'));

// click C
buttons()[2].click();
check('click C writes data-difficulty=C', host.dataset.difficulty === 'C', host.dataset.difficulty);
check('badge updates to C', badge().textContent === 'C 档', badge().textContent);
check('desc updates to C', desc().textContent.indexOf('挑战冲刺') >= 0, desc().textContent);
check('localStorage saved C', env.store['studycheck.difficultyLevel'] === 'C', env.store['studycheck.difficultyLevel']);

// invalid + lowercase via exposed API
check('setDifficultyLevel(X) returns false', env.window.setDifficultyLevel('X') === false);
check('invalid level keeps C', host.dataset.difficulty === 'C', host.dataset.difficulty);
check('setDifficultyLevel(b) lowercase works', env.window.setDifficultyLevel('b') === true);
check('lowercase b normalizes to B', host.dataset.difficulty === 'B', host.dataset.difficulty);

// --- run 2: reload restores saved level ---
env = makeEnv('C');
eval(code);
check('reload restores saved C', env.host.dataset.difficulty === 'C', env.host.dataset.difficulty);
check('reload badge C', env.host.querySelector(':scope > .difficulty-badge').textContent === 'C 档');
check('reload C button pressed', env.document.querySelectorAll('.difficulty-selector [data-level]')[2].getAttribute('aria-pressed') === 'true');

const failed = results.filter(r => !r.ok);
console.log('SUMMARY ' + (results.length - failed.length) + '/' + results.length + ' passed');
process.exit(failed.length ? 1 : 0);
"""


def test_difficulty_selector():
    print("=== A. JS source: selector writes data-difficulty + rerenders ===")
    js = (ROOT / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    check("selector group .difficulty-selector", "difficulty-selector" in js)
    check("option buttons .difficulty-option", "difficulty-option" in js)
    check("writes host.dataset.difficulty", "host.dataset.difficulty = v" in js)
    check("calls window.renderDifficultyBadge()", "window.renderDifficultyBadge()" in js)
    check("localStorage persistence key", "studycheck.difficultyLevel" in js)
    check("reads saved level on init", "readSavedDifficulty()" in js)
    check("exposes window.setDifficultyLevel", "window.setDifficultyLevel = setDifficultyLevel" in js)
    check("three levels A/B/C in DIFFICULTY_LEVELS", all("  %s: {" % lv in js for lv in "ABC"))
    check("selector built once guard", "':scope > .difficulty-selector'" in js)
    check("aria-pressed synced", "aria-pressed" in js)

    print("=== B. CSS: selector styles ===")
    css = (ROOT / "web_ui_probe" / "styles.css").read_text(encoding="utf-8")
    check("CSS .difficulty-selector rule", ".difficulty-selector{display:flex" in css)
    check("CSS .difficulty-option rule", ".difficulty-option{" in css)
    check("CSS .difficulty-option.is-active rule", ".difficulty-option.is-active{" in css)
    check("CSS uses existing --accent var", "var(--accent)" in css.split(".difficulty-selector")[1][:600])

    print("=== C. Behaviour: node + minimal DOM stub runs real code ===")
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "difficulty_selector_check.js"
        script.write_text(NODE_SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(script), str(ROOT / "web_ui_probe" / "app.js")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60,
        )
        print(proc.stdout.strip())
        if proc.stderr.strip():
            print("node stderr: " + proc.stderr.strip()[:500])
        check("node script exit 0", proc.returncode == 0, proc.returncode)
        check("no CHECK-FAIL lines", "CHECK-FAIL" not in proc.stdout)
        m = [l for l in proc.stdout.splitlines() if l.startswith("SUMMARY")]
        check("summary line present", bool(m), m[0] if m else "")

    if FAILED:
        raise AssertionError("failed checks: " + "; ".join(FAILED))
    print("ALL DIFFICULTY SELECTOR CHECKS PASSED")
