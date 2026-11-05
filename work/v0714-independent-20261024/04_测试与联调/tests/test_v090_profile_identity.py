"""v0.9.0 附带修复：状态快照里的身份读取（换机恢复 / 导出学习档案误报"未建立身份"）。

现象：界面左栏已经显示「姓名 + 学校」，但点「导出学习档案」提示
「导出失败：还没有建立学习身份，请先填写学校与姓名。」

根因：``web_desktop.state.snapshot()`` 把身份放在 ``profile`` 子字典里
（``profile.student_name`` / ``profile.school_name``），
而 ``web_desktop_app._identity_from_snapshot`` 直接读顶层
``snapshot["student_name"]``，永远取到空值。

影响面：``build_profile_export``（导出学习档案）、``build_device_state``
（换机恢复对比）、``_review_identity``（复盘中心）三处全部拿不到身份。
"""
from __future__ import annotations

import sys

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from web_desktop_app import _identity_from_snapshot  # noqa: E402


def test_reads_identity_from_profile_subdict() -> None:
    """真实快照结构：身份在 profile 子字典里。"""
    snapshot = {
        "app": {"name": "StudyCheck", "version": "0.9.0"},
        "profile": {"student_name": "梁培杰", "school_name": "广州新华学院"},
    }

    identity = _identity_from_snapshot(snapshot)

    assert identity == {
        "student_name": "梁培杰",
        "school_name": "广州新华学院",
        "student_id": "",
    }


def test_profile_wins_over_legacy_top_level() -> None:
    """顶层字段保留兼容，但 profile 优先。"""
    snapshot = {
        "student_name": "旧名字",
        "school_name": "旧学校",
        "profile": {"student_name": "梁培杰", "school_name": "广州新华学院"},
    }

    identity = _identity_from_snapshot(snapshot)

    assert identity["student_name"] == "梁培杰"
    assert identity["school_name"] == "广州新华学院"


def test_legacy_top_level_only_still_works() -> None:
    """老快照只有顶层字段时不能回归。"""
    identity = _identity_from_snapshot({"student_name": "梁培杰", "school_name": "广州新华学院"})

    assert identity["student_name"] == "梁培杰"
    assert identity["school_name"] == "广州新华学院"


def test_blank_values_are_stripped_to_empty() -> None:
    """空白不能当成身份，否则会发出无效请求。"""
    identity = _identity_from_snapshot({"profile": {"student_name": "   ", "school_name": ""}})

    assert identity == {"student_name": "", "school_name": "", "student_id": ""}
