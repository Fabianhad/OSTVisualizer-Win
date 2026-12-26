import itertools

from PySide6 import QtWidgets

_CONTROLS = (
    QtWidgets.QLabel,
    QtWidgets.QAbstractButton,
    QtWidgets.QLineEdit,
    QtWidgets.QComboBox,
    QtWidgets.QAbstractScrollArea,
)
_COMPOSED = (QtWidgets.QComboBox, QtWidgets.QAbstractScrollArea, QtWidgets.QLineEdit)


def _controls(dialog):
    found = []
    for widget in dialog.findChildren(QtWidgets.QWidget):
        owner = widget.parentWidget()
        while owner is not dialog and not isinstance(owner, _COMPOSED):
            owner = owner.parentWidget()
        if owner is dialog and isinstance(widget, _CONTROLS):
            found.append(widget)
    return found


def _place(dialog, widget):
    rect = widget.rect()
    rect.moveTopLeft(widget.mapTo(dialog, rect.topLeft()))
    return rect


def _described(widget):
    text = widget.text() if hasattr(widget, "text") else ""
    return f"{type(widget).__name__} {text!r}"


def assert_every_control_has_its_own_place(test, dialog, title, labels):
    dialog.show()
    QtWidgets.QApplication.processEvents()
    test.assertEqual(dialog.windowTitle(), title)
    controls = _controls(dialog)
    test.assertTrue(controls)
    shown = [w.text() for w in controls if isinstance(w, QtWidgets.QLabel)]
    for label in labels:
        test.assertIn(label, shown)
    for widget in vars(dialog).values():
        if isinstance(widget, _CONTROLS):
            test.assertIn(widget, controls, _described(widget))
    for widget in controls:
        test.assertTrue(widget.isVisible(), _described(widget))
        test.assertTrue(
            dialog.rect().contains(_place(dialog, widget)), _described(widget)
        )
    for first, second in itertools.combinations(controls, 2):
        if first.isAncestorOf(second) or second.isAncestorOf(first):
            continue
        test.assertFalse(
            _place(dialog, first).intersects(_place(dialog, second)),
            f"{_described(first)} / {_described(second)}",
        )
