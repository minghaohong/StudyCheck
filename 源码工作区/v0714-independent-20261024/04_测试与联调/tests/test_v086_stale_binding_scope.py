# -*- coding: utf-8 -*-
"""v0.8.6 回归：学生没改作业，不能被判「作业在 AI 自查期间已更新」。

根因：``run_student_codex_check`` 用整个作业目录的字节哈希做自查前后比对，
而 ``05_submit`` 下的正式提交文件是**程序在每次自查前自动再生**的，不是学生
手写内容。只要它（或任何程序自动生成物）在 Codex 跑的这几分钟里被重写一次，
本次结果就被判 stale 作废，学生看到的结论变成「旧结果未应用」。

同时 ``web_desktop/actions.py`` 把云端结果默认成 ``{"skipped": True}``，
自查没通过时前端就渲染成「未提交云端（云端未配置）」—— 云端其实配好了。

本用例锁死三件事：
1. 只有 05_submit 变化 → 学生作答指纹不变（不作废），整目录指纹变化（可提示）；
2. 学生作答（homework/）变化 → 学生作答指纹必须变化（必须作废）；
3. review_file_digests 能定位到具体是哪些文件变了，便于排查。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from storage import submission_store  # noqa: E402


def _seed(source: Path) -> None:
    (source / "homework").mkdir(parents=True)
    (source / "05_submit").mkdir(parents=True)
    (source / "homework" / "answers.json").write_text('{"q1": "原始答案"}', encoding="utf-8")
    (source / "05_submit" / "Day01_作业.md").write_text("# 正式提交\n\n原始版本", encoding="utf-8")
    # 播放/下载产生的动态文件必须被排除，否则每次自查都"变化"
    (source / "watch_log.json").write_text("[]", encoding="utf-8")


def test_regenerated_submit_file_does_not_invalidate_student_answers(tmp_path: Path) -> None:
    source = tmp_path / "day01"
    _seed(source)

    answer_before = submission_store.answer_content_sha256(source)
    full_before = submission_store.review_content_sha256(source)

    # 程序重新生成正式提交文件（自查前后都会发生）
    (source / "05_submit" / "Day01_作业.md").write_text("# 正式提交\n\n重新生成版本", encoding="utf-8")

    assert submission_store.answer_content_sha256(source) == answer_before
    assert submission_store.review_content_sha256(source) != full_before


def test_student_answer_change_must_invalidate(tmp_path: Path) -> None:
    source = tmp_path / "day01"
    _seed(source)

    answer_before = submission_store.answer_content_sha256(source)
    full_before = submission_store.review_content_sha256(source)
    (source / "homework" / "answers.json").write_text('{"q1": "改过的答案"}', encoding="utf-8")

    assert submission_store.answer_content_sha256(source) != answer_before
    assert submission_store.review_content_sha256(source) != full_before


def test_resaving_same_answers_during_review_does_not_invalidate(tmp_path: Path) -> None:
    source = tmp_path / "day01"
    homework = source / "homework"
    homework.mkdir(parents=True)
    (homework / "answers.json").write_text(
        '{"answers":{"q1":"正确答案"},"attachments":{},"updated_at":"10:00"}', encoding="utf-8"
    )
    (homework / "answers.md").write_text("保存时间：10:00\n正确答案", encoding="utf-8")
    before = submission_store.answer_content_sha256(source)
    (homework / "answers.json").write_text(
        '{"updated_at":"10:01","attachments":{},"answers":{"q1":"正确答案"}}', encoding="utf-8"
    )
    (homework / "answers.md").write_text("保存时间：10:01\n正确答案", encoding="utf-8")
    assert submission_store.answer_content_sha256(source) == before
    (homework / "answers.json").write_text(
        '{"updated_at":"10:02","attachments":{},"answers":{"q1":"错误答案"}}', encoding="utf-8"
    )
    assert submission_store.answer_content_sha256(source) != before


def test_digest_diff_points_at_the_changed_file(tmp_path: Path) -> None:
    source = tmp_path / "day01"
    _seed(source)

    before = submission_store.review_file_digests(source)
    (source / "05_submit" / "Day01_作业.md").write_text("# 正式提交\n\nv2", encoding="utf-8")
    (source / "homework" / "answers.json").write_text('{"q1": "改过的答案"}', encoding="utf-8")
    after = submission_store.review_file_digests(source)

    changed = sorted(
        path for path in set(before) | set(after) if before.get(path) != after.get(path)
    )
    assert changed == ["05_submit/Day01_作业.md", "homework/answers.json"]

    # 只看学生作答时，自动生成物不应出现在指纹集合里
    assert set(submission_store.review_file_digests(source, include_generated=False)) == {
        "homework/answers.json"
    }


def test_dynamic_playback_files_are_ignored(tmp_path: Path) -> None:
    source = tmp_path / "day01"
    _seed(source)
    before = submission_store.review_content_sha256(source)

    (source / "watch_log.json").write_text('[{"seconds": 999}]', encoding="utf-8")
    (source / "download_log.txt").write_text("downloaded", encoding="utf-8")

    assert submission_store.review_content_sha256(source) == before


@pytest.mark.parametrize("include_generated", [True, False])
def test_empty_directory_falls_back_to_tree_hash(tmp_path: Path, include_generated: bool) -> None:
    source = tmp_path / "empty_day"
    source.mkdir()
    (source / "video.mp4").write_bytes(b"fake")

    digest = submission_store.review_content_sha256(source, include_generated=include_generated)
    assert len(digest) == 64
    # 没有任何作答/提交文件时，两种口径都必须退回整目录哈希，不能返回空集合哈希
    assert digest == submission_store.source_content_sha256(source)
