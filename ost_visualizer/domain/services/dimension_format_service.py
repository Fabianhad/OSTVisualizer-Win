import re
from math import isfinite

_EIGHTHS_FRACTIONS = {
    0: "",
    1: "1/8",
    2: "1/4",
    3: "3/8",
    4: "1/2",
    5: "5/8",
    6: "3/4",
    7: "7/8",
}
MM_PER_INCH = 25.4


def mm_to_inches(mm: float) -> float:
    return mm / MM_PER_INCH


def inches_to_mm(inches: float) -> float:
    return inches * MM_PER_INCH


def inches_to_display(inches: float, metric: bool = False) -> str:
    if not isfinite(inches):
        return ""
    if metric:
        return mm_to_display(inches_to_mm(inches))
    if inches == 0.0:
        return ""
    sign = "-" if inches < 0 else ""
    total = abs(inches)
    eighths = round(total * 8)
    total_inches = eighths // 8
    frac = eighths % 8
    feet = total_inches // 12
    whole_inches = total_inches % 12
    frac_str = _EIGHTHS_FRACTIONS[frac]
    if feet > 0:
        if whole_inches > 0 and frac_str:
            return f"{sign}{feet}' {whole_inches} {frac_str}\""
        if whole_inches > 0:
            return f"{sign}{feet}' {whole_inches}\""
        if frac_str:
            return f"{sign}{feet}' 0 {frac_str}\""
        return f"{sign}{feet}' 0\""
    if whole_inches > 0 and frac_str:
        return f'{sign}{whole_inches} {frac_str}"'
    if whole_inches > 0:
        return f'{sign}{whole_inches}"'
    if frac_str:
        return f'{sign}{frac_str}"'
    return ""


def mm_to_display(mm: float) -> str:
    if not isfinite(mm):
        return ""
    if mm == 0.0:
        return ""
    if mm == int(mm):
        return str(int(mm))
    return f"{mm:g}"


_FRACTION_MAP = {
    "1/8": 0.125,
    "1/4": 0.25,
    "3/8": 0.375,
    "1/2": 0.5,
    "5/8": 0.625,
    "3/4": 0.75,
    "7/8": 0.875,
}
_FEET_INCHES_FRAC_RE = re.compile(
    r"^\s*(-?)\s*(\d+)\s*'\s*-?\s*(\d+)\s+(\d/\d)\s*\"?\s*$"
)
_FEET_INCHES_RE = re.compile(r"^\s*(-?)\s*(\d+)\s*'\s*-?\s*(\d+(?:\.\d+)?)\s*\"?\s*$")
_FEET_FRAC_RE = re.compile(r"^\s*(-?)\s*(\d+)\s*'\s*-?\s*(\d/\d)\s*\"?\s*$")
_FEET_ONLY_RE = re.compile(r"^\s*(-?)\s*(\d+)\s*'\s*$")
_INCHES_FRAC_RE = re.compile(r"^\s*(-?)\s*(\d+)\s+(\d/\d)\s*\"?\s*$")
_FRAC_ONLY_RE = re.compile(r"^\s*(-?)\s*(\d/\d)\s*\"?\s*$")
_INCHES_ONLY_RE = re.compile(r"^\s*(-?)\s*(\d+(?:\.\d+)?)\s*\"?\s*$")


def _parse_frac(frac_str: str) -> float | None:
    return _FRACTION_MAP.get(frac_str)


def _finite_float(value) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if isfinite(parsed) else None


def display_to_mm(text: str) -> float | None:
    text = text.strip()
    if not text:
        return 0.0
    cleaned = text.rstrip("m").rstrip("M").strip()
    return _finite_float(cleaned)


def _match_sign(match: re.Match) -> int:
    return -1 if match.group(1) == "-" else 1


def _feet_inches_fraction(match: re.Match) -> float | None:
    sign = _match_sign(match)
    feet = _finite_float(match.group(2))
    whole = _finite_float(match.group(3))
    frac = _parse_frac(match.group(4))
    if feet is None or whole is None or frac is None:
        return None
    return _finite_float(sign * (feet * 12 + whole + frac))


def _feet_inches(match: re.Match) -> float | None:
    sign = _match_sign(match)
    feet = _finite_float(match.group(2))
    inches = _finite_float(match.group(3))
    if feet is None or inches is None:
        return None
    return _finite_float(sign * (feet * 12 + inches))


def _feet_fraction(match: re.Match) -> float | None:
    sign = _match_sign(match)
    feet = _finite_float(match.group(2))
    frac = _parse_frac(match.group(3))
    if feet is None or frac is None:
        return None
    return _finite_float(sign * (feet * 12 + frac))


def _feet_only(match: re.Match) -> float | None:
    sign = _match_sign(match)
    feet = _finite_float(match.group(2))
    return None if feet is None else _finite_float(sign * feet * 12.0)


def _inches_fraction(match: re.Match) -> float | None:
    sign = _match_sign(match)
    whole = _finite_float(match.group(2))
    frac = _parse_frac(match.group(3))
    if whole is None or frac is None:
        return None
    return _finite_float(sign * (whole + frac))


def _fraction_only(match: re.Match) -> float | None:
    sign = _match_sign(match)
    frac = _parse_frac(match.group(2))
    if frac is None:
        return None
    return sign * frac


def _inches_only(match: re.Match) -> float | None:
    sign = _match_sign(match)
    inches = _finite_float(match.group(2))
    return None if inches is None else sign * inches


_IMPERIAL_PARSERS = (
    (_FEET_INCHES_FRAC_RE, _feet_inches_fraction),
    (_FEET_INCHES_RE, _feet_inches),
    (_FEET_FRAC_RE, _feet_fraction),
    (_FEET_ONLY_RE, _feet_only),
    (_INCHES_FRAC_RE, _inches_fraction),
    (_FRAC_ONLY_RE, _fraction_only),
    (_INCHES_ONLY_RE, _inches_only),
)


def display_to_inches(text: str, metric: bool = False) -> float | None:
    if metric:
        mm = display_to_mm(text)
        return mm_to_inches(mm) if mm is not None else None
    text = text.strip()
    if not text:
        return 0.0
    for pattern, parse in _IMPERIAL_PARSERS:
        match = pattern.match(text)
        if match:
            return parse(match)
    return _finite_float(text)
