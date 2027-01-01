import itertools
import math
import unittest
from dataclasses import FrozenInstanceError, replace

from ost_visualizer.domain.entities import ai_changeset as module
from ost_visualizer.domain.entities.ai_changeset import (
    ALL_CHANGESET_STATUSES,
    ASSUMPTION_ACCEPTED,
    ASSUMPTION_OPEN,
    ASSUMPTION_OVERRIDDEN,
    CHANGESET_EXPIRY_SECONDS,
    DATABASE_UNRESOLVED_MESSAGE,
    HIGH_IMPACT_CLOSING_SEGMENT_IN,
    IMPACT_HIGH,
    IMPACT_NORMAL,
    KIND_ELEMENTS,
    KIND_SCALE,
    MAX_CHANGESET_NEW_CONDITIONS,
    MAX_CHANGESET_TAKEOFFS,
    MAX_CHANGESET_VERTICES,
    MAX_CONDITION_BASE_NAME_CHARS,
    MAX_POLYGON_VERTICES,
    OPEN_STATUSES,
    SQL_APPLY_UNAVAILABLE_MESSAGE,
    STATUS_APPLIED,
    STATUS_APPLYING,
    STATUS_DISCARDED,
    STATUS_EXPIRED,
    STATUS_FAILED,
    STATUS_PENDING_APPROVAL,
    STATUS_PROPOSED,
    STATUS_REJECTED,
    STATUS_STALE,
    STATUS_UNDONE,
    SUBJECT_CLOSING_SEGMENT,
    SUBJECT_OTHER,
    SUBJECT_SCALE,
    SUBJECT_THICKNESS,
    SUBJECT_TOP_ELEVATION,
    AiChangeset,
    ChangesetAssumption,
    ChangesetError,
    ConditionQuantityDelta,
    ProposedCondition,
    ProposedScale,
    ProposedTakeoff,
    _inside_or_on,
    _on_segment,
    _properly_cross,
    apply_block_for,
    apply_blocked_reason,
    assumption_impact,
    clean_condition_base_name,
    polygon_area,
    quantity_delta,
    resolved_condition_name,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.services.ai_polygon_simplify import simplify_slab
from ost_visualizer.shared.texts import (
    AI_CHANGESET_MESSAGE_A_POLYGON_CANNOT_TOUCH_ITSELF,
    AI_CHANGESET_MESSAGE_A_POLYGON_MUST_ENCLOSE_AN_AREA,
    AI_CHANGESET_MESSAGE_A_POLYGON_NEEDS_AT_LEAST_THREE,
    AI_CHANGESET_MESSAGE_EVERY_HOLE_MUST_LIE_INSIDE_ITS,
    AI_CHANGESET_MESSAGE_HIGH_IMPACT_ASSUMPTIONS_MUST_BE_ACCEPTED,
    AI_CHANGESET_MESSAGE_POLYGON_COORDINATES_MUST_BE_FINITE,
    AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
    AI_CHANGESET_MESSAGE_THE_POLYGON_AREA_IS_TOO_LARGE,
    AI_CHANGESET_MESSAGE_THIS_CHANGESET_HAS_NO_SCALE,
)

SQUARE = (0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0)


def _registry_unavailable() -> LookupError:
    return LookupError("registry unavailable")


def _changeset(**overrides):
    values = {
        "uid": "cs-1",
        "database_id": "C:/jobs/a.mdb",
        "bid_uid": "7",
        "bid_key": "a" * 32,
        "kind": KIND_ELEMENTS,
        "created_at": 1000.0,
        "status": STATUS_PROPOSED,
        "conditions": (ProposedCondition("c1", "Slab 8in", 8.0, 1200.0),),
        "takeoffs": (ProposedTakeoff("t1", "page-1", "c1", SQUARE),),
    }
    values.update(overrides)
    return AiChangeset(**values)


def _assumption(
    uid="a1", subject=SUBJECT_THICKNESS, status=ASSUMPTION_OPEN, value="8", length=None
):
    return ChangesetAssumption(
        uid=uid,
        subject=subject,
        target_key="c1",
        value=value,
        reason="not shown",
        sheet_ref="S-101",
        impact=assumption_impact(subject, length),
        status=status,
    )


class ChangesetCapTests(unittest.TestCase):
    def test_caps_match_the_plan(self):
        self.assertEqual(
            (
                MAX_CHANGESET_TAKEOFFS,
                MAX_CHANGESET_NEW_CONDITIONS,
                MAX_POLYGON_VERTICES,
                MAX_CHANGESET_VERTICES,
                module.MAX_OPEN_CHANGESETS_PER_BID,
                CHANGESET_EXPIRY_SECONDS,
            ),
            (200, 25, 2000, 20000, 5, 1800),
        )

    def test_a_changeset_inside_every_cap_validates(self):
        _changeset().validate_caps()

    def test_each_cap_is_enforced_at_its_boundary(self):
        polygon = SQUARE * 1
        takeoffs = tuple(
            ProposedTakeoff(f"t{index}", "page-1", "c1", polygon)
            for index in range(200)
        )
        _changeset(takeoffs=takeoffs).validate_caps()
        conditions = tuple(
            ProposedCondition(f"c{index}", "Slab", 8.0, 0.0) for index in range(25)
        )
        _changeset(conditions=conditions).validate_caps()
        vertices_2000 = tuple(float(value) for value in range(4000))
        _changeset(
            takeoffs=(ProposedTakeoff("t1", "page-1", "c1", vertices_2000),)
        ).validate_caps()
        cases = {
            "takeoffs": _changeset(
                takeoffs=(*takeoffs, ProposedTakeoff("x", "page-1", "c1", polygon))
            ),
            "conditions": _changeset(
                conditions=(*conditions, ProposedCondition("x", "Slab", 8.0, 0.0))
            ),
            "polygon vertices.": _changeset(
                takeoffs=(
                    ProposedTakeoff("t1", "page-1", "c1", (*vertices_2000, 1.0, 2.0)),
                )
            ),
            "hole vertices.": _changeset(
                takeoffs=(
                    ProposedTakeoff(
                        "t1", "page-1", "c1", SQUARE, ((*vertices_2000, 1.0, 2.0),)
                    ),
                )
            ),
            "changeset vertices.": _changeset(
                takeoffs=(
                    *tuple(
                        ProposedTakeoff(f"t{index}", "page-1", "c1", vertices_2000)
                        for index in range(9)
                    ),
                    ProposedTakeoff(
                        "t9", "page-1", "c1", vertices_2000[:3996], (SQUARE[:6],)
                    ),
                )
            ),
        }
        exactly_20000 = _changeset(
            takeoffs=tuple(
                ProposedTakeoff(f"t{index}", "page-1", "c1", vertices_2000)
                for index in range(10)
            )
        )
        self.assertEqual(exactly_20000.vertex_count, 20000)
        exactly_20000.validate_caps()
        self.assertEqual(cases["changeset vertices."].vertex_count, 20001)
        for label, changeset in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(ChangesetError) as raised:
                    changeset.validate_caps()
                self.assertEqual(raised.exception.code, "changeset_too_large")

    def test_vertex_counts_include_holes(self):
        takeoff = ProposedTakeoff("t1", "page-1", "c1", SQUARE, (SQUARE[:6],))
        self.assertEqual(takeoff.vertex_count, 7)
        self.assertEqual(_changeset(takeoffs=(takeoff, takeoff)).vertex_count, 14)

    def test_malformed_polygons_are_invalid_geometry(self):
        for label, polygon in {
            "odd coordinates": (0.0, 0.0, 1.0),
            "two points": (0.0, 0.0, 1.0, 1.0),
            "not finite": (0.0, 0.0, float("nan"), 0.0, 1.0, 1.0),
            "zero area": (0.0, 0.0, 1.0, 1.0, 2.0, 2.0),
        }.items():
            with self.subTest(label=label):
                with self.assertRaises(ChangesetError) as raised:
                    ProposedTakeoff("t1", "page-1", "c1", polygon).validate()
                self.assertEqual(raised.exception.code, "invalid_geometry")


class ChangesetLifecycleTests(unittest.TestCase):
    def test_the_status_values_that_callers_see_are_fixed(self):
        values = {
            STATUS_PROPOSED: "proposed",
            STATUS_PENDING_APPROVAL: "pending_approval",
            STATUS_APPLYING: "applying",
            STATUS_APPLIED: "applied",
            STATUS_REJECTED: "rejected",
            STATUS_DISCARDED: "discarded",
            STATUS_EXPIRED: "expired",
            STATUS_STALE: "stale",
            STATUS_FAILED: "failed",
            STATUS_UNDONE: "undone",
        }
        for status, value in values.items():
            with self.subTest(value=value):
                self.assertEqual(status, value)
        self.assertEqual(ALL_CHANGESET_STATUSES, tuple(values.values()))
        self.assertEqual(OPEN_STATUSES, ("proposed", "pending_approval", "applying"))

    def test_expiry_is_thirty_minutes_after_proposal(self):
        changeset = _changeset()
        self.assertEqual(changeset.expires_at, 1000.0 + 1800.0)
        self.assertFalse(changeset.is_expired(2799.9))
        self.assertTrue(changeset.is_expired(2800.0))

    def test_touched_resources_are_the_pages_and_existing_conditions_it_depends_on(
        self,
    ):
        reused = _changeset(
            conditions=(),
            takeoffs=(ProposedTakeoff("t1", "page-2", "existing:42", SQUARE),),
        )
        self.assertEqual(
            reused.touched_resources,
            ("condition:42", "page:page-2", "page_drawing:page-2"),
        )
        self.assertEqual(
            _changeset().touched_resources, ("page:page-1", "page_drawing:page-1")
        )
        scale = _changeset(
            kind=KIND_SCALE,
            conditions=(),
            takeoffs=(),
            scale=ProposedScale("page-3", 0.25, 12.0, 0.125, 12.0, 0.4),
        )
        self.assertEqual(
            scale.touched_resources, ("page:page-3", "page_takeoffs:page-3")
        )

    def test_every_outline_depends_on_its_drawing_file(self):
        checked = ProposedTakeoff("t1", "page-1", "c1", SQUARE)
        unchecked = ProposedTakeoff("t2", "page-2", "c1", SQUARE, gaps_checked=False)
        mixed = _changeset(takeoffs=(checked, unchecked))
        self.assertEqual(
            mixed.touched_resources,
            (
                "page:page-1",
                "page:page-2",
                "page_drawing:page-1",
                "page_drawing:page-2",
            ),
        )
        self.assertEqual(mixed.unchecked_outlines, (unchecked,))
        self.assertEqual(_changeset(takeoffs=(checked,)).unchecked_outlines, ())

    def test_conditions_after_an_existing_one_keep_their_overridden_name(self):
        changeset = _changeset(
            conditions=(ProposedCondition("c1", "Slab", 8.0, None),),
            takeoffs=(
                ProposedTakeoff("t1", "page-1", "existing:42", SQUARE),
                ProposedTakeoff("t2", "page-1", "c1", SQUARE),
            ),
            assumptions=(
                ChangesetAssumption(
                    "a1",
                    "top_elevation",
                    "c1",
                    "",
                    "r",
                    "",
                    IMPACT_HIGH,
                    "overridden",
                    "120",
                ),
            ),
        )
        self.assertEqual(
            [delta.name for delta in quantity_delta(changeset)],
            ["existing:42", "Slab @T 10' - 0\""],
        )

    def test_the_area_of_a_takeoff_leaves_out_its_holes(self):
        hole = (12.0, 12.0, 24.0, 12.0, 24.0, 24.0, 12.0, 24.0)
        plain = ProposedTakeoff("t1", "page-1", "c1", SQUARE)
        for polygon in (
            SQUARE,
            tuple(v for i in range(len(SQUARE) - 2, -1, -2) for v in SQUARE[i : i + 2]),
        ):
            for ring in (
                hole,
                tuple(v for i in range(len(hole) - 2, -1, -2) for v in hole[i : i + 2]),
            ):
                with self.subTest(polygon=polygon, ring=ring):
                    self.assertAlmostEqual(
                        replace(plain, polygon=polygon, holes=(ring,)).area_sf,
                        plain.area_sf - 1.0,
                    )


class AssumptionGatingTests(unittest.TestCase):
    def test_scale_thickness_and_elevation_are_high_impact(self):
        self.assertEqual(assumption_impact(SUBJECT_THICKNESS), IMPACT_HIGH)
        self.assertEqual(assumption_impact(SUBJECT_TOP_ELEVATION), IMPACT_HIGH)
        self.assertEqual(assumption_impact("scale"), IMPACT_HIGH)
        self.assertEqual(assumption_impact(SUBJECT_OTHER), IMPACT_NORMAL)

    def test_closing_segments_over_twelve_inches_are_high_impact(self):
        self.assertEqual(HIGH_IMPACT_CLOSING_SEGMENT_IN, 12.0)
        self.assertEqual(
            assumption_impact(SUBJECT_CLOSING_SEGMENT, 12.0), IMPACT_NORMAL
        )
        self.assertEqual(assumption_impact(SUBJECT_CLOSING_SEGMENT, 12.01), IMPACT_HIGH)

    def test_a_closing_segment_without_a_length_is_high_impact(self):
        self.assertEqual(assumption_impact(SUBJECT_CLOSING_SEGMENT), IMPACT_HIGH)

    def test_a_length_that_is_not_positive_and_finite_is_no_length(self):
        for length in (0.0, -0.0, -60.0, float("nan"), float("inf"), float("-inf")):
            with self.subTest(length=length):
                self.assertEqual(
                    assumption_impact(SUBJECT_CLOSING_SEGMENT, length), IMPACT_HIGH
                )
        self.assertEqual(
            assumption_impact(SUBJECT_CLOSING_SEGMENT, 0.01), IMPACT_NORMAL
        )

    def test_only_open_high_impact_assumptions_block(self):
        blocked = _changeset(
            assumptions=(
                _assumption("a1", SUBJECT_THICKNESS),
                _assumption("a2", SUBJECT_OTHER),
                _assumption("a3", SUBJECT_TOP_ELEVATION, ASSUMPTION_ACCEPTED),
            )
        )
        self.assertEqual([item.uid for item in blocked.blocking_assumptions], ["a1"])
        resolved = replace(
            blocked,
            assumptions=tuple(
                (
                    replace(item, status=ASSUMPTION_OVERRIDDEN, override_value="10")
                    if item.uid == "a1"
                    else item
                )
                for item in blocked.assumptions
            ),
        )
        self.assertEqual(resolved.blocking_assumptions, ())

    def test_resolved_values_follow_overrides(self):
        changeset = _changeset(
            conditions=(ProposedCondition("c1", "Slab", None, None),),
            assumptions=(
                replace(
                    _assumption("a1", SUBJECT_THICKNESS),
                    status=ASSUMPTION_OVERRIDDEN,
                    override_value="10",
                ),
                replace(
                    _assumption("a2", SUBJECT_TOP_ELEVATION, value="1200"),
                    status=ASSUMPTION_ACCEPTED,
                ),
            ),
        )
        condition = changeset.resolved_conditions()[0]
        self.assertEqual(
            (condition.thickness_in, condition.top_elev_in), (10.0, 1200.0)
        )

    def test_unresolved_values_cannot_be_applied(self):
        changeset = _changeset(
            conditions=(ProposedCondition("c1", "Slab", None, 1200.0),),
            assumptions=(_assumption("a1", SUBJECT_THICKNESS),),
        )
        with self.assertRaises(ChangesetError) as raised:
            changeset.resolved_conditions()
        self.assertEqual(raised.exception.code, "assumption_unresolved")


class QuantityDeltaTests(unittest.TestCase):
    def test_area_and_volume_per_condition_subtract_holes(self):
        hole = (120.0, 120.0, 240.0, 120.0, 240.0, 240.0, 120.0, 240.0)
        changeset = _changeset(
            takeoffs=(
                ProposedTakeoff("t1", "page-1", "c1", SQUARE, (hole,)),
                ProposedTakeoff("t2", "page-1", "c1", tuple(reversed(SQUARE))),
            )
        )
        (delta,) = quantity_delta(changeset)
        self.assertEqual(
            (delta.key, delta.name, delta.takeoff_count),
            ("c1", "Slab 8in @T 100' - 0\"", 2),
        )
        self.assertAlmostEqual(delta.area_sf, 1200.0 - 100.0 + 1200.0)
        self.assertAlmostEqual(delta.volume_cy, 2300.0 * 8.0 / 12.0 / 27.0)

    def test_an_assumption_for_another_condition_changes_nothing(self):
        changeset = _changeset(
            assumptions=(
                replace(
                    _assumption(),
                    target_key="c9",
                    value="99",
                    status=ASSUMPTION_ACCEPTED,
                ),
            )
        )
        (condition,) = changeset.resolved_conditions()
        self.assertEqual(condition.thickness_in, 8.0)
        self.assertAlmostEqual(
            quantity_delta(changeset)[0].volume_cy, 1200.0 * 8.0 / 12.0 / 27.0
        )

    def test_a_base_name_drops_formatting_marks_and_spells_out_the_at_sign(self):
        for text, expected in (
            ("", "AI Slab"),
            ("\u202e", "AI Slab"),
            ("#4@12 slab", "#4at12 slab"),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(clean_condition_base_name(text), expected)

    def test_unresolved_thickness_has_no_volume_until_an_assumption_resolves_it(self):
        changeset = _changeset(
            conditions=(ProposedCondition("c1", "Slab", None, None),)
        )
        self.assertIsNone(quantity_delta(changeset)[0].volume_cy)
        resolved = replace(
            changeset,
            assumptions=(
                replace(
                    _assumption(), status=ASSUMPTION_OVERRIDDEN, override_value="6"
                ),
            ),
        )
        self.assertAlmostEqual(
            quantity_delta(resolved)[0].volume_cy, 1200.0 * 0.5 / 27.0
        )

    def test_existing_conditions_are_listed_by_uid(self):
        changeset = _changeset(
            conditions=(),
            takeoffs=(ProposedTakeoff("t1", "page-1", "existing:42", SQUARE),),
        )
        (delta,) = quantity_delta(changeset)
        self.assertEqual(
            (delta.key, delta.name, delta.volume_cy),
            ("existing:42", "existing:42", None),
        )


class ConditionNameTests(unittest.TestCase):
    def test_top_elevation_uses_the_at_t_suffix(self):
        self.assertEqual(
            resolved_condition_name(ProposedCondition("c1", "Slab 8in", 8.0, 1200.0)),
            "Slab 8in @T 100' - 0\"",
        )
        self.assertEqual(
            resolved_condition_name(ProposedCondition("c1", "Slab 8in", 8.0, -18.5)),
            "Slab 8in @T -1' - 6 1/2\"",
        )

    def test_base_names_are_cleaned_and_bounded(self):
        name = resolved_condition_name(
            ProposedCondition("c1", "Slab\n\u202e @T 5' " + "x" * 200, 8.0, 0.0)
        )
        self.assertNotIn("\n", name)
        self.assertNotIn("\u202e", name)
        self.assertEqual(name.count("@T"), 1)
        self.assertLessEqual(len(name), 120)


class GeometryAndRangeTests(unittest.TestCase):
    def test_holes_must_lie_inside_their_polygon(self):
        inside = (100.0, 100.0, 200.0, 100.0, 200.0, 200.0, 100.0, 200.0)
        ProposedTakeoff("t1", "page-1", "c1", SQUARE, (inside,)).validate()
        for label, hole in {
            "outside": (1000.0, 1000.0, 1100.0, 1000.0, 1100.0, 1100.0, 1000.0, 1100.0),
            "crossing": (400.0, 100.0, 600.0, 100.0, 600.0, 200.0, 400.0, 200.0),
            "larger": (-10.0, -10.0, 500.0, -10.0, 500.0, 400.0, -10.0, 400.0),
            "same as the outline": SQUARE,
        }.items():
            with self.subTest(label=label):
                with self.assertRaises(ChangesetError) as raised:
                    ProposedTakeoff("t1", "page-1", "c1", SQUARE, (hole,)).validate()
                self.assertEqual(raised.exception.code, "invalid_geometry")
        l_slab = (
            0.0,
            0.0,
            480.0,
            0.0,
            480.0,
            180.0,
            240.0,
            180.0,
            240.0,
            360.0,
            0.0,
            360.0,
        )
        across_the_notch = (400.0, 100.0, 100.0, 300.0, 100.0, 100.0)
        with self.assertRaises(ChangesetError):
            ProposedTakeoff(
                "t1", "page-1", "c1", l_slab, (across_the_notch,)
            ).validate()
        in_one_arm = (300.0, 50.0, 450.0, 50.0, 450.0, 150.0)
        ProposedTakeoff("t1", "page-1", "c1", l_slab, (in_one_arm,)).validate()
        touching = (0.0, 0.0, 100.0, 0.0, 100.0, 100.0, 0.0, 100.0)
        ProposedTakeoff("t1", "page-1", "c1", SQUARE, (touching,)).validate()

    def test_a_hole_filling_a_notch_of_the_outline_is_outside_it(self):
        u_slab = (0.0, 0.0, 30.0, 0.0, 30.0, 30.0, 20.0, 30.0)
        u_slab += (20.0, 10.0, 10.0, 10.0, 10.0, 30.0, 0.0, 30.0)
        notch = (10.0, 30.0, 20.0, 30.0, 20.0, 10.0, 10.0, 10.0)
        with self.assertRaises(ChangesetError) as raised:
            ProposedTakeoff("t1", "page-1", "c1", u_slab, (notch,)).validate()
        self.assertEqual(raised.exception.code, "invalid_geometry")
        in_the_base = (5.0, 2.0, 25.0, 2.0, 25.0, 8.0, 5.0, 8.0)
        ProposedTakeoff("t1", "page-1", "c1", u_slab, (in_the_base,)).validate()

    def test_resolved_values_outside_the_proposal_limits_are_unresolved(self):
        for subject, value in (
            (SUBJECT_TOP_ELEVATION, "1e300"),
            (SUBJECT_TOP_ELEVATION, "100001"),
            (SUBJECT_THICKNESS, "121"),
        ):
            with self.subTest(subject=subject, value=value):
                changeset = _changeset(
                    conditions=(ProposedCondition("c1", "Slab", None, None),),
                    assumptions=(
                        _assumption(
                            "a1", SUBJECT_THICKNESS, ASSUMPTION_OVERRIDDEN, "8"
                        ),
                        _assumption(
                            "a2", SUBJECT_TOP_ELEVATION, ASSUMPTION_ACCEPTED, "0"
                        ),
                    ),
                )
                changeset = replace(
                    changeset,
                    assumptions=tuple(
                        (
                            replace(
                                item, override_value=value, status=ASSUMPTION_OVERRIDDEN
                            )
                            if item.subject == subject
                            else (
                                replace(item, override_value="8")
                                if item.status == ASSUMPTION_OVERRIDDEN
                                else item
                            )
                        )
                        for item in changeset.assumptions
                    ),
                )
                with self.assertRaises(ChangesetError) as raised:
                    changeset.resolved_conditions()
                self.assertEqual(raised.exception.code, "assumption_unresolved")
        within = _changeset(
            conditions=(ProposedCondition("c1", "Slab", 120.0, -100000.0),)
        )
        (condition,) = within.resolved_conditions()
        self.assertEqual(
            (condition.thickness_in, condition.top_elev_in), (120.0, -100000.0)
        )


def _circle(count, radius=1000.0):
    ring = []
    for index in range(count):
        angle = 2.0 * math.pi * index / count
        ring.extend((radius * math.cos(angle), radius * math.sin(angle)))
    return tuple(ring)


def _box(x1, y1, x2, y2):
    return tuple(float(value) for value in (x1, y1, x2, y1, x2, y2, x1, y2))


def _validate_hole(outline, hole):
    ProposedTakeoff("t1", "page-1", "c1", outline, (hole,)).validate()


def _turned(ring, degrees, offset=0.0):
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return tuple(
        value
        for x, y in zip(ring[0::2], ring[1::2], strict=True)
        for value in (x * cos - y * sin + offset, x * sin + y * cos + offset)
    )


TURNS = tuple(range(0, 360, 7))
HUNDREDTH_OF_A_POINT_IN = 0.01 * 12.0 / 18.0


class ChangesetEntityTests(unittest.TestCase):
    def test_entities_are_frozen(self):
        condition = ProposedCondition("c1", "Slab", 8.0, None)
        takeoff = ProposedTakeoff("t1", "page-1", "c1", SQUARE)
        scale = ProposedScale("page-3", 0.25, 12.0, 0.125, 12.0)
        assumption = _assumption()
        changeset = _changeset()
        delta = ConditionQuantityDelta("c1", "Slab", 1, 1.0, None)
        with self.assertRaises(FrozenInstanceError):
            condition.base_name = "Other"
        with self.assertRaises(FrozenInstanceError):
            takeoff.page_uid = "page-2"
        with self.assertRaises(FrozenInstanceError):
            scale.sf1 = 1.0
        with self.assertRaises(FrozenInstanceError):
            assumption.status = ASSUMPTION_ACCEPTED
        with self.assertRaises(FrozenInstanceError):
            changeset.status = "applied"
        with self.assertRaises(FrozenInstanceError):
            delta.name = "Other"

    def test_a_new_changeset_starts_at_revision_zero(self):
        self.assertEqual(_changeset().revision, 0)

    def test_a_new_changeset_has_no_summary_and_an_unchanged_drawing(self):
        changeset = AiChangeset("u1", "db", "b1", "key", KIND_ELEMENTS, 0.0)
        self.assertEqual(changeset.summary, "")
        self.assertIs(changeset.drawing_replaced, False)
        self.assertEqual(changeset.failure_code, "")

    def test_only_undecided_changesets_are_open(self):
        for status in ALL_CHANGESET_STATUSES:
            with self.subTest(status=status):
                self.assertIs(
                    _changeset(status=status).is_open,
                    status in ("proposed", "pending_approval", "applying"),
                )

    def test_the_names_the_ai_client_reads_keep_their_spelling(self):
        self.assertEqual(module.CHANGESET_KINDS, ("elements", "scale"))
        self.assertEqual(
            module.ASSUMPTION_SUBJECTS,
            ("scale", "thickness", "top_elevation", "closing_segment", "other"),
        )
        self.assertEqual(
            (ASSUMPTION_OPEN, ASSUMPTION_ACCEPTED, ASSUMPTION_OVERRIDDEN),
            ("open", "accepted", "overridden"),
        )
        self.assertEqual((IMPACT_HIGH, IMPACT_NORMAL), ("high", "normal"))
        for name, code in {
            "ERROR_OUTLINE_UNCONFIRMED": "outline_unconfirmed",
            "ERROR_DRAWING_UNREADABLE": "drawing_unreadable",
            "ERROR_STALE_CHANGESET": "stale_changeset",
            "ERROR_APPROVAL_REQUIRED": "approval_required",
            "ERROR_CHANGESET_NOT_FOUND": "not_found",
            "ERROR_SQL_APPLY_UNAVAILABLE": "sql_apply_unavailable",
        }.items():
            with self.subTest(name=name):
                self.assertEqual(getattr(module, name), code)

    def test_errors_carry_their_message_as_the_exception_text(self):
        error = ChangesetError("invalid_state", "This changeset has no scale.")
        self.assertEqual(str(error), AI_CHANGESET_MESSAGE_THIS_CHANGESET_HAS_NO_SCALE)
        self.assertEqual(
            (error.code, error.message),
            ("invalid_state", AI_CHANGESET_MESSAGE_THIS_CHANGESET_HAS_NO_SCALE),
        )

    def test_only_sql_server_bids_block_apply(self):
        access = DatabaseDescriptor.for_access("C:/jobs/a.mdb")
        sql = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="srv", database="Bids"), schema_version=1
        )
        self.assertEqual(apply_blocked_reason(access), "")
        self.assertEqual(apply_blocked_reason(sql), SQL_APPLY_UNAVAILABLE_MESSAGE)

    def test_a_database_that_cannot_be_resolved_blocks_apply(self):
        self.assertEqual(apply_blocked_reason(None), DATABASE_UNRESOLVED_MESSAGE)
        access = DatabaseDescriptor.for_access("C:/jobs/a.mdb")
        registered = {access.database_id: access}

        def failing_lookup(_database_id):
            raise _registry_unavailable()

        self.assertEqual(apply_block_for(registered.get, access.database_id), "")
        for label, resolve, database_id in (
            ("unregistered id", registered.get, "sql:srv/unknown"),
            ("unregistered mdb path", registered.get, "C:/jobs/other.mdb"),
            ("missing descriptor", lambda _database_id: None, access.database_id),
            ("lookup raises", failing_lookup, access.database_id),
        ):
            with self.subTest(label):
                self.assertEqual(
                    apply_block_for(resolve, database_id), DATABASE_UNRESOLVED_MESSAGE
                )
        self.assertIn("not open", DATABASE_UNRESOLVED_MESSAGE)


class ConditionBaseNameTests(unittest.TestCase):
    def test_a_name_without_elevation_is_only_the_cleaned_base(self):
        self.assertEqual(
            resolved_condition_name(ProposedCondition("c1", " Slab  8in ", 8.0, None)),
            "Slab 8in",
        )

    def test_whitespace_controls_become_single_spaces(self):
        for separator in ("\t", "\n", "\r", "\x0b", "\x0c"):
            with self.subTest(separator=repr(separator)):
                self.assertEqual(
                    resolved_condition_name(
                        ProposedCondition("c1", f"Slab{separator}8in", 8.0, None)
                    ),
                    "Slab 8in",
                )
        self.assertEqual(
            resolved_condition_name(ProposedCondition("c1", "Slab\x008in", 8.0, None)),
            "Slab8in",
        )

    def test_base_names_are_cut_at_eighty_characters(self):
        self.assertEqual(MAX_CONDITION_BASE_NAME_CHARS, 80)
        for text, expected in (
            ("x" * 80, "x" * 80),
            ("x" * 81, "x" * 80),
            ("x" * 79 + " yz", "x" * 79),
        ):
            with self.subTest(length=len(text)):
                self.assertEqual(
                    resolved_condition_name(ProposedCondition("c1", text, 8.0, None)),
                    expected,
                )


TOUCHING_RINGS = {
    "bow tie": (0, 0, 100, 100, 100, 0, 0, 60),
    "a corner on another corner": (0, 0, 50, 50, 100, 0, 100, 100, 50, 50, 0, 100),
    "a corner on another edge": (0, 0, 100, 0, 100, 100, 50, 0, 0, 100),
    "a later edge over an earlier corner": (0, 0, 50, 50, 0, 100, 50, 100, 50, 0),
    "an edge back along another edge": (0, 0, 100, 0, 100, 50, 60, 0, 40, 0, 0, 50),
    "a spike out and back": (0, 0, 100, 0, 100, 100, 100, 150, 100, 100, 0, 100),
    "a spike that ends short": (0, 0, 100, 0, 100, 100, 160, 100, 0, 100),
    "a spike that comes back too far": (0, 0, 100, 0, 40, 0, 40, 60, 0, 60),
    "a spike at the first point": (0, 0, 100, 0, 100, 100, 0, 100, 0, -40),
}
PLAIN_RINGS = {
    "the first point repeated at the end": (*SQUARE, 0.0, 0.0),
    "the first point repeated twice at the end": (*SQUARE, 0.0, 0.0, 0.0, 0.0),
    "the first point repeated with a rounding error": (*SQUARE, 1e-8, -1e-8),
    "a repeated middle point": (0, 0, 100, 0, 100, 0, 100, 0, 100, 100, 0, 100),
    "corners on a straight side": (0, 0, 40, 0, 60, 0, 100, 0, 100, 100, 0, 100, 0, 50),
    "a U shape": (0, 0, 100, 0, 100, 100, 60, 100, 60, 20, 40, 20, 40, 100, 0, 100),
    "a narrow slot": (0, 0, 100, 0, 100, 100, 50.01, 100, 50, 1, 49.99, 100, 0, 100),
    "a triangle": (0, 0, 100, 0, 0, 100),
}


class RingContactTests(unittest.TestCase):
    def assert_touching(self, validate):
        with self.assertRaises(ChangesetError) as raised:
            validate()
        self.assertEqual(
            (raised.exception.code, raised.exception.message),
            ("invalid_geometry", AI_CHANGESET_MESSAGE_A_POLYGON_CANNOT_TOUCH_ITSELF),
        )

    def test_a_ring_that_touches_itself_is_refused_from_every_start_point(self):
        for label, ring in TOUCHING_RINGS.items():
            points = list(zip(ring[0::2], ring[1::2], strict=True))
            for start in range(len(points)):
                turned = points[start:] + points[:start]
                for order in (turned, turned[::-1]):
                    flat = tuple(float(value) for point in order for value in point)
                    with self.subTest(label=label, ring=flat):
                        self.assert_touching(
                            ProposedTakeoff("t1", "page-1", "c1", flat).validate
                        )

    def test_a_contact_within_the_rounding_error_is_found_on_every_side(self):
        notch = ((100, 0), (100, 100), (50, 100), (50, 20), (20, 20), (20, 60))
        tip = ((50 - 1e-10, 70), (20, 80), (20, 100), (0, 100), (0, 0))
        points = [*notch, *tip]
        for label, turned in {
            "left": points,
            "right": [(100 - x, y) for x, y in points],
            "below": [(y, x) for x, y in points],
            "above": [(y, 100 - x) for x, y in points],
        }.items():
            for start in range(len(points)):
                ring = turned[start:] + turned[:start]
                with self.subTest(label=label, start=start):
                    self.assert_touching(
                        ProposedTakeoff(
                            "t1",
                            "page-1",
                            "c1",
                            tuple(value for point in ring for value in point),
                        ).validate
                    )

    def test_wall_pieces_in_one_line_beside_a_recess_do_not_cross(self):
        rotated_room = (142.06819046345484, 71.98501654086006)
        rotated_room += (434.8623286994539, 201.10353811944188)
        rotated_room += (386.44288310748567, 310.9013399579415)
        rotated_room += (423.04215038698555, 327.04115515526416)
        rotated_room += (471.46159597895377, 217.24335331676457)
        rotated_room += (581.2593978174534, 265.6627989087327)
        rotated_room += (452.14087623887156, 558.4569371447317)
        rotated_room += (12.949668884873043, 364.7791547768591)
        ProposedTakeoff("t1", "page-1", "c1", rotated_room).validate()
        room = (0, 0, 320, 0, 320, 120, 360, 120, 360, 0, 480, 0, 480, 320, 0, 320)
        for degrees in TURNS:
            for offset in (0.0, 300.0, 10000.0):
                ring = _turned(room, degrees, offset)
                with self.subTest(degrees=degrees, offset=offset):
                    ProposedTakeoff("t1", "page-1", "c1", ring).validate()

    def test_a_small_real_contact_is_refused_in_every_rotation(self):
        for label, depth in {
            "crossing": -HUNDREDTH_OF_A_POINT_IN,
            "touching": 0.0,
        }.items():
            room = (0, 0, 480, 0, 480, 320, 300, 320, 200, depth, 100, 320, 0, 320)
            for degrees in TURNS:
                with self.subTest(label=label, degrees=degrees):
                    self.assert_touching(
                        ProposedTakeoff(
                            "t1", "page-1", "c1", _turned(room, degrees)
                        ).validate
                    )

    def test_a_small_real_distance_is_accepted_in_every_rotation(self):
        gap = HUNDREDTH_OF_A_POINT_IN
        room = (0, 0, 480, 0, 480, 320, 300, 320, 200, gap, 100, 320, 0, 320)
        for degrees in TURNS:
            with self.subTest(degrees=degrees):
                ProposedTakeoff("t1", "page-1", "c1", _turned(room, degrees)).validate()

    def test_the_search_for_contacts_covers_the_box_of_each_edge(self):
        for ring in (
            (250, 3300, 380, 3340, 310, 3340, 200, 3230, 270, 3470),
            (200, 3030, 570, 3590, 200, 3360, 70, 3360, 250, 3570, 410, 3410),
            (3410, 230, 3200, 110, 3190, 560, 3010, 380, 3010, 330),
            (3520, 190, 3540, 240, 3400, 380, 3250, 20, 3110, 260),
            (430, 130, 0, 240, 200, 90, 160, 330, 230, 360),
            (40, 70, 580, 390, 510, 560, 230, 320, 270, 260, 540, 450, 490, 280),
            (-2540, 460, -2610, 30, -2900, 590, -2690, 410, -2740, 260, -2680, 300),
        ):
            with self.subTest(ring=ring):
                self.assert_touching(
                    ProposedTakeoff("t1", "page-1", "c1", ring).validate
                )

    def test_holes_that_overlap_each_other_are_refused(self):
        square = _box(100, 100, 200, 200)
        for label, other in {
            "corner inside": _box(150, 150, 250, 250),
            "cross": _box(50, 140, 250, 160),
            "same height, shifted": _box(150, 100, 250, 200),
            "one inside the other": _box(120, 120, 140, 140),
            "inside and flush with a side": _box(100, 120, 140, 140),
            "inside and touching with corners only": (
                *(150.0, 100.0),
                *(200.0, 150.0),
                *(150.0, 200.0),
                *(100.0, 150.0),
            ),
            "equal": square,
            "equal with more corners": (*square[:2], 150.0, 100.0, *square[2:]),
            "crossing through corners only": (
                *(150.0, 50.0),
                *(250.0, 150.0),
                *(150.0, 250.0),
            ),
        }.items():
            backwards = tuple(
                value
                for index in range(len(other) - 2, -1, -2)
                for value in other[index : index + 2]
            )
            for first, second in (
                (square, other),
                (other, square),
                (square, backwards),
            ):
                with self.subTest(label, first=first, second=second):
                    apart = _box(300, 300, 320, 320)
                    with self.assertRaises(ChangesetError) as raised:
                        ProposedTakeoff(
                            "t1", "page-1", "c1", SQUARE, (apart, first, second)
                        ).validate()
                    self.assertEqual(
                        (raised.exception.code, raised.exception.message),
                        (
                            "invalid_geometry",
                            AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
                        ),
                    )

    def test_holes_overlap_exactly_when_they_share_a_cell(self):
        shapes = {
            "square": ("XX", "XX"),
            "bar": ("XXXX",),
            "angle": ("X..", "X..", "XXX"),
            "cup": ("X.X", "X.X", "XXX"),
            "step": ("XX.", ".XX"),
        }
        outline = _box(-500, -500, 500, 500)
        cosine, sine = math.cos(0.3), math.sin(0.3)

        def placed(rows, right, down, turned):
            cells = {
                (x + right, y + down)
                for y, row in enumerate(rows)
                for x, mark in enumerate(row)
                if mark == "X"
            }
            following = {
                start: end
                for x, y in cells
                for start, end, beyond in (
                    ((x, y), (x + 1, y), (x, y - 1)),
                    ((x + 1, y), (x + 1, y + 1), (x + 1, y)),
                    ((x + 1, y + 1), (x, y + 1), (x, y + 1)),
                    ((x, y + 1), (x, y), (x - 1, y)),
                )
                if beyond not in cells
            }
            ring = [next(iter(following))]
            while following[ring[-1]] != ring[0]:
                ring.append(following[ring[-1]])
            points = [(20.0 * x / 3.0, 20.0 * y / 3.0) for x, y in ring]
            if turned:
                points = [
                    (x * cosine - y * sine, x * sine + y * cosine) for x, y in points
                ]
            return cells, tuple(value for point in points for value in point)

        for (one, first), (two, second), turned in itertools.product(
            shapes.items(), shapes.items(), (False, True)
        ):
            wrong = []
            cells, hole = placed(first, 0, 0, turned)
            for right, down in itertools.product(range(-4, 5), range(-3, 4)):
                other_cells, other = placed(second, right, down, turned)
                try:
                    ProposedTakeoff("t1", "p1", "c1", outline, (hole, other)).validate()
                    refused = False
                except ChangesetError:
                    refused = True
                if refused != bool(cells & other_cells):
                    wrong.append((right, down))
            with self.subTest(one=one, two=two, turned=turned):
                self.assertEqual(wrong, [])

    def test_two_long_bars_that_cross_near_their_ends_overlap(self):
        def bar(start, angle):
            along = (math.cos(angle), math.sin(angle))
            corners = ((-20, -3), (180, -3), (180, 3), (-20, 3))
            return tuple(
                value
                for x, y in corners
                for value in (
                    start[0] + x * along[0] - y * along[1],
                    start[1] + x * along[1] + y * along[0],
                )
            )

        outline = _box(-500, -500, 900, 900)
        for start in ((70.0, 210.0), (-130.0, 40.0)):
            for first, second in itertools.permutations(range(0, 360, 40), 2):
                holes = tuple(
                    bar(start, math.radians(angle)) for angle in (first, second)
                )
                with (
                    self.subTest(start=start, first=first, second=second),
                    self.assertRaises(ChangesetError) as raised,
                ):
                    ProposedTakeoff("t1", "page-1", "c1", outline, holes).validate()
                self.assertEqual(
                    raised.exception.message,
                    AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
                )

    def test_overlaps_of_small_slanted_holes_are_found_in_every_position(self):
        outline = _box(-2000, -2000, 2000, 2000)
        for first, second, overlap in (
            ((3, 3, 7, 1, 6, 5), (5, 5, 6, 9, 5, 4), True),
            ((-6, 1, -4, 0, -5, 1, -5, 2), (-5, 2, -5, 0, -7, 0), True),
            (
                (-3, 8, -5, 6, -3, 7, -3, 7, -2, 5),
                (-4, 7, -1, 10, -3, 10, -4, 10),
                False,
            ),
            ((29, -12, 29, -14, 32, -11), (30, -11, 28, -13, 28, -12), False),
            ((29, 10, 28, 9, 26, 9), (25, 8, 27, 10, 26, 10), False),
            ((2, -17, 3, -14, 1, -14), (4, -18, 0, -16, -1, -18), False),
            ((26, 26, 23, 27, 21, 31, 22, 27), (21, 29, 23, 25, 21, 25), False),
            ((4, 23, 2, 22, 3, 24, 1, 25, 1, 20), (4, 23, 4, 19, 2, 21), False),
            ((-27, 4, -26, 6, -24, 7), (-23, 7, -26, 5, -25, 6), False),
            ((3, -8, 4, -6, 2, -9), (1, -10, 4, -7, 3, -10), False),
            ((-6, -10, -3, -13, -5, -12), (-5, -11, -6, -9, -3, -9, -4, -12), False),
        ):
            for size in (1.0, 6.7, 33.3):
                holes = tuple(
                    tuple(value * size for value in ring) for ring in (first, second)
                )
                takeoff = ProposedTakeoff("t1", "page-1", "c1", outline, holes)
                with self.subTest(first=first, second=second, size=size):
                    if overlap:
                        with self.assertRaises(ChangesetError) as raised:
                            takeoff.validate()
                        self.assertEqual(
                            raised.exception.message,
                            AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
                        )
                    else:
                        takeoff.validate()

    def test_two_crossing_holes_that_first_touch_each_other_overlap(self):
        first = (0, 45, 70, 45, 55, 22.5, 80, 45, 100, 45)
        first += (100, 55, 30, 55, 45, 77.5, 20, 55, 0, 55)
        second = tuple(
            value
            for x, y in zip(first[0::2], first[1::2], strict=True)
            for value in (100 - y, x)
        )
        outline = _box(-500, -500, 500, 500)
        for holes in ((first, second), (second, first)):
            with self.subTest(holes=holes), self.assertRaises(ChangesetError) as raised:
                ProposedTakeoff("t1", "page-1", "c1", outline, holes).validate()
            self.assertEqual(
                raised.exception.message,
                AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
            )

    def test_a_hole_in_the_notch_of_another_may_share_a_side_with_rounding_noise(self):
        side = 100 - 1e-9
        notched = (side, 0, 300, 0, 300, 300, 0, 300, 0, 150, side, 150)
        beside = _box(10, 20, 100, 140)
        for turned in (False, True):
            holes = tuple(
                (
                    tuple(ring[i ^ 1] for i in range(len(ring)))
                    if turned
                    else tuple(ring)
                )
                for ring in (notched, beside)
            )
            for pair in (holes, holes[::-1]):
                with self.subTest(turned=turned, first=pair[0]):
                    ProposedTakeoff(
                        "t1", "page-1", "c1", _box(-500, -500, 500, 500), pair
                    ).validate()

    def test_overlapping_holes_whose_edges_meet_only_at_corners_are_refused(self):
        first = (30, 0, 90, 0, 90, 30, 60, 30, 60, 60, 30, 60)
        second = (30, 30, 30, 60, 0, 60, 0, 0, 90, 0, 90, 30)
        slab = _box(-100, -100, 200, 200)
        for degrees, pair in itertools.product(
            range(0, 360, 7), ((first, second), (second, first))
        ):
            with self.subTest(degrees=degrees, first=pair[0]):
                with self.assertRaises(ChangesetError) as raised:
                    ProposedTakeoff(
                        "t1",
                        "page-1",
                        "c1",
                        _turned(slab, degrees, 300.0),
                        holes=tuple(_turned(hole, degrees, 300.0) for hole in pair),
                    ).validate()
                self.assertEqual(raised.exception.code, "invalid_geometry")

    def test_overlapping_holes_are_found_wherever_they_are_in_the_list(self):
        overlapping = (_box(100, 100, 200, 200), _box(150, 150, 250, 250))
        apart = (_box(300, 300, 320, 320), _box(10, 10, 20, 20))
        for order in itertools.permutations((*overlapping, *apart)):
            with (
                self.subTest(order=order),
                self.assertRaises(ChangesetError) as raised,
            ):
                ProposedTakeoff("t1", "page-1", "c1", SQUARE, order).validate()
            self.assertEqual(
                raised.exception.message,
                AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
            )

    def test_holes_that_share_a_side_with_rounding_noise_are_accepted(self):
        holes = (
            (
                *(-26.851190901615542, -38.74578389176327),
                *(-5.370238180323108, -7.749156778352653),
                *(-0.6124009842640197, -33.987946695704174),
                *(-0.6124009842640197, -33.987946695704174),
                *(-9.551017061631445, -22.058011036043183),
                *(-25.66173160260077, -45.30548137110114),
            ),
            (
                *(0.5770583147507518, -40.54764417504205),
                *(-1.801860283278792, -27.428249216366293),
                *(-5.370238180323108, -7.749156778352653),
                *(7.136755794088632, -39.35818487602728),
            ),
        )
        for pair in (holes, holes[::-1]):
            ProposedTakeoff(
                "t1", "page-1", "c1", _box(-500, -500, 500, 500), pair
            ).validate()

    def test_a_hole_closed_with_its_first_point_is_compared_like_any_other(self):
        closed = (*_box(100, 100, 200, 200), 100.0, 100.0)
        beside, across = _box(200, 100, 300, 200), _box(150, 100, 300, 200)
        for holes in ((closed, beside), (beside, closed)):
            ProposedTakeoff("t1", "page-1", "c1", SQUARE, holes).validate()
        for holes in ((closed, across), (across, closed), (closed, closed)):
            with self.assertRaises(ChangesetError):
                ProposedTakeoff("t1", "page-1", "c1", SQUARE, holes).validate()

    def test_holes_that_only_touch_each_other_are_accepted(self):
        square = _box(100, 100, 200, 200)
        for label, other in {
            "corner to corner": _box(200, 200, 300, 300),
            "whole side": _box(200, 100, 300, 200),
            "part of a side": _box(200, 120, 300, 180),
            "corner on a side": (200.0, 150.0, 300.0, 100.0, 300.0, 200.0),
            "rounding noise": _box(200 - 1e-9, 100, 300, 200),
            "around it": (
                *(90.0, 90.0),
                *(100.0, 90.0),
                *(100.0, 200.0),
                *(200.0, 200.0),
                *(200.0, 90.0),
                *(210.0, 90.0),
                *(210.0, 210.0),
                *(90.0, 210.0),
            ),
            "apart": _box(300, 300, 320, 320),
        }.items():
            for holes in ((square, other), (other, square)):
                with self.subTest(label, holes=holes):
                    ProposedTakeoff("t1", "page-1", "c1", SQUARE, holes).validate()

    def test_a_hole_that_touches_itself_is_refused(self):
        outline = (-500.0, -500.0, 900.0, -500.0, 900.0, 900.0, -500.0, 900.0)
        for label, ring in TOUCHING_RINGS.items():
            with self.subTest(label=label):
                self.assert_touching(lambda ring=ring: _validate_hole(outline, ring))

    def test_plain_rings_are_no_contact(self):
        outline = (-500.0, -500.0, 900.0, -500.0, 900.0, 900.0, -500.0, 900.0)
        for label, ring in PLAIN_RINGS.items():
            with self.subTest(label=label):
                ProposedTakeoff("t1", "page-1", "c1", ring).validate()
                _validate_hole(outline, ring)

    def test_a_contact_far_along_a_large_ring_is_found(self):
        ring = list(_circle(1999))
        ring[1000:1002] = [ring[0], ring[1]]
        self.assert_touching(
            ProposedTakeoff("t1", "page-1", "c1", tuple(ring)).validate
        )


class RingValidationTests(unittest.TestCase):
    def test_odd_or_short_coordinate_lists_are_refused_even_with_area(self):
        for label, ring in {
            "seven coordinates": (0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 5.0),
            "two points": (0.0, 0.0, 10.0, 10.0),
        }.items():
            with self.subTest(label=label):
                with self.assertRaises(ChangesetError) as raised:
                    ProposedTakeoff("t1", "page-1", "c1", ring).validate()
                self.assertEqual(
                    (raised.exception.code, raised.exception.message),
                    (
                        "invalid_geometry",
                        AI_CHANGESET_MESSAGE_A_POLYGON_NEEDS_AT_LEAST_THREE,
                    ),
                )

    def test_non_finite_or_non_numeric_coordinates_are_refused(self):
        for label, value in {
            "nan": float("nan"),
            "infinity": float("inf"),
            "text": "1",
        }.items():
            with self.subTest(label=label):
                ring = (0.0, 0.0, 10.0, 0.0, value, 10.0)
                with self.assertRaises(ChangesetError) as raised:
                    ProposedTakeoff("t1", "page-1", "c1", ring).validate()
                self.assertEqual(
                    (raised.exception.code, raised.exception.message),
                    (
                        "invalid_geometry",
                        AI_CHANGESET_MESSAGE_POLYGON_COORDINATES_MUST_BE_FINITE,
                    ),
                )

    def test_an_overflowing_area_is_refused(self):
        ring = (0.0, 0.0, 1e300, 0.0, 1e300, 1e300, 0.0, 1e300)
        with self.assertRaises(ChangesetError) as raised:
            ProposedTakeoff("t1", "page-1", "c1", ring).validate()
        self.assertEqual(
            raised.exception.message, AI_CHANGESET_MESSAGE_THE_POLYGON_AREA_IS_TOO_LARGE
        )

    def test_the_area_floor_is_one_billionth_square_point(self):
        tiny = (0.0, 0.0, 1.0, 0.0, 0.0, 2e-9)
        self.assertEqual(polygon_area(tiny), 1e-9)
        with self.assertRaises(ChangesetError) as raised:
            ProposedTakeoff("t1", "page-1", "c1", tiny).validate()
        self.assertEqual(
            raised.exception.message,
            AI_CHANGESET_MESSAGE_A_POLYGON_MUST_ENCLOSE_AN_AREA,
        )
        for ring in (
            (0.0, 0.0, 1.0, 0.0, 0.0, 4e-9),
            (0.0, 0.0, 1.0, 0.0, 0.0, 1.0),
        ):
            with self.subTest(ring=ring):
                ProposedTakeoff("t1", "page-1", "c1", ring).validate()

    def test_validate_allows_two_thousand_vertices_per_ring(self):
        ProposedTakeoff("t1", "page-1", "c1", _circle(2000)).validate()
        ProposedTakeoff(
            "t1", "page-1", "c1", _circle(4, 5000.0), (_circle(2000),)
        ).validate()
        for label, takeoff in {
            "outline": ProposedTakeoff("t1", "page-1", "c1", _circle(2001)),
            "hole": ProposedTakeoff(
                "t1", "page-1", "c1", _circle(4, 5000.0), (_circle(2001),)
            ),
        }.items():
            with self.subTest(label=label):
                with self.assertRaises(ChangesetError) as raised:
                    takeoff.validate()
                self.assertEqual(raised.exception.code, "changeset_too_large")


class PointOnBoundaryTests(unittest.TestCase):
    def test_segment_endpoints_and_tolerance_edges_are_on_the_segment(self):
        horizontal = ((2.0, 3.0), (7.0, 3.0))
        vertical = ((4.0, -6.0), (4.0, -1.0))
        for point, segment in (
            ((2.0, 3.0), horizontal),
            ((7.0, 3.0), horizontal),
            ((4.5, 3.0), horizontal),
            ((4.0, -6.0), vertical),
            ((4.0, -1.0), vertical),
            ((2.0 - 1e-9, 3.0), horizontal),
            ((7.0 + 1e-9, 3.0), horizontal),
            ((4.0, -6.0 - 1e-9), vertical),
            ((4.0, -1.0 + 1e-9), vertical),
        ):
            with self.subTest(point=point, segment=segment):
                self.assertTrue(_on_segment(point, *segment))
                self.assertTrue(_on_segment(point, *reversed(segment)))

    def test_points_past_the_tolerance_are_off_the_segment(self):
        horizontal = ((2.0, 3.0), (7.0, 3.0))
        vertical = ((4.0, -6.0), (4.0, -1.0))
        for point, segment in (
            ((1.5, 3.0), horizontal),
            ((7.5, 3.0), horizontal),
            ((4.0, -6.5), vertical),
            ((4.0, -0.5), vertical),
            ((4.5, 3.1), horizontal),
        ):
            with self.subTest(point=point, segment=segment):
                self.assertFalse(_on_segment(point, *segment))
                self.assertFalse(_on_segment(point, *reversed(segment)))

    def test_collinearity_tolerance_scales_with_the_squared_length(self):
        unit = ((0.0, 0.0), (1.0, 0.0))
        self.assertTrue(_on_segment((0.5, 1e-9), *unit))
        half_inch = ((0.0, 0.0), (0.3, 0.4))
        self.assertTrue(_on_segment((0.15 - 0.96e-9, 0.2 + 0.72e-9), *half_inch))
        self.assertFalse(_on_segment((0.15 - 2.4e-9, 0.2 + 1.8e-9), *half_inch))
        short_diagonal = ((0.0, 0.0), (1.0, 1.0))
        self.assertTrue(_on_segment((0.5 + 0.9e-9, 0.5 - 0.9e-9), *short_diagonal))
        self.assertFalse(_on_segment((0.5 + 1.5e-9, 0.5 - 1.5e-9), *short_diagonal))
        self.assertFalse(_on_segment((0.6, 0.4), *short_diagonal))
        long_diagonal = ((3.0, 5.0), (103.0, 105.0))
        self.assertTrue(_on_segment((53.0 + 5e-8, 55.0 - 5e-8), *long_diagonal))
        self.assertFalse(_on_segment((53.0 + 2e-7, 55.0 - 2e-7), *long_diagonal))
        far_short_diagonal = ((100.0, 100.0), (101.0, 101.0))
        self.assertFalse(_on_segment((100.5 + 1e-6, 100.5 - 1e-6), *far_short_diagonal))

    def test_only_segments_that_pass_through_each_other_cross_properly(self):
        self.assertTrue(
            _properly_cross((0.0, 0.0), (10.0, 10.0), (0.0, 10.0), (10.0, 0.0))
        )
        self.assertTrue(_properly_cross((1.0, 2.0), (9.0, 5.0), (4.0, 7.0), (6.0, 1.0)))
        self.assertTrue(_properly_cross((0.0, 0.0), (0.5, 0.5), (0.0, 0.5), (0.5, 0.0)))
        for label, segments in {
            "apart": ((0.0, 0.0), (4.0, 1.0), (5.0, 0.0), (6.0, 8.0)),
            "touching at an end": ((0.0, 0.0), (5.0, 5.0), (5.0, 5.0), (9.0, 1.0)),
            "end on the other segment": (
                (0.0, 0.0),
                (5.0, 5.0),
                (0.0, 10.0),
                (10.0, 0.0),
            ),
            "collinear overlap": ((0.0, 0.0), (6.0, 6.0), (3.0, 3.0), (9.0, 9.0)),
        }.items():
            with self.subTest(label=label):
                self.assertFalse(_properly_cross(*segments))

    def test_points_are_classified_against_slanted_edges(self):
        diamond = [(13.0, 5.0), (23.0, 15.0), (13.0, 25.0), (3.0, 15.0)]
        for point in ((13.0, 15.0), (7.0, 15.0), (19.0, 15.0), (13.0, 8.0)):
            with self.subTest(point=point):
                self.assertTrue(_inside_or_on(point, diamond))
        for point in (
            (6.0, 9.0),
            (20.0, 9.0),
            (20.0, 21.0),
            (6.0, 21.0),
            (2.0, 15.0),
            (24.0, 15.0),
        ):
            with self.subTest(point=point):
                self.assertFalse(_inside_or_on(point, diamond))


class HoleContainmentTests(unittest.TestCase):
    def test_holes_flush_with_any_side_of_the_outline_are_inside(self):
        for label, hole in {
            "right": (380.0, 100.0, 480.0, 100.0, 480.0, 200.0, 380.0, 200.0),
            "top": (100.0, 260.0, 200.0, 260.0, 200.0, 360.0, 100.0, 360.0),
            "left": (0.0, 100.0, 100.0, 100.0, 100.0, 200.0, 0.0, 200.0),
            "bottom": (100.0, 0.0, 200.0, 0.0, 200.0, 100.0, 100.0, 100.0),
        }.items():
            with self.subTest(label=label):
                _validate_hole(SQUARE, hole)

    def test_a_hole_flush_with_a_wall_is_inside_in_every_rotation(self):
        flush = (0, 100, 100, 100, 100, 200, 0, 200)
        for degrees in TURNS:
            with self.subTest(degrees=degrees):
                _validate_hole(
                    _turned(SQUARE, degrees, 300.0), _turned(flush, degrees, 300.0)
                )

    def test_a_hole_slightly_past_a_wall_is_refused_in_every_rotation(self):
        left = -HUNDREDTH_OF_A_POINT_IN
        past = (left, 100, 100, 100, 100, 200, left, 200)
        for degrees in TURNS:
            with self.subTest(degrees=degrees), self.assertRaises(ChangesetError):
                _validate_hole(
                    _turned(SQUARE, degrees, 300.0), _turned(past, degrees, 300.0)
                )

    def test_a_hole_flush_with_a_wall_that_covers_a_column_on_it_is_refused(self):
        room = (0, 0, 110, 0, 110, 20, 130, 20, 130, 0, 480, 0, 480, 320, 0, 320)
        for hole in (_box(100, 0, 200, 100), _box(20, 0, 300, 100)):
            for degrees, offset in itertools.product(range(0, 360, 7), (0.0, 300.0)):
                with self.subTest(hole=hole, degrees=degrees, offset=offset):
                    with self.assertRaises(ChangesetError) as raised:
                        _validate_hole(
                            _turned(room, degrees, offset),
                            _turned(hole, degrees, offset),
                        )
                    self.assertEqual(raised.exception.code, "invalid_geometry")

    def test_a_long_hole_edge_just_past_a_wall_still_finds_the_column_on_it(self):
        room = (0, 0, 550, 0, 550, 100, 650, 100, 650, 0, 2400, 0, 2400, 1600, 0, 1600)
        for start in (0.0, -1e-10):
            with self.subTest(start=start):
                with self.assertRaises(ChangesetError) as raised:
                    _validate_hole(room, (100, start, 1500, start, 1500, 500, 100, 500))
                self.assertEqual(raised.exception.code, "invalid_geometry")

    def test_a_hole_flush_with_a_wall_beside_a_column_is_inside(self):
        room = (0, 0, 110, 0, 110, 20, 130, 20, 130, 0, 480, 0, 480, 320, 0, 320)
        hole = (130, 0, 200, 0, 200, 100, 100, 100, 100, 0, 110, 0, 110, 20, 130, 20)
        for degrees in range(0, 360, 7):
            with self.subTest(degrees=degrees):
                _validate_hole(
                    _turned(room, degrees, 300.0), _turned(hole, degrees, 300.0)
                )

    def test_a_hole_inside_the_bounding_box_of_a_slanted_edge_is_outside(self):
        triangle = (0.0, 0.0, 100.0, 0.0, 0.0, 100.0)
        with self.assertRaises(ChangesetError):
            _validate_hole(triangle, (70.0, 70.0, 90.0, 70.0, 90.0, 90.0))

    def test_an_edge_crossing_a_narrow_notch_is_refused(self):
        notched = (0.0, 0.0, 100.0, 0.0, 100.0, 100.0, 80.0, 100.0)
        notched += (80.0, 55.0, 78.0, 55.0, 78.0, 100.0, 0.0, 100.0)
        crossing = (10.0, 10.0, 90.0, 10.0, 90.0, 60.0, 10.0, 60.0)
        with self.assertRaises(ChangesetError) as raised:
            _validate_hole(notched, crossing)
        self.assertEqual(raised.exception.code, "invalid_geometry")
        _validate_hole(notched, (10.0, 10.0, 90.0, 10.0, 90.0, 50.0, 10.0, 50.0))

    def test_a_vertex_in_a_notch_is_refused_even_when_its_edges_pass_corners(self):
        notched = (0.0, 0.0, 30.0, 0.0, 30.0, 20.0, 20.0, 20.0)
        notched += (20.0, 10.0, 10.0, 10.0, 10.0, 20.0, 0.0, 20.0)
        through_corners = (15.0, 11.0, 2.5, 8.5, 27.5, 8.5)
        with self.assertRaises(ChangesetError):
            _validate_hole(notched, through_corners)

    def test_touching_the_outline_at_one_point_is_not_crossing_it(self):
        l_slab = (0.0, 0.0, 480.0, 0.0, 480.0, 180.0, 240.0, 180.0)
        l_slab += (240.0, 360.0, 0.0, 360.0)
        _validate_hole(l_slab, (120.0, 240.0, 100.0, 100.0, 360.0, 120.0))
        _validate_hole(SQUARE, (240.0, 0.0, 300.0, 100.0, 180.0, 100.0))

    def test_a_hole_filling_a_notch_is_found_by_its_edge_midpoints(self):
        top_notch = (-30.0, -30.0, 30.0, -30.0, 30.0, 30.0, 10.0, 30.0)
        top_notch += (10.0, 21.0, -10.0, 21.0, -10.0, 30.0, -30.0, 30.0)
        right_notch = (-30.0, -30.0, 30.0, -30.0, 30.0, -10.0, 21.0, -10.0)
        right_notch += (21.0, 10.0, 30.0, 10.0, 30.0, 30.0, -30.0, 30.0)
        for label, outline, hole in (
            ("top", top_notch, (-10.0, 30.0, 10.0, 30.0, 10.0, 21.0, -10.0, 21.0)),
            ("right", right_notch, (30.0, -10.0, 30.0, 10.0, 21.0, 10.0, 21.0, -10.0)),
        ):
            with (
                self.subTest(label=label),
                self.assertRaises(ChangesetError),
            ):
                _validate_hole(outline, hole)


def _points(ring):
    return list(zip(ring[0::2], ring[1::2], strict=True))


def _flat(points):
    return tuple(value for point in points for value in point)


class HoleThatCoversTheOutlineTests(unittest.TestCase):
    def assert_refused(self, outline, hole):
        with self.assertRaises(ChangesetError) as raised:
            _validate_hole(outline, hole)
        self.assertEqual(
            (raised.exception.code, raised.exception.message),
            ("invalid_geometry", AI_CHANGESET_MESSAGE_EVERY_HOLE_MUST_LIE_INSIDE_ITS),
        )

    def test_the_outline_as_a_hole_is_refused_from_every_corner_both_ways(self):
        for count in (3, 8, 11):
            outline = _circle(count, 100.0)
            points = _points(outline)
            for start in range(count):
                turned = points[start:] + points[:start]
                for order in (turned, turned[::-1]):
                    with self.subTest(count=count, hole=order[0], next=order[1]):
                        self.assert_refused(outline, _flat(order))

    def test_the_outline_with_more_corners_or_a_tiny_shift_is_refused_as_a_hole(self):
        for degrees in TURNS:
            outline = _turned(SQUARE, degrees, 300.0)
            points = _points(outline)
            (ax, ay), (bx, by) = points[1], points[2]
            on_the_side = (ax + (bx - ax) * 0.37, ay + (by - ay) * 0.37)
            for label, hole in {
                "corner twice": [*points[2:], *points[:2], points[1]],
                "closed": [*points[1:], points[0], points[1]],
                "corner on a side": [*points[:2], on_the_side, *points[2:]],
                "shifted": [(x + 1e-10, y + 1e-10) for x, y in points[::-1]],
                "a hair smaller": [
                    (300 + (x - 300) * (1 - 1e-12), 300 + (y - 300) * (1 - 1e-12))
                    for x, y in points
                ],
            }.items():
                with self.subTest(label=label, degrees=degrees):
                    self.assert_refused(outline, _flat(hole))

    def test_a_traced_hole_equal_to_the_outline_is_left_out(self):
        outline = _circle(8, 100.0)
        points = _points(outline)
        for start in range(8):
            with self.subTest(start=start):
                slab = simplify_slab(outline, [_flat(points[start:] + points[:start])])
                self.assertEqual((slab.holes, slab.holes_dropped), ((), 1))

    def test_a_hole_that_leaves_a_thin_rim_is_still_accepted(self):
        for degrees in TURNS:
            with self.subTest(degrees=degrees):
                _validate_hole(
                    _turned(SQUARE, degrees, 300.0),
                    _turned(_box(0.01, 0.01, 479.99, 359.99), degrees, 300.0),
                )
                _validate_hole(
                    _turned(SQUARE, degrees, 300.0),
                    _turned(_box(0, 0, 480, 359.99), degrees, 300.0),
                )

    def test_an_outline_far_away_with_one_more_corner_is_refused_as_its_hole(self):
        for offset, radius in ((1e6, 1.0), (1e7, 100.0), (1e8, 10000.0)):
            for degrees in TURNS:
                outline = _turned(_circle(9, radius), degrees, offset)
                points = _points(outline)
                (ax, ay), (bx, by) = points[0], points[1]
                on_the_side = ((ax + bx) / 2, (ay + by) / 2)
                with self.subTest(offset=offset, degrees=degrees):
                    self.assert_refused(
                        outline, _flat([points[0], on_the_side, *points[1:]])
                    )

    def test_a_thin_rim_far_from_the_origin_is_still_accepted(self):
        for degrees in TURNS:
            with self.subTest(degrees=degrees):
                _validate_hole(
                    _turned(_box(0, 0, 1000, 2), degrees, 1e7),
                    _turned(_box(0.01, 0, 1000, 2), degrees, 1e7),
                )


class HolesThatCoverTheOutlineTogetherTests(unittest.TestCase):
    def test_holes_that_leave_nothing_of_the_slab_are_refused(self):
        for label, holes in {
            "two halves": (_box(0, 0, 240, 360), _box(240, 0, 480, 360)),
            "two triangles": (SQUARE[:6], (0.0, 0.0, 480.0, 360.0, 0.0, 360.0)),
        }.items():
            for degrees in TURNS:
                with self.subTest(label=label, degrees=degrees):
                    with self.assertRaises(ChangesetError) as raised:
                        ProposedTakeoff(
                            "t1",
                            "page-1",
                            "c1",
                            _turned(SQUARE, degrees, 300.0),
                            tuple(_turned(hole, degrees, 300.0) for hole in holes),
                        ).validate()
                    self.assertEqual(
                        raised.exception.message,
                        AI_CHANGESET_MESSAGE_A_POLYGON_MUST_ENCLOSE_AN_AREA,
                    )

    def test_two_holes_with_a_thin_strip_between_them_are_accepted(self):
        ProposedTakeoff(
            "t1",
            "page-1",
            "c1",
            SQUARE,
            (_box(0, 0, 240, 360), _box(240.01, 0, 480, 360)),
        ).validate()


class ResolutionTests(unittest.TestCase):
    def test_open_high_impact_assumptions_block_even_when_values_are_given(self):
        changeset = _changeset(assumptions=(_assumption("a1", SUBJECT_THICKNESS),))
        with self.assertRaises(ChangesetError) as raised:
            changeset.resolved_conditions()
        self.assertEqual(
            (raised.exception.code, raised.exception.message),
            (
                "assumption_unresolved",
                AI_CHANGESET_MESSAGE_HIGH_IMPACT_ASSUMPTIONS_MUST_BE_ACCEPTED,
            ),
        )

    def test_thickness_must_be_above_zero_and_at_most_120_inches(self):
        for thickness, accepted in (
            (0.0, False),
            (0.5, True),
            (120.0, True),
            (120.0001, False),
        ):
            with self.subTest(thickness=thickness):
                changeset = _changeset(
                    conditions=(ProposedCondition("c1", "Slab", thickness, None),)
                )
                if accepted:
                    (condition,) = changeset.resolved_conditions()
                    self.assertEqual(condition.thickness_in, thickness)
                else:
                    with self.assertRaises(ChangesetError) as raised:
                        changeset.resolved_conditions()
                    self.assertEqual(raised.exception.code, "assumption_unresolved")

    def test_a_thickness_override_that_is_not_a_finite_number_is_unresolved(self):
        for text in ("eight", "nan", "inf"):
            with self.subTest(text=text):
                changeset = _changeset(
                    assumptions=(
                        replace(
                            _assumption(),
                            status=ASSUMPTION_OVERRIDDEN,
                            override_value=text,
                        ),
                    )
                )
                self.assertIsNone(quantity_delta(changeset)[0].volume_cy)
                with self.assertRaises(ChangesetError) as raised:
                    changeset.resolved_conditions()
                self.assertEqual(raised.exception.code, "assumption_unresolved")

    def test_effective_values_follow_the_assumption_status(self):
        open_item = _assumption(value="8")
        self.assertIsNone(open_item.effective_value)
        self.assertEqual(
            replace(open_item, status=ASSUMPTION_ACCEPTED).effective_value, "8"
        )
        self.assertEqual(
            replace(
                open_item, status=ASSUMPTION_OVERRIDDEN, override_value="10"
            ).effective_value,
            "10",
        )

    def test_a_later_resolved_assumption_supplies_the_value(self):
        changeset = _changeset(
            assumptions=(
                _assumption("a1", SUBJECT_OTHER, value="1"),
                replace(
                    _assumption("a2", SUBJECT_OTHER, value="2"),
                    status=ASSUMPTION_ACCEPTED,
                ),
            )
        )
        self.assertEqual(changeset.assumption_value("c1", SUBJECT_OTHER), "2")
        self.assertIsNone(changeset.assumption_value("c1", SUBJECT_THICKNESS))

    def test_resolved_scale_needs_a_scale_and_no_open_high_impact_assumptions(self):
        scale = ProposedScale("page-3", 0.25, 12.0, 0.125, 12.0, 0.4)
        without = _changeset(kind=KIND_SCALE, conditions=(), takeoffs=())
        with self.assertRaises(ChangesetError) as raised:
            without.resolved_scale()
        self.assertEqual(
            (raised.exception.code, raised.exception.message),
            ("invalid_state", AI_CHANGESET_MESSAGE_THIS_CHANGESET_HAS_NO_SCALE),
        )
        blocked = replace(
            without, scale=scale, assumptions=(_assumption("a1", SUBJECT_SCALE),)
        )
        with self.assertRaises(ChangesetError) as raised:
            blocked.resolved_scale()
        self.assertEqual(raised.exception.code, "assumption_unresolved")
        accepted = replace(
            blocked,
            assumptions=(replace(blocked.assumptions[0], status=ASSUMPTION_ACCEPTED),),
        )
        self.assertIs(accepted.resolved_scale(), scale)


if __name__ == "__main__":
    unittest.main()
