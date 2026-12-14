from dataclasses import dataclass


@dataclass
class LicenseInfo:
    has_license: bool
    status: str
    expiry_date: str | None = None
    license_key: str | None = None
