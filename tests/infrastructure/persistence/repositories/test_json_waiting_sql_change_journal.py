"""The waiting SQL change journal (2026-12-21, Phase F): one JSON file per
database in the settings folder, replaced atomically, read strictly, and kept
aside byte for byte when it cannot be used."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import ResourceRef
from ost_visualizer.application.dtos.waiting_sql_change_dtos import (
    WaitingSqlChange,
    WaitingSqlChangeJournal,
)
from ost_visualizer.infrastructure.persistence.repositories import (
    json_repository_base,
    json_waiting_sql_change_journal,
)
from ost_visualizer.infrastructure.persistence.repositories.json_pending_sql_operation_repository import (
    JsonPendingSqlOperationRepository,
)
from ost_visualizer.infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)
from tests.helpers.file_in_use import OtherProgram

_DATABASE = "sql:4c1d7a52-0d0e-4bb4-9e1f-3a9b5f2c8e11"
_FILE = "waiting_sql_changes-9c9813d862a707de.json"
_TAKEOFF = ResourceRef("takeoff", "1001", 8)
_FIRST = "0f6cf6d4-2f50-4d8e-9d0c-6a4f3f0f8a01"
_SECOND = "0f6cf6d4-2f50-4d8e-9d0c-6a4f3f0f8a02"
_KEPT_DOCUMENT = {
    "version": 1,
    "database_id": "sql:4c1d7a52-0d0e-4bb4-9e1f-3a9b5f2c8e11",
    "database_guid": "guid-1",
    "changes": [
        {
            "operation_id": _FIRST,
            "mutation_type": "plan_geometry",
            "owning_surface": "main-plan",
            "bid_uid": 8,
            "page_uid": "20",
            "resources": [["takeoff", "1001", 8]],
            "dependency_resources": [["page", "20", 8]],
            "payload": {"takeoff_positions": [["1001", [1.5, 2.5]]]},
            "base_versions": [[["takeoff", "1001", 8], "0000000000000007"]],
            "saved_at": 1234.5,
        }
    ],
}


def _document(**fields):
    return copy.deepcopy(_KEPT_DOCUMENT) | fields


def _document_with_change(**fields):
    document = _document()
    document["changes"][0] |= fields
    return document


def _change(operation_id=_FIRST, payload=None):
    return WaitingSqlChange(
        operation_id=operation_id,
        mutation_type="plan_geometry",
        owning_surface="main-plan",
        bid_uid=8,
        page_uid="20",
        resources=(_TAKEOFF,),
        dependency_resources=(ResourceRef("page", "20", 8),),
        payload=payload
        if payload is not None
        else {"takeoff_positions": [["1001", [1.5, 2.5]]]},
        base_versions=((_TAKEOFF, "0000000000000007"),),
        saved_at=1234.5,
    )


def _journal(*changes, database_id=_DATABASE):
    return WaitingSqlChangeJournal(
        database_id=database_id, database_guid="guid-1", changes=changes
    )


_FILE_WAIT_SECONDS = 0.24


class JournalFileInUseTests(unittest.TestCase):
    """2026-12-24, owner answer 67: the journal is written and deleted again for
    a fraction of a second while another program holds it. All waits of a few
    seconds together stay within that fraction, because the window can wait for
    them."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.journal = JsonWaitingSqlChangeJournal(self.folder)
        self.now = 100.0
        self.waits = []
        self.refusals = 0
        for name in ("replace", "unlink", "read_bytes"):
            self.block(name)
        for name, value in (
            ("time", SimpleNamespace(sleep=self.wait, monotonic=lambda: self.now)),
            ("_SQL_JOURNAL_WAITS", json_repository_base._SharedWaits()),
        ):
            patcher = patch.object(json_repository_base, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds

    def block(self, name):
        change_file = getattr(Path, name)

        def busy(path, *args, **options):
            if self.refusals and (name == "replace" or path.name == _FILE):
                self.refusals -= 1
                raise PermissionError(13, "in use")
            return change_file(path, *args, **options)

        patcher = patch.object(Path, name, busy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_journal_in_use_for_a_moment_is_deleted_after_a_short_wait(self):
        for delete in (
            lambda: self.journal.save(_journal()),
            lambda: self.journal.remove(_DATABASE),
        ):
            with self.subTest(delete=delete):
                self.now += 60
                self.waits.clear()
                self.journal.save(_journal(_change()))
                self.refusals = 2
                delete()
                self.assertEqual(len(self.waits), 2)
                self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_journal_in_use_for_a_moment_is_read_after_a_short_wait(self):
        self.journal.save(_journal(_change()))
        self.refusals = 2
        self.assertEqual(self.journal.load(_DATABASE), _journal(_change()))
        self.assertEqual(len(self.waits), 2)

    def test_a_journal_that_stays_in_use_is_not_reported_as_damaged(self):
        self.journal.save(_journal(_change()))
        (path,) = self.folder.iterdir()
        stored = path.read_bytes()
        self.refusals = 10_000
        for _read in range(20):
            with self.assertRaises(OSError):
                self.journal.load(_DATABASE)
        self.assertAlmostEqual(sum(self.waits), _FILE_WAIT_SECONDS)
        self.refusals = 0
        self.assertEqual(path.read_bytes(), stored)

    def test_a_blocked_journal_waits_a_fraction_of_a_second_for_all_its_changes(self):
        self.refusals = 10_000
        for _write in range(64):
            with self.assertRaises(PermissionError):
                self.journal.save(_journal(_change()))
        self.assertAlmostEqual(sum(self.waits), _FILE_WAIT_SECONDS)
        self.now += 2.5
        with self.assertRaises(PermissionError):
            self.journal.save(_journal(_change()))
        self.assertAlmostEqual(sum(self.waits), 2 * _FILE_WAIT_SECONDS)

    def test_a_program_that_opens_the_journal_after_every_write_adds_no_more(self):
        for _write in range(64):
            self.refusals = 1
            try:
                self.journal.save(_journal(_change()))
            except PermissionError:
                continue
        self.assertLessEqual(sum(self.waits), _FILE_WAIT_SECONDS + 0.001)
        self.assertGreater(len(self.waits), 5)

    def test_the_journal_and_the_operation_records_wait_together(self):
        records = JsonPendingSqlOperationRepository(self.folder / "operations.json")
        self.refusals = 10_000
        for database_id in (_DATABASE, "another-database"):
            for save in (
                lambda: records.remove(_FIRST),
                lambda database_id=database_id: self.journal.save(
                    _journal(_change(), database_id=database_id)
                ),
            ):
                with self.assertRaises(PermissionError):
                    save()
        self.assertAlmostEqual(sum(self.waits), _FILE_WAIT_SECONDS)

    def test_no_two_seconds_hold_more_waits_than_the_limit(self):
        self.refusals = 10_000
        started = []
        for _write in range(300):
            before = len(self.waits)
            with self.assertRaises(PermissionError):
                self.journal.save(_journal(_change()))
            started += [(self.now, seconds) for seconds in self.waits[before:]]
            self.now += 0.05
        for end, _seconds in started:
            within = sum(s for at, s in started if end - 1.7 < at <= end)
            self.assertLessEqual(within, _FILE_WAIT_SECONDS + 0.001)
        self.assertGreater(sum(self.waits), 5 * _FILE_WAIT_SECONDS)


class JsonWaitingSqlChangeJournalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.journal = JsonWaitingSqlChangeJournal(self.folder)

    def files(self):
        return sorted(path.name for path in self.folder.iterdir())

    def store(self, document):
        (self.folder / _FILE).write_text(json.dumps(document), encoding="utf-8")

    def test_a_file_of_an_earlier_session_is_found_and_written_in_the_same_form(self):
        self.store(_KEPT_DOCUMENT)
        self.assertEqual(self.journal.load(_DATABASE), _journal(_change()))
        self.journal.save(_journal(_change()))
        self.assertEqual(self.files(), [_FILE])
        self.assertEqual(
            json.loads((self.folder / _FILE).read_text(encoding="utf-8")),
            _KEPT_DOCUMENT,
        )

    def test_a_change_outside_a_bid_loads_without_a_bid(self):
        self.store(
            _document_with_change(
                bid_uid=None, resources=[["database", "OSTV", None]], saved_at=7
            )
        )
        (change,) = self.journal.load(_DATABASE).changes
        self.assertIsNone(change.bid_uid)
        self.assertEqual(change.resources, (ResourceRef("database", "OSTV", None),))
        self.assertEqual(change.saved_at, 7.0)

    def test_the_settings_folder_is_used_when_no_folder_is_given(self):
        with patch.object(
            json_waiting_sql_change_journal,
            "get_app_data_dir",
            return_value=self.folder,
        ):
            JsonWaitingSqlChangeJournal().save(_journal(_change()))
        self.assertEqual(self.files(), [_FILE])

    def test_removing_what_was_never_saved_changes_nothing(self):
        self.journal.save(_journal())
        self.journal.remove(_DATABASE)
        self.assertEqual(self.files(), [])
        self.journal.save(_journal(_change()))
        self.journal.save(_journal(_change(), database_id="sql:other"))
        self.journal.remove(_DATABASE)
        self.assertIsNone(self.journal.load(_DATABASE))
        self.assertEqual(
            self.journal.load("sql:other"),
            _journal(_change(), database_id="sql:other"),
        )

    def test_every_operation_holds_the_lock_while_it_uses_the_file(self):
        path_of = self.journal._path
        for operation, argument in (
            ("load", _DATABASE),
            ("save", _journal(_change())),
            ("save", _journal()),
            ("remove", _DATABASE),
            ("keep_aside", _DATABASE),
        ):
            held = []

            def path(database_id, held=held):
                held.append(self.journal._lock.locked())
                return path_of(database_id)

            with (
                self.subTest(operation=operation, argument=argument),
                patch.object(self.journal, "_path", path),
            ):
                getattr(self.journal, operation)(argument)
                self.assertEqual(set(held), {True})
                self.assertFalse(self.journal._lock.locked())

    def test_changes_marked_as_forgotten_are_not_loaded_until_the_next_save(self):
        """2026-12-25, owner answer 182: another program holds the file, so the
        ids of the settled changes are noted in a file of their own."""
        both = _journal(_change(_FIRST), _change(_SECOND))
        self.journal.save(both)
        original = self.journal._path(_DATABASE).read_bytes()
        self.journal.mark_forgotten(_DATABASE, {_FIRST})
        self.assertEqual(self.journal.load(_DATABASE), _journal(_change(_SECOND)))
        self.journal.mark_forgotten(_DATABASE, {_SECOND})
        self.assertEqual(self.journal.load(_DATABASE), _journal())
        self.assertEqual(self.journal._path(_DATABASE).read_bytes(), original)
        for settle in (
            lambda: self.journal.save(both),
            lambda: self.journal.save(_journal()),
            lambda: self.journal.remove(_DATABASE),
        ):
            self.journal.save(both)
            self.journal.mark_forgotten(_DATABASE, {_FIRST})
            settle()
            self.assertEqual(
                [path.name for path in self.folder.glob("*forgotten*")], []
            )
        self.journal.save(both)
        self.assertEqual(self.journal.load(_DATABASE), both)

    def test_a_damaged_note_of_forgotten_changes_hides_nothing(self):
        self.journal.save(_journal(_change()))
        self.journal.mark_forgotten(_DATABASE, {_SECOND})
        (note,) = self.folder.glob("*forgotten*")
        for content in (
            b"{",
            b"\xff",
            b"[]",
            b"{}",
            b'{"operation_ids": "' + _FIRST.encode() + b'"}',
            b'{"operation_ids": [1, null, {}]}',
        ):
            with self.subTest(content=content):
                note.write_bytes(content)
                self.assertEqual(self.journal.load(_DATABASE), _journal(_change()))

    def test_a_note_in_use_counts_as_a_file_in_use(self):
        self.journal.save(_journal(_change()))
        self.journal.mark_forgotten(_DATABASE, {_FIRST})
        (note,) = self.folder.glob("*forgotten*")
        program = OtherProgram(note)
        self.addCleanup(program.let_go)
        with self.assertRaises(OSError):
            self.journal.load(_DATABASE)
        self.journal.save(_journal(_change(_SECOND)))
        program.let_go()
        self.assertEqual(self.journal.load(_DATABASE), _journal(_change(_SECOND)))

    def test_a_saved_journal_loads_back_unchanged(self):
        journal = _journal(_change(_FIRST), _change(_SECOND))
        self.journal.save(journal)
        self.assertEqual(self.journal.load(_DATABASE), journal)

    def test_each_database_has_its_own_file_and_nothing_else_is_written(self):
        self.journal.save(_journal(_change()))
        self.journal.save(_journal(_change(), database_id="sql:other"))
        self.assertEqual(len(self.files()), 2)
        self.assertTrue(all(name.endswith(".json") for name in self.files()))
        self.assertIsNone(self.journal.load("sql:never-saved"))

    def test_saving_no_changes_removes_the_file(self):
        self.journal.save(_journal(_change()))
        self.journal.save(_journal())
        self.assertEqual(self.files(), [])
        self.assertIsNone(self.journal.load(_DATABASE))

    def test_a_failed_save_leaves_the_previous_file_byte_for_byte(self):
        self.journal.save(_journal(_change(_FIRST)))
        path = self.journal._path(_DATABASE)
        before = path.read_bytes()
        with (
            patch.object(Path, "replace", side_effect=OSError(28, "disk full")),
            self.assertRaises(OSError),
            self.assertLogs(level="ERROR"),
        ):
            self.journal.save(_journal(_change(_FIRST), _change(_SECOND)))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.files(), [path.name])

    def test_data_that_is_not_canonical_is_refused(self):
        good = ["takeoff", "1001", 8]
        without_guid = _document()
        del without_guid["database_guid"]
        without_token = _document_with_change()
        del without_token["changes"][0]["base_versions"]
        documents = [
            5,
            None,
            [],
            without_guid,
            _document(note="x"),
            _document(version=2),
            _document(database_id=7),
            _document(database_guid=None),
            *(_document(changes=changes) for changes in ({}, None, [5], [None])),
            without_token,
            *(
                _document_with_change(**{field: value})
                for field, value in (
                    ("note", "x"),
                    ("operation_id", 5),
                    ("operation_id", ""),
                    ("operation_id", "not-an-operation"),
                    ("mutation_type", None),
                    ("owning_surface", 5),
                    ("page_uid", 20),
                    ("bid_uid", "8"),
                    ("bid_uid", True),
                    ("saved_at", "1234.5"),
                    ("saved_at", True),
                    ("saved_at", None),
                    ("saved_at", 10**400),
                    ("resources", {}),
                    ("dependency_resources", "x"),
                    ("base_versions", {}),
                    ("base_versions", ["ab"]),
                    ("base_versions", [5]),
                    ("base_versions", [[good]]),
                    ("base_versions", [[good, "00", "x"]]),
                    ("base_versions", [[good, 7]]),
                    *(
                        ("base_versions", [[good, version]])
                        for version in ("", "zz", "0", "00", "00" * 9)
                    ),
                )
            ),
            *(
                _document_with_change(**{field: [resource]})
                for field in ("resources", "dependency_resources")
                for resource in (
                    5,
                    "abc",
                    {"a": 1, "b": 2, "c": 3},
                    ["takeoff", "1001"],
                    ["takeoff", "1001", 8, 1],
                    [5, "1001", 8],
                    ["", "1001", 8],
                    ["takeoff", 1001, 8],
                    ["takeoff", "", 8],
                    ["takeoff", "1001", "8"],
                    ["takeoff", "1001", True],
                    ["takeoff", "1001", 1.5],
                )
            ),
        ]
        for document in documents:
            with self.subTest(document=str(document)[:400]):
                self.store(document)
                with self.assertRaises(ValueError):
                    self.journal.load(_DATABASE)
        (self.folder / _FILE).write_bytes(b"\xff\xfe not json")
        with self.assertRaises(ValueError):
            self.journal.load(_DATABASE)

    def test_data_nested_too_deeply_is_refused(self):
        whole = json.dumps(_document_with_change(payload="@"))
        path = self.folder / _FILE
        for depth in (100, 500, 100_000):
            for opened, closed in (("[", "]"), ('{"a":', "}")):
                with self.subTest(depth=depth, opened=opened):
                    nested = f"{opened * depth}1{closed * depth}"
                    path.write_text(whole.replace('"@"', nested), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        self.journal.load(_DATABASE)
        path.write_bytes(b"[" * 100_000)
        with self.assertRaises(ValueError):
            self.journal.load(_DATABASE)

    def test_a_payload_with_some_nesting_is_read_and_written_again(self):
        payload = 1.5
        for _level in range(20):
            payload = {"a": [payload]}
        self.journal.save(_journal(_change(payload=payload)))
        loaded = self.journal.load(_DATABASE)
        self.assertEqual(loaded, _journal(_change(payload=payload)))
        self.journal.save(loaded)

    def test_a_file_kept_aside_is_renamed_byte_for_byte(self):
        path = self.journal._path(_DATABASE)
        path.write_bytes(b'{"version": 1, "changes": [')
        name = self.journal.keep_aside(_DATABASE)
        self.assertRegex(
            name,
            r"^waiting_sql_changes-9c9813d862a707de\.unreadable-[0-9a-f]{12}\.json$",
        )
        self.assertEqual(
            (self.folder / name).read_bytes(), b'{"version": 1, "changes": ['
        )
        self.assertFalse(path.exists())
        self.assertIsNone(self.journal.load(_DATABASE))
        self.assertEqual(self.journal.keep_aside(_DATABASE), "")


if __name__ == "__main__":
    unittest.main()
