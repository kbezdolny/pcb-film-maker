"""Pointing hand on a control that takes a click. A disabled control keeps the arrow."""

from __future__ import annotations

import atexit

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QCursor, QHoverEvent, QMouseEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QListWidget,
    QMenu,
    QMenuBar,
    QTabBar,
    QWidget,
)
from shiboken6 import isValid

_HAND = Qt.CursorShape.PointingHandCursor
_ARMED = "_pcb_film_pointing_hand"
# Polish is too early for a menu: it is not on screen yet, so the cursor is applied again on Show.
_PASS = (QEvent.Type.Polish, QEvent.Type.Show, QEvent.Type.EnabledChange)

_filter: QObject | None = None
_quitting = False


def install_pointing_hand(app: QApplication | None = None) -> None:
    """Watch widgets created after this. Safe to call more than once."""
    global _filter
    if _filter is not None:
        return
    host = app if app is not None else QApplication.instance()
    if not isinstance(host, QApplication):
        return
    _filter = _ClickCursor(host)
    host.installEventFilter(_filter)
    host.aboutToQuit.connect(_stop)
    # Qt destroys the application from its own exit hook. A filter that is still
    # installed then never returns, so this one is taken off while Python is alive.
    atexit.register(_stop)


def _stop() -> None:
    """Drop the filter before Qt deletes the window, so a dying list is not asked for its rows."""
    global _filter, _quitting
    if _quitting:
        return
    _quitting = True
    host = QApplication.instance()
    filt = _filter
    _filter = None
    if isinstance(host, QApplication) and filt is not None and not host.closingDown():
        host.removeEventFilter(filt)


def _alive(widget: QObject) -> bool:
    if _quitting or QApplication.closingDown():
        return False
    try:
        return isValid(widget)
    except RuntimeError:
        return False


def _show_hand(widget: QWidget, show: bool) -> None:
    if show:
        if widget.cursor().shape() != _HAND:
            widget.setCursor(_HAND)
        return
    if widget.cursor().shape() == _HAND:
        widget.unsetCursor()


def _event_pos(event: QEvent) -> QPoint | None:
    if isinstance(event, (QMouseEvent, QHoverEvent)):
        return event.position().toPoint()
    return None


def _action_hot(widget: QMenu | QMenuBar, pos: QPoint) -> bool:
    action = widget.actionAt(pos)
    return action is not None and action.isEnabled() and not action.isSeparator()


class _ClickCursor(QObject):
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # Paint and mouse moves pass through here. Ignore them before touching the widget.
        if event.type() not in _PASS:
            return False
        if not _alive(watched) or not isinstance(watched, QWidget):
            return False
        if isinstance(watched, (QAbstractButton, QComboBox, QAbstractSpinBox)):
            # The spin box's line edit keeps the I-beam. The hand is the buttons.
            _show_hand(watched, watched.isEnabled())
            if isinstance(watched, QComboBox):
                view = watched.view()
                if view is not None:
                    _show_hand(view.viewport(), watched.isEnabled())
            return False
        if event.type() == QEvent.Type.EnabledChange:
            return False
        if isinstance(watched, (QTabBar, QMenuBar, QMenu)):
            _arm(watched)
            if isinstance(watched, QMenu) and event.type() == QEvent.Type.Show:
                _show_hand(watched, _action_hot(watched, watched.mapFromGlobal(QCursor.pos())))
        elif isinstance(watched, QListWidget):
            _arm_rows(watched)
        return False


def _arm(widget: QTabBar | QMenu | QMenuBar) -> None:
    if widget.property(_ARMED):
        return
    widget.setProperty(_ARMED, True)
    widget.setMouseTracking(True)
    # Show can re-enter while the filter object is still being built.
    widget.installEventFilter(_BarCursor(widget))


def _arm_rows(listing: QListWidget) -> None:
    if listing.property(_ARMED):
        return
    listing.setProperty(_ARMED, True)
    listing.setMouseTracking(True)
    viewport = listing.viewport()
    viewport.setMouseTracking(True)
    viewport.installEventFilter(_RowCursor(listing))


class _BarCursor(QObject):
    """Hand over a tab or an enabled menu item. The rest of the bar stays an arrow."""

    def __init__(self, widget: QTabBar | QMenu | QMenuBar) -> None:
        self._widget = widget
        super().__init__(widget)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        del watched
        widget = getattr(self, "_widget", None)
        if widget is None or _quitting or not _alive(widget):
            return False
        kind = event.type()
        if kind == QEvent.Type.Leave:
            _show_hand(widget, False)
            return False
        pos = _event_pos(event)
        if pos is None:
            return False
        _show_hand(widget, _hot(widget, pos))
        return False


def _hot(widget: QTabBar | QMenu | QMenuBar, pos: QPoint) -> bool:
    if isinstance(widget, QTabBar):
        index = widget.tabAt(pos)
        return index >= 0 and widget.isTabEnabled(index)
    return _action_hot(widget, pos)


class _RowCursor(QObject):
    """Hand over an enabled row. A placeholder row is not enabled, so it stays an arrow."""

    def __init__(self, listing: QListWidget) -> None:
        super().__init__(listing)
        self._list = listing

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        del watched
        if _quitting or not _alive(self._list):
            return False
        viewport = self._list.viewport()
        kind = event.type()
        if kind == QEvent.Type.Leave:
            _show_hand(viewport, False)
            return False
        pos = _event_pos(event)
        if pos is None:
            return False
        item = self._list.itemAt(pos)
        enabled = item is not None and bool(item.flags() & Qt.ItemFlag.ItemIsEnabled)
        _show_hand(viewport, enabled)
        return False
