"""The keeper of changes waiting for a dropped connection (2026-12-21,
Phase F): it journals each waiting change with the item versions it was made
against, at most 64 of them, forgets a change once it is settled, and on the
next start hands back the ones at most 10 minutes old; an unusable journal is
kept aside with one WARNING that names no change data."""

import json
import logging
import msvcrt
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    ConcurrencyToken,
    ExpectedResourceVersion,
    QueuedMutationRequest,
    ResourceRef,
    canonical_mutation_payload,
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
from tests.helpers.lock_guard import guard_mapping

_DATABASE = "sql:4c1d7a52-0d0e-4bb4-9e1f-3a9b5f2c8e11"


def _id(name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def _name(operation_id, names=("op-1", "op-2", "old", "new", "big", "odd")):
    return {_id(name): name for name in names}.get(operation_id, operation_id)


_GUID = "4C1D7A52-0D0E-4BB4-9E1F-3A9B5F2C8E11"
_OTHER_GUID = "0b5e0a6f-1111-2222-3333-444455556666"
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
        self.refused = set()
        self.marked = []

    def _use(self, operation, database_id):
        if operation in self.refused and database_id == _DATABASE:
            raise PermissionError(13, "in use")

    def load(self, database_id):
        self._use("load", database_id)
        return self.journal.load(database_id)

    def save(self, journal):
        if self.broken:
            raise OSError(28, "disk full")
        self.journal.save(journal)

    def mark_forgotten(self, database_id, operation_ids):
        self._use("mark_forgotten", database_id)
        self.marked.append({_name(item) for item in operation_ids})
        self.journal.mark_forgotten(database_id, operation_ids)

    def remove(self, database_id):
        self.journal.remove(database_id)

    def keep_aside(self, database_id):
        self._use("keep_aside", database_id)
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


class WaitingSqlChangeKeeperFixture(unittest.TestCase):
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


class WaitingSqlChangeKeeperTests(WaitingSqlChangeKeeperFixture):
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

    def test_a_group_of_changes_is_written_once_with_all_of_them(self):
        self.keeper.keep(_GUID, _request("op-0"), ())
        group = [
            (_request(f"op-{index}"), _base())
            for index in range(WAITING_SQL_CHANGES_MAX_COUNT + 2)
        ]
        saved = []
        save = self.journal.save
        self.journal.save = lambda journal: (saved.append(journal), save(journal))
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.assertFalse(self.keeper.keep_all(_GUID, group))
        self.assertEqual(len(logs.records), 2)
        self.assertEqual(len(saved), 1)
        fresh, _expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual(
            [change.operation_id for change in fresh],
            [_id(f"op-{index}") for index in range(WAITING_SQL_CHANGES_MAX_COUNT)],
        )
        self.assertTrue(self.keeper.keep_all(_GUID, group[:2]))
        self.assertTrue(self.keeper.keep_all(_GUID, ()))
        self.assertEqual(len(saved), 1)

    def test_a_group_that_could_not_be_written_is_written_with_the_next_change(self):
        self.journal.broken = True
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.assertTrue(
                self.keeper.keep_all(
                    _GUID, [(_request(name), _base()) for name in ("op-1", "op-2")]
                )
            )
        self.assertEqual(len(logs.records), 1)
        self.journal.broken = False
        self.keeper.keep(_GUID, _request("new"), _base())
        fresh, _expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual(
            [_name(change.operation_id) for change in fresh], ["op-1", "op-2", "new"]
        )

    def test_it_knows_which_databases_have_changes_that_are_not_in_the_file(self):
        self.assertTrue(self.keeper.all_in_file(_DATABASE))
        self.keeper.keep(_GUID, _request("op-1"), _base())
        self.assertTrue(self.keeper.all_in_file(_DATABASE))
        self.journal.broken = True
        self.keeper.keep(_GUID, _request("op-2", "1002"), ())
        self.assertFalse(self.keeper.all_in_file(_DATABASE))
        self.assertTrue(self.keeper.all_in_file("sql:other"))
        self.keeper.forget(_id("op-2"))
        self.assertTrue(self.keeper.all_in_file(_DATABASE))
        self.keeper.keep(_GUID, _request("op-3", "1003"), ())
        self.journal.broken = False
        self.keeper.save_again(_DATABASE)
        self.assertTrue(self.keeper.all_in_file(_DATABASE))

    def test_a_change_kept_without_its_content_is_not_in_the_file(self):
        big = _request(
            "big", payload={"image": "x" * WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES}
        )
        self.keeper.keep(_GUID, big, ())
        self.assertFalse(self.keeper.all_in_file(_DATABASE))
        self.keeper.keep(_GUID, _request("small", "1002"), ())
        self.assertFalse(self.keeper.all_in_file(_DATABASE))
        self.keeper.forget(big.operation_id)
        self.assertTrue(self.keeper.all_in_file(_DATABASE))
        self.keeper.keep(_GUID, replace(_request("unanswered"), payload=None), ())
        self.assertTrue(self.keeper.all_in_file(_DATABASE))

    def test_it_knows_whether_the_named_changes_are_in_the_file(self):
        self.keeper.keep(_GUID, _request("op-1"), ())
        self.keeper.keep(
            _GUID,
            _request(
                "big", payload={"image": "x" * WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES}
            ),
            (),
        )
        self.journal.broken = True
        self.keeper.keep(_GUID, _request("op-2", "1002"), ())
        for names, in_file in (
            ((), True),
            (("op-1",), True),
            (("big",), False),
            (("op-2",), False),
            (("op-1", "op-2"), False),
            (("never kept",), False),
        ):
            with self.subTest(names=names):
                self.assertIs(
                    self.keeper.are_in_file(_DATABASE, {_id(name) for name in names}),
                    in_file,
                )
        self.assertFalse(self.keeper.are_in_file("sql:other", {_id("op-1")}))

    def test_the_kept_versions_follow_own_saves(self):
        follows = [
            (lambda follow: self.keeper.forget(_id("op-1"), follow), 9),
            (lambda follow: self.keeper.follow_own_saves(_DATABASE, follow), 11),
        ]
        self.keeper.keep(_GUID, _request("op-1"), _base())
        self.keeper.keep(_GUID, _request("op-2"), _base())
        asked = []
        for follow, version in follows:
            with self.subTest(version=version):

                def after_own_saves(database_id, versions, version=version):
                    asked.append((database_id, versions))
                    ((resource, token),) = _base(version=version)
                    return (ExpectedResourceVersion(resource, token),)

                follow(after_own_saves)
                (change,) = self.restarted().restore(_DATABASE, _GUID)[0]
                self.assertEqual(_name(change.operation_id), "op-2")
                self.assertEqual(change.base_versions[0][1], f"{version:016x}")
        self.assertEqual(
            [database_id for database_id, _versions in asked], [_DATABASE] * 2
        )
        self.assertEqual(
            asked[0][1],
            tuple(ExpectedResourceVersion(*item) for item in _base()),
        )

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
        self.assertEqual([_name(change.operation_id) for change in expired], ["old"])
        restarted.forget(_id("old"))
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
                _OTHER_GUID,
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

    def test_a_database_without_a_journal_restores_nothing_and_says_nothing(self):
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_restored_change_equals_the_kept_request(self):
        request = QueuedMutationRequest(
            database_id=_DATABASE,
            operation_id=_id("op-1"),
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            owning_surface="detached-plan",
            resources=(ResourceRef("takeoff", "1001", 8),),
            dependency_resources=(ResourceRef("page", "20", 8),),
            bid_uid=8,
            page_uid="20",
            payload=ResourceRef("takeoff", "1001", 8),
        )
        self.keeper.keep(_GUID, request, ())
        ((change,), _expired) = self.restarted().restore(_DATABASE, _GUID)
        for name in (
            "operation_id",
            "owning_surface",
            "bid_uid",
            "page_uid",
            "resources",
            "dependency_resources",
        ):
            with self.subTest(name):
                self.assertEqual(getattr(change, name), getattr(request, name))
        self.assertEqual(change.mutation_type, "plan_geometry")
        self.assertEqual(change.saved_at, self.clock.now)
        self.assertEqual(change.payload, canonical_mutation_payload(request.payload))

    def test_the_journal_names_its_database_after_a_restore(self):
        for kept, given in ((_GUID, _GUID), (_GUID, ""), ("", _GUID)):
            with self.subTest(kept=kept, given=given):
                WaitingSqlChangeKeeper(self.journal, clock=self.clock).keep(
                    kept, _request("op-1"), _base()
                )
                fresh, _expired = self.restarted().restore(_DATABASE, given)
                self.assertEqual([_name(c.operation_id) for c in fresh], ["op-1"])
                with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
                    self.assertEqual(
                        self.restarted().restore(_DATABASE, _OTHER_GUID), ((), ())
                    )

    def test_a_journal_that_names_another_database_id_is_kept_aside(self):
        self.keeper.keep(_GUID, _request("op-1"), _base())
        (path,) = self.folder.iterdir()
        original = path.read_bytes().replace(_DATABASE.encode(), b"sql:other")
        path.write_bytes(original)
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.assertEqual(self.restarted().restore(_DATABASE, _GUID), ((), ()))
        self.assertEqual(len(logs.records), 1)
        self.assertFalse(path.exists())
        self.assertEqual([p.read_bytes() for p in self.folder.iterdir()], [original])

    def test_a_change_saved_later_than_now_comes_back_as_expired(self):
        self.keeper.keep(_GUID, _request("op-1"), _base())
        self.clock.now -= 3600
        fresh, expired = self.restarted().restore(_DATABASE, _GUID)
        self.assertEqual(fresh, ())
        self.assertEqual([_name(change.operation_id) for change in expired], ["op-1"])

    def test_the_kept_changes_are_touched_only_under_the_lock(self):
        self.keeper._changes = guard_mapping(self.keeper._lock, {})
        self.keeper.keep(_GUID, _request("op-1"), _base())
        self.keeper.restore(_DATABASE, _GUID)
        self.keeper.forget(_id("op-1"))
        self.assertEqual(list(self.folder.iterdir()), [])
        with self.assertRaisesRegex(AssertionError, "without the lock"):
            self.keeper._changes.get(_DATABASE)


class UnmovedWaitingSqlChangeFileTests(WaitingSqlChangeKeeperFixture):
    """2026-12-24: a journal that another program held could be neither read
    nor moved aside, and the next kept change was written over it, so the
    changes from before the crash were lost."""

    def setUp(self):
        super().setUp()
        self.keeper.keep(_GUID, _request("old"), _base())
        (self.path,) = self.folder.iterdir()
        self.original = self.path.read_bytes()
        self.keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)

    def aside(self):
        return [
            path.read_bytes()
            for path in self.folder.iterdir()
            if ".unreadable-" in path.name
        ]

    def restored_names(self, database_id=_DATABASE):
        fresh, _expired = self.restarted().restore(database_id, _GUID)
        return [_name(change.operation_id) for change in fresh]

    @contextmanager
    def one_warning(self):
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            yield
        self.assertEqual(len(logs.records), 1)
        for private in (_NOTE_TEXT, self.path.name, str(self.folder)):
            self.assertNotIn(private, logs.output[0])

    def restore_while_unmovable(self, reason="in use"):
        self.journal.refused = {"keep_aside"}
        if reason == "in use":
            self.journal.refused.add("load")
        with self.one_warning():
            self.assertEqual(
                self.keeper.restore(
                    _DATABASE, _OTHER_GUID if reason == "another database" else _GUID
                ),
                ((), ()),
            )
        self.assertEqual(self.keeper.file_in_use(_DATABASE), reason == "in use")
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_it_is_not_overwritten_and_a_later_save_moves_it_aside_first(self):
        whole = self.original
        for reason, data in (("unreadable", whole[:-7]), ("another database", whole)):
            with self.subTest(reason):
                self.original = data
                self.path.write_bytes(self.original)
                self.keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)
                self.restore_while_unmovable(reason)
                with self.one_warning():
                    self.assertTrue(self.keeper.keep(_GUID, _request("op-1"), ()))
                self.assertEqual(self.path.read_bytes(), self.original)
                self.assertEqual(self.aside(), [])
                self.journal.refused = set()
                with self.assertLogs(
                    waiting_sql_change_keeper.logger, "WARNING"
                ) as logs:
                    self.keeper.keep(_GUID, _request("op-2", "1002"), ())
                self.assertEqual(len(logs.records), 1)
                self.assertIn(reason, logs.output[0])
                self.assertEqual(self.aside(), [self.original])
                self.assertEqual(self.restored_names(), ["op-1", "op-2"])
                with self.assertNoLogs(waiting_sql_change_keeper.logger):
                    self.keeper.forget(_id("op-1"))
                self.assertEqual(self.restored_names(), ["op-2"])
                for path in self.folder.iterdir():
                    path.unlink()

    def test_forgetting_the_last_change_does_not_remove_it(self):
        self.restore_while_unmovable()
        with self.one_warning():
            self.keeper.keep(_GUID, _request("op-1"), ())
        with self.one_warning():
            self.keeper.forget(_id("op-1"))
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.aside(), [])

    def test_changes_of_another_database_are_still_saved(self):
        self.restore_while_unmovable()
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            self.keeper.keep(_GUID, _request("op-1", database_id="sql:other"), ())
        self.assertEqual(self.restored_names("sql:other"), ["op-1"])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_a_later_restore_that_can_read_it_brings_its_changes_back(self):
        self.restore_while_unmovable()
        self.journal.refused = {"keep_aside"}
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            fresh, _expired = self.keeper.restore(_DATABASE, _GUID)
            self.keeper.keep(_GUID, _request("op-1"), ())
        self.assertEqual([_name(change.operation_id) for change in fresh], ["old"])
        self.assertEqual(self.restored_names(), ["old", "op-1"])
        self.assertEqual(self.aside(), [])

    def test_a_file_that_is_gone_no_longer_stops_the_saving(self):
        self.restore_while_unmovable()
        self.path.unlink()
        self.journal.refused = set()
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))
            self.keeper.keep(_GUID, _request("op-1"), ())
        self.assertEqual(self.restored_names(), ["op-1"])

    def test_a_file_really_held_by_another_handle_is_kept(self):
        with self.path.open("r+b") as held:
            msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
            with self.one_warning():
                self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))
            with self.one_warning():
                self.keeper.keep(_GUID, _request("op-1"), ())
            held.seek(0)
            msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertTrue(self.keeper.file_in_use(_DATABASE))
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            self.keeper.keep(_GUID, _request("op-2", "1002"), ())
        self.assertFalse(self.keeper.file_in_use(_DATABASE))
        self.assertEqual(self.aside(), [])
        self.assertEqual(self.restored_names(), ["old", "op-1", "op-2"])
        fresh, _expired = self.keeper.restore(_DATABASE, _GUID)
        self.assertEqual([_name(change.operation_id) for change in fresh], ["old"])

    def test_a_held_file_that_is_damaged_is_moved_aside_when_it_is_released(self):
        self.restore_while_unmovable()
        self.original = self.original[:-7]
        self.path.write_bytes(self.original)
        self.journal.refused = set()
        with self.one_warning():
            self.keeper.keep(_GUID, _request("op-1"), ())
        self.assertFalse(self.keeper.file_in_use(_DATABASE))
        self.assertEqual(self.aside(), [self.original])
        self.assertEqual(self.restored_names(), ["op-1"])

    def test_a_held_file_that_is_damaged_and_cannot_be_moved_stays(self):
        self.restore_while_unmovable()
        self.original = self.original[:-7]
        self.path.write_bytes(self.original)
        self.journal.refused = {"keep_aside"}
        with self.one_warning():
            self.keeper.keep(_GUID, _request("op-1"), ())
        self.assertFalse(self.keeper.file_in_use(_DATABASE))
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.aside(), [])

    def test_another_database_is_never_in_use_because_of_this_one(self):
        self.restore_while_unmovable()
        self.assertFalse(self.keeper.file_in_use("sql:other"))


class ChangeSettledWhileTheFileIsHeldTests(WaitingSqlChangeKeeperFixture):
    """2026-12-24: a change cancelled while another program held the file
    stayed in it and was saved after the next restart."""

    def setUp(self):
        super().setUp()
        for name, uid in (("op-1", "1001"), ("op-2", "1002")):
            self.keeper.keep(_GUID, _request(name, uid), ())
        self.journal.broken = True
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.keeper.forget(_id("op-1"))
        self.journal.refused = {"load"}

    def names_in_file(self):
        document = json.loads(self.journal.journal._path(_DATABASE).read_bytes())
        return [_name(change["operation_id"]) for change in document["changes"]]

    def test_a_restart_before_the_file_is_free_does_not_bring_it_back(self):
        """2026-12-25, owner answer 182: the file still holds the settled
        change when the app has closed; its id is noted beside the file."""
        self.assertEqual(self.names_in_file(), ["op-1", "op-2"])
        restarted = self.restarted()
        (change,) = restarted.restore(_DATABASE, _GUID)[0]
        self.assertEqual(_name(change.operation_id), "op-2")
        self.assertEqual(self.names_in_file(), ["op-2"])
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_only_ids_the_file_still_holds_are_noted_and_only_once(self):
        self.assertEqual(self.journal.marked, [{"op-1"}])
        self.keeper.save_again(_DATABASE)
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.keeper.keep(_GUID, _request("op-3", "1003"), ())
            self.keeper.forget(_id("op-3"))
            self.assertEqual(self.journal.marked, [{"op-1"}])
            self.keeper.forget(_id("op-2"))
        self.assertEqual(self.journal.marked, [{"op-1"}, {"op-1", "op-2"}])
        self.journal.broken = False
        self.keeper.save_again(_DATABASE)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.keeper.keep(_GUID, _request("op-1", "1001"), ())
        self.journal.broken = True
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.keeper.forget(_id("op-1"))
        self.assertEqual(self.journal.marked[2:], [{"op-1"}])

    def test_a_note_that_could_not_be_written_is_tried_again(self):
        self.journal.refused.add("mark_forgotten")
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.keeper.forget(_id("op-2"))
        self.assertEqual(self.journal.marked, [{"op-1"}])
        self.journal.refused.discard("mark_forgotten")
        self.keeper.save_again(_DATABASE)
        self.assertEqual(self.journal.marked, [{"op-1"}, {"op-1", "op-2"}])

    def test_it_stays_settled_when_neither_the_file_nor_the_note_can_be_written(self):
        self.journal.refused = {"mark_forgotten"}
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.keeper.forget(_id("op-2"))
            for _session in range(2):
                self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))
        self.assertEqual(self.names_in_file(), ["op-1", "op-2"])

    def test_a_change_read_from_the_file_is_noted_as_well(self):
        restarted = self.restarted()
        restarted.restore(_DATABASE, _GUID)
        restarted._journal.broken = True
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            restarted.forget(_id("op-2"))
        self.assertEqual(restarted._journal.marked, [{"op-2"}])
        self.assertEqual(self.restarted().restore(_DATABASE, _GUID), ((), ()))

    def test_a_change_read_while_nothing_can_be_written_is_noted_as_well(self):
        restarted = self.restarted()
        restarted._journal.broken = True
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            restarted.restore(_DATABASE, _GUID)
            restarted.forget(_id("op-2"))
        self.assertEqual(self.restarted().restore(_DATABASE, _GUID), ((), ()))

    def test_the_same_change_is_noted_again_after_the_file_was_written(self):
        self.journal.broken = False
        self.journal.refused = set()
        self.keeper.save_again(_DATABASE)
        self.keeper.keep(_GUID, _request("op-1", "1001"), ())
        self.journal.broken = True
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.keeper.forget(_id("op-1"))
        self.assertEqual(self.journal.marked, [{"op-1"}, {"op-1"}])

    def test_the_file_is_written_again_as_soon_as_it_is_free(self):
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            self.keeper.save_again(_DATABASE)
            self.assertEqual(self.names_in_file(), ["op-1", "op-2"])
            self.journal.broken = False
            self.journal.refused = set()
            self.keeper.save_again("sql:other")
            self.assertEqual(self.names_in_file(), ["op-1", "op-2"])
            self.keeper.save_again(_DATABASE)
        self.assertEqual(self.names_in_file(), ["op-2"])
        self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))

    def test_it_is_not_read_back_from_the_file(self):
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            for _session in range(2):
                self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))
        self.assertTrue(self.keeper.file_in_use(_DATABASE))
        self.journal.broken = False
        self.journal.refused = set()
        self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))
        self.assertEqual(self.names_in_file(), ["op-2"])

    def test_a_change_settled_after_the_file_could_not_be_read_stays_settled(self):
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            for _session in range(2):
                self.keeper.restore(_DATABASE, _GUID)
            self.assertTrue(self.keeper.file_in_use(_DATABASE))
            self.keeper.forget(_id("op-2"))
        self.assertEqual(self.journal.marked[-1], {"op-1", "op-2"})
        self.journal.broken = False
        self.journal.refused = set()
        self.assertEqual(self.keeper.restore(_DATABASE, _GUID), ((), ()))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_trying_again_says_nothing_while_the_file_stays_in_use(self):
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            for _session in range(2):
                self.keeper.restore(_DATABASE, _GUID)
        self.assertTrue(self.keeper.file_in_use(_DATABASE))
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            self.keeper.save_again(_DATABASE)
        self.assertTrue(self.keeper.file_in_use(_DATABASE))

    def test_a_damaged_file_that_cannot_be_moved_is_left_to_the_next_change(self):
        self.journal.broken = False
        self.journal.refused = {"keep_aside"}
        path = self.journal.journal._path(_DATABASE)
        path.write_bytes(b"damaged")
        keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            keeper.keep(_GUID, _request("op-2", "1002"), ())
            keeper.forget(_id("op-2"))
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            keeper.save_again(_DATABASE)
        self.assertEqual(path.read_bytes(), b"damaged")

    def test_a_file_that_is_up_to_date_is_not_written_again(self):
        self.journal.broken = False
        self.journal.refused = set()
        self.keeper.save_again(_DATABASE)
        saved = []
        self.journal.save = saved.append
        self.keeper.save_again(_DATABASE)
        self.assertEqual(saved, [])


class _CountingJournal(_BrokenJournal):
    def __init__(self, journal):
        super().__init__(journal)
        self.loads = 0

    def load(self, database_id):
        self.loads += 1
        return super().load(database_id)


class KeptBeforeTheFirstRestoreTests(WaitingSqlChangeKeeperFixture):
    """2026-12-24: a change kept before the first restore of its database was
    written over the older file, so the changes from before the crash were
    lost without a word."""

    def setUp(self):
        super().setUp()
        self.keeper.keep(_GUID, _request("old"), _base())
        (self.path,) = self.folder.iterdir()
        self.original = self.path.read_bytes()
        self.journal = _CountingJournal(JsonWaitingSqlChangeJournal(self.folder))
        self.keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)

    def file_names(self):
        journal = JsonWaitingSqlChangeJournal(self.folder).load(_DATABASE)
        return [_name(change.operation_id) for change in journal.changes]

    def restored(self, keeper=None, guid=_GUID):
        return tuple(
            [_name(change.operation_id) for change in changes]
            for changes in (keeper or self.keeper).restore(_DATABASE, guid)
        )

    def aside(self):
        return [
            path.read_bytes()
            for path in self.folder.iterdir()
            if ".unreadable-" in path.name
        ]

    def test_the_older_change_stays_in_the_file_before_the_new_one(self):
        with self.assertNoLogs(waiting_sql_change_keeper.logger):
            self.assertTrue(self.keeper.keep(_GUID, _request("op-1"), ()))
        self.assertEqual(self.file_names(), ["old", "op-1"])
        self.assertEqual(self.restored(self.restarted()), (["old", "op-1"], []))

    def test_only_the_older_change_is_handed_out_because_the_new_one_is_queued(self):
        self.keeper.keep(_GUID, _request("op-1"), ())
        for _session in range(2):
            self.assertEqual(self.restored(), (["old"], []))
            self.assertEqual(self.file_names(), ["old", "op-1"])

    def test_a_change_handed_out_and_queued_again_is_not_handed_out_twice(self):
        self.assertEqual(self.restored(), (["old"], []))
        self.keeper.keep(_GUID, _request("old"), ())
        self.assertEqual(self.restored(), ([], []))
        self.assertEqual(self.file_names(), ["old"])

    def test_an_expired_older_change_stays_until_it_is_forgotten(self):
        self.clock.now += WAITING_SQL_CHANGES_MAX_SECONDS + 1
        self.keeper.keep(_GUID, _request("op-1"), ())
        for _attempt in range(2):
            self.assertEqual(self.restored(), ([], ["old"]))
            self.assertEqual(self.file_names(), ["old", "op-1"])
        self.keeper.forget(_id("old"))
        self.assertEqual(self.file_names(), ["op-1"])
        self.assertEqual(self.restored(), ([], []))

    def test_a_queued_change_past_the_age_bound_is_left_to_the_queue(self):
        self.keeper.keep(_GUID, _request("op-1"), ())
        self.clock.now += WAITING_SQL_CHANGES_MAX_SECONDS + 1
        self.assertEqual(self.restored(), ([], ["old"]))
        self.assertEqual(self.file_names(), ["old", "op-1"])

    def test_an_unusable_older_file_is_moved_aside_and_never_overwritten(self):
        for label, data, guid in (
            ("unreadable", self.original[:-7], _GUID),
            ("another database", self.original, _OTHER_GUID),
        ):
            for movable in (True, False):
                with self.subTest(label, movable=movable):
                    self.path.write_bytes(data)
                    self.journal.refused = set() if movable else {"keep_aside"}
                    keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)
                    with self.assertLogs(
                        waiting_sql_change_keeper.logger, "WARNING"
                    ) as logs:
                        self.assertTrue(keeper.keep(guid, _request("op-1"), ()))
                    self.assertIn(label, logs.output[0])
                    if movable:
                        self.assertEqual(len(logs.records), 1)
                        self.assertEqual(self.aside(), [data])
                        self.assertEqual(self.file_names(), ["op-1"])
                        self.assertEqual(self.restored(keeper, guid), ([], []))
                    else:
                        self.assertEqual(self.path.read_bytes(), data)
                        self.assertEqual(self.aside(), [])
                    for path in self.folder.iterdir():
                        path.unlink()

    def test_a_file_only_in_use_at_the_first_keep_is_read_by_the_restore(self):
        self.journal.refused = {"load", "keep_aside"}
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.keeper.keep(_GUID, _request("op-1"), ())
        self.assertEqual(self.path.read_bytes(), self.original)
        self.journal.refused = set()
        self.assertEqual(self.restored(), (["old"], []))
        self.assertEqual(self.file_names(), ["old", "op-1"])

    def test_a_guid_learned_later_still_refuses_the_file_of_another_database(self):
        for movable in (True, False):
            with self.subTest(movable=movable):
                self.path.write_bytes(self.original)
                self.journal.refused = set()
                keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)
                keeper.keep("", _request("op-1"), ())
                both = self.path.read_bytes()
                self.journal.refused = set() if movable else {"keep_aside"}
                with self.assertLogs(
                    waiting_sql_change_keeper.logger, "WARNING"
                ) as logs:
                    self.assertEqual(self.restored(keeper, _OTHER_GUID), ([], []))
                self.assertEqual(len(logs.records), 1)
                self.assertIn("another database", logs.output[0])
                if movable:
                    self.assertEqual(self.aside(), [both])
                    self.assertEqual(self.file_names(), ["op-1"])
                    self.assertEqual(
                        self.restored(self.restarted(), _OTHER_GUID), (["op-1"], [])
                    )
                else:
                    self.assertEqual(self.path.read_bytes(), both)
                self.journal.refused = set()
                for path in self.folder.iterdir():
                    path.unlink()

    def test_a_guid_learned_by_a_later_keep_refuses_the_file_as_well(self):
        self.keeper.keep("", _request("op-1"), ())
        both = self.path.read_bytes()
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.keeper.keep(_OTHER_GUID, _request("op-2", "1002"), ())
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self.aside(), [both])
        self.assertEqual(self.file_names(), ["op-1", "op-2"])
        self.assertEqual(self.restored(guid=_OTHER_GUID), ([], []))

    def test_forgetting_the_new_change_leaves_the_older_one_in_the_file(self):
        self.keeper.keep(_GUID, _request("op-1"), ())
        self.keeper.forget(_id("op-1"))
        self.assertEqual(self.file_names(), ["old"])
        self.assertEqual(self.restored(), (["old"], []))

    def test_a_full_older_file_keeps_every_change_and_the_new_one_is_not_silent(self):
        writer = self.restarted()
        writer.restore(_DATABASE, _GUID)
        for index in range(WAITING_SQL_CHANGES_MAX_COUNT - 1):
            self.assertTrue(writer.keep(_GUID, _request(f"n-{index}"), ()))
        before = self.path.read_bytes()
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.assertFalse(self.keeper.keep(_GUID, _request("op-1"), ()))
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(_NOTE_TEXT, logs.output[0])
        self.assertEqual(self.path.read_bytes(), before)
        fresh, expired = self.keeper.restore(_DATABASE, _GUID)
        self.assertEqual((len(fresh), expired), (WAITING_SQL_CHANGES_MAX_COUNT, ()))

    def test_more_changes_than_the_bound_are_not_called_too_old(self):
        for index in range(WAITING_SQL_CHANGES_MAX_COUNT - 1):
            self.assertTrue(self.keeper.keep(_GUID, _request(f"n-{index}"), ()))
        self.journal.refused = {"load"}
        keeper = WaitingSqlChangeKeeper(self.journal, clock=self.clock)
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            keeper.restore(_DATABASE, _GUID)
            self.assertTrue(keeper.keep(_GUID, _request("op-1"), ()))
        self.journal.refused = set()
        keeper.keep(_GUID, _request("op-2", "1002"), ())
        fresh, expired = self.restored(self.restarted())
        self.assertEqual(expired, [])
        self.assertEqual(len(fresh), WAITING_SQL_CHANGES_MAX_COUNT + 2)
        self.assertEqual(fresh[-2:], ["op-1", "op-2"])

    def test_following_no_own_save_leaves_the_older_file_alone(self):
        self.keeper.follow_own_saves(_DATABASE, lambda _database_id, versions: versions)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_the_file_is_read_once_for_every_keep_and_the_first_restore(self):
        for name in ("op-1", "op-2"):
            self.keeper.keep(_GUID, _request(name), ())
        self.keeper.restore(_DATABASE, _GUID)
        self.keeper.keep(_GUID, _request("new"), ())
        self.assertEqual(self.journal.loads, 1)


if __name__ == "__main__":
    unittest.main()
