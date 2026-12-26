from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .employee import Employee, PayClass


@dataclass
class JobStatus:
    uid: str
    name: str
    locked: bool = False
    sequence: int = 0


def resolve_bid_status_lock(
    job_statuses: Iterable[JobStatus], bid_status_uid: str | None
) -> bool | None:
    if bid_status_uid is None or bid_status_uid == "":
        return False
    for status in job_statuses:
        if str(status.uid) == str(bid_status_uid):
            return status.locked
    return None


@dataclass
class CoverSheetPage:
    uid: str
    sheet_no: str
    name: str
    width: float
    height: float
    scale_factor1: float
    scale_factor2: float
    image_path: str
    overlay_image_path: str
    index: int
    show_mode: int
    multi_page_count: int = 0


@dataclass
class CoverSheetFolder:
    uid: str
    name: str
    pages: list[CoverSheetPage] = field(default_factory=list)
    subfolders: dict[str, CoverSheetFolder] = field(default_factory=dict)


@dataclass
class CoverSheetData:
    bid_uid: str
    job_status_uid: str
    job_name: str
    estimator_uid: str
    notes: str
    bid_date: str
    bid_no: str
    job_id: str
    measure_base: int = 0
    takeoff_increments: float = 1.0
    scale_style: int = 1
    scale_factor1: float = 0.25
    scale_factor2: float = 12.0
    page_width: float = 42.0
    page_height: float = 30.0
    folders: dict[str, CoverSheetFolder] = field(default_factory=dict)
    pages_without_folder: list[CoverSheetPage] = field(default_factory=list)
    job_statuses: list[JobStatus] = field(default_factory=list)
    employees: list[Employee] = field(default_factory=list)
    pay_classes: list[PayClass] = field(default_factory=list)
    used_job_status_uids: set[str] = field(default_factory=set)
    unread_families: frozenset[str] = frozenset()
