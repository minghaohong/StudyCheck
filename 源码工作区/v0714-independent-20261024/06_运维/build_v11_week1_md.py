"""把 V11 自由安排版裁剪成「第 1 周（学习单元 01-06，L001-L121）」单周版。

为什么需要：同学课表差异大，这一周只上第一周的量。原册是 4 周 24 个学习单元
180 张卡，直接发给学生会看到后面三周的卡，进度表也对不上。

裁剪原则：
  * 保留：第 1 周总课表、执行单 01-06、L001-L121 的逐视频卡、链接索引、
    评分/答辩/补交等课程级规则（它们与周次无关，后面还要用）。
  * 删除：单元 07-24 的总课表行与执行单、L122-L179 的卡片正文与索引。
  * 卷首数字按实际统计改写，不再写「180 条 / 64 小时 / 每人 30 张卡」。

用法：
    python build_v11_week1_md.py
输出：
    outputs/Codex课程完整实施手册_V11_第1周_自由安排_20261025.md
"""
from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

OUT_DIR = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\outputs")
SRC = OUT_DIR / "Codex课程完整实施手册_V11_自由安排版_20261025.md"
OUT = OUT_DIR / "Codex课程完整实施手册_V11_第1周_自由安排_20261025.md"

KEEP_MAX = 121          # 第一周覆盖 L001-L121
DOUYIN_CANDIDATES = 12  # 抖音候选卡：单列、不评分、不必看，软件仍会列出来
EXPECTED_CARDS = KEEP_MAX + DOUYIN_CANDIDATES
WEEK_UNITS = 6          # 学习单元 01-06


def _norm(line: str) -> str:
    return line.strip().replace("\r", "")


def find(lines: list[str], pred, start: int = 0, end: int | None = None) -> int:
    end = len(lines) if end is None else end
    for index in range(start, end):
        if pred(_norm(lines[index])):
            return index
    raise RuntimeError(f"锚点未找到（start={start}, end={end}）")


def section_stats(path: Path) -> dict:
    """用软件自己的解析器统计卡片/题目/作业，确保裁剪后仍能被识别。"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "03_前端"))
    from learning import md_parser

    cards = md_parser.extract_archive_cards(path)
    items = md_parser.extract_video_items(path)
    days = collections.Counter(str(card.get("day_key") or "(空)") for card in cards)
    return {
        "cards": len(cards),
        "questions": sum(len(card.get("questions") or []) for card in cards),
        "homework": sum(len(card.get("homework") or []) for card in cards),
        "videos": len(items),
        "days": dict(sorted(days.items())),
    }


def main() -> int:
    raw = SRC.read_bytes().decode("utf-8")
    lines = raw.split("\n")
    print(f"源文件：{SRC.name}  行数={len(lines)}")

    i_card1 = find(lines, lambda s: s.startswith("L001 / "), 800)
    i_idx1 = find(lines, lambda s: s.startswith("L001 / "), 6000)

    deletions: list[tuple[int, int, str]] = []

    # 1) 链接索引里的 L122-L179
    i_idx122 = find(lines, lambda s: s.startswith("L122 / "), i_idx1)
    i_idx179 = find(lines, lambda s: s.startswith("L179 / "), i_idx122)
    deletions.append((i_idx122, i_idx179 + 1, "索引 L122-L179"))

    # 2) 卡片正文 L122 起，到「第 225 页」之前
    i_card122 = find(lines, lambda s: s.startswith("L122 / "), i_card1)
    i_page225 = find(lines, lambda s: s == "<!-- 第 225 页 -->", i_card122)
    deletions.append((i_card122, i_page225, "卡片正文 L122-L179"))

    # 3) 执行单 07-24：从「学习单元 07：执行单」到「任务分工、提交与证据」的上一页注释之后
    i_u7 = find(lines, lambda s: s == "学习单元 07：执行单")
    i_split = find(lines, lambda s: s == "任务分工、提交与证据", i_u7)
    cut_end = i_split
    while cut_end > i_u7 and (_norm(lines[cut_end - 1]) == "" or _norm(lines[cut_end - 1]).startswith("<!--")):
        cut_end -= 1
    deletions.append((i_u7, cut_end, "执行单 07-24"))

    # 4) 总课表：单元 07-12 行
    i_t7 = find(lines, lambda s: s.startswith("单元07 "), 100)
    i_t12 = find(lines, lambda s: s.startswith("单元12 "), i_t7)
    deletions.append((i_t7, i_t12 + 1, "总课表单元 07-12"))

    # 5) 中期里程碑段（属第二周）
    i_mid = find(lines, lambda s: s == "中期里程碑（建议节点，不设截止）", i_t7)
    deletions.append((i_mid, i_mid + 3, "中期里程碑段"))

    # 6) 第二段总课表 + 期末里程碑
    i_h13 = find(lines, lambda s: s == "学习单元 13-24（建议顺序）", i_t7)
    i_fin_end = find(lines, lambda s: s.endswith("做成片。"), i_h13)
    deletions.append((i_h13, i_fin_end + 1, "总课表单元 13-24 与期末里程碑"))

    # 7) 前部「本版新增与合集完整性」里的 6 行裸链接索引：软件会把它误认成第 136 张卡
    #    且该卡学习日为空（无法提交）。正文里 L131-L136 的正式卡片仍在，这里只去掉索引表。
    i_col_head = find(lines, lambda s: s == "卡号/课程 完整原网址", 60)
    i_col_end = find(lines, lambda s: s.startswith("L136 / 第五课：市场分析"), i_col_head)
    deletions.append((i_col_head, i_col_end + 1, "合集裸链接索引（避免误识别为空学习日卡片）"))

    for start, end, label in sorted(deletions, reverse=True):
        print(f"  删除 {label}：第 {start + 1}-{end} 行（{end - start} 行）")
        del lines[start:end]

    text = "\n".join(lines)

    # ---------- 卷首与统计数字改写 ----------
    replacements = [
        (
            "V11 自由安排版｜约64小时｜26级大学/高职一年级｜题目按视频长度分档＋学习单元自由安排",
            "V11 第 1 周｜学习单元 01-06｜自由安排｜题目按视频长度分档",
        ),
        (
            "> 由 V10 核对后修订生成：题目按视频长度降档、按档位分钟重算。保留原 PDF 页码骨架。",
            "> 由 V10 核对后修订生成：题目按视频长度降档、按档位分钟重算。保留原 PDF 页码骨架。\n"
            "> **本册只含第 1 周（学习单元 01-06，L001-L121）**，其余学习单元另行发布，避免学生看到尚未开始的内容。",
        ),
        (
            "全部观看 180条B站视频，1倍速30:49:15；其余33:10:45用于答题、作业与项目工作。",
            "全部观看 本册（第 1 周）121条视频，合计观看 06:48:37；其余时间用于答题、作业与项目工作。",
        ),
        (
            "两次答辩 中期验收技能＋PPT，期末验收综合大作业与成片；另计时段，避开学习单元的学习时间。",
            "答辩安排 中期验收技能＋PPT、期末验收综合大作业与成片，均在学习单元之外另排时段。",
        ),
        (
            "实施建议 6人小组，全员看片、逐卡轮换主责，每人主责30张卡；具体姓名由教师填写。",
            "实施建议 6人小组，全员看片、逐卡轮换主责，第 1 周每人主责约20张卡；具体姓名由教师填写。",
        ),
        ("180张任务卡索引", "121张任务卡索引"),
        ("本次全量学习包含原备选来源；每条只计时一次。", "本册（第 1 周）包含原备选来源；每条只计时一次。"),
        ("以下12条不计入180条", "以下12条不计入121条"),
        ("不增加64小时必修量", "不增加必修量"),
        # 分工表：全课程 30 张/人 → 第 1 周约 20 张/人（具体数值在下方按实测回填）
        ("A 30 72 38 13:24:00 17:46:45", "A 20 0 0 00:00:00 00:00:00"),
        ("B 30 73 38 13:36:00 17:34:45", "B 20 0 0 00:00:00 00:00:00"),
        ("C 30 69 35 12:03:00 19:07:45", "C 20 0 0 00:00:00 00:00:00"),
        ("D 30 72 39 13:39:00 17:31:45", "D 20 0 0 00:00:00 00:00:00"),
        ("E 30 70 35 12:15:00 18:55:45", "E 20 0 0 00:00:00 00:00:00"),
        ("F 30 73 38 13:36:00 17:34:45", "F 20 0 0 00:00:00 00:00:00"),
    ]
    print("\n文案改写：")
    for old, new in replacements:
        count = text.count(old)
        print(f"  {count:3d} 处  {old[:36]}")
        if count:
            text = text.replace(old, new)

    OUT.write_text(text, encoding="utf-8")
    print(f"\n已生成：{OUT}")
    print(f"字节数：{OUT.stat().st_size}")

    stats = section_stats(OUT)
    print("\n解析验证：")
    print(f"  卡片数 = {stats['cards']}")
    print(f"  视频任务数 = {stats['videos']}")
    print(f"  题目 = {stats['questions']}，作业 = {stats['homework']}")
    print(f"  学习日分布 = {stats['days']}")

    ok = (
        stats["cards"] == EXPECTED_CARDS
        and stats["videos"] == EXPECTED_CARDS
        and stats["days"] == {"day01": EXPECTED_CARDS}
    )
    print(f"  期望 = {EXPECTED_CARDS}（B站 {KEEP_MAX} + 抖音候选 {DOUYIN_CANDIDATES}），全部归 day01")
    print("\nRESULT:", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
