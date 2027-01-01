import logging
import uuid
from collections.abc import Callable
from typing import TypedDict, TypeVar, Unpack

from ...application.dtos.ai_changeset_write_dtos import (
    AiChangesetCommit,
    AiChangesetUndoPlan,
    AiChangesetWritePlan,
    AiChangesetWriteResult,
    AiScaleUndoPlan,
    AiTakeoffWrite,
    AppliedChangeset,
)
from ...application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ...application.dtos.create_condition_spec_dto import CreateConditionSpec
from ...domain.entities.ai_changeset import (
    ERROR_CONDITION_FOLDERS_UNREADABLE,
    ERROR_INVALID_STATE,
    ERROR_SQL_APPLY_UNAVAILABLE,
    ERROR_STALE_CHANGESET,
    EXISTING_CONDITION_PREFIX,
    KIND_SCALE,
    STATUS_APPLIED,
    STATUS_APPLYING,
    STATUS_DISCARDED,
    STATUS_EXPIRED,
    STATUS_FAILED,
    STATUS_PENDING_APPROVAL,
    STATUS_PROPOSED,
    STATUS_REJECTED,
    STATUS_STALE,
    STATUS_UNDONE,
    AiChangeset,
    ChangesetError,
    resolved_condition_name,
)
from ...domain.entities.ai_takeoff import Assumption, SidecarWriteRefused
from ...domain.entities.condition import Condition
from ...domain.services.uom_service import (
    CALC_AREA,
    CALC_AREA_VOLUME,
    UOM_CUBIC_YARDS,
    UOM_SQUARE_FEET,
)
from ...shared.texts import (
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED,
)
from ..texts import (
    AI_CHANGESET_APPLIER_LABEL_AI_PAGE_SCALE,
    AI_CHANGESET_APPLIER_LABEL_AI_SUMMARY,
    AI_CHANGESET_APPLIER_LABEL_AI_TAKEOFFS,
    AI_CHANGESET_APPLIER_MESSAGE_AI_CHANGESETS_CANNOT_BE_REDONE_ASK,
    AI_CHANGESET_APPLIER_MESSAGE_SOMETHING_THIS_CHANGESET_CREATED_WAS_EDITED,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGE_WAS_NOT_SAVED,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_EXPIRED_BEFORE_IT_WAS_APPLIED,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_FAILED_TO_APPLY,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_OUT_OF_DATE,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_STILL_A_PROPOSAL,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_STILL_BEING_APPLIED,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_WAITING_FOR_APPROVAL,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_ALREADY_UNDONE,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_APPLIED_BUT_ITS_RECORD_IS_MISSING,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_DISCARDED,
    AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_REJECTED,
    AI_CHANGESET_APPLIER_MESSAGE_THE_SCALE_WAS_NOT_SAVED,
    CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ,
    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
)
from ..utils.keyword_options import reject_unknown_options
from ..utils.uncertain_save import save_or_reload, unfinished_save_message
from .ai_changeset_approval import ApplyOutcome
from .undo_redo_service import UndoRedoService

T = TypeVar("T")

logger = logging.getLogger(__name__)
ERROR_FEATURE_DENIED = "feature_denied"
ERROR_LOCKED_BID = "locked_bid"
ERROR_LEASE_CONFLICT = "lease_conflict"
ERROR_APPLY_FAILED = "apply_failed"
ERROR_UNCERTAIN_SAVE = "uncertain_save"
AI_SLAB_COLOR = 33023
_COMMITTED = {
    MutationOutcomeStatus.COMMITTED,
    MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
}
Done = Callable[[ApplyOutcome], None]
_UNDO_REFUSED_BY_STATUS = {
    STATUS_PROPOSED: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_STILL_A_PROPOSAL,
    STATUS_PENDING_APPROVAL: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_WAITING_FOR_APPROVAL,
    STATUS_APPLYING: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_STILL_BEING_APPLIED,
    STATUS_APPLIED: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_APPLIED_BUT_ITS_RECORD_IS_MISSING,
    STATUS_REJECTED: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_REJECTED,
    STATUS_DISCARDED: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_DISCARDED,
    STATUS_EXPIRED: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_EXPIRED_BEFORE_IT_WAS_APPLIED,
    STATUS_STALE: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_IS_OUT_OF_DATE,
    STATUS_FAILED: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_FAILED_TO_APPLY,
    STATUS_UNDONE: AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGESET_WAS_ALREADY_UNDONE,
}


def _ignore_audit(_event: str, _details: dict) -> None:
    return None


def _ignore_assumptions(_items: tuple[Assumption, ...]) -> None:
    return None


def _never_blocked(_database_id: str) -> str:
    return ""


def _ignore_undo_refusal(
    _label: str, _message: str, _discard: Callable[[], bool]
) -> None:
    return None


def _tell_uncertain_save(_database_id: str, show: Callable[[str], None] | None) -> None:
    if show is not None:
        show(unfinished_save_message())


class AiChangesetApplierHooks(TypedDict, total=False):
    audit: Callable[[str, dict], None]
    record_assumptions: Callable[[tuple[Assumption, ...]], None]
    apply_blocked: Callable[[str], str]
    undo_refused: Callable[[str, str, Callable[[], bool]], None]
    recover_uncertain_save: Callable[[str, Callable[[str], None] | None], None]


class AiChangesetApplier:
    def __init__(
        self,
        *,
        write_service,
        project_data,
        undo_service: UndoRedoService,
        store,
        token_reader,
        access_check: Callable[[AiChangeset], str],
        layer_uid: Callable[[], str | None],
        area_uid: Callable[[str], str | None],
        session_folder_name: str,
        **hooks: Unpack[AiChangesetApplierHooks],
    ):
        reject_unknown_options(
            "AiChangesetApplier.__init__", hooks, AiChangesetApplierHooks
        )
        self._write = write_service
        self._project = project_data
        self._undo_service = undo_service
        self._store = store
        self._tokens = token_reader
        self._access_check = access_check
        self._layer_uid = layer_uid
        self._area_uid = area_uid
        self._session_folder_name = session_folder_name
        self._audit = hooks.get("audit", _ignore_audit)
        self._record_assumptions = hooks.get("record_assumptions", _ignore_assumptions)
        self._apply_blocked = hooks.get("apply_blocked", _never_blocked)
        self._undo_refused = hooks.get("undo_refused", _ignore_undo_refusal)
        self._recover_uncertain_save = hooks.get(
            "recover_uncertain_save", _tell_uncertain_save
        )
        self._session_folders: dict[tuple[str, str], str] = {}
        self._undo_entries: dict[str, object] = {}

    def apply(self, changeset: AiChangeset, done: Done) -> None:
        blocked = self._apply_blocked(changeset.database_id)
        if blocked:
            done(ApplyOutcome(False, None, blocked, ERROR_SQL_APPLY_UNAVAILABLE))
            return
        denial = self._access_check(changeset)
        if denial:
            done(ApplyOutcome(False, None, denial, ERROR_FEATURE_DENIED))
            return
        try:
            if changeset.kind == KIND_SCALE:
                self._apply_scale(changeset, done)
            else:
                self._apply_elements(changeset, done)
        except ChangesetError as exc:
            done(ApplyOutcome(False, None, exc.message, exc.code))

    def undo(self, uid: str, done: Done) -> None:
        try:
            changeset = self._store.get(uid)
        except ChangesetError as exc:
            done(ApplyOutcome(False, None, exc.message, exc.code))
            return
        blocked = self._apply_blocked(changeset.database_id)
        if blocked:
            done(ApplyOutcome(False, None, blocked, ERROR_SQL_APPLY_UNAVAILABLE))
            return
        record = self._store.applied_record(uid)
        if changeset.status != STATUS_APPLIED or record is None:
            done(
                ApplyOutcome(
                    False,
                    None,
                    _UNDO_REFUSED_BY_STATUS[changeset.status],
                    ERROR_INVALID_STATE,
                )
            )
            return
        resources = tuple(resource for resource, _token in record.resulting_tokens)
        current = self._tokens(changeset.database_id, changeset.bid_uid, resources)
        if {resource: current.get(resource, "") for resource in resources} != dict(
            record.resulting_tokens
        ):
            done(
                ApplyOutcome(
                    False,
                    None,
                    AI_CHANGESET_APPLIER_MESSAGE_SOMETHING_THIS_CHANGESET_CREATED_WAS_EDITED,
                    ERROR_STALE_CHANGESET,
                )
            )
            return
        denial = self._access_check(changeset)
        if denial:
            done(ApplyOutcome(False, None, denial, ERROR_FEATURE_DENIED))
            return
        if record.created_folder and self._project.are_condition_folders_unread():
            done(
                ApplyOutcome(
                    False,
                    None,
                    CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ,
                    ERROR_APPLY_FAILED,
                )
            )
            return

        def finished(commit: AiChangesetCommit) -> None:
            if not commit.committed:
                done(self._failure(commit))
                return
            self._store.mark_undone(uid)
            entry = self._undo_entries.pop(uid, None)
            if entry is not None:
                self._undo_service.discard_entry(entry)
            self._audit("undone", {"changeset_id": uid})
            done(ApplyOutcome(True, record))

        def recover() -> None:
            self._recover_uncertain_save(changeset.database_id, None)
            self._undo_entries.pop(uid, None)
            done(
                ApplyOutcome(
                    False,
                    None,
                    unfinished_save_message(),
                    ERROR_UNCERTAIN_SAVE,
                )
            )

        if changeset.kind == KIND_SCALE:
            self._run_scale_undo(changeset, record, finished, recover)
        else:
            self._run_elements_undo(changeset, record, finished, recover)

    def _recover_uncertain_apply(self, changeset: AiChangeset, done: Done) -> None:
        messages: list[str] = []
        self._recover_uncertain_save(changeset.database_id, messages.append)
        done(ApplyOutcome(False, None, "\n".join(messages), ERROR_UNCERTAIN_SAVE))

    @staticmethod
    def _save_local(
        save: Callable[[], T],
        finished: Callable[[T], None],
        recover: Callable[[], None],
    ) -> None:
        saved = save_or_reload(lambda: (save(),), recover)
        if saved is not None:
            finished(*saved)

    def _apply_elements(self, changeset: AiChangeset, done: Done) -> None:
        conditions = changeset.resolved_conditions()
        unread = self._unread_for_new_conditions() if conditions else ""
        if unread:
            code = (
                ERROR_CONDITION_FOLDERS_UNREADABLE
                if self._project.are_condition_folders_unread()
                else ERROR_APPLY_FAILED
            )
            done(ApplyOutcome(False, None, unread, code))
            return
        key = (changeset.database_id, str(changeset.bid_uid))
        folder_uid = self._session_folders.get(key)
        if (
            folder_uid is not None
            and folder_uid not in self._project.get_bid_condition_folders()
        ):
            folder_uid = None
        layer_uid = self._layer_uid()
        existing = tuple(
            dict.fromkeys(
                takeoff.condition_key[len(EXISTING_CONDITION_PREFIX) :]
                for takeoff in changeset.takeoffs
                if takeoff.condition_key.startswith(EXISTING_CONDITION_PREFIX)
            )
        )
        plan = AiChangesetWritePlan(
            folder_name=self._session_folder_name,
            existing_folder_uid=folder_uid,
            conditions=tuple(
                (condition.key, self._slab_spec(condition, layer_uid))
                for condition in conditions
            ),
            takeoffs=tuple(
                AiTakeoffWrite(
                    condition_key=(
                        takeoff.condition_key.removeprefix(EXISTING_CONDITION_PREFIX)
                    ),
                    page_uid=takeoff.page_uid,
                    position=tuple(takeoff.polygon),
                    holes=tuple(tuple(hole) for hole in takeoff.holes),
                    area_uid=self._area_uid(takeoff.page_uid),
                )
                for takeoff in changeset.takeoffs
            ),
            existing_condition_uids=existing,
        )

        def finished(commit: AiChangesetCommit) -> None:
            if not commit.committed or commit.result is None:
                done(self._failure(commit))
                return
            result = commit.result
            if result.folder_uid:
                self._session_folders[key] = result.folder_uid
            resources = tuple(
                [f"takeoff:{uid}" for uid in result.takeoff_uids]
                + [f"condition:{uid}" for _key, uid in result.condition_uids]
                + [f"condition_takeoffs:{uid}" for _key, uid in result.condition_uids]
            )
            record = AppliedChangeset(
                folder_uid=result.folder_uid,
                created_folder=result.created_folder,
                condition_uids=tuple(uid for _key, uid in result.condition_uids),
                takeoff_uids=tuple(result.takeoff_uids),
                resulting_tokens=self._read_tokens(changeset, resources),
            )
            self._push_undo(
                changeset,
                (
                    AI_CHANGESET_APPLIER_LABEL_AI_SUMMARY.format(
                        summary=changeset.summary
                    )
                    if changeset.summary
                    else AI_CHANGESET_APPLIER_LABEL_AI_TAKEOFFS
                ),
            )
            self._persist_assumptions(changeset)
            self._audit(
                "applied",
                {
                    "changeset_id": changeset.uid,
                    "takeoffs": len(record.takeoff_uids),
                    "conditions": len(record.condition_uids),
                },
            )
            done(ApplyOutcome(True, record))

        if self._write.uses_sql_collaboration_mutations(changeset.database_id):
            self._write.queue_ai_changeset(
                changeset.database_id,
                str(changeset.bid_uid),
                plan,
                lambda result: finished(_commit_from_queue(result)),
            )
            return
        self._save_local(
            lambda: self._write.execute_ai_changeset_local(
                changeset.database_id, str(changeset.bid_uid), plan
            ),
            finished,
            lambda: self._recover_uncertain_apply(changeset, done),
        )

    def _unread_for_new_conditions(self) -> str:
        messages = []
        if self._project.are_bid_layers_unread():
            messages.append(LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ)
        if self._project.are_condition_folders_unread():
            messages.append(
                CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ
            )
        return "\n".join(messages)

    def _apply_scale(self, changeset: AiChangeset, done: Done) -> None:
        scale = changeset.resolved_scale()
        positions = tuple(
            (str(takeoff.uid), tuple(float(value) for value in takeoff.position))
            for takeoff in self._project.get_page_takeoffs(scale.page_uid)
        )

        def finished(success: bool, message: str = "", conflict: bool = False) -> None:
            if not success:
                locked = bool(self._project.is_current_bid_locked())
                done(
                    self._failure(
                        AiChangesetCommit(
                            False,
                            message=message
                            or (
                                PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED
                                if locked
                                else AI_CHANGESET_APPLIER_MESSAGE_THE_SCALE_WAS_NOT_SAVED
                            ),
                            locked=locked,
                            conflict=conflict,
                        )
                    )
                )
                return
            record = AppliedChangeset(
                page_uid=scale.page_uid,
                previous_scale=(scale.previous_sf1, scale.previous_sf2),
                previous_positions=positions,
                resulting_tokens=self._read_tokens(
                    changeset,
                    (f"page:{scale.page_uid}", f"page_takeoffs:{scale.page_uid}"),
                ),
            )
            self._push_undo(
                changeset,
                AI_CHANGESET_APPLIER_LABEL_AI_PAGE_SCALE.format(
                    sf1=scale.sf1, sf2=scale.sf2
                ),
            )
            self._persist_assumptions(changeset)
            self._audit(
                "applied",
                {"changeset_id": changeset.uid, "scale": [scale.sf1, scale.sf2]},
            )
            done(ApplyOutcome(True, record))

        if self._write.uses_sql_collaboration_mutations(changeset.database_id):
            self._write.queue_page_setting_if_sql(
                changeset.database_id,
                scale.page_uid,
                "scale",
                [scale.sf1, scale.sf2],
                owning_surface="ai-takeoff",
                callback=lambda result: finished(
                    result.outcome_status in _COMMITTED,
                    result.message,
                    result.conflict is not None,
                ),
            )
            return
        self._save_local(
            lambda: bool(
                self._write.save_page_scale(
                    changeset.database_id, scale.page_uid, scale.sf1, scale.sf2
                )
            ),
            finished,
            lambda: self._recover_uncertain_apply(changeset, done),
        )

    def _run_elements_undo(
        self,
        changeset: AiChangeset,
        record: AppliedChangeset,
        finished: Callable[[AiChangesetCommit], None],
        recover: Callable[[], None],
    ) -> None:
        folder_uid = None
        if record.created_folder and record.folder_uid:
            others = [
                condition
                for condition in self._project.get_bid_conditions().values()
                if condition.folder_uid == record.folder_uid
                and condition.uid not in record.condition_uids
            ]
            others.extend(
                folder
                for folder in self._project.get_bid_condition_folders().values()
                if folder.parent_uid is not None
                and str(folder.parent_uid) == str(record.folder_uid)
            )
            if not others:
                folder_uid = record.folder_uid
        plan = AiChangesetUndoPlan(
            record.takeoff_uids, record.condition_uids, folder_uid
        )
        if self._write.uses_sql_collaboration_mutations(changeset.database_id):
            self._write.queue_ai_changeset_undo(
                changeset.database_id,
                str(changeset.bid_uid),
                plan,
                lambda result: finished(_commit_from_queue(result)),
            )
            return
        self._save_local(
            lambda: self._write.execute_ai_changeset_undo_local(
                changeset.database_id, str(changeset.bid_uid), plan
            ),
            finished,
            recover,
        )

    def _run_scale_undo(
        self,
        changeset: AiChangeset,
        record: AppliedChangeset,
        finished: Callable[[AiChangesetCommit], None],
        recover: Callable[[], None],
    ) -> None:
        previous = record.previous_scale or (0.0, 0.0)
        plan = AiScaleUndoPlan(
            record.page_uid or "", previous[0], previous[1], record.previous_positions
        )
        if self._write.uses_sql_collaboration_mutations(changeset.database_id):
            self._write.queue_page_setting_if_sql(
                changeset.database_id,
                plan.page_uid,
                "scale",
                [plan.scale_factor1, plan.scale_factor2],
                owning_surface="ai-takeoff",
                callback=lambda result: finished(_commit_from_queue(result)),
            )
            return
        self._save_local(
            lambda: self._write.execute_ai_scale_undo_local(
                changeset.database_id, str(changeset.bid_uid), plan
            ),
            finished,
            recover,
        )

    def _persist_assumptions(self, changeset: AiChangeset) -> None:
        if not changeset.assumptions:
            return
        items = tuple(
            Assumption(
                uid=f"{changeset.uid}-{item.uid}",
                value=str(
                    item.effective_value
                    if item.effective_value is not None
                    else item.value
                ),
                reason=item.reason,
                sheet_ref=item.sheet_ref,
                impact=item.impact,
                status=item.status,
            )
            for item in changeset.assumptions
        )
        try:
            self._record_assumptions(items)
        except SidecarWriteRefused as exc:
            self._audit("sidecar_refused", {"status": exc.status})
        except (OSError, ValueError) as exc:
            logger.warning("AI assumptions were not saved: %s", type(exc).__name__)
            self._audit("sidecar_failed", {"error": type(exc).__name__})

    def _push_undo(self, changeset: AiChangeset, label: str) -> None:
        uid = changeset.uid

        def undo_submit(complete: Callable[[QueuedMutationResult], None]) -> None:
            def finished(outcome: ApplyOutcome) -> None:
                complete(
                    _queued_result(
                        changeset.database_id, outcome.success, outcome.message
                    )
                )
                if not outcome.success and outcome.code != ERROR_UNCERTAIN_SAVE:
                    self._undo_refused(
                        label, outcome.message, lambda: self.discard_undo_entry(uid)
                    )

            self.undo(uid, finished)

        def redo_submit(complete: Callable[[QueuedMutationResult], None]) -> None:
            complete(
                _queued_result(
                    changeset.database_id,
                    False,
                    AI_CHANGESET_APPLIER_MESSAGE_AI_CHANGESETS_CANNOT_BE_REDONE_ASK,
                )
            )
            self._undo_service.discard_entry(entry)

        bid_ref = self._project.get_current_bid_ref()
        if bid_ref is None:
            return
        entry = self._undo_service.push_for_bid(
            bid_ref, undo_submit, redo_submit, label=label, tells_refusals=True
        )
        if entry is not None:
            self._undo_entries[uid] = entry

    def discard_undo_entry(self, uid: str) -> bool:
        entry = self._undo_entries.get(uid)
        if entry is None or not self._undo_service.discard_entry(entry):
            return False
        self._undo_entries.pop(uid, None)
        return True

    def _read_tokens(
        self, changeset: AiChangeset, resources
    ) -> tuple[tuple[str, str], ...]:
        tokens = self._tokens(
            changeset.database_id, changeset.bid_uid, tuple(resources)
        )
        return tuple(
            (resource, str(tokens.get(resource, ""))) for resource in resources
        )

    @staticmethod
    def _slab_spec(condition, layer_uid: str | None) -> CreateConditionSpec:
        return CreateConditionSpec(
            name=resolved_condition_name(condition),
            condition_type=Condition.TYPE_AREA,
            thickness=float(condition.thickness_in),
            layer_uid=layer_uid,
            color_fill=AI_SLAB_COLOR,
            calc_type1=CALC_AREA,
            uom1=UOM_SQUARE_FEET,
            calc_type2=CALC_AREA_VOLUME,
            uom2=UOM_CUBIC_YARDS,
            uom3=-1,
        )

    @staticmethod
    def _failure(commit: AiChangesetCommit) -> ApplyOutcome:
        if commit.locked:
            code = ERROR_LOCKED_BID
        elif commit.conflict:
            code = ERROR_LEASE_CONFLICT
        else:
            code = ERROR_APPLY_FAILED
        return ApplyOutcome(
            False,
            None,
            commit.message or AI_CHANGESET_APPLIER_MESSAGE_THE_CHANGE_WAS_NOT_SAVED,
            code,
        )


def _commit_from_queue(result: QueuedMutationResult) -> AiChangesetCommit:
    if result.outcome_status not in _COMMITTED:
        return AiChangesetCommit(
            False,
            message=result.message,
            locked=result.rejection_reason is not None,
            conflict=result.conflict is not None,
        )
    maps = (
        dict(result.authoritative_result.created_uid_maps)
        if result.authoritative_result
        else {}
    )
    folder_map = dict(maps.get("condition_folders", ()))
    takeoffs = dict(maps.get("takeoffs", ()))
    return AiChangesetCommit(
        True,
        AiChangesetWriteResult(
            folder_uid=folder_map.get("0"),
            created_folder="0" in folder_map,
            condition_uids=tuple(maps.get("conditions", ())),
            takeoff_uids=tuple(takeoffs[str(index)] for index in range(len(takeoffs))),
        ),
    )


def _queued_result(
    database_id: str, success: bool, message: str
) -> QueuedMutationResult:
    return QueuedMutationResult(
        database_id=database_id,
        runtime_generation=0,
        operation_id=str(uuid.uuid4()),
        outcome_status=(
            MutationOutcomeStatus.COMMITTED
            if success
            else MutationOutcomeStatus.REJECTED
        ),
        message="" if success else message,
        commit_attempted=success,
    )
