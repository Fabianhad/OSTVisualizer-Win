"""The saved window layout survives a file in use and a file that cannot be copied."""

import hashlib
import json
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.domain.aggregates.workspace_state_aggregate import (
    WorkspaceStateAggregate,
)
from ost_visualizer.domain.entities.workspace_state import SavedSidebars, WorkspaceState
from ost_visualizer.infrastructure.persistence.repositories import (
    json_repository_base,
)
from ost_visualizer.infrastructure.persistence.repositories.json_workspace_state_repository import (
    JsonWorkspaceStateRepository,
)
from tests.domain.entities.test_workspace_state import custom_workspace
from tests.helpers import skips
from tests.helpers.file_in_use import SHARE_NOTHING, SHARE_READING, OtherProgram

LOGGER = "test.window_layout_in_use"


@skips.requires_windows
class WindowLayoutInUseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "workspace_state.json"
        self.logger = logging.getLogger(LOGGER)
        self.logger.propagate = False
        self.records = []
        handler = logging.Handler()
        handler.emit = lambda record: self.records.append(record.getMessage())
        self.logger.addHandler(handler)
        self.addCleanup(self.logger.removeHandler, handler)
        budget = patch.object(
            json_repository_base,
            "_SAVED_FILE_WAITS",
            json_repository_base._SharedWaits(),
        )
        budget.start()
        self.addCleanup(budget.stop)

    def store(self, **changes):
        state = WorkspaceState(
            dialog_sizes={"areas": [640, 480]}, dock_layouts={"takeoff": "{}"}
        )
        content = json.dumps({**state.to_dict(), **changes}).encode()
        self.path.write_bytes(content)
        return content

    def lock(self, sharing=SHARE_NOTHING):
        program = OtherProgram(self.path, sharing)
        self.addCleanup(program.let_go)
        return program

    def start(self):
        self.model = WorkspaceStateAggregate(
            JsonWorkspaceStateRepository(self.path, self.logger), self.logger
        )
        return self.model

    def resize(self, name, size):
        state = self.model.state
        state.dialog_sizes[name] = size
        self.model.update_state(state)

    def saved(self):
        return json.loads(self.path.read_bytes())

    def copy_path(self, content):
        name = hashlib.sha256(content).hexdigest()[:12]
        return self.path.with_name(f"workspace_state.unreadable-{name}.json")

    def copies(self):
        return list(self.path.parent.glob("workspace_state.unreadable-*.json"))

    def test_a_layout_released_after_a_moment_is_read_at_the_start(self):
        self.store()
        program = self.lock()
        release = threading.Timer(0.05, program.let_go)
        release.start()
        self.start()
        release.join()
        self.assertEqual(self.model.state.dialog_sizes, {"areas": [640, 480]})
        self.assertFalse(self.model.file_was_not_read)
        self.assertEqual(self.records, [])
        self.resize("layers", [300, 200])
        self.assertEqual(
            self.saved()["dialog_sizes"], {"areas": [640, 480], "layers": [300, 200]}
        )

    def test_a_layout_that_stays_in_use_is_not_saved_in_that_session(self):
        content = self.store()
        program = self.lock()
        started = time.monotonic()
        self.start()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(self.model.file_was_not_read)
        (message,) = self.records
        self.assertTrue(message.startswith("Error reading workspace state: "))
        self.assertEqual(self.model.state, WorkspaceState())
        self.resize("layers", [300, 200])
        program.let_go()
        self.resize("areas", [500, 400])
        self.assertEqual(
            self.model.state.dialog_sizes, {"layers": [300, 200], "areas": [500, 400]}
        )
        self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.start().state.dialog_sizes, {"areas": [640, 480]})

    def test_a_layout_that_starts_with_a_byte_order_mark_is_read(self):
        content = b"\xef\xbb\xbf" + self.store()
        self.path.write_bytes(content)
        self.start()
        self.assertEqual(self.model.state.dialog_sizes, {"areas": [640, 480]})
        self.assertEqual(self.copies(), [])

    def test_a_missing_layout_starts_with_the_default_and_is_saved(self):
        self.start()
        self.assertFalse(self.model.file_was_not_read)
        self.assertFalse(self.model.damaged_file_has_no_copy)
        self.resize("areas", [500, 400])
        self.assertEqual(self.saved()["dialog_sizes"], {"areas": [500, 400]})
        self.assertEqual(self.records, [])

    def test_a_damaged_part_is_kept_in_a_copy_and_the_other_parts_stay(self):
        for part, damaged in (
            ("main_window", 5),
            ("dialog_maximized", {"areas": "yes"}),
            ("header_layouts", {"open_databases": {"widths": "wide"}}),
            ("project_workspace", {"expanded_node_keys": True}),
            ("takeoff_workspace", {"view_2d_tab_visible": "maybe"}),
        ):
            with self.subTest(part=part):
                content = self.store(**{part: damaged})
                self.records.clear()
                self.start()
                self.assertEqual(self.model.state.dialog_sizes, {"areas": [640, 480]})
                (message,) = self.records
                self.assertIn(part, message)
                self.assertNotIn("maybe", message)
                self.assertEqual(self.copy_path(content).read_bytes(), content)

    def test_a_number_and_a_yes_or_no_never_stand_for_each_other(self):
        for changes, named in (
            ({"dialog_maximized": {"areas": 1}}, "dialog_maximized"),
            (
                {"takeoff_workspace": {"view_2d_tab_visible": 1}},
                "takeoff_workspace.view_2d_tab_visible",
            ),
            (
                {"project_workspace": {"selected_node": 5}},
                "project_workspace.selected_node",
            ),
        ):
            with self.subTest(named):
                self.store(**changes)
                self.records.clear()
                self.start()
                (message,) = self.records
                self.assertIn(named, message)

    def test_a_layout_with_every_part_filled_in_is_not_damaged(self):
        state = custom_workspace()
        state.saved_sidebars = SavedSidebars(300, 200, 150, 100, True, False, True)
        self.path.write_text(json.dumps(state.to_dict()), encoding="utf-8")
        self.start()
        self.assertEqual(self.model.state.to_dict(), state.to_dict())
        self.assertEqual(self.records, [])
        self.assertEqual(self.copies(), [])

    def test_an_unknown_value_or_an_older_file_is_not_damaged(self):
        for changes in (
            {"takeoff_workspace": {"active_view": "4d", "new_option": 1}},
            {"schema_version": 3, "toolbar_visibility": {"plan_tools_toolbar": True}},
            {"project_workspace": {"selected_node": None, "expanded_node_keys": None}},
            {"header_layouts": {"areas": {"widths": {"name": 5}, "order": []}}},
            {"takeoff_workspace": {"annotation_styles": {"5": {"text_align": 5}}}},
            {"main_window": None},
            {
                "project_workspace": {
                    "selected_node": {"kind": "page", "file_path": "a.mdb"}
                }
            },
        ):
            with self.subTest(changes=changes):
                self.store(**changes)
                self.start()
                self.assertEqual(self.copies(), [])
                self.assertEqual(self.records, [])
                self.assertEqual(self.model.state.dialog_sizes, {"areas": [640, 480]})

    def test_a_damaged_layout_without_a_copy_is_left_alone_until_a_copy_works(self):
        content = self.store(main_window=5)
        obstacle = self.copy_path(content)
        obstacle.mkdir()
        self.start()
        self.assertTrue(self.model.damaged_file_has_no_copy)
        self.assertEqual(self.model.state.dialog_sizes, {"areas": [640, 480]})
        self.resize("areas", [500, 400])
        self.resize("areas", [501, 401])
        self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual(len(self.records), 1)
        obstacle.rmdir()
        self.resize("areas", [502, 402])
        self.assertEqual(self.copy_path(content).read_bytes(), content)
        self.assertEqual(self.saved()["dialog_sizes"], {"areas": [502, 402]})
        self.assertFalse(self.model.damaged_file_has_no_copy)
        self.assertEqual(len(self.records), 2)
        self.assertIn("(main_window)", self.records[-1])
        self.assertIn(self.copy_path(content).name, self.records[-1])

    def test_a_blocked_save_is_logged_and_raised(self):
        content = self.store()
        self.start()
        program = self.lock(SHARE_READING)
        with self.assertRaises(PermissionError):
            self.resize("areas", [500, 400])
        program.let_go()
        self.assertEqual(self.path.read_bytes(), content)
        self.assertTrue(
            self.records[-1].startswith("Error saving workspace state: "), self.records
        )

    def test_a_reload_shows_what_the_file_holds_now(self):
        self.store()
        self.start()
        self.store(dialog_sizes={"areas": [700, 500]})
        self.model.reload()
        self.assertEqual(self.model.state.dialog_sizes, {"areas": [700, 500]})
        self.path.unlink()
        self.model.reload()
        self.assertEqual(self.model.state, WorkspaceState())

    def test_a_part_refused_by_the_window_protects_the_file_too(self):
        content = self.store()
        self.start()
        self.copy_path(content).mkdir()
        self.model.keep_unreadable(["main window geometry"])
        self.resize("areas", [500, 400])
        self.assertEqual(self.path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
