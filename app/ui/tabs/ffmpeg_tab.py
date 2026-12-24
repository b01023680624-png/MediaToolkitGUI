"""Standalone FFmpeg Tools tab (Convert, Remux, Merge Tracks, Trim, Extract Audio, Custom, FFprobe)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.commands import (
    FfmpegConvertOptions,
    FfmpegExtractAudioOptions,
    FfmpegMergeOptions,
    FfmpegRemuxOptions,
    FfmpegTrimOptions,
    build_ffmpeg_convert_command,
    build_ffmpeg_custom_command,
    build_ffmpeg_extract_audio_command,
    build_ffmpeg_merge_command,
    build_ffmpeg_remux_command,
    build_ffmpeg_trim_command,
    format_command,
    inspect_media_with_ffprobe,
    suggest_output_path,
)
from app.core.config import AppConfig
from app.core.queue_manager import MediaJob
from app.core.tools import ToolInfo
from app.ui.widgets import (
    CollapsibleSection,
    CommandPreviewBox,
    PathPicker,
    SectionCard,
    make_scroll_page,
)


MEDIA_FILTER = (
    "Media Files (*.mp4 *.mkv *.mov *.webm *.ts *.m4v *.m4a *.mp3 *.aac *.flac *.wav *.ogg *.avi);;"
    "All Files (*.*)"
)
AUDIO_FILTER = "Audio Files (*.m4a *.aac *.mp3 *.flac *.opus *.ogg *.wav *.ac3 *.eac3);;All Files (*.*)"
SUB_FILTER = "Subtitle Files (*.srt *.vtt *.ass *.ssa *.sub);;All Files (*.*)"


class FfmpegTab(QWidget):
    """Multi-mode FFmpeg workbench with built-in FFprobe inspector."""

    job_submitted = Signal(object, bool)

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._tools: dict[str, ToolInfo] = {}
        self._build_ui()
        self._connect_signals()
        self.refresh_preview()

    def set_tools(self, tools: dict[str, ToolInfo]) -> None:
        self._tools = tools
        self.refresh_preview()

    def apply_config_defaults(self, config: AppConfig) -> None:
        self._config = config
        self.overwrite_chk.setChecked(config.overwrite_existing)
        self.refresh_preview()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 22, 28, 28)
        layout.setSpacing(16)

        header_row = QHBoxLayout()
        header_text = QVBoxLayout()
        title = QLabel("FFmpeg Media Tools")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Convert, remux, merge video/audio/subtitles, trim clips, extract audio, or run custom FFmpeg commands."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        header_text.addWidget(title)
        header_text.addWidget(subtitle)

        self.probe_btn = QPushButton("Inspect Media (FFprobe)")
        self.probe_btn.clicked.connect(self._inspect_media)
        header_row.addLayout(header_text, 1)
        header_row.addWidget(self.probe_btn)
        layout.addLayout(header_row)

        self.mode_tabs = QTabWidget()
        self.mode_tabs.addTab(self._build_convert_tab(), "Convert")
        self.mode_tabs.addTab(self._build_remux_tab(), "Remux")
        self.mode_tabs.addTab(self._build_merge_tab(), "Merge Tracks")
        self.mode_tabs.addTab(self._build_trim_tab(), "Trim / Cut")
        self.mode_tabs.addTab(self._build_extract_audio_tab(), "Extract Audio")
        self.mode_tabs.addTab(self._build_custom_tab(), "Custom")
        layout.addWidget(self.mode_tabs)

        # Action bar + overwrite toggle in one clean row
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.overwrite_chk = QCheckBox("Overwrite existing files (-y)")
        self.overwrite_chk.setChecked(self._config.overwrite_existing)
        self.queue_btn = QPushButton("Add to Queue")
        self.queue_btn.clicked.connect(lambda: self._submit(open_queue=False))
        self.run_btn = QPushButton("Run FFmpeg")
        self.run_btn.setObjectName("PrimaryButton")
        self.run_btn.setMinimumWidth(150)
        self.run_btn.clicked.connect(lambda: self._submit(open_queue=False))

        actions.addWidget(self.overwrite_chk)
        actions.addStretch()
        actions.addWidget(self.queue_btn)
        actions.addWidget(self.run_btn)
        layout.addLayout(actions)

        self.preview_drawer = CollapsibleSection("Show Generated FFmpeg Command", expanded=False)
        self.preview_box = CommandPreviewBox("FFmpeg Command Preview")
        self.preview_drawer.content_layout.addWidget(self.preview_box)
        layout.addWidget(self.preview_drawer)
        layout.addStretch()

        root.addWidget(make_scroll_page(content))

    def _build_convert_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(10)

        self.conv_input = PathPicker("open_file", "Select input video or audio file...", MEDIA_FILTER)
        self.conv_output = PathPicker("save_file", "Output file path...", MEDIA_FILTER)
        self.conv_container = QComboBox()
        self.conv_container.addItems(["mp4", "mkv", "webm", "mov", "mp3", "m4a", "flac", "wav"])

        self.conv_vcodec = QComboBox()
        self.conv_vcodec.addItems(
            ["libx264", "libx265", "copy", "libvpx-vp9", "libaom-av1", "h264_nvenc", "hevc_nvenc", "none"]
        )
        self.conv_crf = QSpinBox()
        self.conv_crf.setRange(0, 51)
        self.conv_crf.setValue(22)
        self.conv_preset = QComboBox()
        self.conv_preset.addItems(
            ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"]
        )
        self.conv_preset.setCurrentText("medium")
        self.conv_res = QComboBox()
        self.conv_res.addItems(["Original", "3840x2160", "2560x1440", "1920x1080", "1280x720", "854x480"])

        self.conv_acodec = QComboBox()
        self.conv_acodec.addItems(["aac", "copy", "libopus", "libmp3lame", "flac", "pcm_s16le", "none"])
        self.conv_abitrate = QComboBox()
        self.conv_abitrate.addItems(["96k", "128k", "160k", "192k", "256k", "320k"])
        self.conv_abitrate.setCurrentText("192k")

        self.conv_extra = QLineEdit()
        self.conv_extra.setPlaceholderText("Optional extra FFmpeg args (e.g. -r 30 -pix_fmt yuv420p)")

        v_row = QHBoxLayout()
        v_row.addWidget(self.conv_vcodec, 2)
        v_row.addWidget(QLabel("CRF:"))
        v_row.addWidget(self.conv_crf)
        v_row.addWidget(QLabel("Preset:"))
        v_row.addWidget(self.conv_preset, 1)
        v_row.addWidget(QLabel("Scale:"))
        v_row.addWidget(self.conv_res, 1)

        a_row = QHBoxLayout()
        a_row.addWidget(self.conv_acodec, 1)
        a_row.addWidget(QLabel("Bitrate:"))
        a_row.addWidget(self.conv_abitrate, 1)
        a_row.addWidget(QLabel("Format:"))
        a_row.addWidget(self.conv_container, 1)

        form.addRow("Input File:", self.conv_input)
        form.addRow("Output File:", self.conv_output)
        form.addRow("Video Settings:", v_row)
        form.addRow("Audio & Format:", a_row)
        form.addRow("Extra Args:", self.conv_extra)
        return w

    def _build_remux_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(10)

        self.remux_input = PathPicker("open_file", "Select input file (e.g. .ts, .mkv, .mp4)...", MEDIA_FILTER)
        self.remux_format = QComboBox()
        self.remux_format.addItems(["mp4", "mkv", "mov", "ts", "webm"])
        self.remux_output = PathPicker("save_file", "Output container path...", MEDIA_FILTER)
        self.remux_all_streams = QCheckBox("Copy all video, audio, and subtitle streams (-map 0)")
        self.remux_all_streams.setChecked(True)
        self.remux_faststart = QCheckBox("Enable MP4 faststart for web playback (-movflags +faststart)")
        self.remux_faststart.setChecked(True)

        form.addRow("Input File:", self.remux_input)
        form.addRow("Target Container:", self.remux_format)
        form.addRow("Output File:", self.remux_output)
        form.addRow("", self.remux_all_streams)
        form.addRow("", self.remux_faststart)
        return w

    def _build_merge_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        form = QFormLayout()
        self.merge_video = PathPicker("open_file", "Select video track file (optional if audio-only)...", MEDIA_FILTER)
        self.merge_output = PathPicker("save_file", "Output merged file (.mp4 or .mkv)...", MEDIA_FILTER)
        self.merge_extra = QLineEdit()
        self.merge_extra.setPlaceholderText("Optional extra mux flags (e.g. -shortest)")
        form.addRow("Video Track:", self.merge_video)
        form.addRow("Output File:", self.merge_output)
        form.addRow("Extra Args:", self.merge_extra)
        layout.addLayout(form)

        lists_row = QHBoxLayout()
        lists_row.setSpacing(12)

        # Audio tracks list
        audio_card = SectionCard("Audio Tracks")
        self.merge_audio_list = QListWidget()
        self.merge_audio_list.setMaximumHeight(110)
        a_btns = QHBoxLayout()
        add_audio_btn = QPushButton("Add Audio...")
        add_audio_btn.clicked.connect(lambda: self._add_list_files(self.merge_audio_list, AUDIO_FILTER))
        rem_audio_btn = QPushButton("Remove")
        rem_audio_btn.clicked.connect(lambda: self._remove_selected(self.merge_audio_list))
        a_btns.addWidget(add_audio_btn)
        a_btns.addWidget(rem_audio_btn)
        a_btns.addStretch()
        audio_card.body_layout().addWidget(self.merge_audio_list)
        audio_card.body_layout().addLayout(a_btns)

        # Subtitle tracks list
        sub_card = SectionCard("Subtitle Tracks")
        self.merge_sub_list = QListWidget()
        self.merge_sub_list.setMaximumHeight(110)
        s_btns = QHBoxLayout()
        add_sub_btn = QPushButton("Add Subtitles...")
        add_sub_btn.clicked.connect(lambda: self._add_list_files(self.merge_sub_list, SUB_FILTER))
        rem_sub_btn = QPushButton("Remove")
        rem_sub_btn.clicked.connect(lambda: self._remove_selected(self.merge_sub_list))
        s_btns.addWidget(add_sub_btn)
        s_btns.addWidget(rem_sub_btn)
        s_btns.addStretch()
        sub_card.body_layout().addWidget(self.merge_sub_list)
        sub_card.body_layout().addLayout(s_btns)

        lists_row.addWidget(audio_card, 1)
        lists_row.addWidget(sub_card, 1)
        layout.addLayout(lists_row)
        return w

    def _build_trim_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(10)

        self.trim_input = PathPicker("open_file", "Select input media file...", MEDIA_FILTER)
        self.trim_output = PathPicker("save_file", "Output trimmed file...", MEDIA_FILTER)

        time_row = QHBoxLayout()
        self.trim_start = QLineEdit("00:00:00")
        self.trim_end = QLineEdit()
        self.trim_end.setPlaceholderText("e.g. 00:01:30")
        self.trim_duration = QLineEdit()
        self.trim_duration.setPlaceholderText("or duration e.g. 00:00:45")
        time_row.addWidget(QLabel("Start (-ss):"))
        time_row.addWidget(self.trim_start)
        time_row.addWidget(QLabel("End (-to):"))
        time_row.addWidget(self.trim_end)
        time_row.addWidget(QLabel("Duration (-t):"))
        time_row.addWidget(self.trim_duration)

        self.trim_copy_chk = QCheckBox(
            "Fast lossless stream copy (-c copy). Uncheck for frame-accurate re-encoding."
        )
        self.trim_copy_chk.setChecked(True)

        form.addRow("Input File:", self.trim_input)
        form.addRow("Output File:", self.trim_output)
        form.addRow("Clip Range:", time_row)
        form.addRow("", self.trim_copy_chk)
        return w

    def _build_extract_audio_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(10)

        self.ext_input = PathPicker("open_file", "Select video or media file...", MEDIA_FILTER)
        self.ext_codec = QComboBox()
        self.ext_codec.addItems(["copy", "aac", "libmp3lame", "flac", "libopus", "pcm_s16le"])
        self.ext_bitrate = QComboBox()
        self.ext_bitrate.addItems(["128k", "192k", "256k", "320k"])
        self.ext_bitrate.setCurrentText("192k")
        self.ext_output = PathPicker("save_file", "Output audio path...", AUDIO_FILTER)

        row = QHBoxLayout()
        row.addWidget(self.ext_codec, 1)
        row.addWidget(QLabel("Bitrate:"))
        row.addWidget(self.ext_bitrate, 1)

        form.addRow("Input File:", self.ext_input)
        form.addRow("Audio Codec:", row)
        form.addRow("Output File:", self.ext_output)
        return w

    def _build_custom_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(16, 16, 16, 16)
        form.setSpacing(10)

        self.cust_input = PathPicker("open_file", "Optional {input} file...", MEDIA_FILTER)
        self.cust_output = PathPicker("save_file", "Optional {output} file...", MEDIA_FILTER)
        self.cust_args = QPlainTextEdit()
        self.cust_args.setObjectName("CodeBox")
        self.cust_args.setMaximumHeight(92)
        self.cust_args.setPlainText("-hide_banner -y -i {input} -c copy {output}")

        form.addRow("{input} File:", self.cust_input)
        form.addRow("{output} File:", self.cust_output)
        form.addRow("Arguments:", self.cust_args)
        return w

    def _connect_signals(self) -> None:
        self.mode_tabs.currentChanged.connect(self.refresh_preview)
        self.overwrite_chk.toggled.connect(self.refresh_preview)

        # Convert auto-output + preview
        self.conv_input.path_changed.connect(self._auto_fill_convert_output)
        self.conv_container.currentTextChanged.connect(self._auto_fill_convert_output)
        for sig in (
            self.conv_output.path_changed,
            self.conv_vcodec.currentTextChanged,
            self.conv_crf.valueChanged,
            self.conv_preset.currentTextChanged,
            self.conv_res.currentTextChanged,
            self.conv_acodec.currentTextChanged,
            self.conv_abitrate.currentTextChanged,
            self.conv_extra.textChanged,
        ):
            sig.connect(self.refresh_preview)

        # Remux
        self.remux_input.path_changed.connect(self._auto_fill_remux_output)
        self.remux_format.currentTextChanged.connect(self._auto_fill_remux_output)
        self.remux_output.path_changed.connect(self.refresh_preview)
        self.remux_all_streams.toggled.connect(self.refresh_preview)
        self.remux_faststart.toggled.connect(self.refresh_preview)

        # Merge
        self.merge_video.path_changed.connect(self._auto_fill_merge_output)
        self.merge_output.path_changed.connect(self.refresh_preview)
        self.merge_extra.textChanged.connect(self.refresh_preview)

        # Trim
        self.trim_input.path_changed.connect(self._auto_fill_trim_output)
        self.trim_output.path_changed.connect(self.refresh_preview)
        self.trim_start.textChanged.connect(self.refresh_preview)
        self.trim_end.textChanged.connect(self.refresh_preview)
        self.trim_duration.textChanged.connect(self.refresh_preview)
        self.trim_copy_chk.toggled.connect(self.refresh_preview)

        # Extract audio
        self.ext_input.path_changed.connect(self._auto_fill_extract_output)
        self.ext_codec.currentTextChanged.connect(self._auto_fill_extract_output)
        self.ext_bitrate.currentTextChanged.connect(self.refresh_preview)
        self.ext_output.path_changed.connect(self.refresh_preview)

        # Custom
        self.cust_input.path_changed.connect(self.refresh_preview)
        self.cust_output.path_changed.connect(self.refresh_preview)
        self.cust_args.textChanged.connect(self.refresh_preview)

    def _auto_fill_convert_output(self) -> None:
        src = self.conv_input.text()
        if src:
            self.conv_output.setText(
                suggest_output_path(src, "_converted", self.conv_container.currentText())
            )
        self.refresh_preview()

    def _auto_fill_remux_output(self) -> None:
        src = self.remux_input.text()
        if src:
            self.remux_output.setText(
                suggest_output_path(src, "_remuxed", self.remux_format.currentText())
            )
        self.refresh_preview()

    def _auto_fill_merge_output(self) -> None:
        src = self.merge_video.text()
        if src and not self.merge_output.text():
            self.merge_output.setText(suggest_output_path(src, "_merged", "mkv"))
        self.refresh_preview()

    def _auto_fill_trim_output(self) -> None:
        src = self.trim_input.text()
        if src:
            self.trim_output.setText(suggest_output_path(src, "_trimmed"))
        self.refresh_preview()

    def _auto_fill_extract_output(self) -> None:
        src = self.ext_input.text()
        codec_ext = {
            "copy": "m4a",
            "aac": "m4a",
            "libmp3lame": "mp3",
            "flac": "flac",
            "libopus": "opus",
            "pcm_s16le": "wav",
        }
        if src:
            ext = codec_ext.get(self.ext_codec.currentText(), "m4a")
            self.ext_output.setText(suggest_output_path(src, "_audio", ext))
        self.refresh_preview()

    def _add_list_files(self, widget: QListWidget, file_filter: str) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Select Track Files", "", file_filter)
        for path in files:
            widget.addItem(path)
        self.refresh_preview()

    def _remove_selected(self, widget: QListWidget) -> None:
        for item in widget.selectedItems():
            widget.takeItem(widget.row(item))
        self.refresh_preview()

    def _resolve_ffmpeg(self) -> str:
        info = self._tools.get("ffmpeg")
        return info.resolved_path if info and info.resolved_path else "ffmpeg"

    def _build_current_command(self) -> tuple[str, list[str], str]:
        exe = self._resolve_ffmpeg()
        ow = self.overwrite_chk.isChecked()
        idx = self.mode_tabs.currentIndex()

        if idx == 0:
            prog, args = build_ffmpeg_convert_command(
                exe,
                FfmpegConvertOptions(
                    input_path=self.conv_input.text(),
                    output_path=self.conv_output.text(),
                    video_codec=self.conv_vcodec.currentText(),
                    crf=self.conv_crf.value(),
                    preset=self.conv_preset.currentText(),
                    resolution=self.conv_res.currentText(),
                    audio_codec=self.conv_acodec.currentText(),
                    audio_bitrate=self.conv_abitrate.currentText(),
                    overwrite=ow,
                    extra_args=self.conv_extra.text(),
                ),
            )
            return prog, args, f"FFmpeg Convert: {Path(self.conv_output.text()).name}"

        if idx == 1:
            prog, args = build_ffmpeg_remux_command(
                exe,
                FfmpegRemuxOptions(
                    input_path=self.remux_input.text(),
                    output_path=self.remux_output.text(),
                    copy_all_streams=self.remux_all_streams.isChecked(),
                    faststart_mp4=self.remux_faststart.isChecked(),
                    overwrite=ow,
                ),
            )
            return prog, args, f"FFmpeg Remux: {Path(self.remux_output.text()).name}"

        if idx == 2:
            audios = [self.merge_audio_list.item(i).text() for i in range(self.merge_audio_list.count())]
            subs = [self.merge_sub_list.item(i).text() for i in range(self.merge_sub_list.count())]
            prog, args = build_ffmpeg_merge_command(
                exe,
                FfmpegMergeOptions(
                    video_path=self.merge_video.text(),
                    audio_paths=audios,
                    subtitle_paths=subs,
                    output_path=self.merge_output.text(),
                    overwrite=ow,
                    extra_args=self.merge_extra.text(),
                ),
            )
            return prog, args, f"FFmpeg Merge: {Path(self.merge_output.text()).name}"

        if idx == 3:
            prog, args = build_ffmpeg_trim_command(
                exe,
                FfmpegTrimOptions(
                    input_path=self.trim_input.text(),
                    output_path=self.trim_output.text(),
                    start_time=self.trim_start.text(),
                    end_time=self.trim_end.text(),
                    duration=self.trim_duration.text(),
                    stream_copy=self.trim_copy_chk.isChecked(),
                    overwrite=ow,
                ),
            )
            return prog, args, f"FFmpeg Trim: {Path(self.trim_output.text()).name}"

        if idx == 4:
            prog, args = build_ffmpeg_extract_audio_command(
                exe,
                FfmpegExtractAudioOptions(
                    input_path=self.ext_input.text(),
                    output_path=self.ext_output.text(),
                    audio_codec=self.ext_codec.currentText(),
                    bitrate=self.ext_bitrate.currentText(),
                    overwrite=ow,
                ),
            )
            return prog, args, f"Extract Audio: {Path(self.ext_output.text()).name}"

        prog, args = build_ffmpeg_custom_command(
            exe,
            self.cust_args.toPlainText(),
            input_path=self.cust_input.text(),
            output_path=self.cust_output.text(),
        )
        return prog, args, "FFmpeg Custom Job"

    def refresh_preview(self) -> None:
        try:
            prog, args, _title = self._build_current_command()
            self.preview_box.set_command(format_command(prog, args))
        except ValueError as exc:
            self.preview_box.set_error(str(exc))

    def _submit(self, open_queue: bool) -> None:
        try:
            prog, args, title = self._build_current_command()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid FFmpeg Options", str(exc))
            return

        info = self._tools.get("ffmpeg")
        if info and not info.found:
            reply = QMessageBox.question(
                self,
                "FFmpeg Not Found",
                "FFmpeg was not detected on your system yet.\n"
                "Do you still want to add this job to the queue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        job = MediaJob(title=title, tool_kind="ffmpeg", program=prog, args=args)
        self.job_submitted.emit(job, open_queue)

    def _current_input_file(self) -> str:
        pickers = [
            self.conv_input,
            self.remux_input,
            self.merge_video,
            self.trim_input,
            self.ext_input,
            self.cust_input,
        ]
        idx = self.mode_tabs.currentIndex()
        if 0 <= idx < len(pickers):
            return pickers[idx].text()
        return ""

    def _inspect_media(self) -> None:
        target = self._current_input_file()
        if not target:
            target, _ = QFileDialog.getOpenFileName(self, "Select Media File to Inspect", "", MEDIA_FILTER)
        if not target:
            return

        probe_info = self._tools.get("ffprobe")
        ffprobe_path = probe_info.resolved_path if probe_info else ""
        try:
            output = inspect_media_with_ffprobe(ffprobe_path, target)
        except Exception as exc:
            QMessageBox.warning(self, "FFprobe Inspection Failed", str(exc))
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Media Info — {Path(target).name}")
        dlg.resize(680, 480)
        v = QVBoxLayout(dlg)
        text = QPlainTextEdit()
        text.setObjectName("CodeBox")
        text.setReadOnly(True)
        text.setPlainText(output)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        v.addWidget(text)
        v.addWidget(buttons)
        dlg.exec()
