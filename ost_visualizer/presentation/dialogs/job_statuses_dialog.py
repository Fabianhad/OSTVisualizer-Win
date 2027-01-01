from dataclasses import dataclass

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.events.app_events import AppEvents
from ...domain.entities.cover_sheet import JobStatus
from ..config import (
    JOB_STATUSES_BUTTON_WIDTH,
    JOB_STATUSES_WINDOW_HEIGHT,
    JOB_STATUSES_WINDOW_WIDTH,
    NO_MARGINS,
    RELAXED_SPACING,
)
from ..dtos.picker_dialog_result_dto import PickerDialogResult
from ..texts import (
    EMPLOYEES_DIALOG_LABEL_BIDS,
    JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN,
    JOB_STATUSES_DIALOG_BUTTON_MOVE_UP,
    JOB_STATUSES_DIALOG_BUTTON_OK,
    JOB_STATUSES_DIALOG_BUTTON_SELECT,
    JOB_STATUSES_DIALOG_HEADER_DESCRIPTION,
    JOB_STATUSES_DIALOG_HEADER_LOCK_PROJECT,
    JOB_STATUSES_DIALOG_TITLE_DELETE_JOB_STATUS,
    JOB_STATUSES_DIALOG_TITLE_JOB_STATUSES,
)
from ..utils.dialog import (
    BasePickerDialog,
    ItemRecord,
    close_without_unsaved_changes,
    closed_by_cancel_key,
)
from ..utils.persistent_header import PersistentHeaderController
from ..utils.tree_widget import set_tree_item_row_height
from ..utils.windows import PersistentDialogWindowState

_DIALOG_WINDOW_STATE_KEY = "job_statuses"


class _StatusRecord(ItemRecord):
    locked: bool
    sequence: int


@dataclass(frozen=True)
class JobStatusesDialogCallbacks:
    save_fn: object = None
    save_async_fn: object = None
    used_uids_fn: object = None
    reload_fn: object = None
    event_bus: object = None
    database_id: str = ""


_NO_CALLBACKS = JobStatusesDialogCallbacks()


class JobStatusesDialog(BasePickerDialog):
    _window_title = JOB_STATUSES_DIALOG_TITLE_JOB_STATUSES
    _button_width = JOB_STATUSES_BUTTON_WIDTH
    _uid_col = 1
    _name_col = 1
    _edit_col = 1
    _delete_confirm_title = JOB_STATUSES_DIALOG_TITLE_DELETE_JOB_STATUS
    _used_by = EMPLOYEES_DIALOG_LABEL_BIDS

    def __init__(
        self,
        icon_provider,
        workspace_state_model,
        parent: QtWidgets.QWidget | None = None,
        *,
        job_statuses: list[JobStatus] | None = None,
        selected_uid: str = "",
        used_job_status_uids: set[str] | None = None,
        initial_name: str | None = None,
        menu_mode: bool = False,
        callbacks: JobStatusesDialogCallbacks = _NO_CALLBACKS,
    ):
        self._event_bus = callbacks.event_bus
        self._database_id = callbacks.database_id
        self._reload_fn = callbacks.reload_fn
        items = [self._stored_record(js) for js in job_statuses or []]
        super().__init__(
            icon_provider,
            parent,
            items=items,
            selected_uid=selected_uid,
            used_uids=used_job_status_uids,
            used_uids_fn=callbacks.used_uids_fn,
            initial_name=initial_name,
            save_fn=callbacks.save_fn,
            save_async_fn=callbacks.save_async_fn,
            accept_button_text=(
                JOB_STATUSES_DIALOG_BUTTON_OK
                if menu_mode
                else JOB_STATUSES_DIALOG_BUTTON_SELECT
            ),
            show_cancel_button=not menu_mode,
            accept_requires_selection=not menu_mode,
        )
        self._menu_mode = menu_mode
        self._stored_rows = self._rows_of(job_statuses or [])
        self._header_controller = PersistentHeaderController(
            self.tree,
            "job_statuses",
            ("locked", "description"),
            workspace_state_model,
            sorting=False,
            movable=True,
        )
        self._window_state = PersistentDialogWindowState(
            self,
            workspace_state_model,
            _DIALOG_WINDOW_STATE_KEY,
            QtCore.QSize(JOB_STATUSES_WINDOW_WIDTH, JOB_STATUSES_WINDOW_HEIGHT),
        )
        if callbacks.event_bus is not None:
            callback = self._on_master_data_changed
            callbacks.event_bus.subscribe(
                AppEvents.REMOTE_MASTER_DATA_CHANGED, callback
            )
            self.destroyed.connect(
                lambda: callbacks.event_bus.unsubscribe(
                    AppEvents.REMOTE_MASTER_DATA_CHANGED, callback
                )
            )

    @staticmethod
    def _stored_record(status: JobStatus) -> _StatusRecord:
        return {
            "uid": status.uid,
            "name": status.name,
            "locked": status.locked,
            "sequence": status.sequence,
            "is_new": False,
        }

    @staticmethod
    def _rows_of(job_statuses: list[JobStatus]) -> list[tuple[str, str, bool]]:
        return [(js.uid, js.name, js.locked) for js in job_statuses]

    def _on_master_data_changed(self, database_id: str = "", families=()) -> None:
        if (
            not isValid(self)
            or database_id != self._database_id
            or "job_statuses" not in families
        ):
            return
        job_statuses = self._reload_fn()
        if job_statuses is not None:
            self.refresh_job_statuses(job_statuses)

    def _shown_uids(self) -> list[str]:
        return [
            self.tree.topLevelItem(i).data(1, self._UID_ROLE)
            for i in range(self.tree.topLevelItemCount())
        ]

    def refresh_job_statuses(self, job_statuses: list[JobStatus]) -> None:
        if self._save_done:
            return
        shown = self._shown_uids()
        rows = {uid: self.tree.topLevelItem(i) for i, uid in enumerate(shown)}
        new_uids = [s["uid"] for s in self._items if s["is_new"]]
        opened = {uid: (name, locked) for uid, name, locked in self._stored_rows}
        stored = {js.uid: js for js in job_statuses}
        order_changed = shown != [uid for uid in opened if uid in rows] + new_uids
        current = self.tree.currentItem()
        current_uid = current.data(1, self._UID_ROLE) if current else None
        selected_uids = {
            item.data(1, self._UID_ROLE) for item in self.tree.selectedItems()
        }
        blocker = QtCore.QSignalBlocker(self.tree)
        for uid, item in rows.items():
            if uid not in stored and uid not in new_uids:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
        self._items = [s for s in self._items if s["is_new"] or s["uid"] in stored]
        for uid, js in stored.items():
            record = self._record_by_uid(uid)
            if record is None:
                record = self._stored_record(js)
                self._items.append(record)
                rows[uid] = self._add_tree_item(record)
                continue
            name, locked = opened[uid]
            if record["name"] == name != js.name:
                record["name"] = js.name
                rows[uid].setText(1, js.name)
            if record["locked"] == locked != js.locked:
                record["locked"] = js.locked
                self._install_lock_checkbox(rows[uid], record)
        if not order_changed:
            for place, uid in enumerate([*stored, *new_uids]):
                item = rows[uid]
                if self.tree.topLevelItem(place) is not item:
                    self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
                    self.tree.insertTopLevelItem(place, item)
                    self._install_lock_checkbox(item, self._record_by_uid(uid))
        self._stored_rows = self._rows_of(job_statuses)
        if self.tree.currentItem() is not rows.get(current_uid):
            self.tree.setCurrentItem(
                rows[current_uid] if self._record_by_uid(current_uid) else None
            )
        for uid in self._shown_uids():
            rows[uid].setSelected(uid in selected_uids)
        if not self._interactive:
            self._set_extra_interactive(False)
        del blocker
        self._on_find_changed(self.edit_find.text())

    def _on_cleanup(self) -> None:
        if self._event_bus is not None:
            self._event_bus.unsubscribe(
                AppEvents.REMOTE_MASTER_DATA_CHANGED, self._on_master_data_changed
            )
            self._event_bus = None
        self._reload_fn = None
        super()._on_cleanup()

    def _configure_tree(self) -> None:
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(
            [
                JOB_STATUSES_DIALOG_HEADER_LOCK_PROJECT,
                JOB_STATUSES_DIALOG_HEADER_DESCRIPTION,
            ]
        )
        header = self.tree.header()
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.resizeSection(1, 300)
        header.resizeSection(0, 110)

    def _add_tree_item(self, record: _StatusRecord) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem(["", record["name"]])
        set_tree_item_row_height(item, self.tree.columnCount())
        item.setData(1, self._UID_ROLE, record["uid"])
        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        self.tree.addTopLevelItem(item)
        self._install_lock_checkbox(item, record)
        return item

    def _install_lock_checkbox(
        self, item: QtWidgets.QTreeWidgetItem, record: _StatusRecord
    ) -> None:
        checkbox = QtWidgets.QCheckBox()
        checkbox.setChecked(record["locked"])
        checkbox.setEnabled(self._interactive)
        checkbox.clicked.connect(
            lambda checked, uid=record["uid"]: self._on_lock_changed(uid, checked)
        )
        container = QtWidgets.QWidget(self.tree)
        container_layout = QtWidgets.QHBoxLayout(container)
        container_layout.setContentsMargins(*NO_MARGINS)
        container_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        container_layout.addWidget(checkbox)
        self.tree.setItemWidget(item, 0, container)

    def _make_new_record(self, uid: str, name: str) -> _StatusRecord:
        return {
            "uid": uid,
            "name": name,
            "locked": False,
            "sequence": len(self._items) + 1,
            "is_new": True,
        }

    def _record_by_uid(self, uid: str) -> _StatusRecord | None:
        for status in self._items:
            if status["uid"] == uid:
                return status
        return None

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        uid = item.data(1, self._UID_ROLE)
        status = self._record_by_uid(uid)
        if not status:
            return
        if column == 1:
            status["name"] = item.text(1)

    def _on_lock_changed(self, uid: str, checked: bool) -> None:
        status = self._record_by_uid(uid)
        if status:
            status["locked"] = checked

    def _build_extra_buttons(self, layout: QtWidgets.QVBoxLayout) -> None:
        layout.addSpacing(RELAXED_SPACING)
        self.btn_move_up = QtWidgets.QPushButton(JOB_STATUSES_DIALOG_BUTTON_MOVE_UP)
        self.btn_move_up.setFixedWidth(self._button_width)
        self.btn_move_up.setEnabled(False)
        self.btn_move_up.clicked.connect(self._on_move_up)
        layout.addWidget(self.btn_move_up)
        self.btn_move_down = QtWidgets.QPushButton(JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN)
        self.btn_move_down.setFixedWidth(self._button_width)
        self.btn_move_down.setEnabled(False)
        self.btn_move_down.clicked.connect(self._on_move_down)
        layout.addWidget(self.btn_move_down)

    def _visible_indices(self) -> list[int]:
        return [
            i
            for i in range(self.tree.topLevelItemCount())
            if not self.tree.topLevelItem(i).isHidden()
        ]

    def _update_extra_button_states(self, visible_selected) -> None:
        if len(visible_selected) == 1:
            idx = self.tree.indexOfTopLevelItem(visible_selected[0])
            visible = self._visible_indices()
            try:
                pos = visible.index(idx)
            except ValueError:
                pos = -1
            self.btn_move_up.setEnabled(pos > 0)
            self.btn_move_down.setEnabled(0 <= pos < len(visible) - 1)
        else:
            self.btn_move_up.setEnabled(False)
            self.btn_move_down.setEnabled(False)

    def _set_extra_interactive(self, enabled: bool) -> None:
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            flags = item.flags()
            if enabled:
                flags |= QtCore.Qt.ItemFlag.ItemIsEditable
            else:
                flags &= ~QtCore.Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
            container = self.tree.itemWidget(item, 0)
            checkbox = container.findChild(QtWidgets.QCheckBox) if container else None
            if checkbox:
                checkbox.setEnabled(enabled)
        if not enabled:
            self.btn_move_up.setEnabled(False)
            self.btn_move_down.setEnabled(False)

    def _move(self, direction: int) -> None:
        visible_selected = [i for i in self.tree.selectedItems() if not i.isHidden()]
        if len(visible_selected) != 1:
            return
        selected = visible_selected[0]
        idx = self.tree.indexOfTopLevelItem(selected)
        visible = self._visible_indices()
        try:
            pos = visible.index(idx)
        except ValueError:
            return
        target = pos + direction
        if not 0 <= target < len(visible):
            return
        uid = selected.data(1, self._UID_ROLE)
        status = self._record_by_uid(uid)
        self.tree.takeTopLevelItem(idx)
        self.tree.insertTopLevelItem(visible[target], selected)
        if status:
            self._install_lock_checkbox(selected, status)
        self.tree.setCurrentItem(selected)
        self._update_button_states()

    def _on_move_up(self) -> None:
        self._move(-1)

    def _on_move_down(self) -> None:
        self._move(1)

    def _sync_sequences(self) -> None:
        for i in range(self.tree.topLevelItemCount()):
            uid = self.tree.topLevelItem(i).data(1, self._UID_ROLE)
            status = self._record_by_uid(uid)
            if status:
                status["sequence"] = i + 1

    def _pre_save(self) -> None:
        self._sync_sequences()

    def _has_unsaved_changes(self) -> bool:
        if any(s["is_new"] and s["name"].strip() for s in self._items):
            return True
        self._sync_sequences()
        shown = [
            (s["uid"], s["name"], s["locked"])
            for s in sorted(self._items, key=lambda s: s["sequence"])
            if not s["is_new"]
        ]
        shown_uids = {row[0] for row in shown}
        return shown != [row for row in self._stored_rows if row[0] in shown_uids]

    def keyPressEvent(self, event) -> None:
        if not (self._menu_mode and closed_by_cancel_key(self, event)):
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        if self._menu_mode and self.isVisible() and not self._operation_pending:
            self.setFocus()
            if self._has_unsaved_changes() and not close_without_unsaved_changes(
                self, self.btn_select, event
            ):
                return
        super().closeEvent(event)

    def get_result(self) -> PickerDialogResult[JobStatus]:
        self._sync_sequences()
        ordered = sorted(self._items, key=lambda s: s["sequence"])
        all_statuses = [
            JobStatus(
                uid=s["uid"],
                name=s["name"],
                locked=s["locked"],
                sequence=s["sequence"],
            )
            for s in ordered
        ]
        return PickerDialogResult(selected_uid=self._selected_uid, items=all_statuses)
