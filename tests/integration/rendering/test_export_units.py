import re
import tempfile
import unittest
from pathlib import Path

from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.dimension_format_service import display_to_inches
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.presentation.visualization.exporters.dxf_exporter import DXFExporter
from ost_visualizer.presentation.visualization.exporters.fbx_exporter import FBXExporter
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.presentation.visualization.exporters.boolean_rule_support import dxf_x_span

_METERS_PER_DXF_UNIT = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0}
_DXF_MEASUREMENT_OF_UNIT = {1: 0, 2: 0, 4: 1, 5: 1, 6: 1}
_WALLS = (
    ("imperial", False, "20'", "10'", 6.096, 3.048),
    ("metric", True, "6000", "3000", 6.0, 3.0),
)


def _dxf_header(path):
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    header = lines[: lines.index("ENDSEC")]
    return {
        name: [float(value) for value in header[start + 2 : start + 7 : 2]]
        for start, name in enumerate(header)
        if name in ("$EXTMIN", "$EXTMAX")
    } | {
        name: int(header[start + 2])
        for start, name in enumerate(header)
        if name in ("$INSUNITS", "$MEASUREMENT")
    }


def _fbx_setting(text, name):
    return float(re.search(rf'P: "{name}", "double", "Number", "",(\S+)', text)[1])


class ExportUnitTests(unittest.TestCase):
    def _export(self, exporter_class, directory, metric, length, height):
        path = Path(directory) / "wall"
        condition = Condition(
            uid="wall",
            condition_type=Condition.TYPE_LINEAR,
            height=display_to_inches(height, metric),
            thickness=display_to_inches("100" if metric else '4"', metric),
        )
        takeoff = Takeoff(
            uid="t",
            condition_uid="wall",
            position=[0.0, 0.0, display_to_inches(length, metric), 0.0],
        )
        exported = exporter_class(
            OSTCoordinateSystem(), ColorService(), TakeoffDomainService()
        ).export(
            {"wall": condition},
            [takeoff],
            str(path),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
        )
        self.assertTrue(exported)
        return path

    def test_the_dxf_unit_gives_the_true_size(self):
        for name, metric, length, height, length_m, height_m in _WALLS:
            with self.subTest(bid=name), tempfile.TemporaryDirectory() as directory:
                path = self._export(DXFExporter, directory, metric, length, height)
                header = _dxf_header(path)
                unit = header["$INSUNITS"]
                scale = _METERS_PER_DXF_UNIT[unit]
                self.assertEqual(header["$MEASUREMENT"], _DXF_MEASUREMENT_OF_UNIT[unit])
                low, high = dxf_x_span(path)
                self.assertAlmostEqual((high - low) * scale, length_m, places=6)
                extent = [
                    (high - low) * scale
                    for low, high in zip(
                        header["$EXTMIN"], header["$EXTMAX"], strict=True
                    )
                ]
                self.assertAlmostEqual(extent[0], length_m, places=6)
                self.assertAlmostEqual(extent[2], height_m, places=6)

    def test_the_fbx_unit_gives_the_true_size(self):
        for name, metric, length, height, length_m, height_m in _WALLS:
            with self.subTest(bid=name), tempfile.TemporaryDirectory() as directory:
                path = self._export(FBXExporter, directory, metric, length, height)
                text = path.read_text(encoding="utf-8")
                centimeters = _fbx_setting(text, "UnitScaleFactor")
                self.assertEqual(
                    _fbx_setting(text, "OriginalUnitScaleFactor"), centimeters
                )
                values = [
                    float(value)
                    for value in re.search(r"Vertices: \*\d+ \{\s*a: (.*)", text)[
                        1
                    ].split(",")
                ]
                for axis, meters in ((0, length_m), (2, height_m)):
                    span = max(values[axis::3]) - min(values[axis::3])
                    self.assertAlmostEqual(span * centimeters / 100.0, meters, places=6)
