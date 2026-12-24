"""Helper script to package MediaToolkit GUI into a standalone desktop executable via PyInstaller."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    entry = root / "main.py"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onefile",
        "--name",
        "MediaToolkitGUI",
        str(entry),
    ]

    print("Running:", " ".join(cmd))
    result = subprocess.run(cmd, cwd=root)
    if result.returncode == 0:
        out_name = "MediaToolkitGUI.exe" if sys.platform == "win32" else "MediaToolkitGUI"
        print(f"\nBuild complete! Executable: {root / 'dist' / out_name}")
        print(
            "Tip: Put N_m3u8DL-RE, ffmpeg, ffprobe, and mp4decrypt in a 'tools/' folder "
            "next to the executable for a portable setup."
        )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
