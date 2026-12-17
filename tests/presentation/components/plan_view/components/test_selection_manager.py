import math
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtCore
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QHelpEvent,
    QPainterPath,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
)
from shiboken6 import delete

from ost_visualizer.application.dtos.hotlink_dto import HotlinkDto
from ost_visualizer.domain.entities.annotation import (
    ANNOTATION_TYPE_POLYGON,
    BidAnnotation,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.components.plan_view.components import (
    selection_manager as selection_manager_module,
)
from ost_visualizer.presentation.components.plan_view.components.geometry_utils import (
    cursor_for_direction,
    resize_cursor_for_edge,
)
from ost_visualizer.presentation.components.plan_view.components.graphics_items import (
    ClippedTextGraphicsItem,
)
from ost_visualizer.presentation.components.plan_view.components.input_handler import (
    InputHandlerMixin,
)
from ost_visualizer.presentation.components.plan_view.components.selection_manager import (
    SelectionManagerMixin,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.modes.cursor import (
    CURSOR_MODE_PLACE,
    CURSOR_MODE_SELECT,
)
from ost_visualizer.presentation.scene.plan_view_z_order import (
    PAPER_HIGHLIGHT_Z,
    TAKEOFF_BODY_Z,
)
from tests.presentation.components.plan_view.components.interaction_support import (
    AREA_CP_HOLE_ORIGINAL_POSITION as _interaction_support_AREA_CP_HOLE_ORIGINAL_POSITION,
    AREA_CP_ORIGINAL_POSITION as _interaction_support_AREA_CP_ORIGINAL_POSITION,
    FakeCursorViewport as _interaction_support_FakeCursorViewport,
    FakeItem as _interaction_support_FakeItem,
    FakeMouseEvent as _interaction_support_FakeMouseEvent,
    FakeSceneBuilder as _interaction_support_FakeSceneBuilder,
    FakeSignal as _interaction_support_FakeSignal,
    InputHandlerHarness as _interaction_support_InputHandlerHarness,
    _app as _interaction_support__app,
    _FakeSignal as _interaction_support__FakeSignal,
)
from tests.presentation.components.plan_view.overlay_support import (
    FakeAnnotationRenderer,
    FakeColorService,
    FakeLinearGeometry,
    FakeLoadCoordinator,
    FakeRenderingService,
    FakeTakeoffRenderer,
)
from tests.presentation.visualization.exporters.oval_support import (
    _rotated_oval_position as _oval_support__rotated_oval_position,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class FakeCoordinateSystem:
    def update_page_info(self, _page_info):
        pass

    def transform_vertices_to_2d(self, values):
        return list(values)

    def transform_to_2d(self, x, y):
        return x, y

    def pdf_points_to_screen_pixels(self, value):
        return value

    def ost_to_screen_pixels(self, value):
        return value


class _SelectionHarness(SelectionManagerMixin):
    def __init__(self, scene, takeoffs, annotations, conditions):
        self._scene = scene
        self._current_takeoffs = takeoffs
        self._current_annotations = annotations
        self._current_conditions = conditions
        self._hidden_layer_uids = set()
        self._annotation_only_selection = False
        self._uid_to_items = {}
        self._pending_mutation_uids = set()

    def transform(self):
        return SimpleNamespace(m11=lambda: 1.0)


class SelectionManagerZOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_hidden_layer_linear_annotation_is_not_geometrically_selectable(self):
        annotation = BidAnnotation(
            uid="line-1",
            annotation_type="line",
            page_uid="page-1",
            layer_uid="hidden",
            position=[0.0, 0.0, 100.0, 0.0],
        )
        selection = _SelectionHarness(
            QGraphicsScene(),
            takeoffs={},
            annotations={"line-1": annotation},
            conditions={},
        )
        selection._hidden_layer_uids = {"hidden"}

        def get_coordinate_system():
            return FakeCoordinateSystem()

        selection._scene_builder = SimpleNamespace(
            get_coordinate_system=get_coordinate_system
        )
        selection._current_page_transform = lambda: None
        self.assertIsNone(selection.find_linear_annotation_near(QPointF(50.0, 0.0)))
        selection._hidden_layer_uids = {"other"}
        self.assertEqual(
            selection.find_linear_annotation_near(QPointF(50.0, 0.0)), "line-1"
        )

    def test_hidden_layer_text_annotation_is_not_hit_testable(self):
        annotation = BidAnnotation(
            uid="text-1",
            annotation_type="text",
            page_uid="page-1",
            layer_uid="hidden",
            position=[0.0, 0.0, 100.0, 30.0],
            properties={"Text": "Hidden note"},
        )
        scene = QGraphicsScene()
        item = QGraphicsTextItem("Hidden note")
        item.setData(0, annotation.uid)
        scene.addItem(item)
        selection = _SelectionHarness(
            scene,
            takeoffs={},
            annotations={annotation.uid: annotation},
            conditions={},
        )
        selection._hidden_layer_uids = {"hidden"}
        selection._uid_to_items = {annotation.uid: [item]}
        self.assertIsNone(selection.find_text_annotation_at(QPointF(1.0, 1.0)))
        selection._hidden_layer_uids = {"other"}
        self.assertEqual(
            selection.find_text_annotation_at(QPointF(1.0, 1.0)), annotation.uid
        )

    def test_hidden_layer_hotlink_annotation_is_not_hit_testable(self):
        annotation = BidAnnotation(
            uid="hotlink-1",
            annotation_type="hotlink",
            page_uid="page-1",
            layer_uid="hidden",
            position=[10.0, 10.0, 5.0],
        )
        scene = QGraphicsScene()
        item = QGraphicsRectItem(5.0, 5.0, 10.0, 10.0)
        item.setData(0, annotation.uid)
        scene.addItem(item)
        link = HotlinkDto(
            uid=annotation.uid,
            bid_page_uid="page-1",
            target_view_uid="view-1",
            center_x=10.0,
            center_y=10.0,
            radius=5.0,
        )
        selection = _SelectionHarness(
            scene,
            takeoffs={},
            annotations={annotation.uid: annotation},
            conditions={},
        )
        selection._hidden_layer_uids = {"hidden"}
        selection._hotlink_items = [(item, link)]
        self.assertIsNone(selection.find_hotlink_at(QPointF(10.0, 10.0)))
        selection._hidden_layer_uids = {"other"}
        self.assertIs(selection.find_hotlink_at(QPointF(10.0, 10.0)), link)

    def test_annotation_hit_order_still_prefers_lowered_highlight_over_takeoff(self):
        scene = QGraphicsScene()
        takeoff_item = QGraphicsRectItem(QRectF(0.0, 0.0, 20.0, 20.0))
        takeoff_item.setData(0, "t1")
        takeoff_item.setZValue(TAKEOFF_BODY_Z)
        scene.addItem(takeoff_item)
        highlight_item = QGraphicsRectItem(QRectF(0.0, 0.0, 20.0, 20.0))
        highlight_item.setData(0, "h1")
        highlight_item.setZValue(PAPER_HIGHLIGHT_Z)
        scene.addItem(highlight_item)
        harness = _SelectionHarness(
            scene=scene,
            takeoffs={"t1": Takeoff(uid="t1", condition_uid="c1")},
            annotations={
                "h1": BidAnnotation(
                    uid="h1",
                    annotation_type="highlight",
                    page_uid="p1",
                    position=[0.0, 0.0, 20.0, 20.0],
                )
            },
            conditions={"c1": Condition(uid="c1", condition_type=Condition.TYPE_AREA)},
        )
        self.assertEqual(harness.find_takeoffs_at(QPointF(10.0, 10.0)), ["h1", "t1"])
        self.assertEqual(harness.find_takeoff_at(QPointF(10.0, 10.0)), "h1")

    def test_find_takeoffs_at_excludes_hidden_layer_and_pending_items(self):
        scene = QGraphicsScene()
        takeoffs = {}
        for z_value, uid, condition_uid in (
            (0.5, "visible", "c-visible"),
            (0.6, "hidden", "c-hidden"),
            (0.7, "pending", "c-visible"),
        ):
            item = QGraphicsRectItem(QRectF(0.0, 0.0, 20.0, 20.0))
            item.setData(0, uid)
            item.setZValue(z_value)
            scene.addItem(item)
            takeoffs[uid] = Takeoff(uid=uid, condition_uid=condition_uid)
        harness = _SelectionHarness(
            scene=scene,
            takeoffs=takeoffs,
            annotations={},
            conditions={
                "c-visible": Condition(
                    uid="c-visible",
                    condition_type=Condition.TYPE_AREA,
                    layer_visible=True,
                ),
                "c-hidden": Condition(
                    uid="c-hidden",
                    condition_type=Condition.TYPE_AREA,
                    layer_visible=False,
                ),
            },
        )
        harness._pending_mutation_uids = {"pending"}
        self.assertEqual(harness.find_takeoffs_at(QPointF(10.0, 10.0)), ["visible"])


class OvalSelectionHandleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_selection_handles_use_the_same_canonical_rotated_geometry(self):
        annotation = BidAnnotation(
            uid="oval",
            annotation_type="oval",
            position=_oval_support__rotated_oval_position(
                200.0, 150.0, 120.0, 40.0, 30.0
            ),
        )
        actual = SelectionManagerMixin._get_ann_corners_ost(annotation)
        angle = math.radians(30.0)
        expected = []
        for dx, dy in ((-60.0, -20.0), (60.0, -20.0), (60.0, 20.0), (-60.0, 20.0)):
            expected.extend(
                [
                    200.0 + dx * math.cos(angle) - dy * math.sin(angle),
                    150.0 + dx * math.sin(angle) + dy * math.cos(angle),
                ]
            )
        self.assertEqual(len(actual), len(expected))
        for actual_value, expected_value in zip(actual, expected, strict=False):
            self.assertAlmostEqual(actual_value, expected_value)


class CtrlDragTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _interaction_support__app()

    def _make_view(self, selected_uids=None):
        view = _interaction_support_InputHandlerHarness()
        view._scene_builder = _interaction_support_FakeSceneBuilder()
        view._current_bid_ref = None
        view._current_page = None
        view._cursor_mode = "select"
        view._selection_enabled = True
        view._ctrl_held = False
        view._use_full_window_crosshairs = False
        view._zoom_press_ctrl = False
        view._select_band_origin = None
        view._select_band_active = False
        view._select_band_dragged = False
        view._press_changed_selection = False
        view._rotation_drag_active = False
        view._rotate_cursor = Qt.CursorShape.CrossCursor
        view._rotate_handle_item = None
        view._panning = False
        view._right_pan_active = False
        view._point_annotation_release_pending = False
        view._last_pan_point = None
        view._drag_plan_item_uid = None
        view._drag_handle_index = -2
        view._drag_orig_position = []
        view._drag_handle_corner_count = 0
        view._drag_item_orig_positions = {}
        view._drag_item_orig_paths = {}
        view._drag_item_orig_text_states = {}
        view._drag_uid_orig_items = {}
        view._drag_multi_orig_positions = {}
        view._drag_last_valid_new_pos = []
        view._keyboard_move_dirty = False
        view._selected_uids = set({"t1"} if selected_uids is None else selected_uids)
        view.plan_item_selection_changed = _interaction_support__FakeSignal()
        view.takeoff_selection_changed = _interaction_support__FakeSignal()
        view._handle_infos = []
        view._selection_items = []
        view._current_takeoffs = {
            "t1": Takeoff(
                uid="t1",
                position=[0.0, 0.0, 10.0, 0.0],
                condition_uid="c",
            ),
            "t2": Takeoff(
                uid="t2",
                position=[20.0, 0.0, 30.0, 0.0],
                condition_uid="c",
            ),
        }
        view._current_annotations = {}
        view._hotlink_items = []
        view._current_conditions = {}
        view._scene = None
        view._uid_to_items = {
            "t1": [_interaction_support_FakeItem(1.0, 2.0)],
            "t2": [_interaction_support_FakeItem(3.0, 4.0)],
        }
        view._takeoff_items = []
        view.mapToScene = lambda _point: QtCore.QPointF(10.0, 10.0)
        view.mapFromScene = lambda point: QtCore.QPoint(int(point.x()), int(point.y()))
        view.find_takeoff_at = lambda _scene_pos: "t1"
        view.find_takeoffs_at = lambda _scene_pos: ["t1"]
        view._flush_dirty_positions = lambda: None
        view.update_selection_visuals = lambda *args, **_call_options: None
        view._rubber_band_origin = None
        view._rubber_band = None
        view._update_cursor = lambda *args, **_call_options: None
        view._snap_increments = 1.0
        view._position_before_edit = {}
        view._dirty_positions = {}
        view._dirty_ann_positions = {}
        view.ost_to_scene_delta = lambda dx, dy: (dx, dy)
        return view

    def _make_area_control_point_view(self, selected_uids=None, include_hole=False):
        view = self._make_view(set() if selected_uids is None else selected_uids)
        view._scene = QGraphicsScene()
        view._scene_builder = _interaction_support_FakeSceneBuilder()
        view._annotation_only_selection = False
        view._hidden_layer_uids = set()
        view._current_page = None
        view._current_conditions = self._area_control_point_conditions()
        view._current_takeoffs = self._area_control_point_takeoffs(include_hole)
        view._uid_to_items = self._add_area_control_point_items(
            view._scene, include_hole
        )
        self._install_area_control_point_mapping(view)
        self._install_area_control_point_edit_state(view)
        self._install_area_control_point_flush(view)
        self._install_area_control_point_context_menu(view)
        return view

    @staticmethod
    def _area_control_point_conditions():
        return {
            "area": Condition(
                uid="area",
                condition_type=Condition.TYPE_AREA,
                layer_visible=True,
            ),
            "linear": Condition(
                uid="linear",
                condition_type=Condition.TYPE_LINEAR,
                layer_visible=True,
            ),
        }

    @staticmethod
    def _area_control_point_takeoffs(include_hole):
        takeoffs = {
            "area1": Takeoff(
                uid="area1",
                condition_uid="area",
                page_uid="page-1",
                position=list(_interaction_support_AREA_CP_ORIGINAL_POSITION),
            ),
            "linear1": Takeoff(
                uid="linear1",
                condition_uid="linear",
                page_uid="page-1",
                position=[200.0, 0.0, 300.0, 0.0],
            ),
        }
        if include_hole:
            takeoffs["hole1"] = Takeoff(
                uid="hole1",
                condition_uid="area",
                page_uid="page-1",
                parent_uid="area1",
                position=list(_interaction_support_AREA_CP_HOLE_ORIGINAL_POSITION),
            )
        return takeoffs

    @staticmethod
    def _area_control_point_path_item(uid, points, z_value, *, closed):
        path = QPainterPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        if closed:
            path.closeSubpath()
        item = QGraphicsPathItem(path)
        item.setData(0, uid)
        item.setZValue(z_value)
        return item

    def _add_area_control_point_items(self, scene, include_hole):
        area_item = self._area_control_point_path_item(
            "area1",
            [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)],
            0.5,
            closed=True,
        )
        items_by_uid = {"area1": [area_item]}
        if include_hole:
            hole_item = self._area_control_point_path_item(
                "hole1",
                [(20.0, 20.0), (40.0, 20.0), (40.0, 40.0), (20.0, 40.0)],
                0.6,
                closed=True,
            )
            scene.addItem(hole_item)
            items_by_uid["hole1"] = [hole_item]
        linear_item = self._area_control_point_path_item(
            "linear1",
            [(200.0, 0.0), (300.0, 0.0)],
            0.5,
            closed=False,
        )
        scene.addItem(area_item)
        scene.addItem(linear_item)
        items_by_uid["linear1"] = [linear_item]
        return items_by_uid

    @staticmethod
    def _install_area_control_point_mapping(view):
        view._current_annotations = {}
        view._hotlink_items = []
        view._current_page_transform = lambda: None
        view._pt_to_scene = lambda x, y: QtCore.QPointF(float(x), float(y))

        def call_QPointF(point):
            return QtCore.QPointF(point)

        view._scene_pos_to_ost = call_QPointF

        def call_QTransform():
            return QTransform()

        view.transform = call_QTransform

        def QPointF_2(point):
            return QtCore.QPointF(point)

        view.mapToScene = QPointF_2
        view.mapFromScene = lambda point: QtCore.QPoint(int(point.x()), int(point.y()))
        del view.find_takeoff_at
        del view.find_takeoffs_at

    @staticmethod
    def _install_area_control_point_edit_state(view):
        view._position_before_edit = {}
        view._dirty_positions = {}
        view._dirty_ann_positions = {}
        view._ann_db_uid_map = {}
        view._refreshing_overlays = False
        view.positions_flushed = _interaction_support_FakeSignal()
        view.rebuild_count = 0
        view.selection_update_count = 0
        view.snap_invalidations = 0

        def rebuild_current_overlays_from_model():
            view.rebuild_count += 1

        def update_selection_visuals(*_args, **_options):
            view.selection_update_count += 1

        def invalidate_snap_index():
            view.snap_invalidations += 1

        view._rebuild_current_overlays_from_model = rebuild_current_overlays_from_model
        view.update_selection_visuals = update_selection_visuals
        view._invalidate_snap_index = invalidate_snap_index

    @staticmethod
    def _install_area_control_point_flush(view):
        def flush_dirty_positions():
            if view._refreshing_overlays:
                return
            if not view._dirty_positions and not view._dirty_ann_positions:
                return
            if view._dirty_positions:
                view._invalidate_snap_index()
            dirty = dict(view._dirty_positions)
            ann_dirty = dict(view._dirty_ann_positions)
            prev = dict(view._position_before_edit)
            view._dirty_positions.clear()
            view._dirty_ann_positions.clear()
            view._position_before_edit.clear()
            takeoff_changes = [
                (uid, prev.get(uid, []), pos) for uid, pos in dirty.items()
            ]
            ann_changes = [
                (view._ann_db_uid_map.get(uid, uid), ann_type, prev.get(uid, []), pos)
                for uid, (ann_type, pos) in ann_dirty.items()
            ]
            view.positions_flushed.emit(takeoff_changes, ann_changes)

        view._flush_dirty_positions = flush_dirty_positions

    @staticmethod
    def _install_area_control_point_context_menu(view):
        view._add_common_context_submenus = lambda _menu: (0, None, None)
        view._add_context_clipboard_actions = lambda _menu: None
        view._add_context_page_actions = lambda _menu, **_options: None
        view._context_menu_command_trigger = None
        view._context_menu_action_state = lambda _key: {"enabled": True}
        view._suppress_next_context_menu = False
        view.reset_ctrl_held = lambda: None

    def test_area_control_point_target_returns_edge_near_boundary(self):
        view = self._make_area_control_point_view()
        target = view.polygon_control_point_target_at(QtCore.QPointF(50.0, 0.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (50.0, 0.0))

    def test_area_control_point_target_ignores_fill_click(self):
        view = self._make_area_control_point_view()
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 50.0))
        )

    def test_area_control_point_target_prefers_vertex_over_edge(self):
        view = self._make_area_control_point_view()
        target = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 0.0))
        self.assertEqual(target.kind, "vertex")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.vertex_index, 0)

    def test_area_control_point_target_ignores_non_area_takeoffs(self):
        view = self._make_area_control_point_view()
        # A curved linear takeoff stores six values, so only the Condition type
        # (not the vertex count) can keep it from being offered as a polygon.
        view._current_takeoffs["linear1"].position = [
            200.0,
            0.0,
            300.0,
            0.0,
            250.0,
            50.0,
        ]
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(250.0, 0.0))
        )
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(200.0, 0.0))
        )

    def test_area_control_point_target_wraps_to_closing_edge(self):
        view = self._make_area_control_point_view()
        target = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 50.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.edge_index, 3)
        self.assertEqual(target.insert_point, (0.0, 50.0))

    def test_area_control_point_target_vertex_and_edge_hit_boundaries(self):
        view = self._make_area_control_point_view()
        vertex = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 7.0))
        self.assertEqual(vertex.kind, "vertex")
        self.assertEqual(vertex.vertex_index, 0)
        edge = view.polygon_control_point_target_at(QtCore.QPointF(0.0, 9.0))
        self.assertEqual(edge.kind, "edge")
        self.assertEqual(edge.edge_index, 3)
        self.assertEqual(edge.insert_point, (0.0, 9.0))
        self.assertIsNotNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 7.0))
        )
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 9.0))
        )

    def test_area_control_point_hit_tolerance_shrinks_with_zoom(self):
        view = self._make_area_control_point_view()
        view.transform = lambda: QTransform.fromScale(2.0, 2.0)
        near = view.polygon_control_point_target_at(QtCore.QPointF(50.0, 3.0))
        self.assertEqual(near.kind, "edge")
        self.assertEqual(near.edge_index, 0)
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(50.0, 5.0))
        )

    def test_area_control_point_target_requires_selectable_area(self):
        click = QtCore.QPointF(50.0, 0.0)
        view = self._make_area_control_point_view()
        self.assertIsNotNone(view.polygon_control_point_target_at(click))
        view._selection_enabled = False
        self.assertIsNone(view.polygon_control_point_target_at(click))
        view = self._make_area_control_point_view()
        view._pending_mutation_uids = {"area1"}
        self.assertIsNone(view.polygon_control_point_target_at(click))
        view = self._make_area_control_point_view()
        view._current_conditions["area"].layer_visible = False
        self.assertIsNone(view.polygon_control_point_target_at(click))

    def test_polygon_annotation_control_point_target_excludes_rect_annotations(self):
        view = self._make_area_control_point_view()
        view._current_annotations = {
            "poly1": BidAnnotation(
                uid="poly1",
                annotation_type=ANNOTATION_TYPE_POLYGON,
                position=[300.0, 0.0, 400.0, 0.0, 400.0, 100.0],
            ),
            "rect1": BidAnnotation(
                uid="rect1",
                annotation_type="rect",
                position=[500.0, 0.0, 600.0, 0.0, 600.0, 100.0, 500.0, 100.0],
            ),
        }
        target = view.polygon_control_point_target_at(QtCore.QPointF(350.0, 0.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "poly1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (350.0, 0.0))
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(550.0, 0.0))
        )

    def test_area_control_point_target_supports_parent_with_child_holes(self):
        view = self._make_area_control_point_view(include_hole=True)
        target = view.polygon_control_point_target_at(QtCore.QPointF(50.0, 0.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "area1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (50.0, 0.0))

    def test_hole_control_point_target_returns_edge_near_boundary(self):
        view = self._make_area_control_point_view(include_hole=True)
        target = view.polygon_control_point_target_at(QtCore.QPointF(30.0, 20.0))
        self.assertEqual(target.kind, "edge")
        self.assertEqual(target.plan_item_uid, "hole1")
        self.assertEqual(target.edge_index, 0)
        self.assertEqual(target.insert_point, (30.0, 20.0))

    def test_hole_control_point_target_prefers_vertex_over_edge(self):
        view = self._make_area_control_point_view(include_hole=True)
        target = view.polygon_control_point_target_at(QtCore.QPointF(20.0, 20.0))
        self.assertEqual(target.kind, "vertex")
        self.assertEqual(target.plan_item_uid, "hole1")
        self.assertEqual(target.vertex_index, 0)

    def test_hole_control_point_target_ignores_fill_click(self):
        view = self._make_area_control_point_view(include_hole=True)
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(30.0, 30.0))
        )

    def test_hole_control_point_target_rejects_missing_parent(self):
        view = self._make_area_control_point_view(include_hole=True)
        click = QtCore.QPointF(30.0, 20.0)
        self.assertEqual(
            view.polygon_control_point_target_at(click).plan_item_uid, "hole1"
        )
        view._current_takeoffs["hole1"].parent_uid = "missing-parent"
        self.assertIsNone(view.polygon_control_point_target_at(click))

    def test_hole_control_point_target_rejects_non_area_parent(self):
        view = self._make_area_control_point_view(include_hole=True)
        click = QtCore.QPointF(30.0, 20.0)
        view._current_takeoffs["hole1"].parent_uid = "linear1"
        self.assertIsNone(view.polygon_control_point_target_at(click))

    def test_hole_control_point_target_rejects_nested_hole_parent(self):
        view = self._make_area_control_point_view(include_hole=True)
        view._current_takeoffs["nested"] = Takeoff(
            uid="nested",
            condition_uid="area",
            page_uid="page-1",
            parent_uid="hole1",
            position=[28.0, 30.0, 32.0, 30.0, 30.0, 33.0],
        )
        self.assertIsNone(
            view.polygon_control_point_target_at(QtCore.QPointF(30.0, 30.0))
        )

    def _make_hotlink_view(self, *, selected: bool):
        view = self._make_view({"h1"} if selected else set())
        view.hotlink_clicked = _interaction_support_FakeSignal()
        view._current_takeoffs = {}
        view._current_annotations = {
            "h1": BidAnnotation(
                uid="h1",
                annotation_type="hotlink",
                position=[10.0, 10.0],
                properties={"BidPageViewUID": "view-1"},
            )
        }
        path = QPainterPath()
        path.addEllipse(QtCore.QPointF(10.0, 10.0), 5.0, 5.0)
        item = QGraphicsPathItem(path)
        item.setData(0, "h1")
        view._uid_to_items = {"h1": [item]}
        view._hotlink_items = [
            (
                item,
                HotlinkDto(
                    uid="h1",
                    bid_page_uid="page-1",
                    target_view_uid="view-1",
                    center_x=10.0,
                    center_y=10.0,
                    radius=5.0,
                ),
            )
        ]
        view.find_takeoff_at = lambda _scene_pos, cycle_from_uid=None: None
        view.find_takeoffs_at = lambda _scene_pos: []
        view.mapToScene = lambda _point: QtCore.QPointF(10.0, 10.0)
        return view

    def test_pending_hotlink_collision_uses_scene_key_for_hit_testing(self):
        view = self._make_hotlink_view(selected=False)
        item, hotlink = view._hotlink_items[0]
        hotlink.uid = "shared"
        item.setData(0, "shared_hotlink")
        view._uid_to_items = {"shared_hotlink": [item]}
        view._current_conditions = {
            "c": Condition(
                uid="c",
                condition_type=Condition.TYPE_COUNT,
                layer_visible=True,
            )
        }
        view._current_takeoffs = {
            "shared": Takeoff(uid="shared", condition_uid="c", position=[10.0, 10.0])
        }
        view._current_annotations = {
            "shared_hotlink": BidAnnotation(
                uid="shared",
                annotation_type="hotlink",
                position=[10.0, 10.0],
                properties={"BidPageViewUID": "view-1"},
            )
        }
        click = QtCore.QPointF(10.0, 10.0)
        self.assertIs(view.find_hotlink_at(click), hotlink)
        view._pending_mutation_uids = {"shared"}
        self.assertIs(view.find_hotlink_at(click), hotlink)
        view._pending_mutation_uids = {"shared_hotlink"}
        self.assertIsNone(view.find_hotlink_at(click))

    def test_hotlink_placement_release_skips_hotlink_hit_testing(self):
        view = self._make_hotlink_view(selected=False)
        view._cursor_mode = "annotation_place"
        view._annotation_place_type = "hotlink"
        view.annotation_place_release_consumed = True
        calls = []
        view.find_hotlink_at = lambda _scene_pos: calls.append("hit-test") or None
        release = _interaction_support_FakeMouseEvent(buttons=Qt.MouseButton.NoButton)
        view.mouseReleaseEvent(release)
        self.assertTrue(release.accepted)
        self.assertEqual(calls, [])
        self.assertEqual(view.hotlink_clicked.emitted, [])

    def test_hotlink_placement_press_does_not_fall_through_to_hit_testing(self):
        view = self._make_hotlink_view(selected=False)
        view._cursor_mode = "annotation_place"
        view._annotation_place_type = "hotlink"
        press_calls = []
        hit_test_calls = []

        def _place_press(event):
            press_calls.append(event.pos())
            event.accept()
            return True

        view.handle_annotation_place_press = _place_press
        view.find_hotlink_at = lambda _scene_pos: hit_test_calls.append("hit") or None
        press = _interaction_support_FakeMouseEvent()
        view.mousePressEvent(press)
        self.assertTrue(press.accepted)
        self.assertEqual(len(press_calls), 1)
        self.assertEqual(hit_test_calls, [])
        self.assertEqual(view.hotlink_clicked.emitted, [])

    def test_repeated_hotlink_placements_do_not_navigate_but_later_clicks_do(self):
        view = self._make_hotlink_view(selected=False)
        hit_test_calls = []

        def _place_press(event):
            event.accept()
            view.annotation_place_release_consumed = True
            return True

        view.handle_annotation_place_press = _place_press
        view.find_hotlink_at = lambda _scene_pos: hit_test_calls.append("hit") or "h1"
        for expected_clicks in (1, 2):
            view._cursor_mode = "annotation_place"
            view._annotation_place_type = "hotlink"
            calls_before_placement = len(hit_test_calls)
            view.mousePressEvent(_interaction_support_FakeMouseEvent())
            placement_release = _interaction_support_FakeMouseEvent(
                buttons=Qt.MouseButton.NoButton
            )
            view.mouseReleaseEvent(placement_release)
            self.assertTrue(placement_release.accepted)
            self.assertEqual(len(view.hotlink_clicked.emitted), expected_clicks - 1)
            self.assertEqual(len(hit_test_calls), calls_before_placement)
            view._cursor_mode = "select"
            calls_before_click = len(hit_test_calls)
            view.mousePressEvent(_interaction_support_FakeMouseEvent())
            view.mouseReleaseEvent(
                _interaction_support_FakeMouseEvent(buttons=Qt.MouseButton.NoButton)
            )
            self.assertEqual(view.hotlink_clicked.emitted, [("h1",)] * expected_clicks)
            self.assertGreater(len(hit_test_calls), calls_before_click)

    def test_programmatic_sql_selection_refreshes_cursor_without_mouse_move(self):
        # Authoritative SQL hydration may rebuild the selected item while keeping
        # the same UID, so the idempotent selection projection must also refresh.
        view = self._make_view({"t1"})
        view._annotation_only_selection = False
        view._current_conditions = {
            "c": Condition(
                uid="c",
                condition_type=Condition.TYPE_LINEAR,
                layer_visible=True,
            )
        }
        viewport = _interaction_support_FakeCursorViewport()
        view.viewport = lambda: viewport
        view._last_mouse_vp_pos = QtCore.QPoint(10, 10)
        view.find_selected_movable_at = lambda _scene_pos: (
            "t1" if "t1" in view._selected_uids else None
        )
        view._update_cursor = lambda vp_pos=None: InputHandlerMixin._update_cursor(
            view, vp_pos
        )
        self.assertIsNone(viewport.cursor)
        SelectionManagerMixin.set_selected_uids(view, {"t1"})
        self.assertEqual(view._selected_uids, {"t1"})
        self.assertEqual(viewport.cursor, Qt.CursorShape.SizeAllCursor)
        SelectionManagerMixin.clear_selection(view)
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(viewport.cursor, Qt.CursorShape.ArrowCursor)

    def test_a_selection_another_session_holds_shows_the_not_allowed_cursor(self):
        view = self._make_view({"t1"})
        viewport = _interaction_support_FakeCursorViewport()
        view.viewport = lambda: viewport
        view._last_mouse_vp_pos = QtCore.QPoint(10, 10)
        over_item = {"value": True}
        view.find_selected_movable_at = lambda _scene_pos: (
            "t1" if over_item["value"] else None
        )
        view._update_cursor = lambda vp_pos=None: InputHandlerMixin._update_cursor(
            view, vp_pos
        )
        SelectionManagerMixin.set_geometry_edit_refused(view, True)
        self.assertEqual(viewport.cursor, Qt.CursorShape.ForbiddenCursor)
        over_item["value"] = False
        view._update_cursor()
        self.assertEqual(viewport.cursor, Qt.CursorShape.ArrowCursor)
        over_item["value"] = True
        SelectionManagerMixin.set_geometry_edit_refused(view, False)
        self.assertEqual(viewport.cursor, Qt.CursorShape.SizeAllCursor)

    def _make_named_view_resize_view(self):
        view = _interaction_support_InputHandlerHarness()
        view._snap_increments = 0
        ann = BidAnnotation(
            uid="nv1",
            annotation_type="namedview",
            position=[100.0, 80.0, 10.0, 20.0, 100.0, 20.0, 10.0, 80.0, 0.0],
            color="#008000",
        )
        return view, ann

    def test_named_view_handles_use_normalized_edit_corner_order(self):
        _view, ann = self._make_named_view_resize_view()
        self.assertEqual(
            SelectionManagerMixin._get_ann_corners_ost(ann),
            [10.0, 20.0, 100.0, 20.0, 100.0, 80.0, 10.0, 80.0],
        )


class PlanViewInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def test_text_annotation_toolbar_hides_when_selection_clears(self):
        view = self._make_plan_view()
        _annotation, _item = self._add_text_annotation(view, text="Before")
        view._selected_uids = {"a1"}
        self.assertTrue(view._select_text_annotation_label("a1"))
        self.assertFalse(view._condition_text_toolbar.isHidden())
        view.clear_selection()
        self.assertIsNone(view._selected_text_item)
        self.assertIsNone(view._selected_text_annotation_uid)
        self.assertTrue(view._condition_text_toolbar.isHidden())
        view.cleanup()

    def test_deleted_text_target_clears_toolbar_and_keeps_remaining_selection(self):
        view = self._make_plan_view()
        annotation_1, item_1 = self._add_text_annotation(view, uid="a1", text="First")
        annotation_2, item_2 = self._add_text_annotation(view, uid="a2", text="Second")
        view._current_annotations = {"a1": annotation_1, "a2": annotation_2}
        view._uid_to_items = {"a1": [item_1], "a2": [item_2]}
        view._selected_uids = {"a1", "a2"}
        self.assertTrue(view._select_text_annotation_label("a1"))
        view._current_annotations.pop("a1")
        view._uid_to_items.pop("a1")
        view._scene.removeItem(item_1)
        view.update_selection_visuals()
        self.assertEqual(view.get_selected_uids(), ["a2"])
        self.assertIsNone(view._selected_text_item)
        self.assertIsNone(view._selected_text_annotation_uid)
        self.assertTrue(view._condition_text_toolbar.isHidden())
        view.cleanup()

    def test_deleting_unselected_annotation_keeps_valid_text_toolbar_target(self):
        view = self._make_plan_view()
        annotation_1, item_1 = self._add_text_annotation(view, uid="a1", text="First")
        annotation_2, item_2 = self._add_text_annotation(view, uid="a2", text="Second")
        view._current_annotations = {"a1": annotation_1, "a2": annotation_2}
        view._uid_to_items = {"a1": [item_1], "a2": [item_2]}
        view._selected_uids = {"a2"}
        self.assertTrue(view._select_text_annotation_label("a2"))
        view._current_annotations.pop("a1")
        view._uid_to_items.pop("a1")
        view._scene.removeItem(item_1)
        view.update_selection_visuals()
        self.assertEqual(view.get_selected_uids(), ["a2"])
        self.assertIs(view._selected_text_item, item_2)
        self.assertEqual(view._selected_text_annotation_uid, "a2")
        self.assertFalse(view._condition_text_toolbar.isHidden())
        view.cleanup()

    def test_text_annotation_selection_outline_uses_resize_box_bounds(self):
        view = self._make_plan_view()
        annotation = BidAnnotation(
            uid="a1",
            annotation_type="text",
            position=[500.0, 500.0, 300.0, 200.0],
            properties={"Text": "Before", "FontColor": 0, "FontSize": 12},
        )
        item = QGraphicsTextItem("Before")
        item.setData(0, "a1")
        item.setPos(20, 30)
        item.setTextWidth(80)
        view._scene.addItem(item)
        view._uid_to_items = {"a1": [item]}
        view._current_annotations = {"a1": annotation}
        view._selected_uids = {"a1"}
        view.update_selection_visuals(emit=False)
        outline = self._first_selection_outline(view)
        outline_rect = outline.polygon().boundingRect()
        self.assertEqual(outline.pen().style(), QtCore.Qt.PenStyle.DashLine)
        self.assertEqual(outline.pen().color(), QColor(128, 128, 128))
        self.assertEqual(outline_rect, QtCore.QRectF(350.0, 400.0, 300.0, 200.0))
        self.assertNotEqual(
            outline_rect, item.mapToScene(item.boundingRect()).boundingRect()
        )
        self.assertEqual(outline.data(0), "a1")
        self.assertEqual(len(view._selection_items), 9)
        self.assertEqual(len(view._handle_infos), 8)
        view.cleanup()

    def test_inline_text_annotation_edit_outline_uses_resize_box_bounds(self):
        view = self._make_plan_view()
        annotation = BidAnnotation(
            uid="a1",
            annotation_type="text",
            position=[100.0, 100.0, 80.0, 40.0],
            properties={"Text": "Before", "FontColor": 0, "FontSize": 12},
        )
        item = QGraphicsTextItem("Before")
        item.setData(0, "a1")
        item.setTextWidth(20)
        view._scene.addItem(item)
        view._uid_to_items = {"a1": [item]}
        view._current_annotations = {"a1": annotation}
        view._selection_enabled = True
        self.assertTrue(view._begin_text_annotation_edit("a1"))
        view._selected_uids = {"a1"}
        view.update_selection_visuals(emit=False)
        outline = self._first_selection_outline(view)
        self.assertEqual(outline.pen().style(), QtCore.Qt.PenStyle.DashLine)
        self.assertEqual(outline.pen().color(), QColor(128, 128, 128))
        self.assertEqual(
            outline.polygon().boundingRect(),
            QtCore.QRectF(60.0, 80.0, 80.0, 40.0),
        )
        self.assertNotEqual(
            outline.polygon().boundingRect(),
            item.mapToScene(item.boundingRect()).boundingRect(),
        )
        view.cleanup()

    def test_clipped_text_annotation_hitbox_excludes_hidden_overflow(self):
        view = self._make_plan_view()
        annotation = BidAnnotation(
            uid="a1",
            annotation_type="text",
            position=[100.0, 100.0, 80.0, 20.0],
            properties={"Text": "Before", "FontColor": 0, "FontSize": 12},
        )
        item = ClippedTextGraphicsItem(
            "Line 1\nLine 2\nLine 3",
            QtCore.QRectF(0.0, 0.0, 80.0, 20.0),
        )
        item.setData(0, "a1")
        item.setTextWidth(80.0)
        view._scene.addItem(item)
        view._uid_to_items = {"a1": [item]}
        view._current_annotations = {"a1": annotation}
        view._selection_enabled = True
        self.assertIn("a1", view.find_takeoffs_at(QtCore.QPointF(5.0, 5.0)))
        self.assertNotIn("a1", view.find_takeoffs_at(QtCore.QPointF(5.0, 40.0)))
        view.cleanup()

    def test_select_objects_in_current_area_uses_visible_takeoff_rules(self):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        view._current_conditions = {
            "visible-condition": Condition(
                uid="visible-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=True,
            ),
            "hidden-condition": Condition(
                uid="hidden-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=False,
            ),
        }
        view._current_takeoffs = {
            "visible-area": Takeoff(
                uid="visible-area",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            ),
            "hidden-area": Takeoff(
                uid="hidden-area",
                condition_uid="hidden-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[30.0, 0.0, 50.0, 0.0, 50.0, 20.0],
            ),
            "other-area": Takeoff(
                uid="other-area",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-2",
                position=[0.0, 30.0, 20.0, 30.0, 20.0, 50.0],
            ),
            "other-page": Takeoff(
                uid="other-page",
                condition_uid="visible-condition",
                page_uid="page-2",
                area_uid="area-1",
                position=[30.0, 30.0, 50.0, 30.0, 50.0, 50.0],
            ),
        }
        view._current_annotations = {}
        view._uid_to_items = {}
        view._selection_enabled = True
        view._cursor_mode = "select"
        for uid in view._current_takeoffs:
            item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
            item.setData(0, uid)
            view._scene.addItem(item)
            view._uid_to_items[uid] = [item]
        applied = []
        view.takeoff_selection_command_applied.connect(
            lambda uids: applied.append(list(uids))
        )
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, {"visible-area"})
        self.assertEqual(applied, [["visible-area"]])
        self.assertEqual(len(view._handle_infos), 6)
        view.cleanup()

    def test_select_objects_without_area_selects_all_visible_current_page_takeoffs(
        self,
    ):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        view._current_conditions = {
            "visible-condition": Condition(
                uid="visible-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=True,
            ),
            "hidden-condition": Condition(
                uid="hidden-condition",
                condition_type=Condition.TYPE_AREA,
                layer_visible=False,
            ),
        }
        view._current_takeoffs = {
            "area-1": Takeoff(
                uid="area-1",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            ),
            "area-2": Takeoff(
                uid="area-2",
                condition_uid="visible-condition",
                page_uid="page-1",
                area_uid="area-2",
                position=[0.0, 30.0, 20.0, 30.0, 20.0, 50.0],
            ),
            "hidden": Takeoff(
                uid="hidden",
                condition_uid="hidden-condition",
                page_uid="page-1",
                area_uid="area-1",
                position=[30.0, 0.0, 50.0, 0.0, 50.0, 20.0],
            ),
            "other-page": Takeoff(
                uid="other-page",
                condition_uid="visible-condition",
                page_uid="page-2",
                area_uid="area-1",
                position=[30.0, 30.0, 50.0, 30.0, 50.0, 50.0],
            ),
        }
        view._current_annotations = {}
        view._uid_to_items = {}
        view._selection_enabled = True
        view._cursor_mode = "select"
        for uid in view._current_takeoffs:
            item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
            item.setData(0, uid)
            view._scene.addItem(item)
            view._uid_to_items[uid] = [item]
        view.select_takeoffs_in_area(None)
        self.assertEqual(view._selected_uids, {"area-1", "area-2"})
        view.cleanup()

    def test_select_objects_in_area_is_ignored_when_selection_is_unavailable(self):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        condition = Condition(
            uid="area-condition",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        view._current_conditions = {condition.uid: condition}
        view._current_takeoffs = {
            "area-takeoff": Takeoff(
                uid="area-takeoff",
                condition_uid=condition.uid,
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            )
        }
        view._current_annotations = {}
        item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
        item.setData(0, "area-takeoff")
        view._scene.addItem(item)
        view._uid_to_items = {"area-takeoff": [item]}
        applied = []
        view.takeoff_selection_command_applied.connect(
            lambda uids: applied.append(list(uids))
        )
        view._selection_enabled = True
        view._cursor_mode = "pan"
        view.select_takeoffs_in_area("area-1")
        view._cursor_mode = "select"
        view._selection_enabled = False
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(applied, [])
        view._selection_enabled = True
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, {"area-takeoff"})
        self.assertEqual(applied, [["area-takeoff"]])
        view.cleanup()

    def test_select_objects_in_current_area_allows_reenabled_layer(self):
        view = self._make_plan_view()
        view._current_bid_page_uid = "page-1"
        condition = Condition(
            uid="area-condition",
            condition_type=Condition.TYPE_AREA,
            layer_visible=False,
        )
        view._current_conditions = {condition.uid: condition}
        view._current_takeoffs = {
            "area-takeoff": Takeoff(
                uid="area-takeoff",
                condition_uid=condition.uid,
                page_uid="page-1",
                area_uid="area-1",
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            )
        }
        view._current_annotations = {}
        item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
        item.setData(0, "area-takeoff")
        view._scene.addItem(item)
        view._uid_to_items = {"area-takeoff": [item]}
        view._selection_enabled = True
        view._cursor_mode = "select"
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, set())
        condition.layer_visible = True
        view.select_takeoffs_in_area("area-1")
        self.assertEqual(view._selected_uids, {"area-takeoff"})
        view.cleanup()

    def test_hidden_layer_prunes_existing_takeoff_selection(self):
        view = self._make_plan_view()
        condition = Condition(
            uid="area-condition",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        view._current_conditions = {condition.uid: condition}
        view._current_takeoffs = {
            "area": Takeoff(
                uid="area",
                condition_uid=condition.uid,
                position=[0.0, 0.0, 20.0, 0.0, 20.0, 20.0],
            )
        }
        view._current_annotations = {}
        item = QGraphicsRectItem(0.0, 0.0, 10.0, 10.0)
        item.setData(0, "area")
        view._scene.addItem(item)
        view._uid_to_items = {"area": [item]}
        emitted = []
        plan_emitted = []
        view.takeoff_selection_changed.connect(lambda uids: emitted.append(list(uids)))
        view.plan_item_selection_changed.connect(
            lambda uids: plan_emitted.append(list(uids))
        )
        view.set_selected_uids({"area"})
        self.assertEqual(view._selected_uids, {"area"})
        self.assertEqual(emitted[-1], ["area"])
        condition.layer_visible = False
        view.update_selection_visuals()
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(view._selection_items, [])
        self.assertEqual(emitted[-1], [])
        self.assertEqual(plan_emitted[-1], [])
        view.cleanup()

    def _add_text_annotation(
        self,
        view,
        *,
        uid="a1",
        text="Text",
        page_uid="",
        position=None,
        font_size=12,
    ):
        if position is None:
            position = [0.0, 0.0, 80.0, 24.0]
        annotation = BidAnnotation(
            uid=uid,
            annotation_type="text",
            page_uid=page_uid,
            position=list(position),
            properties={
                "Text": text,
                "FontName": "Arial",
                "FontColor": 0,
                "FontSize": font_size,
                "FontBold": False,
                "FontItalic": False,
                "FontUnderline": False,
                "TextAlign": 0,
            },
        )
        item = QGraphicsTextItem(text)
        item.setData(0, uid)
        item.setFont(QFont("Arial", font_size))
        item.setTextWidth(position[2])
        view._scene.addItem(item)
        view._uid_to_items = {uid: [item]}
        view._current_annotations = {uid: annotation}
        view._selection_enabled = True
        return annotation, item

    def _held_item_view(self, provider):
        view = self._make_plan_view()
        view.resize(300, 300)
        item = QGraphicsRectItem(0.0, 0.0, 40.0, 40.0)
        item.setData(0, "t1")
        view._scene.addItem(item)
        view._current_conditions = {
            "c": Condition(
                uid="c", condition_type=Condition.TYPE_LINEAR, layer_visible=True
            )
        }
        view._current_takeoffs = {"t1": Takeoff(uid="t1", condition_uid="c")}
        view.set_plan_item_lock_message_provider(provider)
        over = view.mapFromScene(QPointF(20.0, 20.0))
        away = view.mapFromScene(QPointF(-400.0, -400.0))
        self.addCleanup(view.cleanup)
        return view, over, away

    def _hover(self, view, viewport_pos):
        shown = []
        tooltip = SimpleNamespace(
            showText=lambda *args: shown.append(("show", args[1])),
            hideText=lambda: shown.append(("hide",)),
        )
        event = QHelpEvent(
            QtCore.QEvent.Type.ToolTip,
            viewport_pos,
            view.viewport().mapToGlobal(viewport_pos),
        )
        with patch.object(selection_manager_module, "QToolTip", tooltip):
            handled = view.viewportEvent(event)
        return handled, shown

    def test_hovering_an_item_another_session_holds_names_the_holder(self):
        asked = []
        message = "This item is being edited by Alice on PC-7."

        def provider(uid):
            asked.append(uid)
            return message

        view, over, _away = self._held_item_view(provider)
        handled, shown = self._hover(view, over)
        self.assertTrue(handled)
        self.assertEqual(shown, [("show", message)])
        self.assertEqual(asked, ["t1"])

    def test_hovering_a_free_item_or_empty_space_shows_no_holder(self):
        asked = []

        def provider(uid):
            asked.append(uid)
            return ""

        view, over, away = self._held_item_view(provider)
        for position in (over, away):
            with self.subTest(position=position):
                _handled, shown = self._hover(view, position)
                self.assertNotIn("show", [entry[0] for entry in shown])
        self.assertEqual(asked, ["t1"])

    def test_without_a_provider_or_outside_select_mode_nothing_is_asked(self):
        asked = []

        def provider(uid):
            asked.append(uid)
            return "held"

        view, over, _away = self._held_item_view(provider)
        view._cursor_mode = CURSOR_MODE_PLACE
        _handled, shown = self._hover(view, over)
        self.assertNotIn("show", [entry[0] for entry in shown])
        view._cursor_mode = CURSOR_MODE_SELECT
        view.set_plan_item_lock_message_provider(None)
        _handled, shown = self._hover(view, over)
        self.assertNotIn("show", [entry[0] for entry in shown])
        self.assertEqual(asked, [])

    def test_mouse_moves_never_ask_for_the_holder(self):
        asked = []
        view, over, _away = self._held_item_view(lambda uid: asked.append(uid) or "")
        view._update_cursor(over)
        view._update_cursor(over + QtCore.QPoint(3, 3))
        self.assertEqual(asked, [])

    def _make_plan_view(self, *, load_coordinator=None, annotation_renderer=None):
        view = TakeoffPlanView(
            color_service=FakeColorService(),
            rendering_service=FakeRenderingService(),
            load_coordinator=load_coordinator or FakeLoadCoordinator(),
            takeoff_renderer=FakeTakeoffRenderer(),
            annotation_renderer=annotation_renderer or FakeAnnotationRenderer(),
            linear_geometry=FakeLinearGeometry(),
        )
        # Release test-owned windows before another test enters a native popup
        # loop. cleanup() releases services, but does not destroy the Qt widget.
        owned = [view]

        def clear():
            return owned.clear()

        view.destroyed.connect(clear)

        def release_view():
            if owned:
                delete(owned[0])

        self.addCleanup(release_view)
        # Production window composition projects access immediately after
        # constructing the view. Tests exercising edit workflows must model
        # that contract explicitly.
        view.set_editing_enabled(True)
        return view

    def _first_selection_outline(self, view):
        return next(
            item
            for item in view._selection_items
            if isinstance(item, QGraphicsPolygonItem)
        )


_CORNER = SelectionManagerMixin._CORNER_HALF
_MID = SelectionManagerMixin._MID_HALF


def _app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _CoordinateSystem:
    def parse_position(self, position):
        return list(position)

    def transform_vertices_to_2d(self, position):
        return [float(value) * 2.0 for value in position]


class _SceneBuilder:
    def get_coordinate_system(self):
        return _CoordinateSystem()


class _CurvedGeometry:
    def proc_curved_pos(self, _raw_pos, x1, y1, x2, y2, cx, cy):
        return x1, y1, x2, y2, cx + 1.0, cy + 1.0


class _HandleHarness(SelectionManagerMixin):
    def __init__(self):
        self._scene_builder = _SceneBuilder()
        self._linear_geom = _CurvedGeometry()
        self._current_annotations = {}
        self._current_takeoffs = {}
        self._current_conditions = {}
        self._uid_to_items = {}
        self.corners = {}

    def _pt_to_scene(self, x, y):
        return QPointF(float(x), float(y))

    def _make_selection_handle(self, x, y, half, cursor):
        return ("handle", x, y, half, cursor)

    def _make_endpoint_handles(self, tx_pos):
        return [("endpoints", list(tx_pos))]

    def _make_text_annotation_selection_items(self, ann, uid, _cs):
        return [("text", uid, ann.annotation_type)]

    def _get_ann_corners_ost(self, ann):
        return self.corners.get(ann.annotation_type, [])

    def _make_bbox_handles(self, pts):
        return [("bbox", [(point.x(), point.y()) for point in pts])]


def _annotation(annotation_type, position, *, interactive=True, valid=True):
    return SimpleNamespace(
        annotation_type=annotation_type,
        position=position,
        is_interactive=interactive,
        has_valid_position=valid,
    )


def _add_takeoff(harness, position, *, linear=False, area=False, curve=-1):
    harness._current_takeoffs["t"] = SimpleNamespace(
        condition_uid="c", position=position, curve=curve
    )
    harness._current_conditions["c"] = SimpleNamespace(is_linear=linear, is_area=area)


def _ink_item(points):
    path = QPainterPath()
    path.moveTo(*points[0])
    for point in points[1:]:
        path.lineTo(*point)
    return QGraphicsPathItem(path)


class TakeoffSelectionHandleTests(unittest.TestCase):
    def setUp(self):
        _app()

    def test_missing_or_unplaced_takeoff_has_no_handles(self):
        harness = _HandleHarness()
        self.assertEqual(harness._create_single_handles("t"), [])
        harness._current_takeoffs["t"] = SimpleNamespace(
            condition_uid="c", position=[1.0, 2.0], curve=-1
        )
        self.assertEqual(harness._create_single_handles("t"), [])
        _add_takeoff(harness, [])
        self.assertEqual(harness._create_single_handles("t"), [])

    def test_straight_linear_takeoff_uses_endpoint_handles(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], linear=True, curve=-1)
        self.assertEqual(
            harness._create_single_handles("t"),
            [("endpoints", [2.0, 4.0, 6.0, 8.0, 10.0, 12.0])],
        )
        _add_takeoff(harness, [1.0, 2.0, 3.0, 4.0], linear=True, curve=0)
        self.assertEqual(
            harness._create_single_handles("t"),
            [("endpoints", [2.0, 4.0, 6.0, 8.0])],
        )

    def test_curved_linear_takeoff_adds_control_handle(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [0.0, 0.0, 4.0, 0.0, 2.0, 1.0], linear=True, curve=0)
        ep_cursor = cursor_for_direction(8.0, 0.0)
        mid_cursor = resize_cursor_for_edge(8.0, 0.0)
        self.assertEqual(
            harness._create_single_handles("t"),
            [
                ("handle", 0.0, 0.0, _CORNER, ep_cursor),
                ("handle", 8.0, 0.0, _CORNER, ep_cursor),
                ("handle", 6.0, 4.0, _CORNER, mid_cursor),
            ],
        )

    def test_area_takeoff_has_corner_and_midpoint_handles(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [0.0, 0.0, 2.0, 0.0, 2.0, 1.0], area=True)
        handles = harness._create_single_handles("t")
        self.assertEqual(
            [handle[1:4] for handle in handles],
            [
                (0.0, 0.0, _CORNER),
                (4.0, 0.0, _CORNER),
                (4.0, 2.0, _CORNER),
                (2.0, 0.0, _MID),
                (4.0, 1.0, _MID),
                (2.0, 1.0, _MID),
            ],
        )
        self.assertEqual(handles[1][4], resize_cursor_for_edge(4.0, 0.0))
        self.assertEqual(handles[3][4], resize_cursor_for_edge(4.0, 0.0))
        _add_takeoff(harness, [0.0, 0.0, 2.0], area=True)
        self.assertEqual(harness._create_single_handles("t"), [])

    def test_point_takeoff_has_one_move_handle(self):
        harness = _HandleHarness()
        _add_takeoff(harness, [1.0, 2.0])
        self.assertEqual(
            harness._create_single_handles("t"),
            [("handle", 2.0, 4.0, _CORNER, Qt.CursorShape.SizeAllCursor)],
        )
        _add_takeoff(harness, [1.0])
        self.assertEqual(harness._create_single_handles("t"), [])


class AnnotationSelectionHandleTests(unittest.TestCase):
    def setUp(self):
        _app()

    def _handles(self, harness, annotation):
        harness._current_annotations["a"] = annotation
        return harness._create_single_handles("a")

    def test_non_interactive_or_invalid_annotation_has_no_handles(self):
        harness = _HandleHarness()
        self.assertEqual(
            self._handles(
                harness, _annotation("line", [0, 0, 1, 1], interactive=False)
            ),
            [],
        )
        self.assertEqual(
            self._handles(harness, _annotation("line", [0, 0, 1, 1], valid=False)),
            [],
        )

    def test_line_types_use_endpoint_handles(self):
        for annotation_type in ("line", "arrow", "dimension"):
            with self.subTest(annotation_type=annotation_type):
                harness = _HandleHarness()
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 1, 2, 3])),
                    [("endpoints", [0.0, 2.0, 4.0, 6.0])],
                )

    def test_hotlink_has_one_move_handle(self):
        harness = _HandleHarness()
        self.assertEqual(
            self._handles(harness, _annotation("hotlink", [1, 2, 9, 9])),
            [("handle", 2.0, 4.0, _CORNER, Qt.CursorShape.SizeAllCursor)],
        )

    def test_ink_uses_first_usable_path_item_endpoints(self):
        harness = _HandleHarness()
        self.assertEqual(self._handles(harness, _annotation("ink", [0, 0, 1, 1])), [])
        short_item = QGraphicsPathItem(QPainterPath())
        stroke = _ink_item([(1.0, 2.0), (3.0, 4.0), (5.0, 7.0)])
        harness._uid_to_items["a"] = [object(), short_item, stroke]
        self.assertEqual(
            self._handles(harness, _annotation("ink", [0, 0, 1, 1])),
            [
                ("handle", 1.0, 2.0, _CORNER, Qt.CursorShape.ArrowCursor),
                ("handle", 5.0, 7.0, _CORNER, Qt.CursorShape.ArrowCursor),
            ],
        )
        harness._uid_to_items["a"] = [short_item]
        self.assertEqual(self._handles(harness, _annotation("ink", [0, 0, 1, 1])), [])

    def test_text_delegates_to_text_selection_items(self):
        harness = _HandleHarness()
        self.assertEqual(
            self._handles(harness, _annotation("text", [0, 0, 4, 4])),
            [("text", "a", "text")],
        )

    def test_box_types_use_bbox_handles_only_with_corners(self):
        for annotation_type in ("rect", "oval", "highlight", "namedview"):
            with self.subTest(annotation_type=annotation_type):
                harness = _HandleHarness()
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 0, 1, 1])),
                    [],
                )
                harness.corners[annotation_type] = [0, 0, 1, 0]
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 0, 1, 1])),
                    [("bbox", [(0.0, 0.0), (2.0, 0.0)])],
                )

    def test_polygon_types_use_vertex_and_midpoint_handles(self):
        for annotation_type in ("polygon", "cloud"):
            with self.subTest(annotation_type=annotation_type):
                harness = _HandleHarness()
                handles = self._handles(
                    harness, _annotation(annotation_type, [0, 0, 1, 0, 1, 1])
                )
                self.assertEqual(
                    [handle[1:4] for handle in handles],
                    [
                        (0.0, 0.0, _CORNER),
                        (2.0, 0.0, _CORNER),
                        (2.0, 2.0, _CORNER),
                        (1.0, 0.0, _MID),
                        (2.0, 1.0, _MID),
                        (1.0, 1.0, _MID),
                    ],
                )
                self.assertEqual(
                    self._handles(harness, _annotation(annotation_type, [0, 0, 1])),
                    [],
                )

    def test_unknown_annotation_type_has_no_handles(self):
        harness = _HandleHarness()
        self.assertEqual(self._handles(harness, _annotation("other", [0, 0])), [])
