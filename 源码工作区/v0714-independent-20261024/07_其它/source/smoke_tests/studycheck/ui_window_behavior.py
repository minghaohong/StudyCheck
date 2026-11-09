from __future__ import annotations

from types import SimpleNamespace

import pytest

from desktop_app import HomeworkDesktopApp


class _Canvas:
    def __init__(self) -> None:
        self.calls: list[tuple[int, str]] = []

    def yview_scroll(self, units: int, mode: str) -> None:
        self.calls.append((units, mode))

    def bbox(self, _tag: str):
        return (0, 0, 1000, 2000)

    def yview(self):
        return (0.2, 0.6)

    def yview_moveto(self, fraction: float) -> None:
        self.calls.append((fraction, "moveto"))


class _WheelApp:
    _widget_is_or_child = staticmethod(lambda _widget, _parent: False)

    def __init__(self) -> None:
        self.learning_tree = object()
        self.log = None
        self.body_canvas = _Canvas()
        self._body_scroll_pixels = 0.0
        self._body_scroll_after_id = None
        self.scheduled = []

    def winfo_containing(self, _x: int, _y: int) -> object:
        return object()

    def after(self, delay: int, callback):
        self.scheduled.append((delay, callback))
        return "after-1"

    def _flush_body_scroll(self) -> None:
        HomeworkDesktopApp._flush_body_scroll(self)

def test_small_touchpad_delta_is_coalesced_for_smooth_scroll() -> None:
    app = _WheelApp()
    event = SimpleNamespace(widget=object(), x_root=10, y_root=10, delta=-1, num=None)

    assert HomeworkDesktopApp._on_mousewheel(app, event) == "break"
    assert app._body_scroll_pixels == 1.8
    assert len(app.scheduled) == 1
    app.scheduled[0][1]()
    assert app.body_canvas.calls[0][0] == pytest.approx(0.2009)
    assert app.body_canvas.calls[0][1] == "moveto"


def test_mouse_wheel_delta_is_bounded() -> None:
    app = _WheelApp()
    event = SimpleNamespace(widget=object(), x_root=10, y_root=10, delta=-1200, num=None)

    assert HomeworkDesktopApp._on_mousewheel(app, event) == "break"
    assert app._body_scroll_pixels == 360.0


class _TextVar:
    def __init__(self) -> None:
        self.value = ""

    def set(self, value: str) -> None:
        self.value = value


class _FullscreenApp:
    def __init__(self) -> None:
        self._fullscreen = False
        self._windowed_geometry = ""
        self.fullscreen_button_text = _TextVar()
        self.geometry_value = "1220x820+10+10"
        self.attribute_calls: list[tuple[str, bool]] = []

    def geometry(self, value: str | None = None) -> str:
        if value is not None:
            self.geometry_value = value
        return self.geometry_value

    def attributes(self, name: str, value: bool) -> None:
        self.attribute_calls.append((name, value))

    def exit_fullscreen(self, event=None):
        return HomeworkDesktopApp.exit_fullscreen(self, event)


def test_fullscreen_toggle_restores_previous_geometry() -> None:
    app = _FullscreenApp()

    assert HomeworkDesktopApp.toggle_fullscreen(app) == "break"
    assert app._fullscreen is True
    assert app.fullscreen_button_text.value == "退出全屏"
    assert app.attribute_calls[-1] == ("-fullscreen", True)

    assert HomeworkDesktopApp.toggle_fullscreen(app) == "break"
    assert app._fullscreen is False
    assert app.fullscreen_button_text.value == "全屏"
    assert app.attribute_calls[-1] == ("-fullscreen", False)
    assert app.geometry_value == "1220x820+10+10"
