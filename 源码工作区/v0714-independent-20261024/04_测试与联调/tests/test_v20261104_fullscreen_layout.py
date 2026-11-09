"""全屏黑框/黑边（2026-11-04，清单 A4）。

原规则用 `height:calc(100vh - 52px)` 硬编码头部高度：
- 窄屏下头部是 48px，算 52 就多出 4px 缝隙；
- `height` 与 `flex:1` 打架，头部与内容之间会出现一条黑/白带。

改成 flex 自适应（头部 `flex:0 0 auto`、内容 `flex:1 1 auto;min-height:0`），
全屏时统一黑底，视频 `object-fit:contain`，不再出现上下白边。
真机截图验收仍未做（清单 B3）。
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

STYLES = CLIENT_ROOT / "web_ui_probe" / "styles.css"


def test_player_fullscreen_uses_flex_instead_of_hardcoded_height() -> None:
    styles = STYLES.read_text(encoding="utf-8")

    assert "calc(100vh - 52px)" not in styles, "硬编码头部高度会在窄屏下留缝"
    assert ".player-dialog:fullscreen form" in styles
    assert "flex:1 1 auto" in styles
    assert "min-height:0" in styles


def test_player_fullscreen_is_black_and_full_bleed() -> None:
    styles = STYLES.read_text(encoding="utf-8")

    assert ".player-dialog:fullscreen{width:100vw;height:100vh" in styles
    assert "background:#000" in styles


def test_playback_page_fullscreen_video_is_contained_on_black() -> None:
    from services import playback_page_service

    page = {
        "title": "t", "video_url": "/video?token=t", "complete_url": "/complete?token=t",
        "progress_url": "/progress?token=t", "homework_save_url": "/homework-save?token=t",
        "attachment_upload_url": "/attachment-upload?token=t",
        "attachment_delete_url": "/attachment-delete?token=t",
        "output_hint": "h", "homework_fields_html": "", "question_jump_html": "",
        "item_id_json": '"video-0001"', "draft_key": "k", "session_id": "s",
        "initial_watched_seconds": "0", "initial_last_position_seconds": "0",
        "initial_completed": "false", "online_mode": "false", "needs_download": "false",
        "online_url": '""', "learning_session_expires_at": "0",
        "learning_session_duration_seconds": "0",
    }
    html = playback_page_service.render_player_page(page)

    assert "video:fullscreen" in html
    assert "object-fit: contain" in html
    assert "background: #000" in html
