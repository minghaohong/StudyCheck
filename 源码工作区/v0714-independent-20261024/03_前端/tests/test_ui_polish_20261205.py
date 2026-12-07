# -*- coding: utf-8 -*-
"""UI polish 20261205 (as kept by UI revert 20261206): toast tiers, unlock-cache refresh, datetime format, kept layout rules.

Follows the test_sc05_sc08_frontend_entries.py structure:
  A. JS/CSS/HTML source assertions; B. node --check syntax;
  C. node runs the real showToast/formatDateTime code with a stub toast.
"""
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "web_ui_probe"
FAILED = []


def check(name, ok, extra=""):
    print(("  PASS " if ok else "  FAIL ") + name + ((" | " + str(extra)) if extra else ""))
    if not ok:
        FAILED.append(name)


NODE_SCRIPT = r"""
const fs = require('fs');
const appPath = process.argv[2];
const src = fs.readFileSync(appPath, 'utf8');
const results = [];
function check(name, ok, extra) {
  results.push({name, ok: !!ok, extra: extra || ''});
  console.log((ok ? 'CHECK-PASS ' : 'CHECK-FAIL ') + name + (extra ? ' | ' + extra : ''));
}
function extract(fromMarker, fnMarker) {
  const start = src.indexOf(fromMarker);
  if (start < 0) return null;
  const fnStart = src.indexOf(fnMarker, start);
  let depth = 0;
  let i = src.indexOf('{', fnStart);
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') { depth--; if (depth === 0) return src.slice(start, i + 1); }
  }
  return null;
}
const cls = new Set();
const textNode = { textContent: '' };
const closeBtn = { hidden: true, listeners: {}, addEventListener(ev, fn) { this.listeners[ev] = fn; } };
const toast = {
  textContent: '',
  classList: {
    add: c => cls.add(c),
    remove: c => cls.delete(c),
    toggle: (c, f) => { if (f) cls.add(c); else cls.delete(c); },
    contains: c => cls.has(c),
  },
  querySelector: sel => (sel === '.toast-text' ? textNode : (sel === '.toast-close' ? closeBtn : null)),
};
let capturedDelay = null;
global.setTimeout = (fn, ms) => { capturedDelay = ms; return 1; };
global.clearTimeout = () => {};
const toastCode = extract('const TOAST_DEFAULT_MS', 'function showToast');
if (!toastCode) { console.log('CHECK-FAIL toast code extract'); process.exit(1); }
eval(toastCode);
closeBtn.addEventListener('click', hideToast);
showToast('普通提示');
check('default toast lasts 5000ms', capturedDelay === 5000, 'got ' + capturedDelay);
check('normal toast hides close button', closeBtn.hidden === true);
check('normal toast text set', textNode.textContent === '普通提示');
check('normal toast has no important class', !cls.has('toast-important'));
showToast('重要提示', 'important');
check('important toast lasts 8000ms', capturedDelay === 8000, 'got ' + capturedDelay);
check('important toast shows close button', closeBtn.hidden === false);
check('important toast has class', cls.has('toast-important'));
cls.add('show');
closeBtn.listeners.click();
check('close button hides toast', !cls.has('show'));
showToast('明确 9000 保持', 9000);
check('explicit 9000 kept', capturedDelay === 9000, 'got ' + capturedDelay);
showToast('旧 2200 被抬到 5000', 2200);
check('short duration clamped to 5000', capturedDelay === 5000, 'got ' + capturedDelay);
const fmtCode = extract('function formatDateTime', 'function formatDateTime');
if (!fmtCode) { console.log('CHECK-FAIL formatDateTime extract'); process.exit(1); }
eval(fmtCode);
const formatted = formatDateTime('2026-12-05T18:50:39');  // no offset: parsed as local time in any TZ (CI is UTC; +08:00 input renders 10:50 there and fails 'keeps time')
check('catalog datetime has no ISO T', !formatted.includes('T'), formatted);
check('catalog datetime keeps time', formatted.includes('18:50'), formatted);
check('catalog datetime empty is dash', formatDateTime('') === '—');
check('catalog datetime invalid passes through', formatDateTime('garbage') === 'garbage');
if (results.some(r => !r.ok)) process.exit(1);
console.log('SUMMARY toast+datetime behaviour OK');
"""


def test_ui_polish_20261205():
    app = (PROBE / "app.js").read_text(encoding="utf-8")
    html = (PROBE / "index.html").read_text(encoding="utf-8")
    css = (PROBE / "styles.css").read_text(encoding="utf-8")

    print("=== A1. toast tiers ===")
    check("toast default 5000", "TOAST_DEFAULT_MS = 5000" in app)
    check("toast important 8000", "TOAST_IMPORTANT_MS = 8000" in app)
    check("toast important tier exists", "durationMs === 'important'" in app)
    check("toast short durations clamped", "Math.max(durationMs, TOAST_DEFAULT_MS)" in app)
    check("toast no 2200 default left", "|| 2200" not in app)
    check("toast close button wired", "toastCloseButton.addEventListener('click', hideToast)" in app)
    check("toast markup has text span", 'class="toast-text"' in html)
    check("toast markup has close button", 'class="toast-close"' in html)
    check("toast close css", ".toast-close" in css and ".toast.toast-important .toast-close" in css)
    check("failure toasts use important tier",
          "showToast(error.message, 'important')" in app
          and "showToast((error && error.message) ||" in app
          and ", 'important');" in app)
    check("MD import toasts untouched by this round",
          "`, 8000);" in app and "12000);" in app
          and "详细原因与处理建议已显示在页面状态栏" in app)

    print("=== A2. unlock cache refresh ===")
    check("invalidate helper exists", "function invalidateLibraryUnlocks" in app)
    check("library refresh clears cache",
          "async function loadLibraryState() {\n  invalidateLibraryUnlocks();" in app)
    check("detail modal refetches unlocks",
          "invalidateLibraryUnlocks(id);\n    const unlocks = await loadLibraryUnlocks(id);" in app)
    check("cache still used within one render", "if (libraryUnlocksCache[id]) return libraryUnlocksCache[id];" in app)

    print("=== A3. datetime + kept layout (visual redesign reverted 20261206) ===")
    check("formatDateTime helper exists", "function formatDateTime" in app)
    check("catalog last_accessed formatted", "formatDateTime(entry.last_accessed_at)" in app)
    check("no raw last_accessed_at render left", "escapeHtml(entry.last_accessed_at" not in app)
    check("styles kept-layout block", "UI 回滚 20261206" in css)
    check("surface override reverted", "--surface:rgba(255,255,255,.94)" not in css)
    check("muted override reverted", "--muted:#5f525a" not in css)
    check("polish readability block gone", "统一可读性兜底" not in css)
    check("library filters grid", ".library-filters{display:grid" in css)
    check("modal radio rows inline", "#infoDialog .library-days label" in css)

    print("=== A4. thesis redo reverted (old 819d6c9 presentation restored) ===")
    check("thesis redo block gone", "UI 打磨 20261205" not in (PROBE / "thesis.css").read_text(encoding="utf-8"))
    check("thesis intro class gone", 'class="thesis-intro"' not in html)
    check("thesis add form class gone", 'class="thesis-add-form"' not in html)
    check("thesis add form inline style restored", 'style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;margin-bottom:10px;"' in html)

    print("=== B. node --check ===")
    for name in ("web_ui_probe/app.js", "web_ui_probe/thesis.js"):
        proc = subprocess.run(["node", "--check", str(ROOT / name)],
                              stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        check("node --check " + name, proc.returncode == 0, (proc.stderr or "")[:200])

    print("=== C. Behaviour: node runs real showToast/formatDateTime ===")
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "ui_polish_check.js"
        script.write_text(NODE_SCRIPT, encoding="utf-8")
        proc = subprocess.run(["node", str(script), str(PROBE / "app.js")],
                              stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        print(proc.stdout.strip())
        if proc.stderr.strip():
            print("node stderr: " + proc.stderr.strip()[:800])
        check("node script exit 0", proc.returncode == 0, proc.returncode)
        check("no CHECK-FAIL lines", "CHECK-FAIL" not in proc.stdout)
        m = [line for line in proc.stdout.splitlines() if line.startswith("SUMMARY")]
        check("summary line present", bool(m), m[0] if m else "")

    if FAILED:
        raise AssertionError("failed checks: " + "; ".join(FAILED))
    print("ALL UI POLISH 20261205 CHECKS PASSED")
