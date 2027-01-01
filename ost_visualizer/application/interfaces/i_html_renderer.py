from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ...domain.entities.area import BidArea
from ...domain.entities.condition import Condition
from ...domain.entities.config import Config
from ...domain.entities.elevation_callout import (
    DEFAULT_ELEVATION_CALLOUT_SETTINGS,
    ElevationCalloutSettings,
)
from ...domain.entities.layer import BidLayer
from ...domain.entities.takeoff import Takeoff
from ...shared.texts import I_HTML_RENDERER_TITLE_3D_VISUALIZATION
from ..dtos.page_visualization_page_dto import PageVisualizationPageDto
from ..dtos.scene_data_dto import ScenePageImageLayer


@dataclass(frozen=True, kw_only=True)
class HtmlRenderRequest:
    bid_conditions: dict[str, Condition]
    bid_takeoffs: list[Takeoff]
    output_path: str
    inactive_object_color: str
    include_elevation_callouts: bool
    title: str = I_HTML_RENDERER_TITLE_3D_VISUALIZATION
    display_mode_3d: str = Config.DISPLAY_MODE_SOLID
    display_mode_2d: str = Config.DISPLAY_MODE_SOLID
    display_modes_synced: bool = True
    grayscale_enabled: bool = True
    page_area_selections: dict[str, str | None] | None = None
    auto_open: bool = False
    pages: list[PageVisualizationPageDto] | None = None
    active_page_uid: str = ""
    layers: list[BidLayer] | None = None
    areas: list[BidArea] | None = None
    page_image_layer: ScenePageImageLayer | None = None
    elevation_callout_settings: ElevationCalloutSettings = (
        DEFAULT_ELEVATION_CALLOUT_SETTINGS
    )
    elevation_callout_color: str = Config.DEFAULT_ELEVATION_CALLOUT_COLOR
    subtitle: str = ""
    show_edges: bool = False
    show_tower_crane: bool = True
    on_page_without_drawing: Callable[[str], None] | None = None


class IHtmlRenderer(Protocol):
    def render(self, request: HtmlRenderRequest) -> bool: ...
