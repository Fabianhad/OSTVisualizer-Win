"""The keeper of changes waiting for a dropped connection (2026-12-21,
Phase F): it journals each waiting change with the item versions it was made
against, at most 64 of them, forgets a change once it is settled, and on the
next start hands back the ones at most 10 minutes old; an unusable journal is
kept aside with one WARNING that names no change data."""

import logging
import tempfile
import unittest
import uuid
from pathlib import Path

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    ConcurrencyToken,
    QueuedMutationRequest,
    ResourceRef,
)
from ost_visualizer.application.dtos.waiting_sql_change_dtos import (
    WAITING_SQL_CHANGES_MAX_COUNT,
    WAITING_SQL_CHANGES_MAX_SECONDS,
)
from ost_visualizer.application.services import waiting_sql_change_keeper
from ost_visualizer.application.services.waiting_sql_change_keeper import (
    WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES,
    WaitingSqlChangeKeeper,
    waiting_change_kinds,
)
from ost_visualizer.infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)

_DATABASE = "sql:4c1d7a52-0d0e-4bb4-9e1f-3a9b5f2c8e11"


def _id(name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def _name(operation_id, names=("op-1", "op-2", "old", "new", "big", "odd")):
    return {_id(name): name for name in names}.get(operation_id, operation_id)


_GUID = "4C1D7A52-0D0E-4BB4-9E1F-3A9B5F2C8E11"
_NOTE_TEXT = "Secret note 9137"


class _Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class _BrokenJournal:
    def __init__(self, journal):
        self.journal = journal
        self.broken = False

    def load(self, database_id):
        return self.journal.load(database_id)

    def save(self, journal):
        if self.broken:
            raise OSError(28, "disk full")
        self.journal.save(journal)

    def remove(self, database_id):
        self.journal.remove(database_id)

    def keep_aside(self, database_id):
        return self.journal.keep_aside(database_id)


def _request(operation_id, uid="1001", payload=None, database_id=_DATABASE):
    return QueuedMutationRequest(
        database_id=database_id,
        operation_id=_id(operation_id),
        mutation_type=CollaborationMutationType.ANNOTATION_UPDATE,
        owning_surface="main-plan",
        resources=(ResourceRef("annotation", f"text/{uid}", 8),),
        bid_uid=8,
        payload=payload if payload is not None else {"text": _NOTE_TEXT},
    )


def _base(uid="1001", version=7):
    return (
        (
            ResourceRef("annotation", f"text/{uid}", 8),
            ConcurrencyToken(version.to_bytes(8, "big")),
        ),
    )


class WaitingSqlChangeKeeperTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.clock = _Clock()
        self.journal = _BrokenJournal(JsonWaitingSqlChangeJournal(self.folder))
        self.keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)

    def restarted(self):
        return WaitingSqlChangeKeeper(
            _BrokenJournal(JsonWaitingSqlChangeJournal(self.folder)), clock=self.clock
        )

    def test_a_kept_change_survives_a_restart_with_its_versions(self):
        self.assertTrue(self.keeper.keep(_GUID, _request("op-1"), _base()))
        fresh, expired = self.restarted().restore(_DATABASE, _GUID.lower())
        self.assertEqual(expired, ())
        (change,) = fresh
        self.assertEqual(_name(change.operation_id), "op-1")
        self.assertEqual(change.payload, {"text": _NOTE_TEXT})
        self.assertEqual(
            change.base_versions,
            ((ResourceRef("annotation", "text/1001", 8), "0000000000000007"),),
        )

    def test_a_forgotten_change_is_not_restored_and_the_last_one_removes_the_file(
        self,
    ):
        self.keeper.keep(_GUID, _request("op-1"), _base())
        self.keeper.keep(_GUID, _request("op-2", "1002"), _base("1002"))
        self.keeper.forget(_id("op-1"))
        fresh, _expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual([_name(change.operation_id) for change in fresh], ["op-2"])
        self.keeper.forget(_id("op-2"))
        self.keeper.forget(_id("op-unknown"))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_journal_refuses_a_change_past_the_bound(self):
        for index in range(WAITING_SQL_CHANGES_MAX_COUNT):
            self.assertTrue(self.keeper.keep(_GUID, _request(f"op-{index}"), ()))
        self.assertFalse(self.keeper.keep(_GUID, _request("op-over"), ()))
        self.assertTrue(self.keeper.keep(_GUID, _request("op-0"), ()))
        fresh, _expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual(len(fresh), WAITING_SQL_CHANGES_MAX_COUNT)

    def test_changes_older_than_the_age_bound_come_back_as_expired(self):
        self.keeper.keep(_GUID, _request("old"), ())
        self.clock.now += WAITING_SQL_CHANGES_MAX_SECONDS - 1
        self.keeper.keep(_GUID, _request("new", "1002"), ())
        self.clock.now += 2
        restarted = self.restarted()
        fresh, expired = restarted.restore(_DATABASE, _GUID)
        self.assertEqual([_name(change.operation_id) for change in fresh], ["new"])
        self.assertEqual([_name(change.operation_id) for change in expired], ["old"])
        fresh, expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual(
            ([_name(c.operation_id) for c in fresh], expired), (["new"], ())
        )

    def test_a_payload_past_the_size_bound_is_journaled_without_it(self):
        self.keeper.keep(
            _GUID,
            _request(
                "big",
                payload={"image": "x" * (WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES + 1)},
            ),
            (),
        )
        self.keeper.keep(
            _GUID,
            _request("new", "1002", payload={"image": "x" * 1000}),
            (),
        )
        fresh, _expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual(
            {_name(change.operation_id): change.payload for change in fresh},
            {"big": None, "new": {"image": "x" * 1000}},
        )

    def test_a_journal_that_cannot_be_written_keeps_the_change_and_warns_once(self):
        self.journal.broken = True
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.assertTrue(self.keeper.keep(_GUID, _request("op-1"), _base()))
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(_NOTE_TEXT, logs.output[0])
        self.journal.broken = False
        self.keeper.keep(_GUID, _request("op-2", "1002"), ())
        fresh, _expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual(
            sorted(_name(change.operation_id) for change in fresh), ["op-1", "op-2"]
        )

    def test_an_unusable_journal_is_kept_aside_with_one_warning_and_no_data(self):
        self.keeper.keep(_GUID, _request("op-1"), _base())
        path = next(self.folder.iterdir())
        original = path.read_bytes()
        for name, database_id, guid in (
            (
                "another database guid",
                _DATABASE,
                "0b5e0a6f-1111-2222-3333-444455556666",
            ),
            ("corrupt", _DATABASE, _GUID),
        ):
            with self.subTest(name):
                data = original if name != "corrupt" else original[:-7]
                path.write_bytes(data)
                with self.assertLogs(
                    waiting_sql_change_keeper.logger, "WARNING"
                ) as logs:
                    self.assertEqual(
                        self.restarted().restore(database_id, guid), ((), ())
                    )
                self.assertEqual(len(logs.records), 1)
                self.assertNotIn(_NOTE_TEXT, "".join(logs.output))
                self.assertFalse(path.exists())
                aside = [p for p in self.folder.iterdir() if ".unreadable-" in p.name]
                self.assertEqual([p.read_bytes() for p in aside][-1:], [data])
                for kept in aside:
                    kept.unlink()

    def test_nothing_is_logged_with_change_data(self):
        records = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = records.append
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        self.keeper.keep(_GUID, _request("op-1"), _base())
        self.restarted().restore(_DATABASE, _GUID)
        self.keeper.forget(_id("op-1"))
        self.assertEqual(
            [r.getMessage() for r in records if _NOTE_TEXT in r.getMessage()], []
        )

    def test_the_change_kinds_are_named_once_each_in_order(self):
        self.assertEqual(
            waiting_change_kinds(
                ["plan_geometry", "plan_items_delete", "plan_geometry", "unknown"]
            ),
            "move, delete, project change",
        )


if __name__ == "__main__":
    unittest.main()
