import ast
import contextlib
import inspect
import logging
import unittest
from types import SimpleNamespace
from unittest import mock

import pyodbc
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.ai_changeset_write_dtos import (
    AiChangesetCommit,
    AiChangesetUndoPlan,
    AiScaleUndoPlan,
)
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.detached_view_navigation import (
    DetachedViewNavigationSource,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
    DatabaseWriteError,
)
from ost_visualizer.application.services import (
    annotation_write_service,
    project_write_service,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.mdb_writer import MdbWriter
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.handlers import (
    condition_action_handler,
    plan_view_action_handler,
)
from tests.integration.navigation import test_bid_switch_last_page

_DRIVER_TEXT = "held by user RowHolder on machine RowMachine"


def _refusal():
    return pyodbc.Error("HY000", f"[HY000] {_DRIVER_TEXT}")


_OLD = [0.0, 0.0, 10.0, 0.0]
_NEW = [5.0, 5.0, 15.0, 5.0]


class _KeptLog(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


class DriverRefusalTests(unittest.TestCase):
    """Access refuses a write of the open window: told once, nothing changes."""

    window = test_bid_switch_last_page.BidSwitchLastPageTests.window
    setUp = test_bid_switch_last_page.BidSwitchLastPageTests.setUp
    pump = test_bid_switch_last_page.BidSwitchLastPageTests.pump
    open_two_bids = test_bid_switch_last_page.BidSwitchLastPageTests.open_two_bids
    start = test_bid_switch_last_page.BidSwitchLastPageTests.start
    select = test_bid_switch_last_page.BidSwitchLastPageTests.select

    def seed(self, ui):
        self.path = str(self.db_path)
        bid_uid = self.refs["A"].bid_uid
        write = ui._project_write_service

        def condition(name):
            spec = CreateConditionSpec(name=name, condition_type=0, thickness=6.0)
            return str(write.create_condition_result(self.path, bid_uid, spec).value)

        self.slab, self.wall = condition("Slab"), condition("Wall")
        line = InsertTakeoffSpec(self.slab, self.a_pages[0], None, list(_OLD))
        inserted = write.insert_takeoffs_result(self.path, bid_uid, [line])
        self.takeoff = str(inserted.value[0])
        folder = write.create_condition_folder_result(self.path, bid_uid, "Folder")
        self.folder = str(folder.value)
        self.select(ui, "A")

    def shown(self, ui):
        data = ui.project_data
        takeoff = data.get_takeoff(self.takeoff)
        return (
            sorted(
                (uid, item.name, item.folder_uid, item.layer_uid, item.cdn_type_uid)
                for uid, item in data.get_bid_conditions().items()
            ),
            sorted(
                (uid, item.name)
                for uid, item in data.get_bid_condition_folders().items()
            ),
            takeoff and (list(takeoff.position), takeoff.condition_uid),
            takeoff and (takeoff.rotation, takeoff.is_negative),
            self.sidebar_names(ui),
        )

    @staticmethod
    def sidebar_names(ui):
        tree = ui.conditions_sidebar.findChild(QtWidgets.QTreeWidget)
        names = []
        items = QtWidgets.QTreeWidgetItemIterator(tree)
        while items.value():
            item = items.value()
            names.append(tuple(item.text(i) for i in range(tree.columnCount())))
            items += 1
        return names

    @contextlib.contextmanager
    def refused(self, told):
        def box(_parent, _title, text, *_args, **_kwargs):
            told.append(text)
            return QtWidgets.QMessageBox.StandardButton.Ok

        @contextlib.contextmanager
        def refusing(_writer, _path):
            self.reached += 1
            raise _refusal()
            yield

        boxes = QtWidgets.QMessageBox
        yes = boxes.StandardButton.Yes
        with (
            mock.patch.object(boxes, "critical", staticmethod(box)),
            mock.patch.object(boxes, "warning", staticmethod(box)),
            mock.patch.object(boxes, "question", staticmethod(lambda *_a, **_k: yes)),
            mock.patch.object(boxes, "exec", lambda _box: yes),
            mock.patch.object(
                StatusPanel,
                "show_unsaved_change_notice",
                lambda _panel, message, *_a, **_k: told.append(message),
            ),
            mock.patch.object(
                condition_action_handler,
                "confirm_delete_conditions",
                lambda _window, names: [uid for uid, _name in names],
            ),
            mock.patch.object(
                plan_view_action_handler, "resolve_font_definition", lambda font: font
            ),
            mock.patch.object(MdbWriter, "_connection", refusing),
        ):
            yield

    def assert_each_is_told_once(self, kinds, logged_as_error=()):
        if self.skip_body:
            return
        self.open_two_bids()
        kept = _KeptLog()
        root = logging.getLogger()
        root.addHandler(kept)
        self.addCleanup(root.removeHandler, kept)
        with self.window(self.a_uid) as (win, _controller):
            ui = self.start(win)
            self.select(ui, "A")
            self.seed(ui)
            before = self.shown(ui)
            self.assertIsNotNone(before[2])
            told = []
            for name, act in kinds(win, ui, told).items():
                with self.subTest(change=name):
                    told.clear()
                    self.reached = 0
                    kept.lines.clear()
                    history = win._undo_service.can_undo()
                    with self.refused(told):
                        act()
                        self.pump(5)
                    self.assertGreater(self.reached, 0)
                    self.assertEqual(len(told), 1, told)
                    self.assertNotIn(_DRIVER_TEXT, told[0])
                    level = "ERROR" if name in logged_as_error else "WARNING"
                    self.assertTrue(
                        [line for line in kept.lines if line.startswith(level)]
                    )
                    if level == "WARNING":
                        self.assertNotIn(_DRIVER_TEXT, "\n".join(kept.lines))
                    self.assertEqual(self.shown(ui), before)
                    self.assertEqual(win._undo_service.can_undo(), history)

    def test_a_refused_plan_edit_is_told_once(self):
        def kinds(win, _ui, _told):
            plan, page, takeoff = win._plan_view_handler, self.a_pages[0], self.takeoff
            return {
                "place": lambda: plan.on_takeoff_created(self.slab, _NEW, page),
                "move": lambda: plan.on_positions_flushed([(takeoff, _OLD, _NEW)], []),
                "rotate": lambda: plan.on_rotations_flushed([(takeoff, 0.0, 30.0)]),
                "reassign": lambda: plan.on_reassign_condition([takeoff], self.wall),
                "negative": lambda: plan.on_set_negative([takeoff], True),
                "delete": lambda: plan.on_elements_deleted([takeoff]),
                "annotation": lambda: plan.on_annotation_created(
                    "rect", [1.0, 1.0, 5.0, 5.0], page
                ),
            }

        self.assert_each_is_told_once(kinds)

    def test_a_refused_change_in_the_annotation_window_is_told_once(self):
        def kinds(win, ui, told):
            page = self.a_pages[0]
            box = [1.0, 1.0, 5.0, 5.0]
            win._plan_view_handler.on_annotation_created("rect", box, page)
            self.pump()
            win.set_annotation_window_visible(
                visible=True,
                navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
            )
            self.pump()
            window = win._annotation_view_manager.get_window()
            view = window.plan_view
            (key,) = view.find_annotation_keys_by_uid_type(
                {
                    (str(a.uid), "rect")
                    for a in ui.project_data.get_page_annotations(page)
                }
            )
            view.set_selected_uids({key})
            window._on_copy_requested([key])
            window._show_unsaved_change = told.append
            return {
                "place": lambda: window._on_annotation_created("rect", box, page),
                "text": lambda: window._on_text_annotation_created(
                    box, page, {"Text": "Note"}
                ),
                "paste": window._on_paste_requested,
            }

        self.assert_each_is_told_once(kinds)

    def test_a_refused_condition_change_is_told_once(self):
        def kinds(_win, ui, _told):
            handler = ui._condition_handler
            into_folder = {"kind": "folder", "folder_uid": self.folder}
            cut = {**into_folder, "cut": True, "clipboard_revision": 1}
            both = [self.slab, self.wall]
            return {
                "rename": lambda: handler.on_condition_renamed(self.slab, "New"),
                "folder": lambda: handler.on_move_condition_to_folder(
                    self.slab, self.folder
                ),
                "layer": lambda: handler.on_condition_layer_change_requested(both, ""),
                "type": lambda: handler.on_condition_type_change_requested(both, ""),
                "cut and paste": lambda: handler.on_paste_requested(both, cut),
                "copy and paste": lambda: handler.on_paste_requested(both, into_folder),
                "renumber": handler.on_renumber_requested,
                "create a folder": lambda: handler.on_create_folder_requested(""),
                "rename a folder": lambda: handler.on_folder_renamed(
                    self.folder, "New"
                ),
                "delete a folder": lambda: handler.on_folder_delete_requested(
                    [self.folder]
                ),
            }

        self.assert_each_is_told_once(kinds)

    def test_a_refused_save_of_the_condition_window_is_told_once(self):
        def kinds(_win, ui, _told):
            handler = ui._condition_handler

            def in_dialog(open_dialog, act):
                def drive(dialog, _event_bus):
                    self.addCleanup(self.pump)
                    self.assertFalse(act(dialog))

                def run():
                    with mock.patch.object(
                        condition_action_handler, "exec_with_ost_blocking", drive
                    ):
                        open_dialog()

                return run

            def save(dialog):
                dialog._name_edit.setText("New name")
                return dialog._apply_changes()

            def edit():
                handler.on_edit_requested([self.slab])

            return {
                "new condition": in_dialog(handler.on_create_requested, save),
                "edit condition": in_dialog(edit, save),
                "new type": in_dialog(
                    edit, lambda dialog: dialog._create_condition_type("Drywall")
                ),
            }

        self.assert_each_is_told_once(kinds, logged_as_error=("new type",))

    def test_a_refused_ai_change_gets_an_answer(self):
        if self.skip_body:
            return
        self.open_two_bids()
        with self.window(self.a_uid) as (win, _controller):
            ui = self.start(win)
            self.select(ui, "A")
            self.seed(ui)
            write, bid_uid = ui._project_write_service, self.refs["A"].bid_uid
            scale = AiScaleUndoPlan(self.a_pages[0], 0.125, 12.0, ())
            undo = AiChangesetUndoPlan((self.takeoff,), ())
            for act, plan in (
                (write.execute_ai_scale_undo_local, scale),
                (write.execute_ai_changeset_undo_local, undo),
            ):
                with self.subTest(plan=type(plan)):
                    told, self.reached = [], 0
                    before = self.shown(ui)
                    with self.refused(told):
                        answer = act(self.path, bid_uid, plan)
                    self.assertEqual(self.reached, 1)
                    self.assertEqual(
                        answer,
                        AiChangesetCommit(
                            False, message="The database rejected the change."
                        ),
                    )
                    self.assertEqual((told, self.shown(ui)), ([], before))


_RAISING = {"_execute_database_mutation", "_execute_boolean_resource_mutation"}
# These raise what the driver reported; the dialog, handler or queue that calls
# them shows its own message for it.
_TOLD_BY_THE_CALLER = """
_execute_boolean_edit _execute_boolean_resource_mutation _execute_setting_attempt
_finish_batch_layer_delete _queue_plan_geometry _queue_plan_items_delete
_queue_project_write _write_bid_job_status _write_cover_sheet _write_new_bid
_write_new_project delete_bids delete_conditions_result delete_layer
delete_projects duplicate_bid_result duplicate_conditions_result
duplicate_conditions_to_bid insert_default_layer_result insert_layer_result
move_bid_groups queue_page_settings queue_plan_items_paste queue_plan_properties
rename_project save_bid_areas_result save_condition_types_result
save_employees_result save_job_statuses save_page_area save_page_bitonal
save_page_invert save_page_overlay_placement_result save_page_overlay_rect_result
save_page_show_mode save_pay_classes swap_default_layer_sequence
swap_layer_sequence_result update_all_default_layers_show update_all_layers_show
update_default_layer_name update_default_layer_show update_layer_name_result
update_layer_show
"""


class NewEditTests(unittest.TestCase):
    def test_a_new_write_answers_not_saved_or_is_listed_as_told_by_its_caller(self):
        raising = set()
        for module in (project_write_service, annotation_write_service):
            tree = ast.parse(inspect.getsource(module))
            raising |= {
                method.name
                for owner in tree.body
                if isinstance(owner, ast.ClassDef)
                for method in owner.body
                if isinstance(method, ast.FunctionDef)
                and any(
                    isinstance(node, ast.Attribute) and node.attr in _RAISING
                    for node in ast.walk(method)
                )
            }
        self.assertEqual(raising, set(_TOLD_BY_THE_CALLER.split()))


class FailedCommitTests(unittest.TestCase):
    """Only a write that ended before its commit is known not to be stored."""

    def raised(self, *, commit_fails, operation):
        connection = mock.Mock(failed_read=None)
        connection.commit.side_effect = _refusal() if commit_fails else None
        manager = mock.Mock()
        manager.connection = lambda *_args, **_options: contextlib.nullcontext(
            connection
        )
        self.writer = DatabaseProjectWriter(
            manager, DatabaseDescriptorRegistry(), object(), object()
        )
        request = SimpleNamespace(database_id="made.mdb", operation_id="1")
        with self.assertRaises(Exception) as raised:
            self.writer.execute(request, operation)
        connection.rollback.assert_called_once_with()
        self.assertEqual(connection.commit.call_count, int(commit_fails))
        self.assertIsInstance(raised.exception.__cause__, pyodbc.Error)
        return type(raised.exception)

    def refuse(self, _recorder):
        raise _refusal()

    def swallow(self, _recorder):
        with (
            contextlib.suppress(pyodbc.Error),
            MdbWriter._connection(self.writer, "made.mdb"),
        ):
            raise _refusal()

    def test_a_failed_commit_is_told_apart_from_a_refused_write(self):
        for commit_fails, operation, expected in (
            (False, self.refuse, DatabaseWriteError),
            (False, self.swallow, DatabaseWriteError),
            (True, lambda _recorder: True, DatabaseCommitError),
        ):
            with self.subTest(expected=expected, operation=operation):
                self.assertIs(
                    self.raised(commit_fails=commit_fails, operation=operation),
                    expected,
                )


if __name__ == "__main__":
    unittest.main()
