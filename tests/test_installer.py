"""Unit tests for automatic CLI tool installer helpers."""

from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path

from app.core.installer import _extract_matching_files, detect_platform_arch


def test_detect_platform_arch() -> None:
    os_name, arch = detect_platform_arch()
    assert os_name in ("windows", "linux", "darwin")
    assert arch in ("x64", "arm64")


def test_extract_matching_from_zip(tmp_path: Path) -> None:
    zip_path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("nested/bin/mp4decrypt", b"fake-binary")
        zf.writestr("nested/README.txt", b"ignore-me")

    out_dir = tmp_path / "tools"
    out_dir.mkdir()
    extracted = _extract_matching_files(zip_path, out_dir, {"mp4decrypt"})
    assert len(extracted) == 1
    assert extracted[0].name == "mp4decrypt"
    assert (out_dir / "mp4decrypt").read_bytes() == b"fake-binary"
    assert not (out_dir / "README.txt").exists()


def test_extract_matching_from_tar(tmp_path: Path) -> None:
    src_file = tmp_path / "ffmpeg"
    src_file.write_bytes(b"fake-ffmpeg")

    tar_path = tmp_path / "ffmpeg.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(src_file, arcname="ffmpeg-build/bin/ffmpeg")

    out_dir = tmp_path / "tools"
    out_dir.mkdir()
    extracted = _extract_matching_files(tar_path, out_dir, {"ffmpeg"})
    assert len(extracted) == 1
    assert (out_dir / "ffmpeg").read_bytes() == b"fake-ffmpeg"
