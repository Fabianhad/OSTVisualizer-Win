from pathlib import PureWindowsPath

from ..entities.config import Config
from ..entities.page import PAGE_NAME_MAX_LENGTH


def imported_page_name(
    file_path: str, label: str, page_number: int, page_count: int, mode: str
) -> str:
    file_name = PureWindowsPath(file_path).name
    if mode == Config.PDF_PAGE_NAMING_FILE_NAME:
        base = PureWindowsPath(file_path).stem.strip() or file_name
        return _numbered(base, page_number, page_count)
    extracted = (label or "").strip()
    if extracted:
        return extracted[:PAGE_NAME_MAX_LENGTH]
    return _numbered(file_name, page_number, page_count)


def _numbered(base: str, page_number: int, page_count: int) -> str:
    suffix = f" ({page_number})" if page_count > 1 else ""
    room = PAGE_NAME_MAX_LENGTH - len(suffix)
    return base[:room].rstrip() + suffix
