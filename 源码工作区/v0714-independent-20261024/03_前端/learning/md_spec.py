"""逐集作业 MD 的「隐藏规格块」（STUDYCHECK_MD_SPEC）读写与对账。

规格块是逐集 MD 的第四个组成部分（前三样：分集行、题面、STUDYCHECK_EVAL_V1 评分块），
形式与评分块同族：``<!--STUDYCHECK_MD_SPEC:<base64url(JSON)>-->``。

它记录的是**生成端的真实意图**：集数、每集 URL、每集真实时长、每集题面摘要。
导入前拿它跟本地解析结果对账，可以在不启动 Codex、不看源码的情况下确认：

1. 解析器认出的集数/顺序/URL 与生成时完全一致（不会错配到别的集）；
2. 每集观看门槛等于该集真实时长（短片不会退化成全局 1200 秒规则）；
3. 每集题面摘要一致（不会把 A 集的题挂到 B 集）。

规格块是**可选**的：没有它，MD 依然能导入，只是少了这层自动对账。

字段契约（与 ``tools/verify/verify_md_spec.py`` 一致，改动必须同步）::

    {
      "schema": "STUDYCHECK_MD_SPEC_V1",
      "generated_at": "2026-11-09T22:30:00",
      "student_id": "26-GH-039",
      "bvid": "BV1Xa4y1k7LU",
      "episode_count": 2,
      "total_seconds": 1346,
      "episodes": [
        {"p": "P048", "url": "https://…", "sec": 1137,
         "title": "流程控制语句-02", "question_sha256": "…"}
      ]
    }

每集还可带可选的 ``difficulty``（SC-43 难度分档，``A``/``B``/``C``；不带 = 未分档）：
``{"p": "P048", ..., "difficulty": "B"}``。规格块的 schema 仍为
``STUDYCHECK_MD_SPEC_V1``（只加可选字段，不升版，旧客户端照常忽略未知字段）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any

SPEC_SCHEMA = "STUDYCHECK_MD_SPEC_V1"
SPEC_BLOCK_RE = re.compile(r"<!--\s*STUDYCHECK_MD_SPEC:([A-Za-z0-9_\-=]+)\s*-->")

# 题面摘要的算法：去掉所有空白后取 sha256 前 16 位十六进制。
# 生成端与校验端必须完全一致，否则每一集都会被误判成「题面不一致」。
_DIGEST_LENGTH = 16

_DIFFICULTY_LEVELS = ("A", "B", "C")


def clean_difficulty(value: object) -> str | None:
    """档位归一（``A``/``B``/``C``，其余一律 None = 未分档）。

    与 ``learning/md_parser.py`` 的 ``normalize_difficulty`` 同口径；本模块不
    import md_parser（md_parser 反向 import 本模块，循环），改动须两处同步。
    """
    text = re.sub(r"\s+", "", str(value or "")).upper().rstrip("档级")
    return text if len(text) == 1 and text in _DIFFICULTY_LEVELS else None


def question_digest(question: str) -> str:
    """题面摘要（去空白 + sha256 前 16 位）。"""
    normalized = re.sub(r"\s+", "", str(question or ""))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:_DIGEST_LENGTH]


def encode_spec(payload: dict[str, Any]) -> str:
    """把规格 dict 编码成 base64url（无 padding）。"""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def decode_spec(encoded: str) -> dict[str, Any]:
    """解码规格块；坏数据返回空 dict（不让导入失败）。"""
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


def render_spec_block(payload: dict[str, Any]) -> str:
    """渲染成可直接写回 md 的隐藏块文本（含首尾换行）。"""
    return f"<!--STUDYCHECK_MD_SPEC:{encode_spec(payload)}-->"


def find_spec(text: str) -> dict[str, Any]:
    """从 md 全文里取出规格块（没有或坏了都返回 {}）。"""
    match = SPEC_BLOCK_RE.search(str(text or ""))
    if not match:
        return {}
    return decode_spec(match.group(1))


def has_spec_block(text: str) -> bool:
    """原文里是否出现了规格块标记（不判断能否解码）。

    用来区分「根本没有规格块」和「有块但 base64/JSON 损坏」——后者若也返回 {}
    就会被下游当成「没有规格」，对账被静默跳过（9.21：不静默）。
    """
    return SPEC_BLOCK_RE.search(str(text or "")) is not None


def strip_spec_block(text: str) -> str:
    """去掉规格块（重新生成同一份 md 时用，避免旧规格残留）。"""
    return SPEC_BLOCK_RE.sub("", str(text or ""))


def build_spec(
    episodes: list[dict[str, Any]],
    *,
    student_id: str = "",
    bvid: str = "",
    source: str = "",
    generated_at: str = "",
) -> dict[str, Any]:
    """由分集清单生成规格 dict。

    ``episodes`` 每项需要 ``p``（集号）、``url``、``sec``（秒），
    可选 ``title``、``question``（题面原文，算摘要用）。
    """
    rows: list[dict[str, Any]] = []
    total = 0
    for item in episodes:
        seconds = int(item.get("sec") or 0)
        total += seconds
        row: dict[str, Any] = {
            "p": str(item.get("p") or ""),
            "url": str(item.get("url") or ""),
            "sec": seconds,
        }
        title = str(item.get("title") or "").strip()
        if title:
            row["title"] = title[:120]
        question = str(item.get("question") or "").strip()
        if question:
            row["question_sha256"] = question_digest(question)
        # 档位只在有值时写进规格：老 MD（无档位）生成的规格与改动前逐字节一致。
        difficulty = clean_difficulty(item.get("difficulty"))
        if difficulty:
            row["difficulty"] = difficulty
        rows.append(row)
    payload: dict[str, Any] = {
        "schema": SPEC_SCHEMA,
        "episode_count": len(rows),
        "total_seconds": total,
        "episodes": rows,
    }
    if student_id:
        payload["student_id"] = str(student_id)
    if bvid:
        payload["bvid"] = str(bvid)
    if source:
        payload["source"] = str(source)
    if generated_at:
        payload["generated_at"] = str(generated_at)
    return payload


def build_spec_from_cards(cards: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    """由**解析器给出的卡**生成规格。

    生成端必须走这里（而不是自己再解析一遍 md）：解析器怎么抽题，规格里就怎么记，
    摘要天然一致，校验时不会「题面对不上」。
    """
    episodes: list[dict[str, Any]] = []
    for card in cards:
        urls = [str(url) for url in (card.get("urls") or []) if str(url).strip()]
        questions = [
            str(entry.get("text") or "")
            for entry in (card.get("questions") or [])
            if str(entry.get("text") or "").strip()
        ]
        episodes.append(
            {
                "p": str(card.get("episode_label") or card.get("card_id") or ""),
                "url": urls[0] if urls else "",
                "sec": int(card.get("duration_seconds") or 0) or _duration_seconds(card),
                "title": str(card.get("title") or ""),
                "question": questions[0] if questions else "",
                "difficulty": str(card.get("difficulty") or ""),
            }
        )
    return build_spec(episodes, **kwargs)


def _duration_seconds(card: dict[str, Any]) -> int:
    """课程册卡的时长在 ``duration`` 字段里（``HH:MM:SS``），逐集卡在分集行里。"""
    text = str(card.get("duration") or "").strip()
    if not text:
        return 0
    parts = text.split(":")
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return 0
    while len(numbers) < 3:
        numbers.insert(0, 0)
    # 分钟/秒 >= 60 是手误写出的非法时长（``00:60:00`` / ``00:00:60``），
    # 会污染观看门槛分母，按 0 处理（与 md_parser.parse_duration_text 同口径）。
    if numbers[1] >= 60 or numbers[2] >= 60:
        return 0
    return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]


def attach_to_text(text: str, payload: dict[str, Any]) -> str:
    """把规格块写回 md 文本（先去掉旧块，正文一字不改）。"""
    cleaned = strip_spec_block(text).rstrip("\n")
    return cleaned + "\n\n" + render_spec_block(payload) + "\n"


def reconcile(spec: dict[str, Any], cards: list[dict[str, Any]]) -> list[str]:
    """规格 vs 本地解析结果对账，返回不一致项（空列表 = 完全一致）。

    ``cards`` 是 ``md_parser.extract_episode_cards()`` 的结果。
    """
    problems: list[str] = []
    if not spec:
        return ["缺少 STUDYCHECK_MD_SPEC 隐藏规格块"]
    episodes = spec.get("episodes")
    if not isinstance(episodes, list):
        return ["规格块缺少 episodes 列表"]
    if len(cards) != len(episodes):
        problems.append(f"集数不一致：解析器 {len(cards)} 集，规格 {len(episodes)} 集")
    spec_by_url = {str(item.get("url") or ""): item for item in episodes if isinstance(item, dict)}
    for index, card in enumerate(cards):
        url = str((card.get("urls") or [""])[0])
        item = spec_by_url.get(url)
        label = str(card.get("episode_label") or card.get("card_id") or f"第{index + 1}集")
        if item is None:
            problems.append(f"{label} 的 URL 不在规格里：{url}")
            continue
        questions = [str(entry.get("text") or "") for entry in (card.get("questions") or [])]
        if not questions:
            problems.append(f"{label} 没有解析到题面")
        elif item.get("question_sha256") and question_digest(questions[0]) != item["question_sha256"]:
            problems.append(f"{label} 题面与规格不一致")
        # 档位对账（SC-43）：规格里写了档位才比；规格没写档位是老行为，不追。
        spec_level = clean_difficulty(item.get("difficulty"))
        if spec_level:
            card_level = clean_difficulty(card.get("difficulty"))
            if card_level != spec_level:
                problems.append(
                    f"{label} 难度档位与规格不一致：规格 {spec_level} 档，解析结果 {card_level or '未分档'}"
                )
        payload = card.get("eval_payload") or {}
        required = int(payload.get("watch_required_seconds") or 0)
        seconds = int(item.get("sec") or 0)
        if required and required != seconds:
            problems.append(f"{label} 观看门槛 {required}s ≠ 规格时长 {seconds}s")
        card_duration = str(payload.get("video_duration_seconds") or "")
        if card_duration and int(card_duration) != seconds:
            problems.append(f"{label} 评分块时长与规格不一致")
    return problems
