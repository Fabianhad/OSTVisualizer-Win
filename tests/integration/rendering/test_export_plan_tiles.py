"""The 3D export's plan tiles, run under Node: the viewer script's tile math gives
exactly the Python reference's selection and geometry on the same inputs, and its
loader keeps renders small, capped, idle-scheduled and cancellable, stays within
its memory budget, never leaves holes and falls back to the base plan after one
warning. The export embeds the PDF once and carries no baked tiles."""

import json
import math
import re
import unittest

from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.services.plan_tile_pyramid import (
    PlanPlane,
    PlanTileGrid,
    perspective_tile_view,
    select_plan_tiles,
)
from ost_visualizer.presentation.visualization.renderers.threejs.threejs_renderer import (
    _generate_html,
)
from tests.helpers import skips
from tests.presentation.visualization.renderers.threejs.test_threejs_renderer import (
    _MINIMAL_SCENE,
    _extract_js_function,
    _run_node,
)

CASES = 300
SEED = 20261217
PAGES = (
    (3024.0, 2160.0),
    (612.0, 792.0),
    (2160.0, 3024.0),
    (500.0, 500.0),
    (100.0, 4000.0),
)
MAX_SCALES = (4.0, 8.0, 16.0)
BIASES = (-1.0, 0.0, 0.5, 1.0)
MAX_TILES = (1, 8, 47, 160)
VIEWPORTS = ((1600, 900), (800, 800), (640, 1080))
FOVS = (30.0, 45.0, 70.0)
LOADER_FUNCTIONS = ("createPlanTileMath", "createPlanTileCache", "createPlanTileLoader")
SHEET_PTS = (3024.0, 2160.0)
SHEET_PLANE = (8064.0, 5760.0)
TILE_BYTES = 1000
BUDGET_TILES = 12
MAX_CONCURRENT = 2
MAX_QUEUED = 24
WARNING = "Plan tiles are unavailable"
MIN_REFERENCE_TILES = 200
REAL_SHEET_CANVAS = (9072, 6480)
BASE_DPI_SCALE = 2.0 / 3.0
GPU_TEXTURE_LIMIT = 16384
SMALL_TEXTURE_LIMIT = 4096
HUGE_CANVAS = (40000, 30000)
BUDGET_PIXELS = 32_000_000
HUNT_STEPS = 120
TEMPLATE_BYTES_BUDGET = 175_200
HALF = 0.5
BELOW_PLANE_SHARE = 0.1
BASE_SCALE = 2.0
RETRIED_RENDERS = 2


def _plane(rng, page):
    scale = rng.uniform(0.5, 3.0)
    width, height = page[0] * scale, page[1] * scale
    return PlanPlane(
        -width / 2.0,
        -height / 2.0,
        width,
        height,
        0.0,
        rng.random() < HALF,
        rng.random() < HALF,
    )


def _view(rng, plane):
    target = (
        rng.uniform(plane.min_x, plane.min_x + plane.width),
        rng.uniform(plane.min_y, plane.min_y + plane.height),
        0.0,
    )
    distance = rng.choice((50.0, 300.0, 1500.0, 6000.0, 20000.0))
    tilt = rng.uniform(0.0, 1.4)
    turn = rng.uniform(0.0, 6.283)
    below = -1.0 if rng.random() < BELOW_PLANE_SHARE else 1.0
    eye = (
        target[0] + distance * rng.uniform(0.0, 1.0) * tilt * math.cos(turn),
        target[1] + distance * rng.uniform(0.0, 1.0) * tilt * math.sin(turn),
        below * distance,
    )
    width, height = rng.choice(VIEWPORTS)
    return perspective_tile_view(
        eye,
        target,
        rng.choice(FOVS),
        width,
        height,
        bias=rng.choice(BIASES),
        max_tiles=rng.choice(MAX_TILES),
    )


def _js_plane(plane):
    return {
        "minX": plane.min_x,
        "minY": plane.min_y,
        "width": plane.width,
        "height": plane.height,
        "z": plane.z,
        "flipU": plane.flip_u,
        "flipV": plane.flip_v,
    }


def _js_view(view):
    return {
        "viewProjection": list(view.view_projection),
        "eye": list(view.eye),
        "focalPx": view.focal_px,
        "bias": view.bias,
        "maxTiles": view.max_tiles,
    }


def _reference_cases():
    rng = NonCryptographicRandom(SEED)
    cases, expected = [], []
    for _ in range(CASES):
        page = rng.choice(PAGES)
        plane = _plane(rng, page)
        max_scale = rng.choice(MAX_SCALES)
        view = _view(rng, plane)
        grid = PlanTileGrid(page[0], page[1], plane, max_scale)
        cases.append(
            {
                "page": list(page),
                "plane": _js_plane(plane),
                "maxScale": max_scale,
                "view": _js_view(view),
            }
        )
        expected.append(
            [
                {
                    "key": list(key),
                    "corners": [
                        list(corner) for corner in grid.tile_world_corners(key)
                    ],
                    "texture": list(grid.tile_texture_rect(key)),
                    "frame": [
                        frame.scale,
                        frame.x_px,
                        frame.y_px,
                        frame.size_px,
                    ],
                }
                for key in select_plan_tiles(grid, view)
                for frame in (grid.tile_render_frame(key),)
            ]
        )
    return cases, expected


_REFERENCE_JS = """
const math = createPlanTileMath();
const out = CASES.map((c) => {
  const grid = math.createGrid(c.page[0], c.page[1], c.plane, c.maxScale);
  return math.selectTiles(grid, c.view).map((key) => {
    const frame = math.tileRenderFrame(grid, key);
    return {
      key: [key.level, key.col, key.row],
      corners: math.tileWorldCorners(grid, key),
      texture: math.tileTextureRect(grid, key),
      frame: [frame.scale, frame.xPx, frame.yPx, frame.sizePx],
    };
  });
});
console.log(JSON.stringify(out));
"""


_LOADER_HARNESS = """
const math = createPlanTileMath();
const grid = math.createGrid(SHEET[0], SHEET[1], PLANE, 8.0);
const jobs = [];
const idle = [];
const warnings = [];
const created = [];
const disposed = [];
let lateCancel = false;
function renderTile(key, frame) {
  let resolve;
  let reject;
  const promise = new Promise((ok, fail) => {
    resolve = ok;
    reject = fail;
  });
  const job = { id: math.keyId(key), key, frame, resolve, reject, cancelled: false,
    settled: false };
  jobs.push(job);
  return {
    promise,
    cancel() {
      job.cancelled = true;
      if (lateCancel) return;
      const error = new Error("Rendering cancelled");
      error.name = "RenderingCancelledException";
      reject(error);
    },
  };
}
function makeLoader(extra = {}) {
  return createPlanTileLoader(Object.assign({
    math,
    grid,
    baseScale: 2.0,
    renderTile,
    createTile: (key, canvas) => {
      const tile = { id: math.keyId(key), canvas };
      created.push(tile.id);
      return tile;
    },
    disposeTile: (tile) => disposed.push(tile.id),
    scheduleIdle: (callback) => idle.push(callback),
    warn: (...args) => warnings.push(args.map(String).join(" ")),
    budgetBytes: BUDGET_TILES * TILE_BYTES,
    tileBytes: TILE_BYTES,
    maxConcurrent: MAX_CONCURRENT,
    maxQueued: MAX_QUEUED,
    warningText: WARNING,
  }, extra));
}
function runIdle() {
  while (idle.length) idle.shift()();
}
const flush = () => new Promise((done) => setTimeout(done, 0));
function running() {
  return jobs.filter((job) => !job.cancelled && !job.settled);
}
async function finishRunning(fail = false) {
  for (const job of running()) {
    job.settled = true;
    if (fail) job.reject(new Error("broken page"));
    else job.resolve({ tile: job.id });
  }
  await flush();
}
async function settle(loader, view, rounds = 40) {
  for (let round = 0; round < rounds; round += 1) {
    loader.update(view);
    runIdle();
    if (!running().length) break;
    await finishRunning();
  }
  return loader.update(view);
}
function ids(keys) {
  return keys.map((key) => math.keyId(key));
}
"""


@skips.requires_node
class PlanTileMathReferenceTests(unittest.TestCase):
    def test_the_viewer_selection_and_geometry_match_the_python_reference(self):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        cases, expected = _reference_cases()
        script = (
            _extract_js_function(html, "createPlanTileMath")
            + f"\nconst CASES = {json.dumps(cases)};\n"
            + _REFERENCE_JS
        )
        actual = json.loads(_run_node(script))
        self.assertEqual(len(actual), CASES)
        self.assertGreater(sum(map(len, expected)), MIN_REFERENCE_TILES)
        for index, (got, want) in enumerate(zip(actual, expected, strict=True)):
            self.assertEqual(got, want, f"case {index}")


def _sheet_plane():
    width, height = SHEET_PLANE
    return PlanPlane(-width / 2.0, -height / 2.0, width, height, 0.0, False, True)


def _close_view(x=0.0, y=0.0, height=400.0, max_tiles=40):
    return perspective_tile_view(
        (x, y - height * 0.3, height), (x, y, 0.0), 45.0, 1600, 900, max_tiles=max_tiles
    )


@skips.requires_node
class PlanTileLoaderScriptTests(unittest.TestCase):
    def _node(self, body, views=(), **extra):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        functions = "\n".join(
            _extract_js_function(html, name) for name in LOADER_FUNCTIONS
        )
        constants = {
            "SHEET": list(SHEET_PTS),
            "PLANE": _js_plane(_sheet_plane()),
            "TILE_BYTES": TILE_BYTES,
            "BUDGET_TILES": BUDGET_TILES,
            "MAX_CONCURRENT": MAX_CONCURRENT,
            "MAX_QUEUED": MAX_QUEUED,
            "WARNING": WARNING,
            "VIEWS": [_js_view(view) for view in views],
            **extra,
        }
        declarations = "".join(
            f"const {name} = {json.dumps(value)};\n"
            for name, value in constants.items()
        )
        script = (
            functions
            + "\n"
            + declarations
            + _LOADER_HARNESS
            + "\n(async () => {\n"
            + body
            + "\n})().catch((error) => { console.error(error); process.exit(1); });"
        )
        return json.loads(_run_node(script))

    def test_renders_start_only_when_idle_and_stay_capped(self):
        out = self._node(
            """
            const loader = makeLoader();
            const first = loader.update(VIEWS[0]);
            const before = jobs.length;
            runIdle();
            const started = running().length;
            const sizes = jobs.map((job) => job.frame.sizePx);
            const levels = jobs.map((job) => job.key.level);
            console.log(JSON.stringify({ first: first.length, before, started,
              sizes, levels }));
            """,
            [_close_view()],
        )
        self.assertEqual(out["first"], 0)
        self.assertEqual(out["before"], 0)
        self.assertEqual(out["started"], MAX_CONCURRENT)
        self.assertEqual(set(out["sizes"]), {516})
        grid = PlanTileGrid(*SHEET_PTS, _sheet_plane(), 8.0)
        self.assertTrue(
            all(grid.level_scale(level) > BASE_SCALE for level in out["levels"])
        )

    def test_ready_tiles_are_drawn_coarse_to_fine_and_match_the_selection(self):
        view = _close_view()
        out = self._node(
            """
            const loader = makeLoader();
            const drawn = await settle(loader, VIEWS[0]);
            console.log(JSON.stringify({ drawn: drawn.map((key) =>
              [key.level, key.col, key.row]) }));
            """,
            [view],
        )
        grid = PlanTileGrid(*SHEET_PTS, _sheet_plane(), 8.0)
        wanted = [
            list(key)
            for key in select_plan_tiles(grid, view)
            if grid.level_scale(key.level) > BASE_SCALE
        ]
        self.assertTrue(wanted)
        self.assertEqual(out["drawn"], sorted(wanted))

    def test_moving_on_cancels_stale_renders_and_their_results_are_never_drawn(self):
        out = self._node(
            """
            const loader = makeLoader();
            loader.update(VIEWS[0]);
            runIdle();
            const stale = running().map((job) => job.id);
            loader.update(VIEWS[1]);
            const cancelled = jobs.filter((job) => job.cancelled).map((job) => job.id);
            for (const job of jobs) if (stale.includes(job.id)) job.resolve({});
            await flush();
            const drawn = ids(loader.update(VIEWS[1]));
            console.log(JSON.stringify({ stale, cancelled, drawn,
              created }));
            """,
            [_close_view(), _close_view(x=3800.0, y=2700.0)],
        )
        self.assertTrue(out["stale"])
        self.assertEqual(sorted(out["cancelled"]), sorted(out["stale"]))
        self.assertFalse(set(out["stale"]) & set(out["created"]))
        self.assertFalse(set(out["stale"]) & set(out["drawn"]))

    def test_a_missing_tile_draws_its_nearest_loaded_ancestor(self):
        out = self._node(
            """
            const loader = makeLoader();
            await settle(loader, VIEWS[0]);
            const coarse = ids(loader.update(VIEWS[0]));
            loader.update(VIEWS[1]);
            runIdle();
            const drawn = loader.update(VIEWS[1]);
            const resident = new Set(loader.residentIds());
            const missing = math.selectTiles(grid, VIEWS[1])
              .filter((key) => !resident.has(math.keyId(key)))
              .filter((key) => math.levelScale(grid, key.level) > 2.0);
            const holes = missing.filter((key) => {
              let parent = math.parent(key);
              while (parent && math.levelScale(grid, parent.level) > 2.0) {
                if (resident.has(math.keyId(parent))) {
                  return !ids(drawn).includes(math.keyId(parent));
                }
                parent = math.parent(parent);
              }
              return false;
            });
            console.log(JSON.stringify({ coarse, missing: missing.length,
              holes: holes.length, drawn: ids(drawn) }));
            """,
            [_close_view(height=900.0), _close_view(height=150.0)],
        )
        self.assertTrue(out["coarse"])
        self.assertGreater(out["missing"], 0)
        self.assertEqual(out["holes"], 0)
        self.assertTrue(set(out["coarse"]) & set(out["drawn"]))

    def test_the_memory_budget_holds_on_a_random_camera_path(self):
        rng = NonCryptographicRandom(SEED)
        views = [
            _close_view(
                x=rng.uniform(-4000.0, 4000.0),
                y=rng.uniform(-2800.0, 2800.0),
                height=rng.choice((120.0, 400.0, 1500.0, 5000.0)),
                max_tiles=BUDGET_TILES // 2,
            )
            for _ in range(HUNT_STEPS)
        ]
        out = self._node(
            """
            const loader = makeLoader();
            let peak = 0;
            let notResident = 0;
            let order = 0;
            for (const view of VIEWS) {
              const drawn = loader.update(view);
              runIdle();
              await finishRunning();
              const after = loader.update(view);
              const resident = new Set(loader.residentIds());
              for (const keys of [drawn, after]) {
                notResident += keys.filter((key) =>
                  !resident.has(math.keyId(key))).length;
                const levels = keys.map((key) => key.level);
                if (levels.some((level, i) => i && level < levels[i - 1])) order += 1;
              }
              peak = Math.max(peak, loader.residentBytes());
            }
            const leaked = created.length - disposed.length - loader.residentIds().length;
            loader.dispose();
            console.log(JSON.stringify({ peak, notResident, order, leaked,
              left: created.length - disposed.length, running: running().length }));
            """,
            views,
        )
        self.assertGreater(out["peak"], 0)
        self.assertLessEqual(out["peak"], BUDGET_TILES * TILE_BYTES)
        self.assertEqual(out["notResident"], 0)
        self.assertEqual(out["order"], 0)
        self.assertEqual(out["leaked"], 0)
        self.assertEqual(out["left"], 0)
        self.assertEqual(out["running"], 0)

    def test_a_pdfjs_failure_warns_once_then_draws_only_the_base(self):
        out = self._node(
            """
            const loader = makeLoader();
            await settle(loader, VIEWS[0]);
            const before = created.length;
            loader.update(VIEWS[1]);
            runIdle();
            await finishRunning(true);
            await finishRunning(true);
            const drawn = loader.update(VIEWS[1]);
            runIdle();
            const requested = running().length;
            loader.update(VIEWS[0]);
            runIdle();
            console.log(JSON.stringify({ before, warnings, drawn: drawn.length,
              requested, disabled: loader.disabled,
              left: created.length - disposed.length,
              cancelled: jobs.filter((job) => job.cancelled).length }));
            """,
            [_close_view(height=900.0), _close_view(x=3000.0, height=150.0)],
        )
        self.assertGreater(out["before"], 0)
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn(WARNING, out["warnings"][0])
        self.assertEqual(out["drawn"], 0)
        self.assertEqual(out["requested"], 0)
        self.assertTrue(out["disabled"])
        self.assertEqual(out["left"], 0)

    def test_a_render_that_completes_after_the_camera_moved_on_is_dropped(self):
        out = self._node(
            """
            const loader = makeLoader();
            loader.update(VIEWS[0]);
            runIdle();
            const stale = running().map((job) => job.id);
            lateCancel = true;
            loader.update(VIEWS[1]);
            for (const job of jobs) if (stale.includes(job.id)) job.resolve({});
            await flush();
            console.log(JSON.stringify({ stale, created }));
            """,
            [_close_view(), _close_view(x=3800.0, y=2700.0)],
        )
        self.assertTrue(out["stale"])
        self.assertFalse(set(out["stale"]) & set(out["created"]))

    def test_a_cancellation_raised_by_pdfjs_is_retried_not_reported(self):
        out = self._node(
            """
            const loader = makeLoader();
            loader.update(VIEWS[0]);
            runIdle();
            const job = running()[0];
            job.settled = true;
            const error = new Error("Rendering cancelled");
            error.name = "RenderingCancelledException";
            job.reject(error);
            await flush();
            loader.update(VIEWS[0]);
            runIdle();
            const again = jobs.filter((other) => other.id === job.id).length;
            console.log(JSON.stringify({ warnings, disabled: loader.disabled, again }));
            """,
            [_close_view()],
        )
        self.assertEqual(out["warnings"], [])
        self.assertFalse(out["disabled"])
        self.assertEqual(out["again"], RETRIED_RENDERS)

    def test_a_full_budget_never_evicts_a_tile_being_drawn(self):
        view = _close_view()
        grid = PlanTileGrid(*SHEET_PTS, _sheet_plane(), 8.0)
        needed = [
            key
            for key in select_plan_tiles(grid, view)
            if grid.level_scale(key.level) > BASE_SCALE
        ]
        self.assertGreater(len(needed), MAX_CONCURRENT)
        out = self._node(
            """
            const loader = makeLoader({ budgetBytes: (NEEDED - 1) * TILE_BYTES });
            let evicted = 0;
            for (let round = 0; round < 30; round += 1) {
              const drawn = ids(loader.update(VIEWS[0]));
              runIdle();
              await finishRunning();
              const resident = new Set(loader.residentIds());
              evicted += drawn.filter((id) => !resident.has(id)).length;
            }
            console.log(JSON.stringify({ evicted,
              resident: loader.residentIds().length }));
            """,
            [view],
            NEEDED=len(needed),
        )
        self.assertEqual(out["evicted"], 0)
        self.assertEqual(out["resident"], len(needed) - 1)

    def test_tiles_the_base_already_covers_are_never_requested_or_drawn(self):
        view = perspective_tile_view(
            (0.0, -3200.0, 260.0), (0.0, 0.0, 0.0), 45.0, 1600, 900, max_tiles=40
        )
        grid = PlanTileGrid(*SHEET_PTS, _sheet_plane(), 8.0)
        coarse = {
            level
            for level in range(grid.max_level + 1)
            if grid.level_scale(level) <= BASE_SCALE
        }
        selected = {key.level for key in select_plan_tiles(grid, view)}
        self.assertTrue(selected & coarse)
        out = self._node(
            """
            const loader = makeLoader();
            const drawn = await settle(loader, VIEWS[0]);
            console.log(JSON.stringify({
              requested: jobs.map((job) => job.key.level),
              drawn: drawn.map((key) => key.level) }));
            """,
            [view],
        )
        self.assertTrue(out["requested"])
        self.assertFalse(set(out["requested"]) & coarse)
        self.assertFalse(set(out["drawn"]) & coarse)

    def test_a_cancelled_render_is_not_a_failure(self):
        out = self._node(
            """
            const loader = makeLoader();
            loader.update(VIEWS[0]);
            runIdle();
            loader.update(VIEWS[1]);
            await flush();
            runIdle();
            console.log(JSON.stringify({ warnings, disabled: loader.disabled,
              cancelled: jobs.filter((job) => job.cancelled).length }));
            """,
            [_close_view(), _close_view(x=3800.0, y=2700.0)],
        )
        self.assertGreater(out["cancelled"], 0)
        self.assertEqual(out["warnings"], [])
        self.assertFalse(out["disabled"])

    def test_dispose_cancels_running_renders_and_releases_every_tile(self):
        out = self._node(
            """
            const loader = makeLoader();
            await settle(loader, VIEWS[0]);
            loader.update(VIEWS[1]);
            runIdle();
            const busy = running().length;
            loader.dispose();
            await finishRunning();
            runIdle();
            console.log(JSON.stringify({ busy, running: running().length,
              left: created.length - disposed.length,
              drawn: loader.update(VIEWS[0]).length }));
            """,
            [_close_view(height=900.0), _close_view(x=3000.0, height=150.0)],
        )
        self.assertGreater(out["busy"], 0)
        self.assertEqual(out["running"], 0)
        self.assertEqual(out["left"], 0)
        self.assertEqual(out["drawn"], 0)


@skips.requires_node
class PlanBaseTextureScriptTests(unittest.TestCase):
    def test_the_3d_base_is_about_144_dpi_within_the_gpu_and_pixel_limits(self):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        script = (
            _extract_js_function(html, "planBaseCanvasScale")
            + f"""
            console.log(JSON.stringify([
              planBaseCanvasScale({REAL_SHEET_CANVAS[0]}, {REAL_SHEET_CANVAS[1]},
                {GPU_TEXTURE_LIMIT}),
              planBaseCanvasScale({REAL_SHEET_CANVAS[0]}, {REAL_SHEET_CANVAS[1]},
                {SMALL_TEXTURE_LIMIT}),
              planBaseCanvasScale({HUGE_CANVAS[0]}, {HUGE_CANVAS[1]},
                {GPU_TEXTURE_LIMIT}),
              planBaseCanvasScale(0, 10, {GPU_TEXTURE_LIMIT}),
            ]));
            """
        )
        sheet, small, huge, empty = json.loads(_run_node(script))
        self.assertAlmostEqual(sheet, BASE_DPI_SCALE)
        self.assertAlmostEqual(small, SMALL_TEXTURE_LIMIT / REAL_SHEET_CANVAS[0])
        self.assertLessEqual(max(HUGE_CANVAS) * huge, GPU_TEXTURE_LIMIT)
        self.assertLessEqual(
            HUGE_CANVAS[0] * HUGE_CANVAS[1] * huge * huge, BUDGET_PIXELS * 1.0001
        )
        self.assertEqual(empty, 0)

    def test_the_3d_plan_textures_use_mipmaps_and_the_maximum_anisotropy(self):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        body = _extract_js_function(html, "createPlanTexture")
        self.assertIn("generateMipmaps = true", body)
        self.assertIn("THREE.LinearMipmapLinearFilter", body)
        self.assertIn("renderer.capabilities.getMaxAnisotropy()", body)
        plane = _extract_js_function(html, "updatePdfPlaneForActivePage")
        self.assertIn("createPlanTexture(", plane)
        self.assertNotIn("THREE.LinearFilter;", plane)


class PlanTileExportSizeTests(unittest.TestCase):
    def test_the_export_embeds_the_pdf_once_and_bakes_no_tiles(self):
        pdf_base64 = "JVBERi0xLjQK" + "QUJD" * 2000
        scene = dict(
            _MINIMAL_SCENE,
            pdf_documents=[{"uid": "doc-1", "data_base64": pdf_base64}],
        )
        html = _generate_html(scene, "Viewer")
        scene_json = json.dumps(scene, separators=(",", ":")).replace("<", "\\u003c")
        self.assertEqual(html.count(pdf_base64), 1)
        self.assertEqual(html.count(scene_json), 1)
        self.assertEqual(re.findall(r"data:image/[a-z]+;base64", html), [])
        template_bytes = len(html.encode("utf-8")) - len(scene_json.encode("utf-8"))
        self.assertLessEqual(template_bytes, TEMPLATE_BYTES_BUDGET)


if __name__ == "__main__":
    unittest.main()
