"""A plan item brought back after a delete keeps its links to takeoffs and its stored
origin, on Access and shared databases."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.dtos.paste_ref_remap_dto import PasteRefRemap
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.presentation.services.annotation_write_coordinator import (
    AnnotationWriteCoordinator,
)
from tests.helpers import skips
from tests.helpers.sql.sqlite_v1_database import (
    V1SqliteDatabase,
    sql_reader_on,
    sql_writer_on,
)

_LINKED = (
    ("line", "BidALines"),
    ("dimension", "BidDimensions"),
    ("arrow", "BidArrows"),
)
_PLACE = [96.0, 96.0, 192.0, 192.0]
_LINKS_SQL = "SELECT [BidTakeoffFromUID], [BidTakeoffToUID] FROM {table} ORDER BY [UID]"
_HOTLINK_SQL = "SELECT [BidPageViewUID] FROM [BidHotLinks]"
_ORIGIN_SQL = "SELECT [Origin] FROM [BidNamedViews] ORDER BY [UID]"


class _PlanItems:
    def setUp(self):
        self.open_backend()
        self.bid = self.writer.create_bid(
            self.database,
            None,
            {
                "job_name": "Undo",
                "pages": [{"name": "Page", "width": 42.0, "height": 30.0}],
            },
        )
        self.page = str(self.execute("SELECT [UID] FROM [BidPages]")[0][0])
        self.condition = self.writer.insert_condition(
            self.database, self.bid, CreateConditionSpec(name="Wall", condition_type=0)
        )
        self.first, self.second, self.third = self.place(3)

    def place(self, count):
        spec = InsertTakeoffSpec(self.condition, self.page, None, list(_PLACE))
        return self.writer.insert_takeoffs(self.database, self.bid, [spec] * count)

    def annotate(self, kind, **properties):
        spec = InsertAnnotationSpec(
            page_uid=self.page,
            annotation_type=kind,
            position=list(_PLACE),
            color="#112233",
            width=2.0,
            properties=properties,
        )
        links = {str(uid): str(uid) for uid in properties.values()}
        return self.writer.insert_annotations(
            self.database, self.bid, [spec], PasteRefRemap(takeoff_uids=links)
        )[0]

    def saved_annotations(self):
        return self.reader.get_bid_data(self.database, self.bid)[6]

    def restore_annotations(self, saved, restored_uids=None):
        uids = self.writer.insert_annotations(
            self.database,
            self.bid,
            AnnotationWriteCoordinator.annotation_specs_from_saved(saved),
            PasteRefRemap(takeoff_uids=dict(restored_uids or {})),
        )
        self.assertEqual(len(uids), len(saved))


class _DeletedPlanItems(_PlanItems):
    def test_a_restored_item_is_linked_to_the_takeoffs_that_are_still_there(self):
        for kind, table in _LINKED:
            with self.subTest(kind=kind):
                gone = self.place(1)[0]
                uid = self.annotate(
                    kind, BidTakeoffFromUID=self.first, BidTakeoffToUID=gone
                )
                saved = [
                    a for a in self.saved_annotations() if a.annotation_type == kind
                ]
                self.assertTrue(
                    self.writer.delete_annotations(self.database, [(uid, kind)])
                )
                self.assertTrue(self.writer.delete_takeoffs(self.database, [gone]))
                self.restore_annotations(saved)
                rows = self.execute(_LINKS_SQL.format(table=bracketed(table)))
                self.assertEqual(
                    [tuple(row) for row in rows], [(int(self.first), None)]
                )

    def test_a_restored_item_follows_a_takeoff_restored_with_it(self):
        self.annotate("line", BidTakeoffFromUID=self.first, BidTakeoffToUID=self.second)
        saved = self.saved_annotations()
        self.writer.delete_annotations(self.database, [(saved[0].uid, "line")])
        self.restore_annotations(saved, {self.first: self.third})
        rows = self.execute(_LINKS_SQL.format(table="[BidALines]"))
        self.assertEqual(
            [tuple(row) for row in rows], [(int(self.third), int(self.second))]
        )

    def test_a_restored_item_keeps_its_link_when_nothing_else_was_restored(self):
        self.annotate("line", BidTakeoffFromUID=self.first)
        specs = AnnotationWriteCoordinator.annotation_specs_from_saved(
            self.saved_annotations()
        )
        self.writer.insert_annotations(self.database, self.bid, specs)
        rows = self.execute(_LINKS_SQL.format(table="[BidALines]"))
        self.assertEqual([tuple(row) for row in rows], [(int(self.first), None)] * 2)

    def test_a_restored_hotlink_follows_its_restored_named_view(self):
        views = [self.annotate("namedview", Text=name) for name in ("A", "B")]
        spec = InsertAnnotationSpec(
            self.page,
            "hotlink",
            list(_PLACE),
            "#112233",
            2.0,
            {"BidPageViewUID": views[0]},
            is_restored=True,
        )
        remap = PasteRefRemap(namedview_uids={views[0]: views[1]})
        self.writer.insert_annotations(self.database, self.bid, [spec], remap)
        rows = self.execute(_HOTLINK_SQL)
        self.assertEqual([row[0] for row in rows], [int(views[1])])

    def test_a_restored_item_without_a_link_stays_without_one(self):
        for empty in (None, "", "0", 0):
            with self.subTest(empty=empty):
                (uid,) = self.writer.insert_annotations(
                    self.database,
                    self.bid,
                    [
                        InsertAnnotationSpec(
                            self.page,
                            "line",
                            list(_PLACE),
                            "#112233",
                            2.0,
                            {"BidTakeoffFromUID": empty},
                            is_restored=True,
                        )
                    ],
                )
                rows = self.execute(_LINKS_SQL.format(table="[BidALines]"))
                self.assertEqual([tuple(row) for row in rows], [(None, None)])
                self.writer.delete_annotations(self.database, [(uid, "line")])

    def test_a_takeoff_of_another_bid_is_never_linked(self):
        other = self.writer.create_bid(self.database, None, {"job_name": "Other"})
        self.annotate("line", BidTakeoffFromUID=self.first)
        saved = self.saved_annotations()
        self.writer.delete_annotations(self.database, [(saved[0].uid, "line")])
        self.execute(
            "UPDATE [BidTakeoffs] SET [BidUID]=? WHERE [UID]=?",
            int(other),
            int(self.first),
        )
        self.restore_annotations(saved)
        rows = self.execute(_LINKS_SQL.format(table="[BidALines]"))
        self.assertEqual([tuple(row) for row in rows], [(None, None)])

    def test_a_copied_item_is_not_linked_to_the_original_takeoffs(self):
        self.annotate("line", BidTakeoffFromUID=self.first)
        spec = InsertAnnotationSpec(
            self.page,
            "line",
            list(_PLACE),
            "#112233",
            2.0,
            {"BidTakeoffFromUID": self.first},
        )
        self.writer.insert_annotations(self.database, self.bid, [spec], PasteRefRemap())
        rows = self.execute(_LINKS_SQL.format(table="[BidALines]"))
        self.assertEqual(
            [tuple(row) for row in rows], [(int(self.first), None), (None, None)]
        )

    def test_a_copied_named_view_starts_with_origin_zero(self):
        self.annotate("namedview", Text="View")
        self.execute("UPDATE [BidNamedViews] SET [Origin]=?", 3)
        (saved,) = self.saved_annotations()
        spec = InsertAnnotationSpec(
            self.page,
            "namedview",
            list(saved.position),
            saved.color,
            saved.width,
            dict(saved.properties),
        )
        self.assertEqual(spec.properties["Origin"], 3)
        self.writer.insert_annotations(self.database, self.bid, [spec], PasteRefRemap())
        self.assertEqual([r[0] for r in self.execute(_ORIGIN_SQL)], [3, 0])

    def test_a_restored_named_view_has_its_stored_origin(self):
        for origin in (3, None, 0):
            with self.subTest(origin=origin):
                uid = self.annotate("namedview", Text="View")
                self.assertEqual([r[0] for r in self.execute(_ORIGIN_SQL)], [0])
                self.execute("UPDATE [BidNamedViews] SET [Origin]=?", origin)
                saved = self.saved_annotations()
                self.writer.delete_annotations(self.database, [(uid, "namedview")])
                self.restore_annotations(saved)
                self.assertEqual([r[0] for r in self.execute(_ORIGIN_SQL)], [origin])
                self.execute("DELETE FROM [BidNamedViews]")


@skips.requires_access
class AccessDeletedPlanItemsTests(_DeletedPlanItems, unittest.TestCase):
    def open_backend(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "undo.mdb"
        self.assertTrue(access.DatabaseCreator().create_database(path, "undo"))
        self.database = str(path)
        self.connections = access.MdbConnectionManager()
        self.addCleanup(self.connections.close)
        self.writer = access.MdbWriter(self.connections)
        self.reader = access.MdbReader(self.connections)

    def execute(self, statement, *values):
        self.connections.close_database(self.database)
        with closing(access._connect_mdb(Path(self.database))) as connection:
            cursor = connection.cursor().execute(statement, *values)
            rows = cursor.fetchall() if cursor.description else []
            connection.commit()
            return rows


class SharedDatabaseDeletedPlanItemsTests(_DeletedPlanItems, unittest.TestCase):
    def open_backend(self):
        self.database = "shared"
        self.backend = V1SqliteDatabase()
        self.addCleanup(self.backend.close)
        self.backend.insert("Settings", NextBidNo=1)
        self.writer = sql_writer_on(self.backend)
        # The T-SQL delete batch cannot run on sqlite; the shared statements can.
        self.writer._run_delete_takeoffs = lambda *arguments: (
            access.MdbWriter._run_delete_takeoffs(self.writer, *arguments)
        )
        self.reader = sql_reader_on(self.backend)

    def execute(self, statement, *values):
        rows = self.backend.connection.execute(statement, values).fetchall()
        self.backend.connection.commit()
        return rows


class RestoredAnnotationProjectionTests(unittest.TestCase):
    def setUp(self):
        self.added = []
        data = SimpleNamespace(
            get_takeoff=lambda uid: uid if uid == "1" else None,
            add_annotations=self.added.extend,
        )
        bus = SimpleNamespace(publish=lambda *_args, **_kwargs: None)
        self.coordinator = AnnotationWriteCoordinator(None, data, bus)

    def shown_links(self, *, keeps):
        spec = InsertAnnotationSpec(
            "p1",
            "line",
            list(_PLACE),
            "#112233",
            2.0,
            {"BidTakeoffFromUID": "1", "BidTakeoffToUID": "2"},
            is_restored=keeps,
        )
        self.added.clear()
        self.coordinator.project_inserted_annotations(
            ["9"], [spec], ref_remap=PasteRefRemap()
        )
        return self.added[0].properties

    def test_the_shown_item_keeps_the_same_links_as_the_stored_one(self):
        self.assertEqual(self.shown_links(keeps=True), {"BidTakeoffFromUID": "1"})
        self.assertEqual(self.shown_links(keeps=False), {})


if __name__ == "__main__":
    unittest.main()
