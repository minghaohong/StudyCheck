"""Read-only source reconciliation and candidate continuation MD generation.

The generated files are candidates for teacher review. No server/client state is written.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import zipfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import openpyxl
import openpyxl.reader.excel as excel_reader


ROOT = Path(__file__).resolve().parent
SOURCE_ZIP = Path(r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-10\a6155be58f6fd3d45eb584429bb6061e\个人作业MD汇总_逐集版_20261030.zip")
SELECTION = Path(r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-10\e141e9589c32cc2e1259fd5e0df75706\课程选择.xlsx")
REPORT = Path(r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-11\cea83a30eeccbe60f71c1f6e0b070128\视频自学进度统计表.xlsx")
CLOUD_DB = ROOT / "studycheck-cloud-latest-20261102.sqlite3"
OUTPUT = ROOT / "续学MD_候选_20261101"

# The WeChat temp folder is periodically cleaned. The preserved copies under
# 源数据备份_20261101/ are byte-identical (verified 2026-11-02) and keep the
# pipeline and tests reproducible after the originals vanish.
_BACKUP = ROOT / "源数据备份_20261101"
if not SOURCE_ZIP.is_file():
    SOURCE_ZIP = _BACKUP / "个人作业MD汇总_逐集版_20261030.zip"
if not SELECTION.is_file():
    SELECTION = _BACKUP / "课程选择.xlsx"
if not REPORT.is_file():
    REPORT = _BACKUP / "视频自学进度统计表.xlsx"

# Documented course replacements. A student who formally reported a course
# change must not keep an MD built for the retired course; the personal MD is
# rebuilt around the replacement collection while the identity/header/tail
# template is preserved. Evidence lives with the record so a teacher can audit.
COURSE_OVERRIDES = {
    "26-GH-006": {
        "bvid": "BV1Y84y1L7Nn",
        "cache": "course_cache_BV1Y84y1L7Nn.json",
        "old": "黑马小程序 BV1834y1676P（P1–P192）",
        # No URL scheme: the client MD parser treats any https:// video host
        # (including b23.tv) as a homework task, so evidence cites the code only.
        "evidence": "《视频自学进度统计表》第18行 F列「更换学习视频，已跟老师报备」，D列短链 b23.tv/1Q04B9B（302 跳转明确指向 BV1Y84y1L7Nn）",
    },
    "26-GH-009": {
        "bvid": "BV1Y84y1L7Nn",
        "cache": "course_cache_BV1Y84y1L7Nn.json",
        "old": "黑马小程序 BV1834y1676P（P1–P192）",
        "evidence": "《视频自学进度统计表》第50行 F列「更换学习视频 已跟老师报备」，D列短链 b23.tv/1Q04B9B（同一短链，302 指向 BV1Y84y1L7Nn）",
    },
}

SCHOOL_ALIASES = {"广航": "广州航海学院", "新华": "广州新华学院", "广理": "广州理工学院", "佛大": "佛山大学"}

# Two-course rebuilds requested outside the progress sheet (e.g. reported
# directly to the teacher in chat). The replacement pair is taken verbatim
# from a classmate in the same direction who already holds both courses, so
# the episode set and reading order match the standard combination.
TWO_COURSE_REBUILDS = {
    "26-GH-020": {  # 麦冰莹：微信向教师报备换课（传智AI QT + 黑马C++后续）
        "template": "26-GH-002",  # 张宸豪：同方向 C2，QT BV1g4411H78N P1–P63 在前 + 黑马 BV1et411b73Z P84–P146 在后
        "old": "bestswinger QT快速入门（BV1N34y1H7x7，P1–P17）+ 黑马C++（BV1ZH4y137ws，P1–P107）",
        "evidence": "学生本人 2026-11-02 微信向教师报备课程改为「传智AI：最新QT从入门到实战完整版|传智教育」（bilibili.com/video/BV1g4411H78N）与「黑马C++后续」（bilibili.com/video/BV1et411b73Z），原文「这是我要改的」，教师指示照此重建（该诉求未写入《视频自学进度统计表》，原表第21行课程列亦未填写）",
    },
}

# Documented course-order requests from the progress sheet (column F). The
# episode set is untouched; only the reading order of whole courses changes,
# and the Day stages are re-split over the reordered episodes.
COURSE_ORDER_OVERRIDES = {
    "26-GH-002": {  # 张宸豪：希望把黑马课程调到qt前
        "order": ["BV1ET411B73Z", "BV1G4411H78N"],
        "evidence": "《视频自学进度统计表》第34行 F列「希望把黑马课程调到qt前」",
    },
    "26-GH-037": {  # 陈昱涵：把黑马课程提到Qt前面
        "order": ["BV1ET411B73Z", "BV1G4411H78N"],
        "evidence": "《视频自学进度统计表》第64行 F列「md没有问题，把黑马课程提到Qt前面」",
    },
    "26-GH-004": {  # 陈文轩：希望把黑马课程调到qt前（原版不改 → 重建续学版）
        "order": ["BV1ET411B73Z", "BV1G4411H78N"],
        "evidence": "《视频自学进度统计表》第55行 F列「希望把黑马课程调到qt前」",
    },
    "26-XH-002": {  # 黄思曼：黑马C++ P53-P107放前面，QT P1-P17放后面
        "order": ["BV1ZH4Y137WS", "BV1N34Y1H7X7"],
        "evidence": "《视频自学进度统计表》第44行 F列「把黑马程序员c++课程的P53-P107放在前面，bestswinger的QT快速入门课程P1-P17放在后面」",
    },
    "26-XH-007": {  # 陈思绮：希望把铁头山羊合集排在叶江航合集的前面
        "order": ["BV11X4Y1J7SI", "BV1UTNP62EU1"],
        "evidence": "《视频自学进度统计表》第27行 F列「希望把铁头山羊合集排在叶江航合集的前面」",
    },
    "26-XH-023": {  # 郑思洁：麻烦将铁头山羊放在叶江航前面（原版不改 → 重建续学版）
        "order": ["BV11X4Y1J7SI", "BV1UTNP62EU1"],
        "evidence": "《视频自学进度统计表》第70行 F列「麻烦将铁头山羊放在叶江航前面」",
    },
    "26-GL-015": {  # 黄奕童：课程更正为铁头山羊后，按其要求排在叶江航前面
        "order": ["BV11X4Y1J7SI", "BV1UTNP62EU1"],
        "evidence": "《视频自学进度统计表》第37行 F列「希望把铁头山羊合集排在叶江航合集的前面」",
    },
}

# Baselines the progress sheet states unambiguously (explicit P numbers, or a
# course plus a count). The sheet outranks the original MD here: when it names
# the episodes, they are credited even if the free-text parser cannot locate
# them. Nothing is inferred beyond what the row actually says.
REPORT_BASELINE_OVERRIDES = {
    "26-GH-004": {  # 陈文轩：已完成P1到P10，P64到P67
        "bv": "BV1G4411H78N", "pages": list(range(1, 11)),
        "evidence": "第55行 进度「已完成P1到P10，P64到P67的学习」（P64-P67 不在本选课范围，未计入）",
    },
    "26-XH-023": {  # 郑思洁：已完成叶江航5个 铁豆山羊4个
        "parts": [("BV1UTNP62EU1", 5), ("BV11X4Y1J7SI", 4)],
        "evidence": "第70行 进度「已完成叶江航5个 铁豆山羊4个」",
    },
    "26-GH-032": {  # 余伟涛：江协科技 3集
        "bv": "BV1TH411Z7SN", "first": 3,
        "evidence": "第40行 进度「江协科技」+ 集数「3集」",
    },
    "26-GH-022": {  # 郑熙悦：已完成第一天的三个视频
        "first": 3,
        "evidence": "第3行 进度「已完成第一天的三个视频」（按学习顺序取 Day01 前 3 集）",
    },
    "26-GH-011": {  # 李炜豪：已完成第一天的三个视频
        "first": 3,
        "evidence": "第23行 进度「已完成第一天的三个视频」（按学习顺序取 Day01 前 3 集）",
    },
    "26-GH-025": {  # 曾岳阳：集数列「第90集（共180集）」—— 教师 2026-11-02 指示按表认定
        "bv": "BV14VD6YQEFA", "pages": list(range(1, 91)),
        "evidence": "第38行 集数「第90集（共180集）」（教师指示按表认定；云端仅回传 P1-P7、原版 MD 为 186 集，差异已单列教师知悉）",
    },
    "26-GH-026": {  # 吴嘉晨：江协科技 3集
        "first": 3,
        "evidence": "第41行 进度「江协科技」+ 集数「3集」",
    },
}

# A short line appended to a student's MD so the student sees how the request
# was honoured. Only used where the sheet asked for something that needed a
# verdict (e.g. a range wider than the course actually is).
EXTRA_NOTES = {
    "26-GH-014": ("已按你的要求从第 9 集（P09 4-1）开始排起；你选的课程合集共 44 集，"
                  "因此本版排到 P44 为止（P45–P49 在该合集中不存在）。"),
    "26-GH-020": ("已按你 2026-11-02 向老师报备的课程更换重建本表：传智教育《最新QT从入门到实战完整版》P1–P63 "
                  "在前，黑马C++（P84–P146）在后；原 bestswinger QT（P1–P17）与黑马C++（P1–P107）停止学习，"
                  "此前在原课程已完成的进度不再计入本表。"),
}

# Replace ONE course inside a multi-course MD, keeping the others untouched.
# Used where the selection sheet's course name and the student's own link both
# name a course that the generated MD resolved to something else.
SUBCOURSE_SWAPS = {
    "26-GL-015": {  # 黄奕童
        "old_bv": "BV1TH411Z7SN", "new_bv": "BV11X4Y1J7SI",
        # Bilibili BV ids are case-sensitive: the link and the entry line must
        # carry the catalogue's original casing, not the upper-cased match key.
        "new_bv_url": "BV11X4y1j7si",
        "cache": "course_cache_BV11X4y1j7si.json", "pages": list(range(1, 33)),
        "new_title": "铁头山羊stm32 入门教程【新版】",
        "evidence": ("《课程选择》I 列课程名「叶江航的《STM32从零到成品全流程实战》铁头山羊stm32 入门教程【新版】」"
                     "＋《视频自学进度统计表》第37行 D 列贴铁头山羊 BV11X4y1j7si＋F 列要求「铁头山羊排在叶江航前面」；"
                     "原 MD 误按 I 列范围句中的「江协科技 p1到p32」建课，现按课程名与本人链接更正为铁头山羊 P1-P32"),
    },
}

EPISODE_ROW = re.compile(r"^- P(\d+) (.+?)｜(\d+):(\d{2})｜(https://\S+)\s*$")
ENTRY_COURSE = re.compile(r"（(BV[A-Za-z0-9]+)）")
ORDER_NOTE = "以下 Day 只是按所选分集实际视频时长均分出的**学习阶段建议**，方便分批推进，**不是强制日期、作息要求或截止时间**。你可以完全按自己的节奏安排：白天没空就晚上做，晚上没空半夜做也可以，周末集中做也行，阶段之间可以提前或顺延——**"
DAY_WORDS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
CN_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
VIDEO_LINE = re.compile(r"^- P\d+ .*?https://www\.bilibili\.com/video/([A-Za-z0-9]+)/\?p=(\d+)\s*$")
DAY_HEADER = re.compile(r"^### Day(\d+)\b")
# A milestone written the way the course titles number their sections, e.g. "5-2之前的视频".
SECTION_MILESTONE = re.compile(r"(\d+)\s*[-–~～]\s*(\d+)\s*之前")
# Word-order variant of "第N天第M个", e.g. "第二天视频第五个".
DAY_ORDINAL_LOOSE = re.compile(r"第([一二三四五六七八九十\d]+)天(?:的)?视频第([一二三四五六七八九十\d]+)个")


def cn_int(text: str) -> int:
    """Parse a Chinese or ASCII numeral up to 99. Unknown text yields 0."""
    word = str(text or "").strip()
    if word.isdigit():
        return int(word)
    if word == "十":
        return 10
    if "十" in word:
        left, _, right = word.partition("十")
        tens = CN_DIGITS.get(left, 1) if left else 1
        return tens * 10 + (CN_DIGITS.get(right, 0) if right else 0)
    return CN_DIGITS.get(word, 0)


def load_xlsx_rows(path: Path, sheet: int = 0) -> list[tuple]:
    # This source workbook contains a malformed decorative fill. Its cell values
    # remain readable; skip only the broken style table, not any sheet data.
    previous = excel_reader.apply_stylesheet
    excel_reader.apply_stylesheet = lambda archive, workbook: None
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        rows = list(workbook.worksheets[sheet].values)
        workbook.close()
        return rows
    finally:
        excel_reader.apply_stylesheet = previous


def video_key(url: str) -> str:
    parsed = urlparse(url.strip())
    match = re.search(r"/video/(BV[A-Za-z0-9]+)", parsed.path, re.I)
    part = parse_qs(parsed.query).get("p", ["1"])[0]
    if not match or not part.isdigit():
        raise ValueError(f"Unsupported episode URL: {url}")
    return f"{match.group(1).upper()}:P{int(part)}"


def parse_old_md(text: str) -> list[dict]:
    items = []
    day = ""
    for line in text.splitlines():
        header = DAY_HEADER.match(line)
        if header:
            day = f"day{int(header.group(1)):02d}"
        match = VIDEO_LINE.match(line)
        if match:
            url = re.search(r"https://\S+", line).group(0)
            items.append({"key": video_key(url), "url": url, "day": day, "title": line.split("｜", 1)[0][2:], "line": line})
    if len(items) != len({item["key"] for item in items}):
        raise ValueError("Duplicate BV episode in original MD")
    return items


def course_labels(text: str, items: list[dict]) -> dict[str, str]:
    labels = {}
    for line in text.splitlines():
        if not line.startswith("- ") or "（BV" not in line:
            continue
        match = re.search(r"（(BV[A-Za-z0-9]+)）", line)
        if match:
            labels[match.group(1).upper()] = line[2:match.start()].lower()
    for item in items:
        labels.setdefault(item["key"].split(":")[0], "")
    for bv, title in list(labels.items()):
        if "ai开发单片机" in title or "stm32从零到成品" in title:
            labels[bv] += " 叶江航"
    return labels


def select_course_bvs(note: str, labels: dict[str, str]) -> set[str]:
    aliases = {
        "黑马": ("黑马", "程序员"), "江协": ("江协",),
        "叶江航": ("叶江航",), "铁头山羊": ("铁头山羊", "铁豆山羊"),
        "明德扬": ("明德扬",), "小梅哥": ("小梅哥",),
        "创智": ("创智",), "硬件光阴": ("硬件光阴",),
    }
    matched = set()
    for trigger, names in aliases.items():
        if trigger not in note and not any(name in note for name in names):
            continue
        matched.update(bv for bv, title in labels.items() if any(name.lower() in title for name in names))
    return matched


def explicit_selection(note: str, items: list[dict], labels: dict[str, str]) -> tuple[set[str], list[str]]:
    """Conservative episode selection; uncertain prose never removes a video."""
    note = (note or "").strip()
    if not note or note in {"无", "目前md无问题", "md无问题"}:
        return set(), []
    by_day = defaultdict(list)
    by_bv = defaultdict(list)
    for item in items:
        by_day[item["day"]].append(item)
        by_bv[item["key"].split(":")[0]].append(item)
    selected: set[str] = set()
    unresolved: list[str] = []

    # Day ranges and complete Day mentions. A partial-day phrase is handled
    # separately, and never treated as a whole completed day.
    for match in re.finditer(r"前([一二三四五六七八九十\d]+)天(?!.*大部分)", note):
        value = cn_int(match.group(1))
        for n in range(1, value + 1):
            selected.update(item["key"] for item in by_day[f"day{n:02d}"])
    for match in re.finditer(r"(?:已完成|完成|已自学)(?:[^，,；;\n]{0,12}?)第([一二三四五六七八九十\d]+)天(?:的)?(?:全部|所有)?(?:视频|课程|学习)?", note):
        value = cn_int(match.group(1))
        phrase = note[match.end():match.end() + 14]
        if re.match(r"(?:的)?(?:前|第|部分|大部分|第一集|第一个|一个|一集|\d+个|[一二三四五六七八九十]个)", phrase):
            continue
        if value:
            selected.update(item["key"] for item in by_day[f"day{value:02d}"])
    for match in re.finditer(r"第([一二三四五六七八九十\d]+)天(?:的)?前(\d+|[一二三四五六七八九十]+)个视频", note):
        day = cn_int(match.group(1))
        count = cn_int(match.group(2))
        selected.update(item["key"] for item in by_day[f"day{day:02d}"][:count])
    for match in re.finditer(r"第([一二三四五六七八九十\d]+)天(?:的)?(?:前|的前)([一二三四五六七八九十]+)个视频", note):
        day = cn_int(match.group(1))
        count = cn_int(match.group(2))
        selected.update(item["key"] for item in by_day[f"day{day:02d}"][:count])
    for match in re.finditer(r"第([一二三四五六七八九十\d]+)天(?:的)?第([一二三四五六七八九十\d]+)集", note):
        day = cn_int(match.group(1))
        index = cn_int(match.group(2))
        if 0 < index <= len(by_day[f"day{day:02d}"]):
            selected.add(by_day[f"day{day:02d}"][index - 1]["key"])
    for match in re.finditer(r"第([一二三四五六七八九十\d]+)天(?:的)?([一二三四五六七八九十\d]+)个视频", note):
        day = cn_int(match.group(1))
        count = cn_int(match.group(2))
        if count == len(by_day[f"day{day:02d}"]):
            selected.update(item["key"] for item in by_day[f"day{day:02d}"])
        else:
            unresolved.append(f"第{day}天称已完成{count}个，但该阶段共{len(by_day[f'day{day:02d}'])}个，未明确具体位置")
    two_days = re.search(r"第([一二三四五六七八九十\d]+)[，,、和与]([一二三四五六七八九十\d]+)天(?:的)?([一二三四五六七八九十\d]+)个视频", note)
    if two_days:
        first = cn_int(two_days.group(1))
        second = cn_int(two_days.group(2))
        count = cn_int(two_days.group(3))
        combined = by_day[f"day{first:02d}"] + by_day[f"day{second:02d}"]
        if count == len(combined):
            selected.update(item["key"] for item in combined)
        else:
            unresolved.append("两个学习阶段的自报数量与原MD不一致，未剔除")
    for match in re.finditer(r"第([一二三四五六七八九十\d]+)天(?:的)?第(?:一|1)个视频|第([一二三四五六七八九十\d]+)天(?:的)?第一集", note):
        word = match.group(1) or match.group(2)
        day = cn_int(word)
        if by_day[f"day{day:02d}"]:
            selected.add(by_day[f"day{day:02d}"][0]["key"])
    # Same ordinal pointer with the noun before the numeral: "第二天视频第五个".
    # An ordinal names one position, unlike a bare count such as "三个视频".
    for match in DAY_ORDINAL_LOOSE.finditer(note):
        day = cn_int(match.group(1))
        index = cn_int(match.group(2))
        if 0 < index <= len(by_day[f"day{day:02d}"]):
            selected.add(by_day[f"day{day:02d}"][index - 1]["key"])

    bvs = select_course_bvs(note, labels)
    ranges = list(re.finditer(r"[Pp](\d+)\s*(?:到|至|[-–~～])\s*[Pp]?(\d+)", note))
    singles = list(re.finditer(r"(?:看到|完成到|已完成|学到|看完|前)\s*[Pp](\d+)", note))
    if ranges or singles:
        if len(bvs) != 1 and len(by_bv) != 1:
            unresolved.append("P分集未唯一定位到合集，需指定课程作者或BV号")
        else:
            bv = next(iter(bvs or by_bv))
            for match in ranges:
                start, end = map(int, match.groups())
                if 0 < start <= end <= 1000:
                    selected.update(f"{bv}:P{n}" for n in range(start, end + 1))
            for match in singles:
                end = int(match.group(1))
                if 0 < end <= 1000:
                    selected.update(f"{bv}:P{n}" for n in range(1, end + 1))
    # A compound course needs each author's clause resolved independently.
    for clause in re.split(r"[，,；;\n]|(?:和|与)(?=[^\n]{0,15}(?:[Pp]\d|前[一二两三四五六七八九十\d]+个|第一个))", note):
        clause_bvs = select_course_bvs(clause, labels)
        if len(clause_bvs) != 1:
            continue
        bv = next(iter(clause_bvs))
        for match in re.finditer(r"[Pp](\d+)\s*(?:到|至|[-–~～])\s*[Pp]?(\d+)", clause):
            start, end = map(int, match.groups())
            if 0 < start <= end <= 1000:
                selected.update(f"{bv}:P{n}" for n in range(start, end + 1))
        for match in re.finditer(r"(?:看到|完成到|已完成|学到|看完|前)\s*[Pp](\d+)", clause):
            end = int(match.group(1))
            selected.update(f"{bv}:P{n}" for n in range(1, min(end, 1000) + 1))
        for match in re.finditer(r"[Pp](\d+)(?!\s*(?:到|至|[-–~～]))", clause):
            selected.add(f"{bv}:P{int(match.group(1))}")
        for match in re.finditer(r"前([一二两三四五六七八九十\d]+)个视频|前([一二两三四五六七八九十\d]+)集", clause):
            word = match.group(1) or match.group(2)
            count = cn_int(word)
            selected.update(f"{bv}:P{n}" for n in range(1, count + 1))
        if re.search(r"(?:第一个视频|第一视频|第一个|第一集)", clause):
            selected.add(f"{bv}:P1")
        if "已看完" in clause and not re.search(r"[Pp]\d+|前\d+|前[一二三四五六七八九十]+", clause):
            selected.update(item["key"] for item in by_bv[bv])
    if len(by_bv) == 1:
        bv = next(iter(by_bv))
        if "第一个视频" in note or "前第一个" in note:
            selected.add(f"{bv}:P1")
        for match in re.finditer(r"前([一二三四五六七八九十\d]+)个视频|前([一二三四五六七八九十\d]+)集", note):
            word = match.group(1) or match.group(2)
            count = cn_int(word)
            selected.update(f"{bv}:P{n}" for n in range(1, count + 1))
        # Section milestones number the titles themselves, e.g. "5-2之前的视频".
        # "之前" is read strictly: the milestone episode is not claimed as done.
        for match in SECTION_MILESTONE.finditer(note):
            marker = f"[{match.group(1)}-{match.group(2)}]"
            position = next((i for i, item in enumerate(items) if marker in item["title"]), None)
            if position:
                selected.update(item["key"] for item in items[:position])
        # A bare ordinal names one position in the single course: "第一视频".
        for match in re.finditer(r"(?<![天的])第([一二三四五六七八九十\d]+)(?:个)?(?:视频|集)", note):
            index = cn_int(match.group(1))
            if 0 < index <= len(items):
                selected.add(items[index - 1]["key"])
    if re.search(r"(?:已完成|完成)第一个视频(?:学习)?", note) and items:
        selected.add(items[0]["key"])
    if "大部分" in note or "部分任务" in note:
        unresolved.append("包含“大部分/部分任务”，不能确定完整集号")
    if re.search(r"(?:看到|学到)第[一二三四五六七八九十\d]+天", note):
        unresolved.append("“看到第几天”未说明当天完成到哪集，不能据此剔除")
    if not selected:
        unresolved.append("未解析出可唯一定位的完成分集")
    valid = {item["key"] for item in items}
    if bvs and all(any(key.startswith(bv + ":") for key in selected) for bv in bvs):
        unresolved = [issue for issue in unresolved if issue != "P分集未唯一定位到合集，需指定课程作者或BV号"]
    outside = selected - valid
    if outside:
        unresolved.append(f"备注涉及原选课之外的{len(outside)}集，未剔除")
    return selected & valid, unresolved


def cloud_completed(db: sqlite3.Connection, name: str, school: str, items: list[dict]) -> set[str]:
    valid = {item["key"] for item in items}
    matches = set()
    for snapshot_text, in db.execute("SELECT snapshot_json FROM student_cloud_profiles WHERE student_name=? AND school_name=?", (name, school)):
        try:
            courses = (json.loads(snapshot_text or "{}").get("progress") or {}).get("courses") or {}
        except (ValueError, TypeError):
            continue
        for key, course in courses.items():
            if "逐集个人作业" not in key and "逐集个人作业" not in str(course.get("markdown_path") or ""):
                continue
            for item in (course.get("items") or {}).values():
                if not isinstance(item, dict) or item.get("completed") is not True:
                    continue
                try:
                    episode = video_key(str(item.get("url") or ""))
                except ValueError:
                    continue
                if episode in valid:
                    matches.add(episode)
    return matches


def synth_two_course_md(student_text: str, template_text: str, rule: dict) -> str:
    """Rebuild a personal MD around a two-course pair held by a classmate.

    The student keeps her own identity block, original-form table and homework
    tail. The course-entry block and the episode schedule come from the
    template (same direction, same two replacement courses, same ranges), with
    the swap notice and evidence written in place of the template's provenance
    line. Progress reported against the retired courses is not carried over:
    the caller resolves the baseline against the OLD document and intersects
    with the new episode universe (empty for a course swap).
    """
    def idx(lines: list[str], prefix: str) -> int:
        for i, line in enumerate(lines):
            if line.startswith(prefix):
                return i
        raise ValueError(f"Section not found: {prefix}")

    head = student_text.splitlines()[:idx(student_text.splitlines(), "## 课程入口与核对依据")]
    tail = student_text.splitlines()[idx(student_text.splitlines(), "## 作业填写项"):]
    mid = template_text.splitlines()[idx(template_text.splitlines(), "## 课程入口与核对依据"):
                                     idx(template_text.splitlines(), "## 作业填写项")]
    rebuilt_mid = []
    for line in mid:
        if "原表链接/编号补正依据" in line:
            rebuilt_mid.append(f"> 换课依据：{rule['evidence']}；2026-11-02 据此重建本 MD。")
        elif line.startswith("## 课程入口与核对依据"):
            rebuilt_mid.append(line)
            rebuilt_mid.append("")
            rebuilt_mid.append(f"- 换课说明：原选课为 {rule['old']}，本人已向老师报备更换课程，原课停止学习，本 MD 不再列入原课分集。")
        else:
            rebuilt_mid.append(line)
    text = "\n".join(head + rebuilt_mid + tail)
    pages = len(re.findall(r"https?://", text))
    expected = len(re.findall(r"https?://", template_text))
    if pages != expected:
        raise ValueError(f"Two-course MD URL budget mismatch: {pages} != {expected}")
    return text


def render_continuation(original: str, remove_keys: set[str], remark: str) -> str:
    output = []
    remaining = len(parse_old_md(original)) - len(remove_keys)
    first_suggestion = math.ceil(remaining / 14)
    second_suggestion = math.ceil(2 * remaining / 14) - first_suggestion
    for index, line in enumerate(original.splitlines()):
        match = VIDEO_LINE.match(line)
        if match and f"{match.group(1).upper()}:P{int(match.group(2))}" in remove_keys:
            continue
        output.append(line)
        if index == 0:
            output.extend(["", "## 本次续学建议（可提前完成）", "",
                           f"原课程已有 {len(remove_keys)} 集按自报或云端记录纳入续学基线，本版剩余 {remaining} 集。首次领取本版的今天建议完成 {first_suggestion} 集，明天建议完成 {second_suggestion} 集；今天也可以提前完成明天或后续的内容。",
                           "每天的建议数量与超前/差额由教师后台根据实际进度滚动调整。两周内完成全部原课程分集是最终底线，实际布置日和截止日期以后台设置为准；本 MD 不指定固定日历日期。",
                           "下面保留原 Day 编号供分批提交定位，它们不是必须按当天完成的日历日。", ""])
    output.extend(["", "## 续学版本说明", "", "本文件由原个人逐集作业派生，保留原课程范围与原视频链接。已认定完成的分集由课程档案单独保存，续学从本文件列出的剩余分集继续。", f"学生进度原话：{remark or '未填写'}", "本说明不代表云端实测观看、正式提交或教师评分。"])
    note = EXTRA_NOTES.get(ident_from_remark(original, remark))
    if note:
        output.extend(["", f"教师处理说明：{note}"])
    return "\n".join(output).rstrip() + "\n"


def ident_from_remark(original: str, remark: str) -> str:
    """Recover the student id from the MD identity block, for per-student notes."""
    match = re.search(r"学员编号：([0-9A-Za-z\-]+)", original)
    return match.group(1) if match else ""


def resolve_report_baseline(items: list[dict], rule: dict) -> set[str]:
    """Turn an unambiguous sheet row into episode keys.

    ``pages`` credits explicit P numbers of one course, ``parts`` credits the
    first N episodes of each named course, ``first`` credits the first N
    episodes of the document as the student received it.
    """
    valid = {item["key"]: item for item in items}
    if "pages" in rule:
        bv = rule["bv"].upper()
        keys = {f"{bv}:P{p}" for p in rule["pages"]}
    elif "parts" in rule:
        keys = set()
        for bv, count in rule["parts"]:
            prefix = bv.upper() + ":"
            same_course = [item["key"] for item in items if item["key"].startswith(prefix)]
            keys |= set(same_course[:count])
    else:
        keys = {item["key"] for item in items[:rule["first"]]}
    unknown = keys - set(valid)
    if unknown:
        raise ValueError(f"Report baseline names episodes outside the MD: {sorted(unknown)}")
    return keys


def swap_subcourse(text: str, rule: dict) -> str:
    """Replace one course block with another, keeping the other courses intact.

    Episode count per stage is preserved, so the Day layout survives; only the
    titles, durations and links of that one course change, plus its entry line.
    """
    cache = json.loads((ROOT / rule["cache"]).read_text(encoding="utf-8"))
    by_page = {p["page"]: p for p in cache["pages"]}
    want = rule["pages"]
    missing = [p for p in want if p not in by_page]
    if missing:
        raise ValueError(f"Replacement cache lacks pages {missing}")

    old_bv, new_bv = rule["old_bv"].upper(), rule["new_bv"].upper()
    lines = text.splitlines()
    out, replaced, per_stage = [], 0, {}
    current_day = None
    stage_counts: dict[str, int] = {}

    # First pass: how many episodes of the old course sit in each Day stage.
    for line in lines:
        if line.startswith("### Day"):
            current_day = line
        row = EPISODE_ROW.match(line)
        if row and old_bv in row.group(5).upper():
            stage_counts[current_day] = stage_counts.get(current_day, 0) + 1
    if sum(stage_counts.values()) != len(want):
        raise ValueError(f"Old course has {sum(stage_counts.values())} episodes, swap expects {len(want)}")

    current_day, cursor, take = None, 0, {}
    for day, count in stage_counts.items():
        take[day] = count
    consumed = 0
    for line in lines:
        if line.startswith("### Day"):
            current_day = line
            cursor = 0
        row = EPISODE_ROW.match(line)
        if row and old_bv in row.group(5).upper():
            page = want[consumed]
            part = by_page[page]
            out.append(f"- P{page:03d} {part['part']}｜{part['duration'] // 60}:{part['duration'] % 60:02d}｜"
                       f"https://www.bilibili.com/video/{rule['new_bv_url']}/?p={page}")
            consumed += 1
            replaced += 1
            continue
        if line.startswith("- ") and "（BV" in line and old_bv in line.upper():
            span = f"P{want[0]}–P{want[-1]}"
            out.append(f"- {rule['new_title']}（{rule['new_bv_url']}）：选定 {span}，实际计入 {len(want)} 集；"
                       f"合集目录共 {len(cache['pages'])} 集。")
            continue
        out.append(line)
    if replaced != len(want):
        raise ValueError(f"Swapped {replaced} episodes, expected {len(want)}")
    text = "\n".join(out)
    note = f"- 课程更正依据：{rule['evidence']}。"
    if "课程更正依据" not in text:
        marker = "## 两周学习安排"
        text = text.replace(marker, note + "\n\n" + marker, 1)
    return text


def reorder_courses(text: str, order: list[str], evidence: str) -> str:
    """Reorder whole courses inside a personal MD per a documented request.

    The episode set and every ``?p=`` link stay untouched — display numbers
    keep their original page value so MD, cloud records and the teacher page
    keep referencing the same episode. Only the reading order of the course
    blocks (entry list + Day stages) changes; stages are re-split evenly by
    duration exactly like the originals.
    """
    lines = text.splitlines()

    def find(prefix: str, start: int = 0) -> int:
        for i in range(start, len(lines)):
            if lines[i].startswith(prefix):
                return i
        raise ValueError(f"Section not found: {prefix}")

    entry_start = find("## 课程入口与核对依据")
    sched_start = find("## 两周学习安排")
    tail_start = find("## 作业填写项")
    head, entry, tail = lines[:entry_start], lines[entry_start:sched_start], lines[tail_start:]

    pages = []
    for line in lines:
        row = EPISODE_ROW.match(line)
        if row:
            bv = re.search(r"/video/(BV[A-Za-z0-9]+)", row.group(5), re.I).group(1).upper()
            pages.append({"bv": bv, "page": int(row.group(1)), "part": row.group(2),
                          "duration": int(row.group(3)) * 60 + int(row.group(4)),
                          "url": row.group(5)})
    rank = {bv.upper(): i for i, bv in enumerate(order)}
    unknown = {p["bv"] for p in pages} - set(rank)
    if unknown:
        raise ValueError(f"Order override misses courses: {sorted(unknown)}")
    pages.sort(key=lambda p: (rank[p["bv"]], p["page"]))

    course_rows = [line for line in entry if line.startswith("- ") and ENTRY_COURSE.search(line)]

    def course_rank(line: str) -> int:
        match = ENTRY_COURSE.search(line)
        return rank.get(match.group(1).upper(), 99) if match else 99

    course_rows.sort(key=course_rank)
    filler = iter(course_rows)
    entry_out = [next(filler) if (line.startswith("- ") and ENTRY_COURSE.search(line)) else line
                 for line in entry]
    note_at = len(entry_out)
    while note_at > 0 and not entry_out[note_at - 1].strip():
        note_at -= 1
    entry_out[note_at:note_at] = [f"- 课程顺序调整：{evidence}；已按要求重排学习顺序（分集与链接不变）。"]

    out = head + entry_out + ["", "## 两周学习安排", "", ORDER_NOTE, ""]
    for index, stage in enumerate(_stage_split(pages), 1):
        minutes = sum(p["duration"] for p in stage) // 60
        out.append(f"### Day{index:02d}｜第 {index} 个学习阶段（约 {minutes} 分钟，{len(stage)} 集）")
        out.append("")
        for p in stage:
            out.append(f"- P{p['page']:03d} {p['part']}｜{p['duration'] // 60}:{p['duration'] % 60:02d}｜{p['url']}")
        out.append("")
    text = "\n".join(out + tail)
    # The client counts every https?:// URL as one task: exactly one per episode.
    if len(re.findall(r"https?://", text)) != len(pages):
        raise ValueError("Reordered MD must keep exactly one URL per episode")
    for i in range(1, len(pages)):
        if pages[i]["bv"] == pages[i - 1]["bv"] and pages[i]["page"] < pages[i - 1]["page"]:
            raise ValueError("Reorder must not break within-course page order")
    return text


def merge_baseline(by_report: set[str], by_cloud: set[str]) -> tuple[set[str], str, dict[str, str]]:
    """Merge two located baselines without letting either erase the other.

    Returns the combined keys, a summary label, and the per-episode source.
    A self-report claim wins attribution when both sources locate the same
    episode, so the two calibers stay separable downstream.
    """
    selected = by_report | by_cloud
    if by_report and by_cloud:
        label = "student_report+cloud_completed"
    elif by_report:
        label = "student_report"
    elif by_cloud:
        label = "cloud_completed"
    else:
        label = "none"
    per_episode = {key: ("student_report" if key in by_report else "cloud_completed") for key in selected}
    return selected, label, per_episode


def _stage_split(pages: list[dict], stages: int = 14) -> list[list[dict]]:
    """Split episodes into near-equal-duration study stages, like the originals."""
    total = sum(p["duration"] for p in pages)
    out: list[list[dict]] = []
    current: list[dict] = []
    for page in pages:
        current.append(page)
        if sum(p["duration"] for p in current) >= total * (len(out) + 1) / stages and len(out) < stages - 1:
            out.append(current)
            current = []
    if current:
        out.append(current)
    return out


def synth_override_md(old_text: str, override: dict) -> str:
    """Rebuild a personal MD around a replacement course.

    The student identity block, the recorded original form table and the
    homework/self-check tail are preserved verbatim. The course entry and the
    episode schedule are rebuilt from the cached collection catalogue, with the
    replacement evidence written next to the course entry.
    """
    cache = json.loads((ROOT / override["cache"]).read_text(encoding="utf-8"))
    bvid, pages = cache["bvid"], cache["pages"]
    lines = old_text.splitlines()

    def find(prefix: str, start: int = 0) -> int:
        for i in range(start, len(lines)):
            if lines[i].startswith(prefix):
                return i
        raise ValueError(f"Section not found: {prefix}")

    head = lines[:find("## 课程入口与核对依据")]
    tail = lines[find("## 作业填写项"):]
    out = list(head)
    out += ["## 课程入口与核对依据", "",
            f"- 换课说明：原选课为 {override['old']}，本人已向老师报备更换学习视频，原课停止学习，本 MD 不再列入原课分集。",
            f"- 现课程：{cache['title']}（{bvid}）：选定 P1–P{len(pages)}，实际计入 {len(pages)} 集；合集目录共 {len(pages)} 集。",
            f"- 换课依据：{override['evidence']}；2026-11-02 据此重建本 MD。",
            "",
            "## 两周学习安排", "",
            "以下 Day 只是按所选分集实际视频时长均分出的**学习阶段建议**，方便分批推进，**不是强制日期、作息要求或截止时间**。你可以完全按自己的节奏安排：白天没空就晚上做，晚上没空半夜做也可以，周末集中做也行，阶段之间可以提前或顺延——**", ""]
    for index, stage in enumerate(_stage_split(pages), 1):
        minutes = sum(p["duration"] for p in stage) // 60
        out.append(f"### Day{index:02d}｜第 {index} 个学习阶段（约 {minutes} 分钟，{len(stage)} 集）")
        out.append("")
        for page in stage:
            duration = page["duration"]
            out.append(f"- P{page['page']:03d} {page['part']}｜{duration // 60}:{duration % 60:02d}｜"
                       f"https://www.bilibili.com/video/{bvid}/?p={page['page']}")
        out.append("")
    text = "\n".join(out + tail)
    # The client counts every https?:// video URL as one task, so only the
    # episode lines may carry a URL — one per page, none in evidence prose.
    if len(re.findall(r"https?://", text)) != len(pages):
        raise ValueError("Override MD must contain exactly one URL per episode line")
    return text


def build(source_zip: Path = SOURCE_ZIP, selection_xlsx: Path = SELECTION, report_xlsx: Path = REPORT,
          cloud_db: Path = CLOUD_DB, output_dir: Path = OUTPUT) -> dict:
    roster = {str(row[0]).strip(): (str(row[2]).strip(), SCHOOL_ALIASES.get(str(row[1]).strip(), str(row[1]).strip()))
              for row in load_xlsx_rows(selection_xlsx)[1:] if row[0] and row[2]}
    reports = {(str(row[0] or "").strip().lstrip("%"), str(row[1] or "").strip()): str(row[2] or "").strip()
               for row in load_xlsx_rows(report_xlsx)[1:] if row[1]}
    output_dir.mkdir(parents=True, exist_ok=True)
    ready_dir = output_dir / "已核对候选MD"
    hold_dir = output_dir / "待核对MD"
    # Retire only generated candidates from the previous single-folder layout.
    legacy_dir = output_dir / "候选MD"
    if legacy_dir.is_dir():
        for stale in legacy_dir.glob("*_逐集个人作业_续学版.md"):
            stale.unlink()
    for directory in (ready_dir, hold_dir):
        directory.mkdir(exist_ok=True)
        # This directory contains only files generated by this builder.
        for stale in directory.glob("*_逐集个人作业_续学版.md"):
            stale.unlink()
    manifest = {"schema": 1, "source_zip": str(source_zip), "students": [], "unmatched_report_people": []}
    db = sqlite3.connect(f"file:{cloud_db.as_posix()}?mode=ro", uri=True)
    with zipfile.ZipFile(source_zip) as archive:
        original_files = [name for name in archive.namelist() if name.startswith("01_学生个人MD/") and name.endswith(".md")]
        if len(original_files) != 79 or len(roster) != 79:
            raise ValueError(f"Expected 79 original MD and roster: {len(original_files)}, {len(roster)}")
        for filename in original_files:
            ident = Path(filename).name.split("_", 1)[0]
            name, school = roster[ident]
            source_md = archive.read(filename).decode("utf-8-sig")
            override = COURSE_OVERRIDES.get(ident)
            two_rule = TWO_COURSE_REBUILDS.get(ident)
            order_override = COURSE_ORDER_OVERRIDES.get(ident)
            # A documented course replacement swaps the episode universe; the
            # identity block, original-form table and tail template survive.
            original = synth_override_md(source_md, override) if override else source_md
            # Baselines are parsed against the order the student actually
            # holds: "前53集" style remarks refer to the distributed document,
            # not to a post-reorder reading order. Reordering therefore happens
            # strictly AFTER the baseline is located (see below).
            items = parse_old_md(original)
            remark = reports.get((school, name), "")
            if two_rule and not override:
                # Progress she reported was earned on the RETIRED courses, so
                # the baseline is located against the OLD document and then
                # intersected with the new episode universe — empty for a
                # course swap, which is the documented swap semantics.
                tpl_ident = two_rule["template"]
                tpl_name, _ = roster[tpl_ident]
                template_md = archive.read(f"01_学生个人MD/{tpl_ident}_{tpl_name}_逐集个人作业.md").decode("utf-8-sig")
                old_items = parse_old_md(source_md)
                by_report_old, issues = explicit_selection(remark, old_items, course_labels(source_md, old_items))
                by_report = by_report_old & {i["key"] for i in parse_old_md(
                    synth_two_course_md(source_md, template_md, two_rule))}
                original = synth_two_course_md(source_md, template_md, two_rule)
                items = parse_old_md(original)
            else:
                by_report, issues = explicit_selection(remark, items, course_labels(original, items))
            by_cloud = cloud_completed(db, name, school, items)
            # Both sources identify episodes that are already done. A clear
            # self-report must not erase episodes the cloud snapshot locates,
            # and an unclear one still gets the cloud lookup rule 2 requires.
            selected, source, per_episode_source = merge_baseline(by_report, by_cloud)
            # The sheet is authoritative for unambiguous rows: credit what it
            # actually names, without letting it erase cloud-verified episodes.
            report_rule = REPORT_BASELINE_OVERRIDES.get(ident)
            sheet_credit = None
            if report_rule:
                extra = resolve_report_baseline(items, report_rule)
                if extra - selected:
                    selected = selected | extra
                    source = "student_report" if source == "none" else (
                        source if "student_report" in source else f"student_report+{source}")
                    per_episode_source.update({k: "student_report" for k in extra})
                    # A row that names its episodes is resolved, not ambiguous.
                    issues = [i for i in issues if "未解析出可唯一定位的完成分集" not in i]
                    sheet_credit = {"count": len(extra), "evidence": report_rule["evidence"]}
            swap = SUBCOURSE_SWAPS.get(ident)
            if swap and not override:
                original = swap_subcourse(original, swap)
                items = parse_old_md(original)
            if order_override and not override:
                original = reorder_courses(original, order_override["order"], order_override["evidence"])
                items = parse_old_md(original)
            old_name = Path(filename).name
            new_name = old_name.replace("_逐集个人作业.md", "_逐集个人作业_续学版.md")
            direction_match = re.search(r"方向：([^\n]+)", original)
            direction = direction_match.group(1).strip() if direction_match else ""
            group = "电子学习小组" if direction.startswith(("E1", "E2", "电子")) else "计算机学习小组"
            if selected:
                candidate = render_continuation(original, selected, remark)
                if len(parse_old_md(candidate)) != len(items) - len(selected):
                    raise ValueError(f"Episode mismatch: {name}")
                # Cloud snapshot is hard evidence, and so is a sheet row that
                # names its episodes. Either one resolves an ambiguous remark
                # instead of blocking distribution.
                cloud_resolved = bool(by_cloud)
                sheet_resolved = bool(sheet_credit)
                effective_issues = list(issues)
                if cloud_resolved and issues:
                    effective_issues.append(
                        f"自报备注存在歧义，已按云端记录认定基线（{len(by_cloud)}集来自云端）")
                if sheet_resolved:
                    effective_issues.append(
                        f"已按《视频自学进度统计表》{sheet_credit['evidence']}认定 {sheet_credit['count']} 集")
                target_dir = ready_dir if (cloud_resolved or sheet_resolved or not issues) else hold_dir
                (target_dir / new_name).write_text(candidate, encoding="utf-8")
            elif override or two_rule or order_override:
                # A replacement course supersedes the original MD even when
                # nothing is located as done; so does a documented order
                # change — the student must receive the adjusted document.
                candidate = render_continuation(original, set(), remark)
                if len(parse_old_md(candidate)) != len(items):
                    raise ValueError(f"Episode mismatch: {name}")
                (ready_dir / new_name).write_text(candidate, encoding="utf-8")
                effective_issues = list(issues)
            else:
                effective_issues = list(issues)
            key = f"{ident}:{hashlib.sha256((ident + old_name).encode()).hexdigest()[:12]}"
            rebuilt = bool(selected or override or two_rule or order_override)
            record = {"student_id": ident, "name": name, "school": school, "group": group,
                "lineage_id": key, "original_md": old_name, "continuation_md": new_name if rebuilt else None,
                "candidate_status": "review_required" if (selected and issues and not by_cloud
                                                           and not sheet_credit) else
                                    ("ready" if rebuilt else "unchanged"),
                "source_remark": remark, "basis": source, "target_count": len(items), "baseline_count": len(selected),
                "remaining_count": len(items) - len(selected),
                "review_required": bool(issues and not by_cloud and not override and not two_rule),
                "issues": effective_issues,
                "course_override": ({**override, "superseded_md": old_name} if override else None),
                "two_course_rebuild": ({"template": two_rule["template"], "old": two_rule["old"],
                                        "evidence": two_rule["evidence"]} if two_rule else None),
                "course_order_override": (
                    {"order": order_override["order"], "evidence": order_override["evidence"]}
                    if order_override else None),
                "sheet_baseline_credit": sheet_credit,
                "episodes": [{"key": item["key"], "url": item["url"], "day": item["day"],
                              "baseline_source": per_episode_source.get(item["key"], ""),
                              "remaining": item["key"] not in selected}
                             for item in items]}
            manifest["students"].append(record)
    db.close()
    matched = {(item["school"], item["name"]) for item in manifest["students"]}
    manifest["unmatched_report_people"] = [{"school": school, "name": name, "remark": remark}
                                            for (school, name), remark in reports.items() if (school, name) not in matched]
    (output_dir / "课程谱系映射.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 个人逐集续学 MD 核对", "", "候选 MD 仅供核对，尚未下发或同步云端。原作业与原回执保持不变。", "",
             f"原选课人数：{len(manifest['students'])}。自报表未匹配：{len(manifest['unmatched_report_people'])}。", ""]
    for row in manifest["students"]:
        line = f"- {row['student_id']} {row['name']}（{row['school']}）：原{row['target_count']}集；基线{row['baseline_count']}集（{row['basis']}）；续学{row['remaining_count']}集。备注：{row['source_remark'] or '未填写'}。"
        if row.get("course_override"):
            line += f" [换课重建：{row['course_override']['old']} → {row['course_override']['bvid']}，原MD作废]"
        if row.get("two_course_rebuild"):
            line += " [双课换课重建：原MD作废，按同学模板重建，详见 MD 内换课依据]"
        if row["issues"]:
            line += " 待核对：" + "；".join(row["issues"])
        lines.append(line)
    (output_dir / "逐人核对清单.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    package = output_dir / "个人逐集续学MD_候选包_20261101.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(output_dir / "课程谱系映射.json", "课程谱系映射.json")
        archive.write(output_dir / "逐人核对清单.md", "逐人核对清单.md")
        if (output_dir / "使用与核对说明.md").is_file():
            archive.write(output_dir / "使用与核对说明.md", "使用与核对说明.md")
        if (output_dir / "云端新旧版合并预览.json").is_file():
            archive.write(output_dir / "云端新旧版合并预览.json", "云端新旧版合并预览.json")
        archive.write(source_zip, "原版个人作业MD汇总_逐集版_20261030.zip")
        archive.write(selection_xlsx, "原始资料/课程选择.xlsx")
        archive.write(report_xlsx, "原始资料/视频自学进度统计表.xlsx")
        for directory in (ready_dir, hold_dir):
            for path in sorted(directory.glob("*.md")):
                archive.write(path, f"{directory.name}/{path.name}")
    return manifest


if __name__ == "__main__":
    result = build()
    print(json.dumps({"students": len(result["students"]), "baseline": sum(x["baseline_count"] for x in result["students"]),
                      "review_required": sum(x["review_required"] for x in result["students"]),
                      "unchanged": sum(x["candidate_status"] == "unchanged" for x in result["students"]),
                      "course_override": sum(1 for x in result["students"] if x.get("course_override")),
                      "output": str(OUTPUT)}, ensure_ascii=False))
