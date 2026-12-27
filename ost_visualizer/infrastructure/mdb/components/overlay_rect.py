import math
import ntpath
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Self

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
from ...parsers.utils.parser import parse_float

_OVERLAY_RECT_VALUE_COUNT = 4


_READ_OVERLAY_PAGE_SQL = "SELECT {columns} FROM [BidPages] WHERE [UID]=?"
_OVERLAY_PAGE_COLUMNS = (
    ("Width", "0"),
    ("Height", "0"),
    ("ScaleFactor1", "1"),
    ("ScaleFactor2", "1"),
    ("Rotation", "0"),
    ("FlipX", "0"),
    ("FlipY", "0"),
    ("OverlayRotation", "0"),
    ("OverlayRect", "NULL"),
    ("DeskewRotationOverlay", "0"),
)
EMPTY_OVERLAY_RECT = (0.0, 0.0, 0.0, 0.0)
EMPTY_OVERLAY_RECT_STORAGE_MARKER = "*"


def overlay_page_sql(schema, *further_columns: str) -> str:
    columns = (
        *(
            schema.optional_column("BidPages", name, default)
            for name, default in _OVERLAY_PAGE_COLUMNS
        ),
        *(f"[{name}]" for name in further_columns),
    )
    return _READ_OVERLAY_PAGE_SQL.format(columns=", ".join(columns))


def overlay_path_storage_identity(path: object) -> str:
    text = str(path or "")
    if not text:
        return ""
    return ntpath.normcase(ntpath.normpath(text))


def _quarter_turns_of(rotation: object) -> int:
    turns, rest = divmod(int(rotation or 0) % 360, 90)
    return 0 if rest else turns


@dataclass(frozen=True)
class StoredOverlayPage:
    rotation: int = 0
    flip_x: bool = False
    flip_y: bool = False
    overlay_angle: float = 0.0

    @classmethod
    def from_row(cls, row: Any) -> Self:
        return cls(
            int(row.Rotation or 0) % 360,
            row.FlipX in (-1, True),
            row.FlipY in (-1, True),
            parse_float(row.OverlayRotation) + parse_float(row.DeskewRotationOverlay),
        )

    def first_corner_is_right_and_bottom(self) -> tuple[bool, bool]:
        turns = _quarter_turns_of(self.rotation)
        return (turns in (1, 2)) != self.flip_x, (turns in (2, 3)) != self.flip_y

    def first_corner_offset(self, width: float, height: float) -> tuple[float, float]:
        right, bottom = self.first_corner_is_right_and_bottom()
        x = width if right else 0.0
        y = height if bottom else 0.0
        if not self.overlay_angle:
            return x, y
        cos_a, sin_a = math.cos(self.overlay_angle), math.sin(self.overlay_angle)
        return x * cos_a - y * sin_a, x * sin_a + y * cos_a


UNTURNED_PAGE = StoredOverlayPage()


def overlay_rect_numbers(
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
    return rect


def _validated_overlay_rect(
    values: Sequence[object],
) -> tuple[float, float, float, float]:
    rect = overlay_rect_numbers(values)
    if rect[2] < 0.0 or rect[3] < 0.0:
        raise overlayrect_width_and_height()
    return rect


def parse_overlay_rect_numbers(
    stored_rect: str | None,
) -> tuple[float, float, float, float]:
    if stored_rect is None:
        return EMPTY_OVERLAY_RECT
    text = str(stored_rect).strip()
    if not text or text == EMPTY_OVERLAY_RECT_STORAGE_MARKER:
        return EMPTY_OVERLAY_RECT
    return overlay_rect_numbers(tuple(part.strip() for part in text.split(",")))


def parse_overlay_rect_storage(
    stored_rect: str | None, page: StoredOverlayPage = UNTURNED_PAGE
) -> tuple[float, float, float, float]:
    numbers = parse_overlay_rect_numbers(stored_rect)
    if numbers == EMPTY_OVERLAY_RECT:
        return EMPTY_OVERLAY_RECT
    first_x, first_y, second_x, second_y = numbers
    width, height = abs(second_x - first_x), abs(second_y - first_y)
    right, bottom = page.first_corner_is_right_and_bottom()
    offset_x, offset_y = page.first_corner_offset(width, height)
    return overlay_rect_numbers(
        (
            (max if right else min)(first_x, second_x) - offset_x,
            (max if bottom else min)(first_y, second_y) - offset_y,
            width,
            height,
        )
    )


def serialize_overlay_rect_numbers(
    numbers: tuple[float, float, float, float],
) -> str:
    return ",".join(f"{value + 0.0:.6f}" for value in overlay_rect_numbers(numbers))


def serialize_overlay_rect_storage(
    overlay_rect: tuple[float, float, float, float],
    page: StoredOverlayPage = UNTURNED_PAGE,
) -> str:
    x, y, width, height = _validated_overlay_rect(overlay_rect)
    right, bottom = page.first_corner_is_right_and_bottom()
    offset_x, offset_y = page.first_corner_offset(width, height)
    first_x, first_y = x + offset_x, y + offset_y
    return serialize_overlay_rect_numbers(
        (
            first_x,
            first_y,
            first_x - width if right else first_x + width,
            first_y - height if bottom else first_y + height,
        )
    )


def overlay_position_values(rect_text: str) -> dict[str, object]:
    first_x, first_y, _, _ = parse_overlay_rect_numbers(rect_text)
    return {
        "OverlayRect": rect_text,
        "OverlayOffsetX": first_x,
        "OverlayOffsetY": first_y,
    }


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
    page: StoredOverlayPage = UNTURNED_PAGE,
) -> dict[str, object]:
    path = str(overlay_image_path or "")
    values: dict[str, object] = {"OverlayImagePath": path, "OverlayRect": ""}
    if path:
        placement = initial_overlay_placement(
            width_inches, height_inches, scale_factor1, scale_factor2
        )
        page = replace(page, overlay_angle=placement.rotation + placement.deskew)
        values.update(
            overlay_position_values(
                serialize_overlay_rect_storage(placement.rect, page)
            )
        )
    else:
        placement = InitialOverlayPlacement(EMPTY_OVERLAY_RECT)
        values.update(OverlayOffsetX=0.0, OverlayOffsetY=0.0)
    values.update(
        {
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
