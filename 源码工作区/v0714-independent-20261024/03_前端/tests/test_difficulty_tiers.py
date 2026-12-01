# -*- coding: utf-8 -*-
"""SC-43 难度分档 A/B/C：前端解析器（learning/md_parser.py + md_spec.py）。

口径（与 `05_文档/逐集作业MD格式规范_v2_20261201.md` §2.3/§2.5 一致）：
每集一行 `- 难度：B`（大小写/全半角冒号/尾部「档/级」都认）；没写 = 未分档；
值非法 = 忽略 + 未分档；档位进卡 dict、规格块与内容哈希；老 MD 除新增
`difficulty: None` 字段外导入结果不变。
"""
from __future__ import annotations

from pathlib import Path

from learning import md_parser, md_spec

URL_P1 = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=1"
URL_P2 = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=2"
URL_P3 = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=3"

TIERED_EPISODE = """# 控样｜逐集作业

## 逐集学习任务

- P001 Python 入门第 1 讲｜00:04:49｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
  - 难度：A
- P002 Python 入门第 2 讲｜00:08:39｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=2
  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
  - 难度：B
- P003 Python 入门第 3 讲｜00:06:00｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=3
  - 题目：第 3 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
  - 难度：C
"""

OLD_EPISODE = """# 控样｜逐集作业

## 逐集学习任务

- P001 Python 入门第 1 讲｜04:49｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
- P002 Python 入门第 2 讲｜08:39｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=2
  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_normalize_difficulty():
    assert md_parser.normalize_difficulty("A") == "A"
    assert md_parser.normalize_difficulty("b") == "B"
    assert md_parser.normalize_difficulty("C 档") == "C"
    assert md_parser.normalize_difficulty("a级") == "A"
    assert md_parser.normalize_difficulty("D") is None
    assert md_parser.normalize_difficulty("基础") is None
    assert md_parser.normalize_difficulty("") is None
    assert md_parser.normalize_difficulty(None) is None


def test_parse_difficulty_line():
    assert md_parser.parse_difficulty_line("  - 难度：B") == "B"
    assert md_parser.parse_difficulty_line("- 难度: c") == "C"
    assert md_parser.parse_difficulty_line("难度：A档") == "A"
    assert md_parser.parse_difficulty_line("  - 难度：D") is None
    assert md_parser.parse_difficulty_line("这集难度较大，要多花时间。") is None
    assert md_parser.parse_difficulty_line("  - 题目：难度很大的题") is None


def test_plain_form_tiers(tmp_path: Path):
    path = _write(tmp_path, "tiered.md", TIERED_EPISODE)
    cards = md_parser.extract_episode_cards(path)
    assert [card.get("difficulty") for card in cards] == ["A", "B", "C"]
    assert [card.get("episode_label") for card in cards] == ["P001", "P002", "P003"]
    assert [card.get("duration_seconds") for card in cards] == [289, 519, 360]


def test_card_form_tiers(tmp_path: Path):
    text = """# 卡片形态｜逐集作业

### T001｜P016 3.7 [串口]封装常用功能
- [3.7 [串口]封装常用功能](https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=16)（时长 23:06）
- 题目：写出串口封装的关键一步。
- 难度：b

### T002｜P017 3.8 [串口]收发实测
- [3.8 [串口]收发实测](https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=17)（时长 10:00）
- 题目：写出收发实测的关键一步。
- 难度：C 档
"""
    path = _write(tmp_path, "cards.md", text)
    cards = md_parser.extract_episode_cards(path)
    assert [card.get("difficulty") for card in cards] == ["B", "C"]
    assert [card.get("card_id") for card in cards] == ["T001", "T002"]


def test_archive_form_tiers(tmp_path: Path):
    lines = ["# 课程册示例｜逐集学习作业", ""]
    for i, level in ((1, "A"), (2, "B")):
        lines += [
            f"L{i:03d} / 第{i}课 示例标题",
            f"- 难度：{level}",
            f"01 主题{i}｜第1周｜L{i:03d}｜00:01:{i:02d}｜主讲",
            f"https://www.bilibili.com/video/BV1sqNb6TEss/?p={i}",
            f"{i}. 写出第{i}集的关键操作",
            f"作业1｜完成第{i}课的练习并记录证据",
            "",
        ]
    for i in range(3, 6):
        lines += [
            f"L{i:03d} / 第{i}课 示例标题",
            f"01 主题{i}｜第1周｜L{i:03d}｜00:01:{i:02d}｜主讲",
            f"https://www.bilibili.com/video/BV1sqNb6TEss/?p={i}",
            f"{i}. 写出第{i}集的关键操作",
            f"作业1｜完成第{i}课的练习并记录证据",
            "",
        ]
    path = _write(tmp_path, "book.md", "\n".join(lines))
    cards = md_parser.extract_archive_cards(path)
    assert len(cards) == 5
    assert [card.get("difficulty") for card in cards] == ["A", "B", None, None, None]
    assert "难度" not in cards[0]["title"]


def test_old_md_all_ungraded(tmp_path: Path):
    """老 MD：除新增 difficulty: None 字段外，卡内容与改动前一致。"""
    path = _write(tmp_path, "old.md", OLD_EPISODE)
    cards = md_parser.extract_episode_cards(path)
    assert len(cards) == 2
    assert [card.get("difficulty") for card in cards] == [None, None]
    assert cards[0] == {
        "card_id": "",
        "episode_label": "P001",
        "title": "Python 入门第 1 讲",
        "urls": [URL_P1],
        "questions": [{"kind": "题目", "text": "第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。"}],
        "homework": [],
        "eval_payload": {},
        "difficulty": None,
        "duration_seconds": 289,
        "line_number": 5,
    }


def test_first_valid_tier_wins(tmp_path: Path):
    text = TIERED_EPISODE.replace(
        "  - 难度：A\n", "  - 难度：D\n  - 难度：A\n", 1
    )
    path = _write(tmp_path, "first.md", text)
    cards = md_parser.extract_episode_cards(path)
    assert cards[0].get("difficulty") == "A"


def test_content_hash_includes_tier(tmp_path: Path):
    tiered = _write(tmp_path, "tiered.md", TIERED_EPISODE)
    cards = md_parser.extract_episode_cards(tiered)
    hash_tiered = md_parser.content_hash(cards)
    only_a = TIERED_EPISODE.replace("  - 难度：B\n", "").replace("  - 难度：C\n", "")
    path_a = _write(tmp_path, "only_a.md", only_a)
    hash_only_a = md_parser.content_hash(md_parser.extract_episode_cards(path_a))
    old = _write(tmp_path, "old.md", OLD_EPISODE)
    hash_old = md_parser.content_hash(md_parser.extract_episode_cards(old))
    assert hash_tiered != hash_only_a
    assert hash_tiered != hash_old
    assert hash_only_a != hash_old
    assert md_parser.content_hash(cards) == hash_tiered  # 确定性
    assert md_parser.content_hash(list(reversed(cards))) == hash_tiered  # 与顺序无关


def test_analyze_reports_difficulties_and_hash(tmp_path: Path):
    path = _write(tmp_path, "tiered.md", TIERED_EPISODE)
    result = md_parser.analyze_markdown_structure(path)
    assert result["difficulties"] == {"A": 1, "B": 1, "C": 1, "ungraded": 0}
    assert result["content_sha256"] == md_parser.content_hash(
        md_parser.extract_episode_cards(path)
    )
    old = _write(tmp_path, "old.md", OLD_EPISODE)
    assert md_parser.analyze_markdown_structure(old)["difficulties"] == {
        "A": 0, "B": 0, "C": 0, "ungraded": 2,
    }


def test_spec_roundtrip_tier(tmp_path: Path):
    path = _write(tmp_path, "tiered.md", TIERED_EPISODE)
    cards = md_parser.extract_episode_cards(path)
    payload = md_spec.build_spec_from_cards(cards, source="tiered.md")
    assert [ep.get("difficulty") for ep in payload["episodes"]] == ["A", "B", "C"]
    assert md_spec.reconcile(payload, cards) == []
    # 规格被改档（B -> C）：对账必须报难度档位不一致。
    tampered = md_spec.build_spec_from_cards(cards, source="tiered.md")
    tampered["episodes"][1]["difficulty"] = "C"
    problems = md_spec.reconcile(tampered, cards)
    assert any("难度档位" in p and "P002" in p for p in problems)
    # 老规格（无 difficulty）+ 分档 MD：不追档位，对账仍通过。
    old_spec = md_spec.build_spec_from_cards(cards, source="tiered.md")
    for ep in old_spec["episodes"]:
        ep.pop("difficulty", None)
    assert md_spec.reconcile(old_spec, cards) == []


def test_old_spec_has_no_difficulty_key(tmp_path: Path):
    """老 MD 生成的规格与改动前逐字节一致：无档位时不写 difficulty 键。"""
    path = _write(tmp_path, "old.md", OLD_EPISODE)
    cards = md_parser.extract_episode_cards(path)
    payload = md_spec.build_spec_from_cards(cards, source="old.md")
    assert all("difficulty" not in ep for ep in payload["episodes"])
    assert md_spec.reconcile(payload, cards) == []
