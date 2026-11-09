"""把 V11 课程册改造成「自由安排版」：解除时间锁，全部视频合并为一个学习日。

背景（2026-10-25 用户口径）：
  同学课表不一样，这一周要解除时间锁 —— 自由灵活安排学习与提交时间，不设截止；
  单视频 20 分钟作答窗口保持不变（软件侧不用改）。

改什么（只改时间口径，不动题目/作业/评分）：
  1. 卡片上的「观看：1/周一 … 任务预计完成：第1周周一。」→「观看：自由安排 … 学习单元 01」
     —— 这句是软件解析学习日的真正依据（ARCHIVE_WEEKDAY_RE），改掉才能合并成单池。
  2. 24 个执行单标题「第1周周一：执行单」→「学习单元 01：执行单」。
  3. 总课表首列「1/周一」→「单元01」，表头与说明去掉「周日休息/周六不答辩」。
  4. 正文的冻结/时点表述 → 改为建议里程碑，明确不设截止。
  5. 顶部「周一至周五每天2小时、周六6小时」→ 自由安排、总量参考。
  6. 插入唯一学习日标记「Day 01 全部课程（自由安排）」，让 192 张卡归到同一天。

不改什么：
  题目、作业、验收点、评分量表、链接、分工、20 分钟作答窗口相关表述，全部原样保留。

用法：
  python build_v11_flex_md.py            # 生成并验证
"""

from __future__ import annotations

import collections
import pathlib
import re
import sys

SRC = pathlib.Path(
    r"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-10/"
    r"Codex课程完整实施手册_V11_4周64小时_2026-10-25_修订版(1).md"
)
OUT_DIR = pathlib.Path(r"C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/outputs")
OUT = OUT_DIR / "Codex课程完整实施手册_V11_自由安排版_20261025.md"

WD = "一二三四五六"


def unit_index(week: str, weekday: str) -> int:
    return (int(week) - 1) * 6 + WD.index(weekday) + 1


# ---- 1. 卡片观看标注（180 处，软件识别学习日的真正来源）----
# 两种形态都要处理：
#   单段  「观看：1/周一 00:00:00-00:00:41。任务预计完成：第1周周一。」
#   跨段  「观看：1/周一 00:00:00-00:02:05；1/周二 00:02:05-00:11:58。任务预计完成：第1周周三。」
WATCH_MARK_RE = re.compile(r"([1-4])\s*/\s*周([一二三四五六])\s+([0-9:\-]+)")
WATCH_DONE_RE = re.compile(r"任务预计完成[：:]\s*第([1-4])周周([一二三四五六])")


def rewrite_watch_line(line: str) -> tuple[str, bool]:
    if not line.startswith("观看：") or "任务预计完成" not in line:
        return line, False
    marks = WATCH_MARK_RE.findall(line)
    if not marks:
        return line, False
    spans = [span for _, _, span in marks]
    units = sorted({unit_index(week, weekday) for week, weekday, _ in marks})
    span_text = "；".join(spans)
    if len(units) > 1:
        unit_text = f"学习单元 {units[0]:02d}-{units[-1]:02d}（跨单元，顺序与时间可自由调整）"
    else:
        unit_text = f"学习单元 {units[0]:02d}（顺序与时间可自由调整）"
    return f"观看：自由安排 {span_text}。{unit_text}。", True


# ---- 2. 执行单标题（24 处）----
UNIT_HEAD_RE = re.compile(r"^第([1-4])周周([一二三四五六])：执行单$")


def unit_head_repl(m: re.Match[str]) -> str:
    return f"学习单元 {unit_index(m.group(1), m.group(2)):02d}：执行单"


# ---- 3. 总课表行首（24 处）----
ROSTER_ROW_RE = re.compile(r"^([1-4])/周([一二三四五六]) ")


def roster_row_repl(m: re.Match[str]) -> str:
    return f"单元{unit_index(m.group(1), m.group(2)):02d} "


# ---- 4. 精确文案替换（逐条，必须全部命中，否则中止）----
EXACT_REPLACEMENTS: list[tuple[str, str]] = [
    (
        "V11｜4周64小时｜26级大学/高职一年级｜题目按视频长度分档＋逐日排程可执行",
        "V11 自由安排版｜约64小时｜26级大学/高职一年级｜题目按视频长度分档＋学习单元自由安排",
    ),
    (
        "> 由 V10 核对后修订生成：题目按视频长度降档、逐日排程按档位分钟重算。保留原 PDF 页码骨架。",
        "> 由 V10 核对后修订生成：题目按视频长度降档、按档位分钟重算。保留原 PDF 页码骨架。\n"
        "> 本版（自由安排版）解除时间锁：不设定固定学习日与截止时间，全部视频合并为单池，\n"
        "> 学生按自己课表自由安排学习与提交；单视频 20 分钟作答窗口保持不变。",
    ),
    (
        "本册把课表、全部课源网址、逐视频题目与作业、分工、截止节点、评审标准、两次答辩和补交办法汇在一起。老师按天组织，学生按卡号提交，评委按证据评分。",
        "本册把学习单元、全部课源网址、逐视频题目与作业、分工、里程碑、评审标准、两次答辩和补交办法汇在一起。学生自由安排学习时间，按卡号提交，评委按证据评分。",
    ),
    (
        "学习时间 周一至周五每天2小时、周六6小时、周日休息；4周共64小时。",
        "学习时间 自由安排，不设固定时段、不设截止；建议总量约64小时，由学生按自己课表分配到各学习单元。",
    ),
    (
        "每周/总学习 16小时 / 64小时 周一至周五各2小时，周六6小时，周日0。",
        "参考节奏 / 总学习 约16小时 / 64小时 以上仅为参考进度，不强制按周或按天分配。",
    ),
    (
        "第1-2周总课表",
        "学习单元 01-12（建议顺序）",
    ),
    (
        "看片与实践均在当天小时数内。两次答辩另排；周日休息，周六不答辩。",
        "看片与实践时长为参考预算，不限定完成时间；两次答辩另行安排。",
    ),
    (
        "第3-4周总课表",
        "学习单元 13-24（建议顺序）",
    ),
    (
        "中期时点",
        "中期里程碑（建议节点，不设截止）",
    ),
    (
        "第2周周六冻结中期版本；第3周周一正常2小时学习之外另排中期答辩。PPT任务优先处理，保证有源文件和技能演示；其余已",
        "完成第 12 个学习单元附近建议封存中期版本，具体日期按个人进度自由安排，不设截止。中期答辩时段另行通知，不占用学习单元时间。PPT任务优先处理，保证有源文件和技能演示；其余已",
    ),
    (
        "期末时点",
        "期末里程碑（建议节点，不设截止）",
    ),
    (
        "第4周周六冻结全套材料；第5周周一另排最终答辩，不新增第五周学习课程。第3周周六提前观看L177-L179剪辑案例，第四周",
        "完成全部 24 个学习单元后建议封存全套材料，具体日期按个人进度自由安排，不设截止。期末答辩时段另行通知。建议提前观看L177-L179剪辑案例，为成片",
    ),
    ("截止与互审", "里程碑与互审"),
    (
        "逐卡预计完成日写在卡片顶部；每日结束提交增量，周六集中核查。中期只冻结技能/PPT版本，期末第4周周六冻结完整任务",
        "每张卡片标注所属学习单元（顺序与时间可自由调整）；建议每完成一个学习单元提交一次增量，集中核查时间自行安排。中期封存技能/PPT版本，期末封存完整任务",
    ),
    (
        "第2周结束冻结；第3周周一另排时段。建议每组12分钟，每场2小时最多约8组，另留全班反馈。",
        "中期版本建议在完成第 12 个学习单元后封存，答辩时段另行通知。建议每组12分钟，每场2小时最多约8组，另留全班反馈。",
    ),
    ("截止与冻结", "里程碑与封存"),
    (
        "第4周周六结束前交FINAL_组号，保留可编辑文件与最终导出。第5周周一只答辩；反馈引起的轻微修订作为考核补证另记，不",
        "完成全部学习单元后提交FINAL_组号，保留可编辑文件与最终导出，不设截止。期末答辩时段另行通知；反馈引起的轻微修订作为考核补证另记，不",
    ),
    (
        "借口。教师第2周周五检查中期门槛，第4周周五检查最终门槛，问题尽量在64小时内消化。",
        "借口。教师可在中期与期末两个里程碑检查门槛（具体日期由课程安排决定），问题尽早消化。",
    ),
    # 2026-10-25 追加：把「做几个交几个」的提交规则写进课册，学生不用在软件里猜。
    (
        "> 学生按自己课表自由安排学习与提交；单视频 20 分钟作答窗口保持不变。",
        "> 学生按自己课表自由安排学习与提交；单视频 20 分钟作答窗口保持不变。\n"
        "> **提交规则（本版）**：做几个交几个 —— 完成任意 1 个视频的作业即可提交，不要求全部做完，也不设截止；\n"
        "> 唯一硬要求是自查通过（按教师设定的通过线），未做的视频不计缺交、不扣分。",
    ),
    (
        "抖音资料 12条候选完整链接与备用任务卡单列；未证实完整免费，不强制观看，不计64小时。",
        "抖音资料 12条候选完整链接与备用任务卡单列；未证实完整免费，不强制观看，不计64小时。\n"
        "提交规则 做几个交几个：完成任意1个视频的作业即可提交，不要求全部做完、不设截止；唯一硬要求是自查通过（按教师设定的通过线）。未做的视频不计缺交、不扣分，之后做完可再次提交覆盖。",
    ),
]

# 唯一学习日标记：插在逐视频卡区之前
DAY_MARKER = "Day 01 全部课程（自由安排，不分学习日，顺序与时间自定）"
DAY_ANCHOR = "<!-- 第 40 页 -->"

# ---- 6. 重复模板的批量替换（每个执行单/每张量表都重复一次）----
BULK_REPLACEMENTS: list[tuple[str, str]] = [
    # 执行单首行：当天 → 本单元参考
    ("当天02:00:00＝看片01:00:00＋实践01:00:00",
     "本单元参考02:00:00＝看片01:00:00＋实践01:00:00"),
    ("当天06:00:00＝看片03:00:00＋实践03:00:00",
     "本单元参考06:00:00＝看片03:00:00＋实践03:00:00"),
    # 执行单尾注：周六 6 小时的固定切分 → 休息建议
    ("周六的6小时分成3个2小时时段，中间休息另排。",
     "建议每次连续学习不超过2小时，中间安排休息，具体时段自行安排。"),
    ("项目工作时段用于当天里程碑、互审和作品整合",
     "项目工作时段用于本单元里程碑、互审和作品整合"),
    # 评分量表：本周内补交 → 不限时间补交
    ("本周内可补交一次", "可补交一次（不限时间）"),
    ("本周内补交一次", "补交一次"),
    # 卡片正文里的观看时间引用
    ("第2周周六观看，按本卡档位完成答题与作业", "按学习单元顺序自由安排观看，按本卡档位完成答题与作业"),
    # 答辩避让表述
    ("另计时段，避开周六、周日。", "另计时段，避开学习单元的学习时间。"),
    # 总课表说明
    ("由当天实践时段给出", "由各学习单元的实践时段给出"),
    ("并非在当天既做完全部卡片又另做一套作品", "并非在一个学习单元内既做完全部卡片又另做一套作品"),
    # 06:00 档执行单（周六档）此前只按固定时长替换，这里兜住其余时长变体
    ("当天06:00:00＝", "本单元参考06:00:00＝"),
    ("按每日看片清单打开原链接", "按学习单元的看片清单打开原链接"),
    ("答辩不安排在周六。", "答辩时段另行安排。"),
    ("每天下课前登记进度", "每次学习结束前登记进度"),
    ("每天5分钟记录", "每次学习后5分钟记录"),
]


def main() -> int:
    if not SRC.is_file():
        print(f"源文件不存在：{SRC}")
        return 1
    raw = SRC.read_bytes()
    text = raw.decode("utf-8")
    print(f"源文件：{len(raw)} B / {text.count(chr(10))} 行 / sha256 前缀待算")

    # 逐行处理：源文件是 CRLF，用 ^...$ 直接匹配会被行尾 \r 挡掉，这里按行剥离 \r 再拼回
    n_card = n_unit = n_row = 0
    out_lines: list[str] = []
    for raw_line in text.split("\n"):
        body = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        tail = "\r" if raw_line.endswith("\r") else ""
        body, hit_card = rewrite_watch_line(body)
        if hit_card:
            n_card += 1
        else:
            head_match = UNIT_HEAD_RE.match(body)
            if head_match:
                body = unit_head_repl(head_match)
                n_unit += 1
            else:
                row_match = ROSTER_ROW_RE.match(body)
                if row_match:
                    body = roster_row_repl(row_match) + body[row_match.end():]
                    n_row += 1
        out_lines.append(body + tail)
    text = "\n".join(out_lines)

    print(f"1) 卡片观看标注改写：{n_card} / 预期 180")
    if n_card != 180:
        print("   卡片标注未全部命中，中止")
        return 1

    print(f"2) 执行单标题改写：{n_unit} / 预期 24")
    if n_unit != 24:
        print("   执行单标题未全部命中，中止")
        return 1

    print(f"3) 总课表行首改写：{n_row} / 预期 24")
    if n_row != 24:
        print("   总课表行未全部命中，中止")
        return 1

    missed: list[str] = []
    for old, new in EXACT_REPLACEMENTS:
        if old not in text:
            missed.append(old[:40])
            continue
        text = text.replace(old, new)
    print(f"4) 文案替换：{len(EXACT_REPLACEMENTS) - len(missed)} / {len(EXACT_REPLACEMENTS)} 命中")
    if missed:
        print("   未命中：")
        for item in missed:
            print("     -", item)
        return 1

    print("5) 重复模板批量替换：")
    for old, new in BULK_REPLACEMENTS:
        count = text.count(old)
        if count:
            text = text.replace(old, new)
        flag = "" if count else "   <-- 未命中，检查原文"
        print(f"   {count:4d} 处  {old[:30]}{flag}")

    if DAY_ANCHOR not in text:
        print("   找不到学习日标记锚点，中止")
        return 1
    text = text.replace(DAY_ANCHOR, f"{DAY_MARKER}\n{DAY_ANCHOR}", 1)
    print(f"6) 单学习日标记已插入：{DAY_MARKER}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(text.encode("utf-8"))
    print(f"\n已生成：{OUT}")
    print(f"字节数：{OUT.stat().st_size}（源 {len(raw)}）")

    # ---- 解析验证 ----
    sys.path.insert(0, r"C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/03_前端")
    from learning import md_parser  # noqa: E402

    cards = md_parser.extract_archive_cards(OUT)
    days = collections.Counter(str(c.get("day_key") or "(空)") for c in cards)
    items = md_parser.extract_video_items(OUT)
    print(f"\n卡片数 = {len(cards)}，学习日分布 = {dict(days)}")
    print(f"视频任务数 = {len(items)}")
    hw = sum(len(c.get("homework") or []) for c in cards)
    qs = sum(len(c.get("questions") or []) for c in cards)
    print(f"作业字段 = {hw}，题目 = {qs}")

    ok = True
    if len(cards) != 192:
        print("!! 卡片数不是 192")
        ok = False
    if set(days) != {"day01"}:
        print("!! 没有全部归到 day01")
        ok = False
    print("\nRESULT:", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
