import contextlib
import io
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.helpers.check_script import script_exit_code, write_files
from tools import check_text_wording as wording

_SINK_KINDS = {
    "QAction": "action",
    "QCheckBox": "option",
    "QCommandLinkButton": "button",
    "QGroupBox": "group",
    "QLabel": "label",
    "QMenu": "menu",
    "QPushButton": "button",
    "QRadioButton": "option",
    "QToolButton": "button",
    "action_spec": "action",
    "addAction": "action",
    "addButton": "button",
    "addMenu": "menu",
    "addTab": "tab",
    "insertTab": "tab",
    "setHeaderLabels": "header",
    "setHorizontalHeaderLabels": "header",
    "setPlaceholderText": "placeholder",
    "setStatusTip": "tooltip",
    "setTabText": "tab",
    "setTitle": "group",
    "setToolTip": "tooltip",
    "setVerticalHeaderLabels": "header",
    "setWindowTitle": "title",
    "showMessage": "status",
}
_BRITISH_SPELLINGS = (
    "behaviour",
    "catalogue",
    "centimetre",
    "centimetres",
    "centre",
    "colour",
    "colours",
    "dialogue",
    "finalise",
    "grey",
    "greyscale",
    "initialise",
    "initialised",
    "initialising",
    "licence",
    "metre",
    "metres",
    "millimetre",
    "millimetres",
    "neighbour",
    "neighbouring",
    "organise",
    "pre-defined",
    "synchronise",
    "visualise",
    "whilst",
)
_DOMAIN_NOUNS = (
    "Annotation",
    "Annotations",
    "Area",
    "Areas",
    "Bid",
    "Bids",
    "Condition",
    "Conditions",
    "Delete",
    "Folder",
    "Folders",
    "Layer",
    "Layers",
    "Page",
    "Pages",
    "Project",
    "Projects",
    "Takeoff",
    "Takeoffs",
)
_SMALL_WORDS = (
    "a",
    "an",
    "and",
    "as",
    "at",
    "but",
    "by",
    "for",
    "from",
    "in",
    "into",
    "nor",
    "of",
    "on",
    "or",
    "per",
    "the",
    "to",
    "via",
    "vs",
    "while",
    "with",
)
_UNITS = ("cm", "ft", "in", "m", "mm", "pt", "px")
_PROPER_WORDS = (
    "Access",
    "Codex",
    "Microsoft",
    "No",
    "OK",
    "Server",
    "Visualizer",
    "Windows",
    "Yes",
)


class RepositoryWordingTests(unittest.TestCase):
    def test_every_text_in_texts_py_follows_the_wording_rules(self):
        self.assertEqual(wording.check(), [])

    def test_the_command_line_check_reports_success(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(wording.main([]), 0)
        self.assertIn(
            "Wording in presentation/texts.py and shared/texts.py follows the AGENTS.md rules.",
            output.getvalue(),
        )

    def test_a_table_of_text_rows_is_read_as_its_texts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "texts.py"
            path.write_text(
                'TABLE_ITEMS = (("Library", "MIT"), ("Other", "ISC"))\n'
                'SINGLE_LABEL = "Name"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                wording.load_texts(path),
                {
                    "TABLE_ITEMS": ("Library", "MIT", "Other", "ISC"),
                    "SINGLE_LABEL": ("Name",),
                },
            )

    def test_only_a_plain_assignment_is_loaded_as_a_text(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "texts.py"
            path.write_text(
                'import re\nA = B = "Wall"\nC: str = "Roof"\nA.b = "Slab"\n',
                encoding="utf-8",
            )
            self.assertEqual(wording.load_texts(path), {"A": ("Wall",)})

    def test_every_capitalization_exemption_names_an_existing_text_and_a_reason(self):
        texts = wording.load_texts()
        for name, reason in wording.CASE_EXEMPTIONS.items():
            self.assertIn(name, texts)
            self.assertTrue(reason.strip())


class SharedTextsWordingTests(unittest.TestCase):
    def test_the_shared_module_follows_the_wording_rules(self):
        self.assertEqual(wording.check_shared(), [])

    def test_shared_texts_are_checked_by_the_kind_in_their_name(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "texts.py"
            path.write_text(
                'SQL_MESSAGE_UNABLE_TO_CONNECT = "Unable to connect to the server"\n'
                'UOM_LABEL_SURFACE_AREA = "Surface area (top or bottom)"\n'
                'PAGE_LABEL_NO_PAGE = "Items Without Page"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                wording.check_shared(path),
                [
                    (
                        "SQL_MESSAGE_UNABLE_TO_CONNECT",
                        "Unable to connect to the server",
                        "term 'Unable to' (use 'failed to')",
                    ),
                    (
                        "SQL_MESSAGE_UNABLE_TO_CONNECT",
                        "Unable to connect to the server",
                        "message does not end with terminal punctuation or a placeholder",
                    ),
                ],
            )

    def test_a_missing_shared_module_has_no_problem(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(wording.check_shared(Path(folder) / "texts.py"), [])

    def test_four_words_make_a_sentence(self):
        self.assertTrue(wording.reads_as_sentence("The page is missing"))
        self.assertFalse(wording.reads_as_sentence("Page is missing"))

    def test_a_sentence_kept_as_a_label_needs_its_final_period(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "texts.py"
            path.write_text(
                'DTOS_LABEL_THE_ACTIVE_BID_IS_LOCKED = "The active bid is locked"\n'
                'LICENSE_LABEL_ANOTHER_OPERATION = "Another license operation is in progress"\n'
                'MONITOR_LABEL_NOT_INSTALLED = "Realtime Service Not Installed"\n'
                'MONITOR_LABEL_IS_NOT_INSTALLED = "Realtime Service Is Not Installed"\n'
                'SERVICE_LABEL_RELOAD_FAILED = "Database reload failed after saving condition"\n'
                'AI_LABEL_LEAK_CHECK_SKIPPED = "leak check skipped"\n'
                'EXPORTER_LABEL_WRITING_OST = "Writing OST"\n'
                'SERVICE_LOG_PAGE_WAS_RENAMED = "Page {page_uid} was renamed, but the reload failed"\n'
                'SERVICE_LABEL_FAILED_TO_RELOAD = "Failed to reload database file: {exc}"\n'
                'PROBE_LABEL_CONNECTED = "{location} is already connected with other credentials"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                wording.check_shared(path),
                [
                    (
                        "DTOS_LABEL_THE_ACTIVE_BID_IS_LOCKED",
                        "The active bid is locked",
                        "sentence without a final period",
                    ),
                    (
                        "LICENSE_LABEL_ANOTHER_OPERATION",
                        "Another license operation is in progress",
                        "sentence without a final period",
                    ),
                    (
                        "SERVICE_LABEL_RELOAD_FAILED",
                        "Database reload failed after saving condition",
                        "sentence without a final period",
                    ),
                ],
            )

    def test_log_texts_keep_their_wording_but_need_meaningful_placeholders(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "texts.py"
            path.write_text(
                "IMPORTER_LOG_SKIPPING = \"Skipping {skipped_count} takeoff(s); default '{default}'\"\n"
                'CONFIG_LOG_INVALID = "Invalid {value} in config; using the default"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                wording.check_shared(path),
                [
                    (
                        "CONFIG_LOG_INVALID",
                        "Invalid {value} in config; using the default",
                        "placeholder {value} has no meaningful name",
                    )
                ],
            )

    def test_presentation_texts_no_usage_reaches_take_their_kind_from_the_name(self):
        texts = {
            "OSP_EXPORTER_MESSAGE_FAILED_TO_CREATE_CAB_ARCHIVE": [
                "Failed to create CAB archive"
            ],
            "VIEW_TITLE_SET_SCALE": ["Set scale"],
            "VIEW_TOOLTIP_ZOOM_IN": ["Zoom in on the Drawing area"],
            "VIEW_LABEL_SHOWN": ["Shown"],
        }
        self.assertEqual(
            wording.check(texts, {}),
            [
                (
                    "OSP_EXPORTER_MESSAGE_FAILED_TO_CREATE_CAB_ARCHIVE",
                    "Failed to create CAB archive",
                    "message does not end with terminal punctuation or a placeholder",
                ),
                ("VIEW_TITLE_SET_SCALE", "Set scale", "title is not Title Case"),
                (
                    "VIEW_TOOLTIP_ZOOM_IN",
                    "Zoom in on the Drawing area",
                    "tooltip is neither sentence case nor Title Case",
                ),
            ],
        )

    def test_the_command_line_check_names_both_modules(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(wording.main([]), 0)
        self.assertIn("presentation/texts.py and shared/texts.py", output.getvalue())


class ReloadTermTests(unittest.TestCase):
    PROBLEM = "refresh for a database or bid reload (use reload)"

    def test_refresh_for_a_database_or_bid_reload_is_caught(self):
        for text in (
            "Failed to refresh database file: {exc}",
            "Imported, but the database could not be refreshed. Reopen it.",
            "A remote SQL change requires a controlled database refresh.",
            "The navigation database was unloaded, reopened, or refreshed again.",
            "The bid could not be refreshed.",
            "Refreshing the database",
            "The app refreshes the database.",
            "Refresh Database",
        ):
            with self.subTest(text=text):
                self.assertIn(self.PROBLEM, wording.mechanical_problems(text))

    def test_a_text_that_sends_people_to_the_log_is_caught(self):
        problem = "sends people to the log (say what they can do instead)"
        for text in (
            "Failed to create database. Check logs for details.",
            "Reload the bid before trying again. See the log for details.",
            "Check the log file for more information.",
        ):
            with self.subTest(text=text):
                self.assertIn(problem, wording.mechanical_problems(text))
        for text in (
            "The login failed.",
            "Open the catalog to see the logo.",
            (
                "Failed to create the database. Please try again; if the problem "
                "continues, contact support."
            ),
        ):
            with self.subTest(text=text):
                self.assertNotIn(problem, wording.mechanical_problems(text))

    def test_refresh_for_a_list_tree_view_or_projection_is_allowed(self):
        for text in (
            (
                "The condition was moved, but the conditions list could not be "
                "refreshed. Reopen the database to see the latest conditions."
            ),
            (
                "The bid was deleted, but the project tree could not be refreshed. "
                "Reopen the database to see the change."
            ),
            (
                'Successfully imported "{filename}", but the database view could not '
                "be refreshed."
            ),
            (
                "The deletion committed, but the local database projection could not "
                "be refreshed."
            ),
            "The areas were saved, but could not be refreshed. Reopen the bid.",
            "Refresh Bid List",
        ):
            with self.subTest(text=text):
                self.assertNotIn(self.PROBLEM, wording.mechanical_problems(text))


class ProgressStepTests(unittest.TestCase):
    def test_constants_in_progress_positions_are_progress_steps(self):
        source = textwrap.dedent(
            """
            on_progress(1, 2, STEP_A)
            progress(STEP_B)
            self._report_progress(callback, STEP_C)
            reporter.report(STEP_D)
            exporter.report(1, 2, STEP_H)
            _report(2, 4, STEP_E if ready else STEP_F)
            progress_callback(STEP_G)
            show_info(self, TITLE, MESSAGE)
            """
        )
        self.assertEqual(
            wording.progress_step_names([source]),
            {f"STEP_{letter}" for letter in "ABCDEFGH"},
        )

    def test_only_the_argument_at_its_place_is_a_progress_step(self):
        source = textwrap.dedent(
            """
            progress(STEP_A, 3)
            progress_callback(STEP_D, 4)
            report(1, 2, STEP_B, 4)
            reporter.report(STEP_C, 2)
            reporter.report()
            reporter.close(OTHER)
            other.report(OTHER)
            progress()
            """
        )
        self.assertEqual(
            wording.progress_step_names([source]),
            {"STEP_A", "STEP_B", "STEP_C", "STEP_D"},
        )

    def test_a_progress_step_is_judged_by_its_first_own_letter(self):
        for text, caught in (("{page_name} pages", False), (" {count}copying", True)):
            with self.subTest(text=text):
                found = wording.progress_step_problems({"STEP": (text,)}, {"STEP"})
                self.assertEqual(bool(found), caught)

    def test_a_progress_step_that_starts_lowercase_is_caught(self):
        texts = {
            "STEP_A": ("database file",),
            "STEP_B": ("Creating database",),
            "STEP_C": ("{file_name}",),
            "OTHER": ("lowercase label",),
        }
        self.assertEqual(
            wording.progress_step_problems(texts, {"STEP_A", "STEP_B", "STEP_C"}),
            [
                (
                    "STEP_A",
                    "database file",
                    (
                        "progress step starts with a lowercase letter "
                        "(use a sentence-case phrase such as 'Creating database')"
                    ),
                )
            ],
        )

    def test_the_repository_progress_steps_start_with_a_capital(self):
        self.assertEqual(wording.repository_progress_step_problems(), [])

    def test_the_name_a_progress_dialog_starts_with_is_a_progress_step(self):
        source = "ProgressDialog(PROGRESS_NAME, task, label_text=FRAME)\nProgressDialog(path, task)"
        self.assertEqual(wording.progress_step_names([source]), {"PROGRESS_NAME"})

    def test_a_progress_frame_must_show_the_step_after_its_operation(self):
        texts = {
            "PROGRESS_DIALOG_LABEL_EXPORTING": ("Exporting: <b>{name}</b>...",),
            "PROGRESS_DIALOG_LABEL_OPENING_SQL_DATABASE": (
                "Opening SQL database: <b>{name}</b>...",
            ),
            "PROGRESS_DIALOG_LABEL_PROCESSING": ("Processing <b>{name}</b>...",),
            "PROGRESS_DIALOG_LABEL_SETUP": ("database setup: <b>{name}</b>...",),
            "PROGRESS_DIALOG_TITLE_WORKING": ("Working...",),
        }
        self.assertEqual(
            [name for name, _value, _problem in wording.progress_frame_problems(texts)],
            ["PROGRESS_DIALOG_LABEL_PROCESSING", "PROGRESS_DIALOG_LABEL_SETUP"],
        )

    def test_the_repository_progress_frames_follow_the_frame_rule(self):
        texts = {
            **wording.load_texts(wording.SHARED_TEXTS),
            **wording.load_texts(wording.TEXTS),
        }
        self.assertEqual(wording.progress_frame_problems(texts), [])


class MechanicalRuleTests(unittest.TestCase):
    def test_each_mechanical_violation_is_caught(self):
        cases = {
            "British spelling": (
                "Use metres.",
                "British spelling 'metres' (use 'meters')",
            ),
            "hyphenated British form": (
                "Pre-defined scale",
                "British spelling 'Pre-defined' (use 'predefined')",
            ),
            "leading space": (" Saved.", "leading or trailing space"),
            "trailing space": ("Saved. ", "leading or trailing space"),
            "double space": ("Saved.  Reopen it.", "double space"),
            "ellipsis character": (
                "Loading…",
                "ellipsis character instead of three periods",
            ),
            "en dash": ("Cut north\u2013south", "en or em dash instead of a hyphen"),
            "em dash": ("Saved—reopen it.", "en or em dash instead of a hyphen"),
            "HTML dash entity": (
                "Cut north&ndash;south",
                "en or em dash instead of a hyphen",
            ),
            "curly quote": ("Layer “{name}”", "curly quote"),
            "single-quoted placeholder": (
                "Imported '{filename}'.",
                "single quotes around a placeholder",
            ),
            "repeated word": ("Delete the the layer.", "repeated word 'the the'"),
            "space before question mark": (
                'Delete "{name}" ?',
                "space before punctuation",
            ),
            "space before period": ("Saved .", "space before punctuation"),
            "space before a colon and a value": (
                "Reason : {reason}",
                "space before punctuation",
            ),
            "space before a colon and a number": (
                "Pages : 12",
                "space before punctuation",
            ),
            "space only before a scale colon": (
                "Scale 1 :100",
                "space before punctuation",
            ),
            "space before the period of a sentence end": (
                "Saved .Reopen the bid.",
                "space before punctuation",
            ),
            "space before a period and a long word": (
                "Saved .reopened",
                "space before punctuation",
            ),
            "unit without space": ("{width}px", "no space before unit"),
            "number unit without space": ("12pt", "no space before unit"),
            "inches without space": ("Slab {thickness:g}in", "no space before unit"),
            "feet without space": ("Mast 20ft", "no space before unit"),
            "millimeters without space": ("{width}mm wide", "no space before unit"),
            "plural in parentheses": (
                "Exported {n} page(s).",
                "(s) instead of separate singular and plural strings",
            ),
            "unbalanced braces": (
                "Layer {name already exists.",
                "unbalanced placeholder braces",
            ),
            "positional placeholder": (
                "Layer {} already exists.",
                "placeholder {} is not a name",
            ),
            "numbered placeholder": (
                "Layer {0} already exists.",
                "placeholder {0} is not a name",
            ),
            "two-word hotlink": ("Hot Link History", "term 'Hot Link' (use 'hotlink')"),
            "plural two-word hotlink": (
                "Open Hot Links in:",
                "term 'Hot Links' (use 'hotlinks')",
            ),
            "unable to": (
                "Unable to activate license.",
                "term 'Unable to' (use 'failed to')",
            ),
            "error creating": (
                "Error creating PDF export: {error}",
                "term 'Error creating' (use 'failed to create')",
            ),
            "canceled": ("Import Canceled", "term 'Canceled' (use 'cancelled')"),
            "refresh the database": (
                "Refresh the database before retrying.",
                "term 'Refresh the database' (use 'reload the database')",
            ),
            "refresh the bid": (
                "Refresh the bid and try again.",
                "term 'Refresh the bid' (use 'reload the bid')",
            ),
            "refresh required": (
                "SQL: REFRESH REQUIRED",
                "term 'REFRESH REQUIRED' (use 'reload required')",
            ),
            "single-quoted phrase": (
                "Move this bid to 'Deleted Bids'?",
                "single-quoted phrase (use double quotes, or none for a named place)",
            ),
            "generated placeholder": (
                "{value} could not be undone.",
                "placeholder {value} has no meaningful name",
            ),
            "numbered placeholder name": (
                "{label} and {label_2}",
                "placeholder {label_2} has no meaningful name",
            ),
            "single-letter placeholder": (
                "Move {n} bids?",
                "placeholder {n} has no meaningful name",
            ),
            "sentences joined without a space": (
                "SQL writes must run through a mutation transaction.The bid is locked.",
                "no space after punctuation",
            ),
            "question joined to the next sentence": (
                "Delete it?It cannot be undone.",
                "no space after punctuation",
            ),
            "comma without a space": (
                "The page,the layer and the bid were saved.",
                "no space after punctuation",
            ),
            "semicolon without a space": (
                "The bid is locked;try again later.",
                "no space after punctuation",
            ),
            "colon without a space": (
                "Reason:the database is read-only.",
                "no space after punctuation",
            ),
            "period without a space after an input example": (
                "Use host,port for the server.Then connect.",
                "no space after punctuation",
            ),
            "comma without a space in a longer input example": (
                "Type myhost,ports here.",
                "no space after punctuation",
            ),
            "placeholder named text": (
                "{text} done",
                "placeholder {text} has no meaningful name",
            ),
            "placeholder named arg": (
                "{arg} done",
                "placeholder {arg} has no meaningful name",
            ),
        }
        for label, (text, problem) in cases.items():
            with self.subTest(label):
                self.assertIn(problem, wording.mechanical_problems(text))

    def test_texts_that_follow_the_rules_have_no_mechanical_problem(self):
        for text in (
            "Loading...",
            "Cut north-south",
            'Layer "{layer_name}" was not found.',
            "{width} px",
            "AaBbYyZz\n{family}, {style_name}, {point_size} pt",
            "e.g. 3.2 m",
            "Successfully exported {page_count} pages to {filename}",
            "Display Size must be between 10% and 500%.",
            "Connect to SQL Server - Database Creator",
            "Cut the 3D view across the plan's north-south axis.",
            "The import was cancelled.",
            "The conditions list could not be refreshed.",
            "{action_label} could not be undone.\n\n{reason}",
            "To .csv File",
            "To .{file_format} File",
            "Scale 1 : 100",
            "The tag [{tag_name} ...] is not known.",
            "Set the page scale to {sf1:g} : {sf2:g}.",
            "PDF Files (*.pdf);;All Files (*.*)",
            "Slab {thickness:g} in",
            "This database cannot create bids because Settings.NextBidNo is missing.",
            "The scale is 1.5 at 10:30 on C:\\Data.",
            "Open http://localhost:8080 to view it.",
            "Values such as 1,000 or 2,5 are read as numbers.",
            "{hour}:{minute:02d} PM",
            "{bid_count},{page_count}",
            "layer{layer_count}.Next",
            "host,port here",
            "Type host,port.",
            "Ask xhot link hot linkx now",
        ):
            with self.subTest(text):
                self.assertEqual(wording.mechanical_problems(text), [])


class CapitalizationRuleTests(unittest.TestCase):
    def test_title_kinds_require_title_case(self):
        for kind in sorted(wording.TITLE_KINDS):
            with self.subTest(kind):
                self.assertEqual(
                    wording.case_problems(kind, "Select image files"),
                    [f"{kind} is not Title Case"],
                )
                self.assertEqual(
                    wording.case_problems(kind, "Create a Database for Me"), []
                )
                self.assertEqual(wording.case_problems(kind, 'Delete "{name}"?'), [])
                self.assertEqual(wording.case_problems(kind, "{width} px"), [])

    def test_sentence_kinds_require_sentence_case(self):
        # Tooltips also accept Title Case: test_a_tooltip_may_be_sentence_case_or_title_case.
        for kind in sorted(wording.SENTENCE_KINDS - {"tooltip"}):
            with self.subTest(kind):
                self.assertEqual(
                    wording.case_problems(kind, "Detach 3D View"),
                    [f"{kind} is not sentence case"],
                )
                self.assertEqual(
                    wording.case_problems(kind, "show the crane"),
                    [f"{kind} is not sentence case"],
                )
                for text in (
                    "Detach 3D view",
                    "Draw object edges in the 3D view and in HTML exports.",
                    "Clear this to validate the certificate. Keep encryption enabled.",
                    "The crane is visual only; the footing counts as usual.",
                    "{label} was not found:\n{path}",
                    "Allow adding new page from Takeoff tab",
                ):
                    self.assertEqual(wording.case_problems(kind, text), [], text)

    def test_messages_start_with_a_capital_and_end_with_terminal_punctuation(self):
        self.assertEqual(
            wording.case_problems("message", "the layer was saved."),
            ["message does not start with a capital letter"],
        )
        self.assertEqual(
            wording.case_problems("message", "This cannot be undone"),
            ["message does not end with terminal punctuation or a placeholder"],
        )
        for text in (
            "Saved.",
            "Turn this option on?",
            "Failed to add page. {db_locked_hint}",
        ):
            self.assertEqual(wording.case_problems("message", text), [])

    def test_running_text_keeps_domain_nouns_lowercase(self):
        for kind in sorted(wording.RUNNING_TEXT_KINDS):
            with self.subTest(kind):
                self.assertEqual(
                    wording.case_problems(kind, "Refresh the Bid and verify its Page."),
                    [
                        "capitalized 'Bid' in running text",
                        "capitalized 'Page' in running text",
                    ],
                )
                self.assertEqual(
                    wording.case_problems(
                        kind, "Are you sure you want to Delete this condition?"
                    ),
                    ["capitalized 'Delete' in running text"],
                )
                self.assertEqual(
                    wording.case_problems(
                        kind, "Failed to move bids to Deleted Bids. Pages stay."
                    ),
                    [],
                )
        self.assertEqual(wording.case_problems("item", "New Folder"), [])

    def test_unknown_kind_texts_are_checked_for_domain_nouns_only_when_they_read_as_sentences(
        self,
    ):
        texts = {
            "SENTENCE": ("Deleting a Condition removes its takeoff.",),
            "NAME": ("New Folder",),
            "TITLED": ("Delete the Bid Area now",),
        }
        kinds = {"TITLED": {"title", "label"}}
        self.assertEqual(
            wording.check(texts, kinds),
            [
                (
                    "SENTENCE",
                    "Deleting a Condition removes its takeoff.",
                    "capitalized 'Condition' in running text",
                )
            ],
        )

    def test_field_labels_end_with_a_colon_in_sentence_case(self):
        self.assertEqual(
            wording.case_problems("field_label", "License key"),
            ["field label does not end with a colon"],
        )
        self.assertEqual(
            wording.case_problems("field_label", "Project Name:"),
            ["label ending with a colon is not sentence case"],
        )
        self.assertEqual(wording.case_problems("field_label", "SQL Server:"), [])
        self.assertEqual(
            wording.label_problems("Bid Date:"),
            ["label ending with a colon is not sentence case"],
        )
        self.assertEqual(wording.label_problems("Emp. No.:"), [])
        self.assertEqual(wording.label_problems("Wall Area\nFloor Area:"), [])

    def test_number_abbreviations_keep_their_period(self):
        self.assertEqual(
            wording.label_problems("Sheet No"), ["No without its period (use No.)"]
        )
        for text in ("Sheet No.", "Job No.:", "No, Later", "No."):
            self.assertEqual(wording.label_problems(text), [], text)

    def test_punctuation_names_and_tags_decide_which_word_starts_a_phrase(self):
        for rule, text, expected in (
            (wording.is_sentence_case, "Result: Wall area", True),
            (wording.is_sentence_case, "Result; Wall area", False),
            (wording.is_sentence_case, "Named View area", True),
            (wording.is_sentence_case, "Open Level2 floor", False),
            (wording.is_title_case, "Wall<b>area</b>", False),
            (wording.is_title_case, "Wall Area\nsecond line", True),
            (wording.is_title_case, "Export .csv File", True),
        ):
            with self.subTest(text=text):
                self.assertEqual(rule(text), expected)

    def test_three_capitalized_words_are_shouting_except_in_status_texts(self):
        self.assertEqual(
            wording.name_problems("MESSAGE", "Done.\n\nTHIS CANNOT BE UNDONE!"),
            ["three or more words in capitals"],
        )
        self.assertEqual(
            wording.name_problems("PANEL_STATUS_SQL", "SQL: SIGN IN REQUIRED"), []
        )
        self.assertEqual(
            wording.name_problems("MESSAGE", "Export OST and OSP files."), []
        )

    def test_a_command_shown_with_and_without_an_ellipsis_is_reported(self):
        texts = {
            "MENU_SELECT": ("Select Overlay Image",),
            "CONTEXT_SELECT": ("Select Overlay Image...",),
            "DIALOG_TITLE": ("Change Font",),
            "BUTTON_CHANGE": ("Change Font...",),
        }
        kinds = {
            "MENU_SELECT": {"action"},
            "CONTEXT_SELECT": {"action"},
            "DIALOG_TITLE": {"title"},
            "BUTTON_CHANGE": {"button"},
        }
        self.assertEqual(
            wording.ellipsis_problems(texts, kinds),
            [
                (
                    "MENU_SELECT",
                    "Select Overlay Image",
                    "command also appears with ... (use one form)",
                )
            ],
        )

    def test_html_viewer_buttons_use_title_case(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            page = Path(folder) / "viewer.html"
            page.write_text(
                '<button type="button">Reset view</button>\n'
                '<button type="button">Show All</button>\n'
                '<button type="button"><span>icon</span></button>\n'
                'resetButton.textContent = usePlan ? "Fit page" : "Reset View";\n',
                encoding="utf-8",
            )
            self.assertEqual(
                wording.viewer_button_problems(page),
                [
                    (
                        "viewer.html",
                        "Reset view",
                        "HTML viewer button is not Title Case",
                    ),
                    ("viewer.html", "Fit page", "HTML viewer button is not Title Case"),
                ],
            )
        self.assertEqual(wording.viewer_button_problems(), [])

    def test_labels_and_other_kinds_are_not_checked_for_capitalization(self):
        self.assertEqual(
            wording.case_problems("label", "Takeoff in Increments of:"), []
        )
        self.assertEqual(wording.case_problems("placeholder", "localhost, server"), [])


class UsageKindTests(unittest.TestCase):
    def scan(self, source):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            texts = root / "texts.py"
            texts.write_text("SKIPPED = QLabel(INSIDE_TEXTS)\n", encoding="utf-8")
            (root / "module.py").write_text(textwrap.dedent(source), encoding="utf-8")
            return wording.usage_kinds(root, texts)

    def test_the_users_of_an_item_are_words_inside_the_message(self):
        kinds = self.scan(
            """
            confirm_multi_delete(self, TITLE, ITEMS, USED, used_by=USERS)
            """
        )
        self.assertEqual(kinds["USERS"], {"item"})
        self.assertEqual(kinds["TITLE"], {"title"})

    def test_the_kind_comes_from_the_call_that_shows_the_constant(self):
        kinds = self.scan(
            """
            button.setToolTip(TIP)
            QtWidgets.QCheckBox(CHECK, self)
            show_warning(self, TITLE, MESSAGE.format(name=name))
            QtWidgets.QPushButton(BUTTON)
            menu.addAction(ACTION)
            ViewWindow(window_title=WINDOW)
            pick_color(dialog_title=COLOR_TITLE)
            open_page(title=PAGE_TITLE)
            tree.setHeaderLabels([HEADER_A, HEADER_B])
            """
        )
        self.assertEqual(kinds["TIP"], {"tooltip"})
        self.assertEqual(kinds["CHECK"], {"option"})
        self.assertEqual(kinds["TITLE"], {"title"})
        self.assertEqual(kinds["MESSAGE"], {"message"})
        self.assertEqual(kinds["BUTTON"], {"button"})
        self.assertEqual(kinds["ACTION"], {"action"})
        self.assertEqual(kinds["WINDOW"], {"title"})
        self.assertEqual(kinds["COLOR_TITLE"], {"title"})
        self.assertEqual(kinds["PAGE_TITLE"], {"title"})
        self.assertEqual(kinds["HEADER_A"], {"header"})
        self.assertNotIn("INSIDE_TEXTS", kinds)

    def test_a_menu_table_gives_its_texts_a_kind(self):
        kinds = self.scan(
            """
            FILE = [("cmd", OPEN), ("cascade", RECENT, 1), ("other", KEEP), ("cmd",)]
            MENUS = {FILE_MENU: [("cmd", "x")], "plain": [("cmd", "y")]}
            OTHER = {NO_MENU: [1], NONE_EITHER: 2}
            """
        )
        self.assertEqual(
            kinds, {"OPEN": {"action"}, "RECENT": {"menu"}, "FILE_MENU": {"menu"}}
        )

    def test_a_text_is_followed_to_the_place_that_shows_it(self):
        cases = {
            "joined to a value": ("QPushButton(NAME + tail)", {"button"}),
            "names that use each other": (
                """
                def build():
                    one = two or NAME
                    two = one
                    QPushButton(one)
                """,
                {"button"},
            ),
            "another method than format": ("QPushButton(NAME.lower())", set()),
            "conditions to delete": (
                "confirm_delete_conditions(parent, NAME)",
                {"item"},
            ),
            "parameter that is cleaned first": (
                """
                def show(text):
                    text = clean(text)
                    box.setToolTip(text)
                show(NAME)
                """,
                {"tooltip"},
            ),
            "chain of helpers": (
                """
                def third(text):
                    second(text)
                def second(text):
                    first(text)
                def first(text):
                    box.setToolTip(text)
                third(NAME)
                """,
                {"tooltip"},
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.scan(source).get("NAME", set()), expected)

    def test_a_constant_shown_as_two_kinds_is_not_checked_for_capitalization(self):
        mixed = "Zoom in on the Drawing area"
        texts = {"SHARED": (mixed,), "TIP": (mixed,)}
        kinds = {"SHARED": {"tooltip", "title"}, "TIP": {"tooltip"}}
        self.assertEqual(
            wording.check(texts, kinds),
            [("TIP", mixed, "tooltip is neither sentence case nor Title Case")],
        )

    def test_a_tooltip_may_be_sentence_case_or_title_case(self):
        texts = {
            "SENTENCE": ("Remove the overlay image from the page",),
            "TITLE": ("Remove Overlay",),
            "TITLE_WITH_A_DOMAIN_NOUN": ("Select the Page Overlay",),
            "MIXED": ("Zoom in on the Drawing area",),
            "LOWERCASE": ("show the crane",),
        }
        kinds = {name: {"tooltip"} for name in texts}
        self.assertEqual(
            wording.check(texts, kinds),
            [
                (
                    "MIXED",
                    "Zoom in on the Drawing area",
                    "tooltip is neither sentence case nor Title Case",
                ),
                (
                    "LOWERCASE",
                    "show the crane",
                    "tooltip is neither sentence case nor Title Case",
                ),
            ],
        )

    def test_the_command_line_check_fails_and_names_the_text(self):
        with patch.object(
            wording,
            "check",
            return_value=[
                ("NAME", "Loading…", "ellipsis character instead of three periods")
            ],
        ):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(wording.main([]), 1)
        self.assertIn(
            "NAME: ellipsis character instead of three periods: 'Loading…'",
            output.getvalue(),
        )

    def test_an_item_argument_is_known_by_its_place_or_its_name(self):
        kinds = self.scan(
            """
            confirm_multi_delete(self, TITLE, ITEMS, USED, EXTRA)
            confirm_multi_delete(self, TITLE, items, used, more=NAMED)
            confirm_multi_delete(self, TITLE, items, used_by=USERS, used_uids=used)
            """
        )
        self.assertEqual(kinds["ITEMS"], {"item"})
        self.assertEqual(kinds["USED"], {"item"})
        self.assertEqual(kinds["USERS"], {"item"})
        self.assertEqual(kinds["EXTRA"], {"message"})
        self.assertEqual(kinds["NAMED"], {"message"})

    def test_a_text_given_to_the_constructor_of_the_base_class_has_its_kind(self):
        kinds = self.scan(
            """
            class Tip:
                def __init__(self, parent, text):
                    button.setToolTip(text)
            class Shown(Tip):
                def __init__(self, parent):
                    super().__init__(parent, TIP)
            class Edges(QtWidgets.QCheckBox):
                def __init__(self, parent):
                    super().__init__(CHECK, parent)
            """
        )
        self.assertEqual(kinds["TIP"], {"tooltip"})
        self.assertEqual(kinds["CHECK"], {"option"})

    def test_a_text_passed_on_by_a_forwarding_base_class_has_its_kind(self):
        found = self.scan(
            """
            class Notice:
                def __init__(self, parent, text):
                    label.setToolTip(text)
            class Forwarding(Notice):
                def __init__(self, title, *args):
                    super().__init__(*args)
                    self.setWindowTitle(title)
            class Shown(Forwarding):
                def __init__(self, parent):
                    super().__init__(HEAD, HINT)
            """
        )
        self.assertEqual(found["HINT"], {"tooltip"})
        self.assertIn("title", found["HEAD"])

    def test_a_dialog_and_a_result_give_their_texts_a_kind(self):
        kinds = self.scan(
            """
            QMessageBox.question(self, BOX_TITLE, BOX_MESSAGE)
            other.question(self, OTHER, OTHER)
            QMessageBox.addNote(self, NOTE, NOTE)
            QFileDialog.getOpenFileName(self, FILE_TITLE, FOLDER)
            ValidationResult(RESULT)
            DatabaseCatalogError(ERROR)
            """
        )
        self.assertEqual(kinds["BOX_TITLE"], {"title"})
        self.assertEqual(kinds["BOX_MESSAGE"], {"message"})
        self.assertEqual(kinds["FILE_TITLE"], {"title"})
        self.assertEqual(kinds["RESULT"], {"message"})
        self.assertEqual(kinds["ERROR"], {"message"})
        self.assertFalse({"OTHER", "NOTE", "FOLDER"} & set(kinds))

    def test_helpers_of_one_name_give_each_text_its_own_kind(self):
        first = """
            class First:
                def _show(self, uid, heading):
                    self.setWindowTitle(heading)
                def run(self):
                    self._show(1, HEADING)
            """
        second = """
            class Second:
                def _show(self, current, total, tip):
                    button.setToolTip(tip)
                def run(self):
                    self._show(1, 2, TIP)
            """
        for source in (first + second, second + first):
            with self.subTest(source=source[:32]):
                kinds = self.scan(source)
                self.assertEqual(kinds["HEADING"], {"title"})
                self.assertEqual(kinds["TIP"], {"tooltip"})


class CheckPartsTests(unittest.TestCase):
    """Every part of the check reaches the result, with every name of its tables."""

    def problems(self, name, *values, kinds=None):
        found = wording.check({name: values}, {name: kinds or set()})
        return [problem for _name, _value, problem in found]

    def outcome(self, returns):
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            for name, value in returns.items():
                stack.enter_context(patch.object(wording, name, return_value=value))
            stack.enter_context(contextlib.redirect_stdout(output))
            return wording.main([]), output.getvalue()

    def test_a_text_without_a_kind_follows_the_label_rules(self):
        self.assertIn(
            "label ending with a colon is not sentence case",
            self.problems("PLAIN", "Wall Name:"),
        )
        self.assertIn(
            "No without its period (use No.)", self.problems("PLAIN", "Page No missing")
        )

    def test_a_label_and_a_header_follow_the_label_rules(self):
        for kind in ("label", "header"):
            with self.subTest(kind=kind):
                self.assertIn(
                    "No without its period (use No.)",
                    self.problems("PLAIN", "Page No missing", kinds={kind}),
                )

    def test_each_kind_of_text_has_its_case_rule(self):
        for kind in ("title", "button", "action", "menu", "tab", "group", "header"):
            with self.subTest(kind=kind):
                self.assertIn(
                    f"{kind} is not Title Case",
                    self.problems("PLAIN", "Open the page", kinds={kind}),
                )
        self.assertIn(
            "option is not sentence case",
            self.problems("PLAIN", "Show The Wall", kinds={"option"}),
        )
        self.assertIn(
            "tooltip is neither sentence case nor Title Case",
            self.problems("PLAIN", "Show the Wall now", kinds={"tooltip"}),
        )
        for kind in ("tooltip", "option", "message"):
            with self.subTest(running=kind):
                self.assertIn(
                    "capitalized 'Page' in running text",
                    self.problems("PLAIN", "Open the Page now.", kinds={kind}),
                )
        for kind in ("action", "button", "menu"):
            with self.subTest(command=kind):
                self.assertTrue(
                    wording.ellipsis_problems(
                        {"A": ("Open",), "B": ("Open...",)}, {"A": {kind}, "B": {kind}}
                    )
                )

    def test_a_text_outside_the_rules_of_its_kind_has_no_problem(self):
        exempt = "OPTIONS_LABEL_HTML_ELEVATION_CALLOUT_COLOR"
        for name, text, kinds in (
            (exempt, "The color of a Bid", {"label", "option"}),
            ("PLAIN", "{bid_name} of Bid here", None),
            ("PLAIN", "Choose a Wall No", {"button"}),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.problems(name, text, kinds=kinds), [])

    def test_a_running_text_starts_at_four_words(self):
        problem = "capitalized 'Page' in running text"
        self.assertIn(problem, self.problems("PLAIN", "Open the Page now"))
        self.assertNotIn(problem, self.problems("PLAIN", "Open the Page"))

    def test_each_verb_makes_a_sentence(self):
        for verb in (
            "is",
            "are",
            "was",
            "were",
            "could",
            "cannot",
            "can",
            "has",
            "have",
            "had",
            "must",
            "will",
            "would",
            "does",
            "did",
            "should",
            "may",
            "might",
            "failed",
        ):
            with self.subTest(verb=verb):
                self.assertTrue(wording.reads_as_sentence(f"The page {verb} here"))

    def test_every_form_of_a_log_text_is_checked(self):
        first = self.problems("A_LOG_X", "The path  is wrong")
        self.assertTrue(first)
        self.assertEqual(
            self.problems("A_LOG_X", "Fine text", "The path  is wrong"), first
        )

    def test_each_rule_for_a_log_text_is_checked(self):
        for text, problem in (
            ("Bad {value} here", "placeholder {value} has no meaningful name"),
            ("Bad {name here", "unbalanced placeholder braces"),
            ("Bad name ", "leading or trailing space"),
            ("Bad  name", "double space"),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.problems("A_LOG_X", text), [problem])

    def test_a_title_starts_with_a_capital_even_on_a_small_word(self):
        self.assertFalse(wording.is_title_case("the Page"))
        self.assertTrue(wording.is_title_case("The Page"))
        self.assertFalse(wording.is_title_case("Page Done. the Wall"))

    def test_the_command_pairs_are_part_of_the_check(self):
        texts = {"A": ("Open",), "B": ("Open...",)}
        found = wording.check(texts, {"A": {"action"}, "B": {"action"}})
        self.assertEqual([name for name, *_rest in found], ["A"])

    def test_each_part_fails_the_command_line_check(self):
        parts = (
            "check",
            "viewer_button_problems",
            "check_shared",
            "repository_progress_step_problems",
        )
        clean = {part: [] for part in parts}
        self.assertEqual(self.outcome(clean)[0], 0)
        for part in parts:
            with self.subTest(part=part):
                status, output = self.outcome(
                    {**clean, part: [("NAME", "text", "planted")]}
                )
                self.assertEqual(status, 1)
                self.assertIn("NAME: planted: 'text'", output)

    def test_the_progress_scan_reads_the_files(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write_files(
                repo,
                {
                    "ost_visualizer/application/a.py": "progress(STEP)\n",
                    "ost_visualizer/shared/texts.py": "progress(OTHER)\n",
                    "outside.py": "progress(OTHER)\n",
                },
            )
            texts = {"STEP": ("loading",), "OTHER": ("saving",)}
            with patch.object(wording, "load_texts", return_value=texts):
                found = wording.repository_progress_step_problems(repo)
        self.assertEqual(
            [(name, text) for name, text, _why in found], [("STEP", "loading")]
        )

    def test_each_table_keeps_its_names(self):
        for word in _BRITISH_SPELLINGS:
            with self.subTest(word=word):
                problems = wording.mechanical_problems(f"The {word} here.")
                self.assertTrue(any("British" in problem for problem in problems))
        for noun in _DOMAIN_NOUNS:
            with self.subTest(noun=noun):
                self.assertTrue(wording.domain_noun_problems(f"The {noun} is here."))
        for word in _SMALL_WORDS + _UNITS:
            with self.subTest(word=word):
                self.assertTrue(wording.is_title_case(f"Wall {word} Area"))
        for word in _PROPER_WORDS:
            with self.subTest(word=word):
                self.assertTrue(wording.is_sentence_case(f"Open {word} now"))
        self.assertEqual(wording.INPUT_SYNTAX_TOKENS, {"host,port"})
        self.assertEqual(wording.SINK_KIND, _SINK_KINDS)
        self.assertEqual(wording.name_kinds("A_STATUS_B"), {"status"})

    def test_a_finding_ends_the_script_with_a_failure(self):
        viewer = wording.VIEWER_TEMPLATE.relative_to(wording.REPO_ROOT).as_posix()
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write_files(
                repo,
                {
                    "ost_visualizer/presentation/texts.py": (
                        'A_MESSAGE_B = "The colour is grey."\n'
                    ),
                    "ost_visualizer/shared/texts.py": "",
                    viewer: "",
                },
            )
            self.assertEqual(script_exit_code(repo, "check_text_wording"), 1)


if __name__ == "__main__":
    unittest.main()
