from __future__ import annotations

import re
from typing import Callable


LEARNING_ALL_DAYS_KEY = "__all__"
LEARNING_UNDATED_DAY_KEY = "undated"


def line_title_from_video_url(line: str, url: str, fallback_index: int) -> str:
    text = line.replace(url, " ").strip()
    text = re.sub(r"https?://[^\s<>\]\"'`]+", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    # 允许标题内嵌一层方括号（如「[P016 3.7 [串口]封装常用功能](url)」）：
    # 旧版 `[^\]]+` 遇到嵌套括号整条匹配失败，链接原文会留在任务标题里。
    text = re.sub(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^[#>\-\*\s\.。．、)\(]+", "", text)
    # 行首要是指签「视频：/视频:」，它是指示语不是标题内容。
    text = re.sub(r"^视频\s*[：:]\s*", "", text)
    text = re.sub(r"\s+", " ", text).strip(" -_|:：。")
    # 剥掉行尾的时长标注：「（时长 21:35）」「｜30:09｜」「（1:02:33）」等。
    # 旧版会把「P027 …封装｜30:09｜」整段当标题，任务名/文件夹名带脏尾巴。
    text = re.sub(
        r"\s*[*（(｜|]*\s*(?:时长\s*)?\d{1,3}:[0-5]\d(?::[0-5]\d)?\s*[*）)｜|]*\s*$",
        "",
        text,
    ).strip(" -_|:：。")
    if not text:
        return f"视频 {fallback_index}"
    return text[:80]


def video_number_from_text(text: str, fallback_index: int) -> int:
    patterns = [
        r"(?i)(?:video|vid)[_\-\s]*0*(\d{1,4})",
        r"视频\s*(?:第\s*)?0*(\d{1,4})(?=$|[^0-9])",
        r"第\s*0*(\d{1,4})\s*(?:个|节|段)?\s*视频",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            number = int(match.group(1))
            if number > 0:
                return number
    return fallback_index


def day_key(
    value: str | int | None,
    *,
    safe_filename: Callable[[str], str],
    all_days_key: str = LEARNING_ALL_DAYS_KEY,
    undated_day_key: str = LEARNING_UNDATED_DAY_KEY,
) -> str:
    if value is None:
        return all_days_key
    text = str(value).strip()
    if not text or text in {all_days_key, "全部", "all", "ALL"}:
        return all_days_key
    if text == undated_day_key:
        return text
    match = re.search(r"(\d{1,3})", text)
    if match:
        return f"day{int(match.group(1)):02d}"
    return safe_filename(text.lower())


def day_label(
    value: str,
    *,
    all_days_key: str = LEARNING_ALL_DAYS_KEY,
    undated_day_key: str = LEARNING_UNDATED_DAY_KEY,
) -> str:
    if value == all_days_key:
        return "全部"
    if value == undated_day_key:
        return "未分天"
    match = re.fullmatch(r"day(\d{2,3})", value)
    if match:
        return f"第 {int(match.group(1))} 天"
    return value


def day_dir_name(day_key_value: str, *, safe_filename: Callable[[str], str]) -> str:
    if day_key_value == LEARNING_UNDATED_DAY_KEY:
        return "Day00_undated"
    match = re.fullmatch(r"day(\d{2,3})", day_key_value)
    if match:
        return f"Day{int(match.group(1)):02d}"
    return f"Day_{safe_filename(day_key_value)}"


def video_dir_name(video_number: int, title: str, *, safe_filename: Callable[[str], str]) -> str:
    # 48 会让「课程目录/DayNN/VideoNNN_标题/子目录/文件」在深目录下顶到 Windows
    # 260 字符上限（实测 251+15 即抛 WinError 206）；36 保留可读性并留出余量。
    title_part = safe_filename(title)[:36]
    if title_part and not title_part.lower().startswith("video"):
        return f"Video{video_number:03d}_{title_part}"
    return f"Video{video_number:03d}"


def notes_template(title: str, url: str) -> str:
    return "\n".join(
        [
            f"# {title}",
            "",
            f"- 视频链接：{url}",
            "- 学习笔记：",
            "- 关键参数：",
            "- 不理解的问题：",
            "",
        ]
    )


_CHINESE_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_CHINESE_NUMBER_PATTERN = r"[零〇一二两三四五六七八九十百]{1,5}"


def chinese_number(text: str) -> int | None:
    """把「一」「十」「十二」「二十三」「两」这类中文数字转成整数。

    课表里写「第一天 / 第二天 / 第十讲」的 md 非常常见；旧版本只认阿拉伯数字，
    导致这些 md 的所有视频、所有题目都被归到 day01，学生于是被要求「所有天数
    一起完成才能提交」。这里补上中文数字解析。
    """
    raw = re.sub(r"\s+", "", str(text or ""))
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    total = 0
    current = 0
    seen = False
    for char in raw:
        if char in _CHINESE_DIGITS:
            current = _CHINESE_DIGITS[char]
            seen = True
            continue
        if char == "十":
            total += (current or 1) * 10
            current = 0
            seen = True
            continue
        if char == "百":
            total += (current or 1) * 100
            current = 0
            seen = True
            continue
        return None
    if not seen:
        return None
    return total + current


def detect_day_from_line(line: str) -> tuple[str, str] | None:
    text = re.sub(r"^[#>\-\*\s\.。．、)\(【\[]+", "", str(line or "").strip())
    if not text:
        return None
    patterns = [
        r"(?i)(?:^|[^a-z0-9])day[_\-\s]*0*(\d{1,3})(?=$|[^a-z0-9])",
        r"第\s*0*(\d{1,3})\s*[天日节课讲]",
        r"0*(\d{1,3})\s*[天日]\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            number = int(match.group(1))
            if number <= 0:
                continue
            key = f"day{number:02d}"
            return key, day_label(key)
    chinese_match = re.search(
        rf"第\s*({_CHINESE_NUMBER_PATTERN})\s*[天日节课讲]", text
    )
    if chinese_match:
        number = chinese_number(chinese_match.group(1))
        if number is not None and number > 0:
            key = f"day{number:02d}"
            return key, day_label(key)
    return None


def day_key_for_text(
    markdown_text: str,
    source_text: str,
    default_day_key: str = "day01",
) -> str:
    """返回 ``source_text`` 所在原文行归属的学习日；无法定位时返回空串。

    生成 task_config 时把结果写进 ``homework_fields[].day_key``，学生端就不必
    再靠重新匹配原文来猜“这道题属于第几天”。
    """
    compact_source = re.sub(r"\s+", "", str(source_text or ""))
    if len(compact_source) < 2 or not markdown_text:
        return ""
    current = str(default_day_key or "")
    headings_seen = False
    fallback = ""
    for line in str(markdown_text).splitlines():
        detected = detect_day_from_line(line)
        if detected:
            current = detected[0]
            headings_seen = True
        if not current or compact_source not in re.sub(r"\s+", "", line):
            continue
        # 优先采纳“出现在某个学习日标题之后”的匹配：md 常在开头先列一遍题目清单，
        # 那份清单不能代表题目真正的归属天。
        if headings_seen:
            return current
        if not fallback:
            fallback = current
    return fallback


def detect_day_from_name(name: str) -> tuple[str, str] | None:
    return detect_day_from_line(name)
