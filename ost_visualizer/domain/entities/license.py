from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, auto

from ..errors import (
    invalid_license_cache_invalid_expiry_date,
    invalid_license_cache_invalid_last_validated,
    license_cache_not_an_object,
)


class LicenseStatus(Enum):
    VALID = "valid"
    INVALID = "invalid"
    EXPIRED = "expired"
    NO_LICENSE = "no_license"
    NETWORK_ERROR = "network_error"
    GRACE = "grace"
    HWID_UNAVAILABLE = "hwid_unavailable"


class LicenseValidationResult(Enum):
    VALID = auto()
    NO_LICENSE = auto()
    EXPIRED = auto()
    HWID_MISMATCH = auto()
    HWID_VERSION_MISMATCH = auto()
    SIGNATURE_INVALID = auto()


@dataclass
class License:
    license_key: str | None = None
    expiry_date: datetime | None = None
    signature: str | None = None
    hwid: str | None = None
    hwid_version: str | None = None
    last_validated: datetime | None = None
    signed_expiry_date: str | None = None
    refused_by_server: bool = False

    def to_dict(self) -> dict:
        return {
            "license_key": self.license_key,
            "expiry_date": self.expiry_date.isoformat() if self.expiry_date else None,
            "signature": self.signature,
            "hwid": self.hwid,
            "hwid_version": self.hwid_version,
            "last_validated": (
                self.last_validated.isoformat() if self.last_validated else None
            ),
            "signed_expiry_date": self.signed_expiry_date,
            "refused_by_server": self.refused_by_server,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> License:
        if not data:
            return cls()
        if not isinstance(data, dict):
            raise license_cache_not_an_object()
        cls._require_current_cache_fields(data)
        expiry_date = cls._parse_iso_datetime(data.get("signed_expiry_date"))
        last_validated = cls._parse_iso_datetime(data.get("last_validated"))
        if expiry_date is None:
            raise invalid_license_cache_invalid_expiry_date()
        if expiry_date.tzinfo is None:
            expiry_date = expiry_date.replace(tzinfo=UTC)
        if last_validated is None:
            raise invalid_license_cache_invalid_last_validated()
        return cls(
            license_key=data.get("license_key"),
            expiry_date=expiry_date,
            signature=data.get("signature"),
            hwid=data.get("hwid"),
            hwid_version=data.get("hwid_version"),
            last_validated=last_validated,
            signed_expiry_date=data.get("signed_expiry_date"),
            refused_by_server=data.get("refused_by_server") is True,
        )

    @staticmethod
    def _require_current_cache_fields(data: dict) -> None:
        required_fields = (
            "license_key",
            "signature",
            "hwid",
            "hwid_version",
            "last_validated",
            "signed_expiry_date",
        )
        missing_fields = [
            field
            for field in required_fields
            if not isinstance(data.get(field), str) or not data[field].strip()
        ]
        if missing_fields:
            raise ValueError(
                "Invalid license cache: missing required fields "
                + ", ".join(missing_fields)
            )

    @staticmethod
    def _parse_iso_datetime(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None

    def is_expired(self, reference_time: datetime | None = None) -> bool:
        if not self.expiry_date:
            return True
        reference = reference_time or datetime.now(UTC)
        expiry = self.expiry_date
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=UTC)
        return reference > expiry
