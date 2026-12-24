"""Tool Path Manager & Settings tab with one-click automatic CLI binary installation."""

from __future__ import annotations

from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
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

from app.core.browser_bridge import (
    build_extension_snippet,
    mark_internal_clipboard_text,
)
from app.core.config import ConfigManager
from app.core.installer import install_missing_tools
from app.core.tools import TOOL_CATALOG, ToolInfo
from app.ui.widgets import PathPicker, SectionCard, StatusPill, make_scroll_page


class _ToolInstallWorker(QThread):
    """Background worker that downloads missing CLI binaries without freezing the GUI."""

    status_message = Signal(str)
    install_finished = Signal(dict)

    def __init__(self, missing_keys: set[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._missing_keys = missing_keys

    def run(self) -> None:
        results = install_missing_tools(
            missing_keys=self._missing_keys,
            log_cb=self.status_message.emit,
        )
        self.install_finished.emit(results)


class SettingsTab(QWidget):
    """Configure CLI tool binary paths, auto-detect/install binaries, and save default preferences."""

    settings_saved = Signal()
    detect_requested = Signal(bool)  # clear_manual_overrides

    def __init__(self, config_manager: ConfigManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config_manager = config_manager
        self._tool_pickers: dict[str, PathPicker] = {}
        self._tool_pills: dict[str, StatusPill] = {}
        self._tool_versions: dict[str, QLabel] = {}
        self._latest_tools: dict[str, ToolInfo] = {}
        self._install_worker: _ToolInstallWorker | None = None
        self._build_ui()
        self.load_from_config()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(14)

        title = QLabel("Tool Paths & Settings")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Point MediaToolkit GUI to your N_m3u8DL-RE, FFmpeg, FFprobe, and mp4decrypt binaries, "
            "or click 'Auto-Install Missing Tools' to download them automatically into tools/."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Tool Manager Card
        tools_card = SectionCard(
            "External CLI Binaries",
            "Leave a path empty to auto-detect from the local tools/ folder or system PATH.",
        )

        btn_bar = QHBoxLayout()
        self.install_btn = QPushButton("Auto-Install Missing Tools")
        self.install_btn.setObjectName("SuccessButton")
        self.install_btn.clicked.connect(self._install_missing_tools)

        auto_btn = QPushButton("Auto-Detect All Tools")
        auto_btn.setObjectName("PrimaryButton")
        auto_btn.clicked.connect(self._auto_detect_all)

        verify_btn = QPushButton("Verify Configured Paths")
        verify_btn.clicked.connect(self._save_and_verify)

        btn_bar.addWidget(self.install_btn)
        btn_bar.addWidget(auto_btn)
        btn_bar.addWidget(verify_btn)
        btn_bar.addStretch()
        tools_card.body_layout().addLayout(btn_bar)

        self.install_status_lbl = QLabel("")
        self.install_status_lbl.setObjectName("MutedLabel")
        self.install_status_lbl.setWordWrap(True)
        tools_card.body_layout().addWidget(self.install_status_lbl)

        for key, meta in TOOL_CATALOG.items():
            row_box = QVBoxLayout()
            row_box.setSpacing(4)

            top = QHBoxLayout()
            name_lbl = QLabel(str(meta["display_name"]))
            name_lbl.setObjectName("SectionTitle")
            desc_lbl = QLabel(f"— {meta['description']}")
            desc_lbl.setObjectName("MutedLabel")

            pill = StatusPill("Checking...", "muted")
            dl_btn = QPushButton("Download")
            dl_btn.setMinimumWidth(104)
            dl_url = str(meta["download_url"])
            dl_btn.clicked.connect(
                lambda _=False, url=dl_url: QDesktopServices.openUrl(QUrl(url))
            )

            top.addWidget(name_lbl)
            top.addWidget(desc_lbl, 1)
            top.addWidget(pill)
            top.addWidget(dl_btn)

            picker = PathPicker(
                mode="open_file",
                placeholder=f"Auto-detect {', '.join(meta['executable_names'])} or browse...",
                file_filter="Executables (*.exe *);;All Files (*.*)",
            )
            ver_lbl = QLabel("")
            ver_lbl.setObjectName("MutedLabel")
            ver_lbl.setWordWrap(True)

            row_box.addLayout(top)
            row_box.addWidget(picker)
            row_box.addWidget(ver_lbl)
            tools_card.body_layout().addLayout(row_box)

            self._tool_pickers[key] = picker
            self._tool_pills[key] = pill
            self._tool_versions[key] = ver_lbl

        layout.addWidget(tools_card)

        # Browser Extension Bridge & Smart Clipboard Watcher Card
        bridge_card = SectionCard(
            "Browser Extension Bridge & Smart Clipboard Watcher",
            "Receive stream URLs, headers, and CLI commands directly from your browser extension (127.0.0.1) or automatically when copied to clipboard.",
        )

        bridge_hdr = QHBoxLayout()
        bridge_hdr.setSpacing(8)
        self.bridge_status_pill = StatusPill("Bridge Stopped", "muted")
        self.bridge_status_lbl = QLabel("")
        self.bridge_status_lbl.setObjectName("MutedLabel")
        self.bridge_status_lbl.setWordWrap(True)
        bridge_hdr.addWidget(self.bridge_status_pill)
        bridge_hdr.addWidget(self.bridge_status_lbl, 1)
        bridge_card.body_layout().addLayout(bridge_hdr)

        b_form = QFormLayout()
        b_form.setSpacing(10)

        self.clip_watch_chk = QCheckBox(
            "Watch clipboard for copied N_m3u8DL-RE commands, curl commands, and .m3u8 / .mpd URLs"
        )
        self.clip_auto_import_chk = QCheckBox(
            "Auto-import clipboard matches immediately (skip confirmation banner and run Load Streams)"
        )
        self.local_api_chk = QCheckBox(
            "Enable Local Browser Extension HTTP Bridge (loopback 127.0.0.1 only)"
        )

        port_token_row = QHBoxLayout()
        port_token_row.setSpacing(8)
        self.api_port_spin = QSpinBox()
        self.api_port_spin.setRange(1024, 65535)
        self.api_port_spin.setMinimumWidth(110)
        self.api_port_spin.valueChanged.connect(self._refresh_snippet_preview)

        self.api_token_edit = QLineEdit()
        self.api_token_edit.setPlaceholderText("Optional X-MediaToolkit-Token secret (leave blank for local-only)")
        self.api_token_edit.textChanged.connect(self._refresh_snippet_preview)

        port_token_row.addWidget(QLabel("Port:"))
        port_token_row.addWidget(self.api_port_spin)
        port_token_row.addWidget(QLabel("Token:"))
        port_token_row.addWidget(self.api_token_edit, 1)

        b_form.addRow("Clipboard Watcher:", self.clip_watch_chk)
        b_form.addRow("", self.clip_auto_import_chk)
        b_form.addRow("Local API Bridge:", self.local_api_chk)
        b_form.addRow("Endpoint Config:", port_token_row)
        bridge_card.body_layout().addLayout(b_form)

        snip_hdr = QHBoxLayout()
        snip_lbl = QLabel("Extension JS Snippet (POST /api/import & /api/update-link):")
        snip_lbl.setObjectName("MutedLabel")
        self.copy_snippet_btn = QPushButton("Copy JS Snippet")
        self.copy_snippet_btn.clicked.connect(self._copy_extension_snippet)
        snip_hdr.addWidget(snip_lbl, 1)
        snip_hdr.addWidget(self.copy_snippet_btn)
        bridge_card.body_layout().addLayout(snip_hdr)

        self.snippet_box = QPlainTextEdit()
        self.snippet_box.setObjectName("CodeBox")
        self.snippet_box.setReadOnly(True)
        self.snippet_box.setMinimumHeight(176)
        self.snippet_box.setMaximumHeight(196)
        bridge_card.body_layout().addWidget(self.snippet_box)

        layout.addWidget(bridge_card)

        # Preferences Card
        prefs_card = SectionCard("Default Workflow Preferences")
        form = QFormLayout()
        form.setSpacing(10)

        self.default_out_picker = PathPicker("directory", "Default output directory...")
        self.default_tmp_picker = PathPicker("directory", "Optional default temp directory...")
        self.max_jobs_spin = QSpinBox()
        self.max_jobs_spin.setRange(1, 8)
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 64)
        self.retries_spin = QSpinBox()
        self.retries_spin.setRange(0, 20)
        self.mux_fmt_combo = QComboBox()
        self.mux_fmt_combo.addItems(["mp4", "mkv"])
        self.del_temp_chk = QCheckBox("Delete temporary segments after download completes")
        self.overwrite_chk = QCheckBox("Overwrite existing FFmpeg output files by default (-y)")

        form.addRow("Default Output Folder:", self.default_out_picker)
        form.addRow("Default Temp Folder:", self.default_tmp_picker)
        form.addRow("Max Parallel Queue Jobs:", self.max_jobs_spin)
        form.addRow("Default Download Threads:", self.threads_spin)
        form.addRow("Default Retry Count:", self.retries_spin)
        form.addRow("Default Mux Format:", self.mux_fmt_combo)
        form.addRow("", self.del_temp_chk)
        form.addRow("", self.overwrite_chk)
        prefs_card.body_layout().addLayout(form)
        layout.addWidget(prefs_card)

        # Save row
        save_row = QHBoxLayout()
        self.saved_label = QLabel("")
        self.saved_label.setObjectName("MutedLabel")
        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("SuccessButton")
        save_btn.clicked.connect(self._save_and_verify)
        save_row.addWidget(self.saved_label, 1)
        save_row.addWidget(save_btn)
        layout.addLayout(save_row)
        layout.addStretch()

        root.addWidget(make_scroll_page(content))

    def load_from_config(self) -> None:
        cfg = self.config_manager.config
        for key, picker in self._tool_pickers.items():
            picker.setText(getattr(cfg.tools, key, ""))
        self.default_out_picker.setText(cfg.default_output_dir)
        self.default_tmp_picker.setText(cfg.default_temp_dir)
        self.max_jobs_spin.setValue(cfg.max_concurrent_jobs)
        self.threads_spin.setValue(cfg.default_thread_count)
        self.retries_spin.setValue(cfg.default_retry_count)
        idx = self.mux_fmt_combo.findText(cfg.default_mux_format)
        if idx >= 0:
            self.mux_fmt_combo.setCurrentIndex(idx)
        self.del_temp_chk.setChecked(cfg.delete_temp_after_done)
        self.overwrite_chk.setChecked(cfg.overwrite_existing)
        self.clip_watch_chk.setChecked(cfg.clipboard_watch_enabled)
        self.clip_auto_import_chk.setChecked(cfg.clipboard_auto_import)
        self.local_api_chk.setChecked(cfg.local_api_enabled)
        self.api_port_spin.setValue(cfg.local_api_port)
        self.api_token_edit.setText(cfg.local_api_token)
        self._refresh_snippet_preview()

    def update_bridge_status(self, running: bool, port: int, error: str = "") -> None:
        if running:
            self.bridge_status_pill.set_status(f"Listening :{port}", "ok")
            self.bridge_status_lbl.setText(
                f"Ready at http://127.0.0.1:{port}/api/import  (GET /api/status, POST /api/import, POST /api/update-link)"
            )
        elif error:
            self.bridge_status_pill.set_status("Port Error", "error")
            self.bridge_status_lbl.setText(f"Could not bind 127.0.0.1:{port}: {error}")
        else:
            self.bridge_status_pill.set_status("Bridge Off", "muted")
            self.bridge_status_lbl.setText("Local browser extension HTTP bridge is disabled.")

    def _refresh_snippet_preview(self) -> None:
        self.snippet_box.setPlainText(
            build_extension_snippet(self.api_port_spin.value(), self.api_token_edit.text().strip())
        )

    def _copy_extension_snippet(self) -> None:
        txt = self.snippet_box.toPlainText()
        if txt:
            mark_internal_clipboard_text(txt)
            clip = QApplication.clipboard()
            if clip is not None:
                clip.setText(txt)
            self.saved_label.setText("Copied extension JS snippet to clipboard.")

    def update_tool_statuses(self, tools: dict[str, ToolInfo]) -> None:
        self._latest_tools = tools
        any_missing = False
        for key, info in tools.items():
            pill = self._tool_pills.get(key)
            ver_lbl = self._tool_versions.get(key)
            picker = self._tool_pickers.get(key)
            if not pill or not ver_lbl or not picker:
                continue

            if info.found:
                pill.set_status("Ready", "ok")
                ver_lbl.setText(f"{info.version}  •  {info.resolved_path}")
                if not picker.text() and info.resolved_path:
                    picker.edit.setPlaceholderText(f"Auto-detected: {info.resolved_path}")
            else:
                any_missing = True
                pill.set_status("Not Found", "warn")
                ver_lbl.setText(
                    info.error or "Not found on PATH or in tools/. Click Auto-Install or Browse."
                )

        if self._install_worker is None or not self._install_worker.isRunning():
            self.install_btn.setEnabled(any_missing)
            self.install_btn.setText(
                "Auto-Install Missing Tools" if any_missing else "All Tools Installed"
            )

    def _install_missing_tools(self) -> None:
        if self._install_worker and self._install_worker.isRunning():
            return
        missing = {k for k, info in self._latest_tools.items() if not info.found}
        if not missing:
            self.install_status_lbl.setText("All CLI tools are already installed and ready.")
            return

        self.install_btn.setEnabled(False)
        self.install_btn.setText("Installing...")
        self.install_status_lbl.setText(f"Starting download for: {', '.join(sorted(missing))}...")

        self._install_worker = _ToolInstallWorker(missing, self)
        self._install_worker.status_message.connect(self.install_status_lbl.setText)
        self._install_worker.install_finished.connect(self._on_install_finished)
        self._install_worker.start()

    def _on_install_finished(self, results: dict[str, str]) -> None:
        failed = {k: v for k, v in results.items() if v != "OK"}
        self.detect_requested.emit(True)
        if failed:
            details = "\n".join(f"- {k}: {v}" for k, v in failed.items())
            self.install_status_lbl.setText("Some downloads failed. Check internet connection or use Download buttons.")
            QMessageBox.warning(
                self,
                "Partial Tool Install",
                f"Some tools could not be downloaded automatically:\n\n{details}",
            )
        else:
            self.install_status_lbl.setText("All missing tools were installed into tools/ and verified!")

    def _auto_detect_all(self) -> None:
        for key, picker in self._tool_pickers.items():
            picker.setText("")
            setattr(self.config_manager.config.tools, key, "")
        self.config_manager.save()
        self.detect_requested.emit(True)
        self.saved_label.setText("Auto-detection completed.")

    def _save_and_verify(self) -> None:
        cfg = self.config_manager.config
        for key, picker in self._tool_pickers.items():
            setattr(cfg.tools, key, picker.text())
        cfg.default_output_dir = self.default_out_picker.text()
        cfg.default_temp_dir = self.default_tmp_picker.text()
        cfg.max_concurrent_jobs = self.max_jobs_spin.value()
        cfg.default_thread_count = self.threads_spin.value()
        cfg.default_retry_count = self.retries_spin.value()
        cfg.default_mux_format = self.mux_fmt_combo.currentText()
        cfg.delete_temp_after_done = self.del_temp_chk.isChecked()
        cfg.overwrite_existing = self.overwrite_chk.isChecked()
        cfg.clipboard_watch_enabled = self.clip_watch_chk.isChecked()
        cfg.clipboard_auto_import = self.clip_auto_import_chk.isChecked()
        cfg.local_api_enabled = self.local_api_chk.isChecked()
        cfg.local_api_port = self.api_port_spin.value()
        cfg.local_api_token = self.api_token_edit.text().strip()

        self.config_manager.save()
        self.settings_saved.emit()
        self.saved_label.setText("Settings saved and tool paths verified.")
