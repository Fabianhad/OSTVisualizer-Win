import unittest

from ost_visualizer.presentation.visualization.core import ost_geometry
from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData


class NativeBooleanBoundaryTests(unittest.TestCase):
    def test_deleted_python_boolean_wrappers_leave_native_boundary_callable(self):
        mesh = MeshData(
            vertices=[
                (0.0, 0.0, 0.0),
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
            ],
            faces=[(0, 1, 2)],
            metadata={},
        )
        self.assertTrue(ost_geometry.is_valid(mesh))
        featured = ost_geometry.extract_feature_edges(mesh, 0.1)
        self.assertEqual(featured["vertices"], mesh.vertices)
        self.assertEqual(featured["faces"], mesh.faces)
        self.assertEqual(
            {tuple(edge) for edge in featured["edges"]},
            {(0, 1), (0, 2), (1, 2)},
        )


class NativePolygonTriangulationTests(unittest.TestCase):
    OUTLINE = ((0.0, 0.0), (10.0, 0.0), (10.0, 6.0), (0.0, 6.0))
    HOLES = (
        ((1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)),
        ((4.0, 1.0), (5.0, 1.0), (5.0, 2.0), (4.0, 2.0)),
    )

    def test_every_vertex_of_collinear_rings_is_used(self):
        for outline in (self.OUTLINE, self.OUTLINE[::-1]):
            for holes in (self.HOLES, [hole[::-1] for hole in self.HOLES]):
                with self.subTest(outline=outline[1], hole=holes[0][1]):
                    rings = [outline, *holes]
                    points = [point for ring in rings for point in ring]
                    triangles = ost_geometry.triangulate_polygon(rings)
                    self.assertEqual(len(triangles), 14)
                    self.assertEqual(
                        {index for triangle in triangles for index in triangle},
                        set(range(12)),
                    )
                    area = sum(
                        (points[b][0] - points[a][0]) * (points[c][1] - points[a][1])
                        - (points[c][0] - points[a][0]) * (points[b][1] - points[a][1])
                        for a, b, c in triangles
                    )
                    self.assertAlmostEqual(area / 2.0, 58.0)

    def test_a_ring_needs_three_points(self):
        with self.assertRaises(ValueError):
            ost_geometry.triangulate_polygon([self.OUTLINE, [(1.0, 1.0), (2.0, 1.0)]])
        self.assertEqual(ost_geometry.triangulate_polygon([]), [])
