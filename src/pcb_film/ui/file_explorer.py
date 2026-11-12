from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFontMetrics,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from pcb_film.document import FilmDocument
from pcb_film.gerber_load import FilmLayer
from pcb_film.stack import BoardStack

ROLE_STACK = Qt.ItemDataRole.UserRole
ROLE_LAYER = Qt.ItemDataRole.UserRole + 1
# A long file name keeps its start and its end inside this width.
FILE_NAME_PX = 160


def shorten_file_name(name: str) -> str:
    return QFontMetrics(QApplication.font()).elidedText(name, Qt.TextElideMode.ElideMiddle, FILE_NAME_PX)


# Same blue as the paper outline, at 10% opacity, so the list only hints at the selection.
_GROUP_BACKGROUND = QBrush(QColor(30, 120, 220, 26))
_SELECTION_LINE = QColor(30, 120, 220, 170)
# The name sits inside the wash, and the wash sits inside the row. A full-row wash
# hides this, because the row and the list are the same colour until a stack is selected.
_ROW_PAD_X = 12
_ROW_PAD_Y = 8
_SELECTION_INSET_X = 6
_SELECTION_INSET_Y = 4
# The window shortcut moves the selected stacks. The list would otherwise keep these
# keys for changing the current row, and that shortcut would never run.
_NUDGE_KEYS = frozenset(
    {
        Qt.Key.Key_Left,
        Qt.Key.Key_Right,
        Qt.Key.Key_Up,
        Qt.Key.Key_Down,
    }
)


def _yields_arrow_to_nudge(event: QKeyEvent) -> bool:
    """An arrow, or Shift+arrow. Ctrl and Alt stay with the list."""
    if event.key() not in _NUDGE_KEYS:
        return False
    extra = event.modifiers()
    extra &= ~Qt.KeyboardModifier.ShiftModifier
    extra &= ~Qt.KeyboardModifier.KeypadModifier
    return extra == Qt.KeyboardModifier.NoModifier


class LayerList(QListWidget):
    """Drag a file within its stack. A line shows the gap it will land in."""

    layer_moved = Signal(str, int)
    multi_clicked = Signal(QListWidgetItem, int)
    fold_clicked = Signal(str)
    _LINE = QColor(30, 120, 220)

    def __init__(self) -> None:
        super().__init__()
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        # CopyAction, not MoveAction: a move makes Qt delete the dragged row
        # after the drop, while the stack still has the file.
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self._drop_gap: int | None = None
        self._drop_line_y: int | None = None
        self._drop_layer_id: str | None = None
        self._handled_press = 0

    def event(self, event: QEvent) -> bool:  # noqa: N802
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and _yields_arrow_to_nudge(event)
        ):
            event.ignore()
            return False
        return super().event(event)

    def viewportEvent(self, event: QEvent) -> bool:  # noqa: N802
        if isinstance(event, QMouseEvent) and event.type() == QEvent.Type.MouseButtonRelease:
            self._handled_press = 0
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            if self._modified_press(event):
                return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # Clicks arrive here. A modified click is also offered to viewportEvent,
        # so the same event must not toggle twice.
        if self._modified_press(event):
            event.accept()
            return
        if self._fold_press(event):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._handled_press = 0
        super().mouseReleaseEvent(event)

    def _modified_press(self, event: QMouseEvent) -> bool:
        if self._handled_press == id(event):
            return True
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        modifiers = event.modifiers()
        if not (modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
            return False
        item = self.itemAt(event.position().toPoint())
        if item is None or not (item.flags() & Qt.ItemFlag.ItemIsSelectable):
            return False
        self._handled_press = id(event)
        self.setFocus()
        self.multi_clicked.emit(item, int(modifiers.value))
        return True

    def _fold_press(self, event: QMouseEvent) -> bool:
        """The arrow at the start of a stack row hides or shows that stack's files."""
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        modifiers = event.modifiers()
        if modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return False
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        if item is None or item.data(ROLE_LAYER) or not item.data(ROLE_STACK):
            return False
        rect = self.visualItemRect(item)
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        option.rect = rect
        text_rect = self.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, self)
        arrow = self.fontMetrics().horizontalAdvance("▸") + 6
        if pos.x() > text_rect.left() + arrow:
            return False
        self.fold_clicked.emit(item.data(ROLE_STACK))
        return True

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.source() is self:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        source = self.currentItem()
        gap, line_y = self._gap_at(event.position().toPoint(), source)
        if gap is None or line_y is None or source is None:
            self._clear_drop_line()
            event.ignore()
            return
        self._drop_gap = gap
        self._drop_line_y = line_y
        self._drop_layer_id = source.data(ROLE_LAYER)
        self.viewport().update()
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        self._clear_drop_line()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        source = self.currentItem()
        gap = self._drop_gap
        layer_id = self._drop_layer_id
        if gap is None and source is not None:
            gap, _line_y = self._gap_at(event.position().toPoint(), source)
            layer_id = source.data(ROLE_LAYER)
        self._clear_drop_line()
        if gap is None or not layer_id:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.layer_moved.emit(layer_id, gap)

    def paintEvent(self, event) -> None:  # noqa: ANN001, N802
        super().paintEvent(event)
        if self._drop_line_y is None:
            return
        painter = QPainter(self.viewport())
        pen = QPen(self._LINE)
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawLine(8, self._drop_line_y, self.viewport().width() - 8, self._drop_line_y)
        painter.end()

    def _clear_drop_line(self) -> None:
        self._drop_gap = None
        self._drop_line_y = None
        self._drop_layer_id = None
        self.viewport().update()

    def _stack_layer_rows(self, stack_id: str) -> list[int]:
        return [
            row
            for row in range(self.count())
            if self.item(row).data(ROLE_STACK) == stack_id and self.item(row).data(ROLE_LAYER)
        ]

    def _gap_at(self, pos, source: QListWidgetItem | None) -> tuple[int | None, int | None]:
        if source is None or not source.data(ROLE_LAYER):
            return None, None
        stack_id = source.data(ROLE_STACK)
        rows = self._stack_layer_rows(stack_id)
        if not rows:
            return None, None
        target = self.itemAt(pos)
        if target is not None and target.data(ROLE_STACK) == stack_id and target.data(ROLE_LAYER):
            index = rows.index(self.row(target))
            rect = self.visualItemRect(target)
            if pos.y() < rect.center().y():
                return index, rect.top()
            return index + 1, rect.bottom()
        if target is not None and target.data(ROLE_STACK) == stack_id and not target.data(ROLE_LAYER):
            rect = self.visualItemRect(self.item(rows[0]))
            return 0, rect.top()
        last = self.visualItemRect(self.item(rows[-1]))
        if pos.y() >= last.bottom():
            return len(rows), last.bottom()
        return None, None


class _InsetSelectionDelegate(QStyledItemDelegate):
    """Draw the stack wash inside the row so a selected file keeps its padding."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: ANN001
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        brush = QBrush(opt.backgroundBrush)
        opt.backgroundBrush = QBrush()
        # The style's own selection bar and focus rectangle fill the whole row.
        opt.state &= ~QStyle.StateFlag.State_Selected
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        if brush.style() != Qt.BrushStyle.NoBrush:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(_SELECTION_LINE)
            pen.setWidthF(1.0)
            painter.setPen(pen)
            painter.setBrush(brush)
            painter.drawRoundedRect(
                opt.rect.adjusted(
                    _SELECTION_INSET_X,
                    _SELECTION_INSET_Y,
                    -_SELECTION_INSET_X,
                    -_SELECTION_INSET_Y,
                ),
                4,
                4,
            )
            painter.restore()
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)


class FileExplorer(QWidget):
    add_files_requested = Signal()
    new_stack_requested = Signal()

    def __init__(self, document: FilmDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self._refreshing = False
        self._collapsed: set[str] = set()
        self._shortcut_for: Callable[[str], list[QKeySequence]] | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Uploaded files")
        # A stylesheet here paints the words black and ignores the theme.
        heading = title.font()
        heading.setBold(True)
        title.setFont(heading)
        layout.addWidget(title)

        self.new_stack_button = QPushButton("New stack")
        self.new_stack_button.clicked.connect(self.new_stack_requested.emit)
        layout.addWidget(self.new_stack_button)

        self.list = LayerList()
        # A long name keeps its start and its end. The full name is the tooltip.
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setItemDelegate(_InsetSelectionDelegate(self.list))
        # Padding insets the name. The delegate paints the wash further out, still inside the row.
        self.list.setStyleSheet(
            "QListWidget { background: palette(window); color: palette(window-text); }"
            f"QListWidget::item {{ padding: {_ROW_PAD_Y}px {_ROW_PAD_X}px; }}"
        )
        # The scroll area takes the viewport's right-click, so the menu policy
        # has to sit on the list itself or the click never opens a menu.
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._open_menu)
        self.list.currentItemChanged.connect(self._on_current_changed)
        self.list.multi_clicked.connect(self._on_multi_clicked)
        self.list.layer_moved.connect(self._on_layer_moved)
        self.list.fold_clicked.connect(self._toggle_collapsed)
        layout.addWidget(self.list, 1)

        self.document.structure_changed.connect(self.refresh)
        self.document.selection_changed.connect(self._sync_selection)
        self.refresh()

    def set_shortcut_lookup(self, lookup: Callable[[str], list[QKeySequence]]) -> None:
        """Stack Copy, Paste, and Remove show the same chords as the keys."""
        self._shortcut_for = lookup

    def collapsed_ids(self) -> set[str]:
        return set(self._collapsed)

    def set_document(self, document: FilmDocument, collapsed: set[str] | None = None) -> None:
        """Show another sheet. Folded stacks belong to the sheet they were folded on."""
        if document is not self.document:
            self.document.structure_changed.disconnect(self.refresh)
            self.document.selection_changed.disconnect(self._sync_selection)
            self.document = document
            self.document.structure_changed.connect(self.refresh)
            self.document.selection_changed.connect(self._sync_selection)
        self._collapsed = set(collapsed or ())
        self._collapsed &= {stack.id for stack in document.stacks}
        self.refresh()

    def refresh(self) -> None:
        self._refreshing = True
        scroll = self.list.verticalScrollBar().value()
        live = {stack.id for stack in self.document.stacks}
        self._collapsed &= live
        self.list.clear()
        for stack in self.document.stacks:
            collapsed = stack.id in self._collapsed
            mark = "●" if stack.visible else "○"
            arrow = "▸" if collapsed else "▾"
            header = QListWidgetItem(f"{arrow} {mark} {shorten_file_name(stack.name)}")
            header.setData(ROLE_STACK, stack.id)
            header.setData(ROLE_LAYER, None)
            header.setToolTip(stack.name)
            header.setFlags(header.flags() | Qt.ItemFlag.ItemIsSelectable)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            self.list.addItem(header)
            if collapsed:
                continue
            if not stack.layers:
                empty = QListWidgetItem("    (empty stack)")
                empty.setData(ROLE_STACK, stack.id)
                empty.setData(ROLE_LAYER, None)
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.list.addItem(empty)
            for layer in stack.layers:
                self.list.addItem(self._layer_item(stack, layer))
        self.list.verticalScrollBar().setValue(scroll)
        self._refreshing = False
        self._sync_selection()

    def _toggle_collapsed(self, stack_id: str) -> None:
        if stack_id in self._collapsed:
            self._collapsed.discard(stack_id)
        else:
            self._collapsed.add(stack_id)
        self.refresh()

    def _set_collapsed(self, stack_ids: list[str], collapsed: bool) -> None:
        if collapsed:
            self._collapsed.update(stack_ids)
        else:
            self._collapsed.difference_update(stack_ids)
        self.refresh()

    def _layer_item(self, stack: BoardStack, layer: FilmLayer) -> QListWidgetItem:
        mark = "●" if layer.visible else "○"
        invert = "  inverted" if layer.invert else ""
        text = f"    {mark} {shorten_file_name(layer.name)}  [{layer.role.value}]{invert}"
        item = QListWidgetItem(text)
        item.setToolTip(layer.name)
        item.setData(ROLE_STACK, stack.id)
        item.setData(ROLE_LAYER, layer.id)
        item.setFlags(
            item.flags()
            | Qt.ItemFlag.ItemIsDragEnabled
            | Qt.ItemFlag.ItemIsDropEnabled
        )
        return item

    def _on_layer_moved(self, layer_id: str, new_index: int) -> None:
        stack = self.document.selected_stack()
        if stack is None or stack.layer_by_id(layer_id) is None:
            stack = next((item for item in self.document.stacks if item.layer_by_id(layer_id)), None)
        if stack is None:
            return
        noted = self.document.remember()
        if not stack.move_layer_before(layer_id, new_index):
            if noted:
                self.document.discard_checkpoint()
            return
        self.document.focus_stack(stack.id, layer_id)
        self.document.notify_structure()

    def show_stack_menu(self, stack_id: str, global_pos: QPoint) -> None:
        """The paper menu is the list's stack menu, without folding the list."""
        if stack_id in self.document.selected_stack_ids:
            self.document.focus_stack(stack_id, None)
        else:
            self.document.select(stack_id, None)
        menu = QMenu(self)
        self._stack_menu(menu, fold=False)
        menu.exec(global_pos)

    def _open_menu(self, pos) -> None:  # noqa: ANN001
        item = self.list.itemAt(pos)
        if item is None or item.data(ROLE_STACK) is None:
            return
        menu = self.menu_for(item)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def menu_for(self, item: QListWidgetItem) -> QMenu:
        self._select_item(item)
        menu = QMenu(self)
        if item.data(ROLE_LAYER):
            self._file_menu(menu)
        else:
            self._stack_menu(menu)
        return menu

    def _select_item(self, item: QListWidgetItem) -> None:
        stack_id = item.data(ROLE_STACK)
        layer_id = item.data(ROLE_LAYER)
        # Right-clicking one of the selected stacks keeps the group, so remove
        # and copy apply to every stack in it.
        if stack_id in self.document.selected_stack_ids:
            self.document.focus_stack(stack_id, layer_id)
        else:
            self.document.select(stack_id, layer_id)

    def _stack_menu(self, menu: QMenu, *, fold: bool = True) -> None:
        self._visible_action(menu, self._selected_stack_visible(), self._set_stack_visible)
        stacks = self.document.selected_stacks()
        # Folding is a list control. A right-click on the board leaves it out.
        if fold:
            folded = bool(stacks) and all(stack.id in self._collapsed for stack in stacks)
            fold_action = menu.addAction("Expand" if folded else "Collapse")
            fold_action.triggered.connect(lambda: self._set_collapsed([stack.id for stack in stacks], not folded))
        add_file = menu.addAction("Add file")
        add_file.triggered.connect(self.add_files_requested.emit)
        count = len(self.document.selected_stacks())
        remove = menu.addAction("Remove stacks" if count > 1 else "Remove stack")
        remove.triggered.connect(self.document.remove_selected_stack)
        lookup = self._shortcut_for
        if lookup is not None:
            remove.setShortcuts(lookup("delete"))
        menu.addSeparator()
        self._clipboard_actions(
            menu,
            copy=self.document.copy_selected_stack,
            paste=self.document.paste_stack,
            duplicate=self.document.duplicate_selected_stack,
            can_paste=self.document.has_stack_clipboard(),
            copy_keys=None if lookup is None else lookup("copy"),
            paste_keys=None if lookup is None else lookup("paste"),
        )

    def _file_menu(self, menu: QMenu) -> None:
        self._visible_action(menu, self._selected_layer_visible(), self._set_layer_visible)
        remove = menu.addAction("Remove file")
        remove.triggered.connect(self.document.remove_selected_layer)
        menu.addSeparator()
        self._clipboard_actions(
            menu,
            copy=self.document.copy_selected_layer,
            paste=self.document.paste_layer,
            duplicate=self.document.duplicate_selected_layer,
            can_paste=self.document.has_layer_clipboard(),
        )
        menu.addSeparator()
        stack = self.document.selected_stack()
        layer = self.document.selected_layer()
        index = -1
        count = 0
        if stack is not None and layer is not None:
            count = len(stack.layers)
            index = next((i for i, item in enumerate(stack.layers) if item.id == layer.id), -1)
        move_up = menu.addAction("Move up")
        move_up.setEnabled(index > 0)
        move_up.triggered.connect(lambda: self.document.move_selected_layer(-1))
        move_down = menu.addAction("Move down")
        move_down.setEnabled(0 <= index < count - 1)
        move_down.triggered.connect(lambda: self.document.move_selected_layer(1))

    def _visible_action(self, menu: QMenu, checked: bool, apply) -> None:  # noqa: ANN001
        action = menu.addAction("Visible")
        action.setCheckable(True)
        action.setChecked(checked)
        action.triggered.connect(apply)

    def _selected_stack_visible(self) -> bool:
        stacks = self.document.selected_stacks()
        return bool(stacks) and all(stack.visible for stack in stacks)

    def _selected_layer_visible(self) -> bool:
        layer = self.document.selected_layer()
        return layer is None or layer.visible

    def _set_stack_visible(self, checked: bool) -> None:
        stacks = self.document.selected_stacks()
        if not stacks or all(stack.visible == checked for stack in stacks):
            return
        self.document.remember()
        for stack in stacks:
            stack.visible = checked
        self.document.notify_structure()

    def _set_layer_visible(self, checked: bool) -> None:
        layer = self.document.selected_layer()
        if layer is None or layer.visible == checked:
            return
        self.document.remember()
        layer.visible = checked
        self.document.notify_structure()

    def _clipboard_actions(  # noqa: ANN001
        self,
        menu: QMenu,
        *,
        copy,
        paste,
        duplicate,
        can_paste: bool,
        copy_keys: list[QKeySequence] | None = None,
        paste_keys: list[QKeySequence] | None = None,
    ) -> None:
        copy_action = menu.addAction("Copy")
        if copy_keys is not None:
            copy_action.setShortcuts(copy_keys)
        copy_action.triggered.connect(copy)
        paste_action = menu.addAction("Paste")
        if paste_keys is not None:
            paste_action.setShortcuts(paste_keys)
        paste_action.setEnabled(can_paste)
        paste_action.triggered.connect(paste)
        duplicate_action = menu.addAction("Copy and paste")
        duplicate_action.triggered.connect(duplicate)

    def _sync_selection(self) -> None:
        self._refreshing = True
        chosen_ids = set(self.document.selected_stack_ids)
        target_stack = self.document.selected_stack_id
        target_layer = self.document.selected_layer_id
        chosen: QListWidgetItem | None = None
        header: QListWidgetItem | None = None
        seen_header: set[str] = set()
        for row in range(self.list.count()):
            item = self.list.item(row)
            stack_id = item.data(ROLE_STACK)
            layer_id = item.data(ROLE_LAYER)
            # The empty-stack placeholder has no layer either. Only the first such row is the header.
            is_header = bool(stack_id) and layer_id is None and stack_id not in seen_header
            if is_header:
                seen_header.add(stack_id)
            if stack_id == target_stack and is_header:
                header = item
            if stack_id == target_stack and target_layer and layer_id == target_layer:
                chosen = item
            elif stack_id == target_stack and not target_layer and is_header and chosen is None:
                chosen = item
            # One file lights that row only. Another stack in the group lights its header,
            # not every file under it.
            show = False
            if stack_id in chosen_ids:
                if stack_id == target_stack and target_layer:
                    show = layer_id == target_layer
                elif is_header:
                    show = True
            if show:
                item.setBackground(_GROUP_BACKGROUND)
            else:
                item.setData(Qt.ItemDataRole.BackgroundRole, None)
        # A folded stack has no file row, so the header stands in for the selection.
        if chosen is None:
            chosen = header
            if header is not None and target_stack in chosen_ids:
                header.setBackground(_GROUP_BACKGROUND)
        if chosen is not None:
            self.list.setCurrentItem(chosen)
        elif not chosen_ids:
            self.list.setCurrentItem(None)
        self._refreshing = False

    def _on_multi_clicked(self, item: QListWidgetItem, modifiers: int) -> None:
        stack_id = item.data(ROLE_STACK)
        if not stack_id:
            return
        layer_id = item.data(ROLE_LAYER)
        flags = Qt.KeyboardModifier(modifiers)
        if flags & Qt.KeyboardModifier.ShiftModifier:
            self.document.extend_selection_to(
                stack_id,
                layer_id,
                additive=bool(flags & Qt.KeyboardModifier.ControlModifier),
            )
            return
        if flags & Qt.KeyboardModifier.ControlModifier:
            self.document.toggle_stack(stack_id, layer_id)

    def _on_current_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if self._refreshing or current is None:
            return
        stack_id = current.data(ROLE_STACK)
        layer_id = current.data(ROLE_LAYER)
        modifiers = QApplication.keyboardModifiers()
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            self.document.extend_selection_to(
                stack_id,
                layer_id,
                additive=bool(modifiers & Qt.KeyboardModifier.ControlModifier),
            )
            return
        self.document.select(stack_id, layer_id)
