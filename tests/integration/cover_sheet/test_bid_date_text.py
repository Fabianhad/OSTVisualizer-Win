import datetime as dt
import json
import unittest

from PySide6.QtCore import QDate

from ost_visualizer.application.dtos.collaboration_dtos import ProjectWritePayload
from ost_visualizer.infrastructure.mdb.components.import_operations import (
    ImportOperationsMixin,
)
from ost_visualizer.infrastructure.parsers.ost_serializer import serialize_value
from ost_visualizer.presentation.dialogs.cover_sheet.dialog import CoverSheetDialog

_BID_DATE = dt.datetime(2026, 11, 20, 8, 30, 0)


class CoverSheetBidDateTextTests(unittest.TestCase):
    def test_cover_sheet_values_round_trip_through_the_readers_other_clients_use(self):
        values = {
            "bid_date": _BID_DATE,
            "job_name": "Captured",
            "bid_no": 7,
            "pages": [{"uid": "42", "width": 42.0}],
        }
        payload = ProjectWritePayload.from_values("save_cover_sheet", values)
        decoded = json.loads(payload.values_json)
        self.assertEqual(decoded["bid_date"], "2026 11 20 8 30 0")
        self.assertEqual(decoded["bid_date"], serialize_value(_BID_DATE))
        import_reader = object.__new__(ImportOperationsMixin)
        self.assertEqual(
            import_reader._convert_access_value(decoded["bid_date"], "datetime"),
            _BID_DATE,
        )
        self.assertEqual(
            CoverSheetDialog._parse_bid_date(decoded["bid_date"]),
            (QDate(2026, 11, 20), (8, 30, 0)),
        )
        self.assertEqual(
            {key: value for key, value in decoded.items() if key != "bid_date"},
            {
                "bid_no": 7,
                "job_name": "Captured",
                "pages": [{"uid": "42", "width": 42.0}],
            },
        )
        self.assertIs(values["bid_date"], _BID_DATE)


if __name__ == "__main__":
    unittest.main()
