"""SC-41 六类反例测试（2026-12-01）：check_episode_md.py 必须拦得住的形态。

六类反例（每类至少一个测试，全部用临时 fixture，不依赖真实学生 MD）：
1. 缺时长（时长段为空 / 整段时长缺失）——分集行被解析器静默丢弃，旧逻辑只报 WARN、EXIT=0；
2. 写“约 20 分钟”——解析不出真实时长；
3. 半角分隔（P5:标题|19:59|url）——整份文件一张卡都认不出来，旧逻辑只报 WARN、EXIT=0；
4. 章节题面——多集共用同一题面，不是逐集题面；
5. 规格块未同步（STUDYCHECK_MD_SPEC 表头集数/总时长、逐集 sec 与正文不一致）
   ——旧逻辑的 reconcile() 只比列表长度、URL 与题面摘要，这三处改动能蒙混过关；
6. 混合形态（逐集卡与课程册卡混用 / 逐集行与章节标题混排）。

每个测试断言 check_file() 产生 ERROR 且错误信息含可定位关键词；
部分测试另断言 CLI 退出码为 1。单集缺题面仍只是 WARN（见
test_v20261109_md_spec_contract.py::test_check_tool_flags_missing_question_and_eval），
本文件不改动该口径。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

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

URL_P1 = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=1"
URL_P2 = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=2"

# 控样：两集合规分集行，题面各不相同（P001 04:49=289s，P002 08:39=519s）。
VALID_MD = """# 控样｜逐集作业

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


def _assert_blocked(path: Path, *keywords: str) -> list[str]:
    """断言 check_file() 产生 ERROR，且错误信息含全部给定关键词。"""
    result = check_episode_md.check_file(path)
    assert result["errors"], f"{path.name} 应产生 ERROR，却通过了（WARN={result['warnings']}）"
    joined = " ".join(result["errors"])
    for keyword in keywords:
        assert keyword in joined, f"{path.name} 的 ERROR 里缺关键词 {keyword!r}：{result['errors']}"
    return result["errors"]


def _assert_cli_fails(path: Path) -> None:
    """断言 CLI 退出码为 1（有 ERROR 即失败）。"""
    proc = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), str(path)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert proc.returncode == 1, f"CLI 对 {path.name} 应 EXIT=1，实际 EXIT={proc.returncode}：{proc.stdout}"


def _build_spec_payload(path: Path) -> dict[str, Any]:
    """按本地解析结果生成规格 payload（生成端与校验端同源）。"""
    cards = md_parser.extract_episode_cards(path)
    episodes: list[dict[str, Any]] = []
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
    return md_spec.build_spec(episodes, source=path.name)


def _md_with_tampered_spec(
    tmp_path: Path, name: str, mutate: Callable[[dict[str, Any]], None]
) -> Path:
    """控样正文 + 被 mutate 篡改过的规格块（模拟规格块未同步）。"""
    path = _write(tmp_path, name, VALID_MD)
    payload = _build_spec_payload(path)
    mutate(payload)
    block = md_spec.render_spec_block(payload)
    path.write_text(
        path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + block + "\n",
        encoding="utf-8",
    )
    return path


# --- 控样与回归防护 -------------------------------------------------------


def test_valid_control_passes(tmp_path: Path) -> None:
    """控样必须通过：新检查不能对合规文件误报。"""
    path = _write(tmp_path, "valid.md", VALID_MD)
    result = check_episode_md.check_file(path)
    assert result["errors"] == []
    assert result["episode_count"] == 2


def test_unrecognized_file_still_only_warns(tmp_path: Path) -> None:
    """一张卡都没有、也没有疑似分集行的文件，仍只 WARN（不改旧口径）。"""
    path = _write(tmp_path, "note.md", "# 随手记\n\n今天把作业交了。\n")
    result = check_episode_md.check_file(path)
    assert result["errors"] == []
    assert any("没有识别到逐集卡" in text for text in result["warnings"])


# --- 1. 缺时长 ------------------------------------------------------------


def test_missing_duration_empty_segment(tmp_path: Path) -> None:
    """1a：时长段为空（- P001 标题｜｜url）——行被静默丢弃，必须 ERROR。"""
    text = VALID_MD.replace(
        "- P001 Python 入门第 1 讲｜04:49｜" + URL_P1,
        "- P001 Python 入门第 1 讲｜｜" + URL_P1,
    )
    path = _write(tmp_path, "neg1a.md", text)
    _assert_blocked(path, "分集行格式不合规", "P001")
    _assert_cli_fails(path)


def test_missing_duration_segment(tmp_path: Path) -> None:
    """1b：整段时长缺失（- P001 标题｜url）——行被静默丢弃，必须 ERROR。"""
    text = VALID_MD.replace(
        "- P001 Python 入门第 1 讲｜04:49｜" + URL_P1,
        "- P001 Python 入门第 1 讲｜" + URL_P1,
    )
    path = _write(tmp_path, "neg1b.md", text)
    _assert_blocked(path, "分集行格式不合规", "P001")
    _assert_cli_fails(path)


# --- 2. 约 20 分钟 --------------------------------------------------------


def test_approximate_duration(tmp_path: Path) -> None:
    """2：写“约 20 分钟”——解析不出真实时长，必须 ERROR。"""
    text = VALID_MD.replace(
        "- P001 Python 入门第 1 讲｜04:49｜" + URL_P1,
        "- P001 Python 入门第 1 讲｜约 20 分钟｜" + URL_P1,
    )
    path = _write(tmp_path, "neg2.md", text)
    _assert_blocked(path, "解析不出真实时长", "P001")
    _assert_cli_fails(path)


# --- 3. 半角分隔 ----------------------------------------------------------


def test_half_width_separators(tmp_path: Path) -> None:
    """3：半角分隔（P5:标题|19:59|url）——一张卡都认不出，必须 ERROR 而非 WARN。"""
    text = """# 反例 3｜半角分隔

## 逐集学习任务

- P1:Python 入门第 1 讲|04:49|https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
P2:Python 入门第 2 讲|08:39|https://www.bilibili.com/video/BV1tDsgzxECr/?p=2
"""
    path = _write(tmp_path, "neg3.md", text)
    result = check_episode_md.check_file(path)
    assert result["episode_count"] == 0
    _assert_blocked(path, "分集行格式不合规")
    _assert_cli_fails(path)


# --- 4. 章节题面 ----------------------------------------------------------


def test_chapter_level_question_shared(tmp_path: Path) -> None:
    """4：两集共用同一题面（章节题面复用）——不是逐集题面，必须 ERROR。"""
    text = VALID_MD.replace(
        "  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。",
        "  - 题目：本章小结：说明 Python 的核心概念并给出可验证的操作步骤。",
    ).replace(
        "  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。",
        "  - 题目：本章小结：说明 Python 的核心概念并给出可验证的操作步骤。",
    )
    path = _write(tmp_path, "neg4.md", text)
    _assert_blocked(path, "章节题面", "P001", "P002")
    _assert_cli_fails(path)


# --- 5. 规格块未同步 ------------------------------------------------------


def test_spec_episode_count_mismatch(tmp_path: Path) -> None:
    """5a：规格表头集数（3 集）与正文（2 集）不一致，必须 ERROR。"""
    path = _md_with_tampered_spec(
        tmp_path, "neg5a.md", lambda payload: payload.update(episode_count=3)
    )
    _assert_blocked(path, "规格块对账失败", "集数不一致")
    _assert_cli_fails(path)


def test_spec_total_seconds_mismatch(tmp_path: Path) -> None:
    """5b：规格表头总时长（9999s）与正文（808s）不一致，必须 ERROR。"""
    path = _md_with_tampered_spec(
        tmp_path, "neg5b.md", lambda payload: payload.update(total_seconds=9999)
    )
    _assert_blocked(path, "规格块对账失败", "总时长不一致")


def test_spec_episode_seconds_mismatch(tmp_path: Path) -> None:
    """5c：规格里 P001 的 sec（12345s）与分集行时长（289s）不一致，必须 ERROR。"""
    def _tamper(payload: dict[str, Any]) -> None:
        payload["episodes"][0]["sec"] = 12345

    path = _md_with_tampered_spec(tmp_path, "neg5c.md", _tamper)
    _assert_blocked(path, "规格块对账失败", "规格时长")


# --- 6. 混合形态 ----------------------------------------------------------


def test_mixed_episode_and_archive_cards(tmp_path: Path) -> None:
    """6a：同一文件里逐集卡与课程册卡混用，必须 ERROR。"""
    archive_block = """
L001 / 课程册卡一：Python 基础
01 课程册专题｜第 1 周｜L001｜00:05:00｜主责A、复核F
https://www.bilibili.com/video/BV1tDsgzxECr/?p=3
"""
    path = _write(tmp_path, "neg6a.md", VALID_MD.rstrip("\n") + "\n" + archive_block)
    _assert_blocked(path, "混合形态", "课程册卡")
    _assert_cli_fails(path)


def test_mixed_episode_rows_and_chapter_headings(tmp_path: Path) -> None:
    """6b：逐集行与章节标题混排，必须 ERROR。"""
    text = """# 反例 6b｜逐集行与章节标题混排

## 第一章 Python 基础

- P001 Python 入门第 1 讲｜04:49｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。

## 第二章 变量与类型

- P002 Python 入门第 2 讲｜08:39｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=2
  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
"""
    path = _write(tmp_path, "neg6b.md", text)
    _assert_blocked(path, "混合形态", "章节标题")
    _assert_cli_fails(path)
