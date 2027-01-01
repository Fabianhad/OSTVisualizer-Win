import re
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.presentation.visualization.exporters.dxf_exporter import DXFExporter
from ost_visualizer.presentation.visualization.exporters.fbx_exporter import FBXExporter
from ost_visualizer.presentation.visualization.exporters.obj_exporter import OBJExporter
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)

_RED = (255, 0, 0)
_BLUE = (0, 0, 255)
_INACTIVE = (0x12, 0x34, 0x56)
_INACTIVE_HEX = "#123456"
_FAR_START = 1000.0
_NEAR = (-50.0, 0.0)
_FAR = (-1050.0, -1000.0)


def _obj_spans(path):
    colors = {}
    name = ""
    for line in path.with_suffix(".mtl").read_text(encoding="utf-8").splitlines():
        words = line.split()
        if words[:1] == ["newmtl"]:
            name = words[1]
        elif words[:1] == ["Kd"]:
            colors[name] = tuple(round(float(word) * 255) for word in words[1:])
    points = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        words = line.split()
        if words[:1] == ["usemtl"]:
            name = words[1]
        elif words[:1] == ["v"]:
            points[name].append(float(words[1]))
    return colors, points


def _dxf_spans(path):
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    pairs = list(zip(lines[::2], lines[1::2], strict=True))
    colors = {}
    points = defaultdict(list)
    record = name = ""
    for code, value in pairs:
        if code == "0":
            record = value
        elif record == "LAYER" and code == "2":
            name = value
        elif record == "LAYER" and code == "420":
            colors[name] = tuple(int(value).to_bytes(3, "big"))
        elif record == "LINE" and code == "8":
            name = value
        elif record == "LINE" and code in ("10", "11"):
            points[name].append(float(value))
    colors.pop("0")
    return colors, points


def _fbx_spans(path):
    text = path.read_text(encoding="utf-8")
    materials = {}
    colors = {}
    for uid, name, color in re.findall(
        r'Material: (\d+), "Material::([^"]*)".*?"DiffuseColor", "Color", "", "A",(\S+)',
        text,
        re.DOTALL,
    ):
        materials[uid] = name
        colors[name] = tuple(round(float(part) * 255) for part in color.split(","))
    links = re.findall(r'C: "OO",(\d+),(\d+)', text)
    material_of_model = {
        model: materials[uid] for uid, model in links if uid in materials
    }
    model_of_geometry = dict(links)
    points = defaultdict(list)
    for uid, values in re.findall(
        r"Geometry: (\d+), .*?Vertices: \*\d+ \{\s*a: (\S+)", text, re.DOTALL
    ):
        name = material_of_model[model_of_geometry[uid]]
        points[name].extend(float(value) for value in values.split(",")[::3])
    return colors, points


_FORMATS = (
    ("obj", OBJExporter, _obj_spans),
    ("dxf", DXFExporter, _dxf_spans),
    ("fbx", FBXExporter, _fbx_spans),
)


class ExportAreaColorTests(unittest.TestCase):
    """A condition used in the selected area and outside it has both colours in
    every 3D file, as in the HTML export."""

    @staticmethod
    def _wall(uid, area_uid, start, condition_uid="7"):
        return Takeoff(
            uid=uid,
            condition_uid=condition_uid,
            page_uid="page",
            area_uid=area_uid,
            position=[start, 0.0, start + 50.0, 0.0],
        )

    @staticmethod
    def _condition(uid="7", name="Wall", color_fill=0x0000FF):
        return Condition(
            uid=uid,
            name=name,
            cdn_type_name="Walls",
            condition_type=Condition.TYPE_LINEAR,
            height=10.0,
            thickness=2.0,
            color_fill=color_fill,
        )

    def _export(self, export_format, takeoffs, conditions=None):
        suffix, exporter_class, read = export_format
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / f"walls.{suffix}"
            exporter = exporter_class(
                OSTCoordinateSystem(), ColorService(), TakeoffDomainService()
            )
            self.assertTrue(
                exporter.export(
                    {
                        condition.uid: condition
                        for condition in conditions or [self._condition()]
                    },
                    list(takeoffs),
                    str(path),
                    grayscale_enabled=False,
                    page_area_selections={"page": "a"},
                    inactive_object_color=_INACTIVE_HEX,
                )
            )
            colors, points = read(path)
        spans = {name: (min(values), max(values)) for name, values in points.items()}
        return colors, spans

    def test_each_wall_has_the_colour_of_its_area(self):
        inside = self._wall("1", "a", 0.0)
        outside = self._wall("2", "b", _FAR_START)
        expected = (
            {"Walls_Wall_7": _RED, "Walls_Wall_7_Inactive": _INACTIVE},
            {"Walls_Wall_7": _NEAR, "Walls_Wall_7_Inactive": _FAR},
        )
        for export_format in _FORMATS:
            for takeoffs in ((inside, outside), (outside, inside)):
                with self.subTest(format=export_format[0], first=takeoffs[0].uid):
                    self.assertEqual(self._export(export_format, takeoffs), expected)

    def test_a_condition_in_one_area_keeps_one_colour_under_its_own_name(self):
        for export_format in _FORMATS:
            for area_uid, color in (("a", _RED), ("b", _INACTIVE)):
                with self.subTest(format=export_format[0], area=area_uid):
                    walls = (
                        self._wall("1", area_uid, 0.0),
                        self._wall("2", area_uid, _FAR_START),
                    )
                    self.assertEqual(
                        self._export(export_format, walls),
                        (
                            {"Walls_Wall_7": color},
                            {"Walls_Wall_7": (_FAR[0], _NEAR[1])},
                        ),
                    )

    def test_conditions_with_the_same_name_and_start_of_the_id_stay_apart(self):
        first, second = "123456781", "123456782"
        conditions = [
            self._condition(first),
            self._condition(second, color_fill=0xFF0000),
        ]
        walls = (
            self._wall("1", "a", 0.0, first),
            self._wall("2", "a", _FAR_START, second),
        )
        name = "Walls_Wall_12345678"
        for export_format in _FORMATS:
            with self.subTest(format=export_format[0]):
                self.assertEqual(
                    self._export(export_format, walls, conditions),
                    (
                        {name: _RED, f"{name}_2": _BLUE},
                        {name: _NEAR, f"{name}_2": _FAR},
                    ),
                )

    def test_only_the_dxf_changes_a_name_for_autocad(self):
        long_name = "W" * 300
        for export_format in _FORMATS:
            for name, usual, for_autocad in (
                ("H=1`", "Walls_H=1`_7", "Walls_H_1__7"),
                ('8",B', "Walls_8B_7", "Walls_8__B_7"),
                (long_name, f"Walls_{long_name}_7", f"Walls_{'W' * 247}_7"),
            ):
                with self.subTest(format=export_format[0], name=name):
                    expected = for_autocad if export_format[0] == "dxf" else usual
                    self.assertEqual(
                        self._export(
                            export_format,
                            [self._wall("1", "a", 0.0)],
                            [self._condition(name=name)],
                        ),
                        ({expected: _RED}, {expected: _NEAR}),
                    )


if __name__ == "__main__":
    unittest.main()
