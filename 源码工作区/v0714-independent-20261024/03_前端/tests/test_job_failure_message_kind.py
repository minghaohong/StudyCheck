"""任务失败文案分类回归（2026-11-20 现场 P0）。

现场：网络超时/档案过大被 _job_failure 无条件套进 write_guard 的
「写入失败（…）。请关闭 Word/WPS…修复权限」模板，学生完全被误导。

守两条对称边界：
- 网络/云端类异常 → 透传对症消息，不出现「写入失败/修复权限」；
- 真写盘异常 → 仍带路径 + 「修复权限」（保住 2026-11-09 的老修复）。
"""
from __future__ import annotations

import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from storage import write_guard  # noqa: E402
from web_desktop_app import _job_failure  # noqa: E402
from workflows.cloud_profile import CloudProfileError, CloudProfileReadTimeout  # noqa: E402


@pytest.mark.parametrize(
    "exc",
    [
        ConnectionError("暂时无法连接学习平台云端，联网后请重试同步。"),
        TimeoutError("云端档案较大，已读取 512 KB 仍未完成，可稍后重试。"),
        urllib.error.URLError("直连失败；系统代理也失败"),
        CloudProfileError("RECOVERY_CODE_REQUIRED", "请先完成云端身份同步。"),
        CloudProfileReadTimeout(524288, 180.0),
    ],
)
def test_cloud_errors_not_reported_as_write_failure(exc: BaseException):
    payload = _job_failure(exc)
    message = str(payload["message"])
    assert payload["status"] == "failed"
    assert "写入失败" not in message, f"网络类错误不该说写入失败：{message}"
    assert "修复权限" not in message, f"网络类错误不该让关 Word/WPS：{message}"
    assert payload["error"]["code"] == "CLOUD_UNAVAILABLE"
    assert message == str(exc), "应原样透传异常自带的对症消息"


def test_real_write_error_still_reports_path_and_fix_hint(tmp_path: Path):
    """写盘失败仍走老模板：带绝对路径 + 修复权限，不能因为新分支丢掉。"""
    path = tmp_path / "05_submit" / "Day01_正式提交作业.md"
    payload = _job_failure(
        write_guard.WriteGuardError(path, "Permission denied", code="EACCES_WRITE")
    )
    message = str(payload["message"])
    assert str(path) in message
    assert "修复权限" in message
    assert payload["error"]["code"] == "EACCES_WRITE"


def test_plain_permission_error_still_write_failure(tmp_path: Path):
    """裸 PermissionError（没被 WriteGuardError 包过）也要落到写盘模板。"""
    target = tmp_path / "homework.db"
    payload = _job_failure(PermissionError(13, "Permission denied", str(target)))
    assert payload["error"]["code"] in {write_guard.CODE_PERMISSION, "EACCES_WRITE"}
    assert "写入" in str(payload["message"])
