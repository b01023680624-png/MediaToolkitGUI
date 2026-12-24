"""Batch Queue Manager tab with live progress bars, failure hints, and real-time job log console."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.parser import diagnose_failure
from app.core.queue_manager import JobStatus, MediaJob, QueueManager
from app.ui.widgets import SectionCard, StatusPill, open_folder_in_os


TOOL_LABELS = {
    "n_m3u8dl_re": "N_m3u8DL-RE",
    "ffmpeg": "FFmpeg",
    "mp4decrypt": "mp4decrypt",
}

STATUS_VARIANTS = {
    JobStatus.QUEUED: "muted",
    JobStatus.RUNNING: "info",
    JobStatus.PAUSED: "warn",
    JobStatus.COMPLETED: "ok",
    JobStatus.FAILED: "error",
    JobStatus.CANCELED: "warn",
}


class QueueTab(QWidget):
    """Displays and controls all queued, active, paused, failed, and completed batch jobs."""

    update_link_requested = Signal(str)
    mux_partial_requested = Signal(str)

    def __init__(self, queue_manager: QueueManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.queue = queue_manager
        self._selected_job_id: str | None = None
        self._row_by_job_id: dict[str, int] = {}

        self._build_ui()
        self._connect_queue_signals()
        self.rebuild_table()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 22, 28, 22)
        layout.setSpacing(12)

        title = QLabel("Queue & Logs")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Track downloads, conversions, and decryptions in real time. Paused and failed downloads keep all saved tracks & segments automatically."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.start_btn = QPushButton("Resume Queue")
        self.start_btn.setObjectName("SuccessButton")
        self.start_btn.clicked.connect(self.queue.start_queue)

        self.pause_btn = QPushButton("Pause Queue")
        self.pause_btn.clicked.connect(self.queue.pause_queue)

        self.stop_all_btn = QPushButton("Cancel All")
        self.stop_all_btn.setObjectName("DangerButton")
        self.stop_all_btn.clicked.connect(self.queue.cancel_all)

        self.clear_btn = QPushButton("Clear Completed")
        self.clear_btn.clicked.connect(self.queue.clear_finished)

        conc_lbl = QLabel("Parallel Jobs:")
        self.conc_spin = QSpinBox()
        self.conc_spin.setRange(1, 8)
        self.conc_spin.setValue(self.queue.max_concurrent)
        self.conc_spin.valueChanged.connect(self.queue.set_max_concurrent)

        toolbar.addWidget(self.start_btn)
        toolbar.addWidget(self.pause_btn)
        toolbar.addWidget(self.stop_all_btn)
        toolbar.addWidget(self.clear_btn)
        toolbar.addStretch()
        toolbar.addWidget(conc_lbl)
        toolbar.addWidget(self.conc_spin)
        layout.addLayout(toolbar)

        splitter = QSplitter(Qt.Orientation.Vertical)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Job", "Tool", "Status", "Progress", "Details", "Actions"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 150)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        splitter.addWidget(self.table)

        # Output Console Card
        console_card = SectionCard()
        con_hdr = QHBoxLayout()
        self.console_title = QLabel("Output Console — Select a job above to view logs")
        self.console_title.setObjectName("SectionTitle")
        self.update_link_btn = QPushButton("Update Link")
        self.update_link_btn.clicked.connect(self._on_update_link)
        self.update_link_btn.setVisible(False)
        self.mux_partial_btn = QPushButton("Mux Downloaded")
        self.mux_partial_btn.setObjectName("SuccessButton")
        self.mux_partial_btn.clicked.connect(self._on_mux_partial)
        self.mux_partial_btn.setVisible(False)
        self.open_dir_btn = QPushButton("Open Folder")
        self.open_dir_btn.clicked.connect(self._open_selected_folder)
        self.copy_cmd_btn = QPushButton("Copy Command")
        self.copy_cmd_btn.clicked.connect(self._copy_selected_command)
        self.copy_log_btn = QPushButton("Copy Logs")
        self.copy_log_btn.clicked.connect(self._copy_selected_logs)
        con_hdr.addWidget(self.console_title, 1)
        con_hdr.addWidget(self.update_link_btn)
        con_hdr.addWidget(self.mux_partial_btn)
        con_hdr.addWidget(self.open_dir_btn)
        con_hdr.addWidget(self.copy_cmd_btn)
        con_hdr.addWidget(self.copy_log_btn)
        console_card.body_layout().addLayout(con_hdr)

        # Per-track checklist strip
        self.tracks_lbl = QLabel("")
        self.tracks_lbl.setObjectName("InfoText")
        self.tracks_lbl.setWordWrap(True)
        self.tracks_lbl.setVisible(False)
        console_card.body_layout().addWidget(self.tracks_lbl)

        # Human-friendly failure diagnosis banner
        self.diag_banner = QFrame()
        self.diag_banner.setObjectName("AlertBanner")
        db_l = QHBoxLayout(self.diag_banner)
        db_l.setContentsMargins(12, 8, 12, 8)
        self.diag_lbl = QLabel("")
        self.diag_lbl.setObjectName("AlertText")
        self.diag_lbl.setWordWrap(True)
        db_l.addWidget(self.diag_lbl, 1)
        self.diag_banner.setVisible(False)
        console_card.body_layout().addWidget(self.diag_banner)

        self.log_console = QPlainTextEdit()
        self.log_console.setObjectName("LogConsole")
        self.log_console.setReadOnly(True)
        self.log_console.setPlaceholderText("Job command and real-time output will appear here...")
        console_card.body_layout().addWidget(self.log_console)

        splitter.addWidget(console_card)
        splitter.setSizes([310, 260])
        layout.addWidget(splitter, 1)

    def _connect_queue_signals(self) -> None:
        self.queue.job_added.connect(self._on_job_added)
        self.queue.job_updated.connect(self._on_job_updated)
        self.queue.job_log_appended.connect(self._on_log_appended)
        self.queue.queue_changed.connect(self._on_queue_changed)

    def select_job(self, job_id: str) -> None:
        self._selected_job_id = job_id
        row = self._row_by_job_id.get(job_id)
        if row is not None and row < self.table.rowCount():
            self.table.selectRow(row)
        self._load_selected_logs()

    def _on_job_added(self, job_id: str) -> None:
        self.rebuild_table()
        self.select_job(job_id)

    def _on_queue_changed(self) -> None:
        self._sync_toolbar_state()
        if len(self.queue.jobs()) != self.table.rowCount():
            self.rebuild_table()

    def _sync_toolbar_state(self) -> None:
        self.start_btn.setEnabled(self.queue.paused or self.queue.queued_count() > 0)
        self.pause_btn.setEnabled(not self.queue.paused)
        self.conc_spin.blockSignals(True)
        self.conc_spin.setValue(self.queue.max_concurrent)
        self.conc_spin.blockSignals(False)

    def rebuild_table(self) -> None:
        jobs = self.queue.jobs()
        self._row_by_job_id.clear()
        self.table.setRowCount(len(jobs))

        for row, job in enumerate(jobs):
            self._row_by_job_id[job.job_id] = row
            self._populate_row(row, job)
            self.table.setRowHeight(row, 46)

        if self._selected_job_id and self._selected_job_id in self._row_by_job_id:
            self.table.selectRow(self._row_by_job_id[self._selected_job_id])
            self._refresh_console_header()
        elif jobs and not self._selected_job_id:
            self.select_job(jobs[-1].job_id)
        elif not jobs:
            self._selected_job_id = None
            self.console_title.setText("Output Console — Select a job above to view logs")
            self.diag_banner.setVisible(False)
            self.log_console.clear()

        self._sync_toolbar_state()

    def _populate_row(self, row: int, job: MediaJob) -> None:
        title_item = QTableWidgetItem(f"{job.title}  ({job.created_at})")
        title_item.setData(Qt.ItemDataRole.UserRole, job.job_id)
        title_item.setToolTip(job.command_preview)
        self.table.setItem(row, 0, title_item)

        tool_item = QTableWidgetItem(TOOL_LABELS.get(job.tool_kind, job.tool_kind))
        tool_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, 1, tool_item)

        pill_wrap = QWidget()
        pill_l = QHBoxLayout(pill_wrap)
        pill_l.setContentsMargins(6, 6, 6, 6)
        pill = StatusPill(job.status.value, STATUS_VARIANTS.get(job.status, "muted"))
        pill_l.addWidget(pill)
        self.table.setCellWidget(row, 2, pill_wrap)

        bar_wrap = QWidget()
        bar_l = QHBoxLayout(bar_wrap)
        bar_l.setContentsMargins(6, 10, 6, 10)
        pbar = QProgressBar()
        if job.status == JobStatus.RUNNING and job.progress < 0:
            pbar.setRange(0, 0)
        else:
            pbar.setRange(0, 100)
            pbar.setValue(max(0, min(100, int(round(job.progress)))))
        bar_l.addWidget(pbar)
        self.table.setCellWidget(row, 3, bar_wrap)

        detail_item = QTableWidgetItem(job.detail)
        detail_item.setToolTip(job.detail)
        self.table.setItem(row, 4, detail_item)

        actions_wrap = QWidget()
        act_l = QHBoxLayout(actions_wrap)
        act_l.setContentsMargins(4, 4, 4, 4)
        act_l.setSpacing(4)

        if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
            pause_btn = QPushButton("Pause")
            pause_btn.setObjectName("WarningButton")
            pause_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.pause_job(jid))
            cancel_btn = QPushButton("Cancel")
            cancel_btn.setObjectName("DangerButton")
            cancel_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.cancel_job(jid))
            act_l.addWidget(pause_btn)
            act_l.addWidget(cancel_btn)
        elif job.status in (JobStatus.PAUSED, JobStatus.FAILED, JobStatus.CANCELED) and job.download_plan is not None:
            resume_btn = QPushButton("Resume")
            resume_btn.setObjectName("SuccessButton")
            resume_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.resume_job(jid))
            rem_btn = QPushButton("Remove")
            rem_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.remove_job(jid))
            act_l.addWidget(resume_btn)
            act_l.addWidget(rem_btn)
        elif job.status == JobStatus.PAUSED:
            resume_btn = QPushButton("Resume")
            resume_btn.setObjectName("SuccessButton")
            resume_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.resume_job(jid))
            cancel_btn = QPushButton("Cancel")
            cancel_btn.setObjectName("DangerButton")
            cancel_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.cancel_job(jid))
            act_l.addWidget(resume_btn)
            act_l.addWidget(cancel_btn)
        else:
            retry_btn = QPushButton("Retry")
            retry_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.retry_job(jid))
            rem_btn = QPushButton("Remove")
            rem_btn.clicked.connect(lambda _=False, jid=job.job_id: self.queue.remove_job(jid))
            act_l.addWidget(retry_btn)
            act_l.addWidget(rem_btn)

        self.table.setCellWidget(row, 5, actions_wrap)

    def _on_job_updated(self, job_id: str) -> None:
        row = self._row_by_job_id.get(job_id)
        job = self.queue.get_job(job_id)
        if row is None or job is None or row >= self.table.rowCount():
            self.rebuild_table()
            return
        self._populate_row(row, job)
        if job_id == self._selected_job_id:
            self._refresh_console_header()
        self._sync_toolbar_state()

    def _on_selection_changed(self) -> None:
        selected = self.table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        item = self.table.item(row, 0)
        if item is not None:
            self._selected_job_id = item.data(Qt.ItemDataRole.UserRole)
            self._load_selected_logs()

    def _refresh_console_header(self) -> None:
        if not self._selected_job_id:
            return
        job = self.queue.get_job(self._selected_job_id)
        if not job:
            return
        self.console_title.setText(f"Output — {job.title}  [{job.status.value}]")
        self.open_dir_btn.setEnabled(bool(job.output_hint or job.working_dir))

        can_update_link = (
            job.download_plan is not None
            and job.status in (JobStatus.PAUSED, JobStatus.FAILED, JobStatus.CANCELED)
        )
        self.update_link_btn.setVisible(can_update_link)
        self.mux_partial_btn.setVisible(job.can_mux_partial)

        if job.download_plan is not None and job.download_plan.tracks:
            self.tracks_lbl.setText(job.download_plan.track_summary_text())
            self.tracks_lbl.setVisible(True)
        else:
            self.tracks_lbl.setVisible(False)

        if job.status == JobStatus.FAILED:
            hint = diagnose_failure(job.tool_kind, job.logs)
            if hint:
                self.diag_lbl.setText(f"Tip: {hint}")
                self.diag_banner.setVisible(True)
            else:
                self.diag_banner.setVisible(False)
        else:
            self.diag_banner.setVisible(False)

    def _on_update_link(self) -> None:
        if self._selected_job_id:
            self.update_link_requested.emit(self._selected_job_id)

    def _on_mux_partial(self) -> None:
        if self._selected_job_id:
            self.mux_partial_requested.emit(self._selected_job_id)

    def _load_selected_logs(self) -> None:
        if not self._selected_job_id:
            return
        job = self.queue.get_job(self._selected_job_id)
        if not job:
            return
        self._refresh_console_header()
        self.log_console.setPlainText("\n".join(job.logs))
        sb = self.log_console.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_log_appended(self, job_id: str, line: str) -> None:
        if job_id != self._selected_job_id:
            return
        self.log_console.appendPlainText(line)
        sb = self.log_console.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _open_selected_folder(self) -> None:
        if not self._selected_job_id:
            return
        job = self.queue.get_job(self._selected_job_id)
        if job:
            open_folder_in_os(job.output_hint or job.working_dir)

    def _copy_selected_command(self) -> None:
        if not self._selected_job_id:
            return
        job = self.queue.get_job(self._selected_job_id)
        if job:
            QApplication.clipboard().setText(job.command_preview)

    def _copy_selected_logs(self) -> None:
        text = self.log_console.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
