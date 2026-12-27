from dataclasses import dataclass, field
from typing import Any

from .annotation import BidAnnotation
from .area import BidArea
from .cdn_type import CdnType
from .condition import Condition
from .condition_folder import BidConditionFolder
from .cover_sheet import CoverSheetData
from .hierarchy_data import HierarchyData, HierarchyFileEntry
from .layer import BidLayer
from .page import Page
from .page_info import BidPageInfo
from .takeoff import Takeoff


@dataclass
class FileLoadResult:
    success: bool
    hierarchy: HierarchyData = field(default_factory=HierarchyData)
    parsed_hierarchy: HierarchyFileEntry | None = None
    cdn_types: dict[str, CdnType] = field(default_factory=dict)
    error_message: str | None = None
    pages: dict[str, Page] = field(default_factory=dict)


@dataclass
class BidLoadResult:
    bid_conditions: dict[str, Condition] = field(default_factory=dict)
    bid_takeoffs: list[Takeoff] = field(default_factory=list)
    bid_areas: dict[str, BidArea] = field(default_factory=dict)
    bid_pages: dict[str, BidPageInfo] = field(default_factory=dict)
    pages: dict[str, Page] = field(default_factory=dict)
    page_area_selections: dict[str, str | None] = field(default_factory=dict)
    bid_annotations: list[BidAnnotation] = field(default_factory=list)
    bid_layers: list[BidLayer] = field(default_factory=list)
    bid_layers_unread: bool = False
    bid_condition_folders: dict[str, BidConditionFolder] = field(default_factory=dict)
    condition_folders_unread: bool = False
    selected_page_uid: str | None = None
    takeoff_extras: dict[str, dict[str, Any]] = field(default_factory=dict)
    cover_sheet_data: CoverSheetData | None = None
    page_delete_content_uids: frozenset[str] | None = None
    unread_tables: frozenset[str] = frozenset()
    damaged_shared_rows: tuple[Any, ...] = ()
