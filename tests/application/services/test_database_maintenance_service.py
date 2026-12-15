import threading
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import Mock

from ost_visualizer.application.dtos.file_dto import FileLoadResultDto
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_maintenance import (
    DatabaseMaintenanceError,
    DatabaseMaintenanceResult,
)
from ost_visualizer.application.services.database_maintenance_service import (
    DatabaseMaintenanceService,
    DatabaseMaintenanceTarget,
)
from ost_visualizer.domain.entities.file_state import normalize_path
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyData,
    HierarchyFileEntry,
)
from ost_visualizer.shared.texts import (
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACT_REPAIR_COMPLETED_SUCCESSFULLY,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACTION_COMPLETED_BUT_RELOAD_AND_UNLOAD,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACTION_COMPLETED_BUT_THE_RELOAD_FAILED,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_IS_ALREADY_RUNNING,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_SELECT_A_DATABASE_FIRST,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_THE_SELECTED_DATABASE_CHANGED_MAINTENANCE_WAS,
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_THE_SELECTED_DATABASE_CHANGED_START_MAINTENANCE,
)

UNEXPECTED_MAINTENANCE = (
    "An unexpected error stopped database maintenance. Please try again; if "
    "the problem continues, contact support."
)


def _probe_failed() -> OSError:
    return OSError("probe failed")


def _unload_exploded() -> RuntimeError:
    return RuntimeError("unload exploded")


def _release_failed() -> PermissionError:
    return PermissionError("release failed")


class _Prepared:
    def __init__(self, trace):
        self.trace = trace
        self.result = DatabaseMaintenanceResult(True, "committed")
        self.commit_error = None
        self.close_error = None

    def commit(self):
        self.trace.append("commit")
        if self.commit_error:
            raise self.commit_error
        return self.result

    def close(self):
        self.trace.append("close")
        if self.close_error:
            raise self.close_error


class _Backend:
    def __init__(self, trace):
        self.trace = trace
        self.identity = object()
        self.prepared = None
        self.reason = ""
        self.prepare_error = None
        self.compact_work = lambda _path: DatabaseMaintenanceResult(True, "compacted")

    def capture_target(self, locator):
        self.trace.append(("capture", locator))
        return self.identity

    def is_target_current(self, locator, identity):
        self.trace.append(("current", locator, identity))
        return identity is self.identity

    def release_target(self, locator, identity):
        self.trace.append(("release", locator, identity))

    def prepare(self, locator, identity):
        self.trace.append(("prepare", locator, identity))
        if self.prepare_error:
            raise self.prepare_error
        self.prepared = _Prepared(self.trace)
        return self.prepared

    def unavailable_reason(self, locator):
        self.trace.append(("available", locator))
        return self.reason

    def compact(self, locator):
        self.trace.append(("compact", locator))
        return self.compact_work(locator)


class _Files:
    def __init__(self, trace):
        self.trace = trace
        self.hierarchy = HierarchyData([HierarchyFileEntry("db.mdb")])
        self.data_service = self
        self.reload_result = FileLoadResultDto(True, "db.mdb")
        self.reload_error = None
        self.reload_hook = None
        self.unload_success = True

    def get_hierarchy(self):
        return self.hierarchy

    def reload_database(self, locator):
        self.trace.append(("reload", locator))
        if self.reload_hook:
            self.reload_hook()
        if self.reload_error:
            raise self.reload_error
        return self.reload_result

    def unload(self, locator):
        self.trace.append(("unload", locator))
        if self.unload_success:
            self.hierarchy.loaded_files[:] = [
                entry
                for entry in self.hierarchy.loaded_files
                if normalize_path(entry.file_path) != normalize_path(locator)
            ]
        return self.unload_success


class _Events:
    def __init__(self, trace):
        self.trace = trace
        self.events = []

    def publish(self, event_type, **payload):
        self.events.append(event_type(**payload))
        self.trace.append("event")


class _MaintenanceCase(unittest.TestCase):
    def setUp(self):
        self.trace = []
        self.backend = _Backend(self.trace)
        self.files = _Files(self.trace)
        self.events = _Events(self.trace)
        self.service = DatabaseMaintenanceService(self.backend, self.files, self.events)

    def _prepare(self):
        target = self.service.capture_target("db.mdb")
        return target, self.service.prepare(target)

    def _assert_retry_can_acquire(self):
        _target, prepared = self._prepare()
        self.service.discard(prepared)


class MaintenanceRefreshTests(_MaintenanceCase):
    def test_reentrant_compaction_rejects_duplicate_then_refreshes_exact_database(self):
        overlapping = []

        def compact(_locator):
            overlapping.append(self.service.compact("db.mdb"))
            return DatabaseMaintenanceResult(True, "done")

        self.backend.compact_work = compact
        self.assertEqual(
            self.service.compact(""),
            DatabaseMaintenanceResult(
                False, DATABASE_MAINTENANCE_SERVICE_MESSAGE_SELECT_A_DATABASE_FIRST
            ),
        )
        self.assertEqual(self.trace, [])
        self.assertEqual(
            self.service.compact("db.mdb"), DatabaseMaintenanceResult(True, "done")
        )
        self.assertEqual(
            overlapping,
            [
                DatabaseMaintenanceResult(
                    False,
                    DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_IS_ALREADY_RUNNING,
                )
            ],
        )
        self.assertEqual(self.trace, [("available", "db.mdb"), ("compact", "db.mdb")])
        self.assertEqual(
            self.service.refresh_loaded_database("db.mdb", self.files.unload),
            DatabaseMaintenanceResult(
                True,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACT_REPAIR_COMPLETED_SUCCESSFULLY,
            ),
        )
        self.assertEqual(self.trace[-2:], [("reload", "db.mdb"), "event"])
        self.assertEqual(
            self.events.events, [AppEvents.DATABASE_REFRESHED(file_path="db.mdb")]
        )

    def test_unavailable_and_failed_compaction_release_lock_for_retry(self):
        self.backend.reason = "database is read-only"
        self.assertEqual(
            self.service.compact("db.mdb"),
            DatabaseMaintenanceResult(False, "database is read-only"),
        )
        self.assertEqual(self.trace, [("available", "db.mdb")])
        self.backend.reason = ""
        locked = PermissionError(13, "sharing violation")
        locked.winerror = 32
        for error, expected in (
            (OSError("locked file"), UNEXPECTED_MAINTENANCE),
            (RuntimeError(), UNEXPECTED_MAINTENANCE),
            (KeyError("MSysObjects"), UNEXPECTED_MAINTENANCE),
            (RuntimeError("Close On-Screen Takeoff first."), UNEXPECTED_MAINTENANCE),
            (
                DatabaseMaintenanceError("Close On-Screen Takeoff first."),
                "Close On-Screen Takeoff first.",
            ),
            (
                locked,
                (
                    "Database maintenance failed. The file is open in another program. "
                    "Close it there and try again."
                ),
            ),
        ):
            with self.subTest(error=error):

                def fail(_locator, *, error=error):
                    raise error

                self.backend.compact_work = fail
                with self.assertLogs(
                    "ost_visualizer.application.services.database_maintenance_service",
                    level="WARNING",
                ) as logs:
                    result = self.service.compact("db.mdb")
                self.assertEqual(result, DatabaseMaintenanceResult(False, expected))
                self.assertIsNotNone(logs.records[0].exc_info)
        self.backend.compact_work = lambda _locator: DatabaseMaintenanceResult(
            True, "retry"
        )
        self.assertEqual(
            self.service.compact("db.mdb"), DatabaseMaintenanceResult(True, "retry")
        )
        self.assertEqual(self.events.events, [])


class MaintenanceServiceOwnershipTests(_MaintenanceCase):
    def test_maintenance_exclusion_covers_authoritative_reload(self):
        target, staged = self._prepare()

        def reload_hook():
            with self.assertRaisesRegex(DatabaseMaintenanceError, "already running"):
                self.service.prepare(target)

        self.files.reload_hook = reload_hook
        self.trace.clear()
        self.assertEqual(
            self.service.finish(target, staged, self.files.unload),
            DatabaseMaintenanceResult(
                True,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACT_REPAIR_COMPLETED_SUCCESSFULLY,
            ),
        )
        self.assertEqual(
            self.trace,
            [
                ("current", "db.mdb", target.source_identity),
                "commit",
                "close",
                ("reload", "db.mdb"),
                "event",
            ],
        )
        self.assertEqual(
            self.events.events, [AppEvents.DATABASE_REFRESHED(file_path="db.mdb")]
        )
        self._assert_retry_can_acquire()

    def test_refresh_uses_loaded_owner_path_for_case_equivalent_target(self):
        owner = HierarchyFileEntry("C:/Data/Project.mdb")
        self.files.hierarchy.loaded_files = [owner]
        self.assertEqual(
            self.service.refresh_loaded_database(
                "c:/data/project.mdb", self.files.unload
            ),
            DatabaseMaintenanceResult(
                True,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACT_REPAIR_COMPLETED_SUCCESSFULLY,
            ),
        )
        self.assertEqual(self.trace, [("reload", owner.file_path), "event"])
        self.assertEqual(
            self.events.events,
            [AppEvents.DATABASE_REFRESHED(file_path=owner.file_path)],
        )

    def test_reload_failure_clears_old_authoritative_projection(self):
        self.files.reload_result = FileLoadResultDto(False, error_message="read failed")
        result = self.service.refresh_loaded_database("db.mdb", self.files.unload)
        self.assertEqual(
            result,
            DatabaseMaintenanceResult(
                False,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACTION_COMPLETED_BUT_THE_RELOAD_FAILED,
            ),
        )
        self.assertEqual(self.files.hierarchy.loaded_files, [])
        self.assertEqual(self.trace, [("reload", "db.mdb"), ("unload", "db.mdb")])
        self.assertEqual(self.events.events, [])

    def test_reload_exception_and_failed_unload_report_recovery_without_success_event(
        self,
    ):
        self.files.reload_error = OSError("read failed")
        self.files.unload_success = False
        owner = self.files.hierarchy.loaded_files[0]
        self.assertEqual(
            self.service.refresh_loaded_database("db.mdb", self.files.unload),
            DatabaseMaintenanceResult(
                False,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACTION_COMPLETED_BUT_RELOAD_AND_UNLOAD,
            ),
        )
        self.assertIs(self.files.hierarchy.loaded_files[0], owner)
        self.assertEqual(self.trace, [("reload", "db.mdb"), ("unload", "db.mdb")])
        self.assertEqual(self.events.events, [])

    def test_unloaded_database_does_not_reload_another_owner_or_publish(self):
        owner = self.files.hierarchy.loaded_files[0]
        self.assertEqual(
            self.service.refresh_loaded_database("other.mdb", self.files.unload),
            DatabaseMaintenanceResult(
                True,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_COMPACT_REPAIR_COMPLETED_SUCCESSFULLY,
            ),
        )
        self.assertEqual(self.trace, [])
        self.assertIs(self.files.hierarchy.loaded_files[0], owner)

    def test_captured_source_and_loaded_owner_are_both_exact_lifetimes(self):
        for replace_owner in (False, True):
            with self.subTest(replace_owner=replace_owner):
                target = self.service.capture_target("db.mdb")
                self.assertIs(target.loaded_owner, self.files.hierarchy.loaded_files[0])
                self.assertIs(target.source_identity, self.backend.identity)
                self.assertTrue(self.service.is_target_current(target))
                if replace_owner:
                    self.files.hierarchy.loaded_files[0] = HierarchyFileEntry("db.mdb")
                else:
                    self.backend.identity = object()
                self.assertFalse(self.service.is_target_current(target))
                self.trace.clear()
                with self.assertRaisesRegex(
                    DatabaseMaintenanceError, "selected database changed"
                ):
                    self.service.prepare(target)
                self.assertEqual(
                    self.trace[-1], ("release", "db.mdb", target.source_identity)
                )
                self.assertNotIn("commit", self.trace)
                self._assert_retry_can_acquire()

    def test_prepare_failure_releases_source_and_lock(self):
        target = self.service.capture_target("db.mdb")
        self.backend.prepare_error = OSError("stage failed")
        with self.assertRaisesRegex(OSError, "stage failed"):
            self.service.prepare(target)
        self.assertEqual(self.trace[-1], ("release", "db.mdb", target.source_identity))
        self.backend.prepare_error = None
        self._assert_retry_can_acquire()

    def test_stale_finish_closes_without_commit_or_refresh(self):
        target, staged = self._prepare()
        self.files.hierarchy.loaded_files[0] = HierarchyFileEntry("db.mdb")
        self.trace.clear()
        self.assertEqual(
            self.service.finish(target, staged, self.files.unload),
            DatabaseMaintenanceResult(
                False,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_THE_SELECTED_DATABASE_CHANGED_MAINTENANCE_WAS,
            ),
        )
        self.assertEqual(self.trace, ["close"])
        self.assertEqual(self.events.events, [])
        self._assert_retry_can_acquire()

    def test_failed_commit_closes_without_refresh_and_allows_retry(self):
        for raised in (False, True):
            with self.subTest(raised=raised):
                target, staged = self._prepare()
                staged.result = DatabaseMaintenanceResult(False, "commit rejected")
                staged.commit_error = OSError("commit failed") if raised else None
                self.trace.clear()
                expected = DatabaseMaintenanceResult(
                    False, UNEXPECTED_MAINTENANCE if raised else "commit rejected"
                )
                self.assertEqual(
                    self.service.finish(target, staged, self.files.unload), expected
                )
                self.assertEqual(
                    self.trace,
                    [("current", "db.mdb", target.source_identity), "commit", "close"],
                )
                self.assertEqual(self.events.events, [])
                self._assert_retry_can_acquire()

    def test_close_failure_after_commit_still_refreshes_then_reports_cleanup_failure(
        self,
    ):
        target, staged = self._prepare()
        staged.close_error = OSError("temporary file busy")
        self.trace.clear()
        self.assertEqual(
            self.service.finish(target, staged, self.files.unload),
            DatabaseMaintenanceResult(
                False,
                "Compact/Repair completed successfully. Some temporary files could not "
                "be removed.",
            ),
        )
        self.assertEqual(
            self.trace,
            [
                ("current", "db.mdb", target.source_identity),
                "commit",
                "close",
                ("reload", "db.mdb"),
                "event",
            ],
        )
        self.assertEqual(
            self.events.events, [AppEvents.DATABASE_REFRESHED(file_path="db.mdb")]
        )
        staged.close_error = None
        self._assert_retry_can_acquire()

    def test_discard_closes_without_commit_and_releases_lock_even_if_close_fails(self):
        for raised in (False, True):
            with self.subTest(raised=raised):
                _target, staged = self._prepare()
                staged.close_error = OSError("cleanup failed") if raised else None
                self.trace.clear()
                if raised:
                    with self.assertRaisesRegex(OSError, "cleanup failed"):
                        self.service.discard(staged)
                else:
                    self.service.discard(staged)
                self.assertEqual(self.trace, ["close"])
                self.assertEqual(self.events.events, [])
                staged.close_error = None
                self._assert_retry_can_acquire()


class MaintenanceBoundaryTests(_MaintenanceCase):
    def test_prepare_hands_the_captured_identity_to_the_backend_in_order(self):
        target = self.service.capture_target("db.mdb")
        self.assertEqual(self.trace, [("capture", "db.mdb")])
        staged = self.service.prepare(target)
        self.assertIs(staged, self.backend.prepared)
        self.assertEqual(
            self.trace,
            [
                ("capture", "db.mdb"),
                ("current", "db.mdb", self.backend.identity),
                ("prepare", "db.mdb", self.backend.identity),
            ],
        )
        self.service.discard(staged)
        self.service.release_target(target)
        self.assertEqual(
            self.trace[-2:], ["close", ("release", "db.mdb", self.backend.identity)]
        )
        with self.assertRaises(FrozenInstanceError):
            target.locator = "other.mdb"
        with self.assertRaises(FrozenInstanceError):
            target.source_identity = object()

    def test_failed_source_release_and_interrupts_still_free_the_exclusion_lock(self):
        class Interrupted(BaseException):
            pass

        target = self.service.capture_target("db.mdb")
        for prepare_error in (OSError("stage failed"), Interrupted()):
            with self.subTest(error=type(prepare_error).__name__):
                self.backend.prepare_error = prepare_error
                original_release = self.backend.release_target

                def failing_release(
                    locator, identity, *, original_release=original_release
                ):
                    original_release(locator, identity)
                    raise _release_failed()

                self.backend.release_target = failing_release
                with self.assertRaises(PermissionError):
                    self.service.prepare(target)
                self.backend.release_target = original_release
                self.backend.prepare_error = None
                self._assert_retry_can_acquire()
        self.backend.prepare_error = Interrupted()
        with self.assertRaises(Interrupted):
            self.service.prepare(target)
        self.assertEqual(self.trace[-1], ("release", "db.mdb", target.source_identity))
        self.backend.prepare_error = None
        self._assert_retry_can_acquire()

    def test_failed_commit_and_failed_cleanup_report_both_without_refreshing(self):
        target, staged = self._prepare()
        staged.result = DatabaseMaintenanceResult(False, "commit rejected")
        staged.close_error = OSError("temporary file busy")
        self.trace.clear()
        self.assertEqual(
            self.service.finish(target, staged, self.files.unload),
            DatabaseMaintenanceResult(
                False,
                "commit rejected Some temporary files could not be removed.",
            ),
        )
        self.assertEqual(
            self.trace,
            [("current", "db.mdb", target.source_identity), "commit", "close"],
        )
        self.assertEqual(self.events.events, [])
        staged.close_error = None
        self._assert_retry_can_acquire()

    def test_target_probe_failure_cancels_without_commit_and_releases_exclusion(self):
        target, staged = self._prepare()

        def failing_probe(_locator, _identity):
            raise _probe_failed()

        self.backend.is_target_current = failing_probe
        self.trace.clear()
        self.assertEqual(
            self.service.finish(target, staged, self.files.unload),
            DatabaseMaintenanceResult(False, UNEXPECTED_MAINTENANCE),
        )
        self.assertEqual(self.trace, ["close"])
        self.assertEqual(self.events.events, [])
        self.backend.is_target_current = lambda _locator, identity: (
            identity is self.backend.identity
        )
        self._assert_retry_can_acquire()

    def test_unload_failure_propagates_but_the_exclusion_lock_is_released(self):
        target, staged = self._prepare()
        self.files.reload_error = OSError("read failed")

        def exploding_unload(_locator):
            raise _unload_exploded()

        with self.assertRaisesRegex(RuntimeError, "unload exploded"):
            self.service.finish(target, staged, exploding_unload)
        self.assertEqual(self.events.events, [])
        self.files.reload_error = None
        self._assert_retry_can_acquire()

    def test_concurrent_maintenance_from_another_thread_is_rejected_without_blocking(
        self,
    ):
        outcomes = {}

        def from_other_thread(name, action):
            def run():
                try:
                    outcomes[name] = action()
                except DatabaseMaintenanceError as exc:
                    outcomes[name] = exc

            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            worker.join(2.0)
            self.assertFalse(worker.is_alive(), f"{name} blocked on the exclusion lock")

        def compact(_locator):
            from_other_thread("compact", lambda: self.service.compact("db.mdb"))
            from_other_thread(
                "prepare",
                lambda: self.service.prepare(self.service.capture_target("db.mdb")),
            )
            return DatabaseMaintenanceResult(True, "done")

        self.backend.compact_work = compact
        self.assertEqual(
            self.service.compact("db.mdb"), DatabaseMaintenanceResult(True, "done")
        )
        self.assertEqual(
            outcomes["compact"],
            DatabaseMaintenanceResult(
                False,
                DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_IS_ALREADY_RUNNING,
            ),
        )
        self.assertIsInstance(outcomes["prepare"], DatabaseMaintenanceError)
        self.assertEqual(
            str(outcomes["prepare"]),
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_IS_ALREADY_RUNNING,
        )
        self._assert_retry_can_acquire()


DEVELOPER_DETAIL = (
    "The shared MDB connection is unusable after a cursor cleanup failed, a "
    "connection error or a failed health probe; it is closed when the outermost "
    "lease ends"
)
SERVICE_LOGGER = "ost_visualizer.application.services.database_maintenance_service"


class MaintenanceFailureTextTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.unavailable_reason.return_value = ""
        self.backend.is_target_current.return_value = True
        files = Mock()
        files.data_service.get_hierarchy.return_value.loaded_files = []
        self.service = DatabaseMaintenanceService(self.backend, files, Mock())
        self.target = DatabaseMaintenanceTarget("C:/db.mdb", object(), None)

    def assert_logged_once_with_detail(self, logs):
        self.assertEqual(len(logs.records), 1)
        record = logs.records[0]
        self.assertIsNotNone(record.exc_info)
        self.assertIn(DEVELOPER_DETAIL, record.getMessage())

    def finish_with_commit_error(self, error):
        prepared = Mock()
        prepared.commit.side_effect = error
        self.service._operation_lock.acquire()
        return self.service.finish(self.target, prepared, lambda _locator: True)

    def test_a_maintenance_error_in_compaction_shows_its_text_and_frees_the_lock(self):
        self.backend.compact.side_effect = DatabaseMaintenanceError(
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_SELECT_A_DATABASE_FIRST
        )
        with self.assertLogs(SERVICE_LOGGER, "WARNING") as logs:
            result = self.service.compact("C:/db.mdb")
        self.assertEqual(
            result,
            DatabaseMaintenanceResult(
                False, DATABASE_MAINTENANCE_SERVICE_MESSAGE_SELECT_A_DATABASE_FIRST
            ),
        )
        self.assertEqual(len(logs.records), 1)
        self.assertIsNotNone(logs.records[0].exc_info)
        self.assertTrue(self.service._operation_lock.acquire(blocking=False))
        self.service._operation_lock.release()

    def test_a_maintenance_error_while_closing_the_work_is_a_cleanup_failure(self):
        prepared = Mock()
        prepared.commit.return_value = DatabaseMaintenanceResult(True, "committed")
        prepared.close.side_effect = DatabaseMaintenanceError("Close refused.")
        self.service._operation_lock.acquire()
        with self.assertLogs(SERVICE_LOGGER, "WARNING"):
            result = self.service.finish(self.target, prepared, lambda _locator: True)
        self.assertFalse(result.success)
        self.assertTrue(self.service._operation_lock.acquire(blocking=False))
        self.service._operation_lock.release()

    def test_a_developer_error_in_compaction_shows_the_generic_text(self):
        self.backend.compact.side_effect = RuntimeError(DEVELOPER_DETAIL)
        with self.assertLogs(SERVICE_LOGGER, "WARNING") as logs:
            result = self.service.compact("C:/db.mdb")
        self.assertEqual(
            result, DatabaseMaintenanceResult(False, UNEXPECTED_MAINTENANCE)
        )
        self.assert_logged_once_with_detail(logs)

    def test_a_developer_error_in_the_commit_shows_the_generic_text(self):
        with self.assertLogs(SERVICE_LOGGER, "WARNING") as logs:
            result = self.finish_with_commit_error(RuntimeError(DEVELOPER_DETAIL))
        self.assertEqual(
            result, DatabaseMaintenanceResult(False, UNEXPECTED_MAINTENANCE)
        )
        self.assert_logged_once_with_detail(logs)

    def test_a_maintenance_error_in_the_commit_shows_its_text(self):
        with self.assertLogs(SERVICE_LOGGER, "WARNING"):
            result = self.finish_with_commit_error(
                DatabaseMaintenanceError(
                    DATABASE_MAINTENANCE_SERVICE_MESSAGE_SELECT_A_DATABASE_FIRST
                )
            )
        self.assertEqual(
            result,
            DatabaseMaintenanceResult(
                False, DATABASE_MAINTENANCE_SERVICE_MESSAGE_SELECT_A_DATABASE_FIRST
            ),
        )

    def test_refusals_of_prepare_are_maintenance_errors(self):
        self.service._operation_lock.acquire()
        with self.assertRaises(DatabaseMaintenanceError) as busy:
            self.service.prepare(self.target)
        self.assertEqual(
            str(busy.exception),
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_IS_ALREADY_RUNNING,
        )
        self.service._operation_lock.release()
        self.backend.is_target_current.return_value = False
        with self.assertRaises(DatabaseMaintenanceError) as changed:
            self.service.prepare(self.target)
        self.assertEqual(
            str(changed.exception),
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_THE_SELECTED_DATABASE_CHANGED_START_MAINTENANCE,
        )
