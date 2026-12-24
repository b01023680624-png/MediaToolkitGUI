"""Stateful track-by-track resumable download plan, persistence, and FFmpeg final muxing."""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.commands import DownloaderOptions, build_n_m3u8dl_command
from app.core.parser import parse_pasted_command
from app.core.streams import (
    StreamProbeResult,
    StreamTrack,
    build_multi_track_selector,
    build_video_selector,
)


@dataclass
class TrackTask:
    """One downloadable element (Video, an Audio track, a Subtitle track, or combined stream)."""

    track_id: str
    kind: str  # "video" | "audio" | "subtitle" | "all"
    label: str
    select_expr: str = ""
    drop_video: str = ""
    drop_audio: str = ""
    drop_subtitle: str = ""
    language: str = ""
    tmp_save_name: str = ""
    status: str = "pending"  # "pending" | "running" | "completed" | "failed"
    progress: float = 0.0
    saved_file: str = ""
    error: str = ""

    def has_valid_saved_file(self) -> bool:
        if self.status != "completed" or not self.saved_file:
            return False
        p = Path(self.saved_file)
        return p.is_file() and p.stat().st_size > 0


@dataclass
class DownloadPlan:
    """Persistent multi-track download blueprint stored inside a job's workspace."""

    job_id: str
    workspace_dir: str
    save_dir: str
    save_name: str
    mux_enabled: bool
    mux_format: str
    n_m3u8dl_path: str
    ffmpeg_path: str
    mp4decrypt_path: str
    options: DownloaderOptions
    tracks: list[TrackTask] = field(default_factory=list)
    keep_tracks_after_mux: bool = False
    final_output_path: str = ""
    mux_status: str = "pending"  # "pending" | "running" | "completed" | "failed"

    @property
    def tmp_dir(self) -> Path:
        return Path(self.workspace_dir) / "tmp"

    @property
    def tracks_dir(self) -> Path:
        return Path(self.workspace_dir) / "tracks"

    @property
    def state_file(self) -> Path:
        return Path(self.workspace_dir) / "state.json"

    def ensure_dirs(self) -> None:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.tracks_dir.mkdir(parents=True, exist_ok=True)
        Path(self.save_dir).mkdir(parents=True, exist_ok=True)

    def completed_tracks(self) -> list[TrackTask]:
        return [t for t in self.tracks if t.has_valid_saved_file()]

    def next_incomplete_track(self) -> TrackTask | None:
        for t in self.tracks:
            if not t.has_valid_saved_file():
                return t
        return None

    def overall_progress(self) -> float:
        if not self.tracks:
            return 0.0
        total_weight = len(self.tracks) + (1 if self.mux_enabled else 0)
        done_weight = 0.0
        for t in self.tracks:
            if t.has_valid_saved_file():
                done_weight += 1.0
            elif t.progress > 0:
                done_weight += min(100.0, t.progress) / 100.0
        if self.mux_enabled and self.mux_status == "completed":
            done_weight += 1.0
        return max(0.0, min(100.0, (done_weight / total_weight) * 100.0))

    def track_summary_text(self) -> str:
        """Compact single-line per-track checklist summary."""
        icons = {
            "completed": "✓",
            "running": "⟳",
            "failed": "✕",
            "pending": "○",
        }
        parts = []
        for t in self.tracks:
            st = "completed" if t.has_valid_saved_file() else t.status
            icon = icons.get(st, "○")
            if st == "running" and t.progress > 0:
                parts.append(f"{icon} {t.label} ({t.progress:.0f}%)")
            else:
                parts.append(f"{icon} {t.label}")
        if self.mux_enabled and len(self.tracks) > 1:
            m_icon = icons.get(self.mux_status, "○")
            parts.append(f"{m_icon} Mux {self.mux_format.upper()}")
        return "   •   ".join(parts)

    def update_source_from_text(self, raw_text: str) -> str:
        """Refresh URL/headers/keys (e.g. after a token expires) while preserving all saved tracks & segments."""
        cleaned = raw_text.strip()
        if not cleaned:
            raise ValueError("Enter a new stream URL or N_m3u8DL-RE / curl command.")

        parsed = parse_pasted_command(cleaned)
        if parsed.detected and parsed.url:
            self.options.input_source = parsed.url
            if parsed.headers:
                self.options.headers = parsed.headers
            if parsed.keys:
                self.options.keys = parsed.keys
            if parsed.proxy_url:
                self.options.proxy_url = parsed.proxy_url
            summary = parsed.summary()
        else:
            self.options.input_source = cleaned
            summary = "URL"

        # Reset failed track statuses to pending so Resume retries them cleanly
        for t in self.tracks:
            if not t.has_valid_saved_file():
                t.status = "pending"
                t.error = ""
        self.save_state()
        return summary

    def save_state(self) -> None:
        self.ensure_dirs()
        with self.state_file.open("w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)

    def cleanup_workspace(self) -> None:
        ws = Path(self.workspace_dir)
        if ws.exists() and not self.keep_tracks_after_mux:
            shutil.rmtree(ws, ignore_errors=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "workspace_dir": self.workspace_dir,
            "save_dir": self.save_dir,
            "save_name": self.save_name,
            "mux_enabled": self.mux_enabled,
            "mux_format": self.mux_format,
            "n_m3u8dl_path": self.n_m3u8dl_path,
            "ffmpeg_path": self.ffmpeg_path,
            "mp4decrypt_path": self.mp4decrypt_path,
            "options": asdict(self.options),
            "tracks": [asdict(t) for t in self.tracks],
            "keep_tracks_after_mux": self.keep_tracks_after_mux,
            "final_output_path": self.final_output_path,
            "mux_status": self.mux_status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DownloadPlan":
        opt_raw = data.get("options", {})
        opts = DownloaderOptions(
            input_source=str(opt_raw.get("input_source", "")),
            save_dir=str(opt_raw.get("save_dir", "")),
            tmp_dir=str(opt_raw.get("tmp_dir", "")),
            save_name=str(opt_raw.get("save_name", "")),
            headers=list(opt_raw.get("headers", [])),
            thread_count=int(opt_raw.get("thread_count", 8)),
            retry_count=int(opt_raw.get("retry_count", 3)),
            max_speed=str(opt_raw.get("max_speed", "")),
            proxy_url=str(opt_raw.get("proxy_url", "")),
            use_system_proxy=bool(opt_raw.get("use_system_proxy", True)),
            auto_select=bool(opt_raw.get("auto_select", True)),
            select_video=str(opt_raw.get("select_video", "")),
            select_audio=str(opt_raw.get("select_audio", "")),
            select_subtitle=str(opt_raw.get("select_subtitle", "")),
            drop_video=str(opt_raw.get("drop_video", "")),
            drop_audio=str(opt_raw.get("drop_audio", "")),
            drop_subtitle=str(opt_raw.get("drop_subtitle", "")),
            keys=list(opt_raw.get("keys", [])),
            key_text_file=str(opt_raw.get("key_text_file", "")),
            decryption_engine=str(opt_raw.get("decryption_engine", "MP4DECRYPT")),
            mp4decrypt_path=str(opt_raw.get("mp4decrypt_path", "")),
            ffmpeg_path=str(opt_raw.get("ffmpeg_path", "")),
            mux_enabled=bool(opt_raw.get("mux_enabled", True)),
            mux_format=str(opt_raw.get("mux_format", "mp4")),
            muxer=str(opt_raw.get("muxer", "ffmpeg")),
            keep_temp_after_mux=bool(opt_raw.get("keep_temp_after_mux", False)),
            del_after_done=bool(opt_raw.get("del_after_done", True)),
            sub_format=str(opt_raw.get("sub_format", "SRT")),
            live_real_time_merge=bool(opt_raw.get("live_real_time_merge", False)),
            live_record_limit=str(opt_raw.get("live_record_limit", "")),
            no_date_info=bool(opt_raw.get("no_date_info", True)),
            extra_args=str(opt_raw.get("extra_args", "")),
        )
        tracks: list[TrackTask] = []
        for t in data.get("tracks", []):
            task = TrackTask(
                track_id=str(t.get("track_id", "")),
                kind=str(t.get("kind", "all")),
                label=str(t.get("label", "Stream")),
                select_expr=str(t.get("select_expr", "")),
                drop_video=str(t.get("drop_video", "")),
                drop_audio=str(t.get("drop_audio", "")),
                drop_subtitle=str(t.get("drop_subtitle", "")),
                language=str(t.get("language", "")),
                tmp_save_name=str(t.get("tmp_save_name", "")),
                status=str(t.get("status", "pending")),
                progress=float(t.get("progress", 0.0)),
                saved_file=str(t.get("saved_file", "")),
                error=str(t.get("error", "")),
            )
            # Re-verify saved file actually exists on disk
            if task.status == "completed" and not task.has_valid_saved_file():
                task.status = "pending"
                task.saved_file = ""
            elif task.status == "running":
                task.status = "pending"
            tracks.append(task)

        return cls(
            job_id=str(data.get("job_id", uuid.uuid4().hex[:8])),
            workspace_dir=str(data.get("workspace_dir", "")),
            save_dir=str(data.get("save_dir", "")),
            save_name=str(data.get("save_name", "stream")),
            mux_enabled=bool(data.get("mux_enabled", True)),
            mux_format=str(data.get("mux_format", "mp4")),
            n_m3u8dl_path=str(data.get("n_m3u8dl_path", "N_m3u8DL-RE")),
            ffmpeg_path=str(data.get("ffmpeg_path", "ffmpeg")),
            mp4decrypt_path=str(data.get("mp4decrypt_path", "")),
            options=opts,
            tracks=tracks,
            keep_tracks_after_mux=bool(data.get("keep_tracks_after_mux", False)),
            final_output_path=str(data.get("final_output_path", "")),
            mux_status=str(data.get("mux_status", "pending")),
        )


def create_download_plan(
    options: DownloaderOptions,
    n_m3u8dl_path: str,
    ffmpeg_path: str,
    mp4decrypt_path: str,
    probed: StreamProbeResult | None = None,
    selected_video: StreamTrack | None = None,
    selected_audios: list[StreamTrack] | None = None,
    selected_subtitles: list[StreamTrack] | None = None,
    job_id: str | None = None,
) -> DownloadPlan:
    """Build a track-aware DownloadPlan with a dedicated persistent workspace."""
    jid = job_id or uuid.uuid4().hex[:8]
    save_dir = options.save_dir.strip() or str(Path.home() / "Downloads" / "MediaToolkit")
    save_name = options.save_name.strip()
    if not save_name:
        url_stem = Path(options.input_source.split("?")[0]).stem or "stream"
        safe_stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in url_stem)[:32]
        save_name = f"{safe_stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    workspace_dir = str(Path(save_dir) / ".mtk_jobs" / jid)

    tracks: list[TrackTask] = []
    use_per_track = (
        probed is not None
        and (len(probed.audios) > 0 or len(probed.subtitles) > 0)
        and not options.live_real_time_merge
    )

    if use_per_track and probed is not None:
        if selected_video is not None and probed.videos:
            sv, _ = build_video_selector(selected_video, probed.videos)
            res_tag = selected_video.resolution or "Video"
            tracks.append(
                TrackTask(
                    track_id="video",
                    kind="video",
                    label=f"Video ({res_tag})",
                    select_expr=sv,
                    drop_audio="all",
                    drop_subtitle="all",
                    tmp_save_name="track_video",
                )
            )

        for idx, aud in enumerate(selected_audios or []):
            sa, _ = build_multi_track_selector([aud], probed.audios)
            short = aud.name or aud.language or f"#{idx + 1}"
            tracks.append(
                TrackTask(
                    track_id=f"audio_{idx}",
                    kind="audio",
                    label=f"Audio ({short})",
                    select_expr=sa,
                    drop_video="all",
                    drop_subtitle="all",
                    language=aud.language,
                    tmp_save_name=f"track_audio_{idx}",
                )
            )

        for idx, sub in enumerate(selected_subtitles or []):
            ss, _ = build_multi_track_selector([sub], probed.subtitles)
            short = sub.name or sub.language or f"#{idx + 1}"
            tracks.append(
                TrackTask(
                    track_id=f"sub_{idx}",
                    kind="subtitle",
                    label=f"Sub ({short})",
                    select_expr=ss,
                    drop_video="all",
                    drop_audio="all",
                    language=sub.language,
                    tmp_save_name=f"track_sub_{idx}",
                )
            )

    if not tracks:
        # Single-stage resumable download (e.g. single-variant HLS or user skipped probing)
        tracks.append(
            TrackTask(
                track_id="stream",
                kind="all",
                label="Stream",
                select_expr="",
                tmp_save_name=save_name,
            )
        )

    plan = DownloadPlan(
        job_id=jid,
        workspace_dir=workspace_dir,
        save_dir=save_dir,
        save_name=save_name,
        mux_enabled=options.mux_enabled,
        mux_format=options.mux_format,
        n_m3u8dl_path=n_m3u8dl_path or "N_m3u8DL-RE",
        ffmpeg_path=ffmpeg_path or "ffmpeg",
        mp4decrypt_path=mp4decrypt_path,
        options=options,
        tracks=tracks,
        keep_tracks_after_mux=options.keep_temp_after_mux,
    )
    plan.save_state()
    return plan


def build_track_download_command(plan: DownloadPlan, track: TrackTask) -> tuple[str, list[str]]:
    """Build the N_m3u8DL-RE CLI command for a single TrackTask inside the plan's workspace."""
    base = plan.options
    plan.ensure_dirs()

    is_single_all = track.kind == "all" and len(plan.tracks) == 1

    opts = DownloaderOptions(
        input_source=base.input_source,
        save_dir=plan.save_dir if is_single_all else str(plan.tracks_dir),
        tmp_dir=str(plan.tmp_dir),
        save_name=plan.save_name if is_single_all else track.tmp_save_name,
        headers=list(base.headers),
        thread_count=base.thread_count,
        retry_count=base.retry_count,
        max_speed=base.max_speed,
        proxy_url=base.proxy_url,
        use_system_proxy=base.use_system_proxy,
        auto_select=base.auto_select if is_single_all else False,
        select_video=track.select_expr if track.kind == "video" else (base.select_video if is_single_all else ""),
        select_audio=track.select_expr if track.kind == "audio" else (base.select_audio if is_single_all else ""),
        select_subtitle=track.select_expr if track.kind == "subtitle" else (base.select_subtitle if is_single_all else ""),
        drop_video=track.drop_video if not is_single_all else base.drop_video,
        drop_audio=track.drop_audio if not is_single_all else base.drop_audio,
        drop_subtitle=track.drop_subtitle if not is_single_all else base.drop_subtitle,
        keys=list(base.keys),
        key_text_file=base.key_text_file,
        decryption_engine=base.decryption_engine,
        mp4decrypt_path=plan.mp4decrypt_path,
        ffmpeg_path=plan.ffmpeg_path,
        # Only let N_m3u8DL-RE mux directly if we're in single-stage combined mode;
        # in multi-track mode our pipeline muxes all completed tracks with FFmpeg at the end!
        mux_enabled=plan.mux_enabled if is_single_all else False,
        mux_format=plan.mux_format,
        muxer=base.muxer,
        keep_temp_after_mux=base.keep_temp_after_mux,
        # CRITICAL: Always keep raw segments until our QueueManager verifies merge + mp4decrypt
        # completely succeeded. Otherwise N_m3u8DL-RE deletes segments right after binary merge
        # (before mp4decrypt finishes), causing Resume to re-download from 0% if paused mid-decrypt!
        del_after_done=False,
        sub_format=base.sub_format,
        live_real_time_merge=base.live_real_time_merge,
        live_record_limit=base.live_record_limit,
        no_date_info=base.no_date_info,
        extra_args=base.extra_args,
    )
    return build_n_m3u8dl_command(plan.n_m3u8dl_path, opts)


def find_completed_track_file(plan: DownloadPlan, track: TrackTask) -> Path | None:
    """Locate the finished media/subtitle file produced by N_m3u8DL-RE for this track."""
    is_single_all = track.kind == "all" and len(plan.tracks) == 1
    search_dir = Path(plan.save_dir) if is_single_all else plan.tracks_dir
    prefix = plan.save_name if is_single_all else track.tmp_save_name

    if not search_dir.is_dir():
        return None

    candidates: list[Path] = []
    for p in search_dir.iterdir():
        if not p.is_file() or p.stat().st_size <= 0:
            continue
        if p.name.startswith(prefix) and not p.name.endswith((".json", ".log", ".tmp", ".part")):
            candidates.append(p)

    if not candidates:
        return None
    # Prefer the largest matching file (e.g. muxed mp4/mkv or merged track)
    candidates.sort(key=lambda f: f.stat().st_size, reverse=True)
    return candidates[0]


def cleanup_track_tmp(plan: DownloadPlan, track: TrackTask) -> None:
    """Safely delete a track's raw segment directory ONLY after merge & decryption succeeded."""
    is_single_all = track.kind == "all" and len(plan.tracks) == 1
    folder_name = plan.save_name if is_single_all else track.tmp_save_name
    tmp_track_dir = plan.tmp_dir / folder_name
    if tmp_track_dir.is_dir():
        shutil.rmtree(tmp_track_dir, ignore_errors=True)


def remove_incomplete_track_outputs(plan: DownloadPlan, track: TrackTask) -> None:
    """Remove any partial/unverified output in tracks/ before re-running an incomplete track (keeps tmp/ segments!)."""
    is_single_all = track.kind == "all" and len(plan.tracks) == 1
    if is_single_all or not plan.tracks_dir.is_dir():
        return
    prefix = track.tmp_save_name
    for p in plan.tracks_dir.iterdir():
        if p.is_file() and p.name.startswith(prefix):
            try:
                p.unlink()
            except OSError:
                pass


def stage_logs_indicate_failure(lines: list[str]) -> str:
    """Detect N_m3u8DL-RE failure messages even when the process exits with code 0."""
    for raw in reversed(lines):
        low = raw.lower()
        if "segment count check not pass" in low:
            return raw.strip()
        if "error: failed" in low or "error : failed" in low:
            return "Download or decryption failed"
        if "decrypt" in low and ("fail" in low or "error" in low):
            return raw.strip()
    return ""


def track_has_leftover_failed_tmp(plan: DownloadPlan, track: TrackTask) -> bool:
    """Check if N_m3u8DL-RE left an uncleaned segment directory behind (signaling incomplete segments)."""
    is_single_all = track.kind == "all" and len(plan.tracks) == 1
    folder_name = plan.save_name if is_single_all else track.tmp_save_name
    tmp_track_dir = plan.tmp_dir / folder_name
    if not tmp_track_dir.is_dir():
        return False
    # If segment subdirectories (e.g. 0_vid / 1_aud) still exist with segment files, download was incomplete!
    for child in tmp_track_dir.iterdir():
        if child.is_dir():
            return True
    return False


def build_final_mux_command(plan: DownloadPlan, tracks_to_mux: list[TrackTask] | None = None) -> tuple[str, list[str], Path]:
    """Build the FFmpeg command to losslessly mux all completed tracks into the final output file."""
    selected = tracks_to_mux if tracks_to_mux is not None else plan.completed_tracks()
    if not selected:
        raise ValueError("No completed tracks are available to mux yet.")

    fmt = plan.mux_format.lower() if plan.mux_format.lower() in ("mp4", "mkv") else "mp4"
    final_path = Path(plan.save_dir) / f"{plan.save_name}.{fmt}"
    final_path.parent.mkdir(parents=True, exist_ok=True)

    args: list[str] = ["-hide_banner", "-y"]
    maps: list[str] = []
    meta_args: list[str] = []

    video_idx = 0
    audio_idx = 0
    sub_idx = 0

    for idx, track in enumerate(selected):
        args.extend(["-i", track.saved_file])
        if track.kind == "video":
            maps.extend(["-map", f"{idx}:v:0?"])
            video_idx += 1
        elif track.kind == "audio":
            maps.extend(["-map", f"{idx}:a:0?"])
            if track.language:
                meta_args.extend([f"-metadata:s:a:{audio_idx}", f"language={track.language}"])
            audio_idx += 1
        elif track.kind == "subtitle":
            maps.extend(["-map", f"{idx}:s:0?"])
            if track.language:
                meta_args.extend([f"-metadata:s:s:{sub_idx}", f"language={track.language}"])
            sub_idx += 1
        else:
            maps.extend(["-map", f"{idx}"])

    args.extend(maps)
    args.extend(["-c:v", "copy", "-c:a", "copy"])
    if sub_idx > 0:
        args.extend(["-c:s", "mov_text" if fmt == "mp4" else "copy"])
    args.extend(meta_args)
    if fmt == "mp4":
        args.extend(["-movflags", "+faststart"])
    args.append(str(final_path))
    return plan.ffmpeg_path or "ffmpeg", args, final_path
