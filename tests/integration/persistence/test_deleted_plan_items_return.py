"""What deleting plan items removes or clears in other rows can be written back,
on Access and shared databases."""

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
from ost_visualizer.application.dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ost_visualizer.application.use_cases.project.delete_takeoffs_use_case import (
    DeleteTakeoffsUseCase,
)
from ost_visualizer.application.use_cases.project.insert_takeoffs_use_case import (
    InsertTakeoffsUseCase,
)
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.mdb.components.annotation_operations import (
    ANNOTATION_TABLE_BY_TYPE,
)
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
_LAYERED_KINDS = (
    "rect",
    "oval",
    "cloud",
    "polygon",
    "highlight",
    "callout",
    "hotlink",
    "text",
)
_PLACE = [96.0, 96.0, 192.0, 192.0]
_SET_REFERENCE_SQL = "UPDATE [BidTakeoffs] SET {column}=? WHERE [UID]=?"
_REFERENCES_SQL = (
    "SELECT [TypGroupTakeoffUID], [TypPageTakeoffUID], [TypGroupMarkerUID], "
    "[ParentUID] FROM [BidTakeoffs] WHERE [UID]=?"
)
_LINKS_SQL = "SELECT [BidTakeoffFromUID], [BidTakeoffToUID] FROM {table} ORDER BY [UID]"
_PERCENT_SQL = (
    "INSERT INTO [BidPercents] ([UID], [BidTakeoffUID], [Percent], "
    "[BidLaborActivityUID], [BidPageUID], [GUID]) VALUES (?, ?, ?, ?, ?, ?)"
)
_PERCENTS_SQL = (
    "SELECT [UID], [BidTakeoffUID], [Percent], [BidLaborActivityUID], "
    "[BidPageUID], [GUID] FROM [BidPercents] ORDER BY [Percent]"
)
_ACTIVITY_SQL = (
    "INSERT INTO [BidLaborActivity] ([UID], [BidConditionUID]) VALUES (?, ?)"
)
_HOTLINK_SQL = "SELECT [BidPageViewUID] FROM [BidHotLinks]"
_ORIGIN_SQL = "SELECT [Origin] FROM [BidNamedViews] ORDER BY [UID]"
_LAYERS_SQL = "SELECT [BidLayerUID] FROM {table}"
_TEXT_LAYERS_SQL = "SELECT [BidLayerUID] FROM [BidTexts] ORDER BY [UID]"
_LAYER_BY_NAME_SQL = "SELECT [UID] FROM [BidLayers] WHERE [BidUID]=? AND [Name]=?"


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

    def annotation_layer(self):
        rows = self.execute(_LAYER_BY_NAME_SQL, int(self.bid), "Annotation")
        if rows:
            return rows[0][0]
        return int(self.writer.insert_layer(self.database, self.bid, "Annotation", 0))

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

    def refer(self, owner, column, target):
        self.execute(
            _SET_REFERENCE_SQL.format(column=bracketed(column)), target, int(owner)
        )

    def references(self, uid):
        (row,) = self.execute(_REFERENCES_SQL, int(uid))
        return tuple(row)

    def delete(self, *uids):
        removed = DeleteTakeoffsUseCase(self.writer).removed_rows(
            self.database, list(uids)
        )
        self.assertTrue(self.writer.delete_takeoffs(self.database, list(uids)))
        return RemovedTakeoffRows.from_value(removed.as_value())

    def restore(self, removed, *uids, moved=None, percents_left_out=0):
        restored = dict(zip(uids, self.place(len(uids)), strict=True))
        left_out = InsertTakeoffsUseCase(self.writer).restore_removed_rows(
            self.database, self.bid, removed, restored, moved or {}
        )
        self.assertEqual(left_out, percents_left_out)
        return restored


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

    def test_a_restored_text_has_its_stored_layer_or_none(self):
        layer = self.annotation_layer()
        self.annotate("text", Text="A")
        self.annotate("text", Text="B")
        self.execute(
            "UPDATE [BidTexts] SET [BidLayerUID]=? WHERE [UID]="
            "(SELECT MAX([UID]) FROM [BidTexts])",
            layer,
        )
        saved = self.saved_annotations()
        self.assertEqual([item.layer_uid for item in saved], [str(layer)] * 2)
        self.writer.delete_annotations(
            self.database, [(item.uid, "text") for item in saved]
        )
        self.restore_annotations(saved)
        rows = self.execute(_TEXT_LAYERS_SQL)
        self.assertEqual([row[0] for row in rows], [None, layer])

    def test_every_kind_of_annotation_without_a_layer_returns_without_one(self):
        self.annotation_layer()
        view = self.annotate("namedview", Text="View")
        for kind in _LAYERED_KINDS:
            self.annotate(
                kind, **({"BidPageViewUID": view} if kind == "hotlink" else {})
            )
        saved = [item for item in self.saved_annotations() if not item.is_namedview]
        self.assertEqual(len(saved), len(_LAYERED_KINDS))
        self.writer.delete_annotations(
            self.database, [(item.uid, item.annotation_type) for item in saved]
        )
        self.restore_annotations(saved)
        for kind in _LAYERED_KINDS:
            with self.subTest(kind=kind):
                table = ANNOTATION_TABLE_BY_TYPE[kind]
                stored = self.execute(_LAYERS_SQL.format(table=bracketed(table)))
                self.assertEqual([row[0] for row in stored], [None])

    def test_a_replaced_layer_is_the_listed_one_of_two_with_the_same_name(self):
        first = self.annotation_layer()
        second = int(
            self.writer.insert_layer(self.database, self.bid, "Annotation 2", 9)
        )
        self.annotate("text", Text="A")
        (saved,) = self.saved_annotations()
        saved.layer_uid, saved.stored_without_layer = "990", False
        specs = AnnotationWriteCoordinator.annotation_specs_from_saved([saved])
        self.execute("UPDATE [BidLayers] SET [Name]='Annotation' WHERE [UID]=?", second)
        for low, high in ((first, second), (second, first)):
            with self.subTest(listed=high):
                for uid, sequence in ((low, 1), (high, 5)):
                    self.execute(
                        "UPDATE [BidLayers] SET [Sequence]=? WHERE [UID]=?",
                        sequence,
                        uid,
                    )
                (placed,) = self.writer.with_existing_layers(
                    self.database, self.bid, specs
                )
                self.assertEqual(placed.layer_uid, str(high))

    def test_takeoffs_that_stayed_are_linked_to_the_restored_takeoff_again(self):
        for column in ("TypGroupTakeoffUID", "TypPageTakeoffUID", "TypGroupMarkerUID"):
            self.refer(self.third, column, int(self.first))
        self.refer(self.third, "ParentUID", int(self.first))
        removed = self.delete(self.first)
        self.assertEqual(self.references(self.third), (None,) * 4)
        new = int(self.restore(removed, self.first)[self.first])
        self.assertNotEqual(new, int(self.first))
        self.assertEqual(self.references(self.third), (new,) * 4)

    def test_a_link_changed_since_the_delete_is_not_overwritten(self):
        self.refer(self.third, "TypGroupTakeoffUID", int(self.first))
        self.refer(self.third, "TypPageTakeoffUID", int(self.first))
        removed = self.delete(self.first)
        self.refer(self.third, "TypGroupTakeoffUID", int(self.second))
        new = int(self.restore(removed, self.first)[self.first])
        self.assertEqual(self.references(self.third)[:2], (int(self.second), new))

    def test_a_linked_takeoff_deleted_since_then_is_left_out(self):
        self.refer(self.third, "TypGroupTakeoffUID", int(self.first))
        self.refer(self.first, "TypGroupTakeoffUID", int(self.second))
        removed = self.delete(self.first)
        self.writer.delete_takeoffs(self.database, [self.second, self.third])
        new = self.restore(removed, self.first)[self.first]
        self.assertEqual(self.references(new)[0], None)
        self.assertEqual(len(self.execute("SELECT [UID] FROM [BidTakeoffs]")), 1)

    def test_a_linked_takeoff_with_a_new_number_is_followed(self):
        self.refer(self.third, "TypGroupTakeoffUID", int(self.first))
        self.refer(self.first, "TypGroupTakeoffUID", int(self.third))
        removed = self.delete(self.first)
        moved = self.place(1)[0]
        new = self.restore(removed, self.first, moved={self.third: moved})[self.first]
        self.assertEqual(self.references(new)[0], int(moved))
        self.assertEqual(self.references(moved)[0], int(new))
        self.assertEqual(self.references(self.third)[0], None)

    def test_links_after_a_missing_one_return(self):
        self.refer(self.first, "TypGroupMarkerUID", int(self.second))
        self.refer(self.first, "TypPageTakeoffUID", int(self.third))
        removed = self.delete(self.first)
        self.writer.delete_takeoffs(self.database, [self.second])
        new = self.restore(removed, self.first)[self.first]
        self.assertEqual(self.references(new)[:3], (None, int(self.third), None))

    def test_takeoffs_deleted_together_are_linked_to_each_other_again(self):
        self.refer(self.first, "TypGroupTakeoffUID", int(self.second))
        self.refer(self.second, "TypPageTakeoffUID", int(self.first))
        self.refer(self.second, "TypGroupMarkerUID", int(self.third))
        self.refer(self.second, "ParentUID", int(self.first))
        removed = self.delete(self.first, self.second)
        self.assertNotIn("ParentUID", {column for _o, column, _t in removed.references})
        new = self.restore(removed, self.first, self.second)
        first, second = int(new[self.first]), int(new[self.second])
        self.assertEqual(self.references(first)[:3], (second, None, None))
        self.assertEqual(self.references(second)[:3], (None, first, int(self.third)))

    def test_percent_entries_return_for_the_restored_takeoff_only(self):
        self.execute(_ACTIVITY_SQL, 31, int(self.condition))
        self.execute(_PERCENT_SQL, 5, int(self.first), 40.5, 31, int(self.page), "{A}")
        self.execute(_PERCENT_SQL, 6, int(self.first), 60.0, None, None, None)
        self.execute(_PERCENT_SQL, 7, int(self.second), 80.0, None, None, None)
        removed = self.delete(self.first)
        self.assertEqual([r[2] for r in self.execute(_PERCENTS_SQL)], [80.0])
        new = int(self.restore(removed, self.first)[self.first])
        rows = [tuple(row) for row in self.execute(_PERCENTS_SQL)]
        self.assertEqual(
            [row[1:] for row in rows],
            [
                (new, 40.5, 31, int(self.page), "{A}"),
                (new, 60.0, None, None, None),
                (int(self.second), 80.0, None, None, None),
            ],
        )
        self.assertEqual(len({row[0] for row in rows}), 3)

    def test_a_percent_entry_whose_number_was_used_again_returns(self):
        self.execute(_PERCENT_SQL, 5, int(self.first), 40.0, None, None, None)
        removed = self.delete(self.first)
        self.execute(_PERCENT_SQL, 5, int(self.second), 80.0, None, None, None)
        new = int(self.restore(removed, self.first)[self.first])
        self.assertEqual(
            [tuple(row)[1:3] for row in self.execute(_PERCENTS_SQL)],
            [(new, 40.0), (int(self.second), 80.0)],
        )

    def test_a_percent_entry_of_a_deleted_activity_is_left_out(self):
        self.execute(_ACTIVITY_SQL, 31, int(self.condition))
        self.execute(_PERCENT_SQL, 5, int(self.first), 40.0, 31, None, None)
        self.execute(_PERCENT_SQL, 6, int(self.first), 60.0, None, None, None)
        removed = self.delete(self.first)
        self.execute("DELETE FROM [BidLaborActivity]")
        self.restore(removed, self.first, percents_left_out=1)
        self.assertEqual([r[2] for r in self.execute(_PERCENTS_SQL)], [60.0])

    def test_a_takeoff_without_other_rows_has_nothing_to_restore(self):
        self.refer(self.second, "TypGroupTakeoffUID", int(self.third))
        self.assertFalse(self.delete(self.first))
        self.assertEqual(self.references(self.second)[0], int(self.third))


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
            get_annotation_layer_uid=lambda: "3",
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

    def test_an_item_restored_without_a_layer_is_shown_as_it_is_read(self):
        self.shown_links(keeps=True)
        self.assertEqual(
            (self.added[0].layer_uid, self.added[0].stored_without_layer), ("3", True)
        )
        self.shown_links(keeps=False)
        self.assertEqual(
            (self.added[0].layer_uid, self.added[0].stored_without_layer), ("", False)
        )


if __name__ == "__main__":
    unittest.main()
