import os
import unittest
from types import SimpleNamespace

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.condition_summary_dtos import (
    ConditionSummaryGrouping,
)
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.cdn_type import CdnType
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.condition_folder import BidConditionFolder
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.pattern import SOLID
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.components.conditions_sidebar import ConditionsSidebar
from ost_visualizer.presentation.components.page_combo import PageComboBox
from ost_visualizer.presentation.coordinators.sidebar_coordinator import (
    SidebarCoordinator,
)
from ost_visualizer.presentation.utils.condition_icon import make_condition_color_icon

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _usage_read_failed() -> RuntimeError:
    return RuntimeError("usage read failed")


def _quantities_must_not_be_computed_without() -> AssertionError:
    return AssertionError("quantities must not be computed without a page")


def _empty_partial_update_must_not_compute() -> AssertionError:
    return AssertionError("empty partial update must not compute quantities")


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class SidebarCoordinatorConditionBehaviorTests(unittest.TestCase):
    def _make_conditions(self, count: int, prefix: str = "c"):
        return {
            f"{prefix}{index}": Condition(
                uid=f"{prefix}{index}",
                name=f"Condition {index}",
                ref_no=index,
            )
            for index in range(1, count + 1)
        }

    def _make_sidebar_coordinator(self, conditions, highlighted=(), folders=None):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)

        class UiState:
            def __init__(self, highlighted_uids):
                self.highlighted_condition_uids = set(highlighted_uids)
                self.state = SimpleNamespace(grayscale_enabled=False)
                self._bid_ref = BidRef("db.mdb", "bid-1")

            def get_selected_bid_ref(self):
                return self._bid_ref

            def set_highlighted_conditions(self, uids):
                self.highlighted_condition_uids = set(uids)

        ui_state = UiState(highlighted)
        project_data = SimpleNamespace(
            get_bid_conditions=lambda: conditions,
            get_bid_condition_folders=lambda: folders or {},
            are_condition_folders_unread=lambda: False,
            get_bid=lambda _bid_ref: SimpleNamespace(name="Project"),
            set_bid_layer_visibility=lambda _layers: None,
        )
        read_service = SimpleNamespace(
            read_bid_layers=lambda _file_path, _bid_uid: [],
            read_cdn_types=lambda _file_path: {},
        )
        coordinator = SidebarCoordinator(read_service, ui_state, project_data)
        coordinator.conditions_sidebar = sidebar
        return coordinator, sidebar, ui_state

    def test_layer_coordinator_keeps_empty_loaded_bid_distinct_from_no_bid(self):
        calls = []
        visibility_calls = []
        selected = {"bid_ref": BidRef("db.mdb", "bid-1")}
        ui_state = SimpleNamespace(get_selected_bid_ref=lambda: selected["bid_ref"])
        project_data = SimpleNamespace(
            are_bid_layers_unread=lambda: False,
            get_bid_layer_snapshot=list,
            get_layer_uids_in_use=set,
            set_bid_layer_visibility=lambda layers: visibility_calls.append(
                list(layers)
            ),
        )
        read_service = SimpleNamespace(
            read_bid_layers=lambda _path, _bid_uid: [],
            get_layer_uids_in_use=lambda _path, _bid_uid: set(),
        )
        coordinator = SidebarCoordinator(read_service, ui_state, project_data)
        coordinator.bid_layers_sidebar = SimpleNamespace(
            clear=lambda: calls.append(("clear",)),
            load_layers=lambda layers, used_uids: calls.append(
                ("load", list(layers), set(used_uids))
            ),
        )
        coordinator.load_bid_layers_sidebar()
        coordinator.load_bid_layers_sidebar_from_memory()
        self.assertEqual(calls, [("load", [], set()), ("load", [], set())])
        self.assertEqual(visibility_calls, [[]])
        calls.clear()
        selected["bid_ref"] = None
        coordinator.load_bid_layers_sidebar()
        coordinator.load_bid_layers_sidebar_from_memory()
        self.assertEqual(calls, [("clear",), ("clear",)])
        self.assertEqual(visibility_calls, [[]])

    def test_layers_that_cannot_be_read_are_shown_as_unread_and_keep_the_visibility(
        self,
    ):
        calls = []
        coordinator = SidebarCoordinator(
            SimpleNamespace(
                read_bid_layers=lambda _path, _bid_uid: None,
                get_layer_uids_in_use=lambda _path, _bid_uid: self.fail(
                    "The layer usage must not be read"
                ),
            ),
            SimpleNamespace(get_selected_bid_ref=lambda: BidRef("db.mdb", "bid-1")),
            SimpleNamespace(
                set_bid_layer_visibility=lambda _layers: self.fail(
                    "The known layer visibility must be kept"
                )
            ),
        )
        coordinator.bid_layers_sidebar = SimpleNamespace(
            show_unread=lambda: calls.append("unread"),
            load_layers=lambda *_args, **_kwargs: calls.append("load"),
        )
        coordinator.load_bid_layers_sidebar()
        self.assertEqual(calls, ["unread"])

    def test_layers_the_bid_was_opened_without_are_shown_as_unread_from_memory(self):
        calls = []
        coordinator = SidebarCoordinator(
            SimpleNamespace(),
            SimpleNamespace(get_selected_bid_ref=lambda: BidRef("db", "bid-1")),
            SimpleNamespace(are_bid_layers_unread=lambda: True),
        )
        coordinator.bid_layers_sidebar = SimpleNamespace(
            show_unread=lambda: calls.append("unread")
        )
        coordinator.load_bid_layers_sidebar_from_memory()
        self.assertEqual(calls, ["unread"])

    def test_the_conditions_load_when_the_condition_types_cannot_be_read(self):
        coordinator, sidebar, _ui_state = self._make_sidebar_coordinator(
            self._make_conditions(1)
        )
        coordinator._project_read_service.read_cdn_types = lambda _file_path: None
        coordinator.load_conditions_sidebar()
        self.assertEqual(sidebar.collect_ordered_condition_uids(), ["c1"])

    def test_the_conditions_panel_offers_the_layers_and_types_that_were_read(self):
        layers = [BidLayer("l1", "bid-1", "Walls", True, 1)]
        types = {"t2": CdnType("t2", "Slab"), "t1": CdnType("t1", "Base")}
        for read_layers, stored in ((layers, [layers]), (None, [])):
            with self.subTest(read=read_layers is not None):
                coordinator, sidebar, _ui_state = self._make_sidebar_coordinator({})
                visibility = []
                coordinator._project_data.set_bid_layer_visibility = visibility.append
                read_service = coordinator._project_read_service
                read_service.read_bid_layers = lambda *_args, found=read_layers: found
                read_service.read_cdn_types = lambda _file_path: types
                coordinator.load_conditions_sidebar()
                self.assertEqual(visibility, stored)
                self.assertEqual(sidebar._available_layers, read_layers or [])
                self.assertEqual(
                    [found.name for found in sidebar._available_condition_types],
                    ["Base", "Slab"],
                )

    def test_a_coordinator_without_panels_has_nothing_to_load_or_clear(self):
        coordinator = SidebarCoordinator(
            SimpleNamespace(),
            SimpleNamespace(
                get_selected_bid_ref=lambda: self.fail("The bid must not be asked")
            ),
            SimpleNamespace(),
        )
        coordinator.load_bid_layers_sidebar_from_memory()
        coordinator.clear_sidebars()

    def test_every_panel_is_cleared(self):
        coordinator = SidebarCoordinator(None, None, None)
        cleared = []
        names = (
            "takeoff_sidebar",
            "conditions_sidebar",
            "condition_summary_tab",
            "bid_layers_sidebar",
        )
        for name in names:
            panel = SimpleNamespace(clear=lambda name=name: cleared.append(name))
            setattr(coordinator, name, panel)
        coordinator.clear_sidebars()
        self.assertCountEqual(cleared, names)
        self.assertEqual(cleared[0], "bid_layers_sidebar")

    def test_nothing_is_read_without_a_layers_panel(self):
        coordinator = SidebarCoordinator(
            SimpleNamespace(
                read_bid_layers=lambda _path, _bid_uid: self.fail(
                    "The layers must not be read"
                )
            ),
            SimpleNamespace(get_selected_bid_ref=lambda: BidRef("db.mdb", "bid-1")),
            SimpleNamespace(),
        )
        coordinator.load_bid_layers_sidebar()
        self.assertIsNone(coordinator.bid_layers_sidebar)

    def test_the_conditions_panel_follows_whether_the_folders_were_read(self):
        coordinator, sidebar, _ui_state = self._make_sidebar_coordinator({})
        project_data = coordinator._project_data
        project_data.get_cdn_types = dict
        project_data.get_bid_layer_snapshot = list
        coordinator.update_conditions_quantities = lambda: None
        for load in (
            coordinator.load_conditions_sidebar,
            coordinator.refresh_conditions_from_memory,
        ):
            for unread in (True, False):
                with self.subTest(load=load.__name__, unread=unread):
                    project_data.are_condition_folders_unread = lambda state=unread: (
                        state
                    )
                    load()
                    self.assertIs(sidebar.is_unread, unread)

    def test_the_layer_list_still_loads_when_its_usage_cannot_be_read(self):
        calls = []
        layer = SimpleNamespace(uid="9", name="Walls")

        def unreadable(_path, _bid_uid):
            raise _usage_read_failed()

        coordinator = SidebarCoordinator(
            SimpleNamespace(
                read_bid_layers=lambda _path, _bid_uid: [layer],
                get_layer_uids_in_use=unreadable,
            ),
            SimpleNamespace(get_selected_bid_ref=lambda: BidRef("db.mdb", "bid-1")),
            SimpleNamespace(set_bid_layer_visibility=lambda _layers: None),
        )
        coordinator.bid_layers_sidebar = SimpleNamespace(
            load_layers=lambda layers, used_uids: calls.append(
                (list(layers), set(used_uids))
            ),
        )
        with self.assertLogs(
            "ost_visualizer.presentation.coordinators.sidebar_coordinator",
            level="WARNING",
        ):
            coordinator.load_bid_layers_sidebar()
        self.assertEqual(calls, [([layer], set())])

    def test_memory_page_refresh_rebuilds_picker_from_authoritative_pages(self):
        bid_ref = BidRef("db.mdb", "bid-1")
        stale_page = Page(uid="old-page", name="Old page", sequence=1)
        current_page = Page(uid="new-page", name="New page", sequence=2)
        cached_bid = Bid(
            uid=bid_ref.bid_uid,
            name="Bid",
            page_count=1,
            pages_without_folder=[stale_page],
        )
        page_combo = PageComboBox()
        self.addCleanup(delete, page_combo)
        coordinator = SidebarCoordinator(
            SimpleNamespace(),
            SimpleNamespace(get_selected_bid_ref=lambda: bid_ref),
            SimpleNamespace(get_all_pages=lambda: [current_page]),
        )
        coordinator.takeoff_sidebar = page_combo
        coordinator.load_takeoff_sidebar_from_memory(
            bid_ref,
            {bid_ref: cached_bid},
        )
        self.assertEqual(set(page_combo._page_items), {current_page.uid})
        self.assertEqual(cached_bid.pages_without_folder, [current_page])

    def test_memory_page_refresh_clears_picker_when_bid_is_not_cached(self):
        bid_ref = BidRef("db.mdb", "bid-1")
        stale_page = Page(uid="old-page", name="Old page", sequence=1)
        cached_bid = Bid(
            uid=bid_ref.bid_uid,
            name="Bid",
            page_count=1,
            pages_without_folder=[stale_page],
        )
        page_combo = PageComboBox()
        self.addCleanup(delete, page_combo)
        page_combo.load_bid(cached_bid, pages_with_takeoffs=set())
        self.assertEqual(set(page_combo._page_items), {stale_page.uid})
        coordinator = SidebarCoordinator(
            SimpleNamespace(),
            SimpleNamespace(get_selected_bid_ref=lambda: bid_ref),
            SimpleNamespace(get_all_pages=lambda: [stale_page]),
        )
        coordinator.takeoff_sidebar = page_combo
        coordinator.load_takeoff_sidebar_from_memory(bid_ref, {})
        self.assertEqual(page_combo._page_items, {})

    def test_sidebar_coordinator_load_applies_internal_highlight_by_uid(self):
        conditions = {
            "c1": Condition(uid="c1", name="Duplicate Name", ref_no=1),
            "c2": Condition(uid="c2", name="Duplicate Name", ref_no=2),
        }
        coordinator, sidebar, ui_state = self._make_sidebar_coordinator(
            conditions, highlighted={"c2"}
        )
        coordinator.load_conditions_sidebar()
        self.assertEqual(ui_state.highlighted_condition_uids, {"c2"})
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
        self.assertFalse(sidebar._condition_items["c1"].isSelected())
        self.assertTrue(sidebar._condition_items["c2"].isSelected())

    def test_sidebar_coordinator_load_clears_stale_visual_highlight(self):
        conditions = self._make_conditions(2)
        coordinator, sidebar, ui_state = self._make_sidebar_coordinator(
            conditions, highlighted={"c1"}
        )
        coordinator.load_conditions_sidebar()
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        ui_state.set_highlighted_conditions(set())
        coordinator.load_conditions_sidebar()
        self.assertEqual(ui_state.highlighted_condition_uids, set())
        self.assertEqual(sidebar.get_selected_condition_uids(), [])

    def test_sidebar_coordinator_load_drops_missing_internal_highlight(self):
        coordinator, sidebar, ui_state = self._make_sidebar_coordinator(
            self._make_conditions(1), highlighted={"missing"}
        )
        coordinator.load_conditions_sidebar()
        self.assertEqual(ui_state.highlighted_condition_uids, set())
        self.assertEqual(sidebar.get_selected_condition_uids(), [])

    def test_sidebar_coordinator_load_sync_does_not_emit_condition_selected(self):
        coordinator, sidebar, _ui_state = self._make_sidebar_coordinator(
            self._make_conditions(1), highlighted={"c1"}
        )
        emitted = []
        sidebar.condition_selected.connect(emitted.append)
        coordinator.load_conditions_sidebar()
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        self.assertEqual(emitted, [])

    def test_sidebar_coordinator_load_sync_does_not_expand_collapsed_folder(self):
        conditions = {
            "c1": Condition(uid="c1", name="Condition 1", ref_no=1, folder_uid="f1"),
        }
        folders = {"f1": BidConditionFolder(uid="f1", name="Folder")}
        coordinator, sidebar, _ui_state = self._make_sidebar_coordinator(
            conditions, highlighted={"c1"}, folders=folders
        )
        coordinator.load_conditions_sidebar()
        sidebar._folder_items["f1"].setExpanded(False)
        coordinator.load_conditions_sidebar()
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])

    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls._quit_on_last_window_closed = cls.app.quitOnLastWindowClosed()
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.setQuitOnLastWindowClosed(cls._quit_on_last_window_closed)

    def tearDown(self):
        self.app.processEvents()


class SidebarOfTheSelectedBidTests(unittest.TestCase):
    REF = BidRef("db.mdb", "7")

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        self.bids = {self.REF: Bid(uid="7", name="Tower", measure_base=1)}
        self.conditions = {
            "c1": Condition(
                uid="c1",
                name="Wall",
                ref_no=1,
                height=24.0,
                folder_uid="f1",
                color_fill=255,
                pattern=SOLID,
            )
        }
        takeoff = Takeoff("t1", "c1", "p1", area_uid="a1")
        pages = [
            Page(uid="p1", name="S-1", sequence=1, takeoffs=[takeoff]),
            Page(uid="p2", name="S-2", sequence=2),
        ]
        areas = [BidArea("a1", "7", "", "Level 1", 1)]
        types = {"t1": CdnType("t1", "Slab")}
        self.selected = self.REF
        self.ui_state = SimpleNamespace(
            get_selected_bid_ref=lambda: self.selected,
            highlighted_condition_uids=set(),
            state=SimpleNamespace(grayscale_enabled=False),
            active_page_uid="p1",
        )
        self.ui_state.set_highlighted_conditions = lambda uids: setattr(
            self.ui_state, "highlighted_condition_uids", set(uids)
        )
        data = SimpleNamespace(
            get_bid=self.bids.get,
            get_bid_conditions=lambda: self.conditions,
            get_bid_condition_folders=lambda: {
                "f1": BidConditionFolder(uid="f1", name="Walls")
            },
            are_condition_folders_unread=lambda: False,
            are_bid_areas_unread=lambda: False,
            set_bid_layer_visibility=lambda _layers: None,
            get_bid_layer_snapshot=lambda: [BidLayer("l1", "7", "Up", True, 1)],
            get_cdn_types=lambda: types,
            get_all_takeoffs=lambda: [takeoff],
            get_all_pages=lambda: pages,
            get_bid_area_snapshot=lambda: areas,
            compute_quantities_for_pages=lambda _pages: {"c1": (5.0, 0.0, 0.0)},
        )
        reads = SimpleNamespace(
            read_bid_layers=lambda _path, _bid_uid: [],
            read_cdn_types=lambda _path: types,
            get_bid_areas=lambda _path, _bid_uid: areas,
            get_pages_with_takeoffs=lambda path, bid_uid: (
                {"p1"} if BidRef(path, bid_uid) == self.REF else set()
            ),
        )
        self.coordinator = SidebarCoordinator(reads, self.ui_state, data)
        self.panel = ConditionsSidebar(None)
        self.addCleanup(delete, self.panel)
        self.coordinator.conditions_sidebar = self.panel
        self.summaries = []
        self.coordinator.condition_summary_tab = SimpleNamespace(
            grouping=ConditionSummaryGrouping(),
            clear=lambda: self.summaries.append(None),
            load_summary=lambda *loaded: self.summaries.append(loaded),
        )

    def test_the_page_picker_marks_the_pages_with_takeoffs_of_a_known_bid(self):
        page_combo = PageComboBox()
        self.addCleanup(delete, page_combo)
        for load in (
            self.coordinator.load_takeoff_sidebar,
            self.coordinator.load_takeoff_sidebar_from_memory,
        ):
            with self.subTest(load.__name__):
                self.coordinator.takeoff_sidebar = None
                load(self.REF, {})
                self.coordinator.takeoff_sidebar = page_combo
                bid = Bid(
                    uid="7",
                    name="Tower",
                    pages_without_folder=[
                        Page(uid="p1", name="S-1", sequence=1),
                        Page(uid="p2", name="S-2", sequence=2),
                    ],
                )
                load(self.REF, {self.REF: bid})
                self.assertEqual(page_combo.get_page_order(), ["p1", "p2"])
                self.assertEqual(page_combo._pages_with_takeoffs, {"p1"})
                load(self.REF, {})
                self.assertEqual(page_combo.get_page_order(), [])

    def test_the_conditions_show_the_project_name_and_grayscale_of_the_bid(self):
        for load in (
            self.coordinator.load_conditions_sidebar,
            self.coordinator.refresh_conditions_from_memory,
        ):
            for bid, name in (
                (Bid(uid="7", name="Tower"), "Tower"),
                (Bid(uid="7", name=None), ""),
                (None, ""),
            ):
                for grayscale in (False, True):
                    with self.subTest(load.__name__, bid=bid, grayscale=grayscale):
                        self.bids[self.REF] = bid
                        self.ui_state.state.grayscale_enabled = grayscale
                        load()
                        root = self.panel.tree.topLevelItem(0)
                        self.assertEqual(root.text(0), f"Conditions - {name}")
                        icons = (
                            self.panel._condition_items["c1"].icon(0),
                            make_condition_color_icon(255, SOLID, grayscale),
                        )
                        shown, expected = (
                            icon.pixmap(12, 12).toImage() for icon in icons
                        )
                        self.assertEqual(shown, expected)

    def test_the_conditions_panel_and_the_summary_are_empty_without_a_bid(self):
        for load in (
            self.coordinator.load_conditions_sidebar,
            self.coordinator.refresh_conditions_from_memory,
        ):
            with self.subTest(load.__name__):
                self.selected = self.REF
                load()
                self.assertEqual(self.panel.collect_ordered_condition_uids(), ["c1"])
                self.selected = None
                load()
                self.assertEqual(self.panel.tree.topLevelItemCount(), 0)
        self.summaries.clear()
        self.coordinator.load_condition_summary()
        self.coordinator.load_condition_summary_from_memory()
        self.assertEqual(self.summaries, [None, None])

    def test_a_refresh_from_memory_offers_the_lists_and_forgets_deleted_highlights(
        self,
    ):
        self.ui_state.highlighted_condition_uids = {"c1", "deleted"}
        self.coordinator.refresh_conditions_from_memory()
        self.assertEqual(
            [found.name for found in self.panel._available_condition_types], ["Slab"]
        )
        self.assertEqual([found.uid for found in self.panel._available_layers], ["l1"])
        self.assertEqual(self.ui_state.highlighted_condition_uids, {"c1"})
        self.assertEqual(self.panel.get_selected_condition_uids(), ["c1"])

    def test_a_refresh_keeps_the_selected_folder(self):
        self.coordinator.load_conditions_sidebar()
        self.panel._folder_items["f1"].setSelected(True)
        self.coordinator.refresh_conditions_from_memory()
        self.assertTrue(self.panel._folder_items["f1"].isSelected())

    def assert_summary(self, summary, title, folder, level, height, grouping):
        root, shown_grouping, grayscale = summary
        self.assertEqual((root.label, shown_grouping), (title, grouping))
        (folder_node,) = root.children
        self.assertEqual(folder_node.label, folder)
        (node,) = folder_node.children
        if grouping.by_page:
            self.assertEqual(node.label, "S-1")
            (node,) = node.children
        self.assertEqual(
            (node.values.name, node.values.area, node.values.height),
            ("Wall", level, height),
        )
        self.assertIs(grayscale, self.ui_state.state.grayscale_enabled)

    def test_the_summary_shows_the_folders_areas_units_and_name_of_the_bid(self):
        by_page = ConditionSummaryGrouping(by_page=True)
        tab = self.coordinator.condition_summary_tab
        for load in (
            self.coordinator.load_condition_summary,
            self.coordinator.load_condition_summary_from_memory,
        ):
            for bid, title, height in (
                (Bid("7", "Tower", measure_base=1), "Conditions - Tower", "609.6"),
                (Bid("7", "Tower", measure_base=0), "Conditions - Tower", "2' 0\""),
                (Bid("7", None), "Conditions", "2' 0\""),
                (None, "Conditions", "2' 0\""),
            ):
                for grouping in (ConditionSummaryGrouping(), by_page):
                    with self.subTest(load.__name__, bid=bid, grouping=grouping):
                        self.bids[self.REF] = bid
                        tab.grouping = grouping
                        self.ui_state.state.grayscale_enabled = grouping.by_page
                        self.summaries.clear()
                        load()
                        (summary,) = self.summaries
                        self.assert_summary(
                            summary, title, "Walls", "Level 1", height, grouping
                        )
        tab.grouping = ConditionSummaryGrouping()
        self.coordinator.load_condition_summary(by_page)
        self.assertEqual(self.summaries[-1][1], by_page)
        self.assertEqual(self.summaries[-1][0].children[0].children[0].label, "S-1")

    def test_a_summary_without_readable_areas_shows_no_area(self):
        self.coordinator._project_read_service.get_bid_areas = lambda *_args: None
        self.coordinator.load_condition_summary()
        ((root, _grouping, _grayscale),) = self.summaries
        self.assertEqual(root.children[0].children[0].values.area, "(unassigned)")

    def test_every_refresh_updates_the_conditions_quantities_and_summary(self):
        for refresh in (
            self.coordinator.refresh_conditions_ui,
            self.coordinator.refresh_conditions_from_memory,
        ):
            with self.subTest(refresh.__name__):
                self.panel.clear()
                self.summaries.clear()
                refresh()
                self.assertTrue(
                    self.panel._condition_items["c1"].text(2).startswith("5")
                )
                self.assertEqual(len(self.summaries), 1)
                self.assertEqual(self.summaries[0][0].label, "Conditions - Tower")

    def test_a_changed_grouping_reloads_the_summary(self):
        self.coordinator.set_condition_summary_grouping(ConditionSummaryGrouping())
        self.assertEqual(len(self.summaries), 1)

    def test_missing_panels_load_nothing(self):
        self.coordinator.conditions_sidebar = None
        self.coordinator.condition_summary_tab = None
        self.coordinator.refresh_conditions_ui()
        self.coordinator.refresh_conditions_from_memory()
        self.coordinator.load_condition_summary_from_memory()
        self.assertEqual(self.summaries, [])


class SidebarQuantityProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_sidebar_quantities_include_hidden_layer_conditions(self):
        quantity_payloads = []
        compute_calls = []
        visible = Condition(uid="c1", name="Visible", layer_uid="l1")
        hidden = Condition(uid="c2", name="Hidden", layer_uid="l2")
        hidden.layer_visible = False

        def compute_quantities(page_uids):
            compute_calls.append(list(page_uids))
            return {
                "c1": (1.0, 0.0, 0.0),
                "c2": (2.0, 0.0, 0.0),
            }

        project_data = SimpleNamespace(
            get_selected_page_uids=lambda: ["p1"],
            get_bid_conditions=lambda: {"c1": visible, "c2": hidden},
            compute_quantities_for_pages=compute_quantities,
        )
        sidebar = SidebarCoordinator(
            project_read_service=SimpleNamespace(),
            ui_state_manager=SimpleNamespace(active_page_uid="p1"),
            project_data=project_data,
        )

        def update_quantities(quantities):
            return quantity_payloads.append(quantities)

        sidebar.conditions_sidebar = SimpleNamespace(
            update_quantities=update_quantities
        )
        sidebar.update_conditions_quantities()
        self.assertEqual(compute_calls, [["p1"]])
        self.assertEqual(
            quantity_payloads,
            [{"c1": (1.0, 0.0, 0.0), "c2": (2.0, 0.0, 0.0)}],
        )

    def test_sidebar_quantities_use_selected_pages_in_3d_view(self):
        compute_calls = []
        sidebar_calls = []
        project_data = SimpleNamespace(
            get_selected_page_uids=lambda: ["p3", "p4"],
            compute_quantities_for_pages=lambda page_uids: (
                compute_calls.append(list(page_uids)) or {"c1": (4.0, 0.0, 0.0)}
            ),
        )
        coordinator = SidebarCoordinator(
            project_read_service=SimpleNamespace(),
            ui_state_manager=SimpleNamespace(active_page_uid="p1"),
            project_data=project_data,
        )
        coordinator.set_view_stack(SimpleNamespace(currentIndex=lambda: 0))
        coordinator.conditions_sidebar = SimpleNamespace(
            update_quantities=lambda quantities, partial=False: sidebar_calls.append(
                (dict(quantities), partial)
            )
        )
        coordinator.update_conditions_quantities()
        self.assertEqual(compute_calls, [["p3", "p4"]])
        self.assertEqual(sidebar_calls, [({"c1": (4.0, 0.0, 0.0)}, False)])

    def test_sidebar_quantities_use_the_active_page_in_2d_view(self):
        shown = []
        coordinator = SidebarCoordinator(
            project_read_service=SimpleNamespace(),
            ui_state_manager=SimpleNamespace(active_page_uid="p1"),
            project_data=SimpleNamespace(
                get_selected_page_uids=lambda: ["p3", "p4"],
                compute_quantities_for_pages=lambda page_uids: dict.fromkeys(
                    page_uids, (1.0, 0.0, 0.0)
                ),
            ),
        )
        coordinator.set_view_stack(SimpleNamespace(currentIndex=lambda: 1))
        coordinator.conditions_sidebar = SimpleNamespace(update_quantities=shown.append)
        coordinator.update_conditions_quantities()
        self.assertEqual(shown, [{"p1": (1.0, 0.0, 0.0)}])

    def test_sidebar_quantities_clear_without_active_page(self):
        sidebar_calls = []

        def compute_quantities(*_args, **_kwargs):
            raise _quantities_must_not_be_computed_without()

        coordinator = SidebarCoordinator(
            project_read_service=SimpleNamespace(),
            ui_state_manager=SimpleNamespace(active_page_uid=None),
            project_data=SimpleNamespace(
                compute_quantities_for_pages=compute_quantities
            ),
        )
        coordinator.conditions_sidebar = SimpleNamespace(
            update_quantities=lambda quantities, partial=False: sidebar_calls.append(
                (dict(quantities), partial)
            )
        )
        coordinator.update_conditions_quantities()
        coordinator.update_conditions_quantities(condition_uids=["c1"])
        self.assertEqual(sidebar_calls, [({}, False), ({}, True)])

    def test_sidebar_quantity_update_accepts_partial_condition_uids(self):
        quantity_calls = []
        sidebar_calls = []

        def compute_quantities(page_uids, only_condition_uids=None):
            quantity_calls.append((list(page_uids), set(only_condition_uids or [])))
            return dict.fromkeys(only_condition_uids or [], (3.0, 0.0, 0.0))

        project_data = SimpleNamespace(
            get_selected_page_uids=lambda: ["p1"],
            compute_quantities_for_pages=compute_quantities,
        )
        sidebar = SidebarCoordinator(
            project_read_service=SimpleNamespace(),
            ui_state_manager=SimpleNamespace(active_page_uid="p1"),
            project_data=project_data,
        )
        sidebar.conditions_sidebar = SimpleNamespace(
            update_quantities=lambda quantities, partial=False: sidebar_calls.append(
                (dict(quantities), partial)
            )
        )
        sidebar.update_conditions_quantities(condition_uids=["c2"])
        self.assertEqual(quantity_calls, [(["p1"], {"c2"})])
        self.assertEqual(sidebar_calls, [({"c2": (3.0, 0.0, 0.0)}, True)])

    def test_sidebar_quantity_update_ignores_empty_partial_condition_uids(self):
        sidebar_calls = []

        def compute_quantities(*_args, **_kwargs):
            raise _empty_partial_update_must_not_compute()

        coordinator = SidebarCoordinator(
            project_read_service=SimpleNamespace(),
            ui_state_manager=SimpleNamespace(active_page_uid="p1"),
            project_data=SimpleNamespace(
                get_selected_page_uids=lambda: ["p1"],
                compute_quantities_for_pages=compute_quantities,
            ),
        )
        coordinator.conditions_sidebar = SimpleNamespace(
            update_quantities=lambda quantities, partial=False: sidebar_calls.append(
                (dict(quantities), partial)
            )
        )
        coordinator.update_conditions_quantities(condition_uids=[])
        coordinator.update_conditions_quantities(condition_uids=["", None])
        self.assertEqual(sidebar_calls, [])
