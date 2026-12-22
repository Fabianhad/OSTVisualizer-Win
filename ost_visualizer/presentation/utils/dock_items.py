from dataclasses import dataclass

from ..texts import (
    ANNOTATION_TOOLBAR_LABEL,
    CONDITIONS_PANEL_LABEL,
    LAYERS_PANEL_LABEL,
    NAVIGATION_TOOLBAR_LABEL,
    OVERLAY_TOOLBAR_LABEL,
    PAN_PANEL_LABEL,
    SETTINGS_TOOLBAR_LABEL,
    TAKEOFF_TOOLS_TOOLBAR_LABEL,
    TOOLS_TOOLBAR_LABEL,
    VIEW_TOOLBAR_LABEL,
    ZOOM_TOOLBAR_LABEL,
)

DOCK_TAB_PROJECTS = "projects"
DOCK_TAB_TAKEOFF = "takeoff"
DOCK_TAB_SUMMARY = "summary"
TAKEOFF_TOOLS_TOOLBAR_KEY = "takeoff_tools_toolbar"
OVERLAY_TOOLBAR_KEY = "overlay_toolbar"
VIEW_TOOLBAR_KEY = "view_toolbar"


@dataclass(frozen=True)
class DockToolbarSpec:
    key: str
    label: str

    @property
    def visible_variable(self) -> str:
        return f"{self.key}_visible"

    @property
    def toggle_action(self) -> str:
        return f"toggle_{self.key}"


@dataclass(frozen=True)
class DockPanelSpec:
    key: str
    label: str
    stretch: int


PAN_PANEL = DockPanelSpec("pan_panel", PAN_PANEL_LABEL, 0)
CONDITIONS_PANEL = DockPanelSpec("conditions_panel", CONDITIONS_PANEL_LABEL, 2)
LAYERS_PANEL = DockPanelSpec("layers_panel", LAYERS_PANEL_LABEL, 1)
SIDEBAR_PANELS = (PAN_PANEL, CONDITIONS_PANEL, LAYERS_PANEL)
TAKEOFF_STRIP_TOOLBARS = (
    DockToolbarSpec("navigation_toolbar", NAVIGATION_TOOLBAR_LABEL),
    DockToolbarSpec("tools_toolbar", TOOLS_TOOLBAR_LABEL),
    DockToolbarSpec("annotation_toolbar", ANNOTATION_TOOLBAR_LABEL),
    DockToolbarSpec("zoom_toolbar", ZOOM_TOOLBAR_LABEL),
    DockToolbarSpec("settings_toolbar", SETTINGS_TOOLBAR_LABEL),
)
TAKEOFF_TOOLS_TOOLBAR = DockToolbarSpec(
    TAKEOFF_TOOLS_TOOLBAR_KEY, TAKEOFF_TOOLS_TOOLBAR_LABEL
)
OVERLAY_TOOLBAR = DockToolbarSpec(OVERLAY_TOOLBAR_KEY, OVERLAY_TOOLBAR_LABEL)
VIEW_TOOLBAR = DockToolbarSpec(VIEW_TOOLBAR_KEY, VIEW_TOOLBAR_LABEL)
TAKEOFF_SIDE_TOOLBARS = (TAKEOFF_TOOLS_TOOLBAR, OVERLAY_TOOLBAR, VIEW_TOOLBAR)
DOCK_TOOLBARS = (
    VIEW_TOOLBAR,
    TAKEOFF_TOOLS_TOOLBAR,
    OVERLAY_TOOLBAR,
    *TAKEOFF_STRIP_TOOLBARS,
)
