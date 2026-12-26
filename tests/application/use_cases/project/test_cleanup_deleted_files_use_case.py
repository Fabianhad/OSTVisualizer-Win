import contextlib
import logging
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.application.use_cases.project.cleanup_deleted_files_use_case import (
    CleanupDeletedFilesUseCase,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.entities.file_state import FileEntry, FileState
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1

USE_CASE = "ost_visualizer.application.use_cases.project.cleanup_deleted_files_use_case"


class _FileStateRepository:
    def __init__(self, state=None, load_error=None, save_error=None):
        self.state = state
        self.load_error = load_error
        self.save_error = save_error
        self.saved = []
        self.steps = []

    @contextlib.contextmanager
    def saving_alone(self):
        self.steps.append("lock")
        try:
            yield
        finally:
            self.steps.append("unlock")

    def load(self):
        self.steps.append("load")
        if self.load_error is not None:
            raise self.load_error
        return self.state

    def save(self, state):
        self.steps.append("save")
        if self.save_error is not None:
            raise self.save_error
        self.saved.append(list(state.file_entries))


def _sql_entry(database="OSTV"):
    return FileEntry.for_descriptor(
        DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(
                server="server\\instance",
                database=database,
            ),
            schema_version=SQL_SCHEMA_V1.version,
        )
    )


class CleanupDeletedFilesUseCaseDatabaseDescriptorTests(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.existing_path = os.path.join(self._directory.name, "existing.mdb")
        with open(self.existing_path, "wb"):
            pass
        self.missing_path = os.path.join(self._directory.name, "missing.mdb")
        self.assertFalse(os.path.exists(self.missing_path))

    def test_missing_access_cleanup_retains_saved_sql_descriptors(self):
        sql_entry = _sql_entry()
        existing_access = FileEntry(file_path=self.existing_path)
        missing_access = FileEntry(file_path=self.missing_path)
        cleaned, removed = CleanupDeletedFilesUseCase(object()).execute(
            [missing_access, sql_entry, existing_access]
        )
        self.assertEqual(cleaned, [sql_entry, existing_access])
        self.assertEqual(removed, 1)

    def test_entries_on_a_drive_that_is_away_stay_in_the_list(self):
        drive = next(
            f"{letter}:"
            for letter in "QRSTUVWXYZ"
            if not os.path.exists(f"{letter}:{os.sep}")
        )
        away = FileEntry(file_path=f"{drive}{os.sep}jobs{os.sep}a.mdb")
        gone = FileEntry(file_path=self.missing_path)
        folder_gone = FileEntry(
            file_path=os.path.join(self._directory.name, "no folder", "a.mdb")
        )
        cleaned, removed = CleanupDeletedFilesUseCase(object()).execute(
            [away, gone, folder_gone]
        )
        self.assertEqual(cleaned, [away])
        self.assertEqual(removed, 2)

    def test_a_network_share_that_is_away_is_asked_once(self):
        share = f"{os.sep * 2}server{os.sep}jobs"
        entries = [
            FileEntry(file_path=f"{share}{os.sep}{name}.mdb") for name in ("a", "b")
        ]
        asked = []

        def answer(path):
            asked.append(path)
            return reachable

        with (
            patch(f"{USE_CASE}.os.stat", side_effect=FileNotFoundError),
            patch(f"{USE_CASE}.os.path.exists", side_effect=answer),
        ):
            for reachable, left in ((False, entries), (True, [])):
                with self.subTest(reachable=reachable):
                    asked.clear()
                    cleaned, _removed = CleanupDeletedFilesUseCase(object()).execute(
                        entries
                    )
                    self.assertEqual(cleaned, left)
                    self.assertEqual(asked, [share + os.sep])

    def test_an_entry_that_cannot_be_checked_stays_in_the_list(self):
        entry = FileEntry(file_path=self.missing_path)
        with patch(f"{USE_CASE}.os.stat", side_effect=PermissionError(13, "denied")):
            cleaned, removed = CleanupDeletedFilesUseCase(object()).execute([entry])
        self.assertEqual((cleaned, removed), ([entry], 0))

    def test_a_path_that_no_system_accepts_is_removed(self):
        entry = FileEntry(file_path="bad\0name.mdb")
        self.assertEqual(CleanupDeletedFilesUseCase(object()).execute([entry]), ([], 1))

    def test_cleanup_with_nothing_missing_removes_nothing(self):
        entries = [FileEntry(file_path=self.existing_path), _sql_entry()]
        cleaned, removed = CleanupDeletedFilesUseCase(object()).execute(entries)
        self.assertEqual(cleaned, entries)
        self.assertEqual(removed, 0)

    def test_execute_and_save_persists_only_when_entries_were_removed(self):
        sql_entry = _sql_entry()
        existing_access = FileEntry(file_path=self.existing_path)
        repository = _FileStateRepository(
            FileState(
                [
                    FileEntry(file_path=self.missing_path),
                    sql_entry,
                    existing_access,
                ]
            )
        )
        use_case = CleanupDeletedFilesUseCase(repository)
        self.assertEqual(use_case.execute_and_save(), 1)
        self.assertEqual(repository.saved, [[sql_entry, existing_access]])
        unchanged = _FileStateRepository(
            FileState([existing_access, sql_entry]),
        )
        self.assertEqual(CleanupDeletedFilesUseCase(unchanged).execute_and_save(), 0)
        self.assertEqual(unchanged.steps, ["load"])
        empty = _FileStateRepository(FileState([]))
        self.assertEqual(CleanupDeletedFilesUseCase(empty).execute_and_save(), 0)
        self.assertEqual(empty.saved, [])

    def test_the_list_is_read_again_and_saved_in_one_step(self):
        missing = FileEntry(file_path=self.missing_path)
        existing = FileEntry(file_path=self.existing_path)
        added_elsewhere = _sql_entry()
        repository = _FileStateRepository(FileState([missing, existing]))

        def the_other_copy_adds_a_file(path):
            repository.state = FileState([missing, existing, added_elsewhere])
            self.assertEqual(repository.steps, ["load"])
            return os.lstat(path)

        with patch(f"{USE_CASE}.os.stat", the_other_copy_adds_a_file):
            self.assertEqual(
                CleanupDeletedFilesUseCase(repository).execute_and_save(), 1
            )
        self.assertEqual(repository.saved, [[existing, added_elsewhere]])
        self.assertEqual(repository.steps, ["load", "lock", "load", "save", "unlock"])

    def test_a_file_the_other_copy_already_removed_is_not_saved_again(self):
        existing = FileEntry(file_path=self.existing_path)
        repository = _FileStateRepository(
            FileState([FileEntry(file_path=self.missing_path), existing])
        )

        def the_other_copy_removes_it(path):
            repository.state = FileState([existing])
            return os.lstat(path)

        with patch(f"{USE_CASE}.os.stat", the_other_copy_removes_it):
            self.assertEqual(
                CleanupDeletedFilesUseCase(repository).execute_and_save(), 0
            )
        self.assertEqual(repository.steps, ["load", "lock", "load", "unlock"])

    def test_a_list_another_copy_keeps_saving_is_not_changed(self):
        repository = _FileStateRepository(
            FileState([FileEntry(file_path=self.missing_path)])
        )
        repository.saving_alone = Mock(side_effect=PermissionError(13, "in use"))
        with self.assertLogs(USE_CASE, "ERROR"):
            self.assertEqual(
                CleanupDeletedFilesUseCase(repository).execute_and_save(), 0
            )
        self.assertEqual(repository.saved, [])

    def test_execute_and_save_reports_zero_on_load_or_save_failure(self):
        logger = logging.getLogger("test.cleanup_deleted_files")
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        for error in (FileNotFoundError(), OSError("unreadable"), ValueError("bad")):
            with self.subTest(load_error=type(error).__name__):
                repository = _FileStateRepository(load_error=error)
                with self.assertLogs(logger, "WARNING") as logs:
                    removed = CleanupDeletedFilesUseCase(
                        repository, logger
                    ).execute_and_save()
                self.assertEqual(removed, 0)
                self.assertIn("Could not load file state", logs.output[0])
                self.assertEqual(repository.saved, [])
        repository = _FileStateRepository(
            FileState([FileEntry(file_path=self.missing_path)]),
            save_error=OSError("read-only"),
        )
        self.assertEqual(
            CleanupDeletedFilesUseCase(repository, logger).execute_and_save(), 0
        )
