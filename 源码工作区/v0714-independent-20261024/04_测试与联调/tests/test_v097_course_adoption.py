"""v0.9.7：换文件名 / 换课程册后，学习进度必须能接上。

背景（2026-10-28 用户口径）：
    「不能更新了他们学一半的东西全没了，要保留学习进度继续学习。」

进度挂在 ``progress.json`` 的 ``courses[course_key]`` 下，而 course_key 是
「文件名 + md 绝对路径」的哈希。改名、挪目录、"另存为一份新的"、换课程册，
都会换 key，界面于是显示 0/133 —— 数据还在磁盘上，只是新课程没去认领。

这组测试锁住认领规则：
    - 同一份内容（content_key 相同）换位置 → 必须认领；
    - 内容变了但视频重合 ≥60% → 认领（课程册升版）；
    - 重合不足 → 不认领（宁可当新课程，也不能把别人/上一份作业的答案带进来）；
    - 旧课程必须原样保留，出了问题还能按 key 找回。
"""
from __future__ import annotations

import sys

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import course_adoption  # noqa: E402


def _item(*, completed: bool = False, homework: str = "") -> dict:
    return {
        "completed": completed,
        "homework_status": homework,
        "files": [],
        "watch_summary": {"effective_watch_ratio": 0.9},
    }


def _course(content_key: str, items: dict, download_dir: str, updated_at: str = "2026-10-28 20:00:00") -> dict:
    return {
        "markdown_path": r"C:\Users\stu\Desktop\旧作业.md",
        "content_key": content_key,
        "download_dir": download_dir,
        "items": items,
        "updated_at": updated_at,
    }


def test_same_content_new_path_is_adopted(tmp_path):
    """同一份 md 改名/挪位置：进度必须整份接过来，下载目录继续用旧的。"""
    old_dir = tmp_path / "旧作业"
    old_dir.mkdir()
    (old_dir / "Day01").mkdir()

    courses = {
        "旧作业_abc123": _course(
            "作业_ff00aa11",
            {"v1": _item(completed=True, homework="saved"), "v2": _item(completed=True)},
            str(old_dir),
        )
    }
    adopted = course_adoption.adopt_previous_course(
        courses,
        new_key="新作业_def456",
        content_key="作业_ff00aa11",
        video_ids={"v1", "v2"},
        new_download_dir=str(tmp_path / "新作业"),
        now_text="2026-10-28 23:00:00",
    )

    assert adopted is not None
    assert adopted["adopted_from"] == "旧作业_abc123"
    assert adopted["adoption_reason"] == "same_content"
    assert set(adopted["items"]) == {"v1", "v2"}
    assert adopted["adopted_completed_count"] == 2
    # 旧目录里还有下载好的视频和 task json，必须继续用，不能换新目录
    assert adopted["download_dir"] == str(old_dir)


def test_same_content_renamed_md_is_adopted(tmp_path):
    """旧内容键含文件名，同一正文改名也要保留学习进度。"""
    courses = {"old": _course("旧文件_0123456789ab", {"v1": _item(completed=True)}, str(tmp_path))}
    adopted = course_adoption.adopt_previous_course(
        courses, new_key="new", content_key="新文件_0123456789ab",
        video_ids={"v1"}, new_download_dir=str(tmp_path / "new"), now_text="now",
    )
    assert adopted is not None
    assert adopted["items"]["v1"]["completed"] is True


def test_same_student_course_revision_restores_watch_without_old_answers(tmp_path):
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    donor = _course(
        "旧版_0123456789ab",
        {"v0": _item(completed=True),
         "v1": {**_item(completed=True, homework="saved"), "completed_at": "2026-11-01", "note": "旧答案"},
         "v2": _item(completed=False)},
        str(old_dir),
    )
    donor["markdown_path"] = str(tmp_path / "26-GL-012_连梓浩_旧版.md")
    donor["title"] = "连梓浩｜个人课程逐集学习作业"
    adopted = course_adoption.adopt_previous_course(
        {"old": donor}, new_key="new", content_key="新版_abcdef012345",
        video_ids={"v1", "v2"}, new_download_dir=str(tmp_path / "new"), now_text="now",
        new_markdown_path=str(tmp_path / "26-GL-012_连梓浩_续学版.md"), new_title=donor["title"],
    )
    assert adopted is not None
    assert adopted["adoption_reason"] == "same_course_watch_only"
    assert adopted["items"]["v1"]["completed"] is True
    assert "homework_status" not in adopted["items"]["v1"]
    assert "note" not in adopted["items"]["v1"]
    assert adopted["download_dir"] == str(tmp_path / "new")
    assert adopted["baseline_total_count"] == 1
    assert adopted["baseline_completed_count"] == 1


def test_revision_without_generated_owner_id_restores_watch_only(tmp_path):
    """普通同学的 MD 没有 26-XX-000 编号时也不能在升级后显示零进度。"""
    donor = _course(
        "旧版_0123456789ab",
        {
            "v1": {**_item(completed=True, homework="saved"), "note": "旧答案"},
            "v2": _item(completed=False),
        },
        str(tmp_path / "old"),
    )
    donor["markdown_path"] = str(tmp_path / "第一周旧版.md")
    donor["title"] = "Codex 第一周学习作业"

    adopted = course_adoption.adopt_previous_course(
        {"old": donor}, new_key="new", content_key="新版_abcdef012345",
        video_ids={"v1", "v2"}, new_download_dir=str(tmp_path / "new"), now_text="now",
        new_markdown_path=str(tmp_path / "第一周新版.md"), new_title=donor["title"],
    )

    assert adopted is not None
    assert adopted["adoption_reason"] == "same_course_watch_only"
    assert adopted["items"]["v1"]["completed"] is True
    assert "homework_status" not in adopted["items"]["v1"]
    assert "note" not in adopted["items"]["v1"]


def test_existing_zero_progress_shell_is_repaired_without_old_answers(tmp_path):
    donor = _course(
        "旧版_0123456789ab",
        {"v1": {**_item(completed=True, homework="saved"), "note": "绝不能迁移"}, "v2": _item()},
        str(tmp_path / "old"),
    )
    donor["title"] = "第一周学习作业"
    donor["markdown_path"] = str(tmp_path / "旧版.md")
    current = _course(
        "新版_abcdef012345",
        {"v1": _item(completed=False), "v2": _item(completed=False)},
        str(tmp_path / "new"),
    )
    current["title"] = donor["title"]
    current["markdown_path"] = str(tmp_path / "新版.md")
    courses = {"old": donor, "new": current}

    changed = course_adoption.repair_existing_course(
        courses, course_key="new", content_key=current["content_key"],
        video_ids={"v1", "v2"}, new_download_dir=current["download_dir"], now_text="now",
        new_markdown_path=current["markdown_path"], new_title=current["title"],
    )

    assert changed is True
    assert current["items"]["v1"]["completed"] is True
    assert current["items"]["v1"].get("homework_status") == ""
    assert "note" not in current["items"]["v1"]
    assert current["adopted_from"] == "old"


def test_other_students_video_overlap_does_not_restore(tmp_path):
    donor = _course("旧版_0123456789ab", {"v1": _item(completed=True)}, str(tmp_path))
    donor["markdown_path"] = str(tmp_path / "26-GL-011_王淑彩.md")
    donor["title"] = "个人课程逐集学习作业"
    adopted = course_adoption.adopt_previous_course(
        {"old": donor}, new_key="new", content_key="新版_abcdef012345",
        video_ids={"v1"}, new_download_dir=str(tmp_path / "new"), now_text="now",
        new_markdown_path=str(tmp_path / "26-GL-012_连梓浩.md"), new_title=donor["title"],
    )
    assert adopted is None


def test_lian_zihao_54_to_44_keeps_fourteen_completed_in_total(tmp_path):
    donor = _course(
        "旧版_0123456789ab",
        {f"v{i}": {"completed": i <= 14, "active": True, "homework_status": "saved"} for i in range(1, 55)},
        str(tmp_path),
    )
    donor["markdown_path"] = str(tmp_path / "26-GL-012_连梓浩_原版.md")
    donor["title"] = "连梓浩｜个人课程逐集学习作业"
    adopted = course_adoption.adopt_previous_course(
        {"old": donor}, new_key="new", content_key="续学版_abcdef012345",
        video_ids={f"v{i}" for i in range(11, 55)}, new_download_dir=str(tmp_path / "new"), now_text="now",
        new_markdown_path=str(tmp_path / "26-GL-012_连梓浩_续学版.md"), new_title=donor["title"],
    )
    assert adopted is not None
    assert adopted["baseline_total_count"] == 10
    assert adopted["baseline_completed_count"] == 10
    assert adopted["adopted_completed_count"] == 4
    assert adopted["baseline_completed_count"] + adopted["adopted_completed_count"] == 14


def test_different_markdown_does_not_adopt_by_video_overlap(tmp_path):
    """不同作业可以共用视频，不能据此复制上一份的答案与进度。"""
    old_dir = tmp_path / "V10"
    old_dir.mkdir()
    (old_dir / "Day01").mkdir()

    courses = {
        "V10_第1周_old111": _course(
            "V10_第1周_1111",
            {"v1": _item(completed=True), "v2": _item(), "v3": _item(completed=True)},
            str(old_dir),
        )
    }
    adopted = course_adoption.adopt_previous_course(
        courses,
        new_key="V11_第1周_new222",
        content_key="V11_第1周_2222",
        video_ids={"v1", "v2", "v3", "v4"},
        new_download_dir=str(tmp_path / "V11"),
        now_text="2026-10-28 23:00:00",
    )

    assert adopted is None


def test_low_overlap_is_not_adopted(tmp_path):
    """重合度不足：宁可当新课程，也不能把别的作业答案带进来。"""
    courses = {
        "别的课_x": _course("别的课_x", {"a1": _item(completed=True)}, str(tmp_path),),
    }
    adopted = course_adoption.adopt_previous_course(
        courses,
        new_key="新作业_y",
        content_key="新作业_y",
        video_ids={"v1", "v2", "v3"},
        new_download_dir=str(tmp_path),
        now_text="2026-10-28 23:00:00",
    )
    assert adopted is None


def test_empty_course_is_ignored(tmp_path):
    courses = {"空的_z": _course("空的_z", {}, str(tmp_path))}
    adopted = course_adoption.adopt_previous_course(
        courses,
        new_key="新作业",
        content_key="空的_z",
        video_ids={"v1"},
        new_download_dir=str(tmp_path),
        now_text="2026-10-28 23:00:00",
    )
    assert adopted is None


def test_donor_course_is_not_mutated(tmp_path):
    """认领只做深拷贝：旧课程必须一字不动，认错时还能找回来。"""
    old_dir = tmp_path / "旧"
    old_dir.mkdir()
    (old_dir / "Day01").mkdir()
    donor_items = {"v1": _item(completed=True)}
    courses = {"旧_a": _course("作业_aa", donor_items, str(old_dir))}

    adopted = course_adoption.adopt_previous_course(
        courses,
        new_key="新_b",
        content_key="作业_aa",
        video_ids={"v1"},
        new_download_dir=str(tmp_path),
        now_text="2026-10-28 23:00:00",
    )
    assert adopted is not None
    adopted["items"]["v1"]["completed"] = False
    assert courses["旧_a"]["items"]["v1"]["completed"] is True


def test_notice_text_mentions_counts():
    course = {
        "adopted_from": "旧_a",
        "adopted_item_count": 133,
        "adopted_completed_count": 40,
    }
    assert course_adoption.adoption_notice(course) == "已接续原有学习进度：133 个视频的记录（其中完成 40 个）"
    assert course_adoption.adoption_notice({}) == ""
