from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from ...domain.dtos.raw_bid_data_dto import RawBidData
from ...domain.entities.area import BidAreaChangeset
from ..dtos.create_condition_spec_dto import CreateConditionSpec
from ..dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ..dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ..dtos.left_out_notes_dto import LeftOutNotes
from ..dtos.paste_ref_remap_dto import PasteRefRemap
from ..dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ..dtos.update_condition_dto import UpdateConditionDto


class IMdbWriter(Protocol):
    def delete_bids(self, db_path: str, bid_uids: list[str]) -> bool: ...
    def delete_projects(self, db_path: str, project_uids: list[str]) -> bool: ...
    def create_project(self, db_path: str, name: str) -> str | None: ...
    def rename_project(self, db_path: str, project_uid: str, new_name: str) -> bool: ...
    def move_bids_to_project(
        self,
        db_path: str,
        bid_uids: list[str],
        project_uid: str,
        orig_project_uid: str | None = None,
    ) -> bool: ...
    def orphan_bids(self, db_path: str, bid_uids: list[str]) -> bool: ...
    def duplicate_bid(
        self, db_path: str, bid_uid: str, left_out_notes: LeftOutNotes | None = None
    ) -> str | None: ...
    def create_bid(
        self, db_path: str, project_uid: str | None, updates: dict[str, Any]
    ) -> str | None: ...
    def import_ost_data(
        self,
        db_path: str,
        raw_data: RawBidData,
        transform_fn: Callable,
        target_project_uid: str | None = None,
    ) -> bool: ...
    def save_cover_sheet(
        self, db_path: str, bid_uid: str, updates: dict[str, Any]
    ) -> bool: ...
    def update_bid_job_status(
        self, db_path: str, bid_uid: str, job_status_uid: str | None
    ) -> bool: ...
    def save_job_statuses(
        self, db_path: str, changes: dict[str, Any]
    ) -> dict[str, str] | None: ...
    def save_bid_areas(
        self, db_path: str, bid_uid: str, changes: BidAreaChangeset
    ) -> dict[str, str] | None: ...
    def save_page_scale(
        self, db_path: str, page_uid: str, sf1: float, sf2: float
    ) -> bool: ...
    def save_page_name(self, db_path: str, page_uid: str, name: str) -> bool: ...
    def save_page_show_mode(
        self, db_path: str, page_uid: str, show_mode: int
    ) -> bool: ...
    def save_page_overlay_image(
        self, db_path: str, page_uid: str, overlay_image_path: str
    ) -> bool: ...
    def save_page_overlay_rect(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
    ) -> bool: ...
    def save_page_overlay_placement(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
        overlay_rotation: float,
        overlay_resized: bool,
        deskew_rotation: float,
    ) -> bool: ...
    def save_page_invert(self, db_path: str, page_uid: str, invert: bool) -> bool: ...
    def save_page_bitonal(self, db_path: str, page_uid: str, bitonal: bool) -> bool: ...
    def save_page_image_adjustments(
        self,
        db_path: str,
        page_uids: list[str],
        rotation: int,
        flip_x: bool,
        flip_y: bool,
        invert: bool,
        bitonal: bool,
    ) -> bool: ...
    def save_page_area(self, db_path: str, page_uid: str, area_uid: str) -> bool: ...
    def delete_pages(self, db_path: str, page_uids: list[str]) -> bool: ...
    def save_takeoffs_area(
        self, db_path: str, takeoff_uids: list[str], area_uid: str
    ) -> bool: ...
    def save_takeoffs_condition(
        self, db_path: str, takeoff_uids: list[str], condition_uid: str
    ) -> bool: ...
    def set_takeoffs_negative(
        self, db_path: str, takeoff_uids: list[str], is_negative: bool
    ) -> bool: ...
    def set_takeoff_curve(
        self, db_path: str, takeoff_uid: str, position: list[float], curve: int
    ) -> bool: ...
    def save_takeoff_positions(
        self, db_path: str, positions: list[tuple[str, list[float]]]
    ) -> bool: ...
    def save_takeoff_rotations(
        self, db_path: str, rotations: list[tuple[str, float]]
    ) -> bool: ...
    def save_takeoff_text_properties(
        self, db_path: str, updates: list[tuple[str, dict[str, Any]]]
    ) -> bool: ...
    def delete_takeoffs(self, db_path: str, takeoff_uids: list[str]) -> bool: ...
    def removed_takeoff_rows(
        self, db_path: str, takeoff_uids: list[str]
    ) -> RemovedTakeoffRows: ...
    def restore_removed_takeoff_rows(
        self,
        db_path: str,
        bid_uid: str,
        removed: RemovedTakeoffRows,
        restored_uids: Mapping[str, str],
        moved_uids: Mapping[str, str],
    ) -> int: ...
    def save_annotation_positions(
        self, db_path: str, positions: list[tuple[str, str, list[float]]]
    ) -> bool: ...
    def save_annotation_text_properties(
        self, db_path: str, updates: list[tuple[str, str, dict[str, Any]]]
    ) -> bool: ...
    def save_annotation_styles(
        self, db_path: str, updates: list[tuple[str, str, dict[str, Any]]]
    ) -> bool: ...
    def insert_takeoffs(
        self,
        db_path: str,
        bid_uid: str,
        takeoff_specs: list[InsertTakeoffSpec],
    ) -> list[str]: ...
    def with_existing_layers(
        self, db_path: str, bid_uid: str, specs: Sequence[InsertAnnotationSpec]
    ) -> list[InsertAnnotationSpec]: ...
    def insert_annotations(
        self,
        db_path: str,
        bid_uid: str,
        specs: list[InsertAnnotationSpec],
        ref_remap: PasteRefRemap | None = None,
    ) -> list[str]: ...
    def duplicate_conditions(
        self, db_path: str, bid_uid: str, condition_uids: list[str]
    ) -> list[str]: ...
    def duplicate_conditions_to_bid(
        self,
        db_path: str,
        source_bid_uid: str,
        destination_bid_uid: str,
        condition_uids: list[str],
    ) -> dict[str, str]: ...
    def insert_condition(
        self, db_path: str, bid_uid: str, spec: CreateConditionSpec
    ) -> str | None: ...
    def delete_conditions(
        self, db_path: str, bid_uid: str, condition_uids: list[str]
    ) -> bool: ...
    def insert_condition_folder(
        self,
        db_path: str,
        bid_uid: str,
        name: str,
        parent_uid: str | None = None,
    ) -> str | None: ...
    def rename_condition_folder(
        self, db_path: str, folder_uid: str, name: str
    ) -> bool: ...
    def delete_condition_folders(
        self, db_path: str, folder_uids: list[str]
    ) -> bool: ...
    def update_condition(
        self,
        db_path: str,
        bid_uid: str,
        condition_uid: str,
        updates: UpdateConditionDto,
    ) -> bool: ...
    def renumber_conditions(
        self, db_path: str, bid_uid: str, ordered_condition_uids: list[str]
    ) -> bool: ...
    def save_page_view_state(
        self,
        db_path: str,
        page_uid: str,
        zoom_fac: float,
        current_x: float,
        current_y: float,
    ) -> bool: ...
    def read_page_settings(
        self, db_path: str, page_uids: tuple[str, ...]
    ) -> dict[str, dict[str, object]]: ...
    def read_layer_settings(
        self, db_path: str, layer_uids: tuple[str, ...]
    ) -> dict[str, dict[str, object]]: ...
    def update_layer_show(
        self, db_path: str, layer_uid: str, show: bool, *, bid_uid=None
    ) -> bool: ...
    def update_default_layer_show(
        self, db_path: str, layer_uid: str, show: bool
    ) -> bool: ...
    def insert_layer(
        self, db_path: str, bid_uid: str, name: str, after_sequence: int
    ) -> str | None: ...
    def insert_default_layer(
        self, db_path: str, name: str, after_sequence: int
    ) -> str | None: ...
    def delete_layer(self, db_path: str, layer_uid: str) -> bool: ...
    def delete_default_layer(self, db_path: str, layer_uid: str) -> bool: ...
    def update_all_layers_show(
        self,
        db_path: str,
        bid_uid: str,
        show: bool,
        layer_uids: list[str] | None = None,
    ) -> bool: ...
    def update_all_default_layers_show(self, db_path: str, show: bool) -> bool: ...
    def swap_layer_sequence(
        self, db_path: str, layer_uid_a: str, layer_uid_b: str, *, bid_uid=None
    ) -> bool: ...
    def swap_default_layer_sequence(
        self, db_path: str, layer_uid_a: str, layer_uid_b: str
    ) -> bool: ...
    def update_layer_name(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> bool: ...
    def update_default_layer_name(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> bool: ...
    def save_employees(
        self, db_path: str, changes: dict[str, Any]
    ) -> dict[str, str] | None: ...
    def save_pay_classes(
        self, db_path: str, changes: dict[str, Any]
    ) -> dict[str, str] | None: ...
    def save_condition_types(
        self, db_path: str, changes: dict[str, Any]
    ) -> dict[str, str] | None: ...
    def delete_annotations(
        self, db_path: str, annotations: list[tuple[str, str]]
    ) -> bool: ...
    def save_bid_selected_page(
        self, db_path: str, bid_uid: str, page_uid: str
    ) -> bool: ...
