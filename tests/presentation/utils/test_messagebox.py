import logging
import os
import types
import unittest
from typing import ClassVar
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import ast
import re
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.presentation.texts import (
    MESSAGEBOX_BUTTON_GO_BACK,
    MESSAGEBOX_BUTTON_SAVE_ANYWAY,
    MESSAGEBOX_BUTTON_YES_TO_ALL,
    MESSAGEBOX_LOG_NOT_SHOWN_THE_APPLICATION_IS_SHUTTING_DOWN,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
    MESSAGEBOX_MESSAGE_DELETE_ITEMS,
    MESSAGEBOX_MESSAGE_DELETE_ONE_ITEM,
    MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEM,
    MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEMS,
    MESSAGEBOX_MESSAGE_THE_PAGE_CONTAINS_TAKEOFF_ANNOTATION_OR,
    MESSAGEBOX_TITLE_DELETE,
    MESSAGEBOX_TITLE_DELETE_VERIFICATION,
)
from ost_visualizer.presentation.utils import messagebox
from ost_visualizer.presentation.utils.messagebox import (
    application_shutting_down,
    confirm_all_or_nothing_delete,
    confirm_delete_conditions,
    confirm_delete_page_with_contents,
    confirm_multi_delete,
    confirm_not_found,
    confirm_save_discard_cancel,
    confirm_save_with_warnings,
    log_user_notice,
    queued_change_failure_message,
    register_shutdown_probe,
    save_failure_message,
    show_error,
    show_info,
    show_warning,
)
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
)
from tests.helpers.raised import fail_with
from tests.presentation.utils.dialog_lifecycle_support import (
    _app as _dialog_lifecycle_support__app,
)

_MESSAGE_ARG_COUNT = 3
_MESSAGE_ARG_INDEX = _MESSAGE_ARG_COUNT - 1
_VALIDATION_VOCABULARY = re.compile(
    r"_MESSAGE_[A-Z_]*(MUST_BE|CANNOT_BE_EMPTY|ALREADY_EXISTS|IS_NOT_A_VALID|"
    r"PLEASE_ENTER|ENTER_A|ENTER_BOTH|SELECT_A_|MATCHES_MORE_THAN_ONE|"
    r"WAS_NOT_FOUND|VALUE_IS_NOT|VALUES_CANNOT|VALUES_MUST)"
)


def _deleted_window() -> RuntimeError:
    return RuntimeError("deleted window")


def _is_show_warning_call(node):
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "show_warning"
        and len(node.args) >= _MESSAGE_ARG_COUNT
    )


def _marks_validation(call):
    return any(
        k.arg == "validation" and isinstance(k.value, ast.Constant) and k.value.value
        for k in call.keywords
    )


def _positional_parameters(function):
    names = [a.arg for a in function.args.posonlyargs + function.args.args]
    return names[1:] if names[:1] in (["self"], ["cls"]) else names


def _warning_wrappers(trees):
    """Functions that pass one of their own parameters to show_warning as the
    message, keyed by name: (that parameter's call position, whether the wrapper
    marks the warning as input validation); and the forwarding calls themselves."""
    wrappers, forwarding = {}, set()
    for tree in trees:
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            parameters = _positional_parameters(function)
            for call in ast.walk(function):
                message = (
                    call.args[_MESSAGE_ARG_INDEX]
                    if _is_show_warning_call(call)
                    else None
                )
                if isinstance(message, ast.Name) and message.id in parameters:
                    wrappers[function.name] = (
                        parameters.index(message.id),
                        _marks_validation(call),
                    )
                    forwarding.add(call)
    return wrappers, forwarding


def _called_name(call):
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _warning_site(node, wrappers, forwarding):
    """(message argument, argument count without an exception, marked) for a
    show_warning call or a call of one of its wrappers, None otherwise. A
    wrapper's own forwarding call is not a site; its callers are."""
    if not isinstance(node, ast.Call) or node in forwarding:
        return None
    if _is_show_warning_call(node):
        message = node.args[_MESSAGE_ARG_INDEX]
        return message, _MESSAGE_ARG_COUNT, _marks_validation(node)
    wrapper = wrappers.get(_called_name(node))
    if wrapper is None or len(node.args) <= wrapper[0]:
        return None
    position, marked = wrapper
    return node.args[position], position + 1, marked


def _inside_plain_value_error_handler(node, parents):
    current = node
    while current in parents:
        current = parents[current]
        if isinstance(current, ast.ExceptHandler):
            return ast.unparse(current.type or ast.Name("x")) == "ValueError"
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return False
    return False


class DialogLifecycleTests(unittest.TestCase):
    def test_repeated_condition_delete_prompts_release_message_boxes(self):
        app = _dialog_lifecycle_support__app()
        owner = QtWidgets.QWidget()
        try:
            with (
                patch.object(QtWidgets.QMessageBox, "exec", return_value=0),
                patch.object(QtWidgets.QMessageBox, "clickedButton", return_value=None),
            ):
                for index in range(100):
                    self.assertEqual(
                        confirm_delete_conditions(
                            owner, [(str(index), f"Condition {index}")]
                        ),
                        [],
                    )
            app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            app.processEvents()
            self.assertEqual(owner.findChildren(QtWidgets.QMessageBox), [])
        finally:
            owner.deleteLater()


class ConfirmDeleteConditionsChoiceTests(unittest.TestCase):
    NAMES: ClassVar[list] = [("u0", "Zero"), ("u1", "One"), ("u2", "Two")]

    def _confirm(self, choices):
        _dialog_lifecycle_support__app()
        owner = QtWidgets.QWidget()
        self.addCleanup(owner.deleteLater)
        remaining_choices = iter(choices)
        offered = []
        self.titles = []
        self.default_buttons = []
        selected = {}
        standard = QtWidgets.QMessageBox.StandardButton

        def pick(box):
            offered.append([button.text().replace("&", "") for button in box.buttons()])
            self.titles.append(box.windowTitle())
            self.default_buttons.append(box.standardButton(box.defaultButton()))
            choice = next(remaining_choices)
            for button in box.buttons():
                if (
                    (choice == "all" and button.text() == MESSAGEBOX_BUTTON_YES_TO_ALL)
                    or (choice == "yes" and box.standardButton(button) == standard.Yes)
                    or (choice == "no" and box.standardButton(button) == standard.No)
                ):
                    selected["button"] = button
            return 0

        with (
            patch.object(QtWidgets.QMessageBox, "exec", pick),
            patch.object(
                QtWidgets.QMessageBox, "clickedButton", lambda _box: selected["button"]
            ),
        ):
            result = confirm_delete_conditions(owner, self.NAMES)
        return result, offered, list(remaining_choices)

    def test_each_condition_is_confirmed_or_declined_individually(self):
        result, offered, unused = self._confirm(["yes", "no", "yes"])
        self.assertEqual(result, ["u0", "u2"])
        self.assertEqual(len(offered), 3)
        self.assertEqual(unused, [])
        self.assertEqual(
            self.titles,
            [
                MESSAGEBOX_TITLE_DELETE.format(name=name)
                for name in ("Zero", "One", "Two")
            ],
        )
        no = QtWidgets.QMessageBox.StandardButton.No
        self.assertEqual(self.default_buttons, [no, no, no])

    def test_declining_every_condition_deletes_nothing(self):
        result, offered, _unused = self._confirm(["no", "no", "no"])
        self.assertEqual(result, [])
        self.assertEqual(len(offered), 3)

    def test_yes_to_all_confirms_current_and_remaining_without_more_prompts(self):
        result, offered, _unused = self._confirm(["no", "all"])
        self.assertEqual(result, ["u1", "u2"])
        self.assertEqual(len(offered), 2)

    def _texts(self, names):
        _dialog_lifecycle_support__app()
        owner = QtWidgets.QWidget()
        self.addCleanup(owner.deleteLater)
        texts = []

        def pick(box):
            texts.append(box.text())
            return 0

        with (
            patch.object(QtWidgets.QMessageBox, "exec", pick),
            patch.object(QtWidgets.QMessageBox, "clickedButton", lambda _box: None),
        ):
            confirm_delete_conditions(owner, names)
        return texts

    def test_one_condition_is_asked_about_with_the_singular_sentence(self):
        self.assertEqual(
            self._texts([("u0", "Zero")]),
            [
                (
                    "Deleting this condition will delete all its takeoffs on all pages "
                    "within this bid.\n\nThis cannot be undone.\n\nAre you sure you want "
                    "to delete this condition?"
                )
            ],
        )

    def test_several_conditions_are_asked_about_with_the_plural_sentence(self):
        expected = (
            "You are deleting 3 conditions. Deleting a condition will delete all its "
            "takeoffs on all pages within this bid.\n\nThis cannot be undone.\n\n"
            "Are you sure you want to delete this condition?"
        )
        self.assertEqual(self._texts(self.NAMES), [expected] * 3)

    def test_yes_to_all_is_only_offered_while_more_conditions_remain(self):
        _result, offered, _unused = self._confirm(["yes", "yes", "yes"])
        self.assertEqual(
            [MESSAGEBOX_BUTTON_YES_TO_ALL in texts for texts in offered],
            [True, True, False],
        )


class ConfirmMultiDeleteTests(unittest.TestCase):
    ITEMS: ClassVar[list] = [("Used", "1"), ("Free", "2")]

    def test_the_user_of_every_used_item_is_named(self):
        used = 'Cannot delete "Used" because it is used by bids.'
        free = 'Cannot delete "Free" because it is used by bids.'
        no = QtWidgets.QMessageBox.StandardButton.No
        module = "ost_visualizer.presentation.utils.messagebox"
        with (
            patch.object(QtWidgets.QMessageBox, "question", return_value=no) as ask,
            patch(f"{module}.show_warning") as warn,
        ):
            for blocked in ({"1"}, {"1", "2"}):
                self.assertIsNone(
                    confirm_multi_delete(
                        None, "Delete", self.ITEMS, blocked, used_by="bids"
                    )
                )
        ask.assert_called_once()
        self.assertEqual(
            ask.call_args.args[2],
            MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEM.format(
                in_use_lines=used, item_count=1
            ),
        )
        warn.assert_called_once_with(None, "Delete", f"{used}\n{free}")

    def test_only_unused_items_are_confirmed_and_returned(self):
        yes = QtWidgets.QMessageBox.StandardButton.Yes
        with patch.object(QtWidgets.QMessageBox, "question", return_value=yes) as ask:
            result = confirm_multi_delete(None, "Delete", self.ITEMS, {"1"})
        self.assertEqual(result, [("Free", "2")])
        self.assertEqual(ask.call_args.args[1], "Delete")
        self.assertEqual(
            ask.call_args.args[2],
            MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEM.format(
                in_use_lines='Cannot delete "Used" because it is in use.', item_count=1
            ),
        )
        self.assertEqual(ask.call_args.args[4], QtWidgets.QMessageBox.StandardButton.No)

    def test_declining_mixed_delete_returns_none(self):
        no = QtWidgets.QMessageBox.StandardButton.No
        with patch.object(QtWidgets.QMessageBox, "question", return_value=no):
            self.assertIsNone(confirm_multi_delete(None, "Delete", self.ITEMS, {"1"}))

    def test_the_use_of_each_item_comes_before_the_general_use(self):
        used = UsedItems({"1": 'bid "Pier"', "2": ""})
        items = [("n" * 61, "1"), ("two\nlines", "2")]
        for used_by, general in (("bids", "used by bids"), ("", "in use")):
            for confirm in (confirm_multi_delete, confirm_all_or_nothing_delete):
                with (
                    self.subTest(used_by=used_by, confirm=confirm.__name__),
                    patch(
                        "ost_visualizer.presentation.utils.messagebox.show_warning"
                    ) as warn,
                ):
                    self.assertFalse(
                        confirm(None, "Delete", items, used, used_by=used_by)
                    )
                    warn.assert_called_once_with(
                        None,
                        "Delete",
                        f'Cannot delete "{"n" * 57}..." because it is used by '
                        'bid "Pier".\n'
                        f'Cannot delete "two lines" because it is {general}.',
                    )

    def test_all_items_in_use_warns_without_asking(self):
        with (
            patch.object(QtWidgets.QMessageBox, "question") as ask,
            patch.object(QtWidgets.QMessageBox, "warning") as warn,
            self.assertLogs(
                "ost_visualizer.presentation.utils.messagebox", "WARNING"
            ) as logs,
        ):
            result = confirm_multi_delete(None, "Delete", self.ITEMS, {"1", "2"})
        self.assertIsNone(result)
        ask.assert_not_called()
        warn.assert_called_once()
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    'Delete: Cannot delete "Used" because it is in use.\n'
                    'Cannot delete "Free" because it is in use.'
                )
            ],
        )
        self.assertEqual(warn.call_args.args[1], "Delete")
        self.assertEqual(
            warn.call_args.args[2],
            'Cannot delete "Used" because it is in use.\n'
            'Cannot delete "Free" because it is in use.',
        )

    def test_unused_items_ask_with_count_and_yes_returns_all(self):
        yes = QtWidgets.QMessageBox.StandardButton.Yes
        with patch.object(QtWidgets.QMessageBox, "question", return_value=yes) as ask:
            result = confirm_multi_delete(None, "Delete", self.ITEMS, set())
        self.assertEqual(result, self.ITEMS)
        self.assertEqual(
            ask.call_args.args[2], MESSAGEBOX_MESSAGE_DELETE_ITEMS.format(item_count=2)
        )
        self.assertEqual(ask.call_args.args[4], QtWidgets.QMessageBox.StandardButton.No)

    def test_declining_unused_items_deletes_nothing(self):
        no = QtWidgets.QMessageBox.StandardButton.No
        with patch.object(QtWidgets.QMessageBox, "question", return_value=no) as ask:
            self.assertIsNone(confirm_multi_delete(None, "Delete", self.ITEMS, set()))
        ask.assert_called_once()

    def test_every_delete_question_offers_yes_and_no_and_counts_the_items(self):
        buttons = QtWidgets.QMessageBox.StandardButton
        three = [*self.ITEMS, ("Spare", "3")]
        for ask, text in (
            (
                lambda: confirm_multi_delete(None, "Delete", three, {"1"}),
                MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEMS.format(
                    in_use_lines='Cannot delete "Used" because it is in use.',
                    item_count=2,
                ),
            ),
            (
                lambda: confirm_multi_delete(None, "Delete", three[:1], set()),
                MESSAGEBOX_MESSAGE_DELETE_ONE_ITEM.format(item_count=1),
            ),
            (
                lambda: confirm_all_or_nothing_delete(None, "Delete", three, set()),
                MESSAGEBOX_MESSAGE_DELETE_ITEMS.format(item_count=3),
            ),
        ):
            with (
                self.subTest(text=text),
                patch.object(
                    QtWidgets.QMessageBox, "question", return_value=buttons.Yes
                ) as question,
            ):
                self.assertTrue(ask())
                question.assert_called_once_with(
                    None, "Delete", text, buttons.Yes | buttons.No, buttons.No
                )


class ConfirmSaveDiscardCancelTests(unittest.TestCase):
    def test_reply_maps_to_save_discard_or_cancel(self):
        buttons = QtWidgets.QMessageBox.StandardButton
        for reply, expected in (
            (buttons.Yes, True),
            (buttons.No, False),
            (buttons.Cancel, None),
        ):
            with self.subTest(reply=reply):
                with patch.object(
                    QtWidgets.QMessageBox, "question", return_value=reply
                ) as ask:
                    self.assertIs(
                        confirm_save_discard_cancel(None, "Title", "Message"),
                        expected,
                    )
                self.assertEqual(ask.call_args.args[1:3], ("Title", "Message"))
                self.assertEqual(
                    ask.call_args.args[3], buttons.Yes | buttons.No | buttons.Cancel
                )
                # Cancel is the safe default so Enter never discards or saves.
                self.assertEqual(ask.call_args.args[4], buttons.Cancel)


CALLER_LOGGER = __name__
logger = logging.getLogger(CALLER_LOGGER)


def _paste_without_a_module_logger():
    show_warning(None, "Paste", "Nothing to paste.")


def _raised(text):
    try:
        fail_with(ValueError(text))
    except ValueError as exc:
        return exc


class _Probe:
    def __init__(self, shutting_down):
        self.shutting_down = shutting_down
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.shutting_down

    def check(self):
        return self()


class ShowErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _dialog_lifecycle_support__app()

    def setUp(self):
        self._saved_probes = list(messagebox._shutdown_probes)
        messagebox._shutdown_probes.clear()

    def tearDown(self):
        messagebox._shutdown_probes[:] = self._saved_probes

    def test_error_logs_at_error_with_the_traceback_and_shows_a_critical_box(self):
        exc = _raised("disk is full")
        with (
            patch.object(QtWidgets.QMessageBox, "critical") as box,
            self.assertLogs(CALLER_LOGGER, "ERROR") as logs,
        ):
            show_error(None, "Save Failed", "Failed to save the bid.", exc)
        box.assert_called_once_with(None, "Save Failed", "Failed to save the bid.")
        self.assertEqual(len(logs.records), 1)
        record = logs.records[0]
        self.assertEqual(record.levelno, logging.ERROR)
        self.assertEqual(record.exc_info[1], exc)
        self.assertEqual(record.getMessage(), "Save Failed: Failed to save the bid.")
        self.assertEqual(
            record.funcName,
            "test_error_logs_at_error_with_the_traceback_and_shows_a_critical_box",
        )

    def test_warning_and_info_log_at_their_own_level_and_show_their_own_box(self):
        cases = (
            (show_warning, "warning", logging.WARNING),
            (show_info, "information", logging.INFO),
        )
        for helper, static, level in cases:
            with self.subTest(static):
                with (
                    patch.object(QtWidgets.QMessageBox, static) as box,
                    self.assertLogs(CALLER_LOGGER, "INFO") as logs,
                ):
                    helper(None, "Import", "The import finished with problems.")
                box.assert_called_once_with(
                    None, "Import", "The import finished with problems."
                )
                self.assertEqual([r.levelno for r in logs.records], [level])
                self.assertEqual(
                    logs.records[0].getMessage(),
                    "Import: The import finished with problems.",
                )

    def test_a_warning_dialog_for_a_failure_with_an_exception_logs_at_error(self):
        exc = _raised("connection reset")
        with (
            patch.object(QtWidgets.QMessageBox, "warning") as box,
            self.assertLogs(CALLER_LOGGER, "WARNING") as logs,
        ):
            show_warning(None, "Bid Areas", "The bid areas could not be saved.", exc)
        box.assert_called_once_with(
            None, "Bid Areas", "The bid areas could not be saved."
        )
        self.assertEqual([r.levelno for r in logs.records], [logging.ERROR])
        self.assertIs(logs.records[0].exc_info[1], exc)

    def test_an_input_validation_warning_logs_at_info_and_shows_a_warning_box(self):
        with (
            patch.object(QtWidgets.QMessageBox, "warning") as box,
            self.assertLogs(CALLER_LOGGER, "DEBUG") as logs,
        ):
            show_warning(
                None, "Edit Condition", "Rise must be a number.", validation=True
            )
        box.assert_called_once_with(None, "Edit Condition", "Rise must be a number.")
        self.assertEqual(
            [(r.levelno, r.getMessage(), r.exc_info) for r in logs.records],
            [(logging.INFO, "Edit Condition: Rise must be a number.", None)],
        )

    def test_every_input_validation_warning_in_the_repository_logs_at_info(self):
        root = Path(messagebox.__file__).resolve().parents[1]
        trees = {
            path: ast.parse(path.read_text(encoding="utf-8"))
            for path in sorted(root.rglob("*.py"))
        }
        wrappers, forwarding = _warning_wrappers(trees.values())
        missing, flagged = [], 0
        for path, tree in trees.items():
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                site = _warning_site(node, wrappers, forwarding)
                if site is None:
                    continue
                message, count_without_exception, marked = site
                looks_like_validation = bool(
                    _VALIDATION_VOCABULARY.search(ast.unparse(message))
                ) or (
                    _inside_plain_value_error_handler(node, parents)
                    and len(node.args) == count_without_exception
                )
                flagged += marked
                if looks_like_validation and not marked:
                    missing.append(f"{path.name}:{node.lineno}")
        self.assertEqual(missing, [])
        self.assertGreaterEqual(flagged, 40)

    def test_a_non_modal_warning_logs_and_opens_a_box_that_does_not_block(self):
        parent = QtWidgets.QWidget()
        try:
            with (
                patch.object(QtWidgets.QMessageBox, "warning") as blocking,
                self.assertLogs(CALLER_LOGGER, "WARNING") as logs,
            ):
                box = show_warning(
                    parent,
                    "Takeoff Placement",
                    "1 takeoff was not placed.",
                    modal=False,
                )
            blocking.assert_not_called()
            self.assertIsInstance(box, QtWidgets.QMessageBox)
            self.assertFalse(box.isModal())
            self.assertTrue(box.isVisible())
            self.assertIs(box.parent(), parent)
            self.assertEqual(
                (box.windowTitle(), box.text(), box.icon()),
                (
                    "Takeoff Placement",
                    "1 takeoff was not placed.",
                    QtWidgets.QMessageBox.Icon.Warning,
                ),
            )
            self.assertTrue(
                box.testAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
            )
            self.assertEqual(
                [r.getMessage() for r in logs.records],
                ["Takeoff Placement: 1 takeoff was not placed."],
            )
            box.close()
        finally:
            parent.deleteLater()

    def test_a_non_modal_warning_during_shutdown_only_logs(self):
        probe = _Probe(True)
        register_shutdown_probe(probe.check)
        with self.assertLogs(CALLER_LOGGER, "WARNING") as logs:
            box = show_warning(
                None, "Takeoff Placement", "1 takeoff was not placed.", modal=False
            )
        self.assertIsNone(box)
        self.assertTrue(
            logs.records[0]
            .getMessage()
            .endswith(MESSAGEBOX_LOG_NOT_SHOWN_THE_APPLICATION_IS_SHUTTING_DOWN)
        )

    def test_a_call_stack_shallower_than_expected_falls_back_silently(self):
        self.assertIs(messagebox._caller_logger(None, 100_000), messagebox._LOGGER)
        with (
            patch.object(
                messagebox.sys, "_getframe", side_effect=RuntimeError("broken")
            ),
            self.assertRaises(RuntimeError),
        ):
            messagebox._caller_logger(None, 1)

    def test_without_an_exception_the_record_has_no_traceback(self):
        with (
            patch.object(QtWidgets.QMessageBox, "critical"),
            self.assertLogs(CALLER_LOGGER, "ERROR") as logs,
        ):
            show_error(None, "Open", "The file could not be opened.")
        self.assertIsNone(logs.records[0].exc_info)

    def test_context_is_logged_with_the_shown_text_in_one_record(self):
        with (
            patch.object(QtWidgets.QMessageBox, "warning"),
            self.assertLogs(CALLER_LOGGER, "WARNING") as logs,
        ):
            show_warning(
                None,
                "Rename",
                "Failed to rename the layer.",
                context="Layer 12 rename refused",
            )
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(
            logs.records[0].getMessage(),
            "Layer 12 rename refused [shown: Rename: Failed to rename the layer.]",
        )

    def test_a_given_log_text_replaces_the_shown_text_and_the_exception(self):
        for helper, static in ((show_error, "critical"), (show_warning, "warning")):
            for shutting_down in (False, True):
                with (
                    self.subTest(static, shutting_down=shutting_down),
                    patch.object(
                        messagebox,
                        "application_shutting_down",
                        return_value=shutting_down,
                    ),
                    patch.object(QtWidgets.QMessageBox, static) as box,
                    self.assertLogs(CALLER_LOGGER, "DEBUG") as logs,
                ):
                    helper(
                        None,
                        "Import",
                        'The condition "Smith" is invalid.',
                        _raised("Smith"),
                        context="Failed import: RuntimeError",
                        context_only=True,
                    )
                    self.assertEqual(box.call_count, 0 if shutting_down else 1)
                    note = messagebox._NOT_SHOWN_NOTE if shutting_down else ""
                    (record,) = logs.records
                    self.assertEqual(
                        record.getMessage(), f"Failed import: RuntimeError{note}"
                    )
                    self.assertEqual(record.levelno, logging.ERROR)
                    self.assertIsNone(record.exc_info)

    def test_an_explicit_logger_receives_the_record(self):
        named = logging.getLogger("tests.error_dialogs.explicit")
        with (
            patch.object(QtWidgets.QMessageBox, "critical"),
            self.assertLogs(named, "ERROR") as logs,
        ):
            show_error(None, "Export", "Failed to export the PDF.", logger=named)
        self.assertEqual(logs.records[0].name, "tests.error_dialogs.explicit")

    def test_text_taken_from_the_exception_is_not_logged_twice(self):
        exc = _raised("The database is read-only.")
        with (
            patch.object(QtWidgets.QMessageBox, "critical") as box,
            self.assertLogs(CALLER_LOGGER, "ERROR") as logs,
        ):
            show_error(None, "Save", str(exc), exc)
        box.assert_called_once_with(None, "Save", "The database is read-only.")
        self.assertEqual(logs.output[0].count("The database is read-only."), 1)
        self.assertNotIn("The database is read-only.", logs.records[0].getMessage())

    def test_a_missing_parent_shows_an_unparented_box(self):
        with (
            patch.object(QtWidgets.QMessageBox, "warning") as box,
            self.assertLogs(CALLER_LOGGER, "WARNING"),
        ):
            show_warning(None, "Paste", "Nothing to paste.")
        self.assertIsNone(box.call_args.args[0])

    def test_a_deleted_parent_falls_back_to_an_unparented_box(self):
        widget = QtWidgets.QWidget()
        with (
            patch.object(messagebox, "isValid", return_value=False),
            patch.object(QtWidgets.QMessageBox, "critical") as box,
            self.assertLogs(CALLER_LOGGER, "ERROR"),
        ):
            show_error(widget, "Delete", "Failed to delete the page.")
        self.assertIsNone(box.call_args.args[0])
        widget.deleteLater()

    def test_a_valid_parent_is_kept(self):
        widget = QtWidgets.QWidget()
        with (
            patch.object(QtWidgets.QMessageBox, "critical") as box,
            self.assertLogs(CALLER_LOGGER, "ERROR"),
        ):
            show_error(widget, "Delete", "Failed to delete the page.")
        self.assertIs(box.call_args.args[0], widget)
        widget.deleteLater()

    def test_a_failing_logger_still_shows_the_dialog_and_never_raises(self):
        broken = logging.getLogger("tests.error_dialogs.broken")
        with (
            patch.object(broken, "log", side_effect=RuntimeError("handler down")),
            patch.object(QtWidgets.QMessageBox, "critical") as box,
        ):
            show_error(
                None, "Save", "Failed to save the bid.", _raised("x"), logger=broken
            )
        box.assert_called_once_with(None, "Save", "Failed to save the bid.")

    def test_a_failing_dialog_never_raises_and_is_logged(self):
        with (
            patch.object(
                QtWidgets.QMessageBox, "warning", side_effect=RuntimeError("no screen")
            ),
            self.assertLogs(CALLER_LOGGER, "WARNING") as logs,
        ):
            show_warning(None, "Reload", "Reload the database.")
        self.assertEqual(logs.records[0].getMessage(), "Reload: Reload the database.")
        failure = [
            r for r in logs.records if r.exc_info and str(r.exc_info[1]) == "no screen"
        ]
        self.assertEqual(len(failure), 1)

    def test_an_interrupt_while_showing_is_not_swallowed(self):
        with (
            patch.object(
                QtWidgets.QMessageBox, "critical", side_effect=KeyboardInterrupt
            ),
            self.assertLogs(CALLER_LOGGER, "ERROR"),
            self.assertRaises(KeyboardInterrupt),
        ):
            show_error(None, "Save", "Failed to save the bid.")

    def test_no_dialog_during_application_shutdown_but_the_failure_is_logged(self):
        probe = _Probe(True)
        register_shutdown_probe(probe.check)
        with (
            patch.object(QtWidgets.QMessageBox, "critical") as box,
            self.assertLogs(CALLER_LOGGER, "ERROR") as logs,
        ):
            show_error(None, "Save", "Failed to save the bid.")
        box.assert_not_called()
        self.assertEqual(
            logs.records[0].getMessage(),
            "Save: Failed to save the bid. (not shown: the application is shutting down)",
        )

    def test_no_dialog_while_qt_is_closing_down(self):
        with (
            patch.object(QtCore.QCoreApplication, "closingDown", return_value=True),
            patch.object(QtWidgets.QMessageBox, "warning") as box,
            self.assertLogs(CALLER_LOGGER, "WARNING"),
        ):
            show_warning(None, "Close", "Failed to close the bid.")
        box.assert_not_called()

    def test_a_probe_that_is_not_shutting_down_lets_the_dialog_show(self):
        probe = _Probe(False)
        register_shutdown_probe(probe.check)
        with (
            patch.object(QtWidgets.QMessageBox, "critical") as box,
            self.assertLogs(CALLER_LOGGER, "ERROR"),
        ):
            show_error(None, "Save", "Failed to save the bid.")
        box.assert_called_once()
        self.assertEqual(probe.calls, 1)

    def test_a_collected_probe_owner_is_dropped(self):
        probe = _Probe(True)
        register_shutdown_probe(probe.check)
        del probe
        self.assertFalse(application_shutting_down())
        self.assertEqual(messagebox._shutdown_probes, [])

    def test_a_collected_probe_owner_does_not_hide_a_later_probe(self):
        released, live = _Probe(False), _Probe(True)
        register_shutdown_probe(released.check)
        register_shutdown_probe(live.check)
        del released
        self.assertTrue(application_shutting_down())

    def test_a_user_notice_is_logged_once_without_any_dialog(self):
        exc = _raised("lock lost")
        with (
            patch.object(QtWidgets.QMessageBox, "critical") as critical,
            patch.object(QtWidgets.QMessageBox, "warning") as warning,
            patch.object(QtWidgets.QMessageBox, "information") as information,
            self.assertLogs(CALLER_LOGGER, "WARNING") as logs,
        ):
            log_user_notice(
                logging.WARNING, "Undo", "The change could not be undone.", exc
            )
        for box in (critical, warning, information):
            box.assert_not_called()
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(
            logs.records[0].getMessage(), "Undo: The change could not be undone."
        )
        self.assertIs(logs.records[0].exc_info[1], exc)
        self.assertEqual(
            logs.records[0].funcName,
            "test_a_user_notice_is_logged_once_without_any_dialog",
        )

    def test_a_caller_without_a_logger_falls_back_to_the_messagebox_logger(self):
        fail = types.FunctionType(
            _paste_without_a_module_logger.__code__,
            {
                "show_warning": show_warning,
                "__name__": "tests.error_dialogs.no_logger",
            },
        )
        with (
            patch.object(QtWidgets.QMessageBox, "warning"),
            self.assertLogs(
                "ost_visualizer.presentation.utils.messagebox", "WARNING"
            ) as logs,
        ):
            fail()
        self.assertEqual(
            logs.records[0].funcName, _paste_without_a_module_logger.__name__
        )

    def test_every_reporting_helper_logs_each_call_exactly_once(self):
        statics = {
            "show_error": "critical",
            "show_warning": "warning",
            "show_info": "information",
        }
        helpers = sorted(
            name
            for name, value in vars(messagebox).items()
            if callable(value)
            and getattr(value, "__module__", None) == messagebox.__name__
            and (name.startswith("show_") or name == "log_user_notice")
        )
        self.assertEqual(
            helpers, ["log_user_notice", "show_error", "show_info", "show_warning"]
        )
        for name in helpers:
            for exc in (None, _raised("boom")):
                with self.subTest(helper=name, exc=exc is not None):
                    with (
                        patch.object(QtWidgets.QMessageBox, "critical"),
                        patch.object(QtWidgets.QMessageBox, "warning"),
                        patch.object(QtWidgets.QMessageBox, "information"),
                        self.assertLogs(CALLER_LOGGER, "INFO") as logs,
                    ):
                        if name == "log_user_notice":
                            messagebox.log_user_notice(logging.WARNING, "T", "M", exc)
                        elif name == "show_info":
                            messagebox.show_info(None, "T", "M")
                        else:
                            getattr(messagebox, name)(None, "T", "M", exc)
                    self.assertEqual(len(logs.records), 1)
                    self.assertTrue(logs.records[0].getMessage().startswith("T: "))
                    if exc is not None and name != "show_info":
                        self.assertIs(logs.records[0].exc_info[1], exc)
        self.assertEqual(set(statics), set(helpers) - {"log_user_notice"})

    def test_a_failing_probe_counts_as_not_shutting_down(self):
        class Broken:
            def check(self):
                raise _deleted_window()

        owner = Broken()
        register_shutdown_probe(owner.check)
        self.assertFalse(application_shutting_down())


class ConfirmAllOrNothingDeleteTests(unittest.TestCase):
    """Bulk delete for Bid Areas and Layers: one confirmation that names the
    count, and any blocked item refuses the whole selection before a write."""

    MODULE = "ost_visualizer.presentation.utils.messagebox"

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _run(self, items, blocked, reply=QtWidgets.QMessageBox.StandardButton.Yes):

        with (
            patch.object(
                QtWidgets.QMessageBox, "question", return_value=reply
            ) as question,
            patch(f"{self.MODULE}.show_warning") as warning,
        ):
            confirmed = confirm_all_or_nothing_delete(
                "parent", "Delete Layer", items, blocked
            )
        return confirmed, question, warning

    def test_one_item_asks_with_the_singular_text(self):
        confirmed, question, warning = self._run([("Walls", "1")], set())
        self.assertTrue(confirmed)
        self.assertEqual(
            question.call_args.args[:3], ("parent", "Delete Layer", "Delete 1 item?")
        )
        warning.assert_not_called()

    def test_several_items_ask_once_with_the_plural_text(self):
        confirmed, question, _warning = self._run(
            [("Walls", "1"), ("Doors", "2"), ("Roof", "3")], set()
        )
        self.assertTrue(confirmed)
        question.assert_called_once()
        self.assertEqual(question.call_args.args[2], "Delete 3 items?")

    def test_a_no_answer_deletes_nothing(self):
        confirmed, _question, _warning = self._run(
            [("Walls", "1"), ("Doors", "2")],
            set(),
            reply=QtWidgets.QMessageBox.StandardButton.No,
        )
        self.assertFalse(confirmed)

    def test_one_blocked_item_refuses_the_whole_selection_without_asking(self):
        confirmed, question, warning = self._run(
            [("Walls", "1"), ("Doors", "2"), ("Roof", "3")], {"2"}
        )
        self.assertFalse(confirmed)
        question.assert_not_called()
        warning.assert_called_once_with(
            "parent", "Delete Layer", 'Cannot delete "Doors" because it is in use.'
        )

    def test_a_known_user_is_named_for_its_own_item_only(self):
        with patch(f"{self.MODULE}.show_warning") as warning:
            self.assertFalse(
                confirm_all_or_nothing_delete(
                    "parent",
                    "Delete Layer",
                    [("Walls", "1"), ("Doors", "2"), ("Roof", 3)],
                    {"1", "2", "3"},
                    used_by={"1": "takeoffs", "3": "sub-areas"},
                )
            )
        self.assertEqual(
            warning.call_args.args[2],
            'Cannot delete "Walls" because it is used by takeoffs.\n'
            'Cannot delete "Doors" because it is in use.\n'
            'Cannot delete "Roof" because it is used by sub-areas.',
        )

    def test_every_blocked_item_is_named_with_its_own_sentence(self):
        confirmed, question, warning = self._run(
            [("Walls", "1"), ("Doors", "2"), ("Roof", "3")], {"1", "3"}
        )
        self.assertFalse(confirmed)
        question.assert_not_called()
        self.assertEqual(
            warning.call_args.args[2],
            'Cannot delete "Walls" because it is in use.\n'
            'Cannot delete "Roof" because it is in use.',
        )

    def test_an_empty_selection_asks_nothing(self):
        confirmed, question, warning = self._run([], set())
        self.assertFalse(confirmed)
        question.assert_not_called()
        warning.assert_not_called()


class ConfirmYesNoTests(unittest.TestCase):
    def test_only_yes_confirms_and_no_is_the_safe_default(self):
        buttons = QtWidgets.QMessageBox.StandardButton
        cases = (
            (
                lambda: messagebox.confirm(None, "Title", "Message"),
                ("Title", "Message"),
            ),
            (
                lambda: confirm_delete_page_with_contents(None, "A-101"),
                (
                    MESSAGEBOX_TITLE_DELETE_VERIFICATION,
                    MESSAGEBOX_MESSAGE_THE_PAGE_CONTAINS_TAKEOFF_ANNOTATION_OR.format(
                        page_name="A-101"
                    ),
                ),
            ),
            (
                lambda: confirm_not_found(None, "Pier"),
                (
                    "Not Found",
                    '"Pier" was not found.\n\nWould you like to add it?',
                ),
            ),
        )
        for ask, shown in cases:
            for reply, expected in (
                (buttons.Yes, True),
                (buttons.No, False),
                (buttons.NoButton, False),
            ):
                with (
                    self.subTest(shown=shown[0], reply=reply),
                    patch.object(
                        QtWidgets.QMessageBox, "question", return_value=reply
                    ) as question,
                ):
                    self.assertIs(ask(), expected)
                    question.assert_called_once_with(
                        None, *shown, buttons.Yes | buttons.No, buttons.No
                    )


class ConfirmSaveWithWarningsTests(unittest.TestCase):
    def _confirm(self, label):
        app = _dialog_lifecycle_support__app()
        owner = QtWidgets.QWidget()
        self.addCleanup(owner.deleteLater)
        seen = []

        def pick(box):
            seen.append(
                (
                    box.windowTitle(),
                    box.text(),
                    box.icon(),
                    box.defaultButton().text(),
                    box.escapeButton().text(),
                )
            )
            next(b for b in box.buttons() if b.text() == label).click()
            return 0

        with patch.object(QtWidgets.QMessageBox, "exec", pick):
            result = confirm_save_with_warnings(owner, "Edit", ["First.", "Second."])
        app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        self.assertEqual(owner.findChildren(QtWidgets.QMessageBox), [])
        self.assertEqual(
            seen,
            [
                (
                    "Edit",
                    "First.\nSecond.",
                    QtWidgets.QMessageBox.Icon.Warning,
                    MESSAGEBOX_BUTTON_GO_BACK,
                    MESSAGEBOX_BUTTON_GO_BACK,
                )
            ],
        )
        return result

    def test_only_save_anyway_saves_and_go_back_is_the_safe_default(self):
        self.assertIs(self._confirm(MESSAGEBOX_BUTTON_SAVE_ANYWAY), True)
        self.assertIs(self._confirm(MESSAGEBOX_BUTTON_GO_BACK), False)


class FailureMessageTests(unittest.TestCase):
    def test_an_unexpected_error_names_the_save_or_the_change_not_the_driver(self):
        error = RuntimeError("driver text")
        self.assertEqual(
            save_failure_message(error),
            MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
        )
        self.assertEqual(
            queued_change_failure_message(error),
            SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
        )
