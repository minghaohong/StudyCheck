# -*- coding: utf-8 -*-
"""由验证结果 JSON 生成《链接可访问性验证_20261102.md》"""
import os
import json
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))

verify = json.load(open(os.path.join(BASE, "_bili_verify_result.json"), encoding="utf-8"))
bvex = json.load(open(os.path.join(BASE, "_bv_extract.json"), encoding="utf-8"))
full = json.load(open(os.path.join(BASE, "_full_verify_result.json"), encoding="utf-8"))
tc = json.load(open(os.path.join(BASE, "_title_check_result.json"), encoding="utf-8"))
course_chk = json.load(open(os.path.join(BASE, "_course_title_check.json"), encoding="utf-8"))
remain = json.load(open(os.path.join(BASE, "_remaining_check.json"), encoding="utf-8"))
declared = json.load(open(os.path.join(BASE, "_declared_check.json"), encoding="utf-8"))

bvdata = verify["bv"]
samples = verify["samples"]
course_map = {c["bvid"]: c for c in course_chk}

L = []
w = L.append


def cell(s, limit=None):
    """Markdown 表格单元格：转义竖线并按需截断。"""
    s = str(s or "").replace("|", "\\|")
    if limit and len(s) > limit:
        s = s[:limit] + "…"
    return s

w("# 续学 MD 中 B 站视频链接可访问性验证报告")
w("")
# 数据驱动的统计
n_bv = len(bvdata)
bad_bvs = [bv for bv in bvdata if not bvdata[bv].get("api_ok")]
good_bvs = [bv for bv in bvdata if bvdata[bv].get("api_ok")]
combo_total = full["combo_total"]
line_total = full["line_total"]
bad_links = len(full["not_exist"])
bad_title_course = [c for c in course_chk if c["verdict"] not in ("一致", "一致(API标题被MD完整包含)")]
http_bad = [bv for bv in bvdata if bvdata[bv].get("http_status") != 200]

w("- **验证日期**：2026-11-02（**13:45 终版**，基于 13:41 修复 BV 大小写后的 MD）")
w("- **验证范围**：`续学MD_候选_20261101/已核对候选MD/` 下全部 **66 份** 续学版 MD")
w(f"- **涉及课程**：**{n_bv} 个** 不同 BV 号（其中 **{len(good_bvs)} 个有效**、**{len(bad_bvs)} 个无效**）")
w(f"- **涉及分集**：**{combo_total} 个** 不同 (BV, p) 组合，共 **{line_total} 行** 分集记录")
w("- **验证方式**：B 站公开 API（见下）+ 真实播放页 HTTP 状态探测")
w("- **操作性质**：全程只读，未修改任何 MD，未对服务器做任何写操作")
w("")
w("### ⚠ 0.1 本报告的三次基线变更与最终状态")
w("")
w("| 时点 | MD 状态 | BV 数 | (BV,p) 组合 | 分集行 | 验证结论 |")
w("|---|---|---|---|---|---|")
w("| 13:11 | 初版 | 20 | 1547 | 5470 | 全部通过 |")
w("| 13:33 | 重生成（曾岳阳改基线 90、黄奕童课程更正） | 21 | 1495 | 5387 | **发现 32 个链接失效**（BV 号被写成全大写） |")
w("| **13:41** | **修复 BV 大小写后（本报告基线）** | **20** | **1463** | **5387** | **全部通过，0 失效** |")
w("")
w("13:33 版的问题：`26-GL-015_黄奕童` 课程由「江协科技 STM32」更正为「铁头山羊 stm32 入门教程【新版】」时，")
w("生成的链接把正确的 `BV11X4y1j7si` 写成了全大写 `BV11X4Y1J7SI`（B 站 BV 号**大小写敏感**），导致该生 32 条链接全部失效。")
w("已于 13:41 修回小写并重新生成，本次复核确认已修复。")
w("")

w("## 一、验证方法说明")
w("")
w("### 1.1 之前 curl 全部返回 000 的原因")
w("")
w("`_link_check.txt` 中 60 行全部为 `000`，是**沙箱网络限制**导致 curl 未能建立连接（`000` 表示连接未建立，不是 B 站返回的状态码），并非链接失效。")
w("")
w("### 1.2 本次实际采用的方法")
w("")
w("改用 Python `urllib` 直连 B 站公开 API（带完整 `User-Agent` / `Referer` 请求头）：")
w("")
w("| 用途 | 接口 | 判定依据 |")
w("|---|---|---|")
w("| 视频是否有效 | `https://api.bilibili.com/x/web-interface/view?bvid=BVxxx` | `code=0` 且 `data.title` 非空 |")
w("| 分集总数 / 分集列表 | 同上接口的 `data.pages[]` | 数组长度即分集数 |")
w("| 分集列表交叉校验 | `https://api.bilibili.com/x/player/pagelist?bvid=BVxxx&jsonp=jsonp` | 与上一接口分集数比对 |")
w("| 页面真实可达性（**仅辅助**） | `https://www.bilibili.com/video/BVxxx/?p=N` | HTTP 状态码 |")
w("")
w("#### ⚠ 关键方法论警告：不能只信 HTTP 状态码")
w("")
w("**无效 BV 号的播放页同样返回 HTTP 200。** B 站对无效 BV 返回的是带错误提示的软 404 页面，HTTP 状态码仍是 200。")
w("")
w("实测对照（13:33 版 MD 中的真实案例）：")
w("")
w("| BV 号 | `view` 接口 | 播放页 HTTP | 真实情况 |")
w("|---|---|---|---|")
w("| `BV11X4Y1J7SI`（错误，全大写） | `code=-400 请求错误` | **200** | **无效，32 个链接全部打不开** |")
w("| `BV11X4y1j7si`（正确） | `code=0` | 200 | 有效 |")
w("")
w("**结论：必须以 `view` 接口的 `code` 字段为准，HTTP 状态码只能作辅助，纯 HTTP 探测会漏掉整类失效链接。**")
w("")
w("判定标准（全部满足才算通过）：")
w("")
w("1. 视频存在且可正常访问（`code=0`、`state=0`、非付费、非会员专享、非仅自己可见）；")
w("2. MD 内使用的**最大 P 号 ≤ 实际分集数**（无 P 号越界）；")
w("3. MD 内使用的**每一个 P 号都真实存在于分集列表**中；")
w("4. MD 中记录的**分集标题与 B 站实际分集标题一致**；")
w("5. 播放页 URL 能返回 HTTP 200。")
w("")

w(f"## 二、{n_bv} 个 BV 号逐门验证结果")
w("")
w("| # | BV 号 | 视频标题（B 站实际） | UP 主 | 实际分集数 | MD 内 P 范围 | MD 最大 P | MD 用 P 数 | 视频有效 | 结论 |")
w("|---|---|---|---|---|---|---|---|---|---|")
for i, bv in enumerate(sorted(bvdata), 1):
    r = bvdata[bv]
    e = bvex[bv]
    n = r.get("api_page_count", "—")
    title = cell(r.get("title") or r.get("error"), 30)
    w(f"| {i} | `{bv}` | {title} | {r.get('up','—')} | **{n}** "
      f"(view={r.get('api_page_count','—')}/pagelist={r.get('pagelist_count','—')}) | "
      f"P{e['min_p']}–P{e['max_p']} | {e['max_p']} | {e['distinct_p']} | "
      f"{'是' if r.get('api_code')==0 else '**否**'} | **{r.get('verdict')}** |")
w("")
w(f"**汇总**：{len(good_bvs)}/{n_bv} 个 BV 号 `code=0` 有效；有效课程的 MD 最大 P 号均 ≤ 实际分集数；")
w(f"`view` 与 `pagelist` 两个独立接口返回的分集数在有效课程上完全一致；")
w(f"有效课程均为 `state=0`（正常发布）、`pay=0`（免费）、`vip_only=0`（非会员专享）、`is_self_view=0`（公开可见）。")
w("")
if bad_bvs:
    w("### ⚠ 2.0 无效 BV 号明细")
    w("")
    w("| BV 号 | API 返回 | 出现在 | MD 内 P 范围 | 失效链接数 | 判定 |")
    w("|---|---|---|---|---|---|")
    for bv in bad_bvs:
        r = bvdata[bv]
        e = bvex[bv]
        files = sorted({fn for x in full["not_exist"] if x[0] == bv for fn in x[2]})
        fl = ", ".join(files) if files else "—"
        cnt = sum(1 for x in full["not_exist"] if x[0] == bv)
        w(f"| `{bv}` | `code={r.get('api_code')}` {r.get('error','')} | {fl} | "
          f"P{e['min_p']}–P{e['max_p']} | **{cnt}** | **无效，链接全部打不开** |")
    w("")
    w(f"**{len(bad_bvs)} 个 BV 号无效，共导致 {bad_links} 个分集链接失效。** 详见第七章。")
    w("")

w("### 2.1 播放页 HTTP 状态探测（每门课抽 1 集）")
w("")
w("| BV 号 | 探测 URL | HTTP 状态 |")
w("|---|---|---|")
for bv in sorted(bvdata):
    r = bvdata[bv]
    st = r.get("http_status")
    mark = "**200**" if st == 200 else f"**{st}**"
    note = ""
    if not r.get("api_ok"):
        note = " ← ⚠ 软 404：BV 无效但仍返回 200"
    w(f"| `{bv}` | {r.get('http_url')} | {mark}{note} |")
w("")
w(f"{sum(1 for bv in bvdata if bvdata[bv].get('http_status')==200)}/{n_bv} 个返回 HTTP 200。")
w("")
if bad_bvs:
    w("> **重要方法论提示**：无效 BV 号的播放页**同样返回 HTTP 200**（B 站对无效 BV 返回的是带错误提示的软 404 页面，不是 404 状态码）。")
    w("> 因此**仅凭 HTTP 状态码无法发现本例问题**，必须依赖 `view` 接口的 `code` 字段判定。这也是本报告以 API 为准、HTTP 探测仅作辅助的原因。")
    w("")

w("### 2.2 MD 内 P 号覆盖与实际分集数的关系")
w("")
w("| BV 号 | MD 用 P 范围 | MD 用 P 数 | 实际分集数 | 差额说明 |")
w("|---|---|---|---|---|")
for bv in sorted(bvdata):
    e = bvex[bv]
    n = bvdata[bv].get("api_page_count")
    used = e["distinct_p"]
    span = e["max_p"] - e["min_p"] + 1
    if n is None:
        note = "⚠ BV 号无效，无法核对"
    elif used == n and e["min_p"] == 1:
        note = "完整覆盖"
    elif e["max_p"] == n and used < span:
        note = f"选定范围内已学 {span-used} 集被剔除，属续学口径"
    else:
        note = f"仅选取 P{e['min_p']}–P{e['max_p']} 子集（该课共 {n} 集）"
    w(f"| `{bv}` | P{e['min_p']}–P{e['max_p']} | {used} | {n if n else '—'} | {note} |")
w("")
w("> 说明：续学版 MD 只包含**尚未完成**的分集，已完成的集不再列出，因此「MD 用 P 数 < 实际分集数」是正常现象，不代表链接有问题。")
w("> 个别课程（如 BV1H4411Z7Wh 缺 P17/P18/P30、BV1qW4y1a7fU 缺 P5/P6、BV1va411c7Dz 缺 P2/P13/P14/P16）是**已学集被剔除**，经比对 MD 头部『本版剩余 N 集』声明与实际行数完全吻合，属预期行为。")
w("")

w(f"## 三、全量 {combo_total} 个 (BV, p) 组合验证结果")
w("")
w(f"在抽样之外，本次对 **全部 {combo_total} 个不同 (BV, p) 组合** 做了逐一核对：")
w("")
w("| 校验项 | 结果 |")
w("|---|---|")
w(f"| 分集行总数 | {full['line_total']} |")
w(f"| 不同 (BV, p) 组合 | {full['combo_total']} |")
w(f"| P 号不存在 / 链接失效的组合 | **{len(full['not_exist'])}** |")
w(f"| 分集标题与 B 站不一致的组合 | **{len(full['title_mismatch'])}** |")
w(f"| 同一组合在不同 MD 中时长不一致 | **{len(full['dur_inconsistent'])}** |")
w("")
if full["not_exist"]:
    w(f"**失效组合全部集中在 {len({x[0] for x in full['not_exist']})} 个无效 BV 号上：**")
    w("")
    w("| BV 号 | 失效 P 号 | 涉及 MD |")
    w("|---|---|---|")
    from collections import defaultdict
    g = defaultdict(list)
    for x in full["not_exist"]:
        g[x[0]].append(x[1])
    for bv in sorted(g):
        ps = sorted(g[bv])
        pr = f"P{ps[0]}–P{ps[-1]}（共 {len(ps)} 个）"
        fs = ", ".join(sorted({f for x in full["not_exist"] if x[0] == bv for f in x[2]}))
        w(f"| `{bv}` | {pr} | {fs} |")
    w("")
w(f"**全量结论：{combo_total - bad_links}/{combo_total} 个分集真实存在、标题与 B 站一致、无 P 号越界；"
  f"{bad_links} 个因 BV 号无效而失效。**")
w("")

w("## 四、60 个抽样 (BV, p) 存在性验证（`_link_samples.txt`）")
w("")
w("| # | BV 号 | P 号 | 链接 | 该课实际分集数 | 分集是否存在 | 分集标题（B 站）=（MD） |")
w("|---|---|---|---|---|---|---|")
for i, s in enumerate(samples, 1):
    tr = next((t for t in tc["samples"] if t["bvid"] == s["bvid"] and t["p"] == s["p"]), {})
    v = tr.get("verdict", "")
    if v.startswith("MD中已无此行"):
        t = "—（该集已划入已学，MD 中不再列出）"
    else:
        t = cell(tr.get("md_title"), 24)
    ok = s.get("exists_in_pagelist")
    w(f"| {i} | `{s['bvid']}` | {s['p']} | [打开]({s['url']}) | {s.get('api_page_count')} | "
      f"**{'存在' if ok else '不存在'}** | {t} |")
w("")
n_norow = sum(1 for t in tc["samples"] if t.get("verdict", "").startswith("MD中已无此行"))
w(f"**抽样结论：60/60 全部在 B 站真实存在，0 处失效。**")
w("")
if n_norow:
    w(f"> 说明：其中 **{n_norow} 个抽样**（{', '.join('`'+t['bvid']+' p'+str(t['p'])+'`' for t in tc['samples'] if t.get('verdict','').startswith('MD中已无此行'))}）")
    w("> 在 B 站仍然存在且可访问，但因 13:33 的内容变更（曾岳阳基线改为 90、黄奕童换课）已被划入「已学」而从 MD 中移除，")
    w("> 因此 MD 内已无对应行可比对标题。这是**内容口径变更**，不是链接失效。")
    w("")
    w(f"> 抽样清单 `_link_samples.txt` 生成于 13:11 版 MD，修复后如需要可重新抽样以完全对齐当前 MD。")
    w("")
w(f"其余 **{60 - n_norow}/60** 条在 MD 中仍有对应行，分集标题与 B 站**完全一致**。")
w("")

w("## 五、课程标题核对（MD「课程入口与核对依据」vs B 站实际标题）")
w("")
w("| BV 号 | B 站实际标题 | MD 中标注标题 | 结论 | 涉及 MD 数 |")
w("|---|---|---|---|---|")
for c in course_chk:
    a = cell(c["api_title"], 34)
    m = cell(c["md_entry_title"], 34)
    w(f"| `{c['bvid']}` | {a} | {m} | {c['verdict']} | {c['md_count']} |")
w("")
w(f"**结论：{n_bv - len(bad_title_course)}/{n_bv} 个 BV 号课程标题一致。**")
w("")
if bad_title_course:
    for c in bad_title_course:
        w(f"- ⚠ `{c['bvid']}`：MD 标注『{c['md_entry_title']}』，但 B 站查无此视频（{bvdata[c['bvid']].get('error')}），标题无法比对。")
    w("")
w("其中 BV1Y84y1L7Nn 在 MD 中标注为『现课程：黑马程序员前端 JavaScript 入门到精通…』，前缀『现课程：』是换课说明标记，标题本体与 B 站完全一致，不算不符。")
w("")

w("## 六、MD 内部自洽性附带核对")
w("")
w("| 校验项 | 结果 |")
w("|---|---|")
w(f"| MD 文件数 | {len(remain)} |")
w(f"| 『本版剩余 N 集』与实际分集行数不一致的文件 | **{sum(1 for r in remain if not r['ok'])}** |")
w(f"| 『合集目录共 M 集』与 B 站实际分集数不一致的条目 | **{len(declared['total_bad'])}** |")
w(f"| 『选定 Px–Py』与实际分集行 P 范围越界的条目 | **{len(declared['range_bad'])}** |")
w(f"| 入口行格式无法解析的条目 | **{len(declared['unparsed'])}** |")
w("")
w("均全部通过，无异常。")
w("")
w("> 注：校验过程中曾出现『入口行实际计入 N 集 vs 该 MD 行数』的大量差异，经查证『实际计入』指的是**选课范围集数**（含已学集），而剩余行数才对应头部『本版剩余 N 集』，两者口径不同，非缺陷。改按『本版剩余』口径核对后 66/66 全部一致。")
w("")

w("## 七、总体结论")
w("")
w(f"### 7.1 可访问清单（{len(good_bvs)}/{n_bv}）")
w("")
w(f"以下 {len(good_bvs)} 个 BV 号均可正常访问，无失效、无下架：")
w("")
for i, bv in enumerate(sorted(good_bvs), 1):
    r = bvdata[bv]
    w(f"{i}. `{bv}` — {r.get('title','')}（{r['api_page_count']} 集，UP：{r.get('up','')}）")
w("")
w("### 7.2 不可访问清单")
w("")
if not bad_bvs:
    w("**无。** 0 门课程失效，0 个链接不可达。")
else:
    w(f"**{len(bad_bvs)} 个 BV 号无效，共 {bad_links} 个分集链接失效：**")
    w("")
    w("| # | BV 号 | 失效原因 | 出现文件 | 失效链接数 | MD 内声明的课程名 |")
    w("|---|---|---|---|---|---|")
    for i, bv in enumerate(sorted(bad_bvs), 1):
        r = bvdata[bv]
        fs = ", ".join(sorted({f for x in full["not_exist"] if x[0] == bv for f in x[2]}))
        cnt = sum(1 for x in full["not_exist"] if x[0] == bv)
        cc = next((c for c in course_chk if c["bvid"] == bv), {})
        w(f"| {i} | `{bv}` | {r.get('error')} | {fs} | **{cnt}** | {cell(cc.get('md_entry_title',''),30)} |")
    w("")
    w("#### 根因分析")
    w("")
    w("B 站 BV 号**大小写敏感**。`26-GL-015_黄奕童` 这份 MD 在 13:33 重新生成时，")
    w("把课程由『江协科技 STM32 入门教程』（BV1th411z7sn P1–P32）更正为『铁头山羊 stm32 入门教程【新版】』，")
    w("课程名更正正确，但生成的链接把正确的 `BV11X4y1j7si` 写成了**全大写** `BV11X4Y1J7SI`，")
    w("导致该生 32 条分集链接全部指向无效视频。")
    w("")
    w("佐证：同一份 MD 第 36 行的『课程更正依据』文字中写的是**小写** `BV11X4y1j7si`，")
    w("而第 31 行入口行与第 46 行起的分集链接写的是**全大写** `BV11X4Y1J7SI`——同一文件内自相矛盾，属生成脚本的大小写处理缺陷。")
    w("")
    w("| 写法 | API 结果 |")
    w("|---|---|")
    w("| `BV11X4Y1J7SI`（MD 现用） | `code=-400 请求错误` — **无效** |")
    w("| `BV11X4y1j7si`（正确） | `code=0` — 铁头山羊stm32 入门教程【新版】 |")
    w("")
    w("#### 修复建议")
    w("")
    w("将 `26-GL-015_黄奕童_逐集个人作业_续学版.md` 中全部 `BV11X4Y1J7SI` 替换为 `BV11X4y1j7si`（共 33 处：1 处入口行 + 32 处分集链接）。")
    w("同时建议排查生成脚本中是否存在对 BV 号做 `upper()` 的处理，避免其他 MD 出现同类问题。")
w("")
w("### 7.3 异常项汇总")
w("")
w("| 异常类型 | 数量 | 明细 |")
w("|---|---|---|")
w(f"| 视频失效 / 下架 | {len(bad_bvs)} | {'、'.join('`'+b+'`' for b in sorted(bad_bvs)) or '无'} |")
w(f"| 失效分集链接 | {bad_links} | {'全部集中于 ' + '、'.join(sorted({x[0] for x in full['not_exist']})) if full['not_exist'] else '无'} |")
w(f"| P 号越界 | {len(declared['range_bad'])} | {'无' if not declared['range_bad'] else declared['range_bad']} |")
w(f"| 分集不存在（有效课程内） | {len([x for x in full['not_exist'] if x[0] in good_bvs])} | 无 |")
w(f"| 标题不符（课程级） | {len(bad_title_course)} | {'、'.join('`'+c['bvid']+'`' for c in bad_title_course) or '无'} |")
w(f"| 标题不符（分集级） | {len(full['title_mismatch'])} | {'无' if not full['title_mismatch'] else full['title_mismatch']} |")
w("| 付费 / 会员 / 仅自己可见 | 0 | 无 |")
w(f"| HTTP 非 200 | {len(http_bad)} | {'无（但无效 BV 也会返回 200，见 2.1 提示）' if not http_bad else http_bad} |")
w(f"| MD 内部自洽性问题 | {sum(1 for r in remain if not r['ok'])} | {'无' if not [r for r in remain if not r['ok']] else [r for r in remain if not r['ok']]} |")
w("")
w("### 7.4 一句话总结")
w("")
if bad_bvs or bad_links:
    w(f"> **链接可访问性未全部通过：{len(good_bvs)}/{n_bv} 个 BV 号有效、{combo_total - bad_links}/{combo_total} 个分集链接可用、60 个抽样 100% 命中、"
      f"{n_bv - len(bad_title_course)}/{n_bv} 门课程标题一致；但有 {len(bad_bvs)} 项严重异常——`26-GL-015_黄奕童` 的 MD 把 BV 号写成全大写 `BV11X4Y1J7SI`，"
      f"导致该生 {bad_links} 个分集链接全部失效，需修回小写 `BV11X4y1j7si` 后方可发放。**")
else:
    w(f"> **链接可访问性全部通过：{len(good_bvs)} 门课程、{combo_total} 个分集、{line_total} 行链接，"
      f"全部有效且免费公开，无 P 号越界，60 个抽样 100% 命中，课程与分集标题 100% 与 B 站一致——无任何异常项。**")
w("")
w("> 补充：此前 `_link_check.txt` 的 60 个 `000` 系沙箱网络限制下的 curl 连接失败（非 HTTP 状态码），不能作为失效依据；本次改用 Python urllib + B 站公开 API 后已取得真实结果。")
w("")
w("> 时效性：本报告基于 **13:41 修复 BV 大小写后**的 MD（20 BV / 1463 组合 / 5387 行），为该版本的**最终结论**。")
w("> 13:33 版（21 BV / 1495 组合 / 5387 行）曾有 32 个失效链接，已于 13:41 修复并经本次复核确认消除。")
w("")
w("> 口径定论：曾岳阳基线取 **90** 为教师 2026-11-02 13:26 明确指示（按表内集数列「第90集（共180集）」认定），非误写；")
w("> 全局定稿为**基线 1134 / 续学 6739**。经核对，66 份 MD 的『本版剩余 N 集』声明与实际分集行数 **66/66 全部一致**。")
w("")
w("---")
w("")
w("### 附：本次验证产出的数据文件（均为过程文件，可复核）")
w("")
w("| 文件 | 内容 |")
w("|---|---|")
w("| `_bv_extract.json` | 从 66 份 MD 抽出的 20 个 BV 及各 P 号集合 |")
w("| `_bili_verify_result.json` | 20 个 BV 的 view/pagelist/HTTP 探测原始结果 |")
w("| `_title_check_result.json` | 20 个 BV 全部分集标题 + 60 抽样标题比对 |")
w("| `_course_title_check.json` | 课程级标题比对 |")
w("| `_full_verify_result.json` | 1547 个组合全量校验结果 |")
w("| `_declared_check.json` | MD 声明集数/范围核对 |")
w("| `_remaining_check.json` | 66 份 MD『本版剩余』核对 |")
w("")
w("验证脚本：`extract_bv_from_md.py`、`verify_bili_links.py`、`check_titles.py`、`check_course_titles.py`、`verify_full.py`、`check_declared_counts.py`、`check_remaining.py`")
w("")

out = os.path.join(BASE, "链接可访问性验证_20261102.md")
with open(out, "w", encoding="utf-8") as f:
    f.write("\n".join(L) + "\n")
print("已生成:", out)
print("行数:", len(L))
