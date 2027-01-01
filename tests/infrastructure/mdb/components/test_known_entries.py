import contextlib
import tempfile
import unittest
import uuid
from pathlib import Path

import pyodbc

from ost_visualizer.application.dtos.collaboration_dtos import (
    ChangeOperation,
    DatabaseMutationRequest,
    MutationOutcomeStatus,
    ResourceRef,
)
from ost_visualizer.application.dtos.known_entry import KnownEntry
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    ReplacedEntryError,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.connection_manager import MdbConnectionManager
from ost_visualizer.infrastructure.mdb.database_creator import DatabaseCreator
from tests.helpers.mdb.schema_support import _connect_mdb
from tests.integration.ai_takeoff.access_app_support import in_access_child

_NAMES_SQL = {
    "bid": "SELECT [UID], [JobName] FROM [Bids] ORDER BY [UID]",
    "project": "SELECT [UID], [Name] FROM [BidProjects] WHERE [UID] > 1 ORDER BY [UID]",
}
_RENAME_SQL = {
    "bid": "UPDATE [Bids] SET [JobName] = ? WHERE [UID] = ?",
    "project": "UPDATE [BidProjects] SET [Name] = ? WHERE [UID] = ?",
}
_DELETE_SQL = {
    "bid": "DELETE FROM [Bids] WHERE [UID] = ?",
    "project": "DELETE FROM [BidProjects] WHERE [UID] = ?",
}
_INSERT_SQL = {
    "bid": "INSERT INTO [Bids] ([JobName], [UID]) VALUES (?, ?)",
    "project": "INSERT INTO [BidProjects] ([Name], [UID]) VALUES (?, ?)",
}


class KnownEntriesTests(unittest.TestCase):
    @contextlib.contextmanager
    def opened(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "names.mdb"
            self.assertTrue(DatabaseCreator().create_database(path, "Names"))
            self.path = str(path)
            for kind in ("bid", "project"):
                self.elsewhere((_INSERT_SQL[kind], "Other", 8))
                self.elsewhere((_INSERT_SQL[kind], "Old", 9))
            connections = MdbConnectionManager()
            self.writer = DatabaseProjectWriter(
                connections, DatabaseDescriptorRegistry(), object(), object()
            )
            self.connections = connections
            try:
                yield
            finally:
                connections.close()

    def elsewhere(self, *statements):
        with contextlib.closing(_connect_mdb(self.path)) as connection:
            for sql, *values in statements:
                connection.cursor().execute(sql, *values)
            connection.commit()

    def stored(self, kind):
        with contextlib.closing(_connect_mdb(self.path)) as connection:
            rows = connection.cursor().execute(_NAMES_SQL[kind]).fetchall()
            return [tuple(row) for row in rows]

    def look(self, kind):
        with self.connections.connection(self.path) as connection:
            rows = connection.cursor().execute(_NAMES_SQL[kind]).fetchall()
            return [tuple(row) for row in rows]

    def save(self, kind, known_name, new_name, uid="9"):
        """Rename one entry as a command does whose list shows known_name."""
        resource = ResourceRef(kind, uid, int(uid) if kind == "bid" else None)

        def rename(recorder):
            self.runs += 1
            with self.writer._connection(self.path) as connection:
                connection.cursor().execute(_RENAME_SQL[kind], new_name, int(uid))
            recorder.record(resource, ChangeOperation.UPDATE)
            return True

        self.runs = 0
        return self.writer.execute(
            DatabaseMutationRequest(
                database_id=self.path,
                session_id="",
                operation_id=str(uuid.uuid4()),
                mutation_type="project_write",
                request_hash="0" * 64,
                resources=(resource,),
                known_entries=(KnownEntry(kind, uid, known_name),),
            ),
            rename,
        )

    def assert_refused(self, kind, known_name):
        before = self.stored(kind)
        with self.assertRaises(ReplacedEntryError) as refused:
            self.save(kind, known_name, "Mine")
        self.assertEqual(
            str(refused.exception),
            "Your change was not saved, because the project or bid it belongs to was "
            "renamed, deleted or replaced elsewhere.",
        )
        self.assertEqual(self.runs, 0)
        self.assertEqual(self.stored(kind), before)

    def assert_saved(self, kind, known_name, new_name):
        result = self.save(kind, known_name, new_name)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.runs, 1)
        self.assertEqual(self.stored(kind), [(8, "Other"), (9, new_name)])

    @in_access_child
    def test_an_entry_replaced_right_after_the_program_read_it_is_never_changed(self):
        for kind in ("bid", "project"):
            with self.subTest(kind=kind), self.opened():
                self.look(kind)
                self.elsewhere((_DELETE_SQL[kind], 9), (_INSERT_SQL[kind], "New", 9))
                self.assert_refused(kind, "Old")
                self.assertEqual(self.look(kind), [(8, "Other"), (9, "New")])
                self.elsewhere((_DELETE_SQL[kind], 9))
                self.assert_refused(kind, "New")

    @in_access_child
    def test_a_change_of_another_entry_holds_nothing_back(self):
        for kind in ("bid", "project"):
            with self.subTest(kind=kind), self.opened():
                self.look(kind)
                self.elsewhere((_RENAME_SQL[kind], "Elsewhere", 8))
                self.save(kind, "Old", "Mine")
                self.assertEqual(self.stored(kind), [(8, "Elsewhere"), (9, "Mine")])

    @in_access_child
    def test_the_name_this_program_stored_counts_until_the_list_is_read_again(self):
        for kind in ("bid", "project"):
            with self.subTest(kind=kind), self.opened():
                self.assert_saved(kind, "Old", "Mine")
                self.assert_saved(kind, "Old", "Mine too")
                self.assert_saved(kind, None, "Mine again")
                self.elsewhere((_RENAME_SQL[kind], "Theirs", 9))
                self.assert_refused(kind, "Old")

    @in_access_child
    def test_an_older_name_of_this_program_does_not_count_for_a_newer_list(self):
        for kind in ("bid", "project"):
            with self.subTest(kind=kind), self.opened():
                self.assert_saved(kind, "Old", "Mine")
                self.elsewhere((_RENAME_SQL[kind], "Theirs", 9))
                self.look(kind)
                self.elsewhere((_DELETE_SQL[kind], 9), (_INSERT_SQL[kind], "Mine", 9))
                self.assert_refused(kind, "Theirs")

    def execute(self, known_entries, operation):
        return self.writer.execute(
            DatabaseMutationRequest(
                database_id=self.path,
                session_id="",
                operation_id=str(uuid.uuid4()),
                mutation_type="project_write",
                request_hash="0" * 64,
                known_entries=known_entries,
            ),
            operation,
        )

    def run_sql(self, sql, *values):
        with self.writer._connection(self.path) as connection:
            connection.cursor().execute(sql, *values)

    @in_access_child
    def test_an_entry_this_program_just_made_is_compared_before_the_list_shows_it(self):
        for kind in ("bid", "project"):
            with self.subTest(kind=kind), self.opened():

                def create(recorder, kind=kind):
                    self.run_sql(_INSERT_SQL[kind], "Copy", 10)
                    recorder.record(
                        ResourceRef(kind, "10", 10 if kind == "bid" else None),
                        ChangeOperation.CREATE,
                    )

                self.execute((), create)
                self.elsewhere((_RENAME_SQL[kind], "Theirs", 10))
                before = self.stored(kind)
                with self.assertRaises(ReplacedEntryError):
                    self.save(kind, None, "Mine", uid="10")
                self.assertEqual(self.stored(kind), before)

    @in_access_child
    def test_a_change_of_part_of_a_bid_that_renames_it_does_not_block_the_next(self):
        with self.opened():
            self.execute(
                (KnownEntry("bid", "9", "Old"),),
                lambda _recorder: self.run_sql(
                    _RENAME_SQL["bid"], "Cover Sheet name", 9
                ),
            )
            self.assert_saved("bid", "Old", "Mine")

    @in_access_child
    def test_nobody_can_change_the_compared_entry_before_the_save_ends(self):
        for kind in ("bid", "project"):
            with self.subTest(kind=kind), self.opened():

                def replace(_recorder, kind=kind):
                    with self.assertRaises(pyodbc.Error):
                        self.elsewhere((_RENAME_SQL[kind], "Elsewhere", 9))

                self.execute((KnownEntry(kind, "9", "Old"),), replace)
                self.assertEqual(self.stored(kind), [(8, "Other"), (9, "Old")])

    @in_access_child
    def test_an_entry_after_one_the_list_never_showed_is_still_compared(self):
        with self.opened():
            entries = (KnownEntry("bid", "8"), KnownEntry("project", "9", "Older"))
            with self.assertRaises(ReplacedEntryError):
                self.execute(entries, lambda _recorder: self.fail("saved"))

    @in_access_child
    def test_an_entry_the_list_never_showed_is_not_compared(self):
        with self.opened():
            self.assert_saved("bid", None, "Mine")


if __name__ == "__main__":
    unittest.main()
