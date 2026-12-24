import dataclasses
import datetime as dt
import enum
import hashlib
import json
import unittest
from dataclasses import replace
from decimal import Decimal
from functools import partial

from PySide6.QtCore import QDate

from ost_visualizer.application.dtos import collaboration_dtos
from ost_visualizer.application.dtos.collaboration_dtos import (
    ChangeOperation,
    CollaborationMutationType,
    ConcurrencyToken,
    DatabaseChange,
    DatabaseChangeBatch,
    DatabaseChangePollResult,
    DatabaseMutationRequest,
    DatabaseMutationResult,
    DurableOperationResult,
    EditLeaseHandle,
    EditLeaseLoss,
    EditLeaseResult,
    HydratedDatabaseChangeBatch,
    LockHolder,
    MutationExecutionResult,
    MutationOutcomeStatus,
    MutationRejectionReason,
    PageSettingsPayload,
    PendingMutationState,
    PendingSqlOperationRecord,
    PlanGeometryPayload,
    PlanItemsDeletePayload,
    PlanItemsPastePayload,
    PlanPropertyPayload,
    ProjectImportPayload,
    ProjectWritePayload,
    QueuedMutationRequest,
    QueuedMutationResult,
    ReconciliationFailureKind,
    ReconciliationResult,
    ResourceRef,
    SynchronizationConflict,
    canonical_mutation_payload,
    canonical_mutation_request_hash,
    is_queued_takeoff_preview_uid,
    lock_holder_message,
    ordered_lock_resources,
    queued_takeoff_preview_uid,
    rejection_reason_message,
    replaced_bid_content_families,
    resource_lock_sort_key,
    session_identities_equal,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.infrastructure.mdb.components.import_operations import (
    ImportOperationsMixin,
)
from ost_visualizer.infrastructure.parsers.ost_serializer import serialize_value
from ost_visualizer.presentation.dialogs.cover_sheet.dialog import CoverSheetDialog
from ost_visualizer.shared.texts import (
    COLLABORATION_DTOS_MESSAGE_THE_ACTIVE_BID_IS_LOCKED,
)

OPERATION_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER_OPERATION_ID = "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"


def _request(
    *,
    operation_id: str | None = None,
    resource_id: str = "10",
) -> QueuedMutationRequest:
    return QueuedMutationRequest(
        database_id="database",
        operation_id=operation_id or OPERATION_ID,
        mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
        owning_surface="main-plan",
        resources=(ResourceRef("takeoff", resource_id, 1),),
        dependency_resources=(ResourceRef("page", "20", 1),),
        bid_uid=1,
        page_uid="20",
        payload={"positions": [(resource_id, [1.0, 2.0])]},
    )


class QueuedMutationRequestTests(unittest.TestCase):
    def test_request_normalizes_identity_resources_and_hash(self):
        operation_id = OPERATION_ID.upper()
        resource = ResourceRef("takeoff", "10", 1)
        dependency = ResourceRef("page", "20", 1)
        request = QueuedMutationRequest(
            database_id="database",
            operation_id=operation_id,
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            owning_surface="main-plan",
            resources=(resource, resource),
            dependency_resources=(dependency, dependency),
            payload={"b": [2, 1], "a": True},
        )
        self.assertEqual(request.operation_id, OPERATION_ID)
        self.assertEqual(request.resources, (resource,))
        self.assertEqual(request.dependency_resources, (dependency,))
        self.assertEqual(
            request.request_hash,
            "8f782eaaaafe8667389e029940b4bd2b8da59755d0c1c3a061ffef26a9cfcc3d",
        )
        self.assertNotEqual(
            replace(request, payload={"a": True, "b": [1, 2]}).request_hash,
            request.request_hash,
        )

    def test_request_rejects_non_uuid(self):
        with self.assertRaises(ValueError):
            _request(operation_id="not-a-uuid")

    def test_canonical_hash_encodes_typed_values_and_rejects_nonfinite_or_unsupported_data(
        self,
    ):
        payload = {
            "values": {2, 1},
            "bytes": b"\x00\xff",
            "resources": (ResourceRef("condition", "42", 8),),
        }
        expected_wire = (
            b'{"bytes":{"bytes":"00ff"},"resources":'
            b'[{"bid_uid":8,"resource_id":"42","resource_type":"condition"}],'
            b'"values":[1,2]}'
        )
        self.assertEqual(
            canonical_mutation_request_hash(payload),
            hashlib.sha256(expected_wire).hexdigest(),
        )
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                canonical_mutation_request_hash({"nested": [value]})
        with self.assertRaisesRegex(TypeError, "Unsupported collaboration"):
            canonical_mutation_request_hash({"value": object()})

    def test_request_lease_must_own_database_surface_and_exact_bid_resource(self):
        request = _request()
        handle = EditLeaseHandle(
            database_id=request.database_id,
            draft_id="draft",
            runtime_generation=1,
            operation_id="edit",
            owning_surface=request.owning_surface,
            resources=request.resources,
        )
        owned = replace(request, edit_lease_handle=handle)
        self.assertIs(owned.edit_lease_handle, handle)
        for foreign in (
            replace(handle, database_id="other-db"),
            replace(handle, owning_surface="detached"),
            replace(handle, resources=(ResourceRef("takeoff", "10", 2),)),
            replace(handle, resources=(ResourceRef("takeoff", "other", 1),)),
        ):
            with (
                self.subTest(foreign=foreign),
                self.assertRaisesRegex(ValueError, "own its affected resources"),
            ):
                replace(request, edit_lease_handle=foreign)


class CollaborationDtosCollaborationTests(unittest.TestCase):
    def test_edit_lease_result_rejects_incomplete_ownership_state(self):
        resource = ResourceRef("condition", "42", 8)
        handle = EditLeaseHandle(
            database_id="database",
            draft_id="draft",
            runtime_generation=1,
            operation_id="edit-condition",
            owning_surface="test",
            resources=(resource,),
        )
        with self.assertRaisesRegex(ValueError, "handle"):
            EditLeaseResult(True)
        with self.assertRaisesRegex(ValueError, "handle"):
            EditLeaseResult(False, handle=handle)
        self.assertIs(EditLeaseResult(True, handle=handle).handle, handle)
        denied = EditLeaseResult(False, message="Locked")
        self.assertFalse(denied.granted)
        self.assertEqual(denied.message, "Locked")

    def test_resource_reference_order_handles_optional_bid_context(self):
        context_free = ResourceRef("condition", "42")
        bid_scoped = ResourceRef("condition", "42", 8)
        self.assertEqual(
            sorted((bid_scoped, context_free)),
            [context_free, bid_scoped],
        )
        self.assertLess(context_free, bid_scoped)

    def test_session_identity_comparison_normalizes_uuid_text(self):
        self.assertTrue(
            session_identities_equal(
                "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
                "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            )
        )
        self.assertFalse(session_identities_equal("session-a", "session-b"))
        self.assertFalse(session_identities_equal("session-a", "SESSION-A"))
        self.assertFalse(session_identities_equal(None, None))
        self.assertFalse(session_identities_equal("session-a", "session-a"))
        self.assertFalse(session_identities_equal(OPERATION_ID, OTHER_OPERATION_ID))

    def test_queued_mutation_result_requires_current_keyword_shape(self):
        with self.assertRaises(TypeError):
            QueuedMutationResult("database", 1, "operation", True)
        result = QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=OPERATION_ID,
            outcome_status=MutationOutcomeStatus.COMMITTED,
        )
        self.assertEqual(result.operation_id, OPERATION_ID)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertTrue(result.commit_attempted)

    def test_lease_loss_event_requires_the_typed_loss_payload(self):
        with self.assertRaises(TypeError):
            AppEvents.EDIT_LEASE_LOST()
        loss = EditLeaseLoss(
            database_id="database",
            draft_id="draft",
            runtime_generation=1,
            operation_id="edit-condition",
            owning_surface="test",
            resources=(ResourceRef("condition", "42", 8),),
            reason="trust-lost",
        )
        self.assertIs(AppEvents.EDIT_LEASE_LOST(loss).loss, loss)


class CollaborationPayloadContractTests(unittest.TestCase):
    def test_project_import_payload_is_typed_and_request_hash_is_stable(self):
        payload = ProjectImportPayload(
            source_path="C:/imports/project.ost",
            source_kind="ost",
            source_size=123,
            source_modified_ns=456,
            target_project_uid="9",
        )
        first = QueuedMutationRequest(
            database_id="database",
            operation_id=OPERATION_ID,
            mutation_type=CollaborationMutationType.PROJECT_IMPORT,
            owning_surface="project-import",
            resources=(ResourceRef("project_bids", "9"),),
            payload=payload,
        )
        second = replace(first, operation_id=OTHER_OPERATION_ID)
        self.assertEqual(first.request_hash, second.request_hash)
        self.assertNotEqual(first.operation_id, second.operation_id)
        changed = replace(first, payload=replace(payload, source_size=124))
        self.assertNotEqual(first.request_hash, changed.request_hash)
        with self.assertRaisesRegex(ValueError, "OST or OSP"):
            replace(payload, source_kind="zip")

    def test_property_and_page_payloads_canonicalize_updates(self):
        updates = [["10", {"FontSize": 12, "FontName": "Arial"}]]
        first = PlanPropertyPayload.from_updates("takeoff_text", updates)
        second = PlanPropertyPayload.from_updates(
            "takeoff_text",
            [["10", {"FontName": "Arial", "FontSize": 12}]],
        )
        page = PageSettingsPayload.from_updates("scale", [["20", 1.0, 96.0]])
        self.assertEqual(first, second)
        expected = [["10", {"FontName": "Arial", "FontSize": 12}]]
        self.assertEqual(first.decoded_updates(), expected)
        self.assertEqual(page.decoded_updates(), [["20", 1.0, 96.0]])
        updates[0][1]["FontSize"] = 999
        returned = first.decoded_updates()
        returned[0][1]["FontName"] = "Changed"
        self.assertEqual(first.decoded_updates(), expected)

    def test_project_write_payload_is_typed_and_canonical(self):
        first = ProjectWritePayload.from_values(
            "rename_layer", {"name": "Coordination", "layer_uid": "10"}
        )
        second = ProjectWritePayload.from_values(
            "rename_layer", {"layer_uid": "10", "name": "Coordination"}
        )
        self.assertEqual(first, second)
        self.assertEqual(
            json.loads(first.values_json),
            {"layer_uid": "10", "name": "Coordination"},
        )
        with self.assertRaisesRegex(ValueError, "Unsupported queued project write"):
            ProjectWritePayload.from_values("unsupported_write", {})

    def test_sql_selected_page_is_not_a_collaboration_mutation_payload(self):
        with self.assertRaisesRegex(ValueError, "Unsupported page setting"):
            PageSettingsPayload.from_updates(
                "bid_selected_page",
                [["8", "22"]],
            )

    def test_database_request_requires_canonical_identity_and_hash(self):
        operation_id = OPERATION_ID
        request = DatabaseMutationRequest(
            database_id="database",
            session_id="session",
            operation_id=operation_id,
            mutation_type=CollaborationMutationType.PROJECT_WRITE.value,
            request_hash="a" * 64,
            resources=(ResourceRef("takeoff", "10", 1),),
        )
        self.assertEqual(request.operation_id, operation_id)
        self.assertEqual(request.request_hash, "a" * 64)
        with self.assertRaises(TypeError):
            DatabaseMutationRequest(database_id="database", session_id="session")
        with self.assertRaisesRegex(ValueError, "result format version 1"):
            DatabaseMutationRequest(
                database_id="database",
                session_id="session",
                operation_id=OPERATION_ID,
                mutation_type=CollaborationMutationType.PROJECT_WRITE.value,
                request_hash="a" * 64,
                result_format_version=2,
            )
        with self.assertRaisesRegex(ValueError, "types must be canonical"):
            DatabaseMutationRequest(
                database_id="database",
                session_id="session",
                operation_id=OPERATION_ID,
                mutation_type="old_project_write",
                request_hash="a" * 64,
            )

    def test_queued_request_rejects_noncanonical_payload_format(self):
        with self.assertRaisesRegex(ValueError, "payload format version 1"):
            QueuedMutationRequest(
                database_id="database",
                operation_id=OPERATION_ID,
                mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
                owning_surface="main-plan",
                resources=(ResourceRef("takeoff", "10", 1),),
                payload_format_version=2,
            )


class PlanPropertyOwnershipTests(unittest.TestCase):
    def test_external_parent_bindings_reject_incomplete_or_ambiguous_sources(self):
        valid = PlanItemsPastePayload(
            source_bid_uid="7",
            destination_bid_uid="7",
            takeoff_source_uids=("10",),
            takeoff_specs=(
                InsertTakeoffSpec("30", "20", "1", [0, 0, 1, 1], parent_uid="10"),
            ),
            takeoff_external_parent_sources=("10",),
        )
        self.assertEqual(valid.takeoff_external_parent_sources, ("10",))
        for sources, parent_uid in (
            (("missing",), "10"),
            (("10", "10"), "10"),
            (("10",), "0"),
        ):
            with (
                self.subTest(sources=sources, parent_uid=parent_uid),
                self.assertRaises(ValueError),
            ):
                PlanItemsPastePayload(
                    source_bid_uid="7",
                    destination_bid_uid="7",
                    takeoff_source_uids=("10",),
                    takeoff_specs=(
                        InsertTakeoffSpec(
                            "30", "20", "1", [0, 0, 1, 1], parent_uid=parent_uid
                        ),
                    ),
                    takeoff_external_parent_sources=sources,
                )


class ResourceRefContractTests(unittest.TestCase):
    def test_type_and_id_length_boundaries_and_unknown_types(self):
        ResourceRef("condition", "x" * 128)
        for resource_type, resource_id in (
            ("", "1"),
            ("condition", ""),
            ("condition", "x" * 129),
            ("c" * 65, "1"),
        ):
            with (
                self.subTest(
                    resource_type=resource_type[:8], id_length=len(resource_id)
                ),
                self.assertRaises(ValueError),
            ):
                ResourceRef(resource_type, resource_id)
        with self.assertRaisesRegex(ValueError, "1 to 64 characters"):
            ResourceRef("c" * 65, "1")
        with self.assertRaisesRegex(ValueError, "1 to 128 characters"):
            ResourceRef("condition", "x" * 129)

    def test_ordering_identity_and_equality_distinguish_bid_context(self):
        bare = ResourceRef("condition", "42")
        eight = ResourceRef("condition", "42", 8)
        nine = ResourceRef("condition", "42", 9)
        zero = ResourceRef("condition", "42", 0)
        later_id = ResourceRef("condition", "43")
        later_type = ResourceRef("layer", "1")
        self.assertEqual(
            sorted((later_type, nine, later_id, eight, zero, bare)),
            [bare, zero, eight, nine, later_id, later_type],
        )
        self.assertLess(bare, zero)
        self.assertLessEqual(eight, eight)
        self.assertGreater(nine, eight)
        self.assertGreaterEqual(nine, nine)
        self.assertNotEqual(bare, zero)
        self.assertNotEqual(eight, nine)
        self.assertEqual(eight, ResourceRef("condition", "42", 8))
        self.assertEqual(len({bare, zero, eight, nine, eight}), 4)
        self.assertEqual(
            {r.lease_identity for r in (bare, zero, eight, nine)}, {("condition", "42")}
        )
        self.assertEqual(later_type.lease_identity, ("layer", "1"))
        with self.assertRaises(TypeError):
            _ = bare < ("condition", "42")
        self.assertNotEqual(bare, ("condition", "42", None))


class ApplicationLockOrderContractTests(unittest.TestCase):
    """The one order every SQL application-lock transaction must follow (D1)."""

    def test_bid_resources_come_first_then_type_id_and_bid_identity(self):
        bid_three = ResourceRef("bid", "3", 3)
        bid_eight = ResourceRef("bid", "8", 8)
        bid_bare = ResourceRef("bid", "8")
        annotation = ResourceRef("annotation", "line/7", 8)
        area = ResourceRef("area", "3", 8)
        takeoff_eight = ResourceRef("takeoff", "10", 8)
        takeoff_nine = ResourceRef("takeoff", "10", 9)
        takeoff_bare = ResourceRef("takeoff", "10")
        later_id = ResourceRef("takeoff", "11", 3)
        expected = (
            bid_three,
            bid_bare,
            bid_eight,
            annotation,
            area,
            takeoff_bare,
            takeoff_eight,
            takeoff_nine,
            later_id,
        )
        for shuffled in (expected, tuple(reversed(expected))):
            with self.subTest(first=shuffled[0]):
                self.assertEqual(ordered_lock_resources(shuffled), expected)
        # plain ResourceRef ordering puts annotation/area before the Bid: the
        # shared order is intentionally different (the bug behind D1).
        self.assertNotEqual(tuple(sorted(expected)), expected)
        self.assertLess(annotation, bid_eight)

    def test_the_order_is_total_stable_and_deduplicated(self):
        a = ResourceRef("takeoff", "10", 8)
        b = ResourceRef("takeoff", "10", 8)
        c = ResourceRef("takeoff", "10", 0)
        self.assertEqual(resource_lock_sort_key(a), resource_lock_sort_key(b))
        self.assertNotEqual(resource_lock_sort_key(a), resource_lock_sort_key(c))
        self.assertEqual(ordered_lock_resources((a, b, c, a)), (c, a))
        self.assertEqual(ordered_lock_resources(()), ())
        self.assertEqual(
            ordered_lock_resources(iter((c, a))), ordered_lock_resources((a, c))
        )
        self.assertEqual(
            resource_lock_sort_key(ResourceRef("bid", "8", 8)),
            (0, "bid", "8", True, 8),
        )
        self.assertEqual(
            resource_lock_sort_key(ResourceRef("takeoff", "10")),
            (1, "takeoff", "10", False, 0),
        )


class ConcurrencyTokenContractTests(unittest.TestCase):
    def test_tokens_are_exactly_eight_bytes_and_render_as_hex(self):
        token = ConcurrencyToken(b"\x00\x00\x00\x00\x00\x00\xab\xcd")
        self.assertEqual(str(token), "000000000000abcd")
        for size in (0, 7, 9):
            with (
                self.subTest(size=size),
                self.assertRaisesRegex(ValueError, "8 bytes"),
            ):
                ConcurrencyToken(bytes(size))
        self.assertEqual(token, ConcurrencyToken(bytes.fromhex("000000000000abcd")))

    def test_database_values_are_accepted_only_as_binary_buffers(self):
        raw = b"\x01\x02\x03\x04\x05\x06\x07\x08"
        for value in (raw, bytearray(raw), memoryview(raw)):
            with self.subTest(kind=type(value).__name__):
                token = ConcurrencyToken.from_database(value)
                self.assertEqual(token, ConcurrencyToken(raw))
                self.assertIs(type(token.value), bytes)
        for value in (None, "0102030405060708", 1, [1, 2, 3, 4, 5, 6, 7, 8]):
            with (
                self.subTest(kind=type(value).__name__),
                self.assertRaisesRegex(ValueError, "invalid rowversion"),
            ):
                ConcurrencyToken.from_database(value)
        with self.assertRaisesRegex(ValueError, "8 bytes"):
            ConcurrencyToken.from_database(b"\x01")


class SessionIdentityContractTests(unittest.TestCase):
    def test_uuid_forms_normalize_and_missing_values_never_match(self):
        canonical = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        for variant in (
            canonical.upper(),
            canonical.replace("-", ""),
            "{" + canonical + "}",
            "urn:uuid:" + canonical,
        ):
            with self.subTest(variant=variant):
                self.assertTrue(session_identities_equal(canonical, variant))
                self.assertTrue(session_identities_equal(variant, canonical))
        for left, right in (
            (canonical, ""),
            ("", canonical),
            (None, canonical),
            (canonical, None),
            ("", ""),
            (canonical, "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeee0"),
        ):
            with self.subTest(left=left, right=right):
                self.assertIs(session_identities_equal(left, right), False)


class ReconciliationResultContractTests(unittest.TestCase):
    def test_success_cannot_carry_a_failure_kind(self):
        applied = ReconciliationResult(applied=True)
        self.assertIsNone(applied.failure_kind)
        failed = ReconciliationResult(
            applied=False, failure_kind=ReconciliationFailureKind.MALFORMED_PAYLOAD
        )
        self.assertFalse(failed.applied)
        self.assertEqual(ReconciliationResult(applied=False).failure_kind, None)
        with self.assertRaisesRegex(
            ValueError, "^A successful reconciliation cannot carry a failure kind$"
        ):
            ReconciliationResult(
                applied=True, failure_kind=ReconciliationFailureKind.MALFORMED_PAYLOAD
            )
        with self.assertRaises(TypeError):
            ReconciliationResult(True)


class PayloadValidationContractTests(unittest.TestCase):
    def test_delete_payload_normalizes_and_requires_an_item(self):
        payload = PlanItemsDeletePayload(
            takeoff_uids=(5, "5", "", None, "6"),
            annotations=(
                ("7", "rect"),
                (7, "rect"),
                ("", "rect"),
                ("8", ""),
                ("8", "oval"),
            ),
        )
        self.assertEqual(payload.takeoff_uids, ("5", "6"))
        self.assertEqual(payload.annotations, (("7", "rect"), ("8", "oval")))
        self.assertEqual(PlanItemsDeletePayload(takeoff_uids=("1",)).annotations, ())
        self.assertEqual(
            PlanItemsDeletePayload(annotations=(("1", "rect"),)).takeoff_uids, ()
        )
        for empty in (
            {},
            {"takeoff_uids": ("", None)},
            {"annotations": (("", "rect"), ("1", ""))},
        ):
            with (
                self.subTest(empty=empty),
                self.assertRaisesRegex(ValueError, "at least one item"),
            ):
                PlanItemsDeletePayload(**empty)

    def test_geometry_payload_requires_an_update_and_nonempty_identities(self):
        self.assertEqual(
            PlanGeometryPayload(
                takeoff_positions=(("1", (0.0, 1.0)),)
            ).takeoff_rotations,
            (),
        )
        PlanGeometryPayload(takeoff_rotations=(("1", 90.0),))
        PlanGeometryPayload(annotation_positions=(("1", "rect", (0.0, 1.0)),))
        with self.assertRaisesRegex(ValueError, "at least one update"):
            PlanGeometryPayload()
        for options in (
            {"takeoff_positions": (("", (0.0, 1.0)),)},
            {"takeoff_rotations": (("", 1.0),)},
            {"takeoff_positions": (("1", (0.0,)),), "takeoff_rotations": (("", 1.0),)},
        ):
            with (
                self.subTest(options=options),
                self.assertRaisesRegex(ValueError, "identities cannot be empty"),
            ):
                PlanGeometryPayload(**options)

    def test_json_update_payloads_validate_kind_and_non_empty_list(self):
        for payload_type, kinds, message in (
            (
                PlanPropertyPayload,
                (
                    "takeoff_text",
                    "takeoff_area",
                    "takeoff_condition",
                    "takeoff_negative",
                    "takeoff_curve",
                    "annotation_text",
                    "annotation_style",
                ),
                "Unsupported plan property mutation",
            ),
            (
                PageSettingsPayload,
                (
                    "scale",
                    "show_mode",
                    "overlay_image",
                    "overlay_rect",
                    "overlay_placement",
                    "invert",
                    "bitonal",
                    "image_adjustments",
                    "area",
                    "name",
                    "layer_show",
                ),
                "Unsupported page setting mutation",
            ),
        ):
            for kind in kinds:
                with self.subTest(payload=payload_type.__name__, kind=kind):
                    built = payload_type.from_updates(kind, [["1", 2]])
                    self.assertEqual(built.decoded_updates(), [["1", 2]])
            with self.assertRaisesRegex(ValueError, message):
                payload_type.from_updates("unknown_kind", [["1", 2]])
            field = "updates_json"
            kind_field = next(
                name
                for name in ("property_kind", "setting_kind")
                if name in payload_type.__dataclass_fields__
            )
            for bad, text in (
                ("not json", "valid JSON"),
                (None, "valid JSON"),
                ("{}", "non-empty list"),
                ("[]", "non-empty list"),
                ('"text"', "non-empty list"),
            ):
                with (
                    self.subTest(payload=payload_type.__name__, updates=bad),
                    self.assertRaisesRegex(ValueError, text),
                ):
                    payload_type(**{kind_field: kinds[0], field: bad})

    def test_project_write_payload_requires_a_known_kind_and_json_object(self):
        self.assertEqual(
            ProjectWritePayload.from_values("create_bid", {}).values_json, "{}"
        )
        for kind in (
            "create_condition",
            "save_pay_classes",
            "move_bids",
            "delete_layers",
        ):
            ProjectWritePayload.from_values(kind, {"a": 1})
        for bad, text in (
            ("not json", "valid JSON"),
            (None, "valid JSON"),
            ("[]", "JSON object"),
            ('"x"', "JSON object"),
        ):
            with (
                self.subTest(values=bad),
                self.assertRaisesRegex(ValueError, text),
            ):
                ProjectWritePayload(write_kind="create_bid", values_json=bad)
        self.assertEqual(
            ProjectWritePayload.from_values(
                "create_bid", {"b": 1, "a": "é"}
            ).values_json,
            '{"a":"\\u00e9","b":1}',
        )

    def test_import_payload_boundaries(self):
        ProjectImportPayload(
            source_path="a.osp", source_kind="osp", source_size=0, source_modified_ns=0
        )
        base = {
            "source_path": "a.ost",
            "source_kind": "ost",
            "source_size": 1,
            "source_modified_ns": 1,
        }
        for override, text in (
            ({"source_path": ""}, "source path"),
            ({"source_kind": "OST"}, "OST or OSP"),
            ({"source_size": -1}, "cannot be negative"),
            ({"source_modified_ns": -1}, "cannot be negative"),
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(ValueError, text),
            ):
                ProjectImportPayload(**{**base, **override})
        self.assertEqual(ProjectImportPayload(**base).target_project_uid, "")


class PastePayloadContractTests(unittest.TestCase):
    def _takeoff(self, parent=None):
        return InsertTakeoffSpec("30", "20", "1", [0, 0, 1, 1], parent_uid=parent)

    def _annotation(self, kind="rect"):
        return InsertAnnotationSpec("20", kind, [0, 0, 1, 1], "red", 1.0)

    def _paste(self, **options):
        return PlanItemsPastePayload(
            source_bid_uid="7", destination_bid_uid="8", **options
        )

    def test_sources_and_specifications_must_align_and_be_present(self):
        self._paste(takeoff_source_uids=("1",), takeoff_specs=(self._takeoff(),))
        self._paste(
            annotation_source_uids=("rect/1",), annotation_specs=(self._annotation(),)
        )
        for options, text in (
            ({}, "at least one item"),
            ({"takeoff_source_uids": ("1",)}, "takeoff sources and specifications"),
            (
                {"takeoff_specs": (self._takeoff(),)},
                "takeoff sources and specifications",
            ),
            (
                {"annotation_source_uids": ("rect/1",)},
                "annotation sources and specifications",
            ),
            (
                {"annotation_specs": (self._annotation(),)},
                "annotation sources and specifications",
            ),
            (
                {
                    "takeoff_source_uids": ("1", "1"),
                    "takeoff_specs": (self._takeoff(), self._takeoff()),
                },
                "takeoff source identities must be unique",
            ),
            (
                {
                    "annotation_source_uids": ("rect/1", "rect/1"),
                    "annotation_specs": (self._annotation(), self._annotation()),
                },
                "annotation source identities must be unique",
            ),
        ):
            with (
                self.subTest(options=sorted(options)),
                self.assertRaisesRegex(ValueError, text),
            ):
                self._paste(**options)

    def test_annotation_sources_must_be_type_qualified_and_match_their_spec(self):
        with self.assertRaisesRegex(ValueError, "type-qualified identities"):
            self._paste(
                annotation_source_uids=("oval/1",),
                annotation_specs=(self._annotation(),),
            )
        with self.assertRaisesRegex(ValueError, "Invalid annotation collaboration"):
            self._paste(
                annotation_source_uids=("1",), annotation_specs=(self._annotation(),)
            )

    def test_existing_parent_binding_needs_a_real_parent_uid(self):
        for parent in (None, "", "0", "None"):
            with (
                self.subTest(parent=parent),
                self.assertRaisesRegex(ValueError, "requires a parent UID"),
            ):
                self._paste(
                    takeoff_source_uids=("1",),
                    takeoff_specs=(self._takeoff(parent),),
                    takeoff_external_parent_sources=("1",),
                )
        bound = self._paste(
            takeoff_source_uids=("1", "2"),
            takeoff_specs=(self._takeoff("9"), self._takeoff()),
            takeoff_external_parent_sources=("1",),
        )
        self.assertEqual(bound.takeoff_external_parent_sources, ("1",))
        self._paste(
            takeoff_source_uids=("1", "2"),
            takeoff_specs=(self._takeoff(), self._takeoff("9")),
            takeoff_external_parent_sources=("2",),
        )


class MutationRequestContractTests(unittest.TestCase):
    def _kwargs(self, **overrides):
        values = {
            "database_id": "database",
            "operation_id": OPERATION_ID,
            "mutation_type": CollaborationMutationType.PLAN_GEOMETRY,
            "owning_surface": "main-plan",
            "resources": (ResourceRef("takeoff", "10", 1),),
        }
        values.update(overrides)
        return values

    def test_required_fields_are_validated(self):
        for override, text in (
            ({"database_id": ""}, "database ID"),
            ({"owning_surface": ""}, "owning surface"),
            ({"resources": ()}, "at least one resource"),
            ({"operation_id": ""}, "UUIDs"),
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(ValueError, text),
            ):
                QueuedMutationRequest(**self._kwargs(**override))
        request = QueuedMutationRequest(**self._kwargs())
        self.assertEqual(request.payload_format_version, 1)
        self.assertTrue(request.lifecycle_critical)
        self.assertEqual(request.page_uid, "")
        self.assertIsNone(request.bid_uid)
        self.assertIsNone(request.edit_lease_handle)

    def test_resources_are_sorted_deduplicated_and_not_part_of_the_hash(self):
        low = ResourceRef("takeoff", "1", 1)
        high = ResourceRef("takeoff", "2", 1)
        page = ResourceRef("page", "9", 1)
        first = QueuedMutationRequest(
            **self._kwargs(
                resources=(high, low, high), dependency_resources=(high, page, page)
            )
        )
        second = QueuedMutationRequest(**self._kwargs(resources=(low,)))
        self.assertEqual(first.resources, (low, high))
        self.assertEqual(first.dependency_resources, (page, high))
        self.assertEqual(first.request_hash, second.request_hash)
        changed = QueuedMutationRequest(
            **self._kwargs(mutation_type=CollaborationMutationType.PAGE_SETTINGS)
        )
        self.assertNotEqual(changed.request_hash, first.request_hash)
        versioned = canonical_mutation_request_hash(
            {
                "mutation_type": "plan_geometry",
                "payload_format_version": 1,
                "payload": None,
            }
        )
        self.assertEqual(first.request_hash, versioned)

    def test_lease_handle_must_cover_every_affected_resource(self):
        low = ResourceRef("takeoff", "1", 1)
        high = ResourceRef("takeoff", "2", 1)
        handle = EditLeaseHandle(
            database_id="database",
            draft_id="draft",
            runtime_generation=1,
            operation_id="edit",
            owning_surface="main-plan",
            resources=(low, high),
        )
        QueuedMutationRequest(
            **self._kwargs(resources=(high, low), edit_lease_handle=handle)
        )
        QueuedMutationRequest(
            **self._kwargs(resources=(low,), edit_lease_handle=handle)
        )
        with self.assertRaisesRegex(ValueError, "own its affected resources"):
            QueuedMutationRequest(
                **self._kwargs(
                    resources=(low, ResourceRef("takeoff", "3", 1)),
                    edit_lease_handle=handle,
                )
            )

    def test_pending_sql_record_mirrors_the_request_and_validates_its_own_fields(self):
        low = ResourceRef("takeoff", "1", 1)
        high = ResourceRef("takeoff", "2", 1)
        request = QueuedMutationRequest(
            **self._kwargs(
                operation_id=OPERATION_ID.upper(),
                resources=(high, low),
                dependency_resources=(ResourceRef("page", "9", 1),),
                bid_uid=1,
                page_uid="9",
            )
        )
        record = PendingSqlOperationRecord.from_request(
            request, PendingMutationState.EXECUTING
        )
        self.assertEqual(
            (
                record.database_id,
                record.operation_id,
                record.mutation_type,
                record.request_hash,
                record.owning_surface,
                record.resources,
                record.dependency_resources,
                record.bid_uid,
                record.page_uid,
                record.state,
            ),
            (
                "database",
                OPERATION_ID,
                CollaborationMutationType.PLAN_GEOMETRY,
                request.request_hash,
                "main-plan",
                (low, high),
                (ResourceRef("page", "9", 1),),
                1,
                "9",
                PendingMutationState.EXECUTING,
            ),
        )
        self.assertEqual(
            PendingSqlOperationRecord.from_request(request).state,
            PendingMutationState.QUEUED,
        )
        valid = {
            "database_id": "database",
            "operation_id": OPERATION_ID,
            "mutation_type": CollaborationMutationType.PLAN_GEOMETRY,
            "request_hash": "a" * 64,
            "owning_surface": "main-plan",
            "resources": (low,),
        }
        for override, text in (
            ({"operation_id": "x"}, "UUIDs"),
            ({"database_id": ""}, "incomplete"),
            ({"owning_surface": ""}, "incomplete"),
            ({"resources": ()}, "incomplete"),
            ({"request_hash": "a" * 63}, "lowercase SHA-256"),
            ({"request_hash": "a" * 65}, "lowercase SHA-256"),
            ({"request_hash": "A" * 64}, "lowercase SHA-256"),
            ({"request_hash": "g" * 64}, "lowercase SHA-256"),
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(ValueError, text),
            ):
                PendingSqlOperationRecord(**{**valid, **override})
        PendingSqlOperationRecord(**valid)


class OutcomeContractTests(unittest.TestCase):
    def _conflict(self):
        return SynchronizationConflict(
            "database", ResourceRef("condition", "1", 8), "changed"
        )

    def test_conflict_and_failure_reason_only_ride_their_own_outcomes(self):
        conflict = self._conflict()
        builders = (
            (
                "execution",
                lambda status, **extra: MutationExecutionResult(
                    outcome_status=status, **extra
                ),
            ),
            (
                "queued",
                lambda status, **extra: QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id=OPERATION_ID,
                    outcome_status=status,
                    **extra,
                ),
            ),
            (
                "database",
                lambda status, **extra: DatabaseMutationResult(
                    OPERATION_ID, status, **extra
                ),
            ),
        )
        for name, build in builders:
            for status in MutationOutcomeStatus:
                with self.subTest(builder=name, status=status):
                    if status is MutationOutcomeStatus.CONFLICT:
                        self.assertIs(
                            build(status, conflict=conflict).conflict, conflict
                        )
                    else:
                        with self.assertRaisesRegex(ValueError, "Only a conflict"):
                            build(status, conflict=conflict)
                    result = build(status)
                    self.assertIs(
                        result.commit_attempted,
                        status is MutationOutcomeStatus.COMMITTED,
                    )
        for status in MutationOutcomeStatus:
            with self.subTest(failure_reason=status):
                if status is MutationOutcomeStatus.FAILED_BEFORE_COMMIT:
                    DatabaseMutationResult(OPERATION_ID, status, failure_reason="boom")
                else:
                    with self.assertRaisesRegex(ValueError, "failed-before-commit"):
                        DatabaseMutationResult(
                            OPERATION_ID, status, failure_reason="boom"
                        )

    def test_explicit_commit_attempt_flag_is_preserved(self):
        for status in MutationOutcomeStatus:
            with self.subTest(status=status):
                self.assertTrue(
                    MutationExecutionResult(
                        outcome_status=status, commit_attempted=True
                    ).commit_attempted
                )
                self.assertTrue(
                    DatabaseMutationResult(
                        OPERATION_ID, status, commit_attempted=True
                    ).commit_attempted
                )

    def test_database_result_value_exists_only_for_a_committed_outcome(self):
        # Decision D4: the commands rely on "a value only when COMMITTED", so the
        # DTO enforces it instead of trusting every executor and fake.
        for status in MutationOutcomeStatus:
            for value in (False, True, 0, "", [], ["501"], {"a": 1}):
                with self.subTest(status=status, value=value):
                    if status is MutationOutcomeStatus.COMMITTED:
                        self.assertEqual(
                            DatabaseMutationResult(
                                OPERATION_ID, status, value=value
                            ).value,
                            value,
                        )
                    else:
                        with self.assertRaisesRegex(
                            ValueError, "Only a committed outcome may carry a value"
                        ):
                            DatabaseMutationResult(OPERATION_ID, status, value=value)
            with self.subTest(status=status, value=None):
                self.assertIsNone(DatabaseMutationResult(OPERATION_ID, status).value)

    def test_result_operation_ids_are_normalized_or_rejected(self):
        upper = OPERATION_ID.upper()
        queued = QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=upper,
            outcome_status=MutationOutcomeStatus.REJECTED,
        )
        database = DatabaseMutationResult(upper, MutationOutcomeStatus.REJECTED)
        durable = DurableOperationResult(
            database_id="database", operation_id=upper, found=False
        )
        self.assertEqual(
            (queued.operation_id, database.operation_id, durable.operation_id),
            (OPERATION_ID,) * 3,
        )
        with self.assertRaisesRegex(ValueError, "UUIDs"):
            QueuedMutationResult(
                database_id="database",
                runtime_generation=1,
                operation_id="nope",
                outcome_status=MutationOutcomeStatus.REJECTED,
            )
        with self.assertRaisesRegex(ValueError, "UUIDs"):
            DatabaseMutationResult("nope", MutationOutcomeStatus.REJECTED)
        with self.assertRaisesRegex(ValueError, "UUIDs"):
            DurableOperationResult(database_id="d", operation_id="nope", found=False)

    def test_durable_result_validates_found_records_only(self):
        missing = DurableOperationResult(
            database_id="database", operation_id=OPERATION_ID, found=False
        )
        self.assertEqual(
            (missing.mutation_type, missing.request_hash, missing.result_payload),
            ("", "", ""),
        )
        found = {
            "database_id": "database",
            "operation_id": OPERATION_ID,
            "found": True,
            "mutation_type": "project_write",
            "request_hash": "b" * 64,
            "result_format_version": 1,
            "result_payload": "{}",
        }
        self.assertTrue(DurableOperationResult(**found).found)
        for override, text in (
            ({"mutation_type": "old"}, "noncanonical mutation type"),
            ({"mutation_type": ""}, "noncanonical mutation type"),
            ({"request_hash": "b" * 63}, "invalid request hash"),
            ({"request_hash": "B" * 64}, "invalid request hash"),
            ({"result_format_version": 2}, "incomplete"),
            ({"result_format_version": 0}, "incomplete"),
            ({"result_payload": ""}, "incomplete"),
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(ValueError, text),
            ):
                DurableOperationResult(**{**found, **override})

    def test_database_request_hash_and_identity_are_strict(self):
        valid = {
            "database_id": "database",
            "session_id": "session",
            "operation_id": OPERATION_ID.upper(),
            "mutation_type": "plan_geometry",
            "request_hash": "c" * 64,
        }
        request = DatabaseMutationRequest(**valid)
        self.assertEqual(request.operation_id, OPERATION_ID)
        self.assertEqual(request.mutation_type, "plan_geometry")
        self.assertEqual(request.expected_versions, ())
        self.assertEqual(request.required_lock_tokens, ())
        self.assertIs(request.block_bid_child_locks, False)
        self.assertIs(request.block_bid_active_editors, False)
        for override, text in (
            ({"operation_id": "nope"}, "UUIDs"),
            ({"request_hash": "c" * 63}, "lowercase SHA-256"),
            ({"request_hash": "C" * 64}, "lowercase SHA-256"),
            ({"request_hash": "z" * 64}, "lowercase SHA-256"),
            ({"mutation_type": "PLAN_GEOMETRY"}, "canonical"),
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(ValueError, text),
            ):
                DatabaseMutationRequest(**{**valid, **override})

    def test_database_request_stores_the_canonical_plain_string_mutation_type(self):
        # A str subclass carrying a canonical value is normalized to a plain str.
        class _Text(str):
            __slots__ = ()

        kwargs = {
            "database_id": "database",
            "session_id": "session",
            "operation_id": OPERATION_ID,
            "request_hash": "c" * 64,
        }
        request = DatabaseMutationRequest(
            mutation_type=_Text("plan_geometry"), **kwargs
        )
        self.assertIs(type(request.mutation_type), str)
        self.assertEqual(request.mutation_type, "plan_geometry")

    def test_database_request_accepts_the_mutation_type_enum_member_or_its_value(self):
        kwargs = {
            "database_id": "database",
            "session_id": "session",
            "operation_id": OPERATION_ID,
            "request_hash": "c" * 64,
        }
        for member in CollaborationMutationType:
            for spelling in (member, member.value):
                with self.subTest(member=member.name, spelling=type(spelling).__name__):
                    request = DatabaseMutationRequest(mutation_type=spelling, **kwargs)
                    self.assertIs(type(request.mutation_type), str)
                    self.assertEqual(request.mutation_type, member.value)

    def test_database_request_rejects_a_foreign_enum_member_as_mutation_type(self):
        _Foreign = enum.Enum("_Foreign", {"SAME_VALUE": "plan_geometry"}, type=str)

        class _ForeignStrEnum(enum.StrEnum):
            SAME_VALUE = "plan_geometry"

        kwargs = {
            "database_id": "database",
            "session_id": "session",
            "operation_id": OPERATION_ID,
            "request_hash": "c" * 64,
        }
        for bad in (
            _Foreign.SAME_VALUE,
            _ForeignStrEnum.SAME_VALUE,
            ChangeOperation.CREATE,
            "Plan_Geometry",
            "",
        ):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(ValueError, "canonical"),
            ):
                DatabaseMutationRequest(mutation_type=bad, **kwargs)


class ChangePollResultContractTests(unittest.TestCase):
    def _batch(self, **overrides):
        values = {
            "database_id": "database",
            "feed_epoch": "epoch",
            "minimum_valid_version": 1,
            "high_water_version": 5,
            "delivered_through_version": 4,
        }
        values.update(overrides)
        return DatabaseChangeBatch(**values)

    def test_observed_and_hydrated_batches_must_agree_on_every_cursor_field(self):
        observed = self._batch()
        result = DatabaseChangePollResult(
            observed, HydratedDatabaseChangeBatch(self._batch())
        )
        self.assertIs(result.observed_batch, observed)
        for override in (
            {"database_id": "other"},
            {"feed_epoch": "other"},
            {"minimum_valid_version": 2},
            {"high_water_version": 6},
            {"delivered_through_version": 3},
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(
                    ValueError,
                    r"^Observed and hydrated SQL change batches must match\.$",
                ),
            ):
                DatabaseChangePollResult(
                    observed, HydratedDatabaseChangeBatch(self._batch(**override))
                )
        with_changes = HydratedDatabaseChangeBatch(
            self._batch(changes=(_poll_change(),))
        )
        DatabaseChangePollResult(observed, with_changes)


def _poll_change():
    return DatabaseChange(
        sequence=1,
        commit_version=2,
        transaction_id="t",
        source_session_id=None,
        resource=ResourceRef("condition", "1", 8),
        operation=ChangeOperation.UPDATE,
    )


class PreviewUidContractTests(unittest.TestCase):
    def test_preview_uids_are_namespaced_and_recognized_only_with_the_prefix(self):
        uid = queued_takeoff_preview_uid(OPERATION_ID, 3)
        self.assertEqual(uid, f"pending:takeoff-placement:{OPERATION_ID}:3")
        self.assertNotEqual(uid, queued_takeoff_preview_uid(OPERATION_ID, 4))
        self.assertNotEqual(uid, queued_takeoff_preview_uid(OTHER_OPERATION_ID, 3))
        self.assertTrue(is_queued_takeoff_preview_uid(uid))
        for other in (
            "",
            "1234",
            "pending:takeoff-placement",
            "xpending:takeoff-placement:",
        ):
            with self.subTest(uid=other):
                self.assertFalse(is_queued_takeoff_preview_uid(other))
        self.assertTrue(is_queued_takeoff_preview_uid("pending:takeoff-placement:"))


class PagePositionScaleContractTests(unittest.TestCase):
    """2026-12-24 (question 54): positions carry the page scale they were drawn
    with; a request without one keeps the bytes it had before."""

    SCALES = (("20", 1.0, 48.0, ()),)

    def test_only_a_payload_with_scales_shows_them_in_its_wire_form(self):
        geometry = PlanGeometryPayload(takeoff_rotations=(("10", 45.0),))
        for payload, plain in (
            (
                geometry,
                {
                    "annotation_positions": [],
                    "takeoff_positions": [],
                    "takeoff_rotations": [["10", 45.0]],
                },
            ),
            (
                PageSettingsPayload.from_updates("name", [["20", "N"]]),
                {"setting_kind": "name", "updates_json": '[["20","N"]]'},
            ),
            (
                PlanPropertyPayload.from_updates("takeoff_text", [["10", {}]]),
                {
                    "property_kind": "takeoff_text",
                    "takeoff_ownership": [],
                    "updates_json": '[["10",{}]]',
                },
            ),
        ):
            with self.subTest(type(payload).__name__):
                self.assertEqual(canonical_mutation_payload(payload), plain)
                self.assertEqual(
                    canonical_mutation_request_hash(payload),
                    canonical_mutation_request_hash(plain),
                )
                scaled = replace(payload, page_scales=self.SCALES)
                self.assertEqual(
                    canonical_mutation_payload(scaled),
                    {**plain, "page_scales": [["20", 1.0, 48.0, []]]},
                )
                self.assertEqual(repr(scaled), repr(payload))

    def test_a_page_change_replaces_the_annotations_when_its_scale_may_differ(self):
        def families(resource_type, *fields):
            return replaced_bid_content_families(
                [
                    DatabaseChange(
                        sequence=1,
                        commit_version=1,
                        transaction_id="t",
                        source_session_id=None,
                        resource=ResourceRef(resource_type, "20", 7),
                        operation=ChangeOperation.UPDATE,
                        changed_fields=fields,
                    )
                ]
            )

        for resource_type, fields, expected in (
            ("page", ("scale",), {"pages", "annotations"}),
            ("page", ("name", "scale"), {"pages", "annotations"}),
            ("page", (), {"pages", "annotations"}),
            ("page", ("name",), {"pages"}),
            ("takeoff", (), {"takeoffs"}),
            ("condition", (), set()),
        ):
            with self.subTest(resource_type, fields=fields):
                self.assertEqual(families(resource_type, *fields), expected)
        self.assertEqual(replaced_bid_content_families([]), set())


class CanonicalHashContractTests(unittest.TestCase):
    def _wire(self, payload):
        return hashlib.sha256(payload).hexdigest()

    def test_scalars_enums_dataclasses_and_nesting_have_one_wire_form(self):
        payload = {
            "b": [True, None, 1.5, "é"],
            "a": MutationOutcomeStatus.CONFLICT,
            "c": ConcurrencyToken(b"\x00\x00\x00\x00\x00\x00\x00\x09"),
            "d": ({"y": 1, "x": 2},),
        }
        wire = (
            b'{"a":"conflict","b":[true,null,1.5,"\\u00e9"],'
            b'"c":{"value":{"bytes":"0000000000000009"}},"d":[{"x":2,"y":1}]}'
        )
        self.assertEqual(canonical_mutation_request_hash(payload), self._wire(wire))

    def test_equivalent_containers_hash_alike_and_types_stay_distinct(self):
        self.assertEqual(
            canonical_mutation_request_hash({"a": (1, 2)}),
            canonical_mutation_request_hash({"a": [1, 2]}),
        )
        self.assertEqual(
            canonical_mutation_request_hash({"a": frozenset({3, 1, 2})}),
            canonical_mutation_request_hash({"a": {1, 2, 3}}),
        )
        self.assertNotEqual(
            canonical_mutation_request_hash({"a": [1, 2]}),
            canonical_mutation_request_hash({"a": [2, 1]}),
        )
        self.assertNotEqual(
            canonical_mutation_request_hash({"a": 1}),
            canonical_mutation_request_hash({"a": "1"}),
        )
        self.assertNotEqual(
            canonical_mutation_request_hash({"a": True}),
            canonical_mutation_request_hash({"a": 1.0}),
        )
        self.assertNotEqual(
            canonical_mutation_request_hash(b"\x01"),
            canonical_mutation_request_hash("01"),
        )
        self.assertEqual(
            canonical_mutation_request_hash({1: "x", 10: "y", 2: "z"}),
            canonical_mutation_request_hash({"1": "x", "10": "y", "2": "z"}),
        )


_KEYWORD_ONLY_DTOS = {
    "ReconciliationResult",
    "AuthoritativeMutationResult",
    "PlanItemsDeletePayload",
    "PlanItemsPastePayload",
    "PlanGeometryPayload",
    "PlanPropertyPayload",
    "PageSettingsPayload",
    "ProjectWritePayload",
    "ProjectImportPayload",
    "QueuedMutationRequest",
    "PendingMutation",
    "PendingSqlOperationRecord",
    "MutationExecutionResult",
    "QueuedMutationResult",
    "DurableOperationResult",
}


class _PlainEnum(enum.Enum):
    FIRST = "first-value"


class DtoShapeContractTests(unittest.TestCase):
    def _dtos(self):
        return {
            name: value
            for name, value in vars(collaboration_dtos).items()
            if isinstance(value, type)
            and dataclasses.is_dataclass(value)
            and value.__module__ == collaboration_dtos.__name__
        }

    def test_every_collaboration_dto_is_frozen_and_keyword_only_where_declared(self):
        dtos = self._dtos()
        self.assertGreaterEqual(len(dtos), 36)
        self.assertTrue(_KEYWORD_ONLY_DTOS.issubset(dtos))
        for name, cls in dtos.items():
            with self.subTest(dto=name):
                self.assertTrue(cls.__dataclass_params__.frozen)
                fields = dataclasses.fields(cls)
                self.assertEqual(
                    all(field.kw_only for field in fields),
                    name in _KEYWORD_ONLY_DTOS,
                )
                self.assertEqual(
                    any(field.kw_only for field in fields),
                    name in _KEYWORD_ONLY_DTOS,
                )

    def test_lease_and_staleness_windows_match_the_server_contract(self):
        self.assertEqual(collaboration_dtos.COLLABORATION_STALE_SECONDS, 45)
        self.assertEqual(collaboration_dtos.COLLABORATION_LOCK_SECONDS, 45)
        policy = collaboration_dtos.CollaborationPollingPolicy()
        self.assertLess(
            3 * policy.heartbeat_seconds, collaboration_dtos.COLLABORATION_STALE_SECONDS
        )

    def test_polling_policy_and_metrics_defaults(self):
        policy = collaboration_dtos.CollaborationPollingPolicy()
        self.assertEqual(
            (
                policy.selected_database_seconds,
                policy.active_edit_seconds,
                policy.inactive_database_seconds,
                policy.heartbeat_seconds,
                policy.jitter_ratio,
                policy.maximum_batch_size,
                policy.reconnect_backoff_seconds,
            ),
            (1.0, 0.5, 5.0, 10.0, 0.1, 500, (1.0, 2.0, 5.0, 10.0, 30.0)),
        )
        self.assertEqual(
            list(policy.reconnect_backoff_seconds),
            sorted(set(policy.reconnect_backoff_seconds)),
        )
        metrics = collaboration_dtos.CollaborationMetrics("database")
        self.assertEqual(
            dataclasses.astuple(metrics),
            ("database", 0, 0.0, 0, 0, 0, 0.0, 0, 0),
        )
        status = collaboration_dtos.CollaborationStatus(
            "database", collaboration_dtos.SynchronizationState.HEALTHY
        )
        self.assertEqual(
            (
                status.message,
                status.locked_resources,
                status.conflicted_resources,
                status.lock_holders,
            ),
            ("", frozenset(), frozenset(), {}),
        )

    def test_record_defaults(self):
        session = collaboration_dtos.DatabaseSession("database", "session")
        self.assertEqual(session.last_acknowledged_version, 0)
        pending = collaboration_dtos.PendingMutation(request=_request())
        self.assertEqual(
            (pending.state, pending.runtime_generation, pending.message),
            (PendingMutationState.QUEUED, 0, ""),
        )
        durable = DurableOperationResult(
            database_id="database", operation_id=OPERATION_ID, found=False
        )
        self.assertEqual(durable.result_format_version, 0)
        self.assertEqual(
            collaboration_dtos.DatabaseMutationRequest(
                database_id="database",
                session_id="session",
                operation_id=OPERATION_ID,
                mutation_type="plan_geometry",
                request_hash="d" * 64,
            ).result_format_version,
            1,
        )

    def test_lock_and_connection_details_are_off_unless_a_write_sets_them(self):
        self.assertIs(EditLeaseResult(granted=False).values_may_be_stale, False)
        queued = QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=OPERATION_ID,
            outcome_status=MutationOutcomeStatus.REJECTED,
        )
        self.assertIs(queued.connection_lost, False)
        self.assertIsNone(queued.lock_holder)
        request = DatabaseMutationRequest(
            database_id="database",
            session_id="session",
            operation_id=OPERATION_ID,
            mutation_type="plan_geometry",
            request_hash="d" * 64,
        )
        self.assertIs(request.lock_created_items, False)
        self.assertEqual(
            (request.retained_lock_tokens, request.required_existing), ((), ())
        )
        execution = MutationExecutionResult(
            outcome_status=MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual(execution.created_locks, ())
        result = DatabaseMutationResult(OPERATION_ID, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(result.created_locks, ())

    def test_optional_texts_default_to_empty_and_the_user_message_stays_out_of_repr(
        self,
    ):
        execution = MutationExecutionResult(
            outcome_status=MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual((execution.message, execution.user_message), ("", ""))
        hidden = MutationExecutionResult(
            outcome_status=MutationOutcomeStatus.REJECTED, user_message="secret text"
        )
        self.assertNotIn("secret text", repr(hidden))
        self.assertNotIn("user_message", repr(hidden))
        queued = QueuedMutationResult(
            database_id="database",
            runtime_generation=1,
            operation_id=OPERATION_ID,
            outcome_status=MutationOutcomeStatus.REJECTED,
        )
        self.assertEqual(queued.message, "")
        self.assertEqual(EditLeaseResult(granted=False).message, "")
        self.assertEqual(_poll_change().payload, "")
        record = PendingSqlOperationRecord(
            database_id="database",
            operation_id=OPERATION_ID,
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            request_hash="a" * 64,
            owning_surface="main-plan",
            resources=(ResourceRef("takeoff", "1", 1),),
        )
        self.assertEqual(record.page_uid, "")


class IdentityAndHashEdgeTests(unittest.TestCase):
    def test_unknown_resource_types_and_length_boundary_messages(self):
        with self.assertRaisesRegex(ValueError, "Unknown collaboration resource type"):
            ResourceRef("folder", "1")
        with self.assertRaisesRegex(ValueError, "Unknown collaboration resource type"):
            ResourceRef("c" * 64, "1")
        with self.assertRaisesRegex(ValueError, "1 to 64 characters"):
            ResourceRef("c" * 65, "1")
        with self.assertRaisesRegex(ValueError, "1 to 64 characters"):
            ResourceRef("", "1")
        ResourceRef("condition", "x" * 128)

    def test_ordering_distinguishes_adjacent_bid_numbers(self):
        zero = ResourceRef("condition", "42", 0)
        one = ResourceRef("condition", "42", 1)
        eight = ResourceRef("condition", "42", 8)
        self.assertLess(zero, one)
        self.assertLess(one, eight)
        self.assertFalse(one < zero)
        self.assertFalse(zero < ResourceRef("condition", "42", 0))
        self.assertFalse(
            ResourceRef("condition", "42") < ResourceRef("condition", "42")
        )
        self.assertEqual(sorted((eight, one, zero)), [zero, one, eight])
        self.assertLess(ResourceRef("condition", "42", -1), zero)

    def test_non_uuid_session_identities_are_strictly_false(self):
        for left, right in (
            ("session-a", "session-b"),
            ("session-a", "session-a"),
            ("0", "0"),
            (0, 0),
        ):
            with self.subTest(left=left, right=right):
                self.assertIs(session_identities_equal(left, right), False)

    def test_plain_enums_encode_by_value_and_set_order_follows_the_escaped_text(self):
        self.assertEqual(
            canonical_mutation_request_hash({"kind": _PlainEnum.FIRST}),
            hashlib.sha256(b'{"kind":"first-value"}').hexdigest(),
        )
        self.assertEqual(
            canonical_mutation_request_hash({"values": {"z", "é"}}),
            hashlib.sha256(b'{"values":["\\u00e9","z"]}').hexdigest(),
        )

    def test_update_payloads_serialize_ascii_with_sorted_keys(self):
        for payload_type, kind in (
            (PlanPropertyPayload, "takeoff_text"),
            (PageSettingsPayload, "name"),
        ):
            with self.subTest(payload=payload_type.__name__):
                built = payload_type.from_updates(kind, [["1", {"b": "é", "a": 1}]])
                self.assertEqual(built.updates_json, '[["1",{"a":1,"b":"\\u00e9"}]]')

    def test_hash_validation_rejects_a_single_bad_character(self):
        low = ResourceRef("takeoff", "1", 1)
        for bad_character in ("g", "X", "A", " "):
            one_bad = "a" * 63 + bad_character
            with self.subTest(bad_character=bad_character):
                with self.assertRaisesRegex(ValueError, "lowercase SHA-256"):
                    DatabaseMutationRequest(
                        database_id="database",
                        session_id="session",
                        operation_id=OPERATION_ID,
                        mutation_type="plan_geometry",
                        request_hash=one_bad,
                    )
                with self.assertRaisesRegex(ValueError, "lowercase SHA-256"):
                    PendingSqlOperationRecord(
                        database_id="database",
                        operation_id=OPERATION_ID,
                        mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
                        request_hash=one_bad,
                        owning_surface="main-plan",
                        resources=(low,),
                    )
                with self.assertRaisesRegex(ValueError, "invalid request hash"):
                    DurableOperationResult(
                        database_id="database",
                        operation_id=OPERATION_ID,
                        found=True,
                        mutation_type="project_write",
                        request_hash=one_bad,
                        result_format_version=1,
                        result_payload="{}",
                    )

    def test_pending_record_normalizes_its_own_identity_and_resources(self):
        low = ResourceRef("takeoff", "1", 1)
        high = ResourceRef("takeoff", "2", 1)
        page = ResourceRef("page", "9", 1)
        record = PendingSqlOperationRecord(
            database_id="database",
            operation_id=OPERATION_ID.upper(),
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            request_hash="a" * 64,
            owning_surface="main-plan",
            resources=(high, low, high),
            dependency_resources=(high, page, page),
        )
        self.assertEqual(record.operation_id, OPERATION_ID)
        self.assertEqual(record.resources, (low, high))
        self.assertEqual(record.dependency_resources, (page, high))


class MutationRejectionReasonContractTests(unittest.TestCase):
    """Decision B2: a REJECTED outcome may carry the reason it was refused for
    (today only bid_locked); every other outcome may not, mirroring the D4 rule
    that a value exists only for COMMITTED."""

    def _builders(self):
        return (
            (
                "execution",
                lambda status, **extra: MutationExecutionResult(
                    outcome_status=status, **extra
                ),
            ),
            (
                "queued",
                lambda status, **extra: QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id=OPERATION_ID,
                    outcome_status=status,
                    **extra,
                ),
            ),
            (
                "database",
                lambda status, **extra: DatabaseMutationResult(
                    OPERATION_ID, status, **extra
                ),
            ),
        )

    def test_the_reason_enum_and_message_are_the_pinned_contract(self):
        self.assertEqual(
            [(reason.name, reason.value) for reason in MutationRejectionReason],
            [("BID_LOCKED", "bid_locked")],
        )
        self.assertEqual(MutationRejectionReason.BID_LOCKED, "bid_locked")
        self.assertEqual(
            collaboration_dtos.BID_LOCKED_MESSAGE,
            COLLABORATION_DTOS_MESSAGE_THE_ACTIVE_BID_IS_LOCKED,
        )
        self.assertEqual(
            rejection_reason_message(MutationRejectionReason.BID_LOCKED),
            COLLABORATION_DTOS_MESSAGE_THE_ACTIVE_BID_IS_LOCKED,
        )

    def test_a_reason_rides_only_a_rejected_outcome_on_every_result_type(self):
        for name, build in self._builders():
            for status in MutationOutcomeStatus:
                with self.subTest(builder=name, status=status):
                    if status is MutationOutcomeStatus.REJECTED:
                        self.assertIs(
                            build(
                                status,
                                rejection_reason=MutationRejectionReason.BID_LOCKED,
                            ).rejection_reason,
                            MutationRejectionReason.BID_LOCKED,
                        )
                    else:
                        with self.assertRaisesRegex(
                            ValueError, "Only a rejected outcome"
                        ):
                            build(
                                status,
                                rejection_reason=MutationRejectionReason.BID_LOCKED,
                            )
                    self.assertIsNone(build(status).rejection_reason)

    def test_a_reason_must_be_a_member_of_the_enum(self):
        for name, build in self._builders():
            for bogus in ("bid_locked", "locked", 1, True, object()):
                with (
                    self.subTest(builder=name, reason=bogus),
                    self.assertRaisesRegex(ValueError, "MutationRejectionReason"),
                ):
                    build(MutationOutcomeStatus.REJECTED, rejection_reason=bogus)

    def test_a_rejected_result_may_carry_a_message_and_no_value_conflict_or_commit(
        self,
    ):
        result = DatabaseMutationResult(
            OPERATION_ID,
            MutationOutcomeStatus.REJECTED,
            rejection_reason=MutationRejectionReason.BID_LOCKED,
        )
        self.assertEqual(
            (result.value, result.conflict, result.failure_reason),
            (None, None, None),
        )
        self.assertFalse(result.commit_attempted)
        self.assertEqual(result.consumed_lock_tokens, ())

    def test_unknown_reason_has_no_message(self):
        with self.assertRaisesRegex(ValueError, "Unsupported mutation rejection"):
            rejection_reason_message("another_reason")

    def test_the_bid_lock_exemption_defaults_off_and_is_not_part_of_the_request_hash(
        self,
    ):
        valid = {
            "database_id": "database",
            "session_id": "session",
            "operation_id": OPERATION_ID,
            "mutation_type": "plan_items_delete",
            "request_hash": "c" * 64,
        }
        plain = DatabaseMutationRequest(**valid)
        exempt = DatabaseMutationRequest(**valid, bid_lock_exempt=True)
        self.assertIs(plain.bid_lock_exempt, False)
        self.assertIs(exempt.bid_lock_exempt, True)
        # the hash is supplied by the caller from the queued payload only: the flag
        # neither feeds nor changes it
        self.assertEqual(plain.request_hash, exempt.request_hash)
        queued = _request()
        self.assertNotIn("bid_lock_exempt", dataclasses.asdict(queued))
        self.assertNotIn("exempt", json.dumps(dataclasses.asdict(queued), default=str))
        self.assertEqual(
            queued.request_hash,
            canonical_mutation_request_hash(
                {
                    "mutation_type": queued.mutation_type.value,
                    "payload_format_version": queued.payload_format_version,
                    "payload": queued.payload,
                }
            ),
        )
        # no queued DTO or payload class can carry the exemption
        for cls in (
            QueuedMutationRequest,
            ProjectWritePayload,
            PlanItemsDeletePayload,
            PlanItemsPastePayload,
            PlanGeometryPayload,
            PlanPropertyPayload,
            PageSettingsPayload,
            ProjectImportPayload,
        ):
            with self.subTest(cls=cls.__name__):
                self.assertNotIn(
                    "bid_lock_exempt", {f.name for f in dataclasses.fields(cls)}
                )


class CollaborationVocabularyTests(unittest.TestCase):
    def test_every_wire_enum_has_exactly_these_member_values(self):

        expected = {
            "ChangeOperation": [
                "create",
                "update",
                "delete",
                "move",
                "reorder",
                "bulk_refresh",
            ],
            "ChangeSourceKind": ["ost_visualizer", "external"],
            "ConflictDependency": ["changed", "deleted"],
            "CollaborationMutationType": [
                "takeoff_placement",
                "plan_items_delete",
                "plan_geometry",
                "takeoff_properties",
                "annotation_update",
                "plan_items_paste",
                "page_settings",
                "project_write",
                "project_import",
            ],
            "CollaborationShutdownState": [
                "running",
                "stop_requested",
                "draining",
                "closed",
                "cleanup_failed",
            ],
            "MutationOutcomeStatus": [
                "committed",
                "rejected",
                "conflict",
                "failed_before_commit",
                "committed_projection_failed",
                "commit_status_unknown",
                "cancelled_before_start",
            ],
            "MutationRejectionReason": ["bid_locked"],
            "PendingMutationState": [
                "queued",
                "executing",
                "projecting",
                "recovering",
                "uncertain",
            ],
            "PresenceMode": ["viewing", "editing"],
            "ReconciliationFailureKind": ["malformed_payload"],
            "SynchronizationConflictKind": [
                "optimistic_concurrency",
                "lease",
                "session",
            ],
            "SynchronizationState": [
                "stopped",
                "connecting",
                "catching_up",
                "healthy",
                "disconnected",
                "credential_required",
                "read_only",
                "conflicted",
                "reconciliation_required",
            ],
        }
        for name, values in expected.items():
            with self.subTest(enum=name):
                enum_class = getattr(collaboration_dtos, name)
                self.assertEqual([member.value for member in enum_class], values)
                for value in values:
                    self.assertIs(enum_class(value), enum_class(value))
                    self.assertEqual(enum_class(value).value, value)
        found = {
            n
            for n in dir(collaboration_dtos)
            if isinstance(getattr(collaboration_dtos, n), type)
            and issubclass(getattr(collaboration_dtos, n), enum.Enum)
            and getattr(collaboration_dtos, n).__module__ == collaboration_dtos.__name__
        }
        self.assertEqual(found, set(expected))


class CanonicalMutationHashTests(unittest.TestCase):
    def digest(self, text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def test_hash_is_the_sha256_of_compact_sorted_ascii_json(self):
        payload = {"b": [1, 2.5, "é", None, True], "a": {"z": b"\x01", "y": {3, 1, 2}}}
        expected = (
            '{"a":{"y":[1,2,3],"z":{"bytes":"01"}},"b":[1,2.5,"\\u00e9",null,true]}'
        )
        self.assertEqual(
            canonical_mutation_request_hash(payload), self.digest(expected)
        )
        self.assertEqual(canonical_mutation_payload(payload), json.loads(expected))
        self.assertEqual(canonical_mutation_request_hash([]), self.digest("[]"))
        self.assertEqual(canonical_mutation_request_hash({}), self.digest("{}"))
        self.assertEqual(canonical_mutation_request_hash(None), self.digest("null"))

    def test_logically_equal_payloads_hash_equally_regardless_of_container_kind_or_order(
        self,
    ):
        self.assertEqual(
            canonical_mutation_request_hash({"b": 1, "a": (1, 2)}),
            canonical_mutation_request_hash({"a": [1, 2], "b": 1}),
        )
        self.assertEqual(
            canonical_mutation_request_hash({"s": {3, 10, 2}}),
            canonical_mutation_request_hash({"s": frozenset({2, 3, 10})}),
        )
        self.assertNotEqual(
            canonical_mutation_request_hash({"a": [1, 2]}),
            canonical_mutation_request_hash({"a": [2, 1]}),
        )
        self.assertNotEqual(
            canonical_mutation_request_hash(1), canonical_mutation_request_hash("1")
        )
        self.assertNotEqual(
            canonical_mutation_request_hash(b"a"), canonical_mutation_request_hash("a")
        )

    def test_normalization_of_each_supported_value_kind(self):
        for value, wire in (
            (
                {"b": b"\xab", "a": {2, 1}, "c": (1, 2)},
                '{"a":[1,2],"b":{"bytes":"ab"},"c":[1,2]}',
            ),
            ({"s": {"b", "a"}, "n": {3, 10, 2}}, '{"n":[10,2,3],"s":["a","b"]}'),
            ({(1, 2), (0, 1)}, "[[0,1],[1,2]]"),
            ({5: "x", "a": 1}, '{"5":"x","a":1}'),
            (MutationOutcomeStatus.COMMITTED, '"committed"'),
            (
                ResourceRef("page", "7"),
                '{"bid_uid":null,"resource_id":"7","resource_type":"page"}',
            ),
            (True, "true"),
            (0, "0"),
        ):
            with self.subTest(wire=wire):
                self.assertEqual(
                    canonical_mutation_request_hash(value), self.digest(wire)
                )
        with self.assertRaisesRegex(
            TypeError, "^Unsupported collaboration mutation payload value: object$"
        ):
            canonical_mutation_request_hash(object())
        with self.assertRaisesRegex(
            TypeError, "Unsupported collaboration mutation payload value: complex"
        ):
            canonical_mutation_request_hash({"a": 1j})

    def test_non_finite_numbers_cannot_be_hashed(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                canonical_mutation_request_hash({"a": value})


class SessionIdentityComparisonTests(unittest.TestCase):
    def test_session_ids_compare_as_uuids_and_anything_unusable_never_matches(self):

        text = "12345678-1234-5678-1234-567812345678"
        self.assertIs(session_identities_equal(text, text), True)
        self.assertIs(session_identities_equal(text, text.upper()), True)
        self.assertIs(session_identities_equal(text, "{" + text + "}"), True)
        self.assertIs(session_identities_equal(text, text.replace("-", "")), True)
        self.assertIs(
            session_identities_equal(text, "12345678-1234-5678-1234-567812345679"),
            False,
        )
        for left, right in (
            (None, text),
            (text, None),
            ("", text),
            (text, ""),
            (None, None),
            ("", ""),
        ):
            self.assertIs(session_identities_equal(left, right), False)
        for left, right in (
            ("not-a-uuid", text),
            (text, "not-a-uuid"),
            ("x", "x"),
            ("1" * 10, "1" * 10),
        ):
            self.assertIs(session_identities_equal(left, right), False)


class PayloadValidationMessageTests(unittest.TestCase):
    def failure(self, factory):
        with self.assertRaises(ValueError) as raised:
            factory()
        return str(raised.exception)

    def test_project_write_vocabulary_and_value_rules(self):
        kinds = [
            "apply_ai_changeset",
            "undo_ai_changeset",
            "create_condition",
            "create_condition_folder",
            "create_bid",
            "create_project",
            "delete_bids",
            "delete_condition_folders",
            "delete_conditions",
            "delete_pages",
            "delete_projects",
            "duplicate_bids",
            "duplicate_conditions",
            "insert_layer",
            "delete_layer",
            "delete_layers",
            "rename_condition_folder",
            "rename_project",
            "renumber_conditions",
            "swap_layers",
            "update_conditions",
            "update_bid_job_status",
            "update_all_layers_show",
            "move_bids",
            "rename_layer",
            "save_bid_areas",
            "save_condition_types",
            "save_cover_sheet",
            "save_default_layers",
            "save_employees",
            "save_job_statuses",
            "save_pay_classes",
        ]
        self.assertEqual(len(kinds), 32)
        for kind in kinds:
            with self.subTest(kind=kind):
                payload = ProjectWritePayload.from_values(kind, {"b": 1, "a": [1]})
                self.assertEqual(payload.write_kind, kind)
                self.assertEqual(payload.values_json, '{"a":[1],"b":1}')
        for bad in ("", "Create_Bid", "create_bids", "delete", None):
            self.assertEqual(
                self.failure(lambda bad=bad: ProjectWritePayload.from_values(bad, {})),
                "Unsupported queued project write",
            )
        self.assertEqual(
            self.failure(
                lambda: ProjectWritePayload(write_kind="create_bid", values_json="{")
            ),
            "Project write values must be valid JSON",
        )
        self.assertEqual(
            self.failure(
                lambda: ProjectWritePayload(write_kind="create_bid", values_json=None)
            ),
            "Project write values must be valid JSON",
        )
        for text in ("[]", "1", "null", '"x"'):
            self.assertEqual(
                self.failure(
                    lambda text=text: ProjectWritePayload(
                        write_kind="create_bid", values_json=text
                    )
                ),
                "Project write values must be a JSON object",
            )
        self.assertEqual(
            ProjectWritePayload.from_values("create_bid", {"é": 1}).values_json,
            '{"\\u00e9":1}',
        )

    def test_page_setting_and_plan_property_payloads_state_their_rules(self):
        for factory, kind_field, kind, messages in (
            (
                PageSettingsPayload,
                "setting_kind",
                "scale",
                (
                    "Unsupported page setting mutation",
                    "Page setting updates must be valid JSON",
                    "Page setting updates must be a non-empty list",
                ),
            ),
            (
                PlanPropertyPayload,
                "property_kind",
                "takeoff_text",
                (
                    "Unsupported plan property mutation",
                    "Plan property updates must be valid JSON",
                    "Plan property updates must be a non-empty list",
                ),
            ),
        ):
            kind_message, json_message, list_message = messages
            for chosen_kind, text, message in (
                (kind, "[]", list_message),
                (kind, "{}", list_message),
                (kind, "1", list_message),
                (kind, "[", json_message),
                ("not-a-kind", '[{"a":1}]', kind_message),
            ):
                with self.subTest(payload=factory.__name__, updates=text):
                    self.assertEqual(
                        self.failure(
                            partial(
                                factory,
                                **{kind_field: chosen_kind, "updates_json": text},
                            )
                        ),
                        message,
                    )

    def test_plan_item_paste_payload_states_each_alignment_and_identity_rule(self):

        def takeoff(parent=None):
            return InsertTakeoffSpec("c", "p", "0", [1.0, 2.0], parent_uid=parent)

        def annotation(kind="rect"):
            return InsertAnnotationSpec("p", kind, [1.0], "#000000", 1.0)

        def build(**kwargs):
            return lambda: PlanItemsPastePayload(
                source_bid_uid="s", destination_bid_uid="d", **kwargs
            )

        self.assertEqual(
            self.failure(build(takeoff_source_uids=("a",), takeoff_specs=())),
            "Paste takeoff sources and specifications must align",
        )
        self.assertEqual(
            self.failure(
                build(annotation_source_uids=("rect/1",), annotation_specs=())
            ),
            "Paste annotation sources and specifications must align",
        )
        self.assertEqual(
            self.failure(build()), "A plan-item paste requires at least one item"
        )
        self.assertEqual(
            self.failure(
                build(
                    takeoff_source_uids=("a", "a"), takeoff_specs=(takeoff(), takeoff())
                )
            ),
            "Paste takeoff source identities must be unique",
        )
        for external in (("zz",), ("a", "a")):
            self.assertEqual(
                self.failure(
                    build(
                        takeoff_source_uids=("a", "b"),
                        takeoff_specs=(takeoff(), takeoff()),
                        takeoff_external_parent_sources=external,
                    )
                ),
                "Existing-parent bindings must name unique paste Takeoff sources",
            )
        for parent in (None, "", "0", "None"):
            self.assertEqual(
                self.failure(
                    build(
                        takeoff_source_uids=("a",),
                        takeoff_specs=(takeoff(parent),),
                        takeoff_external_parent_sources=("a",),
                    )
                ),
                "An existing-parent binding requires a parent UID",
            )
        PlanItemsPastePayload(
            source_bid_uid="s",
            destination_bid_uid="d",
            takeoff_source_uids=("a", "b"),
            takeoff_specs=(takeoff("7"), takeoff(None)),
            takeoff_external_parent_sources=("a",),
        )
        self.assertEqual(
            self.failure(
                build(
                    annotation_source_uids=("rect/1", "rect/1"),
                    annotation_specs=(annotation(), annotation()),
                )
            ),
            "Paste annotation source identities must be unique",
        )
        self.assertEqual(
            self.failure(
                build(
                    annotation_source_uids=("oval/1",),
                    annotation_specs=(annotation("rect"),),
                )
            ),
            "Paste annotation sources must use type-qualified identities",
        )

    def test_resource_ref_and_concurrency_token_state_their_limits(self):
        self.assertEqual(
            self.failure(lambda: ResourceRef("", "1")),
            "Resource type must contain 1 to 64 characters",
        )
        self.assertEqual(
            self.failure(lambda: ResourceRef("t" * 65, "1")),
            "Resource type must contain 1 to 64 characters",
        )
        self.assertEqual(
            self.failure(lambda: ResourceRef("page", "")),
            "Resource ID must contain 1 to 128 characters",
        )
        self.assertEqual(
            self.failure(lambda: ResourceRef("page", "i" * 129)),
            "Resource ID must contain 1 to 128 characters",
        )
        ResourceRef("page", "i" * 128)
        self.assertEqual(
            self.failure(lambda: ConcurrencyToken.from_database(b"1234567")),
            "SQL Server rowversion tokens must contain 8 bytes",
        )
        self.assertEqual(
            self.failure(lambda: ConcurrencyToken.from_database(None)),
            "SQL Server returned an invalid rowversion token",
        )

    def test_edit_lease_results_require_a_handle_exactly_when_granted(self):
        expected = "A granted edit lease requires its handle, and a denial cannot carry a handle."
        self.assertEqual(self.failure(lambda: EditLeaseResult(granted=True)), expected)
        self.assertEqual(
            self.failure(lambda: EditLeaseResult(granted=False, handle=object())),
            expected,
        )
        self.assertIs(EditLeaseResult(granted=False).granted, False)


class CanonicalSetOrderingTests(unittest.TestCase):
    def test_set_members_are_ordered_by_their_ascii_escaped_json_text(self):
        # "\u00e9" sorts before "z" only because ordering uses the escaped (ASCII) form.
        self.assertEqual(
            canonical_mutation_request_hash({"z", "\u00e9"}),
            hashlib.sha256(rb'["\u00e9","z"]').hexdigest(),
        )


class CanonicalSetSeparatorOrderingTests(unittest.TestCase):
    def test_set_members_compare_using_compact_json_text(self):
        # "[1,2]" < "[1.5]" because "," sorts before "." in the compact form.
        self.assertEqual(
            canonical_mutation_request_hash({(1, 2), (1.5,)}),
            hashlib.sha256(b"[[1,2],[1.5]]").hexdigest(),
        )


class NonJsonNativePayloadValueTests(unittest.TestCase):
    """Dates and decimals use the OST text form that every reader parses back."""

    BID_DATE = dt.datetime(2026, 11, 20, 8, 30, 0)

    def test_cover_sheet_values_round_trip_through_the_readers_other_clients_use(self):

        values = {
            "bid_date": self.BID_DATE,
            "job_name": "Captured",
            "bid_no": 7,
            "pages": [{"uid": "42", "width": 42.0}],
        }
        payload = ProjectWritePayload.from_values("save_cover_sheet", values)
        decoded = json.loads(payload.values_json)
        self.assertEqual(decoded["bid_date"], "2026 11 20 8 30 0")
        # SQL and Access reads deliver BidDate through serialize_value.
        self.assertEqual(decoded["bid_date"], serialize_value(self.BID_DATE))
        # OST/OSP import and the Cover Sheet editor parse that text back.
        import_reader = object.__new__(ImportOperationsMixin)
        self.assertEqual(
            import_reader._convert_access_value(decoded["bid_date"], "datetime"),
            self.BID_DATE,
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
        self.assertIs(values["bid_date"], self.BID_DATE)

    def test_missing_bid_date_stays_json_null(self):
        payload = ProjectWritePayload.from_values(
            "save_cover_sheet", {"bid_date": None}
        )
        self.assertEqual(payload.values_json, '{"bid_date":null}')

    def test_every_payload_encoder_and_the_request_hash_share_one_text_form(self):
        values = {
            "at": self.BID_DATE,
            "day": dt.date(2026, 3, 4),
            "amount": Decimal("1.2500"),
            "whole": Decimal("12.0"),
        }
        expected = {
            "amount": "1.25",
            "at": "2026 11 20 8 30 0",
            "day": "2026 3 4 0 0 0",
            "whole": "12",
        }
        encoders = {
            "project write": lambda: json.loads(
                ProjectWritePayload.from_values("create_bid", values).values_json
            ),
            "plan property": lambda: json.loads(
                PlanPropertyPayload.from_updates("takeoff_text", [values]).updates_json
            )[0],
            "page setting": lambda: json.loads(
                PageSettingsPayload.from_updates("name", [values]).updates_json
            )[0],
        }
        for name, encode in encoders.items():
            with self.subTest(encoder=name):
                self.assertEqual(encode(), expected)
        self.assertEqual(
            canonical_mutation_request_hash(values),
            canonical_mutation_request_hash(expected),
        )

    def test_unsupported_and_non_finite_values_are_still_refused(self):
        attempts = {
            "project write": lambda value: ProjectWritePayload.from_values(
                "create_bid", {"a": value}
            ),
            "plan property": lambda value: PlanPropertyPayload.from_updates(
                "takeoff_text", [{"a": value}]
            ),
            "page setting": lambda value: PageSettingsPayload.from_updates(
                "name", [{"a": value}]
            ),
            "request hash": lambda value: canonical_mutation_request_hash({"a": value}),
        }
        for name, attempt in attempts.items():
            with self.subTest(encoder=name):
                with self.assertRaisesRegex(
                    TypeError,
                    "^Unsupported collaboration mutation payload value: time$",
                ):
                    attempt(dt.time(8, 30))
                with self.assertRaisesRegex(ValueError, "^Non-finite decimal"):
                    attempt(Decimal("NaN"))


class LockHolderMessageTests(unittest.TestCase):
    def test_the_refusal_names_the_holders_user_and_computer_when_known(self):
        cases = (
            (LockHolder("Ana", "PC-7"), "This item is being edited by Ana on PC-7."),
            (LockHolder("Ana", ""), "This item is being edited by Ana."),
            (
                LockHolder("Ana", "PC-7", 3),
                "3 of these items are being edited, the first by Ana on PC-7.",
            ),
            (
                LockHolder("Ana", "", 2),
                "2 of these items are being edited, the first by Ana.",
            ),
        )
        for holder, message in cases:
            with self.subTest(holder=holder):
                self.assertEqual(lock_holder_message(holder), message)
        self.assertEqual(LockHolder("Ana", "PC-7").item_count, 1)

    def test_a_holder_without_a_user_name_is_another_user(self):
        for holder in (None, LockHolder("", ""), LockHolder("", "PC-7", 3)):
            with self.subTest(holder=holder):
                self.assertEqual(
                    lock_holder_message(holder),
                    "This item is being edited by another user.",
                )

    def test_a_conflict_and_a_held_lock_carry_an_optional_holder(self):
        resource = ResourceRef("takeoff", "10", 8)
        self.assertIsNone(
            SynchronizationConflict("db", resource, "changed").lock_holder
        )
        holder = LockHolder("Ana", "PC-7")
        conflict = SynchronizationConflict("db", resource, "held", lock_holder=holder)
        self.assertIs(conflict.lock_holder, holder)
        lock = collaboration_dtos.ResourceLock("db", resource, "token")
        self.assertIsNone(lock.holder)
        held = collaboration_dtos.ResourceLock("db", resource, "token", holder)
        self.assertIs(held.holder, holder)


class AppendOnlyCollectionTests(unittest.TestCase):
    """2026-12-18: two users placing takeoffs or annotations in one bid each
    change the bid's takeoff or annotation list, so checking that list's
    version made the second placement stale. A placement or paste only adds
    to those lists; every other write and every other list keeps its check."""

    def test_a_placement_or_paste_only_appends_to_the_plan_item_lists(self):
        takeoffs = ResourceRef("takeoffs_collection", "8", 8)
        annotations = ResourceRef("annotations_collection", "8", 8)
        conditions = ResourceRef("conditions_collection", "8", 8)
        takeoff = ResourceRef("takeoff", "10", 8)
        page = ResourceRef("page", "20", 8)
        placement = CollaborationMutationType.TAKEOFF_PLACEMENT
        paste = CollaborationMutationType.PLAN_ITEMS_PASTE
        for mutation_type, resource, appends in (
            (placement, takeoffs, True),
            (placement.value, takeoffs, True),
            (placement, annotations, False),
            (placement, page, False),
            (paste, takeoffs, True),
            (paste, annotations, True),
            (paste, conditions, False),
            (paste, takeoff, False),
            (paste, page, False),
        ):
            with self.subTest(mutation_type=mutation_type, resource=resource):
                self.assertIs(
                    collaboration_dtos.appends_to_collection(mutation_type, resource),
                    appends,
                )

    def test_every_other_write_keeps_the_list_check(self):
        for mutation_type in CollaborationMutationType:
            if mutation_type in {
                CollaborationMutationType.TAKEOFF_PLACEMENT,
                CollaborationMutationType.PLAN_ITEMS_PASTE,
            }:
                continue
            for resource_type in (
                "takeoffs_collection",
                "annotations_collection",
                "conditions_collection",
            ):
                with self.subTest(mutation_type=mutation_type, type=resource_type):
                    self.assertFalse(
                        collaboration_dtos.appends_to_collection(
                            mutation_type, ResourceRef(resource_type, "8", 8)
                        )
                    )

    def test_only_placements_and_pastes_ask_for_their_placers_locks(self):
        asking = {
            CollaborationMutationType.TAKEOFF_PLACEMENT,
            CollaborationMutationType.PLAN_ITEMS_PASTE,
        }
        for mutation_type in CollaborationMutationType:
            with self.subTest(mutation_type=mutation_type):
                self.assertIs(
                    collaboration_dtos.requests_placer_locks(mutation_type.value),
                    mutation_type in asking,
                )
        self.assertEqual(
            collaboration_dtos.PLACER_LOCKED_RESOURCE_TYPES,
            frozenset({"takeoff", "annotation"}),
        )

    def test_kept_writes_are_given_up_after_ten_minutes(self):
        self.assertEqual(collaboration_dtos.KEPT_WRITES_MAX_SECONDS, 10 * 60)

    def test_a_held_list_is_waited_for_a_few_seconds(self):

        self.assertGreaterEqual(collaboration_dtos.APPEND_LOCK_WAIT_SECONDS, 1)
        self.assertLessEqual(collaboration_dtos.APPEND_LOCK_WAIT_SECONDS, 5)
        self.assertGreater(collaboration_dtos.APPEND_LOCK_RETRY_SECONDS, 0)
        self.assertLess(
            collaboration_dtos.APPEND_LOCK_RETRY_SECONDS,
            collaboration_dtos.APPEND_LOCK_WAIT_SECONDS,
        )
