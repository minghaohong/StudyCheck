# -*- coding: utf-8 -*-
"""I11-20 下载完整性校验（X20）测试。

覆盖：大小+哈希都对时通过；大小不对；哈希不对；文件缺失；0 字节文件；
只给大小时通过；期望哈希非法时抛 ValueError；sha256 已知向量；
期望大小为 0 且文件确实 0 字节时通过。

只用标准库与 tmp_path，不碰网络、不碰真实下载目录。
"""

import hashlib

import pytest

from learning.download_integrity import IntegrityResult, sha256_file, verify_file


def _write(tmp_path, name, data: bytes):
    target = tmp_path / name
    target.write_bytes(data)
    return target


def test_ok_size_and_sha_match(tmp_path):
    data = b"studycheck-video-bytes-0123456789"
    target = _write(tmp_path, "v.mp4", data)
    result = verify_file(target, expected_size=len(data),
                         expected_sha256=hashlib.sha256(data).hexdigest())
    assert result.ok is True
    assert result.reason == "ok"
    assert result.actual_size == len(data)
    assert result.actual_sha256 == hashlib.sha256(data).hexdigest()


def test_size_mismatch_does_not_hash(tmp_path):
    data = b"12345678"
    target = _write(tmp_path, "v.mp4", data)
    result = verify_file(target, expected_size=len(data) + 1,
                         expected_sha256="0" * 64)
    assert result.ok is False
    assert result.reason == "size_mismatch"
    assert result.actual_size == len(data)
    assert result.actual_sha256 is None


def test_sha256_mismatch(tmp_path):
    data = b"12345678"
    target = _write(tmp_path, "v.mp4", data)
    result = verify_file(target, expected_size=len(data),
                         expected_sha256="f" * 64)
    assert result.ok is False
    assert result.reason == "sha256_mismatch"
    assert result.actual_sha256 == hashlib.sha256(data).hexdigest()


def test_missing_file(tmp_path):
    result = verify_file(tmp_path / "nope.mp4", expected_size=10)
    assert result.ok is False
    assert result.reason == "missing"
    assert result.actual_size is None


def test_empty_file_without_expectations(tmp_path):
    target = _write(tmp_path, "v.mp4", b"")
    result = verify_file(target)
    assert result.ok is False
    assert result.reason == "empty_file"


def test_size_only_check_passes(tmp_path):
    data = b"abcdef"
    target = _write(tmp_path, "v.mp4", data)
    result = verify_file(target, expected_size=len(data))
    assert result.ok is True
    assert result.reason == "size_only"


def test_no_expectations_nonempty_passes(tmp_path):
    target = _write(tmp_path, "v.mp4", b"x")
    result = verify_file(target)
    assert result.ok is True
    assert result.reason == "size_only"


def test_bad_expected_sha256_raises(tmp_path):
    target = _write(tmp_path, "v.mp4", b"x")
    with pytest.raises(ValueError):
        verify_file(target, expected_sha256="not-a-sha256")


def test_sha256_file_known_vector(tmp_path):
    target = _write(tmp_path, "a.bin", b"abc")
    assert sha256_file(target) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


def test_zero_expected_size_matches_empty_file(tmp_path):
    target = _write(tmp_path, "v.mp4", b"")
    result = verify_file(target, expected_size=0)
    assert result.ok is True
    assert isinstance(result, IntegrityResult)
