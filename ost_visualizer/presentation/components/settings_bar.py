import logging
from collections.abc import Callable
from dataclasses import dataclass

from PySide6 import QtWidgets
from PySide6.QtCore import Qt, Signal
from shiboken6 import isValid

from ...application.dtos.write_reload_result import WriteReloadResult
from ...application.events.app_events import AppEvents
from ...domain.entities.identity_refs import BidRef
from ..components.area_combo import AreaComboBox
from ..components.resizable_combo import ResizableComboBox
from ..config import (
    COMPACT_MARGINS,
    COMPACT_SPACING,
    NO_MARGINS,
    VIEWER_AREA_COMBO_WIDTH,
    VIEWER_SCALE_COMBO_WIDTH,
    VIEWER_VERTICAL_COMBO_WIDTH,
)
from ..dialogs.areas_dialog import BidAreaPickerDialog
from ..managers.ui_access_manager import Feature
from ..texts import (
    SCALE_TOOLTIP,
    SETTINGS_BAR_CHOICE_CUSTOM_SCALE,
    SETTINGS_BAR_LABEL_AREA,
    SETTINGS_BAR_MESSAGE_THE_AREAS_WERE_SAVED_BUT_COULD,
    SETTINGS_BAR_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
    SETTINGS_BAR_TITLE_BID_AREAS,
    SETTINGS_BAR_TITLE_BID_AREAS_UNAVAILABLE,
    SETTINGS_BAR_TOOLTIP_AREA,
)
from ..utils.button_policy import apply_no_highlight_button_policy
from ..utils.dialog import save_result_mapping, save_result_succeeded
from ..utils.lock_refusal import locked_bid_save_message, locked_bid_save_result
from ..utils.messagebox import show_warning
from ..utils.ost_blocking import exec_with_ost_blocking
from ..utils.qt_lifecycle import delete_later_if_valid
from ..utils.scales import ALL_SCALES, format_custom_scale

_SCALE_MATCH_TOLERANCE = 1e-9


logger = logging.getLogger(__name__)
_DEFAULT_AREA_UID = "0"
_CUSTOM_SCALE_DATA = "__custom_scale__"
_DROPDOWN_KEY_SCALE = "main_scale"
_DROPDOWN_KEY_AREA = "main_area"


@dataclass(frozen=True)
class SettingsBarAreaCallbacks:
    load_areas_fn: Callable | None = None
    load_areas_to_edit_fn: Callable | None = None
    save_areas_fn: Callable | None = None
    save_areas_async_fn: Callable | None = None
    uses_async_areas_fn: Callable[[str], bool] | None = None
    used_area_uids_fn: Callable[[], set[str]] | None = None


_NO_AREA_CALLBACKS = SettingsBarAreaCallbacks()


@dataclass
class _AreaPickerSession:
    bid_ref: BidRef
    area_projection_revision: int
    refreshed_areas: list | None = None
    refresh_failed: bool = False
    areas_projected: bool = False


class SettingsBar(QtWidgets.QWidget):
    scale_change_requested = Signal(str, str, float, float)
    custom_scale_requested = Signal(str, str)
    area_change_requested = Signal(str, str, str)
    dropdown_size_changed = Signal()
    presentation_state_changed = Signal()

    def __init__(
        self,
        icon_provider,
        event_bus,
        refresh_areas_fn: Callable,
        ui_access_manager,
        workspace_state_model,
        parent=None,
        *,
        get_page_fn: Callable,
        area_callbacks: SettingsBarAreaCallbacks = _NO_AREA_CALLBACKS,
    ):
        super().__init__(parent)
        self._icon_provider = icon_provider
        self._event_bus = event_bus
        self._access = ui_access_manager
        self._workspace_state_model = workspace_state_model
        self._get_page_fn = get_page_fn
        self._load_areas_fn = area_callbacks.load_areas_fn
        self._load_areas_to_edit_fn = area_callbacks.load_areas_to_edit_fn
        self._used_area_uids_fn = area_callbacks.used_area_uids_fn
        self._save_areas_fn = area_callbacks.save_areas_fn
        self._save_areas_async_fn = area_callbacks.save_areas_async_fn
        self._uses_async_areas_fn = area_callbacks.uses_async_areas_fn
        self._refresh_areas_fn = refresh_areas_fn
        self._bid_ref: BidRef | None = None
        self._page_uid: str | None = None
        self._interactive: bool = False
        self.is_unread = False
        self._bid_areas_in_use: set | None = None
        self._page_areas_in_use: set | None = None
        self._area_projection_revision = 0
        self._current_scale_index: int = -1
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(*NO_MARGINS)
        layout.setSpacing(COMPACT_SPACING)
        layout.addSpacing(COMPACT_MARGINS[0])
        self.scale_combo = ResizableComboBox()
        self.scale_combo.setFixedWidth(VIEWER_SCALE_COMBO_WIDTH)
        self.scale_combo.setEnabled(False)
        self.scale_combo.setToolTip(SCALE_TOOLTIP)
        for sf1, sf2, label in ALL_SCALES:
            self.scale_combo.addItem(label, (sf1, sf2))
        self._custom_scale_index = self.scale_combo.count()
        self.scale_combo.addItem(SETTINGS_BAR_CHOICE_CUSTOM_SCALE, _CUSTOM_SCALE_DATA)
        self.scale_combo.setCurrentIndex(-1)
        self.scale_combo.activated.connect(self._on_scale_activated)
        self.scale_combo.popup_size_changed.connect(self.dropdown_size_changed)
        layout.addWidget(self.scale_combo)
        layout.addWidget(QtWidgets.QLabel(SETTINGS_BAR_LABEL_AREA))
        self.area_combo = AreaComboBox()
        self.area_combo.setFixedWidth(VIEWER_AREA_COMBO_WIDTH)
        self.area_combo.setEnabled(False)
        self.area_combo.setToolTip(SETTINGS_BAR_TOOLTIP_AREA)
        self.area_combo.area_activated.connect(self._on_area_activated)
        self.area_combo.popup_size_changed.connect(self.dropdown_size_changed)
        layout.addWidget(self.area_combo)
        self.area_browse_btn = QtWidgets.QPushButton("...")
        apply_no_highlight_button_policy(self.area_browse_btn)
        self.area_browse_btn.setFixedWidth(24)
        self.area_browse_btn.setEnabled(False)
        self.area_browse_btn.clicked.connect(self._on_area_browse)
        layout.addWidget(self.area_browse_btn)
        self._layout = layout

    def set_orientation(self, orientation: Qt.Orientation) -> None:
        vertical = orientation == Qt.Orientation.Vertical
        self._layout.setDirection(
            QtWidgets.QBoxLayout.Direction.TopToBottom
            if vertical
            else QtWidgets.QBoxLayout.Direction.LeftToRight
        )
        self.scale_combo.setFixedWidth(
            VIEWER_VERTICAL_COMBO_WIDTH if vertical else VIEWER_SCALE_COMBO_WIDTH
        )
        self.area_combo.setFixedWidth(
            VIEWER_VERTICAL_COMBO_WIDTH if vertical else VIEWER_AREA_COMBO_WIDTH
        )

    def load_bid_areas(
        self,
        bid_ref: BidRef,
        areas: list | None = None,
        areas_with_takeoff: set[str] | None = None,
        selected_uid: str | None = None,
    ) -> None:
        self._area_projection_revision += 1
        self._bid_ref = bid_ref
        self._bid_areas_in_use = (
            set(areas_with_takeoff) if areas_with_takeoff is not None else None
        )
        if areas is None:
            areas = (
                self._load_areas_fn(bid_ref.file_path, bid_ref.bid_uid)
                if self._load_areas_fn
                else []
            )
        if areas is None:
            self._show_areas_unread()
            return
        self.is_unread = False
        signals_were_blocked = self.area_combo.blockSignals(True)
        try:
            self.area_combo.load_areas(
                areas,
                areas_with_takeoff=self._bid_areas_in_use,
                selected_uid=selected_uid,
            )
        finally:
            self.area_combo.blockSignals(signals_were_blocked)
        if self._interactive and self._page_uid:
            self._sync_interactive_controls()
        self.presentation_state_changed.emit()

    def _show_areas_unread(self) -> None:
        self.is_unread = True
        signals_were_blocked = self.area_combo.blockSignals(True)
        try:
            self.area_combo.show_unread()
        finally:
            self.area_combo.blockSignals(signals_were_blocked)
        self.area_combo.setEnabled(False)
        self.area_browse_btn.setEnabled(False)
        self.presentation_state_changed.emit()

    def update_bold_states(self, areas_with_takeoff: set) -> None:
        self.area_combo.update_bold_states(areas_with_takeoff)
        self.presentation_state_changed.emit()

    def update_area_usage(
        self,
        bid_areas_with_takeoff: set[str] | None = None,
        page_areas_with_takeoff: set[str] | None = None,
    ) -> None:
        if bid_areas_with_takeoff is not None:
            self._bid_areas_in_use = set(bid_areas_with_takeoff)
        if page_areas_with_takeoff is not None:
            self._page_areas_in_use = set(page_areas_with_takeoff)
            self.update_bold_states(self._page_areas_in_use)

    def load_page(
        self,
        page_uid: str,
        sf1: float,
        sf2: float,
        selected_area_uid: str | None,
        areas_with_takeoff: set | None = None,
    ) -> None:
        self._page_uid = page_uid
        signals_were_blocked = self.scale_combo.blockSignals(True)
        try:
            self.scale_combo.setItemText(
                self._custom_scale_index, SETTINGS_BAR_CHOICE_CUSTOM_SCALE
            )
            scale_idx = self._predefined_scale_index(sf1, sf2)
            if scale_idx < 0:
                custom_label = format_custom_scale(sf1, sf2)
                if custom_label:
                    self.scale_combo.setItemText(self._custom_scale_index, custom_label)
                    scale_idx = self._custom_scale_index
            self._current_scale_index = scale_idx
            self.scale_combo.setCurrentIndex(scale_idx)
        finally:
            self.scale_combo.blockSignals(signals_were_blocked)
        signals_were_blocked = self.area_combo.blockSignals(True)
        try:
            self.area_combo.set_current_area_uid(selected_area_uid or "")
            if areas_with_takeoff is not None:
                self._page_areas_in_use = set(areas_with_takeoff)
                self.area_combo.update_bold_states(self._page_areas_in_use)
        finally:
            self.area_combo.blockSignals(signals_were_blocked)
        if self._interactive:
            self._sync_interactive_controls()
        self.presentation_state_changed.emit()

    def _predefined_scale_index(self, sf1: float, sf2: float) -> int:
        try:
            target_sf1 = float(sf1)
            target_sf2 = float(sf2)
        except (TypeError, ValueError):
            return -1
        for index in range(self._custom_scale_index):
            scale_sf1, scale_sf2 = self.scale_combo.itemData(index)
            if (
                abs(scale_sf1 - target_sf1) < _SCALE_MATCH_TOLERANCE
                and abs(scale_sf2 - target_sf2) < _SCALE_MATCH_TOLERANCE
            ):
                return index
        return -1

    def _sync_interactive_controls(self) -> None:
        self.scale_combo.setEnabled(True)
        self.area_combo.setEnabled(not self.is_unread)
        self.area_browse_btn.setEnabled(
            self._bid_ref is not None and not self.is_unread
        )

    def get_dropdown_popup_sizes(self) -> dict[str, list[int]]:
        return {
            _DROPDOWN_KEY_SCALE: self.scale_combo.get_popup_size(),
            _DROPDOWN_KEY_AREA: self.area_combo.get_popup_size(),
        }

    def set_dropdown_popup_sizes(self, sizes: dict[str, list[int]]) -> None:
        self.scale_combo.set_popup_size(sizes.get(_DROPDOWN_KEY_SCALE, []))
        self.area_combo.set_popup_size(sizes.get(_DROPDOWN_KEY_AREA, []))

    def clear_bid(self) -> None:
        self._bid_ref = None
        self.is_unread = False
        self._bid_areas_in_use = None
        area_signals_were_blocked = self.area_combo.blockSignals(True)
        try:
            self.area_combo.clear_areas()
        finally:
            self.area_combo.blockSignals(area_signals_were_blocked)
        self._clear_page_projection()
        self.presentation_state_changed.emit()

    def clear_page(self) -> None:
        self._clear_page_projection()
        self.presentation_state_changed.emit()

    def _clear_page_projection(self) -> None:
        self._page_uid = None
        self._page_areas_in_use = None
        self._current_scale_index = -1
        area_signals_were_blocked = self.area_combo.blockSignals(True)
        try:
            self.area_combo.set_current_area_uid("")
            self.area_combo.update_bold_states(set())
        finally:
            self.area_combo.blockSignals(area_signals_were_blocked)
        signals_were_blocked = self.scale_combo.blockSignals(True)
        try:
            self.scale_combo.setCurrentIndex(-1)
            self.scale_combo.setItemText(
                self._custom_scale_index, SETTINGS_BAR_CHOICE_CUSTOM_SCALE
            )
        finally:
            self.scale_combo.blockSignals(signals_were_blocked)
        for w in (self.scale_combo, self.area_combo, self.area_browse_btn):
            w.setEnabled(False)

    def set_interactive(self, enabled: bool) -> None:
        self._interactive = enabled
        if not enabled:
            for w in (self.scale_combo, self.area_combo, self.area_browse_btn):
                w.setEnabled(False)
        elif self._page_uid:
            self._sync_interactive_controls()
        self.presentation_state_changed.emit()

    def closeEvent(self, event) -> None:
        self.set_interactive(False)
        super().closeEvent(event)

    def _on_area_browse(self) -> None:
        if (
            not self._access.is_allowed(Feature.EDIT_PAGE_SETTINGS)
            or not self._bid_ref
            or not self._load_areas_to_edit_fn
        ):
            return
        bid_ref = self._bid_ref
        sync_save_fn = self._save_areas_fn
        async_save_fn = self._save_areas_async_fn
        use_async_save = async_save_fn is not None and (
            self._uses_async_areas_fn is None
            or self._uses_async_areas_fn(bid_ref.file_path)
        )
        if sync_save_fn is None and not use_async_save:
            return
        page_uid = self._page_uid
        page = self._get_page_fn(page_uid)
        if page is None:
            return
        try:
            areas = self._load_areas_to_edit_fn(bid_ref.file_path, bid_ref.bid_uid)
        except Exception as exc:
            show_warning(
                self,
                SETTINGS_BAR_TITLE_BID_AREAS_UNAVAILABLE,
                SETTINGS_BAR_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
                exc,
                context="Failed to load bid areas for picker",
            )
            return
        if areas is None:
            return
        prev_area_uid = self.area_combo.get_current_area_uid()
        session = _AreaPickerSession(bid_ref, self._area_projection_revision)
        dlg = BidAreaPickerDialog(
            icon_provider=self._icon_provider,
            parent=self,
            bid_areas=areas,
            save_fn=self._area_picker_save_fn(session, sync_save_fn),
            save_async_fn=(
                self._area_picker_save_async_fn(session, async_save_fn)
                if use_async_save
                else None
            ),
            used_uids=self._bid_areas_in_use,
            used_uids_fn=self._used_area_uids_fn,
            on_saved_fn=self._area_picker_on_saved_fn(
                session, use_async_save=use_async_save
            ),
            bid_ref=bid_ref,
            workspace_state_model=self._workspace_state_model,
        )
        dialog_current, selected_uid = self._exec_area_picker(
            dlg, bid_ref, page_uid, page
        )
        if dialog_current:
            self._apply_area_picker_selection(
                session, page_uid, prev_area_uid, selected_uid
            )

    def _area_picker_save_fn(
        self, session: _AreaPickerSession, sync_save_fn: Callable | None
    ) -> Callable | None:
        if sync_save_fn is None:
            return None
        bid_ref = session.bid_ref

        def _save_fn(changes: dict):
            if self._bid_ref != bid_ref:
                return None
            if not self._access.is_allowed(Feature.EDIT_PAGE_SETTINGS):
                return locked_bid_save_result(self._access)
            result = sync_save_fn(
                bid_ref.file_path,
                bid_ref.bid_uid,
                changes,
                publish_database_refreshed_after_write=False,
            )
            if save_result_succeeded(result):
                session.refreshed_areas = self._refresh_areas_fn(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    tuple(str(uid) for uid in changes.deleted_uids),
                )
                session.refresh_failed = session.refreshed_areas is None
                if session.refresh_failed:
                    show_warning(
                        self,
                        SETTINGS_BAR_TITLE_BID_AREAS,
                        SETTINGS_BAR_MESSAGE_THE_AREAS_WERE_SAVED_BUT_COULD,
                    )
                    return WriteReloadResult(
                        save_result_mapping(result),
                        write_success=True,
                        reload_success=False,
                    )
            return result

        return _save_fn

    def _area_picker_save_async_fn(
        self, session: _AreaPickerSession, async_save_fn: Callable
    ) -> Callable:
        bid_ref = session.bid_ref

        def _save_async_fn(changes: dict, completed) -> bool:
            replaced = self._bid_ref != bid_ref
            if replaced or not self._access.is_allowed(Feature.EDIT_PAGE_SETTINGS):
                if not replaced and self._access.is_bid_locked():
                    self._event_bus.publish(
                        AppEvents.STATUS_NOTICE,
                        message=locked_bid_save_message(),
                        unsaved_change=True,
                        repeated=True,
                    )
                completed(False, None)
                return False
            return bool(async_save_fn(bid_ref, changes, completed))

        return _save_async_fn

    def _area_picker_on_saved_fn(
        self, session: _AreaPickerSession, *, use_async_save: bool
    ) -> Callable[[], None]:
        bid_ref = session.bid_ref

        def _on_saved() -> None:
            if self._bid_ref != bid_ref:
                return
            areas = session.refreshed_areas
            if areas is None:
                areas = self._read_areas_again(
                    bid_ref,
                    SETTINGS_BAR_TITLE_BID_AREAS,
                    SETTINGS_BAR_MESSAGE_THE_AREAS_WERE_SAVED_BUT_COULD,
                )
            session.refresh_failed = areas is None
            if areas is None:
                return
            session.areas_projected = True
            session.area_projection_revision = self._area_projection_revision + 1
            self.load_bid_areas(
                bid_ref,
                areas=areas,
                areas_with_takeoff=self._bid_areas_in_use,
                selected_uid=self.area_combo.get_current_area_uid(),
            )
            if not use_async_save and session.refreshed_areas is not None:
                self._event_bus.publish(
                    AppEvents.REMOTE_AREAS_CHANGED,
                    database_id=bid_ref.file_path,
                    bid_uid=bid_ref.bid_uid,
                    local_completion=True,
                    page_controls_projected=True,
                )

        return _on_saved

    def _read_areas_again(
        self, bid_ref: BidRef, title: str, message: str
    ) -> list | None:
        areas = failure = None
        try:
            areas = self._load_areas_to_edit_fn(bid_ref.file_path, bid_ref.bid_uid)
        except Exception as exc:
            failure = exc
        if areas is None:
            show_warning(
                self,
                title,
                message,
                failure,
                context="Failed to read the bid areas again",
            )
        return areas

    def _exec_area_picker(
        self,
        dlg: BidAreaPickerDialog,
        bid_ref: BidRef,
        page_uid: str | None,
        page,
    ) -> tuple[bool, str | None]:
        selected_uid = None
        try:
            result = exec_with_ost_blocking(dlg, self._event_bus)
            if (
                not isValid(self)
                or not isValid(dlg)
                or not self._interactive
                or not self._access.is_allowed(Feature.EDIT_PAGE_SETTINGS)
                or self._bid_ref != bid_ref
                or self._page_uid != page_uid
                or self._get_page_fn(page_uid) is not page
            ):
                return False, None
            if result == QtWidgets.QDialog.DialogCode.Accepted:
                selected_uid = dlg.get_selected_uid()
        finally:
            try:
                dlg.cleanup()
            finally:
                delete_later_if_valid(dlg)
        return True, selected_uid

    def _apply_area_picker_selection(
        self,
        session: _AreaPickerSession,
        page_uid: str | None,
        prev_area_uid: str | None,
        selected_uid: str | None,
    ) -> None:
        bid_ref = session.bid_ref
        if (
            session.refresh_failed
            or self._bid_ref != bid_ref
            or self._page_uid != page_uid
        ):
            return
        projection_is_current = (
            self._area_projection_revision == session.area_projection_revision
        )
        if not projection_is_current:
            return
        if not session.areas_projected:
            areas = self._read_areas_again(
                bid_ref,
                SETTINGS_BAR_TITLE_BID_AREAS_UNAVAILABLE,
                SETTINGS_BAR_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
            )
            if areas is None:
                return
            self.load_bid_areas(
                bid_ref,
                areas,
                areas_with_takeoff=self._bid_areas_in_use,
            )
        if self._page_areas_in_use is not None:
            self.update_bold_states(self._page_areas_in_use)
        current_uid = self.area_combo.get_current_area_uid()
        target_uid = selected_uid if selected_uid is not None else current_uid
        self.area_combo.set_current_area_uid(target_uid)
        if selected_uid is not None:
            if self.area_combo.get_current_area_uid() != target_uid:
                self.area_combo.set_current_area_uid(current_uid)
                return
            self._on_area_activated(target_uid)
        elif (
            session.areas_projected
            and prev_area_uid
            and not self.area_combo.get_current_area_uid()
        ):
            self._on_area_activated("")

    def _on_scale_activated(self, index: int) -> None:
        if (
            not self._access.is_allowed(Feature.EDIT_PAGE_SETTINGS)
            or not self._interactive
            or not self._bid_ref
            or not self._page_uid
        ):
            return
        data = self.scale_combo.itemData(index)
        if data == _CUSTOM_SCALE_DATA:
            signals_were_blocked = self.scale_combo.blockSignals(True)
            try:
                self.scale_combo.setCurrentIndex(self._current_scale_index)
            finally:
                self.scale_combo.blockSignals(signals_were_blocked)
            self.custom_scale_requested.emit(self._bid_ref.file_path, self._page_uid)
        elif data:
            self._current_scale_index = index
            sf1, sf2 = data
            self.scale_change_requested.emit(
                self._bid_ref.file_path, self._page_uid, sf1, sf2
            )

    def get_current_area_uid(self) -> str:
        return self.area_combo.get_current_area_uid() or _DEFAULT_AREA_UID

    def get_selected_area_uid(self) -> str:
        return self.area_combo.get_current_area_uid()

    def _on_area_activated(self, area_uid: str) -> None:
        if (
            not self._access.is_allowed(Feature.EDIT_PAGE_SETTINGS)
            or not self._interactive
            or not self._bid_ref
            or not self._page_uid
        ):
            return
        self.area_change_requested.emit(
            self._bid_ref.file_path, self._page_uid, area_uid or ""
        )
