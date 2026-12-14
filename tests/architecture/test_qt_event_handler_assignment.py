"""PySide never calls a Qt event handler assigned on an existing widget
(`widget.mousePressEvent = handler`): Qt dispatches events to the C++ virtual,
not to an instance attribute. Subclass or use an event filter instead."""

import ast
import unittest

from tests.paths import REPO_ROOT

_HANDLERS = frozenset(
    {
        "changeEvent",
        "closeEvent",
        "contextMenuEvent",
        "dragEnterEvent",
        "dragLeaveEvent",
        "dragMoveEvent",
        "dropEvent",
        "enterEvent",
        "event",
        "eventFilter",
        "focusInEvent",
        "focusOutEvent",
        "hideEvent",
        "keyPressEvent",
        "keyReleaseEvent",
        "leaveEvent",
        "mouseDoubleClickEvent",
        "mouseMoveEvent",
        "mousePressEvent",
        "mouseReleaseEvent",
        "moveEvent",
        "paintEvent",
        "resizeEvent",
        "showEvent",
        "timerEvent",
        "wheelEvent",
    }
)


def assigned_event_handlers(source: str) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        found.extend(
            (node.lineno, ast.unparse(target))
            for target in targets
            if isinstance(target, ast.Attribute) and target.attr in _HANDLERS
        )
    return found


class QtEventHandlerAssignmentTests(unittest.TestCase):
    def test_the_rule_finds_an_assigned_handler(self):
        self.assertEqual(
            assigned_event_handlers("edit.mousePressEvent = handler\n"),
            [(1, "edit.mousePressEvent")],
        )
        self.assertEqual(
            assigned_event_handlers("def mousePressEvent(self, e): pass\n"), []
        )

    def test_production_code_assigns_no_qt_event_handler(self):
        offenders = []
        for path in sorted((REPO_ROOT / "ost_visualizer").rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            for line, target in assigned_event_handlers(source):
                offenders.append(
                    f"{path.relative_to(REPO_ROOT).as_posix()}:{line}: {target}"
                )
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
