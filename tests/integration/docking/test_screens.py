"""Floating toolbars and panels follow the screens that exist.

Qt's offscreen plugin reads its screens from a file, so each screen set runs in
its own process: python -B -m tests.integration.docking.test_screens <layout>.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PySide6 import QtCore, QtGui

from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT
from tests.presentation.components.dock_support import make_scene

FIRST = {"name": "one", "x": 0, "y": 0, "width": 1600, "height": 900, "dpr": 1}
SECOND = {"name": "two", "x": 1600, "y": 0, "width": 1920, "height": 1080, "dpr": 1.5}
TIMEOUT_SECONDS = 60
FLOATS = {
    "bar1": QtCore.QRect(1900, 200, 200, 40),
    "panel0": QtCore.QRect(2000, 400, 260, 220),
}


def child(layout):
    cleanups = []

    class Owner:
        addCleanup = staticmethod(cleanups.append)

    scene = make_scene(Owner)
    app = QtGui.QGuiApplication.instance()
    if layout:
        scene.host.restore_layout(layout)
    else:
        for item, rect in FLOATS.items():
            scene.host.float_items([item], rect)
    app.processEvents()
    screens = QtGui.QGuiApplication.screens()
    result = {
        "screens": [screen.name() for screen in screens],
        "layout": scene.host.save_layout(),
        "modes": scene.modes(),
        "on": {},
        "problems": scene.host.layout_problems(),
    }
    for item in FLOATS:
        rect = scene.host.item_rect(item)
        result["on"][item] = [
            screen.name()
            for screen in screens
            if screen.availableGeometry().contains(rect)
        ]
    scene.host.reset_layout()
    app.processEvents()
    result["after_reset"] = sorted(set(scene.modes().values()))
    for cleanup in cleanups:
        cleanup()
    return result


class DockScreenTests(unittest.TestCase):
    def run_child(self, screens, layout=""):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "screens.json").write_text(
                json.dumps({"screens": screens}), encoding="utf-8"
            )
            environment = isolated_child_environment(self)
            environment["QT_QPA_PLATFORM"] = "offscreen:configfile=screens.json"
            environment["PYTHONPATH"] = str(REPO_ROOT)
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            finished = subprocess.run(
                [sys.executable, "-B", "-m", __spec__.name, layout],
                cwd=folder,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=TIMEOUT_SECONDS,
            )
        self.assertEqual(finished.returncode, 0, finished.stderr[-3000:])
        return json.loads(finished.stdout.splitlines()[-1])

    def test_floats_of_a_removed_screen_return_and_go_back_when_it_does(self):
        both = self.run_child([FIRST, SECOND])
        self.assertEqual(both["screens"], ["one", "two"])
        self.assertEqual(both["on"], {item: ["two"] for item in FLOATS})
        single = self.run_child([FIRST], both["layout"])
        self.assertEqual(single["screens"], ["one"])
        self.assertEqual(single["on"], {item: ["one"] for item in FLOATS})
        self.assertEqual({single["modes"][item] for item in FLOATS}, {"floating"})
        self.assertEqual(single["layout"], both["layout"])
        again = self.run_child([FIRST, SECOND], single["layout"])
        self.assertEqual(again["on"], both["on"])
        for result in (both, single, again):
            self.assertEqual(result["problems"], [])
            self.assertEqual(result["after_reset"], ["docked"])

    def test_a_screen_with_another_scale_and_size_keeps_the_floats_inside(self):
        both = self.run_child([FIRST, SECOND])
        for change in (
            {"dpr": 1},
            {"dpr": 2.5},
            {"width": 1280, "height": 720},
            {"x": -1920},
            {"y": 900, "x": 0},
        ):
            with self.subTest(change=change):
                moved = self.run_child([FIRST, {**SECOND, **change}], both["layout"])
                self.assertEqual(moved["on"], {item: ["two"] for item in FLOATS})


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.stdout.write("\n" + json.dumps(child(*sys.argv[1:])) + "\n")
