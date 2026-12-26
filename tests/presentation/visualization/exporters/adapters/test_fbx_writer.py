import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData
from ost_visualizer.presentation.visualization.exporters.adapters.fbx_writer import (
    FBXMeshWriter,
)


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
