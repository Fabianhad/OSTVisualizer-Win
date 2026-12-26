def ai_takeoff_value_not_list(key: str) -> ValueError:
    return ValueError(f"{key} must be a list")


def ai_takeoff_value_not_text(key: str) -> ValueError:
    return ValueError(f"{key} must be text")


def ai_takeoff_value_not_integer(key: str) -> ValueError:
    return ValueError(f"{key} must be an integer")


def ai_takeoff_value_not_number(key: str) -> ValueError:
    return ValueError(f"{key} must be a number")


def saved_database_location_missing() -> ValueError:
    return ValueError("Saved database location is missing")


def saved_sql_server_value_invalid(key: str) -> ValueError:
    return ValueError(f"Saved SQL Server {key} value is invalid")


def saved_value_invalid(label: str, key: str) -> ValueError:
    return ValueError(f"Saved {label} {key} value is invalid")


def saved_access_file_path_invalid() -> ValueError:
    return ValueError("Saved Access database file_path value is invalid")


def saved_checked_state_invalid() -> ValueError:
    return ValueError("Saved database checked state is invalid")


def license_cache_not_an_object() -> ValueError:
    return ValueError("Invalid license cache: expected JSON object")


def machine_identity_source_invalid() -> ValueError:
    return ValueError("Invalid machine identity source")


def machine_identity_uuid_invalid() -> ValueError:
    return ValueError("Invalid machine identity UUID")


def machine_identity_not_an_object() -> ValueError:
    return ValueError("Invalid machine identity: expected JSON object")


def saved_license_cache_failed_validation(lower) -> ValueError:
    return ValueError(f"Saved license cache failed validation: {lower}")


def license_update_does_not_contain() -> ValueError:
    return ValueError("License update does not contain a canonical HWID")


def has_unexpected_fields(label) -> ValueError:
    return ValueError(f"{label} has unexpected fields")


def must_be_a_short_identifier(key) -> ValueError:
    return ValueError(f"{key} must be a short identifier")


def must_be_finite(key) -> ValueError:
    return ValueError(f"{key} must be finite")


def registration_transform_must_have_six_numbers() -> ValueError:
    return ValueError("registration transform must have six numbers")


def unknown_assumption_impact() -> ValueError:
    return ValueError("unknown assumption impact")


def unknown_assumption_status() -> ValueError:
    return ValueError("unknown assumption status")


def unsupported_sidecar_schema_version() -> ValueError:
    return ValueError("unsupported sidecar schema version")


def invalid_rgb_color(color) -> ValueError:
    return ValueError(f"Invalid RGB color: {color!r}")


def must_be_a_boolean(key) -> TypeError:
    return TypeError(f"{key} must be a boolean")


def pdf_annotation_caption_ids_2() -> TypeError:
    return TypeError("pdf_annotation_caption_ids must be a list")


def saved_setting_is_not_readable(key) -> TypeError:
    return TypeError(f"Saved setting {key} is not readable")


def database_descriptor_is_not_for_sql() -> TypeError:
    return TypeError("Database descriptor is not for SQL Server")


def saved_sql_server_value_is_out(key) -> ValueError:
    return ValueError(f"Saved SQL Server {key} value is out of range")


def saved_database_schema_version_is_invalid() -> ValueError:
    return ValueError("Saved database schema version is invalid")


def saved_value_is_missing(label, key) -> ValueError:
    return ValueError(f"Saved {label} {key} value is missing")


def saved_has_an_unsupported_format(label) -> ValueError:
    return ValueError(f"Saved {label} has an unsupported format")


def database_schema_version_cannot_be_negative() -> ValueError:
    return ValueError("Database schema version cannot be negative")


def saved_access_database_entry() -> ValueError:
    return ValueError("Saved Access database entry has an unsupported format")


def saved_database_entry_has_an_unsupported() -> ValueError:
    return ValueError("Saved database entry has an unsupported format")


def saved_database_entries_use_an_unsupported() -> ValueError:
    return ValueError("Saved database entries use an unsupported version")


def saved_database_entries_use_an_unsupported_2() -> ValueError:
    return ValueError("Saved database entries use an unsupported format")


def invalid_license_cache_invalid_expiry_date() -> ValueError:
    return ValueError("Invalid license cache: invalid expiry_date")


def invalid_license_cache_invalid_last_validated() -> ValueError:
    return ValueError("Invalid license cache: invalid last_validated")


def overlay_calibration_must_contain_finite_positive() -> ValueError:
    return ValueError("Overlay calibration must contain finite positive values")


def page_dimensions_must_be_finite() -> ValueError:
    return ValueError("Page dimensions must be finite")


def page_dimensions_must_be_numeric() -> ValueError:
    return ValueError("Page dimensions must be numeric")


def page_dimensions_must_be_positive() -> ValueError:
    return ValueError("Page dimensions must be positive")


def tower_crane_model_id(result_id) -> ValueError:
    return ValueError(f"tower crane model id {result_id!r} is not valid")


def tower_crane_model_has_a_non(result_id) -> ValueError:
    return ValueError(f"tower crane model {result_id!r} has a non-positive pitch")


def tower_crane_model_ids_repeat(ids) -> ValueError:
    return ValueError(f"tower crane model ids repeat: {ids}")


def tower_crane_kit_metadata_is_incomplete(error) -> ValueError:
    return ValueError(f"tower crane kit metadata is incomplete: {error}")


def tower_crane_model_default_is_outside(
    result_id, name, default, low, high
) -> ValueError:
    return ValueError(
        "tower crane model "
        f"{result_id!r}"
        ": "
        f"{name}"
        " default "
        f"{default}"
        " is outside "
        f"{low}"
        " to "
        f"{high}",
    )


def zero_denominator_in_fraction(numerator_text, denominator_text) -> ValueError:
    return ValueError(
        f"zero denominator in fraction {numerator_text}/{denominator_text}"
    )


def elevation_out_of_range(elevation_text) -> ValueError:
    return ValueError(f"elevation out of range: {elevation_text}")


def invalid_machine_identity_version() -> ValueError:
    return ValueError("Invalid machine identity version")


def non_finite_decimal_value(value) -> ValueError:
    return ValueError(f"Non-finite decimal value cannot be written: {value}")


def unsupported_master_data_usage_kind() -> ValueError:
    return ValueError("Unsupported master-data usage kind")


def annotation_layer_lookup_requires_the_current() -> ValueError:
    return ValueError("Annotation Layer lookup requires the current Bid context")
