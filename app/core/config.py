"""Persistent JSON configuration management for MediaToolkit GUI."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def get_default_config_dir() -> Path:
    """Return a platform-appropriate directory for storing application config."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "MediaToolkitGUI"


def get_default_output_dir() -> str:
    """Return a sensible default download/output directory."""
    downloads = Path.home() / "Downloads"
    if downloads.exists():
        return str(downloads / "MediaToolkit")
    return str(Path.home() / "MediaToolkitOutput")


@dataclass
class ToolPaths:
    """Configured paths to external CLI binaries."""

    n_m3u8dl_re: str = ""
    ffmpeg: str = ""
    ffprobe: str = ""
    mp4decrypt: str = ""


@dataclass
class AppConfig:
    """Persistent user preferences and defaults."""

    tools: ToolPaths = field(default_factory=ToolPaths)
    default_output_dir: str = field(default_factory=get_default_output_dir)
    default_temp_dir: str = ""
    max_concurrent_jobs: int = 2
    default_thread_count: int = 8
    default_retry_count: int = 3
    default_mux_format: str = "mp4"
    delete_temp_after_done: bool = True
    overwrite_existing: bool = True
    auto_scroll_logs: bool = True
    recent_headers: str = ""
    theme: str = "dark"
    update_source: str = "b01023680624-png/MediaToolkitGUI"
    update_branch: str = "main"
    installed_commit: str = ""
    clipboard_watch_enabled: bool = True
    clipboard_auto_import: bool = False
    local_api_enabled: bool = True
    local_api_port: int = 47891
    local_api_token: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        tools_data = data.get("tools", {})
        if not isinstance(tools_data, dict):
            tools_data = {}
        tools = ToolPaths(
            n_m3u8dl_re=str(tools_data.get("n_m3u8dl_re", "")),
            ffmpeg=str(tools_data.get("ffmpeg", "")),
            ffprobe=str(tools_data.get("ffprobe", "")),
            mp4decrypt=str(tools_data.get("mp4decrypt", "")),
        )
        theme = str(data.get("theme", "dark")).lower()
        if theme not in ("dark", "light"):
            theme = "dark"
        try:
            api_port = int(data.get("local_api_port", 47891))
        except (TypeError, ValueError):
            api_port = 47891
        api_port = max(1024, min(65535, api_port))
        return cls(
            tools=tools,
            default_output_dir=str(
                data.get("default_output_dir", get_default_output_dir())
            ),
            default_temp_dir=str(data.get("default_temp_dir", "")),
            max_concurrent_jobs=max(1, min(8, int(data.get("max_concurrent_jobs", 2)))),
            default_thread_count=max(
                1, min(64, int(data.get("default_thread_count", 8)))
            ),
            default_retry_count=max(0, min(20, int(data.get("default_retry_count", 3)))),
            default_mux_format=str(data.get("default_mux_format", "mp4")),
            delete_temp_after_done=bool(data.get("delete_temp_after_done", True)),
            overwrite_existing=bool(data.get("overwrite_existing", True)),
            auto_scroll_logs=bool(data.get("auto_scroll_logs", True)),
            recent_headers=str(data.get("recent_headers", "")),
            theme=theme,
            update_source=str(
                data.get("update_source", "b01023680624-png/MediaToolkitGUI")
                or "b01023680624-png/MediaToolkitGUI"
            ),
            update_branch=str(data.get("update_branch", "main") or "main"),
            installed_commit=str(data.get("installed_commit", "")),
            clipboard_watch_enabled=bool(data.get("clipboard_watch_enabled", True)),
            clipboard_auto_import=bool(data.get("clipboard_auto_import", False)),
            local_api_enabled=bool(data.get("local_api_enabled", True)),
            local_api_port=api_port,
            local_api_token=str(data.get("local_api_token", "")),
        )


class ConfigManager:
    """Loads and saves AppConfig to a JSON file."""

    def __init__(self, config_path: Path | None = None) -> None:
        if config_path is None:
            config_path = get_default_config_dir() / "config.json"
        self.config_path = Path(config_path)
        self.config = self.load()

    def load(self) -> AppConfig:
        if not self.config_path.exists():
            return AppConfig()
        try:
            with self.config_path.open("r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                return AppConfig.from_dict(raw)
        except (OSError, ValueError, TypeError):
            pass
        return AppConfig()

    def save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with self.config_path.open("w", encoding="utf-8") as handle:
            json.dump(self.config.to_dict(), handle, indent=2)
