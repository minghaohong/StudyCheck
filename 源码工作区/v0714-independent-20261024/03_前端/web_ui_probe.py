from __future__ import annotations

import os
from pathlib import Path
import subprocess
import webbrowser


ASSET_DIR = Path(__file__).resolve().parent / "web_ui_probe"


def _edge_path() -> Path | None:
    candidates = (
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe",
    )
    return next((path for path in candidates if path.is_file()), None)


def main() -> None:
    if not ASSET_DIR.is_dir():
        raise SystemExit(f"界面资源缺失：{ASSET_DIR}")
    url = (ASSET_DIR / "index.html").as_uri()
    edge = _edge_path()
    if edge:
        subprocess.Popen([str(edge), f"--app={url}", "--start-maximized"])
    else:
        webbrowser.open(url)


if __name__ == "__main__":
    main()
