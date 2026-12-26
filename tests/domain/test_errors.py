import inspect
import unittest

from ost_visualizer.domain import errors
from tests.helpers.raised import Raised

EXPECTED = {
    "ai_takeoff_value_not_integer": (
        ("<key>",),
        Raised(ValueError, "<key> must be an integer"),
    ),
    "ai_takeoff_value_not_list": (
        ("<key>",),
        Raised(ValueError, "<key> must be a list"),
    ),
    "ai_takeoff_value_not_number": (
        ("<key>",),
        Raised(ValueError, "<key> must be a number"),
    ),
    "ai_takeoff_value_not_text": (("<key>",), Raised(ValueError, "<key> must be text")),
    "annotation_layer_lookup_requires_the_current": (
        (),
        Raised(ValueError, "Annotation Layer lookup requires the current Bid context"),
    ),
    "database_descriptor_is_not_for_sql": (
        (),
        Raised(TypeError, "Database descriptor is not for SQL Server"),
    ),
    "database_schema_version_cannot_be_negative": (
        (),
        Raised(ValueError, "Database schema version cannot be negative"),
    ),
    "elevation_out_of_range": (
        ("<elevation_text>",),
        Raised(ValueError, "elevation out of range: <elevation_text>"),
    ),
    "has_unexpected_fields": (
        ("<label>",),
        Raised(ValueError, "<label> has unexpected fields"),
    ),
    "invalid_license_cache_invalid_expiry_date": (
        (),
        Raised(ValueError, "Invalid license cache: invalid expiry_date"),
    ),
    "invalid_license_cache_invalid_last_validated": (
        (),
        Raised(ValueError, "Invalid license cache: invalid last_validated"),
    ),
    "invalid_machine_identity_version": (
        (),
        Raised(ValueError, "Invalid machine identity version"),
    ),
    "invalid_rgb_color": (
        ("<color>",),
        Raised(ValueError, "Invalid RGB color: '<color>'"),
    ),
    "license_cache_not_an_object": (
        (),
        Raised(ValueError, "Invalid license cache: expected JSON object"),
    ),
    "license_update_does_not_contain": (
        (),
        Raised(ValueError, "License update does not contain a canonical HWID"),
    ),
    "machine_identity_not_an_object": (
        (),
        Raised(ValueError, "Invalid machine identity: expected JSON object"),
    ),
    "machine_identity_source_invalid": (
        (),
        Raised(ValueError, "Invalid machine identity source"),
    ),
    "machine_identity_uuid_invalid": (
        (),
        Raised(ValueError, "Invalid machine identity UUID"),
    ),
    "must_be_a_boolean": (("<key>",), Raised(TypeError, "<key> must be a boolean")),
    "must_be_a_short_identifier": (
        ("<key>",),
        Raised(ValueError, "<key> must be a short identifier"),
    ),
    "must_be_finite": (("<key>",), Raised(ValueError, "<key> must be finite")),
    "non_finite_decimal_value": (
        ("<value>",),
        Raised(ValueError, "Non-finite decimal value cannot be written: <value>"),
    ),
    "overlay_calibration_must_contain_finite_positive": (
        (),
        Raised(ValueError, "Overlay calibration must contain finite positive values"),
    ),
    "page_dimensions_must_be_finite": (
        (),
        Raised(ValueError, "Page dimensions must be finite"),
    ),
    "page_dimensions_must_be_numeric": (
        (),
        Raised(ValueError, "Page dimensions must be numeric"),
    ),
    "page_dimensions_must_be_positive": (
        (),
        Raised(ValueError, "Page dimensions must be positive"),
    ),
    "pdf_annotation_caption_ids_2": (
        (),
        Raised(TypeError, "pdf_annotation_caption_ids must be a list"),
    ),
    "registration_transform_must_have_six_numbers": (
        (),
        Raised(ValueError, "registration transform must have six numbers"),
    ),
    "saved_access_database_entry": (
        (),
        Raised(ValueError, "Saved Access database entry has an unsupported format"),
    ),
    "saved_access_file_path_invalid": (
        (),
        Raised(ValueError, "Saved Access database file_path value is invalid"),
    ),
    "saved_checked_state_invalid": (
        (),
        Raised(ValueError, "Saved database checked state is invalid"),
    ),
    "saved_database_entries_use_an_unsupported": (
        (),
        Raised(ValueError, "Saved database entries use an unsupported version"),
    ),
    "saved_database_entries_use_an_unsupported_2": (
        (),
        Raised(ValueError, "Saved database entries use an unsupported format"),
    ),
    "saved_database_entry_has_an_unsupported": (
        (),
        Raised(ValueError, "Saved database entry has an unsupported format"),
    ),
    "saved_database_location_missing": (
        (),
        Raised(ValueError, "Saved database location is missing"),
    ),
    "saved_database_schema_version_is_invalid": (
        (),
        Raised(ValueError, "Saved database schema version is invalid"),
    ),
    "saved_has_an_unsupported_format": (
        ("<label>",),
        Raised(ValueError, "Saved <label> has an unsupported format"),
    ),
    "saved_license_cache_failed_validation": (
        ("<lower>",),
        Raised(ValueError, "Saved license cache failed validation: <lower>"),
    ),
    "saved_sql_server_value_invalid": (
        ("<key>",),
        Raised(ValueError, "Saved SQL Server <key> value is invalid"),
    ),
    "saved_setting_is_not_readable": (
        ("<key>",),
        Raised(TypeError, "Saved setting <key> is not readable"),
    ),
    "saved_sql_server_value_is_out": (
        ("<key>",),
        Raised(ValueError, "Saved SQL Server <key> value is out of range"),
    ),
    "saved_value_invalid": (
        ("<label>", "<key>"),
        Raised(ValueError, "Saved <label> <key> value is invalid"),
    ),
    "saved_value_is_missing": (
        ("<label>", "<key>"),
        Raised(ValueError, "Saved <label> <key> value is missing"),
    ),
    "tower_crane_kit_metadata_is_incomplete": (
        ("<error>",),
        Raised(ValueError, "tower crane kit metadata is incomplete: <error>"),
    ),
    "tower_crane_model_default_is_outside": (
        ("<result_id>", "<name>", "<default>", "<low>", "<high>"),
        Raised(
            ValueError,
            (
                "tower crane model '<result_id>': <name> default <default> is outside "
                "<low> to <high>"
            ),
        ),
    ),
    "tower_crane_model_has_a_non": (
        ("<result_id>",),
        Raised(ValueError, "tower crane model '<result_id>' has a non-positive pitch"),
    ),
    "tower_crane_model_id": (
        ("<result_id>",),
        Raised(ValueError, "tower crane model id '<result_id>' is not valid"),
    ),
    "tower_crane_model_ids_repeat": (
        ("<ids>",),
        Raised(ValueError, "tower crane model ids repeat: <ids>"),
    ),
    "unknown_assumption_impact": ((), Raised(ValueError, "unknown assumption impact")),
    "unknown_assumption_status": ((), Raised(ValueError, "unknown assumption status")),
    "unsupported_master_data_usage_kind": (
        (),
        Raised(ValueError, "Unsupported master-data usage kind"),
    ),
    "unsupported_sidecar_schema_version": (
        (),
        Raised(ValueError, "unsupported sidecar schema version"),
    ),
    "zero_denominator_in_fraction": (
        ("<numerator_text>", "<denominator_text>"),
        Raised(
            ValueError,
            "zero denominator in fraction <numerator_text>/<denominator_text>",
        ),
    ),
}


class DomainErrorFactoryTests(unittest.TestCase):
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
