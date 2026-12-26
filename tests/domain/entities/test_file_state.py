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
    def test_canonical_file_entry_rejects_non_boolean_checked_state(self):
        descriptor = DatabaseDescriptor.for_access(r"C:\data\sample.mdb")
        for checked in ("false", 1, 0, None):
            with (
                self.subTest(checked=checked),
                self.assertRaisesRegex(ValueError, "checked state"),
            ):
                FileEntry.from_dict(
                    {"descriptor": descriptor.to_dict(), "is_checked": checked}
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

    def test_an_entry_without_a_descriptor_object_is_rejected(self):
        for data in (
            {"file_path": "C:/a.mdb", "is_checked": True},
            {"descriptor": 5, "is_checked": True},
            {"is_checked": True},
        ):
            with self.subTest(data=data):
                self.assertEqual(
                    self.failure(data), "Saved database entry has an unsupported format"
                )


class SavedFileStateTests(unittest.TestCase):
    def test_a_file_without_a_list_of_files_is_unreadable_unless_it_is_empty(self):
        self.assertEqual(FileState.from_saved({}), (FileState(), ()))
        self.assertEqual(
            FileState.from_saved({"version": 2}), (FileState(), ("database_entries",))
        )
        for value in (None, "C:/a.mdb", {"a": 1}):
            with self.subTest(value=value):
                saved = {"version": 2, "database_entries": value}
                self.assertEqual(
                    FileState.from_saved(saved), (FileState(), ("database_entries",))
                )

    def test_the_old_formats_of_the_list_are_not_read(self):
        old_entry = {"file_path": "C:/a.mdb", "is_checked": True}
        self.assertEqual(
            FileState.from_saved({"file_entries": [old_entry, "C:/b.mdb"]}),
            (
                FileState(),
                (
                    "Saved database entries use an unsupported version",
                    "database_entries",
                ),
            ),
        )
        self.assertEqual(
            FileState.from_saved(
                {"version": 2, "database_entries": [old_entry, "C:/b.mdb"]}
            ),
            (FileState(), ("entry 1", "entry 2")),
        )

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

    def test_saved_entries_of_the_same_file_become_one(self):
        entries = [
            FileEntry("C:/a.mdb"),
            FileEntry("c:/A.MDB", is_checked=False),
            FileEntry("C:/b.mdb", is_checked=False),
        ]
        state = _readable(FileState(entries).to_dict())
        self.assertEqual(
            [(e.file_path, e.is_checked) for e in state.file_entries],
            [("C:/a.mdb", True), ("C:/b.mdb", False)],
        )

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
