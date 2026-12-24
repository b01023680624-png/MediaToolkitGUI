"""Clean modern Dark and Light QSS themes for MediaToolkit GUI."""

from __future__ import annotations

_TEMPLATE = """
QMainWindow, QWidget {
    background-color: %(bg)s;
    color: %(text)s;
    font-family: "Segoe UI", "Inter", "SF Pro Text", "Ubuntu", sans-serif;
    font-size: 13px;
}

QLabel, QCheckBox, QRadioButton {
    background-color: transparent;
}

QFrame#TopBar {
    background-color: %(surface)s;
    border-bottom: 1px solid %(border)s;
}

QFrame#Card {
    background-color: %(surface)s;
    border: 1px solid %(border)s;
    border-radius: 12px;
}

QFrame#Card QWidget {
    background-color: transparent;
}

QFrame#ActivityBar {
    background-color: %(surface)s;
    border-top: 1px solid %(border)s;
}

QFrame#AlertBanner {
    background-color: %(alert_bg)s;
    border: 1px solid %(alert_border)s;
    border-radius: 8px;
}

QFrame#InfoBanner {
    background-color: %(info_bg)s;
    border: 1px solid %(info_border)s;
    border-radius: 8px;
}

QLabel#AppTitle {
    color: %(heading)s;
    font-size: 16px;
    font-weight: 700;
}

QLabel#PageTitle {
    color: %(heading)s;
    font-size: 21px;
    font-weight: 700;
}

QLabel#PageSubtitle {
    color: %(muted)s;
    font-size: 13px;
}

QLabel#SectionTitle {
    color: %(heading)s;
    font-size: 13px;
    font-weight: 700;
}

QLabel#MutedLabel {
    color: %(muted)s;
    font-size: 12px;
}

QLabel#AlertText {
    color: %(alert_fg)s;
    font-size: 12px;
    font-weight: 600;
}

QLabel#InfoText {
    color: %(info_fg)s;
    font-size: 12px;
    font-weight: 600;
}

QPushButton#NavTab {
    background-color: transparent;
    color: %(muted)s;
    border: none;
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 13px;
    font-weight: 600;
}

QPushButton#NavTab:hover {
    background-color: %(btn_hover)s;
    color: %(heading)s;
}

QPushButton#NavTab:checked {
    background-color: %(accent_soft)s;
    color: %(accent_text)s;
}

QPushButton#ToggleDrawer {
    background-color: %(surface)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
    padding: 10px 14px;
    text-align: left;
    font-weight: 600;
}

QPushButton#ToggleDrawer:hover {
    background-color: %(btn_hover)s;
}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox,
QFrame#Card QLineEdit, QFrame#Card QPlainTextEdit, QFrame#Card QComboBox,
QFrame#Card QSpinBox, QFrame#Card QListWidget {
    background-color: %(input_bg)s;
    color: %(text)s;
    border: 1px solid %(input_border)s;
    border-radius: 8px;
    padding: 7px 11px;
    min-height: 20px;
    selection-background-color: %(accent)s;
    selection-color: #ffffff;
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1.5px solid %(accent)s;
}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    background-color: %(bg)s;
    color: %(muted)s;
}

QComboBox::drop-down {
    border: none;
    width: 26px;
}

QComboBox QAbstractItemView {
    background-color: %(surface)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    selection-background-color: %(accent)s;
    selection-color: #ffffff;
}

QPlainTextEdit#CodeBox, QPlainTextEdit#LogConsole {
    font-family: "Cascadia Code", "JetBrains Mono", "Consolas", "DejaVu Sans Mono", monospace;
    font-size: 12px;
    background-color: %(code_bg)s;
    color: %(code_fg)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    padding: 8px;
}

QPushButton, QFrame#Card QPushButton {
    background-color: %(btn_bg)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    padding: 8px 15px;
    font-weight: 600;
}

QPushButton:hover, QFrame#Card QPushButton:hover {
    background-color: %(btn_hover)s;
    border-color: %(input_border)s;
}

QPushButton:disabled, QFrame#Card QPushButton:disabled {
    background-color: %(bg)s;
    color: %(muted)s;
    border-color: %(border)s;
}

QPushButton#PrimaryButton, QFrame#Card QPushButton#PrimaryButton {
    background-color: %(accent)s;
    color: #ffffff;
    border: 1px solid %(accent)s;
    padding: 10px 22px;
    font-size: 14px;
    font-weight: 700;
}

QPushButton#PrimaryButton:hover, QFrame#Card QPushButton#PrimaryButton:hover {
    background-color: %(accent_hover)s;
}

QPushButton#SuccessButton, QFrame#Card QPushButton#SuccessButton {
    background-color: #059669;
    color: #ffffff;
    border: 1px solid #059669;
    padding: 8px 18px;
}

QPushButton#SuccessButton:hover, QFrame#Card QPushButton#SuccessButton:hover {
    background-color: #047857;
}

QPushButton#DangerButton, QFrame#Card QPushButton#DangerButton {
    background-color: #dc2626;
    color: #ffffff;
    border: 1px solid #dc2626;
}

QPushButton#DangerButton:hover, QFrame#Card QPushButton#DangerButton:hover {
    background-color: #b91c1c;
}

QCheckBox, QRadioButton {
    spacing: 8px;
    color: %(text)s;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1.5px solid %(input_border)s;
    background-color: %(input_bg)s;
}

QCheckBox::indicator:checked {
    background-color: %(accent)s;
    border-color: %(accent)s;
}

QTabWidget::pane {
    border: 1px solid %(border)s;
    border-radius: 10px;
    background-color: %(surface)s;
    top: -1px;
}

QTabBar::tab {
    background-color: transparent;
    color: %(muted)s;
    border: 1px solid transparent;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 9px 16px;
    margin-right: 4px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: %(surface)s;
    color: %(heading)s;
    border: 1px solid %(border)s;
    border-bottom: 2px solid %(accent)s;
}

QTabBar::tab:hover:!selected {
    color: %(text)s;
}

QTableWidget, QListWidget {
    background-color: %(input_bg)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
    gridline-color: %(border)s;
    alternate-background-color: %(surface)s;
}

QHeaderView::section {
    background-color: %(surface)s;
    color: %(muted)s;
    border: none;
    border-bottom: 1px solid %(border)s;
    padding: 9px 10px;
    font-weight: 700;
    font-size: 12px;
}

QProgressBar {
    background-color: %(input_bg)s;
    border: 1px solid %(border)s;
    border-radius: 6px;
    text-align: center;
    color: %(heading)s;
    font-size: 11px;
    font-weight: 700;
    min-height: 20px;
}

QProgressBar::chunk {
    background-color: %(accent)s;
    border-radius: 5px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    background-color: transparent;
    width: 10px;
}

QScrollBar::handle:vertical {
    background-color: %(border)s;
    border-radius: 5px;
    min-height: 28px;
}

QScrollBar::handle:vertical:hover {
    background-color: %(input_border)s;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar:horizontal {
    background-color: transparent;
    height: 10px;
}

QScrollBar::handle:horizontal {
    background-color: %(border)s;
    border-radius: 5px;
    min-width: 28px;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QSplitter::handle {
    background-color: %(border)s;
    height: 4px;
}
"""

DARK_PALETTE = {
    "bg": "#111317",
    "surface": "#181b21",
    "border": "#262b35",
    "input_bg": "#0e1014",
    "input_border": "#323948",
    "text": "#e5e7eb",
    "heading": "#f9fafb",
    "muted": "#9ca3af",
    "btn_bg": "#222630",
    "btn_hover": "#2c313f",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "accent_soft": "#1e2e50",
    "accent_text": "#60a5fa",
    "code_bg": "#0b0d11",
    "code_fg": "#d1d5db",
    "alert_bg": "#2b1416",
    "alert_border": "#7f1d1d",
    "alert_fg": "#fca5a5",
    "info_bg": "#13233b",
    "info_border": "#1d4ed8",
    "info_fg": "#93c5fd",
}

LIGHT_PALETTE = {
    "bg": "#f4f6f9",
    "surface": "#ffffff",
    "border": "#e2e6ee",
    "input_bg": "#f9fafb",
    "input_border": "#cbd2df",
    "text": "#1f2937",
    "heading": "#111827",
    "muted": "#6b7280",
    "btn_bg": "#f3f4f6",
    "btn_hover": "#e5e7eb",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "accent_soft": "#dbeafe",
    "accent_text": "#1d4ed8",
    "code_bg": "#111827",
    "code_fg": "#e5e7eb",
    "alert_bg": "#fef2f2",
    "alert_border": "#fecaca",
    "alert_fg": "#b91c1c",
    "info_bg": "#eff6ff",
    "info_border": "#bfdbfe",
    "info_fg": "#1d4ed8",
}

DARK_STYLESHEET = _TEMPLATE % DARK_PALETTE
LIGHT_STYLESHEET = _TEMPLATE % LIGHT_PALETTE


def get_stylesheet(theme: str = "dark") -> str:
    return LIGHT_STYLESHEET if theme == "light" else DARK_STYLESHEET
