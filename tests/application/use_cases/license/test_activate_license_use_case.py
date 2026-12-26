import logging
import unittest
from datetime import UTC, datetime

from ost_visualizer.application.dtos.license_activation_identity_dto import (
    LicenseActivationIdentityError,
)
from ost_visualizer.application.dtos.license_dto import LicenseOperationStatus
from ost_visualizer.application.use_cases.license.activate_license_use_case import (
    ActivateLicenseUseCase,
)
from ost_visualizer.application.use_cases.license.utils.license_use_case import (
    ERROR_CONTRACT,
    ERROR_LICENSE_REVOKED,
)
from ost_visualizer.domain.entities.license import LicenseStatus
from ost_visualizer.domain.services.hardware_identity import HWID_VERSION
from ost_visualizer.shared.texts import (
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_ACTIVATION_SUCCEEDED_BUT_THE_LICENSE_COULD,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_PLEASE,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_IDENTIFY_THE_CURRENT_WINDOWS,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_KEY_IS_MISSING_OR_TOO,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
    LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_RESPONSE,
    LICENSE_USE_CASE_MESSAGE_THIS_LICENSE_HAS_BEEN_REVOKED_PLEASE,
)

TEST_HWID = "v1:" + "A" * 64
LOGGER_NAME = "test.activate_license"
SIGNED_SUCCESS = {
    "success": True,
    "expiry_date": "2027-03-04T00:00:00+00:00",
    "signature": "signed",
}


def _identity_unavailable() -> LicenseActivationIdentityError:
    return LicenseActivationIdentityError("no identity")


class FakeModel:
    def __init__(self, *, signature_valid=True, update_error=None):
        self.hwid = TEST_HWID
        self.signature_valid = signature_valid
        self.update_error = update_error
        self.signature_checks = []
        self.updates = []
        self.refused_keys = []
        self.license_is_stored = True
        self.license_key = None
        self.signature = "signature"

    def verify_response_signature(self, license_key, expiry_text, hwid, signature):
        self.signature_checks.append((license_key, expiry_text, hwid, signature))
        return self.signature_valid

    def end_offline_grace(self, license_key):
        self.refused_keys.append(license_key)

    def update(self, **values):
        self.updates.append(values)
        if self.update_error is not None:
            raise self.update_error
        return 7


class FakeApiClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def activate(self, license_key, hwid):
        self.calls.append((license_key, hwid))
        if self.error is not None:
            raise self.error
        return self.response


class ActivateLicenseUseCaseBranchTests(unittest.TestCase):
    def execute(self, model, api_client, license_key=" LIC-key "):
        logger = logging.getLogger(LOGGER_NAME)
        with _Capture(logger) as logs:
            result = ActivateLicenseUseCase(model, api_client, logger).execute(
                license_key
            )
        return result, logs.records

    def test_missing_key_and_unusable_hwid_skip_the_server(self):
        api_client = FakeApiClient((True, dict(SIGNED_SUCCESS)))
        result, records = self.execute(FakeModel(), api_client, "   ")
        self.assertEqual(result.operation_status, LicenseOperationStatus.INVALID_KEY)
        self.assertEqual(
            result.message,
            ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_KEY_IS_MISSING_OR_TOO,
        )
        model = FakeModel()
        model.hwid = "not-canonical"
        result, records = self.execute(model, api_client)
        self.assertEqual(result.operation_status, LicenseOperationStatus.FAILED)
        self.assertEqual(
            result.message,
            ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
        )
        self.assertEqual(api_client.calls, [])
        self.assertEqual(records, [])

    def test_identity_failure_is_logged_and_reported(self):
        result, records = self.execute(
            FakeModel(), FakeApiClient(error=_identity_unavailable())
        )
        self.assertEqual(result.operation_status, LicenseOperationStatus.FAILED)
        self.assertEqual(
            result.message,
            ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_IDENTIFY_THE_CURRENT_WINDOWS,
        )
        self.assertEqual(
            [(r.levelno, r.getMessage()) for r in records],
            [
                (
                    logging.ERROR,
                    "License activation identity unavailable: no identity",
                )
            ],
        )

    def test_signed_success_updates_the_model_with_the_signed_values(self):
        model = FakeModel()
        api_client = FakeApiClient((True, dict(SIGNED_SUCCESS)))
        result, records = self.execute(model, api_client)
        self.assertTrue(result.success)
        self.assertEqual(result.operation_status, LicenseOperationStatus.SUCCESS)
        self.assertEqual(result.license_status, LicenseStatus.VALID)
        self.assertIn("2027-03-04", result.message)
        self.assertEqual(api_client.calls, [("LIC-key", TEST_HWID)])
        self.assertEqual(
            model.signature_checks,
            [("LIC-key", SIGNED_SUCCESS["expiry_date"], TEST_HWID, "signed")],
        )
        self.assertEqual(
            model.updates,
            [
                {
                    "license_key": "LIC-key",
                    "expiry_date": datetime(2027, 3, 4, tzinfo=UTC),
                    "signature": "signed",
                    "hwid": TEST_HWID,
                    "hwid_version": HWID_VERSION,
                    "signed_expiry_date": SIGNED_SUCCESS["expiry_date"],
                }
            ],
        )
        self.assertEqual(records, [])

    def test_contract_error_in_a_success_response_is_returned_and_logged(self):
        model = FakeModel()
        result, records = self.execute(
            model, FakeApiClient((True, {"success": "yes", "signature": "signed"}))
        )
        self.assertEqual(result.operation_status, LicenseOperationStatus.NETWORK_ERROR)
        self.assertEqual(
            result.message,
            LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_RESPONSE,
        )
        self.assertEqual(model.updates, [])
        self.assertEqual(
            [(r.levelno, r.getMessage()) for r in records],
            [(logging.WARNING, "License activation response contract failed")],
        )

    def test_server_failure_marker_in_a_success_response_maps_the_error(self):
        response = {
            "success": False,
            "error": "revoked",
            "error_name": ERROR_LICENSE_REVOKED,
            "error_code": ERROR_CONTRACT[ERROR_LICENSE_REVOKED],
        }
        for success in (True, False):
            with self.subTest(success=success):
                model = FakeModel()
                result, records = self.execute(
                    model, FakeApiClient((success, dict(response)))
                )
                self.assertEqual(
                    result.operation_status, LicenseOperationStatus.REVOKED
                )
                self.assertEqual(
                    result.message,
                    LICENSE_USE_CASE_MESSAGE_THIS_LICENSE_HAS_BEEN_REVOKED_PLEASE,
                )
                self.assertEqual(model.signature_checks, [])
                self.assertEqual(model.refused_keys, ["LIC-key"])
                self.assertEqual(
                    [(r.levelno, r.getMessage()) for r in records],
                    [
                        (
                            logging.WARNING,
                            "License activation failed: revoked (code: 1003)",
                        )
                    ],
                )

    def test_only_a_clear_refusal_ends_the_grace(self):
        unclear = {
            "no_answer": (False, None),
            "unknown_error": (
                False,
                {"success": False, "error_name": "OTHER", "error_code": 1003},
            ),
            "wrong_code": (
                False,
                {
                    "success": False,
                    "error_name": ERROR_LICENSE_REVOKED,
                    "error_code": 1001,
                },
            ),
            "unmarked": (True, {"message": "done"}),
            "success": (True, dict(SIGNED_SUCCESS)),
        }
        for label, response in unclear.items():
            with self.subTest(label=label):
                model = FakeModel()
                self.execute(model, FakeApiClient(response))
                self.assertEqual(model.refused_keys, [])

    def test_a_failed_request_with_a_signed_success_body_stores_nothing(self):
        model = FakeModel()
        result, _records = self.execute(
            model, FakeApiClient((False, dict(SIGNED_SUCCESS)))
        )
        self.assertFalse(result.success)
        self.assertEqual(result.operation_status, LicenseOperationStatus.NETWORK_ERROR)
        self.assertEqual(model.signature_checks, [])
        self.assertEqual(model.updates, [])
        self.assertEqual(model.refused_keys, [])

    def test_network_failure_reports_the_connection_message(self):
        result, records = self.execute(FakeModel(), FakeApiClient((True, None)))
        self.assertEqual(result.operation_status, LicenseOperationStatus.NETWORK_ERROR)
        self.assertEqual(
            result.message,
            ACTIVATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_PLEASE,
        )
        self.assertEqual(len(records), 1)

    def test_bad_signature_never_updates_the_model(self):
        model = FakeModel(signature_valid=False)
        result, records = self.execute(
            model, FakeApiClient((True, dict(SIGNED_SUCCESS)))
        )
        self.assertEqual(result.operation_status, LicenseOperationStatus.FAILED)
        self.assertEqual(
            result.message,
            ACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
        )
        self.assertEqual(model.updates, [])
        self.assertEqual(
            [(r.levelno, r.getMessage()) for r in records],
            [
                (
                    logging.WARNING,
                    "License activation response signature verification failed",
                )
            ],
        )

    def test_the_server_text_is_logged_without_private_values(self):
        model = FakeModel()
        model.license_key = "OLD-key-9876"
        error = f"LICKEY1234, {TEST_HWID[3:]}, old key 9876 and signature: seat taken"
        _result, records = self.execute(
            model,
            FakeApiClient(
                (
                    False,
                    {
                        "success": False,
                        "error": error,
                        "error_name": "LICENSE_REVOKED",
                        "error_code": 1003,
                    },
                )
            ),
            "LIC-key-1234",
        )
        self.assertEqual(
            [record.getMessage() for record in records],
            [
                (
                    "License activation failed: [hidden], [hidden], [hidden] and "
                    "[hidden]: seat taken (code: 1003)"
                )
            ],
        )

    def test_local_failure_after_a_valid_signature_is_reported(self):
        model = FakeModel(update_error=ValueError("bad expiry"))
        result, records = self.execute(
            model, FakeApiClient((True, dict(SIGNED_SUCCESS)))
        )
        self.assertEqual(result.operation_status, LicenseOperationStatus.FAILED)
        self.assertEqual(
            result.message,
            ACTIVATE_LICENSE_USE_CASE_MESSAGE_ACTIVATION_SUCCEEDED_BUT_THE_LICENSE_COULD,
        )
        self.assertEqual(len(model.updates), 1)
        self.assertEqual(
            [(r.levelno, r.getMessage()) for r in records],
            [
                (
                    logging.ERROR,
                    "License activation local verification failed: bad expiry",
                )
            ],
        )

    def test_an_accepted_license_that_cannot_be_stored_succeeds_and_says_so(self):
        for stored in (True, False):
            with self.subTest(stored=stored):
                model = FakeModel()
                model.license_is_stored = stored
                result, records = self.execute(
                    model, FakeApiClient((True, dict(SIGNED_SUCCESS)))
                )
                self.assertIs(result.success, True)
                self.assertIs(result.license_stored, stored)
                self.assertEqual(result.license_version, 7)
                self.assertEqual(records, [])


class _Capture(logging.Handler):
    def __init__(self, logger):
        super().__init__(level=logging.DEBUG)
        self.records = []
        self._logger = logger

    def emit(self, record):
        self.records.append(record)

    def __enter__(self):
        self._propagate = self._logger.propagate
        self._level = self._logger.level
        self._logger.addHandler(self)
        self._logger.propagate = False
        self._logger.setLevel(logging.DEBUG)
        return self

    def __exit__(self, *_exc):
        self._logger.removeHandler(self)
        self._logger.propagate = self._propagate
        self._logger.setLevel(self._level)
