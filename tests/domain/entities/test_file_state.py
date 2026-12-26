import os
import unittest

from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseBackend,
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.entities.file_state import (
    FileEntry,
    FileState,
    deduplicate_entries,
    normalize_path,
)


def _readable(data):
    state, unreadable = FileState.from_saved(data)
    if unreadable:
        raise AssertionError(unreadable)
    return state


class FileStateDatabaseDescriptorTests(unittest.TestCase):
    def test_legacy_file_state_migrates_to_stable_access_descriptor(self):
        raw = {
            "file_entries": [{"file_path": r"C:\data\sample.mdb", "is_checked": True}]
        }
        first = _readable(raw)
        second = _readable(raw)
        self.assertEqual(first.file_entries[0].backend, DatabaseBackend.ACCESS)
        self.assertEqual(
            first.file_entries[0].database_id,
            second.file_entries[0].database_id,
        )
        serialized = first.to_dict()
        self.assertEqual(serialized["version"], 2)
        self.assertIn("database_entries", serialized)
        self.assertEqual(len(first.file_entries), 1)
        self.assertEqual(first.file_entries[0].file_path, r"C:\data\sample.mdb")
        self.assertTrue(first.file_entries[0].is_checked)
        self.assertEqual(_readable(serialized), first)
        self.assertEqual(
            raw,
            {
                "file_entries": [
                    {"file_path": r"C:\data\sample.mdb", "is_checked": True}
                ]
            },
        )

    def test_canonical_file_entry_rejects_non_boolean_checked_state(self):
        descriptor = DatabaseDescriptor.for_access(r"C:\data\sample.mdb")
        with self.assertRaisesRegex(ValueError, "checked state"):
            FileEntry.from_dict(
                {"descriptor": descriptor.to_dict(), "is_checked": "false"}
            )


def _sql_descriptor(server="Srv", database="DB", guid=""):

    return DatabaseDescriptor.for_sql_server(
        SqlServerDatabaseLocation(server=server, database=database, database_guid=guid),
        schema_version=1,
    )


class FileEntryIdentityTests(unittest.TestCase):
    def test_access_entry_exposes_path_identity_and_runtime_locator(self):

        entry = FileEntry("C:/Data/../Jobs/Plan.MDB")
        self.assertIs(entry.is_checked, True)
        self.assertEqual(entry.backend, DatabaseBackend.ACCESS)
        self.assertEqual(entry.file_path, "C:/Data/../Jobs/Plan.MDB")
        self.assertEqual(entry.runtime_locator, "C:/Data/../Jobs/Plan.MDB")
        self.assertEqual(
            entry.normalized_path,
            os.path.normcase(os.path.normpath("C:/Data/../Jobs/Plan.MDB")),
        )
        self.assertEqual(entry.identity_key, f"access:{entry.normalized_path}")
        self.assertEqual(entry.database_id, entry.descriptor.database_id)

    def test_sql_entry_exposes_database_id_identity_and_no_access_path(self):
        descriptor = _sql_descriptor(guid="ABC-DEF")
        entry = FileEntry.for_descriptor(descriptor)
        self.assertIs(entry.is_checked, True)
        self.assertEqual(entry.backend, DatabaseBackend.SQL_SERVER)
        self.assertEqual(entry.file_path, "")
        self.assertEqual(entry.runtime_locator, descriptor.database_id)
        self.assertEqual(entry.normalized_path, descriptor.database_id.casefold())
        self.assertEqual(
            entry.identity_key, f"sql_server:{descriptor.database_id.casefold()}"
        )
        self.assertEqual(entry.database_id, descriptor.database_id)

    def test_same_text_in_different_backends_never_shares_an_identity(self):
        descriptor = _sql_descriptor()
        sql_entry = FileEntry.for_descriptor(descriptor)
        fake_access = FileEntry(descriptor.database_id)
        self.assertNotEqual(sql_entry.identity_key, fake_access.identity_key)
        self.assertTrue(sql_entry.identity_key.startswith("sql_server:"))
        self.assertTrue(fake_access.identity_key.startswith("access:"))

    def test_for_descriptor_defaults_to_checked_and_keyword_controls_it(self):
        descriptor = DatabaseDescriptor.for_access("C:/a.mdb")
        self.assertIs(FileEntry.for_descriptor(descriptor).is_checked, True)
        self.assertIs(
            FileEntry.for_descriptor(descriptor, is_checked=False).is_checked, False
        )
        self.assertIs(FileEntry.for_descriptor(descriptor).descriptor, descriptor)

    def test_with_checked_returns_a_new_entry_sharing_only_the_descriptor(self):
        original = FileEntry("C:/a.mdb", is_checked=True)
        toggled = original.with_checked(False)
        self.assertIsNot(toggled, original)
        self.assertIs(toggled.is_checked, False)
        self.assertIs(original.is_checked, True)
        self.assertIs(toggled.descriptor, original.descriptor)
        self.assertIs(toggled.with_checked(True).is_checked, True)

    def test_default_entry_has_an_empty_access_path(self):
        entry = FileEntry()
        self.assertEqual(entry.file_path, "")
        self.assertIs(entry.is_checked, True)

    def test_entry_round_trips_through_its_dict_for_both_backends(self):
        for entry in (
            FileEntry("C:/a.mdb", is_checked=False),
            FileEntry.for_descriptor(_sql_descriptor(), is_checked=True),
        ):
            with self.subTest(backend=entry.backend):
                data = entry.to_dict()
                self.assertEqual(set(data), {"descriptor", "is_checked"})
                self.assertEqual(data["is_checked"], entry.is_checked)
                self.assertEqual(FileEntry.from_dict(data), entry)


class FileEntryFromDictValidationTests(unittest.TestCase):
    def failure(self, data):
        with self.assertRaises(ValueError) as raised:
            FileEntry.from_dict(data)
        return str(raised.exception)

    def test_descriptor_entry_with_extra_or_missing_keys_is_rejected(self):
        descriptor = DatabaseDescriptor.for_access("C:/a.mdb").to_dict()
        self.assertEqual(
            self.failure({"descriptor": descriptor, "is_checked": True, "x": 1}),
            "Saved database entry has an unsupported format",
        )
        self.assertEqual(
            self.failure({"descriptor": descriptor}),
            "Saved database entry has an unsupported format",
        )

    def test_legacy_entry_accepts_only_path_and_checked_keys(self):
        entry = FileEntry.from_dict({"file_path": "C:/a.mdb", "is_checked": False})
        self.assertEqual((entry.file_path, entry.is_checked), ("C:/a.mdb", False))
        message = "Saved Access database entry has an unsupported format"
        self.assertEqual(self.failure({"file_path": "C:/a.mdb"}), message)
        self.assertEqual(
            self.failure({"file_path": "C:/a.mdb", "is_checked": True, "x": 1}), message
        )
        self.assertEqual(self.failure({"descriptor": 5, "is_checked": True}), message)

    def test_legacy_path_must_be_text_and_checked_state_must_be_boolean(self):
        self.assertEqual(
            self.failure({"file_path": 5, "is_checked": True}),
            "Saved Access database file_path value is invalid",
        )
        for checked in (1, 0, None, "true"):
            with self.subTest(checked=checked):
                self.assertEqual(
                    self.failure({"file_path": "C:/a.mdb", "is_checked": checked}),
                    "Saved database checked state is invalid",
                )


class SavedFileStateTests(unittest.TestCase):
    def test_a_file_without_a_list_of_files_is_unreadable_unless_it_is_empty(self):
        self.assertEqual(FileState.from_saved({}), (FileState(), ()))
        self.assertEqual(
            FileState.from_saved({"other": 1}), (FileState(), ("file_entries",))
        )
        for key in ("file_entries", "database_entries"):
            for value in (None, "C:/a.mdb", {"a": 1}):
                with self.subTest(key=key, value=value):
                    saved = {"version": 2, key: value}
                    self.assertEqual(FileState.from_saved(saved), (FileState(), (key,)))

    def test_another_version_is_reported_and_its_readable_files_stay(self):
        entry = FileEntry("C:/a.mdb")
        for version in ({}, {"version": 1}, {"version": "2"}, {"version": 3}):
            with self.subTest(version=version):
                state, unreadable = FileState.from_saved(
                    {**version, "database_entries": [entry.to_dict()]}
                )
                self.assertEqual(state.file_entries, [entry])
                self.assertEqual(
                    unreadable, ("Saved database entries use an unsupported version",)
                )

    def test_unreadable_entries_are_named_by_their_place_and_the_others_stay(self):
        good = FileEntry("C:/a.mdb", is_checked=False)
        other = FileEntry("C:/b.mdb").to_dict()
        damaged = {**other, "descriptor": {**other["descriptor"], "backend": "x"}}
        state, unreadable = FileState.from_saved(
            {
                "version": 2,
                "database_entries": ["C:/c.mdb", good.to_dict(), damaged, None, 5],
            }
        )
        self.assertEqual(state.file_entries, [good])
        self.assertEqual(unreadable, ("entry 1", "entry 3", "entry 4", "entry 5"))
        state, unreadable = FileState.from_saved({"file_entries": [None, "C:/a.mdb"]})
        self.assertEqual(state.file_entries, [FileEntry("C:/a.mdb")])
        self.assertEqual(unreadable, ("entry 1",))

    def test_legacy_file_entries_accept_objects_and_bare_paths_and_deduplicate(self):
        state = _readable(
            {
                "file_entries": [
                    "C:/a.mdb",
                    {"file_path": "c:/A.MDB", "is_checked": False},
                    {"file_path": "C:/b.mdb", "is_checked": False},
                ]
            }
        )
        self.assertEqual(
            [(e.file_path, e.is_checked) for e in state.file_entries],
            [("C:/a.mdb", True), ("C:/b.mdb", False)],
        )

    def test_database_entries_take_precedence_over_legacy_entries(self):
        state = _readable(
            {
                "version": 2,
                "database_entries": [FileEntry("C:/new.mdb").to_dict()],
                "file_entries": ["C:/old.mdb"],
            }
        )
        self.assertEqual([e.file_path for e in state.file_entries], ["C:/new.mdb"])

    def test_to_dict_is_versioned_and_round_trips(self):
        state = FileState(
            file_entries=[
                FileEntry("C:/a.mdb", is_checked=False),
                FileEntry.for_descriptor(_sql_descriptor()),
            ]
        )
        data = state.to_dict()
        self.assertEqual(data["version"], 2)
        self.assertEqual(
            data["database_entries"], [entry.to_dict() for entry in state.file_entries]
        )
        self.assertEqual(_readable(data), state)


class FileStateContainsAndDeduplicateTests(unittest.TestCase):
    def test_contains_path_matches_normalized_spelling_for_access_entries_only(self):
        state = FileState(
            file_entries=[
                FileEntry("C:/jobs/Plan.mdb"),
                FileEntry.for_descriptor(_sql_descriptor()),
            ]
        )
        self.assertIs(state.contains_path("C:/jobs/Plan.mdb"), True)
        self.assertIs(state.contains_path("c:\\jobs\\.\\PLAN.MDB"), True)
        self.assertIs(state.contains_path("C:/jobs/other.mdb"), False)
        self.assertIs(FileState().contains_path("C:/jobs/Plan.mdb"), False)

    def test_normalize_path_collapses_segments_and_case(self):

        self.assertEqual(
            normalize_path("C:/A/./B/../Plan.MDB"),
            os.path.normcase(os.path.normpath("C:/A/./B/../Plan.MDB")),
        )
        self.assertEqual(
            normalize_path("C:/A/B/../Plan.MDB"), normalize_path("c:/a/plan.mdb")
        )

    def test_deduplicate_keeps_first_position_and_checks_if_any_duplicate_is_checked(
        self,
    ):

        entries = [
            FileEntry("C:/a.mdb", is_checked=False),
            FileEntry("C:/b.mdb", is_checked=False),
            FileEntry("c:/A.mdb", is_checked=True),
            FileEntry("C:/b.mdb", is_checked=False),
        ]
        result = deduplicate_entries(entries)
        self.assertEqual(
            [(e.file_path, e.is_checked) for e in result],
            [("C:/a.mdb", True), ("C:/b.mdb", False)],
        )
        # The input entries are never mutated.
        self.assertEqual([e.is_checked for e in entries], [False, False, True, False])

    def test_deduplicate_never_unchecks_an_already_checked_first_entry(self):

        result = deduplicate_entries(
            [
                FileEntry("C:/a.mdb", is_checked=True),
                FileEntry("C:/A.mdb", is_checked=False),
                FileEntry("C:/a.mdb", is_checked=True),
            ]
        )
        self.assertEqual(
            [(e.file_path, e.is_checked) for e in result], [("C:/a.mdb", True)]
        )

    def test_deduplicate_treats_sql_ids_case_insensitively_and_separately_from_paths(
        self,
    ):

        descriptor = _sql_descriptor()
        upper = DatabaseDescriptor(
            database_id=descriptor.database_id.upper(),
            backend=descriptor.backend,
            display_name="Other name",
            location=descriptor.location,
            schema_version=1,
        )
        result = deduplicate_entries(
            [
                FileEntry.for_descriptor(descriptor, is_checked=False),
                FileEntry.for_descriptor(upper, is_checked=True),
                FileEntry("C:/a.mdb"),
            ]
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].backend, DatabaseBackend.SQL_SERVER)
        self.assertIs(result[0].is_checked, True)
