"""Palette, window caption, and the factory colours."""

from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget


@dataclass(frozen=True)
class Theme:
    id: str
    label: str
    background: str


THEMES = (
    Theme("dark", "Dark", "#313131"),
    Theme("medium-dark", "Medium dark", "#525252"),
    Theme("medium-light", "Medium light", "#B1B1B1"),
    Theme("light", "Light", "#E7E7E7"),
)
FACTORY_THEME = "dark"
# The gray the paper view already paints behind the sheet.
FACTORY_BACKDROP = "#52565c"
_THEME_IDS = {theme.id: theme for theme in THEMES}


def _shift_value(color: QColor, delta: int) -> QColor:
    value = max(0, min(255, color.value() + delta))
    return QColor.fromHsv(0, 0, value)


# Fields and rulers sit just behind the panels. A small step keeps the native
# frame visible; a deep one swallows the border.
_RECESS = 8


def theme_palette(theme_id: str) -> QPalette:
    """Window is the theme colour. Recessed surfaces are a step darker."""
    theme = _THEME_IDS.get(theme_id, _THEME_IDS[FACTORY_THEME])
    window = QColor(theme.background)
    dark = window.value() < 140
    text = QColor("#f2f2f2") if dark else QColor("#1c1c1c")
    muted = QColor("#a8a8a8") if dark else QColor("#4e4e4e")
    direction = 1 if dark else -1
    button = _shift_value(window, 12 * direction)
    base = _shift_value(window, -_RECESS)
    alternate = _shift_value(window, -4)
    shadow = _shift_value(window, -48)
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: window,
        QPalette.ColorRole.WindowText: text,
        QPalette.ColorRole.Base: base,
        QPalette.ColorRole.AlternateBase: alternate,
        QPalette.ColorRole.Text: text,
        QPalette.ColorRole.Button: button,
        QPalette.ColorRole.ButtonText: text,
        QPalette.ColorRole.ToolTipBase: window,
        QPalette.ColorRole.ToolTipText: text,
        QPalette.ColorRole.PlaceholderText: muted,
        QPalette.ColorRole.Mid: muted,
        QPalette.ColorRole.Shadow: shadow,
        QPalette.ColorRole.Highlight: QColor(30, 120, 220),
        QPalette.ColorRole.HighlightedText: QColor("#ffffff"),
        QPalette.ColorRole.Link: QColor(30, 120, 220),
    }
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        for role, color in roles.items():
            palette.setColor(group, role, color)
    for role, color in roles.items():
        palette.setColor(QPalette.ColorGroup.Disabled, role, color)

    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, muted)

    return palette


def apply_theme(app: QApplication, theme_id: str) -> None:
    # The Windows style ignores most palette roles. Fusion paints the colours we set.
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")

    palette = theme_palette(theme_id)
    _remember_caption(palette)
    app.setPalette(palette)
    # A stylesheet that names palette() copies those colours onto the widget once.
    # Without this, the file list and the recent names keep the first theme.
    _refresh_palette_styles(app)
    _install_caption_filter(app)
    dark = palette.color(QPalette.ColorRole.Window).value() < 140
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)

    for widget in app.topLevelWidgets():
        _paint_title_bar(widget)
        # Qt applies the system caption after setColorScheme returns. Paint again once that settles.
        if widget.isVisible():
            QTimer.singleShot(0, widget, lambda widget=widget: _paint_title_bar(widget))


def _remember_caption(palette: QPalette) -> None:
    global _caption_fill, _caption_text
    _caption_fill = palette.color(QPalette.ColorRole.Window)
    _caption_text = palette.color(QPalette.ColorRole.WindowText)


def _refresh_palette_styles(app: QApplication) -> None:
    for widget in list(app.allWidgets()):
        sheet = widget.styleSheet()
        if "palette(" not in sheet:
            continue

        widget.setAttribute(Qt.WidgetAttribute.WA_SetPalette, False)
        widget.setStyleSheet(sheet)


class _CaptionFilter(QObject):
    """The native title bar is not the Qt palette. Paint it again when a window opens."""

    def eventFilter(self, watched, event) -> bool:  # noqa: ANN001
        if (
            event.type() in (QEvent.Type.Show, QEvent.Type.WindowActivate)
            and isinstance(watched, QWidget)
            and watched.isWindow()
        ):
            QTimer.singleShot(0, watched, lambda widget=watched: _paint_title_bar(widget))

        return False


def _install_caption_filter(app: QApplication) -> None:
    global _caption_filter
    if _caption_filter is not None:
        return

    _caption_filter = _CaptionFilter(app)
    app.installEventFilter(_caption_filter)


def _paint_title_bar(widget: QWidget) -> None:
    """Match the Windows caption to the theme. The system theme would otherwise win."""
    if sys.platform != "win32" or not widget.isWindow():
        return

    app = QApplication.instance()
    if not isinstance(app, QApplication) or app.platformName() == "offscreen":
        return
    if widget.metaObject().className() in {"QFileDialog", "QColorDialog"}:
        return

    fill = _colorref(_caption_fill)
    ink = _colorref(_caption_text)
    dark = 1 if _caption_fill.value() < 140 else 0
    hwnd = int(widget.winId())
    # 20 selects the light or dark caption buttons. 34–36 are the fill, edge, and title.
    _dwm(hwnd, 20, dark)
    _dwm(hwnd, 35, fill)
    _dwm(hwnd, 34, fill)
    _dwm(hwnd, 36, ink)


def _colorref(color: QColor) -> int:
    return (int(color.blue()) << 16) | (int(color.green()) << 8) | int(color.red())


def _dwm(hwnd: int, attribute: int, value: int) -> None:
    lib = _dwmapi()
    if lib is None:
        return

    import ctypes

    data = ctypes.c_uint(value)
    lib.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))


def _dwmapi():
    global _dwm_lib
    if _dwm_lib is not None:
        return _dwm_lib

    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return None

    lib = ctypes.WinDLL("dwmapi")
    lib.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    lib.DwmSetWindowAttribute.restype = ctypes.c_long
    _dwm_lib = lib
    return lib


_dwm_lib = None


_caption_fill = QColor("#313131")
_caption_text = QColor("#f2f2f2")
_caption_filter: QObject | None = None
