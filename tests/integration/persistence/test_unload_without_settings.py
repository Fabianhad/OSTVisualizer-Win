"""Unloading a file whose page or layer setting cannot be saved (owner answers 245, 262),
or whose changes wait for a reload of the database (owner answer 69): the real file
handler, delayed saves, close guard and SQL coordinator."""

import json
import os
import tempfile
import threading
import unittest
from contextlib import nullcontext
from functools import partial
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    SynchronizationState,
)
from ost_visualizer.domain.aggregates.file_state_aggregate import FileStateAggregate
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.entities.file_state import FileEntry, FileState
from ost_visualizer.infrastructure.persistence.repositories import json_repository_base
from ost_visualizer.infrastructure.persistence.repositories.json_file_state_repository import (
    JsonFileStateRepository,
)
from ost_visualizer.presentation.handlers import file_operation_handler
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from ost_visualizer.presentation.managers.waiting_changes_close_guard import (
    WaitingChangesCloseGuard,
)
from tests.application.services import (
    test_sql_collaboration_coordinator as sql_coordinator,
)
from tests.helpers.file_in_use import SHARE_NOTHING, SHARE_READING, OtherProgram
from tests.helpers.workspace_state import make_workspace_state_model
from tests.presentation.managers.deferred_persistence_support import (
    FakeProjectWriteService,
)


class UnloadWithoutSettingsTests(sql_coordinator._SecondPassBase):
    def setUp(self):
        super().setUp()
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.coordinator, self.runtime = self.ready_coordinator()
        self.service = FakeProjectWriteService()
        self.saves = DeferredPersistenceManager(
            self.service, SimpleNamespace(uses_sql_workspace=lambda _path: False)
        )
        self.addCleanup(delete, self.saves)
        self.guard = WaitingChangesCloseGuard(self.coordinator, self.saves)
        self.addCleanup(delete, self.guard)
        self.access = FileEntry("Tower.mdb")
        self.sql = FileEntry.for_descriptor(
            self.coordinator._registry.resolve(self.runtime.database_id)
        )
        self.state = SimpleNamespace(
            file_entries=[self.access, self.sql],
            update_entries=lambda entries: setattr(
                self.state, "file_entries", list(entries)
            ),
        )
        self.state.take_back = self.state.update_entries
        self.unloaded, self.warnings, self.asked, self.shown = [], [], [], []
        self.answer = "Unload Anyway"
        self.unloads = True
        self.while_asking = lambda: None
        self.handler = file_operation_handler.FileOperationHandler(
            None,
            None,
            self.coordinator._event_bus,
            self.state,
            file_operation_handler.FileOperationHandlerServices(
                cleanup_deleted_files_use_case=None,
                file_loading_service=SimpleNamespace(is_loaded=lambda _path: True),
                working_directory_service=None,
                unload_file_fn=self.unload_file,
                deferred_persistence_manager=self.saves,
                ui_access_manager=None,
                sql_collaboration_coordinator=self.coordinator,
                close_guard=self.guard,
            ),
            make_workspace_state_model(),
        )

        def press(box):
            self.asked.append(box.text())
            self.while_asking()
            self.box = (
                sorted(button.text() for button in box.buttons()),
                box.defaultButton().text(),
                box.escapeButton().text(),
            )
            [button] = [b for b in box.buttons() if b.text() == self.answer]
            button.click()

        for target, name, value in (
            (QtWidgets.QMessageBox, "exec", press),
            (
                file_operation_handler,
                "show_warning",
                lambda _parent, _title, message, *_error: self.warnings.append(message),
            ),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def unload_file(self, path):
        if self.unloads:
            self.unloaded.append(path)
            self.coordinator._on_file_unloaded(path)
            for thread in threading.enumerate():
                if thread.name.startswith("SqlCollaborationDrain-"):
                    thread.join(5)
        return self.unloads

    def invert_a_page(self, entry):
        self.saves.schedule_page_invert(
            entry.runtime_locator,
            "p1",
            True,
            restore_authoritative=lambda: self.shown.append("stored page"),
        )
        self.saves.schedule_page_view_state(
            entry.runtime_locator, "b1", "p1", 1.0, 2.0, 3.0
        )

    def file_goes_away(self, entry):
        self.invert_a_page(entry)
        if entry is self.access:
            self.service.fail_methods.add("save_page_invert")
        else:
            self.coordinator._keep_queued_writes(self.runtime)
            self.saves.hold_file(entry.runtime_locator)

    def unload(self, entry):
        self.handler.unload_file_path(entry.runtime_locator)

    def uncheck(self, *entries):
        before = self.state.file_entries
        self.state.file_entries = [
            entry.with_checked(entry not in entries) for entry in before
        ]
        self.handler._prepare_open_files_changes(
            list(self.state.file_entries),
            {entry.database_id: entry for entry in before},
            before,
            set(),
        )

    def for_each_file_and_way(self, check, files=("access", "sql")):
        for name in files:
            for way in ("unload", "uncheck"):
                with self.subTest(name, way=way):
                    self.setUp()
                    check(getattr(self, name), getattr(self, way))

    def checked(self, entry):
        [stored] = [
            stored
            for stored in self.state.file_entries
            if stored.database_id == entry.database_id
        ]
        return stored.is_checked

    def queue(self, label):
        self.coordinator.queue_request(
            sql_coordinator._placement_request(self.runtime.database_id, label),
            lambda: sql_coordinator._committed_execution("501"),
            self.results.append,
        )

    def reload_is_needed(self, *labels, setting=False):
        """The changes with these labels, and a setting, wait for a reload."""
        self.results = []
        for label in labels:
            self.queue(label)
        if setting:
            self.invert_a_page(self.sql)
        self.saves.hold_file(self.sql.runtime_locator)
        self.coordinator._request_committed_projection_recovery(
            self.runtime.database_id, "The change could not be shown."
        )
        self.coordinator._settle_recovery_request(self.runtime)
        self.assertEqual(self.sql_state(), SynchronizationState.RECONCILIATION_REQUIRED)

    def sql_state(self):
        return self.coordinator.status(self.runtime.database_id).state

    def waiting(self):
        return (
            self.coordinator.writes_waiting_for_reconnect(),
            self.saves.waiting_settings(self.sql.runtime_locator),
        )

    def drained(self):
        ends = []
        self.coordinator.drain_database_mutations_async(
            self.runtime.database_id, lambda *end: ends.append(end)
        )
        return ends

    def assert_kept_open(self, waiting):
        self.assertEqual((self.unloaded, self.warnings), ([], []))
        self.assertTrue(self.checked(self.sql))
        self.assertFalse(self.handler._file_operation_pending)
        self.assertEqual(self.waiting(), waiting)
        self.assertEqual((self.results, self.saves.lost_settings()), ([], 0))

    def test_a_needed_reload_is_named_and_offered_before_the_unload(self):
        name = self.sql.descriptor.display_name
        for labels, setting, question in (
            (
                ("a",),
                False,
                (
                    f"1 change of {name} is waiting to be saved because the database must "
                    "be reloaded first.\n\nReload keeps it open, reloads the database and "
                    "then saves the change. Unload Anyway unloads it now and the change is "
                    "not saved."
                ),
            ),
            (
                ("a", "b"),
                True,
                (
                    f"4 changes of {name} are waiting to be saved because the database "
                    "must be reloaded first.\n\nReload keeps it open, reloads the database "
                    "and then saves the changes. Unload Anyway unloads it now and the "
                    "changes are not saved."
                ),
            ),
        ):
            for answer, state in (
                ("Reload", SynchronizationState.CONNECTING),
                ("Cancel", SynchronizationState.RECONCILIATION_REQUIRED),
            ):

                def check(
                    entry,
                    leave,
                    labels=labels,
                    setting=setting,
                    question=question,
                    answer=answer,
                    state=state,
                ):
                    self.reload_is_needed(*labels, setting=setting)
                    self.answer = answer
                    leave(entry)
                    self.assertEqual(self.asked, [question])
                    self.assertEqual(
                        self.box,
                        (["Cancel", "Reload", "Unload Anyway"], "Reload", "Cancel"),
                    )
                    self.assertEqual(self.sql_state(), state)
                    self.assert_kept_open((len(labels), int(setting)))
                    self.assertTrue(self.saves.holds_file(entry.runtime_locator))

                with self.subTest(answer=answer, changes=len(labels)):
                    self.for_each_file_and_way(check, files=("sql",))

    def test_unload_anyway_gives_up_the_changes_that_wait_for_a_reload(self):
        def check(entry, leave):
            self.reload_is_needed("a", "b", setting=True)
            with self.assertLogs("ost_visualizer", "WARNING") as logged:
                leave(entry)
            self.assertIn(
                "Unloading with 4 changes not saved: the database was not reloaded",
                "\n".join(logged.output),
            )
            self.assertEqual(len(self.asked), 1)
            self.assertEqual(self.unloaded, [entry.runtime_locator])
            self.assertFalse(self.checked(entry))
            self.assertFalse(self.handler._file_operation_pending)
            self.assertEqual((self.warnings, self.waiting()), ([], (0, 0)))
            self.assertEqual(self.shown, ["stored page"])
            self.assertEqual(self.sql_state(), SynchronizationState.STOPPED)
            self.coordinator._reset_session(self.runtime)
            self.assertEqual(
                [result.outcome_status for result in self.results],
                [MutationOutcomeStatus.CANCELLED_BEFORE_START] * 2,
            )
            self.assertEqual(self.drained(), [(True, "")])

        self.for_each_file_and_way(check, files=("sql",))

    def test_an_unload_anyway_that_fails_keeps_the_changes_waiting(self):
        self.reload_is_needed("a", setting=True)
        self.state.update_entries = Mock(side_effect=OSError("disk full"))
        self.unload(self.sql)
        self.assertEqual(len(self.warnings), 1)
        self.warnings.clear()
        self.assert_kept_open((1, 1))
        self.answer = "Cancel"
        self.unload(self.sql)
        self.assertEqual(len(self.asked), 2)
        self.assert_kept_open((1, 1))

    def test_a_refused_unload_anyway_keeps_the_changes_waiting(self):
        def check(entry, leave):
            self.reload_is_needed("a", setting=True)
            self.unloads = False
            leave(entry)
            self.assertEqual((len(self.asked), len(self.warnings)), (1, 1))
            self.warnings.clear()
            self.assert_kept_open((1, 1))

        self.for_each_file_and_way(check, files=("sql",))

    def test_a_change_made_after_the_answer_is_not_given_up(self):
        other = FileEntry.for_descriptor(
            DatabaseDescriptor.for_sql_server(
                SqlServerDatabaseLocation(server="s2", database="SECOND"),
                schema_version=1,
            )
        )
        self.coordinator._registry.register(other.descriptor)
        self.state.file_entries.append(other)
        self.reload_is_needed("asked")
        ends = []
        with patch.object(
            self.coordinator,
            "drain_database_mutations_async",
            lambda _database_id, callback: ends.append(callback),
        ):
            self.uncheck(self.sql, other)
        self.assertEqual((len(self.asked), self.unloaded), (1, []))
        self.assertTrue(self.coordinator.request_reload(self.runtime.database_id))
        self.coordinator._settle_recovery_request(self.runtime)
        self.queue("later")
        self.assertEqual(self.waiting(), (2, 0))
        [end] = ends
        end(True, "")
        self.assertCountEqual(
            self.unloaded, [self.sql.runtime_locator, other.runtime_locator]
        )
        self.coordinator._reset_session(self.runtime)
        self.assertEqual(len(self.results), 2)
        [(saved, message)] = self.drained()
        self.assertFalse(saved)
        self.assertIn("1 change was not saved (placement).", message)

    def test_changes_nobody_was_asked_about_are_not_given_up(self):
        def show_state(state):
            self.coordinator._capabilities.set_collaboration_state(
                self.runtime.database_id, state
            )

        def needed_again(_path):
            show_state(SynchronizationState.RECONCILIATION_REQUIRED)
            return True

        for answered_before in (False, True):

            def check(entry, leave, answered_before=answered_before):
                self.reload_is_needed("a")
                if answered_before:
                    with patch.object(
                        self.state, "update_entries", side_effect=OSError("disk full")
                    ):
                        self.unload(entry)
                    self.assertEqual((len(self.asked), len(self.warnings)), (1, 1))
                show_state(SynchronizationState.CONNECTING)
                with patch.object(self.saves, "flush_for_file", needed_again):
                    leave(entry)
                self.assertEqual(len(self.asked), int(answered_before))
                self.assertEqual((self.unloaded, self.waiting()), ([], (1, 0)))
                self.assertTrue(self.handler._file_operation_pending)

            with self.subTest(answered_before=answered_before):
                self.for_each_file_and_way(check, files=("sql",))

    def test_changes_are_saved_when_the_reload_ran_while_asking(self):
        def check(entry, leave):
            self.reload_is_needed("a")

            def reloaded():
                self.coordinator.request_reload(self.runtime.database_id)

            self.while_asking = reloaded
            leave(entry)
            self.assertEqual(len(self.asked), 1)
            self.assertEqual((self.unloaded, self.warnings), ([], []))
            self.assertEqual(self.waiting(), (1, 0))
            self.assertTrue(self.handler._file_operation_pending)

        self.for_each_file_and_way(check, files=("sql",))

    def test_a_needed_reload_with_nothing_to_save_does_not_stop_the_unload(self):
        def check(entry, leave):
            self.reload_is_needed()
            leave(entry)
            self.assertEqual((self.asked, self.warnings), ([], []))
            self.assertEqual(self.unloaded, [entry.runtime_locator])

        self.for_each_file_and_way(check, files=("sql",))

    def test_unload_anyway_loses_the_setting_and_logs_its_kind(self):
        def check(entry, leave):
            self.file_goes_away(entry)
            with self.assertLogs("ost_visualizer", "WARNING") as logged:
                leave(entry)
            [question] = self.asked
            self.assertIn(
                f"1 setting of {entry.descriptor.display_name} could not be saved.",
                question,
            )
            [lost] = [line for line in logged.output if "gave up a waiting" in line]
            self.assertIn("page invert", lost)
            self.assertNotIn("True", lost)
            self.assertEqual(self.unloaded, [entry.runtime_locator])
            self.assertFalse(self.checked(entry))
            self.assertEqual(self.saves.pending_count, 0)
            self.assertEqual(self.shown[:1], ["stored page"])
            self.assertEqual(self.warnings, [])
            self.reconnect(entry)
            self.invert_a_page(entry)
            self.assert_saved_by_the_timer(entry)

        self.for_each_file_and_way(check)

    def test_cancel_keeps_the_file_open_and_its_setting_waiting(self):
        def check(entry, leave):
            self.file_goes_away(entry)
            self.answer = "Cancel"
            leave(entry)
            self.assertEqual(len(self.asked), 1)
            self.assertEqual(self.unloaded, [])
            self.assertTrue(self.checked(entry))
            self.assertEqual(self.saves.waiting_settings(entry.runtime_locator), 1)
            self.assertEqual(self.warnings, [])
            self.assertFalse(self.handler._file_operation_pending)
            self.service.fail_methods.clear()
            self.service.calls.clear()
            self.saves.release_file(entry.runtime_locator)
            self.assertTrue(self.saves.flush())
            self.assertIn(
                ("page_invert", entry.runtime_locator, "p1", True), self.service.calls
            )

        self.for_each_file_and_way(check)

    def test_a_setting_that_can_be_saved_is_saved_without_a_question(self):
        def check(entry, leave):
            self.invert_a_page(entry)
            leave(entry)
            self.assertEqual((self.asked, self.warnings), ([], []))
            self.assertIn(
                ("page_invert", entry.runtime_locator, "p1", True), self.service.calls
            )
            self.assertEqual(self.unloaded, [entry.runtime_locator])

        self.for_each_file_and_way(check)

    def test_each_unchecked_file_is_asked_about_by_its_own_name(self):
        self.file_goes_away(self.access)
        self.file_goes_away(self.sql)
        self.uncheck(self.access, self.sql)
        self.assertEqual(len(self.asked), 2)
        for entry in (self.access, self.sql):
            self.assertEqual(
                sum(
                    f"1 setting of {entry.descriptor.display_name} could" in question
                    for question in self.asked
                ),
                1,
            )
        self.assertCountEqual(
            self.unloaded, [self.access.runtime_locator, self.sql.runtime_locator]
        )

    def test_a_file_that_is_not_in_the_list_is_asked_about_by_its_name(self):
        self.file_goes_away(self.access)
        self.state.file_entries = [self.sql]
        self.unload(self.access)
        [question] = self.asked
        self.assertIn("1 setting of Tower could not be saved.", question)
        self.assertEqual(self.unloaded, ["Tower.mdb"])

    def test_unload_anyway_does_not_restart_the_connection_that_waited(self):
        self.file_goes_away(self.sql)
        restarted = []
        self.saves.run_after_hold(
            self.sql.runtime_locator, lambda: restarted.append(True)
        )
        self.unload(self.sql)
        self.assertEqual(self.unloaded, [self.sql.runtime_locator])
        self.assertEqual(restarted, [])

    def waiting_unload(self, leave):
        """Other changes still wait, so the unload cannot go ahead yet."""
        self.file_goes_away(self.sql)
        ends = []
        drain = patch.object(
            self.coordinator,
            "drain_database_mutations_async",
            lambda _database_id, callback: ends.append(callback),
        )
        drain.start()
        self.addCleanup(drain.stop)
        leave(self.sql)
        [end] = ends
        self.assert_still_waiting(self.sql)
        self.assertEqual(self.warnings, [])
        return end

    def reconnect(self, entry):
        self.service.fail_methods.clear()
        self.service.calls.clear()
        self.saves.release_file(entry.runtime_locator)

    def assert_still_waiting(self, entry):
        self.assertEqual(self.unloaded, [])
        self.assertEqual(self.saves.waiting_settings(entry.runtime_locator), 1)
        self.assertEqual(self.saves.lost_settings(), 0)
        refused = ["stored page"] if entry is self.access else []
        self.assertEqual(self.shown, refused)

    def assert_saved_by_the_timer(self, entry):
        self.assertTrue(self.saves._timer.isActive())
        self.assertTrue(self.saves.flush())
        self.assertIn(
            ("page_invert", entry.runtime_locator, "p1", True), self.service.calls
        )
        self.assertEqual(self.saves.waiting_settings(entry.runtime_locator), 0)

    def test_a_waiting_unload_drops_the_setting_only_when_it_goes_ahead(self):
        def check(entry, leave):
            end = self.waiting_unload(leave)
            self.reconnect(entry)
            self.assertTrue(self.saves.flush())
            self.assertEqual(self.service.calls, [])
            self.assert_still_waiting(entry)
            with self.assertLogs("ost_visualizer", "WARNING") as logged:
                end(True, "")
            self.assertEqual(sum("gave up" in line for line in logged.output), 1)
            self.assertEqual(self.unloaded, [entry.runtime_locator])
            self.assertEqual(self.saves.pending_count, 0)
            self.assertEqual(self.shown, ["stored page"])
            self.assertEqual(self.warnings, [])

        self.for_each_file_and_way(check, files=("sql",))

    def test_a_waiting_unload_that_fails_keeps_the_setting_and_saves_it(self):
        def check(entry, leave):
            for back_first in (True, False):
                with self.subTest(back_first=back_first):
                    self.setUp()
                    end = self.waiting_unload(leave)
                    if back_first:
                        self.reconnect(self.sql)
                    end(False, "A change was not saved.")
                    self.assertEqual(self.warnings, ["A change was not saved."])
                    self.assert_still_waiting(self.sql)
                    if not back_first:
                        self.reconnect(self.sql)
                    self.assert_saved_by_the_timer(self.sql)

        self.for_each_file_and_way(check, files=("sql",))

    def test_an_unload_that_cannot_start_keeps_the_setting(self):
        def check(entry, leave):
            self.file_goes_away(entry)
            with (
                patch.object(
                    self.coordinator,
                    "drain_database_mutations_async",
                    side_effect=RuntimeError("no drain"),
                ),
                self.assertLogs("ost_visualizer", "ERROR")
                if leave == self.uncheck
                else nullcontext(),
            ):
                leave(entry)
            self.assertEqual(len(self.warnings), 1)
            self.assert_still_waiting(entry)
            self.reconnect(entry)
            self.assert_saved_by_the_timer(entry)

        self.for_each_file_and_way(check, files=("sql",))

    def test_a_refused_unload_keeps_the_setting_and_saves_it(self):
        def check(entry, leave):
            self.file_goes_away(entry)
            self.unloads = False
            leave(entry)
            self.assertEqual(len(self.asked), 1)
            self.assertEqual(len(self.warnings), 1)
            self.assertTrue(self.checked(entry))
            self.assert_still_waiting(entry)
            self.reconnect(entry)
            self.assert_saved_by_the_timer(entry)

        self.for_each_file_and_way(check)

    def test_an_unload_whose_file_list_is_not_saved_keeps_the_setting(self):
        for name in ("access", "sql"):
            with self.subTest(name):
                self.setUp()
                entry = getattr(self, name)
                self.file_goes_away(entry)
                self.state.update_entries = Mock(side_effect=OSError("disk full"))
                self.unload(entry)
                self.assertEqual(len(self.warnings), 1)
                self.assert_still_waiting(entry)
                self.reconnect(entry)
                self.assert_saved_by_the_timer(entry)

    def test_nothing_to_unload_leaves_the_file_list_alone(self):
        self.unloads = False
        self.handler.unload_file_path(None)
        self.assertEqual(self.state.file_entries, [self.access, self.sql])
        self.assertEqual(len(self.warnings), 1)

    def test_a_restart_that_waited_runs_only_when_the_unload_failed(self):
        for goes_ahead in (True, False):
            with self.subTest(goes_ahead=goes_ahead):
                self.setUp()
                restarted = []
                self.saves.run_after_hold(
                    self.sql.runtime_locator, partial(restarted.append, True)
                )
                end = self.waiting_unload(self.unload)
                self.reconnect(self.sql)
                self.assertEqual(restarted, [])
                end(goes_ahead, "")
                self.assertEqual(restarted, [] if goes_ahead else [True])

    def assert_a_removed_sql_database_stays_removed(self, sharing, free_later=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "file_state.json"
        path.write_text(json.dumps(FileState([self.access, self.sql]).to_dict()))
        quiet = patch.object(json_repository_base.time, "sleep", lambda _s: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        model = FileStateAggregate(JsonFileStateRepository(path))
        self.handler._file_state_model = model
        program = OtherProgram(path, SHARE_NOTHING)
        model.reload()
        if not free_later:
            program.let_go()
        before = model.file_entries
        reader = OtherProgram(path, sharing) if sharing is not None else None
        chosen = [before[0]]
        model.update_entries(chosen)
        program.let_go()
        self.handler._prepare_open_files_changes(
            chosen, {entry.database_id: entry for entry in before}, before, set()
        )
        self.assertEqual(self.unloaded, [self.sql.runtime_locator])
        self.assertEqual(model.file_entries, chosen)
        if reader is not None:
            reader.let_go()
        clock = json_repository_base.time.monotonic
        with patch.object(json_repository_base.time, "monotonic", lambda: clock() + 9):
            model.save_kept_changes()
        self.assertFalse(model.has_unsaved_changes)
        stored = FileState.from_saved(json.loads(path.read_text()))[0].file_entries
        self.assertEqual(stored, chosen)

    def test_a_removed_sql_database_stays_removed_when_the_list_can_be_saved(self):
        self.assert_a_removed_sql_database_stays_removed(None)

    def test_a_removed_sql_database_stays_removed_when_the_list_is_in_use(self):
        self.assert_a_removed_sql_database_stays_removed(SHARE_NOTHING)

    def test_a_removed_sql_database_stays_removed_when_the_list_can_only_be_read(self):
        self.assert_a_removed_sql_database_stays_removed(SHARE_READING)

    def test_a_removed_sql_database_stays_removed_when_the_list_is_free_again(self):
        self.assert_a_removed_sql_database_stays_removed(None, free_later=True)


if __name__ == "__main__":
    unittest.main()
