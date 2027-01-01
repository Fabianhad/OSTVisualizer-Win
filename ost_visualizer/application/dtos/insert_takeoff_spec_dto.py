from dataclasses import dataclass, field
from typing import Any


@dataclass
class InsertTakeoffSpec:
    condition_uid: str
    page_uid: str
    area_uid: str | None
    position: list[float]
    parent_uid: str | None = None
    curve: int = -1
    rotation: float = 0.0
    is_negative: bool = False
    raw_extras: dict[str, Any] = field(default_factory=dict)
    source_bid_uid: str | None = None
    keeps_guid: bool = False
