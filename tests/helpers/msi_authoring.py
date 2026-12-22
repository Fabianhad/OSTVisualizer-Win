"""Read MSI authoring the way Windows Installer acts on it, without installing.

evaluate() covers the condition grammar the OST Visualizer package uses
(properties, NOT, AND, OR, parentheses, = and <> against strings or integers).
press() runs the Publish events of one button in order, as the installer does,
and returns the dialog it opens. run_set_properties() applies the package's
SetProperty actions of one sequence. read_table() opens a built package read-only.
"""

from __future__ import annotations

import importlib
import re
import warnings

from ost_visualizer.infrastructure.mdb.xml_documents import parse_xml_text

WIX = "{http://wixtoolset.org/schemas/v4/wxs}"
_TOKEN = re.compile(r'\s*(?:(\()|(\))|(<>|=)|"([^"]*)"|(\d+)|([A-Za-z_][\w.]*))')
_PROPERTY_REFERENCE = re.compile(r"\[(%?[A-Za-z_][\w.]*)\]")
_EMPTY = "{}"
PROGRESS_DIALOG = "ProgressDlg"


def _tokens(condition: str) -> list[tuple[str, str]]:
    tokens = []
    position = 0
    text = condition.strip()
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            message = f"unsupported condition text at {position}: {condition!r}"
            raise ValueError(message)
        opening, closing, operator, string, number, word = match.groups()
        if opening:
            tokens.append(("(", opening))
        elif closing:
            tokens.append((")", closing))
        elif operator:
            tokens.append(("op", operator))
        elif string is not None:
            tokens.append(("str", string))
        elif number:
            tokens.append(("int", number))
        elif word in ("NOT", "AND", "OR"):
            tokens.append((word, word))
        else:
            tokens.append(("name", word))
        position = match.end()
    return tokens


class _Parser:
    def __init__(self, condition: str, properties: dict) -> None:
        self._tokens = _tokens(condition)
        self._position = 0
        self._properties = properties

    def _peek(self):
        if self._position < len(self._tokens):
            return self._tokens[self._position]
        return ("end", "")

    def _take(self):
        token = self._peek()
        self._position += 1
        return token

    def parse(self) -> bool:
        result = self._or()
        if self._peek()[0] != "end":
            message = f"trailing condition text: {self._tokens[self._position :]}"
            raise ValueError(message)
        return result

    def _or(self) -> bool:
        result = self._and()
        while self._peek()[0] == "OR":
            self._take()
            right = self._and()
            result = result or right
        return result

    def _and(self) -> bool:
        result = self._not()
        while self._peek()[0] == "AND":
            self._take()
            right = self._not()
            result = result and right
        return result

    def _not(self) -> bool:
        if self._peek()[0] == "NOT":
            self._take()
            return not self._not()
        return self._comparison()

    def _comparison(self) -> bool:
        if self._peek()[0] == "(":
            self._take()
            result = self._or()
            if self._take()[0] != ")":
                message = "missing closing parenthesis"
                raise ValueError(message)
            return result
        left = self._value()
        if self._peek()[0] != "op":
            return left not in ("", "0")
        operator = self._take()[1]
        right = self._value()
        equal = left == right
        return equal if operator == "=" else not equal

    def _value(self) -> str:
        kind, text = self._take()
        if kind == "name":
            return str(self._properties.get(text, ""))
        if kind in ("str", "int"):
            return text
        message = f"expected a value, found {text!r}"
        raise ValueError(message)


def evaluate(condition: str | None, properties: dict) -> bool:
    if condition is None or not condition.strip():
        return True
    return _Parser(condition, properties).parse()


def format_text(value: str, properties: dict) -> str:
    return _PROPERTY_REFERENCE.sub(
        lambda match: str(properties.get(match.group(1), "")), value
    )


def parse_source(source: str):
    return parse_xml_text(source.encode("utf-8"))


def publishes(root) -> list[dict]:
    rows = []
    for index, element in enumerate(root.iter(f"{WIX}Publish")):
        row = dict(element.attrib)
        row["index"] = index
        rows.append(row)
    return rows


def _set_property(properties: dict, name: str, value: str) -> None:
    if value == _EMPTY:
        properties.pop(name, None)
        return
    formatted = format_text(value, properties)
    if formatted:
        properties[name] = formatted
    else:
        properties.pop(name, None)


def press(root, dialog: str, control: str, properties: dict) -> str | None:
    """Run one button's events in order; return the dialog it opens, if any."""
    rows = sorted(
        (
            row
            for row in publishes(root)
            if row["Dialog"] == dialog and row["Control"] == control
        ),
        key=lambda row: (int(row.get("Order", "0")), row["index"]),
    )
    opened = []
    for row in rows:
        if not evaluate(row.get("Condition"), properties):
            continue
        if "Property" in row:
            _set_property(properties, row["Property"], row["Value"])
        elif row.get("Event") == "NewDialog":
            opened.append(row["Value"])
    if len(opened) > 1:
        message = f"{dialog}/{control} opens more than one dialog: {opened}"
        raise AssertionError(message)
    return opened[0] if opened else None


def _entering_execute(root) -> list:
    actions = []
    previous = PROGRESS_DIALOG
    while True:
        following = [
            action
            for action in root.iter(f"{WIX}SetProperty")
            if action.get("After") == previous
        ]
        if not following:
            return actions
        actions.extend(following)
        previous = following[-1].get("Action")


def _entering_execute_ids(root) -> set:
    return {action.get("Action") for action in _entering_execute(root)}


def enter_execute(root, properties: dict) -> dict:
    """Apply what the UI sequence sets between its last page and the install."""
    for action in _entering_execute(root):
        if evaluate(action.get("Condition"), properties):
            _set_property(properties, action.get("Id"), action.get("Value"))
    return properties


def _sequenced(root, sequence: str) -> list:
    actions = [
        element
        for element in root.iter(f"{WIX}SetProperty")
        if element.get("Sequence") in (sequence, "both")
        and element.get("After") != PROGRESS_DIALOG
        and element.get("After") not in _entering_execute_ids(root)
    ]
    ordered = []
    previous = "AppSearch"
    remaining = list(actions)
    while remaining:
        following = [action for action in remaining if action.get("After") == previous]
        if len(following) != 1:
            message = f"SetProperty actions do not chain after {previous}"
            raise AssertionError(message)
        ordered.append(following[0])
        remaining.remove(following[0])
        previous = following[0].get("Action")
    return ordered


def run_set_properties(root, properties: dict, sequence: str = "execute") -> dict:
    for action in _sequenced(root, sequence):
        if evaluate(action.get("Condition"), properties):
            _set_property(properties, action.get("Id"), action.get("Value"))
    return properties


def refusals(root, properties: dict, table: str = "InstallExecuteSequence") -> list:
    messages = {
        action.get("Id"): action.get("Error")
        for action in root.iter(f"{WIX}CustomAction")
    }
    return [
        messages[custom.get("Action")]
        for sequence in root.iter(f"{WIX}{table}")
        for custom in sequence.iter(f"{WIX}Custom")
        if evaluate(custom.get("Condition"), properties)
    ]


def read_table(path, query: str) -> list[tuple[str, ...]]:
    """Rows of a read-only query on a built package (strings, as msilib gives)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        msilib = importlib.import_module("msilib")
    database = msilib.OpenDatabase(str(path), msilib.MSIDBOPEN_READONLY)
    view = database.OpenView(query)
    view.Execute(None)
    width = view.GetColumnInfo(msilib.MSICOLINFO_NAMES).GetFieldCount()
    rows = []
    while True:
        record = view.Fetch()
        if record is None:
            break
        rows.append(tuple(record.GetString(field) for field in range(1, width + 1)))
    view.Close()
    return rows


def word_count(path) -> int:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        msilib = importlib.import_module("msilib")
    database = msilib.OpenDatabase(str(path), msilib.MSIDBOPEN_READONLY)
    return database.GetSummaryInformation(0).GetProperty(15)
