"""A5 漂移检查测试：可见题目与评分块 questions 不一致时必须 ERROR。

3 例（临时 fixture，不依赖真实学生 MD）：
1. 一致通过：可见三问与评分块三问逐字一致；
2. 只改可见题目被拦：第 2 问改写后 ERROR 含“可见题目与评分块不同步”；
3. 题数对不上被拦：可见 2 问、评分块 3 问。
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

TOOLS_ROOT = CLIENT_ROOT.parent / "tools" / "verify"
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

import check_episode_md  # noqa: E402

URL_P1 = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=1"
URL_P2 = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=2"


def _eval_block(task_id, questions, seconds=289):
    payload = {"schema": "STUDYCHECK_EVAL_V1", "task_id": task_id,
               "watch_required_seconds": seconds, "video_duration_seconds": seconds,
               "total": 30,
               "questions": [{"id": f"Q{i}", "kind": "问答", "no": i, "question": q,
                              "points": 10, "reference_answer": "略",
                              "rubric": [{"point": "要点", "score": 10}]}
                             for i, q in enumerate(questions, start=1)]}
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii").rstrip("=")
    return f"<!--STUDYCHECK_EVAL_V1:{raw}-->"


def _md(q1_visible, q1_eval, q2_visible="第二问原文", q2_eval="第二问原文"):
    v = f"（1）{q1_visible}（2）{q2_visible}"
    e = [q1_eval, q2_eval]
    return f"""# 控样｜逐集作业

## 逐集学习任务

- P001 第 1 讲｜04:49｜{URL_P1}
  - 题目：{v}
{_eval_block("T001", e)}
- P002 第 2 讲｜08:39｜{URL_P2}
  - 题目：第 2 讲题目。
{_eval_block("T002", ["第 2 讲题目。"], seconds=519)}
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_eval_visible_in_sync_passes(tmp_path):
    path = _write(tmp_path, "sync.md", _md("第一问原文", "第一问原文"))
    result = check_episode_md.check_file(path)
    drift = [e for e in result["errors"] if "不同步" in e]
    assert not drift, drift


def test_eval_visible_drift_blocked(tmp_path):
    path = _write(tmp_path, "drift.md", _md("第一问被改写", "第一问原文"))
    result = check_episode_md.check_file(path)
    joined = " ".join(result["errors"])
    assert "可见题目与评分块不同步" in joined, result["errors"]
    assert "第1题题面不一致" in joined, result["errors"]


def test_eval_question_count_mismatch_blocked(tmp_path):
    path = _write(tmp_path, "count.md", _md("第一问原文", "第一问原文",
                                            q2_visible="第二问原文",
                                            q2_eval="第二问原文"))
    # 可见只有 1 个（1）标记段、评分块 2 题：改写可见行，去掉（2）段
    text = path.read_text(encoding="utf-8").replace("（2）第二问原文", "")
    path.write_text(text, encoding="utf-8")
    result = check_episode_md.check_file(path)
    joined = " ".join(result["errors"])
    assert "题数不一致" in joined, result["errors"]
