import datetime
from decimal import Decimal

from ..errors import non_finite_decimal_value

_DATETIME_PART_COUNT = 6


def format_ost_datetime(value: datetime.date) -> str:
    if not isinstance(value, datetime.datetime):
        value = datetime.datetime(value.year, value.month, value.day)
    return (
        f"{value.year} {value.month} {value.day} "
        f"{value.hour} {value.minute} {value.second}"
    )


def parse_ost_datetime(text: str | None) -> datetime.datetime | None:
    try:
        parts = text.split()
        if len(parts) == _DATETIME_PART_COUNT:
            return datetime.datetime(*(int(part) for part in parts))
    except (AttributeError, ValueError, TypeError, OverflowError):
        pass
    return None


def format_ost_decimal(value: Decimal) -> str:
    if not value.is_finite():
        raise non_finite_decimal_value(value)
    if value == int(value):
        return str(int(value))
    return format(value, "f").rstrip("0").rstrip(".")
