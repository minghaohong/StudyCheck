import argparse
import json
import sys
import time
from pathlib import Path


def emit(payload, code=0):
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    raise SystemExit(code)


def load_framework():
    try:
        import win32gui
        import win32process
        from pywinauto import Desktop
        from pyweixin import Contacts, FriendSettings, Messages, Navigator, Tools
        from pyweixin.Uielements import Lists, Texts
    except Exception as exc:
        emit({"success": False, "code": "DEPENDENCY_ERROR", "error": repr(exc)}, 2)
    return {
        "win32gui": win32gui,
        "win32process": win32process,
        "Desktop": Desktop,
        "Contacts": Contacts,
        "FriendSettings": FriendSettings,
        "Messages": Messages,
        "Navigator": Navigator,
        "Tools": Tools,
        "Lists": Lists,
        "Texts": Texts,
    }


def status(fw):
    win32gui = fw["win32gui"]
    hwnd = win32gui.FindWindow("Qt51514QWindowIcon", "微信")
    if not hwnd:
        hwnd = win32gui.FindWindow("Qt51514QWindowIcon", "Weixin")
    if not hwnd:
        emit({"success": False, "code": "WECHAT_NOT_FOUND"}, 1)
    desktop = fw["Desktop"](backend="uia")
    window = desktop.window(handle=hwnd)
    _, pid = fw["win32process"].GetWindowThreadProcessId(hwnd)
    emit(
        {
            "success": True,
            "hwnd": hwnd,
            "pid": pid,
            "title": window.window_text(),
            "class_name": window.class_name(),
            "materialized": window.class_name() == "mmui::MainWindow",
        }
    )


def recent(fw, period):
    sessions = fw["Messages"].dump_recent_sessions(
        recent=period, chat_only=True, is_maximize=False, close_weixin=False
    )
    emit(
        {
            "success": True,
            "period": period,
            "count": len(sessions or []),
            "sessions": [
                {"name": str(x[0]), "time": str(x[1]), "last_message": str(x[2])}
                for x in (sessions or [])
            ],
        }
    )


def rect_dict(control):
    rect = control.rectangle()
    return {"left": rect.left, "top": rect.top, "right": rect.right, "bottom": rect.bottom}


def read_visible(fw, target, pages, expand_relay, output):
    window = fw["Navigator"].open_dialog_window(
        target, select=False, is_maximize=False, search_pages=0
    )
    expected = dict(fw["Texts"].CurrentChatNameText)
    expected["title"] = target
    if not window.child_window(**expected).exists(timeout=4):
        emit({"success": False, "code": "TARGET_MISMATCH", "target": target}, 3)

    chat_list = window.child_window(**fw["Lists"].FriendChatList)
    if not chat_list.exists(timeout=3):
        emit({"success": False, "code": "CHAT_LIST_NOT_FOUND", "target": target}, 3)

    if expand_relay:
        for item in chat_list.children(control_type="ListItem"):
            value = item.window_text()
            if "#接龙" in value and "展开" in value:
                item.click_input()
                time.sleep(0.6)

    seen = set()
    items = []
    for page in range(pages + 1):
        for item in chat_list.children(control_type="ListItem"):
            text = item.window_text().strip()
            if not text:
                continue
            key = (text, item.class_name())
            if key in seen:
                continue
            seen.add(key)
            items.append(
                {
                    "page": page,
                    "text": text,
                    "class": item.class_name(),
                    "rect": rect_dict(item),
                }
            )
        if page < pages:
            chat_list.click_input()
            chat_list.wheel_mouse_input(wheel_dist=8)
            time.sleep(0.8)

    payload = {
        "success": True,
        "target": target,
        "scope": "visible-ui-only",
        "count": len(items),
        "items": items,
    }
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        payload["saved_to"] = str(path.resolve())
    emit(payload)


def contacts(fw):
    data = fw["Contacts"].get_friends_info(
        is_maximize=False, close_weixin=False
    )
    emit({"success": True, "count": len(data or []), "contacts": data or []})


def send(fw, target, text):
    if not target.strip() or not text.strip():
        emit({"success": False, "code": "INVALID_ARGUMENT"}, 2)
    fw["Messages"].send_messages_to_friend(
        friend=target,
        messages=[text],
        is_maximize=False,
        close_weixin=False,
    )
    emit({"success": True, "code": "OK", "target": target, "sent": 1})


def remark(fw, target, new, apply):
    preview = {"success": True, "mode": "dry-run", "target": target, "new": new}
    if not apply:
        emit(preview)
    fw["FriendSettings"].change_remark(
        target, new, search_pages=0, is_maximize=False, close_weixin=False
    )
    try:
        profile = fw["Contacts"].get_friend_profile(
            new, search_pages=0, is_maximize=False, close_weixin=False
        )
    except Exception as exc:
        emit(
            {
                "success": False,
                "code": "WRITE_NOT_VERIFIED",
                "target": target,
                "new": new,
                "error": repr(exc),
            },
            4,
        )
    serialized = json.dumps(profile, ensure_ascii=False)
    if new not in serialized:
        emit(
            {
                "success": False,
                "code": "WRITE_NOT_VERIFIED",
                "target": target,
                "new": new,
                "profile": profile,
            },
            4,
        )
    emit({"success": True, "code": "OK", "target": target, "new": new, "profile": profile})


def build_parser():
    parser = argparse.ArgumentParser(description="StudyCheck WeChat operations")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    p_recent = sub.add_parser("recent")
    p_recent.add_argument("--period", choices=["Today", "Yesterday", "Week", "Month", "Year"], default="Week")
    p_read = sub.add_parser("read-visible")
    p_read.add_argument("--target", required=True)
    p_read.add_argument("--pages", type=int, default=6)
    p_read.add_argument("--expand-relay", action="store_true")
    p_read.add_argument("--output")
    sub.add_parser("contacts")
    p_send = sub.add_parser("send")
    p_send.add_argument("--target", required=True)
    p_send.add_argument("--text", required=True)
    p_remark = sub.add_parser("remark")
    p_remark.add_argument("--target", required=True)
    p_remark.add_argument("--new", required=True)
    p_remark.add_argument("--apply", action="store_true")
    return parser


def main():
    args = build_parser().parse_args()
    fw = load_framework()
    if args.command == "status":
        status(fw)
    if args.command == "recent":
        recent(fw, args.period)
    if args.command == "read-visible":
        read_visible(fw, args.target, args.pages, args.expand_relay, args.output)
    if args.command == "contacts":
        contacts(fw)
    if args.command == "send":
        send(fw, args.target, args.text)
    if args.command == "remark":
        remark(fw, args.target, args.new, args.apply)


if __name__ == "__main__":
    main()

