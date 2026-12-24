import inspect
import unittest

from ost_visualizer.application import errors
from tests.helpers.raised import Raised

EXPECTED = {
    "all_layers_visibility_update_requires": (
        (),
        Raised(
            ValueError,
            "An all-Layers visibility update requires a value and Layer UIDs",
        ),
    ),
    "annotationwriteservice_requires_bid_write_guard": (
        (),
        Raised(ValueError, "AnnotationWriteService requires bid_write_guard"),
    ),
    "annotationwriteservice_requires_concurrency_tokens": (
        (),
        Raised(ValueError, "AnnotationWriteService requires concurrency_tokens"),
    ),
    "annotationwriteservice_requires_mutation_executor": (
        (),
        Raised(ValueError, "AnnotationWriteService requires mutation_executor"),
    ),
    "annotationwriteservice_requires_project_data_service": (
        (),
        Raised(ValueError, "AnnotationWriteService requires project_data_service"),
    ),
    "annotationwriteservice_requires_session_registry": (
        (),
        Raised(ValueError, "AnnotationWriteService requires session_registry"),
    ),
    "app_config_updates": (
        (),
        Raised(TypeError, "App config updates must be a Config or mapping"),
    ),
    "bulk_layer_visibility_update_requires_layer": (
        (),
        Raised(ValueError, "A bulk Layer visibility update requires Layer UIDs"),
    ),
    "client_local_page_setting": (
        ("<setting_kind>",),
        Raised(
            ValueError,
            "Client-local page setting must not enter the SQL queue: <setting_kind>",
        ),
    ),
    "condition_type_usage_could_not_be_read": (
        (),
        Raised(RuntimeError, "Failed to validate condition type deletion."),
    ),
    "database_mutation_operation_ids": (
        (),
        Raised(ValueError, "Database mutation operation IDs must be UUIDs"),
    ),
    "database_mutation_result_ids": (
        (),
        Raised(ValueError, "Database mutation result IDs must be UUIDs"),
    ),
    "database_mutation_types_must_be_canonical": (
        (),
        Raised(ValueError, "Database mutation types must be canonical"),
    ),
    "durable_operation_ids_must_be_uuids": (
        (),
        Raised(ValueError, "Durable operation IDs must be UUIDs"),
    ),
    "durable_operation_result_has_a_noncanonical": (
        (),
        Raised(
            ValueError, "A durable operation result has a noncanonical mutation type"
        ),
    ),
    "durable_operation_result_has_an_invalid": (
        (),
        Raised(ValueError, "A durable operation result has an invalid request hash"),
    ),
    "durable_operation_result_is_incomplete": (
        (),
        Raised(ValueError, "A durable operation result is incomplete"),
    ),
    "existing_parent_binding_requires_a_parent": (
        (),
        Raised(ValueError, "An existing-parent binding requires a parent UID"),
    ),
    "existing_parent_bindings_must_name_unique": (
        (),
        Raised(
            ValueError,
            "Existing-parent bindings must name unique paste Takeoff sources",
        ),
    ),
    "geometry_mutation_identities_cannot_be_empty": (
        (),
        Raised(ValueError, "Geometry mutation identities cannot be empty"),
    ),
    "geometry_mutation_requires_at_least_one": (
        (),
        Raised(ValueError, "A geometry mutation requires at least one update"),
    ),
    "invalid": (("<label>",), Raised(ValueError, "Invalid <label>")),
    "invalid_annotation_collaboration_resource_identity": (
        (),
        Raised(ValueError, "Invalid annotation collaboration resource identity"),
    ),
    "invalid_license_activation_identity_version": (
        (),
        Raised(ValueError, "Invalid license activation identity version"),
    ),
    "invalid_pending_mutation_transition": (
        ("<state_value>", "<state_value_2>"),
        Raised(
            ValueError,
            "Invalid pending mutation transition: <state_value> -> <state_value_2>",
        ),
    ),
    "invalid_rowversion_from_database": (
        (),
        Raised(ValueError, "SQL Server returned an invalid rowversion token"),
    ),
    "invalid_windows_join_type": ((), Raised(ValueError, "Invalid Windows join type")),
    "license_operations_have_stopped": (
        (),
        Raised(RuntimeError, "License operations have stopped"),
    ),
    "license_orchestrator_cleanup_failed": (
        ([RuntimeError("<errors>")],),
        Raised(ExceptionGroup, "License orchestrator cleanup failed (1 sub-exception)"),
    ),
    "license_worker_cleanup_failed": (
        ([RuntimeError("<errors>")],),
        Raised(ExceptionGroup, "License worker cleanup failed (1 sub-exception)"),
    ),
    "local_draft_is_no_longer_active": (
        (),
        Raised(ValueError, "The local draft is no longer active"),
    ),
    "local_draft_must_affect": (
        (),
        Raised(ValueError, "A local draft must affect at least one resource"),
    ),
    "mutation_request_hashes_must_be_lowercase": (
        (),
        Raised(ValueError, "Mutation request hashes must be lowercase SHA-256 hex"),
    ),
    "only_a_committed_outcome_may_carry": (
        (),
        Raised(ValueError, "Only a committed outcome may carry a value"),
    ),
    "only_a_conflict_outcome_may_carry": (
        (),
        Raised(ValueError, "Only a conflict outcome may carry a conflict"),
    ),
    "only_a_failed_before_commit_outcome": (
        (),
        Raised(
            ValueError, "Only a failed-before-commit outcome may carry a failure reason"
        ),
    ),
    "only_a_rejected_outcome_may_carry": (
        (),
        Raised(ValueError, "Only a rejected outcome may carry a rejection reason"),
    ),
    "only_mutation_payload_format_version_1": (
        (),
        Raised(ValueError, "Only mutation payload format version 1 is supported"),
    ),
    "only_mutation_result_format_version_1": (
        (),
        Raised(ValueError, "Only mutation result format version 1 is supported"),
    ),
    "page_image_batch_requires_one_adjustment": (
        (),
        Raised(ValueError, "A page-image batch requires one adjustment set"),
    ),
    "page_setting_updates": (
        (),
        Raised(ValueError, "Page setting updates must be a non-empty list"),
    ),
    "page_setting_updates_must_be_valid": (
        (),
        Raised(ValueError, "Page setting updates must be valid JSON"),
    ),
    "page_view_state_requires_finite_numeric": (
        (),
        Raised(ValueError, "Page view state requires finite numeric values"),
    ),
    "page_view_zoom_must_be_greater": (
        (),
        Raised(ValueError, "Page view zoom must be greater than zero"),
    ),
    "paste_annotation_source_identities": (
        (),
        Raised(ValueError, "Paste annotation source identities must be unique"),
    ),
    "paste_annotation_sources_and_specifications": (
        (),
        Raised(ValueError, "Paste annotation sources and specifications must align"),
    ),
    "paste_annotation_sources_must_use_type": (
        (),
        Raised(
            ValueError, "Paste annotation sources must use type-qualified identities"
        ),
    ),
    "paste_takeoff_source_identities": (
        (),
        Raised(ValueError, "Paste takeoff source identities must be unique"),
    ),
    "paste_takeoff_sources_and_specifications": (
        (),
        Raised(ValueError, "Paste takeoff sources and specifications must align"),
    ),
    "pending_mutation_already_uses_this_operation": (
        (),
        Raised(ValueError, "A pending mutation already uses this operation ID"),
    ),
    "pending_mutation_is_no_longer_registered": (
        (),
        Raised(ValueError, "The pending mutation is no longer registered"),
    ),
    "pending_sql_operation_hashes": (
        (),
        Raised(
            ValueError, "Pending SQL operation hashes must be lowercase SHA-256 hex"
        ),
    ),
    "pending_sql_operation_ids": (
        (),
        Raised(ValueError, "Pending SQL operation IDs must be UUIDs"),
    ),
    "pending_sql_operation_record_is_incomplete": (
        (),
        Raised(ValueError, "A pending SQL operation record is incomplete"),
    ),
    "plan_item_deletion_requires": (
        (),
        Raised(ValueError, "A plan-item deletion requires at least one item"),
    ),
    "plan_item_paste_requires": (
        (),
        Raised(ValueError, "A plan-item paste requires at least one item"),
    ),
    "plan_property_updates": (
        (),
        Raised(ValueError, "Plan property updates must be a non-empty list"),
    ),
    "plan_property_updates_must_be_valid": (
        (),
        Raised(ValueError, "Plan property updates must be valid JSON"),
    ),
    "project_import_file_metadata": (
        (),
        Raised(ValueError, "Project import file metadata cannot be negative"),
    ),
    "project_import_requires_a_source_path": (
        (),
        Raised(ValueError, "A project import requires a source path"),
    ),
    "project_import_result_missing": (
        ("<result_name>",),
        Raised(RuntimeError, "The project import result is missing <result_name>."),
    ),
    "project_import_returned_no_result": (
        (),
        Raised(
            RuntimeError, "The project import did not return authoritative identities."
        ),
    ),
    "project_import_source_must_be_ost": (
        (),
        Raised(ValueError, "A project import source must be OST or OSP"),
    ),
    "project_write_values_must_be_valid": (
        (),
        Raised(ValueError, "Project write values must be valid JSON"),
    ),
    "project_write_values_not_an_object": (
        (),
        Raised(ValueError, "Project write values must be a JSON object"),
    ),
    "projection_token_belongs_to_another_barrier": (
        (),
        Raised(ValueError, "The projection token belongs to another barrier"),
    ),
    "projectwriteservice_requires_annotation_write_use_cases": (
        (),
        Raised(ValueError, "ProjectWriteService requires annotation write use cases"),
    ),
    "projectwriteservice_requires_bid_write_guard": (
        (),
        Raised(ValueError, "ProjectWriteService requires bid_write_guard"),
    ),
    "projectwriteservice_requires_concurrency_tokens": (
        (),
        Raised(ValueError, "ProjectWriteService requires concurrency_tokens"),
    ),
    "projectwriteservice_requires_mutation_executor": (
        (),
        Raised(ValueError, "ProjectWriteService requires mutation_executor"),
    ),
    "projectwriteservice_requires_project_data_service": (
        (),
        Raised(ValueError, "ProjectWriteService requires project_data_service"),
    ),
    "projectwriteservice_requires_session_registry": (
        (),
        Raised(ValueError, "ProjectWriteService requires session_registry"),
    ),
    "projectwriteservice_requires_sql_collaboration_provider": (
        (),
        Raised(ValueError, "ProjectWriteService requires sql_collaboration_provider"),
    ),
    "property_mutation_requires_at_least_one": (
        (),
        Raised(ValueError, "A property mutation requires at least one resource"),
    ),
    "queued_bid_deletion_requires": (
        (),
        Raised(ValueError, "A queued bid deletion requires at least one bid"),
    ),
    "queued_bid_duplication_requires": (
        (),
        Raised(ValueError, "A queued bid duplication requires at least one bid"),
    ),
    "queued_bid_move_requires": (
        (),
        Raised(ValueError, "A queued bid move requires at least one bid"),
    ),
    "queued_condition_deletion_requires_a_condition": (
        (),
        Raised(ValueError, "A queued condition deletion requires a condition"),
    ),
    "queued_condition_duplicate_requires_a_condition": (
        (),
        Raised(ValueError, "A queued condition duplicate requires a condition"),
    ),
    "queued_condition_reorder_requires_conditions": (
        (),
        Raised(ValueError, "A queued condition reorder requires conditions"),
    ),
    "queued_condition_type_update_requires_changes": (
        (),
        Raised(ValueError, "A queued condition-type update requires changes"),
    ),
    "queued_condition_update_requires_items": (
        (),
        Raised(ValueError, "A queued condition update requires items and changes"),
    ),
    "queued_default_layer_deletion_requires_layers": (
        (),
        Raised(ValueError, "A queued default-layer deletion requires layers"),
    ),
    "queued_folder_deletion_requires_a_folder": (
        (),
        Raised(ValueError, "A queued folder deletion requires a folder"),
    ),
    "queued_layer_deletion_requires": (
        (),
        Raised(ValueError, "A queued layer deletion requires at least one layer"),
    ),
    "queued_master_data_update_requires_changes": (
        (),
        Raised(ValueError, "A queued master-data update requires changes"),
    ),
    "queued_mutation_operation_ids": (
        (),
        Raised(ValueError, "Queued mutation operation IDs must be UUIDs"),
    ),
    "queued_mutation_requires_a_database_id": (
        (),
        Raised(ValueError, "A queued mutation requires a database ID"),
    ),
    "queued_mutation_requires_an_owning_surface": (
        (),
        Raised(ValueError, "A queued mutation requires an owning surface"),
    ),
    "queued_mutation_requires_at_least_one": (
        (),
        Raised(ValueError, "A queued mutation requires at least one resource"),
    ),
    "queued_mutation_result_ids": (
        (),
        Raised(ValueError, "Queued mutation result IDs must be UUIDs"),
    ),
    "queued_mutation_s_edit_lease": (
        (),
        Raised(
            ValueError, "A queued mutation's edit lease must own its affected resources"
        ),
    ),
    "queued_page_deletion_requires": (
        (),
        Raised(ValueError, "A queued page deletion requires at least one page"),
    ),
    "queued_project_deletion_requires": (
        (),
        Raised(ValueError, "A queued project deletion requires at least one project"),
    ),
    "queued_takeoff_placement_requires": (
        (),
        Raised(ValueError, "A queued takeoff placement requires at least one takeoff"),
    ),
    "rejection_reason_not_an_enum_member": (
        (),
        Raised(ValueError, "A rejection reason must be a MutationRejectionReason"),
    ),
    "remote_projection_registration_is_already_sealed": (
        (),
        Raised(RuntimeError, "Remote projection registration is already sealed"),
    ),
    "remote_projection_surface_id_is_required": (
        (),
        Raised(ValueError, "A remote projection surface ID is required"),
    ),
    "remote_projection_surface_is_already_registered": (
        ("<surface_id>",),
        Raised(
            ValueError, "Remote projection surface is already registered: <surface_id>"
        ),
    ),
    "requested_condition_folder_is_still": (
        (),
        Raised(ValueError, "A requested condition folder is still in use"),
    ),
    "resource_id_must_contain_1": (
        (),
        Raised(ValueError, "Resource ID must contain 1 to 128 characters"),
    ),
    "resource_type_must_contain_1": (
        (),
        Raised(ValueError, "Resource type must contain 1 to 64 characters"),
    ),
    "service_not_found": (
        ("<name>",),
        Raised(KeyError, "\"Service '<name>' not found\""),
    ),
    "sql_ai_changesets_must_use": (
        (),
        Raised(ValueError, "SQL AI changesets must use the collaboration queue"),
    ),
    "sql_bid_loads_must_run_through": (
        (),
        Raised(
            RuntimeError,
            "SQL bid loads must run through the background navigation service",
        ),
    ),
    "sql_paste_must_use_the_collaboration": (
        (),
        Raised(ValueError, "SQL paste must use the collaboration queue"),
    ),
    "sql_plan_geometry_must_use": (
        (),
        Raised(ValueError, "SQL plan geometry must use the collaboration queue"),
    ),
    "sql_plan_item_deletion_must_use": (
        (),
        Raised(ValueError, "SQL plan-item deletion must use the collaboration queue"),
    ),
    "sql_plan_properties_must_use": (
        (),
        Raised(ValueError, "SQL plan properties must use the collaboration queue"),
    ),
    "sql_server_rowversion_tokens_must_contain": (
        (),
        Raised(ValueError, "SQL Server rowversion tokens must contain 8 bytes"),
    ),
    "sql_workspace_persistence_has_stopped": (
        (),
        Raised(RuntimeError, "SQL workspace persistence has stopped"),
    ),
    "sql_workspace_state_requires_a_sql": (
        (),
        Raised(ValueError, "SQL workspace state requires a SQL Server database"),
    ),
    "sqlcollaborationcoordinator_requires_operation_journal": (
        (),
        Raised(ValueError, "SqlCollaborationCoordinator requires operation_journal"),
    ),
    "sqlcollaborationcoordinator_requires_pending_mutations": (
        (),
        Raised(ValueError, "SqlCollaborationCoordinator requires pending_mutations"),
    ),
    "successful_reconciliation_cannot_carry_a_failure": (
        (),
        Raised(ValueError, "A successful reconciliation cannot carry a failure kind"),
    ),
    "unjoined_computer_cannot_have_a_join": (
        (),
        Raised(ValueError, "An unjoined computer cannot have a join name"),
    ),
    "unknown_collaboration_resource_type": (
        ("<resource_type>",),
        Raised(ValueError, "Unknown collaboration resource type: <resource_type>"),
    ),
    "unknown_license_error_contract": (
        ("<error_name>",),
        Raised(ValueError, "Unknown license error contract: <error_name>"),
    ),
    "unknown_summary_grouping_level": (
        ("<level>",),
        Raised(ValueError, "Unknown summary grouping level: '<level>'"),
    ),
    "unsupported_collaboration_mutation_payload_value": (
        ("<value_name>",),
        Raised(
            TypeError, "Unsupported collaboration mutation payload value: <value_name>"
        ),
    ),
    "unsupported_default_layer_update": (
        (),
        Raised(ValueError, "Unsupported default-layer update"),
    ),
    "unsupported_mutation_rejection_reason": (
        ("<reason>",),
        Raised(ValueError, "Unsupported mutation rejection reason: '<reason>'"),
    ),
    "unsupported_page_setting_mutation": (
        (),
        Raised(ValueError, "Unsupported page setting mutation"),
    ),
    "unsupported_plan_property_mutation": (
        (),
        Raised(ValueError, "Unsupported plan property mutation"),
    ),
    "unsupported_queued_project_write": (
        (),
        Raised(ValueError, "Unsupported queued project write"),
    ),
}


class ApplicationErrorFactoryTests(unittest.TestCase):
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
