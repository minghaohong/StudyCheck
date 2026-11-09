"""把第 1 周课册从「1 个学习日装 133 个视频」改成「7 个提交单元」。

为什么改：课册里只有一个 ``Day 01``，133 个视频全在同一天。新客户端按「做几个交几个」
走，没问题；但只要有机器落在「按学习日整体提交」的老逻辑上，这一天就等于「必须把 133
个视频和 292 道题一次做完才能交」。把视频按顺序切成 7 个提交单元后，任何客户端最多只需
面对约 20 个视频，做完其中任意 1 个就能交，且仍然不绑星期、不设截止。

同时把行尾归一成干净的 CRLF：``\\r\\r\\n`` 这种坏行尾会让不同机器解析出不同结果。

用法：
    python split_v11_week1_submit_units.py            # 生成新文件
    python split_v11_week1_submit_units.py --dry-run  # 只看统计
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

SRC = Path("C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/outputs/Codex课程完整实施手册_V11_第1周_自由安排_20261025.md")
DST = Path("C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/outputs/Codex课程完整实施手册_V11_第1周_自由安排_分单元_20261026.md")

CARD_RE = re.compile(r"^\s*(L\d{3}|DY\d{2})\s*/")
INDEX_ROW_RE = re.compile(r"^\s*[A-Z]\d{2}\s*/\s*\d+\s+L\d{3}")
OLD_MARKER_PREFIX = "Day 01 全部课程"

# 121 张 B 站卡切成 6 天，抖音 12 条候选单独一天（选做、不计分）。
BILI_UNITS = 6

UNIT_NOTE = "> 这一天只是**提交单元**，不是时间锁：哪天学、学多久自己定；做完任意 1 个视频就能提交。"


def _split_bili(count: int, groups: int) -> list[int]:
    base, extra = divmod(count, groups)
    return [base + (1 if index < extra else 0) for index in range(groups)]


def build(lines: list[str]) -> tuple[list[str], list[dict]]:
    # 只在「正文卡」上插标记：索引区的 ``A01 / 1 L001`` 与重复出现的卡号都不能算。
    # 正文卡的判据是卡头后面 8 行内跟着「观看：…」；抖音候选卡没有观看行，单独按 DY 号取。
    card_rows: list[int] = []
    seen: set[str] = set()
    for index, line in enumerate(lines):
        match = CARD_RE.match(line)
        if not match or INDEX_ROW_RE.match(line):
            continue
        card_id = match.group(1)
        if card_id in seen:
            continue
        seen.add(card_id)
        card_rows.append(index)

    bili = [
        i for i in card_rows
        if lines[i].lstrip().startswith("L")
        and any(lines[j].startswith("观看：") for j in range(i, min(i + 8, len(lines))))
    ]
    douyin = [i for i in card_rows if lines[i].lstrip().startswith("DY")]

    groups: list[dict] = []
    cursor = 0
    for size in _split_bili(len(bili), BILI_UNITS):
        chunk = bili[cursor:cursor + size]
        cursor += size
        if chunk:
            groups.append({"rows": chunk, "label": "B 站必学"})
    if douyin:
        groups.append({"rows": douyin, "label": "抖音候选（选做，不计分）"})

    marker_at: dict[int, str] = {}
    for number, group in enumerate(groups, start=1):
        first, last = group["rows"][0], group["rows"][-1]
        first_id = CARD_RE.match(lines[first]).group(1)
        last_id = CARD_RE.match(lines[last]).group(1)
        marker_at[first] = (
            f"## Day {number:02d}｜提交单元 {number}/{len(groups)}：{first_id}-{last_id}"
            f"（{len(group['rows'])} 个视频 · {group['label']} · 自由安排，不绑星期、不设截止）"
        )

    out: list[str] = []
    for index, line in enumerate(lines):
        if line.strip().startswith(OLD_MARKER_PREFIX):
            continue
        if index in marker_at:
            if out and out[-1].strip():
                out.append("")
            out.append(marker_at[index])
            out.append("")
            out.append(UNIT_NOTE)
            out.append("")
        out.append(line)
    return out, groups


def patch_preface(lines: list[str]) -> list[str]:
    text = "\n".join(lines)
    pairs = [
        (
            "> 本版（自由安排版）解除时间锁：不设定固定学习日与截止时间，全部视频合并为单池，\n"
            "> 学生按自己课表自由安排学习与提交；单视频 20 分钟作答窗口保持不变。",
            "> 本版（自由安排版）解除时间锁：不绑星期、不设截止时间；全部视频按顺序切成 7 个提交单元\n"
            "> （Day 01-Day 07，每单元约 20 个视频），学生按自己课表自由安排学习与提交；\n"
            "> 单视频 20 分钟作答窗口保持不变。",
        ),
        (
            "> 用截图交界面类作业都算完成。未做的视频不计缺交、不扣分。",
            "> 用截图交界面类作业都算完成。未做的视频不计缺交、不扣分。\n"
            "> **为什么分 7 个提交单元**：如果把 133 个视频塞在同一个学习日里，凡是按「学习日整体提交」\n"
            "> 处理的机器都会变成「必须全部做完才能交」。切成 7 个单元后，任何机器上最多只需面对约 20 个\n"
            "> 视频，做完其中任意 1 个就能提交；顺序、时间仍然完全自由。",
        ),
        (
            "提交规则 做几个交几个：完成任意1个视频的作业即可提交，不要求全部做完、不设截止；",
            "提交规则 做几个交几个：全册分 7 个提交单元（Day 01-Day 07），在任意一个单元里做完 1 个视频即可提交，"
            "不要求全部做完、不设截止；",
        ),
    ]
    for old, new in pairs:
        if old not in text:
            raise SystemExit(f"卷首锚点没找到：{old[:40]}")
        text = text.replace(old, new, 1)
    return text.split("\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--src", default=str(SRC))
    parser.add_argument("--dst", default=str(DST))
    args = parser.parse_args()

    src = Path(args.src)
    raw = src.read_bytes()
    text = raw.replace(b"\xef\xbb\xbf", b"")
    text = text.replace(b"\r\r\n", b"\n").replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    lines = text.decode("utf-8").split("\n")

    new_lines, groups = build(lines)
    new_lines = patch_preface(new_lines)
    body = "\n".join(new_lines)
    data = body.replace("\n", "\r\n").encode("utf-8")

    print(f"源文件：{src.name}（{len(raw):,} B，坏行尾 {raw.count(b'\\r\\r\\n')} 处）")
    for number, group in enumerate(groups, start=1):
        first_id = CARD_RE.match(lines[group['rows'][0]]).group(1)
        last_id = CARD_RE.match(lines[group['rows'][-1]]).group(1)
        print(f"  Day {number:02d}: {first_id}-{last_id} × {len(group['rows'])}（{group['label']}）")

    if args.dry_run:
        print("dry-run：未写文件")
        return 0

    dst = Path(args.dst)
    dst.write_bytes(data)
    print(f"已写入：{dst.name}（{len(data):,} B，行尾 CRLF，坏行尾 0）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
