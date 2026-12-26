import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData
from ost_visualizer.presentation.visualization.exporters.adapters.fbx_writer import (
    FBXMeshWriter,
)
from ost_visualizer.presentation.visualization.exporters.fbx_exporter import FBXExporter
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.presentation.visualization.exporters.boolean_rule_support import (
    SURVIVOR_SPAN,
    boolean_rule_conditions,
    consumed_positive_takeoffs,
)
from tests.presentation.visualization.renderers.threejs.export_support import (
    _IdentityMeshCoordinateSystem,
)


def _read_block(lines):
    nodes = []
    for line in lines:
        text = line.strip()
        if text == "}":
            return nodes
        if not text or text.startswith(";"):
            continue
        name, value = text.split(":", 1)
        if not value.endswith("{"):
            nodes.append((name, value.strip()))
            continue
        value = value[:-1].strip()
        content = _read_block(lines)
        if value.startswith("*"):
            ((only, numbers),) = content
            content = [float(number) for number in numbers.split(",") if number]
            if only != "a" or len(content) != int(value[1:]):
                raise AssertionError(line)
        nodes.append((name, value, content))
    return nodes


def _read_fbx(text):
    lines = iter([*text.splitlines(), "}"])
    nodes = _read_block(lines)
    return nodes if next(lines, None) is None else []


def _children(nodes, name):
    return [node for node in nodes if node[0] == name]


def _child(nodes, name):
    (node,) = _children(nodes, name)
    return node[-1]


class FBXFileStructureTests(unittest.TestCase):
    def _write(self, meshes):
        colors = Mock()
        colors.hex_to_rgb.return_value = (1.0, 0.0, 0.0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mesh.fbx"
            FBXMeshWriter(colors).write_fbx_file(
                str(path),
                [
                    {"mesh_data": mesh, "material_key": "c", "material_name": "red"}
                    for mesh in meshes
                ],
                {"c": ("red", "Condition", "#ff0000")},
                "solid",
            )
            return _read_fbx(path.read_text(encoding="utf-8"))

    def test_the_file_is_z_up_and_counts_its_objects(self):
        triangle = MeshData([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
        nodes = self._write([triangle, triangle])
        settings = dict(
            value.replace('"', "").split(", ", 1)
            for _p, value in _child(_child(nodes, "GlobalSettings"), "Properties70")
        )
        self.assertEqual(
            {
                name: value.rsplit(",", 1)[1]
                for name, value in settings.items()
                if "Axis" in name
            },
            {
                "UpAxis": "2",
                "UpAxisSign": "1",
                "FrontAxis": "1",
                "FrontAxisSign": "-1",
                "CoordAxis": "0",
                "CoordAxisSign": "1",
                "OriginalUpAxis": "2",
                "OriginalUpAxisSign": "1",
            },
        )
        definitions = _child(nodes, "Definitions")
        self.assertEqual(_child(definitions, "Count"), "6")
        objects = _child(nodes, "Objects")
        for _type, name, content in _children(definitions, "ObjectType"):
            kind = name.strip('"')
            if kind != "GlobalSettings":
                with self.subTest(kind=kind):
                    self.assertEqual(
                        int(_child(content, "Count")), len(_children(objects, kind))
                    )

    def test_each_mesh_holds_its_triangles_with_one_normal_per_corner(self):
        vertices = [
            (5, 7, 11),
            (7, 6, 11),
            (7, 7, 10),
            (-4, 3, 20),
            (-1, 5, 20),
            (-4, 5, 21),
            (10, 20, 30),
            (11, 22, 33),
            (13, 19, 32),
            (0.5, 0, 0),
            (1, 0, 0),
            (0.5, 0.5, 0),
        ]
        normals = [
            (1 / 3, 2 / 3, 2 / 3),
            (2 / 7, -3 / 7, 6 / 7),
            (3**-0.5, 3**-0.5, -(3**-0.5)),
            (0, 0, 1),
        ]
        faces = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (9, 10, 11)]
        nodes = self._write([MeshData(vertices, faces)])
        geometry = _child(_child(nodes, "Objects"), "Geometry")
        self.assertEqual(
            _child(geometry, "Vertices"),
            [value for vertex in vertices for value in vertex],
        )
        self.assertEqual(
            _child(geometry, "PolygonVertexIndex"),
            [0, 1, -3, 3, 4, -6, 6, 7, -9, 9, 10, -12],
        )
        self.assertEqual(_child(geometry, "Edges"), [])
        self.assertEqual(_child(geometry, "GeometryVersion"), "124")
        layer_normals = _child(geometry, "LayerElementNormal")
        self.assertEqual(
            _child(layer_normals, "MappingInformationType"), '"ByPolygonVertex"'
        )
        self.assertEqual(_child(layer_normals, "ReferenceInformationType"), '"Direct"')
        written = _child(layer_normals, "Normals")
        expected = [value for normal in normals for value in normal * 3]
        self.assertEqual(len(written), len(expected))
        for index, (value, wanted) in enumerate(zip(written, expected, strict=True)):
            self.assertAlmostEqual(value, wanted, places=6, msg=index)
        material = _child(geometry, "LayerElementMaterial")
        self.assertEqual(_child(material, "MappingInformationType"), '"AllSame"')
        self.assertEqual(_child(material, "Materials"), [0])
        self.assertEqual(
            [
                (_child(content, "Type"), _child(content, "TypedIndex"))
                for _name, _value, content in _children(
                    _child(geometry, "Layer"), "LayerElement"
                )
            ],
            [('"LayerElementNormal"', "0"), ('"LayerElementMaterial"', "0")],
        )

    def test_a_positive_that_a_negative_removes_completely_is_left_out(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mesh.fbx"
            exported = FBXExporter(
                _IdentityMeshCoordinateSystem(), ColorService(), TakeoffDomainService()
            ).export(
                boolean_rule_conditions(),
                consumed_positive_takeoffs(),
                str(path),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            )
            nodes = _read_fbx(path.read_text(encoding="utf-8"))
        self.assertTrue(exported)
        xs = _child(_child(_child(nodes, "Objects"), "Geometry"), "Vertices")[0::3]
        self.assertEqual((min(xs), max(xs)), SURVIVOR_SPAN)


class FBXMeshWriterTests(unittest.TestCase):
    def test_file_references_distinct_geometry_model_and_material_ids(self):
        colors = Mock()
        colors.hex_to_rgb.side_effect = lambda value: {
            "#ff8000": (1.0, 0.5, 0.0),
            "#0000ff": (0.0, 0.0, 1.0),
        }[value]
        writer = FBXMeshWriter(colors)
        mesh = MeshData(
            [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], metadata={"type": "Area"}
        )
        second_mesh = MeshData(
            [(0, 0, 0), (2, 0, 0), (0, 2, 0)], [(0, 1, 2)], metadata={"type": "Linear"}
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mesh.fbx"
            writer.write_fbx_file(
                str(path),
                [
                    {
                        "mesh_data": mesh,
                        "material_key": "c",
                        "material_name": "orange",
                        "original_name": "Condition",
                    },
                    {
                        "mesh_data": second_mesh,
                        "material_key": "d",
                        "material_name": "blue",
                        "original_name": "Other",
                    },
                ],
                {
                    "c": ("orange", "Condition", "#ff8000"),
                    "d": ("blue", "Other", "#0000ff"),
                },
                "solid",
            )
            text = path.read_text()
        # Materials are numbered first, then geometry/model pairs per mesh.
        self.assertIn('Material: 100000, "Material::orange"', text)
        self.assertIn('Material: 100001, "Material::blue"', text)
        self.assertIn('Geometry: 100002, "Geometry::Area_orange_0"', text)
        self.assertIn('Model: 100003, "Model::Area_orange_0"', text)
        self.assertIn('Geometry: 100004, "Geometry::Linear_blue_1"', text)
        self.assertIn('Model: 100005, "Model::Linear_blue_1"', text)
        connections = text[text.index("Connections: {") :]
        self.assertEqual(
            connections,
            "Connections: {\n"
            '\tC: "OO",100003,0\n'
            '\tC: "OO",100002,100003\n'
            '\tC: "OO",100000,100003\n'
            '\tC: "OO",100005,0\n'
            '\tC: "OO",100004,100005\n'
            '\tC: "OO",100001,100005\n'
            "}\n",
        )
        self.assertIn("a: 0,1,-3", text)
        self.assertIn("1.000000,0.500000,0.000000", text)
        self.assertIn("0.000000,0.000000,1.000000", text)
        colors.hex_to_rgb.assert_any_call("#ff8000")
        colors.hex_to_rgb.assert_any_call("#0000ff")
        self.assertEqual(mesh.faces, [(0, 1, 2)])
        self.assertEqual(second_mesh.faces, [(0, 1, 2)])

    def test_a_material_name_outside_the_windows_code_page_is_written_as_utf8(self):
        colors = Mock()
        colors.hex_to_rgb.return_value = (1.0, 0.0, 0.0)
        writer = FBXMeshWriter(colors)
        mesh = MeshData(
            [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], metadata={"type": "Area"}
        )
        name = "Slab_\u2265_6in"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mesh.fbx"
            writer.write_fbx_file(
                str(path),
                [
                    {
                        "mesh_data": mesh,
                        "material_key": "c",
                        "material_name": name,
                        "original_name": name,
                    }
                ],
                {"c": (name, name, "#ff0000")},
                "solid",
            )
            text = path.read_bytes().decode("utf-8")
        self.assertIn(f'Material: 100000, "Material::{name}"', text)
        self.assertIn(f'Model: 100002, "Model::Area_{name}_0"', text)

    def test_degenerate_normals_are_finite_zero_values(self):
        stream = io.StringIO()
        FBXMeshWriter(Mock())._write_normals(stream, [(0, 0, 0)] * 3, [(0, 1, 2)])
        text = stream.getvalue()
        self.assertIn("Normals: *9", text)
        self.assertIn("a: " + ",".join(["0.000000"] * 9), text)
        self.assertNotIn("nan", text.lower())
        self.assertNotIn("-0.000000", text)

    def test_normals_follow_written_polygon_winding(self):
        stream = io.StringIO()
        FBXMeshWriter(Mock())._write_normals(
            stream, [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)]
        )
        self.assertIn(
            "a: " + ",".join(["0.000000,0.000000,1.000000"] * 3), stream.getvalue()
        )


class FBXMeshWriterSaveFailureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "\u00c1rea.fbx"
        self.path.write_bytes(b"old")
        self.writer = FBXMeshWriter(Mock())

    def _write(self):
        self.writer.write_fbx_file(str(self.path), [], {}, "solid")

    def test_a_write_that_stops_half_way_keeps_the_old_file(self):
        with (
            patch.object(self.writer, "_write_connections", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self._write()
        self.assertEqual(self.path.read_bytes(), b"old")
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_a_chosen_file_that_another_program_holds_is_kept(self):
        with open(self.path, "rb"), self.assertRaises(PermissionError):
            self._write()
        self.assertEqual(self.path.read_bytes(), b"old")
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_a_finished_export_replaces_the_old_file(self):
        self._write()
        self.assertTrue(self.path.read_bytes().startswith(b"; FBX 7.4.0"))
        self.assertEqual(list(self.folder.iterdir()), [self.path])
