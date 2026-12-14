from typing import Protocol

from ..entities.annotation_view import AnnotationView
from ..entities.identity_refs import BidRef


class IAnnotationViewRepository(Protocol):
    def get_active_view(self) -> AnnotationView | None: ...
    def create_view(
        self,
        bid_ref: BidRef,
        target_page_uid: str,
        target_named_view_uid: str | None = None,
    ) -> AnnotationView: ...
    def update_view(self, view: AnnotationView) -> None: ...
