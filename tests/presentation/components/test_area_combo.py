import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets

from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.presentation.components.area_combo import AreaComboBox


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class AreaComboConditionBehaviorTests(unittest.TestCase):
    def test_area_combo_clears_deleted_selected_area_uid_on_reload(self):
        combo = AreaComboBox(None)
        combo.load_areas(
            [BidArea(uid="a1", bid_uid="b1", parent_uid="", name="Area 1", sequence=1)],
            selected_uid="a1",
        )
        self.assertEqual(combo.get_current_area_uid(), "a1")
        self.assertEqual(combo.lineEdit().text(), "Area 1")
        combo.load_areas([], selected_uid=None)
        self.assertEqual(combo.get_current_area_uid(), "")
        self.assertEqual(combo.lineEdit().text(), "(All Areas)")
        combo.set_current_area_uid("deleted")
        self.assertEqual(combo.get_current_area_uid(), "")
        self.assertEqual(combo.lineEdit().text(), "(All Areas)")

    def test_area_combo_reload_keeps_surviving_selection_and_rejects_unknown_uid(self):
        combo = AreaComboBox(None)
        areas = [
            BidArea(uid="a1", bid_uid="b1", parent_uid="", name="Area 1", sequence=1)
        ]
        combo.load_areas(areas, selected_uid="a1")
        combo.load_areas(areas)
        self.assertEqual(combo.get_current_area_uid(), "a1")
        self.assertEqual(combo.lineEdit().text(), "Area 1")
        combo.load_areas(areas, selected_uid="deleted")
        self.assertEqual(combo.get_current_area_uid(), "")
        self.assertEqual(combo.lineEdit().text(), "(All Areas)")

    def test_area_combo_popup_bold_state_does_not_style_display_text(self):
        combo = AreaComboBox(None)
        combo.load_areas(
            [BidArea(uid="a1", bid_uid="b1", parent_uid="", name="Area 1", sequence=1)],
            areas_with_takeoff={"0"},
            selected_uid="0",
        )
        self.assertTrue(combo._area_items["0"].font().bold())
        self.assertFalse(combo._area_items["a1"].font().bold())
        self.assertFalse(combo._area_items[""].font().bold())
        self.assertEqual(combo.lineEdit().text(), "(Unassigned)")
        self.assertFalse(combo.lineEdit().font().bold())
        combo.set_current_area_uid("")
        self.assertEqual(combo.lineEdit().text(), "(All Areas)")
        self.assertFalse(combo.lineEdit().font().bold())

    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls._quit_on_last_window_closed = cls.app.quitOnLastWindowClosed()
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.setQuitOnLastWindowClosed(cls._quit_on_last_window_closed)

    def tearDown(self):
        self.app.processEvents()


class AreaComboOpeningTests(unittest.TestCase):
    """Clicking the area name opens the list, like the arrow, F4 and Alt+Down.
    The click used to do nothing: mousePressEvent was assigned on the line edit
    Qt creates, and PySide never calls such an assignment."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        from shiboken6 import delete, isValid

        self.combo = AreaComboBox()
        self.combo.resize(260, 28)
        self.combo.show()
        self.combo.load_areas(
            [BidArea(uid="7", bid_uid="8", parent_uid="", name="Area 1", sequence=1)],
            set(),
            "7",
        )

        def close():
            if isValid(self.combo):
                self.combo.hidePopup()
                self.combo.cleanup()
                delete(self.combo)

        self.addCleanup(close)

    def assert_opens(self, action):
        self.combo.hidePopup()
        action()
        self.app.processEvents()
        self.assertTrue(self.combo._popup.isVisible())

    def test_a_left_click_on_the_area_name_opens_the_list(self):
        from PySide6 import QtTest

        self.assert_opens(
            lambda: QtTest.QTest.mouseClick(
                self.combo.lineEdit(), QtCore.Qt.MouseButton.LeftButton
            )
        )
        self.assertEqual(self.combo.lineEdit().text(), "Area 1")

    def test_the_arrow_f4_and_alt_down_still_open_the_list(self):
        from PySide6 import QtTest

        self.assert_opens(
            lambda: QtTest.QTest.mouseClick(
                self.combo,
                QtCore.Qt.MouseButton.LeftButton,
                pos=QtCore.QPoint(self.combo.width() - 8, self.combo.height() // 2),
            )
        )
        self.combo.setFocus()
        self.assert_opens(
            lambda: QtTest.QTest.keyClick(self.combo, QtCore.Qt.Key.Key_F4)
        )
        self.assert_opens(
            lambda: QtTest.QTest.keyClick(
                self.combo,
                QtCore.Qt.Key.Key_Down,
                QtCore.Qt.KeyboardModifier.AltModifier,
            )
        )

    def test_a_right_click_on_the_area_name_does_not_open_the_list(self):
        from PySide6 import QtTest

        self.combo.hidePopup()
        QtTest.QTest.mouseClick(
            self.combo.lineEdit(), QtCore.Qt.MouseButton.RightButton
        )
        self.app.processEvents()
        self.assertFalse(self.combo._popup.isVisible())

    def test_cleanup_removes_the_line_edit_filter(self):
        from PySide6 import QtTest
        from shiboken6 import delete

        combo = AreaComboBox()
        self.addCleanup(delete, combo)
        combo.show()
        line_edit = combo.lineEdit()
        combo.cleanup()
        self.assertFalse(combo._line_edit_opens_popup)
        # A click after cleanup reaches no filter and changes nothing.
        QtTest.QTest.mouseClick(line_edit, QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIsNone(combo._popup)

    def test_the_filter_consumes_only_left_presses_on_the_line_edit(self):
        press = QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseButtonPress,
            QtCore.QPointF(1, 1),
            QtCore.QPointF(1, 1),
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        self.combo.hidePopup()
        self.assertFalse(self.combo.eventFilter(self.combo._tree, press))
        self.assertFalse(self.combo._popup.isVisible())
        self.assertIs(self.combo.eventFilter(self.combo.lineEdit(), press), True)
        self.assertTrue(self.combo._popup.isVisible())

    def test_the_main_page_combo_still_does_not_open_from_its_text(self):
        from PySide6 import QtTest
        from shiboken6 import delete

        from ost_visualizer.presentation.components.page_combo import PageComboBox

        combo = PageComboBox()
        self.addCleanup(delete, combo)
        self.addCleanup(combo.cleanup)
        combo.resize(260, 28)
        combo.show()
        QtTest.QTest.mouseClick(combo.lineEdit(), QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertFalse(combo._popup.isVisible())
