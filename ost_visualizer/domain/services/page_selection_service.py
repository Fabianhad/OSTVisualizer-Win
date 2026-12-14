from collections.abc import Iterable

from ...shared.texts import (
    PAGE_LABEL_PAGE,
    PAGE_SELECTION_SERVICE_LABEL_ITEMS_WITHOUT_PAGE,
)
from ..entities.annotation import BidAnnotation
from ..entities.page import Page
from ..entities.takeoff import Takeoff


class PageSelectionService:
    def __init__(self):
        self.pages: dict[str, Page] = {}
        self.selected_page_uids: list[str] = []
        self._annotations: list[BidAnnotation] = []

    def set_pages(self, pages: dict[str, Page]) -> None:
        self.pages = dict(pages)
        self.selected_page_uids = [
            uid for uid in self.selected_page_uids if uid in self.pages
        ]

    def set_annotations(self, annotations: list[BidAnnotation]) -> None:
        self._annotations = list(annotations)

    def add_annotations(self, annotations: list[BidAnnotation]) -> None:
        if not annotations:
            return
        replacement_keys = {
            (str(annotation.uid), str(annotation.annotation_type))
            for annotation in annotations
        }
        self._annotations = [
            annotation
            for annotation in self._annotations
            if (str(annotation.uid), str(annotation.annotation_type))
            not in replacement_keys
        ]
        self._annotations.extend(annotations)

    def remove_annotations_by_keys(
        self, annotation_keys: Iterable[tuple[str, str]]
    ) -> list[str]:
        wanted = {
            (str(uid), str(annotation_type)) for uid, annotation_type in annotation_keys
        }
        if not wanted:
            return []
        page_uids: list[str] = []
        seen_pages = set()
        kept: list[BidAnnotation] = []
        for annotation in self._annotations:
            key = (str(annotation.uid), str(annotation.annotation_type))
            if key not in wanted:
                kept.append(annotation)
                continue
            if annotation.page_uid and annotation.page_uid not in seen_pages:
                page_uids.append(annotation.page_uid)
                seen_pages.add(annotation.page_uid)
        self._annotations = kept
        return page_uids

    def clear(self) -> None:
        self.pages.clear()
        self.selected_page_uids.clear()
        self._annotations.clear()

    def select_pages(self, page_uids: Iterable[str]) -> list[str]:
        unique_uids: list[str] = []
        seen = set()
        for uid in page_uids:
            if uid and uid not in seen:
                seen.add(uid)
                unique_uids.append(uid)
        self.selected_page_uids = unique_uids
        return self.get_selected_pages()

    def clear_selection(self) -> None:
        self.selected_page_uids.clear()

    def get_selected_pages(self) -> list[str]:
        return self.selected_page_uids[:]

    def has_takeoffs_for_pages(self, page_uids: Iterable[str]) -> bool:
        return any(self.get_page_takeoffs(uid) for uid in page_uids)

    def get_page_name(self, page_uid: str) -> str:
        if page_uid == "NO_PAGE_ID":
            return PAGE_SELECTION_SERVICE_LABEL_ITEMS_WITHOUT_PAGE
        page = self.pages.get(page_uid)
        if not page:
            return PAGE_LABEL_PAGE.format(uid=page_uid)
        return page.name

    def get_page(self, page_uid: str) -> Page | None:
        return self.pages.get(page_uid)

    def get_all_takeoffs(self) -> list[Takeoff]:
        takeoffs: list[Takeoff] = []
        for page in self.pages.values():
            takeoffs.extend(page.takeoffs)
        return takeoffs

    def get_page_takeoffs(self, page_uid: str) -> list[Takeoff]:
        page = self.pages.get(page_uid)
        return page.takeoffs if page else []

    def get_all_selected_takeoffs(self) -> list[Takeoff]:
        takeoffs: list[Takeoff] = []
        for uid in self.selected_page_uids:
            takeoffs.extend(self.get_page_takeoffs(uid))
        return takeoffs

    def get_page_annotations(self, page_uid: str) -> list[BidAnnotation]:
        return [a for a in self._annotations if str(a.page_uid) == str(page_uid)]

    def get_all_annotations(self) -> list[BidAnnotation]:
        return self._annotations[:]
