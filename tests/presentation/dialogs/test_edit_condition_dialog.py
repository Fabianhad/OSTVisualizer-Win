import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete

from ost_visualizer.application.dtos.update_condition_dto import (
    UpdateConditionResultDto,
)
from ost_visualizer.application.services.project_read_service import ProjectReadService
from ost_visualizer.domain.entities import pattern as _pattern, shape as _shape
from ost_visualizer.domain.entities.cdn_type import CdnType
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.domain.entities.layer import (
    BidLayer,
    Layer,
    merge_layers_for_bid,
)
from ost_visualizer.domain.entities.pattern import HORIZONTAL, SOLID
from ost_visualizer.domain.entities.shape import CIRCLE, ELLIPSE, RECTANGLE, SQUARE
from ost_visualizer.domain.services.dimension_format_service import mm_to_inches
from ost_visualizer.infrastructure.parsers.position_parser import (
    clear_caches,
    extract_z_value_from_name,
)
from ost_visualizer.presentation import texts
from ost_visualizer.presentation.config import COMPACT_SPACING
from ost_visualizer.presentation.dialogs.condition_types_dialog import (
    ConditionTypesDialog,
)
from ost_visualizer.presentation.dialogs.edit_condition_dialog import (
    TYPE_DEFAULTS,
    EditConditionDialog,
    EditConditionDialog as WorkspaceEditConditionDialog,
    EditConditionDialogDependencies,
    EditConditionDialogFlags,
)
from ost_visualizer.presentation.dialogs.layers_dialog import LayersDialog
from ost_visualizer.presentation.texts import (
    EDIT_CONDITION_DIALOG_GROUP_MEASUREMENT,
    EDIT_CONDITION_DIALOG_GROUP_PROPERTIES,
    EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_A_POSITIVE,
    EDIT_CONDITION_DIALOG_OPTION_DISPLAY_NAME,
    EDIT_CONDITION_DIALOG_TITLE_AMBIGUOUS_CONDITION_TYPE,
    EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
    EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED,
    NOTES_TAG_WARNING_TITLE,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN,
)
from tests.helpers.call_recorder import SingleCallRecorder
from tests.helpers.workspace_state import (
    make_workspace_state_model,
    with_workspace_state,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
WorkspaceEditConditionDialog = with_workspace_state(WorkspaceEditConditionDialog)


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class FakeReadService:
    def display_to_inches(self, text, _metric):
        try:
            return float(text)
        except ValueError:
            return None

    def inches_to_display(self, value, _metric):
        return "" if not value else str(value)

    def get_quantity_options_for_type(self, _condition_type):
        return []

    def get_valid_uoms_for_calc_type(self, _calc_type, _metric):
        return []


class EditConditionDialogConditionBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls._quit_on_last_window_closed = cls.app.quitOnLastWindowClosed()
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.setQuitOnLastWindowClosed(cls._quit_on_last_window_closed)

    def tearDown(self):
        self.app.processEvents()

    def _make_dialog(self, condition):
        return WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: True,
                read_service=FakeReadService(),
            ),
        )

    def test_edit_condition_notes_group_uses_compact_spacing(self):
        dialog = self._make_dialog(
            Condition(
                uid="c1",
                name="Condition 1",
                condition_type=Condition.TYPE_LINEAR,
                ref_no=1,
            )
        )
        try:
            notes_group = next(
                group
                for group in dialog.findChildren(QtWidgets.QGroupBox)
                if group.title() == "Notes"
            )
            self.assertEqual(notes_group.layout().spacing(), COMPACT_SPACING)
        finally:
            dialog._dirty = False
            dialog.close()
            delete(dialog)

    def test_edit_condition_ok_click_saves_once(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
        )
        save_calls = SingleCallRecorder(
            lambda _uid, _dto: SimpleNamespace(success=True)
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=save_calls,
                read_service=FakeReadService(),
            ),
        )
        dialog._name_edit.setText("Updated Condition")
        dialog._ok_btn.click()
        save_calls.assert_called_once(self, "Edit Condition OK click")
        self.assertEqual(save_calls.calls[0][0][0], "c1")
        self.assertEqual(
            save_calls.calls[0][0][1].get_changes(), {"name": "Updated Condition"}
        )
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        dialog.close()

    def test_edit_condition_ok_click_with_failed_save_stays_open_and_warns(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )
        save_calls = SingleCallRecorder(
            lambda _uid, _dto: SimpleNamespace(success=False, error="disk full")
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=save_calls,
                read_service=FakeReadService(),
            ),
        )
        self.addCleanup(delete, dialog)
        dialog._name_edit.setText("Updated Condition")
        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
        ) as warning:
            dialog._ok_btn.click()
        save_calls.assert_called_once(self, "Edit Condition OK click")
        warning.assert_called_once_with(
            dialog, EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED, "disk full"
        )
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        self.assertTrue(dialog._dirty)
        dialog._dirty = False

    def test_edit_condition_preserves_duplicate_named_condition_type_uid(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            cdn_type_uid="type-2",
            cdn_type_name="Concrete",
            ref_no=1,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={
                    "type-1": CdnType(uid="type-1", name="Concrete"),
                    "type-2": CdnType(uid="type-2", name="Concrete"),
                },
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: True,
                read_service=FakeReadService(),
            ),
        )
        try:
            with patch(
                "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
            ) as warning:
                dto = dialog._validate_and_build_dto()
            warning.assert_not_called()
            self.assertIsNotNone(dto)
            self.assertNotIn("cdn_type_uid", dto.get_changes())
            self.assertEqual(dto.get_changes(), {})
            dialog._type_edit_identity_uid = "type-1"
            with patch(
                "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
            ) as warning:
                dto = dialog._validate_and_build_dto()
            warning.assert_not_called()
            self.assertEqual(dto.get_changes(), {"cdn_type_uid": "type-1"})
        finally:
            dialog._dirty = False
            dialog.close()

    def test_edit_condition_blocks_ambiguous_duplicate_condition_type_name(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            cdn_type_uid="type-2",
            cdn_type_name="Concrete",
            ref_no=1,
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={
                    "type-1": CdnType(uid="type-1", name="Concrete"),
                    "type-2": CdnType(uid="type-2", name="Concrete"),
                },
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: True,
                read_service=FakeReadService(),
            ),
        )
        self.addCleanup(delete, dialog)
        dialog._type_edit_identity_uid = None
        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
        ) as warning:
            self.assertIsNone(dialog._validate_and_build_dto())
        warning.assert_called_once_with(
            dialog,
            EDIT_CONDITION_DIALOG_TITLE_AMBIGUOUS_CONDITION_TYPE,
            '"Concrete" matches more than one condition type. '
            "Select the intended item from the list.",
            validation=True,
        )
        dialog._dirty = False

    def test_condition_type_dialog_return_stops_after_parent_is_destroyed(self):
        condition = Condition(uid="c1", name="Condition 1", ref_no=1)
        dialog = self._make_dialog(condition)
        reloads = []
        dialog._condition_type_reload_fn = lambda: reloads.append(True) or []

        class DestroyingConditionTypesDialog(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(parent)

            def exec(self):
                delete(self.parent())
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                pass

        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog."
            "ConditionTypesDialog",
            DestroyingConditionTypesDialog,
        ):
            dialog._open_condition_types_dialog()
        self.assertEqual(reloads, [True])

    def test_shared_color_picker_preserves_ost_integer_at_dialog_boundary(self):
        condition = Condition(uid="c1", name="Condition", ref_no=1, color_fill=0x563412)
        dialog = self._make_dialog(condition)
        self.addCleanup(delete, dialog)
        self.assertEqual(dialog._color_btn.color().name(), "#123456")
        with (
            patch.object(
                QtWidgets.QColorDialog,
                "exec",
                return_value=QtWidgets.QDialog.DialogCode.Accepted,
            ),
            patch.object(
                QtWidgets.QColorDialog,
                "currentColor",
                return_value=QtGui.QColor("#abcdef"),
            ),
        ):
            dialog._color_btn.click()
        dto = dialog._validate_and_build_dto()
        self.assertIsNotNone(dto)
        self.assertEqual(dto.get("color_fill"), 0xEFCDAB)
        self.assertEqual(condition.color_fill, 0x563412)
        with (
            patch.object(
                QtWidgets.QColorDialog,
                "exec",
                return_value=QtWidgets.QDialog.DialogCode.Rejected,
            ),
            patch.object(
                QtWidgets.QColorDialog,
                "currentColor",
                return_value=QtGui.QColor("#000000"),
            ),
        ):
            dialog._color_btn.click()
        dto = dialog._validate_and_build_dto()
        self.assertEqual(dto.get("color_fill"), 0xEFCDAB)
        self.assertEqual(dialog._color_btn.color().name(), "#abcdef")
        dialog._dirty = False

    def test_layers_dialog_return_stops_after_parent_is_destroyed(self):
        condition = Condition(uid="c1", name="Condition 1", ref_no=1)
        dialog = self._make_dialog(condition)
        reloads = []
        dialog._layer_reload_fn = lambda: reloads.append(True) or []
        dialog._layer_used_uids_fn = set

        class DestroyingLayersDialog(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(parent)

            def exec(self):
                delete(self.parent())
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                pass

        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog.LayersDialog",
            DestroyingLayersDialog,
        ):
            dialog._open_layers_dialog()
        self.assertEqual(reloads, [True])

    def test_the_layers_dialog_gets_what_uses_each_layer(self):
        condition = Condition(uid="c1", name="Condition 1", ref_no=1)
        dialog = self._make_dialog(condition)
        for used, users in (
            (UsedItems({"7": "conditions"}), {"7": "conditions"}),
            ({7}, {"7": ""}),
        ):
            with self.subTest(used=used):
                dialog._layer_used_uids_fn = lambda used=used: used
                self.assertEqual(dialog._used_layer_uids().users, users)

    def test_edit_condition_requires_its_read_service_dependency(self):
        condition = Condition(uid="c1", name="Condition 1", ref_no=1)
        with self.assertRaisesRegex(ValueError, "requires read_service"):
            WorkspaceEditConditionDialog(
                None,
                None,
                condition,
                ["c1"],
                {"c1": condition},
                dependencies=EditConditionDialogDependencies(
                    cdn_types={},
                    layers={},
                    has_takeoffs_fn=lambda _uid: False,
                    save_fn=lambda _uid, _dto: True,
                ),
            )

    def test_edit_condition_invalid_spacing_blocks_the_entire_update(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )
        dialog = self._make_dialog(condition)
        dialog._name_edit.setText("Updated Condition")
        dialog._spacing_edit.setText("not-a-dimension")
        try:
            with patch(
                "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
            ) as warning:
                self.assertIsNone(dialog._validate_and_build_dto())
            warning.assert_called_once_with(
                dialog,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                '"not-a-dimension" is not a valid dimension for Spacing.',
                validation=True,
            )
        finally:
            dialog._dirty = False
            dialog.close()

    def test_edit_condition_rejects_invalid_condition_numbers(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=7,
        )
        for invalid_value in ("", "not-a-number", "1.5", "0", "-1"):
            with self.subTest(invalid_value=invalid_value):
                dialog = self._make_dialog(condition)
                dialog._ref_no_edit.setText(invalid_value)
                try:
                    with patch(
                        "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
                    ) as warning:
                        self.assertIsNone(dialog._validate_and_build_dto())
                    warning.assert_called_once_with(
                        dialog,
                        EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                        EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_A_POSITIVE,
                        validation=True,
                    )
                finally:
                    dialog._dirty = False
                    dialog.close()

    def test_edit_condition_accepts_valid_changed_condition_number(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=7,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
        )
        dialog = self._make_dialog(condition)
        self.addCleanup(delete, dialog)
        dialog._ref_no_edit.setText(" 8 ")
        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
        ) as warning:
            dto = dialog._validate_and_build_dto()
        warning.assert_not_called()
        self.assertEqual(dto.get_changes(), {"ref_no": 8})
        dialog._dirty = False

    def test_edit_condition_caps_the_condition_number_at_the_access_limit(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=7,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
        )
        for text in ("2147483648", " 99999999999999999999 "):
            with self.subTest(text=text):
                dialog = self._make_dialog(condition)
                self.addCleanup(delete, dialog)
                dialog._ref_no_edit.setText(text)
                with patch(
                    "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
                ) as warning:
                    self.assertIsNone(dialog._validate_and_build_dto())
                warning.assert_called_once_with(
                    dialog,
                    EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                    "Condition number must be between 1 and 2147483647.",
                    validation=True,
                )
                dialog._dirty = False
        dialog = self._make_dialog(condition)
        self.addCleanup(delete, dialog)
        dialog._ref_no_edit.setText("2147483647")
        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
        ) as warning:
            dto = dialog._validate_and_build_dto()
        warning.assert_not_called()
        self.assertEqual(dto.get_changes(), {"ref_no": 2147483647})
        dialog._dirty = False

    def _notes_dialog(self, condition_type=Condition.TYPE_COUNT, notes=""):
        condition = Condition(
            uid="c1",
            name="Footing",
            condition_type=condition_type,
            ref_no=7,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
            notes=notes,
        )
        dialog = self._make_dialog(condition)
        self.addCleanup(delete, dialog)
        return dialog

    def _build_with_tag_prompt(self, dialog, answer):
        target = (
            "ost_visualizer.presentation.dialogs.edit_condition_dialog."
            "confirm_save_with_warnings"
        )
        with patch(target, return_value=answer) as prompt:
            dto = dialog._validate_and_build_dto()
        dialog._dirty = False
        return dto, prompt

    def test_a_clean_crane_tag_saves_without_a_prompt(self):
        dialog = self._notes_dialog()
        dialog._notes_edit.setPlainText("pad [crane mast=30 hook=40ft]")
        dto, prompt = self._build_with_tag_prompt(dialog, False)
        prompt.assert_not_called()
        self.assertEqual(dto.get_changes(), {"notes": "pad [crane mast=30 hook=40ft]"})

    def test_a_crane_tag_with_problems_asks_before_saving(self):
        dialog = self._notes_dialog()
        dialog._notes_edit.setPlainText("[crane mast=abc colour=red]")
        dto, prompt = self._build_with_tag_prompt(dialog, True)
        prompt.assert_called_once()
        parent, title, warnings = prompt.call_args.args
        self.assertIs(parent, dialog)
        self.assertEqual(title, NOTES_TAG_WARNING_TITLE)
        self.assertEqual(len(warnings), 2)
        self.assertIn("mast=abc", warnings[0])
        self.assertIn('unknown key "colour"', warnings[1])
        self.assertEqual(dto.get_changes(), {"notes": "[crane mast=abc colour=red]"})

    def test_going_back_from_the_tag_prompt_keeps_the_dialog_unsaved(self):
        dialog = self._notes_dialog()
        dialog._notes_edit.setPlainText("[crane mast=abc]")
        dto, prompt = self._build_with_tag_prompt(dialog, False)
        prompt.assert_called_once()
        self.assertIsNone(dto)

    def test_a_crane_tag_on_a_non_count_condition_is_flagged(self):
        dialog = self._notes_dialog(condition_type=Condition.TYPE_LINEAR)
        dialog._notes_edit.setPlainText("[crane]")
        _dto, prompt = self._build_with_tag_prompt(dialog, True)
        self.assertIn("only count conditions", prompt.call_args.args[2][0])

    def _switch_type(self, dialog, condition_type):
        dialog._style_combo.setCurrentIndex(
            dialog._style_combo.findData(condition_type)
        )

    def test_leaving_count_with_a_crane_tag_warns_that_the_crane_goes(self):
        for target in (Condition.TYPE_LINEAR, Condition.TYPE_AREA):
            with self.subTest(target=target):
                dialog = self._notes_dialog(notes="pad [crane mast=10]")
                self._switch_type(dialog, target)
                dto, prompt = self._build_with_tag_prompt(dialog, True)
                prompt.assert_called_once()
                parent, title, warnings = prompt.call_args.args
                self.assertIs(parent, dialog)
                self.assertEqual(title, NOTES_TAG_WARNING_TITLE)
                self.assertEqual(len(warnings), 1)
                self.assertIn("will no longer show", warnings[0])
                self.assertEqual(dto.get_changes()["condition_type"], target)

    def test_going_back_from_a_type_change_keeps_the_dialog_unsaved(self):
        dialog = self._notes_dialog(notes="[crane]")
        self._switch_type(dialog, Condition.TYPE_LINEAR)
        dto, prompt = self._build_with_tag_prompt(dialog, False)
        prompt.assert_called_once()
        self.assertIsNone(dto)

    def test_type_changes_without_a_crane_tag_never_prompt(self):
        dialog = self._notes_dialog(notes="plain notes")
        self._switch_type(dialog, Condition.TYPE_LINEAR)
        dto, prompt = self._build_with_tag_prompt(dialog, False)
        prompt.assert_not_called()
        self.assertEqual(dto.get_changes()["condition_type"], Condition.TYPE_LINEAR)

    def test_notes_survive_count_to_linear_and_back(self):
        dialog = self._notes_dialog(notes="pad [crane mast=10]")
        self._switch_type(dialog, Condition.TYPE_LINEAR)
        self.assertEqual(dialog._notes_edit.toPlainText(), "pad [crane mast=10]")
        self._switch_type(dialog, Condition.TYPE_COUNT)
        self.assertEqual(dialog._notes_edit.toPlainText(), "pad [crane mast=10]")
        dto, prompt = self._build_with_tag_prompt(dialog, False)
        prompt.assert_not_called()
        self.assertNotIn("notes", dto.get_changes())
        self.assertNotIn("condition_type", dto.get_changes())

    def test_shared_fields_carry_over_and_type_specific_fields_get_defaults(self):

        dialog = self._notes_dialog(notes="keep me")
        dialog._name_edit.setText("Pier")
        dialog._set_combo_by_data(dialog._pattern_combo, SOLID)
        dialog._spacing_edit.setText("9")
        dialog._display_name_check.setChecked(True)
        dialog._width_edit.setText("50")
        dialog._thickness_edit.setText("77")
        self._switch_type(dialog, Condition.TYPE_AREA)
        # Shared by count and area: kept.
        self.assertEqual(dialog._name_edit.text(), "Pier")
        self.assertEqual(dialog._pattern_combo.currentData(), SOLID)
        self.assertEqual(dialog._spacing_edit.text(), "9")
        self.assertTrue(dialog._display_name_check.isChecked())
        self.assertEqual(dialog._notes_edit.toPlainText(), "keep me")
        # Area dimensions and area-only options get defaults.
        self.assertNotEqual(dialog._thickness_edit.text(), "77")
        self.assertFalse(dialog._display_dim_check.isChecked())
        self.assertFalse(dialog._grid_check.isChecked())
        # Back to count: its dimensions get defaults again, not the old 50.
        self._switch_type(dialog, Condition.TYPE_COUNT)
        self.assertNotEqual(dialog._width_edit.text(), "50")
        self.assertEqual(dialog._display_size_edit.text(), "100")
        self.assertEqual(dialog._notes_edit.toPlainText(), "keep me")
        dialog._dirty = False

    def test_rounding_carries_over_between_linear_and_area_only(self):
        dialog = self._notes_dialog(condition_type=Condition.TYPE_LINEAR)
        dialog._round_qty_check.setChecked(True)
        dialog._drop_run_check.setChecked(True)
        self._switch_type(dialog, Condition.TYPE_AREA)
        self.assertTrue(dialog._round_qty_check.isChecked())
        self._switch_type(dialog, Condition.TYPE_COUNT)
        self._switch_type(dialog, Condition.TYPE_LINEAR)
        self.assertFalse(dialog._round_qty_check.isChecked())
        self.assertFalse(dialog._drop_run_check.isChecked())
        dialog._dirty = False

    def test_the_crane_warning_reads_the_notes_as_edited(self):
        dialog = self._notes_dialog(notes="[crane]")
        self._switch_type(dialog, Condition.TYPE_LINEAR)
        dialog._notes_edit.setPlainText("no crane any more")
        dto, prompt = self._build_with_tag_prompt(dialog, False)
        prompt.assert_not_called()
        self.assertEqual(dto.get_changes()["notes"], "no crane any more")
        # A tag added while leaving count never showed a crane: flagged as ignored.
        dialog = self._notes_dialog(notes="plain")
        self._switch_type(dialog, Condition.TYPE_LINEAR)
        dialog._notes_edit.setPlainText("[crane]")
        _dto, prompt = self._build_with_tag_prompt(dialog, True)
        self.assertEqual(len(prompt.call_args.args[2]), 1)
        self.assertIn("only count conditions", prompt.call_args.args[2][0])

    def test_unchanged_notes_never_prompt_even_with_tag_problems(self):
        dialog = self._notes_dialog(notes="[crane mast=abc]")
        dialog._name_edit.setText("Renamed")
        dto, prompt = self._build_with_tag_prompt(dialog, False)
        prompt.assert_not_called()
        self.assertEqual(dto.get_changes(), {"name": "Renamed"})

    def test_edit_condition_rejects_non_finite_numeric_values(self):
        cases = (
            (
                "elevation",
                Condition.TYPE_LINEAR,
                lambda dialog: dialog._elev_value_edit.setText("nan"),
                (
                    '"nan" is not a valid elevation. Use feet and inches with unit '
                    "marks, for example 10' 6\"."
                ),
            ),
            (
                "spacing",
                Condition.TYPE_LINEAR,
                lambda dialog: dialog._spacing_edit.setText("nan"),
                '"nan" is not a valid dimension for Spacing.',
            ),
            (
                "linear rise",
                Condition.TYPE_LINEAR,
                lambda dialog: dialog._rise_edit.setText("inf"),
                "Rise must be a finite number.",
            ),
            (
                "area run",
                Condition.TYPE_AREA,
                lambda dialog: dialog._run_edit.setText("-inf"),
                "Run must be a finite number.",
            ),
            (
                "display size",
                Condition.TYPE_COUNT,
                lambda dialog: dialog._display_size_edit.setText("nan"),
                '"nan" is not a valid number for Display Size.',
            ),
        )
        for label, condition_type, set_invalid_value, message in cases:
            with self.subTest(label=label):
                condition = Condition(
                    uid="c1",
                    name="Condition 1",
                    condition_type=condition_type,
                    ref_no=1,
                )
                dialog = self._make_dialog(condition)
                set_invalid_value(dialog)
                try:
                    with patch(
                        "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
                    ) as warning:
                        self.assertIsNone(dialog._validate_and_build_dto())
                    warning.assert_called_once_with(
                        dialog,
                        EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                        message,
                        validation=True,
                    )
                finally:
                    dialog._dirty = False
                    dialog.close()

    def test_edit_condition_dimension_inputs_use_consistent_heights(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_COUNT,
            height=12.0,
            width=24.0,
            depth=6.0,
            display_size=100.0,
        )
        dialog = self._make_dialog(condition)
        dialog.show()
        self.app.processEvents()
        expected_height = dialog._display_size_edit.height()
        self.assertEqual(dialog._dim_r0c1_stack.height(), expected_height)
        self.assertEqual(dialog._dim_r0c3_stack.height(), expected_height)
        self.assertEqual(dialog._height_edit.height(), expected_height)
        self.assertEqual(dialog._width_edit.height(), expected_height)
        dialog.close()

    def test_edit_condition_shape_change_marks_dirty_once(self):
        class CountingDialog(WorkspaceEditConditionDialog):
            def __init__(self, *args, **kwargs):
                self.dirty_call_count = 0
                super().__init__(*args, **kwargs)

            def _mark_dirty(self, *_args):
                self.dirty_call_count += 1
                super()._mark_dirty()

        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_COUNT,
            ref_no=1,
        )
        dialog = CountingDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: True,
                read_service=FakeReadService(),
            ),
        )
        dialog.dirty_call_count = 0
        dialog._shape_combo.setCurrentIndex(
            (dialog._shape_combo.currentIndex() + 1) % dialog._shape_combo.count()
        )
        self.assertEqual(dialog.dirty_call_count, 1)
        self.assertTrue(dialog._dirty)
        dialog._dirty = False
        dialog.close()

    def test_an_unexpected_submit_error_shows_the_save_sentence_not_the_raw_text(self):
        failure = AttributeError("'NoneType' object has no attribute 'uid'")
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )

        def async_save(_uid, _dto, _completed):
            raise failure

        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: self.fail("sync save must not run"),
                save_async_fn=async_save,
                read_service=FakeReadService(),
            ),
        )
        dialog._name_edit.setText("Updated Condition")
        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
        ) as warning:
            self.assertFalse(dialog._apply_changes())
        warning.assert_called_once()
        self.assertEqual(
            warning.call_args.args[2:],
            (
                (
                    "An unexpected error stopped the save. Please try again; if the "
                    "problem continues, contact support."
                ),
                failure,
            ),
        )
        dialog._dirty = False
        dialog.close()

    def test_edit_condition_async_completion_preserves_external_interactivity_block(
        self,
    ):
        callbacks = []
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: self.fail("sync save must not run"),
                save_async_fn=lambda _uid, _dto, completed: (
                    callbacks.append(completed) or True
                ),
                read_service=FakeReadService(),
            ),
        )
        dialog._name_edit.setText("Updated Condition")
        self.assertFalse(dialog._apply_changes())
        dialog.set_interactive(False)
        callbacks[0](SimpleNamespace(success=True, error_presented=False))
        self.assertFalse(dialog._interactive_enabled)
        self.assertFalse(dialog._name_edit.isEnabled())
        self.assertFalse(dialog._ok_btn.isEnabled())
        self.assertFalse(dialog._save_pending)
        self.assertFalse(dialog._dirty)
        dialog.set_interactive(True)
        self.assertTrue(dialog._name_edit.isEnabled())
        self.assertTrue(dialog._ok_btn.isEnabled())
        dialog._dirty = False
        dialog.close()

    def test_edit_condition_async_failure_restores_controls_and_warns_unless_presented(
        self,
    ):
        for error_presented in (False, True):
            with self.subTest(error_presented=error_presented):
                callbacks = []
                condition = Condition(
                    uid="c1",
                    name="Condition 1",
                    condition_type=Condition.TYPE_LINEAR,
                    ref_no=1,
                )
                dialog = WorkspaceEditConditionDialog(
                    None,
                    None,
                    condition,
                    ["c1"],
                    {"c1": condition},
                    dependencies=EditConditionDialogDependencies(
                        cdn_types={},
                        layers={},
                        has_takeoffs_fn=lambda _uid: False,
                        save_fn=lambda _uid, _dto: self.fail("sync save must not run"),
                        save_async_fn=lambda _uid, _dto, completed, *, callbacks=callbacks: (
                            callbacks.append(completed) or True
                        ),
                        read_service=FakeReadService(),
                    ),
                )
                self.addCleanup(delete, dialog)
                dialog._name_edit.setText("Updated Condition")
                self.assertFalse(dialog._apply_changes())
                self.assertFalse(dialog._ok_btn.isEnabled())
                with patch(
                    "ost_visualizer.presentation.dialogs.edit_condition_dialog."
                    "show_warning"
                ) as warning:
                    callbacks[0](
                        SimpleNamespace(
                            success=False, error_presented=error_presented, error="boom"
                        )
                    )
                if error_presented:
                    warning.assert_not_called()
                else:
                    warning.assert_called_once_with(
                        dialog, EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED, "boom"
                    )
                self.assertFalse(dialog._save_pending)
                self.assertTrue(dialog._dirty)
                self.assertTrue(dialog._name_edit.isEnabled())
                self.assertTrue(dialog._ok_btn.isEnabled())
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
                dialog._dirty = False

    def test_edit_condition_dialog_initializes_style_locked_when_takeoffs_exist(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_AREA,
            ref_no=1,
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda uid: uid == "c1",
                save_fn=lambda _uid, _dto: True,
                read_service=FakeReadService(),
            ),
        )
        self.assertFalse(dialog._style_combo.isEnabled())
        self.assertEqual(
            dialog._style_combo.toolTip(),
            "Condition style cannot be changed after takeoffs have been placed.",
        )
        dialog.close()
        unlocked = self._make_dialog(condition)
        self.addCleanup(delete, unlocked)
        self.assertTrue(unlocked._style_combo.isEnabled())
        self.assertEqual(unlocked._style_combo.toolTip(), "")

    def test_count_attachment_advanced_properties_show_only_display_name(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_COUNT,
            ref_no=1,
        )
        dialog = self._make_dialog(condition)
        self.assertIsNotNone(dialog._display_name_check)
        self.assertTrue(dialog._advanced_tab.isAncestorOf(dialog._display_name_check))
        self.assertEqual(
            dialog._display_name_check.text(), EDIT_CONDITION_DIALOG_OPTION_DISPLAY_NAME
        )
        for hidden_control in (
            dialog._round_qty_check,
            dialog._round_to_edit,
            dialog._drop_run_check,
            dialog._add_length_edit,
            dialog._trim_check,
            dialog._curved_check,
            dialog._grid_check,
            dialog._tile1_edit,
            dialog._tile2_edit,
            dialog._gap_edit,
            dialog._display_pattern_check,
            dialog._display_dim_check,
        ):
            self.assertIsNone(hidden_control)
        self.assertEqual(
            [
                group.title()
                for group in dialog._advanced_tab.findChildren(QtWidgets.QGroupBox)
            ],
            ["", EDIT_CONDITION_DIALOG_GROUP_PROPERTIES],
        )
        dialog.close()

    def test_the_drop_run_box_explains_what_it_adds_in_the_3d_view(self):

        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )
        dialog = self._make_dialog(condition)
        self.assertEqual(
            dialog._drop_run_check.toolTip(),
            texts.EDIT_CONDITION_DIALOG_TOOLTIP_DROP_RUN,
        )
        self.assertEqual(
            texts.EDIT_CONDITION_DIALOG_TOOLTIP_DROP_RUN,
            "In the 3D view, adds a block at the end of each segment that reaches "
            "above the top by the Add Length, or below the bottom when the Add Length "
            "is negative. Quantities do not change.",
        )
        dialog.close()

    def test_linear_advanced_properties_show_measurement_controls(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )
        dialog = self._make_dialog(condition)
        self.assertIsNotNone(dialog._round_qty_check)
        self.assertIsNotNone(dialog._round_to_edit)
        self.assertIsNotNone(dialog._drop_run_check)
        self.assertIsNotNone(dialog._add_length_edit)
        self.assertIsNotNone(dialog._trim_check)
        self.assertIsNotNone(dialog._curved_check)
        for control in (
            dialog._round_qty_check,
            dialog._round_to_edit,
            dialog._drop_run_check,
            dialog._add_length_edit,
            dialog._trim_check,
            dialog._curved_check,
        ):
            self.assertTrue(dialog._advanced_tab.isAncestorOf(control))
        for hidden_control in (
            dialog._grid_check,
            dialog._tile1_edit,
            dialog._tile2_edit,
            dialog._gap_edit,
            dialog._display_pattern_check,
            dialog._display_dim_check,
            dialog._display_name_check,
        ):
            self.assertIsNone(hidden_control)
        dialog.close()

    def test_linear_advanced_groups_use_equal_layout_stretch(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )
        dialog = self._make_dialog(condition)
        layout = dialog._advanced_tab.layout()
        self.assertEqual(layout.count(), 2)
        self.assertEqual(layout.stretch(0), 1)
        self.assertEqual(layout.stretch(1), 1)
        self.assertEqual(
            layout.itemAt(0).widget().title(), EDIT_CONDITION_DIALOG_GROUP_MEASUREMENT
        )
        self.assertEqual(
            layout.itemAt(1).widget().title(), EDIT_CONDITION_DIALOG_GROUP_PROPERTIES
        )
        dialog.close()

    def test_area_advanced_properties_show_grid_and_display_controls(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_AREA,
            ref_no=1,
        )
        dialog = self._make_dialog(condition)
        self.assertIsNotNone(dialog._grid_check)
        self.assertIsNotNone(dialog._tile1_edit)
        self.assertIsNotNone(dialog._tile2_edit)
        self.assertIsNotNone(dialog._display_pattern_check)
        self.assertIsNotNone(dialog._display_dim_check)
        self.assertIsNotNone(dialog._display_name_check)
        for control in (
            dialog._round_qty_check,
            dialog._round_to_edit,
            dialog._grid_check,
            dialog._tile1_edit,
            dialog._tile2_edit,
            dialog._gap_edit,
            dialog._display_pattern_check,
            dialog._display_dim_check,
            dialog._display_name_check,
        ):
            self.assertTrue(dialog._advanced_tab.isAncestorOf(control))
        for hidden_control in (
            dialog._drop_run_check,
            dialog._add_length_edit,
            dialog._trim_check,
            dialog._curved_check,
        ):
            self.assertIsNone(hidden_control)
        dialog.close()

    def test_trim_disables_curved_segment_control(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=1,
        )
        dialog = self._make_dialog(condition)
        dialog._curved_check.setChecked(True)
        self.assertTrue(dialog._curved_check.isChecked())
        self.assertTrue(dialog._curved_check.isEnabled())
        dialog._trim_check.setChecked(True)
        self.assertFalse(dialog._curved_check.isChecked())
        self.assertFalse(dialog._curved_check.isEnabled())
        dialog._trim_check.setChecked(False)
        self.assertTrue(dialog._curved_check.isEnabled())
        dialog._curved_check.setChecked(True)
        self.assertFalse(dialog._trim_check.isChecked())
        dialog._dirty = False
        dialog.close()

    def test_new_area_condition_does_not_enable_display_dimension_by_default(self):
        condition = Condition(
            uid="c1",
            name="Condition 1",
            condition_type=Condition.TYPE_AREA,
            ref_no=1,
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: True,
                read_service=FakeReadService(),
            ),
        )
        dialog._display_dim_check.setChecked(True)
        self.assertTrue(dialog._display_dim_check.isChecked())
        dialog._populate_defaults_for_type(Condition.TYPE_AREA)
        self.assertFalse(dialog._display_dim_check.isChecked())
        dialog._dirty = False
        dialog.close()


class ConditionNestedCompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_nested_return_requires_current_parent_owner(self):
        for kind in ("type", "layer"):
            for transition in ("current", "close", "replace", "navigate", "access"):
                for success in (False, True):
                    with self.subTest(
                        kind=kind, transition=transition, success=success
                    ):
                        QtCore.QCoreApplication.sendPostedEvents(
                            None, QtCore.QEvent.Type.DeferredDelete
                        )
                        first = Condition(uid="1", name="First", ref_no=1)
                        second = Condition(uid="2", name="Second", ref_no=2)
                        read = Mock()
                        read.inches_to_display.side_effect = lambda value, metric: str(
                            value or ""
                        )
                        read.display_to_inches.side_effect = lambda value, metric: (
                            float(value or 0)
                        )
                        read.get_quantity_options_for_type.return_value = []
                        read.get_valid_uoms_for_calc_type.return_value = []
                        reloads = Mock(return_value=[])
                        callbacks = []

                        def queue(changes, completed, *, callbacks=callbacks):
                            callbacks.append(completed)
                            return True

                        parent = EditConditionDialog(
                            Mock(),
                            None,
                            first,
                            ["1", "2"],
                            {"1": first, "2": second},
                            dependencies=EditConditionDialogDependencies(
                                cdn_types={},
                                layers={},
                                has_takeoffs_fn=lambda uid: False,
                                save_fn=lambda uid, dto: True,
                                read_service=read,
                                condition_type_reload_fn=reloads,
                                layer_reload_fn=reloads,
                                condition_type_save_async_fn=queue,
                            ),
                            workspace_state_model=make_workspace_state_model(),
                        )
                        child_type = (
                            ConditionTypesDialog if kind == "type" else LayersDialog
                        )
                        expected = []

                        def exercise(
                            child,
                            *,
                            callbacks=callbacks,
                            expected=expected,
                            kind=kind,
                            parent=parent,
                            reloads=reloads,
                            second=second,
                            success=success,
                            transition=transition,
                        ):
                            if kind == "type":
                                child._run_async_save(
                                    {}, lambda mapping: child.accept()
                                )
                            else:
                                child._run_async_operation(
                                    lambda completed: queue({}, completed),
                                    lambda value: child.accept(),
                                )
                            if transition == "close":
                                parent.reject()
                            elif transition == "replace":
                                parent.refresh_condition_data(
                                    {
                                        "1": Condition(
                                            uid="1", name="Replacement", ref_no=1
                                        ),
                                        "2": second,
                                    }
                                )
                            elif transition == "navigate":
                                parent._navigate_to("2")
                            elif transition == "access":
                                parent.set_interactive(False)
                            parent._name_edit.setText("Newer parent draft")
                            field = (
                                parent._type_edit
                                if kind == "type"
                                else parent._layer_edit
                            )
                            field.setText("Current parent choice")
                            expected.append(parent._current_uid)
                            reloads.reset_mock()
                            callbacks[0](success, {})
                            if not success:
                                child.reject()
                            return child.result()

                        try:
                            with (
                                patch.object(child_type, "exec", exercise),
                                patch.object(
                                    child_type,
                                    "selected_name",
                                    lambda self: "Late result",
                                ),
                            ):
                                if kind == "type":
                                    with patch.object(
                                        child_type, "selected_uid", lambda self: "late"
                                    ):
                                        parent._open_condition_types_dialog()
                                else:
                                    parent._open_layers_dialog()
                            field = (
                                parent._type_edit
                                if kind == "type"
                                else parent._layer_edit
                            )
                            self.assertEqual(
                                field.text(),
                                (
                                    "Late result"
                                    if transition == "current" and success
                                    else "Current parent choice"
                                ),
                            )
                            self.assertEqual(
                                reloads.call_count, 1 if transition == "current" else 0
                            )
                            self.assertEqual(
                                parent._name_edit.text(), "Newer parent draft"
                            )
                            self.assertEqual(parent._current_uid, expected[0])
                            if kind == "type":
                                self.assertEqual(
                                    parent._type_edit_identity_uid == "late",
                                    transition == "current" and success,
                                )
                        finally:
                            parent.reject()
                            delete(parent)


class EditConditionTypeChangeAndElevationTests(unittest.TestCase):
    warning_target = (
        "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
    )
    metric_hint = 'Use meters or centimeters, for example "3.2 m" or "320 cm".'
    imperial_hint = "Use feet and inches with unit marks, for example 10' 6\"."

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, condition, metric):
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, _dto: True,
                read_service=FakeReadService(),
            ),
            flags=EditConditionDialogFlags(metric=metric),
        )
        self.addCleanup(delete, dialog)
        return dialog

    @staticmethod
    def _condition(condition_type, **values):
        return Condition(
            uid="c1",
            name="Footing",
            condition_type=condition_type,
            ref_no=7,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
            **values,
        )

    @staticmethod
    def _switch(dialog, condition_type):
        dialog._style_combo.setCurrentIndex(
            dialog._style_combo.findData(condition_type)
        )

    def _changes(self, dialog):
        with patch(self.warning_target) as warning:
            dto = dialog._validate_and_build_dto()
        dialog._dirty = False
        warning.assert_not_called()
        return dto.get_changes()

    def test_a_metric_type_change_saves_the_metric_defaults_it_shows(self):
        hundred_mm = mm_to_inches(100.0)
        for target, thickness in (
            (Condition.TYPE_AREA, hundred_mm),
            (Condition.TYPE_COUNT, hundred_mm),
            (Condition.TYPE_ATTACHMENT, 0.0),
        ):
            with self.subTest(target=target):
                dialog = self._dialog(
                    self._condition(
                        Condition.TYPE_LINEAR, thickness=hundred_mm, spacing=hundred_mm
                    ),
                    metric=True,
                )
                self._switch(dialog, target)
                changes = self._changes(dialog)
                self.assertEqual(changes["condition_type"], target)
                self.assertEqual(changes["thickness"], thickness)
                self.assertEqual(changes["spacing"], hundred_mm)

    def test_an_imperial_type_change_still_saves_the_imperial_defaults(self):
        for target, thickness in (
            (Condition.TYPE_AREA, 4.0),
            (Condition.TYPE_COUNT, 4.0),
            (Condition.TYPE_ATTACHMENT, 0.0),
        ):
            with self.subTest(target=target):
                dialog = self._dialog(
                    self._condition(Condition.TYPE_LINEAR, thickness=4.0, spacing=4.0),
                    metric=False,
                )
                self._switch(dialog, target)
                changes = self._changes(dialog)
                self.assertEqual(changes["thickness"], thickness)
                self.assertEqual(changes["spacing"], 4.0)

    def test_a_metric_area_keeps_the_150_mm_spacing_it_shows(self):
        stored = mm_to_inches(150.0)
        dialog = self._dialog(
            self._condition(Condition.TYPE_LINEAR, thickness=4.0, spacing=stored),
            metric=True,
        )
        self._switch(dialog, Condition.TYPE_AREA)
        self.assertEqual(float(dialog._spacing_edit.text()), stored)
        changes = self._changes(dialog)
        self.assertEqual(changes["spacing"], stored)
        self.assertNotEqual(changes["spacing"], 6.0)

    def test_a_typed_spacing_survives_a_type_change(self):
        for typed in ("9", "7"):
            with self.subTest(typed=typed):
                dialog = self._dialog(
                    self._condition(Condition.TYPE_LINEAR, thickness=4.0, spacing=9.0),
                    metric=False,
                )
                self._switch(dialog, Condition.TYPE_AREA)
                dialog._spacing_edit.setText(typed)
                dialog._thickness_edit.setText("5")
                changes = self._changes(dialog)
                self.assertEqual(changes["spacing"], float(typed))
                self.assertEqual(changes["thickness"], 5.0)

    def test_a_typed_thickness_equal_to_the_stored_one_survives_a_type_change(self):
        for source, target, field in (
            (Condition.TYPE_LINEAR, Condition.TYPE_AREA, "_thickness_edit"),
            (Condition.TYPE_AREA, Condition.TYPE_LINEAR, "_thickness_edit2"),
        ):
            with self.subTest(target=target):
                dialog = self._dialog(
                    self._condition(source, thickness=5.0, spacing=4.0),
                    metric=False,
                )
                self._switch(dialog, target)
                getattr(dialog, field).setText("5")
                changes = self._changes(dialog)
                self.assertEqual(changes["thickness"], 5.0)

    def test_without_a_type_change_unchanged_fields_are_not_written(self):
        dialog = self._dialog(
            self._condition(Condition.TYPE_AREA, thickness=4.0, spacing=9.0),
            metric=False,
        )
        dialog._spacing_edit.setText("9")
        dialog._thickness_edit.setText("4")
        self.assertEqual(self._changes(dialog), {})

    def test_an_elevation_the_loader_cannot_read_is_rejected_with_the_accepted_forms(
        self,
    ):
        for metric, text in (
            (True, "3200"),
            (True, "3200mm"),
            (False, "126"),
            (False, "10' 6"),
            (False, "10' 6\" 2m"),
            (False, '1/0"'),
        ):
            with self.subTest(metric=metric, text=text):
                hint = self.metric_hint if metric else self.imperial_hint
                dialog = self._dialog(self._condition(Condition.TYPE_LINEAR), metric)
                dialog._elev_value_edit.setText(text)
                with patch(self.warning_target) as warning:
                    self.assertIsNone(dialog._validate_and_build_dto())
                dialog._dirty = False
                warning.assert_called_once_with(
                    dialog,
                    EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                    f'"{text}" is not a valid elevation. {hint}',
                    validation=True,
                )

    def test_an_accepted_elevation_reloads_to_the_value_the_dialog_saved(self):

        self.addCleanup(clear_caches)
        for metric, text, inches in (
            (True, "3.2 m", 320.0 / 2.54),
            (True, "320 cm", 320.0 / 2.54),
            (True, "3m 20cm", 320.0 / 2.54),
            (False, "10' 6\"", 126.0),
            (False, "10'", 120.0),
            (True, "-4'", -48.0),
            (False, "-2' 3 1/2\"", -27.5),
            (False, '6"', 6.0),
            (False, "2 m", 200.0 / 2.54),
        ):
            for bottom in (False, True):
                with self.subTest(metric=metric, text=text, bottom=bottom):
                    dialog = self._dialog(
                        self._condition(Condition.TYPE_LINEAR), metric
                    )
                    dialog._elev_value_edit.setText(text)
                    if bottom:
                        dialog._elev_bottom_btn.setChecked(True)
                    changes = self._changes(dialog)
                    tag = " @B " if bottom else " @T "
                    self.assertEqual(changes["name"], "Footing" + tag + text)
                    self.assertAlmostEqual(changes["z_value"], inches)
                    self.assertEqual(
                        extract_z_value_from_name(changes["name"]),
                        (changes["z_value"], not bottom),
                    )

    def test_text_right_after_the_foot_mark_needs_a_closing_inch_mark(self):
        for metric, text in (
            (False, "5'6"),
            (False, "5'6x"),
            (False, "10'6"),
            (False, "5'abc"),
            (False, "-2'3"),
            (False, "5\u20326"),
            (True, "5'6"),
        ):
            with self.subTest(metric=metric, text=text):
                hint = self.metric_hint if metric else self.imperial_hint
                dialog = self._dialog(self._condition(Condition.TYPE_LINEAR), metric)
                dialog._elev_value_edit.setText(text)
                with patch(self.warning_target) as warning:
                    self.assertIsNone(dialog._validate_and_build_dto())
                dialog._dirty = False
                warning.assert_called_once_with(
                    dialog,
                    EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                    f'"{text}" is not a valid elevation. {hint}',
                    validation=True,
                )

    def test_feet_with_x_and_feet_with_closed_inches_are_still_accepted(self):
        for text, inches in (
            ("5'x", 60.0),
            ("5'X", 60.0),
            ("-4'x", -48.0),
            ("5' 6\"", 66.0),
            ("5'6\"", 66.0),
            ("10'6 1/2\"", 126.5),
        ):
            with self.subTest(text=text):
                dialog = self._dialog(self._condition(Condition.TYPE_LINEAR), False)
                dialog._elev_value_edit.setText(text)
                changes = self._changes(dialog)
                self.assertEqual(changes["name"], "Footing @T " + text)
                self.assertAlmostEqual(changes["z_value"], inches)

    def test_the_loader_still_reads_a_stored_feet_digit_name_as_feet(self):

        self.addCleanup(clear_caches)
        self.assertEqual(extract_z_value_from_name("Footing @T 5'6"), (60.0, True))
        self.assertEqual(extract_z_value_from_name("Footing @B 10'6"), (120.0, False))

    def test_the_elevation_placeholder_shows_a_form_the_loader_reads(self):
        metric = self._dialog(self._condition(Condition.TYPE_LINEAR), True)
        imperial = self._dialog(self._condition(Condition.TYPE_LINEAR), False)
        self.assertEqual(metric._elev_value_edit.placeholderText(), "e.g. 3.2 m")
        self.assertEqual(imperial._elev_value_edit.placeholderText(), "e.g. 10' 6\"")


class EditConditionUnknownTypeTests(unittest.TestCase):
    warning_target = (
        "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
    )

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, condition_type, has_takeoffs=False):

        condition = Condition(
            uid="c1",
            name="Odd",
            condition_type=condition_type,
            ref_no=7,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
            thickness=4.0,
            height=8.0,
        )
        saved = []
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: has_takeoffs,
                save_fn=lambda _uid, dto: (
                    saved.append(dto.get_changes())
                    or UpdateConditionResultDto(success=True)
                ),
                read_service=FakeReadService(),
            ),
            flags=EditConditionDialogFlags(metric=False),
        )
        self.addCleanup(delete, dialog)
        return dialog, saved

    def test_an_unknown_type_is_shown_as_a_disabled_unknown_item(self):
        for condition_type in (7, -1):
            with self.subTest(condition_type=condition_type):
                dialog, _saved = self._dialog(condition_type)
                combo = dialog._style_combo
                self.assertEqual(combo.currentText(), f"Unknown ({condition_type})")
                self.assertEqual(combo.currentData(), condition_type)
                self.assertFalse(combo.model().item(combo.currentIndex()).isEnabled())
                self.assertEqual(
                    [combo.itemData(i) for i in range(combo.count())],
                    [0, 1, 2, 3, condition_type],
                )

    def test_editing_only_the_notes_saves_only_the_notes(self):
        for condition_type in (7, -1):
            with self.subTest(condition_type=condition_type):
                dialog, saved = self._dialog(condition_type)
                dialog._notes_edit.setPlainText("edited")
                with patch(self.warning_target) as warning:
                    self.assertTrue(dialog._apply_changes())
                warning.assert_not_called()
                self.assertEqual(saved, [{"notes": "edited"}])

    def test_picking_a_real_type_still_changes_the_type(self):
        dialog, saved = self._dialog(7)
        dialog._set_combo_by_data(dialog._style_combo, Condition.TYPE_AREA)
        with patch(self.warning_target):
            self.assertTrue(dialog._apply_changes())
        self.assertEqual(saved[0]["condition_type"], Condition.TYPE_AREA)
        self.assertEqual(dialog._style_combo.currentText(), "Area")

    def test_a_condition_with_takeoffs_keeps_its_unknown_type(self):
        dialog, saved = self._dialog(7, has_takeoffs=True)
        self.assertFalse(dialog._style_combo.isEnabled())
        self.assertEqual(dialog._style_combo.currentData(), 7)
        dialog._notes_edit.setPlainText("edited")
        with patch(self.warning_target):
            self.assertTrue(dialog._apply_changes())
        self.assertEqual(saved, [{"notes": "edited"}])

    def test_moving_to_a_known_condition_removes_the_unknown_item(self):
        dialog, _saved = self._dialog(7)
        known = Condition(
            uid="c2",
            name="Known",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=8,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
        )
        dialog._load_condition(known)
        combo = dialog._style_combo
        self.assertEqual(
            [combo.itemData(i) for i in range(combo.count())], [0, 1, 2, 3]
        )
        self.assertEqual(combo.currentText(), "Linear")

    def test_linear_branches_skip_widgets_that_were_never_built(self):
        for built_as in (7, Condition.TYPE_COUNT):
            with self.subTest(built_as=built_as):
                dialog, _saved = self._dialog(built_as)
                combo = dialog._style_combo
                combo.blockSignals(True)
                combo.setCurrentIndex(combo.findData(Condition.TYPE_LINEAR))
                combo.blockSignals(False)
                dialog._notes_edit.setPlainText("edited")
                with patch(self.warning_target):
                    dto = dialog._validate_and_build_dto()
                dialog._dirty = False
                self.assertEqual(dto.get("notes"), "edited")
                self.assertEqual(dto.get("condition_type"), Condition.TYPE_LINEAR)
                for field in (
                    "drop_run",
                    "drop_value",
                    "trim",
                    "is_curved_segment",
                    "round_quantity",
                    "round_up",
                ):
                    self.assertNotIn(field, dto.get_changes())


class EditConditionSaveFidelityTests(unittest.TestCase):
    warning_target = (
        "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
    )

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _dialog(self, condition, layers=()):

        saved = []
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            [condition.uid],
            {condition.uid: condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={
                    layer.uid: Layer(layer.uid, layer.name)
                    for layer in merge_layers_for_bid(list(layers))
                },
                stored_layer_name_fn=lambda uid: next(
                    layer.name for layer in layers if layer.uid == uid
                ),
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, dto: (
                    saved.append(dto.get_changes())
                    or UpdateConditionResultDto(success=True)
                ),
                read_service=ProjectReadService,
            ),
            flags=EditConditionDialogFlags(metric=False),
        )
        self.addCleanup(delete, dialog)
        return dialog, saved

    def test_the_layer_of_a_condition_changes_only_when_the_user_changes_it(self):
        untouched = object()
        for names, stored, shown, typed, change in (
            (("Walls", "Walls "), "1", "Walls", untouched, {}),
            (("Walls", "WALLS"), "1", "Walls", untouched, {}),
            (("Walls", "Walls "), "1", "Walls", "Floors", {"layer_uid": "3"}),
            (("Walls", "Walls "), "2", "Walls ", untouched, {}),
            (("Walls", "Walls "), "2", "Walls ", "", {"layer_uid": None}),
            (("Walls", "Roof"), "1", "Walls", "", {"layer_uid": None}),
            (("Walls", "Roof"), None, "", untouched, {}),
        ):
            with self.subTest(names=names, stored=stored, typed=typed):
                dialog, saved = self._dialog(
                    self._condition(Condition.TYPE_LINEAR, layer_uid=stored),
                    [
                        BidLayer(str(uid), "7", name, True, uid)
                        for uid, name in enumerate((*names, "Floors"), start=1)
                    ],
                )
                self.assertEqual(dialog._layer_edit.text(), shown)
                if typed is not untouched:
                    dialog._layer_edit.setText(typed)
                dialog._name_edit.setText("Renamed")
                self.assertTrue(dialog._apply_changes())
                self.assertEqual(saved, [{"name": "Renamed", **change}])

    def test_ok_without_a_change_does_not_touch_a_layer_that_is_not_listed(self):
        dialog, saved = self._dialog(
            self._condition(Condition.TYPE_LINEAR, layer_uid="1"),
            [
                BidLayer("1", "7", "Walls", True, 1),
                BidLayer("2", "7", "Walls ", True, 2),
            ],
        )
        dialog._ok_btn.click()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertFalse(any(saved))

    @staticmethod
    def _condition(condition_type, **values):
        base = {
            "uid": "c1",
            "name": "Footing",
            "condition_type": condition_type,
            "ref_no": 7,
            "is_top": True,
            "uom1": -1,
            "uom2": -1,
            "uom3": -1,
        }
        base.update(values)
        return Condition(**base)

    def _save_notes_only(self, condition):
        dialog, saved = self._dialog(condition)
        dialog._notes_edit.setPlainText("edited")
        with patch(self.warning_target) as warning:
            self.assertTrue(dialog._apply_changes())
        warning.assert_not_called()
        return saved

    def test_a_stored_quantity_the_type_does_not_offer_survives_a_notes_only_save(
        self,
    ):
        for label, condition in (
            ("unknown type", self._condition(7, calc_type1=11, uom1=5)),
            ("count", self._condition(Condition.TYPE_COUNT, calc_type1=11, uom1=5)),
        ):
            with self.subTest(label):
                self.assertEqual(
                    self._save_notes_only(condition), [{"notes": "edited"}]
                )

    def _unoffered_cases(self):
        return (
            ("unknown type", self._condition(7, calc_type1=11, uom1=5)),
            ("count", self._condition(Condition.TYPE_COUNT, calc_type1=11, uom1=5)),
        )

    def test_a_stored_quantity_the_type_does_not_offer_is_shown_as_unknown(self):
        for label, condition in self._unoffered_cases():
            with self.subTest(label):
                dialog, _saved = self._dialog(condition)
                combo = dialog._qty_combos[0]
                index = combo.currentIndex()
                self.assertEqual(
                    (
                        combo.currentText(),
                        combo.currentData(),
                        combo.model().item(index).isEnabled(),
                        dialog._apply_btn.isEnabled(),
                    ),
                    ("Unknown (11)", 11, False, False),
                )

    def test_a_stored_quantity_the_type_does_not_offer_can_be_cleared_with_none(
        self,
    ):
        for label, condition in self._unoffered_cases():
            with self.subTest(label):
                dialog, saved = self._dialog(condition)
                combo = dialog._qty_combos[0]
                combo.setCurrentIndex(combo.findData(0))
                apply_enabled = dialog._apply_btn.isEnabled()
                with patch(self.warning_target) as warning:
                    self.assertTrue(dialog._apply_changes())
                warning.assert_not_called()
                self.assertEqual(
                    (apply_enabled, saved),
                    (True, [{"calc_type1": 0, "uom1": -1}]),
                )
                self.assertEqual(
                    [combo.itemData(i) for i in range(combo.count())].count(11), 0
                )

    def test_a_quantity_the_user_changes_is_still_written(self):
        dialog, saved = self._dialog(
            self._condition(Condition.TYPE_COUNT, calc_type1=11, uom1=5)
        )
        combo = dialog._qty_combos[0]
        offered = [combo.itemData(i) for i in range(combo.count())]
        target = next(value for value in offered if value not in (None, 0, 11))
        combo.setCurrentIndex(combo.findData(target))
        with patch(self.warning_target):
            self.assertTrue(dialog._apply_changes())
        self.assertEqual(saved[0]["calc_type1"], target)

    def test_a_saved_quantity_is_not_written_again_by_a_later_notes_only_save(self):
        dialog, saved = self._dialog(
            self._condition(Condition.TYPE_COUNT, calc_type1=11, uom1=5)
        )
        combo = dialog._qty_combos[0]
        offered = [combo.itemData(i) for i in range(combo.count())]
        target = next(value for value in offered if value not in (None, 0, 11))
        combo.setCurrentIndex(combo.findData(target))
        with patch(self.warning_target):
            self.assertTrue(dialog._apply_changes())
        dialog._notes_edit.setPlainText("edited")
        with patch(self.warning_target):
            self.assertTrue(dialog._apply_changes())
        self.assertEqual(saved[0]["calc_type1"], target)
        self.assertEqual(saved[1], {"notes": "edited"})

    def test_notes_with_a_character_that_cannot_be_stored_are_refused(self):
        dialog, saved = self._dialog(self._condition(Condition.TYPE_COUNT))
        for notes in ("10 \u03a9", "[crane mast=abc] \u03a9"):
            dialog._name_edit.setFocus()
            dialog._notes_edit.setPlainText(notes)
            with (
                self.subTest(notes=notes),
                patch(
                    "ost_visualizer.presentation.utils.annotation_text_refusal"
                    ".show_warning"
                ) as warning,
                patch(
                    "ost_visualizer.presentation.dialogs.edit_condition_dialog"
                    ".confirm_save_with_warnings"
                ) as confirm,
            ):
                dialog._ok_btn.click()
                warning.assert_called_once_with(
                    dialog,
                    "Notes",
                    "The notes were not saved because this database cannot store the "
                    'character "\u03a9" (U+03A9). Remove or replace that character, '
                    "then try again.",
                )
                confirm.assert_not_called()
                self.assertEqual(saved, [])
                self.assertNotEqual(
                    dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                )
                self.assertEqual(dialog._notes_edit.toPlainText(), notes)
                self.assertIs(dialog.focusWidget(), dialog._notes_edit)
        dialog._notes_edit.setPlainText("Cost 5 \u20ac")
        dialog._ok_btn.click()
        self.assertEqual(saved, [{"notes": "Cost 5 \u20ac"}])
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_a_notes_only_save_keeps_a_negative_rise_and_run(self):
        for condition_type in (Condition.TYPE_AREA, 7):
            with self.subTest(condition_type=condition_type):
                saved = self._save_notes_only(
                    self._condition(condition_type, rise=-3.0, run=-12.0)
                )
                self.assertEqual(saved, [{"notes": "edited"}])

    def test_the_unknown_style_item_is_gone_once_a_real_type_is_saved(self):
        dialog, saved = self._dialog(self._condition(7))
        dialog._set_combo_by_data(dialog._style_combo, Condition.TYPE_AREA)
        with patch(self.warning_target):
            self.assertTrue(dialog._apply_changes())
        combo = dialog._style_combo
        self.assertEqual(saved[0]["condition_type"], Condition.TYPE_AREA)
        self.assertEqual(
            [combo.itemData(i) for i in range(combo.count())], [0, 1, 2, 3]
        )
        self.assertEqual(combo.currentText(), "Area")


class EditConditionElevationRuleTests(unittest.TestCase):
    warning_target = (
        "ost_visualizer.presentation.dialogs.edit_condition_dialog.show_warning"
    )

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _save(self, text):
        saved = []
        condition = Condition(
            uid="c1",
            name="Footing",
            condition_type=Condition.TYPE_AREA,
            ref_no=7,
            is_top=True,
            uom1=-1,
            uom2=-1,
            uom3=-1,
        )
        dialog = WorkspaceEditConditionDialog(
            None,
            None,
            condition,
            ["c1"],
            {"c1": condition},
            dependencies=EditConditionDialogDependencies(
                cdn_types={},
                layers={},
                has_takeoffs_fn=lambda _uid: False,
                save_fn=lambda _uid, dto: saved.append(dto.get_changes()) or True,
                read_service=FakeReadService(),
            ),
            flags=EditConditionDialogFlags(metric=False),
        )
        self.addCleanup(delete, dialog)
        dialog._elev_value_edit.setText(text)
        dialog._dirty = True
        with patch(self.warning_target) as warning:
            dto = dialog._validate_and_build_dto()
        dialog._dirty = False
        return dto, warning

    def assertRefused(self, text):
        dto, warning = self._save(text)
        self.assertIsNone(dto, ascii(text))
        warning.assert_called_once()
        self.assertIn("is not a valid elevation", warning.call_args.args[2])

    def assertAccepted(self, text, inches):
        dto, warning = self._save(text)
        warning.assert_not_called()
        self.assertEqual(dto.get("z_value"), inches, ascii(text))

    def test_a_stray_quote_does_not_hide_text_after_the_foot_mark(self):
        for text in ("5'x\"", "5'6x\"", "5'abc\"", "5'x1/2\"", "10'6.3\"", "6\"5'7"):
            with self.subTest(text=text):
                self.assertRefused(text)

    def test_any_non_blank_character_after_the_foot_mark_is_refused(self):
        for text in (
            "5'é",
            "5'_",
            "5'٣",
            "5'\uff16",
            "5'\u017f",
            "5'\u212a",
            "5'一",
            "5'_'x",
        ):
            with self.subTest(text=ascii(text)):
                self.assertRefused(text)

    def test_double_prime_and_right_double_quote_are_inch_marks(self):
        for text in ("5'6″", "5'6”", "5'6\"", "5' 6″"):
            with self.subTest(text=ascii(text)):
                self.assertAccepted(text, 66.0)

    def test_a_lone_x_may_be_followed_by_invisible_format_characters(self):
        for text in ("5'x", "5'X", "-4'x", "5'x\u200b", "5'x\ufeff", "5'x\u180e"):
            with self.subTest(text=ascii(text)):
                dto, warning = self._save(text)
                warning.assert_not_called()
                self.assertIsNotNone(dto)

    def test_a_feet_run_beyond_the_float_range_is_refused_with_the_normal_message(
        self,
    ):
        for text in ("9" * 400 + "'x", "9" * 400 + "'6\"", "1" + "0" * 400 + '"'):
            with self.subTest(length=len(text)):
                self.assertRefused(text)

    def test_valid_feet_and_inches_are_still_accepted(self):
        for text, inches in (
            ("5' 6\"", 66.0),
            ("10'6 1/2\"", 126.5),
            ("-2' 3\"", -27.0),
            ('1/2"', 0.5),
        ):
            with self.subTest(text=text):
                self.assertAccepted(text, inches)


class _EditedCondition:
    """An Edit Condition window over stored conditions; each save is recorded."""

    def __init__(self, case, conditions, *, answer=None, queued=False, **options):
        self.saved = []
        self.answers = []
        self.navigated = []
        self.success = True
        flags = options.pop("flags", {})
        conditions_map = {condition.uid: condition for condition in conditions}
        dependencies = {
            "cdn_types": {},
            "layers": {},
            "has_takeoffs_fn": lambda _uid: False,
            "save_fn": self._save,
            "save_async_fn": self._queue if queued else None,
            "read_service": ProjectReadService,
            **options,
        }
        self.dialog = WorkspaceEditConditionDialog(
            Mock(),
            None,
            conditions[0],
            list(conditions_map),
            conditions_map,
            dependencies=EditConditionDialogDependencies(**dependencies),
            flags=EditConditionDialogFlags(**flags),
        )
        self.dialog.condition_navigated.connect(self.navigated.append)
        case.addCleanup(delete, self.dialog)
        question = patch(f"{_EDIT_CONDITION}.confirm_save_discard_cancel")
        self.question = question.start()
        self.question.return_value = answer
        case.addCleanup(question.stop)
        warning = patch(f"{_EDIT_CONDITION}.show_warning")
        self.warning = warning.start()
        case.addCleanup(warning.stop)

    def _save(self, uid, dto):
        self.saved.append((uid, dto.get_changes()))
        return UpdateConditionResultDto(success=self.success, error="disk full")

    def _queue(self, uid, dto, completed):
        self.saved.append((uid, dto.get_changes()))
        self.answers.append(completed)
        return True


_EDIT_CONDITION = "ost_visualizer.presentation.dialogs.edit_condition_dialog"


def _stored_condition(uid="c1", **values):
    base = {
        "uid": uid,
        "name": f"Footing {uid}",
        "ref_no": 7,
        "is_top": True,
        "uom1": -1,
        "uom2": -1,
        "uom3": -1,
    }
    return Condition(**{**base, **values})


def _press_escape(dialog):
    QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)


def _close_window(dialog):
    dialog.close()


def _press_cancel(dialog):
    dialog._cancel_btn.click()


class EditConditionUnsavedChangesTests(unittest.TestCase):
    WAYS = (_press_escape, _close_window, _press_cancel)

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _edited(self, *, conditions=None, name="Typed", **options):
        edited = _EditedCondition(self, conditions or [_stored_condition()], **options)
        edited.dialog.show()
        if name is not None:
            edited.dialog._name_edit.setText(name)
        return edited

    def test_every_way_out_asks_once_and_follows_the_answer(self):
        for leave in self.WAYS:
            for answer, visible, saved in (
                (None, True, []),
                (False, False, []),
                (True, False, [("c1", {"name": "Typed"})]),
            ):
                with self.subTest(leave=leave.__name__, answer=answer):
                    edited = self._edited(answer=answer)
                    leave(edited.dialog)
                    edited.question.assert_called_once_with(
                        edited.dialog,
                        texts.EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
                        texts.EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
                    )
                    self.assertEqual(edited.dialog.isVisible(), visible)
                    self.assertEqual(edited.saved, saved)
                    self.assertEqual(edited.dialog._name_edit.text(), "Typed")

    def test_a_changed_new_condition_asks_on_every_way_out(self):
        for leave in self.WAYS:
            for answer, visible, saved in (
                (None, True, []),
                (False, False, []),
                (True, False, ["Typed"]),
            ):
                with self.subTest(leave=leave.__name__, answer=answer):
                    edited = self._edited(answer=answer, flags={"new_condition": True})
                    leave(edited.dialog)
                    edited.question.assert_called_once()
                    self.assertEqual(edited.dialog.isVisible(), visible)
                    self.assertEqual([dto["name"] for _uid, dto in edited.saved], saved)

    def test_a_stored_elevation_is_shown_and_kept_when_the_name_changes(self):
        stored = [
            _stored_condition("c1", name="Footing @B 10' 6\""),
            _stored_condition("c2", name="Wall @T 12' 6\""),
        ]
        edited = self._edited(conditions=stored, name=None)
        dialog = edited.dialog

        def shown():
            return (
                dialog._name_edit.text(),
                dialog._elev_value_edit.text(),
                dialog._elev_bottom_btn.isChecked(),
                dialog._elev_top_btn.isChecked(),
            )

        self.assertEqual(shown(), ("Footing", "10' 6\"", True, False))
        dialog._next_btn.click()
        self.assertEqual(shown(), ("Wall", "12' 6\"", False, True))
        dialog._prev_btn.click()
        dialog._name_edit.setText("Typed")
        dialog._ok_btn.click()
        ((uid, changes),) = edited.saved
        self.assertEqual((uid, changes["name"]), ("c1", "Typed @B 10' 6\""))

    def test_a_locked_window_offers_no_save_no_type_and_no_other_condition(self):
        stored = [_stored_condition("c1"), _stored_condition("c2")]
        edited = self._edited(conditions=stored)
        dialog = edited.dialog
        dialog._condition_uids = ["c0", "c1", "c2"]
        controls = (
            dialog._apply_btn,
            dialog._style_combo,
            dialog._prev_btn,
            dialog._next_btn,
        )
        for enabled in (True, False, True):
            dialog.set_interactive(enabled)
            self.assertEqual([c.isEnabled() for c in controls], [enabled] * 4)

    def test_a_read_only_window_still_walks_the_conditions(self):
        stored = [_stored_condition("c1"), _stored_condition("c2")]
        edited = self._edited(conditions=stored, name=None, flags={"read_only": True})
        edited.dialog.set_interactive(False)
        self.assertTrue(edited.dialog._next_btn.isEnabled())

    def test_another_key_does_not_close_the_window(self):
        edited = self._edited()
        QTest.keyClick(edited.dialog, QtCore.Qt.Key.Key_F2)
        edited.question.assert_not_called()
        self.assertTrue(edited.dialog.isVisible())
        QTest.keyClick(edited.dialog, QtCore.Qt.Key.Key_Return)
        self.assertEqual(edited.saved, [("c1", {"name": "Typed"})])
        self.assertFalse(edited.dialog.isVisible())

    def test_escape_in_a_text_field_asks_too(self):
        for field in ("_name_edit", "_notes_edit", "_style_combo"):
            with self.subTest(field=field):
                edited = self._edited()
                _press_escape(getattr(edited.dialog, field))
                edited.question.assert_called_once()
                self.assertTrue(edited.dialog.isVisible())

    def test_a_window_without_changes_closes_without_a_question(self):
        new = {"flags": {"new_condition": True}}
        for leave in self.WAYS:
            for options in ({}, new):
                with self.subTest(leave=leave.__name__, options=options):
                    edited = self._edited(name=None, **options)
                    edited.dialog._dirty = bool(options)
                    leave(edited.dialog)
                    edited.question.assert_not_called()
                    self.assertFalse(edited.dialog.isVisible())
                    self.assertEqual(edited.saved, [])

    def test_a_failed_save_on_the_way_out_keeps_the_window_and_the_text(self):
        for leave in self.WAYS:
            with self.subTest(leave=leave.__name__):
                edited = self._edited(answer=True)
                edited.success = False
                leave(edited.dialog)
                self.assertEqual(len(edited.saved), 1)
                edited.warning.assert_called_once_with(
                    edited.dialog, EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED, "disk full"
                )
                self.assertTrue(edited.dialog.isVisible())
                self.assertEqual(edited.dialog._name_edit.text(), "Typed")

    def test_a_queued_save_on_the_way_out_closes_only_when_it_is_stored(self):
        for leave in self.WAYS:
            for success in (True, False):
                with self.subTest(leave=leave.__name__, success=success):
                    edited = self._edited(answer=True, queued=True)
                    leave(edited.dialog)
                    self.assertTrue(edited.dialog.isVisible())
                    edited.answers.pop()(
                        UpdateConditionResultDto(success=success, error="disk full")
                    )
                    self.assertEqual(edited.dialog.isVisible(), not success)
                    self.assertEqual(edited.question.call_count, 1)
                    self.assertEqual(edited.dialog._name_edit.text(), "Typed")

    def test_leaving_while_a_save_runs_keeps_the_text_when_it_then_fails(self):
        for leave in self.WAYS:
            with self.subTest(leave=leave.__name__):
                edited = self._edited(queued=True)
                edited.dialog._apply_btn.click()
                leave(edited.dialog)
                self.assertTrue(edited.dialog.isVisible())
                edited.question.assert_not_called()
                edited.answers.pop()(
                    UpdateConditionResultDto(success=False, error="disk full")
                )
                edited.warning.assert_called_once()
                self.assertTrue(edited.dialog.isVisible())
                self.assertEqual(edited.dialog._name_edit.text(), "Typed")
                self.assertTrue(edited.dialog._name_edit.isEnabled())
                self.assertTrue(edited.dialog._apply_btn.isEnabled())

    def test_previous_and_next_ask_only_about_changes_and_follow_the_answer(self):
        for button, target in (("_prev_btn", "c1"), ("_next_btn", "c3")):
            for name, answer, saved, shown in (
                (None, None, [], target),
                ("Typed", None, [], "c2"),
                ("Typed", False, [], target),
                ("Typed", True, [("c2", {"name": "Typed"})], target),
            ):
                with self.subTest(button=button, name=name, answer=answer):
                    edited = self._edited(
                        conditions=[
                            _stored_condition(uid) for uid in ("c2", "c1", "c3")
                        ],
                        name=None,
                        answer=answer,
                    )
                    dialog = edited.dialog
                    dialog._condition_uids = ["c1", "c2", "c3"]
                    dialog.set_interactive(True)
                    if name:
                        dialog._name_edit.setText(name)
                    getattr(dialog, button).click()
                    self.assertEqual(edited.question.call_count, int(bool(name)))
                    self.assertEqual(edited.saved, saved)
                    self.assertEqual(edited.navigated, [shown] if shown != "c2" else [])
                    self.assertEqual(
                        dialog._name_edit.text(),
                        "Typed" if shown == "c2" else f"Footing {shown}",
                    )
                    self.assertEqual(dialog._apply_btn.isEnabled(), shown == "c2")

    def test_a_failed_save_before_next_stays_on_the_condition(self):
        for queued in (False, True):
            with self.subTest(queued=queued):
                edited = self._edited(
                    conditions=[_stored_condition("c1"), _stored_condition("c2")],
                    answer=True,
                    queued=queued,
                )
                edited.success = False
                edited.dialog._next_btn.click()
                if queued:
                    edited.answers.pop()(
                        UpdateConditionResultDto(success=False, error="disk full")
                    )
                edited.warning.assert_called_once()
                self.assertEqual(edited.navigated, [])
                self.assertEqual(edited.dialog._name_edit.text(), "Typed")

    def test_a_queued_save_before_next_shows_the_next_condition_once_stored(self):
        edited = self._edited(
            conditions=[_stored_condition("c1"), _stored_condition("c2")],
            answer=True,
            queued=True,
        )
        edited.dialog._next_btn.click()
        self.assertEqual(edited.navigated, [])
        edited.answers.pop()(UpdateConditionResultDto(success=True))
        self.assertEqual(edited.navigated, ["c2"])
        self.assertEqual(edited.dialog._name_edit.text(), "Footing c2")
        self.assertTrue(edited.dialog._prev_btn.isEnabled())
        self.assertFalse(edited.dialog._next_btn.isEnabled())

    def test_a_save_that_did_not_start_leaves_the_window_usable(self):
        edited = self._edited(save_async_fn=lambda *_args: False)
        edited.dialog._apply_btn.click()
        self.assertTrue(edited.dialog._name_edit.isEnabled())
        self.assertTrue(edited.dialog._apply_btn.isEnabled())
        self.assertTrue(edited.dialog._cancel_btn.isEnabled())
        edited.dialog.close()
        edited.question.assert_called_once()

    def test_without_apply_the_button_is_hidden_and_stays_disabled(self):
        edited = self._edited(name=None)
        edited.dialog.set_apply_allowed(False)
        edited.dialog._name_edit.setText("Typed")
        self.assertFalse(edited.dialog._apply_btn.isVisible())
        self.assertFalse(edited.dialog._apply_btn.isEnabled())
        edited.dialog.set_apply_allowed(True)
        self.assertTrue(edited.dialog._apply_btn.isVisible())
        self.assertTrue(edited.dialog._apply_btn.isEnabled())

    def test_only_a_licensed_editable_window_can_be_changed(self):
        for flags, editable, navigates in (
            ({}, True, True),
            ({"has_license": False}, False, False),
            ({"read_only": True}, False, True),
        ):
            with self.subTest(flags=flags):
                dialog = self._edited(
                    conditions=[_stored_condition("c1"), _stored_condition("c2")],
                    name=None,
                    flags=flags,
                ).dialog
                dialog.set_interactive(True)
                for widget in (
                    dialog._name_edit,
                    dialog._type_edit,
                    dialog._type_picker_btn,
                    dialog._layer_edit,
                    dialog._layer_picker_btn,
                    dialog._ref_no_edit,
                    dialog._elev_top_btn,
                    dialog._elev_bottom_btn,
                    dialog._elev_value_edit,
                    dialog._style_combo,
                    dialog._tab_widget,
                    dialog._ok_btn,
                ):
                    self.assertEqual(widget.isEnabled(), editable)
                self.assertTrue(dialog._cancel_btn.isEnabled())
                self.assertEqual(dialog._next_btn.isEnabled(), navigates)
                self.assertFalse(dialog._prev_btn.isEnabled())

    def test_the_open_layers_and_types_windows_are_locked_with_their_parent(self):
        for opener, child_type, reload_name in (
            ("_layer_picker_btn", LayersDialog, "layer_reload_fn"),
            ("_type_picker_btn", ConditionTypesDialog, "condition_type_reload_fn"),
        ):
            with self.subTest(child=child_type.__name__):
                dialog = self._edited(name=None, **{reload_name: list}).dialog
                states = []

                def interact(child, dialog=dialog, states=states):
                    for enabled in (True, False, True):
                        dialog.set_interactive(enabled)
                        states.append(child.btn_new.isEnabled())
                    return QtWidgets.QDialog.DialogCode.Rejected

                with patch.object(child_type, "exec", interact):
                    getattr(dialog, opener).click()
                self.assertEqual(states, [True, False, True])

    def test_ok_with_a_queued_save_closes_only_when_it_is_stored(self):
        for success in (True, False):
            with self.subTest(success=success):
                edited = self._edited(queued=True)
                edited.dialog._ok_btn.click()
                self.assertTrue(edited.dialog.isVisible())
                edited.answers.pop()(
                    UpdateConditionResultDto(success=success, error="disk full")
                )
                self.assertEqual(edited.dialog.isVisible(), not success)
                self.assertEqual(
                    edited.dialog.result() == QtWidgets.QDialog.DialogCode.Accepted,
                    success,
                )
                edited.question.assert_not_called()


class EditConditionStoredReferencesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _edited(self, condition, *, layers=(), types=(), names=None, **options):
        return _EditedCondition(
            self,
            [condition],
            layers={uid: Layer(uid, name) for uid, name in layers},
            cdn_types={uid: CdnType(uid=uid, name=name) for uid, name in types},
            stored_layer_name_fn=lambda uid: (names or {}).get(uid, ""),
            **options,
        )

    def _saved_after(self, edited, **typed):
        for field, value in typed.items():
            getattr(edited.dialog, field).setText(value)
        edited.dialog._name_edit.setText("Typed")
        edited.dialog._apply_btn.click()
        ((_uid, changes),) = edited.saved
        self.assertEqual(changes.pop("name"), "Typed")
        return changes

    def test_the_name_of_a_stored_layer_is_shown_when_only_its_namesake_is_listed(self):
        for listed, names, shown in (
            ([("2", "Walls ")], {"1": "Walls"}, "Walls"),
            ([("2", "WALLS")], {"1": "Walls"}, "Walls"),
            ([("2", "Roof")], {"1": "Walls"}, ""),
            ([("2", "Walls ")], {}, ""),
            ([("1", "Walls"), ("2", "Roof")], {"1": "Old"}, "Walls"),
        ):
            with self.subTest(listed=listed, names=names):
                edited = self._edited(
                    _stored_condition(layer_uid="1"), layers=listed, names=names
                )
                self.assertEqual(edited.dialog._layer_edit.text(), shown)
                self.assertEqual(self._saved_after(edited), {})

    def test_the_shown_name_of_an_unlisted_layer_can_be_changed_or_cleared(self):
        for typed, change in (
            ("Walls", {}),
            (" walls ", {}),
            ("Roof", {"layer_uid": "3"}),
            ("", {"layer_uid": None}),
        ):
            with self.subTest(typed=typed):
                edited = self._edited(
                    _stored_condition(layer_uid="1"),
                    layers=[("2", "Walls "), ("3", "Roof")],
                    names={"1": "Walls"},
                )
                self.assertEqual(self._saved_after(edited, _layer_edit=typed), change)

    def test_two_layers_of_one_name_keep_the_condition_on_its_own(self):
        for typed in (None, "WALLS"):
            with self.subTest(typed=typed):
                edited = self._edited(
                    _stored_condition(layer_uid="2"),
                    layers=[("1", "Walls"), ("2", "walls")],
                )
                changes = {} if typed is None else {"_layer_edit": typed}
                self.assertEqual(self._saved_after(edited, **changes), {})

    def test_the_layer_picked_in_the_list_is_the_one_that_is_stored(self):
        rows = [
            BidLayer("1", "7", "Walls", True, 1),
            BidLayer("2", "7", "walls", True, 2),
        ]
        for stored, picked, change in (
            ("9", "2", {"layer_uid": "2"}),
            ("9", "1", {"layer_uid": "1"}),
            ("1", "1", {}),
        ):
            with self.subTest(stored=stored, picked=picked):
                edited = self._edited(
                    _stored_condition(layer_uid=stored),
                    layers=[(row.uid, row.name) for row in rows],
                    names={"9": "Walls"},
                    layer_reload_fn=lambda: list(rows),
                )

                def pick(child, picked=picked):
                    child.tree.clearSelection()
                    child.tree.setCurrentItem(
                        next(
                            child.tree.topLevelItem(row)
                            for row in range(child.tree.topLevelItemCount())
                            if child.tree.topLevelItem(row).data(0, child._UID_ROLE)
                            == picked
                        )
                    )
                    child.btn_select.click()
                    return child.result()

                with patch.object(LayersDialog, "exec", pick):
                    edited.dialog._layer_picker_btn.click()
                self.assertEqual(
                    edited.dialog._layer_edit.text(), rows[int(picked) - 1].name
                )
                self.assertEqual(self._saved_after(edited), change)

    def test_a_layer_cleared_after_a_pick_is_stored_empty(self):
        rows = [BidLayer("1", "7", "Walls", True, 1)]
        condition = _stored_condition(layer_uid="1")
        edited = self._edited(condition, layer_reload_fn=lambda: list(rows))

        def pick(child):
            child.tree.setCurrentItem(child.tree.topLevelItem(0))
            child.btn_select.click()
            return child.result()

        with patch.object(LayersDialog, "exec", pick):
            edited.dialog._layer_picker_btn.click()
        self.assertEqual(self._saved_after(edited, _layer_edit=""), {"layer_uid": None})

    def test_a_type_missing_from_the_list_stays_until_the_user_changes_it(self):
        for name, shown in (("Unknown", ""), ("Concrete", "Concrete")):
            for typed, change in (
                (None, {}),
                ("Steel", {"cdn_type_uid": "5"}),
            ):
                with (
                    self.subTest(name=name, typed=typed),
                    patch(f"{_EDIT_CONDITION}.confirm_not_found") as question,
                ):
                    edited = self._edited(
                        _stored_condition(cdn_type_uid="77", cdn_type_name=name),
                        types=[("5", "Steel")],
                    )
                    self.assertEqual(edited.dialog._type_edit.text(), shown)
                    changes = {} if typed is None else {"_type_edit": typed}
                    self.assertEqual(self._saved_after(edited, **changes), change)
                    question.assert_not_called()

    def test_a_type_can_be_cleared_also_after_it_was_replaced(self):
        for uid, name, first in (("5", "Steel", None), ("77", "Unknown", "Steel")):
            with self.subTest(name=name):
                condition = _stored_condition(cdn_type_uid=uid, cdn_type_name=name)
                edited = self._edited(condition, types=[("5", "Steel")])
                if first:
                    edited.dialog._type_edit.setText(first)
                    edited.dialog._apply_btn.click()
                    self.assertEqual(edited.saved, [("c1", {"cdn_type_uid": "5"})])
                    edited.saved.clear()
                    condition.cdn_type_uid = "5"
                self.assertEqual(
                    self._saved_after(edited, _type_edit=""), {"cdn_type_uid": None}
                )

    def test_a_typed_unknown_type_is_created_only_when_the_user_agrees(self):
        for agrees in (True, False):
            with (
                self.subTest(agrees=agrees),
                patch(
                    f"{_EDIT_CONDITION}.confirm_not_found", return_value=agrees
                ) as question,
            ):
                types = []

                def create(changes, types=types):
                    (new,) = changes["new"]
                    types.append(CdnType(uid="9", name=new["name"]))
                    return {new["uid"]: "9"}

                edited = self._edited(
                    _stored_condition(),
                    condition_type_save_fn=create,
                    condition_type_reload_fn=lambda types=types: list(types),
                )
                edited.dialog._type_edit.setText("Steel")
                edited.dialog._apply_btn.click()
                question.assert_called_once_with(edited.dialog, "Steel")
                self.assertEqual([value.name for value in types], ["Steel"] * agrees)
                self.assertEqual(
                    edited.saved, [("c1", {"cdn_type_uid": "9"})] if agrees else []
                )

    def test_a_type_that_could_not_be_created_is_told_and_nothing_is_saved(self):
        edited = self._edited(
            _stored_condition(),
            condition_type_save_fn=lambda _changes: None,
            condition_type_reload_fn=list,
        )
        edited.dialog._type_edit.setText("Steel")
        with patch(f"{_EDIT_CONDITION}.confirm_not_found", return_value=True):
            edited.dialog._apply_btn.click()
        edited.warning.assert_called_once_with(
            edited.dialog,
            texts.EDIT_CONDITION_DIALOG_TITLE_CONDITION_TYPES,
            texts.EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE,
        )
        self.assertEqual(edited.saved, [])

    def test_a_type_the_database_refuses_is_told_once_and_nothing_is_saved(self):
        refused = Mock(side_effect=OSError("disk full"))
        edited = self._edited(_stored_condition(), condition_type_save_fn=refused)
        edited.dialog._type_edit.setText("Steel")
        with patch(f"{_EDIT_CONDITION}.confirm_not_found", return_value=True):
            edited.dialog._apply_btn.click()
        edited.warning.assert_called_once()
        self.assertEqual(
            edited.warning.call_args.args[1],
            texts.EDIT_CONDITION_DIALOG_TITLE_CONDITION_TYPES,
        )
        self.assertIs(edited.warning.call_args.args[3], refused.side_effect)
        self.assertEqual(edited.saved, [])
        self.assertEqual(edited.dialog._type_edit.text(), "Steel")

    def test_a_type_stored_by_an_uncertain_save_is_not_created_again(self):
        types = []

        def store_uncertainly(changes):
            types.append(
                CdnType(uid=str(9 + len(types)), name=changes["new"][0]["name"])
            )
            raise RuntimeError(
                UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
            )

        edited = self._edited(
            _stored_condition(),
            condition_type_save_fn=store_uncertainly,
            condition_type_reload_fn=lambda: list(types),
        )
        edited.dialog._type_edit.setText("Steel")
        with patch(f"{_EDIT_CONDITION}.confirm_not_found", return_value=True):
            edited.dialog._apply_btn.click()
            edited.warning.assert_called_once()
            self.assertEqual(
                edited.warning.call_args.args[2],
                UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
            )
            self.assertEqual(edited.saved, [])
            edited.dialog._apply_btn.click()
        self.assertEqual([value.name for value in types], ["Steel"])
        self.assertEqual(edited.saved, [("c1", {"cdn_type_uid": "9"})])

    def test_types_unread_after_an_uncertain_change_in_their_window_are_told_once(self):
        plain = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
        not_read = UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN.format(
            message=plain
        )
        unread = (
            texts.UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ
        )
        types_window = "ost_visualizer.presentation.dialogs.condition_types_dialog"

        def rename(child):
            child.tree.topLevelItem(0).setText(0, "Stone")
            return child.result()

        def remove(child):
            child.tree.setCurrentItem(child.tree.topLevelItem(0))
            with patch(
                f"{types_window}.confirm_multi_delete", return_value=[("Steel", "5")]
            ):
                child.btn_delete.click()
            return child.result()

        def create(child):
            child._on_new()
            child._pending_new_item.setText(0, "Brick")
            return child.result()

        for act in (create, rename, remove):
            for message, told in ((not_read, [not_read]), (plain, [plain, unread])):
                with self.subTest(act=act.__name__, message=message):
                    save = Mock(side_effect=RuntimeError(message))
                    reads = iter([[CdnType(uid="5", name="Steel")]])
                    edited = self._edited(
                        _stored_condition(),
                        condition_type_save_fn=save,
                        condition_type_delete_fn=save,
                        condition_type_blocked_delete_uids_fn=lambda _uids: set(),
                        condition_type_reload_fn=lambda reads=reads: next(reads, None),
                    )
                    with (
                        patch(f"{types_window}.show_warning", edited.warning),
                        patch.object(ConditionTypesDialog, "exec", act),
                    ):
                        edited.dialog._type_picker_btn.click()
                    save.assert_called_once()
                    self.assertEqual(
                        [shown.args[2] for shown in edited.warning.call_args_list], told
                    )

    def test_types_that_cannot_be_read_after_an_uncertain_save_are_told_once(self):
        plain = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
        not_read = UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN.format(
            message=plain
        )
        unread = (
            texts.UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ
        )
        for message, told in ((not_read, [not_read]), (plain, [plain, unread])):
            with self.subTest(message=message):
                edited = self._edited(
                    _stored_condition(),
                    condition_type_save_fn=Mock(side_effect=RuntimeError(message)),
                    condition_type_reload_fn=lambda: None,
                )
                edited.dialog._type_edit.setText("Steel")
                with patch(f"{_EDIT_CONDITION}.confirm_not_found", return_value=True):
                    edited.dialog._apply_btn.click()
                self.assertEqual(
                    [shown.args[2] for shown in edited.warning.call_args_list], told
                )
                self.assertEqual(edited.saved, [])

    def test_a_layer_name_nobody_has_is_told_and_nothing_is_saved(self):
        edited = self._edited(_stored_condition(), layer_reload_fn=list)
        edited.dialog._layer_edit.setText("Nowhere")
        edited.dialog._apply_btn.click()
        edited.warning.assert_called_once_with(
            edited.dialog,
            texts.EDIT_CONDITION_DIALOG_TITLE_LAYER_NOT_FOUND,
            texts.EDIT_CONDITION_DIALOG_MESSAGE_LAYER_WAS_NOT_FOUND.format(
                layer_name="Nowhere"
            ),
            validation=True,
        )
        self.assertEqual(edited.saved, [])

    def test_a_layer_added_meanwhile_is_found_by_its_name(self):
        edited = self._edited(
            _stored_condition(),
            layer_reload_fn=lambda: [BidLayer("4", "7", "Fresh", True, 1)],
        )
        self.assertEqual(
            self._saved_after(edited, _layer_edit="fresh"), {"layer_uid": "4"}
        )


def _text(name):
    return (
        lambda dialog: getattr(dialog, name).text(),
        lambda dialog, value: getattr(dialog, name).setText(value),
    )


def _box(name):
    return (
        lambda dialog: getattr(dialog, name).isChecked(),
        lambda dialog, _value: getattr(dialog, name).click(),
    )


def _choice(name):
    return (
        lambda dialog: getattr(dialog, name).currentText(),
        lambda dialog, value: getattr(dialog, name).setCurrentText(value),
    )


class EditConditionStoredFieldsTests(unittest.TestCase):
    SLOPE = (
        ("rise", _text("_rise_edit"), 2.5, "2.5", "3", 3.0),
        ("run", _text("_run_edit"), 12.0, "12.0", "10", 10.0),
    )
    ROUNDING = (
        ("round_quantity", _box("_round_qty_check"), True, True, False, False),
        ("round_up", _text("_round_to_edit"), 12.0, "1' 0\"", "2'", 24.0),
    )
    SHARED = (
        ("notes", (lambda d: d._notes_edit.toPlainText(), None), "Old", "Old", "", ""),
        (
            "pattern",
            _choice("_pattern_combo"),
            HORIZONTAL,
            "Horizontal",
            "Solid",
            SOLID,
        ),
        ("spacing", _text("_spacing_edit"), 6.0, '6"', '8"', 8.0),
        ("ref_no", _text("_ref_no_edit"), 7, "7", "8", 8),
    )
    COUNT = (
        ("height", _text("_height_edit"), 24.0, "2' 0\"", "3'", 36.0),
        ("width", _text("_width_edit"), 12.0, "1' 0\"", '18"', 18.0),
        ("depth", _text("_depth_edit"), 6.0, '6"', '9"', 9.0),
        ("display_size", _text("_display_size_edit"), 150.0, "150", "200", 200.0),
        ("shape", _choice("_shape_combo"), RECTANGLE, "Rectangle", "Ellipse", ELLIPSE),
        ("display_name", _box("_display_name_check"), True, True, False, False),
    )
    LINEAR = (
        ("height", _text("_height_edit"), 24.0, "2' 0\"", "3'", 36.0),
        ("thickness", _text("_thickness_edit2"), 6.0, '6"', '8"', 8.0),
        *SLOPE,
        *ROUNDING,
        ("drop_run", _box("_drop_run_check"), True, True, False, False),
        ("drop_value", _text("_add_length_edit"), 6.0, '6"', '9"', 9.0),
        ("trim", _box("_trim_check"), True, True, False, False),
    )
    CURVED = (("is_curved_segment", _box("_curved_check"), True, True, False, False),)
    AREA = (
        ("thickness", _text("_thickness_edit"), 6.0, '6"', '8"', 8.0),
        *SLOPE,
        *ROUNDING,
        ("grid", _box("_grid_check"), True, True, False, False),
        ("grid_size1", _text("_tile1_edit"), 24.0, "2' 0\"", "3'", 36.0),
        ("grid_size2", _text("_tile2_edit"), 12.0, "1' 0\"", "4'", 48.0),
        ("gap", _text("_gap_edit"), 1.0, '1"', '2"', 2.0),
        (
            "display_grid_while_drawing",
            _box("_display_pattern_check"),
            True,
            True,
            False,
            False,
        ),
        ("display_dimension", _box("_display_dim_check"), True, True, False, False),
        ("display_name", _box("_display_name_check"), True, True, False, False),
    )

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _edited(self, condition_type, metric=False, **values):
        return _EditedCondition(
            self,
            [_stored_condition(condition_type=condition_type, **values)],
            flags={"metric": metric},
        )

    def test_each_stored_field_is_shown_and_only_the_changed_one_is_saved(self):
        for condition_type, fields in (
            (Condition.TYPE_COUNT, self.COUNT),
            (Condition.TYPE_ATTACHMENT, self.COUNT),
            (Condition.TYPE_LINEAR, self.LINEAR),
            (Condition.TYPE_LINEAR, self.CURVED),
            (Condition.TYPE_AREA, self.AREA),
        ):
            rows = (*fields, *self.SHARED)
            stored = {attribute: value for attribute, _io, value, *_ in rows}
            for attribute, (read, write), _value, shown, typed, change in rows:
                with self.subTest(condition_type=condition_type, field=attribute):
                    edited = self._edited(condition_type, **stored)
                    dialog = edited.dialog
                    self.assertEqual(read(dialog), shown)
                    self.assertFalse(dialog._apply_btn.isEnabled())
                    if write is None:
                        dialog._notes_edit.setPlainText(typed)
                    else:
                        write(dialog, typed)
                    self.assertTrue(dialog._apply_btn.isEnabled())
                    dialog._apply_btn.click()
                    self.assertEqual(edited.saved, [("c1", {attribute: change})])
                    self.assertFalse(dialog._apply_btn.isEnabled())

    def test_the_three_quantities_and_their_units_are_shown_and_saved(self):
        stored = {
            "calc_type1": 1,
            "uom1": 3,
            "calc_type2": 3,
            "uom2": 6,
            "calc_type3": 0,
            "uom3": -1,
        }
        for row, quantity, units, unit, changes in (
            (0, "Segment count", ["EA"], "EA", {"calc_type1": 2, "uom1": 0}),
            (1, "Length", ["LF", "LY", "IN"], "LY", {"calc_type2": 1, "uom2": 3}),
            (2, "Length", ["LF", "LY", "IN"], "IN", {"calc_type3": 1, "uom3": 1}),
            (0, None, ["LF", "LY", "IN"], "IN", {"uom1": 1}),
            (1, "(none)", [], None, {"calc_type2": 0, "uom2": -1}),
        ):
            with self.subTest(row=row, quantity=quantity):
                edited = self._edited(Condition.TYPE_LINEAR, **stored)
                dialog = edited.dialog
                self.assertEqual(
                    [
                        (quantities.currentText(), uoms.currentText())
                        for quantities, uoms in zip(
                            dialog._qty_combos, dialog._uom_combos, strict=True
                        )
                    ],
                    [
                        ("Length", "LY"),
                        ("Surface area (single side)", "SY"),
                        ("(none)", ""),
                    ],
                )
                if quantity:
                    dialog._qty_combos[row].setCurrentText(quantity)
                uoms = dialog._uom_combos[row]
                self.assertEqual(
                    [uoms.itemText(index) for index in range(uoms.count())], units
                )
                if unit:
                    uoms.setCurrentText(unit)
                dialog._apply_btn.click()
                self.assertEqual(edited.saved, [("c1", changes)])

    def test_each_quantity_keeps_its_unit_when_the_new_one_offers_it_too(self):
        edited = self._edited(Condition.TYPE_LINEAR, calc_type1=3, uom1=6)
        edited.dialog._qty_combos[0].setCurrentText("Surface area (both sides)")
        edited.dialog._apply_btn.click()
        self.assertEqual(edited.saved, [("c1", {"calc_type1": 4})])

    def test_a_dimension_is_shown_in_the_bid_unit_when_its_field_is_left(self):
        for metric, typed, shown in (
            (False, "18", "1' 6\""),
            (False, "2'", "2' 0\""),
            (True, "300.0 mm", "300"),
            (True, "2'", "2'"),
            (False, "wide", "wide"),
            (False, "", ""),
        ):
            with self.subTest(metric=metric, typed=typed):
                dialog = self._edited(Condition.TYPE_COUNT, metric=metric).dialog
                dialog._width_edit.setText(typed)
                QtWidgets.QApplication.sendEvent(
                    dialog._width_edit, QtGui.QFocusEvent(QtCore.QEvent.Type.FocusOut)
                )
                self.assertEqual(dialog._width_edit.text(), shown)

    def test_a_changed_type_shows_and_saves_the_defaults_of_the_new_type(self):
        linear, area, count, attachment = (
            Condition.TYPE_LINEAR,
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
            Condition.TYPE_ATTACHMENT,
        )
        width = mm_to_inches(300.0)
        hundred = mm_to_inches(100.0)
        size = {"thickness": 4.0, "spacing": 6.0}
        metric_size = {"thickness": hundred, "spacing": 6.0}
        for old, new, metric, changes in (
            (count, linear, False, {**size, "calc_type1": 1, "uom1": 2}),
            (count, linear, True, {**metric_size, "calc_type1": 1, "uom1": 13}),
            (linear, area, False, {**size, "calc_type1": 11, "uom1": 5}),
            (linear, area, True, {**metric_size, "calc_type1": 11, "uom1": 14}),
            (
                linear,
                count,
                False,
                {**size, "calc_type1": 23, "uom1": 0, "width": 12.0},
            ),
            (
                linear,
                count,
                True,
                {**metric_size, "calc_type1": 23, "uom1": 0, "width": width},
            ),
            (
                area,
                attachment,
                False,
                {
                    "thickness": 0.0,
                    "spacing": 6.0,
                    "calc_type1": 23,
                    "uom1": 0,
                    "width": 12.0,
                },
            ),
        ):
            with self.subTest(old=old, new=new, metric=metric):
                edited = self._edited(
                    old, metric=metric, spacing=6.0, shape=CIRCLE, trim=True
                )
                dialog = edited.dialog
                dialog._style_combo.setCurrentIndex(dialog._style_combo.findData(new))
                dialog._apply_btn.click()
                ((_uid, saved),) = edited.saved
                expected = {
                    **changes,
                    "condition_type": new,
                    "backout": new in (count, attachment),
                }
                if new == linear:
                    expected["trim"] = False
                if new == area:
                    expected["display_grid_while_drawing"] = True
                if new in (count, attachment):
                    expected["shape"] = SQUARE
                self.assertEqual(set(saved), set(expected))
                for attribute, value in expected.items():
                    self.assertAlmostEqual(saved[attribute], value, 6, attribute)

    def test_curved_and_trim_exclude_each_other(self):
        edited = self._edited(Condition.TYPE_LINEAR, is_curved_segment=True)
        dialog = edited.dialog
        dialog._trim_check.click()
        self.assertFalse(dialog._curved_check.isChecked())
        self.assertFalse(dialog._curved_check.isEnabled())
        dialog._apply_btn.click()
        self.assertEqual(
            edited.saved, [("c1", {"trim": True, "is_curved_segment": False})]
        )

    def test_the_fields_shown_follow_the_type_the_shape_and_the_pattern(self):
        for condition_type, shape, pattern, shown in (
            (Condition.TYPE_COUNT, SQUARE, SOLID, "height width size shape"),
            (
                Condition.TYPE_COUNT,
                ELLIPSE,
                HORIZONTAL,
                "height width depth size shape spacing",
            ),
            (Condition.TYPE_LINEAR, 0, SOLID, "height thickness2 slope"),
            (Condition.TYPE_AREA, 0, HORIZONTAL, "thickness slope spacing"),
        ):
            with self.subTest(condition_type=condition_type, shape=shape):
                dialog = self._edited(
                    condition_type, shape=shape, pattern=pattern
                ).dialog
                dialog.show()
                fields = {
                    "height": dialog._height_edit,
                    "width": dialog._width_edit,
                    "depth": dialog._depth_edit,
                    "thickness": dialog._thickness_edit,
                    "thickness2": dialog._thickness_edit2,
                    "slope": dialog._rise_edit,
                    "size": dialog._display_size_edit,
                    "shape": dialog._shape_combo,
                    "spacing": dialog._spacing_edit,
                }
                self.assertEqual(
                    {name for name, field in fields.items() if field.isVisible()},
                    set(shown.split()),
                )
                dialog.close()

    def test_the_shown_fields_change_with_the_shape_and_the_pattern(self):
        dialog = self._edited(Condition.TYPE_COUNT, shape=SQUARE, pattern=SOLID).dialog
        dialog.show()
        for shape, depth in (("Rectangle", True), ("Circle", False)):
            dialog._shape_combo.setCurrentText(shape)
            self.assertEqual(dialog._depth_edit.isVisible(), depth)
        for pattern, spacing in (("Vertical", True), ("Solid", False)):
            dialog._pattern_combo.setCurrentText(pattern)
            self.assertEqual(dialog._spacing_edit.isVisible(), spacing)

    def test_a_value_that_is_no_dimension_is_told_by_its_field_and_not_saved(self):
        for condition_type, field, label in (
            (Condition.TYPE_COUNT, "_height_edit", "Height"),
            (Condition.TYPE_COUNT, "_width_edit", "Width"),
            (Condition.TYPE_COUNT, "_depth_edit", "Depth"),
            (Condition.TYPE_LINEAR, "_thickness_edit2", "Thickness"),
            (Condition.TYPE_LINEAR, "_add_length_edit", "Add Length"),
            (Condition.TYPE_LINEAR, "_round_to_edit", "Round to"),
            (Condition.TYPE_AREA, "_thickness_edit", "Thickness"),
            (Condition.TYPE_AREA, "_tile1_edit", "Tile X"),
            (Condition.TYPE_AREA, "_tile2_edit", "Tile Y"),
            (Condition.TYPE_AREA, "_gap_edit", "Gap"),
        ):
            with self.subTest(field=field):
                edited = self._edited(condition_type, shape=RECTANGLE)
                getattr(edited.dialog, field).setText("wide")
                edited.dialog._apply_btn.click()
                self.assertEqual(edited.saved, [])
                edited.warning.assert_called_once()
                message = edited.warning.call_args.args[2]
                self.assertIn("wide", message)
                self.assertIn(label, message)
                self.assertTrue(edited.dialog._apply_btn.isEnabled())


class EditConditionOpenedListsAndEmptyChangesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_a_changed_elevation_alone_is_saved(self):
        for change, name, saved in (
            (
                lambda dialog: dialog._elev_value_edit.setText("6'"),
                "Wall @T 10'",
                {"name": "Wall @T 6'", "z_value": 72.0},
            ),
            (
                lambda dialog: dialog._elev_bottom_btn.click(),
                "Wall @T 10'",
                {"name": "Wall @B 10'", "is_top": False},
            ),
        ):
            with self.subTest(saved=saved):
                edited = _EditedCondition(
                    self, [_stored_condition(name=name, z_value=120.0)]
                )
                change(edited.dialog)
                self.assertTrue(edited.dialog._apply_btn.isEnabled())
                edited.dialog._ok_btn.click()
                self.assertEqual(edited.saved, [("c1", saved)])

    def test_the_number_of_a_new_condition_cannot_be_typed(self):
        for new in (True, False):
            with self.subTest(new=new):
                edited = _EditedCondition(
                    self, [_stored_condition()], flags={"new_condition": new}
                )
                self.assertEqual(edited.dialog._ref_no_edit.isReadOnly(), new)

    def test_the_slope_of_an_area_is_shown_without_its_sign(self):
        edited = _EditedCondition(
            self,
            [
                _stored_condition(
                    condition_type=Condition.TYPE_AREA, rise=-2.5, run=-12.0
                )
            ],
        )
        self.assertEqual(edited.dialog._rise_edit.text(), "2.5")
        self.assertEqual(edited.dialog._run_edit.text(), "12.0")

    def test_the_opened_lists_get_every_action_and_open_on_the_shown_entry(self):
        types = [CdnType(uid="4", name="Steel"), CdnType(uid="5", name="Steel")]
        rows = [
            BidLayer("1", "7", "Doors", True, 1),
            BidLayer("2", "7", "Walls", True, 2),
        ]
        type_actions = {
            f"condition_type_{name}": Mock(return_value=set())
            for name in (
                "save_fn",
                "save_async_fn",
                "blocked_delete_uids_fn",
                "delete_fn",
            )
        }
        layer_actions = {
            f"layer_{name}": Mock()
            for name in (
                "insert_fn",
                "delete_many_fn",
                "update_show_fn",
                "update_all_show_fn",
                "update_name_fn",
                "move_fn",
                "insert_async_fn",
                "delete_many_async_fn",
                "update_name_async_fn",
                "move_async_fn",
            )
        }
        edited = _EditedCondition(
            self,
            [_stored_condition(cdn_type_uid="5", cdn_type_name="Steel", layer_uid="2")],
            condition_type_reload_fn=lambda: list(types),
            layer_reload_fn=lambda: list(rows),
            cdn_types={row.uid: row for row in types},
            layers={row.uid: Layer(uid=row.uid, name=row.name) for row in rows},
            layer_used_uids_fn=dict,
            **type_actions,
            **layer_actions,
        )
        opened = []
        missing = []

        def look(child):
            opened.append(child.tree.currentItem().data(0, child._UID_ROLE))
            types_shown = isinstance(child, ConditionTypesDialog)
            prefix, actions = (
                ("condition_type_", type_actions)
                if types_shown
                else ("layer_", layer_actions)
            )
            missing.extend(
                name
                for name, action in actions.items()
                if getattr(child, "_" + name.removeprefix(prefix)) is not action
            )
            return QtWidgets.QDialog.DialogCode.Rejected

        with (
            patch.object(ConditionTypesDialog, "exec", look),
            patch.object(LayersDialog, "exec", look),
        ):
            edited.dialog._type_picker_btn.click()
            edited.dialog._layer_picker_btn.click()
        self.assertEqual(opened, ["5", "2"])
        self.assertEqual(missing, [])

    def test_the_type_list_opens_on_a_typed_name(self):
        types = [CdnType(uid="4", name="Brick"), CdnType(uid="5", name="Steel")]
        edited = _EditedCondition(
            self,
            [_stored_condition()],
            condition_type_reload_fn=lambda: list(types),
        )
        edited.dialog._type_edit.setText("steel")
        opened = []

        def look(child):
            opened.append(child.tree.currentItem().text(0))
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(ConditionTypesDialog, "exec", look):
            edited.dialog._type_picker_btn.click()
        self.assertEqual(opened, ["Steel"])

    def test_the_display_size_may_be_10_and_is_100_when_empty(self):
        for typed, saved in (("10", 10.0), ("", 100.0)):
            with self.subTest(typed=typed):
                edited = _EditedCondition(
                    self,
                    [
                        _stored_condition(
                            condition_type=Condition.TYPE_COUNT, display_size=150.0
                        )
                    ],
                )
                edited.dialog._display_size_edit.setText(typed)
                edited.dialog._apply_btn.click()
                self.assertEqual(edited.saved, [("c1", {"display_size": saved})])

    def test_a_queued_save_that_cannot_be_sent_leaves_the_window_usable(self):
        edited = _EditedCondition(self, [_stored_condition()], answer=False)
        edited.dialog._save_async_fn = Mock(side_effect=OSError("driver detail"))
        edited.dialog.show()
        edited.dialog._name_edit.setText("Typed")
        edited.dialog._apply_btn.click()
        edited.warning.assert_called_once()
        self.assertTrue(edited.dialog._ok_btn.isEnabled())
        edited.dialog.close()
        self.assertFalse(edited.dialog.isVisible())

    def test_a_change_that_changes_nothing_leaves_no_question_behind(self):
        edited = _EditedCondition(self, [_stored_condition()])
        edited.dialog.show()
        edited.dialog._name_edit.setText("Footing c1 ")
        edited.dialog._apply_btn.click()
        self.assertEqual(edited.saved, [])
        self.assertFalse(edited.dialog._apply_btn.isEnabled())
        edited.dialog._cancel_btn.click()
        edited.question.assert_not_called()
        self.assertFalse(edited.dialog.isVisible())

    def test_a_type_change_starts_with_the_quantities_of_the_new_type(self):
        for new_type in (Condition.TYPE_AREA, Condition.TYPE_LINEAR):
            with self.subTest(new_type=new_type):
                edited = _EditedCondition(
                    self,
                    [
                        _stored_condition(
                            condition_type=Condition.TYPE_COUNT,
                            calc_type1=1,
                            calc_type2=1,
                        )
                    ],
                )
                dialog = edited.dialog
                dialog._style_combo.setCurrentIndex(
                    dialog._style_combo.findData(new_type)
                )
                self.assertEqual(
                    [combo.currentData() for combo in dialog._qty_combos],
                    [TYPE_DEFAULTS[new_type]["calc_type1"], 0, 0],
                )


class EditConditionWindowContentTests(unittest.TestCase):
    SAME_ROW = 6
    HEAD = (
        ("Style", "_style_combo"),
        ("Type", "_type_edit"),
        ("Name", "_name_edit"),
        ("Layer", "_layer_edit"),
        ("Cond. No.", "_ref_no_edit"),
        ("Color", "_color_btn"),
        ("Pattern", "_pattern_combo"),
        ("Spacing", "_spacing_edit"),
    )
    COUNT = (
        ("Height", "_height_edit"),
        ("Width", "_width_edit"),
        ("Depth", "_depth_edit"),
        ("Display Size %", "_display_size_edit"),
        ("Shape", "_shape_combo"),
    )
    SLOPE = (("Slope", "_rise_edit"), (":", "_run_edit"))
    ROUND = (("Round to", "_round_to_edit"),)

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _shown(self, condition_type, **values):
        edited = _EditedCondition(
            self,
            [_stored_condition(condition_type=condition_type, **values)],
        )
        edited.dialog.show()
        self.app.processEvents()
        return edited

    @staticmethod
    def _place(dialog, widget):
        return widget.mapTo(dialog, widget.rect().center())

    def _label_before(self, dialog, field):
        row = self._place(dialog, field).y()
        left = field.mapTo(dialog, field.rect().topLeft()).x()
        before = [
            (label.mapTo(dialog, label.rect().topRight()).x(), label.text())
            for label in dialog.findChildren(QtWidgets.QLabel)
            if label.isVisible()
            and abs(self._place(dialog, label).y() - row) <= self.SAME_ROW
        ]
        return max(entry for entry in before if entry[0] <= left)[1]

    def test_every_field_stands_beside_its_own_label(self):
        for condition_type, general, advanced in (
            (Condition.TYPE_COUNT, self.COUNT, ()),
            (Condition.TYPE_ATTACHMENT, self.COUNT, ()),
            (
                Condition.TYPE_LINEAR,
                (
                    ("Height", "_height_edit"),
                    ("Thickness", "_thickness_edit2"),
                    *self.SLOPE,
                ),
                (*self.ROUND, ("Add Length", "_add_length_edit")),
            ),
            (
                Condition.TYPE_AREA,
                (("Thickness", "_thickness_edit"), *self.SLOPE),
                (
                    *self.ROUND,
                    ("Tile", "_tile1_edit"),
                    ("x", "_tile2_edit"),
                    ("Gap", "_gap_edit"),
                ),
            ),
        ):
            dialog = self._shown(
                condition_type, pattern=_pattern.HORIZONTAL, shape=_shape.RECTANGLE
            ).dialog
            for tab, fields in ((0, (*self.HEAD, *general)), (1, advanced)):
                dialog._tab_widget.setCurrentIndex(tab)
                self.app.processEvents()
                for label, name in fields:
                    with self.subTest(condition_type=condition_type, field=name):
                        field = getattr(dialog, name)
                        self.assertTrue(field.isVisible())
                        self.assertEqual(self._label_before(dialog, field), label)
            dialog._tab_widget.setCurrentIndex(0)
            self.app.processEvents()
            self.assertEqual(
                self._label_before(dialog, dialog._elev_top_btn), "Elevation"
            )
            for row, (quantity, unit) in enumerate(
                zip(dialog._qty_combos, dialog._uom_combos, strict=True), start=1
            ):
                self.assertEqual(
                    self._label_before(dialog, quantity), f"Quantity {row}"
                )
                self.assertEqual(self._label_before(dialog, unit), "UOM")
            dialog.close()

    def test_the_window_names_its_parts(self):
        for condition_type, groups, boxes in (
            (Condition.TYPE_COUNT, {"Properties"}, {"Display name"}),
            (
                Condition.TYPE_LINEAR,
                {"Measurement", "Properties"},
                {"Round quantity", "Drop/Run", "Trim", "Set as curved segment"},
            ),
            (
                Condition.TYPE_AREA,
                {"Measurement", "Properties"},
                {
                    "Round quantity",
                    "Grid",
                    "Display pattern while drawing",
                    "Display dimension",
                    "Display name",
                },
            ),
        ):
            with self.subTest(condition_type=condition_type):
                dialog = self._shown(condition_type).dialog
                self.assertEqual(dialog.windowTitle(), "Edit Condition Properties")
                tabs = dialog._tab_widget
                self.assertEqual(
                    [tabs.tabText(index) for index in range(tabs.count())],
                    ["General", "Advanced"],
                )

                def named(kind, dialog=dialog):
                    return {
                        widget.title() if kind is QtWidgets.QGroupBox else widget.text()
                        for widget in dialog.findChildren(kind)
                        if widget.isVisible()
                    } - {""}

                self.assertEqual(
                    named(QtWidgets.QGroupBox),
                    {"Dimensions", "Appearance", "Results", "Notes"},
                )
                self.assertLessEqual(
                    {
                        "...",
                        "Top",
                        "Bottom",
                        "Previous",
                        "Next",
                        "OK",
                        "Cancel",
                        "Apply",
                    },
                    named(QtWidgets.QPushButton),
                )
                self.assertTrue(dialog._type_picker_btn.isVisible())
                self.assertTrue(dialog._layer_picker_btn.isVisible())
                self.assertTrue(dialog._notes_edit.isVisible())
                tabs.setCurrentIndex(1)
                self.app.processEvents()
                self.assertEqual(named(QtWidgets.QGroupBox), groups)
                self.assertEqual(named(QtWidgets.QCheckBox), boxes)
                dialog.close()

    def test_every_style_pattern_and_shape_is_shown_by_its_name(self):
        for attribute, combo, names in (
            (
                "condition_type",
                "_style_combo",
                {
                    Condition.TYPE_LINEAR: "Linear",
                    Condition.TYPE_AREA: "Area",
                    Condition.TYPE_COUNT: "Count",
                    Condition.TYPE_ATTACHMENT: "Attachment",
                },
            ),
            (
                "pattern",
                "_pattern_combo",
                {
                    _pattern.NONE: "None",
                    _pattern.SOLID: "Solid",
                    _pattern.HORIZONTAL: "Horizontal",
                    _pattern.VERTICAL: "Vertical",
                    _pattern.BACKWARD_DIAG: "Backward Diagonal",
                    _pattern.FORWARD_DIAG: "Forward Diagonal",
                    _pattern.CROSSHATCH: "Crosshatch",
                    _pattern.DIAG_CROSSHATCH: "Diagonal Crosshatch",
                    _pattern.TRANSPARENT: "Transparent",
                },
            ),
            (
                "shape",
                "_shape_combo",
                {
                    _shape.SQUARE: "Square",
                    _shape.CIRCLE: "Circle",
                    _shape.TRIANGLE: "Triangle",
                    _shape.RECTANGLE: "Rectangle",
                    _shape.ELLIPSE: "Ellipse",
                    _shape.RHOMBUS: "Diamond",
                    _shape.HEXAGON: "Hexagon",
                    _shape.OCTAGON: "Octagon",
                },
            ),
        ):
            for value, name in names.items():
                with self.subTest(attribute=attribute, value=value):
                    stored = {"condition_type": Condition.TYPE_COUNT, attribute: value}
                    dialog = self._shown(**stored).dialog
                    self.assertEqual(getattr(dialog, combo).currentText(), name)
                    self.assertEqual(getattr(dialog, combo).count(), len(names))
                    dialog.close()

    def test_the_cursor_goes_to_the_refused_field(self):
        types = {uid: CdnType(uid=uid, name="Steel") for uid in ("4", "5")}
        for condition_type, name, typed in (
            (Condition.TYPE_COUNT, "_name_edit", " "),
            (Condition.TYPE_COUNT, "_elev_value_edit", "high"),
            (Condition.TYPE_COUNT, "_ref_no_edit", "x"),
            (Condition.TYPE_COUNT, "_ref_no_edit", "0"),
            (Condition.TYPE_COUNT, "_type_edit", "Steel"),
            (Condition.TYPE_COUNT, "_type_edit", "Wood"),
            (Condition.TYPE_COUNT, "_layer_edit", "Nowhere"),
            (Condition.TYPE_COUNT, "_width_edit", "wide"),
            (Condition.TYPE_COUNT, "_display_size_edit", "wide"),
            (Condition.TYPE_COUNT, "_display_size_edit", "9"),
            (Condition.TYPE_LINEAR, "_rise_edit", "x"),
            (Condition.TYPE_LINEAR, "_run_edit", "inf"),
            (Condition.TYPE_AREA, "_gap_edit", "wide"),
        ):
            with (
                self.subTest(field=name, typed=typed),
                patch(f"{_EDIT_CONDITION}.confirm_not_found", return_value=False),
            ):
                edited = _EditedCondition(
                    self,
                    [_stored_condition(condition_type=condition_type)],
                    cdn_types=types,
                    layer_reload_fn=list,
                )
                field = getattr(edited.dialog, name)
                field.setText(typed)
                edited.dialog._notes_edit.setFocus()
                edited.dialog._apply_btn.click()
                self.assertEqual(edited.saved, [])
                self.assertIs(edited.dialog.focusWidget(), field)

    def test_going_back_from_a_crane_tag_puts_the_cursor_in_the_notes(self):
        edited = _EditedCondition(
            self, [_stored_condition(condition_type=Condition.TYPE_COUNT)]
        )
        edited.dialog._notes_edit.setPlainText("[crane mast=abc]")
        edited.dialog._name_edit.setFocus()
        with patch(f"{_EDIT_CONDITION}.confirm_save_with_warnings", return_value=False):
            edited.dialog._apply_btn.click()
        self.assertEqual(edited.saved, [])
        self.assertIs(edited.dialog.focusWidget(), edited.dialog._notes_edit)

    def test_the_shown_fields_follow_a_change_of_the_type(self):
        dialog = self._shown(
            Condition.TYPE_COUNT, shape=_shape.RECTANGLE, pattern=_pattern.SOLID
        ).dialog
        count = "height width size shape"
        for condition_type, shown in (
            (Condition.TYPE_AREA, "thickness slope"),
            (Condition.TYPE_LINEAR, "height thickness2 slope"),
            (Condition.TYPE_COUNT, count),
            (Condition.TYPE_LINEAR, "height thickness2 slope"),
            (Condition.TYPE_ATTACHMENT, count),
            (Condition.TYPE_AREA, "thickness slope"),
            (Condition.TYPE_COUNT, count),
        ):
            with self.subTest(condition_type=condition_type):
                dialog._style_combo.setCurrentIndex(
                    dialog._style_combo.findData(condition_type)
                )
                fields = {
                    "height": dialog._height_edit,
                    "width": dialog._width_edit,
                    "depth": dialog._depth_edit,
                    "thickness": dialog._thickness_edit,
                    "thickness2": dialog._thickness_edit2,
                    "slope": dialog._rise_edit,
                    "size": dialog._display_size_edit,
                    "shape": dialog._shape_combo,
                }
                self.assertEqual(
                    {name for name, field in fields.items() if field.isVisible()},
                    set(shown.split()),
                )

    def test_a_window_opened_without_the_right_to_edit_is_locked_at_once(self):
        for flags, editable, navigates in (
            ({}, True, True),
            ({"has_license": False}, False, False),
            ({"read_only": True}, False, True),
        ):
            with self.subTest(flags=flags):
                dialog = _EditedCondition(
                    self,
                    [_stored_condition("c1"), _stored_condition("c2")],
                    flags=flags,
                ).dialog
                for widget in (dialog._name_edit, dialog._style_combo, dialog._ok_btn):
                    self.assertEqual(widget.isEnabled(), editable)
                self.assertEqual(dialog._next_btn.isEnabled(), navigates)


class EditConditionMoreFieldsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_a_changed_color_alone_is_saved(self):
        edited = _EditedCondition(self, [_stored_condition(color_fill=0x563412)])
        dialog = edited.dialog
        dialog._color_btn.set_color(QtGui.QColor("#abcdef"))
        dialog._color_btn.colorChanged.emit()
        self.assertTrue(dialog._apply_btn.isEnabled())
        dialog._ok_btn.click()
        self.assertEqual(edited.saved, [("c1", {"color_fill": 0xEFCDAB})])

    def test_the_display_size_ends_at_500(self):
        for typed, saved in (("500", [("c1", {"display_size": 500.0})]), ("501", [])):
            with self.subTest(typed=typed):
                edited = _EditedCondition(
                    self,
                    [
                        _stored_condition(
                            condition_type=Condition.TYPE_COUNT, display_size=150.0
                        )
                    ],
                )
                edited.dialog._display_size_edit.setText(typed)
                edited.dialog._apply_btn.click()
                self.assertEqual(edited.saved, saved)
                self.assertEqual(edited.warning.call_count, int(not saved))

    def test_the_labels_of_the_dimensions_follow_a_change_of_the_type(self):
        dialog = _EditedCondition(
            self, [_stored_condition(condition_type=Condition.TYPE_COUNT)]
        ).dialog
        dialog.show()
        group = next(
            group
            for group in dialog.findChildren(QtWidgets.QGroupBox)
            if group.title() == "Dimensions"
        )
        count = ["Display Size %", "Height", "Width"]
        linear = [":", "Height", "Slope", "Thickness"]
        area = [":", "Slope", "Thickness"]
        self.assertEqual(self._labels(group), count)
        for condition_type, labels in (
            (Condition.TYPE_AREA, area),
            (Condition.TYPE_LINEAR, linear),
            (Condition.TYPE_COUNT, count),
            (Condition.TYPE_LINEAR, linear),
            (Condition.TYPE_AREA, area),
            (Condition.TYPE_ATTACHMENT, count),
        ):
            with self.subTest(condition_type=condition_type):
                dialog._style_combo.setCurrentIndex(
                    dialog._style_combo.findData(condition_type)
                )
                self.assertEqual(self._labels(group), labels)

    @staticmethod
    def _labels(group):
        return sorted(
            label.text()
            for label in group.findChildren(QtWidgets.QLabel)
            if label.isVisible()
        )

    def test_only_a_count_or_an_attachment_shows_the_shape(self):
        for condition_type, shown in (
            (Condition.TYPE_COUNT, True),
            (Condition.TYPE_ATTACHMENT, True),
            (Condition.TYPE_LINEAR, False),
            (Condition.TYPE_AREA, False),
        ):
            with self.subTest(condition_type=condition_type):
                dialog = _EditedCondition(
                    self, [_stored_condition(condition_type=condition_type)]
                ).dialog
                dialog.show()
                self.assertEqual("Shape" in self._labels(dialog), shown)

    def test_the_window_saves_after_every_change_of_the_type(self):
        types = (
            Condition.TYPE_LINEAR,
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
            Condition.TYPE_ATTACHMENT,
        )
        for old in types:
            for new in types:
                if old == new:
                    continue
                with self.subTest(old=old, new=new):
                    edited = _EditedCondition(
                        self, [_stored_condition(condition_type=old)]
                    )
                    dialog = edited.dialog
                    dialog._style_combo.setCurrentIndex(
                        dialog._style_combo.findData(new)
                    )
                    QtCore.QCoreApplication.sendPostedEvents(
                        None, QtCore.QEvent.Type.DeferredDelete
                    )
                    dialog._name_edit.setText("Typed")
                    dialog._apply_btn.click()
                    ((_uid, saved),) = edited.saved
                    self.assertEqual(
                        (saved["name"], saved["condition_type"]), ("Typed", new)
                    )
                    self.assertFalse(dialog._apply_btn.isEnabled())

    def test_the_advanced_tab_and_the_shape_follow_a_change_of_the_type(self):
        rounding = "Round quantity"
        boxes = {
            Condition.TYPE_COUNT: {"Display name"},
            Condition.TYPE_ATTACHMENT: {"Display name"},
            Condition.TYPE_LINEAR: {
                rounding,
                "Drop/Run",
                "Trim",
                "Set as curved segment",
            },
            Condition.TYPE_AREA: {
                rounding,
                "Grid",
                "Display pattern while drawing",
                "Display dimension",
                "Display name",
            },
        }
        dialog = _EditedCondition(
            self, [_stored_condition(condition_type=Condition.TYPE_LINEAR)]
        ).dialog
        dialog.show()
        for new in (
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
            Condition.TYPE_LINEAR,
            Condition.TYPE_ATTACHMENT,
        ):
            with self.subTest(new=new):
                dialog._tab_widget.setCurrentIndex(0)
                dialog._style_combo.setCurrentIndex(dialog._style_combo.findData(new))
                QtCore.QCoreApplication.sendPostedEvents(
                    None, QtCore.QEvent.Type.DeferredDelete
                )
                self.assertEqual(
                    "Shape" in self._labels(dialog),
                    new in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT),
                )
                dialog._tab_widget.setCurrentIndex(1)
                self.app.processEvents()
                shown = [
                    box
                    for box in dialog._advanced_tab.findChildren(QtWidgets.QCheckBox)
                    if box.isVisible()
                ]
                self.assertEqual(
                    sorted(box.text() for box in shown), sorted(boxes[new])
                )
                self.assertEqual(
                    len(
                        {box.mapTo(dialog, QtCore.QPoint()).toTuple() for box in shown}
                    ),
                    len(shown),
                )

    def test_a_segment_stored_as_trimmed_and_curved_is_shown_as_trimmed(self):
        dialog = _EditedCondition(
            self,
            [
                _stored_condition(
                    condition_type=Condition.TYPE_LINEAR,
                    trim=True,
                    is_curved_segment=True,
                )
            ],
        ).dialog
        self.assertTrue(dialog._trim_check.isChecked())
        self.assertFalse(dialog._curved_check.isChecked())
        self.assertFalse(dialog._curved_check.isEnabled())
        self.assertFalse(dialog._apply_btn.isEnabled())

    def test_the_type_is_locked_for_each_condition_that_has_takeoffs(self):
        dialog = _EditedCondition(
            self,
            [_stored_condition("c1"), _stored_condition("c2")],
            has_takeoffs_fn=lambda uid: uid == "c2",
        ).dialog
        self.assertTrue(dialog._style_combo.isEnabled())
        dialog._next_btn.click()
        self.assertFalse(dialog._style_combo.isEnabled())
        dialog._prev_btn.click()
        self.assertTrue(dialog._style_combo.isEnabled())


class EditConditionSecondSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _edited(self, **values):
        options = values.pop("options", {})
        return _EditedCondition(self, [_stored_condition(**values)], **options)

    def test_going_back_to_the_first_text_after_a_save_is_saved_too(self):
        edited = self._edited(name="First")
        edited.dialog._name_edit.setText("Second")
        edited.dialog._apply_btn.click()
        edited.dialog._conditions_map["c1"].name = "Second"
        edited.dialog._name_edit.setText("First")
        self.assertTrue(edited.dialog._apply_btn.isEnabled())
        edited.dialog._ok_btn.click()
        self.assertEqual(
            edited.saved, [("c1", {"name": "Second"}), ("c1", {"name": "First"})]
        )

    def test_the_type_and_the_quantities_still_work_after_a_save(self):
        edited = self._edited(
            condition_type=Condition.TYPE_LINEAR, calc_type1=1, uom1=2
        )
        dialog = edited.dialog
        dialog._name_edit.setText("Typed")
        dialog._apply_btn.click()
        dialog._qty_combos[0].setCurrentText("Segment count")
        self.assertEqual(dialog._uom_combos[0].currentText(), "EA")
        self.assertTrue(dialog._apply_btn.isEnabled())
        dialog._style_combo.setCurrentIndex(
            dialog._style_combo.findData(Condition.TYPE_COUNT)
        )
        self.assertIsNone(dialog._trim_check)
        self.assertEqual(dialog._qty_combos[0].currentData(), 23)

    def test_unknown_stored_values_stay_shown_and_unsaved_after_a_save(self):
        edited = self._edited(condition_type=7, calc_type1=11, uom1=5)
        dialog = edited.dialog
        for notes in ("one", "two"):
            dialog._notes_edit.setPlainText(notes)
            dialog._apply_btn.click()
            self.assertEqual(edited.saved.pop(), ("c1", {"notes": notes}))
            self.assertEqual(dialog._style_combo.currentText(), "Unknown (7)")
            self.assertEqual(dialog._qty_combos[0].currentText(), "Unknown (11)")

    def test_a_stored_unit_the_quantity_does_not_offer_is_not_saved_again(self):
        edited = self._edited(
            condition_type=Condition.TYPE_LINEAR, calc_type1=1, uom1=0
        )
        edited.dialog._notes_edit.setPlainText("edited")
        edited.dialog._apply_btn.click()
        self.assertEqual(edited.saved, [("c1", {"notes": "edited"})])

    def test_a_known_quantity_adds_no_unknown_entry(self):
        combo = self._edited(
            condition_type=Condition.TYPE_LINEAR, calc_type1=1, uom1=2
        ).dialog._qty_combos[0]
        names = [combo.itemText(row) for row in range(combo.count())]
        self.assertEqual([name for name in names if "Unknown" in name], [])
        self.assertEqual(combo.currentText(), "Length")

    def test_a_stored_zero_is_shown_as_an_empty_field(self):
        for condition_type, names in (
            (Condition.TYPE_COUNT, ("_display_size_edit",)),
            (Condition.TYPE_LINEAR, ("_rise_edit", "_run_edit")),
            (Condition.TYPE_AREA, ("_rise_edit", "_run_edit")),
        ):
            dialog = self._edited(
                condition_type=condition_type, display_size=0.0, rise=0.0, run=0.0
            ).dialog
            for name in names:
                with self.subTest(condition_type=condition_type, field=name):
                    self.assertEqual(getattr(dialog, name).text(), "")

    def test_the_type_is_shown_by_its_name_in_the_list(self):
        dialog = self._edited(
            cdn_type_uid="5",
            cdn_type_name="Old name",
            options={"cdn_types": {"5": CdnType(uid="5", name="Steel")}},
        ).dialog
        self.assertEqual(dialog._type_edit.text(), "Steel")

    def test_a_typed_type_nobody_has_is_never_taken_for_the_only_listed_one(self):
        save = Mock(return_value={"new_condition_type": "9"})
        edited = self._edited(
            options={
                "cdn_types": {"5": CdnType(uid="5", name="Steel")},
                "condition_type_save_fn": save,
                "condition_type_reload_fn": list,
            }
        )
        edited.dialog._type_edit.setText(" Wood ")
        with patch(f"{_EDIT_CONDITION}.confirm_not_found", return_value=True) as asked:
            edited.dialog._apply_btn.click()
        asked.assert_called_once_with(edited.dialog, "Wood")
        save.assert_called_once_with(
            {
                "new": [{"uid": "new_condition_type", "name": "Wood"}],
                "updated": [],
                "deleted_uids": [],
            }
        )
        self.assertEqual(edited.saved, [("c1", {"cdn_type_uid": "9"})])

    def test_a_closed_list_window_is_removed(self):
        dialog = self._edited(
            options={
                "condition_type_reload_fn": list,
                "layer_reload_fn": lambda: [BidLayer("1", "7", "Walls", True, 1)],
                "layer_used_uids_fn": dict,
            }
        ).dialog
        for button, kind in (
            ("_type_picker_btn", ConditionTypesDialog),
            ("_layer_picker_btn", LayersDialog),
        ):
            with self.subTest(kind=kind.__name__):
                opened = []

                def look(child, opened=opened):
                    opened.append(child.isWindow())
                    return QtWidgets.QDialog.DialogCode.Rejected

                with patch.object(kind, "exec", look):
                    getattr(dialog, button).click()
                self.assertEqual(opened, [True])
                QtCore.QCoreApplication.sendPostedEvents(
                    None, QtCore.QEvent.Type.DeferredDelete
                )
                self.assertEqual(dialog.findChildren(kind), [])

    def test_a_refused_type_or_layer_stops_the_other_changes_too(self):
        for name in ("_type_edit", "_layer_edit"):
            with (
                self.subTest(field=name),
                patch(f"{_EDIT_CONDITION}.confirm_not_found", return_value=False),
            ):
                edited = self._edited(
                    cdn_type_uid="5",
                    layer_uid="1",
                    options={
                        "cdn_types": {"5": CdnType(uid="5", name="Steel")},
                        "layers": {"1": Layer("1", "Walls")},
                        "layer_reload_fn": lambda: [
                            BidLayer("1", "7", "Walls", True, 1)
                        ],
                    },
                )
                edited.dialog._name_edit.setText("Typed")
                getattr(edited.dialog, name).setText("Nowhere")
                edited.dialog._ok_btn.click()
                self.assertEqual(edited.saved, [])
                self.assertTrue(edited.dialog._apply_btn.isEnabled())

    def test_a_picked_layer_that_is_gone_again_is_told(self):
        rows = [
            BidLayer("1", "7", "Walls", True, 1),
            BidLayer("2", "7", "Roof", True, 2),
        ]
        edited = self._edited(
            layer_uid="1", options={"layer_reload_fn": lambda: list(rows)}
        )
        dialog = edited.dialog

        def pick(child):
            child.tree.setCurrentItem(
                next(
                    item
                    for item in map(
                        child.tree.topLevelItem, range(child.tree.topLevelItemCount())
                    )
                    if item.data(0, child._UID_ROLE) == "2"
                )
            )
            child.btn_select.click()
            return child.result()

        def delete_it(_child):
            rows.pop()
            return QtWidgets.QDialog.DialogCode.Rejected

        for action in (pick, delete_it):
            with patch.object(LayersDialog, "exec", action):
                dialog._layer_picker_btn.click()
        self.assertEqual(dialog._layer_edit.text(), "Roof")
        dialog._apply_btn.click()
        edited.warning.assert_called_once()
        self.assertIn("Roof", edited.warning.call_args.args[2])
        self.assertEqual(edited.saved, [])

    def test_previous_is_off_again_on_the_first_condition(self):
        dialog = _EditedCondition(
            self, [_stored_condition("c1"), _stored_condition("c2")]
        ).dialog
        dialog._next_btn.click()
        self.assertTrue(dialog._prev_btn.isEnabled())
        dialog._prev_btn.click()
        self.assertFalse(dialog._prev_btn.isEnabled())
        self.assertTrue(dialog._next_btn.isEnabled())

    def test_the_spacing_label_follows_the_pattern(self):
        dialog = self._edited(pattern=SOLID).dialog
        dialog.show()
        for pattern, shown in (("Vertical", True), ("Solid", False)):
            dialog._pattern_combo.setCurrentText(pattern)
            self.assertEqual(dialog._spacing_label.isVisible(), shown)

    def test_a_type_change_keeps_what_both_types_have(self):
        for old, new, stored in (
            (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT, {"shape": ELLIPSE}),
            (Condition.TYPE_ATTACHMENT, Condition.TYPE_COUNT, {"shape": ELLIPSE}),
            (Condition.TYPE_LINEAR, Condition.TYPE_AREA, {"round_up": 24.0}),
            (Condition.TYPE_AREA, Condition.TYPE_LINEAR, {"round_up": 24.0}),
        ):
            with self.subTest(old=old, new=new):
                edited = self._edited(
                    condition_type=old, round_quantity=True, display_name=True, **stored
                )
                dialog = edited.dialog
                dialog._style_combo.setCurrentIndex(dialog._style_combo.findData(new))
                if "shape" in stored:
                    self.assertEqual(dialog._shape_combo.currentText(), "Ellipse")
                    self.assertTrue(dialog._display_name_check.isChecked())
                else:
                    self.assertTrue(dialog._round_qty_check.isChecked())
                    self.assertEqual(dialog._round_to_edit.text(), "2' 0\"")
                dialog._apply_btn.click()
                ((_uid, saved),) = edited.saved
                self.assertFalse(saved.keys() & {"shape", "round_up", "round_quantity"})

    def test_a_type_change_empties_the_sizes_of_the_old_type(self):
        stored = {"height": 24.0, "rise": 2.5, "run": 12.0}
        count = {**stored, "depth": 6.0, "display_size": 150.0}
        slope = {"_rise_edit": "", "_run_edit": ""}
        block = {"_height_edit": "", "_depth_edit": "", "_display_size_edit": "100"}
        for old, new, values, shown, changes in (
            (
                Condition.TYPE_LINEAR,
                Condition.TYPE_AREA,
                stored,
                slope,
                {"rise": 0.0, "run": 0.0},
            ),
            (
                Condition.TYPE_AREA,
                Condition.TYPE_LINEAR,
                stored,
                {**slope, "_height_edit": ""},
                {"rise": 0.0, "run": 0.0, "height": 0.0},
            ),
            (
                Condition.TYPE_COUNT,
                Condition.TYPE_LINEAR,
                {"height": 24.0},
                {"_height_edit": ""},
                {"height": 0.0},
            ),
            (
                Condition.TYPE_COUNT,
                Condition.TYPE_ATTACHMENT,
                count,
                block,
                {"height": 0.0, "depth": 0.0, "display_size": 100.0},
            ),
        ):
            with self.subTest(old=old, new=new):
                edited = self._edited(condition_type=old, **values)
                dialog = edited.dialog
                dialog._style_combo.setCurrentIndex(dialog._style_combo.findData(new))
                self.assertEqual(
                    {name: getattr(dialog, name).text() for name in shown}, shown
                )
                dialog._apply_btn.click()
                ((_uid, saved),) = edited.saved
                self.assertEqual({name: saved.get(name) for name in changes}, changes)

    def test_a_count_made_again_starts_as_a_square_without_depth(self):
        dialog = self._edited(condition_type=Condition.TYPE_COUNT, shape=ELLIPSE).dialog
        dialog.show()
        self.assertTrue(dialog._depth_edit.isVisible())
        for new in (Condition.TYPE_LINEAR, Condition.TYPE_COUNT):
            dialog._style_combo.setCurrentIndex(dialog._style_combo.findData(new))
        self.assertEqual(dialog._shape_combo.currentText(), "Square")
        self.assertFalse(dialog._depth_edit.isVisible())

    def test_a_count_made_an_area_does_not_round(self):
        edited = self._edited(condition_type=Condition.TYPE_COUNT)
        dialog = edited.dialog
        dialog._style_combo.setCurrentIndex(
            dialog._style_combo.findData(Condition.TYPE_AREA)
        )
        self.assertFalse(dialog._round_qty_check.isChecked())
        dialog._apply_btn.click()
        ((_uid, saved),) = edited.saved
        self.assertNotIn("round_quantity", saved)

    def test_a_new_quantity_starts_with_its_first_unit(self):
        dialog = self._edited(condition_type=Condition.TYPE_LINEAR, calc_type2=0).dialog
        dialog._qty_combos[1].setCurrentText("Length")
        self.assertEqual(dialog._uom_combos[1].currentText(), "LF")

    def test_a_typed_slope_keeps_its_sign_on_a_linear_condition_only(self):
        for condition_type, saved in (
            (Condition.TYPE_LINEAR, {"rise": -3.0, "run": -10.0}),
            (Condition.TYPE_AREA, {"rise": 3.0, "run": 10.0}),
        ):
            with self.subTest(condition_type=condition_type):
                edited = self._edited(condition_type=condition_type)
                edited.dialog._rise_edit.setText("-3")
                edited.dialog._run_edit.setText("-10")
                edited.dialog._apply_btn.click()
                self.assertEqual(edited.saved, [("c1", saved)])

    def test_a_crane_tag_changed_on_a_count_asks_nothing(self):
        edited = self._edited(condition_type=Condition.TYPE_COUNT, notes="[crane]")
        edited.dialog._notes_edit.setPlainText("[crane mast=30]")
        with patch(f"{_EDIT_CONDITION}.confirm_save_with_warnings") as asked:
            edited.dialog._apply_btn.click()
        asked.assert_not_called()
        self.assertEqual(edited.saved, [("c1", {"notes": "[crane mast=30]"})])

    def test_a_failed_save_without_a_reason_is_told_too(self):
        for queued in (False, True):
            with self.subTest(queued=queued):
                failed = UpdateConditionResultDto(success=False, error=None)
                edited = self._edited(
                    options={
                        "queued": queued,
                        "save_fn": lambda _uid, _dto, failed=failed: failed,
                    }
                )
                edited.dialog._name_edit.setText("Typed")
                edited.dialog._apply_btn.click()
                if queued:
                    edited.answers.pop()(failed)
                edited.warning.assert_called_once_with(
                    edited.dialog,
                    texts.EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED,
                    texts.EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_SAVE_CONDITION,
                )

    def test_a_queued_save_before_previous_shows_that_condition_once_stored(self):
        edited = _EditedCondition(
            self,
            [_stored_condition("c1"), _stored_condition("c2")],
            answer=True,
            queued=True,
        )
        dialog = edited.dialog
        dialog._next_btn.click()
        dialog._name_edit.setText("Typed")
        dialog._prev_btn.click()
        self.assertEqual(edited.navigated, ["c2"])
        edited.answers.pop()(UpdateConditionResultDto(success=True))
        self.assertEqual(edited.saved, [("c2", {"name": "Typed"})])
        self.assertEqual(edited.navigated, ["c2", "c1"])
        self.assertEqual(dialog._name_edit.text(), "Footing c1")

    def test_a_single_condition_offers_no_previous_and_no_next(self):
        dialog = self._edited().dialog
        for enabled in (True, False, True):
            dialog.set_interactive(enabled)
            self.assertFalse(dialog._prev_btn.isEnabled())
            self.assertFalse(dialog._next_btn.isEnabled())

    def test_a_choice_after_the_window_was_closed_changes_nothing(self):
        dialog = self._edited(options={"condition_type_reload_fn": list}).dialog
        dialog.show()

        def choose(_child):
            dialog.close()
            return QtWidgets.QDialog.DialogCode.Accepted

        with (
            patch.object(ConditionTypesDialog, "exec", choose),
            patch.object(ConditionTypesDialog, "selected_uid", lambda _self: "5"),
            patch.object(ConditionTypesDialog, "selected_name", lambda _self: "Late"),
        ):
            dialog._type_picker_btn.click()
        self.assertEqual(dialog._type_edit.text(), "")


class EditConditionRemainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _edited(self, *, options=None, **values):
        return _EditedCondition(self, [_stored_condition(**values)], **(options or {}))

    def test_the_window_can_be_locked_after_a_list_was_closed(self):
        for button, kind in (
            ("_type_picker_btn", ConditionTypesDialog),
            ("_layer_picker_btn", LayersDialog),
        ):
            with self.subTest(kind=kind.__name__):
                dialog = self._edited(
                    options={"condition_type_reload_fn": list, "layer_reload_fn": list}
                ).dialog
                with patch.object(
                    kind,
                    "exec",
                    lambda _child: QtWidgets.QDialog.DialogCode.Rejected,
                ):
                    getattr(dialog, button).click()
                QtCore.QCoreApplication.sendPostedEvents(
                    None, QtCore.QEvent.Type.DeferredDelete
                )
                for enabled in (False, True):
                    dialog.set_interactive(enabled)
                    self.assertEqual(dialog._name_edit.isEnabled(), enabled)

    def test_stored_notes_that_cannot_be_typed_do_not_stop_another_change(self):
        edited = self._edited(notes="10 \u03a9")
        edited.dialog._name_edit.setText("Typed")
        with patch(
            "ost_visualizer.presentation.utils.annotation_text_refusal.show_warning"
        ) as warning:
            edited.dialog._apply_btn.click()
        warning.assert_not_called()
        self.assertEqual(edited.saved, [("c1", {"name": "Typed"})])

    def test_an_area_with_a_wrong_round_to_is_not_saved(self):
        edited = self._edited(condition_type=Condition.TYPE_AREA)
        edited.dialog._name_edit.setText("Typed")
        edited.dialog._round_to_edit.setText("wide")
        edited.dialog._apply_btn.click()
        edited.warning.assert_called_once()
        self.assertIn("Round to", edited.warning.call_args.args[2])
        self.assertEqual(edited.saved, [])

    def test_ok_closes_the_window_when_the_change_changes_nothing(self):
        edited = self._edited()
        edited.dialog.show()
        edited.dialog._name_edit.setText("Footing c1 ")
        edited.dialog._ok_btn.click()
        self.assertEqual(edited.saved, [])
        self.assertFalse(edited.dialog.isVisible())

    def test_a_rectangle_picked_after_a_type_change_asks_for_its_depth(self):
        dialog = self._edited(condition_type=Condition.TYPE_LINEAR).dialog
        dialog.show()
        dialog._style_combo.setCurrentIndex(
            dialog._style_combo.findData(Condition.TYPE_COUNT)
        )
        dialog._shape_combo.setCurrentText("Rectangle")
        self.assertTrue(dialog._depth_edit.isVisible())
        labels = {
            label.text()
            for label in dialog.findChildren(QtWidgets.QLabel)
            if label.isVisible()
        }
        self.assertIn("Depth", labels)
        self.assertNotIn("Slope", labels)

    def test_the_opened_layers_know_what_uses_each_of_them(self):
        dialog = self._edited(
            options={
                "layer_reload_fn": lambda: [BidLayer("7", "7", "Walls", True, 1)],
                "layer_used_uids_fn": lambda: UsedItems({"7": "conditions"}),
            }
        ).dialog
        used = []

        def look(child):
            used.append(child._used_uids_fn().users)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(LayersDialog, "exec", look):
            dialog._layer_picker_btn.click()
        self.assertEqual(used, [{"7": "conditions"}])

    def test_both_list_buttons_carry_their_dots(self):
        dialog = self._edited().dialog
        self.assertEqual(dialog._type_picker_btn.text(), "...")
        self.assertEqual(dialog._layer_picker_btn.text(), "...")

    def test_a_crane_tag_that_never_showed_a_crane_is_not_said_to_lose_it(self):
        edited = self._edited(condition_type=Condition.TYPE_LINEAR, notes="[crane]")
        combo = edited.dialog._style_combo
        combo.setCurrentIndex(combo.findData(Condition.TYPE_AREA))
        with patch(
            "ost_visualizer.presentation.dialogs.edit_condition_dialog"
            ".confirm_save_with_warnings",
            return_value=True,
        ) as prompt:
            edited.dialog._apply_btn.click()
        (warning,) = prompt.call_args.args[2]
        self.assertIn("only count conditions", warning)
        self.assertEqual(edited.saved[0][1]["condition_type"], Condition.TYPE_AREA)
