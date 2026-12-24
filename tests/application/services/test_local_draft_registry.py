import threading
import unittest
from dataclasses import replace

from ost_visualizer.application.dtos.collaboration_dtos import (
    ChangeOperation,
    ConcurrencyToken,
    ResourceLock,
    ResourceRef,
)
from ost_visualizer.application.dtos.local_draft_dtos import (
    LocalDraftConflict,
    LocalDraftState,
)
from ost_visualizer.application.services.local_draft_registry import (
    LocalDraftRegistry,
    new_draft,
)
from ost_visualizer.shared.texts import (
    LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR,
)
from tests.helpers.lock_guard import guard_mapping
from tests.helpers.sql.collaboration import _change


class LocalDraftRegistryCollaborationTests(unittest.TestCase):
    def test_a_selected_takeoff_does_not_block_editing_its_condition(self):
        # 2026-12-16: a selected takeoff (its Condition is a dependency) made
        # the Edit Condition dialog fail with "A local edit already owns one
        # of the requested resources." for as long as it stayed selected. The
        # server locks only affected resources; so does the registry now.
        condition = ResourceRef("condition", "42", 8)
        takeoff = ResourceRef("takeoff", "395", 8)
        drafts = LocalDraftRegistry()
        draft = drafts.begin(
            draft_type="takeoff-geometry",
            database_id="database",
            bid_uid=8,
            page_uid=3,
            owning_surface="plan-view",
            affected_resources=(takeoff,),
            dependency_resources=(condition,),
        )
        dialog = drafts.begin(
            draft_type="condition-properties",
            database_id="database",
            bid_uid=8,
            page_uid=None,
            owning_surface="condition-dialog",
            affected_resources=(condition,),
        )
        self.assertIs(drafts.get(draft.draft_id), draft)
        self.assertIs(drafts.get(dialog.draft_id), dialog)
        with self.assertRaisesRegex(ValueError, "already open for editing"):
            drafts.begin(
                draft_type="takeoff-geometry",
                database_id="database",
                bid_uid=8,
                page_uid=3,
                owning_surface="detached-plan",
                affected_resources=(takeoff,),
            )
        with self.assertRaisesRegex(ValueError, "already open for editing"):
            drafts.begin(
                draft_type="condition-properties",
                database_id="database",
                bid_uid=8,
                page_uid=None,
                owning_surface="condition-dialog",
                affected_resources=(condition,),
            )

    def test_local_draft_overlap_ignores_optional_bid_context(self):
        drafts = LocalDraftRegistry()
        stored = ResourceRef("takeoff", "41")
        requested = ResourceRef("takeoff", "41", 7)
        drafts.begin(
            draft_type="takeoff-mutation",
            database_id="database",
            bid_uid=None,
            page_uid=None,
            owning_surface="plan-view",
            affected_resources=(stored,),
        )
        with self.assertRaisesRegex(ValueError, "already open for editing"):
            drafts.begin(
                draft_type="takeoff-mutation",
                database_id="database",
                bid_uid=7,
                page_uid=None,
                owning_surface="detached-plan",
                affected_resources=(requested,),
            )

    def test_local_draft_remote_conflict_ignores_optional_bid_context(self):
        drafts = LocalDraftRegistry()
        stored = ResourceRef("takeoff", "41")
        changed = ResourceRef("takeoff", "41", 7)
        draft = drafts.begin(
            draft_type="takeoff-mutation",
            database_id="database",
            bid_uid=None,
            page_uid=None,
            owning_surface="plan-view",
            affected_resources=(stored,),
        )
        drafts.activate(draft.draft_id, (), runtime_generation=1)
        conflicts = drafts.conflicts_for_changes(
            "database", (_change("database", changed, 2),)
        )
        self.assertEqual(
            conflicts,
            (
                LocalDraftConflict(
                    draft.draft_id, changed, "takeoff-mutation", "plan-view"
                ),
            ),
        )
        self.assertEqual(drafts.get(draft.draft_id).state, LocalDraftState.CONFLICTED)

    def test_local_draft_version_state_ignores_optional_bid_context(self):
        drafts = LocalDraftRegistry()
        stored = ResourceRef("takeoff", "41")
        contextual = ResourceRef("takeoff", "41", 7)
        original = ConcurrencyToken(b"\x00" * 7 + b"\x01")
        updated = ConcurrencyToken(b"\x00" * 7 + b"\x02")
        draft = drafts.begin(
            draft_type="takeoff-mutation",
            database_id="database",
            bid_uid=None,
            page_uid=None,
            owning_surface="plan-view",
            affected_resources=(stored,),
            base_tokens=((stored, original),),
        )
        self.assertEqual(drafts.base_token("database", contextual), original)
        drafts.apply_local_versions("database", {contextual: updated})
        self.assertEqual(drafts.base_token("database", contextual), updated)
        self.assertEqual(drafts.get(draft.draft_id).base_tokens, ((stored, updated),))

    def test_local_draft_tracks_active_editor_and_all_leases(self):
        first = ResourceRef("takeoff", "1", 8)
        second = ResourceRef("takeoff", "2", 8)
        drafts = LocalDraftRegistry()
        draft = drafts.begin(
            draft_type="takeoff-geometry",
            database_id="database",
            bid_uid=8,
            page_uid=3,
            owning_surface="detached-2d",
            affected_resources=(first, second),
            operation_id="move-takeoffs",
        )
        locks = (
            ResourceLock("database", first, "first-token"),
            ResourceLock("database", second, "second-token"),
        )
        drafts.activate(draft.draft_id, locks, runtime_generation=7)
        active = drafts.get(draft.draft_id)
        self.assertEqual(
            active,
            replace(
                draft, state=LocalDraftState.ACTIVE, leases=locks, runtime_generation=7
            ),
        )
        self.assertEqual(draft.state, LocalDraftState.PENDING)
        self.assertEqual(draft.leases, ())
        drafts.finish(draft.draft_id)
        self.assertIsNone(drafts.get(draft.draft_id))


class BidCollectionDraftConflictTests(unittest.TestCase):
    def begin(self, drafts, resource, database="database", dependency=False):
        draft = drafts.begin(
            draft_type="conditions_editor",
            database_id=database,
            bid_uid=resource.bid_uid,
            page_uid=None,
            owning_surface="condition-sidebar",
            affected_resources=(
                (ResourceRef("bid", str(resource.bid_uid), resource.bid_uid),)
                if dependency
                else (resource,)
            ),
            dependency_resources=(resource,) if dependency else (),
        )
        drafts.activate(draft.draft_id, (), runtime_generation=1)
        return drafts.get(draft.draft_id)

    def test_collection_changes_conflict_with_entities_and_dependencies(self):
        for family, entity in (
            ("conditions_collection", "condition"),
            ("conditions_collection", "condition_folder"),
            ("areas_collection", "area"),
            ("pages_collection", "page"),
            ("layers_collection", "layer"),
            ("takeoffs_collection", "takeoff"),
        ):
            for dependency in (False, True):
                with self.subTest(family=family, entity=entity, dependency=dependency):
                    registry = LocalDraftRegistry()
                    draft = self.begin(
                        registry, ResourceRef(entity, "42", 8), dependency=dependency
                    )
                    incoming = ResourceRef(family, "8", 8)
                    conflicts = registry.conflicts_for_changes(
                        "database",
                        (
                            _change("database", incoming),
                            _change("database", incoming, 2),
                        ),
                    )
                    self.assertEqual(
                        conflicts,
                        (
                            LocalDraftConflict(
                                draft.draft_id,
                                incoming,
                                "conditions_editor",
                                "condition-sidebar",
                            ),
                        ),
                    )
                    self.assertEqual(
                        registry.get(draft.draft_id),
                        replace(draft, state=LocalDraftState.CONFLICTED),
                    )

    def test_collection_isolation_and_exact_match_controls(self):
        resource = ResourceRef("condition", "42", 8)
        for database, incoming in (
            ("database", ResourceRef("conditions_collection", "9", 9)),
            ("other", ResourceRef("conditions_collection", "8", 8)),
            ("database", ResourceRef("pages_collection", "8", 8)),
            ("database", ResourceRef("condition", "43", 8)),
        ):
            with self.subTest(database=database, incoming=incoming):
                drafts = LocalDraftRegistry()
                draft = self.begin(drafts, resource)
                self.assertEqual(
                    drafts.conflicts_for_changes(
                        database, (_change(database, incoming),)
                    ),
                    (),
                )
                self.assertEqual(
                    drafts.get(draft.draft_id).state, LocalDraftState.ACTIVE
                )
        for exact in (resource, ResourceRef("cover_sheet", "8", 8)):
            drafts = LocalDraftRegistry()
            draft = self.begin(drafts, exact)
            self.assertEqual(
                [
                    c.draft_id
                    for c in drafts.conflicts_for_changes(
                        "database", (_change("database", exact),)
                    )
                ],
                [draft.draft_id],
            )


class EntityCollectionDraftConflictTests(unittest.TestCase):
    def begin(self, registry, collection):
        draft = registry.begin(
            draft_type="cover_sheet_editor",
            database_id="database",
            bid_uid=8,
            page_uid=None,
            owning_surface="cover-sheet-dialog",
            affected_resources=(ResourceRef("cover_sheet", "8", 8),),
            dependency_resources=(collection,),
        )
        registry.activate(draft.draft_id, (), runtime_generation=1)
        return registry.get(draft.draft_id)

    def test_isolation_and_exact_collection_control(self):
        scope = ResourceRef("areas_collection", "8", 8)
        for database, resource in (
            ("database", ResourceRef("area", "42", 9)),
            ("other", ResourceRef("area", "42", 8)),
            ("database", ResourceRef("condition", "42", 8)),
        ):
            with self.subTest(database=database, resource=resource):
                registry = LocalDraftRegistry()
                self.begin(registry, scope)
                self.assertEqual(
                    registry.conflicts_for_changes(
                        database, (_change(database, resource),)
                    ),
                    (),
                )
        registry = LocalDraftRegistry()
        draft = self.begin(registry, scope)
        self.assertEqual(
            [
                c.draft_id
                for c in registry.conflicts_for_changes(
                    "database", (_change("database", scope),)
                )
            ],
            [draft.draft_id],
        )

    def test_member_changes_conflict_once_with_collection_dependency(self):
        for family, entity in (
            ("areas_collection", "area"),
            ("conditions_collection", "condition"),
            ("conditions_collection", "condition_folder"),
            ("pages_collection", "page"),
            ("layers_collection", "layer"),
            ("takeoffs_collection", "takeoff"),
        ):
            with self.subTest(family=family, entity=entity):
                registry = LocalDraftRegistry()
                draft = self.begin(registry, ResourceRef(family, "8", 8))
                first = ResourceRef(entity, "42", 8)
                changes = (
                    _change("database", first),
                    _change("database", ResourceRef(entity, "43", 8), 2),
                )
                conflicts = registry.conflicts_for_changes("database", changes)
                self.assertEqual(
                    conflicts,
                    (
                        LocalDraftConflict(
                            draft.draft_id,
                            first,
                            "cover_sheet_editor",
                            "cover-sheet-dialog",
                        ),
                    ),
                )
                self.assertEqual(
                    registry.get(draft.draft_id),
                    replace(draft, state=LocalDraftState.CONFLICTED),
                )


class LocalDraftLifecycleTests(unittest.TestCase):
    def test_begin_snapshots_inputs_and_finish_releases_only_its_database_owner(self):
        registry = LocalDraftRegistry()
        first = ResourceRef("condition", "41", 8)
        second = ResourceRef("condition", "42", 8)
        token = ConcurrencyToken(b"\x01" * 8)
        resources = [second, first, first]
        versions = [(first, token)]
        options = {
            "draft_type": "editor",
            "database_id": "database",
            "bid_uid": 8,
            "page_uid": None,
            "owning_surface": "sidebar",
            "affected_resources": resources,
            "base_tokens": versions,
        }
        with self.assertRaisesRegex(ValueError, "at least one resource"):
            registry.begin(**dict(options, affected_resources=()))
        draft = registry.begin(**options)
        other = registry.begin(**dict(options, database_id="other"))
        resources.clear()
        versions.clear()
        self.assertEqual(draft.affected_resources, (first, second))
        self.assertEqual(draft.base_tokens, ((first, token),))
        self.assertEqual(draft.operation_id, "editor")
        registry.finish(draft.draft_id)
        registry.finish(draft.draft_id)
        self.assertIsNone(registry.get(draft.draft_id))
        self.assertIs(registry.get(other.draft_id), other)
        self.assertIsNone(registry.base_token("database", first))
        self.assertEqual(registry.base_token("other", first), token)
        for action in (
            lambda: registry.activate(draft.draft_id, (), runtime_generation=1),
            lambda: registry.set_base_tokens(draft.draft_id, ()),
        ):
            with self.assertRaisesRegex(ValueError, "no longer active"):
                action()
        self.assertIs(registry.get(other.draft_id), other)

    def test_base_token_replacement_is_detached_and_local_save_does_not_advance_dependencies(
        self,
    ):
        registry = LocalDraftRegistry()
        condition = ResourceRef("condition", "42", 8)
        takeoff = ResourceRef("takeoff", "1", 8)
        initial = ConcurrencyToken(b"\x01" * 8)
        current = ConcurrencyToken(b"\x02" * 8)
        draft = registry.begin(
            draft_type="geometry",
            database_id="database",
            bid_uid=8,
            page_uid=3,
            owning_surface="plan",
            affected_resources=(takeoff,),
            dependency_resources=(condition,),
        )
        versions = [(takeoff, initial), (condition, initial)]
        registry.set_base_tokens(draft.draft_id, versions)
        versions.clear()
        self.assertEqual(
            registry.get(draft.draft_id).base_tokens,
            ((condition, initial), (takeoff, initial)),
        )
        registry.apply_local_versions(
            "database", {condition: current, takeoff: current}
        )
        # A dependency keeps the version its draft began with; base_token
        # answers only for a resource some draft changes, because drafts may
        # now share a dependency.
        self.assertIsNone(registry.base_token("database", condition))
        self.assertEqual(registry.base_token("database", takeoff), current)
        self.assertEqual(
            registry.get(draft.draft_id).base_tokens,
            ((condition, initial), (takeoff, current)),
        )


class LocalDraftRegistryOwnershipTests(unittest.TestCase):
    def _begin(self, registry, affected, dependencies=(), database="database", **extra):
        return registry.begin(
            draft_type="editor",
            database_id=database,
            bid_uid=8,
            page_uid=3,
            owning_surface="surface",
            affected_resources=affected,
            dependency_resources=dependencies,
            **extra,
        )

    def test_begin_records_pending_ownership_exactly_as_requested(self):
        registry = LocalDraftRegistry()
        first = ResourceRef("takeoff", "1", 8)
        token = ConcurrencyToken(b"\x00" * 7 + b"\x05")
        named = self._begin(
            registry, (first,), base_tokens=((first, token),), operation_id="op-name"
        )
        unnamed = self._begin(
            registry, (ResourceRef("takeoff", "2", 8),), database="other"
        )
        self.assertEqual(
            (
                named.database_id,
                named.bid_uid,
                named.page_uid,
                named.owning_surface,
                named.draft_type,
                named.operation_id,
                named.state,
                named.runtime_generation,
                named.leases,
                named.base_tokens,
                named.dependency_resources,
            ),
            (
                "database",
                8,
                3,
                "surface",
                "editor",
                "op-name",
                LocalDraftState.PENDING,
                0,
                (),
                ((first, token),),
                (),
            ),
        )
        self.assertEqual(unnamed.operation_id, "editor")
        self.assertEqual(unnamed.base_tokens, ())
        self.assertNotEqual(named.draft_id, unnamed.draft_id)
        self.assertIs(registry.get(named.draft_id), named)
        self.assertIs(registry.get(unnamed.draft_id), unnamed)

    def test_disjoint_drafts_coexist_and_only_a_shared_affected_resource_is_refused(
        self,
    ):
        a = ResourceRef("takeoff", "1", 8)
        b = ResourceRef("takeoff", "2", 8)
        c = ResourceRef("condition", "9", 8)
        d = ResourceRef("condition", "10", 8)
        registry = LocalDraftRegistry()
        first = self._begin(registry, (a,), (c,))
        second = self._begin(registry, (b,), (d,))
        elsewhere = self._begin(registry, (a,), (c,), database="other")
        for draft in (first, second, elsewhere):
            self.assertIs(registry.get(draft.draft_id), draft)
        page = ResourceRef("page", "7", 8)
        with self.assertRaisesRegex(ValueError, "already open for editing"):
            self._begin(registry, (a,), ())
        shared = [
            self._begin(registry, affected, dependencies)
            for affected, dependencies in (
                ((c,), ()),  # affected vs an existing dependency
                ((page,), (b,)),  # a dependency vs an existing affected
                (
                    (ResourceRef("page", "8", 8),),
                    (d,),
                ),  # dependency vs dependency
            )
        ]
        for draft in (first, second, elsewhere, *shared):
            self.assertIs(registry.get(draft.draft_id), draft)

    def test_base_token_is_scoped_to_the_owning_database_and_resource(self):
        resource = ResourceRef("takeoff", "1", 8)
        other_resource = ResourceRef("takeoff", "2", 8)
        token = ConcurrencyToken(b"\x00" * 7 + b"\x07")
        registry = LocalDraftRegistry()
        self._begin(
            registry,
            (resource, other_resource),
            base_tokens=((resource, token),),
        )
        self.assertEqual(registry.base_token("database", resource), token)
        self.assertIsNone(registry.base_token("database", other_resource))
        self.assertIsNone(registry.base_token("other", resource))
        self.assertIsNone(
            registry.base_token("database", ResourceRef("takeoff", "3", 8))
        )

    def test_local_versions_only_touch_drafts_of_their_database_that_own_the_resource(
        self,
    ):
        resource = ResourceRef("takeoff", "1", 8)
        sibling = ResourceRef("takeoff", "2", 8)
        old = ConcurrencyToken(b"\x00" * 7 + b"\x01")
        new = ConcurrencyToken(b"\x00" * 7 + b"\x02")
        registry = LocalDraftRegistry()
        owner = self._begin(registry, (resource,), base_tokens=((resource, old),))
        bystander = self._begin(
            registry, (sibling,), base_tokens=((sibling, new), (resource, old))
        )
        elsewhere = self._begin(
            registry, (resource,), database="other", base_tokens=((resource, old),)
        )
        registry.apply_local_versions("database", {resource: new})
        self.assertEqual(registry.get(owner.draft_id).base_tokens, ((resource, new),))
        self.assertIs(registry.get(bystander.draft_id), bystander)
        self.assertIs(registry.get(elsewhere.draft_id), elsewhere)
        self.assertEqual(elsewhere.base_tokens, ((resource, old),))

    def test_every_public_operation_touches_the_table_only_while_locked(self):
        registry = LocalDraftRegistry()
        registry._drafts = guard_mapping(registry._lock, registry._drafts)
        resource = ResourceRef("takeoff", "1", 8)
        token = ConcurrencyToken(b"\x00" * 7 + b"\x01")
        draft = registry.begin(
            draft_type="takeoffs_editor",
            database_id="database",
            bid_uid=8,
            page_uid=3,
            owning_surface="surface",
            affected_resources=(resource,),
            base_tokens=((resource, token),),
        )
        registry.activate(draft.draft_id, (), runtime_generation=2)
        registry.get(draft.draft_id)
        registry.base_token("database", resource)
        self.assertTrue(registry.has_unsaved_editor_drafts("database"))
        registry.apply_local_versions("database", {resource: token})
        registry.set_base_tokens(draft.draft_id, ((resource, token),))
        registry.conflicts_for_changes("database", (_change("database", resource, 2),))
        with self.assertRaises(ValueError):
            self._begin(registry, (resource,))
        registry.finish(draft.draft_id)
        registry.finish(draft.draft_id)
        with self.assertRaises(ValueError):
            registry.activate(draft.draft_id, (), runtime_generation=2)
        with self.assertRaisesRegex(AssertionError, "without the lock"):
            registry._drafts.get(draft.draft_id)

    def test_racing_begins_for_one_resource_admit_exactly_one_owner(self):
        registry = LocalDraftRegistry()
        resource = ResourceRef("takeoff", "1", 8)
        racers = 8
        start = threading.Barrier(racers)
        outcomes = []

        def race():
            start.wait(10.0)
            try:
                outcomes.append(self._begin(registry, (resource,)))
            except ValueError as error:
                outcomes.append(str(error))

        threads = [threading.Thread(target=race) for _ in range(racers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10.0)
            self.assertFalse(thread.is_alive())
        owners = [item for item in outcomes if not isinstance(item, str)]
        self.assertEqual(len(owners), 1)
        self.assertEqual(
            [item for item in outcomes if isinstance(item, str)],
            [LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR] * (racers - 1),
        )
        self.assertIs(registry.get(owners[0].draft_id), owners[0])


class DraftConflictScopeTests(unittest.TestCase):
    def _active_draft(self, registry, affected, dependencies=(), bid_uid=8):
        draft = registry.begin(
            draft_type="editor",
            database_id="database",
            bid_uid=bid_uid,
            page_uid=None,
            owning_surface="surface",
            affected_resources=affected,
            dependency_resources=dependencies,
        )
        registry.activate(draft.draft_id, (), runtime_generation=1)
        return registry.get(draft.draft_id)

    def _conflicting_ids(self, registry, incoming):
        return [
            conflict.draft_id
            for conflict in registry.conflicts_for_changes(
                "database", (_change("database", incoming),)
            )
        ]

    def test_collection_change_without_bid_context_reaches_drafts_in_every_bid(self):
        for bid in (8, 9):
            with self.subTest(bid=bid):
                registry = LocalDraftRegistry()
                draft = self._active_draft(
                    registry, (ResourceRef("annotation", "rect/3", bid),), bid_uid=bid
                )
                incoming = ResourceRef("annotations_collection", "any", None)
                self.assertEqual(
                    self._conflicting_ids(registry, incoming), [draft.draft_id]
                )
        registry = LocalDraftRegistry()
        draft = self._active_draft(registry, (ResourceRef("annotation", "rect/3", 8),))
        self.assertEqual(
            self._conflicting_ids(
                registry, ResourceRef("annotations_collection", "9", 9)
            ),
            [],
        )
        self.assertEqual(registry.get(draft.draft_id).state, LocalDraftState.ACTIVE)

    def test_bid_less_collection_dependency_reaches_members_of_every_bid(self):
        for bid in (8, 9):
            with self.subTest(bid=bid):
                registry = LocalDraftRegistry()
                draft = self._active_draft(
                    registry,
                    (ResourceRef("cover_sheet", "8", 8),),
                    (ResourceRef("areas_collection", "any", None),),
                )
                self.assertEqual(
                    self._conflicting_ids(registry, ResourceRef("area", "5", bid)),
                    [draft.draft_id],
                )
        registry = LocalDraftRegistry()
        self._active_draft(
            registry,
            (ResourceRef("cover_sheet", "8", 8),),
            (ResourceRef("areas_collection", "8", 8),),
        )
        self.assertEqual(
            self._conflicting_ids(registry, ResourceRef("area", "5", 9)), []
        )

    def test_database_level_collections_conflict_only_on_exact_identity(self):
        for held, collection, member in (
            (
                ResourceRef("project", "9"),
                ResourceRef("projects_collection", "database"),
                ResourceRef("project", "10"),
            ),
            (
                ResourceRef("condition_type", "5"),
                ResourceRef("condition_types_collection", "database"),
                ResourceRef("condition_type", "6"),
            ),
            (
                ResourceRef("job_status", "5"),
                ResourceRef("job_statuses_collection", "database"),
                ResourceRef("job_status", "6"),
            ),
        ):
            with self.subTest(collection=collection.resource_type):
                registry = LocalDraftRegistry()
                draft = self._active_draft(registry, (held,), bid_uid=None)
                self.assertEqual(self._conflicting_ids(registry, collection), [])
                self.assertEqual(self._conflicting_ids(registry, member), [])
                self.assertEqual(
                    self._conflicting_ids(registry, held), [draft.draft_id]
                )
                registry = LocalDraftRegistry()
                draft = self._active_draft(registry, (held,), (collection,), None)
                self.assertEqual(self._conflicting_ids(registry, member), [])
                self.assertEqual(
                    self._conflicting_ids(registry, collection), [draft.draft_id]
                )
        registry = LocalDraftRegistry()
        self._active_draft(
            registry,
            (ResourceRef("cover_sheet", "8", 8),),
            (ResourceRef("projects_collection", "database"),),
        )
        self.assertEqual(
            self._conflicting_ids(registry, ResourceRef("bid", "8", 8)), []
        )

    def test_one_change_conflicts_with_every_overlapping_draft(self):
        registry = LocalDraftRegistry()
        shared = ResourceRef("conditions_collection", "8", 8)
        first = self._active_draft(
            registry, (ResourceRef("cover_sheet", "8", 8),), (shared,)
        )
        second = self._active_draft(registry, (ResourceRef("condition", "5", 8),))
        unrelated = self._active_draft(registry, (ResourceRef("page", "5", 8),))
        self.assertEqual(
            sorted(self._conflicting_ids(registry, shared)),
            sorted([first.draft_id, second.draft_id]),
        )
        self.assertEqual(registry.get(unrelated.draft_id).state, LocalDraftState.ACTIVE)


class UnsavedEditorDraftTests(unittest.TestCase):
    """2026-12-18: a stale write reloads without asking only when nothing
    local could be lost: an open editor (a dialog, the Conditions sidebar, the
    cover sheet) counts; a plan selection and a queued write do not."""

    TAKEOFF = ResourceRef("takeoff", "395", 8)

    def _registry(self, draft_type, surface, database_id="database"):
        registry = LocalDraftRegistry()
        draft = registry.begin(
            draft_type=draft_type,
            database_id=database_id,
            bid_uid=8,
            page_uid=None,
            owning_surface=surface,
            affected_resources=(self.TAKEOFF,),
        )
        return registry, draft

    def test_an_open_editor_is_an_unsaved_draft(self):
        for surface in ("main-window-dialog", "condition-sidebar", "cover-sheet"):
            with self.subTest(surface=surface):
                registry, draft = self._registry("takeoffs_editor", surface)
                self.assertTrue(registry.has_unsaved_editor_drafts("database"))
                self.assertFalse(registry.has_unsaved_editor_drafts("other"))
                registry.finish(draft.draft_id)
                self.assertFalse(registry.has_unsaved_editor_drafts("database"))

    def test_a_selection_or_a_queued_write_is_not(self):
        for draft_type, surface in (
            ("takeoffs_editor", "main-plan"),
            ("takeoffs_editor", "detached-plan"),
            ("takeoffs_mutation", "main-window-dialog"),
            ("takeoffs_mutation", "main-plan"),
        ):
            with self.subTest(draft_type=draft_type, surface=surface):
                registry, _draft = self._registry(draft_type, surface)
                self.assertFalse(registry.has_unsaved_editor_drafts("database"))


class ReferencedDependencyConflictTests(unittest.TestCase):
    takeoff = ResourceRef("takeoff", "7", 8)
    condition = ResourceRef("condition", "3", 8)

    def _draft(
        self, registry, *, writes_dependencies, granted=True, surface="main-plan"
    ):
        draft = registry.begin(
            draft_type="takeoff_editor",
            database_id="database",
            bid_uid=8,
            page_uid=None,
            owning_surface=surface,
            affected_resources=(self.takeoff,),
            dependency_resources=(self.condition,),
            writes_dependencies=writes_dependencies,
        )
        if granted:
            registry.activate(draft.draft_id, (), runtime_generation=1)
        return registry.get(draft.draft_id)

    def test_a_selection_still_waiting_for_its_lock_never_conflicts(self):
        """A draft whose locks were not granted yet (PENDING) holds no lock
        and no edit (2026-12-17): no change of its item or dependencies makes
        it stale, and it stays PENDING; once granted, the same change makes a
        dialog stale."""
        changes = (
            (self.takeoff, ChangeOperation.UPDATE),
            (self.takeoff, ChangeOperation.DELETE),
            (self.condition, ChangeOperation.DELETE),
            (self.condition, ChangeOperation.UPDATE),
            (ResourceRef("takeoffs_collection", "8", 8), ChangeOperation.UPDATE),
        )
        for writes_dependencies in (False, True):
            for resource, operation in changes:
                with self.subTest(
                    resource=resource,
                    operation=operation,
                    writes_dependencies=writes_dependencies,
                ):
                    registry = LocalDraftRegistry()
                    draft = self._draft(
                        registry,
                        writes_dependencies=writes_dependencies,
                        granted=False,
                    )
                    self.assertEqual(self._conflicts(registry, resource, operation), [])
                    self.assertEqual(
                        registry.get(draft.draft_id).state, LocalDraftState.PENDING
                    )
        registry = LocalDraftRegistry()
        draft = self._draft(
            registry, writes_dependencies=False, surface="condition-sidebar"
        )
        self.assertEqual(
            self._conflicts(registry, self.takeoff, ChangeOperation.UPDATE),
            [draft.draft_id],
        )

    def _conflicts(self, registry, resource, operation):
        return [
            conflict.draft_id
            for conflict in registry.conflicts_for_changes(
                "database", (_change("database", resource, operation=operation),)
            )
        ]

    def test_a_selection_conflicts_only_with_its_item_or_a_deleted_dependency(self):
        cases = (
            (self.condition, ChangeOperation.UPDATE, False),
            (
                ResourceRef("conditions_collection", "8", 8),
                ChangeOperation.UPDATE,
                False,
            ),
            (self.condition, ChangeOperation.DELETE, True),
            (self.takeoff, ChangeOperation.UPDATE, False),
            (self.takeoff, ChangeOperation.DELETE, True),
            # 2026-12-18: every create or delete in the bid also updates its
            # collection; a selection is told about its own item instead.
            (ResourceRef("takeoffs_collection", "8", 8), ChangeOperation.UPDATE, False),
            (
                ResourceRef("takeoffs_collection", "8", 8),
                ChangeOperation.BULK_REFRESH,
                True,
            ),
        )
        for resource, operation, conflicts in cases:
            with self.subTest(resource=resource, operation=operation):
                registry = LocalDraftRegistry()
                draft = self._draft(registry, writes_dependencies=False)
                self.assertEqual(
                    self._conflicts(registry, resource, operation),
                    [draft.draft_id] if conflicts else [],
                )
                self.assertEqual(
                    registry.get(draft.draft_id).state,
                    LocalDraftState.CONFLICTED if conflicts else LocalDraftState.ACTIVE,
                )

    def test_a_selection_ignores_the_collection_update_of_a_placement_or_delete(
        self,
    ):
        """2026-12-18: the other computer placed an item in the bid while this
        one had another item selected. The placement's collection UPDATE made
        the selection stale, which opened Reload / Discard Draft; a selection
        shows nothing of the collection, and a coalesced BULK_REFRESH (which
        can hide a delete of the item) still conflicts."""
        annotation = ResourceRef("annotation", "text/42", 8)
        layer = ResourceRef("layer", "3", 8)
        for surface in ("main-plan", "detached-plan"):
            for collection_type in (
                "annotations_collection",
                "takeoffs_collection",
                "pages_collection",
                "layers_collection",
            ):
                with self.subTest(surface=surface, collection=collection_type):
                    registry = LocalDraftRegistry()
                    draft = registry.begin(
                        draft_type="annotations_editor",
                        database_id="database",
                        bid_uid=8,
                        page_uid=None,
                        owning_surface=surface,
                        affected_resources=(annotation,),
                        dependency_resources=(layer,),
                        writes_dependencies=False,
                    )
                    registry.activate(draft.draft_id, (), runtime_generation=1)
                    incoming = ResourceRef(collection_type, "8", 8)
                    self.assertEqual(
                        self._conflicts(registry, incoming, ChangeOperation.UPDATE),
                        [],
                    )
                    self.assertEqual(
                        registry.get(draft.draft_id).state, LocalDraftState.ACTIVE
                    )
                    expected = (
                        [draft.draft_id]
                        if collection_type == "annotations_collection"
                        else []
                    )
                    self.assertEqual(
                        self._conflicts(
                            registry, incoming, ChangeOperation.BULK_REFRESH
                        ),
                        expected,
                    )
        for surface in ("condition-sidebar", "main-window-dialog"):
            with self.subTest(surface=surface):
                registry = LocalDraftRegistry()
                draft = self._draft(
                    registry, writes_dependencies=False, surface=surface
                )
                self.assertEqual(
                    self._conflicts(
                        registry,
                        ResourceRef("takeoffs_collection", "8", 8),
                        ChangeOperation.UPDATE,
                    ),
                    [draft.draft_id],
                )

    def test_a_selection_takes_an_update_of_its_item_in_place(self):
        """2026-12-17: the worker grants a lock before it polls, so an update
        committed before the grant arrives after it. A plan selection shows no
        uncommitted value: it keeps its lock and takes the update's version as
        its base, so its next write is not refused as stale. A dialog or form
        shows values read before the update and still conflicts."""
        for surface in ("main-plan", "detached-plan"):
            with self.subTest(surface=surface):
                registry = LocalDraftRegistry()
                draft = self._draft(
                    registry, writes_dependencies=False, surface=surface
                )
                change = _change("database", self.takeoff, 5)
                self.assertEqual(
                    registry.conflicts_for_changes("database", (change,)), ()
                )
                kept = registry.get(draft.draft_id)
                self.assertEqual(kept.state, LocalDraftState.ACTIVE)
                self.assertEqual(
                    kept.base_tokens, ((self.takeoff, change.resulting_version),)
                )
        for surface in ("condition-sidebar", "main-window-dialog", "ai-takeoff"):
            with self.subTest(surface=surface):
                registry = LocalDraftRegistry()
                draft = self._draft(
                    registry, writes_dependencies=False, surface=surface
                )
                self.assertEqual(
                    self._conflicts(registry, self.takeoff, ChangeOperation.UPDATE),
                    [draft.draft_id],
                )
        registry = LocalDraftRegistry()
        draft = self._draft(registry, writes_dependencies=True)
        self.assertEqual(
            self._conflicts(registry, self.takeoff, ChangeOperation.UPDATE),
            [draft.draft_id],
        )

    def test_a_queued_write_still_conflicts_with_any_change_to_a_dependency(self):
        for resource in (self.condition, ResourceRef("conditions_collection", "8", 8)):
            with self.subTest(resource=resource):
                registry = LocalDraftRegistry()
                draft = self._draft(registry, writes_dependencies=True)
                self.assertEqual(
                    self._conflicts(registry, resource, ChangeOperation.UPDATE),
                    [draft.draft_id],
                )


class SeveralDraftsTests(unittest.TestCase):
    FIRST = ResourceRef("takeoff", "1", 8)
    SECOND = ResourceRef("takeoff", "2", 8)
    THIRD = ResourceRef("takeoff", "3", 8)
    OLD = ConcurrencyToken((1).to_bytes(8, "big"))
    OLDER = ConcurrencyToken((9).to_bytes(8, "big"))

    def _draft(
        self,
        registry,
        affected,
        *,
        surface="condition-sidebar",
        database="database",
        granted=True,
        **extra,
    ):
        draft = registry.begin(
            draft_type="takeoffs_editor",
            database_id=database,
            bid_uid=8,
            page_uid=None,
            owning_surface=surface,
            affected_resources=affected,
            **extra,
        )
        if granted:
            registry.activate(draft.draft_id, (), runtime_generation=1)
        return draft

    def _selection(self, registry, affected, **extra):
        return self._draft(
            registry, affected, surface="main-plan", writes_dependencies=False, **extra
        )

    def test_a_draft_that_does_not_conflict_never_hides_a_later_one(self):
        own = _change("database", self.SECOND)
        shared = _change("database", self.FIRST)
        collection = _change("database", ResourceRef("takeoffs_collection", "8", 8))
        for label, begin_first, change in (
            (
                "another database",
                lambda r: self._draft(r, (self.FIRST,), database="other"),
                own,
            ),
            (
                "still waiting for its lock",
                lambda r: self._draft(r, (self.FIRST,), granted=False),
                own,
            ),
            (
                "selection that takes the update",
                lambda r: self._selection(r, (self.FIRST, self.THIRD)),
                shared,
            ),
            (
                "selection that ignores the collection",
                lambda r: self._selection(r, (self.FIRST,)),
                collection,
            ),
            ("another item", lambda r: self._draft(r, (self.THIRD,)), own),
        ):
            with self.subTest(label):
                registry = LocalDraftRegistry()
                first = begin_first(registry)
                state = registry.get(first.draft_id).state
                later = self._draft(
                    registry, (self.SECOND,), dependency_resources=(self.FIRST,)
                )
                self.assertEqual(
                    [
                        conflict.draft_id
                        for conflict in registry.conflicts_for_changes(
                            "database", (change,)
                        )
                    ],
                    [later.draft_id],
                )
                self.assertEqual(registry.get(first.draft_id).state, state)

    def test_a_draft_already_in_conflict_does_not_hide_the_next_one(self):
        registry = LocalDraftRegistry()
        first = self._draft(registry, (self.FIRST,))
        second = self._draft(registry, (self.SECOND,))
        conflicts = registry.conflicts_for_changes(
            "database",
            (
                _change("database", self.FIRST),
                _change("database", self.SECOND, 2),
            ),
        )
        self.assertEqual(
            [(conflict.draft_id, conflict.changed_resource) for conflict in conflicts],
            [(first.draft_id, self.FIRST), (second.draft_id, self.SECOND)],
        )

    def test_an_update_moves_only_the_base_of_its_own_item_in_a_selection(self):
        update = _change("database", self.FIRST, 12)
        for label, change, expected in (
            ("with a version", update, update.resulting_version),
            (
                "without a version",
                replace(update, resulting_version=None),
                self.OLDER,
            ),
        ):
            with self.subTest(label):
                registry = LocalDraftRegistry()
                draft = self._selection(
                    registry,
                    (self.FIRST, self.SECOND),
                    base_tokens=((self.FIRST, self.OLDER), (self.SECOND, self.OLD)),
                )
                self.assertEqual(
                    registry.conflicts_for_changes("database", (change,)), ()
                )
                kept = registry.get(draft.draft_id)
                self.assertEqual(kept.state, LocalDraftState.ACTIVE)
                self.assertEqual(
                    kept.base_tokens,
                    ((self.FIRST, expected), (self.SECOND, self.OLD)),
                )

    def test_the_delete_of_an_unrelated_item_keeps_a_selection(self):
        registry = LocalDraftRegistry()
        draft = self._selection(
            registry,
            (self.FIRST,),
            dependency_resources=(ResourceRef("condition", "3", 8),),
        )
        change = _change("database", self.SECOND, operation=ChangeOperation.DELETE)
        self.assertEqual(registry.conflicts_for_changes("database", (change,)), ())
        self.assertEqual(registry.get(draft.draft_id).state, LocalDraftState.ACTIVE)

    def test_a_saved_version_reaches_a_draft_opened_after_one_of_another_database(
        self,
    ):
        registry = LocalDraftRegistry()
        base = ((self.FIRST, self.OLD),)
        other = self._draft(registry, (self.FIRST,), database="other", base_tokens=base)
        draft = self._draft(registry, (self.FIRST,), base_tokens=base)
        registry.apply_local_versions("database", {self.FIRST: self.OLDER})
        self.assertEqual(
            registry.get(draft.draft_id).base_tokens, ((self.FIRST, self.OLDER),)
        )
        self.assertEqual(registry.get(other.draft_id).base_tokens, base)

    def _write(self, affected):
        return new_draft(
            draft_type="takeoffs_mutation",
            database_id="database",
            bid_uid=8,
            page_uid=None,
            owning_surface="main-plan",
            affected_resources=affected,
        )

    def test_a_write_on_a_shared_item_is_admitted_and_any_other_overlap_refused(self):
        registry = LocalDraftRegistry()
        self._selection(registry, (self.FIRST, self.SECOND))
        shared = frozenset({self.FIRST.lease_identity})
        write = self._write((self.FIRST,))
        self.assertIs(registry.add(write, shared_identities=shared), write)
        self.assertIs(registry.get(write.draft_id), write)
        refused = self._write((self.FIRST, self.SECOND))
        with self.assertRaisesRegex(ValueError, "already open for editing"):
            registry.add(refused, shared_identities=shared)
        self.assertIsNone(registry.get(refused.draft_id))

    def test_a_queued_write_is_named_by_its_type_and_covers_its_dependencies(self):
        write = self._write((self.FIRST,))
        self.assertEqual(write.operation_id, "takeoffs_mutation")
        self.assertIs(write.writes_dependencies, True)
