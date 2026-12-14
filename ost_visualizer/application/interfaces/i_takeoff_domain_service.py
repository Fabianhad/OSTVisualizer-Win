from typing import Protocol

from ...domain.entities.condition import Condition
from ...domain.entities.takeoff import Takeoff


class ITakeoffDomainService(Protocol):
    def group_takeoffs_by_type(
        self,
        bid_conditions: dict[str, Condition],
        bid_takeoffs: list[Takeoff],
    ) -> dict[int, list[Takeoff]]: ...
    def group_area_takeoffs_with_holes(
        self,
        bid_takeoffs: list[Takeoff],
        bid_conditions: dict[str, Condition],
    ) -> tuple[list[Takeoff], dict[str, list[Takeoff]]]: ...
