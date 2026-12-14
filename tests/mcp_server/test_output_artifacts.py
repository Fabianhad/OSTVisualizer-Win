import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from ost_visualizer.mcp_server import output_artifacts as output_module
from ost_visualizer.mcp_server.output_artifacts import (
    JSON_OUTPUT_SUFFIX,
    MCP_OUTPUT_DIR_NAME,
    TEXT_OUTPUT_SUFFIX,
    McpOutputFormatter,
)

LONG_TEXT = "log line\n" * 40
LONG_JSON_VALUE = "x" * 200


class McpOutputArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output_dir = Path(self.tmp.name) / MCP_OUTPUT_DIR_NAME
        self.clock = lambda: datetime(2026, 7, 7, 12, 30, 45, 123456)
        self.nonce_factory = lambda: "fixed-id"

    def formatter(self, inline_max_chars=80, preview_max_chars=30):
        return McpOutputFormatter(
            self.output_dir,
            inline_max_chars=inline_max_chars,
            preview_max_chars=preview_max_chars,
            clock=self.clock,
            nonce_factory=self.nonce_factory,
        )

    def test_short_output_remains_inline_without_file(self):
        formatter = self.formatter(inline_max_chars=500)
        result = {"success": True, "data": {"message": "small"}}
        formatted = formatter.format_result("tool-list_databases", result)
        self.assertFalse(formatted.inline_truncated)
        self.assertEqual(json.loads(formatted.text), result)
        self.assertEqual(formatted.structured_content, result)
        self.assertFalse(self.output_dir.exists())

    def test_long_output_is_summarized_and_saved_to_json_file(self):
        formatter = self.formatter()
        result = {
            "success": True,
            "status": "truncated",
            "meta": {"truncated": True, "has_more": True},
            "data": {"stdout": LONG_JSON_VALUE},
        }
        formatted = formatter.format_result("tool-long_stdout", result)
        self.assertTrue(formatted.inline_truncated)
        self.assertIn("Full output saved to:", formatted.text)
        self.assertNotIn(LONG_JSON_VALUE, formatted.text)
        self.assertIsNotNone(formatted.artifact)
        output_path = Path(formatted.artifact.path)
        self.assertEqual(output_path.suffix, JSON_OUTPUT_SUFFIX)
        self.assertTrue(output_path.exists())
        self.assertEqual(json.loads(output_path.read_text(encoding="utf-8")), result)
        self.assertTrue(formatted.structured_content["full_output_saved"])
        self.assertEqual(formatted.structured_content["format"], "json")
        self.assertEqual(
            formatted.structured_content["meta"],
            {"truncated": True, "has_more": True},
        )
        self.assertEqual(
            formatted.structured_content["inline_char_count"],
            len(json.dumps(result, ensure_ascii=False)),
        )
        self.assertGreater(formatted.structured_content["inline_char_count"], 80)
        self.assertEqual(
            formatted.structured_content["full_output"]["path"],
            str(output_path),
        )
        self.assertEqual(formatted.structured_content["full_output"]["format"], "json")
        self.assertNotIn("data", formatted.structured_content)

    def test_long_stderr_failure_preserves_full_output(self):
        formatter = self.formatter()
        result = {
            "success": False,
            "status": "command_failed",
            "error": {"code": "failed", "message": "command failed"},
            "stderr": "error line\n" * 80,
            "exit_code": 1,
        }
        formatted = formatter.format_result("tool-command", result)
        output_path = Path(formatted.artifact.path)
        saved = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["stderr"], result["stderr"])
        self.assertEqual(formatted.structured_content["error"], result["error"])
        self.assertTrue(formatted.structured_content["inline_truncated"])

    def test_long_plain_text_output_is_saved_to_txt_file(self):
        formatter = self.formatter()
        formatted = formatter.format_result("tool-log", LONG_TEXT)
        output_path = Path(formatted.artifact.path)
        self.assertEqual(output_path.suffix, TEXT_OUTPUT_SUFFIX)
        self.assertEqual(output_path.read_text(encoding="utf-8"), LONG_TEXT)
        self.assertEqual(formatted.artifact.format, "text")
        self.assertEqual(formatted.artifact.mime_type, "text/plain")
        self.assertEqual(formatted.structured_content["format"], "text")

    def test_file_names_are_sanitized(self):
        formatter = self.formatter()
        formatted = formatter.format_result(
            "tool:bad/name with spaces",
            {"data": "x" * 200},
        )
        output_name = Path(formatted.artifact.path).name
        self.assertIn("tool-bad-name-with-spaces", output_name)
        self.assertNotIn(":", output_name)
        self.assertNotIn("/", output_name)

    def test_existing_files_are_not_overwritten(self):
        formatter = self.formatter()
        self.output_dir.mkdir(parents=True)
        existing = (
            self.output_dir
            / f"20260707_123045_123456_tool-long_fixed-id{JSON_OUTPUT_SUFFIX}"
        )
        existing.write_text("keep me", encoding="utf-8")
        formatted = formatter.format_result("tool-long", {"data": "x" * 200})
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep me")
        self.assertTrue(
            Path(formatted.artifact.path).name.endswith(f"_1{JSON_OUTPUT_SUFFIX}")
        )

    def test_file_write_failure_falls_back_to_inline_preview(self):
        blocking_path = self.output_dir
        blocking_path.write_text("not a directory", encoding="utf-8")
        formatter = self.formatter()
        formatted = formatter.format_result("tool-long", {"data": "x" * 200})
        self.assertTrue(formatted.inline_truncated)
        self.assertIsNone(formatted.artifact)
        self.assertIn("saving the full output failed", formatted.text)
        self.assertIn("output_save_error", formatted.structured_content)

    def test_preview_is_deterministic(self):
        formatter = self.formatter(preview_max_chars=25)
        result = {"data": "abcdefghijklmnopqrstuvwxyz" * 10}
        first = formatter.format_result("tool-preview", result)
        second = formatter.format_result("tool-preview", result)
        self.assertEqual(
            first.structured_content["preview"],
            second.structured_content["preview"],
        )
        self.assertEqual(
            first.structured_content["preview"], '{"data": "abcdefghijklmno'
        )
        self.assertLessEqual(len(first.structured_content["preview"]), 25)

    def test_inline_limit_is_inclusive_and_counts_characters(self):
        formatter = self.formatter(inline_max_chars=40)
        at_limit = {"data": "x" * 28}
        self.assertEqual(len(json.dumps(at_limit)), 40)
        inline = formatter.format_result("tool-edge", at_limit)
        self.assertFalse(inline.inline_truncated)
        self.assertIsNone(inline.artifact)
        over_limit = {"data": "x" * 29}
        spilled = formatter.format_result("tool-edge", over_limit)
        self.assertTrue(spilled.inline_truncated)
        self.assertEqual(spilled.structured_content["inline_char_count"], 41)
        # Non-ASCII text is measured and stored as characters, not JSON escapes.
        accents = formatter.format_result("tool-accents", {"data": "é" * 28})
        self.assertFalse(accents.inline_truncated)
        self.assertEqual(
            accents.text, json.dumps({"data": "é" * 28}, ensure_ascii=False)
        )

    def test_default_limits_keep_twelve_thousand_characters_inline(self):
        formatter = McpOutputFormatter(
            self.output_dir, clock=self.clock, nonce_factory=self.nonce_factory
        )
        self.assertEqual(formatter.inline_max_chars, 12000)
        self.assertEqual(formatter.output_dir, self.output_dir)
        self.assertFalse(
            formatter.format_result("tool-text", "x" * 12000).inline_truncated
        )
        spilled = formatter.format_result("tool-text", "x" * 12001)
        self.assertTrue(spilled.inline_truncated)
        self.assertEqual(len(spilled.structured_content["preview"]), 3000)

    def test_non_positive_limits_are_clamped_to_one(self):
        formatter = McpOutputFormatter(
            self.output_dir,
            inline_max_chars=0,
            preview_max_chars=-5,
            preview_max_lines=0,
            clock=self.clock,
            nonce_factory=self.nonce_factory,
        )
        self.assertEqual(formatter.inline_max_chars, 1)
        self.assertEqual(formatter.format_result("tool-one", "a").text, "a")
        formatted = formatter.format_result("tool-one", "abc\ndef")
        self.assertEqual(formatted.structured_content["preview"], "a")

    def test_saved_json_is_indented_utf8_and_size_matches_the_file(self):
        formatter = self.formatter()
        result = {"data": "é" * 100}
        formatted = formatter.format_result("tool-utf8", result)
        path = Path(formatted.artifact.path)
        raw = path.read_bytes()
        self.assertEqual(formatted.artifact.size_bytes, len(raw))
        self.assertEqual(formatted.artifact.mime_type, "application/json")
        self.assertEqual(formatted.artifact.format, "json")
        text = raw.decode("utf-8")
        self.assertEqual(text, '{\n  "data": "' + "é" * 100 + '"\n}')
        self.assertEqual(path.parent, self.output_dir)

    def test_artifact_name_has_timestamp_label_and_nonce(self):
        formatter = self.formatter()
        formatted = formatter.format_result("tool-long", {"data": "x" * 200})
        self.assertEqual(
            Path(formatted.artifact.path).name,
            f"20260707_123045_123456_tool-long_fixed-id{JSON_OUTPUT_SUFFIX}",
        )

    def test_nonce_is_sanitized_truncated_and_never_empty(self):
        cases = (
            ("../../evil nonce", "evil-nonce"),
            ("n" * 40, "n" * 16),
            ("///", "mcp-output"),
        )
        for nonce, expected in cases:
            with self.subTest(nonce=nonce):
                formatter = McpOutputFormatter(
                    self.output_dir,
                    inline_max_chars=10,
                    clock=self.clock,
                    nonce_factory=lambda nonce=nonce: nonce,
                )
                formatted = formatter.format_result("tool-x", "y" * 50)
                path = Path(formatted.artifact.path)
                self.assertEqual(path.parent, self.output_dir)
                self.assertEqual(
                    path.name,
                    f"20260707_123045_123456_tool-x_{expected}{TEXT_OUTPUT_SUFFIX}",
                )

    def test_label_that_sanitizes_to_nothing_uses_a_placeholder_and_stays_bounded(self):
        formatter = self.formatter()
        for label, expected in (("...", "mcp-output"), ("é" * 5, "mcp-output")):
            with self.subTest(label=label):
                name = Path(
                    formatter.format_result(label, "z" * 200).artifact.path
                ).name
                self.assertIn(f"_{expected}_fixed-id", name)
        long_name = Path(
            formatter.format_result("a" * 200, "z" * 200).artifact.path
        ).name
        self.assertIn("_" + "a" * 80 + "_fixed-id", long_name)
        self.assertNotIn("a" * 81, long_name)

    def test_unique_name_search_gives_up_and_falls_back_to_inline_preview(self):
        formatter = self.formatter()
        self.output_dir.mkdir(parents=True)
        base = "20260707_123045_123456_tool-busy_fixed-id"
        for suffix in ("", "_1", "_2"):
            (self.output_dir / f"{base}{suffix}{TEXT_OUTPUT_SUFFIX}").write_text(
                "keep", encoding="utf-8"
            )
        with patch.object(output_module, "MAX_UNIQUE_FILENAME_ATTEMPTS", 3):
            formatted = formatter.format_result("tool-busy", "y" * 200)
        self.assertIsNone(formatted.artifact)
        self.assertTrue(formatted.inline_truncated)
        self.assertEqual(
            formatted.save_error, "Could not create a unique MCP output file"
        )
        self.assertEqual(len(list(self.output_dir.iterdir())), 3)
        (self.output_dir / f"{base}_2{TEXT_OUTPUT_SUFFIX}").unlink()
        with patch.object(output_module, "MAX_UNIQUE_FILENAME_ATTEMPTS", 3):
            formatted = formatter.format_result("tool-busy", "y" * 200)
        self.assertEqual(
            Path(formatted.artifact.path).name, f"{base}_2{TEXT_OUTPUT_SUFFIX}"
        )

    def test_unencodable_text_falls_back_to_inline_preview(self):
        formatter = self.formatter()
        formatted = formatter.format_result("tool-surrogate", chr(0xD800) * 200)
        self.assertIsNone(formatted.artifact)
        self.assertTrue(formatted.inline_truncated)
        self.assertIn("surrogates not allowed", formatted.save_error)
        self.assertEqual(
            formatted.structured_content["output_save_error"], formatted.save_error
        )
        self.assertEqual(list(self.output_dir.glob("*.txt")), [])

    def test_missing_parent_directories_are_created_for_the_output_dir(self):
        nested = Path(self.tmp.name) / "deep" / "er" / MCP_OUTPUT_DIR_NAME
        formatter = McpOutputFormatter(
            nested,
            inline_max_chars=10,
            clock=self.clock,
            nonce_factory=self.nonce_factory,
        )
        formatted = formatter.format_result("tool-nested", "y" * 50)
        self.assertEqual(Path(formatted.artifact.path).parent, nested)
        self.assertEqual(Path(formatted.artifact.path).read_text("utf-8"), "y" * 50)

    def test_preview_is_limited_by_characters_and_lines(self):
        formatter = McpOutputFormatter(
            self.output_dir,
            inline_max_chars=10,
            preview_max_chars=100,
            preview_max_lines=3,
            clock=self.clock,
            nonce_factory=self.nonce_factory,
        )
        text = "".join(f"line {number}\n" for number in range(10))
        preview = formatter.format_result("tool-lines", text).structured_content[
            "preview"
        ]
        self.assertEqual(preview, "line 0\nline 1\nline 2")
        char_limited = self.formatter(inline_max_chars=10, preview_max_chars=10)
        preview = char_limited.format_result(
            "tool-chars", "abcdef\nghijklmnop\nqrs"
        ).structured_content["preview"]
        self.assertEqual(preview, "abcdef\nghi")

    def test_summary_copies_only_envelope_fields_of_dict_results(self):
        formatter = self.formatter()
        result = {
            "success": True,
            "status": "ok",
            "meta": {"has_more": False},
            "data": "x" * 200,
            "stderr": "secret " * 10,
        }
        summary = formatter.format_result("tool-envelope", result).structured_content
        self.assertEqual(summary["success"], True)
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["meta"], {"has_more": False})
        self.assertNotIn("data", summary)
        self.assertNotIn("stderr", summary)
        self.assertNotIn("error", summary)
        listing = formatter.format_result(
            "tool-list", ["item"] * 100
        ).structured_content
        self.assertEqual(
            set(listing),
            {
                "inline_truncated",
                "inline_char_count",
                "preview",
                "format",
                "full_output_saved",
                "full_output",
            },
        )
        self.assertEqual(listing["format"], "json")


class McpOutputContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output_dir = Path(self.tmp.name) / "outputs"
        self.clock = lambda: datetime(2026, 7, 7, 12, 30, 45, 123456)

    def formatter(self, **options):
        options.setdefault("nonce_factory", lambda: "fixed-id")
        return McpOutputFormatter(self.output_dir, clock=self.clock, **options)

    def test_module_defaults(self):
        self.assertEqual(output_module.DEFAULT_PREVIEW_MAX_LINES, 40)
        self.assertEqual(MCP_OUTPUT_DIR_NAME, "mcp_outputs")
        self.assertEqual(output_module.MAX_UNIQUE_FILENAME_ATTEMPTS, 1000)

    def test_the_default_nonce_is_eight_hex_characters(self):
        formatter = McpOutputFormatter(
            self.output_dir, inline_max_chars=10, clock=self.clock
        )
        names = {
            Path(formatter.format_result("tool-x", "y" * 50).artifact.path).name
            for _ in range(2)
        }
        self.assertEqual(len(names), 2)
        for name in names:
            self.assertRegex(name, r"^20260707_123045_123456_tool-x_[0-9a-f]{8}\.txt$")

    def test_results_and_artifacts_are_immutable_values(self):
        import dataclasses

        formatted = self.formatter(inline_max_chars=10).format_result(
            "tool-x", "y" * 50
        )
        for target, field in (
            (formatted, "text"),
            (formatted.artifact, "path"),
            (output_module._SerializedOutput("a", "b", ".x", "f", "m"), "suffix"),
        ):
            with (
                self.subTest(type=type(target).__name__),
                self.assertRaises(dataclasses.FrozenInstanceError),
            ):
                setattr(target, field, "changed")

    def test_the_last_numbered_name_is_still_available(self):
        formatter = self.formatter(inline_max_chars=10)
        self.output_dir.mkdir(parents=True)
        base = "20260707_123045_123456_tool-x_fixed-id"
        for attempt in range(999):
            name = f"{base}.txt" if attempt == 0 else f"{base}_{attempt}.txt"
            (self.output_dir / name).write_text("", encoding="utf-8")
        formatted = formatter.format_result("tool-x", "y" * 50)
        self.assertIsNotNone(formatted.artifact)
        self.assertEqual(Path(formatted.artifact.path).name, f"{base}_999.txt")

    def test_the_default_preview_keeps_forty_lines(self):
        formatter = self.formatter(inline_max_chars=10, preview_max_chars=100000)
        text = "\n".join(f"line {number}" for number in range(60))
        formatted = formatter.format_result("tool-x", text)
        preview = formatted.structured_content["preview"]
        self.assertEqual(preview.splitlines(), [f"line {n}" for n in range(40)])

    def test_a_zero_line_limit_still_previews_one_line(self):
        formatter = self.formatter(inline_max_chars=10, preview_max_lines=0)
        formatted = formatter.format_result("tool-x", "first\nsecond\nthird")
        self.assertEqual(formatted.structured_content["preview"], "first")

    def test_a_preview_stops_once_its_characters_are_used_up_even_before_blank_lines(
        self,
    ):
        """Pins only the visible result: a full-width line is followed by no
        text in the preview (the final strip also hides a trailing blank
        line, so this does not by itself prove the early stop)."""
        formatter = self.formatter(inline_max_chars=10, preview_max_chars=10)
        formatted = formatter.format_result("tool-x", "abcdefghi\n\nsecond line here")
        self.assertEqual(formatted.structured_content["preview"], "abcdefghi")

    def test_a_saved_summary_describes_its_file_completely(self):
        formatted = self.formatter(inline_max_chars=10).format_result(
            "tool-x", {"data": "y" * 50}
        )
        artifact = formatted.artifact
        self.assertEqual(
            formatted.structured_content["full_output"],
            {
                "path": artifact.path,
                "format": "json",
                "mime_type": "application/json",
                "size_bytes": Path(artifact.path).stat().st_size,
            },
        )

    def test_names_are_trimmed_of_leading_and_trailing_separators_only(self):
        from ost_visualizer.mcp_server.output_artifacts import _sanitize_filename_part

        self.assertEqual(_sanitize_filename_part("._-ab-_."), "ab")
        self.assertEqual(_sanitize_filename_part("XabX"), "XabX")
        self.assertEqual(_sanitize_filename_part("a b"), "a-b")


class McpOutputSecondPassTests(unittest.TestCase):
    """Exact messages, error scoping and coercions found open by the 2nd audit."""

    BARE_SUMMARY_KEYS: ClassVar[set] = {
        "inline_truncated",
        "inline_char_count",
        "preview",
        "format",
        "full_output_saved",
        "full_output",
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output_dir = Path(self.tmp.name) / "outputs"
        self.clock = lambda: datetime(2026, 7, 7, 12, 30, 45, 123456)

    def formatter(self, **options):
        options.setdefault("nonce_factory", lambda: "fixed-id")
        options.setdefault("inline_max_chars", 10)
        options.setdefault("preview_max_chars", 30)
        return McpOutputFormatter(self.output_dir, clock=self.clock, **options)

    def test_the_saved_notice_reads_exactly_as_documented(self):
        formatted = self.formatter().format_result("tool-x", "y" * 50)
        self.assertEqual(
            formatted.text,
            "Output from tool-x was too long to show inline (50 characters). "
            f"Full output saved to: {formatted.artifact.path}\n\n"
            f"Preview:\n{'y' * 30}",
        )

    def test_the_save_failed_notice_reads_exactly_as_documented(self):
        self.output_dir.write_text("not a directory", encoding="utf-8")
        formatted = self.formatter().format_result("tool-x", "y" * 50)
        self.assertIsNotNone(formatted.save_error)
        self.assertEqual(
            formatted.text,
            "Output from tool-x was too long to show inline (50 characters), "
            f"and saving the full output failed: {formatted.save_error}\n\n"
            f"Preview:\n{'y' * 30}",
        )

    def test_a_permission_error_is_reported_as_such_without_retrying_names(self):
        opened = []

        def deny(path, *args, **kwargs):
            opened.append(path)
            raise PermissionError(13, "denied by test")

        with patch.object(Path, "open", autospec=True, side_effect=deny):
            formatted = self.formatter().format_result("tool-x", "y" * 50)
        self.assertEqual(len(opened), 1)
        self.assertIsNone(formatted.artifact)
        self.assertIn("denied by test", formatted.save_error)
        self.assertNotIn("unique", formatted.save_error)

    def test_only_io_and_encoding_errors_count_as_save_failures(self):
        """Characterisation of current behaviour: an unexpected exception type
        from the writer propagates instead of becoming a save_error."""
        formatter = self.formatter()
        with (
            patch.object(
                McpOutputFormatter, "_write_artifact", side_effect=KeyError("bug")
            ),
            self.assertRaises(KeyError),
        ):
            formatter.format_result("tool-x", "y" * 50)

    def test_envelope_words_inside_long_text_or_lists_are_not_summary_fields(self):
        formatter = self.formatter()
        long_text = formatter.format_result(
            "tool-text", "success status meta error\n" * 10
        )
        self.assertEqual(set(long_text.structured_content), self.BARE_SUMMARY_KEYS)
        self.assertEqual(long_text.structured_content["format"], "text")
        listing = formatter.format_result(
            "tool-list", ["success", "status", "meta", "error"] * 5
        )
        self.assertEqual(set(listing.structured_content), self.BARE_SUMMARY_KEYS)
        self.assertEqual(listing.structured_content["format"], "json")

    def test_limits_given_as_text_or_floats_are_coerced_to_whole_numbers(self):
        """Characterisation of current behaviour: the constructor int()-coerces
        its limits (no caller passes strings or floats today)."""
        formatter = McpOutputFormatter(
            self.output_dir,
            inline_max_chars="40",
            preview_max_chars=25.9,
            preview_max_lines="2",
            clock=self.clock,
            nonce_factory=lambda: "fixed-id",
        )
        self.assertEqual(formatter.inline_max_chars, 40)
        self.assertIs(type(formatter.inline_max_chars), int)
        lines = formatter.format_result("tool-x", "l1\nl2\nl3\n" + "z" * 60)
        self.assertEqual(lines.structured_content["preview"], "l1\nl2")
        chars = formatter.format_result("tool-x", "z" * 60)
        self.assertEqual(chars.structured_content["preview"], "z" * 25)

    def test_blank_edges_of_a_preview_are_trimmed(self):
        formatter = self.formatter(
            inline_max_chars=2, preview_max_chars=100, preview_max_lines=4
        )
        leading = formatter.format_result("tool-x", "\n\n  \nabc")
        self.assertEqual(leading.structured_content["preview"], "abc")
        trailing = formatter.format_result("tool-x", "abc\n   \n\n\nxyz")
        self.assertEqual(trailing.structured_content["preview"], "abc")

    def test_the_default_clock_is_the_local_current_time(self):
        formatter = McpOutputFormatter(self.output_dir)
        self.assertEqual(formatter._clock, datetime.now)

    def test_the_file_extensions_are_the_literal_json_and_txt(self):
        # The other tests derive names from the exported suffix constants.
        self.assertEqual(JSON_OUTPUT_SUFFIX, ".json")
        self.assertEqual(TEXT_OUTPUT_SUFFIX, ".txt")
        formatter = self.formatter()
        as_json = formatter.format_result("tool-x", {"data": "y" * 50})
        as_text = formatter.format_result("tool-x", "y" * 50)
        self.assertEqual(
            Path(as_json.artifact.path).name,
            "20260707_123045_123456_tool-x_fixed-id.json",
        )
        self.assertEqual(
            Path(as_text.artifact.path).name,
            "20260707_123045_123456_tool-x_fixed-id.txt",
        )

    def test_names_keep_letters_digits_dots_underscores_and_dashes(self):
        from ost_visualizer.mcp_server.output_artifacts import _sanitize_filename_part

        self.assertEqual(_sanitize_filename_part("aZ09.b_c-d"), "aZ09.b_c-d")
        self.assertEqual(_sanitize_filename_part("tool v1.2_b-3"), "tool-v1.2_b-3")
        self.assertEqual(_sanitize_filename_part("a--b"), "a--b")
        self.assertEqual(_sanitize_filename_part("a- b"), "a--b")

    def test_save_error_is_none_unless_a_save_failed(self):
        inline = self.formatter(inline_max_chars=500).format_result("tool-x", "x")
        saved = self.formatter().format_result("tool-x", "y" * 50)
        self.assertIsNone(inline.save_error)
        self.assertIsNone(saved.save_error)
        self.assertIsNotNone(saved.artifact)

    def test_a_failed_save_summary_says_nothing_was_saved(self):
        self.output_dir.write_text("not a directory", encoding="utf-8")
        formatted = self.formatter().format_result("tool-x", "y" * 50)
        summary = formatted.structured_content
        self.assertIsNone(formatted.artifact)
        self.assertIs(summary["full_output_saved"], False)
        self.assertNotIn("full_output", summary)
        self.assertEqual(summary["output_save_error"], formatted.save_error)

    def test_preview_lines_are_split_on_crlf_without_carriage_returns(self):
        formatter = self.formatter(
            inline_max_chars=5, preview_max_chars=100, preview_max_lines=2
        )
        formatted = formatter.format_result("tool-x", "one\r\ntwo\r\nthree")
        self.assertEqual(formatted.structured_content["preview"], "one\ntwo")

    def test_indentation_of_a_truncated_preview_line_is_kept(self):
        formatter = self.formatter(inline_max_chars=5, preview_max_chars=10)
        formatted = formatter.format_result("tool-x", "abc\n    def\nzzz")
        self.assertEqual(formatted.structured_content["preview"], "abc\n    de")

    def test_the_output_dir_may_be_given_as_a_plain_string(self):
        formatter = McpOutputFormatter(
            str(self.output_dir),
            inline_max_chars=5,
            clock=self.clock,
            nonce_factory=lambda: "fixed-id",
        )
        self.assertEqual(formatter.output_dir, self.output_dir)
        self.assertIsInstance(formatter.output_dir, Path)
        formatted = formatter.format_result("tool-x", "y" * 50)
        self.assertEqual(Path(formatted.artifact.path).parent, self.output_dir)

    def test_a_non_string_nonce_is_converted_to_text_for_the_file_name(self):
        formatter = McpOutputFormatter(
            self.output_dir,
            inline_max_chars=5,
            clock=self.clock,
            nonce_factory=lambda: 12345,
        )
        formatted = formatter.format_result("tool-x", "y" * 50)
        self.assertEqual(
            Path(formatted.artifact.path).name,
            "20260707_123045_123456_tool-x_12345.txt",
        )

    def test_a_run_of_unsafe_characters_becomes_one_dash(self):
        from ost_visualizer.mcp_server.output_artifacts import _sanitize_filename_part

        self.assertEqual(_sanitize_filename_part("a  b//c"), "a-b-c")
        self.assertEqual(_sanitize_filename_part("a: /\\ b"), "a-b")
