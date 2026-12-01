"""SC-12 #4 before/after benchmark: startup overhead of setup_logging().

Method (the before/after comparison the verify card asks for):
- "without": fresh subprocess imports app_logging + the startup modules
  main() imports, runs the startup prefix, never calls setup_logging().
- "with": same subprocess, but calls app_logging.setup_logging() first,
  exactly as desktop_app.main() / web_desktop_app.main() do.
- Each mode runs 5 times in a fresh process; take the median.
- delta = median(with) - median(without). Must be < 0.100 s (100 ms).
- Logs go to a temp dir so the real studycheck.log is untouched.
- Run with cwd = 03_ (so `import app_logging` / `storage` resolve).

The delta IS the startup increase caused by wiring logging in, because
setup_logging() is a pure additive step at the top of main(): it does not
slow down anything else. Fresh subprocesses avoid import caching and the
idempotency shortcut (setup_logging is idempotent).
"""
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ITERATIONS = 5
LIMIT_SECONDS = 0.100

SNIPPET = r"""
import sys, time
t0 = time.perf_counter()
import app_logging
from storage import path_context, startup_storage_check
try:
    startup_storage_check.ensure_startup_storage_ready()
except Exception:
    pass
t1 = time.perf_counter()
print(f"prefix_seconds={t1 - t0:.6f}")
print(f"setup_seconds={app_logging.last_setup_seconds():.6f}")
"""

WITH_SNIPPET = r"""
import sys, time, os
t0 = time.perf_counter()
import app_logging
app_logging.setup_logging(log_dir=os.environ["SC12_BENCH_LOG_DIR"], force=True)
from storage import path_context, startup_storage_check
try:
    startup_storage_check.ensure_startup_storage_ready()
except Exception:
    pass
t1 = time.perf_counter()
print(f"prefix_seconds={t1 - t0:.6f}")
print(f"setup_seconds={app_logging.last_setup_seconds():.6f}")
"""


def run_once(snippet: str, log_dir: Path, cwd: str) -> dict:
    env = dict(os.environ)
    env["SC12_BENCH_LOG_DIR"] = str(log_dir)
    env["STUDYCHECK_LOG_DIR"] = str(log_dir)
    proc = subprocess.run(
        [sys.executable, "-c", snippet],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"benchmark subprocess failed rc={proc.returncode}\n{proc.stdout}\n{proc.stderr}"
        )
    out = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            out[key.strip()] = float(val)
    return out


def main() -> int:
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory(prefix="sc12-bench-") as tmp:
        log_dir = Path(tmp) / "logs"
        log_dir.mkdir()
        without, with_, setup_times = [], [], []
        for i in range(ITERATIONS):
            r = run_once(SNIPPET, log_dir, cwd)
            without.append(r["prefix_seconds"])
            print(f"without[{i}] prefix_seconds={r['prefix_seconds']:.6f}")
        for i in range(ITERATIONS):
            r = run_once(WITH_SNIPPET, log_dir, cwd)
            with_.append(r["prefix_seconds"])
            setup_times.append(r["setup_seconds"])
            print(
                f"with[{i}]    prefix_seconds={r['prefix_seconds']:.6f} "
                f"setup_seconds={r['setup_seconds']:.6f}"
            )
        med_without = statistics.median(without)
        med_with = statistics.median(with_)
        med_setup = statistics.median(setup_times)
        delta = med_with - med_without
        print(f"median without: {med_without:.6f}s")
        print(f"median with:    {med_with:.6f}s")
        print(f"median setup_logging() alone: {med_setup:.6f}s")
        print(f"delta (startup increase): {delta:.6f}s")
        print(f"limit: {LIMIT_SECONDS:.3f}s -> {'PASS' if delta < LIMIT_SECONDS else 'FAIL'}")
        return 0 if delta < LIMIT_SECONDS else 1


if __name__ == "__main__":
    sys.exit(main())
