from .uom_service import (
    ConditionQuantityRequest,
    calculate_bounding_box_inches as _calculate_bounding_box_inches,
    calculate_condition_quantities as _calculate_condition_quantities,
    calculate_net_area_sf as _calculate_net_area_sf,
)


class UOMDomainService:
    def calculate_bounding_box_inches(
        self, position: list[float]
    ) -> tuple[float, float]:
        return _calculate_bounding_box_inches(position)

    def calculate_net_area_sf(
        self,
        position: list[float],
        hole_positions: list[list[float]] | None = None,
    ) -> float:
        return _calculate_net_area_sf(position, hole_positions)

    def calculate_condition_quantities(
        self, request: ConditionQuantityRequest
    ) -> tuple[float, float, float]:
        return _calculate_condition_quantities(request)
