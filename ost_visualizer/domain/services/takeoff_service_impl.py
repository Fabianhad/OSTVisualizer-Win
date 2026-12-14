from ..entities.condition import Condition
from ..entities.takeoff import Takeoff
from .takeoff_domain_service import (
    group_area_takeoffs_with_holes,
    group_takeoffs_by_type,
)


class TakeoffDomainService:
    def group_takeoffs_by_type(
        self,
        bid_conditions: dict[str, Condition],
        bid_takeoffs: list[Takeoff],
    ) -> dict[int, list[Takeoff]]:
        return group_takeoffs_by_type(bid_conditions, bid_takeoffs)

    def group_area_takeoffs_with_holes(
        self,
        bid_takeoffs: list[Takeoff],
        bid_conditions: dict[str, Condition],
    ) -> tuple[list[Takeoff], dict[str, list[Takeoff]]]:
        return group_area_takeoffs_with_holes(bid_takeoffs, bid_conditions)
