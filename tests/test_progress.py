"""Unit tests for real-time CLI progress parsers."""

from __future__ import annotations

from app.core.progress import ProgressParser, strip_ansi


def test_strip_ansi() -> None:
    assert strip_ansi("\x1b[32mDone 100%\x1b[0m") == "Done 100%"


def test_ffmpeg_progress_parser() -> None:
    parser = ProgressParser("ffmpeg")
    assert parser.feed("  Duration: 00:02:00.00, start: 0.000000, bitrate: 1500 kb/s") is None
    update = parser.feed("frame= 1500 fps=120 q=28.0 size= 10240kB time=00:01:00.00 bitrate=1398.1kbits/s speed=4.0x")
    assert update is not None
    assert update.percent == 50.0
    assert "50.0%" in update.detail
    assert "4.0x" in update.detail


def test_n_m3u8dl_progress_parser() -> None:
    parser = ProgressParser("n_m3u8dl_re")
    u1 = parser.feed("Vid 1920x1080 | 64/128 50.00% 14.5MB/s")
    assert u1 is not None
    assert u1.percent == 50.0
    assert "14.5MB/s" in u1.detail

    glued = (
        "01:26:06.277 INFO : Start downloading..."
        "Vid Kbps ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 5/8 62.50% 41.31KB/66.09KB41.31KBps00:00:01"
    )
    u_glued = parser.feed(glued)
    assert u_glued is not None
    assert u_glued.percent == 62.5
    assert "5/8" in u_glued.detail
    assert "41.31KBps" in u_glued.detail
    assert "ETA 00:00:01" in u_glued.detail

    u2 = parser.feed("Muxing tracks with ffmpeg...")
    assert u2 is not None
    assert "Muxing" in u2.detail


def test_mp4decrypt_progress_parser() -> None:
    parser = ProgressParser("mp4decrypt")
    u1 = parser.feed("=========>")
    assert u1 is not None
    assert "Decrypting" in u1.detail

    u2 = parser.feed("75%")
    assert u2 is not None
    assert u2.percent == 75.0


def test_n_m3u8dl_sticky_merge_and_decrypt_on_windows_ascii_bars() -> None:
    """Reproduce exact Windows N_m3u8DL-RE output during 6.93GB binary merge & mp4decrypt."""
    parser = ProgressParser("n_m3u8dl_re")

    u_dl = parser.feed(
        "Vid 1920x1080 | 5361 Kbps | 25 ------------------------------ 1500/1916 78.29% 5.46GB/6.98GB6.21MBps00:05:20"
    )
    assert u_dl is not None
    assert u_dl.percent == 78.29
    assert "1500/1916" in u_dl.detail

    # Glued Windows Binary merging line followed by repeated 100% redraws
    u_merge = parser.feed(
        "09:48:54.547 INFO : Binary merging...Vid 1920x1080 | 5361 Kbps | 25 ------------------------------ 1915/1916 99.95% 6.93GB/6.94GB7.18MBps00:00:00"
    )
    assert u_merge is not None
    assert "Merging" in u_merge.detail

    u_redraw1 = parser.feed(
        "Vid 1920x1080 | 5361 Kbps | 25 ------------------------------1916/1916 100.00%6.93GB - 00:00:00"
    )
    assert u_redraw1 is not None
    assert "Merging" in u_redraw1.detail

    # Glued Windows MP4DECRYPT line followed by repeated 100% redraws
    u_dec = parser.feed(
        "09:51:59.060 INFO : Decrypting using MP4DECRYPT...Vid 1920x1080 | 5361 Kbps | 25 ------------------------------1916/1916 100.00%6.93GB - 00:00:00"
    )
    assert u_dec is not None
    assert "Decrypting" in u_dec.detail

    u_redraw2 = parser.feed(
        "Vid 1920x1080 | 5361 Kbps | 25 ------------------------------1916/1916 100.00%6.93GB - 00:00:00"
    )
    assert u_redraw2 is not None
    assert "Decrypting" in u_redraw2.detail

