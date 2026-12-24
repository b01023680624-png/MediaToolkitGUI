"""Unit tests for N_m3u8DL-RE, FFmpeg, and mp4decrypt CLI command builders."""

from __future__ import annotations

import pytest

from app.core.commands import (
    DownloaderOptions,
    FfmpegConvertOptions,
    FfmpegExtractAudioOptions,
    FfmpegMergeOptions,
    FfmpegRemuxOptions,
    FfmpegTrimOptions,
    Mp4DecryptOptions,
    build_ffmpeg_convert_command,
    build_ffmpeg_custom_command,
    build_ffmpeg_extract_audio_command,
    build_ffmpeg_merge_command,
    build_ffmpeg_remux_command,
    build_ffmpeg_trim_command,
    build_mp4decrypt_command,
    build_n_m3u8dl_command,
    normalize_mp4decrypt_key,
    parse_lines,
    suggest_output_path,
)


def test_build_n_m3u8dl_full_options() -> None:
    opts = DownloaderOptions(
        input_source="https://example.com/stream.mpd",
        save_dir="/tmp/out",
        save_name="episode_01",
        headers=["Referer: https://example.com/", "User-Agent: CustomUA"],
        thread_count=12,
        retry_count=5,
        max_speed="10M",
        proxy_url="http://127.0.0.1:8888",
        auto_select=True,
        select_video="best",
        select_audio="lang=en:for=best",
        select_subtitle="all",
        keys=["aaaa:bbbb", "cccc:dddd"],
        decryption_engine="MP4DECRYPT",
        mp4decrypt_path="/usr/bin/mp4decrypt",
        ffmpeg_path="/usr/bin/ffmpeg",
        mux_enabled=True,
        mux_format="mkv",
        muxer="ffmpeg",
        extra_args="--check-segments-count false",
    )
    prog, args = build_n_m3u8dl_command("/opt/N_m3u8DL-RE", opts)
    assert prog == "/opt/N_m3u8DL-RE"
    assert args[0] == "https://example.com/stream.mpd"
    assert "--save-dir" in args and "/tmp/out" in args
    assert "--save-name" in args and "episode_01" in args
    assert args.count("-H") == 2
    assert args.count("--key") == 2
    assert "--decryption-binary-path" in args and "/usr/bin/mp4decrypt" in args
    assert "--ffmpeg-binary-path" in args and "/usr/bin/ffmpeg" in args
    assert "-M" in args and "format=mkv:muxer=ffmpeg:keep=false" in args
    assert "--check-segments-count" in args and "false" in args


def test_build_n_m3u8dl_requires_source() -> None:
    with pytest.raises(ValueError, match="Input URL"):
        build_n_m3u8dl_command("N_m3u8DL-RE", DownloaderOptions(input_source="  "))


def test_build_ffmpeg_convert_command() -> None:
    prog, args = build_ffmpeg_convert_command(
        "ffmpeg",
        FfmpegConvertOptions(
            input_path="/in/video.mkv",
            output_path="/out/video.mp4",
            video_codec="libx264",
            crf=20,
            preset="fast",
            resolution="1280x720",
            audio_codec="aac",
            audio_bitrate="192k",
            overwrite=True,
        ),
    )
    assert prog == "ffmpeg"
    assert "-y" in args
    assert "-c:v" in args and "libx264" in args
    assert "-crf" in args and "20" in args
    assert "-preset" in args and "fast" in args
    assert "-vf" in args
    assert "-c:a" in args and "aac" in args
    assert args[-1] == "/out/video.mp4"


def test_build_ffmpeg_remux_faststart() -> None:
    _, args = build_ffmpeg_remux_command(
        "ffmpeg",
        FfmpegRemuxOptions(
            input_path="/in/clip.ts",
            output_path="/out/clip.mp4",
            copy_all_streams=True,
            faststart_mp4=True,
        ),
    )
    assert "-map" in args and "0" in args
    assert "-c" in args and "copy" in args
    assert "-movflags" in args and "+faststart" in args


def test_build_ffmpeg_merge_tracks_mp4_subtitles() -> None:
    _, args = build_ffmpeg_merge_command(
        "ffmpeg",
        FfmpegMergeOptions(
            video_path="/tmp/v.mp4",
            audio_paths=["/tmp/a1.m4a", "/tmp/a2.m4a"],
            subtitle_paths=["/tmp/en.srt"],
            output_path="/tmp/final.mp4",
        ),
    )
    assert args.count("-i") == 4
    assert "-map" in args
    assert "-c:s" in args and "mov_text" in args
    assert args[-1] == "/tmp/final.mp4"


def test_build_ffmpeg_trim_stream_copy() -> None:
    _, args = build_ffmpeg_trim_command(
        "ffmpeg",
        FfmpegTrimOptions(
            input_path="/tmp/in.mp4",
            output_path="/tmp/out.mp4",
            start_time="00:00:10",
            duration="00:00:30",
            stream_copy=True,
        ),
    )
    # Fast seek puts -ss before -i
    assert args.index("-ss") < args.index("-i")
    assert "-t" in args and "00:00:30" in args
    assert "-c" in args and "copy" in args


def test_build_ffmpeg_extract_audio() -> None:
    _, args = build_ffmpeg_extract_audio_command(
        "ffmpeg",
        FfmpegExtractAudioOptions(
            input_path="/tmp/movie.mkv",
            output_path="/tmp/audio.mp3",
            audio_codec="libmp3lame",
            bitrate="256k",
        ),
    )
    assert "-vn" in args
    assert "-c:a" in args and "libmp3lame" in args
    assert "-b:a" in args and "256k" in args


def test_build_ffmpeg_custom_placeholders() -> None:
    _, args = build_ffmpeg_custom_command(
        "ffmpeg",
        "-i {input} -vf fps=24 {output}",
        input_path="/tmp/a.mp4",
        output_path="/tmp/b.mp4",
    )
    assert args == ["-i", "/tmp/a.mp4", "-vf", "fps=24", "/tmp/b.mp4"]


def test_mp4decrypt_key_normalization_and_command() -> None:
    assert normalize_mp4decrypt_key("--key 1:00112233") == "1:00112233"
    with pytest.raises(ValueError):
        normalize_mp4decrypt_key("invalid_no_colon")

    prog, args = build_mp4decrypt_command(
        "/usr/local/bin/mp4decrypt",
        Mp4DecryptOptions(
            input_path="/tmp/enc.mp4",
            output_path="/tmp/dec.mp4",
            keys=["--key aaaa:bbbb", "1:cccc"],
            fragments_info="/tmp/init.mp4",
            show_progress=True,
        ),
    )
    assert prog == "/usr/local/bin/mp4decrypt"
    assert args == [
        "--show-progress",
        "--fragments-info",
        "/tmp/init.mp4",
        "--key",
        "aaaa:bbbb",
        "--key",
        "1:cccc",
        "/tmp/enc.mp4",
        "/tmp/dec.mp4",
    ]


def test_parse_lines_and_suggest_output() -> None:
    from pathlib import Path

    assert parse_lines("# comment\n  line1  \n\nline2\n") == ["line1", "line2"]
    assert Path(suggest_output_path("/tmp/demo.mkv", "_remuxed", "mp4")) == Path(
        "/tmp/demo_remuxed.mp4"
    )
