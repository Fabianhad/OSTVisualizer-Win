import io
import json
import logging
import stat
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from base64 import b64encode
from contextlib import ExitStack, nullcontext
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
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
from ost_visualizer.infrastructure.security.license_signature_verifier import (
    LicenseSignatureVerifier,
)
from ost_visualizer.shared.texts import (
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_RELEASED_BUT_THE_LICENSE_FILE,
    LICENSE_ORCHESTRATOR_MESSAGE_THE_LICENSE_COULD_NOT_BE_STORED,
)

TEST_HWID = "v1:" + "A" * 64


def _file_in_use() -> PermissionError:
    return PermissionError("in use")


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
        self.license_version = 0
        self.signature = "signed"

    def end_offline_grace(self, license_key):
        self.refused_keys.append(license_key)

    def answer_to(self, license_version):
        return nullcontext(license_version == self.license_version)

    def has_license(self):
        return bool(self.license_key)

    def can_use_offline_grace(self):
        return False

    def clear_if_invalid(self):
        return False

    def load_unread_license(self):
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
    def test_an_activation_sends_the_required_activation_identity_payload(self):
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
            FakeUseCase(None),
            activate,
            publisher,
            model=model,
        )
        answers = []
        with patch.object(urllib.request.OpenerDirector, "open", wire):
            orchestrator.activate_license_async(
                "LIC-test-key", lambda *answer: answers.append(answer)
            )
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
        self.assertEqual(
            answers,
            [
                (
                    False,
                    (
                        "License activation limit reached. This license is active on "
                        "the maximum number of devices."
                    ),
                )
            ],
        )
        self.assertEqual(publisher.activated_calls, 0)

    def test_a_refused_startup_check_never_sends_an_activation(self):
        for error_name in ERROR_CONTRACT:
            with self.subTest(error_name=error_name):
                client = LicenseApiClient(
                    activation_identity_provider=SimpleNamespace(
                        get_identity=lambda: _ACTIVATION_IDENTITY
                    ),
                    base_url="https://license.invalid/api",
                )
                wire = _WireRecorder(
                    403,
                    {
                        "valid": False,
                        "success": False,
                        "error_name": error_name,
                        "error_code": ERROR_CONTRACT[error_name],
                    },
                )
                model = FakeModel()
                publisher = FakeEventPublisher()
                orchestrator = self._build_orchestrator(
                    ValidateLicenseUseCase(model, client),
                    ActivateLicenseUseCase(model, client),
                    publisher,
                    callback_bridge=SimpleNamespace(
                        dispatch=lambda callback, payload: callback(payload)
                    ),
                    model=model,
                )
                with patch.object(urllib.request.OpenerDirector, "open", wire):
                    orchestrator.initialize()
                    orchestrator._scheduler.task()
                self.assertEqual(
                    [url for _method, url, _body in wire.requests],
                    ["https://license.invalid/api/validate"] * 2,
                )
                self.assertFalse(orchestrator.has_valid_license())
                self.assertEqual(publisher.activated_calls, 0)
                self.assertEqual(len(publisher.invalidated), 2)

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
    REFUSAL = MappingProxyType(
        {
            "valid": False,
            "error": "Refused",
            "error_name": ERROR_INVALID_HWID,
            "error_code": ERROR_CONTRACT[ERROR_INVALID_HWID],
        }
    )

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

    def age_the_stored_check(self, age):
        self.make_writable()
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        stored["last_validated"] = (datetime.now(UTC) - age).isoformat()
        self.path.write_text(json.dumps(stored), encoding="utf-8")
        self.path.chmod(stat.S_IREAD)

    def restart(self):
        return LicenseAggregate(
            JsonLicenseRepository(self.path, logging.getLogger("test")),
            lambda: TEST_HWID,
            signature_verifier=SimpleNamespace(
                verify_license_payload=lambda _payload, signature: signature == "signed"
            ),
            logger=logging.getLogger("test"),
        )

    def confirm(self, key, operation="validate", model=None):
        """The server accepts the key."""
        answer = {"valid": True, "success": True, "signature": "signed"}
        answer["expiry_date"] = self.expiry
        setattr(self.server, operation, lambda _key, _hwid: (True, answer))
        model = model or self.restart()
        model.ensure_hwid()
        use_case = {
            "validate": ValidateLicenseUseCase,
            "activate": ActivateLicenseUseCase,
        }[operation]
        return use_case(model, self.server, logging.getLogger("test")).execute(key)

    def refuse(self, key=None, model=None):
        self.server.validate = lambda _key, _hwid: (False, self.REFUSAL)
        with self.assertLogs("test", level="DEBUG") as logs:
            result = ValidateLicenseUseCase(
                model or self.restart(), self.server, logging.getLogger("test")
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

    def test_a_confirmation_cancels_a_refusal_although_it_cannot_be_stored(self):
        for operation in ("validate", "activate"):
            for refused_in_the_file in (False, True):
                with self.subTest(operation=operation, in_file=refused_in_the_file):
                    if refused_in_the_file:
                        self.make_writable()
                    self.refuse()
                    self.path.chmod(stat.S_IREAD)
                    before = self.path.read_bytes()
                    self.assertFalse(self.restart().can_use_offline_grace())
                    model = self.restart()
                    result = self.confirm(self.KEY, operation, model)
                    self.assertTrue(result.success)
                    self.assertFalse(result.license_stored)
                    self.assertEqual(self.path.read_bytes(), before)
                    self.assertTrue(model.can_use_offline_grace())
                    self.assertTrue(self.restart().can_use_offline_grace())
                    self.refuse()
                    self.assertFalse(self.restart().can_use_offline_grace())
                    self.make_writable()
                    self.assertTrue(self.confirm(self.KEY).success)

    def test_an_unstored_confirmation_never_extends_the_offline_period(self):
        for age, offline in (
            (timedelta(hours=71), True),
            (timedelta(hours=73), False),
        ):
            for refused in (False, True):
                with self.subTest(age=age, refused=refused):
                    self.age_the_stored_check(age)
                    if refused:
                        self.refuse()
                    model = self.restart()
                    stored_check = model.last_validated
                    self.assertTrue(self.confirm(self.KEY, model=model).success)
                    self.assertTrue(model.has_valid_license())
                    self.assertEqual(model.last_validated, stored_check)
                    self.assertIs(model.can_use_offline_grace(), offline)
                    self.assertIs(self.restart().can_use_offline_grace(), offline)

    def test_a_refusal_stays_when_its_record_cannot_be_updated(self):
        self.refuse()
        record = self.folder / "license_refusal.json"
        fingerprint = json.loads(record.read_text(encoding="utf-8")).popitem()[1]
        record.chmod(stat.S_IREAD)
        self.addCleanup(lambda: record.exists() and record.chmod(stat.S_IWRITE))
        model = self.restart()
        with self.assertLogs("test", level="WARNING") as logs:
            result = self.confirm(self.KEY, model=model)
        self.assertTrue(result.success)
        self.assertTrue(model.has_valid_license())
        self.assertFalse(model.can_use_offline_grace())
        self.assertFalse(self.restart().can_use_offline_grace())
        log = "\n".join(logs.output)
        self.assertIn("Unable to cancel the license refusal: ", log)
        self.assertIn(record.name, log)
        for secret in (self.KEY, TEST_HWID, fingerprint, "signed"):
            self.assertNotIn(secret, log)

    def test_a_refusal_after_an_unstored_renewal_holds_after_a_restart(self):
        self.expiry = (datetime.now(UTC) + timedelta(days=395)).isoformat()
        model = self.restart()
        self.assertTrue(self.confirm(self.KEY, model=model).success)
        self.assertEqual(model.expiry_date.isoformat(), self.expiry)
        self.assertTrue(model.can_use_offline_grace())
        self.refuse(model=model)
        self.assertFalse(model.can_use_offline_grace())
        self.assertFalse(self.restart().can_use_offline_grace())

    def test_an_unstored_activation_of_another_key_lasts_until_the_restart(self):
        before = self.path.read_bytes()
        model = self.restart()
        result = self.confirm("LIC-another-license", "activate", model)
        self.assertTrue(result.success)
        self.assertFalse(result.license_stored)
        self.assertEqual(model.license_key, "LIC-another-license")
        self.assertTrue(model.has_valid_license())
        self.assertFalse(model.can_use_offline_grace())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.restart().license_key, self.KEY)
        self.assertTrue(self.restart().can_use_offline_grace())

    def test_refusals_beside_an_unstored_license_concern_only_their_own_key(self):
        model = self.restart()
        self.confirm("LIC-another-license", "activate", model)
        self.refuse("LIC-another-license", model)
        self.assertTrue(self.restart().can_use_offline_grace())
        self.refuse(self.KEY, model)
        self.assertFalse(self.restart().can_use_offline_grace())

    def check_with_changes_meanwhile(self, model, answer, *changes, key=KEY):
        """The server answers the check only after the changes were made."""

        def validate(_key, _hwid):
            for change in changes:
                change()
            return answer

        self.server.validate = validate
        return ValidateLicenseUseCase(
            model, self.server, logging.getLogger("test")
        ).execute(key)

    def test_a_refusal_of_the_stored_key_counts_although_another_one_is_in_use(self):
        model = self.restart()
        with self.assertLogs("test", level="DEBUG") as logs:
            self.check_with_changes_meanwhile(
                model,
                (False, self.REFUSAL),
                lambda: self.confirm("LIC-another-license", "activate", model),
            )
        self.assertNotIn(self.KEY, "\n".join(logs.output))
        self.assertTrue(model.has_valid_license())
        self.assertEqual(model.license_key, "LIC-another-license")
        restarted = self.restart()
        self.assertEqual(restarted.license_key, self.KEY)
        self.assertFalse(restarted.can_use_offline_grace())

    def test_an_old_refusal_does_not_count_after_the_stored_key_was_accepted_again(
        self,
    ):
        for keys in ((self.KEY,), (self.KEY, "LIC-another-license")):
            with self.subTest(keys=keys):
                model = self.restart()
                self.check_with_changes_meanwhile(
                    model,
                    (False, self.REFUSAL),
                    *(partial(self.confirm, key, "activate", model) for key in keys),
                )
                self.assertTrue(model.has_valid_license())
                self.assertTrue(self.restart().can_use_offline_grace())

    def test_only_a_clear_refusal_of_the_stored_key_counts_beside_another_one(self):
        self.assertTrue(self.confirm(self.KEY).success)
        accepted = self.server.validate(None, None)
        for answer in ((False, None), (True, {"message": "done"}), accepted):
            with self.subTest(answer=answer[0]):
                model = self.restart()
                self.check_with_changes_meanwhile(
                    model,
                    answer,
                    lambda model=model: self.confirm(
                        "LIC-another-license", "activate", model
                    ),
                )
                self.assertEqual(model.license_key, "LIC-another-license")
                self.assertTrue(self.restart().can_use_offline_grace())

    def test_a_late_refusal_of_an_unstored_key_leaves_the_stored_one_alone(self):
        model = self.restart()
        self.confirm("LIC-another-license", "activate", model)
        self.check_with_changes_meanwhile(
            model,
            (False, self.REFUSAL),
            lambda: self.confirm("LIC-third-license", "activate", model),
            key="LIC-another-license",
        )
        self.assertEqual(model.license_key, "LIC-third-license")
        self.assertTrue(self.restart().can_use_offline_grace())

    def test_an_old_answer_after_an_acceptance_and_its_end_is_dropped(self):
        self.make_writable()
        self.assertTrue(self.confirm(self.KEY).success)
        accepted = self.server.validate(None, None)
        for end in ("refused", "released"):
            with self.subTest(end=end):
                self.confirm(self.KEY)
                model = self.restart()
                self.check_with_changes_meanwhile(
                    model,
                    accepted,
                    lambda model=model: self.confirm(self.KEY, "activate", model),
                    lambda model=model, end=end: (
                        self.refuse(model=model) if end == "refused" else model.clear()
                    ),
                )
                self.assertFalse(model.can_use_offline_grace())
                self.assertFalse(self.restart().can_use_offline_grace())
                self.assertEqual(self.path.exists(), end == "refused")

    def test_releasing_an_unstored_license_leaves_the_stored_one_alone(self):
        model = self.restart()
        self.confirm("LIC-another-license", "activate", model)
        self.assertFalse(model.clear())
        self.assertFalse(model.has_license())
        self.assertTrue(self.restart().can_use_offline_grace())

    def test_releasing_a_renewed_unstored_license_marks_the_stored_file(self):
        self.expiry = (datetime.now(UTC) + timedelta(days=395)).isoformat()
        model = self.restart()
        self.confirm(self.KEY, model=model)
        self.assertFalse(model.clear())
        self.assertFalse(self.restart().can_use_offline_grace())

    def app(self, model, shown):
        logger = logging.getLogger("test")
        bus = EventBus()
        bus.subscribe(
            AppEvents.LICENSE_STATUS_CHANGED,
            lambda **status: shown.append(status["has_license"]),
        )
        bus.subscribe(
            AppEvents.STATUS_NOTICE, lambda message, **_options: shown.append(message)
        )
        return LicenseOrchestrator(
            license_model=model,
            validate_use_case=ValidateLicenseUseCase(model, self.server, logger),
            activate_use_case=ActivateLicenseUseCase(model, self.server, logger),
            deactivate_use_case=DeactivateLicenseUseCase(model, self.server, logger),
            scheduler=FakeScheduler(),
            event_publisher=LicenseEventPublisher(bus, logger),
            thread_manager=ImmediateThreadManager(),
            callback_bridge=SimpleNamespace(
                dispatch=lambda callback, payload: callback(payload)
            ),
            logger=logger,
        )

    def test_the_app_runs_for_the_session_with_one_quiet_notice(self):
        self.age_the_stored_check(timedelta(hours=80))
        shown = []
        orchestrator = self.app(self.restart(), shown)
        notice = LICENSE_ORCHESTRATOR_MESSAGE_THE_LICENSE_COULD_NOT_BE_STORED
        self.confirm(self.KEY, model=self.restart())
        with self.assertLogs("test", level="DEBUG") as logs:
            orchestrator.initialize()
            self.assertEqual(shown, [True, notice])
            self.assertTrue(orchestrator.has_valid_license())
            orchestrator._scheduler.task()
            self.assertEqual(shown, [True, notice, True])
            self.server.validate = lambda _key, _hwid: (False, None)
            orchestrator._scheduler.task()
            self.assertFalse(orchestrator.has_valid_license())
        self.assertNotIn(self.KEY, "\n".join(logs.output))
        self.assertFalse(self.restart().can_use_offline_grace())

    def test_an_accepted_license_survives_a_file_that_is_in_use_right_after(self):
        read_bytes = Path.read_bytes

        def in_use(path):
            if path == self.path:
                raise _file_in_use()
            return read_bytes(path)

        self.make_writable()
        for first in (True, False):
            with self.subTest(first_activation=first):
                if first:
                    self.path.unlink()
                model = self.restart()
                with patch.object(Path, "read_bytes", in_use):
                    result = self.confirm(self.KEY, "activate", model)
                self.assertTrue(result.success)
                self.assertTrue(model.has_valid_license())
                self.assertTrue(self.restart().can_use_offline_grace())
                with patch.object(Path, "read_bytes", in_use):
                    self.refuse(model=model)
                self.assertFalse(model.can_use_offline_grace())
                self.assertFalse(self.restart().can_use_offline_grace())

    def file_in_use(self):
        """Another program holds the license file; the waits take no time."""
        read_bytes = Path.read_bytes

        def in_use(path):
            if path == self.path:
                raise _file_in_use()
            return read_bytes(path)

        stack = ExitStack()
        stack.enter_context(patch.object(Path, "read_bytes", in_use))
        stack.enter_context(patch.object(time, "sleep"))
        return stack

    def start_while_the_file_is_in_use(self, shown):
        with self.file_in_use(), self.assertLogs("test", level="ERROR") as logs:
            model = self.restart()
            orchestrator = self.app(model, shown)
            orchestrator.initialize()
            orchestrator._scheduler.task()
        self.assertNotIn(self.KEY, "\n".join(logs.output))
        self.assertFalse(orchestrator.has_valid_license())
        self.assertEqual(shown, [False])
        shown.clear()
        return model, orchestrator

    def test_a_license_file_in_use_at_the_start_is_read_at_the_next_check(self):
        self.confirm(self.KEY)
        accepted = self.server.validate(None, None)
        for name, answer, age, active in (
            ("accepted", accepted, 80, True),
            ("not reached", (False, None), 71, True),
            ("not reached for too long", (False, None), 73, False),
            ("refused", (False, self.REFUSAL), 1, False),
        ):
            with self.subTest(name=name):
                self.make_writable()
                self.server.validate = lambda _key, _hwid, answer=accepted: answer
                self.confirm(self.KEY)
                self.age_the_stored_check(timedelta(hours=age))
                shown = []
                _model, orchestrator = self.start_while_the_file_is_in_use(shown)
                self.server.validate = lambda _key, _hwid, answer=answer: answer
                orchestrator._scheduler.task()
                self.assertEqual(shown[:1], [active])
                self.assertIs(orchestrator.has_valid_license(), active)

    def test_a_license_file_read_late_never_replaces_a_license_in_use(self):
        shown = []
        model, orchestrator = self.start_while_the_file_is_in_use(shown)
        self.confirm("LIC-another-license", "activate", model)
        self.server.validate = lambda _key, _hwid: (False, None)
        orchestrator._scheduler.task()
        self.assertEqual(model.license_key, "LIC-another-license")
        self.assertFalse(model.clear())
        orchestrator._scheduler.task()
        self.assertFalse(model.has_license())
        self.assertFalse(orchestrator.has_valid_license())

    def test_a_failed_activation_still_lets_the_license_file_be_read_later(self):
        model, orchestrator = self.start_while_the_file_is_in_use([])
        self.server.activate = lambda _key, _hwid: (False, self.REFUSAL)
        ActivateLicenseUseCase(model, self.server, logging.getLogger("test")).execute(
            "LIC-another-license"
        )
        orchestrator._scheduler.task()
        self.assertEqual(model.license_key, self.KEY)
        self.assertTrue(orchestrator.has_valid_license())

    def test_a_license_file_read_late_is_checked_like_one_read_at_the_start(self):
        self.make_writable()
        asked = []
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        stored["hwid"] = "v1:" + "B" * 64
        self.path.write_text(json.dumps(stored), encoding="utf-8")
        _model, orchestrator = self.start_while_the_file_is_in_use([])
        self.server.validate = lambda _key, _hwid: asked.append(_key) or (False, None)
        orchestrator._scheduler.task()
        self.assertEqual(asked, [])
        self.assertFalse(self.path.exists())
        self.assertFalse(orchestrator.has_valid_license())

    def test_a_check_beside_a_late_read_file_is_not_an_answer_to_it(self):
        model, _orchestrator = self.start_while_the_file_is_in_use([])
        before = model.license_version
        self.assertTrue(model.load_unread_license())
        with model.answer_to(before) as answer_counts:
            self.assertFalse(answer_counts)
        self.assertFalse(model.load_unread_license())

    def test_only_the_signed_expiry_date_counts(self):
        self.make_writable()
        past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        future = (datetime.now(UTC) + timedelta(days=3000)).isoformat()
        for signed, active in ((past, False), (self.expiry, True)):
            for unsigned in (past, future, "soon", None):
                with self.subTest(active=active, unsigned=unsigned):
                    stored = json.loads(self.path.read_text(encoding="utf-8"))
                    stored["signed_expiry_date"] = signed
                    stored["expiry_date"] = unsigned
                    self.path.write_text(json.dumps(stored), encoding="utf-8")
                    model = self.restart()
                    self.assertTrue(model.has_license())
                    self.assertEqual(model.expiry_date.isoformat(), signed)
                    self.assertIs(model.has_valid_license(), active)
                    self.assertIs(model.can_use_offline_grace(), active)

    def test_a_deeply_nested_license_file_starts_without_a_license(self):
        self.make_writable()
        self.path.write_bytes(b"[" * 100_000)
        with self.assertLogs("test", level="ERROR"):
            model = self.restart()
        self.assertFalse(model.has_license())
        self.assertFalse(self.path.exists())

    def test_a_failed_activation_does_not_refuse_a_license_the_server_accepts(self):
        with patch.object(Path, "read_bytes", side_effect=PermissionError("in use")):
            model = self.restart()
        self.assertFalse(model.has_license())
        model.update(
            self.KEY,
            datetime.fromisoformat(self.expiry),
            "signed",
            TEST_HWID,
            "v1",
            self.expiry,
        )
        self.assertTrue(model.has_valid_license())
        self.assertFalse(model.can_use_offline_grace())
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

    def test_an_unstored_license_beside_a_refused_one_keeps_that_refusal(self):
        self.refuse()
        model = self.restart()
        self.assertTrue(self.confirm("LIC-another-license", "activate", model).success)
        self.assertFalse(self.restart().can_use_offline_grace())
        self.assertFalse(model.clear())
        self.assertFalse(self.restart().can_use_offline_grace())

    def refuse_activation(self, model, key=KEY):
        self.server.activate = lambda _key, _hwid: (
            False,
            {**self.REFUSAL, "success": False},
        )
        result = ActivateLicenseUseCase(
            model, self.server, logging.getLogger("test")
        ).execute(key)
        self.assertIsNotNone(result.error_code)

    def assert_no_key_beside_the_license_file(self):
        for other in self.folder.iterdir():
            if other != self.path:
                self.assertNotIn("LIC-", other.read_text(encoding="utf-8"))

    def test_a_refusal_while_the_license_file_is_in_use_is_remembered(self):
        for read_again in (True, False):
            with self.subTest(read_again=read_again):
                model, orchestrator = self.start_while_the_file_is_in_use([])
                with self.file_in_use():
                    self.refuse_activation(model)
                    self.refuse_activation(model, "LIC-another-license")
                self.assert_no_key_beside_the_license_file()
                self.server.validate = lambda _key, _hwid: (False, None)
                if read_again:
                    orchestrator._scheduler.task()
                    self.assertEqual(model.license_key, self.KEY)
                    self.assertFalse(orchestrator.has_valid_license())
                self.assertFalse(self.restart().can_use_offline_grace())
                self.assertTrue(self.confirm(self.KEY).success)
                self.assertTrue(self.restart().can_use_offline_grace())

    def test_a_refusal_of_a_license_accepted_beside_an_unread_file_counts(self):
        for freed_before in (True, False):
            with self.subTest(freed_before=freed_before):
                self.assertTrue(self.confirm(self.KEY).success)
                model, orchestrator = self.start_while_the_file_is_in_use([])
                with self.file_in_use():
                    self.assertTrue(self.confirm(self.KEY, "activate", model).success)
                    if not freed_before:
                        self.refuse(model=model)
                if freed_before:
                    self.refuse(model=model)
                self.server.validate = lambda _key, _hwid: (False, None)
                orchestrator._scheduler.task()
                self.assertFalse(orchestrator.has_valid_license())
                self.assertFalse(self.restart().can_use_offline_grace())

    def test_a_late_refusal_beside_an_unread_file_counts_for_its_own_key(self):
        other = "LIC-another-license"
        for changes, remembered in (
            ((other,), True),
            ((self.KEY,), False),
            ((self.KEY, other), False),
        ):
            with self.subTest(changes=changes):
                self.assertTrue(self.confirm(self.KEY).success)
                model, _orchestrator = self.start_while_the_file_is_in_use([])
                with self.file_in_use():
                    self.confirm(self.KEY, "activate", model)
                    self.check_with_changes_meanwhile(
                        model,
                        (False, self.REFUSAL),
                        *(
                            partial(self.confirm, key, "activate", model)
                            for key in changes
                        ),
                    )
                self.assertTrue(model.has_valid_license())
                self.assertIs(self.restart().can_use_offline_grace(), not remembered)

    def test_an_acceptance_after_a_refusal_beside_an_unread_file_cancels_it(self):
        self.age_the_stored_check(timedelta(hours=71))
        stored_check = self.restart().last_validated
        for same_session in (True, False):
            with self.subTest(same_session=same_session):
                model, _orchestrator = self.start_while_the_file_is_in_use([])
                with self.file_in_use():
                    self.refuse_activation(model)
                if not same_session:
                    model, _orchestrator = self.start_while_the_file_is_in_use([])
                with self.file_in_use():
                    self.assertTrue(self.confirm(self.KEY, "activate", model).success)
                self.assertEqual(list(self.folder.iterdir()), [self.path])
                self.assertTrue(self.restart().can_use_offline_grace())
                self.assertEqual(self.restart().last_validated, stored_check)

    def test_a_license_released_beside_an_unread_file_no_longer_counts(self):
        model, orchestrator = self.start_while_the_file_is_in_use([])
        with self.file_in_use():
            self.confirm(self.KEY, "activate", model)
            result = DeactivateLicenseUseCase(
                model, self.server, logging.getLogger("test")
            ).execute()
        self.assertTrue(result.success)
        self.assertTrue(result.license_file_kept)
        self.assert_no_key_beside_the_license_file()
        self.server.validate = lambda _key, _hwid: (False, None)
        orchestrator._scheduler.task()
        self.assertFalse(model.has_license())
        orchestrator = self.app(self.restart(), [])
        orchestrator.initialize()
        self.assertFalse(orchestrator.has_valid_license())
        self.assertTrue(self.confirm(self.KEY, "activate").success)
        self.assertTrue(self.restart().can_use_offline_grace())

    def test_an_acceptance_while_the_file_is_in_use_cancels_a_refusal_or_release(self):
        for end in ("refused", "released", "refused in the file"):
            with self.subTest(end=end):
                self.make_writable()
                self.assertTrue(self.confirm(self.KEY).success)
                if end == "refused in the file":
                    self.refuse()
                self.path.chmod(stat.S_IREAD)
                model = self.restart()
                with self.file_in_use():
                    if end == "refused":
                        self.refuse(model=model)
                    elif end == "released":
                        self.assertFalse(model.clear())
                    self.assertTrue(self.confirm(self.KEY, "activate", model).success)
                self.assertTrue(model.can_use_offline_grace())
                self.assertTrue(self.restart().can_use_offline_grace())

    def test_a_damaged_license_file_neither_stops_the_start_nor_gives_a_license(self):
        self.make_writable()
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        key = b64encode(bytes(256)).decode("ascii")
        for field, value in (
            ("last_validated", "0001-01-01T00:00:00+05:00"),
            ("last_validated", "9999-12-31T23:59:59-05:00"),
            ("license_key", "\ud800"),
            ("license_key", 5),
            ("license_key", ["LIC"]),
            ("license_key", True),
            ("signature", 5),
            ("hwid_version", ["v1"]),
            ("signed_expiry_date", 5),
        ):
            with self.subTest(field=field, value=ascii(value)):
                damaged = {**stored, "signature": key, field: value}
                self.path.write_text(json.dumps(damaged), encoding="utf-8")
                self.server.validate = lambda _key, _hwid: (False, None)
                model = self.restart()
                if field != "last_validated":
                    model.signature_verifier = LicenseSignatureVerifier()
                else:
                    model.signature_verifier = SimpleNamespace(
                        verify_license_payload=lambda _payload, _signature: True
                    )
                orchestrator = self.app(model, [])
                orchestrator.initialize()
                orchestrator._scheduler.task()
                self.assertFalse(orchestrator.has_valid_license())
