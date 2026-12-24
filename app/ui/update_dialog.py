"""In-app Update dialog for updating MediaToolkit GUI and its bundled CLI tools."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.config import ConfigManager
from app.core.installer import install_missing_tools
from app.core.updater import UpdateCheckResult, apply_update, check_for_update
from app.ui.widgets import SectionCard
from app.version import APP_NAME, APP_VERSION


class _AppUpdateWorker(QThread):
    """Checks for and optionally installs an app update in a background thread."""

    log_line = Signal(str)
    check_done = Signal(object)  # UpdateCheckResult
    apply_done = Signal(dict, str)  # (result_dict, release_id)
    failed = Signal(str)

    def __init__(
        self,
        source: str,
        branch: str,
        installed_commit: str,
        install_now: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = source
        self._branch = branch
        self._installed_commit = installed_commit
        self._install_now = install_now

    def run(self) -> None:
        try:
            self.log_line.emit(f"Checking update source: {self._source}")
            result = check_for_update(
                self._source,
                branch=self._branch,
                installed_commit=self._installed_commit,
            )
            self.check_done.emit(result)
            if not self._install_now:
                return
            if not result.update_available:
                self.log_line.emit(f"Already up to date ({result.latest_label}).")
                return
            self.log_line.emit(f"Installing {result.latest_label}: {result.summary}")
            outcome = apply_update(result, log_cb=self.log_line.emit)
            self.apply_done.emit(outcome, result.release_id)
        except Exception as exc:
            self.failed.emit(str(exc))


class _CliToolsUpdateWorker(QThread):
    """Re-downloads the newest official N_m3u8DL-RE, FFmpeg, and mp4decrypt binaries."""

    log_line = Signal(str)
    finished_all = Signal(dict)

    def run(self) -> None:
        results = install_missing_tools(
            missing_keys={"n_m3u8dl_re", "ffmpeg", "ffprobe", "mp4decrypt"},
            log_cb=self.log_line.emit,
        )
        self.finished_all.emit(results)


class UpdateDialog(QDialog):
    """Clean dialog for one-click app updates and CLI binary updates."""

    tools_updated = Signal()

    def __init__(self, config_manager: ConfigManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config_manager = config_manager
        self._worker: QThread | None = None
        self._last_check: UpdateCheckResult | None = None

        self.setWindowTitle(f"Update {APP_NAME}")
        self.resize(620, 480)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)

        cfg = self.config_manager.config
        commit_suffix = f" ({cfg.installed_commit})" if cfg.installed_commit else ""
        title = QLabel(f"Updates — {APP_NAME} v{APP_VERSION}{commit_suffix}")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        # App Update Card
        app_card = SectionCard(
            "App Auto-Update",
            "Enter a GitHub repository (e.g. username/MediaToolkitGUI), a direct .zip URL, "
            "or pick a local update .zip. Your tools/ folder and settings are always preserved.",
        )
        form = QFormLayout()
        form.setSpacing(8)

        src_row = QHBoxLayout()
        self.source_edit = QLineEdit(cfg.update_source)
        self.source_edit.setPlaceholderText("owner/repo  or  https://.../MediaToolkitGUI_OneClick.zip")
        browse_zip_btn = QPushButton("Local .zip...")
        browse_zip_btn.clicked.connect(self._browse_local_zip)
        src_row.addWidget(self.source_edit, 1)
        src_row.addWidget(browse_zip_btn)

        self.branch_edit = QLineEdit(cfg.update_branch or "main")
        self.branch_edit.setMaximumWidth(180)

        form.addRow("Update Source:", src_row)
        form.addRow("GitHub Branch:", self.branch_edit)
        app_card.body_layout().addLayout(form)

        app_btns = QHBoxLayout()
        self.check_btn = QPushButton("Check for Updates")
        self.check_btn.clicked.connect(lambda: self._run_app_update(install_now=False))
        self.install_btn = QPushButton("Update App && Restart")
        self.install_btn.setObjectName("PrimaryButton")
        self.install_btn.clicked.connect(lambda: self._run_app_update(install_now=True))
        app_btns.addWidget(self.check_btn)
        app_btns.addWidget(self.install_btn)
        app_btns.addStretch()
        app_card.body_layout().addLayout(app_btns)
        layout.addWidget(app_card)

        # CLI Tools Update Card
        tools_card = SectionCard(
            "CLI Binaries (N_m3u8DL-RE, FFmpeg, mp4decrypt)",
            "Download the latest official releases directly into tools/.",
        )
        t_row = QHBoxLayout()
        self.update_tools_btn = QPushButton("Update All CLI Tools Now")
        self.update_tools_btn.setObjectName("SuccessButton")
        self.update_tools_btn.clicked.connect(self._run_cli_tools_update)
        t_row.addWidget(self.update_tools_btn)
        t_row.addStretch()
        tools_card.body_layout().addLayout(t_row)
        layout.addWidget(tools_card)

        # Log output
        self.log_box = QPlainTextEdit()
        self.log_box.setObjectName("LogConsole")
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("Update progress will appear here...")
        layout.addWidget(self.log_box, 1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        bottom.addWidget(self.close_btn)
        layout.addLayout(bottom)

    def _browse_local_zip(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self, "Select Update Package", "", "Update Packages (*.zip *.exe);;All Files (*.*)"
        )
        if selected:
            self.source_edit.setText(selected)

    def _save_source_config(self) -> None:
        cfg = self.config_manager.config
        cfg.update_source = self.source_edit.text().strip()
        cfg.update_branch = self.branch_edit.text().strip() or "main"
        self.config_manager.save()

    def _set_busy(self, busy: bool) -> None:
        self.check_btn.setEnabled(not busy)
        self.install_btn.setEnabled(not busy)
        self.update_tools_btn.setEnabled(not busy)
        self.source_edit.setEnabled(not busy)
        self.branch_edit.setEnabled(not busy)

    def _append_log(self, text: str) -> None:
        self.log_box.appendPlainText(text)
        sb = self.log_box.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _run_app_update(self, install_now: bool) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._save_source_config()
        src = self.source_edit.text().strip()
        if not src:
            QMessageBox.information(
                self,
                "Set Update Source",
                "Enter a GitHub repo (e.g. username/MediaToolkitGUI), a direct .zip URL, "
                "or click 'Local .zip...' to pick an update archive.",
            )
            return

        self.log_box.clear()
        self._set_busy(True)
        worker = _AppUpdateWorker(
            source=src,
            branch=self.branch_edit.text().strip() or "main",
            installed_commit=self.config_manager.config.installed_commit,
            install_now=install_now,
            parent=self,
        )
        worker.log_line.connect(self._append_log)
        worker.check_done.connect(self._on_check_done)
        worker.apply_done.connect(self._on_apply_done)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(lambda: self._set_busy(False))
        self._worker = worker
        worker.start()

    def _on_check_done(self, result: UpdateCheckResult) -> None:
        self._last_check = result
        if result.update_available:
            self._append_log(f"Update available: {result.latest_label} — {result.summary}")
        else:
            self._append_log(f"Up to date! ({result.latest_label} — {result.summary})")

    def _on_apply_done(self, outcome: dict[str, str], release_id: str) -> None:
        self.config_manager.config.installed_commit = release_id
        self.config_manager.save()
        self._append_log("Update installed successfully!")

        reply = QMessageBox.question(
            self,
            "Update Installed",
            f"{APP_NAME} has been updated. Restart now to use the new version?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._restart_application(outcome)

    def _restart_application(self, outcome: dict[str, str]) -> None:
        import os

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("_MEI", "_PYI_")) and k not in ("PYTHONHOME", "PYTHONPATH")
        }
        # Also remove the old PyInstaller _MEI temp dir from PATH so Windows never resolves old DLLs
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass and "PATH" in clean_env:
            clean_env["PATH"] = os.pathsep.join(
                p for p in clean_env["PATH"].split(os.pathsep) if os.path.normcase(p) != os.path.normcase(meipass)
            )

        mode = outcome.get("mode", "source")
        if mode == "frozen_win" and outcome.get("script"):
            flags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            subprocess.Popen(
                ["cmd.exe", "/c", outcome["script"]],
                env=clean_env,
                close_fds=True,
                creationflags=flags,
            )
        elif mode == "frozen_unix":
            subprocess.Popen([sys.executable, *sys.argv[1:]], env=clean_env, close_fds=True)
        else:
            main_script = str(Path(__file__).resolve().parents[2] / "main.py")
            QProcess.startDetached(sys.executable, [main_script])

        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _on_failed(self, error_msg: str) -> None:
        self._append_log(f"[ERROR] {error_msg}")
        QMessageBox.warning(self, "Update Failed", error_msg)

    def _run_cli_tools_update(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self.log_box.clear()
        self._append_log("Updating N_m3u8DL-RE, FFmpeg, FFprobe, and mp4decrypt...")
        self._set_busy(True)
        worker = _CliToolsUpdateWorker(self)
        worker.log_line.connect(self._append_log)
        worker.finished_all.connect(self._on_cli_tools_finished)
        worker.finished.connect(lambda: self._set_busy(False))
        self._worker = worker
        worker.start()

    def _on_cli_tools_finished(self, results: dict[str, str]) -> None:
        self.tools_updated.emit()
        failed = {k: v for k, v in results.items() if v != "OK"}
        if failed:
            self._append_log("Some CLI tools failed to update.")
        else:
            self._append_log("All CLI tools updated to the latest releases!")
