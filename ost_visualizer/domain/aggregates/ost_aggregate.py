import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from ..entities.annotation import BidAnnotation
from ..entities.hierarchy_data import HierarchyBidInfo, HierarchyData
from ..entities.hierarchy_manager import HierarchyManager
from ..entities.page import Page
from ..entities.takeoff import Takeoff
from ..services.file_manager_service import FileManager
from ..services.page_selection_service import PageSelectionService

if TYPE_CHECKING:
    from ..entities.area import BidArea
    from ..entities.bid import Bid
    from ..entities.cdn_type import CdnType
    from ..entities.condition import Condition
    from ..entities.condition_folder import BidConditionFolder
    from ..entities.identity_refs import BidRef
    from ..entities.layer import BidLayer
    from ..entities.project import Project


class OstAggregate:
    def __init__(
        self,
        file_manager: FileManager,
        logger: logging.Logger | None = None,
    ):
        self.logger = logger or logging.getLogger(__name__)
        self.file_manager = file_manager
        self._hierarchy_manager = HierarchyManager()
        self._page_selection = PageSelectionService()
        self.projects: list[Project] = []
        self.bid_conditions: dict[str, Condition] = {}
        self.bid_takeoffs: list[Takeoff] = []
        self.bid_areas: dict[str, BidArea] = {}
        self.bid_takeoff_extras: dict[str, dict[str, Any]] = {}
        self.cdn_types: dict[str, CdnType] = {}
        self.bid_condition_folders: dict[str, BidConditionFolder] = {}
        self.condition_folders_unread: bool = False
        self.page_area_selections: dict[str, str | None] = {}
        self.bid_layers: list[BidLayer] = []
        self.bid_layers_unread: bool = False
        self.bid_layer_visibility: dict[str, bool] = {}
        self.bid_layer_names_by_uid: dict[str, str] = {}
        self.stored_layer_names: dict[str, str] = {}
        self.bid_layer_visibility_by_name: dict[str, bool] = {}
        self.unread_tables: frozenset[str] = frozenset()
        self.current_bid_ref: BidRef | None = None
        self.current_bid: Bid | None = None
        self.current_bid_locked: bool = False
        self.replaced_bid_name: str | None = None
        self.last_selected_page_uid: str | None = None

    @property
    def current_bid_file_path(self) -> str | None:
        return self.current_bid_ref.file_path if self.current_bid_ref else None

    def set_hierarchy(self, data: HierarchyData) -> None:
        before = self._open_bid_info()
        self._hierarchy_manager.set_hierarchy(data)
        after = self._open_bid_info()
        if (
            self.replaced_bid_name is None
            and before is not None
            and after is not None
            and before.guid != after.guid
        ):
            # Undo steps and waiting settings still belong to the bid of the old name.
            self.replaced_bid_name = before.name

    def _open_bid_info(self) -> HierarchyBidInfo | None:
        if self.current_bid_ref is None:
            return None
        return self.find_bid_info(self.current_bid_ref)

    def get_hierarchy_data(self) -> HierarchyData:
        return self._hierarchy_manager.data

    def find_bid_info(self, bid_ref) -> HierarchyBidInfo | None:
        return self._hierarchy_manager.find_bid_info(bid_ref)

    def bid_exists(self, bid_ref) -> bool:
        return self._hierarchy_manager.bid_exists(bid_ref)

    def get_current_file_path(self) -> str | None:
        return self.file_manager.current_file_path

    def set_current_file_path(self, file_path: str) -> None:
        self.file_manager.current_file_path = file_path

    def set_pages(self, pages: dict[str, Page]) -> None:
        self._page_selection.set_pages(pages)
        if self.current_bid is not None:
            self.current_bid.replace_pages(pages.values())

    def set_annotations(self, annotations: list[BidAnnotation]) -> None:
        self._page_selection.set_annotations(annotations)

    def add_annotations(self, annotations: list[BidAnnotation]) -> None:
        self._page_selection.add_annotations(annotations)

    def remove_annotations_by_keys(
        self, annotation_keys: Iterable[tuple[str, str]]
    ) -> list[str]:
        return self._page_selection.remove_annotations_by_keys(annotation_keys)

    def select_pages(self, page_uids: Iterable[str]) -> list[str]:
        return self._page_selection.select_pages(page_uids)

    def clear_page_selection(self) -> None:
        self._page_selection.clear()

    def deselect_pages(self) -> None:
        self._page_selection.clear_selection()

    def get_selected_pages(self) -> list[str]:
        return self._page_selection.get_selected_pages()

    def get_page(self, page_uid: str) -> Page | None:
        return self._page_selection.get_page(page_uid)

    def get_all_pages(self) -> list[Page]:
        return list(self._page_selection.pages.values())

    def get_page_name(self, page_uid: str) -> str:
        return self._page_selection.get_page_name(page_uid)

    def get_page_takeoffs(self, page_uid: str) -> list[Takeoff]:
        return self._page_selection.get_page_takeoffs(page_uid)

    def get_all_takeoffs(self) -> list[Takeoff]:
        return self._page_selection.get_all_takeoffs()

    def get_all_selected_takeoffs(self) -> list[Takeoff]:
        return self._page_selection.get_all_selected_takeoffs()

    def has_takeoffs_for_pages(self, page_uids: Iterable[str]) -> bool:
        return self._page_selection.has_takeoffs_for_pages(page_uids)

    def get_page_annotations(self, page_uid: str) -> list[BidAnnotation]:
        return self._page_selection.get_page_annotations(page_uid)

    def get_all_annotations(self) -> list[BidAnnotation]:
        return self._page_selection.get_all_annotations()

    def get_takeoff_extras(self, takeoff_uid: str) -> dict[str, Any]:
        return self.bid_takeoff_extras.get(str(takeoff_uid), {})

    def clear_bid(self) -> None:
        self.bid_conditions = {}
        self.bid_takeoffs = []
        self.bid_areas = {}
        self.bid_takeoff_extras = {}
        self.bid_condition_folders = {}
        self.condition_folders_unread = False
        self.page_area_selections = {}
        self.bid_layers = []
        self.bid_layers_unread = False
        self.bid_layer_visibility = {}
        self.bid_layer_names_by_uid = {}
        self.stored_layer_names = {}
        self.bid_layer_visibility_by_name = {}
        self.unread_tables = frozenset()
        self.current_bid_ref = None
        self.current_bid = None
        self.current_bid_locked = False
        self.replaced_bid_name = None
        self.last_selected_page_uid = None
        self._page_selection.clear()
