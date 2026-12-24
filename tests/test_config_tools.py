"""Unit tests for ConfigManager and CLI binary discovery."""

from __future__ import annotations

import stat
from pathlib import Path

from app.core.config import ConfigManager, ToolPaths
from app.core.tools import detect_all_tools, find_executable


def test_config_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    mgr = ConfigManager(cfg_path)
    mgr.config.tools.ffmpeg = "/custom/ffmpeg"
    mgr.config.max_concurrent_jobs = 4
    mgr.config.default_mux_format = "mkv"
    mgr.save()

    reloaded = ConfigManager(cfg_path)
    assert reloaded.config.tools.ffmpeg == "/custom/ffmpeg"
    assert reloaded.config.max_concurrent_jobs == 4
    assert reloaded.config.default_mux_format == "mkv"


def test_find_and_probe_fake_tool(tmp_path: Path) -> None:
    import sys

    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    if sys.platform == "win32":
        fake_ffmpeg = tools_dir / "ffmpeg.cmd"
        fake_ffmpeg.write_text("@echo off\r\necho ffmpeg version 7.0-test\r\n", encoding="utf-8")
        found = find_executable("", ("ffmpeg.cmd",), extra_dirs=[tools_dir])
    else:
        fake_ffmpeg = tools_dir / "ffmpeg"
        fake_ffmpeg.write_text("#!/bin/sh\necho 'ffmpeg version 7.0-test'\n", encoding="utf-8")
        fake_ffmpeg.chmod(fake_ffmpeg.stat().st_mode | stat.S_IEXEC)
        found = find_executable("", ("ffmpeg",), extra_dirs=[tools_dir])

    assert Path(found) == fake_ffmpeg.resolve()

    detected = detect_all_tools(
        ToolPaths(ffmpeg=str(fake_ffmpeg)), extra_dirs=[tools_dir], probe_versions=True
    )
    assert detected["ffmpeg"].found is True
    assert "7.0-test" in detected["ffmpeg"].version
