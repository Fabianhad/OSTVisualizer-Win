"""The saved list of files survives a file in use, a damaged file and a restart."""

import contextlib
import hashlib
import json
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.domain.aggregates.file_state_aggregate import FileStateAggregate
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.entities.file_state import FileEntry, FileState
from ost_visualizer.infrastructure.persistence.repositories import (
    json_file_state_repository,
    json_repository_base,
)
from ost_visualizer.infrastructure.persistence.repositories.json_file_state_repository import (
    JsonFileStateRepository,
)
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from tests.helpers import skips
from tests.helpers.file_in_use import SHARE_NOTHING, SHARE_READING, OtherProgram

LOGGER = "test.file_list_in_use"


def _sql_entry(timeout, checked=True):
    location = SqlServerDatabaseLocation(
        server="server", database="jobs", connection_timeout_seconds=timeout
    )
    return FileEntry.for_descriptor(
        DatabaseDescriptor.for_sql_server(
            location, schema_version=SQL_SCHEMA_V1.version
        ),
        is_checked=checked,
    )


@skips.requires_windows
class FileListTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "file_state.json"
        self.logger = logging.getLogger(LOGGER)
        self.logger.propagate = False
        self.records = []
        handler = logging.Handler()
        handler.emit = lambda record: self.records.append(record.getMessage())
        self.logger.addHandler(handler)
        self.addCleanup(self.logger.removeHandler, handler)
        self.seconds_later = 1000.0
        monotonic = time.monotonic
        clock = patch.object(
            json_repository_base.time,
            "monotonic",
            lambda: monotonic() + self.seconds_later,
        )
        clock.start()
        self.addCleanup(clock.stop)
        budget = patch.object(
            json_repository_base,
            "_SAVED_FILE_WAITS",
            json_repository_base._SharedWaits(),
        )
        budget.start()
        self.addCleanup(budget.stop)

    def entry(self, name, checked=True):
        return FileEntry(str(self.folder / f"{name}.mdb"), is_checked=checked)

    def store(self, *entries):
        text = json.dumps(FileState(list(entries)).to_dict())
        self.path.write_text(text, encoding="utf-8")
        return self.path.read_bytes()

    def lock(self, sharing=SHARE_NOTHING, path=None):
        program = OtherProgram(path or self.path, sharing)
        self.addCleanup(program.let_go)
        return program

    def start(self):
        self.model = FileStateAggregate(
            JsonFileStateRepository(self.path, self.logger), self.logger
        )
        return self.model

    def start_locked(self):
        program = self.lock()
        self.start()
        self.seconds_later += 2.5
        return program

    def listed(self, entries):
        return [(Path(entry.file_path).stem, entry.is_checked) for entry in entries]

    def saved(self):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return self.listed(FileState.from_saved(data)[0].file_entries)

    def shown(self):
        return self.listed(self.model.file_entries)

    def copies(self):
        return sorted(self.folder.glob("file_state.unreadable-*.json"))

    def copy_path(self, content):
        name = hashlib.sha256(content).hexdigest()[:12]
        return self.path.with_name(f"file_state.unreadable-{name}.json")

    @contextlib.contextmanager
    def waits(self):
        waited = []
        with patch.object(json_repository_base.time, "sleep", waited.append):
            yield waited


class FileListInUseTests(FileListTestCase):
    def test_a_list_released_after_a_moment_is_read_at_the_start(self):
        text = self.store(self.entry("a"), self.entry("b", False))
        program = self.lock()
        release = threading.Timer(0.05, program.let_go)
        release.start()
        self.start()
        release.join()
        self.assertEqual(self.shown(), [("a", True), ("b", False)])
        self.assertFalse(self.model.file_is_protected)
        self.assertEqual(self.records, [])
        self.assertEqual(self.path.read_bytes(), text)

    def test_a_list_that_stays_in_use_is_never_overwritten(self):
        text = self.store(self.entry("a"), self.entry("b"))
        with self.waits() as waited:
            program = self.lock()
            self.start()
            self.assertAlmostEqual(sum(waited), 0.24)
            self.assertTrue(self.model.file_is_protected)
            self.model.update_entries([self.entry("new")])
            self.model.update_entries([self.entry("new"), self.entry("more")])
            self.assertAlmostEqual(sum(waited), 0.24)
        self.assertEqual(self.shown(), [("new", True), ("more", True)])
        program.let_go()
        self.assertEqual(self.path.read_bytes(), text)
        self.assertEqual(
            [path.name for path in self.folder.iterdir()], [self.path.name]
        )

    def test_a_change_after_the_release_keeps_the_stored_files(self):
        self.store(self.entry("a"), self.entry("b", False))
        self.start_locked().let_go()
        self.model.update_entries([self.entry("new")])
        expected = [("a", True), ("b", False), ("new", True)]
        self.assertEqual(self.saved(), expected)
        self.assertEqual(self.shown(), expected)
        self.assertFalse(self.model.file_is_protected)
        self.assertFalse(self.model.has_unsaved_changes)

    def test_changes_made_while_the_list_was_in_use_reach_the_file_later(self):
        self.store(self.entry("a"))
        program = self.start_locked()
        self.model.update_entries([self.entry("x"), self.entry("y"), self.entry("z")])
        self.model.update_entries([self.entry("x", False), self.entry("y")])
        self.assertTrue(self.model.has_unsaved_changes)
        program.let_go()
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("x", False), ("y", True)])
        self.assertFalse(self.model.has_unsaved_changes)

    def test_an_added_file_removed_again_never_removes_the_stored_one(self):
        self.store(self.entry("a"))
        program = self.start_locked()
        self.model.update_entries([self.entry("a")])
        self.model.update_entries([])
        program.let_go()
        self.assertFalse(self.model.has_unsaved_changes)
        self.model.update_entries([self.entry("b")])
        self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def test_later_steps_of_the_same_action_keep_files_read_meanwhile(self):
        self.store(self.entry("a"))
        self.start_locked().let_go()
        chosen = [self.entry("new")]
        self.model.update_entries(chosen)
        self.model.update_entries([self.entry("new", False)])
        self.assertEqual(self.saved(), [("new", False), ("a", True)])
        self.model.reload()
        self.model.update_entries([self.entry("new", False)])
        self.assertEqual(self.saved(), [("new", False)])

    def test_files_read_late_are_known_until_they_are_forgotten(self):
        stored = self.entry("a")
        self.store(stored)
        self.start_locked().let_go()
        self.model.reload()
        self.assertEqual(self.shown(), [("a", True)])
        self.assertEqual(self.model.database_ids_read_late, {stored.database_id})
        self.model.forget_files_read_late(frozenset({"another"}))
        self.assertEqual(self.model.database_ids_read_late, {stored.database_id})
        self.model.forget_files_read_late(frozenset({stored.database_id}))
        self.assertEqual(self.model.database_ids_read_late, frozenset())

    def test_a_list_in_use_at_a_later_reading_is_merged_with_the_other_program(self):
        self.store(self.entry("a"), self.entry("b"))
        self.start()
        self.store(self.entry("a"), self.entry("b"), self.entry("other"))
        program = self.lock()
        self.model.reload()
        self.assertEqual(self.shown(), [("a", True), ("b", True)])
        program.let_go()
        self.model.update_entries([self.entry("b", False), self.entry("new")])
        self.assertEqual(self.saved(), [("b", False), ("other", True), ("new", True)])

    def test_a_list_that_can_be_read_but_not_replaced_keeps_the_change_waiting(self):
        text = self.store(self.entry("a"))
        self.start_locked().let_go()
        reader = self.lock(SHARE_READING)
        with self.waits() as waited:
            self.model.update_entries([self.entry("new")])
        self.assertAlmostEqual(sum(waited), 0.24)
        self.assertTrue(self.model.has_unsaved_changes)
        self.assertEqual(self.shown(), [("a", True), ("new", True)])
        reader.let_go()
        self.assertEqual(self.path.read_bytes(), text)
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("new", True)])

    def test_a_file_read_late_and_removed_again_does_not_come_back(self):
        self.store(self.entry("a"))
        self.start_locked().let_go()
        reader = self.lock(SHARE_READING)
        with self.waits():
            self.model.update_entries([self.entry("new")])
            self.model.reload()
            self.model.update_entries([self.entry("new")])
        reader.let_go()
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("new", True)])

    def test_after_the_merge_a_blocked_save_is_refused_like_any_other(self):
        self.store(self.entry("a"))
        self.start_locked().let_go()
        self.model.reload()
        self.lock(SHARE_READING)
        with self.waits(), self.assertRaises(PermissionError):
            self.model.update_entries([])
        self.assertEqual(self.shown(), [("a", True)])

    def test_a_reload_takes_changes_of_another_program_without_calling_them_late(self):
        self.store(self.entry("a"))
        self.start()
        self.store(self.entry("a"), self.entry("other"))
        before = self.path.stat().st_mtime_ns
        self.model.reload()
        self.assertEqual(self.shown(), [("a", True), ("other", True)])
        self.assertEqual(self.model.database_ids_read_late, frozenset())
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_only_files_that_were_not_in_the_list_count_as_read_late(self):
        other = self.entry("other")
        self.store(self.entry("a"))
        self.start()
        self.store(self.entry("a", False), other)
        program = self.lock()
        self.model.reload()
        program.let_go()
        self.seconds_later += 2.5
        before = self.path.stat().st_mtime_ns
        self.model.reload()
        self.assertEqual(self.model.database_ids_read_late, {other.database_id})
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_only_what_the_person_changed_replaces_the_stored_entry(self):
        self.store(self.entry("a"), self.entry("b"))
        self.start()
        program = self.lock()
        self.model.reload()
        self.seconds_later += 2.5
        self.model.update_entries([self.entry("a"), self.entry("b", False)])
        program.let_go()
        self.store(self.entry("a", False), self.entry("b"))
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", False), ("b", False)])

    def wait_with_changes(self, stored, *changes):
        self.store(stored)
        self.start()
        program = self.lock()
        self.model.reload()
        self.seconds_later += 2.5
        with self.waits():
            for change in changes:
                self.model.update_entries([change])
        program.let_go()
        self.seconds_later += 2.5

    def stored_entries(self):
        return JsonFileStateRepository(self.path).load().file_entries

    def test_a_waiting_check_mark_keeps_a_connection_changed_in_the_other_copy(self):
        self.wait_with_changes(_sql_entry(10), _sql_entry(10, False))
        self.store(_sql_entry(30))
        self.model.save_kept_changes()
        self.assertEqual(self.stored_entries(), [_sql_entry(30, False)])
        self.assertEqual(self.model.file_entries, [_sql_entry(30, False)])

    def test_a_waiting_connection_keeps_a_check_mark_changed_in_the_other_copy(self):
        self.wait_with_changes(_sql_entry(10), _sql_entry(30))
        self.store(_sql_entry(10, False))
        self.model.save_kept_changes()
        self.assertEqual(self.stored_entries(), [_sql_entry(30, False)])

    def test_the_same_when_the_first_try_to_save_is_blocked(self):
        self.wait_with_changes(_sql_entry(10), _sql_entry(10, False))
        self.store(_sql_entry(30))
        reader = self.lock(SHARE_READING)
        with self.waits():
            self.model.save_kept_changes()
        self.assertEqual(self.model.file_entries, [_sql_entry(30, False)])
        reader.let_go()
        self.store(_sql_entry(60))
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.stored_entries(), [_sql_entry(60, False)])

    def test_waiting_changes_of_one_file_are_collected(self):
        for changes, elsewhere, expected in (
            (((10, False), (30, False)), (10, True), (30, False)),
            (((30, True), (30, False)), (10, True), (30, False)),
            (((30, True), (60, True)), (10, False), (60, False)),
        ):
            with self.subTest(changes=changes):
                self.wait_with_changes(
                    _sql_entry(10), *(_sql_entry(*change) for change in changes)
                )
                self.store(_sql_entry(*elsewhere))
                self.model.save_kept_changes()
                self.assertEqual(self.stored_entries(), [_sql_entry(*expected)])

    def test_a_list_given_without_a_change_does_not_wait(self):
        self.wait_with_changes(_sql_entry(10), _sql_entry(10))
        self.assertFalse(self.model.has_unsaved_changes)

    def test_a_connection_added_while_waiting_is_saved_as_it_was_added(self):
        self.wait_with_changes(self.entry("a"), _sql_entry(10, False))
        self.store(self.entry("a"), _sql_entry(30))
        self.model.save_kept_changes()
        self.assertEqual(self.stored_entries(), [_sql_entry(10, False)])

    def change_while_waiting(self, *lists):
        self.store(self.entry("a"), self.entry("b"))
        self.start()
        program = self.lock()
        self.model.reload()
        self.seconds_later += 2.5
        for entries in lists:
            self.model.update_entries(entries)
        program.let_go()
        self.seconds_later += 2.5

    def test_a_file_removed_in_the_other_copy_stays_removed_after_a_blocked_save(self):
        only_a, both = [self.entry("a")], [self.entry("a"), self.entry("b")]
        unchecked = [self.entry("a"), self.entry("b", False)]
        for name, lists in (
            ("removed here too", (only_a,)),
            ("check mark changed here", (unchecked,)),
            ("check mark changed here twice", (unchecked, both)),
        ):
            with self.subTest(name):
                self.change_while_waiting(*lists)
                self.store(self.entry("a"))
                reader = self.lock(SHARE_READING)
                with self.waits():
                    self.model.save_kept_changes()
                reader.let_go()
                self.seconds_later += 2.5
                self.model.save_kept_changes()
                self.assertEqual(self.saved(), [("a", True)])
                self.assertFalse(self.model.has_unsaved_changes)

    def test_a_file_removed_and_added_again_while_waiting_is_saved(self):
        only_a, both = [self.entry("a")], [self.entry("a"), self.entry("b")]
        unchecked = [self.entry("a"), self.entry("b", False)]
        for name, lists, expected in (
            ("added again", (only_a, both), [("a", True), ("b", True)]),
            ("then changed", (only_a, both, unchecked), [("a", True), ("b", False)]),
        ):
            with self.subTest(name):
                self.change_while_waiting(*lists)
                self.store(self.entry("a"))
                self.model.save_kept_changes()
                self.assertEqual(self.saved(), expected)

    def test_a_changed_file_removed_in_the_other_copy_can_be_added_again(self):
        only_a = [self.entry("a")]
        self.change_while_waiting([*only_a, self.entry("b", False)])
        self.store(*only_a)
        reader = self.lock(SHARE_READING)
        with self.waits():
            self.model.save_kept_changes()
            self.assertEqual(self.shown(), [("a", True)])
            self.model.update_entries([*only_a, self.entry("b")])
        reader.let_go()
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def start_with_a_waiting_reading(self, *stored):
        self.store(*stored)
        self.start()
        program = self.lock()
        with self.waits():
            self.model.reload()
        program.let_go()
        self.seconds_later += 2.5

    def test_the_same_old_list_saved_again_never_brings_back_a_removed_file(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        for in_use in (False, True):
            for given in (b, b.with_checked(False)):
                with self.subTest(in_use=in_use, given=given.is_checked):
                    self.start_with_a_waiting_reading(a, b)
                    if not in_use:
                        self.model.reload()
                    self.store(a)
                    self.model.update_entries([a, given, c])
                    self.assertEqual(self.saved(), [("a", True), ("c", True)])
                    for checked in (False, True):
                        self.model.update_entries([a, given, c.with_checked(checked)])
                        self.assertEqual(self.saved(), [("a", True), ("c", checked)])

    def test_the_old_list_given_back_never_brings_back_a_file_removed_elsewhere(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        self.start_with_a_waiting_reading(a, b, c)
        self.model.reload()
        self.store(a, c)
        self.model.update_entries([a])
        self.model.update_entries([a, b, c])
        self.assertEqual(self.saved(), [("a", True), ("c", True)])

    def test_an_old_list_saved_again_while_the_file_is_in_use_stays_without_it(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        self.start_with_a_waiting_reading(a, b)
        self.store(a)
        reader = self.lock(SHARE_READING)
        with self.waits():
            for checked in (True, False):
                self.model.update_entries([a, b.with_checked(checked), c])
                self.assertEqual(self.shown(), [("a", True), ("c", True)])
        reader.let_go()
        self.seconds_later += 2.5
        self.model.update_entries([a, b, c.with_checked(False)])
        self.assertEqual(self.saved(), [("a", True), ("c", False)])
        self.assertFalse(self.model.has_unsaved_changes)

    def test_an_old_list_given_after_a_shorter_one_does_not_bring_a_file_back(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        self.start_with_a_waiting_reading(a, b)
        self.store(a)
        self.lock(SHARE_READING)
        with self.waits():
            for entries in ([a, b, c], [a, c.with_checked(False)], [a, b, c]):
                self.model.update_entries(entries)
        self.assertEqual(self.shown(), [("a", True), ("c", True)])

    def test_a_check_mark_changed_before_the_file_came_back_is_not_a_new_change(self):
        a, b = self.entry("a"), self.entry("b")
        self.store(a, b)
        self.start()
        self.store(a)
        unchecked = [a, b.with_checked(False)]
        self.model.update_entries(unchecked)
        self.store(a, b)
        self.model.update_entries(unchecked)
        self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def test_a_file_removed_elsewhere_can_be_added_by_hand_after_a_new_reading(self):
        a, b = self.entry("a"), self.entry("b")
        for in_use in (False, True):
            with self.subTest(in_use=in_use):
                self.start_with_a_waiting_reading(a, b)
                if not in_use:
                    self.model.reload()
                self.store(a)
                self.model.update_entries([a.with_checked(False), b])
                self.model.reload()
                self.assertEqual(self.shown(), [("a", False)])
                self.model.update_entries([a, b])
                self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def test_a_new_file_where_the_other_copy_removed_one_is_added(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        for name in ("free", "after a save that waited", "in use"):
            with self.subTest(name):
                self.start_with_a_waiting_reading(a, b)
                if name == "free":
                    self.model.reload()
                self.store(a)
                if name == "after a save that waited":
                    self.model.update_entries([a.with_checked(False), b])
                    self.store(a)
                program = self.lock() if name == "in use" else None
                reports = []
                self.model.on_changes_kept = lambda reports=reports: reports.append(1)
                with self.waits():
                    self.model.add_entry(b)
                self.assertEqual(self.shown(), [("a", True), ("b", True)])
                self.assertEqual(reports, [1] if program else [])
                if program:
                    program.let_go()
                    self.seconds_later += 2.5
                    self.model.update_entries([a, b, c])
                    self.assertEqual(
                        self.saved(), [("a", True), ("b", True), ("c", True)]
                    )
                else:
                    self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def test_a_damaged_or_deleted_list_never_brings_back_a_removed_file(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        for damage in (lambda: self.path.write_bytes(b"{broken"), self.path.unlink):
            for read_again in (False, True):
                with self.subTest(damage=damage, read_again=read_again):
                    self.store(a, b)
                    self.start()
                    self.store(a)
                    self.model.update_entries([a.with_checked(False), b])
                    self.assertEqual(self.saved(), [("a", False)])
                    damage()
                    if read_again:
                        self.model.add_entry(c)
                    else:
                        self.model.update_entries([a, b, c])
                    self.assertEqual([name for name, _ in self.saved()], ["a", "c"])

    def test_a_removed_file_stays_away_when_the_list_is_damaged_while_a_save_waits(
        self,
    ):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        for damage in (lambda: self.path.write_bytes(b"{broken"), self.path.unlink):
            for then_in_use in (False, True):
                with self.subTest(damage=damage, then_in_use=then_in_use):
                    self.start_with_a_waiting_reading(a, b)
                    self.store(a)
                    reader = self.lock(SHARE_READING)
                    with self.waits():
                        self.model.update_entries([a, b, c])
                    reader.let_go()
                    if then_in_use:
                        program = self.lock()
                        with self.waits():
                            self.model.update_entries([a, b, c])
                        self.assertEqual(self.shown(), [("a", True), ("c", True)])
                        program.let_go()
                    damage()
                    self.seconds_later += 2.5
                    self.model.update_entries([a, b, c.with_checked(False)])
                    self.assertEqual(self.saved(), [("a", True), ("c", False)])

    def test_a_removed_file_added_by_hand_is_saved_over_a_damaged_list(self):
        a, b = self.entry("a"), self.entry("b")
        self.store(a, b)
        self.start()
        self.store(a)
        self.model.update_entries([a.with_checked(False), b])
        program = self.lock()
        with self.waits():
            self.model.add_entry(b)
        program.let_go()
        self.path.write_bytes(b"{broken")
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", False), ("b", True)])

    def test_the_same_file_removed_in_both_copies_while_waiting_stays_removed(self):
        a = self.entry("a")
        self.change_while_waiting([a])
        self.store(a)
        self.model.update_entries([a.with_checked(False)])
        self.assertEqual(self.saved(), [("a", False)])

    def take_back_while_waiting(self, changed, before):
        self.change_while_waiting(changed)
        program = self.lock()
        with self.waits():
            self.model.take_back(before)
        self.assertCountEqual(self.shown(), self.listed(before))
        program.let_go()
        self.seconds_later += 2.5

    def test_a_removal_taken_back_while_waiting_removes_nothing(self):
        a, b = self.entry("a"), self.entry("b")
        self.take_back_while_waiting([a], [a, b])
        self.model.save_kept_changes()
        self.assertFalse(self.model.has_unsaved_changes)
        self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def test_a_check_mark_taken_back_while_waiting_is_the_last_change(self):
        a, b = self.entry("a"), self.entry("b")
        self.take_back_while_waiting([a.with_checked(False), b], [a, b])
        self.store(a.with_checked(False), b)
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def test_a_file_changed_while_waiting_can_still_be_removed(self):
        a, b = self.entry("a"), self.entry("b")
        self.change_while_waiting([a, b.with_checked(False)])
        self.model.save_kept_changes()
        self.model.update_entries([a])
        self.assertEqual(self.saved(), [("a", True)])

    def test_a_removal_taken_back_brings_back_the_change_that_waited_before(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        unchecked = b.with_checked(False)
        self.change_while_waiting([a, unchecked, c], [a])
        program = self.lock()
        with self.waits():
            self.model.take_back([a, unchecked, c])
        self.assertEqual(self.shown(), [("a", True), ("b", False), ("c", True)])
        program.let_go()
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("b", False), ("c", True)])

    def test_a_new_file_waits_while_the_list_can_be_read_but_not_saved(self):
        self.store(self.entry("a"))
        self.start()
        reports = []
        self.model.on_changes_kept = lambda: reports.append(1)
        reader = self.lock(SHARE_READING)
        with self.waits():
            self.model.add_entry(self.entry("b"))
        self.assertEqual(self.shown(), [("a", True), ("b", True)])
        self.assertEqual(reports, [1])
        reader.let_go()
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("b", True)])

    def test_adding_a_listed_file_changes_nothing(self):
        text = self.store(self.entry("a", False), self.entry("b"))
        self.start()
        self.lock(SHARE_READING)
        with self.waits():
            self.model.add_entry(self.entry("a"))
        self.assertEqual(self.path.read_bytes(), text)
        self.assertFalse(self.model.file_is_protected)
        self.assertEqual(self.shown(), [("a", False), ("b", True)])

    def test_adding_a_listed_file_while_the_list_is_in_use_keeps_its_check_mark(self):
        a, b = self.entry("a"), self.entry("b", False)
        self.start_with_a_waiting_reading(a, b)
        program = self.lock()
        with self.waits():
            self.model.add_entry(self.entry("b"))
        self.assertEqual(self.shown(), [("a", True), ("b", False)])
        program.let_go()
        self.store(a)
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("b", False)])

    def test_a_new_file_keeps_what_the_other_copy_added(self):
        a, b, c = self.entry("a"), self.entry("b"), self.entry("c")
        self.store(a)
        self.start()
        self.store(a, c)
        self.model.add_entry(b)
        self.assertEqual(self.saved(), [("a", True), ("c", True), ("b", True)])
        self.assertFalse(self.model.has_unsaved_changes)

    def test_a_connection_removed_and_added_again_elsewhere_keeps_its_new_data(self):
        a, old, new = self.entry("a"), _sql_entry(10), _sql_entry(30)
        for last, expected in (
            ([a, old], [a, new]),
            ([a, old.with_checked(False)], [a, new.with_checked(False)]),
            ([a], [a, new]),
        ):
            with self.subTest(last=len(last), checked=last[-1].is_checked):
                self.start_with_a_waiting_reading(a, old)
                self.store(a)
                self.model.update_entries([a.with_checked(False), old])
                self.assertEqual(self.stored_entries(), [a.with_checked(False)])
                self.store(a, new)
                self.model.update_entries(last)
                self.assertEqual(self.stored_entries(), expected)

    def test_a_removed_file_added_again_elsewhere_stays_when_the_save_waits(self):
        a, old, new = self.entry("a"), _sql_entry(10), _sql_entry(30)
        self.start_with_a_waiting_reading(a, old)
        self.store(a)
        reader = self.lock(SHARE_READING)
        with self.waits():
            self.model.update_entries([a.with_checked(False), old])
            self.model.update_entries([a.with_checked(False), old.with_checked(False)])
        reader.let_go()
        self.store(a, new)
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(
            self.stored_entries(), [a.with_checked(False), new.with_checked(False)]
        )

    def test_a_file_added_again_and_removed_again_while_waiting_is_removed(self):
        only_a = [self.entry("a")]
        self.change_while_waiting(only_a, [*only_a, self.entry("b")], only_a)
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True)])

    def test_a_check_mark_set_back_while_waiting_is_the_last_change(self):
        self.wait_with_changes(_sql_entry(10), _sql_entry(10, False), _sql_entry(10))
        self.store(_sql_entry(30, False))
        self.model.save_kept_changes()
        self.assertEqual(self.stored_entries(), [_sql_entry(30)])

    def test_only_a_change_that_still_waits_is_reported(self):
        self.store(self.entry("a"))
        program = self.start_locked()
        reports = []
        self.model.on_changes_kept = lambda: reports.append(self.shown())
        self.model.update_entries([self.entry("new")])
        self.assertEqual(reports, [[("new", True)]])
        self.assertEqual(
            self.records[-1],
            "Changes to the list of files are kept in memory only, because the saved "
            "list cannot be read or written (changed entries: 1)",
        )
        program.let_go()
        self.seconds_later += 2.5
        self.records.clear()
        self.model.update_entries([self.entry("new"), self.entry("more")])
        self.assertEqual(len(reports), 1)
        self.assertEqual(self.records, [])

    def test_a_damaged_list_that_is_then_in_use_is_no_longer_called_damaged(self):
        self.path.write_bytes(b"{broken")
        self.copy_path(b"{broken").mkdir()
        self.start()
        self.assertTrue(self.model.damaged_file_has_no_copy)
        self.assertTrue(self.records[0].startswith("Error reading file state: "))
        self.lock()
        self.seconds_later += 2.5
        self.model.reload()
        self.assertTrue(self.model.file_is_protected)
        self.assertFalse(self.model.damaged_file_has_no_copy)

    def test_the_settings_folder_is_used_when_no_path_is_given(self):
        with patch.object(
            json_file_state_repository, "get_app_data_dir", return_value=self.folder
        ):
            repository = JsonFileStateRepository()
        repository.save(FileState([self.entry("a")]))
        self.assertEqual(self.saved(), [("a", True)])

    def test_a_waiting_change_is_saved_over_a_list_damaged_meanwhile(self):
        self.store(self.entry("a"))
        program = self.start_locked()
        self.model.update_entries([self.entry("new")])
        program.let_go()
        self.path.write_bytes(b"{broken")
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("new", True)])
        self.assertFalse(self.model.file_is_protected)
        self.assertEqual([path.read_bytes() for path in self.copies()], [b"{broken"])

    def test_a_list_that_disappeared_is_written_from_memory(self):
        self.store(self.entry("a"))
        self.start_locked().let_go()
        self.path.unlink()
        self.model.update_entries([self.entry("new")])
        self.assertEqual(self.saved(), [("new", True)])
        self.assertFalse(self.model.file_is_protected)

    def test_a_missing_list_starts_empty_and_saves_normally(self):
        self.start()
        self.assertEqual(self.shown(), [])
        self.assertFalse(self.model.file_is_protected)
        self.model.update_entries([self.entry("new")])
        self.assertEqual(self.saved(), [("new", True)])
        self.assertEqual(self.records, [])

    def test_the_log_names_no_file_of_the_list(self):
        self.store(self.entry("stored-secret"))
        self.start_locked()
        self.model.update_entries([self.entry("added-secret")])
        self.assertTrue(self.records)
        self.assertNotIn("secret", "\n".join(self.records))


class DamagedFileListTests(FileListTestCase):
    def damaged(self, *entries):
        data = FileState(list(entries)).to_dict()
        data["database_entries"].insert(1, {"descriptor": 5, "is_checked": True})
        content = json.dumps(data).encode()
        self.path.write_bytes(content)
        return content

    def test_a_list_that_starts_with_a_byte_order_mark_is_read(self):
        text = self.store(self.entry("a"))
        self.path.write_bytes(b"\xef\xbb\xbf" + text)
        self.start()
        self.assertEqual(self.shown(), [("a", True)])
        self.assertEqual(self.copies(), [])

    def test_a_cut_off_list_is_kept_byte_for_byte_before_it_is_replaced(self):
        text = self.store(self.entry("a"))
        for content in (text[:-9], b"", b"[1]", b"\xff\xfe{", b"[" * 100_000):
            with self.subTest(content=content[:9]):
                self.path.write_bytes(content)
                self.start()
                self.assertEqual(self.shown(), [])
                self.assertEqual(self.copy_path(content).read_bytes(), content)
                self.model.update_entries([self.entry("new")])
                self.assertEqual(self.saved(), [("new", True)])

    def test_a_list_in_an_old_format_is_kept_as_a_copy_and_the_list_starts_empty(self):
        old_entry = {"file_path": str(self.folder / "a.mdb"), "is_checked": True}
        for old in (
            {"file_entries": [old_entry]},
            {"file_entries": [old_entry["file_path"]]},
            {"version": 2, "database_entries": [old_entry]},
        ):
            with self.subTest(old=old):
                content = json.dumps(old).encode()
                self.path.write_bytes(content)
                self.start()
                self.assertEqual(self.shown(), [])
                self.assertFalse(self.model.file_is_protected)
                self.assertEqual(self.copy_path(content).read_bytes(), content)
                self.assertEqual(self.path.read_bytes(), content)
                self.model.update_entries([self.entry("new")])
                self.assertEqual(self.saved(), [("new", True)])

    def test_the_readable_files_of_a_damaged_list_stay_and_a_copy_is_kept(self):
        content = self.damaged(self.entry("a"), self.entry("b", False))
        self.start()
        self.assertEqual(self.shown(), [("a", True), ("b", False)])
        self.assertEqual(self.copy_path(content).read_bytes(), content)
        self.model.reload()
        self.assertEqual(len(self.records), 1)
        self.assertIn("entry 2", self.records[0])
        self.assertIn(self.copy_path(content).name, self.records[0])
        self.model.update_entries([self.entry("a")])
        self.assertEqual(self.saved(), [("a", True)])

    def test_a_damaged_list_without_a_copy_is_left_alone_until_a_copy_works(self):
        content = self.damaged(self.entry("a"), self.entry("b"))
        obstacle = self.copy_path(content)
        obstacle.mkdir()
        self.start()
        self.assertEqual(self.shown(), [("a", True), ("b", True)])
        self.assertTrue(self.model.damaged_file_has_no_copy)
        self.seconds_later += 2.5
        self.model.update_entries([self.entry("b", False), self.entry("new")])
        self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual(self.shown(), [("b", False), ("new", True)])
        obstacle.rmdir()
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("b", False), ("new", True)])
        self.assertEqual(self.copy_path(content).read_bytes(), content)
        self.assertFalse(self.model.damaged_file_has_no_copy)

    def test_an_unreadable_list_without_a_copy_is_left_alone_too(self):
        self.path.write_bytes(b"{broken")
        self.copy_path(b"{broken").mkdir()
        self.start()
        self.model.update_entries([self.entry("new")])
        self.model.reload()
        self.assertEqual(self.shown(), [("new", True)])
        self.assertEqual(self.path.read_bytes(), b"{broken")

    def test_a_copy_in_use_with_the_same_content_counts_as_made(self):
        self.path.write_bytes(b"{broken")
        copy = self.copy_path(b"{broken")
        copy.write_bytes(b"{broken")
        self.lock(SHARE_READING, copy)
        self.start()
        self.assertFalse(self.model.file_is_protected)
        self.assertIn(copy.name, self.records[0])

    def test_a_copy_in_use_with_other_content_does_not_count(self):
        self.path.write_bytes(b"{broken")
        copy = self.copy_path(b"{broken")
        copy.write_bytes(b"other")
        self.lock(SHARE_READING, copy)
        self.start()
        self.assertTrue(self.model.file_is_protected)

    def test_a_list_damaged_during_the_session_keeps_the_files_in_memory(self):
        self.store(self.entry("a"))
        self.start()
        self.path.write_bytes(b"{broken")
        self.model.reload()
        self.assertEqual(self.shown(), [("a", True)])
        self.assertEqual(self.copy_path(b"{broken").read_bytes(), b"{broken")


if __name__ == "__main__":
    unittest.main()
