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
CLOUD_DB = ROOT / "studycheck-lineage-review-final-20261101.sqlite3"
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
    return "\n".join(output).rstrip() + "\n"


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
            # A documented course replacement swaps the episode universe; the
            # identity block, original-form table and tail template survive.
            original = synth_override_md(source_md, override) if override else source_md
            items = parse_old_md(original)
            remark = reports.get((school, name), "")
            by_report, issues = explicit_selection(remark, items, course_labels(original, items))
            by_cloud = cloud_completed(db, name, school, items)
            # Both sources identify episodes that are already done. A clear
            # self-report must not erase episodes the cloud snapshot locates,
            # and an unclear one still gets the cloud lookup rule 2 requires.
            selected, source, per_episode_source = merge_baseline(by_report, by_cloud)
            old_name = Path(filename).name
            new_name = old_name.replace("_逐集个人作业.md", "_逐集个人作业_续学版.md")
            direction_match = re.search(r"方向：([^\n]+)", original)
            direction = direction_match.group(1).strip() if direction_match else ""
            group = "电子学习小组" if direction.startswith(("E1", "E2", "电子")) else "计算机学习小组"
            if selected:
                candidate = render_continuation(original, selected, remark)
                if len(parse_old_md(candidate)) != len(items) - len(selected):
                    raise ValueError(f"Episode mismatch: {name}")
                # Cloud snapshot is hard evidence. When cloud records locate
                # completed episodes, an ambiguous self-report remark must not
                # block distribution — fall back to the cloud-verified baseline.
                cloud_resolved = bool(by_cloud)
                effective_issues = list(issues)
                if cloud_resolved and issues:
                    effective_issues.append(
                        f"自报备注存在歧义，已按云端记录认定基线（{len(by_cloud)}集来自云端）")
                target_dir = ready_dir if cloud_resolved or not issues else hold_dir
                (target_dir / new_name).write_text(candidate, encoding="utf-8")
            elif override:
                # The replacement course supersedes the original MD even when
                # nothing is located as done; the student must receive the
                # rebuilt assignment document, not the retired course file.
                candidate = render_continuation(original, set(), remark)
                if len(parse_old_md(candidate)) != len(items):
                    raise ValueError(f"Episode mismatch: {name}")
                (ready_dir / new_name).write_text(candidate, encoding="utf-8")
                effective_issues = list(issues)
            else:
                effective_issues = list(issues)
            key = f"{ident}:{hashlib.sha256((ident + old_name).encode()).hexdigest()[:12]}"
            manifest["students"].append({"student_id": ident, "name": name, "school": school, "group": group,
                "lineage_id": key, "original_md": old_name, "continuation_md": new_name if (selected or override) else None,
                "candidate_status": "review_required" if (selected and issues and not by_cloud) else
                                    ("ready" if (selected or override) else "unchanged"),
                "source_remark": remark, "basis": source, "target_count": len(items), "baseline_count": len(selected),
                "remaining_count": len(items) - len(selected),
                "review_required": bool(issues and not by_cloud and not override),
                "issues": effective_issues,
                "course_override": ({**override, "superseded_md": old_name} if override else None),
                "episodes": [{"key": item["key"], "url": item["url"], "day": item["day"],
                              "baseline_source": per_episode_source.get(item["key"], ""),
                              "remaining": item["key"] not in selected}
                             for item in items]})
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
