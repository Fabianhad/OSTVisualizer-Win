from ...domain.services.uom_service import is_metric_uom

_METRIC_DECIMALS_BELOW = 100.0


def format_quantity_number(value: float, uom_code: int, *, zero_text: str = "") -> str:
    if value == 0.0:
        return zero_text
    if is_metric_uom(uom_code) and abs(value) < _METRIC_DECIMALS_BELOW:
        return f"{value:,.2f}"
    return f"{value:,.0f}"


def format_quantity_with_uom(value: float, uom_code: int, uom_label_fn) -> str:
    label = uom_label_fn(uom_code)
    number = format_quantity_number(value, uom_code)
    if label:
        return f"{number or '0'} {label}"
    return number
