from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui

from ..actions.action_ids import (
    ACTION_ADJUST_IMAGES,
    ACTION_ANNOTATION_WINDOW,
    ACTION_COPY,
    ACTION_CUT,
    ACTION_DELETE,
    ACTION_DUPLICATE,
    ACTION_LAYERS_SIDEBAR,
    ACTION_NEXT_PAGE,
    ACTION_OPEN_FILES,
    ACTION_PASTE,
    ACTION_PREVIOUS_PAGE,
    ACTION_REDO,
    ACTION_SELECT_ALL,
    ACTION_UNDO,
)
from ..texts import (
    ACTION_NEXT_PAGE_LABEL,
    ACTION_PAN_LABEL,
    ACTION_PREVIOUS_PAGE_LABEL,
    ACTION_ZOOM_LABEL,
    ANNOTATION_VIEW_WINDOW_ACTION_LABEL,
    COMPONENT_BUILDER_ACTION_COPY,
    COMPONENT_BUILDER_ACTION_CUT,
    COMPONENT_BUILDER_ACTION_DELETE,
    COMPONENT_BUILDER_ACTION_DUPLICATE,
    COMPONENT_BUILDER_ACTION_LAYERS_SIDEBAR,
    COMPONENT_BUILDER_ACTION_OPEN,
    COMPONENT_BUILDER_ACTION_PASTE,
    COMPONENT_BUILDER_ACTION_REDO,
    COMPONENT_BUILDER_ACTION_UNDO,
    MAIN_WINDOW_ACTION_SELECT_ALL,
    SHORTCUTS_LABEL_ACTION_ADD_TO_SELECTION,
    SHORTCUTS_LABEL_ACTION_ADJUST_PAGE_IMAGES,
    SHORTCUTS_LABEL_ACTION_APPLY_OVERLAY_ALIGNMENT,
    SHORTCUTS_LABEL_ACTION_CANCEL_ACTIVE_TOOL,
    SHORTCUTS_LABEL_ACTION_CANCEL_PATH_EDIT,
    SHORTCUTS_LABEL_ACTION_CLEAR_FILTER_BOX,
    SHORTCUTS_LABEL_ACTION_CLOSE_PANEL,
    SHORTCUTS_LABEL_ACTION_DELETE_3D_SELECTION,
    SHORTCUTS_LABEL_ACTION_FIND_PROJECT_BY_NAME,
    SHORTCUTS_LABEL_ACTION_MOVE_SELECTION,
    SHORTCUTS_LABEL_ACTION_MOVE_WITHOUT_SNAPPING,
    SHORTCUTS_LABEL_ACTION_ORBIT,
    SHORTCUTS_LABEL_ACTION_PAN_OR_ORBIT,
    SHORTCUTS_LABEL_ACTION_PRESSED_SNAP_ANGLE,
    SHORTCUTS_LABEL_ACTION_REMOVE_LAST_ALIGNMENT_POINT,
    SHORTCUTS_LABEL_ACTION_ROTATE_FREELY,
    SHORTCUTS_LABEL_ACTION_ROTATE_HANDLE,
    SHORTCUTS_LABEL_ACTION_ROTATE_IN_45_DEGREE_STEPS,
    SHORTCUTS_LABEL_ACTION_SCROLL_HORIZONTALLY,
    SHORTCUTS_LABEL_ACTION_SCROLL_VERTICALLY,
    SHORTCUTS_LABEL_ACTION_SELECT_IN_BOX,
    SHORTCUTS_LABEL_ACTION_SLOPE_ROTATE_HANDLE,
    SHORTCUTS_LABEL_ACTION_TOGGLE_IN_SELECTION,
    SHORTCUTS_LABEL_ACTION_TOGGLE_ZOOM_TOOL,
    SHORTCUTS_LABEL_ACTION_ZOOM_CURSOR,
    SHORTCUTS_LABEL_ACTION_ZOOM_IN_OR_OUT,
    SHORTCUTS_LABEL_ACTION_ZOOM_IN_OR_TO_BOX,
    SHORTCUTS_LABEL_ACTION_ZOOM_OUT,
    SHORTCUTS_LABEL_CATEGORY_3D_VIEW,
    SHORTCUTS_LABEL_CATEGORY_3D_VIEW_MOUSE,
    SHORTCUTS_LABEL_CATEGORY_DIALOGS,
    SHORTCUTS_LABEL_CATEGORY_EDIT,
    SHORTCUTS_LABEL_CATEGORY_FILE,
    SHORTCUTS_LABEL_CATEGORY_NAVIGATION,
    SHORTCUTS_LABEL_CATEGORY_PLAN_VIEW_MOUSE,
    SHORTCUTS_LABEL_CATEGORY_SELECTION,
    SHORTCUTS_LABEL_CATEGORY_TAKEOFFS_AND_TOOLS,
    SHORTCUTS_LABEL_CATEGORY_VIEW,
    SHORTCUTS_LABEL_CONTEXT_3D_VIEW,
    SHORTCUTS_LABEL_CONTEXT_3D_VIEW_WITH_SELECTION,
    SHORTCUTS_LABEL_CONTEXT_3D_VIEW_ZOOM_TOOL,
    SHORTCUTS_LABEL_CONTEXT_COVER_SHEET_PATH,
    SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
    SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ACTIVE_TOOL,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ADVANCED_MOUSE,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ALIGNING_OVERLAY,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_DRAGGING,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_PLACING,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ROTATING,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_SELECT_TOOL,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_SELECT_TOOL_ADVANCED_MOUSE,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_WITH_SELECTION,
    SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ZOOM_TOOL_ADVANCED_MOUSE,
    SHORTCUTS_LABEL_CONTEXT_POPUP_PANELS,
    SHORTCUTS_LABEL_CONTEXT_PROJECT_FILTER_BOX,
    SHORTCUTS_LABEL_CONTEXT_PROJECTS_LIST,
    SHORTCUTS_LABEL_GESTURE_CLICK_OR_RIGHT_CLICK,
    SHORTCUTS_LABEL_GESTURE_CTRL_CLICK,
    SHORTCUTS_LABEL_GESTURE_CTRL_WHEEL,
    SHORTCUTS_LABEL_GESTURE_DRAG,
    SHORTCUTS_LABEL_GESTURE_LEFT_DRAG,
    SHORTCUTS_LABEL_GESTURE_MIDDLE_CLICK,
    SHORTCUTS_LABEL_GESTURE_MIDDLE_DRAG,
    SHORTCUTS_LABEL_GESTURE_RIGHT_CLICK,
    SHORTCUTS_LABEL_GESTURE_RIGHT_DRAG,
    SHORTCUTS_LABEL_GESTURE_SHIFT_OR_CTRL_CLICK,
    SHORTCUTS_LABEL_GESTURE_SHIFT_WHEEL,
    SHORTCUTS_LABEL_GESTURE_WHEEL,
    SHORTCUTS_LABEL_KEYS_ARROW_KEYS,
    SHORTCUTS_LABEL_KEYS_HOLD_CTRL,
    SHORTCUTS_LABEL_KEYS_HOLD_SHIFT,
)
from .shortcut_manager import ShortcutManager

if TYPE_CHECKING:
    from collections.abc import Mapping

_Key = QtCore.Qt.Key
_Mod = QtCore.Qt.KeyboardModifier
KEY_CANCEL = _Key.Key_Escape
KEY_CLOSE_POPUP = _Key.Key_Escape
KEY_CANCEL_PATH_EDIT = _Key.Key_Escape
KEY_CLEAR_FILTER_BOX = _Key.Key_Escape
KEY_FIND_PROJECT = _Key.Key_F
KEY_DELETE_SELECTION = _Key.Key_Delete
KEY_UNDO = _Key.Key_Z
KEY_REDO = _Key.Key_Y
KEY_COPY = _Key.Key_C
KEY_PASTE = _Key.Key_V
KEY_DUPLICATE = _Key.Key_D
KEY_SELECT_ALL = _Key.Key_A
KEY_ROTATE = _Key.Key_R
KEY_ZOOM_MODIFIER = _Key.Key_Control
KEY_NUDGE_LEFT = _Key.Key_Left
KEY_NUDGE_RIGHT = _Key.Key_Right
KEY_NUDGE_UP = _Key.Key_Up
KEY_NUDGE_DOWN = _Key.Key_Down
KEY_APPLY_OVERLAY_ALIGNMENT = _Key.Key_Return
KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD = _Key.Key_Enter
KEY_REMOVE_ALIGNMENT_POINT = _Key.Key_Backspace
NUDGE_KEYS = frozenset({KEY_NUDGE_LEFT, KEY_NUDGE_RIGHT, KEY_NUDGE_UP, KEY_NUDGE_DOWN})
CATEGORY_ORDER = (
    SHORTCUTS_LABEL_CATEGORY_FILE,
    SHORTCUTS_LABEL_CATEGORY_EDIT,
    SHORTCUTS_LABEL_CATEGORY_SELECTION,
    SHORTCUTS_LABEL_CATEGORY_VIEW,
    SHORTCUTS_LABEL_CATEGORY_NAVIGATION,
    SHORTCUTS_LABEL_CATEGORY_TAKEOFFS_AND_TOOLS,
    SHORTCUTS_LABEL_CATEGORY_3D_VIEW,
    SHORTCUTS_LABEL_CATEGORY_DIALOGS,
    SHORTCUTS_LABEL_CATEGORY_PLAN_VIEW_MOUSE,
    SHORTCUTS_LABEL_CATEGORY_3D_VIEW_MOUSE,
)
GESTURE_CATEGORIES = frozenset(
    {SHORTCUTS_LABEL_CATEGORY_PLAN_VIEW_MOUSE, SHORTCUTS_LABEL_CATEGORY_3D_VIEW_MOUSE}
)
_NATIVE = QtGui.QKeySequence.SequenceFormat.NativeText


@dataclass(frozen=True)
class ShortcutEntry:
    entry_id: str
    category: str
    action: str
    context: str
    action_key: str | None = None
    key: QtCore.Qt.Key | None = None
    modifiers: QtCore.Qt.KeyboardModifier = _Mod.NoModifier
    keys_label: str | None = None
    handler_keys: tuple[str, ...] = ()

    @property
    def gesture(self) -> bool:
        return self.category in GESTURE_CATEGORIES


def _action(
    entry_id,
    category,
    action,
    context,
    action_key,
    key=None,
    modifiers=_Mod.NoModifier,
    handler_keys=(),
):
    return ShortcutEntry(
        entry_id,
        category,
        action,
        context,
        action_key=action_key,
        key=key,
        modifiers=modifiers,
        handler_keys=handler_keys,
    )


def _key(
    entry_id, category, action, context, key, modifiers=_Mod.NoModifier, handler_keys=()
):
    return ShortcutEntry(
        entry_id,
        category,
        action,
        context,
        key=key,
        modifiers=modifiers,
        handler_keys=handler_keys,
    )


def _labelled(entry_id, category, action, context, keys_label, handler_keys=()):
    return ShortcutEntry(
        entry_id,
        category,
        action,
        context,
        keys_label=keys_label,
        handler_keys=handler_keys,
    )


_FILE = SHORTCUTS_LABEL_CATEGORY_FILE
_EDIT = SHORTCUTS_LABEL_CATEGORY_EDIT
_SELECTION = SHORTCUTS_LABEL_CATEGORY_SELECTION
_VIEW = SHORTCUTS_LABEL_CATEGORY_VIEW
_NAVIGATION = SHORTCUTS_LABEL_CATEGORY_NAVIGATION
_TOOLS = SHORTCUTS_LABEL_CATEGORY_TAKEOFFS_AND_TOOLS
_VIEW_3D = SHORTCUTS_LABEL_CATEGORY_3D_VIEW
_DIALOGS = SHORTCUTS_LABEL_CATEGORY_DIALOGS
_PLAN_MOUSE = SHORTCUTS_LABEL_CATEGORY_PLAN_VIEW_MOUSE
_MOUSE_3D = SHORTCUTS_LABEL_CATEGORY_3D_VIEW_MOUSE
_CTRL = _Mod.ControlModifier
SHORTCUT_ENTRIES = (
    _action(
        "file.open",
        _FILE,
        COMPONENT_BUILDER_ACTION_OPEN,
        SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
        ACTION_OPEN_FILES,
    ),
    _action(
        "edit.undo",
        _EDIT,
        COMPONENT_BUILDER_ACTION_UNDO,
        SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
        ACTION_UNDO,
        KEY_UNDO,
        _CTRL,
        handler_keys=("KEY_UNDO",),
    ),
    _action(
        "edit.redo",
        _EDIT,
        COMPONENT_BUILDER_ACTION_REDO,
        SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
        ACTION_REDO,
        KEY_REDO,
        _CTRL,
        handler_keys=("KEY_REDO",),
    ),
    _action(
        "edit.cut",
        _EDIT,
        COMPONENT_BUILDER_ACTION_CUT,
        SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
        ACTION_CUT,
    ),
    _action(
        "edit.copy",
        _EDIT,
        COMPONENT_BUILDER_ACTION_COPY,
        SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
        ACTION_COPY,
        KEY_COPY,
        _CTRL,
        handler_keys=("KEY_COPY",),
    ),
    _action(
        "edit.paste",
        _EDIT,
        COMPONENT_BUILDER_ACTION_PASTE,
        SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
        ACTION_PASTE,
        KEY_PASTE,
        _CTRL,
        handler_keys=("KEY_PASTE",),
    ),
    _action(
        "edit.duplicate",
        _EDIT,
        COMPONENT_BUILDER_ACTION_DUPLICATE,
        SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
        ACTION_DUPLICATE,
        KEY_DUPLICATE,
        _CTRL,
        handler_keys=("KEY_DUPLICATE",),
    ),
    _action(
        "edit.delete",
        _EDIT,
        COMPONENT_BUILDER_ACTION_DELETE,
        SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
        ACTION_DELETE,
        KEY_DELETE_SELECTION,
        handler_keys=("KEY_DELETE_SELECTION",),
    ),
    _action(
        "selection.select_all",
        _SELECTION,
        MAIN_WINDOW_ACTION_SELECT_ALL,
        SHORTCUTS_LABEL_CONTEXT_MAIN_AND_DETACHED_WINDOWS,
        ACTION_SELECT_ALL,
        KEY_SELECT_ALL,
        _CTRL,
        handler_keys=("KEY_SELECT_ALL",),
    ),
    _action(
        "view.layers_sidebar",
        _VIEW,
        COMPONENT_BUILDER_ACTION_LAYERS_SIDEBAR,
        SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
        ACTION_LAYERS_SIDEBAR,
    ),
    _action(
        "view.annotation_window",
        _VIEW,
        ANNOTATION_VIEW_WINDOW_ACTION_LABEL,
        SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
        ACTION_ANNOTATION_WINDOW,
    ),
    _action(
        "view.adjust_images",
        _VIEW,
        SHORTCUTS_LABEL_ACTION_ADJUST_PAGE_IMAGES,
        SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
        ACTION_ADJUST_IMAGES,
    ),
    _action(
        "navigation.next_page",
        _NAVIGATION,
        ACTION_NEXT_PAGE_LABEL,
        SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
        ACTION_NEXT_PAGE,
    ),
    _action(
        "navigation.previous_page",
        _NAVIGATION,
        ACTION_PREVIOUS_PAGE_LABEL,
        SHORTCUTS_LABEL_CONTEXT_MAIN_WINDOW,
        ACTION_PREVIOUS_PAGE,
    ),
    _key(
        "tools.rotate",
        _TOOLS,
        SHORTCUTS_LABEL_ACTION_ROTATE_HANDLE,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_WITH_SELECTION,
        KEY_ROTATE,
        _CTRL,
        handler_keys=("KEY_ROTATE",),
    ),
    _key(
        "tools.slope_rotate",
        _TOOLS,
        SHORTCUTS_LABEL_ACTION_SLOPE_ROTATE_HANDLE,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_WITH_SELECTION,
        KEY_ROTATE,
        _CTRL | _Mod.ShiftModifier,
        handler_keys=("KEY_ROTATE",),
    ),
    _key(
        "tools.cancel",
        _TOOLS,
        SHORTCUTS_LABEL_ACTION_CANCEL_ACTIVE_TOOL,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ACTIVE_TOOL,
        KEY_CANCEL,
        handler_keys=("KEY_CANCEL",),
    ),
    _key(
        "tools.apply_overlay_alignment",
        _TOOLS,
        SHORTCUTS_LABEL_ACTION_APPLY_OVERLAY_ALIGNMENT,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ALIGNING_OVERLAY,
        KEY_APPLY_OVERLAY_ALIGNMENT,
        handler_keys=("KEY_APPLY_OVERLAY_ALIGNMENT",),
    ),
    _key(
        "tools.apply_overlay_alignment_keypad",
        _TOOLS,
        SHORTCUTS_LABEL_ACTION_APPLY_OVERLAY_ALIGNMENT,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ALIGNING_OVERLAY,
        KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD,
        handler_keys=("KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD",),
    ),
    _key(
        "tools.remove_alignment_point",
        _TOOLS,
        SHORTCUTS_LABEL_ACTION_REMOVE_LAST_ALIGNMENT_POINT,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ALIGNING_OVERLAY,
        KEY_REMOVE_ALIGNMENT_POINT,
        handler_keys=("KEY_REMOVE_ALIGNMENT_POINT",),
    ),
    _labelled(
        "tools.move_selection",
        _TOOLS,
        SHORTCUTS_LABEL_ACTION_MOVE_SELECTION,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_WITH_SELECTION,
        SHORTCUTS_LABEL_KEYS_ARROW_KEYS,
        handler_keys=(
            "NUDGE_KEYS",
            "KEY_NUDGE_LEFT",
            "KEY_NUDGE_RIGHT",
            "KEY_NUDGE_UP",
            "KEY_NUDGE_DOWN",
        ),
    ),
    _key(
        "3d.delete",
        _VIEW_3D,
        SHORTCUTS_LABEL_ACTION_DELETE_3D_SELECTION,
        SHORTCUTS_LABEL_CONTEXT_3D_VIEW_WITH_SELECTION,
        KEY_DELETE_SELECTION,
        handler_keys=("KEY_DELETE_SELECTION",),
    ),
    _key(
        "dialogs.close_popup",
        _DIALOGS,
        SHORTCUTS_LABEL_ACTION_CLOSE_PANEL,
        SHORTCUTS_LABEL_CONTEXT_POPUP_PANELS,
        KEY_CLOSE_POPUP,
        handler_keys=("KEY_CLOSE_POPUP",),
    ),
    _key(
        "dialogs.cover_sheet_path",
        _DIALOGS,
        SHORTCUTS_LABEL_ACTION_CANCEL_PATH_EDIT,
        SHORTCUTS_LABEL_CONTEXT_COVER_SHEET_PATH,
        KEY_CANCEL_PATH_EDIT,
        handler_keys=("KEY_CANCEL_PATH_EDIT",),
    ),
    _key(
        "navigation.find_project",
        _NAVIGATION,
        SHORTCUTS_LABEL_ACTION_FIND_PROJECT_BY_NAME,
        SHORTCUTS_LABEL_CONTEXT_PROJECTS_LIST,
        KEY_FIND_PROJECT,
        _CTRL,
        handler_keys=("KEY_FIND_PROJECT",),
    ),
    _key(
        "navigation.clear_project_filter",
        _NAVIGATION,
        SHORTCUTS_LABEL_ACTION_CLEAR_FILTER_BOX,
        SHORTCUTS_LABEL_CONTEXT_PROJECT_FILTER_BOX,
        KEY_CLEAR_FILTER_BOX,
        handler_keys=("KEY_CLEAR_FILTER_BOX",),
    ),
    _labelled(
        "plan_mouse.wheel",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_SCROLL_VERTICALLY,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW,
        SHORTCUTS_LABEL_GESTURE_WHEEL,
    ),
    _labelled(
        "plan_mouse.ctrl_wheel",
        _PLAN_MOUSE,
        ACTION_ZOOM_LABEL,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ADVANCED_MOUSE,
        SHORTCUTS_LABEL_GESTURE_CTRL_WHEEL,
    ),
    _labelled(
        "plan_mouse.shift_wheel",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_SCROLL_HORIZONTALLY,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ADVANCED_MOUSE,
        SHORTCUTS_LABEL_GESTURE_SHIFT_WHEEL,
    ),
    _labelled(
        "plan_mouse.hold_ctrl",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_ZOOM_CURSOR,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ADVANCED_MOUSE,
        SHORTCUTS_LABEL_KEYS_HOLD_CTRL,
        handler_keys=("KEY_ZOOM_MODIFIER",),
    ),
    _labelled(
        "plan_mouse.ctrl_click_zoom",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_ZOOM_IN_OR_TO_BOX,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_SELECT_TOOL_ADVANCED_MOUSE,
        SHORTCUTS_LABEL_GESTURE_CTRL_CLICK,
    ),
    _labelled(
        "plan_mouse.right_click",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_ZOOM_OUT,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ZOOM_TOOL_ADVANCED_MOUSE,
        SHORTCUTS_LABEL_GESTURE_RIGHT_CLICK,
    ),
    _labelled(
        "plan_mouse.right_drag",
        _PLAN_MOUSE,
        ACTION_PAN_LABEL,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ADVANCED_MOUSE,
        SHORTCUTS_LABEL_GESTURE_RIGHT_DRAG,
    ),
    _labelled(
        "plan_mouse.middle_click",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_TOGGLE_ZOOM_TOOL,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ADVANCED_MOUSE,
        SHORTCUTS_LABEL_GESTURE_MIDDLE_CLICK,
    ),
    _labelled(
        "plan_mouse.multi_select",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_TOGGLE_IN_SELECTION,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_SELECT_TOOL,
        SHORTCUTS_LABEL_GESTURE_SHIFT_OR_CTRL_CLICK,
    ),
    _labelled(
        "plan_mouse.box_select",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_SELECT_IN_BOX,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_SELECT_TOOL,
        SHORTCUTS_LABEL_GESTURE_DRAG,
    ),
    _labelled(
        "plan_mouse.placing_shift",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_PRESSED_SNAP_ANGLE,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_PLACING,
        SHORTCUTS_LABEL_KEYS_HOLD_SHIFT,
    ),
    _labelled(
        "plan_mouse.dragging_shift",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_MOVE_WITHOUT_SNAPPING,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_DRAGGING,
        SHORTCUTS_LABEL_KEYS_HOLD_SHIFT,
    ),
    _labelled(
        "plan_mouse.rotating_shift",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_ROTATE_FREELY,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ROTATING,
        SHORTCUTS_LABEL_KEYS_HOLD_SHIFT,
    ),
    _labelled(
        "plan_mouse.rotating_ctrl",
        _PLAN_MOUSE,
        SHORTCUTS_LABEL_ACTION_ROTATE_IN_45_DEGREE_STEPS,
        SHORTCUTS_LABEL_CONTEXT_PLAN_VIEW_ROTATING,
        SHORTCUTS_LABEL_KEYS_HOLD_CTRL,
    ),
    _labelled(
        "mouse_3d.left_drag",
        _MOUSE_3D,
        SHORTCUTS_LABEL_ACTION_ORBIT,
        SHORTCUTS_LABEL_CONTEXT_3D_VIEW,
        SHORTCUTS_LABEL_GESTURE_LEFT_DRAG,
    ),
    _labelled(
        "mouse_3d.right_drag",
        _MOUSE_3D,
        SHORTCUTS_LABEL_ACTION_PAN_OR_ORBIT,
        SHORTCUTS_LABEL_CONTEXT_3D_VIEW,
        SHORTCUTS_LABEL_GESTURE_RIGHT_DRAG,
    ),
    _labelled(
        "mouse_3d.wheel",
        _MOUSE_3D,
        ACTION_ZOOM_LABEL,
        SHORTCUTS_LABEL_CONTEXT_3D_VIEW,
        SHORTCUTS_LABEL_GESTURE_WHEEL,
    ),
    _labelled(
        "mouse_3d.multi_select",
        _MOUSE_3D,
        SHORTCUTS_LABEL_ACTION_ADD_TO_SELECTION,
        SHORTCUTS_LABEL_CONTEXT_3D_VIEW,
        SHORTCUTS_LABEL_GESTURE_SHIFT_OR_CTRL_CLICK,
    ),
    _labelled(
        "mouse_3d.zoom_tool_click",
        _MOUSE_3D,
        SHORTCUTS_LABEL_ACTION_ZOOM_IN_OR_OUT,
        SHORTCUTS_LABEL_CONTEXT_3D_VIEW_ZOOM_TOOL,
        SHORTCUTS_LABEL_GESTURE_CLICK_OR_RIGHT_CLICK,
    ),
    _labelled(
        "mouse_3d.zoom_tool_middle_drag",
        _MOUSE_3D,
        ACTION_PAN_LABEL,
        SHORTCUTS_LABEL_CONTEXT_3D_VIEW_ZOOM_TOOL,
        SHORTCUTS_LABEL_GESTURE_MIDDLE_DRAG,
    ),
)
_ENTRIES_BY_ID = {entry.entry_id: entry for entry in SHORTCUT_ENTRIES}


def entry(entry_id: str) -> ShortcutEntry:
    return _ENTRIES_BY_ID[entry_id]


def display_keys(
    shortcut: ShortcutEntry, actions: Mapping[str, QtGui.QAction] | None = None
) -> str:
    if shortcut.action_key is not None:
        action = (actions or {}).get(shortcut.action_key)
        sequence = (
            action.shortcut()
            if action is not None
            else ShortcutManager.sequence(shortcut.action_key)
        )
        return sequence.toString(_NATIVE)
    if shortcut.key is not None:
        combination = QtCore.QKeyCombination(shortcut.modifiers, shortcut.key)
        return QtGui.QKeySequence(combination).toString(_NATIVE)
    return shortcut.keys_label or ""
