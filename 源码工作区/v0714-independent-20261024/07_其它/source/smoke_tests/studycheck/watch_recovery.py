from __future__ import annotations

import json
import tempfile
from pathlib import Path

from learning import progress_store


def main() -> int:
    with tempfile.TemporaryDirectory() as temp_dir:
        task_dir = Path(temp_dir)
        item = {
            "completed": False,
            "completed_at": "",
            "watch_sessions": {},
            "watch_summary": {},
        }
        (task_dir / "watch_log.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "video_id": "video-1",
                    "events": [
                        {
                            "event": "progress",
                            "at": "2026-05-24 18:05:15",
                            "session_id": "s1",
                            "duration_seconds": 100,
                            "watched_seconds": 86,
                            "position_seconds": 91,
                        },
                        {
                            "event": "complete",
                            "at": "2026-05-24 18:05:20",
                            "session_id": "s1",
                            "duration_seconds": 100,
                            "watched_seconds": 86,
                            "position_seconds": 91,
                        },
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        assert progress_store.recover_watch_state_from_log(item, task_dir) is True
        assert item["completed"] is True
        assert item["completed_at"] == "2026-05-24 18:05:20"
        assert item["watch_summary"]["effective_watch_ratio"] >= 0.85
        assert item["watch_summary"]["max_position_ratio"] >= 0.90

    print(json.dumps({"ok": True, "watch_recovery": "watch_log"}, ensure_ascii=False))
    return 0


def test_watch_recovery() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
