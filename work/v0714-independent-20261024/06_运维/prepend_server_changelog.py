"""Insert a verified changelog entry below the current date heading."""

from pathlib import Path
import os
import sys


if len(sys.argv) != 3:
    raise SystemExit("usage: prepend_server_changelog.py CHANGELOG ENTRY_FILE")
path = Path(sys.argv[1])
entry = Path(sys.argv[2]).read_text(encoding="utf-8").strip() + "\n\n"
text = path.read_text(encoding="utf-8")
title = entry.splitlines()[0]
if title in text:
    print("entry already present")
    raise SystemExit(0)
anchor = "## 2026-11-06\n\n"
if anchor not in text:
    raise SystemExit("date heading not found")
updated = text.replace(anchor, anchor + entry, 1)
temp = path.with_suffix(".md.tmp-codex")
temp.write_text(updated, encoding="utf-8")
os.chmod(temp, path.stat().st_mode)
os.replace(temp, path)
print("entry inserted")
