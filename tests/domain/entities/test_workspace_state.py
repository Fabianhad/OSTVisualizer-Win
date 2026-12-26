import json
import unittest
from dataclasses import FrozenInstanceError
from typing import ClassVar

from ost_visualizer.domain.entities import workspace_state as ws
from ost_visualizer.domain.entities.annotation_style import AnnotationStyle
from ost_visualizer.domain.entities.workspace_state import (
    WORKSPACE_VALID_ACTIVE_VIEWS,
    HeaderLayoutState,
    TakeoffWorkspaceState,
    WorkspaceState,
)


def _not_an_integer() -> RuntimeError:
    return RuntimeError("not an integer")


class WorkspaceStateSerializationTests(unittest.TestCase):
    def test_unsaved_and_explicitly_collapsed_project_expansion_remain_distinct_on_reload(
        self,
    ):
        for keys in (None, [], ["database:example"]):
            with self.subTest(keys=keys):
                state = WorkspaceState()
                state.project_workspace.expanded_node_keys = keys
                for _ in range(3):
                    state = WorkspaceState.from_dict(state.to_dict())
                    self.assertEqual(state.project_workspace.expanded_node_keys, keys)

    def test_workspace_active_view_constants_are_immutable_shared_state(self):
        self.assertIsInstance(TakeoffWorkspaceState.VALID_ACTIVE_VIEWS, frozenset)
        self.assertEqual(
            TakeoffWorkspaceState.VALID_ACTIVE_VIEWS, WORKSPACE_VALID_ACTIVE_VIEWS
        )
        self.assertEqual(WORKSPACE_VALID_ACTIVE_VIEWS, {"2d", "3d"})
        self.assertEqual(
            TakeoffWorkspaceState.from_dict({"active_view": "2D"}).active_view, "2d"
        )
        self.assertEqual(
            TakeoffWorkspaceState.from_dict({"active_view": "invalid"}).active_view,
            "3d",
        )

    def test_workspace_annotation_styles_round_trip_and_clamp_values(self):
        state = WorkspaceState.from_dict(
            {
                "takeoff_workspace": {
                    "annotation_styles": {
                        "arrow": {
                            "color": "336699",
                            "line_width": 99,
                        },
                        "rect": {
                            "color": "00aa00",
                            "line_width": 2,
                        },
                    }
                }
            }
        )
        self.assertEqual(
            state.takeoff_workspace.annotation_styles["arrow"].color, "#336699"
        )
        self.assertEqual(
            state.takeoff_workspace.annotation_styles["arrow"].line_width, 16.0
        )
        self.assertEqual(
            state.takeoff_workspace.annotation_styles["rect"].color, "#00aa00"
        )
        self.assertEqual(
            state.takeoff_workspace.annotation_styles["rect"].line_width, 2.0
        )
        payload = state.to_dict()
        self.assertEqual(
            payload["takeoff_workspace"]["annotation_styles"]["arrow"]["color"],
            "#336699",
        )
        self.assertEqual(
            payload["takeoff_workspace"]["annotation_styles"]["arrow"]["line_width"],
            16.0,
        )
        self.assertEqual(WorkspaceState.from_dict(payload), state)

    def test_workspace_annotation_styles_default_to_empty_map(self):
        state = WorkspaceState.from_dict({})
        self.assertEqual(state.takeoff_workspace.annotation_styles, {})

    def test_workspace_annotation_styles_recover_from_non_finite_integer_fields(self):
        state = WorkspaceState.from_dict(
            {
                "takeoff_workspace": {
                    "annotation_styles": {
                        "text": {
                            "font_size": float("inf"),
                            "text_align": float("-inf"),
                            "line_width": 10**400,
                        }
                    }
                }
            }
        )
        style = state.takeoff_workspace.annotation_styles["text"]
        self.assertEqual(style.font_size, 12)
        self.assertEqual(style.text_align, 0)
        self.assertEqual(style.line_width, 4.0)

    def test_workspace_summary_state_defaults_to_type_area_grouping(self):
        state = WorkspaceState.from_dict({})
        self.assertTrue(state.takeoff_workspace.summary_group_by_area)
        self.assertTrue(state.takeoff_workspace.summary_group_by_type)
        self.assertFalse(state.takeoff_workspace.summary_group_by_page)
        self.assertEqual(state.header_layouts, {})
        self.assertEqual(state.dialog_sizes, {})
        self.assertEqual(state.dialog_maximized, {})

    def test_workspace_dialog_window_state_round_trips_and_ignores_invalid_values(
        self,
    ):
        state = WorkspaceState.from_dict(
            {
                "dialog_sizes": {
                    "cover_sheet": ["900", "650"],
                    "zero_width": [0, 500],
                    "missing_height": [700],
                    "invalid": ["wide", "tall"],
                },
                "dialog_maximized": {
                    "cover_sheet": True,
                    "windowed": False,
                    "invalid": 1,
                },
            }
        )
        self.assertEqual(state.dialog_sizes, {"cover_sheet": [900, 650]})
        self.assertEqual(
            state.dialog_maximized,
            {"cover_sheet": True, "windowed": False},
        )
        self.assertEqual(
            state.to_dict()["dialog_sizes"],
            {"cover_sheet": [900, 650]},
        )
        self.assertEqual(
            state.to_dict()["dialog_maximized"],
            {"cover_sheet": True, "windowed": False},
        )

    def test_workspace_semantic_header_state_round_trips_and_ignores_invalid_values(
        self,
    ):
        state = WorkspaceState.from_dict(
            {
                "takeoff_workspace": {
                    "summary_group_by_area": False,
                    "summary_group_by_type": True,
                    "summary_group_by_page": True,
                },
                "header_layouts": {
                    "condition_summary": {
                        "widths": {
                            "name": "220",
                            "area": 0,
                            "notes": 5000,
                            "quantity_1": "bad",
                        },
                        "order": ["name", "area"],
                        "sort_column": "name",
                        "sort_descending": True,
                    },
                },
            }
        )
        self.assertFalse(state.takeoff_workspace.summary_group_by_area)
        self.assertTrue(state.takeoff_workspace.summary_group_by_type)
        self.assertTrue(state.takeoff_workspace.summary_group_by_page)
        layout = state.header_layouts["condition_summary"]
        self.assertEqual(layout.widths, {"name": 220})
        self.assertEqual(layout.order, ["name", "area"])
        self.assertEqual(layout.sort_column, "name")
        self.assertTrue(layout.sort_descending)
        payload = state.to_dict()
        self.assertEqual(
            payload["header_layouts"]["condition_summary"]["widths"],
            {"name": 220},
        )
        takeoff_payload = payload["takeoff_workspace"]
        self.assertFalse(takeoff_payload["summary_group_by_area"])
        self.assertTrue(takeoff_payload["summary_group_by_type"])
        self.assertTrue(takeoff_payload["summary_group_by_page"])

    def test_corrupt_header_order_resets_only_that_header_layout(self):
        state = WorkspaceState.from_dict(
            {
                "header_layouts": {
                    "corrupt": {
                        "widths": {"name": 220},
                        "order": ["name", "name"],
                        "sort_column": "name",
                        "sort_descending": True,
                    },
                    "valid": {
                        "widths": {"name": 230},
                        "order": ["name"],
                        "sort_column": "name",
                        "sort_descending": False,
                    },
                }
            }
        )
        self.assertEqual(state.header_layouts["corrupt"], HeaderLayoutState())
        self.assertEqual(state.header_layouts["valid"].widths, {"name": 230})

    def test_workspace_dropdown_popup_sizes_ignore_invalid_values(self):
        state = WorkspaceState.from_dict(
            {
                "takeoff_workspace": {
                    "dropdown_popup_sizes": {
                        "annotation_page": [0, 360],
                        "view_page": ["700", "500"],
                        "main_page": ["bad", 400],
                    }
                }
            }
        )
        self.assertEqual(
            state.takeoff_workspace.dropdown_popup_sizes,
            {"view_page": [700, 500]},
        )

    def test_workspace_detached_window_missing_fullscreen_defaults_false(self):
        state = WorkspaceState.from_dict(
            {
                "detached_windows": {
                    "annotation_view": {
                        "open": True,
                        "geometry_b64": "saved-geometry",
                        "is_maximized": False,
                    }
                }
            }
        )
        annotation_state = state.detached_windows.annotation_view
        self.assertTrue(annotation_state.open)
        self.assertEqual(annotation_state.geometry_b64, "saved-geometry")
        self.assertFalse(annotation_state.is_maximized)
        self.assertFalse(annotation_state.is_fullscreen)

    def test_workspace_invalid_boolean_scalars_use_field_defaults(self):
        state = WorkspaceState.from_dict(
            {
                "main_window": {
                    "is_maximized": "false",
                    "status_bar_visible": 0,
                },
                "takeoff_workspace": {
                    "view_2d_tab_visible": [],
                    "summary_group_by_page": "true",
                },
                "toolbar_visibility": {
                    "main_toolbar_visible": 0,
                },
                "detached_windows": {
                    "annotation_view": {
                        "open": 1,
                        "is_maximized": "true",
                        "is_fullscreen": {},
                    }
                },
            }
        )
        self.assertTrue(state.main_window.is_maximized)
        self.assertTrue(state.main_window.status_bar_visible)
        self.assertTrue(state.takeoff_workspace.view_2d_tab_visible)
        self.assertFalse(state.takeoff_workspace.summary_group_by_page)
        self.assertTrue(state.toolbar_visibility.main_toolbar_visible)
        self.assertFalse(state.detached_windows.annotation_view.open)
        self.assertFalse(state.detached_windows.annotation_view.is_maximized)
        self.assertFalse(state.detached_windows.annotation_view.is_fullscreen)


class SavedSidebarTests(unittest.TestCase):
    """The sidebar values of files before version five, for the dock panels."""

    TAKEOFF: ClassVar = {
        "takeoff_splitter_sizes": [410, 1000],
        "left_column_pan_first_sizes": [260, 540],
        "left_splitter_sizes": [360, 176],
        "pan_sidebar_visible": True,
        "conditions_sidebar_visible": False,
        "layers_sidebar_visible": True,
    }
    SAVED = ws.SavedSidebars(410, 260, 360, 176, True, False, True)

    def load(self, takeoff, **document):
        return WorkspaceState.from_dict({"takeoff_workspace": takeoff, **document})

    def test_only_files_before_version_five_carry_them(self):
        for version in (1, 2, 3, 4, "4", None, "x"):
            with self.subTest(version=version):
                state = self.load(self.TAKEOFF, schema_version=version)
                self.assertEqual(state.saved_sidebars, self.SAVED)
        for version in (5, 6):
            state = self.load(self.TAKEOFF, schema_version=version)
            self.assertIsNone(state.saved_sidebars)
        self.assertIsNone(WorkspaceState().saved_sidebars)

    def test_a_save_before_the_panels_took_them_keeps_them_and_their_version(self):
        payload = self.load(self.TAKEOFF, schema_version=3).to_dict()
        self.assertEqual(payload["schema_version"], 4)
        takeoff = payload["takeoff_workspace"]
        self.assertEqual(takeoff["takeoff_splitter_sizes"], [410, 0])
        self.assertEqual(takeoff["left_column_pan_first_sizes"], [260, 0])
        again = WorkspaceState.from_dict(payload)
        self.assertEqual(again.saved_sidebars, self.SAVED)
        self.assertEqual(again.to_dict(), payload)
        again.saved_sidebars = None
        written = again.to_dict()
        self.assertEqual(written["schema_version"], 5)
        self.assertEqual(set(self.TAKEOFF) & set(written["takeoff_workspace"]), set())

    def test_unusable_values_mean_the_default(self):
        for sizes in (None, 7, "x", [], [5], [1, 2, 3], ["a", 5], [100_001, 1]):
            with self.subTest(sizes=sizes):
                saved = ws.SavedSidebars.from_dict(
                    dict.fromkeys(self.TAKEOFF, sizes) | {"left_splitter_sizes": [3, 4]}
                )
                self.assertEqual(
                    saved, ws.SavedSidebars(conditions_height=3, layers_height=4)
                )
        largest = ws.SavedSidebars.from_dict({"takeoff_splitter_sizes": [100_000, 1]})
        self.assertEqual(largest.column_width, 100_000)
        nothing_usable = {"pan_sidebar_visible": 1, "left_splitter_sizes": [0, 0]}
        for damaged in (None, [], "x", 5, {}, nothing_usable):
            self.assertIsNone(ws.SavedSidebars.from_dict(damaged))

    def test_the_values_read_from_a_file_cannot_be_changed(self):
        saved = self.load(self.TAKEOFF, schema_version=3).saved_sidebars
        with self.assertRaises(FrozenInstanceError):
            saved.column_width = 1


class WorkspaceFontColorCompatibilityTests(unittest.TestCase):
    def test_legacy_workspace_overlap_is_ignored_and_stripped(self):
        state = TakeoffWorkspaceState.from_dict(
            {
                "annotation_styles": {
                    "text": {
                        "color": "#123456",
                        "font_name": "Legacy",
                        "font_size": 33,
                        "text_align": 2,
                    },
                    "dimension": {"color": "#654321"},
                    "highlight": {"color": "#111111"},
                    "hotlink": {"color": "#222222"},
                    "rect": {"color": "#abcdef", "line_width": 7},
                }
            }
        )
        self.assertEqual(state.annotation_styles["text"].text_align, 2)
        self.assertEqual(state.annotation_styles["text"].color, "#ff0000")
        self.assertNotIn("dimension", state.annotation_styles)
        self.assertNotIn("highlight", state.annotation_styles)
        self.assertNotIn("hotlink", state.annotation_styles)
        serialized = state.to_dict()["annotation_styles"]
        self.assertEqual(serialized["text"], {"text_align": 2})
        self.assertEqual(serialized["rect"]["color"], "#abcdef")


class WorkspaceAnnotationStyleKeyTests(unittest.TestCase):
    STYLE: ClassVar[dict] = {
        "color": "#112233",
        "line_width": 5,
        "font_bold": True,
        "text_align": 2,
    }

    def test_only_the_text_key_is_reduced_to_its_alignment_whatever_other_keys_sort_like(
        self,
    ):
        # Persisted JSON can carry any key; keys sorting before and after "text" keep the full style.
        payload = {
            "annotation_styles": {
                key: dict(self.STYLE) for key in ("arrow", "text", "textx", "zzz")
            }
        }
        state = TakeoffWorkspaceState.from_dict(payload)
        text_align = state.annotation_styles["text"].text_align
        self.assertEqual(text_align, 2)
        self.assertEqual(state.annotation_styles["text"].color, "#ff0000")
        self.assertIs(state.annotation_styles["text"].font_bold, False)
        serialized = state.to_dict()["annotation_styles"]
        self.assertEqual(serialized["text"], {"text_align": 2})
        for key in ("arrow", "textx", "zzz"):
            with self.subTest(key=key):
                loaded = state.annotation_styles[key]
                self.assertEqual(
                    (loaded.color, loaded.line_width, loaded.text_align),
                    ("#112233", 5.0, 2),
                )
                self.assertIs(loaded.font_bold, True)
                self.assertEqual(serialized[key]["color"], "#112233")
                self.assertIs(serialized[key]["font_bold"], True)
                self.assertEqual(serialized[key]["line_width"], 5.0)

    def test_a_style_object_under_a_late_sorting_key_keeps_its_full_style_on_write(
        self,
    ):

        state = TakeoffWorkspaceState(
            annotation_styles={
                "text": AnnotationStyle(color="#445566", text_align=1),
                "zzz": AnnotationStyle(color="#778899", line_width=4.0),
            }
        )
        serialized = state.to_dict()["annotation_styles"]
        self.assertEqual(serialized["text"], {"text_align": 1})
        self.assertEqual(
            serialized["zzz"],
            AnnotationStyle(color="#778899", line_width=4.0).to_dict(),
        )


class WorkspaceCorruptDimensionTests(unittest.TestCase):
    def test_nonfinite_schema_version_uses_current_schema_without_losing_other_state(
        self,
    ):
        for invalid in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(invalid=invalid):
                state = WorkspaceState.from_dict(
                    {"schema_version": invalid, "dialog_sizes": {"valid": [900, 650]}}
                )
                self.assertEqual(
                    state.schema_version, WorkspaceState.CURRENT_SCHEMA_VERSION
                )
                self.assertEqual(state.dialog_sizes, {"valid": [900, 650]})

    def test_nonfinite_saved_sizes_do_not_abort_unrelated_workspace_restoration(self):
        for invalid in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(invalid=invalid):
                state = WorkspaceState.from_dict(
                    {
                        "dialog_sizes": {"bad": [invalid, 500], "valid": [900, 650]},
                        "takeoff_workspace": {
                            "takeoff_splitter_sizes": [300, invalid],
                            "dropdown_popup_sizes": {"a": [invalid, 5], "b": [6, 7]},
                        },
                    }
                )
                self.assertEqual(state.dialog_sizes, {"valid": [900, 650]})
                self.assertEqual(
                    state.takeoff_workspace.dropdown_popup_sizes, {"b": [6, 7]}
                )
                self.assertIsNone(state.saved_sidebars)

    def test_nonfinite_header_widths_do_not_discard_valid_sibling_columns(self):
        for invalid in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(invalid=invalid):
                state = WorkspaceState.from_dict(
                    {
                        "header_layouts": {
                            "summary": {
                                "widths": {"name": 220, "invalid": invalid},
                                "order": ["name"],
                            }
                        }
                    }
                )
                self.assertEqual(state.header_layouts["summary"].widths, {"name": 220})
                self.assertEqual(state.header_layouts["summary"].order, ["name"])


def custom_workspace():
    state = WorkspaceState()
    state.main_window = ws.MainWindowWorkspaceState(
        "Z2VvbQ==", "c3RhdGU=", False, False
    )
    state.takeoff_workspace = TakeoffWorkspaceState(
        active_view="2d",
        view_2d_tab_visible=False,
        view_3d_tab_visible=False,
        dropdown_popup_sizes={"conditions": [320, 240]},
        conditions_group_by_type=False,
        summary_group_by_area=False,
        summary_group_by_type=False,
        summary_group_by_page=True,
        annotation_styles={"rect": AnnotationStyle(color="#123456", line_width=6.0)},
    )
    state.project_workspace = ws.ProjectWorkspaceState(
        expanded_node_keys=["db:1", "bid:2"],
        group_by_job_status=True,
        selected_node=ws.ProjectTreeSelectionState("bid", "C:/a.mdb", bid_uid="7"),
    )
    state.toolbar_visibility = ws.ToolbarVisibilityState(False, False, False)
    state.detached_windows = ws.DetachedWindowsState(
        mesh_view=ws.DetachedWindowState(True, "bWVzaA==", True, False),
        annotation_view=ws.DetachedWindowState(True, "YW5u", False, True),
        view_window=ws.DetachedWindowState(False, "dmlldw==", True, True),
    )
    state.header_layouts = {
        "tree": HeaderLayoutState(
            {"name": 120, "qty": 80}, ["name", "qty"], "qty", True
        )
    }
    state.dock_layouts = {"takeoff": '{"version": 1}'}
    state.dialog_sizes = {"layers": [640, 480]}
    state.dialog_maximized = {"layers": True, "areas": False}
    return state


class WorkspaceStateFullRoundTripTests(unittest.TestCase):
    def test_every_section_round_trips_from_a_non_default_value_with_the_stored_key_names(
        self,
    ):
        state = custom_workspace()
        payload = state.to_dict()
        self.assertEqual(
            set(payload),
            {
                "schema_version",
                "main_window",
                "takeoff_workspace",
                "project_workspace",
                "toolbar_visibility",
                "detached_windows",
                "header_layouts",
                "dialog_sizes",
                "dialog_maximized",
                "dock_layouts",
            },
        )
        self.assertEqual(payload["schema_version"], 5)
        self.assertEqual(
            payload["main_window"],
            {
                "geometry_b64": "Z2VvbQ==",
                "state_b64": "c3RhdGU=",
                "is_maximized": False,
                "status_bar_visible": False,
            },
        )
        self.assertEqual(
            payload["toolbar_visibility"],
            {
                "main_toolbar_visible": False,
                "view_toolbar_visible": False,
                "takeoff_tools_toolbar_visible": False,
            },
        )
        self.assertEqual(
            payload["project_workspace"],
            {
                "expanded_node_keys": ["db:1", "bid:2"],
                "group_by_job_status": True,
                "selected_node": {
                    "kind": "bid",
                    "file_path": "C:/a.mdb",
                    "bid_uid": "7",
                    "project_uid": None,
                },
            },
        )
        self.assertEqual(
            payload["detached_windows"]["annotation_view"],
            {
                "open": True,
                "geometry_b64": "YW5u",
                "is_maximized": False,
                "is_fullscreen": True,
            },
        )
        self.assertEqual(
            set(payload["detached_windows"]),
            {"mesh_view", "annotation_view", "view_window"},
        )
        self.assertEqual(
            payload["header_layouts"],
            {
                "tree": {
                    "widths": {"name": 120, "qty": 80},
                    "order": ["name", "qty"],
                    "sort_column": "qty",
                    "sort_descending": True,
                }
            },
        )
        self.assertEqual(payload["dialog_sizes"], {"layers": [640, 480]})
        self.assertEqual(payload["dialog_maximized"], {"layers": True, "areas": False})
        restored = WorkspaceState.from_dict(payload)
        self.assertEqual(restored, state)
        self.assertEqual(restored.to_dict(), payload)

    def test_takeoff_section_payload_has_every_key_and_round_trips(self):
        takeoff = custom_workspace().takeoff_workspace
        payload = takeoff.to_dict()
        self.assertEqual(
            set(payload),
            {
                "active_view",
                "view_2d_tab_visible",
                "view_3d_tab_visible",
                "dropdown_popup_sizes",
                "conditions_group_by_type",
                "summary_group_by_area",
                "summary_group_by_type",
                "summary_group_by_page",
                "annotation_styles",
            },
        )
        self.assertEqual(TakeoffWorkspaceState.from_dict(payload), takeoff)
        for name, value in payload.items():
            if name == "annotation_styles":
                continue
            with self.subTest(key=name):
                single = TakeoffWorkspaceState.from_dict({name: value})
                self.assertEqual(single.to_dict()[name], value)

    def test_defaults_are_the_documented_first_run_layout(self):
        state = WorkspaceState()
        self.assertEqual(state.schema_version, 5)
        self.assertEqual(WorkspaceState.CURRENT_SCHEMA_VERSION, 5)
        self.assertEqual(
            (
                state.main_window.geometry_b64,
                state.main_window.state_b64,
                state.main_window.is_maximized,
                state.main_window.status_bar_visible,
            ),
            (None, None, True, True),
        )
        takeoff = state.takeoff_workspace
        self.assertEqual(
            (
                takeoff.active_view,
                takeoff.view_2d_tab_visible,
                takeoff.view_3d_tab_visible,
                takeoff.conditions_group_by_type,
                takeoff.summary_group_by_area,
                takeoff.summary_group_by_type,
                takeoff.summary_group_by_page,
            ),
            ("3d", True, True, True, True, True, False),
        )
        self.assertEqual(
            (takeoff.dropdown_popup_sizes, takeoff.annotation_styles), ({}, {})
        )
        project = state.project_workspace
        self.assertEqual(
            (
                project.expanded_node_keys,
                project.group_by_job_status,
                project.selected_node,
            ),
            (None, False, None),
        )
        self.assertEqual(
            (
                state.toolbar_visibility.main_toolbar_visible,
                state.toolbar_visibility.view_toolbar_visible,
                state.toolbar_visibility.takeoff_tools_toolbar_visible,
            ),
            (True, True, True),
        )
        for window in (
            state.detached_windows.mesh_view,
            state.detached_windows.annotation_view,
            state.detached_windows.view_window,
        ):
            self.assertEqual(
                (
                    window.open,
                    window.geometry_b64,
                    window.is_maximized,
                    window.is_fullscreen,
                ),
                (False, None, False, False),
            )
        self.assertEqual(
            (state.header_layouts, state.dialog_sizes, state.dialog_maximized),
            ({}, {}, {}),
        )
        self.assertIsNot(WorkspaceState().takeoff_workspace, state.takeoff_workspace)

    def test_empty_and_non_object_documents_load_as_defaults(self):
        for value in (None, [], "x", 5, {}):
            with self.subTest(value=value):
                self.assertEqual(WorkspaceState.from_dict(value), WorkspaceState())
        for section in (
            ws.MainWindowWorkspaceState,
            TakeoffWorkspaceState,
            ws.ProjectWorkspaceState,
            ws.ToolbarVisibilityState,
            ws.DetachedWindowsState,
            ws.DetachedWindowState,
            HeaderLayoutState,
        ):
            for value in (None, [], "x", 5):
                with self.subTest(section=section.__name__, value=value):
                    self.assertEqual(section.from_dict(value), section())

    def test_schema_version_is_at_least_one_and_unusable_values_use_the_current_version(
        self,
    ):
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": 5}).schema_version, 5
        )
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": "2"}).schema_version, 2
        )
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": 0}).schema_version, 1
        )
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": -4}).schema_version, 1
        )
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": 1}).schema_version, 1
        )
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": "x"}).schema_version, 5
        )
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": None}).schema_version, 5
        )
        # The written version is always the current schema, whatever was read.
        self.assertEqual(
            WorkspaceState.from_dict({"schema_version": 9}).to_dict()["schema_version"],
            5,
        )

    def test_toolbar_names_before_version_four_are_renamed_once(self):
        def load(version, visibility, layout):
            data = {
                "toolbar_visibility": visibility,
                "dock_layouts": {"takeoff": layout},
            }
            if version is not None:
                data["schema_version"] = version
            state = WorkspaceState.from_dict(data)
            return (
                state.toolbar_visibility.takeoff_tools_toolbar_visible,
                state.dock_layouts["takeoff"],
            )

        old = '{"items": {"plan_tools_toolbar": 1}, "lines": [["plan_tools_toolbar"]]}'
        new = old.replace("plan_tools_toolbar", "takeoff_tools_toolbar")
        both = '{"items": {"plan_tools_toolbar": 1, "takeoff_tools_toolbar": 2}}'
        nested = '{"items": {"plan_tools_toolbar": ' + "[" * 700 + "]" * 700 + "}}"
        hidden_old = {"plan_tools_toolbar_visible": False}
        hidden_new = {"takeoff_tools_toolbar_visible": False}
        for case, version, visibility, layout, wanted in (
            ("old", 3, hidden_old, old, (False, new)),
            ("no version", None, hidden_old, old, (False, new)),
            ("unusable version", "x", hidden_old, json.loads(old), (False, new)),
            ("already new", 3, hidden_new, new, (False, new)),
            (
                "both names",
                3,
                {**hidden_old, "takeoff_tools_toolbar_visible": True},
                both,
                (True, both),
            ),
            ("current version", 4, hidden_old, old, (True, old)),
            ("not json", 3, [1], old[:-2], (True, old[:-2])),
            ("no table", 3, {}, "[1]", (True, "[1]")),
            ("no old name", 3, {}, '{"items":{"x":1}}', (True, '{"items":{"x":1}}')),
            (
                "old name only outside the items",
                3,
                {},
                '{"items": {}, "lines": [["plan_tools_toolbar"]]}',
                (True, '{"items": {}, "lines": [["plan_tools_toolbar"]]}'),
            ),
            ("items not a table", 3, {}, '{"items": 3}', (True, '{"items": 3}')),
            ("too deep", 3, {}, "[" * 99_999, (True, "[" * 99_999)),
            ("too deep to rename", 3, {}, nested, (True, nested)),
        ):
            with self.subTest(case=case):
                self.assertEqual(load(version, visibility, layout), wanted)

    def test_loading_and_saving_leave_the_given_tables_alone(self):
        data = {
            "schema_version": 3,
            "toolbar_visibility": {"plan_tools_toolbar_visible": False},
            "dock_layouts": {"takeoff": '{"items": {"plan_tools_toolbar": 1}}'},
        }
        given = json.loads(json.dumps(data))
        state = WorkspaceState.from_dict(data)
        self.assertEqual(data, given)
        saved = state.to_dict()["dock_layouts"]
        self.assertEqual(saved, state.dock_layouts)
        self.assertIsNot(saved, state.dock_layouts)

    def test_every_toolbar_of_an_old_layout_gets_its_new_name(self):
        renamed = {
            "page_navigation_toolbar": "navigation_toolbar",
            "cursor_tools_toolbar": "tools_toolbar",
            "annotation_tools_toolbar": "annotation_toolbar",
            "view_controls_toolbar": "zoom_toolbar",
            "page_settings_toolbar": "settings_toolbar",
            "overlay_tools_toolbar": "overlay_toolbar",
            "plan_tools_toolbar": "takeoff_tools_toolbar",
        }

        def layout(names):
            return {"items": dict.fromkeys(names, 1), "lines": [["conditions", *names]]}

        state = WorkspaceState.from_dict(
            {"schema_version": 3, "dock_layouts": {"takeoff": layout(renamed)}}
        )
        self.assertEqual(
            json.loads(state.dock_layouts["takeoff"]), layout(renamed.values())
        )

    def test_a_damaged_layout_table_is_kept_as_text(self):
        for version in (3, 5):
            for value, wanted in (
                (None, {}),
                ({}, {}),
                ([1], {"": "[1]"}),
                ("x", {"": '"x"'}),
                (
                    {"takeoff": {"a": 1}, "summary": 5},
                    {"takeoff": '{"a": 1}', "summary": "5"},
                ),
            ):
                with self.subTest(version=version, value=value):
                    state = WorkspaceState.from_dict(
                        {"schema_version": version, "dock_layouts": value}
                    )
                    self.assertEqual(state.dock_layouts, wanted)
                    self.assertEqual(state.to_dict()["dock_layouts"], wanted)


class WorkspaceStateCoercionTests(unittest.TestCase):
    def test_optional_text_treats_empty_and_none_as_absent_and_stringifies_the_rest(
        self,
    ):
        self.assertIsNone(ws._coerce_optional_str(None))
        self.assertIsNone(ws._coerce_optional_str(""))
        self.assertEqual(ws._coerce_optional_str(5), "5")
        self.assertEqual(ws._coerce_optional_str(0), "0")
        self.assertEqual(ws._coerce_optional_str(" x "), " x ")
        main = ws.MainWindowWorkspaceState.from_dict(
            {"geometry_b64": "", "state_b64": 7}
        )
        self.assertEqual((main.geometry_b64, main.state_b64), (None, "7"))

    def test_booleans_must_be_real_booleans_otherwise_the_field_default_applies(self):
        for value in (1, 0, "true", None, [], {}):
            self.assertIs(ws._coerce_bool(value, True), True)
            self.assertIs(ws._coerce_bool(value, False), False)
        self.assertIs(ws._coerce_bool(False, True), False)
        self.assertIs(ws._coerce_bool(True, False), True)

    def test_integer_lists_clamp_negatives_skip_junk_and_reject_non_lists(self):
        self.assertEqual(
            ws._coerce_int_list([5, "7", 3.9, -2, None, "x", [1]]), [5, 7, 3, 0]
        )
        self.assertEqual(ws._coerce_int_list([]), [])
        for value in (None, (1, 2), "12", {"a": 1}, 5):
            self.assertEqual(ws._coerce_int_list(value), [])
        self.assertEqual(ws._coerce_int_list([float("inf"), 2, float("nan")]), [2])

    def test_size_dictionaries_keep_only_positive_pairs_truncated_to_two_values(self):
        self.assertEqual(
            ws._coerce_size_dict(
                {
                    "ok": [640, 480],
                    "long": [1, 2, 3],
                    "zero_w": [0, 5],
                    "zero_h": [5, 0],
                    "neg": [-5, 5],
                    "short": [5],
                    "text": "x",
                    3: [2, 2],
                    "strs": ["7", "8"],
                }
            ),
            {"ok": [640, 480], "long": [1, 2], "3": [2, 2], "strs": [7, 8]},
        )
        for value in (None, [], "x", 5):
            self.assertEqual(ws._coerce_size_dict(value), {})
        self.assertEqual(ws._coerce_size_dict({"one": [1, 1]}), {"one": [1, 1]})

    def test_boolean_dictionaries_keep_only_real_boolean_values_with_text_keys(self):
        self.assertEqual(
            ws._coerce_bool_dict({"a": True, "b": False, "c": 1, "d": "x", 5: True}),
            {"a": True, "b": False, "5": True},
        )
        for value in (None, [], "x", 5):
            self.assertEqual(ws._coerce_bool_dict(value), {})

    def test_positive_integer_dictionaries_convert_text_and_drop_non_positive_values(
        self,
    ):
        self.assertEqual(
            ws._coerce_positive_int_dict(
                {
                    "a": 5,
                    "b": "7",
                    "c": 0,
                    "d": -3,
                    "e": "x",
                    "f": None,
                    "g": 1,
                    "h": 2.9,
                    4: 6,
                }
            ),
            {"a": 5, "b": 7, "g": 1, "h": 2, "4": 6},
        )
        self.assertEqual(ws._coerce_positive_int_dict({"inf": float("inf")}), {})
        for value in (None, [], "x"):
            self.assertEqual(ws._coerce_positive_int_dict(value), {})

    def test_string_lists_drop_empty_items_and_stringify_the_rest(self):
        self.assertEqual(
            ws._coerce_str_list(["a", "", None, 3, 0, "b"]), ["a", "3", "0", "b"]
        )
        for value in (None, "ab", ("a",), {"a"}, 5):
            self.assertEqual(ws._coerce_str_list(value), [])
        self.assertEqual(ws._coerce_str_list([]), [])

    def test_header_order_must_be_a_list_of_distinct_non_empty_strings(self):
        self.assertEqual(ws._coerce_header_order(["a", "b"]), ["a", "b"])
        self.assertEqual(ws._coerce_header_order([]), [])
        returned = ["a"]
        self.assertIsNot(ws._coerce_header_order(returned), returned)
        for value in (
            None,
            "ab",
            ("a",),
            ["a", "a"],
            ["a", ""],
            ["a", 1],
            [None],
            ["", ""],
        ):
            self.assertIsNone(ws._coerce_header_order(value), value)


class WorkspaceStateSectionTests(unittest.TestCase):
    def test_dialog_sizes_and_flags_are_cleaned_on_write_and_on_read(self):
        state = WorkspaceState(
            dialog_sizes={"ok": [640, 480], "bad": [0, 5], "long": [1, 2, 3]},
            dialog_maximized={"a": True, "b": 1},
        )
        payload = state.to_dict()
        self.assertEqual(payload["dialog_sizes"], {"ok": [640, 480], "long": [1, 2]})
        self.assertEqual(payload["dialog_maximized"], {"a": True})
        loaded = WorkspaceState.from_dict(
            {
                "dialog_sizes": {"x": [5, 6, 7], "y": [1]},
                "dialog_maximized": {"x": False, "y": "no"},
            }
        )
        self.assertEqual(
            (loaded.dialog_sizes, loaded.dialog_maximized),
            ({"x": [5, 6]}, {"x": False}),
        )
        for key in ("dialog_sizes", "dialog_maximized", "header_layouts"):
            for bad in (None, [], "x"):
                self.assertEqual(getattr(WorkspaceState.from_dict({key: bad}), key), {})

    def test_header_layout_widths_are_limited_to_30_through_2000_and_sort_is_normalized(
        self,
    ):
        layout = HeaderLayoutState.from_dict(
            {
                "widths": {
                    "lo": 29,
                    "min": 30,
                    "mid": 100,
                    "max": 2000,
                    "hi": 2001,
                    "text": "250",
                    "bad": "x",
                    "zero": 0,
                },
                "order": ["a", "b"],
                "sort_column": 5,
                "sort_descending": True,
            }
        )
        self.assertEqual(
            layout.widths, {"min": 30, "mid": 100, "max": 2000, "text": 250}
        )
        self.assertEqual(
            (layout.order, layout.sort_column, layout.sort_descending),
            (["a", "b"], "5", True),
        )
        written = HeaderLayoutState(
            {"lo": 29, "min": 30, "max": 2000, "hi": 2001}, ["a"], "", 1
        ).to_dict()
        self.assertEqual(
            written,
            {
                "widths": {"min": 30, "max": 2000},
                "order": ["a"],
                "sort_column": None,
                "sort_descending": True,
            },
        )
        self.assertIs(
            HeaderLayoutState.from_dict(
                {"order": [], "sort_descending": 1}
            ).sort_descending,
            False,
        )
        self.assertIs(HeaderLayoutState().sort_descending, False)

    def test_a_corrupt_header_order_resets_the_layout_on_read_and_write(self):
        self.assertEqual(
            HeaderLayoutState.from_dict({"order": ["a", "a"], "widths": {"a": 100}}),
            HeaderLayoutState(),
        )
        self.assertEqual(
            HeaderLayoutState(
                widths={"a": 100},
                order=["a", "a"],
                sort_column="a",
                sort_descending=True,
            ).to_dict(),
            {"widths": {}, "order": [], "sort_column": None, "sort_descending": False},
        )
        self.assertEqual(HeaderLayoutState.from_dict({"widths": {"a": 100}}).order, [])

    def test_selected_node_requires_a_known_kind_a_path_and_the_identifier_its_kind_needs(
        self,
    ):
        parse = ws.ProjectTreeSelectionState.from_dict
        self.assertEqual(
            parse({"kind": "database", "file_path": "C:/a.mdb"}),
            ws.ProjectTreeSelectionState("database", "C:/a.mdb"),
        )
        self.assertEqual(
            parse(
                {
                    "kind": "bid",
                    "file_path": "C:/a.mdb",
                    "bid_uid": 7,
                    "project_uid": "9",
                }
            ),
            ws.ProjectTreeSelectionState(
                "bid", "C:/a.mdb", bid_uid="7", project_uid=None
            ),
        )
        self.assertEqual(
            parse(
                {
                    "kind": "project",
                    "file_path": "C:/a.mdb",
                    "bid_uid": "3",
                    "project_uid": "9",
                }
            ),
            ws.ProjectTreeSelectionState(
                "project", "C:/a.mdb", bid_uid=None, project_uid="9"
            ),
        )
        self.assertEqual(
            parse(
                {
                    "kind": "database",
                    "file_path": "C:/a.mdb",
                    "bid_uid": "3",
                    "project_uid": "9",
                }
            ),
            ws.ProjectTreeSelectionState("database", "C:/a.mdb"),
        )
        rejected = (
            None,
            [],
            "x",
            {},
            {"kind": "folder", "file_path": "C:/a.mdb"},
            {"kind": None, "file_path": "C:/a.mdb"},
            {"kind": "database", "file_path": ""},
            {"kind": "database"},
            {"kind": "bid", "file_path": "C:/a.mdb"},
            {"kind": "bid", "file_path": "C:/a.mdb", "bid_uid": ""},
            {"kind": "bid", "file_path": "C:/a.mdb", "project_uid": "9"},
            {"kind": "project", "file_path": "C:/a.mdb"},
            {"kind": "project", "file_path": "C:/a.mdb", "bid_uid": "3"},
            {"kind": "project", "file_path": "", "project_uid": "9"},
        )
        for data in rejected:
            with self.subTest(data=data):
                self.assertIsNone(parse(data))
        self.assertEqual(
            ws.ProjectTreeSelectionState("bid", "p", "7").to_dict(),
            {"kind": "bid", "file_path": "p", "bid_uid": "7", "project_uid": None},
        )

    def test_project_workspace_distinguishes_missing_from_empty_expansion_and_cleans_items(
        self,
    ):
        loaded = ws.ProjectWorkspaceState.from_dict(
            {"expanded_node_keys": ["a", "", None, 3], "group_by_job_status": 1}
        )
        self.assertEqual(loaded.expanded_node_keys, ["a", "3"])
        self.assertIs(loaded.group_by_job_status, False)
        self.assertEqual(
            ws.ProjectWorkspaceState.from_dict(
                {"expanded_node_keys": []}
            ).expanded_node_keys,
            [],
        )
        self.assertIsNone(ws.ProjectWorkspaceState.from_dict({}).expanded_node_keys)
        self.assertEqual(
            ws.ProjectWorkspaceState.from_dict(
                {"expanded_node_keys": "ab"}
            ).expanded_node_keys,
            [],
        )
        self.assertIs(
            ws.ProjectWorkspaceState.from_dict(
                {"group_by_job_status": True}
            ).group_by_job_status,
            True,
        )
        selected = {"kind": "database", "file_path": "C:/a.mdb"}
        state = ws.ProjectWorkspaceState.from_dict({"selected_node": selected})
        self.assertEqual(
            state.selected_node, ws.ProjectTreeSelectionState("database", "C:/a.mdb")
        )
        self.assertEqual(
            state.to_dict()["selected_node"],
            {
                "kind": "database",
                "file_path": "C:/a.mdb",
                "bid_uid": None,
                "project_uid": None,
            },
        )
        self.assertIsNone(ws.ProjectWorkspaceState().to_dict()["selected_node"])
        keys = ["x"]
        written = ws.ProjectWorkspaceState(expanded_node_keys=keys).to_dict()[
            "expanded_node_keys"
        ]
        self.assertEqual(written, ["x"])
        self.assertIsNot(written, keys)

    def test_each_boolean_scalar_has_its_own_default_when_invalid(self):
        bad = 1
        main = ws.MainWindowWorkspaceState.from_dict(
            {"is_maximized": bad, "status_bar_visible": bad}
        )
        self.assertEqual((main.is_maximized, main.status_bar_visible), (True, True))
        takeoff = TakeoffWorkspaceState.from_dict(
            dict.fromkeys(
                (
                    "view_2d_tab_visible",
                    "view_3d_tab_visible",
                    "conditions_group_by_type",
                    "summary_group_by_area",
                    "summary_group_by_type",
                    "summary_group_by_page",
                ),
                bad,
            )
        )
        self.assertEqual(takeoff, TakeoffWorkspaceState())
        toolbar = ws.ToolbarVisibilityState.from_dict(
            {
                "main_toolbar_visible": bad,
                "view_toolbar_visible": bad,
                "takeoff_tools_toolbar_visible": bad,
            }
        )
        self.assertEqual(toolbar, ws.ToolbarVisibilityState())
        window = ws.DetachedWindowState.from_dict(
            {"open": bad, "is_maximized": bad, "is_fullscreen": bad, "geometry_b64": ""}
        )
        self.assertEqual(window, ws.DetachedWindowState())
        explicit = ws.ToolbarVisibilityState.from_dict(
            {
                "main_toolbar_visible": False,
                "view_toolbar_visible": False,
                "takeoff_tools_toolbar_visible": False,
            }
        )
        self.assertEqual(
            (
                explicit.main_toolbar_visible,
                explicit.view_toolbar_visible,
                explicit.takeoff_tools_toolbar_visible,
            ),
            (False, False, False),
        )

    def test_detached_windows_load_each_window_independently(self):
        loaded = ws.DetachedWindowsState.from_dict(
            {
                "mesh_view": {"open": True, "geometry_b64": "m"},
                "annotation_view": {"is_maximized": True},
                "view_window": {"is_fullscreen": True},
            }
        )
        self.assertEqual(
            loaded.mesh_view, ws.DetachedWindowState(True, "m", False, False)
        )
        self.assertEqual(
            loaded.annotation_view, ws.DetachedWindowState(False, None, True, False)
        )
        self.assertEqual(
            loaded.view_window, ws.DetachedWindowState(False, None, False, True)
        )
        self.assertEqual(ws.DetachedWindowState.from_dict({}), ws.DetachedWindowState())
        self.assertEqual(
            ws.DetachedWindowsState.from_dict({}), ws.DetachedWindowsState()
        )

    def test_takeoff_workspace_lists_and_dropdown_sizes_follow_the_coercion_rules(self):
        loaded = TakeoffWorkspaceState.from_dict(
            {
                "dropdown_popup_sizes": {"a": [10, 20, 30], "b": [0, 5]},
                "active_view": 5,
            }
        )
        self.assertEqual(loaded.dropdown_popup_sizes, {"a": [10, 20]})
        self.assertEqual(loaded.active_view, "3d")
        self.assertEqual(
            TakeoffWorkspaceState.from_dict({"active_view": "2D"}).active_view, "2d"
        )
        self.assertEqual(
            TakeoffWorkspaceState.from_dict({"active_view": "3D"}).active_view, "3d"
        )
        self.assertEqual(
            TakeoffWorkspaceState(dropdown_popup_sizes={1: [3, 4]}).to_dict()[
                "dropdown_popup_sizes"
            ],
            {"1": [3, 4]},
        )


class WorkspaceStateUnexpectedErrorTests(unittest.TestCase):
    class Exploding:
        def __int__(self):
            raise _not_an_integer()

    def test_only_type_value_and_overflow_errors_are_absorbed_while_loading(self):
        boom = self.Exploding()
        for name, load in (
            ("int_list", lambda: ws._coerce_int_list([1, boom])),
            ("size_dict", lambda: ws._coerce_size_dict({"a": [boom, 2]})),
            (
                "positive_int_dict",
                lambda: ws._coerce_positive_int_dict({"a": boom}),
            ),
            (
                "header_widths",
                lambda: HeaderLayoutState.from_dict({"widths": {"a": boom}}),
            ),
            (
                "schema_version",
                lambda: WorkspaceState.from_dict({"schema_version": boom}),
            ),
        ):
            with (
                self.subTest(coercion=name),
                self.assertRaisesRegex(RuntimeError, "not an integer"),
            ):
                load()


class WorkspaceStateDefaultsAndKeyCoercionTests(unittest.TestCase):
    class TextKey:
        """A mapping key whose text form is a given string (keys are compared by text)."""

        def __init__(self, text):
            self.text = text

        def __str__(self):
            return self.text

    def test_a_header_layout_starts_unsorted_with_no_columns(self):
        layout = HeaderLayoutState()
        self.assertIsNone(layout.sort_column)
        self.assertIs(layout.sort_descending, False)
        self.assertEqual((layout.widths, layout.order), ({}, []))
        self.assertEqual(
            layout.to_dict(),
            {"widths": {}, "order": [], "sort_column": None, "sort_descending": False},
        )
        self.assertIsNone(HeaderLayoutState.from_dict({}).sort_column)
        self.assertIsNone(HeaderLayoutState.from_dict({"sort_column": ""}).sort_column)

    def test_the_written_sort_direction_is_a_real_boolean(self):
        for value, expected in ((1, True), (0, False), ("yes", True), ("", False)):
            with self.subTest(value=value):
                written = HeaderLayoutState(
                    sort_descending=value, order=["a"]
                ).to_dict()
                self.assertIs(written["sort_descending"], expected)

    def test_non_text_keys_are_written_and_read_as_text(self):
        written = WorkspaceState(header_layouts={5: HeaderLayoutState()}).to_dict()
        self.assertEqual(list(written["header_layouts"]), ["5"])
        loaded = WorkspaceState.from_dict({"header_layouts": {5: {}}})
        self.assertEqual(list(loaded.header_layouts), ["5"])
        self.assertEqual(
            list(ws._load_workspace_annotation_styles({5: {}})),
            ["5"],
        )
        takeoff = TakeoffWorkspaceState(annotation_styles={5: AnnotationStyle()})
        self.assertEqual(list(takeoff.to_dict()["annotation_styles"]), ["5"])
        self.assertEqual(
            list(WorkspaceState(dialog_sizes={5: [3, 4]}).to_dict()["dialog_sizes"]),
            ["5"],
        )

    def test_annotation_style_keys_are_judged_by_their_text_form(self):
        text_style = AnnotationStyle(color="#123456", text_align=2)
        takeoff = TakeoffWorkspaceState(
            annotation_styles={
                self.TextKey("text"): text_style,
                self.TextKey("dimension"): AnnotationStyle(color="#654321"),
                self.TextKey("arrow"): AnnotationStyle(color="#112233"),
            }
        )
        written = takeoff.to_dict()["annotation_styles"]
        self.assertEqual(set(written), {"text", "arrow"})
        self.assertEqual(written["text"], {"text_align": 2})
        self.assertEqual(written["arrow"]["color"], "#112233")
        loaded = ws._load_workspace_annotation_styles(
            {
                self.TextKey("text"): {"color": "#123456", "text_align": 2},
                self.TextKey("highlight"): {"color": "#111111"},
                self.TextKey("rect"): {"color": "#abcdef"},
            }
        )
        self.assertEqual(set(loaded), {"text", "rect"})
        self.assertEqual(loaded["text"].text_align, 2)
        self.assertEqual(loaded["text"].color, "#ff0000")


class SavedPartsThatCouldNotBeReadTests(unittest.TestCase):
    def test_only_damaged_parts_of_a_saved_layout_are_named(self):
        def layout(width):
            return {
                "header_layouts": {
                    "summary": {"widths": {"name": width}, "order": ["name"]}
                }
            }

        def takeoff(name, value):
            return {"takeoff_workspace": {name: value}}

        sizes = "takeoff_workspace.dropdown_popup_sizes"
        for saved, unreadable in (
            (WorkspaceState().to_dict(), ()),
            (layout(220.0), ()),
            (layout("220"), ("header_layouts.summary.widths.name",)),
            (takeoff("annotation_styles", [1]), ()),
            (takeoff("dropdown_popup_sizes", {"a": [6, 7]}), ()),
            (takeoff("dropdown_popup_sizes", {"a": ["x", 1], "b": [0, 1]}), (sizes,)),
            ({"main_window": {"is_maximized": 1}}, ("main_window.is_maximized",)),
        ):
            with self.subTest(saved=saved):
                data = json.loads(json.dumps(saved))
                state, names = WorkspaceState.from_saved(data)
                self.assertEqual(names, unreadable)
                self.assertEqual(state, WorkspaceState.from_dict(data))
