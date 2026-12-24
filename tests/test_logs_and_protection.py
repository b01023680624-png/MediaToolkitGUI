"""Tests for improved logging (classification, persistent files, filters, search, export) and critical-phase protection."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from app.core.config import ConfigManager
from app.core.progress import ProgressParser, classify_log_line, is_progress_bar_line
from app.core.queue_manager import JobStatus, MediaJob, QueueManager
from app.ui.main_window import MainWindow
from app.ui.tabs.queue_tab import QueueTab


def test_log_classification_and_progress_detection() -> None:
    assert classify_log_line("$ N_m3u8DL-RE https://example.com/a.m3u8") == "command"
    assert classify_log_line("--- Stage [1/3]: Downloading Video (1080p) ---") == "stage"
    assert classify_log_line("09:51:59.060 INFO : Decrypting using MP4DECRYPT...") == "info"
    assert classify_log_line("09:47:35.319 WARN : Type: cenc") == "warn"
    assert classify_log_line("10:02:58.704 ERROR: Segment count check not pass, total: 3, downloaded: 2.") == "error"
    assert classify_log_line("[ERROR] Process crashed") == "error"

    win_bar = "Vid 1920x1080 | 5361 Kbps | 25 ------------------------------ 1500/1916 78.29% 5.46GB/6.98GB"
    unix_bar = "Vid Kbps ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 5/8 62.50% 41.31KB/66.09KB"
    assert is_progress_bar_line(win_bar) is True
    assert is_progress_bar_line(unix_bar) is True
    assert classify_log_line(win_bar) == "progress"
    assert is_progress_bar_line("09:51:59.060 INFO : Decrypting using MP4DECRYPT...") is False


def test_progress_parser_phase_transitions() -> None:
    parser = ProgressParser("n_m3u8dl_re")
    u1 = parser.feed("09:47:35.306 INFO : Start downloading...")
    assert u1 is not None and u1.phase == "downloading"

    u2 = parser.feed("09:48:54.547 INFO : Binary merging...Vid 1920x1080 ------------------------------ 1915/1916 99.95%")
    assert u2 is not None and u2.phase == "merging"

    u3 = parser.feed("09:51:59.060 INFO : Decrypting using MP4DECRYPT...")
    assert u3 is not None and u3.phase == "decrypting"

    u4 = parser.feed("Vid 1920x1080 ------------------------------ 1916/1916 100.00% 6.93GB - 00:00:00")
    assert u4 is not None and u4.phase == "decrypting"


def test_persistent_job_log_files_and_report_export(
    qapp: QApplication, tmp_path: Path
) -> None:
    state_file = tmp_path / "jobs_state.json"
    qm = QueueManager(max_concurrent=1, state_path=state_file)
    qm.pause_queue()

    job = MediaJob(
        title="Download: Movie",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=["https://example.com/master.m3u8"],
        status=JobStatus.PAUSED,
    )
    qm.add_job(job, auto_start=False)
    qm._append_job_log(job, "$ N_m3u8DL-RE https://example.com/master.m3u8")
    qm._append_job_log(job, "09:51:59.060 INFO : Decrypting using MP4DECRYPT...")
    qm._append_job_log(job, "09:52:10.000 ERROR: Segment count check not pass")
    qm.save_persisted_jobs()

    assert job.log_file
    assert Path(job.log_file).is_file()
    report = qm.export_job_report(job.job_id)
    assert "Job Diagnostic Report" in report
    assert "Decrypting using MP4DECRYPT" in report
    assert "Segment count check not pass" in report

    # Restore in a new QueueManager and verify full log reloads from persistent .log file
    qm2 = QueueManager(max_concurrent=1, state_path=state_file)
    restored = qm2.get_job(job.job_id)
    assert restored is not None
    assert any("Decrypting using MP4DECRYPT" in line for line in restored.logs)


def test_queue_tab_filters_search_and_theme_highlighting(
    qapp: QApplication, tmp_path: Path
) -> None:
    qm = QueueManager(max_concurrent=1, state_path=tmp_path / "jobs.json")
    qm.pause_queue()
    tab = QueueTab(qm, theme="dark")

    job = MediaJob(
        title="Download: Demo",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=["https://example.com/a.m3u8"],
        status=JobStatus.PAUSED,
    )
    qm.add_job(job, auto_start=False)
    qm._append_job_log(job, "$ N_m3u8DL-RE https://example.com/a.m3u8")
    qm._append_job_log(job, "--- Stage [1/2]: Downloading Video ---")
    qm._append_job_log(job, "Vid 1920x1080 ------------------------------ 50/100 50.00% 5.0MBps")
    qm._append_job_log(job, "09:51:59.060 INFO : Decrypting using MP4DECRYPT...")
    qm._append_job_log(job, "09:52:00.000 ERROR: HTTP 403 Forbidden")
    tab.select_job(job.job_id)
    qapp.processEvents()

    # All lines shown by default
    assert "50/100" in tab.log_console.toPlainText()
    assert "HTTP 403" in tab.log_console.toPlainText()

    # Events & Errors hides progress bar line
    tab.log_filter_combo.setCurrentText("Events & Errors")
    assert "50/100" not in tab.log_console.toPlainText()
    assert "Decrypting using MP4DECRYPT" in tab.log_console.toPlainText()
    assert "HTTP 403" in tab.log_console.toPlainText()

    # Errors & Warnings keeps error, command, and stage lines, drops plain INFO
    tab.log_filter_combo.setCurrentText("Errors & Warnings")
    assert "HTTP 403" in tab.log_console.toPlainText()
    assert "Decrypting using MP4DECRYPT" not in tab.log_console.toPlainText()

    # Search filter works across lines
    tab.log_filter_combo.setCurrentText("All")
    tab.log_search_edit.setText("mp4decrypt")
    txt = tab.log_console.toPlainText()
    assert "Decrypting using MP4DECRYPT" in txt
    assert "HTTP 403" not in txt

    # Theme switch updates highlighter cleanly
    tab.set_theme("light")
    tab.set_theme("dark")
    tab.close()


def test_critical_phase_blocks_remove_and_protects_close(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    cfg = ConfigManager(tmp_path / "config.json")
    win = MainWindow(config_manager=cfg, probe_tools_on_start=False)
    win.queue_manager.pause_queue()

    job = MediaJob(
        title="Download: EncryptedMovie",
        tool_kind="n_m3u8dl_re",
        program="N_m3u8DL-RE",
        args=[],
        status=JobStatus.RUNNING,
        active_phase="decrypting",
    )
    win.queue_manager._jobs.append(job)
    win.queue_manager._job_map[job.job_id] = job

    assert job.is_critical_phase is True
    assert job.critical_phase_label == "Decrypting"
    assert len(win.queue_manager.critical_active_jobs()) == 1

    # QueueManager refuses to remove a running/decrypting job
    assert win.queue_manager.remove_job(job.job_id) is False
    assert win.queue_manager.get_job(job.job_id) is not None

    # Simulate user clicking "Keep Running (Recommended)" on closeEvent warning dialog
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: self.defaultButton())

    ev = QCloseEvent()
    win.closeEvent(ev)
    assert ev.isAccepted() is False  # Exit was blocked while decrypting!

    # Cleanup
    job.status = JobStatus.COMPLETED
    job.active_phase = ""
    win.close()
