import logging
import unittest
from contextlib import nullcontext

from ost_visualizer.application.dtos.license_dto import LicenseOperationStatus
from ost_visualizer.application.use_cases.license.utils.license_use_case import (
    ERROR_CONTRACT,
    ERROR_LICENSE_REVOKED,
)
from ost_visualizer.application.use_cases.license.validate_license_use_case import (
    ValidateLicenseUseCase,
)
from ost_visualizer.domain.entities.license import LicenseStatus
from ost_visualizer.domain.services.hardware_identity import HWID_VERSION
from ost_visualizer.shared.texts import (
    LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_EXPIRY_DATE,
    LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_RESPONSE,
    LICENSE_USE_CASE_MESSAGE_THIS_LICENSE_HAS_BEEN_REVOKED_PLEASE,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_YOUR,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_NO_LICENSE_KEY_PROVIDED,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_ACCEPTED_BY_THE,
)

TEST_HWID = "v1:" + "A" * 64
LOGGER_NAME = "test.validate_license"
EXPIRY = "2027-03-04T00:00:00+00:00"
REFUSAL = {
    "valid": False,
    "error_name": ERROR_LICENSE_REVOKED,
    "error_code": ERROR_CONTRACT[ERROR_LICENSE_REVOKED],
}
SIGNED_SUCCESS = {"valid": True, "expiry_date": EXPIRY, "signature": "signed"}


class FakeModel:
    def __init__(self, *, signature_valid=True, update_error=None):
        self.license_key = "LIC-key"
        self.hwid = TEST_HWID
        self.signature_valid = signature_valid
        self.update_error = update_error
        self.signature_checks = []
        self.updates = []
        self.refused_keys = []
        self.stored_refusals = []
        self.license_is_stored = True
        self.license_version = 0
        self.signature = "signature"

    def answer_to(self, license_version):
        return nullcontext(license_version == self.license_version)

    def verify_response_signature(self, license_key, expiry_text, hwid, signature):
        self.signature_checks.append((license_key, expiry_text, hwid, signature))
        return self.signature_valid

    def end_offline_grace(self, license_key):
        self.refused_keys.append(license_key)
        self.license_version += 1

    def end_stored_offline_grace(self, license_key, license_version):
        self.stored_refusals.append((license_key, license_version))

    def update(self, **values):
        self.updates.append(values)
        if self.update_error is not None:
            raise self.update_error
        self.license_version += 1
        return self.license_version


class FakeApiClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def validate(self, license_key, hwid):
        self.calls.append((license_key, hwid))
        return self.response


class ValidateLicenseUseCaseTests(unittest.TestCase):
    def execute(self, model, response, license_key=None):
        self.client = FakeApiClient(response)
        logger = logging.getLogger(LOGGER_NAME)
        return ValidateLicenseUseCase(model, self.client, logger).execute(license_key)

    def assert_failed(self, result, message):
        self.assertIs(result.success, False)
        self.assertEqual(result.operation_status, LicenseOperationStatus.FAILED)
        self.assertEqual(result.license_status, LicenseStatus.INVALID)
        self.assertEqual(result.message, message)

    def test_a_signed_confirmation_updates_the_stored_license(self):
        model = FakeModel()
        with self.assertNoLogs(LOGGER_NAME):
            result = self.execute(model, (True, dict(SIGNED_SUCCESS)))
        self.assertIs(result.success, True)
        self.assertIs(result.license_stored, True)
        self.assertEqual(result.license_status, LicenseStatus.VALID)
        self.assertIn("2027-03-04", result.message)
        self.assertEqual(self.client.calls, [("LIC-key", TEST_HWID)])
        self.assertEqual(
            model.signature_checks, [("LIC-key", EXPIRY, TEST_HWID, "signed")]
        )
        (values,) = model.updates
        self.assertEqual(values.pop("expiry_date").isoformat(), EXPIRY)
        self.assertEqual(
            values,
            {
                "license_key": "LIC-key",
                "signature": "signed",
                "hwid": TEST_HWID,
                "hwid_version": HWID_VERSION,
                "signed_expiry_date": EXPIRY,
            },
        )
        self.assertEqual(model.refused_keys, [])

    def test_a_refusal_ends_the_grace_with_every_http_status(self):
        for reached in (True, False):
            with self.subTest(reached=reached):
                model = FakeModel()
                with self.assertLogs(LOGGER_NAME, "WARNING"):
                    result = self.execute(
                        model,
                        (
                            reached,
                            {
                                "valid": False,
                                "error": "revoked",
                                "error_name": ERROR_LICENSE_REVOKED,
                                "error_code": ERROR_CONTRACT[ERROR_LICENSE_REVOKED],
                            },
                        ),
                    )
                self.assertIs(result.success, False)
                self.assertEqual(
                    result.operation_status, LicenseOperationStatus.REVOKED
                )
                self.assertEqual(
                    result.message,
                    LICENSE_USE_CASE_MESSAGE_THIS_LICENSE_HAS_BEEN_REVOKED_PLEASE,
                )
                self.assertEqual(model.refused_keys, ["LIC-key"])
                self.assertEqual(model.updates, [])

    def test_an_answer_that_is_no_clear_refusal_keeps_the_grace(self):
        for response in (
            (False, None),
            (True, None),
            (True, {"message": "done"}),
            (False, dict(SIGNED_SUCCESS)),
            (False, {"valid": False, "error_name": "OTHER", "error_code": 1003}),
        ):
            with self.subTest(response=response):
                model = FakeModel()
                watch = (
                    self.assertNoLogs(LOGGER_NAME)
                    if response[1] is None
                    else self.assertLogs(LOGGER_NAME, "WARNING")
                )
                with watch:
                    result = self.execute(model, response)
                self.assertEqual(
                    result.operation_status, LicenseOperationStatus.NETWORK_ERROR
                )
                self.assertEqual(result.license_status, LicenseStatus.NETWORK_ERROR)
                self.assertEqual(model.refused_keys, [])
                self.assertEqual(model.updates, [])
        self.assertEqual(
            self.execute(FakeModel(), (False, None)).message,
            VALIDATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_YOUR,
        )

    def test_a_confirmation_without_a_signature_is_not_stored(self):
        model = FakeModel()
        with self.assertLogs(LOGGER_NAME, "WARNING"):
            result = self.execute(model, (True, {"valid": True, "expiry_date": EXPIRY}))
        self.assertEqual(result.operation_status, LicenseOperationStatus.NETWORK_ERROR)
        self.assertEqual(
            result.message,
            LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_RESPONSE,
        )
        self.assertEqual(model.updates, [])
        self.assertEqual(model.refused_keys, [])

    def test_a_confirmation_with_an_unreadable_expiry_date_says_so(self):
        model = FakeModel()
        with self.assertLogs(LOGGER_NAME, "WARNING"):
            result = self.execute(model, (True, {**SIGNED_SUCCESS, "expiry_date": "?"}))
        self.assertEqual(
            result.message,
            LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RETURNED_AN_INVALID_EXPIRY_DATE,
        )
        self.assertEqual(result.license_status, LicenseStatus.NETWORK_ERROR)
        self.assertEqual(model.updates, [])

    def test_a_given_key_is_checked_instead_of_the_stored_key(self):
        model = FakeModel()
        result = self.execute(model, (True, dict(SIGNED_SUCCESS)), "OTHER-key")
        self.assertIs(result.success, True)
        self.assertEqual(self.client.calls, [("OTHER-key", TEST_HWID)])
        self.assertEqual(model.updates[0]["license_key"], "OTHER-key")

    def test_a_wrong_signature_fails_and_stores_nothing(self):
        model = FakeModel(signature_valid=False)
        with self.assertLogs(LOGGER_NAME, "WARNING"):
            result = self.execute(model, (True, dict(SIGNED_SUCCESS)))
        self.assert_failed(
            result,
            VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
        )
        self.assertEqual(model.updates, [])
        self.assertEqual(model.refused_keys, [])

    def test_a_confirmation_that_is_not_valid_on_this_computer_is_reported(self):
        model = FakeModel(update_error=ValueError("cache"))
        with self.assertLogs(LOGGER_NAME, "ERROR"):
            result = self.execute(model, (True, dict(SIGNED_SUCCESS)))
        self.assert_failed(
            result,
            VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_ACCEPTED_BY_THE,
        )
        self.assertEqual(model.refused_keys, [])

    def test_a_confirmation_that_cannot_be_stored_succeeds_and_says_so(self):
        model = FakeModel()
        model.license_is_stored = False
        result = self.execute(model, (True, dict(SIGNED_SUCCESS)))
        self.assertIs(result.success, True)
        self.assertEqual(result.license_status, LicenseStatus.VALID)
        self.assertIs(result.license_stored, False)

    def test_an_answer_older_than_a_change_of_the_license_is_ignored(self):
        for response in (
            (False, REFUSAL),
            (False, None),
            (True, dict(SIGNED_SUCCESS)),
        ):
            with self.subTest(response=response):
                model = FakeModel()

                class SlowApiClient(FakeApiClient):
                    def validate(self, license_key, hwid, model=model):
                        model.license_version += 1
                        return super().validate(license_key, hwid)

                result = ValidateLicenseUseCase(
                    model, SlowApiClient(response), logging.getLogger(LOGGER_NAME)
                ).execute()
                self.assertIs(result.success, False)
                self.assertEqual(
                    result.operation_status, LicenseOperationStatus.SUPERSEDED
                )
                self.assertIsNone(result.license_status)
                self.assertEqual(result.license_version, 0)
                self.assertEqual(model.refused_keys, [])
                self.assertEqual(
                    model.stored_refusals,
                    [("LIC-key", 0)] if response[1] is REFUSAL else [],
                )
                self.assertEqual(model.updates, [])

    def test_a_counted_answer_tells_the_license_version_it_belongs_to(self):
        for response, version in (
            ((True, dict(SIGNED_SUCCESS)), 1),
            ((False, REFUSAL), 1),
            ((False, None), 0),
        ):
            with self.subTest(response=response):
                result = self.execute(FakeModel(), response)
                self.assertEqual(result.license_version, version)

    def test_the_server_text_is_logged_without_private_values(self):
        model = FakeModel()
        model.license_key = "LIC-key-1234"
        text = "Seat of lic_KEY 1234 / HW / SIG:nature is blocked"
        response = {**REFUSAL, "error": text.replace("HW", TEST_HWID.lower())}
        with self.assertLogs(LOGGER_NAME, "WARNING") as logs:
            self.execute(model, (False, response))
        (line,) = logs.output
        self.assertIn("Seat of [hidden] / [hidden] / [hidden] is blocked", line)

    def test_without_a_key_or_a_hardware_id_the_server_is_not_asked(self):
        for key in (None, "", "  "):
            with self.subTest(key=key):
                model = FakeModel()
                model.license_key = key
                result = self.execute(model, (True, dict(SIGNED_SUCCESS)))
                self.assertIs(result.success, False)
                self.assertEqual(
                    result.operation_status, LicenseOperationStatus.NO_LICENSE
                )
                self.assertIsNone(result.license_status)
                self.assertEqual(
                    result.message,
                    VALIDATE_LICENSE_USE_CASE_MESSAGE_NO_LICENSE_KEY_PROVIDED,
                )
                self.assertEqual(self.client.calls, [])
        for hwid in (None, "", "not-canonical"):
            with self.subTest(hwid=hwid):
                model = FakeModel()
                model.hwid = hwid
                result = self.execute(model, (True, dict(SIGNED_SUCCESS)))
                self.assert_failed(
                    result,
                    VALIDATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
                )
                self.assertEqual(self.client.calls, [])


if __name__ == "__main__":
    unittest.main()
