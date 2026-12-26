import math
import unittest

from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.ai_changeset import polygon_area, ring_within
from ost_visualizer.domain.services.ai_planar_regions import ring_area
from ost_visualizer.domain.services.ai_polygon_simplify import (
    AREA_TOLERANCE,
    SIMPLIFY_TOLERANCE_IN,
    has_contacts,
    simplify_ring,
    simplify_slab,
    split_at_repeated_corners,
    split_hole_at_repeated_corners,
)

_COLLINEAR_EPSILON = 1e-12


def flat(points):
    return tuple(value for point in points for value in point)


def circle(radius, count, cx=500.0, cy=500.0):
    return flat(
        (
            cx + radius * math.cos(2 * math.pi * i / count),
            cy + radius * math.sin(2 * math.pi * i / count),
        )
        for i in range(count)
    )


SQUARE = flat([(0, 0), (480, 0), (480, 360), (0, 360)])


def _edges(ring):
    points = [(ring[i], ring[i + 1]) for i in range(0, len(ring), 2)]
    return [(points[i], points[(i + 1) % len(points)]) for i in range(len(points))]


def _touch(a, b, c, d):
    def orient(p, q, r):
        value = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(value) < _COLLINEAR_EPSILON else (1 if value > 0 else -1)

    def on(p, q, r):
        return (
            min(p[0], q[0]) - 1e-12 <= r[0] <= max(p[0], q[0]) + 1e-12
            and min(p[1], q[1]) - 1e-12 <= r[1] <= max(p[1], q[1]) + 1e-12
        )

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    if o1 != o2 and o3 != o4:
        return True
    return (
        (o1 == 0 and on(a, b, c))
        or (o2 == 0 and on(a, b, d))
        or (o3 == 0 and on(c, d, a))
        or (o4 == 0 and on(c, d, b))
    )


def contacts(rings):
    found = []
    edges = [
        (r, i, e) for r, ring in enumerate(rings) for i, e in enumerate(_edges(ring))
    ]
    for x in range(len(edges)):
        for y in range(x + 1, len(edges)):
            (r1, i1, (a, b)), (r2, i2, (c, d)) = edges[x], edges[y]
            if r1 == r2:
                count = len(rings[r1]) // 2
                if abs(i1 - i2) in (0, 1, count - 1):
                    continue
            if _touch(a, b, c, d):
                found.append((r1, i1, r2, i2))
    return found


class RepeatedCornerTests(unittest.TestCase):
    ROOM = ((0, 0), (100, 0), (100, 100), (0, 100))

    def split_from_every_start(self, walk):
        for start in range(len(walk)):
            turned = walk[start:] + walk[:start]
            yield split_at_repeated_corners(turned)
            yield split_at_repeated_corners(turned[::-1])

    def test_an_outline_without_repeated_corners_stays_the_same(self):
        self.assertEqual(split_at_repeated_corners(self.ROOM), (self.ROOM, ()))

    def test_a_linked_or_touching_column_becomes_a_hole(self):
        column = ((50, 20), (40, 30), (50, 40), (60, 30))
        for label, walk in {
            "link": (
                (0, 0),
                (50, 0),
                *column,
                (50, 20),
                (50, 0),
                (100, 0),
                (100, 100),
                (0, 100),
            ),
            "corner": (
                (0, 0),
                (50, 0),
                (40, 10),
                (50, 20),
                (60, 10),
                (50, 0),
                (100, 0),
                (100, 100),
                (0, 100),
            ),
        }.items():
            with self.subTest(label):
                for outer, inner in self.split_from_every_start(walk):
                    self.assertEqual(abs(ring_area(outer)), 10000.0)
                    self.assertEqual([abs(ring_area(hole)) for hole in inner], [200.0])
                    self.assertEqual(len(set(outer)), len(outer))

    def test_a_spur_is_left_out(self):
        walk = (*self.ROOM[:2], (150, 0), (100, 0), *self.ROOM[2:])
        for outer, inner in self.split_from_every_start(walk):
            self.assertEqual((abs(ring_area(outer)), inner), (10000.0, ()))

    def test_a_corner_of_a_hole_may_come_again_on_the_outline(self):
        outer = ((0, 0), (100, 0), (100, 100), (0, 100))
        hole = ((0, 0), (100, 100), (90, 50))
        self.assertEqual(split_at_repeated_corners((*hole, *outer)), (outer, (hole,)))

    def test_two_parts_that_meet_in_a_corner_are_not_taken_apart(self):
        walk = ((0, 0), (50, 50), (100, 0), (100, 100), (50, 50), (0, 100))
        self.assertEqual(split_at_repeated_corners(walk[:0]), ((), ()))
        for turned in (walk, walk[::-1]):
            outer, inner = split_at_repeated_corners(turned)
            self.assertEqual((outer, inner), (turned, ()))


class HoleThatTouchesItselfTests(unittest.TestCase):
    LEFT = ((0, 0), (10, 0), (10, 10), (0, 10))
    RIGHT = ((10, 10), (20, 10), (20, 20), (10, 20))

    def assert_split(self, walk, parts):
        for start in range(len(walk)):
            turned = walk[start:] + walk[:start]
            for ring in (turned, turned[::-1]):
                found = split_hole_at_repeated_corners(ring)
                self.assertEqual(
                    sorted(tuple(sorted(set(part))) for part in found),
                    sorted(tuple(sorted(part)) for part in parts),
                )
                for part in found:
                    self.assertEqual(len(set(part)), len(part))

    def test_two_columns_that_share_a_corner_become_two_holes(self):
        walk = ((0, 0), (10, 0), (10, 10), *self.RIGHT[1:], (10, 10), (0, 10))
        self.assert_split(walk, (self.LEFT, self.RIGHT))

    def test_two_columns_joined_by_a_line_become_two_holes(self):
        far = ((30, 10), (40, 10), (40, 20), (30, 20))
        walk = ((0, 0), (10, 0), (10, 10), *far, (30, 10), (10, 10), (0, 10))
        self.assert_split(walk, (self.LEFT, far))

    def test_three_columns_in_a_row_become_three_holes(self):
        third = ((20, 20), (30, 20), (30, 30), (20, 30))
        walk = (
            (0, 0),
            (10, 0),
            (10, 10),
            (20, 10),
            *third,
            (20, 20),
            (10, 20),
            (10, 10),
            (0, 10),
        )
        self.assert_split(walk, (self.LEFT, self.RIGHT, third))

    def test_a_hole_that_touches_itself_in_another_way_stays_whole(self):
        for label, walk in {
            "no repeated corner": self.LEFT,
            "pocket on the inner side": (
                (0, 0),
                (50, 0),
                (40, 10),
                (50, 20),
                (60, 10),
                (50, 0),
                (100, 0),
                (100, 100),
                (0, 100),
            ),
            "crossing without a shared corner": ((0, 0), (10, 10), (10, 0), (0, 10)),
            "corner on an edge": ((0, 0), (20, 0), (20, 20), (10, 0), (0, 20)),
            "only a line": ((0, 0), (10, 0), (20, 0), (10, 0)),
            "empty": (),
        }.items():
            with self.subTest(label):
                self.assertEqual(split_hole_at_repeated_corners(walk), (walk,))


class SimplifyRingTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual((SIMPLIFY_TOLERANCE_IN, AREA_TOLERANCE), (0.25, 0.001))

    def test_collinear_and_tiny_wiggles_go_and_corners_stay(self):
        noisy = flat(
            [
                (0, 0),
                (120, 0.1),
                (240, -0.1),
                (480, 0),
                (480, 180),
                (480, 360),
                (240, 360.05),
                (0, 360),
            ]
        )
        self.assertEqual(simplify_ring(noisy), SQUARE)
        self.assertEqual(simplify_ring(SQUARE), SQUARE)

    def test_a_vertex_stays_only_beyond_a_quarter_inch_from_the_line(self):
        for offset, kept in ((0.24, 4), (0.26, 5), (-0.24, 4), (-0.26, 5)):
            corners = [(0, 0), (240, offset), (480, 0), (480, 360), (0, 360)]
            turned = [(7 - y, x - 3) for x, y in corners]
            for ring in (corners, turned):
                with self.subTest(offset=offset, ring=ring):
                    simplified = simplify_ring(flat(ring))
                    expected = ring if kept == len(ring) else [ring[0], *ring[2:]]
                    self.assertEqual(simplified, flat(expected))

    def test_a_ring_of_four_points_loses_its_middle_point(self):
        ring = flat([(0, 0), (240, 0), (480, 0), (0, 360)])
        self.assertEqual(simplify_ring(ring), flat([(0, 0), (480, 0), (0, 360)]))
        self.assertEqual(
            simplify_slab(ring, ()).outline, flat([(0, 0), (480, 0), (0, 360)])
        )

    def test_dense_curves_shrink_within_the_area_limit(self):
        ring = circle(100.0, 5000)
        simplified = simplify_ring(ring)
        self.assertLess(len(simplified) // 2, 400)
        self.assertGreaterEqual(len(simplified) // 2, 3)
        change = abs(abs(polygon_area(simplified)) - abs(polygon_area(ring))) / abs(
            polygon_area(ring)
        )
        self.assertLessEqual(change, AREA_TOLERANCE)

    def test_a_ring_that_cannot_keep_its_area_is_returned_unchanged(self):
        tiny = flat([(0, 0), (0.2, 0), (0.2, 0.2), (0, 0.2)])
        self.assertEqual(simplify_ring(tiny), tiny)
        triangle = flat([(0, 0), (10, 0), (0, 10)])
        self.assertEqual(simplify_ring(triangle), triangle)

    def test_repeated_and_self_touching_vertices_never_divide_by_zero(self):

        rng = NonCryptographicRandom(11)
        for _ in range(300):
            points = [
                (rng.choice((0.0, 5.0, 10.0, 20.0)), rng.choice((0.0, 5.0, 10.0)))
                for _ in range(rng.randint(4, 12))
            ]
            ring = flat(points + points[: rng.randint(0, 3)])
            if polygon_area(ring) == 0.0:
                continue
            simplified = simplify_ring(ring)
            change = abs(abs(polygon_area(simplified)) - abs(polygon_area(ring)))
            self.assertLessEqual(
                change, AREA_TOLERANCE * abs(polygon_area(ring)) + 1e-9
            )

    def test_a_sliver_whose_area_never_holds_keeps_every_vertex(self):
        sliver = flat([(0, 0), (1000, 0), (1000, 0.001), (500, 0.00105), (0, 0.001)])
        self.assertEqual(simplify_ring(sliver), sliver)


class SimplifySlabTests(unittest.TestCase):
    def test_dense_outline_and_holes_are_simplified(self):
        outline = circle(300.0, 6000)
        hole = circle(30.0, 4000)
        result = simplify_slab(outline, (hole,))
        self.assertLess(len(result.outline) // 2, 2000)
        self.assertEqual(len(result.holes), 1)
        self.assertLess(len(result.holes[0]) // 2, 2000)
        self.assertEqual(result.outline_vertices, (6000, len(result.outline) // 2))
        self.assertEqual(result.hole_vertices, (4000, len(result.holes[0]) // 2))
        self.assertEqual(result.holes_dropped, 0)
        self.assertLessEqual(abs(result.area_change_pct), 0.1)
        before = abs(polygon_area(outline)) - abs(polygon_area(hole))
        after = abs(polygon_area(result.outline)) - abs(polygon_area(result.holes[0]))
        self.assertNotEqual(result.area_change_pct, 0.0)
        self.assertAlmostEqual(
            result.area_change_pct, (after - before) / before * 100.0
        )

    def test_holes_that_cross_the_outline_are_dropped(self):
        inside = flat([(100, 100), (160, 100), (160, 160), (100, 160)])
        crossing = flat([(-10, 200), (50, 200), (50, 250), (-10, 250)])
        result = simplify_slab(SQUARE, (inside, crossing))
        self.assertEqual(result.holes, (inside,))
        self.assertEqual(result.holes_dropped, 1)
        self.assertEqual(result.outline, SQUARE)
        self.assertEqual(result.area_change_pct, 0.0)

    def test_a_hole_is_kept_unsimplified_when_its_simplified_ring_would_cross(self):
        outline = flat([(0, 0), (100, 0), (100, 50), (50, 50), (50, 100), (0, 100)])
        hole = flat(
            [(20, 20), (50.2, 20), (50.2, 49.9), (49.9, 49.9), (49.9, 50.2), (20, 50.2)]
        )
        result = simplify_slab(outline, (hole,))
        self.assertEqual((result.holes, result.holes_dropped), ((hole,), 0))

    def test_simplification_never_makes_an_outline_cross_itself(self):
        slit = flat(
            [
                (0, 0),
                (500, -0.2),
                (1000, 0),
                (1000, 1000),
                (502, 1000),
                (502, -0.1),
                (498, -0.1),
                (498, 1000),
                (0, 1000),
            ]
        )
        self.assertEqual(contacts([slit]), [])
        result = simplify_slab(slit, ())
        self.assertEqual(contacts([result.outline]), [])

    def test_simplified_holes_never_touch_each_other(self):
        outline = flat([(0, 0), (1000, 0), (1000, 1000), (0, 1000)])
        first = flat([(100, 100), (500, 100.2), (900, 100), (900, 600), (100, 600)])
        second = flat([(495, 100.1), (495, 50), (505, 50), (505, 100.1)])
        self.assertEqual(contacts([outline, first, second]), [])
        result = simplify_slab(outline, (first, second))
        self.assertEqual(result.holes_dropped, 0)
        self.assertEqual(contacts([result.outline, *result.holes]), [])

    def test_the_net_area_stays_within_the_limit(self):
        wiggles = [(i * 0.125, -0.045 if i % 2 else 0.045) for i in range(800)]
        outline = flat([*wiggles, (100, 0), (100, 100), (0, 100)])
        hole = flat([(0.5, 0.5), (99.5, 0.5), (99.5, 99.5), (0.5, 99.5)])
        result = simplify_slab(outline, (hole,))
        before = abs(polygon_area(outline)) - abs(polygon_area(hole))
        after = abs(polygon_area(result.outline)) - sum(
            abs(polygon_area(h)) for h in result.holes
        )
        self.assertLessEqual(abs(after - before) / before, AREA_TOLERANCE)
        self.assertLessEqual(abs(result.area_change_pct), AREA_TOLERANCE * 100.0)

    def test_a_hole_that_fits_the_original_outline_is_never_dropped(self):
        outline = flat([(0, 0), (150, -0.2), (1000, 0), (1000, 1000), (0, 1000)])
        hole = flat([(140, -0.1), (160, -0.1), (160, 50), (140, 50)])
        result = simplify_slab(outline, (hole,))
        self.assertEqual((result.holes_dropped, len(result.holes)), (0, 1))
        self.assertEqual(contacts([result.outline, *result.holes]), [])

    def test_each_ring_keeps_its_own_area(self):
        outline = flat([(0, 0), (1000, 0), (1000, 1000), (0, 1000)])
        hole = circle(3.0, 400, cx=500.0, cy=500.0)
        result = simplify_slab(outline, (hole,))
        (simple_hole,) = result.holes
        change = abs(abs(polygon_area(simple_hole)) - abs(polygon_area(hole))) / abs(
            polygon_area(hole)
        )
        self.assertLessEqual(change, AREA_TOLERANCE)

    def test_a_tiny_hole_in_a_shallow_bulge_stays_inside(self):

        outline = flat([(0, 0), (50, -0.2), (100, 0), (100, 100), (0, 100)])
        hole = flat([(49.9, -0.15), (50.1, -0.15), (50.0, -0.12)])
        result = simplify_slab(outline, (hole,))
        self.assertEqual(result.holes_dropped, 0)
        for simple_hole in result.holes:
            self.assertTrue(ring_within(simple_hole, result.outline))

    def test_holes_outside_the_outline_are_dropped(self):
        outside = flat([(600, 100), (700, 100), (700, 200), (600, 200)])
        result = simplify_slab(SQUARE, (outside,))
        self.assertEqual((result.holes, result.holes_dropped), ((), 1))

    def test_hole_counts_add_up_and_each_hole_keeps_its_place(self):
        noisy = flat([(10, 10), (50, 10.01), (90, 10), (90, 90), (10, 90)])
        plain = flat([(110, 10), (150, 10), (150, 50), (110, 50)])
        result = simplify_slab(SQUARE, (noisy, plain))
        self.assertEqual(result.hole_vertices, (9, 8))
        self.assertEqual(
            result.holes, (flat([(10, 10), (90, 10), (90, 90), (10, 90)]), plain)
        )

    def test_a_hole_that_touches_the_outline_from_inside_is_kept(self):
        touching = flat([(0, 100), (50, 100), (50, 150), (0, 150)])
        self.assertEqual(simplify_slab(SQUARE, (touching,)).holes, (touching,))

    def test_a_hole_that_starts_inside_and_leaves_the_outline_is_dropped(self):
        leaving = flat([(400, 100), (600, 100), (600, 200), (400, 200)])
        result = simplify_slab(SQUARE, (leaving,))
        self.assertEqual((result.holes, result.holes_dropped), ((), 1))

    def test_edges_that_only_share_a_line_or_an_end_are_told_apart(self):
        def box(left, top, right, bottom):
            return flat([(left, top), (right, top), (right, bottom), (left, bottom)])

        base = box(0, 0, 10, 10)
        for other, touching in (
            (box(10, 10, 20, 20), True),
            (box(-20, -20, 0, 0), True),
            (box(12, 0, 20, 10), False),
            (box(-20, 0, -2, 10), False),
            (box(0, 12, 10, 20), False),
            (box(0, -20, 10, -2), False),
            (box(3, 10, 6, 20), True),
            (box(10, 3, 20, 6), True),
            (box(-5, 10, 15, 20), True),
            (box(2, 2, 8, 8), False),
            (flat([(10, 5), (20, 0), (20, 10)]), True),
            (flat([(10.5, 5), (20, 0), (20, 10)]), False),
        ):
            for rings in ([base, other], [other, base]):
                with self.subTest(rings=rings):
                    self.assertEqual(has_contacts(rings), touching)

    def test_contacts_equal_a_check_of_every_pair_of_edges(self):
        rng = NonCryptographicRandom(1)
        seen = set()
        for _ in range(500):
            rings = [
                flat(
                    [
                        (float(rng.randint(0, 9)), float(rng.randint(0, 9)))
                        for _ in range(rng.randint(3, 5))
                    ]
                )
                for _ in range(rng.randint(1, 2))
            ]
            expected = bool(contacts(rings))
            seen.add(expected)
            self.assertEqual(has_contacts(rings), expected, rings)
        self.assertEqual(seen, {True, False})

    def test_edges_two_apart_that_touch_are_contacts(self):

        pinched = flat([(0, 0), (10, 0), (10, 10), (5, 0), (0, 10)])
        self.assertTrue(has_contacts([pinched]))
        self.assertFalse(has_contacts([SQUARE]))

    def test_edges_on_one_line_apart_from_each_other_are_no_contact(self):
        for rings in (
            [(0, 4, 3, 4, 3, 5, 0, 5), (5, 5, 8, 5, 8, 9, 5, 9)],
            [(6, 6, 7, 6, 7, 9, 6, 9), (3, 3, 7, 3, 7, 5, 3, 5)],
        ):
            with self.subTest(rings=rings):
                self.assertFalse(has_contacts(rings))

    def test_holes_in_a_row_are_all_simplified(self):
        def hole(left, top):
            return flat(
                [
                    (left, top),
                    (left + 5, top),
                    (left + 10, top),
                    (left + 10, top + 10),
                    (left, top + 10),
                ]
            )

        slab = flat([(0, 0), (240, 0), (240, 240), (0, 240)])
        for holes, vertices in (
            ([hole(20, 100), hole(35, 100)], (10, 8)),
            ([hole(70, top) for top in (20, 35, 50, 65, 80)], (25, 20)),
        ):
            with self.subTest(holes=len(holes)):
                self.assertEqual(simplify_slab(slab, holes).hole_vertices, vertices)

    def test_a_small_ring_that_crosses_itself_is_a_contact(self):
        ring = (4.16, 4.29, 3.38, 0.91, 3.64, 2.6, 4.94, 1.69)
        self.assertTrue(has_contacts([ring]))

    def test_slabs_that_cannot_be_simplified_keep_their_rings(self):
        sliver = flat([(0, 0), (1000, 0), (1000, 0.001), (500, 0.00105), (0, 0.001)])
        self.assertEqual(simplify_slab(sliver, ()).outline, sliver)
        flat_line = flat([(0, 0), (10, 0), (20, 0), (30, 0)])
        result = simplify_slab(flat_line, ())
        self.assertEqual((result.outline, result.area_change_pct), (flat_line, 0.0))

    def test_nothing_changes_for_simple_geometry(self):
        result = simplify_slab(SQUARE, ())
        self.assertEqual(
            (result.outline, result.holes, result.holes_dropped), (SQUARE, (), 0)
        )
        self.assertEqual(
            (result.outline_vertices, result.hole_vertices), ((4, 4), (0, 0))
        )


if __name__ == "__main__":
    unittest.main()
