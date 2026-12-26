import logging

from ....domain.aggregates.license_aggregate import LicenseAggregate
from ....domain.entities.license import LicenseStatus
from ....domain.repositories.i_license_api_client import ILicenseApiClient
from ....shared.texts import (
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONTACT_THE_LICENSE_SERVER_PLEASE,
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_NO_ACTIVE_LICENSE_TO_DEACTIVATE,
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_STORED_LICENSE_DATA_IS_INVALID_PLEASE,
    DEACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_RELEASED_BUT_THE_LICENSE_FILE,
)
from ...dtos.license_dto import LicenseOperationResultDto, LicenseOperationStatus
from .utils.license_use_case import (
    clean_hwid,
    clean_license_key,
    hide_private_values,
    parse_deactivate_success_response,
    parse_failure_response,
)


class DeactivateLicenseUseCase:
    def __init__(
        self,
        model: LicenseAggregate,
        api_client: ILicenseApiClient,
        logger: logging.Logger | None = None,
    ):
        self.model = model
        self.api_client = api_client
        self.logger = logger or logging.getLogger(__name__)

    def execute(self) -> LicenseOperationResultDto:
        if not self.model.has_license():
            return LicenseOperationResultDto(
                success=True,
                operation_status=LicenseOperationStatus.NO_LICENSE,
                license_status=LicenseStatus.NO_LICENSE,
                message=DEACTIVATE_LICENSE_USE_CASE_MESSAGE_NO_ACTIVE_LICENSE_TO_DEACTIVATE,
            )
        license_key = clean_license_key(self.model.license_key)
        hwid = clean_hwid(self.model.hwid or self.model.ensure_hwid())
        if not license_key or not hwid:
            return LicenseOperationResultDto(
                success=False,
                operation_status=LicenseOperationStatus.FAILED,
                license_status=LicenseStatus.INVALID,
                message=DEACTIVATE_LICENSE_USE_CASE_MESSAGE_STORED_LICENSE_DATA_IS_INVALID_PLEASE,
            )
        success, response = self.api_client.deactivate(license_key, hwid)
        if success and response is not None:
            message, contract_error = parse_deactivate_success_response(response)
            if contract_error:
                self.logger.warning("License deactivation response contract failed")
                return contract_error
            if message is not None:
                file_removed = self.model.clear()
                return LicenseOperationResultDto(
                    success=True,
                    operation_status=LicenseOperationStatus.SUCCESS,
                    license_status=LicenseStatus.NO_LICENSE,
                    message=message
                    if file_removed
                    else DEACTIVATE_LICENSE_USE_CASE_MESSAGE_THE_LICENSE_WAS_RELEASED_BUT_THE_LICENSE_FILE,
                    license_file_kept=not file_removed,
                    license_version=self.model.license_version,
                )
        return self._failure_result(response, license_key, hwid)

    def _failure_result(
        self, response: dict | None, license_key: str, hwid: str
    ) -> LicenseOperationResultDto:
        failure = parse_failure_response(
            response,
            operation="deactivate",
            network_message=(
                DEACTIVATE_LICENSE_USE_CASE_MESSAGE_CANNOT_CONTACT_THE_LICENSE_SERVER_PLEASE
            ),
        )
        if failure.result.error_code is not None:
            self.model.end_offline_grace(license_key)
        if response is None:
            self.logger.error("License deactivation failed due to network error")
        else:
            self.logger.warning(
                "License deactivation failed: %s (code: %s)",
                hide_private_values(
                    failure.server_message, (license_key, hwid, self.model.signature)
                ),
                failure.error_code,
            )
        return failure.result
