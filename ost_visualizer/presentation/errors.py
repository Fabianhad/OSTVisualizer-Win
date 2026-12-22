def tower_crane_kit_has_no_credit(file_name: str) -> ValueError:
    return ValueError(f"{file_name} has no credit")


def there_is_no_tower_crane_kit(model_id) -> ValueError:
    return ValueError(f"there is no tower crane kit for {model_id!r}")


def renderer_did_not_load_kit_parts(missing) -> ValueError:
    return ValueError(f"the renderer did not load kit parts: {missing}")


def unknown_section_cut(cut) -> ValueError:
    return ValueError(f"Unknown section cut: {cut!r}")


def page_elevation_identities_must_belong(unexpected) -> ValueError:
    return ValueError(
        f"Page elevation identities must belong to the scene request: {unexpected}"
    )


def page_elevations_must_be_finite() -> ValueError:
    return ValueError("Page elevations must be finite")


def specify_either_bid_ref_or_file() -> ValueError:
    return ValueError("Specify either bid_ref or file_path, not both")


def unknown_takeoff_transform(transform_kind) -> ValueError:
    return ValueError(f"Unknown takeoff transform: {transform_kind}")


def takeoff_toolbar_bindings_must_match() -> ValueError:
    return ValueError("Takeoff toolbar bindings must match its ordered item catalog")


def dock_module_unavailable(error: ImportError) -> ImportError:
    return ImportError(
        f"The docking module ost_dock cannot be loaded ({error}); "
        "rebuild it with scripts/setup-cpp.ps1"
    )


def dock_module_is_stale(version: int, expected: int) -> ImportError:
    return ImportError(
        f"The docking module ost_dock is an old build (interface {version}, "
        f"expected {expected}); rebuild it with scripts/setup-cpp.ps1"
    )


def saved_dock_layout_unreadable() -> ValueError:
    return ValueError("The saved dock layout is not readable text")


def eventbus_subscription_cleanup_failed(errors) -> ExceptionGroup:
    return ExceptionGroup("EventBus subscription cleanup failed", errors)


def ui_event_coordinator_cleanup_failed(errors) -> ExceptionGroup:
    return ExceptionGroup("UI event coordinator cleanup failed", errors)


def unsupported_deferred_page_image_flag() -> ValueError:
    return ValueError("Unsupported deferred page image flag")


def workspace_state_cleanup_failed(errors) -> ExceptionGroup:
    return ExceptionGroup("Workspace-state cleanup failed", errors)


def pdf_metadata_loader_is_closed() -> RuntimeError:
    return RuntimeError("PDF metadata loader is closed")


def pdf_changed_while_reading_page_metadata(path) -> OSError:
    return OSError(f"PDF changed while reading page metadata: {path}")


def editconditiondialog_requires_read_service() -> ValueError:
    return ValueError("EditConditionDialog requires read_service")


def unsupported_options_combo_value(data) -> ValueError:
    return ValueError(f"Unsupported Options combo value: {data!r}")


def options_category_item_is_missing() -> RuntimeError:
    return RuntimeError("Options category item is missing its stable ID")


def open_mode_requires_authenticated_sql_connection() -> ValueError:
    return ValueError("Open mode requires authenticated SQL connection details")


def reassignment_requires_its_captured_plan_context() -> ValueError:
    return ValueError("A reassignment requires its captured Plan context.")


def sql_new_project_requires_the_collaboration() -> RuntimeError:
    return RuntimeError("SQL New Project requires the collaboration edit coordinator")


def sql_cover_sheet_requires_the_collaboration() -> RuntimeError:
    return RuntimeError("SQL Cover Sheet requires the collaboration edit coordinator")


def committed_takeoff_placement_completed_before_authoritative() -> RuntimeError:
    return RuntimeError(
        "Committed takeoff placement completed before authoritative takeoff projection",
    )


def committed_paste_is_missing_authoritative_uid() -> RuntimeError:
    return RuntimeError("Committed paste is missing authoritative UID maps")


def property_history_takeoff_is_no_longer() -> ValueError:
    return ValueError("The property history Takeoff is no longer authoritative.")


def projectwritehandler_is_not_fully_initialized() -> RuntimeError:
    return RuntimeError("ProjectWriteHandler is not fully initialized")


def queued_project_creation_is_only_available() -> ValueError:
    return ValueError("Queued project creation is only available for SQL")


def detached_view_manager_initialization_cleanup_failed(value) -> ExceptionGroup:
    return ExceptionGroup("Detached-view manager initialization cleanup failed", value)


def unknown_shortcut(shortcut_id_or_action_key) -> ValueError:
    return ValueError(f"Unknown shortcut: {shortcut_id_or_action_key}")


def ui_access_cleanup_failed(failures) -> ExceptionGroup:
    return ExceptionGroup("UI access cleanup failed", failures)


def ui_access_initialization_and_cleanup_failed(value) -> ExceptionGroup:
    return ExceptionGroup("UI access initialization and cleanup failed", value)


def takeoff_uid_must_be_numeric(uid) -> ValueError:
    return ValueError(f"Takeoff UID must be numeric for draw ordering: {uid!r}")


def cannot_encode_an_empty_image() -> ValueError:
    return ValueError("Cannot encode an empty image")


def history_annotation_is_no_longer_authoritative() -> ValueError:
    return ValueError("The history Annotation is no longer authoritative.")


def annotation_restore_returned_an_incomplete_identity() -> ValueError:
    return ValueError("Annotation restore returned an incomplete identity map.")


def annotation_restore_did_not_return() -> ValueError:
    return ValueError(
        "Annotation restore did not return its authoritative identity map."
    )


def annotation_insert_returned_identities_for_requested(
    len_result, expected_count
) -> ValueError:
    return ValueError(
        "Annotation insert returned "
        f"{len_result}"
        " identities for "
        f"{expected_count}"
        " requested annotations",
    )


def copied_annotation_sources_and_specs() -> ValueError:
    return ValueError("Copied annotation sources and specs must stay aligned")


def insert_returned_identities_for_requested_s(
    item_label, len_result, expected_count, lower
) -> ValueError:
    return ValueError(
        f"{item_label}"
        " insert returned "
        f"{len_result}"
        " identities for "
        f"{expected_count}"
        " requested "
        f"{lower}"
        "s",
    )


def cannot_recreate_takeoffs_with_cyclic_parent() -> ValueError:
    return ValueError("Cannot recreate takeoffs with cyclic parent references")


def annotation_restore_returned_annotations_for_requested(
    len_restored, len_saved
) -> ValueError:
    return ValueError(
        "Annotation restore returned "
        f"{len_restored}"
        " annotations for "
        f"{len_saved}"
        " requested annotations",
    )


def unknown_annotation_tool_type(annotation_type) -> ValueError:
    return ValueError(f"Unknown annotation tool type: {annotation_type!r}")


def annotation_style_menu_requires_a_tool() -> ValueError:
    return ValueError("Annotation style menu requires a tool-specific getter")


def annotation_style_menu_requires_a_tool_2() -> ValueError:
    return ValueError("Annotation style menu requires a tool-specific setter")


def annotation_style_button_requires_a_tool() -> ValueError:
    return ValueError("Annotation style button requires a tool-specific getter")


def annotation_style_button_requires_a_tool_2() -> ValueError:
    return ValueError("Annotation style button requires a tool-specific setter")


def font_resolution_requires_an_active_qt() -> RuntimeError:
    return RuntimeError("Font resolution requires an active Qt GUI application")


def no_installed_font_family(weight, italic) -> ValueError:
    return ValueError(
        "No installed font family has a lossless style matching "
        "weight="
        f"{weight}"
        " and italic="
        f"{italic}",
    )


def invalid_semantic_columns_for_header(view_id) -> ValueError:
    return ValueError(f"Invalid semantic columns for header {view_id}")


def invalid_default_sort_column_for_header(view_id) -> ValueError:
    return ValueError(f"Invalid default sort column for header {view_id}")


def invalid_persisted_width_columns_for_header(view_id) -> ValueError:
    return ValueError(f"Invalid persisted-width columns for header {view_id}")


def header_columns_already_updating(view_id) -> RuntimeError:
    return RuntimeError(f"Header columns already updating for {view_id}")


def not_a_binary_gltf_file() -> ValueError:
    return ValueError("not a binary glTF file")


def tower_crane_kit_version(version, tower_crane_kit_version) -> ValueError:
    return ValueError(
        f"tower crane kit version {version} is not {tower_crane_kit_version}"
    )


def tower_crane_kit_lacks_parts(missing) -> ValueError:
    return ValueError(f"tower crane kit lacks parts: {missing}")


def tower_crane_kit_is_unreadable(error) -> ValueError:
    return ValueError(f"tower crane kit is unreadable: {error}")


def tower_crane_layout_mirrors_or_flattens(part) -> ValueError:
    return ValueError(f"tower crane layout mirrors or flattens {part}")


def holds_model(path_name, model_id) -> ValueError:
    return ValueError(f"{path_name} holds model {model_id!r}")


def there_is_no_tower_crane_kit_2(model) -> ValueError:
    return ValueError(f"there is no tower crane kit for model {model!r}")


def its_credit_lacks(path_name, credit_field) -> ValueError:
    return ValueError(f"{path_name}: its credit lacks {credit_field}")


def its_layout_data_is_incomplete(path_name, error) -> ValueError:
    return ValueError(f"{path_name}: its layout data is incomplete: {error!r}")


def boolean_operations_need_condition_type(get) -> ValueError:
    return ValueError(f"Boolean operations need condition_type for takeoff {get}")


def pdf_rendering_service_is_shut_down() -> RuntimeError:
    return RuntimeError("PDF rendering service is shut down")


def logical_render_surface_dimensions() -> ValueError:
    return ValueError("Logical render-surface dimensions cannot be negative")


def device_pixel_ratio_must_be_finite() -> ValueError:
    return ValueError("Device pixel ratio must be finite and positive")


def editable_detached_views_require_an_annotation() -> ValueError:
    return ValueError("Editable detached views require an annotation write coordinator")


def unexpected_keyword_argument(function_name: str, name: str) -> TypeError:
    return TypeError(f"{function_name}() got an unexpected keyword argument {name!r}")
