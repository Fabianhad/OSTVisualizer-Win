import math
import xml.etree.ElementTree as ET

from ....application.dtos.page_write_errors import PageScaleRangeError
from ....shared.texts import PAGE_OPERATIONS_MESSAGE_THE_SCALE_WAS_NOT_CHANGED_BECAUSE
from ...errors import (
    legend_position_coordinates_must_be_finite,
    legend_position_requires_a_legends_xml,
)
from ..xml_documents import parse_xml_text
from .serialization import POSITION_TEXT_ENCODING

STORED_POSITION_DECIMALS = 3


def require_storable_scaled_values(original, scaled, *, exact: bool = False) -> None:
    for before, after in zip(original, scaled, strict=False):
        if not math.isfinite(after) or (
            not exact and before != 0 and round(after, STORED_POSITION_DECIMALS) == 0
        ):
            raise PageScaleRangeError(
                PAGE_OPERATIONS_MESSAGE_THE_SCALE_WAS_NOT_CHANGED_BECAUSE
            )


def rescale_legend_position(value: bytes | bytearray | str, factor: float) -> bytes:
    text = (
        bytes(value).decode(POSITION_TEXT_ENCODING)
        if isinstance(value, (bytes, bytearray))
        else value
    )
    root = parse_xml_text(text, insert_comments=True, insert_pis=True)
    if root.tag != "Legends":
        raise legend_position_requires_a_legends_xml()
    for element in root.iter():
        if element.tag not in ("Legends", "Legend"):
            continue
        for coordinate in ("dX", "dY"):
            if coordinate not in element.attrib:
                continue
            scaled = float(element.attrib[coordinate]) * factor
            if not math.isfinite(scaled):
                raise legend_position_coordinates_must_be_finite()
            element.set(coordinate, f"{scaled:.3f}".rstrip("0").rstrip("."))
    return ET.tostring(root, encoding="unicode").encode(
        POSITION_TEXT_ENCODING, errors="xmlcharrefreplace"
    )
