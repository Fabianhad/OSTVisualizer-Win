import inspect
import unittest

from tests.helpers.raised import Raised
from tools import errors

EXPECTED = {
    "allowlist_entry_without_a_reason": (
        ("<entry>",),
        Raised(ValueError, "allowlist entry without a reason: <entry>"),
    ),
    "application_version_is_not_a_windows_file_version": (
        ("1.4b1", "<path>"),
        Raised(
            ValueError,
            "the application version '1.4b1' (APPLICATION_VERSION in <path>) is "
            "not 2 to 4 numbers from 0 to 65535 separated by dots, so it cannot be "
            "the exe's Windows version information; fix the version instead of "
            "building with a shortened one",
        ),
    ),
    "application_version_not_found": (
        ("<path>",),
        Raised(ValueError, "no literal APPLICATION_VERSION string in <path>"),
    ),
    "bid_was_not_found": (
        ("<bid_uid>", "<path>"),
        Raised(ValueError, "Bid <bid_uid> was not found in <path>"),
    ),
    "cab_node_s_texture_samples": (
        (),
        Raised(ValueError, "the cab node's texture samples do not match its triangles"),
    ),
    "cannot_decode_the_texture_of_material": (
        ("<index>",),
        Raised(ValueError, "cannot decode the texture of material <index>"),
    ),
    "client_credential_target_exists_without": (
        (),
        Raised(
            RuntimeError,
            "The client credential target exists without a setup ownership record.",
        ),
    ),
    "client_database_roles_were_not_applied": (
        (),
        Raised(RuntimeError, "The client database roles were not applied."),
    ),
    "configured_endpoint_is_not_the_dedicated": (
        (),
        Raised(
            RuntimeError,
            "The configured endpoint is not the dedicated OSTVDEV SQL instance.",
        ),
    ),
    "counterjib_node_no_longer_splits_into": (
        (),
        Raised(
            ValueError,
            (
                "the counterjib node no longer splits into pendants, struts, lead "
                "rope, counterweight, winch and deck"
            ),
        ),
    ),
    "counterweight_below_the_counterjib": (
        (),
        Raised(ValueError, "the counterweight below the counterjib was not found"),
    ),
    "database_ownership_marker_changed_during_teardown": (
        (),
        Raised(RuntimeError, "A database ownership marker changed during teardown."),
    ),
    "does_not_repeat_within_m": (
        ("<label>", "<index>", "<reference>", "<tolerance>"),
        Raised(
            ValueError,
            (
                "<label> <index> does not repeat <label> <reference> within "
                "<tolerance> m; the model is not periodic there"
            ),
        ),
    ),
    "drum_needs_a_positive_length": (
        (),
        Raised(ValueError, "a drum needs a positive length and radius"),
    ),
    "error_dialog_allowlist_entry_without": (
        ("<entry>",),
        Raised(ValueError, "error dialog allowlist entry without a reason: <entry>"),
    ),
    "expected_a_pin_under_each_counterjib": (
        ("<len_pins>",),
        Raised(
            ValueError, "expected a pin under each counterjib strut, found <len_pins>"
        ),
    ),
    "expected_one_apex_pin": (
        ("<len_pins>",),
        Raised(ValueError, "expected one apex pin for the pendants, found <len_pins>"),
    ),
    "expected_one_operator_cab": (
        ("<len_cabs>",),
        Raised(ValueError, "expected one operator cab on the deck, found <len_cabs>"),
    ),
    "expected_two_side_braces": (
        ("<len_braces>",),
        Raised(
            ValueError, "expected two side braces in the jib tip, found <len_braces>"
        ),
    ),
    "first_glb_chunk_is_not_json": (
        (),
        Raised(ValueError, "first GLB chunk is not JSON"),
    ),
    "footing_node_not_found": (
        ("<footing_node_prefix>",),
        Raised(ValueError, "footing node '<footing_node_prefix>' not found"),
    ),
    "is_not_a_gltf_2_0": (
        ("<path>",),
        Raised(ValueError, "<path> is not a glTF 2.0 binary"),
    ),
    "jib_cross_members_are_not_evenly": (
        (),
        Raised(ValueError, "the jib cross members are not evenly spaced"),
    ),
    "jib_node_no_longer_splits_into": (
        (),
        Raised(
            ValueError,
            (
                "the jib node no longer splits into hook, rope, trolley, drum and "
                "walkway"
            ),
        ),
    ),
    "jib_pendant_chain_was_not_found": (
        (),
        Raised(ValueError, "the jib pendant chain was not found"),
    ),
    "jib_side_diagonals_were_not_found": (
        (),
        Raised(ValueError, "the jib side diagonals were not found"),
    ),
    "kit_is_bytes_over_the_byte": (
        ("<len_glb>", "<max_bytes>"),
        Raised(SystemExit, "kit is <len_glb> bytes, over the <max_bytes> byte limit"),
    ),
    "kit_node_table_is_out": (
        ("<unassigned>", "<missing>"),
        Raised(
            ValueError,
            (
                "kit node table is out of date: unassigned <unassigned>, missing "
                "<missing>"
            ),
        ),
    ),
    "log_text_baseline_entry_without": (
        ("<entry>",),
        Raised(ValueError, "log text baseline entry without a reason: <entry>"),
    ),
    "long_member_changes_its_cross_section": (
        (7, 7),
        Raised(ValueError, "7: a long member changes its cross-section at 7.000 m"),
    ),
    "long_member_from_to_m": (
        (7, 7, 7, 7, 7),
        Raised(
            ValueError,
            (
                "7: a long member from 7.000 to 7.000 m does not run the whole repeat "
                "from 7.000 to 7.000 m"
            ),
        ),
    ),
    "mast_legs_node_not_found": (
        ("<mast_legs_node_prefix>",),
        Raised(ValueError, "mast legs node '<mast_legs_node_prefix>' not found"),
    ),
    "mast_node_or_base_node": (
        ("<mast_axis_node>", "<base_bottom_node>"),
        Raised(
            ValueError,
            (
                "mast node '<mast_axis_node>' or base node '<base_bottom_node>' not "
                "found"
            ),
        ),
    ),
    "model_is_but_the_profile_expects": (
        (7, 7, 7, 7),
        Raised(ValueError, "model 7 is 7.0000 but the 7 profile expects 7"),
    ),
    "msi_architecture_is_not_supported": (
        ("x86", ("x64", "arm64")),
        Raised(ValueError, "MSI architecture 'x86' is not one of x64, arm64"),
    ),
    "msi_product_name_gives_no_file_name": (
        ("?*",),
        Raised(ValueError, "the product name '?*' gives no MSI file name"),
    ),
    "msi_registry_root_does_not_follow_scope": (
        ("HKLM", "Software\\Classes\\.ost"),
        Raised(
            ValueError,
            "MSI registry entry HKLM\\Software\\Classes\\.ost must use HKMU so it "
            "follows the install scope (HKLM for all users, HKCU for one user)",
        ),
    ),
    "msi_staging_has_no_main_executable": (
        ("<path>",),
        Raised(ValueError, "the MSI staging folder has no main executable: <path>"),
    ),
    "no_mirrored_piece_pairs_to_find": (
        (),
        Raised(ValueError, "no mirrored piece pairs to find the lateral centre from"),
    ),
    "not_a_proper_rotation_determinant": (
        ("<det>",),
        Raised(ValueError, "not a proper rotation (determinant <det>)"),
    ),
    "operator_cab_has_no_texture": (
        (),
        Raised(ValueError, "the operator cab has no texture to find its windows"),
    ),
    "owned_client_login_exists": (
        (),
        Raised(
            RuntimeError,
            (
                "The owned client login exists but its stored credential is invalid. "
                "Use -RotateClientPassword to repair it explicitly."
            ),
        ),
    ),
    "owned_sql_development_secrets_file": (
        (),
        Raised(RuntimeError, "The owned SQL development secrets file is missing."),
    ),
    "pdf_did_not_open": ((), Raised(RuntimeError, "PDF did not open")),
    "persistent_client_database_is_not_canonical": (
        (),
        Raised(
            RuntimeError, "The persistent client database is not canonical schema v1."
        ),
    ),
    "refusing_to_remove_a_database_outside": (
        (),
        Raised(RuntimeError, "Refusing to remove a database outside the owned scope."),
    ),
    "registry_and_secrets_ownership_markers": (
        (),
        Raised(
            RuntimeError, "The registry and secrets ownership markers do not agree."
        ),
    ),
    "repo_root_does_not_identify_ost": (
        (),
        Raised(ValueError, "Repo root does not identify OST Visualizer."),
    ),
    "requested_client_database_exists_without": (
        (),
        Raised(
            RuntimeError,
            (
                "The requested client database exists without the expected ownership "
                "marker; no changes were made to it."
            ),
        ),
    ),
    "requested_client_login_exists_without": (
        (),
        Raised(
            RuntimeError,
            "The requested client login exists without a setup ownership record.",
        ),
    ),
    "scale_factor_must_be_positive": (
        (),
        Raised(ValueError, "the scale factor must be positive"),
    ),
    "scratch_access_bid_was_not_created": (
        (),
        Raised(RuntimeError, "scratch Access bid was not created"),
    ),
    "scratch_access_database_was_not_created": (
        (),
        Raised(RuntimeError, "scratch Access database was not created"),
    ),
    "second_glb_chunk_is_not_bin": (
        (),
        Raised(ValueError, "second GLB chunk is not BIN"),
    ),
    "secrets_ownership_marker_changed_during_teardown": (
        (),
        Raised(RuntimeError, "The secrets ownership marker changed during teardown."),
    ),
    "source_has_no_material_to_paint": (
        ("<name>",),
        Raised(ValueError, "the source has no material '<name>' to paint yellow"),
    ),
    "sql_development_ownership_marker_is_invalid": (
        (),
        Raised(RuntimeError, "The SQL development ownership marker is invalid."),
    ),
    "sql_development_ownership_markers": (
        (),
        Raised(RuntimeError, "SQL development ownership markers do not agree."),
    ),
    "sql_development_password_is_missing": (
        (),
        Raised(RuntimeError, "The SQL development password is missing."),
    ),
    "sql_development_registry_ownership_is_invalid": (
        (),
        Raised(RuntimeError, "The SQL development registry ownership is invalid."),
    ),
    "sql_development_secrets_file": (
        (),
        Raised(RuntimeError, "The SQL development secrets file has an invalid shape."),
    ),
    "sql_development_secrets_file_has_invalid": (
        (),
        Raised(
            RuntimeError, "The SQL development secrets file has invalid value types."
        ),
    ),
    "sql_development_secrets_file_is_unreadable": (
        (),
        Raised(RuntimeError, "The SQL development secrets file is unreadable."),
    ),
    "sql_development_secrets_identity_is_invalid": (
        (),
        Raised(RuntimeError, "The SQL development secrets identity is invalid."),
    ),
    "sql_integration_backup_root_must_use": (
        (),
        Raised(
            ValueError, "The SQL integration backup root must use the dedicated path."
        ),
    ),
    "sql_server_ownership_marker": (
        (),
        Raised(RuntimeError, "The SQL server ownership marker does not match."),
    ),
    "stretch_factor_must_be_positive": (
        (),
        Raised(ValueError, "the stretch factor must be positive"),
    ),
    "teardown_found_a_pending_disposable_database": (
        (),
        Raised(RuntimeError, "Teardown found a pending disposable database restore."),
    ),
    "teardown_found_an_active_session_using": (
        (),
        Raised(
            RuntimeError, "Teardown found an active session using an owned resource."
        ),
    ),
    "teardown_found_an_unmarked_or_unrelated": (
        (),
        Raised(RuntimeError, "Teardown found an unmarked or unrelated user database."),
    ),
    "teardown_found_an_unrelated_server_login": (
        (),
        Raised(RuntimeError, "Teardown found an unrelated server login."),
    ),
    "temporary_login_name_is_outside": (
        (),
        Raised(RuntimeError, "A temporary login name is outside the owned scope."),
    ),
    "unexpected_structure": ((), Raised(ValueError, "unexpected structure")),
    "windows_setup_identity_is_unavailable": (
        (),
        Raised(RuntimeError, "The Windows setup identity is unavailable."),
    ),
}


class ToolsErrorFactoryTests(unittest.TestCase):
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
