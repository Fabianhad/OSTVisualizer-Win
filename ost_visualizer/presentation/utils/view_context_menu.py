import math
from dataclasses import dataclass

from PySide6 import QtGui, QtWidgets

from ...domain.entities.annotation import (
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_TEXT,
    BidAnnotation,
)
from ...domain.entities.condition import Condition
from ...domain.services.takeoff_domain_service import (
    common_reassign_geometry_type,
    condition_matches_reassign_geometry,
)
from ..actions.action_ids import (
    ACTION_BACKOUT_MODE,
    ACTION_COPY,
    ACTION_CUT,
    ACTION_DELETE,
    ACTION_DELETE_PAGE,
    ACTION_FLIP_IMAGE_HORIZONTAL,
    ACTION_FLIP_IMAGE_VERTICAL,
    ACTION_PASTE,
    ACTION_RESET_VIEW,
    ACTION_ROTATE_IMAGE_LEFT,
    ACTION_ROTATE_IMAGE_RIGHT,
    ACTION_SELECT_OVERLAY_IMAGE,
    ACTION_SHOW_ORIGINAL_IMAGE,
    ACTION_SHOW_OVERLAY_IMAGE,
    ACTION_ZOOM_IN,
    ACTION_ZOOM_OUT,
)
from ..managers.context_menu_manager import ContextMenuManager
from ..texts import (
    ACTION_RESET_VIEW_LABEL,
    ACTION_SELECT_OVERLAY_IMAGE_LABEL,
    ACTION_SHOW_ORIGINAL_IMAGE_LABEL,
    ACTION_SHOW_OVERLAY_IMAGE_LABEL,
    ACTION_ZOOM_IN_LABEL,
    ACTION_ZOOM_OUT_LABEL,
    VIEW_CONTEXT_MENU_ACTION_BACKOUT,
    VIEW_CONTEXT_MENU_ACTION_COPY,
    VIEW_CONTEXT_MENU_ACTION_CUT,
    VIEW_CONTEXT_MENU_ACTION_FLIP_IMAGE_HORIZONTAL,
    VIEW_CONTEXT_MENU_ACTION_FLIP_IMAGE_VERTICAL,
    VIEW_CONTEXT_MENU_ACTION_FLIP_TAKEOFF_HORIZONTAL,
    VIEW_CONTEXT_MENU_ACTION_FLIP_TAKEOFF_VERTICAL,
    VIEW_CONTEXT_MENU_ACTION_PASTE,
    VIEW_CONTEXT_MENU_ACTION_PX,
    VIEW_CONTEXT_MENU_ACTION_ROTATE_IMAGE_LEFT,
    VIEW_CONTEXT_MENU_ACTION_ROTATE_IMAGE_RIGHT,
    VIEW_CONTEXT_MENU_ACTION_ROTATE_TAKEOFF_LEFT,
    VIEW_CONTEXT_MENU_ACTION_ROTATE_TAKEOFF_RIGHT,
    VIEW_CONTEXT_MENU_ACTION_SELECT_COLOR,
    VIEW_CONTEXT_MENU_LABEL_DELETE_PAGE,
    VIEW_CONTEXT_MENU_LABEL_RENAME_PAGE,
    VIEW_CONTEXT_MENU_MENU_LINE_WIDTH,
    VIEW_CONTEXT_MENU_MENU_REASSIGN_CONDITION,
    VIEW_CONTEXT_MENU_TITLE_ROTATE_FLIP,
    VIEW_CONTEXT_MENU_TITLE_TOOLS,
    VIEW_CONTEXT_MENU_TITLE_ZOOM,
)
from .annotation_style_controls import apply_annotation_tool_icon_color
from .compact_context_menu import populate_compact_context_menu
from .condition_icon import make_condition_color_icon
from .overlay_context_menu import add_overlay_submenu_with_select
from .plan_tool_registry import PLAN_ANNOTATION_TOOL_SPECS, PLAN_TOOL_CONTEXT_ACTIONS

_MAX_LINE_WIDTH = 16


CONTEXT_TOOLS_ACTIONS = (
    *PLAN_TOOL_CONTEXT_ACTIONS,
    None,
    (VIEW_CONTEXT_MENU_ACTION_BACKOUT, ACTION_BACKOUT_MODE),
)
CONTEXT_ZOOM_ACTIONS = (
    (ACTION_ZOOM_IN_LABEL, ACTION_ZOOM_IN),
    (ACTION_ZOOM_OUT_LABEL, ACTION_ZOOM_OUT),
    (ACTION_RESET_VIEW_LABEL, ACTION_RESET_VIEW),
)
CONTEXT_ROTATE_FLIP_ACTIONS = (
    (VIEW_CONTEXT_MENU_ACTION_ROTATE_TAKEOFF_LEFT, "rotate_takeoff_left"),
    (VIEW_CONTEXT_MENU_ACTION_ROTATE_TAKEOFF_RIGHT, "rotate_takeoff_right"),
    (VIEW_CONTEXT_MENU_ACTION_FLIP_TAKEOFF_HORIZONTAL, "flip_takeoff_horizontal"),
    (VIEW_CONTEXT_MENU_ACTION_FLIP_TAKEOFF_VERTICAL, "flip_takeoff_vertical"),
    None,
    (VIEW_CONTEXT_MENU_ACTION_ROTATE_IMAGE_LEFT, ACTION_ROTATE_IMAGE_LEFT),
    (VIEW_CONTEXT_MENU_ACTION_ROTATE_IMAGE_RIGHT, ACTION_ROTATE_IMAGE_RIGHT),
    (VIEW_CONTEXT_MENU_ACTION_FLIP_IMAGE_HORIZONTAL, ACTION_FLIP_IMAGE_HORIZONTAL),
    (VIEW_CONTEXT_MENU_ACTION_FLIP_IMAGE_VERTICAL, ACTION_FLIP_IMAGE_VERTICAL),
)
CONTEXT_CLIPBOARD_ACTIONS = (
    (VIEW_CONTEXT_MENU_ACTION_CUT, ACTION_CUT),
    (VIEW_CONTEXT_MENU_ACTION_COPY, ACTION_COPY),
    (VIEW_CONTEXT_MENU_ACTION_PASTE, ACTION_PASTE),
    ("Delete", ACTION_DELETE),
)


@dataclass(frozen=True)
class SelectedTakeoffContextState:
    takeoff_uids: list[str]
    show_assign: bool
    show_negative: bool
    show_curved: bool
    all_negative: bool
    all_curved: bool
    reassign_geometry_type: int | None = None


@dataclass(frozen=True)
class ReassignConditionSubmenu:
    submenu: QtWidgets.QMenu
    actions: dict[QtGui.QAction, str]


@dataclass(frozen=True)
class SelectedAnnotationStyleContextState:
    annotation_uids: list[str]
    show_color: bool
    show_line_width: bool
    current_line_width: float | None = None


@dataclass(frozen=True)
class AnnotationStyleContextActions:
    color_action: QtGui.QAction | None
    width_actions: dict[QtGui.QAction, float]


@dataclass(frozen=True)
class ContextCommandSubmenu:
    submenu: QtWidgets.QMenu
    actions_by_key: dict[str, QtGui.QAction]


_ANNOTATION_CONTEXT_GENERIC_STYLE_EXCLUDED_TYPES = frozenset(
    {ANNOTATION_TYPE_HOTLINK, ANNOTATION_TYPE_NAMED_VIEW, ANNOTATION_TYPE_TEXT}
)
_ANNOTATION_CONTEXT_WIDTH_EXCLUDED_TYPES = frozenset(
    {
        ANNOTATION_TYPE_DIMENSION,
        ANNOTATION_TYPE_HIGHLIGHT,
        ANNOTATION_TYPE_HOTLINK,
        ANNOTATION_TYPE_NAMED_VIEW,
        ANNOTATION_TYPE_TEXT,
    }
)
_ANNOTATION_CONTEXT_COLOR_TYPES = frozenset(
    spec.annotation_type
    for spec in PLAN_ANNOTATION_TOOL_SPECS
    if spec.annotation_type
    and spec.annotation_type not in _ANNOTATION_CONTEXT_GENERIC_STYLE_EXCLUDED_TYPES
)
_ANNOTATION_CONTEXT_WIDTH_TYPES = frozenset(
    spec.annotation_type
    for spec in PLAN_ANNOTATION_TOOL_SPECS
    if spec.annotation_type
    and spec.annotation_type not in _ANNOTATION_CONTEXT_WIDTH_EXCLUDED_TYPES
)


def build_selected_takeoff_context_state(
    takeoff_uids: list[str],
    resolve_takeoff,
    conditions: dict,
) -> SelectedTakeoffContextState:
    selected_takeoffs = []
    regular_takeoffs = []
    hole_takeoffs = []
    for uid in takeoff_uids:
        takeoff = resolve_takeoff(uid)
        if takeoff is None:
            continue
        selected_takeoffs.append((uid, takeoff))
        if takeoff.is_hole:
            hole_takeoffs.append((uid, takeoff))
        else:
            regular_takeoffs.append((uid, takeoff))
    single_linear = False
    all_curved = False
    if len(selected_takeoffs) == 1 and len(regular_takeoffs) == 1:
        _uid, takeoff = regular_takeoffs[0]
        condition = conditions.get(takeoff.condition_uid)
        single_linear = bool(condition and condition.is_linear and not condition.trim)
        all_curved = takeoff.curve >= 0
    return SelectedTakeoffContextState(
        takeoff_uids=[uid for uid, _takeoff in selected_takeoffs],
        show_assign=bool(regular_takeoffs),
        show_negative=bool(regular_takeoffs) and not hole_takeoffs,
        show_curved=single_linear,
        all_negative=bool(regular_takeoffs)
        and all(takeoff.is_negative for _uid, takeoff in regular_takeoffs),
        all_curved=all_curved,
        reassign_geometry_type=common_reassign_geometry_type(
            (takeoff for _uid, takeoff in selected_takeoffs),
            conditions,
        ),
    )


def build_selected_annotation_style_context_state(
    annotation_uids: list[str],
    resolve_annotation,
) -> SelectedAnnotationStyleContextState:
    selected_annotations: list[BidAnnotation] = []
    selected_uids: list[str] = []
    for uid in annotation_uids:
        annotation = resolve_annotation(uid)
        if annotation is None:
            continue
        selected_annotations.append(annotation)
        selected_uids.append(uid)
    if not selected_annotations:
        return SelectedAnnotationStyleContextState([], False, False, None)
    annotation_types = {
        annotation.annotation_type for annotation in selected_annotations
    }
    show_line_width = annotation_types <= _ANNOTATION_CONTEXT_WIDTH_TYPES
    current_line_width = None
    if show_line_width:
        widths = []
        for annotation in selected_annotations:
            try:
                width = float(annotation.width)
            except (TypeError, ValueError):
                widths = []
                break
            if not math.isfinite(width):
                widths = []
                break
            widths.append(width)
        if widths:
            first_width = widths[0]
            if all(
                math.isclose(width, first_width, rel_tol=0.0, abs_tol=1e-6)
                for width in widths
            ):
                current_line_width = first_width
    return SelectedAnnotationStyleContextState(
        annotation_uids=selected_uids,
        show_color=annotation_types <= _ANNOTATION_CONTEXT_COLOR_TYPES,
        show_line_width=show_line_width,
        current_line_width=current_line_width,
    )


def context_command_state(action_state_fn, action_key: str, fallback_text: str) -> dict:
    state = dict(action_state_fn(action_key) or {}) if action_state_fn else {}
    return {
        "text": state.get("text") or fallback_text,
        "enabled": bool(state.get("enabled", False)),
        "checkable": bool(state.get("checkable", False)),
        "checked": bool(state.get("checked", False)),
    }


def trigger_context_command(trigger_fn, action_key: str) -> None:
    if trigger_fn:
        trigger_fn(action_key)


def add_context_command(
    menu: QtWidgets.QMenu,
    label: str,
    action_key: str,
    trigger_fn,
    action_state_fn,
) -> QtGui.QAction:
    state = context_command_state(action_state_fn, action_key, label)
    return ContextMenuManager.add_action(
        menu,
        ContextMenuManager.action_spec(
            None,
            state["text"],
            callback=lambda key=action_key: trigger_context_command(trigger_fn, key),
            enabled=state["enabled"],
            checkable=state["checkable"],
            checked=state["checked"],
            action_key=action_key,
        ),
    )


def add_selected_annotation_style_actions(
    menu: QtWidgets.QMenu,
    state: SelectedAnnotationStyleContextState,
    *,
    select_color_callback,
    line_width_callback,
    enabled: bool,
) -> AnnotationStyleContextActions:
    color_action = None
    width_actions: dict[QtGui.QAction, float] = {}
    if state.show_line_width:
        line_width_menu = QtWidgets.QMenu(VIEW_CONTEXT_MENU_MENU_LINE_WIDTH, menu)
        menu.addMenu(line_width_menu)
        width_group = QtGui.QActionGroup(line_width_menu)
        width_group.setExclusive(True)
        checked_width = None
        if state.current_line_width is not None:
            rounded_width = round(state.current_line_width)
            if 1 <= rounded_width <= _MAX_LINE_WIDTH and math.isclose(
                state.current_line_width,
                float(rounded_width),
                rel_tol=0.0,
                abs_tol=1e-6,
            ):
                checked_width = rounded_width
        for width in range(1, 17):
            action = QtGui.QAction(
                VIEW_CONTEXT_MENU_ACTION_PX.format(width=width), line_width_menu
            )
            action.setCheckable(True)
            action.setChecked(width == checked_width)
            action.setData(float(width))
            action.setEnabled(enabled)
            width_group.addAction(action)
            line_width_menu.addAction(action)
            action.triggered.connect(
                lambda _checked=False, selected_width=float(width): line_width_callback(
                    selected_width
                )
            )
            width_actions[action] = float(width)
    if state.show_color:
        color_action = ContextMenuManager.add_action(
            menu,
            ContextMenuManager.action_spec(
                None,
                VIEW_CONTEXT_MENU_ACTION_SELECT_COLOR,
                callback=select_color_callback,
                enabled=enabled,
            ),
        )
    return AnnotationStyleContextActions(color_action, width_actions)


def add_context_command_submenu(
    menu: QtWidgets.QMenu,
    title: str,
    entries: tuple,
    trigger_fn,
    action_state_fn,
) -> ContextCommandSubmenu:
    submenu = QtWidgets.QMenu(title, menu)
    menu.addMenu(submenu)
    actions_by_key: dict[str, QtGui.QAction] = {}
    for entry in entries:
        if entry is None:
            submenu.addSeparator()
            continue
        label, action_key = entry
        actions_by_key[action_key] = add_context_command(
            submenu, label, action_key, trigger_fn, action_state_fn
        )
    return ContextCommandSubmenu(submenu, actions_by_key)


def _condition_menu_label(condition: Condition) -> str:
    name = condition.name or condition.uid
    if condition.ref_no:
        return f"{condition.ref_no} - {name}"
    return name


def add_reassign_condition_submenu(
    menu: QtWidgets.QMenu,
    conditions: dict[str, Condition],
    reassign_geometry_type: int,
    *,
    enabled: bool = True,
) -> ReassignConditionSubmenu:
    submenu = QtWidgets.QMenu(VIEW_CONTEXT_MENU_MENU_REASSIGN_CONDITION, menu)
    actions: dict[QtGui.QAction, str] = {}
    ordered = sorted(
        (
            condition
            for condition in conditions.values()
            if condition_matches_reassign_geometry(condition, reassign_geometry_type)
        ),
        key=lambda condition: (
            condition.ref_no,
            condition.name.lower(),
            condition.uid,
        ),
    )
    if not ordered:
        return ReassignConditionSubmenu(submenu, actions)
    menu.addMenu(submenu)
    submenu.setEnabled(enabled)

    def _add_condition_action(
        target_menu: QtWidgets.QMenu, condition: Condition
    ) -> QtGui.QAction:
        action = target_menu.addAction(_condition_menu_label(condition))
        action.setIcon(
            make_condition_color_icon(
                condition.color_fill,
                condition.pattern,
                not condition.layer_visible,
            )
        )
        actions[action] = condition.uid
        return action

    populate_compact_context_menu(
        submenu,
        ordered,
        _add_condition_action,
        before_render=actions.clear,
    )
    return ReassignConditionSubmenu(submenu, actions)


def add_common_context_submenus(
    menu: QtWidgets.QMenu,
    current_mode: int,
    trigger_fn,
    action_state_fn,
    has_overlay_image: bool | None = None,
) -> tuple[QtGui.QAction, QtGui.QAction]:
    tools_submenu = add_context_command_submenu(
        menu,
        VIEW_CONTEXT_MENU_TITLE_TOOLS,
        CONTEXT_TOOLS_ACTIONS,
        trigger_fn,
        action_state_fn,
    )
    apply_annotation_tool_icon_color(tools_submenu.actions_by_key)
    add_context_command_submenu(
        menu,
        VIEW_CONTEXT_MENU_TITLE_ZOOM,
        CONTEXT_ZOOM_ACTIONS,
        trigger_fn,
        action_state_fn,
    )
    add_context_command_submenu(
        menu,
        VIEW_CONTEXT_MENU_TITLE_ROTATE_FLIP,
        CONTEXT_ROTATE_FLIP_ACTIONS,
        trigger_fn,
        action_state_fn,
    )
    select_state = context_command_state(
        action_state_fn, ACTION_SELECT_OVERLAY_IMAGE, ACTION_SELECT_OVERLAY_IMAGE_LABEL
    )
    original_state = context_command_state(
        action_state_fn, ACTION_SHOW_ORIGINAL_IMAGE, ACTION_SHOW_ORIGINAL_IMAGE_LABEL
    )
    overlay_state = context_command_state(
        action_state_fn, ACTION_SHOW_OVERLAY_IMAGE, ACTION_SHOW_OVERLAY_IMAGE_LABEL
    )
    if has_overlay_image is None:
        has_overlay_image = overlay_state["enabled"] or overlay_state["checked"]
    _select_overlay_action, overlay_action, original_action = (
        add_overlay_submenu_with_select(
            menu,
            current_mode,
            lambda: trigger_context_command(trigger_fn, ACTION_SELECT_OVERLAY_IMAGE),
            select_state["enabled"],
            has_overlay_image,
            original_state["enabled"],
            overlay_state["enabled"],
        )
    )
    return overlay_action, original_action


def add_context_clipboard_actions(
    menu: QtWidgets.QMenu, trigger_fn, action_state_fn
) -> None:
    for label, action_key in CONTEXT_CLIPBOARD_ACTIONS:
        add_context_command(menu, label, action_key, trigger_fn, action_state_fn)


def add_context_page_actions(
    menu: QtWidgets.QMenu,
    trigger_fn,
    action_state_fn,
    separate_delete: bool = False,
) -> None:
    add_context_command(
        menu,
        VIEW_CONTEXT_MENU_LABEL_RENAME_PAGE,
        "rename_page",
        trigger_fn,
        action_state_fn,
    )
    if separate_delete:
        menu.addSeparator()
    add_context_command(
        menu,
        VIEW_CONTEXT_MENU_LABEL_DELETE_PAGE,
        ACTION_DELETE_PAGE,
        trigger_fn,
        action_state_fn,
    )
