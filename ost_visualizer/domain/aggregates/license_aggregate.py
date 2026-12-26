import logging
from collections.abc import Callable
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
        self.load()

    def load(self) -> None:
        try:
            license_data = self.repository.load()
            self._license = license_data
        except FileNotFoundError:
            self._license = License()
        except ValueError as exc:
            self._log_invalid_cache(exc)
            self._license = License()
            self._safe_clear()
        except OSError as exc:
            self._log_unreadable_cache(exc)
            self._license = License()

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
        kept_license = self._license
        self._license = License()
        if self._safe_clear():
            return True
        if kept_license.license_key:
            self._store_refusal(kept_license)
        return False

    def update(
        self,
        license_key: str,
        expiry_date: datetime,
        signature: str | None,
        hwid: str,
        hwid_version: str,
        signed_expiry_date: str,
    ) -> None:
        if hwid_version != HWID_VERSION or not is_canonical_hwid(hwid):
            raise license_update_does_not_contain()
        previous_license = self._license
        self._license = License(
            license_key=license_key,
            expiry_date=expiry_date,
            signature=signature,
            hwid=hwid,
            hwid_version=hwid_version,
            last_validated=datetime.now(UTC),
            signed_expiry_date=signed_expiry_date,
        )
        try:
            self.save()
            self.load()
            _require_valid_saved_license(self.validate())
        except (OSError, ValueError):
            self._license = previous_license
            self._restore_previous_cache(previous_license)
            raise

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
        if license_key != self._license.license_key:
            return
        self._store_refusal(self._license)

    def _store_refusal(self, license_data: License) -> None:
        license_data.refused_by_server = True
        try:
            self.repository.save(license_data)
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
        return value.astimezone(UTC)
