import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.file_state import FileEntry
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.config import TAB_INDEX_TAKEOFF
from ost_visualizer.presentation.texts import (
    UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING,
)
from tests.integration.selection.real_window_support import (
    RealWindow,
    in_access_child,
    pump,
)


def _pooled_paths(real):
    connections = real._connections
    return set(connections._read_conns) | set(connections._write_conns)


def _lock_files(real):
    return sorted(
        path.name
        for path in real.seeded.db.parent.iterdir()
        if path.suffix.lower() in (".ldb", ".laccdb")
    )


class RealWindowResourceTests(unittest.TestCase):
    """The app releases its Access connections when a database is unloaded and
    when the window closes, so no connection or lock file outlives either."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @in_access_child
    def test_unloading_the_database_closes_its_connections_and_lock_file(self):
        real = RealWindow(self)
        self.assertTrue(_pooled_paths(real))
        real.window.handlers.file_ops.unload_file_path(str(real.seeded.db))
        pump(1.0)
        self.assertEqual(_pooled_paths(real), set())
        self.assertEqual(_lock_files(real), [])

    @in_access_child
    def test_closing_the_window_closes_every_connection_and_render_worker(self):
        real = RealWindow(self)
        self.assertTrue(_pooled_paths(real))
        real._close()
        self.assertEqual(_pooled_paths(real), set())
        self.assertEqual(_lock_files(real), [])
        real._assert_nothing_left_behind()


class RealWindowTypedNameTests(unittest.TestCase):
    """Answer 277, with every panel connected as in the running app."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _second_bid(self, real):
        connections = access.MdbConnectionManager()
        try:
            return access.MdbWriter(connections).create_bid(
                str(real.seeded.db), None, {"job_name": "Second", "pages": []}
            )
        finally:
            connections.close()

    def _open_page(self, real, bid_ref):
        coordinator = real.window.handlers.ui_event
        coordinator.handle_bid_selection(bid_ref)
        pump(0.5)
        real.window.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        page_uid = real.seeded.pages[0]
        coordinator.handle_page_selection([page_uid])
        coordinator.handle_active_page_changed(page_uid)
        pump(0.5)

    def _type_new_layer(self, real):
        layers = real.window.handlers.ui_event._sidebar.bid_layers_sidebar
        layers._add_btn.click()
        layers.table.itemWidget(layers.table.currentItem(), 1).setText("Walls Level 2")

    def _delete_bid_elsewhere(self, real, bid_ref):
        database = bid_ref.file_path
        connections = access.MdbConnectionManager()
        try:
            access.MdbWriter(connections).delete_bids(database, [bid_ref.bid_uid])
        finally:
            connections.close()
        coordinator = real.window.handlers.ui_event
        coordinator.project_operations.reload_database(database)
        coordinator.event_bus.publish(
            AppEvents.DATABASE_REFRESHED, file_path=database, external_change=True
        )

    def _assert_the_lost_name_is_told_once(self, select):
        real = RealWindow(self)
        coordinator = real.window.handlers.ui_event
        files = real.window.handlers.file_ops
        tree = real.window.project_view
        database = str(real.seeded.db)
        bid_ref = BidRef(database, real.seeded.bid_uid)
        other_bid_ref = BidRef(database, str(self._second_bid(real)))
        coordinator.project_operations.reload_database(database)

        def select_the_file():
            tree.restore_file_selection(database)
            tree.notify_current_selection()

        def select_a_project():
            coordinator.event_bus.publish(
                AppEvents.FILE_SELECTED, file_path=database, project_uid="1"
            )

        for end, leave in (
            ("another bid", lambda: coordinator.handle_bid_selection(other_bid_ref)),
            ("file selected", select_the_file),
            ("project selected", select_a_project),
            ("file unloaded", lambda: files.unload_file_path(database)),
            ("bid gone", lambda: self._delete_bid_elsewhere(real, bid_ref)),
        ):
            with self.subTest(end):
                if coordinator.project_data.get_current_file_path() is None:
                    files._load_specific_entries([FileEntry(database)])
                self._open_page(real, bid_ref)
                select(real)
                status = coordinator._status_panel
                layers = coordinator._sidebar.bid_layers_sidebar
                self.assertTrue(layers._interactive)
                self._type_new_layer(real)
                with patch.object(
                    status,
                    "show_unsaved_change_notice",
                    wraps=status.show_unsaved_change_notice,
                ) as told:
                    leave()
                    pump(0.5)
                self.assertNotEqual(
                    coordinator.project_data.get_current_bid_ref(), bid_ref
                )
                self.assertEqual(
                    [call.args[0] for call in told.call_args_list if call.args[0]],
                    [UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING],
                )
        self.assertEqual(real.dialogs, [])

    @in_access_child
    def test_a_new_layer_name_is_told_with_a_condition_selected(self):
        def select(real):
            conditions = real.window.handlers.ui_event._sidebar.conditions_sidebar
            item = next(iter(conditions._condition_items.values()))
            conditions.tree.setCurrentItem(item)
            pump(0.2)
            self.assertTrue(conditions.get_selected_condition_uids())

        self._assert_the_lost_name_is_told_once(select)

    @in_access_child
    def test_a_new_layer_name_is_told_with_a_takeoff_selected(self):
        def select(real):
            uid = real.seeded.takeoffs["area_p1"]
            real.pick_in_3d([uid])
            self.assertEqual(real.plan._selected_uids, {uid})

        self._assert_the_lost_name_is_told_once(select)


if __name__ == "__main__":
    unittest.main()
