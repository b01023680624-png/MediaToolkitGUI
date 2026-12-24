"""Command-line argument builders for N_m3u8DL-RE, FFmpeg, FFprobe, and mp4decrypt."""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(name: str, fallback: str = "stream") -> str:
    """Make an output filename stem safe on Windows, macOS, and Linux.

    Critically strips colons (:) and other reserved characters so Windows NTFS
    never writes the video into a hidden Alternate Data Stream (leaving a 0 KB file).
    """
    cleaned = name.strip()
    if not cleaned:
        return fallback
    # Turn "Title: Subtitle" into readable "Title - Subtitle" before stripping remaining illegal chars
    cleaned = re.sub(r"\s*:\s*", " - ", cleaned)
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" .")
    if not cleaned:
        return fallback
    if cleaned.upper() in _WIN_RESERVED_NAMES:
        cleaned = f"{cleaned}_"
    return cleaned[:180]


def format_command(executable: str, args: Sequence[str]) -> str:
    """Render an executable and argument list as a readable native shell command string."""
    parts = [p for p in (executable, *args) if p is not None]
    if sys.platform == "win32":
        return subprocess.list2cmdline(parts)
    return " ".join(shlex.quote(p) for p in parts)


def parse_extra_args(raw: str) -> list[str]:
    """Safely split optional extra CLI arguments."""
    cleaned = raw.strip()
    if not cleaned:
        return []
    try:
        return shlex.split(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid extra arguments syntax: {exc}") from exc


def parse_lines(raw: str) -> list[str]:
    """Return non-empty trimmed lines, ignoring comment lines starting with #."""
    lines: list[str] = []
    for line in raw.splitlines():
        item = line.strip()
        if item and not item.startswith("#"):
            lines.append(item)
    return lines


@dataclass
class DownloaderOptions:
    """Parameters for building an N_m3u8DL-RE command."""

    input_source: str
    save_dir: str = ""
    tmp_dir: str = ""
    save_name: str = ""
    headers: list[str] = field(default_factory=list)
    thread_count: int = 8
    retry_count: int = 3
    max_speed: str = ""
    proxy_url: str = ""
    use_system_proxy: bool = True
    auto_select: bool = True
    select_video: str = ""
    select_audio: str = ""
    select_subtitle: str = ""
    drop_video: str = ""
    drop_audio: str = ""
    drop_subtitle: str = ""
    keys: list[str] = field(default_factory=list)
    key_text_file: str = ""
    decryption_engine: str = "MP4DECRYPT"
    mp4decrypt_path: str = ""
    ffmpeg_path: str = ""
    mux_enabled: bool = True
    mux_format: str = "mp4"
    muxer: str = "ffmpeg"
    keep_temp_after_mux: bool = False
    del_after_done: bool = True
    sub_format: str = "SRT"
    live_real_time_merge: bool = False
    live_record_limit: str = ""
    no_date_info: bool = True
    extra_args: str = ""


def build_n_m3u8dl_command(
    executable: str, options: DownloaderOptions
) -> tuple[str, list[str]]:
    """Validate options and build the (program, args) tuple for N_m3u8DL-RE."""
    from app.core.parser import parse_pasted_command

    source = options.input_source.strip()
    if not source:
        raise ValueError("Input URL or local manifest path is required.")

    headers = list(options.headers)
    keys = list(options.keys)
    save_name = options.save_name.strip()
    save_dir = options.save_dir.strip()
    mux_format = options.mux_format
    select_video = options.select_video.strip()
    select_audio = options.select_audio.strip()
    select_subtitle = options.select_subtitle.strip()
    proxy_url = options.proxy_url.strip()
    extra_tokens: list[str] = []

    parsed = parse_pasted_command(source)
    if parsed.detected and parsed.url:
        source = parsed.url
        for h in parsed.headers:
            if h not in headers:
                headers.append(h)
        for k in parsed.keys:
            if k not in keys:
                keys.append(k)
        if not save_name and parsed.save_name:
            save_name = parsed.save_name
        if not save_dir and parsed.save_dir:
            save_dir = parsed.save_dir
        if parsed.mux_format:
            mux_format = parsed.mux_format
        if not select_video and parsed.select_video:
            select_video = parsed.select_video
        if not select_audio and parsed.select_audio:
            select_audio = parsed.select_audio
        if not select_subtitle and parsed.select_subtitle:
            select_subtitle = parsed.select_subtitle
        if not proxy_url and parsed.proxy_url:
            proxy_url = parsed.proxy_url
        extra_tokens.extend(parsed.extra_args)

    program = executable.strip() or "N_m3u8DL-RE"
    args: list[str] = [source]

    if save_dir:
        args.extend(["--save-dir", save_dir])
    if options.tmp_dir.strip():
        args.extend(["--tmp-dir", options.tmp_dir.strip()])
    if save_name:
        args.extend(["--save-name", sanitize_filename(save_name)])

    for header in headers:
        h = header.strip()
        if h:
            args.extend(["-H", h])

    if options.thread_count > 0:
        args.extend(["--thread-count", str(options.thread_count)])
    if options.retry_count >= 0:
        args.extend(["--download-retry-count", str(options.retry_count)])
    if options.max_speed.strip():
        args.extend(["--max-speed", options.max_speed.strip()])

    if proxy_url:
        args.extend(["--custom-proxy", proxy_url])
    elif not options.use_system_proxy:
        args.extend(["--use-system-proxy", "false"])

    if options.auto_select:
        args.append("--auto-select")
    if select_video:
        args.extend(["-sv", select_video])
    if select_audio:
        args.extend(["-sa", select_audio])
    if select_subtitle:
        args.extend(["-ss", select_subtitle])
    if options.drop_video.strip():
        args.extend(["-dv", options.drop_video.strip()])
    if options.drop_audio.strip():
        args.extend(["-da", options.drop_audio.strip()])
    if options.drop_subtitle.strip():
        args.extend(["-ds", options.drop_subtitle.strip()])

    clean_keys = [k.strip() for k in keys if k.strip()]
    for key in clean_keys:
        args.extend(["--key", key])
    if options.key_text_file.strip():
        args.extend(["--key-text-file", options.key_text_file.strip()])

    if clean_keys or options.key_text_file.strip():
        if options.decryption_engine:
            args.extend(["--decryption-engine", options.decryption_engine])
        if (
            options.decryption_engine == "MP4DECRYPT"
            and options.mp4decrypt_path.strip()
        ):
            args.extend(["--decryption-binary-path", options.mp4decrypt_path.strip()])

    if options.ffmpeg_path.strip():
        args.extend(["--ffmpeg-binary-path", options.ffmpeg_path.strip()])

    if options.mux_enabled:
        keep_flag = "true" if options.keep_temp_after_mux else "false"
        mux_spec = f"format={mux_format}:muxer={options.muxer}:keep={keep_flag}"
        args.extend(["-M", mux_spec])

    args.extend(["--del-after-done", "true" if options.del_after_done else "false"])

    if options.sub_format:
        args.extend(["--sub-format", options.sub_format])

    if options.no_date_info:
        args.append("--no-date-info")

    if options.live_real_time_merge:
        args.append("--live-real-time-merge")
    if options.live_record_limit.strip():
        args.extend(["--live-record-limit", options.live_record_limit.strip()])

    if extra_tokens:
        args.extend(extra_tokens)
    if options.extra_args.strip():
        args.extend(parse_extra_args(options.extra_args))

    return program, args


@dataclass
class FfmpegConvertOptions:
    """Parameters for FFmpeg convert / transcode."""

    input_path: str
    output_path: str
    video_codec: str = "libx264"
    crf: int = 22
    preset: str = "medium"
    resolution: str = "Original"
    audio_codec: str = "aac"
    audio_bitrate: str = "192k"
    overwrite: bool = True
    extra_args: str = ""


def build_ffmpeg_convert_command(
    executable: str, options: FfmpegConvertOptions
) -> tuple[str, list[str]]:
    """Build FFmpeg convert/transcode command."""
    if not options.input_path.strip():
        raise ValueError("Input media file is required.")
    if not options.output_path.strip():
        raise ValueError("Output file path is required.")

    program = executable.strip() or "ffmpeg"
    args: list[str] = ["-hide_banner", "-y" if options.overwrite else "-n"]
    args.extend(["-i", options.input_path.strip()])

    if options.video_codec == "none":
        args.append("-vn")
    elif options.video_codec == "copy":
        args.extend(["-c:v", "copy"])
    else:
        args.extend(["-c:v", options.video_codec])
        if options.video_codec in ("libx264", "libx265", "libvpx-vp9", "libaom-av1"):
            args.extend(["-crf", str(options.crf)])
        if options.video_codec in ("libx264", "libx265") and options.preset:
            args.extend(["-preset", options.preset])
        if options.video_codec == "libvpx-vp9":
            args.extend(["-b:v", "0"])
        if options.resolution and options.resolution != "Original":
            if "x" in options.resolution:
                w, h = options.resolution.split("x", 1)
                args.extend(
                    [
                        "-vf",
                        f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
                    ]
                )

    if options.audio_codec == "none":
        args.append("-an")
    elif options.audio_codec == "copy":
        args.extend(["-c:a", "copy"])
    else:
        args.extend(["-c:a", options.audio_codec])
        if options.audio_codec not in ("flac", "pcm_s16le") and options.audio_bitrate:
            args.extend(["-b:a", options.audio_bitrate])

    if options.extra_args.strip():
        args.extend(parse_extra_args(options.extra_args))

    args.append(options.output_path.strip())
    return program, args


@dataclass
class FfmpegRemuxOptions:
    """Parameters for fast lossless container remuxing."""

    input_path: str
    output_path: str
    copy_all_streams: bool = True
    faststart_mp4: bool = True
    overwrite: bool = True


def build_ffmpeg_remux_command(
    executable: str, options: FfmpegRemuxOptions
) -> tuple[str, list[str]]:
    """Build FFmpeg lossless remux command."""
    if not options.input_path.strip():
        raise ValueError("Input media file is required.")
    if not options.output_path.strip():
        raise ValueError("Output file path is required.")

    program = executable.strip() or "ffmpeg"
    args: list[str] = ["-hide_banner", "-y" if options.overwrite else "-n"]
    args.extend(["-i", options.input_path.strip()])
    if options.copy_all_streams:
        args.extend(["-map", "0"])
    args.extend(["-c", "copy"])
    if options.faststart_mp4 and options.output_path.strip().lower().endswith(
        (".mp4", ".m4v", ".mov")
    ):
        args.extend(["-movflags", "+faststart"])
    args.append(options.output_path.strip())
    return program, args


@dataclass
class FfmpegMergeOptions:
    """Parameters for merging separate video, audio, and subtitle files."""

    video_path: str
    audio_paths: list[str] = field(default_factory=list)
    subtitle_paths: list[str] = field(default_factory=list)
    output_path: str = ""
    overwrite: bool = True
    extra_args: str = ""


def build_ffmpeg_merge_command(
    executable: str, options: FfmpegMergeOptions
) -> tuple[str, list[str]]:
    """Build FFmpeg muxing command for separate video, audio, and subtitle tracks."""
    video = options.video_path.strip()
    audios = [p.strip() for p in options.audio_paths if p.strip()]
    subs = [p.strip() for p in options.subtitle_paths if p.strip()]

    if not video and not audios:
        raise ValueError("At least a video or audio input file is required.")
    if not options.output_path.strip():
        raise ValueError("Output file path is required.")

    program = executable.strip() or "ffmpeg"
    args: list[str] = ["-hide_banner", "-y" if options.overwrite else "-n"]

    input_idx = 0
    maps: list[str] = []

    if video:
        args.extend(["-i", video])
        maps.extend(["-map", f"{input_idx}:v?"])
        # If no separate audio files provided, preserve audio from the video container
        if not audios:
            maps.extend(["-map", f"{input_idx}:a?"])
        input_idx += 1

    for audio in audios:
        args.extend(["-i", audio])
        maps.extend(["-map", f"{input_idx}:a"])
        input_idx += 1

    for sub in subs:
        args.extend(["-i", sub])
        maps.extend(["-map", f"{input_idx}:s?"])
        input_idx += 1

    args.extend(maps)
    args.extend(["-c:v", "copy", "-c:a", "copy"])

    if subs:
        if options.output_path.strip().lower().endswith(".mp4"):
            args.extend(["-c:s", "mov_text"])
        else:
            args.extend(["-c:s", "copy"])

    if options.extra_args.strip():
        args.extend(parse_extra_args(options.extra_args))

    args.append(options.output_path.strip())
    return program, args


@dataclass
class FfmpegTrimOptions:
    """Parameters for trimming/cutting a media file."""

    input_path: str
    output_path: str
    start_time: str = "00:00:00"
    end_time: str = ""
    duration: str = ""
    stream_copy: bool = True
    overwrite: bool = True


def build_ffmpeg_trim_command(
    executable: str, options: FfmpegTrimOptions
) -> tuple[str, list[str]]:
    """Build FFmpeg trim/cut command."""
    if not options.input_path.strip():
        raise ValueError("Input media file is required.")
    if not options.output_path.strip():
        raise ValueError("Output file path is required.")
    if not options.start_time.strip() and not options.end_time.strip() and not options.duration.strip():
        raise ValueError("Specify at least a start time, end time, or duration.")

    program = executable.strip() or "ffmpeg"
    args: list[str] = ["-hide_banner", "-y" if options.overwrite else "-n"]

    if options.stream_copy:
        if options.start_time.strip():
            args.extend(["-ss", options.start_time.strip()])
        args.extend(["-i", options.input_path.strip()])
        if options.duration.strip():
            args.extend(["-t", options.duration.strip()])
        elif options.end_time.strip():
            args.extend(["-to", options.end_time.strip()])
        args.extend(["-c", "copy"])
    else:
        args.extend(["-i", options.input_path.strip()])
        if options.start_time.strip():
            args.extend(["-ss", options.start_time.strip()])
        if options.duration.strip():
            args.extend(["-t", options.duration.strip()])
        elif options.end_time.strip():
            args.extend(["-to", options.end_time.strip()])
        args.extend(["-c:v", "libx264", "-crf", "20", "-c:a", "aac", "-b:a", "192k"])

    args.append(options.output_path.strip())
    return program, args


@dataclass
class FfmpegExtractAudioOptions:
    """Parameters for extracting audio from a video/container."""

    input_path: str
    output_path: str
    audio_codec: str = "copy"
    bitrate: str = "192k"
    overwrite: bool = True


def build_ffmpeg_extract_audio_command(
    executable: str, options: FfmpegExtractAudioOptions
) -> tuple[str, list[str]]:
    """Build FFmpeg audio extraction command."""
    if not options.input_path.strip():
        raise ValueError("Input media file is required.")
    if not options.output_path.strip():
        raise ValueError("Output audio path is required.")

    program = executable.strip() or "ffmpeg"
    args: list[str] = [
        "-hide_banner",
        "-y" if options.overwrite else "-n",
        "-i",
        options.input_path.strip(),
        "-vn",
        "-c:a",
        options.audio_codec,
    ]
    if options.audio_codec not in ("copy", "flac", "pcm_s16le") and options.bitrate:
        args.extend(["-b:a", options.bitrate])
    args.append(options.output_path.strip())
    return program, args


def build_ffmpeg_custom_command(
    executable: str,
    raw_args: str,
    input_path: str = "",
    output_path: str = "",
) -> tuple[str, list[str]]:
    """Build an FFmpeg command from user-entered arguments with optional {input}/{output} substitution."""
    cleaned = raw_args.strip()
    if not cleaned:
        raise ValueError("Custom FFmpeg arguments cannot be empty.")

    tokens = parse_extra_args(cleaned)
    resolved: list[str] = []
    for token in tokens:
        if token == "{input}":
            if not input_path.strip():
                raise ValueError("Placeholder {input} used, but no input file is selected.")
            resolved.append(input_path.strip())
        elif token == "{output}":
            if not output_path.strip():
                raise ValueError("Placeholder {output} used, but no output file is selected.")
            resolved.append(output_path.strip())
        else:
            replaced = token.replace("{input}", input_path.strip()).replace(
                "{output}", output_path.strip()
            )
            resolved.append(replaced)

    program = executable.strip() or "ffmpeg"
    return program, resolved


@dataclass
class Mp4DecryptOptions:
    """Parameters for Bento4 mp4decrypt."""

    input_path: str
    output_path: str
    keys: list[str] = field(default_factory=list)
    fragments_info: str = ""
    show_progress: bool = True


def normalize_mp4decrypt_key(raw_key: str) -> str:
    """Validate and normalize a KID:KEY or TRACK_ID:KEY entry for mp4decrypt."""
    key = raw_key.strip()
    if not key:
        raise ValueError("Empty key entry.")
    if key.startswith("--key"):
        key = key[len("--key") :].strip()
    if ":" not in key:
        raise ValueError(
            f"Invalid key format '{raw_key}'. Expected 'KID:KEY' or 'TRACK_ID:KEY' (e.g. 1:001122...)."
        )
    parts = key.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(
            f"Invalid key format '{raw_key}'. Expected 'KID:KEY' or 'KID:KEY:IV'."
        )
    left, right = parts[0].strip(), parts[1].strip()
    if not left or not right:
        raise ValueError(f"Incomplete key pair '{raw_key}'.")
    return ":".join(p.strip() for p in parts)


def build_mp4decrypt_command(
    executable: str, options: Mp4DecryptOptions
) -> tuple[str, list[str]]:
    """Build Bento4 mp4decrypt command."""
    if not options.input_path.strip():
        raise ValueError("Encrypted input MP4/M4S file is required.")
    if not options.output_path.strip():
        raise ValueError("Decrypted output file path is required.")

    valid_keys = [normalize_mp4decrypt_key(k) for k in options.keys if k.strip()]
    if not valid_keys:
        raise ValueError("At least one KID:KEY (or TRACK_ID:KEY) pair is required.")

    program = executable.strip() or "mp4decrypt"
    args: list[str] = []

    if options.show_progress:
        args.append("--show-progress")

    if options.fragments_info.strip():
        args.extend(["--fragments-info", options.fragments_info.strip()])

    for key in valid_keys:
        args.extend(["--key", key])

    args.append(options.input_path.strip())
    args.append(options.output_path.strip())
    return program, args


def suggest_output_path(input_path: str, suffix: str, new_ext: str | None = None) -> str:
    """Generate a non-destructive default output filename next to an input file."""
    p = Path(input_path)
    ext = new_ext if new_ext is not None else p.suffix
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    return str(p.with_name(f"{p.stem}{suffix}{ext}"))


def inspect_media_with_ffprobe(ffprobe_path: str, file_path: str, timeout: float = 8.0) -> str:
    """Run ffprobe to return a concise human-readable summary of a media file."""
    if not ffprobe_path:
        raise ValueError("FFprobe binary path is not configured.")
    if not file_path or not Path(file_path).is_file():
        raise ValueError("Select an existing media file to inspect.")

    proc = subprocess.run(
        [
            ffprobe_path,
            "-hide_banner",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "default=noprint_wrappers=1",
            file_path,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        err = proc.stderr.strip() or f"ffprobe exited with code {proc.returncode}"
        raise RuntimeError(err)
    return proc.stdout.strip() or "No stream metadata returned."
