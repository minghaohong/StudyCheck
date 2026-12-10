"""论文计数刷新回归（E7，release 074）。

根因：后端 /api/thesis/list 的 stats 一直正确（total 与 papers 长度一致），
前端 thesis.js 在添加/删除/导入后只刷新列表、不刷新 stats，重进页面也不刷新。
修法：三处 render() 后补 refreshStatsOnly()（重拉 list 取 stats）。

形态：node + 最小 DOM stub 跑真实 thesis.js（同 playback_suite 的节点单测形态，
不用 jsdom——MING 上没有 jsdom，node 有；缺 node 时跳过，见 _node）。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
FRONTEND = HERE.parent
PROBE = HERE / "test_thesis_stats_refresh.cjs"
THESIS_JS = FRONTEND / "web_ui_probe" / "thesis.js"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，跳过论文计数刷新探针")
    return node


def test_thesis_stats_refresh_add_delete() -> None:
    """添加后 #statTotal 立即 +1、删除后立即 -1（不离页、不调 refresh）。"""
    completed = subprocess.run(
        [_node(), str(PROBE), str(FRONTEND / "web_ui_probe")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, (
        "论文计数刷新探针失败：\n" + (completed.stdout or "")[-1500:] + (completed.stderr or "")[-500:]
    )


def test_thesis_stats_refresh_branches_wired() -> None:
    """三处增删改分支（添加/删除/文件导入）render() 后都调 refreshStatsOnly()。"""
    src = THESIS_JS.read_text(encoding="utf-8")
    assert src.count("refreshStatsOnly();") >= 4, "refreshStatsOnly 调用点少于 4 处（应有 4 处调用）"
    for marker in (
        "papers = result.papers || [];\n        currentId = result.paper && result.paper.id;",
        "papers = result.papers || [];\n        currentId = papers.length ? papers[0].id : null;",
        "papers = (updated && updated.papers) || added.papers || papers;",
    ):
        idx = src.find(marker)
        assert idx >= 0, f"分支锚点丢失：{marker[:40]}"
        seg = src[idx: idx + 600]
        assert "render();" in seg and "refreshStatsOnly();" in seg, f"分支未接 refreshStatsOnly：{marker[:40]}"
        assert seg.index("refreshStatsOnly();") > seg.index("render();"), "refreshStatsOnly 必须在 render() 之后"
