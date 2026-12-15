from __future__ import annotations

from typing import TYPE_CHECKING

from ..entities.annotation import ANNOTATION_TYPE_TEXT, annotation_rotation_index

if TYPE_CHECKING:
    from collections.abc import Iterable

PageScale = tuple[float, float]
SCALE_EPSILON = 1e-9


def page_scale_ratio(scale: PageScale | None) -> float:
    if scale is None:
        return 1.0
    sf1, sf2 = scale
    try:
        sf1_value = float(sf1 or 0.0)
        sf2_value = float(sf2 or 0.0)
    except (TypeError, ValueError):
        return 1.0
    if sf1_value == 0.0:
        return 1.0
    return sf2_value / sf1_value


def position_rescale_factor_between_page_scales(
    source_scale: PageScale | None, target_scale: PageScale | None
) -> float:
    source_ratio = page_scale_ratio(source_scale)
    target_ratio = page_scale_ratio(target_scale)
    if source_ratio == 0.0:
        return 1.0
    return target_ratio / source_ratio


def rescale_position_values(position: Iterable[object], factor: float) -> list[object]:
    scaled: list[object] = []
    for value in position:
        try:
            scaled.append(float(value) * factor)
        except (TypeError, ValueError):
            scaled.append(value)
    return scaled


def rescale_position_between_page_scales(
    position: Iterable[object],
    source_scale: PageScale | None,
    target_scale: PageScale | None,
) -> list[object]:
    factor = position_rescale_factor_between_page_scales(source_scale, target_scale)
    if abs(factor - 1.0) <= SCALE_EPSILON:
        return list(position)
    return rescale_position_values(position, factor)


def rescale_annotation_position_between_page_scales(
    annotation_type: str,
    position: Iterable[float],
    source_scale: PageScale | None,
    target_scale: PageScale | None,
) -> list[object]:
    original = list(position)
    scaled = rescale_position_between_page_scales(original, source_scale, target_scale)
    index = annotation_rotation_index(annotation_type, original)
    if index is not None:
        if annotation_type == ANNOTATION_TYPE_TEXT:
            scaled[index:] = original[index:]
        else:
            scaled[index] = original[index]
    return scaled
