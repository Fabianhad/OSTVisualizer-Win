import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace

from ...domain.entities.ai_changeset import (
    ASSUMPTION_ACCEPTED,
    ASSUMPTION_OPEN,
    ASSUMPTION_OVERRIDDEN,
    ASSUMPTION_SUBJECTS,
    ERROR_APPROVAL_REQUIRED,
    ERROR_CHANGESET_NOT_FOUND,
    ERROR_CHANGESET_TOO_LARGE,
    ERROR_DRAWING_UNREADABLE,
    ERROR_INVALID_STATE,
    ERROR_OUTLINE_UNCONFIRMED,
    ERROR_STALE_CHANGESET,
    IMPACT_HIGH,
    KIND_SCALE,
    MAX_OPEN_CHANGESETS_PER_BID,
    PAGE_DRAWING_PREFIX,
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
    SUBJECT_CLOSING_SEGMENT,
    AiChangeset,
    ChangesetAssumption,
    ChangesetError,
    assumption_impact,
)
from ...shared.texts import (
    AI_CHANGESET_STORE_MESSAGE_A_PAGE_OR_CONDITION_THIS_CHANGESET,
    AI_CHANGESET_STORE_MESSAGE_AT_MOST_CHANGESETS_CAN_BE_OPEN,
    AI_CHANGESET_STORE_MESSAGE_CONFIRM_EVERY_OUTLINE_THAT_WAS_NOT_CHECKED,
    AI_CHANGESET_STORE_MESSAGE_GIVE_LENGTH_IN_ONLY_FOR_SUBJECT_CLOSING,
    AI_CHANGESET_STORE_MESSAGE_THE_AI_CHANGED_THIS_CHANGESET_WHILE,
    AI_CHANGESET_STORE_MESSAGE_THE_AI_HAS_NOT_ASKED_TO,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_CANNOT_DO_THAT_IN_ITS_CURRENT_STATE,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_EXPIRED_OR_THE_OBJECTS,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_FAILED_TO_APPLY,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_ALREADY_APPLIED,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_BEING_APPLIED,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_STILL_A_PROPOSAL,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_WAITING_FOR_APPROVAL,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_WAS_DISCARDED,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_WAS_REJECTED,
    AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_WAS_UNDONE,
    AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_CHANGED_AFTER_THE,
    AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
    AI_CHANGESET_STORE_MESSAGE_UNKNOWN_ASSUMPTION_ID,
    AI_CHANGESET_STORE_MESSAGE_UNKNOWN_ASSUMPTION_SUBJECT,
    AI_CHANGESET_STORE_MESSAGE_UNKNOWN_CHANGESET_ID,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN,
)
from ..dtos.ai_changeset_write_dtos import AppliedChangeset
from ..dtos.ai_takeoff_dtos import ERROR_INVALID_ARGUMENT
from .ai_takeoff_tokens import DIGEST_CLOSED, DIGEST_MISSING

TokenReader = Callable[[str, str, tuple[str, ...]], dict[str, str]]
_CLOSED_STATUS_MESSAGES = {
    STATUS_PROPOSED: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_STILL_A_PROPOSAL,
    STATUS_PENDING_APPROVAL: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_WAITING_FOR_APPROVAL,
    STATUS_APPLYING: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_BEING_APPLIED,
    STATUS_APPLIED: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_IS_ALREADY_APPLIED,
    STATUS_REJECTED: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_WAS_REJECTED,
    STATUS_DISCARDED: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_WAS_DISCARDED,
    STATUS_FAILED: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_FAILED_TO_APPLY,
    STATUS_UNDONE: AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_WAS_UNDONE,
}
MAX_CLOSED_CHANGESETS = 100
ERROR_CHANGED_DURING_REVIEW = "changed_during_review"
_PRUNABLE_STATUSES = (
    STATUS_DISCARDED,
    STATUS_EXPIRED,
    STATUS_FAILED,
    STATUS_REJECTED,
    STATUS_STALE,
    STATUS_UNDONE,
)


def _monotonic_clock() -> float:
    return time.monotonic()


class AiChangesetStore:
    def __init__(
        self,
        clock: Callable[[], float] | None = None,
        token_reader: TokenReader | None = None,
        uid_factory: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
    ):
        self._clock = clock or _monotonic_clock
        self._token_reader = token_reader or (
            lambda _database_id, _bid_uid, resources: {}
        )
        self._uid_factory = uid_factory
        self._lock = threading.RLock()
        self._changesets: dict[str, AiChangeset] = {}
        self._applied: dict[str, AppliedChangeset] = {}
        self._applied_order: list = []
        self._closed_order: dict[str, None] = {}

    def add(
        self, changeset: AiChangeset, drawings: Mapping[str, str] | None = None
    ) -> AiChangeset:
        changeset.validate_caps()
        for takeoff in changeset.takeoffs:
            takeoff.validate()
        self._require_room(changeset)
        resources = changeset.touched_resources
        known = drawings or {}
        tokens = {
            **self._token_reader(
                changeset.database_id,
                changeset.bid_uid,
                tuple(resource for resource in resources if resource not in known),
            ),
            **known,
        }
        with self._lock:
            self._require_room(changeset)
            stored = replace(
                changeset,
                uid=self._uid_factory(),
                created_at=float(self._clock()),
                status=STATUS_PROPOSED,
                base_tokens=tuple(
                    (resource, str(tokens.get(resource, ""))) for resource in resources
                ),
            )
            self._changesets[stored.uid] = stored
            return stored

    def _require_room(self, changeset: AiChangeset) -> None:
        if len(self.open_for_bid(changeset.database_id, changeset.bid_uid)) >= (
            MAX_OPEN_CHANGESETS_PER_BID
        ):
            raise ChangesetError(
                ERROR_CHANGESET_TOO_LARGE,
                AI_CHANGESET_STORE_MESSAGE_AT_MOST_CHANGESETS_CAN_BE_OPEN.format(
                    max_open_changesets_per_bid=MAX_OPEN_CHANGESETS_PER_BID
                ),
            )

    def get(self, uid: str) -> AiChangeset:
        with self._lock:
            changeset = self._changesets.get(str(uid))
            if changeset is None:
                raise ChangesetError(
                    ERROR_CHANGESET_NOT_FOUND,
                    AI_CHANGESET_STORE_MESSAGE_UNKNOWN_CHANGESET_ID,
                )
            if (
                changeset.is_open
                and changeset.status != STATUS_APPLYING
                and changeset.is_expired(self._clock())
            ):
                changeset = self._put(replace(changeset, status=STATUS_EXPIRED))
            return changeset

    def open_for_bid(self, database_id: str, bid_uid: str) -> tuple[AiChangeset, ...]:
        with self._lock:
            matches = [
                self.get(uid)
                for uid, changeset in list(self._changesets.items())
                if changeset.is_open
                and changeset.database_id == database_id
                and changeset.bid_uid == str(bid_uid)
            ]
            return tuple(item for item in matches if item.is_open)

    def discard(self, uid: str) -> AiChangeset:
        with self._lock:
            changeset = self._require_status(
                uid, (STATUS_PROPOSED, STATUS_PENDING_APPROVAL)
            )
            return self._put(replace(changeset, status=STATUS_DISCARDED))

    def request_apply(
        self, uid: str, drawings: Mapping[str, str] | None = None
    ) -> AiChangeset:
        current = self._current_tokens(uid, drawings)
        with self._lock:
            changeset = self._require_status(
                uid, (STATUS_PROPOSED, STATUS_PENDING_APPROVAL)
            )
            changeset = self._ensure_fresh(changeset, current)
            if changeset.status == STATUS_PENDING_APPROVAL:
                return changeset
            return self._put(replace(changeset, status=STATUS_PENDING_APPROVAL))

    def approve(
        self,
        uid: str,
        expected_revision: int | None = None,
        confirmed_outlines: Iterable[str] = (),
        drawings: Mapping[str, str] | None = None,
    ) -> AiChangeset:
        confirmed = set(confirmed_outlines)
        current = self._current_tokens(uid, drawings)
        with self._lock:
            changeset = self.get(uid)
            if changeset.status != STATUS_PENDING_APPROVAL:
                if changeset.status == STATUS_PROPOSED:
                    raise ChangesetError(
                        ERROR_APPROVAL_REQUIRED,
                        AI_CHANGESET_STORE_MESSAGE_THE_AI_HAS_NOT_ASKED_TO,
                    )
                self._raise_closed(changeset)
            self._require_revision(changeset, expected_revision)
            changeset = self._ensure_fresh(changeset, current)
            if any(item.key not in confirmed for item in changeset.unchecked_outlines):
                raise ChangesetError(
                    ERROR_OUTLINE_UNCONFIRMED,
                    AI_CHANGESET_STORE_MESSAGE_CONFIRM_EVERY_OUTLINE_THAT_WAS_NOT_CHECKED,
                )
            if changeset.kind == KIND_SCALE:
                changeset.resolved_scale()
            else:
                changeset.resolved_conditions()
            return self._put(replace(changeset, status=STATUS_APPLYING))

    def reject(self, uid: str) -> AiChangeset:
        with self._lock:
            changeset = self._require_status(
                uid, (STATUS_PROPOSED, STATUS_PENDING_APPROVAL)
            )
            return self._put(replace(changeset, status=STATUS_REJECTED))

    def mark_applied(self, uid: str, record: AppliedChangeset) -> AiChangeset:
        with self._lock:
            changeset = self._require_status(uid, (STATUS_APPLYING,))
            self._applied[changeset.uid] = record
            self._applied_order.append(changeset.uid)
            return self._put(replace(changeset, status=STATUS_APPLIED))

    def mark_failed(self, uid: str, code: str = "") -> AiChangeset:
        with self._lock:
            changeset = self._require_status(uid, (STATUS_APPLYING,))
            return self._put(
                replace(changeset, status=STATUS_FAILED, failure_code=code)
            )

    def mark_undone(self, uid: str) -> AiChangeset:
        with self._lock:
            changeset = self._require_status(uid, (STATUS_APPLIED,))
            if changeset.uid in self._applied_order:
                self._applied_order.remove(changeset.uid)
            return self._put(replace(changeset, status=STATUS_UNDONE))

    def last_applied(self, database_id: str, bid_uid: str) -> AiChangeset | None:
        with self._lock:
            for uid in reversed(self._applied_order):
                changeset = self._changesets[uid]
                if changeset.database_id == database_id and changeset.bid_uid == str(
                    bid_uid
                ):
                    return changeset
            return None

    def applied_record(self, uid: str) -> AppliedChangeset | None:
        with self._lock:
            return self._applied.get(str(uid))

    def accept_assumption(
        self, uid: str, assumption_uid: str, expected_revision: int | None = None
    ) -> AiChangeset:
        return self._set_assumption(
            uid, assumption_uid, ASSUMPTION_ACCEPTED, None, expected_revision
        )

    def override_assumption(
        self,
        uid: str,
        assumption_uid: str,
        value: str,
        expected_revision: int | None = None,
    ) -> AiChangeset:
        return self._set_assumption(
            uid, assumption_uid, ASSUMPTION_OVERRIDDEN, str(value), expected_revision
        )

    def add_assumption(
        self,
        uid: str,
        subject: str,
        target_key: str,
        value: str,
        reason: str,
        sheet_ref: str,
        closing_length_in: float | None = None,
    ) -> AiChangeset:
        if subject not in ASSUMPTION_SUBJECTS:
            raise ChangesetError(
                ERROR_INVALID_STATE,
                AI_CHANGESET_STORE_MESSAGE_UNKNOWN_ASSUMPTION_SUBJECT,
            )
        if closing_length_in is not None:
            if subject != SUBJECT_CLOSING_SEGMENT:
                raise ChangesetError(
                    ERROR_INVALID_ARGUMENT,
                    AI_CHANGESET_STORE_MESSAGE_GIVE_LENGTH_IN_ONLY_FOR_SUBJECT_CLOSING,
                )
            label = AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN
            shown_length = label.format(length_in=closing_length_in)
            if shown_length == label.format(length_in=0.0):
                closing_length_in = None
            else:
                value = shown_length
        with self._lock:
            changeset = self._require_status(
                uid, (STATUS_PROPOSED, STATUS_PENDING_APPROVAL)
            )
            assumption = ChangesetAssumption(
                uid=f"a{len(changeset.assumptions) + 1}",
                subject=subject,
                target_key=str(target_key),
                value=str(value),
                reason=str(reason),
                sheet_ref=str(sheet_ref),
                impact=assumption_impact(subject, closing_length_in),
            )
            return self._put(
                replace(
                    changeset,
                    assumptions=(*changeset.assumptions, assumption),
                    revision=changeset.revision + 1,
                )
            )

    def revise_assumption(
        self, uid: str, assumption_uid: str, value: str, reason: str
    ) -> AiChangeset:
        with self._lock:
            changeset = self._require_status(
                uid, (STATUS_PROPOSED, STATUS_PENDING_APPROVAL)
            )
            self._require_assumption(changeset, assumption_uid)
            assumptions = tuple(
                (
                    replace(
                        item,
                        value=str(value),
                        reason=str(reason),
                        impact=(
                            IMPACT_HIGH
                            if item.subject == SUBJECT_CLOSING_SEGMENT
                            else item.impact
                        ),
                        status=ASSUMPTION_OPEN,
                        override_value=None,
                    )
                    if item.uid == assumption_uid
                    else item
                )
                for item in changeset.assumptions
            )
            return self._put(
                replace(
                    changeset, assumptions=assumptions, revision=changeset.revision + 1
                )
            )

    def _set_assumption(
        self,
        uid: str,
        assumption_uid: str,
        status: str,
        override_value: str | None,
        expected_revision: int | None = None,
    ) -> AiChangeset:
        with self._lock:
            changeset = self._require_status(
                uid, (STATUS_PROPOSED, STATUS_PENDING_APPROVAL)
            )
            self._require_revision(changeset, expected_revision)
            self._require_assumption(changeset, assumption_uid)
            assumptions = tuple(
                (
                    replace(item, status=status, override_value=override_value)
                    if item.uid == assumption_uid
                    else item
                )
                for item in changeset.assumptions
            )
            return self._put(
                replace(
                    changeset, assumptions=assumptions, revision=changeset.revision + 1
                )
            )

    @staticmethod
    def _require_revision(
        changeset: AiChangeset, expected_revision: int | None
    ) -> None:
        if expected_revision is not None and expected_revision != changeset.revision:
            raise ChangesetError(
                ERROR_CHANGED_DURING_REVIEW,
                AI_CHANGESET_STORE_MESSAGE_THE_AI_CHANGED_THIS_CHANGESET_WHILE,
            )

    @staticmethod
    def _require_assumption(changeset: AiChangeset, assumption_uid: str) -> None:
        if not any(item.uid == assumption_uid for item in changeset.assumptions):
            raise ChangesetError(
                ERROR_CHANGESET_NOT_FOUND,
                AI_CHANGESET_STORE_MESSAGE_UNKNOWN_ASSUMPTION_ID,
            )

    def _require_status(self, uid: str, statuses: Iterable[str]) -> AiChangeset:
        changeset = self.get(uid)
        if changeset.status not in tuple(statuses):
            self._raise_closed(changeset)
        return changeset

    @staticmethod
    def _raise_closed(changeset: AiChangeset) -> None:
        if changeset.status in (STATUS_EXPIRED, STATUS_STALE):
            raise ChangesetError(
                ERROR_STALE_CHANGESET,
                (
                    AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_CHANGED_AFTER_THE
                    if changeset.drawing_replaced
                    else AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_EXPIRED_OR_THE_OBJECTS
                ),
            )
        raise ChangesetError(
            ERROR_INVALID_STATE,
            _CLOSED_STATUS_MESSAGES.get(
                changeset.status,
                AI_CHANGESET_STORE_MESSAGE_THE_CHANGESET_CANNOT_DO_THAT_IN_ITS_CURRENT_STATE,
            ),
        )

    def _current_tokens(
        self, uid: str, drawings: Mapping[str, str] | None
    ) -> dict[str, str]:
        changeset = self.get(uid)
        if changeset.status not in (STATUS_PROPOSED, STATUS_PENDING_APPROVAL):
            return {}
        resources = tuple(
            resource
            for resource, _token in changeset.base_tokens
            if drawings is None or not resource.startswith(PAGE_DRAWING_PREFIX)
        )
        tokens = self._token_reader(changeset.database_id, changeset.bid_uid, resources)
        current = {resource: str(tokens.get(resource, "")) for resource in resources}
        for resource, _token in changeset.base_tokens:
            if resource not in current:
                current[resource] = drawings.get(resource, DIGEST_MISSING)
        return current

    def _with_first_looks(
        self, changeset: AiChangeset, current: dict[str, str]
    ) -> AiChangeset:
        tokens = tuple(
            (
                resource,
                current.get(resource, token)
                if resource.startswith(PAGE_DRAWING_PREFIX) and token == DIGEST_MISSING
                else token,
            )
            for resource, token in changeset.base_tokens
        )
        if tokens == changeset.base_tokens:
            return changeset
        return self._put(replace(changeset, base_tokens=tokens))

    def _ensure_fresh(
        self, changeset: AiChangeset, current: dict[str, str]
    ) -> AiChangeset:
        changeset = self._with_first_looks(changeset, current)
        base = dict(changeset.base_tokens)
        drawings = {
            resource for resource in current if resource.startswith(PAGE_DRAWING_PREFIX)
        }
        changed = {
            resource
            for resource, token in current.items()
            if token != base[resource] or token == DIGEST_CLOSED
        }
        if any(
            current[resource] not in (DIGEST_CLOSED, DIGEST_MISSING)
            for resource in changed & drawings
        ):
            self._raise_closed(
                self._put(
                    replace(changeset, status=STATUS_STALE, drawing_replaced=True)
                )
            )
        unreadable = {
            resource for resource in drawings if current[resource] == DIGEST_MISSING
        }
        if changed - unreadable:
            self._put(replace(changeset, status=STATUS_STALE))
            raise ChangesetError(
                ERROR_STALE_CHANGESET,
                AI_CHANGESET_STORE_MESSAGE_A_PAGE_OR_CONDITION_THIS_CHANGESET,
            )
        if unreadable:
            raise ChangesetError(
                ERROR_DRAWING_UNREADABLE,
                AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
            )
        return changeset

    def _put(self, changeset: AiChangeset) -> AiChangeset:
        self._changesets[changeset.uid] = changeset
        if changeset.status in _PRUNABLE_STATUSES:
            self._closed_order[changeset.uid] = None
            while len(self._closed_order) > MAX_CLOSED_CHANGESETS:
                oldest = next(iter(self._closed_order))
                del self._closed_order[oldest]
                self._changesets.pop(oldest, None)
                self._applied.pop(oldest, None)
        return changeset


class AiChangesetProposals:
    def __init__(self, store: AiChangesetStore):
        self._store = store

    def add(
        self, changeset: AiChangeset, drawings: Mapping[str, str] | None = None
    ) -> AiChangeset:
        return self._store.add(changeset, drawings)

    def get(self, uid: str) -> AiChangeset:
        return self._store.get(uid)

    def discard(self, uid: str) -> AiChangeset:
        return self._store.discard(uid)

    def request_apply(
        self, uid: str, drawings: Mapping[str, str] | None = None
    ) -> AiChangeset:
        return self._store.request_apply(uid, drawings)

    def add_assumption(
        self,
        uid: str,
        subject: str,
        target_key: str,
        value: str,
        reason: str,
        sheet_ref: str,
        closing_length_in: float | None = None,
    ) -> AiChangeset:
        return self._store.add_assumption(
            uid, subject, target_key, value, reason, sheet_ref, closing_length_in
        )

    def revise_assumption(
        self, uid: str, assumption_uid: str, value: str, reason: str
    ) -> AiChangeset:
        return self._store.revise_assumption(uid, assumption_uid, value, reason)

    def last_applied(self, database_id: str, bid_uid: str) -> AiChangeset | None:
        return self._store.last_applied(database_id, bid_uid)

    def applied_record(self, uid: str) -> AppliedChangeset | None:
        return self._store.applied_record(uid)
