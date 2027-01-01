"""A job status, employee, layer or area that another person starts to use after the dialog
looked is kept: the delete looks again inside its own transaction.
The two sessions are the real coordinators of the two-session model and the rows
are changed by the real SqlProjectWriter on a generated v1 database. SQLite does
not lock rows, so the locks are checked on the statements that were sent."""

import logging
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    ResourceRef,
)
from ost_visualizer.domain.entities.area import BidArea, BidAreaChangeset
from ost_visualizer.domain.entities.employee import Employee
from ost_visualizer.infrastructure.mdb.components.constants import (
    LAYER_REFERENCE_TABLES,
)
from tests.helpers.sql import sqlite_v1_database
from tests.helpers.sql.sqlite_v1_database import (
    V1_MODEL,
    V1SqliteDatabase,
    sql_writer_on,
)
from tests.helpers.sql.two_session_model import TwoSessionModel

_USERS = {
    "bid": 'bid "Bid {bid}"',
    "BidTakeoffs": 'takeoffs without a condition in bid "Bid {bid}"',
    "BidConditions": 'conditions in bid "Bid {bid}"',
    "BidZones": 'zones in bid "Bid {bid}"',
    "BidComments": 'comments in bid "Bid {bid}"',
    "BidAnnotationClouds": 'clouds in bid "Bid {bid}"',
    "BidAnnotationOvals": 'ovals in bid "Bid {bid}"',
    "BidAnnotationPolygons": 'polygons in bid "Bid {bid}"',
    "BidAnnotationRects": 'rectangles in bid "Bid {bid}"',
    "BidTexts": 'texts in bid "Bid {bid}"',
    "BidHighlights": 'highlights in bid "Bid {bid}"',
    "BidHotLinks": 'hotlinks in bid "Bid {bid}"',
    "BidCallOuts": 'callouts in bid "Bid {bid}"',
}
OPEN_BID = 7
OTHER_BID = 9
_ROUNDS = 40

_CLEAR_SQL = "UPDATE [{table}] SET [{column}]=NULL WHERE [UID]=60"
_EMPTY_SQL = "DELETE FROM [{table}]"
_RESTORE_SQL = "INSERT INTO [{table}] VALUES ({marks})"


def _save_statuses(writer, *, deleted=("5",)):
    return writer.save_job_statuses(
        "db",
        {
            "new": [{"uid": "new_1", "name": "Typed", "sequence": 3}],
            "updated": [{"uid": "6", "name": "Renamed", "sequence": 2}],
            "deleted_uids": list(deleted),
        },
    )


def _save_areas(writer):
    return writer.save_bid_areas(
        "db",
        str(OPEN_BID),
        BidAreaChangeset(
            new=[BidArea("new_1", str(OPEN_BID), "", "Typed", 3)],
            updated=[BidArea("6", str(OPEN_BID), "", "Renamed", 2)],
            deleted_uids=["5"],
        ),
    )


def _save_employees(writer, *, deleted=("5",)):
    return writer.save_employees(
        "db",
        {
            "new": [Employee("new_1", first_name="Typed")],
            "updated": [Employee("6", first_name="Renamed")],
            "deleted_uids": list(deleted),
        },
    )


def _save_cover_sheet(writer, bid, **values):
    return writer.save_cover_sheet("db", str(bid), values)


def _delete_layers(writer):
    return all(writer.delete_layer("db", uid) for uid in ("6", "5"))


class _TwoPeople(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.model = TwoSessionModel()
        self.addCleanup(lambda: self.assertEqual(self.model.close(), []))
        self.data = V1SqliteDatabase()
        self.addCleanup(self.data.close)
        for bid in (OPEN_BID, OTHER_BID):
            self.model.seed_bid(takeoffs=1, bid=bid)
            self.data.insert("Bids", UID=bid, JobName=f"Bid {bid}")
        for uid, name in ((5, "Chosen"), (6, "Free")):
            self.data.insert("JobStatuses", UID=uid, Name=name, Locked=0)
            self.data.insert("Employees", UID=uid, FirstName=name)
            for table in ("BidLayers", "BidAreas"):
                self.data.insert(table, UID=uid, BidUID=OPEN_BID, Name=name)
        self.data.connection.execute(
            "UPDATE BidLayers SET IsTemplate=0, IsLocked=0, Sequence=UID"
        )
        self.data.connection.commit()
        self.writer = sql_writer_on(self.data)
        self.a = self.model.add_client("A", user="alice", computer="PC-1")
        self.b = self.model.add_client("B", user="bob", computer="PC-2")
        for client in (self.a, self.b):
            self.model.open(client)

    def snapshot(self):
        return {table.name: self.data.rows(table.name) for table in V1_MODEL.tables}

    def save(self, client, collection, bid, write):
        def data_writer():
            # one transaction for the whole save, as SqlProjectWriter.execute
            with (
                self.data.lease() as lease,
                patch.object(
                    self.writer, "_connection", lambda _id: nullcontext(lease)
                ),
            ):
                self.assertTrue(write())

        operation = client.submit(
            collection,
            (ResourceRef(collection, "database" if bid is None else str(bid), bid),),
            [("touch", (collection, "database" if bid is None else str(bid)), None)],
            data_writer=data_writer,
        )
        for _ in range(_ROUNDS):
            self.model.round()
            if operation.results:
                break
        return operation.results[-1]

    def insert(self, table, **values):
        self.data.insert(table, UID=60, **values)
        return True

    def uses(self):
        """Kind, the delete of person A, how person B starts to use the item, and
        the reference that person B can clear again."""
        yield (
            "job status",
            ("job_statuses_collection", None, lambda: _save_statuses(self.writer)),
            [
                (
                    ("bid", bid),
                    lambda bid=bid: self.writer.update_bid_job_status(
                        "db", str(bid), "5"
                    ),
                    lambda bid=bid: self.writer.update_bid_job_status(
                        "db", str(bid), None
                    ),
                )
                for bid in (OPEN_BID, OTHER_BID)
            ],
        )
        yield (
            "job status of a cover sheet",
            ("job_statuses_collection", None, lambda: _save_statuses(self.writer)),
            [self._cover_sheet_use("job_status_uid")],
        )
        yield (
            "employee",
            ("employees_collection", None, lambda: _save_employees(self.writer)),
            [self._cover_sheet_use("estimator_uid")],
        )
        yield (
            "area",
            ("areas_collection", OPEN_BID, lambda: _save_areas(self.writer)),
            [self._reference("BidTakeoffs", "BidAreaUID", OPEN_BID)],
        )
        yield (
            "layer",
            ("layers_collection", OPEN_BID, lambda: _delete_layers(self.writer)),
            [
                self._reference(table, "BidLayerUID", bid)
                for table in LAYER_REFERENCE_TABLES
                for bid in (OPEN_BID, OTHER_BID)
            ],
        )

    def _cover_sheet_use(self, field):
        def save(uid):
            return _save_cover_sheet(self.writer, OTHER_BID, **{field: uid})

        return (("bid", OTHER_BID), lambda: save("5"), lambda: save(None))

    def _reference(self, table, column, bid):
        def clear():
            self.data.connection.execute(_CLEAR_SQL.format(table=table, column=column))
            self.data.connection.commit()
            return True

        return (
            (table, bid),
            lambda: self.insert(table, BidUID=bid, **{column: 5}),
            clear,
        )

    def reset(self, before):
        for table, rows in before.items():
            self.data.connection.execute(_EMPTY_SQL.format(table=table))
            for row in rows:
                marks = ", ".join("?" * len(row))
                self.data.connection.execute(
                    _RESTORE_SQL.format(table=table, marks=marks), row
                )
        self.data.connection.commit()


class DeletedPageFolderTests(_TwoPeople):
    def test_a_cover_sheet_names_a_page_folder_that_another_person_deleted(self):
        self.data.insert("BidPageFolders", UID=5, BidUID=OPEN_BID, Name="Old")
        self.data.insert("BidPages", UID=5, BidUID=OPEN_BID, Name="Page")
        self.data.connection.commit()
        deleted = self.save(
            self.b,
            "cover_sheet",
            OPEN_BID,
            lambda: _save_cover_sheet(self.writer, OPEN_BID, deleted_folder_uids=["5"]),
        )
        self.assertEqual(deleted.outcome_status, MutationOutcomeStatus.COMMITTED)
        before = self.snapshot()
        for updates in (
            {"folders": [{"uid": "5", "name": "Renamed"}]},
            {"deleted_folder_uids": ["5"]},
            {"new_folders": [{"local_uid": "n", "name": "New", "parent_uid": "5"}]},
            {"pages": [{"uid": "5", "folder_uid": "5"}]},
        ):
            with self.subTest(updates=updates):
                refused = self.save(
                    self.a,
                    "cover_sheet",
                    OPEN_BID,
                    lambda updates=updates: _save_cover_sheet(
                        self.writer, OPEN_BID, notes="x", **updates
                    ),
                )
                self.assertEqual(
                    (refused.outcome_status, refused.message),
                    (
                        MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                        f"BidPageFolders.UID=5 does not belong to Bids.UID={OPEN_BID}.",
                    ),
                )
                self.assertEqual(self.snapshot(), before)


class DeleteInUseTests(_TwoPeople):
    def test_an_item_that_came_into_use_is_kept_and_nothing_of_the_save_is_stored(
        self,
    ):
        before = self.snapshot()
        for kind, (collection, bid, delete), uses in self.uses():
            for user, start, _stop in uses:
                users = _USERS[user[0]].format(bid=user[1])
                with self.subTest(kind, used_by=user):
                    used = self.save(self.b, "cover_sheet", OPEN_BID, start)
                    self.assertEqual(
                        used.outcome_status, MutationOutcomeStatus.COMMITTED
                    )
                    in_use = self.snapshot()
                    result = self.save(self.a, collection, bid, delete)
                    self.assertEqual(
                        (result.outcome_status, result.message),
                        (
                            MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                            f'Cannot delete "Chosen" because it is used by {users}.',
                        ),
                    )
                    self.assertEqual(self.snapshot(), in_use)
                self.reset(before)

    def test_an_item_that_is_not_used_or_free_again_is_deleted(self):
        before = self.snapshot()
        for kind, (collection, bid, delete), uses in self.uses():
            _user, start, stop = uses[-1]
            table = {
                "job status": "JobStatuses",
                "job status of a cover sheet": "JobStatuses",
                "employee": "Employees",
                "area": "BidAreas",
                "layer": "BidLayers",
            }[kind]
            for case, steps in (("never used", ()), ("free again", (start, stop))):
                with self.subTest(kind, case=case):
                    for step in steps:
                        self.save(self.b, "cover_sheet", OPEN_BID, step)
                    result = self.save(self.a, collection, bid, delete)
                    self.assertEqual(
                        result.outcome_status, MutationOutcomeStatus.COMMITTED
                    )
                    self.assertEqual(self.data.count(table, "UID=5"), 0)
                self.reset(before)

    def test_every_item_in_use_is_named(self):
        for bid, status in ((OPEN_BID, "5"), (OTHER_BID, "6")):
            self.writer.update_bid_job_status("db", str(bid), status)
        result = self.save(
            self.a,
            "job_statuses_collection",
            None,
            lambda: self.writer.save_job_statuses("db", {"deleted_uids": ["6", "5"]}),
        )
        self.assertEqual(
            result.message,
            'Cannot delete "Chosen" because it is used by bid "Bid 7".\n'
            'Cannot delete "Free" because it is used by bid "Bid 9".',
        )


class DeleteInUseLockTests(_TwoPeople):
    """Both sides take the update lock of the row first and keep it to the commit,
    so the second one waits and then sees what the first one did."""

    def sent(self, write):
        sent = []
        real = sqlite_v1_database.to_sqlite

        def record(sql):
            sent.append(sql)
            return real(sql)

        with patch.object(sqlite_v1_database, "to_sqlite", record):
            self.assertTrue(write())
        return sent

    def assert_locked_before(self, sent, table, following):
        locks = [
            index
            for index, sql in enumerate(sent)
            if f"[dbo].[{table}] WITH (UPDLOCK, HOLDLOCK)" in sql
        ]
        self.assertEqual(len(locks), 1, sent)
        self.assertLess(
            locks[0], next(i for i, sql in enumerate(sent) if following(sql)), sent
        )

    def test_the_delete_locks_the_item_before_it_looks_for_users(self):
        for table, reference, delete in (
            ("JobStatuses", "[Bids]", lambda: _save_statuses(self.writer)),
            ("Employees", "[Bids]", lambda: _save_employees(self.writer)),
            ("BidAreas", "[BidTakeoffs]", lambda: _save_areas(self.writer)),
            (
                "BidLayers",
                "[BidConditions]",
                lambda: self.writer.delete_layer("db", "5"),
            ),
        ):
            with self.subTest(table):
                self.assert_locked_before(
                    self.sent(delete),
                    table,
                    lambda sql, reference=reference: (
                        sql.startswith("SELECT DISTINCT") and reference in sql
                    ),
                )

    def test_a_job_status_is_locked_before_a_bid_takes_it(self):
        self.assert_locked_before(
            self.sent(
                lambda: self.writer.update_bid_job_status("db", str(OPEN_BID), "5")
            ),
            "JobStatuses",
            lambda sql: sql.startswith("UPDATE [Bids]"),
        )

    def test_a_cover_sheet_locks_its_status_and_estimator_before_the_bid(self):
        for table, field in (
            ("JobStatuses", "job_status_uid"),
            ("Employees", "estimator_uid"),
        ):
            for name, write, changes_bid in (
                (
                    "existing bid",
                    lambda field=field: _save_cover_sheet(
                        self.writer, OPEN_BID, **{field: "5"}
                    ),
                    "UPDATE [Bids]",
                ),
                (
                    "new bid",
                    lambda field=field: self.writer.create_bid(
                        "db", None, {"job_name": "New", field: "5"}
                    ),
                    "INSERT INTO [dbo].[Bids]",
                ),
            ):
                with self.subTest(table, bid=name):
                    self.assert_locked_before(
                        self.sent(write),
                        table,
                        lambda sql, changes_bid=changes_bid: changes_bid in sql,
                    )


if __name__ == "__main__":
    unittest.main()
