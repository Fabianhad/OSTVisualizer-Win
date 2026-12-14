from typing import Protocol


class ILinearGeometry(Protocol):
    def calc_chord_length(
        self, x1: float, y1: float, x2: float, y2: float
    ) -> float: ...
    def proc_curved_pos(
        self,
        pos: list[float],
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        cx: float,
        cy: float,
    ) -> tuple[float, float, float, float, float, float]: ...
    def gen_curve_pts(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        cx: float,
        cy: float,
        num_pts: int,
    ) -> list[float]: ...
    def gen_thick_curve_offsets(
        self,
        curve_pts: list[float],
        thickness: float,
    ) -> tuple[list[float], list[float]]: ...
