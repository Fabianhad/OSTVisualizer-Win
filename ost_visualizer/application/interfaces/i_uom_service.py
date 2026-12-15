from typing import Protocol

from ...domain.services.uom_service import ConditionQuantityRequest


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
        self, request: ConditionQuantityRequest
    ) -> tuple[float, float, float]: ...
