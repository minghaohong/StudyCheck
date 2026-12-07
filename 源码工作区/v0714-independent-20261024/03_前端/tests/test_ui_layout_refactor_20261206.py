# -*- coding: utf-8 -*-
"""Home-page layout refactor 20261206: notes filter, book covers, storage
cards, section rhythm, panel-head hierarchy. Layout + styles only.

Follows the test_ui_polish_20261205.py structure:
  A. HTML/CSS/JS source assertions; B. node --check syntax;
  C. node runs the real catalogBookCoverMeta/catalogBookCover code with
     stubs and checks the markup keeps every field, button and data hook.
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
function escapeHtml(v) {
  return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function formatDateTime(value) {
  if (!value) return '—';
  return '2026/12/06 00:23';
}
function catalogStatusLabel(status) {
  return status === 'completed' ? '已完成' : '进行中';
}
const metaCode = extract('function catalogBookCoverMeta', 'function catalogBookCoverMeta');
if (!metaCode) { console.log('CHECK-FAIL meta code extract'); process.exit(1); }
eval(metaCode);
const coverCode = extract('function catalogBookCover(entry)', 'function catalogBookCover');
if (!coverCode) { console.log('CHECK-FAIL cover code extract'); process.exit(1); }
eval(coverCode);
const full = {course_key: 'cpp-qt', title: 'C++Qt开发工程师实战课程', teacher: '张老师', school: '测试学校', episode_count: 124, estimated_hours: 20.5, difficulty: 'B', progress_percent: 0, downloaded_count: 0, total_videos: 124, downloaded_text: '0 B', status: 'in_progress', last_accessed_at: '2026-12-06T00:23:00+08:00', selected: true, claim_id: 'C1', library_item_id: 'L1', favorite: true};
const meta = catalogBookCoverMeta(full);
check('meta has two fixed lines', (meta.match(/book-meta-line/g) || []).length === 2, meta);
check('meta keeps teacher', meta.includes('张老师'), meta);
check('meta keeps school', meta.includes('测试学校'), meta);
check('meta keeps episode count', meta.includes('124 集'), meta);
check('meta keeps hours', meta.includes('约 20.5 小时'), meta);
check('meta keeps difficulty', meta.includes('难度 B'), meta);
check('meta is not the old one-line join', !meta.includes('张老师 · 测试学校 · 124 集 · 约 20.5 小时 · 难度 B'), meta);
const minimal = {course_key: 'k2', title: '闯关测试课', episode_count: 3, difficulty: 'B', progress_percent: 50, downloaded_count: 1, total_videos: 3, status: 'completed', selected: false, library_item_id: 'L2'};
const metaMin = catalogBookCoverMeta(minimal);
check('minimal meta has no undefined', !metaMin.includes('undefined'), metaMin);
check('minimal meta keeps episodes + difficulty', metaMin.includes('3 集') && metaMin.includes('难度 B'), metaMin);
const html = catalogBookCover(full);
check('cover keeps selected class', html.includes('book-cover book-selected'), html.slice(0, 80));
check('cover keeps 在学 ribbon', html.includes('book-ribbon') && html.includes('在学'), html);
check('cover progress row has two spans', /book-progress"><span>进度 0%<\/span><span>已下载 0\/124 集<\/span>/.test(html), html);
check('cover size is its own line', html.includes('book-size">已占 0 B'), html);
check('cover keeps status badge', html.includes('badge">进行中'), html);
check('cover last-accessed is minute-level', html.includes('上次学习：<span>2026/12/06 00:23</span>'), html);
check('cover last-accessed has no seconds', !/上次学习.*:\d\d:\d\d/.test(html), html);
check('cover keeps open button', html.includes('data-catalog-open="cpp-qt"'), html);
check('cover keeps deselect button', html.includes('data-catalog-deselect="C1"'), html);
check('cover keeps favorite button', html.includes('data-catalog-favorite="cpp-qt"') && html.includes('★ 已收藏'), html);
const html2 = catalogBookCover(minimal);
check('unselected cover has no ribbon', !html2.includes('book-ribbon'), html2);
check('unselected cover keeps select button', html2.includes('data-catalog-select="L2"') && html2.includes('选这门课'), html2);
check('unselected cover keeps empty star', html2.includes('☆ 收藏'), html2);
if (results.some(r => !r.ok)) process.exit(1);
console.log('SUMMARY cover meta+markup behaviour OK');
"""


def test_ui_layout_refactor_20261206():
    app = (PROBE / "app.js").read_text(encoding="utf-8")
    html = (PROBE / "index.html").read_text(encoding="utf-8")
    css = (PROBE / "styles.css").read_text(encoding="utf-8")

    # A1. notesPanel article is closed before storagePanel (was unclosed:
    # catalog, storage and everything below nested inside notesPanel).
    # Rework 20261206 moved catalogPanel up into .library-catalog-row, so
    # the invariant is now notesPanel-closed-before-storagePanel.
    np = html.find('id="notesPanel"')
    sp = html.find('id="storagePanel"')
    check("notesPanel opens before storagePanel", 0 < np < sp)
    seg = html[np:sp]
    check("notesPanel closed exactly once before storagePanel",
          seg.count("</article>") == 1 and seg.count("<article") == 1)
    check("article tags balanced in file",
          len(re.findall(r"<article[\s>]", html)) == html.count("</article>"))
    check("div tags balanced in file",
          len(re.findall(r"<div[\s>]", html)) == html.count("</div>"))

    # A1b. Rework2 20261207: import + online claim (library) + bookshelf
    # (catalog) share the home page's second section (the import area):
    # a slim import strip on top, then the library+catalog two-column row.
    # The strip button reuses the delegated data-empty-action="import"
    # handler (app.js document-level click -> #taskFileInput.click()),
    # zero JS change. Replaces the round-1 row-only grouping.
    ht_i = html.find('class="home-top"')
    grp_i = html.find('class="course-entry-group"')
    strip_i = html.find('id="importEntryPanel"')
    row_i = html.find('class="library-catalog-row"')
    lib_i = html.find('id="libraryPanel"')
    cat_i = html.find('id="catalogPanel"')
    foc_i = html.find('id="focusStudioTitle"')
    smt_i = html.find('class="panel smart-task-center"')
    dl_i = html.find('id="deadlineCalendarPanel"')
    check("course-entry group exists once",
          html.count('class="course-entry-group"') == 1)
    check("import strip exists once",
          html.count('id="importEntryPanel"') == 1)
    check("group order: home-top < group < strip < row < library < catalog < focus < task center < deadline",
          0 < ht_i < grp_i < strip_i < row_i < lib_i < cat_i < foc_i < smt_i < dl_i)
    check("library-catalog row exists once",
          html.count('class="library-catalog-row"') == 1)
    grp_seg = html[grp_i:html.find('<article class="panel focus-studio"')]
    check("group holds strip + exactly the two panels",
          grp_seg.count("<article") == 3 and grp_seg.count("</article>") == 3)
    check("import strip button reuses delegated import action",
          'data-empty-action="import">选择学习任务</button>' in grp_seg)
    check("import strip title reuses hero wording",
          '<h2>导入老师发布的学习任务</h2>' in grp_seg
          and '<h2 id="courseTitle">导入老师发布的学习任务</h2>' in html)
    check("bookshelf + library shelf still inside catalog panel",
          'id="myShelf"' in grp_seg and 'id="libraryShelf"' in grp_seg)
    check("catalog filters + detail still inside catalog panel",
          'id="catalogFilters"' in grp_seg and 'id="catalogDetail"' in grp_seg)
    check("no second library-catalog row anywhere",
          html.count('class="library-catalog-row"') == 1)
    check("old round-1 comment gone",
          "UI 回滚重做 20261206" not in html)

    # A2. Eyebrows reverted (UI revert 20261206): catalog + storage heads go
    # back to the 819d6c9 state, no eyebrow lines. (PAPER / LEARNING FLOW
    # eyebrows pre-date both rounds and stay.)
    check("catalog head eyebrow reverted", "COURSE CATALOG" not in html)
    check("storage head eyebrow reverted", "<p class=\"eyebrow\">STORAGE</p>" not in html)

    # A3. Storage: 4 action cards in a grid; every old ID and button kept.
    check("storage grid exists", 'class="storage-grid"' in html)
    check("four storage cards", html.count('class="storage-card"') == 4)
    for node_id in ("storageCards", "storageRanking", "storageCompletedList",
                    "storageResidueText", "storageTrashList",
                    "storageCleanupCompletedButton", "storageCleanupResidueButton",
                    "storageEmptyTrashButton"):
        check("storage id kept once: " + node_id, html.count('id="%s"' % node_id) == 1)
    check("storage card text kept",
          "只列已完成状态的课" in html and "保留 7 天，到期由客户端启动时自动清理" in html)
    check("no bare h3 siblings left in storage panel",
          "<h3>按占用排行</h3>" not in html.split('class="storage-grid"')[0].split('id="storagePanel"')[1])

    # A4. CSS allocation rules.
    check("notes filter 1fr 1fr", "#notesFilters{grid-template-columns:1fr 1fr}" in css)
    check("catalog filter wraps in half column (rework 20261206)",
          "#catalogFilters{grid-template-columns:repeat(auto-fit,minmax(160px,1fr))}" in css)
    check("course-entry group is a 16px grid (rework2 20261207)",
          ".course-entry-group{display:grid;gap:16px}" in css)
    check("import strip is slim, head wraps (rework2 20261207)",
          ".import-entry{padding:16px 24px}" in css
          and ".import-entry .panel-head{flex-wrap:wrap" in css)
    check("storage stat cards explicit 4 cols",
          "#storagePanel .catalog-storage-cards{grid-template-columns:repeat(4,1fr)}" in css)
    check("storage grid 2 cols", ".storage-grid{display:grid;grid-template-columns:1fr 1fr" in css)
    check("storage card pins button at bottom",
          ".storage-card-actions{margin-top:auto" in css)
    check("shelf stretches covers", ".book-shelf{align-items:stretch}" in css)
    check("cover widened to 208px", ".book-cover{width:208px}" in css)
    check("title 2-line clamp",
          "-webkit-line-clamp:2" in css and ".book-face h3{min-height:2.7em" in css)
    check("selected title clears ribbon",
          ".book-cover.book-selected .book-face h3{padding-right:52px}" in css)
    check("meta lines are flex rows", ".book-meta-line{display:flex" in css)
    check("meta name truncates, fixed data does not",
          ".book-meta-name{overflow:hidden;text-overflow:ellipsis" in css
          and ".book-meta-line > span:last-child{flex:none}" in css)
    check("progress row does not wrap mid-field",
          ".book-progress{display:flex;justify-content:space-between" in css)
    check("last-accessed datetime does not split",
          ".book-last span{white-space:nowrap}" in css)
    check("size line keeps 12px muted",
          ".book-size{font-size:12px" in css)
    check("home sections share one 20px rhythm",
          '.workspace-view[data-page="home"] > * + *{margin-top:20px}' in css)
    check("stacked 38px bottom margins neutralised",
          '.workspace-view[data-page="home"] > .smart-task-center{margin-bottom:0}' in css
          and '.workspace-view[data-page="home"] > .workflow{margin-bottom:0}' in css)

    # A6. Rework 20261206: library+catalog share one row; deadline
    # calendar is compact. Sidebar study calendar untouched.
    check("library-catalog row is two equal columns",
          ".library-catalog-row{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)" in css)
    check("row panels align at top",
          ".library-catalog-row{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;align-items:start}" in css)
    check("row stacks on narrow screens",
          "@media (max-width:900px){.library-catalog-row{grid-template-columns:1fr}}" in css)
    check("row panel heads may wrap",
          ".library-catalog-row .panel-head{flex-wrap:wrap" in css)
    check("deadline calendar cells compact, not square",
          ".deadline-calendar-days .calendar-day,.deadline-calendar-days .blank{aspect-ratio:auto;height:56px}" in css)
    check("sidebar calendar base rule untouched (still square cells)",
          ".calendar-day,.calendar-days .blank{aspect-ratio:1" in css)
    check("deadline day count badge rule kept",
          ".deadline-calendar-days .deadline-cal-day b" in css)

    # A5. JS: new cover meta; detail page still uses the old one-line meta;
    # cover rows restructured; hooks and minute-level time kept.
    check("catalogBookCoverMeta exists", "function catalogBookCoverMeta(entry)" in app)
    check("cover uses the new meta", "catalogBookCoverMeta(entry) +" in app)
    # definition (1) + book-open detail page call (1); the shelf cover
    # no longer calls it (it uses catalogBookCoverMeta now).
    check("detail page still uses catalogEntryMeta",
          app.count("catalogEntryMeta(entry)") == 2)
    check("progress row split into two spans",
          "'<p class=\"book-progress\"><span>进度 ' + progress + '%</span><span>已下载 ' + downloaded + '</span></p>'" in app)
    check("size on its own line", "'<p class=\"book-size\">已占 '" in app)
    check("last-accessed keeps formatDateTime (minute-level)",
          "formatDateTime(entry.last_accessed_at)" in app)
    check("cover keeps all data hooks",
          "data-catalog-open" in app and "data-catalog-select" in app
          and "data-catalog-deselect" in app and "data-catalog-favorite" in app)

    # B. node --check syntax.
    proc = subprocess.run(["node", "--check", str(PROBE / "app.js")],
                          capture_output=True, text=True, encoding="utf-8")
    check("node --check app.js", proc.returncode == 0, proc.stderr.strip()[:300])

    # C. node behaviour: real cover code with stubs.
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(NODE_SCRIPT)
        script = f.name
    proc = subprocess.run(["node", script, str(PROBE / "app.js")],
                          capture_output=True, text=True, encoding="utf-8")
    print(proc.stdout.strip())
    if proc.stderr.strip():
        print("node stderr: " + proc.stderr.strip()[:800])
    check("node script exit 0", proc.returncode == 0, proc.returncode)
    check("no CHECK-FAIL lines", "CHECK-FAIL" not in proc.stdout)
    m = [line for line in proc.stdout.splitlines() if line.startswith("SUMMARY")]
    check("summary line present", bool(m), m[0] if m else "")

    if FAILED:
        raise AssertionError("failed checks: " + "; ".join(FAILED))
    print("ALL UI LAYOUT REFACTOR 20261206 CHECKS PASSED")
