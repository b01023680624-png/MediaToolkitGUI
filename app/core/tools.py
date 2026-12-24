"""External CLI tool discovery and version verification."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from app.core.config import ToolPaths


@dataclass
class ToolInfo:
    """Metadata and probe status for an external binary."""

    key: str
    display_name: str
    executable_names: tuple[str, ...]
    download_url: str
    description: str
    resolved_path: str = ""
    found: bool = False
    version: str = ""
    error: str = ""


TOOL_CATALOG: dict[str, dict[str, object]] = {
    "n_m3u8dl_re": {
        "display_name": "N_m3u8DL-RE",
        "executable_names": ("N_m3u8DL-RE", "n_m3u8dl-re", "N_m3u8DL-RE.exe"),
        "download_url": "https://github.com/nilaoda/N_m3u8DL-RE/releases",
        "description": "Cross-platform DASH / HLS / MSS stream downloader",
        "version_args": ["--version"],
    },
    "ffmpeg": {
        "display_name": "FFmpeg",
        "executable_names": ("ffmpeg", "ffmpeg.exe"),
        "download_url": "https://ffmpeg.org/download.html",
        "description": "Audio/video converter, remuxer, trimmer, and muxer",
        "version_args": ["-version"],
    },
    "ffprobe": {
        "display_name": "FFprobe",
        "executable_names": ("ffprobe", "ffprobe.exe"),
        "download_url": "https://ffmpeg.org/download.html",
        "description": "Media stream inspector bundled with FFmpeg",
        "version_args": ["-version"],
    },
    "mp4decrypt": {
        "display_name": "mp4decrypt (Bento4)",
        "executable_names": ("mp4decrypt", "mp4decrypt.exe"),
        "download_url": "https://www.bento4.com/downloads/",
        "description": "MP4 CENC decryption utility from the Bento4 toolkit",
        "version_args": [],
    },
}


def get_app_search_dirs(extra_dirs: Iterable[Path] | None = None) -> list[Path]:
    """Return local directories (e.g. bundled tools/ or bin/) to check before PATH."""
    dirs: list[Path] = []
    if extra_dirs:
        for d in extra_dirs:
            p = Path(d)
            if p.is_dir() and p not in dirs:
                dirs.append(p)

    # Support PyInstaller frozen bundles as well as source tree runs
    if getattr(sys, "frozen", False):
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = Path(__file__).resolve().parents[2]

    for candidate in (
        base_dir / "tools",
        base_dir / "bin",
        base_dir,
        Path.cwd() / "tools",
        Path.cwd() / "bin",
    ):
        if candidate.is_dir() and candidate not in dirs:
            dirs.append(candidate)
    return dirs


def find_executable(
    configured_path: str,
    candidate_names: Iterable[str],
    extra_dirs: Iterable[Path] | None = None,
) -> str:
    """Locate a binary using configured path, local tools/ folders, or system PATH."""
    if configured_path:
        p = Path(configured_path).expanduser()
        if p.is_file():
            return str(p.resolve())

    search_dirs = get_app_search_dirs(extra_dirs)
    is_win = sys.platform == "win32"

    for directory in search_dirs:
        for name in candidate_names:
            candidate = directory / name
            if candidate.is_file():
                return str(candidate.resolve())
            if is_win and not name.lower().endswith(".exe"):
                win_candidate = directory / f"{name}.exe"
                if win_candidate.is_file():
                    return str(win_candidate.resolve())

    for name in candidate_names:
        found = shutil.which(name)
        if found:
            return str(Path(found).resolve())

    return ""


def probe_tool_version(tool_key: str, executable_path: str, timeout: float = 4.0) -> tuple[str, str]:
    """Run the binary briefly to verify it executes and extract a concise version line."""
    if not executable_path:
        return "", "Binary not found"
    path = Path(executable_path)
    if not path.is_file():
        return "", f"File does not exist: {executable_path}"
    if sys.platform != "win32" and not os.access(path, os.X_OK):
        return "", "File is not executable (check chmod +x)"

    meta = TOOL_CATALOG[tool_key]
    version_args = list(meta["version_args"])  # type: ignore[arg-type]

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.run(
            [str(path), *version_args],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        combined = "\n".join(
            part.strip() for part in (proc.stdout, proc.stderr) if part and part.strip()
        )
        first_line = ""
        for line in combined.splitlines():
            stripped = line.strip()
            if stripped:
                first_line = stripped
                break

        if tool_key == "mp4decrypt":
            # mp4decrypt returns exit code 1 when invoked with no arguments and prints usage/version
            if first_line:
                return first_line[:120], ""
            return "Detected (Bento4 mp4decrypt)", ""

        if proc.returncode == 0:
            return (first_line[:120] if first_line else "Detected"), ""
        return (first_line[:120] if first_line else ""), f"Exited with code {proc.returncode}"
    except subprocess.TimeoutExpired:
        return "", "Timed out while checking tool version"
    except OSError as exc:
        return "", str(exc)


def detect_all_tools(
    tool_paths: ToolPaths,
    extra_dirs: Iterable[Path] | None = None,
    probe_versions: bool = True,
) -> dict[str, ToolInfo]:
    """Discover and optionally verify all supported CLI tools."""
    results: dict[str, ToolInfo] = {}
    for key, meta in TOOL_CATALOG.items():
        configured = getattr(tool_paths, key, "")
        names: tuple[str, ...] = meta["executable_names"]  # type: ignore[assignment]
        resolved = find_executable(configured, names, extra_dirs=extra_dirs)
        info = ToolInfo(
            key=key,
            display_name=str(meta["display_name"]),
            executable_names=names,
            download_url=str(meta["download_url"]),
            description=str(meta["description"]),
            resolved_path=resolved,
            found=bool(resolved),
        )
        if resolved and probe_versions:
            version, error = probe_tool_version(key, resolved)
            info.version = version
            info.error = error
            if error and not version:
                info.found = False
        results[key] = info
    return results
