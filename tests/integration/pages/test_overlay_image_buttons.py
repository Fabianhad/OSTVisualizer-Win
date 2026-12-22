import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui, QtWidgets

from ost_visualizer.presentation import texts
from ost_visualizer.presentation.utils.overlay_context_menu import IMAGE_FILE_FILTER
from tests.integration.selection.real_window_support import (
    RealWindow,
    in_access_child,
    pump,
)


def _real_window_on_the_plan_view(testcase):
    real = RealWindow(testcase)
    # The takeoff tab opens on the 3D view; the Overlay toolbar acts on the 2D plan.
    real.window.get_view_stack().setCurrentIndex(1)
    pump(1.0)
    return real


class OverlayImageButtonTests(unittest.TestCase):
    """The Overlay toolbar's Select and Remove buttons on a real window and a
    generated Access bid."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @in_access_child
    def test_select_lays_the_chosen_image_over_the_page_and_remove_takes_it_off(
        self,
    ):
        real = _real_window_on_the_plan_view(self)
        coordinator = real.window.handlers.ui_event
        toolbar = coordinator._toolbar
        select = toolbar._add_overlay_image_action
        remove = toolbar._remove_overlay_image_action
        page_uid = real.seeded.pages[0]
        self.assertTrue(select.isEnabled())
        self.assertFalse(remove.isEnabled())

        image = real.seeded.db.parent / "overlay.pdf"
        writer = QtGui.QPdfWriter(str(image))
        painter = QtGui.QPainter(writer)
        painter.drawRect(100, 100, 2000, 1000)
        painter.end()
        self.assertTrue(image.is_file())
        dialogs = []

        def choose(parent, title, start, file_filter):
            dialogs.append((parent, title, start, file_filter))
            return str(image), file_filter

        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", choose):
            select.trigger()
            pump(1.5)
        self.assertEqual(
            dialogs,
            [
                (
                    real.window,
                    texts.OVERLAY_CONTEXT_MENU_TITLE_SELECT_OVERLAY_IMAGE,
                    "",
                    IMAGE_FILE_FILTER,
                )
            ],
        )
        page = coordinator.project_data.get_page(page_uid)
        self.assertEqual(Path(page.overlay_image_path), image)
        self.assertTrue(remove.isEnabled())

        remove.trigger()
        pump(1.5)
        self.assertFalse(coordinator.project_data.get_page(page_uid).overlay_image_path)
        self.assertFalse(remove.isEnabled())
        self.assertTrue(select.isEnabled())
        self.assertEqual(real.dialogs, [])

    @in_access_child
    def test_cancelling_the_file_dialog_changes_nothing(self):
        real = _real_window_on_the_plan_view(self)
        coordinator = real.window.handlers.ui_event
        page_uid = real.seeded.pages[0]
        with patch.object(
            QtWidgets.QFileDialog, "getOpenFileName", return_value=("", "")
        ):
            coordinator._toolbar._add_overlay_image_action.trigger()
            pump(0.5)
        self.assertFalse(coordinator.project_data.get_page(page_uid).overlay_image_path)
        self.assertFalse(coordinator._toolbar._remove_overlay_image_action.isEnabled())


if __name__ == "__main__":
    unittest.main()
