"""Unreadable workspace state is set aside once, byte for byte."""

import json
import logging
import tempfile
import unittest
from pathlib import Path

from ost_visualizer.domain.aggregates.workspace_state_aggregate import (
    WorkspaceStateAggregate,
)
from ost_visualizer.domain.entities.workspace_state import WorkspaceState
from ost_visualizer.infrastructure.persistence.repositories.json_workspace_state_repository import (
    JsonWorkspaceStateRepository,
)

LOGGER = "test.workspace_state"


class WorkspaceStateQuarantineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "workspace_state.json"

    def aggregate(self):
        logger = logging.getLogger(LOGGER)
        return WorkspaceStateAggregate(
            JsonWorkspaceStateRepository(self.path, logger), logger
        )

    def kept(self):
        return sorted(self.path.parent.glob("workspace_state.unreadable-*.json"))

    def test_a_damaged_file_is_kept_byte_for_byte_with_one_warning(self):
        good = json.dumps(WorkspaceState().to_dict()).encode()
        for name, damaged in {
            "truncated": good[: len(good) // 2],
            "empty": b"",
            "not text": b"\xff\xfe\x00{",
            "a list": b"[1, 2]\r\n",
        }.items():
            with self.subTest(name):
                self.path.write_bytes(damaged)
                before = set(self.kept())
                with self.assertLogs(LOGGER, "DEBUG") as logs:
                    aggregate = self.aggregate()
                self.assertEqual([r.levelno for r in logs.records], [logging.WARNING])
                self.assertEqual(aggregate.state, WorkspaceState())
                (kept,) = set(self.kept()) - before
                self.assertIn(kept.name, logs.output[0])
                self.assertEqual(kept.read_bytes(), damaged)
                aggregate.update_state(WorkspaceState())
                self.assertEqual(kept.read_bytes(), damaged)

    def test_a_missing_or_valid_file_sets_nothing_aside(self):
        with self.assertNoLogs(LOGGER, "DEBUG"):
            self.aggregate().update_state(WorkspaceState())
            self.aggregate()
        self.assertEqual(self.kept(), [])

    def test_a_reported_part_keeps_the_file_as_it_was_loaded(self):
        text = json.dumps({"dock_layouts": {"takeoff": "broken"}}, indent=7)
        self.path.write_text(text, encoding="utf-8")
        aggregate = self.aggregate()
        aggregate.update_state(aggregate.state)
        with self.assertLogs(LOGGER, "DEBUG") as logs:
            aggregate.keep_unreadable(["takeoff layout: broken"])
        self.assertEqual([r.levelno for r in logs.records], [logging.WARNING])
        self.assertIn("takeoff layout: broken", logs.output[0])
        (kept,) = self.kept()
        self.assertEqual(kept.read_text(encoding="utf-8"), text)

    def test_a_copy_that_cannot_be_written_is_said_in_the_same_warning(self):
        self.path.write_bytes(b"{")
        logger = logging.getLogger(LOGGER)
        repository = JsonWorkspaceStateRepository(self.path, logger)

        def refuse():
            raise PermissionError(13, "denied")

        repository.keep_aside = refuse
        with self.assertLogs(LOGGER, "DEBUG") as logs:
            aggregate = WorkspaceStateAggregate(repository, logger)
        self.assertEqual([r.levelno for r in logs.records], [logging.WARNING])
        self.assertIn("denied", logs.output[0])
        self.assertEqual(aggregate.state, WorkspaceState())


class DockLayoutStateTests(unittest.TestCase):
    def test_layouts_round_trip_as_text_per_tab(self):
        state = WorkspaceState()
        state.dock_layouts = {"takeoff": '{"version":1}', "summary": "other"}
        self.assertEqual(WorkspaceState.from_dict(state.to_dict()), state)

    def test_a_layout_of_another_type_stays_visible_as_unreadable(self):
        restored = WorkspaceState.from_dict({"dock_layouts": {"takeoff": [1, None]}})
        self.assertEqual(restored.dock_layouts, {"takeoff": "[1, null]"})
        restored = WorkspaceState.from_dict({"dock_layouts": 5})
        self.assertEqual(restored.dock_layouts, {"": "5"})
        self.assertEqual(WorkspaceState.from_dict({}).dock_layouts, {})


if __name__ == "__main__":
    unittest.main()
