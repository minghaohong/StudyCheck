"""Idempotently add the runtime homework baseline setting to a staged release."""

from pathlib import Path
import sys


if len(sys.argv) != 2:
    raise SystemExit("usage: patch_homework_baseline_settings.py SETTINGS_PY")

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
if "PERSONAL_HOMEWORK_BASELINE_PATH" in text:
    print("already present")
    raise SystemExit(0)
needle = (
    'PERSONAL_LINEAGE_SCHEDULE_PATH = Path(os.getenv("PERSONAL_LINEAGE_SCHEDULE_PATH", '
    'REVIEW_DATABASE_PATH.parent / "personal_episode_schedule.sqlite3"))\n'
)
replacement = needle + (
    'PERSONAL_HOMEWORK_BASELINE_PATH = Path(os.getenv("PERSONAL_HOMEWORK_BASELINE_PATH", '
    'REVIEW_DATABASE_PATH.parent / "personal_homework_baseline.json"))\n'
)
if needle not in text:
    raise SystemExit("expected settings marker not found")
path.write_text(text.replace(needle, replacement, 1), encoding="utf-8")
print("patched")
