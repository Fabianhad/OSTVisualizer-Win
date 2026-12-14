from dataclasses import dataclass


@dataclass
class BidConditionFolder:
    uid: str
    name: str = ""
    bid_uid: str = ""
    parent_uid: str | None = None
