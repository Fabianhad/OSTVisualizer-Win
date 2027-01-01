"""Two people change the names of condition types and layers in one Access file.
The colleague is a second process that writes to the generated file while a list is
open in the real window."""

import contextlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest

from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.presentation.dialogs.condition_types_dialog import (
    ConditionTypesDialog,
)
from ost_visualizer.presentation.dialogs.layers_dialog import LayersDialog
from ost_visualizer.presentation.handlers import condition_action_handler
from tests.helpers.child_environment import isolated_child_environment
from tests.helpers.mdb.schema_support import _connect_mdb
from tests.integration.navigation import test_bid_switch_last_page
from tests.paths import REPO_ROOT

COLLEAGUE = """
import json, sys
from contextlib import closing
from tests.helpers.mdb.schema_support import _connect_mdb
with closing(_connect_mdb(sys.argv[1])) as connection:
    connection.cursor().execute(sys.argv[2], *json.loads(sys.argv[3]))
    connection.commit()
"""
COLLEAGUE_WHO_IS_STILL_SAVING = """
import sys, time
from contextlib import closing
from tests.helpers.mdb.schema_support import _connect_mdb
with closing(_connect_mdb(sys.argv[1])) as connection:
    connection.cursor().execute(sys.argv[2], sys.argv[3], sys.argv[4])
    print("held", flush=True)
    time.sleep(0.5)
    connection.commit()
"""
RENAME = {
    "types": "UPDATE [CdnTypes] SET [Name] = ? WHERE [Name] = ?",
    "layers": "UPDATE [BidLayers] SET [Name] = ? WHERE [Name] = ?",
    "default layers": "UPDATE [BidLayers] SET [Name] = ? WHERE [Name] = ?",
}
ADD = {
    "types": "INSERT INTO [CdnTypes] ([Name]) VALUES (?)",
    "layers": (
        "INSERT INTO [BidLayers] ([Name], [Sequence], [BidUID], [Show], [IsTemplate], "
        "[IsLocked]) VALUES (?, 9, ?, -1, 0, 0)"
    ),
    "default layers": (
        "INSERT INTO [BidLayers] ([Name], [Sequence], [Show], [IsTemplate], "
        "[IsLocked]) VALUES (?, 9, -1, -1, -1)"
    ),
}
ROWS = {
    "types": "SELECT [UID], [Name] FROM [CdnTypes] ORDER BY [UID]",
    "layers": "SELECT [UID], [Name] FROM [BidLayers] ORDER BY [UID]",
    "default layers": "SELECT [UID], [Name] FROM [BidLayers] ORDER BY [UID]",
}
PLACES = {
    "condition types window": "types",
    "condition types in Edit Condition": "types",
    "condition types in New Condition": "types",
    "default layers window": "default layers",
    "layers in Edit Condition": "layers",
    "layers in New Condition": "layers",
    "layers panel": "layers",
}


class _ShownList:
    """The list of one window or of the panel, used like a person does."""

    def __init__(self, owner):
        self.owner = owner
        self.column = {ConditionTypesDialog: 0, LayersDialog: 2}.get(type(owner), 1)

    @property
    def tree(self):
        return self.owner._table if self.column == 1 else self.owner.tree

    def items(self):
        return [
            self.tree.topLevelItem(row) for row in range(self.tree.topLevelItemCount())
        ]

    def names(self):
        return [item.text(self.column) for item in self.items()]

    def chosen(self):
        return [item.text(self.column) for item in self.tree.selectedItems()]

    def rename(self, old, new):
        self.items()[self.names().index(old)].setText(self.column, new)

    def add(self, name):
        if self.column == 1:
            self.owner._on_add_clicked()
        else:
            self.owner._on_new()
        self.owner._pending_new_item.setText(self.column, name)


class NamesOfAColleagueTests(unittest.TestCase):
    window = test_bid_switch_last_page.BidSwitchLastPageTests.window
    setUp = test_bid_switch_last_page.BidSwitchLastPageTests.setUp
    pump = test_bid_switch_last_page.BidSwitchLastPageTests.pump
    open_two_bids = test_bid_switch_last_page.BidSwitchLastPageTests.open_two_bids
    start = test_bid_switch_last_page.BidSwitchLastPageTests.start
    select = test_bid_switch_last_page.BidSwitchLastPageTests.select

    def colleague(self, sql, *values):
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                COLLEAGUE,
                str(self.db_path),
                sql,
                json.dumps(values),
            ],
            cwd=REPO_ROOT,
            env=isolated_child_environment(self, PYTHONPATH=str(REPO_ROOT)),
            check=True,
            timeout=60,
        )

    def colleague_adds(self, kind, name):
        owner = [int(self.a_uid)] if kind == "layers" else []
        self.colleague(ADD[kind], name, *owner)

    def stored(self, kind, *names):
        with contextlib.closing(_connect_mdb(Path(self.db_path))) as connection:
            rows = connection.cursor().execute(ROWS[kind]).fetchall()
        wanted = {name.lower() for name in names}
        return [name for _uid, name in rows if name.strip().lower() in wanted]

    @contextlib.contextmanager
    def opened(self):
        self.open_two_bids()
        self.told = []

        def box(_parent, _title, text, *_args, **_kwargs):
            self.told.append(text)
            return QtWidgets.QMessageBox.StandardButton.Ok

        boxes = QtWidgets.QMessageBox
        yes = boxes.StandardButton.Yes
        with (
            self.window(self.a_uid) as (win, _controller),
            mock.patch.object(boxes, "critical", staticmethod(box)),
            mock.patch.object(boxes, "warning", staticmethod(box)),
            mock.patch.object(boxes, "question", staticmethod(lambda *_a, **_k: yes)),
        ):
            self.ui = self.start(win)
            self.select(self.ui, "A")
            spec = CreateConditionSpec(name="Slab", condition_type=0, thickness=6.0)
            write = self.ui._project_write_service
            path = str(self.db_path)
            created = write.create_condition_result(path, self.a_uid, spec)
            self.slab = str(created.value)
            self.pump(5)
            yield

    def in_condition_window(self, new, act):
        handler, driven = self.ui._condition_handler, []

        def drive(dialog, _event_bus):
            act(dialog)
            driven.append(dialog)
            self.addCleanup(self.pump)
            return QtWidgets.QDialog.DialogCode.Rejected

        with mock.patch.object(
            condition_action_handler, "exec_with_ost_blocking", drive
        ):
            if new:
                handler.on_create_requested()
            else:
                handler.on_edit_requested([self.slab])
        self.assertEqual(len(driven), 1)
        self.pump(5)

    def use(self, place, act):
        """Open the list of the place, let act use it and close it again."""
        if place == "layers panel":
            act(_ShownList(self.ui._sidebar.bid_layers_sidebar))
            self.pump(5)
            return
        kind, driven = PLACES[place], []
        window = ConditionTypesDialog if kind == "types" else LayersDialog

        def drive(dialog):
            act(_ShownList(dialog))
            driven.append(dialog)
            return QtWidgets.QDialog.DialogCode.Rejected

        with mock.patch.object(window, "exec", drive):
            if place == "condition types window":
                self.ui.open_condition_types_dialog()
            elif place == "default layers window":
                self.ui.open_default_layers_dialog()
            else:
                self.in_condition_window(
                    "New" in place,
                    lambda dialog: (
                        dialog._open_condition_types_dialog()
                        if kind == "types"
                        else dialog._open_layers_dialog()
                    ),
                )
        self.assertEqual(len(driven), 1)
        self.pump(5)

    def in_each_place(self, act):
        if self.skip_body:
            return
        with self.opened():
            for number, (place, kind) in enumerate(PLACES.items()):
                with self.subTest(place=place):
                    self.told.clear()
                    self.use(
                        place,
                        lambda shown, kind=kind, number=number: act(
                            shown, kind, f"Wood {number}", f"Birch {number}"
                        ),
                    )

    def test_a_name_the_colleague_changed_is_not_overwritten(self):
        def act(shown, kind, wood, birch):
            shown.add(wood)
            self.colleague(RENAME[kind], birch, wood)
            shown.rename(wood, "Oak")
            self.assertEqual(self.stored(kind, wood, birch, "Oak"), [birch])
            self.assertEqual(
                self.told,
                [f'"Oak" was not saved because "{wood}" is now named "{birch}".'],
            )
            self.assertIn(birch, shown.names())
            self.assertNotIn(wood, shown.names())
            self.assertNotIn("Oak", shown.names())
            self.told.clear()
            for old, new in (
                (birch, wood),
                (wood, wood.upper()),
                (wood.upper(), "Ash"),
            ):
                shown.rename(old, new)
                self.assertEqual(self.stored(kind, wood, birch, "Ash"), [new])
            shown.rename("Ash", f"{wood} done")
            self.assertEqual(self.told, [])

        self.in_each_place(act)

    def test_a_colleague_who_is_just_storing_a_name_is_waited_for(self):
        def act(shown, kind, wood, birch):
            shown.add(wood)
            with subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    COLLEAGUE_WHO_IS_STILL_SAVING,
                    str(self.db_path),
                    RENAME[kind],
                    birch,
                    wood,
                ],
                cwd=REPO_ROOT,
                env=isolated_child_environment(self, PYTHONPATH=str(REPO_ROOT)),
                stdout=subprocess.PIPE,
                text=True,
            ) as colleague:
                self.assertEqual(colleague.stdout.readline().strip(), "held")
                shown.rename(wood, "Oak")
            self.assertEqual(self.stored(kind, wood, birch, "Oak"), [birch])
            self.assertEqual(
                self.told,
                [f'"Oak" was not saved because "{wood}" is now named "{birch}".'],
            )

        self.in_each_place(act)

    def read_again(self):
        self.ui._project_write_service.reload_and_notify(str(self.db_path))
        self.pump(5)

    def test_a_name_typed_while_the_panel_is_read_again_replaces_no_new_name(self):
        if self.skip_body:
            return
        with self.opened():
            self.colleague_adds("layers", "Wood")
            self.read_again()
            panel = self.ui._sidebar.bid_layers_sidebar
            shown = _ShownList(panel)
            panel._start_edit(shown.names().index("Wood"))
            QtWidgets.QApplication.focusWidget().setText("Oak")
            self.colleague(RENAME["layers"], "Birch", "Wood")
            self.read_again()
            QTest.keyClick(
                QtWidgets.QApplication.focusWidget(), QtCore.Qt.Key.Key_Return
            )
            self.pump(5)
            self.assertEqual(self.stored("layers", "Wood", "Birch", "Oak"), ["Birch"])
            self.assertEqual(
                self.told, ['"Oak" was not saved because "Wood" is now named "Birch".']
            )
            self.assertIn("Birch", shown.names())

    def test_a_name_continued_after_the_panel_was_read_again_replaces_no_new_name(self):
        if self.skip_body:
            return
        with self.opened():
            self.colleague_adds("layers", "Wood")
            self.read_again()
            panel = self.ui._sidebar.bid_layers_sidebar
            panel._start_edit(_ShownList(panel).names().index("Wood"))
            QtWidgets.QApplication.focusWidget().setText("Wood ")
            self.colleague(RENAME["layers"], "Birch", "Wood")
            self.read_again()
            field = QtWidgets.QApplication.focusWidget()
            self.assertEqual(field.text(), "Wood ")
            field.setText("Wood 2")
            QTest.keyClick(field, QtCore.Qt.Key.Key_Return)
            self.pump(5)
            self.assertEqual(
                self.stored("layers", "Wood", "Birch", "Wood 2"), ["Birch"]
            )
            self.assertEqual(
                self.told,
                ['"Wood 2" was not saved because "Wood" is now named "Birch".'],
            )

    def test_the_next_own_name_in_the_panel_is_saved_after_a_failed_refresh(self):
        if self.skip_body:
            return
        with self.opened():
            self.colleague_adds("layers", "Wood")
            self.read_again()
            shown = _ShownList(self.ui._sidebar.bid_layers_sidebar)
            with mock.patch.object(
                self.ui._project_write_service, "reload_database", return_value=False
            ):
                shown.rename("Wood", "Oak")
            self.assertEqual(len(self.told), 1)
            self.told.clear()
            shown.rename("Oak", "Ash")
            self.assertEqual(self.stored("layers", "Wood", "Oak", "Ash"), ["Ash"])
            self.assertEqual(self.told, [])
