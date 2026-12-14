from typing import Any, NamedTuple


class ColorWithOpacity(NamedTuple):
    hex: str
    opacity: float


class ColorMappingResult(NamedTuple):
    hierarchy_map: dict[str, Any]
    condition_color_map: dict[str, Any]
