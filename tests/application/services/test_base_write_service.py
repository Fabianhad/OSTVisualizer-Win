import logging
import unittest
import uuid
from types import SimpleNamespace

from ost_visualizer.application.dtos.collaboration_dtos import (
    ChangeOperation,
    CollaborationMutationType,
    ConcurrencyToken,
    ExpectedResourceVersion,
    LockHolder,
    MutationOutcomeStatus,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationConflictKind,
    canonical_mutation_request_hash,
)
from ost_visualizer.application.dtos.unread_tables import unread_records_message
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
    DatabaseWriteError,
)
from ost_visualizer.application.interfaces.i_mdb_connection_manager import (
    DatabaseConnectionUnavailableError,
)
from ost_visualizer.application.services.base_write_service import (
    BaseWriteService,
    DatabaseMutationWriteService,
    MutationGuards,
)
from ost_visualizer.application.services.database_concurrency_token_service import (
    DatabaseConcurrencyTokenService,
)
from ost_visualizer.application.services.local_draft_registry import LocalDraftRegistry
from tests.application.services.write_access_support import (
    OPERATION_ID,
    SESSION_ID,
    _CapabilityService,
    _ConcurrencyTokens,
    _EventBus,
    _MutationExecutor,
    _SessionRegistry,
)


def _write_failed() -> RuntimeError:
    return RuntimeError("write failed")


def _read_failed() -> OSError:
    return OSError("read failed")


class _BoundaryFixture(unittest.TestCase):
    def setUp(self):
        self.capability = _CapabilityService(editable=True)
        self.executor = _MutationExecutor()
        self.tokens = _ConcurrencyTokens()
        self.sessions = _SessionRegistry()
        self.events = _EventBus()
        self.reloads = []

    def service(self):
        return DatabaseMutationWriteService(
            reload_database=lambda db: self.reloads.append(db) or True,
            event_bus=self.events,
            mutation_executor=self.executor,
            session_registry=self.sessions,
            concurrency_tokens=self.tokens,
            database_capability_service=self.capability,
            project_data=SimpleNamespace(
                find_listed_name=lambda *_args, **_kwargs: None,
                find_listed_file=lambda _path: None,
            ),
            logger=logging.getLogger("test.mutation_boundary"),
        )

    def forbidden_operation(self, _recorder):
        self.fail("rejected mutation must not invoke the write")


class DatabaseMutationConnectionFailureTests(_BoundaryFixture):
    def test_mutation_service_returns_failed_result_for_connection_exhaustion(self):
        message = "Restart OST Visualizer and try again."

        class UnavailableExecutor(_MutationExecutor):
            def execute(self, request, operation):
                self.calls += 1
                raise DatabaseConnectionUnavailableError(message)

        self.executor = UnavailableExecutor()
        with self.assertLogs("test.mutation_boundary", level="WARNING"):
            result = self.service()._execute_database_mutation(
                "exhausted.mdb",
                (ResourceRef("takeoffs_collection", "7", 7),),
                self.forbidden_operation,
                operation_id=OPERATION_ID,
            )
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )
        self.assertEqual(result.operation_id, OPERATION_ID)
        self.assertEqual(result.failure_reason, message)
        self.assertFalse(result.commit_attempted)
        self.assertEqual(self.executor.calls, 1)
        self.assertEqual(self.tokens.applied, [])
        self.assertEqual(
            self.tokens.scope, [("enter", "exhausted.mdb"), ("exit", "exhausted.mdb")]
        )
        self.assertEqual(self.events.published, [])
        self.assertEqual(self.reloads, [])


class RefusedEditTests(_BoundaryFixture):
    """Access can refuse an edit by raising; the edit then answers "not saved"."""

    PAGES = (ResourceRef("page", "42", 7), ResourceRef("page", "43", 7))

    def refuse(self, text, *cause):
        def operation(_recorder):
            raise DatabaseWriteError(text) from (OSError(*cause) if cause else None)

        return operation

    def test_a_refused_edit_is_a_failed_result_without_the_driver_text(self):
        held = "held by user RowHolder on machine RowMachine"
        for options in ({"operation_id": OPERATION_ID}, {}):
            with (
                self.subTest(options=options),
                self.assertLogs("test.mutation_boundary", level="WARNING") as logs,
            ):
                result = self.service()._execute_edit_mutation(
                    "C:/Users/Somebody/a.mdb",
                    self.PAGES,
                    self.refuse(held, "HY000", held),
                    **options,
                )
            self.assertEqual(
                (result.outcome_status, result.value, result.failure_reason),
                (
                    MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                    None,
                    "The database rejected the change.",
                ),
            )
            self.assertEqual(
                result.operation_id, options.get("operation_id") or result.operation_id
            )
            self.assertTrue(uuid.UUID(result.operation_id))
            (record,) = logs.records
            self.assertEqual(
                record.getMessage(),
                "The driver refused a change of page 42, page 43: HY000",
            )
            self.assertIsNone(record.exc_info)
        self.assertEqual(self.tokens.applied, [])
        self.assertEqual((self.events.published, self.reloads), ([], []))

    def test_a_refusal_with_a_text_for_the_person_keeps_it(self):
        unread = unread_records_message("BidTakeoffs")
        with self.assertLogs("test.mutation_boundary", level="WARNING") as logs:
            result = self.service()._execute_edit_mutation(
                "a.mdb", self.PAGES, self.refuse(unread, "HY000", "driver")
            )
        self.assertEqual(result.failure_reason, unread)
        self.assertIn(unread, logs.output[0])

    def test_a_refusal_without_a_driver_error_is_logged_too(self):
        with self.assertLogs("test.mutation_boundary", level="WARNING"):
            result = self.service()._execute_edit_mutation(
                "a.mdb", self.PAGES, self.refuse("x")
            )
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )

    def test_a_failed_commit_and_other_errors_are_not_called_not_saved(self):
        for error in (DatabaseCommitError("x"), _write_failed(), _read_failed()):

            def fail(_recorder, error=error):
                raise error

            with self.subTest(error=error), self.assertRaises(type(error)) as raised:
                self.service()._execute_edit_mutation("a.mdb", self.PAGES, fail)
            self.assertIs(raised.exception, error)

    def test_every_answer_of_the_writer_is_passed_on_unchanged(self):
        class Answering(_MutationExecutor):
            def execute(self, request, operation):
                self.answer = super().execute(request, operation)
                return self.answer

        for status in MutationOutcomeStatus:
            with self.subTest(status=status):
                self.executor = Answering(status=status)
                result = self.service()._execute_edit_mutation(
                    "sql-db",
                    self.PAGES,
                    lambda _recorder: "saved",
                    operation_id=OPERATION_ID,
                    mutation_type=CollaborationMutationType.PLAN_GEOMETRY.value,
                )
                self.assertIs(result, self.executor.answer)
                (request,) = self.executor.requests
                self.assertEqual(request.operation_id, OPERATION_ID)
                self.assertEqual(
                    request.mutation_type,
                    CollaborationMutationType.PLAN_GEOMETRY.value,
                )


class BaseWriteServiceCollaborationTests(_BoundaryFixture):
    def _conflict(self, resource, reason, kind, *, publish=None):
        fixture = self

        class UnlockedEventBus(_EventBus):
            def publish(self, event_type, **payload):
                fixture.assertEqual(
                    fixture.tokens.scope,
                    [("enter", "database"), ("exit", "database")],
                )
                super().publish(event_type, **payload)

        self.events = UnlockedEventBus()
        self.executor = _MutationExecutor(
            status=MutationOutcomeStatus.CONFLICT,
            conflict=SynchronizationConflict("database", resource, reason, kind=kind),
        )
        options = {} if publish is None else {"publish_conflict_event": publish}
        result = self.service()._execute_database_mutation(
            "database",
            (resource,),
            self.forbidden_operation,
            operation_id=OPERATION_ID,
            **options,
        )
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertIs(result.conflict, self.executor.conflict)
        self.assertEqual(self.tokens.applied, [])
        self.assertEqual(self.reloads, [])

    def test_project_write_conflict_publishes_typed_event(self):
        self._conflict(
            ResourceRef("condition", "42", 8),
            "stale update",
            SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY,
        )
        self.assertEqual(
            self.events.published,
            [
                (
                    AppEvents.SYNCHRONIZATION_CONFLICT,
                    {
                        "database_id": "database",
                        "resource_type": "condition",
                        "resource_id": "42",
                        "bid_uid": "8",
                        "message": "stale update",
                        "blocks_database": False,
                    },
                )
            ],
        )

    def test_project_write_session_conflict_blocks_the_database(self):
        self._conflict(
            ResourceRef("database", "database"),
            "session expired",
            SynchronizationConflictKind.SESSION,
            publish=True,
        )
        self.assertEqual(
            self.events.published,
            [
                (
                    AppEvents.SYNCHRONIZATION_CONFLICT,
                    {
                        "database_id": "database",
                        "resource_type": "database",
                        "resource_id": "database",
                        "bid_uid": "",
                        "message": "session expired",
                        "blocks_database": True,
                    },
                )
            ],
        )

    def test_conflict_publication_can_be_owned_by_the_caller(self):
        self._conflict(
            ResourceRef("condition", "42", 8),
            "stale",
            SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY,
            publish=False,
        )
        self.assertEqual(self.events.published, [])


class ConflictDependencyTests(_BoundaryFixture):
    def test_a_conflict_names_a_dependency_only_outside_the_own_resources(self):
        written = ResourceRef("takeoff", "10", 8)
        used = ResourceRef("condition", "42", 8)
        token = ConcurrencyToken(b"\x01" * 8)
        for resource, own, actual, dependency in (
            (used, (), token, "changed"),
            (used, (), None, "deleted"),
            (used, (used,), token, None),
            (written, (), token, None),
            (written, (used,), token, "changed"),
        ):
            with self.subTest(resource=resource, own=own, actual=actual):
                self.events.published.clear()
                self.executor = _MutationExecutor(
                    status=MutationOutcomeStatus.CONFLICT,
                    conflict=SynchronizationConflict(
                        "database", resource, "stale", actual=actual
                    ),
                )
                self.service()._execute_database_mutation(
                    "database",
                    (written,),
                    self.forbidden_operation,
                    guards=MutationGuards(own_resources=own),
                )
                ((event, payload),) = self.events.published
                self.assertEqual(event, AppEvents.SYNCHRONIZATION_CONFLICT)
                self.assertEqual(payload["resource_id"], resource.resource_id)
                self.assertEqual(payload.get("dependency"), dependency)


class LocalLockRefusalTests(_BoundaryFixture):
    RESOURCE = ResourceRef("takeoff", "10", 8)
    OTHER = ResourceRef("page", "3", 8)

    def refuse(self, holder, **options):
        self.capability = _CapabilityService(
            editable=True, denied_resource=self.RESOURCE, holder=holder
        )
        with self.assertLogs("test.mutation_boundary", level="WARNING") as logs:
            result = self.service()._execute_database_mutation(
                "database",
                (self.OTHER, self.RESOURCE),
                self.forbidden_operation,
                operation_id=OPERATION_ID,
                **options,
            )
        self.assertEqual(self.executor.calls, 0)
        self.assertEqual(self.tokens.applied, [])
        self.assertEqual(len(logs.records), 1)
        return result

    def test_a_resource_the_poll_saw_locked_is_refused_naming_its_holder(self):
        holder = LockHolder("Ana", "PC-7")
        result = self.refuse(holder, publish_conflict_event=False)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(result.operation_id, OPERATION_ID)
        self.assertEqual(
            result.conflict,
            SynchronizationConflict(
                "database",
                self.RESOURCE,
                "This item is being edited by Ana on PC-7.",
                kind=SynchronizationConflictKind.LEASE,
                lock_holder=holder,
            ),
        )
        self.assertEqual(self.capability.holder_requests, [("database", self.RESOURCE)])
        self.assertEqual(self.events.published, [])

    def test_the_local_refusal_like_the_writers_publishes_no_reload_conflict(self):
        result = self.refuse(LockHolder("Ana", ""))
        self.assertEqual(self.events.published, [])
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(result.conflict.lock_holder, LockHolder("Ana", ""))
        self.assertEqual(result.conflict.reason, "This item is being edited by Ana.")

    def test_without_a_known_holder_the_local_refusal_stays_a_plain_rejection(self):
        result = self.refuse(None)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.REJECTED)
        self.assertIsNone(result.conflict)
        self.assertEqual(self.events.published, [])


class UIAccessPlanEditingTests(_BoundaryFixture):
    def test_application_mutation_boundary_rejects_revoked_database_access(self):
        self.capability.editable = False
        with self.assertLogs("test.mutation_boundary", level="WARNING"):
            result = self.service()._execute_database_mutation(
                "sql-db",
                (ResourceRef("takeoff", "41", 7),),
                self.forbidden_operation,
            )
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.REJECTED)
        self.assertEqual(self.executor.calls, 0)
        self.assertEqual(self.tokens.load_calls, 0)
        self.assertEqual(self.capability.requests, [("sql-db", None)])
        self.assertEqual(self.sessions.requests, [])
        self.assertEqual(self.events.published, [])
        self.assertEqual(self.tokens.scope, [("enter", "sql-db"), ("exit", "sql-db")])

    def test_application_mutation_boundary_preserves_editable_access_path(self):
        resource = ResourceRef("takeoff", "41", 7)
        writes = []

        def write(recorder):
            writes.append("written")
            recorder.record(resource, ChangeOperation.UPDATE, changed_fields=("name",))
            return ["41"]

        self.executor.resulting_versions = {resource: ConcurrencyToken(b"\x02" * 8)}
        result = self.service()._execute_database_mutation(
            "access-db",
            (resource,),
            write,
            operation_id=OPERATION_ID,
        )
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(result.value, ["41"])
        self.assertEqual(writes, ["written"])
        self.assertEqual(self.executor.calls, 1)
        self.assertEqual(
            self.executor.recorder.changes,
            [(resource, ChangeOperation.UPDATE, ("name",), "")],
        )
        self.assertEqual(self.tokens.loaded, [("access-db", (resource,))])
        self.assertEqual(
            self.tokens.applied,
            [("access-db", {resource: ConcurrencyToken(b"\x02" * 8)})],
        )
        self.assertEqual(
            self.capability.requests, [("access-db", None), ("access-db", resource)]
        )
        self.assertEqual(self.events.published, [])
        self.assertEqual(self.reloads, [])

    def test_application_mutation_boundary_rejects_locked_resource(self):
        first = ResourceRef("takeoff", "40", 7)
        locked = ResourceRef("takeoff", "41", 7)
        self.capability.denied_resource = locked
        with self.assertLogs("test.mutation_boundary", level="WARNING"):
            result = self.service()._execute_database_mutation(
                "sql-db",
                (first, locked),
                self.forbidden_operation,
            )
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.REJECTED)
        self.assertEqual(self.executor.calls, 0)
        self.assertEqual(self.tokens.load_calls, 0)
        self.assertEqual(
            self.capability.requests,
            [("sql-db", None), ("sql-db", first), ("sql-db", locked)],
        )
        self.assertEqual(self.sessions.requests, [])
        self.assertEqual(self.events.published, [])

    def test_request_preserves_captured_versions_and_lock_ownership(self):
        first = ResourceRef("condition", "41", 7)
        second = ResourceRef("condition", "42", 7)
        original = ExpectedResourceVersion(first, ConcurrencyToken(b"\x01" * 8))
        latest = ExpectedResourceVersion(first, ConcurrencyToken(b"\x02" * 8))
        other = ExpectedResourceVersion(second, ConcurrencyToken(b"\x03" * 8))
        self.tokens.expected = (latest, other)
        self.sessions.tokens = ("lease-token",)
        self.service()._execute_database_mutation(
            "sql-db",
            (first, second),
            lambda _recorder: True,
            operation_id=OPERATION_ID,
            request_hash="a" * 64,
            guards=MutationGuards(
                block_bid_child_locks=True,
                block_bid_active_editors=True,
                captured_versions=(original,),
            ),
        )
        self.assertEqual(len(self.executor.requests), 1)
        request = self.executor.requests[0]
        self.assertEqual(request.database_id, "sql-db")
        self.assertEqual(request.session_id, SESSION_ID)
        self.assertEqual(request.operation_id, OPERATION_ID)
        self.assertEqual(request.resources, (first, second))
        self.assertEqual(request.expected_versions, (original, other))
        self.assertEqual(request.required_lock_tokens, ("lease-token",))
        self.assertEqual(request.request_hash, "a" * 64)
        self.assertTrue(request.block_bid_child_locks)
        self.assertTrue(request.block_bid_active_editors)
        self.assertEqual(self.tokens.expected, (latest, other))

    def sent_version(self, resource, captured, cached, **guards):
        """The version the write checks when `cached` is the newest one known."""
        self.real_tokens.apply_result("sql-db", {resource: self.version(cached)})
        self.service()._execute_database_mutation(
            "sql-db",
            (resource,),
            lambda _recorder: True,
            guards=MutationGuards(
                captured_versions=(
                    ExpectedResourceVersion(resource, self.version(captured)),
                ),
                **guards,
            ),
        )
        (item,) = self.executor.requests[-1].expected_versions
        return int.from_bytes(item.expected.value, "big")

    @staticmethod
    def version(number):
        return ConcurrencyToken(number.to_bytes(8, "big"))

    def use_real_tokens(self):
        reader = SimpleNamespace(read_bid_versions=lambda *_args: {})
        self.real_tokens = DatabaseConcurrencyTokenService(reader, LocalDraftRegistry())
        self.real_tokens.load_bid("sql-db", "7")
        self.tokens = self.real_tokens

    def save(self, resource, before, after, status=MutationOutcomeStatus.COMMITTED):
        self.executor.status = status
        self.executor.resulting_versions = {resource: self.version(after)}
        self.assertEqual(self.sent_version(resource, before, before), before)
        self.executor.status = MutationOutcomeStatus.COMMITTED
        self.executor.resulting_versions = {}

    def test_a_captured_takeoff_version_follows_own_saves_and_no_others(self):
        self.use_real_tokens()
        takeoff = ResourceRef("takeoff", "41", 7)
        self.save(takeoff, 1, 2)
        self.save(takeoff, 2, 3)
        self.assertEqual(self.sent_version(takeoff, 1, 3), 3)
        self.assertEqual(self.sent_version(takeoff, 1, 4), 3)
        self.save(takeoff, 4, 5)
        self.assertEqual(self.sent_version(takeoff, 1, 5), 3)
        self.assertEqual(self.sent_version(takeoff, 4, 5), 5)

    def test_a_save_without_a_confirmed_commit_is_not_followed(self):
        for status in (
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.CONFLICT,
            MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
        ):
            with self.subTest(status=status):
                self.use_real_tokens()
                takeoff = ResourceRef("takeoff", "41", 7)
                self.save(takeoff, 1, 2, status)
                self.assertEqual(self.sent_version(takeoff, 1, 2), 1)

    def test_only_a_version_captured_for_a_takeoff_follows_own_saves(self):
        self.use_real_tokens()
        bid = ResourceRef("bid", "7", 7)
        self.save(bid, 1, 2)
        self.assertEqual(self.sent_version(bid, 1, 2), 1)
        takeoff = ResourceRef("takeoff", "41", 7)
        self.save(takeoff, 1, 2)
        self.assertEqual(self.sent_version(takeoff, 1, 2, checks_only_captured=True), 1)

    def test_the_list_a_placement_adds_to_is_no_own_save_of_that_list(self):
        self.use_real_tokens()
        page = ResourceRef("page", "20", 7)
        takeoffs = ResourceRef("takeoffs_collection", "7", 7)
        seen = {page: self.version(1), takeoffs: self.version(1)}
        self.real_tokens.apply_result("sql-db", seen)
        self.executor.resulting_versions = {
            page: self.version(3),
            takeoffs: self.version(3),
        }
        self.service()._execute_database_mutation(
            "sql-db",
            (page, takeoffs),
            lambda _recorder: True,
            mutation_type=CollaborationMutationType.TAKEOFF_PLACEMENT.value,
        )
        self.assertEqual(
            self.real_tokens.after_own_saves(
                "sql-db",
                tuple(ExpectedResourceVersion(*item) for item in seen.items()),
            ),
            (
                ExpectedResourceVersion(page, self.version(3)),
                ExpectedResourceVersion(takeoffs, self.version(1)),
            ),
        )

    def test_a_compared_write_checks_only_the_versions_it_was_given(self):
        collection = ResourceRef("layers_collection", "7", 7)
        layers = [ResourceRef("layer", uid, 7) for uid in ("41", "42")]
        self.tokens.expected = (
            ExpectedResourceVersion(collection, ConcurrencyToken(b"\x02" * 8)),
        )
        given = [
            ExpectedResourceVersion(layer, ConcurrencyToken(b"\x01" * 8))
            for layer in layers
        ]
        self.service()._execute_database_mutation(
            "sql-db",
            (collection,),
            lambda _recorder: True,
            guards=MutationGuards(
                captured_versions=tuple(reversed(given)), checks_only_captured=True
            ),
        )
        (request,) = self.executor.requests
        self.assertEqual(request.resources, (collection,))
        self.assertEqual(request.expected_versions, tuple(given))

    def test_a_placement_or_paste_sends_no_version_for_the_lists_it_adds_to(self):
        """2026-12-18: the second of two quick placements in one bid was
        refused as stale because both checked the bid's takeoff list. The
        list stays among the resources (it is still locked and checked for a
        holder or a deleted bid); only its version is not compared."""
        takeoffs = ResourceRef("takeoffs_collection", "7", 7)
        annotations = ResourceRef("annotations_collection", "7", 7)
        conditions = ResourceRef("conditions_collection", "7", 7)
        page = ResourceRef("page", "20", 7)
        condition = ResourceRef("condition", "10", 7)

        def version(resource, byte):
            return ExpectedResourceVersion(
                resource, ConcurrencyToken(bytes([byte]) * 8)
            )

        cases = (
            (
                CollaborationMutationType.TAKEOFF_PLACEMENT,
                (condition, page, takeoffs),
                (condition, page),
            ),
            (
                CollaborationMutationType.PLAN_ITEMS_PASTE,
                (annotations, conditions, page, takeoffs),
                (conditions, page),
            ),
            (
                CollaborationMutationType.PLAN_ITEMS_DELETE,
                (page, takeoffs),
                (page, takeoffs),
            ),
            (
                CollaborationMutationType.PROJECT_WRITE,
                (annotations, takeoffs),
                (annotations, takeoffs),
            ),
        )
        for mutation_type, resources, checked in cases:
            with self.subTest(mutation_type=mutation_type):
                self.executor.requests.clear()
                self.tokens.expected = tuple(
                    version(resource, index + 1)
                    for index, resource in enumerate(resources)
                )
                self.service()._execute_database_mutation(
                    "sql-db",
                    resources,
                    lambda _recorder: True,
                    operation_id=OPERATION_ID,
                    mutation_type=mutation_type.value,
                    guards=MutationGuards(captured_versions=(version(takeoffs, 9),)),
                )
                request = self.executor.requests[0]
                self.assertEqual(request.resources, resources)
                self.assertEqual(
                    tuple(item.resource for item in request.expected_versions),
                    checked,
                )

    def test_noncommitted_outcomes_never_advance_tokens_or_trigger_reload(self):
        for status in (
            MutationOutcomeStatus.REJECTED,
            MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
        ):
            with self.subTest(status=status):
                self.executor.status = status
                result = self.service()._execute_database_mutation(
                    "sql-db",
                    (ResourceRef("takeoff", "41", 7),),
                    self.forbidden_operation,
                )
                self.assertEqual(result.outcome_status, status)
                self.assertEqual(self.tokens.applied, [])
                self.assertEqual(self.events.published, [])
                self.assertEqual(self.reloads, [])

    def test_unexpected_write_exception_releases_scope_without_success_publication(
        self,
    ):
        resource = ResourceRef("condition", "41", 7)

        def fail(_recorder):
            raise _write_failed()

        service = self.service()
        with self.assertRaisesRegex(RuntimeError, "write failed"):
            service._execute_database_mutation("sql-db", (resource,), fail)
        self.assertEqual(self.executor.calls, 1)
        self.assertEqual(self.tokens.scope, [("enter", "sql-db"), ("exit", "sql-db")])
        self.assertEqual(self.tokens.applied, [])
        self.assertEqual(self.events.published, [])
        self.assertEqual(self.reloads, [])
        result = service._execute_database_mutation(
            "sql-db", (resource,), lambda _recorder: "retry accepted"
        )
        self.assertEqual(result.value, "retry accepted")
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.executor.calls, 2)
        self.assertEqual(
            self.tokens.scope, [("enter", "sql-db"), ("exit", "sql-db")] * 2
        )


class BaseWriteRefreshTests(unittest.TestCase):
    def test_reload_then_notify_preserves_targeted_projection_flags(self):
        events = _EventBus()
        calls = []

        def reload(path):
            self.assertEqual(events.published, [])
            calls.append(path)
            return True

        service = BaseWriteService(reload, events)
        self.assertTrue(
            service.reload_and_notify(
                "db.mdb",
                image_sources_unchanged=True,
                mesh_scene_unchanged=True,
                page_scale_uids=("7", "9"),
            )
        )
        self.assertEqual(calls, ["db.mdb"])
        self.assertEqual(
            events.published,
            [
                (
                    AppEvents.DATABASE_REFRESHED,
                    {
                        "file_path": "db.mdb",
                        "image_sources_unchanged": True,
                        "mesh_scene_unchanged": True,
                        "page_scale_uids": ("7", "9"),
                    },
                )
            ],
        )

    def test_failed_or_raising_reload_does_not_publish_success(self):
        for raises in (False, True):
            with self.subTest(raises=raises):
                events = _EventBus()
                calls = []

                def reload(path, *, calls=calls, raises=raises):
                    calls.append(path)
                    if raises:
                        raise _read_failed()
                    return False

                service = BaseWriteService(
                    reload, events, logging.getLogger("test.reload")
                )
                if raises:
                    with self.assertLogs("test.reload", level="WARNING") as logged:
                        self.assertIs(service.reload_and_notify("db.mdb"), False)
                        self.assertIs(service.reload_database("db.mdb"), False)
                    # What the driver says can hold a user's data.
                    self.assertNotIn("read failed", "\n".join(logged.output))
                    self.assertEqual(
                        [record.getMessage() for record in logged.records],
                        ["Failed to reload database: OSError"] * 2,
                    )
                else:
                    self.assertIs(service.reload_and_notify("db.mdb"), False)
                    self.assertIs(service.reload_database("db.mdb"), False)
                self.assertEqual(calls, ["db.mdb", "db.mdb"])
                self.assertEqual(events.published, [])

    def test_default_refresh_flags_request_a_full_projection(self):
        for notify in (
            lambda service: service.reload_and_notify("db.mdb"),
            lambda service: service.notify_database_refreshed("db.mdb"),
        ):
            events = _EventBus()
            notify(BaseWriteService(lambda _path: True, events))
            self.assertEqual(
                events.published,
                [
                    (
                        AppEvents.DATABASE_REFRESHED,
                        {
                            "file_path": "db.mdb",
                            "image_sources_unchanged": False,
                            "mesh_scene_unchanged": False,
                            "page_scale_uids": (),
                        },
                    )
                ],
            )

    def test_reload_failure_uses_module_logger_when_none_is_injected(self):
        service = BaseWriteService(lambda _path: False, _EventBus())

        def raising(_path):
            raise _read_failed()

        raising_service = BaseWriteService(raising, _EventBus())
        self.assertIs(
            service.logger,
            logging.getLogger("ost_visualizer.application.services.base_write_service"),
        )
        with self.assertLogs(
            "ost_visualizer.application.services.base_write_service", level="WARNING"
        ) as logged:
            self.assertIs(raising_service.reload_database("db.mdb"), False)
        self.assertIn("Failed to reload database: OSError", logged.output[0])


class MutationRequestConstructionTests(_BoundaryFixture):
    def _submit(self, resources, **options):
        self.service()._execute_database_mutation(
            "sql-db", resources, lambda _recorder: True, **options
        )
        return self.executor.requests[-1]

    def test_defaults_generate_distinct_operation_ids_and_content_hash(self):
        first, second = (
            ResourceRef("condition", "41", 7),
            ResourceRef("condition", "42", 7),
        )
        one = self._submit((first,))
        two = self._submit((first,))
        other_resources = self._submit((first, second))
        other_type = self._submit((first,), mutation_type="takeoff_placement")
        for request in (one, two, other_resources, other_type):
            self.assertEqual(
                str(uuid.UUID(request.operation_id, version=4)), request.operation_id
            )
            self.assertRegex(request.request_hash, r"^[0-9a-f]{64}$")
            self.assertEqual(request.session_id, SESSION_ID)
            self.assertFalse(request.block_bid_child_locks)
            self.assertFalse(request.block_bid_active_editors)
        self.assertEqual(one.mutation_type, "project_write")
        self.assertEqual(one.result_format_version, 1)
        self.assertEqual(other_type.mutation_type, "takeoff_placement")
        self.assertEqual(len({r.operation_id for r in (one, two, other_resources)}), 3)
        # The hash identifies the request content, not the attempt.
        self.assertEqual(one.request_hash, two.request_hash)
        self.assertEqual(
            len(
                {
                    one.request_hash,
                    other_resources.request_hash,
                    other_type.request_hash,
                }
            ),
            3,
        )
        self.assertEqual(
            one.request_hash,
            canonical_mutation_request_hash(
                {
                    "mutation_type": "project_write",
                    "resources": (first,),
                    "result_format_version": 1,
                }
            ),
        )

    def test_explicit_identity_is_forwarded_unchanged_to_executor_and_result(self):
        resource = ResourceRef("condition", "41", 7)
        result = self.service()._execute_database_mutation(
            "sql-db",
            (resource,),
            lambda _recorder: "value",
            operation_id=OPERATION_ID,
            request_hash="b" * 64,
            mutation_type="takeoff_placement",
            result_format_version=1,
        )
        request = self.executor.requests[0]
        self.assertEqual(
            (
                request.operation_id,
                request.request_hash,
                request.mutation_type,
                request.result_format_version,
            ),
            (OPERATION_ID, "b" * 64, "takeoff_placement", 1),
        )
        self.assertEqual(result.operation_id, OPERATION_ID)

    def test_versions_and_lock_tokens_are_requested_for_the_exact_database_and_resources(
        self,
    ):
        first = ResourceRef("condition", "41", 7)
        second = ResourceRef("condition", "42", 7)
        self.sessions.tokens = ("held",)
        self.sessions.retained_tokens = ("kept-1", "kept-2")
        request = self._submit((first, second))
        self.assertEqual(request.required_lock_tokens, ("held",))
        self.assertEqual(request.retained_lock_tokens, ("kept-1", "kept-2"))
        self.assertEqual(self.tokens.loaded, [("sql-db", (first, second))])
        self.assertEqual(self.tokens.expected_requests, [("sql-db", (first, second))])
        self.assertEqual(
            self.sessions.requests,
            [
                ("session", "sql-db"),
                ("locks", "sql-db", (first, second)),
                ("retained", "sql-db", (first, second)),
            ],
        )
