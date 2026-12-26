import logging
import unittest

from ost_visualizer.application.dtos.license_dto import LicenseOperationStatus
from ost_visualizer.application.use_cases.license.deactivate_license_use_case import (
    DeactivateLicenseUseCase,
)
from ost_visualizer.application.use_cases.license.utils.license_use_case import (
    ERROR_CONTRACT,
    ERROR_LICENSE_EXPIRED,
)
from ost_visualizer.config.license_config import MAX_LICENSE_KEY_LENGTH
from ost_visualizer.domain.entities.license import LicenseStatus
from ost_visualizer.domain.services.hardware_identity import (
    HWID_VERSION,
)
from ost_visualizer.shared.texts import (
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_STORED_LICENSE_DATA_IS_INVALID_PLEASE,
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_RELEASED_BUT_THE_LICENSE_FILE,
)

TEST_HWID = "v1:" + "A" * 64
QUIET_LOGGER = logging.getLogger("test.deactivate_license")
QUIET_LOGGER.addHandler(logging.NullHandler())
QUIET_LOGGER.propagate = False


class FakeModel:
    def __init__(self):
        self.license_key = "LIC-test-key"
        self.hwid = TEST_HWID
        self.computer_hwid = TEST_HWID
        self.hwid_version = HWID_VERSION
        self.expiry_date = None
        self.offline_grace_hours = 72
        self.clear_calls = 0
        self.file_removed = True
        self.valid = False
        self.hwid_error = None
        self.refused_keys = []
        self.license_version = 3
        self.signature = "signature"

    def end_offline_grace(self, license_key):
        self.refused_keys.append(license_key)

    def has_license(self):
        return bool(self.license_key)

    def can_use_offline_grace(self):
        return False

    def clear_if_invalid(self):
        return False

    def ensure_hwid(self):
        if self.hwid_error is not None:
            raise self.hwid_error
        return self.computer_hwid

    def require_canonical_hwid(self):
        if self.hwid_error is not None:
            raise self.hwid_error
        return self.hwid

    def has_valid_license(self):
        return self.valid

    def clear(self):
        self.clear_calls += 1
        self.license_key = None
        self.valid = False
        return self.file_removed


class FakeApiClient:
    def __init__(self, deactivate_response):
        self.deactivate_response = deactivate_response
        self.deactivate_calls = []

    def deactivate(self, license_key, hwid):
        self.deactivate_calls.append((license_key, hwid))
        return self.deactivate_response


class LicenseActivationContractTests(unittest.TestCase):
    def _use_case(self, model, deactivate_response):
        api_client = FakeApiClient(deactivate_response)
        use_case = DeactivateLicenseUseCase(
            model=model,
            api_client=api_client,
            logger=QUIET_LOGGER,
        )
        return use_case, api_client

    def test_deactivate_clears_cache_on_already_inactive_success(self):
        model = FakeModel()
        use_case, api_client = self._use_case(
            model,
            (
                True,
                {
                    "success": True,
                    "message": "Device activation is already inactive.",
                },
            ),
        )
        result = use_case.execute()
        self.assertTrue(result.success)
        self.assertEqual(result.operation_status, LicenseOperationStatus.SUCCESS)
        self.assertEqual(result.message, "Device activation is already inactive.")
        self.assertEqual(model.clear_calls, 1)
        self.assertIsNone(model.license_key)
        self.assertIs(result.license_file_kept, False)
        self.assertEqual(result.license_status, LicenseStatus.NO_LICENSE)
        self.assertEqual(result.license_version, 3)
        self.assertEqual(api_client.deactivate_calls, [("LIC-test-key", TEST_HWID)])

    def test_a_refused_deactivation_is_logged_without_private_values(self):
        use_case, _api_client = self._use_case(
            FakeModel(),
            (
                False,
                {
                    "success": False,
                    "error": f"LIC-TEST-KEY on {TEST_HWID} (signature) has expired",
                    "error_name": ERROR_LICENSE_EXPIRED,
                    "error_code": ERROR_CONTRACT[ERROR_LICENSE_EXPIRED],
                },
            ),
        )
        with self.assertLogs(QUIET_LOGGER, "WARNING") as logs:
            use_case.execute()
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    "License deactivation failed: [hidden] on [hidden] ([hidden]) "
                    "has expired (code: 1002)"
                )
            ],
        )

    def test_a_deactivation_without_an_answer_is_logged_as_a_network_error(self):
        use_case, _api_client = self._use_case(FakeModel(), (False, None))
        with self.assertLogs(QUIET_LOGGER, "ERROR") as logs:
            use_case.execute()
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["License deactivation failed due to network error"],
        )

    def test_a_license_file_that_stays_is_part_of_the_successful_answer(self):
        model = FakeModel()
        model.file_removed = False
        use_case, _api_client = self._use_case(
            model, (True, {"success": True, "message": "Done."})
        )
        result = use_case.execute()
        self.assertTrue(result.success)
        self.assertIs(result.license_file_kept, True)
        self.assertEqual(result.license_status, LicenseStatus.NO_LICENSE)
        self.assertEqual(
            result.message,
            DEACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_RELEASED_BUT_THE_LICENSE_FILE,
        )

    def test_deactivate_failure_responses_keep_cached_license(self):
        responses = {
            "server_failure": (
                False,
                {
                    "success": False,
                    "error": "License expired",
                    "error_name": ERROR_LICENSE_EXPIRED,
                    "error_code": ERROR_CONTRACT[ERROR_LICENSE_EXPIRED],
                },
            ),
            "network_error": (False, None),
            "unmarked_success": (True, {"message": "done"}),
            "failed_request_with_a_success_body": (
                False,
                {"success": True, "message": "Done."},
            ),
        }
        for label, response in responses.items():
            with self.subTest(label=label):
                model = FakeModel()
                use_case, _api_client = self._use_case(model, response)
                result = use_case.execute()
                self.assertFalse(result.success)
                self.assertEqual(model.clear_calls, 0)
                self.assertEqual(model.license_key, "LIC-test-key")
                self.assertEqual(
                    model.refused_keys,
                    ["LIC-test-key"] if label == "server_failure" else [],
                )
        model = FakeModel()
        use_case, _api_client = self._use_case(model, responses["server_failure"])
        result = use_case.execute()
        self.assertEqual(result.operation_status, LicenseOperationStatus.EXPIRED)
        self.assertEqual(result.error_code, ERROR_CONTRACT[ERROR_LICENSE_EXPIRED])
        self.assertIn("cannot be deactivated", result.message)
        model = FakeModel()
        use_case, _api_client = self._use_case(model, responses["network_error"])
        result = use_case.execute()
        self.assertEqual(result.operation_status, LicenseOperationStatus.NETWORK_ERROR)

    def test_a_refusal_inside_a_successful_reply_keeps_the_license(self):
        model = FakeModel()
        use_case, api_client = self._use_case(
            model,
            (
                True,
                {
                    "success": False,
                    "error": "License expired",
                    "error_name": "LICENSE_EXPIRED",
                    "error_code": 1002,
                },
            ),
        )
        result = use_case.execute()
        self.assertIs(result.success, False)
        self.assertEqual(result.operation_status, LicenseOperationStatus.EXPIRED)
        self.assertEqual(result.license_status, LicenseStatus.INVALID)
        self.assertEqual(
            result.message,
            "This license has expired and cannot be deactivated. "
            "Please contact support for assistance.",
        )
        self.assertEqual(result.error_code, 1002)
        self.assertEqual(model.refused_keys, ["LIC-test-key"])
        self.assertEqual(model.clear_calls, 0)
        self.assertEqual(model.license_key, "LIC-test-key")
        self.assertEqual(api_client.deactivate_calls, [("LIC-test-key", TEST_HWID)])

    def test_a_refusal_without_an_error_text_is_reported_like_any_other(self):
        model = FakeModel()
        use_case, _api_client = self._use_case(
            model,
            (
                False,
                {
                    "success": False,
                    "error_name": "LICENSE_REVOKED",
                    "error_code": 1003,
                },
            ),
        )
        result = use_case.execute()
        self.assertEqual(result.operation_status, LicenseOperationStatus.REVOKED)
        self.assertEqual(model.refused_keys, ["LIC-test-key"])

    def test_a_cached_license_without_a_hardware_id_sends_the_one_of_this_computer(
        self,
    ):
        model = FakeModel()
        model.hwid = None
        model.computer_hwid = "v1:" + "B" * 64
        use_case, api_client = self._use_case(
            model, (True, {"success": True, "message": "Done."})
        )
        self.assertIs(use_case.execute().success, True)
        self.assertEqual(
            api_client.deactivate_calls, [("LIC-test-key", "v1:" + "B" * 64)]
        )
        model = FakeModel()
        model.computer_hwid = "v1:" + "B" * 64
        use_case, api_client = self._use_case(
            model, (True, {"success": True, "message": "Done."})
        )
        self.assertIs(use_case.execute().success, True)
        self.assertEqual(api_client.deactivate_calls, [("LIC-test-key", TEST_HWID)])

    def test_an_unusable_stored_key_is_never_sent_to_the_server(self):
        for license_key in ("K" * (MAX_LICENSE_KEY_LENGTH + 1), "   "):
            with self.subTest(length=len(license_key)):
                model = FakeModel()
                model.license_key = license_key
                use_case, api_client = self._use_case(
                    model, (True, {"success": True, "message": "Done."})
                )
                result = use_case.execute()
                self.assertFalse(result.success)
                self.assertEqual(result.operation_status, LicenseOperationStatus.FAILED)
                self.assertEqual(
                    result.message,
                    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_STORED_LICENSE_DATA_IS_INVALID_PLEASE,
                )
                self.assertEqual(api_client.deactivate_calls, [])
                self.assertEqual(model.clear_calls, 0)

    def test_deactivate_without_license_or_with_unusable_cache_skips_server(self):
        model = FakeModel()
        model.license_key = None
        use_case, api_client = self._use_case(model, (True, {"success": True}))
        result = use_case.execute()
        self.assertTrue(result.success)
        self.assertEqual(result.operation_status, LicenseOperationStatus.NO_LICENSE)
        self.assertEqual(result.license_status, LicenseStatus.NO_LICENSE)
        self.assertEqual(result.message, "No active license to deactivate.")
        self.assertEqual(api_client.deactivate_calls, [])
        self.assertEqual(model.clear_calls, 0)
        model = FakeModel()
        model.hwid = "not-a-canonical-hwid"
        use_case, api_client = self._use_case(model, (True, {"success": True}))
        result = use_case.execute()
        self.assertFalse(result.success)
        self.assertEqual(result.operation_status, LicenseOperationStatus.FAILED)
        self.assertEqual(result.license_status, LicenseStatus.INVALID)
        self.assertEqual(api_client.deactivate_calls, [])
        self.assertEqual(model.clear_calls, 0)
