"""Pixels of the 3D view in the real main window: every time the view is shown
its frame has the models and the plan page."""

import ctypes
import os
import threading
import unittest
from collections import Counter
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore

import tests.integration.selection.real_window_support as real_window
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.presentation.components.mesh_view import OpenGLViewer
from ost_visualizer.presentation.config import (
    TAB_INDEX_PROJECTS,
    TAB_INDEX_SUMMARY,
    TAB_INDEX_TAKEOFF,
)
from ost_visualizer.presentation.utils.theme import apply_theme_choice
from tests.helpers import skips
from tests.integration.ai_takeoff.access_app_support import (
    in_native_access_child,
    seed_access_bid,
)
from tests.presentation.services.ai_takeoff_pdf_support import write_takeoff_pdf

GL_FRONT = 0x0404
GL_PACK_ALIGNMENT = 0x0D05
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
VIEW_3D = 0
VIEW_2D = 1
SAMPLE_STEP = 7
LEAST_PIXELS = 40
LEAST_TINT = 40
SETTLE_SECONDS = 1.0
LONGEST_SETTLE_SECONDS = 10.0
RETURNS = 3
ZOOM_STEPS = 10
ZOOM_DELTA = 150.0
SWITCHES = 25
WALK_SEEDS = 6
WALK_STEPS = 40
THEMES = (Config.THEME_DARK, Config.THEME_LIGHT)
QUALITIES = (
    Config.PLAN_TEXTURE_QUALITY_LOW,
    Config.PLAN_TEXTURE_QUALITY_HIGH,
    Config.PLAN_TEXTURE_QUALITY_BALANCED,
)
COORDINATOR_LOGGER = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
real_ensure_renderer = OpenGLViewer._ensure_renderer


def seed_bid_with_plan(path, pages):
    pdf = write_takeoff_pdf(
        path.parent / "plan.pdf",
        width=2592.0,
        height=1728.0,
        rectangles=((0.0, 0.8, 0.0, 1300, 100, 1200, 1500),),
    )
    return seed_access_bid(path, pages, image_path=str(pdf))


def frame_pixels(renderer, size):
    width, height = size
    renderer.render()
    gl = ctypes.WinDLL("opengl32")
    data = (ctypes.c_ubyte * (width * height * 4))()
    gl.glPixelStorei(GL_PACK_ALIGNMENT, 1)
    gl.glReadBuffer(GL_FRONT)
    gl.glReadPixels(0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE, data)
    raw = bytes(data)
    return [
        tuple(raw[index : index + 3]) for index in range(0, len(raw), 4 * SAMPLE_STEP)
    ]


class NativeScene:
    def __init__(self, testcase):
        self.testcase = testcase
        self.real = real_window.RealWindow(testcase)
        self.window = self.real.window
        self.viewer = self.real.viewer
        self.coordinator = self.window.handlers.ui_event
        self.service = self.coordinator.visualization_service
        self.stack = self.window.get_view_stack()
        self.tabs = self.window.tab_widget
        self.pages = self.real.seeded.pages
        self.settle()

    def settle(self):
        real_window.pump(SETTLE_SECONDS / 4)
        waited = 0.0
        while (
            self.service.get_pending_mesh_scene_identity() is not None
            or self.viewer._plan_tiles.has_pending_uploads()
            or not self.viewer._has_visible_plan_texture
        ) and waited < LONGEST_SETTLE_SECONDS:
            real_window.pump(0.1)
            waited += 0.1
        real_window.pump(SETTLE_SECONDS / 4)

    def switch(self, view):
        self.stack.setCurrentIndex(view)
        real_window.pump(0.15)

    def tab(self, index):
        self.tabs.setCurrentIndex(index)
        real_window.pump(0.15)

    def refresh(self):
        self.coordinator._request_or_defer_mesh_refresh(
            self.coordinator.project_data.get_selected_page_uids()
        )

    def select_pages(self, pages):
        self.coordinator.handle_page_selection(pages)
        self.coordinator.handle_active_page_changed(pages[0])

    def zoom_in(self):
        for _ in range(ZOOM_STEPS):
            self.viewer._renderer.camera.zoom(ZOOM_DELTA)
            self.viewer.update()
            real_window.pump(0.3)

    def dock_items(self):
        return [
            (host, item)
            for host in self.window.get_dock_hosts().values()
            for item in host.item_ids()
        ]

    def assert_shown(self, step):
        self.settle()
        viewer = self.viewer
        state = {
            "visible": viewer.isVisible(),
            "widget": (viewer.width(), viewer.height()),
            "surface": viewer._render_surface_size,
            "suspended": viewer._render_suspended,
            "scene": viewer._latest_scene_generation,
            "refresh pending": viewer._scene_refresh_pending,
            "dirty": self.coordinator._mesh_scene_dirty,
            "plan": viewer._renderer.plan_texture_state(),
        }
        pixels = frame_pixels(viewer._renderer, viewer._render_surface_size)
        background = Counter(pixels).most_common(1)[0][0]
        drawn = [pixel for pixel in pixels if pixel != background]
        plan = [
            pixel for pixel in drawn if pixel[1] > max(pixel[0], pixel[2]) + LEAST_TINT
        ]
        state |= {"drawn": len(drawn), "plan pixels": len(plan)}
        test = self.testcase
        test.assertTrue(viewer.isVisible(), (step, state))
        test.assertGreater(len(plan), LEAST_PIXELS, (step, state))
        test.assertGreater(len(drawn) - len(plan), LEAST_PIXELS, (step, state))
        test.assertGreater(viewer._renderer.scene.mesh_count(), 0, (step, state))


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
    "refresh",
    "resize",
    "minimize",
    "maximize",
    "theme",
    "quality",
    "float",
    "redock",
    "close",
    "reset",
    "wait",
)


def operate(scene, operation, random):
    window = scene.window
    host, item = random.choice(scene.dock_items())
    actions = {
        "2d": lambda: scene.switch(VIEW_2D),
        "3d": lambda: scene.switch(VIEW_3D),
        "projects": lambda: scene.tab(TAB_INDEX_PROJECTS),
        "summary": lambda: scene.tab(TAB_INDEX_SUMMARY),
        "takeoff": lambda: scene.tab(TAB_INDEX_TAKEOFF),
        "pages": lambda: scene.select_pages(
            random.choice(([scene.pages[0]], [scene.pages[1]], list(scene.pages)))
        ),
        "refresh": scene.refresh,
        "resize": lambda: window.resize(
            random.randrange(1100, 1500), random.randrange(700, 950)
        ),
        "minimize": lambda: (
            window.showMinimized(),
            real_window.pump(0.2),
            window.showNormal(),
        ),
        "maximize": lambda: (
            window.showMaximized(),
            real_window.pump(0.2),
            window.showNormal(),
        ),
        "theme": lambda: apply_theme_choice(random.choice(THEMES)),
        "quality": lambda: scene.viewer.set_plan_texture_quality(
            random.choice(QUALITIES)
        ),
        "float": lambda: host.float_items([item], QtCore.QRect(200, 200, 260, 320)),
        "redock": lambda: host.redock_items([item]),
        "close": lambda: host.set_item_visible(item, False),
        "reset": window.reset_dock_layout,
        "wait": lambda: real_window.pump(0.3),
    }
    actions[operation]()


@skips.requires_native_windows_qt
@skips.requires_access
class NativeSceneShowTests(unittest.TestCase):
    def _scene(self):
        for target, name, value in (
            (real_window, "_native_renderer_off", real_ensure_renderer),
            (real_window, "seed_access_bid", seed_bid_with_plan),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return NativeScene(self)

    def _assert_after(self, scene, step, change):
        with self.subTest(step=step):
            scene.switch(VIEW_2D)
            change()
            real_window.pump(0.2)
            scene.switch(VIEW_3D)
            scene.assert_shown(step)

    @in_native_access_child
    def test_the_scene_is_painted_after_every_way_back_to_the_3d_view(self):
        scene = self._scene()
        window = scene.window
        with self.assertNoLogs(COORDINATOR_LOGGER, "WARNING"):
            scene.assert_shown("bid loaded")
            for turn in range(RETURNS):
                self._assert_after(scene, f"return {turn}", lambda: None)
            for tab in (TAB_INDEX_PROJECTS, TAB_INDEX_SUMMARY):
                with self.subTest(tab=tab):
                    scene.tab(tab)
                    scene.refresh()
                    scene.tab(TAB_INDEX_TAKEOFF)
                    scene.assert_shown(f"tab {tab}")
            self._assert_after(
                scene, "one page", lambda: scene.select_pages([scene.pages[0]])
            )
            self._assert_after(
                scene, "both pages", lambda: scene.select_pages(list(scene.pages))
            )
            self._assert_after(
                scene,
                "area change",
                lambda: scene.coordinator._project_page_area_if_current(
                    scene.coordinator.ui_state_manager.get_selected_bid_ref(),
                    scene.pages[0],
                    "",
                ),
            )
            self._assert_after(scene, "resize", lambda: window.resize(1200, 760))
            for name, show in (
                ("maximize", window.showMaximized),
                ("restore", window.showNormal),
                (
                    "minimize",
                    lambda: (
                        window.showMinimized(),
                        real_window.pump(0.3),
                        window.showNormal(),
                    ),
                ),
            ):
                self._assert_after(scene, name, show)
            for theme in THEMES:
                self._assert_after(
                    scene, theme, lambda theme=theme: apply_theme_choice(theme)
                )
            for quality in QUALITIES:
                self._assert_after(
                    scene,
                    quality,
                    lambda quality=quality: scene.viewer.set_plan_texture_quality(
                        quality
                    ),
                )
            items = scene.dock_items()
            self._assert_after(
                scene,
                "float",
                lambda: [
                    host.float_items([item], QtCore.QRect(200, 200, 260, 320))
                    for host, item in items
                ],
            )
            self._assert_after(
                scene,
                "close",
                lambda: [host.set_item_visible(item, False) for host, item in items],
            )
            self._assert_after(scene, "reset", window.reset_dock_layout)

    @in_native_access_child
    def test_a_page_change_while_the_scene_is_built_is_painted(self):
        scene = self._scene()
        generator = scene.service._mesh_generator
        generate = generator.generate_meshes
        hold = threading.Event()

        def slow(*args, **kwargs):
            hold.wait(LONGEST_SETTLE_SECONDS)
            return generate(*args, **kwargs)

        scene.switch(VIEW_2D)
        scene.refresh()
        with patch.object(generator, "generate_meshes", slow):
            scene.switch(VIEW_3D)
            scene.switch(VIEW_2D)
            scene.select_pages([scene.pages[0]])
            hold.set()
            real_window.pump(SETTLE_SECONDS)
        scene.switch(VIEW_3D)
        scene.assert_shown("page change during a build")

    @in_native_access_child
    def test_many_switches_rebuild_nothing_and_keep_no_textures(self):
        scene = self._scene()
        scene.viewer.set_plan_texture_quality(Config.PLAN_TEXTURE_QUALITY_LOW)
        real_window.pump(SETTLE_SECONDS)
        scene.zoom_in()
        scene.assert_shown("start")

        def resources():
            state = scene.viewer._renderer.plan_texture_state()
            return (
                scene.viewer._latest_scene_generation,
                state["tile_count"],
                state["tile_bytes"],
                scene.viewer._renderer.scene.mesh_count(),
            )

        before = resources()
        self.assertGreater(before[1], 0)
        for _ in range(SWITCHES):
            scene.switch(VIEW_2D)
            scene.switch(VIEW_3D)
        scene.assert_shown("many switches")
        self.assertEqual(resources(), before)

    @skips.requires_slow_tests
    @in_native_access_child
    def test_random_sequences_in_the_real_window_end_with_a_painted_scene(self):
        scene = self._scene()
        for seed in range(WALK_SEEDS):
            random = NonCryptographicRandom(seed)
            steps = []
            for _ in range(WALK_STEPS):
                steps.append(random.choice(OPERATIONS))
                operate(scene, steps[-1], random)
                if steps[-1] == "3d" and scene.tabs.currentIndex() == TAB_INDEX_TAKEOFF:
                    scene.assert_shown((seed, steps))
            scene.tab(TAB_INDEX_TAKEOFF)
            scene.switch(VIEW_3D)
            scene.assert_shown((seed, steps))
