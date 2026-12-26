from collections.abc import Callable
from copy import deepcopy
from typing import TypedDict, Unpack

from ...application.dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ...application.dtos.paste_ref_remap_dto import PasteRefRemap
from ...domain.entities.identity_refs import BidRef
from ..errors import (
    annotation_restore_returned_annotations_for_requested,
    insert_returned_identities_for_requested_s,
)
from ..utils.keyword_options import reject_unknown_options

AnnotationInsertFn = Callable[
    [BidRef, list[InsertAnnotationSpec], PasteRefRemap | None], list[str]
]
AnnotationDeleteFn = Callable[[str, list[str], list[InsertAnnotationSpec]], bool]
SavedAnnotationInsertFn = Callable[[BidRef, list], list]
SavedAnnotationDeleteFn = Callable[[str, list], bool]
AnnotationSpecsPrepareFn = Callable[
    [list[InsertAnnotationSpec]], list[InsertAnnotationSpec]
]
SelectionOwnerIsCurrentFn = Callable[[], bool]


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
        prepared_specs = self._history.specs(self._prepare_specs_fn(self._specs))
        new_uids = _require_complete_insert(
            self._insert_annotations_fn(self._bid_ref, prepared_specs, PasteRefRemap()),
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
