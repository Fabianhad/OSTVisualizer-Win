from ..shared.texts import (
    PROJECT_WRITE_SERVICE_MESSAGE_FAILED_TO_VALIDATE_CONDITION_TYPE_DELETION,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_IMPORT_DID_NOT_RETURN,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_IMPORT_RESULT_IS_MISSING,
)


def invalid_rowversion_from_database() -> ValueError:
    return ValueError("SQL Server returned an invalid rowversion token")


def rejection_reason_not_an_enum_member() -> ValueError:
    return ValueError("A rejection reason must be a MutationRejectionReason")


def project_write_values_not_an_object() -> ValueError:
    return ValueError("Project write values must be a JSON object")


def invalid_windows_join_type() -> ValueError:
    return ValueError("Invalid Windows join type")


def project_import_returned_no_result() -> RuntimeError:
    return RuntimeError(PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_IMPORT_DID_NOT_RETURN)


def project_import_result_missing(result_name: str) -> RuntimeError:
    return RuntimeError(
        PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_IMPORT_RESULT_IS_MISSING.format(
            result_name=result_name
        )
    )


def condition_type_usage_could_not_be_read() -> RuntimeError:
    return RuntimeError(
        PROJECT_WRITE_SERVICE_MESSAGE_FAILED_TO_VALIDATE_CONDITION_TYPE_DELETION
    )


def unsupported_mutation_rejection_reason(reason) -> ValueError:
    return ValueError(f"Unsupported mutation rejection reason: {reason!r}")


def unsupported_collaboration_mutation_payload_value(value_name) -> TypeError:
    return TypeError(f"Unsupported collaboration mutation payload value: {value_name}")


def only_a_rejected_outcome_may_carry() -> ValueError:
    return ValueError("Only a rejected outcome may carry a rejection reason")


def successful_reconciliation_cannot_carry_a_failure() -> ValueError:
    return ValueError("A successful reconciliation cannot carry a failure kind")


def resource_type_must_contain_1() -> ValueError:
    return ValueError("Resource type must contain 1 to 64 characters")


def resource_id_must_contain_1() -> ValueError:
    return ValueError("Resource ID must contain 1 to 128 characters")


def sql_server_rowversion_tokens_must_contain() -> ValueError:
    return ValueError("SQL Server rowversion tokens must contain 8 bytes")


def plan_item_deletion_requires() -> ValueError:
    return ValueError("A plan-item deletion requires at least one item")


def paste_takeoff_sources_and_specifications() -> ValueError:
    return ValueError("Paste takeoff sources and specifications must align")


def paste_annotation_sources_and_specifications() -> ValueError:
    return ValueError("Paste annotation sources and specifications must align")


def plan_item_paste_requires() -> ValueError:
    return ValueError("A plan-item paste requires at least one item")


def paste_takeoff_source_identities() -> ValueError:
    return ValueError("Paste takeoff source identities must be unique")


def existing_parent_bindings_must_name_unique() -> ValueError:
    return ValueError("Existing-parent bindings must name unique paste Takeoff sources")


def paste_annotation_source_identities() -> ValueError:
    return ValueError("Paste annotation source identities must be unique")


def geometry_mutation_requires_at_least_one() -> ValueError:
    return ValueError("A geometry mutation requires at least one update")


def geometry_mutation_identities_cannot_be_empty() -> ValueError:
    return ValueError("Geometry mutation identities cannot be empty")


def unsupported_plan_property_mutation() -> ValueError:
    return ValueError("Unsupported plan property mutation")


def plan_property_updates() -> ValueError:
    return ValueError("Plan property updates must be a non-empty list")


def unsupported_page_setting_mutation() -> ValueError:
    return ValueError("Unsupported page setting mutation")


def page_setting_updates() -> ValueError:
    return ValueError("Page setting updates must be a non-empty list")


def unsupported_queued_project_write() -> ValueError:
    return ValueError("Unsupported queued project write")


def project_import_requires_a_source_path() -> ValueError:
    return ValueError("A project import requires a source path")


def project_import_source_must_be_ost() -> ValueError:
    return ValueError("A project import source must be OST or OSP")


def project_import_file_metadata() -> ValueError:
    return ValueError("Project import file metadata cannot be negative")


def queued_mutation_requires_a_database_id() -> ValueError:
    return ValueError("A queued mutation requires a database ID")


def queued_mutation_requires_an_owning_surface() -> ValueError:
    return ValueError("A queued mutation requires an owning surface")


def queued_mutation_requires_at_least_one() -> ValueError:
    return ValueError("A queued mutation requires at least one resource")


def only_mutation_payload_format_version_1() -> ValueError:
    return ValueError("Only mutation payload format version 1 is supported")


def pending_sql_operation_record_is_incomplete() -> ValueError:
    return ValueError("A pending SQL operation record is incomplete")


def pending_sql_operation_hashes() -> ValueError:
    return ValueError("Pending SQL operation hashes must be lowercase SHA-256 hex")


def only_a_conflict_outcome_may_carry() -> ValueError:
    return ValueError("Only a conflict outcome may carry a conflict")


def mutation_request_hashes_must_be_lowercase() -> ValueError:
    return ValueError("Mutation request hashes must be lowercase SHA-256 hex")


def only_mutation_result_format_version_1() -> ValueError:
    return ValueError("Only mutation result format version 1 is supported")


def only_a_failed_before_commit_outcome() -> ValueError:
    return ValueError("Only a failed-before-commit outcome may carry a failure reason")


def only_a_committed_outcome_may_carry() -> ValueError:
    return ValueError("Only a committed outcome may carry a value")


def existing_parent_binding_requires_a_parent() -> ValueError:
    return ValueError("An existing-parent binding requires a parent UID")


def paste_annotation_sources_must_use_type() -> ValueError:
    return ValueError("Paste annotation sources must use type-qualified identities")


def plan_property_updates_must_be_valid() -> ValueError:
    return ValueError("Plan property updates must be valid JSON")


def page_setting_updates_must_be_valid() -> ValueError:
    return ValueError("Page setting updates must be valid JSON")


def project_write_values_must_be_valid() -> ValueError:
    return ValueError("Project write values must be valid JSON")


def queued_mutation_operation_ids() -> ValueError:
    return ValueError("Queued mutation operation IDs must be UUIDs")


def queued_mutation_s_edit_lease() -> ValueError:
    return ValueError("A queued mutation's edit lease must own its affected resources")


def pending_sql_operation_ids() -> ValueError:
    return ValueError("Pending SQL operation IDs must be UUIDs")


def queued_mutation_result_ids() -> ValueError:
    return ValueError("Queued mutation result IDs must be UUIDs")


def database_mutation_operation_ids() -> ValueError:
    return ValueError("Database mutation operation IDs must be UUIDs")


def database_mutation_types_must_be_canonical() -> ValueError:
    return ValueError("Database mutation types must be canonical")


def database_mutation_result_ids() -> ValueError:
    return ValueError("Database mutation result IDs must be UUIDs")


def durable_operation_ids_must_be_uuids() -> ValueError:
    return ValueError("Durable operation IDs must be UUIDs")


def durable_operation_result_has_an_invalid() -> ValueError:
    return ValueError("A durable operation result has an invalid request hash")


def durable_operation_result_is_incomplete() -> ValueError:
    return ValueError("A durable operation result is incomplete")


def durable_operation_result_has_a_noncanonical() -> ValueError:
    return ValueError("A durable operation result has a noncanonical mutation type")


def invalid_annotation_collaboration_resource_identity() -> ValueError:
    return ValueError("Invalid annotation collaboration resource identity")


def unknown_collaboration_resource_type(resource_type) -> ValueError:
    return ValueError(f"Unknown collaboration resource type: {resource_type}")


def invalid(label) -> ValueError:
    return ValueError(f"Invalid {label}")


def invalid_license_activation_identity_version() -> ValueError:
    return ValueError("Invalid license activation identity version")


def unjoined_computer_cannot_have_a_join() -> ValueError:
    return ValueError("An unjoined computer cannot have a join name")


def remote_projection_surface_id_is_required() -> ValueError:
    return ValueError("A remote projection surface ID is required")


def projection_token_belongs_to_another_barrier() -> ValueError:
    return ValueError("The projection token belongs to another barrier")


def remote_projection_registration_is_already_sealed() -> RuntimeError:
    return RuntimeError("Remote projection registration is already sealed")


def remote_projection_surface_is_already_registered(surface_id) -> ValueError:
    return ValueError(f"Remote projection surface is already registered: {surface_id}")


def page_view_state_requires_finite_numeric() -> ValueError:
    return ValueError("Page view state requires finite numeric values")


def page_view_zoom_must_be_greater() -> ValueError:
    return ValueError("Page view zoom must be greater than zero")


def license_orchestrator_cleanup_failed(errors) -> ExceptionGroup:
    return ExceptionGroup("License orchestrator cleanup failed", errors)


def license_worker_cleanup_failed(errors) -> ExceptionGroup:
    return ExceptionGroup("License worker cleanup failed", errors)


def license_operations_have_stopped() -> RuntimeError:
    return RuntimeError("License operations have stopped")


def service_not_found(name) -> KeyError:
    return KeyError(f"Service '{name}' not found")


def annotationwriteservice_requires_bid_write_guard() -> ValueError:
    return ValueError("AnnotationWriteService requires bid_write_guard")


def annotationwriteservice_requires_mutation_executor() -> ValueError:
    return ValueError("AnnotationWriteService requires mutation_executor")


def annotationwriteservice_requires_session_registry() -> ValueError:
    return ValueError("AnnotationWriteService requires session_registry")


def annotationwriteservice_requires_concurrency_tokens() -> ValueError:
    return ValueError("AnnotationWriteService requires concurrency_tokens")


def annotationwriteservice_requires_project_data_service() -> ValueError:
    return ValueError("AnnotationWriteService requires project_data_service")


def app_config_updates() -> TypeError:
    return TypeError("App config updates must be a Config or mapping")


def local_draft_must_affect() -> ValueError:
    return ValueError("A local draft must affect at least one resource")


def local_draft_is_no_longer_active() -> ValueError:
    return ValueError("The local draft is no longer active")


def pending_mutation_already_uses_this_operation() -> ValueError:
    return ValueError("A pending mutation already uses this operation ID")


def pending_mutation_is_no_longer_registered() -> ValueError:
    return ValueError("The pending mutation is no longer registered")


def invalid_pending_mutation_transition(state_value, state_value_2) -> ValueError:
    return ValueError(
        f"Invalid pending mutation transition: {state_value} -> {state_value_2}"
    )


def projectwriteservice_requires_bid_write_guard() -> ValueError:
    return ValueError("ProjectWriteService requires bid_write_guard")


def projectwriteservice_requires_project_data_service() -> ValueError:
    return ValueError("ProjectWriteService requires project_data_service")


def projectwriteservice_requires_mutation_executor() -> ValueError:
    return ValueError("ProjectWriteService requires mutation_executor")


def projectwriteservice_requires_session_registry() -> ValueError:
    return ValueError("ProjectWriteService requires session_registry")


def projectwriteservice_requires_concurrency_tokens() -> ValueError:
    return ValueError("ProjectWriteService requires concurrency_tokens")


def projectwriteservice_requires_sql_collaboration_provider() -> ValueError:
    return ValueError("ProjectWriteService requires sql_collaboration_provider")


def projectwriteservice_requires_annotation_write_use_cases() -> ValueError:
    return ValueError("ProjectWriteService requires annotation write use cases")


def queued_takeoff_placement_requires() -> ValueError:
    return ValueError("A queued takeoff placement requires at least one takeoff")


def sql_plan_item_deletion_must_use() -> ValueError:
    return ValueError("SQL plan-item deletion must use the collaboration queue")


def sql_plan_geometry_must_use() -> ValueError:
    return ValueError("SQL plan geometry must use the collaboration queue")


def sql_plan_properties_must_use() -> ValueError:
    return ValueError("SQL plan properties must use the collaboration queue")


def property_mutation_requires_at_least_one() -> ValueError:
    return ValueError("A property mutation requires at least one resource")


def sql_paste_must_use_the_collaboration() -> ValueError:
    return ValueError("SQL paste must use the collaboration queue")


def sql_ai_changesets_must_use() -> ValueError:
    return ValueError("SQL AI changesets must use the collaboration queue")


def queued_bid_move_requires() -> ValueError:
    return ValueError("A queued bid move requires at least one bid")


def queued_bid_duplication_requires() -> ValueError:
    return ValueError("A queued bid duplication requires at least one bid")


def queued_bid_deletion_requires() -> ValueError:
    return ValueError("A queued bid deletion requires at least one bid")


def queued_project_deletion_requires() -> ValueError:
    return ValueError("A queued project deletion requires at least one project")


def queued_condition_type_update_requires_changes() -> ValueError:
    return ValueError("A queued condition-type update requires changes")


def queued_default_layer_deletion_requires_layers() -> ValueError:
    return ValueError("A queued default-layer deletion requires layers")


def unsupported_default_layer_update() -> ValueError:
    return ValueError("Unsupported default-layer update")


def queued_master_data_update_requires_changes() -> ValueError:
    return ValueError("A queued master-data update requires changes")


def queued_page_deletion_requires() -> ValueError:
    return ValueError("A queued page deletion requires at least one page")


def queued_condition_deletion_requires_a_condition() -> ValueError:
    return ValueError("A queued condition deletion requires a condition")


def queued_condition_duplicate_requires_a_condition() -> ValueError:
    return ValueError("A queued condition duplicate requires a condition")


def queued_condition_update_requires_items() -> ValueError:
    return ValueError("A queued condition update requires items and changes")


def queued_condition_reorder_requires_conditions() -> ValueError:
    return ValueError("A queued condition reorder requires conditions")


def queued_folder_deletion_requires_a_folder() -> ValueError:
    return ValueError("A queued folder deletion requires a folder")


def requested_condition_folder_is_still() -> ValueError:
    return ValueError("A requested condition folder is still in use")


def queued_layer_deletion_requires() -> ValueError:
    return ValueError("A queued layer deletion requires at least one layer")


def bulk_layer_visibility_update_requires_layer() -> ValueError:
    return ValueError("A bulk Layer visibility update requires Layer UIDs")


def client_local_page_setting(setting_kind) -> ValueError:
    return ValueError(
        f"Client-local page setting must not enter the SQL queue: {setting_kind}"
    )


def all_layers_visibility_update_requires() -> ValueError:
    return ValueError("An all-Layers visibility update requires a value and Layer UIDs")


def page_image_batch_requires_one_adjustment() -> ValueError:
    return ValueError("A page-image batch requires one adjustment set")


def sqlcollaborationcoordinator_requires_pending_mutations() -> ValueError:
    return ValueError("SqlCollaborationCoordinator requires pending_mutations")


def sqlcollaborationcoordinator_requires_operation_journal() -> ValueError:
    return ValueError("SqlCollaborationCoordinator requires operation_journal")


def sql_workspace_state_requires_a_sql() -> ValueError:
    return ValueError("SQL workspace state requires a SQL Server database")


def sql_workspace_persistence_has_stopped() -> RuntimeError:
    return RuntimeError("SQL workspace persistence has stopped")


def unknown_license_error_contract(error_name) -> ValueError:
    return ValueError(f"Unknown license error contract: {error_name}")


def unknown_summary_grouping_level(level) -> ValueError:
    return ValueError(f"Unknown summary grouping level: {level!r}")


def sql_bid_loads_must_run_through() -> RuntimeError:
    return RuntimeError(
        "SQL bid loads must run through the background navigation service"
    )
