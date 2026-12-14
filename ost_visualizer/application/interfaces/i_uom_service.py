from typing import Protocol


class IUOMService(Protocol):
    def calculate_bounding_box_inches(
        self, position: list[float]
    ) -> tuple[float, float]: ...
    def calculate_net_area_sf(
        self,
        position: list[float],
        hole_positions: list[list[float]] | None = None,
    ) -> float: ...
    def calculate_condition_quantities(
        self,
        condition_type: int,
        calc_type1: int,
        calc_type2: int,
        calc_type3: int,
        uom1: int,
        uom2: int,
        uom3: int,
        width: float,
        height: float,
        depth: float,
        thickness: float,
        position: list[float] | None = None,
        hole_positions: list[list[float]] | None = None,
        attachment_footprint: float = 0.0,
        attachment_perimeter: float = 0.0,
        rise: float = 0.0,
        run: float = 0.0,
        grid_size1: float = 0.0,
        grid_size2: float = 0.0,
        gap: float = 0.0,
        curve: int = -1,
        round_quantity: bool = False,
        round_up: float = 0.0,
    ) -> tuple[float, float, float]: ...
