"""Tests for persistent DownloadHistory and smart duplicate detection (Queue + History + Disk)."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core.commands import DownloaderOptions
from app.core.config import ConfigManager
from app.core.download_history import (
    DownloadHistory,
    normalize_stream_url,
    normalize_title,
)
from app.core.download_pipeline import create_download_plan
from app.core.queue_manager import JobStatus, MediaJob
from app.core.streams import parse_meta_json
from app.ui.main_window import MainWindow


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_normalize_stream_url_strips_volatile_tokens_and_keeps_identity() -> None:
    u1 = (
        "https://vod-adaptive-ak.vimeocdn.com/exp=1798152380~acl=%2Fabc~hmac=111111/"
        "2495c47d-376a-4ddc-aae0-16666897e0ee/psid=aaa111/v2/playlist/drm/cenc/playlist.m3u8"
        "?ext-subs=1&pathsig=sig1&rh=abc&sf=fmp4"
    )
    u2 = (
        "https://vod-adaptive-ak.vimeocdn.com/exp=1799999999~acl=%2Fabc~hmac=999999/"
        "2495c47d-376a-4ddc-aae0-16666897e0ee/psid=zzz999/v2/playlist/drm/cenc/playlist.m3u8"
        "?sf=fmp4&ext-subs=1&pathsig=sig2&rh=xyz"
    )
    u_other = (
        "https://vod-adaptive-ak.vimeocdn.com/exp=1799999999~acl=%2Fabc~hmac=999999/"
        "99999999-1111-2222-3333-444444444444/psid=zzz999/v2/playlist/drm/cenc/playlist.m3u8"
        "?ext-subs=1&sf=fmp4"
    )

    assert normalize_stream_url(u1) == normalize_stream_url(u2)
    assert normalize_stream_url(u1) != normalize_stream_url(u_other)


def test_normalize_title_handles_sanitization_and_ignores_generic_names() -> None:
    assert normalize_title("Othello (2022): Full Play") == normalize_title("Othello (2022) - Full Play")
    assert normalize_title("Othello (2022) - Full Play.mkv") == normalize_title("othello (2022) - full play")
    assert normalize_title("playlist") == ""
    assert normalize_title("stream_20261224_120000") == ""
    assert normalize_title("ab") == ""


def test_download_history_detects_queue_history_and_disk_duplicates(tmp_path: Path) -> None:
    hist_path = tmp_path / "download_history.json"
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    history = DownloadHistory(hist_path)
    probed = parse_meta_json([{"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5000000}])
    plan = create_download_plan(
        options=DownloaderOptions(
            input_source="https://cdn.example.com/exp=100~hmac=aaa/video-42/master.m3u8?token=t1",
            save_dir=str(out_dir),
            save_name="Hamlet (2024)",
        ),
        n_m3u8dl_path="N_m3u8DL-RE",
        ffmpeg_path="ffmpeg",
        mp4decrypt_path="mp4decrypt",
        probed=probed,
        selected_video=probed.videos[0],
        selected_audios=[],
        selected_subtitles=[],
    )
    job = MediaJob(
        job_id=plan.job_id,
        title="Download: Hamlet (2024)",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=[],
        status=JobStatus.PAUSED,
        download_plan=plan,
    )

    # 1. Queue match (even with refreshed token!)
    m_queue = history.find_duplicate(
        url="https://cdn.example.com/exp=999~hmac=zzz/video-42/master.m3u8?token=t2",
        save_name="",
        save_dir=str(out_dir),
        mux_format="mp4",
        queue_jobs=[job],
    )
    assert m_queue is not None
    assert m_queue.source == "queue"
    assert m_queue.job_id == job.job_id
    assert "Same stream URL" in m_queue.reason

    # 2. Record into persistent history, reload from disk, and verify match even with empty Queue
    history.record_job(job)
    job.status = JobStatus.COMPLETED
    history.update_job_status(job)

    reloaded = DownloadHistory(hist_path)
    m_hist = reloaded.find_duplicate(
        url="https://cdn.example.com/exp=777~hmac=bbb/video-42/master.m3u8?token=new",
        save_name="Hamlet (2024)",
        save_dir=str(out_dir),
        mux_format="mkv",
        queue_jobs=[],
    )
    assert m_hist is not None
    assert m_hist.source == "history"
    assert m_hist.status == "Completed"
    assert "URL" in m_hist.reason and "title" in m_hist.reason

    # 3. Output file already on disk match (even after clearing history)
    reloaded.clear()
    existing_file = out_dir / "Macbeth (2023).mkv"
    existing_file.write_bytes(b"0" * 4096)
    m_file = reloaded.find_duplicate(
        url="https://cdn.example.com/brand-new/master.m3u8",
        save_name="Macbeth (2023)",
        save_dir=str(out_dir),
        mux_format="mp4",
        queue_jobs=[],
    )
    assert m_file is not None
    assert m_file.source == "file"
    assert m_file.file_size_bytes == 4096
    assert "Macbeth (2023).mkv" in m_file.title


def test_downloader_tab_live_duplicate_banner_and_submit_guard(
    tmp_path: Path, monkeypatch
) -> None:
    app = _get_app()
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    win = MainWindow(config_manager=cfg_mgr, probe_tools_on_start=False)
    try:
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        probed = parse_meta_json([{"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5000000}])
        plan = create_download_plan(
            options=DownloaderOptions(
                input_source="https://cdn.example.com/exp=100~hmac=aaa/show-99/playlist.m3u8?token=old",
                save_dir=str(out_dir),
                save_name="Othello (2022)",
            ),
            n_m3u8dl_path="N_m3u8DL-RE",
            ffmpeg_path="ffmpeg",
            mp4decrypt_path="mp4decrypt",
            probed=probed,
            selected_video=probed.videos[0],
            selected_audios=[],
            selected_subtitles=[],
        )
        job = MediaJob(
            job_id=plan.job_id,
            title="Download: Othello (2022)",
            tool_kind="n_m3u8dl_re",
            program="N_m3u8DL-RE",
            args=[],
            status=JobStatus.PAUSED,
            download_plan=plan,
        )
        win.queue_manager.add_job(job, auto_start=False)
        win.download_history.record_job(job)

        # Paste a refreshed URL for the SAME video -> banner immediately appears with View in Queue!
        tab = win.downloader_tab
        tab.set_tools({})
        tab.url_picker.setText(
            "https://cdn.example.com/exp=555~hmac=new/show-99/playlist.m3u8?token=fresh"
        )
        app.processEvents()
        assert tab.dup_banner.isHidden() is False
        assert tab.dup_view_btn.isHidden() is False
        assert "Already added before" in tab.dup_banner_lbl.text()

        # Submit blocked when user chooses "Don't Add"
        submitted: list[MediaJob] = []
        tab.job_submitted.connect(lambda j, _o: submitted.append(j))
        monkeypatch.setattr(tab, "_confirm_duplicate_before_submit", lambda _m: False)
        tab._submit(open_queue=False)
        assert len(submitted) == 0

        # Submit proceeds if user explicitly chooses "Add Anyway"
        monkeypatch.setattr(tab, "_confirm_duplicate_before_submit", lambda _m: True)
        tab._submit(open_queue=False)
        assert len(submitted) == 1

        # Brand new unrelated URL hides the duplicate banner
        tab.save_name_edit.setText("Completely Different Film")
        tab.url_picker.setText("https://cdn.example.com/brand-new-id/playlist.m3u8")
        app.processEvents()
        assert tab.dup_banner.isHidden() is True
    finally:
        win.close()
