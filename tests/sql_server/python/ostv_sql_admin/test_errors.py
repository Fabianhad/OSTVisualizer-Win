import inspect
import unittest

from sql_server.python.ostv_sql_admin import errors
from tests.helpers.raised import Raised

EXPECTED = {
    "and_deterministic_cleanup_both_failed": (
        ([RuntimeError("<operation>")], [RuntimeError("<value>")]),
        Raised(
            ExceptionGroup,
            (
                "[RuntimeError('<operation>')] and deterministic cleanup both failed. "
                "(1 sub-exception)"
            ),
        ),
    ),
    "application_database_role_membership": (
        (),
        Raised(
            RuntimeError, "The application database-role membership is not canonical."
        ),
    ),
    "application_lifecycle_validation_left_an_active": (
        (),
        Raised(
            RuntimeError,
            (
                "Application lifecycle validation left an active session, presence "
                "row, or lock."
            ),
        ),
    ),
    "application_login_has_a_forbidden_database": (
        (),
        Raised(RuntimeError, "The application login has a forbidden database role."),
    ),
    "application_login_has_a_forbidden_server": (
        (),
        Raised(RuntimeError, "The application login has a forbidden server role."),
    ),
    "application_login_has_forbidden_elevated_permissions": (
        (),
        Raised(
            RuntimeError, "The application login has forbidden elevated permissions."
        ),
    ),
    "bootstrap_credential_is_invalid": (
        (),
        Raised(RuntimeError, "The bootstrap credential is invalid."),
    ),
    "change_tracking_collaboration_feed_versions": (
        (),
        Raised(
            RuntimeError, "Change Tracking collaboration feed versions are unavailable."
        ),
    ),
    "cleanup_failed": (
        ([RuntimeError("<operation>")], [RuntimeError("<cleanup_errors>")]),
        Raised(
            ExceptionGroup,
            "[RuntimeError('<operation>')] cleanup failed. (1 sub-exception)",
        ),
    ),
    "client_password_rotation_and_rollback_both": (
        ([RuntimeError("<value>")],),
        Raised(
            ExceptionGroup,
            (
                "Client password rotation and rollback both failed; administrator "
                "recovery is required. (1 sub-exception)"
            ),
        ),
    ),
    "configured_container_name_is_invalid": (
        (),
        Raised(RuntimeError, "The configured container name is invalid."),
    ),
    "configured_database_already_exists_without": (
        ("<quarantine>",),
        Raised(
            RuntimeError,
            (
                "The configured database already exists without the OST Visualizer "
                "ownership marker. A copy-only backup was created at <quarantine>; the "
                "database was not modified."
            ),
        ),
    ),
    "configured_docker_network_name_is_invalid": (
        (),
        Raised(RuntimeError, "The configured Docker network name is invalid."),
    ),
    "configured_interface_name_is_invalid": (
        ("<key>",),
        Raised(RuntimeError, "The configured interface name <key> is invalid."),
    ),
    "configured_port_is_invalid": (
        ("<key>",),
        Raised(RuntimeError, "The configured port <key> is invalid."),
    ),
    "configured_public_wireguard_endpoint_is_invalid": (
        (),
        Raised(RuntimeError, "The configured public WireGuard endpoint is invalid."),
    ),
    "configured_sql_certificate_name_is_invalid": (
        (),
        Raised(RuntimeError, "The configured SQL certificate name is invalid."),
    ),
    "configured_administrator_login_is_sa": (
        (),
        Raised(
            RuntimeError,
            (
                "The administrator login OSTV_SQL_ADMIN_LOGIN must not be sa, because "
                "setup disables sa when it finishes. Set it to a separate login name."
            ),
        ),
    ),
    "configured_client_login_is_an_administrator": (
        ("<login>",),
        Raised(
            RuntimeError,
            (
                "The configured client login <login> is the administrator login or "
                "sa. Set OSTV_SQL_CLIENT_LOGIN to a separate login."
            ),
        ),
    ),
    "configured_sql_identifier_is_invalid": (
        ("<key>",),
        Raised(RuntimeError, "The configured SQL identifier <key> is invalid."),
    ),
    "configured_sql_server_edition_is_invalid": (
        (),
        Raised(RuntimeError, "The configured SQL Server edition is invalid."),
    ),
    "container_ownership_labels_do_not_match": (
        (),
        Raised(
            RuntimeError,
            "Container ownership labels do not match private deployment state.",
        ),
    ),
    "credential_does_not_match_the_deployment": (
        ("<role>",),
        Raised(
            RuntimeError,
            "The <role> credential does not match the deployment configuration.",
        ),
    ),
    "credential_endpoint_synchronization_and_rollback_both": (
        ([RuntimeError("<value>")],),
        Raised(
            ExceptionGroup,
            (
                "Credential endpoint synchronization and rollback both failed. (1 "
                "sub-exception)"
            ),
        ),
    ),
    "credential_file_has_an_invalid_shape": (
        ("<path_name>",),
        Raised(RuntimeError, "Credential file has an invalid shape: <path_name>"),
    ),
    "credential_file_has_invalid_types": (
        ("<path_name>",),
        Raised(RuntimeError, "Credential file has invalid types: <path_name>"),
    ),
    "credential_file_is_unreadable": (
        ("<path_name>",),
        Raised(RuntimeError, "Credential file is unreadable: <path_name>"),
    ),
    "database_provisioning_ended_without_canonical_validation": (
        (),
        Raised(
            RuntimeError, "Database provisioning ended without canonical validation."
        ),
    ),
    "dedicated_administrator_access_is_not_available": (
        (),
        Raised(RuntimeError, "Dedicated administrator access is not available."),
    ),
    "dedicated_administrator_did_not_receive_sysadmin": (
        (),
        Raised(RuntimeError, "The dedicated administrator did not receive sysadmin."),
    ),
    "docker_returned_an_invalid_ownership_label": (
        (),
        Raised(RuntimeError, "Docker returned an invalid ownership label inventory."),
    ),
    "client_login_password_was_not_changed": (
        ("<login>", "<expected>"),
        Raised(
            RuntimeError,
            (
                "The SQL login <login> is not marked as created by this deployment. "
                "Its password was not changed. "
                "Set OSTV_CONFIRM_CLIENT_LOGIN_CHANGE=<expected> to change it."
            ),
        ),
    ),
    "existing_client_login_is_not_ours": (
        ("<login>", "<expected>"),
        Raised(
            RuntimeError,
            (
                "The SQL login <login> already exists, does not accept the stored "
                "password and is not marked as created by this deployment. It was not "
                "changed. Set OSTV_CONFIRM_CLIENT_LOGIN_CHANGE=<expected> to give it "
                "the stored password."
            ),
        ),
    ),
    "existing_secret_has_a_different_ownership": (
        ("<role>",),
        Raised(
            RuntimeError, "The existing <role> secret has a different ownership marker."
        ),
    ),
    "expected_migration_fingerprint_is_unreadable": (
        (),
        Raised(RuntimeError, "The expected migration fingerprint is unreadable."),
    ),
    "host_command_failed_without_changing": (
        ("<detail>",),
        Raised(
            RuntimeError,
            "Host command failed without changing the requested target: <detail>",
        ),
    ),
    "initial_collaboration_feed_reconciliation": (
        (),
        Raised(
            RuntimeError, "Initial collaboration feed reconciliation was not valid."
        ),
    ),
    "installed_sql_server_edition": (
        (),
        Raised(
            RuntimeError,
            (
                "The installed SQL Server edition does not match the private "
                "configuration."
            ),
        ),
    ),
    "invalid_or_duplicate_wireguard_peer_address": (
        ("<path_name>",),
        Raised(
            RuntimeError, "Invalid or duplicate WireGuard peer address: <path_name>"
        ),
    ),
    "invalid_wireguard_key_file": (
        ("<path_name>",),
        Raised(RuntimeError, "Invalid WireGuard key file: <path_name>"),
    ),
    "invalid_wireguard_peer_address": (
        ("<path_name>",),
        Raised(RuntimeError, "Invalid WireGuard peer address: <path_name>"),
    ),
    "invalid_wireguard_peer_name": (
        ("<path_name>",),
        Raised(RuntimeError, "Invalid WireGuard peer name: <path_name>"),
    ),
    "invalid_wireguard_peer_record": (
        ("<path_name>",),
        Raised(RuntimeError, "Invalid WireGuard peer record: <path_name>"),
    ),
    "invalid_wireguard_public_key": (
        ("<path_name>",),
        Raised(RuntimeError, "Invalid WireGuard public key: <path_name>"),
    ),
    "is_required": (
        ("<expected_driver>",),
        Raised(RuntimeError, "<expected_driver> is required."),
    ),
    "lifecycle_validation_credentials_are_read": (
        (),
        Raised(RuntimeError, "Lifecycle validation credentials are read-only."),
    ),
    "migration_ended_without_a_validated_fingerprint": (
        (),
        Raised(RuntimeError, "Migration ended without a validated fingerprint."),
    ),
    "migration_ended_without_canonical_validation": (
        (),
        Raised(RuntimeError, "Migration ended without canonical validation."),
    ),
    "must_be_owned_by_root": (
        ("<label>", "<path_name>"),
        Raised(RuntimeError, "The <label> must be owned by root: <path_name>"),
    ),
    "ostv_sa_password_is_missing": (
        (),
        Raised(
            RuntimeError, "OSTV_SA_PASSWORD is missing from the private configuration."
        ),
    ),
    "ostv_sql_image": (
        (),
        Raised(
            RuntimeError,
            ("OSTV_SQL_IMAGE must be an official digest-pinned SQL Server 2025 image."),
        ),
    ),
    "ostv_state_root_must_be_exactly": (
        ("<private_state_root>",),
        Raised(RuntimeError, "OSTV_STATE_ROOT must be exactly <private_state_root>."),
    ),
    "peer_or_an_undelivered_client_configuration": (
        (),
        Raised(
            RuntimeError,
            "The peer or an undelivered client configuration already exists.",
        ),
    ),
    "permissions_must_be_0600": (
        ("<label>", "<path_name>"),
        Raised(RuntimeError, "The <label> permissions must be 0600: <path_name>"),
    ),
    "permissions_must_be_0700": (
        ("<label>", "<path_name>"),
        Raised(RuntimeError, "The <label> permissions must be 0700: <path_name>"),
    ),
    "private_deployment_configuration_contains_unresolved_placeholders": (
        (),
        Raised(
            RuntimeError,
            "The private deployment configuration contains unresolved placeholders.",
        ),
    ),
    "private_deployment_configuration_has_an_invalid": (
        (),
        Raised(
            RuntimeError, "The private deployment configuration has an invalid key set."
        ),
    ),
    "private_deployment_configuration_is_malformed": (
        (),
        Raised(RuntimeError, "The private deployment configuration is malformed."),
    ),
    "private_deployment_configuration_is_unreadable": (
        (),
        Raised(RuntimeError, "The private deployment configuration is unreadable."),
    ),
    "private_deployment_contains_an_invalid_uuid": (
        (),
        Raised(
            RuntimeError,
            "The private deployment contains an invalid UUID, address, or subnet.",
        ),
    ),
    "private_deployment_files_must_be_under": (
        ("<private_state_root>",),
        Raised(
            RuntimeError, "Private deployment files must be under <private_state_root>."
        ),
    ),
    "private_deployment_path_has_a_missing": (
        (),
        Raised(
            RuntimeError, "The private deployment path has a missing parent directory."
        ),
    ),
    "private_state_root": (
        ("<root>",),
        Raised(
            RuntimeError, "The private state root must not be a symbolic link: <root>"
        ),
    ),
    "private_state_root_2": (
        ("<root>",),
        Raised(
            RuntimeError, "The private state root must be a mode-0700 directory: <root>"
        ),
    ),
    "private_state_root_must_be_owned": (
        ("<root>",),
        Raised(RuntimeError, "The private state root must be owned by root: <root>"),
    ),
    "protected_bootstrap_credential_disagrees": (
        (),
        Raised(
            RuntimeError,
            (
                "The protected bootstrap credential disagrees with the private "
                "configuration."
            ),
        ),
    ),
    "protected_credential_does_not_match": (
        ("<role>",),
        Raised(
            RuntimeError,
            "The protected <role> credential does not match this deployment.",
        ),
    ),
    "public_sql_access_requires_one_global": (
        (),
        Raised(
            RuntimeError,
            (
                "Public SQL access requires one global IPv4 bind address and one or "
                "more unique global IPv4 /32 sources."
            ),
        ),
    ),
    "public_sql_certificate_name": (
        (),
        Raised(
            RuntimeError,
            (
                "The public SQL certificate name does not resolve exclusively to the "
                "configured bind address."
            ),
        ),
    ),
    "public_sql_certificate_name_2": (
        (),
        Raised(RuntimeError, "The public SQL certificate name does not resolve."),
    ),
    "recovery_bootstrap_credential_is_invalid": (
        (),
        Raised(RuntimeError, "The recovery bootstrap credential is invalid."),
    ),
    "refusing_an_unsafe_sql_database_identifier": (
        (),
        Raised(RuntimeError, "Refusing an unsafe SQL database identifier."),
    ),
    "refusing_an_unsafe_sql_identifier": (
        (),
        Raised(RuntimeError, "Refusing an unsafe SQL identifier."),
    ),
    "refusing_cleanup_while_application_sessions_use": (
        ("<name>",),
        Raised(RuntimeError, "Refusing cleanup while application sessions use <name>."),
    ),
    "refusing_cleanup_while_ost_visualizer_sessions": (
        (),
        Raised(
            RuntimeError, "Refusing cleanup while OST Visualizer sessions are active."
        ),
    ),
    "refusing_operation_because_the_ownership_marker": (
        ("<label>",),
        Raised(
            RuntimeError,
            ("Refusing operation because the <label> ownership marker does not match."),
        ),
    ),
    "refusing_operation_because_the_sql_container": (
        (),
        Raised(
            RuntimeError,
            (
                "Refusing operation because the SQL container ownership identity does "
                "not match."
            ),
        ),
    ),
    "refusing_uninstall_while_ost_visualizer_sessions": (
        (),
        Raised(
            RuntimeError, "Refusing uninstall while OST Visualizer sessions are active."
        ),
    ),
    "refusing_unmarked_cleanup_for_a_non": (
        (),
        Raised(
            RuntimeError, "Refusing unmarked cleanup for a non-temporary database name."
        ),
    ),
    "requested_configuration_key_is_not_available": (
        (),
        Raised(
            RuntimeError,
            "The requested configuration key is not available to shell callers.",
        ),
    ),
    "required_is_missing": (
        ("<label>", "<path_name>"),
        Raised(RuntimeError, "Required <label> is missing: <path_name>"),
    ),
    "required_must_not_be_a_symbolic": (
        ("<label>", "<path_name>"),
        Raised(
            RuntimeError, "Required <label> must not be a symbolic link: <path_name>"
        ),
    ),
    "required_private_state_root_is_missing": (
        ("<root>",),
        Raised(RuntimeError, "Required private state root is missing: <root>"),
    ),
    "restore_database_lacks_the_expected_disposable": (
        (),
        Raised(
            RuntimeError, "A restore database lacks the expected disposable marker."
        ),
    ),
    "restore_expects_exactly_one_data": (
        (),
        Raised(RuntimeError, "Restore expects exactly one data and one log file."),
    ),
    "restore_prefixed_database_has_an_unsafe": (
        (),
        Raised(
            RuntimeError,
            "A restore-prefixed database has an unsafe name; cleanup was refused.",
        ),
    ),
    "restore_source_is_outside_the_owned": (
        (),
        Raised(
            RuntimeError, "The restore source is outside the owned backup directory."
        ),
    ),
    "restore_verification_ended_without_a_result": (
        (),
        Raised(RuntimeError, "Restore verification ended without a result."),
    ),
    "restored_database_does_not_have_one": (
        (),
        Raised(
            RuntimeError,
            "The restored database does not have one OST Visualizer metadata row.",
        ),
    ),
    "restored_database_fingerprint_does_not_match": (
        (),
        Raised(
            RuntimeError,
            "The restored database fingerprint does not match the native source.",
        ),
    ),
    "set_ostv_confirm_destructive_cleanup_restore": (
        (),
        Raised(
            RuntimeError,
            (
                "Set OSTV_CONFIRM_DESTRUCTIVE=cleanup-restore-validation to remove "
                "owned restore-validation databases."
            ),
        ),
    ),
    "set_ostv_confirm_destructive_for_migration": (
        ("<expected_opt_in>",),
        Raised(
            RuntimeError,
            "Set OSTV_CONFIRM_DESTRUCTIVE=<expected_opt_in> for migration restore.",
        ),
    ),
    "set_ostv_confirm_destructive_for_owned": (
        ("<expected>",),
        Raised(
            RuntimeError,
            ("Set OSTV_CONFIRM_DESTRUCTIVE=<expected> for owned SQL resource removal."),
        ),
    ),
    "sql_connection_value_contains_a_null": (
        (),
        Raised(RuntimeError, "SQL connection value contains a null byte."),
    ),
    "sql_container_address_is_not_usable": (
        (),
        Raised(
            RuntimeError,
            "The SQL container address is not usable in the Docker subnet.",
        ),
    ),
    "sql_server_did_not_create": (
        (),
        Raised(RuntimeError, "SQL Server did not create the expected backup file."),
    ),
    "stored_client_credential_no_longer_authenticates": (
        (),
        Raised(
            RuntimeError,
            (
                "The stored client credential no longer authenticates; run "
                "rotate_client_password.sh."
            ),
        ),
    ),
    "this_deployment_requires_supported_sql_server": (
        (),
        Raised(
            RuntimeError,
            "This deployment requires supported SQL Server 2025 (major version 17).",
        ),
    ),
    "validated_administrator_connection_is_not_encrypted": (
        (),
        Raised(
            RuntimeError, "The validated administrator connection is not encrypted."
        ),
    ),
    "wireguard_and_docker_subnets": (
        (),
        Raised(RuntimeError, "The WireGuard and Docker subnets must not overlap."),
    ),
    "wireguard_and_docker_subnets_must_use": (
        (),
        Raised(
            RuntimeError,
            "The WireGuard and Docker subnets must use the same address family.",
        ),
    ),
    "wireguard_peer_address_is_already_authorized": (
        (),
        Raised(RuntimeError, "The WireGuard peer address is already authorized."),
    ),
    "wireguard_peer_address_is_invalid": (
        (),
        Raised(RuntimeError, "The WireGuard peer address is invalid."),
    ),
    "wireguard_peer_address_is_not_usable": (
        (),
        Raised(
            RuntimeError,
            "The WireGuard peer address is not usable in the private subnet.",
        ),
    ),
    "wireguard_peer_filename_does_not_match": (
        ("<path_name>",),
        Raised(
            RuntimeError, "WireGuard peer filename does not match its name: <path_name>"
        ),
    ),
    "wireguard_peer_name_is_invalid": (
        (),
        Raised(RuntimeError, "The WireGuard peer name is invalid."),
    ),
    "wireguard_server_address_is_not_usable": (
        (),
        Raised(RuntimeError, "The WireGuard server address is not usable."),
    ),
    "wireguard_server_public_key": (
        (),
        Raised(
            RuntimeError, "The WireGuard server public key must not be a symbolic link."
        ),
    ),
    "wireguard_server_public_key_2": (
        (),
        Raised(RuntimeError, "The WireGuard server public key must be owned by root."),
    ),
    "wireguard_server_public_key_permissions": (
        (),
        Raised(
            RuntimeError, "The WireGuard server public key permissions are invalid."
        ),
    ),
}


class SqlAdminErrorFactoryTests(unittest.TestCase):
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
