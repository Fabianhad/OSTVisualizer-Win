import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from ...config.license_config import LICENSE_OFFLINE_GRACE_HOURS
from ...shared.texts import (
    LICENSE_AGGREGATE_LOG_CANONICAL_HWID_VALIDATION_FAILED_CLEARING_INVALID,
    LICENSE_AGGREGATE_MESSAGE_THE_HARDWARE_IDENTITY_PROVIDER_RETURNED_AN,
    LICENSE_AGGREGATE_MESSAGE_THE_MACHINE_HWID_DOES_NOT_MATCH,
)
from ..entities.license import License, LicenseValidationResult
from ..errors import (
    license_update_does_not_contain,
    saved_license_cache_failed_validation,
)
from ..repositories.i_license_repository import ILicenseRepository
from ..repositories.i_license_signature_verifier import ILicenseSignatureVerifier
from ..services.hardware_identity import (
    HWID_VERSION,
    HardwareIdentityError,
    is_canonical_hwid,
)


def _require_valid_saved_license(validation_result: LicenseValidationResult) -> None:
    if validation_result != LicenseValidationResult.VALID:
        raise saved_license_cache_failed_validation(validation_result.name.lower())


class LicenseAggregate:
    def __init__(
        self,
        repository: ILicenseRepository,
        hwid_provider: Callable[[], str],
        signature_verifier: ILicenseSignatureVerifier | None = None,
        offline_grace_hours: int = LICENSE_OFFLINE_GRACE_HOURS,
        logger: logging.Logger | None = None,
    ):
        self.logger = logger or logging.getLogger(__name__)
        self.repository = repository
        self.hwid_provider = hwid_provider
        self.signature_verifier = signature_verifier
        self.offline_grace_hours = offline_grace_hours
        self._license = License()
        self._stored_license = self._license
        self._license_version = 0
        self._accepted_versions: dict[str, int] = {}
        self._stored_license_is_unread = False
        self._stored_license_is_awaited = False
        self._lock = threading.RLock()
        self.load()

    def load(self) -> None:
        unread_license = License()
        self._license = self._read_stored_license(unread_license)
        self._stored_license = self._license
        self._stored_license_is_unread = self._license is unread_license
        self._stored_license_is_awaited = self._stored_license_is_unread

    def load_unread_license(self) -> bool:
        with self._lock:
            if not self._stored_license_is_awaited:
                return False
            stored_license = self._read_stored_license(self._license)
            if stored_license is self._license:
                return False
            self._stored_license_is_unread = False
            self._stored_license_is_awaited = False
            if not stored_license.license_key:
                return False
            self._license = self._stored_license = stored_license
            self._license_version += 1
            return True

    def _read_stored_license(self, when_unreadable: License) -> License:
        try:
            return self.repository.load()
        except FileNotFoundError:
            return License()
        except ValueError as exc:
            self._log_invalid_cache(exc)
            self._safe_clear()
            return License()
        except OSError as exc:
            self._log_unreadable_cache(exc)
            return when_unreadable

    def _log_invalid_cache(self, error: ValueError) -> None:
        self.logger.error("%s; clearing license cache", error)

    def _log_unreadable_cache(self, error: OSError) -> None:
        self.logger.error("Error reading license cache: %s", error)

    def save(self) -> None:
        try:
            self.repository.save(self._license)
        except OSError as exc:
            self.logger.error("Error saving license: %s", exc, exc_info=True)
            raise

    def clear(self) -> bool:
        with self._lock:
            released_key = self._license.license_key
            self._license = License()
            self._license_version += 1
            if self._safe_clear():
                self._stored_license = self._license
                self._stored_license_is_unread = False
                return True
            if released_key:
                self._refuse_stored_license(released_key)
            return False

    @property
    def license_version(self) -> int:
        return self._license_version

    @contextmanager
    def answer_to(self, license_version: int) -> Iterator[bool]:
        with self._lock:
            yield license_version == self._license_version

    def update(
        self,
        license_key: str,
        expiry_date: datetime,
        signature: str | None,
        hwid: str,
        hwid_version: str,
        signed_expiry_date: str,
    ) -> int:
        if hwid_version != HWID_VERSION or not is_canonical_hwid(hwid):
            raise license_update_does_not_contain()
        accepted_license = License(
            license_key=license_key,
            expiry_date=expiry_date,
            signature=signature,
            hwid=hwid,
            hwid_version=hwid_version,
            last_validated=datetime.now(UTC),
            signed_expiry_date=signed_expiry_date,
        )
        with self._lock:
            self._accept(accepted_license)
            self._license_version += 1
            self._stored_license_is_awaited = False
            self._accepted_versions[license_key] = self._license_version
            return self._license_version

    def _accept(self, accepted_license: License) -> None:
        previous_license = self._license
        previous_stored_license = self._stored_license
        self._license = accepted_license
        stored = self._try_save()
        if stored:
            self._stored_license_is_unread = False
            self._stored_license = self._read_stored_license(accepted_license)
        if stored and self._stored_license.license_key:
            self._license = self._stored_license
        else:
            self._keep_the_stored_offline_grace()
        try:
            _require_valid_saved_license(self.validate())
        except ValueError:
            self._license = previous_license
            self._stored_license = previous_stored_license
            if stored:
                self._restore_previous_cache(previous_stored_license)
            raise
        if self._license.refused_by_server:
            self._cancel_refusal()
        elif self._stored_license_is_unread:
            self._forget_refused_key(self._license.license_key)

    def _try_save(self) -> bool:
        try:
            self.save()
        except OSError:
            return False
        return True

    def _keep_the_stored_offline_grace(self) -> None:
        if self._license.license_key != self._stored_license.license_key:
            self._license.last_validated = None
            return
        self._license.last_validated = self._stored_license.last_validated
        self._license.refused_by_server = self._stored_license.refused_by_server

    def _cancel_refusal(self) -> None:
        try:
            self.repository.cancel_refusal()
        except OSError as exc:
            self._log_uncancelled_refusal(exc)
            return
        self._license.refused_by_server = False
        self._stored_license.refused_by_server = False

    def _forget_refused_key(self, license_key: str) -> None:
        try:
            self.repository.forget_refused_key(license_key)
        except OSError as exc:
            self._log_uncancelled_refusal(exc)

    def _log_uncancelled_refusal(self, error: OSError) -> None:
        self.logger.warning("Unable to cancel the license refusal: %s", error)

    @property
    def license_is_stored(self) -> bool:
        return self._license is self._stored_license

    @property
    def license_key(self) -> str | None:
        return self._license.license_key

    @property
    def expiry_date(self) -> datetime | None:
        return self._license.expiry_date

    @property
    def signature(self) -> str | None:
        return self._license.signature

    @property
    def hwid(self) -> str | None:
        return self._license.hwid

    @property
    def hwid_version(self) -> str | None:
        return self._license.hwid_version

    def ensure_hwid(self) -> str:
        canonical_hwid = self.require_canonical_hwid()
        if self._has_canonical_cached_hwid():
            if self._license.hwid != canonical_hwid:
                raise HardwareIdentityError(
                    LICENSE_AGGREGATE_MESSAGE_THE_MACHINE_HWID_DOES_NOT_MATCH
                )
            return canonical_hwid
        self._license.hwid = canonical_hwid
        self._license.hwid_version = HWID_VERSION
        return canonical_hwid

    def require_canonical_hwid(self) -> str:
        canonical_hwid = self.hwid_provider()
        if not is_canonical_hwid(canonical_hwid):
            raise HardwareIdentityError(
                LICENSE_AGGREGATE_MESSAGE_THE_HARDWARE_IDENTITY_PROVIDER_RETURNED_AN
            )
        return canonical_hwid

    @property
    def last_validated(self) -> datetime | None:
        return self._license.last_validated

    def has_license(self) -> bool:
        return bool(self._license.license_key)

    def is_expired(self, reference_time: datetime | None = None) -> bool:
        return self._license.is_expired(reference_time)

    def validate(self) -> LicenseValidationResult:
        if not self.has_license():
            return LicenseValidationResult.NO_LICENSE
        if not self._has_canonical_cached_hwid():
            return LicenseValidationResult.HWID_VERSION_MISMATCH
        if self.is_expired():
            return LicenseValidationResult.EXPIRED
        if not self.has_valid_cached_signature():
            return LicenseValidationResult.SIGNATURE_INVALID
        if not self._matches_machine_hwid():
            return LicenseValidationResult.HWID_MISMATCH
        return LicenseValidationResult.VALID

    def has_valid_license(self) -> bool:
        return self.validate() == LicenseValidationResult.VALID

    def end_offline_grace(self, license_key: str) -> None:
        with self._lock:
            if license_key == self._license.license_key:
                self._license.refused_by_server = True
                self._license_version += 1
            self._refuse_stored_license(license_key)

    def end_stored_offline_grace(self, license_key: str, license_version: int) -> None:
        with self._lock:
            if license_version >= self._accepted_versions.get(license_key, 0):
                self._refuse_stored_license(license_key)

    def _refuse_stored_license(self, license_key: str) -> None:
        try:
            if self._stored_license_is_unread:
                self.repository.remember_refused_key(license_key)
            elif license_key == self._stored_license.license_key:
                self._stored_license.refused_by_server = True
                self.repository.save(self._stored_license)
        except OSError as exc:
            self.logger.warning("Unable to store the license refusal: %s", exc)

    def can_use_offline_grace(self) -> bool:
        if not self.has_license() or self._license.refused_by_server:
            return False
        if not self._has_canonical_cached_hwid():
            return False
        if self.is_expired():
            return False
        if not self.has_valid_cached_signature():
            return False
        if not self._matches_machine_hwid():
            return False
        if not self._license.last_validated:
            return False
        last_validated = self._normalize_datetime(self._license.last_validated)
        if last_validated is None:
            return False
        age = datetime.now(UTC) - last_validated
        return timedelta(0) <= age <= timedelta(hours=self.offline_grace_hours)

    def has_valid_cached_signature(self) -> bool:
        if not self.signature_verifier:
            self.logger.warning("No license signature verifier configured")
            return False
        return self.signature_verifier.verify_license_payload(
            self.get_signature_payload(),
            self._license.signature,
        )

    def verify_response_signature(
        self,
        license_key: str,
        expiry_date: str,
        hwid: str,
        signature: str | None,
    ) -> bool:
        if not is_canonical_hwid(hwid):
            return False
        if not self.signature_verifier:
            self.logger.warning("No license signature verifier configured")
            return False
        return self.signature_verifier.verify_license_payload(
            {
                "license_key": license_key,
                "expiry_date": expiry_date,
                "hwid": hwid,
            },
            signature,
        )

    def get_signature_payload(self) -> dict:
        return {
            "license_key": self._license.license_key or "",
            "expiry_date": self._license.signed_expiry_date or "",
            "hwid": self._license.hwid or "",
        }

    def clear_if_invalid(self) -> bool:
        result = self.validate()
        if result in (
            LicenseValidationResult.HWID_MISMATCH,
            LicenseValidationResult.HWID_VERSION_MISMATCH,
        ):
            self.logger.warning(
                LICENSE_AGGREGATE_LOG_CANONICAL_HWID_VALIDATION_FAILED_CLEARING_INVALID
            )
            self.clear()
            return True
        return False

    def _safe_clear(self) -> bool:
        try:
            self.repository.clear()
        except FileNotFoundError:
            return True
        except OSError as exc:
            self.logger.warning("Unable to clear license cache: %s", exc)
            return False
        return True

    def _restore_previous_cache(self, previous_license: License) -> None:
        try:
            if previous_license.license_key:
                self.repository.save(previous_license)
            else:
                self.repository.clear()
        except OSError as exc:
            self.logger.warning(
                "Unable to restore previous license cache after failed update: %s",
                exc,
            )

    def _matches_machine_hwid(self) -> bool:
        stored_hwid = self._license.hwid
        return (
            bool(stored_hwid)
            and is_canonical_hwid(stored_hwid)
            and stored_hwid == self.hwid_provider()
        )

    def _has_canonical_cached_hwid(self) -> bool:
        stored_hwid = self._license.hwid
        return (
            self._license.hwid_version == HWID_VERSION
            and bool(stored_hwid)
            and is_canonical_hwid(stored_hwid)
        )

    @staticmethod
    def _normalize_datetime(value: datetime) -> datetime | None:
        if not value:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        try:
            return value.astimezone(UTC)
        except OverflowError:
            return None
