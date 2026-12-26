import unittest

from PySide6 import QtGui, QtWidgets
from shiboken6 import delete

from ost_visualizer.presentation.components.readable_panel import ReadablePanel


class _ShownByTheSystem(QtGui.QShowEvent):
    def spontaneous(self):
        return True


class ReadablePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.panel = ReadablePanel(None, "The list could not be read.")
        self.addCleanup(delete, self.panel)
        self.requests = []
        self.panel.read_again_requested.connect(lambda: self.requests.append("read"))

    def test_a_new_panel_shows_only_its_content_over_the_whole_panel(self):
        self.panel.resize(320, 240)
        self.panel.show()
        self.assertFalse(self.panel.is_unread)
        self.assertFalse(self.panel._unread_notice.isVisible())
        self.assertTrue(self.panel._content.isVisible())
        self.assertEqual(self.panel._content.geometry(), self.panel.rect())

    def test_an_unread_panel_shows_only_the_notice_until_it_is_read(self):
        self.panel.resize(320, 240)
        self.panel.show()
        self.panel.set_unread(True)
        self.panel.layout().activate()
        self.assertTrue(self.panel.is_unread)
        self.assertFalse(self.panel._content.isVisible())
        self.assertEqual(self.panel._unread_notice.geometry(), self.panel.rect())
        self.assertIn("The list could not be read.", self.panel._unread_notice.text())
        self.panel.set_unread(False)
        self.assertFalse(self.panel._unread_notice.isVisible())
        self.assertTrue(self.panel._content.isVisible())

    def test_only_opening_an_unread_panel_asks_to_read_again(self):
        self.panel.show()
        self.assertEqual(self.requests, [])
        self.panel.set_unread(True)
        self.assertEqual(self.requests, [])
        self.panel.showEvent(_ShownByTheSystem())
        self.assertEqual(self.requests, [])
        self.panel.hide()
        self.panel.show()
        self.assertEqual(self.requests, ["read"])


if __name__ == "__main__":
    unittest.main()
