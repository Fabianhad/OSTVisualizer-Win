import unittest
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

from ost_visualizer.application.dtos.license_dto import (
    LicenseOperationStatus,
)
from ost_visualizer.application.use_cases.license.utils.license_use_case import (
    ERROR_CONTRACT,
    ERROR_DEVICE_ACTIVATION_INACTIVE,
    ERROR_INVALID_ACTIVATION_IDENTITY,
    ERROR_INVALID_HWID,
    ERROR_LICENSE_EXPIRED,
    ERROR_LICENSE_NOT_FOUND,
    ERROR_LICENSE_REVOKED,
    ERROR_MAX_ACTIVATIONS_REACHED,
    build_success_result,
    clean_license_key,
    create_error_result,
    hide_private_values,
    parse_deactivate_success_response,
    parse_failure_response,
    parse_signed_success_response,
)
from ost_visualizer.domain.entities.license import LicenseStatus
from ost_visualizer.shared.texts import (
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_ACTIVATED_VALID_UNTIL,
    LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_EXPIRY_DATE,
    LICENSE_USE_CASE_MESSAGE_THIS_DEVICE_IS_NOT_CURRENTLY_ACTIVATED,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_IS_VALID_UNTIL,
)

CONTRACT_ERROR_MESSAGE = (
    "The license server returned an invalid response. Please contact support."
)


class LicenseActivationContractTests(unittest.TestCase):
    def test_failure_parser_maps_explicit_inactive_device_contract(self):
        failure = parse_failure_response(
            {
                "valid": False,
                "error": "This device is not currently activated for this license.",
                "error_name": ERROR_DEVICE_ACTIVATION_INACTIVE,
                "error_code": ERROR_CONTRACT[ERROR_DEVICE_ACTIVATION_INACTIVE],
            },
            operation="validate",
            network_message="network",
            network_license_status=LicenseStatus.NETWORK_ERROR,
        )
        self.assertFalse(failure.result.success)
        self.assertEqual(
            failure.result.operation_status,
            LicenseOperationStatus.DEVICE_ACTIVATION_INACTIVE,
        )
        self.assertEqual(failure.result.license_status, LicenseStatus.INVALID)
        self.assertEqual(
            failure.result.message,
            LICENSE_USE_CASE_MESSAGE_THIS_DEVICE_IS_NOT_CURRENTLY_ACTIVATED,
        )
        self.assertEqual(
            failure.result.error_code, ERROR_CONTRACT[ERROR_DEVICE_ACTIVATION_INACTIVE]
        )
        self.assertEqual(
            failure.error_code, ERROR_CONTRACT[ERROR_DEVICE_ACTIVATION_INACTIVE]
        )
        self.assertEqual(
            failure.server_message,
            LICENSE_USE_CASE_MESSAGE_THIS_DEVICE_IS_NOT_CURRENTLY_ACTIVATED,
        )

    def test_failure_parser_maps_invalid_activation_identity_contract(self):
        failure = parse_failure_response(
            {
                "success": False,
                "error": "Invalid activation identity",
                "error_name": ERROR_INVALID_ACTIVATION_IDENTITY,
                "error_code": ERROR_CONTRACT[ERROR_INVALID_ACTIVATION_IDENTITY],
            },
            operation="activate",
            network_message="network",
        )
        self.assertFalse(failure.result.success)
        self.assertEqual(
            failure.result.operation_status,
            LicenseOperationStatus.FAILED,
        )
        self.assertEqual(failure.result.license_status, LicenseStatus.INVALID)
        self.assertEqual(
            failure.result.message,
            "The license server rejected the Windows activation identity. "
            "Please contact support.",
        )
        self.assertEqual(failure.server_message, "Invalid activation identity")
        self.assertEqual(
            failure.error_code,
            ERROR_CONTRACT[ERROR_INVALID_ACTIVATION_IDENTITY],
        )

    def test_failure_parser_rejects_numeric_only_legacy_payload(self):
        failure = parse_failure_response(
            {
                "valid": False,
                "error": "Maximum activations reached",
                "error_code": ERROR_CONTRACT[ERROR_MAX_ACTIVATIONS_REACHED],
            },
            operation="validate",
            network_message="network",
            network_license_status=LicenseStatus.NETWORK_ERROR,
        )
        self.assertFalse(failure.result.success)
        self.assertEqual(
            failure.result.operation_status, LicenseOperationStatus.NETWORK_ERROR
        )
        self.assertEqual(failure.result.license_status, LicenseStatus.NETWORK_ERROR)
        self.assertEqual(failure.result.message, CONTRACT_ERROR_MESSAGE)
        self.assertIsNone(failure.result.error_code)
        self.assertEqual(failure.server_message, CONTRACT_ERROR_MESSAGE)

    def test_failure_parser_rejects_mismatched_error_name_and_code(self):
        failure = parse_failure_response(
            {
                "success": False,
                "error": "Mismatch",
                "error_name": ERROR_LICENSE_NOT_FOUND,
                "error_code": ERROR_CONTRACT[ERROR_MAX_ACTIVATIONS_REACHED],
            },
            operation="activate",
            network_message="network",
        )
        self.assertFalse(failure.result.success)
        self.assertEqual(
            failure.result.operation_status, LicenseOperationStatus.NETWORK_ERROR
        )
        self.assertEqual(failure.result.license_status, LicenseStatus.INVALID)
        self.assertEqual(failure.result.message, CONTRACT_ERROR_MESSAGE)
        self.assertIsNone(failure.result.error_code)

    def test_signed_success_parser_rejects_unsigned_success_payload(self):
        response, contract_error = parse_signed_success_response(
            {"valid": True, "expiry_date": "2030-01-01T00:00:00"},
            success_field="valid",
            operation="validate",
        )
        self.assertIsNone(response)
        self.assertIsNotNone(contract_error)
        self.assertFalse(contract_error.success)
        self.assertEqual(
            contract_error.operation_status, LicenseOperationStatus.NETWORK_ERROR
        )
        self.assertEqual(contract_error.license_status, LicenseStatus.NETWORK_ERROR)
        self.assertEqual(contract_error.message, CONTRACT_ERROR_MESSAGE)

    def test_failure_parser_rejects_malformed_markers_and_error_codes(self):
        valid_error = {
            "error": "License revoked",
            "error_name": ERROR_LICENSE_REVOKED,
            "error_code": ERROR_CONTRACT[ERROR_LICENSE_REVOKED],
        }
        malformed_payloads = {
            "success_marker_true": {**valid_error, "success": True},
            "marker_missing": dict(valid_error),
            "marker_wrong_field_for_activate": {**valid_error, "valid": False},
            "unknown_error_name": {
                **valid_error,
                "success": False,
                "error_name": "SOMETHING_ELSE",
            },
            "missing_error_name": {
                "success": False,
                "error_code": ERROR_CONTRACT[ERROR_LICENSE_REVOKED],
            },
            "string_error_code": {
                **valid_error,
                "success": False,
                "error_code": str(ERROR_CONTRACT[ERROR_LICENSE_REVOKED]),
            },
            "bool_error_code": {**valid_error, "success": False, "error_code": True},
        }
        for label, payload in malformed_payloads.items():
            with self.subTest(label=label):
                failure = parse_failure_response(
                    payload, operation="activate", network_message="network"
                )
                self.assertFalse(failure.result.success)
                self.assertEqual(
                    failure.result.operation_status,
                    LicenseOperationStatus.NETWORK_ERROR,
                )
                self.assertEqual(failure.result.message, CONTRACT_ERROR_MESSAGE)
                self.assertIsNone(failure.result.error_code)

    def test_failure_parser_maps_every_contract_error_for_each_operation(self):
        expected = {
            ERROR_LICENSE_NOT_FOUND: LicenseOperationStatus.INVALID_KEY,
            ERROR_LICENSE_EXPIRED: LicenseOperationStatus.EXPIRED,
            ERROR_LICENSE_REVOKED: LicenseOperationStatus.REVOKED,
            ERROR_MAX_ACTIVATIONS_REACHED: (
                LicenseOperationStatus.ACTIVATION_LIMIT_REACHED
            ),
            ERROR_INVALID_HWID: LicenseOperationStatus.FAILED,
            ERROR_DEVICE_ACTIVATION_INACTIVE: (
                LicenseOperationStatus.DEVICE_ACTIVATION_INACTIVE
            ),
            ERROR_INVALID_ACTIVATION_IDENTITY: LicenseOperationStatus.FAILED,
        }
        self.assertEqual(set(expected), set(ERROR_CONTRACT))
        for operation in ("activate", "deactivate", "validate"):
            marker = "valid" if operation == "validate" else "success"
            for error_name, status in expected.items():
                with self.subTest(operation=operation, error_name=error_name):
                    failure = parse_failure_response(
                        {
                            marker: False,
                            "error": "server text",
                            "error_name": error_name,
                            "error_code": ERROR_CONTRACT[error_name],
                        },
                        operation=operation,
                        network_message="network",
                    )
                    self.assertFalse(failure.result.success)
                    self.assertEqual(failure.result.operation_status, status)
                    self.assertEqual(
                        failure.result.error_code, ERROR_CONTRACT[error_name]
                    )
                    self.assertEqual(failure.server_message, "server text")
        expired = parse_failure_response(
            {
                "valid": False,
                "error_name": ERROR_LICENSE_EXPIRED,
                "error_code": ERROR_CONTRACT[ERROR_LICENSE_EXPIRED],
            },
            operation="validate",
            network_message="network",
        )
        self.assertEqual(expired.result.license_status, LicenseStatus.EXPIRED)
        self.assertEqual(expired.server_message, "Validation failed")

    def test_the_log_only_server_message_names_each_operation_in_full(self):
        for operation, expected in (
            ("activate", "Activation failed"),
            ("validate", "Validation failed"),
            ("deactivate", "Deactivation failed"),
        ):
            with self.subTest(operation=operation):
                failure = parse_failure_response(
                    {
                        ("valid" if operation == "validate" else "success"): False,
                        "error_name": ERROR_LICENSE_EXPIRED,
                        "error_code": ERROR_CONTRACT[ERROR_LICENSE_EXPIRED],
                    },
                    operation=operation,
                    network_message="network",
                )
                self.assertEqual(failure.server_message, expected)

    def test_the_success_message_is_one_full_sentence_per_operation(self):
        expiry = datetime(2027, 1, 31, tzinfo=UTC)
        self.assertEqual(
            build_success_result(
                expiry,
                ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_ACTIVATED_VALID_UNTIL,
                license_stored=True,
                license_version=1,
            ).message,
            "License activated successfully. It is valid until 2027-01-31.",
        )
        self.assertEqual(
            build_success_result(
                expiry,
                VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_IS_VALID_UNTIL,
                license_stored=True,
                license_version=1,
            ).message,
            "The license is valid until 2027-01-31.",
        )

    def test_private_values_are_hidden_in_every_spelling_and_the_reason_stays(self):
        hwid = "v1:" + "0A" * 32
        for text, expected in (
            ("Key ABC-123-XYZ revoked", "Key [hidden] revoked"),
            ("Key abc123xyz revoked", "Key [hidden] revoked"),
            ("Key=xxABC 123_xyzxx revoked", "Key=xx[hidden]xx revoked"),
            (f"HWID {hwid} unknown", "HWID [hidden] unknown"),
            (f"HWID {hwid[3:].lower()} unknown", "HWID [hidden] unknown"),
            (f"HWID {'-'.join(['0a'] * 32)} unknown", "HWID [hidden] unknown"),
            (f"HWID {' '.join(['0a'] * 32)} unknown", "HWID [hidden] unknown"),
            ("Hash " + "9f" * 32 + " differs", "Hash [hidden] differs"),
            ("Hash " + "9F:" * 19 + "9F differs", "Hash [hidden] differs"),
            ("Signature " + "Zq+/" * 21 + "Zg== differs", "Signature [hidden] differs"),
            ("Signature q+/Z8== is wrong", "Signature [hidden] is wrong"),
            ("HWID too long", "HWID too long"),
            ("A seat is taken", "A seat is taken"),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    hide_private_values(
                        text, ("ABC-123-XYZ", hwid, "q+/Z8==", None, "")
                    ),
                    expected,
                )

    def test_a_value_that_ends_with_a_colon_hides_only_itself(self):
        self.assertEqual(
            hide_private_values("Key LIC-1234: refused", ("LIC-1234:",)),
            "Key [hidden] refused",
        )

    def test_a_very_short_key_is_hidden_only_as_a_word(self):
        self.assertEqual(
            hide_private_values("Key a has a bad idea about it", ("A",)),
            "Key [hidden] has [hidden] bad idea about it",
        )
        self.assertEqual(
            hide_private_values("Key --- refused", ("---",)), "Key [hidden] refused"
        )

    def test_the_server_error_codes_are_the_published_contract(self):
        self.assertEqual(
            dict(ERROR_CONTRACT),
            {
                "LICENSE_NOT_FOUND": 1001,
                "LICENSE_EXPIRED": 1002,
                "LICENSE_REVOKED": 1003,
                "MAX_ACTIVATIONS_REACHED": 1005,
                "INVALID_HWID": 1006,
                "DEVICE_ACTIVATION_INACTIVE": 1007,
                "INVALID_ACTIVATION_IDENTITY": 1008,
            },
        )
        for name, code in ERROR_CONTRACT.items():
            with self.subTest(error_name=name):
                accepted = parse_failure_response(
                    {"success": False, "error_name": name, "error_code": code},
                    operation="activate",
                    network_message="network",
                )
                self.assertEqual(accepted.error_code, code)
                for wrong in (code + 1, code - 1, 0):
                    rejected = parse_failure_response(
                        {"success": False, "error_name": name, "error_code": wrong},
                        operation="activate",
                        network_message="network",
                    )
                    self.assertEqual(rejected.result.message, CONTRACT_ERROR_MESSAGE)
                    self.assertEqual(rejected.error_code, wrong)
                    self.assertIsNone(rejected.result.error_code)

    def test_only_integer_error_codes_are_echoed_from_a_rejected_failure(self):
        for label, code, echoed in (
            ("string", "1001", None),
            ("bool", True, None),
            ("float", 1001.0, None),
            ("null", None, None),
            ("other integer", 7, 7),
        ):
            with self.subTest(label=label):
                failure = parse_failure_response(
                    {
                        "success": False,
                        "error_name": ERROR_LICENSE_NOT_FOUND,
                        "error_code": code,
                    },
                    operation="activate",
                    network_message="network",
                )
                self.assertEqual(failure.result.message, CONTRACT_ERROR_MESSAGE)
                self.assertEqual(failure.error_code, echoed)

    def test_each_server_error_keeps_its_user_message_and_license_status(self):
        expired_validate = "This license key has expired. Please contact support to renew your license."
        expected = {
            "LICENSE_NOT_FOUND": (
                "License key not found. Please check the key and try again, or contact support.",
                {"activate": "invalid", "deactivate": "invalid", "validate": "invalid"},
            ),
            "LICENSE_REVOKED": (
                "This license has been revoked. Please contact support for more information.",
                {"activate": "invalid", "deactivate": "invalid", "validate": "invalid"},
            ),
            "MAX_ACTIVATIONS_REACHED": (
                "License activation limit reached. This license is active on the maximum number of devices.",
                {"activate": "invalid", "deactivate": "invalid", "validate": "invalid"},
            ),
            "DEVICE_ACTIVATION_INACTIVE": (
                "This device is not currently activated for this license.",
                {"activate": "invalid", "deactivate": "invalid", "validate": "invalid"},
            ),
            "INVALID_HWID": (
                "The license server rejected this computer's hardware ID. Please contact support.",
                {"activate": "invalid", "deactivate": "invalid", "validate": "invalid"},
            ),
            "INVALID_ACTIVATION_IDENTITY": (
                "The license server rejected the Windows activation identity. Please contact support.",
                {"activate": "invalid", "deactivate": "invalid", "validate": "invalid"},
            ),
        }
        for name, (message, statuses) in expected.items():
            for operation, status in statuses.items():
                with self.subTest(error_name=name, operation=operation):
                    failure = parse_failure_response(
                        {
                            "valid" if operation == "validate" else "success": False,
                            "error_name": name,
                            "error_code": ERROR_CONTRACT[name],
                        },
                        operation=operation,
                        network_message="network",
                    )
                    self.assertEqual(failure.result.message, message)
                    self.assertEqual(failure.result.license_status.value, status)
        expired = {
            "activate": (expired_validate, "invalid"),
            "validate": (expired_validate, "expired"),
            "deactivate": (
                "This license has expired and cannot be deactivated. Please contact support for assistance.",
                "invalid",
            ),
        }
        for operation, (message, status) in expired.items():
            with self.subTest(error_name="LICENSE_EXPIRED", operation=operation):
                failure = parse_failure_response(
                    {
                        "valid" if operation == "validate" else "success": False,
                        "error_name": "LICENSE_EXPIRED",
                        "error_code": 1002,
                    },
                    operation=operation,
                    network_message="network",
                )
                self.assertEqual(failure.result.message, message)
                self.assertEqual(failure.result.license_status.value, status)

    def test_a_license_key_is_trimmed_and_refused_when_blank_or_over_80_characters(
        self,
    ):
        for label, typed, expected in (
            ("missing", None, None),
            ("empty", "", None),
            ("only spaces", "   ", None),
            ("padded", "  LIC-1  ", "LIC-1"),
            ("at the limit", " " + "K" * 80 + " ", "K" * 80),
            ("over the limit", "K" * 81, None),
        ):
            with self.subTest(label=label):
                self.assertEqual(clean_license_key(typed), expected)

    def test_a_deactivation_reply_is_a_message_a_refusal_or_a_contract_error(self):
        for label, response, expected in (
            ("message", {"success": True, "message": " Done. "}, "Done."),
            ("no message", {"success": True}, "License deactivated successfully."),
            (
                "blank message",
                {"success": True, "message": " "},
                "License deactivated successfully.",
            ),
            ("refusal", {"success": False, "message": "No."}, None),
        ):
            with self.subTest(label=label):
                self.assertEqual(
                    parse_deactivate_success_response(response), (expected, None)
                )
        for label, response in (
            ("no marker", {"message": "Done."}),
            ("marker is not a boolean", {"success": 1, "message": "Done."}),
        ):
            with self.subTest(label=label):
                message, contract_error = parse_deactivate_success_response(response)
                self.assertIsNone(message)
                self.assertEqual(contract_error.message, CONTRACT_ERROR_MESSAGE)
                self.assertEqual(contract_error.license_status, LicenseStatus.INVALID)

    def test_an_expiry_date_with_a_time_zone_keeps_its_instant(self):
        for expiry_text, offset, instant in (
            (
                "2030-01-01T01:30:00+02:00",
                timedelta(hours=2),
                datetime(2029, 12, 31, 23, 30, tzinfo=UTC),
            ),
            (
                "2030-01-01T01:30:00",
                timedelta(0),
                datetime(2030, 1, 1, 1, 30, tzinfo=UTC),
            ),
        ):
            with self.subTest(expiry_text=expiry_text):
                response, contract_error = parse_signed_success_response(
                    {"success": True, "expiry_date": expiry_text, "signature": "sig"},
                    success_field="success",
                    operation="activate",
                )
                self.assertIsNone(contract_error)
                self.assertEqual(response.expiry_date, instant)
                self.assertEqual(response.expiry_date.utcoffset(), offset)

    def test_an_error_result_without_its_own_license_status_reads_invalid(self):
        for given, expected in (
            (None, LicenseStatus.INVALID),
            (LicenseStatus.EXPIRED, LicenseStatus.EXPIRED),
        ):
            with self.subTest(given=given):
                result = create_error_result(
                    LicenseOperationStatus.FAILED, "Refused.", license_status=given
                )
                self.assertIs(result.success, False)
                self.assertEqual(result.license_status, expected)
                self.assertEqual(result.message, "Refused.")

    def test_parsed_license_responses_are_immutable(self):
        failure = parse_failure_response(
            None, operation="validate", network_message="offline"
        )
        with self.assertRaises(FrozenInstanceError):
            failure.error_code = 1
        response, _error = parse_signed_success_response(
            {"success": True, "expiry_date": "2030-01-01", "signature": "sig"},
            success_field="success",
            operation="activate",
        )
        with self.assertRaises(FrozenInstanceError):
            response.signature = "other"

    def test_failure_parser_reports_network_failure_for_missing_response(self):
        failure = parse_failure_response(
            None,
            operation="validate",
            network_message="offline",
            network_license_status=LicenseStatus.NETWORK_ERROR,
        )
        self.assertFalse(failure.result.success)
        self.assertEqual(
            failure.result.operation_status, LicenseOperationStatus.NETWORK_ERROR
        )
        self.assertEqual(failure.result.license_status, LicenseStatus.NETWORK_ERROR)
        self.assertEqual(failure.result.message, "offline")
        self.assertIsNone(failure.error_code)

    def test_signed_success_parser_accepts_complete_payload_and_rejects_bad_fields(
        self,
    ):
        response, contract_error = parse_signed_success_response(
            {
                "success": True,
                "expiry_date": "2030-01-01T00:00:00",
                "signature": " sig ",
            },
            success_field="success",
            operation="activate",
        )
        self.assertIsNone(contract_error)
        self.assertEqual(response.signature, "sig")
        self.assertEqual(response.expiry_date_text, "2030-01-01T00:00:00")
        self.assertEqual(response.expiry_date.year, 2030)
        self.assertIsNotNone(response.expiry_date.tzinfo)
        self.assertEqual(
            parse_signed_success_response(
                {"success": False}, success_field="success", operation="activate"
            ),
            (None, None),
        )
        bad_payloads = {
            "missing_signature": {"success": True, "expiry_date": "2030-01-01"},
            "missing_expiry": {"success": True, "signature": "sig"},
            "truthy_non_bool_marker": {
                "success": 1,
                "expiry_date": "2030-01-01",
                "signature": "sig",
            },
        }
        for label, payload in bad_payloads.items():
            with self.subTest(label=label):
                response, contract_error = parse_signed_success_response(
                    payload, success_field="success", operation="activate"
                )
                self.assertIsNone(response)
                self.assertEqual(contract_error.message, CONTRACT_ERROR_MESSAGE)
                self.assertEqual(contract_error.license_status, LicenseStatus.INVALID)
        response, contract_error = parse_signed_success_response(
            {"valid": True, "expiry_date": "not-a-date", "signature": "sig"},
            success_field="valid",
            operation="validate",
        )
        self.assertIsNone(response)
        self.assertEqual(
            contract_error.message,
            LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_EXPIRY_DATE,
        )
        self.assertEqual(contract_error.license_status, LicenseStatus.NETWORK_ERROR)
