import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.dtos.update_condition_dto import UpdateConditionDto
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.use_cases.project.condition_summary_service import (
    ConditionSummaryService,
)
from ost_visualizer.application.use_cases.project.move_bids_use_case import (
    MoveBidsUseCase,
)
from ost_visualizer.domain.entities.area import BidArea, BidAreaChangeset
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.project_factory import build_loaded_files
from ost_visualizer.domain.services import uom_service
from ost_visualizer.domain.services.condition_quantity_service import (
    compute_page_quantities,
)
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.xml_documents import (
    parse_xml_file,
)
from ost_visualizer.presentation.components.project_tree_view import ProjectView
from ost_visualizer.presentation.handlers.project_write_handler import (
    ProjectWriteHandler,
)
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.integration.ai_takeoff import access_app_support as support

HANDLER = "ost_visualizer.presentation.handlers.project_write_handler"
WRITER = "ost_visualizer.infrastructure.mdb.mdb_writer.MdbWriter._require_write_columns"


class CrossSystemMdbWorkflowTests(unittest.TestCase):
    @skips.requires_access
    def test_mixed_project_scale_edit_reload_export_import(self):
        # Access's process-wide task ceiling requires isolation from other MDB tests.
        if os.environ.get("OSTV_CROSS_SYSTEM_ACCESS_CHILD") != "1":
            result = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "faulthandler",
                    "-m",
                    "unittest",
                    "tests." + self.id().removeprefix("tests."),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                env=isolated_child_environment(
                    self, OSTV_CROSS_SYSTEM_ACCESS_CHILD="1"
                ),
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            source = str(Path(directory) / "mixed.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(source), "Workflow")
            )
            connections = access.MdbConnectionManager()
            writer, reader = (
                access.MdbWriter(connections),
                access.MdbReader(connections),
            )
            self.addCleanup(connections.close)
            project = self._create_mixed_project(writer, reader, source)
            self._insert_mixed_takeoffs(writer, project)
            self._insert_mixed_annotations(writer, project)

            def reload(path=source, target_bid=project.bid):
                connections.close_database(path)
                return reader.get_bid_data(path, target_bid)

            before = reload()
            self._assert_mixed_readback(before, project)
            self._assert_page_scale_change(writer, project, before, reload)
            edited = self._assert_condition_and_page_edit(writer, project, reload)
            self._assert_rejected_and_repeated_scale_writes(
                writer, project, edited, reload
            )
            ost = str(Path(directory) / "mixed.ost")
            self._assert_exported_quantities(reader, project, edited, ost)
            target = str(Path(directory) / "imported.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(target), "Imported")
            )
            self.assertTrue(OstImporter(writer).import_ost(ost, target))
            hierarchy, _ = reader.parse_file(target)
            imported_bid = next(
                b.uid for b in hierarchy.orphan_bids if b.name == "Mixed workflow"
            )
            imported = reload(target, imported_bid)
            self.assertEqual(
                self.semantic_snapshot(imported), self.semantic_snapshot(edited)
            )
            self.assert_summary(imported)
            self.assertEqual(len(imported[1]), 5)
            self.assertEqual(len(imported[6]), 5)
            connections.close()

    def _create_mixed_project(self, writer, reader, source):
        bid = writer.create_bid(
            source,
            None,
            {
                "job_name": "Mixed workflow",
                "pages": [
                    {
                        "name": name,
                        "width": 42,
                        "height": 30,
                        "scale_factor1": 1,
                        "scale_factor2": 48,
                    }
                    for name in ("Plan A", "Plan B")
                ],
            },
        )
        self.assertIsNotNone(bid)
        pages = reader.get_bid_data(source, bid)[3]
        page_a, page_b = sorted(pages, key=lambda uid: pages[uid].name)
        areas = writer.save_bid_areas(
            source,
            bid,
            BidAreaChangeset(
                new=[BidArea("draft", bid, "0", "Level 1", 1)],
                updated=[],
                deleted_uids=[],
            ),
        )
        area = str(areas["draft"])
        self.assertTrue(writer.save_page_area(source, page_a, area))
        conditions = {}
        for name, kind, calc, uom in (
            ("Floor", Condition.TYPE_AREA, 11, 4),
            ("Wall", Condition.TYPE_LINEAR, 1, 1),
            ("Count", Condition.TYPE_COUNT, 0, 0),
            ("Opening", Condition.TYPE_ATTACHMENT, 0, 0),
        ):
            conditions[name] = writer.insert_condition(
                source,
                bid,
                CreateConditionSpec(
                    name=name,
                    condition_type=kind,
                    width=2,
                    depth=2,
                    height=8,
                    calc_type1=calc,
                    uom1=uom,
                ),
            )
            self.assertIsNotNone(conditions[name])
        return SimpleNamespace(
            source=source,
            bid=bid,
            page_a=page_a,
            page_b=page_b,
            area=area,
            conditions=conditions,
            root=None,
        )

    def _insert_mixed_takeoffs(self, writer, project):
        source, bid = project.source, project.bid
        page_a, page_b, area = project.page_a, project.page_b, project.area
        conditions = project.conditions
        root = writer.insert_takeoffs(
            source,
            bid,
            [
                InsertTakeoffSpec(
                    conditions["Floor"],
                    page_a,
                    area,
                    [0.25, 0.25, 96.25, 0.25, 96.25, 96.25, 0.25, 96.25],
                    raw_extras={"NameFontSize": 13, "NameFontName": "Arial"},
                )
            ],
        )[0]
        project.root = root
        specs = [
            InsertTakeoffSpec(
                conditions["Floor"],
                page_a,
                area,
                [4, 4, 8, 4, 8, 8, 4, 8],
                parent_uid=root,
            ),
            InsertTakeoffSpec(
                conditions["Opening"],
                page_a,
                area,
                [48.25, 48.25],
                parent_uid=root,
                rotation=17.5,
            ),
            InsertTakeoffSpec(
                conditions["Wall"], page_a, area, [0.25, 110.5, 24.25, 110.5]
            ),
            InsertTakeoffSpec(
                conditions["Count"], page_b, None, [12.25, 18.5], rotation=33.125
            ),
        ]
        self.assertEqual(len(writer.insert_takeoffs(source, bid, specs)), 4)

    def _insert_mixed_annotations(self, writer, project):
        page_a, page_b = project.page_a, project.page_b
        annotations = [
            InsertAnnotationSpec(
                page_a,
                "text",
                [12.25, 12.5, 48.25, 24.5],
                "#123456",
                1,
                properties={
                    "Text": "Room café / Ã©\n  end ",
                    "FontName": "Arial",
                    "FontSize": 12,
                },
            ),
            InsertAnnotationSpec(
                page_a,
                "callout",
                [60.25, 12.5, 72.25, 24.5],
                "#123456",
                1,
                properties={"Text": "Entrée", "FontName": "Arial", "FontSize": 12},
            ),
            InsertAnnotationSpec(
                page_a, "dimension", [0.25, 100.5, 96.25, 100.5], "#123456", 1
            ),
            InsertAnnotationSpec(
                page_a,
                "polygon",
                [20.25, 20.5, 25.25, 20.5, 25.25, 25.5],
                "#123456",
                1,
            ),
            InsertAnnotationSpec(page_b, "line", [1.25, 2.5, 7.25, 8.5], "#123456", 1),
        ]
        self.assertEqual(
            len(writer.insert_annotations(project.source, project.bid, annotations)),
            5,
        )

    def _assert_mixed_readback(self, before, project):
        self.assertEqual(len(before[1]), 5)
        self.assertEqual(before[4][project.page_a], project.area)
        self.assertEqual(sum(t.parent_uid == project.root for t in before[1]), 2)
        # Values read back from Access equal the specs written above.
        self.assertEqual(
            sorted((before[3][t.page_uid].name, tuple(t.position)) for t in before[1]),
            sorted(
                [
                    (
                        "Plan A",
                        (0.25, 0.25, 96.25, 0.25, 96.25, 96.25, 0.25, 96.25),
                    ),
                    ("Plan A", (4, 4, 8, 4, 8, 8, 4, 8)),
                    ("Plan A", (48.25, 48.25)),
                    ("Plan A", (0.25, 110.5, 24.25, 110.5)),
                    ("Plan B", (12.25, 18.5)),
                ]
            ),
        )
        self.assertEqual(
            sorted(
                (tuple(t.position), t.rotation, t.area_uid, t.name_font_size)
                for t in before[1]
            ),
            [
                (
                    (0.25, 0.25, 96.25, 0.25, 96.25, 96.25, 0.25, 96.25),
                    0.0,
                    project.area,
                    13,
                ),
                ((0.25, 110.5, 24.25, 110.5), 0.0, project.area, None),
                ((4.0, 4.0, 8.0, 4.0, 8.0, 8.0, 4.0, 8.0), 0.0, project.area, None),
                ((12.25, 18.5), 33.125, "0", None),
                ((48.25, 48.25), 17.5, project.area, None),
            ],
        )
        self.assertEqual(
            {a.annotation_type: a.properties.get("Text") for a in before[6]},
            {
                "text": "Room café / Ã©\n  end ",
                "callout": "Entrée",
                "dimension": None,
                "polygon": None,
                "line": None,
            },
        )
        self.assert_summary(before)

    def _assert_page_scale_change(self, writer, project, before, reload):
        page_a, page_b = project.page_a, project.page_b
        page_b_before = self.semantic_snapshot(before, only_page=page_b)
        self.assertTrue(writer.save_page_scale(project.source, page_a, 1, 24))
        scaled = reload()
        for old, new in zip(before[1], scaled[1], strict=False):
            expected = (
                [value / 2 for value in old.position]
                if old.page_uid == page_a
                else old.position
            )
            self.assertEqual(new.position, expected)
            self.assertEqual(new.rotation, old.rotation)
            self.assertEqual(new.parent_uid, old.parent_uid)
        self.assertEqual(
            self.semantic_snapshot(scaled, only_page=page_b), page_b_before
        )
        self.assert_summary(scaled)

    def _assert_condition_and_page_edit(self, writer, project, reload):
        source, conditions = project.source, project.conditions
        self.assertTrue(
            writer.update_condition(
                source,
                project.bid,
                conditions["Opening"],
                UpdateConditionDto({"width": 3, "notes": "Résumé / “5 €”"}),
            )
        )
        self.assertTrue(writer.save_page_name(source, project.page_a, "Plan A revised"))
        edited = reload()
        self.assertEqual(edited[0][conditions["Opening"]].width, 3)
        self.assertEqual(edited[0][conditions["Opening"]].notes, "Résumé / “5 €”")
        self.assertEqual(edited[3][project.page_a].name, "Plan A revised")
        self.assert_summary(edited)
        return edited

    def _assert_rejected_and_repeated_scale_writes(
        self, writer, project, edited, reload
    ):
        source = project.source
        # A rejected mixed geometry batch cannot alter the successful member.
        self.assertFalse(
            writer.save_takeoff_positions(
                source, [(project.root, [1, 1, 2, 1, 2, 2]), ("9999999", [1, 1])]
            )
        )
        self.assertEqual(
            self.semantic_snapshot(reload()), self.semantic_snapshot(edited)
        )
        for scale in (48, 24, 48, 24):
            self.assertTrue(writer.save_page_scale(source, project.page_a, 1, scale))
        self.assertEqual(
            self.semantic_snapshot(reload()), self.semantic_snapshot(edited)
        )

    def _assert_exported_quantities(self, reader, project, edited, ost):
        exported = OstExporter(uom_service).export(
            reader.get_raw_bid_data(project.source, project.bid), ost
        )
        self.assertTrue(exported.success, exported.error_message)
        expected_quantities = compute_page_quantities(edited[0], edited[1])
        for condition_element in (
            parse_xml_file(ost).getroot().findall("./Bid/BidConditions/BidCondition")
        ):
            quantity = sum(
                float(row.get("Quantity1"))
                for row in condition_element.findall(
                    "./BidAreaConditions/BidAreaCondition"
                )
            )
            self.assertEqual(
                quantity, expected_quantities[condition_element.get("UID")][0]
            )

    def assert_summary(self, data):
        conditions, takeoffs, areas, pages = data[:4]
        expected = compute_page_quantities(conditions, takeoffs)
        summary = ConditionSummaryService().build_summary(
            conditions=conditions,
            takeoffs=takeoffs,
            areas=list(areas.values()),
            folders=data[7],
            pages=[Page(uid, info.name) for uid, info in pages.items()],
        )
        nodes = list(summary.children)
        actual = {}
        while nodes:
            node = nodes.pop()
            nodes.extend(node.children)
            if node.kind == "condition":
                actual[node.condition_uid] = (
                    node.values.quantity1,
                    node.values.quantity2,
                    node.values.quantity3,
                )
        self.assertEqual(actual, expected)

    @staticmethod
    def semantic_snapshot(data, only_page=None):
        conditions, takeoffs, areas, pages = data[:4]
        by_uid = {takeoff.uid: takeoff for takeoff in takeoffs}
        area_names = {area.uid: area.name for area in areas.values()}

        def owner(uid):
            return conditions[by_uid[uid].condition_uid].name if uid in by_uid else None

        return (
            sorted(
                (
                    info.name,
                    info.scale_factor1,
                    info.scale_factor2,
                    area_names.get(data[4].get(uid)),
                )
                for uid, info in pages.items()
                if only_page is None or uid == only_page
            ),
            sorted(
                (
                    conditions[t.condition_uid].name,
                    pages[t.page_uid].name,
                    tuple(t.position),
                    t.rotation,
                    t.curve,
                    t.is_negative,
                    area_names.get(t.area_uid),
                    owner(t.parent_uid),
                    t.name_font_size,
                )
                for t in takeoffs
                if only_page is None or t.page_uid == only_page
            ),
            sorted(
                (
                    a.annotation_type,
                    pages[a.page_uid].name,
                    tuple(a.position),
                    a.color,
                    a.properties.get("Text"),
                )
                for a in data[6]
                if only_page is None or a.page_uid == only_page
            ),
            sorted(
                (
                    c.name,
                    c.condition_type,
                    c.width,
                    c.depth,
                    c.calc_type1,
                    c.uom1,
                    c.notes,
                )
                for c in conditions.values()
            ),
        )


class AccessTreeWriteErrorTests(unittest.TestCase):
    @support.in_access_child
    def test_a_refused_access_write_opens_one_dialog_and_changes_nothing(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with support.temporary_home() as home:
            path = Path(home) / "generated.mdb"
            bid_uid, _pages, _condition = support.seed_access_bid(
                path, [("P", 10, 10, 1, 1)]
            )
            with support.configured_app(Path(home), path, bid_uid) as (container, ref):
                database = str(path)
                service = container.get("project_write_service")
                data = container.get("project_data_service")
                project = str(service.create_project_result(database, "Stored").value)
                deferred = SimpleNamespace(
                    flush_for_file=lambda _path: True,
                    replaced_refusals=lambda: 0,
                    cancel_bid_selected_pages=lambda _path, _uids: None,
                    cancel_bid_selected_pages_for_file=lambda _path: None,
                )
                ui = SimpleNamespace(get_selected_bid_ref=lambda: None)
                handler = ProjectWriteHandler(None, data, service, ui, deferred)
                before = self._rows(path)
                bid = BidRef(database, ref.bid_uid)
                commands = (
                    ("Move Error", lambda: handler.move_bids([bid], project)),
                    ("Move Error", lambda: handler.delete_bids([bid])),
                    (
                        "Paste Error",
                        lambda: handler.paste_bids([bid], project, is_cut=True),
                    ),
                    ("Restore Error", lambda: handler.restore_bids([bid])),
                    ("Job Status", lambda: handler.update_bid_job_status(bid, None)),
                    (
                        "Delete Error",
                        lambda: handler.delete_projects(database, [project]),
                    ),
                    (
                        "Rename Error",
                        lambda: self._rename_in_the_tree(
                            app, handler, data, database, project, "Refused", "Stored"
                        ),
                    ),
                )
                for title, command in commands:
                    with (
                        self.subTest(title=title),
                        patch(WRITER, side_effect=OSError("could not lock file")),
                        patch(f"{HANDLER}.show_error") as critical,
                        patch(f"{HANDLER}.confirm", return_value=True),
                    ):
                        command()
                        critical.assert_called_once()
                        self.assertEqual(critical.call_args.args[1], title)
                for result in self._create_results(service, database):
                    self.assertFalse(result.write_success)
                    self.assertEqual(result.failure_reason, "could not lock file")
                self.assertEqual(self._rows(path), before)
                self._refuse_the_second_project(handler, service, path, bid, project)
                self._keep_a_stored_rename(app, handler, data, service, project, path)
                self._keep_changes_whose_listener_failed(
                    handler, service, container.get("event_bus"), path, bid, project
                )
                self.assertTrue(handler.move_bids([bid], None))
                before = self._rows(path)
                self.assertTrue(handler.move_bids([bid], project))
                self.assertNotEqual(self._rows(path), before)

    def _refuse_the_second_project(self, handler, service, path, bid, project):
        database = str(path)
        copy = BidRef(database, service.duplicate_bid(database, bid.bid_uid))
        service.move_bids(database, [copy.bid_uid], project)
        move = MoveBidsUseCase.execute
        locked = OSError("could not lock file")

        def refuse(bid_uid):
            def execute(use_case, database_path, bid_uids, *projects):
                if bid_uid in bid_uids:
                    raise locked
                return move(use_case, database_path, bid_uids, *projects)

            return patch.object(MoveBidsUseCase, "execute", execute)

        for title, command in (
            ("Move Error", handler.delete_bids),
            ("Restore Error", handler.restore_bids),
        ):
            before = self._rows(path)
            with (
                self.subTest(title=title, projects=2),
                refuse(copy.bid_uid),
                patch(f"{HANDLER}.show_error") as critical,
                patch(f"{HANDLER}.confirm", return_value=True),
            ):
                command([bid, copy])
                critical.assert_called_once()
                self.assertEqual(critical.call_args.args[1], title)
                self.assertIn("Failed to ", critical.call_args.args[2])
                self.assertEqual(self._rows(path), before)
            with patch(f"{HANDLER}.confirm", return_value=True):
                command([bid, copy])
            self.assertNotEqual(self._rows(path), before)

    def _keep_a_stored_rename(self, app, handler, data, service, project, path):
        with (
            patch.object(service, "_reload_database", return_value=False),
            patch(f"{HANDLER}.show_warning") as warning,
            patch(f"{HANDLER}.show_error") as critical,
        ):
            self._rename_in_the_tree(
                app, handler, data, str(path), project, "Renamed", "Renamed"
            )
        critical.assert_not_called()
        warning.assert_called_once()
        self.assertEqual(warning.call_args.args[1], "Refresh Error")
        self.assertIn((int(project), "Renamed"), self._rows(path)[1])
        self.assertTrue(service.reload_and_notify(str(path)))

    def _keep_changes_whose_listener_failed(
        self, handler, service, events, path, bid, project
    ):
        database = str(path)
        handler.move_bids([bid], None)
        spare = str(service.create_project_result(database, "Spare").value)
        projects = len(self._rows(path)[1])

        error = RuntimeError("listener failed")

        def fail(**_event):
            raise error

        events.subscribe(AppEvents.DATABASE_REFRESHED, fail)
        try:
            for command in (
                lambda: handler.move_bids([bid], project),
                lambda: handler.restore_bids([bid]),
                lambda: handler.rename_project(project, "Kept", database),
                lambda: handler.delete_projects(database, [spare]),
            ):
                before = self._rows(path)
                with (
                    patch(f"{HANDLER}.show_warning") as warning,
                    patch(f"{HANDLER}.show_error") as critical,
                    patch(f"{HANDLER}.confirm", return_value=True),
                ):
                    command()
                critical.assert_not_called()
                warning.assert_called_once_with(
                    None,
                    "Refresh Error",
                    "The change was saved, but the project tree could not be "
                    "refreshed. Reopen the database to see the change.",
                )
                self.assertNotEqual(self._rows(path), before)
            created = service.create_project_result(database, "Once")
            self.assertTrue(created.refresh_failed)
            self.assertIn((int(created.value), "Once"), self._rows(path)[1])
            self.assertEqual(len(self._rows(path)[1]), projects)
        finally:
            events.unsubscribe(AppEvents.DATABASE_REFRESHED, fail)

    @staticmethod
    def _create_results(service, database):
        with patch(WRITER, side_effect=OSError("could not lock file")):
            return (
                service.create_bid_result(database, None, {"job_name": "New"}),
                service.create_project_result(database, "New"),
            )

    def _rename_in_the_tree(
        self, app, handler, data, database, project, name, expected
    ):
        view = ProjectView(
            None, SimpleNamespace(publish=lambda *_args, **_options: None)
        )
        view.set_ui_access_manager(
            SimpleNamespace(
                is_allowed=lambda _feature: True,
                can_edit_project=lambda _path, _uid: True,
            )
        )
        view.on_rename_project = handler.rename_project
        view.build_complete_structure(build_loaded_files(data.get_hierarchy()))
        view.top_tree.expandAll()
        view.show()
        item, _info = view._find_project_item(project, database)
        view._start_project_rename(item, project, database)
        app.processEvents()
        editor = view.top_tree.viewport().findChild(QtWidgets.QLineEdit)
        editor.setText(name)
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
        app.processEvents()
        self.assertEqual(item.text(0), expected)
        view.close()
        view.deleteLater()

    @staticmethod
    def _rows(path):
        connection = support.access._connect_mdb(path)
        try:
            cursor = connection.cursor()
            return [
                [tuple(row) for row in cursor.execute(sql).fetchall()]
                for sql in (
                    "SELECT [UID],[BidProjectUID],[JobStatusUID] FROM [Bids] ORDER BY [UID]",
                    "SELECT [UID],[Name] FROM [BidProjects] ORDER BY [UID]",
                )
            ]
        finally:
            connection.close()
