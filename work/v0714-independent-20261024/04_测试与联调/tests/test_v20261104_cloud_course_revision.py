"""云端旧正文不能覆盖本机已导入的新正文与学习进度。"""
from __future__ import annotations

import sys

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import progress_io  # noqa: E402


def test_cloud_old_revision_does_not_reset_local_new_revision(tmp_path):
    path = tmp_path / "progress.json"
    key = "26-GL-012_course"
    local = {"courses": {key: {"content_key": "续学版_abcdef012345", "title": "连梓浩课程", "items": {"v14": {"completed": True}}}}}
    progress_io.save_progress(path, local)
    remote = {"courses": {key: {"content_key": "旧版_0123456789ab", "title": "连梓浩课程", "items": {"v1": {"completed": True}}}}}
    progress_io.save_progress(path, remote, prefer_existing_course_on_content_conflict=True)
    restored = progress_io.load_progress(path)["courses"]
    assert restored[key]["content_key"] == "续学版_abcdef012345"
    assert restored[key]["items"]["v14"]["completed"] is True
    assert any(name.startswith(key + "__remote__") for name in restored)
    progress_io.save_progress(path, remote, prefer_existing_course_on_content_conflict=True)
    again = progress_io.load_progress(path)["courses"]
    assert len([name for name in again if name.startswith(key + "__remote__")]) == 1
