import inspect
import unittest

from ost_visualizer.infrastructure import errors
from tests.helpers.raised import Raised

EXPECTED = {
    "authenticated_sql_user": (
        (),
        Raised(
            RuntimeError,
            "The authenticated SQL user does not have a stable workspace identity",
        ),
    ),
    "bidareas_uid_cannot_be_updated": (
        ("<uid>",),
        Raised(
            RuntimeError,
            "BidAreas.UID=<uid> cannot be updated and deleted in one save.",
        ),
    ),
    "bidtakeoffs_uid_does_not_satisfy": (
        ("<value>",),
        Raised(
            ValueError,
            "BidTakeoffs.UID=<value> does not satisfy the Takeoff domain contract",
        ),
    ),
    "boolean_values_are_not_valid_access": (
        (),
        Raised(TypeError, "Boolean values are not valid Access integer identifiers"),
    ),
    "boolean_values_are_not_valid_master": (
        (),
        Raised(TypeError, "Boolean values are not valid master-data identifiers"),
    ),
    "cannot_delete_the_system_project_uid": (
        ("<deleted_bids_project_name>", "<deleted_bids_project_uid>"),
        Raised(
            ValueError,
            (
                "Cannot delete the system project '<deleted_bids_project_name>' (UID "
                "<deleted_bids_project_uid>)"
            ),
        ),
    ),
    "cannot_export_invalid_takeoff_graph": (
        ("<format_integrity_issues>",),
        Raised(
            ValueError, "Cannot export invalid takeoff graph: <format_integrity_issues>"
        ),
    ),
    "chunk_size_must_be_positive": (
        (),
        Raised(ValueError, "chunk_size must be positive"),
    ),
    "condition_was_not_found_in_bid": (
        ("<condition_uid>", "<source_bid_uid>"),
        Raised(
            ValueError,
            "Condition <condition_uid> was not found in bid <source_bid_uid>",
        ),
    ),
    "credential_target_is_invalid": (
        (),
        Raised(ValueError, "Credential target is invalid"),
    ),
    "empty_pem": ((), Raised(ValueError, "empty PEM")),
    "failed_to_close_mdb_connections": (
        ([RuntimeError("<errors>")],),
        Raised(ExceptionGroup, "Failed to close MDB connections (1 sub-exception)"),
    ),
    "imported_boolean_value_is_invalid": (
        (),
        Raised(ValueError, "Imported Boolean value is invalid"),
    ),
    "imported_date_value_is_invalid": (
        (),
        Raised(ValueError, "Imported date value is invalid"),
    ),
    "audit_folder_not_restricted": (
        (),
        Raised(OSError, "The audit folder could not be restricted to the current user"),
    ),
    "invalid_audit_key": ((), Raised(ValueError, "Invalid audit key")),
    "invalid_integer": ((), Raised(ValueError, "invalid integer")),
    "invalid_json": (
        ("<file_path>",),
        Raised(ValueError, "Invalid JSON in <file_path>"),
    ),
    "invalid_null": ((), Raised(ValueError, "invalid null")),
    "invalid_pem_encoding": ((), Raised(ValueError, "invalid PEM encoding")),
    "invalid_public_key_structure": (
        (),
        Raised(ValueError, "invalid public key structure"),
    ),
    "invalid_sidecar_key": ((), Raised(ValueError, "Invalid sidecar key")),
    "invalid_uid": (
        ("<label>", "<uid>"),
        Raised(ValueError, "Invalid <label> UID: '<uid>'"),
    ),
    "invalid_uid_collection": (
        ("<label>", "<uids>"),
        Raised(ValueError, "Invalid <label> UID collection: '<uids>'"),
    ),
    "legend_position_coordinates_must_be_finite": (
        (),
        Raised(ValueError, "Legend Position coordinates must be finite"),
    ),
    "legend_position_requires_a_legends_xml": (
        (),
        Raised(ValueError, "Legend Position requires a Legends XML root"),
    ),
    "machine_identity_disappeared_during_initialization": (
        (),
        Raised(OSError, "Machine identity disappeared during initialization"),
    ),
    "nested_mdb_connection_leases_must_use": (
        (),
        Raised(RuntimeError, "Nested MDB connection leases must use the same mode"),
    ),
    "no_importable_columns": (
        ("<table>",),
        Raised(RuntimeError, "No importable columns for <table>"),
    ),
    "overlay_placement_needs_a_positive_size": (
        (),
        Raised(ValueError, "Overlay placement needs a positive size"),
    ),
    "overlay_rotation_must_be_finite": (
        (),
        Raised(ValueError, "Overlay rotation must be finite"),
    ),
    "overlayrect_must_contain_exactly_four_values": (
        (),
        Raised(ValueError, "OverlayRect must contain exactly four values"),
    ),
    "overlayrect_values_must_be_finite": (
        (),
        Raised(ValueError, "OverlayRect values must be finite"),
    ),
    "overlayrect_values_must_be_numeric": (
        (),
        Raised(ValueError, "OverlayRect values must be numeric"),
    ),
    "overlayrect_width_and_height": (
        (),
        Raised(ValueError, "OverlayRect width and height cannot be negative"),
    ),
    "page_does_not_exist": (
        ("<page_uid>",),
        Raised(ValueError, "Page <page_uid> does not exist"),
    ),
    "page_name_is_longer_than_characters": (
        ("<page_name_max_length>",),
        Raised(
            ValueError, "Page name is longer than <page_name_max_length> characters"
        ),
    ),
    "page_requires_finite_positive_scale_factors": (
        ("<page_uid>",),
        Raised(ValueError, "Page <page_uid> requires finite positive scale factors"),
    ),
    "pending_operation_entry_not_an_object": (
        (),
        Raised(ValueError, "Pending SQL operation entries must be objects"),
    ),
    "pending_operation_field_not_text": (
        ("<key>",),
        Raised(ValueError, "Pending SQL operation <key> must be a string"),
    ),
    "pending_operation_resource_identity_not_text": (
        (),
        Raised(ValueError, "Pending SQL operation resource identities must be strings"),
    ),
    "pending_operation_resources_not_a_list": (
        (),
        Raised(ValueError, "Pending SQL operation resources must be a list"),
    ),
    "pending_operations_not_a_list": (
        (),
        Raised(ValueError, "Pending SQL operation data must contain a list"),
    ),
    "pending_sql_operation_bid_uid": (
        (),
        Raised(ValueError, "Pending SQL operation bid_uid must be an integer"),
    ),
    "pending_sql_operation_data": (
        (),
        Raised(ValueError, "Pending SQL operation data is not canonical"),
    ),
    "pending_sql_operation_data_2": (
        (),
        Raised(ValueError, "Pending SQL operation data has an unsupported version"),
    ),
    "pending_sql_operation_entries": (
        (),
        Raised(ValueError, "Pending SQL operation entries are not canonical"),
    ),
    "pending_sql_operation_id_was_reused": (
        (),
        Raised(ValueError, "A pending SQL operation ID was reused for another request"),
    ),
    "pending_sql_operation_resource_bid_uid": (
        (),
        Raised(ValueError, "Pending SQL operation resource bid_uid must be an integer"),
    ),
    "pending_sql_operation_resources": (
        (),
        Raised(ValueError, "Pending SQL operation resources are not canonical"),
    ),
    "pinned_machine_identity_record_is_missing": (
        (),
        Raised(OSError, "The pinned machine identity record is missing"),
    ),
    "shared_mdb_connection_failed_its_health": (
        (),
        Raised(
            RuntimeError,
            (
                "The shared MDB connection failed its health probe for a nested lease; "
                "it is unusable after a cursor cleanup failed, a connection error or a "
                "failed health probe and is closed when the outermost lease ends"
            ),
        ),
    ),
    "shared_mdb_connection_is_unusable_after": (
        (),
        Raised(
            RuntimeError,
            (
                "The shared MDB connection is unusable after a cursor cleanup failed, "
                "a connection error or a failed health probe; it is closed when the "
                "outermost lease ends"
            ),
        ),
    ),
    "sidecar_is_larger_than_the_5": (
        (),
        Raised(ValueError, "The sidecar is larger than the 5 MB limit"),
    ),
    "specify_either_an_identity_path": (
        (),
        Raised(
            ValueError,
            "Specify either an identity path or an identity repository, not both",
        ),
    ),
    "sql_changelog_contains_invalid_changed_field": (
        (),
        Raised(ValueError, "SQL ChangeLog contains invalid changed-field data"),
    ),
    "sql_connection_lease_is_closed": (
        (),
        Raised(RuntimeError, "SQL connection lease is closed"),
    ),
    "sql_connection_value_contains_a_null": (
        (),
        Raised(ValueError, "SQL connection value contains a null character"),
    ),
    "sql_identity_has_not_been_generated": (
        (),
        Raised(RuntimeError, "SQL identity has not been generated yet"),
    ),
    "sql_import_writer_returned_no_result": (
        (),
        Raised(
            RuntimeError,
            "The SQL import writer did not return authoritative identities.",
        ),
    ),
    "sql_mutation_context_requires_both_session": (
        (),
        Raised(ValueError, "SQL mutation context requires both session identities"),
    ),
    "sql_page_view_state_must_use": (
        (),
        Raised(
            RuntimeError, "SQL page view state must use per-user workspace persistence"
        ),
    ),
    "sql_selected_page_state_must_use": (
        (),
        Raised(
            RuntimeError,
            "SQL selected-page state must use per-user workspace persistence",
        ),
    ),
    "sql_server_did_not_return": (
        ("<table>",),
        Raised(RuntimeError, "SQL Server did not return an identity for <table>"),
    ),
    "sql_server_name_is_required": (
        (),
        Raised(ValueError, "SQL Server name is required"),
    ),
    "sql_server_username_and_password": (
        (),
        Raised(ValueError, "SQL Server username and password are required"),
    ),
    "sql_workspace_uid": (
        ("<kind>",),
        Raised(ValueError, "SQL workspace <kind> UID must be an integer"),
    ),
    "sql_workspace_uid_must_be_positive": (
        ("<kind>",),
        Raised(ValueError, "SQL workspace <kind> UID must be positive"),
    ),
    "target_sql_server_database_is_required": (
        (),
        Raised(ValueError, "A target SQL Server database is required"),
    ),
    "this_database_cursor_does_not_accept": (
        (),
        Raised(TypeError, "This database cursor does not accept cursor options"),
    ),
    "truncated_public_key_data": ((), Raised(ValueError, "truncated public key data")),
    "unable_to_read": (
        ("<entity_name>", "<file_path>"),
        Raised(OSError, "Unable to read <entity_name> <file_path>"),
    ),
    "unexpected_end_of_public_key_data": (
        (),
        Raised(ValueError, "unexpected end of public key data"),
    ),
    "unexpected_trailing_public_key_data": (
        (),
        Raised(ValueError, "unexpected trailing public key data"),
    ),
    "unresolved_imported_reference": (
        ("<table>", "<column>"),
        Raised(RuntimeError, "Unresolved imported reference <table>.<column>"),
    ),
    "unsafe_sql_identifier": (
        ("<name>",),
        Raised(ValueError, "Refusing an unsafe SQL identifier: '<name>'"),
    ),
    "unsupported_access_integer_value": (
        ("<value_name>",),
        Raised(TypeError, "Unsupported Access integer value: <value_name>"),
    ),
    "unsupported_access_table_definition": (
        (),
        Raised(ValueError, "Unsupported Access table definition"),
    ),
    "unsupported_access_type": (
        ("<access_type>",),
        Raised(ValueError, "Unsupported Access type: <access_type>"),
    ),
    "unsupported_annotation_type": (
        ("<annotation_type>",),
        Raised(ValueError, "Unsupported annotation type: <annotation_type>"),
    ),
    "unsupported_column_definition": (
        ("<table_name>",),
        Raised(ValueError, "Unsupported column definition in <table_name>"),
    ),
    "unsupported_master_data_identifier": (
        ("<value_name>",),
        Raised(TypeError, "Unsupported master-data identifier: <value_name>"),
    ),
    "unsupported_master_data_usage_kind": (
        (),
        Raised(ValueError, "Unsupported master-data usage kind"),
    ),
    "unsupported_public_key_algorithm": (
        (),
        Raised(ValueError, "unsupported public key algorithm"),
    ),
    "unsupported_public_key_bit_string": (
        (),
        Raised(ValueError, "unsupported public key bit string"),
    ),
    "unsupported_public_key_length": (
        (),
        Raised(ValueError, "unsupported public key length"),
    ),
    "unsupported_sql_application_lock_mode": (
        (),
        Raised(ValueError, "Unsupported SQL application-lock mode"),
    ),
    "unsupported_sql_import_type": (
        ("<type_name>",),
        Raised(RuntimeError, "Unsupported SQL import type: <type_name>"),
    ),
    "vbscript_completed_but_mdb_file": (
        (),
        Raised(RuntimeError, "VBScript completed but MDB file was not created"),
    ),
    "vbscript_failed_rc": (
        ("<returncode>", "<stderr>"),
        Raised(RuntimeError, "VBScript failed (rc=<returncode>): <stderr>"),
    ),
    "waiting_sql_change_journal_data": (
        (),
        Raised(ValueError, "Waiting SQL change journal data is not canonical"),
    ),
    "windows_credential_manager_is_unavailable": (
        (),
        Raised(OSError, "Windows Credential Manager is unavailable"),
    ),
    "windows_machine_data_directory_is_unavailable": (
        (),
        Raised(OSError, "Windows machine data directory is unavailable"),
    ),
    "workspace_page_does_not_belong": (
        (),
        Raised(ValueError, "The workspace page does not belong to the requested bid"),
    ),
}


class InfrastructureErrorFactoryTests(unittest.TestCase):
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
