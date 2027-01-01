import logging
import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import create_autospec

from ost_visualizer.application.dtos.collaboration_dtos import (
    ConcurrencyToken,
    ResourceRef,
)
from ost_visualizer.application.dtos.user_workspace_state_dtos import (
    UserBidWorkspaceState,
    UserPageViewState,
)
from ost_visualizer.application.use_cases.project.load_bid_use_case import (
    LoadBidUseCase,
    PreparedBidLoad,
)
from ost_visualizer.domain.aggregates.ost_aggregate import OstAggregate
from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.condition_folder import BidConditionFolder
from ost_visualizer.domain.entities.file_results import BidLoadResult
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.page_info import BidPageInfo
from ost_visualizer.domain.entities.takeoff import Takeoff

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyBidInfo,
    HierarchyData,
    HierarchyFileEntry,
)
from ost_visualizer.domain.repositories.i_project_repository import IProjectRepository
from ost_visualizer.domain.services.file_manager_service import FileManager
from ost_visualizer.domain.services.project_data_service import ProjectDataService
from ost_visualizer.domain.services.uom_service import (
    UOM_CUBIC_FEET,
    UOM_LINEAR_FEET,
    UOM_M,
    UOM_M2,
    UOM_M3,
    UOM_SQUARE_FEET,
)
from tests.integration.quantities.uom_support import (
    _app as _uom_support__app,
    _condition as _uom_support__condition,
)


def _quiet_logger():
    logger = logging.getLogger("test.load_bid")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    return logger


class LoadBidUseCaseTests(unittest.TestCase):
    @staticmethod
    def _apply_with_workspace_state(workspace_state):
        loaded_pages = {}

        def set_pages(pages):
            return loaded_pages.update(pages)

        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: None,
            set_pages=set_pages,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        bid_data = BidLoadResult(
            pages={
                "p1": Page(
                    uid="p1",
                    name="Page 1",
                    zoom_fac=1.25,
                    current_x=1.0,
                    current_y=2.0,
                ),
                "p2": Page(uid="p2", name="Page 2"),
            },
            selected_page_uid="p1",
        )
        use_case = LoadBidUseCase(
            model,
            SimpleNamespace(
                replace_cover_sheet_data=lambda *_args: None,
                replace_page_delete_content_uids=lambda *_args: None,
                set_bid_layer_visibility=lambda _layers: None,
            ),
            SimpleNamespace(apply_bid_load=lambda _database_id: None),
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        use_case.apply_prepared(
            BidRef("sql-database", "42"),
            PreparedBidLoad(bid_data, workspace_state),
        )
        return model, loaded_pages

    def test_loads_concurrency_tokens_before_bid_state(self):
        calls = []

        class FileManager:
            def prepare_bid_load(self, bid_uid, file_path):
                calls.append(("state", file_path, bid_uid))
                return BidLoadResult()

            def apply_bid_load(self, file_path):
                calls.append(("apply", file_path))

        class ConcurrencyTokens:
            def load_bid(self, file_path, bid_uid):
                calls.append(("tokens", file_path, bid_uid))

        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: None,
            set_pages=lambda _pages: None,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        project_data = SimpleNamespace(
            replace_cover_sheet_data=lambda *_args: None,
            replace_page_delete_content_uids=lambda *_args: None,
            set_bid_layer_visibility=lambda _layers: None,
        )
        use_case = LoadBidUseCase(
            model,
            project_data,
            FileManager(),
            ConcurrencyTokens(),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        self.assertTrue(use_case.execute(BidRef("database-id", "42")))
        self.assertEqual(
            calls,
            [
                ("tokens", "database-id", "42"),
                ("state", "database-id", "42"),
                ("apply", "database-id"),
            ],
        )
        self.assertEqual(model.current_bid_ref, BidRef("database-id", "42"))
        self.assertIsNone(model.current_bid)
        self.assertEqual(model.bid_conditions, {})
        self.assertEqual(model.bid_takeoffs, [])
        self.assertIsNone(model.last_selected_page_uid)

    def test_sql_execute_rejects_synchronous_navigation_read(self):
        use_case = LoadBidUseCase(
            SimpleNamespace(),
            SimpleNamespace(),
            SimpleNamespace(),
            SimpleNamespace(),
            SimpleNamespace(uses_sql_workspace=lambda _database_id: True),
        )
        with self.assertRaisesRegex(RuntimeError, "background navigation service"):
            use_case.execute(BidRef("sql-database", "42"))
        with self.assertRaisesRegex(RuntimeError, "background navigation service"):
            use_case.execute(BidRef("sql-database", "7"))

    def test_execute_with_empty_bid_uid_loads_nothing(self):
        calls = []
        use_case = LoadBidUseCase(
            SimpleNamespace(),
            SimpleNamespace(),
            SimpleNamespace(
                prepare_bid_load=lambda *_args: calls.append("prepare"),
                apply_bid_load=lambda *_args: calls.append("apply"),
            ),
            SimpleNamespace(load_bid=lambda *_args: calls.append("tokens")),
            SimpleNamespace(uses_sql_workspace=lambda *_args: calls.append("sql")),
            logger=_quiet_logger(),
        )
        self.assertFalse(use_case.execute(BidRef("database-id", "")))
        self.assertEqual(calls, [])

    def test_prepare_reads_sql_workspace_state_only_for_sql_databases(self):
        calls = []
        workspace_state = UserBidWorkspaceState(active_page_uid="p2")
        versions = (
            (ResourceRef("bid", "42", 42), ConcurrencyToken(b"\x00" * 7 + b"\x01")),
        )
        bid_data = BidLoadResult()

        def build(uses_sql):
            return LoadBidUseCase(
                SimpleNamespace(),
                SimpleNamespace(),
                SimpleNamespace(prepare_bid_load=lambda *_args: bid_data),
                SimpleNamespace(load_bid=lambda *_args: versions),
                SimpleNamespace(
                    uses_sql_workspace=lambda _database_id: uses_sql,
                    load_bid_state=lambda file_path, bid_uid: (
                        calls.append((file_path, bid_uid)) or workspace_state
                    ),
                ),
            )

        prepared = build(True).prepare(BidRef("sql-database", "42"))
        self.assertIs(prepared.bid_data, bid_data)
        self.assertIs(prepared.sql_workspace_state, workspace_state)
        self.assertEqual(prepared.resource_versions, versions)
        self.assertEqual(calls, [("sql-database", "42")])
        prepared = build(False).prepare(BidRef("database.mdb", "42"))
        self.assertIsNone(prepared.sql_workspace_state)
        self.assertEqual(prepared.resource_versions, versions)
        self.assertEqual(calls, [("sql-database", "42")])

    def test_apply_prepared_checks_versions_inside_mutation_scope(self):
        events = []
        versions = (
            (ResourceRef("bid", "42", 42), ConcurrencyToken(b"\x00" * 7 + b"\x01")),
        )

        class Tokens:
            current = True

            @contextmanager
            def mutation_scope(self, file_path):
                events.append(("enter", file_path))
                try:
                    yield
                finally:
                    events.append(("exit", file_path))

            def bid_versions_are_current(self, file_path, bid_uid, resource_versions):
                events.append(("check", file_path, bid_uid, resource_versions))
                return self.current

        tokens = Tokens()
        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: None,
            set_pages=lambda _pages: events.append(("pages",)),
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        use_case = LoadBidUseCase(
            model,
            SimpleNamespace(set_bid_layer_visibility=lambda _layers: None),
            SimpleNamespace(
                apply_bid_load=lambda file_path: events.append(("apply", file_path))
            ),
            tokens,
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        prepared = PreparedBidLoad(BidLoadResult(), None, versions)
        bid_ref = BidRef("sql-database", "42")
        self.assertTrue(use_case.apply_prepared(bid_ref, prepared))
        self.assertEqual(
            events,
            [
                ("enter", "sql-database"),
                ("check", "sql-database", "42", versions),
                ("apply", "sql-database"),
                ("pages",),
                ("exit", "sql-database"),
            ],
        )
        self.assertEqual(model.current_bid_ref, bid_ref)
        events.clear()
        tokens.current = False
        model.current_bid_ref = None
        self.assertFalse(use_case.apply_prepared(bid_ref, prepared))
        self.assertEqual(
            events,
            [
                ("enter", "sql-database"),
                ("check", "sql-database", "42", versions),
                ("exit", "sql-database"),
            ],
        )
        self.assertIsNone(model.current_bid_ref)

    def test_projects_sql_cover_sheet_snapshots_with_prepared_bid_state(self):
        calls = []
        cover_sheet = object()

        class FileManager:
            def prepare_bid_load(self, bid_uid, file_path):
                return BidLoadResult(
                    cover_sheet_data=cover_sheet,
                    page_delete_content_uids=frozenset({"page-1"}),
                )

            def apply_bid_load(self, file_path):
                calls.append(("apply", file_path))

        class ProjectData:
            def set_bid_layer_visibility(self, _layers):
                pass

            def replace_cover_sheet_data(self, database_id, bid_uid, value):
                calls.append(("cover", database_id, bid_uid, value))

            def replace_page_delete_content_uids(self, database_id, bid_uid, page_uids):
                calls.append(("delete-content", database_id, bid_uid, page_uids))

        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: None,
            set_pages=lambda _pages: None,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        use_case = LoadBidUseCase(
            model,
            ProjectData(),
            FileManager(),
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        self.assertTrue(use_case.execute(BidRef("sql-database", "42")))
        self.assertEqual(
            calls,
            [
                ("apply", "sql-database"),
                ("cover", "sql-database", "42", cover_sheet),
                (
                    "delete-content",
                    "sql-database",
                    "42",
                    frozenset({"page-1"}),
                ),
            ],
        )
        self.assertIs(calls[1][3], cover_sheet)

    def test_cover_sheet_and_delete_content_are_only_projected_when_loaded(self):
        calls = []

        class ProjectData:
            def set_bid_layer_visibility(self, layers):
                calls.append(("layers", list(layers)))

            def replace_cover_sheet_data(self, *args):
                calls.append(("cover", args))

            def replace_page_delete_content_uids(self, *args):
                calls.append(("delete-content", args))

        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: None,
            set_pages=lambda _pages: None,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        use_case = LoadBidUseCase(
            model,
            ProjectData(),
            SimpleNamespace(apply_bid_load=lambda _database_id: None),
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        self.assertTrue(
            use_case.apply_prepared(
                BidRef("database.mdb", "42"), PreparedBidLoad(BidLoadResult(), None)
            )
        )
        self.assertEqual(calls, [("layers", [])])
        self.assertTrue(
            use_case.apply_prepared(
                BidRef("database.mdb", "42"),
                PreparedBidLoad(
                    BidLoadResult(page_delete_content_uids=frozenset()), None
                ),
            )
        )
        self.assertEqual(
            calls,
            [
                ("layers", []),
                ("layers", []),
                ("delete-content", ("database.mdb", "42", frozenset())),
            ],
        )

    def test_layer_visibility_maps_are_rebuilt_from_loaded_layers(self):
        projected_layers = []
        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: None,
            set_pages=lambda _pages: None,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
            bid_layer_visibility={"stale": True},
            bid_layer_names_by_uid={"stale": "stale"},
            bid_layer_visibility_by_name={"stale": True},
            stored_layer_names={"stale": "Stale"},
        )
        layers = [
            BidLayer(uid="1", bid_uid="42", name=" Walls ", show=True, sequence=1),
            BidLayer(uid="2", bid_uid="42", name="Floors", show=False, sequence=2),
            BidLayer(uid="", bid_uid="42", name="No UID", show=True, sequence=3),
            BidLayer(uid="4", bid_uid="42", name="  ", show=True, sequence=4),
        ]

        def set_bid_layer_visibility(value):
            return projected_layers.append(value)

        use_case = LoadBidUseCase(
            model,
            SimpleNamespace(set_bid_layer_visibility=set_bid_layer_visibility),
            SimpleNamespace(apply_bid_load=lambda _database_id: None),
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        self.assertTrue(
            use_case.apply_prepared(
                BidRef("database.mdb", "42"),
                PreparedBidLoad(BidLoadResult(bid_layers=layers), None),
            )
        )
        self.assertEqual(model.bid_layer_visibility, {"1": True, "2": False, "4": True})
        self.assertEqual(model.bid_layer_names_by_uid, {"1": "walls", "2": "floors"})
        self.assertEqual(model.stored_layer_names, {})
        self.assertEqual(
            model.bid_layer_visibility_by_name, {"walls": True, "floors": False}
        )
        self.assertEqual(model.bid_layers, layers)
        self.assertIsNot(model.bid_layers, layers)
        self.assertEqual(projected_layers, [model.bid_layers])
        self.assertIs(model.bid_layers_unread, False)
        self.assertTrue(
            use_case.apply_prepared(
                BidRef("database.mdb", "42"),
                PreparedBidLoad(BidLoadResult(bid_layers_unread=True), None),
            )
        )
        self.assertIs(model.bid_layers_unread, True)

    def test_pages_are_built_from_bid_page_info_when_no_pages_are_prepared(self):
        loaded = {}

        def set_pages(pages):
            return loaded.update(pages)

        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: None,
            set_pages=set_pages,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        use_case = LoadBidUseCase(
            model,
            SimpleNamespace(set_bid_layer_visibility=lambda _layers: None),
            SimpleNamespace(apply_bid_load=lambda _database_id: None),
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        takeoff = Takeoff(uid="tk1", condition_uid="c1", page_uid="p1")
        self.assertTrue(
            use_case.apply_prepared(
                BidRef("database.mdb", "42"),
                PreparedBidLoad(
                    BidLoadResult(
                        bid_pages={"p1": BidPageInfo(name="Built", zoom_fac=2.0)},
                        bid_takeoffs=[takeoff],
                        selected_page_uid="p1",
                    ),
                    None,
                ),
            )
        )
        self.assertEqual(list(loaded), ["p1"])
        self.assertEqual(loaded["p1"].name, "Built")
        self.assertEqual(loaded["p1"].zoom_fac, 2.0)
        self.assertEqual(loaded["p1"].takeoffs, [takeoff])
        self.assertEqual(model.last_selected_page_uid, "p1")

    def test_a_loaded_bid_replaces_everything_of_the_bid_open_before(self):
        file_manager = FileManager(create_autospec(IProjectRepository, instance=True))
        model = OstAggregate(file_manager)
        model.set_hierarchy(
            HierarchyData(
                [
                    HierarchyFileEntry(
                        "database.mdb", orphan_bids=[HierarchyBidInfo("42", "New bid")]
                    )
                ]
            )
        )
        model.current_bid_ref = BidRef("database.mdb", "41")
        model.bid_areas = {"old": BidArea("old", "41", "", "Old area", 1)}
        model.bid_takeoff_extras = {"old": {"Text": "old"}}
        model.bid_condition_folders = {"old": BidConditionFolder("old", "Old folder")}
        model.page_area_selections = {"p1": "old"}
        model.set_pages({"p1": Page("p1", "Old page")})
        model.set_annotations([BidAnnotation("old", "text", "p1")])
        model.select_pages(["p1"])
        use_case = LoadBidUseCase(
            model,
            ProjectDataService(model),
            file_manager,
            SimpleNamespace(load_bid=lambda _database_id, _bid_uid: None),
            SimpleNamespace(uses_sql_workspace=lambda _database_id: False),
        )
        takeoff = Takeoff(uid="t1", condition_uid="c1", page_uid="p1", area_uid="a1")
        self.assertIs(
            use_case.apply_prepared(
                BidRef("database.mdb", "42"),
                PreparedBidLoad(
                    BidLoadResult(
                        bid_conditions={"c1": Condition("c1", "Slab", 1)},
                        bid_takeoffs=[takeoff],
                        bid_areas={"a1": BidArea("a1", "42", "", "Level 1", 1)},
                        pages={"p1": Page("p1", "New page")},
                        page_area_selections={"p1": "a1"},
                        bid_annotations=[BidAnnotation("n1", "text", "p1")],
                        bid_condition_folders={"f1": BidConditionFolder("f1", "Deck")},
                        takeoff_extras={"t1": {"Text": "note"}},
                    ),
                    None,
                ),
            ),
            True,
        )
        self.assertEqual(model.current_bid_ref, BidRef("database.mdb", "42"))
        self.assertEqual(model.current_bid.name, "New bid")
        self.assertEqual(model.bid_areas, {"a1": BidArea("a1", "42", "", "Level 1", 1)})
        self.assertEqual(model.get_takeoff_extras("t1"), {"Text": "note"})
        self.assertEqual(model.get_takeoff_extras("old"), {})
        self.assertEqual(
            model.bid_condition_folders, {"f1": BidConditionFolder("f1", "Deck")}
        )
        self.assertEqual(model.page_area_selections, {"p1": "a1"})
        self.assertEqual(model.get_page_name("p1"), "New page")
        self.assertEqual(
            [annotation.uid for annotation in model.get_page_annotations("p1")], ["n1"]
        )
        self.assertEqual(model.get_selected_pages(), [])
        self.assertEqual(file_manager.current_file_path, "database.mdb")

    def test_a_view_of_a_deleted_page_does_not_stop_the_views_after_it(self):
        _model, pages = self._apply_with_workspace_state(
            UserBidWorkspaceState(
                active_page_uid="p2",
                page_views={
                    "deleted-page": UserPageViewState(
                        zoom_fac=9.0, current_x=9.0, current_y=9.0
                    ),
                    "p1": UserPageViewState(zoom_fac=2.0, current_x=3.0, current_y=4.0),
                    "p2": UserPageViewState(zoom_fac=5.0, current_x=6.0, current_y=7.0),
                },
            )
        )
        self.assertEqual(
            {
                uid: (page.zoom_fac, page.current_x, page.current_y)
                for uid, page in pages.items()
            },
            {"p1": (2.0, 3.0, 4.0), "p2": (5.0, 6.0, 7.0)},
        )

    def test_user_selected_page_and_precise_view_override_shared_sql_state(self):
        workspace_state = UserBidWorkspaceState(
            active_page_uid="p2",
            page_views={
                "p2": UserPageViewState(
                    zoom_fac=3.125,
                    current_x=10.1250000001,
                    current_y=20.8750000001,
                )
            },
        )
        model, pages = self._apply_with_workspace_state(workspace_state)
        self.assertEqual(model.last_selected_page_uid, "p2")
        self.assertEqual(pages["p2"].zoom_fac, 3.125)
        self.assertEqual(pages["p2"].current_x, 10.1250000001)
        self.assertEqual(pages["p2"].current_y, 20.8750000001)
        self.assertEqual(
            (pages["p1"].zoom_fac, pages["p1"].current_x, pages["p1"].current_y),
            (0.0, 0.0, 0.0),
        )

    def test_missing_user_selected_page_does_not_restore_shared_page(self):
        model, pages = self._apply_with_workspace_state(
            UserBidWorkspaceState(
                active_page_uid="deleted-page",
                page_views={
                    "deleted-page": UserPageViewState(
                        zoom_fac=9.0, current_x=9.0, current_y=9.0
                    )
                },
            )
        )
        self.assertIsNone(model.last_selected_page_uid)
        self.assertEqual(sorted(pages), ["p1", "p2"])
        for page_uid in ("p1", "p2"):
            self.assertEqual(
                (
                    pages[page_uid].zoom_fac,
                    pages[page_uid].current_x,
                    pages[page_uid].current_y,
                ),
                (0.0, 0.0, 0.0),
            )

    def test_sql_without_workspace_row_does_not_use_shared_page_view_columns(self):
        model, pages = self._apply_with_workspace_state(UserBidWorkspaceState())
        self.assertIsNone(model.last_selected_page_uid)
        self.assertEqual(
            (pages["p1"].zoom_fac, pages["p1"].current_x, pages["p1"].current_y),
            (0.0, 0.0, 0.0),
        )

    def test_users_restore_independent_active_pages(self):
        first, first_pages = self._apply_with_workspace_state(
            UserBidWorkspaceState(
                active_page_uid="p1",
                page_views={
                    "p1": UserPageViewState(zoom_fac=2.0, current_x=3.0, current_y=4.0)
                },
            )
        )
        second, second_pages = self._apply_with_workspace_state(
            UserBidWorkspaceState(
                active_page_uid="p2",
                page_views={
                    "p1": UserPageViewState(zoom_fac=5.0, current_x=6.0, current_y=7.0)
                },
            )
        )
        self.assertEqual(first.last_selected_page_uid, "p1")
        self.assertEqual(second.last_selected_page_uid, "p2")
        self.assertEqual(
            (
                first_pages["p1"].zoom_fac,
                first_pages["p1"].current_x,
                first_pages["p1"].current_y,
            ),
            (2.0, 3.0, 4.0),
        )
        self.assertEqual(
            (
                second_pages["p1"].zoom_fac,
                second_pages["p1"].current_x,
                second_pages["p1"].current_y,
            ),
            (5.0, 6.0, 7.0),
        )

    def test_mdb_without_client_state_preserves_database_page_and_view(self):
        model, pages = self._apply_with_workspace_state(None)
        self.assertEqual(model.last_selected_page_uid, "p1")
        self.assertEqual(pages["p1"].zoom_fac, 1.25)
        self.assertEqual(pages["p1"].current_x, 1.0)
        self.assertEqual(pages["p1"].current_y, 2.0)
        self.assertEqual(
            (pages["p2"].zoom_fac, pages["p2"].current_x, pages["p2"].current_y),
            (0.0, 0.0, 0.0),
        )


class ConditionUomConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _uom_support__app()
        cls.quit_on_close = cls.app.quitOnLastWindowClosed()
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.setQuitOnLastWindowClosed(cls.quit_on_close)

    def tearDown(self):
        self.app.processEvents()

    def test_bid_load_reconstruction_normalizes_metric_condition_uoms(self):
        condition = _uom_support__condition()
        bid_info = HierarchyBidInfo(uid="42", name="Metric", measure_base=1)
        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: bid_info,
            set_pages=lambda _pages: None,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        project_data = SimpleNamespace(
            replace_cover_sheet_data=lambda *_args: None,
            replace_page_delete_content_uids=lambda *_args: None,
            set_bid_layer_visibility=lambda _layers: None,
        )
        use_case = LoadBidUseCase(
            model,
            project_data,
            SimpleNamespace(apply_bid_load=lambda _database_id: None),
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        self.assertTrue(
            use_case.apply_prepared(
                BidRef("metric.mdb", "42"),
                PreparedBidLoad(
                    BidLoadResult(bid_conditions={condition.uid: condition}), None
                ),
            )
        )
        self.assertEqual(
            (condition.uom1, condition.uom2, condition.uom3),
            (UOM_M, UOM_M2, UOM_M3),
        )

    def _apply_conditions(self, bid_info, conditions):
        model = SimpleNamespace(
            current_bid_ref=None,
            find_bid_info=lambda _bid_ref: bid_info,
            set_pages=lambda _pages: None,
            set_annotations=lambda _annotations: None,
            deselect_pages=lambda: None,
        )
        use_case = LoadBidUseCase(
            model,
            SimpleNamespace(set_bid_layer_visibility=lambda _layers: None),
            SimpleNamespace(apply_bid_load=lambda _database_id: None),
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda *_args: False),
        )
        self.assertTrue(
            use_case.apply_prepared(
                BidRef("metric.mdb", "42"),
                PreparedBidLoad(BidLoadResult(bid_conditions=conditions), None),
            )
        )
        return model

    def test_bid_load_keeps_imperial_uoms_and_skips_normalization_without_bid(self):
        imperial = _uom_support__condition("imperial")
        model = self._apply_conditions(
            HierarchyBidInfo(uid="42", name="Imperial", measure_base=0),
            {imperial.uid: imperial},
        )
        self.assertEqual(
            (imperial.uom1, imperial.uom2, imperial.uom3),
            (UOM_LINEAR_FEET, UOM_SQUARE_FEET, UOM_CUBIC_FEET),
        )
        self.assertEqual(model.current_bid.measure_base, 0)
        unknown_bid = _uom_support__condition("unknown")
        model = self._apply_conditions(None, {unknown_bid.uid: unknown_bid})
        self.assertIsNone(model.current_bid)
        self.assertEqual(
            (unknown_bid.uom1, unknown_bid.uom2, unknown_bid.uom3),
            (UOM_LINEAR_FEET, UOM_SQUARE_FEET, UOM_CUBIC_FEET),
        )
        self.assertEqual(model.bid_conditions, {unknown_bid.uid: unknown_bid})
