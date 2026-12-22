import inspect
import unittest

from ost_visualizer.presentation import errors
from tests.helpers.raised import Raised

EXPECTED = {
    "annotation_insert_returned_identities_for_requested": (
        ("<len_result>", "<expected_count>"),
        Raised(
            ValueError,
            (
                "Annotation insert returned <len_result> identities for "
                "<expected_count> requested annotations"
            ),
        ),
    ),
    "annotation_restore_did_not_return": (
        (),
        Raised(
            ValueError,
            "Annotation restore did not return its authoritative identity map.",
        ),
    ),
    "annotation_restore_returned_an_incomplete_identity": (
        (),
        Raised(ValueError, "Annotation restore returned an incomplete identity map."),
    ),
    "annotation_restore_returned_annotations_for_requested": (
        ("<len_restored>", "<len_saved>"),
        Raised(
            ValueError,
            (
                "Annotation restore returned <len_restored> annotations for "
                "<len_saved> requested annotations"
            ),
        ),
    ),
    "annotation_style_button_requires_a_tool": (
        (),
        Raised(ValueError, "Annotation style button requires a tool-specific getter"),
    ),
    "annotation_style_button_requires_a_tool_2": (
        (),
        Raised(ValueError, "Annotation style button requires a tool-specific setter"),
    ),
    "annotation_style_menu_requires_a_tool": (
        (),
        Raised(ValueError, "Annotation style menu requires a tool-specific getter"),
    ),
    "annotation_style_menu_requires_a_tool_2": (
        (),
        Raised(ValueError, "Annotation style menu requires a tool-specific setter"),
    ),
    "boolean_operations_need_condition_type": (
        ("<get>",),
        Raised(ValueError, "Boolean operations need condition_type for takeoff <get>"),
    ),
    "cannot_encode_an_empty_image": (
        (),
        Raised(ValueError, "Cannot encode an empty image"),
    ),
    "cannot_recreate_takeoffs_with_cyclic_parent": (
        (),
        Raised(ValueError, "Cannot recreate takeoffs with cyclic parent references"),
    ),
    "committed_paste_is_missing_authoritative_uid": (
        (),
        Raised(RuntimeError, "Committed paste is missing authoritative UID maps"),
    ),
    "committed_takeoff_placement_completed_before_authoritative": (
        (),
        Raised(
            RuntimeError,
            (
                "Committed takeoff placement completed before authoritative takeoff "
                "projection"
            ),
        ),
    ),
    "copied_annotation_sources_and_specs": (
        (),
        Raised(ValueError, "Copied annotation sources and specs must stay aligned"),
    ),
    "detached_view_manager_initialization_cleanup_failed": (
        ([RuntimeError("<value>")],),
        Raised(
            ExceptionGroup,
            "Detached-view manager initialization cleanup failed (1 sub-exception)",
        ),
    ),
    "device_pixel_ratio_must_be_finite": (
        (),
        Raised(ValueError, "Device pixel ratio must be finite and positive"),
    ),
    "dock_module_is_stale": (
        ("<version>", "<expected>"),
        Raised(
            ImportError,
            (
                "The docking module ost_dock is an old build (interface <version>, "
                "expected <expected>); rebuild it with scripts/setup-cpp.ps1"
            ),
        ),
    ),
    "dock_module_unavailable": (
        ("<error>",),
        Raised(
            ImportError,
            (
                "The docking module ost_dock cannot be loaded (<error>); "
                "rebuild it with scripts/setup-cpp.ps1"
            ),
        ),
    ),
    "editable_detached_views_require_an_annotation": (
        (),
        Raised(
            ValueError,
            "Editable detached views require an annotation write coordinator",
        ),
    ),
    "editconditiondialog_requires_read_service": (
        (),
        Raised(ValueError, "EditConditionDialog requires read_service"),
    ),
    "eventbus_subscription_cleanup_failed": (
        ([RuntimeError("<errors>")],),
        Raised(
            ExceptionGroup, "EventBus subscription cleanup failed (1 sub-exception)"
        ),
    ),
    "font_resolution_requires_an_active_qt": (
        (),
        Raised(RuntimeError, "Font resolution requires an active Qt GUI application"),
    ),
    "header_columns_already_updating": (
        ("<view_id>",),
        Raised(RuntimeError, "Header columns already updating for <view_id>"),
    ),
    "history_annotation_is_no_longer_authoritative": (
        (),
        Raised(ValueError, "The history Annotation is no longer authoritative."),
    ),
    "holds_model": (
        ("<path_name>", "<model_id>"),
        Raised(ValueError, "<path_name> holds model '<model_id>'"),
    ),
    "insert_returned_identities_for_requested_s": (
        ("<item_label>", "<len_result>", "<expected_count>", "<lower>"),
        Raised(
            ValueError,
            (
                "<item_label> insert returned <len_result> identities for "
                "<expected_count> requested <lower>s"
            ),
        ),
    ),
    "invalid_default_sort_column_for_header": (
        ("<view_id>",),
        Raised(ValueError, "Invalid default sort column for header <view_id>"),
    ),
    "invalid_persisted_width_columns_for_header": (
        ("<view_id>",),
        Raised(ValueError, "Invalid persisted-width columns for header <view_id>"),
    ),
    "invalid_semantic_columns_for_header": (
        ("<view_id>",),
        Raised(ValueError, "Invalid semantic columns for header <view_id>"),
    ),
    "its_credit_lacks": (
        ("<path_name>", "<credit_field>"),
        Raised(ValueError, "<path_name>: its credit lacks <credit_field>"),
    ),
    "its_layout_data_is_incomplete": (
        ("<path_name>", "<error>"),
        Raised(ValueError, "<path_name>: its layout data is incomplete: '<error>'"),
    ),
    "logical_render_surface_dimensions": (
        (),
        Raised(ValueError, "Logical render-surface dimensions cannot be negative"),
    ),
    "no_installed_font_family": (
        ("<weight>", "<italic>"),
        Raised(
            ValueError,
            (
                "No installed font family has a lossless style matching "
                "weight=<weight> and italic=<italic>"
            ),
        ),
    ),
    "not_a_binary_gltf_file": ((), Raised(ValueError, "not a binary glTF file")),
    "open_mode_requires_authenticated_sql_connection": (
        (),
        Raised(ValueError, "Open mode requires authenticated SQL connection details"),
    ),
    "options_category_item_is_missing": (
        (),
        Raised(RuntimeError, "Options category item is missing its stable ID"),
    ),
    "page_elevation_identities_must_belong": (
        ("<unexpected>",),
        Raised(
            ValueError,
            (
                "Page elevation identities must belong to the scene request: "
                "<unexpected>"
            ),
        ),
    ),
    "page_elevations_must_be_finite": (
        (),
        Raised(ValueError, "Page elevations must be finite"),
    ),
    "pdf_changed_while_reading_page_metadata": (
        ("<path>",),
        Raised(OSError, "PDF changed while reading page metadata: <path>"),
    ),
    "pdf_metadata_loader_is_closed": (
        (),
        Raised(RuntimeError, "PDF metadata loader is closed"),
    ),
    "pdf_rendering_service_is_shut_down": (
        (),
        Raised(RuntimeError, "PDF rendering service is shut down"),
    ),
    "projectwritehandler_is_not_fully_initialized": (
        (),
        Raised(RuntimeError, "ProjectWriteHandler is not fully initialized"),
    ),
    "property_history_takeoff_is_no_longer": (
        (),
        Raised(ValueError, "The property history Takeoff is no longer authoritative."),
    ),
    "queued_project_creation_is_only_available": (
        (),
        Raised(ValueError, "Queued project creation is only available for SQL"),
    ),
    "reassignment_requires_its_captured_plan_context": (
        (),
        Raised(ValueError, "A reassignment requires its captured Plan context."),
    ),
    "renderer_did_not_load_kit_parts": (
        ("<missing>",),
        Raised(ValueError, "the renderer did not load kit parts: <missing>"),
    ),
    "saved_dock_layout_unreadable": (
        (),
        Raised(ValueError, "The saved dock layout is not readable text"),
    ),
    "specify_either_bid_ref_or_file": (
        (),
        Raised(ValueError, "Specify either bid_ref or file_path, not both"),
    ),
    "sql_cover_sheet_requires_the_collaboration": (
        (),
        Raised(
            RuntimeError, "SQL Cover Sheet requires the collaboration edit coordinator"
        ),
    ),
    "sql_new_project_requires_the_collaboration": (
        (),
        Raised(
            RuntimeError, "SQL New Project requires the collaboration edit coordinator"
        ),
    ),
    "takeoff_toolbar_bindings_must_match": (
        (),
        Raised(
            ValueError, "Takeoff toolbar bindings must match its ordered item catalog"
        ),
    ),
    "takeoff_uid_must_be_numeric": (
        ("<uid>",),
        Raised(ValueError, "Takeoff UID must be numeric for draw ordering: '<uid>'"),
    ),
    "there_is_no_tower_crane_kit": (
        ("<model_id>",),
        Raised(ValueError, "there is no tower crane kit for '<model_id>'"),
    ),
    "there_is_no_tower_crane_kit_2": (
        ("<model>",),
        Raised(ValueError, "there is no tower crane kit for model '<model>'"),
    ),
    "tower_crane_kit_has_no_credit": (
        ("<file_name>",),
        Raised(ValueError, "<file_name> has no credit"),
    ),
    "tower_crane_kit_is_unreadable": (
        ("<error>",),
        Raised(ValueError, "tower crane kit is unreadable: <error>"),
    ),
    "tower_crane_kit_lacks_parts": (
        ("<missing>",),
        Raised(ValueError, "tower crane kit lacks parts: <missing>"),
    ),
    "tower_crane_kit_version": (
        ("<version>", "<tower_crane_kit_version>"),
        Raised(
            ValueError,
            "tower crane kit version <version> is not <tower_crane_kit_version>",
        ),
    ),
    "tower_crane_layout_mirrors_or_flattens": (
        ("<part>",),
        Raised(ValueError, "tower crane layout mirrors or flattens <part>"),
    ),
    "ui_access_cleanup_failed": (
        ([RuntimeError("<failures>")],),
        Raised(ExceptionGroup, "UI access cleanup failed (1 sub-exception)"),
    ),
    "ui_access_initialization_and_cleanup_failed": (
        ([RuntimeError("<value>")],),
        Raised(
            ExceptionGroup,
            "UI access initialization and cleanup failed (1 sub-exception)",
        ),
    ),
    "ui_event_coordinator_cleanup_failed": (
        ([RuntimeError("<errors>")],),
        Raised(ExceptionGroup, "UI event coordinator cleanup failed (1 sub-exception)"),
    ),
    "unknown_annotation_tool_type": (
        ("<annotation_type>",),
        Raised(ValueError, "Unknown annotation tool type: '<annotation_type>'"),
    ),
    "unknown_section_cut": (
        ("<cut>",),
        Raised(ValueError, "Unknown section cut: '<cut>'"),
    ),
    "unknown_shortcut": (
        ("<shortcut_id_or_action_key>",),
        Raised(ValueError, "Unknown shortcut: <shortcut_id_or_action_key>"),
    ),
    "unknown_takeoff_transform": (
        ("<transform_kind>",),
        Raised(ValueError, "Unknown takeoff transform: <transform_kind>"),
    ),
    "unsupported_deferred_page_image_flag": (
        (),
        Raised(ValueError, "Unsupported deferred page image flag"),
    ),
    "unexpected_keyword_argument": (
        ("<function>", "<name>"),
        Raised(TypeError, "<function>() got an unexpected keyword argument '<name>'"),
    ),
    "unsupported_options_combo_value": (
        ("<data>",),
        Raised(ValueError, "Unsupported Options combo value: '<data>'"),
    ),
    "workspace_state_cleanup_failed": (
        ([RuntimeError("<errors>")],),
        Raised(ExceptionGroup, "Workspace-state cleanup failed (1 sub-exception)"),
    ),
}


class PresentationErrorFactoryTests(unittest.TestCase):
    def test_every_factory_builds_its_pinned_error(self):
        for name, (args, expected) in EXPECTED.items():
            with self.subTest(name):
                self.assertEqual(getattr(errors, name)(*args), expected)

    def test_every_factory_is_pinned(self):
        defined = {
            name
            for name, function in inspect.getmembers(errors, inspect.isfunction)
            if function.__module__ == errors.__name__
        }
        self.assertEqual(defined, set(EXPECTED))


if __name__ == "__main__":
    unittest.main()
