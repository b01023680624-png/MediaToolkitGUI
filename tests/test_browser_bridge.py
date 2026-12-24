"""Tests for the Local Browser Extension HTTP Bridge and Smart Clipboard Watcher."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core.browser_bridge import (
    BrowserBridgeServer,
    build_extension_snippet,
    detect_clipboard_stream,
    is_allowed_origin,
    looks_like_stream_url,
    looks_like_webpage_url,
    mark_internal_clipboard_text,
    parse_api_import_payload,
)
from app.core.commands import DownloaderOptions
from app.core.config import ConfigManager
from app.core.download_pipeline import create_download_plan
from app.core.queue_manager import JobStatus, MediaJob
from app.core.streams import parse_meta_json
from app.ui.main_window import MainWindow


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _http_request(
    url: str,
    method: str = "GET",
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, dict(resp.headers.items()), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        return err.code, dict(err.headers.items()), json.loads(raw) if raw else {}


def test_clipboard_detection_and_internal_suppression() -> None:
    # Full N_m3u8DL-RE command
    cmd = (
        'N_m3u8DL-RE "https://cdn.example.com/v1/master.m3u8?token=abc" '
        '-H "Referer: https://player.example.com/" '
        '--key 0123456789abcdef0123456789abcdef:fedcba9876543210fedcba9876543210 '
        '--save-name "Othello (2022): Full Play"'
    )
    payload = detect_clipboard_stream(cmd)
    assert payload is not None
    assert payload.source == "clipboard"
    assert payload.url == "https://cdn.example.com/v1/master.m3u8?token=abc"
    assert len(payload.headers) == 1
    assert len(payload.keys) == 1
    assert "Othello" in payload.summary()

    # Bare manifest URL
    mpd = "https://cdn.example.com/video/manifest.mpd?exp=999"
    assert looks_like_stream_url(mpd) is True
    assert looks_like_webpage_url(mpd) is False
    mpd_payload = detect_clipboard_stream(mpd)
    assert mpd_payload is not None
    assert mpd_payload.url == mpd

    # Regular webpage URL or normal text must NOT trigger clipboard watcher
    assert looks_like_webpage_url("https://example.com/watch/123") is True
    assert detect_clipboard_stream("https://example.com/watch/123") is None
    assert detect_clipboard_stream("Just a regular sentence copied from chat") is None
    assert detect_clipboard_stream(build_extension_snippet(47891)) is None

    # Self-copied command inside MediaToolkit GUI must be suppressed
    mark_internal_clipboard_text(cmd)
    assert detect_clipboard_stream(cmd) is None
    # Clear internal marker for subsequent tests
    mark_internal_clipboard_text("")


def test_api_payload_parsing_and_origin_rules() -> None:
    # Structured payload with dict headers & colon in title
    p1 = parse_api_import_payload(
        {
            "url": "https://cdn.example.com/playlist.m3u8",
            "headers": {"Origin": "https://site.example", "Referer": "https://site.example/"},
            "keys": ["aaaa:bbbb"],
            "save_name": "Show: Episode 1",
            "mux_format": "mkv",
        }
    )
    assert p1.url == "https://cdn.example.com/playlist.m3u8"
    assert "Origin: https://site.example" in p1.headers
    assert p1.keys == ["aaaa:bbbb"]
    assert ":" not in p1.save_name
    assert p1.mux_format == "mkv"

    # Origin allowlist
    assert is_allowed_origin("") is True
    assert is_allowed_origin("chrome-extension://abcdefghijklmnop") is True
    assert is_allowed_origin("moz-extension://1234-5678") is True
    assert is_allowed_origin("http://127.0.0.1:47891") is True
    assert is_allowed_origin("https://evil.example.com") is False


def test_browser_bridge_http_endpoints_security_and_gui_integration(tmp_path: Path) -> None:
    app = _get_app()
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg_mgr.config.local_api_enabled = False  # we'll start on ephemeral port 0 below
    cfg_mgr.config.clipboard_watch_enabled = True
    cfg_mgr.config.clipboard_auto_import = False
    cfg_mgr.save()

    win = MainWindow(config_manager=cfg_mgr, probe_tools_on_start=False, start_bridge=False)
    try:
        # Add a paused DownloadPlan job with 1 saved video track
        probed = parse_meta_json(
            [
                {"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5000000},
                {"MediaType": "AUDIO", "GroupId": "a1", "Language": "en", "Name": "English"},
            ]
        )
        plan = create_download_plan(
            options=DownloaderOptions(
                input_source="https://old.example.com/expired.m3u8",
                save_dir=str(tmp_path / "out"),
                save_name="SavedMovie",
            ),
            n_m3u8dl_path="N_m3u8DL-RE",
            ffmpeg_path="ffmpeg",
            mp4decrypt_path="mp4decrypt",
            probed=probed,
            selected_video=probed.videos[0],
            selected_audios=[probed.audios[0]],
            selected_subtitles=[],
        )
        fake_vid = tmp_path / "saved_vid.mp4"
        fake_vid.write_bytes(b"1" * 2048)
        plan.tracks[0].saved_file = str(fake_vid)
        plan.tracks[0].status = "completed"
        job = MediaJob(
            job_id=plan.job_id,
            title="Download: SavedMovie",
            tool_kind="n_m3u8dl_re",
            program="N_m3u8DL-RE",
            args=[],
            status=JobStatus.PAUSED,
            download_plan=plan,
        )
        win.queue_manager.add_job(job, auto_start=False)

        # Start bridge on ephemeral port 0 with secret token
        ok, _msg = win.bridge_server.start(port=0, token="secret123")
        assert ok is True
        base = f"http://127.0.0.1:{win.bridge_server.port}"

        # 1. Blocked web origin -> 403
        st, _hdrs, _body = _http_request(
            f"{base}/api/status",
            headers={"Origin": "https://evil.example.com", "X-MediaToolkit-Token": "secret123"},
        )
        assert st == 403

        # 2. Missing token -> 401
        st, _hdrs, _body = _http_request(
            f"{base}/api/status",
            headers={"Origin": "chrome-extension://testext"},
        )
        assert st == 401

        # 3. Valid status check with CORS
        win.bridge_server.mark_waiting_for_import("https://site.example/watch/1")
        st, hdrs, body = _http_request(
            f"{base}/api/status",
            headers={"Origin": "chrome-extension://testext", "X-MediaToolkit-Token": "secret123"},
        )
        assert st == 200
        assert body["ok"] is True
        assert body["waiting_for_import"] is True
        assert len(body["resumable_jobs"]) == 1
        assert hdrs.get("Access-Control-Allow-Origin") == "chrome-extension://testext"

        # 4. POST /api/import fills DownloaderTab cleanly
        st, _hdrs, body = _http_request(
            f"{base}/api/import",
            method="POST",
            headers={"Origin": "chrome-extension://testext", "X-MediaToolkit-Token": "secret123"},
            body={
                "command": 'N_m3u8DL-RE "https://cdn.example.com/fresh.m3u8" -H "Origin: https://site.example" --key 1111:2222 --save-name "BridgeTest"',
                "auto_load_streams": False,
                "focus": False,
            },
        )
        assert st == 200
        assert body["imported"] is True
        app.processEvents()
        assert win.downloader_tab.url_picker.text() == "https://cdn.example.com/fresh.m3u8"
        assert "Origin: https://site.example" in win.downloader_tab.headers_edit.toPlainText()
        assert "1111:2222" in win.downloader_tab.keys_edit.toPlainText()
        assert win.downloader_tab.save_name_edit.text() == "BridgeTest"
        assert win.bridge_server.is_waiting_for_import is False

        # 5. POST /api/update-link updates paused job's URL while preserving saved video!
        st, _hdrs, body = _http_request(
            f"{base}/api/update-link",
            method="POST",
            headers={"Origin": "chrome-extension://testext", "X-MediaToolkit-Token": "secret123"},
            body={
                "job_id": job.job_id,
                "url": "https://new.example.com/refreshed.m3u8",
                "headers": ["Referer: https://site.example/"],
                "auto_resume": False,
                "focus": False,
            },
        )
        assert st == 200
        app.processEvents()
        assert plan.options.input_source == "https://new.example.com/refreshed.m3u8"
        assert plan.tracks[0].has_valid_saved_file() is True

        # 6. Smart Clipboard Watcher banner flow (Ask First mode)
        win.downloader_tab.set_tools({})
        clip = QApplication.clipboard()
        assert clip is not None
        clip_cmd = 'N_m3u8DL-RE "https://cdn.example.com/from_clip.m3u8" --save-name "ClipMovie"'
        clip.setText(clip_cmd)
        win._on_clipboard_changed()
        app.processEvents()
        assert win.clip_banner_wrap.isHidden() is False
        assert win.clip_update_job_btn.isHidden() is False

        # Clicking Import & Load Streams fills DownloaderTab and dismisses banner
        win.clip_import_btn.click()
        app.processEvents()
        assert win.clip_banner_wrap.isHidden() is True
        assert win.downloader_tab.url_picker.text() == "https://cdn.example.com/from_clip.m3u8"
        assert win.downloader_tab.save_name_edit.text() == "ClipMovie"

        # 7. Pasting a webpage URL reveals Open in Browser button
        win.downloader_tab.url_picker.setText("https://streaming.example.com/watch/othello")
        app.processEvents()
        assert win.downloader_tab.open_browser_btn.isHidden() is False
    finally:
        win.close()
