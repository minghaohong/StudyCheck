from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path


SOURCE = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\ui-integration-v020-20261008\StudyCheck-source\debug")
sys.path.insert(0, str(SOURCE))

from desktop.playback_controller import PlaybackController
from workflows import course_view


MARKDOWN = Path(
    r"C:\Users\hong2\Documents\Codex\2026-10-02\w-m\work\deploy-v2\inst-v017b\StudyCheck\system\StudyCheck-实例01-学习反思作业-v1.0-20261008.md"
)
URL_FILE = Path(__file__).with_name("real_playback_v033.url.txt")


def main() -> None:
    course = course_view.get_learning_course(MARKDOWN, sync=True)
    item = next(item for item in course["items"] if item.get("active", True))
    video_path = next(Path(path) for path in item.get("files", []) if Path(path).suffix.lower() == ".mp4")
    controller = PlaybackController(
        sessions_path=SOURCE / "user_data" / "data" / "playback_sessions.json",
        log_callback=print,
        run_on_ui=lambda callback, *args: callback(*args),
        refresh_learning_list=lambda: None,
    )
    token = uuid.uuid4().hex
    record = {
        "markdown_path": str(MARKDOWN.resolve()),
        "video_id": str(item["id"]),
        "video_path": str(video_path.resolve()),
        "title": str(item.get("title") or "真实测试视频"),
        "session_id": uuid.uuid4().hex,
    }
    controller.sessions.remember(token, record)
    controller.sessions.write_sessions()
    url = f"{controller.ensure_server()}/player?token={token}"
    URL_FILE.write_text(url, encoding="utf-8")
    print(url, flush=True)
    try:
        while True:
            time.sleep(1)
    finally:
        controller.shutdown_server()


if __name__ == "__main__":
    main()
