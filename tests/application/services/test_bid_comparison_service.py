import math
import unittest
from copy import deepcopy
from dataclasses import replace

from ost_visualizer.application.dtos.mcp_context_dtos import (
    MCP_BID_COMPARISON_DEFAULT_LIMIT,
    MCP_STATUS_DUPLICATE_REF_NO,
    McpBidComparisonCountsDto,
    McpBidComparisonMetaDto,
    McpBidDto,
    McpBidMetadataChangeDto,
    McpDuplicateRefNoDto,
)
from ost_visualizer.application.services.bid_comparison_service import (
    BidComparisonService,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.file_results import BidLoadResult
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.uom_service import (
    UOM_CUBIC_FEET,
    UOM_CUBIC_YARDS,
    UOM_LINEAR_FEET,
    UOM_LINEAR_YARDS,
    UOM_SQUARE_FEET,
)
from ost_visualizer.shared.texts import (
    BID_COMPARISON_SERVICE_MESSAGE_ADDITIONAL_WARNINGS_OMITTED,
    BID_COMPARISON_SERVICE_MESSAGE_AFFECTED_PAGES_TRUNCATED_TO_OF_PAGES,
    BID_COMPARISON_SERVICE_MESSAGE_CONTAINS_MIXED_UOM_LABELS_REPORTING,
)

_STEM_WALL_REF_NO = 818


_REF_818_OLD_LENGTHS = (9.2, 2.1, 3.4, 2.7, 1.0, 919.6)
_REF_818_NEW_LENGTHS = tuple(reversed(_REF_818_OLD_LENGTHS))


def _condition(uid: str, ref_no: int, name: str = "Condition", notes: str = ""):
    return Condition(
        uid=uid,
        ref_no=ref_no,
        name=name,
        notes=notes,
        cdn_type_name="Type A",
        condition_type=Condition.TYPE_LINEAR,
        calc_type1=1,
        calc_type2=3,
        calc_type3=20,
        uom1=UOM_LINEAR_FEET,
        uom2=UOM_SQUARE_FEET,
        uom3=UOM_CUBIC_YARDS,
        height=12.0,
        width=12.0,
        depth=12.0,
        thickness=12.0,
    )


def _takeoff(uid: str, condition_uid: str, page_uid: str, length: float = 12.0):
    return Takeoff(
        uid=uid,
        condition_uid=condition_uid,
        page_uid=page_uid,
        position=[0.0, 0.0, length, 0.0],
    )


def _bid_data(conditions, takeoffs, page_prefix: str):
    pages = {
        f"{page_prefix}-a": Page(uid=f"{page_prefix}-a", name="A.pdf"),
        f"{page_prefix}-b": Page(uid=f"{page_prefix}-b", name="B.pdf"),
        f"{page_prefix}-c": Page(uid=f"{page_prefix}-c", name="C.pdf"),
    }
    return BidLoadResult(
        bid_conditions={condition.uid: condition for condition in conditions},
        bid_takeoffs=takeoffs,
        pages=pages,
    )


class BidComparisonServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = BidComparisonService()

    def _comparison(self, include_details=False):
        old_conditions = [
            _condition("old-1", 1, "Unchanged"),
            _condition("old-2", 2, "Quantity"),
            _condition("old-3", 3, "Metadata", notes="old note"),
            _condition("old-4", 4, "Page distribution"),
            _condition("old-6", 6, "Removed"),
        ]
        new_conditions = [
            _condition("new-1", 1, "Unchanged"),
            _condition("new-2", 2, "Quantity"),
            _condition("new-3", 3, "Metadata", notes="new note"),
            _condition("new-4", 4, "Page distribution"),
            _condition("new-5", 5, "Added"),
        ]
        old_takeoffs = [
            _takeoff("old-t1", "old-1", "old-a"),
            _takeoff("old-t2", "old-2", "old-a"),
            _takeoff("old-t4", "old-4", "old-a"),
            _takeoff("old-t6a", "old-6", "old-c"),
            _takeoff("old-t6b", "old-6", "old-c"),
            _takeoff("old-t6c", "old-6", "old-c"),
        ]
        new_takeoffs = [
            _takeoff("new-t1", "new-1", "new-a"),
            _takeoff("new-t2", "new-2", "new-a", length=24.0),
            _takeoff("new-t4", "new-4", "new-b"),
            _takeoff("new-t5a", "new-5", "new-c"),
            _takeoff("new-t5b", "new-5", "new-c"),
        ]
        return self.service.compare(
            old_bid=McpBidDto(
                uid="old", name="Old Bid", condition_count=5, page_count=3
            ),
            new_bid=McpBidDto(
                uid="new", name="New Bid", condition_count=5, page_count=3
            ),
            old_data=_bid_data(old_conditions, old_takeoffs, "old"),
            new_data=_bid_data(new_conditions, new_takeoffs, "new"),
            limit=MCP_BID_COMPARISON_DEFAULT_LIMIT,
            include_details=include_details,
        )

    def _compare_takeoff_lengths(self, old_lengths, new_lengths):
        old_condition = _condition("old", 1)
        new_condition = _condition("new", 1)
        return self.service.compare(
            old_bid=McpBidDto(uid="old", name="Old"),
            new_bid=McpBidDto(uid="new", name="New"),
            old_data=_bid_data(
                [old_condition],
                [
                    _takeoff(f"old-{index}", "old", "old-a", length)
                    for index, length in enumerate(old_lengths)
                ],
                "old",
            ),
            new_data=_bid_data(
                [new_condition],
                [
                    _takeoff(f"new-{index}", "new", "new-a", length)
                    for index, length in enumerate(new_lengths)
                ],
                "new",
            ),
            limit=MCP_BID_COMPARISON_DEFAULT_LIMIT,
            include_details=True,
        )

    def test_classifies_unchanged_changed_added_and_removed_by_ref_no(self):
        result = self._comparison(include_details=True)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data.counts, McpBidComparisonCountsDto(1, 3, 1, 1))
        details = {detail.ref_no: detail for detail in result.data.details}
        self.assertEqual(
            [detail.ref_no for detail in result.data.details], [2, 3, 4, 5, 6]
        )
        self.assertNotIn(1, details)
        self.assertEqual(details[2].classification, "changed")
        self.assertTrue(details[2].quantity_changed)
        self.assertFalse(details[2].metadata_changed)
        self.assertFalse(details[2].takeoff_count_changed)
        self.assertEqual(details[2].affected_pages, ["A.pdf"])
        self.assertTrue(details[3].metadata_changed)
        self.assertFalse(details[3].quantity_changed)
        self.assertEqual(details[4].affected_pages, ["A.pdf", "B.pdf"])
        self.assertFalse(details[4].quantity_changed)
        self.assertEqual(details[5].classification, "added")
        self.assertEqual(details[5].affected_pages, ["C.pdf"])
        self.assertEqual(details[6].classification, "removed")
        self.assertEqual(details[6].affected_pages, ["C.pdf"])

    def test_aggregates_only_by_type_with_quantities_counts_and_page_names(self):
        result = self._comparison()
        self.assertEqual(len(result.data.groups), 1)
        group = result.data.groups[0]
        self.assertEqual(group.cdn_type_name, "Type A")
        self.assertEqual(group.total_affected, 5)
        self.assertEqual((group.changed, group.added, group.removed), (3, 1, 1))
        self.assertEqual(group.qty1.uom_label, "LF")
        self.assertEqual(group.qty2.uom_label, "SF")
        self.assertEqual(group.qty3.uom_label, "CY")
        self.assertAlmostEqual(group.qty1.old, 5.0)
        self.assertAlmostEqual(group.qty1.new, 5.0)
        self.assertAlmostEqual(group.qty2.old, 5.0)
        self.assertAlmostEqual(group.qty2.new, 5.0)
        self.assertAlmostEqual(group.qty3.old, 5.0 / 27.0)
        self.assertAlmostEqual(group.qty3.new, 5.0 / 27.0)
        self.assertEqual(group.takeoffs, {"old": 5, "new": 4})
        self.assertEqual(group.affected_pages, ["A.pdf", "B.pdf", "C.pdf"])
        self.assertEqual(result.data.details, [])
        self.assertFalse(result.meta.details_included)

    def test_reports_top_level_bid_metadata_changes(self):
        result = self._comparison()
        self.assertTrue(result.data.bid_metadata_changed)
        changes = {change.field: change for change in result.data.bid_metadata_changes}
        self.assertEqual(changes["name"].old, "Old Bid")
        self.assertEqual(changes["name"].new, "New Bid")
        self.assertNotIn("uid", changes)
        self.assertNotIn("selected_page_uid", changes)
        self.assertEqual(
            result.data.bid_metadata_changes,
            [McpBidMetadataChangeDto("name", "Old Bid", "New Bid")],
        )

    def _compare_data(self, old_data, new_data, limit=10, include_details=True):
        return self.service.compare(
            McpBidDto("old", "Bid"),
            McpBidDto("new", "Bid"),
            old_data,
            new_data,
            limit=limit,
            include_details=include_details,
        )

    def test_each_changed_bid_field_is_reported_under_its_own_name(self):
        old = McpBidDto(
            uid="old",
            name="Bid",
            project_name="North",
            bid_no=36,
            job_id="J-1",
            status="Open",
            estimator="Ana",
            page_count=3,
            condition_count=5,
        )
        for field_name, new_value in (
            ("name", "Other bid"),
            ("project_name", "South"),
            ("bid_no", 37),
            ("job_id", "J-2"),
            ("status", "Won"),
            ("estimator", "Luis"),
            ("page_count", 4),
            ("condition_count", 6),
        ):
            with self.subTest(field_name=field_name):
                result = self.service.compare(
                    old,
                    replace(old, uid="new", **{field_name: new_value}),
                    _bid_data([], [], "old"),
                    _bid_data([], [], "new"),
                    limit=10,
                )
                self.assertIs(result.data.bid_metadata_changed, True)
                self.assertEqual(
                    result.data.bid_metadata_changes,
                    [
                        McpBidMetadataChangeDto(
                            field_name, getattr(old, field_name), new_value
                        )
                    ],
                )

    def test_a_change_of_any_condition_property_marks_the_condition_changed(self):
        for field_name, new_value in (
            ("name", "Renamed"),
            ("condition_type", Condition.TYPE_COUNT),
            ("thickness", 6.0),
            ("height", 24.0),
            ("width", 24.0),
            ("depth", 24.0),
            ("rise", 1.0),
            ("run", 1.0),
            ("shape", 1),
            ("color_fill", 255),
            ("z_value", 1.0),
            ("is_top", True),
            ("cdn_type_name", "Type B"),
            ("pattern", 1),
            ("spacing", 1.0),
            ("layer_visible", False),
            ("uom1", UOM_LINEAR_YARDS),
            ("uom2", UOM_LINEAR_FEET),
            ("uom3", UOM_CUBIC_FEET),
            ("calc_type1", 2),
            ("calc_type2", 2),
            ("calc_type3", 2),
            ("display_size", 50.0),
            ("drop_run", True),
            ("drop_value", 1.0),
            ("notes", "note"),
            ("round_quantity", True),
            ("round_up", 1.0),
            ("trim", True),
            ("is_curved_segment", True),
            ("grid", True),
            ("grid_size1", 24.0),
            ("grid_size2", 24.0),
            ("gap", 1.0),
            ("display_dimension", True),
            ("display_name", True),
            ("display_grid_while_drawing", True),
        ):
            with self.subTest(field_name=field_name):
                old = _condition("old", 1)
                self.assertNotEqual(getattr(old, field_name), new_value)
                result = self._compare_data(
                    _bid_data([old], [], "old"),
                    _bid_data(
                        [replace(old, uid="new", **{field_name: new_value})], [], "new"
                    ),
                )
                self.assertEqual(
                    result.data.counts, McpBidComparisonCountsDto(changed=1)
                )
                self.assertIs(result.data.details[0].metadata_changed, True)

    def test_details_name_the_condition_in_each_bid(self):
        result = self._compare_data(
            _bid_data(
                [_condition("o1", 1, "Slab"), _condition("o2", 2, "Beam")], [], "old"
            ),
            _bid_data(
                [_condition("n1", 1, "Slab on grade"), _condition("n3", 3, "Wall")],
                [],
                "new",
            ),
        )
        self.assertEqual(
            [
                (item.ref_no, item.old_condition_name, item.new_condition_name)
                for item in result.data.details
            ],
            [(1, "Slab", "Slab on grade"), (2, "Beam", None), (3, None, "Wall")],
        )

    def test_a_comparison_without_details_reports_none_even_over_the_limit(self):
        result = self._compare_data(
            _bid_data([], [], "old"),
            _bid_data([_condition("n1", 1), _condition("n2", 2)], [], "new"),
            limit=1,
            include_details=False,
        )
        self.assertEqual(result.data.details, [])
        self.assertEqual(
            result.meta,
            McpBidComparisonMetaDto(limit=1, returned_count=1, total_count=1),
        )

    def test_duplicates_that_just_fit_the_limit_keep_the_bid_changes(self):
        result = self.service.compare(
            McpBidDto("old", "Old"),
            McpBidDto("new", "New"),
            _bid_data([_condition("a", 7), _condition("b", 7)], [], "old"),
            _bid_data([], [], "new"),
            limit=1,
        )
        self.assertEqual(result.status, MCP_STATUS_DUPLICATE_REF_NO)
        self.assertIs(result.data.bid_metadata_changed, True)
        self.assertEqual(
            result.data.bid_metadata_changes,
            [McpBidMetadataChangeDto("name", "Old", "New")],
        )
        self.assertEqual(
            result.meta,
            McpBidComparisonMetaDto(limit=1, returned_count=1, total_count=1),
        )

    def test_pages_that_just_fit_the_limit_are_all_listed_without_a_warning(self):
        result = self._compare_data(
            _bid_data([], [], "old"),
            _bid_data(
                [_condition("c", 1)],
                [_takeoff("a", "c", "new-a"), _takeoff("b", "c", "new-b")],
                "new",
            ),
            limit=2,
        )
        self.assertEqual(result.data.groups[0].affected_pages, ["A.pdf", "B.pdf"])
        self.assertEqual(result.data.warnings, [])

    def test_a_removed_group_keeps_its_units_and_a_missing_unit_is_no_mixture(self):
        with_units = _condition("o1", 1)
        without_unit = replace(_condition("o2", 2), uom1=999)
        for label, conditions, expected_label in (
            ("removed", [with_units], "LF"),
            ("one without unit", [with_units, without_unit], "LF"),
            ("none with unit", [without_unit], ""),
        ):
            with self.subTest(label):
                result = self._compare_data(
                    _bid_data(conditions, [], "old"), _bid_data([], [], "new")
                )
                group = result.data.groups[0]
                self.assertEqual(group.qty1.uom_label, expected_label)
                self.assertEqual(group.qty2.uom_label, "SF")
                self.assertEqual(result.data.warnings, [])

    def test_unnamed_pages_and_types_are_listed_as_unknown(self):
        condition = replace(_condition("c", 1), cdn_type_name="")
        new_data = _bid_data([condition], [_takeoff("t", "c", "new-a")], "new")
        new_data.pages["new-a"].name = ""
        result = self._compare_data(_bid_data([], [], "old"), new_data)
        self.assertEqual(result.data.groups[0].cdn_type_name, "Unknown")
        self.assertEqual(result.data.groups[0].affected_pages, ["Unknown page"])

    def test_pages_with_the_same_name_count_their_takeoffs_together(self):
        def bid(prefix, first_page_takeoffs):
            data = _bid_data(
                [_condition("c", 1)],
                [
                    _takeoff(
                        f"t{index}",
                        "c",
                        f"{prefix}-a" if index < first_page_takeoffs else f"{prefix}-b",
                    )
                    for index in range(3)
                ],
                prefix,
            )
            data.pages[f"{prefix}-b"].name = "A.pdf"
            return data

        self.assertEqual(
            self._compare_data(bid("old", 1), bid("new", 2)).data.counts,
            McpBidComparisonCountsDto(unchanged=1),
        )

    def test_duplicate_ref_no_aborts_matching_with_structured_warning(self):
        old_conditions = [
            _condition("old-a", 7, "First"),
            _condition("old-b", 7, "Second"),
        ]
        result = self.service.compare(
            old_bid=McpBidDto(uid="old", name="Old"),
            new_bid=McpBidDto(uid="new", name="New"),
            old_data=_bid_data(old_conditions, [], "old"),
            new_data=_bid_data([_condition("new-a", 7)], [], "new"),
            limit=MCP_BID_COMPARISON_DEFAULT_LIMIT,
        )
        self.assertEqual(result.status, MCP_STATUS_DUPLICATE_REF_NO)
        self.assertEqual(result.data.groups, [])
        self.assertEqual(result.data.duplicate_ref_nos[0].bid, "old")
        self.assertEqual(result.data.duplicate_ref_nos[0].ref_no, 7)
        self.assertEqual(result.data.duplicate_ref_nos[0].condition_count, 2)
        self.assertIn("comparison was not performed", result.data.warnings[0])
        self.assertEqual(
            result.data.duplicate_ref_nos,
            [McpDuplicateRefNoDto("old", 7, 2, ["First", "Second"])],
        )
        self.assertEqual(result.data.details, [])
        self.assertEqual(result.data.counts, McpBidComparisonCountsDto())

    def test_zero_ref_no_is_matched_directly_without_uid_or_name_fallback(self):
        result = self.service.compare(
            old_bid=McpBidDto(uid="old", name="Old"),
            new_bid=McpBidDto(uid="new", name="New"),
            old_data=_bid_data([_condition("old-zero", 0, "Old name")], [], "old"),
            new_data=_bid_data([_condition("new-zero", 0, "New name")], [], "new"),
            limit=MCP_BID_COMPARISON_DEFAULT_LIMIT,
            include_details=True,
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data.counts.changed, 1)
        self.assertEqual(result.data.details[0].ref_no, 0)
        self.assertTrue(result.data.details[0].metadata_changed)

    def test_duplicate_zero_ref_no_is_detected_on_each_bid_independently(self):
        result = self.service.compare(
            old_bid=McpBidDto(uid="old", name="Old"),
            new_bid=McpBidDto(uid="new", name="New"),
            old_data=_bid_data(
                [_condition("old-a", 0), _condition("old-b", 0)], [], "old"
            ),
            new_data=_bid_data(
                [_condition("new-a", 0), _condition("new-b", 0)], [], "new"
            ),
            limit=MCP_BID_COMPARISON_DEFAULT_LIMIT,
        )
        self.assertEqual(result.status, MCP_STATUS_DUPLICATE_REF_NO)
        self.assertEqual(
            {
                (duplicate.bid, duplicate.ref_no)
                for duplicate in result.data.duplicate_ref_nos
            },
            {("old", 0), ("new", 0)},
        )
        self.assertEqual(len(result.data.warnings), 2)

    def test_visibility_change_reports_the_condition_page(self):
        old_condition = _condition("old", 1)
        new_condition = _condition("new", 1)
        new_condition.layer_visible = False
        result = self.service.compare(
            old_bid=McpBidDto(uid="old", name="Old"),
            new_bid=McpBidDto(uid="new", name="New"),
            old_data=_bid_data(
                [old_condition], [_takeoff("old-t", "old", "old-a")], "old"
            ),
            new_data=_bid_data(
                [new_condition], [_takeoff("new-t", "new", "new-a")], "new"
            ),
            limit=MCP_BID_COMPARISON_DEFAULT_LIMIT,
            include_details=True,
        )
        detail = result.data.details[0]
        self.assertTrue(detail.visible_takeoff_count_changed)
        self.assertTrue(detail.metadata_changed)
        self.assertTrue(detail.quantity_changed)
        self.assertEqual(detail.affected_pages, ["A.pdf"])
        self.assertEqual(result.data.counts, McpBidComparisonCountsDto(changed=1))
        self.assertEqual(result.data.groups[0].takeoffs, {"old": 1, "new": 1})
        self.assertEqual(result.data.groups[0].qty1.old, 1.0)
        self.assertEqual(result.data.groups[0].qty1.new, 0.0)

    def test_mixed_uom_warning_uses_target_label(self):
        old_condition = _condition("old", 1)
        new_condition = _condition("new", 1)
        new_condition.uom1 = UOM_LINEAR_YARDS
        result = self.service.compare(
            old_bid=McpBidDto(uid="old", name="Old"),
            new_bid=McpBidDto(uid="new", name="New"),
            old_data=_bid_data(
                [old_condition], [_takeoff("old-t", "old", "old-a")], "old"
            ),
            new_data=_bid_data(
                [new_condition], [_takeoff("new-t", "new", "new-a")], "new"
            ),
            limit=MCP_BID_COMPARISON_DEFAULT_LIMIT,
        )
        self.assertEqual(result.data.groups[0].qty1.uom_label, "LY")
        self.assertEqual(
            result.data.warnings,
            [
                BID_COMPARISON_SERVICE_MESSAGE_CONTAINS_MIXED_UOM_LABELS_REPORTING.format(
                    group_name="Type A",
                    quantity_number=1,
                    labels="LF, LY",
                    selected_label="LY",
                )
            ],
        )

    def test_tiny_quantity_float_noise_is_unchanged(self):
        old_total = sum(length / 12.0 for length in _REF_818_OLD_LENGTHS)
        new_total = sum(length / 12.0 for length in _REF_818_NEW_LENGTHS)
        expected = math.fsum(_REF_818_OLD_LENGTHS) / 12.0
        self.assertAlmostEqual(old_total, expected, delta=1e-12)
        self.assertAlmostEqual(new_total, expected, delta=1e-12)
        result = self._compare_takeoff_lengths(
            _REF_818_OLD_LENGTHS, _REF_818_NEW_LENGTHS
        )
        self.assertEqual(result.data.counts.unchanged, 1)
        self.assertEqual(result.data.counts.changed, 0)
        self.assertEqual(result.data.details, [])

    def test_meaningful_quantity_difference_is_changed(self):
        result = self._compare_takeoff_lengths([12.0], [12.01])
        self.assertEqual(result.data.counts.unchanged, 0)
        self.assertEqual(result.data.counts.changed, 1)
        self.assertTrue(result.data.details[0].quantity_changed)

    def test_bid_38647_to_36969_repro_has_expected_classification_counts(self):
        unchanged_refs = [*list(range(1, 782)), 818]
        changed_refs = list(range(783, 795))
        removed_refs = list(range(795, 802))
        added_ref = 802
        old_conditions = [
            _condition(
                f"old-{ref_no}",
                ref_no,
                (
                    "BA - To 4' Wall - Stem, Short or Pit Wall"
                    if ref_no == _STEM_WALL_REF_NO
                    else f"Condition {ref_no}"
                ),
            )
            for ref_no in unchanged_refs
        ]
        new_conditions = [
            _condition(
                f"new-{ref_no}",
                ref_no,
                (
                    "BA - To 4' Wall - Stem, Short or Pit Wall"
                    if ref_no == _STEM_WALL_REF_NO
                    else f"Condition {ref_no}"
                ),
            )
            for ref_no in unchanged_refs
        ]
        old_conditions.extend(
            _condition(f"old-{ref_no}", ref_no, notes="old") for ref_no in changed_refs
        )
        new_conditions.extend(
            _condition(f"new-{ref_no}", ref_no, notes="new") for ref_no in changed_refs
        )
        old_conditions.extend(
            _condition(f"old-{ref_no}", ref_no) for ref_no in removed_refs
        )
        new_conditions.append(_condition(f"new-{added_ref}", added_ref))
        result = self.service.compare(
            old_bid=McpBidDto(uid="38647", name="Bid 36", bid_no=36),
            new_bid=McpBidDto(uid="36969", name="Bid 35", bid_no=35),
            old_data=_bid_data(
                old_conditions,
                [
                    _takeoff(f"old-818-{index}", "old-818", "old-a", length)
                    for index, length in enumerate(_REF_818_OLD_LENGTHS)
                ],
                "old",
            ),
            new_data=_bid_data(
                new_conditions,
                [
                    _takeoff(f"new-818-{index}", "new-818", "new-a", length)
                    for index, length in enumerate(_REF_818_NEW_LENGTHS)
                ],
                "new",
            ),
            limit=5000,
            include_details=True,
        )
        counts = result.data.counts
        self.assertEqual(
            (counts.unchanged, counts.changed, counts.added, counts.removed),
            (782, 12, 1, 7),
        )
        self.assertNotIn(818, {detail.ref_no for detail in result.data.details})

    def test_details_and_groups_are_bounded_independently(self):
        first = _condition("new-2", 2)
        first.cdn_type_name = "Alpha"
        second = _condition("new-3", 3)
        second.cdn_type_name = "Beta"
        limited = self.service.compare(
            McpBidDto("old", "Old"),
            McpBidDto("new", "New"),
            _bid_data([_condition("old-1", 1)], [], "old"),
            _bid_data([first, second], [], "new"),
            include_details=True,
            limit=1,
        )
        self.assertEqual(limited.meta.returned_count, 1)
        self.assertEqual(limited.meta.detail_returned_count, 1)
        self.assertEqual(limited.meta.detail_total_count, 3)
        self.assertTrue(limited.meta.details_truncated)
        self.assertEqual(limited.meta.total_count, 3)
        self.assertTrue(limited.meta.truncated)
        self.assertTrue(limited.meta.has_more)
        self.assertEqual(
            [group.cdn_type_name for group in limited.data.groups], ["Alpha"]
        )
        self.assertEqual([detail.ref_no for detail in limited.data.details], [1])
        self.assertEqual(
            limited.data.counts, McpBidComparisonCountsDto(added=2, removed=1)
        )

    def test_empty_and_unchanged_bids_do_not_invent_affected_records(self):
        bid = McpBidDto(uid="same", name="Same")
        for conditions in ([], [_condition("condition", 1)]):
            with self.subTest(conditions=conditions):
                data = _bid_data(conditions, [], "page")
                before = deepcopy((bid, data))
                result = self.service.compare(
                    bid,
                    replace(bid, uid="different"),
                    data,
                    deepcopy(data),
                    limit=3,
                    include_details=True,
                )
                self.assertEqual(result.status, "ok")
                self.assertEqual(
                    result.data.counts,
                    McpBidComparisonCountsDto(unchanged=len(conditions)),
                )
                self.assertEqual(result.data.groups, [])
                self.assertEqual(result.data.details, [])
                self.assertEqual(result.data.warnings, [])
                self.assertEqual(result.data.bid_metadata_changes, [])
                self.assertFalse(result.data.bid_metadata_changed)
                self.assertEqual(
                    result.meta, McpBidComparisonMetaDto(limit=3, details_included=True)
                )
                self.assertEqual((bid, data), before)

    def test_quantity_tolerance_is_absolute_and_does_not_hide_large_total_change(self):
        for old, new, changed in (
            (12.0, 12.0 + 6e-9, False),
            (12.0, 12.0 + 24e-9, True),
            (1e12, 1e12 + 1.0, True),
        ):
            with self.subTest(old=old, new=new):
                result = self._compare_takeoff_lengths([old], [new])
                self.assertEqual(
                    result.data.counts,
                    McpBidComparisonCountsDto(
                        unchanged=int(not changed), changed=int(changed)
                    ),
                )
                self.assertEqual(len(result.data.details), int(changed))
                if changed:
                    self.assertTrue(result.data.details[0].quantity_changed)

    def test_equal_total_with_different_takeoff_count_is_still_changed(self):
        result = self._compare_takeoff_lengths([12.0], [6.0, 6.0])
        self.assertEqual(result.data.counts, McpBidComparisonCountsDto(changed=1))
        self.assertEqual(len(result.data.details), 1)
        detail = result.data.details[0]
        self.assertTrue(detail.takeoff_count_changed)
        self.assertTrue(detail.visible_takeoff_count_changed)
        self.assertFalse(detail.quantity_changed)
        self.assertFalse(detail.metadata_changed)
        self.assertEqual(result.data.groups[0].takeoffs, {"old": 1, "new": 2})

    def test_duplicate_results_and_condition_names_are_bounded_with_complete_counts(
        self,
    ):
        old = [
            _condition("a", 7, "Zulu"),
            _condition("b", 7, "alpha"),
            _condition("c", 8),
            _condition("d", 8),
        ]
        new = [_condition("e", 9, "Zulu"), _condition("f", 9, "alpha")]
        result = self.service.compare(
            McpBidDto("old", "Old"),
            McpBidDto("new", "New"),
            _bid_data(old, [], "old"),
            _bid_data(new, [], "new"),
            limit=1,
            include_details=True,
        )
        self.assertEqual(result.status, MCP_STATUS_DUPLICATE_REF_NO)
        self.assertEqual(
            result.data.duplicate_ref_nos,
            [McpDuplicateRefNoDto("new", 9, 2, ["alpha"])],
        )
        self.assertEqual(
            result.meta,
            McpBidComparisonMetaDto(
                limit=1,
                returned_count=1,
                total_count=3,
                truncated=True,
                has_more=True,
                details_included=True,
            ),
        )
        self.assertEqual(result.data.groups, [])
        self.assertEqual(result.data.details, [])
        self.assertEqual(
            result.data.warnings,
            [
                "new bid contains duplicate ref_no values; comparison was not performed.",
                "old bid contains duplicate ref_no values; comparison was not performed.",
            ],
        )

    def test_affected_page_lists_are_bounded_with_explicit_group_warning(self):
        old = _bid_data([], [], "old")
        new = _bid_data(
            [_condition("c", 1)],
            [
                _takeoff("a", "c", "new-a"),
                _takeoff("b", "c", "new-b"),
                _takeoff("c", "c", "new-c"),
            ],
            "new",
        )
        result = self.service.compare(
            McpBidDto("old", "Old"),
            McpBidDto("new", "New"),
            old,
            new,
            limit=1,
            include_details=True,
        )
        self.assertEqual(result.data.groups[0].affected_pages, ["A.pdf"])
        self.assertEqual(result.data.details[0].affected_pages, ["A.pdf"])
        self.assertEqual(
            result.data.warnings,
            [
                BID_COMPARISON_SERVICE_MESSAGE_AFFECTED_PAGES_TRUNCATED_TO_OF_PAGES.format(
                    group_name="Type A", page_limit=1, page_count=3
                )
            ],
        )
        self.assertEqual(result.data.groups[0].takeoffs, {"old": 0, "new": 3})
        self.assertEqual(
            result.meta,
            McpBidComparisonMetaDto(
                limit=1,
                returned_count=1,
                total_count=1,
                details_included=True,
                detail_returned_count=1,
                detail_total_count=1,
            ),
        )

    def test_warning_limit_reports_exact_number_of_omitted_warnings(self):
        old_conditions = []
        new_conditions = []
        for ref_no in range(51):
            old = _condition(f"old-{ref_no}", ref_no)
            old.cdn_type_name = f"Type {ref_no:02d}"
            new = replace(old, uid=f"new-{ref_no}", uom1=UOM_LINEAR_YARDS)
            old_conditions.append(old)
            new_conditions.append(new)
        result = self.service.compare(
            McpBidDto("old", "Old"),
            McpBidDto("new", "New"),
            _bid_data(old_conditions, [], "old"),
            _bid_data(new_conditions, [], "new"),
            limit=60,
        )
        self.assertEqual(len(result.data.groups), 51)
        self.assertEqual(result.data.counts, McpBidComparisonCountsDto(changed=51))
        self.assertEqual(
            result.data.warnings,
            [
                BID_COMPARISON_SERVICE_MESSAGE_CONTAINS_MIXED_UOM_LABELS_REPORTING.format(
                    group_name=f"Type {index:02d}",
                    quantity_number=1,
                    labels="LF, LY",
                    selected_label="LY",
                )
                for index in range(49)
            ]
            + [
                BID_COMPARISON_SERVICE_MESSAGE_ADDITIONAL_WARNINGS_OMITTED.format(
                    count=2
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
