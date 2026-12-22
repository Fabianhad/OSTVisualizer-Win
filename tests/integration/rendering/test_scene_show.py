"""The 3D view shows the current scene every time it becomes visible."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.presentation.config import TAB_INDEX_TAKEOFF
from tests.helpers import skips
from tests.integration.rendering.scene_show_support import (
    BACKGROUND,
    PAGES,
    PROJECTS,
    SUMMARY,
    SceneStage,
)

LOGGER = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
SEEDS = 60
SLOW_SEEDS = 4000
STEPS = 14


class _StageCase(unittest.TestCase):
    def setUp(self):
        self.stage = SceneStage()
        self.addCleanup(self.stage.close)

    def assert_scene_shown(self):
        self.assertEqual(self.stage.problem(), "")
        self.assertNotEqual(self.stage.shown_frame(), BACKGROUND)


class SceneShowTests(_StageCase):
    def test_every_return_from_2d_shows_the_unchanged_scene_without_a_rebuild(self):
        requests = self.stage.worker.requests
        for turn in range(4):
            with self.subTest(turn=turn):
                self.stage.show_2d()
                self.stage.show_3d()
                self.assert_scene_shown()
        self.assertEqual(self.stage.worker.requests, requests)

    def test_a_change_made_on_another_tab_is_shown_after_one_refresh(self):
        for tab in (PROJECTS, SUMMARY):
            with self.subTest(tab=tab):
                self.stage.show_tab(tab)
                self.stage.edit(PAGES[0])
                requests = self.stage.worker.requests
                self.stage.show_tab(TAB_INDEX_TAKEOFF)
                self.assert_scene_shown()
                self.assertEqual(self.stage.worker.requests, requests + 1)

    def test_a_scene_that_arrives_on_another_tab_is_shown_on_return(self):
        self.stage.edit(PAGES[0])
        self.stage.show_tab(PROJECTS)
        self.stage.worker.deliver()
        requests = self.stage.worker.requests
        self.stage.show_tab(TAB_INDEX_TAKEOFF)
        self.assert_scene_shown()
        self.assertEqual(self.stage.worker.requests, requests)

    def test_a_page_change_during_a_refresh_does_not_block_the_next_one(self):
        self.stage.show_2d()
        self.stage.edit(PAGES[0])
        self.stage.show_3d()
        self.stage.show_2d()
        self.stage.select_pages([PAGES[1]])
        self.stage.worker.deliver()
        self.stage.show_3d()
        self.assert_scene_shown()

    def test_an_edit_during_a_refresh_is_not_lost(self):
        self.stage.show_2d()
        self.stage.edit(PAGES[0])
        self.stage.show_3d()
        self.stage.show_2d()
        self.stage.edit(PAGES[0])
        self.stage.worker.deliver()
        self.stage.show_3d()
        self.assert_scene_shown()

    def test_a_scene_that_arrives_during_a_database_refresh_is_requested_again(self):
        self.stage.edit(PAGES[0])
        self.stage.coordinator._nav.is_refreshing = True
        self.stage.worker.deliver()
        self.stage.coordinator._nav.is_refreshing = False
        self.stage.coordinator._flush_dirty_mesh_refresh_if_needed()
        self.assert_scene_shown()

    def test_a_request_that_was_dropped_gives_the_held_scene_back(self):
        self.stage.show_2d()
        self.stage.viewer.prepare_scene_refresh(self.stage.bid_ref, self.stage.selected)
        self.stage.show_3d()
        self.assert_scene_shown()
        self.assertFalse(self.stage.viewer._scene_refresh_pending)

    def test_a_dropped_request_in_a_visible_view_starts_drawing_again(self):
        viewer = self.stage.viewer
        viewer.prepare_scene_refresh(self.stage.bid_ref, self.stage.selected)
        viewer.suspend_rendering()
        self.assertTrue(
            viewer.present_displayed_scene(viewer._displayed_scene_identity)
        )
        self.assert_scene_shown()

    def test_a_hidden_view_draws_no_frames(self):
        self.stage.show_2d()
        frames = self.stage.renderer.frames
        self.stage.edit(PAGES[0])
        self.stage.app.processEvents()
        self.assertEqual(self.stage.renderer.frames, frames)
        self.assertFalse(self.stage.viewer._scene_frame_timer.isActive())


class MissingSceneFrameTests(_StageCase):
    def _lose_the_frame(self):
        self.stage.viewer.suspend_rendering()
        self.stage.viewer._scene_frame_timer.stop()

    def test_an_empty_frame_is_logged_once_and_redrawn_once(self):
        self._lose_the_frame()
        requests = self.stage.worker.requests
        with self.assertLogs(LOGGER, "WARNING") as logs:
            self.stage.viewer._check_scene_frame()
        self.assertEqual(len(logs.output), 1)
        line = logs.records[0].getMessage()
        for name in (
            "widget=",
            "viewport=",
            "near=",
            "far=",
            "bounds=",
            "meshes=1",
            "instances=0",
            "scene=",
            "dirty=False",
            "suspended=True",
            "refresh_pending=False",
            "plan_upload_pending=False",
            "camera_finite=True",
        ):
            self.assertIn(name, line)
        self.assertEqual(self.stage.worker.requests, requests + 1)
        self.assert_scene_shown()

    def test_the_redraw_is_tried_once_for_each_time_the_view_is_shown(self):
        self._lose_the_frame()
        with self.assertLogs(LOGGER, "WARNING"):
            self.stage.viewer._check_scene_frame()
        self.stage.worker.deliver()
        self.assertFalse(self.stage.viewer._scene_frame_timer.isActive())

    def test_the_frame_is_checked_each_time_the_view_is_shown(self):
        timer = self.stage.viewer._scene_frame_timer
        self.stage.show_2d()
        self.assertFalse(timer.isActive())
        self.stage.show_3d()
        self.assertTrue(timer.isActive())
        self.assertTrue(timer.isSingleShot())

    def test_a_frame_without_a_viewport_is_reported(self):
        self.stage.renderer.resize_calls.append((0, 0))
        with self.assertLogs(LOGGER, "WARNING") as logs:
            self.stage.viewer._check_scene_frame()
        self.assertIn("viewport=(0, 0)", logs.output[0])

    def test_the_report_names_the_clip_planes_of_the_camera(self):
        near, far = 2.0, 50.0
        self.stage.renderer.view_projection[:] = [
            *(1.0, 0.0, 0.0, 0.0),
            *(0.0, 1.0, 0.0, 0.0),
            *(0.0, 0.0, -(far + near) / (far - near), -1.0),
            *(0.0, 0.0, -2.0 * far * near / (far - near), 0.0),
        ]
        state = self.stage.viewer._scene_frame_state()
        self.assertAlmostEqual(state.near, near)
        self.assertAlmostEqual(state.far, far)

    def test_a_scene_that_is_still_being_built_is_checked_later_without_a_log(self):
        self._lose_the_frame()
        self.stage.edit(PAGES[0])
        requests = self.stage.worker.requests
        with self.assertNoLogs(LOGGER, "WARNING"):
            self.stage.viewer._check_scene_frame()
        self.assertEqual(self.stage.worker.requests, requests)
        self.assertTrue(self.stage.viewer._scene_frame_timer.isActive())

    def test_a_good_frame_and_an_empty_scene_are_not_reported(self):
        with self.assertNoLogs(LOGGER, "WARNING"):
            self.stage.viewer._check_scene_frame()
            self.stage.select_pages([])
            self.stage.viewer._check_scene_frame()

    def test_a_camera_that_is_not_finite_is_placed_again(self):
        self.stage.renderer.view_projection[0] = float("nan")
        with self.assertLogs(LOGGER, "WARNING") as logs:
            self.stage.viewer._check_scene_frame()
        self.assertIn("camera_finite=False", logs.output[0])
        self.assertFalse(self.stage.viewer._camera_initialized_for_scene)
        self.assert_scene_shown()
        self.assertTrue(self.stage.viewer._camera_initialized_for_scene)


OPERATIONS = (
    "2d",
    "3d",
    "2d",
    "3d",
    "projects",
    "summary",
    "takeoff",
    "takeoff",
    "pages",
    "edit",
    "edit",
    "setting",
    "deliver",
    "fail",
    "bid",
    "resize",
    "hide",
    "minimize",
    "texture",
    "refreshing",
    "settle",
)


class SceneWalk:
    def __init__(self, seed):
        self.random = NonCryptographicRandom(seed)
        self.stage = SceneStage()
        self.steps = []

    def run(self, steps=STEPS):
        try:
            for _ in range(steps):
                operation = self.random.choice(OPERATIONS)
                self.steps.append(operation)
                self.apply(operation)
                if operation == "settle" and (problem := self.stage.problem()):
                    return problem
            self.stage.window.showNormal()
            self.stage.show_tab(TAB_INDEX_TAKEOFF)
            self.stage.show_2d()
            self.stage.show_3d()
            return self.stage.problem()
        finally:
            self.stage.close()

    def apply(self, operation):
        stage = self.stage
        page = self.random.choice(PAGES)
        if operation == "2d":
            stage.show_2d()
        elif operation == "3d":
            stage.show_3d()
        elif operation == "projects":
            stage.show_tab(PROJECTS)
        elif operation == "summary":
            stage.show_tab(SUMMARY)
        elif operation == "takeoff":
            stage.show_tab(TAB_INDEX_TAKEOFF)
        elif operation == "pages":
            stage.select_pages(
                [uid for uid in PAGES if self.random.choice((True, False))]
            )
        elif operation == "edit":
            stage.edit(page)
        elif operation == "setting":
            stage.request()
        elif operation in ("deliver", "fail"):
            stage.worker.deliver(failed=operation == "fail")
        elif operation == "bid":
            stage.open_bid(self.random.choice(("bid-1", "bid-2")))
        elif operation == "resize":
            stage.window.resize(
                self.random.randrange(200, 900), self.random.randrange(150, 700)
            )
        elif operation == "hide":
            stage.window.hide()
            stage.window.show()
        elif operation == "minimize":
            stage.window.showMinimized()
            stage.window.showNormal()
        elif operation == "texture":
            stage.viewer.update_plan_texture()
        elif operation == "refreshing":
            stage.coordinator._nav.is_refreshing = True
            stage.worker.deliver()
            stage.coordinator._nav.is_refreshing = False
            stage.coordinator._flush_dirty_mesh_refresh_if_needed()


def hunt(seeds):
    failures = []
    for seed in seeds:
        walk = SceneWalk(seed)
        problem = walk.run()
        if problem:
            failures.append((seed, problem, walk.steps))
    return failures


class SceneShowHuntTests(unittest.TestCase):
    def test_random_sequences_always_end_on_the_current_scene(self):
        self.assertEqual(hunt(range(SEEDS)), [])

    @skips.requires_slow_tests
    def test_thousands_of_random_sequences_end_on_the_current_scene(self):
        self.assertEqual(hunt(range(SLOW_SEEDS)), [])
