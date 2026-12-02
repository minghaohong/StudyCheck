# -*- coding: utf-8 -*-
"""归档收尾：重算清单 → 打 zip → 解压校验。"""
from __future__ import annotations

import hashlib
import pathlib
import shutil
import zipfile

ROOT = pathlib.Path(r"D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118")
ZIP = pathlib.Path(r"D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118_v0.11.3.zip")
VERIFY = pathlib.Path(r"D:\ToolData\_verify_archive_20261118")

EXCLUDE_SELF = {"MANIFEST.tsv", "MANIFEST.sha256"}


def sha256(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rebuild_manifest() -> list[tuple[str, int, str]]:
    rows = []
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT).as_posix()
        if rel in EXCLUDE_SELF:
            continue
        rows.append((rel, p.stat().st_size, sha256(p)))

    with (ROOT / "MANIFEST.tsv").open("w", encoding="utf-8", newline="\n") as f:
        f.write("path\tsize_bytes\tsha256\n")
        for rel, size, h in rows:
            f.write(f"{rel}\t{size}\t{h}\n")

    with (ROOT / "MANIFEST.sha256").open("w", encoding="utf-8", newline="\n") as f:
        for rel, _, h in rows:
            f.write(f"{h}  {rel}\n")
    return rows


def build_zip() -> None:
    if ZIP.exists():
        print(f"zip 已存在，先移走: {ZIP}")
        ZIP.unlink()
    # 已压缩的二进制用 store，其余 deflate
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=7) as z:
        for p in sorted(ROOT.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(ROOT.parent).as_posix()
            ext = p.suffix.lower()
            if ext in {".exe", ".zip"}:
                info = zipfile.ZipInfo.from_file(p, rel)
                info.compress_type = zipfile.ZIP_STORED
                with p.open("rb") as src, z.open(info, "w") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
            else:
                z.write(p, rel, compress_type=zipfile.ZIP_DEFLATED, compresslevel=7)


def main() -> int:
    rows = rebuild_manifest()
    total = sum(r[1] for r in rows)
    print(f"MANIFEST: {len(rows)} files, {total/1024/1024:.2f} MB")

    build_zip()
    print(f"ZIP: {ZIP}  {ZIP.stat().st_size/1024/1024:.2f} MB")

    # 解压校验
    if VERIFY.exists():
        shutil.rmtree(VERIFY)
    VERIFY.mkdir(parents=True)
    with zipfile.ZipFile(ZIP) as z:
        bad_entry = z.testzip()
        print("ZIP test:", "OK" if bad_entry is None else f"BAD {bad_entry}")
        z.extractall(VERIFY)

    root_name = ROOT.name
    base = VERIFY / root_name
    bad, missing = [], []
    for rel, size, h in rows:
        p = base / rel
        if not p.exists():
            missing.append(rel)
            continue
        if p.stat().st_size != size or sha256(p) != h:
            bad.append(rel)
    print(f"VERIFY: files={len(rows)} mismatch={len(bad)} missing={len(missing)}")
    if bad[:5]:
        print("  bad:", bad[:5])
    if missing[:5]:
        print("  missing:", missing[:5])
    print(f"SHA256 {ZIP.name} = {sha256(ZIP)}")
    return 0 if not bad and not missing else 4


if __name__ == "__main__":
    raise SystemExit(main())
