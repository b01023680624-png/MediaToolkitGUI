"""Main application window with clean top navigation bar, Dark/Light toggle, and live bottom activity bar."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.config import ConfigManager
from app.core.download_history import DownloadHistory, DuplicateMatch
from app.core.parser import diagnose_failure
from app.core.queue_manager import JobStatus, MediaJob, QueueManager
from app.core.tools import ToolInfo, detect_all_tools
from app.ui.edit_tracks_dialog import EditTracksDialog
from app.ui.send_log_dialog import SendLogDialog
from app.ui.tabs.decrypt_tab import DecryptTab
from app.ui.tabs.downloader_tab import DownloaderTab
from app.ui.tabs.ffmpeg_tab import FfmpegTab
from app.ui.tabs.queue_tab import QueueTab
from app.ui.tabs.settings_tab import SettingsTab
from app.ui.theme import get_stylesheet
from app.ui.update_dialog import UpdateDialog
from app.ui.widgets import StatusPill, open_folder_in_os
from app.version import APP_NAME, APP_VERSION


class MainWindow(QMainWindow):
    """Primary desktop window with modern top-bar navigation and live bottom activity strip."""

    def __init__(
        self,
        config_manager: ConfigManager | None = None,
        probe_tools_on_start: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config_manager = config_manager or ConfigManager()
        jobs_state_path = self.config_manager.config_path.parent / "jobs_state.json"
        history_path = self.config_manager.config_path.parent / "download_history.json"
        self.queue_manager = QueueManager(
            max_concurrent=self.config_manager.config.max_concurrent_jobs,
            state_path=jobs_state_path,
            parent=self,
        )
        self.download_history = DownloadHistory(history_path)
        for existing_job in self.queue_manager.jobs():
            self.download_history.record_job(existing_job)

        self.tools: dict[str, ToolInfo] = {}
        self._tracked_job_id: str | None = None

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(1100, 760)
        self.setMinimumSize(860, 580)

        self._build_ui()
        self._connect_signals()
        self.downloader_tab.set_duplicate_checker(self._check_duplicate_download)
        self.settings_tab.update_history_count(len(self.download_history.entries()))
        self._apply_theme(self.config_manager.config.theme)
        self.refresh_tools(probe_versions=probe_tools_on_start)
        self._restore_unfinished_banner()

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Clean Top Navigation Bar
        top_bar = QFrame(self)
        top_bar.setObjectName("TopBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(20, 10, 20, 10)
        top_layout.setSpacing(8)

        brand = QLabel(APP_NAME)
        brand.setObjectName("AppTitle")
        top_layout.addWidget(brand)
        top_layout.addSpacing(14)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        nav_items = [
            ("Download", 0),
            ("FFmpeg", 1),
            ("Decrypt", 2),
            ("Queue", 3),
            ("Settings", 4),
        ]
        self.nav_buttons: list[QPushButton] = []
        for label, idx in nav_items:
            btn = QPushButton(label, top_bar)
            btn.setObjectName("NavTab")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.nav_group.addButton(btn, idx)
            self.nav_buttons.append(btn)
            top_layout.addWidget(btn)

        self.nav_buttons[0].setChecked(True)
        top_layout.addStretch()

        # Compact clickable Tools Health pill
        self.tools_pill = StatusPill("Checking tools...", "muted")
        self.tools_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tools_pill.mousePressEvent = lambda _e: self._switch_page(4)  # type: ignore[assignment]
        top_layout.addWidget(self.tools_pill)

        # One-click Update button
        self.update_btn = QPushButton("Update", top_bar)
        self.update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_btn.clicked.connect(self._open_update_dialog)
        top_layout.addWidget(self.update_btn)

        # Dark / Light mode toggle
        self.theme_btn = QPushButton("Light Mode", top_bar)
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.clicked.connect(self._toggle_theme)
        top_layout.addWidget(self.theme_btn)

        root_layout.addWidget(top_bar)

        # Stacked Page Content
        self.stack = QStackedWidget(self)
        cfg = self.config_manager.config
        self.downloader_tab = DownloaderTab(cfg, self)
        self.ffmpeg_tab = FfmpegTab(cfg, self)
        self.decrypt_tab = DecryptTab(cfg, self)
        self.queue_tab = QueueTab(self.queue_manager, theme=cfg.theme, parent=self)
        self.settings_tab = SettingsTab(self.config_manager, self)

        self.stack.addWidget(self.downloader_tab)
        self.stack.addWidget(self.ffmpeg_tab)
        self.stack.addWidget(self.decrypt_tab)
        self.stack.addWidget(self.queue_tab)
        self.stack.addWidget(self.settings_tab)
        root_layout.addWidget(self.stack, 1)

        # Docked Bottom Live Activity Bar (visible whenever a job runs or completes/fails)
        self.activity_bar = QFrame(self)
        self.activity_bar.setObjectName("ActivityBar")
        act_layout = QHBoxLayout(self.activity_bar)
        act_layout.setContentsMargins(20, 10, 20, 10)
        act_layout.setSpacing(12)

        self.act_pill = StatusPill("Ready", "muted")
        self.act_title = QLabel("Idle")
        self.act_title.setObjectName("SectionTitle")
        self.act_detail = QLabel("")
        self.act_detail.setObjectName("MutedLabel")

        self.act_progress = QProgressBar()
        self.act_progress.setRange(0, 100)
        self.act_progress.setFixedWidth(180)

        self.act_open_btn = QPushButton("Open Folder")
        self.act_open_btn.clicked.connect(self._open_tracked_folder)
        self.act_logs_btn = QPushButton("View Logs")
        self.act_logs_btn.clicked.connect(self._view_tracked_logs)
        self.act_pause_btn = QPushButton("Pause")
        self.act_pause_btn.setObjectName("WarningButton")
        self.act_pause_btn.clicked.connect(self._pause_tracked_job)
        self.act_resume_btn = QPushButton("Resume")
        self.act_resume_btn.setObjectName("SuccessButton")
        self.act_resume_btn.clicked.connect(self._resume_tracked_job)
        self.act_resume_btn.setVisible(False)
        self.act_cancel_btn = QPushButton("Cancel")
        self.act_cancel_btn.setObjectName("DangerButton")
        self.act_cancel_btn.clicked.connect(self._cancel_tracked_job)

        act_layout.addWidget(self.act_pill)
        act_layout.addWidget(self.act_title)
        act_layout.addWidget(self.act_detail, 1)
        act_layout.addWidget(self.act_progress)
        act_layout.addWidget(self.act_pause_btn)
        act_layout.addWidget(self.act_resume_btn)
        act_layout.addWidget(self.act_open_btn)
        act_layout.addWidget(self.act_logs_btn)
        act_layout.addWidget(self.act_cancel_btn)

        self.activity_bar.setVisible(False)
        root_layout.addWidget(self.activity_bar)

    def _connect_signals(self) -> None:
        self.nav_group.idClicked.connect(self._switch_page)
        self.downloader_tab.job_submitted.connect(self._on_job_submitted)
        self.downloader_tab.pause_requested.connect(self._request_pause_job)
        self.downloader_tab.resume_requested.connect(self.queue_manager.resume_job)
        self.downloader_tab.edit_tracks_requested.connect(self._open_edit_tracks_dialog)
        self.downloader_tab.update_link_requested.connect(self._prompt_update_link_and_resume)
        self.downloader_tab.mux_partial_requested.connect(self._mux_partial_job)
        self.downloader_tab.cancel_requested.connect(self._request_cancel_job)
        self.downloader_tab.view_logs_requested.connect(self._open_job_logs)
        self.downloader_tab.send_log_requested.connect(self._open_send_log_dialog)
        self.queue_tab.edit_tracks_requested.connect(self._open_edit_tracks_dialog)
        self.queue_tab.update_link_requested.connect(self._prompt_update_link_and_resume)
        self.queue_tab.mux_partial_requested.connect(self._mux_partial_job)
        self.queue_tab.send_log_requested.connect(self._open_send_log_dialog)
        self.queue_tab.pause_requested.connect(self._request_pause_job)
        self.queue_tab.cancel_requested.connect(self._request_cancel_job)
        self.queue_tab.remove_requested.connect(self._request_remove_job)
        self.queue_tab.cancel_all_requested.connect(self._request_cancel_all)
        self.ffmpeg_tab.job_submitted.connect(self._on_job_submitted)
        self.decrypt_tab.job_submitted.connect(self._on_job_submitted)
        self.settings_tab.settings_saved.connect(self._on_settings_saved)
        self.settings_tab.detect_requested.connect(lambda _: self.refresh_tools(probe_versions=True))
        self.settings_tab.clear_history_requested.connect(self._clear_download_history)
        self.queue_manager.queue_changed.connect(self._update_queue_badge)
        self.queue_manager.job_updated.connect(self._update_activity_bar)

    def _restore_unfinished_banner(self) -> None:
        self._update_queue_badge()
        # Surface the most recent paused or failed download right on the Download screen!
        for job in reversed(self.queue_manager.jobs()):
            if job.tool_kind == "n_m3u8dl_re" and job.status in (JobStatus.PAUSED, JobStatus.FAILED):
                self._tracked_job_id = job.job_id
                self._update_activity_bar(job.job_id)
                break

    def _open_edit_tracks_dialog(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job or job.download_plan is None:
            return
        if job.status == JobStatus.COMPLETED:
            return

        if job.status == JobStatus.RUNNING:
            if job.is_critical_phase:
                if not self._confirm_interrupt_critical_job(job, "Pause && Edit"):
                    return
            else:
                reply = QMessageBox.question(
                    self,
                    "Pause to Edit Tracks?",
                    f'"{job.title}" is currently downloading.\n\n'
                    "Pause it now so you can edit its selected tracks? "
                    "All already-downloaded segments and tracks will be kept.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
            self.queue_manager.pause_job(job_id)
            QApplication.processEvents()
            if job.status == JobStatus.RUNNING:
                QMessageBox.information(
                    self,
                    "Pausing Download",
                    "The download is pausing now. Click 'Edit Tracks' again once it shows Paused.",
                )
                return

        dlg = EditTracksDialog(job, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        try:
            if dlg.result_mode == "probed" and dlg.probed_result is not None:
                self.queue_manager.update_job_tracks(
                    job_id,
                    probed=dlg.probed_result,
                    selected_video=dlg.selected_video,
                    selected_audios=dlg.selected_audios,
                    selected_subtitles=dlg.selected_subtitles,
                    mux_format=dlg.chosen_mux_format,
                    save_name=dlg.chosen_save_name,
                    auto_resume=dlg.resume_after_save,
                )
            else:
                self.queue_manager.update_job_tracks(
                    job_id,
                    kept_track_ids=dlg.kept_track_ids,
                    mux_format=dlg.chosen_mux_format,
                    save_name=dlg.chosen_save_name,
                    auto_resume=dlg.resume_after_save,
                )
        except Exception as exc:
            QMessageBox.warning(self, "Could Not Update Tracks", str(exc))

    def _open_send_log_dialog(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job:
            return
        try:
            dlg = SendLogDialog(
                job,
                github_repo=self.config_manager.config.update_source,
                parent=self,
            )
            dlg.exec()
        except Exception as exc:
            QMessageBox.warning(self, "Could Not Open Send Log", str(exc))

    def _prompt_update_link_and_resume(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job or job.download_plan is None:
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Update Link & Resume — {job.title}")
        dlg.resize(620, 260)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)

        info_lbl = QLabel(
            "Paste a fresh stream URL or full N_m3u8DL-RE / curl command (for example if the old token expired).\n"
            "All already-completed tracks and downloaded segments will be kept and skipped automatically!"
        )
        info_lbl.setWordWrap(True)
        v.addWidget(info_lbl)

        editor = QPlainTextEdit()
        editor.setObjectName("CodeBox")
        editor.setPlaceholderText('Paste new URL or full N_m3u8DL-RE "..." -H "..." --key ... command...')
        editor.setPlainText(job.download_plan.options.input_source)
        v.addWidget(editor, 1)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = btns.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("Save && Resume")
        ok_btn.setObjectName("SuccessButton")
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        v.addWidget(btns)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            try:
                self.queue_manager.update_job_source_and_resume(job_id, editor.toPlainText())
            except Exception as exc:
                QMessageBox.warning(self, "Could Not Update Link", str(exc))

    def _mux_partial_job(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job or job.download_plan is None:
            return
        done = job.download_plan.completed_tracks()
        names = ", ".join(t.label for t in done)
        reply = QMessageBox.question(
            self,
            "Mux Downloaded Tracks",
            f"Mux the {len(done)} track(s) already saved on disk?\n\n{names}\n\n"
            "Missing/failed tracks will be skipped.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            self.queue_manager.mux_downloaded_so_far(job_id)
        except Exception as exc:
            QMessageBox.warning(self, "Mux Failed", str(exc))

    def _open_job_logs(self, job_id: str) -> None:
        self._switch_page(3)
        self.queue_tab.select_job(job_id)

    def _switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        if 0 <= index < len(self.nav_buttons):
            self.nav_buttons[index].setChecked(True)

    def _apply_theme(self, theme: str) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(get_stylesheet(theme))  # type: ignore[attr-defined]
        self.queue_tab.set_theme(theme)
        self.theme_btn.setText("Dark Mode" if theme == "light" else "Light Mode")

    def _toggle_theme(self) -> None:
        new_theme = "light" if self.config_manager.config.theme == "dark" else "dark"
        self.config_manager.config.theme = new_theme
        self.config_manager.save()
        self._apply_theme(new_theme)

    # ── Critical-Phase Protection (Decrypting / Merging / Muxing) ─────────────────

    def _confirm_interrupt_critical_job(self, job: MediaJob, action_label: str) -> bool:
        """Ask before interrupting a job that is actively decrypting, merging, or muxing."""
        if not job.is_critical_phase:
            return True
        phase = job.critical_phase_label or "Finalizing"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(f"{phase} In Progress — Protected")
        box.setText(f'"{job.title}" is currently {phase.lower()}!')
        box.setInformativeText(
            f"All segments are already downloaded. Waiting a moment lets {phase.lower()} finish cleanly.\n\n"
            f"If you {action_label.lower()} now, your downloaded segments are still kept so you can resume, "
            f"but the {phase.lower()} step will have to restart."
        )
        keep_btn = box.addButton("Keep Running (Recommended)", QMessageBox.ButtonRole.RejectRole)
        proceed_btn = box.addButton(f"{action_label} Anyway", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(keep_btn)
        box.setEscapeButton(keep_btn)
        box.exec()
        return box.clickedButton() == proceed_btn

    def _request_pause_job(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job:
            return
        if not self._confirm_interrupt_critical_job(job, "Pause"):
            return
        self.queue_manager.pause_job(job_id)

    def _request_cancel_job(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job:
            return
        if not self._confirm_interrupt_critical_job(job, "Cancel"):
            return
        self.queue_manager.cancel_job(job_id)

    def _request_remove_job(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job:
            return
        if job.status == JobStatus.RUNNING or job.is_critical_phase:
            phase = job.critical_phase_label or "running"
            QMessageBox.warning(
                self,
                "Cannot Remove Active Job",
                f'"{job.title}" is currently {phase.lower()} and cannot be removed.\n\n'
                "Wait for it to finish (or pause it first) before removing it from the queue.",
            )
            return

        if (
            job.download_plan is not None
            and job.status in (JobStatus.PAUSED, JobStatus.FAILED, JobStatus.CANCELED)
        ):
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Remove Unfinished Download?")
            box.setText(f'Remove "{job.title}" from the queue?')
            box.setInformativeText(
                "This download still has saved tracks/segments on disk so it can be resumed later.\n"
                "Choose whether to keep or delete its temporary files."
            )
            keep_in_queue = box.addButton("Keep in Queue", QMessageBox.ButtonRole.RejectRole)
            remove_keep = box.addButton("Remove (Keep Saved Files)", QMessageBox.ButtonRole.AcceptRole)
            remove_del = box.addButton("Remove && Delete Temp Files", QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(keep_in_queue)
            box.setEscapeButton(keep_in_queue)
            box.exec()
            clicked = box.clickedButton()
            if clicked == remove_keep:
                self.queue_manager.remove_job(job_id, delete_workspace=False)
            elif clicked == remove_del:
                self.queue_manager.remove_job(job_id, delete_workspace=True)
            return

        self.queue_manager.remove_job(job_id)

    def _request_cancel_all(self) -> None:
        critical = self.queue_manager.critical_active_jobs()
        if critical:
            listing = "\n".join(f"• {j.title} ({j.critical_phase_label})" for j in critical)
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Decryption / Merging In Progress")
            box.setText("One or more jobs are actively finalizing:")
            box.setInformativeText(
                f"{listing}\n\n"
                "Waiting a moment lets these steps finish cleanly without having to re-run decryption/merging."
            )
            keep_btn = box.addButton("Keep Running (Recommended)", QMessageBox.ButtonRole.RejectRole)
            cancel_btn = box.addButton("Cancel All Anyway", QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(keep_btn)
            box.setEscapeButton(keep_btn)
            box.exec()
            if box.clickedButton() != cancel_btn:
                return
        self.queue_manager.cancel_all()

    def _open_update_dialog(self) -> None:
        critical = self.queue_manager.critical_active_jobs()
        if critical:
            listing = "\n".join(f"• {j.title} ({j.critical_phase_label})" for j in critical)
            QMessageBox.warning(
                self,
                "Wait Until Decryption Finishes",
                f"Cannot update/restart while jobs are actively decrypting, merging, or muxing:\n\n{listing}\n\n"
                "Please wait for this step to finish first.",
            )
            return
        dlg = UpdateDialog(self.config_manager, self)
        dlg.tools_updated.connect(lambda: self.refresh_tools(probe_versions=True))
        dlg.exec()

    def _check_duplicate_download(
        self, url: str, save_name: str, save_dir: str, mux_format: str
    ) -> DuplicateMatch | None:
        return self.download_history.find_duplicate(
            url=url,
            save_name=save_name,
            save_dir=save_dir,
            mux_format=mux_format,
            queue_jobs=self.queue_manager.jobs(),
        )

    def _clear_download_history(self) -> None:
        self.download_history.clear()
        self.settings_tab.update_history_count(0)
        self.downloader_tab.refresh_duplicate_warning()

    def _on_job_submitted(self, job: MediaJob, open_queue: bool) -> None:
        self._tracked_job_id = job.job_id
        self.queue_manager.add_job(job, auto_start=True)
        self.download_history.record_job(job)
        self.settings_tab.update_history_count(len(self.download_history.entries()))
        self.downloader_tab.refresh_duplicate_warning()
        self._update_activity_bar(job.job_id)
        if open_queue:
            self._switch_page(3)
            self.queue_tab.select_job(job.job_id)

    def _update_activity_bar(self, job_id: str) -> None:
        job = self.queue_manager.get_job(job_id)
        if not job:
            return

        if job.tool_kind == "n_m3u8dl_re":
            self.download_history.update_job_status(job)
            self.downloader_tab.update_live_progress(job)
            self.downloader_tab.refresh_duplicate_warning()

        if self._tracked_job_id and job_id != self._tracked_job_id:
            return

        self.activity_bar.setVisible(True)
        self.act_title.setText(job.title)
        if job.status == JobStatus.RUNNING and job.progress < 0:
            self.act_progress.setRange(0, 0)
        else:
            self.act_progress.setRange(0, 100)
            self.act_progress.setValue(max(0, min(100, int(round(job.progress)))))

        if job.is_critical_phase:
            self.act_pill.set_status(f"{job.critical_phase_label}...", "warn")
        else:
            variant = {
                JobStatus.QUEUED: "muted",
                JobStatus.RUNNING: "info",
                JobStatus.PAUSED: "warn",
                JobStatus.COMPLETED: "ok",
                JobStatus.FAILED: "error",
                JobStatus.CANCELED: "warn",
            }.get(job.status, "muted")
            self.act_pill.set_status(job.status.value, variant)

        detail_text = job.detail
        if job.status == JobStatus.FAILED:
            hint = diagnose_failure(job.tool_kind, job.logs)
            if hint:
                detail_text = hint
        self.act_detail.setText(detail_text)

        self.act_pause_btn.setVisible(job.status in (JobStatus.QUEUED, JobStatus.RUNNING))
        self.act_resume_btn.setVisible(
            job.status in (JobStatus.PAUSED, JobStatus.FAILED, JobStatus.CANCELED)
            and job.download_plan is not None
            or job.status == JobStatus.PAUSED
        )
        self.act_cancel_btn.setVisible(
            job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.PAUSED)
        )
        self.act_open_btn.setVisible(bool(job.output_hint or job.working_dir))

    def _pause_tracked_job(self) -> None:
        if self._tracked_job_id:
            self._request_pause_job(self._tracked_job_id)

    def _resume_tracked_job(self) -> None:
        if self._tracked_job_id:
            self.queue_manager.resume_job(self._tracked_job_id)

    def _open_tracked_folder(self) -> None:
        if not self._tracked_job_id:
            return
        job = self.queue_manager.get_job(self._tracked_job_id)
        if job:
            open_folder_in_os(job.output_hint or job.working_dir)

    def _view_tracked_logs(self) -> None:
        self._switch_page(3)
        if self._tracked_job_id:
            self.queue_tab.select_job(self._tracked_job_id)

    def _cancel_tracked_job(self) -> None:
        if self._tracked_job_id:
            self._request_cancel_job(self._tracked_job_id)

    def _on_settings_saved(self) -> None:
        cfg = self.config_manager.config
        self.queue_manager.set_max_concurrent(cfg.max_concurrent_jobs)
        self.downloader_tab.apply_config_defaults(cfg)
        self.ffmpeg_tab.apply_config_defaults(cfg)
        self.decrypt_tab.apply_config_defaults(cfg)
        self.refresh_tools(probe_versions=True)

    def refresh_tools(self, probe_versions: bool = True) -> None:
        self.tools = detect_all_tools(
            self.config_manager.config.tools, probe_versions=probe_versions
        )
        self.downloader_tab.set_tools(self.tools)
        self.ffmpeg_tab.set_tools(self.tools)
        self.decrypt_tab.set_tools(self.tools)
        self.settings_tab.update_tool_statuses(self.tools)

        required = ("n_m3u8dl_re", "ffmpeg", "mp4decrypt")
        ready_count = sum(1 for k in required if self.tools.get(k) and self.tools[k].found)
        if ready_count == len(required):
            self.tools_pill.set_status("3/3 Tools Ready", "ok")
        else:
            self.tools_pill.set_status(f"{ready_count}/3 Tools Ready — Setup", "warn")

    def _update_queue_badge(self) -> None:
        active = self.queue_manager.active_count()
        queued = self.queue_manager.queued_count()
        total = active + queued
        btn = self.nav_buttons[3]
        btn.setText(f"Queue ({total})" if total > 0 else "Queue")

    def closeEvent(self, event: QCloseEvent) -> None:
        critical = self.queue_manager.critical_active_jobs()
        if critical:
            listing = "\n".join(f"• {j.title} ({j.critical_phase_label})" for j in critical)
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Decryption / Merging In Progress — Protected")
            box.setText("Cannot safely exit while decryption, merging, or muxing is in progress:")
            box.setInformativeText(
                f"{listing}\n\n"
                "Waiting a moment lets this finish cleanly. Even though saved segments are preserved for Resume, "
                "exiting now will force decryption/merging to restart from the beginning."
            )
            keep_btn = box.addButton("Keep Running (Recommended)", QMessageBox.ButtonRole.RejectRole)
            exit_btn = box.addButton("Pause, Save && Exit Anyway", QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(keep_btn)
            box.setEscapeButton(keep_btn)
            box.exec()
            if box.clickedButton() != exit_btn:
                event.ignore()
                return
            self.queue_manager.pause_all_for_exit()
            event.accept()
            return

        if self.queue_manager.active_count() > 0:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Jobs Still Running")
            box.setText("One or more jobs are still running.")
            box.setInformativeText(
                "Pause and save progress so you can resume them next time you open MediaToolkit GUI?"
            )
            keep_btn = box.addButton("Keep Running", QMessageBox.ButtonRole.RejectRole)
            exit_btn = box.addButton("Pause, Save && Exit", QMessageBox.ButtonRole.AcceptRole)
            box.setDefaultButton(keep_btn)
            box.setEscapeButton(keep_btn)
            box.exec()
            if box.clickedButton() != exit_btn:
                event.ignore()
                return
            self.queue_manager.pause_all_for_exit()
        event.accept()
