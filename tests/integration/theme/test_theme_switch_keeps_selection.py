import importlib
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt
from shiboken6 import delete

from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.condition_folder import BidConditionFolder
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.folder import Folder
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.components.conditions_sidebar import ConditionsSidebar
from ost_visualizer.presentation.components.layers_sidebar import BidLayersSidebar
from ost_visualizer.presentation.components.page_combo import (
    PageComboBox,
    SinglePageComboBox,
)
from ost_visualizer.presentation.utils import theme
from ost_visualizer.presentation.windows.view_window import ViewWindow

_DISABLED = {"dark": "#445566", "light": "#998877", "system": "#336699"}
# Folder rows use the text color, the same as pages.
_TEXT = {"dark": "#eeeeee", "light": "#111111", "system": "#eeeeee"}


def _palette(base, name):
    palette = QtGui.QPalette(base)
    window = "#f0f0f0" if name == "light" else "#202124"
    text = _TEXT[name]
    palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(window))
    palette.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(text))
    palette.setColor(
        QtGui.QPalette.ColorGroup.Disabled,
        QtGui.QPalette.ColorRole.Text,
        QtGui.QColor(_DISABLED[name]),
    )
    return palette


def _bid():
    return Bid(
        "bid-1",
        "Bid",
        folders={
            "f1": Folder(
                "f1", "Plans", pages=[Page("p1", "First"), Page("p2", "Second")]
            )
        },
        pages_without_folder=[Page("p3", "Loose")],
    )


class _Recorder:
    def __init__(self, widget, names):
        self.calls = []
        for name in names:
            getattr(widget, name).connect(
                lambda *args, name=name: self.calls.append((name, args))
            )


class ThemeSwitchKeepsSelectionTests(unittest.TestCase):
    """Offscreen Qt ignores setColorScheme, so each switch is delivered the way Qt
    delivers it on Windows: the theme choice, then a new application palette. The
    System step applies the system choice and then a palette change from the OS."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.original = QtGui.QPalette(self.app.palette())
        self.addCleanup(self.app.setPalette, self.original)
        hints = Mock()
        patcher = patch.object(theme, "_style_hints", return_value=hints)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(theme.apply_theme_choice, Config.THEME_SYSTEM)

    def _switches(self):
        for name in ("dark", "light", "system"):
            theme.apply_theme_choice(name)
            self.app.setPalette(_palette(self.original, name))
            self.app.processEvents()
            yield name, _DISABLED[name]

    def _folder_color(self, combo):
        folder = combo._model.invisibleRootItem().child(0)
        painted = combo._model.data(folder.index(), Qt.ItemDataRole.ForegroundRole)
        self.assertEqual(painted.color().name(), folder.foreground().color().name())
        return folder.foreground().color().name()

    def test_the_main_page_combo_keeps_its_pages_and_requests_no_page_load(self):
        combo = PageComboBox()
        self.addCleanup(delete, combo)
        combo.load_bid(_bid(), set())
        combo.restore_selection(["p1"], "p1")
        handler = Mock()
        combo.page_selection_changed.connect(handler.handle_page_selection)
        combo.active_page_changed.connect(handler.handle_active_page_changed)
        recorder = _Recorder(
            combo,
            (
                "currentIndexChanged",
                "currentTextChanged",
                "editTextChanged",
                "activated",
                "navigation_state_changed",
            ),
        )
        index = combo.currentIndex()
        for name, _disabled in self._switches():
            with self.subTest(theme=name):
                self.assertEqual(combo._selected_uids, ["p1"])
                self.assertEqual(combo._active_uid, "p1")
                self.assertEqual(combo.currentText(), "First")
                self.assertEqual(combo.currentIndex(), index)
                self.assertEqual(recorder.calls, [])
                self.assertEqual(handler.mock_calls, [])
                self.assertEqual(self._folder_color(combo), _TEXT[name])

    def test_a_fully_selected_folder_and_a_loose_page_survive_every_switch(self):
        combo = PageComboBox()
        self.addCleanup(delete, combo)
        combo.load_bid(_bid(), set())
        combo.restore_selection(["p1", "p2", "p3"], "p3")
        handler = Mock()
        combo.page_selection_changed.connect(handler.handle_page_selection)
        combo.active_page_changed.connect(handler.handle_active_page_changed)
        for name, _disabled in self._switches():
            with self.subTest(theme=name):
                self.assertEqual(combo._selected_uids, ["p1", "p2", "p3"])
                self.assertEqual(combo.currentText(), "Loose (+2)")
                self.assertEqual(handler.mock_calls, [])
                self.assertEqual(self._folder_color(combo), _TEXT[name])

    def test_the_single_page_combo_keeps_its_page(self):
        combo = SinglePageComboBox()
        self.addCleanup(delete, combo)
        combo.load_bid(_bid(), set())
        combo.set_current_page_uid("p2")
        recorder = _Recorder(
            combo,
            (
                "page_activated",
                "currentIndexChanged",
                "currentTextChanged",
                "editTextChanged",
                "activated",
            ),
        )
        for name, _disabled in self._switches():
            with self.subTest(theme=name):
                self.assertEqual(combo._selected_uid, "p2")
                self.assertEqual(combo.currentText(), "Second")
                self.assertEqual(recorder.calls, [])
                self.assertEqual(self._folder_color(combo), _TEXT[name])

    def test_a_detached_window_keeps_its_page(self):
        _DetachedPageViewManagerLifecycleFixture = importlib.import_module(
            "tests.presentation.windows.components.test_window"
        )._DetachedPageViewManagerLifecycleFixture

        maker = _DetachedPageViewManagerLifecycleFixture()
        window = maker._make_toolbar_window(ViewWindow)
        self.addCleanup(lambda: (window.cleanup(), window.deleteLater()))
        combo = window._page_combo
        combo.load_bid(_bid(), set())
        combo.set_current_page_uid("p1")
        recorder = _Recorder(
            combo, ("page_activated", "currentTextChanged", "editTextChanged")
        )
        for name, _disabled in self._switches():
            with self.subTest(theme=name):
                self.assertEqual(combo._selected_uid, "p1")
                self.assertEqual(combo.currentText(), "First")
                self.assertEqual(recorder.calls, [])
                self.assertEqual(self._folder_color(combo), _TEXT[name])
                self.assertEqual(
                    window.palette().color(QtGui.QPalette.ColorRole.Window).name(),
                    "#f0f0f0" if name == "light" else "#202124",
                )

    def test_the_conditions_sidebar_keeps_its_selection_and_open_folders(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_conditions(
            {
                "c1": Condition(
                    uid="c1", name="Hidden", layer_visible=False, folder_uid="cf1"
                ),
                "c2": Condition(
                    uid="c2", name="Shown", layer_visible=True, folder_uid="cf1"
                ),
            },
            {"cf1": BidConditionFolder("cf1", "Footings", "bid-1")},
            "Project",
        )
        folder = sidebar._folder_items["cf1"]
        folder.setExpanded(True)
        sidebar.tree.setCurrentItem(sidebar._condition_items["c2"])
        recorder = _Recorder(
            sidebar.tree,
            (
                "itemSelectionChanged",
                "currentItemChanged",
                "itemExpanded",
                "itemCollapsed",
            ),
        )
        for name, disabled in self._switches():
            with self.subTest(theme=name):
                self.assertIs(
                    sidebar.tree.currentItem(), sidebar._condition_items["c2"]
                )
                self.assertEqual(
                    [item.text(1) for item in sidebar.tree.selectedItems()], ["Shown"]
                )
                self.assertTrue(folder.isExpanded())
                self.assertEqual(recorder.calls, [])
                self.assertEqual(
                    sidebar._condition_items["c1"].foreground(0).color().name(),
                    disabled,
                )

    def test_the_layers_list_keeps_its_selected_layer(self):
        sidebar = BidLayersSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_layers(
            [
                BidLayer("l1", "bid-1", "Concrete", True, 1),
                BidLayer("l2", "bid-1", "Rebar", True, 2),
            ]
        )
        sidebar._table.setCurrentItem(sidebar._table.topLevelItem(1))
        self.assertEqual(sidebar.selected_layer_uid(), "l2")
        recorder = _Recorder(
            sidebar._table, ("itemSelectionChanged", "currentItemChanged")
        )
        for name, _disabled in self._switches():
            with self.subTest(theme=name):
                self.assertEqual(sidebar.selected_layer_uid(), "l2")
                self.assertIs(
                    sidebar._table.currentItem(), sidebar._table.topLevelItem(1)
                )
                self.assertEqual(recorder.calls, [])


if __name__ == "__main__":
    unittest.main()
