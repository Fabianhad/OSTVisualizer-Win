import logging
from collections.abc import Callable

from ...domain.entities.area import BidArea
from ...domain.entities.cdn_type import CdnType
from ...domain.entities.condition import Condition
from ...domain.entities.condition_folder import BidConditionFolder
from ...domain.entities.cover_sheet import (
    CoverSheetData,
    JobStatus,
    resolve_bid_status_lock,
)
from ...domain.entities.employee import Employee, PayClass
from ...domain.entities.layer import (
    BidLayer,
    is_comments_layer_name,
    merge_layers_for_bid,
)
from ...domain.services.dimension_format_service import (
    display_to_inches as _display_to_inches,
    inches_to_display as _inches_to_display,
)
from ...domain.services.uom_service import (
    get_quantity_options_for_type as _get_quantity_options_for_type,
    get_uom_label as _get_uom_label,
    get_valid_uoms_for_calc_type as _get_valid_uoms_for_calc_type,
)
from ...shared.texts import (
    PROJECT_READ_SERVICE_LOG_JOB_STATUS_OF_A_BID_IN,
    PROJECT_READ_SERVICE_MESSAGE_THE_BID_AREAS_COULD_NOT_BE_READ,
    PROJECT_READ_SERVICE_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE_READ,
    PROJECT_READ_SERVICE_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE_READ,
)
from ..events.app_events import AppEvents
from ..interfaces.i_event_bus import IEventBus
from ..interfaces.i_mdb_reader import IMdbReader


class ProjectReadService:
    def __init__(
        self,
        mdb_reader: IMdbReader,
        logger: logging.Logger | None = None,
        event_bus: IEventBus | None = None,
    ):
        self._reader = mdb_reader
        self._event_bus = event_bus
        self.logger = logger or logging.getLogger(__name__)

    def _report_unread_list(self, message: str) -> None:
        if self._event_bus is not None:
            self._event_bus.publish(AppEvents.STATUS_NOTICE, message=message)

    def read_bid_layers(self, file_path: str, bid_uid: str) -> list[BidLayer] | None:
        return self._read_layers(
            self._reader.get_bid_layers_for_sidebar, file_path, bid_uid
        )

    def read_bid_layers_to_edit(
        self, file_path: str, bid_uid: str
    ) -> list[BidLayer] | None:
        return self._read_layers(
            self._reader.get_bid_layers_to_edit, file_path, bid_uid
        )

    def _read_layers(
        self, read: Callable, file_path: str, bid_uid: str
    ) -> list[BidLayer] | None:
        try:
            all_layers = read(file_path, bid_uid)
        except Exception:
            self.logger.warning("Failed to load bid layers", exc_info=True)
            return None
        return [
            layer
            for layer in merge_layers_for_bid(all_layers)
            if not is_comments_layer_name(layer.name)
        ]

    def get_condition_family(
        self, file_path: str, bid_uid: str
    ) -> tuple[dict[str, Condition], dict[str, BidConditionFolder]]:
        return self._reader.get_condition_family(file_path, bid_uid)

    def get_default_layers(self, file_path: str) -> list[BidLayer] | None:
        try:
            return self._reader.get_default_layers(file_path)
        except Exception:
            self.logger.warning("Failed to load default layers", exc_info=True)
            return None

    def read_cdn_types(self, file_path: str) -> dict[str, CdnType] | None:
        try:
            return self._reader.get_cdn_types(file_path)
        except Exception:
            self.logger.warning("Failed to load CdnTypes", exc_info=True)
            return None

    def get_job_statuses(self, file_path: str) -> list[JobStatus] | None:
        job_statuses = self.read_job_statuses(file_path)
        if job_statuses is None:
            self._report_unread_list(
                PROJECT_READ_SERVICE_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE_READ
            )
        return job_statuses

    def read_job_statuses(self, file_path: str) -> list[JobStatus] | None:
        try:
            return self._reader.get_job_statuses(file_path)
        except Exception:
            self.logger.warning("Failed to load job statuses", exc_info=True)
            return None

    def is_bid_locked(self, file_path: str, bid_status_uid: str | None) -> bool:
        if bid_status_uid is None or bid_status_uid == "":
            return False
        locked = resolve_bid_status_lock(
            self.read_job_statuses(file_path) or [], bid_status_uid
        )
        if locked is not None:
            return locked
        self.logger.warning(
            PROJECT_READ_SERVICE_LOG_JOB_STATUS_OF_A_BID_IN.format(
                bid_status_uid=bid_status_uid, file_path=file_path
            )
        )
        return True

    def get_cover_sheet_data(
        self, file_path: str, bid_uid: str
    ) -> CoverSheetData | None:
        try:
            return self._reader.get_cover_sheet_data(file_path, bid_uid)
        except Exception:
            self.logger.warning("Failed to load cover sheet data", exc_info=True)
            return None

    def get_master_data_uids_in_use(self, file_path: str, kind: str) -> set[str]:
        return self._reader.get_master_data_uids_in_use(file_path, kind)

    def get_employee_uids_in_use(self, file_path: str) -> set:
        try:
            return self._reader.get_employee_uids_in_use(file_path)
        except Exception:
            self.logger.warning("Failed to load employee UIDs", exc_info=True)
            return set()

    def get_condition_type_uids_in_use(self, file_path: str) -> set:
        return self._reader.get_condition_type_uids_in_use(file_path)

    def get_layer_uids_in_use(self, file_path: str, bid_uid: str) -> set:
        return self._reader.get_layer_uids_in_use(file_path, bid_uid)

    def get_employees_and_pay_classes(
        self, file_path: str
    ) -> tuple[list[Employee], list[PayClass]] | None:
        employees_and_pay_classes = self.read_employees_and_pay_classes(file_path)
        if employees_and_pay_classes is None:
            self._report_unread_list(
                PROJECT_READ_SERVICE_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE_READ
            )
        return employees_and_pay_classes

    def read_employees_and_pay_classes(
        self, file_path: str
    ) -> tuple[list[Employee], list[PayClass]] | None:
        try:
            return self._reader.get_employees_and_pay_classes(file_path)
        except Exception:
            self.logger.warning("Failed to load employees", exc_info=True)
            return None

    def get_bid_areas(self, file_path: str, bid_uid: str) -> list[BidArea] | None:
        return self._read_areas(self._reader.get_bid_areas, file_path, bid_uid)

    def read_bid_areas(self, file_path: str, bid_uid: str) -> list[BidArea] | None:
        try:
            return self._reader.get_bid_areas(file_path, bid_uid)
        except Exception:
            self.logger.warning("Failed to load bid areas", exc_info=True)
            return None

    def get_bid_areas_to_edit(
        self, file_path: str, bid_uid: str
    ) -> list[BidArea] | None:
        return self._read_areas(self._reader.get_area_family, file_path, bid_uid)

    def _read_areas(
        self, read: Callable, file_path: str, bid_uid: str
    ) -> list[BidArea] | None:
        try:
            return read(file_path, bid_uid)
        except Exception:
            self.logger.warning("Failed to load bid areas", exc_info=True)
            self._report_unread_list(
                PROJECT_READ_SERVICE_MESSAGE_THE_BID_AREAS_COULD_NOT_BE_READ
            )
            return None

    def get_area_family(self, file_path: str, bid_uid: str) -> list[BidArea]:
        return self._reader.get_area_family(file_path, bid_uid)

    def get_settings_defaults(self, file_path: str) -> dict | None:
        try:
            return self._reader.get_settings_defaults(file_path)
        except Exception:
            self.logger.warning("Failed to load settings defaults", exc_info=True)
            return None

    def get_pages_with_takeoffs(self, file_path: str, bid_uid: str) -> set:
        try:
            return self._reader.get_pages_with_takeoffs(file_path, bid_uid)
        except Exception:
            self.logger.warning("Failed to load pages with takeoffs", exc_info=True)
            return set()

    def get_pages_with_delete_content(self, file_path: str, bid_uid: str) -> set | None:
        try:
            return self._reader.get_pages_with_delete_content(file_path, bid_uid)
        except Exception:
            self.logger.warning(
                "Failed to load pages with delete-sensitive content", exc_info=True
            )
            return None

    @staticmethod
    def get_uom_label(uom_code: int) -> str:
        return _get_uom_label(uom_code)

    @staticmethod
    def get_quantity_options_for_type(condition_type: int) -> list:
        return _get_quantity_options_for_type(condition_type)

    @staticmethod
    def get_valid_uoms_for_calc_type(calc_type: int, metric: bool = False) -> list:
        return _get_valid_uoms_for_calc_type(calc_type, metric)

    @staticmethod
    def display_to_inches(text: str, metric: bool = False) -> float | None:
        return _display_to_inches(text, metric)

    @staticmethod
    def inches_to_display(inches: float, metric: bool = False) -> str:
        return _inches_to_display(inches, metric)
