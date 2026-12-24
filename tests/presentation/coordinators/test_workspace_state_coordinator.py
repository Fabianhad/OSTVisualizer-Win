import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace
from unittest import mock

from PySide6 import QtCore, QtWidgets

from ost_visualizer.application.dtos.condition_summary_dtos import (
    ConditionSummaryGrouping,
)
from ost_visualizer.application.dtos.detached_view_navigation import (
    DetachedViewNavigationSource,
)
from ost_visualizer.domain.aggregates.workspace_state_aggregate import (
    WorkspaceStateAggregate,
)
from ost_visualizer.domain.entities.workspace_state import (
    DetachedWindowState,
    HeaderLayoutState,
    SavedSidebars,
    WorkspaceState,
)
from ost_visualizer.presentation.coordinators.workspace_state_coordinator import (
    WorkspaceStateCoordinator,
)
from ost_visualizer.presentation.interfaces.i_workspace_shell import IWorkspaceShell
from tests.presentation.coordinators.workspace_restore_support import (
    FakeDetachedWindow as _detached_support_FakeDetachedWindow,
    FakeWorkspaceSaveTimer as _detached_support_FakeWorkspaceSaveTimer,
    _encoded_geometry as _detached_support__encoded_geometry,
    _workspace_state_model as _detached_support__workspace_state_model,
)
from tests.presentation.windows.detached_lifecycle_support import (
    TrackableDetachedWindow as _detached_support_TrackableDetachedWindow,
)


def _sidebar_gone() -> RuntimeError:
    return RuntimeError("sidebar gone")


def _wrapped_c_object_deleted() -> RuntimeError:
    return RuntimeError("wrapped C++ object deleted")


def _failed(name) -> RuntimeError:
    return RuntimeError(f"{name} failed")


class _CaptureShell:
    """Shell double for state capture."""

    def __init__(
        self,
        *,
        dock_hosts=None,
        summary_grouping=None,
    ):
        self._summary_grouping = summary_grouping or ConditionSummaryGrouping(
            by_type=True, by_area=True
        )
        self._dock_hosts = dock_hosts or {}

    def get_dock_hosts(self):
        return self._dock_hosts

    def saveGeometry(self):
        return QtCore.QByteArray(b"main-geometry")

    def saveState(self, _version):
        return QtCore.QByteArray(b"main-state")

    def isMaximized(self):
        return False

    def is_status_bar_visible(self):
        return True

    def get_project_expanded_node_keys(self):
        return []

    def is_project_group_by_job_status(self):
        return False

    def get_project_selected_node(self):
        return None

    def get_active_takeoff_view(self):
        return "2d"

    def is_takeoff_2d_tab_visible(self):
        return True

    def is_takeoff_3d_tab_visible(self):
        return True

    def get_workspace_toolbar_visibility_state(self):
        return {}

    def get_takeoff_dropdown_popup_sizes(self):
        return {}

    def get_annotation_styles_by_tool(self):
        return {}

    def is_conditions_group_by_type_enabled(self):
        return True

    def get_summary_grouping(self):
        return self._summary_grouping

    def get_mesh_window(self):
        return None

    def get_annotation_window(self):
        return None

    def get_view_window(self):
        return None


def _capture_coordinator(shell):
    coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
    coordinator._shell = shell
    coordinator._state = WorkspaceState()
    coordinator.workspace_state_model, _repository = (
        _detached_support__workspace_state_model(coordinator._state)
    )
    coordinator._pending_mesh_restore = False
    coordinator._pending_annotation_restore = False
    coordinator._pending_view_restore = False
    return coordinator


_CLEANUP_SIGNAL_NAMES = (
    "dock-layout",
    "conditions",
    "summary",
    "expanded",
    "collapsed",
    "selection",
    "view-stack",
    "popup",
    "page-settings",
    "layers",
    "conditions-action",
    "pan-action",
    "status",
    "mesh",
    "annotation",
    "view",
    "active-page",
    "page-loaded",
)


def _build_cleanup_coordinator(failing_filter_attempts=1):
    """Coordinator whose tracked signals/filter owners record cleanup calls."""
    disconnected = []

    class Signal:
        def __init__(self, name):
            self.name = name

        def disconnect(self, _callback):
            disconnected.append(self.name)

    class FilterOwner:
        def __init__(self, name):
            self.name = name
            self.attempts = 0

        def removeEventFilter(self, _filter):
            self.attempts += 1
            if self.attempts <= failing_filter_attempts:
                raise _failed(self.name)

    conditions = SimpleNamespace(group_by_type_changed=Signal("conditions"))
    summary = SimpleNamespace(summary_ui_state_changed=Signal("summary"))
    project_tree = SimpleNamespace(
        itemExpanded=Signal("expanded"),
        itemCollapsed=Signal("collapsed"),
        itemSelectionChanged=Signal("selection"),
    )
    view_stack = SimpleNamespace(currentChanged=Signal("view-stack"))
    takeoff_sidebar = SimpleNamespace(
        popup_size_changed=Signal("popup"),
        active_page_changed=Signal("active-page"),
    )
    page_settings = SimpleNamespace(dropdown_size_changed=Signal("page-settings"))
    actions = {
        name: SimpleNamespace(toggled=Signal(name))
        for name in (
            "layers",
            "conditions-action",
            "pan-action",
            "status",
            "mesh",
            "annotation",
            "view",
        )
    }
    plan_view = SimpleNamespace(page_fully_loaded=Signal("page-loaded"))
    dock_host = SimpleNamespace(layout_changed=Signal("dock-layout"))
    shell = SimpleNamespace(
        get_dock_hosts=lambda: {"takeoff": dock_host},
        get_conditions_sidebar=lambda: conditions,
        get_condition_summary_tab=lambda: summary,
        get_project_tree=lambda: project_tree,
        get_view_stack=lambda: view_stack,
        takeoff_sidebar=takeoff_sidebar,
        get_settings_bar=lambda: page_settings,
        get_layers_toggle_action=lambda: actions["layers"],
        get_conditions_toggle_action=lambda: actions["conditions-action"],
        get_pan_toggle_action=lambda: actions["pan-action"],
        get_status_bar_action=lambda: actions["status"],
        get_mesh_window_action=lambda: actions["mesh"],
        get_annotation_window_action=lambda: actions["annotation"],
        get_view_window_action=lambda: actions["view"],
        get_takeoff_plan_view=lambda: plan_view,
    )
    host = FilterOwner("host")
    toolbar = FilterOwner("toolbar")
    coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
    coordinator._cleaned_up = False
    coordinator._save_timer = None
    coordinator._host_window = host
    coordinator._tracked_toolbars = (toolbar,)
    coordinator._shell = shell
    coordinator._tracked_detached_windows = {}
    coordinator._tracked_detached_destroy_callbacks = {}
    coordinator._detached_restore_applied = {}
    coordinator.workspace_state_model = object()
    coordinator._state = WorkspaceState()
    return SimpleNamespace(
        coordinator=coordinator,
        disconnected=disconnected,
        host=host,
        toolbar=toolbar,
        shell=shell,
    )


class WorkspaceStateDecodeTests(unittest.TestCase):
    def test_decode_byte_array_rejects_corrupted_non_string_state(self):
        decoded = WorkspaceStateCoordinator._decode_byte_array(123)
        self.assertTrue(decoded.isEmpty())

    def test_decode_byte_array_handles_empty_non_ascii_and_valid_state(self):
        for value in (None, "", "café"):
            with self.subTest(value=value):
                decoded = WorkspaceStateCoordinator._decode_byte_array(value)
                self.assertTrue(decoded.isEmpty())
        decoded = WorkspaceStateCoordinator._decode_byte_array(
            _detached_support__encoded_geometry(b"payload")
        )
        self.assertEqual(bytes(decoded), b"payload")
        self.assertIsNone(
            WorkspaceStateCoordinator._encode_byte_array(QtCore.QByteArray())
        )


class WorkspaceStateCoordinatorDetachedWindowTests(unittest.TestCase):
    def test_workspace_cleanup_attempts_all_stages_and_retries_failures(self):
        fixture = _build_cleanup_coordinator(failing_filter_attempts=1)
        coordinator = fixture.coordinator
        with self.assertRaises(ExceptionGroup) as raised:
            coordinator.cleanup()
        self.assertEqual(
            sorted(str(error) for error in raised.exception.exceptions),
            ["host failed", "toolbar failed"],
        )
        self.assertEqual(fixture.host.attempts, 1)
        self.assertEqual(fixture.toolbar.attempts, 1)
        self.assertEqual(sorted(fixture.disconnected), sorted(_CLEANUP_SIGNAL_NAMES))
        self.assertFalse(coordinator._cleaned_up)
        self.assertIs(coordinator._shell, fixture.shell)
        self.assertIs(coordinator._host_window, fixture.host)
        coordinator.cleanup()
        self.assertEqual(fixture.host.attempts, 2)
        self.assertEqual(fixture.toolbar.attempts, 2)
        self.assertTrue(coordinator._cleaned_up)
        self.assertIsNone(coordinator._shell)
        self.assertIsNone(coordinator._host_window)
        self.assertIsNone(coordinator._state)
        self.assertIsNone(coordinator.workspace_state_model)
        self.assertEqual(coordinator._tracked_toolbars, ())
        disconnects_after_cleanup = len(fixture.disconnected)
        coordinator.cleanup()
        self.assertEqual(fixture.host.attempts, 2)
        self.assertEqual(len(fixture.disconnected), disconnects_after_cleanup)

    def test_workspace_cleanup_continues_after_a_failing_disconnect_stage(self):
        fixture = _build_cleanup_coordinator(failing_filter_attempts=0)
        coordinator = fixture.coordinator
        healthy_sidebar_accessor = fixture.shell.get_conditions_sidebar

        def broken_sidebar():
            raise _sidebar_gone()

        fixture.shell.get_conditions_sidebar = broken_sidebar
        with self.assertRaises(ExceptionGroup) as raised:
            coordinator.cleanup()
        self.assertEqual(
            [str(error) for error in raised.exception.exceptions], ["sidebar gone"]
        )
        self.assertEqual(
            sorted(fixture.disconnected),
            sorted(name for name in _CLEANUP_SIGNAL_NAMES if name != "conditions"),
        )
        self.assertEqual(fixture.host.attempts, 1)
        self.assertEqual(fixture.toolbar.attempts, 1)
        self.assertFalse(coordinator._cleaned_up)
        fixture.shell.get_conditions_sidebar = healthy_sidebar_accessor
        coordinator.cleanup()
        self.assertTrue(coordinator._cleaned_up)
        self.assertIn("conditions", fixture.disconnected)

    def _saved_sidebar_calls(self, saved):
        calls = []
        host = SimpleNamespace(
            set_area_extent=lambda *args: calls.append(("extent", *args)),
            set_panel_length=lambda *args: calls.append(("length", *args)),
            set_item_visible=lambda *args: calls.append(("visible", *args)),
        )
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._shell = SimpleNamespace(get_dock_hosts=lambda: {"takeoff": host})
        coordinator._restore_saved_sidebars(saved)
        return calls

    def test_old_sidebar_values_go_to_their_own_panel(self):
        self.assertEqual(
            self._saved_sidebar_calls(
                SavedSidebars(
                    column_width=410,
                    pan_height=260,
                    conditions_height=360,
                    layers_height=176,
                    pan_visible=True,
                    conditions_visible=False,
                    layers_visible=True,
                )
            ),
            [
                ("extent", "left", 410),
                ("length", "pan_panel", 260),
                ("visible", "pan_panel", True),
                ("length", "conditions_panel", 360),
                ("visible", "conditions_panel", False),
                ("length", "layers_panel", 176),
                ("visible", "layers_panel", True),
            ],
        )

    def test_old_sidebar_values_that_are_missing_change_nothing(self):
        self.assertEqual(self._saved_sidebar_calls(None), [])
        self.assertEqual(self._saved_sidebar_calls(SavedSidebars()), [])

    def test_capture_saves_the_layout_and_forgets_the_old_sidebar_values(self):
        host = SimpleNamespace(save_layout=lambda: "layout")
        coordinator = _capture_coordinator(_CaptureShell(dock_hosts={"takeoff": host}))
        coordinator._state.saved_sidebars = SavedSidebars(column_width=410)
        captured = coordinator._capture_current_state()
        self.assertIsNone(captured.saved_sidebars)
        self.assertEqual(captured.dock_layouts, {"takeoff": "layout"})

    def test_show_main_window_keeps_the_saved_window_state(self):
        for maximized, shown in ((True, "showMaximized"), (False, "show")):
            with self.subTest(maximized=maximized):
                shell = mock.create_autospec(IWorkspaceShell, instance=True)
                coordinator = WorkspaceStateCoordinator.__new__(
                    WorkspaceStateCoordinator
                )
                coordinator._shell = shell
                coordinator._state = WorkspaceState()
                coordinator._state.main_window.is_maximized = maximized
                coordinator.show_main_window()
                self.assertEqual([call[0] for call in shell.mock_calls], [shown])

    def test_capture_maps_each_summary_grouping_flag_independently(self):
        for flag in ("by_page", "by_type", "by_area"):
            with self.subTest(only=flag):
                grouping = ConditionSummaryGrouping(**{flag: True})
                coordinator = _capture_coordinator(
                    _CaptureShell(summary_grouping=grouping)
                )
                workspace = coordinator._capture_current_state().takeoff_workspace
                self.assertEqual(
                    (
                        workspace.summary_group_by_page,
                        workspace.summary_group_by_type,
                        workspace.summary_group_by_area,
                    ),
                    (flag == "by_page", flag == "by_type", flag == "by_area"),
                )

    def test_capture_persists_summary_header_and_dialog_window_state(self):
        class CaptureShell:
            def get_dock_hosts(self):
                return {}

            def saveGeometry(self):
                return QtCore.QByteArray(b"main-geometry")

            def saveState(self, _version):
                return QtCore.QByteArray(b"main-state")

            def isMaximized(self):
                return False

            def is_status_bar_visible(self):
                return True

            def get_project_expanded_node_keys(self):
                return []

            def is_project_group_by_job_status(self):
                return False

            def get_project_selected_node(self):
                return None

            def get_active_takeoff_view(self):
                return "2d"

            def is_takeoff_2d_tab_visible(self):
                return True

            def is_takeoff_3d_tab_visible(self):
                return True

            def get_workspace_toolbar_visibility_state(self):
                return {}

            def get_takeoff_dropdown_popup_sizes(self):
                return {}

            def get_annotation_styles_by_tool(self):
                return {}

            def is_conditions_group_by_type_enabled(self):
                return True

            def get_summary_grouping(self):
                return ConditionSummaryGrouping(
                    by_page=True,
                    by_type=False,
                    by_area=True,
                )

            def get_mesh_window(self):
                return None

            def get_annotation_window(self):
                return None

            def get_view_window(self):
                return None

        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._shell = CaptureShell()
        coordinator._state = WorkspaceState()
        coordinator._state.header_layouts["condition_summary"] = HeaderLayoutState(
            widths={"name": 222, "area": 145},
            order=["name", "area"],
            sort_column="name",
        )
        coordinator.workspace_state_model, repository = (
            _detached_support__workspace_state_model(coordinator._state)
        )
        current_state = coordinator.workspace_state_model.state
        current_state.dialog_sizes["cover_sheet"] = [760, 560]
        current_state.dialog_maximized["cover_sheet"] = True
        coordinator.workspace_state_model.update_state(current_state)
        coordinator._pending_mesh_restore = False
        coordinator._pending_annotation_restore = False
        coordinator._pending_view_restore = False
        captured = coordinator._capture_current_state()
        self.assertTrue(captured.takeoff_workspace.summary_group_by_page)
        self.assertFalse(captured.takeoff_workspace.summary_group_by_type)
        self.assertTrue(captured.takeoff_workspace.summary_group_by_area)
        self.assertEqual(
            captured.header_layouts["condition_summary"].widths,
            {"name": 222, "area": 145},
        )
        self.assertEqual(
            captured.header_layouts["condition_summary"].order, ["name", "area"]
        )
        self.assertEqual(
            captured.header_layouts["condition_summary"].sort_column, "name"
        )
        self.assertEqual(captured.dialog_sizes, {"cover_sheet": [760, 560]})
        self.assertEqual(captured.dialog_maximized, {"cover_sheet": True})
        coordinator.workspace_state_model.update_state(captured)
        reloaded = WorkspaceStateAggregate(repository).state
        self.assertEqual(reloaded.dialog_sizes, {"cover_sheet": [760, 560]})
        self.assertEqual(reloaded.dialog_maximized, {"cover_sheet": True})
        self.assertEqual(
            reloaded.header_layouts["condition_summary"].widths,
            {"name": 222, "area": 145},
        )
        self.assertTrue(reloaded.takeoff_workspace.summary_group_by_page)
        self.assertFalse(reloaded.takeoff_workspace.summary_group_by_type)

    def test_restore_applies_summary_grouping_without_owning_header_layout(self):
        class Shell:
            def __init__(self):
                self.summary_grouping = None
                self.conditions_group_by_type = None

            def set_conditions_group_by_type(self, enabled):
                self.conditions_group_by_type = enabled

            def set_summary_grouping(self, grouping):
                self.summary_grouping = grouping

        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._shell = Shell()
        coordinator._state = WorkspaceState()
        coordinator._state.takeoff_workspace.conditions_group_by_type = False
        coordinator._state.takeoff_workspace.summary_group_by_page = True
        coordinator._state.takeoff_workspace.summary_group_by_type = False
        coordinator._state.takeoff_workspace.summary_group_by_area = True
        coordinator._restore_takeoff_sidebar_state()
        self.assertEqual(
            coordinator._shell.summary_grouping,
            ConditionSummaryGrouping(by_page=True, by_type=False, by_area=True),
        )
        self.assertIs(coordinator._shell.conditions_group_by_type, False)

    def _coordinator_for_window(
        self,
        window,
        *,
        key=WorkspaceStateCoordinator._DETACHED_ANNOTATION,
        is_maximized: bool,
    ):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._tracked_detached_windows = {key: window}
        coordinator._detached_restore_applied = {}
        coordinator._state = WorkspaceState()
        state = coordinator._get_detached_window_state(key)
        state.geometry_b64 = _detached_support__encoded_geometry()
        state.is_maximized = is_maximized
        coordinator._state.takeoff_workspace.dropdown_popup_sizes = {
            "annotation_page": [320, 360],
            "annotation_scale": [517, 413],
        }
        return coordinator

    def test_auto_restore_annotation_window_passes_fullscreen_state(self):
        calls = []

        class Shell:
            def can_restore_annotation_window(self):
                return True

            def is_annotation_window_open(self):
                return True

            def set_annotation_window_visible(
                self,
                visible,
                *,
                initial_geometry=None,
                initial_is_maximized=False,
                initial_is_fullscreen=False,
                navigation_source=None,
            ):
                calls.append(
                    (
                        visible,
                        initial_geometry,
                        initial_is_maximized,
                        initial_is_fullscreen,
                        navigation_source,
                    )
                )

        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._pending_annotation_restore = True
        coordinator._takeoff_workspace_ready = True
        coordinator._state = WorkspaceState()
        state = coordinator._state.detached_windows.annotation_view
        state.geometry_b64 = _detached_support__encoded_geometry()
        state.is_maximized = False
        state.is_fullscreen = True
        coordinator._decode_byte_array = WorkspaceStateCoordinator._decode_byte_array
        coordinator._schedule_track_detached_window = lambda _key: None
        coordinator._shell = Shell()
        coordinator._try_restore_annotation_window()
        self.assertFalse(coordinator._pending_annotation_restore)
        self.assertEqual(
            calls[0],
            (
                True,
                QtCore.QByteArray(b"geometry"),
                False,
                True,
                DetachedViewNavigationSource.RESTORE,
            ),
        )

    def test_auto_restore_view_window_passes_fullscreen_state(self):
        calls = []

        class Shell:
            def can_restore_view_window(self):
                return True

            def is_view_window_open(self):
                return True

            def set_view_window_visible(
                self,
                visible,
                *,
                initial_geometry=None,
                initial_is_maximized=False,
                initial_is_fullscreen=False,
                navigation_source=None,
            ):
                calls.append(
                    (
                        visible,
                        initial_geometry,
                        initial_is_maximized,
                        initial_is_fullscreen,
                        navigation_source,
                    )
                )

        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._pending_view_restore = True
        coordinator._takeoff_workspace_ready = True
        coordinator._state = WorkspaceState()
        state = coordinator._state.detached_windows.view_window
        state.geometry_b64 = _detached_support__encoded_geometry()
        state.is_maximized = False
        state.is_fullscreen = True
        coordinator._decode_byte_array = WorkspaceStateCoordinator._decode_byte_array
        coordinator._schedule_track_detached_window = lambda _key: None
        coordinator._shell = Shell()
        coordinator._try_restore_view_window()
        self.assertFalse(coordinator._pending_view_restore)
        self.assertEqual(
            calls[0],
            (
                True,
                QtCore.QByteArray(b"geometry"),
                False,
                True,
                DetachedViewNavigationSource.RESTORE,
            ),
        )

    def _page_window_restore_coordinator(
        self, kind, *, pending=True, ready=True, can_restore=True, opens=True
    ):
        calls = []
        tracked = []

        class Shell:
            def can_restore_annotation_window(self):
                return can_restore

            def can_restore_view_window(self):
                return can_restore

            def is_annotation_window_open(self):
                return opens

            def is_view_window_open(self):
                return opens

            def set_annotation_window_visible(self, visible, **options):
                calls.append(("annotation", visible, options))

            def set_view_window_visible(self, visible, **options):
                calls.append(("view", visible, options))

        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._pending_annotation_restore = pending and kind == "annotation"
        coordinator._pending_view_restore = pending and kind == "view"
        coordinator._takeoff_workspace_ready = ready
        coordinator._state = WorkspaceState()
        window_state = (
            coordinator._state.detached_windows.annotation_view
            if kind == "annotation"
            else coordinator._state.detached_windows.view_window
        )
        window_state.geometry_b64 = _detached_support__encoded_geometry()
        window_state.is_maximized = True
        coordinator._schedule_track_detached_window = tracked.append
        coordinator._shell = Shell()
        return coordinator, calls, tracked

    def test_page_window_auto_restore_is_gated_on_pending_ready_and_restorable(self):
        for kind in ("annotation", "view"):

            def attempt(coordinator, kind=kind):
                return (
                    coordinator._try_restore_annotation_window()
                    if kind == "annotation"
                    else coordinator._try_restore_view_window()
                )

            pending_attr = f"_pending_{kind}_restore"
            for label, options in (
                ("not pending", {"pending": False}),
                ("workspace not ready", {"ready": False}),
                ("shell cannot restore", {"can_restore": False}),
            ):
                with self.subTest(kind=kind, gate=label):
                    coordinator, calls, tracked = self._page_window_restore_coordinator(
                        kind, **options
                    )
                    attempt(coordinator)
                    self.assertEqual(calls, [])
                    self.assertEqual(tracked, [])
                    self.assertEqual(
                        getattr(coordinator, pending_attr), options.get("pending", True)
                    )

    def test_page_window_auto_restore_keeps_pending_when_window_does_not_open(self):
        for kind in ("annotation", "view"):
            with self.subTest(kind=kind):
                coordinator, calls, tracked = self._page_window_restore_coordinator(
                    kind, opens=False
                )
                if kind == "annotation":
                    coordinator._try_restore_annotation_window()
                    still_pending = coordinator._pending_annotation_restore
                else:
                    coordinator._try_restore_view_window()
                    still_pending = coordinator._pending_view_restore
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][:2], (kind, True))
                self.assertTrue(calls[0][2]["initial_is_maximized"])
                self.assertFalse(calls[0][2]["initial_is_fullscreen"])
                self.assertTrue(still_pending)
                self.assertEqual(tracked, [])

    def test_page_window_auto_restore_tracks_window_after_it_opens(self):
        for kind, key in (
            ("annotation", WorkspaceStateCoordinator._DETACHED_ANNOTATION),
            ("view", WorkspaceStateCoordinator._DETACHED_VIEW),
        ):
            with self.subTest(kind=kind):
                coordinator, calls, tracked = self._page_window_restore_coordinator(
                    kind
                )
                if kind == "annotation":
                    coordinator._try_restore_annotation_window()
                else:
                    coordinator._try_restore_view_window()
                self.assertEqual(tracked, [key])
                self.assertEqual(len(calls), 1)
                self.assertEqual(
                    calls[0][2]["initial_geometry"], QtCore.QByteArray(b"geometry")
                )

    def test_detached_window_state_persists_fullscreen_flag(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        window = _detached_support_FakeDetachedWindow(fullscreen=True)
        window.saveGeometry = lambda: QtCore.QByteArray(b"fullscreen")
        state = coordinator._capture_detached_window_state(
            WorkspaceState().detached_windows.annotation_view,
            window,
            is_open=True,
        )
        self.assertTrue(state.open)
        self.assertTrue(state.is_fullscreen)
        self.assertFalse(state.is_maximized)
        self.assertEqual(
            state.geometry_b64, _detached_support__encoded_geometry(b"fullscreen")
        )

    def test_hidden_or_missing_detached_window_capture_keeps_previous_state(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        previous = DetachedWindowState(
            open=False,
            geometry_b64=_detached_support__encoded_geometry(b"saved"),
            is_maximized=True,
            is_fullscreen=False,
        )
        hidden = _detached_support_FakeDetachedWindow(
            visible=False, maximized=False, fullscreen=True
        )
        hidden.saveGeometry = lambda: QtCore.QByteArray(b"transient")
        for label, window in (("hidden", hidden), ("missing", None)):
            with self.subTest(label):
                captured = coordinator._capture_detached_window_state(
                    previous, window, is_open=True
                )
                self.assertTrue(captured.open)
                self.assertEqual(
                    captured.geometry_b64, _detached_support__encoded_geometry(b"saved")
                )
                self.assertTrue(captured.is_maximized)
                self.assertFalse(captured.is_fullscreen)

    def test_saved_mesh_windowed_state_restores_geometry_without_maximizing(self):
        window = _detached_support_FakeDetachedWindow(visible=True, maximized=True)
        coordinator = self._coordinator_for_window(
            window,
            key=WorkspaceStateCoordinator._DETACHED_MESH,
            is_maximized=False,
        )
        coordinator._apply_saved_mesh_window_state(window)
        self.assertEqual(window.restored_geometries, [b"geometry", b"geometry"])
        self.assertEqual(window.show_normal_calls, 1)
        self.assertEqual(window.show_maximized_calls, 0)
        self.assertEqual(
            coordinator._detached_restore_applied,
            {WorkspaceStateCoordinator._DETACHED_MESH: True},
        )

    def test_saved_mesh_maximized_state_restores_maximized_intentionally(self):
        window = _detached_support_FakeDetachedWindow(visible=True, maximized=False)
        coordinator = self._coordinator_for_window(
            window,
            key=WorkspaceStateCoordinator._DETACHED_MESH,
            is_maximized=True,
        )
        coordinator._apply_saved_mesh_window_state(window)
        self.assertEqual(window.restored_geometries, [b"geometry"])
        self.assertEqual(window.show_maximized_calls, 1)
        self.assertEqual(window.show_normal_calls, 0)
        self.assertEqual(
            coordinator._detached_restore_applied,
            {WorkspaceStateCoordinator._DETACHED_MESH: True},
        )

    def test_hidden_mesh_window_receives_initial_state_before_show(self):
        window = _detached_support_FakeDetachedWindow(visible=False)
        coordinator = self._coordinator_for_window(
            window,
            key=WorkspaceStateCoordinator._DETACHED_MESH,
            is_maximized=False,
        )
        coordinator._apply_saved_mesh_window_state(window)
        self.assertEqual(window.initial_states, [(b"geometry", False)])
        self.assertEqual(window.show_maximized_calls, 0)
        self.assertEqual(window.restored_geometries, [])
        self.assertEqual(
            coordinator._detached_restore_applied,
            {WorkspaceStateCoordinator._DETACHED_MESH: True},
        )

    def test_hidden_mesh_window_receives_saved_maximized_flag_before_show(self):
        window = _detached_support_FakeDetachedWindow(visible=False)
        coordinator = self._coordinator_for_window(
            window,
            key=WorkspaceStateCoordinator._DETACHED_MESH,
            is_maximized=True,
        )
        coordinator._apply_saved_mesh_window_state(window)
        self.assertEqual(window.initial_states, [(b"geometry", True)])
        self.assertEqual(window.show_maximized_calls, 0)

    def test_untracked_mesh_window_state_is_not_applied(self):
        tracked = _detached_support_FakeDetachedWindow(visible=True)
        stale = _detached_support_FakeDetachedWindow(visible=True, maximized=True)
        coordinator = self._coordinator_for_window(
            tracked,
            key=WorkspaceStateCoordinator._DETACHED_MESH,
            is_maximized=True,
        )
        coordinator._apply_saved_mesh_window_state(stale)
        self.assertEqual(stale.restored_geometries, [])
        self.assertEqual(stale.initial_states, [])
        self.assertEqual(stale.show_maximized_calls, 0)
        self.assertEqual(coordinator._detached_restore_applied, {})

    def test_tracked_page_window_keeps_pre_show_geometry(self):
        window = _detached_support_FakeDetachedWindow(visible=True, maximized=True)
        coordinator = self._coordinator_for_window(window, is_maximized=False)
        coordinator._complete_detached_window_tracking(
            WorkspaceStateCoordinator._DETACHED_ANNOTATION,
            window,
        )
        self.assertEqual(window.initial_states, [])
        self.assertEqual(window.restored_geometries, [])
        self.assertEqual(window.show_normal_calls, 0)
        self.assertEqual(window.show_maximized_calls, 0)
        self.assertEqual(
            window.dropdown_sizes,
            {"annotation_page": [320, 360], "annotation_scale": [517, 413]},
        )
        self.assertEqual(
            coordinator._detached_restore_applied,
            {WorkspaceStateCoordinator._DETACHED_ANNOTATION: True},
        )

    def test_public_tracking_methods_schedule_detached_page_windows(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        scheduled = []
        coordinator._schedule_track_detached_window = scheduled.append
        coordinator.track_annotation_window()
        coordinator.track_view_window()
        self.assertEqual(
            scheduled,
            [
                WorkspaceStateCoordinator._DETACHED_ANNOTATION,
                WorkspaceStateCoordinator._DETACHED_VIEW,
            ],
        )

    def test_late_request_save_after_cleanup_is_ignored(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        timer = _detached_support_FakeWorkspaceSaveTimer(active=False)
        coordinator._cleaned_up = True
        coordinator._save_timer = timer
        coordinator.request_save()
        self.assertFalse(timer.started)

    def test_request_save_starts_debounce_timer_before_cleanup(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        timer = _detached_support_FakeWorkspaceSaveTimer(active=False)
        coordinator._cleaned_up = False
        coordinator._save_timer = timer
        coordinator.request_save("ignored", 3)
        self.assertTrue(timer.started)
        coordinator._save_timer = None
        coordinator.request_save()

    def test_late_detached_restore_after_cleanup_is_ignored(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._cleaned_up = True
        coordinator._takeoff_workspace_ready_restore_scheduled = True
        coordinator._restore_detached_page_windows_when_ready()
        self.assertTrue(coordinator._takeoff_workspace_ready_restore_scheduled)

    def test_late_initial_detached_restore_after_cleanup_is_ignored(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._cleaned_up = True
        coordinator._state = None
        coordinator._shell = None
        coordinator.restore_deferred_state()

    def test_initial_detached_restore_still_runs_before_cleanup(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._cleaned_up = False
        coordinator._state = WorkspaceState()
        coordinator._state.detached_windows.mesh_view.open = True
        coordinator._state.detached_windows.annotation_view.open = True
        coordinator._state.detached_windows.view_window.open = True
        calls = []
        coordinator._try_restore_mesh_window = lambda: calls.append("mesh")
        coordinator._try_restore_detached_page_windows = lambda: calls.append("pages")
        coordinator.restore_deferred_state()
        self.assertTrue(coordinator._pending_mesh_restore)
        self.assertTrue(coordinator._pending_annotation_restore)
        self.assertTrue(coordinator._pending_view_restore)
        self.assertEqual(calls, ["mesh", "pages"])

    def test_deferred_view_restore_requires_the_annotation_window_to_be_open(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._cleaned_up = False
        coordinator._state = WorkspaceState()
        coordinator._state.detached_windows.view_window.open = True
        coordinator._try_restore_mesh_window = lambda: None
        coordinator._try_restore_detached_page_windows = lambda: None
        coordinator.restore_deferred_state()
        self.assertFalse(coordinator._pending_mesh_restore)
        self.assertFalse(coordinator._pending_annotation_restore)
        self.assertFalse(coordinator._pending_view_restore)
        coordinator._state.detached_windows.annotation_view.open = True
        coordinator.restore_deferred_state()
        self.assertFalse(coordinator._pending_mesh_restore)
        self.assertTrue(coordinator._pending_annotation_restore)
        self.assertTrue(coordinator._pending_view_restore)

    def test_late_detached_tracking_after_cleanup_is_ignored(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._cleaned_up = True
        lookups = []
        coordinator._shell = SimpleNamespace(
            get_view_window=lambda: lookups.append("view") or object()
        )
        coordinator._tracked_detached_windows = {}
        coordinator._track_detached_window(WorkspaceStateCoordinator._DETACHED_VIEW)
        self.assertEqual(lookups, [])
        self.assertEqual(coordinator._tracked_detached_windows, {})

    def test_reset_to_defaults_persists_default_workspace_and_reapplies_state(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        timer = _detached_support_FakeWorkspaceSaveTimer(active=True)
        persisted = WorkspaceState()
        persisted.dialog_sizes["cover_sheet"] = [760, 560]
        persisted.saved_sidebars = SavedSidebars(column_width=410)
        model, repository = _detached_support__workspace_state_model(persisted)
        self.assertEqual(model.state.dialog_sizes, {"cover_sheet": [760, 560]})
        restored = []
        coordinator._save_timer = timer
        coordinator.workspace_state_model = model
        coordinator._state = WorkspaceState()
        coordinator._state.takeoff_workspace.active_view = "2d"
        coordinator._pending_mesh_restore = True
        coordinator._pending_annotation_restore = True
        coordinator._pending_view_restore = True
        coordinator._shell = SimpleNamespace(
            get_dock_hosts=lambda: {
                tab: SimpleNamespace(
                    reset_layout=lambda tab=tab: restored.append(f"reset {tab}")
                )
                for tab in ("projects", "takeoff")
            }
        )
        coordinator.restore_initial_state = lambda: restored.append("restore")
        coordinator.reset_to_defaults()
        self.assertTrue(timer.stopped)
        self.assertEqual(repository.saved_states, [WorkspaceState()])
        self.assertEqual(repository.load(), WorkspaceState())
        self.assertEqual(model.state, WorkspaceState())
        self.assertEqual(coordinator._state, WorkspaceState())
        self.assertFalse(coordinator._pending_mesh_restore)
        self.assertFalse(coordinator._pending_annotation_restore)
        self.assertFalse(coordinator._pending_view_restore)
        self.assertEqual(restored, ["reset projects", "reset takeoff", "restore"])

    def test_untracking_detached_window_releases_filters_and_callbacks(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        window = _detached_support_TrackableDetachedWindow()

        def callback(*_args):
            return None

        key = WorkspaceStateCoordinator._DETACHED_ANNOTATION
        coordinator._tracked_detached_destroy_callbacks = {key: callback}
        window.installEventFilter(coordinator)
        window.dropdown_size_changed.connect(coordinator._on_dropdown_size_changed)
        window.destroyed.connect(callback)
        coordinator._untrack_detached_window(key, window)
        self.assertEqual(window.installed_filters, [])
        self.assertEqual(
            window.dropdown_size_changed.disconnected,
            [coordinator._on_dropdown_size_changed],
        )
        self.assertEqual(window.destroyed.disconnected, [callback])
        self.assertEqual(coordinator._tracked_detached_destroy_callbacks, {})

    def test_untracking_mesh_window_leaves_dropdown_signal_connected(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        window = _detached_support_TrackableDetachedWindow()

        def callback(*_args):
            return None

        key = WorkspaceStateCoordinator._DETACHED_MESH
        coordinator._tracked_detached_destroy_callbacks = {key: callback}
        window.installEventFilter(coordinator)
        coordinator._untrack_detached_window(key, window)
        self.assertEqual(window.installed_filters, [])
        self.assertEqual(window.dropdown_size_changed.disconnected, [])
        self.assertEqual(window.destroyed.disconnected, [callback])

    def test_untracking_deleted_window_still_releases_destroy_callback(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        window = _detached_support_TrackableDetachedWindow()

        def callback(*_args):
            return None

        key = WorkspaceStateCoordinator._DETACHED_VIEW

        def removeEventFilter(_filter):
            raise _wrapped_c_object_deleted()

        window.removeEventFilter = removeEventFilter
        coordinator._tracked_detached_destroy_callbacks = {key: callback}
        coordinator._untrack_detached_window(key, window)
        self.assertEqual(
            window.dropdown_size_changed.disconnected,
            [coordinator._on_dropdown_size_changed],
        )
        self.assertEqual(window.destroyed.disconnected, [callback])
        self.assertEqual(coordinator._tracked_detached_destroy_callbacks, {})

    def test_detached_dropdown_resize_caches_sizes_before_debounced_save(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        timer = _detached_support_FakeWorkspaceSaveTimer(active=False)
        coordinator._cleaned_up = False
        coordinator._save_timer = timer
        coordinator._state = WorkspaceState()
        coordinator._state.takeoff_workspace.dropdown_popup_sizes = {
            "annotation_page": [320, 360]
        }
        coordinator._shell = SimpleNamespace(
            get_takeoff_dropdown_popup_sizes=lambda: {
                "annotation_page": [0, 360],
                "annotation_named_views": [640, 420],
                "annotation_scale": [517, 413],
                "view_page": [700, 500],
                "view_named_views": [710, 510],
                "unknown_popup": [900, 900],
            }
        )
        coordinator._on_dropdown_size_changed()
        self.assertTrue(timer.started)
        self.assertEqual(
            coordinator._state.takeoff_workspace.dropdown_popup_sizes,
            {
                "annotation_page": [320, 360],
                "annotation_named_views": [640, 420],
                "annotation_scale": [517, 413],
                "view_page": [700, 500],
                "view_named_views": [710, 510],
            },
        )

    def test_late_dropdown_resize_after_cleanup_is_ignored(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        timer = _detached_support_FakeWorkspaceSaveTimer(active=False)
        coordinator._cleaned_up = True
        coordinator._save_timer = timer
        coordinator._state = None
        coordinator._shell = None
        coordinator._on_dropdown_size_changed()
        self.assertFalse(timer.started)

    def test_detached_dropdown_sizes_survive_closed_window_state_capture(self):
        class CaptureShell:
            def get_dock_hosts(self):
                return {}

            def __init__(self):
                self.dropdown_sizes = {"main_page": [220, 330]}

            def saveGeometry(self):
                return QtCore.QByteArray(b"main-geometry")

            def saveState(self, _version):
                return QtCore.QByteArray(b"main-state")

            def isMaximized(self):
                return False

            def is_status_bar_visible(self):
                return True

            def get_project_expanded_node_keys(self):
                return []

            def is_project_group_by_job_status(self):
                return False

            def get_project_selected_node(self):
                return None

            def get_active_takeoff_view(self):
                return "2d"

            def is_takeoff_2d_tab_visible(self):
                return True

            def is_takeoff_3d_tab_visible(self):
                return True

            def get_workspace_toolbar_visibility_state(self):
                return {}

            def get_takeoff_dropdown_popup_sizes(self):
                return dict(self.dropdown_sizes)

            def get_annotation_styles_by_tool(self):
                return {}

            def is_conditions_group_by_type_enabled(self):
                return True

            def get_summary_grouping(self):
                return ConditionSummaryGrouping(by_type=True, by_area=True)

            def get_mesh_window(self):
                return None

            def get_annotation_window(self):
                return None

            def get_view_window(self):
                return None

        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        coordinator._shell = CaptureShell()
        coordinator._state = WorkspaceState()
        coordinator._pending_mesh_restore = False
        coordinator._pending_annotation_restore = False
        coordinator._pending_view_restore = False
        coordinator._state.takeoff_workspace.dropdown_popup_sizes = {
            "annotation_page": [640, 420],
            "annotation_named_views": [650, 430],
            "view_page": [700, 500],
            "view_named_views": [710, 510],
        }
        coordinator.workspace_state_model, _repository = (
            _detached_support__workspace_state_model(coordinator._state)
        )
        captured = coordinator._capture_current_state()
        self.assertEqual(
            captured.takeoff_workspace.dropdown_popup_sizes,
            {
                "annotation_page": [640, 420],
                "annotation_named_views": [650, 430],
                "view_page": [700, 500],
                "view_named_views": [710, 510],
                "main_page": [220, 330],
            },
        )

    def test_tracked_window_destroy_drops_matching_reference(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        key = WorkspaceStateCoordinator._DETACHED_VIEW
        window = _detached_support_TrackableDetachedWindow()
        coordinator._tracked_detached_windows = {key: window}
        coordinator._tracked_detached_destroy_callbacks = {key: lambda *_args: None}
        coordinator._detached_restore_applied = {key: True}
        coordinator._save_timer = None
        coordinator._cleaned_up = False
        coordinator._on_tracked_window_destroyed(key, window)
        self.assertEqual(coordinator._tracked_detached_windows, {})
        self.assertEqual(coordinator._tracked_detached_destroy_callbacks, {})
        self.assertEqual(coordinator._detached_restore_applied, {})

    def test_stale_window_destroy_keeps_replacement_tracking(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        key = WorkspaceStateCoordinator._DETACHED_VIEW
        stale_window = _detached_support_TrackableDetachedWindow()
        replacement_window = _detached_support_TrackableDetachedWindow()

        def callback(*_args):
            return None

        coordinator._tracked_detached_windows = {key: replacement_window}
        coordinator._tracked_detached_destroy_callbacks = {key: callback}
        coordinator._detached_restore_applied = {key: True}
        coordinator._save_timer = None
        coordinator._cleaned_up = False
        coordinator._on_tracked_window_destroyed(key, stale_window)
        self.assertIs(coordinator._tracked_detached_windows[key], replacement_window)
        self.assertIs(coordinator._tracked_detached_destroy_callbacks[key], callback)
        self.assertTrue(coordinator._detached_restore_applied[key])


class WorkspaceStateMeshRestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        cls.app.processEvents()

    def _mesh_restore_coordinator(self, *, pending=True, takeoff_tab=True, opens=True):
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        opened = []

        def set_mesh_window_visible(visible):
            opened.append(visible)
            if opens:
                window.show()

        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        QtCore.QObject.__init__(coordinator)
        self.addCleanup(coordinator.deleteLater)
        coordinator._cleaned_up = False
        coordinator._host_window = None
        coordinator._tracked_toolbars = ()
        coordinator._tracked_detached_windows = {}
        coordinator._tracked_detached_destroy_callbacks = {}
        coordinator._detached_restore_applied = {}
        coordinator._save_timer = _detached_support_FakeWorkspaceSaveTimer(active=False)
        coordinator._state = WorkspaceState()
        coordinator._pending_mesh_restore = pending
        coordinator._shell = SimpleNamespace(
            is_takeoff_tab_active=lambda: takeoff_tab,
            set_mesh_window_visible=set_mesh_window_visible,
            get_mesh_window=lambda: window if opened and opens else None,
        )
        self.addCleanup(coordinator._clear_tracked_detached_windows)
        return coordinator, window, opened

    def test_restored_mesh_window_saves_its_later_size(self):
        coordinator, window, opened = self._mesh_restore_coordinator()
        coordinator._try_restore_mesh_window()
        coordinator._try_restore_mesh_window()
        self.assertEqual(opened, [True])
        self.assertFalse(coordinator._pending_mesh_restore)
        for _ in range(3):
            self.app.processEvents()
        coordinator._save_timer.started = False
        window.resize(431, 287)
        self.app.processEvents()
        self.assertTrue(coordinator._save_timer.started)
        self.assertEqual(
            coordinator._state.detached_windows.mesh_view.geometry_b64,
            coordinator._encode_byte_array(window.saveGeometry()),
        )

    def test_mesh_window_auto_restore_waits_until_it_can_open(self):
        for label, options, expected_opened in (
            ("not pending", {"pending": False}, []),
            ("other tab", {"takeoff_tab": False}, []),
            ("window not created", {"opens": False}, [True]),
        ):
            with self.subTest(label):
                coordinator, _window, opened = self._mesh_restore_coordinator(**options)
                coordinator._try_restore_mesh_window()
                self.app.processEvents()
                self.assertEqual(opened, expected_opened)
                self.assertEqual(
                    coordinator._pending_mesh_restore, options.get("pending", True)
                )
                self.assertEqual(coordinator._tracked_detached_windows, {})


class WorkspaceStateDropdownMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        cls.app.processEvents()

    def test_main_and_annotation_scale_popup_sizes_persist_independently(self):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        merged = coordinator._merge_dropdown_popup_sizes(
            {"main_scale": [320, 360], "annotation_scale": [420, 380]},
            {"annotation_scale": [517, 413]},
        )
        self.assertEqual(
            merged,
            {"main_scale": [320, 360], "annotation_scale": [517, 413]},
        )

    def test_popup_size_merge_drops_unknown_invalid_and_extra_values_without_mutation(
        self,
    ):
        coordinator = WorkspaceStateCoordinator.__new__(WorkspaceStateCoordinator)
        previous = {
            "main_page": [220, 330],
            "view_page": [700],
            "unknown_popup": [10, 10],
        }
        current = {
            "main_page": [0, 400],
            "main_area": [300, -1],
            "annotation_page": [640, 420, 99],
            "view_named_views": [710, 510],
            "unknown_popup": [900, 900],
        }
        merged = coordinator._merge_dropdown_popup_sizes(previous, current)
        self.assertEqual(
            merged,
            {
                "main_page": [220, 330],
                "annotation_page": [640, 420],
                "view_named_views": [710, 510],
            },
        )
        self.assertEqual(
            previous,
            {"main_page": [220, 330], "view_page": [700], "unknown_popup": [10, 10]},
        )
        self.assertIsNot(merged["main_page"], previous["main_page"])
        self.assertEqual(coordinator._merge_dropdown_popup_sizes(None, None), {})
