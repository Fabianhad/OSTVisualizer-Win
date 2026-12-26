import unittest

from ost_visualizer.domain.services.ai_sheet_text import (
    ScaleCandidate,
    SheetCandidate,
    TextLine,
    consistent_sheet_numbers,
    parse_dimension_in,
    parse_scale_label,
    plan_scale,
    scale_candidates,
    sheet_number,
    sheet_number_candidates,
    text_lines,
    title_block_crop,
    view_kind,
)

_TITLE_TEXT_LEFT = 2300.0
_TITLE_TEXT_TOP = 1600.0
_TITLE_TEXT_RIGHT = 2400.0
_TITLE_TEXT_BOTTOM = 1630.0


W = 2592.0
H = 1728.0


def line(text, left, top, height=10.0, width=None):
    width = width if width is not None else 0.6 * height * len(text)
    return TextLine(text, left, top, left + width, top + height, height)


def corner(text, height=24.0):
    return line(text, 0.88 * W, 0.93 * H, height)


class TextLineTests(unittest.TestCase):
    def test_runs_on_a_baseline_join_and_lines_stay_apart(self):
        runs = [
            ("PLAN", 60, 100, 90, 110),
            ("FOUNDATION", 0, 101, 55, 111),
            ("SCALE:", 0, 200, 40, 210),
            (" ", 0, 300, 5, 310),
        ]
        lines = text_lines(runs)
        self.assertEqual([item.text for item in lines], ["FOUNDATION PLAN", "SCALE:"])
        self.assertEqual((lines[0].left, lines[0].right, lines[0].height), (0, 90, 10))
        self.assertEqual(text_lines([]), [])

    def test_wide_gaps_on_a_baseline_split_the_line(self):
        runs = [
            ("FOUNDATION PLAN", 50, 300, 170, 312),
            ("DETAIL 1", 300, 300, 360, 312),
            ("A", 360, 300, 366, 312),
        ]
        lines = text_lines(runs)
        self.assertEqual(
            [item.text for item in lines], ["FOUNDATION PLAN", "DETAIL 1 A"]
        )
        self.assertEqual((lines[1].left, lines[1].right), (300, 366))

    def test_a_line_drifts_until_half_a_text_height_from_its_mean(self):
        for tops, texts in (
            ((100.0, 105.0), ["A B"]),
            ((100.0, 105.1), ["A", "B"]),
            ((100.0, 104.0, 106.9), ["A B C"]),
            ((100.0, 104.0, 107.5), ["A B", "C"]),
        ):
            with self.subTest(tops=tops):
                runs = [
                    ("ABC"[i], 12.0 * i, top, 12.0 * i + 10.0, top + 10.0)
                    for i, top in enumerate(tops)
                ]
                self.assertEqual([item.text for item in text_lines(runs)], texts)

    def test_a_gap_of_two_text_heights_still_joins(self):
        for left, texts in ((30.0, ["A B"]), (30.1, ["A", "B"])):
            with self.subTest(left=left):
                runs = [("A", 0, 0, 10, 10), ("B", left, 0, 40, 10)]
                self.assertEqual([item.text for item in text_lines(runs)], texts)

    def test_runs_in_any_order_give_reading_order_and_the_whole_box(self):
        lines = text_lines(
            [
                ("LOW", 0, 300, 20, 310),
                ("TOP", 30, 100, 900, 112),
                ("END", 25, 300, 40, 310),
                ("THE", 0, 101, 20, 110),
            ]
        )
        self.assertEqual(
            lines,
            [
                TextLine("THE TOP", 0, 100, 900, 112, 12),
                TextLine("LOW END", 0, 300, 40, 310, 10),
            ],
        )


class SheetNumberTests(unittest.TestCase):
    def test_the_large_title_block_number_wins(self):
        lines = [line("S-101", 300, 300, 30), corner("S-201", 30)]
        self.assertEqual(sheet_number(lines, W, H).number, "S-201")

    def test_formats(self):
        for text in ("S-101", "S2.01", "S201A", "SD-1.2", "SF4.22", "S100A", "S4.12"):
            with self.subTest(text=text):
                self.assertEqual(sheet_number([corner(text)], W, H).number, text)

    def test_text_next_to_a_sheet_label(self):
        for label in ("SHEET NO.", "SHEET NUMBER", "DRAWING NO", "DWG NO:", "SHEET"):
            with self.subTest(label=label):
                lines = [
                    line(label, 0.80 * W, 0.90 * H, 8),
                    line("S3.1", 0.80 * W, 0.90 * H + 14, 12),
                    corner("S9.9", 12),
                ]
                candidate = sheet_number(lines, W, H)
                self.assertEqual(
                    (candidate.number, candidate.source), ("S3.1", "label")
                )
        same_line = [line("SHEET NO: S-401", 0.8 * W, 0.9 * H, 10)]
        self.assertEqual(sheet_number(same_line, W, H).number, "S-401")

    def test_references_and_notes_are_rejected(self):
        for text in (
            "SEE 3/S501",
            "3/S501",
            "REFER TO S-301 FOR TYPICAL REINFORCING",
            "SIM S2.1",
            "DETAIL 4 S501",
            "TYP S-101",
            "SEE 790",
            "SEC 12",
            "SIM 3",
        ):
            with self.subTest(text=text):
                self.assertEqual(sheet_number_candidates([corner(text)], W, H), [])

    def test_s0_and_zero_sheets_are_false_positives(self):
        for text in ("S0", "S00", "S-0", "S 0"):
            with self.subTest(text=text):
                self.assertIsNone(sheet_number([corner(text)], W, H))
        self.assertEqual(sheet_number([corner("S0.1")], W, H).number, "S0.1")
        self.assertEqual(sheet_number([corner("S001")], W, H).number, "S001")

    def test_unlabelled_numbers_in_the_upper_right_drawing_area_are_references(self):
        for y in (0.1, 0.4, 0.65):
            with self.subTest(y=y):
                self.assertEqual(
                    sheet_number_candidates([line("SP326", 0.84 * W, y * H, 10)], W, H),
                    [],
                )
        self.assertEqual(
            sheet_number([line("SP326", 0.84 * W, 0.72 * H, 10)], W, H).number, "SP326"
        )
        self.assertEqual(sheet_number([corner("S 101")], W, H).number, "S 101")

    def test_a_number_far_from_the_title_block_needs_a_label(self):
        self.assertIsNone(sheet_number([line("S-101", 0.3 * W, 0.3 * H, 10)], W, H))
        lines = [
            line("SHEET", 0.3 * W, 0.3 * H, 8),
            line("S-101", 0.3 * W, 0.3 * H + 12, 10),
        ]
        self.assertEqual(sheet_number(lines, W, H).number, "S-101")

    def test_no_text_means_no_sheet_number(self):
        self.assertIsNone(sheet_number([], W, H))

    def test_scores_and_sources(self):
        lines = [
            corner("S-201", 24),
            line("SHEET NO", 0.3 * W, 0.3 * H, 8),
            line("S-101", 0.3 * W, 0.3 * H + 12, 12),
            line("S-301", 0.75 * W, 0.75 * H, 12),
            line("S-401", 0.1 * W, 0.9 * H, 12),
            line("SHEET NO: S-501", 0.75 * W, 0.3 * H, 12),
        ]
        found = {
            c.number: (round(c.score, 6), c.source)
            for c in sheet_number_candidates(lines, W, H)
        }
        self.assertEqual(
            found,
            {
                "S-201": (5.0, "title_block"),
                "S-101": (5.0, "label"),
                "S-301": (4.0, "title_block"),
                "S-401": (3.0, "title_block"),
                "S-501": (5.0, "label"),
            },
        )

    def test_a_title_that_starts_with_sheet_is_not_a_label(self):
        lines = [
            line("SHEET METAL NOTES", 0.3 * W, 0.3 * H, 8),
            line("S-101", 0.3 * W, 0.3 * H + 12, 10),
        ]
        self.assertIsNone(sheet_number(lines, W, H))

    def test_labels_beside_the_number_and_on_the_same_line(self):
        beside = [
            line("SHEET NO", 0.3 * W, 0.3 * H, 10),
            line("S-501", 0.3 * W + 80, 0.3 * H, 10),
        ]
        candidate = sheet_number(beside, W, H)
        self.assertEqual((candidate.number, candidate.source), ("S-501", "label"))
        inline = sheet_number([line("SHEET NO: S-401", 0.3 * W, 0.3 * H, 10)], W, H)
        self.assertEqual((inline.number, inline.source), ("S-401", "label"))

    def test_the_title_block_is_the_lower_right_corner_and_the_bottom_strip(self):
        for x, y, found in (
            (0.70, 0.70, True),
            (0.69, 0.75, False),
            (0.75, 0.69, False),
            (0.10, 0.80, True),
            (0.10, 0.79, False),
        ):
            with self.subTest(x=x, y=y):
                candidates = sheet_number_candidates(
                    [line("S-101", x * W, y * H)], W, H
                )
                self.assertEqual(bool(candidates), found)
        for width, height in ((0.0, H), (W, 0.0)):
            with self.subTest(width=width, height=height):
                self.assertEqual(
                    sheet_number_candidates([corner("S-101")], width, height), []
                )

    def test_a_label_reaches_only_the_number_right_below_or_beside_it(self):
        for dx, dy, found in (
            (0.0, 40.0, True),
            (0.0, 40.5, False),
            (59.0, 14.0, True),
            (60.5, 14.0, False),
            (-49.0, 14.0, True),
            (-50.5, 14.0, False),
            (0.0, -14.0, False),
            (40.0, 0.0, True),
            (100.0, 0.0, True),
            (100.5, 0.0, False),
            (60.0, 9.9, True),
            (60.0, -10.0, True),
            (60.0, -10.5, False),
            (-32.0, -1.0, False),
        ):
            with self.subTest(dx=dx, dy=dy):
                lines = [
                    line("SHEET", 300.0, 300.0, width=40.0),
                    line("S-101", 300.0 + dx, 300.0 + dy, width=30.0),
                ]
                self.assertEqual(sheet_number(lines, W, H) is not None, found)

    def test_candidates_carry_their_box_and_score_order(self):
        lines = [line("S-101", 0.1 * W, 0.85 * H, 10), corner("S-201", 30)]
        candidates = sheet_number_candidates(lines, W, H)
        self.assertEqual([c.number for c in candidates], ["S-201", "S-101"])
        self.assertGreater(candidates[0].score, candidates[1].score)
        self.assertEqual(candidates[0].bbox[:2], (0.88 * W, 0.93 * H))


class ConsistentSheetNumberTests(unittest.TestCase):
    def candidate(self, number, x, y, score=3.0, source="title_block"):
        return SheetCandidate(
            number, (x * W, y * H, x * W + 40, y * H + 20), score, source
        )

    def centred(self, number, width, height, x, y, score=3.0):
        box = (x * width - 20, y * height - 10, x * width + 20, y * height + 10)
        return SheetCandidate(number, box, score, "title_block")

    def test_the_best_candidate_of_a_single_page_is_taken(self):
        best = self.candidate("S-101", 0.9, 0.95, score=5.0)
        second = self.candidate("S-102", 0.5, 0.95)
        self.assertEqual(consistent_sheet_numbers([(W, H, [best, second])]), [best])

    def test_a_number_may_be_a_little_off_the_common_location(self):
        common = [(W, H, [self.centred(f"S10{i}", W, H, 0.8, 0.9)]) for i in range(3)]
        for dx, dy, kept in (
            (0.04, 0.0, True),
            (0.0, 0.04, True),
            (-0.04, 0.0, True),
            (0.0, -0.04, True),
            (0.08, 0.0, False),
            (0.0, -0.08, False),
        ):
            with self.subTest(dx=dx, dy=dy):
                moved = self.centred("S200", W, H, 0.8 + dx, 0.9 + dy)
                chosen = consistent_sheet_numbers([*common, (W, H, [moved])])
                self.assertEqual(chosen[3], moved if kept else None)
                self.assertEqual(chosen[0].number, "S100")

    def test_two_equal_places_among_many_are_no_common_location(self):
        places = [(0.1 * i, 0.9) for i in range(1, 8)]
        pages = [
            (W, H, [self.centred(f"S10{i}", W, H, x, y)])
            for i, (x, y) in enumerate([*places, places[0]])
        ]
        chosen = consistent_sheet_numbers(pages)
        self.assertEqual([c.number for c in chosen], [f"S10{i}" for i in range(8)])

    def test_labelled_numbers_neither_count_as_repeats_nor_are_dropped(self):
        for sources, numbers in (
            (("label", "label", "title_block"), ["S1", "S1", "S1", "S2", "S3"]),
            (("title_block",) * 3 + ("label",), [None, None, None, "S1", "S2", "S3"]),
        ):
            with self.subTest(sources=sources):
                pages = [
                    [self.candidate("S1", 0.9, 0.95, source=source)]
                    for source in sources
                ]
                pages += [[self.candidate(n, 0.9, 0.95)] for n in ("S2", "S3")]
                chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
                self.assertEqual([c and c.number for c in chosen], numbers)

    def test_pages_follow_the_dominant_location(self):
        pages = [
            [self.candidate("S101", 0.9, 0.95)],
            [self.candidate("S102", 0.9, 0.95)],
            [
                self.candidate("S501", 0.75, 0.10, score=3.5),
                self.candidate("S103", 0.9, 0.95, score=3.0),
            ],
            [self.candidate("S104", 0.9, 0.951)],
        ]
        chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
        self.assertEqual([c.number for c in chosen], ["S101", "S102", "S103", "S104"])

    def test_off_location_numbers_are_dropped_unless_labelled_and_the_best_near_one_wins(
        self,
    ):
        pages = [
            [self.candidate("S101", 0.9, 0.95)],
            [self.candidate("S102", 0.9, 0.95)],
            [self.candidate("S103", 0.9, 0.95)],
            [self.candidate("S9", 0.2, 0.2)],
            [self.candidate("S8", 0.3, 0.3, source="label")],
            [
                self.candidate("S10X", 0.9, 0.95, score=2.0),
                self.candidate("S105", 0.9, 0.95, score=3.0),
            ],
        ]
        chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
        self.assertEqual(
            [None if c is None else c.number for c in chosen],
            ["S101", "S102", "S103", None, "S8", "S105"],
        )

    def test_scattered_numbers_have_no_dominant_location(self):
        pages = [
            [self.candidate("S101", 0.9, 0.95)],
            [self.candidate("S102", 0.2, 0.9)],
            [self.candidate("S103", 0.75, 0.1)],
        ]
        chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
        self.assertEqual([c.number for c in chosen], ["S101", "S102", "S103"])

    def test_a_number_on_less_than_half_of_the_pages_is_kept(self):
        for numbers in (
            ["S1", "S1", "S2", "S3", "S4", "S5"],
            ["S1", "S1", "S1", "S2", "S3", "S4", "S5", "S6"],
        ):
            with self.subTest(numbers=numbers):
                pages = [[self.candidate(number, 0.9, 0.95)] for number in numbers]
                chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
                self.assertEqual([c.number for c in chosen], numbers)

    def test_a_number_repeated_on_most_pages_is_dropped_unless_labelled(self):
        pages = [[self.candidate("S1", 0.9, 0.95)] for _ in range(4)]
        self.assertEqual(
            consistent_sheet_numbers([(W, H, page) for page in pages]), [None] * 4
        )
        labelled = [[self.candidate("S1", 0.9, 0.95, source="label")] for _ in range(4)]
        self.assertEqual(
            [
                c.number
                for c in consistent_sheet_numbers([(W, H, page) for page in labelled])
            ],
            ["S1"] * 4,
        )

    def test_two_pages_are_too_few_for_a_common_location(self):
        pages = [
            [self.candidate("S1", 0.9, 0.9)],
            [self.candidate("S2", 0.2, 0.9)],
        ]
        chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
        self.assertEqual([c.number for c in chosen], ["S1", "S2"])

    def test_a_number_on_half_of_the_pages_is_dropped(self):
        numbers = ["S1", "S1", "S1", "S2", "S3", "S4"]
        pages = [[self.candidate(number, 0.9, 0.95)] for number in numbers]
        chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
        self.assertEqual(
            [None if c is None else c.number for c in chosen],
            [None, None, None, "S2", "S3", "S4"],
        )

    def test_the_common_location_is_a_share_of_each_page_size(self):
        small = (1224.0, 792.0)
        pages = [
            (W, H, [self.centred("S10", W, H, 0.9, 0.95)]),
            (H, W, [self.centred("S11", H, W, 0.9, 0.95)]),
            (
                *small,
                [
                    self.centred("S92", *small, 0.75, 0.75, score=3.5),
                    self.centred("S12", *small, 0.9, 0.95),
                ],
            ),
        ]
        self.assertEqual(
            [c.number for c in consistent_sheet_numbers(pages)], ["S10", "S11", "S12"]
        )

    def test_an_empty_page_among_numbered_pages_stays_without_a_number(self):
        pages = [
            [self.candidate("S1", 0.9, 0.95)],
            [],
            [self.candidate("S2", 0.9, 0.95)],
            [self.candidate("S3", 0.2, 0.2, source="label")],
        ]
        chosen = consistent_sheet_numbers([(W, H, page) for page in pages])
        self.assertEqual(
            [None if c is None else c.number for c in chosen], ["S1", None, "S2", "S3"]
        )
        self.assertEqual(consistent_sheet_numbers([(W, H, [])] * 3), [None, None, None])

    def test_single_pages_and_empty_pages(self):
        self.assertEqual(consistent_sheet_numbers([]), [])
        self.assertEqual(consistent_sheet_numbers([(W, H, [])]), [None])
        only = self.candidate("S7", 0.2, 0.2)
        self.assertEqual(consistent_sheet_numbers([(W, H, [only])]), [only])


class ScaleTests(unittest.TestCase):
    def test_scale_labels(self):
        cases = {
            '1/8"=1\'-0"': ('1/8"=1\'-0"', 0.125, 12.0),
            '3/16" = 1\'-0"': ('3/16"=1\'-0"', 0.1875, 12.0),
            '1/4" = 1\' - 0"': ('1/4"=1\'-0"', 0.25, 12.0),
            "3/4” = 1\u2019-0”": ('3/4"=1\'-0"', 0.75, 12.0),
            '1 1/2"=1\'-0"': ('1 1/2"=1\'-0"', 1.5, 12.0),
            '1" = 20\'-0"': ("1\"=20'", 1.0, 240.0),
            "NTS": ("NTS", None, None),
            "N.T.S.": ("NTS", None, None),
            "NOT TO SCALE": ("NTS", None, None),
            "GRAPHIC SCALE": ("graphic", None, None),
        }
        for text, (label, sf1, sf2) in cases.items():
            with self.subTest(text=text):
                (hit,) = parse_scale_label(text)
                self.assertEqual((hit[0], hit[1], hit[2]), (label, sf1, sf2))
        self.assertEqual(parse_scale_label('12" CONC SLAB'), [])
        self.assertEqual(parse_scale_label('0"=1\'-0"'), [])
        self.assertEqual(parse_scale_label('1/0"=1\'-0"'), [])
        self.assertEqual(parse_scale_label("1\"=0'"), [])
        self.assertEqual(parse_scale_label("TENTS"), [])

    def test_one_inch_to_the_foot_is_one_scale(self):
        self.assertEqual(parse_scale_label('1"=1\'-0"'), [('1"=1\'-0"', 1.0, 12.0)])
        lines = [
            line("FOUNDATION PLAN", 200, 900, 18),
            line('SCALE: 1" = 1\'-0"', 200, 922, 9),
        ]
        resolved = plan_scale(scale_candidates(lines))
        self.assertEqual(
            (resolved.status, resolved.candidate.label), ("resolved", '1"=1\'-0"')
        )
        self.assertEqual(parse_scale_label("1\"=10'"), [("1\"=10'", 1.0, 120.0)])

    def test_hyphenated_mixed_fractions(self):
        self.assertEqual(
            parse_scale_label('SCALE: 1-1/2"=1\'-0"'), [('1 1/2"=1\'-0"', 1.5, 12.0)]
        )
        self.assertEqual(
            parse_scale_label('3-1/2" = 1\'-0"'),
            [('3 1/2"=1\'-0"', 3.5, 12.0), ('1/2"=1\'-0"', 0.5, 12.0)],
        )

    def test_a_view_number_beside_the_scale_is_never_read_as_part_of_it(self):
        for fraction in ("1/8", "1/4", "3/32", "3/16"):
            scale = f'{fraction}" = 1\'-0"'
            for texts in (
                (("FOUNDATION PLAN", 200, 900), ("1", 200, 922), (scale, 215, 922)),
                (("FOUNDATION PLAN", 200, 900), (f"SCALE: 1 {scale}", 200, 922)),
                ((f"FOUNDATION PLAN: 1 {scale}", 200, 922),),
                ((f"FOUNDATION PLAN (1 {scale})", 200, 922),),
                ((f"1 {scale}", 200, 922),),
            ):
                with self.subTest(fraction=fraction, texts=texts):
                    lines = text_lines(
                        [
                            (text, left, top, left + 5 * len(text), top + 10)
                            for text, left, top in texts
                        ]
                    )
                    candidates = scale_candidates(lines)
                    self.assertIn(f'{fraction}"=1\'-0"', [c.label for c in candidates])
                    plan = plan_scale(candidates)
                    self.assertEqual((plan.status, plan.candidate), ("ambiguous", None))

    def test_only_standard_scales_are_read_without_asking(self):
        standard = {
            '1/32" = 1\'-0"': (1 / 32, 12.0),
            '1/16" = 1\'-0"': (1 / 16, 12.0),
            '3/32" = 1\'-0"': (3 / 32, 12.0),
            '1/8" = 1\'-0"': (1 / 8, 12.0),
            '3/16" = 1\'-0"': (3 / 16, 12.0),
            '1/4" = 1\'-0"': (1 / 4, 12.0),
            '3/8" = 1\'-0"': (3 / 8, 12.0),
            '1/2" = 1\'-0"': (1 / 2, 12.0),
            '3/4" = 1\'-0"': (3 / 4, 12.0),
            '1" = 1\'-0"': (1.0, 12.0),
            '1 1/2" = 1\'-0"': (1.5, 12.0),
            '3" = 1\'-0"': (3.0, 12.0),
            '6" = 1\'-0"': (6.0, 12.0),
            '12" = 1\'-0"': (12.0, 12.0),
            "1\" = 200'": (1.0, 2400.0),
        } | {f"1\" = {feet}'": (1.0, feet * 12.0) for feet in range(10, 101, 10)}
        for text, ratio in standard.items():
            for title, status in (("FOUNDATION PLAN", "resolved"), ("NOTES", "sheet")):
                with self.subTest(text=text, title=title):
                    plan = plan_scale(
                        scale_candidates([line(title, 200, 900), line(text, 200, 914)])
                    )
                    self.assertEqual(plan.status, status)
                    self.assertEqual((plan.candidate.sf1, plan.candidate.sf2), ratio)
        for text in (
            '5/8" = 1\'-0"',
            '11/8" = 1\'-0"',
            '1 1/4" = 1\'-0"',
            '2" = 1\'-0"',
            '0.2" = 1\'-0"',
            "1\" = 15'",
            "1\" = 110'",
        ):
            for title in ("FOUNDATION PLAN", "NOTES"):
                with self.subTest(text=text, title=title):
                    plan = plan_scale(
                        scale_candidates([line(title, 200, 900), line(text, 200, 914)])
                    )
                    self.assertEqual((plan.status, plan.candidate), ("ambiguous", None))
        detail = [line("TYPICAL DETAIL", 200, 900), line('2" = 1\'-0"', 200, 914)]
        self.assertEqual(plan_scale(scale_candidates(detail)).status, "no_plan_view")

    def test_a_decimal_point_or_feet_before_the_inches_are_never_dropped(self):
        for text, readings in {
            '.6" = 1\'-0"': [('.6"=1\'-0"', 0.6, 12.0)],
            '.12" = 1\'-0"': [('.12"=1\'-0"', 0.12, 12.0)],
            '.3" = 1\'-0"': [('.3"=1\'-0"', 0.3, 12.0)],
            ".1\" = 20'": [(".1\"=20'", 0.1, 240.0)],
            "0.1\" = 20'": [("0.1\"=20'", 0.1, 240.0)],
            "5'-6\" = 1'-0\"": [
                ("5'-6\"=1'-0\"", 66.0, 12.0),
                ('6"=1\'-0"', 6.0, 12.0),
            ],
            "5' 6\" = 1'-0\"": [
                ("5'-6\"=1'-0\"", 66.0, 12.0),
                ('6"=1\'-0"', 6.0, 12.0),
            ],
            "5 FT 6 IN = 1 FT": [
                ("5'-6\"=1'-0\"", 66.0, 12.0),
                ('6"=1\'-0"', 6.0, 12.0),
            ],
            "5'-1/2\" = 1'-0\"": [
                ("5'-1/2\"=1'-0\"", 60.5, 12.0),
                ('1/2"=1\'-0"', 0.5, 12.0),
            ],
            "5'-1\" = 20'": [
                ("5'-1\"=20'", 61.0, 240.0),
                ("1\"=20'", 1.0, 240.0),
            ],
        }.items():
            for prefix in ("", "SCALE: ", "SCALE"):
                with self.subTest(text=text, prefix=prefix):
                    self.assertEqual(parse_scale_label(prefix + text), readings)
                    for title in ("FOUNDATION PLAN", "NOTES"):
                        plan = plan_scale(
                            scale_candidates(
                                [
                                    line(title, 200, 900),
                                    line(prefix + text, 200, 914),
                                ]
                            )
                        )
                        self.assertEqual(
                            (plan.status, plan.candidate), ("ambiguous", None)
                        )

    def test_a_decimal_scale_without_its_leading_zero_is_the_same_scale(self):
        for text in ('.5" = 1\'-0"', '0.5" = 1\'-0"'):
            with self.subTest(text=text):
                self.assertEqual(
                    [reading[1:] for reading in parse_scale_label(text)], [(0.5, 12.0)]
                )

    def test_dots_feet_and_zero_feet_that_are_no_part_of_the_value_change_nothing(self):
        six = ('6"=1\'-0"', 6.0, 12.0)
        twenty = ("1\"=20'", 1.0, 240.0)
        for text, readings in {
            'SCALE...6" = 1\'-0"': [six],
            "SCALE...1\" = 20'": [twenty],
            "0'-6\" = 1'-0\"": [six],
            '1"=20\' 6"=1\'-0"': [six, twenty],
            "1/8\" = 1' - 1\"=20'": [('1/8"=1\'-0"', 0.125, 12.0), twenty],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), readings)

    def test_text_after_the_feet_that_is_no_inch_value_keeps_the_scale(self):
        twenty = ("1\"=20'", 1.0, 240.0)
        eighth = ('1/8"=1\'-0"', 0.125, 12.0)
        for text, hit in (
            ('SCALE: 1"=20\' 24"x36"', twenty),
            ('SCALE: 1"=20\' 24" X 36"', twenty),
            ("SCALE: 1\"=20' 24X36", twenty),
            ('SCALE: 1"=20\' 8 1/2"x11"', twenty),
            ("SCALE: 1\"=20' 3 INTERIOR ELEVATIONS", twenty),
            ("SCALE: 1\"=20' 3 FOUNDATION PLAN", twenty),
            ("SCALE: 1\"=20'-30'", twenty),
            ("SCALE: 1\"=20'-8'", twenty),
            ('SCALE: 1/8"=1\' 11"x17"', eighth),
            ("SCALE: 1/8\"=1'-2ND FLOOR", eighth),
            ("SCALE: 1/8\"=1'-0 2 FOUNDATION PLAN", eighth),
            ('SCALE: 1/8"=1\' 0 24"x36"', eighth),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [hit])

    def test_a_number_that_may_belong_to_the_title_leaves_the_scale_open(self):
        eighth = ('1/8"=1\'-0"', 0.125, 12.0)
        for text, whole in (
            ('FOUNDATION PLAN - AREA 1 1/8" = 1\'-0"', 1),
            ('FOUNDATION PLAN - AREA 2 - 1/8" = 1\'-0"', 2),
            ('ROOF PLAN #1 1/8" = 1\'-0"', 1),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    parse_scale_label(text),
                    [(f'{whole} 1/8"=1\'-0"', whole + 0.125, 12.0), eighth],
                )
                plan = plan_scale(scale_candidates([line(text, 200, 900)]))
                self.assertEqual((plan.status, plan.candidate), ("ambiguous", None))

    def plan_of(self, text, title):
        return plan_scale(
            scale_candidates([line(title, 200, 900), line(text, 200, 914)])
        )

    def test_a_clear_mixed_number_is_read_with_any_dash(self):
        for dash in ("-", "\u2011", "\u2013", "\u2014", "\u2212"):
            for text in (
                f'1{dash}1/2" = 1\'-0"',
                f'SCALE: 1 {dash} 1/2" = 1\'-0"',
                f'1{dash}1/2" = 1\'{dash}0"',
            ):
                with self.subTest(text=ascii(text)):
                    self.assertEqual(
                        parse_scale_label(text), [('1 1/2"=1\'-0"', 1.5, 12.0)]
                    )
            for text in (f'1/8"=1\'{dash}10"', f'1"=20\'{dash}6"'):
                with self.subTest(text=ascii(text)):
                    self.assertEqual(parse_scale_label(text), [])

    def test_a_number_directly_before_a_part_of_the_scale_makes_the_app_ask(self):
        foot, twenty = '" = 1\'-0"', "\" = 20'"
        for inches, scale in (
            *(
                (inches, foot)
                for inches in (
                    *("1.1/2", "1. 1/2", "1,1/2", "1, 1/2", "1&1/2", "1 & 1/2"),
                    *("1 and 1/2", "1 AND 1/2", "1and1/2", "1+1/2", "1_1/2"),
                    *("1--1/2", "1 -- 1/2", "1/1/2", "0.1/2", "1\u20101/2"),
                    *("1 .5", "1 .25", "1 0.5", "1-.5", "1-0.5", "1\u2013.5"),
                    *("1,.5", "1 and .5", "1/.5", "0 .5", "12 .5"),
                    *("1/1 6", "1 /1 6", "3/1 6", "1/1-6", "1\u204412", "1\u221512"),
                    *("0,6", "0, 6", "0. 6"),
                )
            ),
            *((i, twenty) for i in ("1/1", "1/2 1", "0,1", "0. 1", "1 .1", "1 0.1")),
        ):
            for prefix in ("", "SCALE: ", "SCALE", "Scale"):
                text = f"{prefix}{inches}{scale}"
                with self.subTest(text=ascii(text)):
                    ((label, sf1, sf2),) = parse_scale_label(text)
                    self.assertEqual((sf1, sf2), (None, None))
                    written = inches.replace("\u2013", "-")
                    self.assertTrue(label.startswith(f'{written}"='), label)
                    for title in ("FOUNDATION PLAN", "NOTES"):
                        plan = self.plan_of(text, title)
                        self.assertEqual(
                            (plan.status, plan.candidate), ("ambiguous", None)
                        )

    def test_an_unclear_scale_beside_a_clear_one_still_makes_the_app_ask(self):
        for title in ("FOUNDATION PLAN", "NOTES"):
            lines = [
                line(title, 200, 900),
                line('1.1/2" = 1\'-0"', 200, 914),
                line(title, 1200, 900),
                line('1/4" = 1\'-0"', 1200, 914),
            ]
            for order in (lines, lines[::-1]):
                with self.subTest(title=title, first=order[0].text):
                    plan = plan_scale(scale_candidates(order))
                    self.assertEqual((plan.status, plan.candidate), ("ambiguous", None))

    def test_common_clear_scales_are_read_without_asking(self):
        quarter = ('1/4"=1\'-0"', 0.25, 12.0)
        half = ('1 1/2"=1\'-0"', 1.5, 12.0)
        twenty = ("1\"=20'", 1.0, 240.0)
        for text, hit in (
            ('1/4" = 1\'-0"', quarter),
            ("1/4\"=1'", quarter),
            ("1/4 IN. = 1 FT.", quarter),
            ("1/4''=1'-0''", quarter),
            ("1/4\u201d = 1\u2019\u20130\u201d", quarter),
            ('Scale 1/4" = 1\'-0"', quarter),
            ('3/32" = 1\'-0"', ('3/32"=1\'-0"', 0.09375, 12.0)),
            ('1 1/2" = 1\'-0"', half),
            ('1-1/2" = 1\'-0"', half),
            ('SCALE: 1 1/2"=1\'-0"', half),
            ('1.5" = 1\'-0"', ('1.5"=1\'-0"', 1.5, 12.0)),
            ('0.25" = 1\'-0"', ('0.25"=1\'-0"', 0.25, 12.0)),
            ("1\"=20'", twenty),
            ("1\" = 20'", twenty),
            ('1" = 20\'-0"', twenty),
            ("1 IN = 20 FT", twenty),
            ('3" = 1\'-0"', ('3"=1\'-0"', 3.0, 12.0)),
            ("AT 8' AFF 1/4\" = 1'-0\"", quarter),
            ("AT 8' AFF 1\" = 20'", twenty),
            ('24"x36" 1/4" = 1\'-0"', quarter),
            ('24" X 36" 1/4" = 1\'-0"', quarter),
            ('24X36 1/4" = 1\'-0"', quarter),
            ('SHEET A1, 1/4" = 1\'-0"', quarter),
            ('NO. 3: 1/4" = 1\'-0"', quarter),
            ('(3) 1/4" = 1\'-0"', quarter),
            ('SHEET 3 | 1/4" = 1\'-0"', quarter),
            ('SHEET 3; 1/4" = 1\'-0"', quarter),
            ("S-101 1\" = 20'", twenty),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(parse_scale_label(text), [hit])
                for title, status in (("ROOF PLAN", "resolved"), ("NOTES", "sheet")):
                    plan = self.plan_of(text, title)
                    self.assertEqual(
                        (plan.status, plan.candidate.label), (status, hit[0])
                    )
        self.assertEqual(self.plan_of("NTS", "ROOF PLAN").status, "nts")
        self.assertEqual(self.plan_of("N.T.S.", "NOTES").status, "none")

    def test_several_clear_scales_on_one_line_stay_apart(self):
        eighth = ('1/8"=1\'-0"', 0.125, 12.0)
        quarter = ('1/4"=1\'-0"', 0.25, 12.0)
        twenty = ("1\"=20'", 1.0, 240.0)
        for text, hits in (
            ('1/8" = 1\'-0", 1/4" = 1\'-0"', [eighth, quarter]),
            ("1/8\" = 1'-0, 1/4\" = 1'-0", [eighth, quarter]),
            ("1/8\" = 1'-0 / 1/4\" = 1'-0", [eighth, quarter]),
            ("1/8\" = 1', 1/4\" = 1'", [eighth, quarter]),
            ("1/8\" = 1'-0, 1\" = 20'", [eighth, twenty]),
            ('1" = 20\'-0, 1/4" = 1\'-0"', [quarter, twenty]),
            ('1/8" = 1\'-0" AND 1" = 20\'-0"', [eighth, twenty]),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), hits)

    def test_a_number_after_another_scale_is_not_part_of_that_scale(self):
        self.assertEqual(
            parse_scale_label('1" = 20\' 2, 1/4" = 1\'-0"'),
            [('2, 1/4"=1\'-0"', None, None), ("1\"=20'", 1.0, 240.0)],
        )

    def test_one_scale_text_is_one_candidate(self):
        for text, hits in (
            ('1" = 1\'-0"', [('1"=1\'-0"', 1.0, 12.0)]),
            ('1/1" = 1\'-0"', [('1/1"=1\'-0"', 1.0, 12.0)]),
            ('0,1" = 1\'-0"', [('0,1"=1\'-0"', None, None)]),
            ("1\" = 1.0'", [("1\"=1'", 1.0, 12.0)]),
            ("1\" = 0.5'", [("1\"=0.5'", 1.0, 6.0)]),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), hits)

    def test_a_number_inside_a_word_is_not_part_of_the_scale(self):
        text = 'FOUNDATION PLAN A1 1/8" = 1\'-0"'
        self.assertEqual(parse_scale_label(text), [('1/8"=1\'-0"', 0.125, 12.0)])
        plan = plan_scale(scale_candidates([line(text, 200, 900)]))
        self.assertEqual(
            (plan.status, plan.candidate.label), ("resolved", '1/8"=1\'-0"')
        )

    def assert_asks(self, text):
        plan = self.plan_of(text, "FOUNDATION PLAN")
        self.assertEqual((plan.status, plan.candidate), ("ambiguous", None))
        loose = self.plan_of(text, "NOTES")
        self.assertIn(loose.status, ("ambiguous", "none"))
        self.assertIsNone(loose.candidate)

    def test_a_number_glued_to_a_word_of_two_letters_makes_the_app_ask(self):
        foot = '" = 1\'-0"'
        for text, labels in (
            ("FOUNDATION PLAN1 1/2", ("1 1/2", "1/2")),
            ("DETAIL1 1/2", ("1 1/2", "1/2")),
            ("PLAN1-1/2", ("1 1/2", "1/2")),
            ("Plan12 1/8", ("12 1/8", "1/8")),
            ("AD1 1/8", ("1 1/8", "1/8")),
            ("PLAN1, 1/2", ("1, 1/2",)),
            ("PLAN1.1/2", ("1.1/2",)),
            ("PLAN1 .5", ("1 .5",)),
            ("PLAN5'-6", ("5'-6", "6")),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    [hit[0] for hit in parse_scale_label(text + foot)],
                    [f'{label}"=1\'-0"' for label in labels],
                )
                self.assert_asks(text + foot)

    def test_a_number_glued_to_one_letter_is_a_sheet_name(self):
        for text in ("A1 1/8", "A12 1/8", "SHEET A1 1/8", "A1, 1/8", "A1-1/8"):
            with self.subTest(text=text):
                self.assertEqual(
                    parse_scale_label(f'{text}" = 1\'-0"'),
                    [('1/8"=1\'-0"', 0.125, 12.0)],
                )

    def test_a_mark_between_the_whole_number_and_the_fraction_makes_the_app_ask(self):
        for inches in (
            *('1"1/2', "1;1/2", "1:1/2", "1#1/2", "1\u00b01/2", "1|1/2", "1@1/2"),
            *("1%1/2", "1=1/2", "1)1/2", "1(1/2", "1''1/2", "1 ;1/2", '1 "1/2'),
            *('1" 1/2', "1'' 1/2", '1 " 1/2', '1"  1/2', '1"-1/2', '1" - 1/2'),
            *('1", 1/2', '1";1/2', "1;-1/2", "1 IN 1/2", "1 INCH 1/2", "1 IN;1/2"),
            *("8'-6\" 1/2", "8'-0\" 1/2", "1[1/2", "1]1/2", "1{1/2", "1}1/2"),
            *("1-''1/2", '1-"1/2'),
            *('1"1.5', '1" .5', '24" X 36"1/4', '24"X36"1/4'),
        ):
            for prefix in ("", "SCALE: ", "SCALE"):
                text = f'{prefix}{inches}" = 1\'-0"'
                with self.subTest(text=ascii(text)):
                    ((label, sf1, sf2),) = parse_scale_label(text)
                    self.assertEqual((sf1, sf2), (None, None))
                    self.assertTrue(inches.endswith(label.split('"=1')[0]), label)
                    self.assert_asks(text)

    def test_a_sheet_size_or_a_separated_number_before_the_scale_stays_clear(self):
        for text in (
            *('24" X 36"', '24" x 36"', '24"X36"', '24" \u00d7 36"', "24X36"),
            *('24" X 36",', '24" X 36" -', "24 IN X 36 IN", "24 INCHES X 36 INCHES"),
            *('11" X 8.5"', '11" X 8 1/2"', "SHEET 3;", "SHEET 3:", "SHEET 3 #"),
            *("SHEET 3 |", "(3)", "SCALE 1:48 =", '12" SLAB', "24X36,"),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(
                    parse_scale_label(f'{text} 1/4" = 1\'-0"'),
                    [('1/4"=1\'-0"', 0.25, 12.0)],
                )
        for text in ("DETAIL 3 (", "SCALE 1:48 (", "NO. 3: [", "NO. 3 {"):
            with self.subTest(text=text):
                self.assertEqual(
                    parse_scale_label(f'{text}1/4" = 1\'-0"'),
                    [('1/4"=1\'-0"', 0.25, 12.0)],
                )

    def test_a_scale_glued_to_the_scale_before_it_stays_clear(self):
        eighth = ('1/8"=1\'-0"', 0.125, 12.0)
        twenty = ("1\"=20'", 1.0, 240.0)
        for text, hits in (
            ('1/8"=1\'-0"', [eighth]),
            ('1/8"=1\'-0";', [eighth]),
            ('1/8"=1\'-0" ', [eighth]),
            ('1/8" = 1 FOOT 0 INCHES ', [eighth]),
            ('1"=20\'-0"', [twenty]),
            ("1\"=20'", [twenty]),
        ):
            with self.subTest(text=text):
                self.assertCountEqual(
                    parse_scale_label(text + '1/4"=1\'-0"'),
                    [*hits, ('1/4"=1\'-0"', 0.25, 12.0)],
                )

    def test_scales_written_with_whole_words_are_read(self):
        quarter = ('1/4"=1\'-0"', 0.25, 12.0)
        half = ('1 1/2"=1\'-0"', 1.5, 12.0)
        twenty = ("1\"=20'", 1.0, 240.0)
        for text, hit in (
            ("1 INCH = 20 FEET", twenty),
            ("1 inch = 20 feet", twenty),
            ("SCALE: 1 INCH = 20'", twenty),
            ('1" = 20 FEET', twenty),
            ("1 INCH = 20 FEET 0 INCHES", twenty),
            ("1 INCH = 20 FEET.", twenty),
            ("1 INCH = 1 FOOT", ('1"=1\'-0"', 1.0, 12.0)),
            ('1/4" = 1 FOOT', quarter),
            ("1/4 INCH = 1 FOOT", quarter),
            ("1/4 INCH = 1'-0\"", quarter),
            ("1/4 INCH = 1 FOOT-0 INCHES", quarter),
            ("1 1/2 INCHES = 1 FOOT", half),
            ("1-1/2 INCHES = 1 FOOT", half),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [hit])
                plan = self.plan_of(text, "ROOF PLAN")
                self.assertEqual(
                    (plan.status, plan.candidate.label), ("resolved", hit[0])
                )

    def test_words_that_are_not_exactly_inch_or_foot_are_not_read(self):
        for text in (
            "1 INCHS = 20 FEET",
            "1 INCH = 20 FEETS",
            '1/4" = 1 FOOTING',
            '1/4" = 1 FOOTER',
            "1 INCH = 20 FEET 6 INCHES",
            "1 INCH = 20 FEET 6 INCH",
            "1 INCH = 20 FEET-6 INCHES",
            "1 INCH = 20 FEET, 6 INCHES",
            "1 INCH = 20 FEET AND 6 INCHES",
            "1 INCH = 20 FEET & 6 1/2 INCHES",
            "1/4 INCH = 1 FOOT 3/4 INCH",
            "1\"=20' 6 INCHES",
            "ONE INCH = 20 FEET",
            "1 INCH EQUALS 20 FEET",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [])

    def test_an_unclear_number_before_a_worded_scale_makes_the_app_ask(self):
        for text in (
            "1 AND 1/2 INCHES = 1 FOOT",
            "1 INCH 1/2 INCH = 1 FOOT",
            "PLAN1 1/2 INCHES = 1 FOOT",
            "5 FEET 6 INCHES = 1 FOOT",
            "5 FEET, 6 INCHES = 1 FOOT",
            "5 FEET AND 6 INCHES = 1 FOOT",
            "5 FEET & 6 INCHES = 1 FOOT",
            "5', 6 INCHES = 1 FOOT",
            "5', 6\" = 1 FOOT",
            "5' AND 6 INCHES = 1 FOOT",
            "0.1 INCH = 20 FEET",
            "1 INCH = 15 FEET",
        ):
            with self.subTest(text=text):
                self.assert_asks(text)

    def test_a_number_written_as_a_word_before_the_scale_makes_the_app_ask(self):
        for text in (
            "ONE AND 1/2 INCH = 1 FOOT",
            "One and 1/2 inches = 1 foot",
            "ONE & 1/2 INCH = 1 FOOT",
            "ONE 1/2 INCH = 1 FOOT",
            "ONE-1/2 INCH = 1 FOOT",
            "TWELVE AND 1/2 INCH = 1 FOOT",
            "A 1/2 INCH = 1 FOOT",
            "HALF 1 INCH = 20 FEET",
            "QUARTER 1 INCH = 20 FEET",
            "AND 1/2 INCH = 1 FOOT",
            "& 1/2 INCH = 1 FOOT",
            "FIVE FEET 6 INCHES = 1 FOOT",
            "FIVE FEET, 6 INCHES = 1 FOOT",
            'ONE AND 1/2" = 1 FOOT',
            'ONE AND 1/2" = 1\'-0"',
            'SCALE: ONE & 1/2" = 1\'-0"',
            'TWELVE AND 1/2" = 1\'-0"',
        ):
            with self.subTest(text=text):
                self.assert_asks(text)
        for text in (
            "1 INCH = 20 FEET SIX INCHES",
            "1 INCH = 20 FEET AND SIX INCHES",
            "1 INCH = 20 FEET, ONE HALF INCH",
            "1 INCH = 20' SIX INCHES",
            "1 INCH = 20', 6 INCHES",
            "1 INCH = 20', 6 1/2 INCHES",
            '1 INCH = 20 FEET, 6"',
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [])

    def test_every_count_word_and_spaced_numbers_before_the_scale_make_the_app_ask(
        self,
    ):
        for before in (
            *("TWO AND 1/2", "THREE AND 1/2", "FOUR AND 1/2", "SEVEN AND 1/2"),
            *("EIGHT AND 1/2", "NINE AND 1/2", "TEN AND 1/2", "ELEVEN AND 1/2"),
            *("5 ' - 1/2", "1 / 2 3"),
            *("UPSCALE 1 1/2", '24X36"1/2', "24'X36\"1/2", "X_1 .5"),
            "1/4\" = 1'-6",
        ):
            with self.subTest(before=before):
                self.assert_asks(f'{before}" = 1\'-0"')

    def test_inches_after_the_feet_are_never_dropped_in_any_spelling(self):
        for text in (
            *('1/4" = 1\'6-1/2"', '1/4" = 1\'6 - 1/2"', '1/4" = 1\'6 1 / 2"'),
            *('1/4" = 1\'1 / 2"', '1/4" = 1\'0 - 6"', '1/4" = 1\'0.5"'),
            *('1/4" = 1\'10"', '1/4" = 1\'-0.5"', '1/4" = 1\'-0 - 6"'),
            *("1/4\" = 1'-11", '1/4" = 1\'-.5"', '1" = 20\' .5"'),
            *('1 INCH = 20 FEET, 6.5"', '1 INCH = 20 FEET, 6-1/2"'),
            *('1 INCH = 20 FEET, 6 1 / 2"', "1 INCH = 20 FEET, .5 INCH"),
            '1 INCH = 20 FEET, .5"',
            *("1 INCH = 20', .5 INCH", "1 INCH = 20', 1/2 INCH"),
            *("1 INCH = 20 FEET-ONE INCH", "1 INCH = 20 FEET & ONE INCH"),
            "1 INCH = 20 FEET ONE-HALF INCH",
            *('1" = 20 FT. 6 IN.', '1/4" = 1 FT. 6 IN.', '1/4" = 1 FT.-6 IN.'),
            *("1 INCH = 20 FT. 6 INCHES", "1 INCH = 20 FT., 6 INCHES"),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [])

    def test_points_sizes_and_spaces_that_drop_nothing_keep_the_scale(self):
        quarter = ('1/4"=1\'-0"', 0.25, 12.0)
        twenty = ("1\"=20'", 1.0, 240.0)
        for text, hit in (
            ('1 / 4" = 1\'-0"', quarter),
            ('24" X 8-1/2" 1/4" = 1\'-0"', quarter),
            ('24" X 8 - 1 / 2" 1/4" = 1\'-0"', quarter),
            ('ELEV 3 @ 1/4" = 1\'-0"', quarter),
            ('1/4" = 1 FT.', quarter),
            ('1/4" = 1 FT.-0 IN.', quarter),
            ("1\" = 20', 24 INCHES X 36 INCHES", twenty),
            ("1\" = 20', 6 INCHES X 9 INCHES", twenty),
            ('1" = 20\' 6" \u00d7 9"', twenty),
            ("1\" = 20'-6 X 9", twenty),
            ("1 IN. = 20 FT. 0 IN.", twenty),
            ('1 IN. = 20 FT. 24" X 36"', twenty),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(parse_scale_label(text), [hit])

    def test_plain_words_and_heights_before_the_scale_keep_it_clear(self):
        quarter = ('1/4"=1\'-0"', 0.25, 12.0)
        for before in (
            "SCALE AND NOTES: ",
            "PLAN AND ",
            "STONE AND ",
            "PLAN & ",
            "DETAIL A ",
            "LEVEL ONE ",
            "AT 8', ",
            "AT 8 FT, ",
            "AT 8 FEET, ",
            "AT 8' AND ",
        ):
            with self.subTest(before=before):
                self.assertEqual(parse_scale_label(before + '1/4" = 1\'-0"'), [quarter])
        for after in ("", " A TYPICAL 12 INCH MAIN", ", 24 INCH MAIN", ", 0 INCHES"):
            with self.subTest(after=after):
                self.assertEqual(
                    parse_scale_label(f"1\" = 20'{after}"), [("1\"=20'", 1.0, 240.0)]
                )
        for before in ("SCALE AND NOTES: ", "FOUNDATION PLAN ", "SHEET ONE: "):
            with self.subTest(before=before):
                self.assertEqual(
                    parse_scale_label(before + "1/4 INCH = 1 FOOT"), [quarter]
                )
        self.assertEqual(
            parse_scale_label("AT 5', 12 INCHES = 1 FOOT"), [('12"=1\'-0"', 12.0, 12.0)]
        )

    def test_two_worded_scales_on_one_line_stay_apart(self):
        for joiner in (" AND ", ", ", " & "):
            with self.subTest(joiner=joiner):
                self.assertEqual(
                    parse_scale_label(
                        f"1 INCH = 20 FEET{joiner}1/4 INCH = 1 FOOT 0 INCHES"
                        f"{joiner}1/8 INCH = 1 FOOT"
                    ),
                    [
                        ('1/4"=1\'-0"', 0.25, 12.0),
                        ('1/8"=1\'-0"', 0.125, 12.0),
                        ("1\"=20'", 1.0, 240.0),
                    ],
                )

    def test_apostrophes_with_a_space_between_them_are_no_feet(self):
        for text in (
            "1\" = 10' '",
            "1\" = 10 '  '",
            "1/8\" = 1' '",
            '1"=20\u2019 \u2032',
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(parse_scale_label(text), [])

    def test_an_engineering_scale_glued_to_the_word_scale_is_read(self):
        twenty = ("1\"=20'", 1.0, 240.0)
        for text in ("SCALE1\"=20'", 'Scale1" = 20\'-0"', "SCALE1 INCH = 20 FEET"):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [twenty])
        for text in ("SCALE11\"=20'", "PLAN1\"=20'", "UPSCALE1\"=20'"):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [])

    def test_a_mixed_number_after_a_scale_word_colon_or_bracket_stays_whole(self):
        for text in (
            '1 1/2" = 1\'-0"',
            'SCALE 1 1/2" = 1\'-0"',
            'SCALE1 1/2" = 1\'-0"',
            'SCALE: 1-1/2" = 1\'-0"',
            'WALL SECTION SCALE - 1 1/2" = 1\'-0"',
            'WALL SECTION 3: 1 1/2" = 1\'-0"',
            'WALL SECTION (1 1/2" = 1\'-0")',
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    parse_scale_label(text), [('1 1/2"=1\'-0"', 1.5, 12.0)]
                )

    def test_inches_on_the_real_side_are_never_dropped(self):
        for text in (
            '1/8"=1\'-10"',
            '1/8" = 1\' - 10"',
            "1/8\"=1'-10",
            '1/8"=1\' 6"',
            '1/8"=1\'-0 1/2"',
            '1/8"=1\'-06"',
            '1"=20\'-6"',
            '1" = 20\' 6 1/2"',
            '1"=1\'-3"',
            "1\"=20' 3 IN",
            "1\"=20' 6 IN.",
            "1\"=20' 6''",
            '1"=20\'6"',
            '1"=20\' 3/4"',
            '1"=20\' 11"',
            "1\"=20'-6 1/2",
            '1/8"=1\'-12"',
            '1/8"=1\'0 6"',
            "1/8\"=1'-10 FOUNDATION PLAN",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [])
        self.assertEqual(
            parse_scale_label('1/8"=1\' 3/4"=1\'-0" 1 1/2" CLEAR'),
            [('1/8"=1\'-0"', 0.125, 12.0), ('3/4"=1\'-0"', 0.75, 12.0)],
        )
        self.assertEqual(
            parse_scale_label('1"=20\'-0" 1"=30\' 2 SHEETS'),
            [("1\"=20'", 1.0, 240.0), ("1\"=30'", 1.0, 360.0)],
        )

    def test_two_apostrophes_on_the_real_side_are_inches_not_feet(self):
        for text in (
            "1'' = 1''",
            "1\" = 10''",
            "1\" = 1''",
            "1/8\" = 1''",
            "1\"=20 ''",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scale_label(text), [])
        self.assertEqual(parse_scale_label("1''=20'-0''"), [("1\"=20'", 1.0, 240.0)])

    def test_reference_notes_are_not_view_titles(self):
        for note in ("SEE", "REFER TO", "REF.", "REF:", "ref"):
            with self.subTest(note=note):
                lines = [
                    line("TYPICAL FOOTING DETAIL", 200, 880, 14),
                    line(f"{note} FOUNDATION PLAN FOR LOCATIONS", 200, 900, 9),
                    line('SCALE: 3/4"=1\'-0"', 200, 914, 9),
                ]
                (candidate,) = scale_candidates(lines)
                self.assertEqual(
                    (candidate.view_title, candidate.view_kind),
                    ("TYPICAL FOOTING DETAIL", "detail"),
                )
                self.assertEqual(plan_scale([candidate]).status, "no_plan_view")

    def test_an_elevation_value_does_not_make_a_plan_an_elevation_view(self):

        self.assertEqual(
            view_kind("LEVEL 2 FRAMING PLAN - SLAB ELEVATION 112'-0\""), "plan"
        )
        self.assertEqual(
            view_kind("FOUNDATION PLAN TOP OF SLAB ELEV. = 100'-0\""), "plan"
        )
        self.assertEqual(view_kind("NORTH ELEVATION"), "elevation")
        self.assertEqual(view_kind("BUILDING ELEVATIONS"), "elevation")

    def test_a_loose_scale_beside_titled_views_is_not_a_sheet_scale(self):
        lines = [
            line("DETAIL 1", 200, 900, 14),
            line('SCALE: 3/4"=1\'-0"', 200, 918, 9),
            line('SCALE: 1/8"=1\'-0"', 1800, 300, 9),
        ]
        self.assertEqual(plan_scale(scale_candidates(lines)).status, "no_plan_view")

    def test_each_scale_belongs_to_the_view_title_above_it(self):
        lines = [
            line("FOUNDATION PLAN", 200, 900, 18),
            line('SCALE: 1/8" = 1\'-0"', 200, 922, 9),
            line("TYPICAL FOOTING DETAIL", 1500, 900, 14),
            line('SCALE: 3/4" = 1\'-0"', 1500, 918, 9),
            line("SECTION A-A", 1500, 400, 14),
            line("NTS", 1500, 418, 9),
        ]
        candidates = scale_candidates(lines)
        found = {(c.label, c.view_title) for c in candidates}
        self.assertEqual(
            found,
            {
                ('1/8"=1\'-0"', "FOUNDATION PLAN"),
                ('3/4"=1\'-0"', "TYPICAL FOOTING DETAIL"),
                ("NTS", "SECTION A-A"),
            },
        )
        plan = next(c for c in candidates if c.view_title == "FOUNDATION PLAN")
        self.assertEqual(plan.view_kind, "plan")
        self.assertEqual(plan.bbox[:2], (200, 922))
        self.assertAlmostEqual(plan.ost_per_point, 12.0 / 9.0)

    def test_a_title_and_scale_on_one_line(self):
        (candidate,) = scale_candidates(
            [line('ROOF FRAMING PLAN   SCALE: 1/4"=1\'-0"', 100, 100)]
        )
        self.assertEqual(
            (candidate.view_title, candidate.view_kind), ("ROOF FRAMING PLAN", "plan")
        )

    def test_the_nearest_title_above_wins_and_far_titles_are_ignored(self):
        near = line("FOUNDATION PLAN", 200, 900, 18)
        farther = line("SECTION A", 200, 880, 14)
        scale = line('SCALE: 1/8" = 1\'-0"', 200, 922, 9)
        for lines in ([near, farther, scale], [farther, near, scale]):
            (candidate,) = scale_candidates(lines)
            self.assertEqual(candidate.view_title, "FOUNDATION PLAN")
        far = [
            line("FOUNDATION PLAN", 200, 100, 18),
            line('SCALE: 1/8" = 1\'-0"', 200, 300, 9),
        ]
        (alone,) = scale_candidates(far)
        self.assertEqual(alone.view_title, "")

    def test_a_title_reaches_three_text_heights_down_and_two_sideways(self):
        for dx, gap, kind in (
            (0.0, 30.0, "plan"),
            (0.0, 30.5, ""),
            (0.0, -5.0, "plan"),
            (0.0, -5.5, ""),
            (120.0, 5.0, "plan"),
            (120.5, 5.0, ""),
            (-80.0, 5.0, "plan"),
            (-80.5, 5.0, ""),
        ):
            with self.subTest(dx=dx, gap=gap):
                (candidate,) = scale_candidates(
                    [
                        line("FOUNDATION PLAN", 200.0, 200.0, width=100.0),
                        line('1/8"=1\'-0"', 200.0 + dx, 210.0 + gap, width=60.0),
                    ]
                )
                self.assertEqual(candidate.view_kind, kind)

    def test_a_schedule_is_a_view_of_its_own(self):
        self.assertEqual(view_kind("FOOTING SCHEDULE - FOUNDATION PLAN"), "schedule")

    def test_a_line_without_a_view_word_or_with_its_own_scale_is_no_title(self):
        lines = [
            line("FOUNDATION PLAN", 200, 180, width=100.0),
            line('ROOF PLAN 1/4"=1\'-0"', 200, 192, width=100.0),
            line("NORTH", 200, 204, width=100.0),
            line('1/8"=1\'-0"', 200, 215, width=60.0),
        ]
        self.assertEqual(
            [(c.label, c.view_title) for c in scale_candidates(lines)],
            [
                ('1/4"=1\'-0"', 'ROOF PLAN 1/4"=1\'-0"'),
                ('1/8"=1\'-0"', "FOUNDATION PLAN"),
            ],
        )

    def test_not_to_scale_beside_a_numeric_scale(self):
        def candidate(label, sf1, kind):
            return ScaleCandidate(label, sf1, 12.0, (0, 0, 1, 1), "", kind, None)

        for first, second, status in (
            (("NTS", None, "plan"), ("A", 0.125, "plan"), "resolved"),
            (("NTS", None, ""), ("A", 0.125, ""), "sheet"),
            (("NTS", None, ""), ("graphic", None, ""), "none"),
        ):
            with self.subTest(first=first, second=second):
                plan = plan_scale([candidate(*first), candidate(*second)])
                self.assertEqual(plan.status, status)
                if status != "none":
                    self.assertEqual(plan.candidate.label, "A")
        self.assertIsNone(candidate("NTS", None, "").ost_per_point)

    def test_a_scale_with_no_title_nearby_has_no_view(self):
        (candidate,) = scale_candidates(
            [line('SCALE: 1/4"=1\'-0"', 100, 100), line("FOUNDATION PLAN", 900, 900)]
        )
        self.assertEqual((candidate.view_title, candidate.view_kind), ("", ""))

    def test_plan_scale_is_resolved_only_without_ambiguity(self):
        def candidates(*pairs):
            lines = []
            for index, (title, scale) in enumerate(pairs):
                lines.append(line(title, 200 + 700 * index, 900, 18))
                lines.append(line(f"SCALE: {scale}", 200 + 700 * index, 922, 9))
            return scale_candidates(lines)

        resolved = plan_scale(
            candidates(("FOUNDATION PLAN", '1/8"=1\'-0"'), ("DETAIL 1", '3/4"=1\'-0"'))
        )
        self.assertEqual(
            (resolved.status, resolved.candidate.label), ("resolved", '1/8"=1\'-0"')
        )
        two = plan_scale(
            candidates(("FOUNDATION PLAN", '1/8"=1\'-0"'), ("ROOF PLAN", '1/8"=1\'-0"'))
        )
        self.assertEqual(two.status, "resolved")
        conflict = plan_scale(
            candidates(
                ("FOUNDATION PLAN", '1/8"=1\'-0"'), ("ENLARGED PLAN", '1/4"=1\'-0"')
            )
        )
        self.assertEqual((conflict.status, conflict.candidate), ("ambiguous", None))
        nts = plan_scale(candidates(("FOUNDATION PLAN", "NTS")))
        self.assertEqual(nts.status, "nts")
        details = plan_scale(
            candidates(("DETAIL 1", '3/4"=1\'-0"'), ("DETAIL 2", '1"=1\'-0"'))
        )
        self.assertEqual(details.status, "no_plan_view")
        single = plan_scale(
            scale_candidates([line('SCALE: 1/8"=1\'-0"', 2400, 1650, 9)])
        )
        self.assertEqual(
            (single.status, single.candidate.label), ("sheet", '1/8"=1\'-0"')
        )
        self.assertEqual(plan_scale([]).status, "none")
        graphic_only = plan_scale(candidates(("FOUNDATION PLAN", "GRAPHIC SCALE")))
        self.assertEqual((graphic_only.status, graphic_only.candidate), ("none", None))
        loose = scale_candidates(
            [
                line('SCALE: 1/8"=1\'-0"', 200, 200, 9),
                line('SCALE: 1/4"=1\'-0"', 1800, 1200, 9),
            ]
        )
        self.assertEqual(plan_scale(loose).status, "none")
        (nts,) = scale_candidates(
            [line("SECTION A", 100, 100, 14), line("NTS", 100, 118, 9)]
        )
        self.assertIsNone(nts.ost_per_point)


class DimensionTests(unittest.TestCase):
    def test_dimensions(self):
        cases = {
            "24'-0\"": 288.0,
            "24'-6\"": 294.0,
            "6'-8 1/2\"": 80.5,
            "10'": 120.0,
            "12' - 0\"": 144.0,
            "0'-8\"": 8.0,
            '8"': 8.0,
            '3 1/2"': 3.5,
            '1"': 1.0,
            "0'-1\"": 1.0,
            "2'-3 1/4\"": 27.25,
            "2\u2032-3\u2033": 27.0,
            "10'-6 1/0\"": 126.0,
            '5 1/0"': 5.0,
        }
        for text, value in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_dimension_in(text), value)
        for text in (
            "S-101",
            '1/8"=1\'-0"',
            '#5 @ 12"',
            "",
            "FOUNDATION",
            "0'-0\"",
            '0"',
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse_dimension_in(text))


class TitleBlockCropTests(unittest.TestCase):
    def test_crop_follows_the_sheet_number_or_falls_back_to_the_right_strip(self):
        candidate = SheetCandidate(
            "S-101", (2300.0, 1600.0, 2400.0, 1630.0), 4.0, "title_block"
        )
        x, y, w, h = title_block_crop(W, H, candidate)
        self.assertTrue(
            x <= _TITLE_TEXT_LEFT
            and y <= _TITLE_TEXT_TOP
            and x + w >= _TITLE_TEXT_RIGHT
            and y + h >= _TITLE_TEXT_BOTTOM
        )
        self.assertTrue(x >= 0.0 and y >= 0.0 and x + w <= W and y + h <= H)
        for got, expected in zip(
            (x, y, w, h), (1911.2, 1340.8, 618.4, 375.6), strict=False
        ):
            self.assertAlmostEqual(got, expected, places=6)
        self.assertEqual(title_block_crop(W, H, None), [0.78 * W, 0.0, 0.22 * W, H])
        for box in (
            (W + 50.0, H + 20.0, W + 90.0, H + 40.0),
            (2 * W, 2 * H, 2 * W + 40, 2 * H + 20),
            (-600.0, -600.0, -550.0, -500.0),
        ):
            with self.subTest(box=box):
                x, y, w, h = title_block_crop(
                    W, H, SheetCandidate("S-101", box, 4.0, "title_block")
                )
                self.assertTrue(
                    x >= 0.0
                    and y >= 0.0
                    and w >= 0.0
                    and h >= 0.0
                    and x + w <= W
                    and y + h <= H
                )
        self.assertEqual(title_block_crop(H, W, None), [0.0, 0.8 * W, H, 0.2 * W])


if __name__ == "__main__":
    unittest.main()
