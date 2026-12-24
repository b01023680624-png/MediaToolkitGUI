"""Headless PySide6 GUI smoke tests and end-to-end async QueueManager test."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app.core.config import ConfigManager
from app.core.queue_manager import JobStatus, MediaJob, QueueManager
from app.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_main_window_and_all_tabs_instantiate(qapp: QApplication, tmp_path: Path) -> None:
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    win = MainWindow(config_manager=cfg_mgr, probe_tools_on_start=False)

    # Verify all 5 pages exist and can be switched without error
    assert win.stack.count() == 5
    for idx in range(5):
        win._switch_page(idx)
        assert win.stack.currentIndex() == idx

    # Verify live command previews update on each tool tab
    win.downloader_tab.url_picker.setText("https://example.com/master.m3u8")
    win.downloader_tab.keys_edit.setPlainText("1111:2222")
    assert "https://example.com/master.m3u8" in win.downloader_tab.preview_box.preview.toPlainText()
    assert "--key 1111:2222" in win.downloader_tab.preview_box.preview.toPlainText()

    win.ffmpeg_tab.conv_input.setText("/tmp/in.mkv")
    assert "libx264" in win.ffmpeg_tab.preview_box.preview.toPlainText()

    win.decrypt_tab.input_picker.setText("/tmp/enc.mp4")
    win.decrypt_tab.keys_edit.setPlainText("aaaa:bbbb")
    assert "--key aaaa:bbbb" in win.decrypt_tab.preview_box.preview.toPlainText()

    win.close()


def test_queue_manager_runs_real_subprocess(qapp: QApplication) -> None:
    qm = QueueManager(max_concurrent=1)
    job = MediaJob(
        title="Echo Progress Test",
        tool_kind="n_m3u8dl_re",
        program=sys.executable,
        args=["-c", "print('50.0% 10MB/s'); print('100.0% 12MB/s')"],
    )

    loop = QEventLoop()

    def check_done(_jid: str) -> None:
        if job.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELED):
            loop.quit()

    qm.job_updated.connect(check_done)
    QTimer.singleShot(5000, loop.quit)
    qm.add_job(job, auto_start=True)
    loop.exec()

    assert job.status == JobStatus.COMPLETED
    assert job.progress == 100.0
    assert job.exit_code == 0
    assert any("50.0%" in line for line in job.logs)
