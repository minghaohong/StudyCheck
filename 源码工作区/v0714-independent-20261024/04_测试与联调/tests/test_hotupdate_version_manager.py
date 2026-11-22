# -*- coding: utf-8 -*-
"""热更新版本管理（update.version_manager）的测试。

锁定的都是"错了就会让学生用不了"的行为：

1. 指针切换必须原子（断电只能得到旧指针或新指针）；
2. 连续 2 次启动失败必须自动回滚，且坏版本不能再被激活；
3. 待激活版本只有自检 ok=True 才会被激活；
4. 版本号必须防路径穿越；
5. 回滚没有 previous 时不能把指针写坏。
"""

import json
import os
import sys

import pytest

from tests._layout import client_root

# 旧写法把路径写死成 `../source/debug`——那是 11-09 目录中文化改名之前的布局
# （work/ → 源码工作区/，source/ → 03_前端/）。改名后这个模块在 import 阶段就
# `ModuleNotFoundError`，整份用例（5 组热更新行为）从那天起一次都没跑过，
# 而 pytest 只把它算成 1 error、混在几百行输出里。改用布局助手，两种形态都能定位。
sys.path.insert(0, str(client_root()))

from update import version_manager as vm  # noqa: E402


def make_version(tmp_path, version, exe_name="StudyCheck.exe"):
    """造一个版本目录：versions/<version>/system/StudyCheck.exe"""
    directory = tmp_path / "versions" / version
    (directory / "system").mkdir(parents=True, exist_ok=True)
    exe = directory / "system" / exe_name
    exe.write_text("fake", encoding="utf-8")
    return directory, exe


@pytest.fixture()
def base(tmp_path):
    return vm.ensure_layout(tmp_path / "app")


# ---------------------------------------------------------------------------
# 版本号与比较
# ---------------------------------------------------------------------------


def test_safe_version_rejects_path_traversal():
    for bad in ("../../etc", "../evil", ".", "..", ".hidden", "1/2", "a b"):
        with pytest.raises(vm.InvalidVersionError):
            vm.safe_version(bad)


def test_safe_version_accepts_normal_versions():
    assert vm.safe_version("0.7.4") == "0.7.4"
    assert vm.safe_version("v1.0.0-rc1") == "v1.0.0-rc1"


def test_is_newer_compares_component_wise():
    """0.7.10 必须比 0.7.9 新 —— 字符串比较会判反。"""
    assert vm.is_newer("0.7.10", "0.7.9") is True
    assert vm.is_newer("0.7.9", "0.7.10") is False
    assert vm.is_newer("1.0.0", "0.99.99") is True
    assert vm.is_newer("0.7.4", "0.7.4") is False


# ---------------------------------------------------------------------------
# 布局与原子写
# ---------------------------------------------------------------------------


def test_ensure_layout_creates_user_data_outside_versions(base):
    assert (base.base / "user_data").is_dir()
    assert (base.base / "versions").is_dir()
    # user_data 必须在版本目录之外，换版本才不会丢数据
    assert base.user_data_dir.parent == base.base


def test_atomic_write_json_is_readable_and_durable(base):
    vm.atomic_write_json(base.current_json, {"version": "0.7.3"})
    assert json.loads(base.current_json.read_text(encoding="utf-8"))["version"] == "0.7.3"
    # 不能留下 .tmp 残留
    assert not list(base.base.glob("*.tmp"))


def test_read_json_returns_empty_on_corrupt_file(base):
    base.current_json.write_text("{not json", encoding="utf-8")
    assert vm.read_json(base.current_json) == {}


def test_read_json_returns_empty_on_missing_file(base):
    assert vm.read_json(base.base / "nope.json") == {}


# ---------------------------------------------------------------------------
# 激活与回滚
# ---------------------------------------------------------------------------


def test_activate_records_previous_for_rollback(base):
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")

    vm.activate(base.base, "0.7.3")
    first = vm.read_current(base.base)
    assert first["version"] == "0.7.3"
    assert first["previous"] == {}

    second = vm.activate(base.base, "0.7.4")
    assert second["version"] == "0.7.4"
    assert second["previous"]["version"] == "0.7.3"


def test_activate_same_version_does_not_overwrite_previous(base):
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")
    again = vm.activate(base.base, "0.7.4")
    assert again["previous"]["version"] == "0.7.3"


def test_activate_missing_version_raises(base):
    with pytest.raises(vm.VersionNotFoundError):
        vm.activate(base.base, "9.9.9")


def test_rollback_restores_previous_and_marks_bad(base):
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")

    rolled = vm.rollback(base.base)
    assert rolled["version"] == "0.7.3"
    assert rolled["rolled_back_from"] == "0.7.4"
    # 坏版本必须被改名，防止再次激活
    assert (base.base / "versions" / "0.7.4.bad").exists()
    assert not (base.base / "versions" / "0.7.4").exists()
    assert vm.read_current(base.base)["version"] == "0.7.3"


def test_rollback_without_previous_raises_and_keeps_pointer(base):
    make_version(base.base, "0.7.3")
    vm.activate(base.base, "0.7.3")
    with pytest.raises(vm.NothingToRollbackError):
        vm.rollback(base.base)
    assert vm.read_current(base.base)["version"] == "0.7.3"


def test_mark_bad_returns_empty_for_missing_version(base):
    assert vm.mark_bad(base.base, "9.9.9") == ""


# ---------------------------------------------------------------------------
# 启动自检与自动回滚
# ---------------------------------------------------------------------------


def test_start_ok_clears_fail_count_and_pending(base):
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")
    vm.write_pending(base.base, "0.7.4", ok=True)

    result = vm.record_start_result(base.base, ok=True)
    assert result["action"] == "continue"
    assert vm.read_current(base.base)["fail_count"] == 0
    assert vm.read_pending(base.base) == {}


def test_two_start_failures_trigger_auto_rollback(base):
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")

    first = vm.record_start_result(base.base, ok=False, message="missing dll")
    assert first["action"] == "retry"
    assert first["remaining"] == 1

    second = vm.record_start_result(base.base, ok=False, message="missing dll")
    assert second["action"] == "rollback"
    assert second["to"] == "0.7.3"
    assert vm.read_current(base.base)["version"] == "0.7.3"


def test_start_failure_without_previous_stays_put(base):
    make_version(base.base, "0.7.3")
    vm.activate(base.base, "0.7.3")
    vm.record_start_result(base.base, ok=False)
    result = vm.record_start_result(base.base, ok=False)
    assert result["action"] == "stay"
    assert result["reason"] == "no_previous_version"


def test_record_start_result_without_pointer_is_noop(base):
    assert vm.record_start_result(base.base, ok=False)["action"] == "noop"


# ---------------------------------------------------------------------------
# 待激活版本
# ---------------------------------------------------------------------------


def test_pending_with_ok_false_is_not_activated(base):
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.write_pending(base.base, "0.7.4", ok=False, message="self-check failed")

    plan = vm.startup_plan(base.base, str(base.base / "versions" / "0.7.3" / "system" / "StudyCheck.exe"))
    assert plan["action"] == "continue"
    assert vm.read_current(base.base)["version"] == "0.7.3"


def test_pending_with_ok_true_activates_next_start(base):
    make_version(base.base, "0.7.3")
    _, new_exe = make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.write_pending(base.base, "0.7.4", ok=True)

    plan = vm.startup_plan(base.base, str(base.base / "versions" / "0.7.3" / "system" / "StudyCheck.exe"))
    assert plan["action"] == "handoff"
    assert plan["version"] == "0.7.4"
    assert plan["target"] == str(new_exe)
    assert vm.read_pending(base.base) == {}


# ---------------------------------------------------------------------------
# 启动标记：区分「上次没起来」和「压根没启动过」
# ---------------------------------------------------------------------------


def test_start_marker_is_written_and_cleared(base):
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.4")

    vm.mark_start_begin(base.base)
    assert vm.read_json(base.base / "start_marker.json")["version"] == "0.7.4"

    vm.mark_start_ready(base.base)
    assert vm.consume_start_marker(base.base) == {}
    assert vm.read_current(base.base)["fail_count"] == 0


def test_leftover_start_marker_counts_as_failure(base):
    """标记没被清掉 = 上次界面没起来，这次启动必须记一次失败。"""
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")

    vm.mark_start_begin(base.base)           # 第一次启动，界面没起来
    leftover = vm.consume_start_marker(base.base)
    assert leftover["version"] == "0.7.4"
    first = vm.record_start_result(base.base, ok=False)
    assert first["action"] == "retry"

    vm.mark_start_begin(base.base)           # 第二次启动，又没起来
    assert vm.consume_start_marker(base.base)["version"] == "0.7.4"
    second = vm.record_start_result(base.base, ok=False)
    assert second["action"] == "rollback"
    assert vm.read_current(base.base)["version"] == "0.7.3"


def test_successful_start_resets_fail_count(base):
    make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")

    vm.record_start_result(base.base, ok=False)
    assert vm.read_current(base.base)["fail_count"] == 1

    vm.mark_start_ready(base.base)
    assert vm.read_current(base.base)["fail_count"] == 0


def test_consume_start_marker_on_missing_file(base):
    assert vm.consume_start_marker(base.base) == {}


# ---------------------------------------------------------------------------
# 启动决策
# ---------------------------------------------------------------------------


def test_startup_plan_continues_when_at_current_version(base):
    _, exe = make_version(base.base, "0.7.3")
    vm.activate(base.base, "0.7.3")
    plan = vm.startup_plan(base.base, str(exe))
    assert plan["action"] == "continue"
    assert plan["reason"] == "at_current_version"


def test_startup_plan_hands_off_when_pointer_points_elsewhere(base):
    make_version(base.base, "0.7.3")
    _, new_exe = make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")
    old_exe = base.base / "versions" / "0.7.3" / "system" / "StudyCheck.exe"

    plan = vm.startup_plan(base.base, str(old_exe))
    assert plan["action"] == "handoff"
    assert plan["target"] == str(new_exe)


def test_startup_plan_hands_off_to_previous_after_auto_rollback(base):
    """连续失败已在自检计数里回滚完毕，下次启动要能把老 exe 交接回旧版本。"""
    _, old_exe = make_version(base.base, "0.7.3")
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")
    vm.record_start_result(base.base, ok=False)
    vm.record_start_result(base.base, ok=False)

    new_exe = base.base / "versions" / "0.7.4" / "system" / "StudyCheck.exe"
    plan = vm.startup_plan(base.base, str(new_exe))
    assert plan["action"] == "handoff"
    assert plan["version"] == "0.7.3"
    assert plan["target"] == str(old_exe)


def test_startup_plan_rollback_unavailable_keeps_running(base):
    """失败到上限但回滚不了（没有 previous）时，不能把学生卡在启动不了的状态。"""
    make_version(base.base, "0.7.4")
    vm.activate(base.base, "0.7.4")
    current = vm.read_current(base.base)
    current["fail_count"] = vm.MAX_START_FAILURES
    vm.atomic_write_json(base.current_json, current)

    plan = vm.startup_plan(base.base, str(base.base / "versions" / "0.7.4" / "system" / "StudyCheck.exe"))
    assert plan["action"] == "continue"
    assert plan["reason"] == "rollback_unavailable"


def test_startup_plan_survives_missing_pointer_target(base):
    """指针指向的 exe 被人删掉了 —— 宁可继续跑当前进程，也不要空指针启动。"""
    import shutil

    make_version(base.base, "0.7.3")
    vm.activate(base.base, "0.7.3")
    shutil.rmtree(base.base / "versions" / "0.7.3")

    plan = vm.startup_plan(base.base, str(base.base / "elsewhere.exe"))
    assert plan["action"] == "continue"
    assert plan["reason"] == "pointer_target_missing"


def test_startup_plan_without_pointer_is_continue(base):
    plan = vm.startup_plan(base.base, str(base.base / "some.exe"))
    assert plan["action"] == "continue"
    assert plan["reason"] == "no_pointer"


# ---------------------------------------------------------------------------
# 版本登记、列举与清理
# ---------------------------------------------------------------------------


def test_register_version_copies_and_detects_exe(tmp_path, base):
    source = tmp_path / "unpacked"
    (source / "system").mkdir(parents=True)
    (source / "system" / "StudyCheck.exe").write_text("x", encoding="utf-8")

    info = vm.register_version(base.base, "0.7.4", source)
    assert info["version"] == "0.7.4"
    assert info["ready"] is True
    assert (base.base / "versions" / "0.7.4" / "system" / "StudyCheck.exe").exists()
    # staging 目录必须被清掉，不能留下半成品
    assert not (base.base / "versions" / "0.7.4.staging").exists()


def test_register_version_without_exe_is_not_ready(tmp_path, base):
    source = tmp_path / "unpacked"
    source.mkdir()
    (source / "readme.txt").write_text("x", encoding="utf-8")
    info = vm.register_version(base.base, "0.7.4", source)
    assert info["ready"] is False


def test_list_versions_sorted_and_flags_bad(base):
    for version in ("0.7.10", "0.7.9", "0.7.3"):
        make_version(base.base, version)
    vm.activate(base.base, "0.7.3")
    vm.mark_bad(base.base, "0.7.9")

    items = vm.list_versions(base.base)
    assert [item["version"] for item in items] == ["0.7.3", "0.7.9", "0.7.10"]
    bad = next(item for item in items if item["version"] == "0.7.9")
    assert bad["bad"] is True
    assert bad["dir_name"] == "0.7.9.bad"


def test_cleanup_keeps_current_and_previous(base):
    for version in ("0.7.1", "0.7.2", "0.7.3", "0.7.4"):
        make_version(base.base, version)
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")

    removed = vm.cleanup_versions(base.base, keep=2)
    remaining = {item["version"] for item in vm.list_versions(base.base)}
    assert "0.7.4" in remaining  # current
    assert "0.7.3" in remaining  # previous
    assert removed


def test_cleanup_removes_bad_versions_first(base):
    for version in ("0.7.1", "0.7.2", "0.7.3", "0.7.4"):
        make_version(base.base, version)
    vm.activate(base.base, "0.7.3")
    vm.activate(base.base, "0.7.4")
    vm.mark_bad(base.base, "0.7.1")

    vm.cleanup_versions(base.base, keep=3)
    assert not (base.base / "versions" / "0.7.1.bad").exists()


# ---------------------------------------------------------------------------
# 安装根目录识别
# ---------------------------------------------------------------------------


def test_detect_base_from_exe_under_versions(base):
    _, exe = make_version(base.base, "0.7.4")
    assert vm.detect_base_from_exe(exe) == base.base.resolve()


def test_detect_base_from_exe_outside_versions(tmp_path):
    exe = tmp_path / "Program Files" / "StudyCheck" / "system" / "StudyCheck.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("x", encoding="utf-8")
    assert vm.detect_base_from_exe(exe) is None
