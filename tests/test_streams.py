"""Unit tests for stream metadata parsing, selector generation, and job Pause/Resume."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app.core.queue_manager import JobStatus, MediaJob, QueueManager
from app.core.streams import (
    build_multi_track_selector,
    build_video_selector,
    parse_meta_json,
)


def test_parse_meta_json_and_selectors() -> None:
    raw = [
        {"MediaType": None, "Resolution": "1280x720", "Bandwidth": 2500000, "Codecs": "avc1.4d401f", "FrameRate": 30},
        {"MediaType": None, "Resolution": "1920x1080", "Bandwidth": 5000000, "Codecs": "avc1.640028", "FrameRate": 60},
        {"MediaType": "AUDIO", "GroupId": "aud", "Language": "en", "Name": "English", "Bandwidth": 128000, "Channels": "2"},
        {"MediaType": "AUDIO", "GroupId": "aud", "Language": "ar", "Name": "Arabic", "Bandwidth": 192000, "Channels": "6"},
        {"MediaType": "SUBTITLES", "GroupId": "sub", "Language": "en", "Name": "English"},
        {"MediaType": "SUBTITLES", "GroupId": "sub", "Language": "ar", "Name": "Arabic"},
    ]
    res = parse_meta_json(raw)
    assert len(res.videos) == 2
    # Highest quality sorted first
    assert res.videos[0].resolution == "1920x1080"
    assert "1080p" in res.videos[0].display_label()
    assert "5.00 Mbps" in res.videos[0].display_label()

    # Selecting 720p generates exact selector
    sv, dv = build_video_selector(res.videos[1], res.videos)
    assert "1280x720" in sv
    assert dv == ""

    # Selecting None (Audio Only) generates drop_video='all'
    sv_none, dv_none = build_video_selector(None, res.videos)
    assert sv_none == "" and dv_none == "all"

    # Audio subset selection
    sa, da = build_multi_track_selector([res.audios[0]], res.audios)
    assert "Arabic" in sa and da == ""

    # Dropping all subtitles
    ss_none, ds_none = build_multi_track_selector([], res.subtitles)
    assert ss_none == "" and ds_none == "all"

    # Selecting all subtitles
    ss_all, ds_all = build_multi_track_selector(res.subtitles, res.subtitles)
    assert ss_all == "all" and ds_all == ""


def test_queue_manager_pause_and_resume(qapp: QApplication) -> None:
    qm = QueueManager(max_concurrent=1)
    # Pause a queued job, then resume and verify it runs to completion
    qm.pause_queue()
    job = MediaJob(
        title="Pause Resume Test",
        tool_kind="n_m3u8dl_re",
        program=sys.executable,
        args=["-c", "print('50.0% 5MBps'); print('100.0% 6MBps')"],
    )
    qm.add_job(job, auto_start=False)
    qm.pause_job(job.job_id)
    assert job.status == JobStatus.PAUSED

    qm.start_queue()
    loop = QEventLoop()

    def on_upd(_jid: str) -> None:
        if job.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELED):
            loop.quit()

    qm.job_updated.connect(on_upd)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(5000)
    qm.resume_job(job.job_id)
    loop.exec()
    timer.stop()
    qapp.processEvents()

    assert job.status == JobStatus.COMPLETED
    assert job.progress == 100.0
