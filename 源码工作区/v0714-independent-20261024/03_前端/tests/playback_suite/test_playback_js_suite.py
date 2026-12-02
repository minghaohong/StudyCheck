"""播放器 JS 用例（21 条行为 + 1 条控件读写计数）。

设计上比原交付多做两件事：

1. **从活源重渲染**：`render_test_page.py` 用 `services/playback_page_service.render_player_page`
   现场生成播放器脚本，测的是**当前代码**，不是提交时的那一刻快照；
2. **不污染仓库**：渲染和运行都在 `tmp_path` 的副本里做，跑完不留脏文件。

原交付是把渲染结果写回 `fixtures/player_fixed.js`，两次跑之间会互相覆盖，也容易
出现"改了源码忘了重渲染、测的还是旧快照"的情况。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
JS_DIR = HERE / "js"
FRONTEND = HERE.parents[1]

# 这五个符号是 0.11.4 播放修复的落点；少了任何一个说明渲染出来的不是修复版代码。
REQUIRED_MARKERS = (
    "playbackHasStopped",
    "clearRecoveredStall",
    "retryGeneration",
    "measurePlayerSeek",
    "catSpriteWidths",
)


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，跳过播放器 JS 用例")
    return node


@pytest.fixture()
def js_workspace(tmp_path: Path) -> Path:
    """把 js 目录复制到临时目录，并从**活源**重新渲染播放器脚本。"""
    workspace = tmp_path / "js"
    shutil.copytree(JS_DIR, workspace)
    # 两个 .cjs 会把结果 JSON 写回自己的 results/，临时副本里得先有目录
    (workspace / "results").mkdir(exist_ok=True)
    env = {**os.environ, "STUDYCHECK_TEST_SOURCE": str(FRONTEND)}
    completed = subprocess.run(
        [sys.executable, "-B", str(workspace / "render_test_page.py")],
        cwd=str(workspace),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, f"渲染播放器脚本失败：{completed.stderr[-800:]}"
    rendered = (workspace / "fixtures" / "player_fixed.js").read_text(encoding="utf-8")
    missing = [marker for marker in REQUIRED_MARKERS if marker not in rendered]
    assert not missing, f"渲染结果里缺修复标记：{missing}（测到的不是修复版代码）"
    return workspace


def _run_node(workspace: Path, script: str) -> dict:
    completed = subprocess.run(
        [_node(), str(workspace / script)],
        cwd=str(workspace),
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, f"{script} 执行失败：{(completed.stderr or completed.stdout)[-1200:]}"
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - 只在脚本输出被改坏时触发
        raise AssertionError(f"{script} 没有输出可解析的 JSON：{completed.stdout[-500:]}") from exc


def test_playback_recovery_behaviour(js_workspace: Path) -> None:
    """24 条：卡顿判定/恢复/重试/计时口径，其中 2 条是「旧代码必须失败」的反向对照。

    计时口径从 21 条涨到 24 条，是因为 2026-11-19 加了「倍速计入绝对播放时长」：
    2 倍速、0.5 倍速、倍速下拖进度条各自要有一条，否则新口径只被正向证明一次，
    哪天回退成按墙钟记账也没人拦。
    """
    report = _run_node(js_workspace, "test_playback_recovery.cjs")
    assert report["failed"] == 0, report
    assert report["passed"] == 24, report
    names = report["results"]
    # 反向对照必须在场：没有它们，这个套件就只是"自己证明自己对"。
    assert any(name.startswith("Reproduces original") for name in names), names
    assert names.count("Reproduces original false alarm after pause") == 1
    assert "A long background gap is bounded by the credit cap, scaled by rate" in names


def test_player_controls_do_not_repeat_layout_reads(js_workspace: Path) -> None:
    """1 条：600 次同步的布局读取/写入次数，旧版 600/1200 必须降到 0/2。"""
    report = _run_node(js_workspace, "test_controls.cjs")
    assert report["failed"] == 0, report
    assert report["passed"] == 1

    original = report["original"]
    fixed = report["fixed"]
    assert original["reads"] == 600, "对照基准变了，说明用例没在测旧实现"
    assert fixed["reads"] == 0, "修复版仍在每帧读布局"
    assert fixed["writes"] <= 2, f"修复版写入次数 {fixed['writes']} 超出预期（缓存失效了？）"
    assert fixed["textWrites"] == 1 and fixed["ariaWrites"] == 1
