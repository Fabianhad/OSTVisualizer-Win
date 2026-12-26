import re
from pathlib import PureWindowsPath

from ..entities.config import Config
from ..entities.page import PAGE_NAME_MAX_LENGTH

_WHITESPACE = re.compile(r"\s+")
_LINE_BREAKS_AND_TABS = re.compile(r"[\t-\r\x1c-\x1f\x85]")
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def imported_page_name(
    file_path: str, label: str, page_number: int, page_count: int, mode: str
) -> str:
    file_name = _without_control_characters(PureWindowsPath(file_path).name)
    if mode == Config.PDF_PAGE_NAMING_FILE_NAME:
        stem = _without_control_characters(PureWindowsPath(file_path).stem)
        base = stem.strip() or file_name
        return _numbered(base, page_number, page_count)
    extracted = _without_control_characters(label or "").strip()
    if extracted:
        return extracted[:PAGE_NAME_MAX_LENGTH].rstrip()
    return _numbered(file_name, page_number, page_count)


def _without_control_characters(text: str) -> str:
    return _CONTROL_CHARACTERS.sub("", _WHITESPACE.sub(_joined_whitespace, text))


def _joined_whitespace(match: re.Match[str]) -> str:
    return " " if _LINE_BREAKS_AND_TABS.search(match[0]) else match[0]


def _numbered(base: str, page_number: int, page_count: int) -> str:
    suffix = f" ({page_number})" if page_count > 1 else ""
    room = PAGE_NAME_MAX_LENGTH - len(suffix)
    return base[:room].rstrip() + suffix
