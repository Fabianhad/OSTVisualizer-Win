import os
import unittest
from datetime import datetime
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.interfaces.i_window_icon_provider import (
    IWindowIconProvider,
)
from ost_visualizer.application.services.update_check_service import UpdateCheckService
from ost_visualizer.presentation.dialogs.about_dialog import AboutDialog
from ost_visualizer.presentation.texts import (
    ABOUT_DIALOG_HEADER_AUTHOR_NOTICE,
    ABOUT_DIALOG_HEADER_LIBRARY,
    ABOUT_DIALOG_HEADER_LICENSE,
    ABOUT_DIALOG_ITEMS_HIGHLIGHTS,
    ABOUT_DIALOG_ITEMS_THIRD_PARTY_LIBRARIES,
    ABOUT_DIALOG_LABEL_COPYRIGHT,
    ABOUT_DIALOG_LABEL_CREATED_BY,
    ABOUT_DIALOG_LABEL_CREATOR,
    ABOUT_DIALOG_LABEL_DESCRIPTION,
    ABOUT_DIALOG_LABEL_ELASTIC_LICENSE,
    ABOUT_DIALOG_LABEL_VERSION,
    ABOUT_DIALOG_TITLE_3D_MODELS,
    ABOUT_DIALOG_TITLE_CREDITS,
    ABOUT_DIALOG_TITLE_HIGHLIGHTS,
    ABOUT_DIALOG_TITLE_THIRD_PARTY_LIBRARIES,
    MAIN_WINDOW_TITLE,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


class AboutDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_content_close_button_and_repeated_cleanup(self):
        icon_provider = Mock(spec=IWindowIconProvider)
        dialog = AboutDialog(icon_provider, creator_name="Test Creator")
        self.addCleanup(delete, dialog)
        icon_provider.set_window_icon.assert_called_once_with(dialog)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        self.assertIn("Test Creator", dialog.content_view.toPlainText())
        self.assertIn(
            UpdateCheckService.CURRENT_VERSION, dialog.content_view.toPlainText()
        )
        dialog.close_button.click()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        dialog.cleanup()
        dialog.cleanup()
        self.assertIsNone(dialog.content_view)
        self.assertIsNone(dialog.close_button)
        self.assertIsNone(dialog.creator_name)
        self.assertIsNone(dialog.icon_provider)

    def test_the_links_of_the_about_dialog_open(self):
        dialog = AboutDialog(Mock())
        self.addCleanup(delete, dialog)
        self.assertTrue(dialog.content_view.openExternalLinks())


class AboutDialogTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_shown_text_comes_from_the_texts_module(self):
        dialog = AboutDialog(Mock(spec=IWindowIconProvider))
        self.addCleanup(delete, dialog)
        text = " ".join(dialog.content_view.toPlainText().split())
        shown = [
            MAIN_WINDOW_TITLE,
            ABOUT_DIALOG_LABEL_VERSION.format(
                version=UpdateCheckService.CURRENT_VERSION
            ),
            ABOUT_DIALOG_LABEL_DESCRIPTION,
            ABOUT_DIALOG_TITLE_HIGHLIGHTS,
            *ABOUT_DIALOG_ITEMS_HIGHLIGHTS,
            ABOUT_DIALOG_TITLE_CREDITS,
            ABOUT_DIALOG_LABEL_CREATED_BY.format(creator=ABOUT_DIALOG_LABEL_CREATOR),
            ABOUT_DIALOG_LABEL_COPYRIGHT.format(
                year=datetime.now().year,
                creator=ABOUT_DIALOG_LABEL_CREATOR,
                license=ABOUT_DIALOG_LABEL_ELASTIC_LICENSE,
            ),
            ABOUT_DIALOG_TITLE_THIRD_PARTY_LIBRARIES,
            ABOUT_DIALOG_TITLE_3D_MODELS,
        ]
        for expected in shown:
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        header = (
            f"{ABOUT_DIALOG_HEADER_LIBRARY} {ABOUT_DIALOG_HEADER_LICENSE} "
            f"{ABOUT_DIALOG_HEADER_AUTHOR_NOTICE}"
        )
        self.assertIn(header, text)
        for row in ABOUT_DIALOG_ITEMS_THIRD_PARTY_LIBRARIES:
            with self.subTest(row=row):
                self.assertIn(" ".join(row), text)
        html = dialog.content_view.toHtml()
        self.assertIn("https://www.elastic.co/licensing/elastic-license", html)
        dialog.cleanup()


class AboutDialogCreditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_crane_model_and_gltf_loader_are_credited(self):
        dialog = AboutDialog(Mock(spec=IWindowIconProvider), creator_name="Creator")
        self.addCleanup(delete, dialog)
        text = " ".join(dialog.content_view.toPlainText().split())
        self.assertIn('"Tower Crane" by Chamod on Sketchfab', text)
        self.assertIn("CC BY 4.0", text)
        self.assertIn("Modified: cut into reusable parts,", text)
        self.assertIn("ropes removed (ropes are generated)", text)
        self.assertIn("cgltf", text)
        # Every shipped model is credited, from its own kit.
        self.assertIn('"Liebherr tower crane" by Cem Alagozlu on Sketchfab', text)
        self.assertIn("jib side diagonals made one per bay", text)
        self.assertEqual(text.count("licensed under CC BY 4.0"), 2)
        html = dialog.content_view.toHtml()
        self.assertIn("https://creativecommons.org/licenses/by/4.0/", html)
        self.assertIn("tower-crane-49851dc7a51b43bda6aea06856c26a85", html)
        self.assertIn("liebherr-tower-crane-0f8befc223734608a5d54aad4904951f", html)
        self.assertIn("https://sketchfab.com/cem.alagozlu", html)
        dialog.cleanup()


class AboutDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = AboutDialog(Mock())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "About OST Visualizer", ["Learn more about OST Visualizer"]
        )
