import unittest
from copy import deepcopy
from itertools import combinations

from ost_visualizer.application.dtos.annotation_caption_dto import (
    AnnotationCaptionSettingsDto,
    ResolvedAnnotationCaptionDto,
)
from ost_visualizer.application.services.annotation_caption_resolver import (
    AnnotationCaptionResolver,
)
from ost_visualizer.domain.entities.annotation_caption import (
    ANNOTATION_CAPTION_ORDER,
    AnnotationCaptionId,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.uom_service import UOM_EACH, UOM_SQUARE_FEET
from tests.application.services.caption_support import (
    _area_fixture as _caption_support__area_fixture,
    _RecordingUomService as _caption_support__RecordingUomService,
)


class PdfAnnotationCaptionResolverTests(unittest.TestCase):
    def setUp(self):
        self.uom_service = _caption_support__RecordingUomService()
        self.resolver = AnnotationCaptionResolver(self.uom_service)
        self.condition, self.takeoff = _caption_support__area_fixture()

    def _resolve(self, *selected_ids, enabled=True, label="07 - Concrete"):
        return self.resolver.resolve(
            self.condition,
            self.takeoff,
            [],
            AnnotationCaptionSettingsDto(
                enabled=enabled,
                selected_ids=tuple(selected_ids),
            ),
            label,
        )

    def test_disabled_captions_resolve_to_empty_without_quantity_work(self):
        resolved = self._resolve(*ANNOTATION_CAPTION_ORDER, enabled=False)
        self.assertEqual(resolved, ResolvedAnnotationCaptionDto())
        self.assertEqual(self.uom_service.quantity_calls, [])

    def test_area_only_requests_only_canonical_area_quantity(self):
        self.assertEqual(
            self._resolve(AnnotationCaptionId.AREA),
            ResolvedAnnotationCaptionDto(("144.00 sf",), "", 1),
        )
        self.assertEqual(len(self.uom_service.quantity_calls), 1)
        _args, call = self.uom_service.quantity_calls[0]
        self.assertEqual(
            (call["calc_type1"], call["calc_type2"], call["calc_type3"]),
            (11, 0, 0),
        )
        self.assertEqual(
            (call["uom1"], call["uom2"], call["uom3"]),
            (UOM_SQUARE_FEET, UOM_EACH, UOM_EACH),
        )
        self.assertIs(call["round_quantity"], False)
        self.assertEqual(call["round_up"], 0.0)

    def test_volume_only_uses_bluebeam_prefix_and_unit(self):
        resolved = self._resolve(AnnotationCaptionId.VOLUME)
        self.assertEqual(resolved.lines, ("V = 5.33 cu yd",))
        self.assertEqual(resolved.measurement_types, 4)

    def test_multiple_captions_use_bluebeam_order_labels_and_formatting(self):
        resolved = self._resolve(*reversed(ANNOTATION_CAPTION_ORDER))
        self.assertEqual(
            resolved.lines,
            (
                "07 - Concrete",
                "L = 14,630.40 mm",
                "A = 144.00 sf",
                "V = 5.33 cu yd",
                "D = 1' - 0\"",
                "WA = 48 sf",
                "W = 3,657.60 mm",
                "H = 3,657.60 mm",
            ),
        )
        self.assertEqual(resolved.label, "07 - Concrete")
        self.assertEqual(resolved.measurement_types, 2303)
        self.assertEqual(len(self.uom_service.quantity_calls), 1)

    def test_inapplicable_depth_caption_is_omitted_but_selection_mask_is_explicit(self):
        self.condition.thickness = 0.0
        resolved = self._resolve(
            AnnotationCaptionId.AREA,
            AnnotationCaptionId.DEPTH,
        )
        self.assertEqual(resolved.lines, ("144.00 sf",))
        self.assertEqual(resolved.measurement_types, 9)

    def test_unavailable_volume_avoids_quantity_work(self):
        self.condition.thickness = 0.0
        resolved = self._resolve(AnnotationCaptionId.VOLUME)
        self.assertEqual(resolved.lines, ())
        self.assertEqual(resolved.measurement_types, 4)
        self.assertEqual(self.uom_service.quantity_calls, [])

    def test_slope_uses_bluebeam_pitch_text_and_compact_precision(self):
        self.condition.rise = 3.125
        self.condition.run = 12.0
        resolved = self._resolve(AnnotationCaptionId.SLOPE)
        self.assertEqual(resolved.lines, ("Slope = 3.12/12 Pitch",))
        self.assertEqual(resolved.measurement_types, 2048)
        self.assertEqual(self.uom_service.quantity_calls, [])

    def test_linear_captions_use_height_thickness_and_unrounded_geometry(self):
        self.condition = Condition(
            "linear", condition_type=Condition.TYPE_LINEAR, height=24, thickness=6
        )
        self.takeoff = Takeoff(
            "line", condition_uid="linear", position=[0.0, 0.0, 120.0, 0.0]
        )
        before = deepcopy((self.condition, self.takeoff))
        resolved = self._resolve(*ANNOTATION_CAPTION_ORDER, label="Wall")
        self.assertEqual(
            resolved,
            ResolvedAnnotationCaptionDto(
                (
                    "Wall",
                    "L = 3,048.00 mm",
                    "A = 5.00 sf",
                    "V = 0.37 cu yd",
                    "D = 2' - 0\"",
                    "WA = 42 sf",
                    "W = 3,048.00 mm",
                    "H = 152.40 mm",
                ),
                "Wall",
                2303,
            ),
        )
        self.assertEqual(len(self.uom_service.quantity_calls), 2)
        self.assertEqual((self.condition, self.takeoff), before)

    def test_count_and_attachment_captions_use_condition_footprint_dimensions(self):
        for kind in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT):
            with self.subTest(kind=kind):
                self.uom_service.quantity_calls.clear()
                self.condition = Condition(
                    "count", condition_type=kind, width=24, depth=36, height=12
                )
                self.takeoff = Takeoff(
                    "point", condition_uid="count", position=[900.0, 500.0]
                )
                resolved = self._resolve(*ANNOTATION_CAPTION_ORDER, label="Column")
                self.assertEqual(
                    resolved,
                    ResolvedAnnotationCaptionDto(
                        (
                            "Column",
                            "A = 6.00 sf",
                            "V = 0.22 cu yd",
                            "D = 1' - 0\"",
                            "WA = 10 sf",
                            "W = 609.60 mm",
                            "H = 914.40 mm",
                        ),
                        "Column",
                        2303,
                    ),
                )
                self.assertEqual(len(self.uom_service.quantity_calls), 1)

    def test_a_linear_shows_every_caption_its_sizes_allow(self):
        across, down = [0.0, 0.0, 120.0, 0.0], [0.0, 0.0, 0.0, 120.0]
        for height, thickness, position, shown in (
            (0.5, 6.0, across, "L A V D WA W H"),
            (0.0, 6.0, across, "L A W H"),
            (24.0, 6.0, down, "L A V D WA H"),
            (24.0, 0.0, across, "L A V D WA W"),
            (24.0, 0.5, [0.0, 0.0, 0.5, 0.0], "L A V D WA W H"),
        ):
            with self.subTest(height=height, thickness=thickness, position=position):
                self.condition = Condition(
                    "linear",
                    condition_type=Condition.TYPE_LINEAR,
                    height=height,
                    thickness=thickness,
                )
                self.takeoff.position = position
                self.assertEqual(self._shown_captions(), shown.split())

    def test_an_area_smaller_than_an_inch_shows_every_caption(self):
        self.condition.thickness = 0.5
        self.takeoff.position = [0.0, 0.0, 0.5, 0.0, 0.5, 0.5, 0.0, 0.5]
        self.assertEqual(self._shown_captions(), ["L", "A", "V", "D", "WA", "W", "H"])

    def _shown_captions(self):
        resolved = self._resolve(*ANNOTATION_CAPTION_ORDER, label="")
        return [line.split(" = ")[0] for line in resolved.lines]

    def test_a_slope_with_a_rise_and_run_of_an_inch_or_less_is_shown(self):
        self.condition.rise = 0.5
        self.condition.run = 1.0
        resolved = self._resolve(AnnotationCaptionId.SLOPE)
        self.assertEqual(resolved.lines, ("Slope = 0.5/1 Pitch",))

    def test_every_selection_shows_exactly_its_captions_in_order(self):
        area, linear, count = (
            Condition.TYPE_AREA,
            Condition.TYPE_LINEAR,
            Condition.TYPE_COUNT,
        )
        footprint = {"width": 24.0, "depth": 36.0}
        slope = {"rise": 3.0, "run": 12.0}
        ids = [
            caption_id
            for caption_id in ANNOTATION_CAPTION_ORDER
            if caption_id != AnnotationCaptionId.LABEL
        ]
        names = dict(
            zip(ids, ["L", "A", "V", "D", "WA", "W", "H", "Slope"], strict=True)
        )
        for kind, sizes, position, shown in (
            (area, {"thickness": 0.5, **slope}, None, "L A V D WA W H Slope"),
            (area, slope, None, "L A W H Slope"),
            (
                linear,
                {"height": 24.0, "thickness": 6.0, **slope},
                [0.0, 0.0, 120.0, 0.0],
                "L A V D WA W H Slope",
            ),
            (linear, {"thickness": 6.0}, [0.0, 0.0, 120.0, 0.0], "L A W H"),
            (count, {"height": 12.0, **footprint, **slope}, [9.0, 5.0], "A V D WA W H"),
        ):
            self.condition = Condition("c1", condition_type=kind, **sizes)
            if position:
                self.takeoff.position = position
            for size in range(len(ids) + 1):
                for selected in combinations(ids, size):
                    expected = [
                        names[caption_id]
                        for caption_id in selected
                        if names[caption_id] in shown.split()
                    ]
                    with self.subTest(kind=kind, sizes=sizes, selected=selected):
                        lines = self._resolve(*selected).lines
                        self.assertEqual(
                            [
                                line.split(" = ")[0] if " = " in line else "A"
                                for line in lines
                            ],
                            expected,
                        )

    def test_an_area_has_a_prefix_only_next_to_another_measurement(self):
        length, area, depth = (
            AnnotationCaptionId.LENGTH,
            AnnotationCaptionId.AREA,
            AnnotationCaptionId.DEPTH,
        )
        for thickness, selected, line in (
            (0.0, (area,), "144.00 sf"),
            (0.0, (area, depth), "144.00 sf"),
            (12.0, (area, depth), "A = 144.00 sf"),
            (0.0, (length, area), "A = 144.00 sf"),
            (0.0, (length, area, depth), "A = 144.00 sf"),
        ):
            with self.subTest(thickness=thickness, selected=selected):
                self.condition.thickness = thickness
                self.assertIn(line, self._resolve(*selected).lines)

    def test_a_count_shows_only_the_selected_captions_its_sizes_allow(self):
        labels = {
            AnnotationCaptionId.AREA: "A",
            AnnotationCaptionId.VOLUME: "V",
            AnnotationCaptionId.DEPTH: "D",
            AnnotationCaptionId.WALL_AREA: "WA",
            AnnotationCaptionId.WIDTH: "W",
            AnnotationCaptionId.HEIGHT: "H",
        }
        self.takeoff = Takeoff("point", condition_uid="count", position=[9.0, 5.0])
        for sizes, shown in (
            ((24.0, 36.0, 12.0), "A V D WA W H"),
            ((0.5, 0.5, 0.5), "A V D WA W H"),
            ((24.0, 36.0, 0.0), "A W H"),
            ((24.0, 36.0, -0.5), "A W H"),
            ((0.0, 36.0, 12.0), "A V D WA H"),
            ((24.0, 0.0, 12.0), "A V D WA W"),
            ((0.0, 0.0, 12.0), "A V D"),
        ):
            width, depth, height = sizes
            self.condition = Condition(
                "count",
                condition_type=Condition.TYPE_COUNT,
                width=width,
                depth=depth,
                height=height,
            )
            for selected, label in labels.items():
                with self.subTest(sizes=sizes, selected=selected):
                    self.uom_service.quantity_calls.clear()
                    others = [caption for caption in labels if caption != selected]
                    self.assertEqual(
                        len(self._resolve(selected).lines), label in shown.split()
                    )
                    calculated = label in ("A", "V", "WA") and (
                        label == "A" or height > 0.0
                    )
                    self.assertEqual(len(self.uom_service.quantity_calls), calculated)
                    self.assertEqual(
                        [line.split(" = ")[0] for line in self._resolve(*others).lines],
                        [name for name in shown.split() if name != label],
                    )

    def test_quantities_use_every_geometry_setting_without_rounding(self):
        settings = {
            "rise": 3.0,
            "run": 12.0,
            "grid_size1": 24.0,
            "grid_size2": 48.0,
            "gap": 0.5,
        }
        self.condition = Condition(
            "c1",
            condition_type=Condition.TYPE_AREA,
            round_quantity=True,
            round_up=5.0,
            **settings,
        )
        self.takeoff.curve = 1
        self._resolve(AnnotationCaptionId.AREA)
        ((_request, call),) = self.uom_service.quantity_calls
        expected = {**settings, "curve": 1, "round_quantity": False, "round_up": 0.0}
        self.assertEqual({name: call[name] for name in expected}, expected)

    def test_a_negative_takeoff_signs_its_quantities_but_not_its_sizes(self):
        area_condition, area = _caption_support__area_fixture()
        linear = Condition(
            "linear", condition_type=Condition.TYPE_LINEAR, height=24, thickness=6
        )
        line = Takeoff("line", condition_uid="linear", position=[0.0, 0.0, 120.0, 0.0])
        count = Condition(
            "count", condition_type=Condition.TYPE_COUNT, width=24, depth=36, height=12
        )
        point = Takeoff("point", condition_uid="count", position=[900.0, 500.0])
        signed = ("L", "A", "V", "WA")
        for condition, takeoff in (
            (area_condition, area),
            (linear, line),
            (count, point),
        ):
            with self.subTest(condition=condition.uid):
                self.condition, self.takeoff = condition, takeoff
                positive = self._resolve(*ANNOTATION_CAPTION_ORDER)
                takeoff.is_negative = True
                negative = self._resolve(*ANNOTATION_CAPTION_ORDER)
                self.assertEqual(
                    negative.lines,
                    tuple(
                        line.replace(" = ", " = -")
                        if line.split(" = ")[0] in signed
                        else line
                        for line in positive.lines
                    ),
                )
                self.assertEqual(negative.label, positive.label)
                self.assertEqual(negative.measurement_types, positive.measurement_types)

    def test_a_negative_quantity_that_rounds_to_zero_has_no_sign(self):
        self.condition.thickness = 0.001
        self.takeoff.position = [0.0, 0.0, 0.00001, 0.0, 0.00001, 0.00001]
        self.takeoff.is_negative = True
        resolved = self._resolve(
            AnnotationCaptionId.LENGTH,
            AnnotationCaptionId.AREA,
            AnnotationCaptionId.VOLUME,
            AnnotationCaptionId.WALL_AREA,
        )
        self.assertEqual(
            resolved.lines, ("L = 0.00 mm", "A = 0.00 sf", "V = 0 cu yd", "WA = 0 sf")
        )

    def test_area_holes_change_net_quantity_without_mutating_geometry(self):
        holes = [[12.0, 12.0, 36.0, 12.0, 36.0, 36.0, 12.0, 36.0]]
        original = deepcopy((self.condition, self.takeoff, holes))
        resolved = self.resolver.resolve(
            self.condition,
            self.takeoff,
            holes,
            AnnotationCaptionSettingsDto(
                True, (AnnotationCaptionId.AREA, AnnotationCaptionId.VOLUME)
            ),
            "",
        )
        self.assertEqual(
            resolved,
            ResolvedAnnotationCaptionDto(("A = 140.00 sf", "V = 5.19 cu yd"), "", 5),
        )
        self.assertEqual((self.condition, self.takeoff, holes), original)
        self.assertEqual(len(self.uom_service.quantity_calls), 1)
        self.assertEqual(self.uom_service.quantity_calls[0][1]["hole_positions"], holes)

    def test_empty_and_label_only_selection_do_not_calculate_quantities(self):
        self.assertEqual(self._resolve(), ResolvedAnnotationCaptionDto())
        self.assertEqual(
            self._resolve(AnnotationCaptionId.LABEL),
            ResolvedAnnotationCaptionDto(("07 - Concrete",), "07 - Concrete", 128),
        )
        self.assertEqual(
            self._resolve(AnnotationCaptionId.LABEL, label=""),
            ResolvedAnnotationCaptionDto((), "", 128),
        )
        self.assertEqual(self.uom_service.quantity_calls, [])

    def test_duplicate_caption_selection_does_not_duplicate_text_or_work(self):
        self.assertEqual(
            self._resolve(
                AnnotationCaptionId.AREA,
                AnnotationCaptionId.LABEL,
                AnnotationCaptionId.AREA,
                AnnotationCaptionId.LABEL,
            ),
            ResolvedAnnotationCaptionDto(
                ("07 - Concrete", "144.00 sf"), "07 - Concrete", 129
            ),
        )
        self.assertEqual(len(self.uom_service.quantity_calls), 1)

    def test_depth_formats_quarter_inches_and_carries_into_feet(self):
        for inches, expected in (
            (0.25, 'D = 0 1/4"'),
            (6.5, 'D = 6 1/2"'),
            (6.75, 'D = 6 3/4"'),
            (11.99, "D = 1' - 0\""),
        ):
            with self.subTest(inches=inches):
                self.condition.thickness = inches
                self.assertEqual(
                    self._resolve(AnnotationCaptionId.DEPTH),
                    ResolvedAnnotationCaptionDto((expected,), "", 8),
                )
        self.assertEqual(self.uom_service.quantity_calls, [])

    def test_nonpositive_slope_and_dimensions_are_omitted_with_selected_mask(self):
        for rise, run in ((0, 12), (3, 0), (-1, 12), (3, -1)):
            with self.subTest(rise=rise, run=run):
                self.condition.rise, self.condition.run = rise, run
                self.assertEqual(
                    self._resolve(AnnotationCaptionId.SLOPE),
                    ResolvedAnnotationCaptionDto((), "", 2048),
                )
        self.condition.thickness = -1
        self.takeoff.position = [0, 0]
        self.assertEqual(
            self._resolve(
                AnnotationCaptionId.DEPTH,
                AnnotationCaptionId.WIDTH,
                AnnotationCaptionId.HEIGHT,
            ),
            ResolvedAnnotationCaptionDto((), "", 104),
        )
        self.assertEqual(self.uom_service.quantity_calls, [])
