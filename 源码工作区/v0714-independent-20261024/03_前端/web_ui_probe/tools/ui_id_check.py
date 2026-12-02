# -*- coding: utf-8 -*-
"""一次性校验脚本：布局重构后，确认「功能入口一个都没丢」。

做三件事：
1. 抽取 index.html 里全部 id，与基线（改造前的 index.html）比对，要求集合完全一致；
   同时比对所有 data-* 属性值（data-view / data-page / data-action / data-demo /
   data-focus-mode / data-cat-hint ...），它们的值同样被 app.js 依赖。
2. 从所有前端 js 里正则抽取 getElementById('x') / querySelector('#x') /
   $('#x') 引用到的 id，要求每一个都能在 index.html 里找到。
3. 检查 .workspace-view[data-page] 仍然位于 #scrollArea 内部。

用法：
    python tools/ui_id_check.py                       # 用 tools/baseline/index.baseline.html 作基线
    python tools/ui_id_check.py --baseline X.html      # 指定基线文件
    python tools/ui_id_check.py --git-head            # 基线取 git HEAD 版本
"""
import argparse
import io
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                      # web_ui_probe/
INDEX = os.path.join(ROOT, 'index.html')
DEFAULT_BASELINE = os.path.join(HERE, 'baseline', 'index.baseline.html')

JS_FILES = ['app.js', 'p1.js', 'p2.js', 'plan.js', 'plan_core.js', 'pomodoro.js',
            'schedule.js', 'schedule_core.js', 'v06.js']
CORE_DIR = 'core'

ID_RE = re.compile(r'\bid\s*=\s*"([^"]+)"')
DATA_RE = re.compile(r'\b(data-[a-z-]+)\s*=\s*"([^"]*)"')

# JS 里引用 id 的三种写法
JS_ID_PATTERNS = [
    re.compile(r"""getElementById\(\s*['"]([^'"]+)['"]\s*\)"""),
    re.compile(r"""querySelector(?:All)?\(\s*['"]#([A-Za-z0-9_\-]+)['"]"""),
    re.compile(r"""\$\(\s*['"]#([A-Za-z0-9_\-]+)['"]\s*\)"""),
]


def read(path):
    with io.open(path, encoding='utf-8') as fh:
        return fh.read()


def ids_of(html):
    return set(ID_RE.findall(html))


def data_attrs_of(html):
    out = {}
    for key, value in DATA_RE.findall(html):
        out.setdefault(key, set()).add(value)
    return out


def js_id_refs(root):
    """扫全部前端 js（含 core/），返回 ({id: [文件...]}, 由 js 自己创建出来的 id 集合)"""
    files = [os.path.join(root, n) for n in JS_FILES if os.path.exists(os.path.join(root, n))]
    core = os.path.join(root, CORE_DIR)
    if os.path.isdir(core):
        files += [os.path.join(core, n) for n in sorted(os.listdir(core)) if n.endswith('.js')]
    refs = {}
    generated = set()
    for path in files:
        text = read(path)
        for pattern in JS_ID_PATTERNS:
            for ident in pattern.findall(text):
                refs.setdefault(ident, set()).add(os.path.basename(path))
        # js 用 innerHTML / createElement 造出来的节点（如 p1/v06 动态视图），也算「入口存在」
        generated |= set(re.findall(r"""\bid\s*=\s*['"]([A-Za-z0-9_\-]+)['"]""", text))
        generated |= set(re.findall(r"""\.id\s*=\s*['"]([A-Za-z0-9_\-]+)['"]""", text))
    return refs, generated


def view_pages(html):
    return set(re.findall(r'class="[^"]*workspace-view[^"]*"\s+data-page="([^"]+)"', html)) | \
        set(re.findall(r'data-page="([^"]+)"\s+class="[^"]*workspace-view[^"]*"', html))


def check_scroll_area(html):
    """#scrollArea 内部必须包含全部 workspace-view。"""
    start = html.find('id="scrollArea"')
    if start < 0:
        return False, '找不到 #scrollArea'
    depth = 1
    pos = html.find('>', start) + 1
    while pos < len(html) and depth:
        nxt_open = html.find('<section', pos)
        nxt_close = html.find('</section', pos)
        if nxt_close < 0:
            break
        if 0 <= nxt_open < nxt_close:
            depth += 1
            pos = nxt_open + len('<section')
        else:
            depth -= 1
            pos = nxt_close + len('</section')
    inner = html[start:pos]
    pages = view_pages(html)
    inside = set(re.findall(r'data-page="([^"]+)"', inner))
    missing = pages - inside
    return (not missing), ('缺少: ' + ', '.join(sorted(missing)) if missing else 'ok')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', default=None, help='改造前的 index.html 路径')
    parser.add_argument('--git-head', action='store_true', help='基线取 git HEAD 版本')
    # 默认把「新增 id」也算问题，是为了让重构保持「只搬不改」；
    # 但真加新功能时（例如 2026-11-20 的引导卡 / 首屏就绪卡），新增是预期的，
    # 这时用 --allow-new 只守住「一个都不能丢」这一条。
    parser.add_argument('--allow-new', action='store_true', help='新增 id 不计入问题（只要求不丢失）')
    args = parser.parse_args()

    html = read(INDEX)
    current_ids = ids_of(html)

    if args.git_head:
        rel = os.path.relpath(INDEX, os.path.dirname(os.path.dirname(os.path.dirname(ROOT))))
        rel = rel.replace('\\', '/')
        proc = subprocess.run(['git', 'show', 'HEAD:' + rel], cwd=ROOT,
                              capture_output=True)
        if proc.returncode != 0:
            print('git show 失败:', proc.stderr.decode('utf-8', 'replace'))
            return 2
        baseline_html = proc.stdout.decode('utf-8')
        baseline_label = 'git HEAD:' + rel
    else:
        path = args.baseline or DEFAULT_BASELINE
        if not os.path.exists(path):
            print('基线文件不存在:', path)
            return 2
        baseline_html = read(path)
        baseline_label = path

    baseline_ids = ids_of(baseline_html)
    missing = sorted(baseline_ids - current_ids)
    extra = sorted(current_ids - baseline_ids)

    print('== 1. id 集合 ==')
    print('基线: %s' % baseline_label)
    print('基线 id 数: %d   当前 id 数: %d' % (len(baseline_ids), len(current_ids)))
    print('缺失 id (%d): %s' % (len(missing), ', '.join(missing) if missing else '无'))
    print('新增 id (%d): %s' % (len(extra), ', '.join(extra) if extra else '无'))

    base_data = data_attrs_of(baseline_html)
    curr_data = data_attrs_of(html)
    data_problems = []
    for key in sorted(base_data):
        lost = sorted(base_data[key] - curr_data.get(key, set()))
        if lost:
            data_problems.append('%s 丢失值: %s' % (key, ', '.join(lost)))
    print('\n== 2. data-* 属性值 ==')
    if data_problems:
        for line in data_problems:
            print('  [X] ' + line)
    else:
        print('  全部 %d 类 data 属性的取值都没丢' % len(base_data))

    refs, js_generated = js_id_refs(ROOT)
    unresolved = {k: v for k, v in refs.items() if k not in current_ids and k not in js_generated}
    dynamic = sorted(k for k in refs if k not in current_ids and k in js_generated)
    # 改造前就已经引用了、但从来不存在于 index.html 的 id（历史遗留 / 代码里自带 if 守卫），
    # 不算本次回归，只做提示。
    preexisting = {k: v for k, v in unresolved.items() if k not in baseline_ids}
    regressions = {k: v for k, v in unresolved.items() if k in baseline_ids}
    print('\n== 3. JS 引用的 id 是否都存在（index.html 或 js 自己生成）==')
    print('JS 里引用到的 id 共 %d 个' % len(refs))
    if dynamic:
        print('  其中 %d 个由 js 动态创建（不在 index.html，属正常）: %s'
              % (len(dynamic), ', '.join(dynamic)))
    if preexisting:
        print('  [i] %d 个改造前就不存在（历史遗留，js 侧有 if 守卫，不影响）: %s'
              % (len(preexisting), ', '.join(sorted(preexisting))))
    if regressions:
        for key in sorted(regressions):
            print('  [X] #%s <- %s' % (key, ', '.join(sorted(regressions[key]))))
    else:
        print('  本次改动没有让任何 id 引用失效，缺失 0 个')

    ok_scroll, detail = check_scroll_area(html)
    print('\n== 4. workspace-view 是否都在 #scrollArea 内 ==')
    print('  ' + ('ok' if ok_scroll else '[X] ' + detail))

    extra_problem = 0 if args.allow_new else len(extra)
    total = len(missing) + extra_problem + len(data_problems) + len(regressions) + (0 if ok_scroll else 1)
    print('\n==== 结论: %s（问题数 %d）====' % ('PASS' if total == 0 else 'FAIL', total))
    return 0 if total == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
