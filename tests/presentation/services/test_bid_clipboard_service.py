import unittest

from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyBidInfo,
    HierarchyData,
    HierarchyFileEntry,
    HierarchyProjectInfo,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.project_constants import DELETED_BIDS_PROJECT_UID
from ost_visualizer.presentation.services.bid_clipboard_service import (
    BidClipboardService,
)


class BidClipboardUnloadTests(unittest.TestCase):
    def test_bid_clipboard_file_unload_invalidates_equivalent_source_path(self):
        clipboard = BidClipboardService()
        clipboard.cut([BidRef("C:/jobs/test.mdb", "bid-1")])
        revision_before_unload = clipboard.ownership_revision
        self.assertTrue(clipboard.clear_for_file("C:\\jobs\\test.mdb"))
        self.assertFalse(clipboard.has_content())
        self.assertFalse(clipboard.is_cut)
        self.assertEqual(clipboard.bid_refs, [])
        self.assertGreater(clipboard.ownership_revision, revision_before_unload)

    def test_unloading_unrelated_or_blank_file_keeps_clipboard(self):
        clipboard = BidClipboardService()
        bid_ref = BidRef("C:/jobs/test.mdb", "bid-1")
        clipboard.cut([bid_ref])
        revision = clipboard.ownership_revision
        self.assertFalse(clipboard.clear_for_file("C:/jobs/other.mdb"))
        self.assertFalse(clipboard.clear_for_file(""))
        self.assertEqual(clipboard.bid_refs, [bid_ref])
        self.assertTrue(clipboard.is_cut)
        self.assertEqual(clipboard.ownership_revision, revision)

    def test_stale_cut_completion_cannot_consume_recopied_clipboard(self):
        clipboard = BidClipboardService()
        bid_ref = BidRef("C:/jobs/test.mdb", "bid-1")
        clipboard.cut([bid_ref])
        stale_revision = clipboard.ownership_revision
        clipboard.cut([bid_ref])
        self.assertFalse(clipboard.complete_cut(stale_revision, [bid_ref]))
        self.assertEqual(clipboard.bid_refs, [bid_ref])
        self.assertTrue(clipboard.complete_cut(clipboard.ownership_revision, [bid_ref]))
        self.assertFalse(clipboard.has_content())
        self.assertFalse(clipboard.is_cut)


class BidClipboardOwnershipTests(unittest.TestCase):
    FIRST = BidRef("C:/jobs/test.mdb", "bid-1")
    SECOND = BidRef("C:/jobs/test.mdb", "bid-2")
    OTHER_FILE = BidRef("C:/jobs/other.mdb", "bid-1")

    def test_a_copy_is_never_a_cut_and_replaces_one(self):
        clipboard = BidClipboardService()
        self.assertFalse(clipboard.has_content())
        self.assertFalse(clipboard.is_cut)
        clipboard.cut([self.FIRST])
        self.assertTrue(clipboard.has_content())
        self.assertTrue(clipboard.is_cut)
        clipboard.copy([self.SECOND])
        self.assertFalse(clipboard.is_cut)
        self.assertEqual(clipboard.bid_refs, [self.SECOND])
        clipboard.cut([])
        self.assertFalse(clipboard.is_cut)
        self.assertFalse(clipboard.has_content())

    def test_the_lists_given_and_returned_are_copies(self):
        clipboard = BidClipboardService()
        given = [self.FIRST]
        clipboard.copy(given)
        given.append(self.SECOND)
        clipboard.bid_refs.append(self.OTHER_FILE)
        self.assertEqual(clipboard.bid_refs, [self.FIRST])

    def test_the_source_is_compared_by_normalized_path(self):
        clipboard = BidClipboardService()
        self.assertFalse(clipboard.source_matches_file("C:/jobs/test.mdb"))
        clipboard.copy([self.FIRST, self.SECOND])
        self.assertTrue(clipboard.source_matches_file("C:\\jobs\\test.mdb"))
        self.assertFalse(clipboard.source_matches_file("C:/jobs/other.mdb"))
        self.assertFalse(clipboard.source_matches_file(""))

    def test_a_single_bid_has_a_source_and_shares_its_database(self):
        clipboard = BidClipboardService()
        self.assertTrue(clipboard.refs_share_database([self.FIRST]))
        clipboard.copy([self.FIRST])
        self.assertTrue(clipboard.source_matches_file("C:/jobs/test.mdb"))

    def test_bids_share_a_database_only_when_all_paths_match(self):
        same_file = BidRef("C:\\jobs\\test.mdb", "bid-2")
        share = BidClipboardService.refs_share_database
        self.assertTrue(share([self.FIRST, same_file]))
        self.assertFalse(share([self.FIRST, self.OTHER_FILE]))
        self.assertFalse(share([]))

    def test_a_partial_move_keeps_the_rest_cut(self):
        clipboard = BidClipboardService()
        clipboard.cut([self.FIRST, self.SECOND])
        revision = clipboard.ownership_revision
        self.assertFalse(clipboard.complete_cut(revision, [self.OTHER_FILE]))
        self.assertEqual(clipboard.ownership_revision, revision)
        self.assertTrue(clipboard.complete_cut(revision, [self.FIRST]))
        self.assertEqual(clipboard.bid_refs, [self.SECOND])
        self.assertTrue(clipboard.is_cut)
        self.assertFalse(clipboard.complete_cut(revision, [self.SECOND]))
        self.assertEqual(clipboard.bid_refs, [self.SECOND])

    def test_a_copy_is_not_consumed_by_a_finished_cut(self):
        clipboard = BidClipboardService()
        clipboard.copy([self.FIRST])
        self.assertFalse(
            clipboard.complete_cut(clipboard.ownership_revision, [self.FIRST])
        )
        self.assertEqual(clipboard.bid_refs, [self.FIRST])

    def test_every_change_of_ownership_has_a_new_revision(self):
        clipboard = BidClipboardService()
        revisions = [clipboard.ownership_revision]
        for change in (
            lambda: clipboard.cut([self.FIRST, self.SECOND]),
            clipboard.clear,
            lambda: clipboard.copy([self.FIRST]),
            lambda: clipboard.cut([self.FIRST, self.SECOND]),
            lambda: clipboard.complete_cut(clipboard.ownership_revision, [self.FIRST]),
            clipboard.clear,
        ):
            change()
            revisions.append(clipboard.ownership_revision)
        self.assertEqual(revisions, sorted(set(revisions)))


class BidClipboardReconcileTests(unittest.TestCase):
    FIRST = BidClipboardOwnershipTests.FIRST
    SECOND = BidClipboardOwnershipTests.SECOND

    def _hierarchy(self, *, orphans=(), projects=None, path="C:\\jobs\\test.mdb"):
        return HierarchyData(
            [
                HierarchyFileEntry(
                    file_path=path,
                    orphan_bids=[HierarchyBidInfo(uid) for uid in orphans],
                    bid_projects={
                        project_uid: HierarchyProjectInfo(
                            project_uid, bids=[HierarchyBidInfo(uid) for uid in uids]
                        )
                        for project_uid, uids in (projects or {}).items()
                    },
                )
            ]
        )

    def test_only_bids_that_still_exist_are_kept(self):
        clipboard = BidClipboardService()
        clipboard.cut([self.FIRST, self.SECOND])
        everything = self._hierarchy(orphans=["bid-1"], projects={"9": ["bid-2"]})
        self.assertFalse(clipboard.reconcile(everything))
        self.assertEqual(clipboard.bid_refs, [self.FIRST, self.SECOND])
        self.assertTrue(clipboard.reconcile(self._hierarchy(orphans=["bid-1"])))
        self.assertEqual(clipboard.bid_refs, [self.FIRST])
        self.assertTrue(clipboard.is_cut)
        other_file = self._hierarchy(orphans=["bid-1"], path="C:/jobs/other.mdb")
        self.assertTrue(clipboard.reconcile(other_file))
        self.assertEqual(clipboard.bid_refs, [])
        self.assertFalse(clipboard.is_cut)

    def test_a_bid_in_deleted_bids_is_dropped(self):
        clipboard = BidClipboardService()
        clipboard.copy([self.FIRST, self.SECOND])
        hierarchy = self._hierarchy(
            projects={DELETED_BIDS_PROJECT_UID: ["bid-1"], "9": ["bid-2"]}
        )
        self.assertTrue(clipboard.reconcile(hierarchy))
        self.assertEqual(clipboard.bid_refs, [self.SECOND])

    @staticmethod
    def _listed(guid):
        return HierarchyData(
            [
                HierarchyFileEntry(
                    file_path="C:\\jobs\\test.mdb",
                    orphan_bids=[HierarchyBidInfo("bid-1", guid=guid)],
                )
            ]
        )

    def test_another_bid_with_the_same_number_is_dropped_and_can_be_copied(self):
        clipboard = BidClipboardService()
        clipboard.cut([self.FIRST])
        self.assertFalse(clipboard.reconcile(self._listed("{A}")))
        self.assertFalse(clipboard.reconcile(self._listed("{A}")))
        self.assertTrue(clipboard.reconcile(self._listed("{B}")))
        self.assertEqual(clipboard.bid_refs, [])
        self.assertFalse(clipboard.is_cut)
        clipboard.copy([self.FIRST])
        self.assertFalse(clipboard.reconcile(self._listed("{B}")))
        self.assertEqual(clipboard.bid_refs, [self.FIRST])

    def test_a_bid_without_a_guid_is_kept(self):
        clipboard = BidClipboardService()
        clipboard.copy([self.FIRST])
        for _reload in range(2):
            self.assertFalse(clipboard.reconcile(self._listed("")))
        self.assertEqual(clipboard.bid_refs, [self.FIRST])

    def test_a_replaced_bid_without_a_guid_is_known_by_its_name(self):
        def listed(guid, name):
            hierarchy = self._listed(guid)
            hierarchy.loaded_files[0].orphan_bids[0].name = name
            return hierarchy

        for before, after, kept in (
            ("", "", False),
            ("{A}", "", False),
            ("", "{B}", False),
            ("{A}", "{A}", True),
        ):
            with self.subTest(before=before, after=after):
                clipboard = BidClipboardService()
                clipboard.copy([self.FIRST])
                clipboard.reconcile(listed(before, "Old"))
                clipboard.reconcile(listed(after, "New"))
                self.assertEqual(clipboard.bid_refs, [self.FIRST] if kept else [])
