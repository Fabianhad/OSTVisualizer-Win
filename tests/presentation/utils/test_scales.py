"""Custom calibration labels retain precision and reject invalid scale ratios."""

import unittest

from ost_visualizer.domain.services import page_scale_transform
from ost_visualizer.domain.services.ai_sheet_text import parse_scale_label
from ost_visualizer.presentation.utils.scales import (
    ALL_SCALES,
    ARCH_SCALES,
    CIVIL_SCALES,
    METRIC_SCALES,
    SCALES_BY_STYLE,
    format_custom_scale,
)


class ScaleListTests(unittest.TestCase):
    def test_the_scale_choices_and_the_ai_share_one_list_of_standard_scales(self):
        self.assertIs(ARCH_SCALES, page_scale_transform.ARCH_SCALES)
        self.assertIs(CIVIL_SCALES, page_scale_transform.CIVIL_SCALES)
        standard = ARCH_SCALES + CIVIL_SCALES
        self.assertEqual(ALL_SCALES[: len(standard)], standard)
        for sf1, sf2, label in standard:
            with self.subTest(label=label):
                self.assertTrue(page_scale_transform.is_standard_scale(sf1, sf2))
        self.assertFalse(page_scale_transform.is_standard_scale(1.125, 12.0))
        self.assertFalse(page_scale_transform.is_standard_scale(1.0, 100.0))

    def test_the_dialogs_offer_every_scale_the_ai_reads_and_no_other(self):
        self.assertIs(SCALES_BY_STYLE[1], page_scale_transform.ARCH_SCALES)
        self.assertIs(SCALES_BY_STYLE[2], page_scale_transform.CIVIL_SCALES)
        self.assertEqual(
            page_scale_transform._STANDARD_SCALES,
            {scale[:2] for style in (1, 2) for scale in SCALES_BY_STYLE[style]},
        )
        self.assertEqual(
            ARCH_SCALES[-3:],
            [
                (3.0, 12.0, '3" = 1\' 0"'),
                (6.0, 12.0, '6" = 1\' 0"'),
                (12.0, 12.0, '12" = 1\' 0"'),
            ],
        )
        self.assertEqual(
            CIVIL_SCALES[-2:],
            [(1.0, 1200.0, '1" = 100\' 0"'), (1.0, 2400.0, '1" = 200\' 0"')],
        )
        for scales in (ARCH_SCALES, CIVIL_SCALES):
            ratios = [sf1 / sf2 for sf1, sf2, _label in scales]
            self.assertIn(ratios, (sorted(ratios), sorted(ratios, reverse=True)))
        for ratio in ((1.0, 180.0), (1.25, 12.0)):
            with self.subTest(ratio=ratio):
                self.assertFalse(page_scale_transform.is_standard_scale(*ratio))

    def test_every_standard_label_reads_back_as_its_own_scale(self):
        self.assertIn((1.0, 1.0, '1" = 1"'), CIVIL_SCALES)
        for sf1, sf2, label in ARCH_SCALES + CIVIL_SCALES:
            if sf2 == 1.0:
                continue
            with self.subTest(label=label):
                self.assertEqual(
                    [reading[1:] for reading in parse_scale_label(label)], [(sf1, sf2)]
                )

    def test_the_metric_style_offers_its_own_ratios_after_the_other_styles(self):
        self.assertEqual(SCALES_BY_STYLE[3], METRIC_SCALES)
        self.assertEqual(ALL_SCALES, ARCH_SCALES + CIVIL_SCALES + METRIC_SCALES)
        ratios = [(sf1, sf2) for sf1, sf2, _label in METRIC_SCALES]
        self.assertEqual(
            ratios,
            [
                *((1.0, float(real)) for real in (1000, 500, 300, 200, 100, 60, 50)),
                *((1.0, float(real)) for real in (40, 30, 20, 10, 5, 2, 1)),
                *((float(drawing), 1.0) for drawing in (10, 20, 50)),
            ],
        )
        for sf1, sf2, label in METRIC_SCALES:
            with self.subTest(label=label):
                self.assertEqual(label, f"{sf1:g} : {sf2:g}")


class FormatCustomScaleTests(unittest.TestCase):
    def test_invalid_nonpositive_and_nonfinite_values_have_no_label(self):
        for invalid in (None, "invalid", 0, -1, float("nan"), float("inf")):
            with self.subTest(invalid=invalid):
                self.assertEqual(format_custom_scale(invalid, 12), "")
                self.assertEqual(format_custom_scale(1, invalid), "")

    def test_architectural_foot_and_general_ratio_are_distinct(self):
        self.assertEqual(format_custom_scale(0.125, 12), '0.125" = 1\' 0"')
        self.assertEqual(format_custom_scale(1, 12 + 1e-10), '1" = 1\' 0"')
        self.assertEqual(format_custom_scale(1, 120), "1 : 120")
        self.assertEqual(format_custom_scale("1.25", "1000"), "1.25 : 1000")

    def test_small_custom_values_are_not_rounded_to_zero(self):
        self.assertEqual(
            format_custom_scale(0.000000123456789, 1), "1.23456789e-07 : 1"
        )

    def test_only_the_twelve_inch_ratio_uses_foot_notation(self):
        self.assertEqual(format_custom_scale(2, 12), '2" = 1\' 0"')
        self.assertEqual(format_custom_scale(1, 12.0000001), "1 : 12.0000001")
        self.assertEqual(format_custom_scale(1, 12.001), "1 : 12.001")
        self.assertEqual(format_custom_scale(1, 11.999), "1 : 11.999")
        self.assertEqual(format_custom_scale(1, 24), "1 : 24")

    def test_float_noise_is_trimmed_to_fifteen_significant_digits(self):
        self.assertEqual(format_custom_scale(0.1 + 0.2, 1), "0.3 : 1")
        self.assertEqual(format_custom_scale(1, 1.0), "1 : 1")
        self.assertEqual(format_custom_scale(1234567.5, 2), "1234567.5 : 2")
        # Sixteen-plus digit inputs are cut to exactly fifteen significant digits.
        self.assertEqual(
            format_custom_scale(0.123456789012345678, 1), "0.123456789012346 : 1"
        )
        self.assertEqual(
            format_custom_scale(1, 1234567.12345678912), "1 : 1234567.12345679"
        )
