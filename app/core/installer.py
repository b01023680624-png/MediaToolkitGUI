"""Automatic cross-platform downloader for N_m3u8DL-RE, FFmpeg/FFprobe, and mp4decrypt."""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

USER_AGENT = "MediaToolkitGUI/1.0"

BENTO4_URLS = {
    "windows": "https://www.bok.net/Bento4/binaries/Bento4-SDK-1-6-0-641.x86_64-microsoft-win32.zip",
    "linux": "https://www.bok.net/Bento4/binaries/Bento4-SDK-1-6-0-641.x86_64-unknown-linux.zip",
    "darwin": "https://www.bok.net/Bento4/binaries/Bento4-SDK-1-6-0-641.universal-apple-macosx.zip",
}


def get_tools_dir() -> Path:
    """Return the writable tools/ directory next to the app or frozen executable."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parents[2]
    tools_dir = base / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    return tools_dir


def detect_platform_arch() -> tuple[str, str]:
    """Return normalized (os_name, arch) such as ('windows', 'x64') or ('linux', 'arm64')."""
    if sys.platform == "win32":
        os_name = "windows"
    elif sys.platform == "darwin":
        os_name = "darwin"
    else:
        os_name = "linux"

    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        arch = "arm64"
    else:
        arch = "x64"
    return os_name, arch


def _download_file(
    url: str,
    dest: Path,
    progress_cb: Callable[[str], None] | None = None,
    timeout: float = 60.0,
) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        chunk_size = 1024 * 128
        last_pct = -1
        while True:
            chunk = resp.read(chunk_size)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
            if progress_cb and total > 0:
                pct = int((downloaded * 100) / total)
                if pct >= last_pct + 10 or pct == 100:
                    last_pct = pct
                    mb_done = downloaded / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    progress_cb(f"Downloading... {pct}% ({mb_done:.1f} / {mb_tot:.1f} MB)")


def _fetch_json(url: str, timeout: float = 20.0) -> object:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _make_executable(path: Path) -> None:
    if sys.platform != "win32":
        path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def _extract_matching_files(
    archive_path: Path,
    target_dir: Path,
    wanted_names: set[str],
) -> list[Path]:
    """Extract specific binary filenames from a .zip or .tar.* archive directly into target_dir."""
    extracted: list[Path] = []
    wanted_lower = {name.lower() for name in wanted_names}
    lower_path = archive_path.name.lower()

    if lower_path.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                base_name = Path(member.filename).name
                if base_name.lower() in wanted_lower:
                    dest = target_dir / base_name
                    with zf.open(member, "r") as src, dest.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    _make_executable(dest)
                    extracted.append(dest)
    elif lower_path.endswith((".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2")):
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base_name = Path(member.name).name
                if base_name.lower() in wanted_lower:
                    src = tf.extractfile(member)
                    if src is None:
                        continue
                    dest = target_dir / base_name
                    with src, dest.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    _make_executable(dest)
                    extracted.append(dest)
    else:
        raise ValueError(f"Unsupported archive format: {archive_path.name}")

    return extracted


def _resolve_n_m3u8dl_asset_url(os_name: str, arch: str) -> tuple[str, str]:
    """Query GitHub Releases for the latest N_m3u8DL-RE binary archive for this OS/arch."""
    os_tokens = {
        "windows": ("win-", "windows"),
        "linux": ("linux-",),
        "darwin": ("osx-", "macos"),
    }[os_name]
    arch_tokens = ("arm64", "aarch64") if arch == "arm64" else ("x64", "amd64", "x86_64")

    releases: list[dict] = []
    try:
        latest = _fetch_json("https://api.github.com/repos/nilaoda/N_m3u8DL-RE/releases/latest")
        if isinstance(latest, dict):
            releases.append(latest)
    except Exception:
        pass

    if not releases:
        all_rel = _fetch_json("https://api.github.com/repos/nilaoda/N_m3u8DL-RE/releases?per_page=5")
        if isinstance(all_rel, list):
            releases = [r for r in all_rel if isinstance(r, dict)]

    for release in releases:
        for asset in release.get("assets", []):
            name = str(asset.get("name", ""))
            low = name.lower()
            if not low.endswith((".zip", ".tar.gz", ".tgz", ".tar.xz")):
                continue
            if "musl" in low and os_name == "linux":
                continue
            if any(t in low for t in os_tokens) and any(a in low for a in arch_tokens):
                return str(asset["browser_download_url"]), name

    raise RuntimeError(
        f"Could not find an N_m3u8DL-RE release asset matching {os_name}/{arch}."
    )


def install_n_m3u8dl(
    tools_dir: Path, log_cb: Callable[[str], None] | None = None
) -> list[Path]:
    os_name, arch = detect_platform_arch()
    if log_cb:
        log_cb(f"[N_m3u8DL-RE] Looking up latest release for {os_name}/{arch}...")
    url, filename = _resolve_n_m3u8dl_asset_url(os_name, arch)
    if log_cb:
        log_cb(f"[N_m3u8DL-RE] Fetching {filename}...")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / filename
        _download_file(url, archive, progress_cb=log_cb)
        wanted = {"N_m3u8DL-RE.exe"} if os_name == "windows" else {"N_m3u8DL-RE"}
        files = _extract_matching_files(archive, tools_dir, wanted)
    if not files:
        raise RuntimeError("N_m3u8DL-RE executable was not found inside downloaded archive.")
    if log_cb:
        log_cb(f"[N_m3u8DL-RE] Installed -> {files[0]}")
    return files


def install_ffmpeg(
    tools_dir: Path, log_cb: Callable[[str], None] | None = None
) -> list[Path]:
    os_name, arch = detect_platform_arch()
    installed: list[Path] = []

    if os_name == "darwin":
        targets = [
            ("https://evermeet.cx/ffmpeg/getrelease/zip", "ffmpeg.zip", {"ffmpeg"}),
            ("https://evermeet.cx/ffmpeg/getrelease/ffprobe/zip", "ffprobe.zip", {"ffprobe"}),
        ]
    elif os_name == "windows":
        tag = "winarm64" if arch == "arm64" else "win64"
        targets = [
            (
                f"https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-{tag}-gpl.zip",
                f"ffmpeg-{tag}.zip",
                {"ffmpeg.exe", "ffprobe.exe"},
            )
        ]
    else:
        tag = "linuxarm64" if arch == "arm64" else "linux64"
        targets = [
            (
                f"https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-{tag}-gpl.tar.xz",
                f"ffmpeg-{tag}.tar.xz",
                {"ffmpeg", "ffprobe"},
            )
        ]

    with tempfile.TemporaryDirectory() as tmp:
        for url, filename, wanted in targets:
            if log_cb:
                log_cb(f"[FFmpeg] Downloading {filename}...")
            archive = Path(tmp) / filename
            _download_file(url, archive, progress_cb=log_cb)
            if log_cb:
                log_cb(f"[FFmpeg] Extracting {', '.join(sorted(wanted))}...")
            installed.extend(_extract_matching_files(archive, tools_dir, wanted))

    if not installed:
        raise RuntimeError("FFmpeg binaries were not found inside downloaded archive.")
    if log_cb:
        log_cb(f"[FFmpeg] Installed {len(installed)} file(s) into {tools_dir}")
    return installed


def install_mp4decrypt(
    tools_dir: Path, log_cb: Callable[[str], None] | None = None
) -> list[Path]:
    os_name, _arch = detect_platform_arch()
    url = BENTO4_URLS[os_name]
    filename = url.rsplit("/", 1)[-1]
    if log_cb:
        log_cb(f"[mp4decrypt] Downloading Bento4 ({filename})...")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / filename
        _download_file(url, archive, progress_cb=log_cb)
        wanted = {"mp4decrypt.exe"} if os_name == "windows" else {"mp4decrypt"}
        files = _extract_matching_files(archive, tools_dir, wanted)
    if not files:
        raise RuntimeError("mp4decrypt binary was not found inside Bento4 archive.")
    if log_cb:
        log_cb(f"[mp4decrypt] Installed -> {files[0]}")
    return files


def install_missing_tools(
    missing_keys: set[str] | None = None,
    tools_dir: Path | None = None,
    log_cb: Callable[[str], None] | None = None,
) -> dict[str, str]:
    """Download and install requested/missing CLI tools into tools/. Returns {tool_group: status_message}."""
    target_dir = tools_dir or get_tools_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    keys = missing_keys if missing_keys is not None else {"n_m3u8dl_re", "ffmpeg", "ffprobe", "mp4decrypt"}
    results: dict[str, str] = {}

    if "n_m3u8dl_re" in keys:
        try:
            install_n_m3u8dl(target_dir, log_cb=log_cb)
            results["n_m3u8dl_re"] = "OK"
        except Exception as exc:
            results["n_m3u8dl_re"] = f"Error: {exc}"
            if log_cb:
                log_cb(f"[N_m3u8DL-RE] Failed: {exc}")

    if "ffmpeg" in keys or "ffprobe" in keys:
        try:
            install_ffmpeg(target_dir, log_cb=log_cb)
            results["ffmpeg"] = "OK"
        except Exception as exc:
            results["ffmpeg"] = f"Error: {exc}"
            if log_cb:
                log_cb(f"[FFmpeg] Failed: {exc}")

    if "mp4decrypt" in keys:
        try:
            install_mp4decrypt(target_dir, log_cb=log_cb)
            results["mp4decrypt"] = "OK"
        except Exception as exc:
            results["mp4decrypt"] = f"Error: {exc}"
            if log_cb:
                log_cb(f"[mp4decrypt] Failed: {exc}")

    return results
