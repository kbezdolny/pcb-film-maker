from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pcb_film.sheet.array import eligible_stack
from pcb_film.sheet.document import FilmDocument
from pcb_film.io.gerber_load import FilmLayer
from pcb_film.sheet.stack import BoardStack
from pcb_film.ui.files.layer_list import (
    ROLE_FOLDED,
    ROLE_LAYER,
    ROLE_PINNED,
    ROLE_SHOWN,
    ROLE_STACK,
    ROLE_SUFFIX,
    _InsetSelectionDelegate,
    _GROUP_BACKGROUND,
    _ROW_PAD_X,
    _ROW_PAD_Y,
    LayerList,
    shorten_file_name,
)


class FileExplorer(QWidget):
    add_files_requested = Signal()
    new_stack_requested = Signal()
    array_requested = Signal()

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
        self.list.eye_clicked.connect(self._toggle_row_visible)
        self.list.pin_clicked.connect(self._toggle_pinned)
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
            header = QListWidgetItem(shorten_file_name(stack.name))
            header.setData(ROLE_STACK, stack.id)
            header.setData(ROLE_LAYER, None)
            header.setData(ROLE_FOLDED, collapsed)
            header.setData(ROLE_SHOWN, stack.visible)
            header.setData(ROLE_PINNED, stack.pinned)
            header.setToolTip(stack.name)
            header.setFlags(header.flags() | Qt.ItemFlag.ItemIsSelectable)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            self.list.addItem(header)
            if collapsed:
                continue
            if not stack.layers:
                empty = QListWidgetItem("(empty stack)")
                empty.setData(ROLE_STACK, stack.id)
                empty.setData(ROLE_LAYER, None)
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.list.addItem(empty)
            for layer in stack.layers:
                self.list.addItem(self._layer_item(stack, layer))

        self.list.verticalScrollBar().setValue(scroll)
        self._refreshing = False
        self._sync_selection()

    def _toggle_row_visible(self, item: QListWidgetItem) -> None:
        stack = self.document.stack_by_id(item.data(ROLE_STACK))
        if stack is None:
            return

        layer_id = item.data(ROLE_LAYER)
        if layer_id:
            layer = stack.layer_by_id(layer_id)
            if layer is None:
                return
            self.document.remember()
            layer.visible = not layer.visible
        else:
            self.document.remember()
            stack.visible = not stack.visible

        self.document.notify_structure()

    def _toggle_pinned(self, item: QListWidgetItem) -> None:
        """The pin on a stack row toggles that stack, and leaves the rest of the selection."""
        stack_id = item.data(ROLE_STACK)
        stack = self.document.stack_by_id(stack_id) if isinstance(stack_id, str) else None
        if stack is None:
            return
        self.document.set_stacks_pinned([stack], not stack.pinned)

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
        suffix = layer.role.value
        if layer.invert:
            suffix = f"{suffix}  inverted"
        item = QListWidgetItem(shorten_file_name(layer.name))
        item.setToolTip(layer.name)
        item.setData(ROLE_STACK, stack.id)
        item.setData(ROLE_LAYER, layer.id)
        item.setData(ROLE_SHOWN, layer.visible)
        item.setData(ROLE_SUFFIX, suffix)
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
        primary = self.document.selected_stack()
        pinned = primary is not None and primary.pinned
        pin = menu.addAction("Unpin" if pinned else "Pin")
        pin.triggered.connect(lambda _checked=False, lock=not pinned: self.document.set_selected_pinned(lock))
        invert = menu.addAction("Invert files")
        invert.setEnabled(any(stack.layers for stack in self.document.selected_stacks()))
        invert.triggered.connect(self.document.invert_selected_files)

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

        array_action = menu.addAction("Array")
        if lookup is not None:
            array_action.setShortcuts(lookup("array"))
        array_action.setEnabled(any(eligible_stack(stack) for stack in self.document.selected_stacks()))
        array_action.triggered.connect(self.array_requested.emit)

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
