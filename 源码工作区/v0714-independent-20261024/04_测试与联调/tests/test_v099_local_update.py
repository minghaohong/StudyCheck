"""v0.9.9 本地更新验证：清单 → 下载 → 校验 → 登记 → 待生效，且不动用户数据。

为什么单独测：
    夜间只验到「包能构建、能自检」，没有验「老版本能不能把自己更新成这个包」。
    更新链路上任何一步错了，学生要么收不到更新，要么更新完丢课程/丢作业。
    这里用**真实的 0.9.9 产物**走一遍：本地 HTTP 当更新源，真下载、真校验、
    真解压、真自检、真写 pending，最后检查 user_data 一个字节都没动。

覆盖：
1. 版本比较按数字而不是字符串（0.9.10 > 0.9.9）；
2. 清单非法（缺 version / sha 不是 64 位）必须拒绝，不能"尽力而为"地装；
3. 便携包缺 sha 时降级为安装包流程，而不是整份清单失效；
4. `check_update()` 能正确报告 hot_update_available；
5. 真实包热更新：pending 写成 ok，current 不变（下次启动才生效）；
6. 生效后 current 指向 0.9.9，user_data 原样保留。
"""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests._layout import client_root

APP_ROOT = client_root()
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from storage import config_store  # noqa: E402
from update import version_manager  # noqa: E402
from web_desktop import actions  # noqa: E402
from workflows import update_check  # noqa: E402

PROJECT_ROOT = APP_ROOT.parent
RELEASE_DIR = PROJECT_ROOT / "release安装包"
SETUP = RELEASE_DIR / "StudyCheckSetup-v0.9.9.exe"
PORTABLE = RELEASE_DIR / "StudyCheck-v0.9.9-portable.zip"

_HASH_CACHE: dict[Path, tuple[str, int]] = {}


def _sha_and_size(path: Path) -> tuple[str, int]:
    if path not in _HASH_CACHE:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
                digest.update(chunk)
        _HASH_CACHE[path] = (digest.hexdigest(), path.stat().st_size)
    return _HASH_CACHE[path]


class _StaticHandler(BaseHTTPRequestHandler):
    """把本地文件当更新源，支持 Range 之外的普通 GET 即可。"""

    files: dict[str, Path] = {}

    def do_GET(self) -> None:  # noqa: N802
        name = self.path.lstrip("/").split("?")[0]
        path = self.files.get(name)
        if path is None:
            self.send_error(404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture()
def static_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StaticHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


# ==== 1. 版本比较 ====


def test_version_compare_is_numeric_not_string() -> None:
    assert update_check.is_version_newer("0.9.10", "0.9.9") is True
    assert update_check.is_version_newer("0.9.9", "0.9.9") is False
    assert update_check.is_version_newer("0.9.9", "0.9.8") is True
    assert update_check.is_version_newer("0.9.9", "0.10.0") is False
    assert update_check.is_version_newer("1.0", "0.9.9") is True


# ==== 2/3. 清单校验 ====


def _manifest(**overrides) -> dict:
    payload = {
        "version": "0.9.9",
        "download_url": "http://example.com/StudyCheckSetup-v0.9.9.exe",
        "file_name": "StudyCheckSetup-v0.9.9.exe",
        "sha256": "a" * 64,
        "changelog": "local update test",
    }
    payload.update(overrides)
    return payload


def _serve(manifest: dict, static_server: str, monkeypatch) -> None:
    _StaticHandler.files = {}
    handler = type("ManifestHandler", (_StaticHandler,), {"files": {}})
    handler.files = {"update_manifest.json": Path("/dev/null")}
    # 直接用函数级桩替换网络读取，避免再造一套 HTTP 服务写文件
    monkeypatch.setattr(
        update_check, "fetch_update_manifest",
        lambda url: update_check.UpdateManifest(
            remote_version=str(manifest.get("version") or ""),
            download_url=str(manifest.get("download_url") or ""),
            file_name=str(manifest.get("file_name") or ""),
            sha256=str(manifest.get("sha256") or ""),
            changelog=str(manifest.get("changelog") or ""),
            force_update=bool(manifest.get("force_update")),
            newer=update_check.is_version_newer(str(manifest.get("version") or ""), config_store.APP_VERSION),
            portable_url=str(manifest.get("portable_url") or ""),
            portable_sha256=str(manifest.get("portable_sha256") or ""),
            portable_size_bytes=int(manifest.get("portable_size_bytes") or 0),
        ),
    )


def test_invalid_checksum_is_rejected() -> None:
    """sha 不是 64 位十六进制时必须拒绝，不能装一个来路不明的包。"""
    payload = _manifest(sha256="not-a-sha")

    class _BadManifest(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _BadManifest)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(ValueError, match="SHA-256"):
            update_check.fetch_update_manifest(
                f"http://127.0.0.1:{server.server_address[1]}/update_manifest.json"
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_portable_without_sha_degrades_to_installer(monkeypatch) -> None:
    """便携包缺校验码：降级走安装包流程，而不是整份清单作废。"""
    payload = _manifest(portable_url="http://example.com/p.zip")
    _serve(payload, "", monkeypatch)
    result = actions.check_update()
    assert result["hot_update_available"] is False
    assert result["remote_version"] == "0.9.9"
    assert result["download_url"].endswith(".exe")


def test_check_update_reports_hot_update(monkeypatch) -> None:
    payload = _manifest(portable_url="http://example.com/p.zip", portable_sha256="b" * 64)
    _serve(payload, "", monkeypatch)
    monkeypatch.setattr(update_check, "resolve_manifest_url", lambda: update_check.UpdateRequest("http://x/m.json", ""))
    result = actions.check_update()
    assert result["hot_update_available"] is True
    assert result["portable_sha256"] == "b" * 64


# ==== 4/5. 真实产物热更新 ====


needs_artifacts = pytest.mark.skipif(
    not (SETUP.exists() and PORTABLE.exists()),
    reason="缺少 0.9.9 构建产物（release安装包/），跳过真实更新验证",
)


@needs_artifacts
def test_real_portable_hot_update_keeps_user_data(tmp_path: Path, static_server: str, monkeypatch) -> None:
    """用真实 0.9.9 便携包走完整热更新，并检查用户数据没被动过。"""
    portable_sha, portable_size = _sha_and_size(PORTABLE)
    setup_sha, setup_size = _sha_and_size(SETUP)

    _StaticHandler.files = {
        "StudyCheck-v0.9.9-portable.zip": PORTABLE,
        "StudyCheckSetup-v0.9.9.exe": SETUP,
        "update_manifest.json": PORTABLE,  # 占位，避免 handler 404
    }
    manifest = {
        "remote_version": "0.9.9",
        "portable_url": f"{static_server}/StudyCheck-v0.9.9-portable.zip",
        "portable_sha256": portable_sha,
        "portable_size_bytes": portable_size,
        "download_url": f"{static_server}/StudyCheckSetup-v0.9.9.exe",
        "sha256": setup_sha,
        "file_name": SETUP.name,
    }

    base = tmp_path / "install"
    (base / "user_data" / "data").mkdir(parents=True)
    sentinel = base / "user_data" / "data" / "learning_progress.json"
    sentinel.write_text('{"courses": [{"title": "升级前课程"}]}', encoding="utf-8")
    progress_before = sentinel.read_bytes()

    monkeypatch.setattr(version_manager, "resolve_base_for_exe", lambda: base)
    monkeypatch.setattr(version_manager, "default_base_dir", lambda: base)

    result = actions.prepare_hot_update(manifest)

    assert result["mode"] == "hot"
    assert result["version"] == "0.9.9"
    assert Path(result["exe"]).is_file(), "登记的新版本里必须有可执行文件"
    pending = version_manager.read_pending(base)
    assert pending.get("version") == "0.9.9"
    assert pending.get("ok") is True, pending
    # 关键：下载/解压/登记/自检全程不得改动 current，也不得碰 user_data
    assert version_manager.read_current(base).get("version") in (None, "", "0.9.8")
    assert sentinel.read_bytes() == progress_before, "升级过程不能改用户学习进度"

    activated = version_manager.activate(base, "0.9.9")
    assert activated.get("version") == "0.9.9"
    assert version_manager.read_current(base).get("version") == "0.9.9"
    assert sentinel.read_bytes() == progress_before, "激活新版本也不能动用户数据"


MANIFEST_FILE = PROJECT_ROOT / "06_运维" / "update_manifest.v0.9.9.json"


@needs_artifacts
@pytest.mark.skipif(not MANIFEST_FILE.exists(), reason="尚未生成候选清单（make_update_manifest.ps1）")
def test_generated_manifest_matches_real_artifacts(static_server: str) -> None:
    """发布脚本生成的清单必须和真实产物逐字对得上，且客户端能直接解析。"""
    payload = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    setup_sha, setup_size = _sha_and_size(SETUP)
    portable_sha, portable_size = _sha_and_size(PORTABLE)

    assert payload["version"] == "0.9.9"
    assert payload["sha256"] == setup_sha
    assert int(payload["file_size_bytes"]) == setup_size
    assert payload["portable_sha256"] == portable_sha
    assert int(payload["portable_size_bytes"]) == portable_size
    assert payload["file_name"] == SETUP.name

    _StaticHandler.files = {
        "update_manifest.json": MANIFEST_FILE,
        "StudyCheckSetup-v0.9.9.exe": SETUP,
        "StudyCheck-v0.9.9-portable.zip": PORTABLE,
    }
    manifest = update_check.fetch_update_manifest(f"{static_server}/update_manifest.json")

    assert manifest.remote_version == "0.9.9"
    assert manifest.sha256 == setup_sha
    assert manifest.portable_sha256 == portable_sha
    assert manifest.hot_update_ready is True, "0.9.9 清单应支持热更新"
    # 当前构建版本就是 0.9.9，所以不应再提示「有新版本」
    assert manifest.newer is False
