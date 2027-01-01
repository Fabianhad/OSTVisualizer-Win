import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.user_workspace_state_dtos import (
    UserBidWorkspaceState,
    UserPageViewState,
)
from ost_visualizer.application.services.navigation_load_service import (
    NavigationLoadState,
)
from ost_visualizer.presentation.config import TAB_INDEX_SUMMARY, TAB_INDEX_TAKEOFF
from ost_visualizer.presentation.coordinators import ui_event_coordinator
from tests.integration.selection.real_window_support import (
    RealWindow,
    in_access_child,
    pump,
)

STORED_VIEW = UserPageViewState(zoom_fac=0.4, current_x=20.0, current_y=15.0)


def view_of(plan):
    return tuple(round(value, 2) for value in plan.get_view_state())


class LayersReadAgainTests(unittest.TestCase):
    """The pages, the zoom and the selection survive a second reading of the bid."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def open_window(self):
        real = RealWindow(self)
        self.real = real
        self.ui = real.window.handlers.ui_event
        self.pages = real.seeded.pages
        self.takeoffs = real.seeded.takeoffs
        real.window.set_active_takeoff_view("2d")
        self.ui.takeoff_sidebar.restore_selection(self.pages, self.pages[0])
        pump(0.5)
        self.zoom(real.plan, 0.5)
        self.assertTrue(real.plan.is_view_state_stable)
        return real

    @staticmethod
    def zoom(plan, factor):
        plan.restore_view_state(factor, 20.0, 15.0)
        pump(0.5)

    def layers_unread(self):
        self.ui.project_data.model.bid_layers_unread = True
        self.ui._sidebar.bid_layers_sidebar.show_unread()

    def ask_for_the_layers(self):
        self.ui._sidebar.bid_layers_sidebar.read_again_requested.emit()

    @contextmanager
    def shared_database(self):
        """The Access bid answers as a shared one: read behind, own page views."""
        operations = self.ui.project_operations
        loads = []
        workspace = SimpleNamespace(
            uses_sql_workspace=lambda _path: True,
            load_bid_state=lambda _path, _bid: UserBidWorkspaceState(
                self.pages[1], dict.fromkeys(self.pages, STORED_VIEW)
            ),
        )
        with (
            patch.object(
                operations._navigation_loader,
                "uses_background_reads",
                lambda _path: True,
            ),
            patch.object(
                operations._navigation_loader,
                "submit",
                lambda _path, _bid, work, done: loads.append((work, done)),
            ),
            patch.object(operations._load_bid_use_case, "_sql_workspace", workspace),
            patch.object(
                self.ui._project_write_service,
                "uses_sql_collaboration_mutations",
                lambda _path: True,
            ),
        ):
            self.layers_unread()
            self.ask_for_the_layers()
            self.assertEqual(len(loads), 1)
            yield loads[0]
            pump(1)

    @staticmethod
    def finish(load, change=lambda _bid_data: None):
        work, done = load
        prepared = work()
        change(prepared.bid_data)
        done(
            SimpleNamespace(state=NavigationLoadState.READY, value=prepared, message="")
        )

    def assert_pages(self, ticked, shown):
        state = self.ui.ui_state_manager
        self.assertEqual(state.selected_page_uids, ticked)
        self.assertEqual(self.ui.project_data.get_selected_page_uids(), ticked)
        self.assertEqual(
            sorted(self.ui.takeoff_sidebar.get_selected_page_uids()), ticked
        )
        self.assertEqual(state.active_page_uid, shown)
        self.assertEqual(self.ui.takeoff_sidebar.get_active_page_uid(), shown)
        self.assertEqual(self.real.plan.current_page_uid, shown)

    def select_a_takeoff_and_a_note(self, plan):
        (note,) = plan._current_annotations
        chosen = {self.takeoffs["area_p1"], note}
        plan.set_selected_uids(chosen, emit=True)
        pump(0.2)
        return chosen

    @in_access_child
    def test_an_access_bid_keeps_pages_zoom_and_selection(self):
        real = self.open_window()
        chosen = self.select_a_takeoff_and_a_note(real.plan)
        view = view_of(real.plan)
        self.layers_unread()
        self.ask_for_the_layers()
        pump(1)
        self.assertFalse(self.ui._sidebar.bid_layers_sidebar.is_unread)
        self.assert_pages(self.pages, self.pages[0])
        self.assertEqual(view_of(real.plan), view)
        self.assertEqual(real.plan._selected_uids, chosen)
        self.assertEqual(real.dialogs, [])

    @in_access_child
    def test_a_shared_bid_keeps_pages_zoom_and_selection(self):
        real = self.open_window()
        other = self.ui.project_data.get_page(self.pages[1])
        other.zoom_fac, other.current_x, other.current_y = 0.25, 3.0, 4.0
        chosen = self.select_a_takeoff_and_a_note(real.plan)
        condition = real.plan.get_takeoff(self.takeoffs["area_p1"]).condition_uid
        with self.shared_database() as load:
            self.zoom(real.plan, 0.75)
            view = view_of(real.plan)
            self.ui.ui_state_manager.selected_area_uid = "9"
            with patch.object(
                self.ui, "_read_areas_into_bar", wraps=self.ui._read_areas_into_bar
            ) as read_areas:
                self.finish(load)
        self.assertFalse(self.ui._sidebar.bid_layers_sidebar.is_unread)
        self.assert_pages(self.pages, self.pages[0])
        self.assertEqual(view_of(real.plan), view)
        self.assertEqual(real.plan._selected_uids, chosen)
        self.assertEqual(
            real.viewer.get_selected_takeoff_uids(), [self.takeoffs["area_p1"]]
        )
        self.assertEqual(
            self.ui.ui_state_manager.highlighted_condition_uids, {condition}
        )
        self.assertIs(
            real.plan.get_takeoff(self.takeoffs["area_p1"]),
            next(
                takeoff
                for takeoff in self.ui.project_data.get_all_takeoffs()
                if takeoff.uid == self.takeoffs["area_p1"]
            ),
        )
        read = self.ui.project_data.get_page(self.pages[1])
        self.assertIsNot(read, other)
        self.assertEqual((read.zoom_fac, read.current_x, read.current_y), (0.25, 3, 4))
        self.assertEqual(read_areas.call_args.kwargs["selected_uid"], "9")
        self.assertEqual(real.dialogs, [])

    @in_access_child
    def test_what_no_longer_exists_is_dropped_and_the_rest_is_kept(self):
        real = self.open_window()
        real.pick_in_3d([self.takeoffs["area_p1"], self.takeoffs["linear_p1"]])
        self.ui.project_data.get_page(self.pages[1]).zoom_fac = 0.25
        view = view_of(real.plan)

        def lose_a_page_and_a_takeoff(bid_data):
            del bid_data.pages[self.pages[1]]
            page = bid_data.pages[self.pages[0]]
            gone = self.takeoffs["linear_p1"]
            page.takeoffs = [item for item in page.takeoffs if item.uid != gone]

        with self.shared_database() as load:
            self.finish(load, lose_a_page_and_a_takeoff)
        self.assert_pages([self.pages[0]], self.pages[0])
        self.assertEqual(view_of(real.plan), view)
        self.assertEqual(real.plan._selected_uids, {self.takeoffs["area_p1"]})
        self.assertEqual(
            real.viewer.get_selected_takeoff_uids(), [self.takeoffs["area_p1"]]
        )
        self.assertEqual(self.ui._selected_takeoff_uids, (self.takeoffs["area_p1"],))

    @in_access_child
    def test_the_next_ticked_page_is_shown_when_the_shown_page_is_gone(self):
        real = self.open_window()
        real.pick_in_3d([self.takeoffs["area_p1"], self.takeoffs["area_p2"]])
        self.ui.project_data.get_page(self.pages[1]).zoom_fac = 0.0
        with self.shared_database() as load:
            self.finish(load, lambda bid_data: bid_data.pages.pop(self.pages[0]))
        self.assert_pages([self.pages[1]], self.pages[1])
        self.assertAlmostEqual(real.plan.get_view_state()[0], STORED_VIEW.zoom_fac)
        self.assertEqual(real.plan._selected_uids, {self.takeoffs["area_p2"]})
        self.assertEqual(
            real.viewer.get_selected_takeoff_uids(), [self.takeoffs["area_p2"]]
        )

    @in_access_child
    def test_the_summary_tab_does_not_lose_the_plan(self):
        real = self.open_window()
        chosen = self.select_a_takeoff_and_a_note(real.plan)
        view = view_of(real.plan)
        with self.shared_database() as load:
            real.window.tab_widget.setCurrentIndex(TAB_INDEX_SUMMARY)
            self.finish(load)
            real.window.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        self.assert_pages(self.pages, self.pages[0])
        self.assertEqual(view_of(real.plan), view)
        self.assertEqual(real.plan._selected_uids, chosen)

    @in_access_child
    def test_the_3d_view_is_built_again_for_the_ticked_pages(self):
        real = self.open_window()
        with self.shared_database() as load:
            with (
                patch.object(real.viewer, "begin_scene_load") as begin,
                patch.object(self.ui, "_is_embedded_3d_active", return_value=True),
                patch.object(
                    self.ui.visualization_service, "refresh_mesh_view"
                ) as build,
            ):
                self.finish(load)
            begin.assert_called_once_with(self.ui.project_data.get_current_bid_ref())
            build.assert_called_once_with(self.pages)

    @in_access_child
    def test_a_failed_second_reading_changes_nothing(self):
        real = self.open_window()
        chosen = self.select_a_takeoff_and_a_note(real.plan)
        view = view_of(real.plan)
        with (
            patch.object(ui_event_coordinator, "show_warning") as warning,
            self.shared_database() as (_work, done),
        ):
            done(
                SimpleNamespace(
                    state=NavigationLoadState.FAILED, value=None, message="No answer."
                )
            )
        self.assert_pages(self.pages, self.pages[0])
        self.assertEqual(view_of(real.plan), view)
        self.assertEqual(real.plan._selected_uids, chosen)
        warning.assert_called_once_with(real.window, "Open SQL Bid", "No answer.")

    @in_access_child
    def test_choosing_the_bid_again_while_it_is_read_keeps_the_view(self):
        real = self.open_window()
        chosen = self.select_a_takeoff_and_a_note(real.plan)
        view = view_of(real.plan)
        operations = self.ui.project_operations
        with self.shared_database():
            with (
                patch.object(
                    operations, "navigation_load_in_progress", return_value=True
                ),
                patch.object(operations._navigation_loader, "submit") as submit,
            ):
                self.ui.handle_bid_selection(
                    self.ui.ui_state_manager.get_selected_bid_ref()
                )
            self.finish(submit.call_args.args[2:])
        self.assertFalse(self.ui._sidebar.bid_layers_sidebar.is_unread)
        self.assert_pages(self.pages, self.pages[0])
        self.assertEqual(view_of(real.plan), view)
        self.assertEqual(real.plan._selected_uids, chosen)

    def open_detached_windows(self, real):
        windows = []
        for action, manager in (
            (
                real.window._annotation_window_action,
                real.window._annotation_view_manager,
            ),
            (real.window._view_window_action, real.window._view_window_manager),
        ):
            action.trigger()
            pump(1.5)
            windows.append(manager.get_window())
        return windows

    def assert_detached_windows_keep_their_view(self, read_again):
        real = self.open_window()
        windows = self.open_detached_windows(real)
        for window, factor in zip(windows, (0.6, 0.8), strict=True):
            self.zoom(window.plan_view, factor)
        annotation_plan = windows[0].plan_view
        (note,) = annotation_plan._current_annotations
        annotation_plan.set_selected_uids({note}, emit=True)
        views = [view_of(window.plan_view) for window in windows]
        read_again()
        for window, view in zip(windows, views, strict=True):
            self.assertEqual(window.plan_view.current_page_uid, self.pages[0])
            self.assertEqual(view_of(window.plan_view), view)
        self.assertEqual(annotation_plan._selected_uids, {note})
        return windows

    @in_access_child
    def test_the_detached_windows_of_an_access_bid_keep_their_view(self):
        def read_again():
            self.layers_unread()
            self.ask_for_the_layers()
            pump(1)

        self.assert_detached_windows_keep_their_view(read_again)

    @in_access_child
    def test_the_detached_windows_of_a_shared_bid_keep_their_view(self):
        def read_again():
            with self.shared_database() as load:
                self.finish(load)

        windows = self.assert_detached_windows_keep_their_view(read_again)
        page = self.ui.project_data.get_page(self.pages[0])
        for window in windows:
            self.assertTrue(window.plan_view._current_page is page)

    @in_access_child
    def test_a_detached_window_leaves_a_page_that_is_gone(self):
        real = self.open_window()
        windows = self.open_detached_windows(real)
        with self.shared_database() as load:
            self.finish(load, lambda bid_data: bid_data.pages.pop(self.pages[0]))
        for window in windows:
            self.assertEqual(window.plan_view.current_page_uid, self.pages[1])


if __name__ == "__main__":
    unittest.main()
