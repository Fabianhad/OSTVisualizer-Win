import unittest
from unittest.mock import patch

from ost_visualizer.domain.entities import shape as shapes
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.uom_service import calculate_polygon_area
from ost_visualizer.presentation.visualization.core.geometry.takeoff_geometry import (
    compute_takeoff_footprint_vertices,
)
from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData
from ost_visualizer.presentation.visualization.meshing.mesh_factory import MeshFactory
from tests.presentation.visualization.meshing.page_flip_support import (
    _area_mesh as _page_flip_support__area_mesh,
    _xy_bounds as _page_flip_support__xy_bounds,
)
from tests.presentation.visualization.renderers.threejs.export_support import (
    _IdentityMeshCoordinateSystem as _export_support__IdentityMeshCoordinateSystem,
)


def _footprint(mesh):
    return sorted(
        (round(v[0], 6), round(v[1], 6), round(v[2], 6)) for v in mesh.vertices
    )


def _signed_volume(mesh):
    total = 0.0
    for a, b, c in mesh.faces:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (
            mesh.vertices[a],
            mesh.vertices[b],
            mesh.vertices[c],
        )
        total += (
            ax * (by * cz - bz * cy)
            - ay * (bx * cz - bz * cx)
            + az * (bx * cy - by * cx)
        ) / 6.0
    return total


class MeshFactoryPageFlipTests(unittest.TestCase):
    def test_horizontal_flip_mirrors_asymmetric_area_mesh_and_toggles_off(self):
        baseline_takeoff, baseline_position, baseline = _page_flip_support__area_mesh()
        flipped_takeoff, flipped_position, flipped = _page_flip_support__area_mesh(
            flip_x=True
        )
        toggled_off_takeoff, toggled_off_position, toggled_off = (
            _page_flip_support__area_mesh()
        )
        self.assertEqual(
            _page_flip_support__xy_bounds(baseline), (-2.5, -1.0, 1.0, 2.0)
        )
        self.assertEqual(_page_flip_support__xy_bounds(flipped), (-9.0, -7.5, 1.0, 2.0))
        self.assertEqual(
            _page_flip_support__xy_bounds(toggled_off),
            _page_flip_support__xy_bounds(baseline),
        )
        self.assertEqual(baseline_takeoff.position, baseline_position)
        self.assertEqual(flipped_takeoff.position, flipped_position)
        self.assertEqual(toggled_off_takeoff.position, toggled_off_position)
        # A flip mirrors about the page width (10 in): x' = -10 - x, y and z unchanged.
        self.assertEqual(
            _footprint(flipped),
            sorted((round(-10.0 - x, 6), y, z) for x, y, z in _footprint(baseline)),
        )
        self.assertEqual(_footprint(toggled_off), _footprint(baseline))
        # Mirroring must not turn the shell inside out.
        self.assertAlmostEqual(_signed_volume(flipped), _signed_volume(baseline))
        self.assertAlmostEqual(_signed_volume(baseline), 1.25)

    def test_vertical_and_combined_flips_mirror_asymmetric_area_mesh(self):
        baseline_takeoff, baseline_position, baseline = _page_flip_support__area_mesh()
        vertical_takeoff, vertical_position, vertical = _page_flip_support__area_mesh(
            flip_y=True
        )
        combined_takeoff, combined_position, combined = _page_flip_support__area_mesh(
            flip_x=True, flip_y=True
        )
        self.assertEqual(
            _page_flip_support__xy_bounds(baseline), (-2.5, -1.0, 1.0, 2.0)
        )
        self.assertEqual(
            _page_flip_support__xy_bounds(vertical), (-2.5, -1.0, 3.0, 4.0)
        )
        self.assertEqual(
            _page_flip_support__xy_bounds(combined), (-9.0, -7.5, 3.0, 4.0)
        )
        self.assertEqual(vertical_takeoff.position, vertical_position)
        self.assertEqual(combined_takeoff.position, combined_position)
        # y mirrors about the page height (5 in): y' = 5 - y; x mirrors as x' = -10 - x.
        base_footprint = _footprint(baseline)
        self.assertEqual(
            _footprint(vertical),
            sorted((x, round(5.0 - y, 6), z) for x, y, z in base_footprint),
        )
        self.assertEqual(
            _footprint(combined),
            sorted(
                (round(-10.0 - x, 6), round(5.0 - y, 6), z)
                for x, y, z in base_footprint
            ),
        )
        for mirrored in (vertical, combined):
            self.assertAlmostEqual(_signed_volume(mirrored), _signed_volume(baseline))
        self.assertEqual(
            calculate_polygon_area(
                list(zip(baseline_position[::2], baseline_position[1::2], strict=False))
            ),
            calculate_polygon_area(
                list(zip(vertical_position[::2], vertical_position[1::2], strict=False))
            ),
        )
        self.assertEqual(baseline_takeoff.position, baseline_position)


class ThreejsExportLayerTests(unittest.TestCase):
    def test_square_count_mesh_uses_same_display_scaled_footprint_as_2d(self):
        condition = Condition(
            uid="square-count",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.SQUARE,
            width=20.0,
            depth=12.0,
            height=10.0,
            display_size=175.0,
        )
        takeoff = Takeoff(
            uid="count-1",
            condition_uid=condition.uid,
            position=[10.0, 20.0],
        )
        mesh = MeshFactory(
            _export_support__IdentityMeshCoordinateSystem()
        ).create_mesh_for_takeoff(
            takeoff,
            condition,
        )
        self.assertIsNotNone(mesh)
        x_values = [vertex[0] for vertex in mesh.vertices]
        y_values = [vertex[1] for vertex in mesh.vertices]
        self.assertAlmostEqual(max(x_values) - min(x_values), 35.0)
        self.assertAlmostEqual(max(y_values) - min(y_values), 35.0)
        # Square footprints ignore depth, are centred on the takeoff point, and
        # the 175% display size also scales the height (10 * 1.75).
        self.assertEqual(
            sorted(set(_footprint(mesh))),
            [
                (-7.5, 2.5, 0.0),
                (-7.5, 2.5, 17.5),
                (-7.5, 37.5, 0.0),
                (-7.5, 37.5, 17.5),
                (27.5, 2.5, 0.0),
                (27.5, 2.5, 17.5),
                (27.5, 37.5, 0.0),
                (27.5, 37.5, 17.5),
            ],
        )
        footprint_2d = compute_takeoff_footprint_vertices(
            takeoff, condition, None, 0.1, 0.1
        )
        self.assertEqual(
            (
                min(x for x, _y in footprint_2d),
                max(x for x, _y in footprint_2d),
                min(y for _x, y in footprint_2d),
                max(y for _x, y in footprint_2d),
            ),
            (min(x_values), max(x_values), min(y_values), max(y_values)),
        )


class MeshFactoryDropStubUnionTests(unittest.TestCase):
    union_target = (
        "ost_visualizer.presentation.visualization.meshing.mesh_factory.boolean_union"
    )
    logger_name = "ost_visualizer.presentation.visualization.meshing.mesh_factory"

    @staticmethod
    def _wall_condition(with_drop):
        return Condition(
            uid="wall",
            condition_type=Condition.TYPE_LINEAR,
            height=10.0,
            thickness=2.0,
            drop_run=with_drop,
            drop_value=4.0 if with_drop else 0.0,
        )

    @staticmethod
    def _wall_takeoffs():
        return {
            "straight": Takeoff(
                uid="wall-straight", condition_uid="wall", position=[0, 0, 100, 0]
            ),
            "curved": Takeoff(
                uid="wall-curved",
                condition_uid="wall",
                position=[0, 0, 100, 0, 50, 20],
                curve=0,
            ),
        }

    def _factory(self):
        return MeshFactory(_export_support__IdentityMeshCoordinateSystem())

    def _plain_wall(self, takeoff):
        return self._factory().create_mesh_for_takeoff(
            takeoff, self._wall_condition(with_drop=False)
        )

    def test_failed_or_empty_union_keeps_the_plain_wall_and_warns_with_the_uid(self):
        failures = {
            "returns None": {"return_value": None},
            "raises": {"side_effect": RuntimeError("manifold failed")},
            "returns empty": {"return_value": MeshData(vertices=[], faces=[])},
        }
        for shape, takeoff in self._wall_takeoffs().items():
            plain = self._plain_wall(takeoff)
            self.assertTrue(plain.faces)
            for failure, behaviour in failures.items():
                with self.subTest(shape=shape, failure=failure):
                    with (
                        patch(self.union_target, **behaviour) as union,
                        self.assertLogs(self.logger_name, "WARNING") as logs,
                    ):
                        mesh = self._factory().create_mesh_for_takeoff(
                            takeoff, self._wall_condition(with_drop=True)
                        )
                    union.assert_called_once()
                    self.assertIsNotNone(mesh)
                    self.assertEqual(mesh.vertices, plain.vertices)
                    self.assertEqual(mesh.faces, plain.faces)
                    self.assertEqual(len(logs.records), 1)
                    self.assertEqual(logs.records[0].levelname, "WARNING")
                    self.assertIn(takeoff.uid, logs.records[0].getMessage())
                    exc_info = logs.records[0].exc_info
                    if failure == "raises":
                        self.assertIsInstance(exc_info[1], RuntimeError)
                        self.assertEqual(str(exc_info[1]), "manifold failed")
                    else:
                        self.assertIsNone(exc_info)

    def test_successful_union_returns_the_combined_mesh_without_warning(self):
        combined = MeshData(vertices=[(0.0, 0.0, 0.0)] * 3, faces=[(0, 1, 2)])
        for shape, takeoff in self._wall_takeoffs().items():
            with self.subTest(shape=shape):
                with (
                    patch(self.union_target, return_value=combined) as union,
                    self.assertNoLogs(self.logger_name, "WARNING"),
                ):
                    mesh = self._factory().create_mesh_for_takeoff(
                        takeoff, self._wall_condition(with_drop=True)
                    )
                self.assertIs(mesh, combined)
                wall, stub, metadata = union.call_args.args
                self.assertEqual(wall.faces, self._plain_wall(takeoff).faces)
                self.assertTrue(stub.faces)
                self.assertIs(metadata, wall.metadata)


def _mesh_summary(mesh):
    xs = [vertex[0] for vertex in mesh.vertices]
    ys = [vertex[1] for vertex in mesh.vertices]
    zs = [vertex[2] for vertex in mesh.vertices]
    return (
        len(mesh.vertices),
        len(mesh.faces),
        round(sum(xs), 6),
        round(sum(ys), 6),
        round(sum(zs), 6),
        round(min(zs), 6),
        round(max(zs), 6),
        mesh.metadata.get("type"),
    )


_WALL_AND_STUB_SUMMARIES = {
    ("straight", 4.0, 0.0, 0.0, False): (
        (8, 12, 400.0, 0.0, 64.0, 3.0, 13.0, "linear"),
        (8, 12, 792.0, 0.0, 120.0, 13.0, 17.0, "drop_stub"),
    ),
    ("straight", 4.0, 0.0, 0.0, True): (
        (8, 12, 400.0, 0.0, -16.0, -7.0, 3.0, "linear"),
        (8, 12, 792.0, 0.0, 40.0, 3.0, 7.0, "drop_stub"),
    ),
    ("straight", 4.0, 1.0, 12.0, False): (
        (8, 12, 400.0, 0.0, 97.333333, 3.0, 21.333333, "linear"),
        (8, 12, 792.0, 0.0, 186.0, 21.166667, 25.333333, "drop_stub"),
    ),
    ("straight", 4.0, 1.0, 12.0, True): (
        (8, 12, 400.0, 0.0, 17.333333, -7.0, 11.333333, "linear"),
        (8, 12, 792.0, 0.0, 106.0, 11.166667, 15.333333, "drop_stub"),
    ),
    ("straight", 4.0, -1.0, 12.0, False): (
        (8, 12, 400.0, 0.0, 97.333333, 3.0, 21.333333, "linear"),
        (8, 12, 792.0, 0.0, 120.666667, 13.0, 17.166667, "drop_stub"),
    ),
    ("straight", 4.0, -1.0, 12.0, True): (
        (8, 12, 400.0, 0.0, 17.333333, -7.0, 11.333333, "linear"),
        (8, 12, 792.0, 0.0, 40.666667, 3.0, 7.166667, "drop_stub"),
    ),
    ("straight", -4.0, 0.0, 0.0, False): (
        (8, 12, 400.0, 0.0, 64.0, 3.0, 13.0, "linear"),
        (8, 12, 792.0, 0.0, 8.0, -1.0, 3.0, "drop_stub"),
    ),
    ("straight", -4.0, 0.0, 0.0, True): (
        (8, 12, 400.0, 0.0, -16.0, -7.0, 3.0, "linear"),
        (8, 12, 792.0, 0.0, -72.0, -11.0, -7.0, "drop_stub"),
    ),
    ("straight", -4.0, 1.0, 12.0, False): (
        (8, 12, 400.0, 0.0, 97.333333, 3.0, 21.333333, "linear"),
        (8, 12, 792.0, 0.0, 74.0, 7.166667, 11.333333, "drop_stub"),
    ),
    ("straight", -4.0, 1.0, 12.0, True): (
        (8, 12, 400.0, 0.0, 17.333333, -7.0, 11.333333, "linear"),
        (8, 12, 792.0, 0.0, -6.0, -2.833333, 1.333333, "drop_stub"),
    ),
    ("straight", -4.0, -1.0, 12.0, False): (
        (8, 12, 400.0, 0.0, 97.333333, 3.0, 21.333333, "linear"),
        (8, 12, 792.0, 0.0, 8.666667, -1.0, 3.166667, "drop_stub"),
    ),
    ("straight", -4.0, -1.0, 12.0, True): (
        (8, 12, 400.0, 0.0, 17.333333, -7.0, 11.333333, "linear"),
        (8, 12, 792.0, 0.0, -71.333333, -11.0, -6.833333, "drop_stub"),
    ),
    ("curved", 4.0, 0.0, 0.0, False): (
        (100, 196, 5000.0, 1265.270368, 800.0, 3.0, 13.0, "curved"),
        (8, 12, 786.289156, 12.252897, 120.0, 13.0, 17.0, "curved_drop_stub"),
    ),
    ("curved", 4.0, 0.0, 0.0, True): (
        (100, 196, 5000.0, 1265.270368, -200.0, -7.0, 3.0, "curved"),
        (8, 12, 786.289156, 12.252897, 40.0, 3.0, 7.0, "curved_drop_stub"),
    ),
    ("curved", 4.0, 1.0, 12.0, False): (
        (100, 196, 5000.0, 1265.270368, 1216.666667, 3.0, 21.333333, "curved"),
        (
            8,
            12,
            786.289156,
            12.252897,
            185.277778,
            20.986111,
            25.333333,
            "curved_drop_stub",
        ),
    ),
    ("curved", 4.0, 1.0, 12.0, True): (
        (100, 196, 5000.0, 1265.270368, 216.666667, -7.0, 11.333333, "curved"),
        (
            8,
            12,
            786.289156,
            12.252897,
            105.277778,
            10.986111,
            15.333333,
            "curved_drop_stub",
        ),
    ),
    ("curved", 4.0, -1.0, 12.0, False): (
        (100, 196, 5000.0, 1265.270368, 1216.666667, 3.0, 21.333333, "curved"),
        (8, 12, 786.289156, 12.252897, 121.388889, 13.0, 17.347222, "curved_drop_stub"),
    ),
    ("curved", 4.0, -1.0, 12.0, True): (
        (100, 196, 5000.0, 1265.270368, 216.666667, -7.0, 11.333333, "curved"),
        (8, 12, 786.289156, 12.252897, 41.388889, 3.0, 7.347222, "curved_drop_stub"),
    ),
    ("curved", -4.0, 0.0, 0.0, False): (
        (100, 196, 5000.0, 1265.270368, 800.0, 3.0, 13.0, "curved"),
        (8, 12, 786.289156, 12.252897, 8.0, -1.0, 3.0, "curved_drop_stub"),
    ),
    ("curved", -4.0, 0.0, 0.0, True): (
        (100, 196, 5000.0, 1265.270368, -200.0, -7.0, 3.0, "curved"),
        (8, 12, 786.289156, 12.252897, -72.0, -11.0, -7.0, "curved_drop_stub"),
    ),
    ("curved", -4.0, 1.0, 12.0, False): (
        (100, 196, 5000.0, 1265.270368, 1216.666667, 3.0, 21.333333, "curved"),
        (
            8,
            12,
            786.289156,
            12.252897,
            73.277778,
            6.986111,
            11.333333,
            "curved_drop_stub",
        ),
    ),
    ("curved", -4.0, 1.0, 12.0, True): (
        (100, 196, 5000.0, 1265.270368, 216.666667, -7.0, 11.333333, "curved"),
        (
            8,
            12,
            786.289156,
            12.252897,
            -6.722222,
            -3.013889,
            1.333333,
            "curved_drop_stub",
        ),
    ),
    ("curved", -4.0, -1.0, 12.0, False): (
        (100, 196, 5000.0, 1265.270368, 1216.666667, 3.0, 21.333333, "curved"),
        (8, 12, 786.289156, 12.252897, 9.388889, -1.0, 3.347222, "curved_drop_stub"),
    ),
    ("curved", -4.0, -1.0, 12.0, True): (
        (100, 196, 5000.0, 1265.270368, 216.666667, -7.0, 11.333333, "curved"),
        (
            8,
            12,
            786.289156,
            12.252897,
            -70.611111,
            -11.0,
            -6.652778,
            "curved_drop_stub",
        ),
    ),
}


class MeshFactoryWallAndDropStubGeometryTests(unittest.TestCase):
    union_target = MeshFactoryDropStubUnionTests.union_target

    def test_wall_and_drop_stub_follow_drop_sign_slope_and_top_anchor(self):
        positions = {
            "straight": ([0, 0, 100, 0], -1),
            "curved": ([0, 0, 100, 0, 50, 20], 0),
        }
        for key, expected in _WALL_AND_STUB_SUMMARIES.items():
            shape, drop_value, rise, run, is_top = key
            with self.subTest(case=key):
                position, curve = positions[shape]
                condition = Condition(
                    uid="wall",
                    condition_type=Condition.TYPE_LINEAR,
                    height=10.0,
                    thickness=2.0,
                    z_value=3.0,
                    is_top=is_top,
                    rise=rise,
                    run=run,
                    drop_run=True,
                    drop_value=drop_value,
                )
                takeoff = Takeoff(
                    uid="wall-takeoff",
                    condition_uid="wall",
                    position=list(position),
                    curve=curve,
                )
                combined = MeshData(vertices=[(0.0, 0.0, 0.0)] * 3, faces=[(0, 1, 2)])
                with patch(self.union_target, return_value=combined) as union:
                    MeshFactory(
                        _export_support__IdentityMeshCoordinateSystem()
                    ).create_mesh_for_takeoff(takeoff, condition)
                wall, stub, _metadata = union.call_args.args
                self.assertEqual((_mesh_summary(wall), _mesh_summary(stub)), expected)
