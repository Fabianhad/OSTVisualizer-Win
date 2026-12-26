import logging
import threading
from collections.abc import Callable
from typing import Any

from ...domain.aggregates.license_aggregate import LicenseAggregate
from ...domain.entities.license import LicenseStatus
from ...domain.entities.license_info import LicenseInfo
from ...domain.services.hardware_identity import HardwareIdentityError
from ...shared.texts import (
    LICENSE_ORCHESTRATOR_LOG_ERROR_IN_LICENSE_ORCHESTRATOR_CLEANUP_THE,
    LICENSE_ORCHESTRATOR_LOG_LICENSE_SERVER_UNAVAILABLE_USING_CACHED_LICENSE,
    LICENSE_ORCHESTRATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_ACTIVATION,
    LICENSE_ORCHESTRATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_DEACTIVATION,
    LICENSE_ORCHESTRATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_LICENSE_CHECK,
    LICENSE_ORCHESTRATOR_MESSAGE_ANOTHER_LICENSE_OPERATION_IS_IN_PROGRESS,
    LICENSE_ORCHESTRATOR_MESSAGE_NO_ACTIVE_LICENSE,
    LICENSE_ORCHESTRATOR_MESSAGE_THE_LICENSE_COULD_NOT_BE_STORED,
    LICENSE_ORCHESTRATOR_MESSAGE_THIS_COMPUTER_S_HARDWARE_IDENTITY_IS,
)
from ..dtos.license_dto import LicenseOperationResultDto, LicenseOperationStatus
from ..dtos.license_view_model_dto import LicenseViewModelDto
from ..errors import license_orchestrator_cleanup_failed
from ..interfaces.i_license_validation_scheduler import ILicenseValidationScheduler
from ..interfaces.i_thread_callback_bridge import IThreadCallbackBridge
from ..use_cases.license.activate_license_use_case import ActivateLicenseUseCase
from ..use_cases.license.deactivate_license_use_case import DeactivateLicenseUseCase
from ..use_cases.license.validate_license_use_case import ValidateLicenseUseCase
from .license_event_publisher import LicenseEventPublisher
from .license_thread_manager import LicenseThreadManager


class LicenseOrchestrator:
    def __init__(
        self,
        license_model: LicenseAggregate,
        validate_use_case: ValidateLicenseUseCase,
        activate_use_case: ActivateLicenseUseCase,
        deactivate_use_case: DeactivateLicenseUseCase,
        scheduler: ILicenseValidationScheduler,
        event_publisher: LicenseEventPublisher,
        thread_manager: LicenseThreadManager,
        callback_bridge: IThreadCallbackBridge,
        logger: logging.Logger,
    ) -> None:
        self._model = license_model
        self._validate_use_case = validate_use_case
        self._activate_use_case = activate_use_case
        self._deactivate_use_case = deactivate_use_case
        self._scheduler = scheduler
        self._event_publisher = event_publisher
        self._thread_manager = thread_manager
        self._callback_bridge = callback_bridge
        self._logger = logger
        self._current_license_status: LicenseStatus | None = None
        self._status_message: str | None = None
        self._operation_in_progress: bool = False
        self._operation_number = 0
        self._operation_lock = threading.Lock()
        self._closed = False
        self._unstored_license_told = False

    def initialize(self) -> None:
        if self._scheduler.is_running():
            return
        self._scheduler.set_task(self._perform_periodic_validation)
        try:
            self._model.clear_if_invalid()
            self._ensure_hwid()
        except HardwareIdentityError as exc:
            self._handle_hwid_failure(exc)
            self._scheduler.start()
            return
        if self._model.has_license():
            if self._model.can_use_offline_grace():
                self._current_license_status = LicenseStatus.GRACE
                self._event_publisher.publish_activated()
            self._startup_validate_license_async(lambda _success, _msg: None)
        else:
            self._current_license_status = None
            self._event_publisher.publish_license_lost()
        self._scheduler.start()

    def cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        errors = []
        interrupts: list[BaseException] = []
        cleanup_steps = (
            ("scheduler stop", self._scheduler.stop),
            ("scheduler clear_task", self._scheduler.clear_task),
            ("thread manager cleanup", self._thread_manager.cleanup),
        )
        for label, cleanup in cleanup_steps:
            try:
                cleanup()
            except Exception as exc:
                errors.append(exc)
            except BaseException as exc:
                if interrupts:
                    self._logger.error(
                        "%s during license orchestrator cleanup (%s) after %s;"
                        " the original %s is re-raised",
                        type(exc).__name__,
                        label,
                        type(interrupts[0]).__name__,
                        type(interrupts[0]).__name__,
                        exc_info=True,
                    )
                else:
                    interrupts.append(exc)
        self._callback_bridge = None
        self._event_publisher = None
        self._scheduler = None
        self._thread_manager = None
        if interrupts:
            for error in errors:
                self._logger.error(
                    LICENSE_ORCHESTRATOR_LOG_ERROR_IN_LICENSE_ORCHESTRATOR_CLEANUP_THE.format(
                        error_type=type(interrupts[0]).__name__, error=error
                    ),
                    exc_info=error,
                )
            raise interrupts[0]
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise license_orchestrator_cleanup_failed(errors)

    def _begin_operation(self) -> int:
        with self._operation_lock:
            self._operation_number += 1
            self._operation_in_progress = True
            return self._operation_number

    def _end_operation(self, operation_number: int) -> None:
        with self._operation_lock:
            if operation_number == self._operation_number:
                self._operation_in_progress = False

    def activate_license_async(
        self, license_key: str, callback: Callable[[bool, str], None]
    ) -> None:
        if self._operation_in_progress:
            callback(
                False,
                LICENSE_ORCHESTRATOR_MESSAGE_ANOTHER_LICENSE_OPERATION_IS_IN_PROGRESS,
            )
            return
        try:
            self._ensure_hwid()
        except HardwareIdentityError as exc:
            callback(False, self._handle_hwid_failure(exc))
            return
        operation_number = self._begin_operation()

        def operation() -> tuple[bool, str, Any]:
            result = self._activate_use_case.execute(license_key)
            if result.success:
                self._apply_result(result)
            return result.success, result.message, result.license_stored

        def on_main(success: bool, message: str, license_stored: bool | None) -> None:
            self._end_operation(operation_number)
            if success:
                self._event_publisher.publish_activated()
                self._unstored_license_told = False
            try:
                callback(success, message)
            finally:
                if success and not self._closed:
                    self._tell_unstored_license(license_stored)

        try:
            self._thread_manager.spawn_with_bridge(
                operation=operation,
                callback_bridge=self._callback_bridge,
                on_main_thread=on_main,
                error_prefix="activation",
                failure_message=LICENSE_ORCHESTRATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_ACTIVATION,
                on_undelivered=lambda: self._end_operation(operation_number),
            )
        except BaseException:
            self._end_operation(operation_number)
            raise

    def deactivate_license_async(self, callback: Callable[[bool, str], None]) -> None:
        if self._operation_in_progress:
            callback(
                False,
                LICENSE_ORCHESTRATOR_MESSAGE_ANOTHER_LICENSE_OPERATION_IS_IN_PROGRESS,
            )
            return
        operation_number = self._begin_operation()

        def operation() -> tuple[bool, str, bool]:
            result = self._deactivate_use_case.execute()
            if (
                result.success
                or result.operation_status == LicenseOperationStatus.NO_LICENSE
            ):
                self._apply_result(result)
            return result.success, result.message, result.license_file_kept

        def on_main(success: bool, message: str, license_file_kept: bool) -> None:
            self._end_operation(operation_number)
            if success:
                self._event_publisher.publish_license_lost()
            try:
                callback(success, message)
            finally:
                if license_file_kept and not self._closed:
                    self._event_publisher.publish_notice(message)

        try:
            self._thread_manager.spawn_with_bridge(
                operation=operation,
                callback_bridge=self._callback_bridge,
                on_main_thread=on_main,
                error_prefix="deactivation",
                failure_message=LICENSE_ORCHESTRATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_DEACTIVATION,
                on_undelivered=lambda: self._end_operation(operation_number),
            )
        except BaseException:
            self._end_operation(operation_number)
            raise

    def _startup_validate_license_async(
        self, callback: Callable[[bool, str], None]
    ) -> None:
        self._ensure_hwid()

        def operation() -> tuple[bool, str, LicenseOperationResultDto | None]:
            result = self._validate_use_case.execute()
            applied = self._apply_result(result)
            return result.success, result.message, result if applied else None

        def on_main(
            _s: bool, message: str, result: LicenseOperationResultDto | None
        ) -> None:
            if result is not None:
                self._publish_validation_outcome(
                    _s, message, result.license_status, result.license_stored
                )
            callback(_s, message)

        self._thread_manager.spawn_with_bridge(
            operation=operation,
            callback_bridge=self._callback_bridge,
            on_main_thread=on_main,
            error_prefix="startup license validation",
            failure_message=LICENSE_ORCHESTRATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_LICENSE_CHECK,
        )

    def has_valid_license(self) -> bool:
        if self._current_license_status == LicenseStatus.VALID:
            return self._model.has_valid_license()
        if self._current_license_status == LicenseStatus.GRACE:
            return self._model.can_use_offline_grace()
        return False

    def get_license_info(self) -> LicenseInfo:
        return LicenseInfo(
            has_license=self.has_valid_license(),
            status=(
                self._current_license_status.value
                if self._current_license_status
                else "no_license"
            ),
            expiry_date=(
                self._model.expiry_date.isoformat() if self._model.expiry_date else None
            ),
            license_key=self._model.license_key,
        )

    def get_view_model(self) -> LicenseViewModelDto:
        info = self.get_license_info()
        return LicenseViewModelDto(
            has_license=info.has_license,
            status=info.status or LICENSE_ORCHESTRATOR_MESSAGE_NO_ACTIVE_LICENSE,
            expiry_date=info.expiry_date,
            license_key=info.license_key,
            message=self._status_message,
            hardware_identity_available=(
                self._current_license_status != LicenseStatus.HWID_UNAVAILABLE
            ),
        )

    def _ensure_hwid(self) -> None:
        self._model.ensure_hwid()

    def _perform_periodic_validation(self) -> LicenseOperationResultDto | None:
        if self._closed:
            return None
        license_was_unread = self._model.load_unread_license()
        if not self._model.has_license():
            return None
        try:
            if license_was_unread and self._model.clear_if_invalid():
                return None
            self._model.require_canonical_hwid()
        except HardwareIdentityError as exc:
            message = self._hardware_identity_failure_message(exc)
            result = LicenseOperationResultDto(
                success=False,
                operation_status=LicenseOperationStatus.HWID_UNAVAILABLE,
                license_status=LicenseStatus.HWID_UNAVAILABLE,
                message=message,
            )
            self._apply_result(result)
            callback_bridge = self._callback_bridge
            if callback_bridge is not None:
                callback_bridge.dispatch(
                    self._publish_periodic_validation_outcome,
                    (
                        result.success,
                        result.message,
                        result.license_status,
                        result.license_stored,
                    ),
                )
            return result
        result = self._validate_use_case.execute()
        if not self._apply_result(result):
            return result
        callback_bridge = self._callback_bridge
        if callback_bridge is not None:
            callback_bridge.dispatch(
                self._publish_periodic_validation_outcome,
                (
                    result.success,
                    result.message,
                    result.license_status,
                    result.license_stored,
                ),
            )
        return result

    def _publish_periodic_validation_outcome(
        self, outcome: tuple[bool, str, LicenseStatus | None, bool]
    ) -> None:
        if self._closed:
            return
        self._publish_validation_outcome(*outcome)

    def _publish_validation_outcome(
        self,
        success: bool,
        message: str,
        license_status: LicenseStatus | None,
        license_stored: bool,
    ) -> None:
        if self._closed:
            return
        if success or (
            license_status == LicenseStatus.NETWORK_ERROR and self.has_valid_license()
        ):
            self._event_publisher.publish_activated()
            if success:
                self._tell_unstored_license(license_stored)
        elif license_status in (
            LicenseStatus.INVALID,
            LicenseStatus.EXPIRED,
            LicenseStatus.NETWORK_ERROR,
            LicenseStatus.HWID_UNAVAILABLE,
        ):
            self._event_publisher.publish_invalidated(message, license_status)

    def _tell_unstored_license(self, license_stored: bool) -> None:
        if license_stored:
            self._unstored_license_told = False
        elif not self._unstored_license_told:
            self._unstored_license_told = True
            self._event_publisher.publish_notice(
                LICENSE_ORCHESTRATOR_MESSAGE_THE_LICENSE_COULD_NOT_BE_STORED
            )

    def _apply_result(self, result: LicenseOperationResultDto) -> bool:
        if result.license_version is None:
            self._apply_status(result)
            return True
        with self._model.answer_to(result.license_version) as answer_counts:
            if answer_counts:
                self._apply_status(result)
            return answer_counts

    def _apply_status(self, result: LicenseOperationResultDto) -> None:
        self._status_message = (
            result.message
            if result.license_status == LicenseStatus.HWID_UNAVAILABLE
            else None
        )
        if result.license_status:
            if (
                result.license_status == LicenseStatus.NETWORK_ERROR
                and self._model.can_use_offline_grace()
            ):
                self._logger.warning(
                    LICENSE_ORCHESTRATOR_LOG_LICENSE_SERVER_UNAVAILABLE_USING_CACHED_LICENSE.format(
                        offline_grace_hours=self._model.offline_grace_hours
                    )
                )
                self._current_license_status = LicenseStatus.GRACE
            else:
                self._current_license_status = result.license_status
        elif result.operation_status == LicenseOperationStatus.NO_LICENSE:
            self._current_license_status = None
        elif result.operation_status == LicenseOperationStatus.SUCCESS:
            self._current_license_status = LicenseStatus.VALID
        else:
            self._current_license_status = LicenseStatus.INVALID

    def _handle_hwid_failure(self, exc: HardwareIdentityError) -> str:
        message = self._hardware_identity_failure_message(exc)
        self._current_license_status = LicenseStatus.HWID_UNAVAILABLE
        self._status_message = message
        self._event_publisher.publish_invalidated(
            message,
            LicenseStatus.HWID_UNAVAILABLE,
        )
        return message

    def _hardware_identity_failure_message(self, exc: HardwareIdentityError) -> str:
        message = LICENSE_ORCHESTRATOR_MESSAGE_THIS_COMPUTER_S_HARDWARE_IDENTITY_IS
        self._logger.error("Hardware identity validation failed: %s", exc)
        return message
