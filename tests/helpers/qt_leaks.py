"""Fail a Qt test that leaves top-level widgets alive.
A parentless widget that outlives its test is destroyed later, by garbage
collection or while another test changes the application palette, and that
can corrupt the heap far away from the test that made it. Call
``guard_top_level_widgets(self)`` at the start of the test (or in ``setUp``):
it registers a cleanup that runs after the test's own cleanups, flushes
deferred deletes and fails when a new ownerless top-level widget is still alive.
Popups owned by a live parent (menus, combo popups, popup frames) and Qt's own
tooltip label are not leaks.
"""

from itertools import count

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

QT_OWNED_TOP_LEVEL_OBJECT_NAMES = frozenset({"qtooltip_label"})
_mark_numbers = count(1)


def _test_left_top_level_widgets_alive(leaked) -> AssertionError:
    return AssertionError(
        "the test left top-level widgets alive: "
        f"{leaked}"
        "; delete them (shiboken6.delete or deleteLater) in a cleanup",
    )


def flush_deferred_deletes() -> None:
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    for _ in range(3):
        QtCore.QCoreApplication.sendPostedEvents(
            None, QtCore.QEvent.Type.DeferredDelete
        )
        app.processEvents()


def mark_live_top_levels() -> str:
    """Mark the current top-level widgets and return the name of the mark.
    The mark is a property of the widget itself: the ``id()`` of its wrapper and
    its address in memory can both pass to a widget created later."""
    mark = f"leakGuardMark{next(_mark_numbers)}"
    app = QtWidgets.QApplication.instance()
    if app is not None:
        for widget in app.topLevelWidgets():
            if isValid(widget):
                widget.setProperty(mark, True)
    return mark


def leaked_top_levels(mark: str) -> list:
    """Names of the ownerless top-level widgets created since ``mark``."""
    flush_deferred_deletes()
    app = QtWidgets.QApplication.instance()
    if app is None:
        return []
    return sorted(
        type(widget).__name__
        for widget in app.topLevelWidgets()
        if isValid(widget)
        and not widget.property(mark)
        and widget.parent() is None
        and widget.objectName() not in QT_OWNED_TOP_LEVEL_OBJECT_NAMES
    )


def guard_top_level_widgets(testcase) -> None:
    mark = mark_live_top_levels()

    def check():
        leaked = leaked_top_levels(mark)
        if leaked:
            raise _test_left_top_level_widgets_alive(leaked)

    testcase.addCleanup(check)
