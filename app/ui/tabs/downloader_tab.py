"""Polished N_m3u8DL-RE Downloader tab with interactive Quality/Audio/Subtitle picker and Pause/Resume."""

from __future__ import annotations

import shlex
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.core.commands import (
    DownloaderOptions,
    build_n_m3u8dl_command,
    format_command,
    parse_lines,
)
from app.core.config import AppConfig
from app.core.download_history import DuplicateMatch
from app.core.download_pipeline import create_download_plan
from app.core.parser import ParsedCommand, diagnose_failure, parse_pasted_command
from app.core.queue_manager import JobStatus, MediaJob
from app.core.streams import (
    StreamProbeResult,
    StreamTrack,
    build_multi_track_selector,
    build_video_selector,
    probe_streams,
)
from app.core.tools import ToolInfo
from app.ui.stream_picker import StreamPickerWidget
from app.ui.widgets import (
    CollapsibleSection,
    CommandPreviewBox,
    PathPicker,
    SectionCard,
    StatusPill,
    make_scroll_page,
    open_folder_in_os,
)


class _StreamProbeWorker(QThread):
    """Runs N_m3u8DL-RE --skip-download in the background to list available Video/Audio/Subtitle tracks."""

    probe_succeeded = Signal(object)  # StreamProbeResult
    probe_failed = Signal(str)

    def __init__(
        self,
        executable: str,
        options: DownloaderOptions,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._executable = executable
        self._options = options

    def run(self) -> None:
        try:
            result = probe_streams(self._executable, self._options)
            self.probe_succeeded.emit(result)
        except Exception as exc:
            self.probe_failed.emit(str(exc))


class DownloaderTab(QWidget):
    """Polished Stream Downloader with interactive Quality/Audio/Subtitle picker and smart Pause/Resume."""

    job_submitted = Signal(object, bool)  # (MediaJob, open_queue_tab)
    pause_requested = Signal(str)  # job_id
    resume_requested = Signal(str)  # job_id
    edit_tracks_requested = Signal(str)  # job_id
    update_link_requested = Signal(str)  # job_id
    mux_partial_requested = Signal(str)  # job_id
    cancel_requested = Signal(str)  # job_id
    view_logs_requested = Signal(str)  # job_id
    send_log_requested = Signal(str)  # job_id

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._tools: dict[str, ToolInfo] = {}
        self._parsing_guard = False
        self._stream_sync_guard = False
        self._live_job_id: str | None = None
        self._live_output_hint: str = ""
        self._probe_worker: _StreamProbeWorker | None = None
        self._probed_streams: StreamProbeResult | None = None
        self._drop_video = ""
        self._drop_audio = ""
        self._drop_subtitle = ""
        self._duplicate_checker: Callable[[str, str, str, str], DuplicateMatch | None] | None = None
        self._current_duplicate: DuplicateMatch | None = None

        self._build_ui()
        self.apply_config_defaults(config)
        self._connect_signals()
        self.refresh_preview()

    def set_duplicate_checker(
        self, checker: Callable[[str, str, str, str], DuplicateMatch | None] | None
    ) -> None:
        self._duplicate_checker = checker
        self.refresh_duplicate_warning()

    def set_tools(self, tools: dict[str, ToolInfo]) -> None:
        self._tools = tools
        self.refresh_preview()

    def apply_config_defaults(self, config: AppConfig) -> None:
        self._config = config
        if not self.save_dir_picker.text() and config.default_output_dir:
            self.save_dir_picker.setText(config.default_output_dir)
        if not self.tmp_dir_picker.text() and config.default_temp_dir:
            self.tmp_dir_picker.setText(config.default_temp_dir)
        self.threads_spin.setValue(config.default_thread_count)
        self.retries_spin.setValue(config.default_retry_count)
        idx = self.mux_format_combo.findText(config.default_mux_format)
        if idx >= 0:
            self.mux_format_combo.setCurrentIndex(idx)
        self.del_after_done_chk.setChecked(config.delete_temp_after_done)
        self.refresh_preview()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 22, 28, 28)
        layout.setSpacing(16)

        # Page Header
        title = QLabel("Stream Downloader")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Paste a stream URL or full N_m3u8DL-RE / curl command, pick Video, Audio & Subtitles, and download with smart track-level Pause & Resume."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # ── Step 1: Hero Source / Paste Command Card ──────────────────────────────
        source_card = SectionCard()
        src_top = QHBoxLayout()
        src_top.setSpacing(8)
        self.url_picker = PathPicker(
            mode="open_file",
            placeholder='Paste .m3u8 / .mpd link or full N_m3u8DL-RE "..." -H "..." --key ... command...',
            file_filter="Manifests (*.m3u8 *.mpd *.ism *.xml);;All Files (*.*)",
            show_paste=True,
        )
        self.load_streams_btn = QPushButton("Load Streams")
        self.load_streams_btn.setObjectName("PrimaryButton")
        self.load_streams_btn.setMinimumWidth(140)
        self.load_streams_btn.clicked.connect(self.load_available_streams)
        src_top.addWidget(self.url_picker, 1)
        src_top.addWidget(self.load_streams_btn)
        source_card.body_layout().addLayout(src_top)

        # Smart-parse / Stream Probe status banner inside source card
        self.status_banner = QFrame()
        self.status_banner.setObjectName("InfoBanner")
        sb_l = QHBoxLayout(self.status_banner)
        sb_l.setContentsMargins(12, 8, 12, 8)
        self.status_banner_lbl = QLabel("")
        self.status_banner_lbl.setObjectName("InfoText")
        self.status_banner_lbl.setWordWrap(True)
        sb_l.addWidget(self.status_banner_lbl, 1)
        self.status_banner.setVisible(False)
        source_card.body_layout().addWidget(self.status_banner)

        # Live Duplicate Warning Banner ("Already added before")
        self.dup_banner = QFrame()
        self.dup_banner.setObjectName("AlertBanner")
        db_l = QHBoxLayout(self.dup_banner)
        db_l.setContentsMargins(12, 8, 12, 8)
        db_l.setSpacing(8)
        self.dup_banner_lbl = QLabel("")
        self.dup_banner_lbl.setObjectName("AlertText")
        self.dup_banner_lbl.setWordWrap(True)
        self.dup_view_btn = QPushButton("View in Queue")
        self.dup_view_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dup_view_btn.clicked.connect(self._on_view_duplicate_job)
        self.dup_view_btn.setVisible(False)
        db_l.addWidget(self.dup_banner_lbl, 1)
        db_l.addWidget(self.dup_view_btn)
        self.dup_banner.setVisible(False)
        source_card.body_layout().addWidget(self.dup_banner)

        layout.addWidget(source_card)

        # ── Live Download Progress Card with Pause / Resume / Update Link / Mux ──
        self.progress_card = SectionCard()
        prog_top = QHBoxLayout()
        prog_top.setSpacing(8)
        self.prog_pill = StatusPill("Running", "info")
        self.prog_title = QLabel("Downloading...")
        self.prog_title.setObjectName("SectionTitle")

        self.prog_pause_btn = QPushButton("Pause")
        self.prog_pause_btn.setObjectName("WarningButton")
        self.prog_pause_btn.clicked.connect(self._on_pause_clicked)

        self.prog_resume_btn = QPushButton("Resume")
        self.prog_resume_btn.setObjectName("SuccessButton")
        self.prog_resume_btn.clicked.connect(self._on_resume_clicked)
        self.prog_resume_btn.setVisible(False)

        self.prog_edit_tracks_btn = QPushButton("Edit Tracks")
        self.prog_edit_tracks_btn.setToolTip("Add, remove, or change selected Video/Audio/Subtitle tracks")
        self.prog_edit_tracks_btn.clicked.connect(self._on_edit_tracks_clicked)
        self.prog_edit_tracks_btn.setVisible(False)

        self.prog_update_link_btn = QPushButton("Update Link")
        self.prog_update_link_btn.clicked.connect(self._on_update_link_clicked)
        self.prog_update_link_btn.setVisible(False)

        self.prog_mux_partial_btn = QPushButton("Mux Downloaded")
        self.prog_mux_partial_btn.clicked.connect(self._on_mux_partial_clicked)
        self.prog_mux_partial_btn.setVisible(False)

        self.prog_cancel_btn = QPushButton("Cancel")
        self.prog_cancel_btn.setObjectName("DangerButton")
        self.prog_cancel_btn.clicked.connect(self._on_cancel_clicked)

        self.prog_open_btn = QPushButton("Open Folder")
        self.prog_open_btn.clicked.connect(lambda: open_folder_in_os(self._live_output_hint))
        self.prog_logs_btn = QPushButton("Logs")
        self.prog_logs_btn.clicked.connect(self._on_view_logs_clicked)
        self.prog_send_log_btn = QPushButton("Send Log")
        self.prog_send_log_btn.setToolTip("Share diagnostic log via link, chat summary, or GitHub issue")
        self.prog_send_log_btn.clicked.connect(self._on_send_log_clicked)

        prog_top.addWidget(self.prog_pill)
        prog_top.addWidget(self.prog_title, 1)
        prog_top.addWidget(self.prog_pause_btn)
        prog_top.addWidget(self.prog_resume_btn)
        prog_top.addWidget(self.prog_edit_tracks_btn)
        prog_top.addWidget(self.prog_update_link_btn)
        prog_top.addWidget(self.prog_mux_partial_btn)
        prog_top.addWidget(self.prog_cancel_btn)
        prog_top.addWidget(self.prog_open_btn)
        prog_top.addWidget(self.prog_logs_btn)
        prog_top.addWidget(self.prog_send_log_btn)
        self.progress_card.body_layout().addLayout(prog_top)

        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setMinimumHeight(24)
        self.progress_card.body_layout().addWidget(self.prog_bar)

        self.prog_tracks_lbl = QLabel("")
        self.prog_tracks_lbl.setObjectName("InfoText")
        self.prog_tracks_lbl.setWordWrap(True)
        self.prog_tracks_lbl.setVisible(False)
        self.progress_card.body_layout().addWidget(self.prog_tracks_lbl)

        self.prog_detail = QLabel("Starting...")
        self.prog_detail.setObjectName("MutedLabel")
        self.prog_detail.setWordWrap(True)
        self.progress_card.body_layout().addWidget(self.prog_detail)

        self.progress_card.setVisible(False)
        layout.addWidget(self.progress_card)

        # ── Step 2: Interactive Quality / Audio / Subtitle Picker Card ────────────
        self.streams_card = SectionCard()
        st_hdr = QHBoxLayout()
        self.streams_title = QLabel("Available Qualities, Audio & Subtitles")
        self.streams_title.setObjectName("SectionTitle")
        self.streams_count_pill = StatusPill("Not loaded", "muted")
        st_hdr.addWidget(self.streams_title)
        st_hdr.addSpacing(8)
        st_hdr.addWidget(self.streams_count_pill)
        st_hdr.addStretch()
        self.streams_card.body_layout().addLayout(st_hdr)

        self.stream_picker = StreamPickerWidget(compact_height=True)
        self.video_list = self.stream_picker.video_list
        self.audio_list = self.stream_picker.audio_list
        self.sub_list = self.stream_picker.sub_list
        self.streams_card.body_layout().addWidget(self.stream_picker)
        self.streams_card.setVisible(False)
        layout.addWidget(self.streams_card)

        # ── Step 3: Output, Key & Download Actions Card ───────────────────────────
        out_card = SectionCard("Output & Decryption")
        form = QFormLayout()
        form.setSpacing(12)

        name_fmt_row = QHBoxLayout()
        name_fmt_row.setSpacing(10)
        self.save_name_edit = QLineEdit()
        self.save_name_edit.setPlaceholderText("Output filename (auto-named if left blank)")
        self.mux_format_combo = QComboBox()
        self.mux_format_combo.addItems(["mp4", "mkv"])
        self.mux_format_combo.setMinimumWidth(92)
        self.mux_enabled_chk = QCheckBox("Auto-Mux (FFmpeg)")
        self.mux_enabled_chk.setChecked(True)
        name_fmt_row.addWidget(self.save_name_edit, 1)
        name_fmt_row.addWidget(QLabel("Format:"))
        name_fmt_row.addWidget(self.mux_format_combo)
        name_fmt_row.addWidget(self.mux_enabled_chk)

        self.save_dir_picker = PathPicker(
            mode="directory",
            placeholder="Output folder...",
            show_open_folder=True,
        )

        self.keys_edit = QPlainTextEdit()
        self.keys_edit.setObjectName("CodeBox")
        self.keys_edit.setMaximumHeight(64)
        self.keys_edit.setPlaceholderText(
            "Optional decryption key(s), one KID:KEY per line (auto-filled when pasting a command)"
        )

        form.addRow("Save As:", name_fmt_row)
        form.addRow("Save Folder:", self.save_dir_picker)
        form.addRow("Key (Optional):", self.keys_edit)
        out_card.body_layout().addLayout(form)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.reset_btn = QPushButton("Clear")
        self.reset_btn.clicked.connect(self._clear_form)
        self.queue_btn = QPushButton("Add to Queue")
        self.queue_btn.clicked.connect(lambda: self._submit(open_queue=False))
        self.run_btn = QPushButton("Download Now")
        self.run_btn.setObjectName("PrimaryButton")
        self.run_btn.setMinimumWidth(164)
        self.run_btn.clicked.connect(lambda: self._submit(open_queue=False))

        actions.addWidget(self.reset_btn)
        actions.addStretch()
        actions.addWidget(self.queue_btn)
        actions.addWidget(self.run_btn)
        out_card.body_layout().addLayout(actions)
        layout.addWidget(out_card)

        # ── Collapsible Advanced Options & Editable Command Drawer ────────────────
        self.advanced_drawer = CollapsibleSection(
            "Advanced Options && Command (Headers, Filters, Proxy, Live, Editable Command)",
            expanded=False,
        )

        self.preview_box = CommandPreviewBox("Editable N_m3u8DL-RE Command", editable=True)
        self.preview_box.apply_requested.connect(self._apply_command_from_editor)
        self.advanced_drawer.content_layout.addWidget(self.preview_box)

        adv_row1 = QHBoxLayout()
        adv_row1.setSpacing(14)

        headers_card = SectionCard("HTTP Headers & Network")
        h_form = QFormLayout()
        h_form.setSpacing(8)
        self.headers_edit = QPlainTextEdit()
        self.headers_edit.setObjectName("CodeBox")
        self.headers_edit.setMaximumHeight(96)
        self.headers_edit.setPlaceholderText(
            "One header per line, e.g.\nReferer: https://example.com/\nUser-Agent: Mozilla/5.0"
        )
        self.proxy_edit = QLineEdit()
        self.proxy_edit.setPlaceholderText("Optional proxy (e.g. http://127.0.0.1:8888)")
        self.use_sys_proxy_chk = QCheckBox("Use system proxy when custom proxy is blank")
        self.use_sys_proxy_chk.setChecked(True)

        perf_row = QHBoxLayout()
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 64)
        self.threads_spin.setValue(8)
        self.retries_spin = QSpinBox()
        self.retries_spin.setRange(0, 20)
        self.retries_spin.setValue(3)
        self.max_speed_edit = QLineEdit()
        self.max_speed_edit.setPlaceholderText("e.g. 15M")
        perf_row.addWidget(QLabel("Threads:"))
        perf_row.addWidget(self.threads_spin)
        perf_row.addWidget(QLabel("Retries:"))
        perf_row.addWidget(self.retries_spin)
        perf_row.addWidget(QLabel("Limit:"))
        perf_row.addWidget(self.max_speed_edit)

        h_form.addRow("Headers (-H):", self.headers_edit)
        h_form.addRow("Performance:", perf_row)
        h_form.addRow("Proxy:", self.proxy_edit)
        h_form.addRow("", self.use_sys_proxy_chk)
        headers_card.body_layout().addLayout(h_form)
        adv_row1.addWidget(headers_card, 1)

        stream_card = SectionCard("Manual Filters & Decryption Engine")
        s_form = QFormLayout()
        s_form.setSpacing(8)
        self.auto_select_chk = QCheckBox("Auto-select streams when no custom picker choice is active")
        self.auto_select_chk.setChecked(True)
        self.select_video_combo = QComboBox()
        self.select_video_combo.setEditable(True)
        self.select_video_combo.addItems(["", "best", 'res="1080*":for=best', 'res="720*":for=best', "all"])
        self.select_audio_combo = QComboBox()
        self.select_audio_combo.setEditable(True)
        self.select_audio_combo.addItems(["", "best", "all", "lang=en:for=best"])
        self.select_sub_combo = QComboBox()
        self.select_sub_combo.setEditable(True)
        self.select_sub_combo.addItems(["", "all", "lang=en"])
        self.sub_format_combo = QComboBox()
        self.sub_format_combo.addItems(["SRT", "VTT"])
        self.decryption_engine_combo = QComboBox()
        self.decryption_engine_combo.addItems(["MP4DECRYPT", "FFMPEG", "SHAKA_PACKAGER"])
        self.key_file_picker = PathPicker(
            mode="open_file",
            placeholder="Optional --key-text-file path...",
            file_filter="Text Files (*.txt);;All Files (*.*)",
        )

        s_form.addRow("", self.auto_select_chk)
        s_form.addRow("Video (-sv):", self.select_video_combo)
        s_form.addRow("Audio (-sa):", self.select_audio_combo)
        s_form.addRow("Subtitles (-ss):", self.select_sub_combo)
        s_form.addRow("Sub Format:", self.sub_format_combo)
        s_form.addRow("Decrypt Engine:", self.decryption_engine_combo)
        s_form.addRow("Key File:", self.key_file_picker)
        stream_card.body_layout().addLayout(s_form)
        adv_row1.addWidget(stream_card, 1)
        self.advanced_drawer.content_layout.addLayout(adv_row1)

        misc_card = SectionCard("Muxing, Temp Files & Live Recording")
        m_grid = QGridLayout()
        m_grid.setSpacing(8)
        self.tmp_dir_picker = PathPicker(
            mode="directory",
            placeholder="Optional temp folder (auto-managed for Pause/Resume if blank)",
        )
        self.muxer_combo = QComboBox()
        self.muxer_combo.addItems(["ffmpeg", "mkvmerge"])
        self.keep_temp_chk = QCheckBox("Keep raw tracks after muxing")
        self.del_after_done_chk = QCheckBox("Delete temp files when done")
        self.del_after_done_chk.setChecked(True)
        self.no_date_info_chk = QCheckBox("Omit date metadata")
        self.no_date_info_chk.setChecked(True)
        self.live_merge_chk = QCheckBox("Live real-time merge")
        self.live_limit_edit = QLineEdit()
        self.live_limit_edit.setPlaceholderText("Live limit HH:mm:ss (optional)")
        self.extra_args_edit = QLineEdit()
        self.extra_args_edit.setPlaceholderText("Extra N_m3u8DL-RE CLI flags...")

        m_grid.addWidget(QLabel("Temp Folder:"), 0, 0)
        m_grid.addWidget(self.tmp_dir_picker, 0, 1, 1, 3)
        m_grid.addWidget(QLabel("Muxer:"), 1, 0)
        m_grid.addWidget(self.muxer_combo, 1, 1)
        m_grid.addWidget(QLabel("Live Limit:"), 1, 2)
        m_grid.addWidget(self.live_limit_edit, 1, 3)
        m_grid.addWidget(self.del_after_done_chk, 2, 0, 1, 2)
        m_grid.addWidget(self.keep_temp_chk, 2, 2, 1, 2)
        m_grid.addWidget(self.no_date_info_chk, 3, 0, 1, 2)
        m_grid.addWidget(self.live_merge_chk, 3, 2, 1, 2)
        m_grid.addWidget(QLabel("Extra Args:"), 4, 0)
        m_grid.addWidget(self.extra_args_edit, 4, 1, 1, 3)
        misc_card.body_layout().addLayout(m_grid)
        self.advanced_drawer.content_layout.addWidget(misc_card)

        layout.addWidget(self.advanced_drawer)
        layout.addStretch()

        root.addWidget(make_scroll_page(content))

    def _connect_signals(self) -> None:
        self.url_picker.path_changed.connect(self._on_url_changed)
        self.stream_picker.selection_changed.connect(self._sync_stream_picker_to_filters)

        for sig in (
            self.save_name_edit.textChanged,
            self.save_dir_picker.path_changed,
            self.tmp_dir_picker.path_changed,
            self.auto_select_chk.toggled,
            self.select_video_combo.currentTextChanged,
            self.select_audio_combo.currentTextChanged,
            self.select_sub_combo.currentTextChanged,
            self.sub_format_combo.currentTextChanged,
            self.decryption_engine_combo.currentTextChanged,
            self.keys_edit.textChanged,
            self.key_file_picker.path_changed,
            self.mux_enabled_chk.toggled,
            self.mux_format_combo.currentTextChanged,
            self.muxer_combo.currentTextChanged,
            self.keep_temp_chk.toggled,
            self.del_after_done_chk.toggled,
            self.no_date_info_chk.toggled,
            self.live_merge_chk.toggled,
            self.live_limit_edit.textChanged,
            self.threads_spin.valueChanged,
            self.retries_spin.valueChanged,
            self.max_speed_edit.textChanged,
            self.proxy_edit.textChanged,
            self.use_sys_proxy_chk.toggled,
            self.headers_edit.textChanged,
            self.extra_args_edit.textChanged,
        ):
            sig.connect(self.refresh_preview)

    # ── Stream Loading & Interactive Picker ───────────────────────────────────────

    def load_available_streams(self) -> None:
        """Analyze the pasted URL/command with N_m3u8DL-RE and populate Video/Audio/Subtitle pickers."""
        if self._probe_worker and self._probe_worker.isRunning():
            return
        if not self.url_picker.text():
            QMessageBox.information(
                self,
                "Paste a Link or Command",
                "Paste a stream URL (.m3u8 / .mpd) or full N_m3u8DL-RE command first, then click Load Streams.",
            )
            return

        self.load_streams_btn.setEnabled(False)
        self.load_streams_btn.setText("Loading...")
        self.status_banner.setObjectName("InfoBanner")
        self.status_banner.style().unpolish(self.status_banner)
        self.status_banner.style().polish(self.status_banner)
        self.status_banner_lbl.setObjectName("InfoText")
        self.status_banner_lbl.setText("Fetching available video qualities, audio tracks, and subtitles...")
        self.status_banner.setVisible(True)

        worker = _StreamProbeWorker(self._resolve_binary(), self._build_options(), self)
        worker.probe_succeeded.connect(self._on_probe_succeeded)
        worker.probe_failed.connect(self._on_probe_failed)
        worker.finished.connect(self._on_probe_finished)
        self._probe_worker = worker
        worker.start()

    def _on_probe_finished(self) -> None:
        self.load_streams_btn.setEnabled(True)
        self.load_streams_btn.setText("Load Streams")

    def _on_probe_failed(self, error_msg: str) -> None:
        self.status_banner.setObjectName("AlertBanner")
        self.status_banner.style().unpolish(self.status_banner)
        self.status_banner.style().polish(self.status_banner)
        self.status_banner_lbl.setObjectName("AlertText")
        self.status_banner_lbl.setText(f"Could not load streams: {error_msg}")
        self.status_banner.setVisible(True)

    def _on_probe_succeeded(self, result: StreamProbeResult) -> None:
        self.populate_stream_picker(result)
        self.status_banner.setObjectName("InfoBanner")
        self.status_banner.style().unpolish(self.status_banner)
        self.status_banner.style().polish(self.status_banner)
        self.status_banner_lbl.setObjectName("InfoText")
        self.status_banner_lbl.setText(
            f"Loaded {len(result.videos)} video quality(s), {len(result.audios)} audio track(s), "
            f"and {len(result.subtitles)} subtitle(s). Pick your options below!"
        )
        self.status_banner.setVisible(True)

    def populate_stream_picker(self, result: StreamProbeResult) -> None:
        """Fill the tabbed Video / Audio / Subtitle picker from a StreamProbeResult."""
        self._probed_streams = result
        self._stream_sync_guard = True
        try:
            self.stream_picker.populate(result)
            total = len(result.videos) + len(result.audios) + len(result.subtitles)
            self.streams_count_pill.set_status(f"{total} streams loaded", "ok")
            self.streams_card.setVisible(True)
        finally:
            self._stream_sync_guard = False

        self._sync_stream_picker_to_filters()

    def _sync_stream_picker_to_filters(self) -> None:
        """Translate the user's visual Video/Audio/Subtitle selections into N_m3u8DL-RE flags."""
        if self._stream_sync_guard or self._probed_streams is None:
            return

        res = self._probed_streams
        sel_video, sel_audios, sel_subs = self.stream_picker.selected_tracks()

        sv, dv = build_video_selector(sel_video, res.videos)
        sa, da = build_multi_track_selector(sel_audios, res.audios)
        ss, ds = build_multi_track_selector(sel_subs, res.subtitles)

        self._drop_video = dv
        self._drop_audio = da
        self._drop_subtitle = ds

        self._stream_sync_guard = True
        try:
            self.auto_select_chk.setChecked(False)
            self.select_video_combo.setCurrentText(sv)
            self.select_audio_combo.setCurrentText(sa)
            self.select_sub_combo.setCurrentText(ss)
        finally:
            self._stream_sync_guard = False

        self.refresh_preview()

    # ── Command Parsing & Two-Way Sync ────────────────────────────────────────────

    def _apply_parsed_command(self, parsed: ParsedCommand, auto_probe: bool = True) -> None:
        self._parsing_guard = True
        try:
            self.url_picker.setText(parsed.url)
            self.headers_edit.setPlainText("\n".join(parsed.headers))
            self.keys_edit.setPlainText("\n".join(parsed.keys))
            if parsed.key_text_file:
                self.key_file_picker.setText(parsed.key_text_file)
            if parsed.decryption_engine:
                idx = self.decryption_engine_combo.findText(parsed.decryption_engine)
                if idx >= 0:
                    self.decryption_engine_combo.setCurrentIndex(idx)
            if parsed.save_name:
                self.save_name_edit.setText(parsed.save_name)
            if parsed.save_dir:
                self.save_dir_picker.setText(parsed.save_dir)
            if parsed.tmp_dir:
                self.tmp_dir_picker.setText(parsed.tmp_dir)
            if parsed.mux_enabled is not None:
                self.mux_enabled_chk.setChecked(parsed.mux_enabled)
            if parsed.mux_format:
                idx = self.mux_format_combo.findText(parsed.mux_format)
                if idx >= 0:
                    self.mux_format_combo.setCurrentIndex(idx)
            if parsed.muxer:
                idx = self.muxer_combo.findText(parsed.muxer)
                if idx >= 0:
                    self.muxer_combo.setCurrentIndex(idx)
            if parsed.keep_temp_after_mux is not None:
                self.keep_temp_chk.setChecked(parsed.keep_temp_after_mux)
            if parsed.auto_select is not None:
                self.auto_select_chk.setChecked(parsed.auto_select)
            self.select_video_combo.setCurrentText(parsed.select_video)
            self.select_audio_combo.setCurrentText(parsed.select_audio)
            self.select_sub_combo.setCurrentText(parsed.select_subtitle)
            if parsed.sub_format:
                idx = self.sub_format_combo.findText(parsed.sub_format)
                if idx >= 0:
                    self.sub_format_combo.setCurrentIndex(idx)
            if parsed.thread_count is not None:
                self.threads_spin.setValue(parsed.thread_count)
            if parsed.retry_count is not None:
                self.retries_spin.setValue(parsed.retry_count)
            self.max_speed_edit.setText(parsed.max_speed)
            self.proxy_edit.setText(parsed.proxy_url)
            if parsed.use_system_proxy is not None:
                self.use_sys_proxy_chk.setChecked(parsed.use_system_proxy)
            if parsed.del_after_done is not None:
                self.del_after_done_chk.setChecked(parsed.del_after_done)
            if parsed.no_date_info is not None:
                self.no_date_info_chk.setChecked(parsed.no_date_info)
            if parsed.live_real_time_merge is not None:
                self.live_merge_chk.setChecked(parsed.live_real_time_merge)
            self.live_limit_edit.setText(parsed.live_record_limit)
            self.extra_args_edit.setText(
                " ".join(shlex.quote(a) for a in parsed.extra_args) if parsed.extra_args else ""
            )

            self.status_banner.setObjectName("InfoBanner")
            self.status_banner_lbl.setObjectName("InfoText")
            self.status_banner_lbl.setText(
                f"Parsed command ({parsed.summary()}). Click 'Load Streams' to pick Video, Audio & Subtitle tracks!"
            )
            self.status_banner.setVisible(True)
        finally:
            self._parsing_guard = False

        self.preview_box.preview.clearFocus()
        self.refresh_preview()

        # Automatically load available streams when a command is pasted if N_m3u8DL-RE is ready!
        info = self._tools.get("n_m3u8dl_re")
        if auto_probe and info and info.found and parsed.url.startswith(("http://", "https://")):
            self.load_available_streams()

    def _on_url_changed(self, text: str) -> None:
        if self._parsing_guard:
            return
        parsed = parse_pasted_command(text)
        if parsed.detected and parsed.url:
            self._apply_parsed_command(parsed, auto_probe=True)
            return
        if not text.strip():
            self.status_banner.setVisible(False)
            self.streams_card.setVisible(False)
            self._probed_streams = None
        self.refresh_preview()

    def _apply_command_from_editor(self, raw_cmd: str) -> None:
        parsed = parse_pasted_command(raw_cmd)
        if not parsed.detected or not parsed.url:
            QMessageBox.information(
                self,
                "Could Not Parse Command",
                "Paste a valid N_m3u8DL-RE or curl command containing a URL, then click 'Sync Command -> Options'.",
            )
            return
        self._apply_parsed_command(parsed, auto_probe=False)

    # ── Live Progress Card & Pause / Resume ───────────────────────────────────────

    def update_live_progress(self, job: MediaJob) -> None:
        if job.tool_kind != "n_m3u8dl_re":
            return
        self._live_job_id = job.job_id
        self._live_output_hint = job.output_hint or job.working_dir
        self.progress_card.setVisible(True)
        self.prog_title.setText(job.title)

        if job.is_critical_phase:
            self.prog_pill.set_status(f"{job.critical_phase_label}...", "warn")
        else:
            variant = {
                JobStatus.QUEUED: "muted",
                JobStatus.RUNNING: "info",
                JobStatus.PAUSED: "warn",
                JobStatus.COMPLETED: "ok",
                JobStatus.FAILED: "error",
                JobStatus.CANCELED: "warn",
            }.get(job.status, "muted")
            self.prog_pill.set_status(job.status.value, variant)

        if job.status == JobStatus.RUNNING and job.progress < 0:
            self.prog_bar.setRange(0, 0)
        else:
            self.prog_bar.setRange(0, 100)
            pct_val = max(0, min(100, int(round(job.progress))))
            self.prog_bar.setValue(pct_val)
            self.prog_bar.setFormat(f"{pct_val}%")

        if job.download_plan is not None and len(job.download_plan.tracks) > 0:
            self.prog_tracks_lbl.setText(job.download_plan.track_summary_text())
            self.prog_tracks_lbl.setVisible(True)
        else:
            self.prog_tracks_lbl.setVisible(False)

        detail_text = job.detail
        if job.status == JobStatus.FAILED:
            hint = diagnose_failure(job.tool_kind, job.logs)
            if hint:
                detail_text = f"{job.detail} — {hint}"
        self.prog_detail.setText(detail_text)

        can_resume = job.status in (JobStatus.PAUSED, JobStatus.FAILED, JobStatus.CANCELED)
        self.prog_pause_btn.setVisible(job.status in (JobStatus.RUNNING, JobStatus.QUEUED))
        self.prog_resume_btn.setVisible(can_resume)
        self.prog_edit_tracks_btn.setVisible(
            job.download_plan is not None and job.status != JobStatus.COMPLETED
        )
        self.prog_update_link_btn.setVisible(can_resume and job.download_plan is not None)
        self.prog_mux_partial_btn.setVisible(job.can_mux_partial)
        self.prog_cancel_btn.setVisible(
            job.status in (JobStatus.RUNNING, JobStatus.QUEUED, JobStatus.PAUSED)
        )
        if job.is_critical_phase:
            tip = f"Protected: {job.critical_phase_label} in progress — clicking will ask before interrupting."
            self.prog_pause_btn.setToolTip(tip)
            self.prog_cancel_btn.setToolTip(tip)
        else:
            self.prog_pause_btn.setToolTip("Pause download (keeps all downloaded segments)")
            self.prog_cancel_btn.setToolTip("Cancel download")
        self.prog_open_btn.setVisible(bool(self._live_output_hint))

    def _on_pause_clicked(self) -> None:
        if self._live_job_id:
            self.pause_requested.emit(self._live_job_id)

    def _on_resume_clicked(self) -> None:
        if self._live_job_id:
            self.resume_requested.emit(self._live_job_id)

    def _on_edit_tracks_clicked(self) -> None:
        if self._live_job_id:
            self.edit_tracks_requested.emit(self._live_job_id)

    def _on_update_link_clicked(self) -> None:
        if self._live_job_id:
            self.update_link_requested.emit(self._live_job_id)

    def _on_mux_partial_clicked(self) -> None:
        if self._live_job_id:
            self.mux_partial_requested.emit(self._live_job_id)

    def _on_cancel_clicked(self) -> None:
        if self._live_job_id:
            self.cancel_requested.emit(self._live_job_id)

    def _on_view_logs_clicked(self) -> None:
        if self._live_job_id:
            self.view_logs_requested.emit(self._live_job_id)

    def _on_send_log_clicked(self) -> None:
        if self._live_job_id:
            self.send_log_requested.emit(self._live_job_id)

    # ── Command Building & Submit ─────────────────────────────────────────────────

    def _selected_picker_tracks(
        self,
    ) -> tuple[StreamTrack | None, list[StreamTrack], list[StreamTrack]]:
        if self._probed_streams is None:
            return None, [], []
        return self.stream_picker.selected_tracks()

    def _build_options(self, ensure_resumable: bool = False) -> DownloaderOptions:
        ffmpeg_info = self._tools.get("ffmpeg")
        mp4decrypt_info = self._tools.get("mp4decrypt")

        save_dir = self.save_dir_picker.text()
        save_name = self.save_name_edit.text().strip()
        tmp_dir = self.tmp_dir_picker.text().strip()

        if ensure_resumable:
            if not save_name:
                url_stem = Path(self.url_picker.text().split("?")[0]).stem or "stream"
                safe_stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in url_stem)[:32]
                save_name = f"{safe_stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            if not tmp_dir and save_dir:
                tmp_dir = str(Path(save_dir) / ".mediatoolkit_tmp")

        return DownloaderOptions(
            input_source=self.url_picker.text(),
            save_dir=save_dir,
            tmp_dir=tmp_dir,
            save_name=save_name,
            headers=parse_lines(self.headers_edit.toPlainText()),
            thread_count=self.threads_spin.value(),
            retry_count=self.retries_spin.value(),
            max_speed=self.max_speed_edit.text(),
            proxy_url=self.proxy_edit.text(),
            use_system_proxy=self.use_sys_proxy_chk.isChecked(),
            auto_select=self.auto_select_chk.isChecked(),
            select_video=self.select_video_combo.currentText(),
            select_audio=self.select_audio_combo.currentText(),
            select_subtitle=self.select_sub_combo.currentText(),
            drop_video=self._drop_video,
            drop_audio=self._drop_audio,
            drop_subtitle=self._drop_subtitle,
            keys=parse_lines(self.keys_edit.toPlainText()),
            key_text_file=self.key_file_picker.text(),
            decryption_engine=self.decryption_engine_combo.currentText(),
            mp4decrypt_path=mp4decrypt_info.resolved_path if mp4decrypt_info else "",
            ffmpeg_path=ffmpeg_info.resolved_path if ffmpeg_info else "",
            mux_enabled=self.mux_enabled_chk.isChecked(),
            mux_format=self.mux_format_combo.currentText(),
            muxer=self.muxer_combo.currentText(),
            keep_temp_after_mux=self.keep_temp_chk.isChecked(),
            del_after_done=self.del_after_done_chk.isChecked(),
            sub_format=self.sub_format_combo.currentText(),
            live_real_time_merge=self.live_merge_chk.isChecked(),
            live_record_limit=self.live_limit_edit.text(),
            no_date_info=self.no_date_info_chk.isChecked(),
            extra_args=self.extra_args_edit.text(),
        )

    def _resolve_binary(self) -> str:
        info = self._tools.get("n_m3u8dl_re")
        return info.resolved_path if info and info.resolved_path else "N_m3u8DL-RE"

    def refresh_duplicate_warning(self) -> DuplicateMatch | None:
        """Check if the current URL / Save Name was already added or downloaded before."""
        if self._duplicate_checker is None:
            self._current_duplicate = None
            self.dup_banner.setVisible(False)
            return None
        url = self.url_picker.text().strip()
        save_name = self.save_name_edit.text().strip()
        if not url and not save_name:
            self._current_duplicate = None
            self.dup_banner.setVisible(False)
            return None
        match = self._duplicate_checker(
            url,
            save_name,
            self.save_dir_picker.text().strip(),
            self.mux_format_combo.currentText(),
        )
        self._current_duplicate = match
        if match is not None:
            self.dup_banner_lbl.setText(match.banner_text())
            self.dup_view_btn.setVisible(bool(match.job_id))
            self.dup_banner.setVisible(True)
        else:
            self.dup_banner.setVisible(False)
        return match

    def _on_view_duplicate_job(self) -> None:
        if self._current_duplicate and self._current_duplicate.job_id:
            self.view_logs_requested.emit(self._current_duplicate.job_id)

    def refresh_preview(self) -> None:
        hdr_count = len(parse_lines(self.headers_edit.toPlainText()))
        suffix = f" — {hdr_count} header(s) active" if hdr_count else ""
        self.advanced_drawer._base_title = (
            f"Advanced Options && Command (Headers, Filters, Proxy, Live, Editable Command){suffix}"
        )
        self.advanced_drawer._on_toggled(self.advanced_drawer.toggle_btn.isChecked())

        try:
            prog, args = build_n_m3u8dl_command(self._resolve_binary(), self._build_options())
            self.preview_box.set_command(format_command(prog, args))
        except ValueError as exc:
            self.preview_box.set_error(str(exc))

        self.refresh_duplicate_warning()

    def _confirm_duplicate_before_submit(self, match: DuplicateMatch) -> bool:
        """Warn the user before adding a duplicate download; returns True only if they choose Add Anyway."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Already Added Before")
        box.setText(f'"{match.title}" was already added before.')
        box.setInformativeText(match.dialog_text())

        cancel_btn = box.addButton("Don't Add", QMessageBox.ButtonRole.RejectRole)
        view_btn = None
        if match.job_id:
            view_btn = box.addButton("View Existing Job", QMessageBox.ButtonRole.ActionRole)
        add_btn = box.addButton("Add Anyway", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()

        clicked = box.clickedButton()
        if view_btn is not None and clicked == view_btn:
            self.view_logs_requested.emit(match.job_id)
            return False
        return clicked == add_btn

    def _submit(self, open_queue: bool) -> None:
        opts = self._build_options(ensure_resumable=True)
        try:
            prog, args = build_n_m3u8dl_command(self._resolve_binary(), opts)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Input", str(exc))
            return

        dup_match = self.refresh_duplicate_warning()
        if dup_match is not None and not self._confirm_duplicate_before_submit(dup_match):
            return

        info = self._tools.get("n_m3u8dl_re")
        if info and not info.found:
            reply = QMessageBox.question(
                self,
                "N_m3u8DL-RE Not Found",
                "N_m3u8DL-RE was not detected on your system yet.\n"
                "Open Settings -> Auto-Install Missing Tools to install it automatically.\n\n"
                "Do you still want to add this job to the queue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        ffmpeg_info = self._tools.get("ffmpeg")
        mp4decrypt_info = self._tools.get("mp4decrypt")
        sel_vid, sel_auds, sel_subs = self._selected_picker_tracks()
        plan = create_download_plan(
            options=opts,
            n_m3u8dl_path=self._resolve_binary(),
            ffmpeg_path=ffmpeg_info.resolved_path if ffmpeg_info and ffmpeg_info.resolved_path else "ffmpeg",
            mp4decrypt_path=mp4decrypt_info.resolved_path if mp4decrypt_info else "",
            probed=self._probed_streams,
            selected_video=sel_vid,
            selected_audios=sel_auds,
            selected_subtitles=sel_subs,
        )

        label = plan.save_name or Path(args[0].split("?")[0]).name or "Stream Download"
        job = MediaJob(
            job_id=plan.job_id,
            title=f"Download: {label}",
            tool_kind="n_m3u8dl_re",
            program=prog,
            args=args,
            working_dir=plan.save_dir,
            output_hint=plan.save_dir,
            download_plan=plan,
        )
        self.job_submitted.emit(job, open_queue)

    def _clear_form(self) -> None:
        self.url_picker.setText("")
        self.save_name_edit.clear()
        self.keys_edit.clear()
        self.key_file_picker.setText("")
        self.headers_edit.clear()
        self.select_video_combo.setCurrentText("")
        self.select_audio_combo.setCurrentText("")
        self.select_sub_combo.setCurrentText("")
        self._drop_video = ""
        self._drop_audio = ""
        self._drop_subtitle = ""
        self.auto_select_chk.setChecked(True)
        self.max_speed_edit.clear()
        self.proxy_edit.clear()
        self.extra_args_edit.clear()
        self.live_limit_edit.clear()
        self._probed_streams = None
        self._current_duplicate = None
        self.streams_card.setVisible(False)
        self.status_banner.setVisible(False)
        self.dup_banner.setVisible(False)
        self.refresh_preview()
