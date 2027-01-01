import logging
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteService,
)
from ost_visualizer.application.use_cases.project.load_bid_use_case import (
    LoadBidUseCase,
)
from ost_visualizer.domain.aggregates.ost_aggregate import OstAggregate
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyBidInfo,
    HierarchyData,
    HierarchyFileEntry,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.services.project_data_service import ProjectDataService
from ost_visualizer.infrastructure.persistence.repositories.file_project_repository import (
    MdbFileParser,
)
from ost_visualizer.presentation.components.conditions_sidebar import ConditionsSidebar
from ost_visualizer.presentation.components.layers_sidebar import BidLayersSidebar
from ost_visualizer.presentation.controllers import menu_controller
from ost_visualizer.presentation.controllers.menu_controller import MenuController
from ost_visualizer.presentation.coordinators.sidebar_coordinator import (
    SidebarCoordinator,
)
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from tests.helpers.workspace_state import make_workspace_state_model
from tests.integration.master_data.test_unreadable_lists import (
    EMPLOYEES_UNREAD,
    EMPTY_THE_TABLE,
    FILE,
    LAYERS_UNREAD,
    STATUSES_UNREAD,
    UnreadableListTestCase,
    _driver_error,
)
from tests.presentation.dialogs.master_data_support import FakeIconProvider

SETTINGS_UNREAD = "The settings of the database could not be read."
NEW_PROJECT_UNREAD = {
    "": f"{SETTINGS_UNREAD}\n{STATUSES_UNREAD}\n{EMPLOYEES_UNREAD}",
    "Settings": SETTINGS_UNREAD,
    "JobStatuses": STATUSES_UNREAD,
    "Employees": EMPLOYEES_UNREAD,
    "PayClasses": EMPLOYEES_UNREAD,
}


class UnreadableDataOfANewProjectTests(UnreadableListTestCase):
    def setUp(self):
        super().setUp()
        self.database.execute(
            "CREATE TABLE Settings (PageWidth REAL, MeasureBase INTEGER, NextBidNo"
            " INTEGER)"
        )
        self.database.execute("INSERT INTO Settings VALUES (11.0, 1, 40)")
        self.writes = Mock(name="writes")
        self.writes.uses_sql_collaboration_mutations.return_value = False
        controller = MenuController.__new__(MenuController)
        controller.window = None
        controller.icon_provider = FakeIconProvider()
        controller.ui_access_manager = SimpleNamespace(
            can_create_bid=lambda _file_path, _project_uid: True,
            has_license=lambda: True,
            is_allowed=lambda _feature: True,
        )
        controller._resolve_project_tree_target_identity = lambda *_args: ("", None)
        controller._project_read_service = self.reads
        controller._project_write_service = self.writes
        controller._infrastructure_provider = Mock(name="infrastructure")
        controller._workspace_state_model = make_workspace_state_model()
        controller._event_bus = self.bus
        self.controller = controller

    def new_project(self):
        def show(sheet, _bus):
            data = sheet.data
            self.shown.append(
                (
                    data.page_width,
                    data.measure_base,
                    data.bid_no,
                    len(data.job_statuses),
                    len(data.employees),
                    len(data.pay_classes),
                )
            )

        with (
            self.warnings() as warnings,
            patch.object(menu_controller, "exec_with_ost_blocking", show),
        ):
            self.controller.new_project_at(FILE, None)
        return warnings

    def test_the_window_does_not_open_when_its_data_cannot_be_read(self):
        for table, message in NEW_PROJECT_UNREAD.items():
            with self.fresh(table=table or "file in use"), self.failing(table):
                self.assertEqual(self.new_project(), [("New Project", message)])
                self.assertEqual(self.shown, [])
                self.assertEqual(self.messages, [])
        self.writes.create_bid_result.assert_not_called()

    def test_the_window_opens_with_the_stored_data(self):
        self.assertEqual(self.new_project(), [])
        self.assertEqual(self.shown, [(11.0, 1, "40", 1, 1, 1)])

    def test_the_window_opens_with_the_defaults_when_nothing_is_stored(self):
        for table in ("Settings", "JobStatuses", "Employees", "PayClasses"):
            self.database.execute(EMPTY_THE_TABLE.format(table=table))
        self.assertEqual(self.new_project(), [])
        self.database.execute("DROP TABLE Settings")
        self.assertEqual(self.new_project(), [])
        self.assertEqual(self.shown, [(42.0, 0, "1", 0, 0, 0)] * 2)


FOLDERS_UNREAD = "The condition folders could not be read."
HIDDEN_LAYERS_UNREAD = (
    "The layers could not be read. Hidden layers may be shown on the plan."
)


class PanelsOfABidTestCase(UnreadableListTestCase):
    """The Layers and Conditions panels of the Takeoff tab over an Access file."""

    def setUp(self):
        super().setUp()
        for statement in (
            (
                "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT,"
                " CdnTypeUID INTEGER, BidLayerUID INTEGER, BidConditionFolderUID INTEGER,"
                " Type INTEGER)"
            ),
            "CREATE TABLE BidPages (UID INTEGER, BidUID INTEGER)",
            (
                "CREATE TABLE BidTakeoffs (UID INTEGER, BidUID INTEGER, BidPageUID"
                " INTEGER, BidConditionUID INTEGER, Position TEXT)"
            ),
            "INSERT INTO BidConditions VALUES (5, 7, 'Wall', 1, 3, 6, 0)",
            "CREATE TABLE BidConditionFolders (UID INTEGER, BidUID INTEGER, Name TEXT)",
            "INSERT INTO BidConditionFolders VALUES (6, 7, 'Stored')",
            "INSERT INTO Bids VALUES (8, 1)",
        ):
            self.database.execute(statement)
        self.selected = BidRef(FILE, "7")
        self.build_data()
        self.build_panels()
        self.build_coordinator()

    def build_data(self):
        hierarchy = HierarchyData(
            loaded_files=[
                HierarchyFileEntry(
                    FILE,
                    orphan_bids=[HierarchyBidInfo("7"), HierarchyBidInfo("8")],
                )
            ]
        )
        parser = MdbFileParser(
            logging.getLogger("test.unreadable_lists"), parser=self.file
        )
        manager = SimpleNamespace(
            current_file_path=FILE,
            apply_bid_load=lambda _path: None,
            prepare_bid_load=lambda bid_uid, path: parser.load_bid_data(path, bid_uid),
            project_repository=SimpleNamespace(get_cdn_types=lambda _path: {}),
        )
        model = OstAggregate(manager)
        model.set_hierarchy(hierarchy)
        self.data = ProjectDataService(model)
        self.loader = LoadBidUseCase(
            model,
            self.data,
            manager,
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda _path: False),
        )

    def build_panels(self):
        self.host = QtWidgets.QWidget()
        self.addCleanup(delete, self.host)
        self.host.notify_takeoff_workspace_activated = lambda: None
        self.layers = BidLayersSidebar(self.host)
        self.conditions = ConditionsSidebar(self.host)
        layout = QtWidgets.QVBoxLayout(self.host)
        layout.addWidget(self.layers)
        layout.addWidget(self.conditions)
        self.host.show()

    def build_coordinator(self):
        writes = object.__new__(ProjectWriteService)
        writes._project_data = self.data
        writes._event_bus = self.bus
        writes._condition_family_reader = self.reads.get_condition_family
        writes.logger = logging.getLogger("test.unreadable_lists")
        writes.uses_sql_collaboration_mutations = lambda _path: False
        ui_state = SimpleNamespace(
            get_selected_bid_ref=lambda: self.selected,
            state=SimpleNamespace(grayscale_enabled=False),
            highlighted_condition_uids=(),
            set_highlighted_conditions=lambda _uids: None,
            selected_page_uids=[],
            active_page_uid=None,
        )
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator.main_window = self.host
        coordinator.event_bus = self.bus
        coordinator.ui_state_manager = ui_state
        coordinator.ui_access_manager = SimpleNamespace(
            is_allowed=lambda _feature: True
        )
        coordinator.project_data = self.data
        coordinator.takeoff_sidebar = Mock(name="takeoff_sidebar")
        coordinator._project_read_service = self.reads
        coordinator._project_write_service = writes
        coordinator._sidebar = SidebarCoordinator(self.reads, ui_state, self.data)
        coordinator._toolbar = Mock(name="toolbar")
        coordinator._condition_handler = Mock(name="condition_handler")
        coordinator._settings_bar = None
        coordinator._bid_data_cache = {}
        coordinator._is_cleaning_up = False
        coordinator._takeoff_workspace_bid_ref = None
        coordinator._unread_panels_told = (None, frozenset())
        coordinator._pending_takeoff_selected_area_uid = ""
        coordinator._pending_takeoff_place_condition_uid = None
        coordinator._pending_takeoff_page_uids = None
        coordinator._resolve_takeoff_page_choice = lambda: SimpleNamespace(
            page_uids=[], active_uid=None, is_fallback=False
        )
        for name in (
            "handle_active_page_changed",
            "_load_condition_summary",
            "_restore_sidebar_highlight",
            "_clear_staged_takeoff_restore",
            "_sync_embedded_renderer_exposure",
            "_update_native_page_textures",
            "_update_plan_view_for_active",
            "_request_or_defer_mesh_refresh",
        ):
            setattr(coordinator, name, Mock(name=name))
        coordinator._validate_condition_uids = set
        coordinator.set_bid_layers_sidebar(self.layers)
        coordinator.set_conditions_sidebar(self.conditions)
        self.layers.set_interactive(True)
        self.conditions.set_create_enabled(True)
        self.conditions.set_create_folder_enabled(True)
        self.bus.subscribe(
            AppEvents.CONDITIONS_CHANGED,
            lambda **_event: coordinator._sidebar.refresh_conditions_from_memory(),
        )
        self.coordinator = coordinator

    def open_bid(self, bid_uid="7"):
        self.selected = BidRef(FILE, bid_uid)
        with self.warnings() as warnings:
            self.assertTrue(self.loader.execute(self.selected))
            self.coordinator._activate_takeoff_workspace()
        return warnings

    def reopen(self, panel):
        with self.warnings() as warnings:
            panel.hide()
            panel.show()
        return warnings

    def layer_names(self):
        table = self.layers.table
        return [
            table.topLevelItem(row).text(1) for row in range(table.topLevelItemCount())
        ]

    @staticmethod
    def notice(panel):
        return [
            label.text()
            for label in panel.findChildren(QtWidgets.QLabel)
            if label.isVisible()
        ]

    def assert_layers_shown(self):
        self.assertEqual(self.notice(self.layers), [])
        self.assertTrue(self.layers.table.isVisible())
        self.assertTrue(self.layers._add_btn.isVisible())
        self.assertTrue(self.layers._add_btn.isEnabled())
        self.assertEqual(self.layer_names(), ["Stored"])
        self.assertFalse(self.data.get_bid_layer_snapshot()[0].show)

    def assert_blocked(self, panel, message):
        (notice,) = self.notice(panel)
        self.assertEqual(
            notice,
            f"{message}\nClose this panel and open it again to try again.",
        )
        for widget in panel.findChildren(QtWidgets.QAbstractItemView):
            self.assertFalse(widget.isVisible())
        for button in panel.findChildren(QtWidgets.QPushButton):
            self.assertFalse(button.isVisible())

    def layers_unreadable_after_the_bid(self):
        return patch.object(self.reads._reader, "get_bid_layers_for_sidebar", _unread)

    def folders(self):
        return [
            item.text(1) or item.text(0)
            for item in self.conditions._folder_items.values()
        ]


class UnreadablePanelsOfABidTests(PanelsOfABidTestCase):
    def test_the_panels_open_with_the_stored_lists(self):
        self.assertEqual(self.open_bid(), [])
        self.assert_layers_shown()
        self.assertEqual(self.notice(self.conditions), [])
        self.assertTrue(self.conditions.tree.isVisible())
        self.assertTrue(self.conditions._new_folder_btn.isEnabled())
        self.assertEqual(self.folders(), ["Stored"])

    def test_the_panels_open_when_their_lists_are_really_empty(self):
        for table in ("BidLayers", "BidConditions", "BidConditionFolders"):
            self.database.execute(EMPTY_THE_TABLE.format(table=table))
        self.assertEqual(self.open_bid(), [])
        for panel in (self.layers, self.conditions):
            self.assertEqual(self.notice(panel), [])
        self.assertTrue(self.layers._add_btn.isVisible())

    def test_unreadable_layers_block_their_panel_and_are_told_once(self):
        with self.layers_unreadable_after_the_bid():
            warnings = self.open_bid()
            self.assertEqual(warnings, [("Open Bid", HIDDEN_LAYERS_UNREAD)])
            self.assert_blocked(self.layers, LAYERS_UNREAD[1])
            self.assertEqual(self.layer_names(), [])
            self.layers.set_interactive(True)
            self.assertEqual(self.reopen(self.layers), [])
            self.assertEqual(self.reopen(self.layers), [])
            self.assert_blocked(self.layers, LAYERS_UNREAD[1])
        self.assertEqual(self.reopen(self.layers), [])
        self.assert_layers_shown()
        self.assertEqual(
            [layer.uid for layer in self.conditions._available_layers], ["3"]
        )

    def test_layers_known_from_the_bid_stay_hidden_when_the_panel_cannot_read_them(
        self,
    ):
        read = self.file.get_bid_layers_for_sidebar
        results = [read]

        def first_only(*args):
            return (results.pop() if results else _unread)(*args)

        with patch.object(self.file, "get_bid_layers_for_sidebar", first_only):
            self.open_bid()
        self.assert_blocked(self.layers, LAYERS_UNREAD[1])
        self.assertEqual(self.data.get_hidden_layer_uids(), {"3"})

    def test_the_layers_of_the_bid_before_do_not_stay_in_an_unread_panel(self):
        self.open_bid("7")
        self.assert_layers_shown()
        with self.layers_unreadable_after_the_bid():
            self.open_bid("8")
        self.assertTrue(self.layers.is_unread)
        self.assertEqual(self.layers.get_layers(), [])
        self.assertEqual(self.layer_names(), [])

    def test_all_layers_are_not_said_to_be_missing_when_they_cannot_be_read(self):
        show_all = self.coordinator.update_all_layers_visibility_deferred
        with self.layers_unreadable_after_the_bid():
            self.open_bid()
            result = show_all(True)
        self.assertFalse(result.write_success)
        self.assertFalse(result.reload_success)
        self.assertEqual(result.user_message, LAYERS_UNREAD[1])

    def test_all_layers_are_read_again_before_they_are_shown_or_hidden(self):
        with self.layers_unreadable_after_the_bid():
            self.open_bid()
        self.coordinator._deferred_persistence = SimpleNamespace(
            has_all_layers_show_revision=lambda *_args: False
        )
        self.assertIs(
            self.coordinator.update_all_layers_visibility_deferred(False), True
        )
        self.assert_layers_shown()

    def test_the_plan_and_the_3d_view_follow_the_layers_once_they_are_read(self):
        views = [
            self.coordinator._update_native_page_textures,
            self.coordinator._update_plan_view_for_active,
            self.coordinator._request_or_defer_mesh_refresh,
        ]
        with self.layers_unreadable_after_the_bid():
            self.open_bid()
            self.reopen(self.layers)
            for view in views:
                view.assert_not_called()
        self.reopen(self.layers)
        for view in views:
            view.assert_called_once()

    def test_nothing_is_read_again_while_closing_or_without_a_bid(self):
        with (
            self.layers_unreadable_after_the_bid(),
            self.failing("BidConditionFolders"),
        ):
            self.open_bid()
        self.coordinator._is_cleaning_up = True
        for panel in (self.layers, self.conditions):
            self.reopen(panel)
            self.assertTrue(panel.is_unread)
        self.coordinator._is_cleaning_up = False
        self.selected = None
        self.coordinator._read_condition_folders_again()
        self.assertTrue(self.conditions.is_unread)

    def test_unreadable_condition_folders_block_the_conditions_and_are_told_once(self):
        with self.failing("BidConditionFolders"):
            self.assertEqual(self.open_bid(), [("Open Bid", FOLDERS_UNREAD)])
            self.assert_blocked(self.conditions, FOLDERS_UNREAD)
            self.assertEqual(self.reopen(self.conditions), [])
            self.assert_blocked(self.conditions, FOLDERS_UNREAD)
        self.assert_layers_shown()
        self.assertEqual(self.reopen(self.conditions), [])
        self.assertEqual(self.notice(self.conditions), [])
        self.assertTrue(self.conditions.tree.isVisible())
        self.assertTrue(self.conditions._new_folder_btn.isEnabled())
        self.assertEqual(self.folders(), ["Stored"])

    def test_both_unreadable_lists_are_told_in_one_dialog(self):
        with (
            self.layers_unreadable_after_the_bid(),
            self.failing("BidConditionFolders"),
        ):
            warnings = self.open_bid()
        self.assertEqual(
            warnings, [("Open Bid", f"{HIDDEN_LAYERS_UNREAD}\n{FOLDERS_UNREAD}")]
        )

    def test_the_panels_recover_when_the_bid_changes_and_comes_back(self):
        with (
            self.layers_unreadable_after_the_bid(),
            self.failing("BidConditionFolders"),
        ):
            self.assertEqual(len(self.open_bid()), 1)
        self.assertEqual(self.open_bid("8"), [])
        for panel in (self.layers, self.conditions):
            self.assertEqual(self.notice(panel), [])
        self.assertEqual(self.open_bid("7"), [])
        self.assert_layers_shown()
        self.assertEqual(self.folders(), ["Stored"])

    def test_a_bid_opened_again_after_another_one_is_told_again(self):
        with self.failing("BidConditionFolders"):
            self.assertEqual(len(self.open_bid("7")), 1)
            self.coordinator._takeoff_workspace_bid_ref = None
            self.assertEqual(self.open_bid("7"), [])
            self.assertEqual(len(self.open_bid("8")), 1)
            self.assertEqual(len(self.open_bid("7")), 1)
        self.coordinator._takeoff_workspace_bid_ref = None
        self.assertEqual(self.open_bid("7"), [])
        self.coordinator._takeoff_workspace_bid_ref = None
        with self.failing("BidConditionFolders"):
            self.assertEqual(len(self.open_bid("7")), 1)

    def test_unread_folders_are_forgotten_with_their_bid(self):
        self.assertIs(self.data.are_condition_folders_unread(), False)
        with self.failing("BidConditionFolders"):
            self.open_bid()
        self.assertIs(self.data.are_condition_folders_unread(), True)
        self.data.model.clear_bid()
        self.assertIs(self.data.are_condition_folders_unread(), False)

    def test_a_panel_without_a_bid_shows_no_notice(self):
        with (
            self.layers_unreadable_after_the_bid(),
            self.failing("BidConditionFolders"),
        ):
            self.open_bid()
        self.coordinator._sidebar.clear_sidebars()
        for panel in (self.layers, self.conditions):
            self.assertEqual(self.notice(panel), [])


class UnreadableLayersOfASqlBidTests(PanelsOfABidTestCase):
    """On SQL Server the panels show what the background bid load brought."""

    def setUp(self):
        super().setUp()
        coordinator = self.coordinator
        coordinator._project_write_service.uses_sql_collaboration_mutations = (
            lambda _path: True
        )
        self.reads.read_bid_layers = lambda *_args: self.fail(
            "SQL layers must not be read on the Qt thread"
        )
        self.loading = False
        self.loads = []
        coordinator.project_operations = SimpleNamespace(
            navigation_load_in_progress=lambda: self.loading
        )
        coordinator.handle_bid_selection = self.load_again

    def load_again(self, bid_ref, force=False, *, keep_view=False):
        self.loads.append((bid_ref, force, keep_view))
        self.assertTrue(self.loader.execute(bid_ref))
        self.coordinator._takeoff_workspace_bid_ref = None
        self.coordinator._sidebar.clear_sidebars()
        self.coordinator._activate_takeoff_workspace()

    def layers_unreadable(self):
        return patch.object(self.file, "get_bid_layers_for_sidebar", _unread)

    def test_the_panel_is_blocked_and_told_once_until_the_layers_are_read(self):
        with self.layers_unreadable():
            self.assertEqual(self.open_bid(), [("Open Bid", HIDDEN_LAYERS_UNREAD)])
            self.assert_blocked(self.layers, LAYERS_UNREAD[1])
            self.assertEqual(self.layers.get_layers(), [])
            self.coordinator._sidebar.load_bid_layers_sidebar_from_memory()
            self.assert_blocked(self.layers, LAYERS_UNREAD[1])
            self.assertEqual(self.loads, [])
            self.assertEqual(self.reopen(self.layers), [])
            self.assert_blocked(self.layers, LAYERS_UNREAD[1])
        self.assertEqual(self.reopen(self.layers), [])
        self.assert_layers_shown()
        self.assertEqual(self.reopen(self.layers), [])
        self.assertEqual(self.loads, [(self.selected, True, True)] * 2)

    def test_the_panel_recovers_when_the_bid_changes(self):
        with self.layers_unreadable():
            self.assertEqual(len(self.open_bid("8")), 1)
        self.assertEqual(self.open_bid("7"), [])
        self.assert_layers_shown()

    def test_really_empty_layers_open_an_empty_panel(self):
        self.database.execute(EMPTY_THE_TABLE.format(table="BidLayers"))
        self.assertEqual(self.open_bid(), [])
        self.assertFalse(self.layers.is_unread)
        self.assertTrue(self.layers._add_btn.isVisible())

    def test_no_load_starts_while_one_runs_or_the_app_closes_or_without_a_bid(self):
        with self.layers_unreadable():
            self.open_bid()
        self.loading = True
        self.reopen(self.layers)
        self.loading = False
        self.coordinator._is_cleaning_up = True
        self.reopen(self.layers)
        self.coordinator._is_cleaning_up = False
        self.selected = None
        self.coordinator._read_layers_panel_again()
        self.assertEqual(self.loads, [])

    def test_show_all_is_refused_without_loading_the_bid_again(self):
        with self.layers_unreadable():
            self.open_bid()
        result = self.coordinator.update_all_layers_visibility_deferred(True)
        self.assertFalse(result)
        self.assertEqual(result.user_message, LAYERS_UNREAD[1])
        self.assertEqual(self.loads, [])


def _unread(*_args):
    raise _driver_error()
