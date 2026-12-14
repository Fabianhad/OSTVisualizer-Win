import math
import unittest
import uuid

import tests.integration.sql.test_collaboration_acceptance as acceptance
from ost_visualizer.application.dtos.collaboration_dtos import (
    ChangeOperation,
    CollaborationMutationType,
    DatabaseMutationRequest,
    MutationOutcomeStatus,
    ResourceRef,
)
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.infrastructure.sql.collaboration_store import SqlCollaborationStore
from ost_visualizer.infrastructure.sql.connection_manager import SqlConnectionRequest
from ost_visualizer.infrastructure.sql.remote_change_reader import SqlRemoteChangeReader
from ost_visualizer.infrastructure.sql.writer import SqlProjectWriter
from tests.helpers import skips
from tests.helpers.sql.integration_support import (
    DisposableSqlConfiguration,
    DisposableSqlDatabase,
)

_RECT = (12.5, -7.25, 610.0, 455.5)
_ROTATION = math.radians(1.75)
_DESKEW = -0.004


@skips.requires_sql_integration
class OverlayPlacementCollaborationTests(unittest.TestCase):
    """An overlay alignment saved by one SQL session reaches the other session
    through the change feed with the rect, rotation and size flag intact."""

    def test_an_alignment_reaches_the_second_session_through_the_feed(self):
        configuration = DisposableSqlConfiguration.from_environment()
        acceptance._require_marked_server(configuration)
        with DisposableSqlDatabase(configuration) as database:
            client = acceptance.SqlCollaborationIntegrationTests._create_test_client(
                database, configuration, "ALIGN"
            )
            self.addCleanup(
                acceptance.SqlCollaborationIntegrationTests._drop_test_login,
                *client[3:],
            )
            descriptor, registry, credentials = client[:3]
            with (
                database.connections.connection(
                    SqlConnectionRequest(
                        database.location, password=configuration.password
                    ),
                    autocommit=True,
                ) as lease,
                lease.cursor() as cursor,
            ):
                cursor.execute(
                    "INSERT INTO [dbo].[Bids] OUTPUT INSERTED.[UID] DEFAULT VALUES"
                )
                bid_uid = int(cursor.fetchone()[0])
                cursor.execute(
                    "INSERT INTO [dbo].[BidPages] ([BidUID], [OverlayRect], "
                    "[OverlayRotation], [OverlayResized]) OUTPUT INSERTED.[UID] "
                    "VALUES (?, ?, ?, ?)",
                    bid_uid,
                    "0,0,600,450",
                    0.0,
                    "0",
                )
                page_uid = int(cursor.fetchone()[0])
            store = SqlCollaborationStore(
                registry,
                credentials,
                SqlRemoteChangeReader(registry, credentials, database.connections),
                database.connections,
            )
            sessions = tuple(
                store.start_session(
                    descriptor.database_id,
                    str(uuid.uuid4()),
                    str(uuid.uuid4()),
                    f"align-client-{number}",
                    "test-machine",
                    "integration-test",
                )
                for number in (1, 2)
            )
            try:
                baseline = min(row.last_acknowledged_version for row in sessions)
                session_registry = DatabaseSessionRegistry()
                session_registry.register(
                    descriptor.database_id, sessions[0].session_id
                )
                writer = SqlProjectWriter(
                    registry, credentials, session_registry, database.connections
                )
                page = ResourceRef("page", str(page_uid), bid_uid)
                lock = store.acquire_locks(
                    descriptor.database_id,
                    sessions[0].session_id,
                    (page,),
                    "overlay alignment",
                )[0]
                session_registry.register_lock(
                    descriptor.database_id, lock.resource, lock.lock_token
                )

                def mutate(recorder):
                    saved = writer.save_page_overlay_placement(
                        descriptor.database_id,
                        str(page_uid),
                        _RECT,
                        _ROTATION,
                        True,
                        _DESKEW,
                    )
                    recorder.record(page, ChangeOperation.UPDATE)
                    return saved

                operation_id = str(uuid.uuid4())
                try:
                    result = writer.execute(
                        DatabaseMutationRequest(
                            database_id=descriptor.database_id,
                            session_id=sessions[0].session_id,
                            operation_id=operation_id,
                            mutation_type=(
                                CollaborationMutationType.PAGE_SETTINGS.value
                            ),
                            request_hash="c" * 64,
                            resources=(page,),
                            required_lock_tokens=session_registry.lock_tokens(
                                descriptor.database_id, (page,)
                            ),
                        ),
                        mutate,
                    )
                finally:
                    session_registry.remove_lock(descriptor.database_id, page)
                    store.release_lock(
                        descriptor.database_id,
                        sessions[0].session_id,
                        lock.lock_token,
                    )
                self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
                self.assertTrue(result.value)
                remote = store.poll_changes(
                    descriptor.database_id, baseline, 100, sessions[1].session_id
                )
                self.assertIn(
                    operation_id,
                    {
                        change.transaction_id
                        for change in remote.remote_batch.batch.changes
                    },
                )
                info = remote.remote_batch.bid_data_by_bid[bid_uid].bid_pages[
                    str(page_uid)
                ]
                for actual, expected in zip(info.overlay_rect, _RECT, strict=False):
                    self.assertAlmostEqual(actual, expected, places=6)
                self.assertAlmostEqual(info.overlay_rotation, _ROTATION, places=12)
                self.assertTrue(info.overlay_resized)
                self.assertAlmostEqual(info.deskew_rotation_overlay, _DESKEW, places=12)
            finally:
                for session in sessions:
                    store.close_session(
                        descriptor.database_id,
                        session.session_id,
                        "integration-test-complete",
                    )


if __name__ == "__main__":
    unittest.main()
