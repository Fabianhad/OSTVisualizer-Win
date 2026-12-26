import re

from ...shared.texts import EXPORT_SERVICE_LABEL_BID, FILE_NAMES_LABEL_PAGE

_INVALID_FILENAME_CHARS = re.compile(r'[\x00-\x1f\\/:"*?<>|]')
_WINDOWS_DEVICE_NAME = re.compile(
    r"(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9\u00b9\u00b2\u00b3])(?= *(?:\.|$))",
    re.IGNORECASE,
)


def sanitize_filename(name: str) -> str:
    return _INVALID_FILENAME_CHARS.sub("_", name)


def bid_name_for_filename(name: str) -> str:
    if not name.strip():
        return EXPORT_SERVICE_LABEL_BID
    cleaned = sanitize_filename(name)
    device = _WINDOWS_DEVICE_NAME.match(cleaned)
    if device is None:
        return cleaned
    return f"{device[0]}_{cleaned[device.end() :]}"


def page_name_for_filename(name: str) -> str:
    return sanitize_filename(name) if name.strip() else FILE_NAMES_LABEL_PAGE
