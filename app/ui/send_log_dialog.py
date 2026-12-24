"""One-click Send Log dialog with auto-redaction, instant paste link upload, chat copy, and GitHub issue support."""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.log_sharing import (
    build_github_issue_url,
    build_shareable_log,
    upload_log_paste,
)
from app.core.queue_manager import MediaJob


class _UploadLogWorker(QThread):
    succeeded = Signal(str, str)  # (url, provider)
    failed = Signal(str)

    def __init__(self, content: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._content = content

    def run(self) -> None:
        try:
            url, provider = upload_log_paste(self._content)
            self.succeeded.emit(url, provider)
        except Exception as exc:
            self.failed.emit(str(exc))


class SendLogDialog(QDialog):
    """Modal dialog for sending/sharing a job's diagnostic log without exporting a .txt file."""

    def __init__(
        self,
        job: MediaJob,
        github_repo: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.job = job
        self.github_repo = github_repo
        self._worker: _UploadLogWorker | None = None
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(self._reset_copy_btn)

        self.setWindowTitle(f"Send Log — {job.title}")
        self.resize(700, 520)
        self._build_ui()
        self._refresh_preview()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        title = QLabel("Send Diagnostic Log")
        title.setObjectName("PageTitle")
        sub = QLabel(
            "Upload for an instant share link, copy a compact summary straight to chat, or open a pre-filled GitHub issue — no .txt file needed."
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(sub)

        # Privacy & compact controls
        opts_row = QHBoxLayout()
        opts_row.setSpacing(16)
        self.redact_chk = QCheckBox("Auto-redact decryption keys, cookies, auth headers && URL tokens (Recommended)")
        self.redact_chk.setChecked(True)
        self.redact_chk.toggled.connect(self._refresh_preview)

        self.compact_chk = QCheckBox("Compact mode (hide repetitive progress ticks)")
        self.compact_chk.setChecked(True)
        self.compact_chk.toggled.connect(self._refresh_preview)

        opts_row.addWidget(self.redact_chk, 1)
        opts_row.addWidget(self.compact_chk)
        root.addLayout(opts_row)

        # Preview box
        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setObjectName("LogConsole")
        self.preview_edit.setReadOnly(True)
        root.addWidget(self.preview_edit, 1)

        # Upload result banner (hidden until upload succeeds or fails)
        self.result_frame = QFrame()
        self.result_frame.setObjectName("InfoBanner")
        rf_l = QHBoxLayout(self.result_frame)
        rf_l.setContentsMargins(12, 8, 12, 8)
        rf_l.setSpacing(8)
        self.result_lbl = QLabel("")
        self.result_lbl.setObjectName("InfoText")
        self.result_url_edit = QLineEdit()
        self.result_url_edit.setReadOnly(True)
        self.result_url_edit.setVisible(False)
        self.copy_link_btn = QPushButton("Copy Link")
        self.copy_link_btn.setVisible(False)
        self.copy_link_btn.clicked.connect(self._copy_uploaded_url)
        rf_l.addWidget(self.result_lbl)
        rf_l.addWidget(self.result_url_edit, 1)
        rf_l.addWidget(self.copy_link_btn)
        self.result_frame.setVisible(False)
        root.addWidget(self.result_frame)

        # Action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.upload_btn = QPushButton("Upload && Copy Link")
        self.upload_btn.setObjectName("PrimaryButton")
        self.upload_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.upload_btn.clicked.connect(self._upload_log)

        self.copy_chat_btn = QPushButton("Copy Summary for Chat")
        self.copy_chat_btn.setObjectName("SuccessButton")
        self.copy_chat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_chat_btn.clicked.connect(self._copy_for_chat)

        self.github_btn = QPushButton("Send via GitHub Issue")
        self.github_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.github_btn.clicked.connect(self._open_github_issue)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)

        btn_row.addWidget(self.upload_btn)
        btn_row.addWidget(self.copy_chat_btn)
        btn_row.addWidget(self.github_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

    def current_log_text(self) -> str:
        return build_shareable_log(
            self.job,
            compact=self.compact_chk.isChecked(),
            redact=self.redact_chk.isChecked(),
        )

    def _refresh_preview(self) -> None:
        self.preview_edit.setPlainText(self.current_log_text())

    def _upload_log(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        content = self.preview_edit.toPlainText().strip()
        if not content:
            return
        self.upload_btn.setEnabled(False)
        self.upload_btn.setText("Uploading...")
        self.result_frame.setObjectName("InfoBanner")
        self.result_frame.style().unpolish(self.result_frame)
        self.result_frame.style().polish(self.result_frame)
        self.result_lbl.setObjectName("InfoText")
        self.result_lbl.setText("Uploading log securely...")
        self.result_url_edit.setVisible(False)
        self.copy_link_btn.setVisible(False)
        self.result_frame.setVisible(True)

        self._worker = _UploadLogWorker(content, self)
        self._worker.succeeded.connect(self._on_upload_ok)
        self._worker.failed.connect(self._on_upload_err)
        self._worker.start()

    def _on_upload_ok(self, url: str, provider: str) -> None:
        self.upload_btn.setEnabled(True)
        self.upload_btn.setText("Upload && Copy Link")
        QApplication.clipboard().setText(url)
        self.result_lbl.setText(f"Uploaded to {provider} & copied link:")
        self.result_url_edit.setText(url)
        self.result_url_edit.setVisible(True)
        self.copy_link_btn.setVisible(True)
        self.result_frame.setVisible(True)

    def _on_upload_err(self, err: str) -> None:
        self.upload_btn.setEnabled(True)
        self.upload_btn.setText("Upload && Copy Link")
        self.result_frame.setObjectName("AlertBanner")
        self.result_frame.style().unpolish(self.result_frame)
        self.result_frame.style().polish(self.result_frame)
        self.result_lbl.setObjectName("AlertText")
        self.result_lbl.setText(
            f"Upload failed ({err}). Use 'Copy Summary for Chat' to paste directly!"
        )
        self.result_url_edit.setVisible(False)
        self.copy_link_btn.setVisible(False)
        self.result_frame.setVisible(True)

    def _copy_uploaded_url(self) -> None:
        url = self.result_url_edit.text().strip()
        if url:
            QApplication.clipboard().setText(url)
            self.copy_link_btn.setText("Copied ✓")

    def _copy_for_chat(self) -> None:
        text = self.preview_edit.toPlainText().strip()
        if not text:
            return
        QApplication.clipboard().setText(f"```text\n{text}\n```")
        self.copy_chat_btn.setText("Copied for Chat ✓")
        self._copy_timer.start(1800)

    def _reset_copy_btn(self) -> None:
        self.copy_chat_btn.setText("Copy Summary for Chat")

    def _open_github_issue(self) -> None:
        text = self.preview_edit.toPlainText().strip()
        issue_title = f"Log: {self.job.title} [{self.job.status.value}]"
        url = build_github_issue_url(self.github_repo, issue_title, text)
        QDesktopServices.openUrl(QUrl(url))
