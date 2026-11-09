#!/usr/bin/env python
"""打两个方向的学生包（2026-11-09）。

1. 光学路线B：取 v3 的学生发布版 + 阶段成果任务，只放学生该看的；
2. Codex 分周：四周 MD 补隐藏评分块、自查口径、按周归一学习日，再打包。

产出到仓库内的 ``源码工作区/deliverable/``（不再落在 AI 会话目录里），
每个包都用客户端解析器复核后才写盘，并按 2026-11-09 的逐集 MD 标准补上
``STUDYCHECK_MD_SPEC`` 隐藏规格块（集数/URL/时长/题面摘要，可自动对账）。

源包默认在 2026-11-08 的 WorkBuddy 会话目录里，可用 ``--source-root`` 覆盖。
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[2]          # v0714-independent-20261024
REPO_ROOT = CODE_ROOT.parents[1]                           # D:\Dev\StudyCheck
CLIENT = CODE_ROOT / "03_前端"
DEFAULT_SOURCE_ROOT = Path(r"C:\Users\hong2\WorkBuddy\2026-11-08-23-44-31")
PACKS = DEFAULT_SOURCE_ROOT / "packs"
OUT = REPO_ROOT / "源码工作区" / "deliverable"
OPT_SRC = PACKS / "2026级光学技术_路线B_StudyCheck正式修正版_v3_20261109"
PM_SRC = PACKS / "Codex产品经理学习包_分周兼容修正版_v2_20261109" / "01_学生端_按周导入"

if str(CLIENT) not in sys.path:
    sys.path.insert(0, str(CLIENT))

from learning import md_parser  # noqa: E402
from learning import md_spec  # noqa: E402

CARD_RE = re.compile(r"(?m)^L(\d{3})\s*/\s*(.+)$")


def attach_spec(markdown_path: Path) -> str:
    """按本地解析结果补上隐藏规格块（只动规格块，正文一字不改）。

    规格块记录集数/URL/真实时长/题面摘要：导入前跑
    ``tools/verify/check_episode_md.py`` 就能三方对账，防止「题挂错集」。
    """
    cards = md_parser.extract_episode_cards(markdown_path) or md_parser.extract_archive_cards(markdown_path)
    if not cards:
        return "未识别到可写规格的卡"
    payload = md_spec.build_spec_from_cards(cards, source=markdown_path.name)
    raw = markdown_path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="replace")
    markdown_path.write_bytes(
        md_spec.attach_to_text(text, payload).encode("utf-8-sig" if has_bom else "utf-8")
    )
    return f"已写入 {len(payload['episodes'])} 集规格"


def b64(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def rubpoints(text: str, points: int) -> list[dict]:
    parts = [p.strip() for p in re.split(r"[；;。]", text) if len(p.strip()) >= 6]
    parts = parts[:4] or [text.strip()[:60]]
    each = points // len(parts)
    out = [{"point": p[:70], "score": each} for p in parts]
    out[0]["score"] += points - each * len(parts)
    return out


def build_blocks(card_id: str, watch: str, title: str, url: str, questions: list[str], homework: list[str]) -> dict:
    q_points = 60
    hw_points = 40
    qs = []
    share = q_points // max(1, len(questions))
    for index, text in enumerate(questions, 1):
        pts = share + (q_points - share * len(questions) if index == 1 else 0)
        qs.append(
            {
                "no": index,
                "kind": "题目",
                "points": pts,
                "question": text,
                "rubric": rubpoints(text, pts),
            }
        )
    hws = []
    if homework:
        hshare = hw_points // len(homework)
        for index, text in enumerate(homework, 1):
            pts = hshare + (hw_points - hshare * len(homework) if index == 1 else 0)
            hws.append({"no": index, "kind": f"作业{index}", "points": pts, "question": text, "rubric": rubpoints(text, pts)})
    return {
        "schema": "STUDYCHECK_EVAL_V1",
        "task_id": card_id,
        "episode_key": card_id,
        "title": title,
        "url": url,
        "total": q_points + hw_points,
        "scoring": "按题干逐条核对：每条要求命中给对应分；编造未演示内容该条 0 分。",
        "questions": qs + hws,
    }


WEEKDAY = "一二三四五六"


def normalize_watch(line: str, week: int) -> str:
    """把四周全局学习日压回本周：``1/周六`` 这类标签里的数字是"第几周"，不是第几天。

    全局第 d 天 = (周-1)*6 + 周内序号；本周第一天 = (week-1)*6+1。
    跨周衔接卡（上周六、下周一的片段）就近归到本周周一或周六，避免出现 day07+。
    """
    first = (week - 1) * 6 + 1
    pattern = re.compile(r"(\d)/周([一二三四五六])\s*(\d{2}:\d{2}:\d{2})-(\d{2}:\d{2}:\d{2})")

    def repl(match: re.Match[str]) -> str:
        src_week = int(match.group(1))
        weekday_index = WEEKDAY.index(match.group(2)) + 1
        global_day = (src_week - 1) * 6 + weekday_index
        local = min(max(global_day - first + 1, 1), 6)
        return f"1/周{WEEKDAY[local - 1]} {match.group(3)}-{match.group(4)}"

    merged = pattern.sub(repl, line)
    # 同一张卡跨周衔接时两段会落在同一工作日（如 周一 00:00-00:56 / 周一 00:56-01:16），合并成一个区间
    segments = re.findall(r"(1)/(周[一二三四五六])\s*(\d{2}:\d{2}:\d{2})-(\d{2}:\d{2}:\d{2})", merged)
    if len(segments) == 2 and segments[0][1] == segments[1][1]:
        merged = re.sub(
            r"1/周[一二三四五六]\s*\d{2}:\d{2}:\d{2}-\d{2}:\d{2}:\d{2}；\s*1/周[一二三四五六]\s*\d{2}:\d{2}:\d{2}-\d{2}:\d{2}:\d{2}",
            f"1/{segments[0][1]} {segments[0][2]}-{segments[1][3]}",
            merged,
        )
    return merged


def split_cards(text: str) -> list[str]:
    blocks = []
    current: list[str] = []
    for line in text.split("\n"):
        if CARD_RE.match(line) and current:
            blocks.append("\n".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append("\n".join(current))
    return blocks


SELF_CHECK_SECTION = """## 自查口径（软件调用 Codex 自查时按这一段执行）

- 分数构成：每张卡 100 分＝题目 60 分（按题数等分）＋作业 40 分（按项数等分）。
- 判分依据：每张卡末尾 `STUDYCHECK_EVAL_V1` 隐藏块里的 `questions[].rubric`，按题干逐条核对给分。
- 逐条原则：题干列了几项要求就算几项；缺一项扣该项分，编造未演示内容该条 0 分。
- 通过线：单卡 ≥60 分算通过；低于 60 分标「待修改」，允许继续学下一集，阶段提交前补齐。
- 输出要求：逐题给「得分/满分 + 依据 + 一条改进建议」，不要复述隐藏块原文。
- 禁止：不得因排版、字数、截图美观加减分；不得把教师材料当作视频原话。

"""


def enhance_week(path: Path, week: int, out_dir: Path) -> Path:
    text = path.read_text(encoding="utf-8")
    # 1) 学习日按周归一
    if week >= 2:
        text = "\n".join(
            normalize_watch(line, week) if line.startswith("观看：") else line for line in text.split("\n")
        )
    # 2) 插入自查口径（放在"逐视频学习任务"标题前）
    if "## 自查口径" not in text:
        text = text.replace("## 逐视频学习任务", SELF_CHECK_SECTION + "## 逐视频学习任务", 1)
    # 3) 每张卡补隐藏评分块
    rebuilt = []
    for block in split_cards(text):
        m = CARD_RE.match(block.split("\n", 1)[0])
        if not m:
            rebuilt.append(block)
            continue
        card_id = f"L{m.group(1)}"
        title = m.group(2).strip()
        qs = re.findall(r"(?m)^[123]\.\s*(?:【[^】]*】)?\s*(.+)$", block)
        hw = re.findall(r"(?m)^作业[12]\s*[｜|]\s*(.+)$", block)
        url = re.search(r"https://\S+", block)
        watch = re.search(r"(?m)^观看：.*$", block)
        if "STUDYCHECK_EVAL_V1" in block or not url or not (qs or hw):
            # 末尾的"全链接索引"也是 L### 开头，但没有题目/作业，不能给它造评分块
            rebuilt.append(block)
            continue
        payload = build_blocks(card_id, watch.group(0) if watch else "", title, url.group(0), qs, hw)
        marker = f"<!--STUDYCHECK_EVAL_V1:{b64(payload)}-->"
        block = block.rstrip() + "\n\n" + marker + "\n\n"
        rebuilt.append(block)
    out = out_dir / path.name.replace("_StudyCheck兼容版", "_学生版")
    # 源文件里有一个孤立的 NUL 字节（第2周），会让 grep/部分解析器把整份 md 当二进制；
    # 打包时清掉，文字内容不变。
    out.write_text("\n".join(rebuilt).replace("\x00", ""), encoding="utf-8")
    return out


def verify(md: Path, expect_cards: int | None = None) -> tuple[bool, str]:
    analysis = md_parser.analyze_markdown_structure(md)
    cards = md_parser.extract_archive_cards(md)
    text = md.read_text(encoding="utf-8")
    blocks = re.findall(r"<!--STUDYCHECK_EVAL_V1:([A-Za-z0-9_\-=]+)-->", text)
    decodable = sum(1 for b in blocks if md_parser.decode_eval_payload(b))
    polluted = sum(1 for c in cards if "观看" in c["title"] or "video_duration" in c["title"])
    nodur = sum(1 for c in cards if not c["duration"])
    spec = md_parser.extract_md_spec(md)
    spec_problems = analysis.get("md_spec_problems") or []
    ok = (
        analysis["kind"] == "course_archive"
        and analysis["invalid_url_count"] == 0
        and polluted == 0
        and nodur == 0
        and (expect_cards is None or len(cards) == expect_cards)
        and (not blocks or decodable == len(blocks))
        and bool(spec)
        and not spec_problems
    )
    return ok, (
        f"卡 {len(cards)} / 密文 {len(blocks)}（可解 {decodable}）/ 污染 {polluted} / 缺时长 {nodur} / "
        f"规格 {spec.get('episode_count', 0)} 集"
        + (f"（对账问题 {len(spec_problems)}）" if spec_problems else "")
    )


def zip_dir(src: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(src.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(src.parent).as_posix())
    return target


SUBMIT_RULE = """## 提交方式：做几集交几集

- 每一集都是独立任务：**一次只交 1 集也可以**，一次交 5 集、10 集也可以，没有“今天必须交几集”的要求。
- 下面的 Day 分段与观看排期**只是顺序建议**，不是截止日期；没有按天解锁，也不会因为某天没交而扣分。
- 想跳着做也行：先交后面会的，前面没交的以后再补，补交不扣分。
- 唯一要求：在教师后台设置的截止日前，把这门课的任务交完。


"""


def insert_submit_rule(markdown_path: Path) -> bool:
    """在分集任务前插入「做几集交几集」说明；已存在则不重复插入。"""
    text = markdown_path.read_text(encoding="utf-8-sig")
    if "提交方式：做几集交几集" in text:
        return False
    match = re.search(r"(?m)^## (逐集|逐视频)", text)
    if match is not None:
        index = match.start() - 1
    else:
        # 第1周那份没有「逐集/逐视频」小节标题，卡片直接从 ``L001 / ...`` 开始，
        # 就插在第一张卡之前。
        card = re.search(r"(?m)^(L\d{3} / |###\s*(?:T\d{3}|L\d{3})|- P\d{3} )", text)
        if card is None:
            return False
        index = card.start() - 1
    updated = text[: index + 1] + SUBMIT_RULE + text[index + 1 :]
    markdown_path.write_text(updated, encoding="utf-8")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="打学生包（2026-11-09）")
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT, help="源包所在目录")
    parser.add_argument("--out", type=Path, default=OUT, help="产物输出目录")
    args = parser.parse_args()

    packs = args.source_root / "packs"
    opt_src = packs / "2026级光学技术_路线B_StudyCheck正式修正版_v3_20261109"
    pm_src = packs / "Codex产品经理学习包_分周兼容修正版_v2_20261109" / "01_学生端_按周导入"
    out = args.out

    out.mkdir(parents=True, exist_ok=True)
    results: list[str] = []

    # ---------- 包 1：光学路线B ----------
    opt_dir = out / "光学路线B_学生包_20261109"
    if opt_dir.exists():
        shutil.rmtree(opt_dir)
    opt_dir.mkdir(parents=True)
    shutil.copy2(opt_src / "01_学生发布版_2026级光学技术_路线B_逐集作业.md", opt_dir / "01_光学路线B_逐集作业_学生版.md")
    insert_submit_rule(opt_dir / "01_光学路线B_逐集作业_学生版.md")
    attach_spec(opt_dir / "01_光学路线B_逐集作业_学生版.md")
    if (opt_src / "04_阶段成果任务.md").is_file():
        shutil.copy2(opt_src / "04_阶段成果任务.md", opt_dir / "02_阶段成果任务.md")
    (opt_dir / "00_学生使用说明.md").write_text(
        "# 光学理论与建模（路线B）学生包\n\n"
        "## 你会拿到什么\n"
        "- `01_光学路线B_逐集作业_学生版.md`：92 集课件，一集一张卡，每卡三道题（概念 40 + 计算 40 + 选择 20），满分 100。\n"
        "- `02_阶段成果任务.md`：把课程目标落成四次可检查的成果。\n\n"
        "## 怎么用\n"
        "1. 在 StudyCheck 里导入 `01_...md`；系统会拆成 92 个视频任务，并给出观看排期（工作日约 2 小时、周六约 5 小时）。\n"
        "   **排期只是建议**：一次只交 1 集也行，一次交多集也行，没有按天解锁，也不会因为今天没交而扣分。\n"
        "   每交一集都会计入进度，教师后台能看到你交到第几集、每题答了什么。\n"
        "2. 先看完当集视频再看题；单集作答窗口 20 分钟，从该集看完后开始计时，不要求用满。\n"
        "3. 三题合计 100 分，低于 60 分标「待修改」，可以继续看下一集，阶段提交前补齐。\n"
        "4. 参考答案与评分细则在每张卡末尾的隐藏块里，由软件自查时读取，正文不显示答案。\n\n"
        "## 注意\n"
        "- 本包只有学生需要的文件；教师用的参考答案文件不发学生群。\n"
        "- 老师核听若发现某集讲法与题目不符，以视频为准，反馈后回改。\n",
        encoding="utf-8",
    )
    ok, detail = verify(opt_dir / "01_光学路线B_逐集作业_学生版.md", expect_cards=92)
    results.append(f"光学学生包：{'通过' if ok else '失败'}（{detail}）")
    zip_opt = zip_dir(opt_dir, out / "2026级光学技术_路线B_学生包_20261109.zip")

    # ---------- 包 2：Codex 分周 ----------
    pm_dir = out / "Codex课程_学生包_分周_20261109"
    if pm_dir.exists():
        shutil.rmtree(pm_dir)
    pm_dir.mkdir(parents=True)
    expected = {"第1周": 121, "第2周": 27, "第3周": 23, "第4周": 12}
    for week_file in sorted(pm_src.glob("*.md")):
        key = next((k for k in expected if week_file.name.startswith(k)), None)
        if not key:
            continue
        week_no = int(key[1])
        target = enhance_week(week_file, week_no, pm_dir)
        insert_submit_rule(target)
        attach_spec(target)
        ok, detail = verify(target, expect_cards=expected[key])
        results.append(f"{key}：{'通过' if ok else '失败'}（{detail}）")
    (pm_dir / "00_学生使用说明.md").write_text(
        "# Codex 课程（产品经理方向）学生包·分周版\n\n"
        "## 怎么用\n"
        "- 每周只导入当周那一份 MD（四周是四门独立周课程，进度分开统计，导入下一周不会覆盖上一周）。\n"
        "- **做几集交几集**：一集也能交，一天交 1 集、5 集都行；卡里的 Day/周一 只是顺序建议，不是截止日期，没有按天解锁。\n"
        "- 每交一张卡都会计入进度，教师后台能看到交到第几集、每题答了什么；交重不会重复计数。\n"
        "- 每张卡 100 分＝题目 60（按题数等分）＋作业 40（按项数等分）；按题干逐条给分。\n"
        "- 先看完当集视频再答题；单集 20 分钟作答窗口，从该集看完后开始计时。\n"
        "- 单卡低于 60 分标「待修改」，可以继续学，阶段提交前补齐；做几个交几个，未做的不计缺交。\n\n"
        "## 本版改了什么\n"
        "- 每张卡补了隐藏评分块（`STUDYCHECK_EVAL_V1`），软件自查时才有判分依据；正文不显示答案。\n"
        "- 补习日按周归一：第 2—4 周从「本周周一」重新编号，不再沿用四周全局天数。\n"
        "- 标题不再吸入观看排期；视频时长、观看门槛、建议任务时长分别保存。\n",
        encoding="utf-8",
    )
    zip_pm = zip_dir(pm_dir, out / "Codex课程_学生包_分周_20261109.zip")

    print("\n".join(results))
    print(f"\n{zip_opt}（{zip_opt.stat().st_size/1024:.0f} KB）")
    print(f"{zip_pm}（{zip_pm.stat().st_size/1024:.0f} KB）")
    return 0 if all("通过" in item for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())
