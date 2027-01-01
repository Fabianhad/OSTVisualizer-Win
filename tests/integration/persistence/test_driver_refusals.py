import ast
import contextlib
import inspect
import itertools
import logging
import traceback
import unittest
from functools import partial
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
from ost_visualizer.application.dtos.file_import_args import parse_project_file_args
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
    DatabaseWriteError,
)
from ost_visualizer.application.services import (
    annotation_write_service,
    project_write_service,
)
from ost_visualizer.domain.entities.area import BidArea, BidAreaChangeset
from ost_visualizer.domain.entities.file_state import FileEntry
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.infrastructure.database.connection_wrapper import ConnectionWrapper
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.connection_manager import MdbConnectionManager
from ost_visualizer.infrastructure.mdb.mdb_reader import MdbReader
from ost_visualizer.infrastructure.mdb.mdb_writer import MdbWriter
from ost_visualizer.presentation.components import settings_bar
from ost_visualizer.presentation.components.progress_dialog import ProgressDialog
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.controllers import menu_controller
from ost_visualizer.presentation.dialogs.adjust_images_dialog import (
    ImageAdjustmentSettings,
)
from ost_visualizer.presentation.dialogs.layers_dialog import (
    LayersDialog,
    LayersDialogCallbacks,
)
from ost_visualizer.presentation.dialogs.set_scale_dialog import ScaleSettings
from ost_visualizer.presentation.handlers import (
    condition_action_handler,
    cover_sheet_handler,
    plan_view_action_handler,
)
from tests.helpers.mdb.schema_support import _connect_mdb
from tests.integration.navigation import test_bid_switch_last_page

_DRIVER_TEXT = "held by user RowHolder on machine RowMachine"


def _refusal():
    return pyodbc.Error("HY000", f"[HY000] {_DRIVER_TEXT}")


_UNCERTAIN = (
    "It is not certain that your change was saved, because the database failed at the "
    "last step of saving. The Undo history was cleared. Check the change before you "
    "continue."
)
_UNCERTAIN_WITHOUT_HISTORY = _UNCERTAIN.replace(" The Undo history was cleared.", "")
_UNCERTAIN_EVERYWHERE = _UNCERTAIN.replace(
    "cleared", "cleared here and in other windows"
)
_UNCERTAIN_ELSEWHERE = _UNCERTAIN.replace("cleared", "cleared in other windows")
_NOT_READ_AGAIN = (
    " The data could not be read again, so what is shown may be out of date."
)
_IMPORTED_BID = (
    '<XML_ROOT><Bid UID="757" JobName="Imported"><BidPages>'
    '<BidPage UID="138791" BidUID="757" Name="Sheet" Sequence="1"/>'
    "</BidPages></Bid></XML_ROOT>"
)
_BID_TAKEOFFS, _BID_ANNOTATIONS = 1, 6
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
    def told_in(self, told):
        def box(_parent, _title, text, *_args, **_kwargs):
            told.append(text)
            return QtWidgets.QMessageBox.StandardButton.Ok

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
        ):
            yield

    @contextlib.contextmanager
    def refused(self, told):
        @contextlib.contextmanager
        def refusing(_writer, _path):
            self.reached += 1
            raise _refusal()
            yield

        with (
            self.told_in(told),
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


class UncertainSaveTests(unittest.TestCase):
    """A failed commit is told as uncertain, a refused page scale as not saved, and the
    window shows what the file holds."""

    window = DriverRefusalTests.window
    setUp = DriverRefusalTests.setUp
    pump = DriverRefusalTests.pump
    open_two_bids = DriverRefusalTests.open_two_bids
    start = DriverRefusalTests.start
    select = DriverRefusalTests.select
    seed = DriverRefusalTests.seed
    told_in = DriverRefusalTests.told_in

    @contextlib.contextmanager
    def failing_commit(self, *, stored):
        real_commit = ConnectionWrapper.commit

        def commit(connection):
            self.commits += 1
            if stored:
                real_commit(connection)
            raise _refusal()

        with mock.patch.object(ConnectionWrapper, "commit", commit):
            yield

    @staticmethod
    def values(takeoffs, annotations):
        return (
            {
                str(item.uid): (
                    list(item.position),
                    item.rotation,
                    bool(item.is_negative),
                    str(item.condition_uid),
                )
                for item in takeoffs
            },
            {
                (item.annotation_type, str(item.uid)): (
                    list(item.position),
                    item.properties.get("Text"),
                )
                for item in annotations
            },
        )

    def in_the_file(self):
        connections = MdbConnectionManager()
        try:
            bid = MdbReader(connections).get_bid_data(self.path, self.a_uid)
        finally:
            connections.close()
        return self.values(bid[_BID_TAKEOFFS], bid[_BID_ANNOTATIONS])

    def in_the_window(self, ui):
        data, view = ui.project_data, ui.plan_view
        model = self.values(data.get_all_takeoffs(), data.get_all_annotations())
        plan = self.values(
            view._current_takeoffs.values(), view._current_annotations.values()
        )
        self.assertEqual(plan, model)
        return model

    def place(self, win, ui):
        plan, page, view = win._plan_view_handler, self.a_pages[0], ui.plan_view
        takeoffs, notes = set(view._current_takeoffs), set(view._current_annotations)
        plan.on_text_annotation_created([1.0, 1.0, 5.0, 5.0], page, {"Text": "Note"})
        plan.on_takeoff_created(self.slab, list(_OLD), page)
        self.pump(5)
        (self.takeoff,) = set(view._current_takeoffs) - takeoffs
        (self.note,) = set(view._current_annotations) - notes

    def move(self, win, ui):
        ui.plan_view.get_takeoff(self.takeoff).position = list(_NEW)
        win._plan_view_handler.on_positions_flushed(
            [(self.takeoff, list(_OLD), list(_NEW))], []
        )

    def edits(self, win, ui):
        plan, page, view = win._plan_view_handler, self.a_pages[0], ui.plan_view

        def text():
            item = view.get_annotation(self.note)
            old, new = {"Text": "Note"}, {"Text": "New note"}
            item.properties.update(new)
            plan.on_annotation_text_properties_flushed([(item.uid, "text", old, new)])

        def paste():
            plan.on_copy_requested([self.takeoff])
            plan.on_paste_requested()

        return {
            "move": lambda: self.move(win, ui),
            "rotate": lambda: plan.on_rotations_flushed([(self.takeoff, 0.0, 30.0)]),
            "negative": lambda: plan.on_set_negative([self.takeoff], True),
            "reassign": lambda: plan.on_reassign_condition([self.takeoff], self.wall),
            "place": lambda: plan.on_takeoff_created(self.slab, list(_NEW), page),
            "paste": paste,
            "delete": lambda: plan.on_elements_deleted([self.takeoff]),
            "delete a note": lambda: plan.on_elements_deleted([self.note]),
            "delete both": lambda: plan.on_elements_deleted([self.takeoff, self.note]),
            "new note": lambda: plan.on_annotation_created(
                "rect", [1.0, 1.0, 5.0, 5.0], page
            ),
            "text": text,
            "undo": win._undo_service.undo,
            "redo": win._undo_service.redo,
        }

    def assert_told_and_shown_as_the_file_holds_it(self, *, stored):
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
            undo, view, told = win._undo_service, ui.plan_view, []
            for name, act in self.edits(win, ui).items():
                with self.subTest(change=name), self.told_in(told):
                    self.place(win, ui)
                    if name in {"undo", "redo"}:
                        self.move(win, ui)
                    if name == "redo":
                        undo.undo()
                    before = self.in_the_file()
                    self.assertEqual(self.in_the_window(ui), before)
                    told.clear()
                    kept.lines.clear()
                    self.commits = 0
                    with self.failing_commit(stored=stored):
                        act()
                        self.pump(5)
                    self.assertGreater(self.commits, 0)
                    self.assertEqual(told, [_UNCERTAIN])
                    log = "\n".join(kept.lines)
                    self.assertNotIn(_DRIVER_TEXT, log)
                    self.assertNotIn("ERROR", log)
                    held = self.in_the_file()
                    self.assertEqual(held != before, stored)
                    self.assertEqual(self.in_the_window(ui), held)
                    self.assertFalse(undo.can_undo() or undo.can_redo())
                    self.assertLessEqual(
                        set(view.get_selected_uids()),
                        {*view._current_takeoffs, *view._current_annotations},
                    )

    def test_a_change_that_was_stored_is_shown_after_the_failed_commit(self):
        self.assert_told_and_shown_as_the_file_holds_it(stored=True)

    def test_a_change_that_was_not_stored_is_gone_after_the_failed_commit(self):
        self.assert_told_and_shown_as_the_file_holds_it(stored=False)

    def test_an_edit_at_a_page_scale_that_cannot_be_used_goes_back_and_is_told(self):
        if self.skip_body:
            return
        self.open_two_bids()
        with self.window(self.a_uid) as (win, _controller):
            ui = self.start(win)
            self.select(ui, "A")
            self.seed(ui)
            told = []
            with self.told_in(told):
                self.place(win, ui)
            plan, page, view = win._plan_view_handler, self.a_pages[0], ui.plan_view
            moved = (self.takeoff, list(_OLD), list(_NEW))
            corner = [2.0, 2.0, 6.0, 6.0]
            text = view.get_annotation(self.note)
            note = (text.uid, "text", [1.0, 1.0, 5.0, 5.0], corner)

            def move(takeoffs, notes):
                for uid, _old, new in takeoffs:
                    view.get_takeoff(uid).position = list(new)
                for *_note, new in notes:
                    text.position = list(new)
                plan.on_positions_flushed(takeoffs, notes)

            before = self.in_the_window(ui)
            with contextlib.closing(_connect_mdb(self.path)) as connection:
                connection.cursor().execute("UPDATE [BidPages] SET [ScaleFactor2]=0")
                connection.commit()
            for name, act in {
                "move": lambda: move([moved], []),
                "move a note": lambda: move([], [note]),
                "move both": lambda: move([moved], [note]),
                "place": lambda: plan.on_takeoff_created(self.slab, list(_NEW), page),
            }.items():
                with self.subTest(change=name), self.told_in(told):
                    told.clear()
                    act()
                    self.pump(5)
                    self.assertEqual(len(told), 1, told)
                    self.assertEqual(self.in_the_window(ui), before)


class UncertainSaveOfOtherChangesTests(unittest.TestCase):
    """Pages, layers, conditions, bids and the annotation window answer a failed commit
    as a plan edit does: told once, and the window shows what the file holds."""

    window = DriverRefusalTests.window
    setUp = DriverRefusalTests.setUp
    pump = DriverRefusalTests.pump
    open_two_bids = DriverRefusalTests.open_two_bids
    start = DriverRefusalTests.start
    select = DriverRefusalTests.select
    seed = DriverRefusalTests.seed
    told_in = DriverRefusalTests.told_in
    failing_commit = UncertainSaveTests.failing_commit

    @staticmethod
    def values(conditions, folders, pages, layers, entry, notes, areas, types):
        def named(items):
            return sorted((str(item.uid), item.name) for item in items)

        return {
            "conditions": sorted(
                (
                    str(item.uid),
                    item.name,
                    item.folder_uid,
                    item.layer_uid,
                    item.cdn_type_uid,
                    item.ref_no,
                )
                for item in conditions
            ),
            "folders": named(folders),
            "pages": sorted(
                (
                    str(uid),
                    item.name,
                    item.scale_factor1,
                    item.scale_factor2,
                    item.rotation,
                    bool(item.invert),
                    item.image_show_mode,
                    item.overlay_image_path or "",
                )
                for uid, item in pages.items()
            ),
            "layers": sorted(
                (str(item.uid), item.name, bool(item.show), item.sequence)
                for item in layers
            ),
            "areas": named(areas),
            "condition types": named(types),
            "projects": sorted(
                (
                    str(uid),
                    project.name,
                    sorted(
                        (str(bid.uid), bid.name, bid.status_uid) for bid in project.bids
                    ),
                )
                for uid, project in entry.bid_projects.items()
            ),
            "bids without a project": sorted(
                (str(bid.uid), bid.name, bid.status_uid) for bid in entry.orphan_bids
            ),
            "notes": sorted(
                (
                    item.annotation_type,
                    str(item.uid),
                    list(item.position),
                    item.properties.get("Text"),
                )
                for item in notes
            ),
        }

    def in_the_file(self, ui):
        connections = MdbConnectionManager()
        try:
            reader = MdbReader(connections)
            bid = reader.get_bid_data(self.path, self.a_uid)
            hierarchy = reader.parse_file(self.path)[0]
        finally:
            connections.close()
        return self.values(
            bid[0].values(),
            bid[7].values(),
            bid[3],
            ui._project_read_service.read_bid_layers(self.path, self.a_uid),
            hierarchy,
            bid[_BID_ANNOTATIONS],
            ui._project_read_service.get_bid_areas_to_edit(self.path, self.a_uid),
            ui._project_read_service.read_cdn_types(self.path).values(),
        )

    def in_the_window(self, ui):
        data = ui.project_data
        (entry,) = data.get_hierarchy().loaded_files
        return self.values(
            data.get_bid_conditions().values(),
            data.get_bid_condition_folders().values(),
            {page.uid: page for page in data.get_all_pages()},
            ui._sidebar.bid_layers_sidebar._layers,
            entry,
            data.get_all_annotations(),
            data.get_bid_area_snapshot(),
            data.get_cdn_types().values(),
        )

    def assert_each_is_told_and_reloaded(self, kinds, *, stored, message=_UNCERTAIN):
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
            undo, told = win._undo_service, []
            with self.told_in(told):
                for name, act in kinds(win, ui, told).items():
                    with self.subTest(change=name):
                        win._plan_view_handler.on_takeoff_created(
                            self.slab, list(_NEW), ui.plan_view.current_page_uid
                        )
                        self.pump(5)
                        self.assertIs(undo.can_undo(), True)
                        before = self.in_the_file(ui)
                        self.assertEqual(self.in_the_window(ui), before)
                        told.clear()
                        kept.lines.clear()
                        self.commits = 0
                        with self.failing_commit(stored=stored):
                            act()
                            self.pump(5)
                        self.assertGreater(self.commits, 0)
                        self.assertEqual(told, [message])
                        log = "\n".join(kept.lines)
                        self.assertNotIn(_DRIVER_TEXT, log)
                        self.assertNotIn("ERROR", log)
                        held = self.in_the_file(ui)
                        self.assertEqual(held != before, stored)
                        self.assertEqual(self.in_the_window(ui), held)
                        self.assertIs(undo.can_undo(), False)

    def pages_and_layers(self, _win, ui, _told):
        page = self.a_pages[0]
        bar = ui._sidebar.bid_layers_sidebar

        def added(name):
            ui._on_layer_added(name, 1)
            self.pump(5)
            (uid,) = [layer.uid for layer in bar._layers if layer.name == name]
            return uid

        rename, delete, both = added("Rename"), added("Delete"), added("Both")
        return {
            "page scale": lambda: ui._on_page_scale_changed(
                self.path, page, 0.25, 12.0
            ),
            "rotate": ui.rotate_image_right,
            "overlay": lambda: ui._save_page_overlay_image(self.path, page, "C:/o.png"),
            "add a layer": lambda: ui._on_layer_added("New", 1),
            "rename a layer": lambda: ui._on_layer_renamed(rename, "Other"),
            "delete a layer": lambda: ui._on_layer_deleted(delete),
            "delete layers": lambda: ui._on_layers_deleted([both]),
            "delete a page": ui.delete_current_page,
        }

    def condition_changes(self, _win, ui, _told):
        handler = ui._condition_handler
        both = [self.slab, self.wall]
        layer = ui._sidebar.bid_layers_sidebar._layers[-1].uid
        spare = ui._project_write_service.create_condition_folder_result(
            self.path, self.a_uid, "Spare"
        )
        self.pump(5)
        into_folder = {"kind": "folder", "folder_uid": self.folder}
        return {
            "rename": lambda: handler.on_condition_renamed(self.slab, "New"),
            "into a folder": lambda: handler.on_move_condition_to_folder(
                self.slab, self.folder
            ),
            "layer": lambda: handler.on_condition_layer_change_requested(both, layer),
            "copy and paste": lambda: handler.on_paste_requested(both, into_folder),
            "duplicate": lambda: handler.on_duplicate_requested([self.wall]),
            "create a folder": lambda: handler.on_create_folder_requested(""),
            "rename a folder": lambda: handler.on_folder_renamed(self.folder, "Other"),
            "delete a condition": lambda: handler.on_delete_requested([self.wall]),
            "delete a folder": lambda: handler.on_folder_delete_requested(
                [str(spare.value)]
            ),
        }

    def bid_and_project_changes(self, win, ui, _told):
        def run_worker(dialog):
            dialog._start()
            self.assertIs(dialog._thread.wait(60_000), True)
            self.pump(5)

        self.enterContext(mock.patch.object(ProgressDialog, "exec", run_worker))
        handler, other = win.handlers.delete, self.refs["B"]
        write = ui._project_write_service
        project, empty = (
            str(write.create_project(self.path, name)) for name in ("First", "Empty")
        )
        self.pump(5)
        spare = BidRef(self.path, write.duplicate_bid(self.path, other.bid_uid))
        handler.delete_bids([spare])
        self.pump(5)
        names = [{"uid": name, "name": name} for name in ("Open", "Won")]
        status = write.save_job_statuses(self.path, {"new": names}).value["Won"]
        self.pump(5)
        return {
            "rename a project": lambda: handler.rename_project(
                project, "Other", self.path
            ),
            "job status": lambda: handler.update_bid_job_status(other, status),
            "move a bid": lambda: handler.move_bids([other], project),
            "duplicate a bid": lambda: handler.duplicate_bid(other),
            "delete a project": lambda: handler.delete_projects(self.path, [empty]),
            "paste a bid": lambda: handler.paste_bids([other], project, False),
            "delete a bid": lambda: handler.delete_bids([other]),
            "delete a bid for good": lambda: handler.delete_bids([spare]),
        }

    def annotation_window_changes(self, win, ui, told):
        page = self.a_pages[0]
        win._plan_view_handler.on_text_annotation_created(
            [1.0, 1.0, 5.0, 5.0], page, {"Text": "Note"}
        )
        self.pump()
        win.set_annotation_window_visible(
            visible=True,
            navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
        )
        self.pump()
        window = win._annotation_view_manager.get_window()
        window._show_unsaved_change = told.append
        (note,) = ui.project_data.get_page_annotations(page)
        old, new = {"Text": "Note"}, {"Text": "New"}
        return {
            "text in the window": lambda: window._on_annotation_text_properties_flushed(
                [(note.uid, "text", old, new)]
            ),
            "place in the window": lambda: window._on_annotation_created(
                "rect", [1.0, 1.0, 5.0, 5.0], page
            ),
            "scale in the window": lambda: (
                win._annotation_view_manager._on_window_scale_changed(page, 0.25, 12.0)
            ),
        }

    def page_window_changes(self, _win, ui, _told):
        ref, page = self.refs["A"], self.a_pages[0]

        def closes(save, *values):
            def act():
                # The answer closes the window: it no longer shows what is stored.
                owner = ui.project_data.get_page(page)
                self.assertIs(save(ref, page, owner, *values), True)

            return act

        def rename(ref, page, owner):
            return ui._save_page_name(ref, page, owner, {page: owner}, page, "Other")

        adjusted = ImageAdjustmentSettings(
            90, False, False, True, False, apply_to_all_pages=True
        )
        return {
            "scale of one page": closes(
                ui._save_scale_settings, ScaleSettings(0.25, 12.0, False)
            ),
            "scale of every page": closes(
                ui._save_scale_settings, ScaleSettings(0.5, 12.0, True)
            ),
            "image adjustments": closes(ui._save_image_adjustments, adjusted),
            "page name": closes(rename),
        }

    def delayed_changes(self, _win, ui, _told):
        def saved(change, *values):
            def act():
                change(*values)
                ui.flush_deferred_for_file(self.path)

            return act

        ui._on_layer_added("Shown", 1)
        self.pump(5)
        (layer,) = [
            item.uid
            for item in ui._sidebar.bid_layers_sidebar._layers
            if item.name == "Shown"
        ]
        return {
            "invert": saved(ui.toggle_page_invert, True),
            "image shown": saved(ui._on_overlay_display_mode_requested, 1),
            "layer shown": saved(ui.update_layer_visibility_deferred, layer, False),
            "all layers shown": saved(ui.update_all_layers_visibility_deferred, False),
        }

    def list_changes(self, _win, ui, told):
        ref, bar = self.refs["A"], ui._sidebar.bid_layers_sidebar
        handler, write = ui._condition_handler, ui._project_write_service
        for name in ("First", "Second"):
            ui._on_layer_added(name, 1)
            self.pump(5)

        def layer(name):
            (uid,) = [item.uid for item in bar._layers if item.name == name]
            return uid

        def refused(save, *values):
            def act():
                # The window of the list shows this text itself and stays open.
                with self.assertRaises(RuntimeError) as uncertain:
                    save(*values)
                told.append(str(uncertain.exception))

            return act

        def move():
            bar.set_pending_selection(bar._layers[0].uid)
            ui._on_layer_moved(bar._layers[0].uid, 1)

        in_window = handler._layer_dialog_callbacks(ref, write)
        first, second = layer("First"), layer("Second")
        areas = BidAreaChangeset([BidArea("new", self.a_uid, "", "East", 1)], [], [])
        kind = {"new": [{"uid": "new", "name": "Drywall"}]}
        added = write.save_condition_types(self.path, {"new": [{"uid": "x"}]})["x"]
        self.pump(5)
        return {
            "bid areas": refused(ui._save_bid_areas_from_dialog, ref, areas),
            "move a layer": move,
            "move a layer in the window": refused(
                in_window["layer_move_fn"], first, second
            ),
            "add a layer in the window": refused(
                in_window["layer_insert_fn"], "Third", 1
            ),
            "rename a layer in the window": refused(
                in_window["layer_update_name_fn"], first, "Other"
            ),
            "delete layers in the window": refused(
                in_window["layer_delete_many_fn"], [second]
            ),
            "add a type in the window": refused(
                handler._save_condition_types_from_dialog, ref, write, kind
            ),
            "delete a type in the window": refused(
                handler._delete_condition_types_from_dialog, ref, write, [added]
            ),
        }

    def more_condition_changes(self, _win, ui, _told):
        handler, write = ui._condition_handler, ui._project_write_service
        kind = write.save_condition_types(
            self.path, {"new": [{"uid": "x", "name": "Drywall"}]}
        )["x"]
        write.delete_conditions_result(self.path, self.a_uid, [self.slab])
        self.pump(5)
        self.slab = self.wall
        return {
            "renumber": handler.on_renumber_requested,
            "condition type": lambda: handler.on_condition_type_change_requested(
                [self.wall], kind
            ),
        }

    def new_bids_and_cover_sheet_changes(self, win, _ui, _told):
        menu, sheet = win.menu_controller, win.handlers.cover_sheet

        def accepted(module, open_window):
            def drive(dialog, _event_bus):
                dialog.edit_project_name.setText("Typed")
                dialog.accept()
                # An open window would create or save the same once more.
                self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)

            def act():
                with mock.patch.object(module, "exec_with_ost_blocking", drive):
                    open_window()

            return act

        return {
            "new bid": accepted(
                menu_controller, lambda: menu.new_project_at(self.path, None)
            ),
            "new project": lambda: menu.new_folder_in(self.path),
            "cover sheet": accepted(cover_sheet_handler, sheet.open_cover_sheet),
            "add a page": sheet.add_blank_page_from_takeoff_tab,
        }

    def test_new_bids_and_cover_sheet_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(
            self.new_bids_and_cover_sheet_changes, stored=True
        )

    def test_new_bids_and_cover_sheet_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(
            self.new_bids_and_cover_sheet_changes, stored=False
        )

    def test_delayed_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(self.delayed_changes, stored=True)

    def test_delayed_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(self.delayed_changes, stored=False)

    def test_page_window_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(self.page_window_changes, stored=True)

    def test_page_window_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(self.page_window_changes, stored=False)

    def test_list_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(self.list_changes, stored=True)

    def test_list_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(self.list_changes, stored=False)

    def test_more_condition_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(self.more_condition_changes, stored=True)

    def test_more_condition_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(self.more_condition_changes, stored=False)

    def condition_window_changes(self, _win, ui, _told):
        handler = ui._condition_handler

        def in_dialog(open_dialog, act):
            def drive(dialog, _event_bus):
                self.assertFalse(act(dialog))

            def run():
                with mock.patch.object(
                    condition_action_handler, "exec_with_ost_blocking", drive
                ):
                    open_dialog()

            return run

        def save(name):
            def act(dialog):
                dialog._name_edit.setText(name)
                return dialog._apply_changes()

            return act

        def edit():
            handler.on_edit_requested([self.slab])

        return {
            "new condition": in_dialog(handler.on_create_requested, save("Roof")),
            "edit condition": in_dialog(edit, save("Floor")),
        }

    def test_condition_window_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(
            self.condition_window_changes, stored=True
        )

    def test_condition_window_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(
            self.condition_window_changes, stored=False
        )

    def test_page_and_layer_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(self.pages_and_layers, stored=True)

    def test_page_and_layer_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(self.pages_and_layers, stored=False)

    def test_condition_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(self.condition_changes, stored=True)

    def test_condition_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(self.condition_changes, stored=False)

    def test_bid_and_project_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(self.bid_and_project_changes, stored=True)

    def test_bid_and_project_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(
            self.bid_and_project_changes, stored=False
        )

    def test_annotation_window_changes_that_were_stored(self):
        self.assert_each_is_told_and_reloaded(
            self.annotation_window_changes,
            stored=True,
            message=_UNCERTAIN_ELSEWHERE,
        )

    def test_annotation_window_changes_that_were_not_stored(self):
        self.assert_each_is_told_and_reloaded(
            self.annotation_window_changes,
            stored=False,
            message=_UNCERTAIN_ELSEWHERE,
        )


_RAISING = {
    "_execute_database_mutation",
    "_execute_boolean_resource_mutation",
    "_execute_resource_mutation",
}
# These raise what the driver reported; the dialog, handler or queue that calls
# them shows its own message for it.
_TOLD_BY_THE_CALLER = """
_execute_boolean_edit _execute_boolean_resource_mutation
_execute_resource_mutation _execute_setting_attempt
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


class UncertainSaveOfImportsAndTheLayersWindowTests(unittest.TestCase):
    """An import, the Layers window and the first save after opening a file answer a
    failed commit as every other change does."""

    base = UncertainSaveOfOtherChangesTests
    window, setUp, pump = base.window, base.setUp, base.pump
    open_two_bids, start, select = base.open_two_bids, base.start, base.select
    seed, told_in, failing_commit = base.seed, base.told_in, base.failing_commit
    values = staticmethod(base.values)
    in_the_file, in_the_window = base.in_the_file, base.in_the_window

    @contextlib.contextmanager
    def opened(self, *, seeded=True):
        self.open_two_bids()
        self.path = str(self.db_path)
        self.told = []
        self.kept = _KeptLog()
        root = logging.getLogger()
        root.addHandler(self.kept)
        self.addCleanup(root.removeHandler, self.kept)
        with self.window(self.a_uid) as (win, _controller):
            ui = self.start(win)
            self.select(ui, "A")
            if seeded:
                self.seed(ui)
            with self.told_in(self.told):
                yield win, ui

    @contextlib.contextmanager
    def told_as_uncertain(self, ui, *, stored=True):
        before = self.in_the_file(ui)
        self.told.clear()
        self.kept.lines.clear()
        self.commits = 0
        with self.failing_commit(stored=stored):
            yield
            self.pump(5)
        self.assertGreater(self.commits, 0, (self.told, self.kept.lines))
        self.assertEqual(len(self.told), 1, self.told)
        self.assertIn("It is not certain that your change was saved", self.told[0])
        log = "\n".join(self.kept.lines)
        self.assertNotIn(_DRIVER_TEXT, log)
        held = self.in_the_file(ui)
        self.assertEqual(held != before, stored)
        self.assertEqual(self.in_the_window(ui), held)

    def layers_window(self, act):
        if self.skip_body:
            return
        with self.opened() as (win, ui):
            for name in ("One", "Two"):
                ui._on_layer_added(name, 1)
            self.pump(5)
            write, read = ui._project_write_service, ui._project_read_service
            callbacks = ui._condition_handler._layer_dialog_callbacks(
                self.refs["A"], write
            )

            def layers():
                return read.read_bid_layers(self.path, self.a_uid)

            dialog = LayersDialog(
                win.icon_provider,
                win._workspace_state_model,
                layers=layers(),
                callbacks=LayersDialogCallbacks(
                    reload_fn=layers,
                    insert_fn=callbacks["layer_insert_fn"],
                    update_name_fn=callbacks["layer_update_name_fn"],
                    move_fn=callbacks["layer_move_fn"],
                ),
            )
            self.addCleanup(dialog.deleteLater)
            with self.told_as_uncertain(ui):
                act(dialog, [layer.name for layer in dialog._layers])

    def test_the_layers_window_says_a_new_layer_is_uncertain(self):
        def add(dialog, _names):
            dialog._on_new()
            dialog._pending_new_item.setText(2, "New")

        self.layers_window(add)

    def test_the_layers_window_says_a_new_name_is_uncertain(self):
        self.layers_window(
            lambda dialog, names: dialog.tree.topLevelItem(names.index("Two")).setText(
                2, "Other"
            )
        )

    def test_the_layers_window_says_a_move_is_uncertain(self):
        def move(dialog, names):
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(names.index("One")))
            dialog._move_selected(1)

        self.layers_window(move)

    def areas_window_of_the_settings_bar(self, *, stored):
        if self.skip_body:
            return
        driven = []

        def add_an_area(dialog, _event_bus):
            dialog._on_new()
            dialog.tree.currentItem().setText(0, "East")
            dialog._save_controller.cancel()
            driven.append(dialog._live_save())
            return QtWidgets.QDialog.DialogCode.Rejected

        with (
            self.opened() as (_win, ui),
            self.told_as_uncertain(ui, stored=stored),
            mock.patch.object(settings_bar, "exec_with_ost_blocking", add_an_area),
        ):
            ui._settings_bar._on_area_browse()
        self.assertEqual(driven, [False])

    def test_the_areas_window_of_the_settings_bar_says_a_stored_area_is_uncertain(self):
        self.areas_window_of_the_settings_bar(stored=True)

    def test_the_areas_window_of_the_settings_bar_says_a_lost_area_is_uncertain(self):
        self.areas_window_of_the_settings_bar(stored=False)

    def run_import(self, act):
        if self.skip_body:
            return

        def run_worker(dialog):
            dialog._start()
            self.assertIs(dialog._thread.wait(60_000), True)
            self.pump(5)
            return QtWidgets.QDialog.DialogCode.Accepted

        with (
            self.opened() as (win, ui),
            mock.patch.object(ProgressDialog, "exec", run_worker),
        ):
            source = self.home / "in.ost"
            source.write_text(_IMPORTED_BID, encoding="utf-8")
            for stored in (False, True):
                with (
                    self.subTest(stored=stored),
                    self.told_as_uncertain(ui, stored=stored),
                ):
                    act(win, str(source))

    def test_an_import_whose_commit_failed_is_uncertain(self):
        def from_the_menu(win, source):
            handler = win.handlers.import_
            handler._run_project_import(
                "OST",
                "ost",
                handler._import_service.import_ost,
                self.path,
                None,
                source,
            )

        self.run_import(from_the_menu)

    def test_a_file_given_at_the_start_whose_commit_failed_is_uncertain(self):
        def at_the_start(win, source):
            use_case = win._import_project_files_from_args
            use_case._file_state_model = SimpleNamespace(
                file_entries=[FileEntry(self.path, is_checked=True)]
            )
            win._pending_project_file_args.append(parse_project_file_args([source]))
            win._run_pending_project_file_imports()

        self.run_import(at_the_start)

    def test_the_first_save_after_opening_a_database_is_shown_when_stored(self):
        if self.skip_body:
            return
        with self.opened(seeded=False) as (win, ui), self.told_as_uncertain(ui):
            win.menu_controller.new_folder_in(self.path)


class UncertainSaveWithOtherWindowsTests(unittest.TestCase):
    """An uncertain save in any window clears the Undo list of every window that can
    hold a step of it, and one message says so."""

    base = UncertainSaveOfOtherChangesTests
    window, setUp, pump = base.window, base.setUp, base.pump
    open_two_bids, start, select = base.open_two_bids, base.start, base.select
    seed, told_in, failing_commit = base.seed, base.told_in, base.failing_commit

    @contextlib.contextmanager
    def windows(self):
        self.open_two_bids()
        self.told = []
        self.commits = 0
        with self.window(self.a_uid) as (win, _controller):
            ui = self.start(win)
            self.select(ui, "A")
            self.seed(ui)
            toggle = DetachedViewNavigationSource.WINDOW_TOGGLE
            win.set_annotation_window_visible(visible=True, navigation_source=toggle)
            win.set_view_window_visible(visible=True, navigation_source=toggle)
            self.pump()
            self.managers = (win._annotation_view_manager, win._view_window_manager)
            for manager in self.managers:
                manager.get_window()._show_unsaved_change = self.told.append
            with self.told_in(self.told):
                yield win, ui

    def histories(self, win):
        return (
            win._undo_service,
            *(manager._window_undo_service for manager in self.managers),
        )

    def add_steps(self, win, filled=(True, True, True)):
        for history, wanted in zip(self.histories(win), filled, strict=True):
            history.clear()
            if wanted:
                history.push_local(lambda: True, lambda: True)
        self.assertEqual(self.steps(win), filled)
        self.told.clear()

    def steps(self, win):
        return tuple(history.can_undo() for history in self.histories(win))

    def place_in_the_main_window(self, win, ui):
        win._plan_view_handler.on_takeoff_created(
            self.slab, list(_NEW), ui.plan_view.current_page_uid
        )

    def place_in(self, manager):
        manager.get_window()._on_annotation_created(
            "rect", [1.0, 1.0, 5.0, 5.0], self.a_pages[0]
        )

    def edits(self, win, ui):
        return (
            lambda: self.place_in_the_main_window(win, ui),
            partial(self.place_in, self.managers[0]),
        )

    def test_every_window_loses_its_steps_and_one_message_says_so(self):
        if self.skip_body:
            return
        with self.windows() as (win, ui):
            for edited, act in enumerate(self.edits(win, ui)):
                for filled in itertools.product((True, False), repeat=3):
                    here = filled[edited]
                    elsewhere = any(
                        value for at, value in enumerate(filled) if at != edited
                    )
                    message = {
                        (True, True): _UNCERTAIN_EVERYWHERE,
                        (True, False): _UNCERTAIN,
                        (False, True): _UNCERTAIN_ELSEWHERE,
                        (False, False): _UNCERTAIN_WITHOUT_HISTORY,
                    }[here, elsewhere]
                    with self.subTest(edited=edited, filled=filled):
                        self.add_steps(win, filled)
                        with self.failing_commit(stored=True):
                            act()
                            self.pump(5)
                        self.assertEqual(self.told, [message])
                        self.assertEqual(self.steps(win), (False, False, False))

    def test_windows_that_show_another_bid_lose_their_steps_too(self):
        if self.skip_body:
            return
        with self.windows() as (win, ui):
            self.select(ui, "B")
            self.assertEqual(
                [manager.get_active_view().bid_ref for manager in self.managers],
                [self.refs["A"]] * 2,
            )
            self.add_steps(win)
            with self.failing_commit(stored=True):
                win.menu_controller.new_folder_in(self.path)
                self.pump(5)
            self.assertEqual(self.told, [_UNCERTAIN_EVERYWHERE])
            self.assertEqual(self.steps(win), (False, False, False))

    def test_a_main_window_with_another_database_keeps_its_steps(self):
        if self.skip_body:
            return
        with self.windows() as (win, _ui):
            win._undo_service.set_active_bid(BidRef("other.mdb", "1"))
            self.add_steps(win)
            with self.failing_commit(stored=True):
                self.place_in(self.managers[0])
                self.pump(5)
            self.assertEqual(self.told, [_UNCERTAIN_EVERYWHERE])
            self.assertEqual(self.steps(win), (True, False, False))

    def test_a_closed_window_is_not_named(self):
        if self.skip_body:
            return
        with self.windows() as (win, ui):
            self.add_steps(win)
            for manager in self.managers:
                manager.close_view()
            self.pump()
            self.told.clear()
            with self.failing_commit(stored=True):
                self.place_in_the_main_window(win, ui)
                self.pump(5)
            self.assertEqual(self.told, [_UNCERTAIN])

    def test_data_that_cannot_be_read_again_are_named_in_the_same_message(self):
        if self.skip_body:
            return
        with self.windows() as (win, ui):
            for act in self.edits(win, ui):
                with self.subTest(act=act):
                    self.add_steps(win)
                    with (
                        self.failing_commit(stored=False),
                        mock.patch.object(
                            ui._project_write_service,
                            "_reload_database",
                            return_value=False,
                        ) as reload,
                    ):
                        act()
                        self.pump(5)
                    reload.assert_called_once_with(self.path)
                    self.assertEqual(
                        self.told, [_UNCERTAIN_EVERYWHERE + _NOT_READ_AGAIN]
                    )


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
        request = SimpleNamespace(
            database_id="made.mdb",
            operation_id="1",
            known_entries=(),
            listed_in=None,
        )
        with self.assertRaises(Exception) as raised:
            self.writer.execute(request, operation)
        connection.rollback.assert_called_once_with()
        self.assertEqual(connection.commit.call_count, int(commit_fails))
        self.assertEqual(
            manager.discard_database.call_args_list,
            [mock.call("made.mdb")] if commit_fails else [],
        )
        error = raised.exception
        self.assertEqual(isinstance(error.__cause__, pyodbc.Error), not commit_fails)
        if commit_fails:
            self.assertEqual(str(error), "HY000")
            self.assertNotIn(_DRIVER_TEXT, "".join(traceback.format_exception(error)))
        return type(error)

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

    def test_a_connection_that_cannot_be_closed_does_not_hide_the_failed_commit(self):
        for close_error in (
            _refusal(),
            ExceptionGroup("closing", [_refusal()]),
            RuntimeError(_DRIVER_TEXT),
        ):
            with (
                self.subTest(close_error=type(close_error).__name__),
                mock.patch.object(
                    MdbConnectionManager, "close_database", side_effect=close_error
                ) as close,
                self.assertLogs(level="WARNING") as logs,
            ):
                MdbConnectionManager().discard_database("made.mdb")
                close.assert_called_once_with("made.mdb")
                self.assertNotIn(_DRIVER_TEXT, "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
