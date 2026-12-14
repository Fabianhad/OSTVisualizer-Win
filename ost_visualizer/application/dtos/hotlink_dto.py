from dataclasses import dataclass


@dataclass
class HotlinkDto:
    uid: str
    bid_page_uid: str
    target_view_uid: str | None
    center_x: float
    center_y: float
    radius: float
