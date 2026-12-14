import struct

from PySide6.QtGui import QColor, QImage

from ..utils import ost_image
from .image_bands import (
    convert_to_format,
    darkened_premultiplied,
    inverted_rgb,
    mapped_through_color_table,
)

_GRAY_LEVELS = bytes(range(256))


def _tint_color_table(r: int, g: int, b: int) -> list[int]:
    tinted = ost_image.tint_grayscale(_GRAY_LEVELS, len(_GRAY_LEVELS), 1, r, g, b, 235)
    return list(struct.unpack(f"={len(_GRAY_LEVELS)}I", tinted.to_bytes()))


def tint_image(image: QImage, r: int, g: int, b: int) -> QImage:
    gray = convert_to_format(image, QImage.Format.Format_Grayscale8)
    return mapped_through_color_table(gray, _tint_color_table(r, g, b))


def invert_image(image: QImage) -> QImage:
    return inverted_rgb(image)


def bitonal_image(image: QImage) -> QImage:
    return darkened_premultiplied(image, QColor(220, 220, 220))


def page_effect_paper_color(*, invert: bool = False, bitonal: bool = False) -> QColor:
    r, g, b = (220, 220, 220) if bitonal else (255, 255, 255)
    if invert:
        r, g, b = 255 - r, 255 - g, 255 - b
    return QColor(r, g, b)


def apply_page_image_effects(
    image: QImage, *, invert: bool = False, bitonal: bool = False
) -> QImage:
    if not invert and not bitonal:
        return image
    result = image
    if bitonal:
        result = bitonal_image(result)
    if invert:
        result = invert_image(result)
    return result
