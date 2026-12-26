from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import ClassVar

from .annotation import (
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_TEXT,
)
from .annotation_style import AnnotationStyle

_SIZE_DIMENSIONS = 2
_TOOLBAR_NAMES_SCHEMA_VERSION = 4
_SIDEBAR_PANELS_SCHEMA_VERSION = 5
_RENAMED_TOOLBARS = {
    "page_navigation_toolbar": "navigation_toolbar",
    "cursor_tools_toolbar": "tools_toolbar",
    "annotation_tools_toolbar": "annotation_toolbar",
    "view_controls_toolbar": "zoom_toolbar",
    "page_settings_toolbar": "settings_toolbar",
    "overlay_tools_toolbar": "overlay_toolbar",
    "plan_tools_toolbar": "takeoff_tools_toolbar",
}
_OLD_TAKEOFF_TOOLS_VISIBLE_KEY = "plan_tools_toolbar_visible"
_TAKEOFF_TOOLS_VISIBLE_KEY = "takeoff_tools_toolbar_visible"
_MAX_PANE_LENGTH = 100_000
_MIN_COLUMN_WIDTH = 30
_MAX_COLUMN_WIDTH = 2000


WORKSPACE_ACTIVE_VIEW_2D = "2d"
WORKSPACE_ACTIVE_VIEW_3D = "3d"
WORKSPACE_VALID_ACTIVE_VIEWS = frozenset(
    {WORKSPACE_ACTIVE_VIEW_2D, WORKSPACE_ACTIVE_VIEW_3D}
)
WORKSPACE_KEY_SCHEMA_VERSION = "schema_version"
WORKSPACE_KEY_MAIN_WINDOW = "main_window"
WORKSPACE_KEY_TAKEOFF_WORKSPACE = "takeoff_workspace"
WORKSPACE_KEY_PROJECT_WORKSPACE = "project_workspace"
WORKSPACE_KEY_TOOLBAR_VISIBILITY = "toolbar_visibility"
WORKSPACE_KEY_DETACHED_WINDOWS = "detached_windows"
WORKSPACE_KEY_HEADER_LAYOUTS = "header_layouts"
WORKSPACE_KEY_DIALOG_SIZES = "dialog_sizes"
WORKSPACE_KEY_DIALOG_MAXIMIZED = "dialog_maximized"
WORKSPACE_KEY_DOCK_LAYOUTS = "dock_layouts"
WORKSPACE_KEY_ACTIVE_VIEW = "active_view"
WORKSPACE_KEY_SELECTED_NODE = "selected_node"
WORKSPACE_KEY_KIND = "kind"
WORKSPACE_KEY_FILE_PATH = "file_path"
WORKSPACE_KEY_PROJECT_UID = "project_uid"
WORKSPACE_KEY_BID_UID = "bid_uid"
WORKSPACE_NODE_KIND_DATABASE = "database"
WORKSPACE_NODE_KIND_PROJECT = "project"
WORKSPACE_NODE_KIND_BID = "bid"
WORKSPACE_SELECTED_NODE_KINDS = frozenset(
    {
        WORKSPACE_NODE_KIND_DATABASE,
        WORKSPACE_NODE_KIND_PROJECT,
        WORKSPACE_NODE_KIND_BID,
    }
)
_PARTS_CHECKED_ELSEWHERE = frozenset(
    {WORKSPACE_KEY_SCHEMA_VERSION, WORKSPACE_KEY_DOCK_LAYOUTS, "annotation_styles"}
)
_PARTS_WITHOUT_UNKNOWN_ENTRIES = frozenset(
    {
        WORKSPACE_KEY_DIALOG_SIZES,
        WORKSPACE_KEY_DIALOG_MAXIMIZED,
        f"{WORKSPACE_KEY_TAKEOFF_WORKSPACE}.dropdown_popup_sizes",
    }
)
_FULLY_CONFIG_OWNED_ANNOTATION_STYLE_KEYS = frozenset(
    {
        ANNOTATION_TYPE_DIMENSION,
        ANNOTATION_TYPE_HIGHLIGHT,
        ANNOTATION_TYPE_HOTLINK,
    }
)


def _coerce_optional_str(value) -> str | None:
    if value in (None, ""):
        return None
    return str(value)


def _coerce_bool(value, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _coerce_int_list(value) -> list[int]:
    if not isinstance(value, list):
        return []
    result: list[int] = []
    for item in value:
        try:
            result.append(max(0, int(item)))
        except (TypeError, ValueError, OverflowError):
            continue
    return result


def _coerce_size_dict(value) -> dict[str, list[int]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, list[int]] = {}
    for key, raw_size in value.items():
        size = _coerce_int_list(raw_size)
        if len(size) >= _SIZE_DIMENSIONS and size[0] > 0 and size[1] > 0:
            result[str(key)] = size[:2]
    return result


def _coerce_dock_layouts(value) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        return {"": json.dumps(value)}
    return {
        str(key): layout if isinstance(layout, str) else json.dumps(layout)
        for key, layout in value.items()
    }


def _rename_in(value, names: dict[str, str]):
    if isinstance(value, str):
        return names.get(value, value)
    if isinstance(value, list):
        return [_rename_in(item, names) for item in value]
    if isinstance(value, dict):
        return {
            names.get(key, key): _rename_in(item, names) for key, item in value.items()
        }
    return value


def _rename_toolbars_in_layout(layout: str) -> str:
    try:
        return _layout_with_renamed_toolbars(layout)
    except (ValueError, RecursionError):
        return layout


def _layout_with_renamed_toolbars(layout: str) -> str:
    saved = json.loads(layout)
    items = saved.get("items") if isinstance(saved, dict) else None
    if not isinstance(items, dict):
        return layout
    names = {
        old: new
        for old, new in _RENAMED_TOOLBARS.items()
        if old in items and new not in items
    }
    return json.dumps(_rename_in(saved, names)) if names else layout


def _with_renamed_toolbars(data: dict) -> dict:
    migrated = dict(data)
    visibility = data.get(WORKSPACE_KEY_TOOLBAR_VISIBILITY)
    if isinstance(visibility, dict) and _OLD_TAKEOFF_TOOLS_VISIBLE_KEY in visibility:
        migrated[WORKSPACE_KEY_TOOLBAR_VISIBILITY] = {
            _TAKEOFF_TOOLS_VISIBLE_KEY: visibility[_OLD_TAKEOFF_TOOLS_VISIBLE_KEY],
            **visibility,
        }
    layouts = data.get(WORKSPACE_KEY_DOCK_LAYOUTS)
    if isinstance(layouts, dict):
        migrated[WORKSPACE_KEY_DOCK_LAYOUTS] = {
            tab: _rename_toolbars_in_layout(layout)
            for tab, layout in _coerce_dock_layouts(layouts).items()
        }
    return migrated


def _coerce_bool_dict(value) -> dict[str, bool]:
    if not isinstance(value, dict):
        return {}
    return {
        str(key): raw_value
        for key, raw_value in value.items()
        if isinstance(raw_value, bool)
    }


def _coerce_positive_int_dict(value) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, int] = {}
    for key, raw_value in value.items():
        try:
            width = int(raw_value)
        except (TypeError, ValueError, OverflowError):
            continue
        if width > 0:
            result[str(key)] = width
    return result


def _coerce_str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if item not in (None, "")]


def _coerce_header_order(value) -> list[str] | None:
    if not isinstance(value, list):
        return None
    if any(not isinstance(item, str) or not item for item in value):
        return None
    if len(set(value)) != len(value):
        return None
    return list(value)


def _load_workspace_annotation_styles(value) -> dict[str, AnnotationStyle]:
    if not isinstance(value, dict):
        return {}
    styles: dict[str, AnnotationStyle] = {}
    for raw_key, raw_style in value.items():
        key = str(raw_key)
        if key in _FULLY_CONFIG_OWNED_ANNOTATION_STYLE_KEYS:
            continue
        style = AnnotationStyle.from_dict(raw_style)
        if key == ANNOTATION_TYPE_TEXT:
            style = AnnotationStyle(text_align=style.text_align)
        styles[key] = style
    return styles


def _is_same_kind(saved: object, kept: object) -> bool:
    if saved is None:
        return True
    if kept is None:
        return isinstance(saved, (str, list, dict))
    if isinstance(kept, bool) or isinstance(saved, bool):
        return isinstance(kept, bool) and isinstance(saved, bool)
    if isinstance(kept, int):
        return isinstance(saved, (int, float))
    return isinstance(saved, type(kept))


def _unreadable_parts(saved: dict, kept: dict, parent: str = "") -> list[str]:
    unreadable = []
    for key, value in saved.items():
        if key in _PARTS_CHECKED_ELSEWHERE:
            continue
        name = f"{parent}.{key}" if parent else key
        if key not in kept:
            if parent in _PARTS_WITHOUT_UNKNOWN_ENTRIES and parent not in unreadable:
                unreadable.append(parent)
        elif not _is_same_kind(value, kept[key]):
            unreadable.append(name)
        elif isinstance(value, dict) and isinstance(kept[key], dict):
            unreadable.extend(_unreadable_parts(value, kept[key], name))
    return unreadable


@dataclass
class HeaderLayoutState:
    widths: dict[str, int] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    sort_column: str | None = None
    sort_descending: bool = False

    def to_dict(self) -> dict:
        order = _coerce_header_order(self.order)
        if order is None:
            return {
                "widths": {},
                "order": [],
                "sort_column": None,
                "sort_descending": False,
            }
        return {
            "widths": {
                key: width
                for key, width in _coerce_positive_int_dict(self.widths).items()
                if _MIN_COLUMN_WIDTH <= width <= _MAX_COLUMN_WIDTH
            },
            "order": order,
            "sort_column": _coerce_optional_str(self.sort_column),
            "sort_descending": bool(self.sort_descending),
        }

    @classmethod
    def from_dict(cls, data: dict) -> HeaderLayoutState:
        if not isinstance(data, dict):
            return cls()
        order = _coerce_header_order(data.get("order", []))
        if order is None:
            return cls()
        return cls(
            widths={
                key: width
                for key, width in _coerce_positive_int_dict(data.get("widths")).items()
                if _MIN_COLUMN_WIDTH <= width <= _MAX_COLUMN_WIDTH
            },
            order=order,
            sort_column=_coerce_optional_str(data.get("sort_column")),
            sort_descending=_coerce_bool(data.get("sort_descending"), False),
        )


@dataclass
class MainWindowWorkspaceState:
    geometry_b64: str | None = None
    state_b64: str | None = None
    is_maximized: bool = True
    status_bar_visible: bool = True

    def to_dict(self) -> dict:
        return {
            "geometry_b64": self.geometry_b64,
            "state_b64": self.state_b64,
            "is_maximized": self.is_maximized,
            "status_bar_visible": self.status_bar_visible,
        }

    @classmethod
    def from_dict(cls, data: dict) -> MainWindowWorkspaceState:
        if not isinstance(data, dict):
            return cls()
        return cls(
            geometry_b64=_coerce_optional_str(data.get("geometry_b64")),
            state_b64=_coerce_optional_str(data.get("state_b64")),
            is_maximized=_coerce_bool(data.get("is_maximized"), True),
            status_bar_visible=_coerce_bool(data.get("status_bar_visible"), True),
        )


def _saved_pane_lengths(value) -> tuple[int, int]:
    lengths = _coerce_int_list(value)
    if len(lengths) != _SIZE_DIMENSIONS or max(lengths) > _MAX_PANE_LENGTH:
        return 0, 0
    return lengths[0], lengths[1]


def _saved_visibility(value) -> bool | None:
    return value if isinstance(value, bool) else None


@dataclass(frozen=True)
class SavedSidebars:
    column_width: int = 0
    pan_height: int = 0
    conditions_height: int = 0
    layers_height: int = 0
    pan_visible: bool | None = None
    conditions_visible: bool | None = None
    layers_visible: bool | None = None

    def to_dict(self) -> dict:
        return {
            "takeoff_splitter_sizes": [self.column_width, 0],
            "left_column_pan_first_sizes": [self.pan_height, 0],
            "left_splitter_sizes": [self.conditions_height, self.layers_height],
            "pan_sidebar_visible": self.pan_visible,
            "conditions_sidebar_visible": self.conditions_visible,
            "layers_sidebar_visible": self.layers_visible,
        }

    @classmethod
    def from_dict(cls, data) -> SavedSidebars | None:
        if not isinstance(data, dict):
            return None
        column_width, _ = _saved_pane_lengths(data.get("takeoff_splitter_sizes"))
        pan_height, _ = _saved_pane_lengths(data.get("left_column_pan_first_sizes"))
        conditions_height, layers_height = _saved_pane_lengths(
            data.get("left_splitter_sizes")
        )
        saved = cls(
            column_width=column_width,
            pan_height=pan_height,
            conditions_height=conditions_height,
            layers_height=layers_height,
            pan_visible=_saved_visibility(data.get("pan_sidebar_visible")),
            conditions_visible=_saved_visibility(
                data.get("conditions_sidebar_visible")
            ),
            layers_visible=_saved_visibility(data.get("layers_sidebar_visible")),
        )
        return saved if saved != cls() else None


@dataclass
class TakeoffWorkspaceState:
    VALID_ACTIVE_VIEWS: ClassVar[frozenset[str]] = WORKSPACE_VALID_ACTIVE_VIEWS
    active_view: str = WORKSPACE_ACTIVE_VIEW_3D
    view_2d_tab_visible: bool = True
    view_3d_tab_visible: bool = True
    dropdown_popup_sizes: dict[str, list[int]] = field(default_factory=dict)
    conditions_group_by_type: bool = True
    summary_group_by_area: bool = True
    summary_group_by_type: bool = True
    summary_group_by_page: bool = False
    annotation_styles: dict[str, AnnotationStyle] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            WORKSPACE_KEY_ACTIVE_VIEW: self.active_view,
            "view_2d_tab_visible": self.view_2d_tab_visible,
            "view_3d_tab_visible": self.view_3d_tab_visible,
            "dropdown_popup_sizes": {
                str(key): list(value)
                for key, value in self.dropdown_popup_sizes.items()
            },
            "conditions_group_by_type": self.conditions_group_by_type,
            "summary_group_by_area": self.summary_group_by_area,
            "summary_group_by_type": self.summary_group_by_type,
            "summary_group_by_page": self.summary_group_by_page,
            "annotation_styles": {
                str(key): (
                    {"text_align": style.text_align}
                    if str(key) == ANNOTATION_TYPE_TEXT
                    else style.to_dict()
                )
                for key, style in self.annotation_styles.items()
                if str(key) not in _FULLY_CONFIG_OWNED_ANNOTATION_STYLE_KEYS
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> TakeoffWorkspaceState:
        if not isinstance(data, dict):
            return cls()
        active_view = str(
            data.get(WORKSPACE_KEY_ACTIVE_VIEW, WORKSPACE_ACTIVE_VIEW_3D)
        ).lower()
        if active_view not in cls.VALID_ACTIVE_VIEWS:
            active_view = WORKSPACE_ACTIVE_VIEW_3D
        return cls(
            active_view=active_view,
            view_2d_tab_visible=_coerce_bool(data.get("view_2d_tab_visible"), True),
            view_3d_tab_visible=_coerce_bool(data.get("view_3d_tab_visible"), True),
            dropdown_popup_sizes=_coerce_size_dict(data.get("dropdown_popup_sizes")),
            conditions_group_by_type=_coerce_bool(
                data.get("conditions_group_by_type"), True
            ),
            summary_group_by_area=_coerce_bool(data.get("summary_group_by_area"), True),
            summary_group_by_type=_coerce_bool(data.get("summary_group_by_type"), True),
            summary_group_by_page=_coerce_bool(
                data.get("summary_group_by_page"), False
            ),
            annotation_styles=_load_workspace_annotation_styles(
                data.get("annotation_styles")
            ),
        )


@dataclass
class ProjectTreeSelectionState:
    kind: str
    file_path: str
    bid_uid: str | None = None
    project_uid: str | None = None

    def to_dict(self) -> dict:
        return {
            WORKSPACE_KEY_KIND: self.kind,
            WORKSPACE_KEY_FILE_PATH: self.file_path,
            WORKSPACE_KEY_BID_UID: self.bid_uid,
            WORKSPACE_KEY_PROJECT_UID: self.project_uid,
        }

    @classmethod
    def from_dict(cls, data) -> ProjectTreeSelectionState | None:
        if not isinstance(data, dict):
            return None
        kind = _coerce_optional_str(data.get(WORKSPACE_KEY_KIND))
        file_path = _coerce_optional_str(data.get(WORKSPACE_KEY_FILE_PATH))
        if kind not in WORKSPACE_SELECTED_NODE_KINDS or not file_path:
            return None
        bid_uid = _coerce_optional_str(data.get(WORKSPACE_KEY_BID_UID))
        project_uid = _coerce_optional_str(data.get(WORKSPACE_KEY_PROJECT_UID))
        if kind == WORKSPACE_NODE_KIND_BID and not bid_uid:
            return None
        if kind == WORKSPACE_NODE_KIND_PROJECT and not project_uid:
            return None
        return cls(
            kind=kind,
            file_path=file_path,
            bid_uid=bid_uid if kind == WORKSPACE_NODE_KIND_BID else None,
            project_uid=(project_uid if kind == WORKSPACE_NODE_KIND_PROJECT else None),
        )


@dataclass
class ProjectWorkspaceState:
    expanded_node_keys: list[str] | None = None
    group_by_job_status: bool = False
    selected_node: ProjectTreeSelectionState | None = None

    def to_dict(self) -> dict:
        return {
            "expanded_node_keys": (
                list(self.expanded_node_keys)
                if self.expanded_node_keys is not None
                else None
            ),
            "group_by_job_status": self.group_by_job_status,
            WORKSPACE_KEY_SELECTED_NODE: (
                self.selected_node.to_dict() if self.selected_node else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict) -> ProjectWorkspaceState:
        if not isinstance(data, dict):
            return cls()
        return cls(
            expanded_node_keys=(
                _coerce_str_list(data.get("expanded_node_keys"))
                if data.get("expanded_node_keys") is not None
                else None
            ),
            group_by_job_status=_coerce_bool(data.get("group_by_job_status"), False),
            selected_node=ProjectTreeSelectionState.from_dict(
                data.get(WORKSPACE_KEY_SELECTED_NODE)
            ),
        )


@dataclass
class DetachedWindowState:
    open: bool = False
    geometry_b64: str | None = None
    is_maximized: bool = False
    is_fullscreen: bool = False

    def to_dict(self) -> dict:
        return {
            "open": self.open,
            "geometry_b64": self.geometry_b64,
            "is_maximized": self.is_maximized,
            "is_fullscreen": self.is_fullscreen,
        }

    @classmethod
    def from_dict(cls, data: dict) -> DetachedWindowState:
        if not isinstance(data, dict):
            return cls()
        if not data:
            return cls()
        return cls(
            open=_coerce_bool(data.get("open"), False),
            geometry_b64=_coerce_optional_str(data.get("geometry_b64")),
            is_maximized=_coerce_bool(data.get("is_maximized"), False),
            is_fullscreen=_coerce_bool(data.get("is_fullscreen"), False),
        )


@dataclass
class DetachedWindowsState:
    mesh_view: DetachedWindowState = field(default_factory=DetachedWindowState)
    annotation_view: DetachedWindowState = field(default_factory=DetachedWindowState)
    view_window: DetachedWindowState = field(default_factory=DetachedWindowState)

    def to_dict(self) -> dict:
        return {
            "mesh_view": self.mesh_view.to_dict(),
            "annotation_view": self.annotation_view.to_dict(),
            "view_window": self.view_window.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> DetachedWindowsState:
        if not isinstance(data, dict):
            return cls()
        return cls(
            mesh_view=DetachedWindowState.from_dict(data.get("mesh_view", {})),
            annotation_view=DetachedWindowState.from_dict(
                data.get("annotation_view", {})
            ),
            view_window=DetachedWindowState.from_dict(data.get("view_window", {})),
        )


@dataclass
class ToolbarVisibilityState:
    main_toolbar_visible: bool = True
    view_toolbar_visible: bool = True
    takeoff_tools_toolbar_visible: bool = True

    def to_dict(self) -> dict:
        return {
            "main_toolbar_visible": self.main_toolbar_visible,
            "view_toolbar_visible": self.view_toolbar_visible,
            _TAKEOFF_TOOLS_VISIBLE_KEY: self.takeoff_tools_toolbar_visible,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ToolbarVisibilityState:
        if not isinstance(data, dict):
            return cls()
        return cls(
            main_toolbar_visible=_coerce_bool(
                data.get("main_toolbar_visible"),
                True,
            ),
            view_toolbar_visible=_coerce_bool(
                data.get("view_toolbar_visible"),
                True,
            ),
            takeoff_tools_toolbar_visible=_coerce_bool(
                data.get(_TAKEOFF_TOOLS_VISIBLE_KEY),
                True,
            ),
        )


@dataclass
class WorkspaceState:
    CURRENT_SCHEMA_VERSION: ClassVar[int] = 5
    schema_version: int = CURRENT_SCHEMA_VERSION
    main_window: MainWindowWorkspaceState = field(
        default_factory=MainWindowWorkspaceState
    )
    takeoff_workspace: TakeoffWorkspaceState = field(
        default_factory=TakeoffWorkspaceState
    )
    project_workspace: ProjectWorkspaceState = field(
        default_factory=ProjectWorkspaceState
    )
    toolbar_visibility: ToolbarVisibilityState = field(
        default_factory=ToolbarVisibilityState
    )
    detached_windows: DetachedWindowsState = field(default_factory=DetachedWindowsState)
    header_layouts: dict[str, HeaderLayoutState] = field(default_factory=dict)
    dialog_sizes: dict[str, list[int]] = field(default_factory=dict)
    dialog_maximized: dict[str, bool] = field(default_factory=dict)
    dock_layouts: dict[str, str] = field(default_factory=dict)
    saved_sidebars: SavedSidebars | None = None

    def to_dict(self) -> dict:
        schema_version = self.CURRENT_SCHEMA_VERSION
        takeoff_workspace = self.takeoff_workspace.to_dict()
        if self.saved_sidebars is not None:
            schema_version = _SIDEBAR_PANELS_SCHEMA_VERSION - 1
            takeoff_workspace.update(self.saved_sidebars.to_dict())
        return {
            WORKSPACE_KEY_SCHEMA_VERSION: schema_version,
            WORKSPACE_KEY_MAIN_WINDOW: self.main_window.to_dict(),
            WORKSPACE_KEY_TAKEOFF_WORKSPACE: takeoff_workspace,
            WORKSPACE_KEY_PROJECT_WORKSPACE: self.project_workspace.to_dict(),
            WORKSPACE_KEY_TOOLBAR_VISIBILITY: self.toolbar_visibility.to_dict(),
            WORKSPACE_KEY_DETACHED_WINDOWS: self.detached_windows.to_dict(),
            WORKSPACE_KEY_HEADER_LAYOUTS: {
                str(key): layout.to_dict()
                for key, layout in self.header_layouts.items()
            },
            WORKSPACE_KEY_DIALOG_SIZES: {
                str(key): list(size)
                for key, size in _coerce_size_dict(self.dialog_sizes).items()
            },
            WORKSPACE_KEY_DIALOG_MAXIMIZED: _coerce_bool_dict(self.dialog_maximized),
            WORKSPACE_KEY_DOCK_LAYOUTS: dict(self.dock_layouts),
        }

    @classmethod
    def from_saved(cls, data: dict) -> tuple[WorkspaceState, tuple[str, ...]]:
        state = cls.from_dict(data)
        return state, tuple(_unreadable_parts(data, state.to_dict()))

    @classmethod
    def from_dict(cls, data: dict) -> WorkspaceState:
        if not isinstance(data, dict):
            return cls()
        try:
            stored_version = max(1, int(data.get(WORKSPACE_KEY_SCHEMA_VERSION)))
            schema_version = stored_version
        except (TypeError, ValueError, OverflowError):
            stored_version = 1
            schema_version = cls.CURRENT_SCHEMA_VERSION
        if stored_version < _TOOLBAR_NAMES_SCHEMA_VERSION:
            data = _with_renamed_toolbars(data)
        saved_sidebars = None
        if stored_version < _SIDEBAR_PANELS_SCHEMA_VERSION:
            saved_sidebars = SavedSidebars.from_dict(
                data.get(WORKSPACE_KEY_TAKEOFF_WORKSPACE)
            )
        return cls(
            schema_version=schema_version,
            saved_sidebars=saved_sidebars,
            main_window=MainWindowWorkspaceState.from_dict(
                data.get(WORKSPACE_KEY_MAIN_WINDOW, {})
            ),
            takeoff_workspace=TakeoffWorkspaceState.from_dict(
                data.get(WORKSPACE_KEY_TAKEOFF_WORKSPACE, {})
            ),
            project_workspace=ProjectWorkspaceState.from_dict(
                data.get(WORKSPACE_KEY_PROJECT_WORKSPACE, {})
            ),
            toolbar_visibility=ToolbarVisibilityState.from_dict(
                data.get(WORKSPACE_KEY_TOOLBAR_VISIBILITY, {})
            ),
            detached_windows=DetachedWindowsState.from_dict(
                data.get(WORKSPACE_KEY_DETACHED_WINDOWS, {})
            ),
            header_layouts={
                str(key): HeaderLayoutState.from_dict(value)
                for key, value in (
                    data.get(WORKSPACE_KEY_HEADER_LAYOUTS)
                    if isinstance(data.get(WORKSPACE_KEY_HEADER_LAYOUTS), dict)
                    else {}
                ).items()
            },
            dialog_sizes=_coerce_size_dict(data.get(WORKSPACE_KEY_DIALOG_SIZES)),
            dialog_maximized=_coerce_bool_dict(
                data.get(WORKSPACE_KEY_DIALOG_MAXIMIZED)
            ),
            dock_layouts=_coerce_dock_layouts(data.get(WORKSPACE_KEY_DOCK_LAYOUTS)),
        )
