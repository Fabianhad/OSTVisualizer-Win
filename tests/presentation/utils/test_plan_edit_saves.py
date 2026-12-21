import unittest

from ost_visualizer.presentation.utils.plan_edit_saves import PlanEditSaves

CONTEXT = ("plans.mdb", "bid-1")
ITEM = ("42", "rect")


class PlanEditSavesCountTests(unittest.TestCase):
    def test_an_item_stays_pending_until_its_last_save_finishes(self):
        saves = PlanEditSaves()
        saves.track(CONTEXT, [ITEM], True)
        saves.track(CONTEXT, [ITEM], True)
        self.assertEqual(saves.newer(CONTEXT), {ITEM})
        self.assertEqual(saves.track(CONTEXT, [ITEM], False), set())
        self.assertEqual(saves.pending(CONTEXT), {ITEM})
        self.assertEqual(saves.newer(CONTEXT), set())
        self.assertEqual(saves.track(CONTEXT, [ITEM], False), {ITEM})
        self.assertEqual(saves.pending(CONTEXT), set())

    def test_contexts_are_counted_apart(self):
        saves = PlanEditSaves()
        saves.track(CONTEXT, [ITEM], True)
        saves.track(("plans.mdb", "bid-2"), [ITEM], True)
        self.assertEqual(saves.newer(CONTEXT), set())
        saves.track(CONTEXT, [ITEM], False)
        self.assertEqual(saves.pending(("plans.mdb", "bid-2")), {ITEM})


class PlanEditSavesRestoreTests(unittest.TestCase):
    def _saves(self, count):
        saves = PlanEditSaves()
        return saves, [saves.begin(CONTEXT, [ITEM]) for _ in range(count)]

    def test_nothing_is_restored_while_a_newer_save_is_pending(self):
        saves, (first, _second) = self._saves(2)
        self.assertEqual(saves.finish(CONTEXT, first, False, {ITEM: ("a", "b")}), {})

    def test_failed_saves_after_a_commit_return_to_the_committed_move(self):
        saves, (first, second, third) = self._saves(3)
        saves.finish(CONTEXT, first, True, {ITEM: ("start", "first")})
        saves.finish(CONTEXT, second, False, {ITEM: ("first", "second")})
        self.assertEqual(
            saves.finish(CONTEXT, third, False, {ITEM: ("second", "third")}),
            {ITEM: ("first", "third")},
        )

    def test_failed_saves_without_a_commit_return_to_the_first_old_position(self):
        saves, (first, second) = self._saves(2)
        saves.finish(CONTEXT, second, False, {ITEM: ("first", "second")})
        self.assertEqual(
            saves.finish(CONTEXT, first, False, {ITEM: ("start", "first")}),
            {ITEM: ("start", "second")},
        )

    def test_a_cancelled_newest_save_returns_to_the_late_commit(self):
        saves, (first, second, third) = self._saves(3)
        saves.finish(CONTEXT, third, False, {ITEM: ("second", "third")})
        saves.finish(CONTEXT, first, True, {ITEM: ("start", "first")})
        self.assertEqual(
            saves.finish(CONTEXT, second, True, {ITEM: ("first", "second")}),
            {ITEM: ("second", "third")},
        )

    def test_a_stale_old_position_is_not_restored_over_a_commit(self):
        # 2026-12-17, hunt seed 722: a reload showed the saved state while the
        # first save ran, so the second move started from that stale position.
        saves, (first, second) = self._saves(2)
        saves.finish(CONTEXT, second, False, {ITEM: ("start", "second")})
        self.assertEqual(
            saves.finish(CONTEXT, first, True, {ITEM: ("start", "first")}),
            {ITEM: ("first", "second")},
        )

    def test_a_newest_commit_finishing_last_restores_nothing(self):
        saves, (first, second) = self._saves(2)
        saves.finish(CONTEXT, first, False, {ITEM: ("start", "first")})
        self.assertEqual(
            saves.finish(CONTEXT, second, True, {ITEM: ("first", "second")}), {}
        )

    def test_an_item_without_an_old_position_is_released_but_not_restored(self):
        saves, (first,) = self._saves(1)
        self.assertEqual(saves.finish(CONTEXT, first, False, {ITEM: (None, "a")}), {})
        self.assertEqual(saves.pending(CONTEXT), set())

    def test_finished_saves_are_forgotten_once_the_item_is_released(self):
        saves, (first,) = self._saves(1)
        saves.finish(CONTEXT, first, False, {ITEM: ("start", "first")})
        second = saves.begin(CONTEXT, [ITEM])
        self.assertEqual(
            saves.finish(CONTEXT, second, True, {ITEM: ("start", "moved")}), {}
        )


if __name__ == "__main__":
    unittest.main()


class PlanEditSavesChangesTests(unittest.TestCase):
    def test_due_changes_come_back_in_each_saves_own_format(self):
        saves = PlanEditSaves()
        first = saves.begin_changes("bid", {"annotation": [("a1", "rect", 0, 1)]})
        second = saves.begin_changes("bid", {"annotation": [("a1", "rect", 1, 2)]})
        self.assertEqual(first(False), {})
        self.assertEqual(second(False), {"annotation": [("a1", "rect", 0, 2)]})

    def test_kinds_of_one_item_are_restored_apart(self):
        saves = PlanEditSaves()
        moved = saves.begin_changes("bid", {"position": [("t1", 0, 1)]})
        turned = saves.begin_changes("bid", {"rotation": [("t1", 0.0, 90.0)]})
        self.assertEqual(moved(False), {"position": [("t1", 0, 1)]})
        self.assertEqual(turned(True), {})

    def test_one_save_moving_an_item_twice_keeps_its_first_old_value(self):
        saves = PlanEditSaves()
        finish = saves.begin_changes("bid", {"position": [("t1", 0, 1), ("t1", 1, 2)]})
        self.assertEqual(finish(False), {"position": [("t1", 0, 2)]})

    def test_a_save_is_finished_only_once(self):
        saves = PlanEditSaves()
        first = saves.begin_changes("bid", {"position": [("t1", 0, 1)]})
        self.assertEqual(first(False), {"position": [("t1", 0, 1)]})
        second = saves.begin_changes("bid", {"position": [("t1", 1, 2)]})
        self.assertEqual(first(False), {})
        self.assertEqual(saves.pending("bid"), {("position", "t1")})
        self.assertEqual(second(False), {"position": [("t1", 1, 2)]})
        self.assertEqual(saves.pending("bid"), set())
