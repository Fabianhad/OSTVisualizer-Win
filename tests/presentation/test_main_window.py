from __future__ import annotations

import contextlib
import gc
import importlib
import json
import logging
import logging as _a3_logging
import os
import sys
import tempfile
import tempfile as _a3_tempfile
import threading
import unittest
from contextlib import ExitStack as _A3ExitStack
from dataclasses import asdict
from pathlib import Path, Path as _A3Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtGui import QAction as _A3QAction
from shiboken6 import delete, delete as _a3_delete, isValid as _a3_is_valid

from ost_visualizer.application.dtos.ai_takeoff_dtos import AI_TAKEOFF_COMMANDS
from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationShutdownState,
    MutationOutcomeStatus,
)
from ost_visualizer.application.dtos.detached_view_navigation import (
    DetachedViewNavigationSource,
)
from ost_visualizer.application.dtos.file_import_args import (
    RejectedProjectFileArg as _A3Rejected,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ost_visualizer.application.services.base_write_service import BaseWriteService
from ost_visualizer.application.services.file_loading_service import FileLoadingService
from ost_visualizer.application.services.project_operations_service import (
    ProjectOperationsService,
)
from ost_visualizer.application.use_cases.project import (
    import_project_files_from_args_use_case as import_args_use_case,
)
from ost_visualizer.application.use_cases.project.condition_summary_service import (
    ConditionSummaryService,
)
from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.entities.annotation import (
    ANNOTATION_TYPE_DIMENSION as _A3_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT as _A3_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK as _A3_HOTLINK,
    ANNOTATION_TYPE_TEXT as _A3_TEXT,
)
from ost_visualizer.domain.entities.annotation_style import (
    AnnotationStyle as _A3AnnotationStyle,
)
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config, Config as _A3Config
from ost_visualizer.domain.entities.cover_sheet import JobStatus
from ost_visualizer.domain.entities.font_definition import (
    FontDefinition as _A3FontDefinition,
)
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyBidInfo as _A3HierarchyBidInfo,
    HierarchyData,
    HierarchyData as _A3HierarchyData,
    HierarchyFileEntry,
    HierarchyFileEntry as _A3HierarchyFileEntry,
    HierarchyProjectInfo,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.project_constants import (
    DELETED_BIDS_PROJECT_NAME,
    DELETED_BIDS_PROJECT_UID,
    DELETED_BIDS_PROJECT_UID as _A3_DELETED_UID,
)
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.entities.workspace_state import (
    WORKSPACE_ACTIVE_VIEW_2D,
    WORKSPACE_ACTIVE_VIEW_3D,
)
from ost_visualizer.domain.services.uom_service import CALC_COUNT, UOM_EACH
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.logging.logger_factory import (
    LoggerFactory as _A3LoggerFactory,
)
from ost_visualizer.infrastructure.persistence.ai_takeoff_audit_log import (
    AiTakeoffAuditLog,
)
from ost_visualizer.presentation import main_window as main_window_module
from ost_visualizer.presentation.actions.action_ids import (
    ACTION_ANNOTATION_WINDOW,
    ACTION_BACKOUT_MODE,
    ACTION_CONDITIONS_SIDEBAR,
    ACTION_COPY,
    ACTION_CUT,
    ACTION_DELETE,
    ACTION_DUPLICATE,
    ACTION_LAYERS_SIDEBAR,
    ACTION_NEW_DATABASE,
    ACTION_NEW_FOLDER,
    ACTION_NEW_PROJECT,
    ACTION_NEXT_PAGE,
    ACTION_OPEN_FILES,
    ACTION_PAN_SIDEBAR,
    ACTION_PASTE,
    ACTION_PREVIOUS_PAGE,
    ACTION_REDO,
    ACTION_RESET_VIEW,
    ACTION_SELECT_ALL,
    ACTION_STATUS_BAR,
    ACTION_UNDO,
    ACTION_ZOOM_IN,
    ACTION_ZOOM_OUT,
)
from ost_visualizer.presentation.components.condition_summary import ConditionSummaryTab
from ost_visualizer.presentation.components.dock_host import DockHost
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.config import (
    NO_MARGINS,
    NO_SPACING,
    TAB_INDEX_PROJECTS,
    TAB_INDEX_SUMMARY,
    TAB_INDEX_TAKEOFF,
)
from ost_visualizer.presentation.configurators.window_configurator import (
    WindowConfigurator as _A3WindowConfigurator,
)
from ost_visualizer.presentation.coordinators.license_ui_coordinator import (
    LicenseUICoordinator as _A3LicenseUICoordinator,
)
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.coordinators.workspace_state_coordinator import (
    WorkspaceStateCoordinator as _A3WorkspaceStateCoordinator,
)
from ost_visualizer.presentation.handlers.cover_sheet_handler import (
    CoverSheetHandler as _A3CoverSheetHandler,
)
from ost_visualizer.presentation.handlers.export_handler import ExportHandler
from ost_visualizer.presentation.handlers.plan_view_action_handler import (
    PlanViewActionHandler as _A3PlanViewActionHandler,
)
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.managers.app_config_presentation_manager import (
    AppConfigPresentationManager as _A3AppConfigPresentationManager,
)
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from ost_visualizer.presentation.managers.ui_access_manager import Feature
from ost_visualizer.presentation.managers.ui_state_manager import UIStateManager
from ost_visualizer.presentation.managers.waiting_changes_close_guard import (
    WaitingChangesCloseGuard,
)
from ost_visualizer.presentation.services.ai_sidecar_rebind_prompt import (
    AiSidecarRebindPrompt as _A3AiSidecarRebindPrompt,
)
from ost_visualizer.presentation.services.ai_takeoff_bridge import (
    TakeoffCommandBridge as _A3TakeoffCommandBridge,
)
from ost_visualizer.presentation.services.bid_clipboard_service import (
    BidClipboardService as _A3BidClipboardService,
)
from ost_visualizer.presentation.services.mcp_context_bridge import (
    McpContextBridge as _A3McpContextBridge,
)
from ost_visualizer.presentation.services.undo_redo_service import UndoRedoService
from ost_visualizer.presentation.texts import (
    ACTION_ALIGN_OVERLAY_IMAGE_LABEL,
    ACTION_MOVE_OVERLAY_IMAGE_LABEL,
    ACTION_RESET_OVERLAY_IMAGE_LABEL,
    COMPONENT_BUILDER_ACTION_BACKOUT_MODE,
    MAIN_TOOLBAR_LABEL,
    MAIN_WINDOW_ACTION_SELECT_ALL,
    MAIN_WINDOW_ACTION_STATUS_BAR,
    MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT,
    MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED,
    MAIN_WINDOW_MESSAGE_FAILED_TO_CREATE_THE_DATABASE,
    MAIN_WINDOW_MESSAGE_SUCCESSFULLY_IMPORTED_PROJECT_FILES_INTO_THE,
    MAIN_WINDOW_TITLE,
    MAIN_WINDOW_TITLE_ERROR,
    MAIN_WINDOW_TITLE_IMPORT_COMPLETE,
    MAIN_WINDOW_TITLE_IMPORT_ERROR,
    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
    MAIN_WINDOW_TITLE_SQL_COLLABORATION,
    OVERLAY_TOOLBAR_LABEL,
    PROGRESS_DIALOG_LABEL_DATABASE_SETUP,
    PROGRESS_DIALOG_LABEL_IMPORTING,
    SHOW_TOOLBARS_MENU_TITLE,
    TAKEOFF_TOOLS_TOOLBAR_LABEL,
    VIEW_TOOLBAR_LABEL,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED_YET,
)
from ost_visualizer.presentation.utils.dock_items import (
    DOCK_TAB_TAKEOFF,
    DOCK_TOOLBARS,
    TAKEOFF_STRIP_TOOLBARS,
)
from ost_visualizer.presentation.utils.messagebox import application_shutting_down
from ost_visualizer.presentation.utils.persistent_header import (
    PersistentHeaderController,
)
from ost_visualizer.presentation.utils.plan_tool_registry import (
    PLAN_ANNOTATION_TOOL_SPECS,
    PLAN_TOOL_ACTION_KEYS,
)
from ost_visualizer.presentation.windows.components.window import DetachedPageViewWindow
from ost_visualizer.shared.texts import (
    LOAD_FILE_USE_CASE_MESSAGE_FAILED_TO_LOAD_FILE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED,
)
from tests.application.services import (
    test_sql_collaboration_coordinator as sql_coordinator,
)
from tests.helpers.app_composition import compose_isolated_application
from tests.helpers.call_recorder import bound_call_options
from tests.helpers.startup_import import (
    FakeProjectView as _startup_import_FakeProjectView,
    FakeStartupProgressDialog as _startup_import_FakeStartupProgressDialog,
    FakeTimerQueue as _startup_import_FakeTimerQueue,
    _project_file_args as _startup_import__project_file_args,
    _startup_import_window as _startup_import__startup_import_window,
)
from tests.helpers.workspace_state import make_workspace_state_model
from tests.presentation.dialogs.options.preference_support import (
    SNAP_PREF_UPDATE as _preferences_support_SNAP_PREF_UPDATE,
    FakeConfigRepository as _preferences_support_FakeConfigRepository,
    _app as _preferences_support__app,
)
from tests.presentation.managers.deferred_persistence_support import (
    FakeCloseEvent,
    FakeProjectWriteService,
    _workspace_service,
)
from tests.presentation.utils.dialog_lifecycle_support import (
    FakeProgressDialog as _dialog_lifecycle_support_FakeProgressDialog,
    _app as _dialog_lifecycle_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import getpass
import re

from ost_visualizer.application.dtos.ai_takeoff_audit_dtos import hash_arguments
from ost_visualizer.domain.entities.area import UNASSIGNED_AREA_UID
from ost_visualizer.domain.entities.workspace_state import (
    WorkspaceState,
)
from ost_visualizer.presentation import texts
from tests.presentation.coordinators.workspace_restore_support import (
    FakeCheckAction as _detached_support_FakeCheckAction,
    _encoded_geometry as _detached_support__encoded_geometry,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
TEST_DB_NAME = "OST Projects.mdb"
TEST_DB_PATH = rf"C:\jobs\{TEST_DB_NAME}"
TEST_BID_UID = "bid-24"
TEST_BID_NO = 24
TEST_BID_NAME = "26-040 Dulles Plaza, VA"


def _update_server_down() -> RuntimeError:
    return RuntimeError("update server down")


def _dialog_failed() -> RuntimeError:
    return RuntimeError("dialog failed")


def _import_boom() -> RuntimeError:
    return RuntimeError("import boom")


def _container_failed(name) -> RuntimeError:
    return RuntimeError(f"container failed for {name}")


def _interpreter_leaving() -> SystemExit:
    return SystemExit("interpreter leaving")


def _cleaned_visualization_service_was_reused() -> AssertionError:
    return AssertionError("Cleaned visualization service was reused")


def _failed(name) -> RuntimeError:
    return RuntimeError(f"{name} failed")


def _last_page_add_path() -> AssertionError:
    return AssertionError("Last-page add path should not call go_next")


def _sql_job_statuses() -> AssertionError:
    return AssertionError("SQL job statuses must not be read on the Qt thread")


def _exec_failed() -> RuntimeError:
    return RuntimeError("exec failed")


def _internal_c_object_already_deleted() -> RuntimeError:
    return RuntimeError("Internal C++ object already deleted.")


def _database_title(database_name=TEST_DB_NAME):
    return f"{database_name} - {MAIN_WINDOW_TITLE}"


def _bid_title(bid_label, database_name=TEST_DB_NAME):
    return f"{bid_label}; {_database_title(database_name)}"


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _strict_service(expected_name, service):
    """get_service double that serves exactly one registered name."""

    def get_service(name):
        if name != expected_name:
            raise KeyError(name)
        return service

    return get_service


def _attach_summary_header(tab):
    controller = PersistentHeaderController(
        tab.tree,
        "condition_summary_test",
        tab.column_keys,
        make_workspace_state_model(),
        sorting=True,
        movable=True,
        default_sort_column="name",
    )
    tab.columns_about_to_change.connect(controller.begin_columns_update)
    tab.columns_changed.connect(controller.end_columns_update)
    return controller


class MainWindowSummaryActionTests(unittest.TestCase):
    def setUp(self):
        _app()
        self.service = ConditionSummaryService()
        self.condition = Condition(
            uid="c1",
            name="Fdn1",
            condition_type=Condition.TYPE_COUNT,
            height=24.0,
            color_fill=0x336699,
            cdn_type_uid="t1",
            cdn_type_name="AB - Spread Interior FTG",
            uom1=UOM_EACH,
            calc_type1=CALC_COUNT,
            ref_no=1,
        )
        self.conditions = {"c1": self.condition}
        self.pages = [Page(uid="p1", name="S-100.pdf", sequence=1)]
        self.areas = [
            BidArea(uid="a1", bid_uid="b1", parent_uid="", name="L-0 FDN", sequence=1),
            BidArea(uid="a2", bid_uid="b1", parent_uid="", name="L-2 FDN", sequence=2),
        ]
        self.takeoffs = [
            Takeoff(uid="tk1", condition_uid="c1", page_uid="p1", area_uid="a1"),
            Takeoff(uid="tk2", condition_uid="c1", page_uid="p1", area_uid="a2"),
        ]
        self.tab = ConditionSummaryTab(
            None,
            uom_label_fn=lambda code: "EA" if code == UOM_EACH else "",
            copy_allowed_fn=lambda: True,
            delete_allowed_fn=lambda: True,
        )
        self.header_controller = _attach_summary_header(self.tab)

    def tearDown(self):
        self.tab.deleteLater()

    def test_main_window_summary_delete_routes_to_summary_tab(self):
        calls = []
        window = MainWindow.__new__(MainWindow)
        window._handle_inline_text_shortcut = lambda _action: False
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_SUMMARY)
        window._condition_summary_tab = SimpleNamespace(
            delete_current_row=lambda: calls.append("summary-delete")
        )
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda feature: feature == Feature.DELETE_CONDITION
        )
        window.project_view = SimpleNamespace(
            get_delete_replacement_selection_state=lambda: (_ for _ in ()).throw(
                AssertionError("project tree delete should not run")
            )
        )
        window.handlers = SimpleNamespace(
            delete=SimpleNamespace(
                delete_selected=lambda *_args: (_ for _ in ()).throw(
                    AssertionError("bid delete should not run")
                )
            )
        )
        MainWindow._delete_selected(window)
        self.assertEqual(calls, ["summary-delete"])

    def test_main_window_summary_delete_is_blocked_without_delete_condition_access(
        self,
    ):
        window = MainWindow.__new__(MainWindow)
        window._handle_inline_text_shortcut = lambda _action: False
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_SUMMARY)
        window._condition_summary_tab = SimpleNamespace(
            delete_current_row=lambda: self.fail("Denied access must not delete")
        )
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda feature: feature != Feature.DELETE_CONDITION
        )
        window.handlers = SimpleNamespace(
            delete=SimpleNamespace(
                delete_selected=lambda *_args: self.fail("bid delete should not run")
            )
        )
        MainWindow._delete_selected(window)

    def test_main_window_summary_paste_does_nothing(self):
        window = MainWindow.__new__(MainWindow)
        window._handle_inline_text_shortcut = lambda _action: False
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_SUMMARY)
        window.plan_view = SimpleNamespace(
            paste_clipboard=lambda: self.fail("plan paste must not run on Summary")
        )
        MainWindow._paste_clipboard(window)

    def test_main_window_inline_text_shortcut_consumes_delete_copy_and_paste(self):
        window = MainWindow.__new__(MainWindow)
        window._handle_inline_text_shortcut = lambda _action: True
        window.tab_widget = SimpleNamespace(
            currentIndex=lambda: self.fail("a consumed shortcut must not route tabs")
        )
        MainWindow._delete_selected(window)
        MainWindow._copy_selected(window)
        MainWindow._paste_clipboard(window)

    def test_main_window_summary_copy_routes_to_summary_tab(self):
        calls = []
        window = MainWindow.__new__(MainWindow)
        window._handle_inline_text_shortcut = lambda _action: False
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_SUMMARY)
        window._condition_summary_tab = SimpleNamespace(
            copy_current_row=lambda: calls.append("summary-copy")
        )
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda _feature: (_ for _ in ()).throw(
                AssertionError("bid copy should not be queried")
            )
        )
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_refs=lambda: (_ for _ in ()).throw(
                AssertionError("project selection should not be read")
            )
        )
        window._bid_clipboard = SimpleNamespace(
            copy=lambda *_args: (_ for _ in ()).throw(
                AssertionError("bid clipboard should not be used")
            )
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(refresh_toolbar=lambda: None)
        )
        MainWindow._copy_selected(window)
        self.assertEqual(calls, ["summary-copy"])

    def test_main_window_plan_paste_delegates_without_broad_edit_gate(self):
        calls = []
        window = MainWindow.__new__(MainWindow)
        window._handle_inline_text_shortcut = lambda _action: False
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_TAKEOFF)
        window.plan_view = SimpleNamespace(
            paste_clipboard=lambda: calls.append("plan-paste")
        )
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda _feature: (_ for _ in ()).throw(
                AssertionError("plan paste must use its content-specific predicate")
            )
        )
        window._plan_view_handler = SimpleNamespace(
            can_paste_to_current_bid=lambda: (_ for _ in ()).throw(
                AssertionError("the plan view owns paste availability")
            )
        )
        MainWindow._paste_clipboard(window)
        self.assertEqual(calls, ["plan-paste"])


def _abandonable_collaboration(name):
    services = {
        "sql_collaboration_coordinator": SimpleNamespace(
            abandon_close_drain=lambda: None
        )
    }
    return services[name]


class MainWindowDeferredShutdownTests(unittest.TestCase):
    def setUp(self):
        # These partial MainWindow fixtures do not construct detached managers.
        for name, result in (("_detached_plan_windows", ()), ("get_mesh_window", None)):
            patcher = patch.object(MainWindow, name, return_value=result)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_tentative_shutdown_hides_owned_windows_and_abort_restores_visibility(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        window.showEvent = lambda event: QtWidgets.QMainWindow.showEvent(window, event)
        plan, mesh, hidden_plan = [QtWidgets.QWidget() for _ in range(3)]
        for widget in (window, plan, mesh, hidden_plan):
            self.addCleanup(widget.deleteLater)
        window.handlers = SimpleNamespace(
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
        )
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._shutdown_deferred_callbacks = {}
        window._begin_application_shutdown = lambda: None
        window._detached_plan_windows = lambda: (plan, hidden_plan)
        window.get_mesh_window = lambda: mesh
        for widget in (window, plan, mesh):
            widget.show()
        app.processEvents()
        scheduled = []
        with patch.object(
            QtCore.QTimer, "singleShot", side_effect=lambda _, fn: scheduled.append(fn)
        ):
            window.close()
            self.assertTrue(window._collaboration_shutdown_pending)
            self.assertEqual(len(scheduled), 1)
            self.assertFalse(window.isVisible())
            self.assertFalse(plan.isVisible())
            self.assertFalse(mesh.isVisible())
            self.assertIs(window.get_mesh_window(), mesh)
            self.assertEqual(window._detached_plan_windows(), (plan, hidden_plan))
            window._collaboration_shutdown_pending = False
            window.show()
            window._resume_shutdown_deferred_callbacks()
            self.assertTrue(plan.isVisible())
            self.assertTrue(mesh.isVisible())
            self.assertFalse(hidden_plan.isVisible())
            window.close()
            window.get_mesh_window = lambda: None
            window._collaboration_shutdown_pending = False
            window.show()
            window._resume_shutdown_deferred_callbacks()
            self.assertTrue(plan.isVisible())
            self.assertFalse(mesh.isVisible())
        for widget in (window, plan, mesh):
            widget.hide()

    @staticmethod
    def _guarded_shutdown_callback(window, key, calls):
        def callback():
            if MainWindow._defer_during_application_shutdown(window, key, callback):
                return
            calls.append(key)

        return callback

    def test_the_shutdown_probe_reports_a_pending_or_terminal_close(self):
        window = MainWindow.__new__(MainWindow)
        states = (
            ((False, False, False), False),
            ((True, False, False), True),
            ((False, True, False), True),
            ((False, False, True), True),
        )
        for (pending, complete, finalized), expected in states:
            with self.subTest(pending=pending, complete=complete, finalized=finalized):
                window._collaboration_shutdown_pending = pending
                window._collaboration_shutdown_complete = complete
                window._application_shutdown_finalized = finalized
                self.assertIs(window._application_shutdown_in_progress(), expected)

    def test_callbacks_crossing_repeated_tentative_shutdown_run_once_in_order(self):
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._shutdown_deferred_callbacks = {}
        calls = []
        callbacks = [
            self._guarded_shutdown_callback(window, key, calls)
            for key in ("first", "second", "third")
        ]
        for callback in callbacks:
            callback()
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda _delay, callback: scheduled.append(callback),
        ):
            window._collaboration_shutdown_pending = False
            MainWindow._resume_shutdown_deferred_callbacks(window)
            window._collaboration_shutdown_pending = True
            while scheduled:
                scheduled.pop(0)()
            self.assertEqual(calls, [])
            window._collaboration_shutdown_pending = False
            MainWindow._resume_shutdown_deferred_callbacks(window)
            while scheduled:
                scheduled.pop(0)()
            self.assertEqual(calls, ["first", "second", "third"])
            self.assertEqual(window._shutdown_deferred_callbacks, {})
            MainWindow._resume_shutdown_deferred_callbacks(window)
            self.assertEqual(scheduled, [])
        self.assertEqual(calls, ["first", "second", "third"])

    def test_callbacks_crossing_repeated_tentative_shutdown_stay_discarded(self):
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._shutdown_deferred_callbacks = {}
        calls = []
        callback = self._guarded_shutdown_callback(window, "work", calls)
        callback()
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda _delay, queued: scheduled.append(queued),
        ):
            window._collaboration_shutdown_pending = False
            MainWindow._resume_shutdown_deferred_callbacks(window)
            window._collaboration_shutdown_pending = True
            scheduled.pop(0)()
            window._collaboration_shutdown_complete = True
            self.assertEqual(list(window._shutdown_deferred_callbacks), ["work"])
            MainWindow._discard_shutdown_deferred_callbacks(window)
            self.assertEqual(window._shutdown_deferred_callbacks, {})
            window._collaboration_shutdown_pending = False
            MainWindow._resume_shutdown_deferred_callbacks(window)
            while scheduled:
                scheduled.pop(0)()
        self.assertEqual(calls, [])

    def test_update_check_completion_before_shutdown_emits(self):
        emitted = []
        window = SimpleNamespace(
            _update_service=SimpleNamespace(
                check_for_updates=lambda: (True, {"version": "2.0"})
            ),
            _collaboration_shutdown_pending=False,
            _collaboration_shutdown_complete=False,
            _application_shutdown_finalized=False,
            _shutdown_deferred_callbacks={},
            update_dialog_requested=SimpleNamespace(emit=emitted.append),
        )
        window._application_shutdown_terminal = lambda: (
            MainWindow._application_shutdown_terminal(window)
        )
        window._defer_during_application_shutdown = lambda key, callback: (
            MainWindow._defer_during_application_shutdown(window, key, callback)
        )
        window._check_for_updates = lambda: MainWindow._check_for_updates(window)
        started = []
        thread = SimpleNamespace(start=lambda: started.append(True))
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread",
            return_value=thread,
        ) as thread_factory:
            MainWindow._check_for_updates(window)
        self.assertEqual(started, [True])
        self.assertTrue(thread_factory.call_args.kwargs["daemon"])
        self.assertEqual(emitted, [])
        thread_factory.call_args.kwargs["target"]()
        self.assertEqual(emitted, [{"version": "2.0"}])

    def _update_check_window(self, check_for_updates):
        # The worker body swallows exceptions, so a ``self.fail`` raised from the
        # emit hook would be logged and lost; record emissions and assert on them.
        emitted = []

        def emit(info):
            return emitted.append(info)

        window = SimpleNamespace(
            emitted=emitted,
            _update_service=SimpleNamespace(check_for_updates=check_for_updates),
            _collaboration_shutdown_pending=False,
            _collaboration_shutdown_complete=False,
            _application_shutdown_finalized=False,
            _shutdown_deferred_callbacks={},
            update_dialog_requested=SimpleNamespace(emit=emit),
        )
        window._application_shutdown_terminal = lambda: (
            MainWindow._application_shutdown_terminal(window)
        )
        window._defer_during_application_shutdown = lambda key, callback: (
            MainWindow._defer_during_application_shutdown(window, key, callback)
        )
        window._check_for_updates = lambda: MainWindow._check_for_updates(window)
        return window

    def test_update_check_without_available_update_does_not_emit(self):
        for result in ((False, {"version": "2.0"}), (True, None), (True, {})):
            with self.subTest(result=result):
                window = self._update_check_window(lambda result=result: result)
                with patch(
                    "ost_visualizer.presentation.main_window.threading.Thread"
                ) as thread_factory:
                    MainWindow._check_for_updates(window)
                with self.assertNoLogs(
                    "ost_visualizer.presentation.main_window", level="ERROR"
                ):
                    thread_factory.call_args.kwargs["target"]()
                self.assertEqual(window.emitted, [])

    def test_update_check_failure_is_logged_and_not_raised(self):
        def explode():
            raise _update_server_down()

        window = self._update_check_window(explode)
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread"
        ) as thread_factory:
            MainWindow._check_for_updates(window)
        with self.assertLogs(
            "ost_visualizer.presentation.main_window", level="ERROR"
        ) as captured:
            thread_factory.call_args.kwargs["target"]()
        self.assertIn("update server down", captured.output[0])

    def test_update_check_without_service_starts_no_thread(self):
        window = self._update_check_window(lambda: (True, {"version": "2.0"}))
        window._update_service = None
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread"
        ) as thread_factory:
            MainWindow._check_for_updates(window)
        thread_factory.assert_not_called()

    def test_update_check_requested_during_tentative_shutdown_is_queued_not_started(
        self,
    ):
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._shutdown_deferred_callbacks = {}
        window._update_service = SimpleNamespace(
            check_for_updates=lambda: self.fail("must not check during shutdown")
        )
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread"
        ) as thread_factory:
            MainWindow._check_for_updates(window)
        thread_factory.assert_not_called()
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["check_for_updates"]
        )

    def test_update_check_completion_after_shutdown_does_not_emit(self):
        emitted = []
        window = SimpleNamespace(
            _update_service=SimpleNamespace(
                check_for_updates=lambda: (True, {"version": "2.0"})
            ),
            _collaboration_shutdown_pending=False,
            _collaboration_shutdown_complete=False,
            _application_shutdown_finalized=False,
            _shutdown_deferred_callbacks={},
            update_dialog_requested=SimpleNamespace(emit=emitted.append),
        )
        window._application_shutdown_terminal = lambda: (
            MainWindow._application_shutdown_terminal(window)
        )
        window._defer_during_application_shutdown = lambda key, callback: (
            MainWindow._defer_during_application_shutdown(window, key, callback)
        )
        window._check_for_updates = lambda: MainWindow._check_for_updates(window)
        thread = SimpleNamespace(start=lambda: None)
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread",
            return_value=thread,
        ) as thread_factory:
            MainWindow._check_for_updates(window)
        check_updates = thread_factory.call_args.kwargs["target"]
        window._collaboration_shutdown_complete = True
        check_updates()
        self.assertEqual(emitted, [])

    def test_queued_update_dialog_is_ignored_after_shutdown_starts(self):
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._shutdown_deferred_callbacks = {}
        window._visualization_service = SimpleNamespace(
            set_update_dialog_active=lambda _active: self.fail(
                "A queued update dialog must not alter shutdown state"
            )
        )
        with patch(
            "ost_visualizer.presentation.main_window.UpdateDialog",
            side_effect=AssertionError("A queued update dialog must not open"),
        ):
            MainWindow._show_update_dialog(window, object())
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["show_update_dialog"]
        )

    def test_queued_update_dialog_replays_when_shutdown_is_aborted(self):
        active_states = []
        calls = []
        shown = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._shutdown_deferred_callbacks = {}
        window._deferred_persistence_manager = SimpleNamespace(
            abort_shutdown=lambda: None
        )
        window._visualization_service = SimpleNamespace(
            set_update_dialog_active=active_states.append
        )
        window.icon_provider = object()
        window.app_controller = SimpleNamespace(get_service=_abandonable_collaboration)
        window.show = lambda: shown.append(True)
        dialog = SimpleNamespace(
            show_dialog=lambda: calls.append("show"),
            deleteLater=lambda: calls.append("delete"),
        )
        scheduled = []
        with (
            patch(
                "ost_visualizer.presentation.main_window.UpdateDialog",
                return_value=dialog,
            ) as dialog_factory,
            patch.object(
                QtCore.QTimer,
                "singleShot",
                side_effect=lambda _delay, callback: scheduled.append(callback),
            ),
            patch("ost_visualizer.presentation.main_window.show_error") as critical,
        ):
            MainWindow._show_update_dialog(window, {"version": "2.0"})
            self.assertEqual(calls, [])
            MainWindow._on_shutdown_mutation_drain_complete(
                window, False, "shutdown aborted"
            )
            for callback in scheduled:
                callback()
        dialog_factory.assert_called_once_with(
            window.icon_provider, window, {"version": "2.0"}
        )
        critical.assert_called_once_with(
            window, MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE, "shutdown aborted"
        )
        self.assertFalse(window._collaboration_shutdown_pending)
        self.assertEqual(shown, [True])
        self.assertEqual(calls, ["show", "delete"])
        self.assertEqual(active_states, [True, False])

    def test_update_dialog_completes_normally_before_shutdown(self):
        active_states = []
        calls = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._visualization_service = SimpleNamespace(
            set_update_dialog_active=active_states.append
        )
        window.icon_provider = object()
        dialog = SimpleNamespace(
            show_dialog=lambda: calls.append("show"),
            deleteLater=lambda: calls.append("delete"),
        )
        with patch(
            "ost_visualizer.presentation.main_window.UpdateDialog",
            return_value=dialog,
        ) as dialog_factory:
            MainWindow._show_update_dialog(window, {"version": "2.0"})
        dialog_factory.assert_called_once_with(
            window.icon_provider, window, {"version": "2.0"}
        )
        self.assertEqual(calls, ["show", "delete"])
        self.assertEqual(active_states, [True, False])

    def test_update_dialog_failure_always_clears_monitor_state(self):
        active_states = []
        deleted = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False

        def call_set_update_dialog_active(active):
            return active_states.append(active)

        window._visualization_service = SimpleNamespace(
            set_update_dialog_active=call_set_update_dialog_active
        )
        window.icon_provider = object()

        def fail_to_show():
            raise _dialog_failed()

        dialog = SimpleNamespace(
            show_dialog=fail_to_show,
            deleteLater=lambda: deleted.append(True),
        )
        with (
            patch(
                "ost_visualizer.presentation.main_window.UpdateDialog",
                return_value=dialog,
            ),
            self.assertRaisesRegex(RuntimeError, "dialog failed"),
        ):
            MainWindow._show_update_dialog(window, object())
        self.assertEqual(active_states, [True, False])
        self.assertEqual(deleted, [True])

    def test_update_dialog_constructor_failure_always_clears_monitor_state(self):
        active_states = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False

        def call_set_update_dialog_active(active):
            return active_states.append(active)

        window._visualization_service = SimpleNamespace(
            set_update_dialog_active=call_set_update_dialog_active
        )
        window.icon_provider = object()
        with (
            patch(
                "ost_visualizer.presentation.main_window.UpdateDialog",
                side_effect=RuntimeError("constructor failed"),
            ),
            self.assertRaisesRegex(RuntimeError, "constructor failed"),
        ):
            MainWindow._show_update_dialog(window, object())
        self.assertEqual(active_states, [True, False])

    def test_update_dialog_return_after_terminal_shutdown_does_not_touch_service(self):
        active_states = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False

        def set_update_dialog_active(active):
            if not active and window._collaboration_shutdown_complete:
                raise _cleaned_visualization_service_was_reused()
            active_states.append(active)

        window._visualization_service = SimpleNamespace(
            set_update_dialog_active=set_update_dialog_active
        )
        window.icon_provider = object()

        def close_during_dialog():
            window._collaboration_shutdown_complete = True

        dialog = SimpleNamespace(
            show_dialog=close_during_dialog,
            deleteLater=lambda: None,
        )
        with patch(
            "ost_visualizer.presentation.main_window.UpdateDialog",
            return_value=dialog,
        ):
            MainWindow._show_update_dialog(window, object())
        self.assertEqual(active_states, [True])

    def test_update_dialog_return_tolerates_parent_destroying_dialog(self):
        delete = importlib.import_module("shiboken6").delete

        active_states = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._visualization_service = SimpleNamespace(
            set_update_dialog_active=active_states.append
        )
        window.icon_provider = object()

        class DestroyedUpdateDialog(QtWidgets.QDialog):
            def __init__(self, *_args):
                super().__init__()

            def show_dialog(self):
                delete(self)

        with patch(
            "ost_visualizer.presentation.main_window.UpdateDialog",
            DestroyedUpdateDialog,
        ):
            MainWindow._show_update_dialog(window, object())
        self.assertEqual(active_states, [True, False])

    def test_app_close_captures_current_page_state_before_shutdown_cleanup(self):
        calls = []
        window = MainWindow.__new__(MainWindow)
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(
                capture_current_page_state_for_shutdown=lambda: calls.append(
                    "capture_state"
                )
            )
        )
        window._deferred_persistence_manager = SimpleNamespace(
            begin_shutdown=lambda: calls.append("begin_shutdown"),
            prepare_shutdown=lambda: calls.append("prepare_shutdown") or True,
        )
        self.assertTrue(MainWindow._flush_deferred_persistence_before_close(window))
        self.assertEqual(calls, ["capture_state", "begin_shutdown", "prepare_shutdown"])

    def test_app_close_reports_critical_deferred_cleanup_failure(self):
        calls = []
        window = MainWindow.__new__(MainWindow)
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(
                capture_current_page_state_for_shutdown=lambda: calls.append(
                    "capture_state"
                )
            )
        )
        window._deferred_persistence_manager = SimpleNamespace(
            begin_shutdown=lambda: calls.append("begin_shutdown"),
            prepare_shutdown=lambda: calls.append("prepare_shutdown") or False,
        )
        self.assertFalse(MainWindow._flush_deferred_persistence_before_close(window))
        self.assertEqual(calls, ["capture_state", "begin_shutdown", "prepare_shutdown"])

    def test_app_close_abandons_noncritical_page_view_without_blocking_shutdown(self):
        service = FakeProjectWriteService()
        service.fail_methods.add("save_page_view_state")
        manager = DeferredPersistenceManager(
            service,
            _workspace_service(service),
            logger_=logging.getLogger("tests.close_pending_page_view"),
        )
        self.addCleanup(_a3_delete, manager)
        shutdown_requests = []

        def request_shutdown(callback):
            return shutdown_requests.append(callback)

        collaboration = SimpleNamespace(
            shutdown_state=CollaborationShutdownState.RUNNING,
            drain_all_mutations_async=lambda callback: callback(True, ""),
            request_shutdown=request_shutdown,
        )
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        pending_after_capture = []

        def capture_page_state():
            manager.schedule_page_view_state("a.mdb", "b1", "p1", 2.0, 10.0, 20.0)
            pending_after_capture.append(manager.pending_count)

        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(
                capture_current_page_state_for_shutdown=capture_page_state
            )
        )
        window._deferred_persistence_manager = manager
        window.app_controller = SimpleNamespace(
            get_service=_strict_service("sql_collaboration_coordinator", collaboration)
        )
        window.show = lambda: self.fail("A noncritical view-state failure reopened UI")
        with self.assertNoLogs("tests.close_pending_page_view", level="WARNING"):
            MainWindow._begin_application_shutdown(window)
        self.assertEqual(pending_after_capture, [1])
        self.assertEqual(manager.pending_count, 0)
        self.assertEqual(service.calls, [])
        self.assertEqual(len(shutdown_requests), 1)

    def test_app_close_rejects_close_when_deferred_cleanup_fails(self):
        scheduled = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._shutdown_deferred_callbacks = {}
        aborts = []
        shows = []
        window._deferred_persistence_manager = SimpleNamespace(
            abort_shutdown=lambda: aborts.append(True),
            waiting_settings=lambda: 0,
            refused_while_closing=lambda: True,
        )
        window.hide = lambda: None
        window.show = lambda: shows.append(True)
        window._flush_deferred_persistence_before_close = lambda: False
        event = FakeCloseEvent()
        with (
            patch.object(
                QtCore.QTimer,
                "singleShot",
                side_effect=lambda _delay, callback: scheduled.append(callback),
            ),
            patch("ost_visualizer.presentation.main_window.show_error") as critical,
        ):
            window.handlers = SimpleNamespace(
                file_ops=SimpleNamespace(
                    maintenance_pending=False, sql_creation_pending=False
                )
            )
            MainWindow.closeEvent(window, event)
            scheduled.pop()()
        critical.assert_called_once()
        self.assertTrue(event.ignored)
        self.assertFalse(window._collaboration_shutdown_pending)
        self.assertFalse(window._collaboration_shutdown_complete)
        self.assertEqual(aborts, [True])
        self.assertEqual(shows, [True])

    def test_failed_sql_drain_restores_deferred_persistence_after_close_abort(self):
        service = FakeProjectWriteService()
        manager = DeferredPersistenceManager(
            service,
            _workspace_service(service),
            logger_=logging.getLogger("tests.close_abort_deferred_persistence"),
        )
        self.addCleanup(_a3_delete, manager)
        drain_callbacks = []
        abandoned = []
        collaboration = SimpleNamespace(
            shutdown_state=CollaborationShutdownState.RUNNING,
            drain_all_mutations_async=drain_callbacks.append,
            request_shutdown=lambda _callback: None,
            abandon_close_drain=lambda: abandoned.append(True),
        )
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._shutdown_deferred_callbacks = {}
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(
                capture_current_page_state_for_shutdown=lambda: None
            )
        )
        window._deferred_persistence_manager = manager
        window.app_controller = SimpleNamespace(
            get_service=_strict_service("sql_collaboration_coordinator", collaboration)
        )
        window.show = lambda: None
        with patch("ost_visualizer.presentation.main_window.show_error") as critical:
            MainWindow._begin_application_shutdown(window)
            self.assertFalse(
                manager.schedule(
                    "setting",
                    ("setting", "during-shutdown.mdb"),
                    "setting",
                    lambda: True,
                )
            )
            drain_callbacks.pop()(False, "drain failed")
        critical.assert_called_once_with(
            window, MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE, "drain failed"
        )
        self.assertEqual(abandoned, [True])
        self.assertFalse(window._collaboration_shutdown_pending)
        self.assertTrue(
            manager.schedule(
                "setting",
                ("setting", "target.mdb"),
                "setting",
                lambda: True,
            )
        )

    def test_first_close_hides_immediately_and_defers_all_shutdown_work(self):
        scheduled = []
        calls = []
        collaboration = SimpleNamespace(
            shutdown_state=CollaborationShutdownState.RUNNING,
            drain_all_mutations_async=lambda callback: callback(True, ""),
            request_shutdown=lambda callback: calls.append(("shutdown", callback)),
        )
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window.app_controller = SimpleNamespace(
            get_service=_strict_service("sql_collaboration_coordinator", collaboration)
        )
        window.hide = lambda: calls.append("hide")
        window.show = lambda: calls.append("show")
        window.setEnabled = lambda _enabled: self.fail(
            "normal shutdown must not darken the window"
        )
        window._flush_deferred_persistence_before_close = lambda: (
            calls.append("flush") or True
        )
        event = FakeCloseEvent()
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda _delay, callback: scheduled.append(callback),
        ):
            window.handlers = SimpleNamespace(
                file_ops=SimpleNamespace(
                    maintenance_pending=False, sql_creation_pending=False
                )
            )
            MainWindow.closeEvent(window, event)
            self.assertEqual(calls, ["hide"])
            self.assertEqual(len(scheduled), 1)
            scheduled.pop()()
        self.assertTrue(event.ignored)
        self.assertEqual(calls[:2], ["hide", "flush"])
        self.assertEqual(calls[2][0], "shutdown")

    def test_app_close_waits_asynchronously_for_critical_sql_mutations(self):
        drain_callbacks = []
        shutdown_requests = []
        collaboration = SimpleNamespace(
            shutdown_state=CollaborationShutdownState.RUNNING,
            drain_all_mutations_async=drain_callbacks.append,
            request_shutdown=shutdown_requests.append,
        )
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._flush_deferred_persistence_before_close = lambda: True
        window.app_controller = SimpleNamespace(
            get_service=_strict_service("sql_collaboration_coordinator", collaboration)
        )
        window.show = lambda: self.fail("A healthy asynchronous drain must stay hidden")
        MainWindow._begin_application_shutdown(window)
        self.assertEqual(len(drain_callbacks), 1)
        self.assertEqual(shutdown_requests, [])
        drain_callbacks[0](True, "")
        self.assertEqual(len(shutdown_requests), 1)

    def test_repeated_close_does_not_schedule_duplicate_shutdown(self):
        scheduled = []
        hidden = []
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window.hide = lambda: hidden.append(True)
        first = FakeCloseEvent()
        second = FakeCloseEvent()
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda _delay, callback: scheduled.append(callback),
        ):
            window.handlers = SimpleNamespace(
                file_ops=SimpleNamespace(
                    maintenance_pending=False, sql_creation_pending=False
                )
            )
            MainWindow.closeEvent(window, first)
            window.handlers = SimpleNamespace(
                file_ops=SimpleNamespace(
                    maintenance_pending=False, sql_creation_pending=False
                )
            )
            MainWindow.closeEvent(window, second)
        self.assertTrue(first.ignored)
        self.assertTrue(second.ignored)
        self.assertEqual(hidden, [True])
        self.assertEqual(len(scheduled), 1)

    def test_completed_shutdown_exits_the_qt_event_loop_after_resource_cleanup(self):
        calls = []
        lifecycle = SimpleNamespace(shutdown=lambda: calls.append("lifecycle"))
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = True
        window._shutdown_deferred_callbacks = {}
        window._deferred_persistence_manager = SimpleNamespace(
            cleanup=lambda: calls.append("deferred_cleanup") or True
        )
        window._workspace_state_coordinator = SimpleNamespace(
            flush=lambda: calls.append("workspace_flush"),
            cleanup=lambda: calls.append("workspace_cleanup"),
        )
        window._saved_files_service = SimpleNamespace(
            save_kept_changes=lambda: calls.append("kept_changes")
        )
        window.event_coordinator = SimpleNamespace(
            cleanup=lambda: calls.append("event_cleanup")
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(cleanup=lambda: calls.append("ui_cleanup"))
        )
        window.license_coordinator = SimpleNamespace(
            cleanup=lambda: calls.append("license_cleanup")
        )
        window.ui_access_manager = SimpleNamespace(
            cleanup=lambda: calls.append("access_cleanup")
        )
        window._mcp_context_bridge = SimpleNamespace(
            cleanup=lambda: calls.append("mcp_cleanup")
        )
        window._ai_takeoff_bridge = SimpleNamespace(
            cleanup=lambda: calls.append("takeoff_cleanup")
        )
        window._ai_approval = SimpleNamespace(
            cleanup=lambda: calls.append("ai_review_cleanup")
        )
        window._ai_rebind_prompt = SimpleNamespace(
            cleanup=lambda: calls.append("ai_rebind_cleanup")
        )
        window._ai_undo_notice = SimpleNamespace(
            cleanup=lambda: calls.append("ai_undo_notice_cleanup")
        )
        window._ai_pdf_source = SimpleNamespace(
            release=lambda: calls.append("ai_pdf_release")
        )
        window.app_controller = SimpleNamespace(
            get_service=lambda service: (
                lifecycle
                if service == "lifecycle_orchestrator"
                else self.fail(f"unexpected service: {service}")
            )
        )
        event = FakeCloseEvent()
        with (
            patch.object(
                MainWindow.__mro__[1],
                "closeEvent",
                side_effect=lambda _event: calls.append("window_close"),
            ),
            patch.object(
                QtCore.QCoreApplication,
                "quit",
                side_effect=lambda: calls.append("qt_quit"),
            ),
        ):
            window.handlers.file_ops = SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
            MainWindow.closeEvent(window, event)
        self.assertEqual(
            calls,
            [
                "deferred_cleanup",
                "kept_changes",
                "workspace_flush",
                "workspace_cleanup",
                "event_cleanup",
                "ui_cleanup",
                "license_cleanup",
                "access_cleanup",
                "mcp_cleanup",
                "takeoff_cleanup",
                "ai_review_cleanup",
                "ai_rebind_cleanup",
                "ai_undo_notice_cleanup",
                "ai_pdf_release",
                "lifecycle",
                "window_close",
                "qt_quit",
            ],
        )

    def test_completed_shutdown_finalization_is_idempotent(self):
        calls = []
        lifecycle = SimpleNamespace(shutdown=lambda: calls.append("lifecycle"))
        window = MainWindow.__new__(MainWindow)
        window._application_shutdown_finalized = False
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = True
        window._shutdown_deferred_callbacks = {}
        window._deferred_persistence_manager = SimpleNamespace(
            cleanup=lambda: calls.append("deferred_cleanup") or True
        )
        window._workspace_state_coordinator = SimpleNamespace(
            flush=lambda: calls.append("workspace_flush"),
            cleanup=lambda: calls.append("workspace_cleanup"),
        )
        window._saved_files_service = SimpleNamespace(
            save_kept_changes=lambda: calls.append("kept_changes")
        )
        window.event_coordinator = SimpleNamespace(
            cleanup=lambda: calls.append("event_cleanup")
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(cleanup=lambda: calls.append("ui_cleanup"))
        )
        window.license_coordinator = SimpleNamespace(
            cleanup=lambda: calls.append("license_cleanup")
        )
        window.ui_access_manager = SimpleNamespace(
            cleanup=lambda: calls.append("access_cleanup")
        )
        window._mcp_context_bridge = SimpleNamespace(
            cleanup=lambda: calls.append("mcp_cleanup")
        )
        window._ai_takeoff_bridge = SimpleNamespace(
            cleanup=lambda: calls.append("takeoff_cleanup")
        )
        window._ai_approval = SimpleNamespace(
            cleanup=lambda: calls.append("ai_review_cleanup")
        )
        window._ai_rebind_prompt = SimpleNamespace(
            cleanup=lambda: calls.append("ai_rebind_cleanup")
        )
        window._ai_undo_notice = SimpleNamespace(
            cleanup=lambda: calls.append("ai_undo_notice_cleanup")
        )
        window._ai_pdf_source = SimpleNamespace(
            release=lambda: calls.append("ai_pdf_release")
        )
        window.app_controller = SimpleNamespace(
            get_service=_strict_service("lifecycle_orchestrator", lifecycle)
        )
        first = FakeCloseEvent()
        second = FakeCloseEvent()
        with (
            patch.object(
                MainWindow.__mro__[1],
                "closeEvent",
                side_effect=lambda _event: calls.append("window_close"),
            ),
            patch.object(
                QtCore.QCoreApplication,
                "quit",
                side_effect=lambda: calls.append("qt_quit"),
            ),
        ):
            window.handlers.file_ops = SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
            MainWindow.closeEvent(window, first)
            window.handlers.file_ops = SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
            MainWindow.closeEvent(window, second)
        self.assertTrue(second.accepted)
        self.assertEqual(
            calls,
            [
                "deferred_cleanup",
                "kept_changes",
                "workspace_flush",
                "workspace_cleanup",
                "event_cleanup",
                "ui_cleanup",
                "license_cleanup",
                "access_cleanup",
                "mcp_cleanup",
                "takeoff_cleanup",
                "ai_review_cleanup",
                "ai_rebind_cleanup",
                "ai_undo_notice_cleanup",
                "ai_pdf_release",
                "lifecycle",
                "window_close",
                "qt_quit",
            ],
        )

    def test_completed_shutdown_continues_after_independent_cleanup_failures(self):
        calls = []

        def cleanup(name, *, fail=False):
            def run():
                calls.append(name)
                if fail:
                    raise _failed(name)

            return run

        lifecycle = SimpleNamespace(shutdown=cleanup("lifecycle", fail=True))
        window = MainWindow.__new__(MainWindow)
        window._application_shutdown_finalized = False
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = True
        window._shutdown_deferred_callbacks = {"late": lambda: None}
        window._shutdown_hidden_windows = (object(),)
        window._deferred_persistence_manager = SimpleNamespace(
            cleanup=cleanup("deferred_cleanup")
        )
        window._workspace_state_coordinator = SimpleNamespace(
            flush=cleanup("workspace_flush", fail=True),
            cleanup=cleanup("workspace_cleanup"),
        )
        window._saved_files_service = SimpleNamespace(
            save_kept_changes=cleanup("kept_changes")
        )
        window.event_coordinator = SimpleNamespace(cleanup=cleanup("event_cleanup"))
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(cleanup=cleanup("ui_cleanup", fail=True))
        )
        window.license_coordinator = SimpleNamespace(cleanup=cleanup("license_cleanup"))
        window.ui_access_manager = SimpleNamespace(cleanup=cleanup("access_cleanup"))
        window._mcp_context_bridge = SimpleNamespace(cleanup=cleanup("mcp_cleanup"))
        window._ai_takeoff_bridge = SimpleNamespace(cleanup=cleanup("takeoff_cleanup"))
        window._ai_approval = SimpleNamespace(cleanup=cleanup("ai_review_cleanup"))
        window._ai_rebind_prompt = SimpleNamespace(cleanup=cleanup("ai_rebind_cleanup"))
        window._ai_undo_notice = SimpleNamespace(
            cleanup=cleanup("ai_undo_notice_cleanup")
        )
        window._ai_pdf_source = SimpleNamespace(release=cleanup("ai_pdf_release"))
        window.app_controller = SimpleNamespace(
            get_service=_strict_service("lifecycle_orchestrator", lifecycle)
        )
        event = FakeCloseEvent()
        with (
            self.assertLogs(
                "ost_visualizer.presentation.main_window", level="ERROR"
            ) as captured,
            patch.object(
                MainWindow.__mro__[1],
                "closeEvent",
                side_effect=lambda closed: calls.append(("window_close", closed)),
            ),
            patch.object(
                QtCore.QCoreApplication,
                "quit",
                side_effect=lambda: calls.append("qt_quit"),
            ),
        ):
            window.handlers.file_ops = SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
            MainWindow.closeEvent(window, event)
        self.assertEqual(calls.count(("window_close", event)), 1)
        calls[calls.index(("window_close", event))] = "window_close"
        self.assertEqual(len(captured.output), 3)
        for description in (
            "flush workspace state",
            "clean up UI event coordinator",
            "shut down application lifecycle services",
        ):
            self.assertTrue(
                any(
                    f"Failed to {description} during application shutdown" in line
                    for line in captured.output
                ),
                description,
            )
        self.assertEqual(
            calls,
            [
                "deferred_cleanup",
                "kept_changes",
                "workspace_flush",
                "workspace_cleanup",
                "event_cleanup",
                "ui_cleanup",
                "license_cleanup",
                "access_cleanup",
                "mcp_cleanup",
                "takeoff_cleanup",
                "ai_review_cleanup",
                "ai_rebind_cleanup",
                "ai_undo_notice_cleanup",
                "ai_pdf_release",
                "lifecycle",
                "window_close",
                "qt_quit",
            ],
        )
        self.assertTrue(window._application_shutdown_finalized)
        self.assertEqual(window._shutdown_deferred_callbacks, {})
        self.assertEqual(window._shutdown_hidden_windows, ())

    def test_every_failing_shutdown_step_is_logged_with_its_exact_description(self):
        names = (
            ("deferred_persistence", "clean up deferred persistence"),
            ("kept_changes", "save kept settings and list of files"),
            ("workspace_flush", "flush workspace state"),
            ("workspace_cleanup", "clean up workspace state"),
            ("event_cleanup", "clean up event coordinator"),
            ("ui_cleanup", "clean up UI event coordinator"),
            ("license_cleanup", "clean up license coordinator"),
            ("access_cleanup", "clean up UI access manager"),
            ("mcp_cleanup", "clean up MCP context bridge"),
            ("takeoff_cleanup", "clean up AI takeoff bridge"),
            ("ai_review_cleanup", "clean up AI changeset review"),
            ("ai_rebind_cleanup", "clean up AI sidecar prompt"),
            ("ai_undo_notice_cleanup", "clean up AI undo notice"),
            ("ai_pdf_release", "release AI takeoff PDF files"),
            ("lifecycle", "shut down application lifecycle services"),
        )

        def failing(name):
            def run():
                raise _failed(name)

            return run

        window = MainWindow.__new__(MainWindow)
        window._application_shutdown_finalized = False
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = True
        window._shutdown_deferred_callbacks = {}
        window._shutdown_hidden_windows = ()
        window._deferred_persistence_manager = SimpleNamespace(
            cleanup=failing("deferred_persistence")
        )
        window._workspace_state_coordinator = SimpleNamespace(
            flush=failing("workspace_flush"), cleanup=failing("workspace_cleanup")
        )
        window._saved_files_service = SimpleNamespace(
            save_kept_changes=failing("kept_changes")
        )
        window.event_coordinator = SimpleNamespace(cleanup=failing("event_cleanup"))
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(cleanup=failing("ui_cleanup")),
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            ),
        )
        window.license_coordinator = SimpleNamespace(cleanup=failing("license_cleanup"))
        window.ui_access_manager = SimpleNamespace(cleanup=failing("access_cleanup"))
        window._mcp_context_bridge = SimpleNamespace(cleanup=failing("mcp_cleanup"))
        window._ai_takeoff_bridge = SimpleNamespace(cleanup=failing("takeoff_cleanup"))
        window._ai_approval = SimpleNamespace(cleanup=failing("ai_review_cleanup"))
        window._ai_rebind_prompt = SimpleNamespace(cleanup=failing("ai_rebind_cleanup"))
        window._ai_undo_notice = SimpleNamespace(
            cleanup=failing("ai_undo_notice_cleanup")
        )
        window._ai_pdf_source = SimpleNamespace(release=failing("ai_pdf_release"))
        window.app_controller = SimpleNamespace(
            get_service=_strict_service(
                "lifecycle_orchestrator", SimpleNamespace(shutdown=failing("lifecycle"))
            )
        )
        with (
            self.assertLogs(
                "ost_visualizer.presentation.main_window", level="ERROR"
            ) as captured,
            patch.object(MainWindow.__mro__[1], "closeEvent"),
            patch.object(QtCore.QCoreApplication, "quit"),
        ):
            MainWindow.closeEvent(window, FakeCloseEvent())
        self.assertEqual(
            [record.getMessage() for record in captured.records],
            [
                f"Failed to {description} during application shutdown"
                for _name, description in names
            ],
        )

    def test_access_only_close_flushes_page_state_before_collaboration_shutdown(self):
        requests = []
        calls = []
        scheduled = []
        collaboration = SimpleNamespace(
            shutdown_state=CollaborationShutdownState.RUNNING,
            drain_all_mutations_async=lambda callback: callback(True, ""),
            request_shutdown=lambda callback: (
                calls.append("shutdown"),
                requests.append(callback),
            ),
        )
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window.app_controller = SimpleNamespace(
            get_service=_strict_service("sql_collaboration_coordinator", collaboration)
        )
        window._deferred_persistence_manager = SimpleNamespace(
            begin_shutdown=lambda: calls.append("begin_shutdown"),
            cancel_for_file=lambda _database_id: calls.append("cancel"),
        )
        window._flush_deferred_persistence_before_close = lambda: (
            calls.append("flush") or True
        )
        window.hide = lambda: calls.append("hide")
        window.show = lambda: calls.append("show")
        event = FakeCloseEvent()
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda _delay, callback: scheduled.append(callback),
        ):
            window.handlers = SimpleNamespace(
                file_ops=SimpleNamespace(
                    maintenance_pending=False, sql_creation_pending=False
                )
            )
            MainWindow.closeEvent(window, event)
            scheduled.pop()()
        self.assertTrue(event.ignored)
        self.assertEqual(len(requests), 1)
        self.assertEqual(calls, ["hide", "flush", "shutdown"])

    def test_collaboration_cleanup_failure_is_reported_and_the_window_still_closes(
        self,
    ):
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = True
        window._collaboration_shutdown_complete = False
        window._shutdown_deferred_callbacks = {"show_update_dialog": lambda: None}
        window._deferred_persistence_manager = SimpleNamespace(
            abort_shutdown=lambda: self.fail(
                "a failed cleanup must not abort the close"
            )
        )
        window.show = lambda: self.fail("a closing window must not be shown again")
        window.close = lambda: None
        scheduled = []
        with (
            patch("ost_visualizer.presentation.main_window.show_warning") as warning,
            patch.object(
                QtCore.QTimer,
                "singleShot",
                side_effect=lambda *args: scheduled.append(args),
            ),
        ):
            MainWindow._on_collaboration_shutdown_complete(
                window, False, "The SQL collaboration session could not be closed."
            )
        warning.assert_called_once()
        parent, title, text = warning.call_args.args
        self.assertIs(parent, window)
        self.assertEqual(title, MAIN_WINDOW_TITLE_SQL_COLLABORATION)
        self.assertIn("The SQL collaboration session could not be closed.", text)
        self.assertIn("will close now", text)
        self.assertEqual(
            warning.call_args.kwargs,
            {
                "context": "SQL collaboration cleanup failed during application "
                "shutdown: The SQL collaboration session could not be closed."
            },
        )
        self.assertFalse(window._collaboration_shutdown_pending)
        self.assertTrue(window._collaboration_shutdown_complete)
        self.assertEqual(window._shutdown_deferred_callbacks, {})
        self.assertEqual(scheduled, [(0, window.close)])
        self.assertFalse(hasattr(window, "_collaboration_shutdown_failed"))


class MainWindowShutdownSequenceTests(unittest.TestCase):
    """The order in which a closing window flushes, drains, aborts or finishes."""

    def host(
        self,
        *,
        flush_result=True,
        state=None,
        pending=True,
        complete=False,
    ):
        events = []
        manager = SimpleNamespace(
            begin_shutdown=lambda: events.append("begin_shutdown"),
            prepare_shutdown=lambda: events.append("prepare_shutdown") or flush_result,
            abort_shutdown=lambda: events.append("abort_shutdown"),
            drop_waiting_saves=lambda: events.append("drop_waiting_saves"),
            waiting_settings=lambda: 0,
            refused_while_closing=lambda: True,
        )
        collaboration = SimpleNamespace(
            shutdown_state=state,
            drain_all_mutations_async=lambda callback: events.append(
                ("drain", callback)
            ),
            request_shutdown=lambda callback: events.append(
                ("request_shutdown", callback)
            ),
            abandon_close_drain=lambda: events.append("abandon_close_drain"),
        )
        host = SimpleNamespace(
            events=events,
            collaboration=collaboration,
            _collaboration_shutdown_pending=pending,
            _collaboration_shutdown_complete=complete,
            _close_guard=None,
            _closing_anyway=False,
            _deferred_persistence_manager=manager,
            handlers=SimpleNamespace(
                ui_event=SimpleNamespace(
                    capture_current_page_state_for_shutdown=lambda: events.append(
                        "capture"
                    )
                )
            ),
            app_controller=SimpleNamespace(
                get_service=_strict_service(
                    "sql_collaboration_coordinator", collaboration
                )
            ),
            show=lambda: events.append("show"),
            close=lambda: events.append("close"),
            _resume_shutdown_deferred_callbacks=lambda: events.append("resume"),
            _discard_shutdown_deferred_callbacks=lambda: events.append("discard"),
            _flush_deferred_persistence_before_close=lambda: (
                MainWindow._flush_deferred_persistence_before_close(host)
            ),
            _on_settings_refused_while_closing=lambda: (
                MainWindow._on_settings_refused_while_closing(host)
            ),
            _drop_refused_settings=lambda: MainWindow._drop_refused_settings(host),
            _on_shutdown_attempt_drained=lambda attempt, *answer: events.append(
                ("drained", attempt is host._shutdown_attempt, *answer)
            ),
            _on_collaboration_shutdown_complete=lambda *args: events.append(
                ("complete", args)
            ),
        )
        return host

    def test_shutdown_state_is_flushed_in_order_before_it_is_prepared(self):
        host = self.host(flush_result=1)
        self.assertIs(MainWindow._flush_deferred_persistence_before_close(host), True)
        self.assertEqual(host.events, ["capture", "begin_shutdown", "prepare_shutdown"])
        failing = self.host(flush_result=0)
        self.assertIs(
            MainWindow._flush_deferred_persistence_before_close(failing), False
        )

    def test_beginning_shutdown_only_acts_while_one_is_pending_and_unfinished(self):
        for options in (
            {"pending": False},
            {"complete": True},
            {"pending": False, "complete": True},
        ):
            with self.subTest(options=options):
                host = self.host(**options)
                MainWindow._begin_application_shutdown(host)
                self.assertEqual(host.events, [])

    def test_a_failed_flush_restores_the_window_and_tells_why(self):
        host = self.host(flush_result=False)
        with patch.object(
            main_window_module,
            "show_error",
            lambda *args: host.events.append(("error", *args)),
        ):
            MainWindow._begin_application_shutdown(host)
        self.assertFalse(host._collaboration_shutdown_pending)
        self.assertEqual(
            host.events,
            [
                "capture",
                "begin_shutdown",
                "prepare_shutdown",
                "abort_shutdown",
                "show",
                (
                    "error",
                    host,
                    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
                    MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT,
                ),
                "resume",
            ],
        )

    def test_a_failed_flush_after_close_anyway_is_logged_and_the_close_goes_on(self):
        host = self.host(flush_result=False)
        host._closing_anyway = True
        with self.assertLogs(main_window_module.logger, "WARNING") as logged:
            MainWindow._begin_application_shutdown(host)
        self.assertEqual(
            [record.getMessage() for record in logged.records],
            [
                "Closing anyway; not everything was saved: "
                + MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT
            ],
        )
        self.assertTrue(host._collaboration_shutdown_pending)
        self.assertIs(host._closing_anyway, True)
        *flushed, (name, _answer) = host.events
        self.assertEqual(
            flushed,
            ["capture", "begin_shutdown", "prepare_shutdown", "drop_waiting_saves"],
        )
        self.assertEqual(name, "drain")

    def test_a_flushed_window_hands_its_pending_mutations_to_the_collaboration_drain(
        self,
    ):
        host = self.host(flush_result=True)
        MainWindow._begin_application_shutdown(host)
        self.assertTrue(host._collaboration_shutdown_pending)
        *flushed, (name, answer) = host.events
        self.assertEqual(flushed, ["capture", "begin_shutdown", "prepare_shutdown"])
        self.assertEqual(name, "drain")
        host.events.clear()
        answer(False, "disk full")
        self.assertEqual(host.events, [("drained", True, False, "disk full")])

    def test_a_drain_result_is_ignored_unless_a_shutdown_is_pending(self):
        host = self.host(pending=False)
        MainWindow._on_shutdown_mutation_drain_complete(host, False, "late")
        MainWindow._on_shutdown_mutation_drain_complete(host, True, "")
        self.assertEqual(host.events, [])

    def test_a_failed_drain_aborts_shows_the_message_and_resumes(self):
        for message, shown in (
            ("disk full", "disk full"),
            ("", "A critical database setting could not be saved before shutdown."),
        ):
            with self.subTest(message=message):
                host = self.host()
                with patch(
                    "ost_visualizer.presentation.main_window.show_error",
                    side_effect=lambda *args, _host=host, **_options: (
                        _host.events.append(("critical", args))
                    ),
                ):
                    MainWindow._on_shutdown_mutation_drain_complete(
                        host, False, message
                    )
                self.assertFalse(host._collaboration_shutdown_pending)
                self.assertEqual(
                    host.events,
                    [
                        "abandon_close_drain",
                        "abort_shutdown",
                        "show",
                        (
                            "critical",
                            (host, MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE, shown),
                        ),
                        "resume",
                    ],
                )

    def test_a_successful_drain_requests_the_collaboration_shutdown_unless_it_is_closed(
        self,
    ):

        host = self.host(state=CollaborationShutdownState.CLOSED)
        MainWindow._on_shutdown_mutation_drain_complete(host, True, "")
        self.assertEqual(host.events, [("complete", (True, ""))])
        host = self.host(state=None)
        MainWindow._on_shutdown_mutation_drain_complete(host, True, "")
        self.assertEqual(
            host.events,
            [("request_shutdown", host._on_collaboration_shutdown_complete)],
        )

    def test_a_failed_collaboration_shutdown_is_reported_once_and_still_closes(self):
        for message, shown in (
            ("busy", "busy"),
            ("", "SQL collaboration resources could not be closed safely."),
        ):
            with self.subTest(message=message):
                host = self.host()
                scheduled = []
                with (
                    patch(
                        "ost_visualizer.presentation.main_window.show_warning",
                        side_effect=lambda *args, _host=host, **options: (
                            _host.events.append(("warning", args, options))
                        ),
                    ),
                    patch.object(
                        QtCore.QTimer,
                        "singleShot",
                        side_effect=lambda *args, scheduled=scheduled: scheduled.append(
                            args
                        ),
                    ),
                ):
                    MainWindow._on_collaboration_shutdown_complete(host, False, message)
                self.assertFalse(host._collaboration_shutdown_pending)
                self.assertTrue(host._collaboration_shutdown_complete)
                self.assertEqual(len(host.events), 2)
                kind, (parent, title, text), options = host.events[0]
                self.assertEqual(
                    options,
                    {
                        "context": "SQL collaboration cleanup failed during "
                        f"application shutdown: {shown}"
                    },
                )
                self.assertEqual(
                    (kind, parent, title),
                    ("warning", host, MAIN_WINDOW_TITLE_SQL_COLLABORATION),
                )
                self.assertTrue(text.startswith(shown))
                self.assertEqual(host.events[1], "discard")
                self.assertEqual(scheduled, [(0, host.close)])

    def test_a_finished_collaboration_shutdown_drops_deferred_work_and_closes_the_window(
        self,
    ):
        host = self.host()
        scheduled = []
        with (
            patch.object(
                QtCore.QTimer,
                "singleShot",
                side_effect=lambda *args: scheduled.append(args),
            ),
            patch.object(main_window_module, "show_warning") as warning,
        ):
            MainWindow._on_collaboration_shutdown_complete(host, True, "")
        warning.assert_not_called()
        self.assertFalse(host._collaboration_shutdown_pending)
        self.assertTrue(host._collaboration_shutdown_complete)
        self.assertEqual(host.events, ["discard"])
        self.assertEqual(scheduled, [(0, host.close)])

    def test_the_first_close_hides_the_window_and_schedules_the_shutdown_immediately(
        self,
    ):
        events = []
        window = MainWindow.__new__(MainWindow)
        window.handlers = SimpleNamespace(
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
        )
        window._application_shutdown_finalized = False
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._detached_plan_windows = lambda: ()
        window.get_mesh_window = lambda: None
        window._begin_application_shutdown = lambda: None
        window.hide = lambda: events.append("hide")
        event = FakeCloseEvent()
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda *args: scheduled.append(args),
        ):
            MainWindow.closeEvent(window, event)
        self.assertEqual(events, ["hide"])
        self.assertTrue(window._collaboration_shutdown_pending)
        self.assertEqual(scheduled, [(0, window._begin_application_shutdown)])
        self.assertFalse(event.accepted)


class MainWindowWaitingChangesCloseTests(unittest.TestCase):
    """Closing while changes wait for the connection, with a recording close guard."""

    def host(self, *, waiting=0, prompt=None, closing_anyway=False, pending=True):
        host = MainWindowShutdownSequenceTests.host(self, pending=pending)
        events = host.events
        host._closing_anyway = closing_anyway
        host._close_guard = SimpleNamespace(
            prompt=prompt,
            waiting_count=lambda: events.append("count") or waiting,
            ask=lambda *args: events.append(("ask", *args)),
            discard_waiting_changes=lambda: events.append("discard_waiting"),
            watch_shutdown=lambda expired: events.append(("watch", expired)),
            stop_watching_shutdown=lambda: events.append("unwatch"),
            report_saves_left_running=lambda: events.append("report_running"),
        )
        host._close_after_waiting_changes = lambda _discard: None
        host._on_shutdown_save_wait_expired = lambda: None
        host._on_shutdown_mutation_drain_complete = lambda *answer: (
            MainWindow._on_shutdown_mutation_drain_complete(host, *answer)
        )
        return host

    def drain(self, host, success, message=""):
        with patch.object(
            main_window_module,
            "show_error",
            lambda *args: host.events.append(("error", *args)),
        ):
            MainWindow._on_shutdown_mutation_drain_complete(host, success, message)

    def test_a_close_without_waiting_changes_asks_nothing(self):
        host = self.host(waiting=0)
        self.assertIs(MainWindow._ask_about_waiting_changes(host), False)
        self.assertEqual(host.events, ["count"])
        host._close_guard = None
        self.assertIs(MainWindow._ask_about_waiting_changes(host), False)

    def test_a_close_with_waiting_changes_asks_with_their_count(self):
        host = self.host(waiting=3)
        self.assertIs(MainWindow._ask_about_waiting_changes(host), True)
        self.assertEqual(
            host.events,
            ["count", ("ask", host, 3, host._close_after_waiting_changes)],
        )

    def test_the_answered_question_is_not_asked_again(self):
        host = self.host(waiting=3, closing_anyway=True)
        self.assertIs(MainWindow._ask_about_waiting_changes(host), False)
        self.assertEqual(host.events, [])

    def test_a_repeated_close_raises_the_question_that_is_still_open(self):
        for closing_anyway in (False, True):
            with self.subTest(closing_anyway=closing_anyway):
                host = self.host(
                    waiting=3, prompt=object(), closing_anyway=closing_anyway
                )
                self.assertIs(MainWindow._ask_about_waiting_changes(host), True)
                self.assertEqual(
                    host.events,
                    [("ask", host, 0, host._close_after_waiting_changes)],
                )

    def test_close_stays_open_and_starts_nothing_while_the_question_is_asked(self):
        window = MainWindow.__new__(MainWindow)
        window.handlers = SimpleNamespace(
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
        )
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._close_guard = self.host(waiting=2)._close_guard
        window._close_guard.ask = Mock()
        window.hide = lambda: self.fail("The window must stay visible")
        event = FakeCloseEvent()
        with patch.object(QtCore.QTimer, "singleShot") as timer:
            MainWindow.closeEvent(window, event)
        window._close_guard.ask.assert_called_once_with(
            window, 2, window._close_after_waiting_changes
        )
        self.assertTrue(event.ignored)
        self.assertFalse(event.accepted)
        self.assertIs(window._collaboration_shutdown_pending, False)
        timer.assert_not_called()

    def test_the_answer_decides_whether_waiting_changes_are_dropped(self):
        host = self.host()
        MainWindow._close_after_waiting_changes(host, True)
        self.assertIs(host._closing_anyway, True)
        self.assertEqual(host.events, ["discard_waiting", "close"])
        host.events.clear()
        MainWindow._close_after_waiting_changes(host, False)
        self.assertIs(host._closing_anyway, False)
        self.assertEqual(host.events, ["close"])
        host.events.clear()
        host._close_guard = None
        MainWindow._close_after_waiting_changes(host, True)
        self.assertEqual(host.events, ["close"])

    def test_the_wait_limit_starts_after_the_flush_and_before_the_drain(self):
        host = self.host()
        MainWindow._begin_application_shutdown(host)
        self.assertEqual(
            host.events[:4],
            [
                "capture",
                "begin_shutdown",
                "prepare_shutdown",
                ("watch", host._on_shutdown_save_wait_expired),
            ],
        )
        self.assertEqual([event[0] for event in host.events[4:]], ["drain"])

    def test_a_save_that_outlasts_the_limit_brings_the_window_back(self):
        host = self.host()
        with patch.object(
            main_window_module,
            "show_error",
            lambda *args: host.events.append(("error", *args)),
        ):
            MainWindow._on_shutdown_save_wait_expired(host)
        self.assertEqual(
            host.events,
            [
                "unwatch",
                "count",
                "abandon_close_drain",
                "abort_shutdown",
                "show",
                (
                    "error",
                    host,
                    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
                    MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED,
                ),
                "resume",
            ],
        )
        self.assertIs(host._collaboration_shutdown_pending, False)

    def test_the_wait_limit_is_ignored_once_the_shutdown_is_complete(self):
        host = self.host()
        host._collaboration_shutdown_complete = True
        MainWindow._on_shutdown_save_wait_expired(host)
        self.assertEqual(host.events, [])
        self.assertIs(host._collaboration_shutdown_pending, True)

    def test_a_connection_lost_while_closing_asks_instead_of_reporting_an_error(self):
        host = self.host(waiting=4)
        self.drain(host, False, "waiting for the connection")
        self.assertEqual(
            host.events,
            [
                "unwatch",
                "count",
                "abandon_close_drain",
                "abort_shutdown",
                "show",
                "resume",
                ("ask", host, 4, host._close_after_waiting_changes),
            ],
        )
        self.assertIs(host._collaboration_shutdown_pending, False)

    def test_close_anyway_goes_on_when_changes_still_wait(self):
        host = self.host(waiting=4, closing_anyway=True)
        self.drain(host, False, "waiting for the connection")
        self.assertEqual(
            host.events,
            [
                "unwatch",
                "count",
                "report_running",
                ("request_shutdown", host._on_collaboration_shutdown_complete),
            ],
        )
        self.assertIs(host._collaboration_shutdown_pending, True)

    def test_close_anyway_closes_at_once_and_logs_what_was_not_saved(self):
        for waiting, message in ((0, "2 takeoff properties"), (3, "a save"), (0, "")):
            with self.subTest(waiting=waiting, message=message):
                host = self.host(waiting=waiting, closing_anyway=True)
                with self.assertLogs(main_window_module.logger, "WARNING") as logged:
                    self.drain(host, False, message)
                self.assertEqual(
                    host.events,
                    [
                        "unwatch",
                        "count",
                        "report_running",
                        ("request_shutdown", host._on_collaboration_shutdown_complete),
                    ],
                )
                self.assertIs(host._collaboration_shutdown_pending, True)
                [record] = logged.records
                self.assertEqual(
                    record.getMessage(),
                    "Closing anyway; not everything was saved: "
                    + (
                        message
                        or MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT
                    ),
                )

    def test_a_successful_drain_stops_the_limit_and_closes(self):
        host = self.host(waiting=4)
        self.drain(host, True)
        self.assertEqual(
            host.events,
            [
                "unwatch",
                ("request_shutdown", host._on_collaboration_shutdown_complete),
            ],
        )

    def test_one_close_asks_for_the_stop_once_however_often_it_is_answered(self):
        host = self.host(waiting=4, closing_anyway=True)
        host._on_shutdown_attempt_drained = lambda *answer: (
            MainWindow._on_shutdown_attempt_drained(host, *answer)
        )
        MainWindow._begin_application_shutdown(host)
        (answer,) = [event[1] for event in host.events if event[0] == "drain"]
        host.events.clear()
        MainWindow._on_shutdown_save_wait_expired(host)
        answer(True, "")
        self.assertEqual(
            [event for event in host.events if event[0] == "request_shutdown"],
            [("request_shutdown", host._on_collaboration_shutdown_complete)],
        )


class MainWindowAbandonedCloseTests(sql_coordinator._SecondPassBase):
    """A close that stopped waiting for a slow save, over the real SQL coordinator,
    close guard and delayed saves. Worker turns and timers run by hand."""

    def setUp(self):
        super().setUp()
        _app()
        self.log = []
        self.timers = []
        self.coordinator, self.first = self.ready_coordinator()
        self.second = self.add_ready_runtime(self.coordinator, "SECOND", 9)
        self.deferred = DeferredPersistenceManager(
            SimpleNamespace(is_expected_deferred_write_blocked=lambda *_args: False),
            SimpleNamespace(uses_sql_workspace=lambda _path: False),
        )
        self.addCleanup(_a3_delete, self.deferred)
        self.addCleanup(self.deferred.cleanup)
        self.guard = WaitingChangesCloseGuard(self.coordinator, self.deferred)
        self.addCleanup(_a3_delete, self.guard)
        self.addCleanup(self.guard.stop_watching_shutdown)
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._shutdown_deferred_callbacks = {}
        window._close_guard = self.guard
        window._deferred_persistence_manager = self.deferred
        window.handlers = SimpleNamespace(
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            ),
            ui_event=SimpleNamespace(
                capture_current_page_state_for_shutdown=lambda: None
            ),
        )
        window.app_controller = SimpleNamespace(
            get_service=_strict_service(
                "sql_collaboration_coordinator", self.coordinator
            )
        )
        window._detached_plan_windows = lambda: ()
        window.get_mesh_window = lambda: None
        window.hide = lambda: self.log.append("hide")
        window.show = lambda: self.log.append("show")
        self.window = window
        self.panel = StatusPanel()
        self.addCleanup(self.panel.deleteLater)
        ui = UIEventCoordinator.__new__(UIEventCoordinator)
        ui._status_panel = self.panel
        self.coordinator._event_bus.subscribe(
            AppEvents.SLOW_SAVE_STATE_CHANGED, ui._on_slow_save_state_changed
        )
        for patcher in (
            patch.object(
                self.coordinator,
                "request_shutdown",
                lambda _callback: self.log.append("stop"),
            ),
            patch.object(
                QtCore.QTimer,
                "singleShot",
                side_effect=lambda _delay, callback: self.timers.append(callback),
            ),
            patch.object(
                main_window_module,
                "show_error",
                lambda _parent, _title, message: self.log.append(message),
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save(self, runtime, label):
        generation = self.coordinator.queue_request(
            sql_coordinator._placement_request(runtime.database_id, label),
            lambda: (
                self.log.append(f"saved {label}")
                or sql_coordinator._committed_execution("1")
            ),
            lambda result: self.log.append(
                (label, result.outcome_status, result.message)
            ),
        )
        return generation != -1

    def delay(self, runtime, label):
        self.deferred.schedule(
            "setting",
            ("setting", runtime.database_id),
            label,
            lambda: self.save(runtime, label),
        )

    def run_timers(self):
        while self.timers:
            self.timers.pop(0)()

    def give_up_a_close_while_the_first_database_saves(self):
        self.save(self.first, "slow")
        MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.run_timers()
        self.guard._shutdown_timer.timeout.emit()
        self.assertEqual(
            self.log,
            ["hide", "show", MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED],
        )
        self.assertFalse(self.window._collaboration_shutdown_pending)
        self.log.clear()

    def finish_saves(self, runtime):
        self.coordinator._process_mutation_requests(runtime)

    def close_again(self):
        MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.run_timers()

    def saved(self):
        return [entry[6:] for entry in self.log if str(entry).startswith("saved ")]

    def slow_save_line(self):
        return any(
            label.text() == "Waiting for a save to finish" and not label.isHidden()
            for label in self.panel.findChildren(QtWidgets.QLabel)
        )

    def test_the_late_answer_of_an_abandoned_close_does_not_end_the_next_close(self):
        self.give_up_a_close_while_the_first_database_saves()
        self.delay(self.second, "later")
        MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.run_timers()
        self.finish_saves(self.first)
        self.assertEqual(
            self.log,
            ["hide", "saved slow", ("slow", MutationOutcomeStatus.COMMITTED, "")],
        )
        self.assertTrue(self.window._collaboration_shutdown_pending)
        self.finish_saves(self.second)
        self.assertEqual(
            self.log[3:],
            ["saved later", ("later", MutationOutcomeStatus.COMMITTED, ""), "stop"],
        )

    def test_a_late_answer_before_the_next_close_saves_its_changes_is_ignored(self):
        self.give_up_a_close_while_the_first_database_saves()
        self.delay(self.second, "later")
        MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.finish_saves(self.first)
        self.assertNotIn("stop", self.log)
        self.run_timers()
        self.assertNotIn("stop", self.log)
        self.finish_saves(self.second)
        self.assertEqual(
            self.log[-3:],
            ["saved later", ("later", MutationOutcomeStatus.COMMITTED, ""), "stop"],
        )

    def test_edits_after_the_wait_limit_are_accepted_and_sent_after_the_slow_save(self):
        self.give_up_a_close_while_the_first_database_saves()
        self.assertTrue(self.save(self.first, "second"))
        self.assertTrue(self.save(self.first, "third"))
        self.assertTrue(self.save(self.second, "elsewhere"))
        self.assertEqual(self.log, [])
        self.finish_saves(self.second)
        self.assertEqual(self.saved(), ["elsewhere"])
        for _ in range(3):
            self.finish_saves(self.first)
        self.assertEqual(self.saved(), ["elsewhere", "slow", "second", "third"])
        self.assertNotIn("stop", self.log)

    def test_a_second_close_waits_for_the_slow_save_and_the_queued_edits(self):
        self.give_up_a_close_while_the_first_database_saves()
        self.save(self.first, "queued")
        self.close_again()
        self.assertTrue(self.guard._shutdown_timer.isActive())
        self.finish_saves(self.first)
        self.assertEqual(self.saved(), ["slow"])
        self.assertNotIn("stop", self.log)
        self.finish_saves(self.first)
        self.assertEqual(self.saved(), ["slow", "queued"])
        self.assertEqual(self.log[-1], "stop")
        self.assertEqual(self.log.count("stop"), 1)

    def test_a_second_close_can_be_given_up_too(self):
        self.give_up_a_close_while_the_first_database_saves()
        self.save(self.first, "queued")
        self.close_again()
        self.guard._shutdown_timer.timeout.emit()
        self.assertEqual(
            self.log,
            ["hide", "show", MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED],
        )
        self.assertTrue(self.save(self.first, "last"))
        self.finish_saves(self.first)
        self.assertTrue(self.slow_save_line())
        self.finish_saves(self.first)
        self.assertFalse(self.slow_save_line())
        self.finish_saves(self.first)
        self.assertEqual(self.saved(), ["slow", "queued", "last"])
        self.assertNotIn("stop", self.log)
        self.close_again()
        self.assertEqual(self.log[-1], "stop")

    def test_a_failed_save_the_abandoned_close_saw_still_stops_the_next_close(self):
        self.coordinator.queue_request(
            sql_coordinator._placement_request(self.first.database_id, "refused"),
            Mock(side_effect=ValueError("refused")),
            lambda result: self.log.append(result.outcome_status),
        )
        self.save(self.first, "slow")
        self.close_again()
        self.finish_saves(self.first)
        self.guard._shutdown_timer.timeout.emit()
        self.finish_saves(self.first)
        self.log.clear()
        self.close_again()
        self.assertNotIn("stop", self.log)
        self.assertIn("1 change was not saved", self.log[-1])
        self.log.clear()
        self.close_again()
        self.assertEqual(self.log, ["hide", "stop"])

    def test_giving_up_a_close_leaves_a_file_waiting_for_the_same_save(self):
        unloaded = []
        self.save(self.first, "slow")
        self.coordinator.drain_database_mutations_async(
            self.first.database_id,
            lambda success, message: unloaded.append((success, message)),
        )
        self.close_again()
        self.guard._shutdown_timer.timeout.emit()
        self.assertEqual(unloaded, [])
        self.finish_saves(self.first)
        self.assertEqual(unloaded, [(True, "")])
        self.assertTrue(self.save(self.first, "after"))
        self.assertNotIn("stop", self.log)

    def refuse_a_setting_of_another_file(self):
        self.deferred.schedule(
            "setting", ("setting", "other.mdb"), "refused setting", lambda: False
        )

    def answer_refused_settings(self, *answers):
        self.window.close = lambda: MainWindow.closeEvent(self.window, FakeCloseEvent())
        answers = iter(answers)

        def answer(parent, count):
            self.assertIs(parent, self.window)
            self.log.append(f"asked {count}")
            return next(answers)

        patcher = patch.object(self.guard, "confirm_close_without_settings", answer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def refuse_an_access_setting(self):
        service = FakeProjectWriteService()
        service.fail_methods.add("save_page_invert")
        self.deferred._write_service = service
        self.deferred.schedule_page_invert("other.mdb", "p1", True)
        return service, "page invert"

    def refuse_an_sql_setting(self):
        self.second.stop_event.set()
        self.coordinator._runtimes.pop(self.second.database_id)
        self.delay(self.second, "sql setting")
        return None, "sql setting"

    def steps(self):
        return [entry for entry in self.log if isinstance(entry, str)]

    def test_a_setting_that_can_never_be_saved_offers_close_anyway(self):
        for refuse in (self.refuse_an_access_setting, self.refuse_an_sql_setting):
            with self.subTest(refuse.__name__):
                self.log.clear()
                _service, kind = refuse()
                self.answer_refused_settings(False, False, True)
                for _attempt in range(2):
                    self.close_again()
                    self.assertEqual(self.steps(), ["hide", "show", "asked 1"])
                    self.assertFalse(self.window._collaboration_shutdown_pending)
                    self.log.clear()
                with self.assertLogs("ost_visualizer", "WARNING") as logged:
                    self.close_again()
                self.assertEqual(
                    self.steps(), ["hide", "show", "asked 1", "hide", "stop"]
                )
                [lost] = [
                    line for line in logged.output if "gave up a waiting save" in line
                ]
                self.assertIn(kind, lost)
                self.assertIn(
                    "Closing anyway; not everything was saved", "".join(logged.output)
                )
                self.assertEqual(self.deferred.pending_count, 0)
                self.window._collaboration_shutdown_pending = False
                self.deferred.abort_shutdown()

    def test_a_refused_setting_is_saved_when_its_file_comes_back(self):
        service, _kind = self.refuse_an_access_setting()
        self.answer_refused_settings(False)
        self.close_again()
        service.fail_methods.clear()
        service.calls.clear()
        self.log.clear()
        self.close_again()
        self.assertEqual(service.calls, [("page_invert", "other.mdb", "p1", True)])
        self.assertEqual(self.log, ["hide", "stop"])

    def test_a_setting_held_after_the_close_began_is_asked_about_as_waiting(self):
        service = FakeProjectWriteService()
        self.deferred._write_service = service
        self.deferred.schedule_page_invert(self.first.database_id, "p1", True)
        self.answer_refused_settings()
        MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.deferred.hold_file(self.first.database_id)
        service.expected_deferred_write_blocked = True
        self.run_timers()
        self.assertEqual(self.steps(), ["hide", "show"])
        self.assertIn("1 change is waiting", self.guard.prompt.text())
        self.assertEqual(self.deferred.waiting_settings(), 1)
        self.guard.prompt.escapeButton().click()

    def test_close_anyway_for_a_refused_setting_still_asks_about_waiting_changes(self):
        self.refuse_a_setting_of_another_file()
        self.save(self.first, "waiting")

        def answer(_parent, _count):
            self.coordinator._keep_queued_writes(self.first)
            return True

        self.answer_refused_settings()
        self.guard.confirm_close_without_settings = answer
        self.close_again()
        self.assertNotIn("stop", self.log)
        self.assertIn("1 change is waiting", self.guard.prompt.text())
        self.guard.prompt.escapeButton().click()

    def close_with_work_and_a_plan_window_put_aside(self, during_the_close=None):
        def work():
            if not self.window._defer_during_application_shutdown("work", work):
                self.log.append("work done")

        plan = QtWidgets.QWidget()
        self.addCleanup(_a3_delete, plan)
        plan.show()
        self.window._detached_plan_windows = lambda: (plan,)
        MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.assertFalse(plan.isVisible())
        work()
        if during_the_close is not None:
            during_the_close()
        self.run_timers()
        return plan

    def assert_works_as_before_the_close(self, plan):
        self.run_timers()
        self.assertFalse(self.window._collaboration_shutdown_pending)
        self.assertTrue(plan.isVisible())
        self.assertEqual(self.log[-1], "work done")
        self.assertNotIn("stop", self.log)
        saved = []
        self.assertTrue(
            self.deferred.schedule(
                "setting",
                ("setting", "later.mdb"),
                "later",
                lambda: saved.append("later") or True,
            )
        )
        self.assertTrue(self.deferred._timer.isActive())
        self.assertTrue(self.deferred.flush_for_file("later.mdb"))
        self.assertEqual(saved, ["later"])

    def test_cancel_for_a_refused_setting_leaves_everything_as_before(self):
        self.refuse_a_setting_of_another_file()
        self.answer_refused_settings(False)
        plan = self.close_with_work_and_a_plan_window_put_aside()
        self.assert_works_as_before_the_close(plan)
        self.assertEqual(self.deferred.waiting_settings(), 1)

    def test_a_setting_lost_while_closing_leaves_everything_as_before(self):
        service = FakeProjectWriteService()
        service.expected_deferred_write_blocked = True
        self.deferred._write_service = service
        self.deferred.schedule_page_invert("other.mdb", "p1", True)
        plan = self.close_with_work_and_a_plan_window_put_aside()
        self.assertIn(
            MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT, self.log
        )
        self.assert_works_as_before_the_close(plan)

    def lose_a_setting(self):
        service = FakeProjectWriteService()
        service.expected_deferred_write_blocked = True
        self.deferred._write_service = service
        self.deferred.schedule_page_invert("other.mdb", "p1", True)

    def save_a_setting_uncertainly(self):
        self.deferred.schedule(
            "setting",
            ("setting", "uncertain.mdb"),
            "uncertain setting",
            Mock(side_effect=DatabaseCommitError("HY000")),
        )

    def test_a_close_stopped_by_an_uncertain_save_calls_only_refused_settings_lost(
        self,
    ):
        self.deferred.save_uncertain.connect(
            lambda db_path: self.log.append(f"uncertain {db_path}")
        )
        uncertain = "uncertain uncertain.mdb"
        lost = MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT
        for settings, told in (
            ([self.lose_a_setting], ["show", lost]),
            ([self.save_a_setting_uncertainly], [uncertain, "show"]),
            (
                [self.lose_a_setting, self.save_a_setting_uncertainly],
                [uncertain, "show", lost],
            ),
        ):
            with self.subTest([setting.__name__ for setting in settings]):
                for setting in settings:
                    setting()
                self.log.clear()
                self.close_again()
                self.assertEqual(self.log, ["hide", *told])
                self.assertFalse(self.window._collaboration_shutdown_pending)
                self.log.clear()
                self.close_again()
                self.assertEqual(self.log, ["hide", "stop"])
                self.window._collaboration_shutdown_pending = False
                self.deferred.abort_shutdown()

    def test_an_uncertain_save_and_a_setting_still_refused_ask_and_can_close(self):
        self.deferred.save_uncertain.connect(
            lambda db_path: self.log.append(f"uncertain {db_path}")
        )
        self.save_a_setting_uncertainly()
        self.refuse_a_setting_of_another_file()
        self.answer_refused_settings(True)
        self.close_again()
        self.assertEqual(
            self.log,
            ["hide", "uncertain uncertain.mdb", "show", "asked 1", "hide", "stop"],
        )

    def test_wait_after_the_connection_dropped_leaves_everything_as_before(self):
        self.save(self.first, "waiting")
        plan = self.close_with_work_and_a_plan_window_put_aside(
            lambda: self.coordinator._keep_queued_writes(self.first)
        )
        self.guard.prompt.escapeButton().click()
        self.assert_works_as_before_the_close(plan)

    def test_wait_after_close_anyway_leaves_everything_as_before(self):
        self.refuse_an_access_setting()
        self.save(self.first, "waiting")
        self.answer_refused_settings()

        def answer(_parent, _count):
            self.coordinator._keep_queued_writes(self.first)
            return True

        self.guard.confirm_close_without_settings = answer
        plan = self.close_with_work_and_a_plan_window_put_aside()
        self.guard.prompt.escapeButton().click()
        self.assert_works_as_before_the_close(plan)
        self.assertEqual(self.deferred.pending_count, 0)

    def test_a_slow_save_after_close_anyway_leaves_everything_as_before(self):
        self.refuse_a_setting_of_another_file()
        self.save(self.first, "slow")
        self.answer_refused_settings(True)
        plan = self.close_with_work_and_a_plan_window_put_aside()
        self.assertTrue(self.window._collaboration_shutdown_pending)
        self.assertFalse(plan.isVisible())
        self.guard._shutdown_timer.timeout.emit()
        self.assertIn(MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED, self.log)
        self.assert_works_as_before_the_close(plan)

    def test_close_anyway_closes_when_a_setting_of_another_file_is_refused(self):
        self.save(self.first, "waiting")
        self.coordinator._keep_queued_writes(self.first)
        self.refuse_a_setting_of_another_file()
        self.window.close = lambda: MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.window.close()
        [anyway] = [
            button
            for button in self.guard.prompt.buttons()
            if button.text() == WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY
        ]
        anyway.click()
        with self.assertLogs(main_window_module.logger, "WARNING") as logged:
            self.run_timers()
        self.assertIn(
            MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT,
            logged.records[0].getMessage(),
        )
        self.assertEqual(self.log, ["hide", "stop"])
        self.assertIsNone(self.guard.prompt)
        with self.assertNoLogs("ost_visualizer", "WARNING"):
            self.assertTrue(self.deferred.cleanup())
        self.assertFalse(self.deferred._timer.isActive())
        self.assertFalse(
            self.deferred.schedule("setting", ("setting", "x"), "late", lambda: True)
        )

    def test_close_anyway_with_only_an_uncertain_save_logs_no_refused_setting(self):
        self.save(self.first, "waiting")
        self.coordinator._keep_queued_writes(self.first)
        self.save_a_setting_uncertainly()
        self.window.close = lambda: MainWindow.closeEvent(self.window, FakeCloseEvent())
        self.window.close()
        [anyway] = [
            button
            for button in self.guard.prompt.buttons()
            if button.text() == WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY
        ]
        anyway.click()
        with self.assertLogs("ost_visualizer", "WARNING") as logged:
            self.run_timers()
        text = "\n".join(logged.output)
        self.assertIn("so it may be stored", text)
        self.assertNotIn(
            MAIN_WINDOW_MESSAGE_A_CRITICAL_DATABASE_SETTING_COULD_NOT, text
        )
        self.assertEqual(self.steps(), ["hide", "stop"])

    def test_the_status_bar_says_a_save_is_running_until_it_ends(self):
        self.panel.set_collaboration_state("healthy", "")
        self.panel.show_unsaved_change_notice("another message")
        self.save(self.first, "quick")
        self.finish_saves(self.first)
        self.save(self.first, "slow")
        self.close_again()
        self.assertFalse(self.slow_save_line())
        self.guard._shutdown_timer.timeout.emit()
        self.assertTrue(self.slow_save_line())
        self.assertEqual(self.panel.unsaved_change_label.text(), "another message")
        self.assertFalse(self.panel.unsaved_change_label.isHidden())
        self.assertFalse(self.panel.collaboration_label.isHidden())
        self.save(self.first, "queued")
        self.finish_saves(self.first)
        self.assertFalse(self.slow_save_line())
        self.assertEqual(self.panel.unsaved_change_label.text(), "another message")
        self.finish_saves(self.first)
        self.assertFalse(self.slow_save_line())

    def test_a_write_the_close_did_not_wait_for_does_not_keep_the_line(self):
        self.save(self.first, "slow")
        self.coordinator.queue_request(
            sql_coordinator._placement_request(
                self.first.database_id, "view", lifecycle_critical=False
            ),
            lambda: sql_coordinator._committed_execution("1"),
            lambda _result: None,
        )
        self.close_again()
        self.assertEqual(self.coordinator.saves_still_running(), 1)
        self.guard._shutdown_timer.timeout.emit()
        self.assertTrue(self.slow_save_line())
        self.finish_saves(self.first)
        self.assertFalse(self.slow_save_line())

    def test_a_file_still_waits_for_the_reconnect_after_a_close_was_given_up(self):
        self.give_up_a_close_while_the_first_database_saves()
        self.coordinator._keep_queued_writes(self.first)
        self.assertFalse(self.slow_save_line())
        unloaded = []
        self.coordinator.drain_database_mutations_async(
            self.first.database_id, lambda *answer: unloaded.append(answer)
        )
        self.assertEqual(unloaded, [])

    def test_a_file_still_waits_for_the_reconnect_after_a_close_drain_ended(self):
        closed = []
        self.coordinator.drain_all_mutations_async(
            lambda *answer: closed.append(answer)
        )
        self.assertEqual(closed, [(True, "")])
        self.save(self.first, "waiting")
        self.coordinator._keep_queued_writes(self.first)
        unloaded = []
        self.coordinator.drain_database_mutations_async(
            self.first.database_id, lambda *answer: unloaded.append(answer)
        )
        self.assertEqual(unloaded, [])

    def test_the_status_line_goes_only_when_both_databases_have_saved(self):
        announced = []
        self.coordinator._event_bus.subscribe(
            AppEvents.SLOW_SAVE_STATE_CHANGED,
            lambda **payload: announced.append(payload["running"]),
        )
        for order in ((self.first, self.second), (self.second, self.first)):
            with self.subTest(first_to_end=order[0].database_id):
                self.save(self.first, f"one {order[0].generation}")
                self.save(self.second, f"two {order[0].generation}")
                self.close_again()
                self.guard._shutdown_timer.timeout.emit()
                self.assertTrue(self.slow_save_line())
                self.finish_saves(order[0])
                self.assertTrue(self.slow_save_line())
                self.finish_saves(order[1])
                self.assertFalse(self.slow_save_line())
        self.assertEqual(announced, [True, False] * 2)

    def test_the_status_line_goes_when_the_database_is_closed(self):
        self.give_up_a_close_while_the_first_database_saves()
        self.assertTrue(self.slow_save_line())
        self.coordinator._detach_runtime(self.second.database_id, "closed")
        self.assertTrue(self.slow_save_line())
        self.coordinator._detach_runtime(self.first.database_id, "closed")
        self.assertFalse(self.slow_save_line())

    def test_closing_anyway_reports_the_saves_of_the_other_database_it_leaves(self):
        self.save(self.first, "waiting")
        self.coordinator._keep_queued_writes(self.first)
        self.save(self.second, "slow")
        self.save(self.second, "queued")
        MainWindow.closeEvent(self.window, FakeCloseEvent())
        box = self.guard.prompt
        self.assertIsNotNone(box)
        with self.assertLogs("ost_visualizer", "WARNING") as logged:
            [anyway] = [
                button
                for button in box.buttons()
                if button.text() == WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY
            ]
            with patch.object(
                self.window,
                "close",
                lambda: MainWindow.closeEvent(self.window, FakeCloseEvent()),
            ):
                anyway.click()
            self.run_timers()
            self.assertNotIn("stop", self.log)
            self.guard._shutdown_timer.timeout.emit()
        self.assertEqual(self.log[-1], "stop")
        self.assertIn(
            WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED_YET % 2,
            [record.getMessage() for record in logged.records],
        )


class MainWindowTakeoffPageNavigationTests(unittest.TestCase):
    def window(
        self, order, active, *, add_allowed=False, tab_active=False, add_result=True
    ):
        calls = []
        sidebar = SimpleNamespace(
            get_page_order=lambda: list(order),
            get_active_page_uid=lambda: active,
            go_next=lambda: calls.append("go_next"),
        )
        window = SimpleNamespace(
            takeoff_sidebar=sidebar,
            calls=calls,
            can_add_page_from_takeoff_tab=lambda: add_allowed,
            is_takeoff_tab_active=lambda: tab_active,
            handlers=SimpleNamespace(
                cover_sheet=SimpleNamespace(
                    add_blank_page_from_takeoff_tab=lambda: (
                        calls.append("add") or add_result
                    )
                ),
                ui_event=SimpleNamespace(
                    navigate_to_takeoff_page=lambda uid: calls.append(("navigate", uid))
                ),
            ),
        )
        window._can_go_takeoff_page = lambda direction: MainWindow._can_go_takeoff_page(
            window, direction
        )
        window._is_on_last_takeoff_page = lambda: MainWindow._is_on_last_takeoff_page(
            window
        )
        window.can_go_next_takeoff_page = lambda: MainWindow.can_go_next_takeoff_page(
            window
        )
        return window

    def test_paging_is_possible_only_inside_the_page_order(self):
        order = ["a", "b", "c"]
        for active, previous, following in (
            ("a", False, True),
            ("b", True, True),
            ("c", True, False),
            ("missing", False, False),
            (None, False, False),
        ):
            with self.subTest(active=active):
                window = self.window(order, active)
                self.assertIs(MainWindow._can_go_takeoff_page(window, -1), previous)
                self.assertIs(MainWindow._can_go_takeoff_page(window, 1), following)
                self.assertIs(MainWindow.can_go_previous_takeoff_page(window), previous)
        self.assertFalse(MainWindow._can_go_takeoff_page(self.window([], "a"), 1))
        self.assertFalse(MainWindow._can_go_takeoff_page(self.window(["a"], "a"), -1))
        self.assertFalse(MainWindow._can_go_takeoff_page(self.window(["a"], "a"), 1))

    def test_only_the_last_page_of_a_non_empty_order_is_last(self):
        last = MainWindow._is_on_last_takeoff_page
        self.assertIs(last(self.window(["a", "b"], "b")), True)
        self.assertIs(last(self.window(["a", "b"], "a")), False)
        self.assertIs(last(self.window(["a", "b"], "x")), False)
        self.assertIs(last(self.window([], "a")), False)
        self.assertIs(last(self.window(["a"], "a")), True)

    def test_next_on_the_last_page_needs_permission_and_the_takeoff_tab(self):
        cases = (
            (True, True, True),
            (True, False, False),
            (False, True, False),
            (False, False, False),
        )
        for add_allowed, tab_active, expected in cases:
            with self.subTest(add_allowed=add_allowed, tab_active=tab_active):
                window = self.window(
                    ["a", "b"], "b", add_allowed=add_allowed, tab_active=tab_active
                )
                self.assertIs(MainWindow.can_go_next_takeoff_page(window), expected)
        window = self.window(["a", "b"], "a")
        self.assertIs(MainWindow.can_go_next_takeoff_page(window), True)
        window = self.window(["a", "b"], "x", add_allowed=True, tab_active=True)
        self.assertIs(MainWindow.can_go_next_takeoff_page(window), False)

    def test_going_next_moves_on_adds_a_page_at_the_end_or_does_nothing(self):
        window = self.window(["a", "b"], "a")
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(window.calls, ["go_next"])
        window = self.window(["a", "b"], "b")
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(window.calls, [])
        window = self.window(["a", "b"], "b", add_allowed=True, tab_active=True)
        order = ["a", "b"]
        window.takeoff_sidebar.get_page_order = lambda: list(order)
        window.handlers.cover_sheet.add_blank_page_from_takeoff_tab = lambda: (
            window.calls.append("add") or order.append("c") or True
        )
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(window.calls, ["add", ("navigate", "c")])
        window = self.window(
            ["a", "b"], "b", add_allowed=True, tab_active=True, add_result=False
        )
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(window.calls, ["add"])

    def test_an_added_page_that_is_not_listed_yet_is_not_opened(self):
        order = ["a"]
        window = self.window(order, "a", add_allowed=True, tab_active=True)
        window.handlers.cover_sheet.add_blank_page_from_takeoff_tab = lambda: (
            window.calls.append("add") or order.clear() or True
        )
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(window.calls, ["add"])


class MainWindowImportProgressLabelTests(unittest.TestCase):
    def test_the_progress_label_names_a_single_file_or_counts_several(self):
        def args(*paths):
            return SimpleNamespace(files=[SimpleNamespace(path=path) for path in paths])

        label = MainWindow._project_file_import_progress_label
        self.assertEqual(label(args("C:/bids/a.ost")), "C:/bids/a.ost")
        self.assertEqual(label(args("a.ost", "b.ost")), "2 project files")
        self.assertEqual(label(args("a", "b", "c")), "3 project files")


class MainWindowTitleRefreshTests(unittest.TestCase):
    def _window(self, selected_file_path=None, bid_ref=None, bid=None):
        titles = []

        class UiState:
            @property
            def selected_file_path(self):
                return selected_file_path

            def get_selected_bid_ref(self):
                return bid_ref

        class ProjectData:
            def __init__(self):
                self.get_bid_calls = []

            def get_bid(self, ref):
                self.get_bid_calls.append(ref)
                return bid

        project_data = ProjectData()
        window = SimpleNamespace(
            ui_state_manager=UiState(),
            _project_data_service=project_data,
            setWindowTitle=titles.append,
        )
        return window, titles, project_data

    def test_refresh_uses_default_when_nothing_selected(self):
        window, titles, _project_data = self._window()
        MainWindow.refresh_window_title(window)
        self.assertEqual(titles, [MAIN_WINDOW_TITLE])

    def test_refresh_uses_selected_database_for_database_or_folder(self):
        window, titles, _project_data = self._window(
            selected_file_path=TEST_DB_PATH,
        )
        MainWindow.refresh_window_title(window)
        self.assertEqual(titles, [_database_title()])

    def test_refresh_uses_selected_bid_ref_and_loaded_bid_metadata(self):
        bid_ref = BidRef(TEST_DB_PATH, TEST_BID_UID)
        bid = Bid(uid=TEST_BID_UID, name=TEST_BID_NAME, bid_no=TEST_BID_NO)
        window, titles, project_data = self._window(bid_ref=bid_ref, bid=bid)
        MainWindow.refresh_window_title(window)
        self.assertEqual(project_data.get_bid_calls, [bid_ref])
        self.assertEqual(
            titles,
            [_bid_title(f"[{TEST_BID_NO}] {TEST_BID_NAME}")],
        )

    def test_orphaned_bid_uses_same_bid_title_format(self):
        bid_ref = BidRef(TEST_DB_PATH, "orphan-bid")
        bid = Bid(uid="orphan-bid", name="Orphaned Project", bid_no=7)
        window, titles, _project_data = self._window(bid_ref=bid_ref, bid=bid)
        MainWindow.refresh_window_title(window)
        self.assertEqual(titles, [_bid_title("[7] Orphaned Project")])

    def test_refresh_falls_back_to_database_title_when_bid_metadata_missing(self):
        bid_ref = BidRef(TEST_DB_PATH, "missing-bid")
        window, titles, _project_data = self._window(bid_ref=bid_ref, bid=None)
        MainWindow.refresh_window_title(window)
        self.assertEqual(titles, [_database_title()])

    def test_switching_from_bid_to_folder_removes_bid_prefix(self):
        titles = []
        bid_ref = BidRef(TEST_DB_PATH, TEST_BID_UID)
        bid = Bid(uid=TEST_BID_UID, name=TEST_BID_NAME, bid_no=TEST_BID_NO)

        class UiState:
            selected_file_path = TEST_DB_PATH

            def __init__(self):
                self.bid_ref = bid_ref

            def get_selected_bid_ref(self):
                return self.bid_ref

        class ProjectData:
            def get_bid(self, _ref):
                return bid

        window = SimpleNamespace(
            ui_state_manager=UiState(),
            _project_data_service=ProjectData(),
            setWindowTitle=titles.append,
        )
        MainWindow.refresh_window_title(window)
        window.ui_state_manager.bid_ref = None
        MainWindow.refresh_window_title(window)
        self.assertEqual(
            titles,
            [
                _bid_title(f"[{TEST_BID_NO}] {TEST_BID_NAME}"),
                _database_title(),
            ],
        )

    def test_bid_title_omits_zero_bid_number_and_blank_name(self):
        bid_ref = BidRef(TEST_DB_PATH, TEST_BID_UID)
        for bid, label in (
            (Bid(uid=TEST_BID_UID, name="Only Name", bid_no=0), "Only Name"),
            (Bid(uid=TEST_BID_UID, name="  ", bid_no=24), "[24]"),
            (Bid(uid=TEST_BID_UID, name="", bid_no=0), None),
        ):
            with self.subTest(bid_no=bid.bid_no, name=bid.name):
                window, titles, _project_data = self._window(bid_ref=bid_ref, bid=bid)
                MainWindow.refresh_window_title(window)
                self.assertEqual(
                    titles,
                    [_database_title() if label is None else _bid_title(label)],
                )

    def test_bid_title_uses_bid_database_not_selected_file_path(self):
        bid_ref = BidRef(r"C:\jobs\Other.mdb", TEST_BID_UID)
        bid = Bid(uid=TEST_BID_UID, name=TEST_BID_NAME, bid_no=TEST_BID_NO)
        window, titles, _project_data = self._window(
            selected_file_path=TEST_DB_PATH, bid_ref=bid_ref, bid=bid
        )
        MainWindow.refresh_window_title(window)
        self.assertEqual(
            titles,
            [_bid_title(f"[{TEST_BID_NO}] {TEST_BID_NAME}", "Other.mdb")],
        )

    def test_opened_database_title_uses_event_file_path(self):
        titles = []
        window = SimpleNamespace(setWindowTitle=titles.append)
        MainWindow.set_database_window_title(window, TEST_DB_PATH)
        MainWindow.set_database_window_title(window, None)
        self.assertEqual(titles, [_database_title(), MAIN_WINDOW_TITLE])


class MainWindowPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def tearDown(self):
        self.app.processEvents()

    def test_decode_workspace_geometry_rejects_corrupted_non_string_state(self):
        decoded = MainWindow._decode_workspace_geometry(123)
        self.assertTrue(decoded.isEmpty())
        self.assertTrue(MainWindow._decode_workspace_geometry("g\u00e9om").isEmpty())

    def test_decode_workspace_geometry_keeps_missing_state_and_decodes_base64(self):
        self.assertIsNone(MainWindow._decode_workspace_geometry(None))
        self.assertEqual(
            bytes(MainWindow._decode_workspace_geometry("c2F2ZWQ=")), b"saved"
        )

    def _page_navigation_window(self, *, allow_add, locked=False, bid=True, tab=1):
        window = MainWindow.__new__(MainWindow)
        window._config_model = SimpleNamespace(
            allow_add_page_from_takeoff_tab=allow_add
        )
        window.tab_widget = SimpleNamespace(currentIndex=lambda: tab)
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        window._project_data_service = SimpleNamespace(
            is_current_bid_locked=lambda: locked
        )
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: object() if bid else None
        )
        window.takeoff_sidebar = SimpleNamespace(
            get_page_order=lambda: ["p1", "p2"],
            get_active_page_uid=lambda: "p2",
        )
        return window

    def test_takeoff_next_page_add_requires_unlocked_selected_bid_on_takeoff_tab(self):
        self.assertTrue(
            MainWindow.can_go_next_takeoff_page(
                self._page_navigation_window(allow_add=True)
            )
        )
        for label, window in (
            ("locked bid", self._page_navigation_window(allow_add=True, locked=True)),
            ("no bid", self._page_navigation_window(allow_add=True, bid=False)),
            ("other tab", self._page_navigation_window(allow_add=True, tab=0)),
        ):
            with self.subTest(label):
                self.assertFalse(MainWindow.can_go_next_takeoff_page(window))

    def test_takeoff_next_page_does_not_navigate_when_add_page_fails(self):
        window = self._page_navigation_window(allow_add=True)
        window.handlers = SimpleNamespace(
            cover_sheet=SimpleNamespace(add_blank_page_from_takeoff_tab=lambda: False),
            ui_event=SimpleNamespace(
                navigate_to_takeoff_page=lambda _page_uid: self.fail(
                    "A failed add must not navigate"
                )
            ),
        )
        MainWindow.go_next_takeoff_page(window)

    def test_takeoff_next_page_allows_add_only_on_last_page_when_enabled(self):
        class FakePageCombo:
            def __init__(self, active_uid):
                self.active_uid = active_uid
                self.next_calls = 0

            def get_page_order(self):
                return ["p1", "p2"]

            def get_active_page_uid(self):
                return self.active_uid

            def go_next(self):
                self.next_calls += 1

        add_calls = []
        window = MainWindow.__new__(MainWindow)
        window._config_model = SimpleNamespace(allow_add_page_from_takeoff_tab=True)
        window.tab_widget = SimpleNamespace(currentIndex=lambda: 1)
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        window._project_data_service = SimpleNamespace(
            is_current_bid_locked=lambda: False
        )
        window.ui_state_manager = SimpleNamespace(get_selected_bid_ref=object)
        window.handlers = SimpleNamespace(
            cover_sheet=SimpleNamespace(
                add_blank_page_from_takeoff_tab=lambda: add_calls.append("add")
            )
        )
        window.takeoff_sidebar = FakePageCombo("p2")
        self.assertTrue(MainWindow.can_go_next_takeoff_page(window))
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(add_calls, ["add"])
        self.assertEqual(window.takeoff_sidebar.next_calls, 0)
        add_calls.clear()
        window.takeoff_sidebar = FakePageCombo("p1")
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(add_calls, [])
        self.assertEqual(window.takeoff_sidebar.next_calls, 1)

    def test_takeoff_next_page_does_not_offer_add_when_preference_disabled(self):
        window = MainWindow.__new__(MainWindow)
        window._config_model = SimpleNamespace(allow_add_page_from_takeoff_tab=False)
        window.tab_widget = SimpleNamespace(currentIndex=lambda: 1)
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        window._project_data_service = SimpleNamespace(
            is_current_bid_locked=lambda: False
        )
        window.ui_state_manager = SimpleNamespace(get_selected_bid_ref=object)
        window.takeoff_sidebar = SimpleNamespace(
            get_page_order=lambda: ["p1"],
            get_active_page_uid=lambda: "p1",
        )
        self.assertFalse(MainWindow.can_go_next_takeoff_page(window))

    def test_takeoff_next_page_adds_and_navigates_to_new_last_page(self):
        class FakePageCombo:
            def __init__(self):
                self.order = ["p1", "p2"]

            def get_page_order(self):
                return list(self.order)

            def get_active_page_uid(self):
                return "p2"

            def go_next(self):
                raise _last_page_add_path()

        navigations = []
        window = MainWindow.__new__(MainWindow)
        window._config_model = SimpleNamespace(allow_add_page_from_takeoff_tab=True)
        window.tab_widget = SimpleNamespace(currentIndex=lambda: 1)
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        window._project_data_service = SimpleNamespace(
            is_current_bid_locked=lambda: False
        )
        window.ui_state_manager = SimpleNamespace(get_selected_bid_ref=object)
        window.takeoff_sidebar = FakePageCombo()

        def add_page():
            window.takeoff_sidebar.order.append("p3")
            return True

        def navigate_to_takeoff_page(page_uid):
            return navigations.append(page_uid)

        window.handlers = SimpleNamespace(
            cover_sheet=SimpleNamespace(add_blank_page_from_takeoff_tab=add_page),
            ui_event=SimpleNamespace(navigate_to_takeoff_page=navigate_to_takeoff_page),
        )
        MainWindow.go_next_takeoff_page(window)
        self.assertEqual(navigations, ["p3"])

    def test_main_window_applies_new_plan_view_preferences(self):
        class FakePlanView:
            def __init__(self):
                self.calls = []

            def set_roping_selection_method(self, value):
                self.calls.append(("roping", value))

            def set_inactive_object_color(self, value):
                self.calls.append(("inactive", value))

            def set_disable_high_resolution_images(self, value):
                self.calls.append(("high_res", value))

            def set_intelligent_paste_enabled(self, value):
                self.calls.append(("paste", value))

            def set_advanced_mouse_controls_enabled(self, value):
                self.calls.append(("mouse", value))

            def set_default_auto_zoom_level(self, value):
                self.calls.append(("auto_zoom", value))

            def set_full_window_crosshairs(self, enabled, color, line_thickness):
                self.calls.append(("crosshair", enabled, color, line_thickness))

            def set_mouse_snap_angles(self, unpressed_angle, pressed_angle):
                self.calls.append(("snap_angles", unpressed_angle, pressed_angle))

            def set_snap_preferences(
                self,
                *,
                snap_to_grid_enabled,
                snap_to_grid_threshold_px,
                snap_to_pdf_lines_enabled,
                snap_to_pdf_lines_threshold_px,
                snap_to_takeoffs_enabled,
                snap_to_takeoffs_threshold_px,
                snap_to_right_angle_enabled,
                snap_to_right_angle_threshold_px,
            ):
                snap_options = {
                    "snap_to_grid_enabled": snap_to_grid_enabled,
                    "snap_to_grid_threshold_px": snap_to_grid_threshold_px,
                    "snap_to_pdf_lines_enabled": snap_to_pdf_lines_enabled,
                    "snap_to_pdf_lines_threshold_px": snap_to_pdf_lines_threshold_px,
                    "snap_to_takeoffs_enabled": snap_to_takeoffs_enabled,
                    "snap_to_takeoffs_threshold_px": snap_to_takeoffs_threshold_px,
                    "snap_to_right_angle_enabled": snap_to_right_angle_enabled,
                    "snap_to_right_angle_threshold_px": snap_to_right_angle_threshold_px,
                }
                self.calls.append(("snap_preferences", snap_options))

        class FakeDetachedWindow:
            def __init__(self):
                self.calls = []

            def apply_config_preferences(self, *args, **call_options):
                config_options = bound_call_options(
                    DetachedPageViewWindow.apply_config_preferences,
                    *args,
                    **call_options,
                )
                self.calls.append(asdict(config_options["preferences"]))

        annotation_window = FakeDetachedWindow()
        view_window = FakeDetachedWindow()
        config_model = ConfigAggregate(
            _preferences_support_FakeConfigRepository(
                Config(
                    show_toolbar_text=False,
                    display_page_index_with_sheet_name=True,
                    display_sheet_number_with_sheet_name=True,
                    roping_selection_method="inclusive",
                    inactive_object_color="#2468ac",
                    disable_high_resolution_images=True,
                    enable_intelligent_paste=False,
                    enable_advanced_mouse_controls=False,
                    use_full_window_crosshairs=True,
                    crosshair_color="#123456",
                    crosshair_line_thickness=4,
                    mouse_unpressed_snap_angle=30,
                    mouse_pressed_snap_angle=45,
                    **_preferences_support_SNAP_PREF_UPDATE,
                    default_auto_zoom_level=125,
                    show_edges=True,
                )
            )
        )
        edge_calls = []

        class FakeViewer:
            def set_edges_visible(self, visible):
                edge_calls.append(visible)

            def set_tower_crane_visible(self, visible):
                pass

            def set_plan_texture_quality(self, quality):
                pass

        class FakeWindow:
            def __init__(self):
                self._config_model = config_model
                self.takeoff_sidebar = None
                self.plan_view = FakePlanView()
                self.cover_sheet_button = QtWidgets.QToolButton()
                self.cover_sheet_button.setToolButtonStyle(
                    QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
                )
                self.annotation_style_refreshes = 0
                self.opengl_viewer = FakeViewer()

            def get_mesh_window(self):
                return None

            def get_workspace_toolbars(self):
                return []

            def get_toolbar_text_buttons(self):
                return [self.cover_sheet_button]

            def get_annotation_window(self):
                return annotation_window

            def get_view_window(self):
                return view_window

            def _refresh_annotation_style_controls(self):
                self.annotation_style_refreshes += 1

        window = FakeWindow()
        MainWindow.apply_config_preferences(window)
        self.assertEqual(edge_calls, [True])
        self.assertEqual(window.annotation_style_refreshes, 1)
        self.assertEqual(
            window.cover_sheet_button.toolButtonStyle(),
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly,
        )
        self.assertEqual(
            window.plan_view.calls,
            [
                ("roping", "inclusive"),
                ("inactive", "#2468ac"),
                ("high_res", True),
                ("paste", False),
                ("mouse", False),
                ("auto_zoom", 125),
                ("crosshair", True, "#123456", 4),
                ("snap_angles", 30, 45),
                (
                    "snap_preferences",
                    _preferences_support_SNAP_PREF_UPDATE,
                ),
            ],
        )
        expected_detached = {
            "show_page_index": True,
            "show_sheet_number": True,
            "roping_selection_method": "inclusive",
            "inactive_object_color": "#2468ac",
            "disable_high_resolution_images": True,
            "intelligent_paste_enabled": False,
            "advanced_mouse_controls_enabled": False,
            "default_auto_zoom_level": 125,
            "use_full_window_crosshairs": True,
            "crosshair_color": "#123456",
            "crosshair_line_thickness": 4,
            "mouse_unpressed_snap_angle": 30,
            "mouse_pressed_snap_angle": 45,
            **_preferences_support_SNAP_PREF_UPDATE,
        }
        self.assertEqual(annotation_window.calls, [expected_detached])
        self.assertEqual(view_window.calls, [expected_detached])


class MainWindowCreationDialogIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_shutdown_cannot_destroy_creation_owner_while_setup_is_pending(self):

        host = SimpleNamespace(
            handlers=SimpleNamespace(
                file_ops=SimpleNamespace(
                    maintenance_pending=False,
                    sql_creation_pending=True,
                )
            )
        )
        event = QtGui.QCloseEvent()
        MainWindow.closeEvent(host, event)
        self.assertFalse(event.isAccepted())


class MainWindowStartupImportTests(unittest.TestCase):
    def test_current_project_import_target_uses_selected_database_for_duplicate_uid(
        self,
    ):
        hierarchy = HierarchyData(
            loaded_files=[
                HierarchyFileEntry(
                    file_path="first.mdb",
                    bid_projects={"1": HierarchyProjectInfo(name="First")},
                ),
                HierarchyFileEntry(
                    file_path="second.mdb",
                    bid_projects={"1": HierarchyProjectInfo(name="Second")},
                ),
            ]
        )
        window = SimpleNamespace(
            ui_state_manager=SimpleNamespace(
                get_selected_bid_ref=lambda: None,
                selected_project_uid="1",
                selected_file_path="second.mdb",
            ),
            _project_data_service=SimpleNamespace(
                get_hierarchy=lambda: hierarchy,
                get_current_file_path=lambda: "first.mdb",
            ),
        )
        target = MainWindow._current_project_import_target(window)
        self.assertEqual(target.file_path, "second.mdb")
        self.assertEqual(target.project_uid, "1")

    def test_current_project_import_target_prefers_bid_then_file_then_loaded_file(
        self,
    ):
        hierarchy = HierarchyData(loaded_files=[])
        bid_ref = BidRef("bid.mdb", "7")

        def window(selected_bid_ref, selected_project_uid, selected_file_path):
            return SimpleNamespace(
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: selected_bid_ref,
                    selected_project_uid=selected_project_uid,
                    selected_file_path=selected_file_path,
                ),
                _project_data_service=SimpleNamespace(
                    get_hierarchy=lambda: hierarchy,
                    get_current_file_path=lambda: "current.mdb",
                    find_project_uid_for_bid=lambda _ref: "bid-project",
                ),
            )

        bid_target = MainWindow._current_project_import_target(
            window(bid_ref, "ignored", "selected.mdb")
        )
        self.assertEqual(
            (bid_target.file_path, bid_target.project_uid), ("bid.mdb", "bid-project")
        )
        file_target = MainWindow._current_project_import_target(
            window(None, None, "selected.mdb")
        )
        self.assertEqual(
            (file_target.file_path, file_target.project_uid), ("selected.mdb", None)
        )
        unresolved_project_target = MainWindow._current_project_import_target(
            window(None, "missing-project", "selected.mdb")
        )
        self.assertEqual(
            (
                unresolved_project_target.file_path,
                unresolved_project_target.project_uid,
            ),
            ("selected.mdb", None),
        )
        current_target = MainWindow._current_project_import_target(
            window(None, None, None)
        )
        self.assertEqual(
            (current_target.file_path, current_target.project_uid),
            ("current.mdb", None),
        )

    def test_startup_import_waits_for_config_load_and_main_window_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.ost"
            source.write_text("ost")
            window = _startup_import__startup_import_window()
            window._pending_project_file_args.append(
                _startup_import__project_file_args(source)
            )
            timer = _startup_import_FakeTimerQueue()
            original_single_shot = main_window_module.QtCore.QTimer.singleShot
            try:
                main_window_module.QtCore.QTimer.singleShot = timer.singleShot
                MainWindow._schedule_pending_project_file_imports(window)
                self.assertEqual(timer.callbacks, [])
                window._startup_load_complete = True
                MainWindow._schedule_pending_project_file_imports(window)
                self.assertEqual(timer.callbacks, [])
                MainWindow._mark_main_window_ready(window)
            finally:
                main_window_module.QtCore.QTimer.singleShot = original_single_shot
            self.assertTrue(window._main_window_ready)
            self.assertEqual(
                timer.callbacks, [window._run_pending_project_file_imports]
            )
            self.assertTrue(window._project_file_import_scheduled)

    def test_startup_load_does_not_schedule_import_before_main_window_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.ost"
            source.write_text("ost")
            window = _startup_import__startup_import_window()
            window._pending_project_file_args.append(
                _startup_import__project_file_args(source)
            )
            window.app_controller = SimpleNamespace(
                load_files_from_config=lambda: ["target.mdb"],
                has_any_databases=lambda: True,
            )
            window.handlers = SimpleNamespace(
                ui_event=SimpleNamespace(sync_after_startup_load=lambda: None)
            )
            window._workspace_state_coordinator = SimpleNamespace(
                restore_deferred_state=lambda: None
            )
            timer = _startup_import_FakeTimerQueue()
            original_single_shot = main_window_module.QtCore.QTimer.singleShot
            try:
                main_window_module.QtCore.QTimer.singleShot = timer.singleShot
                MainWindow._load_files_from_config(window)
            finally:
                main_window_module.QtCore.QTimer.singleShot = original_single_shot
            self.assertTrue(window._startup_load_complete)
            self.assertEqual(
                timer.callbacks,
                [window._restore_deferred_workspace_state],
            )
            self.assertFalse(window._project_file_import_scheduled)

    def test_ready_startup_import_batches_pending_args_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            first = root / "first.ost"
            second = root / "second.osp"
            first.write_text("ost")
            second.write_text("osp")
            window = _startup_import__startup_import_window()
            window._startup_load_complete = True
            window._main_window_ready = True
            execute_calls = []
            refresh_calls = []
            flush_calls = []
            selections = []
            summaries = []
            target = import_args_use_case.ProjectImportTarget("target.mdb")
            window._import_project_files_from_args = SimpleNamespace(
                resolve_target=lambda _current_target: target,
                uses_async_import=lambda _target: False,
                execute_imports=lambda args, target, refresh_after_import=True: (
                    execute_calls.append((args, target, refresh_after_import))
                    or import_args_use_case.ProjectFileImportBatchResult(
                        results=[
                            import_args_use_case.ProjectFileImportResult(
                                source_path=args.files[0].path,
                                success=True,
                                message="Imported successfully.",
                            )
                        ],
                        target_db_path=target.file_path,
                        refresh_pending=True,
                    )
                ),
                refresh_import_result=lambda result: (
                    refresh_calls.append(result)
                    or import_args_use_case.ProjectFileImportBatchResult(
                        target_db_path=result.target_db_path
                    )
                ),
            )
            window._current_project_import_target = lambda: None
            window._deferred_persistence_manager = SimpleNamespace(
                flush_for_file=lambda path: flush_calls.append(path) or True
            )
            window._select_project_file_import_result = selections.append
            window._show_project_file_import_result = summaries.append
            timer = _startup_import_FakeTimerQueue()
            original_single_shot = main_window_module.QtCore.QTimer.singleShot
            original_progress_dialog = main_window_module.ProgressDialog
            try:
                _startup_import_FakeStartupProgressDialog.instances = []
                main_window_module.ProgressDialog = (
                    _startup_import_FakeStartupProgressDialog
                )
                main_window_module.QtCore.QTimer.singleShot = timer.singleShot
                MainWindow.enqueue_project_file_args(
                    window, _startup_import__project_file_args(first)
                )
                MainWindow.enqueue_project_file_args(
                    window, _startup_import__project_file_args(second)
                )
                self.assertEqual(
                    timer.callbacks, [window._run_pending_project_file_imports]
                )
                timer.callbacks.pop(0)()
            finally:
                main_window_module.ProgressDialog = original_progress_dialog
                main_window_module.QtCore.QTimer.singleShot = original_single_shot
            self.assertEqual(len(execute_calls), 1)
            self.assertIs(execute_calls[0][1], target)
            self.assertFalse(execute_calls[0][2])
            self.assertEqual(
                [item.path for item in execute_calls[0][0].files],
                [str(first), str(second)],
            )
            self.assertEqual(flush_calls, ["target.mdb"])
            self.assertEqual(len(refresh_calls), 1)
            self.assertEqual(len(selections), 1)
            self.assertEqual(len(summaries), 1)
            self.assertEqual(
                len(_startup_import_FakeStartupProgressDialog.instances), 1
            )
            self.assertIs(
                _startup_import_FakeStartupProgressDialog.instances[0].parent, window
            )
            self.assertEqual(
                _startup_import_FakeStartupProgressDialog.instances[0].label_text,
                PROGRESS_DIALOG_LABEL_IMPORTING,
            )
            self.assertFalse(window._pending_project_file_args)
            self.assertFalse(window._project_file_import_scheduled)
            self.assertFalse(window._project_file_import_running)

    def test_queued_startup_load_is_ignored_after_shutdown_starts(self):
        window = _startup_import__startup_import_window()
        window._collaboration_shutdown_pending = True
        window.app_controller = SimpleNamespace(
            load_files_from_config=lambda: self.fail(
                "Startup database loading must not begin during shutdown"
            )
        )
        MainWindow._load_files_from_config(window)
        self.assertFalse(window._startup_load_complete)
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["load_files_from_config"]
        )

    def test_queued_startup_load_replays_when_shutdown_is_aborted(self):
        window = _startup_import__startup_import_window()
        window._collaboration_shutdown_pending = True
        loads = []
        shown = []
        restores = []
        window.app_controller = SimpleNamespace(
            load_files_from_config=lambda: loads.append(True) or ["target.mdb"],
            has_any_databases=lambda: True,
            get_service=_abandonable_collaboration,
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(sync_after_startup_load=lambda: None)
        )
        window._workspace_state_coordinator = SimpleNamespace(
            restore_deferred_state=lambda: restores.append(True)
        )
        window.show = lambda: shown.append(True)
        timer = _startup_import_FakeTimerQueue()
        original_single_shot = main_window_module.QtCore.QTimer.singleShot
        original_show_critical = main_window_module.show_error
        try:
            main_window_module.QtCore.QTimer.singleShot = timer.singleShot
            main_window_module.show_error = lambda *_args, **_options: None
            MainWindow._load_files_from_config(window)
            self.assertEqual(loads, [])
            MainWindow._on_shutdown_mutation_drain_complete(
                window, False, "shutdown aborted"
            )
            while timer.callbacks:
                timer.callbacks.pop(0)()
        finally:
            main_window_module.QtCore.QTimer.singleShot = original_single_shot
            main_window_module.show_error = original_show_critical
        self.assertEqual(shown, [True])
        self.assertEqual(loads, [True])
        self.assertEqual(restores, [True])
        self.assertTrue(window._startup_load_complete)

    def test_aborted_shutdown_replays_startup_load_before_main_window_show(self):
        window = _startup_import__startup_import_window()
        window._collaboration_shutdown_pending = True
        calls = []
        window._needs_create_database_prompt = False
        window._update_service = None
        window.app_controller = SimpleNamespace(
            load_files_from_config=lambda: calls.append("load") or [],
            has_any_databases=lambda: False,
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(sync_after_startup_load=lambda: None)
        )
        window._workspace_state_coordinator = SimpleNamespace(
            show_main_window=lambda: calls.append("show"),
            restore_deferred_state=lambda: calls.append("restore"),
        )
        window.raise_ = lambda: None
        window.activateWindow = lambda: None
        window._prompt_create_database = lambda: calls.append("prompt")
        timer = _startup_import_FakeTimerQueue()
        original_single_shot = main_window_module.QtCore.QTimer.singleShot
        try:
            main_window_module.QtCore.QTimer.singleShot = timer.singleShot
            MainWindow._show_main_window(window)
            MainWindow._load_files_from_config(window)
            window._collaboration_shutdown_pending = False
            MainWindow._resume_shutdown_deferred_callbacks(window)
            while timer.callbacks:
                timer.callbacks.pop(0)()
        finally:
            main_window_module.QtCore.QTimer.singleShot = original_single_shot
        self.assertEqual(calls[:2], ["load", "show"])
        self.assertEqual(calls.count("prompt"), 1)

    def test_deferred_workspace_restore_waits_for_tentative_shutdown(self):
        window = _startup_import__startup_import_window()
        restores = []
        window.app_controller = SimpleNamespace(
            load_files_from_config=lambda: ["target.mdb"],
            has_any_databases=lambda: True,
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(sync_after_startup_load=lambda: None)
        )
        window._workspace_state_coordinator = SimpleNamespace(
            restore_deferred_state=lambda: restores.append(True)
        )
        timer = _startup_import_FakeTimerQueue()
        original_single_shot = main_window_module.QtCore.QTimer.singleShot
        try:
            main_window_module.QtCore.QTimer.singleShot = timer.singleShot
            MainWindow._load_files_from_config(window)
            window._collaboration_shutdown_pending = True
            timer.callbacks.pop(0)()
        finally:
            main_window_module.QtCore.QTimer.singleShot = original_single_shot
        self.assertEqual(restores, [])
        self.assertEqual(
            list(window._shutdown_deferred_callbacks),
            ["restore_deferred_workspace_state"],
        )

    def test_queued_main_window_show_is_ignored_after_shutdown_starts(self):
        window = _startup_import__startup_import_window()
        window._collaboration_shutdown_pending = True
        window._workspace_state_coordinator = SimpleNamespace(
            show_main_window=lambda: self.fail(
                "A queued startup callback must not reshow the closing window"
            )
        )
        MainWindow._show_main_window(window)
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["show_main_window"]
        )

    def test_main_window_show_without_update_service_or_prompt_schedules_nothing(
        self,
    ):
        window = _startup_import__startup_import_window()
        window._workspace_state_coordinator = SimpleNamespace(
            show_main_window=lambda: None
        )
        window.raise_ = lambda: None
        window.activateWindow = lambda: None
        window._update_service = None
        window._needs_create_database_prompt = False
        timer = _startup_import_FakeTimerQueue()
        with patch.object(QtCore.QTimer, "singleShot", timer.singleShot):
            MainWindow._show_main_window(window)
        self.assertEqual(timer.callbacks, [])

    def test_queued_create_database_prompt_is_ignored_after_shutdown_starts(self):
        window = _startup_import__startup_import_window()
        window._collaboration_shutdown_pending = True
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda _feature: self.fail(
                "A queued database prompt must not inspect access during shutdown"
            )
        )
        MainWindow._prompt_create_database(window)
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["prompt_create_database"]
        )

    def test_create_database_prompt_without_access_never_opens_the_dialog(self):
        window = _startup_import__startup_import_window()
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: False)
        with patch.object(
            main_window_module,
            "CreateDatabaseDialog",
            side_effect=AssertionError("Denied access must not open the dialog"),
        ):
            MainWindow._prompt_create_database(window)

    def test_a_cancelled_database_prompt_creates_nothing_and_releases_the_dialog(self):
        window = _startup_import__startup_import_window()
        asked = []
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda feature: asked.append(feature) or True
        )
        window.icon_provider = object()
        window._create_database_with_progress = lambda: self.fail(
            "A cancelled prompt must not create a database"
        )
        dialog = Mock()
        dialog.exec.return_value = QtWidgets.QDialog.DialogCode.Rejected
        with (
            patch.object(
                main_window_module, "CreateDatabaseDialog", return_value=dialog
            ) as factory,
            patch.object(main_window_module, "isValid", return_value=True),
            patch.object(main_window_module, "show_warning") as warning,
        ):
            MainWindow._prompt_create_database(window)
        factory.assert_called_once_with(window.icon_provider, window)
        dialog.deleteLater.assert_called_once_with()
        warning.assert_not_called()
        self.assertEqual(asked, [Feature.CREATE_DATABASE])

    def test_create_database_prompt_does_not_continue_when_shutdown_starts_in_dialog(
        self,
    ):
        window = _startup_import__startup_import_window()
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        window.icon_provider = object()
        window._create_database_with_progress = lambda: self.fail(
            "Database creation must not begin after shutdown starts"
        )

        class ShutdownDialog:
            deleted = False

            def __init__(self, _icon_provider, _parent):
                pass

            def exec(self):
                window._collaboration_shutdown_pending = True
                return main_window_module.QtWidgets.QDialog.DialogCode.Accepted

            def deleteLater(self):
                type(self).deleted = True

        original_dialog = main_window_module.CreateDatabaseDialog
        try:
            main_window_module.CreateDatabaseDialog = ShutdownDialog
            MainWindow._prompt_create_database(window)
        finally:
            main_window_module.CreateDatabaseDialog = original_dialog
        self.assertTrue(ShutdownDialog.deleted)
        self.assertEqual(
            list(window._shutdown_deferred_callbacks),
            ["create_database_after_prompt"],
        )

    def test_create_database_prompt_completes_normally_before_shutdown(self):
        window = _startup_import__startup_import_window()
        window.icon_provider = object()
        window._create_database_with_progress = lambda: "new.mdb"
        window._file_loading_service = SimpleNamespace(
            load_file=lambda path: SimpleNamespace(success=True, file_path=path)
        )
        published = []
        window.event_bus = SimpleNamespace(
            publish=lambda event, **payload: published.append((event, payload))
        )

        class AcceptedDialog:
            deleted = False

            def __init__(self, _icon_provider, _parent):
                pass

            def exec(self):
                return main_window_module.QtWidgets.QDialog.DialogCode.Accepted

            def deleteLater(self):
                type(self).deleted = True

        original_dialog = main_window_module.CreateDatabaseDialog
        try:
            main_window_module.CreateDatabaseDialog = AcceptedDialog
            MainWindow._prompt_create_database(window)
        finally:
            main_window_module.CreateDatabaseDialog = original_dialog
        self.assertTrue(AcceptedDialog.deleted)
        self.assertEqual(
            published,
            [(main_window_module.AppEvents.FILE_OPENED, {"file_path": "new.mdb"})],
        )

    def test_deferred_database_creation_revalidates_a_second_shutdown(self):
        window = _startup_import__startup_import_window()
        window._collaboration_shutdown_pending = True
        window._create_database_with_progress = lambda: self.fail(
            "Deferred database creation must revalidate shutdown ownership"
        )
        MainWindow._complete_create_database_prompt(window)
        self.assertIn(
            "create_database_after_prompt", window._shutdown_deferred_callbacks
        )

    def test_database_creation_does_not_load_when_shutdown_starts_in_progress(self):
        window = _startup_import__startup_import_window()
        loads = []

        def create_database():
            window._collaboration_shutdown_pending = True
            return "new.mdb"

        window._create_database_with_progress = create_database
        window._file_loading_service = SimpleNamespace(load_file=loads.append)
        MainWindow._complete_create_database_prompt(window)
        self.assertEqual(loads, [])
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["complete_created_database"]
        )

    def test_database_creation_failure_notice_waits_when_shutdown_starts_in_progress(
        self,
    ):
        window = _startup_import__startup_import_window()
        warnings = []

        def create_database():
            window._collaboration_shutdown_pending = True

        window._create_database_with_progress = create_database
        original_show_warning = main_window_module.show_warning
        try:
            main_window_module.show_warning = lambda *_args, **_options: (
                warnings.append(True)
            )
            MainWindow._complete_create_database_prompt(window)
        finally:
            main_window_module.show_warning = original_show_warning
        self.assertEqual(warnings, [])
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["complete_created_database"]
        )

    def test_database_creation_failure_warns_and_does_not_load(self):
        window = _startup_import__startup_import_window()
        warnings = []
        window._create_database_with_progress = lambda: None
        window._file_loading_service = SimpleNamespace(
            load_file=lambda _path: self.fail("A failed creation must not load")
        )
        with patch.object(
            main_window_module,
            "show_warning",
            lambda parent, title, message, *_details, **_options: warnings.append(
                (parent, title, message)
            ),
        ):
            MainWindow._complete_create_database_prompt(window)
        self.assertEqual(
            warnings,
            [
                (
                    window,
                    MAIN_WINDOW_TITLE_ERROR,
                    MAIN_WINDOW_MESSAGE_FAILED_TO_CREATE_THE_DATABASE,
                )
            ],
        )

    def test_a_created_database_that_cannot_be_opened_says_why(self):
        for reason, shown in (
            ("The file is in use.", "The file is in use."),
            ("", LOAD_FILE_USE_CASE_MESSAGE_FAILED_TO_LOAD_FILE),
        ):
            with self.subTest(reason=reason):
                operations = ProjectOperationsService(None, None)
                operations.configure_use_cases(
                    SimpleNamespace(last_error=reason, execute=lambda _path: False),
                    None,
                    None,
                    None,
                )
                window = _startup_import__startup_import_window()
                window._create_database_with_progress = lambda: "C:/jobs/New Jobs.mdb"
                window._file_loading_service = FileLoadingService(operations, None)
                window.event_bus = SimpleNamespace(
                    publish=lambda *_args, **_kwargs: self.fail(
                        "A failed load must not publish"
                    )
                )
                with patch.object(main_window_module, "show_warning") as warning:
                    MainWindow._complete_create_database_prompt(window)
                warning.assert_called_once_with(
                    window,
                    "Error Loading File",
                    f"Failed to load New Jobs:\n{shown}",
                )

    def test_database_prompt_tolerates_parent_destroying_dialog(self):
        delete = importlib.import_module("shiboken6").delete

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(app)
        window = _startup_import__startup_import_window()
        window.icon_provider = object()
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        window._complete_create_database_prompt = lambda: self.fail(
            "A rejected prompt must not create a database"
        )

        class DestroyedCreateDatabaseDialog(QtWidgets.QDialog):
            def __init__(self, *_args):
                super().__init__()

            def exec(self):
                delete(self)
                # A dialog destroyed with its parent can still report Accepted;
                # only the validity guard keeps that from creating a database.
                return QtWidgets.QDialog.DialogCode.Accepted

        original_dialog = main_window_module.CreateDatabaseDialog
        try:
            main_window_module.CreateDatabaseDialog = DestroyedCreateDatabaseDialog
            MainWindow._prompt_create_database(window)
        finally:
            main_window_module.CreateDatabaseDialog = original_dialog

    def test_queued_startup_import_does_not_begin_after_shutdown_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.ost"
            source.write_text("ost")
            window = _startup_import__startup_import_window()
            window._startup_load_complete = True
            window._main_window_ready = True
            window._pending_project_file_args.append(
                _startup_import__project_file_args(source)
            )
            window._import_project_files_with_progress = lambda _args: self.fail(
                "A queued startup import must not begin during shutdown"
            )
            timer = _startup_import_FakeTimerQueue()
            original_single_shot = main_window_module.QtCore.QTimer.singleShot
            try:
                main_window_module.QtCore.QTimer.singleShot = timer.singleShot
                MainWindow._schedule_pending_project_file_imports(window)
                self.assertEqual(
                    timer.callbacks, [window._run_pending_project_file_imports]
                )
                window._collaboration_shutdown_pending = True
                timer.callbacks.pop()()
            finally:
                main_window_module.QtCore.QTimer.singleShot = original_single_shot
            self.assertFalse(window._project_file_import_scheduled)
            self.assertFalse(window._project_file_import_running)
            self.assertEqual(len(window._pending_project_file_args), 1)

    def test_async_startup_import_completion_does_not_project_during_shutdown(self):
        window = _startup_import__startup_import_window()
        window._project_file_import_running = True
        window._collaboration_shutdown_pending = True
        window._select_project_file_import_result = lambda _result: self.fail(
            "A shutdown completion must not change project selection"
        )
        window._show_project_file_import_result = lambda _result: self.fail(
            "A shutdown completion must not open a result dialog"
        )
        window._schedule_pending_project_file_imports = lambda: self.fail(
            "Shutdown must not schedule another startup import"
        )
        result = import_args_use_case.ProjectFileImportBatchResult(
            target_db_path="sql-database"
        )
        original_is_valid = main_window_module.isValid
        try:
            main_window_module.isValid = lambda _window: True
            MainWindow._complete_async_project_file_imports(window, result)
        finally:
            main_window_module.isValid = original_is_valid
        self.assertFalse(window._project_file_import_running)
        self.assertIn(
            "complete_project_file_imports", window._shutdown_deferred_callbacks
        )

    def test_sync_startup_import_completion_waits_when_shutdown_starts_in_progress(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.ost"
            source.write_text("ost")
            window = _startup_import__startup_import_window()
            window._startup_load_complete = True
            window._main_window_ready = True
            window._pending_project_file_args.append(
                _startup_import__project_file_args(source)
            )
            selections = []
            summaries = []
            result = import_args_use_case.ProjectFileImportBatchResult(
                target_db_path="target.mdb"
            )

            def import_with_progress(_args):
                window._collaboration_shutdown_pending = True
                return result

            window._import_project_files_with_progress = import_with_progress
            window._select_project_file_import_result = selections.append
            window._show_project_file_import_result = summaries.append
            MainWindow._run_pending_project_file_imports(window)
            self.assertEqual(selections, [])
            self.assertEqual(summaries, [])
            self.assertIn(
                "complete_project_file_imports",
                window._shutdown_deferred_callbacks,
            )

    def test_sync_startup_import_does_not_refresh_after_terminal_modal_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.ost"
            source.write_text("ost")
            window = _startup_import__startup_import_window()
            window._startup_load_complete = True
            window._main_window_ready = True
            window._pending_project_file_args.append(
                _startup_import__project_file_args(source)
            )
            target = import_args_use_case.ProjectImportTarget("target.mdb")
            raw_result = import_args_use_case.ProjectFileImportBatchResult(
                results=[
                    import_args_use_case.ProjectFileImportResult(
                        source_path=str(source),
                        success=True,
                        message="Imported successfully.",
                    )
                ],
                target_db_path=target.file_path,
                refresh_pending=True,
            )
            refreshes = []
            window._current_project_import_target = lambda: None
            window._deferred_persistence_manager = SimpleNamespace(
                flush_for_file=lambda _path: True
            )
            window._import_project_files_from_args = SimpleNamespace(
                resolve_target=lambda _current: target,
                uses_async_import=lambda _target: False,
                execute_imports=lambda *_args, **_kwargs: raw_result,
                refresh_import_result=lambda result: refreshes.append(result) or result,
            )
            window._select_project_file_import_result = lambda _result: self.fail(
                "Terminal shutdown must not project the imported project"
            )
            window._show_project_file_import_result = lambda _result: self.fail(
                "Terminal shutdown must not show an import result"
            )

            class ClosingProgressDialog(_startup_import_FakeStartupProgressDialog):
                def exec(self):
                    window._collaboration_shutdown_complete = True
                    return self.result_code

            original_progress_dialog = main_window_module.ProgressDialog
            try:
                main_window_module.ProgressDialog = ClosingProgressDialog
                MainWindow._run_pending_project_file_imports(window)
            finally:
                main_window_module.ProgressDialog = original_progress_dialog
            self.assertEqual(refreshes, [])
            self.assertFalse(window._project_file_import_running)

    def test_terminal_shutdown_discards_deferred_startup_import_completion(self):
        window = _startup_import__startup_import_window()
        window._project_file_import_running = True
        window._collaboration_shutdown_pending = True
        window._select_project_file_import_result = lambda _result: self.fail(
            "Terminal shutdown must not project a deferred import"
        )
        window._show_project_file_import_result = lambda _result: self.fail(
            "Terminal shutdown must not show a deferred import result"
        )
        window._schedule_pending_project_file_imports = lambda: self.fail(
            "Terminal shutdown must not schedule another import"
        )
        window.close = lambda: None
        result = import_args_use_case.ProjectFileImportBatchResult(
            target_db_path="sql-database"
        )
        timer = _startup_import_FakeTimerQueue()
        original_is_valid = main_window_module.isValid
        original_single_shot = main_window_module.QtCore.QTimer.singleShot
        try:
            main_window_module.isValid = lambda _window: True
            main_window_module.QtCore.QTimer.singleShot = timer.singleShot
            MainWindow._complete_async_project_file_imports(window, result)
            MainWindow._on_collaboration_shutdown_complete(window, True, "")
        finally:
            main_window_module.isValid = original_is_valid
            main_window_module.QtCore.QTimer.singleShot = original_single_shot
        self.assertTrue(window._collaboration_shutdown_complete)
        self.assertEqual(window._shutdown_deferred_callbacks, {})

    def test_async_startup_import_completion_replays_when_shutdown_is_aborted(self):
        window = _startup_import__startup_import_window()
        window._project_file_import_running = True
        window.app_controller = SimpleNamespace(get_service=_abandonable_collaboration)
        window._collaboration_shutdown_pending = True
        selections = []
        summaries = []
        scheduled_imports = []
        shown = []
        window._select_project_file_import_result = selections.append
        window._show_project_file_import_result = summaries.append
        window._schedule_pending_project_file_imports = lambda: (
            scheduled_imports.append(True)
        )
        window.show = lambda: shown.append(True)
        result = import_args_use_case.ProjectFileImportBatchResult(
            target_db_path="sql-database"
        )
        timer = _startup_import_FakeTimerQueue()
        original_is_valid = main_window_module.isValid
        original_single_shot = main_window_module.QtCore.QTimer.singleShot
        original_show_critical = main_window_module.show_error
        try:
            main_window_module.isValid = lambda _window: True
            main_window_module.QtCore.QTimer.singleShot = timer.singleShot
            main_window_module.show_error = lambda *_args, **_options: None
            MainWindow._complete_async_project_file_imports(window, result)
            self.assertEqual(selections, [])
            self.assertFalse(window._project_file_import_running)
            MainWindow._on_shutdown_mutation_drain_complete(
                window, False, "shutdown aborted"
            )
            for callback in list(timer.callbacks):
                callback()
        finally:
            main_window_module.isValid = original_is_valid
            main_window_module.QtCore.QTimer.singleShot = original_single_shot
            main_window_module.show_error = original_show_critical
        self.assertEqual(shown, [True])
        self.assertEqual(selections, [result])
        self.assertEqual(summaries, [result])
        self.assertEqual(scheduled_imports, [True])
        self.assertFalse(window._project_file_import_running)

    def test_startup_import_summary_uses_main_window_parent(self):
        window = _startup_import__startup_import_window()
        calls = []
        result = import_args_use_case.ProjectFileImportBatchResult(
            results=[
                import_args_use_case.ProjectFileImportResult(
                    source_path="source.ost",
                    success=True,
                    message="Imported successfully.",
                    project_name="Imported Project",
                )
            ],
            target_db_path="target.mdb",
            selected_project_uid="project-1",
        )
        original_show_info = main_window_module.show_info
        try:
            main_window_module.show_info = lambda parent, title, details: calls.append(
                (parent, title, details)
            )
            MainWindow._show_project_file_import_result(window, result)
        finally:
            main_window_module.show_info = original_show_info
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0][0], window)
        self.assertEqual(calls[0][1], MAIN_WINDOW_TITLE_IMPORT_COMPLETE)
        self.assertEqual(
            calls[0][2], 'Successfully imported "source.ost" into the database.'
        )

    def test_startup_import_summary_severity_follows_success_and_failure_mix(self):
        window = _startup_import__startup_import_window()
        ok = import_args_use_case.ProjectFileImportResult(
            source_path="ok.ost", success=True, message="Imported successfully."
        )
        bad = import_args_use_case.ProjectFileImportResult(
            source_path="bad.ost", success=False, message="Corrupt file."
        )
        calls = []

        def recorder(level):
            return lambda parent, title, details, **_log: calls.append(
                (level, title, details)
            )

        with (
            patch.object(main_window_module, "show_info", recorder("info")),
            patch.object(main_window_module, "show_warning", recorder("warning")),
            patch.object(main_window_module, "show_error", recorder("critical")),
        ):
            for results in ([ok], [ok, bad], [bad]):
                MainWindow._show_project_file_import_result(
                    window,
                    import_args_use_case.ProjectFileImportBatchResult(
                        results=results, target_db_path="target.mdb"
                    ),
                )
            MainWindow._show_project_file_import_result(
                window,
                import_args_use_case.ProjectFileImportBatchResult(
                    target_db_path="target.mdb"
                ),
            )
        self.assertEqual(
            calls,
            [
                (
                    "info",
                    MAIN_WINDOW_TITLE_IMPORT_COMPLETE,
                    'Successfully imported "ok.ost" into the database.',
                ),
                (
                    "warning",
                    MAIN_WINDOW_TITLE_IMPORT_COMPLETE,
                    'Successfully imported "ok.ost" into the database.\nbad.ost: Corrupt file.',
                ),
                ("critical", MAIN_WINDOW_TITLE_IMPORT_ERROR, "bad.ost: Corrupt file."),
            ],
        )

    def test_startup_import_multi_file_message_counts_successes(self):
        results = [
            import_args_use_case.ProjectFileImportResult(
                source_path=f"{name}.ost",
                success=True,
                message="Imported successfully.",
            )
            for name in ("a", "b")
        ]
        details = MainWindow._format_project_file_import_details(
            _startup_import__startup_import_window(),
            import_args_use_case.ProjectFileImportBatchResult(
                results=results, target_db_path="target.mdb"
            ),
        )
        self.assertEqual(
            details,
            MAIN_WINDOW_MESSAGE_SUCCESSFULLY_IMPORTED_PROJECT_FILES_INTO_THE.format(
                count=2
            ),
        )

    def test_startup_import_success_message_uses_source_path(self):
        source = "C:/Users/fabia/Downloads/Woodside Village.osp"
        result = import_args_use_case.ProjectFileImportBatchResult(
            results=[
                import_args_use_case.ProjectFileImportResult(
                    source_path=source,
                    success=True,
                    message="Imported successfully.",
                    project_name=DELETED_BIDS_PROJECT_NAME,
                )
            ],
            target_db_path="target.mdb",
            selected_project_uid=DELETED_BIDS_PROJECT_UID,
        )
        details = MainWindow._format_project_file_import_details(
            _startup_import__startup_import_window(), result
        )
        self.assertEqual(
            details,
            f'Successfully imported "{source}" into the database.',
        )

    def test_startup_import_orphan_message_explains_deleted_bids_fallback(self):
        source = "C:/Users/fabia/Downloads/Woodside Village.osp"
        result = import_args_use_case.ProjectFileImportBatchResult(
            results=[
                import_args_use_case.ProjectFileImportResult(
                    source_path=source,
                    success=True,
                    message="Imported successfully.",
                )
            ],
            target_db_path="target.mdb",
            import_as_orphaned_due_to_deleted_target=True,
        )
        details = MainWindow._format_project_file_import_details(
            _startup_import__startup_import_window(), result
        )
        self.assertEqual(
            details,
            f'Successfully imported "{source}" as orphaned because '
            f"{DELETED_BIDS_PROJECT_NAME} cannot be used as an import target.",
        )

    def test_main_window_selects_batch_project_or_database_once(self):
        window = SimpleNamespace(
            project_view=_startup_import_FakeProjectView(),
            ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: None),
            _project_data_service=SimpleNamespace(get_bid=lambda _bid_ref: None),
        )
        project_result = import_args_use_case.ProjectFileImportBatchResult(
            target_db_path="target.mdb",
            selected_project_uid="project-1",
        )
        database_result = import_args_use_case.ProjectFileImportBatchResult(
            target_db_path="target.mdb",
        )
        MainWindow._select_project_file_import_result(window, project_result)
        MainWindow._select_project_file_import_result(window, database_result)
        self.assertEqual(
            window.project_view.project_selections, [("project-1", "target.mdb")]
        )
        self.assertEqual(window.project_view.file_selections, ["target.mdb"])

    def test_main_window_preserves_active_bid_after_import_into_project(self):
        selected_bid_ref = BidRef("target.mdb", "38")
        window = SimpleNamespace(
            project_view=_startup_import_FakeProjectView(),
            ui_state_manager=SimpleNamespace(
                get_selected_bid_ref=lambda: selected_bid_ref
            ),
            _project_data_service=SimpleNamespace(
                get_bid=lambda bid_ref: (
                    object() if bid_ref == selected_bid_ref else None
                )
            ),
        )
        result = import_args_use_case.ProjectFileImportBatchResult(
            target_db_path="target.mdb",
            selected_project_uid="comparison",
        )
        MainWindow._select_project_file_import_result(window, result)
        self.assertEqual(window.project_view.bid_selections, [selected_bid_ref])
        self.assertEqual(window.project_view.project_selections, [])
        self.assertEqual(window.project_view.file_selections, [])

    def test_main_window_ignores_selected_bid_that_is_no_longer_loaded(self):
        window = SimpleNamespace(
            project_view=_startup_import_FakeProjectView(),
            ui_state_manager=SimpleNamespace(
                get_selected_bid_ref=lambda: BidRef("target.mdb", "gone")
            ),
            _project_data_service=SimpleNamespace(get_bid=lambda _bid_ref: None),
        )
        MainWindow._select_project_file_import_result(
            window,
            import_args_use_case.ProjectFileImportBatchResult(
                target_db_path="target.mdb", selected_project_uid="comparison"
            ),
        )
        MainWindow._select_project_file_import_result(
            window, import_args_use_case.ProjectFileImportBatchResult()
        )
        self.assertEqual(window.project_view.bid_selections, [])
        self.assertEqual(
            window.project_view.project_selections, [("comparison", "target.mdb")]
        )
        self.assertEqual(window.project_view.file_selections, [])


class MainWindowMaintenanceShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_shutdown_does_not_start_during_maintenance(self):
        host = SimpleNamespace(
            _application_shutdown_finalized=False,
            _collaboration_shutdown_pending=False,
            _collaboration_shutdown_complete=False,
            handlers=SimpleNamespace(
                file_ops=SimpleNamespace(maintenance_pending=True)
            ),
            hide=Mock(),
            _begin_application_shutdown=Mock(),
        )
        event = QtGui.QCloseEvent()
        with patch(
            "ost_visualizer.presentation.main_window.QtCore.QTimer.singleShot"
        ) as queued:
            MainWindow.closeEvent(host, event)
        self.assertFalse(event.isAccepted())
        host.hide.assert_not_called()
        queued.assert_not_called()


class ProjectTreeMasterDataReadTests(unittest.TestCase):
    def test_sql_job_status_menu_uses_authoritative_model_snapshot(self):
        expected = [JobStatus(uid="status-1", name="Open")]

        class ReadService:
            def get_job_statuses(self, _file_path):
                raise _sql_job_statuses()

        owner = SimpleNamespace(
            _project_write_service=SimpleNamespace(
                uses_sql_collaboration_mutations=lambda _file_path: True
            ),
            _project_data_service=SimpleNamespace(
                get_job_status_snapshot=lambda _file_path: expected
            ),
            _project_read_service=ReadService(),
        )
        self.assertEqual(
            MainWindow._get_project_tree_job_statuses(owner, "sql-database"),
            expected,
        )

    def test_mdb_job_status_menu_reads_the_database_synchronously(self):
        expected = [JobStatus(uid="status-1", name="Open")]
        reads = []
        owner = SimpleNamespace(
            _project_write_service=SimpleNamespace(
                uses_sql_collaboration_mutations=lambda _file_path: False
            ),
            _project_data_service=SimpleNamespace(
                get_job_status_snapshot=lambda _file_path: self.fail(
                    "MDB job statuses are not model snapshots"
                )
            ),
            _project_read_service=SimpleNamespace(
                get_job_statuses=lambda file_path: reads.append(file_path) or expected
            ),
        )
        self.assertEqual(
            MainWindow._get_project_tree_job_statuses(owner, "access.mdb"), expected
        )
        self.assertEqual(reads, ["access.mdb"])

    def test_unreadable_job_statuses_give_an_empty_menu(self):
        owner = SimpleNamespace(
            _project_write_service=SimpleNamespace(
                uses_sql_collaboration_mutations=lambda _file_path: False
            ),
            _project_read_service=SimpleNamespace(
                get_job_statuses=lambda _file_path: None
            ),
        )
        self.assertEqual(
            MainWindow._get_project_tree_job_statuses(owner, "access.mdb"), []
        )


class DialogLifecycleTests(unittest.TestCase):
    def test_create_database_uses_progress_dialog_worker_task(self):
        class FakeAppController:
            def __init__(self):
                self.calls = []

            def create_new_database(self, name=None, progress_callback=None):
                self.calls.append((name, progress_callback is not None))
                if progress_callback is not None:
                    progress_callback("schema tables")
                return "created.mdb"

        window = MainWindow.__new__(MainWindow)
        window._saved_files_service = Mock(notices_held=contextlib.nullcontext)
        window.app_controller = FakeAppController()
        original_dialog = main_window_module.ProgressDialog
        _dialog_lifecycle_support_FakeProgressDialog.instances = []
        _dialog_lifecycle_support_FakeProgressDialog.result_code = (
            QtWidgets.QDialog.DialogCode.Accepted
        )
        try:
            main_window_module.ProgressDialog = (
                _dialog_lifecycle_support_FakeProgressDialog
            )
            result = MainWindow._create_database_with_progress(window, "Named DB")
        finally:
            main_window_module.ProgressDialog = original_dialog
        dialog = _dialog_lifecycle_support_FakeProgressDialog.instances[0]
        self.assertEqual(result, "created.mdb")
        self.assertEqual(dialog.filename, "New database")
        self.assertEqual(dialog.label_text, PROGRESS_DIALOG_LABEL_DATABASE_SETUP)
        self.assertEqual(
            PROGRESS_DIALOG_LABEL_DATABASE_SETUP, "Database setup: <b>{name}</b>..."
        )
        self.assertEqual(window.app_controller.calls, [("Named DB", True)])
        self.assertEqual(dialog.messages, ["schema tables"])
        self.assertEqual(dialog.exec_calls, 1)
        self.assertEqual(dialog.cleanup_calls, 1)
        self.assertEqual(dialog.delete_calls, 1)
        self.assertTrue(dialog.cleaned_up)
        self.assertTrue(dialog.deleted)

    def test_create_database_progress_dialog_failure_cleans_up(self):
        class FakeAppController:
            def create_new_database(self, name=None, progress_callback=None):
                return None

        window = MainWindow.__new__(MainWindow)
        window._saved_files_service = Mock(notices_held=contextlib.nullcontext)
        window.app_controller = FakeAppController()
        original_dialog = main_window_module.ProgressDialog
        _dialog_lifecycle_support_FakeProgressDialog.instances = []
        _dialog_lifecycle_support_FakeProgressDialog.result_code = (
            QtWidgets.QDialog.DialogCode.Rejected
        )
        try:
            main_window_module.ProgressDialog = (
                _dialog_lifecycle_support_FakeProgressDialog
            )
            with self.assertNoLogs(main_window_module.logger, level="ERROR"):
                result = MainWindow._create_database_with_progress(window)
        finally:
            main_window_module.ProgressDialog = original_dialog
        dialog = _dialog_lifecycle_support_FakeProgressDialog.instances[0]
        self.assertIsNone(result)
        self.assertEqual(dialog.exec_calls, 1)
        self.assertEqual(dialog.cleanup_calls, 1)
        self.assertEqual(dialog.delete_calls, 1)
        self.assertTrue(dialog.cleaned_up)
        self.assertTrue(dialog.deleted)

    def test_create_database_progress_dialog_that_raises_is_still_released(self):
        window = MainWindow.__new__(MainWindow)
        window._saved_files_service = Mock(notices_held=contextlib.nullcontext)
        dialog = Mock()
        dialog.exec.side_effect = _exec_failed()
        with (
            patch.object(main_window_module, "ProgressDialog", return_value=dialog),
            patch.object(main_window_module, "isValid", return_value=True),
            self.assertRaisesRegex(RuntimeError, "exec failed"),
        ):
            MainWindow._create_database_with_progress(window)
        self.assertEqual(
            [call[0] for call in dialog.method_calls],
            ["exec", "cleanup", "deleteLater"],
        )

    def test_create_database_worker_error_is_logged_and_reports_no_path(self):
        window = MainWindow.__new__(MainWindow)
        window._saved_files_service = Mock(notices_held=contextlib.nullcontext)
        window.app_controller = SimpleNamespace(
            create_new_database=lambda *_args, **_kwargs: None
        )

        class FailingProgressDialog(_dialog_lifecycle_support_FakeProgressDialog):
            result_code = QtWidgets.QDialog.DialogCode.Rejected

            def exec(self):
                self.error = RuntimeError("schema failed")
                return self.result_code

        with (
            patch.object(main_window_module, "ProgressDialog", FailingProgressDialog),
            self.assertLogs(
                "ost_visualizer.presentation.main_window", level="ERROR"
            ) as captured,
        ):
            result = MainWindow._create_database_with_progress(window)
        self.assertIsNone(result)
        self.assertIn("schema failed", captured.output[0])
        record = captured.records[0]
        self.assertIsNotNone(record.exc_info)
        self.assertIsInstance(record.exc_info[1], RuntimeError)
        self.assertEqual(str(record.exc_info[1]), "schema failed")

    def test_create_database_prompt_stops_after_main_window_destruction(self):
        _dialog_lifecycle_support__app()
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._collaboration_shutdown_pending = False
        window._shutdown_deferred_callbacks = {}
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        window.icon_provider = None
        continued = []
        window._complete_create_database_prompt = lambda: continued.append(True)

        class DestroyingDialog(QtWidgets.QDialog):
            def __init__(self, _icon_provider, parent):
                super().__init__(parent)

            def exec(self):
                delete(window)
                return QtWidgets.QDialog.DialogCode.Accepted

        with patch.object(main_window_module, "CreateDatabaseDialog", DestroyingDialog):
            MainWindow._prompt_create_database(window)
        self.assertEqual(continued, [])

    def test_create_database_progress_stops_after_main_window_destruction(self):
        _dialog_lifecycle_support__app()
        window = MainWindow.__new__(MainWindow)
        window._saved_files_service = Mock(notices_held=contextlib.nullcontext)
        QtWidgets.QMainWindow.__init__(window)
        window.app_controller = SimpleNamespace(create_new_database=lambda *_args: "x")
        cleaned = []

        class DestroyingProgress(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(parent)

            def exec(self):
                delete(window)
                return QtWidgets.QDialog.DialogCode.Accepted

            def cleanup(self):
                cleaned.append(True)

        with patch.object(main_window_module, "ProgressDialog", DestroyingProgress):
            result = MainWindow._create_database_with_progress(window)
        self.assertIsNone(result)
        self.assertEqual(cleaned, [])


class BidLockPermissionTests(unittest.TestCase):
    def test_shared_paste_has_no_target_for_multi_project_selection(self):
        ui_state = UIStateManager(
            SimpleNamespace(
                display_modes_synced=True,
                display_mode_3d="solid",
                display_mode_2d="solid",
                grayscale_enabled=False,
            )
        )
        active_ref = BidRef("C:/jobs/active.mdb", "7")
        ui_state.set_bid_selection(active_ref)
        ui_state.set_bid_multi_selection([])
        ui_state.set_project_multi_selection(
            ["project-8", "project-9"], "C:/jobs/other.mdb"
        )
        window = MainWindow.__new__(MainWindow)
        window.ui_state_manager = ui_state
        window._project_data_service = SimpleNamespace(
            find_project_uid_for_bid=lambda _ref: "active-project"
        )
        self.assertIsNone(MainWindow._get_bid_paste_target(window))

    def _paste_target_window(self):
        ui_state = UIStateManager(
            SimpleNamespace(
                display_modes_synced=True,
                display_mode_3d="solid",
                display_mode_2d="solid",
                grayscale_enabled=False,
            )
        )
        window = MainWindow.__new__(MainWindow)
        window.ui_state_manager = ui_state
        window._project_data_service = SimpleNamespace(
            find_project_uid_for_bid=lambda ref: (
                DELETED_BIDS_PROJECT_UID
                if ref.bid_uid == "deleted"
                else "active-project"
            )
        )
        return window, ui_state

    def test_shared_paste_targets_single_project_bid_or_database(self):
        window, ui_state = self._paste_target_window()
        ui_state.set_project_multi_selection(["project-8"], "C:/jobs/other.mdb")
        self.assertEqual(
            MainWindow._get_bid_paste_target(window), ("C:/jobs/other.mdb", "project-8")
        )
        ui_state.set_project_multi_selection(
            [DELETED_BIDS_PROJECT_UID], "C:/jobs/other.mdb"
        )
        self.assertIsNone(MainWindow._get_bid_paste_target(window))
        active_ref = BidRef("C:/jobs/active.mdb", "7")
        ui_state.set_bid_selection(active_ref)
        ui_state.set_bid_multi_selection([active_ref])
        self.assertEqual(
            MainWindow._get_bid_paste_target(window),
            ("C:/jobs/active.mdb", "active-project"),
        )
        deleted_ref = BidRef("C:/jobs/active.mdb", "deleted")
        ui_state.set_bid_selection(deleted_ref)
        ui_state.set_bid_multi_selection([deleted_ref])
        self.assertIsNone(MainWindow._get_bid_paste_target(window))

    def test_shared_paste_has_no_target_when_projects_and_bids_are_both_selected(self):
        window, ui_state = self._paste_target_window()
        active_ref = BidRef("C:/jobs/active.mdb", "7")
        ui_state.set_bid_selection(active_ref)
        ui_state.set_bid_multi_selection([active_ref])
        ui_state.set_project_multi_selection(["project-8"], "C:/jobs/other.mdb")
        self.assertIsNone(MainWindow._get_bid_paste_target(window))


class WorkspaceStateCoordinatorDetachedWindowTests(unittest.TestCase):
    def test_explicit_annotation_window_state_overrides_saved_fullscreen(self):
        calls = []
        state = WorkspaceState()
        saved = state.detached_windows.annotation_view
        saved.geometry_b64 = _detached_support__encoded_geometry(b"saved")
        saved.is_maximized = True
        saved.is_fullscreen = True
        window = MainWindow.__new__(MainWindow)
        window._workspace_state_model = SimpleNamespace(state=state)
        window._annotation_window_action = _detached_support_FakeCheckAction()
        window._annotation_view_manager = SimpleNamespace(
            is_view_open=lambda: False,
            open_view=lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        window._view_window_manager = SimpleNamespace(is_view_open=lambda: False)
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: BidRef("job.mdb", "bid-1")
        )
        window.can_restore_annotation_window = lambda: True
        window.get_active_takeoff_page_uid = lambda: "page-1"
        explicit_geometry = QtCore.QByteArray(b"explicit")
        MainWindow.set_annotation_window_visible(
            window,
            True,
            navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
            initial_geometry=explicit_geometry,
            initial_is_maximized=False,
            initial_is_fullscreen=False,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], (BidRef("job.mdb", "bid-1"), "page-1", None))
        self.assertEqual(calls[0][1]["initial_geometry"], explicit_geometry)
        self.assertFalse(calls[0][1]["initial_is_maximized"])
        self.assertFalse(calls[0][1]["initial_is_fullscreen"])
        self.assertTrue(window._annotation_window_action.checked)

    def test_annotation_window_without_explicit_state_restores_saved_state(self):
        calls = []
        state = WorkspaceState()
        saved = state.detached_windows.annotation_view
        saved.geometry_b64 = _detached_support__encoded_geometry(b"saved")
        saved.is_maximized = True
        saved.is_fullscreen = True
        window = MainWindow.__new__(MainWindow)
        window._workspace_state_model = SimpleNamespace(state=state)
        window._annotation_window_action = _detached_support_FakeCheckAction()
        window._annotation_view_manager = SimpleNamespace(
            is_view_open=lambda: False,
            open_view=lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        window._view_window_manager = SimpleNamespace(is_view_open=lambda: False)
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: BidRef("job.mdb", "bid-1")
        )
        window.can_restore_annotation_window = lambda: True
        window.get_active_takeoff_page_uid = lambda: "page-1"
        MainWindow.set_annotation_window_visible(
            window, True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertEqual(bytes(calls[0][1]["initial_geometry"]), b"saved")
        self.assertTrue(calls[0][1]["initial_is_maximized"])
        self.assertTrue(calls[0][1]["initial_is_fullscreen"])

    def test_annotation_window_stays_closed_when_it_cannot_be_restored(self):
        window = MainWindow.__new__(MainWindow)
        window._annotation_window_action = _detached_support_FakeCheckAction()
        window._annotation_window_action.checked = True
        window._annotation_view_manager = SimpleNamespace(
            open_view=lambda *_args, **_kwargs: self.fail("must not open")
        )
        window.can_restore_annotation_window = lambda: False
        MainWindow.set_annotation_window_visible(
            window, True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertFalse(window._annotation_window_action.checked)

    def test_explicit_view_window_state_overrides_saved_fullscreen(self):
        calls = []
        state = WorkspaceState()
        saved = state.detached_windows.view_window
        saved.geometry_b64 = _detached_support__encoded_geometry(b"saved")
        saved.is_maximized = True
        saved.is_fullscreen = True
        window = MainWindow.__new__(MainWindow)
        window._workspace_state_model = SimpleNamespace(state=state)
        window._view_window_action = _detached_support_FakeCheckAction()
        window._view_window_manager = SimpleNamespace(
            is_view_open=lambda: False,
            open_view=lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        window._annotation_view_manager = SimpleNamespace(get_active_view=lambda: None)
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: BidRef("job.mdb", "bid-1")
        )
        window.can_restore_view_window = lambda: True
        window.get_active_takeoff_page_uid = lambda: "page-1"
        explicit_geometry = QtCore.QByteArray(b"explicit")
        MainWindow.set_view_window_visible(
            window,
            True,
            navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
            initial_geometry=explicit_geometry,
            initial_is_maximized=False,
            initial_is_fullscreen=False,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], (BidRef("job.mdb", "bid-1"), "page-1", None))
        self.assertEqual(calls[0][1]["initial_geometry"], explicit_geometry)
        self.assertFalse(calls[0][1]["initial_is_maximized"])
        self.assertFalse(calls[0][1]["initial_is_fullscreen"])
        self.assertTrue(window._view_window_action.checked)

    def test_view_window_without_explicit_state_restores_saved_state(self):
        calls = []
        state = WorkspaceState()
        saved = state.detached_windows.view_window
        saved.geometry_b64 = _detached_support__encoded_geometry(b"saved")
        saved.is_maximized = True
        saved.is_fullscreen = True
        window = MainWindow.__new__(MainWindow)
        window._workspace_state_model = SimpleNamespace(state=state)
        window._view_window_action = _detached_support_FakeCheckAction()
        window._view_window_manager = SimpleNamespace(
            is_view_open=lambda: False,
            open_view=lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        window._annotation_view_manager = SimpleNamespace(
            get_active_view=lambda: SimpleNamespace(
                bid_ref=BidRef("annotation.mdb", "bid-9"),
                target_page_uid="annotation-page",
                target_named_view_uid="named-view",
            )
        )
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: BidRef("job.mdb", "bid-1")
        )
        window.can_restore_view_window = lambda: True
        window.get_active_takeoff_page_uid = lambda: "page-1"
        MainWindow.set_view_window_visible(
            window, True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertEqual(
            calls[0][0],
            (BidRef("annotation.mdb", "bid-9"), "annotation-page", "named-view"),
        )
        self.assertEqual(bytes(calls[0][1]["initial_geometry"]), b"saved")
        self.assertTrue(calls[0][1]["initial_is_maximized"])
        self.assertTrue(calls[0][1]["initial_is_fullscreen"])


class DetachedPageViewManagerLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        cls.app.processEvents()

    def test_projects_transition_cancels_an_inflight_detached_window_lifecycle(self):
        calls = []

        class FakeLifecycleManager:
            def __init__(self, name, active):
                self.name = name
                self.active = active

            def has_active_view_lifecycle(self):
                return self.active

            def is_view_open(self):
                return False

        window = MainWindow.__new__(MainWindow)
        window._view_window_manager = FakeLifecycleManager("view", False)
        window._annotation_view_manager = FakeLifecycleManager("annotation", True)
        window._apply_workspace_toolbar_visibility = lambda: None
        window._workspace_state_coordinator = SimpleNamespace(
            request_view_restore=lambda: calls.append("restore-view"),
            request_annotation_restore=lambda: calls.append("restore-annotation"),
            request_mesh_restore=lambda: calls.append("restore-mesh"),
            on_main_tab_changed=lambda: calls.append("tab-changed"),
        )
        window.set_view_window_visible = lambda visible: calls.append(
            ("view-visible", visible)
        )
        window.set_annotation_window_visible = lambda visible: calls.append(
            ("annotation-visible", visible)
        )
        window.get_mesh_window = lambda: None
        window.menu_controller = None
        MainWindow._on_tab_changed(window, TAB_INDEX_TAKEOFF - 1)
        self.assertEqual(
            calls,
            [
                "restore-annotation",
                ("annotation-visible", False),
                "tab-changed",
            ],
        )

    def _tab_change_window(self, calls, *, view_active, annotation_active, mesh=None):
        class FakeLifecycleManager:
            def __init__(self, active):
                self.active = active

            def has_active_view_lifecycle(self):
                return self.active

        window = MainWindow.__new__(MainWindow)
        window._view_window_manager = FakeLifecycleManager(view_active)
        window._annotation_view_manager = FakeLifecycleManager(annotation_active)
        window._apply_workspace_toolbar_visibility = lambda: None
        window._workspace_state_coordinator = SimpleNamespace(
            request_view_restore=lambda: calls.append("restore-view"),
            request_annotation_restore=lambda: calls.append("restore-annotation"),
            request_mesh_restore=lambda: calls.append("restore-mesh"),
            on_main_tab_changed=lambda: calls.append("tab-changed"),
        )
        window.set_view_window_visible = lambda visible: calls.append(
            ("view-visible", visible)
        )
        window.set_annotation_window_visible = lambda visible: calls.append(
            ("annotation-visible", visible)
        )
        window.set_mesh_window_visible = lambda visible: calls.append(
            ("mesh-visible", visible)
        )
        window.get_mesh_window = lambda: mesh
        window.menu_controller = None
        return window

    def test_leaving_takeoff_tab_closes_every_detached_window_in_order(self):
        calls = []
        window = self._tab_change_window(
            calls, view_active=True, annotation_active=True, mesh=object()
        )
        MainWindow._on_tab_changed(window, TAB_INDEX_PROJECTS)
        self.assertEqual(
            calls,
            [
                "restore-view",
                ("view-visible", False),
                "restore-annotation",
                ("annotation-visible", False),
                "restore-mesh",
                ("mesh-visible", False),
                "tab-changed",
            ],
        )

    def test_switching_to_takeoff_tab_keeps_detached_windows_open(self):
        calls = []
        window = self._tab_change_window(
            calls, view_active=True, annotation_active=True, mesh=object()
        )
        MainWindow._on_tab_changed(window, TAB_INDEX_TAKEOFF)
        self.assertEqual(calls, ["tab-changed"])

    def test_closing_annotation_cancels_inflight_dependent_view_lifecycle(self):
        calls = []
        window = MainWindow.__new__(MainWindow)
        window._annotation_window_action = _detached_support_FakeCheckAction()
        window._view_window_manager = SimpleNamespace(
            is_view_open=lambda: False,
            has_active_view_lifecycle=lambda: True,
        )
        window._annotation_view_manager = SimpleNamespace(
            close_view=lambda: calls.append("close-annotation")
        )
        window.set_view_window_visible = lambda visible: calls.append(
            ("view-visible", visible)
        )
        MainWindow.set_annotation_window_visible(window, False)
        self.assertEqual(
            calls,
            [("view-visible", False), "close-annotation"],
        )

    def test_closing_annotation_without_view_lifecycle_only_closes_annotation(self):
        calls = []
        window = MainWindow.__new__(MainWindow)
        window._annotation_window_action = _detached_support_FakeCheckAction()
        window._view_window_manager = SimpleNamespace(
            is_view_open=lambda: False,
            has_active_view_lifecycle=lambda: False,
        )
        window._annotation_view_manager = SimpleNamespace(
            close_view=lambda: calls.append("close-annotation")
        )
        window.set_view_window_visible = lambda visible: self.fail(
            "An idle view window must not be touched"
        )
        MainWindow.set_annotation_window_visible(window, False)
        self.assertEqual(calls, ["close-annotation"])


class MainWindowAiTakeoffTests(unittest.TestCase):
    def ai_window(self, enabled=True, allowed=()):
        window = MainWindow.__new__(MainWindow)
        window._config_model = SimpleNamespace(
            snapshot=lambda: SimpleNamespace(ai_takeoff_enabled=enabled)
        )
        granted = set(allowed)
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda feature: feature in granted
        )
        return window

    def audited_window(self, bid_key=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.audit_dir = Path(directory.name) / "audit"
        window = MainWindow.__new__(MainWindow)
        window._ai_audit_log = AiTakeoffAuditLog(
            self.audit_dir, secure_directory=lambda _path: None
        )
        window._ai_sidecars = SimpleNamespace(bid_key=lambda: bid_key)
        return window

    def audit_entries(self, name="unkeyed"):
        path = self.audit_dir / f"{name}.jsonl"
        return [
            json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
        ]

    def test_ai_takeoff_access_needs_the_toggle_and_the_feature(self):
        cases = (
            (True, (Feature.AI_TAKEOFF,), True),
            (False, (Feature.AI_TAKEOFF,), False),
            (True, (), False),
            (False, (), False),
        )
        for enabled, allowed, expected in cases:
            with self.subTest(enabled=enabled, allowed=allowed):
                window = self.ai_window(enabled, allowed)
                self.assertIs(window._ai_takeoff_access_allowed(), expected)

    def test_ai_write_denial_follows_the_permission_matrix(self):
        everything = (
            Feature.AI_TAKEOFF,
            Feature.EDIT_PAGE_SETTINGS,
            Feature.PLACE_PLAN_ITEMS,
            Feature.EDIT_CONDITION_STRUCTURE,
        )
        refused = "You cannot make this change in the open bid."
        cases = (
            ("scale", everything, ""),
            ("scale", (Feature.AI_TAKEOFF, Feature.EDIT_PAGE_SETTINGS), ""),
            (
                "scale",
                (
                    Feature.AI_TAKEOFF,
                    Feature.PLACE_PLAN_ITEMS,
                    Feature.EDIT_CONDITION_STRUCTURE,
                ),
                refused,
            ),
            ("elements", everything, ""),
            (
                "elements",
                (
                    Feature.AI_TAKEOFF,
                    Feature.PLACE_PLAN_ITEMS,
                    Feature.EDIT_CONDITION_STRUCTURE,
                ),
                "",
            ),
            ("elements", (Feature.AI_TAKEOFF, Feature.PLACE_PLAN_ITEMS), refused),
            (
                "elements",
                (Feature.AI_TAKEOFF, Feature.EDIT_CONDITION_STRUCTURE),
                refused,
            ),
            ("elements", (Feature.AI_TAKEOFF, Feature.EDIT_PAGE_SETTINGS), refused),
        )
        for kind, allowed, expected in cases:
            with self.subTest(kind=kind, allowed=allowed):
                window = self.ai_window(True, allowed)
                self.assertEqual(
                    window._ai_takeoff_write_denial(SimpleNamespace(kind=kind)),
                    expected,
                )

    def test_ai_write_denial_puts_the_toggle_first(self):
        for enabled, allowed in ((False, (Feature.EDIT_PAGE_SETTINGS,)), (True, ())):
            with self.subTest(enabled=enabled):
                window = self.ai_window(enabled, allowed)
                self.assertEqual(
                    window._ai_takeoff_write_denial(SimpleNamespace(kind="scale")),
                    "AI takeoff is turned off or unavailable for the open bid. Turn "
                    "it on in Tools > Options > MCP Setup.",
                )

    def test_ai_takeoffs_go_to_the_selected_layer_then_default_then_none(self):
        layers = [
            SimpleNamespace(uid="L1", name="Walls"),
            SimpleNamespace(uid="L2", name="Default"),
            SimpleNamespace(uid="L3", name="Default"),
        ]
        cases = (("L9", layers, "L9"), (None, layers, "L2"), ("", layers, "L2"))
        cases += ((None, layers[:1], None), (None, [], None))
        for selected, snapshot, expected in cases:
            with self.subTest(selected=selected, layers=len(snapshot)):
                window = MainWindow.__new__(MainWindow)
                window._bid_layers_sidebar = SimpleNamespace(
                    selected_layer_uid=lambda selected=selected: selected
                )
                window._project_data_service = SimpleNamespace(
                    get_bid_layer_snapshot=lambda snapshot=snapshot: snapshot
                )
                self.assertIs(window._ai_takeoff_layer_uid(), expected)

    def test_ai_takeoffs_use_the_page_area_or_unassigned(self):

        window = MainWindow.__new__(MainWindow)
        window._project_data_service = SimpleNamespace(
            get_page_area_selections=lambda: {"p1": "A1", "p2": ""}
        )
        self.assertEqual(window._ai_takeoff_area_uid("p1"), "A1")
        self.assertEqual(window._ai_takeoff_area_uid("p2"), UNASSIGNED_AREA_UID)
        self.assertEqual(window._ai_takeoff_area_uid("p3"), UNASSIGNED_AREA_UID)

    def test_ai_tool_calls_are_audited_with_hashed_arguments(self):

        window = self.audited_window()
        window._record_ai_tool("apply_changeset", {"changeset_id": "c1"}, "ok")
        window._record_ai_tool("list_sheets", {"limit": 5}, "invalid_argument")
        first, second = self.audit_entries()
        self.assertEqual(
            (first["event"], first["tool"], first["changeset_id"], first["outcome"]),
            ("tool", "apply_changeset", "c1", "ok"),
        )
        self.assertEqual(first["input_hash"], hash_arguments({"changeset_id": "c1"}))
        self.assertEqual(first["approver"], "")
        self.assertEqual(
            (second["tool"], second["changeset_id"], second["outcome"]),
            ("list_sheets", "", "invalid_argument"),
        )
        self.assertEqual(second["input_hash"], hash_arguments({"limit": 5}))

    def test_ai_events_name_the_approver_only_for_applied_and_undone(self):

        window = self.audited_window()
        for event in ("applied", "undone", "proposed", "discarded"):
            window._record_ai_event(event, {"changeset_id": f"c-{event}"})
        window._record_ai_event("expired", {})
        entries = self.audit_entries()
        self.assertEqual(
            [
                (entry["event"], entry["changeset_id"], entry["approver"])
                for entry in entries
            ],
            [
                ("applied", "c-applied", getpass.getuser()),
                ("undone", "c-undone", getpass.getuser()),
                ("proposed", "c-proposed", ""),
                ("discarded", "c-discarded", ""),
                ("expired", "", ""),
            ],
        )
        self.assertEqual(
            [entry["outcome"] for entry in entries],
            ["applied", "undone", "proposed", "discarded", "expired"],
        )

    def test_ai_review_decisions_are_audited_with_the_approver(self):

        key = "0123456789abcdef0123456789abcdef"
        window = self.audited_window(bid_key=key)
        window._on_ai_changeset_finished("c7", "rejected")
        self.assertEqual(
            [
                (
                    entry["event"],
                    entry["changeset_id"],
                    entry["approver"],
                    entry["outcome"],
                )
                for entry in self.audit_entries(key)
            ],
            [("decision", "c7", getpass.getuser(), "rejected")],
        )

    def test_an_unwritable_ai_audit_is_logged_and_swallowed(self):
        window = self.audited_window(bid_key="not-a-key")
        with self.assertLogs(main_window_module.logger, logging.WARNING) as captured:
            window._on_ai_changeset_finished("c7", "rejected")
            window._record_ai_tool("list_sheets", {}, "ok")
            window._record_ai_event("applied", {"changeset_id": "c7"})
        self.assertEqual(
            captured.output,
            [
                (
                    "WARNING:ost_visualizer.presentation.main_window:"
                    "AI takeoff audit entry not written: ValueError"
                )
            ]
            * 3,
        )
        self.assertFalse(self.audit_dir.exists())
        window._ai_audit_log = SimpleNamespace(
            record=Mock(side_effect=PermissionError("denied"))
        )
        with self.assertLogs(main_window_module.logger, logging.WARNING) as captured:
            window._record_ai_tool("list_sheets", {}, "ok")
        self.assertEqual(
            [record.getMessage() for record in captured.records],
            ["AI takeoff audit entry not written: PermissionError"],
        )


# ---------------------------------------------------------------------------
# Second-pass (A3) additions: negative paths and state transitions that a full
# in-memory mutation sweep of main_window.py showed no earlier test observed.
# ---------------------------------------------------------------------------


class _A3Access:
    """UiAccessManager double: every query is recorded and answers are explicit."""

    def __init__(
        self, allowed=(), *, delete_bids=True, delete_projects=True, clipboard=True
    ):
        self.allowed = set(allowed)
        self.delete_bids = delete_bids
        self.delete_projects = delete_projects
        self.clipboard = clipboard
        self.calls = []

    def is_allowed(self, feature):
        self.calls.append(("allowed", feature))
        return feature in self.allowed

    def can_delete_bids(self, bid_refs):
        self.calls.append(("delete_bids", list(bid_refs)))
        return self.delete_bids

    def can_delete_projects(self, file_path, project_uids):
        self.calls.append(("delete_projects", file_path, list(project_uids)))
        return self.delete_projects

    def is_project_bid_clipboard_allowed(self, feature, file_path, refs, target):
        self.calls.append(("clipboard", feature, file_path, list(refs), target))
        return self.clipboard


class MainWindowA3EditCommandTests(unittest.TestCase):
    """Copy / cut / paste / delete / duplicate / select-all routing per tab."""

    A = BidRef("C:/jobs/a.mdb", "b1")
    B = BidRef("C:/jobs/a.mdb", "b2")
    OTHER = BidRef("C:/jobs/other.mdb", "b3")

    def _window(self, tab=TAB_INDEX_PROJECTS, *, access=None, inline=None):
        window = MainWindow.__new__(MainWindow)
        log = []
        window.log = log
        window.tab_widget = SimpleNamespace(currentIndex=lambda: tab)
        window.ui_access_manager = access or _A3Access()
        window.opengl_viewer = None
        window._bid_clipboard = _A3BidClipboardService()
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_refs=lambda: [self.A, self.B],
            selected_project_uids=[],
            selected_project_file_path=None,
        )

        def record(name):
            return lambda *args, **kwargs: log.append((name, args, kwargs))

        window.plan_view = SimpleNamespace(
            copy_selected=record("plan.copy"),
            paste_clipboard=record("plan.paste"),
            delete_selected=record("plan.delete"),
            duplicate_selected=record("plan.duplicate"),
            select_all=record("plan.select_all"),
            is_text_annotation_inline_edit_active=lambda: inline is not None,
            handle_inline_text_shortcut=lambda key: (
                log.append(("inline", (key,), {})) or bool(inline)
            ),
        )
        window._condition_summary_tab = SimpleNamespace(
            copy_current_row=record("summary.copy"),
            delete_current_row=record("summary.delete"),
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(refresh_toolbar=record("toolbar")),
            delete=SimpleNamespace(
                delete_selected=record("tree.delete"),
                duplicate_selected=record("tree.duplicate"),
                paste_bids=record("tree.paste"),
            ),
        )
        window.project_view = SimpleNamespace(
            get_delete_replacement_selection_state=lambda: "replacement"
        )
        return window

    def test_copy_follows_the_tab_and_needs_the_matching_permission(self):
        window = self._window(TAB_INDEX_TAKEOFF, access=_A3Access())
        window._copy_selected()
        self.assertEqual(window.log, [])
        window = self._window(
            TAB_INDEX_TAKEOFF, access=_A3Access({Feature.SELECT_PLAN_ITEMS})
        )
        window._copy_selected()
        self.assertEqual([entry[0] for entry in window.log], ["plan.copy"])
        window = self._window(TAB_INDEX_SUMMARY)
        window._copy_selected()
        self.assertEqual([entry[0] for entry in window.log], ["summary.copy"])
        self.assertFalse(window._bid_clipboard.has_content())

    def test_project_tree_copy_stores_same_database_bids_and_refreshes_the_toolbar(
        self,
    ):
        window = self._window(access=_A3Access({Feature.COPY_BID}))
        window._copy_selected()
        self.assertEqual(window._bid_clipboard.bid_refs, [self.A, self.B])
        self.assertFalse(window._bid_clipboard.is_cut)
        self.assertEqual([entry[0] for entry in window.log], ["toolbar"])

    def test_project_tree_copy_is_refused_without_access_or_across_databases(self):
        denied = self._window(access=_A3Access())
        denied._copy_selected()
        self.assertFalse(denied._bid_clipboard.has_content())
        mixed = self._window(access=_A3Access({Feature.COPY_BID}))
        mixed.ui_state_manager.get_selected_bid_refs = lambda: [self.A, self.OTHER]
        mixed._copy_selected()
        empty = self._window(access=_A3Access({Feature.COPY_BID}))
        empty.ui_state_manager.get_selected_bid_refs = list
        empty._copy_selected()
        for window in (denied, mixed, empty):
            self.assertFalse(window._bid_clipboard.has_content())
            self.assertEqual(window.log, [])

    def test_copy_project_bids_obeys_the_same_rules_as_the_shortcut(self):
        window = self._window(access=_A3Access())
        window._copy_project_bids([self.A])
        self.assertFalse(window._bid_clipboard.has_content())
        window = self._window(access=_A3Access({Feature.COPY_BID}))
        window._copy_project_bids([self.A, self.OTHER])
        self.assertFalse(window._bid_clipboard.has_content())
        window._copy_project_bids([self.A])
        self.assertEqual(window._bid_clipboard.bid_refs, [self.A])
        self.assertEqual([entry[0] for entry in window.log], ["toolbar"])

    def test_cut_is_only_available_in_the_project_tree_with_delete_permission(self):
        for tab in (TAB_INDEX_TAKEOFF, TAB_INDEX_SUMMARY):
            window = self._window(tab)
            window._cut_selected()
            self.assertFalse(window._bid_clipboard.has_content())
            self.assertEqual(window.log, [])
        denied = self._window(access=_A3Access(delete_bids=False))
        denied._cut_selected()
        self.assertFalse(denied._bid_clipboard.has_content())
        mixed = self._window()
        mixed.ui_state_manager.get_selected_bid_refs = lambda: [self.A, self.OTHER]
        mixed._cut_selected()
        self.assertFalse(mixed._bid_clipboard.has_content())
        window = self._window()
        window._cut_selected()
        self.assertTrue(window._bid_clipboard.is_cut)
        self.assertEqual(window._bid_clipboard.bid_refs, [self.A, self.B])
        self.assertEqual([entry[0] for entry in window.log], ["toolbar"])

    def test_inline_text_editing_consumes_copy_cut_paste_and_delete(self):
        for action, method in (
            ("copy", "_copy_selected"),
            ("cut", "_cut_selected"),
            ("paste", "_paste_clipboard"),
            ("delete", "_delete_selected"),
        ):
            with self.subTest(action=action):
                window = self._window(
                    TAB_INDEX_TAKEOFF,
                    access=_A3Access(
                        {Feature.SELECT_PLAN_ITEMS, Feature.EDIT_PLAN_ITEMS}
                    ),
                    inline=True,
                )
                getattr(window, method)()
                self.assertEqual(window.log, [("inline", (action,), {})])
        window = self._window(
            TAB_INDEX_TAKEOFF,
            access=_A3Access({Feature.SELECT_PLAN_ITEMS}),
            inline=False,
        )
        window._copy_selected()
        self.assertEqual([entry[0] for entry in window.log], ["inline", "plan.copy"])

    def test_inline_shortcut_needs_the_takeoff_tab_a_plan_view_and_an_active_edit(self):
        window = self._window(TAB_INDEX_PROJECTS, inline=True)
        self.assertIs(window._handle_inline_text_shortcut("copy"), False)
        window = self._window(TAB_INDEX_TAKEOFF, inline=True)
        self.assertIs(window._handle_inline_text_shortcut("copy"), True)
        window.plan_view = None
        self.assertIs(window._handle_inline_text_shortcut("copy"), False)
        window = self._window(TAB_INDEX_TAKEOFF)
        self.assertIs(window._handle_inline_text_shortcut("copy"), False)
        self.assertEqual(window.log, [])

    def test_select_all_only_acts_on_the_takeoff_tab_with_selection_access(self):
        window = self._window(
            TAB_INDEX_PROJECTS, access=_A3Access({Feature.SELECT_PLAN_ITEMS})
        )
        window._select_all()
        self.assertEqual(window.log, [])
        window = self._window(TAB_INDEX_TAKEOFF, access=_A3Access())
        window._select_all()
        self.assertEqual(window.log, [])
        window = self._window(
            TAB_INDEX_TAKEOFF,
            access=_A3Access({Feature.SELECT_PLAN_ITEMS}),
            inline=True,
        )
        window._select_all()
        self.assertEqual(window.log, [("inline", ("select_all",), {})])
        window = self._window(
            TAB_INDEX_TAKEOFF, access=_A3Access({Feature.SELECT_PLAN_ITEMS})
        )
        window._select_all()
        self.assertEqual(
            [entry[0] for entry in window.log], ["plan.select_all", "toolbar"]
        )

    def test_delete_routes_by_tab_and_permission(self):
        window = self._window(TAB_INDEX_TAKEOFF, access=_A3Access())
        window._delete_selected()
        self.assertEqual(window.log, [])
        window = self._window(
            TAB_INDEX_TAKEOFF, access=_A3Access({Feature.EDIT_PLAN_ITEMS})
        )
        window._delete_selected()
        self.assertEqual([entry[0] for entry in window.log], ["plan.delete"])
        window = self._window(TAB_INDEX_SUMMARY, access=_A3Access())
        window._delete_selected()
        self.assertEqual(window.log, [])
        window = self._window(
            TAB_INDEX_SUMMARY, access=_A3Access({Feature.DELETE_CONDITION})
        )
        window._delete_selected()
        self.assertEqual([entry[0] for entry in window.log], ["summary.delete"])

    def test_takeoff_delete_goes_to_the_view_that_has_the_focus(self):
        _app()
        viewer = QtWidgets.QWidget()
        self.addCleanup(viewer.deleteLater)
        child = QtWidgets.QWidget(viewer)
        elsewhere = QtWidgets.QWidget()
        self.addCleanup(elsewhere.deleteLater)
        for name, opengl_viewer, focus, expected in (
            ("viewer", viewer, viewer, "viewer.delete"),
            ("inside the viewer", viewer, child, "viewer.delete"),
            ("elsewhere", viewer, elsewhere, "plan.delete"),
            ("nowhere", viewer, None, "plan.delete"),
            ("no viewer", None, elsewhere, "plan.delete"),
        ):
            with self.subTest(focus=name):
                window = self._window(
                    TAB_INDEX_TAKEOFF, access=_A3Access({Feature.EDIT_PLAN_ITEMS})
                )
                window.opengl_viewer = opengl_viewer
                viewer.delete_selected = lambda log=window.log: log.append(
                    ("viewer.delete",)
                )
                with patch.object(
                    QtWidgets.QApplication, "focusWidget", return_value=focus
                ):
                    window._delete_selected()
                self.assertEqual([entry[0] for entry in window.log], [expected])

    def test_project_tree_delete_requires_deletable_bids_or_projects(self):
        window = self._window(access=_A3Access(delete_bids=False))
        window._delete_selected()
        self.assertEqual(window.log, [])
        window = self._window()
        window._delete_selected()
        self.assertEqual(window.log, [("tree.delete", ("replacement",), {})])
        for path, allowed in ((None, True), ("C:/jobs/a.mdb", False)):
            with self.subTest(path=path, allowed=allowed):
                window = self._window(access=_A3Access(delete_projects=allowed))
                window.ui_state_manager.get_selected_bid_refs = list
                window.ui_state_manager.selected_project_uids = ["p1"]
                window.ui_state_manager.selected_project_file_path = path
                window._delete_selected()
                self.assertEqual(window.log, [])
        window = self._window()
        window.ui_state_manager.get_selected_bid_refs = list
        window.ui_state_manager.selected_project_uids = ["p1"]
        window.ui_state_manager.selected_project_file_path = "C:/jobs/a.mdb"
        window._delete_selected()
        self.assertEqual(window.log, [("tree.delete", ("replacement",), {})])
        self.assertIn(
            ("delete_projects", "C:/jobs/a.mdb", ["p1"]), window.ui_access_manager.calls
        )

    def test_duplicate_routes_by_tab_and_permission(self):
        window = self._window(TAB_INDEX_TAKEOFF, access=_A3Access())
        window._duplicate_selected()
        self.assertEqual(window.log, [])
        window = self._window(
            TAB_INDEX_TAKEOFF, access=_A3Access({Feature.EDIT_PLAN_ITEMS})
        )
        window._duplicate_selected()
        self.assertEqual([entry[0] for entry in window.log], ["plan.duplicate"])
        window = self._window(TAB_INDEX_SUMMARY, access=_A3Access(set(Feature)))
        window._duplicate_selected()
        self.assertEqual(window.log, [])
        window = self._window(access=_A3Access())
        window._duplicate_selected()
        self.assertEqual(window.log, [])
        window = self._window(access=_A3Access({Feature.DUPLICATE_BID}))
        window._duplicate_selected()
        self.assertEqual([entry[0] for entry in window.log], ["tree.duplicate"])

    def test_paste_routes_by_tab_and_resolves_the_project_tree_target(self):
        window = self._window(TAB_INDEX_TAKEOFF)
        window._paste_clipboard()
        self.assertEqual([entry[0] for entry in window.log], ["plan.paste"])
        window = self._window(TAB_INDEX_SUMMARY)
        window._get_bid_paste_target = lambda: self.fail("summary never pastes")
        window._paste_clipboard()
        self.assertEqual(window.log, [])
        window = self._window()
        pasted = []
        window._paste_project_bids = lambda *args: pasted.append(args)
        window._get_bid_paste_target = lambda: None
        window._paste_clipboard()
        window._get_bid_paste_target = lambda: ("C:/jobs/a.mdb", "proj")
        window._paste_clipboard()
        self.assertEqual(pasted, [("C:/jobs/a.mdb", "proj")])

    def _hierarchy(self, *bids):
        return _A3HierarchyData(
            loaded_files=[
                _A3HierarchyFileEntry(
                    file_path="C:/jobs/a.mdb",
                    orphan_bids=[_A3HierarchyBidInfo(uid=uid) for uid in bids],
                )
            ]
        )

    def _paste_window(self, *, access=None, hierarchy=None):
        window = self._window(access=access or _A3Access())
        window._project_data_service = SimpleNamespace(
            get_hierarchy=lambda: hierarchy or self._hierarchy("b1", "b2")
        )
        return window

    def test_paste_permission_depends_on_the_clipboard_mode_and_source_database(self):
        window = self._paste_window()
        self.assertIs(window._can_paste_project_bids("C:/jobs/a.mdb", None), False)
        window._bid_clipboard.copy([self.A])
        self.assertIs(
            window._can_paste_project_bids("C:/jobs/a.mdb", _A3_DELETED_UID), False
        )
        self.assertEqual(window.ui_access_manager.calls, [])
        self.assertIs(
            window._can_paste_project_bids("C:/jobs/other.mdb", "proj"), False
        )
        self.assertIs(window._can_paste_project_bids("", "proj"), False)
        self.assertEqual(window.ui_access_manager.calls, [])
        window.ui_access_manager.clipboard = False
        self.assertIs(window._can_paste_project_bids("C:/jobs/a.mdb", "proj"), False)
        window.ui_access_manager.clipboard = True
        self.assertIs(window._can_paste_project_bids("C:/jobs/a.mdb", "proj"), True)
        self.assertEqual(
            window.ui_access_manager.calls[-1],
            ("clipboard", Feature.DUPLICATE_BID, "C:/jobs/a.mdb", [self.A], "proj"),
        )
        window._bid_clipboard.cut([self.A])
        window._can_paste_project_bids("C:/jobs/a.mdb", None)
        self.assertEqual(
            window.ui_access_manager.calls[-1],
            ("clipboard", Feature.DELETE_BID, "C:/jobs/a.mdb", [self.A], None),
        )

    def test_paste_permission_drops_clipboard_bids_that_left_the_hierarchy(self):
        window = self._paste_window(hierarchy=self._hierarchy("b2"))
        window._bid_clipboard.copy([self.A])
        self.assertIs(window._can_paste_project_bids("C:/jobs/a.mdb", "proj"), False)
        self.assertFalse(window._bid_clipboard.has_content())
        self.assertEqual(window.ui_access_manager.calls, [])

    def test_a_copied_paste_duplicates_without_touching_the_clipboard(self):
        window = self._paste_window()
        window._bid_clipboard.copy([self.A, self.B])
        window._paste_project_bids("C:/jobs/a.mdb", "proj")
        self.assertEqual(
            window.log,
            [
                ("tree.paste", ([self.A, self.B], "proj"), {"is_cut": False}),
                ("toolbar", (), {}),
            ],
        )
        self.assertEqual(window._bid_clipboard.bid_refs, [self.A, self.B])

    def test_a_refused_paste_changes_nothing(self):
        window = self._paste_window(access=_A3Access(clipboard=False))
        window._bid_clipboard.copy([self.A])
        window._paste_project_bids("C:/jobs/a.mdb", "proj")
        self.assertEqual(window.log, [])

    def test_a_cut_paste_commits_the_cut_only_for_the_clipboard_it_started_with(self):
        window = self._paste_window()
        window._bid_clipboard.cut([self.A, self.B])
        window._paste_project_bids("C:/jobs/a.mdb", "proj")
        (_name, args, kwargs), toolbar = window.log
        self.assertEqual(args, ([self.A, self.B], "proj"))
        self.assertTrue(kwargs["is_cut"])
        self.assertEqual(toolbar[0], "toolbar")
        window.log.clear()
        kwargs["on_cut_committed"]()
        self.assertFalse(window._bid_clipboard.has_content())
        self.assertEqual([entry[0] for entry in window.log], ["toolbar"])
        stale = self._paste_window()
        stale._bid_clipboard.cut([self.A])
        stale._paste_project_bids("C:/jobs/a.mdb", "proj")
        callback = stale.log[0][2]["on_cut_committed"]
        stale._bid_clipboard.cut([self.B])
        stale.log.clear()
        callback()
        self.assertEqual(stale._bid_clipboard.bid_refs, [self.B])
        self.assertEqual(stale.log, [])

    def test_paste_target_needs_a_file_path_and_a_selected_bid_inside_the_selection(
        self,
    ):
        window = MainWindow.__new__(MainWindow)
        state = SimpleNamespace(
            selected_project_uids=["p1"],
            selected_project_file_path=None,
            get_selected_bid_refs=list,
            get_selected_bid_ref=lambda: None,
            selected_file_path=None,
        )
        window.ui_state_manager = state
        window._project_data_service = SimpleNamespace(
            find_project_uid_for_bid=lambda ref: "proj"
        )
        self.assertIsNone(window._get_bid_paste_target())
        state.selected_project_uids = []
        self.assertIsNone(window._get_bid_paste_target())
        state.selected_file_path = "C:/jobs/a.mdb"
        self.assertEqual(window._get_bid_paste_target(), ("C:/jobs/a.mdb", None))
        state.get_selected_bid_ref = lambda: self.A
        self.assertEqual(window._get_bid_paste_target(), ("C:/jobs/a.mdb", None))
        state.get_selected_bid_refs = lambda: [self.A]
        state.selected_file_path = "C:/jobs/other.mdb"
        self.assertEqual(window._get_bid_paste_target(), ("C:/jobs/a.mdb", "proj"))
        state.selected_project_uids = ["p1", "p2"]
        self.assertIsNone(window._get_bid_paste_target())


class MainWindowA3ProjectTreeCommandTests(unittest.TestCase):
    def _window(self, access):
        window = MainWindow.__new__(MainWindow)
        calls = []
        window.calls = calls
        window.ui_access_manager = access
        window.handlers = SimpleNamespace(
            delete=SimpleNamespace(
                duplicate_bid=lambda ref: calls.append(("duplicate", ref)),
                update_bid_job_status=lambda ref, uid: calls.append(
                    ("status", ref, uid)
                ),
                restore_bids=lambda refs: calls.append(("restore", refs)),
                move_bids=lambda refs, target: calls.append(("move", refs, target)),
            )
        )
        return window

    def test_context_commands_are_dispatched_only_when_the_exact_permission_holds(self):
        ref = BidRef("C:/jobs/a.mdb", "b1")
        allowed = SimpleNamespace(
            can_duplicate_bid=lambda r: True,
            can_edit_bid_job_status=lambda r: True,
            can_edit_bid_structure=lambda refs: True,
            can_create_bid=lambda path, project: True,
        )
        denied = SimpleNamespace(
            can_duplicate_bid=lambda r: False,
            can_edit_bid_job_status=lambda r: False,
            can_edit_bid_structure=lambda refs: False,
            can_create_bid=lambda path, project: False,
        )
        window = self._window(allowed)
        window._duplicate_project_tree_bid(ref)
        window._update_project_tree_bid_job_status(ref, "js1")
        window._restore_project_bids([ref])
        window._move_project_bids([ref], "proj")
        self.assertEqual(
            window.calls,
            [
                ("duplicate", ref),
                ("status", ref, "js1"),
                ("restore", [ref]),
                ("move", [ref], "proj"),
            ],
        )
        window = self._window(denied)
        window._duplicate_project_tree_bid(ref)
        window._update_project_tree_bid_job_status(ref, "js1")
        window._restore_project_bids([ref])
        window._move_project_bids([ref], "proj")
        self.assertEqual(window.calls, [])

    def test_a_move_needs_bids_one_database_structure_access_and_a_creatable_target(
        self,
    ):
        ref = BidRef("C:/jobs/a.mdb", "b1")
        other = BidRef("C:/jobs/other.mdb", "b2")
        created = []

        def make(structure=True, create=True):
            window = MainWindow.__new__(MainWindow)
            window.ui_access_manager = SimpleNamespace(
                can_edit_bid_structure=lambda refs: structure,
                can_create_bid=lambda path, project: (
                    created.append((path, project)) or create
                ),
            )
            return window

        self.assertIs(make()._can_move_project_bids([], "proj"), False)
        self.assertIs(
            make(structure=False)._can_move_project_bids([ref], "proj"), False
        )
        self.assertIs(make()._can_move_project_bids([ref, other], "proj"), False)
        created.clear()
        self.assertIs(make(create=False)._can_move_project_bids([ref], "proj"), False)
        self.assertEqual(created, [("C:/jobs/a.mdb", "proj")])
        self.assertIs(make()._can_move_project_bids([ref], "proj"), True)

    def test_menu_commands_without_a_controller_do_nothing_and_report_disabled(self):
        window = MainWindow.__new__(MainWindow)
        window.menu_controller = None
        window._trigger_project_tree_menu_command("copy")
        window._create_project_tree_bid("C:/jobs/a.mdb", None)
        window._create_project_tree_project("C:/jobs/a.mdb")
        self.assertIs(window._is_project_tree_menu_command_enabled("copy"), False)
        self.assertEqual(window._project_tree_export_formats(), [])
        log = []
        window.menu_controller = SimpleNamespace(
            trigger_menu_action=lambda key: log.append(("trigger", key)),
            new_project_at=lambda path, project: log.append(("bid", path, project)),
            new_folder_in=lambda path: log.append(("folder", path)),
            is_context_command_enabled=lambda key: key == "copy",
            get_export_formats=lambda: ["csv"],
        )
        window._trigger_project_tree_menu_command("copy")
        window._create_project_tree_bid("C:/jobs/a.mdb", "proj")
        window._create_project_tree_project("C:/jobs/a.mdb")
        self.assertIs(window._is_project_tree_menu_command_enabled("copy"), True)
        self.assertIs(window._is_project_tree_menu_command_enabled("cut"), False)
        self.assertEqual(window._project_tree_export_formats(), ["csv"])
        self.assertEqual(
            log,
            [
                ("trigger", "copy"),
                ("bid", "C:/jobs/a.mdb", "proj"),
                ("folder", "C:/jobs/a.mdb"),
            ],
        )

    def test_multi_selection_is_stored_and_the_toolbar_refreshed(self):
        window = MainWindow.__new__(MainWindow)
        log = []
        window.ui_state_manager = SimpleNamespace(
            set_bid_multi_selection=lambda refs: log.append(("bids", refs)),
            set_project_multi_selection=lambda uids, path: log.append(
                ("projects", uids, path)
            ),
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(refresh_toolbar=lambda: log.append(("toolbar",)))
        )
        window._on_project_multi_selection(["ref"], ["p1"], "C:/jobs/a.mdb")
        self.assertEqual(
            log,
            [("bids", ["ref"]), ("projects", ["p1"], "C:/jobs/a.mdb"), ("toolbar",)],
        )

    def test_the_context_bid_owns_the_active_bid_only_when_uid_and_path_all_match(self):
        selected = BidRef("C:/Jobs/A.mdb", "b1")
        current = BidRef("c:\\jobs\\a.mdb", "b1")
        window = MainWindow.__new__(MainWindow)
        window.ui_state_manager = SimpleNamespace(get_selected_bid_ref=lambda: selected)
        window._project_data_service = SimpleNamespace(
            get_current_bid_ref=lambda: current
        )
        self.assertIs(
            window._project_tree_context_owns_active_bid(BidRef("C:/jobs/a.mdb", "b1")),
            True,
        )
        self.assertIs(
            window._project_tree_context_owns_active_bid(BidRef("C:/jobs/a.mdb", "b2")),
            False,
        )
        self.assertIs(
            window._project_tree_context_owns_active_bid(BidRef("C:/jobs/z.mdb", "b1")),
            False,
        )
        window._project_data_service = SimpleNamespace(
            get_current_bid_ref=lambda: BidRef("C:/jobs/z.mdb", "b1")
        )
        self.assertIs(
            window._project_tree_context_owns_active_bid(BidRef("C:/jobs/a.mdb", "b1")),
            False,
        )
        window._project_data_service = SimpleNamespace(get_current_bid_ref=lambda: None)
        self.assertIs(
            window._project_tree_context_owns_active_bid(BidRef("C:/jobs/a.mdb", "b1")),
            False,
        )
        window.ui_state_manager = SimpleNamespace(get_selected_bid_ref=lambda: None)
        window._project_data_service = SimpleNamespace(
            get_current_bid_ref=lambda: current
        )
        self.assertIs(
            window._project_tree_context_owns_active_bid(BidRef("C:/jobs/a.mdb", "b1")),
            False,
        )


class MainWindowA3ImportProgressDialogTests(unittest.TestCase):
    """The project-import progress dialog: modality, ownership and cleanup."""

    def setUp(self):
        _startup_import_FakeStartupProgressDialog.instances = []
        _startup_import_FakeStartupProgressDialog.result_code = (
            QtWidgets.QDialog.DialogCode.Accepted
        )
        self.addCleanup(
            setattr,
            _startup_import_FakeStartupProgressDialog,
            "result_code",
            QtWidgets.QDialog.DialogCode.Accepted,
        )

    def _window(self, executed, *, flush=True, result=None):
        window = _startup_import__startup_import_window()
        self.target = import_args_use_case.ProjectImportTarget("target.mdb")
        self.flushed = []
        window._current_project_import_target = lambda: None
        window._deferred_persistence_manager = SimpleNamespace(
            flush_for_file=lambda path: self.flushed.append(path) or flush
        )
        window._import_project_files_from_args = SimpleNamespace(
            resolve_target=lambda current: self.target,
            uses_async_import=lambda target: False,
            execute_imports=lambda args, target, refresh_after_import=True: (
                executed.append((args, target, refresh_after_import))
                or (
                    result
                    if result is not None
                    else import_args_use_case.ProjectFileImportBatchResult(
                        target_db_path=target.file_path
                    )
                )
            ),
            build_no_target_result=lambda args: "no-target",
            build_flush_failure_result=lambda args, target: ("flush-failure", target),
            queue_imports=lambda args, target, completed: self.queued.append(
                (args, target, completed)
            ),
        )
        self.queued = []
        return window

    def _args(self, *names):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name in names:
                path = Path(tmp) / name
                path.write_text("x")
                paths.append(path)
            return _startup_import__project_file_args(*paths)

    def _run(self, window, args, dialog=_startup_import_FakeStartupProgressDialog):
        with patch.object(main_window_module, "ProgressDialog", dialog):
            return MainWindow._import_project_files_with_progress(window, args)

    class RejectedWithoutABatch(_startup_import_FakeStartupProgressDialog):
        def exec(self):
            self.result = None
            return QtWidgets.QDialog.DialogCode.Rejected

    def test_the_dialog_is_owned_by_the_window_and_released(self):
        executed = []
        window = self._window(executed)
        args = self._args("one.ost")
        result = self._run(window, args)
        (dialog,) = _startup_import_FakeStartupProgressDialog.instances
        self.assertIs(dialog.parent, window)
        self.assertEqual(dialog.cleanup_calls, 1)
        self.assertEqual(dialog.delete_later_calls, 1)
        self.assertEqual(dialog.filename, args.files[0].path)
        self.assertEqual(len(executed), 1)
        self.assertFalse(executed[0][2])
        self.assertIs(result, dialog.result)
        self.assertEqual(self.flushed, ["target.mdb"])

    def test_a_rejected_dialog_reports_every_file_as_failed_and_is_still_released(self):
        executed = []
        window = self._window(executed)
        args = self._args("one.ost", "two.osp")
        result = self._run(window, args, self.RejectedWithoutABatch)
        (dialog,) = _startup_import_FakeStartupProgressDialog.instances
        self.assertEqual(dialog.cleanup_calls, 1)
        self.assertEqual(dialog.delete_later_calls, 1)
        self.assertEqual(dialog.filename, "2 project files")
        self.assertEqual(
            [(item.source_path, item.success, item.message) for item in result.results],
            [
                (item.path, False, "The file could not be imported.")
                for item in args.files
            ],
        )
        self.assertEqual(result.target_db_path, "target.mdb")

    def test_an_accepted_dialog_without_a_batch_result_is_a_failure_and_logs_the_error(
        self,
    ):
        executed = []
        window = self._window(executed)

        class NoResult(_startup_import_FakeStartupProgressDialog):
            def exec(self):
                self.result = True
                self.error = RuntimeError("worker boom")
                return self.result_code

        args = self._args("one.ost")
        with (
            patch.object(main_window_module, "ProgressDialog", NoResult),
            self.assertLogs(
                "ost_visualizer.presentation.main_window", level="ERROR"
            ) as captured,
        ):
            result = MainWindow._import_project_files_with_progress(window, args)
        self.assertIn("worker raised: ", captured.output[0])
        self.assertNotIn("worker boom", captured.output[0])
        self.assertEqual([item.success for item in result.results], [False])
        with self.assertNoLogs(
            "ost_visualizer.presentation.main_window", level="ERROR"
        ):
            quiet = self._run(self._window(executed), args, self.RejectedWithoutABatch)
        self.assertEqual([item.success for item in quiet.results], [False])

    def test_a_result_that_arrived_is_kept_however_the_dialog_ends(self):
        class Rejected(_startup_import_FakeStartupProgressDialog):
            result_code = QtWidgets.QDialog.DialogCode.Rejected

        class BrokenCleanup(_startup_import_FakeStartupProgressDialog):
            def cleanup(self):
                msg = "cleanup failed"
                raise RuntimeError(msg)

        for dialog_class in (Rejected, BrokenCleanup):
            with self.subTest(dialog=dialog_class.__name__):
                result = self._run(
                    self._window([]), self._args("one.ost"), dialog_class
                )
                dialog = dialog_class.instances[-1]
                self.assertIs(result, dialog.result)
                self.assertEqual(dialog.delete_later_calls, 1)

    def test_an_uncertain_import_clears_the_undo_history_and_says_so(self):
        cleared = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED
        plain = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
        unknown = MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN
        refused = MutationOutcomeStatus.REJECTED
        elsewhere = cleared.replace("cleared", "cleared in other windows")
        for status, history, second, shown_file, message, kept in (
            (unknown, True, False, "target.mdb", cleared, False),
            (unknown, False, False, "target.mdb", plain, False),
            (unknown, True, False, "other.mdb", plain, True),
            (unknown, True, True, "other.mdb", elsewhere, True),
            (refused, True, False, "target.mdb", "damaged", True),
        ):
            with self.subTest(status=status, history=history, shown_file=shown_file):
                batch = import_args_use_case.ProjectFileImportBatchResult(
                    results=[
                        import_args_use_case.ProjectFileImportResult(
                            source_path="one.ost",
                            success=False,
                            message=plain if status == unknown else "damaged",
                            outcome_status=status,
                        ),
                        import_args_use_case.ProjectFileImportResult(
                            source_path="two.ost", success=True, message="imported"
                        ),
                    ],
                    target_db_path="target.mdb",
                    refresh_pending=True,
                )
                window = self._window([], result=batch)
                window._startup_load_complete = window._main_window_ready = True
                reload = Mock(side_effect=lambda result: result)
                window._import_project_files_from_args.refresh_import_result = reload
                undo = window._undo_service = UndoRedoService()
                second_undo = UndoRedoService()
                second_undo.join_main_window(undo)
                for service, filled in ((undo, history), (second_undo, second)):
                    service.set_active_bid(BidRef(shown_file, "1"))
                    if filled:
                        service.push_local(lambda: True, lambda: True)
                window._select_project_file_import_result = lambda _result: None
                shown = []
                window._show_project_file_import_result = shown.append
                window._pending_project_file_args.append(self._args("one.ost"))
                with patch.object(
                    main_window_module,
                    "ProgressDialog",
                    _startup_import_FakeStartupProgressDialog,
                ):
                    MainWindow._run_pending_project_file_imports(window)
                reload.assert_called_once()
                self.assertEqual(
                    [item.message for item in shown[0].results], [message, "imported"]
                )
                self.assertIs(undo.can_undo(), kept)
                self.assertIs(second_undo.can_undo(), False)

    def test_an_uncertain_import_clears_the_history_also_when_a_view_raises(self):
        batch = import_args_use_case.ProjectFileImportBatchResult(
            results=[
                import_args_use_case.ProjectFileImportResult(
                    source_path="one.ost",
                    success=False,
                    message=UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
                    outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                )
            ],
            target_db_path="target.mdb",
            refresh_pending=True,
        )
        window = self._window([])
        window._import_project_files_from_args.refresh_import_result = Mock(
            side_effect=RuntimeError("a view")
        )
        window._undo_service = UndoRedoService()
        window._undo_service.set_active_bid(BidRef("target.mdb", "1"))
        window._undo_service.push_local(lambda: True, lambda: True)
        with self.assertLogs(main_window_module.logger, "ERROR") as logs:
            result = MainWindow._refreshed_project_file_import_result(window, batch)
        self.assertEqual(
            logs.output,
            [
                (
                    f"ERROR:{main_window_module.__name__}:Error refreshing after "
                    "project file import: RuntimeError"
                )
            ],
        )
        self.assertIs(window._undo_service.can_undo(), False)
        self.assertEqual(
            [item.message for item in result.results],
            [UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED],
        )

    def test_a_failing_cleanup_of_the_progress_window_is_logged(self):
        class BrokenCleanup(_startup_import_FakeStartupProgressDialog):
            def cleanup(self):
                msg = "cleanup failed"
                raise RuntimeError(msg)

        with self.assertLogs(main_window_module.logger, "ERROR") as logs:
            self._run(self._window([]), self._args("one.ost"), BrokenCleanup)
        self.assertEqual(
            logs.output,
            [
                (
                    f"ERROR:{main_window_module.__name__}:Failed to clean up the import "
                    "progress window: RuntimeError"
                )
            ],
        )

    def test_a_dialog_that_raises_while_running_is_still_released(self):
        window = self._window([])

        class Exploding(_startup_import_FakeStartupProgressDialog):
            def exec(self):
                raise _exec_failed()

        args = self._args("one.ost")
        with (
            patch.object(main_window_module, "ProgressDialog", Exploding),
            self.assertRaisesRegex(RuntimeError, "exec failed"),
        ):
            MainWindow._import_project_files_with_progress(window, args)
        (dialog,) = Exploding.instances[-1:]
        self.assertEqual(dialog.cleanup_calls, 1)
        self.assertEqual(dialog.delete_later_calls, 1)

    def test_every_early_exit_returns_before_a_dialog_is_created(self):
        executed = []
        window = self._window(executed)
        rejected = [_A3Rejected(value="bad.txt", reason="Unsupported file type.")]
        empty = import_args_use_case.ProjectFileArgs(files=[], rejected=rejected)
        result = self._run(window, empty)
        self.assertEqual(result.rejected, rejected)
        self.assertEqual(result.results, [])
        args = self._args("one.ost")
        window.ui_access_manager = SimpleNamespace(is_allowed=lambda feature: False)
        denied = self._run(window, args)
        self.assertEqual(
            [(item.success, item.message) for item in denied.results],
            [(False, "Import is not available for the selected database.")],
        )
        window = self._window(executed)
        window._import_project_files_from_args.resolve_target = lambda current: None
        self.assertEqual(self._run(window, args), "no-target")
        window = self._window(executed, flush=False)
        self.assertEqual(self._run(window, args), ("flush-failure", self.target))
        window = self._window(executed)
        window._import_project_files_from_args.uses_async_import = lambda target: True
        self.assertIsNone(self._run(window, args))
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(self.queued[0][2], window._complete_async_project_file_imports)
        self.assertEqual(_startup_import_FakeStartupProgressDialog.instances, [])
        self.assertEqual(executed, [])

    def test_the_create_database_dialog_result_needs_both_acceptance_and_a_path(self):
        class Controller:
            def __init__(self, path):
                self.path = path

            def create_new_database(self, name=None, progress_callback=None):
                return self.path

        cases = (
            (QtWidgets.QDialog.DialogCode.Accepted, "created.mdb", "created.mdb"),
            (QtWidgets.QDialog.DialogCode.Rejected, "created.mdb", None),
            (QtWidgets.QDialog.DialogCode.Accepted, "", None),
            (QtWidgets.QDialog.DialogCode.Accepted, None, None),
        )
        for code, path, expected in cases:
            with self.subTest(code=code, path=path):
                window = MainWindow.__new__(MainWindow)
                window._saved_files_service = Mock(notices_held=contextlib.nullcontext)
                window.app_controller = Controller(path)

                class Dialog(_dialog_lifecycle_support_FakeProgressDialog):
                    result_code = code

                with patch.object(main_window_module, "ProgressDialog", Dialog):
                    self.assertEqual(
                        MainWindow._create_database_with_progress(window), expected
                    )


class MainWindowA3ImportCompletionTests(unittest.TestCase):
    def _result(self, **kwargs):
        return import_args_use_case.ProjectFileImportBatchResult(**kwargs)

    def _recorders(self):
        calls = []
        patchers = [
            patch.object(
                main_window_module,
                name,
                lambda parent, title, details, level=level, **_log: calls.append(
                    (level, title, details)
                ),
            )
            for name, level in (
                ("show_info", "info"),
                ("show_warning", "warning"),
                ("show_error", "critical"),
            )
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        return calls

    def test_rejected_only_batches_are_reported_as_errors(self):
        calls = self._recorders()
        window = _startup_import__startup_import_window()
        MainWindow._show_project_file_import_result(
            window,
            self._result(
                rejected=[_A3Rejected(value="bad.txt", reason="Unsupported.")]
            ),
        )
        self.assertEqual(
            calls,
            [("critical", MAIN_WINDOW_TITLE_IMPORT_ERROR, "bad.txt: Unsupported.")],
        )

    def test_the_log_of_a_failed_file_has_its_path_and_state_but_not_the_shown_text(
        self,
    ):
        customer_text = "Customer Smith offer 4711"
        item = import_args_use_case.ProjectFileImportResult
        ok = item(source_path="C:/i/ok.ost", success=True, message="Imported.")
        bad = item(source_path="C:/i/bad.ost", success=False, message=customer_text)
        refused = item(
            source_path="C:/i/shared.osp",
            success=False,
            message=customer_text,
            outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
        )
        rejected = _A3Rejected(value="bad.txt", reason="Unsupported.")
        for results, unread, box, expected in (
            ([bad], [], "critical", "C:/i/bad.ost: failed"),
            ([refused], [], "critical", "C:/i/shared.osp: failed_before_commit"),
            (
                [ok, bad],
                [rejected],
                "warning",
                "C:/i/ok.ost: imported; C:/i/bad.ost: failed; bad.txt: Unsupported.",
            ),
        ):
            with (
                self.subTest(expected),
                patch.object(QtWidgets.QMessageBox, box) as shown,
                self.assertLogs(main_window_module.logger, "DEBUG") as logs,
            ):
                MainWindow._show_project_file_import_result(
                    _startup_import__startup_import_window(),
                    self._result(
                        results=results, rejected=unread, target_db_path="t.mdb"
                    ),
                )
                self.assertIn(customer_text, shown.call_args.args[2])
                self.assertEqual(
                    [record.getMessage() for record in logs.records],
                    [f"Project file import: {expected}"],
                )

    def test_a_committed_import_whose_projection_failed_is_a_warning_not_a_success(
        self,
    ):
        calls = self._recorders()
        window = _startup_import__startup_import_window()
        item = import_args_use_case.ProjectFileImportResult(
            source_path="a.ost",
            success=True,
            message="Imported but the view could not refresh.",
            outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        )
        MainWindow._show_project_file_import_result(
            window, self._result(results=[item], target_db_path="t.mdb")
        )
        self.assertEqual(
            calls,
            [
                (
                    "warning",
                    MAIN_WINDOW_TITLE_IMPORT_COMPLETE,
                    (
                        'Successfully imported "a.ost" into the database.\n'
                        "a.ost: Imported but the view could not refresh."
                    ),
                )
            ],
        )

    def test_selection_after_an_import_needs_a_loaded_bid_or_the_matching_target(self):
        window = _startup_import__startup_import_window()
        log = []
        window.project_view = SimpleNamespace(
            restore_bid_selection=lambda ref: log.append(("bid", ref)),
            restore_project_selection=lambda uid, path: log.append(
                ("project", uid, path)
            ),
            restore_file_selection=lambda path: log.append(("file", path)),
        )
        selected = {"ref": None, "loaded": True}
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: selected["ref"]
        )
        window._project_data_service = SimpleNamespace(
            get_bid=lambda ref: (
                self.fail("a missing selection must not be looked up")
                if ref is None
                else selected["loaded"]
            )
        )

        def select(result):
            return MainWindow._select_project_file_import_result(window, result)

        select(self._result(selected_project_uid="p1", target_db_path="t.mdb"))
        select(self._result(selected_project_uid="p1"))
        select(self._result(selected_project_uid=None, target_db_path="t.mdb"))
        select(self._result())
        self.assertEqual(log, [("project", "p1", "t.mdb"), ("file", "t.mdb")])
        log.clear()
        selected["ref"] = BidRef("t.mdb", "b1")
        select(self._result(selected_project_uid="p1", target_db_path="t.mdb"))
        self.assertEqual(log, [("bid", selected["ref"])])
        log.clear()
        selected["loaded"] = None
        select(self._result(selected_project_uid="p1", target_db_path="t.mdb"))
        self.assertEqual(log, [("project", "p1", "t.mdb")])

    def test_import_scheduling_waits_for_load_ready_and_no_other_import(self):
        window = _startup_import__startup_import_window()
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, callback: scheduled.append((delay, callback)),
        ):
            window._schedule_pending_project_file_imports()
            self.assertEqual(scheduled, [])
            window._pending_project_file_args = [object()]
            for loaded, ready, running, flag in (
                (False, True, False, False),
                (True, False, False, False),
                (True, True, True, False),
                (True, True, False, True),
            ):
                window._startup_load_complete = loaded
                window._main_window_ready = ready
                window._project_file_import_running = running
                window._project_file_import_scheduled = flag
                window._schedule_pending_project_file_imports()
                self.assertEqual(scheduled, [], (loaded, ready, running, flag))
            window._project_file_import_scheduled = False
            window._project_file_import_running = False
            window._schedule_pending_project_file_imports()
            self.assertEqual(scheduled, [(0, window._run_pending_project_file_imports)])
            self.assertTrue(window._project_file_import_scheduled)

    def test_a_run_with_nothing_queued_leaves_the_selection_alone(self):
        window = _startup_import__startup_import_window()
        window._startup_load_complete = True
        window._main_window_ready = True
        window._project_file_import_scheduled = True
        window._import_project_files_with_progress = Mock()
        window._select_project_file_import_result = Mock()
        with patch.object(QtCore.QTimer, "singleShot") as timer:
            window._run_pending_project_file_imports()
            window._schedule_pending_project_file_imports()
        window._import_project_files_with_progress.assert_not_called()
        window._select_project_file_import_result.assert_not_called()
        timer.assert_not_called()
        self.assertFalse(window._project_file_import_scheduled)
        self.assertFalse(window._project_file_import_running)

    def test_the_loaded_flag_is_set_before_the_waiting_files_are_scheduled(self):
        window = _startup_import__startup_import_window()
        window._main_window_ready = True
        window._pending_project_file_args = [object()]
        window.app_controller = SimpleNamespace(
            load_files_from_config=list, has_any_databases=lambda: True
        )
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, callback: scheduled.append((delay, callback)),
        ):
            window._load_files_from_config()
        self.assertEqual(
            scheduled,
            [
                (0, window._restore_deferred_workspace_state),
                (0, window._run_pending_project_file_imports),
            ],
        )

    def _async_import_window(self):
        _app()
        window = _startup_import__startup_import_window()
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        window._startup_load_complete = True
        window._main_window_ready = True
        window._project_file_import_running = True
        return window

    def test_an_async_import_selects_the_project_before_it_shows_the_result(self):
        window = self._async_import_window()
        steps = []
        window._select_project_file_import_result = lambda result: steps.append(
            ("select", result)
        )
        window._show_project_file_import_result = lambda result: steps.append(
            ("show", result)
        )
        result = self._result()
        window._complete_async_project_file_imports(result)
        self.assertEqual(steps, [("select", result), ("show", result)])

    def test_a_failing_async_completion_does_not_block_later_imports(self):
        window = self._async_import_window()
        window._pending_project_file_args = [object()]
        window._select_project_file_import_result = Mock(side_effect=_import_boom())
        with (
            patch.object(QtCore.QTimer, "singleShot") as timer,
            self.assertRaisesRegex(RuntimeError, "import boom"),
        ):
            window._complete_async_project_file_imports(self._result())
        self.assertFalse(window._project_file_import_running)
        timer.assert_called_once_with(0, window._run_pending_project_file_imports)

    def test_the_success_line_names_the_imported_file_not_the_failed_one(self):
        result = self._result(
            results=[
                import_args_use_case.ProjectFileImportResult(
                    source_path="bad.ost", success=False, message="Corrupt file."
                ),
                import_args_use_case.ProjectFileImportResult(
                    source_path="ok.ost", success=True, message="Imported."
                ),
            ]
        )
        self.assertEqual(
            MainWindow._format_project_file_import_details(
                _startup_import__startup_import_window(), result
            ).splitlines(),
            [
                'Successfully imported "ok.ost" into the database.',
                "bad.ost: Corrupt file.",
            ],
        )

    def test_a_pending_run_waits_while_another_import_runs(self):
        window = _startup_import__startup_import_window()
        window._import_project_files_with_progress = lambda _args: self.fail(
            "Two imports must not overlap"
        )
        window._startup_load_complete = True
        window._main_window_ready = True
        window._pending_project_file_args = [object()]
        window._project_file_import_running = True
        window._project_file_import_scheduled = True
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, cb: scheduled.append(delay),
        ):
            window._run_pending_project_file_imports()
        self.assertFalse(window._project_file_import_scheduled)
        self.assertTrue(window._project_file_import_running)
        self.assertEqual(scheduled, [])
        self.assertEqual(len(window._pending_project_file_args), 1)

    def test_a_second_start_without_files_schedules_no_import(self):
        window = _startup_import__startup_import_window()
        window._startup_load_complete = True
        window._main_window_ready = True
        window._pending_project_file_args = []
        with patch.object(QtCore.QTimer, "singleShot") as single_shot:
            window.enqueue_project_file_args(import_args_use_case.ProjectFileArgs())
        single_shot.assert_not_called()
        self.assertEqual(window._pending_project_file_args, [])

    def test_arguments_queued_during_an_import_are_scheduled_after_it_finishes(self):
        window = _startup_import__startup_import_window()
        window._startup_load_complete = True
        window._main_window_ready = True
        window._pending_project_file_args = [
            import_args_use_case.ProjectFileArgs(files=[], rejected=[])
        ]
        queued = import_args_use_case.ProjectFileArgs(files=[], rejected=[])

        def import_and_enqueue(args):
            window._pending_project_file_args.append(queued)
            return self._result()

        window._import_project_files_with_progress = import_and_enqueue
        window._select_project_file_import_result = lambda result: None
        window._show_project_file_import_result = lambda result: None
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, callback: scheduled.append((delay, callback)),
        ):
            window._run_pending_project_file_imports()
        self.assertEqual(scheduled, [(0, window._run_pending_project_file_imports)])
        self.assertEqual(window._pending_project_file_args, [queued])
        self.assertTrue(window._project_file_import_scheduled)
        self.assertFalse(window._project_file_import_running)

    def test_a_synchronous_run_marks_itself_running_until_the_projection_finished(self):
        window = _startup_import__startup_import_window()
        window._startup_load_complete = True
        window._main_window_ready = True
        window._pending_project_file_args = [
            import_args_use_case.ProjectFileArgs(files=[], rejected=[])
        ]
        seen = []
        result = self._result()
        window._import_project_files_with_progress = lambda args: result
        window._select_project_file_import_result = lambda r: seen.append(
            ("select", window._project_file_import_running)
        )
        window._show_project_file_import_result = lambda r: seen.append(
            ("show", window._project_file_import_running)
        )
        window._run_pending_project_file_imports()
        self.assertEqual(seen, [("select", True), ("show", True)])
        self.assertFalse(window._project_file_import_running)
        self.assertEqual(window._pending_project_file_args, [])
        # an asynchronous batch keeps the running flag until its completion callback
        window._pending_project_file_args = [
            import_args_use_case.ProjectFileArgs(files=[], rejected=[])
        ]
        window._import_project_files_with_progress = lambda args: None
        window._run_pending_project_file_imports()
        self.assertTrue(window._project_file_import_running)
        _app()
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        window._select_project_file_import_result = lambda r: None
        window._show_project_file_import_result = lambda r: None
        with patch.object(QtCore.QTimer, "singleShot"):
            window._complete_async_project_file_imports(result)
        self.assertFalse(window._project_file_import_running)

    def test_import_steps_deferred_by_a_shutdown_are_keyed_by_their_own_names(self):
        window = _startup_import__startup_import_window()
        window._startup_load_complete = True
        window._main_window_ready = True
        window._pending_project_file_args = [
            import_args_use_case.ProjectFileArgs(files=[], rejected=[])
        ]
        window._collaboration_shutdown_pending = True
        window._schedule_pending_project_file_imports()
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["schedule_project_file_imports"]
        )
        window._shutdown_deferred_callbacks.clear()
        window._run_pending_project_file_imports()
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["run_project_file_imports"]
        )
        window._shutdown_deferred_callbacks.clear()
        window._collaboration_shutdown_pending = False
        result = self._result()

        def import_then_start_shutdown(args):
            window._collaboration_shutdown_pending = True
            return result

        window._import_project_files_with_progress = import_then_start_shutdown
        window._run_pending_project_file_imports()
        self.assertIn(
            "complete_project_file_imports", window._shutdown_deferred_callbacks
        )
        window._shutdown_deferred_callbacks.clear()
        window._collaboration_shutdown_pending = False
        refreshing = import_args_use_case.ProjectFileImportBatchResult(
            refresh_pending=True
        )
        window._pending_project_file_args = [
            import_args_use_case.ProjectFileArgs(files=[], rejected=[])
        ]
        window._import_project_files_with_progress = lambda args: refreshing

        def refresh(result):
            window._collaboration_shutdown_pending = True
            return result

        window._import_project_files_from_args = SimpleNamespace(
            refresh_import_result=refresh
        )
        window._run_pending_project_file_imports()
        self.assertIn(
            "complete_project_file_imports", window._shutdown_deferred_callbacks
        )

    def test_an_async_completion_deferred_by_a_shutdown_is_keyed_by_its_name(self):
        _app()
        window = _startup_import__startup_import_window()
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        window._collaboration_shutdown_pending = True
        window._project_file_import_running = True
        window._complete_async_project_file_imports(self._result())
        self.assertEqual(
            list(window._shutdown_deferred_callbacks), ["complete_project_file_imports"]
        )
        self.assertIs(window._project_file_import_running, False)

    def test_a_refresh_that_starts_a_shutdown_defers_the_async_completion_under_its_name(
        self,
    ):
        _app()
        window = _startup_import__startup_import_window()
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)

        def refresh(result):
            window._collaboration_shutdown_pending = True
            return result

        window._import_project_files_from_args = SimpleNamespace(
            refresh_import_result=refresh
        )
        window._complete_async_project_file_imports(
            import_args_use_case.ProjectFileImportBatchResult(refresh_pending=True)
        )
        self.assertIn(
            "complete_project_file_imports", window._shutdown_deferred_callbacks
        )

    def test_config_load_projects_a_loaded_catalog_or_asks_for_a_first_database(self):
        for loaded, has_databases, protected, prompt in (
            (True, True, False, False),
            (False, True, False, False),
            (False, False, False, True),
            (False, False, True, False),
        ):
            with self.subTest(
                loaded=loaded, has_databases=has_databases, protected=protected
            ):
                window = _startup_import__startup_import_window()
                window._file_state_model.file_is_protected = protected
                window._needs_create_database_prompt = False
                synced = []
                window.app_controller = SimpleNamespace(
                    load_files_from_config=lambda loaded=loaded: loaded,
                    has_any_databases=lambda has=has_databases: has,
                )
                window.handlers = SimpleNamespace(
                    ui_event=SimpleNamespace(
                        sync_after_startup_load=lambda *, synced=synced: synced.append(
                            True
                        )
                    )
                )
                timers = []
                window._schedule_pending_project_file_imports = (
                    lambda *, timers=timers: timers.append("schedule")
                )
                with patch.object(
                    QtCore.QTimer,
                    "singleShot",
                    side_effect=lambda delay, cb, *, timers=timers: timers.append(
                        (delay, cb)
                    ),
                ):
                    window._load_files_from_config()
                self.assertEqual(synced, [True] if loaded else [])
                self.assertIs(window._needs_create_database_prompt, prompt)
                self.assertTrue(window._startup_load_complete)
                self.assertEqual(
                    timers, [(0, window._restore_deferred_workspace_state), "schedule"]
                )

    def test_showing_the_main_window_schedules_update_check_and_first_database_prompt(
        self,
    ):
        window = _startup_import__startup_import_window()
        log = []
        window._workspace_state_coordinator = SimpleNamespace(
            show_main_window=lambda: log.append("show")
        )
        window.raise_ = lambda: log.append("raise")
        window.activateWindow = lambda: log.append("activate")
        window._saved_files_service = SimpleNamespace(
            report_files_not_read=lambda: log.append("report")
        )
        window._update_service = object()
        window._needs_create_database_prompt = True
        timers = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, cb: timers.append((delay, cb)),
        ):
            window._show_main_window()
        self.assertEqual(log, ["show", "raise", "activate", "report"])
        self.assertEqual(
            timers,
            [(0, window._check_for_updates), (0, window._prompt_create_database)],
        )
        self.assertFalse(window._needs_create_database_prompt)
        window._update_service = None
        timers.clear()
        with patch.object(
            QtCore.QTimer, "singleShot", side_effect=lambda delay, cb: timers.append(cb)
        ):
            window._show_main_window()
        self.assertEqual(timers, [])


class MainWindowA3ShutdownBookkeepingTests(unittest.TestCase):
    def _window(self, **flags):
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = flags.get("pending", False)
        window._collaboration_shutdown_complete = flags.get("complete", False)
        window._application_shutdown_finalized = flags.get("finalized", False)
        window._shutdown_deferred_callbacks = {}
        window._shutdown_hidden_windows = ()
        return window

    def test_the_shutdown_is_terminal_when_either_final_flag_is_set(self):
        self.assertIs(self._window()._application_shutdown_terminal(), False)
        self.assertIs(
            self._window(pending=True)._application_shutdown_terminal(), False
        )
        self.assertIs(
            self._window(complete=True)._application_shutdown_terminal(), True
        )
        self.assertIs(
            self._window(finalized=True)._application_shutdown_terminal(), True
        )

    def test_callbacks_are_deferred_only_while_a_shutdown_is_in_progress(self):
        def callback():
            return None

        idle = self._window()
        self.assertIs(idle._defer_during_application_shutdown("k", callback), False)
        self.assertEqual(idle._shutdown_deferred_callbacks, {})
        pending = self._window(pending=True)
        self.assertIs(pending._defer_during_application_shutdown("k", callback), True)
        self.assertEqual(pending._shutdown_deferred_callbacks, {"k": callback})
        terminal = self._window(complete=True)
        self.assertIs(terminal._defer_during_application_shutdown("k", callback), True)
        self.assertEqual(terminal._shutdown_deferred_callbacks, {})

    def test_resuming_after_an_abort_shows_hidden_windows_once_and_replays_with_zero_delay(
        self,
    ):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owned = QtWidgets.QWidget()
        stranger = QtWidgets.QWidget()
        destroyed = QtWidgets.QWidget()
        for widget in (owned, stranger):
            self.addCleanup(widget.deleteLater)
        window = self._window()
        window._detached_plan_windows = lambda: (owned,)
        window.get_mesh_window = lambda: None
        shown = []
        window._shutdown_hidden_windows = (owned, stranger, destroyed)
        _a3_delete(destroyed)
        owned.show = lambda: shown.append("owned")
        stranger.show = lambda: shown.append("stranger")
        calls = []
        window._shutdown_deferred_callbacks = {
            "other": lambda: calls.append("other"),
            "show_main_window": lambda: calls.append("show"),
            "load_files_from_config": lambda: calls.append("load"),
        }
        timers = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, cb: timers.append((delay, cb)),
        ):
            window._resume_shutdown_deferred_callbacks()
            window._resume_shutdown_deferred_callbacks()
        self.assertEqual(shown, ["owned"])
        self.assertEqual(window._shutdown_hidden_windows, ())
        self.assertEqual([delay for delay, _cb in timers], [0, 0, 0])
        for _delay, callback in timers:
            callback()
        self.assertEqual(calls, ["load", "show", "other"])
        app.processEvents()

    def test_update_check_reports_only_available_updates_with_version_information(self):
        for result, expected in (
            ((False, {"version": "2.0"}), []),
            ((True, None), []),
            ((True, {}), []),
            ((True, {"version": "2.0"}), [{"version": "2.0"}]),
        ):
            with self.subTest(result=result):
                emitted = []
                window = self._window()
                window._update_service = SimpleNamespace(
                    check_for_updates=lambda r=result: r
                )
                window.update_dialog_requested = SimpleNamespace(emit=emitted.append)
                with patch(
                    "ost_visualizer.presentation.main_window.threading.Thread"
                ) as thread_factory:
                    window._check_for_updates()
                with self.assertNoLogs(
                    "ost_visualizer.presentation.main_window", level="ERROR"
                ):
                    thread_factory.call_args.kwargs["target"]()
                self.assertEqual(emitted, expected)
        # an update found after the shutdown became terminal is not reported
        emitted = []
        window = self._window()
        window._update_service = SimpleNamespace(
            check_for_updates=lambda: (True, {"version": "2.0"})
        )
        window.update_dialog_requested = SimpleNamespace(emit=emitted.append)
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread"
        ) as thread_factory:
            window._check_for_updates()
        window._application_shutdown_finalized = True
        thread_factory.call_args.kwargs["target"]()
        self.assertEqual(emitted, [])

    def test_close_ignores_windows_that_are_hidden_destroyed_or_missing(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        visible, hidden, destroyed = [QtWidgets.QWidget() for _ in range(3)]
        for widget in (window, visible, hidden):
            self.addCleanup(widget.deleteLater)
        window.handlers = SimpleNamespace(
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            )
        )
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._application_shutdown_finalized = False
        window._shutdown_deferred_callbacks = {}
        window._shutdown_hidden_windows = ()
        visible.show()
        _a3_delete(destroyed)
        window._detached_plan_windows = lambda: (visible, hidden, destroyed)
        window.get_mesh_window = lambda: None
        timers = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, cb: timers.append((delay, cb)),
        ):
            window.close()
        self.assertEqual(window._shutdown_hidden_windows, (visible,))
        self.assertFalse(visible.isVisible())
        self.assertEqual([delay for delay, _cb in timers], [0])
        self.assertTrue(window._collaboration_shutdown_pending)
        app.processEvents()


class MainWindowA3DetachedWindowActionTests(unittest.TestCase):
    """Annotation / View window visibility, restore rules and action sync."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    BID = BidRef("C:/jobs/a.mdb", "b1")

    def _window(
        self,
        *,
        takeoff=True,
        bid=True,
        page="p1",
        annotation_open=False,
        view_open=False,
        view_lifecycle=False,
        annotation_lifecycle=False,
    ):
        window = MainWindow.__new__(MainWindow)
        self.log = []
        log = self.log
        window.tab_widget = SimpleNamespace(
            currentIndex=lambda: TAB_INDEX_TAKEOFF if takeoff else TAB_INDEX_PROJECTS
        )
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: self.BID if bid else None,
            active_page_uid=page,
        )
        window.plan_view = None
        window._project_data_service = SimpleNamespace(
            get_page=lambda uid: object() if uid == "p1" else None
        )
        window._workspace_state_model = make_workspace_state_model()
        window._annotation_window_action = _A3QAction("annotation")
        window._view_window_action = _A3QAction("view")
        for action in (window._annotation_window_action, window._view_window_action):
            action.setCheckable(True)
            action.toggled.connect(lambda checked: log.append(("toggled", checked)))
        self.annotation_open = annotation_open
        self.view_open = view_open
        annotation_view = SimpleNamespace(
            bid_ref=BidRef("C:/jobs/other.mdb", "b9"),
            target_page_uid="p9",
            target_named_view_uid="nv9",
        )
        window._annotation_view_manager = SimpleNamespace(
            is_view_open=lambda: self.annotation_open,
            get_window=lambda: "annotation-window",
            has_active_view_lifecycle=lambda: annotation_lifecycle,
            get_active_view=lambda: annotation_view,
            open_view=lambda *args, **kwargs: log.append(
                ("annotation.open", args, kwargs)
            ),
            close_view=lambda: log.append(("annotation.close",)),
        )
        window._view_window_manager = SimpleNamespace(
            is_view_open=lambda: self.view_open,
            get_window=lambda: "view-window",
            has_active_view_lifecycle=lambda: view_lifecycle,
            open_view=lambda *args, **kwargs: log.append(("view.open", args, kwargs)),
            close_view=lambda: log.append(("view.close",)),
        )
        return window

    def test_restore_and_open_rules_follow_bid_page_tab_and_open_windows(self):
        window = self._window()
        self.assertTrue(window.can_open_annotation_window())
        self.assertTrue(window.can_restore_annotation_window())
        self.assertFalse(window.can_open_view_window())
        self.assertFalse(window.can_restore_view_window())
        self.assertIs(window.is_annotation_window_open(), False)
        self.assertIs(window.is_view_window_open(), False)
        self.assertEqual(window.get_annotation_window(), "annotation-window")
        self.assertEqual(window.get_view_window(), "view-window")
        window = self._window(annotation_open=True, view_open=True)
        self.assertIs(window.is_annotation_window_open(), True)
        self.assertIs(window.is_view_window_open(), True)
        self.assertTrue(window.can_open_view_window())
        self.assertTrue(window.can_restore_view_window())
        self.assertFalse(
            self._window(takeoff=False, annotation_open=True).can_restore_view_window()
        )
        self.assertFalse(self._window(takeoff=False).can_restore_annotation_window())
        self.assertTrue(self._window(takeoff=False).can_open_annotation_window())
        self.assertFalse(self._window(bid=False).can_open_annotation_window())
        self.assertFalse(self._window(page=None).can_open_annotation_window())
        self.assertFalse(self._window(page="missing").can_open_annotation_window())

    def test_showing_a_window_that_cannot_be_restored_only_unchecks_its_action(self):
        window = self._window(takeoff=False)
        window._annotation_window_action.setChecked(True)
        self.log.clear()
        window.set_annotation_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertFalse(window._annotation_window_action.isChecked())
        self.assertFalse(window._annotation_window_action.signalsBlocked())
        self.assertEqual(self.log, [])
        window = self._window(annotation_open=False)
        window._view_window_action.setChecked(True)
        self.log.clear()
        window.set_view_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertFalse(window._view_window_action.isChecked())
        self.assertFalse(window._view_window_action.signalsBlocked())
        self.assertEqual(self.log, [])

    def test_opening_the_annotation_window_checks_the_action_silently_and_opens_once(
        self,
    ):
        window = self._window()
        window.set_annotation_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertTrue(window._annotation_window_action.isChecked())
        self.assertEqual(
            self.log,
            [
                (
                    "annotation.open",
                    (self.BID, "p1", None),
                    {
                        "initial_geometry": None,
                        "initial_is_maximized": False,
                        "initial_is_fullscreen": False,
                        "navigation_source": DetachedViewNavigationSource.WINDOW_TOGGLE,
                    },
                )
            ],
        )
        self.annotation_open = True
        self.log.clear()
        window.set_annotation_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertEqual(self.log, [])

    def test_opening_a_detached_window_hands_its_source_to_the_manager(self):
        for setter, entry, annotation_open in (
            ("set_annotation_window_visible", "annotation.open", False),
            ("set_view_window_visible", "view.open", True),
        ):
            for source in (
                DetachedViewNavigationSource.WINDOW_TOGGLE,
                DetachedViewNavigationSource.RESTORE,
            ):
                with self.subTest(setter=setter, source=source):
                    window = self._window(annotation_open=annotation_open)
                    getattr(window, setter)(True, navigation_source=source)
                    opens = [kw for name, _a, kw in self.log if name == entry]
                    self.assertEqual(
                        [kw["navigation_source"] for kw in opens], [source]
                    )

    def test_opening_a_detached_window_without_a_source_is_refused(self):
        for setter, annotation_open in (
            ("set_annotation_window_visible", False),
            ("set_view_window_visible", True),
        ):
            with self.subTest(setter=setter):
                window = self._window(annotation_open=annotation_open)
                with self.assertRaises(ValueError):
                    getattr(window, setter)(True)
                self.assertEqual(self.log, [])
                getattr(window, setter)(False)

    def test_saved_detached_state_is_restored_only_when_no_explicit_state_is_given(
        self,
    ):
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                window = self._window()
                state = WorkspaceState()
                saved = state.detached_windows.annotation_view
                saved.geometry_b64 = _detached_support__encoded_geometry(b"saved")
                saved.is_maximized = True
                saved.is_fullscreen = True
                window._workspace_state_model = SimpleNamespace(state=state)
                if explicit:
                    window.set_annotation_window_visible(
                        True,
                        navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
                        initial_geometry=QtCore.QByteArray(b"explicit"),
                        initial_is_maximized=False,
                        initial_is_fullscreen=False,
                    )
                else:
                    window.set_annotation_window_visible(
                        True,
                        navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
                    )
                _name, _args, kwargs = self.log[0]
                self.assertEqual(
                    bytes(kwargs["initial_geometry"]),
                    b"explicit" if explicit else b"saved",
                )
                self.assertIs(kwargs["initial_is_maximized"], not explicit)
                self.assertIs(kwargs["initial_is_fullscreen"], not explicit)

    def test_an_explicit_geometry_without_flags_opens_a_normal_window(self):
        state = WorkspaceState()
        for saved in (
            state.detached_windows.annotation_view,
            state.detached_windows.view_window,
        ):
            saved.is_maximized = True
            saved.is_fullscreen = True
        for name in ("annotation", "view"):
            with self.subTest(name=name):
                window = self._window(annotation_open=name == "view")
                window._workspace_state_model = SimpleNamespace(state=state)
                getattr(window, f"set_{name}_window_visible")(
                    True,
                    initial_geometry=QtCore.QByteArray(b"explicit"),
                    navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
                )
                ((opened, _args, options),) = [
                    entry for entry in self.log if entry[0].endswith(".open")
                ]
                self.assertEqual(opened, f"{name}.open")
                self.assertIs(options["initial_is_maximized"], False)
                self.assertIs(options["initial_is_fullscreen"], False)

    def test_a_saved_state_without_geometry_keeps_the_given_maximized_flag(self):
        window = self._window()
        for saved in (False, True):
            for given in (False, True):
                with self.subTest(saved=saved, given=given):
                    self.assertEqual(
                        window._resolve_detached_initial_state(
                            SimpleNamespace(geometry_b64=None, is_maximized=saved),
                            None,
                            given,
                        ),
                        (None, given),
                    )

    def test_closing_the_annotation_window_closes_a_dependent_view_first(self):
        window = self._window(annotation_open=True, view_lifecycle=True)
        window._annotation_window_action.setChecked(True)
        self.log.clear()
        calls = []
        window.set_view_window_visible = lambda visible: calls.append(
            ("view.visible", visible)
        )
        window._annotation_view_manager.close_view = lambda: calls.append(
            "annotation.close"
        )
        window.set_annotation_window_visible(False)
        self.assertEqual(calls, [("view.visible", False), "annotation.close"])
        self.assertFalse(window._annotation_window_action.isChecked())
        window = self._window(annotation_open=True, view_lifecycle=False)
        calls = []
        window.set_view_window_visible = lambda visible: calls.append("never")
        window._annotation_view_manager.close_view = lambda: calls.append(
            "annotation.close"
        )
        window.set_annotation_window_visible(False)
        self.assertEqual(calls, ["annotation.close"])

    def test_opening_the_view_window_follows_the_annotation_window_target(self):
        window = self._window(annotation_open=True)
        window.set_view_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertTrue(window._view_window_action.isChecked())
        self.assertEqual(
            self.log,
            [
                (
                    "view.open",
                    (BidRef("C:/jobs/other.mdb", "b9"), "p9", "nv9"),
                    {
                        "initial_geometry": None,
                        "initial_is_maximized": False,
                        "initial_is_fullscreen": False,
                        "navigation_source": DetachedViewNavigationSource.WINDOW_TOGGLE,
                    },
                )
            ],
        )
        self.view_open = True
        self.log.clear()
        window.set_view_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        self.assertEqual(self.log, [])
        window.set_view_window_visible(False)
        self.assertEqual(self.log, [("view.close",)])
        self.assertFalse(window._view_window_action.isChecked())

    def test_the_view_window_falls_back_to_the_selection_without_an_annotation_view(
        self,
    ):
        window = self._window(annotation_open=True)
        window._annotation_view_manager.get_active_view = lambda: None
        window.set_view_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        _name, args, _kwargs = self.log[0]
        self.assertEqual(args, (self.BID, "p1", None))
        window = self._window(annotation_open=True)
        window._annotation_view_manager.get_active_view = lambda: SimpleNamespace(
            bid_ref=None, target_page_uid="p9", target_named_view_uid=None
        )
        window.set_view_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        _name, args, _kwargs = self.log[0]
        self.assertEqual(args, (self.BID, "p9", None))

    def test_the_action_state_mirrors_the_open_windows_without_emitting_toggles(self):
        window = self._window(annotation_open=True, view_open=False)
        window._sync_annotation_window_action()
        window._sync_view_window_action()
        self.assertTrue(window._annotation_window_action.isChecked())
        self.assertTrue(window._view_window_action.isEnabled())
        self.assertFalse(window._view_window_action.isChecked())
        self.annotation_open = False
        self.view_open = True
        window._sync_annotation_window_action()
        window._sync_view_window_action()
        self.assertFalse(window._annotation_window_action.isChecked())
        self.assertFalse(window._view_window_action.isEnabled())
        self.assertTrue(window._view_window_action.isChecked())
        self.assertEqual(self.log, [])


class MainWindowA3TabChangeTests(unittest.TestCase):
    def _window(self, *, view=False, annotation=False, mesh=None, menu=True):
        window = MainWindow.__new__(MainWindow)
        log = []
        window.log = log
        window._apply_workspace_toolbar_visibility = lambda: log.append("toolbar")
        window._view_window_manager = SimpleNamespace(
            has_active_view_lifecycle=lambda: view
        )
        window._annotation_view_manager = SimpleNamespace(
            has_active_view_lifecycle=lambda: annotation
        )
        window.get_mesh_window = lambda: mesh
        window.set_view_window_visible = lambda visible: log.append(("view", visible))
        window.set_annotation_window_visible = lambda visible: log.append(
            ("annotation", visible)
        )
        window.set_mesh_window_visible = lambda visible: log.append(("mesh", visible))
        window._workspace_state_coordinator = SimpleNamespace(
            request_view_restore=lambda: log.append("view-restore"),
            request_annotation_restore=lambda: log.append("annotation-restore"),
            request_mesh_restore=lambda: log.append("mesh-restore"),
            on_main_tab_changed=lambda: log.append("tab-changed"),
        )
        window.menu_controller = (
            SimpleNamespace(update_menu_states=lambda: log.append("menus"))
            if menu
            else None
        )
        return window

    def test_leaving_the_takeoff_tab_closes_active_detached_windows_in_order(self):
        window = self._window(view=True, annotation=True, mesh=object())
        window._on_tab_changed(TAB_INDEX_PROJECTS)
        self.assertEqual(
            window.log,
            [
                "toolbar",
                "view-restore",
                ("view", False),
                "annotation-restore",
                ("annotation", False),
                "mesh-restore",
                ("mesh", False),
                "tab-changed",
                "menus",
            ],
        )

    def test_idle_windows_and_the_takeoff_tab_leave_detached_windows_alone(self):
        window = self._window()
        window._on_tab_changed(TAB_INDEX_SUMMARY)
        self.assertEqual(window.log, ["toolbar", "tab-changed", "menus"])
        window = self._window(view=True, annotation=True, mesh=object(), menu=False)
        window._on_tab_changed(TAB_INDEX_TAKEOFF)
        self.assertEqual(window.log, ["toolbar", "tab-changed"])

    def test_contextual_shell_sync_reapplies_the_current_tab(self):
        window = self._window()
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_SUMMARY)
        window.sync_contextual_shell_visibility()
        self.assertEqual(window.log, ["toolbar", "tab-changed", "menus"])


class MainWindowA3PassThroughAndStateTests(unittest.TestCase):
    """Delegating accessors, popup-size persistence and the database context."""

    def test_dropdown_popup_sizes_merge_every_open_surface_and_restore_to_each(self):
        window = MainWindow.__new__(MainWindow)
        restored = {}
        window.takeoff_sidebar = SimpleNamespace(
            get_popup_size=lambda: [300, 200],
            set_popup_size=lambda size: restored.setdefault("main_page", size),
        )
        window._settings_bar = SimpleNamespace(
            get_dropdown_popup_sizes=lambda: {"page_settings": [1, 2]},
            set_dropdown_popup_sizes=lambda sizes: restored.setdefault(
                "bar", dict(sizes)
            ),
        )

        def detached(name, sizes):
            return SimpleNamespace(
                get_dropdown_popup_sizes=lambda: sizes,
                set_dropdown_popup_sizes=lambda saved: restored.setdefault(
                    name, dict(saved)
                ),
            )

        windows = {
            "annotation": detached("annotation", {"annotation_named_views": [3, 4]})
        }
        window.get_annotation_window = lambda: windows["annotation"]
        window.get_view_window = lambda: None
        self.assertEqual(
            window.get_takeoff_dropdown_popup_sizes(),
            {
                "main_page": [300, 200],
                "page_settings": [1, 2],
                "annotation_named_views": [3, 4],
            },
        )
        saved = {"main_page": [5, 6], "other": [7, 8]}
        window.set_takeoff_dropdown_popup_sizes(saved)
        self.assertEqual(restored["main_page"], [5, 6])
        self.assertEqual(restored["bar"], saved)
        self.assertEqual(restored["annotation"], saved)
        restored.clear()
        window.set_takeoff_dropdown_popup_sizes({})
        self.assertEqual(restored["main_page"], [])

    def test_the_database_context_is_the_selected_nodes_loaded_database(self):
        window = MainWindow.__new__(MainWindow)
        node = {"file_path": "C:/Jobs/A.mdb"}
        window.project_view = SimpleNamespace(get_selected_node_state=lambda: node)
        window._project_data_service = SimpleNamespace(
            get_hierarchy=lambda: _A3HierarchyData(
                loaded_files=[_A3HierarchyFileEntry(file_path="c:\\jobs\\a.mdb")]
            )
        )
        self.assertEqual(
            window.get_selected_database_context_file_path(), "C:/Jobs/A.mdb"
        )
        node["file_path"] = "C:/Jobs/Other.mdb"
        self.assertIsNone(window.get_selected_database_context_file_path())
        node["file_path"] = ""
        self.assertIsNone(window.get_selected_database_context_file_path())
        del node["file_path"]
        node["kind"] = "project"
        self.assertIsNone(window.get_selected_database_context_file_path())
        window.project_view = SimpleNamespace(get_selected_node_state=lambda: None)
        self.assertIsNone(window.get_selected_database_context_file_path())

    def test_view_state_setters_forward_without_notifying(self):
        window = MainWindow.__new__(MainWindow)
        log = []
        window.project_view = SimpleNamespace(
            set_group_by_job_status=lambda enabled, notify: log.append(
                ("job", enabled, notify)
            )
        )
        window._conditions_sidebar = SimpleNamespace(
            set_group_by_type=lambda enabled, notify: log.append(
                ("type", enabled, notify)
            )
        )
        window._condition_summary_tab = SimpleNamespace(
            set_grouping=lambda grouping, notify: log.append(
                ("summary", grouping, notify)
            )
        )
        window.set_project_group_by_job_status(True)
        window.set_conditions_group_by_type(False)
        window.set_summary_grouping("by-type")
        self.assertEqual(
            log,
            [
                ("job", True, False),
                ("type", False, False),
                ("summary", "by-type", False),
            ],
        )

    def test_detached_refreshes_reach_both_managers(self):
        window = MainWindow.__new__(MainWindow)
        log = []
        for name in ("_annotation_view_manager", "_view_window_manager"):
            setattr(
                window,
                name,
                SimpleNamespace(
                    refresh_active_view=lambda name=name: log.append((name, "view")),
                    refresh_page_area_selection=lambda page, name=name: log.append(
                        (name, page)
                    ),
                ),
            )
        window.refresh_detached_plan_views()
        window.refresh_detached_plan_area_selection("p7")
        self.assertEqual(
            log,
            [
                ("_annotation_view_manager", "view"),
                ("_view_window_manager", "view"),
                ("_annotation_view_manager", "p7"),
                ("_view_window_manager", "p7"),
            ],
        )

    def test_palette_changes_rebuild_icons_but_other_changes_do_not(self):
        _app()
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        with patch.object(main_window_module, "rebuild_all_icons") as rebuild:
            window.changeEvent(QtCore.QEvent(QtCore.QEvent.Type.PaletteChange))
            self.assertEqual(rebuild.call_count, 1)
            window.changeEvent(QtCore.QEvent(QtCore.QEvent.Type.EnabledChange))
            self.assertEqual(rebuild.call_count, 1)

    def test_workspace_state_save_requests_reach_the_coordinator(self):
        window = MainWindow.__new__(MainWindow)
        log = []
        window._workspace_state_coordinator = SimpleNamespace(
            request_save=lambda: log.append("save"),
            reset_to_defaults=lambda: log.append("reset"),
            on_takeoff_workspace_activated=lambda: log.append("activated"),
        )
        window._request_workspace_state_save()
        window.reset_workspace_state_to_defaults()
        window.notify_takeoff_workspace_activated()
        self.assertEqual(log, ["save", "reset", "activated"])


class MainWindowA3PageAndAreaContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_adding_a_page_from_the_takeoff_tab_needs_every_condition(self):
        def make(allow=True, cover=True, locked=False, bid=True):
            window = MainWindow.__new__(MainWindow)
            window._config_model = SimpleNamespace(
                allow_add_page_from_takeoff_tab=allow
            )
            window.ui_access_manager = SimpleNamespace(
                is_allowed=lambda feature: cover and feature == Feature.COVER_SHEET
            )
            window._project_data_service = SimpleNamespace(
                is_current_bid_locked=lambda: locked
            )
            window.ui_state_manager = SimpleNamespace(
                get_selected_bid_ref=lambda: BidRef("a.mdb", "b1") if bid else None
            )
            return window

        self.assertTrue(make().can_add_page_from_takeoff_tab())
        self.assertFalse(make(allow=False).can_add_page_from_takeoff_tab())
        self.assertFalse(make(cover=False).can_add_page_from_takeoff_tab())
        self.assertFalse(make(locked=True).can_add_page_from_takeoff_tab())
        self.assertFalse(make(bid=False).can_add_page_from_takeoff_tab())

    def test_the_active_takeoff_page_prefers_the_ui_state_over_the_plan_view(self):
        window = MainWindow.__new__(MainWindow)
        window._project_data_service = SimpleNamespace(
            get_page=lambda uid: object() if uid in {"p1", "p2"} else None
        )
        window.plan_view = SimpleNamespace(current_page_uid="p2")
        window.ui_state_manager = SimpleNamespace(active_page_uid="p1")
        self.assertEqual(window.get_active_takeoff_page_uid(), "p1")
        window.ui_state_manager.active_page_uid = None
        self.assertEqual(window.get_active_takeoff_page_uid(), "p2")
        window.plan_view = None
        self.assertIsNone(window.get_active_takeoff_page_uid())
        window.plan_view = SimpleNamespace(current_page_uid="gone")
        self.assertIsNone(window.get_active_takeoff_page_uid())

    def test_restoring_detached_windows_also_needs_a_bid_and_page(self):
        window = MainWindow.__new__(MainWindow)
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_TAKEOFF)
        window.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: None, active_page_uid="p1"
        )
        window._project_data_service = SimpleNamespace(get_page=lambda uid: object())
        window.plan_view = None
        window._annotation_view_manager = SimpleNamespace(is_view_open=lambda: True)
        self.assertFalse(window.can_restore_annotation_window())
        self.assertFalse(window.can_open_view_window())
        self.assertFalse(window.can_restore_view_window())

    def test_hiding_a_detached_window_works_even_when_it_cannot_be_restored(self):
        proxy = MainWindowA3DetachedWindowActionTests(
            "test_restore_and_open_rules_follow_bid_page_tab_and_open_windows"
        )
        window = MainWindowA3DetachedWindowActionTests._window(
            proxy, takeoff=False, annotation_open=True, view_open=True
        )
        window._annotation_window_action.setChecked(True)
        window._view_window_action.setChecked(True)
        proxy.log.clear()
        window.set_view_window_visible(False)
        window.set_annotation_window_visible(False)
        # the actions are unchecked silently: no toggled signal reaches handlers
        self.assertEqual(proxy.log, [("view.close",), ("annotation.close",)])
        self.assertFalse(window._annotation_window_action.isChecked())
        self.assertFalse(window._view_window_action.isChecked())
        self.assertFalse(window._annotation_window_action.signalsBlocked())
        self.assertFalse(window._view_window_action.signalsBlocked())

    def test_action_updates_never_leave_the_action_signals_blocked(self):
        proxy = MainWindowA3DetachedWindowActionTests(
            "test_restore_and_open_rules_follow_bid_page_tab_and_open_windows"
        )
        window = MainWindowA3DetachedWindowActionTests._window(
            proxy, annotation_open=True
        )
        actions = (window._annotation_window_action, window._view_window_action)
        window.set_annotation_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        proxy.annotation_open = True
        window.set_view_window_visible(
            True, navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE
        )
        window.set_view_window_visible(False)
        window.set_annotation_window_visible(False)
        window._sync_annotation_window_action()
        window._sync_view_window_action()
        for action in actions:
            self.assertFalse(action.signalsBlocked())
        proxy.log.clear()
        for action in actions:
            action.setChecked(not action.isChecked())
        self.assertEqual(
            len([entry for entry in proxy.log if entry[0] == "toggled"]), 2
        )

    def test_visibility_notifications_track_windows_and_resync_the_actions(self):
        window = MainWindow.__new__(MainWindow)
        log = []
        window._sync_annotation_window_action = lambda: log.append("sync-annotation")
        window._sync_view_window_action = lambda: log.append("sync-view")
        window.set_view_window_visible = lambda visible: log.append(("view", visible))
        window._workspace_state_coordinator = SimpleNamespace(
            track_annotation_window=lambda: log.append("track-annotation"),
            track_view_window=lambda: log.append("track-view"),
        )
        lifecycle = {"active": False}
        window._view_window_manager = SimpleNamespace(
            has_active_view_lifecycle=lambda: lifecycle["active"],
            is_view_open=lambda: lifecycle["active"],
        )
        window._on_annotation_window_visibility_changed(True)
        self.assertEqual(log, ["sync-annotation", "track-annotation", "sync-view"])
        log.clear()
        window._on_annotation_window_visibility_changed(False)
        self.assertEqual(log, ["sync-annotation", "sync-view"])
        lifecycle["active"] = True
        log.clear()
        window._on_annotation_window_visibility_changed(False)
        self.assertEqual(log, ["sync-annotation", ("view", False)])
        log.clear()
        window._on_annotation_window_visibility_changed(True)
        self.assertEqual(log, ["sync-annotation", "track-annotation", "sync-view"])
        log.clear()
        window._on_view_window_visibility_changed(True)
        self.assertEqual(log, ["track-view", "sync-view"])
        lifecycle["active"] = False
        log.clear()
        window._on_view_window_visibility_changed(False)
        self.assertEqual(log, ["sync-view"])

    def test_the_mesh_window_follows_the_takeoff_tab_and_saved_geometry(self):
        window = MainWindow.__new__(MainWindow)
        calls = []
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_PROJECTS)
        window._mesh_window_action = _A3QAction("mesh")
        window._mesh_window_action.setCheckable(True)
        toggles = []
        window._mesh_window_action.toggled.connect(toggles.append)
        state = WorkspaceState()
        saved = state.detached_windows.mesh_view
        saved.geometry_b64 = _detached_support__encoded_geometry(b"saved")
        saved.is_maximized = False
        window._workspace_state_model = SimpleNamespace(state=state)
        edge_calls = []
        crane_calls = []
        quality_calls = []
        mesh_window = SimpleNamespace(
            set_edges_visible=lambda visible: edge_calls.append(("detached", visible)),
            set_tower_crane_visible=lambda visible: crane_calls.append(
                ("detached", visible)
            ),
            set_plan_texture_quality=lambda quality: quality_calls.append(
                ("detached", quality)
            ),
        )
        window.opengl_viewer = SimpleNamespace(
            set_edges_visible=lambda visible: edge_calls.append(("embedded", visible)),
            set_tower_crane_visible=lambda visible: crane_calls.append(
                ("embedded", visible)
            ),
            set_plan_texture_quality=lambda quality: quality_calls.append(
                ("embedded", quality)
            ),
        )
        window._config_model = SimpleNamespace(
            show_edges=True, show_tower_crane=False, plan_texture_quality="low"
        )
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(
                set_mesh_window_visible=lambda visible, **kwargs: calls.append(
                    (visible, kwargs)
                ),
                get_mesh_window=lambda: mesh_window,
            )
        )
        window._mesh_window_action.setChecked(True)
        toggles.clear()
        window.set_mesh_window_visible(True)
        self.assertEqual(calls, [])
        self.assertEqual(edge_calls, [])
        self.assertFalse(window._mesh_window_action.isChecked())
        self.assertFalse(window._mesh_window_action.signalsBlocked())
        self.assertEqual(toggles, [])
        window._mesh_window_action.setChecked(True)
        window.set_mesh_window_visible(False)
        self.assertEqual(
            calls, [(False, {"initial_geometry": None, "initial_is_maximized": True})]
        )
        calls.clear()
        toggles.clear()
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_TAKEOFF)
        toggles.clear()
        window.set_mesh_window_visible(True)
        ((visible, kwargs),) = calls
        self.assertTrue(visible)
        self.assertEqual(edge_calls, [("embedded", True), ("detached", True)])
        self.assertEqual(crane_calls, [("embedded", False), ("detached", False)])
        self.assertEqual(quality_calls, [("embedded", "low"), ("detached", "low")])

        self.assertEqual(bytes(kwargs["initial_geometry"]), b"saved")
        self.assertIs(kwargs["initial_is_maximized"], False)
        self.assertTrue(window._mesh_window_action.isChecked())
        self.assertEqual(toggles, [])
        self.assertFalse(window._mesh_window_action.signalsBlocked())
        calls.clear()
        window.set_mesh_window_visible(
            True,
            initial_geometry=QtCore.QByteArray(b"explicit"),
            initial_is_maximized=True,
        )
        self.assertEqual(bytes(calls[0][1]["initial_geometry"]), b"explicit")
        self.assertIs(calls[0][1]["initial_is_maximized"], True)
        calls.clear()
        window.set_mesh_window_visible(False)
        self.assertEqual(calls[0][0], False)
        self.assertFalse(window._mesh_window_action.isChecked())

    def _area_window(self, *, takeoff=True, plan_page="p1", area_uid="area-1"):
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        window.tab_widget = SimpleNamespace(
            currentIndex=lambda: TAB_INDEX_TAKEOFF if takeoff else TAB_INDEX_PROJECTS
        )
        self.plan = QtWidgets.QWidget()
        self.plan.current_page_uid = plan_page
        self.bar = QtWidgets.QWidget()
        self.bar.get_selected_area_uid = lambda: area_uid
        for widget in (self.plan, self.bar):
            self.addCleanup(
                lambda w=widget: w.deleteLater() if _a3_is_valid(w) else None
            )
        window.plan_view = self.plan
        window._settings_bar = self.bar
        self.detached = []
        self.floating = []
        window._dock_hosts = {
            DOCK_TAB_TAKEOFF: SimpleNamespace(
                owns_window=lambda owner: owner in self.floating
            )
        }
        window._annotation_view_manager = SimpleNamespace(
            get_window=lambda: self.detached[0] if self.detached else None
        )
        window._view_window_manager = SimpleNamespace(get_window=lambda: None)
        return window

    def _resolve(self, window, *, focus=None, active=None):
        with (
            patch.object(QtWidgets.QApplication, "focusWidget", return_value=focus),
            patch.object(QtWidgets.QApplication, "activeWindow", return_value=active),
        ):
            return window.resolve_current_area_selection_context()

    def test_the_area_context_is_the_main_plan_when_the_main_window_has_focus(self):
        window = self._area_window()
        context = self._resolve(window, active=window)
        self.assertIs(context.parent, window)
        self.assertIs(context.plan_view, self.plan)
        self.assertEqual(context.area_uid, "area-1")
        self.assertIsNone(
            self._resolve(self._area_window(area_uid=""), active=None).plan_view
        )
        window = self._area_window(area_uid="")
        self.assertIsNone(self._resolve(window, active=window).area_uid)

    def test_the_area_context_has_no_plan_when_the_main_plan_is_not_current(self):
        for kwargs in ({"takeoff": False}, {"plan_page": ""}, {"plan_page": None}):
            with self.subTest(kwargs=kwargs):
                window = self._area_window(**kwargs)
                context = self._resolve(window, active=window)
                self.assertIs(context.parent, window)
                self.assertIsNone(context.plan_view)
        window = self._area_window()
        window.plan_view = None
        self.assertIsNone(self._resolve(window, active=window).plan_view)
        window = self._area_window()
        window._settings_bar = None
        self.assertIsNone(self._resolve(window, active=window).plan_view)
        window = self._area_window()
        _a3_delete(self.plan)
        self.assertIsNone(self._resolve(window, active=window).plan_view)
        window = self._area_window()
        _a3_delete(self.bar)
        self.assertIsNone(self._resolve(window, active=window).plan_view)

    def test_the_area_context_ignores_an_unrelated_focus_owner(self):
        window = self._area_window()
        other = QtWidgets.QWidget()
        self.addCleanup(other.deleteLater)
        context = self._resolve(window, focus=other, active=window)
        self.assertIs(context.parent, window)
        self.assertIsNone(context.plan_view)

    def test_a_floating_dock_window_counts_as_the_main_window(self):
        window = self._area_window()
        floating = QtWidgets.QWidget()
        self.addCleanup(floating.deleteLater)
        self.floating.append(floating)
        context = self._resolve(window, focus=floating, active=floating)
        self.assertIs(context.parent, window)
        self.assertIs(context.plan_view, self.plan)
        self.assertEqual(context.area_uid, "area-1")

    def test_a_detached_window_supplies_its_own_plan_and_area(self):
        window = self._area_window()
        detached = QtWidgets.QWidget()
        self.addCleanup(detached.deleteLater)
        target = {"value": (self.plan, "area-9")}
        detached.current_area_selection_target = lambda: target["value"]
        self.detached.append(detached)
        context = self._resolve(window, active=detached)
        self.assertIs(context.parent, detached)
        self.assertIs(context.plan_view, self.plan)
        self.assertEqual(context.area_uid, "area-9")
        target["value"] = None
        context = self._resolve(window, active=detached)
        self.assertIs(context.parent, window)
        self.assertIsNone(context.plan_view)

    def test_a_menu_focus_resolves_to_the_window_that_owns_the_menu_chain(self):
        window = self._area_window()
        outer = QtWidgets.QMenu(window)
        inner = QtWidgets.QMenu(outer)
        for menu in (outer, inner):
            self.addCleanup(menu.deleteLater)
        context = self._resolve(window, focus=inner, active=None)
        self.assertIs(context.parent, window)
        self.assertIs(context.plan_view, self.plan)
        orphan = QtWidgets.QMenu()
        self.addCleanup(orphan.deleteLater)
        context = self._resolve(window, focus=orphan, active=window)
        self.assertIs(context.parent, window)
        self.assertIs(context.plan_view, self.plan)
        other = self._area_window()
        context = self._resolve(window, focus=orphan, active=other)
        self.assertIs(context.parent, window)
        self.assertIsNone(context.plan_view)

    def test_a_widget_top_level_is_none_for_missing_destroyed_or_failing_widgets(self):
        top = QtWidgets.QWidget()
        child = QtWidgets.QWidget(top)
        self.addCleanup(top.deleteLater)
        self.assertIsNone(MainWindow._widget_top_level(None))
        self.assertIs(MainWindow._widget_top_level(child), top)
        destroyed = QtWidgets.QWidget()
        _a3_delete(destroyed)
        self.assertIsNone(MainWindow._widget_top_level(destroyed))

        class Failing:
            def window(self):
                raise _internal_c_object_already_deleted()

        self.assertIsNone(MainWindow._widget_top_level(Failing()))

        class Nothing:
            def window(self):
                return None

        self.assertIsNone(MainWindow._widget_top_level(Nothing()))
        gone = QtWidgets.QWidget()
        _a3_delete(gone)

        class Dangling:
            def window(self):
                return gone

        self.assertIsNone(MainWindow._widget_top_level(Dangling()))

    def test_detached_plan_windows_skips_missing_and_destroyed_windows(self):
        window = MainWindow.__new__(MainWindow)
        live = QtWidgets.QWidget()
        self.addCleanup(live.deleteLater)
        gone = QtWidgets.QWidget()
        _a3_delete(gone)
        window._annotation_view_manager = SimpleNamespace(get_window=lambda: gone)
        window._view_window_manager = SimpleNamespace(get_window=lambda: live)
        self.assertEqual(window._detached_plan_windows(), (live,))
        window._annotation_view_manager = SimpleNamespace(get_window=lambda: None)
        self.assertEqual(window._detached_plan_windows(), (live,))
        window._view_window_manager = SimpleNamespace(get_window=lambda: None)
        self.assertEqual(window._detached_plan_windows(), ())

    def test_a_menu_inside_another_menus_widget_resolves_to_the_active_window(self):
        window = self._area_window()
        outer = QtWidgets.QMenu(window)
        holder = QtWidgets.QWidget(outer)
        inner = QtWidgets.QMenu(holder)
        for widget in (outer, holder, inner):
            self.addCleanup(widget.deleteLater)
        self.assertIsInstance(MainWindow._widget_top_level(holder), QtWidgets.QMenu)
        context = self._resolve(window, focus=inner, active=window)
        self.assertIs(context.parent, window)
        self.assertIs(context.plan_view, self.plan)
        other = self._area_window()
        context = self._resolve(window, focus=inner, active=other)
        self.assertIs(context.parent, window)
        self.assertIsNone(context.plan_view)


class _A3PanelHost:
    """A dock host that only knows the visibility of its panels."""

    def __init__(self, changed):
        self.visible = {}
        self.changed = changed

    def is_item_visible(self, key):
        return self.visible[key]

    def set_item_visible(self, key, visible):
        self.visible[key] = visible
        self.changed(key, visible)


class MainWindowA3ShellLayoutTests(unittest.TestCase):
    """Toolbars, workspace tabs, sidebars and the status panel on real widgets."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _window(self, tab=TAB_INDEX_TAKEOFF):
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        self.holder = QtWidgets.QWidget()
        self.addCleanup(self.holder.deleteLater)
        self.tab = tab
        window.tab_widget = SimpleNamespace(currentIndex=lambda: self.tab)
        window._workspace_toolbar_visibility = {
            window.MAIN_TOOLBAR_KEY: True,
        }
        self.dock = DockHost(self.holder)
        for spec in DOCK_TOOLBARS:
            self.dock.add_toolbar(spec.key, spec.label, QtWidgets.QToolBar())
        self.dock.remember_default_layout()
        window._dock_hosts = {DOCK_TAB_TAKEOFF: self.dock}
        window._syncing_toolbar_visibility = False
        window._main_toolbar = QtWidgets.QToolBar(self.holder)
        self.saves = []
        window._workspace_state_coordinator = SimpleNamespace(
            request_save=lambda: self.saves.append("save")
        )
        return window

    def test_each_toolbar_is_shown_by_its_own_preference(self):
        window = self._window(TAB_INDEX_TAKEOFF)
        keys = [window.MAIN_TOOLBAR_KEY, *(spec.key for spec in DOCK_TOOLBARS)]
        self.assertEqual(
            window.get_workspace_toolbar_visibility_state(), dict.fromkeys(keys, True)
        )
        for key in keys:
            with self.subTest(key=key):
                window.set_workspace_toolbar_preference(key, False)
                self.assertEqual(
                    window.get_workspace_toolbar_visibility_state(),
                    {**dict.fromkeys(keys, True), key: False},
                )
                self.assertEqual(
                    window._main_toolbar.isHidden(), key == window.MAIN_TOOLBAR_KEY
                )
                self.assertFalse(window._syncing_toolbar_visibility)
                window.set_workspace_toolbar_preference(key, True)

    def test_reset_layout_returns_every_dock_toolbar(self):
        window = self._window()
        default = self.dock.save_layout()
        self.dock.set_item_visible(window.TAKEOFF_TOOLS_TOOLBAR_KEY, False)
        self.dock.float_items([window.VIEW_TOOLBAR_KEY], QtCore.QRect(10, 10, 60, 60))
        self.assertNotEqual(self.dock.save_layout(), default)
        window.reset_dock_layout()
        self.assertEqual(self.dock.save_layout(), default)

    def test_the_main_toolbar_is_applied_while_the_window_marks_itself_as_syncing(
        self,
    ):
        window = self._window()
        seen = []
        window._main_toolbar = SimpleNamespace(
            setVisible=lambda visible: seen.append(
                (visible, window._syncing_toolbar_visibility)
            )
        )
        window._apply_workspace_toolbar_visibility()
        self.assertEqual(seen, [(True, True)])
        self.assertFalse(window._syncing_toolbar_visibility)

    def test_toolbar_visibility_is_not_syncing_when_a_toolbar_update_fails(self):
        window = self._window()
        window._main_toolbar = None
        with self.assertRaises(AttributeError):
            window._apply_workspace_toolbar_visibility()
        self.assertFalse(window._syncing_toolbar_visibility)

    def hidden_dock_toolbars(self):
        return [
            spec.key
            for spec in DOCK_TOOLBARS
            if not self.dock.is_item_visible(spec.key)
        ]

    def test_user_toolbar_changes_are_remembered_unless_the_window_is_syncing(self):
        window = self._window()
        window._on_workspace_toolbar_visibility_changed(window.MAIN_TOOLBAR_KEY, False)
        self.assertIs(
            window._workspace_toolbar_visibility[window.MAIN_TOOLBAR_KEY], False
        )
        window._syncing_toolbar_visibility = True
        window._on_workspace_toolbar_visibility_changed(window.MAIN_TOOLBAR_KEY, True)
        self.assertIs(
            window._workspace_toolbar_visibility[window.MAIN_TOOLBAR_KEY], False
        )

    def test_a_toolbar_preference_is_applied_and_saved(self):
        window = self._window()
        window.set_workspace_toolbar_preference(window.TAKEOFF_TOOLS_TOOLBAR_KEY, False)
        self.assertEqual(
            self.hidden_dock_toolbars(), [window.TAKEOFF_TOOLS_TOOLBAR_KEY]
        )
        self.assertEqual(self.saves, ["save"])
        window.set_workspace_toolbar_preference(window.TAKEOFF_TOOLS_TOOLBAR_KEY, 1)
        self.assertEqual(self.hidden_dock_toolbars(), [])
        self.assertEqual(self.saves, ["save", "save"])

    def test_the_toolbar_state_snapshot_is_a_copy_and_restores_known_keys_only(self):
        window = self._window()
        snapshot = window.get_workspace_toolbar_visibility_state()
        snapshot[window.MAIN_TOOLBAR_KEY] = False
        self.assertIs(
            window._workspace_toolbar_visibility[window.MAIN_TOOLBAR_KEY], True
        )
        window.set_workspace_toolbar_visibility_state(
            {window.VIEW_TOOLBAR_KEY: 0, "unknown": True}
        )
        self.assertIs(
            window.get_workspace_toolbar_visibility_state()[window.VIEW_TOOLBAR_KEY],
            False,
        )
        self.assertNotIn("unknown", window.get_workspace_toolbar_visibility_state())
        self.assertEqual(self.hidden_dock_toolbars(), [window.VIEW_TOOLBAR_KEY])
        self.assertEqual(self.saves, [])

    def test_a_restored_state_shows_and_hides_the_main_toolbar_without_saving(self):
        window = self._window()
        for visible in (False, True):
            with self.subTest(visible=visible):
                window.set_workspace_toolbar_visibility_state({"main_toolbar": visible})
                self.assertIs(window._main_toolbar.isHidden(), not visible)
        self.assertEqual(self.saves, [])

    def test_the_toolbar_menu_opens_at_the_pointer_and_is_deleted_when_closed(self):
        window = self._window()
        menu = QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        window.createPopupMenu = lambda: menu
        with patch.object(QtWidgets.QMenu, "popup") as popup:
            window._show_toolbars_menu(QtCore.QPoint(3, 4))
        popup.assert_called_once_with(QtCore.QPoint(3, 4))
        self.assertTrue(menu.testAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose))

    def test_changing_the_returned_dock_hosts_does_not_change_the_window(self):
        window = self._window()
        window.get_dock_hosts().clear()
        self.assertEqual(window.get_dock_hosts(), {DOCK_TAB_TAKEOFF: self.dock})

    def test_one_app_option_is_updated_alone(self):
        window = self._window()
        window._config_service = Mock()
        window.update_app_option("show_edges", False)
        self.assertEqual(
            window._config_service.mock_calls,
            [call.update_app_options({"show_edges": False}, keep_unsaved=True)],
        )

    def test_the_toolbar_popup_menu_lists_every_toolbar_and_toggles_the_preference(
        self,
    ):
        window = self._window(TAB_INDEX_PROJECTS)
        self.dock.set_item_visible(window.OVERLAY_TOOLBAR_KEY, False)
        toggle = _A3QAction("a sidebar")
        window._panel_toggle_actions = {"panel": toggle}
        menu = window.createPopupMenu()
        self.addCleanup(menu.deleteLater)
        self.assertEqual(menu.title(), SHOW_TOOLBARS_MENU_TITLE)
        *actions, separator, sidebar = menu.actions()
        self.assertTrue(separator.isSeparator())
        self.assertIs(sidebar, toggle)
        self.assertEqual(
            [a.text() for a in actions],
            [
                MAIN_TOOLBAR_LABEL,
                VIEW_TOOLBAR_LABEL,
                TAKEOFF_TOOLS_TOOLBAR_LABEL,
                OVERLAY_TOOLBAR_LABEL,
                *(spec.label for spec in TAKEOFF_STRIP_TOOLBARS),
            ],
        )
        self.assertTrue(all(a.isCheckable() for a in actions))
        self.assertEqual(
            [a.isChecked() for a in actions], [True, True, True, False] + [True] * 5
        )
        self.assertEqual([a.isEnabled() for a in actions], [True] + [False] * 8)
        actions[0].setChecked(False)
        self.assertIs(
            window._workspace_toolbar_visibility[window.MAIN_TOOLBAR_KEY], False
        )
        self.assertTrue(window._main_toolbar.isHidden())
        self.assertEqual(self.saves, ["save"])
        self.tab = TAB_INDEX_TAKEOFF
        enabled = [a.isEnabled() for a in window.createPopupMenu().actions()[:9]]
        self.assertEqual(enabled, [True] * 9)

    def test_takeoff_view_tabs_can_never_both_be_hidden(self):
        window = self._window()
        window._view_2d_action = _A3QAction("2d")
        window._view_3d_action = _A3QAction("3d")
        for action in (window._view_2d_action, window._view_3d_action):
            action.setVisible(True)
        window.set_takeoff_2d_tab_visible(False)
        self.assertFalse(window.is_takeoff_2d_tab_visible())
        self.assertTrue(window.is_takeoff_3d_tab_visible())
        window.set_takeoff_3d_tab_visible(False)
        self.assertTrue(window.is_takeoff_3d_tab_visible())
        self.assertFalse(window.is_takeoff_2d_tab_visible())
        window.set_takeoff_2d_tab_visible(True)
        window.set_takeoff_3d_tab_visible(False)
        self.assertTrue(window.is_takeoff_2d_tab_visible())
        self.assertFalse(window.is_takeoff_3d_tab_visible())
        window.set_takeoff_2d_tab_visible(False)
        self.assertTrue(window.is_takeoff_2d_tab_visible())
        self.assertEqual(len(self.saves), 5)

    def test_view_tab_changes_request_a_workspace_save(self):
        window = self._window()
        window._view_2d_action = _A3QAction("2d")
        window._view_3d_action = _A3QAction("3d")
        window._view_2d_action.setVisible(True)
        window._view_3d_action.setVisible(True)
        window._request_workspace_state_save = lambda: self.saves.append("tab-save")
        window.set_takeoff_2d_tab_visible(True)
        window.set_takeoff_3d_tab_visible(True)
        self.assertEqual(self.saves, ["tab-save", "tab-save"])

    def test_the_active_takeoff_view_is_two_d_only_for_index_one(self):
        window = self._window()
        stack = QtWidgets.QStackedWidget()
        self.addCleanup(stack.deleteLater)
        stack.addWidget(QtWidgets.QWidget())
        stack.addWidget(QtWidgets.QWidget())
        window._view_stack = stack
        stack.setCurrentIndex(1)
        self.assertEqual(window.get_active_takeoff_view(), WORKSPACE_ACTIVE_VIEW_2D)
        window.set_active_takeoff_view(WORKSPACE_ACTIVE_VIEW_3D)
        self.assertEqual(stack.currentIndex(), 0)
        self.assertEqual(window.get_active_takeoff_view(), WORKSPACE_ACTIVE_VIEW_3D)
        window.set_active_takeoff_view(WORKSPACE_ACTIVE_VIEW_2D.upper())
        self.assertEqual(stack.currentIndex(), 1)
        changes = []
        stack.currentChanged.connect(changes.append)
        window.set_active_takeoff_view(WORKSPACE_ACTIVE_VIEW_2D)
        self.assertEqual(changes, [])

    def test_navigating_to_a_hotlink_selects_the_page_then_focuses_in_two_d(self):
        window = self._window()
        log = []
        window.handlers = SimpleNamespace(
            ui_event=SimpleNamespace(
                navigate_to_takeoff_page=lambda page, view: log.append(
                    ("go", page, view)
                ),
                apply_pending_hotlink_view_focus=lambda: log.append("focus"),
            )
        )
        window.set_active_takeoff_view = lambda view: log.append(("view", view))
        window.navigate_to_hotlink_page("p2", "nv1")
        window.navigate_to_hotlink_page("p3")
        self.assertEqual(
            log,
            [
                ("go", "p2", "nv1"),
                ("view", WORKSPACE_ACTIVE_VIEW_2D),
                "focus",
                ("go", "p3", ""),
                ("view", WORKSPACE_ACTIVE_VIEW_2D),
                "focus",
            ],
        )

    def _sidebar_window(self):
        window = self._window()
        window.status_panel = QtWidgets.QWidget(self.holder)
        window._conditions_toggle_action = _A3QAction("conditions")
        window._layers_toggle_action = _A3QAction("layers")
        window._pan_toggle_action = _A3QAction("pan")
        window._status_bar_action = _A3QAction("status")
        for action in (
            window._conditions_toggle_action,
            window._layers_toggle_action,
            window._pan_toggle_action,
            window._status_bar_action,
        ):
            action.setCheckable(True)
        window._panel_toggle_actions = {
            "pan_panel": window._pan_toggle_action,
            "conditions_panel": window._conditions_toggle_action,
            "layers_panel": window._layers_toggle_action,
        }
        window._dock_hosts = {
            DOCK_TAB_TAKEOFF: _A3PanelHost(window._on_dock_item_visibility_changed)
        }
        return window

    def test_the_status_panel_follows_its_action_without_feeding_back(self):
        window = self._sidebar_window()
        toggles = []
        window._status_bar_action.toggled.connect(toggles.append)
        window.status_panel.setHidden(False)
        window._status_bar_action.setChecked(True)
        toggles.clear()
        window.set_status_bar_visible(False)
        self.assertTrue(window.status_panel.isHidden())
        self.assertIs(window.is_status_bar_visible(), False)
        self.assertFalse(window._status_bar_action.isChecked())
        self.assertFalse(window._status_bar_action.signalsBlocked())
        window.set_status_bar_visible(True)
        self.assertIs(window.is_status_bar_visible(), True)
        self.assertTrue(window._status_bar_action.isChecked())
        self.assertEqual(toggles, [])


class MainWindowA3AnnotationStyleTests(unittest.TestCase):
    """Active annotation styles: controls refresh and the persisted defaults."""

    def _window(self):
        window = MainWindow.__new__(MainWindow)
        self.config = _A3Config()
        self.updates = []
        self.saves = []

        def update_app_options(update, *, keep_unsaved=False):
            return self.updates.append(update)

        window._config_service = SimpleNamespace(
            get_config_snapshot=lambda: self.config,
            update_app_options=update_app_options,
        )
        window._workspace_state_coordinator = SimpleNamespace(
            request_save=lambda: self.saves.append("save")
        )
        return window

    def test_a_font_definition_names_bold_italic_and_regular_faces(self):
        for bold, italic, name, weight in (
            (False, False, "Regular", 400),
            (True, False, "Bold", 700),
            (False, True, "Italic", 400),
            (True, True, "Bold Italic", 700),
        ):
            with self.subTest(bold=bold, italic=italic):
                style = _A3AnnotationStyle(
                    font_name="Arial",
                    font_size=14,
                    font_bold=bold,
                    font_italic=italic,
                    font_underline=bold != italic,
                )
                self.assertEqual(
                    MainWindow._font_definition_for_style(style),
                    _A3FontDefinition(
                        family="Arial",
                        style_name=name,
                        point_size=14,
                        weight=weight,
                        italic=italic,
                        underline=bold != italic,
                    ),
                )

    def test_config_updates_only_carry_what_the_changed_tool_persists(self):
        window = self._window()
        style = _A3AnnotationStyle(color="#112233", font_name="Arial", font_size=12)
        font = MainWindow._font_definition_for_style(style)

        def update(kind, **kwargs):
            return window._config_update_for_annotation_style(kind, style, **kwargs)

        result = update(_A3_TEXT, color="#112233", font_changed=False)
        self.assertEqual(result.default_text_color, "#112233")
        self.assertEqual(result.default_text_font, self.config.default_text_font)
        result = update(_A3_TEXT, color=None, font_changed=True)
        self.assertEqual(result.default_text_font, font)
        self.assertEqual(result.default_text_color, self.config.default_text_color)
        result = update(_A3_DIMENSION, color="#112233", font_changed=True)
        self.assertEqual(result.default_dimension_annotation_color, "#112233")
        self.assertEqual(result.default_dimension_annotation_font, font)
        self.assertEqual(result.default_text_color, self.config.default_text_color)
        result = update(_A3_DIMENSION, color=None, font_changed=False)
        self.assertIsNone(result)
        result = update(_A3_HIGHLIGHT, color="#112233", font_changed=True)
        self.assertEqual(result.default_highlight_color, "#112233")
        self.assertEqual(
            result.default_hotlink_color, self.config.default_hotlink_color
        )
        result = update(_A3_HOTLINK, color="#112233", font_changed=False)
        self.assertEqual(result.default_hotlink_color, "#112233")
        self.assertEqual(
            result.default_highlight_color, self.config.default_highlight_color
        )
        self.assertIsNone(update(_A3_HIGHLIGHT, color=None, font_changed=True))
        self.assertIsNone(update(_A3_HOTLINK, color=None, font_changed=True))
        self.assertIsNone(update("rectangle", color="#112233", font_changed=True))

    def test_setting_a_style_refreshes_controls_and_persists_the_matching_default(self):
        window = self._window()
        refreshed = []
        window._refresh_annotation_style_controls = lambda kind=None: refreshed.append(
            kind
        )
        style = _A3AnnotationStyle(color="#445566")
        calls = []
        with patch.object(
            main_window_module,
            "set_active_annotation_style_for_tool",
            side_effect=lambda kind, **kwargs: calls.append((kind, kwargs)) or style,
        ):
            result = window.set_annotation_style_for_tool(
                _A3_HIGHLIGHT, color="#445566", line_width=3.0
            )
        self.assertIs(result, style)
        self.assertEqual(
            calls,
            [
                (
                    _A3_HIGHLIGHT,
                    {
                        "color": "#445566",
                        "line_width": 3.0,
                        "font_name": None,
                        "font_size": None,
                        "font_bold": None,
                        "font_italic": None,
                        "font_underline": None,
                        "text_align": None,
                    },
                )
            ],
        )
        self.assertEqual(refreshed, [_A3_HIGHLIGHT])
        (update,) = self.updates
        self.assertEqual(update.default_highlight_color, "#445566")
        self.assertEqual(self.saves, ["save"])

    def test_every_font_attribute_counts_as_a_font_change_and_persist_can_be_off(self):
        for field in (
            "font_name",
            "font_size",
            "font_bold",
            "font_italic",
            "font_underline",
        ):
            with self.subTest(field=field):
                window = self._window()
                window._refresh_annotation_style_controls = lambda kind=None: None
                style = _A3AnnotationStyle(font_name="Arial", font_size=9)
                value = {
                    "font_name": "Arial",
                    "font_size": 9,
                    "font_bold": False,
                    "font_italic": False,
                    "font_underline": False,
                }[field]
                with patch.object(
                    main_window_module,
                    "set_active_annotation_style_for_tool",
                    return_value=style,
                ):
                    window.set_annotation_style_for_tool(_A3_TEXT, **{field: value})
                (update,) = self.updates
                self.assertEqual(
                    update.default_text_font,
                    MainWindow._font_definition_for_style(style),
                )
                self.assertEqual(
                    update.default_text_color, self.config.default_text_color
                )
        window = self._window()
        window._refresh_annotation_style_controls = lambda kind=None: None
        with patch.object(
            main_window_module,
            "set_active_annotation_style_for_tool",
            return_value=_A3AnnotationStyle(),
        ):
            window.set_annotation_style_for_tool(
                _A3_TEXT, color="#000000", persist=False
            )
            self.assertEqual((self.updates, self.saves), ([], []))
            window.set_annotation_style_for_tool("rectangle", line_width=2.0)
        self.assertEqual((self.updates, self.saves), ([], ["save"]))

    def test_a_color_only_change_does_not_persist_the_font(self):
        window = self._window()
        window._refresh_annotation_style_controls = lambda kind=None: None
        style = _A3AnnotationStyle(
            color="#778899", font_name="Courier New", font_size=31
        )
        self.assertNotEqual(
            MainWindow._font_definition_for_style(style), self.config.default_text_font
        )
        with patch.object(
            main_window_module,
            "set_active_annotation_style_for_tool",
            return_value=style,
        ):
            window.set_annotation_style_for_tool(_A3_TEXT, color="#778899")
        (update,) = self.updates
        self.assertEqual(update.default_text_color, "#778899")
        self.assertEqual(update.default_text_font, self.config.default_text_font)

    def test_replacing_all_styles_refreshes_controls_and_saves_only_on_request(self):
        window = self._window()
        window._config_model = SimpleNamespace(snapshot=lambda: "config-snapshot")
        refreshed = []
        window._refresh_annotation_style_controls = lambda kind=None: refreshed.append(
            kind
        )
        applied = []
        styles = {_A3_TEXT: _A3AnnotationStyle()}
        with patch.object(
            main_window_module,
            "set_active_annotation_styles_by_tool",
            side_effect=lambda given, config: applied.append((given, config)),
        ):
            window.set_annotation_styles_by_tool(styles)
            self.assertEqual(self.saves, [])
            window.set_annotation_styles_by_tool(styles, persist=True)
        self.assertEqual(applied, [(styles, "config-snapshot")] * 2)
        self.assertEqual(refreshed, [None, None])
        self.assertEqual(self.saves, ["save"])

    def test_style_controls_refresh_the_toolbar_icons_and_every_open_detached_window(
        self,
    ):
        window = self._window()
        window._plan_tool_actions = {"actions": True}
        refreshed = []
        annotation = SimpleNamespace(
            refresh_annotation_style=lambda kind: refreshed.append(("annotation", kind))
        )
        window.get_annotation_window = lambda: annotation
        window.get_view_window = lambda: None
        with patch.object(
            main_window_module, "apply_annotation_tool_icon_color"
        ) as colors:
            window._refresh_annotation_style_controls(_A3_TEXT)
            window._refresh_annotation_style_controls()
        self.assertEqual(
            [call.args for call in colors.call_args_list],
            [({"actions": True}, _A3_TEXT), ({"actions": True}, None)],
        )
        self.assertEqual(refreshed, [("annotation", _A3_TEXT), ("annotation", None)])

    def test_style_getters_read_the_active_styles(self):
        window = MainWindow.__new__(MainWindow)
        with (
            patch.object(
                main_window_module,
                "get_active_annotation_style_for_tool",
                return_value="one",
            ) as one,
            patch.object(
                main_window_module,
                "get_active_annotation_styles_by_tool",
                return_value="all",
            ),
        ):
            self.assertEqual(window.get_annotation_style_for_tool(_A3_TEXT), "one")
            self.assertEqual(window.get_annotation_styles_by_tool(), "all")
        one.assert_called_once_with(_A3_TEXT)


class MainWindowA3ShellAccessorTests(unittest.TestCase):
    """Splash, readiness and the small accessors other coordinators call."""

    def test_the_splash_screen_is_finished_once_when_the_window_is_shown(self):
        _app()
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        finished = []

        def finish(w):
            return finished.append(w)

        window.splash_screen = SimpleNamespace(finish=finish)
        scheduled = []
        with patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda delay, callback: scheduled.append((delay, callback)),
        ):
            window.showEvent(QtGui.QShowEvent())
            window.showEvent(QtGui.QShowEvent())
        self.assertEqual(finished, [window])
        self.assertIsNone(window.splash_screen)
        self.assertEqual(scheduled, [(0, window._mark_main_window_ready)] * 2)

    def test_marking_the_window_ready_releases_waiting_imports(self):
        window = MainWindow.__new__(MainWindow)
        window._main_window_ready = False
        released = []
        window._schedule_pending_project_file_imports = lambda: released.append(
            window._main_window_ready
        )
        window._mark_main_window_ready()
        self.assertEqual(released, [True])

    def test_the_update_service_is_optional(self):
        window = MainWindow.__new__(MainWindow)

        def missing(name):
            raise KeyError(name)

        window.app_controller = SimpleNamespace(get_service=missing)
        self.assertIsNone(window._resolve_update_service())
        window.app_controller = SimpleNamespace(get_service=lambda name: (name, "svc"))
        self.assertEqual(
            window._resolve_update_service(), ("update_check_service", "svc")
        )

    def test_delegating_accessors_return_the_owned_widgets_and_services(self):
        window = MainWindow.__new__(MainWindow)
        names = {
            "get_view_stack": "_view_stack",
            "get_layers_toggle_action": "_layers_toggle_action",
            "get_conditions_toggle_action": "_conditions_toggle_action",
            "get_pan_toggle_action": "_pan_toggle_action",
            "get_mesh_window_action": "_mesh_window_action",
            "get_annotation_window_action": "_annotation_window_action",
            "get_view_window_action": "_view_window_action",
            "get_status_bar_action": "_status_bar_action",
            "get_conditions_sidebar": "_conditions_sidebar",
            "get_condition_summary_tab": "_condition_summary_tab",
        }
        for getter, attribute in names.items():
            marker = object()
            setattr(window, attribute, marker)
            self.assertIs(getattr(window, getter)(), marker, getter)
        window._takeoff_tools_toolbar = "plan"
        window._overlay_toolbar = "overlay"
        window._view_toolbar = "view"
        window._main_toolbar = "main"
        window._cover_sheet_button = "cover"
        self.assertEqual(
            window.get_workspace_toolbars(), ["main", "plan", "overlay", "view"]
        )
        self.assertEqual(window.get_toolbar_text_buttons(), ["cover"])
        window.project_view = SimpleNamespace(
            top_tree="tree",
            get_expanded_node_keys=lambda: ["k"],
            set_expanded_node_keys=lambda keys: setattr(window, "_keys", keys),
            is_group_by_job_status=lambda: True,
            get_selected_node_state=lambda: {"n": 1},
            set_selected_node_state=lambda node: setattr(window, "_node", node),
        )
        self.assertEqual(window.get_project_tree(), "tree")
        self.assertEqual(window.get_project_expanded_node_keys(), ["k"])
        window.set_project_expanded_node_keys(["a"])
        self.assertEqual(window._keys, ["a"])
        self.assertIs(window.is_project_group_by_job_status(), True)
        self.assertEqual(window.get_project_selected_node(), {"n": 1})
        window.set_project_selected_node({"n": 2})
        self.assertEqual(window._node, {"n": 2})
        window._conditions_sidebar = SimpleNamespace(
            is_group_by_type_enabled=lambda: True
        )
        self.assertIs(window.is_conditions_group_by_type_enabled(), True)
        window._condition_summary_tab = SimpleNamespace(grouping="g")
        self.assertEqual(window.get_summary_grouping(), "g")

    def test_tab_state_questions_and_delegates(self):
        window = MainWindow.__new__(MainWindow)
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_SUMMARY)
        self.assertIs(window.is_summary_tab_active(), True)
        self.assertIs(window.is_takeoff_tab_active(), False)
        window.tab_widget = SimpleNamespace(currentIndex=lambda: TAB_INDEX_PROJECTS)
        self.assertIs(window.is_summary_tab_active(), False)
        log = []
        window.license_coordinator = SimpleNamespace(
            show_dialog=lambda: log.append("dialog")
        )
        window.show_license_dialog()
        self.assertEqual(log, ["dialog"])

    def test_several_imports_into_an_orphan_target_say_so_once(self):
        window = _startup_import__startup_import_window()
        results = [
            import_args_use_case.ProjectFileImportResult(
                source_path=f"{name}.ost", success=True, message="ok"
            )
            for name in ("a", "b")
        ]
        text = window._format_project_file_import_details(
            import_args_use_case.ProjectFileImportBatchResult(
                results=results, import_as_orphaned_due_to_deleted_target=True
            )
        )
        self.assertEqual(
            text.splitlines()[0],
            MAIN_WINDOW_MESSAGE_SUCCESSFULLY_IMPORTED_PROJECT_FILES_INTO_THE.format(
                count=2
            ),
        )
        self.assertEqual(len(text.splitlines()), 2)
        self.assertIn("orphaned", text.splitlines()[1])
        plain = window._format_project_file_import_details(
            import_args_use_case.ProjectFileImportBatchResult(results=results)
        )
        self.assertEqual(
            plain,
            MAIN_WINDOW_MESSAGE_SUCCESSFULLY_IMPORTED_PROJECT_FILES_INTO_THE.format(
                count=2
            ),
        )
        single = window._format_project_file_import_details(
            import_args_use_case.ProjectFileImportBatchResult(
                results=results[:1], import_as_orphaned_due_to_deleted_target=True
            )
        )
        self.assertIn('"a.ost" as orphaned', single)


# ---------------------------------------------------------------------------
# Real-MainWindow composition wiring (A3 round 2): one real window is built from the
# configured application with spying wrappers installed on the MainWindow methods the
# constructor connects to Qt signals, then every connection is exercised.
# ---------------------------------------------------------------------------


class MainWindowA3RealWiringTests(unittest.TestCase):
    SPIED = (
        "_copy_selected",
        "_cut_selected",
        "_paste_clipboard",
        "_delete_selected",
        "_duplicate_selected",
        "_select_all",
        "_on_tab_changed",
        "set_layers_sidebar_visible",
        "set_conditions_sidebar_visible",
        "set_pan_sidebar_visible",
        "set_status_bar_visible",
        "_on_workspace_toolbar_visibility_changed",
        "_on_ai_changeset_finished",
    )

    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls.calls = []
        cls.timer_calls = []
        cls.stack = _A3ExitStack()
        cls.tmp = _a3_tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        root = _A3Path(cls.tmp.name)
        stack = cls.stack
        stack.enter_context(patch.object(_A3Path, "home", return_value=root))
        stack.enter_context(patch.object(_A3LoggerFactory, "configure"))
        stack.enter_context(
            patch.object(
                _A3LoggerFactory,
                "get_logger",
                return_value=_a3_logging.getLogger("test.main_window.wiring"),
            )
        )
        stack.enter_context(
            patch.object(
                QtCore.QTimer,
                "singleShot",
                side_effect=lambda delay, callback: cls.timer_calls.append(
                    (delay, callback)
                ),
            )
        )
        stack.enter_context(
            patch(
                "ost_visualizer.presentation.utils.annotation_defaults."
                "resolve_font_definition",
                side_effect=lambda definition: definition,
            )
        )
        stack.enter_context(
            patch.object(
                MainWindow,
                "_show_update_dialog",
                lambda self, info: cls.calls.append(("_show_update_dialog", (info,))),
            )
        )

        def spy(name):
            original = getattr(MainWindow, name)

            def wrapper(self, *args, **kwargs):
                cls.calls.append((name, args))
                return original(self, *args, **kwargs)

            return wrapper

        for name in cls.SPIED:
            stack.enter_context(patch.object(MainWindow, name, spy(name)))

        def handler_spy(name):
            original = getattr(_A3PlanViewActionHandler, name)

            def wrapper(self, *args, **kwargs):
                cls.calls.append(("handler." + name, args))
                return original(self, *args, **kwargs)

            return wrapper

        for name in (
            "on_elements_deleted",
            "on_assign_to_area",
            "on_reassign_condition",
            "on_set_negative",
            "on_set_curved",
        ):
            stack.enter_context(
                patch.object(_A3PlanViewActionHandler, name, handler_spy(name))
            )

        def class_spy(owner, name, tag):
            original = getattr(owner, name)

            def wrapper(self, *args, **kwargs):
                cls.calls.append((tag, args))
                return original(self, *args, **kwargs)

            return wrapper

        for owner, name, tag in (
            (_A3LicenseUICoordinator, "initialize", "license.initialize"),
            (
                _A3LicenseUICoordinator,
                "on_license_status_changed",
                "license.status_changed",
            ),
            (
                _A3WorkspaceStateCoordinator,
                "restore_initial_state",
                "workspace.restore_initial_state",
            ),
            (_A3McpContextBridge, "start", "mcp.start"),
            (_A3TakeoffCommandBridge, "start", "ai_bridge.start"),
            (_A3AppConfigPresentationManager, "apply", "config.apply"),
            (_A3WindowConfigurator, "configure", "configurator.configure"),
            (_A3CoverSheetHandler, "open_cover_sheet", "cover_sheet.open"),
            (_A3AiSidecarRebindPrompt, "offer", "ai_rebind.offer"),
        ):
            stack.enter_context(patch.object(owner, name, class_spy(owner, name, tag)))
        cls.container = compose_isolated_application(stack, root)
        cls.controller = cls.container.get("app_controller")
        cls.saved_rect_style = _A3AnnotationStyle(color="#123456", line_width=7.0)
        model = cls.controller.get_service("workspace_state_model")
        saved_state = model.state
        saved_state.takeoff_workspace.annotation_styles = {"rect": cls.saved_rect_style}
        saved_state.main_window.state_b64 = cls._saved_layout_with_hidden_toolbar()
        model.update_state(saved_state)
        cls.construction_errors = []
        with patch.object(
            sys, "excepthook", lambda *error: cls.construction_errors.append(error[1])
        ):
            cls.window = MainWindow(cls.controller)
        cls.construction_log = list(cls.calls)
        cls.calls.clear()

    @staticmethod
    def _saved_layout_with_hidden_toolbar():
        previous = QtWidgets.QMainWindow()
        toolbar = QtWidgets.QToolBar()
        toolbar.setObjectName("mainToolbar")
        previous.addToolBar(toolbar)
        toolbar.hide()
        layout = previous.saveState(
            _A3WorkspaceStateCoordinator.MAIN_WINDOW_STATE_VERSION
        )
        previous.deleteLater()
        return bytes(layout.toBase64()).decode("ascii")

    @classmethod
    def tearDownClass(cls):
        window = cls.window
        try:
            window._workspace_state_coordinator.cleanup()
            window.event_coordinator.cleanup()
            window.handlers.ui_event.cleanup()
            window.license_coordinator.cleanup()
            window.ui_access_manager.cleanup()
            window._mcp_context_bridge.cleanup()
            window._ai_takeoff_bridge.cleanup()
            window._ai_approval.cleanup()
            window._ai_rebind_prompt.cleanup()
            window._ai_undo_notice.cleanup()
            window._ai_pdf_source.release()
            window._deferred_persistence_manager.cleanup()
            window.hide()
            window.deleteLater()
        finally:
            cls.controller.cleanup()
            cls.app.sendPostedEvents(window, QtCore.QEvent.Type.DeferredDelete)
            cls.stack.close()
            cls.window = None
            cls.controller = None
            cls.container = None
            cls.calls = []
            cls.construction_log = []
            cls.timer_calls = []
            gc.collect()

    def setUp(self):
        self.calls.clear()

    def _toolbar(self):
        return self.window.handlers.ui_event._toolbar

    def test_edit_actions_run_the_matching_main_window_command(self):
        toolbar = self._toolbar()
        for action, name in (
            (toolbar._copy_action, "_copy_selected"),
            (toolbar._cut_action, "_cut_selected"),
            (toolbar._paste_action, "_paste_clipboard"),
            (toolbar._delete_action, "_delete_selected"),
            (toolbar._duplicate_action, "_duplicate_selected"),
            (toolbar._select_all_action, "_select_all"),
        ):
            with self.subTest(name=name):
                self.calls.clear()
                action.triggered.emit()
                self.assertEqual([call[0] for call in self.calls], [name])
        self.assertIs(self.window._select_all_action, toolbar._select_all_action)

    def test_undo_and_redo_actions_request_the_plan_view_history(self):
        toolbar = self._toolbar()
        seen = []
        self.window.plan_view.undo_requested.connect(lambda: seen.append("undo"))
        self.window.plan_view.redo_requested.connect(lambda: seen.append("redo"))
        toolbar._undo_action.triggered.emit()
        toolbar._redo_action.triggered.emit()
        self.assertEqual(seen, ["undo", "redo"])

    def test_sidebar_and_status_toggles_route_their_checked_state(self):
        window = self.window
        for action, name in (
            (window.get_layers_toggle_action(), "set_layers_sidebar_visible"),
            (window.get_conditions_toggle_action(), "set_conditions_sidebar_visible"),
            (window.get_pan_toggle_action(), "set_pan_sidebar_visible"),
            (window.get_status_bar_action(), "set_status_bar_visible"),
        ):
            with self.subTest(name=name):
                self.calls.clear()
                original = action.isChecked()
                action.setChecked(not original)
                self.assertEqual(self.calls[0], (name, (not original,)))
                action.setChecked(original)
                self.assertEqual(self.calls[-1], (name, (original,)))

    def test_a_layout_saved_with_a_hidden_toolbar_restores_without_errors(self):
        self.assertIn(
            ("_on_workspace_toolbar_visibility_changed", ("main_toolbar", False)),
            self.construction_log,
        )
        self.assertEqual(self.construction_errors, [])

    def test_the_main_toolbar_reports_its_own_visibility(self):
        window = self.window
        for toolbar, key in ((window._main_toolbar, window.MAIN_TOOLBAR_KEY),):
            with self.subTest(key=key):
                self.calls.clear()
                toolbar.visibilityChanged.emit(False)
                toolbar.visibilityChanged.emit(True)
                self.assertEqual(
                    self.calls,
                    [
                        ("_on_workspace_toolbar_visibility_changed", (key, False)),
                        ("_on_workspace_toolbar_visibility_changed", (key, True)),
                    ],
                )

    def test_tab_changes_reach_the_tab_handler(self):
        self.window.tab_widget.currentChanged.emit(TAB_INDEX_SUMMARY)
        self.assertEqual(self.calls, [("_on_tab_changed", (TAB_INDEX_SUMMARY,))])

    def test_detached_window_managers_notify_the_main_window(self):
        window = self.window
        with (
            patch.object(window, "_sync_annotation_window_action") as annotation_sync,
            patch.object(window, "_sync_view_window_action") as view_sync,
        ):
            window._annotation_view_manager._visibility_changed_callback(False)
            self.assertEqual(annotation_sync.call_count, 1)
            view_sync.reset_mock()
            window._view_window_manager._visibility_changed_callback(False)
            self.assertEqual(view_sync.call_count, 1)

    def test_project_tree_callbacks_are_the_main_window_and_handler_commands(self):
        window = self.window
        tree = window.project_view
        for attribute, expected in (
            ("on_restore_bid", window._restore_project_bids),
            ("on_copy_bids", window._copy_project_bids),
            ("on_paste_bids", window._paste_project_bids),
            ("on_can_paste_bids", window._can_paste_project_bids),
            ("on_duplicate_bid", window._duplicate_project_tree_bid),
            ("on_create_bid", window._create_project_tree_bid),
            ("on_create_project", window._create_project_tree_project),
            ("on_is_active_bid_context", window._project_tree_context_owns_active_bid),
            ("on_multi_selection", window._on_project_multi_selection),
            ("on_menu_command", window._trigger_project_tree_menu_command),
            ("on_menu_command_enabled", window._is_project_tree_menu_command_enabled),
            ("on_export_formats", window._project_tree_export_formats),
            ("on_get_job_statuses", window._get_project_tree_job_statuses),
            ("on_update_bid_job_status", window._update_project_tree_bid_job_status),
            ("on_project_view_options_changed", window._request_workspace_state_save),
            ("on_close_database", window.handlers.file_ops.unload_file_path),
            ("on_delete_bids", window.handlers.delete.delete_bids),
            ("on_empty_deleted_bids", window.handlers.delete.delete_bids),
            ("on_delete_projects", window.handlers.delete.delete_projects),
            ("on_import_project_file", window.handlers.import_.import_project_file),
            ("on_rename_project", window.handlers.delete.rename_project),
            ("on_renumber_conditions", window.handlers.ui_event.renumber_conditions),
            (
                "on_can_renumber_conditions",
                window.handlers.ui_event.can_renumber_conditions,
            ),
            ("on_can_duplicate_bid", window.ui_access_manager.can_duplicate_bid),
            ("on_can_close_database", window.ui_access_manager.can_close_database),
            ("on_can_delete_bids", window.ui_access_manager.can_delete_bids),
            ("on_can_delete_projects", window.ui_access_manager.can_delete_projects),
            ("on_can_create_bid", window.ui_access_manager.can_create_bid),
            ("on_can_create_project", window.ui_access_manager.can_create_project),
            (
                "on_can_update_bid_job_status",
                window.ui_access_manager.can_edit_bid_job_status,
            ),
        ):
            with self.subTest(attribute=attribute):
                self.assertEqual(getattr(tree, attribute), expected)
        self.assertEqual(tree.top_tree.on_move_bids, window._move_project_bids)
        self.assertEqual(tree.top_tree.on_can_move_bids, window._can_move_project_bids)
        for allowed in (True, False):
            with patch.object(
                window.ui_access_manager,
                "can_import_project_file",
                return_value=allowed,
            ) as can_import:
                self.assertIs(
                    tree.on_can_import_project_file("ost", "C:/x.mdb", "p1"), allowed
                )
            can_import.assert_called_once_with("C:/x.mdb", "p1")

    def test_ui_event_coordinator_receives_the_composed_widgets(self):
        window = self.window
        ui_event = window.handlers.ui_event
        self.assertIs(ui_event._tab_widget, window.tab_widget)
        self.assertIs(ui_event._bid_clipboard, window._bid_clipboard)
        self.assertIs(ui_event.plan_view, window.plan_view)
        self.assertIs(ui_event._view_stack, window.get_view_stack())
        self.assertIs(ui_event.takeoff_sidebar, window.takeoff_sidebar)
        self.assertIs(ui_event.opengl_viewer, window.opengl_viewer)
        self.assertIs(ui_event.conditions_sidebar, window._conditions_sidebar)
        self.assertIs(ui_event._plan_view_handler, window._plan_view_handler)

    def test_3d_viewer_requests_reach_the_plan_view_handler(self):
        viewer = self.window.opengl_viewer
        viewer.elements_deleted.emit(["u1"])
        viewer.assign_to_area_requested.emit(["u2"])
        viewer.reassign_condition_requested.emit(["u3"], "c9")
        viewer.set_negative_requested.emit(["u4"], True)
        viewer.set_curved_requested.emit(["u5"], False)
        self.assertEqual(
            self.calls,
            [
                ("handler.on_elements_deleted", (["u1"],)),
                ("handler.on_assign_to_area", (["u2"],)),
                ("handler.on_reassign_condition", (["u3"], "c9")),
                ("handler.on_set_negative", (["u4"], True)),
                ("handler.on_set_curved", (["u5"], False)),
            ],
        )

    def test_persistent_headers_cover_the_four_trees_with_their_semantic_columns(self):
        window = self.window
        controllers = window._header_controllers
        self.assertEqual(
            [
                (c._view_id, c._sorting, c._movable, c._default_sort_column)
                for c in controllers
            ],
            [
                ("project_tree", True, True, "number"),
                ("conditions_sidebar", True, False, "number"),
                ("layers_sidebar", False, True, None),
                ("condition_summary", True, True, "name"),
            ],
        )
        self.assertEqual(
            controllers[0]._column_keys,
            (
                "number",
                "name",
                "status",
                "bid_date",
                "job_number",
                "estimator",
                "pages",
                "conditions",
                "notes",
                "copy_from",
                "copy_timestamp",
            ),
        )
        self.assertEqual(
            controllers[1]._column_keys,
            ("number", "name", "quantity_1", "quantity_2", "quantity_3"),
        )
        self.assertEqual(controllers[2]._column_keys, ("visible", "layer"))
        self.assertEqual(controllers[2]._persisted_width_keys, frozenset({"layer"}))
        self.assertEqual(
            controllers[3]._column_keys, window._condition_summary_tab.column_keys
        )
        self.assertIs(controllers[0]._view, window.project_view.top_tree)
        self.assertIs(controllers[1]._view, window._conditions_sidebar.tree)
        self.assertIs(controllers[2]._view, window._bid_layers_sidebar.table)
        self.assertIs(controllers[3]._view, window._condition_summary_tab.tree)
        for controller in controllers:
            self.assertIs(
                controller._workspace_state_model, window._workspace_state_model
            )

    def test_the_layers_header_keeps_a_fixed_visibility_column_and_a_free_name_column(
        self,
    ):
        header = self.window._bid_layers_sidebar.table.header()
        self.assertFalse(header.stretchLastSection())
        self.assertEqual(
            header.sectionResizeMode(0), QtWidgets.QHeaderView.ResizeMode.Fixed
        )
        self.assertEqual(
            header.sectionResizeMode(1), QtWidgets.QHeaderView.ResizeMode.Interactive
        )

    def test_summary_column_updates_pause_and_resume_the_summary_header(self):
        window = self.window
        summary_controller = window._header_controllers[-1]
        window._condition_summary_tab.columns_about_to_change.emit(
            tuple(window._condition_summary_tab.column_keys)
        )
        self.assertTrue(summary_controller._columns_updating)
        window._condition_summary_tab.columns_changed.emit()
        self.assertFalse(summary_controller._columns_updating)
        for other in window._header_controllers[:-1]:
            self.assertFalse(other._columns_updating)

    # ---- constructor state and one-shot wiring ---------------------------------
    def test_a_new_window_starts_with_no_pending_startup_work(self):
        window = self.window
        self.assertIs(window._needs_create_database_prompt, False)
        self.assertIs(window._startup_load_complete, False)
        self.assertIs(window._main_window_ready, False)
        self.assertIs(window._project_file_import_scheduled, False)
        self.assertIs(window._project_file_import_running, False)
        self.assertEqual(window._pending_project_file_args, [])
        self.assertEqual(window._shutdown_deferred_callbacks, {})
        self.assertIs(window._collaboration_shutdown_pending, False)
        self.assertIs(window._collaboration_shutdown_complete, False)
        self.assertIsNone(window.splash_screen)
        self.assertIs(window._syncing_toolbar_visibility, False)
        self.assertEqual(
            window.get_workspace_toolbar_visibility_state(),
            {
                window.MAIN_TOOLBAR_KEY: True,
                **{spec.key: True for spec in DOCK_TOOLBARS},
            },
        )

    def test_ai_takeoffs_are_filed_in_a_dated_session_folder(self):

        self.assertRegex(
            self.window._ai_applier._session_folder_name,
            re.compile(r"^AI \d{4}-\d{2}-\d{2} \d{2}:\d{2}$"),
        )

    def test_startup_schedules_the_config_load_and_the_first_show(self):
        window = self.window
        startup = (window._load_files_from_config, window._show_main_window)
        self.assertEqual(
            [entry for entry in self.timer_calls if entry[1] in startup],
            [(0, callback) for callback in startup],
        )

    def test_the_window_registers_itself_and_keeps_its_collaborators(self):
        window = self.window
        controller = self.controller
        self.assertIs(controller.container.get("main_window"), window)
        self.assertIsNotNone(controller.container.get("hotlink_event_adapter"))
        self.assertIs(
            window._import_project_files_from_args,
            controller.get_service("import_project_files_from_args_use_case"),
        )
        self.assertIs(window.takeoff_tab, window.tab_widget.widget(TAB_INDEX_TAKEOFF))
        self.assertIs(window.summary_tab, window.tab_widget.widget(TAB_INDEX_SUMMARY))
        self.assertIs(window._update_service, window._resolve_update_service())

    def test_detached_window_actions_start_in_sync_with_no_open_windows(self):
        window = self.window
        self.assertFalse(window.get_annotation_window_action().isChecked())
        self.assertFalse(window.get_view_window_action().isChecked())
        self.assertFalse(window.get_view_window_action().isEnabled())

    def test_select_all_has_its_shortcut_and_the_edit_actions_are_shared_with_handlers(
        self,
    ):
        window = self.window
        toolbar = self._toolbar()
        self.assertEqual(
            window._select_all_action.shortcut(), QtGui.QKeySequence("Ctrl+A")
        )
        self.assertIs(
            window.handlers.delete._duplicate_action, toolbar._duplicate_action
        )

    def test_the_overlay_toolbar_offer_align_and_reset_after_move(self):

        window = self.window
        toolbar = self._toolbar()
        align = toolbar._align_overlay_action
        reset = toolbar._reset_overlay_image_action
        actions = window._overlay_toolbar.actions()
        self.assertEqual(actions[-3:], [toolbar._move_overlay_action, align, reset])
        self.assertEqual(align.text(), texts.ACTION_ALIGN_OVERLAY_IMAGE_LABEL)
        self.assertEqual(align.toolTip(), texts.ACTION_ALIGN_OVERLAY_IMAGE_TOOLTIP)
        self.assertEqual(reset.text(), texts.ACTION_RESET_OVERLAY_IMAGE_LABEL)
        self.assertEqual(reset.toolTip(), texts.ACTION_RESET_OVERLAY_IMAGE_TOOLTIP)
        self.assertFalse(align.icon().isNull())
        self.assertFalse(reset.icon().isNull())
        calls = []
        with (
            patch.object(
                window.plan_view,
                "start_overlay_alignment",
                lambda: calls.append("align") or True,
            ),
            patch.object(
                window._plan_view_handler,
                "reset_current_page_overlay_image",
                lambda: calls.append("reset") or True,
            ),
        ):
            align.setEnabled(True)
            reset.setEnabled(True)
            align.trigger()
            reset.trigger()
        self.assertEqual(calls, ["align", "reset"])

    def test_the_overlay_toolbar_start_with_select_and_remove_overlay_image(self):
        window = self.window
        toolbar = self._toolbar()
        select = toolbar._add_overlay_image_action
        remove = toolbar._remove_overlay_image_action
        self.assertEqual(
            window._overlay_toolbar.actions()[-5:],
            [
                select,
                remove,
                toolbar._move_overlay_action,
                toolbar._align_overlay_action,
                toolbar._reset_overlay_image_action,
            ],
        )
        self.assertEqual(select.text(), texts.ACTION_SELECT_OVERLAY_IMAGE_LABEL)
        self.assertEqual(select.toolTip(), texts.ACTION_SELECT_OVERLAY_IMAGE_TOOLTIP)
        self.assertEqual(remove.text(), texts.MENU_BUILDER_ACTION_REMOVE_OVERLAY_IMAGE)
        self.assertEqual(remove.toolTip(), texts.ACTION_REMOVE_OVERLAY_IMAGE_TOOLTIP)
        self.assertFalse(select.icon().isNull())
        self.assertFalse(remove.icon().isNull())
        calls = []
        ui_event = window.handlers.ui_event
        with (
            patch.object(
                ui_event, "select_overlay_image", lambda: calls.append("select")
            ),
            patch.object(
                ui_event, "remove_overlay_image", lambda: calls.append("remove")
            ),
        ):
            select.setEnabled(True)
            remove.setEnabled(True)
            select.trigger()
            remove.trigger()
        self.assertEqual(calls, ["select", "remove"])

    def test_toolbar_state_receives_the_composed_buttons_and_actions(self):
        window = self.window
        toolbar = self._toolbar()
        ui_event = window.handlers.ui_event
        self.assertIs(toolbar._cover_sheet_button, window._cover_sheet_button)
        tools = window._plan_tool_actions
        self.assertIs(toolbar._select_action, tools["select_tool"])
        self.assertIs(toolbar._place_action, tools["place_tool"])
        self.assertEqual(
            toolbar._annotation_tool_actions,
            [tools[spec.action_key] for spec in PLAN_ANNOTATION_TOOL_SPECS],
        )
        for action, text in (
            (toolbar._backout_action, COMPONENT_BUILDER_ACTION_BACKOUT_MODE),
            (toolbar._move_overlay_action, ACTION_MOVE_OVERLAY_IMAGE_LABEL),
            (toolbar._align_overlay_action, ACTION_ALIGN_OVERLAY_IMAGE_LABEL),
            (toolbar._reset_overlay_image_action, ACTION_RESET_OVERLAY_IMAGE_LABEL),
        ):
            self.assertEqual(action.text(), text)
        self.assertIs(toolbar._settings_bar, window._settings_bar)
        self.assertIs(ui_event._settings_bar, window._settings_bar)
        self.assertIs(toolbar._bid_layers_sidebar, window._bid_layers_sidebar)
        self.assertIs(ui_event._sidebar.bid_layers_sidebar, window._bid_layers_sidebar)
        self.assertIs(ui_event._undo_service, window._undo_service)
        for manager in (window._annotation_view_manager, window._view_window_manager):
            self.assertIs(manager._main_undo_service, window._undo_service)
        self.assertIs(toolbar.undo_service, window._undo_service)
        self.assertIs(ui_event._status_panel, window.status_panel)

    def test_the_central_widget_stacks_the_workspace_above_the_status_panel(self):
        window = self.window
        layout = window.centralWidget().layout()
        self.assertEqual(layout.contentsMargins(), QtCore.QMargins(*NO_MARGINS))
        self.assertEqual(layout.spacing(), NO_SPACING)
        self.assertEqual(layout.count(), 2)
        workspace_layout = layout.itemAt(0).widget().layout()
        self.assertEqual(
            workspace_layout.contentsMargins(), QtCore.QMargins(*NO_MARGINS)
        )
        self.assertIs(layout.itemAt(1).widget(), window.status_panel)

    def test_select_all_and_status_bar_actions_carry_their_labels(self):
        window = self.window
        self.assertEqual(
            window._select_all_action.text(), MAIN_WINDOW_ACTION_SELECT_ALL
        )
        self.assertEqual(
            window.get_status_bar_action().text(), MAIN_WINDOW_ACTION_STATUS_BAR
        )

    def test_the_status_bar_action_mirrors_the_panel(self):
        window = self.window
        self.assertEqual(
            window.get_status_bar_action().isChecked(), window.is_status_bar_visible()
        )

    def test_menu_actions_trigger_their_menu_callbacks(self):
        window = self.window
        shared = window.menu_controller._shared_actions
        for key in (
            ACTION_NEW_PROJECT,
            ACTION_NEW_FOLDER,
            ACTION_NEW_DATABASE,
            ACTION_OPEN_FILES,
        ):
            with self.subTest(key=key):
                with patch.object(
                    window.menu_controller, "trigger_menu_callback"
                ) as callback:
                    shared[key].triggered.emit()
                callback.assert_called_once_with(key)

    def test_context_menus_use_the_menu_controller_commands(self):
        window = self.window
        controller = window.menu_controller
        for view in (window.plan_view, window.opengl_viewer):
            self.assertEqual(
                view._context_menu_command_trigger, controller.trigger_menu_action
            )
            self.assertEqual(
                view._context_menu_action_state, controller.get_menu_action_state
            )

    def test_update_dialog_requests_reach_the_update_dialog(self):
        self.window.update_dialog_requested.emit({"version": "9.9"})
        self.assertEqual(self.calls, [("_show_update_dialog", ({"version": "9.9"},))])

    def test_the_ai_bridge_is_started_and_decisions_are_audited(self):
        window = self.window
        token = (
            _A3Path(self.tmp.name) / ".ost_visualizer" / "ai_takeoff" / "session.token"
        )
        self.assertTrue(token.is_file())
        window._ai_approval.changeset_finished.emit("c-1", "rejected")
        self.assertEqual(
            self.calls, [("_on_ai_changeset_finished", ("c-1", "rejected"))]
        )

    def test_saved_annotation_styles_become_the_active_styles_at_startup(self):
        style = self.window.get_annotation_style_for_tool("rect")
        self.assertEqual(style.color, "#123456")
        self.assertEqual(style.line_width, 7.0)

    def test_construction_runs_each_startup_collaborator_once(self):
        log = [call[0] for call in self.construction_log]
        for tag in (
            "license.initialize",
            "workspace.restore_initial_state",
            "mcp.start",
            "ai_bridge.start",
            "config.apply",
            "configurator.configure",
        ):
            with self.subTest(tag=tag):
                self.assertEqual(log.count(tag), 1)

    def test_license_status_events_reach_the_license_coordinator(self):
        window = self.window
        window.event_bus.publish(AppEvents.LICENSE_STATUS_CHANGED, has_license=True)
        self.assertIn("license.status_changed", [call[0] for call in self.calls])

    def test_the_cover_sheet_button_opens_the_cover_sheet_and_rebind_offers_reach_the_prompt(
        self,
    ):
        window = self.window
        self._toolbar()._cover_sheet_button.clicked.emit()
        self.assertEqual([call[0] for call in self.calls], ["cover_sheet.open"])
        self.calls.clear()
        window._ai_takeoff_bridge.rebind_suggested.emit()
        self.assertEqual([call[0] for call in self.calls], ["ai_rebind.offer"])

    def test_the_composed_services_and_handlers_are_attached(self):
        window = self.window
        controller = self.controller
        self.assertIs(
            window._ai_audit_log, controller.get_service("ai_takeoff_audit_log")
        )
        self.assertIsInstance(window.handlers.export, ExportHandler)
        self.assertIs(
            window.handlers.delete._ui_event_coordinator, window.handlers.ui_event
        )
        self.assertIs(
            window.handlers.cover_sheet._ui_event_coordinator, window.handlers.ui_event
        )
        self.assertIs(window._pan_sidebar._plan_view, window.plan_view)
        self.assertIs(
            window.handlers.ui_event.condition_summary_tab,
            window._condition_summary_tab,
        )
        self.assertIs(
            window.handlers.ui_event._sidebar.condition_summary_tab,
            window._condition_summary_tab,
        )
        self.assertIs(
            window.project_view.top_tree._ui_access_manager, window.ui_access_manager
        )

    def test_transaction_monitor_messages_are_parented_to_the_window(self):
        window = self.window
        monitor = window._visualization_service._transaction_monitor
        self.assertIs(monitor._notifier._default_parent, window)

    def test_the_mesh_window_is_owned_by_the_ui_event_coordinator(self):
        window = self.window
        sentinel = object()
        with patch.object(
            window.handlers.ui_event, "get_mesh_window", return_value=sentinel
        ):
            self.assertIs(window.get_mesh_window(), sentinel)

    def test_each_menu_entry_shares_its_own_toolbar_action(self):
        window = self.window
        toolbar = self._toolbar()
        shared = window.menu_controller._shared_actions
        for key, action in (
            (ACTION_UNDO, toolbar._undo_action),
            (ACTION_REDO, toolbar._redo_action),
            (ACTION_CUT, toolbar._cut_action),
            (ACTION_COPY, toolbar._copy_action),
            (ACTION_PASTE, toolbar._paste_action),
            (ACTION_DUPLICATE, toolbar._duplicate_action),
            (ACTION_DELETE, toolbar._delete_action),
            (ACTION_SELECT_ALL, window._select_all_action),
            (ACTION_BACKOUT_MODE, toolbar._backout_action),
            (ACTION_PAN_SIDEBAR, window.get_pan_toggle_action()),
            (ACTION_CONDITIONS_SIDEBAR, window.get_conditions_toggle_action()),
            (ACTION_LAYERS_SIDEBAR, window.get_layers_toggle_action()),
            (ACTION_STATUS_BAR, window.get_status_bar_action()),
            (ACTION_ANNOTATION_WINDOW, window.get_annotation_window_action()),
            *((key, window._plan_tool_actions[key]) for key in PLAN_TOOL_ACTION_KEYS),
        ):
            with self.subTest(key=key):
                self.assertIs(shared[key], action)
        for key, text in (
            (ACTION_ZOOM_IN, "Zoom In"),
            (ACTION_ZOOM_OUT, "Zoom Out"),
            (ACTION_RESET_VIEW, "Reset View"),
            (ACTION_NEXT_PAGE, "Next Page"),
            (ACTION_PREVIOUS_PAGE, "Previous Page"),
        ):
            with self.subTest(key=key):
                self.assertEqual(shared[key].text(), text)

    def test_a_close_with_waiting_changes_asks_before_the_window_hides(self):
        window = self.window
        guard = window._close_guard
        event = FakeCloseEvent()
        self.assertIs(
            guard._collaboration,
            self.controller.get_service("sql_collaboration_coordinator"),
        )
        self.assertIs(guard._deferred_persistence, window._deferred_persistence_manager)
        with (
            patch.object(guard, "waiting_count", return_value=2),
            patch.object(guard, "ask") as ask,
            patch.object(window, "hide") as hide,
        ):
            MainWindow.closeEvent(window, event)
        ask.assert_called_once_with(window, 2, window._close_after_waiting_changes)
        hide.assert_not_called()
        self.assertTrue(event.ignored)
        self.assertIs(window._collaboration_shutdown_pending, False)

    def test_message_boxes_know_when_the_window_is_shutting_down(self):
        window = self.window
        with patch.object(window, "_collaboration_shutdown_pending", True):
            self.assertIs(application_shutting_down(), True)

    def test_undo_is_refused_without_permission_to_edit_plan_items(self):
        window = self.window
        with patch.object(
            window.ui_access_manager, "is_allowed", return_value=False
        ) as is_allowed:
            self.assertFalse(window._undo_service._is_write_allowed())
        is_allowed.assert_called_once_with(Feature.EDIT_PLAN_ITEMS)

    def test_file_operations_receive_every_database_service(self):
        window = self.window
        provider = window._infrastructure_provider
        file_ops = window.handlers.file_ops
        for attribute, service in (
            (
                "_database_maintenance",
                self.controller.get_service("database_maintenance_service"),
            ),
            ("_credential_store", provider.get_credential_store()),
            (
                "_database_descriptor_registry",
                provider.get_database_descriptor_registry(),
            ),
            (
                "_database_capability_service",
                self.controller.get_service("database_capability_service"),
            ),
            ("ui_state_manager", window.ui_state_manager),
        ):
            with self.subTest(attribute=attribute):
                self.assertIsNotNone(service)
                self.assertIs(getattr(file_ops, attribute), service)
        for attribute, service in (
            ("_database_catalog", provider.get_database_catalog()),
            ("_sql_database_creator", provider.get_sql_database_creator()),
        ):
            with self.subTest(attribute=attribute):
                self.assertIs(type(getattr(file_ops, attribute)), type(service))
        self.assertEqual(file_ops._unload_file_fn, self.controller.unload_file)
        self.assertEqual(
            window.menu_controller._create_new_database_fn,
            window._create_database_with_progress,
        )
        self.assertIs(
            window.handlers.cover_sheet._config_service,
            self.controller.get_service("config_service"),
        )

    def test_each_export_format_has_its_own_exporter(self):
        export = self.window.handlers.export
        for name in ("pdf_exporter", "ost_exporter", "osp_exporter"):
            with self.subTest(name=name):
                self.assertIs(getattr(export, name), self.controller.get_service(name))

    def test_ai_changes_are_checked_filed_and_audited_through_the_window(self):
        window = self.window
        applier = window._ai_applier
        for attribute, expected in (
            ("_access_check", window._ai_takeoff_write_denial),
            ("_layer_uid", window._ai_takeoff_layer_uid),
            ("_area_uid", window._ai_takeoff_area_uid),
            ("_audit", window._record_ai_event),
            ("_record_assumptions", window._ai_sidecars.record_assumptions),
            (
                "_apply_blocked",
                self.controller.get_service("ai_takeoff_apply_gate"),
            ),
            ("_undo_refused", window._ai_undo_notice.show),
        ):
            with self.subTest(attribute=attribute):
                self.assertEqual(getattr(applier, attribute), expected)
        self.assertEqual(
            window._ai_approval._is_sql,
            window._project_write_service.uses_sql_collaboration_mutations,
        )
        for prompt in (
            window._ai_approval,
            window._ai_rebind_prompt,
            window._ai_undo_notice,
        ):
            self.assertIs(prompt._parent_widget(), window)

    def test_the_ai_bridge_offers_every_command_behind_the_access_check(self):
        window = self.window
        bridge = window._ai_takeoff_bridge
        self.assertEqual(bridge.commands, AI_TAKEOFF_COMMANDS)
        self.assertEqual(bridge._access_allowed, window._ai_takeoff_access_allowed)
        self.assertEqual(bridge._audit, window._record_ai_tool)

    def test_the_window_owns_its_long_lived_helpers(self):
        window = self.window
        for helper in (
            window._deferred_persistence_manager,
            window._close_guard,
            window._mcp_context_bridge,
            window._ai_undo_notice,
            window._ai_approval,
            window._ai_rebind_prompt,
            window._ai_takeoff_bridge,
        ):
            with self.subTest(helper=type(helper).__name__):
                self.assertIs(helper.parent(), window)

    def test_a_panel_closed_in_the_dock_unchecks_its_own_toggle(self):
        window = self.window
        host = window._dock_hosts[DOCK_TAB_TAKEOFF]
        for panel, action, setter in (
            ("pan_panel", window.get_pan_toggle_action(), "set_pan_sidebar_visible"),
            (
                "conditions_panel",
                window.get_conditions_toggle_action(),
                "set_conditions_sidebar_visible",
            ),
            (
                "layers_panel",
                window.get_layers_toggle_action(),
                "set_layers_sidebar_visible",
            ),
        ):
            with self.subTest(panel=panel):
                shown = action.isChecked()
                self.addCleanup(action.setChecked, shown)
                self.calls.clear()
                host.item_visibility_changed.emit(panel, not shown)
                self.assertIs(action.isChecked(), not shown)
                self.assertEqual([entry[0] for entry in self.calls], [setter])

    def test_the_dock_menu_request_opens_the_toolbars_menu(self):
        window = self.window
        with patch.object(QtWidgets.QMenu, "popup") as popup:
            window._dock_hosts[DOCK_TAB_TAKEOFF].item_menu_requested.emit(
                QtCore.QPoint(5, 6)
            )
        popup.assert_called_once_with(QtCore.QPoint(5, 6))


class MainWindowA3BaseClassDelegationTests(unittest.TestCase):
    """showEvent/changeEvent keep delegating to QMainWindow before their own work."""

    def _window(self):
        _app()
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        window.splash_screen = None
        return window

    def test_show_event_delegates_to_the_base_class_first(self):
        window = self._window()
        order = []
        window._finish_splash_screen = lambda: order.append("splash")
        with (
            patch.object(
                QtWidgets.QMainWindow,
                "showEvent",
                lambda self, event: order.append("base"),
            ),
            patch.object(QtCore.QTimer, "singleShot"),
        ):
            window.showEvent(QtGui.QShowEvent())
        self.assertEqual(order, ["base", "splash"])

    def test_change_event_delegates_to_the_base_class_for_every_event_type(self):
        window = self._window()
        seen = []
        with (
            patch.object(
                QtWidgets.QMainWindow,
                "changeEvent",
                lambda self, event: seen.append(event.type()),
            ),
            patch.object(main_window_module, "rebuild_all_icons") as rebuild,
        ):
            window.changeEvent(QtCore.QEvent(QtCore.QEvent.Type.EnabledChange))
            window.changeEvent(QtCore.QEvent(QtCore.QEvent.Type.PaletteChange))
        self.assertEqual(
            seen,
            [QtCore.QEvent.Type.EnabledChange, QtCore.QEvent.Type.PaletteChange],
        )
        self.assertEqual(rebuild.call_count, 1)


class MainWindowA3StartupArgumentTests(unittest.TestCase):
    """A separately composed real window keeps its startup arguments and splash."""

    def _window(self, **kwargs):
        _app()
        stack = _A3ExitStack()
        tmp = _a3_tempfile.TemporaryDirectory()
        root = _A3Path(tmp.name)
        stack.enter_context(patch.object(_A3Path, "home", return_value=root))
        stack.enter_context(patch.object(_A3LoggerFactory, "configure"))
        stack.enter_context(
            patch.object(
                _A3LoggerFactory,
                "get_logger",
                return_value=_a3_logging.getLogger("test.main_window.startup_args"),
            )
        )
        stack.enter_context(patch.object(QtCore.QTimer, "singleShot"))
        stack.enter_context(
            patch(
                "ost_visualizer.presentation.utils.annotation_defaults."
                "resolve_font_definition",
                side_effect=lambda definition: definition,
            )
        )
        controller = compose_isolated_application(stack, root).get("app_controller")
        window = MainWindow(controller, **kwargs)

        def close():
            window._workspace_state_coordinator.cleanup()
            window.event_coordinator.cleanup()
            window.handlers.ui_event.cleanup()
            window.license_coordinator.cleanup()
            window.ui_access_manager.cleanup()
            window._mcp_context_bridge.cleanup()
            window._ai_takeoff_bridge.cleanup()
            window._ai_approval.cleanup()
            window._ai_rebind_prompt.cleanup()
            window._ai_undo_notice.cleanup()
            window._ai_pdf_source.release()
            window._deferred_persistence_manager.cleanup()
            window.hide()
            window.deleteLater()
            controller.cleanup()
            QtWidgets.QApplication.sendPostedEvents(
                window, QtCore.QEvent.Type.DeferredDelete
            )
            stack.close()
            tmp.cleanup()

        self.addCleanup(close)
        return window

    def test_startup_arguments_and_the_splash_screen_are_kept_by_a_new_window(self):
        splash = object()
        args = import_args_use_case.ProjectFileArgs(
            files=[], rejected=[_A3Rejected(value="bad.txt", reason="Unsupported.")]
        )
        self.assertTrue(args.has_file_args)
        window = self._window(splash_screen=splash, startup_project_file_args=args)
        self.assertIs(window.splash_screen, splash)
        self.assertEqual(window._pending_project_file_args, [args])

    def test_startup_arguments_without_files_or_rejections_are_not_queued(self):
        empty = import_args_use_case.ProjectFileArgs(files=[], rejected=[])
        self.assertFalse(empty.has_file_args)
        window = self._window(startup_project_file_args=empty)
        self.assertEqual(window._pending_project_file_args, [])
        self.assertIsNone(window.splash_screen)


# ---------------------------------------------------------------------------
# Second-pass (W3-IMPORTDLG): the project-file import progress flow.
# ---------------------------------------------------------------------------


class _ImportFlowHost(QtWidgets.QWidget):
    """A real QWidget parent carrying only what the import-progress flow reads."""

    _project_file_import_progress_label = staticmethod(
        MainWindow._project_file_import_progress_label
    )
    _project_file_import_progress_failure = staticmethod(
        MainWindow._project_file_import_progress_failure
    )

    def __init__(self, execute_imports, current_target=None):
        super().__init__()
        self.current_target = current_target
        self.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
        self.target = import_args_use_case.ProjectImportTarget(
            "real-target.mdb", "project-1", True
        )
        self.resolved_from = []
        self.flushed = []
        self._deferred_persistence_manager = SimpleNamespace(
            flush_for_file=lambda path: self.flushed.append(path) or True
        )
        self._import_project_files_from_args = SimpleNamespace(
            resolve_target=lambda current: (
                self.resolved_from.append(current) or self.target
            ),
            uses_async_import=lambda _target: False,
            execute_imports=execute_imports,
        )

    def _current_project_import_target(self):
        return self.current_target


class MainWindowImportProgressRealDialogTests(unittest.TestCase):
    """The import flow driven through the real ProgressDialog and a worker thread."""

    def setUp(self):
        _dialog_lifecycle_support__app()
        self._project_folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._project_folder.cleanup)
        self.host = None
        self.addCleanup(self._delete_host)

    def _delete_host(self):
        if self.host is not None and _a3_is_valid(self.host):
            _a3_delete(self.host)
        self.host = None

    def _args(self, *names):
        folder = Path(self._project_folder.name)
        paths = []
        for name in names:
            (folder / name).write_text("x")
            paths.append(folder / name)
        return _startup_import__project_file_args(*paths)

    def _run(self, execute_imports, args, current_target=None):
        instances = []

        class Recording(main_window_module.ProgressDialog):
            def __init__(self, *dialog_args, **dialog_kwargs):
                super().__init__(*dialog_args, **dialog_kwargs)
                self.started_thread = None
                instances.append(self)

            def _start(self):
                super()._start()
                self.started_thread = self._thread

        self._delete_host()
        self.host = _ImportFlowHost(execute_imports, current_target)
        guard_fired = []

        def force_close():
            # fail-safe: a broken completion path fails the test, not hangs it
            guard_fired.append(True)
            for dialog in instances:
                dialog.done(QtWidgets.QDialog.DialogCode.Rejected)

        guard = QtCore.QTimer(self.host)
        guard.setSingleShot(True)
        guard.timeout.connect(force_close)
        guard.start(10000)
        with patch.object(main_window_module, "ProgressDialog", Recording):
            result = MainWindow._import_project_files_with_progress(self.host, args)
        guard.stop()
        self.assertEqual(guard_fired, [])
        self.assertEqual(len(instances), 1)
        return result, instances[0]

    def _assert_released(self, dialog):
        thread = dialog.started_thread
        self.assertIsNone(QtWidgets.QApplication.activeModalWidget())
        self.assertFalse(dialog.isVisible())
        self.assertIsNotNone(thread)
        self.assertTrue(thread.isFinished())
        self.assertFalse(thread.isRunning())
        self.assertTrue(dialog._cleanup_complete)
        self.assertIsNone(dialog._thread)
        self.assertIsNone(dialog._task_fn)
        QtCore.QCoreApplication.sendPostedEvents(
            None, QtCore.QEvent.Type.DeferredDelete
        )
        self.assertFalse(_a3_is_valid(dialog))
        self.assertEqual(self.host.findChildren(QtWidgets.QDialog), [])

    def test_the_dialog_is_modal_and_visible_exactly_while_the_worker_runs(self):
        started = threading.Event()
        release = threading.Event()
        worker = {}
        observed = {}
        batch = import_args_use_case.ProjectFileImportBatchResult(
            target_db_path="real-target.mdb"
        )

        def execute_imports(args, target, refresh_after_import=True):
            worker["thread"] = threading.get_ident()
            worker["call"] = (args, target, refresh_after_import)
            started.set()
            worker["released"] = release.wait(10)
            return batch

        def observe():
            if not started.is_set() or observed:
                return
            poll.stop()
            dialog = QtWidgets.QApplication.activeModalWidget()
            observed["dialog"] = dialog
            observed["visible"] = dialog.isVisible()
            observed["modality"] = dialog.windowModality()
            observed["parent"] = dialog.parent()
            observed["label"] = dialog._label.text()
            observed["running"] = dialog._thread.isRunning()
            release.set()

        args = self._args("one.ost")
        poll = QtCore.QTimer()
        poll.setInterval(1)
        poll.timeout.connect(observe)
        poll.start()
        failsafe = QtCore.QTimer()
        failsafe.setSingleShot(True)
        failsafe.timeout.connect(release.set)
        failsafe.start(5000)
        try:
            result, dialog = self._run(execute_imports, args)
        finally:
            poll.stop()
            failsafe.stop()
            release.set()
        self.assertTrue(worker["released"])
        self.assertIs(observed["dialog"], dialog)
        self.assertIs(observed["visible"], True)
        self.assertIs(observed["modality"], QtCore.Qt.WindowModality.ApplicationModal)
        self.assertIs(observed["parent"], self.host)
        self.assertIs(observed["running"], True)
        self.assertEqual(
            observed["label"], PROGRESS_DIALOG_LABEL_IMPORTING.format(name="one.ost")
        )
        self.assertNotEqual(worker["thread"], threading.get_ident())
        self.assertIs(worker["call"][0], args)
        self.assertIs(worker["call"][1], self.host.target)
        self.assertIs(worker["call"][2], False)
        self.assertIs(result, batch)
        self.assertEqual(self.host.flushed, ["real-target.mdb"])
        self._assert_released(dialog)

    def test_a_worker_exception_becomes_a_failure_result_with_the_error_logged_once(
        self,
    ):
        def execute_imports(args, target, refresh_after_import=True):
            raise _import_boom()

        args = self._args("one.ost", "two.osp")
        with (
            self.assertNoLogs(
                "ost_visualizer.presentation.components.progress_dialog",
                level="DEBUG",
            ),
            self.assertLogs(
                "ost_visualizer.presentation.main_window", level="ERROR"
            ) as captured,
        ):
            result, dialog = self._run(execute_imports, args)
        self.assertEqual(len(captured.records), 1)
        self.assertIsNotNone(dialog.error)
        self.assertTrue(captured.output[0].endswith(f": {type(dialog.error).__name__}"))
        self.assertNotIn("import boom", captured.output[0])
        self.assertEqual(
            [(item.source_path, item.success, item.message) for item in result.results],
            [
                (item.path, False, "The file could not be imported.")
                for item in args.files
            ],
        )
        self.assertEqual(result.target_db_path, "real-target.mdb")
        self.assertEqual(result.selected_project_uid, "project-1")
        self.assertIs(result.import_as_orphaned_due_to_deleted_target, True)
        self.assertIsNone(dialog.result)
        self.assertIsInstance(dialog.error, RuntimeError)
        self._assert_released(dialog)

    def test_a_worker_result_that_is_not_a_batch_result_is_a_failure_without_an_error_log(
        self,
    ):
        for returned in (None, False, True, "done"):
            with self.subTest(returned=returned):
                args = self._args("one.ost")
                with self.assertNoLogs(
                    "ost_visualizer.presentation.main_window", level="ERROR"
                ):
                    result, dialog = self._run(
                        lambda a, t, refresh_after_import=True, value=returned: value,
                        args,
                    )
                self.assertEqual(
                    [(item.success, item.message) for item in result.results],
                    [(False, "The file could not be imported.")],
                )
                self.assertEqual(result.target_db_path, "real-target.mdb")
                self.assertIsNone(dialog.error)
                self._assert_released(dialog)

    def test_the_current_selection_target_is_what_resolve_target_receives(self):
        current = import_args_use_case.ProjectImportCurrentTarget(
            file_path="current.mdb", project_uid="p-current"
        )
        batch = import_args_use_case.ProjectFileImportBatchResult()
        result, _dialog = self._run(
            lambda a, t, refresh_after_import=True: batch,
            self._args("one.ost"),
            current_target=current,
        )
        self.assertEqual(len(self.host.resolved_from), 1)
        self.assertIs(self.host.resolved_from[0], current)
        self.assertIs(result, batch)


class MainWindowImportProgressFlowContractTests(unittest.TestCase):
    """Argument hand-off, release ordering and failure shape of the import flow."""

    def setUp(self):
        _startup_import_FakeStartupProgressDialog.instances = []
        _startup_import_FakeStartupProgressDialog.result_code = (
            QtWidgets.QDialog.DialogCode.Accepted
        )
        self.addCleanup(
            setattr,
            _startup_import_FakeStartupProgressDialog,
            "result_code",
            QtWidgets.QDialog.DialogCode.Accepted,
        )
        self._project_folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._project_folder.cleanup)
        self.events = []
        self.target = import_args_use_case.ProjectImportTarget(
            "target.mdb", "project-7", True
        )
        self.current = import_args_use_case.ProjectImportCurrentTarget("cur.mdb")

    def _window(self, *, uses_async=False, flush=True):
        window = _startup_import__startup_import_window()
        window._current_project_import_target = lambda: self.current
        window._deferred_persistence_manager = SimpleNamespace(
            flush_for_file=lambda path: self.events.append(("flush", path)) or flush
        )
        window._import_project_files_from_args = SimpleNamespace(
            resolve_target=lambda current: (
                self.events.append(("resolve", current)) or self.target
            ),
            uses_async_import=lambda target: uses_async,
            execute_imports=lambda args, target, refresh_after_import=True: (
                self.events.append(("execute", args, target, refresh_after_import))
                or import_args_use_case.ProjectFileImportBatchResult()
            ),
            build_no_target_result=lambda args: (
                self.events.append(("no-target", args)) or "no-target"
            ),
            build_flush_failure_result=lambda args, target: (
                self.events.append(("flush-failure", args, target)) or "flush-failure"
            ),
            queue_imports=lambda args, target, completed: self.events.append(
                ("queue", args, target, completed)
            ),
        )
        return window

    def _args(self, *names):
        folder = Path(self._project_folder.name)
        paths = []
        for name in names:
            (folder / name).write_text("x")
            paths.append(folder / name)
        return _startup_import__project_file_args(*paths)

    def test_the_dialog_is_run_then_cleaned_up_then_scheduled_for_deletion(self):
        events = self.events

        class Ordered(_startup_import_FakeStartupProgressDialog):
            def exec(self):
                events.append("exec")
                return super().exec()

            def cleanup(self):
                events.append("cleanup")
                super().cleanup()

            def deleteLater(self):
                events.append("deleteLater")
                super().deleteLater()

        window = self._window()
        with patch.object(main_window_module, "ProgressDialog", Ordered):
            MainWindow._import_project_files_with_progress(window, self._args("a.ost"))
        names = [event if isinstance(event, str) else event[0] for event in events]
        self.assertEqual(
            names,
            ["resolve", "flush", "execute", "exec", "cleanup", "deleteLater"],
        )
        self.assertIs(events[0][1], self.current)

    def test_early_exits_hand_the_original_arguments_to_their_result_builders(self):
        args = self._args("a.ost")
        window = self._window(flush=False)
        self.assertEqual(
            MainWindow._import_project_files_with_progress(window, args),
            "flush-failure",
        )
        self.assertEqual(
            self.events,
            [
                ("resolve", self.current),
                ("flush", "target.mdb"),
                ("flush-failure", args, self.target),
            ],
        )
        self.events.clear()
        window = self._window()
        window._import_project_files_from_args.resolve_target = lambda current: (
            self.events.append(("resolve", current)) or None
        )
        self.assertEqual(
            MainWindow._import_project_files_with_progress(window, args), "no-target"
        )
        self.assertEqual(self.events, [("resolve", self.current), ("no-target", args)])

    def test_an_async_import_is_queued_with_the_flushed_target_and_no_dialog(self):
        args = self._args("a.ost")
        window = self._window(uses_async=True)
        result = MainWindow._import_project_files_with_progress(window, args)
        self.assertIsNone(result)
        self.assertEqual(
            [event[0] for event in self.events], ["resolve", "flush", "queue"]
        )
        _name, queued_args, queued_target, completed = self.events[2]
        self.assertIs(queued_args, args)
        self.assertIs(queued_target, self.target)
        self.assertEqual(completed, window._complete_async_project_file_imports)
        self.assertEqual(_startup_import_FakeStartupProgressDialog.instances, [])

    def test_the_failure_result_carries_the_target_and_copies_the_rejections(self):
        args = self._args("a.ost", "b.osp")
        rejected = [_A3Rejected(value="bad.txt", reason="Unsupported file type.")]
        args = import_args_use_case.ProjectFileArgs(files=args.files, rejected=rejected)
        result = MainWindow._project_file_import_progress_failure(args, self.target)
        self.assertEqual(
            [(item.source_path, item.success, item.message) for item in result.results],
            [
                (item.path, False, "The file could not be imported.")
                for item in args.files
            ],
        )
        self.assertEqual(result.rejected, rejected)
        self.assertIsNot(result.rejected, rejected)
        self.assertEqual(result.target_db_path, "target.mdb")
        self.assertEqual(result.selected_project_uid, "project-7")
        self.assertIs(result.import_as_orphaned_due_to_deleted_target, True)
        self.assertEqual(result.failed, 3)
        self.assertEqual(result.succeeded, 0)
        plain = MainWindow._project_file_import_progress_failure(
            args, import_args_use_case.ProjectImportTarget("plain.mdb")
        )
        self.assertIsNone(plain.selected_project_uid)
        self.assertIs(plain.import_as_orphaned_due_to_deleted_target, False)

    def test_the_worker_error_is_logged_with_its_type_only(self):
        error = RuntimeError("worker boom")
        window = self._window()

        class Failing(_startup_import_FakeStartupProgressDialog):
            def exec(self):
                self.result = None
                self.error = error
                return QtWidgets.QDialog.DialogCode.Rejected

        with (
            patch.object(main_window_module, "ProgressDialog", Failing),
            self.assertLogs(
                "ost_visualizer.presentation.main_window", level="ERROR"
            ) as captured,
        ):
            MainWindow._import_project_files_with_progress(window, self._args("a.ost"))
        (record,) = captured.records
        self.assertEqual(
            record.getMessage(),
            "Startup project file import worker raised: RuntimeError",
        )
        self.assertIsNone(record.exc_info)


def _scope_rejected(value):
    return _A3Rejected(value=value, reason="Unsupported file type.")


def _scope_file(path):
    return import_args_use_case.ParsedProjectFileArg(path=path, extension=".ost")


def _view_failure() -> RuntimeError:
    return RuntimeError("view failed")


class MainWindowImportFlowCallArgumentTests(unittest.TestCase):
    """What the import flow hands to its collaborators, and when it defers."""

    def _window(self):
        window = _startup_import__startup_import_window()
        window._startup_load_complete = True
        window._main_window_ready = True
        return window

    def _live_window(self):
        _dialog_lifecycle_support__app()
        window = _startup_import__startup_import_window()
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        return window

    def test_run_pending_merges_files_and_rejections_and_hands_the_result_on(self):
        window = self._window()
        first, second = _scope_rejected("a.txt"), _scope_rejected("b.txt")
        window._pending_project_file_args = [
            import_args_use_case.ProjectFileArgs(
                files=[_scope_file("1.ost")], rejected=[first]
            ),
            import_args_use_case.ProjectFileArgs(
                files=[_scope_file("2.ost")], rejected=[second]
            ),
        ]
        result = import_args_use_case.ProjectFileImportBatchResult()
        received, selected, shown = [], [], []
        window._import_project_files_with_progress = lambda args: (
            received.append(args) or result
        )
        window._select_project_file_import_result = selected.append
        window._show_project_file_import_result = shown.append
        window._run_pending_project_file_imports()
        self.assertEqual(len(received), 1)
        self.assertEqual([item.path for item in received[0].files], ["1.ost", "2.ost"])
        self.assertEqual(received[0].rejected, [first, second])
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], result)
        self.assertEqual(len(shown), 1)
        self.assertIs(shown[0], result)
        self.assertEqual(window._pending_project_file_args, [])

    def test_run_pending_defers_itself_under_its_own_key_during_shutdown(self):
        window = self._window()
        window._collaboration_shutdown_pending = True
        window._pending_project_file_args = [
            import_args_use_case.ProjectFileArgs(files=[_scope_file("1.ost")])
        ]
        window._run_pending_project_file_imports()
        self.assertEqual(
            window._shutdown_deferred_callbacks,
            {"run_project_file_imports": window._run_pending_project_file_imports},
        )

    def test_a_shutdown_after_the_import_defers_the_completion_with_that_result(self):
        for refresh in (False, True):
            with self.subTest(refresh_pending=refresh):
                window = self._window()
                window._pending_project_file_args = [
                    import_args_use_case.ProjectFileArgs(files=[_scope_file("1.ost")])
                ]
                first = import_args_use_case.ProjectFileImportBatchResult(
                    refresh_pending=refresh
                )
                refreshed = import_args_use_case.ProjectFileImportBatchResult()
                refresh_arguments = []

                def import_with_progress(
                    args, window=window, refresh=refresh, first=first
                ):
                    if not refresh:
                        window._collaboration_shutdown_pending = True
                    return first

                def refresh_import_result(
                    result,
                    window=window,
                    refresh_arguments=refresh_arguments,
                    refreshed=refreshed,
                ):
                    refresh_arguments.append(result)
                    window._collaboration_shutdown_pending = True
                    return refreshed

                window._import_project_files_with_progress = import_with_progress
                window._import_project_files_from_args = SimpleNamespace(
                    refresh_import_result=refresh_import_result
                )
                completed = []
                window._complete_async_project_file_imports = completed.append
                window._select_project_file_import_result = lambda r: self.fail(
                    "must wait for the deferred completion"
                )
                window._show_project_file_import_result = lambda r: self.fail(
                    "must wait for the deferred completion"
                )
                window._run_pending_project_file_imports()
                self.assertIn(
                    "complete_project_file_imports", window._shutdown_deferred_callbacks
                )
                if refresh:
                    self.assertEqual(len(refresh_arguments), 1)
                    self.assertIs(refresh_arguments[0], first)
                window._shutdown_deferred_callbacks["complete_project_file_imports"]()
                self.assertEqual(len(completed), 1)
                self.assertIs(completed[0], refreshed if refresh else first)

    def test_the_access_check_asks_for_import_and_the_result_copies_the_rejections(
        self,
    ):
        window = _startup_import__startup_import_window()
        asked = []
        window.ui_access_manager = SimpleNamespace(
            is_allowed=lambda feature: asked.append(feature) or False
        )
        rejected = [_scope_rejected("bad.txt")]
        args = import_args_use_case.ProjectFileArgs(
            files=[_scope_file("1.ost")], rejected=rejected
        )
        result = MainWindow._import_project_files_with_progress(window, args)
        self.assertEqual(asked, [Feature.IMPORT])
        self.assertEqual(
            [(item.source_path, item.success, item.message) for item in result.results],
            [("1.ost", False, "Import is not available for the selected database.")],
        )
        self.assertEqual(result.rejected, rejected)
        self.assertIsNot(result.rejected, rejected)
        empty = import_args_use_case.ProjectFileArgs(files=[], rejected=rejected)
        result = MainWindow._import_project_files_with_progress(window, empty)
        self.assertEqual(result.rejected, rejected)
        self.assertIsNot(result.rejected, rejected)
        self.assertEqual(asked, [Feature.IMPORT])

    def test_the_async_decision_is_made_for_the_resolved_target(self):
        window = _startup_import__startup_import_window()
        window._current_project_import_target = lambda: None
        target = import_args_use_case.ProjectImportTarget("t.mdb")
        asked = []
        window._deferred_persistence_manager = SimpleNamespace(
            flush_for_file=lambda path: True
        )
        window._import_project_files_from_args = SimpleNamespace(
            resolve_target=lambda current: target,
            uses_async_import=lambda candidate: asked.append(candidate) or True,
            queue_imports=lambda *queued: None,
        )
        MainWindow._import_project_files_with_progress(
            window,
            import_args_use_case.ProjectFileArgs(files=[_scope_file("1.ost")]),
        )
        self.assertEqual(len(asked), 1)
        self.assertIs(asked[0], target)

    def test_the_current_target_of_a_selected_bid_asks_for_that_bids_project(self):
        window = _startup_import__startup_import_window()
        bid_ref = BidRef("f.mdb", "bid-1")
        seen = []
        window.ui_state_manager = SimpleNamespace(get_selected_bid_ref=lambda: bid_ref)
        window._project_data_service = SimpleNamespace(
            find_project_uid_for_bid=lambda ref: seen.append(ref) or "uid-9"
        )
        target = MainWindow._current_project_import_target(window)
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0], bid_ref)
        self.assertEqual((target.file_path, target.project_uid), ("f.mdb", "uid-9"))

    def test_an_async_completion_for_a_destroyed_window_does_nothing(self):
        window = _startup_import__startup_import_window()
        self.assertFalse(_a3_is_valid(window))
        window._import_project_files_from_args = SimpleNamespace(
            refresh_import_result=lambda result: self.fail("must not refresh")
        )
        window._select_project_file_import_result = lambda r: self.fail("no select")
        window._show_project_file_import_result = lambda r: self.fail("no show")
        window._project_file_import_running = True
        MainWindow._complete_async_project_file_imports(
            window,
            import_args_use_case.ProjectFileImportBatchResult(refresh_pending=True),
        )
        self.assertTrue(window._project_file_import_running)
        self.assertEqual(window._shutdown_deferred_callbacks, {})

    def test_an_async_completion_refreshes_the_result_it_was_given(self):
        window = self._live_window()
        first = import_args_use_case.ProjectFileImportBatchResult(refresh_pending=True)
        refreshed = import_args_use_case.ProjectFileImportBatchResult()
        refresh_arguments, selected, shown = [], [], []
        window._import_project_files_from_args = SimpleNamespace(
            refresh_import_result=lambda result: (
                refresh_arguments.append(result) or refreshed
            )
        )
        window._select_project_file_import_result = selected.append
        window._show_project_file_import_result = shown.append
        with patch.object(QtCore.QTimer, "singleShot"):
            window._complete_async_project_file_imports(first)
        self.assertEqual(len(refresh_arguments), 1)
        self.assertIs(refresh_arguments[0], first)
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], refreshed)
        self.assertEqual(len(shown), 1)
        self.assertIs(shown[0], refreshed)

    def test_the_result_is_shown_when_the_view_fails_to_refresh_after_an_import(self):
        def failing_view(**_event):
            raise _view_failure()

        bus = EventBus()
        bus.subscribe(AppEvents.DATABASE_REFRESHED, failing_view)
        use_case = import_args_use_case.ImportProjectFilesFromArgsUseCase(
            BaseWriteService(lambda path: True, bus), Mock(), Mock(), Mock()
        )
        result = import_args_use_case.ProjectFileImportBatchResult(
            results=[
                import_args_use_case.ProjectFileImportResult("jobs/1.ost", True, ""),
                import_args_use_case.ProjectFileImportResult("2.ost", False, "refused"),
            ],
            target_db_path="target.mdb",
            refresh_pending=True,
        )

        def import_at_once(window):
            window._pending_project_file_args = [
                import_args_use_case.ProjectFileArgs(files=[_scope_file("1.ost")])
            ]
            window._import_project_files_with_progress = lambda args: result
            window._run_pending_project_file_imports()

        for route, complete in (
            ("at once", import_at_once),
            (
                "later",
                lambda window: window._complete_async_project_file_imports(result),
            ),
        ):
            with self.subTest(route):
                window = self._live_window()
                window._import_project_files_from_args = use_case
                window._select_project_file_import_result = Mock()
                with (
                    patch.object(QtCore.QTimer, "singleShot"),
                    patch.object(main_window_module, "show_warning") as warning,
                    self.assertLogs(main_window_module.logger, "ERROR") as log,
                ):
                    complete(window)
                (shown,) = window._select_project_file_import_result.call_args.args
                self.assertFalse(shown.refresh_pending)
                (_parent, title, details) = warning.call_args.args
                self.assertEqual(title, "Import Complete")
                self.assertIn(
                    'Successfully imported "1.ost", but the database view could not '
                    "be refreshed. Reopen the database to see the imported project.",
                    details,
                )
                self.assertIn("2.ost: refused", details)
                self.assertEqual(details.count("could not be refreshed"), 1)
                (record,) = log.records
                self.assertEqual(
                    record.getMessage(),
                    "Error refreshing after project file import: RuntimeError",
                )
                self.assertIsNone(record.exc_info)
                self.assertFalse(window._project_file_import_running)

    def test_an_async_completion_deferred_by_shutdown_later_completes_that_result(
        self,
    ):
        window = self._live_window()
        selected, shown = [], []
        window._select_project_file_import_result = selected.append
        window._show_project_file_import_result = shown.append
        result = import_args_use_case.ProjectFileImportBatchResult()
        window._collaboration_shutdown_pending = True
        window._complete_async_project_file_imports(result)
        self.assertEqual((selected, shown), ([], []))
        window._collaboration_shutdown_pending = False
        with patch.object(QtCore.QTimer, "singleShot"):
            window._shutdown_deferred_callbacks["complete_project_file_imports"]()
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], result)
        self.assertEqual(len(shown), 1)
        self.assertIs(shown[0], result)

    def test_a_shutdown_started_by_the_refresh_defers_the_refreshed_result(self):
        window = self._live_window()
        first = import_args_use_case.ProjectFileImportBatchResult(refresh_pending=True)
        refreshed = import_args_use_case.ProjectFileImportBatchResult()

        def refresh(result):
            window._collaboration_shutdown_pending = True
            return refreshed

        window._import_project_files_from_args = SimpleNamespace(
            refresh_import_result=refresh
        )
        selected, shown = [], []
        window._select_project_file_import_result = selected.append
        window._show_project_file_import_result = shown.append
        window._complete_async_project_file_imports(first)
        self.assertIn(
            "complete_project_file_imports", window._shutdown_deferred_callbacks
        )
        self.assertEqual((selected, shown), ([], []))
        window._collaboration_shutdown_pending = False
        with patch.object(QtCore.QTimer, "singleShot"):
            window._shutdown_deferred_callbacks["complete_project_file_imports"]()
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], refreshed)
        self.assertIs(shown[0], refreshed)


class MainWindowSecondPassGapTests(unittest.TestCase):
    """Behaviour the second-pass mutation sweep showed no earlier test pinned."""

    A = BidRef("C:/jobs/a.mdb", "b1")
    B = BidRef("C:/jobs/a.mdb", "b2")
    OTHER = BidRef("C:/jobs/other.mdb", "b3")
    _edit_window = MainWindowA3EditCommandTests._window
    _update_check_window = MainWindowDeferredShutdownTests._update_check_window

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_copying_on_the_takeoff_tab_never_also_copies_the_selected_bids(self):
        access = _A3Access({Feature.SELECT_PLAN_ITEMS, Feature.COPY_BID})
        window = self._edit_window(TAB_INDEX_TAKEOFF, access=access)
        window._copy_selected()
        self.assertEqual([entry[0] for entry in window.log], ["plan.copy"])
        self.assertFalse(window._bid_clipboard.has_content())
        self.assertEqual(access.calls, [("allowed", Feature.SELECT_PLAN_ITEMS)])

    def test_only_a_missing_update_service_is_optional(self):
        window = MainWindow.__new__(MainWindow)

        def broken(name):
            raise _container_failed(name)

        window.app_controller = SimpleNamespace(get_service=broken)
        with self.assertRaisesRegex(
            RuntimeError, "container failed for update_check_service"
        ):
            window._resolve_update_service()

    def test_a_failed_update_check_is_logged_with_its_message_and_traceback(self):
        def explode():
            raise _update_server_down()

        window = self._update_check_window(explode)
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread"
        ) as thread_factory:
            MainWindow._check_for_updates(window)
        with self.assertLogs(
            "ost_visualizer.presentation.main_window", level="ERROR"
        ) as captured:
            thread_factory.call_args.kwargs["target"]()
        (record,) = captured.records
        self.assertEqual(
            record.getMessage(), "Error checking for updates: update server down"
        )
        self.assertEqual(record.levelname, "ERROR")
        self.assertIs(record.exc_info[0], RuntimeError)
        self.assertEqual(window.emitted, [])

    def test_the_update_check_worker_does_not_swallow_interpreter_exits(self):
        def leave():
            raise _interpreter_leaving()

        window = self._update_check_window(leave)
        with patch(
            "ost_visualizer.presentation.main_window.threading.Thread"
        ) as thread_factory:
            MainWindow._check_for_updates(window)
        with (
            self.assertNoLogs("ost_visualizer.presentation.main_window"),
            self.assertRaises(SystemExit),
        ):
            thread_factory.call_args.kwargs["target"]()
        self.assertEqual(window.emitted, [])

    def test_resuming_never_shows_a_hidden_window_whose_widget_was_destroyed(self):
        dead = QtWidgets.QWidget()
        _a3_delete(dead)
        self.assertFalse(_a3_is_valid(dead))
        live = QtWidgets.QWidget()
        self.addCleanup(live.deleteLater)
        elsewhere = QtWidgets.QWidget()
        self.addCleanup(elsewhere.deleteLater)
        window = MainWindow.__new__(MainWindow)
        window._shutdown_hidden_windows = (dead, live, elsewhere)
        window._shutdown_deferred_callbacks = {}
        window._detached_plan_windows = lambda: (dead, live)
        window.get_mesh_window = lambda: None
        window._resume_shutdown_deferred_callbacks()
        self.assertEqual(window._shutdown_hidden_windows, ())
        self.assertFalse(live.isHidden())
        self.assertTrue(elsewhere.isHidden())

    def test_a_move_is_checked_against_the_database_of_the_first_bid(self):
        """Characterisation: refs of one database may spell its path differently."""
        first = BidRef("C:/Jobs/A.mdb", "b1")
        second = BidRef("c:\\jobs\\a.mdb", "b2")
        created = []
        window = MainWindow.__new__(MainWindow)
        window.ui_access_manager = SimpleNamespace(
            can_edit_bid_structure=lambda refs: True,
            can_create_bid=lambda path, project: (
                created.append((path, project)) or True
            ),
        )
        self.assertIs(window._can_move_project_bids([first, second], "proj"), True)
        self.assertIs(window._can_move_project_bids([second, first], "proj"), True)
        self.assertEqual(
            created, [("C:/Jobs/A.mdb", "proj"), ("c:\\jobs\\a.mdb", "proj")]
        )

    def test_sidebar_setters_send_a_real_boolean_to_their_own_panel(self):
        for name, key in (
            ("pan", "pan_panel"),
            ("layers", "layers_panel"),
            ("conditions", "conditions_panel"),
        ):
            with self.subTest(name=name):
                window = self._sidebar_window()
                host = window._dock_hosts[DOCK_TAB_TAKEOFF]
                action = getattr(window, f"_{name}_toggle_action")
                setter = getattr(window, f"set_{name}_sidebar_visible")
                shown = getattr(window, f"is_{name}_sidebar_visible")
                for value, expected in (("yes", True), (None, False)):
                    setter(value)
                    self.assertEqual(host.visible, {key: expected})
                    self.assertIs(host.visible[key], expected)
                    self.assertIs(shown(), expected)
                    self.assertIs(action.isChecked(), expected)

    def test_a_toolbar_that_changes_leaves_the_sidebar_toggles_alone(self):
        window = self._sidebar_window()
        window._on_dock_item_visibility_changed("view_toolbar", True)
        for action in window._panel_toggle_actions.values():
            self.assertFalse(action.isChecked())

    def test_status_panel_setter_coerces_and_leaves_a_matching_action_alone(self):
        window = self._sidebar_window()
        action = window._status_bar_action
        window.status_panel.setHidden(True)
        action.setChecked(False)
        window.set_status_bar_visible("yes")
        self.assertTrue(action.isChecked())
        self.assertFalse(window.status_panel.isHidden())
        window.set_status_bar_visible(None)
        self.assertFalse(action.isChecked())
        self.assertTrue(window.status_panel.isHidden())
        action.blockSignals(True)
        window.set_status_bar_visible(None)
        self.assertTrue(action.signalsBlocked())
        self.assertFalse(action.isChecked())
        self.assertTrue(window.status_panel.isHidden())
        action.blockSignals(False)

    _window = MainWindowA3ShellLayoutTests._window
    _sidebar_window = MainWindowA3ShellLayoutTests._sidebar_window
