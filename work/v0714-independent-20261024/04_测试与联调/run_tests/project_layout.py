"""Component paths shared by integration runners."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _first(*items: Path) -> Path:
    for item in items:
        if item.exists():
            return item.resolve()
    raise FileNotFoundError("找不到项目组件：" + ", ".join(map(str, items)))


CLIENT_ROOT = _first(ROOT / "source" / "debug", ROOT.parent / "03_前端")
BACKEND_ROOT = _first(ROOT / "source" / "cloud_services", ROOT.parent / "02_后端")
