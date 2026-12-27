import codecs
from collections.abc import Iterable, Mapping

from ..entities.annotation import ANNOTATION_TYPE_CALLOUT, ANNOTATION_TYPE_TEXT

ANNOTATION_TEXT_ENCODING = "cp1252"
_CHARACTER_BY_BYTE = "".join(
    bytes((byte,)).decode(ANNOTATION_TEXT_ENCODING, errors="ignore") or chr(byte)
    for byte in range(256)
)
_BYTE_BY_CHARACTER = {
    ord(character): byte for byte, character in enumerate(_CHARACTER_BY_BYTE)
}
_STORED_TEXT_TYPES = frozenset({ANNOTATION_TYPE_TEXT, ANNOTATION_TYPE_CALLOUT})


def annotation_text_to_bytes(text: str) -> bytes:
    return codecs.charmap_encode(text, "strict", _BYTE_BY_CHARACTER)[0]


def annotation_text_from_bytes(data: bytes) -> str:
    return codecs.charmap_decode(data, "strict", _CHARACTER_BY_BYTE)[0]


def first_unstorable_annotation_character(text: object) -> str | None:
    for character in str(text or ""):
        if ord(character) not in _BYTE_BY_CHARACTER:
            return character
    return None


def first_unstorable_character_in_annotations(
    items: Iterable[tuple[str, Mapping[str, object]]],
) -> str | None:
    for annotation_type, properties in items:
        if annotation_type not in _STORED_TEXT_TYPES:
            continue
        character = first_unstorable_annotation_character(properties.get("Text"))
        if character is not None:
            return character
    return None
