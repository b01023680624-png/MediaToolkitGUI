"""Clean, simple-first N_m3u8DL-RE Downloader tab with smart pasted-command auto-parsing."""

from __future__ import annotations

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
from app.core.parser import parse_pasted_command
from app.core.queue_manager import MediaJob
from app.core.tools import ToolInfo
from app.ui.widgets import (
    CollapsibleSection,
    CommandPreviewBox,
    PathPicker,
    SectionCard,
    make_scroll_page,
)


class DownloaderTab(QWidget):
    """Simple, focused GUI for N_m3u8DL-RE with auto-parsing for pasted CLI commands."""

    job_submitted = Signal(object, bool)  # (MediaJob, open_queue_tab)

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._tools: dict[str, ToolInfo] = {}
        self._parsing_guard = False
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

        # Clean header
        title = QLabel("Download Stream")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Paste a stream link (.m3u8 / .mpd) — or paste a full N_m3u8DL-RE / curl command and all fields fill automatically."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Smart-parse feedback banner (hidden until a full command is pasted)
        self.parse_banner = QFrame()
        self.parse_banner.setObjectName("InfoBanner")
        pb_layout = QHBoxLayout(self.parse_banner)
        pb_layout.setContentsMargins(14, 10, 14, 10)
        self.parse_banner_lbl = QLabel("")
        self.parse_banner_lbl.setObjectName("InfoText")
        self.parse_banner_lbl.setWordWrap(True)
        pb_layout.addWidget(self.parse_banner_lbl, 1)
        self.parse_banner.setVisible(False)
        layout.addWidget(self.parse_banner)

        # Main simple card — everything essential fits comfortably with zero scrolling
        main_card = SectionCard()
        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(form.labelAlignment())

        self.url_picker = PathPicker(
            mode="open_file",
            placeholder='Paste .m3u8 / .mpd URL, local file, or full N_m3u8DL-RE "..." command...',
            file_filter="Manifests (*.m3u8 *.mpd *.ism *.xml);;All Files (*.*)",
            show_paste=True,
        )

        # Output Name + Format in one clean row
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

        # Prominent action bar inside the main card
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

        # Collapsible Advanced Options Drawer (keeps default UI super clean!)
        self.advanced_drawer = CollapsibleSection(
            "Advanced Options (Headers, Stream Filters, Proxy, Live, Command Preview)",
            expanded=False,
        )

        # Row 1 inside Advanced: Headers + Stream Selection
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

        # Row 2 inside Advanced: Temp / Mux / Live / Extra Args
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

        self.preview_box = CommandPreviewBox("Generated N_m3u8DL-RE Command")
        self.advanced_drawer.content_layout.addWidget(self.preview_box)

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

    def _on_url_changed(self, text: str) -> None:
        if self._parsing_guard:
            return
        parsed = parse_pasted_command(text)
        if parsed.detected and parsed.url:
            self._parsing_guard = True
            try:
                self.url_picker.setText(parsed.url)
                if parsed.headers:
                    existing = parse_lines(self.headers_edit.toPlainText())
                    merged = existing + [h for h in parsed.headers if h not in existing]
                    self.headers_edit.setPlainText("\n".join(merged))
                if parsed.keys:
                    existing_k = parse_lines(self.keys_edit.toPlainText())
                    merged_k = existing_k + [k for k in parsed.keys if k not in existing_k]
                    self.keys_edit.setPlainText("\n".join(merged_k))
                if parsed.save_name and not self.save_name_edit.text().strip():
                    self.save_name_edit.setText(parsed.save_name)
                if parsed.save_dir:
                    self.save_dir_picker.setText(parsed.save_dir)
                if parsed.mux_format:
                    idx = self.mux_format_combo.findText(parsed.mux_format)
                    if idx >= 0:
                        self.mux_format_combo.setCurrentIndex(idx)
                if parsed.select_video:
                    self.select_video_combo.setCurrentText(parsed.select_video)
                if parsed.select_audio:
                    self.select_audio_combo.setCurrentText(parsed.select_audio)
                if parsed.select_subtitle:
                    self.select_sub_combo.setCurrentText(parsed.select_subtitle)
                if parsed.proxy_url:
                    self.proxy_edit.setText(parsed.proxy_url)

                self.parse_banner_lbl.setText(
                    f"Auto-parsed pasted command ({parsed.summary()}). Ready to download!"
                )
                self.parse_banner.setVisible(True)
            finally:
                self._parsing_guard = False
        elif not text.strip():
            self.parse_banner.setVisible(False)

        self.refresh_preview()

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
            f"Advanced Options (Headers, Stream Filters, Proxy, Live, Command Preview){suffix}"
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
        self.extra_args_edit.clear()
        self.live_limit_edit.clear()
        self.parse_banner.setVisible(False)
        self.refresh_preview()
