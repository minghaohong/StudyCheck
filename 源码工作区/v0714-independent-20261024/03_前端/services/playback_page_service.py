from __future__ import annotations

from typing import Any

from services.playback_marker_assets import (
    MARKER_BALL_URI,
    MARKER_CAT_FRAME_COUNT,
    MARKER_CAT_SHEET_URI,
)



def render_player_page(page: dict[str, Any]) -> str:
    # 旧调用方/测试可能没带 needs_download；缺省按「本地文件可用」渲染，避免 KeyError。
    page = {**page}
    page.setdefault("needs_download", "false")
    # P1（2026-11-29 播放卡顿修复）：本地文件缺失标记，旧调用方缺省按「本地文件在」渲染。
    page.setdefault("local_file_missing", "false")
    # 小猫跑动雪碧图（12 帧横排，base64）与帧数，供页面里的 background-position 切帧使用
    cat_sheet_uri = MARKER_CAT_SHEET_URI
    cat_frame_count = MARKER_CAT_FRAME_COUNT
    title = page["title"]
    video_url = page["video_url"]
    # 播放托底按钮要用它拼 /api/playback/* 请求；缺省给空字符串，老调用方不炸。
    item_id_json = page.get("item_id_json") or '""'
    complete_url = page["complete_url"]
    progress_url = page["progress_url"]
    homework_save_url = page["homework_save_url"]
    attachment_upload_url = page["attachment_upload_url"]
    attachment_delete_url = page["attachment_delete_url"]
    resubmit_request_url = page.get("resubmit_request_url", "")
    resubmit_status_url = page.get("resubmit_status_url", "")
    resubmit_activate_url = page.get("resubmit_activate_url", "")
    initial_grant_pending = page.get("initial_grant_pending", "false")
    pending_window_seconds = page.get("pending_window_seconds", "0")
    pending_pickup_expires_at = page.get("pending_pickup_expires_at", "0")
    output_hint = page["output_hint"]
    homework_fields_html = page["homework_fields_html"]
    question_jump_html = page["question_jump_html"]
    homework_tools_attrs = page.get("homework_tools_attrs", "")
    homework_hint = page.get("homework_hint", "")
    has_homework_fields = page.get("has_homework_fields", "true")
    draft_key = page["draft_key"]
    session_id = page["session_id"]
    initial_watched_seconds = page["initial_watched_seconds"]
    initial_last_position_seconds = page["initial_last_position_seconds"]
    initial_completed = page["initial_completed"]
    learning_session_expires_at = page.get("learning_session_expires_at", "null")
    learning_session_duration_seconds = page.get("learning_session_duration_seconds", "0")
    declared_video_duration_seconds = page.get("declared_video_duration_seconds", "0")
    initial_window_granted = page.get("initial_window_granted", "false")
    # 只剩上一个自然日的旧窗口时，允许重新看完视频开启今天的窗口（每天最多一次）。
    window_reopenable = page.get("window_reopenable", "false")
    online_mode = page.get("online_mode", "false")
    # D4：needs_download=true ⇒ 页面只提示「先拉取视频」，不暴露外部链接。
    needs_download = page.get("needs_download", "false")
    # P1（2026-11-29 播放卡顿修复）：本地文件缺失的显性标记。解析出在线流后
    # needs_download 会变 False，但这个标记一直保留，页面据此在在线播放时
    # 仍提示「先下载」，而不是静默回退到在线流。
    local_file_missing = page.get("local_file_missing", "false")
    online_url = page.get("online_url", '""')
    # P1-2：直链解析状态供页面脚本用（后台解析完成前页面靠重试拿新直链）。
    stream_resolving = page.get("stream_resolving", "false")
    has_online_stream = page.get("has_online_stream", "false")
    has_online_source = page.get("has_online_source", "false")
    # 0.15.0 C 轨：监测进行中时常驻摄像头标识 + 两行实时时长，不可隐藏、无关闭按钮。
    watch_badge = ""
    if page.get("watch_monitoring") == "true":
        watch_durations = str(page.get("watch_durations_text") or "")
        watch_badge = (
            '<div style="margin:0 0 12px;padding:10px 14px;border:1px solid #f5c679;'
            "border-radius:12px;background:rgba(245,198,121,.12);color:#f5c679;"
            'font-weight:700;">&#9679; 正在监测'
            + (f" &middot; {watch_durations}" if watch_durations else "")
            + "（只在看视频时拍照，每 10 分钟一张，拍照前会提示）</div>"
        )
    online_initial_status = (
        "正在连接抖音官方页面…请按左侧提示打开官方页面观看，观看期间本页会自动计时。"
        if online_mode == "true"
        else "播放到接近结尾后，软件会自动标记完成。不要直接关闭这个播放页。"
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    * {{ box-sizing: border-box; }}
    html, body {{ min-height: 100%; }}
    body {{
      margin: 0;
      font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
      background:
        radial-gradient(circle at top left, rgba(51, 90, 77, .22), transparent 34%),
        radial-gradient(circle at top right, rgba(245, 198, 121, .12), transparent 28%),
        linear-gradient(180deg, #0f1714 0%, #101816 100%);
      color: #f4f0e6;
    }}
    main {{ max-width: 1680px; margin: 0 auto; padding: 18px 24px 24px; }}
    .page-head {{ margin-bottom: 14px; }}
    .page-head h2 {{ margin: 0; font-size: clamp(22px, 2.4vw, 30px); line-height: 1.2; letter-spacing: .02em; }}
    .page-head p {{ margin: 8px 0 0; color: #9fb0a6; line-height: 1.6; }}
    .layout {{
      display: grid;
      grid-template-columns: minmax(560px, 1.62fr) minmax(430px, 1fr);
      gap: 16px;
      align-items: start;
    }}
    .video-panel {{ min-width: 0; }}
    .video-card {{
      background: rgba(16, 24, 22, .92);
      border: 1px solid #21312b;
      border-radius: 22px;
      padding: 12px;
      box-shadow: 0 20px 54px rgba(0, 0, 0, .28);
    }}
    .video-shell {{
      background: #000;
      border-radius: 18px;
      overflow: hidden;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    /* Keep the local player and the official-page fallback strictly
       exclusive. Their component rules set display explicitly, which would
       otherwise override the browser's default [hidden] behavior. */
    .video-shell > [hidden] {{
      display: none !important;
    }}
    video {{
      width: 100%;
      max-height: min(66vh, 680px);
      background: #000;
      display: block;
      object-fit: contain;
    }}
    /* ---------- 自绘播放控制条：原生 <video controls> 无法承载进度标记 ---------- */
    .video-shell {{ position: relative; }}
    .player-controls {{
      position: absolute;
      left: 0;
      right: 0;
      bottom: 0;
      z-index: 6;
      padding: 24px 14px 10px;
      color: #fff;
      background: linear-gradient(transparent, rgba(4, 8, 7, .82));
    }}
    .video-shell:has(.online-panel:not([hidden])) .player-controls {{ display: none; }}
    .pc-seek {{
      position: relative;
      height: 42px;
      margin: 0 0 4px;
      cursor: pointer;
      touch-action: none;
      outline: none;
    }}
    .pc-seek:focus-visible {{ outline: 2px solid rgba(255, 255, 255, .75); outline-offset: 2px; border-radius: 8px; }}
    .pc-track {{
      position: absolute;
      left: 0;
      right: 0;
      bottom: 9px;
      height: 8px;
      border-radius: 999px;
      background: rgba(16, 24, 21, .46);
      border: 1px solid rgba(255, 255, 255, .62);
      overflow: hidden;
    }}
    .pc-fill {{
      position: absolute;
      left: 0;
      top: 50%;
      transform: translateY(-50%);
      height: 5px;
      width: 0%;
      border-radius: 999px;
      background: linear-gradient(180deg, #c6ecf8, #7cc4e0);
      box-shadow: 0 0 6px rgba(124, 196, 224, .55);
    }}
    .pc-marker {{
      position: absolute;
      bottom: 0;
      left: 0;
      width: 0;
      height: 26px;
      pointer-events: none;
      will-change: left;
    }}
    .pc-marker .cat-wrap {{
      position: absolute;
      bottom: 11px;
      right: 22px;
      height: 26px;
      width: 43px;
      pointer-events: none;
    }}
    .pc-marker .ball {{
      position: absolute;
      bottom: -3px;
      left: 0;
      height: 22px;
      width: auto;
      transform: translateX(-50%);
    }}
    .pc-row {{ display: flex; align-items: center; gap: 10px; }}
    .pc-btn {{
      display: grid;
      place-items: center;
      width: 30px;
      height: 30px;
      padding: 0;
      border: 0;
      border-radius: 8px;
      background: transparent;
      color: #fff;
      cursor: pointer;
    }}
    .pc-btn:hover {{ background: rgba(255, 255, 255, .16); }}
    /* 指针事件必须落在 <button> 上，不能落在里面的 <svg>/<path> 上。
       播放/暂停图标随播放状态重绘（timeupdate 每秒 4 次），如果 mousedown 打在
       path 上、mouseup 之前 path 被 innerHTML 换掉，这次 click 就不会派发到按钮——
       现场「暂停要按好几次」正是这么来的。让图标对指针透明即可根治。 */
    .pc-btn svg, .pc-btn svg * {{ pointer-events: none; }}
    .pc-btn svg {{ width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }}
    .pc-btn#playerPlay svg {{ fill: currentColor; stroke: none; }}
    .pc-btn.pc-rate {{ width: auto; padding: 0 9px; font-size: 12px; font-weight: 600; letter-spacing: .2px; }}

    .pc-time {{ font-size: 12px; font-variant-numeric: tabular-nums; color: rgba(255, 255, 255, .92); }}
    .pc-spacer {{ flex: 1; }}
    .online-panel {{
      width: 100%;
      max-height: min(66vh, 680px);
      min-height: 360px;
      background: #0e1a16;
      display: flex;
      flex-direction: column;
      align-items: stretch;
      justify-content: flex-start;
      gap: 10px;
      padding: 12px;
      text-align: center;
      box-sizing: border-box;
      overflow: hidden;
    }}
    .online-panel .official-frame {{
      flex: 1;
      width: 100%;
      min-height: 360px;
      border: 0;
      border-radius: 12px;
      background: #000;
    }}
    .online-panel .online-lead {{
      margin: 0;
      color: #d8e6df;
      font-size: 14px;
      line-height: 1.6;
    }}
    .online-panel .online-actions {{
      display: flex;
      gap: 12px;
      justify-content: center;
      align-items: center;
      flex-wrap: wrap;
      width: 100%;
      position: relative;
      z-index: 40;
      pointer-events: auto;
    }}
    .online-panel .online-open {{
      width: min(100%, 520px);
      min-height: 64px;
      padding: 17px 30px;
      font-size: 17px;
      border-radius: 14px;
      border: 2px solid rgba(255,255,255,.88);
      cursor: pointer;
      background: linear-gradient(135deg, #23c4a0, #199f83);
      color: #fff;
      font-weight: 700;
      box-shadow: 0 12px 30px rgba(35, 196, 160, .42);
      letter-spacing: .02em;
      position: relative;
      z-index: 41;
      pointer-events: auto;
      touch-action: manipulation;
      user-select: none;
      -webkit-user-select: none;
    }}
    .online-panel .online-open:hover {{
      filter: brightness(1.06);
      box-shadow: 0 14px 34px rgba(35, 196, 160, .55);
      transform: translateY(-1px);
    }}
    .online-panel .online-open:disabled {{
      opacity: .5;
      cursor: not-allowed;
      box-shadow: none;
    }}
    .online-panel .online-open:focus-visible {{
      outline: 4px solid rgba(255,255,255,.72);
      outline-offset: 3px;
    }}
    .online-panel .online-done {{
      min-width: 200px;
      padding: 12px 20px;
      font-size: 15px;
      border-radius: 12px;
      border: 1px solid #2c413a;
      cursor: pointer;
      background: #182521;
      color: #d8e6df;
      font-weight: 600;
    }}
    .online-panel .online-done:disabled {{
      opacity: .45;
      cursor: not-allowed;
    }}
    .online-panel .online-done.ready {{
      background: linear-gradient(135deg, #23c4a0, #199f83);
      border-color: transparent;
      color: #fff;
      box-shadow: 0 10px 26px rgba(35, 196, 160, .35);
    }}
    .online-brand {{
      flex: 1;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 8px;
      min-height: 150px;
    }}
    .online-brand-icon {{
      width: 56px;
      height: 56px;
      border-radius: 50%;
      background: linear-gradient(135deg, #23c4a0, #157a68);
      color: #fff;
      font-size: 22px;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 12px 28px rgba(35, 196, 160, .38);
    }}
    .online-brand-title {{
      margin: 4px 0 0;
      font-size: 18px;
      font-weight: 800;
      color: #f4f0e6;
      letter-spacing: .03em;
    }}
    .online-brand-sub {{
      margin: 0;
      color: #9fb0a6;
      font-size: 13px;
      line-height: 1.6;
      max-width: 320px;
    }}
    .online-timer {{
      margin: 0;
      color: #f5c679;
      font-size: 14px;
      font-weight: 800;
      line-height: 1.6;
    }}
    .status-card {{
      background: #182521;
      border: 1px solid #2c413a;
      border-radius: 18px;
      padding: 16px;
      margin-top: 14px;
    }}
    .status-card p {{
      margin: 0 0 8px;
      line-height: 1.6;
    }}
    .status-card .warn {{ color: #ffd38a; }}
    .homework-panel {{
      position: sticky;
      top: 24px;
      min-width: 0;
    }}
    .homework-card {{
      background: #f4efe4;
      color: #182521;
      border: 1px solid #d9cfbc;
      border-radius: 18px;
      padding: 0;
      box-shadow: 0 18px 44px rgba(0, 0, 0, .22);
      display: flex;
      flex-direction: column;
      height: calc(100vh - 34px);
      max-height: calc(100vh - 34px);
      min-height: 0;
      overflow: hidden;
    }}
    .homework-head {{
      display: flex;
      flex-direction: column;
      gap: 8px;
      padding: 16px 16px 12px;
      border-bottom: 1px solid #d9cfbc;
      flex: 0 0 auto;
      background: #f4efe4;
    }}
    .homework-top-row {{
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
      min-width: 0;
      flex-wrap: wrap;
    }}
    .homework-title-block {{ min-width: 0; }}
    .homework-head h3 {{ margin: 0; font-size: 22px; }}
    .homework-hint {{
      margin: 6px 0 0;
      color: #58675f;
      line-height: 1.5;
      font-size: 14px;
      overflow-wrap: anywhere;
    }}
    .question-jump {{
      display: flex;
      flex-wrap: nowrap;
      gap: 6px;
      margin-top: 10px;
      max-width: 100%;
      overflow-x: auto;
      overflow-y: hidden;
      padding: 0 0 5px;
      scrollbar-width: thin;
    }}
    .jump-chip {{
      flex: 0 0 auto;
      border: 1px solid #c7bda9;
      border-radius: 999px;
      padding: 6px 10px;
      background: #fffaf0;
      color: #2c433b;
      font-size: 12px;
      font-weight: 700;
      min-width: 46px;
    }}
    .jump-chip:hover {{ background: #f1eadb; }}
    .jump-empty {{
      color: #7a7366;
      font-size: 13px;
      padding: 7px 0;
    }}
    .homework-tools {{
      display: flex;
      flex-direction: row;
      align-items: center;
      justify-content: flex-end;
      gap: 8px;
      flex: 0 0 auto;
      flex-wrap: wrap;
    }}
    .draft-badge {{
      font-size: 12px;
      color: #3e5f50;
      background: #e8dfcd;
      padding: 6px 9px;
      border-radius: 999px;
      white-space: nowrap;
    }}
    .draft-badge.ok {{ color: #2f7a4a; background: rgba(47, 122, 74, .12); }}
    .draft-badge.warn {{ color: #9d6b15; background: rgba(157, 107, 21, .12); }}
    .draft-badge.neutral {{ color: #3e5f50; background: #e8dfcd; }}
    .save-toast {{
      position: fixed;
      right: 24px;
      top: 24px;
      max-width: min(420px, calc(100vw - 48px));
      background: #f8fff9;
      color: #174a34;
      border: 1px solid rgba(47, 122, 74, .28);
      border-radius: 18px;
      padding: 14px 16px;
      box-shadow: 0 18px 42px rgba(0, 0, 0, .22);
      font-weight: 800;
      line-height: 1.5;
      opacity: 0;
      transform: translateY(-10px);
      pointer-events: none;
      transition: opacity .18s ease, transform .18s ease;
      z-index: 20;
      white-space: pre-wrap;
    }}
    .save-toast.show {{
      opacity: 1;
      transform: translateY(0);
    }}
    .script-error {{
      margin-top: 12px;
      padding: 10px 12px;
      border-radius: 12px;
      background: #fff1f2;
      color: #9f1239;
      font-weight: 800;
      line-height: 1.6;
    }}
    .watch-meter-wrap {{
      position: relative;
      margin: 30px 0 14px;
      height: 10px;
    }}
    .watch-meter {{
      width: 100%;
      height: 10px;
      overflow: hidden;
      border-radius: 999px;
      background: rgba(255, 255, 255, .12);
      border: 1px solid rgba(255, 255, 255, .14);
    }}
    .watch-meter span {{
      display: block;
      width: 0%;
      height: 100%;
      border-radius: inherit;
      background: linear-gradient(90deg, #f5c679 0%, #77c7a1 100%);
      transition: width .25s ease;
    }}
    /* 小猫推着毛线球，毛线球就是有效观看进度的「进度头」 */
    .watch-marker {{
      position: absolute;
      bottom: 0;
      left: 0;
      width: 0;
      height: 28px;
      pointer-events: none;
      transition: left .25s ease;
      will-change: left;
    }}
    .watch-marker .cat-wrap {{
      position: absolute;
      bottom: 12px;
      right: 24px;
      height: 28px;
      width: 47px;
      pointer-events: none;
    }}
    .watch-marker .ball {{
      position: absolute;
      bottom: -4px;
      left: 0;
      height: 24px;
      width: auto;
      transform: translateX(-50%);
    }}
    /* 暂停时：固定一帧，全部靠 CSS 变换做平滑的「扒拉毛线球」（不切帧，避免跳变） */
    @keyframes idle-cat-play {{
      0%, 6%   {{ transform: translate3d(0, 0, 0) rotate(0deg) scale(1, 1); }}
      18%      {{ transform: translate3d(6px, -4px, 0) rotate(-2deg) scale(1.005, 1.03); }}
      30%      {{ transform: translate3d(12.5px, -0.5px, 0) rotate(-3.6deg) scale(1.045, 0.94); }}
      40%      {{ transform: translate3d(12px, 0.3px, 0) rotate(-3deg) scale(1.02, 0.985); }}
      56%      {{ transform: translate3d(5px, -0.5px, 0) rotate(-0.6deg) scale(0.998, 1.008); }}
      76%      {{ transform: translate3d(1px, 0, 0) rotate(0.4deg) scale(1.002, 0.998); }}
      100%     {{ transform: translate3d(0, 0, 0) rotate(0deg) scale(1, 1); }}
    }}
    @keyframes idle-ball-play {{
      0%, 32%  {{ transform: translateX(-50%) translateX(0) rotate(0deg); }}
      40%      {{ transform: translateX(-50%) translateX(4px) rotate(30deg); }}
      56%      {{ transform: translateX(-50%) translateX(12px) rotate(92deg); }}
      72%      {{ transform: translateX(-50%) translateX(8px) rotate(62deg); }}
      88%      {{ transform: translateX(-50%) translateX(2px) rotate(16deg); }}
      100%     {{ transform: translateX(-50%) translateX(0) rotate(0deg); }}
    }}
    @keyframes idle-cat-layer-a {{
      0%, 26% {{ opacity: 1; }}
      46%, 84% {{ opacity: 0; }}
      100% {{ opacity: 1; }}
    }}
    @keyframes idle-cat-layer-b {{
      0%, 26% {{ opacity: 0; }}
      46%, 84% {{ opacity: 1; }}
      100% {{ opacity: 0; }}
    }}
    .pc-marker.is-idle .cat-wrap, .watch-marker.is-idle .cat-wrap {{
      transform-origin: 70% 100%;
      animation: idle-cat-play 2.6s cubic-bezier(.4, .02, .32, 1) infinite;
    }}
    .pc-marker.is-idle .cat, .watch-marker.is-idle .cat {{
      animation: idle-cat-layer-a 2.6s ease-in-out infinite;
    }}
    .pc-marker.is-idle .cat-alt, .watch-marker.is-idle .cat-alt {{
      animation: idle-cat-layer-b 2.6s ease-in-out infinite;
    }}
    .pc-marker.is-idle .ball, .watch-marker.is-idle .ball {{
      animation: idle-ball-play 2.6s cubic-bezier(.4, .02, .32, 1) infinite;
    }}
    @media (prefers-reduced-motion: reduce) {{
      .pc-marker.is-idle .cat, .watch-marker.is-idle .cat,
      .pc-marker.is-idle .cat-alt, .watch-marker.is-idle .cat-alt,
      .pc-marker.is-idle .cat-wrap, .watch-marker.is-idle .cat-wrap,
      .pc-marker.is-idle .ball, .watch-marker.is-idle .ball {{ animation: none; }}
    }}
    .cat-frames {{
      background-repeat: no-repeat;
      background-position: 0 0;
      will-change: background-position;
    }}
    .cat-wrap .cat, .cat-wrap .cat-alt {{
      position: absolute;
      left: 0;
      top: 0;
      width: 100%;
      height: 100%;
    }}
    .cat-wrap .cat-alt {{ opacity: 0; }}
    .watch-percent {{
      margin: 0;
      color: #c7d5cd;
      font-size: 13px;
      font-weight: 800;
    }}
    .watch-percent strong {{ color: #f5c679; }}
    .tool-buttons {{ display: flex; gap: 8px; flex-wrap: nowrap; justify-content: flex-end; }}
    button {{
      border: 0;
      border-radius: 999px;
      padding: 8px 14px;
      font-weight: 800;
      cursor: pointer;
    }}
    .primary {{ background: #2f6652; color: #fff; }}
    .secondary {{ background: #d8cab0; color: #1f2c28; }}
    .selfcheck-ready {{
      background: linear-gradient(135deg, #23c4a0, #199f83);
      color: #fff;
      border-radius: 999px;
      padding: 8px 16px;
      font-weight: 800;
      box-shadow: 0 8px 20px rgba(35, 196, 160, .35);
      transition: opacity .2s ease, transform .15s ease;
    }}
    .selfcheck-ready:hover:not(:disabled) {{
      filter: brightness(1.06);
      transform: translateY(-1px);
      box-shadow: 0 10px 24px rgba(35, 196, 160, .5);
    }}
    .selfcheck-ready:disabled {{
      background: #b9ae99;
      color: #fff;
      box-shadow: none;
      cursor: not-allowed;
      opacity: .75;
    }}
    #homeworkStatus {{ color: #3e5f50; font-weight: 700; min-height: 1.4em; }}
    .homework-form {{
      flex: 1 1 auto;
      min-height: 0;
      overflow: auto;
      padding: 12px 16px 14px;
      scrollbar-gutter: stable;
    }}
    .homework-empty {{
      min-height: 150px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 8px;
      padding: 28px 20px;
      text-align: center;
      color: #496257;
      background: linear-gradient(145deg, rgba(239, 247, 243, .92), rgba(255, 250, 240, .78));
      border: 1px dashed #b9cbbf;
      border-radius: 18px;
    }}
    .homework-empty strong {{ font-size: 18px; color: #24483b; }}
    .homework-empty span {{ max-width: 34em; line-height: 1.6; }}
    .question-item {{
      padding-bottom: 20px;
      margin-bottom: 20px;
      border-bottom: 1px solid #e3d7c4;
    }}
    .question-item:last-child {{
      padding-bottom: 0;
      margin-bottom: 0;
      border-bottom: 0;
    }}
    .question-index {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      margin-right: 8px;
      padding: 3px 11px;
      border-radius: 999px;
      background: linear-gradient(135deg, #2f6652, #1f4a3c);
      color: #fff;
      font-size: 12px;
      font-weight: 800;
      vertical-align: middle;
      box-shadow: 0 4px 12px rgba(47, 102, 82, .28);
      letter-spacing: .02em;
    }}
    label {{
      display: block;
      margin: 6px 0 7px;
      font-weight: 800;
      line-height: 1.45;
    }}
    label .question-title {{
      font-size: 17px;
      font-weight: 800;
      color: #182521;
      vertical-align: middle;
    }}
    textarea {{
      width: 100%;
      min-height: 110px;
      resize: vertical;
      border: 1px solid #c7bda9;
      border-radius: 12px;
      padding: 12px;
      font: 15px/1.6 "Microsoft YaHei", sans-serif;
      background: #fffaf0;
      color: #182521;
      scroll-margin-top: 24px;
    }}
    textarea:focus {{
      outline: 3px solid rgba(91, 141, 120, .28);
      border-color: #4f8069;
    }}
    .attachment-box {{
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px dashed #d6c9b6;
    }}
    .attachment-head {{
      display: flex;
      align-items: center;
      justify-content: flex-start;
      gap: 8px;
      color: #40564e;
      font-size: 13px;
      font-weight: 800;
    }}
    .attachment-button {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      margin: 0;
      border-radius: 999px;
      padding: 5px 10px;
      background: #d8cab0;
      color: #1f2c28;
      cursor: pointer;
      white-space: nowrap;
    }}
    .attachment-input {{ display: none; }}
    .attachment-list {{
      list-style: none;
      margin: 6px 0 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .attachment-item {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 5px 7px;
      border-radius: 8px;
      background: #fffaf0;
      border: 1px solid #e3d7c4;
      color: #273a34;
      font-size: 13px;
      line-height: 1.45;
      overflow-wrap: anywhere;
    }}
    .attachment-delete {{
      flex: 0 0 auto;
      padding: 4px 8px;
      background: #f3ded8;
      color: #8b2e1f;
      font-size: 12px;
    }}
    .attachment-status {{
      min-height: 0;
      margin: 6px 0 0;
      color: #5c6f66;
      font-size: 13px;
      font-weight: 700;
    }}
    .attachment-status.warn {{ color: #9d6b15; }}
    .attachment-status.ok {{ color: #2f7a4a; }}
    .actions {{
      display: flex;
      align-items: center;
      gap: 10px;
      margin-top: 16px;
      flex-wrap: wrap;
      padding: 10px 0 2px;
    }}
    @media (max-width: 1180px) {{
      main {{ padding: 16px; }}
      .layout {{ grid-template-columns: 1fr; }}
      .homework-panel {{ position: static; }}
      .homework-card {{ height: auto; max-height: none; }}
      .homework-form {{ overflow: visible; }}
      .homework-top-row {{ flex-direction: column; }}
      .homework-tools {{ align-items: flex-start; }}
    }}
    /* StudyCheck UI Next：观看页与主界面统一的轻量视觉层，不改变业务接口。 */
    body {{
      background: radial-gradient(circle at 8% 0%, rgba(230,111,158,.16), transparent 30%),
        radial-gradient(circle at 92% 0%, rgba(82,134,205,.16), transparent 28%),
        linear-gradient(180deg, #f7f8fc 0%, #edf0f7 100%);
      color: #181a25;
    }}
    main {{ max-width: 1540px; padding: 28px clamp(18px, 3vw, 48px); }}
    .page-head {{ padding: 18px 22px; border: 1px solid rgba(82,134,205,.14); border-radius: 22px; background: rgba(255,255,255,.78); box-shadow: 0 14px 38px rgba(41,52,85,.08); }}
    .page-head::before {{ content: "STUDYCHECK  ·  LEARNING PLAYER"; display: block; color: #5275ae; font-size: 11px; font-weight: 800; letter-spacing: 2px; margin-bottom: 8px; }}
    .page-head h2 {{ color: #181a25; font-size: clamp(24px, 3vw, 34px); }}
    .page-head p {{ color: #777b8c; }}
    .video-card {{ background: rgba(255,255,255,.86); border-color: #e2e6f0; box-shadow: 0 20px 54px rgba(41,52,85,.1); }}
    .status-card {{ background: #f8f9fd; border-color: #e2e6f0; color: #34384a; }}
    .status-card .warn {{ color: #a86b28; }}
    .homework-card {{ background: rgba(255,255,255,.94); color: #181a25; border-color: #e2e6f0; box-shadow: 0 20px 54px rgba(41,52,85,.1); }}
    .homework-head {{ background: linear-gradient(180deg,#fff,#f8f9fd); border-color: #e2e6f0; }}
    .homework-head h3, .question-title {{ color: #181a25; }}
    .online-panel {{ background: linear-gradient(145deg,#eef5ff,#fdf2f8); }}
    .online-panel .online-lead {{ color: #777b8c; }}
    .online-panel .online-open, .online-panel .online-done.ready {{ background: linear-gradient(135deg,#5275ae,#7259e8); box-shadow: 0 12px 30px rgba(82,117,174,.28); }}
    .online-panel .online-done {{ background: #fff; border-color: #e2e6f0; color: #34384a; }}
    .online-brand-icon {{ background: linear-gradient(135deg,#5275ae,#7259e8); box-shadow: 0 12px 28px rgba(82,117,174,.3); }}
    .online-brand-title {{ color: #181a25; }}
    .online-brand-sub {{ color: #777b8c; }}
    .online-timer {{ color: #a86b28; }}
    .actions button, .primary {{ background: linear-gradient(135deg,#5275ae,#7259e8); box-shadow: 0 9px 22px rgba(82,117,174,.22); }}
    .secondary {{ background: #fff; color: #34384a; border-color: #e2e6f0; }}
    .save-toast {{ background: #181a25; }}
    /* Desktop learning split: give video and answers comparable working space,
       while keeping only the answer list scrollable. */
    .layout {{ grid-template-columns: minmax(560px, 1.62fr) minmax(430px, 1fr); gap: 16px; }}
    .page-head {{ padding: 14px 18px; margin-bottom: 14px; }}
    .page-head p {{ margin-top: 5px; line-height: 1.45; }}
    .video-shell video, .online-panel {{ max-height: clamp(340px, calc(100vh - 168px), 880px); }}
    .homework-head {{ padding: 12px 14px 9px; }}
    .homework-head h3 {{ font-size: 20px; }}
    @media (max-width: 1180px) {{
      .layout {{ grid-template-columns: 1fr; }}
      .video-shell video, .online-panel {{ max-height: clamp(340px, calc(100vh - 230px), 880px); }}
    }}
    .resubmit-panel {{ margin: 12px 0; padding: 16px; border: 1px solid #e5b3b3; border-radius: 14px; background: #fff7f6; color: #7c2f2f; }}
    .resubmit-panel[hidden] {{ display: none; }}
    .resubmit-panel textarea {{ display:block; width:100%; min-height:58px; margin:9px 0; padding:9px; border:1px solid #d4bdc2; border-radius:9px; resize:vertical; }}
    .resubmit-panel input[type=number] {{ width:110px; padding:9px; border:1px solid #d4bdc2; border-radius:9px; font:inherit; }}
    .resubmit-panel button {{ min-height:38px; }}
    .resubmit-panel p {{ margin: 0 0 8px; }}
    .playback-help {{ margin: 12px 0 0; padding: 14px 16px; border: 1px solid #e5cfa8; border-radius: 14px; background: #fffaf0; color: #6b4d12; }}
    .playback-help[hidden] {{ display: none; }}
    .playback-help__title {{ margin: 0 0 4px; font-weight: 800; }}
    .playback-help__detail {{ margin: 0 0 10px; font-size: .92rem; line-height: 1.55; }}
    .playback-help__actions {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .playback-help__note {{ margin: 10px 0 0; font-size: .88rem; }}
    .playback-help__diagnostics {{ width: 100%; min-height: 120px; margin-top: 10px; padding: 9px; border: 1px solid #d9c8a4; border-radius: 9px; font: 12px/1.5 ui-monospace, Consolas, monospace; resize: vertical; }}
    /* 全屏时统一黑底、视频居中：不给播放器留浅色缝隙，也不会出现上下两条白边。 */
    video:fullscreen {{ width: 100%; height: 100%; max-width: none; max-height: none; object-fit: contain; background: #000; }}
    video:fullscreen::backdrop {{ background: #000; }}
    /* 全屏按钮对的是 .video-shell（不是 <video>），原来只有 video:fullscreen
       一条规则，选择器对不上 → 进全屏只把外壳撑大、里面仍是 680px 的视频。 */
    .video-shell:fullscreen {{ width: 100vw; height: 100vh; max-width: none; max-height: none; border-radius: 0; background: #000; }}
    .video-shell:fullscreen video {{ width: 100%; height: 100%; max-width: none; max-height: none; object-fit: contain; background: #000; }}
    .video-shell:fullscreen .player-controls {{ padding: 34px 24px 18px; }}
    .video-shell:fullscreen .online-panel {{ max-height: none; height: 100%; }}
    html:fullscreen, body:fullscreen {{ background: #000; }}
  </style>
</head>
<body>
  <main>
    <div class="save-toast" id="saveToast" role="status" aria-live="polite"></div>
    <header class="page-head">
      <h2>{title}</h2>
      <p>左边看视频，右边同步填写。草稿会自动保存到本机浏览器里，点“保存作业”后才会写入本地作业文件。</p>
    </header>
    {watch_badge}
    <div class="layout">
      <section class="video-panel">
        <div class="video-card">
          <div class="video-shell">
            <video id="video" controlsList="nodownload" src="{video_url}" playsinline></video>
            <div class="player-controls" id="playerControls">
              <div class="pc-seek" id="playerSeek" role="slider" tabindex="0" aria-label="播放进度，小猫推着毛线球前进" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
                <div class="pc-track"><div class="pc-fill" id="playerFill"></div></div>
                <div class="pc-marker" id="playerMarker" aria-hidden="true">
                  <div class="cat-wrap"><div class="cat cat-frames"></div><div class="cat-alt cat-frames"></div></div>
                  <img class="ball" alt="" src="{MARKER_BALL_URI}">
                </div>
              </div>
              <div class="pc-row">
                <button class="pc-btn" type="button" id="playerPlay" aria-label="播放"><svg viewBox="0 0 24 24" id="playerPlayIcon"><path d="M8 5v14l11-7z"/></svg></button>
                <span class="pc-time" id="playerTime">0:00 / 0:00</span>
                <span class="pc-spacer"></span>
                <button class="pc-btn pc-rate" type="button" id="playerRate" aria-label="倍速" title="点击切换播放速度">1.0x</button>
                <button class="pc-btn" type="button" id="playerMute" aria-label="静音"><svg viewBox="0 0 24 24"><path d="M4 10v4h4l5 4V6l-5 4H4zM17 9l4 6m0-6-4 6"/></svg></button>
                <button class="pc-btn" type="button" id="playerFullscreen" aria-label="全屏"><svg viewBox="0 0 24 24"><path d="M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4"/></svg></button>
              </div>
            </div>
            <div class="online-panel" id="onlinePanel" hidden>
              <div class="online-brand" id="onlineBrand">
                <div class="online-brand-icon">▶</div>
                <p class="online-brand-title">抖音官方视频</p>
                <p class="online-brand-sub">请在官方页面观看本视频，观看时长会自动计时</p>
              </div>
              <iframe id="officialFrame" class="official-frame" title="抖音官方视频页面" allow="autoplay; fullscreen; encrypted-media; picture-in-picture" hidden></iframe>
              <p class="online-lead" id="onlineLead">视频无法在本页内嵌播放时，请点击下方按钮在新标签打开官方页面观看。</p>
              <div class="online-actions">
                <button class="primary online-open" type="button" id="openOfficialButton" aria-label="打开抖音官方视频">打开抖音官方视频&nbsp;&nbsp;→</button>
              </div>
              <p class="online-timer" id="onlineTimer" hidden></p>
            </div>
          </div>
          <div class="status-card">
            <p id="status">{online_initial_status}</p>
            <!-- P1（2026-11-29 播放卡顿修复）：本地视频未下载时在线播放的显性提示。
                 在线流解析出后 needs_download 会变 False，这个横幅仍保留，引导先下载。 -->
            <p class="warn" id="localMissingBanner" hidden>本地视频未下载，当前为在线播放，直链可能过期导致卡顿；建议回到软件里下载本条后再看，下载后播放更稳定。</p>
            <p id="learningSession" class="warn" role="timer" aria-live="off" style="font-size:1.3rem;font-weight:800;letter-spacing:.02em;padding:14px 18px;border-radius:14px;border:2px solid currentColor;" hidden></p>
            <p class="script-error" id="scriptError" hidden></p>
            <div class="watch-meter-wrap">
              <div class="watch-meter" aria-label="有效观看进度"><span id="watchMeterBar"></span></div>
              <div class="watch-marker" id="watchMarker" aria-hidden="true">
                <div class="cat-wrap"><div class="cat cat-frames"></div><div class="cat-alt cat-frames"></div></div>
                <img class="ball" alt="" src="{MARKER_BALL_URI}">
              </div>
            </div>
            <p class="watch-percent" id="watchPercent">有效观看：0%，播放位置：0%。</p>
            <!-- P0-2：完成观看按钮移出 #onlinePanel，本地模式也渲染；
                 自动标记失败后可点它立即重试，不用等 15 秒退避。 -->
            <button class="secondary online-done" type="button" id="completeOnlineButton" disabled>完成观看</button>
            <p class="warn">规则：实际播放累计达到视频时长约 85%，并且播放位置到达 90% 以后，才会自动完成。</p>
            <div class="playback-help" id="playbackHelp" hidden>
              <p class="playback-help__title" id="playbackHelpTitle">播放似乎卡住了</p>
              <p class="playback-help__detail" id="playbackHelpDetail">可以先重试本地播放；仍然不行就用系统播放器继续看。</p>
              <div class="playback-help__actions">
                <button class="secondary" type="button" id="retryPlaybackButton">重试本地播放</button>
                <button class="secondary" type="button" id="openExternalButton" hidden>用系统播放器打开</button>
                <button class="secondary" type="button" id="copyDiagnosticsButton">复制诊断</button>
                <button class="secondary" type="button" id="redownloadVideoButton" hidden>重新下载这条</button>
                <button class="secondary" type="button" id="deleteVideoButton" hidden>删除文件</button>
              </div>
              <p class="playback-help__note" id="playbackHelpNote" hidden></p>
              <textarea class="playback-help__diagnostics" id="diagnosticsBox" readonly hidden aria-label="诊断信息"></textarea>
            </div>
          </div>
        </div>
      </section>
      <aside class="homework-panel">
        <section class="homework-card" id="homework">
          <div class="homework-head">
            <div class="homework-top-row">
              <div class="homework-title-block">
                <h3>作业填写区</h3>
              </div>
              <div class="homework-tools" {homework_tools_attrs}>
                <span class="draft-badge neutral" id="draftBadge">草稿：未修改</span>
                <div class="tool-buttons">
                  <button class="primary" type="submit" form="homeworkForm">保存作业</button>
                  <button class="secondary" type="button" id="clearDraftButton">清空草稿</button>
                  <button class="selfcheck-ready" type="button" id="goSelfCheckButton" disabled>保存作业后去自查</button>
                </div>
              </div>
            </div>
            <p class="homework-hint" title="{output_hint}">{homework_hint}</p>
            <div class="resubmit-panel" id="resubmitPanel" hidden>
              <p id="resubmitText">本视频的作答窗口已结束，不能再修改答案；已保存的内容仍可正常提交。若作业还没交、需要补写，请申请教师放行。</p>
              <textarea id="resubmitReason" maxlength="500" placeholder="可选：说明超时原因"></textarea>
              <label for="resubmitMinutes">希望补做多久（5–180 分钟）</label>
              <input id="resubmitMinutes" type="number" min="5" max="180" step="1" value="20" inputmode="numeric">
              <button class="primary" type="button" id="resubmitButton">申请重新开放作答（需老师批准）</button>
              <button class="primary" type="button" id="resubmitActivateButton" hidden>开始补时</button>
              <p id="resubmitPickupHint" hidden></p>
              <p id="resubmitStatus" role="status"></p>
            </div>
            <div class="question-jump" id="questionJump">{question_jump_html}</div>
          </div>
          <form class="homework-form" id="homeworkForm" action="{homework_save_url}" method="post">
            {homework_fields_html}
            <div class="actions">
              <span id="homeworkStatus"></span>
            </div>
          </form>
        </section>
      </aside>
    </div>
  </main>
  <script>
    const video = document.getElementById('video');
    const statusBox = document.getElementById('status');
    // 在线模式共享状态（供 tick / beforeunload 访问；具体赋值在 onlineMode 块内）
    let onlineShared = {{ opened: false, refresh: null }};
    const homeworkForm = document.getElementById('homeworkForm');
    const hasHomeworkFields = {has_homework_fields};
    const homeworkStatus = document.getElementById('homeworkStatus');
    const draftBadge = document.getElementById('draftBadge');
    const clearDraftButton = document.getElementById('clearDraftButton');
    const goSelfCheckButton = document.getElementById('goSelfCheckButton');
    const questionJump = document.getElementById('questionJump');
    const saveToast = document.getElementById('saveToast');
    const scriptError = document.getElementById('scriptError');
    const watchMeterBar = document.getElementById('watchMeterBar');
    const watchPercent = document.getElementById('watchPercent');
    const watchMarker = document.getElementById('watchMarker');
    let lastWatchPercent = 0;
    function positionWatchMarker(percent) {{
      lastWatchPercent = Number.isFinite(percent) ? percent : 0;
      if (!watchMarker) return;
      const meter = watchMarker.parentElement
        ? watchMarker.parentElement.querySelector('.watch-meter')
        : null;
      const width = meter ? meter.clientWidth : 0;
      const half = 12;
      const usable = Math.max(1, width - half * 2);
      const ratio = Math.max(0, Math.min(100, lastWatchPercent)) / 100;
      const cx = half + usable * ratio;
      watchMarker.style.left = `${{cx.toFixed(1)}}px`;
      const watchCat = watchMarker.querySelector('.cat-wrap');
      if (watchCat) {{
        // 猫在球左后方（右偏移 24 + 宽 47），靠左时淡出，避免跑出卡片
        watchCat.style.opacity = String(Math.max(0, Math.min(1, (cx - 71) / 26)));
      }}
    }}
    function setWatchMeterPercent(percent) {{
      const value = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
      if (watchMeterBar) {{
        watchMeterBar.style.width = `${{value}}%`;
      }}
      positionWatchMarker(value);
    }}
    window.addEventListener('resize', () => positionWatchMarker(lastWatchPercent));
    const sessionId = '{session_id}';
    const draftKey = '{draft_key}';
    const initialWatchedSeconds = {initial_watched_seconds};
    const initialLastPositionSeconds = {initial_last_position_seconds};
    const initialCompleted = {initial_completed};
    const onlineMode = {online_mode};
    const needsDownload = {needs_download};
    // P1（2026-11-29 播放卡顿修复）：本地文件缺失的显性标记，在线流解析出后仍保留。
    const localFileMissing = {local_file_missing};
    const onlineUrl = {online_url};
    // P1-2：直链解析状态（后台解析完成前页面靠重试拿新直链）。
    let streamResolving = {stream_resolving};
    let hasOnlineStream = {has_online_stream};
    const hasOnlineSource = {has_online_source};
    const completeWatchButton = document.getElementById('completeOnlineButton');
    // 服务端权威计时最近一次回显是否达标（由 sendEvidence 的响应更新）。
    let serverTimerEligible = false;
    // P0-2：本地模式「完成观看」按钮的可用状态由 authoritative_timer 驱动：
    // 服务端计时已达标，或本地已满足 85% 观看 + 90% 位置，任一即亮起。
    function refreshLocalCompleteButton() {{
      if (onlineMode || !completeWatchButton) return;
      if (sent) {{
        completeWatchButton.disabled = true;
        return;
      }}
      const state = currentWatchState();
      completeWatchButton.disabled = !(serverTimerEligible || completionReady(state));
    }}
    function refreshCompleteButtonFromTimer(timer) {{
      if (!timer || typeof timer !== 'object') return;
      serverTimerEligible = Boolean(timer.eligible);
      refreshLocalCompleteButton();
    }}
    let learningSessionExpiresAt = {learning_session_expires_at};
    let learningSessionDurationSeconds = {learning_session_duration_seconds};
    const declaredDuration = Number({declared_video_duration_seconds}) || 0;
    let teacherWindowGranted = {initial_window_granted};
    let grantNeedsActivation = {initial_grant_pending};
    let pendingGrantSeconds = Number({pending_window_seconds}) || 0;
    let grantPickupExpiresAt = Number({pending_pickup_expires_at}) || 0;
    let windowLockState = null;
    const windowReopenable = {window_reopenable};
    const resubmitPanel = document.getElementById('resubmitPanel');
    const resubmitButton = document.getElementById('resubmitButton');
    const resubmitActivateButton = document.getElementById('resubmitActivateButton');
    const resubmitPickupHint = document.getElementById('resubmitPickupHint');
    const resubmitReason = document.getElementById('resubmitReason');
    const resubmitMinutes = document.getElementById('resubmitMinutes');
    if (resubmitMinutes && learningSessionDurationSeconds) resubmitMinutes.value = String(Math.max(5, Math.min(180, Math.round(Number(learningSessionDurationSeconds) / 60))));
    const resubmitStatus = document.getElementById('resubmitStatus');
    let resubmitPollTimer = null;
    const maxAttachmentBytes = 20 * 1024 * 1024;
    const maxWatchCreditSeconds = 30;
    const seekJumpToleranceSeconds = 2.5;
    // 观看证据上报节流：30 秒一次，且累计秒数至少涨 5 秒才发。
    // 两次都写进常量，避免以后又在两个地方各写一个魔法数字。
    const REPORT_INTERVAL_SECONDS = 30;
    const REPORT_MIN_GROWTH_SECONDS = 5;
    let sessionWatched = 0;
    let lastTime = 0;
    let lastTick = 0;
    // 之前的窗口只剩「上一个自然日」那一条时，重看本视频可以重新开今天的窗口，
    // 所以这里不能因为「以前完成过」就跳过核验上报——否则学生隔天回来永远解不开。
    let sent = initialCompleted && !windowReopenable;
    let lastReport = 0;
    // 上一次成功上报时的「累计有效观看秒数」，用于「没涨够就不发」的增量门槛。
    let lastReportWatched = initialWatchedSeconds;
    let completeError = '';
    let completeRetryAt = 0;
    let draftTimer = null;
    let draftDirty = false;
    let toastTimer = null;
    function refreshLearningSession() {{
      const node = document.getElementById('learningSession');
      if (!node) return;
      const hasWindow = Boolean(learningSessionExpiresAt && learningSessionDurationSeconds);
      // v2 待领取：还没有起止时间，但页面必须给「开始补时」，不能静默什么都不显示。
      if (!hasWindow && !grantNeedsActivation) return;
      const remaining = hasWindow
        ? Math.max(0, Math.ceil(Number(learningSessionExpiresAt) - Date.now() / 1000))
        : 0;
      const minutes = Math.floor(remaining / 60);
      const seconds = remaining % 60;
      node.hidden = false;
      if (grantNeedsActivation) {{
        node.textContent = '老师已批准补时，点下方「开始补时」后才开始计时。';
      }} else if (remaining > 0) {{
        node.textContent = `${{teacherWindowGranted ? '老师已放行，补交' : '本视频作答'}}剩余：${{minutes}}分${{String(seconds).padStart(2, '0')}}秒`;
      }} else {{
        node.textContent = '本视频的作答窗口已结束，答案已冻结（不能再改）；已保存的内容仍可正常提交自查。';
      }}
      if (resubmitPanel) resubmitPanel.hidden = (remaining > 0 && !grantNeedsActivation) || !hasHomeworkFields;
      const resubmitTextNode = document.getElementById('resubmitText');
      if (resubmitTextNode && remaining <= 0) {{
        resubmitTextNode.textContent = grantNeedsActivation
          ? '老师已经批准这次补时。点「开始补时」后窗口才开始计时，计时期间可修改并保存答案。'
          : '本次作答窗口已结束：已保存的答案仍可提交自查；需要补写请点下方「申请老师放行」，批准后本页会自动刷新。';
      }}
      if (resubmitButton) resubmitButton.hidden = Boolean(grantNeedsActivation);
      if (resubmitActivateButton) {{
        resubmitActivateButton.hidden = !grantNeedsActivation;
        if (grantNeedsActivation) {{
          const label = pendingGrantSeconds > 0 ? `开始补时（${{Math.round(pendingGrantSeconds / 60)}} 分钟）` : '开始补时';
          resubmitActivateButton.textContent = label;
        }}
      }}
      if (resubmitPickupHint) {{
        resubmitPickupHint.hidden = !grantNeedsActivation || !grantPickupExpiresAt;
        if (!resubmitPickupHint.hidden) {{
          const deadline = new Date(grantPickupExpiresAt * 1000);
          const pad = (value) => String(value).padStart(2, '0');
          resubmitPickupHint.textContent = `领取期限：${{deadline.getFullYear()}}-${{pad(deadline.getMonth() + 1)}}-${{pad(deadline.getDate())}} ${{pad(deadline.getHours())}}:${{pad(deadline.getMinutes())}} 前开始仍有效，过期需重新申请。`;
        }}
      }}
      // 这个函数每秒跑一次，全量改写 disabled 会让播放页持续掉帧；
      // 只在「锁定/解锁」真正翻转时才动 DOM。
      const windowOpen = remaining > 0;
      if (windowLockState !== windowOpen) {{
        windowLockState = windowOpen;
        homeworkForm.querySelectorAll('textarea[data-key], input.attachment-input').forEach((field) => {{ field.disabled = !windowOpen; }});
        homeworkForm.querySelectorAll('.attachment-delete').forEach((button) => {{ button.disabled = !windowOpen; }});
        const saveButton = document.querySelector('button[form="homeworkForm"]');
        if (saveButton) saveButton.disabled = !windowOpen;
        if (clearDraftButton) clearDraftButton.disabled = !windowOpen;
      }}
    }}
    async function pollResubmit(options) {{
      const silent = Boolean(options && options.silent);
      if (!resubmitPanel || resubmitPanel.hidden) return;
      try {{
        const response = await fetch('{resubmit_status_url}', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:'{{}}' }});
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) throw new Error(data.error || '查询失败');
        const request = data.request || {{}};
        const windowState = data.answer_window || {{}};
        if (request.status === 'approved' && request.needs_activation) {{
          // 老师批了但计时还没开始：给「开始补时」按钮，不假装已放行。
          grantNeedsActivation = true;
          pendingGrantSeconds = Number(request.window_seconds) || pendingGrantSeconds;
          grantPickupExpiresAt = Number(request.grant_pickup_expires_at) || grantPickupExpiresAt;
          resubmitStatus.textContent = '老师已批准补时，点「开始补时」后开始计时。';
          resubmitButton.disabled = false;
          refreshLearningSession();
        }} else if (request.status === 'approved' && (request.grant_state === 'expired' || request.pickup_expired)) {{
          grantNeedsActivation = false;
          resubmitStatus.textContent = '这次补时的领取期限已过，需要重新申请。';
          resubmitButton.disabled = false;
          refreshLearningSession();
        }} else if (request.status === 'approved' && windowState.granted) {{
          grantNeedsActivation = false;
          learningSessionExpiresAt = Number(windowState.expires_at);
          learningSessionDurationSeconds = Number(windowState.duration_seconds);
          teacherWindowGranted = true;
          resubmitStatus.textContent = '老师已批准，新的作答窗口已开启。';
          if (resubmitPollTimer) {{ clearInterval(resubmitPollTimer); resubmitPollTimer = null; }}
          refreshLearningSession();
        }} else if (request.status === 'approved') {{
          // 云端批了但本地没拿到有效放行窗口：不能静默干等，也不能假装已开启。
          resubmitStatus.textContent = '老师已批准，正在同步放行时间；若超过 1 分钟仍未解锁，请关闭本页后重新打开该视频。';
          resubmitButton.disabled = true;
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({{ silent: true }}), 5000);
        }} else if (request.status === 'rejected') {{
          resubmitStatus.textContent = '老师已拒绝：' + (request.teacher_note || '未填写说明') + '。可重新申请。';
          resubmitButton.disabled = false;
          if (resubmitPollTimer) {{ clearInterval(resubmitPollTimer); resubmitPollTimer = null; }}
        }} else if (request.status === 'pending') {{
          resubmitStatus.textContent = '已发送申请，等待老师审批。';
          resubmitButton.disabled = true;
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({{ silent: true }}), 5000);
        }}
      }} catch (error) {{
        if (!silent) resubmitStatus.textContent = error.message || '暂时无法查询审批状态，未获得批准前不会解锁。';
      }}
    }}
    if (resubmitButton) resubmitButton.addEventListener('click', async () => {{
      const requestedMinutes = Number(resubmitMinutes.value);
      if (!Number.isInteger(requestedMinutes) || requestedMinutes < 5 || requestedMinutes > 180) {{
        resubmitStatus.textContent = '申请时长请输入 5 到 180 分钟的整数。';
        return;
      }}
      resubmitButton.disabled = true;
      resubmitStatus.textContent = '正在发送申请…';
      try {{
        const response = await fetch('{resubmit_request_url}', {{
          method:'POST', headers:{{'Content-Type':'application/json'}},
          body:JSON.stringify({{reason:resubmitReason.value || '', requested_minutes:requestedMinutes}})
        }});
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) throw new Error(data.error || '申请失败');
        if (data.request && data.request.status === 'approved' && data.request.needs_activation) {{
          grantNeedsActivation = true;
          pendingGrantSeconds = Number(data.request.window_seconds) || pendingGrantSeconds;
          grantPickupExpiresAt = Number(data.request.grant_pickup_expires_at) || grantPickupExpiresAt;
          resubmitButton.disabled = false;
          resubmitStatus.textContent = '已批准，点「开始补时」后开始计时。';
          refreshLearningSession();
        }} else if (data.request && data.request.status === 'approved' && data.answer_window && data.answer_window.granted) {{
          grantNeedsActivation = false;
          learningSessionExpiresAt = Number(data.answer_window.expires_at);
          learningSessionDurationSeconds = Number(data.answer_window.duration_seconds);
          teacherWindowGranted = true;
          resubmitStatus.textContent = '申请已批准，作答窗口已开启。';
          refreshLearningSession();
        }} else if (data.request && data.request.status === 'approved') {{
          resubmitStatus.textContent = '老师已批准，正在同步放行时间…';
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({{ silent: true }}), 5000);
        }} else {{
          resubmitStatus.textContent = '申请已送达老师，等待审批。';
          if (!resubmitPollTimer) resubmitPollTimer = setInterval(() => pollResubmit({{ silent: true }}), 5000);
        }}
      }} catch (error) {{
        resubmitStatus.textContent = error.message || '申请失败；未获批准前不会解锁。';
        resubmitButton.disabled = false;
      }}
    }});
    if (resubmitActivateButton) resubmitActivateButton.addEventListener('click', async () => {{
      resubmitActivateButton.disabled = true;
      resubmitStatus.textContent = '正在开始补时…';
      try {{
        const response = await fetch('{resubmit_activate_url}', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:'{{}}' }});
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) throw new Error(data.error || '开始补时失败');
        const windowState = data.answer_window || {{}};
        if (!windowState.granted) throw new Error('补时尚未生效，请稍后重试。');
        grantNeedsActivation = false;
        teacherWindowGranted = true;
        learningSessionExpiresAt = Number(windowState.expires_at);
        learningSessionDurationSeconds = Number(windowState.duration_seconds);
        resubmitStatus.textContent = '补时已开始，计时中。';
        if (resubmitPollTimer) {{ clearInterval(resubmitPollTimer); resubmitPollTimer = null; }}
        refreshLearningSession();
        showToast('补时已开始，可以继续修改答案。');
      }} catch (error) {{
        resubmitStatus.textContent = error.message || '开始补时失败，请稍后重试。';
        resubmitActivateButton.disabled = false;
      }}
    }});
    // 学生上次申请后关掉了页面：重新打开或切回前台时主动同步一次审批结果，
    // 不需要退出去再点进来，也不用再重复提交一次申请。
    async function resumeResubmitWatch() {{
      if (!resubmitPanel || resubmitPanel.hidden) {{
        if (resubmitPollTimer) {{ clearInterval(resubmitPollTimer); resubmitPollTimer = null; }}
        return;
      }}
      await pollResubmit({{ silent: true }});
      if (resubmitPanel && !resubmitPanel.hidden && !resubmitPollTimer) {{
        resubmitPollTimer = setInterval(() => pollResubmit({{ silent: true }}), 5000);
      }}
    }}
    document.addEventListener('visibilitychange', () => {{ if (!document.hidden) resumeResubmitWatch(); }});
    window.addEventListener('focus', () => {{ resumeResubmitWatch(); }});
    resumeResubmitWatch();
    window.addEventListener('error', (event) => {{
      if (!scriptError) {{
        return;
      }}
      scriptError.hidden = false;
      scriptError.textContent = `播放器脚本异常：${{event.message || '未知错误'}}。请关闭本页，回软件重新打开视频。`;
    }});
    function setDraftState(text, kind) {{
      draftBadge.textContent = text;
      draftBadge.className = `draft-badge ${{kind || 'neutral'}}`;
    }}
    function showToast(text) {{
      if (!saveToast) {{
        return;
      }}
      saveToast.textContent = text;
      saveToast.classList.add('show');
      if (toastTimer) {{
        clearTimeout(toastTimer);
      }}
      toastTimer = setTimeout(() => {{
        saveToast.classList.remove('show');
      }}, 5200);
    }}
    function filledCount(payload) {{
      return Object.values(payload).filter((value) => String(value || '').trim()).length;
    }}
    function formatBytes(size) {{
      const value = Number(size || 0);
      if (!Number.isFinite(value) || value <= 0) {{
        return '';
      }}
      if (value < 1024) {{
        return `${{value}} bytes`;
      }}
      if (value < 1024 * 1024) {{
        return `${{(value / 1024).toFixed(1)}} KB`;
      }}
      return `${{(value / 1024 / 1024).toFixed(1)}} MB`;
    }}
    function attachmentStatus(fieldKey) {{
      return homeworkForm.querySelector(`.attachment-status[data-field-key="${{CSS.escape(fieldKey)}}"]`);
    }}
    function attachmentList(fieldKey) {{
      return homeworkForm.querySelector(`.attachment-list[data-field-key="${{CSS.escape(fieldKey)}}"]`);
    }}
    function setAttachmentStatus(fieldKey, text, kind) {{
      const node = attachmentStatus(fieldKey);
      if (!node) {{
        return;
      }}
      node.textContent = text || '';
      node.className = `attachment-status ${{kind || ''}}`;
    }}
    function appendAttachmentItem(fieldKey, entry) {{
      const list = attachmentList(fieldKey);
      if (!list || !entry) {{
        return;
      }}
      const item = document.createElement('li');
      item.className = 'attachment-item';
      item.dataset.savedPath = entry.saved_path || '';
      const label = document.createElement('span');
      const sizeText = formatBytes(entry.size);
      label.textContent = `${{entry.file_name || entry.saved_name || '未命名附件'}}${{sizeText ? ` · ${{sizeText}}` : ''}}`;
      const button = document.createElement('button');
      button.className = 'attachment-delete';
      button.type = 'button';
      button.dataset.fieldKey = fieldKey;
      button.dataset.savedPath = entry.saved_path || '';
      button.textContent = '删除';
      item.append(label, button);
      list.appendChild(item);
    }}
    async function uploadAttachment(fieldKey, file) {{
      if (file.size > maxAttachmentBytes) {{
        throw new Error(`${{file.name}} 超过 20MB，请压缩后再上传。`);
      }}
      const form = new FormData();
      form.append('field_key', fieldKey);
      form.append('file', file, file.name);
      const response = await fetch('{attachment_upload_url}', {{
        method: 'POST',
        body: form
      }});
      const data = await readJsonResponse(response);
      if (!response.ok || !data.ok) {{
        throw new Error(data.error || '附件上传失败');
      }}
      appendAttachmentItem(fieldKey, data.attachment);
      return data;
    }}
    async function deleteAttachment(fieldKey, savedPath, button) {{
      const response = await fetch('{attachment_delete_url}', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ field_key: fieldKey, saved_path: savedPath }})
      }});
      const data = await readJsonResponse(response);
      if (!response.ok || !data.ok) {{
        throw new Error(data.error || '附件删除失败');
      }}
      const item = button ? button.closest('.attachment-item') : null;
      if (item) {{
        item.remove();
      }}
      return data;
    }}
    function collectHomeworkPayload() {{
      const payload = {{}};
      homeworkForm.querySelectorAll('textarea[data-key]').forEach((textarea) => {{
        payload[textarea.dataset.key] = textarea.value.trim();
      }});
      return payload;
    }}
    async function readJsonResponse(response) {{
      const text = await response.text();
      if (!text) {{
        return {{}};
      }}
      try {{
        return JSON.parse(text);
      }} catch (error) {{
        return {{ ok: false, error: '软件返回内容异常，请回到软件重新打开视频。' }};
      }}
    }}
    function saveDraft() {{
      try {{
        const draft = {{
          saved_at: new Date().toISOString(),
          values: collectHomeworkPayload()
        }};
        localStorage.setItem(draftKey, JSON.stringify(draft));
        draftDirty = false;
        setDraftState('草稿已保存', 'ok');
      }} catch (error) {{
        setDraftState('草稿保存失败', 'warn');
      }}
    }}
    function scheduleDraftSave() {{
      if (draftTimer) {{
        clearTimeout(draftTimer);
      }}
      draftDirty = true;
      setDraftState('正在保存草稿...', 'warn');
      draftTimer = setTimeout(saveDraft, 350);
    }}
    function restoreDraft() {{
      try {{
        const raw = localStorage.getItem(draftKey);
        if (!raw) {{
          return false;
        }}
        const parsed = JSON.parse(raw);
        const values = parsed && typeof parsed === 'object' && parsed.values && typeof parsed.values === 'object' ? parsed.values : null;
        if (!values) {{
          return false;
        }}
        let restored = false;
        homeworkForm.querySelectorAll('textarea[data-key]').forEach((textarea) => {{
          const key = textarea.dataset.key;
          const savedValue = typeof values[key] === 'string' ? values[key] : '';
          if (savedValue) {{
            textarea.value = savedValue;
            restored = true;
          }}
        }});
        if (restored) {{
          setDraftState('已恢复本地草稿', 'ok');
        }}
        return restored;
      }} catch (error) {{
        setDraftState('草稿读取失败', 'warn');
        return false;
      }}
    }}
    function clearDraft() {{
      try {{
        localStorage.removeItem(draftKey);
      }} catch (error) {{
        // ignore
      }}
      draftDirty = false;
      setDraftState('草稿已清除', 'neutral');
    }}
    function markSavedDraftSynced() {{
      try {{
        localStorage.removeItem(draftKey);
      }} catch (error) {{
        // ignore
      }}
      draftDirty = false;
      setDraftState('作业已保存', 'ok');
    }}
    if (questionJump) {{
      questionJump.addEventListener('click', (event) => {{
        const button = event.target.closest('button[data-target]');
        if (!button) {{
          return;
        }}
        const target = document.getElementById(button.dataset.target || '');
        if (!target) {{
          return;
        }}
        target.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
        target.focus();
      }});
    }}
    function evidencePayload(eventName) {{
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      // 卡顿、解码错误和系统播放器打开时，网页不能证明视频正在播放。
      // 发送 pause，避免服务端墙钟在画面停住时仍累计为有效观看。
      const playbackUnavailable = degradedPlayback &&
        (video.paused || video.readyState < 3 || Boolean(video.error));
      return {{
        event: playbackUnavailable ? 'pause' : eventName,
        session_id: sessionId,
        duration_seconds: duration,
        watched_seconds: sessionWatched,
        position_seconds: video.currentTime || 0,
        degraded_playback: degradedPlayback
      }};
    }}
    function clampRatio(value) {{
      if (!Number.isFinite(value)) {{
        return 0;
      }}
      return Math.max(0, Math.min(1, value));
    }}
    function refreshWatchStatus(duration, watchedRatio, positionRatio) {{
      // P0-2：按钮刷新放这里而不是 updateWatchProgress——后者处在
      // JS 用例「完成门槛与上报节流逐字一致」的比对区里，一行都不能加。
      // 放函数开头：已完成时也能把按钮禁掉，自动标记失败时也能亮起手动重试。
      refreshLocalCompleteButton();
      if (sent) {{
        setWatchMeterPercent(100);
        if (watchPercent) {{
          watchPercent.innerHTML = '<strong>有效观看：100%</strong>（已完成），播放位置已达标。';
        }}
        statusBox.textContent = '已自动标记完成，可以回到软件查看进度。';
        return;
      }}
      const watchedPercent = Math.floor(clampRatio(watchedRatio) * 100);
      const positionPercent = Math.floor(clampRatio(positionRatio) * 100);
      const totalWatched = initialWatchedSeconds + sessionWatched;
      setWatchMeterPercent(watchedPercent);
      if (watchPercent) {{
        watchPercent.innerHTML = `<strong>有效观看：${{watchedPercent}}%</strong>（累计有效播放 ${{Math.floor(totalWatched)}} 秒），播放位置：${{positionPercent}}%。`;
      }}
      // 自动标记失败后 errorText 会被保留：以前这里每秒把状态栏覆写成进度文案，
      // 于是「已累计有效播放…」和「自动标记失败…」每秒互相覆盖，整个观看过程都在闪。
      if (completeError) {{
        return;
      }}
      statusBox.textContent = duration > 0
        ? `已累计有效播放 ${{Math.floor(totalWatched)}} 秒，播放位置 ${{positionPercent}}%。`
        : '正在读取视频时长。如果长时间不变化，请关闭本页后从软件重新打开视频。';
    }}
    function settleWatchCredit(options = {{}}) {{
      const now = Date.now() / 1000;
      const currentTime = video.currentTime || 0;
      if (lastTick) {{
        const deltaWall = Math.max(0, now - lastTick);
        const deltaVideo = Math.max(0, currentTime - lastTime);
        const playbackRate = Number.isFinite(video.playbackRate) && video.playbackRate > 0 ? video.playbackRate : 1;
        const maxExpectedVideo = deltaWall * Math.max(1, playbackRate) + seekJumpToleranceSeconds;
        const playbackActive = (options.forceActive === true || !video.paused || video.ended) && !video.seeking;
        if (playbackActive && deltaWall > 0 && deltaVideo > 0 && deltaVideo <= maxExpectedVideo) {{
          // 倍速计入「绝对播放时长」：记的是**视频时间轴前进了多少**（deltaVideo），
          // 不再是墙钟 deltaWall。于是 2 倍速看 10 分钟算有效观看 20 分钟，
          // 1.25/1.5 倍按同比例放大，0.5 倍同理按比例缩小。
          //
          // 拖进度条仍然换不到时长：上面的 ``deltaVideo <= maxExpectedVideo``
          // （墙钟 × 倍率 + 跳转容差）已经挡掉了「一秒蹦十分钟」；这一行只是把
          // 校验通过的增量按真实速度记账。
          //
          // 单拍上限也要跟着倍率放大，否则 2 倍速时每拍最多只记 30 秒，
          // 长片会被硬压成半速（学生看完了却显示 50%）。
          const creditCap = maxWatchCreditSeconds * Math.max(1, playbackRate);
          sessionWatched += Math.min(deltaVideo, creditCap);
        }}
      }}
      lastTick = now;
      lastTime = currentTime;
      return now;
    }}
    function currentWatchState() {{
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      const totalWatched = initialWatchedSeconds + sessionWatched;
      const watchedRatio = duration > 0 ? totalWatched / duration : 0;
      const positionRatio = duration > 0 ? video.currentTime / duration : 0;
      return {{ duration, totalWatched, watchedRatio, positionRatio }};
    }}
    function completionReady(state) {{
      return state.duration > 0 && state.watchedRatio >= 0.85 && state.positionRatio >= 0.90;
    }}
    function updateWatchProgress(options = {{}}) {{
      const now = settleWatchCredit(options);
      const state = currentWatchState();
      refreshWatchStatus(state.duration, state.watchedRatio, state.positionRatio);
      if (!options.skipComplete && !sent && completionReady(state)) {{
        markComplete('threshold');
      }}
      return {{ ...state, now }};
    }}
    function maybeReportProgress(now) {{
      // 两层节流缺一不可：
      //  1) 时间间隔：原来 10 秒一次，每次都会让后端写 watch_log.json / task.json，
      //     长片看两小时就是 720 次小文件写盘，和视频读盘抢 I/O（现场「一卡一卡」）。
      //     现在 30 秒，与后端进度落盘的节流口径一致。
      //  2) 增量门槛：暂停、缓冲、后台标签页时累计秒数根本不涨，以前照样每 10 秒
      //     发一次空上报；涨不够 5 秒就不发，空转的上报直接归零。
      if (now - lastReport < REPORT_INTERVAL_SECONDS) return;
      const totalWatchedNow = initialWatchedSeconds + sessionWatched;
      if (totalWatchedNow - lastReportWatched < REPORT_MIN_GROWTH_SECONDS) return;
      lastReport = now;
      lastReportWatched = totalWatchedNow;
      sendEvidence('progress');
    }}
    function sendEvidence(eventName, useBeacon = false, extra = null) {{
      const payload = evidencePayload(eventName);
      if (extra && typeof extra === 'object') {{
        Object.assign(payload, extra);
      }}
      const body = JSON.stringify(payload);
      if (useBeacon && navigator.sendBeacon) {{
        const queued = navigator.sendBeacon('{progress_url}', new Blob([body], {{ type: 'application/json' }}));
        if (queued) {{
          return;
        }}
      }}
      fetch('{progress_url}', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body,
        keepalive: true
      }}).then((response) => {{
        if (!response || !response.ok) return null;
        return response.json().catch(() => null);
      }}).then((data) => {{
        // record_progress 的响应里带 authoritative_timer：用它驱动本地
        // 「完成观看」按钮的亮起（P0-2），顺带让服务端达标状态实时回显。
        if (data && data.authoritative_timer && typeof data.authoritative_timer === 'object') {{
          refreshCompleteButtonFromTimer(data.authoritative_timer);
        }}
      }}).catch(() => {{}});
    }}
    function completePayload(reason) {{
      const payload = evidencePayload('complete');
      payload.complete_reason = reason || 'threshold';
      return payload;
    }}
    function markComplete(reason, useBeacon = false) {{
      if (sent) {{
        return;
      }}
      // 失败后退避重试：以前 sent 立刻复位、tick 每秒重发，状态栏就被
      // 「进度文案 ↔ 自动标记失败」来回覆盖，形成整段观看都在闪的现象。
      if (Date.now() < completeRetryAt) {{
        return;
      }}
      sent = true;
      const payload = completePayload(reason);
      const body = JSON.stringify(payload);
      if (useBeacon && navigator.sendBeacon) {{
        const queued = navigator.sendBeacon('{complete_url}', new Blob([body], {{ type: 'application/json' }}));
        if (queued) {{
          return;
        }}
      }}
      fetch('{complete_url}', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body,
        keepalive: true
      }})
        .then((response) => {{
          if (!response.ok) {{
            // 服务端的真实原因（窗口已冻结 / 计时未达标 …）必须让用户看到，
            // 不能只显示一句「自动标记失败」。
            return response.json()
              .then((data) => {{ throw new Error((data && data.error) || `学习记录保存失败（HTTP ${{response.status}}）`); }})
              .catch((error) => {{
                if (error instanceof Error && error.message) {{
                  throw error;
                }}
                throw new Error(`学习记录保存失败（HTTP ${{response.status}}）`);
              }});
          }}
          return response.json().catch(() => ({{ ok: true }}));
        }})
        .then((result) => {{
          completeError = '';
          completeRetryAt = 0;
          if (result && result.learning_session_expires_at) {{
            learningSessionExpiresAt = Number(result.learning_session_expires_at);
            learningSessionDurationSeconds = Number(result.learning_session_duration_seconds || 0);
            refreshLearningSession();
          }}
          // 核验完成即开启作答窗口（时长以后端返回为准），这里立刻把倒计时显示出来。
          if (result && result.answer_window && result.answer_window.enabled) {{
            learningSessionExpiresAt = Number(result.answer_window.expires_at);
            learningSessionDurationSeconds = Number(result.answer_window.duration_seconds || 0);
            refreshLearningSession();
          }}
          statusBox.className = 'ok';
          statusBox.textContent = '已自动标记完成，可以回到软件查看进度。';
          setWatchMeterPercent(100);
          if (watchPercent) {{
            watchPercent.innerHTML = '<strong>有效观看：100%</strong>（已完成），播放位置已达标。';
          }}
        }})
        .catch((error) => {{
          sent = false;
          completeError = String((error && error.message) || '自动标记失败');
          completeRetryAt = Date.now() + 15000;
          statusBox.className = 'warn';
          statusBox.textContent = `自动标记失败：${{completeError}}（15 秒后自动重试，也可以点「完成观看」立即重试）`;
        }});
    }}
    function tick() {{
      if (onlineMode) {{
        // 在线模式：视频在官方页播放，本地 video 无进度；状态由服务端权威计时回显
        if (onlineShared.opened && !sent && typeof onlineShared.refresh === 'function') {{
          onlineShared.refresh();
        }}
        return;
      }}
      const state = updateWatchProgress();
      maybeReportProgress(state.now);
    }}
    homeworkForm.addEventListener('input', scheduleDraftSave);
    homeworkForm.addEventListener('change', scheduleDraftSave);
    homeworkForm.querySelectorAll('.attachment-input[data-field-key]').forEach((input) => {{
      input.addEventListener('change', async () => {{
        const fieldKey = input.dataset.fieldKey || '';
        const files = Array.from(input.files || []);
        if (!fieldKey || files.length === 0) {{
          return;
        }}
        setAttachmentStatus(fieldKey, `正在上传 ${{files.length}} 个附件...`, 'warn');
        try {{
          for (const file of files) {{
            await uploadAttachment(fieldKey, file);
          }}
          setAttachmentStatus(fieldKey, `已上传 ${{files.length}} 个附件`, 'ok');
          showToast(`附件已上传\\n${{files.map((file) => file.name).join('\\n')}}`);
        }} catch (error) {{
          setAttachmentStatus(fieldKey, error.message || '附件上传失败', 'warn');
          showToast(`附件上传失败\\n${{error.message || '请稍后重试'}}`);
        }} finally {{
          input.value = '';
        }}
      }});
    }});
    homeworkForm.addEventListener('click', async (event) => {{
      const button = event.target.closest('.attachment-delete[data-field-key][data-saved-path]');
      if (!button) {{
        return;
      }}
      const fieldKey = button.dataset.fieldKey || '';
      const savedPath = button.dataset.savedPath || '';
      if (!fieldKey || !savedPath) {{
        return;
      }}
      button.disabled = true;
      setAttachmentStatus(fieldKey, '正在删除附件...', 'warn');
      try {{
        await deleteAttachment(fieldKey, savedPath, button);
        setAttachmentStatus(fieldKey, '附件已删除', 'ok');
      }} catch (error) {{
        button.disabled = false;
        setAttachmentStatus(fieldKey, error.message || '附件删除失败', 'warn');
        showToast(`附件删除失败\\n${{error.message || '请稍后重试'}}`);
      }}
    }});
    clearDraftButton.addEventListener('click', () => {{
      clearDraft();
      homeworkForm.querySelectorAll('textarea[data-key]').forEach((textarea) => {{
        textarea.value = '';
      }});
      homeworkStatus.textContent = '本地草稿已清空。';
    }});
    goSelfCheckButton.addEventListener('click', () => {{
      // 播放页通常是嵌在主界面 <iframe> 里打开的，通知父窗口关掉播放器并切到
      // 「结果反馈」（自查）视图；独立打开（如系统浏览器）时退化为提示 + 关窗。
      try {{
        if (window.parent && window.parent !== window) {{
          window.parent.postMessage({{ type: 'studycheck-go-selfcheck' }}, '*');
          return;
        }}
      }} catch (_) {{ /* 跨域时走下面的兜底 */ }}
      showToast('作业已保存。请回到 StudyCheck 主界面，在“作业与自查”中点击“自查并提交”。');
      window.close();
    }});
    homeworkForm.addEventListener('submit', async (event) => {{
      event.preventDefault();
      if (!hasHomeworkFields) {{
        homeworkStatus.textContent = '本视频没有书面作业，无需保存。';
        return;
      }}
      const payload = collectHomeworkPayload();
      const filled = filledCount(payload);
      if (filled === 0) {{
        homeworkStatus.textContent = '还没有填写内容，暂不保存空作业。';
        setDraftState('未填写内容', 'warn');
        showToast('还没有填写内容\\n请先在右侧题目里填写答案，再点击“保存作业”。');
        return;
      }}
      homeworkStatus.textContent = '正在保存...';
      try {{
        const response = await fetch('{homework_save_url}', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify(payload)
        }});
        const data = await readJsonResponse(response);
        if (!response.ok || !data.ok) {{
          throw new Error(data.error || '保存失败');
        }}
        markSavedDraftSynced();
        const windowState = (data && data.answer_window) ? data.answer_window : {{}};
        if (windowState.pending) {{
          const pendingWindowSeconds = Number(windowState.duration_seconds || learningSessionDurationSeconds || 0);
          const pendingWindowPhrase = pendingWindowSeconds > 0
            ? ('开启 ' + Math.round(pendingWindowSeconds / 60) + ' 分钟作答窗口')
            : '开启作答窗口';
          homeworkStatus.textContent = '作业已暂存。请先看完视频通过核验，系统会自动' + pendingWindowPhrase + '，窗口内还能继续修改。';
          showToast('作业已暂存\\n请先看完视频并通过核验，之后会' + pendingWindowPhrase + '。');
        }} else {{
          homeworkStatus.textContent = '作业保存成功。可返回主界面进行自查与提交。';
          showToast('作业保存成功。');
        }}
        goSelfCheckButton.disabled = false;
        goSelfCheckButton.textContent = '去自查';
      }} catch (error) {{
        const reason = (error && error.message) ? String(error.message) : '软件返回内容异常，请回到软件重新打开视频。';
        try {{ saveDraft(); }} catch (draftError) {{ }}
        homeworkStatus.textContent = '保存失败：' + reason;
        showToast('保存失败\\n' + reason + '\\n已填写的内容已暂存在本机草稿，重新打开视频会自动恢复。');
      }}
    }});
    /* ---------- 自绘播放控制条 ---------- */
    const playerControls = document.getElementById('playerControls');
    const playerSeek = document.getElementById('playerSeek');
    const playerFill = document.getElementById('playerFill');
    const playerMarker = document.getElementById('playerMarker');
    const playerTime = document.getElementById('playerTime');
    const playerPlay = document.getElementById('playerPlay');
    const playerPlayIcon = document.getElementById('playerPlayIcon');
    const playerMute = document.getElementById('playerMute');
    const playerFullscreen = document.getElementById('playerFullscreen');
    const playerRate = document.getElementById('playerRate');
    let playerDragging = false;
    let playerSeekWidth = 0;
    let lastMarkerX = '';
    function measurePlayerSeek() {{
      playerSeekWidth = playerSeek ? playerSeek.clientWidth : 0;
    }}
    measurePlayerSeek();
    if (playerSeek && typeof ResizeObserver === 'function') {{
      new ResizeObserver(measurePlayerSeek).observe(playerSeek);
    }}
    window.addEventListener('resize', measurePlayerSeek);
    document.addEventListener('fullscreenchange', measurePlayerSeek);
    // 上一次渲染的「是否暂停」。null 表示还没渲染过，第一次必须画。
    let lastPausedRendered = null;
    if (onlineMode && playerControls) {{
      playerControls.hidden = true;
    }}
    function formatClock(value) {{
      const total = Math.max(0, Math.floor(Number(value) || 0));
      return Math.floor(total / 60) + ':' + String(total % 60).padStart(2, '0');
    }}
    function positionPlayerMarker(ratio) {{
      if (!playerSeek) return;
      const width = playerSeekWidth;
      const half = 11;
      const usable = Math.max(1, width - half * 2);
      const clamped = Math.max(0, Math.min(1, ratio));
      const cx = half + usable * clamped;
      const markerX = cx.toFixed(1) + 'px';
      if (markerX === lastMarkerX) return;
      lastMarkerX = markerX;
      playerMarker.style.left = markerX;
      playerFill.style.width = markerX;
      const pcCat = playerMarker.querySelector('.cat-wrap');
      if (pcCat) {{
        pcCat.style.opacity = String(Math.max(0, Math.min(1, (cx - 65) / 26)));
      }}
    }}
    function syncPlayerControls() {{
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      const ratio = duration > 0 ? (video.currentTime || 0) / duration : 0;
      positionPlayerMarker(ratio);
      if (playerTime) {{
        const clock = formatClock(video.currentTime) + ' / ' + formatClock(duration);
        if (playerTime.textContent !== clock) playerTime.textContent = clock;
      }}
      if (playerSeek) {{
        const percent = String(Math.round(ratio * 100));
        if (playerSeek.getAttribute('aria-valuenow') !== percent) playerSeek.setAttribute('aria-valuenow', percent);
      }}
      if (playerPlayIcon) {{
        // 只在状态真的变了才重绘：timeupdate 每秒触发约 4 次，以前每次都换
        // innerHTML，等于每秒把按钮里的节点销毁重建 4 次（点击会被吞、还费性能）。
        const pausedNow = Boolean(video.paused);
        if (pausedNow !== lastPausedRendered) {{
          lastPausedRendered = pausedNow;
          playerPlayIcon.innerHTML = pausedNow
            ? '<path d="M8 5v14l11-7z"/>'
            : '<path d="M7 5h4v14H7zM15 5h4v14h-4z"/>';
        }}
      }}
    }}
    function seekPlayerFromPointer(event) {{
      const rect = playerSeek.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      if (duration > 0) {{
        video.currentTime = ratio * duration;
      }}
      syncPlayerControls();
    }}
    if (playerSeek) {{
      playerSeek.addEventListener('pointerdown', (event) => {{
        playerDragging = true;
        playerSeek.setPointerCapture(event.pointerId);
        seekPlayerFromPointer(event);
      }});
      playerSeek.addEventListener('pointermove', (event) => {{
        if (playerDragging) seekPlayerFromPointer(event);
      }});
      const endPlayerDrag = (event) => {{
        playerDragging = false;
        try {{ playerSeek.releasePointerCapture(event.pointerId); }} catch (err) {{}}
      }};
      playerSeek.addEventListener('pointerup', endPlayerDrag);
      playerSeek.addEventListener('pointercancel', endPlayerDrag);
      playerSeek.addEventListener('keydown', (event) => {{
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        const step = event.key === 'ArrowRight' ? 5 : -5;
        const duration = Number.isFinite(video.duration) ? video.duration : 0;
        video.currentTime = Math.max(0, Math.min(duration, (video.currentTime || 0) + step));
        syncPlayerControls();
      }});
    }}
    if (playerPlay) {{
      playerPlay.addEventListener('click', () => {{
        if (video.paused) {{ video.play().catch(() => {{}}); }} else {{ video.pause(); }}
      }});
    }}
    if (playerMute) {{
      playerMute.addEventListener('click', () => {{
        video.muted = !video.muted;
        playerMute.style.opacity = video.muted ? '.55' : '1';
        playerMute.setAttribute('aria-label', video.muted ? '取消静音' : '静音');
      }});
    }}
    if (playerRate) {{
      // 倍速：1.0 → 1.25 → 1.5 → 2.0 → 循环。
      // 计时侧按「视频时间轴前进量」累计绝对播放时长，倍率会如实放大
      // （2 倍速看 1 分钟记 2 分钟）；拖进度条依旧换不到时长，见 settleWatchCredit。
      const RATES = [1.0, 1.25, 1.5, 2.0];
      playerRate.addEventListener('click', () => {{
        // 改倍速前先用「旧倍率」把这一段的观看结算掉。否则 2.0x→1.0x 时，
        // 上一次 tick 到现在的 deltaVideo 会被新倍率的 maxExpectedVideo 判成
        // seek 越界而整段丢弃（页面卡顿/后台节流 >2.5s 时必现）。
        settleWatchCredit();
        const current = Number.isFinite(video.playbackRate) && video.playbackRate > 0 ? video.playbackRate : 1;
        const next = RATES[(RATES.indexOf(current) + 1 + RATES.length) % RATES.length] ?? 1.0;
        video.playbackRate = next;
        playerRate.textContent = (Number.isInteger(next) ? next.toFixed(1) : String(next)) + 'x';
        playerRate.setAttribute('aria-label', '当前 ' + next + ' 倍速');
      }});
    }}
    if (playerFullscreen) {{
      playerFullscreen.addEventListener('click', () => {{
        const shell = document.querySelector('.video-shell');
        if (document.fullscreenElement) {{
          document.exitFullscreen().catch(() => {{}});
        }} else if (shell && shell.requestFullscreen) {{
          shell.requestFullscreen().catch(() => {{}});
        }}
      }});
    }}
    document.addEventListener('fullscreenchange', () => {{
      if (playerFullscreen) {{
        playerFullscreen.setAttribute('aria-label', document.fullscreenElement ? '退出全屏' : '全屏');
      }}
      syncPlayerControls();
    }});
    ['timeupdate', 'loadedmetadata', 'play', 'pause', 'ended', 'seeked'].forEach((eventName) => {{
      video.addEventListener(eventName, syncPlayerControls);
    }});
    window.addEventListener('resize', syncPlayerControls);
    syncPlayerControls();
    /* ---------- 小猫跑动循环：两条进度条共用同一组 6 帧 ---------- */
    const CAT_SHEET_URI = '{cat_sheet_uri}';
    const CAT_FRAME_COUNT = {cat_frame_count};
    const CAT_FPS = 24;              // 源视频 24fps，一个循环 12 帧 = 0.5 秒
    const CAT_IDLE_FRAME = 0;
    const CAT_IDLE_ALT_FRAME = 6;    // 暂停交叉淡入时用的另一条腿姿势
    const catFrameBoxes = [];
    const catAltBoxes = [];
    const catSpriteWidths = new WeakMap();
    document.querySelectorAll('.cat-frames').forEach((box) => {{
      box.style.backgroundImage = 'url("' + CAT_SHEET_URI + '")';
      if (box.classList.contains('cat-alt')) catAltBoxes.push(box);
      else catFrameBoxes.push(box);
    }});
    let catFrameClock = 0;
    let catFrameIndex = -1;
    let catFrameLast = 0;
    let catIdleOn = null;
    function layoutCatSprites() {{
      catFrameBoxes.forEach((box) => {{
        const width = box.clientWidth || 0;
        const height = box.clientHeight || 0;
        if (!width || !height) return;
        catSpriteWidths.set(box, width);
        box.style.backgroundSize = (width * CAT_FRAME_COUNT) + 'px ' + height + 'px';
        box.style.backgroundPositionX = (-Math.max(0, catFrameIndex) * width) + 'px';
      }});
      catAltBoxes.forEach((box) => {{
        const width = box.clientWidth || 0;
        const height = box.clientHeight || 0;
        if (!width || !height) return;
        catSpriteWidths.set(box, width);
        box.style.backgroundSize = (width * CAT_FRAME_COUNT) + 'px ' + height + 'px';
        box.style.backgroundPositionX = (-CAT_IDLE_ALT_FRAME * width) + 'px';
      }});
    }}
    function showCatFrame(index) {{
      if (!catFrameBoxes.length) return;
      const next = ((index % CAT_FRAME_COUNT) + CAT_FRAME_COUNT) % CAT_FRAME_COUNT;
      if (next === catFrameIndex) return;
      catFrameIndex = next;
      catFrameBoxes.forEach((box) => {{
        const width = catSpriteWidths.get(box) || 0;
        box.style.backgroundPositionX = (-next * width) + 'px';
      }});
    }}
    function setCatIdle(isIdle) {{
      if (catIdleOn === isIdle) return;
      catIdleOn = isIdle;
      document.querySelectorAll('.pc-marker, .watch-marker').forEach((node) => {{
        node.classList.toggle('is-idle', isIdle);
      }});
    }}
    function catFrameTick(now) {{
      const delta = catFrameLast ? Math.min(0.1, (now - catFrameLast) / 1000) : 0;
      catFrameLast = now;
      if (!video.paused && !video.ended) {{
        catFrameClock += delta * (video.playbackRate || 1);
        showCatFrame(Math.floor(catFrameClock * CAT_FPS));
        // 标记位置跟着每一帧更新，避免只在 timeupdate（约 4 次/秒）时跳动
        syncPlayerControls();
        setCatIdle(false);
      }} else {{
        showCatFrame(CAT_IDLE_FRAME);
        setCatIdle(true);
      }}
      requestAnimationFrame(catFrameTick);
    }}
    requestAnimationFrame(layoutCatSprites);
    window.addEventListener('resize', layoutCatSprites);
    requestAnimationFrame(catFrameTick);
    video.addEventListener('loadedmetadata', () => {{ tick(); sendEvidence('loaded'); onStreamLoaded(); }});
    // D4：本地没有可用视频文件时，只提示「先拉取视频」，不给任何外部链接，
    // 也不进入官方页低监管链路（旧行为会把外链观看误记成学习进度）。
    if (needsDownload) {{
      video.hidden = true;
      statusBox.className = 'warn';
      // P1-2：直链还在后台解析时不判死刑，显示解析中、解析完成后自动播。
      statusBox.textContent = streamResolving
        ? '正在解析在线视频直链，请稍候，解析完成后自动开始播放…'
        : '本地还没有这条视频：请先在软件里点「拉取视频」下载本条，再重新打开播放页。';
      const completeButton = document.getElementById('completeOnlineButton');
      if (completeButton) {{
        completeButton.hidden = true;
      }}
      const onlinePanelNode = document.getElementById('onlinePanel');
      if (onlinePanelNode) {{
        onlinePanelNode.hidden = true;
      }}
    }}
    // ==== 播放托底：卡顿 / 打不开时给出可继续的路径 ====
    // 不猜原因、不自动补时长：只提供「重试本地播放 / 系统播放器打开 / 复制诊断」。
    const playbackHelp = document.getElementById('playbackHelp');
    const playbackHelpTitle = document.getElementById('playbackHelpTitle');
    const playbackHelpDetail = document.getElementById('playbackHelpDetail');
    const playbackHelpNote = document.getElementById('playbackHelpNote');
    const diagnosticsBox = document.getElementById('diagnosticsBox');
    const retryPlaybackButton = document.getElementById('retryPlaybackButton');
    const openExternalButton = document.getElementById('openExternalButton');
    const copyDiagnosticsButton = document.getElementById('copyDiagnosticsButton');
    const redownloadVideoButton = document.getElementById('redownloadVideoButton');
    const deleteVideoButton = document.getElementById('deleteVideoButton');
    const playbackItemId = {item_id_json};
    let stallTimer = null;
    let stallCount = 0;
    // 卡顿/解码失败仅标记播放不可用，不能改用墙钟补足本地视频的观看时长。
    // 恢复实际播放后，继续按媒体进度累计有效观看。
    let degradedPlayback = false;
    function markDegradedPlayback(reasonText) {{
      if (degradedPlayback) return;
      degradedPlayback = true;
      try {{
        sendEvidence('progress');
      }} catch (error) {{
        /* 忽略：上报失败不影响播放 */
      }}
      if (playbackHelpNote) {{
        playbackHelpNote.hidden = false;
        playbackHelpNote.textContent = (reasonText || '当前播放不稳定；画面恢复后才继续累计有效观看时长。');
      }}
    }}
    function showPlaybackHelp(titleText, detailText, options) {{
      if (!playbackHelp) return;
      const opts = options || {{}};
      playbackHelp.hidden = false;
      if (playbackHelpTitle) playbackHelpTitle.textContent = titleText;
      if (playbackHelpDetail) playbackHelpDetail.textContent = detailText;
      if (openExternalButton) openExternalButton.hidden = !opts.allowExternal;
      if (redownloadVideoButton) redownloadVideoButton.hidden = !opts.allowVideoActions;
      if (deleteVideoButton) deleteVideoButton.hidden = !opts.allowVideoActions;
      if (playbackHelpNote) {{
        playbackHelpNote.hidden = !opts.note;
        playbackHelpNote.textContent = opts.note || '';
      }}
    }}
    function hidePlaybackHelp() {{
      if (playbackHelp) playbackHelp.hidden = true;
      if (playbackHelpNote) playbackHelpNote.hidden = true;
    }}
    // 时长对不上时给学生的两条自救路径：重新下载这条 / 删除文件。
    // 服务端接口还没上线时要安静降级，不能白屏、不能抛未捕获异常。
    async function postVideoFileAction(path) {{
      try {{
        const response = await fetch(path, {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ video_id: playbackItemId, force: true }})
        }});
        if (response.status === 404) return {{ ok: false }};
        let data = null;
        try {{ data = await response.json(); }} catch (jsonError) {{ data = null; }}
        return data || {{ ok: false }};
      }} catch (error) {{
        return {{ ok: false }};
      }}
    }}
    function showVideoFileActionNote(text) {{
      if (!playbackHelpNote) return;
      playbackHelpNote.hidden = false;
      playbackHelpNote.textContent = text;
    }}
    if (redownloadVideoButton) {{
      redownloadVideoButton.addEventListener('click', async () => {{
        redownloadVideoButton.disabled = true;
        const result = await postVideoFileAction('/api/playback/redownload');
        redownloadVideoButton.disabled = false;
        if (!result || !result.ok) {{
          showVideoFileActionNote('暂不可用，请回软件里重新下载这条视频');
          return;
        }}
        showVideoFileActionNote('已开始重新下载这条视频，下载完成后刷新本页即可。');
      }});
    }}
    if (deleteVideoButton) {{
      deleteVideoButton.addEventListener('click', async () => {{
        // confirm 是原生模态、阻塞 JS 事件循环，视频仍在媒体线程上播，下一拍 credit 会被
        // maxWatchCreditSeconds 截断，学生白亏观看时长。先暂停再弹窗；确认后不自动恢复
        // （自动 play() 会被自动播放策略拦成 NotAllowedError，等于再造一个未捕获异常）。
        if (!video.paused) {{ video.pause(); }}
        if (!window.confirm('确定删除这条视频的下载文件吗？你的答题内容不会丢，删除后需要重新下载才能继续观看。')) return;
        deleteVideoButton.disabled = true;
        const result = await postVideoFileAction('/api/playback/delete-video');
        deleteVideoButton.disabled = false;
        if (!result || !result.ok) {{
          showVideoFileActionNote('暂不可用，请回软件里重新下载这条视频');
          return;
        }}
        showVideoFileActionNote('文件已删除，请回软件里重新下载这条视频后再继续观看。');
      }});
    }}
    // 时长探针：浏览器读到的时长和课程卡声明差太多，基本是下载到了错误的选集。
    let durationMismatchNotified = false;
    function checkDurationMismatch() {{
      if (durationMismatchNotified) return;
      if (onlineMode) return;
      if (!video.src) return;
      if (!(declaredDuration > 0)) return;
      const fileDuration = Number(video.duration) || 0;
      if (!(fileDuration > 0)) return;
      const deviation = Math.abs(fileDuration - declaredDuration) / declaredDuration;
      if (deviation <= 0.25) return;
      durationMismatchNotified = true;
      showPlaybackHelp(
        '这个视频文件和课程卡对不上',
        '课程卡声明 ' + Math.round(declaredDuration / 60) + ' 分钟，浏览器读到 ' + Math.round(fileDuration / 60) + ' 分钟，'
          + '大概率下载到了错误的选集；完成判定按实际文件时长计算，请重新下载这条视频。',
        {{ allowExternal: false, allowVideoActions: true, note: '重新下载会替换当前文件，已填写的作业内容不受影响。' }}
      );
    }}
    video.addEventListener('loadedmetadata', checkDurationMismatch);
    let stallHelpVisible = false;
    // P1-2：直链后台解析中的重试计数（解析失败超过上限才判死刑）与
    // stall 自动重试标记（每个卡顿回合只自动重试一次，恢复后重置）。
    // 注意：这几个声明必须放在 stallHelpVisible 之后——播放链路 JS 用例
    // 只截取从这里到 openExternalButton 之间的脚本跑 vm，beginStallWatch /
    // clearRecoveredStall 引用它们，放在截取区外会报未定义。
    let streamRetryCount = 0;
    const STREAM_RETRY_MAX = 6;
    let streamLoadedHandled = false;
    let autoStallRetried = false;
    // P0-2（2026-11-29 播放卡顿修复）：在线流硬失败（error 事件）的自动重试计数，
    // 每回合最多 3 次，恢复后重置；额度用完才显示帮助，不再让用户手动退出重进。
    let errorRetryCount = 0;
    const ERROR_RETRY_MAX = 3;
    // P1（2026-11-29 播放卡顿修复）：本地缺失横幅。本地无文件但视频已在播
    // （在线流）时显示，引导先下载；还在「先拉取视频」阻塞态（视频隐藏）时
    // 不显示，主提示已够。用 video.hidden 判断，不用 needsDownload 常量
    // （它是渲染时快照，流解析完成后不会变）。
    function updateLocalMissingBanner() {{
      // Node 复现（vm 沙箱）里没有 document：先判 typeof，避免初始化即抛错。
      if (typeof document === 'undefined') return;
      const banner = document.getElementById('localMissingBanner');
      if (!banner) return;
      banner.hidden = !(localFileMissing && !video.hidden);
    }}
    updateLocalMissingBanner();
    // 直链解析完成、视频真正加载出来后：取消隐藏、恢复正常文案。
    function onStreamLoaded() {{
      if (streamLoadedHandled) return;
      if (!streamResolving && streamRetryCount === 0) return;
      streamLoadedHandled = true;
      streamResolving = false;
      hasOnlineStream = true;
      if (video.hidden) video.hidden = false;
      // P1：流解析完成、视频已在播，本地无文件时亮起「先下载」横幅。
      updateLocalMissingBanner();
      const completeButton = document.getElementById('completeOnlineButton');
      if (completeButton) completeButton.hidden = false;
      if (!sent && !completeError) {{
        statusBox.className = '';
        statusBox.textContent = '正在播放在线视频，看到接近结尾后会自动标记完成。';
      }}
      refreshLocalCompleteButton();
    }}
    let retryMetadataHandler = null;
    let retryResumeAt = null;
    let retryGeneration = 0;
    function playbackHasStopped() {{
      return video.paused || video.ended || video.seeking || onlineMode;
    }}
    function beginStallWatch() {{
      if (stallTimer || playbackHasStopped()) return;
      const positionAtStart = Number(video.currentTime) || 0;
      stallTimer = setTimeout(() => {{
        stallTimer = null;
        // A waiting/stalled event alone is not evidence of a frozen picture.
        // Pausing, seeking, or making media progress cancels this incident.
        if (playbackHasStopped()) return;
        if ((Number(video.currentTime) || 0) - positionAtStart > 0.15) return;
        stallCount += 1;
        stallHelpVisible = true;
        showPlaybackHelp(
          '播放停住了',
          stallCount >= 2
            ? '视频时间连续没有前进。请重试本地播放；仍不能恢复时可复制诊断。'
            : '视频时间已停止前进。请点「重试本地播放」从当前位置继续。',
          {{ allowExternal: !onlineMode, note: '卡住期间不累计有效观看时长；恢复后继续累计。系统播放器观看不计入软件记录。' }}
        );
        if (stallCount >= 2) {{
          markDegradedPlayback('当前画面停住，学习计时已暂停；恢复播放后继续累计。');
        }}
        // P1-2：stall 到 3 次自动重试一次（重试前先重解析直链，见 retryVideoPlayback）。
        if (stallCount >= 3 && !autoStallRetried) {{
          autoStallRetried = true;
          statusBox.textContent = '检测到连续卡顿，正在自动重试（重新解析直链）…';
          retryVideoPlayback();
        }}
      }}, 4000);
    }}
    function endStallWatch() {{
      if (stallTimer) {{ clearTimeout(stallTimer); stallTimer = null; }}
    }}
    let lastRecoveryPosition = Number(video.currentTime) || 0;
    function clearRecoveredStall() {{
      const position = Number(video.currentTime) || 0;
      if (!playbackHasStopped() && position - lastRecoveryPosition > 0.15) {{
        endStallWatch();
        // 画面恢复即重置自动重试额度：不能只在 stallHelpVisible 时重置，
        // 自动重试本身会先把 stallHelpVisible 清掉，那样额度永远回不来。
        autoStallRetried = false;
        // P0-2：error 自动重试额度同样在恢复后重置，下一回合重新算 3 次。
        errorRetryCount = 0;
        if (stallHelpVisible) {{
          stallHelpVisible = false;
          stallCount = 0;
          degradedPlayback = false;
          if (!durationMismatchNotified) hidePlaybackHelp();
        }}
      }}
      lastRecoveryPosition = position;
    }}
    ['waiting', 'stalled'].forEach(name => video.addEventListener(name, beginStallWatch));
    ['playing', 'canplay', 'seeked', 'pause', 'seeking', 'ended', 'emptied', 'abort'].forEach(name => video.addEventListener(name, endStallWatch));
    video.addEventListener('timeupdate', clearRecoveredStall);
    video.addEventListener('error', () => {{
      endStallWatch();
      markDegradedPlayback('这个文件播放出错，学习计时已暂停；请重试本地播放。系统播放器观看不计入软件记录。');
    }});
    // 「重试本地播放」的完整逻辑抽成函数：手动点按钮和 stall 自动重试共用。
    // 自动重试前先重解析直链：重新 load 会再请求 /video 代理，代理在 403/410 时
    // 用原始链接重新解析一次（douyin_online.stream_remote_video），所以这里
    // 只需重新 load，解析由代理完成。
    function retryVideoPlayback() {{
      const observedPosition = Number(video.currentTime) || 0;
      // load() 会把 currentTime 重置为 0；连续重试时保留尚未恢复的原位置。
      const resumeAt = observedPosition > 0 ? observedPosition : (retryResumeAt ?? observedPosition);
      retryResumeAt = resumeAt;
      const generation = ++retryGeneration;
      endStallWatch();
      if (retryMetadataHandler) video.removeEventListener('loadedmetadata', retryMetadataHandler);
      hidePlaybackHelp();
      stallHelpVisible = false;
      stallCount = 0;
      retryMetadataHandler = function restoreRetryPosition() {{
        video.removeEventListener('loadedmetadata', restoreRetryPosition);
        if (generation !== retryGeneration) return;
        retryMetadataHandler = null;
        retryResumeAt = null;
        if (Number.isFinite(video.duration) && resumeAt < video.duration - 1) {{
          try {{ video.currentTime = resumeAt; }} catch (error) {{ /* The browser may not be ready to seek yet. */ }}
        }}
        video.play().catch(() => {{
          showPlaybackHelp('点击播放继续', '文件已重新加载。请点击视频下方的播放按钮继续观看。', {{ allowExternal: !onlineMode }});
        }});
      }};
      video.addEventListener('loadedmetadata', retryMetadataHandler);
      try {{
        video.load();
      }} catch (error) {{
        video.removeEventListener('loadedmetadata', retryMetadataHandler);
        retryMetadataHandler = null;
        showPlaybackHelp('重试失败', '播放器无法重新加载这个文件，请复制诊断。', {{ allowExternal: !onlineMode }});
      }}
    }}
    if (retryPlaybackButton) retryPlaybackButton.addEventListener('click', () => {{ retryVideoPlayback(); }});
    if (openExternalButton) openExternalButton.addEventListener('click', async () => {{
      try {{
        const response = await fetch('/api/playback/external', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ item_id: playbackItemId }}),
        }});
        const payload = await response.json();
        if (!payload.ok) throw new Error(payload.error || '无法打开系统播放器');
        if (playbackHelpNote) {{
          playbackHelpNote.hidden = false;
          playbackHelpNote.textContent = (payload.result && payload.result.note) || '已用系统播放器打开。';
        }}
      }} catch (error) {{
        if (playbackHelpNote) {{
          playbackHelpNote.hidden = false;
          playbackHelpNote.textContent = '打开失败：' + error.message;
        }}
      }}
    }});
    if (copyDiagnosticsButton) copyDiagnosticsButton.addEventListener('click', async () => {{
      copyDiagnosticsButton.disabled = true;
      try {{
        const response = await fetch('/api/playback/diagnostics?item_id=' + encodeURIComponent(playbackItemId));
        const payload = await response.json();
        if (!payload.ok) throw new Error(payload.error || '无法读取诊断信息');
        const detail = payload.result || {{}};
        const media = detail.media || {{}};
        const watch = detail.watch || {{}};
        const file = detail.file || {{}};
        const mediaLine = media.error
          ? ('探测失败 - ' + media.error)
          : ('时长 ' + (media.duration || 0) + 's，视频流 ' + (media.has_video ? '有' : '无')
             + '，音轨 ' + (media.has_audio ? ('有（' + (media.audio_codec || '未知') + '）') : '无'));
        const buffered = (video.buffered && video.buffered.length)
          ? (video.buffered.start(0).toFixed(1) + '-' + video.buffered.end(video.buffered.length - 1).toFixed(1))
          : '无';
        const timing = media.av_timing || {{}};
        const quality = (typeof video.getVideoPlaybackQuality === 'function') ? video.getVideoPlaybackQuality() : null;
        const fmt = value => (value === null || value === undefined || value === '') ? '未知' : value;
        const lines = [
          'StudyCheck 播放诊断',
          '时间：' + new Date().toLocaleString(),
          '视频：' + (detail.title || '') + '（#' + (detail.video_number || 0) + '，' + (detail.day_key || '') + '）',
          '文件：' + (file.path || '无'),
          '文件存在：' + (file.exists ? '是' : '否') + '，大小 ' + (file.size_bytes || 0) + ' bytes',
          '媒体：' + mediaLine,
          '时长一致性：文件 ' + fmt(media.duration) + 's / 浏览器 '
            + fmt(Number(video.duration) > 0 ? Number(video.duration).toFixed(1) : '') + 's / 卡内声明 '
            + (declaredDuration > 0 ? declaredDuration + 's' : '未知') + '，偏差 '
            + ((declaredDuration > 0 && Number(video.duration) > 0)
              ? (Math.round(Math.abs(Number(video.duration) - declaredDuration) / declaredDuration * 100) + '%')
              : '无法计算'),
          '音画时间戳：视频起点 ' + fmt(timing.video_start) + 's，音频起点 ' + fmt(timing.audio_start)
            + 's，差 ' + fmt(timing.offset_seconds) + 's（容器时间戳，不等同播放错位）',
          '流时长：视频 ' + fmt(timing.video_stream_duration) + 's，音频 ' + fmt(timing.audio_stream_duration) + 's',
          '观看：有效 ' + Math.round((watch.effective_watch_ratio || 0) * 100) + '%，位置 ' + Math.round((watch.max_position_ratio || 0) * 100) + '%',
          '播放器：readyState=' + video.readyState + '，networkState=' + video.networkState + '，ended=' + video.ended,
          '当前位置：' + (video.currentTime || 0).toFixed(1) + 's，缓冲区间：' + buffered,
          '丢帧：' + (quality ? (quality.droppedVideoFrames + ' / ' + quality.totalVideoFrames) : '浏览器不支持统计'),
          '错误：' + (video.error ? (video.error.code + ' ' + (video.error.message || '')) : '无'),
          '系统：' + ((detail.runtime && detail.runtime.os) || '未知'),
        ];
        const text = lines.join('\\n');
        if (diagnosticsBox) {{ diagnosticsBox.hidden = false; diagnosticsBox.value = text; }}
        try {{
          await navigator.clipboard.writeText(text);
          if (playbackHelpNote) {{
            playbackHelpNote.hidden = false;
            playbackHelpNote.textContent = '诊断信息已复制，可以直接发给老师。';
          }}
        }} catch (error) {{
          if (playbackHelpNote) {{
            playbackHelpNote.hidden = false;
            playbackHelpNote.textContent = '已生成诊断信息，请从下方文本框手动复制。';
          }}
        }}
      }} catch (error) {{
        if (playbackHelpNote) {{
          playbackHelpNote.hidden = false;
          playbackHelpNote.textContent = '读取诊断失败：' + error.message;
        }}
      }} finally {{
        copyDiagnosticsButton.disabled = false;
      }}
    }});
    video.addEventListener('error', () => {{
      // P1-2：直链还在后台解析时，先等解析完成再重试，不直接判死刑。
      if (streamResolving && streamRetryCount < STREAM_RETRY_MAX) {{
        streamRetryCount += 1;
        statusBox.className = '';
        statusBox.textContent = '正在解析在线视频直链，请稍候，解析完成后自动开始播放…';
        setTimeout(() => {{
          try {{ video.load(); }} catch (error) {{ /* 下个 error 事件会继续重试 */ }}
        }}, 3000);
        return;
      }}
      // P0-2（2026-11-29 播放卡顿修复）：在线流硬失败时自动换链重试，替代用户
      // 手动退出重进。retryVideoPlayback 会重新 load，再请求 /video 代理；
      // 服务端播放前先校验 dy_q、过期就重解析，所以每次重试拿到的都是新直链。
      // 每回合最多 3 次，额度用完才显示帮助；纯本地文件失败不自动重试。
      if ((onlineMode || hasOnlineStream || (needsDownload && hasOnlineSource)) && errorRetryCount < ERROR_RETRY_MAX) {{
        errorRetryCount += 1;
        statusBox.className = '';
        statusBox.textContent = '在线视频播放失败，正在自动重试（第 ' + errorRetryCount + ' 次）…';
        setTimeout(() => {{
          try {{ retryVideoPlayback(); }} catch (error) {{ /* 下个 error 事件会继续重试 */ }}
        }}, 2000);
        return;
      }}
      statusBox.className = 'warn';
      // P1-2：走在线直链（或正在解析）的播放失败，不再写「本地视频文件不存在」。
      if (onlineMode || hasOnlineStream || streamResolving || (needsDownload && hasOnlineSource)) {{
        statusBox.textContent = '在线视频源暂时不可用（直链失效/限速），请稍后重试，或重新打开播放页。';
        showPlaybackHelp('在线视频打不开', '直链可能已过期或被限速。可以点「重试本地播放」重新拉取直链；仍然不行请回到软件里重新下载这条视频。', {{ allowExternal: false }});
      }} else {{
        statusBox.textContent = '本地视频文件不存在，可能已被移动或删除。请重新下载该视频后再播放。';
        showPlaybackHelp('视频打不开', '文件可能已被移动、删除或损坏。先点「重试本地播放」；仍然不行请回到软件里重新下载这条视频。', {{ allowExternal: true, note: '系统播放器打开只看画面，这段时长不会计入软件内的观看记录。' }});
      }}
    }});
    video.addEventListener('loadedmetadata', () => {{
      if (initialLastPositionSeconds > 0 && Number.isFinite(video.duration) && initialLastPositionSeconds < video.duration - 3) {{
        try {{
          video.currentTime = initialLastPositionSeconds;
        }} catch (error) {{
          // Some browsers block seeking before enough metadata is buffered.
        }}
      }}
      if (initialCompleted && !windowReopenable) {{
        statusBox.className = 'ok';
        statusBox.textContent = '这个视频之前已经完成，本页会继续显示已保存的观看记录。';
      }}
    }});
    video.addEventListener('play', () => {{ settleWatchCredit(); sendEvidence('play'); }});
    video.addEventListener('pause', () => {{ updateWatchProgress({{ forceActive: true }}); sendEvidence('pause'); }});
    video.addEventListener('seeking', () => {{ updateWatchProgress(); sendEvidence('seek'); }});
    video.addEventListener('timeupdate', () => {{
      const state = updateWatchProgress();
      maybeReportProgress(state.now);
    }});
    video.addEventListener('ended', () => {{
      tick();
    }});
    window.addEventListener('beforeunload', () => {{
      if (draftTimer) {{
        clearTimeout(draftTimer);
        draftTimer = null;
      }}
      if (draftDirty) {{
        saveDraft();
      }}
      if (onlineMode) {{
        sendEvidence('close', true);
        return;
      }}
      const state = updateWatchProgress({{ skipComplete: true }});
      if (!sent && completionReady(state)) {{
        markComplete('close', true);
      }}
      sendEvidence('close', true);
    }});
    restoreDraft();
    refreshLearningSession();
    if (learningSessionExpiresAt && Number(learningSessionExpiresAt) <= Date.now() / 1000) pollResubmit();
    setInterval(refreshLearningSession, 1000);
    setInterval(tick, 1000);
    // P0-2：本地模式「完成观看」手动重试：自动标记失败后可立即再试，不用等 15 秒退避。
    // 注意：不要把这段放进 stall 截取区（let stallHelpVisible 到 openExternalButton 之间），
    // 播放链路 JS 用例只截取那段跑 vm，这里的 completeWatchButton 在那段里未定义。
    if (completeWatchButton && !onlineMode) {{
      completeWatchButton.addEventListener('click', () => {{
        if (sent) {{
          statusBox.className = 'ok';
          statusBox.textContent = '已完成，请回到软件查看进度。';
          return;
        }}
        completeRetryAt = 0;
        markComplete('manual');
      }});
    }}
    // P0-2 本地模式独立心跳：每 5 秒发一次纯心跳（heartbeat_only，不落盘），
    // 只保服务端会话不丢（服务端 15 秒无心跳就丢会话）；进度落盘仍走
    // maybeReportProgress 的 30 秒节流，不受这条心跳影响。
    // 在线模式已有自己的 5 秒 sendProgressWithTimer，不重复发。
    // 暂停/播完时发 pause 事件：保活但不累计有效时长。
    if (!onlineMode) {{
      setInterval(() => {{
        if (sent) return;
        sendEvidence(video.paused || video.ended ? 'pause' : 'progress', false, {{ heartbeat_only: true }});
      }}, 5000);
    }}
    if (onlineMode) {{
      // 抖音在线模式：优先尝试内嵌官方页；失败则引导新标签打开。
      // 播放/观看发生在抖音官方页，本页只负责服务端权威计时回显与完成。
      video.hidden = true;
      const onlinePanel = document.getElementById('onlinePanel');
      const officialFrame = document.getElementById('officialFrame');
      const openOfficialButton = document.getElementById('openOfficialButton');
      const completeOnlineButton = document.getElementById('completeOnlineButton');
      const onlineLead = document.getElementById('onlineLead');
      const onlineTimer = document.getElementById('onlineTimer');
      const onlineBrand = document.getElementById('onlineBrand');
      if (onlinePanel) {{
        onlinePanel.hidden = false;
      }}
      let officialOpened = false;      // 用户是否已开始观看（内嵌成功或点了新标签打开）
      let iframeLoaded = false;       // 内嵌是否真正加载成功
      let embedFailed = false;        // 内嵌失败（超时/拒绝）
      let lastServerTimer = null;     // 服务端权威计时器最近一次回显
      let serverEligible = false;     // 服务端计时是否已达标
      let onlineHeartbeatTimer = null;
      // 写入共享状态，供 tick / beforeunload 使用
      onlineShared.opened = false;
      onlineShared.refresh = function () {{ refreshOnlineStatus(); }};

      function refreshOnlineStatus() {{
        if (!lastServerTimer) {{
          return;
        }}
        const effective = Number(lastServerTimer.effective_seconds || 0);
        const required = Number(lastServerTimer.required_seconds || 0);
        serverEligible = Boolean(lastServerTimer.eligible);
        const ratio = required > 0 ? Math.min(1, effective / required) : 0;
        setWatchMeterPercent(ratio * 100);
        if (watchPercent) {{
          watchPercent.innerHTML = `<strong>有效观看：${{Math.floor(ratio * 100)}}%</strong>（服务端累计 ${{Math.floor(effective)}}/${{Math.floor(required)}} 秒）`;
        }}
        if (completeOnlineButton) {{
          if (serverEligible && officialOpened && !sent) {{
            completeOnlineButton.disabled = false;
            completeOnlineButton.classList.add('ready');
          }} else {{
            completeOnlineButton.disabled = true;
            completeOnlineButton.classList.remove('ready');
          }}
        }}
        if (onlineTimer) {{
          onlineTimer.hidden = false;
          onlineTimer.textContent = serverEligible
            ? '服务端计时已达标，正在自动开放作业提交权限。'
            : `服务端累计有效观看 ${{Math.floor(effective)}}/${{Math.floor(required)}} 秒，继续观看即可达标。`;
        }}
        // 抖音官方页无法读取媒体 ended 事件。服务端权威计时达标即是
        // 低监管模式的完成凭据，必须自动落盘，否则主程序永远仍视为未完成。
        if (serverEligible && officialOpened && !sent) {{
          markComplete('official_page_server_eligible');
        }}
      }}

      function startOnlineTiming() {{
        if (sent) {{
          return;
        }}
        if (!officialOpened) {{
          officialOpened = true;
          onlineShared.opened = true;
          if (onlineBrand) {{
            onlineBrand.hidden = true;
          }}
          if (onlineLead) {{
            onlineLead.textContent = '已打开官方页面。请保持本页和官方页面都不要关闭；本页会显示服务端计时状态。';
          }}
          statusBox.className = '';
          statusBox.textContent = '已开始官方页计时；由于跨域限制，本次为降级监控。';
          sendEvidence('play');
          sendProgressWithTimer();
        }}
      }}

      async function sendProgressWithTimer() {{
        try {{
          const response = await fetch('{progress_url}', {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify(evidencePayload('progress')),
            keepalive: true
          }});
          const data = await response.json().catch(() => null);
          if (data && data.authoritative_timer && typeof data.authoritative_timer === 'object') {{
            lastServerTimer = data.authoritative_timer;
            refreshOnlineStatus();
          }}
        }} catch (error) {{
          // 网络异常时静默，等待下个心跳
        }}
      }}

      // 官方页禁止跨域嵌套时会产生空白或半加载界面，因此降级路线不再自动塞入 iframe。
      // 用户明确点击后才打开新标签；可解析的抖音任务不会进入这里，而是使用本地流式播放器。
      if (officialFrame) {{
        officialFrame.hidden = true;
        officialFrame.removeAttribute('src');
      }}
      if (onlineLead) {{
        onlineLead.textContent = '当前链接需要在抖音官方页面播放。点击下方整块按钮即可打开；返回本页后会继续显示学习计时。';
      }}
      if (openOfficialButton) {{
        openOfficialButton.addEventListener('click', () => {{
          if (!onlineUrl) {{
            statusBox.className = 'warn';
            statusBox.textContent = '缺少官方页面地址，请回到软件重新打开该视频。';
            return;
          }}
          window.open(onlineUrl, '_blank', 'noopener');
          startOnlineTiming();
        }});
      }}
      if (completeOnlineButton) {{
        completeOnlineButton.addEventListener('click', () => {{
          if (!officialOpened) {{
            statusBox.textContent = '请先打开官方页面（等待内嵌加载或点击「在新标签打开」）后再完成。';
            return;
          }}
          if (sent) {{
            statusBox.className = 'ok';
            statusBox.textContent = '已完成，请回到软件查看进度。';
            return;
          }}
          if (!serverEligible) {{
            statusBox.className = 'warn';
            statusBox.textContent = '服务端学习计时尚未达标，请继续观看官方页面，达标后「完成观看」会自动亮起。';
            return;
          }}
          markComplete('official_page_confirm');
        }});
      }}
      // 在线模式下每 5 秒向服务端回报心跳，回显权威计时
      onlineHeartbeatTimer = setInterval(() => {{
        if (!sent) {{
          sendProgressWithTimer();
        }}
      }}, 5000);
    }}
  </script>
</body>
</html>"""





