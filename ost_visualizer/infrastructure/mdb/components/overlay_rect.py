import math
import ntpath
from collections.abc import Sequence

from ....domain.entities.overlay import (
    InitialOverlayPlacement,
    initial_overlay_placement,
)
from ...errors import (
    overlayrect_must_contain_exactly_four_values,
    overlayrect_values_must_be_finite,
    overlayrect_values_must_be_numeric,
    overlayrect_width_and_height,
)

_OVERLAY_RECT_VALUE_COUNT = 4


EMPTY_OVERLAY_RECT = (0.0, 0.0, 0.0, 0.0)
EMPTY_OVERLAY_RECT_STORAGE_MARKER = "*"


def overlay_path_storage_identity(path: object) -> str:
    text = str(path or "")
    if not text:
        return ""
    return ntpath.normcase(ntpath.normpath(text))


def _validated_overlay_rect(
    values: Sequence[object],
) -> tuple[float, float, float, float]:
    if len(values) != _OVERLAY_RECT_VALUE_COUNT:
        raise overlayrect_must_contain_exactly_four_values()
    try:
        rect = tuple(float(value) for value in values)
    except (TypeError, ValueError, OverflowError) as exc:
        raise overlayrect_values_must_be_numeric() from exc
    if not all(math.isfinite(value) for value in rect):
        raise overlayrect_values_must_be_finite()
    if rect[2] < 0.0 or rect[3] < 0.0:
        raise overlayrect_width_and_height()
    return rect


def parse_overlay_rect_storage(
    stored_rect: str | None,
) -> tuple[float, float, float, float]:
    if stored_rect is None:
        return EMPTY_OVERLAY_RECT
    text = str(stored_rect).strip()
    if not text or text == EMPTY_OVERLAY_RECT_STORAGE_MARKER:
        return EMPTY_OVERLAY_RECT
    return _validated_overlay_rect(tuple(part.strip() for part in text.split(",")))


def serialize_overlay_rect_storage(
    overlay_rect: tuple[float, float, float, float],
) -> str:
    rect = _validated_overlay_rect(overlay_rect)
    return ",".join(f"{value:.6f}" for value in rect)


def full_page_overlay_rect(
    width_inches: float,
    height_inches: float,
    scale_factor1: float,
    scale_factor2: float,
) -> str:
    return serialize_overlay_rect_storage(
        initial_overlay_placement(
            width_inches, height_inches, scale_factor1, scale_factor2
        ).rect
    )


def replacement_overlay_storage_values(
    overlay_image_path: str,
    width_inches: float,
    height_inches: float,
    scale_factor1: float,
    scale_factor2: float,
    *,
    original_image_path: str,
) -> dict[str, object]:
    path = str(overlay_image_path or "")
    values: dict[str, object] = {"OverlayImagePath": path, "OverlayRect": ""}
    if path:
        placement = initial_overlay_placement(
            width_inches, height_inches, scale_factor1, scale_factor2
        )
        values["OverlayRect"] = serialize_overlay_rect_storage(placement.rect)
    else:
        placement = InitialOverlayPlacement(EMPTY_OVERLAY_RECT)
    values.update(
        {
            "OverlayOffsetX": placement.rect[0],
            "OverlayOffsetY": placement.rect[1],
            "OverlayRotation": placement.rotation,
            "OverlayResized": -1 if placement.resized else 0,
            "DeskewRotationOverlay": placement.deskew,
        }
    )
    if not path:
        values["Show"] = 0
    elif not str(original_image_path or ""):
        values["Show"] = 1
    return values
