from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from learning import md_spec
from learning import video_items
from storage import runtime_utils


VIDEO_LINK_HOSTS = (
    "bilibili.com",
    "b23.tv",
    "douyin.com",
    "iesdouyin.com",
)

# 「完整课程册 / 归档 md」判定阈值：单卡 md 正常只有 1~10 个视频，
# 超过这些阈值说明用户导入的很可能是整本课程册，而不是一张任务卡。
LARGE_VIDEO_LINK_THRESHOLD = 40
LARGE_MARKDOWN_BYTES = 200_000
ARCHIVE_MIN_CARDS = 5

# PDF 转 md 会残留 \x00 之类的控制字符（V10 里「没有安装先看安装教程」那张卡就有），
# 它会跟着标题进任务名、文件夹名和界面，出现在路径里就直接是乱码/非法字符。
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_display_text(value: Any) -> str:
    """清掉控制字符并压平空白，得到可安全显示的标题文本。"""
    text = _CONTROL_CHARS_RE.sub("", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()

TASK_SECTION_KEYWORDS = (
    "学习目标",
    "学习材料",
    "必做任务",
    "作业",
    "任务要求",
    "任务说明",
    "考核要求",
    "提交要求",
    "评分标准",
    "作业问题",
    "填写项",
)

ARCHIVE_CARD_RE = re.compile(r"^\s*([A-Z]{1,3})(\d{2,3})\s*/\s*(.+?)\s*$")
ARCHIVE_INDEX_ROW_RE = re.compile(r"^\s*[A-Z]\d{2}\s*/\s*\d+\s+L\d{3}")

# 抖音只有「作品页」可以直接当学习任务：/video/<15–20 位数字> 或 /note/<合法 id>。
# 旧实现只校验 host，于是 md 里「链接形态 https://www.douyin.com/video/<19位ID>」
# 这种说明性占位行也被当成一条任务导入（200 条 md 变成 201 条，多出
# `Video001_链接形态…` 垃圾目录）。这里把「卡片内的 /video/ 作品页」定为唯一合法形态。
DOUYIN_ITEM_PATH_RE = re.compile(r"^/(?:video|note)/(\d{15,20})/?$")
DOUYIN_HOSTS = ("douyin.com", "iesdouyin.com")

# 课程册里的「真正学习日」标记：``Day01`` / ``Day 1`` / ``第1天`` / ``第一天``。
# 注意不能匹配卡片标题里的「第1节/第一课/第X讲」，否则整本课程册会被随机拆到
# 124/9/1/1/44 这种虚假天数里，导致某一天塞进上百个视频。
ARCHIVE_DAY_MARKER_RE = re.compile(
    r"^\s{0,3}(?:#{1,6}\s*)?(?:Day\s*0*(\d{1,3})|第\s*0*(\d{1,3})\s*[天日])(?!\s*[讲课节])",
    re.IGNORECASE,
)
ARCHIVE_META_RE = re.compile(
    r"^\s*(?P<topic>[^｜|]{0,40})[｜|](?P<series>[^｜|]{0,40})[｜|]"
    r"(?P<position>[^｜|]{0,40})[｜|](?P<duration>\d{2}:\d{2}:\d{2})[｜|](?P<author>.+?)\s*$"
)
ARCHIVE_TIME_RE = re.compile(r"\d{2}:\d{2}:\d{2}")
# 元信息行的分隔符与「纯时长段」判定，供 _parse_meta_line 在不依赖段位时定位时长。
ARCHIVE_SEP_RE = re.compile(r"[｜|]")
ARCHIVE_DURATION_TOKEN_RE = re.compile(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}$")

# md 解析口径版本（单一真源）。任何会影响 task_config 里「时长 / 观看门槛 /
# 卡集合」的解析变化都必须 +1：
#   3 = 元信息行不再依赖段位（V11 的时长在第 3 段也能取到）+ 候选备用卡打 optional
# 难度分档（SC-43）只给卡加 difficulty 元数据，不动时长/门槛/卡集合，故不 +1。
# runtime_context.load_valid_task_config_cache 用它让旧缓存失效，
# 于是升级后第一次打开就会重新解析成正确值——**学习记录不受影响**，
# 重解析只重建 task_config 与 item 上的度量字段，不碰答案/附件/自查结论。
MD_PARSER_VERSION = 3
ARCHIVE_HOMEWORK_RE = re.compile(r"^\s*作业\s*([12])\s*[｜|：:]\s*(.*)$")
ARCHIVE_QUESTION_RE = re.compile(r"^\s*([123])\s*[.、)]\s*(.+)$")
ARCHIVE_WEEKDAY_RE = re.compile(r"观看[：:]\s*([1-4])\s*/\s*周([一二三四五六])")
_ARCHIVE_STOP_PREFIXES = (
    "本页专属验收点",
    "专属验收点",
    "本卡评价条件",
    "观看后回答",
    "实践作业",
    "免费/可达核验",
    "题目依据",
    "阅读与情境",
    "教师阅读材料",
    "本条情境",
    "公开简介范围",
    "不及格",
)
_ARCHIVE_RUBRIC_HEAD_RE = re.compile(
    r"^(?:评\s*价\s*[：:｜|\s]|等级\s*.{0,8}评价条件|[ABC]\s*[（(]\s*\d{1,3}\s*[-—–~～至])"
)


def _host_matches(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def douyin_url_problem(url: str) -> str:
    """抖音链接合法性。返回空串 = 合法作品页；否则返回中文原因。

    合法形态只有 ``/video/<15–20 位数字>`` 与 ``/note/<合法 id>``；
    md 里的「链接形态 https://www.douyin.com/video/<19位ID>」这类说明性/占位
    写法必须被拦下，不能生成任务（否则会多导入一条垃圾任务）。
    """
    text = str(url or "").strip()
    if not text:
        return "链接为空"
    try:
        parsed = urlparse(text)
        host = str(parsed.hostname or "").lower()
        path = str(parsed.path or "")
    except Exception:
        return "链接无法解析"
    if not _host_matches(host, DOUYIN_HOSTS):
        return ""
    if DOUYIN_ITEM_PATH_RE.match(path):
        return ""
    if "/video/" in path:
        return "抖音视频链接缺少作品 ID（应为 /video/<15–20 位数字>）"
    if "/note/" in path:
        return "抖音图文链接缺少作品 ID（应为 /note/<合法 id>）"
    return "不是抖音作品页（需 /video/ 或 /note/ 作品链接）"


def douyin_item_id(url: str) -> str:
    """取抖音作品 id（非作品页返回空串）。"""
    try:
        path = str(urlparse(str(url or "")).path or "")
    except Exception:
        return ""
    match = DOUYIN_ITEM_PATH_RE.match(path)
    return match.group(1) if match else ""


def _ensure_scheme(url: str) -> str:
    """无 scheme 的链接（``www.bilibili.com/...``）补上 https://，方便 urlparse 认出 host。

    md 里偶尔手写省略 ``https://``，直接 urlparse 会把整串当 path、hostname=None，
    于是这条链接被静默跳过。补齐 scheme 后按正常链接处理。
    """
    text = str(url or "").strip()
    if text and "://" not in text:
        return "https://" + text
    return text


def _url_dedup_key(url: str) -> str:
    """URL 去重的规范化键：同一视频的 ``https/http``、host 大小写、尾斜杠 6 种写法归一成一个 key。

    **只用于去重判断**，不改变 ``learning_video_id(url)``（那是 sha1(精确字符串)，
    改了会让存量学生的进度对不上）。所以这里是「导入时别把同一视频拆成多条任务」，
    而不是「把不同写法合并成同一个 id」。

    保留 query（``?p=1`` 和 ``?p=2`` 是不同分 P，不能合并）。
    """
    text = _ensure_scheme(url)
    if not text:
        return ""
    try:
        parsed = urlparse(text)
        # scheme 归一：http/https 指向同一资源（平台会 301 到 https），不再区分。
        scheme = "https" if str(parsed.scheme or "").lower() in {"http", "https"} else str(parsed.scheme or "").lower()
        host = str(parsed.hostname or "").lower()
        path = str(parsed.path or "").rstrip("/")
        query = str(parsed.query or "")
    except Exception:
        return text
    return f"{scheme}://{host}{path}{('?' + query) if query else ''}"


def is_supported_video_url(url: str) -> bool:
    """是否可作为学习任务链接：支持的平台 + 平台内必须是作品页。"""
    text = _ensure_scheme(url)
    if not text:
        return False
    try:
        host = str(urlparse(text).hostname or "").lower()
    except Exception:
        return False
    if not _host_matches(host, VIDEO_LINK_HOSTS):
        return False
    return not douyin_url_problem(text)


def collect_invalid_video_urls(markdown_path: Path) -> list[dict[str, Any]]:
    """列出 md 里「看起来想当视频任务、但链接形态不合法」的条目（导入期拦截）。"""
    try:
        text = runtime_utils.read_text_smart(markdown_path)
    except Exception:
        return []
    invalid: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, line in enumerate(text.splitlines(), start=1):
        # 选课表导出的多条网址有时以中文分号相连，甚至直接拼接下一条
        # ``https://``。逐条截断，避免把整串当成一个无法播放的 URL。
        # 终止符里的「)）」是 Markdown 链接 ``[标题](url)`` 的收尾括号：
        # 漏掉它会把 ``url)（时长 23:06）`` 的 ``)（时长`` 一起吞进 URL
        # （2026-11-04 真实导入续学 md 时抓到）。视频平台 URL 内不会出现
        # 合法的半角/全角右括号，截断安全。
        for raw_url in re.findall(r"https?://.*?(?=https?://|[\s<>\]\"'`，。;；、)）]|$)", line):
            url = raw_url.strip().rstrip(").,，。;；、）")
            if not url:
                continue
            try:
                host = str(urlparse(url).hostname or "").lower()
            except Exception:
                continue
            if not _host_matches(host, VIDEO_LINK_HOSTS):
                continue
            if is_supported_video_url(url):
                continue
            reason = douyin_url_problem(url) or "不是可下载的作品页"
            if url in seen:
                continue
            seen.add(url)
            invalid.append({"url": url, "reason": reason, "line": index})
    return invalid


def extract_video_items(markdown_path: Path) -> list[dict[str, Any]]:
    """把 md 解析成视频任务列表。

    识别口径（D3）：
    - 若 md 是「卡片册」（每张卡以行首 ``DY###`` / ``L###`` 等编号开头），
      **只**取卡片块内的作品链接，一块一条任务；散落在正文/说明行里的 URL
      不再被当成任务（旧实现「抓到 URL 就算一条」，200 条 md 多导 1 条垃圾任务）；
    - 链接必须是平台作品页（抖音 ``/video/<15–20 位数字>`` 或 ``/note/<id>``），
      否则交给 ``collect_invalid_video_urls`` 统计并在导入摘要里列出。
    """
    cards = extract_archive_cards(markdown_path)
    card_items = _items_from_archive_cards(cards)
    if card_items:
        return card_items
    text = runtime_utils.read_text_smart(markdown_path)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    default_day = video_items.detect_day_from_name(markdown_path.stem)
    current_day_key = default_day[0] if default_day else "day01"
    current_day_label = default_day[1] if default_day else video_items.day_label(current_day_key)
    for line in text.splitlines():
        detected_day = video_items.detect_day_from_line(line)
        if detected_day:
            current_day_key, current_day_label = detected_day
        for raw_url in re.findall(r"https?://.*?(?=https?://|[\s<>\]\"'`，。;；、)）]|$)", line):
            url = raw_url.strip().rstrip(").,，。;；、）")
            if not is_supported_video_url(url):
                continue
            dedup_key = _url_dedup_key(url)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            title = video_items.line_title_from_video_url(line, url, len(items) + 1)
            items.append(
                {
                    "url": url,
                    "day_key": current_day_key,
                    "day_label": current_day_label,
                    "title": title,
                    "video_number": video_items.video_number_from_text(title, len(items) + 1),
                }
            )
    return items


def _items_from_archive_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """卡片册 → 任务列表（一张卡一条，标题用卡标题）。"""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for card in cards:
        if not isinstance(card, dict) or card.get("optional"):
            continue
        for url in card.get("urls") or []:
            text = str(url or "").strip()
            dedup_key = _url_dedup_key(text)
            if not text or dedup_key in seen:
                continue
            seen.add(dedup_key)
            title = str(card.get("title") or "").strip() or f"作业卡 {card.get('card_id') or len(items) + 1}"
            items.append(
                {
                    "url": text,
                    "day_key": str(card.get("day_key") or ""),
                    "day_label": str(card.get("day_label") or ""),
                    "title": clean_display_text(title)[:120],
                    "video_number": len(items) + 1,
                    "card_id": str(card.get("card_id") or ""),
                    "card_number": int(card.get("card_number") or 0),
                }
            )
    return items


def extract_video_links(markdown_path: Path) -> list[str]:
    return [item["url"] for item in extract_video_items(markdown_path)]


def _classified_urls(line: str) -> list[tuple[str, bool]]:
    """Return ``(url, supported)`` pairs found on one line."""
    pairs: list[tuple[str, bool]] = []
    for raw_url in re.findall(r"https?://.*?(?=https?://|[\s<>\]\"'`，。;；、)）]|$)", line):
        url = raw_url.strip().rstrip(").,，。;；、）")
        if not url:
            continue
        pairs.append((url, is_supported_video_url(url)))
    return pairs


def _is_collection_page(url: str) -> bool:
    """课程合集/空间页不是单个视频，不能当作可下载任务。"""
    try:
        host = str(urlparse(str(url)).hostname or "").lower()
        path = str(urlparse(str(url)).path or "")
    except Exception:
        return False
    if host == "space.bilibili.com" or host.endswith(".space.bilibili.com"):
        return True
    return "/lists/" in path and "video/" not in path


def _exclusion_reason(block_lines: list[str], url_index: int) -> str:
    """Read the reason text around an excluded video link (排除记录 / 收费等)."""
    window = block_lines[max(0, url_index - 2): url_index + 3]
    for line in window:
        text = line.strip()
        if not text:
            continue
        if text.startswith("排除"):
            return text[2:].lstrip("：: ")[:120] or "该链接已被原文件排除"
        if "收费" in text and ("删除" in text or "排除" in text):
            return text[:120]
    return ""


def _join_continuation(lines: list[str], start: int) -> tuple[str, int]:
    """Join a wrapped paragraph: lines until a section break / next marker."""
    parts = [lines[start].strip()]
    index = start + 1
    while index < len(lines):
        candidate = lines[index].strip()
        if not candidate:
            break
        if candidate.startswith(_ARCHIVE_STOP_PREFIXES) or _ARCHIVE_RUBRIC_HEAD_RE.match(candidate) or ARCHIVE_HOMEWORK_RE.match(candidate):
            break
        if candidate.startswith("<!--") or candidate.startswith("#"):
            break
        if ARCHIVE_META_RE.match(candidate) or ARCHIVE_TIME_RE.fullmatch(candidate) or ARCHIVE_CARD_RE.match(candidate):
            break
        if ARCHIVE_QUESTION_RE.match(candidate):
            break
        if any(_classified_urls(candidate)):
            break
        parts.append(candidate)
        index += 1
    return re.sub(r"\s+", " ", "".join(parts)).strip(), index


# ── 逐集作业卡（个人逐集续学 md）─────────────────────────────────────────────
# 形态（2026-11-04 四位学生续学 md）：
#   ``### T001｜P016 3.7 [串口]封装常用功能``      —— 卡头（任务号 + 分集号 + 标题）
#   ``- [P016 3.7 [串口]封装常用功能](url)（时长 23:06）``  —— 视频行（Markdown 链接）
#   ``- 题目：……``                                  —— 本集题目
#   ``<!--STUDYCHECK_EVAL_V1:base64url-->``          —— 可选隐藏评分块（参考要点 + 评分标准）
# 这些卡要进入「每集一个题目 + 每集一份评分口径」，否则 Codex 自查看不到本集该答什么。
EPISODE_CARD_HEADING_RE = re.compile(
    r"^\s{0,3}#{2,4}\s*(T\d{3})\s*[｜|]\s*(P\d{3})\s*(.*?)\s*$"
)
EPISODE_VIDEO_LINE_RE = re.compile(
    r"^\s*[-*+]?\s*\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\((https?://[^)\s]+)"
)
EPISODE_QUESTION_RE = re.compile(r"^\s*[-*+]?\s*题目\s*[：:]\s*(.+?)\s*$")
EVAL_BLOCK_RE = re.compile(r"<!--\s*STUDYCHECK_EVAL_V1:([A-Za-z0-9_\-=]+)\s*-->")
# 现役续学 md 的分集行（学生现在用的那份包）：``- P027 标题｜30:09｜https://…``
EPISODE_PLAIN_LINE_RE = re.compile(
    r"^\s*-\s+(?P<page>P\d{3})\s+(?P<title>.+?)｜(?P<dur>.+?)｜(?P<url>https?://\S+)\s*$"
)
EPISODE_ANSWER_TAG_RE = re.compile(r"STUDENT_ANSWER_(?:START|END):(T\d{3})")
# 卡片形态的链接行尾部常带「（时长 23:06）」；裸 URL 形态的时长写在分集行中间。
EPISODE_INLINE_DURATION_RE = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})")

# ── 难度分档（SC-43，2026-12-01）─────────────────────────────────────────
# 档位与说明与前端难度选择器（03_前端/web_ui_probe/app.js 的 DIFFICULTY_LEVELS）
# 同一套：A 基础巩固 / B 进阶提升 / C 挑战冲刺；前端用 data-difficulty + localStorage
# 存「学生当前选的档位」，这里解析的是「MD 里每集标的档位」，两者同名不同层。
DIFFICULTY_LEVELS = {
    "A": {"label": "A 档", "desc": "基础巩固：按任务顺序完成即可，适合打好基础。"},
    "B": {"label": "B 档", "desc": "进阶提升：需要理解知识点并能迁移应用。"},
    "C": {"label": "C 档", "desc": "挑战冲刺：综合多个知识点，鼓励拓展与探究。"},
}
DIFFICULTY_ORDER = ("A", "B", "C")
# 档位行：卡内一行 ``- 难度：B``。全角/半角冒号、大小写、尾部「档/级」都接受；
# 值不是 A/B/C（如 ``- 难度：D``）时正则仍命中，由 normalize_difficulty 判为无效。
DIFFICULTY_LINE_RE = re.compile(r"^\s*[-*+]?\s*难度\s*[：:]\s*([A-Za-z])\s*(?:档|级)?\s*$")


def normalize_difficulty(value: Any) -> str | None:
    """把任意写法归一成档位 ``A``/``B``/``C``；认不出返回 None（= 未分档）。

    接受 ``B`` / ``b`` / ``B 档`` / ``B级``；``D`` / ``基础`` / 空值一律 None。
    与后端 ``dashboard/md_library.py``、``learning/md_spec.py`` 里的同名口径一致，
    改动须三处同步（后端不 import 前端解析器，见 md_library.py 顶注）。
    """
    text = re.sub(r"\s+", "", str(value or "")).upper()
    text = text.rstrip("档级")
    if len(text) == 1 and text in DIFFICULTY_LEVELS:
        return text
    return None


def parse_difficulty_line(line: str) -> str | None:
    """解析一行档位行；不是档位行或值非法都返回 None（不让导入失败）。"""
    match = DIFFICULTY_LINE_RE.match(str(line or ""))
    if not match:
        return None
    return normalize_difficulty(match.group(1))


def difficulty_summary(cards: list[dict[str, Any]] | None) -> dict[str, int]:
    """统计一组卡的档位分布；没有档位行的卡计入 ``ungraded``（未分档）。"""
    summary = {"A": 0, "B": 0, "C": 0, "ungraded": 0}
    for card in cards or []:
        level = normalize_difficulty((card or {}).get("difficulty"))
        summary[level if level else "ungraded"] += 1
    return summary


def content_hash(cards: list[dict[str, Any]] | None) -> str:
    """一组卡的内容摘要（sha256 hex）：集号、链接、时长、题面、**档位**。

    档位算进哈希：同一份 MD 只改某集档位，摘要必变；老 MD（无档位行）的卡
    difficulty 为 None，摘要按 ``null`` 计，与改动前同一批卡算出的值一致
    （本函数是新增的，SC-43-1 的“老 MD 一致”指导入行为，见基线对照）。
    题面只取去首尾空白后的文本；卡按（集号，链接）排序，与文件顺序无关。
    """
    rows: list[dict[str, Any]] = []
    for card in cards or []:
        card = card or {}
        urls = [str(url) for url in (card.get("urls") or []) if str(url).strip()]
        questions = [
            str(entry.get("text") or "").strip()
            for entry in (card.get("questions") or [])
            if str(entry.get("text") or "").strip()
        ]
        seconds = int(card.get("duration_seconds") or 0)
        if not seconds:
            seconds = parse_duration_text(str(card.get("duration") or ""))
        rows.append(
            {
                "label": str(card.get("episode_label") or card.get("card_id") or ""),
                "url": urls[0] if urls else "",
                "duration_seconds": seconds,
                "questions": questions,
                "difficulty": normalize_difficulty(card.get("difficulty")),
            }
        )
    rows.sort(key=lambda row: (row["label"], row["url"]))
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def parse_duration_text(text: str) -> int:
    """把 ``00:18:57`` / ``30:09`` / ``6:29`` 解析成秒；解析不了返回 0。

    观看门槛必须等于这一集的真实时长（见 ``workflows.task_config_generate``），
    所以解析分集行时长用的是同一套口径，不能各写各的。
    """
    match = EPISODE_INLINE_DURATION_RE.search(str(text or ""))
    if not match:
        return 0
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    # 分钟/秒必须 < 60：``00:60:00`` / ``00:00:60`` 这类手误写出的非法时长会污染
    # 观看门槛分母（60 分钟的卡要看到 51 分钟才达标），直接按 0 处理。
    if minutes >= 60 or seconds >= 60:
        return 0
    return hours * 3600 + minutes * 60 + seconds


def decode_eval_payload(encoded: str) -> dict[str, Any]:
    """解码隐藏评分块（Base64URL 的 JSON）；坏数据返回空 dict，不让导入失败。"""
    text = str(encoded or "").strip()
    if not text:
        return {}
    try:
        padding = "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(text + padding)
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def extract_md_spec(markdown_path: Path) -> dict[str, Any]:
    """读出 md 里的隐藏规格块 ``STUDYCHECK_MD_SPEC``（可选；没有或坏了返回 {}）。

    规格块记录生成端的真实意图（集数/URL/时长/题面摘要），导入期拿它跟本地解析
    结果对账，防止「A 集的题挂到 B 集」和「短片退化成 1200 秒门槛」。
    """
    try:
        text = runtime_utils.read_text_smart(markdown_path)
    except Exception:
        return {}
    return md_spec.find_spec(text)


def extract_episode_cards(markdown_path: Path) -> list[dict[str, Any]]:
    """解析「逐集作业卡」形态的 md：每张卡一集、一道题、可带隐藏评分口径。

    与 ``extract_archive_cards``（PDF 转写的课程册）不同，这里是**老师逐集布置**
    的作业卡：题面直接写在分集下面，评分口径以隐藏块形式附在卡尾。

    支持两种分集行（2026-11-04）：

    * 现役续学 md 的裸 URL 形态：``- P027 标题｜30:09｜https://…``（学生现在用的包）
    * 卡片形态：``### T001｜P016 标题`` + ``- [标题](url)（时长 23:06）``
    """
    try:
        text = runtime_utils.read_text_smart(markdown_path)
    except Exception:
        return []
    lines = text.splitlines()
    cards: list[dict[str, Any]] = []

    # 形态一：现役续学 md 的裸 URL 分集行
    for index, line in enumerate(lines):
        plain = EPISODE_PLAIN_LINE_RE.match(line)
        if not plain:
            continue
        url = plain.group("url").strip()
        question = ""
        task_id = ""
        difficulty: str | None = None
        eval_payload: dict[str, Any] = {}
        for follow in lines[index + 1: index + 12]:
            if EPISODE_PLAIN_LINE_RE.match(follow) or follow.startswith("### "):
                break
            question_match = EPISODE_QUESTION_RE.match(follow)
            if question_match and not question:
                question = question_match.group(1).strip()
            level = parse_difficulty_line(follow)
            if level and not difficulty:
                difficulty = level
            tag_match = EPISODE_ANSWER_TAG_RE.search(follow)
            if tag_match and not task_id:
                task_id = tag_match.group(1)
            eval_match = EVAL_BLOCK_RE.search(follow)
            if eval_match and not eval_payload:
                eval_payload = decode_eval_payload(eval_match.group(1))
        cards.append(
            {
                "card_id": task_id,
                "episode_label": plain.group("page"),
                "title": clean_display_text(plain.group("title"))[:120],
                "urls": [url],
                "questions": ([{"kind": "题目", "text": question}] if question else []),
                "homework": [],
                "eval_payload": eval_payload,
                "difficulty": difficulty,
                "duration_seconds": parse_duration_text(plain.group("dur")),
                "line_number": index + 1,
            }
        )

    # 形态二：卡片形态（卡头 + Markdown 链接行）
    starts: list[tuple[int, str, str, str]] = []
    for index, line in enumerate(lines):
        match = EPISODE_CARD_HEADING_RE.match(line)
        if match:
            starts.append((index, match.group(1), match.group(2), match.group(3).strip()))
    for position, (index, card_id, episode, rest) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        url = ""
        title = rest
        question = ""
        duration_seconds = 0
        difficulty: str | None = None
        eval_payload: dict[str, Any] = {}
        for line in lines[index + 1:end]:
            video_match = EPISODE_VIDEO_LINE_RE.match(line)
            if video_match and not url:
                url = video_match.group(2).strip()
                if not title:
                    title = video_match.group(1).strip()
                duration_seconds = parse_duration_text(line)
                continue
            question_match = EPISODE_QUESTION_RE.match(line)
            if question_match and not question:
                question = question_match.group(1).strip()
                continue
            level = parse_difficulty_line(line)
            if level and not difficulty:
                difficulty = level
                continue
            eval_match = EVAL_BLOCK_RE.search(line)
            if eval_match and not eval_payload:
                eval_payload = decode_eval_payload(eval_match.group(1))
        if not url:
            continue
        cards.append(
            {
                "card_id": card_id,
                "episode_label": episode,
                "title": clean_display_text(title)[:120],
                "urls": [url],
                "questions": ([{"kind": "题目", "text": question}] if question else []),
                "homework": [],
                "eval_payload": eval_payload,
                "difficulty": difficulty,
                "duration_seconds": duration_seconds,
                "line_number": index + 1,
            }
        )
    # 卡片必须按「卡号自然序」输出：md 里有时把加餐/补充卡写成 L117，正文却排在
    # L022 后面（老师后补的），解析顺序照抄文件顺序就会让首页顺序乱掉。
    # extract_archive_cards 早就这么排了，这里漏了一处 → P09「md 排序会乱」。
    # 只有「所有卡都带卡号」时才按卡号排，避免两种卡片形态混排时把顺序打得更乱。
    if cards and all(str(card.get("card_id") or "").strip() for card in cards):
        cards.sort(key=lambda card: (
            runtime_utils.natural_sort_key(str(card.get("card_id") or "")),
            int(card.get("line_number") or 0),
        ))
    return cards


def extract_archive_cards(markdown_path: Path) -> list[dict[str, Any]]:
    """Parse a 「完整课程册」式 md into per-card blocks.

    The student client usually receives one task card per md.  Some teachers
    instead hand over a whole course book converted from PDF: a single H1 title,
    then hundreds of cards (``L001 / 标题`` + 专题行 + 视频网址 + 3 题 + 2 项作业).
    This parser recovers those cards so the import can split them into separate
    video tasks instead of failing with 「解析失败」.
    """
    try:
        text = runtime_utils.read_text_smart(markdown_path)
    except Exception:
        return []
    lines = text.splitlines()
    starts: list[tuple[int, str, int, str]] = []
    index_row_lines: list[int] = []
    day_markers: dict[int, tuple[str, str]] = {}
    current_day: tuple[str, str] | None = None
    for index, line in enumerate(lines):
        marker = ARCHIVE_DAY_MARKER_RE.match(line)
        if marker:
            number = int(marker.group(1) or marker.group(2) or 0)
            if number > 0:
                current_day = (f"day{number:02d}", f"第 {number} 天")
                day_markers[index] = current_day
        if ARCHIVE_INDEX_ROW_RE.match(line):
            index_row_lines.append(index)
            continue
        match = ARCHIVE_CARD_RE.match(line)
        if not match:
            continue
        prefix, number_text, rest = match.group(1), match.group(2), match.group(3).strip()
        if not rest or re.fullmatch(r"[0-9\s/]+", rest):
            continue
        starts.append((index, prefix, int(number_text), rest, current_day))
    cards: list[dict[str, Any]] = []
    for position, (index, prefix, number, rest, card_day) in enumerate(starts):
        next_card = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        index_row_after = next((row for row in index_row_lines if row > index), len(lines))
        end = min(next_card, index_row_after)
        block = lines[index:end]
        card = _parse_archive_card(prefix, number, rest, block, index + 1)
        if card is not None:
            schedule = next((ARCHIVE_WEEKDAY_RE.search(line) for line in block if ARCHIVE_WEEKDAY_RE.search(line)), None)
            if schedule:
                weekday = "一二三四五六".index(schedule.group(2)) + 1
                day_number = (int(schedule.group(1)) - 1) * 6 + weekday
                card["day_key"] = f"day{day_number:02d}"
                card["day_label"] = f"第{schedule.group(1)}周周{schedule.group(2)}"
            else:
                card["day_key"] = card_day[0] if card_day else ""
                card["day_label"] = card_day[1] if card_day else ""
            cards.append(card)
    # PDF 转写后的前置索引、末尾链接索引也可能长得像卡片页眉。
    # 同一卡号只保留题目/作业最完整的那张，防止首页多出一个幽灵任务。
    best: dict[str, dict[str, Any]] = {}
    for card in cards:
        card_id = str(card["card_id"])
        old = best.get(card_id)
        quality = (len(card["homework"]), len(card["questions"]), bool(card.get("day_key")))
        if old is None or quality > (len(old["homework"]), len(old["questions"]), bool(old.get("day_key"))):
            best[card_id] = card
    return sorted(best.values(), key=lambda item: item["line_number"])


def _parse_meta_line(line: str) -> dict[str, str] | None:
    """把一条元信息行拆成 topic / series / position / duration / author。

    历史上同一门课存在两种写法，**时长所在的段位不同**：

        分周版：01 设置与界面｜第1周｜L001｜00:00:41｜主责A、复核F   → 时长在第 4 段
        V11 版：01 设置与界面｜标题｜00:00:41｜原位置1｜主责A、复核F → 时长在第 3 段

    ``ARCHIVE_META_RE`` 把时长写死在固定段位，V11 版整份解析失败，
    ``duration`` 落成空串 → ``task_config_generate`` 拿到 0 秒 →
    ``watch_required_seconds`` 变成 0 → 播放侧回退 1200 秒观看门槛 →
    学生把 41 秒的片子看完了也永远到不了 90%。

    这里改成「先按严格格式匹配；失败则按内容定位时长段」，不再依赖段位。
    """
    match = ARCHIVE_META_RE.match(line)
    if match and ARCHIVE_TIME_RE.search(line):
        return {
            "topic": match.group("topic").strip(),
            "series": match.group("series").strip(),
            "position": match.group("position").strip(),
            "duration": match.group("duration").strip(),
            "author": match.group("author").strip(),
        }

    raw = line.strip()
    if not raw or ("｜" not in raw and "|" not in raw):
        return None
    parts = [part.strip() for part in ARCHIVE_SEP_RE.split(raw)]
    duration_indexes = [
        index for index, part in enumerate(parts) if ARCHIVE_DURATION_TOKEN_RE.match(part)
    ]
    # 必须恰好有一段是纯时长，且不在首段：多段命中说明这行不是元信息行，宁可不猜。
    if len(duration_indexes) != 1:
        return None
    index = duration_indexes[0]
    if index == 0:
        return None
    before = [part for part in parts[:index] if part]
    after = [part for part in parts[index + 1:] if part]
    return {
        "topic": before[0] if before else "",
        "series": before[1] if len(before) > 1 else "",
        "position": after[0] if after else "",
        "duration": parts[index],
        "author": after[-1] if len(after) > 1 else (after[0] if after else ""),
    }


def _parse_archive_card(
    prefix: str,
    number: int,
    first_rest: str,
    block: list[str],
    line_number: int,
) -> dict[str, Any] | None:
    title_parts: list[str] = [first_rest]
    meta: dict[str, str] = {}
    url_records: list[dict[str, Any]] = []
    homework: list[dict[str, str]] = []
    questions: list[dict[str, str]] = []
    eval_payload: dict[str, Any] = {}
    difficulty: str | None = None
    index = 1
    while index < len(block):
        line = block[index].strip()
        if line.startswith("<!--"):
            # 课程册形态的卡也能带 STUDYCHECK_EVAL_V1 隐藏评分块（2026-11-09）：
            # 不带这个分支时，逐集形态能自查、课程册形态的自查只能按通用规则判分。
            if not eval_payload:
                eval_match = EVAL_BLOCK_RE.search(line)
                if eval_match:
                    eval_payload = decode_eval_payload(eval_match.group(1))
            index += 1
            continue
        if not line:
            index += 1
            continue
        # 档位行（SC-43）：必须在元信息/标题分支之前认，否则没出链接前会被
        # 当成标题续行吞进 title_parts。
        level = parse_difficulty_line(line)
        if level and not difficulty:
            difficulty = level
            index += 1
            continue
        if not meta:
            parsed_meta = _parse_meta_line(line)
            if parsed_meta:
                meta = parsed_meta
                index += 1
                continue
            if (
                not url_records
                and len(title_parts) < 3
                and not _classified_urls(line)
                and "｜" not in line
                and "|" not in line
                and not line.startswith("候选备用卡")
            ):
                title_parts.append(line)
                index += 1
                continue
        found_urls = [] if ARCHIVE_INDEX_ROW_RE.match(line) else _classified_urls(line)
        if found_urls:
            for url, supported in found_urls:
                url_records.append(
                    {
                        "url": url,
                        "supported": supported,
                        "collection_page": _is_collection_page(url),
                        "excluded_reason": _exclusion_reason(block, index),
                        "invalid_reason": douyin_url_problem(url),
                    }
                )
            index += 1
            continue
        homework_match = ARCHIVE_HOMEWORK_RE.match(line)
        if homework_match:
            text_value, next_index = _join_continuation(block, index)
            text_value = re.sub(r"^作业\s*[12]\s*[｜|]\s*", "", text_value).strip()
            if text_value:
                homework.append({"kind": f"作业{homework_match.group(1)}", "text": text_value[:600]})
            index = max(next_index, index + 1)
            continue
        question_match = ARCHIVE_QUESTION_RE.match(line)
        if question_match and not homework:
            text_value, next_index = _join_continuation(block, index)
            text_value = re.sub(r"^\s*[123]\s*[.、)]\s*", "", text_value).strip()
            if text_value:
                questions.append({"kind": "题目", "text": text_value[:600]})
            index = max(next_index, index + 1)
            continue
        index += 1
    title = re.sub(r"\s+", " ", " ".join(part for part in title_parts if part)).strip()
    title = re.sub(r"[｜|]\s*$", "", title)[:120]
    title = clean_display_text(title)[:120]
    video_urls = [
        record for record in url_records
        if record["supported"] and not record["collection_page"] and not record["excluded_reason"]
    ]
    excluded_urls = [
        record for record in url_records
        if (record["excluded_reason"] or not record["supported"] or record["collection_page"])
    ]
    if not url_records:
        return None
    # 「候选备用卡」在 md 里明写「不作为必看、不计 64 小时、时长未取得」。
    # 过去照样被排进任务列表，而且因为时长未知落到 1200 秒观看门槛 →
    # 学生怎么都交不了。这里标记出来，下游不再计入必看任务。
    optional = any(
        ("候选备用卡" in line) or ("不作为必看" in line)
        for line in block[:8]
    )
    return {
        "card_id": f"{prefix}{number:03d}",
        "card_prefix": prefix,
        "card_number": number,
        "optional": optional,
        "title": title or f"作业卡 {prefix}{number}",
        "topic": meta.get("topic", ""),
        "series": meta.get("series", ""),
        "original_position": meta.get("position", ""),
        "duration": meta.get("duration", ""),
        "author": meta.get("author", ""),
        "urls": [record["url"] for record in video_urls],
        "excluded_urls": [
            {
                "url": record["url"],
                "reason": record["excluded_reason"] or record.get("invalid_reason") or "",
                "unsupported": not record["supported"] or record["collection_page"],
            }
            for record in excluded_urls
        ],
        "homework": homework,
        "questions": questions,
        "eval_payload": eval_payload,
        "difficulty": difficulty,
        "line_number": line_number,
    }


def analyze_markdown_structure(markdown_path: Path) -> dict[str, Any]:
    """Classify a markdown file before importing it.

    ``kind`` is one of:

    * ``single_card``   — normal task card (has task sections, few videos).
    * ``course_archive``— whole course book / archive (no task sections, many
      cards or many video links).  Imported as a course catalogue: every video
      card becomes its own task, nothing is downloaded automatically.
    * ``unsupported_structure`` — nothing importable was found.
    """
    try:
        raw = markdown_path.read_bytes()
        text = runtime_utils.read_text_smart(markdown_path)
    except Exception:
        return {
            "kind": "unsupported_structure",
            "ok": False,
            "issues": ["无法读取 md 文件。"],
            "suggestions": ["请确认文件没有损坏，并且当前用户有读取权限。"],
            "video_count": 0,
            "task_section_titles": [],
            "archive_cards": [],
        }
    lines = text.splitlines()
    headings: list[tuple[int, str]] = []
    for line in lines:
        match = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*$", line)
        if match:
            headings.append((len(match.group(1)), match.group(2).strip()))
    task_sections = [
        title for level, title in headings
        if level >= 2 and any(keyword in title for keyword in TASK_SECTION_KEYWORDS)
    ]
    video_items = extract_video_items(markdown_path)
    link_count = len(video_items)
    cards = extract_archive_cards(markdown_path)
    card_count = len(cards)
    # 逐集作业卡（``- P048 标题｜00:18:57｜url`` + 卡尾隐藏评分块）必须按「逐集」导入：
    # 它虽然没有「作业填写项」章节，但每集自带题目与评分口径，按课程册处理会得到
    # archive_cards=0、homework_fields=0，学生答题窗口全空（2026-11-09 实测）。
    episode_cards = extract_episode_cards(markdown_path)
    # 隐藏规格块（可选，2026-11-09 起）：生成端写下的真实意图（集数/URL/时长/题面摘要）。
    # 导入期拿它跟本地解析结果对账，「题挂错集」「短片门槛退化成 1200 秒」当场暴露。
    md_spec_payload = extract_md_spec(markdown_path)
    md_spec_problems: list[str] = []
    if md_spec_payload:
        spec_cards = episode_cards or cards
        if spec_cards:
            md_spec_problems = md_spec.reconcile(md_spec_payload, spec_cards)
    else:
        # 规格块「存在但解码失败」不能静默当作「没有规格块」：那样对账被悄悄跳过，
        # 题挂错集/门槛退化就没人知道（9.21：失败即显式）。
        try:
            raw_text = runtime_utils.read_text_smart(markdown_path)
        except Exception:
            raw_text = ""
        if md_spec.has_spec_block(raw_text):
            md_spec_problems = ["规格块存在但无法解析（base64/JSON 损坏），本次未做规格对账"]
    # D3：链接形态不合法的条目在导入期拦截并记账，和 video_count 对账。
    invalid_urls = collect_invalid_video_urls(markdown_path)
    card_video_urls: list[str] = []
    for card in cards:
        for url in card.get("urls") or []:
            if url not in card_video_urls:
                card_video_urls.append(url)
    video_count = len(card_video_urls) if card_video_urls else link_count
    excluded_links: list[dict[str, str]] = []
    seen_excluded: set[str] = set()
    for card in cards:
        for item in card.get("excluded_urls") or []:
            url = str(item.get("url") or "")
            if not url or url in seen_excluded:
                continue
            seen_excluded.add(url)
            excluded_links.append(
                {
                    "url": url,
                    "reason": str(item.get("reason") or ("不支持的平台" if item.get("unsupported") else "已被原文件排除")),
                }
            )
    size_bytes = len(raw)
    issues: list[str] = []
    suggestions: list[str] = []
    has_task_sections = bool(task_sections)
    episode_card_count = len(episode_cards)
    if has_task_sections and video_count:
        kind = "single_card"
    elif episode_card_count >= 2:
        # 逐集形态优先于课程册：分集行 + 逐集题目是更强的结构证据，
        # 课程册判定只看链接数量，会把逐集包误判成课程册。
        kind = "single_card"
    elif card_count >= ARCHIVE_MIN_CARDS or link_count > LARGE_VIDEO_LINK_THRESHOLD:
        kind = "course_archive"
    else:
        kind = "single_card" if video_count else "unsupported_structure"
    if kind == "course_archive":
        issues.append(
            f"该 md 不是单张任务卡：{_format_size(size_bytes)}，识别到 {card_count or video_count} 张作业卡 / "
            f"{link_count} 个视频链接，但没有「学习目标 / 学习材料 / 必做任务」这类任务章节。"
        )
        suggestions.extend(
            [
                "已按「完整课程册」处理：把每张作业卡拆成独立视频任务导入，不自动下载全部视频。",
                "需要生成作业题时，请按专题或单卡拆分后再分别导入。",
            ]
        )
        if excluded_links:
            issues.append(f"有 {len(excluded_links)} 个视频链接已被原文件排除（收费/未证实免费/不支持平台），不会导入。")
        if invalid_urls:
            issues.append(
                f"有 {len(invalid_urls)} 个链接不是可下载的作品页（如说明性「链接形态」行），"
                "已在导入期拦截，不会生成任务。"
            )
    elif kind == "unsupported_structure":
        if has_task_sections:
            # 有任务章节但没有任何视频链接：多半是老师传了空模板 / 只写了要求没附视频。
            issues.append("md 里有「学习目标 / 必做任务」等任务章节，但没找到任何可识别的视频链接。")
            suggestions.append("请确认这份 md 已经填入了要看的视频网址；只写章节不附视频会导入成一个空课程。")
        else:
            issues.append("没有在 md 中找到可识别的视频链接，也没有找到「作业 / 任务要求」等任务章节。")
            suggestions.extend(
                [
                    "如果这是单卡任务：请在 md 中补上「## 学习目标 / ## 必做任务 / ## 作业填写项」等章节后重试。",
                    "如果这是完整课程册：请确认每张卡的视频网址单独成行，或按专题拆分后再导入。",
                    "也可以先导入只含一个视频的 md，确认基础导入流程正常。",
                ]
            )
    elif link_count > LARGE_VIDEO_LINK_THRESHOLD:
        issues.append(f"该 md 含 {link_count} 个视频链接，可能包含多个专题。")
        suggestions.append("建议按专题拆分成多个 md 分别导入，避免一次导入过多任务。")
    if md_spec_problems:
        issues.append(
            "md 里的隐藏规格块与本地解析结果不一致（"
            + "；".join(md_spec_problems[:5])
            + ("…" if len(md_spec_problems) > 5 else "")
            + "）。请确认这份 md 没有在生成后被改动过。"
        )
        suggestions.append("可运行 tools\\verify\\check_episode_md.py 复核每一集，再重新导入。")
    return {
        "kind": kind,
        "ok": kind != "unsupported_structure",
        "size_bytes": size_bytes,
        "char_count": len(text),
        "line_count": len(lines),
        "heading_count": len(headings),
        "headings": [title for _, title in headings[:20]],
        "task_section_titles": task_sections[:10],
        "has_task_sections": has_task_sections,
        "video_count": video_count,
        "link_count": link_count,
        "card_count": card_count,
        "archive_cards": cards,
        "episode_card_count": episode_card_count,
        "difficulties": difficulty_summary(episode_cards or cards),
        "content_sha256": content_hash(episode_cards or cards),
        "md_spec": md_spec_payload,
        "md_spec_episode_count": int(md_spec_payload.get("episode_count") or 0) if md_spec_payload else 0,
        "md_spec_problems": md_spec_problems,
        "excluded_links": excluded_links,
        "invalid_url_count": len(invalid_urls),
        "invalid_urls": invalid_urls[:50],
        "invalid_urls_truncated": max(0, len(invalid_urls) - 50),
        "issues": issues,
        "suggestions": suggestions,
    }


def _format_size(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.0f} KB"
    return f"{size_bytes} B"
