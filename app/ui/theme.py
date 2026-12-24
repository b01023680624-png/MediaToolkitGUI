"""Polished modern Dark and Light QSS themes with crisp embedded SVG control icons."""

from __future__ import annotations

import tempfile
from pathlib import Path

_CHECK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 14 14">'
    '<path d="M2.5 7.3L5.6 10.4L11.5 3.6" fill="none" stroke="#ffffff" stroke-width="2.2" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

_CHEVRON_DARK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
    '<path d="M2.5 4.2L6 7.8L9.5 4.2" fill="none" stroke="#9ca3af" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

_CHEVRON_LIGHT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
    '<path d="M2.5 4.2L6 7.8L9.5 4.2" fill="none" stroke="#4b5563" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def _ensure_ui_icons() -> dict[str, str]:
    """Write tiny SVG icons to temp dir so QSS checkboxes and dropdowns render crisply on all OSes."""
    icon_dir = Path(tempfile.gettempdir()) / "mediatoolkit_ui_icons_v1"
    icon_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "check": (icon_dir / "check.svg", _CHECK_SVG),
        "chevron_dark": (icon_dir / "chevron_dark.svg", _CHEVRON_DARK_SVG),
        "chevron_light": (icon_dir / "chevron_light.svg", _CHEVRON_LIGHT_SVG),
    }
    paths: dict[str, str] = {}
    for key, (path, svg) in files.items():
        if not path.is_file():
            path.write_text(svg, encoding="utf-8")
        # Qt QSS url() requires forward slashes even on Windows
        paths[key] = path.as_posix()
    return paths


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

QFrame#StreamColumn {
    background-color: %(sub_surface)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
}

QFrame#ActivityBar {
    background-color: %(surface)s;
    border-top: 1px solid %(border)s;
}

QFrame#AlertBanner {
    background-color: %(alert_bg)s;
    border: 1px solid %(alert_border)s;
    border-radius: 10px;
}

QFrame#InfoBanner, QFrame#StreamSummaryBar, QFrame#Card QFrame#StreamSummaryBar {
    background-color: %(info_bg)s;
    border: 1px solid %(info_border)s;
    border-radius: 10px;
}

QFrame#StreamDetailBar, QFrame#Card QFrame#StreamDetailBar {
    background-color: %(sub_surface)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
}

QLabel#AppTitle {
    color: %(heading)s;
    font-size: 16px;
    font-weight: 800;
    letter-spacing: 0.2px;
}

QLabel#PageTitle {
    color: %(heading)s;
    font-size: 22px;
    font-weight: 800;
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

QLabel#StreamDetailText {
    color: %(text)s;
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

QPushButton#LinkButton, QFrame#Card QPushButton#LinkButton {
    background-color: transparent;
    color: %(accent_text)s;
    border: none;
    padding: 2px 6px;
    font-size: 12px;
    font-weight: 600;
}

QPushButton#LinkButton:hover, QFrame#Card QPushButton#LinkButton:hover {
    background-color: %(accent_soft)s;
    border-radius: 5px;
}

QPushButton#ToggleDrawer {
    background-color: %(surface)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
    padding: 11px 16px;
    text-align: left;
    font-weight: 600;
}

QPushButton#ToggleDrawer:hover {
    background-color: %(btn_hover)s;
}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox,
QFrame#Card QLineEdit, QFrame#Card QPlainTextEdit, QFrame#Card QComboBox,
QFrame#Card QSpinBox {
    background-color: %(input_bg)s;
    color: %(text)s;
    border: 1px solid %(input_border)s;
    border-radius: 8px;
    padding: 8px 12px;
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
    width: 28px;
}

QComboBox::down-arrow {
    image: url("%(chevron_icon)s");
    width: 12px;
    height: 12px;
}

QComboBox QAbstractItemView {
    background-color: %(surface)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    border-radius: 6px;
    padding: 4px;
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
    padding: 8px 10px;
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
    padding: 9px 20px;
    font-size: 13px;
    font-weight: 700;
}

QPushButton#PrimaryButton:hover, QFrame#Card QPushButton#PrimaryButton:hover {
    background-color: %(accent_hover)s;
}

QPushButton#SuccessButton, QFrame#Card QPushButton#SuccessButton {
    background-color: #059669;
    color: #ffffff;
    border: 1px solid #059669;
    padding: 8px 16px;
    font-weight: 700;
}

QPushButton#SuccessButton:hover, QFrame#Card QPushButton#SuccessButton:hover {
    background-color: #047857;
}

QPushButton#WarningButton, QFrame#Card QPushButton#WarningButton {
    background-color: #d97706;
    color: #ffffff;
    border: 1px solid #d97706;
    padding: 8px 16px;
    font-weight: 700;
}

QPushButton#WarningButton:hover, QFrame#Card QPushButton#WarningButton:hover {
    background-color: #b45309;
}

QPushButton#DangerButton, QFrame#Card QPushButton#DangerButton {
    background-color: #dc2626;
    color: #ffffff;
    border: 1px solid #dc2626;
    font-weight: 700;
}

QPushButton#DangerButton:hover, QFrame#Card QPushButton#DangerButton:hover {
    background-color: #b91c1c;
}

QCheckBox, QRadioButton {
    spacing: 8px;
    color: %(text)s;
}

QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1.5px solid %(input_border)s;
    background-color: %(input_bg)s;
}

QCheckBox::indicator:hover {
    border-color: %(accent)s;
}

QCheckBox::indicator:checked {
    background-color: %(accent)s;
    border-color: %(accent)s;
    image: url("%(check_icon)s");
}

QRadioButton::indicator {
    width: 17px;
    height: 17px;
    border-radius: 9px;
    border: 1.5px solid %(input_border)s;
    background-color: %(input_bg)s;
}

QRadioButton::indicator:checked {
    border: 5px solid %(accent)s;
    background-color: #ffffff;
}

QListWidget, QFrame#Card QListWidget {
    background-color: %(input_bg)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}

QListWidget#StreamList, QFrame#Card QListWidget#StreamList {
    background-color: %(input_bg)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    padding: 4px;
}

QListWidget#StreamList::item {
    padding: 8px 10px;
    margin: 2px 0px;
    border-radius: 6px;
    color: %(text)s;
}

QListWidget#StreamList::item:hover {
    background-color: %(btn_hover)s;
}

QListWidget#StreamList::item:selected {
    background-color: %(accent_soft)s;
    color: %(heading)s;
}

QListWidget#StreamList::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid %(input_border)s;
    background-color: %(surface)s;
}

QListWidget#StreamList::indicator:checked {
    background-color: %(accent)s;
    border-color: %(accent)s;
    image: url("%(check_icon)s");
}

QTabWidget::pane, QFrame#Card QTabWidget::pane {
    border: 1px solid %(border)s;
    border-radius: 10px;
    background-color: %(sub_surface)s;
    top: -1px;
}

QTabBar::tab, QFrame#Card QTabBar::tab {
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

QTabBar::tab:selected, QFrame#Card QTabBar::tab:selected {
    background-color: %(sub_surface)s;
    color: %(heading)s;
    border: 1px solid %(border)s;
    border-bottom: 2px solid %(accent)s;
}

QTabBar::tab:hover:!selected, QFrame#Card QTabBar::tab:hover:!selected {
    background-color: %(btn_hover)s;
    color: %(text)s;
}

QTableWidget {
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
    border-radius: 8px;
    text-align: center;
    color: %(heading)s;
    font-size: 12px;
    font-weight: 700;
    min-height: 22px;
}

QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563eb, stop:1 #06b6d4);
    border-radius: 7px;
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
    "bg": "#0e1015",
    "surface": "#161a22",
    "sub_surface": "#12151c",
    "border": "#252b38",
    "input_bg": "#0b0d12",
    "input_border": "#31394a",
    "text": "#e5e7eb",
    "heading": "#f9fafb",
    "muted": "#9ca3af",
    "btn_bg": "#202531",
    "btn_hover": "#2a3140",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "accent_soft": "#1b2c4e",
    "accent_text": "#60a5fa",
    "code_bg": "#090b0f",
    "code_fg": "#d1d5db",
    "alert_bg": "#2b1416",
    "alert_border": "#7f1d1d",
    "alert_fg": "#fca5a5",
    "info_bg": "#11223a",
    "info_border": "#1d4ed8",
    "info_fg": "#93c5fd",
}

LIGHT_PALETTE = {
    "bg": "#f3f5f9",
    "surface": "#ffffff",
    "sub_surface": "#f8fafc",
    "border": "#e2e8f0",
    "input_bg": "#f8fafc",
    "input_border": "#cbd5e1",
    "text": "#1f2937",
    "heading": "#0f172a",
    "muted": "#64748b",
    "btn_bg": "#f1f5f9",
    "btn_hover": "#e2e8f0",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "accent_soft": "#dbeafe",
    "accent_text": "#1d4ed8",
    "code_bg": "#0f172a",
    "code_fg": "#e2e8f0",
    "alert_bg": "#fef2f2",
    "alert_border": "#fecaca",
    "alert_fg": "#b91c1c",
    "info_bg": "#eff6ff",
    "info_border": "#bfdbfe",
    "info_fg": "#1d4ed8",
}


def get_stylesheet(theme: str = "dark") -> str:
    icons = _ensure_ui_icons()
    palette = dict(LIGHT_PALETTE if theme == "light" else DARK_PALETTE)
    palette["check_icon"] = icons["check"]
    palette["chevron_icon"] = icons["chevron_light"] if theme == "light" else icons["chevron_dark"]
    return _TEMPLATE % palette


DARK_STYLESHEET = get_stylesheet("dark")
LIGHT_STYLESHEET = get_stylesheet("light")
