"""Simple-first N_m3u8DL-RE Downloader tab with live progress card and full two-way command editing."""

from __future__ import annotations

import shlex
from pathlib import Path

from PySide6.QtCore import Signal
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
from app.core.parser import ParsedCommand, diagnose_failure, parse_pasted_command
from app.core.queue_manager import JobStatus, MediaJob
from app.core.tools import ToolInfo
from app.ui.widgets import (
    CollapsibleSection,
    CommandPreviewBox,
    PathPicker,
    SectionCard,
    StatusPill,
    make_scroll_page,
    open_folder_in_os,
)


class DownloaderTab(QWidget):
    """Clean GUI for N_m3u8DL-RE with live progress tracking and full two-way command <-> option editing."""

    job_submitted = Signal(object, bool)  # (MediaJob, open_queue_tab)
    cancel_requested = Signal(str)  # job_id
    view_logs_requested = Signal(str)  # job_id

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._tools: dict[str, ToolInfo] = {}
        self._parsing_guard = False
        self._live_job_id: str | None = None
        self._live_output_hint: str = ""
        self._build_ui()
        self.apply_config_defaults(config)
        self._connect_signals()
        self.refresh_preview()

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

        title = QLabel("Download Stream")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Paste a stream link (.m3u8 / .mpd) or a full N_m3u8DL-RE / curl command — all options populate automatically so you can edit them visually."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Smart-parse feedback banner
        self.parse_banner = QFrame()
        self.parse_banner.setObjectName("InfoBanner")
        pb_layout = QHBoxLayout(self.parse_banner)
        pb_layout.setContentsMargins(14, 10, 14, 10)
        self.parse_banner_lbl = QLabel("")
        self.parse_banner_lbl.setObjectName("InfoText")
        self.parse_banner_lbl.setWordWrap(True)
        self.toggle_opts_shortcut_btn = QPushButton("Edit All Options")
        self.toggle_opts_shortcut_btn.clicked.connect(
            lambda: self.advanced_drawer.set_expanded(True)
        )
        pb_layout.addWidget(self.parse_banner_lbl, 1)
        pb_layout.addWidget(self.toggle_opts_shortcut_btn)
        self.parse_banner.setVisible(False)
        layout.addWidget(self.parse_banner)

        # Main simple card
        main_card = SectionCard()
        form = QFormLayout()
        form.setSpacing(12)

        self.url_picker = PathPicker(
            mode="open_file",
            placeholder='Paste .m3u8 / .mpd URL, local file, or full N_m3u8DL-RE "..." command...',
            file_filter="Manifests (*.m3u8 *.mpd *.ism *.xml);;All Files (*.*)",
            show_paste=True,
        )

        name_fmt_row = QHBoxLayout()
        name_fmt_row.setSpacing(10)
        self.save_name_edit = QLineEdit()
        self.save_name_edit.setPlaceholderText("Output filename (optional)")
        self.mux_format_combo = QComboBox()
        self.mux_format_combo.addItems(["mp4", "mkv"])
        self.mux_format_combo.setMinimumWidth(90)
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
        self.keys_edit.setMaximumHeight(68)
        self.keys_edit.setPlaceholderText(
            "Optional decryption key(s), one KID:KEY per line (auto-uses mp4decrypt)"
        )

        form.addRow("URL / Command:", self.url_picker)
        form.addRow("Save As:", name_fmt_row)
        form.addRow("Save Folder:", self.save_dir_picker)
        form.addRow("Key (Optional):", self.keys_edit)
        main_card.body_layout().addLayout(form)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.reset_btn = QPushButton("Clear")
        self.reset_btn.clicked.connect(self._clear_form)
        self.queue_btn = QPushButton("Add to Queue")
        self.queue_btn.clicked.connect(lambda: self._submit(open_queue=False))
        self.run_btn = QPushButton("Download Now")
        self.run_btn.setObjectName("PrimaryButton")
        self.run_btn.setMinimumWidth(160)
        self.run_btn.clicked.connect(lambda: self._submit(open_queue=False))

        actions.addWidget(self.reset_btn)
        actions.addStretch()
        actions.addWidget(self.queue_btn)
        actions.addWidget(self.run_btn)
        main_card.body_layout().addLayout(actions)
        layout.addWidget(main_card)

        # Prominent Live Download Progress Card right on the Download screen
        self.progress_card = SectionCard()
        prog_top = QHBoxLayout()
        self.prog_pill = StatusPill("Running", "info")
        self.prog_title = QLabel("Downloading...")
        self.prog_title.setObjectName("SectionTitle")
        self.prog_open_btn = QPushButton("Open Folder")
        self.prog_open_btn.clicked.connect(lambda: open_folder_in_os(self._live_output_hint))
        self.prog_logs_btn = QPushButton("View Logs")
        self.prog_logs_btn.clicked.connect(self._on_view_logs_clicked)
        self.prog_cancel_btn = QPushButton("Cancel")
        self.prog_cancel_btn.setObjectName("DangerButton")
        self.prog_cancel_btn.clicked.connect(self._on_cancel_clicked)

        prog_top.addWidget(self.prog_pill)
        prog_top.addWidget(self.prog_title, 1)
        prog_top.addWidget(self.prog_open_btn)
        prog_top.addWidget(self.prog_logs_btn)
        prog_top.addWidget(self.prog_cancel_btn)
        self.progress_card.body_layout().addLayout(prog_top)

        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setMinimumHeight(24)
        self.progress_card.body_layout().addWidget(self.prog_bar)

        self.prog_detail = QLabel("Starting...")
        self.prog_detail.setObjectName("MutedLabel")
        self.prog_detail.setWordWrap(True)
        self.progress_card.body_layout().addWidget(self.prog_detail)

        self.progress_card.setVisible(False)
        layout.addWidget(self.progress_card)

        # Collapsible Options & Two-Way Command Editor
        self.advanced_drawer = CollapsibleSection(
            "Edit Options && Command (Headers, Stream Filters, Proxy, Live, Editable Command)",
            expanded=False,
        )

        # Editable Command Box right at the top of the drawer so editing is effortless
        self.preview_box = CommandPreviewBox(
            "Editable N_m3u8DL-RE Command",
            editable=True,
        )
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

        stream_card = SectionCard("Stream Selection & Decryption Engine")
        s_form = QFormLayout()
        s_form.setSpacing(8)
        self.auto_select_chk = QCheckBox("Auto-select best video, audio, and subtitles")
        self.auto_select_chk.setChecked(True)
        self.select_video_combo = QComboBox()
        self.select_video_combo.setEditable(True)
        self.select_video_combo.addItems(["", "best", 'res="1080*":for=best', 'res="720*":for=best', "all", "false"])
        self.select_audio_combo = QComboBox()
        self.select_audio_combo.setEditable(True)
        self.select_audio_combo.addItems(["", "best", "all", "lang=en:for=best", "false"])
        self.select_sub_combo = QComboBox()
        self.select_sub_combo.setEditable(True)
        self.select_sub_combo.addItems(["", "all", "lang=en", "false"])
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
            placeholder="Optional temp folder (leave blank for default)",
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

    def _apply_parsed_command(self, parsed: ParsedCommand, auto_expand: bool = True) -> None:
        """Populate every GUI option from a ParsedCommand so the user can edit everything visually."""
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

            self.parse_banner_lbl.setText(
                f"Loaded command into editable options ({parsed.summary()}). Change any option below — the command updates live!"
            )
            self.parse_banner.setVisible(True)
            if auto_expand:
                self.advanced_drawer.set_expanded(True)
        finally:
            self._parsing_guard = False

        # Force preview refresh even if preview widget currently has focus
        self.preview_box.preview.clearFocus()
        self.refresh_preview()

    def _on_url_changed(self, text: str) -> None:
        if self._parsing_guard:
            return
        parsed = parse_pasted_command(text)
        if parsed.detected and parsed.url:
            self._apply_parsed_command(parsed, auto_expand=True)
            return
        if not text.strip():
            self.parse_banner.setVisible(False)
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
        self._apply_parsed_command(parsed, auto_expand=True)

    def update_live_progress(self, job: MediaJob) -> None:
        """Update the inline Download Progress Card on this screen in real time."""
        if job.tool_kind != "n_m3u8dl_re":
            return
        self._live_job_id = job.job_id
        self._live_output_hint = job.output_hint or job.working_dir
        self.progress_card.setVisible(True)
        self.prog_title.setText(job.title)

        variant = {
            JobStatus.QUEUED: "muted",
            JobStatus.RUNNING: "info",
            JobStatus.COMPLETED: "ok",
            JobStatus.FAILED: "error",
            JobStatus.CANCELED: "warn",
        }.get(job.status, "muted")
        self.prog_pill.set_status(job.status.value, variant)

        if job.status == JobStatus.RUNNING and job.progress < 0:
            # Indeterminate pulsing bar while parsing playlist
            self.prog_bar.setRange(0, 0)
        else:
            self.prog_bar.setRange(0, 100)
            pct_val = max(0, min(100, int(round(job.progress))))
            self.prog_bar.setValue(pct_val)
            self.prog_bar.setFormat(f"{pct_val}%")

        detail_text = job.detail
        if job.status == JobStatus.FAILED:
            hint = diagnose_failure(job.tool_kind, job.logs)
            if hint:
                detail_text = f"{job.detail} — {hint}"
        self.prog_detail.setText(detail_text)

        is_active = job.status in (JobStatus.QUEUED, JobStatus.RUNNING)
        self.prog_cancel_btn.setVisible(is_active)
        self.prog_open_btn.setVisible(bool(self._live_output_hint))

    def _on_cancel_clicked(self) -> None:
        if self._live_job_id:
            self.cancel_requested.emit(self._live_job_id)

    def _on_view_logs_clicked(self) -> None:
        if self._live_job_id:
            self.view_logs_requested.emit(self._live_job_id)

    def _build_options(self) -> DownloaderOptions:
        ffmpeg_info = self._tools.get("ffmpeg")
        mp4decrypt_info = self._tools.get("mp4decrypt")
        return DownloaderOptions(
            input_source=self.url_picker.text(),
            save_dir=self.save_dir_picker.text(),
            tmp_dir=self.tmp_dir_picker.text(),
            save_name=self.save_name_edit.text(),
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

    def refresh_preview(self) -> None:
        hdr_count = len(parse_lines(self.headers_edit.toPlainText()))
        suffix = f" — {hdr_count} header(s) active" if hdr_count else ""
        self.advanced_drawer._base_title = (
            f"Edit Options && Command (Headers, Stream Filters, Proxy, Live, Editable Command){suffix}"
        )
        self.advanced_drawer._on_toggled(self.advanced_drawer.toggle_btn.isChecked())

        try:
            prog, args = build_n_m3u8dl_command(self._resolve_binary(), self._build_options())
            self.preview_box.set_command(format_command(prog, args))
        except ValueError as exc:
            self.preview_box.set_error(str(exc))

    def _submit(self, open_queue: bool) -> None:
        opts = self._build_options()
        try:
            prog, args = build_n_m3u8dl_command(self._resolve_binary(), opts)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Input", str(exc))
            return

        if opts.save_dir:
            Path(opts.save_dir).mkdir(parents=True, exist_ok=True)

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

        label = opts.save_name.strip() or Path(args[0].split("?")[0]).name or "Stream Download"
        job = MediaJob(
            title=f"Download: {label}",
            tool_kind="n_m3u8dl_re",
            program=prog,
            args=args,
            working_dir=opts.save_dir or "",
            output_hint=opts.save_dir,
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
        self.max_speed_edit.clear()
        self.proxy_edit.clear()
        self.extra_args_edit.clear()
        self.live_limit_edit.clear()
        self.parse_banner.setVisible(False)
        self.refresh_preview()
