"""Standalone script to automatically download missing N_m3u8DL-RE, FFmpeg, and mp4decrypt binaries."""

from __future__ import annotations

import sys

from app.core.config import ToolPaths
from app.core.installer import get_tools_dir, install_missing_tools
from app.core.tools import detect_all_tools


def main() -> int:
    tools_dir = get_tools_dir()
    detected = detect_all_tools(ToolPaths(), extra_dirs=[tools_dir], probe_versions=False)
    missing = {key for key, info in detected.items() if not info.found}

    if not missing:
        print("All CLI tools (N_m3u8DL-RE, FFmpeg, FFprobe, mp4decrypt) are already available!")
        return 0

    print(f"Downloading missing tools into {tools_dir}: {', '.join(sorted(missing))}")
    results = install_missing_tools(missing_keys=missing, tools_dir=tools_dir, log_cb=print)

    failed = {k: v for k, v in results.items() if v != "OK"}
    if failed:
        print("\nSome tools could not be installed automatically:")
        for k, msg in failed.items():
            print(f"  - {k}: {msg}")
        return 1

    print("\nAll tools installed successfully!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
