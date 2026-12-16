import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui, QtWidgets

from ost_visualizer.presentation.components.popup_frame import PopupFrame
from ost_visualizer.presentation.utils.theme import (
    apply_theme_choice,
    current_theme_choice,
)

Role = QtGui.QPalette.ColorRole
# A dark and a light theme in turn, so every switch changes each color.
THEMES = ("dracula", "github_light", "nord", "modern_light")
ROLES = (Role.Window, Role.WindowText, Role.Base, Role.Text, Role.Highlight)


class PopupFrameThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(apply_theme_choice, current_theme_choice())
        # The app opens with the saved theme, so the popup is built under one.
        apply_theme_choice("monokai")
        self.view = QtWidgets.QTreeView()
        self.frame = PopupFrame(
            self.view,
            min_width=40,
            min_height=40,
            initial_width=120,
            initial_height=120,
        )
        self.addCleanup(self.frame.deleteLater)

    def test_the_popup_and_its_view_follow_every_theme_switch(self):
        widgets = (
            self.frame,
            self.view,
            self.view.viewport(),
            self.view.header(),
            self.view.verticalScrollBar(),
            *self.frame.findChildren(QtWidgets.QSizeGrip),
        )
        for theme in THEMES:
            apply_theme_choice(theme)
            self.app.processEvents()
            expected = self.app.palette()
            for widget in widgets:
                for role in ROLES:
                    with self.subTest(theme=theme, widget=type(widget), role=role):
                        self.assertEqual(
                            widget.palette().color(role).name(),
                            expected.color(role).name(),
                        )


if __name__ == "__main__":
    unittest.main()
