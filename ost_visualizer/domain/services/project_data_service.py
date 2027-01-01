from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace

from ...domain.aggregates.ost_aggregate import OstAggregate
from ...domain.entities.area import (
    UNASSIGNED_AREA_UID,
    BidArea,
    is_unassigned_area_uid,
    normalize_area_uid,
)
from ...domain.entities.bid import Bid
from ...domain.entities.cdn_type import CdnType
from ...domain.entities.condition import Condition
from ...domain.entities.file_results import BidLoadResult
from ...domain.entities.file_state import normalize_path
from ...domain.entities.hierarchy_data import HierarchyData, HierarchyFileEntry
from ...domain.entities.identity_refs import BidRef, UsedItems
from ...domain.entities.page import Page
from ...domain.entities.project_factory import build_bid, build_projects
from ...domain.entities.takeoff import Takeoff
from ...shared.texts import (
    BULK_WRITE_HELPERS_LABEL_CONDITIONS,
    PROJECT_DATA_SERVICE_LABEL_UNKNOWN,
)
from ..entities.annotation import (
    ANNOTATION_KIND_LABELS,
    BidAnnotation,
    hex_color_to_int,
    int_color_to_hex,
)
from ..entities.condition_folder import BidConditionFolder
from ..entities.layer import (
    ANNOTATION_LAYER_NAME,
    IMAGE_LAYER_NAME,
    BidLayer,
    Layer,
    LayerSet,
    is_comments_layer_name,
    is_shared_template_layer,
    merge_layers_for_bid,
    normalize_layer_name,
    with_saved_layer,
)
from ..errors import (
    annotation_layer_lookup_requires_the_current,
    unsupported_master_data_usage_kind,
)
from .condition_quantity_service import compute_page_quantities
from .page_scale_transform import (
    position_rescale_factor_between_page_scales,
    rescale_annotation_position_between_page_scales,
    rescale_position_between_page_scales,
)
from .takeoff_domain_service import (
    is_takeoff_relevant_for_area_usage,
    is_takeoff_visible,
    takeoffs_can_reassign_to_condition,
)
from .uom_service import normalize_condition_uoms_for_system


@dataclass
class CollectedTakeoffsResult:
    takeoffs: list[Takeoff] = field(default_factory=list)
    valid_page_uids: list[str] = field(default_factory=list)
    page_count: int = 0
    total_takeoffs: int = 0

    def __post_init__(self) -> None:
        if self.page_count == 0:
            self.page_count = len(self.valid_page_uids)
        if self.total_takeoffs == 0:
            self.total_takeoffs = len(self.takeoffs)

    def is_empty(self) -> bool:
        return not self.takeoffs


def _converted_or_none(convert: Callable[[object], object], value: object):
    return None if value is None else convert(value)


def _listed_names(file_entry: HierarchyFileEntry) -> Iterator[tuple[str, bool, str]]:
    for bid in file_entry.orphan_bids:
        yield bid.uid, False, bid.name
    for uid, project in file_entry.bid_projects.items():
        yield uid, True, project.name
        for bid in project.bids:
            yield bid.uid, False, bid.name


class ProjectDataService:
    def __init__(self, model: OstAggregate):
        self.model = model
        self._default_layers_by_database: dict[str, tuple[BidLayer, ...]] = {}
        self._job_statuses_by_database: dict[str, tuple] = {}
        self._employees_by_database: dict[str, tuple] = {}
        self._pay_classes_by_database: dict[str, tuple] = {}
        self._used_job_status_uids_by_database: dict[str, frozenset[str]] = {}
        self._used_employee_uids_by_database: dict[str, frozenset[str]] = {}
        self._cover_sheet_by_database_bid: dict[tuple[str, str], object] = {}
        self._page_delete_content_by_database_bid: dict[
            tuple[str, str], frozenset[str]
        ] = {}
        self._settings_defaults_by_database: dict[str, dict] = {}
        self._transient_takeoffs: dict[str, Takeoff] = {}
        self._held_names: dict[tuple[str, str, bool], str | None] | None = None
        self._held_files: list[HierarchyFileEntry] = []

    def reset(self) -> None:
        self.model.clear_bid()
        self.model.cdn_types = {}
        self.model.projects = []
        self.model.set_hierarchy(HierarchyData())
        self._default_layers_by_database.clear()
        self._job_statuses_by_database.clear()
        self._employees_by_database.clear()
        self._pay_classes_by_database.clear()
        self._used_job_status_uids_by_database.clear()
        self._used_employee_uids_by_database.clear()
        self._cover_sheet_by_database_bid.clear()
        self._page_delete_content_by_database_bid.clear()
        self._settings_defaults_by_database.clear()
        self._transient_takeoffs.clear()

    def replace_database_settings(
        self,
        database_id: str,
        *,
        default_layers=None,
        job_statuses=None,
        employees=None,
        pay_classes=None,
        used_job_status_uids=None,
        used_employee_uids=None,
    ) -> None:
        if default_layers is not None:
            self._default_layers_by_database[database_id] = deepcopy(
                tuple(default_layers)
            )
        if job_statuses is not None:
            self._job_statuses_by_database[database_id] = deepcopy(tuple(job_statuses))
        if employees is not None:
            self._employees_by_database[database_id] = deepcopy(tuple(employees))
        if pay_classes is not None:
            self._pay_classes_by_database[database_id] = deepcopy(tuple(pay_classes))
        if used_job_status_uids is not None:
            self._used_job_status_uids_by_database[database_id] = frozenset(
                used_job_status_uids
            )
        if used_employee_uids is not None:
            self._used_employee_uids_by_database[database_id] = frozenset(
                used_employee_uids
            )

    def get_default_layer_snapshot(self, database_id: str) -> list[BidLayer]:
        return deepcopy(list(self._default_layers_by_database.get(database_id, ())))

    def get_job_status_snapshot(self, database_id: str) -> list:
        return deepcopy(list(self._job_statuses_by_database.get(database_id, ())))

    def get_employee_snapshot(self, database_id: str) -> list:
        return deepcopy(list(self._employees_by_database.get(database_id, ())))

    def get_pay_class_snapshot(self, database_id: str) -> list:
        return deepcopy(list(self._pay_classes_by_database.get(database_id, ())))

    def get_master_data_uids_in_use(self, database_id: str, kind: str) -> set[str]:
        if kind == "employees":
            return self.get_used_employee_uids(database_id)
        if kind == "job_statuses":
            return self.get_used_job_status_uids(database_id)
        if kind == "pay_classes":
            return {
                str(employee.pay_class_uid)
                for employee in self._employees_by_database.get(database_id, ())
                if employee.pay_class_uid
            }
        raise unsupported_master_data_usage_kind()

    def get_used_job_status_uids(self, database_id: str) -> set[str]:
        return set(self._used_job_status_uids_by_database.get(database_id, ()))

    def get_used_employee_uids(self, database_id: str) -> set[str]:
        return set(self._used_employee_uids_by_database.get(database_id, ()))

    def replace_cover_sheet_data(
        self, database_id: str, bid_uid: str, cover_sheet
    ) -> None:
        self._cover_sheet_by_database_bid[(database_id, str(bid_uid))] = deepcopy(
            cover_sheet
        )

    def get_cover_sheet_snapshot(self, database_id: str, bid_uid: str):
        return deepcopy(
            self._cover_sheet_by_database_bid.get((database_id, str(bid_uid)))
        )

    def replace_page_delete_content_uids(
        self, database_id: str, bid_uid: str, page_uids
    ) -> None:
        self._page_delete_content_by_database_bid[(database_id, str(bid_uid))] = (
            frozenset(str(uid) for uid in page_uids)
        )

    def get_page_delete_content_snapshot(
        self, database_id: str, bid_uid: str
    ) -> set[str]:
        return set(
            self._page_delete_content_by_database_bid.get(
                (database_id, str(bid_uid)), ()
            )
        )

    def replace_settings_defaults(self, database_id: str, defaults: dict) -> None:
        self._settings_defaults_by_database[database_id] = deepcopy(defaults)

    def get_settings_defaults_snapshot(self, database_id: str) -> dict:
        return deepcopy(self._settings_defaults_by_database.get(database_id, {}))

    def has_loaded_files(self) -> bool:
        return bool(self.model.get_hierarchy_data().loaded_files)

    def has_takeoffs_for_pages(self, page_uids: Iterable[str]) -> bool:
        return self.model.has_takeoffs_for_pages(page_uids)

    def collect_takeoffs_for_pages(
        self, page_uids: list[str], visible_only: bool = True
    ) -> CollectedTakeoffsResult:
        all_takeoffs: list[Takeoff] = []
        valid_pages: list[str] = []
        bid_conditions = self.model.bid_conditions
        for page_uid in page_uids:
            takeoffs = self.model.get_page_takeoffs(page_uid)
            if takeoffs:
                page_takeoffs = (
                    [t for t in takeoffs if is_takeoff_visible(t, bid_conditions)]
                    if visible_only
                    else list(takeoffs)
                )
                if page_takeoffs:
                    all_takeoffs.extend(page_takeoffs)
                    valid_pages.append(page_uid)
        return CollectedTakeoffsResult(
            takeoffs=all_takeoffs, valid_page_uids=valid_pages
        )

    def get_selected_page_uids(self) -> list[str]:
        return self.model.get_selected_pages()

    def get_current_bid(self) -> Bid | None:
        return self.model.current_bid

    def get_hierarchy(self) -> HierarchyData:
        return self.model.get_hierarchy_data()

    def replace_database_hierarchy(
        self,
        file_entry: HierarchyFileEntry,
        cdn_types: dict[str, CdnType],
    ) -> None:
        hierarchy = self.model.file_manager.register_loaded_hierarchy(
            file_entry,
            cdn_types,
        )
        repository = self.model.file_manager.project_repository
        self.model.cdn_types = repository.get_cdn_types(repository.active_file_path)
        current_bid_ref = self.model.current_bid_ref
        if current_bid_ref is not None and normalize_path(
            current_bid_ref.file_path
        ) == normalize_path(file_entry.file_path):
            for condition in self.model.bid_conditions.values():
                condition_type = (
                    self.model.cdn_types.get(str(condition.cdn_type_uid))
                    if condition.cdn_type_uid is not None
                    else None
                )
                condition.cdn_type_name = (
                    condition_type.name
                    if condition_type is not None
                    else PROJECT_DATA_SERVICE_LABEL_UNKNOWN
                )
        self.model.set_hierarchy(hierarchy)
        self.model.projects = build_projects(hierarchy)
        current_bid = self.model.current_bid
        if (
            current_bid_ref is not None
            and current_bid is not None
            and normalize_path(current_bid_ref.file_path)
            == normalize_path(file_entry.file_path)
        ):
            bid_info = self.model.find_bid_info(current_bid_ref)
            if bid_info is not None:
                refreshed_bid = build_bid(bid_info)
                current_bid.name = refreshed_bid.name
                current_bid.bid_no = refreshed_bid.bid_no
                current_bid.bid_date = refreshed_bid.bid_date
                current_bid.notes = refreshed_bid.notes
                current_bid.job_id = refreshed_bid.job_id
                current_bid.status = refreshed_bid.status
                current_bid.status_uid = refreshed_bid.status_uid
                current_bid.estimator = refreshed_bid.estimator
                current_bid.condition_count = refreshed_bid.condition_count
                current_bid.measure_base = refreshed_bid.measure_base
                metric = current_bid.measure_base == 1
                for condition in self.model.bid_conditions.values():
                    normalize_condition_uoms_for_system(condition, metric)
                current_bid.takeoff_increments = refreshed_bid.takeoff_increments
                current_bid.orig_bid_project_uid = refreshed_bid.orig_bid_project_uid
                current_bid.copy_from_bid_no = refreshed_bid.copy_from_bid_no
                current_bid.copy_timestamp = refreshed_bid.copy_timestamp
                current_bid.folders = refreshed_bid.folders
                current_bid.replace_pages(self.model.get_all_pages())

    def get_current_file_path(self) -> str | None:
        return self.model.get_current_file_path()

    def clear_page_selection(self) -> None:
        self.model.clear_page_selection()

    def clear_bid(self) -> None:
        self._transient_takeoffs.clear()
        self.model.clear_bid()

    def deselect_pages(self) -> None:
        self.model.deselect_pages()

    def select_pages(self, page_uids: list[str]) -> list[str]:
        return self.model.select_pages(page_uids)

    def get_page(self, page_uid: str) -> Page | None:
        return self.model.get_page(page_uid)

    def get_all_pages(self) -> list[Page]:
        return self.model.get_all_pages()

    def get_bid(self, bid_ref: BidRef) -> Bid | None:
        bid_info = self.model.find_bid_info(bid_ref)
        if not bid_info:
            return None
        if self.model.current_bid_ref == bid_ref and self.model.current_bid:
            return self.model.current_bid
        return build_bid(bid_info)

    def get_bid_conditions(self) -> dict[str, Condition]:
        return self.model.bid_conditions

    def replace_condition_family(
        self,
        bid_ref: BidRef,
        conditions: dict[str, Condition],
        folders: dict[str, BidConditionFolder],
    ) -> bool:
        if self.model.current_bid_ref != bid_ref:
            return False
        if self.model.current_bid is not None:
            metric = self.model.current_bid.measure_base == 1
            for condition in conditions.values():
                normalize_condition_uoms_for_system(condition, metric)
        self.model.bid_conditions = dict(conditions)
        self._synchronize_unlisted_layers(self._unlisted_layer_uids())
        self.model.bid_condition_folders = dict(folders)
        self.model.condition_folders_unread = False
        return True

    def replace_bid_areas(self, bid_ref: BidRef, areas: Iterable[BidArea]) -> bool:
        if self.model.current_bid_ref != bid_ref:
            return False
        self.model.bid_areas = {str(area.uid): area for area in areas}
        self.model.unread_tables -= {"BidAreas"}
        return True

    def record_bid_areas_read(
        self, bid_ref: BidRef, areas: Iterable[BidArea] | None
    ) -> None:
        if self.model.current_bid_ref != bid_ref:
            return
        if areas is None:
            self.model.unread_tables |= {"BidAreas"}
        elif self.are_bid_areas_unread():
            self.replace_bid_areas(bid_ref, areas)

    def replace_bid_areas_after_local_save(
        self,
        bid_ref: BidRef,
        areas: Iterable[BidArea],
        deleted_uids: Iterable[str],
    ) -> bool:
        if not self.replace_bid_areas(bid_ref, areas):
            return False
        deleted = {str(uid) for uid in deleted_uids if uid}
        if not deleted:
            return True
        for page_uid, area_uid in tuple(self.model.page_area_selections.items()):
            if str(area_uid or "") in deleted:
                self.model.page_area_selections[page_uid] = None
        for takeoff in self.model.bid_takeoffs:
            if str(takeoff.area_uid or "") in deleted:
                takeoff.area_uid = UNASSIGNED_AREA_UID
        return True

    def apply_page_scales(
        self,
        bid_ref: BidRef,
        pages: Iterable[Page],
        scale_factor1: float,
        scale_factor2: float,
    ) -> tuple[str, ...]:
        if self.model.current_bid_ref != bid_ref:
            return ()
        pages = {str(page.uid): page for page in pages}
        ordered_uids = tuple(pages)
        if not pages or any(
            self.model.get_page(uid) is not page for uid, page in pages.items()
        ):
            return ()
        target_scale = (float(scale_factor1), float(scale_factor2))
        source_scales = {
            uid: (page.scale_factor1, page.scale_factor2) for uid, page in pages.items()
        }
        takeoff_positions = {
            id(takeoff): rescale_position_between_page_scales(
                takeoff.position,
                source_scales[str(takeoff.page_uid)],
                target_scale,
            )
            for takeoff in self.model.bid_takeoffs
            if str(takeoff.page_uid) in pages
        }
        annotations = self.model.get_all_annotations()
        annotation_positions = {
            id(annotation): rescale_annotation_position_between_page_scales(
                annotation.annotation_type,
                annotation.position,
                source_scales[str(annotation.page_uid)],
                target_scale,
            )
            for annotation in annotations
            if str(annotation.page_uid) in pages
        }
        for uid, page in pages.items():
            factor = position_rescale_factor_between_page_scales(
                source_scales[uid], target_scale
            )
            rect_x, rect_y, rect_w, rect_h = page.overlay_rect
            if rect_w > 0.0 and rect_h > 0.0:
                page.overlay_rect = tuple(
                    float(value) * factor for value in (rect_x, rect_y, rect_w, rect_h)
                )
                page.overlay_offset_x = float(page.overlay_offset_x) * factor
                page.overlay_offset_y = float(page.overlay_offset_y) * factor
            page.scale_factor1, page.scale_factor2 = target_scale
        for takeoff in self.model.bid_takeoffs:
            position = takeoff_positions.get(id(takeoff))
            if position is not None:
                takeoff.position = position
        for annotation in annotations:
            position = annotation_positions.get(id(annotation))
            if position is not None:
                annotation.position = position
        self._sync_page_metadata(bid_ref, pages)
        return ordered_uids

    def apply_page_name(self, bid_ref: BidRef, page: Page, name: str) -> bool:
        if self.model.current_bid_ref != bid_ref or self.get_page(page.uid) is not page:
            return False
        page.name = name
        self._sync_page_metadata(bid_ref, {page.uid: page})
        return True

    def _sync_page_metadata(self, bid_ref: BidRef, pages: dict[str, Page]) -> None:
        containers = [
            self.model.find_bid_info(bid_ref),
            self.model.current_bid,
            self._cover_sheet_by_database_bid.get((bid_ref.file_path, bid_ref.bid_uid)),
        ]
        for container in containers:
            if container is None:
                continue
            records = list(container.pages_without_folder)
            folders = list(container.folders.values())
            while folders:
                folder = folders.pop()
                records.extend(folder.pages)
                folders.extend(folder.subfolders.values())
            for record in records:
                page = pages.get(str(record.uid))
                if page is not None:
                    record.name = page.name
                    record.scale_factor1 = page.scale_factor1
                    record.scale_factor2 = page.scale_factor2

    def replace_remote_bid_families(
        self,
        bid_ref: BidRef,
        bid_data: BidLoadResult,
        families: set[str],
    ) -> bool:
        if self.model.current_bid_ref != bid_ref:
            return False
        annotations_changed = "annotations" in families
        layers_changed = "layers" in families
        if "takeoffs" in families:
            authoritative_takeoffs = list(bid_data.bid_takeoffs)
            authoritative_uids = {
                str(takeoff.uid) for takeoff in authoritative_takeoffs
            }
            transient_takeoffs = [
                takeoff
                for uid, takeoff in self._transient_takeoffs.items()
                if uid not in authoritative_uids
            ]
            self.model.bid_takeoffs = authoritative_takeoffs + transient_takeoffs
            self.model.bid_takeoff_extras = dict(bid_data.takeoff_extras)
        if annotations_changed:
            self.model.set_annotations(list(bid_data.bid_annotations))
        if "pages" in families:
            self.model.set_pages(dict(bid_data.pages))
            self.model.page_area_selections = dict(bid_data.page_area_selections)
        if "takeoffs" in families:
            takeoffs_by_page: dict[str, list[Takeoff]] = {}
            for takeoff in self.model.bid_takeoffs:
                takeoffs_by_page.setdefault(str(takeoff.page_uid), []).append(takeoff)
            for page in self.model.get_all_pages():
                page.takeoffs = list(takeoffs_by_page.get(str(page.uid), ()))
        if layers_changed:
            self._replace_bid_layer_visibility_state(
                bid_data.bid_layers, keep_stored_names=False
            )
        elif "pages" in families:
            self._synchronize_unlisted_layers(self._unlisted_layer_uids())
        if annotations_changed or layers_changed:
            self._synchronize_annotation_visibility()
        return True

    def _synchronize_annotation_visibility(
        self, layer_uids: set[str] | None = None
    ) -> None:
        layer_set = self._bid_layer_set()
        for annotation in self.model.get_all_annotations():
            visibility = layer_set.resolve_layer_or_default(
                annotation.layer_uid or None, ANNOTATION_LAYER_NAME
            )
            annotation_layer_uid = str(visibility.uid or "")
            if (
                layer_uids is not None
                and annotation_layer_uid not in layer_uids
                and str(annotation.layer_uid or "") not in layer_uids
            ):
                continue
            annotation.visible = visibility.visible

    def _replace_bid_layer_visibility_state(
        self, layers: Iterable[BidLayer], *, keep_stored_names: bool = True
    ) -> None:
        layer_list = list(layers)
        unlisted_before = self._unlisted_layer_uids()
        if not keep_stored_names:
            self.model.stored_layer_names = {}
        self.model.bid_layers = layer_list
        self.model.bid_layers_unread = False
        self.model.bid_layer_visibility = {}
        self.model.bid_layer_names_by_uid = {}
        self.model.bid_layer_visibility_by_name = {}
        for layer in layer_list:
            if layer.uid:
                self.model.stored_layer_names[str(layer.uid)] = layer.name or ""
        listed_layers = self._listed_layers_by_name()
        for layer in (*listed_layers.values(), *layer_list):
            if layer.uid:
                self._record_layer_visibility(str(layer.uid), layer)
        for layer_uid, listed_layer in self._listed_layers_by_uid().items():
            self._record_layer_visibility(layer_uid, listed_layer)
        self._synchronize_unlisted_layers(unlisted_before | self._unlisted_layer_uids())

    def _listed_layers_by_name(self) -> dict[str, BidLayer]:
        return {
            normalize_layer_name(layer.name): layer
            for layer in merge_layers_for_bid(self.model.bid_layers)
            if not is_comments_layer_name(layer.name)
        }

    def _record_layer_visibility(self, layer_uid: str, layer: BidLayer) -> None:
        layer_name = normalize_layer_name(layer.name)
        visible = bool(layer.show)
        self.model.bid_layer_visibility[layer_uid] = visible
        if layer_name:
            self.model.bid_layer_names_by_uid[layer_uid] = layer_name
            self.model.bid_layer_visibility_by_name[layer_name] = visible

    def _listed_layers_by_uid(self) -> dict[str, BidLayer]:
        listed_layers = self._listed_layers_by_name()
        return {
            layer_uid: listed_layers[normalize_layer_name(stored_name)]
            for layer_uid, stored_name in self.model.stored_layer_names.items()
            if normalize_layer_name(stored_name) in listed_layers
        }

    def _unlisted_layer_uids(self) -> set[str]:
        return {
            layer_uid
            for layer_uid, listed_layer in self._listed_layers_by_uid().items()
            if str(listed_layer.uid) != layer_uid
        }

    def _synchronize_unlisted_layers(self, layer_uids: set[str]) -> None:
        visibility = self.model.bid_layer_visibility
        for condition in self.model.bid_conditions.values():
            layer_uid = str(condition.layer_uid or "")
            if layer_uid in layer_uids and layer_uid in visibility:
                condition.layer_visible = visibility[layer_uid]
        image_uids = [uid for uid in layer_uids if self.is_image_layer_uid(uid)]
        if image_uids:
            for page in self.model.get_all_pages():
                page.layer_visible = visibility[image_uids[0]]

    def get_layer_uids_shown_as(self, layer_uid: str) -> list[str]:
        layer_key = str(layer_uid)
        stored_names = self.model.stored_layer_names
        if layer_key not in stored_names:
            return [layer_key]
        layer_name = normalize_layer_name(stored_names[layer_key])
        return [
            layer_key,
            *(
                uid
                for uid, stored_name in stored_names.items()
                if uid != layer_key and normalize_layer_name(stored_name) == layer_name
            ),
        ]

    def get_bid_conditions_on_listed_layers(self) -> dict[str, Condition]:
        listed_layers = self._listed_layers_by_uid()
        conditions = dict(self.model.bid_conditions)
        for uid, condition in conditions.items():
            listed_layer = listed_layers.get(str(condition.layer_uid or ""))
            if listed_layer is not None:
                conditions[uid] = replace(condition, layer_uid=str(listed_layer.uid))
        return conditions

    def set_bid_layer_visibility(self, layers: Iterable[BidLayer]) -> None:
        self._replace_bid_layer_visibility_state(layers)
        self._synchronize_annotation_visibility()

    def add_saved_layer(
        self, bid_ref: BidRef, layer_uid: str, name: str, after_sequence: int
    ) -> None:
        layers = self.model.bid_layers
        if (
            self.model.current_bid_ref != bid_ref
            or self.model.bid_layers_unread
            or any(str(layer.uid) == layer_uid for layer in layers)
        ):
            return
        saved = BidLayer(
            uid=layer_uid,
            bid_uid=bid_ref.bid_uid,
            name=name,
            show=True,
            sequence=after_sequence + 1,
        )
        self.set_bid_layer_visibility(with_saved_layer(layers, saved))

    def get_stored_layer_name(self, layer_uid: str) -> str:
        return self.model.stored_layer_names.get(str(layer_uid), "")

    def get_hidden_layer_uids(self) -> set[str]:
        return {
            layer_uid
            for layer_uid, visible in self.model.bid_layer_visibility.items()
            if not visible
        }

    def are_bid_layers_unread(self) -> bool:
        return self.model.bid_layers_unread

    def get_unread_tables(self) -> frozenset[str]:
        unread = set(self.model.unread_tables)
        if self.model.bid_layers_unread:
            unread.add("BidLayers")
        if self.model.condition_folders_unread:
            unread.add("BidConditionFolders")
        return frozenset(unread)

    def are_bid_areas_unread(self) -> bool:
        return "BidAreas" in self.get_unread_tables()

    def get_bid_layer_snapshot(self) -> list[BidLayer]:
        layers = list(self.model.bid_layers or [])
        if layers:
            return [
                layer
                for layer in merge_layers_for_bid(layers)
                if not is_comments_layer_name(layer.name)
            ]
        current_bid_ref = self.model.current_bid_ref
        bid_uid = current_bid_ref.bid_uid if current_bid_ref else ""
        snapshot = []
        for sequence, (layer_uid, layer_name) in enumerate(
            self.model.bid_layer_names_by_uid.items()
        ):
            if is_comments_layer_name(layer_name):
                continue
            snapshot.append(
                BidLayer(
                    uid=str(layer_uid),
                    bid_uid=bid_uid,
                    name=layer_name or str(layer_uid),
                    show=self.model.bid_layer_visibility.get(str(layer_uid), True),
                    sequence=sequence,
                )
            )
        return snapshot

    def get_layer_uids_in_use(self) -> set[str]:
        used = {
            str(condition.layer_uid): {BULK_WRITE_HELPERS_LABEL_CONDITIONS}
            for condition in self.model.bid_conditions.values()
            if condition.layer_uid
        }
        for annotation in self.model.get_all_annotations():
            if annotation.layer_uid:
                used.setdefault(str(annotation.layer_uid), set()).add(
                    ANNOTATION_KIND_LABELS.get(annotation.annotation_type, "")
                )
        ordered = (
            BULK_WRITE_HELPERS_LABEL_CONDITIONS,
            *ANNOTATION_KIND_LABELS.values(),
        )
        return UsedItems.by_kinds(
            {
                uid: [kind for kind in ordered if kind in kinds]
                for uid, kinds in used.items()
            }
        )

    def get_bid_area_snapshot(
        self, takeoffs: Iterable[Takeoff] | None = None
    ) -> list[BidArea]:
        used_area_uids: set[str] | None = None
        if takeoffs is not None:
            used_area_uids = {
                normalize_area_uid(takeoff.area_uid)
                for takeoff in takeoffs
                if not is_unassigned_area_uid(takeoff.area_uid)
            }
        areas = list(self.model.bid_areas.values())
        if used_area_uids is not None:
            areas = [area for area in areas if str(area.uid) in used_area_uids]
        return sorted(areas, key=lambda area: int(area.sequence or 0))

    def _set_named_layer_visibility(self, layer_uid: str, visible: bool) -> None:
        layer_name = self.model.bid_layer_names_by_uid.get(layer_uid)
        if layer_name:
            self.model.bid_layer_visibility_by_name[layer_name] = visible

    def _bid_layer_set(self) -> LayerSet:
        layers = {}
        for layer_uid, layer_name in self.model.bid_layer_names_by_uid.items():
            normalized_uid = str(layer_uid)
            layers[normalized_uid] = Layer(
                uid=normalized_uid,
                name=layer_name,
                visible=self.model.bid_layer_visibility.get(normalized_uid, True),
            )
        return LayerSet(layers)

    def is_annotation_layer_visible(self) -> bool:
        layer_set = self._bid_layer_set()
        if layer_set.annotation_layer_uid() is not None:
            return layer_set.annotation_layer_visible()
        return self.model.bid_layer_visibility_by_name.get(ANNOTATION_LAYER_NAME, True)

    def get_annotation_layer_uid(self) -> str | None:
        return self._bid_layer_set().annotation_layer_uid()

    def get_bid_annotation_layer_uid(self, bid_ref: BidRef) -> str | None:
        current = self.model.current_bid_ref
        if (
            current is None
            or normalize_path(current.file_path) != normalize_path(bid_ref.file_path)
            or str(current.bid_uid) != str(bid_ref.bid_uid)
        ):
            raise annotation_layer_lookup_requires_the_current()
        owned_layers = merge_layers_for_bid(
            [
                layer
                for layer in self.model.bid_layers
                if str(layer.bid_uid) == str(bid_ref.bid_uid)
            ]
        )
        return next(
            (
                str(layer.uid)
                for layer in owned_layers
                if normalize_layer_name(layer.name) == ANNOTATION_LAYER_NAME
                and layer.uid
            ),
            None,
        )

    def is_image_layer_uid(self, layer_uid: str) -> bool:
        layer_name = self.model.bid_layer_names_by_uid.get(str(layer_uid))
        return normalize_layer_name(layer_name or "") == IMAGE_LAYER_NAME

    def get_image_layer_uid(self) -> str | None:
        return self._bid_layer_set().uid_by_name(IMAGE_LAYER_NAME)

    def update_layer_visibility(self, layer_uid: str, show: bool) -> list[str]:
        changed_pages: list[str] = []
        layer_key = str(layer_uid)
        visible = bool(show)
        shown_uids = {*self.get_layer_uids_shown_as(layer_key)}
        for shown_uid in shown_uids:
            self.model.bid_layer_visibility[shown_uid] = visible
        self._set_named_layer_visibility(layer_key, visible)
        for condition in self.model.bid_conditions.values():
            if str(condition.layer_uid or "") in shown_uids:
                condition.layer_visible = visible
        for layer in self.model.bid_layers or []:
            if str(layer.uid) == layer_key:
                layer.show = visible
        self._synchronize_annotation_visibility(shown_uids)
        if self.is_image_layer_uid(layer_key):
            for page in self.model.get_all_pages():
                page.layer_visible = visible
                changed_pages.append(page.uid)
        return changed_pages

    def _shared_template_layer_uids(self) -> set[str]:
        current_bid_ref = self.model.current_bid_ref
        if current_bid_ref is None:
            return set()
        return {
            shown_uid
            for layer in merge_layers_for_bid(self.model.bid_layers)
            if is_shared_template_layer(layer, current_bid_ref.bid_uid)
            for shown_uid in self.get_layer_uids_shown_as(layer.uid)
        }

    def update_all_layer_visibility(self, show: bool) -> list[str]:
        visible = bool(show)
        shared_layer_uids = self._shared_template_layer_uids()
        for layer_uid in list(self.model.bid_layer_visibility):
            if str(layer_uid) in shared_layer_uids:
                continue
            self.model.bid_layer_visibility[layer_uid] = visible
            self._set_named_layer_visibility(layer_uid, visible)
        own_layer_uids = {
            str(uid) for uid in self.model.bid_layer_visibility
        } - shared_layer_uids
        for condition in self.model.bid_conditions.values():
            if str(condition.layer_uid or "") in own_layer_uids:
                condition.layer_visible = visible
        for layer in self.model.bid_layers or []:
            if str(layer.uid) not in shared_layer_uids:
                layer.show = visible
        self._synchronize_annotation_visibility()
        image_layer_uid = self.get_image_layer_uid()
        if image_layer_uid in shared_layer_uids:
            return []
        page_visible = visible if image_layer_uid is not None else True
        changed_pages: list[str] = []
        for page in self.model.get_all_pages():
            page.layer_visible = page_visible
            changed_pages.append(page.uid)
        return changed_pages

    def get_page_takeoffs(self, page_uid: str) -> list[Takeoff]:
        return self.model.get_page_takeoffs(page_uid)

    def get_takeoff_extras(self, takeoff_uid: str) -> dict[str, object]:
        return self.model.get_takeoff_extras(takeoff_uid)

    def get_page_annotations(self, page_uid: str) -> list[BidAnnotation]:
        return self.model.get_page_annotations(page_uid)

    def get_page_area_selections(self) -> dict[str, str | None]:
        return self.model.page_area_selections

    def set_current_file(self, file_path: str) -> None:
        self.model.set_current_file_path(file_path)

    def get_page_name(self, page_uid: str) -> str:
        return self.model.get_page_name(page_uid)

    def get_all_annotations(self) -> list[BidAnnotation]:
        return self.model.get_all_annotations()

    def add_annotations(self, annotations: list[BidAnnotation]) -> None:
        if annotations:
            self.model.add_annotations(annotations)
            self._synchronize_annotation_visibility(
                {str(annotation.layer_uid or "") for annotation in annotations}
            )

    def remove_annotations_by_keys(
        self, annotation_keys: Iterable[tuple[str, str]]
    ) -> list[str]:
        return self.model.remove_annotations_by_keys(annotation_keys)

    def get_page_uids_for_annotation_keys(
        self, annotation_keys: Iterable[tuple[str, str]]
    ) -> list[str]:
        wanted = {
            (str(uid), str(annotation_type)) for uid, annotation_type in annotation_keys
        }
        if not wanted:
            return []
        page_uids: list[str] = []
        seen = set()
        for annotation in self.model.get_all_annotations():
            key = (str(annotation.uid), str(annotation.annotation_type))
            if (
                key in wanted
                and annotation.page_uid
                and annotation.page_uid not in seen
            ):
                page_uids.append(annotation.page_uid)
                seen.add(annotation.page_uid)
        return page_uids

    def update_annotation_positions(
        self, positions: Iterable[tuple[str, str, list[float]]]
    ) -> list[str]:
        changes = [
            (str(uid), str(annotation_type), list(position))
            for uid, annotation_type, position in positions
        ]
        page_uids = self.get_page_uids_for_annotation_keys(
            (uid, annotation_type) for uid, annotation_type, _pos in changes
        )
        by_key = {
            (uid, annotation_type): position
            for uid, annotation_type, position in changes
        }
        for annotation in self.model.get_all_annotations():
            position = by_key.get((annotation.uid, annotation.annotation_type))
            if position is not None:
                annotation.position = list(position)
        return page_uids

    def update_annotation_text_properties(
        self, updates: Iterable[tuple[str, str, dict[str, object]]]
    ) -> list[str]:
        changes = [
            (str(uid), str(annotation_type), dict(properties))
            for uid, annotation_type, properties in updates
        ]
        page_uids = self.get_page_uids_for_annotation_keys(
            (uid, annotation_type) for uid, annotation_type, _props in changes
        )
        by_key = {
            (uid, annotation_type): properties
            for uid, annotation_type, properties in changes
        }
        for annotation in self.model.get_all_annotations():
            properties = by_key.get((annotation.uid, annotation.annotation_type))
            if properties is None:
                continue
            annotation.properties.update(properties)
            if "FontColor" in properties and (
                annotation.is_text or annotation.is_dimension
            ):
                color = int_color_to_hex(int(properties["FontColor"] or 0))
                if str(annotation.color).lower() != color:
                    annotation.color = color
        return page_uids

    def update_annotation_styles(
        self, updates: Iterable[tuple[str, str, dict[str, object]]]
    ) -> list[str]:
        changes = [
            (str(uid), str(annotation_type), dict(style))
            for uid, annotation_type, style in updates
        ]
        page_uids = self.get_page_uids_for_annotation_keys(
            (uid, annotation_type) for uid, annotation_type, _style in changes
        )
        by_key = {
            (uid, annotation_type): style for uid, annotation_type, style in changes
        }
        for annotation in self.model.get_all_annotations():
            style = by_key.get((annotation.uid, annotation.annotation_type))
            if style is None:
                continue
            if "Color" in style:
                annotation.color = str(style["Color"])
                if annotation.is_text or annotation.is_dimension:
                    annotation.properties["FontColor"] = hex_color_to_int(
                        annotation.color
                    )
            if "Width" in style:
                annotation.width = float(style["Width"] or 0.0)
        return page_uids

    def update_named_view_names(self, updates: Iterable[tuple[str, str]]) -> list[str]:
        changes = [(str(uid), str(name)) for uid, name in updates]
        by_uid = dict(changes)
        page_uids: list[str] = []
        seen_pages = set()
        if not by_uid:
            return page_uids
        for annotation in self.model.get_all_annotations():
            if not annotation.is_namedview:
                continue
            name = by_uid.get(annotation.uid)
            if name is None:
                continue
            annotation.properties["Text"] = name
            if annotation.page_uid and annotation.page_uid not in seen_pages:
                page_uids.append(annotation.page_uid)
                seen_pages.add(annotation.page_uid)
        return page_uids

    def find_hotlinks_targeting(
        self, namedview_uids: Iterable[str]
    ) -> list[BidAnnotation]:
        target_uids = {str(uid) for uid in namedview_uids if uid}
        if not target_uids:
            return []
        return [
            a
            for a in self.model.get_all_annotations()
            if a.is_hotlink and a.hotlink_target_view_uid in target_uids
        ]

    def get_current_bid_ref(self) -> BidRef | None:
        return self.model.current_bid_ref

    def get_current_bid_file_path(self) -> str | None:
        return self.model.current_bid_file_path

    def get_all_selected_takeoffs(self) -> list[Takeoff]:
        return self.model.get_all_selected_takeoffs()

    def is_current_bid_locked(self) -> bool:
        return self.model.current_bid_locked

    def set_current_bid_locked(self, locked: bool) -> None:
        self.model.current_bid_locked = locked

    def get_last_selected_page_uid(self) -> str | None:
        return self.model.last_selected_page_uid

    def get_all_takeoffs(self) -> list[Takeoff]:
        return self.model.get_all_takeoffs()

    def add_takeoffs(
        self,
        takeoffs: list[Takeoff],
        extras: dict[str, dict[str, object]] | None = None,
    ) -> None:
        if not takeoffs:
            return
        for uid, columns in (extras or {}).items():
            self.model.bid_takeoff_extras[str(uid)] = dict(columns)
        self.model.bid_takeoffs.extend(takeoffs)
        for takeoff in takeoffs:
            page = self.model.get_page(takeoff.page_uid)
            if page is not None:
                page.takeoffs.append(takeoff)

    def add_transient_takeoffs(self, takeoffs: list[Takeoff]) -> None:
        for takeoff in takeoffs:
            self._transient_takeoffs[str(takeoff.uid)] = takeoff
        self.add_takeoffs(takeoffs)

    def remove_transient_takeoffs(self, takeoff_uids: Iterable[str]) -> list[str]:
        return self.remove_takeoffs(takeoff_uids)

    def get_page_uids_for_takeoffs(self, takeoff_uids: Iterable[str]) -> list[str]:
        wanted = {str(uid) for uid in takeoff_uids if uid}
        if not wanted:
            return []
        page_uids = []
        seen = set()
        for takeoff in self.model.get_all_takeoffs():
            if takeoff.uid in wanted and takeoff.page_uid not in seen:
                page_uids.append(takeoff.page_uid)
                seen.add(takeoff.page_uid)
        return page_uids

    def get_condition_uids_for_takeoffs(self, takeoff_uids: Iterable[str]) -> list[str]:
        wanted = {str(uid) for uid in takeoff_uids if uid}
        if not wanted:
            return []
        condition_uids = []
        seen = set()
        for takeoff in self.model.get_all_takeoffs():
            if takeoff.uid in wanted and takeoff.condition_uid not in seen:
                condition_uids.append(takeoff.condition_uid)
                seen.add(takeoff.condition_uid)
        return condition_uids

    def update_takeoffs_area(
        self, takeoff_uids: Iterable[str], area_uid: str
    ) -> list[str]:
        wanted = {str(uid) for uid in takeoff_uids if uid}
        page_uids = self.get_page_uids_for_takeoffs(wanted)
        if not wanted:
            return page_uids
        target_area_uid = normalize_area_uid(area_uid)
        for takeoff in self.model.get_all_takeoffs():
            if takeoff.uid in wanted:
                takeoff.area_uid = target_area_uid
        return page_uids

    def update_takeoffs_condition(
        self, takeoff_uids: Iterable[str], condition_uid: str
    ) -> list[str]:
        wanted = {str(uid) for uid in takeoff_uids if uid}
        if not wanted:
            return []
        all_takeoffs = self.model.get_all_takeoffs()
        selected_takeoffs = [
            takeoff for takeoff in all_takeoffs if takeoff.uid in wanted
        ]
        if {takeoff.uid for takeoff in selected_takeoffs} != wanted:
            return []
        if not takeoffs_can_reassign_to_condition(
            selected_takeoffs,
            self.model.bid_conditions,
            str(condition_uid),
        ):
            return []
        page_uids = []
        seen_page_uids = set()
        target_condition_uid = str(condition_uid)
        for takeoff in selected_takeoffs:
            takeoff.condition_uid = target_condition_uid
            if takeoff.page_uid not in seen_page_uids:
                page_uids.append(takeoff.page_uid)
                seen_page_uids.add(takeoff.page_uid)
        return page_uids

    def update_takeoffs_negative(
        self, takeoff_uids: Iterable[str], is_negative: bool
    ) -> list[str]:
        wanted = {str(uid) for uid in takeoff_uids if uid}
        page_uids = self.get_page_uids_for_takeoffs(wanted)
        if not wanted:
            return page_uids
        for takeoff in self.model.get_all_takeoffs():
            if takeoff.uid in wanted:
                takeoff.is_negative = bool(is_negative)
        return page_uids

    def update_takeoff_curve(
        self, takeoff_uid: str, position: list[float], curve: int
    ) -> list[str]:
        page_uids = self.get_page_uids_for_takeoffs([takeoff_uid])
        for takeoff in self.model.get_all_takeoffs():
            if takeoff.uid == str(takeoff_uid):
                takeoff.position = list(position)
                takeoff.curve = int(curve)
                break
        return page_uids

    def update_takeoff_positions(
        self, positions: Iterable[tuple[str, list[float]]]
    ) -> list[str]:
        changes = [(str(uid), list(position)) for uid, position in positions]
        page_uids = self.get_page_uids_for_takeoffs(uid for uid, _ in changes)
        by_uid = dict(changes)
        for takeoff in self.model.get_all_takeoffs():
            position = by_uid.get(takeoff.uid)
            if position is not None:
                takeoff.position = position
        return page_uids

    def update_takeoff_rotations(
        self, rotations: Iterable[tuple[str, float]]
    ) -> list[str]:
        changes = [(str(uid), rotation) for uid, rotation in rotations]
        page_uids = self.get_page_uids_for_takeoffs(uid for uid, _ in changes)
        by_uid = dict(changes)
        for takeoff in self.model.get_all_takeoffs():
            if takeoff.uid in by_uid:
                takeoff.rotation = by_uid[takeoff.uid]
        return page_uids

    def update_takeoff_text_properties(
        self, updates: Iterable[tuple[str, dict[str, object]]]
    ) -> list[str]:
        changes = [(str(uid), dict(properties)) for uid, properties in updates]
        page_uids = self.get_page_uids_for_takeoffs(uid for uid, _ in changes)
        by_uid = dict(changes)
        for takeoff in self.model.get_all_takeoffs():
            properties = by_uid.get(takeoff.uid)
            if properties is not None:
                self._apply_takeoff_text_properties(takeoff, properties)
        return page_uids

    def _apply_takeoff_text_properties(
        self, takeoff: Takeoff, properties: dict[str, object]
    ) -> None:
        if "dimension_font_name" in properties:
            takeoff.dimension_font_name = _converted_or_none(
                str, properties["dimension_font_name"]
            )
        if "dimension_font_color" in properties:
            takeoff.dimension_font_color = _converted_or_none(
                int, properties["dimension_font_color"]
            )
        if "dimension_font_size" in properties:
            takeoff.dimension_font_size = _converted_or_none(
                int, properties["dimension_font_size"]
            )
        if "dimension_font_bold" in properties:
            takeoff.dimension_font_bold = bool(properties["dimension_font_bold"])
        if "dimension_font_italic" in properties:
            takeoff.dimension_font_italic = bool(properties["dimension_font_italic"])
        if "dimension_font_underline" in properties:
            takeoff.dimension_font_underline = bool(
                properties["dimension_font_underline"]
            )
        if "name_font_name" in properties:
            takeoff.name_font_name = _converted_or_none(
                str, properties["name_font_name"]
            )
        if "name_font_color" in properties:
            takeoff.name_font_color = _converted_or_none(
                int, properties["name_font_color"]
            )
        if "name_font_size" in properties:
            takeoff.name_font_size = _converted_or_none(
                int, properties["name_font_size"]
            )
        if "name_font_bold" in properties:
            takeoff.name_font_bold = bool(properties["name_font_bold"])
        if "name_font_italic" in properties:
            takeoff.name_font_italic = bool(properties["name_font_italic"])
        if "name_font_underline" in properties:
            takeoff.name_font_underline = bool(properties["name_font_underline"])

    def remove_takeoffs(self, takeoff_uids: Iterable[str]) -> list[str]:
        wanted = {str(uid) for uid in takeoff_uids if uid}
        if not wanted:
            return []
        for uid in wanted:
            self._transient_takeoffs.pop(uid, None)
        page_uids = self.get_page_uids_for_takeoffs(wanted)
        self.model.bid_takeoffs = [
            takeoff for takeoff in self.model.bid_takeoffs if takeoff.uid not in wanted
        ]
        for takeoff_uid in wanted:
            self.model.bid_takeoff_extras.pop(takeoff_uid, None)
        for page_uid in page_uids:
            page = self.model.get_page(page_uid)
            if page is not None:
                page.takeoffs = [
                    takeoff for takeoff in page.takeoffs if takeoff.uid not in wanted
                ]
        return page_uids

    def get_takeoff(self, uid: str) -> Takeoff | None:
        for t in self.model.get_all_takeoffs():
            if t.uid == uid:
                return t
        return None

    def get_condition(self, uid: str) -> Condition | None:
        return self.model.bid_conditions.get(uid)

    def get_area_uids_with_takeoff(self) -> set:
        bid_conditions = self.model.bid_conditions
        return {
            normalize_area_uid(t.area_uid)
            for t in self.model.get_all_takeoffs()
            if is_takeoff_relevant_for_area_usage(t, bid_conditions)
        }

    def get_assigned_area_uids_with_stored_takeoff(self) -> set:
        return {
            normalize_area_uid(t.area_uid)
            for t in self.model.get_all_takeoffs()
            if not is_unassigned_area_uid(t.area_uid)
        }

    def get_area_uids_with_takeoff_for_page(self, page_uid: str) -> set:
        page = self.model.get_page(page_uid)
        if not page:
            return set()
        bid_conditions = self.model.bid_conditions
        return {
            normalize_area_uid(t.area_uid)
            for t in page.takeoffs
            if is_takeoff_relevant_for_area_usage(t, bid_conditions)
        }

    def get_bid_condition_folders(self) -> dict[str, BidConditionFolder]:
        return self.model.bid_condition_folders

    def are_condition_folders_unread(self) -> bool:
        return self.model.condition_folders_unread

    def get_cdn_types(self) -> dict:
        return self.model.cdn_types

    def find_project_uid_for_bid(self, bid_ref: BidRef) -> str | None:
        hierarchy = self.model.get_hierarchy_data()
        for file_entry in hierarchy.loaded_files:
            if file_entry.file_path != bid_ref.file_path:
                continue
            for project_uid, project_info in file_entry.bid_projects.items():
                if any(b.uid == bid_ref.bid_uid for b in project_info.bids):
                    return project_uid
        return None

    def find_owning_bid_uid_for_page(self, file_path: str, page_uid: str) -> str | None:
        return self.model.get_hierarchy_data().find_bid_uid_for_page(
            page_uid, file_path
        )

    def compute_quantities_for_pages(
        self, page_uids: list[str], only_condition_uids: set | None = None
    ) -> dict[str, tuple[float, float, float]]:
        conditions = self.model.bid_conditions
        all_takeoffs: list[Takeoff] = []
        for uid in page_uids:
            all_takeoffs.extend(self.model.get_page_takeoffs(uid))
        return compute_page_quantities(conditions, all_takeoffs, only_condition_uids)

    def project_has_bids(self, project_uid: str, file_path: str | None = None) -> bool:
        hierarchy = self.model.get_hierarchy_data()
        for file_entry in hierarchy.loaded_files:
            if file_path is not None and file_entry.file_path != file_path:
                continue
            project_info = file_entry.bid_projects.get(project_uid)
            if project_info is not None:
                return len(project_info.bids) > 0
        return False

    def project_exists(self, project_uid: str, file_path: str) -> bool:
        hierarchy = self.model.get_hierarchy_data()
        return any(
            file_entry.file_path == file_path and project_uid in file_entry.bid_projects
            for file_entry in hierarchy.loaded_files
        )

    def find_settled_bid_guid(self, bid_ref: BidRef) -> str | None:
        """The listed GUID, or None while a save of the replaced open bid is refused."""
        if bid_ref == self.model.current_bid_ref and self.is_open_bid_replaced():
            return None
        bid_info = self.model.find_bid_info(bid_ref)
        return None if bid_info is None else bid_info.guid

    def is_open_bid_replaced(self) -> bool:
        return self.model.replaced_bid_name is not None

    def forget_replaced_bid(self) -> None:
        self.model.replaced_bid_name = None

    @contextmanager
    def listed_names_held(self) -> Iterator[None]:
        """Keep the names of the click for a command that can read the list again."""
        if self._held_names is not None:
            yield
            return
        self._held_names = {
            (normalize_path(file_entry.file_path), str(uid), is_project): name
            for file_entry in self.model.get_hierarchy_data().loaded_files
            for uid, is_project, name in _listed_names(file_entry)
        }
        self._held_files = self.model.get_hierarchy_data().loaded_files
        try:
            yield
        finally:
            self._held_names = None
            self._held_files = []

    def hold_own_copy(self, file_path: str, bid_uid: str) -> None:
        """The number of an own copy can still show a deleted bid in the list."""
        if self._held_names is not None:
            self._held_names[normalize_path(file_path), bid_uid, False] = None

    def find_listed_file(self, file_path: str) -> HierarchyFileEntry | None:
        """The file as it was read before the command that runs now."""
        return self._file_entry(
            self._held_files or self.model.get_hierarchy_data().loaded_files, file_path
        )

    @staticmethod
    def _file_entry(
        file_entries: list[HierarchyFileEntry], file_path: str
    ) -> HierarchyFileEntry | None:
        for file_entry in file_entries:
            if normalize_path(file_entry.file_path) == normalize_path(file_path):
                return file_entry
        return None

    def find_listed_name(
        self, file_path: str, uid: str, *, is_project: bool = False
    ) -> str | None:
        open_ref = self.model.current_bid_ref
        if (
            self.model.replaced_bid_name is not None
            and not is_project
            and open_ref is not None
            and open_ref.bid_uid == uid
            and normalize_path(open_ref.file_path) == normalize_path(file_path)
        ):
            return self.model.replaced_bid_name
        held_names = self._held_names or {}
        key = normalize_path(file_path), str(uid), is_project
        if key in held_names:
            return held_names[key]
        file_entry = self._file_entry(
            self.model.get_hierarchy_data().loaded_files, file_path
        )
        if file_entry is None:
            return None
        entry = (
            file_entry.bid_projects.get(uid)
            if is_project
            else self.model.get_hierarchy_data().find_bid_info_for_file(
                uid, file_entry.file_path
            )
        )
        return None if entry is None else entry.name

    def get_project_bid_uids(
        self, file_path: str, project_uids: Iterable[str]
    ) -> list[str]:
        wanted = set(project_uids)
        hierarchy = self.model.get_hierarchy_data()
        for file_entry in hierarchy.loaded_files:
            if file_entry.file_path != file_path:
                continue
            return [
                bid.uid
                for project_uid, project in file_entry.bid_projects.items()
                if project_uid in wanted
                for bid in project.bids
            ]
        return []
