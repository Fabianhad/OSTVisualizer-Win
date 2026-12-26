import logging
from collections.abc import Callable
from typing import Protocol

from ...domain.entities.identity_refs import BidRef
from ...domain.services.file_error_reasons import describe_failure
from ...domain.services.project_data_service import ProjectDataService
from ...shared.texts import (
    PROJECT_OPERATIONS_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING,
    PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_BID_COULD_NOT_BE_OPENED,
    PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_SQL_BID_COULD_NOT_BE,
)
from ..use_cases.project.load_bid_use_case import PreparedBidLoad
from ..utils.user_text import shared_user_text
from .navigation_load_service import NavigationLoadService, NavigationLoadState


def bid_open_failure_message(error: BaseException) -> str:
    unread = shared_user_text(error)
    if unread:
        return PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_BID_COULD_NOT_BE_OPENED.format(
            reason=unread
        )
    return describe_failure(
        error,
        PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_BID_COULD_NOT_BE_OPENED,
        PROJECT_OPERATIONS_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING,
    )


class ILoadFileUseCase(Protocol):
    last_error: str | None

    def execute(self, file_path: str) -> bool: ...


class ILoadBidUseCase(Protocol):
    def execute(self, bid_ref: BidRef) -> bool: ...
    def prepare(self, bid_ref: BidRef) -> PreparedBidLoad: ...
    def apply_prepared(self, bid_ref: BidRef, result: PreparedBidLoad) -> bool: ...


class ProjectOperationsService:
    def __init__(
        self,
        data_service: ProjectDataService,
        navigation_loader: NavigationLoadService,
        logger: logging.Logger | None = None,
    ) -> None:
        self.data_service = data_service
        self._navigation_loader = navigation_loader
        self.logger = logger or logging.getLogger(__name__)
        self._load_file_use_case: ILoadFileUseCase | None = None
        self._unload_file_handler: Callable[[str | None], bool] | None = None
        self._load_bid_use_case: ILoadBidUseCase | None = None
        self._reload_database_handler: Callable[[str | None], bool] | None = None
        self.last_error: str = ""

    def configure_use_cases(
        self,
        load_file_use_case: ILoadFileUseCase,
        unload_file_handler: Callable[[str | None], bool],
        load_bid_use_case: ILoadBidUseCase,
        reload_database_handler: Callable[[str | None], bool],
    ) -> None:
        self._load_file_use_case = load_file_use_case
        self._unload_file_handler = unload_file_handler
        self._load_bid_use_case = load_bid_use_case
        self._reload_database_handler = reload_database_handler

    def load_file(self, file_path: str) -> bool:
        self.last_error = ""
        use_case = self._require_handler(
            self._load_file_use_case, "LoadFileUseCase is not configured"
        )
        success = use_case.execute(file_path)
        self.last_error = use_case.last_error or ""
        return success

    def unload_file(self, file_path: str | None = None) -> bool:
        handler = self._require_handler(
            self._unload_file_handler, "UnloadFileUseCase is not configured"
        )
        return handler(file_path)

    def request_load_bid(
        self,
        bid_ref: BidRef,
        completion: Callable[[bool, str], None],
    ) -> bool:
        use_case = self._require_handler(
            self._load_bid_use_case, "LoadBidUseCase is not configured"
        )
        if not self._navigation_loader.uses_background_reads(bid_ref.file_path):
            try:
                success = bool(use_case.execute(bid_ref))
            except Exception as exc:
                self.logger.exception("Failed to load bid %s", bid_ref.bid_uid)
                completion(False, bid_open_failure_message(exc))
            else:
                completion(success, "")
            return False

        def prepared(result) -> None:
            if result.state != NavigationLoadState.READY or result.value is None:
                completion(
                    False,
                    result.message
                    or PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_SQL_BID_COULD_NOT_BE,
                )
                return
            try:
                success = bool(use_case.apply_prepared(bid_ref, result.value))
            except Exception as exc:
                self.logger.exception("Failed to project the SQL bid navigation result")
                completion(False, bid_open_failure_message(exc))
                return
            completion(
                success,
                (
                    ""
                    if success
                    else PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_SQL_BID_COULD_NOT_BE
                ),
            )

        self._navigation_loader.submit(
            bid_ref.file_path,
            bid_ref.bid_uid,
            lambda: use_case.prepare(bid_ref),
            prepared,
        )
        return True

    def cancel_navigation_load(self, database_id: str = "") -> None:
        self._navigation_loader.cancel(database_id)

    def navigation_load_in_progress(self) -> bool:
        return self._navigation_loader.state().state == NavigationLoadState.LOADING

    def reload_database(self, file_path: str | None = None) -> bool:
        handler = self._require_handler(
            self._reload_database_handler,
            "ReloadDatabaseUseCase is not configured",
        )
        return handler(file_path)

    @staticmethod
    def _require_handler(handler: Callable | None, message: str) -> Callable:
        if handler is None:
            raise RuntimeError(message)
        return handler
