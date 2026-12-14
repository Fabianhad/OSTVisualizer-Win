from dataclasses import dataclass, field
from typing import Any

from ...domain.entities.annotation import BidAnnotation
from ...domain.entities.condition import Condition
from ...domain.entities.identity_refs import BidRef
from ...domain.entities.named_view import NamedView
from ...domain.entities.page import Page
from ...domain.entities.takeoff import Takeoff


@dataclass
class PageViewDto:
    page: Page | None
    takeoffs: list[Takeoff] = field(default_factory=list)
    conditions: dict[str, Condition] = field(default_factory=dict)
    color_map: dict[str, Any] = field(default_factory=dict)
    bid_ref: BidRef | None = None
    annotations: list[BidAnnotation] = field(default_factory=list)
    ordered_pages: list[Page] = field(default_factory=list)
    named_view: NamedView | None = None
    page_area_selections: dict[str, str | None] = field(default_factory=dict)
    hidden_layer_uids: set[str] = field(default_factory=set)
    annotation_layer_uid: str | None = None

    def is_layer_visible(self, layer_uid: str | None) -> bool:
        layer_key = str(layer_uid or "")
        if not layer_key:
            return True
        return all(
            str(hidden_uid) != layer_key for hidden_uid in self.hidden_layer_uids
        )
