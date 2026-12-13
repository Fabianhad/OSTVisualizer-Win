import math
from dataclasses import dataclass
from typing import Optional

OST_PAGE_COORDINATE_DPI = 96.0


def overlay_units_per_sheet_inch(
    scale_factor1: object,
    scale_factor2: object,
) -> Optional[float]:
    try:
        sf1 = float(scale_factor1)
        sf2 = float(scale_factor2)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(sf1) or sf1 <= 0.0:
        return None
    ratio = sf2 / sf1
    return ratio if math.isfinite(ratio) and ratio > 0.0 else None


@dataclass(frozen=True)
class InitialOverlayPlacement:
    rect: tuple[float, float, float, float]
    rotation: float = 0.0
    resized: bool = False
    deskew: float = 0.0


def initial_overlay_placement(
    width_inches: float,
    height_inches: float,
    scale_factor1: float,
    scale_factor2: float,
) -> InitialOverlayPlacement:
    overlay_units = overlay_units_per_sheet_inch(scale_factor1, scale_factor2)
    if overlay_units is None:
        raise ValueError("Overlay calibration must contain finite positive values")
    try:
        width = float(width_inches)
        height = float(height_inches)
    except OverflowError as exc:
        raise ValueError("Page dimensions must be finite") from exc
    if not math.isfinite(width) or not math.isfinite(height):
        raise ValueError("Page dimensions must be finite")
    if width <= 0.0 or height <= 0.0:
        raise ValueError("Page dimensions must be positive")
    return InitialOverlayPlacement(
        (0.0, 0.0, width * overlay_units, height * overlay_units)
    )
