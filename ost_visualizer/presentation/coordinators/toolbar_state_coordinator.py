import logging
from dataclasses import dataclass

from PySide6 import QtGui, QtWidgets

from ..config import TAB_INDEX_SUMMARY, TAB_INDEX_TAKEOFF
from ..managers.ui_access_manager import Feature, PlanSurfaceAccessState
from ..services.bid_clipboard_service import BidClipboardService
from ..texts import (
    COMPONENT_BUILDER_TOOLTIP_REDO,
    COMPONENT_BUILDER_TOOLTIP_UNDO,
    TOOLBAR_STATE_COORDINATOR_TOOLTIP_CREATE_A_BACKOUT_IN_THE_SELECTED,
    TOOLBAR_STATE_COORDINATOR_TOOLTIP_NOT_AVAILABLE_WHILE_A_CHANGE_IS_WAITING,
    TOOLBAR_STATE_COORDINATOR_TOOLTIP_SELECT_A_VISIBLE_AREA_TAKEOFF_TO,
)

_BACKOUT_ENABLED_TOOLTIP = (
    TOOLBAR_STATE_COORDINATOR_TOOLTIP_CREATE_A_BACKOUT_IN_THE_SELECTED
)
_BACKOUT_DISABLED_TOOLTIP = (
    TOOLBAR_STATE_COORDINATOR_TOOLTIP_SELECT_A_VISIBLE_AREA_TAKEOFF_TO
)
logger = logging.getLogger(__name__)


def _history_tooltip(action: str, waits_for_save: bool) -> str:
    if not waits_for_save:
        return action
    return TOOLBAR_STATE_COORDINATOR_TOOLTIP_NOT_AVAILABLE_WHILE_A_CHANGE_IS_WAITING.format(
        action=action
    )


@dataclass(frozen=True)
class _ToolbarRefreshContext:
    plan_access: PlanSurfaceAccessState
    active_placement_valid: bool
    on_takeoff_tab: bool
    on_summary_tab: bool
    page_context_current: bool
    has_takeoff_selection: bool
    selected_bid_refs: list
    selected_bids_same_file: bool
    bid_paste_allowed: bool


class ToolbarStateCoordinator:
    def __init__(self, ui_state_manager, ui_access_manager, project_data):
        self._ui_state = ui_state_manager
        self._access = ui_access_manager
        self._project_data = project_data
        self._copy_action: QtGui.QAction | None = None
        self._cut_action: QtGui.QAction | None = None
        self._paste_action: QtGui.QAction | None = None
        self._delete_action: QtGui.QAction | None = None
        self._undo_action: QtGui.QAction | None = None
        self._redo_action: QtGui.QAction | None = None
        self._duplicate_action: QtGui.QAction | None = None
        self._select_action: QtGui.QAction | None = None
        self._select_all_action: QtGui.QAction | None = None
        self._backout_action: QtGui.QAction | None = None
        self._annotation_tool_actions: list[QtGui.QAction] = []
        self._move_overlay_action: QtGui.QAction | None = None
        self._align_overlay_action: QtGui.QAction | None = None
        self._reset_overlay_image_action: QtGui.QAction | None = None
        self._add_overlay_image_action: QtGui.QAction | None = None
        self._remove_overlay_image_action: QtGui.QAction | None = None
        self._cover_sheet_button: QtWidgets.QToolButton | None = None
        self._settings_bar = None
        self._bid_layers_sidebar = None
        self._place_action: QtGui.QAction | None = None
        self.plan_view = None
        self.plan_view_handler = None
        self.bid_clipboard = None
        self.undo_service = None
        self.opengl_viewer = None
        self.conditions_sidebar = None
        self.condition_summary_tab = None
        self._tab_widget = None
        self._view_stack = None
        self._refreshing = False
        self._refresh_requested = False
        self._access_listener_registered = True
        self._access.subscribe_access_state_changed(self.refresh)

    def set_copy_action(self, action: QtGui.QAction) -> None:
        self._copy_action = action

    def set_cut_action(self, action: QtGui.QAction) -> None:
        self._cut_action = action

    def set_paste_action(self, action: QtGui.QAction) -> None:
        self._paste_action = action

    def set_delete_action(self, action: QtGui.QAction) -> None:
        self._delete_action = action

    def set_undo_action(self, action: QtGui.QAction) -> None:
        self._undo_action = action

    def set_redo_action(self, action: QtGui.QAction) -> None:
        self._redo_action = action

    def set_duplicate_action(self, action: QtGui.QAction) -> None:
        self._duplicate_action = action

    def set_select_action(self, action: QtGui.QAction) -> None:
        self._select_action = action

    def set_select_all_action(self, action: QtGui.QAction) -> None:
        self._select_all_action = action

    def set_backout_action(self, action: QtGui.QAction) -> None:
        self._backout_action = action

    def set_annotation_tool_actions(self, actions: list[QtGui.QAction]) -> None:
        self._annotation_tool_actions = list(dict.fromkeys(actions))

    def set_move_overlay_action(self, action: QtGui.QAction) -> None:
        self._move_overlay_action = action

    def set_overlay_alignment_actions(
        self, align_action: QtGui.QAction, reset_action: QtGui.QAction
    ) -> None:
        self._align_overlay_action = align_action
        self._reset_overlay_image_action = reset_action

    def set_overlay_image_file_actions(
        self, add_action: QtGui.QAction, remove_action: QtGui.QAction
    ) -> None:
        self._add_overlay_image_action = add_action
        self._remove_overlay_image_action = remove_action

    def set_cover_sheet_button(self, btn: QtWidgets.QToolButton) -> None:
        self._cover_sheet_button = btn

    def set_settings_bar(self, bar) -> None:
        self._settings_bar = bar

    def set_bid_layers_sidebar(self, sidebar) -> None:
        self._bid_layers_sidebar = sidebar

    def set_place_action(self, action: QtGui.QAction) -> None:
        self._place_action = action

    def set_plan_view(self, view) -> None:
        self.plan_view = view

    def set_plan_view_handler(self, handler) -> None:
        self.plan_view_handler = handler

    def set_bid_clipboard(self, clipboard) -> None:
        self.bid_clipboard = clipboard

    def set_undo_service(self, undo_service) -> None:
        self.undo_service = undo_service

    def set_conditions_sidebar(self, sidebar) -> None:
        self.conditions_sidebar = sidebar

    def set_condition_summary_tab(self, summary_tab) -> None:
        self.condition_summary_tab = summary_tab

    def set_tab_widget(self, tab_widget) -> None:
        self._tab_widget = tab_widget

    def set_view_stack(self, view_stack) -> None:
        self._view_stack = view_stack

    def _is_condition_placeable(self, condition_uid: str) -> bool:
        condition = self._project_data.get_bid_conditions().get(condition_uid)
        return bool(condition and condition.layer_visible)

    def _set_backout_checked_silent(self, checked: bool) -> None:
        if not self._backout_action:
            return
        if self._backout_action.isChecked() == checked:
            return
        signals_blocked = self._backout_action.blockSignals(True)
        try:
            self._backout_action.setChecked(checked)
        finally:
            self._backout_action.blockSignals(signals_blocked)

    def set_select_checked(self) -> None:
        if not self._select_action:
            return
        if self._select_action.isChecked():
            return
        self._select_action.setChecked(True)

    def is_takeoff_2d_view_active(self) -> bool:
        return bool(
            self._tab_widget
            and self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF
            and self._view_stack
            and self._view_stack.currentIndex() == 1
        )

    def is_plan_page_context_current(self) -> bool:
        return bool(
            self.plan_view
            and self._ui_state.active_page_uid
            and self.plan_view.current_page_uid
            and self.plan_view.current_page_uid == self._ui_state.active_page_uid
        )

    def is_backout_context_available(self) -> bool:
        if not self.plan_view:
            return False
        if not self.is_takeoff_2d_view_active():
            return False
        if not self.is_plan_page_context_current():
            return False
        return self._access.is_allowed(Feature.PLACE_PLAN_ITEMS)

    def current_backout_candidate_uid(self):
        if not self.is_backout_context_available():
            return None
        return self.plan_view.backout_parent_candidate_uid()

    def refresh_backout_action(self) -> None:
        if not self._backout_action or not self.plan_view:
            return
        context_available = self.is_backout_context_available()
        active = self.plan_view.backout_mode_active
        if active and (
            not context_available or not self.plan_view.is_backout_context_valid()
        ):
            self.plan_view.cancel_backout_mode()
            active = False
        if active:
            self._backout_action.setEnabled(True)
            self._backout_action.setToolTip(_BACKOUT_ENABLED_TOOLTIP)
            self._set_backout_checked_silent(True)
            return
        parent_uid = self.current_backout_candidate_uid()
        enabled = bool(parent_uid)
        self._backout_action.setEnabled(enabled)
        self._backout_action.setToolTip(
            _BACKOUT_ENABLED_TOOLTIP if enabled else _BACKOUT_DISABLED_TOOLTIP
        )
        self._set_backout_checked_silent(False)

    def refresh(self) -> None:
        if self._refreshing:
            self._refresh_requested = True
            return
        self._refreshing = True
        try:
            while True:
                self._refresh_requested = False
                self._refresh_once()
                if not self._refresh_requested:
                    break
        finally:
            self._refreshing = False

    def _refresh_once(self) -> None:
        plan_access = self._access.get_plan_surface_access(
            self._access.current_plan_surface_context()
        )
        if self._normalize_active_tool(plan_access):
            self._refresh_requested = True
            return
        ctx = self._build_refresh_context(plan_access)
        self._refresh_clipboard_actions(ctx)
        self._refresh_delete_action(ctx)
        self._refresh_edit_actions(ctx)
        self._refresh_placement_actions(ctx)
        self._refresh_interaction_access(ctx)
        self.refresh_backout_action()

    def _build_refresh_context(
        self, plan_access: PlanSurfaceAccessState
    ) -> _ToolbarRefreshContext:
        active_placement_feature = self._active_placement_feature()
        active_placement_valid = bool(
            active_placement_feature
            and self._active_placement_is_valid(active_placement_feature, plan_access)
        )
        current_tab = self._tab_widget.currentIndex() if self._tab_widget else 0
        on_takeoff_tab = current_tab == TAB_INDEX_TAKEOFF
        on_summary_tab = current_tab == TAB_INDEX_SUMMARY
        page_context_current = self.is_plan_page_context_current()
        has_takeoff_selection = bool(
            page_context_current and self.plan_view and self.plan_view.has_selection
        )
        selected_bid_refs = self._ui_state.get_selected_bid_refs()
        selected_bids_same_file = self._same_file_refs(selected_bid_refs)
        bid_paste_allowed = self._can_paste_bid_clipboard()
        return _ToolbarRefreshContext(
            plan_access=plan_access,
            active_placement_valid=active_placement_valid,
            on_takeoff_tab=on_takeoff_tab,
            on_summary_tab=on_summary_tab,
            page_context_current=page_context_current,
            has_takeoff_selection=has_takeoff_selection,
            selected_bid_refs=selected_bid_refs,
            selected_bids_same_file=selected_bids_same_file,
            bid_paste_allowed=bid_paste_allowed,
        )

    def _refresh_clipboard_actions(self, ctx: _ToolbarRefreshContext) -> None:
        plan_access = ctx.plan_access
        on_takeoff_tab = ctx.on_takeoff_tab
        on_summary_tab = ctx.on_summary_tab
        page_context_current = ctx.page_context_current
        has_takeoff_selection = ctx.has_takeoff_selection
        selected_bid_refs = ctx.selected_bid_refs
        selected_bids_same_file = ctx.selected_bids_same_file
        bid_paste_allowed = ctx.bid_paste_allowed
        if self._copy_action:
            if on_takeoff_tab:
                self._copy_action.setEnabled(
                    plan_access.can_select_plan_items and has_takeoff_selection
                )
            elif on_summary_tab:
                self._copy_action.setEnabled(
                    bool(
                        self.condition_summary_tab
                        and self.condition_summary_tab.can_copy_current_row()
                    )
                )
            else:
                self._copy_action.setEnabled(
                    bool(selected_bid_refs)
                    and selected_bids_same_file
                    and self._access.is_allowed(Feature.COPY_BID)
                )
        if self._cut_action:
            if on_takeoff_tab or on_summary_tab:
                self._cut_action.setEnabled(False)
            else:
                self._cut_action.setEnabled(
                    bool(selected_bid_refs)
                    and selected_bids_same_file
                    and self._access.can_delete_bids(selected_bid_refs)
                )
        if self._paste_action:
            if on_takeoff_tab:
                self._paste_action.setEnabled(
                    bool(
                        page_context_current
                        and self.plan_view_handler
                        and self.plan_view_handler.can_paste_to_current_bid()
                    )
                )
            elif on_summary_tab:
                self._paste_action.setEnabled(False)
            else:
                self._paste_action.setEnabled(bid_paste_allowed)

    def _refresh_delete_action(self, ctx: _ToolbarRefreshContext) -> None:
        plan_access = ctx.plan_access
        on_takeoff_tab = ctx.on_takeoff_tab
        on_summary_tab = ctx.on_summary_tab
        has_takeoff_selection = ctx.has_takeoff_selection
        selected_bid_refs = ctx.selected_bid_refs
        if self._delete_action:
            if on_takeoff_tab:
                self._delete_action.setEnabled(
                    plan_access.can_edit_plan_items and has_takeoff_selection
                )
            elif on_summary_tab:
                self._delete_action.setEnabled(
                    self._access.is_allowed(Feature.DELETE_CONDITION)
                    and bool(
                        self.condition_summary_tab
                        and self.condition_summary_tab.can_delete_current_row()
                    )
                )
            elif selected_bid_refs:
                self._delete_action.setEnabled(
                    self._access.can_delete_bids(selected_bid_refs)
                )
            elif self._ui_state.selected_project_uids:
                project_uids = self._ui_state.selected_project_uids
                project_file_path = self._ui_state.selected_project_file_path
                self._delete_action.setEnabled(
                    bool(project_file_path)
                    and all(uid != "1" for uid in project_uids)
                    and all(
                        not self._project_data.project_has_bids(uid, project_file_path)
                        for uid in project_uids
                    )
                    and self._access.can_delete_projects(
                        project_file_path, project_uids
                    )
                )
            else:
                self._delete_action.setEnabled(False)

    def _refresh_edit_actions(self, ctx: _ToolbarRefreshContext) -> None:
        plan_access = ctx.plan_access
        on_takeoff_tab = ctx.on_takeoff_tab
        on_summary_tab = ctx.on_summary_tab
        page_context_current = ctx.page_context_current
        has_takeoff_selection = ctx.has_takeoff_selection
        undo_redo_allowed = (
            on_takeoff_tab
            and page_context_current
            and plan_access.can_edit_plan_items
            and bool(self.undo_service)
        )
        if self._undo_action:
            self._undo_action.setEnabled(
                undo_redo_allowed and self.undo_service.can_undo()
            )
            self._undo_action.setToolTip(
                _history_tooltip(
                    COMPONENT_BUILDER_TOOLTIP_UNDO,
                    on_takeoff_tab
                    and bool(self.undo_service)
                    and self.undo_service.undo_waits_for_save(),
                )
            )
        if self._redo_action:
            self._redo_action.setEnabled(
                undo_redo_allowed and self.undo_service.can_redo()
            )
            self._redo_action.setToolTip(
                _history_tooltip(
                    COMPONENT_BUILDER_TOOLTIP_REDO,
                    on_takeoff_tab
                    and bool(self.undo_service)
                    and self.undo_service.redo_waits_for_save(),
                )
            )
        if self._duplicate_action:
            if on_takeoff_tab:
                self._duplicate_action.setEnabled(
                    plan_access.can_edit_plan_items and has_takeoff_selection
                )
            elif on_summary_tab:
                self._duplicate_action.setEnabled(False)
            else:
                self._duplicate_action.setEnabled(
                    self._access.is_allowed(Feature.DUPLICATE_BID)
                )
        if self._select_all_action:
            if on_takeoff_tab:
                self._select_all_action.setEnabled(
                    page_context_current
                    and plan_access.can_select_plan_items
                    and bool(self.plan_view)
                )
            elif on_summary_tab:
                self._select_all_action.setEnabled(False)
            else:
                self._select_all_action.setEnabled(False)
        if self._cover_sheet_button:
            self._cover_sheet_button.setEnabled(
                self._access.is_allowed(Feature.COVER_SHEET)
            )
        if self._settings_bar:
            self._settings_bar.set_interactive(
                page_context_current and plan_access.can_edit_page_settings
            )

    def _refresh_placement_actions(self, ctx: _ToolbarRefreshContext) -> None:
        plan_access = ctx.plan_access
        on_takeoff_tab = ctx.on_takeoff_tab
        page_context_current = ctx.page_context_current
        active_selected_condition_uid = (
            self.conditions_sidebar.get_active_condition_uid()
            if self.conditions_sidebar
            else None
        )
        active_selected_condition_placeable = bool(
            active_selected_condition_uid
            and self.conditions_sidebar.is_condition_placeable(
                active_selected_condition_uid
            )
        )
        selected_takeoff_condition_uid = (
            self.plan_view.selected_takeoff_condition_uid() if self.plan_view else None
        )
        selected_takeoff_condition_placeable = bool(
            selected_takeoff_condition_uid
        ) and self._is_condition_placeable(selected_takeoff_condition_uid)
        active_place_condition_uid = (
            self.plan_view.place_condition_uid if self.plan_view else None
        )
        active_place_condition_placeable = bool(
            active_place_condition_uid
        ) and self._is_condition_placeable(active_place_condition_uid)
        can_place_plan_items = (
            self.is_takeoff_2d_view_active()
            and page_context_current
            and plan_access.can_place_plan_items
            and bool(self.plan_view)
            and (
                active_selected_condition_placeable
                or selected_takeoff_condition_placeable
                or active_place_condition_placeable
            )
        )
        if self._place_action:
            self._place_action.setEnabled(can_place_plan_items)
        can_place_annotation = (
            on_takeoff_tab
            and page_context_current
            and plan_access.can_place_annotations
            and bool(self.plan_view)
            and bool(self._view_stack and self._view_stack.currentIndex() == 1)
        )
        for action in self._annotation_tool_actions:
            action.setEnabled(can_place_annotation)
        can_edit_overlay = (
            self.is_takeoff_2d_view_active()
            and page_context_current
            and plan_access.can_edit_page_settings
            and bool(self.plan_view)
        )
        can_move_overlay = can_edit_overlay and self.plan_view.can_move_overlay_image()
        if self._move_overlay_action:
            self._move_overlay_action.setEnabled(can_move_overlay)
        if self._align_overlay_action:
            self._align_overlay_action.setEnabled(
                can_move_overlay and self.plan_view.can_align_overlay_image()
            )
        if self._reset_overlay_image_action:
            handler = self.plan_view_handler
            self._reset_overlay_image_action.setEnabled(
                bool(
                    can_edit_overlay
                    and handler
                    and handler.can_reset_current_page_overlay_image()
                )
            )
        if self._add_overlay_image_action:
            self._add_overlay_image_action.setEnabled(can_edit_overlay)
        if self._remove_overlay_image_action:
            self._remove_overlay_image_action.setEnabled(
                can_edit_overlay and self._active_page_has_overlay_image()
            )

    def _active_page_has_overlay_image(self) -> bool:
        if self._project_data is None:
            return False
        page = self._project_data.get_page(self._ui_state.active_page_uid)
        return bool(page and page.overlay_image_path)

    def _selected_bid_is_not_open(self) -> bool:
        selected = self._ui_state.get_selected_bid_ref()
        return selected is None or selected != self._project_data.get_current_bid_ref()

    def _refresh_interaction_access(self, ctx: _ToolbarRefreshContext) -> None:
        plan_access = ctx.plan_access
        active_placement_valid = ctx.active_placement_valid
        page_context_current = ctx.page_context_current
        select_allowed = page_context_current and plan_access.can_select_plan_items
        edit_allowed = page_context_current and plan_access.can_edit_plan_items
        inline_edit_allowed = (
            page_context_current and plan_access.can_edit_annotation_text
        )
        if self.plan_view_handler:
            self.plan_view_handler.reconcile_geometry_edit_access(edit_allowed)
        if self.plan_view:
            self.plan_view.set_selection_enabled(select_allowed)
            inline_edit_active = self.plan_view.is_text_annotation_inline_edit_active()
            if not active_placement_valid and (
                not inline_edit_active or not inline_edit_allowed
            ):
                self.plan_view.set_editing_enabled(edit_allowed)
            self.plan_view.set_text_annotation_inline_edit_enabled(inline_edit_allowed)
        if self.opengl_viewer:
            self.opengl_viewer.set_pick_enabled(select_allowed)
            self.opengl_viewer.set_editing_enabled(edit_allowed)
        if self._bid_layers_sidebar:
            if self._selected_bid_is_not_open():
                self._bid_layers_sidebar.drop_new_layer()
            self._bid_layers_sidebar.set_interactive(plan_access.can_edit_page_settings)
        if self.conditions_sidebar:
            self.conditions_sidebar.set_create_enabled(
                self._access.is_allowed(Feature.EDIT_CONDITION)
            )
            self.conditions_sidebar.set_duplicate_enabled(
                self._access.is_allowed(Feature.DUPLICATE_CONDITION)
            )
            self.conditions_sidebar.set_copy_enabled(
                self._access.is_allowed(Feature.COPY_CONDITION)
            )
            self.conditions_sidebar.set_delete_enabled(
                self._access.is_allowed(Feature.DELETE_CONDITION)
            )
            self.conditions_sidebar.set_edit_enabled(
                self._access.is_allowed(Feature.EDIT_CONDITION),
                read_only_enabled=(
                    self._access.is_bid_locked() and self._access.has_license()
                ),
                condition_edit_allowed=self._access.is_condition_edit_allowed,
            )
            self.conditions_sidebar.set_create_folder_enabled(
                self._access.is_allowed(Feature.EDIT_CONDITION_STRUCTURE)
            )

    def _active_placement_feature(self) -> Feature | None:
        if self._place_action and self._place_action.isChecked():
            return Feature.PLACE_PLAN_ITEMS
        if any(action.isChecked() for action in self._annotation_tool_actions):
            return Feature.PLACE_ANNOTATIONS
        return None

    def _active_placement_is_valid(
        self, feature: Feature, plan_access: PlanSurfaceAccessState
    ) -> bool:
        if feature == Feature.PLACE_PLAN_ITEMS:
            condition_uid = (
                self.plan_view.place_condition_uid if self.plan_view else None
            )
            return bool(
                self.is_takeoff_2d_view_active()
                and self.plan_view
                and self.is_plan_page_context_current()
                and condition_uid
                and self._is_condition_placeable(condition_uid)
                and self._access.is_allowed_for_active_placement(
                    Feature.PLACE_PLAN_ITEMS
                )
            )
        if feature == Feature.PLACE_ANNOTATIONS:
            return bool(
                self._tab_widget
                and self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF
                and self.plan_view
                and self.is_plan_page_context_current()
                and self._view_stack
                and self._view_stack.currentIndex() == 1
                and plan_access.can_continue_annotation_placement
            )
        return False

    def _normalize_active_tool(self, plan_access: PlanSurfaceAccessState) -> bool:
        active_feature = self._active_placement_feature()
        if active_feature is None or not self._select_action:
            return False
        if self._active_placement_is_valid(active_feature, plan_access):
            return False
        if self.plan_view:
            self.plan_view.reset_ctrl_held()
        self.set_select_checked()
        return True

    def cleanup(self) -> None:
        if self._access_listener_registered and self._access is not None:
            try:
                self._access.unsubscribe_access_state_changed(self.refresh)
            except Exception:
                logger.exception("Failed to unsubscribe toolbar access-state listener")
        self._access_listener_registered = False
        self._copy_action = None
        self._cut_action = None
        self._paste_action = None
        self._delete_action = None
        self._undo_action = None
        self._redo_action = None
        self._duplicate_action = None
        self._select_action = None
        self._select_all_action = None
        self._backout_action = None
        self._annotation_tool_actions = []
        self._move_overlay_action = None
        self._align_overlay_action = None
        self._reset_overlay_image_action = None
        self._add_overlay_image_action = None
        self._remove_overlay_image_action = None
        self._cover_sheet_button = None
        self._settings_bar = None
        self._bid_layers_sidebar = None
        self._place_action = None
        self.plan_view = None
        self.plan_view_handler = None
        self.bid_clipboard = None
        self.undo_service = None
        self.opengl_viewer = None
        self.conditions_sidebar = None
        self.condition_summary_tab = None
        self._tab_widget = None
        self._view_stack = None
        self._refreshing = False
        self._refresh_requested = False
        self._ui_state = None
        self._access = None
        self._project_data = None

    def _same_file_refs(self, refs: list) -> bool:
        return BidClipboardService.refs_share_database(refs)

    def _can_paste_bid_clipboard(self) -> bool:
        if not self.bid_clipboard or not self.bid_clipboard.has_content():
            return False
        self.bid_clipboard.reconcile(self._project_data.get_hierarchy())
        if not self.bid_clipboard.has_content():
            return False
        selected_bid_refs = self._ui_state.get_selected_bid_refs()
        project_uids = self._ui_state.selected_project_uids
        if project_uids:
            if len(project_uids) != 1 or selected_bid_refs:
                return False
            target_file_path = self._ui_state.selected_project_file_path
            target_project_uid = project_uids[0]
        else:
            target_file_path = self._ui_state.selected_file_path
            bid_ref = self._ui_state.get_selected_bid_ref()
            if bid_ref and bid_ref not in selected_bid_refs:
                return False
            target_project_uid = (
                self._project_data.find_project_uid_for_bid(bid_ref)
                if bid_ref
                else None
            )
        if not target_file_path:
            return False
        if not self.bid_clipboard.source_matches_file(target_file_path):
            return False
        if target_project_uid == "1":
            return False
        feature = (
            Feature.DELETE_BID if self.bid_clipboard.is_cut else Feature.DUPLICATE_BID
        )
        return self._access.is_project_bid_clipboard_allowed(
            feature, target_file_path, self.bid_clipboard.bid_refs, target_project_uid
        )
