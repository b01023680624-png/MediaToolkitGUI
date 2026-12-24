"""Clean, simple mp4decrypt (Bento4) tab supporting single-file and batch decryption."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from app.core.commands import (
    Mp4DecryptOptions,
    build_mp4decrypt_command,
    format_command,
    parse_lines,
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


MP4_FILTER = "MP4 / Fragmented Media (*.mp4 *.m4v *.m4a *.m4s *.ismv *.isma);;All Files (*.*)"


class DecryptTab(QWidget):
    """Simple GUI frontend for Bento4 mp4decrypt."""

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
        if not self.batch_out_dir.text() and config.default_output_dir:
            self.batch_out_dir.setText(config.default_output_dir)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 22, 28, 28)
        layout.setSpacing(16)

        title = QLabel("Decrypt MP4")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Decrypt encrypted MP4, M4V, M4A, or fragmented M4S files using mp4decrypt and KID:KEY pairs."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        main_card = SectionCard()

        # Mode switcher row
        mode_row = QHBoxLayout()
        self.single_radio = QRadioButton("Single File")
        self.single_radio.setChecked(True)
        self.batch_radio = QRadioButton("Batch Multiple Files")
        mode_row.addWidget(self.single_radio)
        mode_row.addWidget(self.batch_radio)
        mode_row.addStretch()
        main_card.body_layout().addLayout(mode_row)

        # Single-file container
        self.single_widget = QWidget()
        s_form = QFormLayout(self.single_widget)
        s_form.setContentsMargins(0, 4, 0, 0)
        s_form.setSpacing(10)
        self.input_picker = PathPicker(
            "open_file", "Drop or browse encrypted .mp4 / .m4a / .m4v / .m4s file...", MP4_FILTER
        )
        self.output_picker = PathPicker(
            "save_file", "Decrypted output file path...", MP4_FILTER, show_open_folder=True
        )
        s_form.addRow("Encrypted File:", self.input_picker)
        s_form.addRow("Output File:", self.output_picker)
        main_card.body_layout().addWidget(self.single_widget)

        # Batch container
        self.batch_widget = QWidget()
        b_layout = QVBoxLayout(self.batch_widget)
        b_layout.setContentsMargins(0, 4, 0, 0)
        b_layout.setSpacing(8)
        self.batch_list = QListWidget()
        self.batch_list.setMaximumHeight(110)
        b_btns = QHBoxLayout()
        add_btn = QPushButton("Add Files...")
        add_btn.clicked.connect(self._add_batch_files)
        rem_btn = QPushButton("Remove Selected")
        rem_btn.clicked.connect(self._remove_batch_selected)
        clr_btn = QPushButton("Clear")
        clr_btn.clicked.connect(self._clear_batch_list)
        b_btns.addWidget(add_btn)
        b_btns.addWidget(rem_btn)
        b_btns.addWidget(clr_btn)
        b_btns.addStretch()

        b_form = QFormLayout()
        self.batch_out_dir = PathPicker(
            "directory", "Output folder for decrypted files...", show_open_folder=True
        )
        if self._config.default_output_dir:
            self.batch_out_dir.setText(self._config.default_output_dir)
        self.batch_suffix_edit = QLineEdit("_decrypted")
        b_form.addRow("Output Folder:", self.batch_out_dir)
        b_form.addRow("Suffix:", self.batch_suffix_edit)
        b_layout.addWidget(self.batch_list)
        b_layout.addLayout(b_btns)
        b_layout.addLayout(b_form)
        self.batch_widget.setVisible(False)
        main_card.body_layout().addWidget(self.batch_widget)

        # Keys input
        k_form = QFormLayout()
        k_form.setSpacing(10)
        self.keys_edit = QPlainTextEdit()
        self.keys_edit.setObjectName("CodeBox")
        self.keys_edit.setMaximumHeight(88)
        self.keys_edit.setPlaceholderText(
            "Enter one KID:KEY or TRACK_ID:KEY per line\nExample: eb676abbcb345e96bbcf616630f1a3da:100b6c20940f779a4589152b57d2dacb"
        )
        k_form.addRow("Decryption Keys:", self.keys_edit)
        main_card.body_layout().addLayout(k_form)

        # Action row
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.queue_btn = QPushButton("Add to Queue")
        self.queue_btn.clicked.connect(lambda: self._submit(open_queue=False))
        self.run_btn = QPushButton("Decrypt Now")
        self.run_btn.setObjectName("PrimaryButton")
        self.run_btn.setMinimumWidth(150)
        self.run_btn.clicked.connect(lambda: self._submit(open_queue=False))
        actions.addStretch()
        actions.addWidget(self.queue_btn)
        actions.addWidget(self.run_btn)
        main_card.body_layout().addLayout(actions)
        layout.addWidget(main_card)

        # Collapsible Advanced Options
        self.advanced_drawer = CollapsibleSection(
            "Advanced Options (Fragments Info, Command Preview)", expanded=False
        )
        adv_card = SectionCard()
        adv_form = QFormLayout()
        adv_form.setSpacing(8)
        self.fragments_picker = PathPicker(
            "open_file",
            "Optional --fragments-info init segment (for fragmented .m4s files)...",
            MP4_FILTER,
        )
        self.show_progress_chk = QCheckBox("Show decryption progress (--show-progress)")
        self.show_progress_chk.setChecked(True)
        adv_form.addRow("Fragments Info:", self.fragments_picker)
        adv_form.addRow("", self.show_progress_chk)
        adv_card.body_layout().addLayout(adv_form)
        self.advanced_drawer.content_layout.addWidget(adv_card)

        self.preview_box = CommandPreviewBox("Generated mp4decrypt Command")
        self.advanced_drawer.content_layout.addWidget(self.preview_box)
        layout.addWidget(self.advanced_drawer)
        layout.addStretch()

        root.addWidget(make_scroll_page(content))

    def _connect_signals(self) -> None:
        self.single_radio.toggled.connect(self._on_mode_changed)
        self.input_picker.path_changed.connect(self._auto_fill_single_output)
        self.output_picker.path_changed.connect(self.refresh_preview)
        self.batch_out_dir.path_changed.connect(self.refresh_preview)
        self.batch_suffix_edit.textChanged.connect(self.refresh_preview)
        self.keys_edit.textChanged.connect(self.refresh_preview)
        self.fragments_picker.path_changed.connect(self.refresh_preview)
        self.show_progress_chk.toggled.connect(self.refresh_preview)

    def _on_mode_changed(self, is_single: bool) -> None:
        self.single_widget.setVisible(is_single)
        self.batch_widget.setVisible(not is_single)
        self.refresh_preview()

    def _auto_fill_single_output(self) -> None:
        src = self.input_picker.text()
        if src:
            self.output_picker.setText(suggest_output_path(src, "_decrypted"))
        self.refresh_preview()

    def _add_batch_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Select Encrypted MP4/M4S Files", "", MP4_FILTER)
        for f in files:
            self.batch_list.addItem(f)
        self.refresh_preview()

    def _remove_batch_selected(self) -> None:
        for item in self.batch_list.selectedItems():
            self.batch_list.takeItem(self.batch_list.row(item))
        self.refresh_preview()

    def _clear_batch_list(self) -> None:
        self.batch_list.clear()
        self.refresh_preview()

    def _resolve_binary(self) -> str:
        info = self._tools.get("mp4decrypt")
        return info.resolved_path if info and info.resolved_path else "mp4decrypt"

    def _collect_jobs(self) -> list[tuple[str, list[str], str, str]]:
        exe = self._resolve_binary()
        keys = parse_lines(self.keys_edit.toPlainText())
        frag = self.fragments_picker.text()
        show_prog = self.show_progress_chk.isChecked()

        if self.single_radio.isChecked():
            out_path = self.output_picker.text()
            prog, args = build_mp4decrypt_command(
                exe,
                Mp4DecryptOptions(
                    input_path=self.input_picker.text(),
                    output_path=out_path,
                    keys=keys,
                    fragments_info=frag,
                    show_progress=show_prog,
                ),
            )
            return [(prog, args, f"Decrypt: {Path(self.input_picker.text()).name}", out_path)]

        if self.batch_list.count() == 0:
            raise ValueError("Add at least one encrypted file to the batch list.")
        out_dir = self.batch_out_dir.text()
        if not out_dir:
            raise ValueError("Select an output folder for batch decryption.")
        suffix = self.batch_suffix_edit.text().strip() or "_decrypted"

        jobs: list[tuple[str, list[str], str, str]] = []
        for i in range(self.batch_list.count()):
            in_path = Path(self.batch_list.item(i).text())
            out_path = Path(out_dir) / f"{in_path.stem}{suffix}{in_path.suffix}"
            prog, args = build_mp4decrypt_command(
                exe,
                Mp4DecryptOptions(
                    input_path=str(in_path),
                    output_path=str(out_path),
                    keys=keys,
                    fragments_info=frag,
                    show_progress=show_prog,
                ),
            )
            jobs.append((prog, args, f"Decrypt: {in_path.name}", str(out_path)))
        return jobs

    def refresh_preview(self) -> None:
        try:
            jobs = self._collect_jobs()
            if len(jobs) == 1:
                prog, args, _, _ = jobs[0]
                self.preview_box.set_command(format_command(prog, args))
            else:
                prog, args, _, _ = jobs[0]
                self.preview_box.set_command(
                    f"# Batch of {len(jobs)} jobs (showing first):\n{format_command(prog, args)}"
                )
        except ValueError as exc:
            self.preview_box.set_error(str(exc))

    def _submit(self, open_queue: bool) -> None:
        try:
            built = self._collect_jobs()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid mp4decrypt Options", str(exc))
            return

        if not self.single_radio.isChecked() and self.batch_out_dir.text():
            Path(self.batch_out_dir.text()).mkdir(parents=True, exist_ok=True)

        info = self._tools.get("mp4decrypt")
        if info and not info.found:
            reply = QMessageBox.question(
                self,
                "mp4decrypt Not Found",
                "mp4decrypt was not detected yet.\n"
                "Open Settings -> Auto-Install Missing Tools to install it automatically.\n\n"
                "Do you still want to queue the job(s)?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        for idx, (prog, args, title, out_hint) in enumerate(built):
            job = MediaJob(
                title=title,
                tool_kind="mp4decrypt",
                program=prog,
                args=args,
                output_hint=out_hint,
            )
            self.job_submitted.emit(job, open_queue and idx == 0)
