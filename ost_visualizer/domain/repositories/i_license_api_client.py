from typing import Any, Protocol


class ILicenseApiClient(Protocol):
    def validate(
        self, license_key: str, hwid: str | None
    ) -> tuple[bool, dict[str, Any] | None]: ...
    def activate(
        self, license_key: str, hwid: str | None
    ) -> tuple[bool, dict[str, Any] | None]: ...
    def deactivate(
        self, license_key: str, hwid: str | None
    ) -> tuple[bool, dict[str, Any] | None]: ...
    def check_version(self) -> tuple[bool, dict[str, Any] | None]: ...
