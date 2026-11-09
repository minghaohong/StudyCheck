"""Resolve StudyCheck components in integrated and classified handoff layouts."""

from pathlib import Path


TEST_ROOT = Path(__file__).resolve().parents[1]


def _first(*candidates: Path) -> Path:
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    raise FileNotFoundError("找不到项目组件：" + ", ".join(map(str, candidates)))


def client_root() -> Path:
    return _first(TEST_ROOT / "source" / "debug", TEST_ROOT.parent / "03_前端")


def backend_root() -> Path:
    return _first(TEST_ROOT / "source" / "cloud_services", TEST_ROOT.parent / "02_后端")
