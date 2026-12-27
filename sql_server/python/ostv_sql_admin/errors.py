def bootstrap_credential_is_invalid() -> RuntimeError:
    return RuntimeError("The bootstrap credential is invalid.")


def database_provisioning_ended_without_canonical_validation() -> RuntimeError:
    return RuntimeError("Database provisioning ended without canonical validation.")


def this_deployment_requires_supported_sql_server() -> RuntimeError:
    return RuntimeError(
        "This deployment requires supported SQL Server 2025 (major version 17)."
    )


def dedicated_administrator_access_is_not_available() -> RuntimeError:
    return RuntimeError("Dedicated administrator access is not available.")


def installed_sql_server_edition() -> RuntimeError:
    return RuntimeError(
        "The installed SQL Server edition does not match the private configuration.",
    )


def change_tracking_collaboration_feed_versions() -> RuntimeError:
    return RuntimeError("Change Tracking collaboration feed versions are unavailable.")


def validated_administrator_connection_is_not_encrypted() -> RuntimeError:
    return RuntimeError("The validated administrator connection is not encrypted.")


def application_login_has_a_forbidden_server() -> RuntimeError:
    return RuntimeError("The application login has a forbidden server role.")


def application_login_has_a_forbidden_database() -> RuntimeError:
    return RuntimeError("The application login has a forbidden database role.")


def application_database_role_membership() -> RuntimeError:
    return RuntimeError("The application database-role membership is not canonical.")


def application_login_has_forbidden_elevated_permissions() -> RuntimeError:
    return RuntimeError("The application login has forbidden elevated permissions.")


def restored_database_fingerprint_does_not_match() -> RuntimeError:
    return RuntimeError(
        "The restored database fingerprint does not match the native source."
    )


def refusing_operation_because_the_sql_container() -> RuntimeError:
    return RuntimeError(
        "Refusing operation because the SQL container ownership "
        "identity does not match.",
    )


def sql_server_did_not_create() -> RuntimeError:
    return RuntimeError("SQL Server did not create the expected backup file.")


def restore_verification_ended_without_a_result() -> RuntimeError:
    return RuntimeError("Restore verification ended without a result.")


def restore_source_is_outside_the_owned() -> RuntimeError:
    return RuntimeError("The restore source is outside the owned backup directory.")


def refusing_unmarked_cleanup_for_a_non() -> RuntimeError:
    return RuntimeError("Refusing unmarked cleanup for a non-temporary database name.")


def and_deterministic_cleanup_both_failed(operation, value) -> ExceptionGroup:
    return ExceptionGroup(f"{operation} and deterministic cleanup both failed.", value)


def cleanup_failed(operation, cleanup_errors) -> ExceptionGroup:
    return ExceptionGroup(f"{operation} cleanup failed.", cleanup_errors)


def set_ostv_confirm_destructive_for_migration(expected_opt_in) -> RuntimeError:
    return RuntimeError(
        f"Set OSTV_CONFIRM_DESTRUCTIVE={expected_opt_in} for migration restore."
    )


def migration_ended_without_a_validated_fingerprint() -> RuntimeError:
    return RuntimeError("Migration ended without a validated fingerprint.")


def migration_ended_without_canonical_validation() -> RuntimeError:
    return RuntimeError("Migration ended without canonical validation.")


def set_ostv_confirm_destructive_for_owned(expected) -> RuntimeError:
    return RuntimeError(
        f"Set OSTV_CONFIRM_DESTRUCTIVE={expected} for owned SQL resource removal."
    )


def set_ostv_confirm_destructive_cleanup_restore() -> RuntimeError:
    return RuntimeError(
        "Set OSTV_CONFIRM_DESTRUCTIVE=cleanup-restore-validation to "
        "remove owned restore-validation databases.",
    )


def application_lifecycle_validation_left_an_active() -> RuntimeError:
    return RuntimeError(
        "Application lifecycle validation left an active session, "
        "presence row, or lock.",
    )


def recovery_bootstrap_credential_is_invalid() -> RuntimeError:
    return RuntimeError("The recovery bootstrap credential is invalid.")


def dedicated_administrator_did_not_receive_sysadmin() -> RuntimeError:
    return RuntimeError("The dedicated administrator did not receive sysadmin.")


def restore_expects_exactly_one_data() -> RuntimeError:
    return RuntimeError("Restore expects exactly one data and one log file.")


def refusing_cleanup_while_ost_visualizer_sessions() -> RuntimeError:
    return RuntimeError("Refusing cleanup while OST Visualizer sessions are active.")


def restored_database_does_not_have_one() -> RuntimeError:
    return RuntimeError(
        "The restored database does not have one OST Visualizer metadata row."
    )


def expected_migration_fingerprint_is_unreadable() -> RuntimeError:
    return RuntimeError("The expected migration fingerprint is unreadable.")


def refusing_uninstall_while_ost_visualizer_sessions() -> RuntimeError:
    return RuntimeError("Refusing uninstall while OST Visualizer sessions are active.")


def lifecycle_validation_credentials_are_read() -> RuntimeError:
    return RuntimeError("Lifecycle validation credentials are read-only.")


def initial_collaboration_feed_reconciliation() -> RuntimeError:
    return RuntimeError("Initial collaboration feed reconciliation was not valid.")


def existing_secret_has_a_different_ownership(role) -> RuntimeError:
    return RuntimeError(f"The existing {role} secret has a different ownership marker.")


def restore_prefixed_database_has_an_unsafe() -> RuntimeError:
    return RuntimeError(
        "A restore-prefixed database has an unsafe name; cleanup was refused."
    )


def refusing_cleanup_while_application_sessions_use(name) -> RuntimeError:
    return RuntimeError(f"Refusing cleanup while application sessions use {name}.")


def configured_database_already_exists_without(quarantine) -> RuntimeError:
    return RuntimeError(
        "The configured database already exists without the OST "
        "Visualizer ownership marker. A copy-only backup was created "
        "at "
        f"{quarantine}"
        "; the database was not modified.",
    )


def stored_client_credential_no_longer_authenticates() -> RuntimeError:
    return RuntimeError(
        "The stored client credential no longer authenticates; run "
        "rotate_client_password.sh.",
    )


def existing_client_login_is_not_ours(login, expected) -> RuntimeError:
    return RuntimeError(
        f"The SQL login {login} already exists, does not accept the stored password "
        "and is not marked as created by this deployment. It was not changed. "
        f"Set OSTV_CONFIRM_CLIENT_LOGIN_CHANGE={expected} to give it the stored "
        "password.",
    )


def client_login_password_was_not_changed(login, expected) -> RuntimeError:
    return RuntimeError(
        f"The SQL login {login} is not marked as created by this deployment. "
        "Its password was not changed. "
        f"Set OSTV_CONFIRM_CLIENT_LOGIN_CHANGE={expected} to change it.",
    )


def client_password_rotation_and_rollback_both(value) -> ExceptionGroup:
    return ExceptionGroup(
        "Client password rotation and rollback both failed; "
        "administrator recovery is required.",
        value,
    )


def restore_database_lacks_the_expected_disposable() -> RuntimeError:
    return RuntimeError("A restore database lacks the expected disposable marker.")


def requested_configuration_key_is_not_available() -> RuntimeError:
    return RuntimeError(
        "The requested configuration key is not available to shell callers."
    )


def credential_file_has_an_invalid_shape(path_name) -> RuntimeError:
    return RuntimeError(f"Credential file has an invalid shape: {path_name}")


def credential_file_has_invalid_types(path_name) -> RuntimeError:
    return RuntimeError(f"Credential file has invalid types: {path_name}")


def credential_does_not_match_the_deployment(role) -> RuntimeError:
    return RuntimeError(
        f"The {role} credential does not match the deployment configuration."
    )


def is_required(expected_driver) -> RuntimeError:
    return RuntimeError(f"{expected_driver} is required.")


def refusing_an_unsafe_sql_database_identifier() -> RuntimeError:
    return RuntimeError("Refusing an unsafe SQL database identifier.")


def refusing_operation_because_the_ownership_marker(label) -> RuntimeError:
    return RuntimeError(
        f"Refusing operation because the {label} ownership marker does not match."
    )


def refusing_an_unsafe_sql_identifier() -> RuntimeError:
    return RuntimeError("Refusing an unsafe SQL identifier.")


def required_must_not_be_a_symbolic(label, path_name) -> RuntimeError:
    return RuntimeError(f"Required {label} must not be a symbolic link: {path_name}")


def permissions_must_be_0600(label, path_name) -> RuntimeError:
    return RuntimeError(f"The {label} permissions must be 0600: {path_name}")


def must_be_owned_by_root(label, path_name) -> RuntimeError:
    return RuntimeError(f"The {label} must be owned by root: {path_name}")


def permissions_must_be_0700(label, path_name) -> RuntimeError:
    return RuntimeError(f"The {label} permissions must be 0700: {path_name}")


def private_deployment_configuration_has_an_invalid() -> RuntimeError:
    return RuntimeError("The private deployment configuration has an invalid key set.")


def ostv_state_root_must_be_exactly(private_state_root) -> RuntimeError:
    return RuntimeError(f"OSTV_STATE_ROOT must be exactly {private_state_root}.")


def private_deployment_configuration_contains_unresolved_placeholders() -> RuntimeError:
    return RuntimeError(
        "The private deployment configuration contains unresolved placeholders."
    )


def ostv_sql_image() -> RuntimeError:
    return RuntimeError(
        "OSTV_SQL_IMAGE must be an official digest-pinned SQL Server 2025 image."
    )


def configured_container_name_is_invalid() -> RuntimeError:
    return RuntimeError("The configured container name is invalid.")


def configured_docker_network_name_is_invalid() -> RuntimeError:
    return RuntimeError("The configured Docker network name is invalid.")


def configured_sql_server_edition_is_invalid() -> RuntimeError:
    return RuntimeError("The configured SQL Server edition is invalid.")


def configured_sql_certificate_name_is_invalid() -> RuntimeError:
    return RuntimeError("The configured SQL certificate name is invalid.")


def public_sql_access_requires_one_global() -> RuntimeError:
    return RuntimeError(
        "Public SQL access requires one global IPv4 bind address and "
        "one or more unique global IPv4 /32 sources.",
    )


def wireguard_and_docker_subnets_must_use() -> RuntimeError:
    return RuntimeError(
        "The WireGuard and Docker subnets must use the same address family."
    )


def wireguard_server_address_is_not_usable() -> RuntimeError:
    return RuntimeError("The WireGuard server address is not usable.")


def sql_container_address_is_not_usable() -> RuntimeError:
    return RuntimeError("The SQL container address is not usable in the Docker subnet.")


def wireguard_and_docker_subnets() -> RuntimeError:
    return RuntimeError("The WireGuard and Docker subnets must not overlap.")


def private_state_root(root) -> RuntimeError:
    return RuntimeError(f"The private state root must not be a symbolic link: {root}")


def private_state_root_2(root) -> RuntimeError:
    return RuntimeError(f"The private state root must be a mode-0700 directory: {root}")


def private_state_root_must_be_owned(root) -> RuntimeError:
    return RuntimeError(f"The private state root must be owned by root: {root}")


def private_deployment_files_must_be_under(private_state_root) -> RuntimeError:
    return RuntimeError(f"Private deployment files must be under {private_state_root}.")


def configured_port_is_invalid(key) -> RuntimeError:
    return RuntimeError(f"The configured port {key} is invalid.")


def sql_connection_value_contains_a_null() -> RuntimeError:
    return RuntimeError("SQL connection value contains a null byte.")


def credential_file_is_unreadable(path_name) -> RuntimeError:
    return RuntimeError(f"Credential file is unreadable: {path_name}")


def required_is_missing(label, path_name) -> RuntimeError:
    return RuntimeError(f"Required {label} is missing: {path_name}")


def configured_administrator_login_is_sa() -> RuntimeError:
    return RuntimeError(
        "The administrator login OSTV_SQL_ADMIN_LOGIN must not be sa, because setup "
        "disables sa when it finishes. Set it to a separate login name.",
    )


def configured_client_login_is_an_administrator(login) -> RuntimeError:
    return RuntimeError(
        f"The configured client login {login} is the administrator login or sa. "
        "Set OSTV_SQL_CLIENT_LOGIN to a separate login.",
    )


def configured_sql_identifier_is_invalid(key) -> RuntimeError:
    return RuntimeError(f"The configured SQL identifier {key} is invalid.")


def configured_interface_name_is_invalid(key) -> RuntimeError:
    return RuntimeError(f"The configured interface name {key} is invalid.")


def private_deployment_contains_an_invalid_uuid() -> RuntimeError:
    return RuntimeError(
        "The private deployment contains an invalid UUID, address, or subnet."
    )


def private_deployment_configuration_is_unreadable() -> RuntimeError:
    return RuntimeError("The private deployment configuration is unreadable.")


def private_deployment_configuration_is_malformed() -> RuntimeError:
    return RuntimeError("The private deployment configuration is malformed.")


def required_private_state_root_is_missing(root) -> RuntimeError:
    return RuntimeError(f"Required private state root is missing: {root}")


def private_deployment_path_has_a_missing() -> RuntimeError:
    return RuntimeError("The private deployment path has a missing parent directory.")


def configured_public_wireguard_endpoint_is_invalid() -> RuntimeError:
    return RuntimeError("The configured public WireGuard endpoint is invalid.")


def public_sql_certificate_name() -> RuntimeError:
    return RuntimeError(
        "The public SQL certificate name does not resolve "
        "exclusively to the configured bind address.",
    )


def ostv_sa_password_is_missing() -> RuntimeError:
    return RuntimeError("OSTV_SA_PASSWORD is missing from the private configuration.")


def container_ownership_labels_do_not_match() -> RuntimeError:
    return RuntimeError(
        "Container ownership labels do not match private deployment state."
    )


def wireguard_peer_name_is_invalid() -> RuntimeError:
    return RuntimeError("The WireGuard peer name is invalid.")


def wireguard_peer_address_is_not_usable() -> RuntimeError:
    return RuntimeError(
        "The WireGuard peer address is not usable in the private subnet."
    )


def peer_or_an_undelivered_client_configuration() -> RuntimeError:
    return RuntimeError(
        "The peer or an undelivered client configuration already exists."
    )


def wireguard_peer_address_is_already_authorized() -> RuntimeError:
    return RuntimeError("The WireGuard peer address is already authorized.")


def invalid_wireguard_peer_record(path_name) -> RuntimeError:
    return RuntimeError(f"Invalid WireGuard peer record: {path_name}")


def invalid_wireguard_peer_name(path_name) -> RuntimeError:
    return RuntimeError(f"Invalid WireGuard peer name: {path_name}")


def wireguard_peer_filename_does_not_match(path_name) -> RuntimeError:
    return RuntimeError(f"WireGuard peer filename does not match its name: {path_name}")


def invalid_wireguard_public_key(path_name) -> RuntimeError:
    return RuntimeError(f"Invalid WireGuard public key: {path_name}")


def invalid_or_duplicate_wireguard_peer_address(path_name) -> RuntimeError:
    return RuntimeError(f"Invalid or duplicate WireGuard peer address: {path_name}")


def invalid_wireguard_key_file(path_name) -> RuntimeError:
    return RuntimeError(f"Invalid WireGuard key file: {path_name}")


def wireguard_server_public_key() -> RuntimeError:
    return RuntimeError("The WireGuard server public key must not be a symbolic link.")


def wireguard_server_public_key_permissions() -> RuntimeError:
    return RuntimeError("The WireGuard server public key permissions are invalid.")


def wireguard_server_public_key_2() -> RuntimeError:
    return RuntimeError("The WireGuard server public key must be owned by root.")


def host_command_failed_without_changing(detail) -> RuntimeError:
    return RuntimeError(
        f"Host command failed without changing the requested target: {detail}"
    )


def public_sql_certificate_name_2() -> RuntimeError:
    return RuntimeError("The public SQL certificate name does not resolve.")


def protected_credential_does_not_match(role) -> RuntimeError:
    return RuntimeError(
        f"The protected {role} credential does not match this deployment."
    )


def docker_returned_an_invalid_ownership_label() -> RuntimeError:
    return RuntimeError("Docker returned an invalid ownership label inventory.")


def wireguard_peer_address_is_invalid() -> RuntimeError:
    return RuntimeError("The WireGuard peer address is invalid.")


def invalid_wireguard_peer_address(path_name) -> RuntimeError:
    return RuntimeError(f"Invalid WireGuard peer address: {path_name}")


def credential_endpoint_synchronization_and_rollback_both(value) -> ExceptionGroup:
    return ExceptionGroup(
        "Credential endpoint synchronization and rollback both failed.", value
    )


def protected_bootstrap_credential_disagrees() -> RuntimeError:
    return RuntimeError(
        "The protected bootstrap credential disagrees with the private configuration.",
    )
