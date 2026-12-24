import gc
import unittest
from copy import deepcopy
from types import SimpleNamespace

from ost_visualizer.domain.entities.annotation import (
    BidAnnotation,
    annotation_rotation_index,
    hex_color_to_int,
)
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.utils.plan_edit_saves import (
    _LOADED_VALUES,
    PlanEditSaves,
    PlanItem,
    no_plan_items,
    plan_items,
)

CONTEXT = ("plans.mdb", "bid-1")
ITEM = ("42", "rect")


class PlanEditSavesCountTests(unittest.TestCase):
    def test_an_item_stays_pending_until_its_last_save_finishes(self):
        saves = PlanEditSaves()
        saves.track(CONTEXT, [ITEM], True)
        saves.track(CONTEXT, [ITEM], True)
        self.assertEqual(saves.track(CONTEXT, [ITEM], False), set())
        self.assertEqual(saves.pending(CONTEXT), {ITEM})
        self.assertEqual(saves.track(CONTEXT, [ITEM], False), {ITEM})
        self.assertEqual(saves.pending(CONTEXT), set())

    def test_contexts_are_counted_apart(self):
        saves = PlanEditSaves()
        saves.track(CONTEXT, [ITEM], True)
        saves.track(("plans.mdb", "bid-2"), [ITEM], True)
        saves.track(CONTEXT, [ITEM], False)
        self.assertEqual(saves.pending(CONTEXT), set())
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

    def test_saves_are_ordered_by_their_start_not_by_their_value(self):
        saves, (first, second) = self._saves(2)
        saves.finish(CONTEXT, second, False, {ITEM: (9, 1)})
        self.assertEqual(
            saves.finish(CONTEXT, first, False, {ITEM: (0, 9)}), {ITEM: (0, 1)}
        )
        first, second = (saves.begin(CONTEXT, [ITEM]) for _ in range(2))
        saves.finish(CONTEXT, first, True, {ITEM: (0, 9)})
        self.assertEqual(saves.finish(CONTEXT, second, True, {ITEM: (9, 1)}), {})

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


class PlanEditSavesChangesTests(unittest.TestCase):
    @staticmethod
    def begin(saves, kind, *changes):
        return saves.begin_changes("bid", {kind: changes}, no_plan_items)

    def test_due_changes_come_back_in_each_saves_own_format(self):
        saves = PlanEditSaves()
        first = self.begin(saves, "annotation", ("a1", "rect", 0, 1))
        second = self.begin(saves, "annotation", ("a1", "rect", 1, 2))
        self.assertEqual(first.finish(False, no_plan_items), {})
        self.assertEqual(
            second.finish(False, no_plan_items), {"annotation": [("a1", "rect", 0, 2)]}
        )

    def test_kinds_of_one_item_are_restored_apart(self):
        saves = PlanEditSaves()
        moved = self.begin(saves, "position", ("t1", 0, 1))
        turned = self.begin(saves, "rotation", ("t1", 0.0, 90.0))
        self.assertEqual(
            moved.finish(False, no_plan_items), {"position": [("t1", 0, 1)]}
        )
        self.assertEqual(turned.finish(True, no_plan_items), {})

    def test_one_save_moving_an_item_twice_keeps_its_first_old_value(self):
        save = self.begin(PlanEditSaves(), "position", ("t1", 0, 1), ("t1", 1, 2))
        self.assertEqual(
            save.finish(False, no_plan_items), {"position": [("t1", 0, 2)]}
        )

    def test_a_save_is_finished_only_once(self):
        saves = PlanEditSaves()
        first = self.begin(saves, "position", ("t1", 0, 1))
        self.assertEqual(
            first.finish(False, no_plan_items), {"position": [("t1", 0, 1)]}
        )
        second = self.begin(saves, "position", ("t1", 1, 2))
        self.assertEqual(first.finish(False, no_plan_items), {})
        self.assertEqual(saves.pending("bid"), {("position", "t1")})
        self.assertEqual(
            second.finish(False, no_plan_items), {"position": [("t1", 1, 2)]}
        )
        self.assertEqual(saves.pending("bid"), set())


class PlanEditSavesStoredValueTests(unittest.TestCase):
    """The value the database holds, kept beside the item the plan edits in place."""

    KEY = ("takeoff_position", "1")

    def setUp(self):
        self.saves = PlanEditSaves()
        self.context = object()
        self.load(0.0)

    def load(self, start, scale=(1.0, 1.0)):
        self.item = Takeoff(
            uid="1", condition_uid="c1", position=[start, 0.0], rotation=start
        )
        self.scale = scale
        self.drawn = scale

    def find(self, in_place):
        return lambda keys: {
            key: PlanItem(self.item, in_place, self.scale, self.drawn) for key in keys
        }

    def move(self, old, new, *, in_place=True):
        if in_place:
            self.item.position = [new, 0.0]
        return self.saves.begin_changes(
            self.context,
            {"takeoff_position": [("1", [old, 0.0], [new, 0.0])]},
            self.find(in_place),
        )

    @staticmethod
    def positions(changes):
        return [change[1] for change in changes.get("takeoff_position", [])]

    @staticmethod
    def found(item):
        return lambda keys: {key: PlanItem(item) for key in keys}

    def remembered(self):
        gc.collect()
        return [
            stored.value
            for (context, _key), stored in _LOADED_VALUES.items()
            if context is self.context
        ]

    def test_a_refused_change_is_never_the_value_before_the_next_one(self):
        first = self.move(0.0, 1.0)
        second = self.move(1.0, 2.0)
        self.assertEqual(self.positions(first.answer(False)), [[0.0, 0.0]])
        self.assertEqual(self.positions(second.answer(True)), [[0.0, 0.0]])
        first.finish(False, self.find(True))
        self.assertEqual(second.finish(True, self.find(True)), {})
        third = self.move(2.0, 3.0)
        self.assertEqual(self.positions(third.answer(False)), [[2.0, 0.0]])

    def test_the_value_before_an_older_answer_is_the_one_it_was_made_over(self):
        first = self.move(0.0, 1.0)
        second = self.move(1.0, 2.0)
        second.answer(True)
        self.assertEqual(self.positions(first.answer(True)), [[0.0, 0.0]])
        third = self.move(2.0, 3.0)
        self.assertEqual(self.positions(third.answer(True)), [[2.0, 0.0]])

    def test_an_item_that_is_not_shown_gets_its_stored_value_back(self):
        save = self.move(0.0, 1.0)
        save.answer(False)
        save.finish(False, self.find(False))
        self.assertEqual(self.item.position, [0.0, 0.0])

    def test_a_newly_loaded_item_gives_the_value_and_is_not_changed(self):
        save = self.move(0.0, 1.0)
        self.load(50.0)
        save.answer(False)
        restored = save.finish(False, self.find(False))
        self.assertEqual(self.positions(restored), [[50.0, 0.0]])
        self.assertEqual(self.item.position, [50.0, 0.0])

    def test_the_loaded_value_counts_before_what_a_copy_on_the_plan_showed(self):
        save = self.move(7.0, 8.0, in_place=False)
        self.assertEqual(self.positions(save.answer(False)), [[0.0, 0.0]])
        self.load(8.0)
        save = self.move(7.0, 8.0, in_place=False)
        self.assertEqual(self.positions(save.answer(False)), [[7.0, 0.0]])

    def test_the_stored_position_follows_the_page_scale(self):
        first = self.move(10.0, 20.0)
        self.scale = self.drawn = (1.0, 2.0)
        second = self.move(40.0, 60.0)
        self.assertEqual(self.positions(first.answer(True)), [[10.0, 0.0]])
        self.assertEqual(self.positions(second.answer(False)), [[40.0, 0.0]])
        first.finish(True, self.find(True))
        restored = second.finish(False, self.find(True))
        self.assertEqual(
            restored, {"takeoff_position": [("1", [40.0, 0.0], [60.0, 0.0])]}
        )

    def test_a_plan_that_still_draws_the_old_scale_gets_the_position_at_it(self):
        self.load(20.0, scale=(1.0, 2.0))
        self.drawn = (1.0, 1.0)
        save = self.move(10.0, 15.0, in_place=False)
        self.assertEqual(self.positions(save.answer(False)), [[20.0, 0.0]])
        self.assertEqual(
            save.finish(False, self.find(False)),
            {"takeoff_position": [("1", [10.0, 0.0], [15.0, 0.0])]},
        )
        self.assertEqual(self.item.position, [20.0, 0.0])

    def test_only_a_position_follows_the_scale_and_a_note_keeps_its_rotation(self):
        note = BidAnnotation(
            uid="a1",
            annotation_type="text",
            page_uid="p1",
            position=[1.0, 2.0, 3.0, 4.0, 0.5],
        )
        self.item, self.scale, self.drawn = note, (1.0, 1.0), (1.0, 1.0)
        index = annotation_rotation_index("text", note.position)
        save = self.saves.begin_changes(
            self.context,
            {
                "annotation_position": [
                    ("a1", "text", list(note.position), [2.0, 2.0, 3.0, 4.0, 0.5])
                ],
                "annotation_style": [("a1", "text", {"Width": 1.0}, {"Width": 2.0})],
            },
            self.find(True),
        )
        self.scale = self.drawn = (1.0, 2.0)
        restored = save.finish(False, self.find(True))
        expected = [2.0, 4.0, 6.0, 8.0, 1.0]
        expected[index:] = note.position[index:]
        self.assertEqual(restored["annotation_position"][0][2], expected)
        self.assertEqual(restored["annotation_style"][0][2], {"Width": 1.0})

    def style(self, old, new):
        return self.saves.begin_changes(
            self.context,
            {"annotation_style": [("a1", "rect", old, new)]},
            self.find(True),
        )

    def test_an_answer_names_only_the_properties_its_own_save_changed(self):
        width = self.style({"Width": 1.0}, {"Width": 2.0})
        color = self.style({"Color": "#000000"}, {"Color": "#ffffff"})
        again = self.style({"Width": 2.0}, {"Width": 3.0})
        self.assertEqual(
            [
                save.answer(True)["annotation_style"][0][2]
                for save in (width, color, again)
            ],
            [{"Width": 1.0}, {"Color": "#000000"}, {"Width": 2.0}],
        )

    def test_a_refused_property_is_not_named_by_the_save_of_another_one(self):
        color = self.style({"Color": "#000000"}, {"Color": "#ffffff"})
        width = self.style({"Width": 1.0}, {"Width": 2.0})
        color.answer(False)
        self.assertEqual(width.answer(True)["annotation_style"][0][2], {"Width": 1.0})

    def test_a_save_that_waits_over_a_reload_still_names_its_own_property(self):
        color = self.style({"Color": "#000000"}, {"Color": "#ffffff"})
        self.load(0.0)
        width = self.style({"Width": 1.0}, {"Width": 2.0})
        self.assertEqual(
            [save.answer(True)["annotation_style"][0][2] for save in (color, width)],
            [{"Color": "#000000"}, {"Width": 1.0}],
        )

    def test_the_colour_of_a_text_that_is_not_shown_comes_back_in_both_places(self):
        for kind in ("text", "dimension"):
            with self.subTest(kind):
                note = BidAnnotation("5", kind, "p1", properties={"FontColor": 255})
                note.color = "#ff0000"
                save = self.saves.begin_changes(
                    self.context,
                    {
                        "annotation_style": [
                            ("5", kind, {"Color": "#ff0000"}, {"Color": "#00ff00"})
                        ]
                    },
                    self.found(note),
                )
                note.color, note.properties["FontColor"] = "#00ff00", 65280
                save.answer(False)
                save.finish(False, self.found(note))
                self.assertEqual(
                    (note.color, note.properties["FontColor"]), ("#ff0000", 255)
                )

    def test_one_value_is_remembered_per_item_until_the_item_is_gone(self):
        for number in range(5):
            save = self.move(float(number), number + 1.0)
            save.answer(True)
            save.finish(True, self.find(True))
        self.assertEqual(self.remembered(), [[5.0, 0.0]])
        del save
        self.item = None
        self.assertEqual(self.remembered(), [])
        self.assertEqual(self.saves._finished, {})

    def test_a_remembered_value_goes_with_its_item(self):
        save = self.move(0.0, 1.0)
        save.answer(False)
        save.finish(False, self.find(True))
        self.assertEqual(self.remembered(), [[0.0, 0.0]])
        older = self.item
        self.load(5.0)
        newer = self.move(5.0, 6.0)
        del older, save
        self.assertEqual(self.remembered(), [[5.0, 0.0]])
        self.item = None
        self.assertEqual(self.positions(newer.answer(False)), [[5.0, 0.0]])
        del newer
        self.assertEqual(self.remembered(), [])

    def test_a_value_without_a_loaded_item_is_not_kept(self):
        save = self.move(0.0, 1.0)
        save.answer(False)
        save.finish(False, no_plan_items)
        del save
        self.item = None
        self.assertEqual(self.remembered(), [])

    def test_a_value_changed_on_the_item_after_a_commit_is_followed(self):
        save = self.move(0.0, 1.0)
        save.answer(True)
        save.finish(True, self.find(True))
        self.item.position = [0.0, 0.0]
        for in_place in (True, False):
            with self.subTest(in_place=in_place):
                again = self.move(0.0, 2.0, in_place=in_place)
                self.assertEqual(self.positions(again.answer(False)), [[0.0, 0.0]])
                again.finish(False, no_plan_items)
                self.item.position = [0.0, 0.0]

    def test_a_value_of_an_item_that_was_replaced_is_not_used_again(self):
        self.move(0.0, 1.0)
        older = self.item
        self.load(5.0)
        save = self.move(5.0, 6.0)
        self.assertIsNot(self.item, older)
        self.assertEqual(self.positions(save.answer(True)), [[5.0, 0.0]])

    def test_a_finished_save_without_a_loaded_item_leaves_no_value(self):
        finished = self.saves.begin_changes(
            self.context, {"overlay": [("1", 0.0, 1.0)]}, no_plan_items
        )
        finished.answer(False)
        finished.finish(False, no_plan_items)
        save = self.saves.begin_changes(
            self.context, {"overlay": [("1", 5.0, 6.0)]}, no_plan_items
        )
        self.assertEqual(save.answer(True), {"overlay": [("1", 5.0)]})

    def test_saves_that_wait_while_the_item_is_loaded_again_share_one_value(self):
        for shown, in_place in ((1.0, True), (2.0, False)):
            with self.subTest(in_place=in_place):
                self.load(0.0)
                first = self.move(0.0, 1.0)
                second = self.move(1.0, 2.0)
                first.answer(True)
                first.finish(True, self.find(True))
                self.load(1.0)
                third = self.move(shown, 3.0, in_place=in_place)
                self.load(1.0)
                gc.collect()
                self.assertEqual(self.positions(second.answer(True)), [[1.0, 0.0]])
                self.assertEqual(self.positions(third.answer(True)), [[2.0, 0.0]])

    def test_an_item_loaded_again_gives_its_value_to_a_save_that_waits(self):
        for shown, in_place in ((7.0, True), (1.0, False)):
            with self.subTest(in_place=in_place):
                self.load(0.0)
                first = self.move(0.0, 1.0)
                first.answer(False)
                self.load(7.0, scale=(1.0, 2.0))
                second = self.move(shown, 8.0, in_place=in_place)
                self.assertEqual(self.positions(second.answer(False)), [[7.0, 0.0]])
                self.assertEqual(self.positions(first.answer(False)), [[3.5, 0.0]])

    def test_a_refused_change_still_shown_is_not_the_next_value(self):
        refused = self.move(0.0, 1.0)
        refused.answer(False)
        restored = refused.finish(False, self.find(True))
        self.assertEqual(self.positions(restored), [[0.0, 0.0]])
        self.assertEqual(self.item.position, [1.0, 0.0])
        del refused
        gc.collect()
        self.assertEqual(self.positions(self.move(1.0, 2.0).answer(True)), [[0.0, 0.0]])

    def test_a_position_stays_as_it_is_while_a_scale_is_not_known(self):
        for begun, answered in (((1.0, 2.0), None), (None, (1.0, 2.0)), (None, None)):
            with self.subTest(begun=begun, answered=answered):
                self.load(3.0, scale=begun)
                save = self.move(3.0, 4.0)
                save.answer(False)
                self.scale = self.drawn = answered
                self.assertEqual(
                    save.finish(False, self.find(True)),
                    {"takeoff_position": [("1", [3.0, 0.0], [4.0, 0.0])]},
                )

    def test_a_value_saved_at_a_scale_that_became_usable_is_known_at_it(self):
        self.load(3.0, scale=None)
        first = self.move(3.0, 4.0)
        self.scale = self.drawn = (1.0, 1.0)
        second = self.move(4.0, 5.0)
        first.answer(False)
        second.answer(True)
        self.scale = self.drawn = (1.0, 2.0)
        third = self.move(10.0, 12.0)
        self.assertEqual(self.positions(third.answer(False)), [[10.0, 0.0]])

    def test_an_item_without_a_position_is_not_converted(self):
        self.load(0.0)
        self.drawn = (1.0, 2.0)
        self.item.position = None
        save = self.saves.begin_changes(
            self.context,
            {"takeoff_position": [("1", None, [4.0, 0.0])]},
            self.find(False),
        )
        self.assertEqual(save.answer(True), {})

    def test_an_item_moved_on_in_place_gives_the_passed_value(self):
        self.item.position = [2.0, 0.0]
        save = self.saves.begin_changes(
            self.context,
            {"takeoff_position": [("1", [0.0, 0.0], [1.0, 0.0])]},
            self.find(True),
        )
        self.assertEqual(self.positions(save.answer(False)), [[0.0, 0.0]])

    def test_the_text_and_colour_of_a_note_that_is_not_shown_come_back(self):
        for before, color in (
            ({"Text": "old", "FontColor": 255}, "#ff0000"),
            ({"Text": "old", "FontColor": None}, "#000000"),
            ({"Text": "old"}, "#123456"),
        ):
            with self.subTest(before=before):
                note = BidAnnotation("5", "text", "p1", properties=dict(before))
                note.color = color
                after = dict.fromkeys(before, 9)
                save = self.saves.begin_changes(
                    self.context,
                    {"annotation_text": [("5", "text", before, after)]},
                    self.found(note),
                )
                note.properties.update(after)
                note.color = "#abcdef" if "FontColor" in before else color
                save.answer(False)
                save.finish(False, self.found(note))
                self.assertEqual((note.properties, note.color), (before, color))

    def test_plans_do_not_share_the_value_of_an_item_that_is_not_loaded(self):
        first = self.saves.begin_changes(
            self.context, {"overlay": [("1", 0.0, 1.0)]}, no_plan_items
        )
        other = PlanEditSaves().begin_changes(
            self.context, {"overlay": [("1", 5.0, 6.0)]}, no_plan_items
        )
        self.assertEqual(first.answer(False), {"overlay": [("1", 0.0)]})
        self.assertEqual(other.answer(False), {"overlay": [("1", 5.0)]})

    def test_two_plans_that_show_one_item_share_its_value(self):
        detached = PlanEditSaves()
        first = self.move(0.0, 1.0)
        main, self.saves = self.saves, detached
        second = self.move(1.0, 2.0)
        self.saves = main
        third = self.move(2.0, 3.0)
        self.assertEqual(self.positions(first.answer(True)), [[0.0, 0.0]])
        self.assertEqual(self.positions(second.answer(True)), [[1.0, 0.0]])
        self.assertEqual(self.positions(third.answer(False)), [[2.0, 0.0]])


class PlanItemsTests(unittest.TestCase):
    def setUp(self):
        self.takeoff = Takeoff(
            uid="1",
            condition_uid="c1",
            page_uid="p1",
            position=[1.0, 2.0],
            rotation=3.0,
            name_font_size=20,
        )
        self.note = BidAnnotation(
            uid="a1",
            annotation_type="line",
            page_uid="p1",
            position=[4.0, 5.0],
            width=6.0,
            color="#ff0000",
            properties={"Text": "stored"},
        )
        self.shown = {"1": self.takeoff, "a1_line": self.note}
        self.pages = {
            "p1": Page(uid="p1", name="P1", scale_factor1=1.0, scale_factor2=4.0)
        }
        self.drawn = (1.0, 2.0)
        self.fits = True
        self.data = SimpleNamespace(
            get_all_takeoffs=lambda: [self.takeoff],
            get_all_annotations=lambda: [self.note],
            get_page=self.pages.get,
        )
        self.view = SimpleNamespace(
            get_takeoff=self.shown.get,
            get_annotation=self.shown.get,
            find_annotation_keys_by_uid_type=lambda keys: {
                f"{uid}_{kind}" for uid, kind in keys
            },
            drawn_scale=lambda _page_uid: self.drawn,
            drawn_scale_fits=lambda page: page.uid == "p1" and self.fits,
        )

    def find(self, keys):
        return plan_items(self.data, self.view, keys)

    KEYS = (("takeoff_position", "1"), ("annotation_position", "a1", "line"))

    def test_an_item_is_found_with_the_scales_of_its_page(self):
        scales = (1.0, 4.0), (1.0, 2.0)
        items = [self.takeoff, self.note]
        found = self.find(self.KEYS)
        self.assertEqual(
            [found[key] for key in self.KEYS],
            [PlanItem(item, True, *scales) for item in items],
        )
        self.shown.update({key: deepcopy(item) for key, item in self.shown.items()})
        self.drawn = None
        found = self.find(self.KEYS)
        self.assertEqual(
            [found[key] for key in self.KEYS],
            [PlanItem(item, False, (1.0, 4.0), (1.0, 4.0)) for item in items],
        )
        self.pages.clear()
        self.assertEqual(self.find(self.KEYS[:1])[self.KEYS[0]].scale, None)

    def test_nothing_is_converted_to_or_from_an_unusable_scale(self):
        self.fits = False
        self.assertEqual(
            self.find(self.KEYS)[self.KEYS[0]],
            PlanItem(self.takeoff, True, (1.0, 4.0), (1.0, 4.0)),
        )
        self.fits = True
        for first, second in ((1.0, 0.0), (0.0, 48.0), (0.0, 0.0)):
            with self.subTest(scale=(first, second)):
                self.pages["p1"].scale_factor1 = first
                self.pages["p1"].scale_factor2 = second
                self.assertEqual(
                    self.find(self.KEYS)[self.KEYS[0]], PlanItem(self.takeoff, True)
                )

    def test_an_item_that_is_gone_is_not_loaded(self):
        self.shown.clear()
        for key in (("takeoff_position", "2"), ("annotation_position", "a1", "rect")):
            self.assertEqual(self.find([key]), {key: PlanItem()})

    def test_every_kind_of_change_returns_to_the_loaded_value(self):
        changes = {
            "takeoff_position": (("1",), [9.0, 9.0], [1.0, 2.0]),
            "takeoff_rotation": (("1",), 9.0, 3.0),
            "takeoff_text": (
                ("1", "display_name"),
                {"name_font_size": 8},
                {"name_font_size": 20},
            ),
            "annotation_position": (("a1", "line"), [9.0, 9.0], [4.0, 5.0]),
            "annotation_text": (
                ("a1", "line"),
                {"Text": "old", "FontColor": 0, "Extra": 1},
                {
                    "Text": "stored",
                    "FontColor": hex_color_to_int("#ff0000"),
                    "Extra": 1,
                },
            ),
            "annotation_style": (
                ("a1", "line"),
                {"Color": "#000000", "Width": 1.0},
                {"Color": "#ff0000", "Width": 6.0},
            ),
        }
        self.shown.clear()
        self.drawn = None
        for kind, (identity, old, stored) in changes.items():
            with self.subTest(kind):
                before = deepcopy((self.takeoff, self.note))
                if kind == "annotation_text":
                    before[1].properties.update(stored)
                edited = [8.0, 8.0] if kind.endswith("position") else {"Edited": 1}
                edited = 8.0 if kind == "takeoff_rotation" else edited
                save = PlanEditSaves().begin_changes(
                    "bid", {kind: [(*identity, old, edited)]}, self.find
                )
                self.assertEqual(save.answer(False), {kind: [(*identity, stored)]})
                self.assertEqual(
                    save.finish(False, self.find), {kind: [(*identity, stored, edited)]}
                )
                self.assertEqual((self.takeoff, self.note), before)


if __name__ == "__main__":
    unittest.main()
