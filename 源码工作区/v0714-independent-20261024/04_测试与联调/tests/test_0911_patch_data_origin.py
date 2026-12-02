from pathlib import Path

from tests._layout import client_root
import sys

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from storage import path_context  # noqa: E402


def test_hot_update_uses_registered_custom_install_when_default_has_no_student_data(tmp_path: Path) -> None:
    base = tmp_path / "default"
    old = tmp_path / "custom"
    (old / "system").mkdir(parents=True)
    (old / "system" / "StudyCheck.exe").write_bytes(b"old")
    (old / "user_data" / "data").mkdir(parents=True)
    (old / "user_data" / "data" / "homework.db").write_bytes(b"unfinished homework")
    (base / "user_data" / "runtime").mkdir(parents=True)
    assert path_context._hot_user_data_dir(base, old) == old / "user_data"


def test_hot_update_does_not_replace_an_existing_default_profile(tmp_path: Path) -> None:
    base = tmp_path / "default"
    old = tmp_path / "custom"
    (base / "user_data" / "data").mkdir(parents=True)
    (base / "user_data" / "data" / "homework.db").write_bytes(b"real default profile")
    (old / "system").mkdir(parents=True)
    (old / "system" / "StudyCheck.exe").write_bytes(b"old")
    (old / "user_data" / "data").mkdir(parents=True)
    (old / "user_data" / "data" / "homework.db").write_bytes(b"other profile")
    assert path_context._hot_user_data_dir(base, old) == base / "user_data"
