# -*- coding: utf-8 -*-
"""SC-43 难度分档 A/B/C：tools/verify/check_episode_md.py 体检侧。

三档 MD 正确解析且哈希含档位；规格档位对不上记 ERROR；非法档位行只 WARN；
--write-spec 补写的规格块带档位。全部用临时 fixture，不依赖真实学生 MD。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import md_parser  # noqa: E402
from learning import md_spec  # noqa: E402

TOOLS_ROOT = CLIENT_ROOT.parent / "tools" / "verify"
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

import check_episode_md  # noqa: E402

CHECK_SCRIPT = TOOLS_ROOT / "check_episode_md.py"

TIERED_MD = """# 控样｜逐集作业

## 逐集学习任务

- P001 Python 入门第 1 讲｜04:49｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
  - 难度：A
- P002 Python 入门第 2 讲｜08:39｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=2
  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
  - 难度：B
- P003 Python 入门第 3 讲｜06:00｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=3
  - 题目：第 3 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
  - 难度：C
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_tiered_episodes_report_difficulties_and_hash(tmp_path: Path) -> None:
    path = _write(tmp_path, "tiered.md", TIERED_MD)
    result = check_episode_md.check_file(path)
    assert result["errors"] == []
    assert [row["difficulty"] for row in result["episodes"]] == ["A", "B", "C"]
    assert result["difficulties"] == {"A": 1, "B": 1, "C": 1, "ungraded": 0}
    cards = md_parser.extract_episode_cards(path)
    assert result["content_sha256"] == md_parser.content_hash(cards)
    report = check_episode_md.render_markdown([result])
    assert "A 1 / B 1 / C 1 / 未分档 0" in report
    assert "| P001 | A |" in report and "| P003 | C |" in report


def test_tiered_cli_exit_zero(tmp_path: Path) -> None:
    path = _write(tmp_path, "tiered.md", TIERED_MD)
    proc = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), str(path)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 0, proc.stdout
    assert "难度" in proc.stdout or "3 集" in proc.stdout


def test_invalid_tier_warns_only(tmp_path: Path) -> None:
    text = TIERED_MD.replace("  - 难度：B\n", "  - 难度：D\n")
    path = _write(tmp_path, "bad_tier.md", text)
    result = check_episode_md.check_file(path)
    assert result["errors"] == []
    assert [row["difficulty"] for row in result["episodes"]] == ["A", None, "C"]
    assert result["difficulties"] == {"A": 1, "B": 0, "C": 1, "ungraded": 1}
    assert any("难度档位无法识别" in w for w in result["warnings"])


def test_spec_difficulty_mismatch_is_error(tmp_path: Path) -> None:
    path = _write(tmp_path, "tiered.md", TIERED_MD)
    cards = md_parser.extract_episode_cards(path)
    payload = md_spec.build_spec_from_cards(cards, source="tiered.md")
    payload["episodes"][0]["difficulty"] = "C"  # 规格说 C，正文是 A
    block = md_spec.render_spec_block(payload)
    path.write_text(
        path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + block + "\n",
        encoding="utf-8",
    )
    result = check_episode_md.check_file(path)
    assert any("难度档位" in e and "P001" in e for e in result["errors"])


def test_write_spec_roundtrip_keeps_tiers(tmp_path: Path) -> None:
    path = _write(tmp_path, "tiered.md", TIERED_MD)
    ok, detail = check_episode_md.write_spec_block(path)
    assert ok, detail
    spec = md_parser.extract_md_spec(path)
    assert [ep.get("difficulty") for ep in spec["episodes"]] == ["A", "B", "C"]
    result = check_episode_md.check_file(path)
    assert result["errors"] == []
    assert result["spec"]["present"] is True
