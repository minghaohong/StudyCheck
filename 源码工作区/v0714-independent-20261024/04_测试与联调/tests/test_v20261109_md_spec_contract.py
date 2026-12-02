"""逐集 MD 标准格式契约测试（2026-11-09）。

逐集 MD 的标准形态 = 分集行 + 题面 + STUDYCHECK_EVAL_V1 评分块 +（可选）STUDYCHECK_MD_SPEC 规格块。
这里锁住四件事：

1. 规格块能被客户端解析器读出，并在导入分析里暴露出来；
2. 规格与本地解析一致时没有问题，不一致时必须报错（防止「A 集的题挂到 B 集」）；
3. 题面摘要算法与 ``tools/verify/verify_md_spec.py`` 完全一致（两边算不同就对不上账）；
4. 体检工具能认出「缺题面 / 缺评分块 / 缺规格块」三类不合规。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import md_parser  # noqa: E402
from learning import md_spec  # noqa: E402

TOOLS_ROOT = CLIENT_ROOT.parent / "tools" / "verify"

SAMPLE_EPISODES = """# 测试学员｜个人课程逐集学习作业

## 逐集任务

- P048 流程控制语句-02-if的第一种格式｜00:18:57｜https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=48
  - 题目：写一个单分支 if，读入液位，低于 20 时输出补水警告。
<!--STUDYCHECK_EVAL_V1:eyJ0YXNrX2lkIjoiVDAwMSIsIndhdGNoX3JlcXVpcmVkX3NlY29uZHMiOjExMzcsInZpZGVvX2R1cmF0aW9uX3NlY29uZHMiOjExMzcsInRvdGFsIjoxMH0=-->
- P058 流程控制语句-12-for循环的书写方式｜00:03:29｜https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=58
  - 题目：把 for 里声明变量的写法改成兼容旧 VC 的写法。
<!--STUDYCHECK_EVAL_V1:eyJ0YXNrX2lkIjoiVDAwMiIsIndhdGNoX3JlcXVpcmVkX3NlY29uZHMiOjIwOSwidmlkZW9fZHVyYXRpb25fc2Vjb25kcyI6MjA5LCJ0b3RhbCI6MTB9-->
"""


@pytest.fixture()
def episode_md(tmp_path: Path) -> Path:
    path = tmp_path / "sample_episode.md"
    path.write_text(SAMPLE_EPISODES, encoding="utf-8")
    return path


def _spec_for(markdown_path: Path) -> str:
    """按本地解析结果生成规格块文本（生成端与校验端同源）。"""
    cards = md_parser.extract_episode_cards(markdown_path)
    episodes = []
    for card in cards:
        questions = [str(entry.get("text") or "") for entry in (card.get("questions") or [])]
        episodes.append(
            {
                "p": str(card.get("episode_label") or ""),
                "url": str((card.get("urls") or [""])[0]),
                "sec": int(card.get("duration_seconds") or 0),
                "title": str(card.get("title") or ""),
                "question": questions[0] if questions else "",
            }
        )
    payload = md_spec.build_spec(episodes, source=markdown_path.name)
    return md_spec.render_spec_block(payload)


def test_episode_cards_carry_real_duration(episode_md: Path) -> None:
    cards = md_parser.extract_episode_cards(episode_md)
    assert [card["episode_label"] for card in cards] == ["P048", "P058"]
    assert [card["duration_seconds"] for card in cards] == [1137, 209]


def test_spec_block_round_trip(episode_md: Path) -> None:
    block = _spec_for(episode_md)
    payload = md_spec.find_spec(block)
    assert payload["schema"] == "STUDYCHECK_MD_SPEC_V1"
    assert payload["episode_count"] == 2
    assert payload["total_seconds"] == 1346
    assert payload["episodes"][0]["p"] == "P048"
    assert payload["episodes"][0]["sec"] == 1137
    assert payload["episodes"][1]["sec"] == 209


def test_parser_reads_spec_block_and_reports_no_problem(episode_md: Path) -> None:
    episode_md.write_text(
        episode_md.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + _spec_for(episode_md) + "\n",
        encoding="utf-8",
    )
    spec = md_parser.extract_md_spec(episode_md)
    assert spec.get("episode_count") == 2

    analysis = md_parser.analyze_markdown_structure(episode_md)
    assert analysis["md_spec_episode_count"] == 2
    assert analysis["md_spec_problems"] == []
    assert not any("规格块" in issue for issue in analysis["issues"])


def test_spec_mismatch_is_reported(episode_md: Path) -> None:
    """把规格里的集数改少一集，导入分析必须报出不一致。"""
    payload = md_spec.find_spec(_spec_for(episode_md))
    payload["episodes"] = payload["episodes"][:1]
    tampered = md_spec.render_spec_block(payload)
    episode_md.write_text(
        episode_md.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + tampered + "\n",
        encoding="utf-8",
    )
    analysis = md_parser.analyze_markdown_structure(episode_md)
    assert analysis["md_spec_problems"], "规格集数与解析结果不一致时必须报出问题"
    assert any("规格块" in issue for issue in analysis["issues"])


def test_question_digest_matches_verify_md_spec() -> None:
    """两个工具的摘要算法必须一致，否则每一集都会被误判成题面不一致。"""
    import hashlib
    import re

    text = "  写一个单分支 if，\n读入液位  "
    expected = hashlib.sha256(re.sub(r"\s+", "", text).encode("utf-8")).hexdigest()[:16]
    assert md_spec.question_digest(text) == expected


def test_check_tool_flags_missing_question_and_eval(tmp_path: Path) -> None:
    sys.path.insert(0, str(TOOLS_ROOT))
    import check_episode_md  # noqa: PLC0415

    bare = tmp_path / "bare.md"
    bare.write_text(
        "# 裸分集行\n\n- P001 只有分集行｜00:10:00｜https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=1\n",
        encoding="utf-8",
    )
    result = check_episode_md.check_file(bare)
    assert result["episode_count"] == 1
    assert result["errors"] == []
    joined = " ".join(result["warnings"])
    assert "没有题面" in joined
    assert "没有隐藏评分块" in joined
    assert "缺少 STUDYCHECK_MD_SPEC" in joined


def test_check_tool_passes_spec_written_md(episode_md: Path) -> None:
    sys.path.insert(0, str(TOOLS_ROOT))
    import check_episode_md  # noqa: PLC0415

    ok, detail = check_episode_md.write_spec_block(episode_md)
    assert ok, detail
    result = check_episode_md.check_file(episode_md)
    assert result["errors"] == []
    assert result["spec"]["present"] is True
    assert result["spec"]["episode_count"] == 2
