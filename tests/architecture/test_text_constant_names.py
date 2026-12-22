"""The name of a text constant says who owns the text and what it says.

A name is OWNER_KIND_WORDS (older sections: OWNER_WORDS_KIND). AGENTS.md has the
rule; this module checks the part a program can decide."""

import ast
import re
import unittest
from collections import defaultdict
from functools import cache

from tests.paths import REPO_ROOT

PACKAGE = REPO_ROOT / "ost_visualizer"
TEXTS_MODULES = (PACKAGE / "presentation" / "texts.py", PACKAGE / "shared" / "texts.py")
LONGEST_NAME = 88
KINDS = frozenset(
    [
        "ACCESSIBLE",
        "ACTION",
        "BUTTON",
        "CHECKS",
        "CHOICE",
        "ERROR",
        "FILTER",
        "GROUP",
        "HEADER",
        "HINT",
        "ITEM",
        "ITEMS",
        "LABEL",
        "LABELS",
        "LOG",
        "MENU",
        "MESSAGE",
        "NAME",
        "OPTION",
        "PLACEHOLDER",
        "STATUS",
        "STEP",
        "SUMMARY",
        "TAB",
        "TEXT",
        "TITLE",
        "TOOLTIP",
        "WARNING",
    ]
)
SENTENCE_KIND = re.compile(r"_(?:MESSAGE|LOG)_")
FEATURES = {
    "ACCESS_DATABASE_CREATOR": "database_creator.py for Access",
    "ACTION": "toolbar and menu commands shared by several builders",
    "ANNOTATION_TOOLBAR": "toolbar name",
    "ANNOTATION_VIEW_WINDOW": "command that opens the window",
    "ANNOTATION_WINDOW": "window title",
    "COLLABORATION_STORE": "lock holder sentences built by collaboration_dtos.py",
    "COMPONENTS_WINDOW": "components/annotation_view/window.py",
    "CONDITIONS_PANEL": "sidebar name",
    "COVER_SHEET_COMPONENTS": "dialogs/cover_sheet/components.py",
    "COVER_SHEET_DIALOG": "dialogs/cover_sheet/dialog.py",
    "DATABASE_MAINTENANCE_SERVICE": "its failure sentences live in a helper",
    "DETACH_3D_VIEW": "3D view command",
    "LAYERS_PANEL": "sidebar name",
    "MAIN_TOOLBAR": "toolbar name",
    "MAIN_WINDOW": "window title",
    "MENU_BUILDER": "the theme entries come from palette_themes.py",
    "MESSAGEBOX": "sentence the dialogs pass to utils/messagebox.py",
    "NAMED_VIEWS": "toolbar control",
    "NAVIGATION_TOOLBAR": "toolbar name",
    "NOTES": "condition notes tags",
    "OPTIONS": "Options dialog",
    "OPTIONS_DIALOG": "dialogs/options/dialog.py",
    "OST_IMPORTER": "error built by infrastructure/errors.py",
    "OVERLAY_TOOLBAR": "toolbar name",
    "PAGE_OPERATIONS": "error raised by legend_position.py for page_operations.py",
    "PAN_PANEL": "sidebar name",
    "PLAN_TILES": "native_plan_tiles.py",
    "PLAN_VIEW_ALIGN": "overlay_align_mode.py and its actions",
    "PLAN_VIEW_VIEW": "components/plan_view/view.py",
    "PROGRESS_DIALOG": "one frame per operation family",
    "PROJECT_WRITE_SERVICE": "errors built by application/errors.py",
    "SCALE": "toolbar control",
    "SECTION_CUT": "section_cut_controls.py",
    "SETTINGS_TOOLBAR": "toolbar name",
    "SHORTCUTS": "keyboard shortcut list",
    "SHOW": "toolbar menu",
    "SQL_COLLABORATION_COORDINATOR": "change kinds from waiting_sql_change_keeper.py",
    "SQL_ERRORS": "infrastructure/sql/errors.py",
    "TAKEOFF_TOOLS_TOOLBAR": "toolbar name",
    "TOOLS_TOOLBAR": "toolbar name",
    "UTILS_DIALOG": "dialogs/utils/dialog.py",
    "VIEW": "3D view window label",
    "VIEW_TOOLBAR": "toolbar name",
    "VIEWER_2D": "view switch",
    "VIEWER_3D": "view switch",
    "WORKSPACE_STATE": "workspace_state_aggregate.py",
    "WRITER": "lock holder sentences built by collaboration_dtos.py",
    "ZOOM_TOOLBAR": "toolbar name",
}
TRUE_ENDINGS = (
    ("FILE",),
    ("LENGTH", "IGNORED"),
    ("LENGTH", "USING", "THE", "DEFAULT"),
    ("NO", "LOCATION"),
    ("USING", "THE", "DEFAULT"),
    ("IGNORED",),
)
OUTCOMES = frozenset(["IGNORED", "USING"])
NEGATIONS = frozenset(["CANNOT", "NEVER", "NO", "NOT"])
ROLE_NAMES = {
    "ABOUT_DIALOG_ITEMS_HIGHLIGHTS": "a list of sentences",
    "ABOUT_DIALOG_ITEMS_THIRD_PARTY_LIBRARIES": "a list of names",
    "ABOUT_DIALOG_LABEL_COPYRIGHT": "the text has the copyright sign",
    "ABOUT_DIALOG_LABEL_CREATOR": "a person's name",
    "ABOUT_DIALOG_LABEL_DESCRIPTION": "what the program is",
    "ABOUT_DIALOG_LABEL_MODEL_CREDIT": "placeholders and a license",
    "ACTION_PLACE_TOOLTIP": "the Place command shows Takeoff",
    "AI_TAKEOFF_BRIDGE_MESSAGE_SESSION_CREDENTIAL_REJECTED": (
        "ruff S105 reads a name with the word of the text as a secret"
    ),
    "COVER_SHEET_DIALOG_ITEM_PAGE_SIZE": "only placeholders and a unit",
    "COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_INCHES": "only placeholders and a unit",
    "COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_METRIC": "only placeholders",
    "COVER_SHEET_DIALOG_TOOLTIP_CANNOT_BE_ACCESSED": "only placeholders",
    "DOCK_HOST_TOOLTIP_ATTACH": "the opposite of Detach; the text says Dock",
    "EDIT_CONDITION_DIALOG_TOOLTIP_DROP_RUN": "help of the Drop Run field",
    "HOVER_TEXT_LABEL_ELEVATION_RANGE": "only placeholders",
    "MAIN_WINDOW_TITLE": "the name of the program",
    "NOTES_TAGS_MESSAGE_IS_MISSING_ITS_CLOSING_BRACKET": "the text has the sign",
    "NOTES_TAGS_MESSAGE_NOT_A_CHOICE_IGNORED": "the choices are a placeholder",
    "NOTES_TAGS_MESSAGE_NOT_A_CHOICE_USING_THE_DEFAULT": (
        "the choices are a placeholder"
    ),
    "NOTES_TAGS_MESSAGE_NOT_PERCENT_OR_LENGTH_IGNORED": "names the expected value",
    "NOTES_TAGS_MESSAGE_NOT_PERCENT_OR_LENGTH_USING_THE_DEFAULT": (
        "names the expected value"
    ),
    "OPTIONS_DEFERRED_PREFERENCE_CHECKS": "check boxes that are not available yet",
    "OPTIONS_DEFERRED_TOOLTIP": "help of the check boxes that are not available yet",
    "PLAN_VIEW_ALIGN_HINT": "the keys of the tool",
    "PLAN_VIEW_ALIGN_STEP_ALL_POINTS": "a step of the tool",
    "PLAN_VIEW_ALIGN_STEP_READY": "a step of the tool",
    "SQL_CONNECTION_DIALOG_LABEL_LOGIN_CREDENTIAL": (
        "ruff S105 reads a name with the word of the text as a secret"
    ),
    "TOWER_CRANE_SPEC_MESSAGE_HOOKHEIGHT_IS_LESS_THAN_USING_THE_HOOK_ROPE": (
        "HOOKHEIGHT is the tag the placeholder shows"
    ),
    "TOWER_CRANE_SPEC_MESSAGE_HOOKHEIGHT_IS_NOT_A_LENGTH_USING_THE_HOOK_ROPE": (
        "HOOKHEIGHT is the tag the placeholder shows"
    ),
}


def words(text):
    return re.findall(r"[A-Z0-9]+", text.upper())


def flat_text(value):
    if isinstance(value, str):
        return value
    return " ".join(flat_text(part) for part in value)


def root_of(word):
    return re.sub(r"(?:ING|ED|ES|S)$", "", word)


def gaps_between(name_words, text_words):
    """The words of the text left out between the words of the name, or None when
    the name does not follow the text."""
    gaps = []
    position = 0
    for count, word in enumerate(name_words):
        if word not in text_words[position:]:
            return None
        found = text_words.index(word, position)
        if count:
            gaps.append(text_words[position:found])
        position = found + 1
    return gaps


def owner_of(name, users):
    owners = [user for user in users if name.startswith(user + "_")]
    owners += [feature for feature in FEATURES if name.startswith(feature + "_")]
    return max(owners, key=len, default="")


def body_of(name, owner):
    return name[len(owner) :].strip("_").split("_")


def sentence_problem(body, text_words):
    for ending in ((), *TRUE_ENDINGS):
        start = body[: len(body) - len(ending)]
        if tuple(body[len(start) :]) != ending:
            continue
        if not OUTCOMES.intersection(ending) <= set(text_words):
            continue
        gaps = gaps_between([word for word in start if word != "ONE"], text_words)
        if gaps is None:
            continue
        if any(gap and NEGATIONS.issuperset(gap) for gap in gaps):
            return "it leaves out a word that turns the meaning around"
        return ""
    return "its words are not the words of the text, in order"


def shape_problem(name, owner):
    if not re.fullmatch(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*", name):
        return "it is not UPPER_SNAKE_CASE"
    if len(name) > LONGEST_NAME:
        return f"it is longer than {LONGEST_NAME} characters"
    if not KINDS.intersection(name.split("_")):
        return "it does not say what kind of text it is"
    if not owner:
        return "it does not start with a module that uses it or a known feature"
    return ""


def wording_problem(name, owner, text_words):
    body = body_of(name, owner)
    if body[-1].isdigit() and body[-1] not in text_words:
        return "it ends in a counter instead of the words that tell it apart"
    if SENTENCE_KIND.search(name[len(owner) - 1 :]):
        return sentence_problem(body[1:], text_words)
    roots = {root_of(word) for word in text_words}
    if KINDS.issuperset(body):
        body = name.split("_")
    if any(root_of(word) in roots for word in body):
        return ""
    return "none of its words is in the text"


def name_problem(name, value, users):
    """What is wrong with the name of a text, or an empty string."""
    owner = owner_of(name, users)
    problem = shape_problem(name, owner)
    if problem or name in ROLE_NAMES:
        return problem
    text_words = words(re.sub(r"%[-0-9.]*[a-zA-Z]", " ", flat_text(value)))
    return wording_problem(name, owner, text_words)


@cache
def text_constants():
    constants = {}
    for path in TEXTS_MODULES:
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            constants[node.targets[0].id] = ast.literal_eval(node.value)
    return constants


@cache
def users_of_constants():
    names = text_constants().keys()
    users = defaultdict(set)
    for path in PACKAGE.rglob("*.py"):
        if path in TEXTS_MODULES:
            continue
        for word in set(re.findall(r"[A-Z][A-Z0-9_]+", path.read_text("utf-8"))):
            if word in names:
                users[word].add(path.stem.upper())
    return users


class TextConstantNameTests(unittest.TestCase):
    def assert_problem(self, expected, name, value, users=("OPEN_FILES_DIALOG",)):
        self.assertIn(expected, name_problem(name, value, users) or "no problem")

    def test_every_name_says_who_owns_the_text_and_what_it_says(self):
        users = users_of_constants()
        problems = {
            name: problem
            for name, value in text_constants().items()
            if (problem := name_problem(name, value, users[name]))
        }
        self.assertEqual(problems, {})

    def test_the_exceptions_are_all_needed(self):
        constants = text_constants()
        users = users_of_constants()
        unused = {
            feature
            for feature in FEATURES
            if not any(name.startswith(feature + "_") for name in constants)
        }
        self.assertEqual(unused, set())
        self.assertEqual(ROLE_NAMES.keys() - constants.keys(), set())
        for name in tuple(ROLE_NAMES):
            with self.subTest(name=name):
                reason = ROLE_NAMES.pop(name)
                self.addCleanup(ROLE_NAMES.__setitem__, name, reason)
                self.assertTrue(name_problem(name, constants[name], users[name]))

    def test_a_name_that_does_not_match_its_text_is_reported(self):
        sentence = "The file is already in the list."
        for expected, name, value in (
            ("in order", "OPEN_FILES_DIALOG_MESSAGE_THE_FILE_WAS_ADDED", sentence),
            ("in order", "OPEN_FILES_DIALOG_MESSAGE_THE_FILE_IS_ALREA", sentence),
            ("in order", "OPEN_FILES_DIALOG_MESSAGE_ALREADY_THE_FILE_IS", sentence),
            (
                "turns the",
                "OPEN_FILES_DIALOG_MESSAGE_FILE_WAS_ADDED",
                "File was not added.",
            ),
            ("counter", "OPEN_FILES_DIALOG_MESSAGE_THE_FILE_IS_2", sentence),
            ("in order", "OPEN_FILES_DIALOG_MESSAGE_THE_FILE_IGNORED", sentence),
            ("none of its words", "OPEN_FILES_DIALOG_BUTTON_CLOSE", "Remove"),
            ("module that uses it", "ABOUT_DIALOG_BUTTON_REMOVE", "Remove"),
            ("what kind", "OPEN_FILES_DIALOG_REMOVE", "Remove"),
            ("UPPER_SNAKE", "OPEN_FILES_DIALOG_BUTTON_Remove", "Remove"),
            ("longer", "OPEN_FILES_DIALOG_BUTTON_" + "REMOVE_" * 9 + "X", "Remove"),
        ):
            with self.subTest(name=name):
                self.assert_problem(expected, name, value)

    def test_a_matching_name_is_accepted(self):
        for name, value in (
            ("OPEN_FILES_DIALOG_BUTTON_REMOVE", "Remove"),
            ("OPEN_FILES_DIALOG_HEADER_QTY_2", "Qty 2"),
            ("OPEN_FILES_DIALOG_MESSAGE_THE_FILE_IS_IN", "The file is in {folder}."),
            ("OPEN_FILES_DIALOG_MESSAGE_ONE_FILE_WAS_ADDED", "1 file was added."),
            ("ACTION_ZOOM_IN_LABEL", "Zoom In"),
        ):
            with self.subTest(name=name):
                self.assertEqual(name_problem(name, value, ("OPEN_FILES_DIALOG",)), "")


if __name__ == "__main__":
    unittest.main()
