from typing import Protocol

from ...domain.dtos.raw_bid_data_dto import RawBidData
from ...shared.texts import EXPORT_SERVICE_LABEL_BID
from ..dtos.export_dto import ExportProgressCallback, ExportResultDto


class IOspExporter(Protocol):
    def export(
        self,
        raw_data: RawBidData,
        output_file: str,
        bid_name: str = EXPORT_SERVICE_LABEL_BID,
        on_progress: ExportProgressCallback | None = None,
    ) -> ExportResultDto: ...
