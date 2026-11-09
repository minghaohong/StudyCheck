from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from services import codex_service
from services import codex_cli_runtime
from services.codex_cli_runtime import CodexProcessCancelled
from workflows import task_config_generate


def _smoke_task_config_output_recovery(root: Path) -> None:
    output_file = root / "task-config-output.json"
    task_config = {
        "course_title": "Smoke",
        "homework_fields": [
            {"key": "question_1", "label": "question", "source_text": "question"},
        ],
    }
    raw = json.dumps({"task_config_json": json.dumps(task_config)}, ensure_ascii=False)
    output_file.write_text(raw, encoding="utf-8")

    recovered = task_config_generate._recover_completed_task_config_output(
        output_file,
        ["codex", "exec"],
        subprocess.TimeoutExpired(["codex", "exec"], timeout=300),
    )
    assert recovered is not None
    completed, recovered_raw, recovered_output, recovered_command = recovered
    assert completed.returncode == 0
    assert recovered_raw == raw
    assert recovered_output == output_file
    assert recovered_command == ["codex", "exec"]
    assert output_file.with_suffix(".debug.txt").exists()

    cancelled_output = root / "cancelled-task-config-output.json"
    cancelled_output.write_text(raw, encoding="utf-8")
    assert (
        task_config_generate._recover_completed_task_config_output(
            cancelled_output,
            ["codex", "exec"],
            CodexProcessCancelled("cancelled"),
        )
        is None
    )

    invalid_output = root / "invalid-task-config-output.json"
    invalid_output.write_text("not-json", encoding="utf-8")
    assert (
        task_config_generate._recover_completed_task_config_output(
            invalid_output,
            ["codex", "exec"],
            RuntimeError("cleanup failed"),
        )
        is None
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)

        _smoke_task_config_output_recovery(root)

        completed = codex_service.run_codex_process(
            [sys.executable, "-c", "print('runtime-ok')"],
            cwd=root,
            timeout=10,
        )
        assert completed.returncode == 0
        assert "runtime-ok" in completed.stdout

        try:
            codex_service.run_codex_process(
                [sys.executable, "-c", "import time; time.sleep(2)"],
                cwd=root,
                timeout=1,
            )
        except subprocess.TimeoutExpired as exc:
            assert exc.timeout == 1
        else:
            raise AssertionError("timeout path should raise subprocess.TimeoutExpired")

    print(json.dumps({"ok": True, "runtime": "codex_cli_runtime"}, ensure_ascii=False))
    return 0


def test_codex_runtime_without_real_ai(isolated_runtime: Path) -> None:
    assert isolated_runtime.is_dir()
    assert main() == 0


def test_find_codex_skips_broken_shim_and_uses_working_native_binary(tmp_path, monkeypatch) -> None:
    broken = tmp_path / "codex.cmd"
    native = tmp_path / "codex.exe"
    broken.write_text("broken", encoding="utf-8")
    native.write_bytes(b"native")
    monkeypatch.setattr(codex_cli_runtime, "codex_candidate_paths", lambda: [broken, native])
    monkeypatch.setattr(codex_cli_runtime, "_codex_candidate_works", lambda path: path == native)

    assert codex_cli_runtime.find_codex_command() == [str(native)]


if __name__ == "__main__":
    raise SystemExit(main())
