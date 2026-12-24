import http.client
import json
import logging
import ssl
import time
import urllib.error
from typing import Any

from ...application.dtos.license_activation_identity_dto import (
    LICENSE_ACTIVATION_IDENTITY_PAYLOAD_FIELD,
)
from ...application.interfaces.i_license_activation_identity_provider import (
    ILicenseActivationIdentityProvider,
)
from .https_transport import https_opener, https_request, require_https

_HTTP_SERVER_ERROR_MIN = 500


_TRANSIENT_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    OSError,
    http.client.HTTPException,
)


class LicenseApiClient:
    def __init__(
        self,
        activation_identity_provider: ILicenseActivationIdentityProvider,
        base_url: str = "https://fabianhad.com/ost3d/api",
        timeout: int = 10,
        logger: logging.Logger | None = None,
    ):
        self.base_url = require_https(base_url).rstrip("/")
        self.timeout = timeout
        self.logger = logger or logging.getLogger(__name__)
        self._activation_identity_provider = activation_identity_provider
        self._ssl_context = ssl.create_default_context()

    def validate(
        self, license_key: str, hwid: str | None
    ) -> tuple[bool, dict[str, Any] | None]:
        payload = {"license_key": license_key, "hwid": hwid}
        return self._post("validate", payload)

    def activate(
        self, license_key: str, hwid: str | None
    ) -> tuple[bool, dict[str, Any] | None]:
        activation_identity = self._activation_identity_provider.get_identity()
        payload = {
            "license_key": license_key,
            "hwid": hwid,
            LICENSE_ACTIVATION_IDENTITY_PAYLOAD_FIELD: (
                activation_identity.to_payload()
            ),
        }
        return self._post("activate", payload)

    def deactivate(
        self, license_key: str, hwid: str | None
    ) -> tuple[bool, dict[str, Any] | None]:
        payload = {"license_key": license_key, "hwid": hwid}
        return self._post("deactivate", payload)

    def check_version(self) -> tuple[bool, dict[str, Any] | None]:
        url = f"{self.base_url}/version"
        request = https_request(url, method="GET")
        try:
            with https_opener(self._ssl_context).open(
                request, timeout=self.timeout
            ) as response:
                response_data = self._decode_json_object(response.read(), "version")
                return (
                    (True, response_data)
                    if response_data is not None
                    else (False, None)
                )
        except urllib.error.HTTPError:
            return False, None
        except _TRANSIENT_ERRORS:
            return False, None

    def _post(
        self, endpoint: str, payload: dict[str, Any]
    ) -> tuple[bool, dict[str, Any] | None]:
        url = f"{self.base_url}/{endpoint}"
        json_data = json.dumps(payload).encode("utf-8")
        for attempt in range(2):
            request = https_request(
                url,
                data=json_data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with https_opener(self._ssl_context).open(
                    request, timeout=self.timeout
                ) as response:
                    response_data = self._decode_json_object(response.read(), endpoint)
                    return (
                        (True, response_data)
                        if response_data is not None
                        else (False, None)
                    )
            except urllib.error.HTTPError as exc:
                if exc.code >= _HTTP_SERVER_ERROR_MIN:
                    self.logger.warning("License API server error %s", exc.code)
                    return False, None
                try:
                    error_data = self._decode_json_object(exc.read(), endpoint)
                except _TRANSIENT_ERRORS:
                    self.logger.warning(
                        "License API error %s (no response body)", exc.code
                    )
                    return False, None
                else:
                    return False, error_data
            except _TRANSIENT_ERRORS:
                if attempt == 0:
                    time.sleep(1)
        return False, None

    def _decode_json_object(
        self, response_body: bytes, context: str
    ) -> dict[str, Any] | None:
        try:
            response_data = json.loads(response_body.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            self.logger.warning("Invalid JSON from license API %s: %s", context, exc)
            return None
        if not isinstance(response_data, dict):
            self.logger.warning("Unexpected JSON shape from license API %s", context)
            return None
        return response_data
