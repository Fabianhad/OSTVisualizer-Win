"""The batch layer delete is one Access transaction: the real MdbWriter
nested connection rolls every earlier delete back when a member is refused.
In-memory SQLite stands in for the Access file; no real database is opened."""

import logging
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ost_visualizer.application.services.database_concurrency_token_service import (
    DatabaseConcurrencyTokenService,
)
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.application.services.local_draft_registry import (
    LocalDraftRegistry,
)
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteService,
)
from ost_visualizer.application.use_cases.project.delete_layer_use_case import (
    DeleteLayerUseCase,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.infrastructure.database.bid_owned_identity import (
    IncoherentBidOwnedScopeError,
)
from tests.integration.persistence.test_condition_duplicate_transaction import (
    _TransactionWriter,
)


class LayerBatchDeleteTransactionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(
            """
            CREATE TABLE Bids (UID INTEGER PRIMARY KEY);
            INSERT INTO Bids VALUES (7);
            CREATE TABLE BidLayers (UID INTEGER PRIMARY KEY, BidUID INTEGER,
                Name TEXT, Sequence INTEGER, IsTemplate INTEGER, IsLocked INTEGER);
            INSERT INTO BidLayers VALUES (30, 7, 'Walls', 1, 0, 0),
                (31, 7, 'Doors', 2, 0, 0), (32, 7, 'Roof', 3, 0, 0),
                (33, 7, 'Locked', 4, 0, -1),
                (40, NULL, 'Comments', 1, -1, -1);
            """
        )
        self.writer = _TransactionWriter(self.db)
        service = ProjectWriteService.__new__(ProjectWriteService)
        service._project_data = SimpleNamespace(
            get_current_bid_ref=lambda: BidRef("database", "7"),
            find_listed_name=lambda *_args, **_kwargs: None,
            find_listed_file=lambda _path: None,
        )
        service._delete_layer = DeleteLayerUseCase(self.writer)
        service._mutation_executor = self.writer
        service._bid_write_guard = Mock()
        service._bid_write_guard.blocks_active_locked_bid_write.return_value = False
        service._database_capability_service = Mock()
        service._database_capability_service.is_editable.return_value = True
        service._session_registry = DatabaseSessionRegistry()
        reader = Mock()
        reader.read_bid_versions.return_value = {}
        reader.read_database_versions.return_value = {}
        service._concurrency_tokens = DatabaseConcurrencyTokenService(
            reader, LocalDraftRegistry()
        )
        service.logger = logging.getLogger(__name__)
        service._event_bus = Mock()
        service._reload_database = Mock(return_value=True)
        self.service = service

    def layers(self):
        return self.db.execute(
            "SELECT UID, Sequence FROM BidLayers WHERE BidUID = 7 ORDER BY UID"
        ).fetchall()

    def test_a_refused_member_rolls_the_whole_batch_back(self):
        result = self.service.delete_layers("database", ["30", "33", "32"])
        self.assertFalse(result)
        self.assertEqual(result.succeeded_uids, [])
        self.assertEqual(result.failed_uids, ["30", "33", "32"])
        self.assertEqual(self.layers(), [(30, 1), (31, 2), (32, 3), (33, 4)])
        self.assertGreaterEqual(self.writer.connection.rollbacks, 1)
        self.service._reload_database.assert_not_called()

    def test_a_writer_error_mid_batch_rolls_back_and_reaches_the_caller(self):

        with self.assertRaises(IncoherentBidOwnedScopeError):
            self.service.delete_layers("database", ["30", "40"])
        self.assertEqual(self.layers(), [(30, 1), (31, 2), (32, 3), (33, 4)])
        self.service._reload_database.assert_not_called()

    def test_a_clean_batch_deletes_every_layer_in_one_transaction(self):
        result = self.service.delete_layers("database", ["30", "32"])
        self.assertTrue(result)
        self.assertEqual(self.layers(), [(31, 1), (33, 2)])
        self.assertEqual(self.writer.connection.commits, 1)
        self.service._reload_database.assert_called_once_with("database")
