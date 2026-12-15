import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtTest
from PySide6.QtWidgets import (
    QApplication,
)
from shiboken6 import delete

from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.components.conditions_sidebar import ConditionsSidebar
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.config import TAB_INDEX_TAKEOFF
from ost_visualizer.presentation.controllers.menu_controller import MenuController
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.managers.ui_access_manager import (
    Feature,
)
from ost_visualizer.presentation.modes.cursor import (
    CURSOR_MODE_SELECT,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.helpers.qt_leaks import guard_top_level_widgets
from tests.presentation.components.plan_view.overlay_support import (
    FakeAnnotationRenderer,
    FakeLinearGeometry,
    FakeLoadCoordinator,
    FakeRenderingService,
    RecordingPathTakeoffRenderer,
)


def _selection_conditions():
    return {
        "linear": Condition(
            uid="linear",
            name="Linear",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        ),
        "area": Condition(
            uid="area",
            name="Area",
            condition_type=Condition.TYPE_AREA,
            ref_no=2,
        ),
        "count": Condition(
            uid="count",
            name="Count",
            condition_type=Condition.TYPE_COUNT,
            ref_no=3,
        ),
        "attachment": Condition(
            uid="attachment",
            name="Attachment",
            condition_type=Condition.TYPE_ATTACHMENT,
            ref_no=4,
        ),
        "hidden": Condition(
            uid="hidden",
            name="Hidden",
            condition_type=Condition.TYPE_COUNT,
            layer_visible=False,
            ref_no=5,
        ),
    }


def _selection_page_takeoffs():
    rows = (
        ("1", "linear", "area-1"),
        ("2", "area", "area-1"),
        ("3", "count", "area-1"),
        ("4", "attachment", "area-1"),
        ("5", "linear", "area-1"),
        ("6", "hidden", "area-1"),
        ("7", "count", "area-2"),
        ("8", "attachment", "area-1"),
    )
    return [
        Takeoff(
            uid=uid,
            condition_uid=condition_uid,
            page_uid="page-1",
            area_uid=area_uid,
            position=[float(index), 0.0, float(index + 1), 1.0],
        )
        for index, (uid, condition_uid, area_uid) in enumerate(rows)
    ]


class _SelectionUiState:
    def __init__(self):
        self.highlighted_condition_uids = set()

    def set_highlighted_conditions(self, uids):
        self.highlighted_condition_uids = set(uids)

    @staticmethod
    def get_selected_bid_ref():
        return None


class _SelectionPlacement:
    def __init__(self):
        self.is_active = False
        self.condition_uid = None

    def enter(self, condition_uid, _condition_uids):
        self.is_active = True
        self.condition_uid = condition_uid
        return True

    def force_exit(self):
        self.is_active = False
        self.condition_uid = None


class _SelectionToolbar:
    @staticmethod
    def refresh():
        pass

    @staticmethod
    def is_takeoff_2d_view_active():
        return True

    @staticmethod
    def set_select_checked():
        pass


class _SelectPlanItemsAccess:
    @staticmethod
    def is_allowed(feature):
        return feature is Feature.SELECT_PLAN_ITEMS


class _SelectAllAction:
    _select_all = MainWindow._select_all

    @staticmethod
    def _handle_inline_text_shortcut(_action_key):
        return False


class _CurrentAreaAction:
    _select_objects_in_current_area = MenuController._select_objects_in_current_area

    def __init__(self, view, sidebar):
        self._context_view = view
        self._context_parent = sidebar

    def _current_area_selection_context(self):
        return SimpleNamespace(
            plan_view=self._context_view,
            area_uid="area-1",
            parent=self._context_parent,
        )


def _selection_coordinator(rig, all_takeoffs):
    view = rig.view
    sidebar = rig.sidebar
    selection_events = rig.selection_events
    condition_events = rig.condition_events
    conditions = rig.conditions
    coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
    coordinator.ui_state_manager = rig.ui_state
    coordinator.project_data = SimpleNamespace(
        get_all_takeoffs=lambda: all_takeoffs,
        get_bid_conditions=lambda: conditions,
    )
    coordinator.conditions_sidebar = sidebar
    coordinator.plan_view = view
    coordinator.opengl_viewer = None
    coordinator._mesh_window = None
    coordinator._placement = _SelectionPlacement()
    coordinator._toolbar = _SelectionToolbar()
    coordinator._tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_TAKEOFF)
    coordinator._nav = SimpleNamespace(is_refreshing=False)
    coordinator._selected_takeoff_uids = ()
    coordinator._selection_projected_condition_uids = set()
    coordinator.main_window = SimpleNamespace()
    view.takeoff_selection_changed.connect(
        lambda uids: selection_events.append(("changed", tuple(sorted(uids))))
    )
    view.takeoff_selection_command_applied.connect(
        lambda uids: selection_events.append(("command", tuple(sorted(uids))))
    )
    view.takeoff_selection_changed.connect(coordinator._on_takeoff_selection_changed)
    view.takeoff_selection_command_applied.connect(
        coordinator._on_takeoff_selection_command_applied
    )
    sidebar.condition_selected.connect(condition_events.append)
    sidebar.condition_selected.connect(coordinator._on_condition_selected)
    return coordinator


class PlanSelectionSidebarWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def setUp(self):
        guard_top_level_widgets(self)

    def test_select_all_and_current_area_reproject_real_conditions_sidebar(self):
        rig = self._build_selection_rig()
        # Model an active condition restored during file/bid/page activation and
        # invoke the real Main Window handler before draining queued UI work.
        self._assert_initial_select_all(rig)
        # A real sidebar click replaces the multi-row projection without
        # changing the already selected plan objects.
        self._assert_sidebar_click_keeps_plan_selection(rig)
        # The IDs are unchanged, so only the explicit command notification is
        # expected. It must nevertheless reclaim and repair the projection.
        self._assert_unchanged_select_all_reclaims_projection(rig)
        self._assert_current_area_then_refresh(rig)
        # The sidebar projection alone diverges while the Plan selection and the
        # highlighted-condition state stay intact: the next command must repair it.
        self._assert_sidebar_divergence_repaired(rig)
        self._assert_placement_and_tab_ownership(rig)

    def _build_selection_rig(self):
        conditions = _selection_conditions()
        page_takeoffs = _selection_page_takeoffs()
        other_page_takeoff = Takeoff(
            uid="9",
            condition_uid="area",
            page_uid="page-2",
            area_uid="area-1",
            position=[0.0, 0.0, 1.0, 1.0],
        )
        all_takeoffs = [*page_takeoffs, other_page_takeoff]
        takeoff_by_uid = {takeoff.uid: takeoff for takeoff in all_takeoffs}
        view = TakeoffPlanView(
            color_service=ColorService(),
            rendering_service=FakeRenderingService(),
            load_coordinator=FakeLoadCoordinator(),
            takeoff_renderer=RecordingPathTakeoffRenderer(),
            annotation_renderer=FakeAnnotationRenderer(),
            linear_geometry=FakeLinearGeometry(),
        )
        self.addCleanup(delete, view)
        self.addCleanup(view.cleanup)
        view.set_selection_enabled(True)
        page = Page(uid="page-1", name="Page 1")
        self.assertTrue(
            view.load_page(
                page,
                page_takeoffs,
                conditions,
                dict.fromkeys(conditions, "#000000"),
                page_area_selections={page.uid: "area-1"},
            )
        )
        view.set_pending_mutation_uids({"8"})
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        sidebar.load_conditions(conditions, {}, "Project")
        sidebar.resize(420, 320)
        sidebar.show()
        sidebar.tree.setFocus()
        rig = SimpleNamespace(
            conditions=conditions,
            page=page,
            page_takeoffs=page_takeoffs,
            takeoff_by_uid=takeoff_by_uid,
            view=view,
            sidebar=sidebar,
            ui_state=_SelectionUiState(),
            selection_events=[],
            condition_events=[],
            all_selected={"1", "2", "3", "4", "5", "7"},
            represented={"linear", "area", "count", "attachment"},
        )
        rig.coordinator = _selection_coordinator(rig, all_takeoffs)
        select_all_action = _SelectAllAction()
        select_all_action.tab_widget = SimpleNamespace(
            currentIndex=lambda: TAB_INDEX_TAKEOFF
        )
        select_all_action.ui_access_manager = _SelectPlanItemsAccess()
        select_all_action.plan_view = view
        select_all_action.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(refresh_toolbar=lambda: None)
        )
        current_area_action = _CurrentAreaAction(view, sidebar)
        current_area_action.ui_access_manager = _SelectPlanItemsAccess()
        current_area_action.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(refresh_toolbar=lambda: None)
        )
        rig.select_all_action = select_all_action
        rig.current_area_action = current_area_action
        return rig

    def _assert_projection(self, rig, expected_uids, expected_conditions):
        view = rig.view
        self.assertEqual(set(view.get_selected_takeoff_uids()), expected_uids)
        self.assertEqual(
            {
                rig.takeoff_by_uid[uid].condition_uid
                for uid in view.get_selected_takeoff_uids()
            },
            expected_conditions,
        )
        self.assertEqual(
            set(rig.sidebar.get_selected_condition_uids()), expected_conditions
        )
        self.assertEqual(rig.ui_state.highlighted_condition_uids, expected_conditions)

    def _assert_initial_select_all(self, rig):
        all_selected = rig.all_selected
        represented = rig.represented
        rig.coordinator.highlight_sidebar({"linear"})
        rig.select_all_action._select_all()
        self._assert_projection(rig, all_selected, represented)
        self.assertEqual(
            rig.selection_events,
            [
                ("changed", tuple(sorted(all_selected))),
                ("command", tuple(sorted(all_selected))),
            ],
        )
        condition_count = len(rig.condition_events)
        self.app.processEvents()
        self._assert_projection(rig, all_selected, represented)
        self.assertEqual(len(rig.condition_events), condition_count)

    def _assert_sidebar_click_keeps_plan_selection(self, rig):
        sidebar = rig.sidebar
        linear_item = sidebar._condition_items["linear"]
        sidebar.tree.scrollToItem(linear_item)
        self.app.processEvents()
        QtTest.QTest.mouseClick(
            sidebar.tree.viewport(),
            QtCore.Qt.MouseButton.LeftButton,
            pos=sidebar.tree.visualItemRect(linear_item).center(),
        )
        self.app.processEvents()
        self.assertEqual(sidebar.get_selected_condition_uids(), ["linear"])
        self.assertEqual(set(rig.view.get_selected_takeoff_uids()), rig.all_selected)
        rig.coordinator._placement.force_exit()
        rig.view.set_cursor_mode(CURSOR_MODE_SELECT)

    def _assert_unchanged_select_all_reclaims_projection(self, rig):
        all_selected = rig.all_selected
        represented = rig.represented
        event_count = len(rig.selection_events)
        condition_count = len(rig.condition_events)
        rig.select_all_action._select_all()
        self.assertEqual(
            rig.selection_events[event_count:],
            [("command", tuple(sorted(all_selected)))],
        )
        self._assert_projection(rig, all_selected, represented)
        self.app.processEvents()
        self._assert_projection(rig, all_selected, represented)
        self.assertEqual(len(rig.condition_events), condition_count)

    def _assert_current_area_then_refresh(self, rig):
        all_selected = rig.all_selected
        represented = rig.represented
        rig.coordinator.highlight_sidebar({"linear"})
        rig.current_area_action._select_objects_in_current_area()
        area_selected = {"1", "2", "3", "4", "5"}
        self._assert_projection(rig, area_selected, represented)
        self.app.processEvents()
        self._assert_projection(rig, area_selected, represented)
        # Select All following another command and a same-page refresh must use
        # the same canonical projection, including its unchanged-selection path.
        rig.select_all_action._select_all()
        self._assert_projection(rig, all_selected, represented)
        rig.coordinator.highlight_sidebar({"linear"})
        rig.sidebar.load_conditions(rig.conditions, {}, "Project")
        self.assertTrue(
            rig.view.load_page(
                rig.page,
                rig.page_takeoffs,
                rig.conditions,
                dict.fromkeys(rig.conditions, "#000000"),
                page_area_selections={rig.page.uid: "area-1"},
            )
        )
        self.assertEqual(rig.sidebar.get_selected_condition_uids(), ["linear"])
        rig.select_all_action._select_all()
        self.app.processEvents()
        self._assert_projection(rig, all_selected, represented)

    def _assert_sidebar_divergence_repaired(self, rig):
        represented = rig.represented
        rig.sidebar.highlight_conditions({"linear"})
        self.assertEqual(rig.sidebar.get_selected_condition_uids(), ["linear"])
        self.assertEqual(rig.ui_state.highlighted_condition_uids, represented)
        self.assertEqual(set(rig.view.get_selected_takeoff_uids()), rig.all_selected)
        rig.select_all_action._select_all()
        self.app.processEvents()
        self._assert_projection(rig, rig.all_selected, represented)

    def _assert_placement_and_tab_ownership(self, rig):
        view = rig.view
        sidebar = rig.sidebar
        coordinator = rig.coordinator
        select_all_action = rig.select_all_action
        all_selected = rig.all_selected
        represented = rig.represented
        # While Placement owns one of the projected conditions, clearing the Plan
        # selection leaves the sidebar projection alone.
        self.assertTrue(coordinator._placement.enter("linear", ["linear"]))
        view.clear_selection()
        self.app.processEvents()
        self.assertEqual(view.get_selected_takeoff_uids(), [])
        self.assertEqual(set(sidebar.get_selected_condition_uids()), represented)
        self.assertEqual(rig.ui_state.highlighted_condition_uids, represented)
        coordinator._placement.force_exit()
        view.set_cursor_mode(CURSOR_MODE_SELECT)
        select_all_action._select_all()
        self._assert_projection(rig, all_selected, represented)
        # Without Placement the selection owns the projection and releases it.
        view.clear_selection()
        self.app.processEvents()
        self.assertEqual(view.get_selected_takeoff_uids(), [])
        self.assertEqual(sidebar.get_selected_condition_uids(), [])
        self.assertEqual(rig.ui_state.highlighted_condition_uids, set())
        # Select All outside the Take-off tab is not a Plan command.
        select_all_action.tab_widget = SimpleNamespace(
            currentIndex=lambda: TAB_INDEX_TAKEOFF + 1
        )
        select_all_action._select_all()
        self.assertEqual(view.get_selected_takeoff_uids(), [])
        select_all_action.tab_widget = SimpleNamespace(
            currentIndex=lambda: TAB_INDEX_TAKEOFF
        )
        select_all_action._select_all()
        self._assert_projection(rig, all_selected, represented)
        # Selection notifications for UIDs that are not Project takeoffs (stale
        # or non-takeoff plan items) never enter the canonical selection.
        coordinator._on_takeoff_selection_changed(["1", "not-a-takeoff"])
        self.assertEqual(coordinator._selected_takeoff_uids, ("1",))
