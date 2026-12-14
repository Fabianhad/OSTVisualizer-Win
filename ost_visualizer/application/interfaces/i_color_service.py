from collections.abc import Sequence
from typing import Protocol

from ...domain.entities.condition import Condition
from ...domain.entities.config import Config
from ...domain.entities.takeoff import Takeoff
from ..dtos.color_dtos import ColorMappingResult, ColorWithOpacity

ColorRGBA = tuple[float, float, float, float]


class IColorService(Protocol):
    def convert_to_rgba(
        self, color_entry: str | dict | Sequence[object]
    ) -> ColorRGBA: ...
    def as_hex_with_opacity(
        self, color_entry: str | dict | Sequence[object]
    ) -> ColorWithOpacity: ...
    def is_inactive_area_takeoff(
        self,
        takeoff: Takeoff,
        page_area_selections: dict[str, str | None] | None,
    ) -> bool: ...
    def get_condition_color(self, condition: Condition) -> list[int]: ...
    def get_color_mapping(
        self,
        bid_conditions,
        bid_takeoffs,
        display_mode: str = Config.DISPLAY_MODE_SOLID,
        grayscale_enabled: bool = True,
        extra_condition_uids: set[str] | None = None,
    ) -> ColorMappingResult: ...
    def get_color_for_takeoff(
        self,
        takeoff: Takeoff,
        condition: Condition,
        color_map: dict,
        display_mode: str,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
    ) -> ColorWithOpacity: ...
    def get_2d_color_for_takeoff(
        self,
        takeoff: Takeoff,
        condition: Condition,
        color_map: dict,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
    ) -> ColorWithOpacity: ...
    def int_to_hex(self, color_fill: int) -> str: ...
    def hex_to_rgb_int(self, hex_color: str) -> list[int]: ...
    def hex_to_rgb(self, _hex: str) -> tuple[float, float, float]: ...
    def parse_hex_color(self, color: str) -> tuple[float, float, float]: ...
