"""Random user sequences on a dock host, checked against the layout invariants.

Run a larger range from the command line, one process per range:
python -B -m tests.integration.docking.test_dock_hunt 0 1000
"""

import sys
import unittest

from PySide6 import QtCore, QtTest, QtWidgets

from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from tests.presentation.components.dock_support import (
    Event,
    Qt,
    application,
    make_scene,
    send_mouse,
)

STEPS = 14
HIDE_AT_EDGE_CHANCE = 0.6
SEEDS = 40
OPERATIONS = (
    "drag",
    "drag",
    "drag",
    "drag",
    "escape",
    "lost",
    "double",
    "resize",
    "tab",
    "hide",
    "show",
    "edge",
    "slide",
    "current",
    "split",
    "restore",
    "reset",
    "abandon",
)


class DockWalk:
    """One seeded sequence. ``steps`` names what happened, for a failure."""

    def __init__(self, scene, seed):
        self.app = application()
        self.scene = scene
        self.host = scene.host
        self.panels = tuple(scene.panels)
        self.items = (*scene.toolbars, *scene.panels)
        self.random = NonCryptographicRandom(seed)
        self.seed = seed
        self.steps = []
        self.default = self.host.save_layout()

    def run(self, steps=STEPS):
        for _ in range(steps):
            operation = self.random.choice(OPERATIONS)
            item = self.random.choice(self.items)
            self.steps.append((operation, item))
            self.apply(operation, item)
            problem = self.problem()
            if problem:
                return problem
        return self.final_problem()

    def point(self):
        return self.scene.at(0, 0) + QtCore.QPoint(
            self.random.randrange(-150, self.host.width() + 150),
            self.random.randrange(-80, self.host.height() + 80),
        )

    def grab(self, item, end):
        if self.scene.handle(item) is None:
            return None
        handle, start = self.scene.press(item)
        self.scene.move(handle, start, end, steps=3)
        return handle

    def apply(self, operation, item):
        if operation in ("drag", "escape", "lost", "abandon"):
            end = self.point()
            before = self.host.save_layout()
            handle = self.grab(item, end)
            if handle is None:
                return
            if operation == "drag":
                self.scene.release(handle, end)
                return
            if operation == "escape":
                self.scene.escape()
                self.scene.release(handle, end)
            elif operation == "lost":
                send_mouse(
                    self.scene.window,
                    Event.MouseMove,
                    end,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.NoButton,
                )
            else:
                self.host.set_item_available(item, False)
                self.host.set_item_available(item, True)
            if self.host.save_layout() != before:
                self.steps.append(("changed by a cancelled drag", item))
                self.default = ""
        elif operation == "double":
            if self.scene.handle(item) is not None:
                self.scene.double_click(item)
        elif operation == "resize":
            self.scene.window.resize(
                self.random.randrange(300, 1300), self.random.randrange(300, 900)
            )
        elif operation == "tab":
            self.scene.tabs.setCurrentIndex(self.random.randrange(2))
        elif operation in ("hide", "show"):
            self.host.set_item_visible(item, operation == "show")
        elif operation == "edge" and item in self.panels:
            self.host.set_auto_hidden(item, self.random.random() < HIDE_AT_EDGE_CHANCE)
        elif operation == "slide":
            self.host.open_edge_panel(item)
        elif operation == "current" and item in self.panels:
            self.host.set_current_panel(item)
        elif operation == "split":
            self.split()
        elif operation == "restore":
            self.host.restore_layout(self.host.save_layout())
        elif operation == "reset":
            self.host.reset_layout()

    def split(self):
        splitters = [
            widget
            for widget in self.host.findChildren(QtWidgets.QWidget, "dockSplitter")
            if widget.isVisible()
        ]
        if not splitters:
            return
        splitter = self.random.choice(splitters)
        start = splitter.mapToGlobal(splitter.rect().center())
        end = self.point()
        send_mouse(
            splitter,
            Event.MouseButtonPress,
            start,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        self.scene.move(splitter, start, end, steps=2)
        self.scene.release(splitter, end)

    def problem(self):
        self.app.processEvents()
        problems = list(self.host.layout_problems())
        if self.host.is_interacting():
            problems.append("a drag is stuck")
        if self.scene.find("dockIndicator") or self.scene.find("dockGhost"):
            problems.append("a drag mark stayed")
        on_tab = self.host.isVisible()
        screens = [screen.availableGeometry() for screen in self.app.screens()]
        for item, widget in (*self.scene.toolbars.items(), *self.scene.panels.items()):
            if not self.host.isAncestorOf(widget) and not self._owned(widget):
                problems.append(f"{item} left the host")
            mode = self.host.item_mode(item)
            expected = on_tab and self.host.is_item_shown(item)
            if mode == "auto_hidden":
                expected = expected and self.host.open_edge_panel_id() == item
            elif item in self.panels:
                expected = expected and self._is_current(item, widget)
            if widget.isVisible() != expected:
                problems.append(f"{item} visible={widget.isVisible()} mode={mode}")
            floating = widget.window() is not self.scene.window
            if widget.isVisible() and floating != (mode != "docked"):
                problems.append(f"{item} mode={mode} but its window says otherwise")
            if widget.isVisible() and floating and mode == "floating":
                corner = widget.window().geometry().topLeft()
                if not any(screen.contains(corner) for screen in screens):
                    problems.append(f"{item} cannot be reached at {corner}")
        return problems

    def _owned(self, widget):
        while widget is not None and widget is not self.scene.window:
            widget = widget.parentWidget()
        return widget is not None

    def _is_current(self, item, widget):
        siblings = [
            other
            for other in self.panels
            if other != item
            and self.scene.panels[other].parentWidget() is widget.parentWidget()
            and self.scene.panels[other].isVisible()
        ]
        return not siblings

    def final_problem(self):
        # An open edge panel is not part of the layout; leaving the tab closes it.
        self.scene.tabs.setCurrentIndex(0)
        self.scene.tabs.setCurrentIndex(1)
        saved = self.host.save_layout()
        places = self.places()
        self.host.reset_layout()
        self.host.restore_layout(saved)
        self.app.processEvents()
        if self.host.save_layout() != saved or self.places() != places:
            return ["the restored layout differs from the saved one"]
        self.host.reset_layout()
        if self.host.save_layout() != self.default:
            return ["Reset Layout did not return to the default"]
        problem = self.problem()
        if problem:
            return problem
        for item in self.items:
            self.host.set_item_visible(item, True)
        if not all(
            self.host.is_item_shown(item) and self.host.item_mode(item) == "docked"
            for item in self.items
        ):
            return ["an item is unreachable after Reset Layout"]
        return []

    def places(self):
        self.app.processEvents()
        return {item: self.host.item_rect(item).getRect() for item in self.items}


class DockHuntTests(unittest.TestCase):
    def test_random_sequences_keep_every_item_reachable(self):
        for seed in range(SEEDS):
            walk = DockWalk(make_scene(self), seed)
            problem = walk.run()
            self.assertEqual(problem, [], f"seed {seed}: {walk.steps}")
            self.doCleanups()

    def test_the_sequence_that_docked_a_floating_toolbar_again(self):
        """Phase 0 seed 5767: tab, resize, hide, show, float, then restore."""
        scene = make_scene(self)
        scene.tabs.setCurrentIndex(0)
        scene.tabs.setCurrentIndex(1)
        scene.window.resize(700, 640)
        scene.host.set_item_visible("bar0", False)
        scene.host.set_item_visible("bar0", True)
        scene.drag("bar2", scene.at(120, 450))
        scene.window.resize(1030, 780)
        application().processEvents()
        saved = scene.host.save_layout()
        scene.host.reset_layout()
        application().processEvents()
        scene.host.restore_layout(saved)
        for wait in (0, 100, 400):
            QtTest.QTest.qWait(wait)
            self.assertEqual(scene.host.item_mode("bar2"), "floating")
            self.assertIsNot(scene.toolbars["bar2"].window(), scene.window)
            self.assertEqual(scene.host.save_layout(), saved)


def hunt(first, last):
    failures = 0

    class Holder(unittest.TestCase):
        def runTest(self):
            """Only holds the clean-up of each scene."""

    for seed in range(first, last):
        holder = Holder()
        walk = DockWalk(make_scene(holder), seed)
        problem = walk.run()
        if problem:
            failures += 1
            sys.stdout.write(f"seed {seed}: {problem} after {walk.steps}\n")
        holder.doCleanups()
    sys.stdout.write(f"seeds {first}..{last - 1}: {failures} failures\n")
    return failures


if __name__ == "__main__":
    sys.exit(1 if hunt(int(sys.argv[1]), int(sys.argv[2])) else 0)
