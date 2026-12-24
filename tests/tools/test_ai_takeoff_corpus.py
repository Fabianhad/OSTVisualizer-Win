"""Corpus harness helpers on synthetic data only (no client drawings)."""

import contextlib
import csv
import dataclasses
import io
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.integration.ai_takeoff import s101_fixture as fx
from tests.paths import REPO_ROOT
from tests.presentation.services.ai_takeoff_pdf_support import write_content_pdf
from tools import ai_takeoff_corpus as corpus
from tools.ai_takeoff_corpus import (
    KIND_DETAIL,
    KIND_NOTES,
    KIND_PLAN,
    KIND_SCHEDULE,
    KIND_SECTION,
    KIND_UNKNOWN,
    TextLine,
    TextRun,
    classify_page,
    page_scale,
    parse_scales,
    sheet_number,
    text_lines,
)
from tools.executables import git_executable

_LARGE_FILE_BYTES = 50_000_000
_MAX_SAMPLE_BYTES = 1_000_000
_MAX_SELECTION_ROUNDS = 4
_TABLE_CELL_COUNT = 3


NATIVE_CRASH = (
    "import ctypes; from ctypes import wintypes; k = ctypes.WinDLL('kernel32'); "
    "k.GetCurrentProcess.restype = wintypes.HANDLE; "
    "k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]; "
    "k.TerminateProcess(k.GetCurrentProcess(), 0xC0000005)"
)
WIDTH = 2592.0
HEIGHT = 1728.0


def _copy_sample_keeps_selecting() -> AssertionError:
    return AssertionError("copy_sample keeps selecting")


def _line(text, left=100.0, top=100.0, height=10.0):
    return TextLine(text, left, top, left + 10.0 * len(text), top + height, height)


def _title(text, height=14.0):
    return _line(text, left=0.85 * WIDTH, top=0.9 * HEIGHT, height=height)


def _structural(year, project, name):
    return str(
        Path(
            year,
            project,
            "01. Drawings",
            "1. Drawings",
            "3. Structural",
            "1. Current",
            name,
        )
    )


class TextLineTests(unittest.TestCase):
    def test_runs_on_one_baseline_join_left_to_right(self):
        runs = [
            TextRun("PLAN", 60, 100, 90, 110),
            TextRun("FOUNDATION", 0, 101, 55, 111),
            TextRun("SCALE:", 0, 200, 40, 210),
            TextRun('1/8"', 45, 200, 60, 210),
        ]
        lines = text_lines(runs)
        self.assertEqual(
            [line.text for line in lines], ["FOUNDATION PLAN", 'SCALE: 1/8"']
        )
        self.assertEqual((lines[0].left, lines[0].right), (0, 90))

    def test_runs_far_apart_vertically_stay_separate_and_blank_runs_vanish(self):
        runs = [
            TextRun("A", 0, 0, 5, 10),
            TextRun("B", 0, 30, 5, 40),
            TextRun("  ", 0, 60, 5, 70),
        ]
        self.assertEqual([line.text for line in text_lines(runs)], ["A", "B"])
        self.assertEqual(text_lines([]), [])


class ClassificationTests(unittest.TestCase):
    def test_title_block_text_outweighs_view_labels(self):
        lines = [_line("TYPICAL DETAIL"), _line("SECTION A"), _title("FOUNDATION PLAN")]
        self.assertEqual(
            classify_page(lines, WIDTH, HEIGHT), (KIND_PLAN, "FOUNDATION PLAN")
        )

    def test_each_kind_and_unknown(self):
        cases = {
            "GENERAL STRUCTURAL NOTES": KIND_NOTES,
            "FOOTING SCHEDULE": KIND_SCHEDULE,
            "BUILDING SECTIONS": KIND_SECTION,
            "TYPICAL CONCRETE DETAILS": KIND_DETAIL,
            "SECOND FLOOR FRAMING PLAN": KIND_PLAN,
        }
        for text, kind in cases.items():
            with self.subTest(text=text):
                self.assertEqual(classify_page([_title(text)], WIDTH, HEIGHT)[0], kind)
        self.assertEqual(
            classify_page([_line("COLUMN GRID")], WIDTH, HEIGHT), (KIND_UNKNOWN, "")
        )

    def test_notes_win_over_plan_words_on_the_same_line(self):
        lines = [_title("GENERAL NOTES FOR PLANS")]
        self.assertEqual(classify_page(lines, WIDTH, HEIGHT)[0], KIND_NOTES)

    def test_the_largest_title_block_line_is_the_title(self):
        lines = [_title("ROOF PLAN", 8.0), _title("FOUNDATION PLAN", 20.0)]
        self.assertEqual(classify_page(lines, WIDTH, HEIGHT)[1], "FOUNDATION PLAN")

    def test_text_outside_the_title_block_gives_no_title(self):
        self.assertEqual(
            classify_page([_line("FOUNDATION PLAN")], WIDTH, HEIGHT), (KIND_PLAN, "")
        )


class SheetNumberTests(unittest.TestCase):
    def test_formats(self):
        for text, expected in (
            ("S-101", "S-101"),
            ("S2.01", "S2.01"),
            ("S201A", "S201A"),
            ("SD-1.2", "SD-1.2"),
            ("PS100", "PS100"),
        ):
            with self.subTest(text=text):
                self.assertEqual(sheet_number([_title(text)], WIDTH, HEIGHT), expected)

    def test_title_block_and_large_text_win(self):
        lines = [
            _line("SEE S-501", height=30.0),
            _title("S-201", 10.0),
            _title("S-101", 24.0),
        ]
        self.assertEqual(sheet_number(lines, WIDTH, HEIGHT), "S-101")

    def test_references_in_long_notes_are_ignored(self):
        lines = [_title("REFER TO S-301 FOR ALL TYPICAL REINFORCING")]
        self.assertEqual(sheet_number(lines, WIDTH, HEIGHT), "")
        self.assertEqual(sheet_number([], WIDTH, HEIGHT), "")


class ScaleParsingTests(unittest.TestCase):
    def test_architectural_scales(self):
        cases = {
            'SCALE: 1/8"=1\'-0"': ('1/8"=1\'-0"', 0.125),
            'SCALE: 3/16" = 1\'-0"': ('3/16"=1\'-0"', 0.1875),
            '1/4" = 1\' - 0"': ('1/4"=1\'-0"', 0.25),
            '1 1/2"=1\'-0"': ('1 1/2"=1\'-0"', 1.5),
            "3/4\u201d = 1\u2019-0\u201d": ('3/4"=1\'-0"', 0.75),
            "1/8 IN = 1 FT": ('1/8"=1\'-0"', 0.125),
        }
        for text, (label, sf1) in cases.items():
            with self.subTest(text=text):
                (hit,) = parse_scales(text)
                self.assertEqual((hit.label, hit.sf1, hit.sf2), (label, sf1, 12.0))
        self.assertAlmostEqual(parse_scales('1/8"=1\'-0"')[0].ost_per_point, 12.0 / 9.0)

    def test_engineering_nts_and_graphic_scales(self):
        (hit,) = parse_scales('1" = 20\'-0"')
        self.assertEqual((hit.label, hit.sf1, hit.sf2), ("1\"=20'", 1.0, 240.0))
        for text in ("NTS", "N.T.S.", "N. T. S.", "NOT TO SCALE"):
            with self.subTest(text=text):
                self.assertEqual([h.label for h in parse_scales(text)], ["NTS"])
                self.assertIsNone(parse_scales(text)[0].ost_per_point)
        self.assertEqual([h.label for h in parse_scales("GRAPHIC SCALE")], ["graphic"])
        self.assertEqual(parse_scales('12" CONC. SLAB'), [])
        self.assertEqual(parse_scales("TENTS AND COVERS"), [])

    def test_page_scale_status(self):
        status, chosen, hits = page_scale([_line('SCALE: 1/8"=1\'-0"')])
        self.assertEqual((status, chosen.label, hits), ("single", '1/8"=1\'-0"', 1))
        status, chosen, hits = page_scale(
            [_line('1/4"=1\'-0"'), _line('1/8"=1\'-0"'), _line('1/8"=1\'-0"')]
        )
        self.assertEqual((status, chosen.label, hits), ("multiple", '1/8"=1\'-0"', 3))
        self.assertEqual(page_scale([_line("NTS")]), ("nts", None, 0))
        self.assertEqual(
            page_scale([_line("GRAPHIC SCALE")]), ("graphic_only", None, 0)
        )
        self.assertEqual(page_scale([_line("PLAN")]), ("none", None, 0))


class SmallHelperTests(unittest.TestCase):
    def test_width_buckets(self):
        self.assertEqual(
            [
                corpus.width_bucket(value)
                for value in (None, 0.0, 0.3, 0.74, 1.0, 1.9, 2.0, 5.0)
            ],
            ["fill", "<0.25", "<0.5", "<0.75", "<1.5", "<2", ">=2", ">=2"],
        )

    def test_file_patterns(self):
        cases = {
            "S-101.pdf": "S-###",
            "s-101.pdf": "S-###",
            "S2.01.pdf": "S#.#",
            "s2.01.pdf": "S#.#",
            "S201.pdf": "S###",
            "s201.pdf": "S###",
            "1. Structural SET.pdf": "set",
            "STRUCT.pdf": "set",
            "set a.pdf": "set",
            "DRAWINGS.pdf": "set",
            "PERMIT.pdf": "set",
            "BID.pdf": "set",
            "IFC.pdf": "set",
            "CD.pdf": "set",
            "UD0201.pdf": "other",
            "US-101.pdf": "other",
            "XS2.01.pdf": "other",
            "BS201.pdf": "other",
        }
        for name, label in cases.items():
            with self.subTest(name=name):
                self.assertEqual(corpus.file_pattern(name), label)

    def test_percentiles(self):
        self.assertEqual(corpus.percentile([3.0, 1.0, 2.0], 0.5), 2.0)
        self.assertEqual(corpus.percentile([1.0, 2.0], 0.5), 1.5)
        self.assertIsNone(corpus.percentile([], 0.5))

    def test_local_names_hide_the_path(self):
        name = corpus.local_name(_structural("2024", "Client Name", "S1.pdf"))
        self.assertRegex(name, r"^[0-9a-f]{16}\.pdf$")
        self.assertEqual(
            name, corpus.local_name(_structural("2024", "Client Name", "S1.pdf"))
        )

    @skips.requires_windows
    def test_long_paths(self):
        self.assertEqual(
            corpus.long_path(Path("\\\\server\\share\\a.pdf")),
            "\\\\?\\UNC\\server\\share\\a.pdf",
        )
        self.assertEqual(corpus.long_path(Path("C:\\x\\a.pdf")), "\\\\?\\C:\\x\\a.pdf")


class SamplingTests(unittest.TestCase):
    def rows(self):
        rows = []
        for year in ("2023", "2024", "2025"):
            for project in range(4):
                for index, name in enumerate(
                    ("S-101.pdf", "S2.01.pdf", "S301.pdf", "Struct SET.pdf")
                ):
                    size = 50_000_000 if name.startswith("Struct") else 100_000 + index
                    rows.append(
                        {
                            "rel": _structural(year, f"{year}-P{project}", name),
                            "size": str(size),
                        }
                    )
        rows.append({"rel": str(Path("2024", "P9", "Arch", "A1.pdf")), "size": "1"})
        return rows

    def test_the_sample_spreads_over_years_projects_and_patterns(self):
        chosen = corpus.stratified_sample(self.rows(), 12)
        self.assertEqual(len(chosen), 12)
        self.assertEqual(len({row["rel"] for row in chosen}), 12)
        years = {Path(row["rel"]).parts[0] for row in chosen}
        projects = {Path(row["rel"]).parts[1] for row in chosen}
        self.assertEqual(years, {"2023", "2024", "2025"})
        self.assertEqual(len(projects), 12)
        self.assertGreaterEqual(
            len({corpus.file_pattern(row["rel"]) for row in chosen}), 3
        )
        self.assertEqual(chosen, corpus.stratified_sample(self.rows(), 12))

    def test_large_sets_come_from_different_projects_and_size_is_capped(self):
        chosen = corpus.stratified_sample(self.rows(), 12)
        large = [row for row in chosen if int(row["size"]) >= _LARGE_FILE_BYTES]
        self.assertGreaterEqual(len(large), 2)
        self.assertEqual(len({Path(row["rel"]).parts[1] for row in large}), len(large))
        capped = corpus.stratified_sample(self.rows(), 12, max_bytes=1_000_000)
        self.assertTrue(all(int(row["size"]) < _MAX_SAMPLE_BYTES for row in capped))
        self.assertEqual(corpus.stratified_sample([], 5), [])

    def test_copy_skips_unreadable_files_and_keeps_only_the_sample(self):
        with (
            tempfile.TemporaryDirectory() as source_dir,
            tempfile.TemporaryDirectory() as out_dir,
        ):
            source, out = Path(source_dir), Path(out_dir)
            rows = self.rows()[:16]
            for row in rows[1:]:
                path = source / row["rel"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"%PDF-1.4 synthetic")
            (out / "files").mkdir()
            (out / "files" / "stale.pdf").write_bytes(b"x")
            copied = corpus.copy_sample(source, out, rows, len(rows), float("inf"))
            self.assertEqual(len(copied), len(rows) - 1)
            self.assertNotIn(rows[0]["rel"], {row["rel"] for row in copied})
            self.assertEqual(
                sorted(path.name for path in (out / "files").iterdir()),
                sorted(row["local"] for row in copied),
            )
            with open(out / "sample.csv", encoding="utf-8") as handle:
                self.assertEqual(
                    [row["rel"] for row in csv.DictReader(handle)],
                    [row["rel"] for row in copied],
                )
            with open(out / "hand_values.csv", encoding="utf-8") as handle:
                self.assertEqual(
                    handle.read().strip(), ",".join(corpus.HAND_VALUE_COLUMNS)
                )
            for row in rows:
                self.assertTrue((source / row["rel"]).exists() or row is rows[0])


class SamplingEdgeTests(unittest.TestCase):
    def test_one_large_set_per_project_and_no_endless_loop_when_rows_run_out(self):
        rows = [
            {
                "rel": _structural("2025", "BIG", f"Struct {i}.pdf"),
                "size": str(60_000_000 + i),
            }
            for i in range(3)
        ] + [{"rel": _structural("2025", "SMALL", "S-101.pdf"), "size": "100"}]
        chosen = corpus.stratified_sample(rows, 12)
        self.assertEqual(len(chosen), 4)
        self.assertEqual(
            sorted(row["rel"] for row in chosen), sorted(row["rel"] for row in rows)
        )
        first_two = corpus.stratified_sample(rows, 2)
        self.assertEqual(len(first_two), 2)
        self.assertEqual(len({Path(row["rel"]).parts[1] for row in first_two}), 2)


class CommandLineTests(unittest.TestCase):
    def tree(self, source):
        files = {
            _structural("2025", "P1", "S-101.pdf"): b"%PDF-1.4 a",
            _structural("2025", "P1", "notes.txt"): b"x",
            _structural("2026", "P2", "S2.01.PDF"): b"%PDF-1.4 bb",
            str(Path("2026", "P3", "Arch", "A1.pdf")): b"%PDF-1.4 c",
        }
        for rel, data in files.items():
            path = source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (source / "2027").write_bytes(b"not a folder")
        return files

    def snapshot(self, source):
        return {str(p): p.read_bytes() for p in source.rglob("*") if p.is_file()}

    def test_inventory_sample_report_and_compare_from_the_command_line(self):

        with tempfile.TemporaryDirectory() as directory:
            source, out = Path(directory) / "share", Path(directory) / "out"
            self.tree(source)
            before = self.snapshot(source)
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                self.assertEqual(
                    corpus.main(
                        ["inventory", "--source", str(source), "--out", str(out)]
                    ),
                    0,
                )
                self.assertEqual(
                    corpus.main(
                        [
                            "sample",
                            "--source",
                            str(source),
                            "--out",
                            str(out),
                            "--count",
                            "2",
                        ]
                    ),
                    0,
                )
                self.assertEqual(
                    corpus.main(
                        [
                            "sample",
                            "--source",
                            str(source),
                            "--out",
                            str(out),
                            "--count",
                            "2",
                        ]
                    ),
                    0,
                )
                self.assertEqual(
                    corpus.main(["sample", "--out", str(out), "--count", "1"]), 0
                )
            inventory = corpus.read_csv(out / "inventory.csv")
            self.assertEqual(
                sorted(row["rel"] for row in inventory),
                sorted(
                    [
                        _structural("2025", "P1", "S-101.pdf"),
                        _structural("2026", "P2", "S2.01.PDF"),
                    ]
                ),
            )
            self.assertIn("2 PDFs", printed.getvalue())
            self.assertEqual(len(list((out / "files").iterdir())), 2)
            self.assertEqual(self.snapshot(source), before)
            run_csv = out / "corpus_run_1.csv"
            corpus.write_csv(
                run_csv,
                [{"rel": "a.pdf", "page": "1", "status": "ok", "kind": KIND_PLAN}],
                corpus.RUN_COLUMNS,
            )
            with contextlib.redirect_stdout(io.StringIO()):
                corpus.main(["report", "--out", str(out), "--run", str(run_csv)])
                corpus.main(
                    [
                        "compare",
                        "--out",
                        str(out),
                        "--before",
                        str(run_csv),
                        "--run",
                        str(run_csv),
                    ]
                )
            self.assertTrue((out / "corpus_summary_1.md").is_file())
            self.assertIn(
                "| Sheet number found | 0/1 (0%) | 0/1 (0%) |",
                (out / "corpus_compare_1.md").read_text(encoding="utf-8"),
            )


class InventoryTests(unittest.TestCase):
    def listed(self, source):
        with tempfile.TemporaryDirectory() as out:
            return corpus.inventory(source, Path(out))

    def test_only_pdf_files_of_projects_with_a_structural_folder_are_listed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "2025" / "A-without-drawings").mkdir(parents=True)
            rel = _structural("2025", "B", "S1.pdf")
            (source / rel).parent.mkdir(parents=True)
            (source / rel).write_bytes(b"xx")
            (source / rel).with_name("folder.pdf").mkdir()
            self.assertEqual(self.listed(source), [{"rel": rel, "size": 2}])

    def test_files_are_listed_in_path_order(self):
        rels = [
            _structural("2025", "A", "S1.pdf"),
            _structural("2025", "A", "S2.pdf"),
            _structural("2025", "B", "S1.pdf"),
        ]
        rglob, iterdir = Path.rglob, Path.iterdir
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(
                Path, "rglob", lambda path, pattern: reversed([*rglob(path, pattern)])
            ),
            mock.patch.object(Path, "iterdir", lambda path: reversed([*iterdir(path)])),
        ):
            source = Path(directory)
            for rel in rels:
                (source / rel).parent.mkdir(parents=True, exist_ok=True)
                (source / rel).write_bytes(b"x")
            self.assertEqual([row["rel"] for row in self.listed(source)], rels)


class OutputFolderTests(unittest.TestCase):
    def test_other_spellings_of_a_folder_inside_the_root_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repo"
            (root / "tools").mkdir(parents=True)
            prefix = "\\\\?\\"
            spellings = [
                Path(prefix + str(root / "out")),
                Path(prefix + str(root / "tools" / "new" / "deeper")),
                Path(prefix + str(root).upper() + "\\x"),
            ]
            for spelling in spellings:
                with self.subTest(spelling=str(spelling)):
                    self.assertTrue(corpus.inside(spelling, root))
            self.assertFalse(corpus.inside(Path(prefix + directory) / "other", root))
            self.assertFalse(corpus.inside(Path(directory) / "repository", root))

    def test_output_inside_the_repository_is_refused(self):
        self.assertEqual(corpus.REPO_ROOT, REPO_ROOT)
        self.assertTrue(corpus.inside_repository(corpus.REPO_ROOT / "corpus_out"))
        self.assertFalse(corpus.inside_repository(corpus.DEFAULT_ROOT))
        with self.assertRaises(SystemExit):
            corpus.main(["report", "--out", str(corpus.REPO_ROOT / "corpus_out")])
        self.assertFalse((corpus.REPO_ROOT / "corpus_out").exists())

    def test_output_inside_the_source_share_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "share"
            (source / "2025").mkdir(parents=True)
            before = sorted(str(p) for p in source.rglob("*"))
            for out in (source, source / "corpus"):
                with (
                    self.subTest(out=out),
                    self.assertRaises(SystemExit),
                ):
                    corpus.main(["sample", "--source", str(source), "--out", str(out)])
            self.assertEqual(sorted(str(p) for p in source.rglob("*")), before)

    def test_reports_are_never_written_into_the_source_or_the_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "share"
            source.mkdir()
            inside = source / "corpus_run_1.csv"
            corpus.write_csv(
                inside,
                [{"rel": "a.pdf", "page": "1", "status": "ok"}],
                corpus.RUN_COLUMNS,
            )
            outside = Path(directory) / "corpus_run_2.csv"
            corpus.write_csv(
                outside,
                [{"rel": "a.pdf", "page": "1", "status": "ok"}],
                corpus.RUN_COLUMNS,
            )
            out = str(Path(directory) / "out")
            for argv in (
                ["report", "--out", out, "--source", str(source), "--run", str(inside)],
                [
                    "compare",
                    "--out",
                    out,
                    "--source",
                    str(source),
                    "--before",
                    str(outside),
                    "--run",
                    str(inside),
                ],
                [
                    "report",
                    "--out",
                    out,
                    "--run",
                    str(corpus.REPO_ROOT / "corpus_run_9.csv"),
                ],
            ):
                with (
                    self.subTest(argv=argv[0]),
                    self.assertRaises(SystemExit),
                ):
                    corpus.main(argv)
            self.assertEqual(
                sorted(p.name for p in source.iterdir()), ["corpus_run_1.csv"]
            )
            self.assertFalse((corpus.REPO_ROOT / "corpus_summary_9.md").exists())
            for argv, message in (
                (
                    [
                        "report",
                        "--out",
                        out,
                        "--run",
                        str(corpus.REPO_ROOT / "corpus_run_9.csv"),
                    ],
                    "--run must be outside the repository",
                ),
                (
                    [
                        "report",
                        "--out",
                        out,
                        "--source",
                        str(source),
                        "--run",
                        str(inside),
                    ],
                    "--run must be outside --source",
                ),
            ):
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
                    corpus.main(argv)
                self.assertIn(message, errors.getvalue())

    def test_missing_input_files_are_usage_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "out"
            for argv in (
                ["run", "--out", str(out)],
                [
                    "report",
                    "--out",
                    str(out),
                    "--run",
                    str(Path(directory) / "corpus_run_missing.csv"),
                ],
            ):
                with self.subTest(argv=argv[0]):
                    with self.assertRaises(SystemExit) as raised:
                        corpus.main(argv)
                    self.assertEqual(raised.exception.code, 2)

    def test_outputs_are_ignored_by_git(self):

        names = [
            "x/corpus_run_1.csv",
            "x/corpus_summary_1.md",
            "x/corpus_compare_1.md",
            "x/corpus_summary_1_keys.csv",
            "x/sample.csv",
            "x/inventory.csv",
            "x/hand_values.csv",
        ]
        checked = subprocess.run(
            [git_executable(), "check-ignore", "--no-index", *names],
            cwd=corpus.REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            env=isolated_child_environment(self),
        )
        self.assertEqual(sorted(checked.stdout.split()), sorted(names))

    def test_children_run_from_the_repository_whatever_the_working_folder(self):

        with tempfile.TemporaryDirectory() as directory:
            previous = os.getcwd()
            os.chdir(directory)
            try:
                done = corpus._run_child(
                    [
                        sys.executable,
                        "-c",
                        (
                            "import os, sys, tools.ai_takeoff_corpus_worker; "
                            "sys.exit(not os.path.samefile(os.getcwd(), sys.argv[1]))"
                        ),
                        str(REPO_ROOT),
                    ],
                    60,
                )
            finally:
                os.chdir(previous)
        self.assertEqual(done, {"status": "ok", "error": ""})

    def test_missing_arguments_are_usage_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            out = str(Path(directory) / "out")
            for argv in (
                ["inventory", "--out", out],
                ["sample", "--out", out],
                ["report", "--out", out],
                [
                    "compare",
                    "--out",
                    out,
                    "--run",
                    str(Path(directory) / "corpus_run_x.csv"),
                ],
                ["compare", "--out", out, "--before", str(Path(directory) / "a.csv")],
            ):
                with self.subTest(argv=argv[0:1] + argv[3:]):
                    with self.assertRaises(SystemExit) as raised:
                        corpus.main(argv)
                    self.assertEqual(raised.exception.code, 2)


class HandValueTests(unittest.TestCase):
    def test_rows_are_parsed_and_bad_rows_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hand_values.csv"
            corpus.write_csv(
                path,
                [
                    {
                        "pdf": "a.pdf",
                        "page": "2",
                        "seed_x": "10",
                        "seed_y": "20.5",
                        "expected_sf": "279.31",
                    },
                    {
                        "pdf": "a.pdf",
                        "page": "x",
                        "seed_x": "1",
                        "seed_y": "1",
                        "expected_sf": "1",
                    },
                ],
                corpus.HAND_VALUE_COLUMNS,
            )
            values = corpus.hand_values(path)
            self.assertEqual(
                dict(values),
                {("a.pdf", 2): [{"seed_pts": [10.0, 20.5], "expected_sf": 279.31}]},
            )
            self.assertEqual(
                dict(corpus.hand_values(Path(directory) / "missing.csv")), {}
            )

    GOOD: ClassVar[dict] = {
        ("a.pdf", 2): [{"seed_pts": [1.0, 2.0], "expected_sf": 3.0}]
    }

    def read(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hand_values.csv"
            path.write_text(text, encoding="utf-8")
            return dict(corpus.hand_values(path))

    def test_a_bad_row_neither_registers_its_page_nor_hides_the_next_row(self):
        for bad in (
            "a.pdf,x,1,2,3",
            "a.pdf,3,oops,2,100",
            "a.pdf,3,1,oops,100",
            "a.pdf,3,1,2,oops",
            "a.pdf,3",
            "a.pdf",
        ):
            with self.subTest(bad=bad):
                self.assertEqual(
                    self.read(
                        f"pdf,page,seed_x,seed_y,expected_sf\n{bad}\na.pdf,2,1,2,3\n"
                    ),
                    self.GOOD,
                )

    def test_a_file_saved_by_excel_with_a_byte_order_mark_is_read(self):
        self.assertEqual(
            self.read("\ufeffpdf,page,seed_x,seed_y,expected_sf\na.pdf,2,1,2,3\n"),
            self.GOOD,
        )

    def test_a_file_without_a_needed_column_gives_no_values(self):
        for text in ("pdf,seed_x\na.pdf,1\n", "pdf,page,seed_x\na.pdf,2,1\n"):
            with self.subTest(text=text):
                self.assertEqual(self.read(text), {})


class SheetHintMergeTests(unittest.TestCase):
    def test_hints_join_their_page_rows_and_failures_are_marked(self):
        rows = [{"rel": "a.pdf", "page": 1}, {"rel": "a.pdf", "page": 2}]
        corpus.merge_sheet_hints(
            rows,
            "ok",
            [{"index": 1, "sheet_number": "S-102", "plan_scale_status": "nts"}],
        )
        self.assertEqual(
            rows,
            [
                {"rel": "a.pdf", "page": 1, "sheets_status": "ok"},
                {
                    "rel": "a.pdf",
                    "page": 2,
                    "sheets_status": "ok",
                    "sheet_number": "S-102",
                    "plan_scale_status": "nts",
                },
            ],
        )
        failed = [{"rel": "b.pdf", "page": 1}]
        corpus.merge_sheet_hints(failed, "hang", [])
        self.assertEqual(failed, [{"rel": "b.pdf", "page": 1, "sheets_status": "hang"}])

    def test_a_hint_never_replaces_a_measured_value(self):
        rows = [{"page": 1, "kind": KIND_PLAN}]
        corpus.merge_sheet_hints(rows, "ok", [{"index": 0, "kind": KIND_DETAIL}])
        self.assertEqual(rows, [{"page": 1, "kind": KIND_PLAN, "sheets_status": "ok"}])


def _plan(**values):
    row = {"rel": "a.pdf", "page": "1", "status": "ok", "kind": KIND_PLAN}
    row.update(values)
    return row


class CompareTests(unittest.TestCase):
    def test_before_and_after_metrics(self):
        before = [
            _plan(
                sheet_number="S0",
                scale_status="single",
                list_status="invalid_argument",
                extraction_truncated="True",
                proposal_status="changeset_too_large",
            ),
            _plan(
                page="2",
                sheet_number="S0",
                scale_status="multiple",
                list_status="ok",
                extraction_truncated="False",
                proposal_status="ok",
            ),
            {
                "rel": "a.pdf",
                "page": "3",
                "status": "ok",
                "kind": "detail",
                "sheet_number": "",
            },
        ]
        after = [
            _plan(
                sheet_number="S-101",
                scale_status="single",
                plan_scale_status="resolved",
                list_status="ok",
                extraction_truncated="True",
                box_quadrants_truncated="0",
                proposal_status="ok",
            ),
            _plan(
                page="2",
                sheet_number="S-102",
                scale_status="multiple",
                plan_scale_status="ambiguous",
                list_status="ok",
                extraction_truncated="False",
                box_quadrants_truncated="",
                proposal_status="ok",
            ),
            {
                "rel": "a.pdf",
                "page": "3",
                "status": "ok",
                "kind": "detail",
                "sheet_number": "S-501",
                "extraction_truncated": "True",
                "box_quadrants_truncated": "",
            },
        ]
        table = {
            name: (old, new) for name, old, new in corpus.compare_metrics(before, after)
        }
        self.assertEqual(table["Sheet number found"], ("2/3 (67%)", "3/3 (100%)"))
        self.assertEqual(
            table["Zero sheet numbers (S0 style)"], ("2/3 (67%)", "0/3 (0%)")
        )
        self.assertEqual(
            table["Sheet number repeated within its PDF"], ("2/3 (67%)", "0/3 (0%)")
        )
        self.assertEqual(
            table["Plan: one plan scale resolved"], ("1/2 (50%)", "1/2 (50%)")
        )
        self.assertEqual(
            table["Plan: region list over the segment cap (default filter)"],
            ("1/2 (50%)", "0/2 (0%)"),
        )
        self.assertEqual(
            table["Pages truncated (whole page)"], ("1/3 (33%)", "2/3 (67%)")
        )
        self.assertEqual(
            table["Truncated plan pages still truncated in a quarter-page box"],
            ("not measured", "0/1 (0%)"),
        )
        self.assertEqual(table["Plan: proposal failures"], ("1/2 (50%)", "0/2 (0%)"))
        for name in (
            "Plan: seeded region found (default width)",
            "Plan: wall-filter failure (default width)",
            "Plan: leak not flagged (region touches the box or fills 80%)",
        ):
            with self.subTest(name=name):
                self.assertEqual(table[name], ("not measured", "not measured"))
        seeded = [
            _plan(
                default_found="True",
                default_wall_failure="True",
                default_leak="False",
                default_touches_edge="True",
            ),
            _plan(page="2", default_found="False", default_wall_failure="True"),
            _plan(
                page="3",
                default_found="True",
                default_wall_failure="False",
                default_leak="True",
                default_box_ratio="0.9",
            ),
        ]
        later = {
            name: new for name, _old, new in corpus.compare_metrics(before, seeded)
        }
        self.assertEqual(
            later["Plan: seeded region found (default width)"], "2/3 (67%)"
        )
        self.assertEqual(
            later["Plan: wall-filter failure (default width)"], "2/3 (67%)"
        )
        self.assertEqual(
            later["Plan: leak not flagged (region touches the box or fills 80%)"],
            "1/3 (33%)",
        )
        with tempfile.TemporaryDirectory() as directory:
            first, second = (
                Path(directory) / "corpus_run_a.csv",
                Path(directory) / "corpus_run_b.csv",
            )
            corpus.write_csv(first, before, corpus.RUN_COLUMNS)
            corpus.write_csv(second, after, corpus.RUN_COLUMNS)
            text = corpus.compare(
                first, second, Path(directory) / "compare.md"
            ).read_text(encoding="utf-8")
        self.assertIn("| Plan: proposal failures | 1/2 (50%) | 0/2 (0%) |", text)
        self.assertIn("corpus_run_a", text)


class RunOrchestrationTests(unittest.TestCase):
    def test_a_hand_value_on_a_page_that_hangs_is_still_listed(self):

        def fake_child(command, timeout):
            step = command[3]
            if step == "prepare":
                Path(command[6]).write_text(
                    json.dumps(
                        {
                            "db": "x.mdb",
                            "bid_uid": "b",
                            "pdf": "p.pdf",
                            "pages": [{"uid": "u1", "index": 0}],
                        }
                    ),
                    encoding="utf-8",
                )
                return {"status": "ok", "error": ""}
            if step == "sheets":
                Path(command[5]).write_text(
                    json.dumps([{"index": 0, "sheet_number": "S-101"}]),
                    encoding="utf-8",
                )
                return {"status": "ok", "error": ""}
            return {"status": "hang", "error": "timeout after 1 s"}

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            (out / "files").mkdir()
            rel = "2025\\P1\\a.pdf"
            corpus.write_csv(
                out / "sample.csv",
                [{"rel": rel, "local": corpus.local_name(rel), "size": 1}],
                ("rel", "local", "size"),
            )
            corpus.write_csv(
                out / "hand_values.csv",
                [
                    {
                        "pdf": rel,
                        "page": "1",
                        "seed_x": "1",
                        "seed_y": "2",
                        "expected_sf": "120.5",
                    }
                ],
                corpus.HAND_VALUE_COLUMNS,
            )
            with mock.patch.object(corpus, "_run_child", fake_child):
                path = corpus.run(out, 1, sys.executable)
            (row,) = corpus.read_csv(path)
        self.assertEqual(
            (
                row["status"],
                row["hand_expected_sf"],
                row["sheet_number"],
                row["sheets_status"],
            ),
            ("hang", "120.5", "S-101", "ok"),
        )


class RunFailureTests(unittest.TestCase):
    def test_a_pdf_that_cannot_be_prepared_is_one_failed_row_and_main_runs(self):

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            rel = "2025\\P1\\a.pdf"
            corpus.write_csv(
                out / "sample.csv",
                [{"rel": rel, "local": corpus.local_name(rel), "size": 1}],
                ("rel", "local", "size"),
            )
            failing = mock.patch.object(
                corpus,
                "_run_child",
                lambda command, timeout: {
                    "status": "crash",
                    "error": "exit 3221225477: no exception line",
                },
            )
            printed = io.StringIO()
            with failing, contextlib.redirect_stdout(printed):
                self.assertEqual(
                    corpus.main(["run", "--out", str(out), "--timeout", "5"]), 0
                )
            (row,) = corpus.read_csv(Path(printed.getvalue().strip()))
        self.assertEqual(
            (row["rel"], row["page"], row["status"]), (rel, "", "prepare_crash")
        )

    def test_long_paths_that_are_already_prefixed_are_kept(self):
        prefixed = "\\\\?\\C:\\x\\y.pdf"
        self.assertEqual(corpus.long_path(Path(prefixed)), prefixed)


class PlanPageCapTests(unittest.TestCase):
    def run_with(self, cap):

        measured = []

        def fake_child(command, timeout):
            step = command[3]
            if step == "prepare":
                pages = [{"uid": f"u{i}", "index": i} for i in range(5)]
                Path(command[6]).write_text(
                    json.dumps(
                        {"db": "x.mdb", "bid_uid": "b", "pdf": "p.pdf", "pages": pages}
                    ),
                    encoding="utf-8",
                )
                return {"status": "ok", "error": ""}
            if step == "sheets":
                kinds = ["plan", "plan", "detail", "plan", "plan"]
                Path(command[5]).write_text(
                    json.dumps(
                        [{"index": i, "kind": kind} for i, kind in enumerate(kinds)]
                    ),
                    encoding="utf-8",
                )
                return {"status": "ok", "error": ""}
            measured.append(command[5])
            Path(command[7]).write_text(
                json.dumps({"status": "ok", "kind": "plan"}), encoding="utf-8"
            )
            return {"status": "ok", "error": ""}

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            rel = "2025\\P1\\a.pdf"
            corpus.write_csv(
                out / "sample.csv",
                [{"rel": rel, "local": corpus.local_name(rel), "size": 1}],
                ("rel", "local", "size"),
            )
            with mock.patch.object(corpus, "_run_child", fake_child):
                path = corpus.run(out, 1, sys.executable, max_plan_pages=cap)
            rows = corpus.read_csv(path)
        return measured, [(row["page"], row["status"], row["kind"]) for row in rows]

    def test_at_most_n_plan_pages_spread_over_the_set_are_measured(self):
        measured, rows = self.run_with(2)
        self.assertEqual(measured, ["u0", "u4"])
        self.assertEqual(
            rows,
            [
                ("1", "ok", "plan"),
                ("2", "not_measured", "plan"),
                ("3", "not_measured", "detail"),
                ("4", "not_measured", "plan"),
                ("5", "ok", "plan"),
            ],
        )

    def test_without_a_cap_every_page_is_measured(self):
        measured, rows = self.run_with(None)
        self.assertEqual(measured, ["u0", "u1", "u2", "u3", "u4"])
        self.assertEqual([status for _page, status, _kind in rows], ["ok"] * 5)


class RunEndToEndTests(unittest.TestCase):
    @skips.requires_access
    def test_a_synthetic_sample_runs_end_to_end_with_a_hand_value(self):

        title = (
            "BT /F1 14 Tf 450 60 Td (FOUNDATION PLAN) Tj ET\n"
            'BT /F1 9 Tf 450 45 Td (SCALE: 1/8" = 1\'-0") Tj ET\n'
            "BT /F1 20 Tf 520 20 Td (S-101) Tj ET\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            rel = "2025\\P1\\01. Drawings\\1. Drawings\\3. Structural\\S-101.pdf"
            (out / "files").mkdir()
            write_content_pdf(
                out / "files" / corpus.local_name(rel), fx.s101_content() + title
            )
            corpus.write_csv(
                out / "sample.csv",
                [{"rel": rel, "local": corpus.local_name(rel), "size": 1}],
                ("rel", "local", "size"),
            )
            corpus.write_csv(
                out / "hand_values.csv",
                [
                    {
                        "pdf": rel,
                        "page": "1",
                        "seed_x": fx.SEED_PTS[0],
                        "seed_y": fx.SEED_PTS[1],
                        "expected_sf": round(fx.ROOM_AREA_SF, 2),
                    }
                ],
                corpus.HAND_VALUE_COLUMNS,
            )
            path = corpus.run(out, 300, sys.executable)
            (row,) = corpus.read_csv(path)
            summary = (
                (out / path.name.replace("run_", "summary_", 1))
                .with_suffix(".md")
                .read_text(encoding="utf-8")
            )
        self.assertEqual(
            (
                row["status"],
                row["sheets_status"],
                row["sheet_number"],
                row["plan_scale_status"],
                row["proposal_status"],
            ),
            ("ok", "ok", "S-101", "resolved", "ok"),
        )
        self.assertLess(abs(float(row["hand_error_pct"])), 0.5)
        self.assertIn("| Hand values within 0.5% | 1/1 (100%) |", summary)
        self.assertNotIn("IGNORE", summary)
        self.assertNotIn("OFFICE", summary)


class LegacyHelperTests(unittest.TestCase):
    def test_edge_cases_of_the_legacy_page_reading(self):
        self.assertFalse(corpus.in_title_block(_line("X"), 0.0, 100.0))
        self.assertEqual(
            [(h.label, h.sf1) for h in parse_scales('1.5"=1\'-0"')],
            [('1.5"=1\'-0"', 1.5)],
        )
        self.assertEqual(parse_scales('0"=1\'-0"'), [])
        self.assertEqual(parse_scales("1\"=0'"), [])
        tie = [_line("S-101", 2000, 1500, 10), _line("S-102", 2100, 1500, 10)]
        self.assertEqual(sheet_number(tie, 2592, 1728), "S-101")
        titles = [
            _line("FOUNDATION PLAN", 2000, 1600, 14),
            _line("SECOND FLOOR PLAN", 2000, 1650, 12),
        ]
        self.assertEqual(classify_page(titles, 2592, 1728)[1], "FOUNDATION PLAN")

    def test_every_failure_category_is_reported(self):
        row = {
            "rel": "a.pdf",
            "page": "1",
            "status": "ok",
            "kind": KIND_PLAN,
            "sheet_number": "S-1",
            "extraction_truncated": "True",
            "scale_status": "multiple",
            "list_status": "invalid_argument",
            "seed_unlocated": "36.0",
            "filtered_status": "empty",
            "peak_mb": "512",
        }
        names = dict(corpus.failure_categories([row]))
        for name in (
            "extraction over 250,000 pieces",
            "plan with several scales",
            "find_regions list: invalid_argument",
            "plan: raster may have closed unseen openings",
            "plan: no region with wall-width filter",
        ):
            with self.subTest(name=name):
                self.assertIn(name, names)
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_x.csv"
            corpus.write_csv(run_csv, [row], corpus.RUN_COLUMNS)
            text = corpus.report(run_csv, Path(directory) / "s.md").read_text(
                encoding="utf-8"
            )
        self.assertIn("| peak_mb | 512 | 512 | 512 | 512 |", text)


class NotMeasuredReportTests(unittest.TestCase):
    def test_pages_skipped_by_the_plan_page_cap_are_not_failures(self):
        rows = [{"rel": "a.pdf", "page": "1", "status": "ok", "kind": KIND_PLAN}]
        rows += [
            {"rel": "a.pdf", "page": str(page), "status": "not_measured"}
            for page in range(2, 11)
        ]
        names = dict(corpus.failure_categories(rows))
        self.assertFalse([name for name in names if "not_measured" in name])
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_x.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            text = corpus.report(run_csv, Path(directory) / "s.md").read_text(
                encoding="utf-8"
            )
        self.assertIn(
            "| Page measured without crash, hang or error | 1/1 (100%) |", text
        )
        self.assertNotIn("not_measured (", text)


class FailureCategoryTests(unittest.TestCase):
    def names(self, **fields):
        row = {
            "rel": "a.pdf",
            "page": "1",
            "status": "ok",
            "kind": KIND_NOTES,
            "sheet_number": "S-1",
        }
        row.update(fields)
        return {name for name, _members in corpus.failure_categories([row])}

    def test_a_clean_page_has_no_category_and_unmeasured_pages_are_skipped(self):
        self.assertEqual(self.names(), set())
        self.assertEqual(self.names(status="not_measured"), set())

    def test_failed_pages_are_listed_by_status_and_error_and_nothing_else(self):
        self.assertEqual(
            self.names(status="timeout", error="hang", sheet_number=""),
            {"page failed: timeout (hang)"},
        )
        self.assertEqual(
            self.names(status="crash", sheet_number=""), {"page failed: crash ()"}
        )

    def test_a_row_without_a_status_is_a_failure_with_an_empty_status(self):
        row = {"rel": "a.pdf", "page": "1", "kind": KIND_NOTES, "sheet_number": "S-1"}
        self.assertEqual(
            [name for name, _members in corpus.failure_categories([row])],
            ["page failed:  ()"],
        )

    def test_page_content_categories_follow_their_flags_exactly(self):
        cases = (
            ({"content": "raster_only"}, "raster-only page (no vectors, no text)"),
            ({"outlined_text": "True"}, "text drawn as outlines (no extractable text)"),
            ({"extraction_truncated": "True"}, "extraction over 250,000 pieces"),
            ({"kind": KIND_UNKNOWN}, "page kind not recognised"),
            ({"sheet_number": ""}, "sheet number not found"),
            ({"sheet_number": None}, "sheet number not found"),
        )
        for fields, name in cases:
            with self.subTest(fields=fields):
                self.assertEqual(self.names(**fields), {name})
        for fields in (
            {"content": "vector"},
            {"outlined_text": "False"},
            {"extraction_truncated": "False"},
            {"kind": KIND_PLAN},
        ):
            with self.subTest(clean=fields):
                self.assertEqual(self.names(**fields), set())

    def test_scale_categories_apply_to_plans_only(self):
        for scale in ("none", "graphic_only"):
            with self.subTest(scale=scale):
                self.assertEqual(
                    self.names(kind=KIND_PLAN, scale_status=scale),
                    {"plan without a readable scale"},
                )
                self.assertEqual(
                    self.names(kind=KIND_DETAIL, scale_status=scale), set()
                )
        self.assertEqual(
            self.names(kind=KIND_PLAN, scale_status="multiple"),
            {"plan with several scales"},
        )
        self.assertEqual(self.names(kind=KIND_DETAIL, scale_status="multiple"), set())
        self.assertEqual(self.names(kind=KIND_PLAN, scale_status="single"), set())

    def test_find_regions_statuses_are_reported_per_call_for_plans_only(self):
        for prefix in ("list", "filtered", "seed"):
            for status in ("invalid_argument", "deadline", "exception:ValueError"):
                with self.subTest(prefix=prefix, status=status):
                    self.assertEqual(
                        self.names(kind=KIND_PLAN, **{f"{prefix}_status": status}),
                        {f"find_regions {prefix}: {status}"},
                    )
            for status in ("ok", "empty", "truncated", "skipped", ""):
                with self.subTest(prefix=prefix, quiet=status):
                    fields = {f"{prefix}_status": status}
                    self.assertEqual(
                        self.names(kind=KIND_PLAN, **fields)
                        - {"plan: no region with wall-width filter"},
                        set(),
                    )
            self.assertEqual(
                self.names(kind=KIND_NOTES, **{f"{prefix}_status": "invalid_argument"}),
                set(),
            )

    def test_plan_outcomes_are_categorised_by_their_thresholds(self):
        plan = {"kind": KIND_PLAN}
        self.assertEqual(
            self.names(filtered_status="empty", **plan),
            {"plan: no region with wall-width filter"},
        )
        self.assertEqual(
            self.names(seed_method="raster", **plan),
            {"plan: seeded region fell back to raster"},
        )
        self.assertEqual(self.names(seed_method="vector", **plan), set())
        for unlocated in ("36.0", 12):
            self.assertEqual(
                self.names(seed_unlocated=unlocated, **plan),
                {"plan: raster may have closed unseen openings"},
            )
        for unlocated in ("", None, "None"):
            self.assertEqual(self.names(seed_unlocated=unlocated, **plan), set())
        self.assertEqual(
            self.names(filtered_seconds="10.5", **plan),
            {"plan: find_regions slower than 10 s"},
        )
        for seconds in ("10.0", "9.9", "", None):
            self.assertEqual(self.names(filtered_seconds=seconds, **plan), set())
        for error in ("0.6", "-0.51", 7):
            self.assertEqual(
                self.names(hand_error_pct=error, **plan),
                {"hand value off by more than 0.5%"},
            )
        for error in ("0.5", "-0.5", "", None):
            self.assertEqual(self.names(hand_error_pct=error, **plan), set())
        non_plan = {
            "filtered_status": "empty",
            "seed_method": "raster",
            "seed_unlocated": "9",
            "filtered_seconds": "99",
            "hand_error_pct": "9",
        }
        self.assertEqual(self.names(**non_plan), set())

    def test_the_most_frequent_category_comes_first_and_keeps_its_pages(self):
        rows = [
            {"rel": "a.pdf", "page": "1", "status": "ok", "kind": KIND_NOTES},
            {
                "rel": "a.pdf",
                "page": "2",
                "status": "ok",
                "kind": KIND_UNKNOWN,
                "sheet_number": "S-1",
            },
            {"rel": "a.pdf", "page": "3", "status": "ok", "kind": KIND_NOTES},
        ]
        categories = corpus.failure_categories(rows)
        self.assertEqual(
            [(name, [row["page"] for row in members]) for name, members in categories],
            [
                ("sheet number not found", ["1", "3"]),
                ("page kind not recognised", ["2"]),
            ],
        )

    def test_a_failed_page_after_an_unmeasured_one_is_still_listed(self):
        rows = [{"status": "not_measured"}, {"status": "hang", "error": "e"}]
        self.assertEqual(
            corpus.failure_categories(rows), [("page failed: hang (e)", [rows[1]])]
        )


class SamplingBoundaryTests(unittest.TestCase):
    def test_structural_files_sit_at_least_six_levels_deep_in_a_known_year(self):
        parts = corpus.structural_parts
        folder = ("P1", "01. Drawings", "1. Drawings", "3. Structural")
        self.assertEqual(
            parts(
                str(
                    Path(
                        "2024",
                        "P1",
                        "01. Drawings",
                        "1. Drawings",
                        "3. Structural",
                        "S.pdf",
                    )
                )
            ),
            ("2024", "P1"),
        )
        self.assertIsNone(
            parts(
                str(Path("2024", "P1", "01. Drawings", "1. Drawings", "3. Structural"))
            )
        )
        self.assertIsNone(parts(str(Path("1999", *folder, "S.pdf"))))
        self.assertIsNone(
            parts(
                str(
                    Path(
                        "2024", "P1", "01. Drawings", "1. Drawings", "2. Arch", "S.pdf"
                    )
                )
            )
        )

    def test_files_of_exactly_the_size_limit_are_still_sampled(self):
        rows = [
            {"rel": _structural("2024", "P1", "S-101.pdf"), "size": "1000"},
            {"rel": _structural("2024", "P2", "S-101.pdf"), "size": "1001"},
        ]
        chosen = corpus.stratified_sample(rows, 5, max_bytes=1000)
        self.assertEqual([row["size"] for row in chosen], ["1000"])

    def test_files_outside_the_structural_folders_are_skipped_wherever_they_are(self):
        structural = {"rel": _structural("2025", "A", "S-1.pdf"), "size": "1"}
        rows = [{"rel": "x.pdf", "size": "1"}, structural]
        self.assertEqual(corpus.stratified_sample(rows, 2), [structural])


class ReportExactnessTests(unittest.TestCase):
    def rows(self):
        plan = {
            "rel": _structural("2024", "J1", "a.pdf"),
            "page": "1",
            "status": "ok",
            "kind": KIND_PLAN,
            "content": "vector_and_text",
            "text_runs": "5",
            "sheet_number": "S-1",
            "scale_status": "single",
            "page_size_class": "ARCH D 24x36",
            "rotation": "0",
            "visible_offset": "no",
            "seconds": "1.0",
            "list_seconds": "0.5",
            "filtered_status": "ok",
            "filtered_regions": "2",
            "filtered_seconds": "2.0",
            "seed_status": "ok",
            "seed_method": "vector",
            "seed_seconds": "3.0",
            "proposal_status": "ok",
            "kinds_wall": "10",
            "kinds_dashed": "1",
            "kinds_thin": "2",
            "kinds_symbol": "3",
            "widths": '{"<0.5": 4, ">=2": 6}',
            "peak_mb": "100",
        }
        notes = {
            "rel": _structural("2024", "J1", "a.pdf"),
            "page": "2",
            "status": "ok",
            "kind": KIND_NOTES,
            "content": "text_only",
            "text_runs": "0",
            "sheet_number": "",
            "scale_status": "none",
            "page_size_class": "Letter",
            "rotation": "90",
            "visible_offset": "yes",
            "seconds": "3.0",
            "kinds_wall": "1",
            "kinds_dashed": "0",
            "kinds_thin": "0",
            "kinds_symbol": "0",
            "widths": '{"<0.5": 1}',
            "peak_mb": "300",
        }
        hung = {
            "rel": _structural("2025", "J2", "b.pdf"),
            "page": "1",
            "status": "timeout",
            "error": "hang",
            "seconds": "9.0",
        }
        return [plan, notes, hung]

    def report_lines(self, rows):
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_x.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            return (
                corpus.report(run_csv, Path(directory) / "s.md")
                .read_text(encoding="utf-8")
                .splitlines()
            )

    def section(self, lines, heading):
        start = lines.index(heading) + 1
        end = next(
            (i for i in range(start, len(lines)) if lines[i].startswith("## ")),
            len(lines),
        )
        return [line for line in lines[start:end] if line]

    def test_pass_rates_count_the_right_pages(self):
        lines = self.report_lines(self.rows())
        self.assertIn("PDFs: 2; pages: 3; plan-like pages: 1.", lines)
        self.assertEqual(
            self.section(lines, "## Pass rates")[2:],
            [
                "| Page measured without crash, hang or error | 2/3 (67%) |",
                "| Vector content | 1/2 (50%) |",
                "| Extractable text | 1/2 (50%) |",
                "| Sheet number found | 1/2 (50%) |",
                "| Page kind recognised | 2/2 (100%) |",
                "| Plan: numeric scale read | 1/1 (100%) |",
                "| Plan: under the 20,000 region cap (filtered) | 1/1 (100%) |",
                "| Plan: regions found with wall-width filter | 1/1 (100%) |",
                "| Plan: seeded call returned a vector region | 1/1 (100%) |",
                "| Plan: changeset proposed (never applied) | 1/1 (100%) |",
                "| Hand values within 0.5% | n/a |",
            ],
        )

    def test_the_page_mix_lists_each_value_with_its_count(self):
        lines = self.report_lines(self.rows())
        self.assertEqual(
            self.section(lines, "## Page mix"),
            [
                "- kind: plan 1, general_notes 1",
                "- content: vector_and_text 1, text_only 1",
                "- scale_status: single 1, none 1",
                "- page_size_class: ARCH D 24x36 1, Letter 1",
                "- rotation: 0 1, 90 1",
                "- visible_offset: no 1, yes 1",
            ],
        )

    def test_timing_percentiles_interpolate_and_skip_measures_without_values(self):
        lines = self.report_lines(self.rows())
        self.assertEqual(
            self.section(lines, "## Timing percentiles (seconds)")[2:],
            [
                "| seconds | 3.00 | 7.80 | 8.88 | 9.00 |",
                "| list_seconds | 0.50 | 0.50 | 0.50 | 0.50 |",
                "| filtered_seconds | 2.00 | 2.00 | 2.00 | 2.00 |",
                "| seed_seconds | 3.00 | 3.00 | 3.00 | 3.00 |",
                "| peak_mb | 200 | 280 | 298 | 300 |",
            ],
        )
        rows = self.rows()
        for row in rows:
            row.pop("list_seconds", None)
            row.pop("peak_mb", None)
        text = "\n".join(self.report_lines(rows))
        self.assertNotIn("| list_seconds |", text)
        self.assertNotIn("| peak_mb |", text)

    def test_failure_categories_and_project_line_kinds_are_listed_per_project(self):
        lines = self.report_lines(self.rows())
        self.assertEqual(
            self.section(lines, "## Failure categories (most frequent first)"),
            [
                "- **sheet number not found**: 1 page(s). Examples: P01 p2",
                "- **page failed: timeout (hang)**: 1 page(s). Examples: P02 p1",
            ],
        )
        self.assertEqual(
            self.section(lines, "## Line kinds and widths by project (proxy for firm)")[
                2:
            ],
            ["| J01 | 2 | 11 | 1 | 2 | 3 | <0.5 5, >=2 6 |"],
        )

    def test_outlined_text_rates_count_pages_with_segments_but_no_text_runs(self):
        rows = self.rows()
        rows[0]["segments"] = "4"
        rows[1]["segments"] = "4"
        line = "| Vector pages without any text (outlined text) | {} |"
        self.assertIn(
            line.format("1/2 (50%)"),
            self.section(self.report_lines(rows), "## Outlined text"),
        )
        rows[1]["segments"] = "0"
        self.assertIn(
            line.format("0/2 (0%)"),
            self.section(self.report_lines(rows), "## Outlined text"),
        )

    def test_pages_without_a_seeded_call_are_outside_the_vector_region_rate(self):
        lines = _report_lines(
            [
                _plan_row(1, seed_status="ok", seed_method="vector"),
                _plan_row(2, seed_status="skipped"),
                _plan_row(3),
            ]
        )
        self.assertIn(
            "| Plan: seeded call returned a vector region | 1/1 (100%) |", lines
        )

    def test_extractable_text_counts_the_pages_with_text(self):
        rows = [_plan_row(page) for page in range(1, 4)]
        rows.append(_plan_row(4, text_runs=0))
        self.assertIn("| Extractable text | 3/4 (75%) |", _report_lines(rows))

    def test_the_width_histogram_is_sorted_by_width_class(self):
        lines = _report_lines([_plan_row(1, widths='{">=2": 6, "<0.5": 4}')])
        self.assertEqual(
            self.section(lines, "## Line kinds and widths by project (proxy for firm)")[
                2:
            ],
            ["| J01 | 1 | 0 | 0 | 0 | 0 | <0.5 4, >=2 6 |"],
        )


class ReportPredicateTests(unittest.TestCase):
    def test_a_region_that_escaped_without_a_leak_warning_is_a_missed_leak(self):
        base = {"default_found": "True", "default_leak": "False"}
        self.assertTrue(corpus._leak_missed(dict(base, default_touches_edge="True")))
        self.assertTrue(corpus._leak_missed(dict(base, default_box_ratio="0.81")))
        self.assertFalse(corpus._leak_missed(dict(base, default_box_ratio="0.8")))
        self.assertFalse(corpus._leak_missed(dict(base, default_touches_edge="False")))
        self.assertFalse(
            corpus._leak_missed(
                dict(base, default_leak="True", default_touches_edge="True")
            )
        )
        self.assertFalse(
            corpus._leak_missed(
                {"default_found": "False", "default_touches_edge": "True"}
            )
        )
        self.assertTrue(
            corpus._leak_missed({"heavy_found": "True", "heavy_box_ratio": "0.9"})
        )
        self.assertFalse(
            corpus._leak_missed({"default_found": "True", "default_box_ratio": ""})
        )

    def test_a_seeded_call_is_slow_above_half_the_proxy_timeout(self):
        self.assertFalse(corpus._slow({"zero_seconds": "60.0"}))
        self.assertTrue(corpus._slow({"zero_seconds": "60.01"}))
        self.assertTrue(corpus._slow({"heavy_seconds": "100"}))
        self.assertFalse(corpus._slow({"default_seconds": ""}))
        self.assertFalse(corpus._slow({}))

    def test_a_hand_value_is_within_half_a_percent_either_way(self):
        within = corpus._hand_within
        self.assertTrue(within({"hand_error_pct": "0.5"}))
        self.assertTrue(within({"hand_error_pct": "-0.5"}))
        self.assertFalse(within({"hand_error_pct": "0.51"}))
        self.assertFalse(within({"hand_error_pct": "-0.51"}))
        self.assertFalse(within({"hand_error_pct": ""}))
        self.assertFalse(within({}))

    def test_rates_medians_examples_and_identifiers_are_formatted_for_the_summary(self):
        self.assertEqual(corpus._rate([], bool), "n/a")
        self.assertEqual(corpus._rate([1, 0, 1], bool), "2/3 (67%)")
        self.assertEqual(corpus._median([3.0, None, 1.0]), "2.00")
        self.assertEqual(corpus._median([None]), "n/a")
        ids = {"a.pdf": "P01"}
        rows = [{"rel": "a.pdf", "page": str(page)} for page in range(1, 6)]
        self.assertEqual(corpus._example(rows, ids), "P01 p1; P01 p2; P01 p3")
        self.assertEqual(corpus._example(rows, ids, limit=1), "P01 p1")
        many = [{"rel": f"{index:03d}/p.pdf"} for index in range(100)]
        pdf_ids, project_ids = corpus.corpus_ids(many)
        self.assertEqual(pdf_ids["000/p.pdf"], "P001")
        self.assertEqual(pdf_ids["099/p.pdf"], "P100")
        self.assertEqual(project_ids["p.pdf"], "J01")
        few, projects = corpus.corpus_ids([{"rel": "a/b.pdf"}, {"rel": "c/d.pdf"}])
        self.assertEqual((few["a/b.pdf"], projects["b.pdf"]), ("P01", "J01"))
        self.assertEqual(corpus._project("only.pdf"), "only.pdf")

    def test_seeded_pages_and_percentiles_follow_their_definitions(self):
        rows = [
            {"default_found": "True"},
            {"default_found": "False"},
            {"default_found": ""},
            {},
        ]
        self.assertEqual(len(corpus._seeded(rows, "default")), 2)
        self.assertIsNone(corpus.percentile([], 0.5))
        self.assertEqual(corpus.percentile([4.0], 0.99), 4.0)
        self.assertEqual(corpus.percentile([1.0, 2.0, 3.0, 4.0], 0.5), 2.5)
        self.assertAlmostEqual(corpus.percentile([1.0, 2.0, 3.0, 4.0], 0.9), 3.7)
        self.assertEqual(corpus.percentile([None, 5.0, 1.0], 0.0), 1.0)


class CommandLineDefaultsTests(unittest.TestCase):
    def run_main(self, arguments, **patches):

        error = io.StringIO()
        with (
            contextlib.redirect_stderr(error),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.ExitStack() as stack,
        ):
            for name, replacement in patches.items():
                stack.enter_context(mock.patch.object(corpus, name, replacement))
            try:
                return corpus.main(arguments), error.getvalue()
            except SystemExit as exit_request:
                return exit_request.code, error.getvalue()

    def test_sampling_defaults_to_thirty_pdfs_of_at_most_150_megabytes(self):

        calls = []
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            out.mkdir()
            with open(
                out / "inventory.csv", "w", newline="", encoding="utf-8"
            ) as handle:
                csv.writer(handle).writerow(["rel", "size"])
            code, _error = self.run_main(
                ["sample", "--out", str(out)],
                stratified_sample=lambda rows, count, max_bytes: (
                    calls.append((count, max_bytes)) or []
                ),
            )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [(30, 150 * 1024 * 1024)])

    def test_the_size_cap_and_count_come_from_the_command_line(self):

        calls = []
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            out.mkdir()
            with open(
                out / "inventory.csv", "w", newline="", encoding="utf-8"
            ) as handle:
                csv.writer(handle).writerow(["rel", "size"])
            self.run_main(
                ["sample", "--out", str(out), "--count", "7", "--max-mb", "2"],
                stratified_sample=lambda rows, count, max_bytes: (
                    calls.append((count, max_bytes)) or []
                ),
            )
        self.assertEqual(calls, [(7, 2 * 1024 * 1024)])

    def test_a_run_uses_a_180_second_child_timeout_unless_told_otherwise(self):
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            out.mkdir()
            (out / "sample.csv").write_text("rel\n", encoding="utf-8")

            def fake(*args):
                return calls.append(args) or "run.csv"

            self.run_main(["run", "--out", str(out)], run=fake)
            self.run_main(
                ["run", "--out", str(out), "--timeout", "30", "--max-plan-pages", "4"],
                run=fake,
            )
        self.assertEqual(calls[0][1], 180.0)
        self.assertIsNone(calls[0][3])
        self.assertEqual((calls[1][1], calls[1][3]), (30.0, 4))

    def test_an_output_folder_inside_the_repository_is_refused_with_the_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            repository = Path(folder) / "repository"
            source = Path(folder) / "share"
            repository.mkdir()
            source.mkdir()
            target = repository / "corpus_out"
            code, error = self.run_main(
                ["inventory", "--out", str(target), "--source", str(source)],
                REPO_ROOT=repository,
            )
            self.assertFalse(target.exists())
        self.assertEqual(code, 2)
        self.assertTrue(
            error.endswith(
                "error: --out must be outside the repository "
                "(the corpus is confidential)\n"
            ),
            error,
        )

    def test_the_output_folder_is_created_when_it_is_missing(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            tempfile.TemporaryDirectory() as source,
        ):
            target = Path(folder) / "a" / "b"
            code, _error = self.run_main(
                ["inventory", "--out", str(target), "--source", source],
                inventory=lambda source, out: [],
            )
            self.assertEqual(code, 0)
            self.assertTrue(target.is_dir())

    def test_sampling_prints_the_chosen_files_one_per_line(self):

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            out.mkdir()
            with open(
                out / "inventory.csv", "w", newline="", encoding="utf-8"
            ) as handle:
                csv.writer(handle).writerow(["rel", "size"])
            printed = io.StringIO()
            with (
                contextlib.redirect_stdout(printed),
                mock.patch.object(
                    corpus,
                    "stratified_sample",
                    lambda *a, **k: [{"rel": "a.pdf"}, {"rel": "b.pdf"}],
                ),
            ):
                corpus.main(["sample", "--out", str(out)])
        self.assertEqual(printed.getvalue().splitlines(), ["a.pdf", "b.pdf"])

    def test_an_unknown_command_is_a_usage_error(self):
        with tempfile.TemporaryDirectory() as folder:
            code, error = self.run_main(["nonsense", "--out", folder])
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", error)

    def test_the_default_root_is_used_without_an_output_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "share"
            source.mkdir()
            root = Path(folder) / "root"
            code, _error = self.run_main(
                ["inventory", "--source", str(source)], DEFAULT_ROOT=root
            )
            self.assertEqual(code, 0)
            self.assertTrue((root / "inventory.csv").is_file())

    def test_sampling_with_a_source_builds_a_missing_inventory(self):
        with tempfile.TemporaryDirectory() as folder:
            source, out = Path(folder) / "share", Path(folder) / "out"
            rel = _structural("2025", "A", "S-1.pdf")
            (source / rel).parent.mkdir(parents=True)
            (source / rel).write_bytes(b"x")
            code, _error = self.run_main(
                ["sample", "--source", str(source), "--out", str(out)]
            )
            self.assertEqual(code, 0)
            for name in ("inventory.csv", "sample.csv"):
                with self.subTest(name=name):
                    self.assertEqual(
                        [row["rel"] for row in corpus.read_csv(out / name)], [rel]
                    )

    def test_a_run_file_outside_the_source_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "share"
            source.mkdir()
            run_csv = Path(folder) / "corpus_run_1.csv"
            corpus.write_csv(run_csv, [_plan_row(1)], corpus.RUN_COLUMNS)
            code, error = self.run_main(
                [
                    "report",
                    "--source",
                    str(source),
                    "--out",
                    str(Path(folder) / "out"),
                    "--run",
                    str(run_csv),
                ]
            )
            self.assertEqual(code, 0, error)
            self.assertTrue((Path(folder) / "corpus_summary_1.md").is_file())


class ReportTests(unittest.TestCase):
    def test_report_has_rates_categories_and_no_unlisted_content(self):
        rows = [
            {
                "rel": "2024\\P1\\S-101.pdf",
                "page": "1",
                "status": "ok",
                "seconds": "2.0",
                "kind": KIND_PLAN,
                "content": "vector_and_text",
                "text_runs": "40",
                "sheet_number": "S-101",
                "title": "FOUNDATION PLAN",
                "scale_status": "none",
                "filtered_status": "ok",
                "filtered_regions": "3",
                "filtered_seconds": "12.5",
                "seed_status": "ok",
                "seed_method": "raster",
                "widths": '{"<0.5": 10}',
                "kinds_wall": "5",
                "seed_area_sf": "101.2",
                "hand_expected_sf": "100",
                "hand_error_pct": "1.2",
            },
            {
                "rel": "2024\\P1\\S-102.pdf",
                "page": "2",
                "status": "hang",
                "error": "timeout after 180 s",
                "seconds": "180",
            },
            {
                "rel": "2025\\P2\\S-201.pdf",
                "page": "1",
                "status": "ok",
                "seconds": "1.0",
                "kind": KIND_UNKNOWN,
                "content": "raster_only",
                "text_runs": "0",
                "outlined_text": "True",
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "run_x.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            text = corpus.report(run_csv, Path(directory) / "summary_x.md").read_text(
                encoding="utf-8"
            )
        self.assertIn(
            "| Page measured without crash, hang or error | 2/3 (67%) |", text
        )
        self.assertIn("| Hand values within 0.5% | 0/1 (0%) |", text)
        self.assertIn("## Hand values", text)
        self.assertNotIn("Not measured", text)
        for category in (
            "page failed: hang (timeout after 180 s)",
            "raster-only page (no vectors, no text)",
            "text drawn as outlines (no extractable text)",
            "plan without a readable scale",
            "plan: seeded region fell back to raster",
            "plan: find_regions slower than 10 s",
            "hand value off by more than 0.5%",
        ):
            with self.subTest(category=category):
                self.assertIn(category, text)
        for private in ("2024", "S-101", "S-102", "FOUNDATION PLAN", ".pdf"):
            with self.subTest(private=private):
                self.assertNotIn(private, text)
        self.assertIn("| P01 | 1 | 100 | 101.2 | 1.2 |", text)
        self.assertIn("Examples: P02 p2", text)
        categories = dict(corpus.failure_categories([dict(row) for row in rows]))
        self.assertEqual(len(categories["page failed: hang (timeout after 180 s)"]), 1)

    def test_hand_values_that_failed_are_listed_and_counted(self):
        rows = [
            {
                "rel": "a.pdf",
                "page": "1",
                "status": "ok",
                "kind": KIND_PLAN,
                "hand_expected_sf": "100",
                "seed_area_sf": "100.2",
                "hand_error_pct": "0.2",
            },
            {
                "rel": "a.pdf",
                "page": "2",
                "status": "ok",
                "kind": KIND_PLAN,
                "hand_expected_sf": "50",
            },
            {"rel": "a.pdf", "page": "3", "status": "hang", "hand_expected_sf": "75"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_x.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            text = corpus.report(run_csv, Path(directory) / "s.md").read_text(
                encoding="utf-8"
            )
        self.assertIn("| Hand values within 0.5% | 1/3 (33%) |", text)
        self.assertIn("| P01 | 2 | 50 | none | n/a |", text)
        self.assertIn("| P01 | 3 | 75 | none | n/a |", text)

    def test_the_key_file_stays_next_to_the_summary(self):
        rows = [
            {"rel": "2025\\B\\b.pdf", "page": "1", "status": "ok"},
            {"rel": "2025\\A\\a.pdf", "page": "1", "status": "ok"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_x.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            corpus.report(run_csv, Path(directory) / "corpus_summary_x.md")
            keys = corpus.read_csv(Path(directory) / "corpus_summary_x_keys.csv")
        self.assertEqual(
            [(row["id"], row["project"], row["rel"]) for row in keys],
            [("P01", "J01", "2025\\A\\a.pdf"), ("P02", "J02", "2025\\B\\b.pdf")],
        )

    def test_pentest_sections(self):
        def plan(page, rel="2025\\A\\a.pdf", **values):
            row = {
                "rel": rel,
                "page": str(page),
                "status": "ok",
                "kind": KIND_PLAN,
                "text_runs": "50",
                "segments": "900",
            }
            row.update({key: str(value) for key, value in values.items()})
            return row

        rows = [
            plan(
                1,
                suggestion_removes_dominant=True,
                default_found=True,
                default_touches_edge=True,
                default_box_ratio=0.9,
                default_segments=10,
                default_leak=False,
                default_wall_failure=True,
                default_seconds=130.0,
                zero_found=True,
                zero_touches_edge=False,
                zero_box_ratio=0.1,
                zero_segments=500,
                zero_leak=True,
                zero_open_gaps=2,
                zero_dashed_outline=True,
                zero_wall_failure=False,
                zero_seconds=3.0,
                proposal_status="ok",
                proposal_subjects='{"closing_segment": 2}',
                callouts_as_lines=True,
                dash_arrays=4,
                dominant_wall_width=2.0,
            ),
            plan(
                2,
                suggestion_removes_dominant=False,
                default_found=True,
                default_touches_edge=False,
                default_box_ratio=0.2,
                default_segments=0,
                default_leak=False,
                default_wall_failure=True,
                default_seconds=70.0,
                proposal_status="changeset_too_large",
                callouts_as_lines=False,
                dominant_wall_width=2.0,
            ),
            plan(
                3,
                rel="2026\\B\\b.pdf",
                suggestion_removes_dominant=False,
                default_found=True,
                default_touches_edge=False,
                default_box_ratio=0.3,
                default_segments=40,
                default_leak=False,
                default_wall_failure=False,
                default_seconds=2.0,
                proposal_status="ok",
                callouts_as_lines=False,
                extraction_truncated=True,
                dominant_wall_width=1.0,
            ),
            {
                "rel": "2026\\B\\b.pdf",
                "page": "4",
                "status": "ok",
                "kind": KIND_UNKNOWN,
                "text_runs": "0",
                "segments": "800",
                "content": "vector",
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_x.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            text = corpus.report(run_csv, Path(directory) / "s.md").read_text(
                encoding="utf-8"
            )
        for expected in (
            "| Suggestion removes the dominant wall weight | 1/3 (33%) |",
            "| Seeded region touches the search-box edge | 1/3 (33%) |",
            "| Seeded region keeps zero edges | 1/3 (33%) |",
            "| Seeded region above 80% of the box | 1/3 (33%) |",
            "| Wall-filter failure (any of the three) | 2/3 (67%) |",
            "| default | 3 | 3 | 0 | 0 | 0 | 1 | 1 | 2 | 0.30 |",
            "| zero | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0.10 |",
            "| Vector pages without any text (outlined text) | 1/4 (25%) |",
            "| Plans whose callouts are lines | 1/3 (33%) |",
            "| default | 70.00 | 118.00 | 130.00 | 2 | 1 |",
            "| zero | 3.00 | 3.00 | 3.00 | 0 | 0 |",
            "| ok | 2 |",
            "| changeset_too_large | 1 |",
            "| closing_segment | 2 |",
            "| J01 | 2 | 2 | 2.0 | 4 | 0/2 (0%) | 2/2 (100%) | 1/2 (50%) |",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)

    def test_hand_values_without_expected_areas_are_not_measured(self):
        rows = [{"rel": "a.pdf", "page": "1", "status": "ok", "kind": KIND_PLAN}]
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_x.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            text = corpus.report(run_csv, Path(directory) / "s.md").read_text(
                encoding="utf-8"
            )
        self.assertIn(
            "Not measured: hand_values.csv has no expected_sf rows for these pages.",
            text.splitlines(),
        )


class RunCsvContractTests(unittest.TestCase):
    """The run CSV header is what summary and compare read back by name."""

    COLUMNS = (
        "rel",
        "page",
        "status",
        "seconds",
        "peak_mb",
        "pages_in_pdf",
        "width_pts",
        "height_pts",
        "scale_used",
        "rotation",
        "visible_offset",
        "page_size_class",
        "text_runs",
        "segments",
        "curves",
        "extraction_truncated",
        "content",
        "outlined_text",
        "kind",
        "title",
        "sheets_status",
        "sheet_number",
        "sheet_number_source",
        "sheet_number_legacy",
        "text_extractable",
        "text_reason",
        "title_block_crop",
        "scale_status",
        "scale_label",
        "scale_hits",
        "plan_scale_status",
        "plan_scale_label",
        "scale_candidates",
        "scale_views",
        "kinds_wall",
        "kinds_dashed",
        "kinds_thin",
        "kinds_symbol",
        "dash_arrays",
        "widths",
        "heavy_threshold",
        "list_status",
        "list_seconds",
        "list_regions",
        "list_leaks",
        "list_gaps",
        "list_suppressed",
        "list_excluded",
        "list_min_width",
        "list_min_width_source",
        "list_extraction_scope",
        "box_quadrants_truncated",
        "filtered_status",
        "filtered_seconds",
        "filtered_regions",
        "filtered_leaks",
        "filtered_excluded",
        "filtered_gaps",
        "filtered_suppressed",
        "seed_source",
        "seed_status",
        "seed_seconds",
        "seed_method",
        "seed_area_sf",
        "seed_gaps",
        "seed_leak",
        "seed_unlocated",
        "proposal_status",
        "proposal_assumptions",
        "proposal_subjects",
        "dominant_wall_width",
        "heaviest_long_width",
        "long_width_histogram",
        "suggested_min_width",
        "suggestion_removes_dominant",
        "drawing_text_runs",
        "callouts_as_lines",
        "default_status",
        "default_seconds",
        "default_min_width",
        "default_found",
        "default_segments",
        "default_method",
        "default_area_sf",
        "default_touches_edge",
        "default_box_ratio",
        "default_leak",
        "default_open_gaps",
        "default_dashed_outline",
        "default_wall_failure",
        "zero_status",
        "zero_seconds",
        "zero_min_width",
        "zero_found",
        "zero_segments",
        "zero_method",
        "zero_area_sf",
        "zero_touches_edge",
        "zero_box_ratio",
        "zero_leak",
        "zero_open_gaps",
        "zero_dashed_outline",
        "zero_wall_failure",
        "heavy_status",
        "heavy_seconds",
        "heavy_min_width",
        "heavy_found",
        "heavy_segments",
        "heavy_method",
        "heavy_area_sf",
        "heavy_touches_edge",
        "heavy_box_ratio",
        "heavy_leak",
        "heavy_open_gaps",
        "heavy_dashed_outline",
        "heavy_wall_failure",
        "proposal_outline_vertices",
        "proposal_hole_vertices",
        "proposal_area_change_pct",
        "proposal_holes_dropped",
        "hand_expected_sf",
        "hand_error_pct",
        "error",
    )

    def test_the_run_csv_columns_and_their_order(self):
        self.assertEqual(corpus.RUN_COLUMNS, self.COLUMNS)
        self.assertEqual(len(set(corpus.RUN_COLUMNS)), len(corpus.RUN_COLUMNS))
        self.assertEqual(
            corpus.HAND_VALUE_COLUMNS,
            ("pdf", "page", "seed_x", "seed_y", "expected_sf"),
        )

    def test_spread_keeps_the_ends_and_a_requested_count_in_order(self):
        self.assertEqual(corpus.spread(list(range(5)), 5), [0, 1, 2, 3, 4])
        self.assertEqual(corpus.spread(list(range(5)), 6), [0, 1, 2, 3, 4])
        self.assertEqual(corpus.spread(list(range(10)), 1), [0])
        self.assertEqual(corpus.spread(list(range(10)), 2), [0, 9])
        self.assertEqual(corpus.spread(list(range(10)), 3), [0, 4, 9])
        self.assertEqual(corpus.spread(list(range(100)), 4), [0, 33, 66, 99])
        self.assertEqual(corpus.spread([7, 9, 11], 1), [7])
        self.assertEqual(corpus.spread([], 3), [])


class HarnessConstantTests(unittest.TestCase):
    def test_reading_constants_and_kind_names(self):
        self.assertEqual(corpus.YEARS, ("2023", "2024", "2025", "2026", "2027"))
        self.assertEqual(corpus.TITLE_BLOCK_X, 0.70)
        self.assertEqual(corpus.TITLE_BLOCK_Y, 0.75)
        self.assertEqual(corpus.LINE_TOLERANCE_FRACTION, 0.5)
        self.assertEqual(
            (
                corpus.KIND_PLAN,
                corpus.KIND_SECTION,
                corpus.KIND_DETAIL,
                corpus.KIND_SCHEDULE,
                corpus.KIND_NOTES,
                corpus.KIND_ELEVATION,
                corpus.KIND_UNKNOWN,
            ),
            (
                "plan",
                "section",
                "detail",
                "schedule",
                "general_notes",
                "elevation",
                "unknown",
            ),
        )
        self.assertEqual(corpus.WIDTH_BUCKETS, (0.0, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0))

    def test_the_default_root_is_under_local_app_data_or_the_home_folder(self):

        def root_with(local_app_data):
            environment = isolated_child_environment(
                self, remove=("LOCALAPPDATA",), PYTHONUTF8="1"
            )
            if local_app_data is not None:
                environment["LOCALAPPDATA"] = local_app_data
            completed = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from tools import ai_takeoff_corpus as c; print(c.DEFAULT_ROOT)",
                ],
                cwd=REPO_ROOT,
                env=environment,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            return Path(completed.stdout.strip()), Path(environment["USERPROFILE"])

        with tempfile.TemporaryDirectory() as folder:
            root, _ = root_with(folder)
            self.assertEqual(root, Path(folder) / "ostv_corpus")
        root, home = root_with(None)
        self.assertEqual(root, home / "ostv_corpus")

    def test_values_are_immutable(self):

        for value, field in (
            (TextRun("a", 0, 0, 1, 1), "text"),
            (_line("A"), "text"),
            (corpus.ScaleHit("x", 1.0, 12.0), "label"),
        ):
            with (
                self.subTest(type=type(value).__name__),
                self.assertRaises(dataclasses.FrozenInstanceError),
            ):
                setattr(value, field, "changed")

    def test_the_ost_scale_needs_both_factors(self):
        self.assertEqual(corpus.ScaleHit("a", 0.125, 12.0).ost_per_point, 12.0 / 9.0)
        self.assertIsNone(corpus.ScaleHit("a", 0.125, None).ost_per_point)
        self.assertIsNone(corpus.ScaleHit("a", None, 12.0).ost_per_point)
        self.assertIsNone(corpus.ScaleHit("a", 0.0, 12.0).ost_per_point)
        self.assertIsNone(corpus.ScaleHit("a", 0.125, 0.0).ost_per_point)


class LineGroupingBoundaryTests(unittest.TestCase):
    def run_at(self, middle, text, height=10.0, left=0.0):
        return TextRun(text, left, middle - height / 2, left + 20, middle + height / 2)

    def test_a_run_exactly_half_a_line_height_away_joins_the_line(self):
        joined = text_lines([self.run_at(100.0, "A"), self.run_at(105.0, "B", left=30)])
        self.assertEqual([line.text for line in joined], ["A B"])
        apart = text_lines([self.run_at(100.0, "A"), self.run_at(105.5, "B", left=30)])
        self.assertEqual([line.text for line in apart], ["A", "B"])

    def test_the_line_position_is_the_mean_of_every_run_already_in_it(self):
        for middle, expected in ((106.5, ["A B C"]), (107.5, ["A B", "C"])):
            with self.subTest(middle=middle):
                runs = [
                    self.run_at(100.0, "A", left=0),
                    self.run_at(104.0, "B", left=30),
                    self.run_at(middle, "C", left=60),
                ]
                self.assertEqual([line.text for line in text_lines(runs)], expected)

    def test_zero_height_runs_use_a_tiny_positive_tolerance(self):
        def flat(middle, text, left):
            return TextRun(text, left, middle, left + 5, middle)

        near = text_lines([flat(10.0, "A", 0), flat(10.0 + 4e-7, "B", 10)])
        self.assertEqual([line.text for line in near], ["A B"])
        far = text_lines([flat(10.0, "A", 0), flat(10.0 + 6e-7, "B", 10)])
        self.assertEqual([line.text for line in far], ["A", "B"])


class TitleBlockBoundaryTests(unittest.TestCase):
    def test_degenerate_pages_have_no_title_block(self):
        line = _line("X", left=0.0, top=0.0)
        for width, height in (
            (0.0, 100.0),
            (100.0, 0.0),
            (-50.0, 100.0),
            (100.0, -50.0),
        ):
            with self.subTest(width=width, height=height):
                self.assertIs(corpus.in_title_block(line, width, height), False)
        corner = _line("X", left=0.9, top=0.9)
        self.assertIs(corpus.in_title_block(corner, 1.0, 1.0), True)

    def test_the_right_and_bottom_bands_start_exactly_at_seventy_and_seventy_five_percent(
        self,
    ):
        width, height = 100.0, 40.0
        for left, top, expected in (
            (70.0, 0.0, True),
            (69.9, 0.0, False),
            (0.0, 30.0, True),
            (0.0, 29.9, False),
            (70.0, 30.0, True),
        ):
            with self.subTest(left=left, top=top):
                self.assertIs(
                    corpus.in_title_block(
                        _line("X", left=left, top=top), width, height
                    ),
                    expected,
                )


class PageKindDecisionTests(unittest.TestCase):
    def test_a_title_block_hit_counts_three_times_a_drawing_hit(self):
        views = [
            _line("TYPICAL SECTION", top=100.0 + 40.0 * index) for index in range(2)
        ]
        title = _title("FRAMING PLAN")
        self.assertEqual(classify_page([*views, title], WIDTH, HEIGHT)[0], KIND_PLAN)
        more = [
            _line("TYPICAL SECTION", top=100.0 + 40.0 * index) for index in range(4)
        ]
        self.assertEqual(classify_page([*more, title], WIDTH, HEIGHT)[0], KIND_SECTION)

    def test_a_tie_goes_to_the_earlier_kind(self):
        lines = [_line("TYPICAL SECTION"), _line("FLOOR PLAN", top=300.0)]
        self.assertEqual(classify_page(lines, WIDTH, HEIGHT)[0], KIND_PLAN)
        self.assertEqual(classify_page(lines[::-1], WIDTH, HEIGHT)[0], KIND_PLAN)

    def test_titles_are_kept_up_to_eighty_characters_and_the_first_of_equal_height(
        self,
    ):
        eighty = "FOUNDATION PLAN " + "X" * 64
        self.assertEqual(len(eighty), 80)
        self.assertEqual(
            classify_page([_title(eighty)], WIDTH, HEIGHT), (KIND_PLAN, eighty)
        )
        self.assertEqual(
            classify_page([_title(eighty + "X")], WIDTH, HEIGHT), (KIND_PLAN, "")
        )
        first, second = _title("FIRST PLAN"), _title("SECOND PLAN")
        self.assertEqual(
            classify_page([first, second], WIDTH, HEIGHT), (KIND_PLAN, "FIRST PLAN")
        )

    def test_every_kind_has_its_own_vocabulary(self):
        for text, kind in (
            ("ROOF ELEVATION", corpus.KIND_ELEVATION),
            ("NORTH ELEVATIONS", corpus.KIND_ELEVATION),
            ("WALL SECTIONS", KIND_SECTION),
            ("TYPICAL DETAILS", KIND_DETAIL),
            ("COLUMN SCHEDULE", KIND_SCHEDULE),
            ("GENERAL STRUCTURAL NOTES", KIND_NOTES),
            ("STRUCTURAL NOTES", KIND_NOTES),
            ("SPECIFICATIONS", KIND_NOTES),
            ("COLUMN SCHEDULES", KIND_SCHEDULE),
            ("FRAMING PLANS", KIND_PLAN),
            ("TYPICAL DETAIL", KIND_DETAIL),
            ("COVER", KIND_UNKNOWN),
        ):
            with self.subTest(text=text):
                self.assertEqual(classify_page([_title(text)], WIDTH, HEIGHT)[0], kind)

    def test_a_title_block_hit_outweighs_two_drawing_hits_of_an_earlier_kind(self):
        lines = [
            _line("FLOOR PLAN"),
            _line("ROOF PLAN", top=300.0),
            _title("TYPICAL SECTION"),
        ]
        self.assertEqual(classify_page(lines, WIDTH, HEIGHT)[0], KIND_SECTION)

    def test_a_kind_word_inside_a_longer_word_is_not_a_kind(self):
        for text in (
            "SPECIFICATIONSHEET",
            "UNSCHEDULED WORK",
            "PLANTING",
            "AIRPLANE",
            "FLOORPLAN",
            "INTERSECTION",
            "DETAILED",
            "REELEVATION",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    classify_page([_title(text)], WIDTH, HEIGHT)[0], KIND_UNKNOWN
                )


class SheetNumberBoundaryTests(unittest.TestCase):
    def test_a_reference_inside_a_line_of_up_to_24_characters_is_a_sheet_number(self):
        short = "REFER TO S-101 PLEASE..."
        self.assertEqual(len(short), 24)
        self.assertEqual(sheet_number([_line(short)], WIDTH, HEIGHT), "S-101")
        longer = short + "."
        self.assertEqual(sheet_number([_line(longer)], WIDTH, HEIGHT), "")
        self.assertEqual(sheet_number([_line("SHEET S-101")], WIDTH, HEIGHT), "S-101")

    def test_a_long_line_made_only_of_the_number_is_still_a_sheet_number(self):
        spaced = "S" + " " * 30 + "101"
        self.assertEqual(sheet_number([_line(spaced)], WIDTH, HEIGHT), "S101")

    def test_text_that_only_resembles_a_sheet_number(self):
        for text, expected in (
            ("DS-101", ""),
            ("S-1234", ""),
            ("S101AB", ""),
            ("S1.234", "S1"),
        ):
            with self.subTest(text=text):
                self.assertEqual(sheet_number([_title(text)], WIDTH, HEIGHT), expected)


class ScaleParsingBoundaryTests(unittest.TestCase):
    def test_a_one_foot_engineering_scale_is_a_scale(self):
        labels = [hit.label for hit in parse_scales("1\" = 1'")]
        self.assertIn("1\"=1'", labels)
        self.assertEqual(parse_scales("1\" = 0'"), [])

    def test_a_fraction_with_a_zero_denominator_is_not_a_scale(self):
        self.assertEqual(parse_scales('1/0" = 1\'-0"'), [])

    def test_a_mixed_number_with_a_zero_denominator_is_not_a_scale(self):
        for text in (
            '1 1/0"=1\'-0"',
            '2 3/0" = 1\'-0"',
            '1 1/00"=1\'-0"',
            '0 1/0"=1\'-0"',
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_scales(text), [])

    def test_valid_mixed_and_zero_numerator_fractions_keep_their_value(self):
        for text, value in (
            ('2 3/4"=1\'-0"', 2.75),
            ('1 0/8"=1\'-0"', 1.0),
            ('1/8"=1\'-0"', 0.125),
        ):
            with self.subTest(text=text):
                (hit,) = parse_scales(text)
                self.assertEqual((hit.label, hit.sf1, hit.sf2), (text, value, 12.0))

    def test_a_zero_numerator_without_a_whole_part_is_not_a_scale(self):
        self.assertEqual(parse_scales('0/8"=1\'-0"'), [])

    def test_every_way_of_writing_inches_and_feet_is_read(self):
        eighth = ('1/8"=1\'-0"', 0.125, 12.0)
        twenty = ("1\"=20'", 1.0, 240.0)
        for text, expected in (
            ("1/8''=1'-0''", eighth),
            ("1/8\u2033=1\u2032-0\u2033", eighth),
            ("1/8 IN. = 1 FT.", eighth),
            ("1/8 in = 1 ft", eighth),
            ("1 in = 20 ft", twenty),
            ("1\"=12.5'", ("1\"=12.5'", 1.0, 150.0)),
            ("not to scale", ("NTS", None, None)),
            ("graphic scale", ("graphic", None, None)),
        ):
            with self.subTest(text=ascii(text)):
                self.assertEqual(
                    [(hit.label, hit.sf1, hit.sf2) for hit in parse_scales(text)],
                    [expected],
                )

    def test_text_that_only_resembles_a_scale_is_not_one(self):
        for text in ("11\"=20'", "NTSC", "PHOTOGRAPHIC SCALE", "GRAPHIC SCALES"):
            with self.subTest(text=text):
                self.assertEqual(parse_scales(text), [])


class SamplingPolicyTests(unittest.TestCase):
    NAMES = ("S-101.pdf", "S2.01.pdf", "Struct set.pdf")

    def rows(self, extra=()):
        rows = [
            {"rel": _structural(year, f"{year}-P{number}", name), "size": "1000"}
            for year in ("2023", "2024", "2025")
            for number in range(8)
            for name in self.NAMES
        ]
        return rows + [
            {"rel": _structural("2025", project, name), "size": str(size)}
            for project, name, size in extra
        ]

    BIG = (
        ("BIG-A", "a.pdf", 90_000_000),
        ("BIG-A", "a2.pdf", 85_000_000),
        ("BIG-B", "b.pdf", 80_000_000),
        ("BIG-C", "c.pdf", 70_000_000),
    )

    def sizes(self, chosen):
        return [int(row["size"]) for row in chosen]

    def test_the_default_seed_is_the_dated_one(self):
        rows = self.rows()
        default = corpus.stratified_sample(rows, 9)
        self.assertEqual(default, corpus.stratified_sample(rows, 9, seed=20261008))
        for other in (20261007, 20261009):
            self.assertNotEqual(default, corpus.stratified_sample(rows, 9, seed=other))

    def test_the_largest_set_of_each_project_comes_first_and_one_sixth_are_large(self):
        rows = self.rows(self.BIG)
        self.assertEqual(self.sizes(corpus.stratified_sample(rows, 5))[0], 90_000_000)
        self.assertLess(self.sizes(corpus.stratified_sample(rows, 5))[1], 1_000_000)
        twelve = self.sizes(corpus.stratified_sample(rows, 12))
        self.assertEqual(twelve[:2], [90_000_000, 80_000_000])
        self.assertLess(twelve[2], 1_000_000)

    def test_the_number_of_large_sets_is_the_count_divided_by_six_rounded_down(self):
        rows = self.rows(self.BIG)
        seventeen = self.sizes(corpus.stratified_sample(rows, 17))
        self.assertEqual(seventeen[:2], [90_000_000, 80_000_000])
        self.assertLess(seventeen[2], 1_000_000)
        eighteen = self.sizes(corpus.stratified_sample(rows, 18))
        self.assertEqual(eighteen[:3], [90_000_000, 80_000_000, 70_000_000])
        self.assertLess(eighteen[3], 1_000_000)

    def test_every_requested_count_is_met_exactly(self):
        rows = self.rows(self.BIG)
        for count in range(1, 12):
            with self.subTest(count=count):
                chosen = corpus.stratified_sample(rows, count)
                self.assertEqual(len(chosen), count)
                self.assertEqual(len({row["rel"] for row in chosen}), count)

    def test_the_seed_decides_which_projects_a_year_offers_first(self):
        rows = self.rows()
        first_2023_projects = set()
        for seed in range(12):
            chosen = corpus.stratified_sample(rows, 3, seed=seed)
            first_2023_projects.add(Path(chosen[1]["rel"]).parts[1])
        self.assertGreaterEqual(len(first_2023_projects), 3)

    def test_the_years_take_turns_in_order_whatever_the_order_of_the_rows(self):
        rows = [
            {"rel": _structural(year, f"{year}-P", "S-1.pdf"), "size": "1"}
            for year in ("2025", "2024", "2023")
        ]
        rows.append({"rel": _structural("2026", "BIG", "Struct.pdf"), "size": "99"})
        self.assertEqual(
            [
                Path(row["rel"]).parts[0]
                for row in corpus.stratified_sample(rows, len(rows))
            ],
            ["2026", "2023", "2024", "2025"],
        )

    def test_the_seed_decides_between_equal_files_of_one_project(self):
        rows = [
            {"rel": _structural("2025", "A", f"S-10{index}.pdf"), "size": "1"}
            for index in range(5)
        ]
        rows.append({"rel": _structural("2024", "BIG", "Struct.pdf"), "size": "99"})
        second = {
            corpus.stratified_sample(rows, 2, seed=seed)[1]["rel"] for seed in range(12)
        }
        self.assertGreater(len(second), 1)


class _FlushCounter(io.StringIO):
    """A stdout stand-in that counts flush calls (progress lines must be flushed)."""

    def __init__(self):
        super().__init__()
        self.flushes = 0

    def flush(self):
        self.flushes += 1
        super().flush()


STAMP = "20261106-101112"
OK = {"status": "ok", "error": ""}


def _fake_clock(step=0.126):
    """Replaces corpus.time: a fixed run stamp and a clock that advances by `step` per reading."""
    ticks = itertools.count()
    return types.SimpleNamespace(
        strftime=lambda fmt: STAMP if fmt == "%Y%m%d-%H%M%S" else "wrong-format",
        perf_counter=lambda: next(ticks) * step,
    )


def _write_sample(out, rels, hand=()):
    (out / "files").mkdir(exist_ok=True)
    corpus.write_csv(
        out / "sample.csv",
        [{"rel": rel, "local": corpus.local_name(rel), "size": 1} for rel in rels],
        ("rel", "local", "size"),
    )
    if hand:
        corpus.write_csv(
            out / "hand_values.csv",
            [dict(zip(corpus.HAND_VALUE_COLUMNS, row, strict=False)) for row in hand],
            corpus.HAND_VALUE_COLUMNS,
        )


def _prepared(command, pages=2):
    Path(command[6]).write_text(
        json.dumps(
            {
                "db": "x.mdb",
                "bid_uid": "b",
                "pdf": "p.pdf",
                "pages": [{"uid": f"u{i}", "index": i} for i in range(pages)],
            }
        ),
        encoding="utf-8",
    )
    return OK


def _write(path, payload):
    Path(path).write_text(json.dumps(payload), encoding="utf-8")


def _drive(out, handlers, cap=None):
    """Run corpus.run against scripted worker steps; return (csv path, commands, stdout)."""
    commands = []

    def fake_child(command, timeout):
        commands.append((list(command), timeout))
        return handlers[command[3]](command)

    printed = _FlushCounter()
    with (
        mock.patch.object(corpus, "_run_child", fake_child),
        mock.patch.object(corpus, "time", _fake_clock()),
        contextlib.redirect_stdout(printed),
    ):
        path = corpus.run(out, 7, "PY", max_plan_pages=cap)
    return path, commands, printed


class RunLoopContractTests(unittest.TestCase):
    """corpus.run is the only code that stitches the worker steps together."""

    REL = "2025\\P1\\a.pdf"

    def test_every_worker_step_gets_its_exact_command_and_the_run_is_stamped(self):
        stem = Path(corpus.local_name(self.REL)).stem
        handlers = {
            "prepare": _prepared,
            "sheets": lambda c: (
                _write(c[5], [{"index": 1, "sheet_number": "S-102"}]) or OK
            ),
            "page": lambda c: _write(c[7], {"status": "ok", "kind": "plan"}) or OK,
        }
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            _write_sample(
                out, [self.REL], hand=[(self.REL, "2", "1.5", "2.5", "120.5")]
            )
            path, commands, printed = _drive(out, handlers)
            work = out / "work" / STAMP
            prepared = work / f"{stem}.json"
            module = "tools.ai_takeoff_corpus_worker"
            pdf = out / "files" / corpus.local_name(self.REL)
            self.assertEqual(
                [command for command, _timeout in commands],
                [
                    ["PY", "-m", module, "prepare", str(pdf), str(work), str(prepared)],
                    [
                        "PY",
                        "-m",
                        module,
                        "sheets",
                        str(prepared),
                        str(work / f"{stem}_sheets.json"),
                    ],
                    [
                        "PY",
                        "-m",
                        module,
                        "page",
                        str(prepared),
                        "u0",
                        "[]",
                        str(work / f"{stem}_p1.json"),
                    ],
                    [
                        "PY",
                        "-m",
                        module,
                        "page",
                        str(prepared),
                        "u1",
                        json.dumps([{"seed_pts": [1.5, 2.5], "expected_sf": 120.5}]),
                        str(work / f"{stem}_p2.json"),
                    ],
                ],
            )
            self.assertEqual({timeout for _command, timeout in commands}, {7})
            self.assertEqual(path, out / f"corpus_run_{STAMP}.csv")
            self.assertEqual(
                [
                    (
                        r["rel"],
                        r["page"],
                        r["pages_in_pdf"],
                        r["status"],
                        r["kind"],
                        r["seconds"],
                        r["sheet_number"],
                        r["hand_expected_sf"],
                    )
                    for r in corpus.read_csv(path)
                ],
                [
                    (self.REL, "1", "2", "ok", "plan", "0.13", "", ""),
                    (self.REL, "2", "2", "ok", "plan", "0.13", "S-102", "120.5"),
                ],
            )
            self.assertTrue((out / f"corpus_summary_{STAMP}.md").is_file())
            self.assertEqual(
                printed.getvalue().splitlines(),
                [f"{self.REL} p1: ok", f"{self.REL} p2: ok"],
            )
            self.assertEqual(printed.flushes, 2)
            # A second run in the same second reuses the work folder instead of failing.
            again, _commands, _printed = _drive(out, handlers)
            self.assertEqual(again, path)

    def test_a_pdf_whose_prepare_step_failed_is_one_row_whatever_files_are_left_over(
        self,
    ):
        first, second = "2025\\P1\\a.pdf", "2025\\P2\\b.pdf"
        stale_stem = Path(corpus.local_name(first)).stem

        def prepare(command):
            if Path(command[4]).stem == stale_stem:
                _prepared(command)  # a leftover prepared file next to a failed step
                return {"status": "hang", "error": "timeout after 7 s"}
            return OK  # the step claims success but wrote nothing

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            _write_sample(out, [first, second])
            path, commands, _printed = _drive(out, {"prepare": prepare})
            rows = corpus.read_csv(path)
        self.assertEqual(
            [command[3] for command, _t in commands], ["prepare", "prepare"]
        )
        self.assertEqual(
            [(r["rel"], r["page"], r["status"], r["error"]) for r in rows],
            [
                (first, "", "prepare_hang", "timeout after 7 s"),
                (second, "", "prepare_ok", ""),
            ],
        )

    def test_sheet_hints_and_page_results_are_read_only_from_steps_that_succeeded(
        self,
    ):
        rels = [f"2025\\P{i}\\a.pdf" for i in range(1, 5)]
        stems = [Path(corpus.local_name(rel)).stem for rel in rels]

        def sheets(command):
            stem = Path(command[4]).stem
            if stem == stems[0]:
                _write(command[5], [{"index": 0, "sheet_number": "S-999"}])
                return {"status": "hang", "error": "timeout after 7 s"}  # stale file
            if stem == stems[1]:
                return OK  # success without a hints file
            _write(command[5], [])
            return OK

        def page(command):
            stem = Path(command[4]).stem
            if stem == stems[2]:
                _write(command[7], {"status": "ok", "kind": "plan"})  # stale result
                return {"status": "crash", "error": "exit 9: ValueError"}
            if stem == stems[3]:
                return OK  # success without a result file
            _write(command[7], {"status": "ok", "kind": "plan"})
            return OK

        handlers = {
            "prepare": lambda c: _prepared(c, pages=1),
            "sheets": sheets,
            "page": page,
        }
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            _write_sample(out, rels)
            path, _commands, _printed = _drive(out, handlers)
            rows = corpus.read_csv(path)
        self.assertEqual(
            [
                (
                    r["status"],
                    r["error"],
                    r["kind"],
                    r["sheets_status"],
                    r["sheet_number"],
                )
                for r in rows
            ],
            [
                ("ok", "", "plan", "hang", ""),
                ("ok", "", "plan", "ok", ""),
                ("crash", "exit 9: ValueError", "", "ok", ""),
                ("ok", "", "", "ok", ""),
            ],
        )

    def test_a_plan_page_cap_still_measures_pages_with_a_hand_value_for_this_pdf(
        self,
    ):
        measured = []
        kinds = ["plan", "plan", "detail", "plan", "plan"]

        def page(command):
            measured.append((command[5], command[6]))
            _write(command[7], {"status": "ok", "kind": "plan"})
            return OK

        handlers = {
            "prepare": lambda c: _prepared(c, pages=5),
            "sheets": lambda c: (
                _write(
                    c[5], [{"index": i, "kind": kind} for i, kind in enumerate(kinds)]
                )
                or OK
            ),
            "page": page,
        }
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            _write_sample(
                out,
                [self.REL],
                hand=[
                    (self.REL, "4", "1", "2", "50"),
                    ("2025\\P9\\other.pdf", "2", "3", "4", "60"),
                ],
            )
            path, _commands, _printed = _drive(out, handlers, cap=1)
            rows = corpus.read_csv(path)
        self.assertEqual(
            measured,
            [
                ("u0", "[]"),
                ("u3", json.dumps([{"seed_pts": [1.0, 2.0], "expected_sf": 50.0}])),
            ],
        )
        self.assertEqual(
            [(r["page"], r["status"], r["hand_expected_sf"]) for r in rows],
            [
                ("1", "ok", ""),
                ("2", "not_measured", ""),
                ("3", "not_measured", ""),
                ("4", "ok", "50.0"),
                ("5", "not_measured", ""),
            ],
        )
        self.assertEqual(
            {(r["rel"], r["pages_in_pdf"]) for r in rows}, {(self.REL, "5")}
        )

    def test_a_plan_page_cap_measures_plan_pages_only(self):
        measured = []
        kinds = ["general_notes", "plan", "plan", "detail"]

        def sheets(command):
            hints = [{"index": i, "kind": kind} for i, kind in enumerate(kinds)]
            _write(command[5], hints)
            return OK

        def page(command):
            measured.append(command[5])
            _write(command[7], {"status": "ok"})
            return OK

        handlers = {
            "prepare": lambda c: _prepared(c, pages=len(kinds)),
            "sheets": sheets,
            "page": page,
        }
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            _write_sample(out, [self.REL])
            path, _commands, _printed = _drive(out, handlers, cap=2)
            rows = corpus.read_csv(path)
        self.assertEqual(measured, ["u1", "u2"])
        self.assertEqual(
            [row["status"] for row in rows],
            ["not_measured", "ok", "ok", "not_measured"],
        )

    def test_worker_files_are_read_as_utf_8_and_the_first_hand_value_is_listed(self):
        def write(path, payload):
            Path(path).write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            return OK

        bid = {"pdf": "\u00c1.pdf", "pages": [{"uid": "u0", "index": 0}]}
        handlers = {
            "prepare": lambda c: write(c[6], bid),
            "sheets": lambda c: write(c[5], [{"index": 0, "sheet_number": "\u00c11"}]),
            "page": lambda c: write(c[7], {"status": "ok", "title": "\u00c1REA"}),
        }
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            _write_sample(
                out,
                [self.REL],
                hand=[(self.REL, "1", "1", "2", "50"), (self.REL, "1", "3", "4", "60")],
            )
            path, _commands, _printed = _drive(out, handlers)
            (row,) = corpus.read_csv(path)
        self.assertEqual(
            (row["title"], row["sheet_number"], row["hand_expected_sf"]),
            ("\u00c1REA", "\u00c11", "50.0"),
        )


class CopySampleContractTests(unittest.TestCase):
    RELS: ClassVar[list] = [_structural("2025", f"P{i}", "S-101.pdf") for i in range(3)]

    def rows(self):
        return [{"rel": rel, "size": str(10 + i)} for i, rel in enumerate(self.RELS)]

    def share(self, directory, present):
        source = Path(directory) / "share"
        for index in present:
            path = source / self.RELS[index]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"pdf body %d" % index)
        return source

    def test_files_are_copied_byte_for_byte_and_described_in_sample_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (0, 1, 2))
            out = Path(directory) / "nested" / "out"  # neither folder exists yet
            copied = corpus.copy_sample(source, out, self.rows(), 3, float("inf"))
            self.assertEqual(
                sorted(copied, key=lambda row: row["rel"]),
                [
                    {"rel": rel, "local": corpus.local_name(rel), "size": str(10 + i)}
                    for i, rel in enumerate(self.RELS)
                ],
            )
            for index, rel in enumerate(self.RELS):
                self.assertEqual(
                    (out / "files" / corpus.local_name(rel)).read_bytes(),
                    b"pdf body %d" % index,
                )
            with open(out / "sample.csv", newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(reader.fieldnames, ["rel", "local", "size"])
                self.assertEqual(list(reader), copied)

    def test_hand_values_that_exist_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (0, 1, 2))
            out = Path(directory) / "out"
            out.mkdir()
            written = ",".join(corpus.HAND_VALUE_COLUMNS) + "\nrel,1,5,6,100.5\n"
            (out / "hand_values.csv").write_text(written, encoding="utf-8")
            corpus.copy_sample(source, out, self.rows(), 3, float("inf"))
            self.assertEqual(
                (out / "hand_values.csv").read_text(encoding="utf-8"), written
            )

    def test_a_file_already_copied_is_not_read_from_the_share_again(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (1, 2))  # the first file left the share
            out = Path(directory) / "out"
            (out / "files").mkdir(parents=True)
            kept = out / "files" / corpus.local_name(self.RELS[0])
            kept.write_bytes(b"copied on an earlier run")
            copied = corpus.copy_sample(source, out, self.rows(), 3, float("inf"))
            self.assertEqual(len(copied), 3)
            self.assertEqual(kept.read_bytes(), b"copied on an earlier run")

    def test_an_unreadable_file_is_reported_by_name_and_class_and_left_out(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (1, 2))
            out = Path(directory) / "out"
            printed = _FlushCounter()
            with contextlib.redirect_stdout(printed):
                copied = corpus.copy_sample(source, out, self.rows(), 3, float("inf"))
        self.assertEqual(
            printed.getvalue().splitlines(),
            [f"skipped (unreadable: FileNotFoundError): {self.RELS[0]}"],
        )
        self.assertEqual(printed.flushes, 1)
        self.assertEqual(sorted(row["rel"] for row in copied), sorted(self.RELS[1:]))

    def selection_rounds(self, present):
        """Copy with the given files on the share; return the rels offered to each selection round."""
        rounds = []
        real = corpus.stratified_sample

        def counted(rows, count, **kwargs):
            rounds.append([row["rel"] for row in rows])
            if len(rounds) > _MAX_SELECTION_ROUNDS:
                raise _copy_sample_keeps_selecting()
            return real(rows, count, **kwargs)

        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, present)
            out = Path(directory) / "out"
            with (
                mock.patch.object(corpus, "stratified_sample", counted),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                copied = corpus.copy_sample(source, out, self.rows(), 3, float("inf"))
        return rounds, sorted(row["rel"] for row in copied)

    def test_the_sample_is_selected_again_only_after_a_round_with_unreadable_files(
        self,
    ):
        everything = [row["rel"] for row in self.rows()]
        self.assertEqual(
            self.selection_rounds((0, 1, 2)), ([everything], sorted(self.RELS))
        )
        self.assertEqual(
            self.selection_rounds((1, 2)),
            ([everything, self.RELS[1:]], sorted(self.RELS[1:])),
        )
        self.assertEqual(self.selection_rounds(()), ([everything, []], []))

    def test_a_file_already_copied_does_not_stop_the_files_after_it(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (0, 1, 2))
            out = Path(directory) / "out"
            files = out / "files"
            files.mkdir(parents=True)
            chosen = corpus.stratified_sample(self.rows(), 3)
            first, *others = [corpus.local_name(row["rel"]) for row in chosen]
            (files / first).write_bytes(b"copied on an earlier run")
            corpus.copy_sample(source, out, self.rows(), 3, float("inf"))
            for name in others:
                self.assertTrue((files / name).read_bytes().startswith(b"pdf body"))

    def test_a_smaller_second_sample_removes_the_files_of_the_first(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (0, 1, 2))
            out = Path(directory) / "out"
            corpus.copy_sample(source, out, self.rows(), 3, float("inf"))
            self.assertEqual(len(list((out / "files").iterdir())), 3)
            (kept,) = corpus.copy_sample(source, out, self.rows(), 1, float("inf"))
            self.assertEqual(
                [path.name for path in (out / "files").iterdir()], [kept["local"]]
            )
            self.assertEqual(corpus.read_csv(out / "sample.csv"), [kept])

    def test_files_over_the_size_limit_are_not_copied(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (0, 1, 2))
            copied = corpus.copy_sample(
                source, Path(directory) / "out", self.rows(), 3, 10
            )
        self.assertEqual([row["rel"] for row in copied], self.RELS[:1])

    def test_every_file_is_opened_by_its_long_path_and_any_read_error_skips_it(self):
        opened = []
        real = corpus.long_path

        def recorded(path):
            opened.append(path)
            return real(path)

        printed = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            source = self.share(directory, (1, 2))
            (source / self.RELS[0]).mkdir(parents=True)
            with (
                mock.patch.object(corpus, "long_path", recorded),
                contextlib.redirect_stdout(printed),
            ):
                copied = corpus.copy_sample(
                    source, Path(directory) / "out", self.rows(), 3, float("inf")
                )
            self.assertEqual(set(opened), {source / rel for rel in self.RELS})
        self.assertEqual(sorted(row["rel"] for row in copied), self.RELS[1:])
        self.assertEqual(
            printed.getvalue().splitlines(),
            [f"skipped (unreadable: PermissionError): {self.RELS[0]}"],
        )

    def test_a_copy_that_stops_halfway_is_never_taken_for_a_finished_one(self):
        name = corpus.local_name(self.RELS[0])
        rows = self.rows()[:1]
        for failure in (OSError("share gone"), KeyboardInterrupt()):
            with (
                self.subTest(failure=type(failure).__name__),
                tempfile.TemporaryDirectory() as directory,
            ):
                source = self.share(directory, (0,))
                out = Path(directory) / "out"
                files = out / "files"
                during = []

                def stop(reader, writer, during=during, files=files, failure=failure):
                    writer.write(b"par")
                    during.extend(path.name for path in files.iterdir())
                    raise failure

                expected = (
                    contextlib.nullcontext()
                    if isinstance(failure, OSError)
                    else self.assertRaises(KeyboardInterrupt)
                )
                with (
                    mock.patch.object(corpus.shutil, "copyfileobj", stop),
                    contextlib.redirect_stdout(io.StringIO()),
                    expected,
                ):
                    corpus.copy_sample(source, out, rows, 1, float("inf"))
                self.assertEqual(list(files.iterdir()), [])
                corpus.copy_sample(source, out, rows, 1, float("inf"))
                self.assertEqual((files / name).read_bytes(), b"pdf body 0")
                self.assertEqual(len(during), 1)
                self.assertNotIn(name, during)


class WriteCsvContractTests(unittest.TestCase):
    def test_missing_folders_are_created_and_existing_ones_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a" / "b" / "x.csv"
            rows = [{"rel": "r", "page": "1", "ignored": "dropped"}]
            corpus.write_csv(path, rows, ("rel", "page"))
            corpus.write_csv(path, rows, ("rel", "page"))
            self.assertEqual(
                path.read_text(encoding="utf-8").splitlines(), ["rel,page", "r,1"]
            )

    def test_files_are_utf_8_whatever_the_locale(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "x.csv"
            corpus.write_csv(path, [{"rel": "Ca\u00f1\u00f3n.pdf"}], ("rel",))
            self.assertEqual(
                path.read_bytes(), "rel\r\nCa\u00f1\u00f3n.pdf\r\n".encode()
            )
            path.write_bytes('rel,title\nCa\u00f1\u00f3n.pdf,"a\r\nb"\n'.encode())
            self.assertEqual(
                corpus.read_csv(path),
                [{"rel": "Ca\u00f1\u00f3n.pdf", "title": "a\r\nb"}],
            )


class SamplingFairnessTests(unittest.TestCase):
    def test_once_every_project_has_given_a_set_the_projects_take_turns(self):
        rows = [
            {
                "rel": _structural("2025", project, f"S-{number}0{index}.pdf"),
                "size": str(size),
            }
            for project in ("A", "B")
            for index, (number, size) in enumerate(((1, 5000), (2, 100), (3, 100)))
        ]
        chosen = corpus.stratified_sample(rows, 4)
        self.assertEqual(
            sorted(Path(row["rel"]).parts[1] for row in chosen), ["A", "A", "B", "B"]
        )

    def test_a_file_pattern_chosen_less_often_is_preferred_over_a_tie_break(self):
        rows = [
            {"rel": _structural("2023", "BIG1", "Struct big1.pdf"), "size": "90000000"},
            {"rel": _structural("2024", "BIG2", "Struct big2.pdf"), "size": "80000000"},
            {"rel": _structural("2025", "Q", "S-101.pdf"), "size": "1000"},
            {"rel": _structural("2026", "R", "Struct r.pdf"), "size": "1000"},
            {"rel": _structural("2026", "R", "S-102.pdf"), "size": "1000"},
        ]
        for seed in range(10):
            with self.subTest(seed=seed):
                chosen = corpus.stratified_sample(rows, 12, seed=seed)
                self.assertEqual(
                    [Path(row["rel"]).name for row in chosen[:4]],
                    ["Struct big1.pdf", "Struct big2.pdf", "S-101.pdf", "S-102.pdf"],
                )

    def test_the_pattern_of_a_small_set_counts_for_the_next_picks(self):
        rows = [
            {"rel": _structural("2023", "BIG", "other.pdf"), "size": "99"},
            {"rel": _structural("2024", "A", "S-101.pdf"), "size": "1"},
            {"rel": _structural("2025", "B", "S-102.pdf"), "size": "1"},
            {"rel": _structural("2025", "B", "S2.01.pdf"), "size": "1"},
        ]
        for seed in range(10):
            with self.subTest(seed=seed):
                chosen = corpus.stratified_sample(rows, 3, seed=seed)
                self.assertEqual(
                    [Path(row["rel"]).name for row in chosen],
                    ["other.pdf", "S-101.pdf", "S2.01.pdf"],
                )


class ChildProcessContractTests(unittest.TestCase):
    def run_code(self, code, timeout=60):
        return corpus._run_child([sys.executable, "-c", code], timeout)

    def test_a_timeout_names_its_limit(self):
        self.assertEqual(
            self.run_code("import time; time.sleep(30)", timeout=0.5),
            {"status": "hang", "error": "timeout after 0.5 s"},
        )

    def test_exit_codes_up_to_255_are_errors_and_larger_ones_are_crashes(self):
        for code, status in ((1, "error"), (255, "error"), (256, "crash")):
            with self.subTest(code=code):
                self.assertEqual(
                    self.run_code(f"import os; os._exit({code})"),
                    {"status": status, "error": f"exit {code}: no exception line"},
                )
        self.assertEqual(
            self.run_code(NATIVE_CRASH),
            {"status": "crash", "error": "exit 3221225477: no exception line"},
        )

    def test_the_last_non_blank_stderr_line_names_the_exception(self):
        code = (
            "import sys; sys.stderr.write('Traceback (most recent call last):\\n"
            "  File x\\nValueError: secret text\\n\\n  \\n'); sys.exit(1)"
        )
        self.assertEqual(
            self.run_code(code), {"status": "error", "error": "exit 1: ValueError"}
        )

    def test_stderr_that_is_not_utf8_does_not_break_the_classification(self):
        code = "import sys; sys.stderr.buffer.write(b'\\xff\\xfe bad\\n'); sys.exit(3)"
        self.assertEqual(
            self.run_code(code),
            {"status": "error", "error": "exit 3: no exception line"},
        )

    def test_children_always_get_the_offscreen_qt_platform(self):
        with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}):
            done = self.run_code(
                "import os, sys; "
                "sys.exit(0 if os.environ.get('QT_QPA_PLATFORM') == 'offscreen' else 1)"
            )
        self.assertEqual(done, OK)

    def test_exception_names_are_read_from_the_start_of_a_line(self):
        for line, name in (
            ("ValueError: x", "ValueError"),
            ("ost.errors.CustomError: x", "ost.errors.CustomError"),
            ("concurrent.BrokenException: x", "concurrent.BrokenException"),
            ("KeyboardInterrupt", "KeyboardInterrupt"),
            ("SystemExit: 3", "SystemExit"),
            ("  OSError: indented", "OSError"),
            ("something went wrong", "no exception line"),
            ("", "no exception line"),
        ):
            with self.subTest(line=line):
                self.assertEqual(corpus._exception_name(line), name)


class PathContainmentTests(unittest.TestCase):
    def test_a_path_that_is_not_inside_the_root_is_the_boolean_false(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repo"
            root.mkdir()
            self.assertIs(corpus.inside(Path(directory) / "other", root), False)
            self.assertIs(
                corpus.inside(Path(directory) / "other", root / "missing"), False
            )
            self.assertIs(corpus.inside(root / "x", root), True)

    def test_a_filesystem_without_inode_numbers_cannot_match_by_ancestry(self):
        with mock.patch.object(
            corpus.os, "stat", return_value=types.SimpleNamespace(st_ino=0, st_dev=1)
        ):
            self.assertIs(corpus._has_root_as_ancestor(Path("a"), Path("b")), False)

    def test_the_same_file_number_on_another_drive_is_not_the_root(self):
        def stat(path):
            return types.SimpleNamespace(st_ino=7, st_dev=int(str(path) == "root"))

        with mock.patch.object(corpus.os, "stat", stat):
            self.assertIs(corpus._has_root_as_ancestor(Path("a"), Path("root")), False)

    def test_a_relative_path_is_looked_up_from_the_working_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repo"
            (root / "tools").mkdir(parents=True)
            previous = os.getcwd()
            os.chdir(root / "tools")
            try:
                found = corpus._has_root_as_ancestor(Path("new"), root)
            finally:
                os.chdir(previous)
        self.assertIs(found, True)


class ModuleEntryPointTests(unittest.TestCase):
    def test_running_the_module_dispatches_to_main_and_returns_its_exit_code(self):
        def run(*arguments):
            return subprocess.run(
                [sys.executable, "-m", "tools.ai_takeoff_corpus", *arguments],
                cwd=corpus.REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                env=isolated_child_environment(self),
            )

        with tempfile.TemporaryDirectory() as directory:
            out = str(Path(directory) / "out")
            done = run("inventory", "--out", out)
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertIn("inventory needs --source", done.stderr)
            empty = Path(directory) / "share"
            empty.mkdir()
            done = run("inventory", "--source", str(empty), "--out", out)
            self.assertEqual((done.returncode, done.stdout.strip()), (0, "0 PDFs"))


def _plan_row(page, rel="2025\\A\\a.pdf", **values):
    row = {
        "rel": rel,
        "page": str(page),
        "status": "ok",
        "kind": KIND_PLAN,
        "text_runs": "10",
        "segments": "10",
    }
    row.update({key: str(value) for key, value in values.items()})
    return row


def _report_lines(rows, columns=None):
    with tempfile.TemporaryDirectory() as directory:
        run_csv = Path(directory) / "corpus_run_x.csv"
        corpus.write_csv(run_csv, rows, columns or corpus.RUN_COLUMNS)
        return (
            corpus.report(run_csv, Path(directory) / "s.md")
            .read_text(encoding="utf-8")
            .splitlines()
        )


def _fix_rows():
    """Pages arranged so that each prioritized fix has a distinct, hand-countable size."""
    truncated = {"extraction_truncated": True}
    failing = dict(default_wall_failure=True, **truncated)
    other = "2025\\B\\b.pdf"
    return [
        _plan_row(
            1,
            **failing,
            default_found=True,
            default_leak=False,
            default_box_ratio=0.3,
            default_segments=5,
            default_seconds=2.0,
            zero_found=True,
            zero_box_ratio=0.2,
            zero_segments=9,
            zero_seconds=3.0,
            heavy_found=False,
            heavy_segments=0,
            heavy_seconds=4.0,
            proposal_status="ok",
            proposal_subjects='{"closing_segment": 2}',
            hand_expected_sf=100,
            seed_area_sf=100.2,
            hand_error_pct=0.2,
            dominant_wall_width=2.0,
            dash_arrays=3,
        ),
        _plan_row(2, **failing, proposal_status="ok"),
        _plan_row(3, **failing, suggestion_removes_dominant=False),
        _plan_row(4, **truncated, proposal_status="changeset_too_large"),
        _plan_row(5, proposal_status="invalid_argument", default_seconds=61),
        _plan_row(6, proposal_status="ok", default_seconds=60),
        _plan_row(7, proposal_status="", suggestion_removes_dominant=True),
        {
            "rel": "2025\\A\\a.pdf",
            "page": "8",
            "status": "ok",
            "kind": KIND_UNKNOWN,
            "text_runs": "0",
            "segments": "5",
            "content": "vector",
        },
        _plan_row(9, callouts_as_lines=True, heavy_seconds=100),
        _plan_row(
            10, default_found=True, default_leak=False, default_touches_edge=True
        ),
        {"rel": other, "page": "1", "status": "crash", "error": "exit 3: x"},
        {"rel": other, "page": "2", "status": "hang", "error": "timeout after 9 s"},
        {"rel": other, "page": "3", "status": "error", "error": "exit 1: y"},
        {"rel": other, "page": "4", "status": "not_measured"},
    ]


class PrioritizedFixListTests(unittest.TestCase):
    def test_fixes_are_ranked_by_page_count_then_by_their_fixed_order(self):
        lines = _report_lines(_fix_rows())
        fixes = lines[lines.index("## Prioritized fix list") + 2 :]
        self.assertEqual(
            fixes,
            [
                "1. **Wall-width suggestion**: 4 page(s). Examples: P01 p1; P01 p2; P01 p3",
                "2. **Extraction truncation**: 4 page(s). Examples: P01 p1; P01 p2; P01 p3",
                "3. **Page crashes, hangs or errors**: 3 page(s). Examples: P02 p1; P02 p2; P02 p3",
                "4. **Outlined-text fallback**: 2 page(s). Examples: P01 p8; P01 p9",
                "5. **Proposal failures**: 2 page(s). Examples: P01 p4; P01 p5",
                "6. **Seeded calls over half the proxy timeout**: 2 page(s). Examples: P01 p5; P01 p9",
                "7. **Leak guard coverage**: 1 page(s). Examples: P01 p10",
            ],
        )

    def test_a_run_with_nothing_to_fix_has_an_empty_list(self):
        lines = _report_lines([_plan_row(1)])
        self.assertEqual(lines[lines.index("## Prioritized fix list") + 1 :], [""])


class PerProjectTableTests(unittest.TestCase):
    def test_each_project_row_counts_its_own_pages_plans_and_failures(self):
        rows = [
            _plan_row(
                1,
                dominant_wall_width=2.0,
                dash_arrays=4,
                default_found=True,
                default_wall_failure=True,
                proposal_status="ok",
            ),
            _plan_row(
                2,
                dominant_wall_width=2.0,
                dash_arrays=1,
                default_found=True,
                default_wall_failure=False,
                proposal_status="changeset_too_large",
            ),
            _plan_row(3, dominant_wall_width=1.0, proposal_status="ok"),
            {
                "rel": "2025\\A\\a.pdf",
                "page": "4",
                "status": "ok",
                "kind": KIND_UNKNOWN,
                "dash_arrays": "3",
                "dominant_wall_width": "9.0",
            },
            {"rel": "2025\\A\\a.pdf", "page": "5", "status": "crash"},
            {"rel": "2025\\A\\a.pdf", "page": "6", "status": "not_measured"},
            _plan_row(1, rel="2026\\B\\b.pdf"),
            {
                "rel": "2026\\B\\b.pdf",
                "page": "2",
                "status": "ok",
                "kind": KIND_UNKNOWN,
                "dominant_wall_width": "1.5",
            },
        ]
        lines = _report_lines(rows)
        section = lines[lines.index("## Per project (firm proxy)") :]
        self.assertEqual(
            [line for line in section if line.startswith("| J")],
            [
                "| J01 | 6 | 3 | 2.0 | 8 | 1/6 (17%) | 1/2 (50%) | 1/3 (33%) |",
                "| J02 | 2 | 1 | n/a | 0 | 0/2 (0%) | n/a | n/a |",
            ],
        )

    def test_plan_pages_that_were_not_measured_are_not_counted_as_plans(self):
        lines = _report_lines(
            [
                _plan_row(1),
                _plan_row(2, status="hang"),
                _plan_row(3, status="not_measured"),
            ]
        )
        self.assertIn("| J01 | 3 | 1 | n/a | 0 | 1/3 (33%) | n/a | n/a |", lines)


class ReportThresholdTests(unittest.TestCase):
    def table_row(self, lines, heading, first_cell):
        for line in lines[lines.index(heading) :]:
            if line.startswith(f"| {first_cell} |"):
                return [cell.strip() for cell in line.strip("|").split("|")]
        self.fail(f"no {first_cell!r} row under {heading}")
        return None

    def test_the_eighty_percent_box_limit_is_exclusive(self):
        rows = [
            _plan_row(1, default_found=True, default_box_ratio=0.8),
            _plan_row(2, default_found=True, default_box_ratio=0.81),
        ]
        lines = _report_lines(rows)
        self.assertIn("| Seeded region above 80% of the box | 1/2 (50%) |", lines)
        row = self.table_row(lines, "## Seeded regions by width setting", "default")
        self.assertEqual(row[1:3], ["2", "2"])
        self.assertEqual(row[7], "1")  # Above 80% of box

    def test_calls_are_slow_above_half_and_over_the_proxy_timeout_above_it(self):
        rows = [
            _plan_row(1, zero_seconds=60),
            _plan_row(2, zero_seconds=120),
            _plan_row(3, zero_seconds=121),
        ]
        heading = (
            f"## Seeded call time vs the {corpus.PROXY_TIMEOUT_S:g} s proxy timeout"
        )
        row = self.table_row(_report_lines(rows), heading, "zero")
        self.assertEqual(row[-2:], ["2", "1"])
        self.assertEqual(row[3], "121.00")

    def test_pass_rates_use_each_definitions_own_boundary(self):
        def ok(page, **values):
            return {
                "rel": "a.pdf",
                "page": str(page),
                "status": "ok",
                **{key: str(value) for key, value in values.items()},
            }

        rows = [
            _plan_row(1, content="vector", filtered_regions=0),
            _plan_row(2, content="vector_and_text", filtered_regions=1),
            _plan_row(3, content="text_only", filtered_regions=3),
            ok(4, text_runs=0, segments=1),
            ok(5, text_runs=0, segments=0),
            ok(6, text_runs=1, segments=5),
        ]
        lines = _report_lines(rows)
        self.assertIn("| Vector content | 2/6 (33%) |", lines)
        self.assertIn(
            "| Plan: regions found with wall-width filter | 2/3 (67%) |", lines
        )
        self.assertIn(
            "| Vector pages without any text (outlined text) | 1/6 (17%) |", lines
        )

    def test_a_width_setting_without_seeded_pages_has_no_row(self):
        lines = _report_lines([_plan_row(1, default_found=True, default_box_ratio=0.2)])
        start = lines.index("## Seeded regions by width setting")
        end = lines.index("## Outlined text")
        names = [
            line.split("|")[1].strip()
            for line in lines[start:end]
            if line.startswith("| ")
        ]
        self.assertEqual(names, ["Width", "---", "default"])

    def test_old_run_files_without_a_column_show_it_as_blank(self):
        rows = [
            {"rel": "a.pdf", "page": "1", "status": "ok"},
            {"rel": "a.pdf", "page": "2", "status": "ok"},
        ]
        lines = _report_lines(rows, columns=("rel", "page", "status"))
        start = lines.index("## Page mix") + 2
        self.assertEqual(
            lines[start : start + 6],
            [
                f"- {name}: blank 2"
                for name in (
                    "kind",
                    "content",
                    "scale_status",
                    "page_size_class",
                    "rotation",
                    "visible_offset",
                )
            ],
        )

    def test_a_width_setting_is_listed_even_when_an_earlier_one_was_not_seeded(self):
        lines = _report_lines([_plan_row(1, zero_found=True, zero_box_ratio=0.2)])
        self.assertIn("| zero | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0.20 |", lines)

    def test_a_page_with_a_blank_text_count_has_no_text(self):
        lines = _report_lines([_plan_row(1, text_runs=""), _plan_row(2)])
        self.assertIn(
            "| Vector pages without any text (outlined text) | 1/2 (50%) |", lines
        )

    def test_every_column_of_the_width_setting_table_counts_its_own_pages(self):
        def found(page, **values):
            return _plan_row(
                page,
                default_found=True,
                **{f"default_{key}": value for key, value in values.items()},
            )

        rows = [
            found(
                1,
                leak=True,
                open_gaps=1,
                dashed_outline=True,
                touches_edge=True,
                box_ratio=0.9,
            ),
            found(
                2,
                leak=True,
                open_gaps=2,
                dashed_outline=True,
                touches_edge=True,
                box_ratio=0.85,
            ),
            found(
                3,
                leak=True,
                open_gaps=1,
                dashed_outline=True,
                touches_edge=True,
                box_ratio=0.5,
            ),
            found(4, leak=True, open_gaps=3, dashed_outline=True, box_ratio=0.4),
            found(5, leak=True, open_gaps=1, box_ratio=0.3),
            found(6, leak=True, open_gaps=0, box_ratio=0.2),
            found(7),
            _plan_row(
                8, default_found=False, default_wall_failure=True, default_box_ratio=0.1
            ),
        ]
        lines = _report_lines(rows)
        header = next(line for line in lines if line.startswith("| Width | Seeded |"))
        row = self.table_row(lines, "## Seeded regions by width setting", "default")
        self.assertEqual(
            dict(
                zip(
                    [cell.strip() for cell in header.strip("|").split("|")],
                    row,
                    strict=True,
                )
            ),
            {
                "Width": "default",
                "Seeded": "8",
                "Found": "7",
                "leak_risk": "6",
                "Open gaps": "5",
                "Dashed outline": "4",
                "Touches box edge": "3",
                "Above 80% of box": "2",
                "Wall-filter failure": "1",
                "Median area / box": "0.45",
            },
        )

    def test_each_rate_leaves_out_the_pages_it_does_not_apply_to(self):
        rows = [
            _plan_row(
                1,
                text_runs=1,
                scale_status="multiple",
                filtered_status="invalid_argument",
                suggestion_removes_dominant=True,
                default_found=True,
                default_box_ratio=0.0,
                proposal_status="ok",
            ),
            _plan_row(
                2, scale_status="none", filtered_status="ok", default_found=False
            ),
            _plan_row(3, kind=KIND_UNKNOWN),
        ]
        lines = _report_lines(rows)
        for expected in (
            "| Extractable text | 3/3 (100%) |",
            "| Page kind recognised | 2/3 (67%) |",
            "| Plan: numeric scale read | 1/2 (50%) |",
            "| Plan: under the 20,000 region cap (filtered) | 1/2 (50%) |",
            "| Plan: changeset proposed (never applied) | 1/1 (100%) |",
            "| Suggestion removes the dominant wall weight | 1/1 (100%) |",
            "| Seeded region above 80% of the box | 0/2 (0%) |",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, lines)
        start = lines.index("| Status | Count |")
        self.assertEqual(lines[start + 2 : start + 4], ["| ok | 1 |", ""])


class CompareContractTests(unittest.TestCase):
    def test_the_comparison_is_a_titled_two_column_table_ending_in_one_newline(self):
        rows = [_plan_row(1, sheet_number="S-1")]
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "corpus_run_a.csv"
            second = Path(directory) / "corpus_run_b.csv"
            corpus.write_csv(first, rows, corpus.RUN_COLUMNS)
            corpus.write_csv(second, rows, corpus.RUN_COLUMNS)
            text = corpus.compare(first, second, Path(directory) / "c.md").read_text(
                encoding="utf-8"
            )
        lines = text.split("\n")
        self.assertEqual(lines[0], "# AI takeoff corpus: corpus_run_a vs corpus_run_b")
        self.assertEqual(lines[1], "")
        self.assertEqual(
            lines[2],
            "Metrics only. Plan pages are the same page-kind guess in both runs.",
        )
        self.assertEqual(lines[3], "")
        self.assertEqual(lines[4], "| Metric | Before | After |")
        self.assertEqual(lines[5], "| --- | --- | --- |")
        self.assertEqual(len(lines[6:-1]), 11)
        self.assertTrue(
            all(len(line.split(" | ")) == _TABLE_CELL_COUNT for line in lines[6:-1])
        )
        self.assertTrue(text.endswith("|\n") and not text.endswith("\n\n"))

    def test_quarter_page_truncation_counts_any_positive_quadrant_count(self):
        after = [
            _plan_row(1, extraction_truncated=True, box_quadrants_truncated=2),
            _plan_row(2, extraction_truncated=True, box_quadrants_truncated=1),
            _plan_row(3, extraction_truncated=True, box_quadrants_truncated=0),
        ]
        table = {name: new for name, _old, new in corpus.compare_metrics([], after)}
        self.assertEqual(
            table["Truncated plan pages still truncated in a quarter-page box"],
            "2/3 (67%)",
        )

    def test_an_empty_or_unreadable_quadrant_count_is_not_a_truncated_quarter(self):
        name = "Truncated plan pages still truncated in a quarter-page box"
        for counts, expected in (
            ([""], "not measured"),
            (["", 1], "1/1 (100%)"),
            (["n/a", 1], "1/2 (50%)"),
        ):
            with self.subTest(counts=counts):
                rows = [
                    _plan_row(
                        index, extraction_truncated=True, box_quadrants_truncated=count
                    )
                    for index, count in enumerate(counts)
                ]
                table = {
                    key: new for key, _old, new in corpus.compare_metrics([], rows)
                }
                self.assertEqual(table[name], expected)

    def test_only_plan_pages_count_in_the_quarter_page_rate(self):
        after = [
            _plan_row(1, extraction_truncated=True, box_quadrants_truncated=1),
            _plan_row(
                2,
                extraction_truncated=True,
                box_quadrants_truncated=0,
                kind="detail",
            ),
        ]
        name = "Truncated plan pages still truncated in a quarter-page box"
        for rows, expected in ((after, "1/1 (100%)"), (after[1:], "not measured")):
            with self.subTest(expected=expected):
                table = {
                    key: new for key, _old, new in corpus.compare_metrics([], rows)
                }
                self.assertEqual(table[name], expected)

    def test_pages_read_whole_are_outside_the_quarter_page_rate(self):
        after = [
            _plan_row(1, extraction_truncated=True, box_quadrants_truncated=1),
            _plan_row(2, extraction_truncated=False, box_quadrants_truncated=0),
        ]
        table = {name: new for name, _old, new in corpus.compare_metrics([], after)}
        self.assertEqual(
            table["Truncated plan pages still truncated in a quarter-page box"],
            "1/1 (100%)",
        )

    def test_failed_pages_and_missing_values_stay_out_of_the_rates(self):
        after = [
            _plan_row(1, sheet_number="S-1", proposal_status="ok"),
            _plan_row(2),
            _plan_row(3),
            _plan_row(4, status="hang"),
        ]
        table = {name: new for name, _old, new in corpus.compare_metrics([], after)}
        self.assertEqual(table["Sheet number found"], "1/3 (33%)")
        self.assertEqual(table["Sheet number repeated within its PDF"], "0/3 (0%)")
        self.assertEqual(table["Plan: proposal failures"], "0/1 (0%)")

    def test_a_sheet_number_used_in_two_pdfs_is_not_repeated_within_its_pdf(self):
        first = _plan_row(1, sheet_number="S-1")
        other_pdf = _plan_row(1, rel="2025\\B\\b.pdf", sheet_number="S-1")
        same_pdf = _plan_row(2, sheet_number="S-1")
        for second, expected in ((other_pdf, "0/2 (0%)"), (same_pdf, "2/2 (100%)")):
            with self.subTest(rel=second["rel"]):
                table = {
                    name: new
                    for name, _old, new in corpus.compare_metrics([], [first, second])
                }
                self.assertEqual(
                    table["Sheet number repeated within its PDF"], expected
                )

    def test_only_sheet_numbers_made_of_zeros_are_zero_sheet_numbers(self):
        for number, expected in (
            ("SA-0", "1/1 (100%)"),
            ("S0A", "1/1 (100%)"),
            ("S-00", "1/1 (100%)"),
            ("S0.1", "0/1 (0%)"),
            ("S-01", "0/1 (0%)"),
        ):
            with self.subTest(number=number):
                after = [_plan_row(1, sheet_number=number)]
                table = {
                    name: new for name, _old, new in corpus.compare_metrics([], after)
                }
                self.assertEqual(table["Zero sheet numbers (S0 style)"], expected)

    def test_the_summary_and_the_comparison_are_utf_8_files(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            run_csv = folder / "corpus_run_\u00f1.csv"
            corpus.write_csv(run_csv, [_plan_row(1)], corpus.RUN_COLUMNS)
            for path in (
                corpus.report(run_csv, folder / "s.md"),
                corpus.compare(run_csv, run_csv, folder / "c.md"),
            ):
                with self.subTest(name=path.name):
                    self.assertIn("corpus_run_\u00f1".encode(), path.read_bytes())


class PlanScaleResolutionTests(unittest.TestCase):
    def test_the_plan_scale_status_wins_and_the_page_scale_is_the_fallback(self):
        resolved = corpus._plan_resolved
        self.assertTrue(
            resolved({"plan_scale_status": "resolved", "scale_status": "multiple"})
        )
        self.assertFalse(
            resolved({"plan_scale_status": "ambiguous", "scale_status": "single"})
        )
        self.assertTrue(resolved({"scale_status": "single"}))
        self.assertFalse(resolved({"scale_status": "multiple"}))
        self.assertFalse(resolved({"plan_scale_status": "", "scale_status": "none"}))
        self.assertFalse(resolved({}))


class ReportMarkdownStructureTests(unittest.TestCase):
    """The summary is read by people and pasted into documents: pin its skeleton.
    Section names, table columns and block layout are the contract; the numbers inside
    the tables are pinned by the semantic tests above.
    """

    HEADINGS: ClassVar[list] = [
        "## Pass rates",
        "## Hand values",
        "## Page mix",
        "## Timing percentiles (seconds)",
        "## Failure categories (most frequent first)",
        "## Line kinds and widths by project (proxy for firm)",
        "## Wall width (default suggestion)",
        "## Seeded regions by width setting",
        "## Outlined text",
        f"## Seeded call time vs the {corpus.PROXY_TIMEOUT_S:g} s proxy timeout",
        "## Proposal categories (auto-seeded rooms)",
        "## Per project (firm proxy)",
        "## Prioritized fix list",
    ]
    TABLES: ClassVar[list] = [
        ["Metric", "Rate"],
        ["PDF", "Page", "Expected SF", "Measured SF", "Error %"],
        ["Measure", "p50", "p90", "p99", "max"],
        ["Project", "Pages", "wall", "dashed", "thin", "symbol", "width histogram"],
        ["Metric", "Rate"],
        [
            "Width",
            "Seeded",
            "Found",
            "leak_risk",
            "Open gaps",
            "Dashed outline",
            "Touches box edge",
            "Above 80% of box",
            "Wall-filter failure",
            "Median area / box",
        ],
        ["Metric", "Rate"],
        ["Width", "p50", "p90", "max", "Over half the timeout", "Over the timeout"],
        ["Status", "Count"],
        ["Assumption subject", "Count"],
        [
            "Project",
            "Pages",
            "Plans",
            "Dominant wall width",
            "Dash arrays",
            "Page failures",
            "Wall-filter failures",
            "Proposal failures",
        ],
    ]
    PROSE = (
        re.compile(
            r"^Metrics only: PDFs are P-ids and projects J-ids \(the key file next to "
            r"this summary maps them\); no paths, titles, sheet numbers or drawing content\.$"
        ),
        re.compile(r"^PDFs: \d+; pages: \d+; plan-like pages: \d+\.$"),
        re.compile(
            r"^Width settings: default \(suggested\), zero \(min_width 0\), "
            r"heavy \(heaviest long-line class\)\.$"
        ),
    )

    @staticmethod
    def cells(line):
        return [cell.strip() for cell in line[1:-1].split("|")]

    def test_a_full_report_has_the_documented_sections_tables_and_nothing_else(self):
        lines = _report_lines(_fix_rows())
        self.assertEqual(lines[0], "# AI takeoff corpus run corpus_run_x")
        self.assertEqual(lines[1], "")
        self.assertEqual(
            [line for line in lines if line.startswith("## ")], self.HEADINGS
        )
        tables = []
        index = 2
        while index < len(lines):
            line = lines[index]
            if line == "":
                index += 1
            elif line.startswith("## "):
                self.assertEqual(lines[index - 1], "", line)
                self.assertEqual(lines[index + 1], "", line)
                index += 1
            elif line.startswith("|"):
                end = index
                while end < len(lines) and lines[end].startswith("|"):
                    end += 1
                block = lines[index:end]
                self.assertEqual(lines[index - 1], "", block[0])
                self.assertTrue(end == len(lines) or lines[end] == "", block[0])
                for row in block:
                    self.assertTrue(row.startswith("| ") and row.endswith(" |"), row)
                header, separator, *body = [self.cells(row) for row in block]
                self.assertEqual(set(separator), {"---"}, block[1])
                self.assertEqual(len(separator), len(header), block[0])
                for row in body:
                    self.assertEqual(len(row), len(header), row)
                tables.append(header)
                index = end
            elif line.startswith("- ") or re.match(r"^\d+\. \*\*", line):
                self.assertTrue(
                    lines[index - 1] == ""
                    or lines[index - 1][:2] == line[:2]
                    or re.match(r"^\d+\. ", lines[index - 1]),
                    line,
                )
                index += 1
            else:
                self.assertTrue(
                    any(pattern.match(line) for pattern in self.PROSE), repr(line)
                )
                index += 1
        self.assertEqual(tables, self.TABLES)

    def test_the_hand_value_section_is_a_sentence_when_nothing_was_measured(self):
        lines = _report_lines([_plan_row(1)])
        start = lines.index("## Hand values")
        self.assertEqual(
            lines[start : start + 4],
            [
                "## Hand values",
                "",
                "Not measured: hand_values.csv has no expected_sf rows for these pages.",
                "",
            ],
        )


class CommandLineMessageTests(unittest.TestCase):
    def run_main(self, arguments):
        error = io.StringIO()
        output = io.StringIO()
        with contextlib.redirect_stderr(error), contextlib.redirect_stdout(output):
            try:
                code = corpus.main(arguments)
            except SystemExit as exit_request:
                code = exit_request.code
        return code, output.getvalue(), error.getvalue()

    def test_usage_errors_say_what_to_do(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "share"
            source.mkdir()
            code, _out, error = self.run_main(
                ["sample", "--source", str(source), "--out", str(source / "corpus")]
            )
            self.assertEqual(code, 2)
            self.assertTrue(
                error.endswith(
                    "error: --out must be outside --source (the source is read-only)\n"
                ),
                error,
            )
            code, _out, error = self.run_main(
                ["run", "--out", str(Path(directory) / "out")]
            )
            self.assertEqual(code, 2)
            self.assertTrue(
                error.endswith(
                    "error: run needs sample.csv in --out; "
                    "run the sample command with --source first\n"
                ),
                error,
            )

    def test_help_describes_the_tool_with_the_first_line_of_the_module_text(self):
        with mock.patch.dict(os.environ, {"COLUMNS": "200"}):
            code, output, _error = self.run_main(["--help"])
        self.assertEqual(code, 0)
        self.assertIn(
            "Offline corpus harness for the AI takeoff tools (measurement only).",
            output,
        )
        self.assertNotIn("Confidentiality", output)

    def test_report_and_comparison_names_replace_only_the_first_run_marker(self):
        rows = [_plan_row(1)]
        with tempfile.TemporaryDirectory() as directory:
            run_csv = Path(directory) / "corpus_run_run_1.csv"
            corpus.write_csv(run_csv, rows, corpus.RUN_COLUMNS)
            out = str(Path(directory) / "out")
            code, printed, _error = self.run_main(
                ["report", "--out", out, "--run", str(run_csv)]
            )
            self.assertEqual(code, 0)
            self.assertEqual(
                Path(printed.strip()), Path(directory) / "corpus_summary_run_1.md"
            )
            code, printed, _error = self.run_main(
                [
                    "compare",
                    "--out",
                    out,
                    "--before",
                    str(run_csv),
                    "--run",
                    str(run_csv),
                ]
            )
            self.assertEqual(code, 0)
            self.assertEqual(
                Path(printed.strip()), Path(directory) / "corpus_compare_run_1.md"
            )


if __name__ == "__main__":
    unittest.main()
