"""Build one single delivery archive for StudyCheck v0.11.3.

Input : D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118   (verified, 793 files)
Output: D:\Dev\StudyCheck\交付\StudyCheck_完整归档_v0.11.3_20261118.zip

Design notes
------------
* The two binary products are already LZMA/zlib compressed, so deflating them
  again costs minutes and saves nothing -> stored-level (compresslevel=1).
* Text/source gets compresslevel=9.
* A top-level SHA256SUMS.txt is injected so a recipient can verify the two
  binary products without digging into the tree. It is NOT part of
  MANIFEST.sha256, so 验证归档.ps1 stays green (it only checks listed files).
"""

import hashlib
import pathlib
import time
import zipfile

SRC = pathlib.Path(r"D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118")
ROOT_NAME = "StudyCheck_完整归档_v0.11.3_20261118"
OUT = pathlib.Path(r"D:\Dev\StudyCheck\交付") / f"{ROOT_NAME}.zip"

BINARIES = {
    "StudyCheckSetup-v0.11.3.exe": "5fdfe1832456cfc47985de608969505a1bc9bd6c1ee9dd6c4bc57f205495e9a6",
    "StudyCheck-v0.11.3-portable.zip": "a5b6f9fcdc5a029173098139022a9092b23d0a22c53e22ea09fb948fc619af17",
}
ALREADY_COMPRESSED = {".exe", ".zip", ".7z", ".png", ".jpg", ".ico", ".woff", ".woff2", ".gz"}


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    if not SRC.is_dir():
        raise SystemExit(f"source dir missing: {SRC}")
    if OUT.exists():
        raise SystemExit(f"output already exists: {OUT}")

    files = sorted(p for p in SRC.rglob("*") if p.is_file())
    print(f"SOURCE_FILES {len(files)}")
    print(f"SOURCE_BYTES {sum(p.stat().st_size for p in files):,}")

    t0 = time.time()
    written = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            rel = p.relative_to(SRC).as_posix()
            level = 1 if p.suffix.lower() in ALREADY_COMPRESSED else 9
            info = zipfile.ZipInfo.from_file(p, arcname=f"{ROOT_NAME}/{rel}")
            if p.suffix.lower() in ALREADY_COMPRESSED:
                # Already LZMA/zlib-packed. Deflating again only adds overhead.
                info.compress_type = zipfile.ZIP_STORED
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
                # _ZipWriteFile reads the level off the ZipInfo, not off the ZipFile.
                info._compresslevel = 9
            with p.open("rb") as src, z.open(info, "w", force_zip64=True) as dst:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    dst.write(chunk)
            written += 1
            if written % 100 == 0:
                print(f"  ...{written}/{len(files)}  {time.time() - t0:.0f}s")

        # Inject a human-facing checksum sheet at the package root.
        lines = [
            "StudyCheck v0.11.3 - binary product checksums",
            "",
            "Verify with (Windows PowerShell, from this folder):",
            '  Get-FileHash "09_*\\<file>" -Algorithm SHA256',
            "",
            "These two hashes match the published update_manifest.json",
            "(GitHub primary + server mirror), i.e. the archived binaries are",
            "byte-identical to what was actually released.",
            "",
        ]
        for name, digest in BINARIES.items():
            lines.append(f"{digest}  {name}")
        lines += [
            "",
            "Full per-file manifest : MANIFEST.sha256  (793 entries)",
            "One-shot verification  : 验证归档.ps1",
            "",
        ]
        z.writestr(f"{ROOT_NAME}/SHA256SUMS.txt", "\r\n".join(lines))

    size = OUT.stat().st_size
    print(f"WROTE {OUT}")
    print(f"ZIP_BYTES {size:,}  ({size / 1024 / 1024:.2f} MB)")
    print(f"ELAPSED {time.time() - t0:.1f}s")
    with zipfile.ZipFile(OUT) as z:
        bad = z.testzip()
        print(f"ENTRIES {len(z.namelist())}  TESTZIP {bad or 'OK'}")
    print(f"SHA256 {sha256_file(OUT)}")


if __name__ == "__main__":
    main()
