from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path

from services import codex_service


def main() -> int:
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        work_dir = root / "assignment"
        reports_dir = root / "reports"
        work_dir.mkdir()
        reports_dir.mkdir()
        submit_dir = work_dir / "05_submit"
        submit_dir.mkdir()
        homework_dir = work_dir / "homework"
        homework_dir.mkdir()
        image_path = homework_dir / "wrong-answer.png"
        image_path.write_bytes(b"\x89PNG\r\n\x1a\nsynthetic")

        (work_dir / "review_requirements.md").write_text("自查规则：必须包含报告。", encoding="utf-8")
        (submit_dir / "Day01_正式提交作业.md").write_text("Zemax 报告正文", encoding="utf-8")
        (work_dir / "video.mp4").write_bytes(b"fake-video")
        (work_dir / "watch_log.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "video_id": "v001",
                    "title": "测试视频",
                    "summary": {
                        "session_count": 1,
                        "duration_seconds": 100,
                        "effective_watch_seconds": 98,
                        "effective_watch_ratio": 0.98,
                        "max_position_seconds": 100,
                        "max_position_ratio": 1.0,
                        "last_position_seconds": 100,
                        "last_event_at": "2026-06-03 19:00:00",
                    },
                    "events": [
                        {"event": "loaded", "at": "2026-06-03 18:58:00"},
                        {"event": "progress", "at": "2026-06-03 18:58:10", "watched_ratio": 0.1},
                        {"event": "progress", "at": "2026-06-03 18:58:20", "watched_ratio": 0.2},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (work_dir / "task.json").write_text(
            json.dumps(
                {
                    "video_id": "v001",
                    "video_number": 1,
                    "title": "测试视频",
                    "url": "https://example.test/video",
                    "day_key": "day01",
                    "day_label": "第 1 天",
                    "status": "completed",
                    "completed": True,
                    "watch_summary": {"effective_watch_ratio": 0.98},
                    "homework_files": {
                        "json": r"C:\Users\admin\Desktop\should-not-leak.json",
                        "markdown": r"C:\Users\admin\Desktop\should-not-leak.md",
                    },
                    "video_files": [r"C:\Users\admin\Desktop\should-not-leak.mp4"],
                    "folders": {"homework": r"C:\Users\admin\Desktop\should-not-leak"},
                    "task_config": {
                        "course_title": "测试任务",
                        "subject": "测试",
                        "homework_fields": [{"key": "question_1", "label": "问题", "source_text": "问题"}],
                        "student_check_rule": "学生自查规则",
                        "teacher_review_rule": "老师评分规则",
                        "review_requirements_text": "评分要求",
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        review_docs = codex_service.find_review_documents(work_dir)
        assert "review_requirements.md" in review_docs, review_docs

        zip_path = root / "packed.zip"
        review_name = "docs/" + "\u8bc4\u5206\u8981\u6c42" + ".txt"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr(review_name, "规则")
            zf.writestr("docs/normal.txt", "普通文本")
        zip_docs = codex_service.find_review_documents(zip_path)
        assert zip_docs == [review_name], zip_docs

        index = codex_service.build_input_index(
            work_dir,
            {
                "student_name": "Smoke",
                "student_id": "S001",
                "class_name": "C1",
                "school_name": "School",
                "assignment_name": "Zemax",
                "learning_day_key": "day01",
                "learning_day_label": "第 1 天",
                "review_docs": "\n".join(review_docs),
            },
            reports_dir=reports_dir,
        )
        index_path = Path(str(index["path"]))
        assert index_path.exists()
        assert index["file_count"] == 4
        assert index["image_paths"] == [str(image_path.resolve())]
        assert index["extracted_count"] >= 3
        assert "Zemax 报告正文" in index["text"]
        assert "Day01_正式提交作业.md" in index["text"]
        assert "观看日志摘要" in index["text"]
        assert "任务摘要" in index["text"]
        assert '"event": "progress"' not in index["text"]
        assert "有效观看比例：98.0%" in index["text"]
        assert r"C:\Users\admin\Desktop\should-not-leak" not in index["text"]
        snapshot_a = codex_service._input_snapshot_id(index)
        snapshot_b = codex_service._input_snapshot_id({"text": index["text"], "path": "another-random-name.md"})
        snapshot_c = codex_service._input_snapshot_id({"text": index["text"] + "changed"})
        assert snapshot_a == snapshot_b
        assert snapshot_a != snapshot_c
        assert len(snapshot_a) == 16

    print(json.dumps({"ok": True, "input_index": "codex_input_index"}, ensure_ascii=False))
    return 0


def test_codex_input_index() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
