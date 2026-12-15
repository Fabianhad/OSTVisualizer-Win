from collections.abc import Callable
from copy import deepcopy
from typing import Any, TypedDict, Unpack

from ...application.dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ...application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ...application.dtos.paste_ref_remap_dto import PasteRefRemap
from ...domain.entities.identity_refs import BidRef
from ..errors import (
    annotation_restore_returned_annotations_for_requested,
    cannot_recreate_takeoffs_with_cyclic_parent,
    insert_returned_identities_for_requested_s,
)
from ..utils.keyword_options import reject_unknown_options

TakeoffInsertFn = Callable[[BidRef, list[InsertTakeoffSpec]], list[str]]
TakeoffDeleteFn = Callable[[str, list[str]], bool]
AnnotationInsertFn = Callable[
    [BidRef, list[InsertAnnotationSpec], PasteRefRemap | None], list[str]
]
AnnotationDeleteFn = Callable[[str, list[str], list[InsertAnnotationSpec]], bool]
SavedAnnotationInsertFn = Callable[[BidRef, list], list]
SavedAnnotationDeleteFn = Callable[[str, list], bool]
TakeoffSpecsPrepareFn = Callable[[list[InsertTakeoffSpec]], list[InsertTakeoffSpec]]
AnnotationSpecsPrepareFn = Callable[
    [list[InsertAnnotationSpec]], list[InsertAnnotationSpec]
]
SelectionOwnerIsCurrentFn = Callable[[], bool]


def _identity_takeoff_specs(
    specs: list[InsertTakeoffSpec],
) -> list[InsertTakeoffSpec]:
    return specs


def _identity_annotation_specs(
    specs: list[InsertAnnotationSpec],
) -> list[InsertAnnotationSpec]:
    return specs


def _selection_owner_is_current() -> bool:
    return True


def _require_complete_insert(
    inserted_uids: list[str], expected_count: int, item_label: str
) -> list[str]:
    result = list(inserted_uids)
    if len(result) != expected_count:
        raise insert_returned_identities_for_requested_s(
            item_label, len(result), expected_count, item_label.lower()
        )
    return result


def _default_insert_takeoffs(write_svc) -> TakeoffInsertFn:
    def _insert(bid_ref: BidRef, specs: list[InsertTakeoffSpec]) -> list[str]:
        return write_svc.insert_takeoffs(bid_ref.file_path, bid_ref.bid_uid, specs)

    return _insert


def _default_delete_takeoffs(write_svc) -> TakeoffDeleteFn:
    def _delete(db_path: str, uids: list[str]) -> bool:
        return write_svc.delete_takeoffs(db_path, uids)

    return _delete


def _default_insert_annotations(write_svc) -> AnnotationInsertFn:
    def _insert(
        bid_ref: BidRef,
        specs: list[InsertAnnotationSpec],
        ref_remap: PasteRefRemap | None,
    ) -> list[str]:
        return write_svc.insert_annotations(
            bid_ref.file_path,
            bid_ref.bid_uid,
            specs,
            ref_remap=ref_remap,
        )

    return _insert


def _default_delete_annotations(write_svc) -> AnnotationDeleteFn:
    def _delete(
        db_path: str, uids: list[str], specs: list[InsertAnnotationSpec]
    ) -> bool:
        return write_svc.delete_annotations(
            db_path,
            [
                (uid, spec.annotation_type)
                for uid, spec in zip(uids, specs, strict=False)
            ],
        )

    return _delete


class InsertTakeoffsCommand:
    def __init__(
        self,
        uids: list[str],
        bid_ref: BidRef,
        specs: list,
        write_svc,
        plan_view,
        insert_takeoffs_fn: TakeoffInsertFn | None = None,
        delete_takeoffs_fn: TakeoffDeleteFn | None = None,
        prepare_specs_fn: TakeoffSpecsPrepareFn | None = None,
        selection_owner_is_current_fn: SelectionOwnerIsCurrentFn | None = None,
    ) -> None:
        self._current_uids = list(uids)
        self._bid_ref = bid_ref
        self._specs = list(specs)
        self._plan_view = plan_view
        self._insert_takeoffs_fn = insert_takeoffs_fn or _default_insert_takeoffs(
            write_svc
        )
        self._delete_takeoffs_fn = delete_takeoffs_fn or _default_delete_takeoffs(
            write_svc
        )
        self._prepare_specs_fn = prepare_specs_fn or _identity_takeoff_specs
        self._selection_owner_is_current = (
            selection_owner_is_current_fn or _selection_owner_is_current
        )

    def undo(self) -> bool:
        success = self._delete_takeoffs_fn(
            self._bid_ref.file_path, list(self._current_uids)
        )
        if success and self._selection_owner_is_current():
            self._plan_view.clear_selection()
        return success

    def redo(self) -> bool:
        prepared_specs = self._prepare_specs_fn(self._specs)
        new_uids = _require_complete_insert(
            self._insert_takeoffs_fn(self._bid_ref, prepared_specs),
            len(self._specs),
            "Takeoff",
        )
        for i, uid in enumerate(new_uids):
            self._current_uids[i] = uid
        if new_uids and self._selection_owner_is_current():
            self._plan_view.set_selected_uids(set(new_uids))
        return True


class InsertAnnotationsCommand:
    def __init__(
        self,
        uids: list[str],
        bid_ref: BidRef,
        specs: list,
        write_svc,
        plan_view,
        insert_annotations_fn: AnnotationInsertFn | None = None,
        delete_annotations_fn: AnnotationDeleteFn | None = None,
        prepare_specs_fn: AnnotationSpecsPrepareFn | None = None,
        selection_owner_is_current_fn: SelectionOwnerIsCurrentFn | None = None,
        *,
        history,
    ) -> None:
        self._history = history
        self._current_uids = list(uids)
        self._bid_ref = bid_ref
        self._specs = list(specs)
        self._plan_view = plan_view
        self._insert_annotations_fn = (
            insert_annotations_fn or _default_insert_annotations(write_svc)
        )
        self._delete_annotations_fn = (
            delete_annotations_fn or _default_delete_annotations(write_svc)
        )
        self._prepare_specs_fn = prepare_specs_fn or _identity_annotation_specs
        self._selection_owner_is_current = (
            selection_owner_is_current_fn or _selection_owner_is_current
        )

    def undo(self) -> bool:
        success = self._delete_annotations_fn(
            self._bid_ref.file_path,
            [uid for uid, _kind in self._history.target_keys()],
            self._specs,
        )
        if success:
            self._history.suspend()
        if success and self._selection_owner_is_current():
            self._plan_view.clear_selection()
        return success

    def redo(self) -> bool:
        prepared_specs = self._history.specs(self._prepare_specs_fn(self._specs))
        new_uids = _require_complete_insert(
            self._insert_annotations_fn(self._bid_ref, prepared_specs, None),
            len(self._specs),
            "Annotation",
        )
        self._history.rebind(new_uids)
        self._current_uids = list(new_uids)
        if self._current_uids and self._selection_owner_is_current():
            uid_type_set = {
                (uid, self._specs[i].annotation_type)
                for i, uid in enumerate(self._current_uids)
            }
            keys = self._plan_view.find_annotation_keys_by_uid_type(uid_type_set)
            self._plan_view.set_selected_uids(keys)
        return True


def _takeoff_to_spec(
    t,
    source_bid_uid: str | None = None,
    extras: dict[str, Any] | None = None,
) -> InsertTakeoffSpec:
    return InsertTakeoffSpec(
        condition_uid=t.condition_uid,
        page_uid=t.page_uid,
        area_uid=t.area_uid,
        position=list(t.position),
        parent_uid=t.parent_uid,
        curve=t.curve,
        rotation=t.rotation,
        is_negative=t.is_negative,
        raw_extras=dict(extras) if extras else {},
        source_bid_uid=source_bid_uid,
    )


def _insert_takeoffs_with_source_parent_remap(
    insert_takeoffs_fn: TakeoffInsertFn,
    bid_ref: BidRef,
    takeoffs: list,
    source_uids: list[str],
    source_parent_uids: list[str],
    source_bid_uid: str | None,
    takeoff_extras: dict[str, dict[str, Any]],
    prepare_specs_fn: TakeoffSpecsPrepareFn | None = None,
) -> list[str | None]:
    new_uids: list[str | None] = [None] * len(takeoffs)
    source_to_new: dict[str, str] = {}
    source_uid_set = {str(uid) for uid in source_uids}
    pending = set(range(len(takeoffs)))
    while pending:
        ready = [
            i
            for i in pending
            if str(source_parent_uids[i]) not in source_uid_set
            or str(source_parent_uids[i]) in source_to_new
        ]
        if not ready:
            raise cannot_recreate_takeoffs_with_cyclic_parent()
        specs = []
        for i in ready:
            source_uid = str(source_uids[i])
            source_parent_uid = str(source_parent_uids[i])
            spec = _takeoff_to_spec(
                takeoffs[i],
                source_bid_uid,
                takeoff_extras.get(source_uid),
            )
            if source_parent_uid in source_to_new:
                spec.parent_uid = source_to_new[source_parent_uid]
            specs.append(spec)
        prepared_specs = (prepare_specs_fn or _identity_takeoff_specs)(specs)
        inserted_uids = _require_complete_insert(
            insert_takeoffs_fn(bid_ref, prepared_specs),
            len(ready),
            "Takeoff",
        )
        for i, uid in zip(ready, inserted_uids, strict=False):
            source_uid = str(source_uids[i])
            source_parent_uid = str(source_parent_uids[i])
            new_uids[i] = uid
            source_to_new[source_uid] = uid
            takeoffs[i].uid = uid
            if source_parent_uid in source_to_new:
                takeoffs[i].parent_uid = source_to_new[source_parent_uid]
        for i in ready:
            pending.discard(i)
    return new_uids


class PasteTakeoffsCommandOptions(TypedDict, total=False):
    source_bid_uid: str | None
    takeoff_extras: dict[str, dict[str, Any]] | None
    insert_takeoffs_fn: TakeoffInsertFn | None
    delete_takeoffs_fn: TakeoffDeleteFn | None
    prepare_specs_fn: TakeoffSpecsPrepareFn | None
    selection_owner_is_current_fn: SelectionOwnerIsCurrentFn | None


class PasteTakeoffsCommand:
    def __init__(
        self,
        pasted_takeoffs: list,
        bid_ref: BidRef,
        write_svc,
        plan_view,
        source_uids: list[str],
        source_parent_uids: list[str],
        **options: Unpack[PasteTakeoffsCommandOptions],
    ) -> None:
        reject_unknown_options(
            "PasteTakeoffsCommand.__init__", options, PasteTakeoffsCommandOptions
        )
        takeoff_extras = options.get("takeoff_extras")
        insert_takeoffs_fn = options.get("insert_takeoffs_fn")
        delete_takeoffs_fn = options.get("delete_takeoffs_fn")
        self._pasted_takeoffs = deepcopy(pasted_takeoffs)
        self._bid_ref = bid_ref
        self._plan_view = plan_view
        self._source_bid_uid = options.get("source_bid_uid") or bid_ref.bid_uid
        self._current_uids: list[str] = [t.uid for t in self._pasted_takeoffs]
        self._source_uids: list[str] = [str(uid) for uid in source_uids]
        self._source_parent_uids: list[str] = [str(uid) for uid in source_parent_uids]
        self._takeoff_extras: dict[str, dict[str, Any]] = {
            str(uid): dict(extras) for uid, extras in (takeoff_extras or {}).items()
        }
        self._insert_takeoffs_fn = insert_takeoffs_fn or _default_insert_takeoffs(
            write_svc
        )
        self._delete_takeoffs_fn = delete_takeoffs_fn or _default_delete_takeoffs(
            write_svc
        )
        self._prepare_specs_fn = (
            options.get("prepare_specs_fn") or _identity_takeoff_specs
        )
        self._selection_owner_is_current = (
            options.get("selection_owner_is_current_fn") or _selection_owner_is_current
        )

    def get_uid_remap(self) -> dict[str, str]:
        return {
            str(orig): str(current)
            for orig, current in zip(
                self._source_uids, self._current_uids, strict=False
            )
        }

    def undo(self) -> bool:
        success = self._delete_takeoffs_fn(
            self._bid_ref.file_path, list(self._current_uids)
        )
        if success and self._selection_owner_is_current():
            self._plan_view.clear_selection()
        return success

    def redo(self) -> bool:
        new_uids_by_index = _insert_takeoffs_with_source_parent_remap(
            self._insert_takeoffs_fn,
            self._bid_ref,
            self._pasted_takeoffs,
            self._source_uids,
            self._source_parent_uids,
            self._source_bid_uid,
            self._takeoff_extras,
            self._prepare_specs_fn,
        )
        self._current_uids = [uid for uid in new_uids_by_index if uid is not None]
        new_uids = list(self._current_uids)
        if new_uids and self._selection_owner_is_current():
            self._plan_view.set_selected_uids(set(new_uids))
        return True


class DeleteAnnotationsCommand:
    def __init__(
        self,
        saved_annotations: list,
        bid_ref: BidRef,
        plan_view,
        insert_saved_annotations_fn: SavedAnnotationInsertFn,
        delete_saved_annotations_fn: SavedAnnotationDeleteFn,
        selection_owner_is_current_fn: SelectionOwnerIsCurrentFn | None = None,
        *,
        history,
    ) -> None:
        self._history = history
        self._saved = deepcopy(saved_annotations)
        self._bid_ref = bid_ref
        self._plan_view = plan_view
        self._insert_saved_annotations_fn = insert_saved_annotations_fn
        self._delete_saved_annotations_fn = delete_saved_annotations_fn
        self._selection_owner_is_current = (
            selection_owner_is_current_fn or _selection_owner_is_current
        )

    def undo(self) -> bool:
        restored = list(
            self._insert_saved_annotations_fn(
                self._bid_ref,
                self._history.saved_annotations(self._saved, restoring=True),
            )
        )
        if not restored:
            return False
        if len(restored) != len(self._saved):
            raise annotation_restore_returned_annotations_for_requested(
                len(restored), len(self._saved)
            )
        self._history.rebind([item.uid for item in restored])
        if self._selection_owner_is_current():
            uid_type_set = {
                (annotation.uid, annotation.annotation_type) for annotation in restored
            }
            keys = self._plan_view.find_annotation_keys_by_uid_type(uid_type_set)
            self._plan_view.set_selected_uids(keys)
        return True

    def redo(self) -> bool:
        success = self._delete_saved_annotations_fn(
            self._bid_ref.file_path, self._history.saved_annotations(self._saved)
        )
        if success:
            self._history.suspend()
        if success and self._selection_owner_is_current():
            self._plan_view.clear_selection()
        return success


class PasteAnnotationsCommandOptions(TypedDict, total=False):
    sibling_takeoff_cmd: PasteTakeoffsCommand | None
    insert_annotations_fn: AnnotationInsertFn | None
    delete_annotations_fn: AnnotationDeleteFn | None
    prepare_specs_fn: AnnotationSpecsPrepareFn | None
    selection_owner_is_current_fn: SelectionOwnerIsCurrentFn | None


class PasteAnnotationsCommand:
    def __init__(
        self,
        specs: list,
        new_uids: list[str],
        bid_ref: BidRef,
        write_svc,
        plan_view,
        *,
        history,
        **options: Unpack[PasteAnnotationsCommandOptions],
    ) -> None:
        reject_unknown_options(
            "PasteAnnotationsCommand.__init__", options, PasteAnnotationsCommandOptions
        )
        self._history = history
        self._specs = list(specs)
        self._current_uids = list(new_uids)
        self._bid_ref = bid_ref
        self._plan_view = plan_view
        self._sibling_takeoff_cmd = options.get("sibling_takeoff_cmd")
        self._insert_annotations_fn = options.get(
            "insert_annotations_fn"
        ) or _default_insert_annotations(write_svc)
        self._delete_annotations_fn = options.get(
            "delete_annotations_fn"
        ) or _default_delete_annotations(write_svc)
        self._prepare_specs_fn = (
            options.get("prepare_specs_fn") or _identity_annotation_specs
        )
        self._selection_owner_is_current = (
            options.get("selection_owner_is_current_fn") or _selection_owner_is_current
        )

    def undo(self) -> bool:
        success = self._delete_annotations_fn(
            self._bid_ref.file_path,
            [uid for uid, _kind in self._history.target_keys()],
            self._specs,
        )
        if success:
            self._history.suspend()
        if success and self._selection_owner_is_current():
            self._plan_view.clear_selection()
        return success

    def redo(self) -> bool:
        ref_remap = PasteRefRemap()
        if self._sibling_takeoff_cmd is not None:
            ref_remap.takeoff_uids.update(self._sibling_takeoff_cmd.get_uid_remap())
        prepared_specs = self._history.specs(self._prepare_specs_fn(self._specs))
        new_uids = _require_complete_insert(
            self._insert_annotations_fn(self._bid_ref, prepared_specs, ref_remap),
            len(self._specs),
            "Annotation",
        )
        self._history.rebind(new_uids)
        self._current_uids = list(new_uids)
        if self._current_uids and self._selection_owner_is_current():
            uid_type_set = {
                (uid, self._specs[i].annotation_type)
                for i, uid in enumerate(self._current_uids)
            }
            keys = self._plan_view.find_annotation_keys_by_uid_type(uid_type_set)
            self._plan_view.set_selected_uids(keys)
        return True
