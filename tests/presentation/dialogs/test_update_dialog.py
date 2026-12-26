import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui, QtWidgets
from shiboken6 import delete

from ost_visualizer.domain.entities.version_info import VersionInfo
from ost_visualizer.presentation.dialogs.update_dialog import UpdateDialog
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


class UpdateDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_release_notes_and_link_escape_remote_text(self):
        info = VersionInfo(
            "2",
            "1",
            True,
            release_date="2026-09-30T12:00:00",
            release_url='https://example.invalid/?q="unsafe"',
            release_notes_markdown="### Added\n\n- A & B\n\n### Fixed\n\n- <unsafe>\n",
        )
        dialog = UpdateDialog(Mock(), None, info)
        self.addCleanup(delete, dialog)
        browser = dialog.findChild(QtWidgets.QTextBrowser, "changelogBrowser")
        self.assertEqual(browser.toPlainText(), "Added\nA & B\nFixed\n<unsafe>")
        self.assertIn("&lt;unsafe&gt;", browser.toHtml())
        self.assertNotIn("<unsafe>", browser.toHtml())
        self.assertEqual(
            dialog._build_release_link().text(),
            '<a href="https://example.invalid/?q=&quot;unsafe&quot;">'
            "View full release notes</a>",
        )
        self.assertEqual(dialog._release_date_text(), " (2026-09-30)")

    def test_release_link_falls_back_and_empty_notes_say_so(self):
        info = VersionInfo(
            "2", "1", True, release_notes_url="https://example.invalid/notes"
        )
        dialog = UpdateDialog(Mock(), None, info)
        self.addCleanup(delete, dialog)
        self.assertEqual(
            dialog._build_release_link().text(),
            '<a href="https://example.invalid/notes">View full release notes</a>',
        )
        self.assertEqual(
            dialog.findChild(QtWidgets.QTextBrowser, "changelogBrowser").toPlainText(),
            "No release notes are available for this version.",
        )
        self.assertEqual(dialog._release_date_text(), "")
        bare = UpdateDialog(Mock(), None, VersionInfo("2", "1", True))
        self.addCleanup(delete, bare)
        self.assertIsNone(bare._build_release_link())

    def test_download_and_later_only_launch_browser_for_download(self):
        for choice, result in (("Yes, Download", 1), ("No, Later", 0)):
            with self.subTest(choice=choice):
                dialog = UpdateDialog(
                    Mock(),
                    None,
                    VersionInfo("2", "1", True, "https://example.invalid/download"),
                )
                self.addCleanup(delete, dialog)
                box = dialog.findChild(QtWidgets.QDialogButtonBox)
                with patch(
                    "ost_visualizer.presentation.dialogs.update_dialog.webbrowser.open"
                ) as browser:
                    next(
                        button for button in box.buttons() if button.text() == choice
                    ).click()
                    if result:
                        browser.assert_called_once_with(
                            "https://example.invalid/download"
                        )
                    else:
                        browser.assert_not_called()
                self.assertEqual(dialog.result(), result)

    def test_download_without_url_accepts_without_launching_browser(self):
        dialog = UpdateDialog(Mock(), None, VersionInfo("2", "1", True))
        self.addCleanup(delete, dialog)
        box = dialog.findChild(QtWidgets.QDialogButtonBox)
        with (
            patch(
                "ost_visualizer.presentation.dialogs.update_dialog.webbrowser.open"
            ) as browser,
            self.assertLogs(
                "ost_visualizer.presentation.dialogs.update_dialog", level="WARNING"
            ),
        ):
            next(
                button for button in box.buttons() if button.text() == "Yes, Download"
            ).click()
        browser.assert_not_called()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def _shown_dialog(self, **fields):
        dialog = UpdateDialog(Mock(), None, VersionInfo("2.5", "1.4", True, **fields))
        self.addCleanup(delete, dialog)
        return dialog, [label.text() for label in dialog.findChildren(QtWidgets.QLabel)]

    def test_the_message_names_the_new_and_the_installed_version(self):
        info = VersionInfo("2.5", "1.4", True)
        _dialog, texts = self._shown_dialog(release_date="2026-09-30T12:00:00")
        (message,) = [text for text in texts if "Your version" in text]
        self.assertIn(f"Your version: {info.your_version}\n", message)
        self.assertIn(f"Latest version: {info.current_version} (2026-09-30)\n", message)

    def test_the_release_link_is_shown_and_opens_only_when_there_is_one(self):
        dialog, _texts = self._shown_dialog(release_url="https://example.invalid/r")
        (link,) = [
            label
            for label in dialog.findChildren(QtWidgets.QLabel)
            if "<a href" in label.text()
        ]
        self.assertEqual(
            link.text(),
            '<a href="https://example.invalid/r">View full release notes</a>',
        )
        self.assertTrue(link.openExternalLinks())
        _dialog, texts = self._shown_dialog()
        self.assertEqual([text for text in texts if "<a href" in text], [])

    def test_show_dialog_waits_for_the_answer(self):
        dialog = UpdateDialog(Mock(), None, VersionInfo("2", "1", True))
        self.addCleanup(delete, dialog)
        with patch.object(dialog, "exec") as waited:
            dialog.show_dialog()
        waited.assert_called_once_with()


_EXAMPLE = (
    "### Fixed\n"
    "\n"
    "* Cover Sheet and New Project save on SQL Server again. Saving no longer\n"
    'fails with "Object of type datetime is not JSON serializable" because of the\n'
    "bid date. If a save still cannot be sent, the dialog shows the error and\n"
    "stays open with your changes, and its edit lock is kept until you close it.\n"
    "* Drawings on a share you cannot reach no longer crash the app. When\n"
    "Windows rejects the network credentials for a server such as `\\\\AC-SERVER`,\n"
    "or the share, path or permission is unavailable, the page shows as\n"
    "unavailable (the bar says the file cannot be accessed and its tooltip gives\n"
    "the reason) while takeoffs and quantities keep working; the Cover Sheet opens\n"
    "and marks the file as inaccessible; and changes from other SQL Server users\n"
    "are still applied. The problem is logged once per file.\n"
)
_FIRST_ITEM = (
    "Cover Sheet and New Project save on SQL Server again. Saving no longer fails "
    'with "Object of type datetime is not JSON serializable" because of the bid '
    "date. If a save still cannot be sent, the dialog shows the error and stays "
    "open with your changes, and its edit lock is kept until you close it."
)
_SECOND_ITEM = (
    "Drawings on a share you cannot reach no longer crash the app. When Windows "
    "rejects the network credentials for a server such as \\\\AC-SERVER, or the "
    "share, path or permission is unavailable, the page shows as unavailable (the "
    "bar says the file cannot be accessed and its tooltip gives the reason) while "
    "takeoffs and quantities keep working; the Cover Sheet opens and marks the "
    "file as inaccessible; and changes from other SQL Server users are still "
    "applied. The problem is logged once per file."
)


class UpdateDialogMarkdownTests(unittest.TestCase):
    """The release notes are rendered as markdown in the real dialog widget."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _browser(self, **fields):
        dialog = UpdateDialog(Mock(), None, VersionInfo("2", "1", True, **fields))
        self.addCleanup(delete, dialog)
        browser = dialog.findChild(QtWidgets.QTextBrowser, "changelogBrowser")
        self.assertIsNotNone(browser)
        return browser

    @staticmethod
    def _blocks(browser):
        block = browser.document().begin()
        while block.isValid():
            yield block
            block = block.next()

    def _list_items(self, browser):
        return [
            (block.text(), block.textList().format().indent())
            for block in self._blocks(browser)
            if block.textList() is not None
        ]

    def test_wrapped_list_items_keep_their_continuation_lines(self):
        browser = self._browser(release_notes_markdown=_EXAMPLE)
        self.assertEqual(
            self._list_items(browser), [(_FIRST_ITEM, 1), (_SECOND_ITEM, 1)]
        )
        text = browser.toPlainText()
        self.assertNotIn("*", text)
        self.assertIn("\\\\AC-SERVER", text)
        self.assertIn('"Object of type datetime is not JSON serializable"', text)

    def test_crlf_and_lf_bodies_render_the_same(self):
        lf = self._browser(release_notes_markdown=_EXAMPLE).toPlainText()
        crlf = self._browser(
            release_notes_markdown=_EXAMPLE.replace("\n", "\r\n")
        ).toPlainText()
        self.assertEqual(crlf, lf)

    def test_dash_bullets_and_indented_continuation_lines(self):
        browser = self._browser(release_notes_markdown="- one\n  continued\n- two\n")
        self.assertEqual(self._list_items(browser), [("one continued", 1), ("two", 1)])

    def test_nested_and_ordered_lists(self):
        browser = self._browser(
            release_notes_markdown="- outer\n  - inner\n\n1. first\n2. second\n"
        )
        self.assertEqual(
            self._list_items(browser),
            [("outer", 1), ("inner", 2), ("first", 1), ("second", 1)],
        )
        ordered = [
            block.textList().format().style()
            for block in self._blocks(browser)
            if block.text() in ("first", "second")
        ]
        self.assertEqual(ordered, [QtGui.QTextListFormat.Style.ListDecimal] * 2)

    def test_headings_and_paragraphs_separated_by_blank_lines(self):
        browser = self._browser(
            release_notes_markdown=(
                "## 1.3.3\n\n### Fixed\n\nFirst line\nsame paragraph.\n\n"
                "Second paragraph.\n"
            )
        )
        self.assertEqual(
            [
                (block.text(), block.blockFormat().headingLevel())
                for block in self._blocks(browser)
            ],
            [
                ("1.3.3", 2),
                ("Fixed", 3),
                ("First line same paragraph.", 0),
                ("Second paragraph.", 0),
            ],
        )

    def test_bold_italic_inline_code_and_links(self):
        browser = self._browser(
            release_notes_markdown=(
                "**bold** *italic* `\\\\AC-SERVER\\share` "
                "[site](https://example.invalid/notes)\n"
            )
        )
        self.assertEqual(browser.toPlainText(), "bold italic \\\\AC-SERVER\\share site")
        html = browser.toHtml()
        self.assertIn("font-weight:700", html)
        self.assertIn("font-style:italic", html)
        self.assertIn('href="https://example.invalid/notes"', html)
        self.assertTrue(browser.openExternalLinks())

    def test_github_bare_links_and_strikethrough(self):
        browser = self._browser(
            release_notes_markdown="See https://example.invalid/notes and ~~old~~.\n"
        )
        self.assertEqual(
            browser.toPlainText(), "See https://example.invalid/notes and old."
        )
        html = browser.toHtml()
        self.assertIn('href="https://example.invalid/notes"', html)
        self.assertIn("line-through", html)

    def test_fenced_code_blocks_keep_their_text(self):
        browser = self._browser(
            release_notes_markdown='```\npath = "C:\\\\Jobs"\n  indented\n```\n'
        )
        self.assertEqual(browser.toPlainText(), 'path = "C:\\\\Jobs"\n  indented')
        self.assertIn("monospace", browser.toHtml())

    def test_html_in_the_notes_is_shown_as_text_never_rendered(self):
        browser = self._browser(
            release_notes_markdown="Raw <script>alert(1)</script> & <b>bold</b>\n"
        )
        self.assertEqual(
            browser.toPlainText(), "Raw <script>alert(1)</script> & <b>bold</b>"
        )
        html = browser.toHtml()
        self.assertNotIn("<script", html)
        self.assertNotIn("<b>bold", html)
        self.assertIn("&lt;script&gt;", html)

    def test_an_empty_or_missing_body_says_so(self):
        for fields in ({}, {"release_notes_markdown": ""}):
            with self.subTest(fields=fields):
                self.assertEqual(
                    self._browser(**fields).toPlainText(),
                    "No release notes are available for this version.",
                )


class UpdateDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = UpdateDialog(
            Mock(),
            None,
            VersionInfo("2", "1", True, release_url="https://example.invalid/"),
        )
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "Update Available", ["Update Available", "Changelog"]
        )
