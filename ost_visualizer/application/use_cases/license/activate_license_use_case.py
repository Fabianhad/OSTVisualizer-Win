import logging

from ....domain.aggregates.license_aggregate import LicenseAggregate
from ....domain.repositories.i_license_api_client import ILicenseApiClient
from ....domain.services.hardware_identity import HWID_VERSION
from ....shared.texts import (
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_ACTIVATION_SUCCEEDED_BUT_THE_LICENSE_COULD,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_PLEASE,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_IDENTIFY_THE_CURRENT_WINDOWS,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_ACTIVATED_VALID_UNTIL,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_KEY_IS_MISSING_OR_TOO,
    ACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
)
from ...dtos.license_activation_identity_dto import LicenseActivationIdentityError
from ...dtos.license_dto import LicenseOperationResultDto, LicenseOperationStatus
from .utils.license_use_case import (
    build_success_result,
    clean_hwid,
    clean_license_key,
    create_error_result,
    hide_private_values,
    parse_failure_response,
    parse_signed_success_response,
)


class ActivateLicenseUseCase:
    def __init__(
        self,
        model: LicenseAggregate,
        api_client: ILicenseApiClient,
        logger: logging.Logger | None = None,
    ):
        self.model = model
        self.api_client = api_client
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, license_key: str) -> LicenseOperationResultDto:
        cleaned_key = clean_license_key(license_key)
        if not cleaned_key:
            return create_error_result(
                operation_status=LicenseOperationStatus.INVALID_KEY,
                message=ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_KEY_IS_MISSING_OR_TOO,
            )
        hwid = clean_hwid(self.model.hwid)
        if not hwid:
            return create_error_result(
                operation_status=LicenseOperationStatus.FAILED,
                message=ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
            )
        try:
            success, response = self.api_client.activate(cleaned_key, hwid)
        except LicenseActivationIdentityError as exc:
            self._log_identity_unavailable(exc)
            return create_error_result(
                operation_status=LicenseOperationStatus.FAILED,
                message=(
                    ACTIVATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_IDENTIFY_THE_CURRENT_WINDOWS
                ),
            )
        if success and response is not None:
            return self._apply_success_response(cleaned_key, hwid, response)
        return self._failure_result(response, cleaned_key, hwid)

    def _apply_success_response(
        self, cleaned_key: str, hwid: str, response: dict
    ) -> LicenseOperationResultDto:
        signed_response, contract_error = parse_signed_success_response(
            response, success_field="success", operation="activate"
        )
        if contract_error:
            self.logger.warning("License activation response contract failed")
            return contract_error
        if signed_response is None:
            return self._failure_result(response, cleaned_key, hwid)
        if not self.model.verify_response_signature(
            cleaned_key,
            signed_response.expiry_date_text,
            hwid,
            signed_response.signature,
        ):
            self.logger.warning(
                "License activation response signature verification failed"
            )
            return create_error_result(
                operation_status=LicenseOperationStatus.FAILED,
                message=ACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
            )
        try:
            license_version = self.model.update(
                license_key=cleaned_key,
                expiry_date=signed_response.expiry_date,
                signature=signed_response.signature,
                hwid=hwid,
                hwid_version=HWID_VERSION,
                signed_expiry_date=signed_response.expiry_date_text,
            )
        except ValueError as exc:
            self._log_local_verification_failure(exc)
            return create_error_result(
                operation_status=LicenseOperationStatus.FAILED,
                message=(
                    ACTIVATE_LICENSE_USE_CASE_MESSAGE_ACTIVATION_SUCCEEDED_BUT_THE_LICENSE_COULD
                ),
            )
        return build_success_result(
            expiry_date=signed_response.expiry_date,
            success_message=ACTIVATE_LICENSE_USE_CASE_MESSAGE_LICENSE_ACTIVATED_VALID_UNTIL,
            license_stored=self.model.license_is_stored,
            license_version=license_version,
        )

    def _log_identity_unavailable(self, error: Exception) -> None:
        self.logger.error("License activation identity unavailable: %s", error)

    def _log_local_verification_failure(self, error: Exception) -> None:
        self.logger.error("License activation local verification failed: %s", error)

    def _failure_result(
        self, response: dict | None, license_key: str, hwid: str
    ) -> LicenseOperationResultDto:
        failure = parse_failure_response(
            response,
            operation="activate",
            network_message=(
                ACTIVATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_PLEASE
            ),
        )
        if failure.result.error_code is not None:
            self.model.end_offline_grace(license_key)
        self.logger.warning(
            "License activation failed: %s (code: %s)",
            hide_private_values(
                failure.server_message,
                (license_key, hwid, self.model.license_key, self.model.signature),
            ),
            failure.error_code,
        )
        return failure.result
