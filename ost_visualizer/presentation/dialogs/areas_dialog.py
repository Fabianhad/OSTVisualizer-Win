from collections.abc import Callable
from dataclasses import dataclass

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.dtos.write_reload_result import WriteReloadResult
from ...domain.entities.area import BidArea, BidAreaChangeset
from ...domain.entities.identity_refs import BidRef
from ...domain.services.file_error_reasons import user_failure_message
from ...shared.texts import BULK_WRITE_HELPERS_LABEL_TAKEOFFS
from ..config import (
    BID_AREAS_BUTTON_WIDTH,
    BID_AREAS_WINDOW_HEIGHT,
    BID_AREAS_WINDOW_WIDTH,
    COMPACT_SPACING,
    RELAXED_MARGINS,
    RELAXED_SPACING,
)
from ..texts import (
    AREAS_DIALOG_BUTTON_CANCEL,
    AREAS_DIALOG_BUTTON_DELETE,
    AREAS_DIALOG_BUTTON_INDENT,
    AREAS_DIALOG_BUTTON_MOVE_DOWN,
    AREAS_DIALOG_BUTTON_MOVE_UP,
    AREAS_DIALOG_BUTTON_NEW,
    AREAS_DIALOG_BUTTON_OK,
    AREAS_DIALOG_BUTTON_OUTDENT,
    AREAS_DIALOG_BUTTON_SELECT,
    AREAS_DIALOG_HEADER_AREA_NAME,
    AREAS_DIALOG_ITEM_EMPTY,
    AREAS_DIALOG_LABEL_SUB_AREAS,
    AREAS_DIALOG_MESSAGE_AREA_ALREADY_EXISTS,
    AREAS_DIALOG_MESSAGE_ENTER_A_NAME_FOR_THE_NEW_AREA,
    AREAS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_AREA_USAGE,
    AREAS_DIALOG_TITLE_BID_AREAS,
    AREAS_DIALOG_TITLE_DELETE_BID_AREA,
    AREAS_DIALOG_TITLE_DUPLICATE_AREA,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED,
)
from ..utils.condition_tree_style import apply_tree_indentation
from ..utils.deferred_dialog_save import DeferredDialogSaveController
from ..utils.dialog import (
    BaseListDialog,
    save_result_mapping,
    save_result_refresh_failed,
    save_result_succeeded,
)
from ..utils.messagebox import (
    confirm_all_or_nothing_delete,
    save_failure_message,
    show_warning,
)
from ..utils.persistent_header import PersistentHeaderController
from ..utils.tree_widget import set_tree_item_row_height
from ..utils.uncertain_save import is_uncertain_save
from ..utils.windows import PersistentDialogWindowState

_DIALOG_WINDOW_STATE_KEY = "bid_areas"


@dataclass(frozen=True)
class BidAreasSaveCallbacks:
    save_fn: Callable[[dict], dict | None] | None = None
    save_async_fn: Callable | None = None
    on_saved_fn: Callable | None = None


_NO_SAVE_CALLBACKS = BidAreasSaveCallbacks()


@dataclass(frozen=True)
class _SavedArea:
    parent_uid: str
    name: str
    index: int
    sequence: int


class BidAreasDialog(BaseListDialog):
    _VALID_NAME_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1

    def __init__(
        self,
        icon_provider,
        workspace_state_model,
        parent: QtWidgets.QWidget | None = None,
        bid_areas: list[BidArea] | None = None,
        used_uids: set[str] | None = None,
        has_license: bool = True,
        bid_ref: BidRef | None = None,
        *,
        save_callbacks: BidAreasSaveCallbacks = _NO_SAVE_CALLBACKS,
        used_uids_fn: Callable[[], set[str]] | None = None,
    ):
        super().__init__(icon_provider, parent, save_callbacks.save_fn)
        self._bid_ref = bid_ref
        self._initial_areas: list[BidArea] = bid_areas or []
        self._new_uids: set[str] = set()
        self._deleted_uids: list[str] = []
        self._removed_items: list[
            tuple[
                QtWidgets.QTreeWidgetItem | None, int, QtWidgets.QTreeWidgetItem, bool
            ]
        ] = []
        self._used_uids: set[str] = used_uids or set()
        self._used_uids_fn = used_uids_fn
        self._on_saved_fn = save_callbacks.on_saved_fn
        self._has_license: bool = has_license
        self._interactive_requested: bool = True
        self._is_interactive: bool = has_license
        self._saved_area_state: dict[str, _SavedArea] = {}
        self._has_saved_changes = False
        self._save_async_fn = save_callbacks.save_async_fn
        self._save_in_progress = False
        self._save_was_refused = False
        self._requested_done_result: int | None = None
        self._save_controller = DeferredDialogSaveController(
            self._live_save, parent=self
        )
        self._setup_ui()
        self._populate()
        self._header_controller = PersistentHeaderController(
            self.tree,
            "bid_areas",
            ("area",),
            workspace_state_model,
            sorting=False,
            movable=False,
        )
        self._window_state = PersistentDialogWindowState(
            self,
            workspace_state_model,
            _DIALOG_WINDOW_STATE_KEY,
            QtCore.QSize(BID_AREAS_WINDOW_WIDTH, BID_AREAS_WINDOW_HEIGHT),
        )
        if not self._has_license:
            self._set_controls_interactive(False)

    def _setup_ui(self) -> None:
        self._setup_window(AREAS_DIALOG_TITLE_BID_AREAS)
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(*RELAXED_MARGINS)
        main_layout.setSpacing(RELAXED_SPACING)
        content_row = QtWidgets.QHBoxLayout()
        content_row.setSpacing(RELAXED_SPACING)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(1)
        self.tree.setHeaderLabels([AREAS_DIALOG_HEADER_AREA_NAME])
        header = self.tree.header()
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.tree.header().setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Interactive
        )
        self.tree.setRootIsDecorated(True)
        apply_tree_indentation(self.tree)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tree.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked)
        self.tree.setVerticalScrollMode(
            QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.tree.itemSelectionChanged.connect(self._update_button_states)
        self.tree.itemChanged.connect(self._on_item_changed)
        content_row.addWidget(self.tree, 1)
        btn_layout = QtWidgets.QVBoxLayout()
        btn_layout.setSpacing(COMPACT_SPACING)
        self._build_action_buttons(btn_layout)
        self.btn_new = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_NEW)
        self.btn_new.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_new.clicked.connect(self._on_new)
        btn_layout.addWidget(self.btn_new)
        self.btn_delete = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_DELETE)
        self.btn_delete.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_delete.setEnabled(False)
        self.btn_delete.clicked.connect(self._on_delete)
        btn_layout.addWidget(self.btn_delete)
        btn_layout.addSpacing(RELAXED_SPACING)
        self.btn_indent = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_INDENT)
        self.btn_indent.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_indent.setEnabled(False)
        self.btn_indent.clicked.connect(self._on_indent)
        btn_layout.addWidget(self.btn_indent)
        self.btn_outdent = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_OUTDENT)
        self.btn_outdent.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_outdent.setEnabled(False)
        self.btn_outdent.clicked.connect(self._on_outdent)
        btn_layout.addWidget(self.btn_outdent)
        btn_layout.addSpacing(RELAXED_SPACING)
        self.btn_move_up = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_MOVE_UP)
        self.btn_move_up.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_move_up.setEnabled(False)
        self.btn_move_up.clicked.connect(self._on_move_up)
        btn_layout.addWidget(self.btn_move_up)
        self.btn_move_down = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_MOVE_DOWN)
        self.btn_move_down.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_move_down.setEnabled(False)
        self.btn_move_down.clicked.connect(self._on_move_down)
        btn_layout.addWidget(self.btn_move_down)
        btn_layout.addStretch()
        content_row.addLayout(btn_layout)
        main_layout.addLayout(content_row, 1)

    def _build_action_buttons(self, btn_layout: QtWidgets.QVBoxLayout) -> None:
        self.btn_ok = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_OK)
        self.btn_ok.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self._on_ok)
        btn_layout.addWidget(self.btn_ok)
        btn_layout.addSpacing(RELAXED_SPACING)

    def _populate(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        by_parent: dict[str, list[BidArea]] = {}
        for area in self._initial_areas:
            key = area.parent_uid or ""
            by_parent.setdefault(key, []).append(area)
        for areas in by_parent.values():
            areas.sort(key=lambda a: a.sequence)
        self._add_items(self.tree.invisibleRootItem(), by_parent, "")
        self.tree.blockSignals(False)
        self.tree.expandAll()
        self._update_button_states()

    def _add_items(
        self,
        parent_widget: QtWidgets.QTreeWidgetItem,
        by_parent: dict[str, list[BidArea]],
        parent_uid: str,
    ) -> None:
        for index, area in enumerate(by_parent.get(parent_uid, [])):
            self._saved_area_state[str(area.uid)] = _SavedArea(
                parent_uid, area.name.strip(), index, area.sequence
            )
            item = self._make_item(area.uid, area.name)
            parent_widget.addChild(item)
            self._add_items(item, by_parent, area.uid)

    def _make_item(self, uid: str, name: str) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([name])
        item.setData(0, self._UID_ROLE, uid)
        item.setData(0, self._VALID_NAME_ROLE, name)
        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        set_tree_item_row_height(item, self.tree.columnCount())
        return item

    def _set_item_name(self, item: QtWidgets.QTreeWidgetItem, name: str) -> None:
        self.tree.blockSignals(True)
        try:
            item.setText(0, name)
        finally:
            self.tree.blockSignals(False)

    def _restore_item_name(self, item: QtWidgets.QTreeWidgetItem) -> None:
        previous = item.data(0, self._VALID_NAME_ROLE)
        self._set_item_name(item, str(previous or ""))

    def _area_name_exists(self, name: str, exclude_uid: str) -> bool:
        target = name.strip().lower()
        if not target:
            return False

        def _matches(item: QtWidgets.QTreeWidgetItem) -> bool:
            uid = str(item.data(0, self._UID_ROLE) or "")
            if uid == exclude_uid:
                return False
            return item.text(0).strip().lower() == target

        def _traverse(parent: QtWidgets.QTreeWidgetItem) -> bool:
            for index in range(parent.childCount()):
                child = parent.child(index)
                if _matches(child) or _traverse(child):
                    return True
            return False

        return _traverse(self.tree.invisibleRootItem())

    def _show_duplicate_area_warning(self, name: str) -> None:
        show_warning(
            self,
            AREAS_DIALOG_TITLE_DUPLICATE_AREA,
            AREAS_DIALOG_MESSAGE_AREA_ALREADY_EXISTS.format(name=name),
            validation=True,
        )

    def _validate_item_name(self, item: QtWidgets.QTreeWidgetItem) -> bool:
        uid = str(item.data(0, self._UID_ROLE) or "")
        new_name = item.text(0).strip()
        if not new_name:
            self._restore_item_name(item)
            return False
        if self._area_name_exists(new_name, uid):
            self._show_duplicate_area_warning(new_name)
            self._restore_item_name(item)
            return False
        return True

    def _item_name_changed(self, item: QtWidgets.QTreeWidgetItem) -> bool:
        previous = str(item.data(0, self._VALID_NAME_ROLE) or "").strip()
        current = item.text(0).strip()
        return current != previous

    def _is_unnamed_new_area(self, item: QtWidgets.QTreeWidgetItem) -> bool:
        uid = str(item.data(0, self._UID_ROLE) or "")
        return uid in self._new_uids and not item.text(0).strip()

    def _validate_changed_area_names_for_save(self) -> bool:
        def _traverse(parent: QtWidgets.QTreeWidgetItem) -> bool:
            for index in range(parent.childCount()):
                child = parent.child(index)
                uid = str(child.data(0, self._UID_ROLE) or "")
                if self._is_unnamed_new_area(child):
                    continue
                if (uid in self._new_uids or self._item_name_changed(child)) and (
                    not self._validate_item_name(child)
                ):
                    return False
                if not _traverse(child):
                    return False
            return True

        return _traverse(self.tree.invisibleRootItem())

    def _mark_saved_names(self) -> None:
        def _traverse(parent: QtWidgets.QTreeWidgetItem) -> None:
            for index in range(parent.childCount()):
                child = parent.child(index)
                child.setData(0, self._VALID_NAME_ROLE, child.text(0).strip())
                _traverse(child)

        _traverse(self.tree.invisibleRootItem())

    def _mark_saved_state(self) -> None:
        saved: dict[str, _SavedArea] = {}

        def _traverse(parent: QtWidgets.QTreeWidgetItem, parent_uid: str) -> None:
            for index, sequence in enumerate(self._level_sequences(parent, parent_uid)):
                child = parent.child(index)
                if self._is_unnamed_new_area(child):
                    continue
                uid = str(child.data(0, self._UID_ROLE) or "")
                saved[uid] = _SavedArea(
                    parent_uid, child.text(0).strip(), index, sequence
                )
                _traverse(child, uid)

        _traverse(self.tree.invisibleRootItem(), "")
        self._saved_area_state = saved

    def _level_sequences(
        self, parent: QtWidgets.QTreeWidgetItem, parent_uid: str
    ) -> list[int]:
        sequences: list[int] = []
        previous = -1
        level_changed = False
        for index in range(parent.childCount()):
            uid = str(parent.child(index).data(0, self._UID_ROLE) or "")
            saved = self._saved_area_state.get(uid)
            in_place = saved is not None and (saved.parent_uid, saved.index) == (
                parent_uid,
                index,
            )
            level_changed = level_changed or not in_place
            if in_place and (not level_changed or saved.sequence > previous):
                previous = saved.sequence
            else:
                previous = max(index, previous + 1)
            sequences.append(previous)
        return sequences

    def _single_selected(self) -> QtWidgets.QTreeWidgetItem | None:
        items = self.tree.selectedItems()
        return items[0] if len(items) == 1 else None

    def _item_position(
        self, item: QtWidgets.QTreeWidgetItem
    ) -> tuple[QtWidgets.QTreeWidgetItem | None, int, int]:
        parent = item.parent()
        if parent:
            return parent, parent.indexOfChild(item), parent.childCount()
        return None, self.tree.indexOfTopLevelItem(item), self.tree.topLevelItemCount()

    def _take_item(self, item: QtWidgets.QTreeWidgetItem) -> int:
        parent, idx, _ = self._item_position(item)
        if parent:
            parent.takeChild(idx)
        else:
            self.tree.takeTopLevelItem(idx)
        return idx

    def _insert_item(
        self,
        parent: QtWidgets.QTreeWidgetItem | None,
        idx: int,
        item: QtWidgets.QTreeWidgetItem,
    ) -> None:
        if parent:
            parent.insertChild(idx, item)
        else:
            self.tree.insertTopLevelItem(idx, item)

    def _sibling_at(
        self, parent: QtWidgets.QTreeWidgetItem | None, idx: int
    ) -> QtWidgets.QTreeWidgetItem:
        if parent:
            return parent.child(idx)
        return self.tree.topLevelItem(idx)

    def _update_button_states(self) -> None:
        if not self._is_interactive:
            for btn in (
                self.btn_delete,
                self.btn_indent,
                self.btn_outdent,
                self.btn_move_up,
                self.btn_move_down,
            ):
                btn.setEnabled(False)
            return
        item = self._single_selected()
        self.btn_delete.setEnabled(bool(self.tree.selectedItems()))
        if item:
            parent, idx, count = self._item_position(item)
            self.btn_indent.setEnabled(idx > 0)
            self.btn_outdent.setEnabled(parent is not None)
            self.btn_move_up.setEnabled(idx > 0)
            self.btn_move_down.setEnabled(idx < count - 1)
        else:
            for btn in (
                self.btn_indent,
                self.btn_outdent,
                self.btn_move_up,
                self.btn_move_down,
            ):
                btn.setEnabled(False)

    def set_interactive(self, enabled: bool) -> None:
        self._interactive_requested = bool(enabled)
        self._apply_interactivity()

    def _apply_interactivity(self) -> None:
        self._is_interactive = (
            self._interactive_requested
            and self._has_license
            and not self._save_in_progress
        )
        self.btn_ok.setEnabled(self._is_interactive)
        self._set_controls_interactive(self._is_interactive)
        if self._is_interactive and self._save_controller.pending:
            self._save_controller.schedule()

    def _set_controls_interactive(self, enabled: bool) -> None:
        self.btn_new.setEnabled(enabled)
        trigger = (
            QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
            if enabled
            else QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tree.setEditTriggers(trigger)
        root = self.tree.invisibleRootItem()

        def _set_item_interactive(item: QtWidgets.QTreeWidgetItem) -> None:
            flags = item.flags()
            if enabled:
                flags |= QtCore.Qt.ItemFlag.ItemIsEditable
            else:
                flags &= ~QtCore.Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
            for index in range(item.childCount()):
                _set_item_interactive(item.child(index))

        for index in range(root.childCount()):
            _set_item_interactive(root.child(index))
        if enabled:
            self._update_button_states()
        else:
            for btn in (
                self.btn_delete,
                self.btn_indent,
                self.btn_outdent,
                self.btn_move_up,
                self.btn_move_down,
            ):
                btn.setEnabled(False)

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, _column: int) -> None:
        if not self._is_interactive:
            if self._item_name_changed(item):
                self._restore_item_name(item)
            return
        if not self._validate_item_name(item):
            return
        if self._item_name_changed(item):
            item.setData(0, self._VALID_NAME_ROLE, item.text(0).strip())
            self._schedule_live_save()

    def _on_ok(self) -> None:
        self.accept()

    def _schedule_live_save(self) -> None:
        self._save_controller.schedule()

    def flush_pending_save(self) -> bool:
        return self._save_controller.flush()

    def has_saved_changes(self) -> bool:
        return self._has_saved_changes

    def _save_pending(self) -> bool:
        return self.flush_pending_save()

    def done(self, result: int) -> None:
        if self._save_in_progress:
            self._requested_done_result = result
            return
        if self._discards_refused_change(result) or (
            not self._is_interactive and result == QtWidgets.QDialog.DialogCode.Rejected
        ):
            self._save_controller.cancel()
        if not self.flush_pending_save():
            return
        if self._save_in_progress:
            self._requested_done_result = result
            return
        if self._save_was_refused and self._save_controller.pending:
            return
        QtWidgets.QDialog.done(self, result)

    def _discards_refused_change(self, result: int | None) -> bool:
        return (
            self._save_was_refused and result == QtWidgets.QDialog.DialogCode.Rejected
        )

    def _keep_refused_change(self) -> None:
        self._save_was_refused = True
        self._restore_deleted_areas()

    def cleanup(self) -> None:
        if not self._save_in_progress:
            self.flush_pending_save()
        self._used_uids_fn = None
        super().cleanup()

    def _on_new(self) -> None:
        if not self._is_interactive:
            return
        uid = f"new_{self._new_counter}"
        self._new_counter += 1
        self._new_uids.add(uid)
        item = self._make_item(uid, "")
        selected = self._single_selected()
        if selected:
            parent, idx, _ = self._item_position(selected)
            self._insert_item(parent, idx + 1, item)
        else:
            self.tree.addTopLevelItem(item)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        self.tree.editItem(item, 0)
        self._update_button_states()

    def _on_delete(self) -> None:
        if not self._is_interactive:
            return
        items = self._selected_in_tree_order()
        if not items:
            return
        if self._used_uids_fn is not None:
            try:
                self._used_uids = {str(value) for value in self._used_uids_fn()}
            except Exception as exc:
                show_warning(
                    self,
                    AREAS_DIALOG_TITLE_DELETE_BID_AREA,
                    AREAS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_AREA_USAGE,
                    exc,
                )
                return
        pairs = [
            (item.text(0) or AREAS_DIALOG_ITEM_EMPTY, item.data(0, self._UID_ROLE))
            for item in items
        ]
        used_by = {
            str(uid): AREAS_DIALOG_LABEL_SUB_AREAS
            for item, (_name, uid) in zip(items, pairs, strict=False)
            if item.childCount()
        } | dict.fromkeys(self._used_uids, BULK_WRITE_HELPERS_LABEL_TAKEOFFS)
        if not confirm_all_or_nothing_delete(
            self,
            AREAS_DIALOG_TITLE_DELETE_BID_AREA,
            pairs,
            set(used_by),
            used_by=used_by,
        ):
            return
        next_item = self._item_after_removal(items)
        stored_uids = [uid for _name, uid in pairs if not str(uid).startswith("new_")]
        self._deleted_uids.extend(stored_uids)
        for item in items:
            self._removed_items.append(
                (item.parent(), self._take_item(item), item, bool(stored_uids))
            )
        self.tree.clearSelection()
        if next_item is not None:
            self.tree.setCurrentItem(next_item)
        self._update_button_states()
        self._schedule_live_save()

    def _selected_in_tree_order(self) -> list[QtWidgets.QTreeWidgetItem]:
        ordered = []
        iterator = QtWidgets.QTreeWidgetItemIterator(
            self.tree, QtWidgets.QTreeWidgetItemIterator.IteratorFlag.Selected
        )
        while iterator.value():
            ordered.append(iterator.value())
            iterator += 1
        return ordered

    def _item_after_removal(
        self, removed: list[QtWidgets.QTreeWidgetItem]
    ) -> QtWidgets.QTreeWidgetItem | None:
        removed_ids = {id(item) for item in removed}
        for step in (self.tree.itemBelow, self.tree.itemAbove):
            candidate = step(removed[-1])
            while candidate is not None and id(candidate) in removed_ids:
                candidate = step(candidate)
            if candidate is not None:
                return candidate
        return None

    def _restore_deleted_areas(self) -> None:
        if not self._deleted_uids:
            return
        for parent, index, item, _is_stored_deletion in reversed(self._removed_items):
            shown_parent = (
                parent if parent is not None and parent.treeWidget() else None
            )
            count = (
                shown_parent.childCount()
                if shown_parent
                else self.tree.topLevelItemCount()
            )
            self._insert_item(shown_parent, min(index, count), item)
        for _parent, _index, item, is_stored_deletion in self._removed_items:
            if not is_stored_deletion and not item.childCount():
                self._take_item(item)
        self._removed_items.clear()
        self._deleted_uids.clear()

    def _on_indent(self) -> None:
        if not self._is_interactive:
            return
        item = self._single_selected()
        if not item:
            return
        parent, idx, _ = self._item_position(item)
        if idx == 0:
            return
        new_parent = self._sibling_at(parent, idx - 1)
        if self._is_unnamed_new_area(new_parent):
            show_warning(
                self,
                AREAS_DIALOG_TITLE_BID_AREAS,
                AREAS_DIALOG_MESSAGE_ENTER_A_NAME_FOR_THE_NEW_AREA,
                validation=True,
            )
            return
        self._take_item(item)
        new_parent.addChild(item)
        new_parent.setExpanded(True)
        self.tree.setCurrentItem(item)
        self._update_button_states()
        self._schedule_live_save()

    def _on_outdent(self) -> None:
        if not self._is_interactive:
            return
        item = self._single_selected()
        if not item:
            return
        parent = item.parent()
        if not parent:
            return
        grandparent, parent_idx, _ = self._item_position(parent)
        parent.takeChild(parent.indexOfChild(item))
        self._insert_item(grandparent, parent_idx + 1, item)
        self.tree.setCurrentItem(item)
        self._update_button_states()
        self._schedule_live_save()

    def _move(self, direction: int) -> None:
        if not self._is_interactive:
            return
        item = self._single_selected()
        if not item:
            return
        parent, idx, count = self._item_position(item)
        target = idx + direction
        if not 0 <= target < count:
            return
        self._take_item(item)
        self._insert_item(parent, target, item)
        self.tree.setCurrentItem(item)
        self._update_button_states()
        self._schedule_live_save()

    def _on_move_up(self) -> None:
        self._move(-1)

    def _on_move_down(self) -> None:
        self._move(1)

    def _live_save(self) -> bool:
        if not self._is_interactive:
            return False
        if self._save_fn is None and self._save_async_fn is None:
            return True
        if not self._validate_changed_area_names_for_save():
            return False
        new_areas, updated_areas = self._collect_area_changes()
        if not (new_areas or updated_areas or self._deleted_uids):
            return True
        changeset = BidAreaChangeset(
            new=new_areas,
            updated=updated_areas,
            deleted_uids=list(self._deleted_uids),
        )
        if self._save_async_fn is not None:
            return self._start_async_area_save(changeset, new_areas)
        return self._save_area_changeset(changeset, new_areas)

    def _collect_area_changes(self) -> tuple[list[BidArea], list[BidArea]]:
        new_areas: list[BidArea] = []
        updated_areas: list[BidArea] = []

        def _traverse(
            item: QtWidgets.QTreeWidgetItem, parent_uid: str, index: int, sequence: int
        ) -> None:
            uid = item.data(0, self._UID_ROLE)
            name = item.text(0).strip()
            if self._is_unnamed_new_area(item):
                return
            area = BidArea(
                uid=uid,
                bid_uid=self._bid_ref.bid_uid if self._bid_ref else "",
                parent_uid=parent_uid,
                name=name,
                sequence=sequence,
            )
            if uid in self._new_uids:
                new_areas.append(area)
            elif self._saved_area_state.get(str(uid)) != _SavedArea(
                parent_uid, name, index, sequence
            ):
                updated_areas.append(area)
            _traverse_level(item, uid)

        def _traverse_level(parent: QtWidgets.QTreeWidgetItem, parent_uid: str) -> None:
            for index, sequence in enumerate(self._level_sequences(parent, parent_uid)):
                _traverse(parent.child(index), parent_uid, index, sequence)

        _traverse_level(self.tree.invisibleRootItem(), "")
        return new_areas, updated_areas

    def _start_async_area_save(
        self, changeset: BidAreaChangeset, new_areas: list[BidArea]
    ) -> bool:
        self._save_in_progress = True
        self._apply_interactivity()

        def completed(success: bool, uid_map=None) -> None:
            if not isValid(self):
                return
            self._save_in_progress = False
            if success and self._apply_saved_result(
                new_areas,
                uid_map if isinstance(uid_map, dict) else {},
                refresh_failed=False,
            ):
                requested_result = self._requested_done_result
                self._requested_done_result = None
                self._apply_interactivity()
                if requested_result is not None:
                    QtWidgets.QDialog.done(self, requested_result)
                return
            requested_result = self._requested_done_result
            discards = self._discards_refused_change(requested_result)
            self._requested_done_result = None
            self._keep_refused_change()
            self._apply_interactivity()
            self._save_controller.mark_pending()
            if discards:
                self.done(requested_result)

        try:
            started = self._save_async_fn(changeset, completed)
        except Exception as exc:
            self._save_in_progress = False
            self._keep_refused_change()
            self._apply_interactivity()
            self._save_controller.mark_pending()
            show_warning(
                self,
                AREAS_DIALOG_TITLE_BID_AREAS,
                user_failure_message(
                    exc, MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE
                ),
                exc,
            )
            return False
        if not started:
            self._save_in_progress = False
            self._keep_refused_change()
            self._apply_interactivity()
            self._save_controller.mark_pending()
            return False
        return True

    def _save_area_changeset(
        self, changeset: BidAreaChangeset, new_areas: list[BidArea]
    ) -> bool:
        try:
            result = self._save_fn(changeset)
        except Exception as exc:
            self._keep_refused_change()
            show_warning(
                self, AREAS_DIALOG_TITLE_BID_AREAS, save_failure_message(exc), exc
            )
            if is_uncertain_save(exc):
                self.reject()
            return False
        if not save_result_succeeded(result):
            self._keep_refused_change()
            reason = (
                result.user_message if isinstance(result, WriteReloadResult) else ""
            )
            show_warning(
                self,
                AREAS_DIALOG_TITLE_BID_AREAS,
                LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED.format(
                    reason=reason
                    or UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED
                ),
            )
            return False
        uid_map = save_result_mapping(result)
        return self._apply_saved_result(
            new_areas,
            uid_map,
            refresh_failed=save_result_refresh_failed(result),
        )

    def _apply_saved_result(
        self,
        new_areas: list[BidArea],
        uid_map: dict[str, str],
        *,
        refresh_failed: bool,
    ) -> bool:
        missing_new_uids = [area.uid for area in new_areas if area.uid not in uid_map]
        if missing_new_uids:
            return False
        self._deleted_uids.clear()
        self._removed_items.clear()
        if uid_map:
            self.tree.blockSignals(True)
            try:
                self._apply_uid_map(self.tree.invisibleRootItem(), uid_map)
            finally:
                self.tree.blockSignals(False)
            self._on_uid_map_applied(uid_map)
        if self._on_saved_fn and not refresh_failed:
            self._on_saved_fn()
        self._mark_saved_names()
        self._mark_saved_state()
        self._has_saved_changes = True
        self._save_was_refused = False
        return True

    def _on_uid_map_applied(self, _uid_map: dict[str, str]) -> None:
        pass

    def _apply_uid_map(
        self, parent_item: QtWidgets.QTreeWidgetItem, uid_map: dict[str, str]
    ) -> None:
        for i in range(parent_item.childCount()):
            item = parent_item.child(i)
            old_uid = str(item.data(0, self._UID_ROLE))
            if old_uid in uid_map:
                item.setData(0, self._UID_ROLE, uid_map[old_uid])
                self._new_uids.discard(old_uid)
            self._apply_uid_map(item, uid_map)

    def _on_cleanup(self) -> None:
        self._save_controller.cleanup()
        self._initial_areas.clear()
        self._new_uids.clear()
        self._removed_items.clear()
        self._saved_area_state.clear()
        self._save_async_fn = None


class BidAreaPickerDialog(BidAreasDialog):
    def __init__(
        self,
        icon_provider,
        workspace_state_model,
        parent: QtWidgets.QWidget | None = None,
        bid_areas: list[BidArea] | None = None,
        save_fn: Callable[[dict], dict | None] | None = None,
        used_uids: set[str] | None = None,
        on_saved_fn: Callable | None = None,
        bid_ref: BidRef | None = None,
        *,
        save_async_fn=None,
        used_uids_fn: Callable[[], set[str]] | None = None,
    ):
        self._selected_uid: str | None = None
        super().__init__(
            icon_provider=icon_provider,
            workspace_state_model=workspace_state_model,
            parent=parent,
            bid_areas=bid_areas,
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=save_fn,
                save_async_fn=save_async_fn,
                on_saved_fn=on_saved_fn,
            ),
            used_uids=used_uids,
            used_uids_fn=used_uids_fn,
            bid_ref=bid_ref,
        )

    def _build_action_buttons(self, btn_layout: QtWidgets.QVBoxLayout) -> None:
        self.btn_select = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_SELECT)
        self.btn_select.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_select.setDefault(True)
        self.btn_select.setEnabled(False)
        self.btn_select.clicked.connect(self._on_select)
        btn_layout.addWidget(self.btn_select)
        self.btn_cancel = QtWidgets.QPushButton(AREAS_DIALOG_BUTTON_CANCEL)
        self.btn_cancel.setFixedWidth(BID_AREAS_BUTTON_WIDTH)
        self.btn_cancel.clicked.connect(self.reject)
        btn_layout.addWidget(self.btn_cancel)
        btn_layout.addSpacing(RELAXED_SPACING)

    def _update_button_states(self) -> None:
        super()._update_button_states()
        self.btn_select.setEnabled(
            self._is_interactive and self._single_selected() is not None
        )

    def _apply_interactivity(self) -> None:
        self._is_interactive = (
            self._interactive_requested
            and self._has_license
            and not self._save_in_progress
        )
        self.btn_select.setEnabled(
            self._is_interactive and self._single_selected() is not None
        )
        self._set_controls_interactive(self._is_interactive)
        if self._is_interactive and self._save_controller.pending:
            self._save_controller.schedule()

    def _on_select(self) -> None:
        if not self._is_interactive:
            return
        item = self._single_selected()
        if item:
            self._selected_uid = item.data(0, self._UID_ROLE)
        self.accept()

    def get_selected_uid(self) -> str | None:
        return self._selected_uid

    def _on_uid_map_applied(self, uid_map: dict[str, str]) -> None:
        if self._selected_uid in uid_map:
            self._selected_uid = uid_map[self._selected_uid]
