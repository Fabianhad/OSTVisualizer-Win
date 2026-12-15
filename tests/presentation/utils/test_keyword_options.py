import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from ost_visualizer.presentation.managers.annotation_view_manager import (
    QtAnnotationViewManager,
)
from ost_visualizer.presentation.managers.detached_page_view_manager import (
    DetachedPageViewManager,
)
from ost_visualizer.presentation.managers.view_window_manager import (
    QtViewWindowManager,
)
from ost_visualizer.presentation.services.ai_changeset_applier import (
    AiChangesetApplier,
)
from ost_visualizer.presentation.services.ai_takeoff_bridge import (
    TakeoffCommandBridge,
)
from ost_visualizer.presentation.services.selection_commands import (
    PasteAnnotationsCommand,
    PasteTakeoffsCommand,
)
from ost_visualizer.presentation.utils.dialog import BasePickerDialog
from ost_visualizer.presentation.utils.keyword_options import reject_unknown_options
from ost_visualizer.presentation.visualization.renderers.threejs.two_d_takeoff_processor import (
    TwoDTakeoffStyleOptions,
    process_takeoffs_2d_for_threejs,
)

_MANAGER_ARGUMENTS = (object(),) * 9


class _Untouched:
    def __getattr__(self, name):
        raise AssertionError(name)


class UnknownKeywordOptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_misspelled_option_raises_type_error_before_anything_runs(self):
        untouched = _Untouched()
        calls = {
            "QtAnnotationViewManager.__init__": lambda: QtAnnotationViewManager(
                *_MANAGER_ARGUMENTS, parent_windw=None
            ),
            "QtViewWindowManager.__init__": lambda: QtViewWindowManager(
                *_MANAGER_ARGUMENTS, parent_windw=None
            ),
            "DetachedPageViewManager.__init__": lambda: DetachedPageViewManager(
                untouched,
                *_MANAGER_ARGUMENTS[1:],
                window_factory=untouched,
                parent_windw=None,
            ),
            "AiChangesetApplier.__init__": lambda: AiChangesetApplier(
                write_service=untouched,
                project_data=untouched,
                undo_service=untouched,
                store=untouched,
                token_reader=untouched,
                access_check=untouched,
                layer_uid=untouched,
                area_uid=untouched,
                session_folder_name="AI",
                audt=None,
            ),
            "TakeoffCommandBridge.__init__": lambda: TakeoffCommandBridge(
                untouched, untouched, untouched, Path("session"), server_nme="x"
            ),
            "PasteTakeoffsCommand.__init__": lambda: PasteTakeoffsCommand(
                [], untouched, untouched, untouched, [], [], source_bid=None
            ),
            "PasteAnnotationsCommand.__init__": lambda: PasteAnnotationsCommand(
                [],
                [],
                untouched,
                untouched,
                untouched,
                history=untouched,
                sibling_cmd=None,
            ),
            "BasePickerDialog.__init__": lambda: BasePickerDialog(
                untouched, None, accept_text="OK"
            ),
            "process_takeoffs_2d_for_threejs": lambda: process_takeoffs_2d_for_threejs(
                {},
                [],
                untouched,
                untouched,
                untouched,
                include_elevation_callouts=False,
                inactive_object_color="#000000",
                display_mod="solid",
            ),
        }
        misspelled = {
            "QtAnnotationViewManager.__init__": "parent_windw",
            "QtViewWindowManager.__init__": "parent_windw",
            "DetachedPageViewManager.__init__": "parent_windw",
            "AiChangesetApplier.__init__": "audt",
            "TakeoffCommandBridge.__init__": "server_nme",
            "PasteTakeoffsCommand.__init__": "source_bid",
            "PasteAnnotationsCommand.__init__": "sibling_cmd",
            "BasePickerDialog.__init__": "accept_text",
            "process_takeoffs_2d_for_threejs": "display_mod",
        }
        for function_name, call in calls.items():
            with self.subTest(function_name):
                with self.assertRaises(TypeError) as raised:
                    call()
                self.assertEqual(
                    str(raised.exception),
                    f"{function_name}() got an unexpected keyword argument "
                    f"{misspelled[function_name]!r}",
                )

    def test_declared_options_are_accepted(self):
        reject_unknown_options(
            "process_takeoffs_2d_for_threejs",
            {"display_mode": "solid", "elevation_callout_color": "#000000"},
            TwoDTakeoffStyleOptions,
        )


if __name__ == "__main__":
    unittest.main()
