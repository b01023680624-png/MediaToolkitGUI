"""Stream analyzer for N_m3u8DL-RE (fetches available Video qualities, Audio tracks, and Subtitles)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from app.core.commands import DownloaderOptions


@dataclass
class StreamTrack:
    """Represents a single video, audio, or subtitle stream discovered in a manifest."""

    kind: str  # "video", "audio", "subtitle"
    index: int
    group_id: str = ""
    resolution: str = ""
    bandwidth_bps: int = 0
    codecs: str = ""
    frame_rate: str = ""
    language: str = ""
    name: str = ""
    channels: str = ""
    video_range: str = ""
    role: str = ""
    extension: str = ""

    @property
    def bandwidth_kbps(self) -> int:
        return int(round(self.bandwidth_bps / 1000.0)) if self.bandwidth_bps > 0 else 0

    @property
    def height(self) -> int:
        if "x" in self.resolution.lower():
            try:
                return int(self.resolution.lower().split("x", 1)[1])
            except ValueError:
                return 0
        return 0

    @staticmethod
    def _is_uuid_like(value: str) -> bool:
        return bool(re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value, re.IGNORECASE))

    @classmethod
    def _compact_id(cls, value: str) -> str:
        if not value:
            return ""
        if cls._is_uuid_like(value) or len(value) > 24:
            return value[:14] + "…"
        return value

    def display_label(self) -> str:
        """Human-friendly label putting key specs (resolution, language, bitrate, role) first."""
        if self.kind == "video":
            parts: list[str] = []
            if self.resolution:
                h = self.height
                tag = {2160: "4K", 1440: "1440p", 1080: "1080p", 720: "720p", 480: "480p", 360: "360p"}.get(h, "")
                parts.append(f"{self.resolution} ({tag})" if tag else self.resolution)
            else:
                parts.append(self._compact_id(self.group_id) or f"Video #{self.index + 1}")
            if self.bandwidth_kbps > 0:
                if self.bandwidth_kbps >= 1000:
                    parts.append(f"{self.bandwidth_kbps / 1000.0:.2f} Mbps")
                else:
                    parts.append(f"{self.bandwidth_kbps} Kbps")
            if self.frame_rate and self.frame_rate not in ("0", "0.0"):
                parts.append(f"{self.frame_rate} fps")
            if self.video_range and self.video_range.upper() not in ("SDR", ""):
                parts.append(self.video_range)
            if self.codecs:
                parts.append(self.codecs.split(".")[0])
            return "  •  ".join(parts)

        if self.kind == "audio":
            parts = []
            has_human_name = bool(self.name or self.language)
            if has_human_name:
                primary = self.name or self.language
                if self.name and self.language and self.language.lower() not in self.name.lower():
                    primary = f"{self.name} ({self.language})"
                parts.append(primary)
                if self.group_id and not self._is_uuid_like(self.group_id) and self.group_id.lower() not in primary.lower():
                    parts.append(self.group_id)
            if self.bandwidth_kbps > 0:
                parts.append(f"{self.bandwidth_kbps} Kbps")
            if self.channels:
                parts.append(f"{self.channels}ch")
            if self.codecs:
                parts.append(self.codecs.split(".")[0])
            if self.role and self.role.lower() not in ("main", ""):
                parts.append(self.role)
            if not has_human_name and self.group_id:
                parts.append(self._compact_id(self.group_id))
            if not parts:
                parts.append(f"Audio #{self.index + 1}")
            return "  •  ".join(parts)

        # Subtitle
        parts = []
        primary = self.name or self.language or self._compact_id(self.group_id) or f"Subtitle #{self.index + 1}"
        if self.name and self.language and self.language.lower() not in self.name.lower():
            primary = f"{self.name} ({self.language})"
        parts.append(primary)
        if self.role and self.role.lower() not in ("subtitle", "main", ""):
            parts.append(self.role)
        if self.extension:
            parts.append(self.extension.upper())
        if self.group_id and not self._is_uuid_like(self.group_id) and self.group_id.lower() not in primary.lower():
            parts.append(self.group_id)
        return "  •  ".join(parts)

    def detail_summary_line(self) -> str:
        """Full untruncated single-line metadata summary for the selected track inspector strip."""
        fields: list[str] = []
        if self.resolution:
            fields.append(f"Res: {self.resolution}")
        if self.name:
            fields.append(f"Name: {self.name}")
        if self.language:
            fields.append(f"Lang: {self.language}")
        if self.bandwidth_kbps > 0:
            bw = (
                f"{self.bandwidth_kbps / 1000.0:.2f} Mbps"
                if self.bandwidth_kbps >= 1000
                else f"{self.bandwidth_kbps} Kbps"
            )
            fields.append(f"Bitrate: {bw}")
        if self.channels:
            fields.append(f"Channels: {self.channels}ch")
        if self.frame_rate and self.frame_rate not in ("0", "0.0"):
            fields.append(f"FPS: {self.frame_rate}")
        if self.video_range:
            fields.append(f"Range: {self.video_range}")
        if self.codecs:
            fields.append(f"Codec: {self.codecs}")
        if self.role:
            fields.append(f"Role: {self.role}")
        if self.extension:
            fields.append(f"Format: {self.extension.upper()}")
        if self.group_id:
            fields.append(f"ID: {self.group_id}")
        return "   |   ".join(fields) if fields else self.display_label()

    def detail_tooltip(self) -> str:
        """Multi-line tooltip displaying every available stream property without truncation."""
        rows: list[str] = [f"Type: {self.kind.capitalize()}"]
        if self.resolution:
            rows.append(f"Resolution: {self.resolution}")
        if self.name:
            rows.append(f"Name: {self.name}")
        if self.language:
            rows.append(f"Language: {self.language}")
        if self.bandwidth_kbps > 0:
            bw = (
                f"{self.bandwidth_kbps / 1000.0:.2f} Mbps ({self.bandwidth_kbps} Kbps)"
                if self.bandwidth_kbps >= 1000
                else f"{self.bandwidth_kbps} Kbps"
            )
            rows.append(f"Bitrate: {bw}")
        if self.channels:
            rows.append(f"Channels: {self.channels}")
        if self.frame_rate and self.frame_rate not in ("0", "0.0"):
            rows.append(f"Frame Rate: {self.frame_rate} fps")
        if self.video_range:
            rows.append(f"Video Range: {self.video_range}")
        if self.codecs:
            rows.append(f"Codec: {self.codecs}")
        if self.role:
            rows.append(f"Role: {self.role}")
        if self.extension:
            rows.append(f"Format: {self.extension.upper()}")
        if self.group_id:
            rows.append(f"Stream ID: {self.group_id}")
        return "\n".join(rows)


@dataclass
class StreamProbeResult:
    """All discovered streams from probing a manifest with N_m3u8DL-RE."""

    videos: list[StreamTrack] = field(default_factory=list)
    audios: list[StreamTrack] = field(default_factory=list)
    subtitles: list[StreamTrack] = field(default_factory=list)
    raw_output: str = ""


def _clean_str(val: object) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() == "none" else s


def parse_meta_json(raw_items: list[dict]) -> StreamProbeResult:
    """Convert N_m3u8DL-RE meta.json array into sorted Video, Audio, and Subtitle lists."""
    videos: list[StreamTrack] = []
    audios: list[StreamTrack] = []
    subtitles: list[StreamTrack] = []

    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        media_type = _clean_str(item.get("MediaType")).upper()
        bw_raw = item.get("Bandwidth")
        try:
            bw = int(bw_raw) if bw_raw is not None else 0
        except (TypeError, ValueError):
            bw = 0

        if media_type == "AUDIO":
            kind = "audio"
        elif media_type in ("SUBTITLES", "SUBTITLE", "CLOSED-CAPTIONS"):
            kind = "subtitle"
        else:
            kind = "video"

        track = StreamTrack(
            kind=kind,
            index=idx,
            group_id=_clean_str(item.get("GroupId")),
            resolution=_clean_str(item.get("Resolution")),
            bandwidth_bps=bw,
            codecs=_clean_str(item.get("Codecs")),
            frame_rate=_clean_str(item.get("FrameRate")),
            language=_clean_str(item.get("Language")),
            name=_clean_str(item.get("Name")),
            channels=_clean_str(item.get("Channels")),
            video_range=_clean_str(item.get("VideoRange")),
            role=_clean_str(item.get("Role")),
            extension=_clean_str(item.get("Extension")),
        )
        if kind == "video":
            videos.append(track)
        elif kind == "audio":
            audios.append(track)
        else:
            subtitles.append(track)

    # Sort videos highest quality first (resolution height, then bandwidth)
    videos.sort(key=lambda t: (t.height, t.bandwidth_bps), reverse=True)
    # Sort audio by bandwidth descending, then language/name
    audios.sort(key=lambda t: (-t.bandwidth_bps, t.language.lower(), t.name.lower()))
    subtitles.sort(key=lambda t: (t.language.lower(), t.name.lower()))

    return StreamProbeResult(videos=videos, audios=audios, subtitles=subtitles)


def _escape_regex(value: str) -> str:
    return re.escape(value)


def _unique_ids(tracks: list[StreamTrack]) -> bool:
    ids = [t.group_id for t in tracks]
    return bool(ids) and all(ids) and len(set(ids)) == len(ids)


def build_video_selector(
    selected: StreamTrack | None, all_videos: list[StreamTrack]
) -> tuple[str, str]:
    """Return (select_video, drop_video) filter expressions for N_m3u8DL-RE."""
    if not all_videos:
        return "", ""
    if selected is None:
        return "", "all"
    if len(all_videos) == 1:
        return "best", ""

    if _unique_ids(all_videos) and selected.group_id:
        return f"id=^{_escape_regex(selected.group_id)}$:for=best", ""

    clauses: list[str] = []
    if selected.resolution:
        clauses.append(f"res=^{_escape_regex(selected.resolution)}$")
    if selected.codecs:
        clauses.append(f"codecs=^{_escape_regex(selected.codecs)}$")
    if selected.bandwidth_kbps > 0:
        lo = max(0, selected.bandwidth_kbps - 2)
        hi = selected.bandwidth_kbps + 2
        clauses.append(f"bwMin={lo}:bwMax={hi}")
    if selected.frame_rate and selected.frame_rate not in ("0", "0.0"):
        clauses.append(f"frame=^{_escape_regex(selected.frame_rate)}$")
    clauses.append("for=best")
    return ":".join(clauses), ""


def build_multi_track_selector(
    selected: list[StreamTrack], all_tracks: list[StreamTrack]
) -> tuple[str, str]:
    """Return (select_expr, drop_expr) for Audio or Subtitle multi-selection."""
    if not all_tracks:
        return "", ""
    if not selected:
        return "", "all"
    if len(selected) == len(all_tracks):
        return "all", ""

    # 1. If GroupIds uniquely identify tracks (standard for DASH), match exact IDs
    if _unique_ids(all_tracks):
        joined = "|".join(_escape_regex(t.group_id) for t in selected)
        return f"id=^({joined})$:for=all", ""

    # 2. If Names uniquely distinguish selected from unselected (common in HLS)
    sel_names = [t.name for t in selected]
    all_names = [t.name for t in all_tracks]
    if all(sel_names) and len(set(all_names)) == len(all_names):
        joined = "|".join(_escape_regex(n) for n in sel_names)
        return f"name=^({joined})$:for=all", ""

    # 3. Otherwise match by language codes (+ name if available)
    langs = list(dict.fromkeys(t.language for t in selected if t.language))
    names = list(dict.fromkeys(t.name for t in selected if t.name))
    clauses: list[str] = []
    if langs:
        clauses.append(f"lang=^({'|'.join(_escape_regex(l) for l in langs)})$")
    if names:
        clauses.append(f"name=^({'|'.join(_escape_regex(n) for n in names)})$")
    if not clauses:
        return "all", ""
    clauses.append("for=all")
    return ":".join(clauses), ""


def probe_streams(
    executable: str,
    options: DownloaderOptions,
    timeout: float = 35.0,
) -> StreamProbeResult:
    """Invoke N_m3u8DL-RE with --skip-download --write-meta-json to list all available streams."""
    from app.core.parser import parse_pasted_command

    source = options.input_source.strip()
    if not source:
        raise ValueError("Paste a stream URL or N_m3u8DL-RE command first.")

    headers = list(options.headers)
    proxy_url = options.proxy_url.strip()

    parsed = parse_pasted_command(source)
    if parsed.detected and parsed.url:
        source = parsed.url
        for h in parsed.headers:
            if h not in headers:
                headers.append(h)
        if not proxy_url and parsed.proxy_url:
            proxy_url = parsed.proxy_url

    program = executable.strip() or "N_m3u8DL-RE"

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    with tempfile.TemporaryDirectory(prefix="mtk_probe_") as tmp:
        tmp_dir = Path(tmp) / "tmp"
        save_dir = Path(tmp) / "out"
        tmp_dir.mkdir()
        save_dir.mkdir()

        args: list[str] = [
            source,
            "--tmp-dir",
            str(tmp_dir),
            "--save-dir",
            str(save_dir),
            "--save-name",
            "probe",
            "--skip-download",
            "--auto-select",
            "--write-meta-json",
            "--no-log",
        ]
        for h in headers:
            if h.strip():
                args.extend(["-H", h.strip()])
        if proxy_url:
            args.extend(["--custom-proxy", proxy_url])
        elif not options.use_system_proxy:
            args.extend(["--use-system-proxy", "false"])

        proc = subprocess.run(
            [program, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        combined = "\n".join(p for p in (proc.stdout, proc.stderr) if p).strip()

        meta_files = list(tmp_dir.rglob("meta.json"))
        if meta_files:
            # Prefer the first/largest meta.json containing all discovered streams
            best_items: list[dict] = []
            for mf in meta_files:
                try:
                    data = json.loads(mf.read_text(encoding="utf-8-sig"))
                    if isinstance(data, list) and len(data) > len(best_items):
                        best_items = data
                except (OSError, ValueError):
                    continue
            if best_items:
                res = parse_meta_json(best_items)
                res.raw_output = combined
                return res

        if proc.returncode != 0:
            # Extract the most helpful error line
            err_lines = [
                ln.strip()
                for ln in combined.splitlines()
                if any(k in ln.lower() for k in ("error", "exception", "failed", "403", "404"))
            ]
            msg = err_lines[0] if err_lines else f"N_m3u8DL-RE exited with code {proc.returncode}"
            raise RuntimeError(msg)

        raise RuntimeError("No streams could be parsed from this URL.")
