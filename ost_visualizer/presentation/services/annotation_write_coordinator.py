from collections.abc import Callable
from dataclasses import replace

from ...application.dtos.annotation_creation_factory import AnnotationCreationFactory
from ...application.dtos.collaboration_dtos import (
    AuthoritativeMutationResult,
    MutationExecutionResult,
    MutationOutcomeStatus,
    PlanItemsPastePayload,
)
from ...application.dtos.collaboration_resource_catalog import (
    annotation_resource_id,
    parse_annotation_resource_id,
)
from ...application.dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ...application.dtos.paste_ref_remap_dto import (
    TAKEOFF_LINK_PROPERTIES,
    PasteRefRemap,
)
from ...application.events.app_events import AppEvents
from ...domain.entities.annotation import (
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_NAMED_VIEW,
    BidAnnotation,
)
from ...domain.entities.identity_refs import BidRef
from ...domain.entities.layer import ANNOTATION_LAYER_NAME
from ...domain.entities.named_view import normalize_named_view_position
from ..errors import (
    annotation_insert_returned_identities_for_requested,
    annotation_restore_did_not_return,
    copied_annotation_sources_and_specs,
)
from ..texts import (
    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ANNOTATIONS_WERE_PUT_ON_THE_LAYER,
    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ANNOTATIONS_WERE_RESTORED_WITHOUT_A_LAYER,
    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_ANNOTATION_WAS_PUT_ON_THE_LAYER,
    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_ANNOTATION_WAS_RESTORED_WITHOUT_A_LAYER,
    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_PERCENT_ENTRY_WAS_NOT_RESTORED,
    ANNOTATION_WRITE_COORDINATOR_MESSAGE_PERCENT_ENTRIES_WERE_NOT_RESTORED,
)
from ..utils.plan_edit_saves import PlanItem, no_plan_items, plan_items
from .annotation_history import (
    AnnotationHistoryBinding,
    capture_annotation_page_scales,
    capture_annotation_targets,
    capture_hotlink_view_dependencies,
)
from .undo_redo_service import AnnotationHistoryTarget


class AnnotationWriteCoordinator:
    def __init__(self, annotation_write_service, project_data_service, event_bus):
        self._write_svc = annotation_write_service
        self._data_svc = project_data_service
        self._event_bus = event_bus

    def capture_page_scales(self, page_uids):
        return capture_annotation_page_scales(self._data_svc, page_uids)

    def plan_items(self, bid_ref, plan_view, keys) -> dict[tuple, PlanItem]:
        if self._data_svc.get_current_bid_ref() != bid_ref:
            return no_plan_items(keys)
        return plan_items(self._data_svc, plan_view, keys)

    def capture_history(
        self, bid_ref, updates, undo, *, captured_scales=None, specs=()
    ):
        return AnnotationHistoryBinding(
            self._data_svc,
            undo,
            bid_ref,
            capture_annotation_targets(self._data_svc, bid_ref, updates),
            captured_scales=captured_scales,
            view_dependencies=capture_hotlink_view_dependencies(
                self._data_svc, bid_ref, specs
            ),
        )

    def history_from_specs(
        self, bid_ref, specs, uids, undo, *, captured_scales=None, source_uids=()
    ):
        return AnnotationHistoryBinding(
            self._data_svc,
            undo,
            bid_ref,
            {
                (str(uid), spec.annotation_type): AnnotationHistoryTarget(
                    bid_ref, str(spec.page_uid), spec.annotation_type, str(uid)
                )
                for uid, spec in zip(uids, specs, strict=False)
            },
            captured_scales=captured_scales,
            view_dependencies=capture_hotlink_view_dependencies(
                self._data_svc,
                bid_ref,
                specs,
                self._named_view_uids_from_sources(source_uids),
            ),
        )

    @staticmethod
    def _named_view_uids_from_sources(source_uids):
        parsed = [parse_annotation_resource_id(source) for source in source_uids]
        return {uid for kind, uid in parsed if kind == ANNOTATION_TYPE_NAMED_VIEW}

    def history_from_saved(self, bid_ref, annotations, undo, *, captured_scales=None):
        return AnnotationHistoryBinding(
            self._data_svc,
            undo,
            bid_ref,
            {
                (str(item.uid), item.annotation_type): AnnotationHistoryTarget(
                    bid_ref, str(item.page_uid), item.annotation_type, str(item.uid)
                )
                for item in annotations
            },
            captured_scales=captured_scales,
            view_dependencies=capture_hotlink_view_dependencies(
                self._data_svc,
                bid_ref,
                annotations,
                {str(item.uid) for item in annotations if item.is_namedview},
            ),
        )

    def save_positions(self, db_path: str, positions: list[tuple]) -> bool:
        if not positions:
            return True
        if not self._write_svc.save_annotation_positions(
            db_path, positions, publish_database_refreshed_after_write=False
        ):
            return False
        page_uids = self._data_svc.update_annotation_positions(positions)
        self.publish_annotations_changed_for_pages(
            page_uids,
            self._annotation_uids_from_changes(positions),
            self._annotation_types_from_changes(positions),
        )
        return True

    def save_text_properties(self, db_path: str, updates: list[tuple]) -> bool:
        if not updates:
            return True
        if not self._write_svc.save_annotation_text_properties(
            db_path, updates, publish_database_refreshed_after_write=False
        ):
            return False
        page_uids = self._data_svc.update_annotation_text_properties(updates)
        self._update_named_view_names(updates)
        self.publish_annotations_changed_for_pages(
            page_uids,
            self._annotation_uids_from_changes(updates),
            self._annotation_types_from_changes(updates),
        )
        return True

    def save_styles(self, db_path: str, updates: list[tuple]) -> bool:
        if not updates:
            return True
        if not self._write_svc.save_annotation_styles(
            db_path, updates, publish_database_refreshed_after_write=False
        ):
            return False
        page_uids = self._data_svc.update_annotation_styles(updates)
        self.publish_annotations_changed_for_pages(
            page_uids,
            self._annotation_uids_from_changes(updates),
            self._annotation_types_from_changes(updates),
        )
        return True

    def insert_annotations(
        self,
        bid_ref: BidRef,
        specs: list[InsertAnnotationSpec],
        ref_remap: PasteRefRemap | None = None,
    ) -> list[str]:
        self.apply_default_annotation_layer(bid_ref, specs)
        new_uids = self._write_svc.insert_annotations(
            bid_ref.file_path,
            bid_ref.bid_uid,
            specs,
            ref_remap=ref_remap,
            publish_database_refreshed_after_write=False,
        )
        if not new_uids:
            return []
        new_uids = self._require_complete_identity_batch(new_uids, len(specs))
        inserted_specs = specs[: len(new_uids)]
        self._add_inserted_annotations_to_model(
            new_uids, inserted_specs, ref_remap=ref_remap
        )
        page_uids = self._annotation_page_uids_for_specs(inserted_specs)
        self.publish_annotations_changed_for_pages(
            page_uids, list(new_uids), self._annotation_types_from_specs(inserted_specs)
        )
        return list(new_uids)

    def delete_annotations(
        self, db_path: str, uids: list[str], specs: list[InsertAnnotationSpec]
    ) -> bool:
        if not uids:
            return True
        annotation_keys = [
            (uid, specs[i].annotation_type) for i, uid in enumerate(uids)
        ]
        if not self._write_svc.delete_annotations(
            db_path, annotation_keys, publish_database_refreshed_after_write=False
        ):
            return False
        page_uids = self._data_svc.remove_annotations_by_keys(annotation_keys)
        self.publish_annotations_changed_for_pages(
            page_uids, list(uids), self._annotation_types_from_specs(specs)
        )
        return True

    def delete_saved_annotations(
        self, db_path: str, saved_annotations: list[BidAnnotation]
    ) -> bool:
        if not saved_annotations:
            return True
        annotation_keys = [
            (annotation.uid, annotation.annotation_type)
            for annotation in saved_annotations
        ]
        if not self._write_svc.delete_annotations(
            db_path, annotation_keys, publish_database_refreshed_after_write=False
        ):
            return False
        annotation_uids = [annotation.uid for annotation in saved_annotations]
        annotation_types = [
            annotation.annotation_type for annotation in saved_annotations
        ]
        page_uids = self._data_svc.remove_annotations_by_keys(annotation_keys)
        self.publish_annotations_changed_for_pages(
            page_uids, annotation_uids, annotation_types
        )
        return True

    def insert_saved_annotations(
        self,
        bid_ref: BidRef,
        saved_annotations: list[BidAnnotation],
        *,
        execute_paste: Callable[..., MutationExecutionResult],
    ) -> list[BidAnnotation]:
        if not saved_annotations:
            return []
        specs = self.annotation_specs_from_saved(saved_annotations)
        payload = PlanItemsPastePayload(
            source_bid_uid=bid_ref.bid_uid,
            destination_bid_uid=bid_ref.bid_uid,
            annotation_source_uids=tuple(
                annotation_resource_id(item.annotation_type, item.uid)
                for item in saved_annotations
            ),
            annotation_specs=tuple(specs),
        )
        result = execute_paste(
            bid_ref.file_path, payload, publish_database_refreshed_after_write=False
        )
        if result.outcome_status != MutationOutcomeStatus.COMMITTED:
            return []
        if result.authoritative_result is None:
            raise annotation_restore_did_not_return()
        maps = dict(result.authoritative_result.created_uid_maps)
        restored = dict(maps["annotations"])
        uids = [restored[source] for source in payload.annotation_source_uids]
        remap = PasteRefRemap(
            takeoff_uids=self._kept_takeoff_links(saved_annotations),
            namedview_uids={
                item.uid: uid
                for item, uid in zip(saved_annotations, uids, strict=False)
                if item.is_namedview
            },
        )
        specs = self.annotation_specs_with_stored_layers(
            payload, result.authoritative_result
        )
        self.project_inserted_annotations(uids, specs, ref_remap=remap)
        self.tell_restore_changes(result.authoritative_result)
        return [
            self.annotation_with_uid(
                replace(item, **self._shown_layer(spec)), uid, ref_remap=remap
            )
            for item, spec, uid in zip(saved_annotations, specs, uids, strict=False)
        ]

    @staticmethod
    def annotation_specs_with_stored_layers(
        payload: PlanItemsPastePayload, result: AuthoritativeMutationResult
    ) -> list[InsertAnnotationSpec]:
        layers = dict(result.replaced_annotation_layers)
        return [
            replace(spec, layer_uid=layers.get(source_uid, spec.layer_uid))
            for source_uid, spec in zip(
                payload.annotation_source_uids, payload.annotation_specs, strict=True
            )
        ]

    def _shown_layer(self, spec: InsertAnnotationSpec) -> dict[str, object]:
        if spec.is_restored and not spec.layer_uid:
            return {
                "layer_uid": self._data_svc.get_annotation_layer_uid() or "",
                "stored_without_layer": True,
            }
        return {"layer_uid": str(spec.layer_uid or ""), "stored_without_layer": False}

    def tell_restore_changes(self, result: AuthoritativeMutationResult) -> None:
        messages = []
        if result.percents_left_out:
            messages.append(
                ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_PERCENT_ENTRY_WAS_NOT_RESTORED
                if result.percents_left_out == 1
                else ANNOTATION_WRITE_COORDINATOR_MESSAGE_PERCENT_ENTRIES_WERE_NOT_RESTORED.format(
                    entry_count=result.percents_left_out
                )
            )
        layer_uids = [uid for _source, uid in result.replaced_annotation_layers]
        if layer_uids:
            one, several = (
                (
                    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_ANNOTATION_WAS_PUT_ON_THE_LAYER,
                    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ANNOTATIONS_WERE_PUT_ON_THE_LAYER,
                )
                if layer_uids[0]
                else (
                    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ONE_ANNOTATION_WAS_RESTORED_WITHOUT_A_LAYER,
                    ANNOTATION_WRITE_COORDINATOR_MESSAGE_ANNOTATIONS_WERE_RESTORED_WITHOUT_A_LAYER,
                )
            )
            text = one if len(layer_uids) == 1 else several
            messages.append(
                text.format(
                    annotation_count=len(layer_uids),
                    layer_name=ANNOTATION_LAYER_NAME.capitalize(),
                )
            )
        if messages:
            self._event_bus.publish(AppEvents.STATUS_NOTICE, message=" ".join(messages))

    @staticmethod
    def _require_complete_identity_batch(
        inserted_uids: list[str], expected_count: int
    ) -> list[str]:
        result = list(inserted_uids)
        if not result:
            return []
        if len(result) != expected_count:
            raise annotation_insert_returned_identities_for_requested(
                len(result), expected_count
            )
        return result

    def filter_copyable_annotations(
        self,
        source_annotations: list[BidAnnotation],
        specs: list[InsertAnnotationSpec],
    ) -> tuple[list[BidAnnotation], list[InsertAnnotationSpec]]:
        if len(source_annotations) != len(specs):
            raise copied_annotation_sources_and_specs()
        source_named_view_uids = {
            str(annotation.uid)
            for annotation in source_annotations
            if annotation.is_namedview
        }
        external_targets = {
            str(annotation.properties.get("BidPageViewUID") or "")
            for annotation in source_annotations
            if annotation.annotation_type == ANNOTATION_TYPE_HOTLINK
            and str(annotation.properties.get("BidPageViewUID") or "")
            not in source_named_view_uids
        }
        existing_named_view_uids = {
            str(annotation.uid)
            for annotation in self._data_svc.get_all_annotations()
            if annotation.is_namedview and str(annotation.uid) in external_targets
        }
        pairs = [
            (annotation, spec)
            for annotation, spec in zip(source_annotations, specs, strict=False)
            if annotation.annotation_type != ANNOTATION_TYPE_HOTLINK
            or annotation.hotlink_target_view_uid is None
            or (
                str(annotation.properties.get("BidPageViewUID") or "")
                in source_named_view_uids.union(existing_named_view_uids)
            )
        ]
        return (
            [annotation for annotation, _spec in pairs],
            [spec for _annotation, spec in pairs],
        )

    def _update_named_view_names(self, updates: list) -> None:
        renames = [
            (str(uid), str(properties["Text"] or ""))
            for uid, ann_type, properties in updates
            if ann_type == ANNOTATION_TYPE_NAMED_VIEW and "Text" in properties
        ]
        if not renames:
            return
        self._data_svc.update_named_view_names(renames)

    def apply_default_annotation_layer(
        self, bid_ref: BidRef, specs: list[InsertAnnotationSpec]
    ) -> None:
        if not any(not spec.layer_uid for spec in specs):
            return
        factory = AnnotationCreationFactory(
            self._data_svc.get_bid_annotation_layer_uid(bid_ref)
        )
        factory.assign_default_layer_to_specs(specs)

    def project_inserted_annotations(
        self,
        new_uids: list[str],
        specs: list[InsertAnnotationSpec],
        *,
        ref_remap: PasteRefRemap | None = None,
    ) -> None:
        if not new_uids:
            return
        complete_uids = self._require_complete_identity_batch(new_uids, len(specs))
        self._add_inserted_annotations_to_model(
            complete_uids,
            specs,
            ref_remap=ref_remap,
        )
        self.publish_annotations_changed_for_pages(
            self._annotation_page_uids_for_specs(specs),
            complete_uids,
            self._annotation_types_from_specs(specs),
        )

    def project_deleted_annotations(
        self,
        annotation_keys: list[tuple[str, str]],
        *,
        page_uids: list[str] | None = None,
    ) -> None:
        if not annotation_keys:
            return
        affected_pages = self._data_svc.remove_annotations_by_keys(annotation_keys)
        if page_uids:
            affected_pages = self._unique_ordered((*affected_pages, *page_uids))
        self.publish_annotations_changed_for_pages(
            affected_pages,
            [uid for uid, _annotation_type in annotation_keys],
            [annotation_type for _uid, annotation_type in annotation_keys],
        )

    def _add_inserted_annotations_to_model(
        self,
        new_uids: list[str],
        specs: list[InsertAnnotationSpec],
        ref_remap: PasteRefRemap | None = None,
    ) -> None:
        annotations = []
        for uid, spec in zip(new_uids, specs, strict=False):
            position = (
                normalize_named_view_position(spec.position)
                if spec.annotation_type == ANNOTATION_TYPE_NAMED_VIEW
                else list(spec.position)
            )
            annotations.append(
                BidAnnotation(
                    uid=str(uid),
                    annotation_type=str(spec.annotation_type),
                    page_uid=str(spec.page_uid),
                    position=position,
                    color=str(spec.color),
                    width=float(spec.width or 0.0),
                    properties=(
                        self._remap_for(spec, ref_remap).remap_annotation_properties(
                            spec.properties
                        )
                        if ref_remap is not None
                        else dict(spec.properties)
                    ),
                    visible=True,
                    **self._shown_layer(spec),
                )
            )
        self._data_svc.add_annotations(annotations)

    def _kept_takeoff_links(self, items) -> dict[str, str]:
        linked = {
            str(item.properties[name])
            for item in items
            for name in TAKEOFF_LINK_PROPERTIES
            if item.properties.get(name) not in (None, "", "0", 0)
        }
        return {
            uid: uid for uid in linked if self._data_svc.get_takeoff(uid) is not None
        }

    def _remap_for(
        self, spec: InsertAnnotationSpec, ref_remap: PasteRefRemap
    ) -> PasteRefRemap:
        if not spec.is_restored:
            return ref_remap
        return PasteRefRemap(
            takeoff_uids={
                **self._kept_takeoff_links((spec,)),
                **ref_remap.takeoff_uids,
            },
            namedview_uids=ref_remap.namedview_uids,
        )

    @staticmethod
    def annotation_specs_from_saved(
        annotations: list[BidAnnotation],
    ) -> list[InsertAnnotationSpec]:
        return [
            InsertAnnotationSpec(
                page_uid=annotation.page_uid,
                annotation_type=annotation.annotation_type,
                position=list(annotation.position),
                color=annotation.color,
                width=annotation.width,
                properties=dict(annotation.properties),
                layer_uid=(
                    "" if annotation.stored_without_layer else annotation.layer_uid
                ),
                is_restored=True,
            )
            for annotation in annotations
        ]

    @staticmethod
    def annotation_with_uid(
        annotation: BidAnnotation,
        uid: str,
        ref_remap: PasteRefRemap,
    ) -> BidAnnotation:
        return BidAnnotation(
            uid=str(uid),
            annotation_type=annotation.annotation_type,
            page_uid=annotation.page_uid,
            layer_uid=annotation.layer_uid,
            position=list(annotation.position),
            color=annotation.color,
            width=annotation.width,
            properties=ref_remap.remap_annotation_properties(annotation.properties),
            visible=annotation.visible,
            stored_without_layer=annotation.stored_without_layer,
        )

    @staticmethod
    def _annotation_page_uids_for_specs(
        specs: list[InsertAnnotationSpec],
    ) -> list[str]:
        return AnnotationWriteCoordinator._unique_ordered(
            str(spec.page_uid) for spec in specs
        )

    @staticmethod
    def _annotation_uids_from_changes(changes: list[tuple]) -> list[str]:
        return [str(uid) for uid, _annotation_type, _payload in changes]

    @staticmethod
    def _annotation_types_from_changes(changes: list[tuple]) -> list[str]:
        return [str(annotation_type) for _uid, annotation_type, _payload in changes]

    @staticmethod
    def _annotation_types_from_specs(
        specs: list[InsertAnnotationSpec],
    ) -> list[str]:
        return [str(spec.annotation_type) for spec in specs]

    @staticmethod
    def _unique_ordered(values) -> list[str]:
        result: list[str] = []
        seen = set()
        for value in values:
            if value and value not in seen:
                result.append(value)
                seen.add(value)
        return result

    def publish_annotations_changed_for_pages(
        self,
        page_uids: list[str],
        annotation_uids: list[str],
        annotation_types: list[str],
    ) -> None:
        event_types = [str(annotation_type) for annotation_type in annotation_types]
        affected_page_uids = self._unique_ordered(page_uids)
        if not affected_page_uids:
            return
        payload = {
            "page_uid": affected_page_uids[0] if len(affected_page_uids) == 1 else "",
            "annotation_uids": list(annotation_uids),
            "annotation_types": list(event_types),
        }
        if len(affected_page_uids) > 1:
            payload["page_uids"] = affected_page_uids
        self._event_bus.publish(AppEvents.ANNOTATIONS_CHANGED, **payload)
