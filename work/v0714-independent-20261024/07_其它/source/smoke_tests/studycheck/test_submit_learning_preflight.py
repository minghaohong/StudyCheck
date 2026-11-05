from desktop.submit_controller import SubmitController
from learning import video_items


def test_incomplete_learning_items_blocks_only_required_scope():
    course = {"items": [
        {"id": "a", "title": "已学", "day_key": "day01", "completed": True},
        {"id": "b", "title": "未学", "day_key": "day01", "completed": False},
        {"id": "c", "title": "别日", "day_key": "day02", "completed": False},
        {"id": "d", "title": "无需视频", "day_key": "day01", "no_video": True},
    ]}
    assert [item["id"] for item in SubmitController.incomplete_learning_items(course, "day01")] == ["b"]
    assert [item["id"] for item in SubmitController.incomplete_learning_items(course, video_items.LEARNING_ALL_DAYS_KEY)] == ["b", "c"]
