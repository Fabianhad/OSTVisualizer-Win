from dataclasses import dataclass

from ...shared.texts import LICENSE_VIEW_MODEL_DTO_LABEL_NO_ACTIVE_LICENSE


@dataclass
class LicenseViewModelDto:
    has_license: bool
    status: str = LICENSE_VIEW_MODEL_DTO_LABEL_NO_ACTIVE_LICENSE
    expiry_date: str | None = None
    license_key: str | None = None
    message: str | None = None
    hardware_identity_available: bool = True
