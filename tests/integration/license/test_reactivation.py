import io
import json
import logging
import stat
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ost_visualizer.application.dtos.license_activation_identity_dto import (
    LICENSE_ACTIVATION_IDENTITY_VERSION,
    LicenseActivationIdentityDto,
    WindowsJoinType,
)
from ost_visualizer.application.dtos.license_dto import (
    LicenseOperationResultDto,
    LicenseOperationStatus,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.orchestrators.license_event_publisher import (
    LicenseEventPublisher,
)
from ost_visualizer.application.orchestrators.license_orchestrator import (
    LicenseOrchestrator,
)
from ost_visualizer.application.use_cases.license.activate_license_use_case import (
    ActivateLicenseUseCase,
)
from ost_visualizer.application.use_cases.license.deactivate_license_use_case import (
    DeactivateLicenseUseCase,
)
from ost_visualizer.application.use_cases.license.utils.license_use_case import (
    ERROR_CONTRACT,
    ERROR_DEVICE_ACTIVATION_INACTIVE,
    ERROR_INVALID_HWID,
    ERROR_MAX_ACTIVATIONS_REACHED,
)
from ost_visualizer.application.use_cases.license.validate_license_use_case import (
    ValidateLicenseUseCase,
)
from ost_visualizer.domain.aggregates.license_aggregate import LicenseAggregate
from ost_visualizer.domain.entities.license import License, LicenseStatus
from ost_visualizer.domain.services.hardware_identity import (
    HWID_VERSION,
)
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.external.license_api_client import LicenseApiClient
from ost_visualizer.infrastructure.persistence.repositories.json_license_repository import (
    JsonLicenseRepository,
)
from ost_visualizer.shared.texts import (
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_RELEASED_BUT_THE_LICENSE_FILE,
)

TEST_HWID = "v1:" + "A" * 64


class FakeModel:
    def __init__(self):
        self.license_key = "LIC-test-key"
        self.hwid = TEST_HWID
        self.hwid_version = HWID_VERSION
        self.expiry_date = None
        self.offline_grace_hours = 72
        self.clear_calls = 0
        self.valid = False
        self.hwid_error = None
        self.refused_keys = []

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
        return self.hwid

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


class FakeUseCase:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def execute(self, license_key=None):
        self.calls.append(license_key)
        return self.result


class FakeScheduler:
    def __init__(self):
        self.task = None
        self.running = False

    def is_running(self):
        return self.running

    def set_task(self, task):
        self.task = task

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def clear_task(self):
        self.task = None


class FakeEventPublisher:
    def __init__(self):
        self.activated_calls = 0
        self.invalidated = []
        self.lost_calls = 0

    def publish_activated(self):
        self.activated_calls += 1

    def publish_invalidated(self, message, status=None):
        self.invalidated.append((message, status))
        return True

    def publish_license_lost(self):
        self.lost_calls += 1


class ImmediateThreadManager:
    def spawn_with_bridge(
        self,
        operation,
        callback_bridge,
        on_main_thread,
        error_prefix,
        failure_message=None,
        on_undelivered=None,
    ):
        on_main_thread(*operation())

    def cleanup(self):
        pass


class _WireRecorder:
    """Stands in for urllib.request.OpenerDirector.open, through which every
    urllib request is sent: the only network boundary.
    Every request is recorded as (method, url, decoded JSON body); the answer is
    an HTTP 4xx response carrying the supplied JSON body, like the real server.
    """

    def __init__(self, status, body):
        self.requests = []
        self._status = status
        self._body = body

    def __call__(self, request, data=None, timeout=None):
        self.requests.append(
            (request.get_method(), request.full_url, json.loads(request.data))
        )
        raise urllib.error.HTTPError(
            request.full_url,
            self._status,
            "rejected",
            {},
            io.BytesIO(json.dumps(self._body).encode("utf-8")),
        )


_ACTIVATION_IDENTITY = LicenseActivationIdentityDto(
    version=LICENSE_ACTIVATION_IDENTITY_VERSION,
    windows_account=r"EXAMPLE\Estimator",
    computer_name="ESTIMATOR-PC",
    join_type=WindowsJoinType.DOMAIN,
    join_name="EXAMPLE",
)


class LicenseActivationContractTests(unittest.TestCase):
    def test_startup_reactivation_uses_required_activation_identity_payload(self):
        validate = FakeUseCase(
            self._result(
                False,
                LicenseOperationStatus.DEVICE_ACTIVATION_INACTIVE,
                LicenseStatus.INVALID,
                "inactive",
                ERROR_CONTRACT[ERROR_DEVICE_ACTIVATION_INACTIVE],
            )
        )
        client = LicenseApiClient(
            activation_identity_provider=SimpleNamespace(
                get_identity=lambda: _ACTIVATION_IDENTITY
            ),
            base_url="https://license.invalid/api",
        )
        wire = _WireRecorder(
            403,
            {
                "success": False,
                "error": "Maximum activations reached",
                "error_name": ERROR_MAX_ACTIVATIONS_REACHED,
                "error_code": ERROR_CONTRACT[ERROR_MAX_ACTIVATIONS_REACHED],
            },
        )
        model = FakeModel()
        activate = ActivateLicenseUseCase(model, client)
        publisher = FakeEventPublisher()
        orchestrator = self._build_orchestrator(
            validate,
            activate,
            publisher,
            model=model,
        )
        with patch.object(urllib.request.OpenerDirector, "open", wire):
            orchestrator.initialize()
        # Exactly one POST (a 4xx is not retried), carrying the versioned
        # activation_identity next to the canonical HWID.
        self.assertEqual(
            wire.requests,
            [
                (
                    "POST",
                    "https://license.invalid/api/activate",
                    {
                        "license_key": "LIC-test-key",
                        "hwid": TEST_HWID,
                        "activation_identity": {
                            "version": "v1",
                            "windows_account": r"EXAMPLE\Estimator",
                            "computer_name": "ESTIMATOR-PC",
                            "join_type": "domain",
                            "join_name": "EXAMPLE",
                        },
                    },
                )
            ],
        )
        # The single reactivation attempt is final: the activation-limit answer
        # is published as an invalidation instead of looping back to validate.
        self.assertEqual(validate.calls, [None])
        self.assertEqual(
            publisher.invalidated,
            [
                (
                    (
                        "License activation limit reached. This license is active on "
                        "the maximum number of devices."
                    ),
                    LicenseStatus.INVALID,
                )
            ],
        )
        self.assertEqual(publisher.activated_calls, 0)
        self.assertEqual(
            orchestrator.get_license_info().status, LicenseStatus.INVALID.value
        )

    def test_startup_validation_failure_without_inactive_device_does_not_reactivate(
        self,
    ):
        # Negative control for the reactivation test: only the dedicated
        # DEVICE_ACTIVATION_INACTIVE status triggers an activation request.
        validate = FakeUseCase(
            self._result(
                False,
                LicenseOperationStatus.FAILED,
                LicenseStatus.INVALID,
                "rejected",
                ERROR_CONTRACT[ERROR_INVALID_HWID],
            )
        )
        client = LicenseApiClient(
            activation_identity_provider=SimpleNamespace(
                get_identity=lambda: _ACTIVATION_IDENTITY
            ),
            base_url="https://license.invalid/api",
        )
        wire = _WireRecorder(403, {})
        model = FakeModel()
        publisher = FakeEventPublisher()
        orchestrator = self._build_orchestrator(
            validate,
            ActivateLicenseUseCase(model, client),
            publisher,
            model=model,
        )
        with patch.object(urllib.request.OpenerDirector, "open", wire):
            orchestrator.initialize()
        self.assertEqual(wire.requests, [])
        self.assertEqual(validate.calls, [None])
        self.assertEqual(publisher.invalidated, [("rejected", LicenseStatus.INVALID)])

    def _build_orchestrator(
        self,
        validate,
        activate,
        publisher,
        callback_bridge=None,
        model=None,
        deactivate=None,
    ):
        model = model or FakeModel()
        return LicenseOrchestrator(
            license_model=model,
            validate_use_case=validate,
            activate_use_case=activate,
            deactivate_use_case=deactivate
            or FakeUseCase(
                LicenseOperationResultDto(
                    success=True,
                    operation_status=LicenseOperationStatus.SUCCESS,
                    license_status=LicenseStatus.NO_LICENSE,
                    message="deactivated",
                )
            ),
            scheduler=FakeScheduler(),
            event_publisher=publisher,
            thread_manager=ImmediateThreadManager(),
            callback_bridge=callback_bridge or object(),
            logger=logging.getLogger("test"),
        )

    def deactivate(self, *, read_only):
        """Deactivate with a real license file; returns what the user is told."""
        license_key = "LIC-never-logged"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "license_cache.json"
        repository = JsonLicenseRepository(path, logging.getLogger("test"))
        expiry = datetime.now(UTC) + timedelta(days=30)
        repository.save(
            License(
                license_key=license_key,
                expiry_date=expiry,
                signature="signed",
                hwid=TEST_HWID,
                hwid_version=HWID_VERSION,
                last_validated=datetime.now(UTC),
                signed_expiry_date=expiry.isoformat(),
            )
        )
        if read_only:
            path.chmod(stat.S_IREAD)
            self.addCleanup(path.chmod, stat.S_IWRITE)
        logger = logging.getLogger("test")
        model = LicenseAggregate(repository, lambda: TEST_HWID, logger=logger)
        server = SimpleNamespace(
            deactivate=lambda _key, _hwid: (True, {"success": True, "message": "ok"})
        )
        events = []
        bus = EventBus()
        bus.subscribe(
            AppEvents.LICENSE_STATUS_CHANGED,
            lambda has_license: events.append(("license", has_license)),
        )
        bus.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message, **_options: events.append(("notice", message)),
        )
        orchestrator = self._build_orchestrator(
            FakeUseCase(None),
            FakeUseCase(None),
            LicenseEventPublisher(bus, logger),
            model=model,
            deactivate=DeactivateLicenseUseCase(model, server, logger),
        )
        with self.assertLogs("test", level="DEBUG") as logs:
            logger.debug("start")
            orchestrator.deactivate_license_async(
                lambda success, _message: events.append(("answer", success))
            )
        self.assertFalse(orchestrator.has_valid_license())
        self.assertNotIn(license_key, "\n".join(logs.output))
        self.assertEqual(path.exists(), read_only)
        return events

    def test_a_license_file_that_cannot_be_removed_is_told_after_the_release(self):
        self.assertEqual(
            self.deactivate(read_only=True),
            [
                ("license", False),
                ("answer", True),
                (
                    "notice",
                    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_RELEASED_BUT_THE_LICENSE_FILE,
                ),
            ],
        )

    def test_a_removed_license_file_needs_no_notice(self):
        self.assertEqual(
            self.deactivate(read_only=False), [("license", False), ("answer", True)]
        )

    @staticmethod
    def _result(success, operation_status, license_status, message, error_code=None):
        return LicenseOperationResultDto(
            success=success,
            operation_status=operation_status,
            license_status=license_status,
            message=message,
            error_code=error_code,
        )


class ReadOnlyLicenseFileTests(unittest.TestCase):
    """A restart is a new repository and a new aggregate on the same folder."""

    KEY = "LIC-never-written-elsewhere"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "license_cache.json"
        self.expiry = (datetime.now(UTC) + timedelta(days=30)).isoformat()
        self.server = SimpleNamespace(
            validate=lambda _key, _hwid: (False, None),
            activate=lambda _key, _hwid: (False, None),
            deactivate=lambda _key, _hwid: (True, {"success": True, "message": "ok"}),
        )
        self.confirm(self.KEY)
        self.path.chmod(stat.S_IREAD)
        self.addCleanup(self.make_writable)

    def make_writable(self):
        if self.path.exists():
            self.path.chmod(stat.S_IWRITE)

    def restart(self):
        return LicenseAggregate(
            JsonLicenseRepository(self.path, logging.getLogger("test")),
            lambda: TEST_HWID,
            signature_verifier=SimpleNamespace(
                verify_license_payload=lambda _payload, signature: signature == "signed"
            ),
            logger=logging.getLogger("test"),
        )

    def confirm(self, key, operation="validate"):
        """The server accepts the key; returns whether the license was stored."""
        answer = {"valid": True, "success": True, "signature": "signed"}
        answer["expiry_date"] = self.expiry
        setattr(self.server, operation, lambda _key, _hwid: (True, answer))
        model = self.restart()
        model.ensure_hwid()
        use_case = {
            "validate": ValidateLicenseUseCase,
            "activate": ActivateLicenseUseCase,
        }[operation]
        return use_case(model, self.server, logging.getLogger("test")).execute(key)

    def refuse(self, key=None):
        refusal = {
            "valid": False,
            "error": "Refused",
            "error_name": ERROR_INVALID_HWID,
            "error_code": ERROR_CONTRACT[ERROR_INVALID_HWID],
        }
        self.server.validate = lambda _key, _hwid: (False, refusal)
        with self.assertLogs("test", level="DEBUG") as logs:
            result = ValidateLicenseUseCase(
                self.restart(), self.server, logging.getLogger("test")
            ).execute(key)
        self.assertFalse(result.success)
        self.assertIsNotNone(result.error_code)
        self.assertNotIn(self.KEY, "\n".join(logs.output))

    def test_a_refusal_ends_the_grace_after_a_restart_too(self):
        before = self.path.read_bytes()
        self.assertTrue(self.restart().can_use_offline_grace())
        self.refuse()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.restart().can_use_offline_grace())
        self.assertFalse(self.restart().can_use_offline_grace())
        for other in self.folder.iterdir():
            if other != self.path:
                self.assertNotIn(self.KEY, other.read_text(encoding="utf-8"))

    def test_a_server_that_cannot_be_reached_keeps_the_grace(self):
        self.server.validate = lambda _key, _hwid: (False, None)
        result = ValidateLicenseUseCase(
            self.restart(), self.server, logging.getLogger("test")
        ).execute()
        self.assertFalse(result.success)
        self.assertTrue(self.restart().can_use_offline_grace())

    def test_a_refusal_of_another_key_keeps_the_grace(self):
        self.refuse("LIC-another-license")
        self.assertTrue(self.restart().can_use_offline_grace())

    def test_a_later_confirmation_or_activation_brings_the_grace_back(self):
        for operation, key in (
            ("validate", self.KEY),
            ("activate", self.KEY),
            ("activate", "LIC-another-license"),
        ):
            with self.subTest(operation=operation, key=key):
                self.path.chmod(stat.S_IREAD)
                self.refuse()
                self.assertFalse(self.restart().can_use_offline_grace())
                self.path.chmod(stat.S_IWRITE)
                self.assertFalse(self.restart().can_use_offline_grace())
                self.assertTrue(self.confirm(key, operation).success)
                self.assertTrue(self.restart().can_use_offline_grace())
                self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_a_confirmation_that_cannot_be_stored_leaves_the_grace_ended(self):
        self.refuse()
        self.assertFalse(self.confirm(self.KEY).success)
        self.assertFalse(self.restart().can_use_offline_grace())

    def test_a_failed_activation_does_not_refuse_a_license_the_server_accepts(self):
        with patch.object(Path, "read_bytes", side_effect=PermissionError("in use")):
            model = self.restart()
        self.assertFalse(model.has_license())
        with self.assertRaises(OSError):
            model.update(
                self.KEY,
                datetime.fromisoformat(self.expiry),
                "signed",
                TEST_HWID,
                "v1",
                self.expiry,
            )
        self.assertTrue(self.restart().can_use_offline_grace())

    def test_clearing_without_a_readable_license_leaves_the_kept_file_alone(self):
        before = self.path.read_bytes()
        with patch.object(Path, "read_bytes", side_effect=PermissionError("in use")):
            model = self.restart()
        self.assertFalse(model.clear())
        self.assertEqual(
            [(path, path.read_bytes()) for path in self.folder.iterdir()],
            [(self.path, before)],
        )

    def test_a_kept_license_of_another_machine_has_no_grace_on_it_either(self):
        model = self.restart()
        model.hwid_provider = lambda: "v1:" + "F" * 64
        self.assertTrue(model.clear_if_invalid())
        self.assertTrue(self.path.exists())
        self.assertFalse(self.restart().can_use_offline_grace())

    def test_a_released_license_has_no_grace_after_a_restart(self):
        model = self.restart()
        result = DeactivateLicenseUseCase(
            model, self.server, logging.getLogger("test")
        ).execute()
        self.assertTrue(result.success)
        self.assertTrue(result.license_file_kept)
        self.assertTrue(self.path.exists())
        self.assertFalse(self.restart().can_use_offline_grace())
