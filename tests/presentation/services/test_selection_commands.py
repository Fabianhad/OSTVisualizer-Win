import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6 import QtGui, QtWidgets

from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.domain.entities.annotation import (
    BidAnnotation,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.services.annotation_history import (
    AnnotationHistoryBinding,
)
from ost_visualizer.presentation.services.selection_commands import (
    DeleteAnnotationsCommand,
    InsertAnnotationsCommand,
    PasteAnnotationsCommand,
)
from ost_visualizer.presentation.services.undo_redo_service import (
    AnnotationHistoryTarget,
    UndoRedoService,
)
from ost_visualizer.presentation.utils.annotation_defaults import (
    apply_config_owned_annotation_defaults,
    set_annotation_style_for_tool,
)


def _command_annotation_history(uids, kind="rect"):

    data = FakeProjectData()
    bid_ref = BidRef("bid.mdb", "7")
    undo = UndoRedoService()
    undo.set_active_bid(bid_ref)
    return AnnotationHistoryBinding(
        data,
        undo,
        bid_ref,
        {
            (uid, kind): AnnotationHistoryTarget(bid_ref, "p1", kind, uid)
            for uid in uids
        },
    )


def _rect_annotation(uid: str) -> BidAnnotation:
    return BidAnnotation(
        uid=uid,
        annotation_type="rect",
        page_uid="p1",
        position=[1.0, 2.0, 3.0, 4.0],
    )


class FakeProjectData:
    def __init__(self):
        self.added_takeoffs = []
        self.takeoffs = {}
        self.extras = {}
        self.named_view_updates = []
        self.annotations = []
        self.added_annotations = []
        self.removed_annotation_uids = []
        self.annotation_layer_uid = "annotation-layer"
        self.page_names = {"p1": "Page 1"}
        self.pages = {
            "p1": SimpleNamespace(
                uid="p1",
                overlay_rect=None,
                scale_factor1=1.0,
                scale_factor2=1.0,
            ),
            "9": SimpleNamespace(
                uid="9",
                overlay_rect=None,
                scale_factor1=1.0,
                scale_factor2=1.0,
            ),
        }
        self.conditions = {
            "42": Condition(
                uid="42", layer_visible=True, condition_type=Condition.TYPE_AREA
            ),
            "c1": Condition(
                uid="c1", layer_visible=True, condition_type=Condition.TYPE_AREA
            ),
        }

    def add_takeoffs(self, takeoffs, extras=None):
        self.added_takeoffs.extend(takeoffs)
        for takeoff in takeoffs:
            self.takeoffs[takeoff.uid] = takeoff
        self.extras.update(extras or {})

    def add_transient_takeoffs(self, takeoffs):
        self.add_takeoffs(takeoffs)

    def get_current_bid_file_path(self):
        return "bid.mdb"

    def get_current_bid_ref(self):
        return BidRef(file_path="bid.mdb", bid_uid="7")

    def get_page(self, page_uid):
        return self.pages.get(page_uid)

    def get_takeoff(self, uid):
        return self.takeoffs.get(uid)

    def get_all_takeoffs(self):
        return list(self.takeoffs.values())

    def get_takeoff_extras(self, uid):
        return self.extras.get(uid, {})

    def get_bid_conditions(self):
        return dict(self.conditions)

    def get_condition_uids_for_takeoffs(self, uids):
        wanted = {str(uid) for uid in uids if uid}
        result = []
        for takeoff in self.takeoffs.values():
            if takeoff.uid in wanted and takeoff.condition_uid not in result:
                result.append(takeoff.condition_uid)
        return result

    def update_takeoffs_area(self, uids, area_uid):
        page_uids = []
        for uid in uids:
            takeoff = self.takeoffs.get(uid)
            if takeoff is None:
                continue
            takeoff.area_uid = str(area_uid or "0")
            if takeoff.page_uid not in page_uids:
                page_uids.append(takeoff.page_uid)
        return page_uids

    def update_takeoffs_condition(self, uids, condition_uid):
        page_uids = []
        for uid in uids:
            takeoff = self.takeoffs.get(uid)
            if takeoff is None:
                continue
            takeoff.condition_uid = str(condition_uid)
            if takeoff.page_uid not in page_uids:
                page_uids.append(takeoff.page_uid)
        return page_uids

    def update_takeoffs_negative(self, uids, is_negative):
        page_uids = []
        for uid in uids:
            takeoff = self.takeoffs.get(uid)
            if takeoff is None:
                continue
            takeoff.is_negative = bool(is_negative)
            if takeoff.page_uid not in page_uids:
                page_uids.append(takeoff.page_uid)
        return page_uids

    def update_takeoff_curve(self, uid, position, curve):
        takeoff = self.takeoffs.get(uid)
        if takeoff is None:
            return []
        takeoff.position = list(position)
        takeoff.curve = int(curve)
        return [takeoff.page_uid]

    def update_takeoff_positions(self, positions):
        page_uids = []
        for uid, position in positions:
            if uid not in self.takeoffs:
                continue
            takeoff = self.takeoffs[uid]
            takeoff.position = list(position)
            if takeoff.page_uid not in page_uids:
                page_uids.append(takeoff.page_uid)
        return page_uids

    def update_takeoff_rotations(self, rotations):
        page_uids = []
        for uid, rotation in rotations:
            takeoff = self.takeoffs[uid]
            takeoff.rotation = rotation
            if takeoff.page_uid not in page_uids:
                page_uids.append(takeoff.page_uid)
        return page_uids

    def update_takeoff_text_properties(self, updates):
        page_uids = []
        for uid, properties in updates:
            takeoff = self.takeoffs[uid]
            for key, value in properties.items():
                if key == "dimension_font_name":
                    takeoff.dimension_font_name = str(value)
                elif key == "dimension_font_color":
                    takeoff.dimension_font_color = int(value)
                elif key == "dimension_font_size":
                    takeoff.dimension_font_size = int(value)
                elif key == "dimension_font_bold":
                    takeoff.dimension_font_bold = bool(value)
                elif key == "dimension_font_italic":
                    takeoff.dimension_font_italic = bool(value)
                elif key == "dimension_font_underline":
                    takeoff.dimension_font_underline = bool(value)
                elif key == "name_font_name":
                    takeoff.name_font_name = str(value)
                elif key == "name_font_color":
                    takeoff.name_font_color = int(value)
                elif key == "name_font_size":
                    takeoff.name_font_size = int(value)
                elif key == "name_font_bold":
                    takeoff.name_font_bold = bool(value)
                elif key == "name_font_italic":
                    takeoff.name_font_italic = bool(value)
                elif key == "name_font_underline":
                    takeoff.name_font_underline = bool(value)
            if takeoff.page_uid not in page_uids:
                page_uids.append(takeoff.page_uid)
        return page_uids

    def update_named_view_names(self, updates):
        self.named_view_updates.extend(list(updates))
        return []

    def add_annotations(self, annotations):
        self.added_annotations.extend(annotations)
        replacement_keys = {
            (str(annotation.uid), str(annotation.annotation_type))
            for annotation in annotations
        }
        self.annotations = [
            annotation
            for annotation in self.annotations
            if (str(annotation.uid), str(annotation.annotation_type))
            not in replacement_keys
        ]
        self.annotations.extend(annotations)

    def remove_annotations_by_keys(self, annotation_keys):
        page_uids = []
        wanted = {
            (str(uid), str(annotation_type)) for uid, annotation_type in annotation_keys
        }
        self.removed_annotation_uids.extend(uid for uid, _type in annotation_keys)
        kept = []
        for annotation in self.annotations:
            key = (str(annotation.uid), str(annotation.annotation_type))
            if key not in wanted:
                kept.append(annotation)
                continue
            if annotation.page_uid not in page_uids:
                page_uids.append(annotation.page_uid)
        self.annotations = kept
        return page_uids

    def update_annotation_positions(self, positions):
        page_uids = []
        for uid, annotation_type, position in positions:
            for annotation in self.annotations:
                if (
                    annotation.uid == uid
                    and annotation.annotation_type == annotation_type
                ):
                    annotation.position = list(position)
                    if annotation.page_uid not in page_uids:
                        page_uids.append(annotation.page_uid)
        return page_uids

    def update_annotation_text_properties(self, updates):
        page_uids = []
        for uid, annotation_type, properties in updates:
            for annotation in self.annotations:
                if (
                    annotation.uid == uid
                    and annotation.annotation_type == annotation_type
                ):
                    annotation.properties.update(dict(properties))
                    if annotation.page_uid not in page_uids:
                        page_uids.append(annotation.page_uid)
        return page_uids

    def update_annotation_styles(self, updates):
        page_uids = []
        for uid, annotation_type, style in updates:
            for annotation in self.annotations:
                if (
                    annotation.uid == uid
                    and annotation.annotation_type == annotation_type
                ):
                    if "Color" in style:
                        annotation.color = style["Color"]
                    if "Width" in style:
                        annotation.width = float(style["Width"])
                    if annotation.page_uid not in page_uids:
                        page_uids.append(annotation.page_uid)
        return page_uids

    def remove_takeoffs(self, uids):
        page_uids = []
        for uid in uids:
            takeoff = self.takeoffs.pop(uid, None)
            if takeoff and takeoff.page_uid not in page_uids:
                page_uids.append(takeoff.page_uid)
        return page_uids

    def find_hotlinks_targeting(self, uids):
        target_uids = {str(uid) for uid in uids}
        return [
            annotation
            for annotation in self.annotations
            if annotation.is_hotlink
            and annotation.hotlink_target_view_uid in target_uids
        ]

    def get_all_annotations(self):
        return list(self.annotations)

    def get_annotation_layer_uid(self):
        return self.annotation_layer_uid

    def get_bid_annotation_layer_uid(self, _bid_ref):
        return self.annotation_layer_uid

    def get_page_name(self, page_uid):
        return self.page_names.get(page_uid, "")


class FakePlanView:
    def __init__(self, data=None):
        self._is_cleaning_up = False
        self.selected = set()
        self.selection_revision = 0
        self.tool_revision = 0
        self.clears = 0
        self.data = data
        self.current_page_uid = "p1"
        self.snap_increments = 1.0
        self.intelligent_paste_enabled = True
        self.cancel_place_mode_calls = 0
        self.paste_backout_calls = []
        self.mouse_ost_position = (100.0, 200.0)
        self.intelligent_paste_calls = []
        self.intelligent_paste_pasted_anchors = []
        self.annotation_key_map = {}
        self.annotations = {}
        self.restored_positions = []
        self.restored_rotations = []
        self.restored_condition_text_properties = []
        self.restored_text_properties = []
        self.restored_annotation_styles = []
        self.activated_annotations = []
        self.named_view_name_validator = None
        self.placement_flow = []
        self.pending_mutation_uids = set()
        self.geometry_lease_pending = set()
        self.geometry_lease_granted = set()
        self.projected_overlay_rects = []
        self.clipboard_changed = SimpleNamespace(emit=lambda: None)

    def set_selected_uids(self, uids):
        if self.selected != set(uids):
            self.selection_revision += 1
        self.selected = set(uids)

    def begin_deferred_selection(self):
        self.selection_revision += 1
        return self.selection_revision

    def get_selected_uids(self):
        return set(self.selected)

    def clear_selection(self):
        self.clears += 1
        self.set_selected_uids(set())

    def get_takeoff(self, uid):
        if self.data is None:
            return None
        return self.data.get_takeoff(uid)

    def get_annotation(self, uid):
        return self.annotations.get(uid)

    def find_annotation_keys_by_uid_type(self, uid_type_set):
        return {
            self.annotation_key_map[(uid, ann_type)]
            for uid, ann_type in uid_type_set
            if (uid, ann_type) in self.annotation_key_map
        }

    def restore_flushed_positions(self, takeoff_changes, ann_changes):
        self.restored_positions.append((list(takeoff_changes), list(ann_changes)))

    def restore_flushed_rotations(self, rotation_changes):
        self.restored_rotations.append(list(rotation_changes))

    def restore_condition_text_properties(self, changes):
        self.restored_condition_text_properties.append(list(changes))

    def restore_annotation_text_properties(self, changes):
        self.restored_text_properties.append(list(changes))

    def restore_annotation_styles(self, changes):
        self.restored_annotation_styles.append(list(changes))

    def cancel_place_mode(self):
        self.placement_flow.append("cancel_place_mode")
        self.cancel_place_mode_calls += 1

    def activate_annotation_placement(self, annotation_type):
        self.placement_flow.append(f"activate_annotation_placement:{annotation_type}")
        self.activated_annotations.append(annotation_type)
        return True

    def set_named_view_name_validator(self, validator):
        self.named_view_name_validator = validator

    def begin_paste_backout(
        self, holes, extras_by_uid, source_bid_uid, *, conditions=None
    ):
        self.paste_backout_calls.append((holes, extras_by_uid, source_bid_uid))

    def current_mouse_ost_position(self):
        return self.mouse_ost_position

    def mark_intelligent_paste_drag_pending(
        self, pasted_uids, source_anchor_ost, pasted_anchor_ost=None
    ):
        self.intelligent_paste_calls.append((list(pasted_uids), source_anchor_ost))
        self.intelligent_paste_pasted_anchors.append(pasted_anchor_ost)
        return True

    def project_overlay_rect(self, page_uid, overlay_rect):
        self.projected_overlay_rects.append((page_uid, overlay_rect))
        return True

    def get_coordinate_system(self):
        def parse_position(position):
            return list(position)

        return SimpleNamespace(parse_position=parse_position)

    def set_pending_mutation_uids(self, uids):
        self.pending_mutation_uids = set(uids)

    def set_geometry_edit_lease_pending(self, uids):
        self.geometry_lease_pending = set(uids)
        self.geometry_lease_granted = set()

    def set_geometry_edit_lease_granted(self, uids):
        self.geometry_lease_pending = set()
        self.geometry_lease_granted = set(uids)

    def disable_geometry_edit_leasing(self):
        self.geometry_lease_pending = set()
        self.geometry_lease_granted = set()


class FakeAnnotationWriteService:
    def __init__(self):
        self.position_calls = []
        self.text_property_calls = []
        self.style_calls = []
        self.insert_calls = []
        self.delete_calls = []
        self.next_uids = ["ann-1"]

    def save_annotation_positions(
        self, db_path, positions, publish_database_refreshed_after_write=True
    ):
        self.position_calls.append(
            (db_path, positions, publish_database_refreshed_after_write)
        )
        return True

    def save_annotation_text_properties(
        self, db_path, updates, publish_database_refreshed_after_write=True
    ):
        self.text_property_calls.append(
            (db_path, updates, publish_database_refreshed_after_write)
        )
        return True

    def save_annotation_styles(
        self, db_path, updates, publish_database_refreshed_after_write=True
    ):
        self.style_calls.append(
            (db_path, updates, publish_database_refreshed_after_write)
        )
        return True

    def insert_annotations(
        self,
        db_path,
        bid_uid,
        specs,
        ref_remap=None,
        publish_database_refreshed_after_write=True,
    ):
        self.insert_calls.append(
            (
                db_path,
                bid_uid,
                specs,
                ref_remap,
                publish_database_refreshed_after_write,
            )
        )
        return list(self.next_uids[: len(specs)])

    def delete_annotations(
        self, db_path, annotation_keys, publish_database_refreshed_after_write=True
    ):
        self.delete_calls.append(
            (db_path, annotation_keys, publish_database_refreshed_after_write)
        )
        return True


class SelectionCommandIdentityTests(unittest.TestCase):
    def test_annotation_restore_rejects_incomplete_authoritative_result(self):
        saved = [_rect_annotation("old-1"), _rect_annotation("old-2")]
        plan_view = SimpleNamespace(
            find_annotation_keys_by_uid_type=lambda _uids: self.fail(
                "Incomplete results must not be projected"
            ),
            set_selected_uids=lambda _uids: self.fail(
                "Incomplete results must not be selected"
            ),
        )
        history = _command_annotation_history(["old-1", "old-2"])
        command = DeleteAnnotationsCommand(
            history=history,
            saved_annotations=saved,
            bid_ref=BidRef("bid.mdb", "7"),
            plan_view=plan_view,
            insert_saved_annotations_fn=lambda _bid_ref, _saved: [saved[0]],
            delete_saved_annotations_fn=lambda _db_path, _saved: True,
        )
        with (
            mock.patch.object(
                history,
                "rebind",
                side_effect=lambda _uids: self.fail(
                    "Incomplete results must not rebind history identities"
                ),
            ),
            self.assertRaisesRegex(
                ValueError, "returned 1 annotations for 2 requested"
            ),
        ):
            command.undo()

    def test_annotation_restore_with_no_restored_rows_reports_failure_untouched(self):
        saved = [_rect_annotation("old-1")]
        history = _command_annotation_history(["old-1"])
        plan_view = SimpleNamespace(
            find_annotation_keys_by_uid_type=lambda _uids: self.fail(
                "Failed restores must not be projected"
            ),
            set_selected_uids=lambda _uids: self.fail(
                "Failed restores must not be selected"
            ),
        )
        command = DeleteAnnotationsCommand(
            history=history,
            saved_annotations=saved,
            bid_ref=BidRef("bid.mdb", "7"),
            plan_view=plan_view,
            insert_saved_annotations_fn=lambda _bid_ref, _saved: [],
            delete_saved_annotations_fn=lambda _db_path, _saved: True,
        )
        with mock.patch.object(
            history,
            "rebind",
            side_effect=lambda _uids: self.fail("Failed restores must not rebind"),
        ):
            self.assertFalse(command.undo())

    def test_annotation_redo_rejects_incomplete_authoritative_identity_result(self):
        plan_view = SimpleNamespace(
            find_annotation_keys_by_uid_type=lambda _uids: self.fail(
                "Incomplete results must not be projected"
            ),
            set_selected_uids=lambda _uids: self.fail(
                "Incomplete results must not be selected"
            ),
        )
        history = _command_annotation_history(["old-1", "old-2"])
        command = InsertAnnotationsCommand(
            history=history,
            uids=["old-1", "old-2"],
            bid_ref=BidRef("bid.mdb", "7"),
            specs=[
                InsertAnnotationSpec(
                    page_uid="p1",
                    annotation_type="rect",
                    position=[0.0, 0.0, 1.0, 1.0],
                    color="#000000",
                    width=1.0,
                ),
                InsertAnnotationSpec(
                    page_uid="p1",
                    annotation_type="rect",
                    position=[2.0, 2.0, 3.0, 3.0],
                    color="#000000",
                    width=1.0,
                ),
            ],
            write_svc=None,
            plan_view=plan_view,
            insert_annotations_fn=lambda _bid_ref, _specs, _remap: ["new-1"],
            delete_annotations_fn=lambda _db_path, _uids, _specs: True,
        )
        with (
            mock.patch.object(
                history,
                "rebind",
                side_effect=lambda _uids: self.fail(
                    "Incomplete results must not rebind history identities"
                ),
            ),
            self.assertRaisesRegex(
                ValueError, "^Annotation insert returned 1 identities for 2 requested"
            ),
        ):
            command.redo()
        self.assertEqual(command._current_uids, ["old-1", "old-2"])


class AnnotationRedoSelectionTests(unittest.TestCase):
    BID = BidRef("bid.mdb", "7")

    def _view(self, selected):
        return SimpleNamespace(
            find_annotation_keys_by_uid_type=lambda uids: {
                f"{kind}:{uid}" for uid, kind in uids
            },
            set_selected_uids=selected.append,
            clear_selection=lambda: selected.append("cleared"),
        )

    def _commands(self, history, view, owner_is_current, *, deleted=True):
        specs = [
            InsertAnnotationSpec(
                page_uid="p1",
                annotation_type="rect",
                position=[0.0, 0.0, 1.0, 1.0],
                color="#000000",
                width=1.0,
            )
        ]
        shared = {
            "history": history,
            "specs": specs,
            "bid_ref": self.BID,
            "write_svc": None,
            "plan_view": view,
            "insert_annotations_fn": lambda _bid, _specs, _remap: ["new-1"],
            "delete_annotations_fn": lambda _path, _uids, _specs: deleted,
            "selection_owner_is_current_fn": lambda: owner_is_current,
        }
        return {
            "insert": lambda: InsertAnnotationsCommand(uids=["old-1"], **shared),
            "paste": lambda: PasteAnnotationsCommand(new_uids=["old-1"], **shared),
        }

    def test_a_redo_tracks_the_new_annotation_and_selects_it_only_for_its_owner(self):
        for kind in ("insert", "paste"):
            for owner_is_current in (True, False):
                with self.subTest(kind=kind, owner_is_current=owner_is_current):
                    selected = []
                    history = _command_annotation_history(["old-1"])
                    command = self._commands(
                        history, self._view(selected), owner_is_current
                    )[kind]()
                    with mock.patch.object(history, "rebind") as rebind:
                        self.assertIs(command.redo(), True)
                    rebind.assert_called_once_with(["new-1"])
                    self.assertEqual(
                        selected, [{"rect:new-1"}] if owner_is_current else []
                    )

    def test_an_undo_forgets_the_annotation_and_the_selection_only_after_success(self):
        for kind in ("insert", "paste"):
            for deleted, owner_is_current in (
                (True, True),
                (True, False),
                (False, True),
            ):
                with self.subTest(
                    kind=kind, deleted=deleted, owner_is_current=owner_is_current
                ):
                    selected = []
                    history = _command_annotation_history(["old-1"])
                    command = self._commands(
                        history,
                        self._view(selected),
                        owner_is_current,
                        deleted=deleted,
                    )[kind]()
                    with (
                        mock.patch.object(
                            history, "target_keys", return_value=[("old-1", "rect")]
                        ),
                        mock.patch.object(history, "suspend") as suspend,
                    ):
                        self.assertIs(command.undo(), deleted)
                    self.assertEqual(suspend.call_count, int(deleted))
                    self.assertEqual(
                        selected, ["cleared"] if deleted and owner_is_current else []
                    )

    def test_an_undone_deletion_restores_the_annotations_and_selects_them_for_its_owner(
        self,
    ):
        for owner_is_current in (True, False):
            with self.subTest(owner_is_current=owner_is_current):
                selected, inserted = [], []
                history = _command_annotation_history(["old-1", "old-2"])
                saved = [_rect_annotation("old-1"), _rect_annotation("old-2")]

                def insert(bid_ref, items, inserted=inserted):
                    inserted.append((bid_ref, [item.position for item in items]))
                    return [_rect_annotation("new-1"), _rect_annotation("new-2")]

                command = DeleteAnnotationsCommand(
                    history=history,
                    saved_annotations=saved,
                    bid_ref=self.BID,
                    plan_view=self._view(selected),
                    insert_saved_annotations_fn=insert,
                    delete_saved_annotations_fn=lambda _path, _saved: True,
                    selection_owner_is_current_fn=lambda ok=owner_is_current: ok,
                )
                position = list(saved[0].position)
                saved[0].position[0] = 99.0
                with mock.patch.object(history, "rebind") as rebind:
                    self.assertIs(command.undo(), True)
                self.assertEqual(inserted, [(self.BID, [position, position])])
                rebind.assert_called_once_with(["new-1", "new-2"])
                self.assertEqual(
                    selected,
                    [{"rect:new-1", "rect:new-2"}] if owner_is_current else [],
                )

    def test_a_repeated_deletion_clears_the_selection_only_after_success(self):
        for deleted, owner_is_current in (
            (True, True),
            (True, False),
            (False, True),
        ):
            with self.subTest(deleted=deleted, owner_is_current=owner_is_current):
                selected = []
                history = _command_annotation_history(["old-1"])
                command = DeleteAnnotationsCommand(
                    history=history,
                    saved_annotations=[_rect_annotation("old-1")],
                    bid_ref=self.BID,
                    plan_view=self._view(selected),
                    insert_saved_annotations_fn=lambda _bid, _saved: [],
                    delete_saved_annotations_fn=lambda _path, _saved, ok=deleted: ok,
                    selection_owner_is_current_fn=lambda ok=owner_is_current: ok,
                )
                with (
                    mock.patch.object(history, "saved_annotations"),
                    mock.patch.object(history, "suspend") as suspend,
                ):
                    self.assertIs(command.redo(), deleted)
                self.assertEqual(suspend.call_count, int(deleted))
                self.assertEqual(
                    selected, ["cleared"] if deleted and owner_is_current else []
                )


class SelectionCommandsParentRemapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        font_directory = Path(r"C:\Windows\Fonts")
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def setUp(self):
        apply_config_owned_annotation_defaults(Config())

    def tearDown(self):
        for annotation_type in (
            "dimension",
            "text",
            "highlight",
            "arrow",
            "line",
            "rect",
            "oval",
            "polygon",
            "cloud",
            "ink",
        ):
            set_annotation_style_for_tool(
                annotation_type,
                color="#ff0000",
                line_width=4.0,
                font_name="Arial",
                font_size=12,
                font_bold=False,
                font_italic=False,
                font_underline=False,
                text_align=0,
            )
        apply_config_owned_annotation_defaults(Config())

    def test_paste_annotation_redo_sends_an_empty_takeoff_remap(self):
        plan_view = FakePlanView()
        ann_write = FakeAnnotationWriteService()
        ann_cmd = PasteAnnotationsCommand(
            history=_command_annotation_history(["initial-ann"], "hotlink"),
            specs=[
                InsertAnnotationSpec(
                    page_uid="p1",
                    annotation_type="hotlink",
                    position=[],
                    color="#000000",
                    width=1.0,
                    properties={"takeoff_uid": "source-takeoff"},
                )
            ],
            new_uids=["initial-ann"],
            bid_ref=BidRef(file_path="bid.mdb", bid_uid="7"),
            write_svc=ann_write,
            plan_view=plan_view,
        )
        self.assertTrue(ann_cmd.redo())
        self.assertEqual(ann_write.insert_calls[-1][3].takeoff_uids, {})
