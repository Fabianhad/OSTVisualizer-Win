"""The waiting SQL change journal (2026-12-21, Phase F): one JSON file per
database in the settings folder, replaced atomically, read strictly, and kept
aside byte for byte when it cannot be used."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import ResourceRef
from ost_visualizer.application.dtos.waiting_sql_change_dtos import (
    WaitingSqlChange,
    WaitingSqlChangeJournal,
)
from ost_visualizer.infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)

_DATABASE = "sql:4c1d7a52-0d0e-4bb4-9e1f-3a9b5f2c8e11"
_TAKEOFF = ResourceRef("takeoff", "1001", 8)


def _change(operation_id="op-1", payload=None):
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


class JsonWaitingSqlChangeJournalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.journal = JsonWaitingSqlChangeJournal(self.folder)

    def files(self):
        return sorted(path.name for path in self.folder.iterdir())

    def test_a_saved_journal_loads_back_unchanged(self):
        journal = _journal(_change("op-1"), _change("op-2"))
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
        self.journal.save(_journal(_change("op-1")))
        path = self.journal._path(_DATABASE)
        before = path.read_bytes()
        with (
            patch.object(Path, "replace", side_effect=OSError(28, "disk full")),
            self.assertRaises(OSError),
            self.assertLogs(level="ERROR"),
        ):
            self.journal.save(_journal(_change("op-1"), _change("op-2")))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.files(), [path.name])

    def test_data_that_is_not_canonical_is_refused(self):
        self.journal.save(_journal(_change()))
        path = self.journal._path(_DATABASE)
        good = json.loads(path.read_text(encoding="utf-8"))
        broken = []
        extra = json.loads(json.dumps(good))
        extra["changes"][0]["note"] = "x"
        broken.append(extra)
        bid = json.loads(json.dumps(good))
        bid["changes"][0]["bid_uid"] = True
        broken.append(bid)
        resource = json.loads(json.dumps(good))
        resource["changes"][0]["resources"] = [["takeoff", "", 8]]
        broken.append(resource)
        version = json.loads(json.dumps(good))
        version["version"] = 2
        broken.append(version)
        token = json.loads(json.dumps(good))
        token["changes"][0]["base_versions"] = [[["takeoff", "1001", 8], 7]]
        broken.append(token)
        for data in broken:
            with self.subTest(data=data):
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.journal.load(_DATABASE)
        path.write_bytes(b"\xff\xfe not json")
        with self.assertRaises(ValueError):
            self.journal.load(_DATABASE)

    def test_a_file_kept_aside_is_renamed_byte_for_byte(self):
        path = self.journal._path(_DATABASE)
        path.write_bytes(b'{"version": 1, "changes": [')
        name = self.journal.keep_aside(_DATABASE)
        self.assertIn(".unreadable-", name)
        self.assertEqual(
            (self.folder / name).read_bytes(), b'{"version": 1, "changes": ['
        )
        self.assertFalse(path.exists())
        self.assertIsNone(self.journal.load(_DATABASE))
        self.assertEqual(self.journal.keep_aside(_DATABASE), "")


if __name__ == "__main__":
    unittest.main()
