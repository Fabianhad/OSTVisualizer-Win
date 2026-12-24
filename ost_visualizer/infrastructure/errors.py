from ..shared.texts import (
    OST_IMPORTER_MESSAGE_THE_SQL_IMPORT_WRITER_DID_NOT_RETURN_AUTHORITATIVE_IDENTITIES,
)


def sql_import_writer_returned_no_result() -> RuntimeError:
    return RuntimeError(
        OST_IMPORTER_MESSAGE_THE_SQL_IMPORT_WRITER_DID_NOT_RETURN_AUTHORITATIVE_IDENTITIES
    )


def pending_operations_not_a_list() -> ValueError:
    return ValueError("Pending SQL operation data must contain a list")


def pending_operation_entry_not_an_object() -> ValueError:
    return ValueError("Pending SQL operation entries must be objects")


def pending_operation_field_not_text(key: str) -> ValueError:
    return ValueError(f"Pending SQL operation {key} must be a string")


def pending_operation_resources_not_a_list() -> ValueError:
    return ValueError("Pending SQL operation resources must be a list")


def pending_operation_resource_identity_not_text() -> ValueError:
    return ValueError("Pending SQL operation resource identities must be strings")


def unsafe_sql_identifier(name: object) -> ValueError:
    return ValueError(f"Refusing an unsafe SQL identifier: {name!r}")


def windows_machine_data_directory_is_unavailable() -> OSError:
    return OSError("Windows machine data directory is unavailable")


def this_database_cursor_does_not_accept() -> TypeError:
    return TypeError("This database cursor does not accept cursor options")


def boolean_values_are_not_valid_master() -> TypeError:
    return TypeError("Boolean values are not valid master-data identifiers")


def unsupported_master_data_identifier(value_name) -> TypeError:
    return TypeError(f"Unsupported master-data identifier: {value_name}")


def unsupported_access_type(access_type) -> ValueError:
    return ValueError(f"Unsupported Access type: {access_type}")


def unsupported_access_table_definition() -> ValueError:
    return ValueError("Unsupported Access table definition")


def unsupported_column_definition(table_name) -> ValueError:
    return ValueError(f"Unsupported column definition in {table_name}")


def sql_page_view_state_must_use() -> RuntimeError:
    return RuntimeError("SQL page view state must use per-user workspace persistence")


def sql_selected_page_state_must_use() -> RuntimeError:
    return RuntimeError(
        "SQL selected-page state must use per-user workspace persistence"
    )


def specify_either_an_identity_path() -> ValueError:
    return ValueError(
        "Specify either an identity path or an identity repository, not both"
    )


def unsupported_annotation_type(annotation_type) -> ValueError:
    return ValueError(f"Unsupported annotation type: {annotation_type}")


def bidtakeoffs_uid_does_not_satisfy(value) -> ValueError:
    return ValueError(
        f"BidTakeoffs.UID={value} does not satisfy the Takeoff domain contract"
    )


def invalid_uid_collection(label, uids) -> ValueError:
    return ValueError(f"Invalid {label} UID collection: {uids!r}")


def chunk_size_must_be_positive() -> ValueError:
    return ValueError("chunk_size must be positive")


def invalid_uid(label, uid) -> ValueError:
    return ValueError(f"Invalid {label} UID: {uid!r}")


def condition_was_not_found_in_bid(condition_uid, source_bid_uid) -> ValueError:
    return ValueError(
        f"Condition {condition_uid} was not found in bid {source_bid_uid}"
    )


def legend_position_requires_a_legends_xml() -> ValueError:
    return ValueError("Legend Position requires a Legends XML root")


def legend_position_coordinates_must_be_finite() -> ValueError:
    return ValueError("Legend Position coordinates must be finite")


def overlayrect_must_contain_exactly_four_values() -> ValueError:
    return ValueError("OverlayRect must contain exactly four values")


def overlayrect_values_must_be_finite() -> ValueError:
    return ValueError("OverlayRect values must be finite")


def overlayrect_width_and_height() -> ValueError:
    return ValueError("OverlayRect width and height cannot be negative")


def overlayrect_values_must_be_numeric() -> ValueError:
    return ValueError("OverlayRect values must be numeric")


def page_name_is_longer_than_characters(page_name_max_length) -> ValueError:
    return ValueError(f"Page name is longer than {page_name_max_length} characters")


def page_does_not_exist(page_uid) -> ValueError:
    return ValueError(f"Page {page_uid} does not exist")


def overlay_rotation_must_be_finite() -> ValueError:
    return ValueError("Overlay rotation must be finite")


def overlay_placement_needs_a_positive_size() -> ValueError:
    return ValueError("Overlay placement needs a positive size")


def page_requires_finite_positive_scale_factors(page_uid) -> ValueError:
    return ValueError(f"Page {page_uid} requires finite positive scale factors")


def cannot_delete_the_system_project_uid(
    deleted_bids_project_name, deleted_bids_project_uid
) -> ValueError:
    return ValueError(
        "Cannot delete the system project "
        f"{deleted_bids_project_name!r}"
        " (UID "
        f"{deleted_bids_project_uid}"
        ")",
    )


def unsupported_access_integer_value(value_name) -> TypeError:
    return TypeError(f"Unsupported Access integer value: {value_name}")


def boolean_values_are_not_valid_access() -> TypeError:
    return TypeError("Boolean values are not valid Access integer identifiers")


def bidareas_uid_cannot_be_updated(uid) -> RuntimeError:
    return RuntimeError(
        f"BidAreas.UID={uid} cannot be updated and deleted in one save."
    )


def unsupported_master_data_usage_kind() -> ValueError:
    return ValueError("Unsupported master-data usage kind")


def failed_to_close_mdb_connections(errors) -> ExceptionGroup:
    return ExceptionGroup("Failed to close MDB connections", errors)


def nested_mdb_connection_leases_must_use() -> RuntimeError:
    return RuntimeError("Nested MDB connection leases must use the same mode")


def shared_mdb_connection_is_unusable_after() -> RuntimeError:
    return RuntimeError(
        "The shared MDB connection is unusable after a cursor "
        "cleanup failed, a connection error or a failed health "
        "probe; it is closed when the outermost lease ends",
    )


def shared_mdb_connection_failed_its_health() -> RuntimeError:
    return RuntimeError(
        "The shared MDB connection failed its health probe for a "
        "nested lease; it is unusable after a cursor cleanup failed, "
        "a connection error or a failed health probe and is closed "
        "when the outermost lease ends",
    )


def vbscript_failed_rc(returncode, stderr) -> RuntimeError:
    return RuntimeError(f"VBScript failed (rc={returncode}): {stderr}")


def vbscript_completed_but_mdb_file() -> RuntimeError:
    return RuntimeError("VBScript completed but MDB file was not created")


def cannot_export_invalid_takeoff_graph(format_integrity_issues) -> ValueError:
    return ValueError(f"Cannot export invalid takeoff graph: {format_integrity_issues}")


def invalid_audit_key() -> ValueError:
    return ValueError("Invalid audit key")


def audit_folder_not_restricted() -> OSError:
    return OSError("The audit folder could not be restricted to the current user")


def sidecar_is_larger_than_the_5() -> ValueError:
    return ValueError("The sidecar is larger than the 5 MB limit")


def invalid_sidecar_key() -> ValueError:
    return ValueError("Invalid sidecar key")


def machine_identity_disappeared_during_initialization() -> OSError:
    return OSError("Machine identity disappeared during initialization")


def pinned_machine_identity_record_is_missing() -> OSError:
    return OSError("The pinned machine identity record is missing")


def pending_sql_operation_data() -> ValueError:
    return ValueError("Pending SQL operation data is not canonical")


def pending_sql_operation_data_2() -> ValueError:
    return ValueError("Pending SQL operation data has an unsupported version")


def pending_sql_operation_entries() -> ValueError:
    return ValueError("Pending SQL operation entries are not canonical")


def pending_sql_operation_bid_uid() -> ValueError:
    return ValueError("Pending SQL operation bid_uid must be an integer")


def pending_sql_operation_id_was_reused() -> ValueError:
    return ValueError("A pending SQL operation ID was reused for another request")


def pending_sql_operation_resources() -> ValueError:
    return ValueError("Pending SQL operation resources are not canonical")


def pending_sql_operation_resource_bid_uid() -> ValueError:
    return ValueError("Pending SQL operation resource bid_uid must be an integer")


def invalid_json(file_path) -> ValueError:
    return ValueError(f"Invalid JSON in {file_path}")


def unable_to_read(entity_name, file_path) -> OSError:
    return OSError(f"Unable to read {entity_name} {file_path}")


def empty_pem() -> ValueError:
    return ValueError("empty PEM")


def unexpected_trailing_public_key_data() -> ValueError:
    return ValueError("unexpected trailing public key data")


def unexpected_end_of_public_key_data() -> ValueError:
    return ValueError("unexpected end of public key data")


def invalid_integer() -> ValueError:
    return ValueError("invalid integer")


def invalid_null() -> ValueError:
    return ValueError("invalid null")


def unsupported_public_key_bit_string() -> ValueError:
    return ValueError("unsupported public key bit string")


def invalid_public_key_structure() -> ValueError:
    return ValueError("invalid public key structure")


def truncated_public_key_data() -> ValueError:
    return ValueError("truncated public key data")


def unsupported_public_key_length() -> ValueError:
    return ValueError("unsupported public key length")


def invalid_pem_encoding() -> ValueError:
    return ValueError("invalid PEM encoding")


def unsupported_public_key_algorithm() -> ValueError:
    return ValueError("unsupported public key algorithm")


def sql_mutation_context_requires_both_session() -> ValueError:
    return ValueError("SQL mutation context requires both session identities")


def sql_changelog_contains_invalid_changed_field() -> ValueError:
    return ValueError("SQL ChangeLog contains invalid changed-field data")


def sql_connection_value_contains_a_null() -> ValueError:
    return ValueError("SQL connection value contains a null character")


def sql_server_name_is_required() -> ValueError:
    return ValueError("SQL Server name is required")


def sql_connection_lease_is_closed() -> RuntimeError:
    return RuntimeError("SQL connection lease is closed")


def sql_server_username_and_password() -> ValueError:
    return ValueError("SQL Server username and password are required")


def credential_target_is_invalid() -> ValueError:
    return ValueError("Credential target is invalid")


def windows_credential_manager_is_unavailable() -> OSError:
    return OSError("Windows Credential Manager is unavailable")


def target_sql_server_database_is_required() -> ValueError:
    return ValueError("A target SQL Server database is required")


def unsupported_sql_application_lock_mode() -> ValueError:
    return ValueError("Unsupported SQL application-lock mode")


def sql_workspace_uid_must_be_positive(kind) -> ValueError:
    return ValueError(f"SQL workspace {kind} UID must be positive")


def authenticated_sql_user() -> RuntimeError:
    return RuntimeError(
        "The authenticated SQL user does not have a stable workspace identity"
    )


def workspace_page_does_not_belong() -> ValueError:
    return ValueError("The workspace page does not belong to the requested bid")


def sql_workspace_uid(kind) -> ValueError:
    return ValueError(f"SQL workspace {kind} UID must be an integer")


def unsupported_sql_import_type(type_name) -> RuntimeError:
    return RuntimeError(f"Unsupported SQL import type: {type_name}")


def sql_identity_has_not_been_generated() -> RuntimeError:
    return RuntimeError("SQL identity has not been generated yet")


def no_importable_columns(table) -> RuntimeError:
    return RuntimeError(f"No importable columns for {table}")


def imported_boolean_value_is_invalid() -> ValueError:
    return ValueError("Imported Boolean value is invalid")


def sql_server_did_not_return(table) -> RuntimeError:
    return RuntimeError(f"SQL Server did not return an identity for {table}")


def imported_date_value_is_invalid() -> ValueError:
    return ValueError("Imported date value is invalid")


def unresolved_imported_reference(table, column) -> RuntimeError:
    return RuntimeError(f"Unresolved imported reference {table}.{column}")


def waiting_sql_change_journal_data() -> ValueError:
    return ValueError("Waiting SQL change journal data is not canonical")
