from dataclasses import dataclass
from enum import Enum

from ...domain.entities.license import LicenseStatus


class LicenseOperationStatus(Enum):
    SUCCESS = "success"
    FAILED = "failed"
    NETWORK_ERROR = "network_error"
    INVALID_KEY = "invalid_key"
    EXPIRED = "expired"
    ACTIVATION_LIMIT_REACHED = "activation_limit_reached"
    DEVICE_ACTIVATION_INACTIVE = "device_activation_inactive"
    REVOKED = "revoked"
    NO_LICENSE = "no_license"
    HWID_UNAVAILABLE = "hwid_unavailable"
    SUPERSEDED = "superseded"


@dataclass
class LicenseOperationResultDto:
    success: bool
    operation_status: LicenseOperationStatus
    message: str
    license_status: LicenseStatus | None = None
    error_code: int | None = None
    license_file_kept: bool = False
    license_stored: bool = True
    license_version: int | None = None
