import math

from ...domain.services.page_scale_transform import ARCH_SCALES, CIVIL_SCALES

METRIC_SCALES: list[tuple[float, float, str]] = [
    (1.0, 1000.0, "1 : 1000"),
    (1.0, 500.0, "1 : 500"),
    (1.0, 300.0, "1 : 300"),
    (1.0, 200.0, "1 : 200"),
    (1.0, 100.0, "1 : 100"),
    (1.0, 60.0, "1 : 60"),
    (1.0, 50.0, "1 : 50"),
    (1.0, 40.0, "1 : 40"),
    (1.0, 30.0, "1 : 30"),
    (1.0, 20.0, "1 : 20"),
    (1.0, 10.0, "1 : 10"),
    (1.0, 5.0, "1 : 5"),
    (1.0, 2.0, "1 : 2"),
    (1.0, 1.0, "1 : 1"),
    (10.0, 1.0, "10 : 1"),
    (20.0, 1.0, "20 : 1"),
    (50.0, 1.0, "50 : 1"),
]
SCALES_BY_STYLE: dict[int, list[tuple[float, float, str]]] = {
    1: ARCH_SCALES,
    2: CIVIL_SCALES,
    3: METRIC_SCALES,
}
ALL_SCALES: list[tuple[float, float, str]] = ARCH_SCALES + CIVIL_SCALES + METRIC_SCALES


def format_custom_scale(sf1: float, sf2: float) -> str:
    try:
        drawing_units = float(sf1)
        real_units = float(sf2)
    except (TypeError, ValueError):
        return ""
    if (
        not math.isfinite(drawing_units)
        or not math.isfinite(real_units)
        or drawing_units <= 0.0
        or real_units <= 0.0
    ):
        return ""
    drawing_text = f"{drawing_units:.15g}"
    if math.isclose(real_units, 12.0, rel_tol=0.0, abs_tol=1e-9):
        return f'{drawing_text}" = 1\' 0"'
    return f"{drawing_text} : {real_units:.15g}"
