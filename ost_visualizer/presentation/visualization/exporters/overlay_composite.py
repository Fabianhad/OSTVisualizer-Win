import math
from typing import Optional

COMPARE_BASE_LAYER_RGB = (255, 0, 0)
COMPARE_OVERLAY_LAYER_RGB = (0, 0, 255)
COMPARE_OVERLAY_BLEND_MODE = "Darken"
PlacementMatrix = tuple[float, float, float, float, float, float]


def overlay_placement_matrix(
    rect: tuple[float, float, float, float],
    rotation_radians: float,
    overlay_size: tuple[float, float],
    page_height: float,
) -> Optional[PlacementMatrix]:
    rect_x, rect_y, rect_w, rect_h = (float(value) for value in rect)
    overlay_w, overlay_h = (float(value) for value in overlay_size)
    rotation = float(rotation_radians)
    height = float(page_height)
    values = (rect_x, rect_y, rect_w, rect_h, overlay_w, overlay_h, rotation, height)
    if not all(math.isfinite(value) for value in values):
        return None
    if rect_w <= 0.0 or rect_h <= 0.0 or overlay_w <= 0.0 or overlay_h <= 0.0:
        return None
    cos_r = math.cos(rotation)
    sin_r = math.sin(rotation)
    scale_x = rect_w / overlay_w
    scale_y = rect_h / overlay_h
    return (
        cos_r * scale_x,
        -sin_r * scale_x,
        sin_r * scale_y,
        cos_r * scale_y,
        rect_x - sin_r * rect_h,
        height - rect_y - cos_r * rect_h,
    )
