from typing import Protocol


class ILicenseSignatureVerifier(Protocol):
    def verify_license_payload(
        self,
        payload: dict,
        signature: str | None,
    ) -> bool: ...
