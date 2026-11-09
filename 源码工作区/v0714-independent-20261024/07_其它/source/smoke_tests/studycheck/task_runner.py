from __future__ import annotations

import threading
import tkinter as tk

from desktop.task_runner import TkTaskRunner


class DummyRoot:
    def __init__(self) -> None:
        self.after_calls: list[tuple[int, object]] = []

    def after(self, delay_ms: int, callback) -> None:  # type: ignore[no-untyped-def]
        self.after_calls.append((delay_ms, callback))


class DummyVar:
    def __init__(self) -> None:
        self.value = None

    def set(self, value) -> None:  # type: ignore[no-untyped-def]
        self.value = value


def main() -> int:
    errors: list[str] = []
    root = DummyRoot()
    runner = TkTaskRunner(root, on_error=lambda exc: errors.append(str(exc)))  # type: ignore[arg-type]
    events: list[str] = []

    def background_enqueue() -> None:
        runner.call_soon(events.append, "from-thread")

    thread = threading.Thread(target=background_enqueue)
    thread.start()
    thread.join(timeout=5)
    runner.drain()
    assert events == ["from-thread"], events

    runner.call_soon(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    runner.call_soon(events.append, "after-error")
    runner.drain()
    assert errors == ["boom"], errors
    assert events[-1] == "after-error", events

    variable = DummyVar()
    runner.set_var(variable, "main")
    assert variable.value == "main", variable.value

    target = type("Target", (), {})()
    runner.set_attr(target, "ready", True)
    assert target.ready is True

    def background_setters() -> None:
        runner.set_var(variable, "thread")
        runner.set_attr(target, "ready", False)

    thread = threading.Thread(target=background_setters)
    thread.start()
    thread.join(timeout=5)
    assert variable.value == "main"
    assert target.ready is True
    runner.drain()
    assert variable.value == "thread", variable.value
    assert target.ready is False

    print("task_runner_smoke ok")
    return 0


def test_task_runner() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
