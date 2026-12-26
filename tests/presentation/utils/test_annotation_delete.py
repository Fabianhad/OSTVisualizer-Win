import unittest
from unittest.mock import Mock

from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.presentation.utils.annotation_delete import (
    order_annotations_for_delete,
    plan_named_view_hotlink_delete,
    skipped_named_view_selection_keys,
)


def named_view(uid):
    return BidAnnotation(uid=uid, annotation_type="namedview")


def hotlink(uid, target):
    return BidAnnotation(
        uid=uid, annotation_type="hotlink", properties={"BidPageViewUID": target}
    )


class OrderAnnotationsForDeleteTests(unittest.TestCase):
    def test_stable_order_deletes_hotlinks_before_named_views_without_mutating_input(
        self,
    ):
        view = named_view("v")
        rect = BidAnnotation(uid="r", annotation_type="rect")
        first, second = hotlink("h1", "v"), hotlink("h2", "v")
        original = [view, rect, first, second]
        self.assertEqual(
            order_annotations_for_delete(original), [first, second, rect, view]
        )
        self.assertEqual(original, [view, rect, first, second])


class PlanNamedViewHotlinkDeleteTests(unittest.TestCase):
    def test_no_named_view_never_queries_links_or_confirms(self):
        annotation = BidAnnotation(uid="r", annotation_type="rect")
        resolver, confirm = Mock(), Mock()
        result = plan_named_view_hotlink_delete([annotation], resolver, confirm)
        self.assertEqual(result.annotations_to_delete, [annotation])
        self.assertEqual(result.skipped_named_view_uids, set())
        resolver.assert_not_called()
        confirm.assert_not_called()

    def test_declining_one_view_keeps_other_deletions_and_explicit_hotlinks(self):
        rejected, accepted = named_view("reject"), named_view("accept")
        explicit, linked = hotlink("explicit", "reject"), hotlink("linked", "accept")
        resolver = Mock(return_value=[explicit, linked])
        result = plan_named_view_hotlink_delete(
            [rejected, accepted, explicit],
            resolver,
            lambda annotation: annotation is accepted,
        )
        self.assertEqual(result.skipped_named_view_uids, {"reject"})
        self.assertEqual(result.annotations_to_delete, [explicit, linked, accepted])
        resolver.assert_called_once_with({"reject", "accept"})

    def test_link_deduplication_uses_typed_identity_not_raw_uid(self):
        view = named_view("same")
        link = hotlink("same", "same")
        result = plan_named_view_hotlink_delete(
            [view, link], lambda _uids: [link], lambda _view: True
        )
        self.assertEqual(result.annotations_to_delete, [link, view])

    def test_linked_hotlink_sharing_raw_uid_with_selected_view_is_still_added(self):
        view = named_view("same")
        link = hotlink("same", "same")
        result = plan_named_view_hotlink_delete(
            [view], lambda _uids: [link], lambda _view: True
        )
        self.assertEqual(result.annotations_to_delete, [link, view])
        self.assertEqual(result.skipped_named_view_uids, set())

    def test_confirmation_is_asked_once_per_linked_view_with_that_view(self):
        linked_view, unlinked_view = named_view("linked"), named_view("free")
        link = hotlink("h", "linked")
        confirm = Mock(return_value=True)
        plan_named_view_hotlink_delete(
            [linked_view, unlinked_view], lambda _uids: [link], confirm
        )
        confirm.assert_called_once_with(linked_view)

    def test_hotlink_without_target_does_not_count_as_link(self):
        # A blank target reads as None ("" or "0" are blank markers). Views
        # whose uid equals the stringified blank are the only ones a missing
        # guard could key a link to, which is what makes the guard observable.
        for view_uid, target in (("v", ""), ("None", ""), ("0", "0")):
            with self.subTest(view_uid=view_uid, target=target):
                view = named_view(view_uid)
                blank_target = hotlink("h", target)
                confirm = Mock()
                result = plan_named_view_hotlink_delete(
                    [view],
                    lambda _uids, *, blank_target=blank_target: [blank_target],
                    confirm,
                )
                self.assertEqual(result.annotations_to_delete, [view])
                self.assertEqual(result.skipped_named_view_uids, set())
                confirm.assert_not_called()

    def test_unlinked_view_does_not_require_confirmation(self):
        view = named_view("v")
        confirm = Mock()
        result = plan_named_view_hotlink_delete([view], lambda _uids: [], confirm)
        self.assertEqual(result.annotations_to_delete, [view])
        confirm.assert_not_called()

    def test_every_linked_view_is_asked_about_after_one_was_accepted(self):
        accepted, rejected = named_view("accept"), named_view("reject")
        first, second = hotlink("h1", "accept"), hotlink("h2", "reject")
        asked = []

        def confirm(view):
            asked.append(view)
            return view is accepted

        result = plan_named_view_hotlink_delete(
            [accepted, rejected], lambda _uids: [first, second], confirm
        )
        self.assertEqual(asked, [accepted, rejected])
        self.assertEqual(result.annotations_to_delete, [first, accepted])
        self.assertEqual(result.skipped_named_view_uids, {"reject"})

    def test_a_selected_hotlink_sharing_the_uid_of_a_kept_view_is_deleted(self):
        view, link = named_view("same"), hotlink("same", "other")
        result = plan_named_view_hotlink_delete(
            [view, link], lambda _uids: [hotlink("h", "same")], lambda _view: False
        )
        self.assertEqual(result.annotations_to_delete, [link])
        self.assertEqual(result.skipped_named_view_uids, {"same"})

    def test_linked_hotlinks_after_a_selected_one_are_still_added(self):
        view = named_view("v")
        selected, linked = hotlink("h1", "v"), hotlink("h2", "v")
        result = plan_named_view_hotlink_delete(
            [view, selected], lambda _uids: [selected, linked], lambda _view: True
        )
        self.assertEqual(result.annotations_to_delete, [selected, linked, view])


class SkippedNamedViewSelectionKeysTests(unittest.TestCase):
    def test_same_raw_uid_in_another_annotation_family_is_not_selected(self):
        keys = {
            ("same", "namedview"): "named-key",
            ("same", "hotlink"): "hot-key",
            ("other", "namedview"): "other-key",
        }
        self.assertEqual(
            skipped_named_view_selection_keys(keys, {"same"}), {"named-key"}
        )
