import contextlib
import io
import json
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from tests.helpers.check_script import script_exit_code, write_files
from tools import check_ui_texts as guard

_FIRST_ARGUMENT_SINKS = (
    "AmbiguousComboIdentityError",
    "DatabaseCatalogError",
    "DatabaseMutationResult",
    "EditLeaseResult",
    "MutationExecutionResult",
    "ProgressDialog",
    "QAction",
    "QCheckBox",
    "QCommandLinkButton",
    "QGroupBox",
    "QLabel",
    "QListWidgetItem",
    "QMenu",
    "QProgressDialog",
    "QPushButton",
    "QRadioButton",
    "QStandardItem",
    "QTableWidgetItem",
    "QToolButton",
    "QTreeWidgetItem",
    "QueuedMutationResult",
    "UpdateConditionResultDto",
    "ValidationResult",
    "WriteReloadResult",
    "action_spec",
    "addAction",
    "addButton",
    "addItem",
    "addItems",
    "addMenu",
    "addRow",
    "addTab",
    "insertTab",
    "setAccessibleDescription",
    "setAccessibleName",
    "setButtonText",
    "setCancelButtonText",
    "setDetailedText",
    "setEditText",
    "setHeaderLabels",
    "setHorizontalHeaderLabels",
    "setInformativeText",
    "setLabelText",
    "setOkButtonText",
    "setPlaceholderText",
    "setPrefix",
    "setSpecialValueText",
    "setStatusTip",
    "setSuffix",
    "setTabText",
    "setTabToolTip",
    "setText",
    "setTitle",
    "setToolTip",
    "setVerticalHeaderLabels",
    "setWhatsThis",
    "setWindowTitle",
    "showMessage",
)
_SECOND_ARGUMENT_SINKS = (
    "confirm",
    "confirm_delete_conditions",
    "confirm_delete_page_with_contents",
    "confirm_multi_delete",
    "confirm_not_found",
    "confirm_save_discard_cancel",
    "confirm_save_with_warnings",
    "getDouble",
    "getExistingDirectory",
    "getInt",
    "getItem",
    "getOpenFileName",
    "getOpenFileNames",
    "getSaveFileName",
    "getText",
    "insertItem",
    "setItemText",
    "show_error",
    "show_info",
    "show_warning",
)
_TEXT_POSITIONS = {
    "context_command_state": 2,
    "ApplyOutcome": 2,
    "error_result": 1,
    "report": 2,
    "on_progress": 2,
    "_report": 2,
    "progress": 0,
    "progress_callback": 0,
}
_LOWER_TEXT_POSITIONS = {
    "on_progress": 2,
    "_report_progress": 1,
    "_report": 2,
    "progress": 0,
    "progress_callback": 0,
}
_FIRST_HELPER = """
class First:
    def _show(self, uid, message):
        show_error(self, TITLE, message)
    def run(self):
        self._show(1, "The first text.")
"""
_SECOND_HELPER = """
class Second:
    def _show(self, current, total, text):
        label.setText(text)
    def run(self):
        self._show(1, 2, "The second text.")
"""


class RepositoryUserTextGuardTests(unittest.TestCase):
    def test_presentation_has_no_user_facing_text_outside_texts_py(self):
        findings = guard.scan() + guard.scan_lower()
        allowlist = guard.load_allowlist()
        self.assertEqual(guard.violations(findings, allowlist), [])
        self.assertEqual(guard.stale_allowlist_entries(findings, allowlist), [])

    def test_every_allowlist_entry_names_a_file_a_text_and_a_reason(self):
        entries = json.loads(guard.ALLOWLIST.read_text(encoding="utf-8"))
        for entry in entries:
            self.assertEqual(set(entry), {"file", "text", "reason"})
            self.assertTrue(entry["reason"].strip())

    def test_the_command_line_check_reports_success(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = guard.main([])
        self.assertEqual(status, 0, output.getvalue())
        self.assertIn("No user-facing text outside texts.py", output.getvalue())


class UserTextDetectionTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_user_text(
                textwrap.dedent(source), "module.py"
            )
        ]

    def test_a_message_carried_by_an_outcome_or_reply_type_is_caught(self):
        cases = {
            "apply outcome positional": (
                'done(ApplyOutcome(False, None, f"The changeset is {status} and cannot be undone.", "invalid_state"))',
                ["The changeset is {} and cannot be undone."],
            ),
            "apply outcome keyword": (
                'ApplyOutcome(False, None, message="Rejected by the reviewer.", code="x")',
                ["Rejected by the reviewer."],
            ),
            "bridge error reply": (
                'return error_result("malformed", "Malformed request.")',
                ["Malformed request."],
            ),
            "bridge error reply keyword": (
                'return error_result(ERROR_TIMEOUT, message="No complete request was received in time.")',
                ["No complete request was received in time."],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)
        self.assertEqual(
            self.found(
                """
                ApplyOutcome(True, record, "", "")
                ApplyOutcome(False, None, MESSAGE, ERROR_INVALID_STATE)
                error_result(ERROR_MALFORMED, MALFORMED_REQUEST_MESSAGE)
                """
            ),
            [],
        )

    def test_text_joined_from_a_comprehension_or_list_is_caught(self):
        cases = {
            "generator through a local": (
                """
                lines = "\\n".join(f'Cannot delete "{name}" because it is in use.' for name, _ in items)
                show_warning(parent, TITLE, lines)
                """,
                ['Cannot delete "{}" because it is in use.'],
            ),
            "list comprehension inline": (
                'show_warning(parent, TITLE, ", ".join([f"Layer {n} is hidden." for n in names]))',
                ["Layer {} is hidden."],
            ),
            "joined literal list": (
                'show_info(parent, TITLE, "\\n".join(["First line.", MESSAGE]))',
                ["First line."],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)
        self.assertEqual(
            self.found('show_warning(parent, TITLE, "\\n".join(MESSAGES))'), []
        )

    def test_developer_context_and_logger_of_a_dialog_helper_are_not_user_text(self):
        source = """
        show_error(self, TITLE, MESSAGE, exc, context="Failed to save %s" % path)
        show_warning(self, TITLE, MESSAGE, context=f"Reload failed for {bid}", logger=log)
        show_error(self, TITLE, "Body text", exc, context="Developer detail")
        """
        self.assertEqual(self.found(source), ["Body text"])

    def test_each_kind_of_sink_is_caught(self):
        cases = {
            "message helper": (
                'show_warning(self, "Title", "Body text")',
                ["Title", "Body text"],
            ),
            "QMessageBox static": (
                'QtWidgets.QMessageBox.question(self, "Ask", "Really?")',
                ["Ask", "Really?"],
            ),
            "widget constructor": ('QtWidgets.QLabel("Name:")', ["Name:"]),
            "action constructor": ('QtGui.QAction("Undo", self)', ["Undo"]),
            "window title": ('self.setWindowTitle("Layers")', ["Layers"]),
            "tooltip": ('button.setToolTip("Delete layer")', ["Delete layer"]),
            "placeholder": ('edit.setPlaceholderText("Search")', ["Search"]),
            "status text": ('bar.showMessage("Saved")', ["Saved"]),
            "menu": ('menu.addMenu("Export")', ["Export"]),
            "menu action": ('menu.addAction("Copy")', ["Copy"]),
            "tab": ('tabs.addTab(page, "Preferences")', ["Preferences"]),
            "header": ('tree.setHeaderLabels(["Name", "Qty"])', ["Name", "Qty"]),
            "item": ('QtWidgets.QTreeWidgetItem(["Root"])', ["Root"]),
            "item columns by list concatenation": (
                'QtWidgets.QTreeWidgetItem(["New Folder"] + [""] * 7)',
                ["New Folder"],
            ),
            "combo item": ('combo.addItem("Solid", "solid")', ["Solid"]),
            "combo item after an icon call": (
                'combo.addItem(QtGui.QIcon(path), "Solid", "solid")',
                ["Solid"],
            ),
            "combo item after an icon name": (
                'combo.addItem(icon, "Ink", "ink")',
                ["Ink"],
            ),
            "combo item after an icon from a table": (
                'combo.addItem(icons.get(kind, "pencil"), "Ink")',
                ["Ink"],
            ),
            "combo item after an icon without data": (
                'combo.addItem(icon, "Ink")',
                ["Ink"],
            ),
            "inserted combo item": (
                'combo.insertItem(0, "Solid", "solid")',
                ["Solid"],
            ),
            "inserted combo item after an icon": (
                'combo.insertItem(0, icon, "Ink", "ink")',
                ["Ink"],
            ),
            "changed combo item": ('combo.setItemText(0, "Solid")', ["Solid"]),
            "inserted item by keyword": (
                'combo.insertItem(0, text="Solid")',
                ["Solid"],
            ),
            "file dialog": (
                'QFileDialog.getOpenFileName(self, "Open PDF", "", "PDF Files (*.pdf)")',
                ["Open PDF", "PDF Files (*.pdf)"],
            ),
            "input dialog": (
                'QInputDialog.getText(self, "Rename", "New name:")',
                ["Rename", "New name:"],
            ),
            "context menu spec": (
                'ContextMenuManager.action_spec(None, "Paste")',
                ["Paste"],
            ),
            "result message": (
                'EditLeaseResult(False, "The edit was cancelled.")',
                ["The edit was cancelled."],
            ),
            "progress dialog name": (
                'ProgressDialog("new database", task, parent=self)',
                ["new database"],
            ),
            "combo edit text": ('combo.setEditText(f"{count} pages")', ["{} pages"]),
            "context command fallback": (
                'context_command_state(state_fn, ACTION_SELECT_OVERLAY_IMAGE, "Select Overlay Image")',
                ["Select Overlay Image"],
            ),
            "result keyword": (
                'QueuedMutationResult(message="Saved later")',
                ["Saved later"],
            ),
            "exception the UI shows": (
                'raise DatabaseCatalogError("Setup failed.") from None',
                ["Setup failed."],
            ),
            "ambiguous combo exception": (
                'raise AmbiguousComboIdentityError(f"{text!r} matches two items.")',
                ["{} matches two items."],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)

    def test_an_item_text_from_a_call_or_an_icon_name_is_caught(self):
        for text in (
            'str("Open")',
            'names.get(key, "Open")',
            '", ".join(["Open"])',
            "icon_text",
            "self.icon_text",
        ):
            for call in (
                "setItemText(box.currentIndex(), {})",
                "setItemText(0, {})",
                "insertItem(box.count(), {})",
                "insertItem(0, {})",
                "addItem({})",
            ):
                with self.subTest(call=call, text=text):
                    source = f"""
                    class Panel:
                        icon_text = "Open"
                        def show(self, icon_text="Open"):
                            box.{call.format(text)}
                    """
                    self.assertEqual(self.found(source), ["Open"])

    def test_each_text_shape_is_caught(self):
        cases = {
            "f-string": (
                'show_info(self, "T", f"Deleted {name}.")',
                ["T", "Deleted {}."],
            ),
            "fallback": (
                'show_warning(self, "T", message or "It failed.")',
                ["T", "It failed."],
            ),
            "conditional": (
                'button.setText("Activate" if active else "Deactivate")',
                ["Activate", "Deactivate"],
            ),
            "concatenation": ('label.setText("Total: " + str(total))', ["Total: "]),
            "format receiver": (
                'label.setText("Pages: {count}".format(count=n))',
                ["Pages: {count}"],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)

    def test_each_indirect_shape_is_caught(self):
        cases = {
            "menu entries and menu titles": (
                """
                MENUS = {
                    "File": [
                        ("cmd", "Close", "unload_file"),
                        ("cascade", "Import", [("cmd", ".ost File...", "import_ost")]),
                        ("check", "Grayscale", "grayscale", "toggle"),
                        ("radio", "Solid", "solid", "set_mode"),
                        ("shared", "undo"),
                        ("sep",),
                    ]
                }
                """,
                ["File", "Close", "Import", ".ost File...", "Grayscale", "Solid"],
            ),
            "progress text keyword": (
                'ProgressDialog(path, task, parent=self, action_text="Importing")',
                ["Importing"],
            ),
            "label text keyword": (
                'run_with_progress(task, label_text="Pasting <b>{name}</b>...")',
                ["Pasting <b>{name}</b>..."],
            ),
            "color label keyword": (
                'build_menu(color_label="Select Font Color...")',
                ["Select Font Color..."],
            ),
            "display pairs": (
                'COLOR_CATEGORIES = ((COLOR_CATEGORY_TEXT, "Text"), (COLOR_CATEGORY_HOTLINK, "Hotlink"))',
                ["Text", "Hotlink"],
            ),
            "display items with constant or number keys": (
                """
                _STYLE_ITEMS = [(Condition.TYPE_LINEAR, "Linear"), (Condition.TYPE_AREA, "Area")]
                _SCALE_STYLES = ((1, "Architectural"), (2, "Civil"))
                _CHANGELOG_SECTION_ORDER = (("added", "Added"), ("fixed", "Fixed"))
                """,
                ["Linear", "Area", "Architectural", "Civil", "Added", "Fixed"],
            ),
            "progress report": (
                'reporter.report("bid data")',
                ["bid data"],
            ),
            "helper call inside a lambda": (
                """
                class Handler:
                    def _save(self, path, title, write):
                        show_warning(self, title, MESSAGE)
                    def go(self, path):
                        run(lambda done: self._save(path, "Job Statuses", done))
                """,
                ["Job Statuses"],
            ),
            "display options": (
                '_ROTATION_OPTIONS = ((0, "Original rotation"), (90, "90 (counterclockwise)"))',
                ["Original rotation", "90 (counterclockwise)"],
            ),
            "helper that wraps the text in str()": (
                """
                class Dialog:
                    def show_error(self, message):
                        self.error_label.setText(str(message))
                    def check(self):
                        self.show_error("Enter a valid number.")
                """,
                ["Enter a valid number."],
            ),
            "closure variable": (
                """
                def build(action):
                    enabled_tip = "Create a backout"
                    def refresh(on):
                        action.setToolTip(enabled_tip if on else DISABLED_TIP)
                    return refresh
                """,
                ["Create a backout"],
            ),
            "parameter default": (
                """
                class ColorButton:
                    def __init__(self, color, *, dialog_title="Select Color"):
                        self.dialog = QtWidgets.QColorDialog()
                        self.dialog.setWindowTitle(dialog_title)
                """,
                ["Select Color"],
            ),
            "attribute set from a parameter default": (
                """
                class ColorButton:
                    def __init__(self, color, *, dialog_title="Select Color"):
                        self._dialog_title = dialog_title
                    def pick(self):
                        dialog.setWindowTitle(self._dialog_title)
                """,
                ["Select Color"],
            ),
            "dialog title keyword": (
                'ColorButton(color, dialog_title="Text Color")',
                ["Text Color"],
            ),
            "action state text": (
                """
                def state(key):
                    return {"text": "Delete Page", "enabled": True, "tooltip": "Delete this page"}
                """,
                ["Delete Page", "Delete this page"],
            ),
            "display mapping": (
                '_STATE_LABELS = {"healthy": "SQL: CONNECTED", "conflicted": "SQL: CONFLICT"}',
                ["SQL: CONNECTED", "SQL: CONFLICT"],
            ),
            "message variable": (
                """
                def ask(parent, n):
                    msg = f"Delete {n} items?"
                    QtWidgets.QMessageBox.question(parent, TITLE, msg)
                """,
                ["Delete {} items?"],
            ),
            "message variable extended later": (
                """
                def ask(parent, name):
                    message = f"Remove {name}?"
                    if sql:
                        message += "\\n\\nOnly the saved connection is removed."
                    return confirm(parent, TITLE, message)
                """,
                ["Remove {}?", "\n\nOnly the saved connection is removed."],
            ),
            "argument of a helper that shows it": (
                """
                class Coordinator:
                    def _warn(self, title, message, critical=False):
                        show_warning(self, title, message)
                    def _refuse(self, title):
                        self._warn(title, MESSAGE)
                    def go(self):
                        self._warn("Layer Update", "Saved later.")
                        self._refuse("Delete Layer")
                        self._warn(title=TITLE, message="By keyword.")
                """,
                ["Layer Update", "Saved later.", "Delete Layer", "By keyword."],
            ),
            "constructor argument that is shown": (
                """
                class Banner:
                    def __init__(self, text, kind):
                        self.label = QtWidgets.QLabel(text)
                Banner("Read only", "warning")
                """,
                ["Read only"],
            ),
            "module constant": (
                """
                SAVE_LABEL = "Save Anyway"
                box.addButton(SAVE_LABEL, ROLE)
                """,
                ["Save Anyway"],
            ),
            "class constant": (
                """
                class Dialog:
                    _TITLE = "Job Statuses"
                    def build(self):
                        self.setWindowTitle(self._TITLE)
                """,
                ["Job Statuses"],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)

    def test_two_helpers_of_one_name_keep_their_own_text_positions(self):
        for source in (_FIRST_HELPER + _SECOND_HELPER, _SECOND_HELPER + _FIRST_HELPER):
            with self.subTest(source=source[:14]):
                self.assertEqual(
                    set(self.found(source)), {"The first text.", "The second text."}
                )

    def test_a_helper_of_a_taken_name_passes_its_text_on(self):
        source = """
        def _tell(uid, text):
            self._show(1, 2, text)
        _tell(1, "The passed text.")
        """
        for helpers in (_FIRST_HELPER + _SECOND_HELPER, _SECOND_HELPER + _FIRST_HELPER):
            with self.subTest(helpers=helpers[:14]):
                self.assertIn(
                    "The passed text.", self.found(helpers + textwrap.dedent(source))
                )

    def test_a_text_given_to_the_constructor_of_the_base_class_is_caught(self):
        base = """
        class Notice:
            def __init__(self, parent, message):
                label.setText(message)
        class Quiet:
            def __init__(self, parent, key):
                self.key = key
        """
        for bases, arguments, found in (
            ("QLabel", '"Open", parent', ["Open"]),
            ("QtWidgets.QLabel", '"Open", parent', ["Open"]),
            ("Mixin, QLabel", '"Open", parent', ["Open"]),
            ("Notice", 'parent, "Open"', ["Open"]),
            ("Unknown", 'parent, "Open"', ["Open"]),
            ("First, Second", 'parent, "Open"', ["Open"]),
            ("OpenError, Notice", 'parent, "Open"', ["Open"]),
            ("OpenError, QLabel", '"Open", parent', ["Open"]),
            ("ValueError, DatabaseCatalogError", '"Open", 1', ["Open"]),
            ("OpenError, ValueError", '"Bid not open", "Open"', []),
            ("", 'parent, "Open"', ["Open"]),
            ("Quiet", 'parent, "Open"', []),
            ("ValueError", '"Bid not open", "Open"', []),
            ("ApplyException", '"Bid not open", "Open"', []),
        ):
            with self.subTest(bases=bases):
                source = (
                    f"{textwrap.dedent(base)}class Shown({bases}):\n"
                    f"    def __init__(self):\n        super().__init__({arguments})\n"
                )
                self.assertEqual(self.found(source), found)

    def test_a_class_that_passes_its_arguments_on_does_not_hide_a_text(self):
        for signature, passed, arguments in (
            ("*args", "*args", 'parent, "Open"'),
            ("*args, **options", "*args, **options", 'parent, "Open"'),
            ("**options", "**options", 'message="Open"'),
            ("key, *args", "*args", 'key, "Open"'),
            ("message, *args", "*args", 'TITLE, "Open"'),
        ):
            source = f"""
            class Notice:
                def __init__(self, parent, message):
                    label.setText(message)
            class Forwarding(Notice):
                def __init__(self, {signature}):
                    super().__init__({passed})
            """
            shown = f"""
            class Shown(Forwarding):
                def __init__(self):
                    super().__init__({arguments})
            """
            for use in (shown, f"Forwarding({arguments})\n"):
                with self.subTest(signature=signature, use=use.strip()[:5]):
                    self.assertEqual(
                        self.found(textwrap.dedent(source) + textwrap.dedent(use)),
                        ["Open"],
                    )

    def test_a_function_that_takes_any_arguments_is_no_constructor(self):
        source = """
        class Notice:
            def __init__(self, parent, message):
                label.setText(message)
        def keep(text, *args):
            label.setText(text)
        keep(TITLE, "Open")
        """
        self.assertEqual(self.found(source), [])

    def test_only_the_constructor_of_the_base_class_is_read_as_such(self):
        for call in (
            'note("Open")',
            'self.note("Open")',
            'super().note("Open")',
            'Other.__init__(self, "Open")',
            'make().__init__("Open")',
        ):
            with self.subTest(call=call):
                source = (
                    f"class Shown(QLabel):\n    def __init__(self):\n        {call}\n"
                )
                self.assertEqual(self.found(source), [])

    def test_each_shape_of_a_helper_passes_its_text_on(self):
        for source in (
            'def tell(text=None):\n    label.setText(text)\ntell("Open")\n',
            (
                "class A:\n    @classmethod\n    def tell(cls, text):\n"
                '        label.setText(text)\nA.tell("Open")\n'
            ),
            'def tell():\n    label.setText("Open")\ntell()\n',
        ):
            with self.subTest(source=source):
                self.assertEqual(self.found(source), ["Open"])

    def test_a_static_message_box_and_a_result_keyword_show_their_text(self):
        sources = [
            f"QMessageBox.{name}({arguments})\n"
            for name in ("about", "critical", "information", "question", "warning")
            for arguments in ('p, "open", m', 'p, t, "open"')
        ] + [
            f'ValidationResult({keyword}="open")\n'
            for keyword in ("error", "message", "reason", "user_message")
        ]
        for source in sources:
            with self.subTest(source=source):
                self.assertEqual(self.found(source), ["open"])

    def test_indirect_names_that_hold_no_literal_text_are_not_flagged(self):
        source = """
        LABEL = TEXTS_LABEL
        STATUS_KEY = "status/visible"
        def build(self, name):
            msg = MESSAGE.format(name=name)
            show_warning(self, TITLE, msg)
            key = "window/geometry"
            settings.setValue(key, value)
        ROWS = (("north", NORTH_LABEL),)
        PAIRS = ((KIND_A, "a"),)
        _FORMAT_ITEMS = (("pdf", "pdf"), (KIND_B, "lower_key"))
        report("Saved later")
        def add_command(menu, label, action_key):
            return context_command_state(state_fn, action_key, label)
        add_command(menu, PASTE_LABEL, "paste")
        _KIND_LOG_LABELS = {KIND_A: "Composite page"}
        """
        self.assertEqual(self.found(source), [])

    def test_constants_contracts_and_wordless_text_are_not_flagged(self):
        source = """
        show_warning(self, TITLE, MESSAGE.format(name=name))
        label.setText(f"{percent}%")
        label.setText("")
        combo.addItem(LABEL, "solid")
        widget.setObjectName("conditionsTree")
        logger.warning("Failed to save %s", path)
        settings.setValue("window/geometry", value)
        raise ValueError(f"Unknown section cut: {cut!r}")
        """
        self.assertEqual(self.found(source), [])

    def test_a_text_is_followed_to_the_place_that_shows_it(self):
        cases = {
            "str call": ('label.setText(str("Open"))', ["Open"]),
            "parameter defaults": (
                """
                def show(first="Open", *, second="Close"):
                    label.setText(first)
                    label.setText(second)
                """,
                ["Open", "Close"],
            ),
            "annotated class constants": (
                """
                class Panel:
                    FIRST: str = "Open"
                    SECOND: str = "Close"
                    def show(self):
                        label.setText(self.FIRST)
                    def build(cls):
                        label.setText(cls.SECOND)
                """,
                ["Open", "Close"],
            ),
            "mapping that is replaced by its own value": (
                """
                names = {"open": "Open"}
                names = names.get(key)
                label.setText(names.get(key))
                """,
                ["Open"],
            ),
            "mapping that holds its own value": (
                """
                names = {"other": names.get(key), "open": "Open"}
                label.setText(names.get(key))
                """,
                ["Open"],
            ),
            "parameter in an expression": (
                """
                def show(uid, first, second, third):
                    label.setText(first or other)
                    label.setText(second if uid else other)
                    label.setText(third + other)
                show(1, "Open", "Close", "Save")
                """,
                ["Open", "Close", "Save"],
            ),
            "parameter that reaches a name built from itself": (
                """
                def show(text):
                    shown = text
                    shown = shown + other
                    label.setText(shown)
                show("Open")
                """,
                ["Open"],
            ),
            "attribute that a base class shows": (
                """
                class Base:
                    def show(self, cls):
                        label.setText(str(self.first))
                        label.setText(self.second or other)
                        label.setText(self.third if key else other)
                        label.setText(self.fourth + other)
                        label.setText(cls.fifth)
                class Panel(Base):
                    first = "Open"
                    second = "Close"
                    third = "Save"
                    fourth = "Copy"
                    left, right = 1, 2
                    def build(self):
                        self.fifth = "Paste"
                        self.unused = "hidden"
                        local = "hidden"
                        other.first = "hidden"
                        make().first = "hidden"
                """,
                ["Open", "Close", "Save", "Copy", "Paste"],
            ),
            "widget class defined after its subclass": (
                """
                class Row(Item): ...
                class Item(QLabel): ...
                Row("Open")
                """,
                ["Open"],
            ),
            "widget class defined twice": (
                """
                class Item(QLabel): ...
                class Item(QLabel): ...
                class Row(Item): ...
                Row("Open")
                """,
                ["Open"],
            ),
            "item after an icon": (
                """
                box.addItem(make(), "Open")
                box.addItem(self.icon, "Close")
                """,
                ["Open", "Close"],
            ),
            "item with a built text": (
                'box.addItem("Open {}".format(name), 1)',
                ["Open {}"],
            ),
            "menu named beside a shared entry": (
                'MENUS = {"File": [("shared", KEY)]}',
                ["File"],
            ),
            "menu named beside a separator": (
                'MENUS = {"File": [("sep", KEY)]}',
                ["File"],
            ),
            "menu beside other mappings": (
                'MENUS = {"File": [("cmd", 1)], **more, key: 2, 3: 4}',
                ["File"],
            ),
            "result keywords": (
                """
                ApplyOutcome(message="Open")
                error_result(message="Close")
                """,
                ["Open", "Close"],
            ),
            "first argument of a reporter": (
                'reporter.report("Open", "hidden")',
                ["Open"],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)

    def test_a_text_after_a_harmless_place_of_its_kind_is_caught(self):
        source = """
        first = "plain"
        second = "<b>Open file</b>"
        A_ITEMS = {"a": T}
        B_ITEMS = (("a", "Wall Area"),)
        name = f"{a}"
        name = f"{a or b or 'Unnamed'}"
        area = f"{a} of {b}"
        size = f"{a}{b} mm"
        path = f"{a}.pdf"
        file_name = f"{a} Plan.pdf"
        keep(value=f"{a} Wall")
        C_TITLE: str = "Open file"
        def build(): ...
        def file_name(a):
            return f"Plan {a}"
        def show(*, title="Close file"): ...
        """
        self.assertEqual(
            self.found(source),
            [
                "<b>Open file</b>",
                "Wall Area",
                "Unnamed",
                "{} of {}",
                "{}{} mm",
                "{} Plan.pdf",
                "{} Wall",
                "Open file",
                "Plan {}",
                "Close file",
            ],
        )

    def test_a_display_table_after_a_plain_tuple_is_caught(self):
        source = """
        sizes = (1, 2)
        B_ITEMS = (("a", "Wall Area"),)
        """
        self.assertEqual(self.found(source), ["Wall Area"])

    def test_the_other_arguments_of_an_input_or_file_dialog_are_not_flagged(self):
        for arguments, names in (
            (
                '"hidden", TITLE, LABEL, "hidden"',
                ("getDouble", "getInt", "getItem", "getText"),
            ),
            (
                '"hidden", TITLE, "hidden", FILTER, "hidden"',
                ("getExistingDirectory", "getOpenFileNames", "getSaveFileName"),
            ),
        ):
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(self.found(f"Dialog.{name}({arguments})"), [])

    def test_arguments_and_values_that_no_place_shows_are_not_flagged(self):
        source = """
        calls[0]("hidden")
        box.addItem()
        box.addItem(self.count, "hidden")
        label.setText(first + (second * "hidden"))
        label.setText(names.pop("a", "hidden"))
        label.setText(make(1), str(), str(a, b), names.str("hidden"), {}.get("hidden"))
        label.setText(make().get("hidden"), names.get(), names.join(), "hidden".lower())
        label.setText(make().b, calls[0].c, a.b.c, self.d)
        label.setText(other, name="hidden")
        reporter.close("hidden")
        box.warning(self, "hidden")
        QMessageBox.other(self, "hidden")
        show_error("hidden", TITLE)
        show_error(self, TITLE, logger="hidden")
        EditLeaseResult(status="hidden")
        other.keep("The bid is not open.")
        total = first
        total -= "hidden"
        label.setText(total)
        def outer():
            def inner():
                local = "hidden"
            label.setText(local)
        class Panel:
            state = "hidden"
            def show_state(self, text):
                label.setText(text)
                label.setText(other.state)
        Panel("hidden")
        class Row(bases[0], metaclass=Meta): ...
        """
        self.assertEqual(self.found(source), [])

    def test_names_and_tables_that_hold_no_display_text_are_not_flagged(self):
        source = """
        OTHER = {"a": "Wall Area"}
        other.A_LABELS = {"a": "Wall Area"}
        A_ITEMS = (("a", "Wall Area", 3), (make(), "Wall Area"), ("a", T))
        MENUS = {"File": [("other", T)]}
        MENUS = {"File": [1, (), (key, 1), (3, 1)], "Edit": 2}
        A_TITLE = "{a} {b}"
        A_TITLE = "1 / 2"
        A_TITLE = "Wall \\\\s Area"
        A_TITLE = "Wall \\\\d Area"
        A_TITLE = "Wall \\\\w Area"
        A_TITLE = "Wall \\\\b Area"
        A_TITLE = "Wall \\\\S Area"
        A_TITLE = "Wall \\\\D Area"
        A_TITLE = "Wall \\\\W Area"
        A_TITLE = "Wall [^ab] Area"
        A_TITLE = make("Two words")
        A_TITLE = other.tuple("Two words")
        x_TITLE = "Two words"
        keep(name="1 2")
        raise KeyError(name="Two words")
        raise KeyError({"title": "Two words"})
        row = {"title": names.get("a"), "label": names.get("a", 3)}
        row = {"text": T, "name": get("a", "Two words")}
        row = {"message": names.pop("a", "Two words"), "caption": names.get("Two words")}
        class Row:
            size: str = "Two words"
            row.title: str = "Two words"
            name: str
        """
        self.assertEqual(self.found(source), [])

    def test_built_texts_without_a_word_for_people_are_not_flagged(self):
        source = """
        page = "<style>\\ncolor red\\n</style><br>"
        page = "<b>a</b>b"
        page = "a{{ slot }}b<br>"
        page = "a<style>x</style>b<br>"
        page = "<script>let words</script><br>"
        page = "<STYLE>color red</style><br>"
        page = "<b>{bid_name}</b>"
        clock.strftime()
        clock.strftime(pattern)
        clock.strftime(3)
        clock.strftime("%H:%Mh")
        name = f"Bid {a}" or other
        name = other and f"Bid {a}"
        name = other or f"Bid "
        name = f"{a or 3}{a or b}{a and 'Open'}{a or ''}"
        file_name = 1
        file_name = f"{a}.{b}.pdf"
        raise
        """
        self.assertEqual(self.found(source), [])

    def test_texts_py_itself_is_never_scanned(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder) / "presentation"
            (root / "dialogs").mkdir(parents=True)
            (root / "texts.py").write_text(
                'X = QLabel("Allowed here")\n', encoding="utf-8"
            )
            (root / "dialogs" / "texts.py").write_text(
                'QLabel("Not the texts module")\n', encoding="utf-8"
            )
            (root / "dialogs" / "a.py").write_text(
                'button.setToolTip("New literal")\n', encoding="utf-8"
            )
            findings = guard.scan(root, Path(folder))
        self.assertEqual(
            sorted((path, text) for path, _line, text in findings),
            [
                ("presentation/dialogs/a.py", "New literal"),
                ("presentation/dialogs/texts.py", "Not the texts module"),
            ],
        )


class SubclassAttributeTests(unittest.TestCase):
    def test_a_subclass_value_for_an_attribute_the_base_class_shows_is_caught(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder) / "presentation"
            root.mkdir()
            (root / "base.py").write_text(
                "class Base:\n"
                "    _delete_title = BASE_TITLE\n"
                "    def confirm(self):\n"
                "        show_warning(self, self._delete_title, MESSAGE)\n",
                encoding="utf-8",
            )
            (root / "child.py").write_text(
                "class Child(Base):\n"
                '    _delete_title = "Delete Job Status"\n'
                '    _name_col = "name"\n',
                encoding="utf-8",
            )
            findings = guard.scan(root, Path(folder))
        self.assertEqual(
            [(path, text) for path, _line, text in findings],
            [("presentation/child.py", "Delete Job Status")],
        )


class LowerLayerUserTextTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_lower_user_text(
                textwrap.dedent(source), "module.py"
            )
        ]

    def test_each_lower_layer_shape_is_caught(self):
        cases = {
            "exception message for people": (
                'raise DatabaseCatalogError("The database could not be opened. Close it and try again.")',
                ["The database could not be opened. Close it and try again."],
            ),
            "f-string exception message": (
                'raise ChangesetError(f"The changeset is {status} and cannot be applied.")',
                ["The changeset is {} and cannot be applied."],
            ),
            "user-result keyword": (
                'return MutationExecutionResult(False, message="The bid is locked.")',
                ["The bid is locked."],
            ),
            "error factory": (
                'return create_error_result(message="Failed to save the condition.")',
                ["Failed to save the condition."],
            ),
            "user message field": (
                'QueuedMutationResult(success=False, user_message="Reload the database before retrying.")',
                ["Reload the database before retrying."],
            ),
            "returned reason": (
                (
                    "def unavailable_reason(locator):\n    if not locator:\n"
                    '        return "Select a database first."\n    return ""'
                ),
                ["Select a database first."],
            ),
            "returned user message": (
                'def blocked_message(self):\n    return f"Close {self.name} before compacting."',
                ["Close {} before compacting."],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)

    def test_a_sentence_that_names_code_is_not_for_people(self):
        for code in (
            "bid_uid",
            "loadData",
            "a=b",
            "a<b",
            "a>b",
            "open()",
            "a::b",
            "row.close(now)",
        ):
            with self.subTest(code=code):
                source = f'raise ValueError("The {code} call is not known.")'
                self.assertEqual(self.found(source), [])

    def test_a_notes_tag_warning_message_is_caught_even_when_it_quotes_syntax(self):
        source = (
            """
        warnings.append(TagWarning("unexpected_text", "", f'{label}: "{token}" is not a key=value """
            """argument and is ignored.'))
        warnings.append(TagWarning(code, key.name, message=f"More than one [{name}] tag; the first one is used."))
        TagWarning(code, key.name, MESSAGE)
        """
        )
        self.assertEqual(
            self.found(source),
            [
                '{}: "{}" is not a key=value argument and is ignored.',
                "More than one [{}] tag; the first one is used.",
            ],
        )

    def test_a_message_passed_to_an_error_or_result_factory_is_caught(self):
        source = """
        def _session_error(message):
            return SqlInfrastructureError(SqlErrorDetails(SqlErrorCode.SESSION_EXPIRED, message))
        class Proposals:
            def _assumption(self, position, reason, impact=None):
                return ChangesetAssumption(uid=f"a{position}", reason=reason)
            def run(self):
                self._assumption(1, "The slab thickness was not given.")
                raise _session_error("The SQL collaboration session expired. Reconnect before editing.")
                _session_error(MESSAGE)
                self._assumption(2, REASON)
        """
        self.assertEqual(
            self.found(source),
            [
                "The slab thickness was not given.",
                "The SQL collaboration session expired. Reconnect before editing.",
            ],
        )

    def test_a_people_sentence_in_an_error_a_factory_returns_is_caught(self):
        source = """
        def database_busy() -> ValueError:
            return ValueError("The database could not be opened right now.")
        def session_expired(message) -> SqlInfrastructureError:
            return SqlInfrastructureError(
                SqlErrorDetails(SqlErrorCode.SESSION_EXPIRED, "Reconnect before editing the bid.")
            )
        def page_missing(page_uid) -> ValueError:
            return ValueError(f"Page {page_uid} does not exist")
        def build_message() -> str:
            return ValueError
        """
        self.assertEqual(
            self.found(source),
            [
                "The database could not be opened right now.",
                "Reconnect before editing the bid.",
            ],
        )

    def test_a_factory_defined_in_another_module_is_followed(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            package = root / "ost_visualizer" / "infrastructure"
            package.mkdir(parents=True)
            (package / "errors.py").write_text(
                "def sql_schema_mismatch(message):\n"
                "    return SqlInfrastructureError(SqlErrorDetails(SqlErrorCode.SCHEMA_MISMATCH, message))\n",
                encoding="utf-8",
            )
            (package / "writer.py").write_text(
                "def check(resource):\n"
                "    raise sql_schema_mismatch(f'The current SQL schema does not support {resource}.')\n",
                encoding="utf-8",
            )
            findings = guard.scan_lower(root)
        self.assertEqual(
            [(path, text) for path, _line, text in findings],
            [
                (
                    "ost_visualizer/infrastructure/writer.py",
                    "The current SQL schema does not support {}.",
                )
            ],
        )

    def test_a_message_looked_up_in_a_local_mapping_is_caught(self):
        source = """
        def lock_error(owner, kind):
            messages = {
                "item_owner": f"This item is being edited by {owner}.",
                "token_expired": "A required SQL edit lock expired before the write.",
            }
            raise SqlInfrastructureError(
                SqlErrorDetails(SqlErrorCode.LOCKED, messages.get(kind, "SQL edit-lock validation failed."))
            )
        """
        self.assertEqual(
            self.found(source),
            [
                "This item is being edited by {}.",
                "A required SQL edit lock expired before the write.",
                "SQL edit-lock validation failed.",
            ],
        )

    def test_contracts_logs_and_developer_diagnostics_are_not_flagged(self):
        source = """
        raise ValueError("ref_no must be positive")
        raise RuntimeError(f"Unknown section cut: {cut!r}")
        raise KeyError("BidUID")
        logger.warning("The database could not be opened. Close it and try again.")
        cursor.execute("SELECT [UID] FROM [Bids] WHERE [BidUID] = ?")
        raise DatabaseCatalogError(SHARED_MESSAGE.format(name=name))
        return Result(message=f"{table}.UID={uid} is malformed.")
        def unavailable_reason(self):
            return f"{self.table}.UID={self.uid} is malformed."
        """
        self.assertEqual(self.found(source), [])

    def test_the_repository_lower_layers_have_no_user_text_outside_the_shared_module(
        self,
    ):
        findings = guard.scan_lower()
        self.assertEqual(guard.violations(findings, guard.load_allowlist()), [])


class ErrorDialogGuardTests(unittest.TestCase):
    def found(self, source, path="ost_visualizer/presentation/handlers/module.py"):
        return [
            kind
            for _path, _line, kind in guard.find_unlogged_error_dialogs(
                textwrap.dedent(source), path
            )
        ]

    def test_each_direct_error_box_shape_is_caught(self):
        cases = {
            "static warning": (
                "QtWidgets.QMessageBox.warning(self, TITLE, MESSAGE)",
                ["QMessageBox.warning"],
            ),
            "static critical": (
                "QtWidgets.QMessageBox.critical(self, TITLE, MESSAGE)",
                ["QMessageBox.critical"],
            ),
            "imported class static": (
                "QMessageBox.critical(None, TITLE, str(exc))",
                ["QMessageBox.critical"],
            ),
            "constructed with an error icon": (
                "box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Critical, TITLE, MESSAGE)",
                ["QMessageBox.Icon.Critical"],
            ),
            "error icon set later": (
                "box.setIcon(QtWidgets.QMessageBox.Icon.Warning)",
                ["QMessageBox.Icon.Warning"],
            ),
            "error icon in a mapping": (
                'ICONS = {"error": QtWidgets.QMessageBox.Icon.Critical}',
                ["QMessageBox.Icon.Critical"],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)

    def test_helpers_questions_logged_notices_and_the_helper_module_pass(self):
        self.assertEqual(
            self.found(
                """
                show_error(self, TITLE, MESSAGE, exc)
                show_warning(self, TITLE, MESSAGE)
                QtWidgets.QMessageBox.question(self, TITLE, MESSAGE)
                QtWidgets.QMessageBox.information(self, TITLE, MESSAGE)
                box.setIcon(QtWidgets.QMessageBox.Icon.Information)
                box.warning(self, TITLE, MESSAGE)
                level = Severity.Critical
                badge.set_state(MonitorState.Warning)
                """
            ),
            [],
        )
        self.assertEqual(
            self.found(
                """
                box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
                log_user_notice(logging.WARNING, TITLE, box.text())
                """
            ),
            [],
        )
        self.assertEqual(
            self.found(
                "QtWidgets.QMessageBox.critical(parent, title, message)",
                path="ost_visualizer/presentation/utils/messagebox.py",
            ),
            [],
        )

    def test_the_repository_has_no_error_box_outside_the_logging_helper(self):
        findings = guard.scan_error_dialogs()
        allowlist = guard.load_error_dialog_allowlist()
        self.assertEqual(allowlist, set())
        self.assertEqual(guard.error_dialog_violations(findings, allowlist), [])

    def test_an_error_dialog_allowlist_entry_needs_a_reason(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "allow.json"
            path.write_text(
                json.dumps(
                    [{"file": "a.py", "kind": "QMessageBox.warning", "reason": ""}]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                guard.load_error_dialog_allowlist(path)
            path.write_text(
                json.dumps(
                    [
                        {
                            "file": "a.py",
                            "kind": "QMessageBox.warning",
                            "reason": "Crash reporter",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                guard.load_error_dialog_allowlist(path),
                {("a.py", "QMessageBox.warning")},
            )
        findings = [
            ("a.py", 3, "QMessageBox.warning"),
            ("b.py", 9, "QMessageBox.critical"),
        ]
        self.assertEqual(
            guard.error_dialog_violations(findings, {("a.py", "QMessageBox.warning")}),
            [("b.py", 9, "QMessageBox.critical")],
        )

    def test_the_command_line_check_names_a_stale_allowlist_entry(self):
        kept, gone = ("a.py", "QMessageBox.warning"), ("b.py", "QMessageBox.critical")
        output = io.StringIO()
        with (
            patch.object(guard, "scan", return_value=[]),
            patch.object(guard, "scan_lower", return_value=[]),
            patch.object(guard, "scan_duplicate_texts", return_value=[]),
            patch.object(guard, "scan_log_texts", return_value=[]),
            patch.object(guard, "load_allowlist", return_value=set()),
            patch.object(
                guard, "scan_error_dialogs", return_value=[(kept[0], 4, kept[1])]
            ),
            patch.object(
                guard, "load_error_dialog_allowlist", return_value={kept, gone}
            ),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(guard.main([]), 1)
        self.assertIn(
            "b.py: allowlisted text no longer present: 'QMessageBox.critical'",
            output.getvalue(),
        )
        self.assertNotIn("a.py", output.getvalue())

    def test_the_command_line_check_fails_on_a_direct_error_box(self):
        output = io.StringIO()
        with (
            patch.object(guard, "scan", return_value=[]),
            patch.object(guard, "scan_lower", return_value=[]),
            patch.object(
                guard,
                "scan_error_dialogs",
                return_value=[
                    ("ost_visualizer/presentation/x.py", 4, "QMessageBox.critical")
                ],
            ),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(guard.main([]), 1)
        self.assertIn(
            "ost_visualizer/presentation/x.py:4: error dialog outside the logging "
            "helper: QMessageBox.critical",
            output.getvalue(),
        )


class AllowlistTests(unittest.TestCase):
    def write(self, folder, entries):
        path = Path(folder) / "allow.json"
        path.write_text(json.dumps(entries), encoding="utf-8")
        return path

    def test_an_allowlisted_text_passes_and_a_missing_one_is_stale(self):
        findings = [("presentation/a.py", 3, "Kept"), ("presentation/a.py", 4, "New")]
        allowlist = {("presentation/a.py", "Kept"), ("presentation/b.py", "Gone")}
        self.assertEqual(
            guard.violations(findings, allowlist), [("presentation/a.py", 4, "New")]
        )
        self.assertEqual(
            guard.stale_allowlist_entries(findings, allowlist),
            [("presentation/b.py", "Gone")],
        )

    def test_an_entry_without_a_reason_is_refused(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = self.write(folder, [{"file": "a.py", "text": "X", "reason": " "}])
            with self.assertRaises(ValueError):
                guard.load_allowlist(path)
            path = self.write(
                folder, [{"file": "a.py", "text": "X", "reason": "Brand name"}]
            )
            self.assertEqual(guard.load_allowlist(path), {("a.py", "X")})

    def test_each_list_refuses_an_entry_that_does_not_name_a_reason(self):
        entry = {"file": "a.py", "text": "X", "kind": "Y"}
        with tempfile.TemporaryDirectory() as folder:
            for load, name in (
                (guard.load_allowlist, "X"),
                (guard.load_log_text_baseline, "X"),
                (guard.load_error_dialog_allowlist, "Y"),
            ):
                with self.subTest(load=load.__name__):
                    with self.assertRaises(ValueError):
                        load(self.write(folder, [entry]))
                    path = self.write(folder, [{**entry, "reason": "Brand name"}])
                    self.assertEqual(load(path), {("a.py", name)})

    def test_the_command_line_check_fails_on_a_new_literal_and_names_it(self):
        with (
            patch.object(
                guard, "scan", return_value=[("presentation/a.py", 7, "Fresh text")]
            ),
            patch.object(guard, "load_allowlist", return_value=set()),
        ):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(guard.main([]), 1)
        self.assertIn(
            "presentation/a.py:7: user-facing text outside texts.py: 'Fresh text'",
            output.getvalue(),
        )


class LowerLayerTextPositionTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_lower_user_text(
                textwrap.dedent(source), "module.py"
            )
        ]

    def test_a_sentence_returned_collected_appended_assigned_or_defaulted_is_caught(
        self,
    ):
        cases = {
            "returned tuple": (
                'def gap_text(g):\n    return (f"{g} in", f"The outline was closed across a {g} in gap.")',
                ["The outline was closed across a {} in gap."],
            ),
            "list element": (
                'warnings = [("opening", f"The region runs through a {w} in opening; check the outline.")]',
                ["The region runs through a {} in opening; check the outline."],
            ),
            "mapping value": (
                (
                    'REASONS = {"pen": "No stroke width stands clearly above the '
                    'lightest lines, so no filter was applied."}'
                ),
                [
                    "No stroke width stands clearly above the lightest lines, so no filter was applied."
                ],
            ),
            "appended warning": (
                'warnings.append(f"{name} affected pages truncated to {limit} of {total} pages.")',
                ["{} affected pages truncated to {} of {} pages."],
            ),
            "assigned message": (
                'message = f"SQL collaboration cleanup failed for {database_id}."',
                ["SQL collaboration cleanup failed for {}."],
            ),
            "module constant": (
                (
                    'SKIPPED_REASON = ("This region was not checked for openings, '
                    '"\n    "so it may merge two areas; check the outline.")'
                ),
                [
                    "This region was not checked for openings, so it may merge two areas; check the outline."
                ],
            ),
            "parameter default": (
                (
                    "class Conflict(Exception):\n"
                    '    def __init__(self, *, message: str = "This item changed '
                    'in another session. Reload it before saving."):\n        pass'
                ),
                ["This item changed in another session. Reload it before saving."],
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.found(source), expected)

    def test_an_unpunctuated_result_text_or_a_progress_step_is_caught(self):
        source = """
        result = FileLoadResultDto(error_message=ops.last_error or "Failed to unload file")
        LicenseFailureResponse(server_message="Network error")
        on_progress(1, 1, "Writing OST")
        self._report_progress(progress_callback, "database file")
        ExportResultDto(error_message=f"Unknown export format: {name}")
        """
        self.assertEqual(
            self.found(source),
            [
                "Failed to unload file",
                "Network error",
                "Writing OST",
                "database file",
                "Unknown export format: {}",
            ],
        )

    def test_a_text_in_each_lower_position_is_caught_after_a_harmless_one(self):
        source = """
        logger.info("Loading")
        found.append("The bid is not open.")
        panel.error({"key": "The page is not open."})
        logger.keep({"key": "The layer is not open."})
        notes.append(f"the {name} closed.")
        raise BidError(f"{name} is not open.")
        Result(message=f"{name} locked")
        TagWarning(1, 2, f"{name} wall")
        TagWarning(1, 2, message="two words")
        LockDetails(1, note="Locked: ")
        progress("Loading", 3)
        progress_callback("Saving", 3)
        """
        self.assertEqual(
            self.found(source),
            [
                "The bid is not open.",
                "The page is not open.",
                "The layer is not open.",
                "the {} closed.",
                "{} is not open.",
                "{} locked",
                "{} wall",
                "two words",
                "Locked: ",
                "Loading",
                "Saving",
            ],
        )

    def test_a_result_text_held_in_a_name_is_caught(self):
        for keyword in ("server_message", "user_message"):
            for source in (
                f'text = "Locked by"\nResult({keyword}=text)\n',
                f'def f():\n    text = "Locked by"\n    return Result({keyword}=text)\n',
            ):
                with self.subTest(source=source):
                    self.assertEqual(self.found(source), ["Locked by"])

    def test_a_factory_passes_its_text_on_through_each_result_keyword(self):
        for keyword in ("error", "error_message", "message", "user_message"):
            with self.subTest(keyword=keyword):
                source = (
                    f"def fail(cls, text):\n    return Result({keyword}=text)\n"
                    'x.fail(make() or "The bid is not open.")\n'
                )
                self.assertEqual(self.found(source), ["The bid is not open."])

    def test_texts_beside_the_lower_positions_are_not_flagged(self):
        source = """
        state = "Is open."
        state = "The my_name value is bad."
        Result(error="Locked")
        Result(error="Locked by my_name")
        raise make("The bid is not open.")
        raise BidError(make("The bid is not open."))
        TagWarning(1, 2, other="two words")
        lists[0].append("not open now.")
        notes.keep("not open now.")
        notes.append("open now.")
        notes.append("not my_name open now.")
        logger.info({"key": "The bid is not open."})
        other.keep("The bid is not open.")
        progress(f"{name}")
        on_progress(1, 2)
        def fail(text):
            return Result(other=text)
        fail("The bid is not open.")
        def refuse(uid, text):
            return Result(message=text)
        refuse("The bid is not open.", 1)
        refuse(1, text=2, other="The bid is not open.")
        def other():
            return "Locked by: "
        raise
        """
        self.assertEqual(self.found(source), [])

    def test_a_warning_or_note_written_for_people_into_a_list_is_caught(self):
        source = """
        warnings.append(
            f"[crane]: a trolley position of {pct:g}% is outside 0% to 100% of "
            "its travel; the jib tip end is used."
        )
        self.notes.append("[crane]: hook and hookheight are both given; hookheight is used.")
        messages.insert(0, f"{label} bid contains duplicate values here.")
        """
        self.assertEqual(
            self.found(source),
            [
                "[crane]: a trolley position of {}% is outside 0% to 100% of its travel; the jib tip end is used.",
                "[crane]: hook and hookheight are both given; hookheight is used.",
                "{} bid contains duplicate values here.",
            ],
        )

    def test_developer_entries_and_constants_in_lists_are_not_flagged(self):
        source = """
        warnings.append(WARNING.format(label=label))
        warnings.append(code)
        issues.append(f"{table}.UID={uid} occurs twice in the table.")
        notes.append("mast")
        warnings.append("mast section count")
        steps.append(("clean up the plan view", plan.cleanup))
        """
        self.assertEqual(self.found(source), [])

    def test_a_one_word_step_or_a_step_under_another_callback_name_is_caught(self):
        source = """
        self._report_progress(progress_callback, "finalizing")
        progress("Creating database")
        progress_callback("schema tables")
        progress(STEP)
        progress(0.5)
        """
        self.assertEqual(
            self.found(source), ["finalizing", "Creating database", "schema tables"]
        )

    def test_a_default_file_name_built_from_words_is_caught(self):
        source = """
        def _prepare_export_filename(ext, bid, pages, remaining):
            return f"{bid} - {pages[0]} + {pages[1]} + {remaining} more.{ext}"
        def default_file_name(bid):
            return f"{bid} Summary.csv"
        def _temp_filename(stem, ext):
            return f"{stem}.{ext}"
        """
        self.assertEqual(
            self.found(source), ["{} - {} + {} + {} more.{}", "{} Summary.csv"]
        )

    def test_a_fallback_display_name_built_from_a_word_is_caught(self):
        source = """
        name = row.name or f"Project {uid}"
        label = bid.name if bid.name else f"Bid {uid}"
        mesh = condition.name if condition.name else f"Condition_{uid}"
        other = row.name or EMPLOYEE_LABEL.format(uid=uid)
        """
        self.assertEqual(self.found(source), ["Project {}", "Bid {}"])

    def test_empty_constant_and_lowercase_result_codes_are_not_flagged(self):
        source = """
        FileLoadResultDto(error_message="")
        Result(message=MESSAGE.format(name=name))
        Result(error=failure or "not retryable")
        """
        self.assertEqual(self.found(source), [])

    def test_logs_labels_comparisons_and_calls_in_those_positions_are_not_flagged(
        self,
    ):
        source = '''
        def describe():
            """Return the summary that the review shows."""
            logger.warning("The cache could not be read, so it was rebuilt.")
            labels = ["leak check skipped", "Page navigation"]
            if name == "The default condition name.":
                pass
            steps = [("clean up the plan view", plan.cleanup)]
            error = SidecarWriteRefused(f"The AI sidecar is {status}; nothing was written.")
            return SUMMARY_TEXT.format(count=count)
        '''
        self.assertEqual(self.found(source), [])


class LowerLayerBuiltTextTests(unittest.TestCase):
    def found(self, source, relative_path):
        return [
            text
            for _path, _line, text in guard.find_lower_user_text(
                textwrap.dedent(source), relative_path
            )
        ]

    def test_a_word_appended_after_a_value_is_caught_in_the_application_layer(self):
        source = """
        values[SLOPE] = f"{rise}/{run} Pitch"
        def distance(value):
            return f"{value:,.2f} mm"
        """
        self.assertEqual(
            self.found(source, "ost_visualizer/application/services/caption.py"),
            ["{}/{} Pitch", "{} mm"],
        )
        self.assertEqual(
            self.found(source, "ost_visualizer/domain/entities/tower_crane_spec.py"),
            [],
        )
        self.assertEqual(
            self.found(source, "ost_visualizer/infrastructure/parsers/position.py"),
            [],
        )

    def test_an_application_path_is_known_in_each_form(self):
        for path in ("application/a.py", "ost_visualizer\\application\\a.py"):
            with self.subTest(path=path):
                self.assertEqual(self.found('x = f"{a} mm"\n', path), ["{} mm"])

    def test_a_default_file_name_assigned_to_a_variable_is_caught_in_every_layer(
        self,
    ):
        source = """
        file_name = f"{stamp} Backup.mdb"
        filename = f"{stamp}.mdb"
        """
        for layer in ("domain", "application", "infrastructure"):
            with self.subTest(layer=layer):
                self.assertEqual(
                    self.found(source, f"ost_visualizer/{layer}/module.py"),
                    ["{} Backup.mdb"],
                )

    def test_a_fallback_word_in_a_lower_layer_diagnostic_is_not_flagged(self):
        source = """
        detail = f"{error} [{', '.join(flags) or 'not retryable'}]"
        """
        self.assertEqual(
            self.found(source, "ost_visualizer/application/services/coordinator.py"),
            [],
        )


class PresentationAppendedTextTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_user_text(
                textwrap.dedent(source), "module.py"
            )
        ]

    def test_a_sentence_appended_to_a_message_list_is_caught(self):
        source = """
        lines = []
        lines.append(f"Successfully imported {count} project files into the database.")
        lines.insert(0, "Imported as orphaned because the bid cannot be used as an import target.")
        show_info(self, TITLE, "\\n".join(lines))
        """
        self.assertEqual(
            self.found(source),
            [
                "Successfully imported {} project files into the database.",
                "Imported as orphaned because the bid cannot be used as an import target.",
            ],
        )

    def test_a_progress_step_reported_by_an_exporter_is_caught(self):
        source = """
        report(index, total, f"Collecting {Path(source_path).name}")
        on_progress(idx + 1, total, page.name or "Untitled page")
        """
        self.assertEqual(self.found(source), ["Collecting {}", "Untitled page"])

    def test_a_text_passed_through_a_text_keyword_is_caught(self):
        source = """
        Dialog(accept_button_text="OK" if menu_mode else "Select")
        Panel(empty_title="No Pages", hint_tooltip="Drag to pan", name_label="Name:")
        Dialog(accept_button_text=BUTTON_OK, object_name="okButton")
        """
        self.assertEqual(
            self.found(source), ["OK", "Select", "No Pages", "Drag to pan", "Name:"]
        )

    def test_a_step_under_another_callback_name_or_a_built_name_is_caught(self):
        source = """
        _report(2, 4, "Writing metadata")
        progress("Rendering pages")
        def prepare_filename(bid, page):
            return f"{bid} - {page} Plan.pdf"
        label = page.name or f"Page {index}"
        """
        self.assertEqual(
            self.found(source),
            ["Writing metadata", "Rendering pages", "{} - {} Plan.pdf", "Page {}"],
        )

    def test_a_fallback_word_inside_a_built_text_is_caught(self):
        source = """
        label = f"AI: {changeset.summary or 'takeoffs'}"
        other = f"AI: {changeset.summary or AI_TAKEOFFS}"
        logger.info("%s", f"{reason or 'unknown'}")
        """
        self.assertEqual(self.found(source), ["takeoffs"])

    def test_a_default_file_name_assigned_to_a_variable_is_caught(self):
        source = """
        default_filename = f"{bid_name} - {first_page_name}"
        default_filename = f"{default_filename}{PDF_EXTENSION}"
        file_name = f"{stamp}.mdb"
        filename = f"{bid_name}.{extension}"
        target = f"{bid_name} - {page_name}"
        """
        self.assertEqual(self.found(source), ["{} - {}"])

    def test_a_word_appended_after_a_value_is_caught(self):
        source = """
        caption = f"{rise}/{run} Pitch"
        distance = f"{value:,.2f} mm"
        key = f"{prefix}_{uid}"
        logger.info(f"{count} Rows")
        raise ValueError(f"{count} Rows")
        show_error(self, TITLE, MESSAGE, context=f"Error importing {name} File")
        expected = f"{count} numbers"
        """
        self.assertEqual(self.found(source), ["{}/{} Pitch", "{} mm"])

    def test_appended_developer_steps_and_constants_are_not_flagged(self):
        source = """
        steps.append(("clean up the plan view", plan.cleanup))
        lines.append(IMPORT_MESSAGE.format(count=count))
        """
        self.assertEqual(self.found(source), [])


class DuplicateTextTests(unittest.TestCase):
    constants: ClassVar[dict] = {
        "Failed to move layer.": "LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER",
        "Move Layer": "LAYERS_DIALOG_TITLE_MOVE_LAYER",
        "Page {uid}": "PAGE_LABEL_PAGE",
        "Default": "DEFAULT_LAYER_NAME",
    }

    def found(self, source):
        return [
            (text, name)
            for _path, _line, text, name in guard.find_duplicate_texts(
                textwrap.dedent(source), "module.py", self.constants
            )
        ]

    def test_a_literal_that_repeats_a_texts_constant_is_caught_in_any_position(self):
        source = """
        show_warning(self, TITLE, MESSAGE, exc, context="Failed to move layer.", logger=logger)
        self._refuse_locked_layer_write("Move Layer")
        logger.warning("Failed to move layer.")
        page = Page(uid=uid, name=f"Page {uid}")
        """
        self.assertEqual(
            self.found(source),
            [
                ("Failed to move layer.", "LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER"),
                ("Move Layer", "LAYERS_DIALOG_TITLE_MOVE_LAYER"),
                ("Failed to move layer.", "LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER"),
                ("Page {}", "PAGE_LABEL_PAGE"),
            ],
        )

    def test_one_word_other_case_other_punctuation_and_docstrings_are_not_duplicates(
        self,
    ):
        source = '''
        def f():
            """Move Layer"""
            if layer.name == "Default":
                logger.warning("Failed to move layer")
                return "move layer"
            return f"Move Layer{uid}"
        '''
        self.assertEqual(self.found(source), [])
        self.assertEqual(self.found(""), [])

    def test_a_constant_without_words_is_not_a_duplicate_key(self):
        found = [
            (text, name)
            for _path, _line, text, name in guard.find_duplicate_texts(
                textwrap.dedent(
                    """
                    title = f"{database_name} - {app_title}"
                    tooltip = f"{reason}\\n{path}"
                    """
                ),
                "module.py",
                {
                    "{database_name} - {app_title}": "WINDOW_TITLE_TITLE_DATABASE",
                    "{reason}\n{path}": "TOOLTIP_CANNOT_BE_ACCESSED",
                },
            )
        ]
        self.assertEqual(found, [])

    def test_the_repository_repeats_no_texts_constant(self):
        findings = guard.scan_duplicate_texts()
        allowlist = guard.load_allowlist(guard.DUPLICATE_ALLOWLIST)
        self.assertEqual(guard.violations(findings, allowlist), [])
        self.assertEqual(guard.stale_allowlist_entries(findings, allowlist), [])

    def test_every_duplicate_allowlist_entry_is_a_contract_with_a_reason(self):
        entries = json.loads(guard.DUPLICATE_ALLOWLIST.read_text(encoding="utf-8"))
        self.assertTrue(entries)
        for entry in entries:
            with self.subTest(entry=entry):
                self.assertEqual(set(entry), {"file", "text", "reason"})
                self.assertIn("contract", entry["reason"])


class LogTextTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_log_texts(
                textwrap.dedent(source), "module.py"
            )
        ]

    def test_an_explanation_sentence_in_a_logger_call_is_log_text(self):
        source = """
        logger.warning("Page %s was renamed in %s, but the reload after the rename failed", uid, path)
        self.logger.warning(
            "Could not read the stored condition folders of bid %s; the folder check uses the loaded bid",
            bid_uid,
        )
        _LOGGER.error("The MDB transaction could not be rolled back after %s.", exc)
        logger.error("The transaction-monitor worker did not stop within 1.5 seconds.")
        """
        self.assertEqual(
            self.found(source),
            [
                "Page {} was renamed in {}, but the reload after the rename failed",
                "Could not read the stored condition folders of bid {}; the folder check uses the loaded bid",
                "The MDB transaction could not be rolled back after {}.",
                "The transaction-monitor worker did not stop within 1.5 seconds.",
            ],
        )

    def test_terse_developer_logs_and_constants_are_not_log_text(self):
        source = """
        logger.warning("Failed to load layer UIDs in use for the layers sidebar")
        logger.exception("Error loading page into plan_view")
        logger.warning("%s: the active bid is locked", context)
        logger.info("Skipping %s because self.ready is False.", name)
        logger.warning(LOG_TEXT.format(bid_uid=bid_uid))
        logger.info("Cache reset; retrying the read.")
        """
        self.assertEqual(self.found(source), [])

    def test_each_clause_that_makes_a_log_an_explanation_is_known(self):
        for text in (
            "The reload failed, but the old data stays",
            "The reload failed; the old data stays",
            "The reload failed so the old data stays",
            "The reload failed because the old data stays",
            "The reload failed. The old data stays now",
            "{} The reload failed; the old data stays",
        ):
            with self.subTest(text=text):
                message = text.replace("{}", "{name}")
                self.assertEqual(self.found(f'logger.info("{message}")'), [text])

    def test_a_log_that_names_code_is_no_explanation(self):
        for code in (
            "bid_uid",
            "loadData",
            "a == b",
            "a != b",
            "open()",
            "a::b",
            "row.name",
            "self",
            "None",
            "True",
            "False",
        ):
            with self.subTest(code=code):
                source = f'logger.info("The reload of {code} failed; old data stays")'
                self.assertEqual(self.found(source), [])

    def test_only_the_message_of_a_log_call_is_read(self):
        source = """
        logger.log("The reload failed; old data stays", level)
        logger.log(10, name, "The reload failed; old data stays")
        logger.info(name, "The reload failed; old data stays")
        logger.info("a", extra="The reload failed; old data stays")
        logger.info("%s the reload failed; the old data stays")
        """
        self.assertEqual(self.found(source), [])
        self.assertEqual(
            self.found('logger.info(msg="The reload failed; old data stays")'),
            ["The reload failed; old data stays"],
        )

    def test_a_baselined_log_text_passes_and_a_missing_one_is_stale(self):
        findings = [("a.py", 3, "Old text, kept for now.")]
        baseline = {("a.py", "Old text, kept for now."), ("b.py", "Gone, long ago.")}
        self.assertEqual(guard.log_text_violations(findings, baseline), [])
        self.assertEqual(
            guard.stale_allowlist_entries(findings, baseline),
            [("b.py", "Gone, long ago.")],
        )
        self.assertEqual(
            guard.log_text_violations([("a.py", 4, "New text, this round.")], baseline),
            [("a.py", 4, "New text, this round.")],
        )

    def test_a_baseline_entry_needs_a_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "baseline.json"
            path.write_text(
                json.dumps([{"file": "a.py", "text": "X", "reason": " "}]),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                guard.load_log_text_baseline(path)

    def test_the_log_text_baseline_is_empty_so_every_log_text_is_a_constant(self):
        self.assertEqual(
            json.loads(guard.LOG_TEXT_BASELINE.read_text(encoding="utf-8")), []
        )

    def test_the_repository_has_no_log_text_outside_the_baseline(self):
        findings = guard.scan_log_texts()
        baseline = guard.load_log_text_baseline()
        self.assertEqual(guard.log_text_violations(findings, baseline), [])
        self.assertEqual(guard.stale_allowlist_entries(findings, baseline), [])


class TextNamedConstantTests(unittest.TestCase):
    source = """
    SUMMARY_UNASSIGNED_LABEL = "(unassigned)"
    _STATUS_LABELS = {"open": "Open Bid", "done": "Closed"}
    COMMAND_LIST_TEXT = "list_text"
    UOM_LABELS = ("EA", "IN", "LF")
    _VISUAL_KIND_LOG_LABELS = {"page": "Page"}
    TITLE_FROM_TEXTS = SOME_TEXTS_CONSTANT
    EMPTY_MESSAGE = ""
    _LABEL = r"(?:SHEET|DRAWING)(?:[ ]*#)?:?"

    class Panel:
        HEADER_TITLE = "Takeoff Summary"
    """

    def test_unit_symbols_in_a_lower_layer_label_table_are_not_flagged(self):
        found = guard.find_lower_user_text(
            'UOM_LABELS = {1: "IN²", 2: "m³", 3: "mm"}\n',
            "ost_visualizer/domain/services/uom_service.py",
        )
        self.assertEqual(found, [])

    def test_a_text_in_a_constant_named_as_text_is_caught_in_every_layer(self):
        expected = ["(unassigned)", "Open Bid", "Closed", "Takeoff Summary"]
        presentation = [
            text
            for _path, _line, text in guard.find_user_text(
                textwrap.dedent(self.source), "module.py"
            )
        ]
        self.assertEqual(presentation, expected)
        for layer in ("domain", "application", "infrastructure"):
            with self.subTest(layer=layer):
                found = [
                    text
                    for _path, _line, text in guard.find_lower_user_text(
                        textwrap.dedent(self.source),
                        f"ost_visualizer/{layer}/module.py",
                    )
                ]
                self.assertEqual(found, expected)


class TextDefaultTests(unittest.TestCase):
    source = """
    def render(self, output_path, title: str = "3D Visualization", mode="solid"):
        pass

    class AboutDialog:
        def __init__(self, parent=None, creator_name: str = "Fabian J", font_name="Segoe UI"):
            pass

    @dataclass
    class Report:
        title: str = "Takeoff Report"
        kind: str = "summary"

    page = CoverSheetPage(uid="new_page_1", name="Page 1", sheet_no="00001")
    other = Page(name=page_name, label=MENU_LABEL)
    """

    def test_a_text_default_or_name_keyword_is_caught_in_every_layer(self):
        expected = ["3D Visualization", "Fabian J", "Takeoff Report", "Page 1"]
        presentation = [
            text
            for _path, _line, text in guard.find_user_text(
                textwrap.dedent(self.source), "module.py"
            )
        ]
        self.assertEqual(presentation, expected)
        lower = [
            text
            for _path, _line, text in guard.find_lower_user_text(
                textwrap.dedent(self.source),
                "ost_visualizer/infrastructure/module.py",
            )
        ]
        self.assertEqual(lower, expected)


class FallbackRowNameTests(unittest.TestCase):
    def test_a_phrase_written_as_a_row_name_is_caught(self):
        source = """
        row = {"UID": uid, "Name": pc.get("name", "New Pay Class")}
        other = {"name": "Main Area", "uid": 3}
        kept = {"Name": pc.get("name", ""), "Title": NEW_FOLDER, "name": "default"}
        """
        found = [
            text
            for _path, _line, text in guard.find_lower_user_text(
                textwrap.dedent(source), "ost_visualizer/infrastructure/module.py"
            )
        ]
        self.assertEqual(found, ["New Pay Class", "Main Area"])


class PresentationHtmlTextTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_user_text(
                textwrap.dedent(source), "module.py"
            )
        ]

    def test_visible_text_in_html_built_in_code_is_caught(self):
        source = '''
        TEMPLATE = """<html><head><style>
        body { font-family: "Segoe UI"; }
        </style></head><body>
        <h2>Highlights</h2>
        <p class="meta"><a href="https://example.com/app/">example.com/app</a></p>
        <p>{{creator}}</p>
        </body></html>"""

        def credit_html(credit):
            return f"<p>&ldquo;{credit.title}&rdquo; by {credit.author}.</p>"
        '''
        found = self.found(source)
        self.assertEqual(len(found), 2)
        self.assertIn("<h2>Highlights</h2>", found[0])
        self.assertEqual(found[1], "<p>&ldquo;{}&rdquo; by {}.</p>")

    def test_markup_placeholders_styles_and_links_alone_are_not_flagged(self):
        source = '''
        bold = f"<b>{name}</b>"
        TEMPLATE = """<html><head><style>body p { margin: 0; }</style></head>
        <body><h1>{{title}}</h1><p><a href="https://example.com">example.com</a></p>
        <br/>&copy; {{year}}</body></html>"""
        label.setStyleSheet("QLabel { color: red; }")
        shown = f"Result(location={self.location!r}, password=<redacted>)"
        pattern = re.compile(r'"Unable to open (?P<display>[^"]+):"')
        '''
        self.assertEqual(self.found(source), [])


class BuiltPhraseTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_user_text(
                textwrap.dedent(source), "module.py"
            )
        ]

    def test_a_connector_word_between_values_or_a_word_in_a_date_format_is_caught(
        self,
    ):
        source = """
        top = low if low == high else f"{low} to {high}"
        folder = datetime.now().strftime("AI %Y-%m-%d %H:%M")
        """
        self.assertEqual(self.found(source), ["{} to {}", "AI %Y-%m-%d %H:%M"])

    def test_separators_paths_logs_and_plain_date_formats_are_not_flagged(self):
        source = """
        span = f"{low}-{high}"
        path = f"{folder}/{name}.{extension}"
        logger.info(f"{low} to {high}")
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        where = f"{relative}:{frame.lineno} in {frame.name}"
        route = f"from {source}"
        """
        self.assertEqual(self.found(source), [])


class WidgetSubclassTests(unittest.TestCase):
    def test_text_given_to_a_local_widget_or_item_subclass_is_caught(self):
        source = """
        class _SortableItem(QtWidgets.QTreeWidgetItem):
            def __lt__(self, other):
                return False

        def populate(names, key):
            group_name = names.get(key, "(unassigned)")
            item = _SortableItem([group_name])
            other = _SortableItem([NAME_FROM_TEXTS])
        """
        found = [
            text
            for _path, _line, text in guard.find_user_text(
                textwrap.dedent(source), "module.py"
            )
        ]
        self.assertEqual(found, ["(unassigned)"])


class LowerLayerLabelPrefixTests(unittest.TestCase):
    def found(self, source):
        return [
            text
            for _path, _line, text in guard.find_lower_user_text(
                textwrap.dedent(source), "ost_visualizer/infrastructure/module.py"
            )
        ]

    def test_a_label_prefix_joined_to_a_value_in_a_message_position_is_caught(self):
        source = """
        class Report:
            @property
            def user_message(self):
                if self.problems:
                    return "Schema mismatch: " + ", ".join(self.problems)
                return ""

        def validate(report):
            raise SqlInfrastructureError(
                SqlErrorDetails(
                    SqlErrorCode.SCHEMA_MISMATCH,
                    "SQL database initialization validation failed: "
                    + report.user_message,
                )
            )
        """
        self.assertEqual(
            self.found(source),
            ["Schema mismatch: ", "SQL database initialization validation failed: "],
        )

    def test_constants_logs_and_developer_errors_with_a_prefix_are_not_flagged(self):
        source = """
        def user_message(self):
            return SCHEMA_MISMATCH.format(problems=", ".join(self.problems))

        def check(issues):
            details = SqlErrorDetails(code, "Retry later " + issues)
            logger.error("Schema mismatch: %s", issues)
            raise ValueError("Cannot export invalid takeoff graph: " + issues)
        """
        self.assertEqual(self.found(source), [])


class CrossModuleDuplicateTests(unittest.TestCase):
    def test_a_presentation_constant_that_copies_a_shared_text_is_caught(self):
        shared = 'SERVICE_MESSAGE_THE_BID_IS_LOCKED = "The bid is locked."\nUOM_LABEL_AREA = "Area"\n'
        presentation = (
            'APPLIER_MESSAGE_THE_BID_IS_LOCKED = "The bid is locked."\n'
            'HEADER_AREA = "Area"\n'
            'OTHER_MESSAGE = "Something else happened."\n'
        )
        self.assertEqual(
            guard.find_cross_module_duplicates(shared, presentation),
            [
                (
                    2 - 1,
                    "The bid is locked.",
                    "APPLIER_MESSAGE_THE_BID_IS_LOCKED",
                    "SERVICE_MESSAGE_THE_BID_IS_LOCKED",
                )
            ],
        )

    def test_only_a_plain_text_constant_of_a_texts_module_can_be_copied(self):
        texts = textwrap.dedent(
            """
            import re
            COUNT = 3
            MADE = make()
            FIRST = SECOND = "The page is locked"
            row.name = "The page is locked"
            TYPED: str = "The page is locked"
            RANGE = "1 2"
            BID = "Bid locked"
            AGAIN = "Bid locked"
            """
        )
        self.assertEqual(
            guard.find_cross_module_duplicates(texts, texts),
            [(9, "Bid locked", "BID", "BID"), (10, "Bid locked", "AGAIN", "BID")],
        )
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write_files(repo, dict.fromkeys(guard.TEXTS_MODULES, texts))
            self.assertEqual(
                guard.texts_constants(repo), {"1 2": "RANGE", "Bid locked": "BID"}
            )

    def test_the_repository_copies_no_shared_text_into_presentation(self):
        self.assertEqual(guard.scan_cross_module_duplicates(), [])


class CheckPartsTests(unittest.TestCase):
    """Every part of the check reaches the result, with every name of its tables."""

    def assertSeen(self, source, path="ost_visualizer/presentation/a.py"):
        with self.subTest(source=source):
            find = (
                guard.find_user_text
                if "presentation" in path
                else guard.find_lower_user_text
            )
            self.assertEqual(len(find(source, path)), 1)

    def outcome(self, returns):
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            for name, value in returns.items():
                stack.enter_context(patch.object(guard, name, return_value=value))
            stack.enter_context(contextlib.redirect_stdout(output))
            return guard.main([]), output.getvalue()

    def test_each_place_that_shows_a_text_is_read(self):
        text = '"Open the file"'
        for name in _FIRST_ARGUMENT_SINKS:
            self.assertSeen(f"x.{name}({text})\n")
        for name in _SECOND_ARGUMENT_SINKS:
            self.assertSeen(f"x.{name}(parent, {text})\n")
        for name, position in _TEXT_POSITIONS.items():
            self.assertSeen(f"{name}({'x, ' * position}{text})\n")
        for source in (
            'QLabel(text="Open")\n',
            'QMenu(title="Open")\n',
            'd = {"text": "Open"}\n',
            'd = {"tooltip": "Open"}\n',
            'confirm(p, message="Open")\n',
            'x = ("toggle", "Snap")\n',
            'found.extend(["The bid is not open."])\n',
            'KIND_LABELS = frozenset(("Wall Area", ""))\n',
            'KIND_LABELS = tuple(("Wall Area", ""))\n',
            'KIND_LABELS = dict({"a": "Wall Area"})\n',
            'KIND_LABELS = MappingProxyType({"a": "Wall Area"})\n',
            'd.getOpenFileName(p, "Open file", "C folder")\n',
            'KIND_LABELS = {"Wall Area"}\n',
            'KIND_LABELS = ["Wall Area"]\n',
            'show = lambda title="Wall Area": title\n',
            'box.addItems({"open" for a in b})\n',
            'x = "&#169; Wall Area"\n',
            'FILE_NAME = f"Page {a}"\n',
        ):
            self.assertSeen(source)

    def test_each_name_that_marks_a_text_is_known(self):
        for word in (
            "LABEL",
            "TEXT",
            "TITLE",
            "MESSAGE",
            "TOOLTIP",
            "CAPTION",
            "HEADING",
        ):
            self.assertSeen(f'{word} = "Open file"\n')
            self.assertSeen(f'A_{word} = "Open file"\n')
            self.assertSeen(f'A_{word}S = "Open file"\n')
        for word in (
            "name",
            "title",
            "text",
            "label",
            "message",
            "tooltip",
            "caption",
            "heading",
        ):
            self.assertSeen(f'def f({word}="Wall Area"): ...\n')
            self.assertSeen(f'def f(row_{word}="Wall Area"): ...\n')
        for word in ("text", "title", "label", "tooltip"):
            self.assertSeen(f'f(row_{word}="open")\n')
        for word in (
            "CATEGORIES",
            "LABELS",
            "CHOICES",
            "TITLES",
            "ITEMS",
            "STYLES",
            "ORDER",
            "OPTIONS",
        ):
            self.assertSeen(f'KIND_{word} = (("a", "AREA"),)\n')

    def test_each_tag_marks_a_text_as_shown(self):
        for tag in (
            "!DOCTYPE html",
            "html",
            "head",
            "body",
            "main",
            "meta",
            "style",
            "script",
            "p",
            "a",
            "b",
            "i",
            "u",
            "em",
            "strong",
            "small",
            "code",
            "pre",
            "br",
            "hr",
            "h1",
            "h6",
            "ul",
            "ol",
            "li",
            "table",
            "thead",
            "tbody",
            "tr",
            "td",
            "th",
            "span",
            "div",
            "img",
            "font",
            "section",
        ):
            self.assertSeen(f'page = "<{tag}>Open"\n')
            self.assertSeen(f'page = "<{tag.upper()}>Open"\n')

    def test_each_unit_after_a_value_is_read(self):
        for unit in ("mm", "cm", "in", "ft", "px", "pt", "m"):
            self.assertSeen(f'x = f"{{a}} {unit}"\n')

    def test_each_connecting_word_between_two_values_is_read(self):
        for word in (
            "to",
            "of",
            "and",
            "or",
            "by",
            "from",
            "in",
            "at",
            "per",
            "with",
            "for",
        ):
            self.assertSeen(f'x = f"{{a}} {word} {{b}}"\n')

    def test_each_place_below_presentation_is_read(self):
        path = "ost_visualizer/domain/a.py"
        for name, position in _LOWER_TEXT_POSITIONS.items():
            self.assertSeen(f"{name}({'x, ' * position}'loading')\n", path)
        for source in (
            'raise XError("Bid not open.")\n',
            'TagWarning(1, 2, "two words")\n',
            'R(error=x or "Not available")\n',
            'R(detail="The bid is not open.")\n',
            'def lock_reason():\n    return "Locked by: "\n',
            'def lock_error_text():\n    return "Locked by: "\n',
            'def f(a="The bid is not open."): ...\n',
            'def f(*, a="The bid is not open."): ...\n',
            'warnings.append("not open now.")\n',
            'notes.append("not open now.")\n',
            'messages.append("not open now.")\n',
            'raise XError(f"The bid ({a}) is not open.")\n',
            'R(error=f"Not available ({a})")\n',
            'notes.append(f"not open ({a}) now.")\n',
        ):
            self.assertSeen(source, path)

    def test_the_scans_follow_texts_between_files_and_read_every_layer(self):
        error = 'raise XError("The bid is not open.")\n'
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write_files(
                repo / "ost_visualizer",
                {
                    "presentation/a.py": (
                        "class Row(QLabel): ...\ndef show(text): label.setText(text)\n"
                    ),
                    "presentation/view.py": (
                        'Row("Open the file")\nshow("Close the file")\n'
                    ),
                    "domain/a.py": error,
                    "application/a.py": error,
                    "infrastructure/a.py": error,
                    "shared/texts.py": 'A = "The bid is locked"\n',
                    "presentation/texts.py": "",
                    "domain/b.py": 'x = "The bid is locked"\n',
                    "mcp_takeoff/a.py": f'x = "The bid is locked"\n{error}',
                    "shared/view.py": 'x = "The bid is locked"\n',
                    "../outside.py": 'x = "The bid is locked"\n',
                },
            )
            shown = guard.scan(repo / "ost_visualizer" / "presentation", repo)
            lower = guard.scan_lower(repo)
            copied = guard.scan_duplicate_texts(repo)
        self.assertEqual(
            [text for *_place, text in shown], ["Open the file", "Close the file"]
        )
        self.assertEqual(
            {path.split("/")[1] for path, *_rest in lower},
            {"domain", "application", "infrastructure"},
        )
        self.assertEqual(
            [path for path, *_rest in copied],
            ["ost_visualizer/domain/b.py", "ost_visualizer/shared/view.py"],
        )

    def test_the_log_the_copy_and_the_dialog_scan_read_the_files(self):
        log = 'logger.info("The reload failed; old data stays")\n'
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write_files(
                repo / "ost_visualizer",
                {
                    "domain/a.py": log,
                    "shared/z.py": log,
                    "shared/texts.py": 'A = "The bid is locked"\n',
                    "presentation/texts.py": f'B = "The bid is locked"\n{log}',
                    "presentation/a.py": "QMessageBox.warning(p, T, m)\n",
                    "../outside.py": log,
                },
            )
            logs = guard.scan_log_texts(repo)
            copies = guard.scan_cross_module_duplicates(repo)
            dialogs = guard.scan_error_dialogs(
                repo / "ost_visualizer" / "presentation", repo
            )
        self.assertEqual(
            logs,
            [
                (f"ost_visualizer/{path}", 1, "The reload failed; old data stays")
                for path in ("domain/a.py", "shared/z.py")
            ],
        )
        self.assertEqual(copies, [(1, "The bid is locked", "B", "A")])
        self.assertEqual(
            dialogs, [("ost_visualizer/presentation/a.py", 1, "QMessageBox.warning")]
        )

    def test_each_log_method_is_read(self):
        for name in (
            "debug",
            "info",
            "warning",
            "warn",
            "error",
            "exception",
            "critical",
        ):
            source = f'logger.{name}("The reload failed; old data stays")\n'
            with self.subTest(name=name):
                self.assertEqual(len(guard.find_log_texts(source, "a.py")), 1)
        source = 'logger.log(10, "The reload failed; old data stays")\n'
        self.assertEqual(len(guard.find_log_texts(source, "a.py")), 1)

    def test_each_part_fails_the_command_line_check(self):
        parts = {
            "scan": [("a.py", 7, "planted")],
            "scan_lower": [("a.py", 7, "planted")],
            "scan_duplicate_texts": [("a.py", 7, "planted", "NAME")],
            "scan_log_texts": [("a.py", 7, "planted")],
            "scan_error_dialogs": [("a.py", 7, "planted")],
            "scan_cross_module_duplicates": [(7, "planted", "A", "B")],
        }
        clean = {**{part: [] for part in parts}, "load_allowlist": set()}
        self.assertEqual(self.outcome(clean)[0], 0)
        for part, findings in parts.items():
            with self.subTest(part=part):
                status, output = self.outcome({**clean, part: findings})
                self.assertEqual(status, 1)
                self.assertIn("planted", output)

    def test_a_repeated_a_log_and_a_copied_text_are_named_with_their_place(self):
        clean = {
            part: []
            for part in (
                "scan",
                "scan_lower",
                "scan_duplicate_texts",
                "scan_log_texts",
                "scan_error_dialogs",
                "scan_cross_module_duplicates",
            )
        }
        for part, finding, line in (
            (
                "scan_duplicate_texts",
                ("a.py", 7, "planted", "NAME"),
                "a.py:7: text repeats the texts constant NAME: 'planted'",
            ),
            (
                "scan_log_texts",
                ("a.py", 7, "planted"),
                "a.py:7: log explanation outside the texts module: 'planted'",
            ),
            (
                "scan_cross_module_duplicates",
                (7, "planted", "A", "B"),
                "ost_visualizer/presentation/texts.py:7: A copies B from shared/texts.py: 'planted'",
            ),
        ):
            with self.subTest(part=part):
                returns = {**clean, "load_allowlist": set(), part: [finding]}
                self.assertIn(line, self.outcome(returns)[1].splitlines())

    def test_a_stale_entry_of_each_list_fails_the_command_line_check(self):
        gone = {("a.py", "planted")}
        lists = {
            "ui_text": {"load_allowlist": [gone, set()]},
            "duplicate_text": {"load_allowlist": [set(), gone]},
            "log_text": {"load_log_text_baseline": [gone]},
            "error_dialog": {"load_error_dialog_allowlist": [gone]},
        }
        clean = {
            "load_allowlist": [set(), set()],
            "load_log_text_baseline": [set()],
            "load_error_dialog_allowlist": [set()],
        }
        for name, returned in lists.items():
            output = io.StringIO()
            with self.subTest(list=name), contextlib.ExitStack() as stack:
                for scan in (
                    "scan",
                    "scan_lower",
                    "scan_duplicate_texts",
                    "scan_log_texts",
                    "scan_error_dialogs",
                    "scan_cross_module_duplicates",
                ):
                    stack.enter_context(patch.object(guard, scan, return_value=[]))
                for loader, values in {**clean, **returned}.items():
                    stack.enter_context(patch.object(guard, loader, side_effect=values))
                stack.enter_context(contextlib.redirect_stdout(output))
                self.assertEqual(guard.main([]), 1)
                self.assertIn(
                    "a.py: allowlisted text no longer present: 'planted'",
                    output.getvalue(),
                )

    def test_a_finding_ends_the_script_with_a_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write_files(
                repo,
                {
                    "ost_visualizer/presentation/a.py": "w.setText('Open the file')\n",
                    "ost_visualizer/presentation/texts.py": "",
                    "ost_visualizer/shared/texts.py": "",
                    "tools/ui_text_allowlist.json": "[]",
                    "tools/duplicate_text_allowlist.json": "[]",
                    "tools/error_dialog_allowlist.json": "[]",
                    "tools/log_text_baseline.json": "[]",
                },
            )
            self.assertEqual(script_exit_code(repo, "check_ui_texts"), 1)


if __name__ == "__main__":
    unittest.main()
