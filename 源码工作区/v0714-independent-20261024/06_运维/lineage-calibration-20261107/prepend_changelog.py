from pathlib import Path
import sys

log_path, entry_path = map(Path, sys.argv[1:3])
text = log_path.read_text(encoding="utf-8")
entry = entry_path.read_text(encoding="utf-8").strip()
if entry in text:
    raise SystemExit("entry already present")
marker = "## 当前状态快照"
if marker not in text:
    raise SystemExit("current snapshot marker missing")
updated = text.replace(marker, f"## 2026-11-07\n\n{entry}\n\n---\n\n{marker}", 1)
temporary = log_path.with_suffix(".md.tmp")
temporary.write_text(updated, encoding="utf-8")
temporary.replace(log_path)
print("changelog updated")
