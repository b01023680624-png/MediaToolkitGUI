"""Reusable PySide6 UI widgets for MediaToolkit GUI."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


def open_folder_in_os(path: str) -> None:
    """Open a directory (or file's parent directory) in the native file manager."""
    if not path:
        return
    p = Path(path)
    target = p if p.is_dir() else p.parent
    if target.exists():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))


class DropLineEdit(QLineEdit):
    """QLineEdit that accepts local file/folder drag-and-drop."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            local_path = urls[0].toLocalFile()
            if local_path:
                self.setText(local_path)
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class PathPicker(QWidget):
    """Combined drag-and-drop path input with Browse and optional Paste/Open buttons."""

    path_changed = Signal(str)

    def __init__(
        self,
        mode: str = "open_file",  # "open_file", "save_file", "directory"
        placeholder: str = "",
        file_filter: str = "All Files (*.*)",
        show_paste: bool = False,
        show_open_folder: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.mode = mode
        self.file_filter = file_filter

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.edit = DropLineEdit(self)
        self.edit.setPlaceholderText(placeholder)
        self.edit.textChanged.connect(self.path_changed.emit)
        layout.addWidget(self.edit, 1)

        if show_paste:
            self.paste_btn = QPushButton("Paste", self)
            self.paste_btn.setMinimumWidth(76)
            self.paste_btn.clicked.connect(self._paste)
            layout.addWidget(self.paste_btn)

        self.browse_btn = QPushButton("Browse...", self)
        self.browse_btn.setMinimumWidth(96)
        self.browse_btn.clicked.connect(self._browse)
        layout.addWidget(self.browse_btn)

        if show_open_folder:
            self.open_btn = QPushButton("Open", self)
            self.open_btn.setMinimumWidth(76)
            self.open_btn.clicked.connect(lambda: open_folder_in_os(self.text()))
            layout.addWidget(self.open_btn)

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, value: str) -> None:
        self.edit.setText(value)

    def _paste(self) -> None:
        clip = QApplication.clipboard().text().strip()
        if clip:
            self.edit.setText(clip)

    def _browse(self) -> None:
        current = self.text()
        start_dir = ""
        if current:
            p = Path(current)
            start_dir = str(p if p.is_dir() else p.parent)

        selected = ""
        if self.mode == "directory":
            selected = QFileDialog.getExistingDirectory(self, "Select Folder", start_dir)
        elif self.mode == "save_file":
            selected, _ = QFileDialog.getSaveFileName(
                self, "Select Output File", current or start_dir, self.file_filter
            )
        else:
            selected, _ = QFileDialog.getOpenFileName(
                self, "Select File", start_dir, self.file_filter
            )

        if selected:
            self.edit.setText(selected)


class SectionCard(QFrame):
    """Styled card container with an optional header title and subtitle."""

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(18, 16, 18, 16)
        self.main_layout.setSpacing(12)

        if title:
            header_box = QVBoxLayout()
            header_box.setSpacing(2)
            title_lbl = QLabel(title, self)
            title_lbl.setObjectName("SectionTitle")
            header_box.addWidget(title_lbl)
            if subtitle:
                sub_lbl = QLabel(subtitle, self)
                sub_lbl.setObjectName("MutedLabel")
                sub_lbl.setWordWrap(True)
                header_box.addWidget(sub_lbl)
            self.main_layout.addLayout(header_box)

    def body_layout(self) -> QVBoxLayout:
        return self.main_layout


class CollapsibleSection(QWidget):
    """Expandable drawer to keep simple screens clean while exposing advanced options on demand."""

    def __init__(
        self,
        title: str,
        expanded: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._base_title = title
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        self.toggle_btn = QPushButton(self)
        self.toggle_btn.setObjectName("ToggleDrawer")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setChecked(expanded)
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.toggled.connect(self._on_toggled)
        root.addWidget(self.toggle_btn)

        self.content = QWidget(self)
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(12)
        root.addWidget(self.content)

        self._on_toggled(expanded)

    def _on_toggled(self, checked: bool) -> None:
        arrow = "▼" if checked else "▶"
        self.toggle_btn.setText(f"{arrow}  {self._base_title}")
        self.content.setVisible(checked)

    def set_expanded(self, expanded: bool) -> None:
        self.toggle_btn.setChecked(expanded)


class CommandPreviewBox(SectionCard):
    """Live CLI command preview & optional two-way editor box with Copy and Apply buttons."""

    apply_requested = Signal(str)

    def __init__(
        self,
        title: str = "Command Preview",
        editable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent=parent)
        self._editable = editable
        top_row = QHBoxLayout()
        lbl = QLabel(title, self)
        lbl.setObjectName("SectionTitle")
        top_row.addWidget(lbl)
        top_row.addStretch()

        if editable:
            self.apply_btn = QPushButton("Sync Command -> Options", self)
            self.apply_btn.setObjectName("SuccessButton")
            self.apply_btn.clicked.connect(
                lambda: self.apply_requested.emit(self.preview.toPlainText())
            )
            top_row.addWidget(self.apply_btn)

        self.copy_btn = QPushButton("Copy Command", self)
        self.copy_btn.setMinimumWidth(142)
        self.copy_btn.clicked.connect(self._copy)
        top_row.addWidget(self.copy_btn)
        self.main_layout.addLayout(top_row)

        self.preview = QPlainTextEdit(self)
        self.preview.setObjectName("CodeBox")
        self.preview.setReadOnly(not editable)
        self.preview.setMaximumHeight(96 if editable else 82)
        self.preview.setPlaceholderText(
            "Paste or edit a command here and click 'Sync Command -> Options', or edit options above..."
            if editable
            else "Fill in required fields above to preview the command..."
        )
        self.main_layout.addWidget(self.preview)

    def set_command(self, text: str) -> None:
        if self._editable and self.preview.hasFocus():
            return
        self.preview.setPlainText(text)

    def set_error(self, message: str) -> None:
        if self._editable and self.preview.hasFocus():
            return
        self.preview.setPlainText(f"# {message}")

    def _copy(self) -> None:
        text = self.preview.toPlainText().strip()
        if text:
            from app.core.browser_bridge import mark_internal_clipboard_text

            mark_internal_clipboard_text(text)
            QApplication.clipboard().setText(text)
            self.copy_btn.setText("Copied!")
            QTimer.singleShot(1400, lambda: self.copy_btn.setText("Copy Command"))


class StatusPill(QLabel):
    """Compact colored status badge."""

    STYLES = {
        "ok": ("#064e3b", "#6ee7b7", "#059669"),
        "warn": ("#451a03", "#fcd34d", "#d97706"),
        "error": ("#450a0a", "#fca5a5", "#dc2626"),
        "info": ("#1e3a8a", "#93c5fd", "#2563eb"),
        "muted": ("#222630", "#9ca3af", "#374151"),
    }

    def __init__(self, text: str = "", variant: str = "muted", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_status(text, variant)

    def set_status(self, text: str, variant: str = "muted") -> None:
        bg, fg, border = self.STYLES.get(variant, self.STYLES["muted"])
        self.setText(text)
        self.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border};"
            "border-radius: 10px; padding: 3px 10px; font-size: 11px; font-weight: 700;"
        )


def make_scroll_page(content_widget: QWidget) -> QScrollArea:
    """Wrap a tab's main content widget inside a frameless smooth scroll area."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(content_widget)
    return scroll
