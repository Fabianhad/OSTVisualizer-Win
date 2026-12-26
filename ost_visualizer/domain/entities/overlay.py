import math
from dataclasses import dataclass

from ..errors import (
    overlay_calibration_must_contain_finite_positive,
    page_dimensions_must_be_finite,
    page_dimensions_must_be_numeric,
    page_dimensions_must_be_positive,
)

OST_PAGE_COORDINATE_DPI = 96.0


def overlay_units_per_sheet_inch(
    scale_factor1: object,
    scale_factor2: object,
) -> float | None:
    try:
        sf1 = float(scale_factor1)
        sf2 = float(scale_factor2)
    except (TypeError, ValueError, OverflowError):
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
        raise overlay_calibration_must_contain_finite_positive()
    try:
        width = float(width_inches)
        height = float(height_inches)
    except OverflowError as exc:
        raise page_dimensions_must_be_finite() from exc
    except (TypeError, ValueError) as exc:
        raise page_dimensions_must_be_numeric() from exc
    if not math.isfinite(width) or not math.isfinite(height):
        raise page_dimensions_must_be_finite()
    if width <= 0.0 or height <= 0.0:
        raise page_dimensions_must_be_positive()
    return InitialOverlayPlacement(
        (0.0, 0.0, width * overlay_units, height * overlay_units)
    )
