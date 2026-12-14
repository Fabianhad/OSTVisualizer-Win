from dataclasses import dataclass

from .identity_refs import BidRef


@dataclass
class AnnotationView:
    uid: str
    bid_uid: str
    target_page_uid: str
    target_named_view_uid: str | None = None
    file_path: str | None = None

    def update_view_target(
        self, page_uid: str, named_view_uid: str | None = None
    ) -> None:
        self.target_page_uid = page_uid
        self.target_named_view_uid = named_view_uid

    @property
    def bid_ref(self) -> BidRef | None:
        if not self.bid_uid or not self.file_path:
            return None
        return BidRef(file_path=self.file_path, bid_uid=self.bid_uid)
