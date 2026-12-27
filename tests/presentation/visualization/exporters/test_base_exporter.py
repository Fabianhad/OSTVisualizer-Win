import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData
from ost_visualizer.presentation.visualization.exporters.base_exporter import (
    BaseExporter,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)

_FIRST_PRINTABLE_CODE = 0x20
_DELETE_CODE = 0x7F


class _ResultExporter(BaseExporter):
    def __init__(self, write_result):
        self._write_result = write_result
        takeoff_service = SimpleNamespace(
            group_area_takeoffs_with_holes=lambda takeoffs, _conditions: (takeoffs, {})
        )
        color_service = SimpleNamespace(get_color_mapping=lambda *_args: ({}, {}))
        super().__init__(SimpleNamespace(), color_service, takeoff_service)

    def _filter_exportable_takeoffs(self, bid_takeoffs, _bid_conditions):
        return list(bid_takeoffs)

    def _prepare_hierarchical_export(
        self,
        _exportable_takeoffs,
        _bid_conditions,
        _condition_color_map,
        _display_mode,
        page_area_selections=None,
        *,
        inactive_object_color,
    ):
        _ = (page_area_selections, inactive_object_color)
        return {}, {}

    def _apply_boolean_operations(self, _takeoffs_by_group):
        self.processed_mesh_cache["survivor"] = object()

    def _write_output(
        self,
        _output_path,
        _takeoffs_by_group,
        _materials_info,
        _bid_conditions,
        _display_mode,
    ):
        return self._write_result


class BaseExporterFailureTests(unittest.TestCase):
    def test_base_exporter_propagates_explicit_writer_failure(self):
        export_options = {"inactive_object_color": Config.DEFAULT_INACTIVE_OBJECT_COLOR}
        self.assertFalse(
            _ResultExporter(False).export(
                {}, [object()], "output.dxf", **export_options
            )
        )
        self.assertTrue(
            _ResultExporter(None).export({}, [object()], "output.obj", **export_options)
        )
        self.assertTrue(
            _ResultExporter(True).export({}, [object()], "output.obj", **export_options)
        )

    def test_base_exporter_returns_false_without_writing_when_nothing_is_exportable(
        self,
    ):
        exporter = _ResultExporter(True)
        exporter._write_output = Mock(return_value=True)
        result = exporter.export(
            {},
            [],
            "output.obj",
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
        )
        self.assertFalse(result)
        exporter._write_output.assert_not_called()

    def test_base_exporter_returns_false_without_writing_when_no_boolean_result_survives(
        self,
    ):
        exporter = _ResultExporter(True)
        exporter._apply_boolean_operations = Mock(return_value=None)
        exporter._write_output = Mock(return_value=True)
        result = exporter.export(
            {},
            [object()],
            "output.obj",
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
        )
        self.assertFalse(result)
        exporter._apply_boolean_operations.assert_called_once_with({})
        exporter._write_output.assert_not_called()
        self.assertIsNone(exporter.mesh_factory)

    def test_base_exporter_releases_resources_after_failed_export(self):
        exporter = _ResultExporter(False)
        exporter.processed_mesh_cache["stale"] = object()
        result = exporter.export(
            {},
            [object()],
            "output.dxf",
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
        )
        self.assertFalse(result)
        self.assertIsNone(exporter.mesh_factory)
        self.assertEqual(exporter.processed_mesh_cache, {})
        self.assertEqual(exporter.area_holes_map, {})

    def test_base_exporter_does_not_hide_programming_errors(self):
        exporter = _ResultExporter(None)
        exporter._write_output = Mock(side_effect=RuntimeError("writer failed"))
        with self.assertRaisesRegex(RuntimeError, "writer failed"):
            exporter.export(
                {},
                [object()],
                "output.obj",
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            )
        exporter._write_output.assert_called_once()
        self.assertIsNone(exporter.mesh_factory)


class _RecordingExporter(BaseExporter):
    def __init__(self):
        super().__init__(OSTCoordinateSystem(), ColorService(), TakeoffDomainService())
        self.materials = None
        self.mesh_uids = None

    def _write_output(self, _path, _takeoffs, materials_info, _conditions, _mode):
        self.materials = {}
        for (condition_uid, _color), material in materials_info.items():
            self.materials.setdefault(condition_uid, []).append(material)
        self.mesh_uids = sorted(self.processed_mesh_cache)


class ExportedContentTests(unittest.TestCase):
    def setUp(self):
        self.exporter = _RecordingExporter()

    def _export(self, conditions, takeoffs, selections=None):
        return self.exporter.export(
            {condition.uid: condition for condition in conditions},
            takeoffs,
            "unused",
            page_area_selections=selections,
            inactive_object_color="#123456",
        )

    @staticmethod
    def _wall(uid, **values):
        return Condition(uid=uid, height=10.0, thickness=2.0, **values)

    @staticmethod
    def _takeoff(uid, condition_uid="wall", area_uid="a"):
        return Takeoff(
            uid=uid,
            condition_uid=condition_uid,
            page_uid="page",
            area_uid=area_uid,
            position=[0.0, 0.0, 50.0, 0.0],
        )

    def test_a_takeoff_in_an_inactive_area_gets_the_inactive_colour(self):
        conditions = [
            self._wall("active", color_fill=0x0000FF),
            self._wall("inactive", color_fill=0x0000FF),
        ]
        takeoffs = [
            self._takeoff("1", "active", "a"),
            self._takeoff("2", "inactive", "b"),
        ]
        self.assertTrue(self._export(conditions, takeoffs, {"page": "a"}))
        active, inactive = (
            self.exporter.materials[uid][0][2] for uid in ("active", "inactive")
        )
        self.assertEqual(inactive, "#123456")
        self.assertNotEqual(active, "#123456")

    def test_the_material_name_holds_the_type_the_name_and_the_start_of_the_id(self):
        for cdn_type, name, material, label in (
            ("Walls", '8" WALL', "Walls_8_WALL_12345678", '8" WALL'),
            ("", "Slab", "Unknown_Slab_12345678", "Slab"),
        ):
            with self.subTest(cdn_type=cdn_type, name=name):
                uid = "1234567890"
                exporter = self.exporter = _RecordingExporter()
                wall = self._wall(uid, name=name, cdn_type_name=cdn_type)
                self.assertTrue(self._export([wall], [self._takeoff("1", uid)]))
                self.assertEqual(
                    [entry[:2] for entry in exporter.materials[uid]],
                    [(material, label)],
                )

    def _names_and_colors(self, uid):
        return [(name, color) for name, _label, color in self.exporter.materials[uid]]

    def test_the_second_name_never_repeats_the_name_of_another_condition(self):
        conditions = [
            self._wall("7", name="W", cdn_type_name="T"),
            self._wall("inactive", name="W_7", cdn_type_name="T"),
        ]
        takeoffs = [
            self._takeoff("1", "7", "b"),
            self._takeoff("2", "7", "a"),
            self._takeoff("3", "inactive", "a"),
        ]
        self.assertTrue(self._export(conditions, takeoffs, {"page": "a"}))
        self.assertEqual(
            [name for name, _color in self._names_and_colors("7")],
            ["T_W_7_Inactive_2", "T_W_7"],
        )
        self.assertEqual(
            [name for name, _color in self._names_and_colors("inactive")],
            ["T_W_7_inactive"],
        )

    def test_two_long_second_names_stay_different_and_within_a_layer_name(self):
        conditions = [self._wall(uid, name="W" * 245) for uid in ("1", "2")]
        takeoffs = [
            self._takeoff(f"{uid}{area}", uid, area)
            for uid in ("1", "2")
            for area in ("a", "b")
        ]
        self.assertTrue(self._export(conditions, takeoffs, {"page": "a"}))
        names = [
            name for uid in ("1", "2") for name, _color in self._names_and_colors(uid)
        ]
        start = "Unknown_" + "W" * 245
        self.assertEqual(
            names,
            [
                f"{start}_1",
                f"{start[:246]}_Inactive",
                f"{start}_2",
                f"{start[:244]}_Inactive_2",
            ],
        )
        self.assertEqual([len(name) for name in names[1::2]], [255, 255])

    def test_a_backout_in_the_other_area_adds_no_second_colour(self):
        backout = self._takeoff("1", area_uid="b")
        backout.is_negative = True
        backout.position = [0.0, 0.0, 10.0, 0.0]
        for takeoffs in (
            [backout, self._takeoff("2")],
            [self._takeoff("2"), backout],
        ):
            with self.subTest(first=takeoffs[0].uid):
                self.exporter = _RecordingExporter()
                self.assertTrue(
                    self._export([self._wall("wall")], takeoffs, {"page": "a"})
                )
                self.assertEqual(self.exporter.mesh_uids, ["2"])
                ((_name, color),) = self._names_and_colors("wall")
                self.assertNotEqual(color, "#123456")

    def test_a_condition_with_only_backouts_keeps_its_own_colour(self):
        backout = self._takeoff("1", "backouts", "b")
        backout.is_negative = True
        backout.position = [500.0, 0.0, 550.0, 0.0]
        conditions = [self._wall("backouts"), self._wall("wall")]
        takeoffs = [backout, self._takeoff("2")]
        self.assertTrue(self._export(conditions, takeoffs, {"page": "a"}))
        self.assertEqual(
            self._names_and_colors("backouts"),
            [("Unknown_Condition_backouts_backouts", "#123456")],
        )

    def test_a_condition_in_the_inactive_colour_keeps_one_material(self):
        wall = self._wall("wall", color_fill=0x563412)
        takeoffs = [self._takeoff("1"), self._takeoff("2", area_uid="b")]
        self.assertTrue(
            self.exporter.export(
                {"wall": wall},
                takeoffs,
                "unused",
                grayscale_enabled=False,
                page_area_selections={"page": "a"},
                inactive_object_color="#123456",
            )
        )
        self.assertEqual(
            self._names_and_colors("wall"),
            [("Unknown_Condition_wall_wall", "#123456")],
        )

    def test_a_takeoff_without_a_known_condition_is_left_out(self):
        takeoffs = [
            self._takeoff("lost", "missing"),
            self._takeoff("untyped", "unknown"),
            self._takeoff("kept"),
        ]
        conditions = [self._wall("wall"), self._wall("unknown", condition_type=9)]
        self.assertTrue(self._export(conditions, takeoffs))
        self.assertEqual(self.exporter.mesh_uids, ["kept"])
        self.assertEqual(list(self.exporter.materials), ["wall"])

    def test_every_type_of_condition_is_exported(self):
        square = [0.0, 0.0, 50.0, 0.0, 50.0, 50.0, 0.0, 50.0]
        positions = {
            Condition.TYPE_LINEAR: square[:4],
            Condition.TYPE_AREA: square,
            Condition.TYPE_COUNT: square[:2],
            Condition.TYPE_ATTACHMENT: square[:2],
        }
        conditions = [
            self._wall(str(kind), condition_type=kind, width=2.0, depth=2.0)
            for kind in positions
        ]
        takeoffs = [
            Takeoff(str(kind), str(kind), "page", "a", position=position)
            for kind, position in positions.items()
        ]
        self.assertTrue(self._export(conditions, takeoffs))
        self.assertEqual(self.exporter.mesh_uids, ["0", "1", "2", "3"])
        self.assertEqual(sorted(self.exporter.materials), ["0", "1", "2", "3"])

    def test_a_takeoff_without_a_usable_mesh_is_left_out(self):
        triangle = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
        meshes = {
            "none": None,
            "no vertices": MeshData(vertices=[], faces=[(0, 1, 2)]),
            "no faces": MeshData(vertices=triangle, faces=[]),
            "kept": MeshData(vertices=triangle, faces=[(0, 1, 2)]),
        }
        self.exporter.mesh_factory = Mock()
        self.exporter.mesh_factory.create_mesh_for_takeoff.side_effect = (
            lambda takeoff, _condition, _holes: meshes[takeoff.uid]
        )
        self.assertTrue(
            self._export([self._wall("wall")], [self._takeoff(uid) for uid in meshes])
        )
        self.assertEqual(self.exporter.mesh_uids, ["kept"])


class MaterialNameControlCharacterTests(unittest.TestCase):
    def test_characters_other_programs_refuse_become_underscores(self):
        for mark in " /\\:;*?<>|.()[]{}":
            with self.subTest(mark=mark):
                name = BaseExporter._sanitize_material_name(f"A{mark}B")
                self.assertEqual(name, "A_B")

    def test_quotes_and_commas_are_left_out(self):
        self.assertEqual(BaseExporter._sanitize_material_name("8\"x6',B"), "Mat_8x6B")

    def test_a_name_that_starts_with_a_digit_or_is_empty_gets_a_usable_name(self):
        for name, expected in (
            ("8_WALL", "Mat_8_WALL"),
            ("W8", "W8"),
            ("'", "Unknown"),
        ):
            with self.subTest(name=name):
                self.assertEqual(BaseExporter._sanitize_material_name(name), expected)

    def test_control_characters_become_underscores(self):
        controls = "".join(chr(code) for code in range(0x20)) + "\x7f"
        sanitized = BaseExporter._sanitize_material_name("A" + controls + "B")
        self.assertEqual(sanitized, "A" + "_" * 33 + "B")

    def test_injected_lines_cannot_survive_in_a_material_name(self):
        sanitized = BaseExporter._sanitize_material_name(
            "Slab\r\nnewmtl evil\rKd 1 0 0\nv 1 2 3\x00"
        )
        self.assertEqual(sanitized, "Slab__newmtl_evil_Kd_1_0_0_v_1_2_3_")
        self.assertFalse(
            any(
                ord(c) < _FIRST_PRINTABLE_CODE or ord(c) == _DELETE_CODE
                for c in sanitized
            )
        )

    def test_printable_text_is_unchanged_by_the_control_character_rule(self):
        self.assertEqual(BaseExporter._sanitize_material_name("Área_Ω"), "Área_Ω")
        self.assertEqual(BaseExporter._sanitize_material_name("\x85\xa0"), "\x85\xa0")
