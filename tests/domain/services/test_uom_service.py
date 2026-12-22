import math
import unittest
from typing import ClassVar

from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.services import uom_service as uom
from ost_visualizer.domain.services.uom_service import (
    CALC_LINEAR_LENGTH,
    UOM_INCHES,
    UOM_SQUARE_FEET,
    ConditionQuantityRequest,
    calculate_condition_quantities,
)
from ost_visualizer.shared.texts import (
    UOM_SERVICE_LABEL_AREA_COUNTS,
    UOM_SERVICE_LABEL_AREA_IGNORE_BACKOUT_AREAS,
    UOM_SERVICE_LABEL_AREA_MINUS_ATTACHMENTS,
    UOM_SERVICE_LABEL_GRID_LENGTH_VISIBLE,
    UOM_SERVICE_LABEL_PERIMETER_PLUS_ATTACHMENTS_PERIMETER,
    UOM_SERVICE_LABEL_PERIMETER_WITHOUT_BACKOUT_PERIMETERS,
    UOM_SERVICE_LABEL_SEGMENT_COUNT,
    UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDE_DUCT,
    UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES,
    UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES_TOP_AND_BOTTOM,
    UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_ENDS,
    UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_SIDES,
    UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_WIDTH_SIDES,
    UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_END,
    UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_SIDE,
    UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_WIDTH_SIDE,
    UOM_SERVICE_LABEL_SURFACE_AREA_TOP_AND_BOTTOM,
    UOM_SERVICE_LABEL_SURFACE_AREA_TOP_OR_BOTTOM,
    UOM_SERVICE_LABEL_TILE_COUNT_AVERAGE,
    UOM_SERVICE_LABEL_TILE_COUNT_VISIBLE,
    UOM_SERVICE_LABEL_TOTAL_HEIGHT,
    UOM_SERVICE_LABEL_VOLUME_IGNORE_BACKOUT_VOLUME,
    UOM_SERVICE_LABEL_VOLUME_MINUS_ATTACHMENTS,
)


def _raw_area(calc_type, *measures, **named_measures):
    return uom._calc_raw_for_area(
        calc_type, uom._AreaMeasures(*measures, **named_measures)
    )


class UomServiceTests(unittest.TestCase):
    def test_axis_aligned_circular_curve_uses_its_arc_length(self):
        quantity, _quantity2, _quantity3 = calculate_condition_quantities(
            ConditionQuantityRequest(
                condition_type=Condition.TYPE_LINEAR,
                calc_type1=CALC_LINEAR_LENGTH,
                calc_type2=0,
                calc_type3=0,
                uom1=UOM_INCHES,
                uom2=UOM_INCHES,
                uom3=UOM_INCHES,
                width=0.0,
                height=0.0,
                depth=0.0,
                thickness=0.0,
                position=[1.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                curve=0,
            )
        )
        self.assertAlmostEqual(quantity, math.pi / math.sqrt(2.0), delta=0.03)


class AreaSlopeBehaviorTests(unittest.TestCase):
    def test_area_quantity_retains_fractional_origin_precision(self):
        q1, _q2, _q3 = calculate_condition_quantities(
            ConditionQuantityRequest(
                Condition.TYPE_AREA,
                11,
                0,
                0,
                UOM_SQUARE_FEET,
                0,
                0,
                width=0,
                height=0,
                depth=0,
                thickness=0,
                position=[
                    891.672,
                    507.397,
                    435.672,
                    507.397,
                    435.672,
                    860.397,
                    593.672,
                    860.397,
                    593.672,
                    702.397,
                    893.672,
                    702.397,
                ],
            )
        )
        # Independent decomposition after subtracting the fractional origin:
        # 458 x 195 rectangle, minus the 2 x 195 / 2 right-edge triangle,
        # plus the 158 x 158 lower-left rectangle. Convert square inches to feet.
        expected_square_feet = (458 * 195 - 2 * 195 / 2 + 158 * 158) / 144
        self.assertAlmostEqual(q1, expected_square_feet, places=10)

    def test_area_quantity_uses_absolute_slope_magnitude(self):
        q1, _q2, _q3 = calculate_condition_quantities(
            ConditionQuantityRequest(
                Condition.TYPE_AREA,
                11,
                0,
                0,
                UOM_SQUARE_FEET,
                0,
                0,
                width=0,
                height=0,
                depth=0,
                thickness=0,
                position=[0, 0, 120, 0, 120, 120, 0, 120],
                rise=-3,
                run=4,
            )
        )
        self.assertAlmostEqual(q1, 125.0)


def _quantities(condition_type, calc_type, uom_code=0, **kwargs):
    values = {
        "condition_type": condition_type,
        "calc_type1": calc_type,
        "calc_type2": 0,
        "calc_type3": 0,
        "uom1": uom_code,
        "uom2": 0,
        "uom3": 0,
        "width": 0.0,
        "height": 0.0,
        "depth": 0.0,
        "thickness": 0.0,
    }
    values.update(kwargs)
    return uom.calculate_condition_quantities(ConditionQuantityRequest(**values))


SQUARE_12 = [0, 0, 12, 0, 12, 12, 0, 12]
HOLE_6 = [0, 0, 6, 0, 6, 6, 0, 6]


class UomCodeTableTests(unittest.TestCase):
    def test_uom_and_calculation_codes_are_the_stored_database_values(self):
        self.assertEqual(
            [
                uom.UOM_EACH,
                uom.UOM_INCHES,
                uom.UOM_LINEAR_FEET,
                uom.UOM_LINEAR_YARDS,
                uom.UOM_SQUARE_INCHES,
                uom.UOM_SQUARE_FEET,
                uom.UOM_SQUARE_YARDS,
                uom.UOM_SQUARE_ROOFING,
                uom.UOM_CUBIC_FEET,
                uom.UOM_CUBIC_YARDS,
                uom.UOM_MM,
                uom.UOM_MM2,
                uom.UOM_M,
                uom.UOM_M2,
                uom.UOM_MM3,
                uom.UOM_M3,
            ],
            [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16],
        )
        self.assertEqual(
            [
                uom.CALC_TOP_BOTTOM,
                uom.CALC_TOP_AND_BOTTOM,
                uom.CALC_LINEAR_LENGTH,
                uom.CALC_LINEAR_BOTH_SIDES,
                uom.CALC_LINEAR_BOTH_ENDS,
                uom.CALC_AREA,
                uom.CALC_AREA_PERIMETER,
                uom.CALC_VOLUME,
                uom.CALC_AREA_VOLUME,
                uom.CALC_COUNT,
                uom.CALC_HEIGHT_OR_LENGTH,
                uom.CALC_WIDTH_SIDE,
                uom.CALC_BOTH_WIDTH_SIDES,
                uom.CALC_DEPTH_SIDE,
                uom.CALC_BOTH_DEPTH_SIDES,
                uom.CALC_ALL_SIDES,
                uom.CALC_ALL_SIDES_PLUS_TB,
            ],
            [5, 6, 1, 4, 8, 11, 15, 20, 21, 23, 24, 25, 26, 27, 28, 29, 30],
        )

    def test_labels_cover_every_uom_and_unknown_codes_have_no_label(self):
        expected = {
            0: "EA",
            1: "IN",
            2: "LF",
            3: "LY",
            4: "IN²",
            5: "SF",
            6: "SY",
            7: "SQ",
            8: "CF",
            9: "CY",
            11: "mm",
            12: "mm²",
            13: "m",
            14: "m²",
            15: "mm³",
            16: "m³",
        }
        self.assertEqual(uom.UOM_LABELS, expected)
        for code, label in expected.items():
            self.assertEqual(uom.get_uom_label(code), label)
        for code in (10, 17, -1, 99):
            self.assertEqual(uom.get_uom_label(code), "")

    def test_only_the_millimetre_and_metre_families_are_metric(self):
        for code in range(20):
            self.assertIs(uom.is_metric_uom(code), code in (11, 12, 13, 14, 15, 16))

    def test_quantity_option_lists_are_the_dialog_contract(self):
        self.assertEqual(
            uom.COUNT_QUANTITY_OPTIONS,
            [
                (23, "Count"),
                (24, UOM_SERVICE_LABEL_TOTAL_HEIGHT),
                (13, "Perimeter"),
                (5, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_OR_BOTTOM),
                (6, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_AND_BOTTOM),
                (25, UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_WIDTH_SIDE),
                (26, UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_WIDTH_SIDES),
                (29, UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES),
                (30, UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES_TOP_AND_BOTTOM),
                (20, "Volume"),
            ],
        )
        self.assertEqual(
            uom.LINEAR_QUANTITY_OPTIONS,
            [
                (1, "Length"),
                (2, UOM_SERVICE_LABEL_SEGMENT_COUNT),
                (3, UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_SIDE),
                (4, UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_SIDES),
                (5, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_OR_BOTTOM),
                (6, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_AND_BOTTOM),
                (7, UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_END),
                (8, UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_ENDS),
                (9, UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDE_DUCT),
                (20, "Volume"),
            ],
        )
        self.assertEqual(
            uom.AREA_QUANTITY_OPTIONS,
            [
                (11, "Area"),
                (34, UOM_SERVICE_LABEL_AREA_IGNORE_BACKOUT_AREAS),
                (12, UOM_SERVICE_LABEL_AREA_MINUS_ATTACHMENTS),
                (15, "Perimeter"),
                (14, UOM_SERVICE_LABEL_PERIMETER_WITHOUT_BACKOUT_PERIMETERS),
                (33, UOM_SERVICE_LABEL_PERIMETER_PLUS_ATTACHMENTS_PERIMETER),
                (16, UOM_SERVICE_LABEL_GRID_LENGTH_VISIBLE),
                (17, UOM_SERVICE_LABEL_TILE_COUNT_AVERAGE),
                (18, UOM_SERVICE_LABEL_TILE_COUNT_VISIBLE),
                (19, UOM_SERVICE_LABEL_AREA_COUNTS),
                (21, "Volume"),
                (35, UOM_SERVICE_LABEL_VOLUME_IGNORE_BACKOUT_VOLUME),
                (22, UOM_SERVICE_LABEL_VOLUME_MINUS_ATTACHMENTS),
            ],
        )

    def test_options_depend_on_condition_type_and_unknown_types_get_count_options(self):
        self.assertIs(
            uom.get_quantity_options_for_type(Condition.TYPE_COUNT),
            uom.COUNT_QUANTITY_OPTIONS,
        )
        self.assertIs(
            uom.get_quantity_options_for_type(Condition.TYPE_LINEAR),
            uom.LINEAR_QUANTITY_OPTIONS,
        )
        self.assertIs(
            uom.get_quantity_options_for_type(Condition.TYPE_AREA),
            uom.AREA_QUANTITY_OPTIONS,
        )
        for other in (Condition.TYPE_ATTACHMENT, 9, -1):
            self.assertIs(
                uom.get_quantity_options_for_type(other), uom.COUNT_QUANTITY_OPTIONS
            )

    def test_every_offered_calculation_maps_to_the_unit_family_its_label_measures(self):
        count = [(0, "EA")]
        length = [(2, "LF"), (3, "LY"), (1, "IN")]
        area = [(5, "SF"), (6, "SY"), (7, "SQ"), (4, "IN\u00b2")]
        volume = [(8, "CF"), (9, "CY")]
        length_m = [(13, "m"), (11, "mm")]
        area_m = [(14, "m\u00b2"), (12, "mm\u00b2")]
        volume_m = [(16, "m\u00b3"), (15, "mm\u00b3")]

        def expected(label):
            # Independent of the production tables: what does the label measure?
            low = label.lower()
            if low in ("count", "segment count", "area counts") or low.startswith(
                "tile count"
            ):
                return count, count
            if "volume" in low:
                return volume, volume_m
            if "surface area" in low or low.startswith("area"):
                return area, area_m
            return length, length_m  # length, perimeter, total height, grid length

        seen = 0
        for options in (
            uom.COUNT_QUANTITY_OPTIONS,
            uom.LINEAR_QUANTITY_OPTIONS,
            uom.AREA_QUANTITY_OPTIONS,
        ):
            self.assertEqual(len({calc for calc, _label in options}), len(options))
            for calc_type, label in options:
                seen += 1
                imperial, metric = expected(label)
                with self.subTest(calc_type=calc_type, label=label):
                    self.assertEqual(
                        uom.get_valid_uoms_for_calc_type(calc_type), imperial
                    )
                    self.assertEqual(
                        uom.get_valid_uoms_for_calc_type(calc_type, metric=True), metric
                    )
        self.assertEqual(seen, 33)
        self.assertEqual(uom.get_valid_uoms_for_calc_type(0), [(0, "EA")])
        self.assertEqual(uom.get_valid_uoms_for_calc_type(0, metric=True), [(0, "EA")])


class UomValidUnitTests(unittest.TestCase):
    COUNT: ClassVar[list] = [(0, "EA")]
    LENGTH: ClassVar[list] = [(2, "LF"), (3, "LY"), (1, "IN")]
    AREA: ClassVar[list] = [(5, "SF"), (6, "SY"), (7, "SQ"), (4, "IN²")]
    VOLUME: ClassVar[list] = [(8, "CF"), (9, "CY")]
    LENGTH_M: ClassVar[list] = [(13, "m"), (11, "mm")]
    AREA_M: ClassVar[list] = [(14, "m²"), (12, "mm²")]
    VOLUME_M: ClassVar[list] = [(16, "m³"), (15, "mm³")]

    def test_every_calculation_code_selects_its_unit_family_in_both_systems(self):
        families = {}
        for code in (0, 23, 2, 17, 18, 19):
            families[code] = (self.COUNT, self.COUNT)
        for code in (1, 24, 13, 14, 15, 16, 33):
            families[code] = (self.LENGTH, self.LENGTH_M)
        for code in (20, 21, 22, 35):
            families[code] = (self.VOLUME, self.VOLUME_M)
        for code in (5, 6, 25, 26, 27, 28, 29, 30, 3, 4, 7, 8, 9, 11, 12, 34):
            families[code] = (self.AREA, self.AREA_M)
        for code in (10, 31, 32, 36, 99, -1):
            families[code] = (self.LENGTH, self.LENGTH_M)
        for code, (imperial, metric) in families.items():
            with self.subTest(calc_type=code):
                self.assertEqual(uom.get_valid_uoms_for_calc_type(code), imperial)
                self.assertEqual(uom.get_valid_uoms_for_calc_type(code, True), metric)
                self.assertEqual(
                    uom.get_valid_uoms_for_calc_type(code, metric=False), imperial
                )

    def test_system_normalization_maps_each_unit_to_its_counterpart(self):
        imperial_to_metric = {
            1: 13,
            2: 13,
            3: 13,
            4: 14,
            5: 14,
            6: 14,
            7: 14,
            8: 16,
            9: 16,
        }
        for code, expected in imperial_to_metric.items():
            with self.subTest(code=code):
                self.assertEqual(uom.normalize_uom_for_system(code, True), expected)
                self.assertEqual(uom.normalize_uom_for_system(code, False), code)
        metric_to_imperial = {11: 2, 13: 2, 12: 5, 14: 5, 15: 8, 16: 8}
        for code, expected in metric_to_imperial.items():
            with self.subTest(code=code):
                self.assertEqual(uom.normalize_uom_for_system(code, False), expected)
                self.assertEqual(uom.normalize_uom_for_system(code, True), code)
        for code in (0, 10, 99):
            self.assertEqual(uom.normalize_uom_for_system(code, True), code)
            self.assertEqual(uom.normalize_uom_for_system(code, False), code)

    def test_tuple_normalization_applies_per_element(self):
        self.assertEqual(uom.normalize_uoms_for_system((2, 5, 0), True), (13, 14, 0))
        self.assertEqual(uom.normalize_uoms_for_system((13, 14, 0), False), (2, 5, 0))
        self.assertEqual(uom.normalize_uoms_for_system((), True), ())

    def test_calculation_normalization_keeps_valid_units_and_falls_back_to_the_first_valid(
        self,
    ):
        norm = uom.normalize_uom_for_calculation
        # calc type 0 only converts between systems.
        self.assertEqual(norm(0, 2, True), 13)
        self.assertEqual(norm(0, 13, False), 2)
        # An area calculation keeps a valid area unit, converts a metric one and
        # replaces a length unit with the first area unit.
        self.assertEqual(norm(uom.CALC_AREA, uom.UOM_SQUARE_YARDS, False), 6)
        self.assertEqual(norm(uom.CALC_AREA, uom.UOM_SQUARE_YARDS, True), 14)
        self.assertEqual(norm(uom.CALC_AREA, uom.UOM_LINEAR_FEET, False), 5)
        self.assertEqual(norm(uom.CALC_AREA, uom.UOM_M, True), 14)
        self.assertEqual(norm(uom.CALC_AREA, uom.UOM_MM2, True), 12)
        # Length and volume families.
        self.assertEqual(norm(uom.CALC_LINEAR_LENGTH, uom.UOM_INCHES, False), 1)
        self.assertEqual(norm(uom.CALC_LINEAR_LENGTH, uom.UOM_SQUARE_FEET, False), 2)
        self.assertEqual(norm(uom.CALC_LINEAR_LENGTH, uom.UOM_INCHES, True), 13)
        self.assertEqual(norm(uom.CALC_VOLUME, uom.UOM_CUBIC_YARDS, False), 9)
        self.assertEqual(norm(uom.CALC_VOLUME, uom.UOM_EACH, False), 8)
        self.assertEqual(norm(uom.CALC_VOLUME, uom.UOM_EACH, True), 16)
        # Counts always use EACH.
        self.assertEqual(norm(uom.CALC_COUNT, uom.UOM_LINEAR_FEET, False), 0)
        self.assertEqual(norm(uom.CALC_COUNT, uom.UOM_M, True), 0)

    def test_calculation_normalization_over_tuples_and_conditions(self):
        self.assertEqual(
            uom.normalize_uoms_for_calculations((11, 1, 23), (2, 5, 2), False),
            (5, 2, 0),
        )
        self.assertEqual(uom.normalize_uoms_for_calculations((), (), True), ())
        condition = Condition(
            uid="c",
            calc_type1=uom.CALC_AREA,
            calc_type2=uom.CALC_LINEAR_LENGTH,
            calc_type3=0,
            uom1=uom.UOM_LINEAR_FEET,
            uom2=uom.UOM_SQUARE_FEET,
            uom3=uom.UOM_LINEAR_FEET,
        )
        returned = uom.normalize_condition_uoms_for_system(condition, True)
        self.assertIs(returned, condition)
        self.assertEqual((condition.uom1, condition.uom2, condition.uom3), (14, 13, 13))
        uom.normalize_condition_uoms_for_system(condition, False)
        self.assertEqual((condition.uom1, condition.uom2, condition.uom3), (5, 2, 2))


class UomConversionTests(unittest.TestCase):
    def test_every_unit_divides_inches_by_its_size_in_inches(self):
        expectations = {
            uom.UOM_EACH: 1.0,
            uom.UOM_INCHES: 1.0,
            uom.UOM_LINEAR_FEET: 1 / 12,
            uom.UOM_LINEAR_YARDS: 1 / 36,
            uom.UOM_SQUARE_INCHES: 1.0,
            uom.UOM_SQUARE_FEET: 1 / 144,
            uom.UOM_SQUARE_YARDS: 1 / 1296,
            uom.UOM_SQUARE_ROOFING: 1 / 14400,
            uom.UOM_CUBIC_FEET: 1 / 1728,
            uom.UOM_CUBIC_YARDS: 1 / 46656,
            uom.UOM_MM: 25.4,
            uom.UOM_M: 0.0254,
            uom.UOM_MM2: 25.4**2,
            uom.UOM_M2: 25.4**2 / 1_000_000,
            uom.UOM_MM3: 25.4**3,
            uom.UOM_M3: 25.4**3 / 1_000_000_000,
        }
        for code, per_unit in expectations.items():
            with self.subTest(code=code):
                self.assertAlmostEqual(
                    uom.convert_to_uom(1.0, code) / per_unit, 1.0, places=12
                )
                self.assertAlmostEqual(
                    uom.convert_to_uom(3456.0, code) / (3456.0 * per_unit),
                    1.0,
                    places=12,
                )
        self.assertEqual(uom.convert_to_uom(5.0, 99), 5.0)
        self.assertEqual(uom.convert_to_uom(0.0, uom.UOM_SQUARE_FEET), 0.0)
        self.assertEqual(uom.convert_to_uom(-144.0, uom.UOM_SQUARE_FEET), -1.0)

    def test_rounding_goes_up_to_the_next_increment_expressed_in_the_same_unit(self):
        convert = uom.convert_and_round_quantity
        # 30 in = 2.5 LF; a 12 in increment is 1 LF.
        self.assertAlmostEqual(convert(30.0, uom.UOM_LINEAR_FEET), 2.5)
        self.assertAlmostEqual(convert(30.0, uom.UOM_LINEAR_FEET, True, 12.0), 3.0)
        self.assertAlmostEqual(convert(24.0, uom.UOM_LINEAR_FEET, True, 12.0), 2.0)
        self.assertAlmostEqual(convert(13.0, uom.UOM_INCHES, True, 12.0), 24.0)
        self.assertAlmostEqual(convert(13.0, uom.UOM_INCHES, True, 0.5), 13.0)
        self.assertAlmostEqual(convert(13.2, uom.UOM_INCHES, True, 0.5), 13.5)

    def test_rounding_is_skipped_without_the_flag_or_with_a_non_positive_increment(
        self,
    ):
        convert = uom.convert_and_round_quantity
        for flag, increment in (
            (False, 12.0),
            (True, 0.0),
            (True, -12.0),
            (False, 0.0),
        ):
            with self.subTest(flag=flag, increment=increment):
                self.assertAlmostEqual(
                    convert(13.0, uom.UOM_INCHES, flag, increment), 13.0
                )
        self.assertAlmostEqual(convert(13.0, uom.UOM_INCHES, round_up=12.0), 13.0)
        self.assertAlmostEqual(convert(13.5, uom.UOM_INCHES, round_quantity=True), 13.5)


class UomGeometryHelperTests(unittest.TestCase):
    def test_vertices_pair_up_coordinates_and_ignore_a_dangling_value(self):
        self.assertEqual(uom.vertices_from_position([1, 2, 3, 4]), [(1, 2), (3, 4)])
        self.assertEqual(uom.vertices_from_position([1, 2, 3]), [(1, 2)])
        self.assertEqual(uom.vertices_from_position([1]), [])
        self.assertEqual(uom.vertices_from_position([]), [])

    def test_polygon_area_is_absolute_orientation_free_and_needs_three_vertices(self):
        self.assertEqual(uom.calculate_polygon_area([(0, 0), (4, 0), (0, 3)]), 6.0)
        self.assertEqual(uom.calculate_polygon_area([(0, 0), (0, 3), (4, 0)]), 6.0)
        self.assertEqual(uom.calculate_polygon_area([(0, 0), (4, 0)]), 0.0)
        self.assertEqual(uom.calculate_polygon_area([]), 0.0)
        self.assertEqual(
            uom.calculate_polygon_area([(0, 0), (12, 0), (12, 12), (0, 12)]), 144.0
        )
        # A far-away origin must not cost precision: 3 x 4 rectangle at 1e7.
        far = [(1e7, 1e7), (1e7 + 3, 1e7), (1e7 + 3, 1e7 + 4), (1e7, 1e7 + 4)]
        self.assertAlmostEqual(uom.calculate_polygon_area(far), 12.0, places=6)
        self.assertEqual(
            uom.calculate_polygon_area([(0, 0), (4, 0), (4, 0), (0, 3)]), 6.0
        )

    def test_net_area_subtracts_holes_clamps_at_zero_and_reports_square_feet(self):
        self.assertAlmostEqual(uom.calculate_net_area_sf(SQUARE_12), 1.0)
        self.assertAlmostEqual(
            uom.calculate_net_area_sf(SQUARE_12, [HOLE_6]), 108 / 144
        )
        self.assertAlmostEqual(
            uom.calculate_net_area_sf(SQUARE_12, [HOLE_6, HOLE_6]), 72 / 144
        )
        self.assertEqual(uom.calculate_net_area_sf(HOLE_6, [SQUARE_12]), 0.0)
        self.assertEqual(uom.calculate_net_area_sf(SQUARE_12, []), 1.0)
        self.assertEqual(uom.calculate_net_area_sf([], None), 0.0)
        self.assertEqual(uom.calculate_net_area_sf([0, 0, 1, 1], None), 0.0)

    def test_bounding_box_is_the_vertex_extent(self):
        self.assertEqual(uom.calculate_bounding_box_inches([]), (0.0, 0.0))
        self.assertEqual(uom.calculate_bounding_box_inches([3, 4]), (0, 0))
        self.assertEqual(uom.calculate_bounding_box_inches([1, 2, 5, 9, -1, 4]), (6, 7))

    def test_perimeter_closes_the_polygon_and_needs_two_vertices(self):
        self.assertEqual(uom._calc_polygon_perimeter(SQUARE_12), 48.0)
        self.assertEqual(uom._calc_polygon_perimeter([0, 0, 3, 4]), 10.0)
        self.assertEqual(uom._calc_polygon_perimeter([0, 0]), 0.0)
        self.assertEqual(uom._calc_polygon_perimeter([]), 0.0)
        self.assertEqual(uom._calc_polygon_area_sq_inches([0, 0, 4, 0]), 0.0)

    def test_slope_factor_is_the_hypotenuse_over_run_and_ignores_flat_or_unset_slopes(
        self,
    ):
        self.assertEqual(uom._calc_slope_factor(3, 4), 1.25)
        self.assertEqual(uom._calc_slope_factor(0, 4), 1.0)
        self.assertEqual(uom._calc_slope_factor(3, 0), 1.0)
        self.assertEqual(uom._calc_slope_factor(-3, 4), 1.0)
        self.assertEqual(uom._calc_slope_factor(3, -4), 1.0)
        self.assertEqual(uom._calc_slope_factor(-3, -4), 1.0)
        self.assertEqual(uom._calc_slope_factor(-3, 4, use_absolute=True), 1.25)
        self.assertEqual(uom._calc_slope_factor(3, -4, use_absolute=True), 1.25)
        self.assertEqual(uom._calc_slope_factor(-3, -4, use_absolute=True), 1.25)
        self.assertEqual(uom._calc_slope_factor(0, 0, use_absolute=True), 1.0)


class UomCountQuantityTests(unittest.TestCase):
    def test_every_count_calculation_uses_the_condition_dimensions(self):
        dims = {"width": 3.0, "height": 7.0, "depth": 5.0}
        table = {
            0: 0.0,
            uom.CALC_COUNT: 1.0,
            uom.CALC_HEIGHT_OR_LENGTH: 7.0,
            13: 16.0,
            uom.CALC_TOP_BOTTOM: 15.0,
            uom.CALC_TOP_AND_BOTTOM: 30.0,
            uom.CALC_VOLUME: 105.0,
            uom.CALC_WIDTH_SIDE: 21.0,
            uom.CALC_BOTH_WIDTH_SIDES: 42.0,
            uom.CALC_DEPTH_SIDE: 35.0,
            uom.CALC_BOTH_DEPTH_SIDES: 70.0,
            uom.CALC_ALL_SIDES: 112.0,
            uom.CALC_ALL_SIDES_PLUS_TB: 142.0,
            99: 0.0,
        }
        for calc_type, expected in table.items():
            for condition_type in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT):
                with self.subTest(calc_type=calc_type, condition_type=condition_type):
                    self.assertEqual(
                        _quantities(condition_type, calc_type, **dims)[0], expected
                    )

    def test_all_three_quantity_slots_are_computed_independently_with_their_own_units(
        self,
    ):
        result = uom.calculate_condition_quantities(
            ConditionQuantityRequest(
                Condition.TYPE_COUNT,
                uom.CALC_WIDTH_SIDE,
                uom.CALC_VOLUME,
                uom.CALC_COUNT,
                uom.UOM_SQUARE_FEET,
                uom.UOM_CUBIC_FEET,
                uom.UOM_EACH,
                width=30.0,
                height=12.0,
                depth=6.0,
                thickness=0.0,
            )
        )
        self.assertAlmostEqual(result[0], 30 * 12 / 144)
        self.assertAlmostEqual(result[1], 30 * 6 * 12 / 1728)
        self.assertEqual(result[2], 1.0)
        self.assertNotEqual(result[0], result[1])
        self.assertIsInstance(result, tuple)


class UomLinearQuantityTests(unittest.TestCase):
    def test_every_linear_calculation_uses_length_height_and_thickness(self):
        # length 5 (3-4-5), height 7, thickness 3. Thickness 3 on purpose: with 2,
        # `2 * thickness` and `2 + thickness` coincide and hid a mutant.
        table = {
            0: 0.0,
            uom.CALC_LINEAR_LENGTH: 5.0,
            2: 1.0,
            3: 35.0,
            uom.CALC_LINEAR_BOTH_SIDES: 70.0,
            5: 15.0,
            6: 30.0,
            7: 21.0,
            uom.CALC_LINEAR_BOTH_ENDS: 42.0,
            9: 100.0,
            20: 105.0,
            99: 0.0,
        }
        for calc_type, expected in table.items():
            with self.subTest(calc_type=calc_type):
                result = _quantities(
                    Condition.TYPE_LINEAR,
                    calc_type,
                    position=[0, 0, 3, 4],
                    height=7.0,
                    thickness=3.0,
                )
                self.assertEqual(result[0], expected)

    def test_a_linear_condition_ignores_calculation_codes_of_other_condition_types(
        self,
    ):
        # Codes 10-19, 21 and 23-30 belong to count/area conditions; for a linear
        # condition every one of them is "not a linear calculation" and yields 0.
        for calc_type in (10, 11, 12, 13, 15, 17, 19, 21, 23, 24, 29, 30):
            with self.subTest(calc_type=calc_type):
                result = _quantities(
                    Condition.TYPE_LINEAR,
                    calc_type,
                    position=[0, 0, 3, 4],
                    height=7.0,
                    thickness=3.0,
                )
                self.assertEqual(result, (0.0, 0.0, 0.0))

    def test_segment_lengths_are_summed_every_seven_coordinates(self):
        self.assertEqual(uom._calc_linear_length([0, 0, 3, 4]), 5.0)
        self.assertEqual(
            uom._calc_linear_length([0, 0, 3, 4, 9, 9, 9, 10, 10, 13, 14]), 10.0
        )
        self.assertEqual(
            uom._calc_linear_length([0, 0, 3, 4, 9, 9, 9, 10, 10, 13]), 5.0
        )
        self.assertEqual(uom._calc_linear_length([0, 0, 3]), 0.0)
        self.assertEqual(uom._calc_linear_length([]), 0.0)
        self.assertEqual(uom._calc_linear_length([0, 0, 3, 4, 1, 2], curve=-1), 5.0)

    def test_slope_scales_linear_length_but_negative_rise_is_not_a_slope(self):
        base = {"position": [0, 0, 12, 0], "rise": 3, "run": 4}
        self.assertEqual(_quantities(Condition.TYPE_LINEAR, 1, **base)[0], 15.0)
        flat = {"position": [0, 0, 12, 0], "rise": -3, "run": 4}
        self.assertEqual(_quantities(Condition.TYPE_LINEAR, 1, **flat)[0], 12.0)

    def test_linear_quantity_converts_to_the_requested_unit(self):
        feet = _quantities(
            Condition.TYPE_LINEAR, 1, uom.UOM_LINEAR_FEET, position=[0, 0, 24, 0]
        )
        self.assertAlmostEqual(feet[0], 2.0)
        metres = _quantities(
            Condition.TYPE_LINEAR, 1, uom.UOM_M, position=[0, 0, 100, 0]
        )
        self.assertAlmostEqual(metres[0], 2.54)

    def test_a_missing_position_yields_zero(self):
        for position in (None, [], [1.0]):
            self.assertEqual(
                _quantities(Condition.TYPE_LINEAR, 1, position=position)[0], 0.0
            )

    def test_a_curve_through_three_collinear_points_measures_the_straight_distance(
        self,
    ):
        length = uom._calc_linear_length([0, 0, 100, 0, 50, 0], curve=0)
        self.assertAlmostEqual(length, 100.0, places=6)
        vertical = uom._calc_linear_length([0, 0, 0, 100, 0, 50], curve=0)
        self.assertAlmostEqual(vertical, 100.0, places=6)

    def test_a_curve_through_three_points_of_a_circle_measures_the_arc(self):
        radius = 100.0
        quarter = [
            radius,
            0.0,
            0.0,
            radius,
            radius * math.cos(math.pi / 4),
            radius * math.sin(math.pi / 4),
        ]
        self.assertAlmostEqual(
            uom._calc_linear_length(quarter, curve=0), radius * math.pi / 2, delta=0.05
        )
        # Reversed travel direction measures the same arc.
        reversed_quarter = [0.0, radius, radius, 0.0, *quarter[4:]]
        self.assertAlmostEqual(
            uom._calc_linear_length(reversed_quarter, curve=0),
            radius * math.pi / 2,
            delta=0.05,
        )
        # Half circle through the top point.
        half = [radius, 0.0, -radius, 0.0, 0.0, radius]
        self.assertAlmostEqual(
            uom._calc_linear_length(half, curve=0), radius * math.pi, delta=0.1
        )
        lower_half = [radius, 0.0, -radius, 0.0, 0.0, -radius]
        self.assertAlmostEqual(
            uom._calc_linear_length(lower_half, curve=0), radius * math.pi, delta=0.1
        )

    def test_a_seventh_value_places_the_arc_by_signed_offset_from_the_chord(self):
        semicircle = uom._calc_linear_length([0, 0, 100, 0, 0, 0, -50], curve=0)
        self.assertAlmostEqual(semicircle, 50 * math.pi, delta=0.1)
        mirrored = uom._calc_linear_length([0, 0, 100, 0, 0, 0, 50], curve=0)
        self.assertAlmostEqual(mirrored, 50 * math.pi, delta=0.1)
        zero_offset = uom._calc_linear_length([0, 0, 100, 0, 0, 0, 0], curve=0)
        self.assertAlmostEqual(zero_offset, 100.0, places=6)
        degenerate = uom._calc_linear_length([5, 5, 5, 5, 5, 5, 20], curve=0)
        self.assertAlmostEqual(degenerate, 0.0, places=9)

    def test_curve_needs_a_control_point_and_a_non_negative_curve_flag(self):
        straight = uom._calc_linear_length([0, 0, 100, 0, 50, 40], curve=-1)
        self.assertEqual(straight, 100.0)
        too_short = uom._calc_linear_length([0, 0, 100, 0, 50], curve=0)
        self.assertEqual(too_short, 100.0)
        bent = uom._calc_linear_length([0, 0, 100, 0, 50, 40], curve=0)
        self.assertGreater(bent, 100.0)
        enabled = uom._calc_linear_length([0, 0, 100, 0, 50, 40], curve=3)
        self.assertEqual(enabled, bent)

    def test_curve_helpers_agree_with_closed_forms(self):
        self.assertEqual(uom._perp_slope(1.0, 0.0), math.inf)
        self.assertEqual(uom._perp_slope(0.0, 1.0), 0.0)
        self.assertEqual(uom._perp_slope(0.0, 0.0), math.inf)
        self.assertEqual(uom._perp_slope(2.0, 4.0), -0.5)
        self.assertEqual(uom._perp_slope(1.0, 2.0), -0.5)
        self.assertEqual(uom._perp_slope(-2.0, 4.0), 0.5)
        points = uom._quadratic_curve_points(0, 0, 10, 0, 5, 10, 2)
        self.assertEqual(points, [(0.0, 0.0), (5.0, 5.0), (10.0, 0.0)])
        self.assertEqual(
            uom._process_curved_position([1, 2, 3, 4, 5, 6]), (1, 2, 3, 4, 5, 6)
        )
        x1, y1, x2, y2, cx, cy = uom._process_curved_position([0, 0, 10, 0, 99, 99, -4])
        self.assertEqual((x1, y1, x2, y2), (0, 0, 10, 0))
        self.assertAlmostEqual(cx, 5.0)
        self.assertAlmostEqual(cy, 4.0)
        same = uom._process_curved_position([2, 2, 2, 2, 7, 8, -4])
        self.assertEqual(same, (2, 2, 2, 2, 7, 8))
        self.assertEqual(uom._calc_curve_segments(0, 0, 10, 0, 5, 0), 6)
        self.assertEqual(uom._calc_curve_segments(0, 0, 1000, 0, 500, 0), 64)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, 50, 0), 20)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, 50, 50), 32)
        self.assertEqual(uom._calc_curve_segments(5, 5, 5, 5, 5, 5), 6)
        self.assertEqual(uom._calc_curve_segments(5, 5, 5, 5, 5, 105), 32)


class UomAreaQuantityTests(unittest.TestCase):
    def area(self, calc_type, uom_code=0, **kwargs):
        values = {
            "position": SQUARE_12,
            "hole_positions": [HOLE_6],
            "thickness": 2.0,
            "attachment_footprint": 10.0,
            "attachment_perimeter": 14.0,
            "grid_size1": 3.0,
            "grid_size2": 4.0,
            "gap": 1.0,
        }
        values.update(kwargs)
        return _quantities(Condition.TYPE_AREA, calc_type, uom_code, **values)[0]

    def test_every_area_calculation_combines_polygon_holes_attachments_and_grid(self):
        table = {
            0: 0.0,
            uom.CALC_AREA: 108.0,
            12: 98.0,
            14: 48.0,
            uom.CALC_AREA_PERIMETER: 72.0,
            16: 72.0,
            17: 5.4,
            18: 6.0,
            19: 1.0,
            uom.CALC_AREA_VOLUME: 216.0,
            22: 196.0,
            23: 1.0,
            33: 86.0,
            34: 144.0,
            35: 288.0,
            99: 0.0,
        }
        for calc_type, expected in table.items():
            with self.subTest(calc_type=calc_type):
                self.assertAlmostEqual(self.area(calc_type), expected)

    def test_an_area_condition_ignores_calculation_codes_of_other_condition_types(self):
        # Codes 1-10, 13, 20 and 24-32 belong to linear/count conditions. Every one is
        # "not an area calculation" and yields 0 even with grid cells, thickness and
        # attachments available (checked in increasing order, so each lower code would
        # be caught by a `<=` where `==` is meant).
        for calc_type in (*range(1, 11), 13, 20, 24, 25, 29, 30, 31, 32, 36):
            with self.subTest(calc_type=calc_type):
                self.assertEqual(self.area(calc_type), 0.0)

    def test_grid_calculations_return_zero_when_a_cell_has_no_positive_size(self):
        for calc_type in (16, 17, 18):
            for overrides in (
                {"grid_size1": 0.0, "grid_size2": 0.0, "gap": 0.0},
                {"grid_size1": -1.0, "gap": 1.0},
                {"grid_size2": -1.0, "gap": 1.0},
                {"grid_size1": 0.0, "gap": 0.0},
            ):
                with self.subTest(calc_type=calc_type, overrides=overrides):
                    self.assertEqual(self.area(calc_type, **overrides), 0.0)

    def test_grid_gap_adds_to_each_cell_size(self):
        self.assertAlmostEqual(
            self.area(16, grid_size1=5.0, grid_size2=2.0, gap=1.0), 2 * 12 + 4 * 12
        )
        self.assertAlmostEqual(
            self.area(18, grid_size1=5.0, grid_size2=2.0, gap=1.0), 2 * 4
        )
        self.assertAlmostEqual(
            self.area(17, grid_size1=5.0, grid_size2=2.0, gap=1.0), 108 / 18
        )

    def test_holes_accumulate_and_are_optional(self):
        self.assertAlmostEqual(self.area(uom.CALC_AREA, hole_positions=None), 144.0)
        self.assertAlmostEqual(self.area(uom.CALC_AREA, hole_positions=[]), 144.0)
        self.assertAlmostEqual(
            self.area(uom.CALC_AREA, hole_positions=[HOLE_6, HOLE_6]), 72.0
        )
        self.assertAlmostEqual(
            self.area(uom.CALC_AREA_PERIMETER, hole_positions=[HOLE_6, HOLE_6]), 96.0
        )

    def test_slope_scales_area_perimeter_and_hole_measures_and_uses_magnitudes(self):
        self.assertAlmostEqual(self.area(uom.CALC_AREA, rise=3, run=4), 108 * 1.25)
        self.assertAlmostEqual(self.area(uom.CALC_AREA, rise=-3, run=-4), 108 * 1.25)
        self.assertAlmostEqual(self.area(14, rise=3, run=4), 48 * 1.25)
        self.assertAlmostEqual(
            self.area(uom.CALC_AREA_PERIMETER, rise=3, run=4), 72 * 1.25
        )
        self.assertAlmostEqual(self.area(34, rise=3, run=4), 144 * 1.25)
        # The bounding box (grid counts) is not slope scaled.
        self.assertAlmostEqual(self.area(18, rise=3, run=4), 6.0)

    def test_area_converts_to_the_requested_unit_and_rounds_up(self):
        self.assertAlmostEqual(self.area(uom.CALC_AREA, uom.UOM_SQUARE_FEET), 108 / 144)
        self.assertAlmostEqual(
            self.area(uom.CALC_AREA, uom.UOM_SQUARE_YARDS), 108 / 1296
        )
        rounded = self.area(
            uom.CALC_AREA, uom.UOM_SQUARE_FEET, round_quantity=True, round_up=144.0
        )
        self.assertAlmostEqual(rounded, 1.0)

    def test_a_missing_or_degenerate_polygon_yields_zero_area_but_keeps_a_two_point_perimeter(
        self,
    ):
        for position in (None, [], [0, 0, 1, 1]):
            with self.subTest(position=position):
                self.assertEqual(
                    self.area(uom.CALC_AREA, position=position, hole_positions=None),
                    0.0,
                )
        self.assertEqual(self.area(14, position=None, hole_positions=None), 0.0)
        self.assertAlmostEqual(
            self.area(14, position=[0, 0, 1, 1], hole_positions=None), 2 * 2**0.5
        )


def _arc_length(radius, start_deg, through_deg, end_deg):
    """Arc from start to end that passes through the middle angle (independent oracle)."""
    full = 360.0
    ccw_to_end = (end_deg - start_deg) % full
    ccw_to_through = (through_deg - start_deg) % full
    sweep = ccw_to_end if ccw_to_through <= ccw_to_end else full - ccw_to_end
    return radius * math.radians(sweep)


class UomCurvedArcTests(unittest.TestCase):
    def circle_point(self, radius, degrees):
        angle = math.radians(degrees)
        return radius * math.cos(angle), radius * math.sin(angle)

    def test_arc_length_matches_the_circle_for_the_listed_orientations_and_chord_directions(
        self,
    ):
        # Arcs longer than 180 degrees with the control point near an end are covered by
        # UomArcControlPointSideTests and UomArcSideAndStraightChordTests.
        radius = 100.0
        cases = (
            (0, 45, 90),
            (90, 45, 0),
            (0, 90, 180),
            (180, 90, 0),
            (180, 270, 0),
            (0, 270, 180),
            (30, 120, 250),
            (250, 120, 30),
            (135, 45, 270),
            (270, 135, 45),
            (45, 315, 135),
            (45, 135, 225),
            (10, 20, 30),
            (200, 100, 20),
        )
        for start, through, end in cases:
            with self.subTest(arc=(start, through, end)):
                p1 = self.circle_point(radius, start)
                p2 = self.circle_point(radius, end)
                c = self.circle_point(radius, through)
                position = [*p1, *p2, *c]
                expected = _arc_length(radius, start, through, end)
                self.assertAlmostEqual(
                    uom._calc_linear_length(position, curve=0),
                    expected,
                    delta=expected * 0.004,
                )

    def test_arcs_with_axis_aligned_chord_segments_use_the_dedicated_center_formulas(
        self,
    ):
        radius = 100.0
        s = radius * math.sqrt(0.5)
        # first segment horizontal, second segment horizontal, vertical segments
        for p1, c, p2, start, through, end in (
            ((-s, s), (s, s), (0.0, -radius), 135, 45, 270),
            ((0.0, -radius), (-s, s), (s, s), 270, 135, 45),
            ((s, s), (s, -s), (-s, -s), 45, 315, 225),
            ((-s, -s), (s, -s), (s, s), 225, 315, 45),
        ):
            with self.subTest(arc=(start, through, end)):
                expected = _arc_length(radius, start, through, end)
                self.assertAlmostEqual(
                    uom._calc_linear_length([*p1, *p2, *c], curve=0),
                    expected,
                    delta=expected * 0.004,
                )

    def test_a_seventh_value_also_works_for_tilted_chords_and_short_chords(self):
        x1, y1, x2, y2, cx, cy = uom._process_curved_position([1, 2, 7, 10, 0, 0, 5])
        self.assertEqual((x1, y1, x2, y2), (1, 2, 7, 10))
        self.assertAlmostEqual(cx, 8.0)
        self.assertAlmostEqual(cy, 3.0)
        cx, cy = uom._process_curved_position([0, 0, 0, 10, 99, 99, -4])[4:]
        self.assertAlmostEqual(cx, -4.0)
        self.assertAlmostEqual(cy, 5.0)
        cx, cy = uom._process_curved_position([0, 0, 0.5, 0, 99, 99, -2])[4:]
        self.assertAlmostEqual(cx, 0.25)
        self.assertAlmostEqual(cy, 2.0)

    def test_segment_count_adds_the_control_point_offset_from_the_chord_clamped_to_the_chord(
        self,
    ):
        self.assertEqual(uom._calc_curve_segments(0, 0, 60, 80, 10, 50), 24)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, 150, 30), 44)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, -50, 30), 44)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, 50, 30), 26)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, 50, 5), 21)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, 50, 4.9), 20)

    def test_collinear_control_points_fall_back_to_the_quadratic_and_measure_its_path(
        self,
    ):
        # Control point beyond the end: the quadratic overshoots to 112.5 and returns.
        horizontal = uom._calc_linear_length([0, 0, 100, 0, 150, 0], curve=0)
        self.assertAlmostEqual(horizontal, 125.0, delta=0.1)
        vertical = uom._calc_linear_length([0, 0, 0, 100, 0, 150], curve=0)
        self.assertAlmostEqual(vertical, 125.0, delta=0.1)
        diagonal = uom._calc_linear_length([0, 0, 60, 80, 90, 120], curve=0)
        self.assertAlmostEqual(diagonal, 125.0, delta=0.1)

    def test_an_off_chord_control_point_measures_the_circle_through_all_three_points(
        self,
    ):
        # (0,0), (50,40), (100,0) lie on a circle of radius 51.25 centred 11.25 below the chord.
        radius = 51.25
        sweep = 2 * math.atan2(50.0, 11.25)
        self.assertAlmostEqual(
            uom._calc_linear_length([0, 0, 100, 0, 50, 40], curve=0),
            radius * sweep,
            delta=0.3,
        )


class UomDefaultArgumentTests(unittest.TestCase):
    def test_optional_inputs_default_to_no_slope_no_holes_no_attachments_and_no_rounding(
        self,
    ):
        square = [0, 0, 12, 0, 12, 12, 0, 12]
        for calc_type, expected in (
            (uom.CALC_AREA, 144.0),
            (12, 144.0),
            (14, 48.0),
            (uom.CALC_AREA_PERIMETER, 48.0),
            (33, 48.0),
            (16, 0.0),
            (17, 0.0),
            (18, 0.0),
            (uom.CALC_AREA_VOLUME, 0.0),
        ):
            with self.subTest(calc_type=calc_type):
                result = uom.calculate_condition_quantities(
                    ConditionQuantityRequest(
                        Condition.TYPE_AREA,
                        calc_type,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0.0,
                        0.0,
                        0.0,
                        0.0,
                        square,
                    )
                )
                self.assertEqual(result, (expected, 0.0, 0.0))

    def test_default_curve_is_a_straight_polyline_and_default_rounding_is_off(self):
        result = uom.calculate_condition_quantities(
            ConditionQuantityRequest(
                Condition.TYPE_LINEAR,
                1,
                0,
                0,
                1,
                0,
                0,
                0.0,
                0.0,
                0.0,
                0.0,
                [0, 0, 100, 0, 50, 40],
            )
        )
        self.assertEqual(result, (100.0, 0.0, 0.0))
        rounded_by_default = uom.calculate_condition_quantities(
            ConditionQuantityRequest(
                Condition.TYPE_LINEAR,
                1,
                0,
                0,
                1,
                0,
                0,
                0.0,
                0.0,
                0.0,
                0.0,
                [0, 0, 13.5, 0],
            )
        )
        self.assertEqual(rounded_by_default[0], 13.5)

    def test_unit_size_and_sub_unit_grid_cells_are_valid_cells(self):
        base = {"position": [0, 0, 12, 0, 12, 12, 0, 12], "hole_positions": None}
        one = _quantities(
            Condition.TYPE_AREA, 17, grid_size1=0.5, grid_size2=0.5, gap=0.5, **base
        )
        self.assertAlmostEqual(one[0], 144.0)
        half = _quantities(
            Condition.TYPE_AREA, 17, grid_size1=0.25, grid_size2=0.25, gap=0.25, **base
        )
        self.assertAlmostEqual(half[0], 144.0 / 0.25)
        small = _quantities(
            Condition.TYPE_AREA, 16, grid_size1=0.5, grid_size2=0.5, gap=0.0, **base
        )
        self.assertAlmostEqual(small[0], 24 * 12 + 24 * 12)
        tiles = _quantities(
            Condition.TYPE_AREA, 18, grid_size1=0.5, grid_size2=0.5, gap=0.0, **base
        )
        self.assertAlmostEqual(tiles[0], 24 * 24)

    def test_slope_factor_with_fractional_rise_and_run(self):
        self.assertAlmostEqual(uom._calc_slope_factor(0.5, 0.5), math.sqrt(2.0))
        self.assertAlmostEqual(uom._calc_slope_factor(0.3, 0.4), 1.25)
        self.assertEqual(uom._calc_slope_factor(0.0, 0.5), 1.0)
        self.assertAlmostEqual(uom._calc_slope_factor(0.5, 0.0), 1.0)

    def test_triangle_polygon_has_area_and_helper_handles_exactly_three_vertices(self):
        self.assertEqual(uom._calc_polygon_area_sq_inches([0, 0, 4, 0, 0, 3]), 6.0)
        result = _quantities(
            Condition.TYPE_AREA,
            uom.CALC_AREA,
            position=[0, 0, 4, 0, 0, 3],
            hole_positions=None,
        )
        self.assertEqual(result[0], 6.0)


class UomTranslatedArcTests(unittest.TestCase):
    CENTERS = ((0.0, 0.0), (300.0, -200.0), (-1234.5, 777.25))
    CASES = (
        (0, 45, 90),
        (90, 45, 0),
        (0, 90, 180),
        (180, 270, 0),
        (30, 120, 250),
        (250, 120, 30),
        (135, 45, 270),
        (270, 135, 45),
        (45, 315, 135),
        (10, 20, 30),
        (200, 100, 20),
    )

    def points(self, center, radius, start, through, end):
        def at(degrees):
            angle = math.radians(degrees)
            return (
                center[0] + radius * math.cos(angle),
                center[1] + radius * math.sin(angle),
            )

        return at(start), at(through), at(end)

    def test_arc_lengths_do_not_depend_on_where_the_circle_is(self):
        radius = 100.0
        for center in self.CENTERS:
            for start, through, end in self.CASES:
                with self.subTest(center=center, arc=(start, through, end)):
                    p1, c, p2 = self.points(center, radius, start, through, end)
                    expected = _arc_length(radius, start, through, end)
                    self.assertAlmostEqual(
                        uom._calc_linear_length([*p1, *p2, *c], curve=0),
                        expected,
                        delta=expected * 0.004,
                    )

    def test_arc_points_start_and_end_on_the_chord_ends_pass_the_control_point_and_stay_on_the_circle(
        self,
    ):
        radius = 100.0
        for center in self.CENTERS:
            for start, through, end in self.CASES:
                with self.subTest(center=center, arc=(start, through, end)):
                    p1, c, p2 = self.points(center, radius, start, through, end)
                    segments = uom._calc_curve_segments(*p1, *p2, *c)
                    points = uom._advanced_curve_points(*p1, *p2, *c, segments)
                    self.assertEqual(len(points), segments + 1)
                    self.assertAlmostEqual(points[0][0], p1[0], delta=1e-6)
                    self.assertAlmostEqual(points[0][1], p1[1], delta=1e-6)
                    self.assertAlmostEqual(points[-1][0], p2[0], delta=1e-6)
                    self.assertAlmostEqual(points[-1][1], p2[1], delta=1e-6)
                    for x, y in points:
                        self.assertAlmostEqual(
                            math.hypot(x - center[0], y - center[1]), radius, delta=1e-6
                        )
                    sweep = _arc_length(radius, start, through, end) / radius
                    step = radius * sweep / segments
                    nearest = min(math.hypot(x - c[0], y - c[1]) for x, y in points)
                    self.assertLessEqual(nearest, step)

    def test_translating_a_curve_does_not_change_its_segment_count(self):
        for case in (
            (0, 0, 60, 80, 10, 50),
            (0, 0, 100, 0, 150, 30),
            (0, 0, 100, 0, -50, 30),
            (0, 0, 100, 0, 50, 30),
            (0, 0, 100, 0, 150, 0),
            (0, 0, 0.5, 0, 0.25, 50),
            (0, 0, 1000, 0, 500, 500),
            (0, 0, 30, 40, 30, 0),
            (0, 0, 120, 50, 20, 90),
        ):
            base = uom._calc_curve_segments(*case)
            for dx, dy in ((1000.0, -500.0), (-37.5, 12.25)):
                shifted = (
                    case[0] + dx,
                    case[1] + dy,
                    case[2] + dx,
                    case[3] + dy,
                    case[4] + dx,
                    case[5] + dy,
                )
                with self.subTest(case=case, shift=(dx, dy)):
                    self.assertEqual(uom._calc_curve_segments(*shifted), base)

    def test_short_chords_still_add_the_control_point_offset_and_the_total_is_capped(
        self,
    ):
        self.assertEqual(uom._calc_curve_segments(0, 0, 0.5, 0, 0.25, 50), 26)
        self.assertEqual(uom._calc_curve_segments(0, 0, 1000, 0, 500, 500), 64)
        self.assertEqual(uom._calc_curve_segments(0, 0, 100, 0, 50, 1000), 64)
        self.assertEqual(uom._calc_curve_segments(0, 0, 30, 40, 30, 0), 15)
        self.assertEqual(uom._calc_curve_segments(0, 0, 120, 50, 20, 90), 46)

    def test_collinear_curves_are_unaffected_by_translation(self):
        for dx, dy in ((0.0, 0.0), (500.0, 300.0), (-77.0, 123.0)):
            horizontal = uom._calc_linear_length(
                [dx, dy, 100 + dx, dy, 150 + dx, dy], curve=0
            )
            self.assertAlmostEqual(horizontal, 125.0, delta=0.1)
            diagonal = uom._calc_linear_length(
                [dx, dy, 60 + dx, 80 + dy, 90 + dx, 120 + dy], curve=0
            )
            self.assertAlmostEqual(diagonal, 125.0, delta=0.1)


class UomRawAreaDefaultTests(unittest.TestCase):
    def test_grid_calculations_called_without_grid_arguments_find_no_cells(self):
        for calc_type in (16, 17, 18):
            with self.subTest(calc_type=calc_type):
                self.assertEqual(
                    _raw_area(calc_type, 2.0, 144.0, 0.0, 48.0, 0.0, 0.0, 0.0),
                    0.0,
                )
        self.assertEqual(
            _raw_area(uom.CALC_AREA, 2.0, 144.0, 36.0, 48.0, 24.0, 0.0, 0.0),
            108.0,
        )

    def test_grid_length_with_a_missing_bounding_box_extent_has_nothing_to_cover(self):
        # Valid cell sizes but one extent of the bounding box not passed: that extent
        # defaults to 0, so there is no length and no tiles. (The only production
        # call site always passes both, so this documents the helper's own default.)
        for calc_type in (16, 18):
            for given in ({}, {"bbox_h": 12.0}, {"bbox_w": 12.0}):
                with self.subTest(calc_type=calc_type, given=given):
                    self.assertEqual(
                        _raw_area(
                            calc_type,
                            0.0,
                            144.0,
                            0.0,
                            48.0,
                            0.0,
                            0.0,
                            0.0,
                            4.0,
                            4.0,
                            1.0,
                            **given,
                        ),
                        0.0,
                    )


class UomRoundingDefaultsTests(unittest.TestCase):
    def test_an_increment_without_the_rounding_flag_never_rounds_but_with_it_rounds_up(
        self,
    ):
        def length(**rounding):
            return uom.calculate_condition_quantities(
                ConditionQuantityRequest(
                    Condition.TYPE_LINEAR,
                    1,
                    0,
                    0,
                    1,
                    0,
                    0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    [0, 0, 13.5, 0],
                    **rounding,
                )
            )[0]

        self.assertEqual(length(round_up=12.0), 13.5)
        self.assertEqual(length(round_quantity=True, round_up=12.0), 24.0)
        self.assertEqual(length(round_quantity=False, round_up=12.0), 13.5)

    def test_an_increment_that_underflows_to_zero_in_the_target_unit_is_ignored(self):
        # 5e-324 inches divided by 14400 square inches per square is 0.0: the quantity
        # must stay unrounded instead of dividing by a zero increment.
        self.assertAlmostEqual(
            uom.convert_and_round_quantity(
                14400.0, uom.UOM_SQUARE_ROOFING, True, 5e-324
            ),
            1.0,
        )


class UomSecondReviewGapTests(unittest.TestCase):
    """Cases that need inputs the first tests never used (non-divisible, asymmetric,
    one-sided or numerically degenerate), found by the independent verifier."""

    SQUARE: ClassVar[list] = [0, 0, 12, 0, 12, 12, 0, 12]

    @staticmethod
    def quantity(condition_type, calc_type, uom_code=0, **kwargs):
        values = {
            "condition_type": condition_type,
            "calc_type1": calc_type,
            "calc_type2": 0,
            "calc_type3": 0,
            "uom1": uom_code,
            "uom2": 0,
            "uom3": 0,
            "width": 0.0,
            "height": 0.0,
            "depth": 0.0,
            "thickness": 0.0,
        }
        values.update(kwargs)
        return uom.calculate_condition_quantities(ConditionQuantityRequest(**values))

    def test_linear_length_reads_each_segment_from_its_own_start_point(self):
        # Segments that do not start at the origin or on the diagonal: a swapped
        # coordinate index would measure a different length.
        self.assertEqual(uom._calc_linear_length([1, 2, 4, 6]), 5.0)
        self.assertEqual(
            uom._calc_linear_length([1, 2, 4, 6, 0, 0, 0, 20, 30, 23, 34]), 10.0
        )

    def test_a_triangle_with_an_odd_doubled_area_has_a_half_unit_area(self):
        self.assertEqual(uom.calculate_polygon_area([(0, 0), (1, 0), (0, 1)]), 0.5)
        self.assertEqual(uom.calculate_polygon_area([(0, 0), (0, 1), (1, 0)]), 0.5)

    def test_grid_calculations_round_cell_counts_over_non_divisible_boxes(self):
        # unit = grid size + gap = 5; a 12 x 12 inch box needs ceil(12/5) = 3 cells for
        # the length formula and floor(12/5) = 2 whole cells per axis for the tile count.
        def raw(calc_type, size1, size2, gap):
            return _raw_area(
                calc_type,
                0.0,
                144.0,
                0.0,
                48.0,
                0.0,
                0.0,
                0.0,
                size1,
                size2,
                gap,
                12.0,
                12.0,
            )

        self.assertEqual(raw(16, 4.0, 4.0, 1.0), 3 * 12 + 3 * 12)
        self.assertEqual(raw(16, 4.0, 3.0, 0.0), 3 * 12 + 4 * 12)
        self.assertEqual(raw(18, 4.0, 4.0, 1.0), 2 * 2)
        self.assertAlmostEqual(raw(17, 4.0, 4.0, 1.0), 144.0 / 25.0)

    def test_decimal_cells_that_fit_a_one_inch_box_exactly_count_whole_cells(self):
        # 1.0 / 0.1 is 10.0 in floating point but 1.0 // 0.1 is 9.0: the counts must
        # come from true division (10 cells per side, 100 tiles).
        square = [0, 0, 1, 0, 1, 1, 0, 1]
        cells = {"position": square, "grid_size1": 0.1, "grid_size2": 0.1}
        self.assertAlmostEqual(self.quantity(Condition.TYPE_AREA, 16, **cells)[0], 20.0)
        self.assertAlmostEqual(
            self.quantity(Condition.TYPE_AREA, 18, **cells)[0], 100.0
        )
        self.assertAlmostEqual(
            self.quantity(Condition.TYPE_AREA, 17, **cells)[0], 100.0
        )

    def test_a_negative_cell_size_is_not_a_cell(self):
        for calc_type in (16, 17, 18):
            for size1, size2 in ((-5.0, 2.0), (2.0, -5.0)):
                with self.subTest(calc_type=calc_type, sizes=(size1, size2)):
                    self.assertEqual(
                        _raw_area(
                            calc_type,
                            0.0,
                            144.0,
                            0.0,
                            48.0,
                            0.0,
                            0.0,
                            0.0,
                            size1,
                            size2,
                            1.0,
                            12.0,
                            12.0,
                        ),
                        0.0,
                    )

    def test_both_grid_sizes_are_needed_to_find_cells(self):
        for calc_type in (16, 17, 18):
            for only in ({"grid_size1": 3.0}, {"grid_size2": 3.0}):
                with self.subTest(calc_type=calc_type, only=only):
                    self.assertEqual(
                        _raw_area(
                            calc_type, 0.0, 144.0, 0.0, 48.0, 0.0, 0.0, 0.0, **only
                        ),
                        0.0,
                    )
                    self.assertEqual(
                        self.quantity(
                            Condition.TYPE_AREA, calc_type, position=self.SQUARE, **only
                        )[0],
                        0.0,
                    )

    def test_a_slope_needs_both_rise_and_run(self):
        self.assertEqual(
            self.quantity(Condition.TYPE_AREA, 11, position=self.SQUARE, run=4.0)[0],
            144.0,
        )
        self.assertEqual(
            self.quantity(Condition.TYPE_AREA, 11, position=self.SQUARE, rise=3.0)[0],
            144.0,
        )
        for only in ({"run": 4.0}, {"rise": 3.0}):
            self.assertEqual(
                self.quantity(Condition.TYPE_LINEAR, 1, position=[0, 0, 12, 0], **only)[
                    0
                ],
                12.0,
            )

    def test_rounding_needs_an_increment_as_well_as_the_flag(self):
        result = self.quantity(
            Condition.TYPE_LINEAR, 1, 1, position=[0, 0, 13.5, 0], round_quantity=True
        )
        self.assertEqual(result[0], 13.5)

    def test_a_curve_with_a_control_offset_uses_more_than_the_minimum_segments(self):
        # 6 segments is the floor for a straight chord; the offset adds one here.
        self.assertEqual(uom._calc_curve_segments(0, 0, 10, 0, 5, 0), 6)
        self.assertEqual(uom._calc_curve_segments(0, 0, 10, 0, 5, 5), 7)

    def test_only_the_first_seven_values_describe_a_curved_segment(self):
        # chord (0,0)-(100,0), 7th value -50: a semicircle of radius 50 whose length is
        # 50 pi; the trailing values belong to the next segment and are ignored.
        length = uom._calc_linear_length([0, 0, 100, 0, 0, 0, -50, 1, 1, 2, 2], curve=0)
        self.assertAlmostEqual(length, 50 * math.pi, delta=0.1)

    def test_coincident_end_points_with_a_far_control_point_measure_the_out_and_back_path(
        self,
    ):
        # Start and end are the same point (-5, 0); the quadratic through a control at
        # (5, 0) goes out to x = 0 and back: 5 + 5.
        self.assertAlmostEqual(
            uom._calc_linear_length([-5, 0, -5, 0, 5, 0], curve=0), 10.0, delta=0.5
        )

    def test_numerically_degenerate_circles_fall_back_to_the_quadratic_path(self):
        # Three points that are collinear to within floating point error define a
        # circle with a meaningless huge radius; the length must stay near the chord.
        triples = (
            (
                -15.05766633024992,
                102.25967331254812,
                27072.542757617703,
                -2214.0656632762107,
                20067.03261395505,
                -1615.0077775681077,
            ),
            (
                3.2626032666664124,
                369.36683081795644,
                -70452.7258311968,
                -30699.856722606186,
                -15689.96504820314,
                -6550.930634790724,
            ),
            (
                -179.919479464134,
                60.15739467281006,
                54892.68210123489,
                7084.611892722189,
                20583.415063180953,
                2708.4996654084894,
            ),
            # Triples found by random search for which radius1 - radius2 (the next two)
            # or radius1 - radius_c (the last two) comes out NEGATIVE by more than the
            # 0.1 tolerance: only an absolute-value comparison rejects such a circle.
            (
                296.0400574287478,
                -161.74591924037009,
                99222.97200211308,
                3244.546671967867,
                53411.49945461752,
                1667.1473081719344,
            ),
            (
                449.75051153891013,
                217.53465753309206,
                -47229.77133589611,
                4848.248563504065,
                -42052.1321720158,
                4345.387696856169,
            ),
            (
                205.39841524991493,
                18.092321669440935,
                -34543.942674898884,
                13400.592997815456,
                -20955.700756124465,
                8167.554011437886,
            ),
            (
                148.10713847092245,
                121.8096587122202,
                86192.14185719546,
                -26713.382355153783,
                33808.93792628607,
                -10376.24358153916,
            ),
        )
        for triple in triples:
            with self.subTest(triple=triple):
                chord = math.hypot(triple[2] - triple[0], triple[3] - triple[1])
                self.assertAlmostEqual(
                    uom._calc_linear_length(list(triple), curve=0), chord, places=3
                )


class UomArcControlPointSideTests(unittest.TestCase):
    """The arc runs from the start through the control point to the end, whatever its
    sweep. The side used to be chosen with clockwise = (cross1 + cross2) < 0, which
    measured the minor arc when the control point sat close to one end of an arc longer
    than 180 degrees. On-Screen Takeoff confirmed the arc through the control point
    (owner decision 2026-11-06: start 0, control 250, end 251 degrees at R=100 measures
    438.1); the fix is the same in uom_service._advanced_curve_points and
    cpp_extensions/src/linear_geom/linear_geom.cpp."""

    @staticmethod
    def measured(start, through, end, radius=100.0):
        def at(degrees):
            angle = math.radians(degrees)
            return radius * math.cos(angle), radius * math.sin(angle)

        position = [*at(start), *at(end), *at(through)]
        return uom._calc_linear_length(position, curve=0), _arc_length(
            radius, start, through, end
        )

    def test_control_point_close_to_the_end_of_a_major_arc_is_measured_on_the_major_arc(
        self,
    ):
        measured, expected = self.measured(0, 250, 251)
        self.assertAlmostEqual(
            measured, expected, delta=expected * 0.01
        )  # ~438.1 (was 190.2)

    def test_control_point_beyond_a_short_chord_is_measured_on_the_arc_through_it(self):
        measured, expected = self.measured(0, 110, 100)
        self.assertAlmostEqual(
            measured, expected, delta=expected * 0.01
        )  # ~453.8 (was 174.5)

    def test_the_measured_values_for_those_arcs_are_the_major_arc_lengths(self):
        # Pins the corrected values (tessellated into at most 64 segments, so a hair
        # under the analytic 438.08 and 453.79).
        measured, _expected = self.measured(0, 250, 251)
        self.assertAlmostEqual(measured, 438.1, delta=0.5)
        measured, _expected = self.measured(0, 110, 100)
        self.assertAlmostEqual(measured, 453.8, delta=0.5)


class UomArcSideAndStraightChordTests(unittest.TestCase):
    """Arc side (any sweep, any direction, any wrap of the angles) and the rule for a
    control point that coincides with an end point (a straight chord)."""

    RADIUS = 100.0
    CENTER = (500.0, 500.0)

    def at(self, degrees, radius=None, center=None):
        radius = self.RADIUS if radius is None else radius
        center = self.CENTER if center is None else center
        angle = math.radians(degrees)
        return center[0] + radius * math.cos(angle), center[1] + radius * math.sin(
            angle
        )

    def position(self, start, through, end, **kwargs):
        return [
            *self.at(start, **kwargs),
            *self.at(end, **kwargs),
            *self.at(through, **kwargs),
        ]

    def assert_arc(self, start, through, end, **kwargs):
        radius = kwargs.get("radius") or self.RADIUS
        measured = uom._calc_linear_length(
            self.position(start, through, end, **kwargs), curve=0
        )
        expected = _arc_length(radius, start, through, end)
        self.assertAlmostEqual(measured, expected, delta=expected * 0.005)

    @staticmethod
    def legacy_sweep_is_counter_clockwise(center, p1, pc, p2):
        # The pre-fix rule, evaluated around the true centre: counter-clockwise unless
        # the sum of cross1 and cross2 is negative.
        cross1 = (p1[0] - center[0]) * (pc[1] - center[1]) - (p1[1] - center[1]) * (
            pc[0] - center[0]
        )
        cross2 = (pc[0] - center[0]) * (p2[1] - center[1]) - (pc[1] - center[1]) * (
            p2[0] - center[0]
        )
        return not (cross1 + cross2) < 0.0

    def test_the_ost_confirmed_arc_measures_the_251_degree_route_through_the_service_and_the_public_path(
        self,
    ):
        # On-Screen Takeoff: start 0, control 250, end 251 degrees at R=100 -> 438.1.
        position = self.position(0, 250, 251)
        expected = self.RADIUS * math.radians(251.0)
        self.assertAlmostEqual(expected, 438.08, places=2)
        measured = uom._calc_linear_length(position, curve=0)
        self.assertAlmostEqual(measured, expected, delta=expected * 0.005)
        public, _second, _third = _quantities(
            Condition.TYPE_LINEAR,
            uom.CALC_LINEAR_LENGTH,
            uom.UOM_INCHES,
            position=position,
            curve=0,
        )
        self.assertAlmostEqual(public, expected, delta=expected * 0.005)

    def test_the_arc_direction_is_the_side_of_the_chord_the_control_is_on(self):
        # Reversed direction (clockwise) and the same arcs with the end points swapped.
        for start, through, end in (
            (251, 250, 0),
            (0, -110, -251),
            (0, 110, 100),
            (100, 110, 0),
            (0, -250, -251),
        ):
            with self.subTest(arc=(start, through, end)):
                self.assert_arc(start, through, end)

    def test_major_arcs_with_the_control_point_near_either_end(self):
        for sweep in (200.0, 250.0, 300.0):
            for fraction in (0.01, 0.03, 0.05, 0.5, 0.95, 0.97, 0.99):
                for direction in (1.0, -1.0):
                    for start in (0.0, 100.0, 200.0, 310.0):
                        with self.subTest(
                            sweep=sweep,
                            fraction=fraction,
                            direction=direction,
                            start=start,
                        ):
                            self.assert_arc(
                                start,
                                start + direction * sweep * fraction,
                                start + direction * sweep,
                            )

    def test_arcs_whose_angles_wrap_past_plus_or_minus_180_degrees(self):
        for start in (-175.0, 170.0, 175.0, 179.5, 180.0, 185.0, 359.5):
            for sweep in (90.0, 200.0, 260.0):
                for fraction in (0.04, 0.5, 0.96):
                    for direction in (1.0, -1.0):
                        with self.subTest(
                            start=start,
                            sweep=sweep,
                            fraction=fraction,
                            direction=direction,
                        ):
                            self.assert_arc(
                                start,
                                start + direction * sweep * fraction,
                                start + direction * sweep,
                            )

    def test_sweeps_up_to_180_degrees_are_measured_on_the_arc_through_the_control_point(
        self,
    ):
        for sweep in (20.0, 60.0, 120.0, 170.0):
            for fraction in (0.05, 0.3, 0.5, 0.7, 0.95):
                for direction in (1.0, -1.0):
                    with self.subTest(
                        sweep=sweep, fraction=fraction, direction=direction
                    ):
                        self.assert_arc(
                            30.0,
                            30.0 + direction * sweep * fraction,
                            30.0 + direction * sweep,
                        )

    def test_a_control_point_on_the_bisector_gives_the_value_the_legacy_rule_gave(self):
        # Controls on the perpendicular bisector of the chord (everything the app writes):
        # the legacy rule is right there, so old == new == the circle, up to 350 degrees.
        for sweep in (30.0, 90.0, 179.0, 181.0, 250.0, 300.0, 350.0):
            for direction in (1.0, -1.0):
                start = 40.0
                end = start + direction * sweep
                through = start + direction * sweep / 2.0
                p1, pc, p2 = self.at(start), self.at(through), self.at(end)
                with self.subTest(sweep=sweep, direction=direction):
                    ccw = self.legacy_sweep_is_counter_clockwise(
                        self.CENTER, p1, pc, p2
                    )
                    self.assertEqual(ccw, direction > 0)
                    self.assert_arc(start, through, end)

    def test_a_control_point_equal_to_an_end_point_is_a_straight_chord(self):
        for rotation in range(0, 360, 15):
            for chord in (0.5, 100.0, 5000.0):
                angle = math.radians(rotation)
                p1 = (500.0, -300.0)
                p2 = (p1[0] + chord * math.cos(angle), p1[1] + chord * math.sin(angle))
                for name, control in (("start", p1), ("end", p2)):
                    with self.subTest(rotation=rotation, chord=chord, control=name):
                        length = uom._calc_linear_length([*p1, *p2, *control], curve=0)
                        self.assertAlmostEqual(length, chord, delta=chord * 1e-9)
                        segments = uom._calc_curve_segments(*p1, *p2, *control)
                        points = uom._advanced_curve_points(
                            *p1, *p2, *control, segments
                        )
                        self.assertEqual(len(points), segments + 1)
                        self.assertEqual(points[0], p1)
                        self.assertEqual(points[-1], p2)
                        for i, (x, y) in enumerate(points):
                            t = i / segments
                            self.assertAlmostEqual(
                                x, p1[0] + t * (p2[0] - p1[0]), delta=chord * 1e-9
                            )
                            self.assertAlmostEqual(
                                y, p1[1] + t * (p2[1] - p1[1]), delta=chord * 1e-9
                            )

    def test_a_coincident_control_is_a_chord_through_the_seven_value_and_closed_loop_edges(
        self,
    ):
        self.assertEqual(
            uom._calc_linear_length([0, 0, 60, 80, 60, 80], curve=0), 100.0
        )
        self.assertEqual(uom._calc_linear_length([0, 0, 60, 80, 0, 0], curve=0), 100.0)
        # Start == end == control: a zero-length chord, no failure.
        self.assertEqual(uom._calc_linear_length([5, 5, 5, 5, 5, 5], curve=0), 0.0)

    def test_a_control_point_within_a_tiny_relative_epsilon_of_an_end_is_still_that_end(
        self,
    ):
        chord = 100.0
        for offset in (0.0, 1e-12, 1e-10):
            with self.subTest(offset=offset):
                length = uom._calc_linear_length(
                    [0, 0, 60, 80, offset, -offset], curve=0
                )
                self.assertAlmostEqual(length, chord, delta=1e-6)
                length = uom._calc_linear_length(
                    [0, 0, 60, 80, 60 + offset, 80 - offset], curve=0
                )
                self.assertAlmostEqual(length, chord, delta=1e-6)

    def test_the_end_point_epsilon_is_relative_to_the_chord_length(self):
        # 1e-4 away from an end of a 1e6 chord is 1e-10 of it (inside the 1e-9 epsilon): the
        # points are the evenly spaced straight chord, not the quadratic fallback.
        p1, p2 = (0.0, 0.0), (6e5, 8e5)
        for control in ((1e-4, 0.0), (6e5 - 1e-4, 8e5)):
            with self.subTest(control=control):
                segments = uom._calc_curve_segments(*p1, *p2, *control)
                points = uom._advanced_curve_points(*p1, *p2, *control, segments)
                for i, (x, y) in enumerate(points):
                    self.assertAlmostEqual(x, p2[0] * i / segments, delta=1e-3)
                    self.assertAlmostEqual(y, p2[1] * i / segments, delta=1e-3)

    def test_a_control_point_that_is_near_but_not_equal_to_an_end_still_follows_the_arc(
        self,
    ):
        # Control 0.2 degrees (0.35 units, 2e-3 of the chord) after the start of a 250 degree arc.
        for start, through, end in (
            (0, 0.2, 250),
            (0, 249.8, 250),
            (90, 90.2, 340),
            (0, -0.2, -250),
            (0, 0.01, 250),
            (0, 1e-5, 250),
            (0, 249.99999, 250),
            (0, -1e-5, -250),
        ):
            with self.subTest(arc=(start, through, end)):
                self.assert_arc(start, through, end)

    def test_collinear_controls_keep_the_quadratic_fallback(self):
        for position, expected in (
            ([0, 0, 100, 0, 50, 0], 100.0),
            ([0, 0, 100, 0, 150, 0], 124.943),
            ([0, 0, 100, 0, -50, 0], 124.943),
            ([0, 0, 0, 100, 0, 50], 100.0),
        ):
            with self.subTest(position=position):
                self.assertAlmostEqual(
                    uom._calc_linear_length(position, curve=0), expected, places=2
                )


class UomArcOrientationRegressionTests(unittest.TestCase):
    def test_large_and_small_arcs_with_a_far_origin_are_measured_on_the_arc_through_the_control_point(
        self,
    ):
        for radius, center, start, through, end in (
            (100.0, (6.0, 17.5), 33.1, 235.4, 73.3),
            (100.0, (-431.2, 220.2), 69.8, 343.2, 90.4),
            (100.0, (237.1, -37.4), 332.9, 96.9, 294.2),
            (5.0, (-445.3, -358.3), 61.9, 263.4, 285.0),
        ):
            with self.subTest(arc=(radius, start, through, end)):

                def at(degrees, *, center=center, radius=radius):
                    angle = math.radians(degrees)
                    return (
                        center[0] + radius * math.cos(angle),
                        center[1] + radius * math.sin(angle),
                    )

                position = [*at(start), *at(end), *at(through)]
                expected = _arc_length(radius, start, through, end)
                self.assertAlmostEqual(
                    uom._calc_linear_length(position, curve=0),
                    expected,
                    delta=expected * 0.01 + 0.2,
                )


class UomConditionTypeSupportTests(unittest.TestCase):
    SUPPORTED = (
        Condition.TYPE_LINEAR,
        Condition.TYPE_AREA,
        Condition.TYPE_COUNT,
        Condition.TYPE_ATTACHMENT,
    )

    def test_the_supported_types_are_exactly_linear_area_count_and_attachment(self):
        self.assertEqual(self.SUPPORTED, (0, 1, 2, 3))
        for condition_type in range(-2, 8):
            with self.subTest(condition_type=condition_type):
                self.assertIs(
                    uom.is_supported_condition_type(condition_type),
                    condition_type in self.SUPPORTED,
                )

    def test_every_supported_type_is_calculated_without_error(self):
        for condition_type in self.SUPPORTED:
            with self.subTest(condition_type=condition_type):
                result = _quantities(
                    condition_type,
                    uom.CALC_COUNT,
                    position=[0, 0, 12, 0, 12, 12, 0, 12],
                )
                self.assertEqual(len(result), 3)

    def test_a_type_outside_the_supported_set_is_a_value_error(self):
        for condition_type in (-1, 4, 7, 99):
            with self.subTest(condition_type=condition_type):
                with self.assertRaises(ValueError) as caught:
                    _quantities(
                        condition_type,
                        uom.CALC_AREA,
                        position=[0, 0, 12, 0, 12, 12, 0, 12],
                    )
                self.assertIsInstance(
                    caught.exception, uom.UnsupportedConditionTypeError
                )
                self.assertIn(str(condition_type), str(caught.exception))
                self.assertNotIsInstance(caught.exception, UnboundLocalError)

    def test_an_unsupported_type_is_refused_even_without_geometry(self):
        with self.assertRaises(ValueError):
            _quantities(5, 0)


def _circumcircle_arc_length(p1, control, p2):
    """Length of the arc p1 -> control -> p2 of the circle through the three points.
    Independent oracle: circumcentre from the closed-form determinant formula and the
    travel direction from the orientation of the triple (not from angle ordering).
    """
    ox, oy = p1
    ax, ay = 0.0, 0.0
    bx, by = control[0] - ox, control[1] - oy
    cx, cy = p2[0] - ox, p2[1] - oy
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    ux = (
        (ax * ax + ay * ay) * (by - cy)
        + (bx * bx + by * by) * (cy - ay)
        + (cx * cx + cy * cy) * (ay - by)
    ) / d
    uy = (
        (ax * ax + ay * ay) * (cx - bx)
        + (bx * bx + by * by) * (ax - cx)
        + (cx * cx + cy * cy) * (bx - ax)
    ) / d
    radius = math.hypot(ax - ux, ay - uy)
    start = math.atan2(ay - uy, ax - ux)
    end = math.atan2(cy - uy, cx - ux)
    counter_clockwise = (bx - ax) * (cy - by) - (by - ay) * (cx - bx) > 0
    full_turn = 2.0 * math.pi
    sweep = (
        (end - start) % full_turn if counter_clockwise else (start - end) % full_turn
    )
    return radius * sweep


class UomWaveThreeArcOracleTests(unittest.TestCase):
    """Arcs through arbitrary (not angle-parameterised) points, measured against the
    closed-form circumcircle instead of the implementation's own centre formulas."""

    @staticmethod
    def length(p1, control, p2):
        return uom._calc_linear_length([*p1, *p2, *control], curve=0)

    def test_arbitrary_three_point_arcs_match_the_circumcircle_in_length(self):
        # Controls are off the chord bisector, on minor and major arcs, in every
        # quadrant and travel direction.
        cases = (
            ((0, 0), (80, 30), (20, 70)),
            ((0, 0), (80, 30), (10, -40)),
            ((100, 100), (160, 100), (110, 40)),
            ((-200, 50), (-150, -100), (30, 20)),
            ((0, 0), (3, -4), (100, 10)),
            ((0, 0), (-60, 40), (90, 10)),
            ((50, 50), (0, 0), (100, 0)),
            ((10, 0), (90, 60), (0, 10)),
            ((0, 0), (0.5, 70), (100, 0.5)),
            ((0, 0), (100, 1), (50, 60)),
            ((0, 0), (120, 5), (60, -80)),
            ((300, 200), (250, 260), (380, 210)),
        )
        for p1, control, p2 in cases:
            with self.subTest(points=(p1, control, p2)):
                expected = _circumcircle_arc_length(p1, control, p2)
                self.assertAlmostEqual(
                    self.length(p1, control, p2), expected, delta=expected * 0.003
                )
                # Swapping the end points walks the same circle the other way round
                # and must pass through the same control point: same arc length.
                self.assertAlmostEqual(
                    self.length(p2, control, p1), expected, delta=expected * 0.003
                )

    def test_mirroring_an_arc_does_not_change_its_length(self):
        for p1, control, p2 in (
            ((0, 0), (80, 30), (20, 70)),
            ((50, 50), (0, 0), (100, 0)),
            ((0, 0), (120, 5), (60, -80)),
        ):
            with self.subTest(points=(p1, control, p2)):
                straight = self.length(p1, control, p2)
                mirrored = self.length(
                    (-p1[0], p1[1]), (-control[0], control[1]), (-p2[0], p2[1])
                )
                flipped = self.length(
                    (p1[0], -p1[1]), (control[0], -control[1]), (p2[0], -p2[1])
                )
                self.assertAlmostEqual(mirrored, straight, delta=straight * 1e-9)
                self.assertAlmostEqual(flipped, straight, delta=straight * 1e-9)

    def test_segments_whose_x_step_is_exactly_minus_one_still_find_the_circle(self):
        # A perpendicular-slope special case must not be triggered by dx == -1.
        for p1, control, p2 in (
            ((0, 0), (-1, 50), (40, 80)),  # first segment dx = -1
            ((0, 0), (10, 20), (9, 60)),  # second segment dx = -1
            ((0, 0), (-1, -50), (-30, -80)),
            ((0, 0), (1, 50), (40, 80)),  # same with dx = +1
        ):
            with self.subTest(points=(p1, control, p2)):
                expected = _circumcircle_arc_length(p1, control, p2)
                self.assertAlmostEqual(
                    self.length(p1, control, p2), expected, delta=expected * 0.003
                )

    def test_a_control_point_a_little_off_a_far_away_short_chord_is_an_arc(self):
        # The straight-chord epsilon is 1e-9 of the chord length, not of the distance
        # from the origin: 1e-3 from an end of a 100 chord located at 1e6 is a real arc.
        origin = 1e6
        p1 = (origin, origin)
        p2 = (origin + 60.0, origin + 80.0)
        control = (origin + 1e-3, origin)
        expected = _circumcircle_arc_length((0.0, 0.0), (1e-3, 0.0), (60.0, 80.0))
        self.assertGreater(expected, 110.0)
        self.assertAlmostEqual(
            self.length(p1, control, p2), expected, delta=expected * 0.01
        )

    def test_the_straight_chord_epsilon_scales_with_the_chord_when_the_ends_cancel(
        self,
    ):
        # Chord 1.2e6 centred on the origin along an axis: a control point 1e-4 from an
        # end is within 1e-9 of the chord, so it is that end (evenly spaced chord),
        # whichever axis the chord lies on and whichever end is nearest.
        for p1, p2, controls in (
            ((-6e5, 0.0), (6e5, 0.0), ((-6e5 + 1e-4, 0.0), (6e5 - 1e-4, 0.0))),
            ((0.0, -6e5), (0.0, 6e5), ((0.0, -6e5 + 1e-4), (0.0, 6e5 - 1e-4))),
        ):
            for control in controls:
                with self.subTest(p1=p1, p2=p2, control=control):
                    segments = uom._calc_curve_segments(*p1, *p2, *control)
                    points = uom._advanced_curve_points(*p1, *p2, *control, segments)
                    self.assertEqual(len(points), segments + 1)
                    for i, (x, y) in enumerate(points):
                        t = i / segments
                        self.assertAlmostEqual(
                            x, p1[0] + t * (p2[0] - p1[0]), delta=1e-3
                        )
                        self.assertAlmostEqual(
                            y, p1[1] + t * (p2[1] - p1[1]), delta=1e-3
                        )


class UomWaveThreeSlopeAndGridDefaultTests(unittest.TestCase):
    SQUARE: ClassVar[list] = [0, 0, 12, 0, 12, 12, 0, 12]

    def test_a_small_negative_rise_or_run_is_not_a_slope(self):
        # Only strictly positive rise and run form a slope (a zero run would divide
        # by zero).
        for rise, run in (
            (-0.5, 4.0),
            (3.0, -0.5),
            (-0.5, -0.5),
            (0.0, 4.0),
            (3.0, 0.0),
        ):
            with self.subTest(rise=rise, run=run):
                self.assertEqual(uom._calc_slope_factor(rise, run), 1.0)
                self.assertEqual(
                    _quantities(
                        Condition.TYPE_LINEAR,
                        1,
                        position=[0, 0, 12, 0],
                        rise=rise,
                        run=run,
                    )[0],
                    12.0,
                )

    def test_small_negative_rise_or_run_has_magnitude_for_areas(self):
        # Area slopes use the magnitudes, so -0.5/4 is the same slope as 0.5/4.
        expected = 144.0 * math.sqrt(0.5 * 0.5 + 4.0 * 4.0) / 4.0
        for rise, run in ((-0.5, 4.0), (0.5, -4.0), (-0.5, -4.0)):
            with self.subTest(rise=rise, run=run):
                self.assertAlmostEqual(
                    _quantities(
                        Condition.TYPE_AREA,
                        uom.CALC_AREA,
                        position=self.SQUARE,
                        rise=rise,
                        run=run,
                    )[0],
                    expected,
                )

    def test_an_omitted_grid_size_or_gap_counts_as_zero_in_the_cell_size(self):
        # Square 12 x 12, no holes. unit = grid size + gap, with omitted values 0.
        # The first case (both sizes, no gap) is the real contract. The other two
        # are CHARACTERISATION of the current default semantics (a missing size
        # counts as 0, so a gap alone still spans a cell); production always passes
        # both sizes, so revisit them if that default is ever changed on purpose.
        cases = (
            # (kwargs, tile average, grid length, visible tiles)
            ({"grid_size1": 3.0, "grid_size2": 4.0}, 144 / 12, 4 * 12 + 3 * 12, 4 * 3),
            ({"grid_size2": 3.0, "gap": 1.0}, 144 / 4, 12 * 12 + 3 * 12, 12 * 3),
            ({"grid_size1": 3.0, "gap": 1.0}, 144 / 4, 3 * 12 + 12 * 12, 3 * 12),
        )
        for kwargs, average, length, visible in cases:
            with self.subTest(kwargs=kwargs):
                for calc_type, expected in ((17, average), (16, length), (18, visible)):
                    public = _quantities(
                        Condition.TYPE_AREA,
                        calc_type,
                        position=self.SQUARE,
                        **kwargs,
                    )[0]
                    self.assertAlmostEqual(public, expected)
                    direct = _raw_area(
                        calc_type,
                        0.0,
                        144.0,
                        0.0,
                        48.0,
                        0.0,
                        0.0,
                        0.0,
                        bbox_w=12.0,
                        bbox_h=12.0,
                        **kwargs,
                    )
                    self.assertAlmostEqual(direct, expected)


class UomWaveThreeReworkTests(unittest.TestCase):
    RECTANGLE: ClassVar[list] = [0, 0, 20, 0, 20, 10, 0, 10]  # 20 wide, 10 high

    def test_a_huge_circle_keeps_the_short_sweep_when_control_and_end_angles_tie(self):
        # Control 1.5e-7 short of the end (outside the 1e-9 * chord straight band) and
        # 4.5e-16 off the chord line: the circumcircle radius is ~1.7e10 and, in
        # floating point, the control's angle equals the end point's angle. The arc is
        # then the short one (the chord), not a sweep once around the huge circle.
        length = uom._calc_linear_length(
            [0, 0, 100, 0, 100 - 1.5e-7, -4.50354391908547e-16], curve=0
        )
        self.assertAlmostEqual(length, 100.0, delta=0.01)

    def test_grid_size1_runs_along_the_width_and_grid_size2_along_the_height(self):
        def grid(calc_type, size1, size2):
            return _quantities(
                Condition.TYPE_AREA,
                calc_type,
                position=self.RECTANGLE,
                grid_size1=size1,
                grid_size2=size2,
            )[0]

        # 5 across 20 -> 4 columns, 4 down 10 -> 3 rows (rounded up) or 2 (whole).
        self.assertAlmostEqual(
            grid(16, 5.0, 4.0), math.ceil(20 / 5) * 10 + math.ceil(10 / 4) * 20
        )
        self.assertAlmostEqual(grid(18, 5.0, 4.0), 4 * 2)
        # Swapped sizes: 4 across 20 -> 5 columns, 5 down 10 -> 2 rows.
        self.assertAlmostEqual(
            grid(16, 4.0, 5.0), math.ceil(20 / 4) * 10 + math.ceil(10 / 5) * 20
        )
        self.assertAlmostEqual(grid(18, 4.0, 5.0), 5 * 2)
        self.assertNotEqual(grid(18, 5.0, 4.0), grid(18, 4.0, 5.0))

    def test_the_straight_chord_band_scales_with_the_chord_not_with_the_coordinates(
        self,
    ):
        # A 100 long chord (60, 80) far from the origin on one or both axes, with the
        # control 5e-4 from its start: that is 5e-6 of the chord, well outside the
        # 1e-9 band, so it is a real arc and not the 100 long straight chord. A band
        # scaled by the coordinates (1e6) would call it straight.
        far = 1e6
        for origin in ((far, far), (far, 0.0), (0.0, far)):
            p1 = origin
            p2 = (origin[0] + 60.0, origin[1] + 80.0)
            control = (origin[0] + 5e-4, origin[1])
            with self.subTest(origin=origin):
                expected = _circumcircle_arc_length(
                    (0.0, 0.0), (5e-4, 0.0), (60.0, 80.0)
                )
                length = uom._calc_linear_length([*p1, *p2, *control], curve=0)
                self.assertGreater(length, 110.0)
                self.assertAlmostEqual(length, expected, delta=expected * 0.01)

    def test_polygon_area_of_a_small_polygon_a_billion_inches_from_the_origin(self):
        # The shoelace sum is taken relative to a polygon vertex: relative to (0, 0)
        # the products (1e9 * 1e9) would swallow the 100 square inches.
        far = 1e9
        square = [far, far, far + 10, far, far + 10, far + 10, far, far + 10]
        self.assertAlmostEqual(
            uom.calculate_polygon_area(uom.vertices_from_position(square)),
            100.0,
            delta=1e-6,
        )

    def test_an_unsupported_condition_type_message_names_the_type(self):
        with self.assertRaisesRegex(
            uom.UnsupportedConditionTypeError, r"^Unsupported condition type 7$"
        ):
            _quantities(7, 0)
