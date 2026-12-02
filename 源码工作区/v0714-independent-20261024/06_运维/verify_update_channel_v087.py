"""验证 v0.8.7 在线更新通道：清单、双源可达、逐字节一致。

模拟客户端 desktop/update_controller.py 的流程：
  1. 从客户端默认地址拉清单（config_store.DEFAULT_UPDATE_MANIFEST_URL）
  2. 按 download_urls() 顺序选源（GitHub 主 → 腾讯云备）
  3. 每个源发 HEAD 校验 content-length
  4. 校验 GitHub 资产 digest（GitHub 服务端算的 sha256，比下载后自算更权威，
     且不用真的拉 285MB —— 实测国内到 GitHub 只有十几 KB/s，下载校验不可行）

用法：
  python verify_update_channel_v087.py            # 快速校验（HEAD + GitHub digest）
  python verify_update_channel_v087.py --download # 额外真下载并自算 sha256（很慢，慎用）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import time
import urllib.request

MANIFEST_URL = "https://xn--0trse316ksta.top/updates/update_manifest.json"
EXPECT_VERSION = "0.8.7"
EXPECT_EXE_SHA = "bd11afce71ad732fe0762922c9090dab37950e9372a5e1e98166f3cf93b4cd2d"
EXPECT_ZIP_SHA = "0fb48eae1b715e7c7c1fbfd5a4dc7e6ec0133985895ec02b7afcbaf63941a7f3"
EXPECT_EXE_SIZE = 136149672
EXPECT_ZIP_SIZE = 148393597

# 客户端走「显式直连」，这里同样绕开系统代理，避免本机代理抖动造成假失败
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(("  OK   " if ok else "  FAIL ") + label + (f"  {detail}" if detail else ""))
    if not ok:
        failures.append(label)


def head(url: str, attempts: int = 3) -> tuple[int, int]:
    """HEAD 探测；国内到 GitHub 偶发 ConnectionReset/超时，重试几次再下结论。"""
    last: Exception | None = None
    for index in range(attempts):
        try:
            request = urllib.request.Request(url, method="HEAD")
            with _OPENER.open(request, timeout=45) as response:
                return response.status, int(response.headers.get("Content-Length") or 0)
        except Exception as exc:  # noqa: BLE001
            last = exc
            if index + 1 < attempts:
                time.sleep(2)
    raise last if last else RuntimeError("HEAD failed")


def download_and_hash(url: str, target: pathlib.Path) -> str:
    request = urllib.request.Request(url)
    digest = hashlib.sha256()
    done = 0
    with _OPENER.open(request, timeout=180) as response, target.open("wb") as handle:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            if done % (20 << 20) < (1 << 20):
                print(f"    ... {done / 1048576:.0f} MiB", flush=True)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true", help="额外真下载并自算 sha256（很慢）")
    args = parser.parse_args()

    print("=" * 62)
    print("1) 清单")
    request = urllib.request.Request(MANIFEST_URL, headers={"Cache-Control": "no-cache"})
    with _OPENER.open(request, timeout=30) as response:
        manifest = json.loads(response.read().decode("utf-8"))
    print(f"  version={manifest.get('version')} updated_at={manifest.get('updated_at')}")
    check("清单版本 = " + EXPECT_VERSION, manifest.get("version") == EXPECT_VERSION, str(manifest.get("version")))
    check("安装包 sha256", manifest.get("sha256") == EXPECT_EXE_SHA, str(manifest.get("sha256"))[:12] + "…")
    check("便携包 sha256", manifest.get("portable_sha256") == EXPECT_ZIP_SHA, str(manifest.get("portable_sha256"))[:12] + "…")
    check("安装包字节数", manifest.get("file_size_bytes") == EXPECT_EXE_SIZE, str(manifest.get("file_size_bytes")))
    check("便携包字节数", manifest.get("portable_size_bytes") == EXPECT_ZIP_SIZE, str(manifest.get("portable_size_bytes")))

    exe_urls = [u for u in (manifest.get("download_url"), manifest.get("fallback_url")) if u]
    zip_urls = [u for u in (manifest.get("portable_url"), manifest.get("portable_fallback_url")) if u]
    check("安装包有 2 个源", len(exe_urls) == 2, f"{len(exe_urls)} 个")
    check("便携包有 2 个源", len(zip_urls) == 2, f"{len(zip_urls)} 个")

    print("2) 各源可达性（客户端会按此顺序尝试）")
    for kind, urls, size in (("安装包", exe_urls, EXPECT_EXE_SIZE), ("便携包", zip_urls, EXPECT_ZIP_SIZE)):
        for index, url in enumerate(urls):
            host = "GitHub" if "github.com" in url else "腾讯云"
            layer = "主源" if index == 0 else "备源"
            try:
                status, length = head(url)
                check(f"{kind} {host}({layer}) HTTP {status}", status == 200 and length == size,
                      f"{length} B" + ("" if length == size else f" (期望 {size})"))
            except Exception as exc:  # noqa: BLE001
                check(f"{kind} {host}({layer})", False, repr(exc)[:90])

    print("3) GitHub 服务端 digest（权威 sha256，无需下载）")
    api_url = "https://api.github.com/repos/minghaohong/StudyCheck/releases/tags/v0.8.7"
    try:
        request = urllib.request.Request(api_url, headers={"Accept": "application/vnd.github+json"})
        with _OPENER.open(request, timeout=30) as response:
            release = json.loads(response.read().decode("utf-8"))
        digests = {
            item.get("name"): str(item.get("digest") or "").removeprefix("sha256:")
            for item in release.get("assets", [])
        }
        check("Release 已正式发布（非 draft）", not release.get("draft"))
        exe_digest = digests.get("StudyCheckSetup-v0.8.7.exe", "")
        zip_digest = digests.get("StudyCheck-v0.8.7-portable.zip", "")
        check("安装包 digest = 清单 sha256", exe_digest == EXPECT_EXE_SHA, (exe_digest or "-")[:12] + "…")
        check("便携包 digest = 清单 sha256", zip_digest == EXPECT_ZIP_SHA, (zip_digest or "-")[:12] + "…")
    except Exception as exc:  # noqa: BLE001
        check("GitHub 资产 digest", False, repr(exc)[:90])

    if args.download:
        print("4) 真下载 + 自算 sha256（很慢）")
        temp_dir = pathlib.Path(tempfile.mkdtemp(prefix="sc-verify-"))
        try:
            for kind, urls, expect in (("安装包", exe_urls, EXPECT_EXE_SHA), ("便携包", zip_urls, EXPECT_ZIP_SHA)):
                for index, url in enumerate(urls):
                    host = "GitHub" if "github.com" in url else "腾讯云"
                    layer = "主源" if index == 0 else "备源"
                    target = temp_dir / f"{kind}-{index}.bin"
                    print(f"  下载 {kind} {host}({layer}) ...", flush=True)
                    try:
                        actual = download_and_hash(url, target)
                        check(f"{kind} {host}({layer}) sha256", actual == expect, actual[:12] + "…")
                    except Exception as exc:  # noqa: BLE001
                        check(f"{kind} {host}({layer}) 下载", False, repr(exc)[:90])
                    finally:
                        target.unlink(missing_ok=True)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    print("=" * 62)
    if failures:
        print(f"VERIFY_FAILED {len(failures)} 项：")
        for item in failures:
            print("  -", item)
        return 1
    print("VERIFY_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
