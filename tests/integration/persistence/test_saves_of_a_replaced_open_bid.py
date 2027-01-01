import contextlib
import unittest
from unittest import mock

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest

from ost_visualizer.application.dtos.detached_view_navigation import (
    DetachedViewNavigationSource,
)
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.presentation.components.conditions_sidebar import _COL_NAME
from ost_visualizer.presentation.texts import (
    UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING,
)
from ost_visualizer.presentation.utils.typed_name import open_name_editor
from tests.helpers.mdb.schema_support import _connect_mdb
from tests.integration.persistence import test_driver_refusals

_REPLACED = (
    "Your change was not saved, because the project or bid it belongs to was renamed, "
    "deleted or replaced elsewhere. The Undo history was cleared. Check the list before "
    "you continue."
)
_REPLACED_ELSEWHERE = _REPLACED.replace("cleared", "cleared in other windows")
_TYPED_NAME_DROPPED = UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING
_NOT_OF_THE_OPEN_BID = {
    "new bid",
    "new project",
    "add a type in the window",
    "delete a type in the window",
}
_ROWS_SQL = "SELECT * FROM {table}"


class SavesOfAReplacedOpenBidTests(unittest.TestCase):
    """Another program gives the number of the open bid to a new bid: no save of the
    open bid reaches the new one, it is told once, and the window shows the new one."""

    window = test_driver_refusals.UncertainSaveOfOtherChangesTests.window
    setUp = test_driver_refusals.UncertainSaveOfOtherChangesTests.setUp
    pump = test_driver_refusals.UncertainSaveOfOtherChangesTests.pump
    open_two_bids = test_driver_refusals.UncertainSaveOfOtherChangesTests.open_two_bids
    start = test_driver_refusals.UncertainSaveOfOtherChangesTests.start
    select = test_driver_refusals.UncertainSaveOfOtherChangesTests.select
    seed = test_driver_refusals.UncertainSaveOfOtherChangesTests.seed
    told_in = test_driver_refusals.UncertainSaveOfOtherChangesTests.told_in
    move = test_driver_refusals.UncertainSaveTests.move
    values = staticmethod(test_driver_refusals.UncertainSaveOfOtherChangesTests.values)
    in_the_file = test_driver_refusals.UncertainSaveOfOtherChangesTests.in_the_file
    in_the_window = test_driver_refusals.UncertainSaveOfOtherChangesTests.in_the_window

    def every_row(self):
        with contextlib.closing(_connect_mdb(self.path)) as connection:
            cursor = connection.cursor()
            names = [
                row.table_name for row in cursor.tables(tableType="TABLE").fetchall()
            ]
            return {
                name: sorted(
                    repr(tuple(row))
                    for row in cursor.execute(
                        _ROWS_SQL.format(table=bracketed(name))
                    ).fetchall()
                )
                for name in names
            }

    def give_the_number_to_a_new_bid(self, name):
        with contextlib.closing(_connect_mdb(self.path)) as connection:
            connection.cursor().execute(
                "UPDATE [Bids] SET [JobName] = ?, [GUID] = ? WHERE [UID] = ?",
                name,
                f"{{{name}}}",
                int(self.a_uid),
            )
            connection.commit()

    def listed_name(self, ui):
        return ui.project_data.find_listed_name(self.path, str(self.a_uid))

    def assert_refused(self, win, ui, act, message):
        name = f"New {self.listed_name(ui)}"
        self.assertIs(win._undo_service.can_undo(), True)
        self.give_the_number_to_a_new_bid(name)
        before = self.every_row()
        self.told.clear()
        act()
        self.pump(5)
        after = self.every_row()
        self.assertEqual(
            {table: rows for table, rows in after.items() if rows != before[table]}, {}
        )
        self.assertEqual(self.told, [message])
        self.assertEqual(self.listed_name(ui), name)
        self.assertEqual(self.in_the_window(ui), self.in_the_file(ui))
        self.assertIs(win._undo_service.can_undo(), False)

    def assert_each_is_refused(
        self, kinds, *, only=None, rebuilt=False, message=_REPLACED
    ):
        if self.skip_body:
            return
        self.open_two_bids()
        with self.window(self.a_uid) as (win, _controller):
            ui, self.told = self.start(win), []
            self.select(ui, "A")
            self.seed(ui)
            with self.told_in(self.told):
                acts = kinds(self, win, ui, self.told)
                checked = 0
                for name in acts:
                    if name in _NOT_OF_THE_OPEN_BID or only not in (None, name):
                        continue
                    with self.subTest(change=name):
                        self.place_a_takeoff(win, ui)
                        if rebuilt:
                            acts = kinds(self, win, ui, self.told)
                        self.assert_refused(win, ui, acts[name], message)
                    checked += 1
                    self.select(ui, "A")
                    self.pump(5)
                self.assertGreater(checked, 0)

    def place_a_takeoff(self, win, ui):
        win._plan_view_handler.on_takeoff_created(
            self.slab, [5.0, 5.0, 15.0, 5.0], ui.plan_view.current_page_uid
        )
        self.pump(5)

    def plan_edits(self, win, ui, _told):
        plan, view = win._plan_view_handler, ui.plan_view

        def current():
            return [str(uid) for uid in view._current_takeoffs][:1]

        page = self.a_pages[0]
        return {
            "place": lambda: plan.on_takeoff_created(self.slab, [1.0, 1, 9, 1], page),
            "note": lambda: plan.on_text_annotation_created(
                [1.0, 1.0, 5.0, 5.0], page, {"Text": "Note"}
            ),
            "move": lambda: self.move(win, ui),
            "rotate": lambda: plan.on_rotations_flushed([(self.takeoff, 0.0, 30.0)]),
            "negative": lambda: plan.on_set_negative(current(), True),
            "reassign": lambda: plan.on_reassign_condition(current(), self.wall),
            "delete": lambda: plan.on_elements_deleted(current()),
            "undo": win._undo_service.undo,
        }

    def test_plan_edits(self):
        self.assert_each_is_refused(type(self).plan_edits)

    def test_pages_and_layers(self):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.pages_and_layers
        )

    def test_conditions(self):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.condition_changes
        )

    def test_more_condition_changes(self):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.more_condition_changes
        )

    def test_the_page_windows(self):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.page_window_changes,
            rebuilt=True,
        )

    def test_delayed_settings(self):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.delayed_changes
        )

    def test_the_lists(self):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.list_changes
        )

    def test_the_cover_sheet_and_a_new_page(self):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.new_bids_and_cover_sheet_changes
        )

    @contextlib.contextmanager
    def replaced(self):
        self.open_two_bids()
        with self.window(self.a_uid) as (win, _controller):
            ui, self.told = self.start(win), []
            self.select(ui, "A")
            self.seed(ui)
            with self.told_in(self.told):
                yield win, ui

    def test_the_zoom_and_the_last_page_are_left_out_without_a_message(self):
        if self.skip_body:
            return
        with self.replaced() as (_win, ui):
            write, page = ui._project_write_service, self.a_pages[1]
            saves = {
                "zoom": lambda: write.save_page_view_state(self.path, page, 2.5, 7, 8),
                "last page": lambda: write.save_bid_selected_page(
                    self.path, self.a_uid, page
                ),
            }
            for name, save in saves.items():
                with self.subTest(save=name):
                    before = self.every_row()
                    self.assertIs(save(), True)
                    self.assertNotEqual(self.every_row(), before)
            self.give_the_number_to_a_new_bid("New")
            page = self.a_pages[0]
            for name, save in saves.items():
                with self.subTest(refused=name):
                    before = self.every_row()
                    self.assertIs(save(), False)
                    self.assertEqual(self.every_row(), before)
            self.assertEqual(self.told, [])

    def test_a_waiting_setting_never_reaches_the_new_bid(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            handler = ui._condition_handler
            self.give_the_number_to_a_new_bid("New")
            before = self.every_row()
            ui.toggle_page_invert(True)
            with self.assertRaises(RuntimeError) as told:
                handler._save_for_dialog(
                    self.refs["A"],
                    lambda: ui._project_write_service.rename_condition_folder_result(
                        self.path, self.folder, "Other"
                    ),
                )
            self.pump(5)
            self.assertEqual(
                str(told.exception),
                _REPLACED.replace(" The Undo history was cleared.", ""),
            )
            self.assertIs(ui.flush_deferred_for_file(self.path), True)
            self.pump(5)
            self.assertEqual(self.every_row(), before)
            self.assertEqual(self.told, [])
            self.assertEqual(self.in_the_window(ui), self.in_the_file(ui))
            self.assertIs(win._undo_service.can_undo(), False)

    def assert_undo_is_refused_after_the_list_was_read(self, win, ui, change):
        change()
        self.pump(5)
        self.give_the_number_to_a_new_bid("New")
        self.assertTrue(ui._project_write_service.create_project(self.path, "Mine"))
        self.pump(5)
        self.assertEqual(ui.project_data.get_current_bid().name, "New")
        self.assertEqual(self.told, [])
        before = self.every_row()
        win._undo_service.undo()
        self.pump(5)
        self.assertEqual(self.every_row(), before)
        self.assertEqual(self.told, [_REPLACED])
        self.assertIs(win._undo_service.can_undo(), False)
        self.place_a_takeoff(win, ui)
        self.assertNotEqual(self.every_row(), before)
        self.assertEqual(self.told, [_REPLACED])

    def test_an_undo_step_never_reaches_the_new_bid_after_the_list_was_read(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            self.assert_undo_is_refused_after_the_list_was_read(
                win, ui, lambda: self.place_a_takeoff(win, ui)
            )

    def test_the_undo_of_a_delete_never_reaches_the_new_bid_after_the_list_was_read(
        self,
    ):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            self.place_a_takeoff(win, ui)
            takeoffs = [str(uid) for uid in ui.plan_view._current_takeoffs][:1]
            self.assert_undo_is_refused_after_the_list_was_read(
                win, ui, lambda: win._plan_view_handler.on_elements_deleted(takeoffs)
            )

    def test_a_waiting_setting_never_reaches_the_new_bid_when_the_list_is_read(self):
        if self.skip_body:
            return
        with self.replaced() as (_win, ui):
            ui.toggle_page_invert(True)
            self.give_the_number_to_a_new_bid("New")
            before = self.every_row()["BidPages"]
            self.assertTrue(ui._project_write_service.create_project(self.path, "Mine"))
            ui.flush_deferred_for_file(self.path)
            self.pump(5)
            self.assertEqual(self.every_row()["BidPages"], before)
            self.assertEqual(
                self.told, [_REPLACED.replace(" The Undo history was cleared.", "")]
            )

    def test_a_bid_that_could_not_be_read_again_is_still_the_old_one(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            self.give_the_number_to_a_new_bid("New")
            load = ui._project_write_service._reload_database.__self__.load_bid_use_case
            before = self.every_row()
            for answer in ({"return_value": False}, {"wraps": load.execute}):
                self.told.clear()
                with mock.patch.object(load, "execute", **answer):
                    self.place_a_takeoff(win, ui)
                self.assertEqual(self.every_row(), before)
                self.assertEqual(len(self.told), 1)

    def read_by_the_monitor(self, win):
        service = win._visualization_service
        service._monitored_access_locator = self.path
        service._on_monitored_file_changed(
            self.path, service._database_monitor_generation
        )
        self.pump(80)

    def read_by_an_own_save(self, ui):
        self.assertTrue(ui._project_write_service.create_project(self.path, "Mine"))
        self.pump(20)

    def test_a_save_right_after_a_window_closed_never_reaches_the_new_bid(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            window = QtWidgets.QDialog(win)
            button = QtWidgets.QPushButton("OK", window)
            button.clicked.connect(window.accept)

            def replace_and_press():
                self.give_the_number_to_a_new_bid("New")
                self.read_by_the_monitor(win)
                self.told.clear()
                QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

            timer = QtCore.QTimer(window, singleShot=True, interval=20)
            timer.timeout.connect(replace_and_press)
            timer.start()
            window.exec()
            before = self.every_row()
            ui._condition_handler.on_condition_renamed(self.slab, "Other")
            self.assertEqual(self.every_row(), before)
            self.assertEqual(len(self.told), 1)

    def open_annotation_window(self, win):
        win.set_annotation_window_visible(
            visible=True,
            navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
        )
        self.pump(5)
        return win._annotation_view_manager

    def draw_in_the_annotation_window(self, manager):
        manager.get_window()._on_annotation_created(
            "rect", [1.0, 1.0, 5.0, 5.0], self.a_pages[0]
        )
        self.pump(5)

    def assert_steps_of_the_annotation_window_are_gone(
        self, *order, step="undo", replaced=True
    ):
        with self.replaced() as (win, ui):
            manager = self.open_annotation_window(win)
            self.draw_in_the_annotation_window(manager)
            history = manager._window_undo_service
            if step == "redo":
                history.undo()
                self.pump(5)
            can_step = getattr(history, f"can_{step}")
            self.assertIs(can_step(), True)
            for action in order:
                if action != "read":
                    self.select(ui, action)
                    self.pump(20)
                    continue
                if replaced:
                    self.give_the_number_to_a_new_bid("New")
                self.read_by_an_own_save(ui)
            before = self.every_row()["BidAnnotationRects"]
            self.told.clear()
            self.assertIs(can_step(), not replaced)
            getattr(history, step)()
            self.pump(20)
            after = self.every_row()["BidAnnotationRects"]
            self.assertEqual(len(after), len(before) - (not replaced))
            self.assertEqual(self.told, [])

    def test_a_step_of_the_annotation_window_ends_with_another_bid_open(self):
        if self.skip_body:
            return
        self.assert_steps_of_the_annotation_window_are_gone("read", "B")

    def test_a_step_of_the_annotation_window_ends_when_another_bid_is_open(self):
        if self.skip_body:
            return
        self.assert_steps_of_the_annotation_window_are_gone("B", "read")

    def test_a_redo_of_the_annotation_window_ends_before_the_new_bid_opens(self):
        if self.skip_body:
            return
        self.assert_steps_of_the_annotation_window_are_gone(
            "read", "B", "A", step="redo"
        )

    def test_a_step_of_the_annotation_window_stays_for_the_same_bid(self):
        if self.skip_body:
            return
        self.assert_steps_of_the_annotation_window_are_gone(
            "B", "read", "A", replaced=False
        )

    def test_a_step_of_the_annotation_window_is_refused_and_told_while_the_bid_is_open(
        self,
    ):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            manager = self.open_annotation_window(win)
            manager.get_window()._show_unsaved_change = self.told.append
            self.draw_in_the_annotation_window(manager)
            self.give_the_number_to_a_new_bid("New")
            self.read_by_an_own_save(ui)
            before = self.every_row()
            self.told.clear()
            self.assertIs(manager._window_undo_service.can_undo(), True)
            manager._window_undo_service.undo()
            self.pump(20)
            self.assertEqual(self.every_row(), before)
            self.assertEqual(self.told, [_REPLACED])

    def test_a_step_made_after_a_window_closed_is_kept(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            manager = self.open_annotation_window(win)
            self.draw_in_the_annotation_window(manager)
            window = QtWidgets.QDialog(win)
            window.open()
            self.give_the_number_to_a_new_bid("New")
            self.read_by_the_monitor(win)
            window.close()
            self.pump(20)
            history = manager._window_undo_service
            self.assertIs(history.can_undo(), False)
            self.draw_in_the_annotation_window(manager)
            self.read_by_an_own_save(ui)
            self.assertIs(history.can_undo(), True)

    def assert_typed_name_never_reaches_the_new_bid(self, open_field, field, table):
        self.give_the_number_to_a_new_bid("New")
        open_field()
        field().setText("Typed")
        before = self.every_row()[table]
        self.told.clear()
        self.read_by_the_monitor(self.win)
        self.assertIsNone(field())
        self.assertEqual(self.told, [_TYPED_NAME_DROPPED])
        self.assertEqual(self.every_row()[table], before)

    def test_a_typed_condition_name_never_reaches_the_new_bid(self):
        if self.skip_body:
            return
        with self.replaced() as (self.win, ui):
            sidebar = ui._sidebar.conditions_sidebar
            self.assert_typed_name_never_reaches_the_new_bid(
                lambda: sidebar._open_name_editor(
                    sidebar._condition_items[self.slab], _COL_NAME
                ),
                sidebar._name_editor,
                "BidConditions",
            )
            self.assertIn(self.slab, sidebar._condition_items)
            ui._condition_handler.on_condition_renamed(self.slab, "Mine")
            self.assertEqual(
                ui.project_data.get_bid_conditions()[self.slab].name, "Mine"
            )

    def test_a_typed_layer_name_never_reaches_the_new_bid(self):
        if self.skip_body:
            return
        with self.replaced() as (self.win, ui):
            ui._on_layer_added("Mine", 1)
            self.pump(5)
            sidebar = ui._sidebar.bid_layers_sidebar
            names = [layer.name for layer in sidebar.get_layers()]
            self.assert_typed_name_never_reaches_the_new_bid(
                lambda: sidebar._start_edit(names.index("Mine")),
                lambda: open_name_editor(sidebar.table, 1),
                "BidLayers",
            )
            self.assertEqual([layer.name for layer in sidebar.get_layers()], names)

    def test_a_window_of_the_old_bid_never_saves_into_the_new_one(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            window, box = QtWidgets.QDialog(win), QtWidgets.QDialog(win)
            window.open()
            box.open()
            self.give_the_number_to_a_new_bid("New")
            self.read_by_the_monitor(win)
            self.assertEqual(ui.project_data.get_current_bid().name, "New")
            before = self.every_row()
            box.close()
            for _press in range(2):
                self.told.clear()
                ui._condition_handler.on_condition_renamed(self.slab, "Other")
                self.pump(5)
                self.assertEqual(self.every_row(), before)
                self.assertEqual(len(self.told), 1)
            window.close()
            self.pump(5)
            self.told.clear()
            self.place_a_takeoff(win, ui)
            self.assertNotEqual(self.every_row(), before)
            self.assertEqual(self.told, [])

    def test_a_new_name_for_the_same_bid_refuses_nothing_after_the_list_was_read(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            self.place_a_takeoff(win, ui)
            with contextlib.closing(_connect_mdb(self.path)) as connection:
                connection.cursor().execute(
                    "UPDATE [Bids] SET [JobName] = ? WHERE [UID] = ?",
                    "Renamed",
                    int(self.a_uid),
                )
                connection.commit()
            self.assertTrue(ui._project_write_service.create_project(self.path, "Mine"))
            self.pump(5)
            before = self.every_row()["BidTakeoffs"]
            win._undo_service.undo()
            self.pump(5)
            self.assertEqual(len(self.every_row()["BidTakeoffs"]), len(before) - 1)
            self.assertEqual(self.told, [])

    def test_another_bid_opened_after_the_list_was_read_is_saved(self):
        if self.skip_body:
            return
        with self.replaced() as (win, ui):
            self.give_the_number_to_a_new_bid("New")
            self.assertTrue(ui._project_write_service.create_project(self.path, "Mine"))
            self.pump(5)
            for bid in ("B", "A"):
                self.select(ui, bid)
                self.pump(5)
            before = self.every_row()["BidTakeoffs"]
            self.place_a_takeoff(win, ui)
            self.assertEqual(len(self.every_row()["BidTakeoffs"]), len(before) + 1)
            self.assertEqual(self.told, [])

    def assert_window_change_is_refused(self, name):
        self.assert_each_is_refused(
            test_driver_refusals.UncertainSaveOfOtherChangesTests.annotation_window_changes,
            only=name,
            message=_REPLACED_ELSEWHERE,
        )

    def test_a_text_in_the_annotation_window(self):
        self.assert_window_change_is_refused("text in the window")

    def test_a_new_note_in_the_annotation_window(self):
        self.assert_window_change_is_refused("place in the window")

    def test_a_scale_in_the_annotation_window(self):
        self.assert_window_change_is_refused("scale in the window")


if __name__ == "__main__":
    unittest.main()
