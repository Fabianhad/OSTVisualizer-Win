from dataclasses import dataclass

from ...domain.entities.file_state import normalize_path
from ..dtos.collaboration_dtos import (
    ChangeOperation,
    MutationOutcomeStatus,
    ResourceRef,
)
from ..dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ..dtos.paste_ref_remap_dto import PasteRefRemap
from ..errors import (
    annotationwriteservice_requires_bid_write_guard,
    annotationwriteservice_requires_concurrency_tokens,
    annotationwriteservice_requires_mutation_executor,
    annotationwriteservice_requires_project_data_service,
    annotationwriteservice_requires_session_registry,
)
from ..use_cases.project.delete_annotations_use_case import DeleteAnnotationsUseCase
from ..use_cases.project.insert_annotations_use_case import InsertAnnotationsUseCase
from ..use_cases.project.save_annotation_positions_use_case import (
    SaveAnnotationPositionsUseCase,
)
from ..use_cases.project.save_annotation_styles_use_case import (
    SaveAnnotationStylesUseCase,
)
from ..use_cases.project.save_annotation_text_properties_use_case import (
    SaveAnnotationTextPropertiesUseCase,
)
from .base_write_service import DatabaseMutationWriteService, WriteServiceDependencies


@dataclass(frozen=True)
class AnnotationWriteUseCases:
    save_annotation_positions: SaveAnnotationPositionsUseCase
    save_annotation_text_properties: SaveAnnotationTextPropertiesUseCase
    save_annotation_styles: SaveAnnotationStylesUseCase
    insert_annotations: InsertAnnotationsUseCase
    delete_annotations: DeleteAnnotationsUseCase


class AnnotationWriteService(DatabaseMutationWriteService):
    def __init__(
        self,
        use_cases: AnnotationWriteUseCases,
        dependencies: WriteServiceDependencies,
    ) -> None:
        if dependencies.bid_write_guard is None:
            raise annotationwriteservice_requires_bid_write_guard()
        if dependencies.mutation_executor is None:
            raise annotationwriteservice_requires_mutation_executor()
        if dependencies.session_registry is None:
            raise annotationwriteservice_requires_session_registry()
        if dependencies.concurrency_tokens is None:
            raise annotationwriteservice_requires_concurrency_tokens()
        if dependencies.project_data_service is None:
            raise annotationwriteservice_requires_project_data_service()
        super().__init__(
            reload_database=dependencies.reload_database,
            event_bus=dependencies.event_bus,
            mutation_executor=dependencies.mutation_executor,
            session_registry=dependencies.session_registry,
            concurrency_tokens=dependencies.concurrency_tokens,
            database_capability_service=dependencies.database_capability_service,
            logger=dependencies.logger,
        )
        self._bid_write_guard = dependencies.bid_write_guard
        self._save_annotation_positions = use_cases.save_annotation_positions
        self._save_annotation_text_properties = (
            use_cases.save_annotation_text_properties
        )
        self._save_annotation_styles = use_cases.save_annotation_styles
        self._insert_annotations = use_cases.insert_annotations
        self._delete_annotations = use_cases.delete_annotations
        self._project_data = dependencies.project_data_service

    def _bid_uid(self, db_path: str) -> int | None:
        bid_ref = self._project_data.get_current_bid_ref()
        if bid_ref is None or normalize_path(bid_ref.file_path) != normalize_path(
            db_path
        ):
            return None
        return int(bid_ref.bid_uid)

    def _execute_mutation(self, db_path: str, resources, operation):
        resources = tuple(resources)
        result = self._execute_database_mutation(db_path, resources, operation)
        return (
            result.value
            if result.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )

    def _update_resources(self, db_path: str, annotations, operation) -> bool:
        resources = tuple(
            ResourceRef(
                "annotation",
                f"{annotation_type}/{uid}",
                self._bid_uid(db_path),
            )
            for uid, annotation_type, *_rest in annotations
        )
        if not resources:
            return False

        def execute(recorder):
            success = bool(operation())
            if success:
                for resource in resources:
                    recorder.record(resource, ChangeOperation.UPDATE)
            return success

        return bool(self._execute_mutation(db_path, resources, execute))

    def save_annotation_positions(
        self,
        db_path: str,
        positions: list[tuple[str, str, list[float]]],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        success = self._update_resources(
            db_path,
            positions,
            lambda: self._save_annotation_positions.execute(db_path, positions),
        )
        if success and publish_database_refreshed_after_write:
            self.reload_and_notify(db_path)
        return success

    def save_annotation_text_properties(
        self,
        db_path: str,
        updates: list[tuple[str, str, dict]],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        success = self._update_resources(
            db_path,
            updates,
            lambda: self._save_annotation_text_properties.execute(db_path, updates),
        )
        if success and publish_database_refreshed_after_write:
            self.reload_and_notify(db_path)
        return success

    def save_annotation_styles(
        self,
        db_path: str,
        updates: list[tuple[str, str, dict]],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        success = self._update_resources(
            db_path,
            updates,
            lambda: self._save_annotation_styles.execute(db_path, updates),
        )
        if success and publish_database_refreshed_after_write:
            self.reload_and_notify(db_path)
        return success

    def insert_annotations(
        self,
        db_path: str,
        bid_uid: str,
        specs: list[InsertAnnotationSpec],
        ref_remap: PasteRefRemap | None = None,
        publish_database_refreshed_after_write: bool = True,
    ) -> list[str]:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return []
        collection = ResourceRef("annotations_collection", bid_uid, int(bid_uid))

        def insert(recorder):
            new_uids = self._insert_annotations.execute(
                db_path, bid_uid, specs, ref_remap=ref_remap
            )
            for spec, new_uid in zip(specs, new_uids, strict=False):
                recorder.record(
                    ResourceRef(
                        "annotation",
                        f"{spec.annotation_type}/{new_uid}",
                        int(bid_uid),
                    ),
                    ChangeOperation.CREATE,
                )
            if new_uids:
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uids

        new_uids = self._execute_mutation(db_path, (collection,), insert) or []
        if new_uids and publish_database_refreshed_after_write:
            self.reload_and_notify(db_path)
        return new_uids

    def delete_annotations(
        self,
        db_path: str,
        annotations: list[tuple[str, str]],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resources = tuple(
            ResourceRef(
                "annotation",
                f"{annotation_type}/{uid}",
                self._bid_uid(db_path),
            )
            for uid, annotation_type in annotations
        )

        def delete(recorder):
            success = self._delete_annotations.execute(db_path, annotations)
            if success:
                for resource in resources:
                    recorder.record(resource, ChangeOperation.DELETE)
            return success

        success = bool(self._execute_mutation(db_path, resources, delete))
        if success and publish_database_refreshed_after_write:
            self.reload_and_notify(db_path)
        return success
