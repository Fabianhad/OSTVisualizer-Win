import copy
import json
import math
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.elevation_callout import ElevationCalloutSettings
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.page_image_plane_transform import (
    PAGE_PLANE_FLOOR_OFFSET,
)
from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData
from ost_visualizer.presentation.visualization.renderers.threejs.adapters.threejs_mesh_adapter import (
    ThreejsMeshAdapter,
)
from ost_visualizer.presentation.visualization.renderers.threejs.threejs_renderer import (
    ThreejsSceneOptions,
    _generate_html,
    visualize_with_threejs,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT
from tests.presentation.visualization.exporters.boolean_rule_support import (
    POSITIVE_SPAN,
    SAME_TYPE_CUT_SPAN,
    SURVIVOR_SPAN,
    consumed_positive_takeoffs,
    export_html,
    html_x_spans,
    negative_only_takeoffs,
    other_type_negative_takeoffs,
    same_type_negative_takeoffs,
)
from tests.presentation.visualization.renderers.threejs.export_support import (
    _build_pages_without_takeoffs,
    _page_template,
    _takeoff_2d_entry as _export_support__takeoff_2d_entry,
    _TakeoffService as _export_support__TakeoffService,
    _write_minimal_pdf,
)


def _unterminated_function(name) -> AssertionError:
    return AssertionError(f"unterminated function {name}")


def _embedded_scene(rendered_html):
    encoded_scene = (
        rendered_html.split('<script type="application/json" id="scene-data">', 1)[1]
        .split("</script>", 1)[0]
        .strip()
    )
    return json.loads(encoded_scene)


_NATIVE_RENDERER_SOURCE = (
    REPO_ROOT / "cpp_extensions" / "src" / "renderer" / "renderer.cpp"
)


def _edge_depth_pull_glsl(viewer_html):
    return viewer_html.split("const EDGE_DEPTH_PULL_GLSL = `", 1)[1].split("`;", 1)[0]


def _glsl_lines(text):
    return [line.strip() for line in text.strip().splitlines() if line.strip()]


def _compact_code(text: str) -> str:
    """Drops whitespace and trailing commas so code checks survive reformatting."""
    return re.sub(r",(?=[\]\)}])", "", re.sub(r"\s+", "", text))


class ThreejsHtmlViewerTests(unittest.TestCase):
    def assertCodeIn(self, needle, html):
        self.assertIn(_compact_code(needle).rstrip(","), _compact_code(html))

    def assertCodeNotIn(self, needle, html):
        self.assertNotIn(_compact_code(needle).rstrip(","), _compact_code(html))

    def test_viewer_offers_section_cut_sliders_next_to_edges(self):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        for cut in ("cut-north-south", "cut-east-west"):
            self.assertCodeIn(
                f'<input id="{cut}" type="range" min="0" max="1000" step="1" value="1000" />',
                html,
            )
            self.assertCodeIn(
                f'<output id="{cut}-value" for="{cut}">off</output>', html
            )
        self.assertIn("Cut north-south", html)
        self.assertIn("Cut east-west", html)
        self.assertCodeIn("grid-template-columns: auto minmax(0, 1fr) 4.2em;", html)
        self.assertCodeIn("renderer.localClippingEnabled = true;", html)
        # One shared uniform drives every native material; each pass discards.
        self.assertCodeIn("uSectionCut: sectionCutUniform,", html)
        self.assertEqual(
            _compact_code(html).count("if(sectionCutRemoved())discard;"), 3
        )
        self.assertCodeIn(
            "return (uSectionCut.x > 0.5 && vWorldPosition.z < uSectionCut.y)"
            " || (uSectionCut.z > 0.5 && vWorldPosition.x > uSectionCut.w);",
            html,
        )
        # Native y > cut is z < -cut here; x > cut is the same in both viewers.
        self.assertCodeIn("northSouth === null ? 0 : -northSouth,", html)
        self.assertCodeIn("eastWest === null ? 0 : eastWest,", html)
        self.assertCodeIn(
            "new THREE.Plane(new THREE.Vector3(0, 0, 1), SECTION_PLANE_OFF),", html
        )
        self.assertCodeIn(
            "new THREE.Plane(new THREE.Vector3(-1, 0, 0), SECTION_PLANE_OFF),", html
        )
        # Takeoff edges, cap outlines, depth pre-pass, tower crane edges and the
        # outline of the selected element.
        self.assertEqual(_compact_code(html).count("clippingPlanes:sectionPlanes"), 5)
        self.assertCodeIn("const SECTION_CAP_SHADE = 0.86;", html)
        self.assertCodeIn("const MODEL_UNITS_PER_FOOT = 12.0;", html)
        self.assertCodeIn("plane: -northSouth + SECTION_CAP_INSET,", html)
        self.assertCodeIn("plane: eastWest - SECTION_CAP_INSET,", html)
        self.assertCodeIn("THREE.ShapeUtils.triangulateShape(outer, holes)", html)
        self.assertCodeIn("if (sectionCapsDirty) {", html)

    def test_html_generation_escapes_title_and_script_terminators(self):
        injected_text = "</script><script>window.injected=true</script>"
        scene_data = {
            "title": injected_text,
            "geometries": [],
            "camera": {"position": [0.0, 0.0, 1.0], "target": [0.0, 0.0, 0.0]},
            "bounds": {
                "min": [0.0, 0.0, 0.0],
                "max": [1.0, 1.0, 1.0],
            },
        }
        rendered_html = _generate_html(scene_data, f"Bid & {injected_text}")
        self.assertIn(
            "<title>Bid &amp; &lt;/script&gt;&lt;script&gt;"
            "window.injected=true&lt;/script&gt;</title>",
            rendered_html,
        )
        self.assertNotIn(injected_text, rendered_html)
        encoded_scene = (
            rendered_html.split('<script type="application/json" id="scene-data">', 1)[
                1
            ]
            .split("</script>", 1)[0]
            .strip()
        )
        self.assertEqual(json.loads(encoded_scene), scene_data)

    def test_html_generation_does_not_expand_template_placeholders_in_user_text(self):
        placeholder_title = "Bid {{SCENE_DATA}} {{TITLE}}"
        scene_data = {
            "title": "Scene {{TITLE}} {{SCENE_DATA}}",
            "geometries": [],
            "camera": {"position": [0.0, 0.0, 1.0], "target": [0.0, 0.0, 0.0]},
            "bounds": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
        }
        rendered_html = _generate_html(scene_data, placeholder_title)
        self.assertIn(f"<title>{placeholder_title}</title>", rendered_html)
        encoded_scene = (
            rendered_html.split('<script type="application/json" id="scene-data">', 1)[
                1
            ]
            .split("</script>", 1)[0]
            .strip()
        )
        self.assertEqual(json.loads(encoded_scene), scene_data)
        # The scene appears once, in its data block, and nowhere in the title.
        self.assertEqual(rendered_html.count('"geometries":[]'), 1)

    def test_viewer_renders_elevation_callouts_in_plan_svg_only(self):
        scene_data = {
            "title": "Elevation Callout Test",
            "geometries": [],
            "camera": {
                "position": [0.0, 150.0, -100.0],
                "target": [0.0, 0.0, 0.0],
            },
            "bounds": {
                "min": [-50.0, -5.0, -50.0],
                "max": [50.0, 75.0, 50.0],
            },
            "elevation_callouts": [
                {
                    "page_uid": "page-1",
                    "condition_uid": "condition-1",
                    "area_uid": "area-1",
                    "layer_uid": "layer-1",
                    "x": 30.0,
                    "y": 40.0,
                    "lines": ["F9", "410' - 3\"", "406' - 3\"", "6.43 CY"],
                    "color": "#123456",
                }
            ],
        }
        html = _generate_html(scene_data, "Elevation Callout Test")
        self.assertEqual(
            _embedded_scene(html)["elevation_callouts"],
            scene_data["elevation_callouts"],
        )
        self.assertIn('"elevation_callouts":[', html)
        self.assertIn(
            '"lines":["F9","410\' - 3\\"","406\' - 3\\"","6.43 CY"]',
            html,
        )
        self.assertIn(
            "const elevationCallouts = Array.isArray(sceneData.elevation_callouts)",
            html,
        )
        self.assertIn("function renderPlanElevationCallouts(page)", html)
        self.assertIn('const group = createPlanSvgElement("g")', html)
        self.assertIn("function createPlanCalloutText(value, y)", html)
        self.assertIn("const ELEVATION_CALLOUT_LINE_SPACING = 12", html)
        self.assertIn("const lines = callout.lines", html)
        self.assertIn("group.style.color = callout.color", html)
        self.assertIn('"color":"#123456"', html)
        self.assertIn("...lines.map", html)
        self.assertRegex(html, r"createPlanCalloutText\(\s*line,")
        self.assertIn("index * ELEVATION_CALLOUT_LINE_SPACING", html)
        self.assertIn("planOverlay.appendChild(group)", html)
        self.assertIn("usesPage3dVisibility: false", html)
        self.assertIn("layerUid: callout.layer_uid", html)
        self.assertIn("conditionUid: callout.condition_uid", html)
        self.assertIn("areaUid: callout.area_uid", html)
        self.assertIn(".elevation-callout", html)
        self.assertIn("font-family: Arial, sans-serif", html)
        self.assertIn("stroke: none", html)
        self.assertIn("pointer-events: none", html)
        self.assertNotIn("color: #111827", html)
        self.assertIn("body:not(.plan-mode) #plan-view", html)
        self.assertNotIn("Plotly", html)
        self.assertNotIn("CSS2DRenderer", html)
        self.assertNotIn('createPlanSvgElement("circle")', html)
        self.assertNotIn('createPlanSvgElement("line")', html)
        for obsolete_field in (
            "condition_label",
            "top_label",
            "bottom_label",
            "quantity_label",
            "callout.takeoff_uid",
            "callout.visible",
        ):
            self.assertNotIn(obsolete_field, html)
        self.assertNotIn("Array.isArray(callout.lines)", html)
        self.assertNotIn(
            "normalizeOptionalUid(callout.page_uid) || page.uid",
            html,
        )

    def test_viewer_uses_bounds_aware_dynamic_camera_clipping(self):
        scene_data = {
            "title": "Depth Test",
            "geometries": [],
            "camera": {
                "position": [0.0, 150.0, -100.0],
                "target": [0.0, 0.0, 0.0],
            },
            "bounds": {
                "min": [-50.0, -5.0, -50.0],
                "max": [50.0, 75.0, 50.0],
            },
            "pages": [
                {
                    "uid": "page-1",
                    "label": "1 - A1",
                    "width": 72.0,
                    "height": 144.0,
                    "page_width": 400.0,
                    "page_height": 300.0,
                    "image_layer_uid": "image",
                    "visible": True,
                    "pdf_document_uid": "pdf-1",
                    "pdf_page_index": 0,
                }
            ],
            "active_page_uid": "page-1",
            "selected_page_uids": ["page-1"],
            "pdf_documents": [{"uid": "pdf-1", "data_base64": "JVBERi0xLjQ="}],
            "layers": [
                {"uid": "layer-a", "name": "Layer A", "visible": True, "sequence": 1}
            ],
            "page_image_layer": {"uid": "image", "name": "Image", "visible": True},
        }
        html = _generate_html(scene_data, "Depth Test")
        self.assertIn("const maxPageW = runtimePages.reduce", html)
        self.assertIn("const maxPageH = runtimePages.reduce", html)
        self.assertIn("function getPagePlaneBox(pageWidth, pageHeight, modelBox)", html)
        self.assertIn(
            "function getSceneClippingBounds(bounds, pageWidth, pageHeight)", html
        )
        self.assertIn(
            "const pageBox = getPagePlaneBox(pageWidth, pageHeight, box)", html
        )
        self.assertIn("box.clone().union(pageBox)", html)
        self.assertIn("const sceneClippingBounds = getSceneClippingBounds(", html)
        self.assertIn("sceneData.bounds,", html)
        self.assertIn("maxPageW,", html)
        self.assertIn("maxPageH,", html)
        self.assertIn("function getSceneDepthRange()", html)
        self.assertIn("function updateCameraClipping(force = false)", html)
        self.assertIn("nearBox: nearBox", html)
        self.assertIn("depthCorners: getBoxCorners(depthBox)", html)
        self.assertIn(
            "sceneClippingBounds.nearBox.containsPoint(camera.position)", html
        )
        self.assertIn("cornersBehindCamera > 0", html)
        self.assertIn(
            "depthRange.nearest - sceneClippingBounds.depthPadding",
            html,
        )
        self.assertIn("controls.maxDistance", html)
        self.assertIn("updateCameraClipping(true)", html)
        self.assertNotIn("0.1, 100000", html)

    @staticmethod
    def _layer_panel_scene_data():
        return {
            "title": "Layer Test",
            "geometries": [],
            "camera": {
                "position": [0.0, 150.0, -100.0],
                "target": [0.0, 0.0, 0.0],
            },
            "bounds": {
                "min": [-50.0, -5.0, -50.0],
                "max": [50.0, 75.0, 50.0],
            },
            "layers": [
                {"uid": "layer-a", "name": "Layer A", "visible": True, "sequence": 1},
                {
                    "uid": "layer-b",
                    "name": "Layer B",
                    "visible": False,
                    "sequence": 2,
                },
            ],
            "conditions": [
                {
                    "uid": "condition-a",
                    "name": "Condition A",
                    "visible": True,
                    "cdn_type_uid": "type-a",
                    "cdn_type_name": "Concrete",
                    "color": "#336699",
                    "ref_no": 2,
                },
                {
                    "uid": "condition-b",
                    "name": "Condition B",
                    "visible": True,
                    "cdn_type_uid": "",
                    "cdn_type_name": "",
                    "color": "",
                    "ref_no": 1,
                },
            ],
            "areas": [
                {"uid": "area-a", "name": "Area A", "visible": True, "sequence": 1},
            ],
            "page_image_layer": {"uid": "image", "name": "Image", "visible": False},
            "pages": [
                {
                    "uid": "page-1",
                    "label": "1 - A1",
                    "width": 72.0,
                    "height": 144.0,
                    "page_width": 1.0,
                    "page_height": 2.0,
                    "image_layer_uid": "image",
                    "visible": True,
                    "pdf_document_uid": "",
                    "pdf_page_index": 0,
                },
                {
                    "uid": "page-2",
                    "label": "2 - A2",
                    "width": 72.0,
                    "height": 144.0,
                    "page_width": 1.0,
                    "page_height": 2.0,
                    "image_layer_uid": "image",
                    "visible": True,
                    "pdf_document_uid": "",
                    "pdf_page_index": 0,
                },
            ],
            "active_page_uid": "page-1",
            "selected_page_uids": ["page-1", "page-2"],
            "takeoffs_2d": [
                {
                    "takeoff_uid": "takeoff-a",
                    "page_uid": "page-1",
                    "condition_uid": "condition-a",
                    "area_uid": "area-a",
                    "layer_uid": "layer-a",
                    "name": "Condition A",
                    "visible": True,
                    "kind": "area",
                    "color": "#336699",
                    "opacity": 0.5,
                    "rings": [[[0.0, 0.0], [72.0, 0.0], [72.0, 72.0]]],
                    "is_negative": False,
                }
            ],
        }

    def _assert_layer_panel_markup_and_registries(self, html):
        self.assertCodeIn('id="view-mode-switch"', html)
        self.assertCodeIn('id="view-mode-plan"', html)
        self.assertCodeIn('id="view-mode-3d"', html)
        self.assertCodeIn('id="page-combo"', html)
        self.assertCodeIn('id="page-combo-button"', html)
        self.assertCodeIn('id="page-combo-menu"', html)
        self.assertCodeIn('id="plan-view"', html)
        self.assertCodeIn('id="plan-content"', html)
        self.assertCodeIn('id="plan-pdf-canvas"', html)
        self.assertCodeIn('id="plan-overlay"', html)
        self.assertCodeIn('id="layer-panel"', html)
        self.assertCodeIn('id="layer-list"', html)
        self.assertCodeIn('id="layer-show-all"', html)
        self.assertCodeIn("const layerVisibility = new Map()", html)
        self.assertCodeIn("const conditionVisibility = new Map()", html)
        self.assertCodeIn("const areaVisibility = new Map()", html)
        self.assertCodeIn("const page3dVisibility = new Map()", html)
        self.assertCodeIn("function normalizeScenePages()", html)
        self.assertCodeIn("function buildPdfDocumentMap()", html)
        self.assertCodeIn("const runtimePages = normalizeScenePages()", html)
        self.assertCodeIn(
            "let activePageUid = resolveActivePageUid(runtimePages)", html
        )
        self.assertCodeIn("function registerVisibilityObject(keys, object", html)
        self.assertCodeIn("object.userData.usesPage3dVisibility", html)
        self.assertCodeIn("function setGroupVisible(registry, uid, visible)", html)
        self.assertCodeIn("function setAllGroupsVisible(visible)", html)
        self.assertCodeIn("function setRenderedObjectVisible(object, visible)", html)
        self.assertCodeIn("function createVisibilityRow(entry, registry, rows", html)

    def _assert_layer_panel_sections(self, html):
        self.assertCodeIn("function buildPageCombo()", html)
        self.assertCodeIn("function setPage3dVisible(pageUid, visible)", html)
        self.assertCodeIn('checkbox.addEventListener("change"', html)
        self.assertCodeIn('name.addEventListener("click"', html)
        self.assertCodeNotIn('renderVisibilitySection("Pages"', html)
        self.assertCodeIn('renderVisibilitySection("Layers"', html)
        self.assertCodeIn("function renderConditionSection()", html)
        self.assertCodeIn("getConditionTypeUid(condition)", html)
        self.assertCodeIn("getConditionTypeName(condition)", html)
        self.assertCodeIn('const UNASSIGNED_CDN_TYPE_NAME = "(unassigned)"', html)
        self.assertCodeIn('const IMAGE_LAYER_DISPLAY_NAME = "Image"', html)
        self.assertCodeIn('renderVisibilitySection("Areas"', html)
        self.assertCodeIn("setGroupVisible(registry, entry.uid", html)
        self.assertCodeIn("function compareConditionEntries(a, b)", html)
        self.assertCodeIn(".sort(compareConditionEntries)", html)
        self.assertCodeIn("mesh.userData.takeoffUid = geomData.takeoff_uid", html)
        self.assertCodeIn("object.userData.pageUid = pageUid", html)
        self.assertCodeIn("object.userData.conditionUid = conditionUid", html)
        self.assertCodeIn("object.userData.areaUid = areaUid", html)
        self.assertCodeIn("registerVisibilityObject(", html)
        self.assertCodeNotIn("const legacyPage = sceneData.page_2d || null", html)
        self.assertCodeNotIn("sceneData.pdf_base64", html)
        self.assertCodeIn(
            "const takeoffs2D = Array.isArray(sceneData.takeoffs_2d)", html
        )

    def _assert_plan_view_wiring(self, html):
        self.assertCodeIn("function fitPlanToViewport(force = false)", html)
        self.assertCodeIn("function renderPlanTakeoffs()", html)
        self.assertCodeIn(
            "function setupPlanView(pdfCanvas = null, forceFit = true)", html
        )
        self.assertCodeIn("function setActivePlanPage(pageUid)", html)
        self.assertCodeIn("function updatePdfPlaneForActivePage()", html)
        self.assertCodeIn('pageComboButton.addEventListener("click"', html)
        self.assertCodeIn("planView.addEventListener(", html)
        self.assertCodeIn('"wheel",', html)
        self.assertCodeIn('planView.addEventListener("pointerdown"', html)
        self.assertCodeIn('setViewMode("plan")', html)
        self.assertCodeIn("controls.enabled = !usePlan", html)
        self.assertCodeIn("document.createElementNS(", html)
        self.assertCodeIn('"http://www.w3.org/2000/svg"', html)
        self.assertCodeIn('"path"', html)
        self.assertCodeIn("layerUid: takeoff.layer_uid", html)
        self.assertCodeIn("pageUid: takeoffPageUid", html)
        self.assertCodeIn("usesPage3dVisibility: false", html)
        self.assertCodeIn("conditionUid: takeoff.condition_uid", html)
        self.assertCodeIn("areaUid: takeoff.area_uid", html)
        self.assertCodeIn("sceneData.page_image_layer", html)
        self.assertCodeIn("pageEntry.visible = layer.visible !== false", html)
        self.assertCodeIn("usesPage3dVisibility: true", html)
        self.assertCodeIn("pdfPlane.userData.usesPage3dVisibility = false", html)
        self.assertCodeIn("pdfPlane.userData.baseVisible = true", html)
        self.assertCodeIn("planPdfCanvas.userData.usesPage3dVisibility = false", html)
        self.assertCodeNotIn("pdf-toggle", html)
        self.assertCodeNotIn("layer-swatch", html)
        self.assertCodeIn("condition-color-swatch", html)
        self.assertCodeIn(
            "section.appendChild(createVisibilityRow(entry, registry, rows))", html
        )
        self.assertCodeIn('swatchClass: "condition-color-swatch"', html)

    def test_viewer_uses_layer_panel_visibility_wiring(self):
        scene_data = self._layer_panel_scene_data()
        html = _generate_html(scene_data, "Layer Test")
        self._assert_layer_panel_markup_and_registries(html)
        self._assert_layer_panel_sections(html)
        self._assert_plan_view_wiring(html)

    def test_viewer_combines_layer_condition_and_area_visibility(self):
        html = _generate_html(
            {
                "title": "Visibility Test",
                "geometries": [],
                "camera": {
                    "position": [0.0, 150.0, -100.0],
                    "target": [0.0, 0.0, 0.0],
                },
                "bounds": {
                    "min": [-50.0, -5.0, -50.0],
                    "max": [50.0, 75.0, 50.0],
                },
            },
            "Visibility Test",
        )
        self.assertIn("function isObjectVisible(object)", html)
        self.assertIn("object.userData.usesPage3dVisibility !== true", html)
        self.assertIn("isGroupVisible(page3dVisibility, object.userData.pageUid)", html)
        self.assertIn("isGroupVisible(layerVisibility, object.userData.layerUid)", html)
        self.assertIn(
            "isGroupVisible(conditionVisibility, object.userData.conditionUid)",
            html,
        )
        self.assertIn("isGroupVisible(areaVisibility, object.userData.areaUid)", html)
        self.assertIn("if (!uid) return true", html)

    def test_transparent_mesh_render_respects_visibility_filters(self):
        html = _generate_html(
            {
                "title": "Transparent Visibility Test",
                "geometries": [
                    {
                        "vertices": [0, 0, 0, 1, 0, 0, 0, 1, 0],
                        "normals": [0, 1, 0, 0, 1, 0, 0, 1, 0],
                        "indices": [0, 1, 2],
                        "color": [0.3, 0.4, 0.5],
                        "opacity": 0.5,
                        "name": "Transparent Mesh",
                        "visible": True,
                        "takeoff_uid": "takeoff-1",
                        "page_uid": "page-1",
                        "condition_uid": "condition-1",
                        "area_uid": "area-1",
                        "layer_uid": "layer-1",
                    }
                ],
                "camera": {
                    "position": [0.0, 150.0, -100.0],
                    "target": [0.0, 0.0, 0.0],
                },
                "bounds": {
                    "min": [-50.0, -5.0, -50.0],
                    "max": [50.0, 75.0, 50.0],
                },
            },
            "Transparent Visibility Test",
        )
        self.assertCodeNotIn("wboit", html.lower())
        self.assertCodeIn("function getVisibleTransparentMeshes()", html)
        self.assertCodeIn(
            "transparentMeshes.filter((mesh) => mesh.visible === true)", html
        )
        self.assertCodeIn("if (!getVisibleTransparentMeshes().length) {", html)
        self.assertCodeIn("mesh.layers.set(TRANSPARENT_LAYER)", html)
        self.assertCodeIn(
            'renderTransparentPass(targets.accum, "accumMaterial", 0.0)', html
        )
        self.assertCodeIn(
            'renderTransparentPass(targets.reveal, "revealageMaterial", 1.0)', html
        )
        self.assertCodeIn("usesPage3dVisibility: true", html)

    def test_scene_json_includes_split_display_modes(self):
        html = _generate_html(
            {
                "title": "Display Mode Test",
                "geometries": [],
                "camera": {
                    "position": [0.0, 150.0, -100.0],
                    "target": [0.0, 0.0, 0.0],
                },
                "bounds": {
                    "min": [-50.0, -5.0, -50.0],
                    "max": [50.0, 75.0, 50.0],
                },
                "display_modes": {
                    "synced": False,
                    "mode_3d": Config.DISPLAY_MODE_SOLID,
                    "mode_2d": Config.DISPLAY_MODE_TRANSPARENT,
                },
            },
            "Display Mode Test",
        )
        self.assertEqual(
            _embedded_scene(html)["display_modes"],
            {
                "synced": False,
                "mode_3d": Config.DISPLAY_MODE_SOLID,
                "mode_2d": Config.DISPLAY_MODE_TRANSPARENT,
            },
        )
        self.assertIn('"display_modes":', html)
        self.assertIn(f'"mode_3d":"{Config.DISPLAY_MODE_SOLID}"', html)
        self.assertIn(f'"mode_2d":"{Config.DISPLAY_MODE_TRANSPARENT}"', html)

    def test_transparency_split_uses_3d_geometry_opacity_only(self):
        html = _generate_html(
            {
                "title": "2D Transparent Only Test",
                "geometries": [
                    {
                        "vertices": [0, 0, 0, 1, 0, 0, 0, 1, 0],
                        "normals": [0, 1, 0, 0, 1, 0, 0, 1, 0],
                        "indices": [0, 1, 2],
                        "color": [0.3, 0.4, 0.5],
                        "opacity": 1.0,
                        "name": "Solid Mesh",
                        "visible": True,
                        "takeoff_uid": "takeoff-1",
                        "page_uid": "page-1",
                        "condition_uid": "condition-1",
                        "area_uid": "area-1",
                        "layer_uid": "layer-1",
                    }
                ],
                "camera": {
                    "position": [0.0, 150.0, -100.0],
                    "target": [0.0, 0.0, 0.0],
                },
                "bounds": {
                    "min": [-50.0, -5.0, -50.0],
                    "max": [50.0, 75.0, 50.0],
                },
                "takeoffs_2d": [
                    {
                        "takeoff_uid": "takeoff-a",
                        "page_uid": "page-1",
                        "condition_uid": "condition-a",
                        "area_uid": "area-a",
                        "layer_uid": "layer-a",
                        "name": "Condition A",
                        "visible": True,
                        "kind": "area",
                        "color": "#336699",
                        "opacity": 0.5,
                        "rings": [[[0.0, 0.0], [72.0, 0.0], [72.0, 72.0]]],
                        "is_negative": False,
                    }
                ],
            },
            "2D Transparent Only Test",
        )
        self.assertCodeIn("sceneData.geometries.forEach((geomData) => {", html)
        self.assertCodeIn("const NATIVE_TRANSPARENT_ALPHA = 0.99;", html)
        # Transparency is decided only here, with the native renderer's alpha
        # threshold; 2D takeoff opacity never enables the weighted blended pass.
        self.assertEqual(
            _compact_code(html).count(
                _compact_code(
                    "const isTransparent = opacity < NATIVE_TRANSPARENT_ALPHA;"
                )
            ),
            1,
        )
        # Takeoff geometries and the tower crane's glass parts.
        self.assertEqual(_compact_code(html).count("transparentMeshes.push(mesh)"), 2)

    def test_viewer_shading_matches_the_native_renderer(self):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        self.assertCodeIn("renderer.toneMapping = THREE.NoToneMapping;", html)
        self.assertCodeIn("renderer.outputEncoding = THREE.LinearEncoding;", html)
        self.assertCodeIn(
            "if (THREE.ColorManagement) THREE.ColorManagement.enabled = false;", html
        )
        self.assertCodeNotIn("legacyMode", html)
        self.assertCodeNotIn("ACESFilmic", html)
        self.assertCodeNotIn("toneMappingExposure", html)
        self.assertCodeNotIn("MeshPhongMaterial", html)
        self.assertCodeNotIn("DirectionalLight", html)
        self.assertCodeNotIn("AmbientLight", html)
        # renderer.cpp lights, mapped from Z-up to Y-up as (x, z, -y).
        self.assertCodeIn("const NATIVE_AMBIENT_INTENSITY = 0.55;", html)
        self.assertCodeIn(
            "const NATIVE_KEY_LIGHT = { dir: [500.0, 500.0, 500.0], intensity: 0.45 };",
            html,
        )
        self.assertCodeIn(
            "const NATIVE_FILL_LIGHT = { dir: [-500.0, 500.0, -500.0], intensity: 0.35 };",
            html,
        )
        self.assertCodeIn(
            "const NATIVE_RIM_LIGHT = { dir: [0.0, -500.0, -500.0], intensity: 0.2 };",
            html,
        )
        self.assertCodeIn("return lighting * uColor;", html)
        self.assertCodeIn("return alpha * max(1e-2, 3e3 * pow(1.0 - z, 3.0));", html)
        self.assertCodeIn(
            "vec3 finalColor = avgColor * (1.0 - transmittance) + opaque.rgb * transmittance;",
            html,
        )
        self.assertCodeIn("material.blendDst = THREE.OneMinusSrcColorFactor;", html)

    def test_header_shows_escaped_title_and_subtitle(self):
        html = _generate_html(
            _MINIMAL_SCENE,
            "26-063 41 Maryland Ave <Apartments>, MD",
            "11-6-26 Bid & {{TITLE}} notes",
        )
        self.assertIn(
            "<title>26-063 41 Maryland Ave &lt;Apartments&gt;, MD</title>", html
        )
        self.assertIn(
            '<h1 id="viewer-title">26-063 41 Maryland Ave &lt;Apartments&gt;, MD</h1>',
            html,
        )
        self.assertIn(
            '<p id="viewer-subtitle">11-6-26 Bid &amp; {{TITLE}} notes</p>', html
        )
        self.assertIn("header p:empty", html)
        empty = _generate_html(_MINIMAL_SCENE, "Bid")
        self.assertIn('<p id="viewer-subtitle"></p>', empty)

    def test_viewer_offers_edges_toggle_initialized_from_view_options(self):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        self.assertCodeIn('<input id="edges-toggle" type="checkbox" />', html)
        self.assertCodeIn("let edgesEnabled = viewOptions.edges === true;", html)
        self.assertCodeIn(
            "new THREE.EdgesGeometry(geometry, EDGE_THRESHOLD_DEGREES)", html
        )
        self.assertCodeIn("const EDGE_THRESHOLD_DEGREES = 15;", html)
        self.assertCodeIn("const EDGE_COLOR_SCALE = 0.45;", html)
        self.assertCodeIn("if (edgesEnabled) camera.layers.enable(EDGE_LAYER);", html)

    def test_visibility_panel_shows_one_group_chosen_by_show_by(self):
        html = _generate_html(_MINIMAL_SCENE, "Viewer")
        self.assertCodeIn('<select id="visibility-group">', html)
        for value, label in (
            ("layer", "Layer"),
            ("condition", "Condition"),
            ("area", "Area"),
        ):
            self.assertCodeIn(f'<option value="{value}">{label}</option>', html)
        self.assertCodeIn('if (visibilityGroup === "condition") {', html)
        self.assertCodeIn("entryCount = renderConditionSection();", html)
        self.assertCodeIn(
            'entryCount = renderVisibilitySection("Areas", areaVisibility, areaRows);',
            html,
        )
        self.assertCodeIn(
            "setRegistryVisible(getVisibilityGroupRegistry(visibilityGroup), true)",
            html,
        )
        self.assertCodeIn(
            "setRegistryVisible(getVisibilityGroupRegistry(visibilityGroup), false)",
            html,
        )
        self.assertCodeNotIn("layerHeader", html)


class ThreejsExportLayerTests(unittest.TestCase):
    def test_html_scene_adds_callouts_without_changing_3d_geometry_data(self):
        condition = Condition(
            uid="condition-1",
            name="Footing @T 10' 0\"",
            condition_type=Condition.TYPE_AREA,
            thickness=24.0,
            z_value=120.0,
            is_top=True,
        )
        takeoff = Takeoff(
            uid="takeoff-1",
            condition_uid="condition-1",
            page_uid="page-1",
        )
        takeoff_entry = _export_support__takeoff_2d_entry(
            condition,
            [[[10.0, 20.0], [50.0, 20.0], [50.0, 60.0]]],
        )
        callout_entry = {
            "page_uid": "page-1",
            "condition_uid": "condition-1",
            "area_uid": "",
            "layer_uid": "layer-1",
            "x": 30.0,
            "y": 40.0,
            "lines": ["Footing", "10' - 0\"", "8' - 0\"", "5.14 CY"],
            "color": "#ff0000",
        }
        geometry_payload = [{"existing_3d_geometry": True}]
        base_scene = {
            "title": "Elevation Scene",
            "geometries": geometry_payload,
            "camera": {"position": [0.0, 0.0, 1.0], "target": [0.0, 0.0, 0.0]},
            "bounds": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
        }
        captured_scene = {}

        def capture_scene(scene_data, _title, _subtitle=""):
            captured_scene.update(copy.deepcopy(scene_data))
            return "<html></html>"

        renderer_module = (
            "ost_visualizer.presentation.visualization.renderers.threejs."
            "threejs_renderer"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = str(Path(tmpdir) / "scene.html")
            with ExitStack() as stack:
                stack.enter_context(
                    patch(
                        f"{renderer_module}.process_meshes_for_threejs",
                        return_value=(
                            [
                                (
                                    MeshData(
                                        vertices=[(0.0, 0.0, 0.0)],
                                        faces=[(0, 0, 0)],
                                    ),
                                    {"page_uid": "page-1"},
                                )
                            ],
                            (0.0, 1.0, 0.0, 1.0, 0.0, 1.0),
                        ),
                    )
                )
                stack.enter_context(
                    patch.object(
                        ThreejsMeshAdapter,
                        "build_scene_data",
                        return_value=copy.deepcopy(base_scene),
                    )
                )
                build_multi_page_data = stack.enter_context(
                    patch(
                        f"{renderer_module}._build_multi_page_data",
                        return_value=(
                            [{"uid": "page-1"}],
                            [],
                            [takeoff_entry],
                            [callout_entry],
                        ),
                    )
                )
                stack.enter_context(
                    patch(
                        f"{renderer_module}._generate_html",
                        side_effect=capture_scene,
                    )
                )
                browser_open = stack.enter_context(
                    patch(f"{renderer_module}.webbrowser.open")
                )
                result = visualize_with_threejs(
                    {"condition-1": condition},
                    [takeoff],
                    object(),
                    ColorService(),
                    _export_support__TakeoffService(),
                    ThreejsSceneOptions(
                        output_path=output_path,
                        auto_open=True,
                        pages=[],
                        inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                        include_elevation_callouts=True,
                    ),
                )
            written_html = Path(output_path).read_text(encoding="utf-8")
        self.assertEqual(result, output_path)
        browser_open.assert_called_once_with(Path(output_path).resolve().as_uri())
        self.assertEqual(captured_scene["geometries"], geometry_payload)
        self.assertEqual(captured_scene["takeoffs_2d"], [takeoff_entry])
        self.assertEqual(captured_scene["elevation_callouts"], [callout_entry])
        self.assertEqual(captured_scene["pages"], [{"uid": "page-1"}])
        self.assertEqual(captured_scene["selected_page_uids"], ["page-1"])
        self.assertEqual(captured_scene["active_page_uid"], "page-1")
        self.assertEqual(
            captured_scene["display_modes"],
            {
                "synced": True,
                "mode_3d": Config.DISPLAY_MODE_SOLID,
                "mode_2d": Config.DISPLAY_MODE_SOLID,
            },
        )
        self.assertNotIn("pdf_documents", captured_scene)
        build_kwargs = build_multi_page_data.call_args.kwargs
        self.assertTrue(build_kwargs["style"].include_elevation_callouts)
        self.assertEqual(build_kwargs["page_floor_elevations"], {"page-1": 0.0})
        self.assertEqual(
            build_kwargs["style"].elevation_callout_color,
            Config.DEFAULT_ELEVATION_CALLOUT_COLOR,
        )
        self.assertEqual(written_html, "<html></html>")

    def test_html_scene_omits_callout_data_and_resolution_when_disabled(self):
        condition = Condition(
            uid="condition-1",
            name="Footing @T 10' 0\"",
            condition_type=Condition.TYPE_AREA,
            thickness=24.0,
            z_value=120.0,
            is_top=True,
        )
        takeoff = Takeoff(
            uid="takeoff-1",
            condition_uid="condition-1",
            page_uid="page-1",
        )
        takeoff_entry = _export_support__takeoff_2d_entry(
            condition,
            [[[10.0, 20.0], [50.0, 20.0], [50.0, 60.0]]],
        )
        captured_scene = {}

        def capture_scene(scene_data, _title, _subtitle=""):
            captured_scene.update(copy.deepcopy(scene_data))
            return "<html></html>"

        renderer_module = (
            "ost_visualizer.presentation.visualization.renderers.threejs."
            "threejs_renderer"
        )
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            stack.enter_context(
                patch(
                    f"{renderer_module}.process_meshes_for_threejs",
                    return_value=(
                        [
                            (
                                MeshData(
                                    vertices=[(0.0, 0.0, 0.0)],
                                    faces=[(0, 0, 0)],
                                ),
                                {"page_uid": "page-1"},
                            )
                        ],
                        (0.0, 1.0, 0.0, 1.0, 0.0, 1.0),
                    ),
                )
            )
            stack.enter_context(
                patch.object(
                    ThreejsMeshAdapter,
                    "build_scene_data",
                    return_value={
                        "title": "Elevation Scene",
                        "geometries": [],
                        "camera": {
                            "position": [0.0, 0.0, 1.0],
                            "target": [0.0, 0.0, 0.0],
                        },
                        "bounds": {
                            "min": [0.0, 0.0, 0.0],
                            "max": [1.0, 1.0, 1.0],
                        },
                    },
                )
            )
            build_multi_page_data = stack.enter_context(
                patch(
                    f"{renderer_module}._build_multi_page_data",
                    return_value=([{"uid": "page-1"}], [], [takeoff_entry], []),
                )
            )
            stack.enter_context(
                patch(f"{renderer_module}._generate_html", side_effect=capture_scene)
            )
            visualize_with_threejs(
                {"condition-1": condition},
                [takeoff],
                object(),
                ColorService(),
                _export_support__TakeoffService(),
                ThreejsSceneOptions(
                    output_path=str(Path(tmpdir) / "scene.html"),
                    auto_open=False,
                    pages=[],
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                    include_elevation_callouts=False,
                ),
            )
        self.assertFalse(
            build_multi_page_data.call_args.kwargs["style"].include_elevation_callouts
        )
        self.assertEqual(
            build_multi_page_data.call_args.kwargs["page_floor_elevations"],
            {"page-1": 0.0},
        )
        self.assertNotIn("elevation_callouts", captured_scene)


class ExportedPageDataTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pdf = self.folder / "plans.pdf"
        _write_minimal_pdf(self.pdf, [(72, 144)])

    def _page(self, **values):
        return {
            **_page_template(self.pdf, "page-1", 0),
            "label": "2 - A1.01",
            "name": "First floor",
            "sheet_no": "A1.01",
            "sequence": 2,
            "width": 72.0,
            "height": 144.0,
            "page_width": 400.0,
            "page_height": 300.0,
            "scale_ratio": 96.0,
            "rotation": 90,
            "flip_x": True,
            **values,
        }

    def _export(self, conditions, takeoffs, **options):
        path = self.folder / "scene.html"
        result = visualize_with_threejs(
            {condition.uid: condition for condition in conditions},
            takeoffs,
            OSTCoordinateSystem(),
            ColorService(),
            _export_support__TakeoffService(),
            ThreejsSceneOptions(
                output_path=str(path),
                auto_open=False,
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                include_elevation_callouts=True,
                **options,
            ),
        )
        self.assertEqual(result, str(path))
        return _embedded_scene(path.read_text(encoding="utf-8"))

    @staticmethod
    def _slab():
        return (
            Condition(
                uid="slab",
                name="F9 @T 10' 0\"",
                condition_type=Condition.TYPE_AREA,
                thickness=24.0,
                z_value=120.0,
                is_top=True,
                layer_uid="layer",
            ),
            Takeoff(
                uid="t",
                condition_uid="slab",
                page_uid="page-1",
                area_uid="area",
                position=[0.0, 0.0, 96.0, 0.0, 96.0, 96.0, 0.0, 96.0],
            ),
        )

    def test_the_page_holds_everything_the_viewer_reads(self):
        slab, takeoff = self._slab()
        scene = self._export(
            [slab],
            [takeoff],
            pages=[self._page()],
            subtitle="Level 2",
            layers=[BidLayer("layer", "bid", "Slabs", show=False, sequence=4)],
            areas=[BidArea("area", "bid", "", "North", 3)],
            page_image_layer={"uid": "image", "name": "Image", "visible": False},
            elevation_callout_settings=ElevationCalloutSettings(
                include_condition=False,
                include_top=True,
                include_bottom=False,
                include_cubic_yards=False,
            ),
            elevation_callout_color="#abcdef",
            show_edges=True,
            show_tower_crane=False,
        )
        self.assertEqual(
            scene["pages"],
            [
                {
                    "uid": "page-1",
                    "label": "2 - A1.01",
                    "name": "First floor",
                    "sheet_no": "A1.01",
                    "sequence": 2,
                    "width": 72.0,
                    "height": 144.0,
                    "page_width": 400.0,
                    "page_height": 300.0,
                    "image_layer_uid": "image",
                    "visible": True,
                    "pdf_document_uid": "pdf-1",
                    "pdf_page_index": 0,
                    "plane_x": -200.0,
                    "plane_y": 96.0 - PAGE_PLANE_FLOOR_OFFSET,
                    "plane_z": -150.0,
                    "plane_width": 400.0,
                    "plane_height": 300.0,
                    "plane_flip_u": True,
                    "plane_flip_v": True,
                }
            ],
        )
        self.assertEqual([doc["uid"] for doc in scene["pdf_documents"]], ["pdf-1"])
        self.assertEqual(scene["subtitle"], "Level 2")
        self.assertEqual(scene["view_options"], {"edges": True, "tower_crane": False})
        self.assertNotIn("tower_cranes", scene)
        image = {"uid": "image", "name": "Image", "visible": False}
        self.assertEqual(scene["page_image_layer"], image)
        self.assertEqual(
            scene["layers"],
            [
                {"uid": "layer", "name": "Slabs", "visible": False, "sequence": 4},
                {**image, "sequence": 1},
            ],
        )
        self.assertEqual(
            scene["areas"],
            [{"uid": "area", "name": "North", "visible": True, "sequence": 3}],
        )
        (callout,) = scene["elevation_callouts"]
        # 96 units at a ratio of 96 are one inch, 72 pt, on the page.
        self.assertEqual((callout["x"], callout["y"]), (36.0, 36.0))
        self.assertEqual(callout["lines"], ["10' - 0\""])
        self.assertEqual(callout["color"], "#abcdef")

    def test_a_crane_footing_adds_its_crane(self):
        footing = Condition(
            uid="footing",
            condition_type=Condition.TYPE_COUNT,
            width=240.0,
            height=48.0,
            notes="[crane]",
        )
        takeoff = Takeoff(uid="t", condition_uid="footing", position=[10.0, 20.0])
        scene = self._export([footing], [takeoff])
        self.assertEqual(
            [entry["takeoff_uid"] for entry in scene["tower_cranes"]["placements"]],
            ["t"],
        )
        self.assertEqual(scene["view_options"], {"edges": False, "tower_crane": True})
        self.assertEqual(scene["subtitle"], "")

    def test_the_2d_takeoffs_get_the_scale_and_orientation_of_their_page(self):
        info = {
            "scale_factor1": 1.0,
            "scale_factor2": 96.0,
            "rotation": 90,
            "flip_x": True,
            "flip_y": False,
            "width": 72.0,
            "height": 144.0,
            "view_scale": 1.0,
        }
        for name, values, expected in (
            ("scaled", {}, [info]),
            (
                "no scale",
                {"scale_ratio": 0.0, "flip_x": False, "flip_y": True},
                [{**info, "scale_factor2": 1.0, "flip_x": False, "flip_y": True}],
            ),
            ("no width", {"width": 0.0}, []),
            ("no height", {"height": 0.0}, []),
        ):
            with (
                self.subTest(page=name),
                patch(
                    f"{_RENDERER_MODULE}.process_takeoffs_2d_for_threejs",
                    return_value=([], []),
                ) as process,
            ):
                _build_pages_without_takeoffs([self._page(**values)])
                self.assertEqual(
                    [call.args[4] for call in process.call_args_list], expected
                )

    def test_a_page_without_a_label_shows_its_id(self):
        ((entry,), _, _) = _build_pages_without_takeoffs([self._page(label="")])
        self.assertEqual(entry["label"], "page-1")

    def test_empty_page_values_stay_empty(self):
        empty = {
            "name": "",
            "sheet_no": "",
            "sequence": 0,
            "page_width": 0.0,
            "page_height": 0.0,
            "image_layer_uid": "",
        }
        ((entry,), _, _) = _build_pages_without_takeoffs([self._page(**empty)])
        self.assertEqual({key: entry[key] for key in empty}, empty)

    def test_a_page_whose_picture_cannot_be_read_is_exported_without_it(self):
        for name, path, error in (
            ("no file", None, None),
            ("file gone", self.folder / "gone.pdf", None),
            ("file locked", self.pdf, OSError("locked")),
        ):
            with (
                self.subTest(picture=name),
                patch(f"{_RENDERER_MODULE}.ost_pdf_writer.PDFWriter") as writer,
            ):
                writer.return_value.copy_page.side_effect = error
                ((entry,), documents, _) = _build_pages_without_takeoffs(
                    [self._page(pdf_path=path)]
                )
                self.assertEqual(entry["pdf_document_uid"], "")
                self.assertEqual(documents, [])

    def test_the_temporary_copy_of_a_page_is_removed(self):
        for name, index, documents in (("copied", 0, 1), ("no such page", 5, 0)):
            temp = self.folder / name
            temp.mkdir()
            with self.subTest(page=name), patch.object(tempfile, "tempdir", str(temp)):
                _, exported, _ = _build_pages_without_takeoffs(
                    [self._page(pdf_page_index=index)]
                )
                self.assertEqual(len(exported), documents)
                self.assertEqual(list(temp.iterdir()), [])

    def test_each_page_shows_only_its_own_takeoffs(self):
        slab, takeoff = self._slab()
        other = Takeoff(
            uid="t2",
            condition_uid="slab",
            page_uid="page-2",
            position=[0.0, 0.0, 48.0, 0.0, 48.0, 48.0],
        )
        scene = self._export(
            [slab],
            [takeoff, other],
            pages=[
                self._page(uid=uid, rotation=0, flip_x=False)
                for uid in ("page-1", "page-2")
            ],
        )
        self.assertEqual(
            [
                (entry["page_uid"], entry["takeoff_uid"])
                for entry in scene["takeoffs_2d"]
            ],
            [("page-1", "t"), ("page-2", "t2")],
        )
        self.assertEqual(
            [entry["page_uid"] for entry in scene["elevation_callouts"]],
            ["page-1", "page-2"],
        )

    def test_the_page_opens_in_the_light_or_dark_theme_of_the_app(self):
        slab, takeoff = self._slab()
        for scheme, shown in (
            ("light", '"light"'),
            ("dark", '"dark"'),
            (Config.THEME_SYSTEM, '""'),
        ):
            with (
                self.subTest(scheme=scheme),
                patch(f"{_RENDERER_MODULE}.current_theme_scheme", return_value=scheme),
            ):
                self._export([slab], [takeoff])
                html = (self.folder / "scene.html").read_text(encoding="utf-8")
                self.assertIn(f"var appTheme = {shown};", html)

    def test_the_plan_follows_the_2d_view_settings(self):
        slab, takeoff = self._slab()
        slab.color_fill = 0x3366CC
        slab.color_line = 0x3366CC

        def shown(**options):
            settings = {
                "display_mode_2d": Config.DISPLAY_MODE_SOLID,
                "grayscale_enabled": False,
                **options,
            }
            pages = [self._page(rotation=0, flip_x=False)]
            scene = self._export([slab], [takeoff], pages=pages, **settings)
            (entry,) = scene["takeoffs_2d"]
            return entry["color"], entry["opacity"]

        solid = shown()
        self.assertNotEqual(
            shown(display_mode_2d=Config.DISPLAY_MODE_TRANSPARENT), solid
        )
        gray, _ = shown(grayscale_enabled=True)
        self.assertEqual(len({gray[1:3], gray[3:5], gray[5:7]}), 1, gray)
        self.assertNotEqual(solid[0], gray)
        inactive, _ = shown(page_area_selections={"page-1": "another area"})
        self.assertEqual(inactive.lower(), Config.DEFAULT_INACTIVE_OBJECT_COLOR.lower())


_RENDERER_MODULE = (
    "ost_visualizer.presentation.visualization.renderers.threejs.threejs_renderer"
)


class HtmlExportSaveFailureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "\u00c1rea.html"
        self.path.write_bytes(b"old")

    def test_the_page_is_written_as_utf8(self):
        with patch(f"{_RENDERER_MODULE}._generate_html", return_value="\u56fe \u2265"):
            export_html(same_type_negative_takeoffs(), self.path)
        self.assertEqual(self.path.read_bytes().decode("utf-8"), "\u56fe \u2265")

    def test_a_write_that_stops_keeps_the_old_file(self):
        with (
            patch(f"{_RENDERER_MODULE}._generate_html", return_value="<html>\ud800"),
            self.assertRaises(UnicodeEncodeError),
        ):
            export_html(same_type_negative_takeoffs(), self.path)
        self.assertEqual(self.path.read_bytes(), b"old")
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_a_chosen_file_that_another_program_holds_is_kept(self):
        with open(self.path, "rb"), self.assertRaises(PermissionError):
            export_html(same_type_negative_takeoffs(), self.path)
        self.assertEqual(self.path.read_bytes(), b"old")
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_a_finished_export_replaces_the_old_file(self):
        self.assertEqual(
            export_html(same_type_negative_takeoffs(), self.path), str(self.path)
        )
        self.assertIn(SAME_TYPE_CUT_SPAN, html_x_spans(self.path).values())
        self.assertEqual(list(self.folder.iterdir()), [self.path])


class VisualizeWithThreejsPipelineTests(unittest.TestCase):
    """Orchestration of visualize_with_threejs with its stages replaced.
    Mesh processing, the scene adapter, page assembly and HTML rendering are
    patched (the native tessellation/Manifold stages are not exercised here);
    the tests pin what the orchestrator forwards, includes and omits.
    """

    def setUp(self):
        self.condition = Condition(
            uid="condition-1", condition_type=Condition.TYPE_AREA, color_fill=0x336699
        )
        self.takeoff = Takeoff(
            uid="takeoff-1", condition_uid="condition-1", page_uid="page-1"
        )
        self.mesh = MeshData(
            vertices=[(0.0, 0.0, 2.0), (1.0, 0.0, -3.0), (0.0, 1.0, 5.0)],
            faces=[(0, 1, 2)],
        )

    def run_pipeline(
        self,
        *,
        conditions=None,
        takeoffs=None,
        processed=None,
        multi_page=None,
        use_temp_file=False,
        auto_open=False,
        **kwargs,
    ):
        if conditions is None:
            conditions = {"condition-1": self.condition}
        takeoffs = [self.takeoff] if takeoffs is None else takeoffs
        if processed is None:
            processed = (
                [(self.mesh, {"page_uid": "page-1"})],
                (0.0, 1.0, 0.0, 1.0, -3.0, 5.0),
            )
        captured = {}

        def capture_scene(scene_data, title, _subtitle=""):
            captured["scene"] = copy.deepcopy(scene_data)
            captured["title"] = title
            return "<html>generated</html>"

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as stack:
            process_meshes = stack.enter_context(
                patch(
                    f"{_RENDERER_MODULE}.process_meshes_for_threejs",
                    autospec=True,
                    return_value=processed,
                )
            )
            build_scene = stack.enter_context(
                patch.object(
                    ThreejsMeshAdapter,
                    "build_scene_data",
                    autospec=True,
                    side_effect=lambda *_args, **_kwargs: {
                        "title": "built",
                        "geometries": [],
                        "camera": {"position": [0, 0, 1], "target": [0, 0, 0]},
                        "bounds": {"min": [0, 0, 0], "max": [1, 1, 1]},
                    },
                )
            )
            build_pages = stack.enter_context(
                patch(
                    f"{_RENDERER_MODULE}._build_multi_page_data",
                    autospec=True,
                    return_value=multi_page or ([], [], [], []),
                )
            )
            generate = stack.enter_context(
                patch(
                    f"{_RENDERER_MODULE}._generate_html",
                    autospec=True,
                    side_effect=capture_scene,
                )
            )
            browser = stack.enter_context(patch(f"{_RENDERER_MODULE}.webbrowser.open"))
            target = None if use_temp_file else str(Path(tmpdir) / "scene.html")
            result = visualize_with_threejs(
                conditions,
                takeoffs,
                object(),
                ColorService(),
                _export_support__TakeoffService(),
                ThreejsSceneOptions(
                    output_path=target,
                    auto_open=auto_open,
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                    include_elevation_callouts=False,
                    **kwargs,
                ),
            )
            written = None
            if result and Path(result).exists():
                written = Path(result).read_text(encoding="utf-8")
            if use_temp_file and result:
                Path(result).unlink()
        return SimpleNamespace(
            result=result,
            target=target,
            written=written,
            scene=captured.get("scene"),
            title=captured.get("title"),
            process_meshes=process_meshes,
            build_scene=build_scene,
            build_pages=build_pages,
            generate=generate,
            browser=browser,
        )

    def test_nothing_to_visualize_returns_none_without_running_any_stage(self):
        for name, kwargs in (
            ("no conditions.", {"conditions": {}}),
            ("no takeoffs.", {"takeoffs": []}),
        ):
            with self.subTest(name):
                run = self.run_pipeline(**kwargs)
                self.assertIsNone(run.result)
                run.process_meshes.assert_not_called()
                run.generate.assert_not_called()
                self.assertIsNone(run.written)

    def test_empty_mesh_result_returns_none_without_writing_html(self):
        run = self.run_pipeline(processed=([], (0, 0, 0, 0, 0, 0)))
        self.assertIsNone(run.result)
        run.process_meshes.assert_called_once()
        run.build_scene.assert_not_called()
        run.generate.assert_not_called()
        self.assertFalse(Path(run.target).exists())

    def test_display_modes_flags_and_mesh_options_are_forwarded(self):
        run = self.run_pipeline(
            display_mode_3d=Config.DISPLAY_MODE_TRANSPARENT,
            display_mode_2d=Config.DISPLAY_MODE_ORIGINAL,
            display_modes_synced=False,
            grayscale_enabled=False,
            page_area_selections={"page-1": "area-1"},
            title="Exported",
        )
        self.assertEqual(
            run.scene["display_modes"],
            {
                "synced": False,
                "mode_3d": Config.DISPLAY_MODE_TRANSPARENT,
                "mode_2d": Config.DISPLAY_MODE_ORIGINAL,
            },
        )
        mesh_kwargs = run.process_meshes.call_args.kwargs
        self.assertEqual(mesh_kwargs["display_mode"], Config.DISPLAY_MODE_TRANSPARENT)
        self.assertFalse(mesh_kwargs["grayscale_enabled"])
        self.assertEqual(mesh_kwargs["page_area_selections"], {"page-1": "area-1"})
        page_args = run.build_pages.call_args
        self.assertEqual(page_args.args[5], Config.DISPLAY_MODE_ORIGINAL)
        self.assertFalse(page_args.args[6])
        self.assertEqual(page_args.args[7], {"page-1": "area-1"})
        self.assertEqual(run.title, "Exported")

    def test_page_floor_elevations_are_the_lowest_mesh_vertex_of_each_page(self):
        other = MeshData(
            vertices=[(0.0, 0.0, 7.0), (1.0, 0.0, 9.0), (0.0, 1.0, 8.0)],
            faces=[(0, 1, 2)],
        )
        run = self.run_pipeline(
            processed=(
                [
                    (self.mesh, {"page_uid": "page-1"}),
                    (other, {"page_uid": "page-2"}),
                    (other, {"page_uid": ""}),
                ],
                (0.0, 1.0, 0.0, 1.0, -3.0, 9.0),
            )
        )
        self.assertEqual(
            run.build_pages.call_args.kwargs["page_floor_elevations"],
            {"page-1": -3.0, "page-2": 7.0},
        )

    def test_exported_pages_set_selection_and_resolve_the_active_page(self):
        pages = [{"uid": "page-1"}, {"uid": "page-2"}]
        documents = [{"uid": "pdf-1", "data_base64": "AAAA"}]
        multi_page = (pages, documents, [], [])
        kept = self.run_pipeline(multi_page=multi_page, active_page_uid="page-2")
        fallback = self.run_pipeline(multi_page=multi_page, active_page_uid="page-9")
        for run in (kept, fallback):
            self.assertEqual(run.scene["pages"], pages)
            self.assertEqual(run.scene["selected_page_uids"], ["page-1", "page-2"])
            self.assertEqual(run.scene["pdf_documents"], documents)
            self.assertEqual(run.scene["takeoffs_2d"], [])
            # Callouts and their key are only present when some were produced.
            self.assertNotIn("elevation_callouts", run.scene)
        self.assertEqual(kept.scene["active_page_uid"], "page-2")
        self.assertEqual(fallback.scene["active_page_uid"], "page-1")
        # No extracted PDF pages: the key is omitted rather than empty.
        without_documents = self.run_pipeline(multi_page=(pages, [], [], []))
        self.assertNotIn("pdf_documents", without_documents.scene)
        self.assertEqual(without_documents.scene["pages"], pages)

    def test_scene_without_exported_pages_has_no_page_keys(self):
        run = self.run_pipeline()
        for key in (
            "pages",
            "selected_page_uids",
            "active_page_uid",
            "takeoffs_2d",
            "pdf_documents",
            "elevation_callouts",
        ):
            self.assertNotIn(key, run.scene)

    def test_html_is_written_to_a_temp_file_and_opened_only_when_requested(self):
        quiet = self.run_pipeline(use_temp_file=True)
        self.assertTrue(quiet.result.endswith(".html"))
        self.assertEqual(quiet.written, "<html>generated</html>")
        quiet.browser.assert_not_called()
        opened = self.run_pipeline(auto_open=True)
        opened.browser.assert_called_once_with(Path(opened.result).resolve().as_uri())


def _extract_js_function(source, name):
    start = source.index(f"function {name}(")
    depth = 0
    for index in range(source.index(") {", start) + 2, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise _unterminated_function(name)


def _run_node(script):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
        completed = subprocess.run(
            [shutil.which("node"), "-"],
            input=script,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env=isolated_child_environment(root),
        )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr)
    return completed.stdout


_MINIMAL_SCENE = {
    "title": "Viewer",
    "geometries": [],
    "camera": {"position": [0.0, 0.0, 1.0], "target": [0.0, 0.0, 0.0]},
    "bounds": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
}


@skips.requires_node
class ThreejsViewerScriptTests(unittest.TestCase):
    """Executes viewer.html script text under Node (no DOM, no network)."""

    def test_every_inline_script_parses(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        scripts = re.findall(
            r"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>", viewer_html, re.DOTALL
        )
        parsed = []
        with tempfile.TemporaryDirectory() as tmpdir:
            for index, (attrs, body) in enumerate(scripts):
                if "src=" in attrs:
                    continue
                if "application/json" in attrs or "importmap" in attrs:
                    parsed.append(("json", json.loads(body)))
                    continue
                suffix = ".mjs" if 'type="module"' in attrs else ".js"
                script_path = Path(tmpdir) / f"script-{index}{suffix}"
                script_path.write_text(body, encoding="utf-8")
                completed = subprocess.run(
                    [shutil.which("node"), "--check", str(script_path)],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                    env=isolated_child_environment(self),
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                parsed.append((suffix, None))
        kinds = [kind for kind, _ in parsed]
        # scene data + importmap (JSON), theme bootstrap (.js), viewer (.mjs).
        self.assertEqual(kinds.count("json"), 2)
        self.assertEqual(kinds.count(".js"), 1)
        self.assertEqual(kinds.count(".mjs"), 1)
        self.assertEqual(parsed[0][1], _MINIMAL_SCENE)

    def test_object_visibility_combines_base_page_layer_condition_and_area(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        functions = "\n".join(
            _extract_js_function(viewer_html, name)
            for name in ("isGroupVisible", "isObjectVisible")
        )
        everything = {"page": "p", "layer": "l", "condition": "c", "area": "a"}

        def case(hidden=(), user_data=None, expected=True):
            data = {
                "pageUid": "p",
                "layerUid": "l",
                "conditionUid": "c",
                "areaUid": "a",
                "usesPage3dVisibility": True,
            }
            data.update(user_data or {})
            return {"hidden": list(hidden), "userData": data, "expected": expected}

        cases = [
            case(),
            case(hidden=["layer"], expected=False),
            case(hidden=["condition"], expected=False),
            case(hidden=["area"], expected=False),
            case(hidden=["page"], expected=False),
            # 2D overlays opt out of the per-page 3D visibility switch.
            case(hidden=["page"], user_data={"usesPage3dVisibility": False}),
            case(user_data={"baseVisible": False}, expected=False),
            case(user_data={"baseVisible": True}),
            # Blank uids are always visible even when the registry hides "".
            case(hidden=["layer"], user_data={"layerUid": ""}),
            case(hidden=["area"], user_data={"areaUid": ""}),
            # Unknown uids (not in a registry) are visible.
            case(user_data={"conditionUid": "unregistered"}),
        ]
        script = f"""
        const layerVisibility = new Map();
        const conditionVisibility = new Map();
        const areaVisibility = new Map();
        const page3dVisibility = new Map();
        {functions}
        const registries = {{
          page: page3dVisibility, layer: layerVisibility,
          condition: conditionVisibility, area: areaVisibility,
        }};
        const uids = {json.dumps(everything)};
        const cases = {json.dumps(cases)};
        const results = cases.map((entry) => {{
          for (const key of Object.keys(registries)) {{
            registries[key].clear();
            registries[key].set(uids[key], {{ visible: !entry.hidden.includes(key) }});
          }}
          return isObjectVisible({{ userData: entry.userData }});
        }});
        console.log(JSON.stringify(results));
        """
        results = json.loads(_run_node(script))
        self.assertEqual(results, [entry["expected"] for entry in cases])

    def test_only_visible_transparent_meshes_enter_the_weighted_pass(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        function = _extract_js_function(viewer_html, "getVisibleTransparentMeshes")
        script = f"""
        const transparentMeshes = [
          {{ name: "shown", visible: true }},
          {{ name: "hidden", visible: false }},
        ];
        {function}
        console.log(JSON.stringify(getVisibleTransparentMeshes().map((m) => m.name)));
        transparentMeshes[0].visible = false;
        console.log(JSON.stringify(getVisibleTransparentMeshes().length));
        """
        lines = _run_node(script).splitlines()
        self.assertEqual(json.loads(lines[0]), ["shown"])
        self.assertEqual(json.loads(lines[1]), 0)

    def test_transparency_weight_uses_native_clip_planes(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        function = _extract_js_function(viewer_html, "getNativeClipPlanes")
        script = f"""
        {function}
        console.log(JSON.stringify([
          getNativeClipPlanes({{ min: [0, 0, 0], max: [500, 20, 40] }}),
          getNativeClipPlanes({{ min: [0, 0, 0], max: [0.5, 0.2, 0.1] }}),
          getNativeClipPlanes({{ min: [0, 0, 0], max: [2000, 10, 10] }}),
          getNativeClipPlanes(null),
        ]));
        """
        planes = json.loads(_run_node(script))
        # Camera::configure_clip_planes: a size under 1 becomes 100;
        # near = max(0.1, size * 0.001), far = max(10000, size * 20).
        self.assertEqual(planes[0], {"near": 0.5, "far": 10000})
        self.assertEqual(planes[1], {"near": 0.1, "far": 10000})
        self.assertEqual(planes[2], {"near": 2, "far": 40000})
        self.assertEqual(planes[3], {"near": 0.1, "far": 10000})

    def test_camera_near_plane_follows_the_nearest_drawn_object(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        functions = "\n".join(
            _extract_js_function(viewer_html, name)
            for name in ("getNearestDrawnDistance", "updateCameraClipping")
        )
        script = f"""
        const THREE = {{ MathUtils: {{ degToRad: (degrees) => (degrees * Math.PI) / 180 }} }};
        const sceneClippingBounds = {{
          minNear: 0.13, radius: 1299, center: null, depthPadding: 65,
        }};
        let spanUpdates = 0;
        function updateEdgePixelSpan() {{ spanUpdates += 1; }}
        function getSceneDepthRange() {{ return null; }}
        let meshes = [];
        let hidden = [];
        const scene = {{
          traverse: (visit) => [...meshes, ...hidden].forEach(visit),
          traverseVisible: (visit) => meshes.forEach(visit),
        }};
        const camera = {{
          fov: 45, aspect: 1.6, near: 0.13, far: 3897,
          position: {{ distanceTo: () => 1258 }},
          updateProjectionMatrix() {{}},
        }};
        function slabAt(distance) {{
          const box = {{ isEmpty: () => false, distanceToPoint: () => distance }};
          return {{
            isMesh: true,
            geometry: {{ boundingBox: {{ clone: () => ({{ applyMatrix4: () => box }}) }} }},
            matrixWorld: {{ clone: () => ({{ equals: () => true }}) }},
            userData: {{}},
          }};
        }}
        {functions}
        const planes = [];
        meshes = [slabAt(1500), slabAt(1000), {{ isMesh: false }}];
        hidden = [slabAt(10)];
        updateCameraClipping(true);
        updateCameraClipping(true);
        planes.push([camera.near, camera.far]);
        camera.aspect = 6;
        updateCameraClipping(true);
        planes.push([camera.near, camera.far]);
        meshes = [slabAt(0)];
        updateCameraClipping(true);
        planes.push([camera.near, camera.far]);
        meshes = [];
        updateCameraClipping(true);
        planes.push([camera.near, camera.far]);
        console.log(JSON.stringify(planes));
        console.log(spanUpdates);
        """
        output = _run_node(script).splitlines()
        planes = json.loads(output[0])
        self.assertEqual(int(output[1]), 5)
        near, far = planes[0]
        self.assertEqual(near, 500)
        depth_step = 1258**2 * (far - near) / (far * near * 2**24)
        self.assertLess(depth_step, 0.001)
        half_diagonal = math.atan(math.tan(math.radians(22.5)) * math.hypot(1, 6))
        self.assertGreater(planes[1][0], 0.13)
        self.assertLess(planes[1][0], 1000 * math.cos(half_diagonal))
        self.assertEqual(planes[2][0], 0.13)
        self.assertEqual(planes[3][0], 0.13)

    def test_edge_lines_move_toward_the_eye_by_at_most_half_an_inch(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        glsl = _edge_depth_pull_glsl(viewer_html)
        pull_function = (
            glsl.replace("uniform float edgePixelSpan;", "")
            .replace("const float", "const")
            .replace(
                "float edgeDepthPullScale(float eyeDepth, float pixelSpan)",
                "function edgeDepthPullScale(eyeDepth, pixelSpan)",
            )
            .replace("float pull", "const pull")
            .replace("min(", "Math.min(")
        )
        rewrite = "\n".join(
            _extract_js_function(viewer_html, name)
            for name in ("withEdgeDepthPull", "updateEdgePixelSpan")
        )
        script = f"""
        const EDGE_DEPTH_PULL_GLSL = `{glsl}`;
        const edgePixelSpanUniform = {{ value: 0 }};
        const THREE = {{
          Vector2: class {{}},
          MathUtils: {{ degToRad: (degrees) => (degrees * Math.PI) / 180 }},
        }};
        const camera = {{ fov: 45 }};
        const renderer = {{ getDrawingBufferSize: (target) => Object.assign(target, {{ y: 800 }}) }};
        updateEdgePixelSpan();
        const drawnSpan = edgePixelSpanUniform.value;
        {rewrite}
        {pull_function}
        const material = withEdgeDepthPull({{}});
        const shader = {{
          uniforms: {{}},
          vertexShader:
            "void main() {{\\n#include <project_vertex>\\n#include <clipping_planes_vertex>\\n}}",
        }};
        material.onBeforeCompile(shader);
        const span = (2 * Math.tan(Math.PI / 8)) / 800;
        const pulls = [-1, 0, 10, 100, 862.6, 3354, 28844].map(
          (eye) => eye - eye * edgeDepthPullScale(eye, span),
        );
        console.log(JSON.stringify({{
          shared: shader.uniforms.edgePixelSpan === edgePixelSpanUniform,
          shader: shader.vertexShader,
          pulls: pulls,
          span: span,
          drawnSpan: drawnSpan,
        }}));
        """
        result = json.loads(_run_node(script))
        self.assertAlmostEqual(result["drawnSpan"], result["span"], places=12)
        self.assertTrue(result["shared"])
        self.assertTrue(result["shader"].startswith(glsl + "void main() {"))
        self.assertTrue(
            result["shader"].endswith(
                "#include <clipping_planes_vertex>\n\tgl_Position = projectionMatrix"
                " * vec4(mvPosition.xyz * edgeDepthPullScale(-mvPosition.z,"
                " edgePixelSpan), 1.0);\n}"
            )
        )
        expected = [0, 0] + [
            min(result["span"] * eye, 0.5) for eye in (10, 100, 862.6, 3354, 28844)
        ]
        for pull, want in zip(result["pulls"], expected, strict=True):
            self.assertAlmostEqual(pull, want, places=9)

    def test_show_all_and_hide_all_change_only_the_shown_group(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        functions = "\n".join(
            _extract_js_function(viewer_html, name)
            for name in ("setRegistryVisible", "getVisibilityGroupRegistry")
        )
        script = f"""
        const layerVisibility = new Map([["l", {{ visible: true }}]]);
        const conditionVisibility = new Map([
          ["c1", {{ visible: true }}],
          ["c2", {{ visible: false }}],
        ]);
        const areaVisibility = new Map([["a", {{ visible: true }}]]);
        let applied = 0;
        function applyObjectVisibility() {{ applied += 1; }}
        {functions}
        setRegistryVisible(getVisibilityGroupRegistry("condition"), false);
        const afterHide = [layerVisibility, conditionVisibility, areaVisibility]
          .map((registry) => Array.from(registry.values()).map((entry) => entry.visible));
        setRegistryVisible(getVisibilityGroupRegistry("condition"), true);
        const afterShow = Array.from(conditionVisibility.values()).map((e) => e.visible);
        console.log(JSON.stringify({{ afterHide, afterShow, applied }}));
        """
        outcome = json.loads(_run_node(script))
        self.assertEqual(outcome["afterHide"], [[True], [False, False], [True]])
        self.assertEqual(outcome["afterShow"], [True, True])
        self.assertEqual(outcome["applied"], 2)

    def _cube(self, low, high, offset=0):
        (x0, y0, z0), (x1, y1, z1) = low, high
        vertices = [
            x0,
            y0,
            z0,
            x1,
            y0,
            z0,
            x1,
            y1,
            z0,
            x0,
            y1,
            z0,
            x0,
            y0,
            z1,
            x1,
            y0,
            z1,
            x1,
            y1,
            z1,
            x0,
            y1,
            z1,
        ]
        faces = [
            0,
            1,
            2,
            0,
            2,
            3,
            4,
            6,
            5,
            4,
            7,
            6,
            0,
            4,
            5,
            0,
            5,
            1,
            1,
            5,
            6,
            1,
            6,
            2,
            2,
            6,
            7,
            2,
            7,
            3,
            3,
            7,
            4,
            3,
            4,
            0,
        ]
        return vertices, [index + offset for index in faces]

    def _section_functions(self, viewer_html):
        return "\n".join(
            _extract_js_function(viewer_html, name)
            for name in (
                "ringArea",
                "ringContains",
                "sliceMeshLoops",
                "nestSectionLoops",
            )
        )

    def test_section_slice_of_a_closed_box_is_one_filled_loop(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        vertices, index = self._cube((0, 0, 0), (4, 2, 6))
        script = f"""
        {self._section_functions(viewer_html)}
        const positions = {json.dumps(vertices)};
        const index = {json.dumps(index)};
        const z = sliceMeshLoops(positions, index, 2, 3.0);
        const x = sliceMeshLoops(positions, index, 0, 1.5);
        const above = sliceMeshLoops(positions, index, 2, 9.0);
        console.log(JSON.stringify({{
          zLoops: z.length, zArea: Math.abs(ringArea(z[0])),
          xLoops: x.length, xArea: Math.abs(ringArea(x[0])),
          above: above.length,
          zU: z[0].map((p) => p[0]).sort((a, b) => a - b),
        }}));
        """
        result = json.loads(_run_node(script))
        # Cut across z: the loop spans x (u) by y (v) = 4 x 2; across x: z by y = 6 x 2.
        self.assertEqual(result["zLoops"], 1)
        self.assertAlmostEqual(result["zArea"], 8.0)
        self.assertEqual(result["xLoops"], 1)
        self.assertAlmostEqual(result["xArea"], 12.0)
        self.assertEqual(result["above"], 0)
        self.assertEqual(result["zU"][0], 0)
        self.assertEqual(result["zU"][-1], 4)

    def test_section_loops_inside_others_become_holes_and_open_meshes_are_skipped(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        outer_vertices, outer_index = self._cube((0, 0, 0), (10, 10, 10))
        inner_vertices, inner_index = self._cube((3, 3, 0), (7, 7, 10), offset=8)
        script = f"""
        {self._section_functions(viewer_html)}
        const positions = {json.dumps(outer_vertices + inner_vertices)};
        const index = {json.dumps(outer_index + inner_index)};
        const polygons = nestSectionLoops(sliceMeshLoops(positions, index, 2, 5.0));
        const open = sliceMeshLoops([0, 0, 0, 1, 0, 2, 0, 1, 2], [0, 1, 2], 2, 1.0);
        console.log(JSON.stringify({{
          polygons: polygons.length,
          holes: polygons.map((polygon) => polygon.holes.length),
          outerArea: Math.abs(ringArea(polygons[0].outer)),
          holeArea: Math.abs(ringArea(polygons[0].holes[0])),
          open: open.length,
        }}));
        """
        result = json.loads(_run_node(script))
        self.assertEqual(result["polygons"], 1)
        self.assertEqual(result["holes"], [1])
        self.assertAlmostEqual(result["outerArea"], 100.0)
        self.assertAlmostEqual(result["holeArea"], 16.0)
        self.assertEqual(result["open"], 0)

    def test_section_cut_positions_use_native_axes_and_feet(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        functions = "\n".join(
            _extract_js_function(viewer_html, name)
            for name in (
                "getSectionCutExtent",
                "getSectionCutPosition",
                "formatSectionCutValue",
            )
        )
        script = f"""
        const MODEL_UNITS_PER_FOOT = 12.0;
        {functions}
        // Y-up bounds: x -120..0, z -2418..-78 (native y 78..2418).
        const bounds = {{ min: [-120, 0, -2418], max: [0, 332, -78] }};
        const sectionCuts = {{
          northSouth: {{ fraction: 0.25, extent: getSectionCutExtent(bounds, "northSouth") }},
          eastWest: {{ fraction: 1, extent: getSectionCutExtent(bounds, "eastWest") }},
        }};
        console.log(JSON.stringify({{
          nsExtent: sectionCuts.northSouth.extent,
          ewExtent: sectionCuts.eastWest.extent,
          ns: getSectionCutPosition("northSouth"),
          ew: getSectionCutPosition("eastWest"),
          nsText: formatSectionCutValue("northSouth"),
          ewText: formatSectionCutValue("eastWest"),
          missing: getSectionCutExtent(null, "eastWest"),
        }}));
        """
        result = json.loads(_run_node(script))
        self.assertEqual(result["nsExtent"], [78, 2418])
        self.assertEqual(result["ewExtent"], [-120, 0])
        self.assertAlmostEqual(result["ns"], 78 + 0.25 * 2340)
        self.assertIsNone(result["ew"])
        self.assertEqual(result["nsText"], "48.8'")
        self.assertEqual(result["ewText"], "off")
        self.assertIsNone(result["missing"])

    def test_clearing_caps_disposes_every_material_once_even_after_fallback_rendering(
        self,
    ):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        function = _extract_js_function(viewer_html, "clearSectionCaps")
        script = f"""
        const disposed = [];
        const material = (name) => ({{ name, dispose: () => disposed.push(name) }});
        const accum = material("accum");
        const fallback = material("fallback");
        // The no-float-target path leaves the fallback material on the mesh.
        const cap = {{
          parent: null,
          geometry: {{ dispose() {{}} }},
          material: fallback,
          userData: {{
            accumMaterial: accum,
            revealageMaterial: material("revealage"),
            fallbackMaterial: fallback,
          }},
        }};
        const opaqueCap = {{
          parent: null,
          geometry: {{ dispose() {{}} }},
          material: material("opaque"),
          userData: {{}},
        }};
        const sectionCapObjects = [cap, opaqueCap];
        const visibilityObjects = [cap, opaqueCap];
        const transparentMeshes = [cap];
        {function}
        clearSectionCaps();
        console.log(JSON.stringify({{
          disposed: disposed.sort(),
          left: [sectionCapObjects.length, visibilityObjects.length, transparentMeshes.length],
        }}));
        """
        result = json.loads(_run_node(script))
        self.assertEqual(
            result["disposed"], ["accum", "fallback", "opaque", "revealage"]
        )
        self.assertEqual(result["left"], [0, 0, 0])


class EdgeDepthRuleTests(unittest.TestCase):
    def test_edge_depth_pull_glsl_matches_the_native_renderer(self):
        native = _NATIVE_RENDERER_SOURCE.read_text(encoding="utf-8")
        native_block = native.split("#ifdef EDGE_DEPTH_PULL", 1)[1].split("#endif", 1)[
            0
        ]
        export_block = _edge_depth_pull_glsl(_generate_html(_MINIMAL_SCENE, "Viewer"))
        self.assertEqual(_glsl_lines(export_block), _glsl_lines(native_block))

    def test_fills_carry_no_depth_offset_and_every_edge_line_is_pulled(self):
        viewer_html = _generate_html(_MINIMAL_SCENE, "Viewer")
        native = _NATIVE_RENDERER_SOURCE.read_text(encoding="utf-8")
        self.assertNotIn("polygonOffset", viewer_html)
        self.assertNotIn("glPolygonOffset", native)
        materials = viewer_html.count("new THREE.LineBasicMaterial(")
        self.assertGreater(materials, 0)
        self.assertEqual(
            viewer_html.count("withEdgeDepthPull(new THREE.LineBasicMaterial("),
            materials,
        )


class HtmlExportBooleanRuleTests(unittest.TestCase):
    def test_negative_of_another_condition_type_does_not_cut_the_positive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.html"
            self.assertEqual(
                export_html(other_type_negative_takeoffs(), path), str(path)
            )
            self.assertEqual(html_x_spans(path), {"positive": POSITIVE_SPAN})

    def test_negative_cuts_the_positive_of_the_same_condition_type(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.html"
            self.assertEqual(
                export_html(same_type_negative_takeoffs(), path), str(path)
            )
            self.assertEqual(html_x_spans(path), {"positive": SAME_TYPE_CUT_SPAN})

    def test_fully_consumed_positive_is_dropped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.html"
            self.assertEqual(export_html(consumed_positive_takeoffs(), path), str(path))
            self.assertEqual(html_x_spans(path), {"survivor": SURVIVOR_SPAN})

    def test_negative_only_export_fails_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.html"
            self.assertIsNone(export_html(negative_only_takeoffs(), path))
            self.assertEqual(sorted(Path(directory).iterdir()), [])
