import math
import unittest
from collections import Counter
from unittest.mock import patch

from ost_visualizer.domain.entities import shape as shapes
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.presentation.visualization.core.boolean_operations import (
    apply_boolean_operations,
    boolean_union,
)
from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData
from ost_visualizer.presentation.visualization.meshing.mesh_factory import MeshFactory
from tests.presentation.visualization.meshing.page_flip_support import _page_info


class BooleanMeshMetadataTests(unittest.TestCase):
    def test_remaining_boolean_wrapper_preserves_face_orientation_and_metadata(self):
        first = MeshData(
            vertices=[(0.0, 0.0, 0.0)],
            faces=[(0, 0, 0)],
            metadata={"source": "first"},
        )
        second = MeshData(
            vertices=[(1.0, 1.0, 1.0)],
            faces=[(0, 0, 0)],
            metadata={"source": "second"},
        )
        native_result = {
            "vertices": [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
            "faces": [[0, 1, 2]],
            "edges": [[0, 1]],
            "metadata": {"native": True},
        }
        original_metadata = {"source": "preserved"}
        with patch(
            "ost_visualizer.presentation.visualization.core.boolean_operations.ost_geometry.boolean_union",
            return_value=native_result,
        ) as native_union:
            result = boolean_union(first, second, original_metadata)
        native_union.assert_called_once_with(first, second)
        self.assertIsNotNone(result)
        self.assertEqual(
            result.vertices, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
        )
        self.assertEqual(result.faces, [[0, 1, 2]])
        self.assertEqual(result.edges, [[0, 1]])
        self.assertEqual(result.metadata, {"source": "preserved", "native": True})
        self.assertEqual(original_metadata, {"source": "preserved"})

    def test_boolean_union_returns_none_when_native_returns_none(self):
        first = MeshData(vertices=[(0.0, 0.0, 0.0)], faces=[(0, 0, 0)])
        second = MeshData(vertices=[(1.0, 1.0, 1.0)], faces=[(0, 0, 0)])
        with patch(
            "ost_visualizer.presentation.visualization.core.boolean_operations.ost_geometry.boolean_union",
            return_value=None,
        ):
            self.assertIsNone(boolean_union(first, second, {"source": "preserved"}))

    def test_boolean_union_logs_and_returns_none_when_native_raises(self):
        first = MeshData(vertices=[(0.0, 0.0, 0.0)], faces=[(0, 0, 0)])
        second = MeshData(vertices=[(1.0, 1.0, 1.0)], faces=[(0, 0, 0)])
        with (
            patch(
                "ost_visualizer.presentation.visualization.core.boolean_operations.ost_geometry.boolean_union",
                side_effect=RuntimeError("manifold failed"),
            ),
            self.assertLogs(
                "ost_visualizer.presentation.visualization.core.boolean_operations",
                level="ERROR",
            ) as logs,
        ):
            result = boolean_union(first, second)
        self.assertIsNone(result)
        self.assertIn("manifold failed", logs.output[0])


class BooleanRuleContractTests(unittest.TestCase):
    native = (
        "ost_visualizer.presentation.visualization.core.boolean_operations."
        "ost_geometry.apply_boolean_operations"
    )

    def test_mesh_without_condition_type_is_rejected_naming_the_takeoff(self):
        mesh = MeshData(vertices=[(0.0, 0.0, 0.0)] * 3, faces=[(0, 1, 2)])
        typed = {"IsNegativeQuantity": False, "condition_type": 2, "takeoff_uid": "a"}
        untyped_negative = {"IsNegativeQuantity": True, "takeoff_uid": "b"}
        untyped_positive = {"IsNegativeQuantity": False, "takeoff_uid": "c"}
        for batch, missing in (
            ([(mesh, typed), (mesh, untyped_negative)], "b"),
            ([(mesh, untyped_positive)], "c"),
        ):
            with self.subTest(missing=missing):
                with (
                    patch(self.native) as native,
                    self.assertRaisesRegex(
                        ValueError, f"condition_type.*takeoff {missing}$"
                    ),
                ):
                    apply_boolean_operations(batch)
                native.assert_not_called()

    def test_typed_meshes_reach_the_native_rule(self):
        mesh = MeshData(vertices=[(0.0, 0.0, 0.0)] * 3, faces=[(0, 1, 2)])
        positive = {
            "IsNegativeQuantity": False,
            "condition_type": 2,
            "takeoff_uid": "a",
        }
        negative = {"IsNegativeQuantity": True, "condition_type": 3, "takeoff_uid": "b"}
        with patch(self.native, return_value=[]) as native:
            self.assertEqual(
                apply_boolean_operations([(mesh, positive), (mesh, negative)]), []
            )
        native.assert_called_once_with([(mesh, positive), (mesh, negative)])

    def test_an_empty_batch_gives_an_empty_result(self):
        self.assertEqual(apply_boolean_operations([]), [])

    def test_a_failed_cut_is_logged_and_keeps_every_positive_uncut(self):
        meshes = [
            MeshData(vertices=[(x, 0.0, 0.0)] * 3, faces=[(0, 1, 2)]) for x in range(3)
        ]
        first = {"IsNegativeQuantity": False, "condition_type": 2, "takeoff_uid": "a"}
        negative = {"IsNegativeQuantity": True, "condition_type": 2, "takeoff_uid": "b"}
        unmarked = {"condition_type": 2, "takeoff_uid": "c"}
        with (
            patch(self.native, side_effect=RuntimeError("manifold failed")),
            self.assertLogs(
                "ost_visualizer.presentation.visualization.core.boolean_operations",
                level="ERROR",
            ) as logs,
        ):
            results = apply_boolean_operations(
                list(zip(meshes, (first, negative, unmarked), strict=True))
            )
        self.assertEqual(len(logs.output), 1)
        self.assertIn("manifold failed", logs.output[0])
        self.assertEqual(results, [(meshes[0], first), (meshes[2], unmarked)])
        self.assertIs(results[0][0], meshes[0])
        self.assertIs(results[1][0], meshes[2])


def _signed_volume(mesh):
    total = 0.0
    for a, b, c in mesh.faces:
        ax, ay, az = mesh.vertices[a]
        bx, by, bz = mesh.vertices[b]
        cx, cy, cz = mesh.vertices[c]
        total += (
            ax * (by * cz - bz * cy)
            - ay * (bx * cz - bz * cx)
            + az * (bx * cy - by * cx)
        ) / 6.0
    return total


class UncutPositiveWindingTests(unittest.TestCase):
    def setUp(self):

        self.factory = MeshFactory(OSTCoordinateSystem(_page_info()))

    def _mesh(self, condition, position, negative=False):
        return self.factory.create_mesh_for_takeoff(
            Takeoff(
                uid="n" if negative else "t",
                condition_uid=condition.uid,
                position=position,
                is_negative=negative,
            ),
            condition,
        )

    def _negative(self, condition_type, position, z_value=-20.0):
        block = Condition(
            uid="n",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.SQUARE,
            width=1.0,
            depth=1.0,
            height=50.0,
            display_size=100.0,
        )
        block.z_value = z_value
        return (
            self._mesh(block, position, negative=True),
            {"IsNegativeQuantity": True, "condition_type": condition_type},
        )

    @staticmethod
    def _touching_negative(mesh, condition_type, before=False):
        x_values = [vertex[0] for vertex in mesh.vertices]
        x0 = min(x_values) - 5.0 if before else max(x_values)
        y_values = [vertex[1] for vertex in mesh.vertices]
        z_values = [vertex[2] for vertex in mesh.vertices]
        y0, y1, z0, z1 = min(y_values), max(y_values), min(z_values), max(z_values)
        vertices = [
            (x, y, z)
            for z in (z0, z1)
            for x, y in ((x0, y0), (x0 + 5.0, y0), (x0 + 5.0, y1), (x0, y1))
        ]
        faces = [
            (0, 2, 1),
            (0, 3, 2),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (1, 2, 6),
            (1, 6, 5),
            (2, 3, 7),
            (2, 7, 6),
            (3, 0, 4),
            (3, 4, 7),
        ]
        return (
            MeshData(vertices=vertices, faces=faces),
            {"IsNegativeQuantity": True, "condition_type": condition_type},
        )

    def _cases(self):
        wall = Condition(
            uid="wall", condition_type=Condition.TYPE_LINEAR, height=10.0, thickness=2.0
        )
        rhombus = Condition(
            uid="rhombus",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.RHOMBUS,
            width=20.0,
            depth=12.0,
            height=10.0,
            display_size=100.0,
        )
        return (
            ("wall", wall, [1.0, 1.0, 4.0, 1.0], [2.5, 1.0]),
            ("rhombus", rhombus, [2.0, 2.0], [2.0, 2.0]),
        )

    def test_an_uncut_positive_keeps_its_winding_when_the_scene_holds_a_negative(
        self,
    ):
        for name, condition, position, _inside in self._cases():
            mesh = self._mesh(condition, position)
            meta = {
                "IsNegativeQuantity": False,
                "condition_type": condition.condition_type,
            }
            ((alone, _),) = apply_boolean_operations([(mesh, dict(meta))])
            for label, negative in (
                (
                    "other type",
                    self._negative((condition.condition_type + 1) % 4, [900.0, 900.0]),
                ),
                (
                    "same type, apart",
                    self._negative(condition.condition_type, [900.0, 900.0]),
                ),
                (
                    "other type, overlapping",
                    self._negative((condition.condition_type + 1) % 4, _inside),
                ),
                (
                    "same type, above",
                    self._negative(condition.condition_type, _inside, 500.0),
                ),
                (
                    "same type, empty",
                    (
                        MeshData(vertices=[], faces=[]),
                        {
                            "IsNegativeQuantity": True,
                            "condition_type": condition.condition_type,
                        },
                    ),
                ),
                (
                    "same type, touching the end",
                    self._touching_negative(mesh, condition.condition_type),
                ),
                (
                    "same type, touching the start",
                    self._touching_negative(
                        mesh, condition.condition_type, before=True
                    ),
                ),
            ):
                with (
                    self.subTest(mesh=name, negative=label),
                    self.assertNoLogs(
                        "ost_visualizer.presentation.visualization.core.boolean_operations",
                        level="ERROR",
                    ),
                ):
                    ((uncut, _),) = apply_boolean_operations(
                        [(mesh, dict(meta)), negative]
                    )
                    self.assertEqual(
                        [tuple(face) for face in uncut.faces],
                        [tuple(face) for face in alone.faces],
                    )
                    self.assertEqual(uncut.vertices, alone.vertices)
                    self.assertAlmostEqual(_signed_volume(uncut), _signed_volume(alone))

    def test_a_cut_positive_comes_out_outward(self):
        for name, condition, position, inside in self._cases():
            with self.subTest(mesh=name):
                mesh = self._mesh(condition, position)
                meta = {
                    "IsNegativeQuantity": False,
                    "condition_type": condition.condition_type,
                }
                ((cut, _),) = apply_boolean_operations(
                    [(mesh, meta), self._negative(condition.condition_type, inside)]
                )
                self.assertGreater(_signed_volume(cut), 0.0)
                self.assertLess(_signed_volume(cut), _signed_volume(mesh))

    def test_an_empty_positive_does_not_break_the_batch(self):
        _name, condition, position, inside = self._cases()[0]
        mesh = self._mesh(condition, position)
        meta = {"IsNegativeQuantity": False, "condition_type": condition.condition_type}
        empty = MeshData(vertices=[], faces=[])
        with self.assertNoLogs(
            "ost_visualizer.presentation.visualization.core.boolean_operations",
            level="ERROR",
        ):
            results = apply_boolean_operations(
                [
                    (
                        empty,
                        {
                            "IsNegativeQuantity": False,
                            "condition_type": condition.condition_type,
                        },
                    ),
                    (mesh, meta),
                    self._negative(condition.condition_type, inside),
                ]
            )
        self.assertIs(results[-1][1], meta)
        self.assertGreater(_signed_volume(results[-1][0]), 0.0)

    def test_an_uncut_positive_after_a_consumed_one_keeps_its_own_winding(self):
        _name, wall, wall_position, _inside = self._cases()[0]
        _name, rhombus, rhombus_position, _inside = self._cases()[1]
        consumed = self._mesh(wall, wall_position)
        uncut = self._mesh(rhombus, rhombus_position)
        swallow = Condition(
            uid="n",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.SQUARE,
            width=40.0,
            depth=40.0,
            height=100.0,
            display_size=100.0,
        )
        swallow.z_value = -50.0
        negative = (
            self._mesh(swallow, [2.5, 1.0], negative=True),
            {"IsNegativeQuantity": True, "condition_type": wall.condition_type},
        )
        uncut_meta = {
            "IsNegativeQuantity": False,
            "condition_type": rhombus.condition_type,
        }
        results = apply_boolean_operations(
            [
                (
                    consumed,
                    {
                        "IsNegativeQuantity": False,
                        "condition_type": wall.condition_type,
                    },
                ),
                (uncut, uncut_meta),
                negative,
            ]
        )
        self.assertEqual(len(results), 1)
        self.assertIs(results[0][0], uncut)
        self.assertIs(results[0][1], uncut_meta)


def _open_edges(mesh):
    edges = Counter(
        (face[index], face[(index + 1) % 3])
        for face in mesh.faces
        for index in range(3)
    )
    return [edge for edge in edges if edges[edge] != edges[edge[::-1]]]


def _square(x, y, side):
    return [(x, y), (x + side, y), (x + side, y + side), (x, y + side)]


_SLAB = [(0, 0), (100, 0), (100, 60), (0, 60)]
_L_SLAB = [(0, 0), (100, 0), (100, 60), (50, 60), (50, 40), (0, 40)]
_T_SLAB = [
    (0, 0),
    (100, 0),
    (100, 20),
    (65, 20),
    (65, 60),
    (30, 60),
    (30, 20),
    (0, 20),
]
_OPENING = _square(70, 20, 20)


class SlabCutVolumeTests(unittest.TestCase):
    CASES = (
        ("no hole", _SLAB, [], _OPENING, [], 33600),
        ("one hole", _SLAB, [_square(10, 10, 10)], _OPENING, [], 33000),
        (
            "two holes in line",
            _SLAB,
            [_square(10, 10, 10), _square(40, 10, 10)],
            _OPENING,
            [],
            32400,
        ),
        (
            "hole in line with an outline corner",
            _L_SLAB,
            [_square(20, 30, 10)],
            _OPENING,
            [],
            27000,
        ),
        (
            "outline that repeats its first point",
            [*_SLAB, _SLAB[0]],
            [],
            _OPENING,
            [],
            33600,
        ),
        (
            "holes that share an edge",
            _SLAB,
            [_square(10, 10, 10), _square(20, 10, 10)],
            _OPENING,
            [],
            32400,
        ),
        (
            "hole on the outline",
            _SLAB,
            [_square(0, 10, 10)],
            _OPENING,
            [],
            33000,
        ),
        (
            "negative that touches the hole",
            _SLAB,
            [_square(60, 20, 10)],
            _OPENING,
            [],
            33000,
        ),
        (
            "negative with two holes in line",
            _SLAB,
            [],
            [(60, 10), (95, 10), (95, 50), (60, 50)],
            [_square(65, 20, 5), _square(80, 20, 5)],
            27900,
        ),
        (
            "negative over a corner and part of a hole",
            _T_SLAB,
            [
                [(45, 30), (55, 30), (55, 25), (45, 25)],
                [(75, 5), (95, 5), (95, 10), (75, 10)],
            ],
            [(50, 20), (80, 20), (80, 30), (50, 30)],
            [],
            18750,
        ),
        (
            "negative along the outline",
            _SLAB[::-1],
            [[(15, 25), (25, 25), (25, 10), (15, 10)]],
            [(70, 50), (95, 50), (95, 60), (70, 60)],
            [],
            33600,
        ),
        (
            "negative that starts in line with a hole and leaves the slab",
            [(0, 0), (0, 60), (100, 60), (100, 0), (100, 0)],
            [[(65, 30), (85, 30), (85, 35), (65, 35)]],
            [(90, 30), (120, 30), (120, 70), (90, 70)],
            [],
            33600,
        ),
    )

    def _slab(self, outline, holes, angle, offset, depth=None):
        cosine, sine = math.cos(angle), math.sin(angle)

        def placed(points):
            return [
                (x * cosine - y * sine + offset[0], x * sine + y * cosine + offset[1])
                for x, y in points
            ]

        return MeshFactory(OSTCoordinateSystem()).create_mesh_for_takeoff(
            Takeoff(
                uid="p" if depth is None else "n",
                condition_uid="slab",
                position=[value for point in placed(outline) for value in point],
                is_negative=depth is not None,
            ),
            Condition(
                uid="slab",
                condition_type=Condition.TYPE_AREA,
                thickness=6.0 if depth is None else depth,
                z_value=0.0 if depth is None else (6.0 - depth) / 2.0,
            ),
            [placed(hole) for hole in holes] or None,
        )

    def test_a_negative_is_cut_from_a_slab_wherever_its_holes_lie(self):
        for name, outline, holes, opening, opening_holes, volume in self.CASES:
            for angle, offset, depth in (
                (0.0, (0, 0), 6.0),
                (0.0, (-250, 730), 8.0),
                (math.pi / 2, (0, 0), 6.0),
                (math.pi, (120, 60), 8.0),
                (0.3, (0, 0), 6.0),
                (0.3, (0, 0), 8.0),
            ):
                with self.subTest(slab=name, angle=angle, offset=offset, depth=depth):
                    slab = self._slab(outline, holes, angle, offset)
                    negative = self._slab(opening, opening_holes, angle, offset, depth)
                    ((cut, _),) = apply_boolean_operations(
                        [
                            (
                                slab,
                                {
                                    "IsNegativeQuantity": False,
                                    "condition_type": Condition.TYPE_AREA,
                                },
                            ),
                            (
                                negative,
                                {
                                    "IsNegativeQuantity": True,
                                    "condition_type": Condition.TYPE_AREA,
                                },
                            ),
                        ]
                    )
                    self.assertAlmostEqual(_signed_volume(cut), volume, delta=1.0)
                    self.assertEqual(_open_edges(cut), [])

    def test_a_negative_listed_before_the_slab_is_cut_from_it(self):
        ((cut, _),) = apply_boolean_operations(
            [
                (
                    self._slab(_OPENING, [], 0.0, (0, 0), 8.0),
                    {
                        "IsNegativeQuantity": True,
                        "condition_type": Condition.TYPE_AREA,
                    },
                ),
                (
                    self._slab(_SLAB, [], 0.0, (0, 0)),
                    {
                        "IsNegativeQuantity": False,
                        "condition_type": Condition.TYPE_AREA,
                    },
                ),
            ]
        )
        self.assertAlmostEqual(_signed_volume(cut), 33600, delta=1.0)

    def test_a_cut_that_is_not_possible_is_logged_with_the_takeoff(self):
        slab = self._slab(_SLAB, [], 0.0, (0, 0))
        opening = self._slab(_OPENING, [], 0.0, (0, 0), 8.0)
        for name, open_slab, open_negative in (
            ("slab", True, False),
            ("negative", False, True),
        ):
            with self.subTest(open_mesh=name):
                meshes = [
                    MeshData(mesh.vertices, mesh.faces[1:] if is_open else mesh.faces)
                    for mesh, is_open in (
                        (slab, open_slab),
                        (opening, open_negative),
                    )
                ]
                with self.assertLogs(
                    "ost_visualizer.presentation.visualization.core.boolean_operations",
                    level="WARNING",
                ) as logs:
                    ((result, _),) = apply_boolean_operations(
                        [
                            (
                                meshes[0],
                                {
                                    "IsNegativeQuantity": False,
                                    "condition_type": Condition.TYPE_AREA,
                                    "takeoff_uid": "slab-7",
                                },
                            ),
                            (
                                meshes[1],
                                {
                                    "IsNegativeQuantity": True,
                                    "condition_type": Condition.TYPE_AREA,
                                    "takeoff_uid": "n",
                                },
                            ),
                        ]
                    )
                self.assertEqual(len(logs.records), 1)
                self.assertEqual(logs.records[0].levelname, "WARNING")
                self.assertIn("slab-7", logs.output[0])
                self.assertEqual(len(result.faces), len(meshes[0].faces))
                self.assertNotIn("cut_refused", result.metadata)

    def test_a_slab_is_a_closed_outward_mesh_whichever_way_its_rings_run(self):
        for name, outline, holes, opening, opening_holes, _volume in self.CASES:
            for part, ring, part_holes in (
                ("slab", outline, holes),
                ("slab, outline reversed", outline[::-1], holes),
                ("slab, holes reversed", outline, [hole[::-1] for hole in holes]),
                ("negative", opening, opening_holes),
            ):
                with self.subTest(slab=name, part=part):
                    mesh = self._slab(ring, part_holes, 0.0, (0, 0))
                    self.assertEqual(_open_edges(mesh), [])
                    self.assertGreater(_signed_volume(mesh), 0.0)

    def test_every_slab_around_a_cut_one_is_kept_and_nothing_is_reported(self):
        slab = self._slab(_SLAB, [], 0.0, (0, 0))
        far = [(x + 500, y) for x, y in _SLAB]
        farther = [(x + 900, y) for x, y in _SLAB]
        opening = self._slab(_OPENING, [], 0.0, (0, 0), 8.0)
        meshes = [
            (
                mesh,
                {
                    "IsNegativeQuantity": uid == "n",
                    "condition_type": Condition.TYPE_AREA,
                    "takeoff_uid": uid,
                },
            )
            for uid, mesh in (
                ("far", self._slab(far, [], 0.0, (0, 0))),
                ("cut", slab),
                ("farther", self._slab(farther, [], 0.0, (0, 0))),
                ("n", opening),
            )
        ]
        with self.assertNoLogs(
            "ost_visualizer.presentation.visualization.core.boolean_operations",
            level="WARNING",
        ):
            results = apply_boolean_operations(meshes)
        self.assertEqual(
            [meta["takeoff_uid"] for _, meta in results], ["far", "cut", "farther"]
        )
        self.assertLess(_signed_volume(results[1][0]), _signed_volume(slab))
