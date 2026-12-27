def pdf_did_not_open() -> RuntimeError:
    return RuntimeError("PDF did not open")


def scratch_access_database_was_not_created() -> RuntimeError:
    return RuntimeError("scratch Access database was not created")


def scratch_access_bid_was_not_created() -> RuntimeError:
    return RuntimeError("scratch Access bid was not created")


def unexpected_structure() -> ValueError:
    return ValueError("unexpected structure")


def log_text_baseline_entry_without(entry) -> ValueError:
    return ValueError(f"log text baseline entry without a reason: {entry}")


def error_dialog_allowlist_entry_without(entry) -> ValueError:
    return ValueError(f"error dialog allowlist entry without a reason: {entry}")


def allowlist_entry_without_a_reason(entry) -> ValueError:
    return ValueError(f"allowlist entry without a reason: {entry}")


def requested_client_database_exists_without() -> RuntimeError:
    return RuntimeError(
        "The requested client database exists without the expected "
        "ownership marker; no changes were made to it.",
    )


def teardown_found_an_unmarked_or_unrelated() -> RuntimeError:
    return RuntimeError("Teardown found an unmarked or unrelated user database.")


def teardown_found_an_unrelated_server_login() -> RuntimeError:
    return RuntimeError("Teardown found an unrelated server login.")


def teardown_found_an_active_session_using() -> RuntimeError:
    return RuntimeError("Teardown found an active session using an owned resource.")


def teardown_found_a_pending_disposable_database() -> RuntimeError:
    return RuntimeError("Teardown found a pending disposable database restore.")


def sql_development_secrets_file() -> RuntimeError:
    return RuntimeError("The SQL development secrets file has an invalid shape.")


def sql_development_secrets_file_has_invalid() -> RuntimeError:
    return RuntimeError("The SQL development secrets file has invalid value types.")


def secrets_ownership_marker_changed_during_teardown() -> RuntimeError:
    return RuntimeError("The secrets ownership marker changed during teardown.")


def sql_development_ownership_markers() -> RuntimeError:
    return RuntimeError("SQL development ownership markers do not agree.")


def persistent_client_database_is_not_canonical() -> RuntimeError:
    return RuntimeError("The persistent client database is not canonical schema v1.")


def client_database_roles_were_not_applied() -> RuntimeError:
    return RuntimeError("The client database roles were not applied.")


def database_ownership_marker_changed_during_teardown() -> RuntimeError:
    return RuntimeError("A database ownership marker changed during teardown.")


def owned_sql_development_secrets_file() -> RuntimeError:
    return RuntimeError("The owned SQL development secrets file is missing.")


def registry_and_secrets_ownership_markers() -> RuntimeError:
    return RuntimeError("The registry and secrets ownership markers do not agree.")


def sql_development_secrets_identity_is_invalid() -> RuntimeError:
    return RuntimeError("The SQL development secrets identity is invalid.")


def sql_development_password_is_missing() -> RuntimeError:
    return RuntimeError("The SQL development password is missing.")


def repo_root_does_not_identify_ost() -> ValueError:
    return ValueError("Repo root does not identify OST Visualizer.")


def configured_endpoint_is_not_the_dedicated() -> RuntimeError:
    return RuntimeError(
        "The configured endpoint is not the dedicated OSTVDEV SQL instance."
    )


def sql_server_ownership_marker() -> RuntimeError:
    return RuntimeError("The SQL server ownership marker does not match.")


def windows_setup_identity_is_unavailable() -> RuntimeError:
    return RuntimeError("The Windows setup identity is unavailable.")


def owned_client_login_exists() -> RuntimeError:
    return RuntimeError(
        "The owned client login exists but its stored credential is "
        "invalid. Use -RotateClientPassword to repair it explicitly.",
    )


def sql_development_secrets_file_is_unreadable() -> RuntimeError:
    return RuntimeError("The SQL development secrets file is unreadable.")


def requested_client_login_exists_without() -> RuntimeError:
    return RuntimeError(
        "The requested client login exists without a setup ownership record."
    )


def client_credential_target_exists_without() -> RuntimeError:
    return RuntimeError(
        "The client credential target exists without a setup ownership record."
    )


def sql_development_ownership_marker_is_invalid() -> RuntimeError:
    return RuntimeError("The SQL development ownership marker is invalid.")


def refusing_to_remove_a_database_outside() -> RuntimeError:
    return RuntimeError("Refusing to remove a database outside the owned scope.")


def sql_development_registry_ownership_is_invalid() -> RuntimeError:
    return RuntimeError("The SQL development registry ownership is invalid.")


def temporary_login_name_is_outside() -> RuntimeError:
    return RuntimeError("A temporary login name is outside the owned scope.")


def bid_was_not_found(bid_uid, path) -> ValueError:
    return ValueError(f"Bid {bid_uid} was not found in {path}")


def sql_integration_backup_root_must_use() -> ValueError:
    return ValueError("The SQL integration backup root must use the dedicated path.")


def expected_two_side_braces(len_braces) -> ValueError:
    return ValueError(f"expected two side braces in the jib tip, found {len_braces}")


def footing_node_not_found(footing_node_prefix) -> ValueError:
    return ValueError(f"footing node {footing_node_prefix!r} not found")


def mast_legs_node_not_found(mast_legs_node_prefix) -> ValueError:
    return ValueError(f"mast legs node {mast_legs_node_prefix!r} not found")


def is_not_a_gltf_2_0(path) -> ValueError:
    return ValueError(f"{path} is not a glTF 2.0 binary")


def first_glb_chunk_is_not_json() -> ValueError:
    return ValueError("first GLB chunk is not JSON")


def second_glb_chunk_is_not_bin() -> ValueError:
    return ValueError("second GLB chunk is not BIN")


def kit_node_table_is_out(unassigned, missing) -> ValueError:
    return ValueError(
        f"kit node table is out of date: unassigned {unassigned}, missing {missing}"
    )


def not_a_proper_rotation_determinant(det) -> ValueError:
    return ValueError(f"not a proper rotation (determinant {det})")


def scale_factor_must_be_positive() -> ValueError:
    return ValueError("the scale factor must be positive")


def stretch_factor_must_be_positive() -> ValueError:
    return ValueError("the stretch factor must be positive")


def drum_needs_a_positive_length() -> ValueError:
    return ValueError("a drum needs a positive length and radius")


def kit_is_bytes_over_the_byte(len_glb, max_bytes) -> SystemExit:
    return SystemExit(f"kit is {len_glb} bytes, over the {max_bytes} byte limit")


def model_is_but_the_profile_expects(key, measured, model, value) -> ValueError:
    return ValueError(
        f"model {key} is {measured:.4f} but the {model} profile expects {value}"
    )


def does_not_repeat_within_m(label, index, reference, tolerance) -> ValueError:
    return ValueError(
        f"{label}"
        " "
        f"{index}"
        " does not repeat "
        f"{label}"
        " "
        f"{reference}"
        " within "
        f"{tolerance}"
        " m; the model is not periodic there",
    )


def long_member_from_to_m(label, low, high, span, span_2) -> ValueError:
    return ValueError(
        f"{label}"
        ": a long member from "
        f"{low:.3f}"
        " to "
        f"{high:.3f}"
        " m does not run the whole repeat from "
        f"{span:.3f}"
        " to "
        f"{span_2:.3f}"
        " m",
    )


def cannot_decode_the_texture_of_material(index) -> ValueError:
    return ValueError(f"cannot decode the texture of material {index}")


def long_member_changes_its_cross_section(label, plane) -> ValueError:
    return ValueError(
        f"{label}: a long member changes its cross-section at {plane:.3f} m"
    )


def no_mirrored_piece_pairs_to_find() -> ValueError:
    return ValueError("no mirrored piece pairs to find the lateral centre from")


def mast_node_or_base_node(mast_axis_node, base_bottom_node) -> ValueError:
    return ValueError(
        f"mast node {mast_axis_node!r} or base node {base_bottom_node!r} not found"
    )


def cab_node_s_texture_samples() -> ValueError:
    return ValueError("the cab node's texture samples do not match its triangles")


def expected_one_operator_cab(len_cabs) -> ValueError:
    return ValueError(f"expected one operator cab on the deck, found {len_cabs}")


def counterweight_below_the_counterjib() -> ValueError:
    return ValueError("the counterweight below the counterjib was not found")


def jib_pendant_chain_was_not_found() -> ValueError:
    return ValueError("the jib pendant chain was not found")


def expected_one_apex_pin(len_pins) -> ValueError:
    return ValueError(f"expected one apex pin for the pendants, found {len_pins}")


def jib_node_no_longer_splits_into() -> ValueError:
    return ValueError(
        "the jib node no longer splits into hook, rope, trolley, drum and walkway"
    )


def jib_cross_members_are_not_evenly() -> ValueError:
    return ValueError("the jib cross members are not evenly spaced")


def counterjib_node_no_longer_splits_into() -> ValueError:
    return ValueError(
        "the counterjib node no longer splits into pendants, struts, "
        "lead rope, counterweight, winch and deck",
    )


def expected_a_pin_under_each_counterjib(len_pins) -> ValueError:
    return ValueError(f"expected a pin under each counterjib strut, found {len_pins}")


def jib_side_diagonals_were_not_found() -> ValueError:
    return ValueError("the jib side diagonals were not found")


def source_has_no_material_to_paint(name) -> ValueError:
    return ValueError(f"the source has no material {name!r} to paint yellow")


def operator_cab_has_no_texture() -> ValueError:
    return ValueError("the operator cab has no texture to find its windows")


def msi_registry_root_does_not_follow_scope(root, key) -> ValueError:
    return ValueError(
        f"MSI registry entry {root}\\{key} must use HKMU so it follows the "
        "install scope (HKLM for all users, HKCU for one user)",
    )


def msi_staging_has_no_main_executable(path) -> ValueError:
    return ValueError(f"the MSI staging folder has no main executable: {path}")


def msi_architecture_is_not_supported(architecture, supported) -> ValueError:
    return ValueError(
        f"MSI architecture {architecture!r} is not one of {', '.join(supported)}"
    )


def msi_product_name_gives_no_file_name(product_name) -> ValueError:
    return ValueError(f"the product name {product_name!r} gives no MSI file name")


def application_version_not_found(path) -> ValueError:
    return ValueError(f"no literal APPLICATION_VERSION string in {path}")


def application_version_is_not_a_windows_file_version(version, path) -> ValueError:
    return ValueError(
        f"the application version {version!r} (APPLICATION_VERSION in {path}) is "
        "not 2 to 4 numbers from 0 to 65535 separated by dots, so it cannot be "
        "the exe's Windows version information; fix the version instead of "
        "building with a shortened one",
    )
