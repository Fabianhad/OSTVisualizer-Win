import logging

from ....domain.aggregates.license_aggregate import LicenseAggregate
from ....domain.entities.license import LicenseStatus
from ....domain.repositories.i_license_api_client import ILicenseApiClient
from ....domain.services.hardware_identity import HWID_VERSION
from ....shared.texts import (
    VALIDATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_YOUR,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_NO_LICENSE_KEY_PROVIDED,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_IS_VALID_UNTIL,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
    VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_ACCEPTED_BY_THE,
)
from ...dtos.license_dto import LicenseOperationResultDto, LicenseOperationStatus
from .utils.license_use_case import (
    LicenseFailureResponse,
    build_success_result,
    clean_hwid,
    clean_license_key,
    create_error_result,
    hide_private_values,
    parse_failure_response,
    parse_signed_success_response,
)


class ValidateLicenseUseCase:
    def __init__(
        self,
        model: LicenseAggregate,
        api_client: ILicenseApiClient,
        logger: logging.Logger | None = None,
    ):
        self.model = model
        self.api_client = api_client
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, license_key: str | None = None) -> LicenseOperationResultDto:
        license_version = self.model.license_version
        key_to_use = clean_license_key(license_key or self.model.license_key)
        if not key_to_use:
            return LicenseOperationResultDto(
                success=False,
                operation_status=LicenseOperationStatus.NO_LICENSE,
                license_status=None,
                message=VALIDATE_LICENSE_USE_CASE_MESSAGE_NO_LICENSE_KEY_PROVIDED,
            )
        hwid = clean_hwid(self.model.hwid)
        if not hwid:
            return create_error_result(
                operation_status=LicenseOperationStatus.FAILED,
                message=VALIDATE_LICENSE_USE_CASE_MESSAGE_FAILED_TO_DETERMINE_HARDWARE_ID,
            )
        success, response = self.api_client.validate(key_to_use, hwid)
        with self.model.answer_to(license_version) as answer_counts:
            if not answer_counts:
                if self._parse_failure(response).result.error_code is not None:
                    self.model.end_stored_offline_grace(key_to_use, license_version)
                return self._superseded_result(license_version)
            if success and response is not None:
                result = self._apply_success_response(key_to_use, hwid, response)
            else:
                result = self._failure_result(response, key_to_use, hwid)
            result.license_version = self.model.license_version
            return result

    def _superseded_result(self, license_version: int) -> LicenseOperationResultDto:
        self.logger.info("License check ignored: the license changed meanwhile")
        return LicenseOperationResultDto(
            success=False,
            operation_status=LicenseOperationStatus.SUPERSEDED,
            message="",
            license_version=license_version,
        )

    def _apply_success_response(
        self, license_key: str, hwid: str, response: dict
    ) -> LicenseOperationResultDto:
        signed_response, contract_error = parse_signed_success_response(
            response, success_field="valid", operation="validate"
        )
        if contract_error:
            self.logger.warning("License validation response contract failed")
            return contract_error
        if signed_response is None:
            return self._failure_result(response, license_key, hwid)
        if not self.model.verify_response_signature(
            license_key,
            signed_response.expiry_date_text,
            hwid,
            signed_response.signature,
        ):
            self.logger.warning(
                "License validation response signature verification failed"
            )
            return create_error_result(
                operation_status=LicenseOperationStatus.FAILED,
                message=VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_SERVER_RESPONSE_COULD_NOT,
            )
        try:
            license_version = self.model.update(
                license_key=license_key,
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
                message=VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_ACCEPTED_BY_THE,
            )
        return build_success_result(
            expiry_date=signed_response.expiry_date,
            success_message=VALIDATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_IS_VALID_UNTIL,
            license_stored=self.model.license_is_stored,
            license_version=license_version,
        )

    def _log_local_verification_failure(self, error: Exception) -> None:
        self.logger.error("License validation local verification failed: %s", error)

    @staticmethod
    def _parse_failure(response: dict | None) -> LicenseFailureResponse:
        return parse_failure_response(
            response,
            operation="validate",
            network_message=(
                VALIDATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONNECT_TO_LICENSE_SERVER_YOUR
            ),
            network_license_status=LicenseStatus.NETWORK_ERROR,
        )

    def _failure_result(
        self, response: dict | None, license_key: str, hwid: str
    ) -> LicenseOperationResultDto:
        failure = self._parse_failure(response)
        if failure.result.error_code is not None:
            self.model.end_offline_grace(license_key)
        if response is not None:
            self.logger.warning(
                "License validation failed: %s (code: %s)",
                hide_private_values(
                    failure.server_message,
                    (license_key, hwid, self.model.license_key, self.model.signature),
                ),
                failure.error_code,
            )
        return failure.result
