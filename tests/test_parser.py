"""Unit tests for smart N_m3u8DL-RE / curl command parsing and failure diagnostics."""

from __future__ import annotations

from app.core.commands import DownloaderOptions, build_n_m3u8dl_command
from app.core.parser import diagnose_failure, looks_like_cli_command, parse_pasted_command


def test_parse_full_n_m3u8dl_command_with_headers_and_key() -> None:
    pasted = (
        'N_m3u8DL-RE "https://vod-adaptive-ak.vimeocdn.com/v2/playlist/drm/cenc/master.mpd?token=abc" '
        '-H "Accept: */*" -H "Origin: https://player.vimeo.com" '
        '-H "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0.0.0" '
        "--key 4b2a7fa532957a73ffca44be5760c386:00112233445566778899aabbccddeeff "
        '--save-name "demo_video" -M format=mkv'
    )
    assert looks_like_cli_command(pasted) is True
    parsed = parse_pasted_command(pasted)
    assert parsed.detected is True
    assert parsed.url == "https://vod-adaptive-ak.vimeocdn.com/v2/playlist/drm/cenc/master.mpd?token=abc"
    assert len(parsed.headers) == 3
    assert "Origin: https://player.vimeo.com" in parsed.headers
    assert parsed.keys == ["4b2a7fa532957a73ffca44be5760c386:00112233445566778899aabbccddeeff"]
    assert parsed.save_name == "demo_video"
    assert parsed.mux_format == "mkv"


def test_build_command_safeguards_raw_pasted_cli() -> None:
    pasted = 'N_m3u8DL-RE "https://example.com/a.mpd" -H "Referer: https://example.com/" --key 1111:2222'
    prog, args = build_n_m3u8dl_command("N_m3u8DL-RE", DownloaderOptions(input_source=pasted))
    assert prog == "N_m3u8DL-RE"
    assert args[0] == "https://example.com/a.mpd"
    assert "-H" in args and "Referer: https://example.com/" in args
    assert "--key" in args and "1111:2222" in args


def test_parse_curl_command() -> None:
    pasted = 'curl "https://example.com/video.m3u8" -H "Origin: https://site.test" -A "MyAgent"'
    parsed = parse_pasted_command(pasted)
    assert parsed.detected is True
    assert parsed.url == "https://example.com/video.m3u8"
    assert "Origin: https://site.test" in parsed.headers
    assert "User-Agent: MyAgent" in parsed.headers


def test_plain_url_not_treated_as_cli() -> None:
    assert looks_like_cli_command("https://example.com/index.m3u8") is False
    assert parse_pasted_command("https://example.com/index.m3u8").detected is False


def test_diagnose_failure_hints() -> None:
    hint = diagnose_failure("n_m3u8dl_re", ["System.Exception: Failed to load URL"])
    assert "expired" in hint.lower() or "headers" in hint.lower()
