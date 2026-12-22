"""The Qt-free dock layout model, through its binding."""

import json
import unittest

from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.presentation.components.dock_host import ost_dock

SCREEN = ("one", (0, 0, 1920, 1040), 100)
SECOND = ("two", (1920, 0, 1280, 720), 150)
TOOLBARS = ("a", "b", "c")
PANELS = ("p", "q", "r")
AREAS = ("top", "left", "right", "bottom")


def make_model():
    model = ost_dock.LayoutModel()
    for item in TOOLBARS:
        model.add_toolbar(item, "top")
    model.add_panel("p", "left")
    model.add_panel("q", "left")
    model.add_panel("r", "right")
    model.remember_default()
    return model


def layout_of(model):
    return json.loads(model.save())


def lines_of(model, area="top"):
    return layout_of(model)["areas"][area]["lines"]


def stacks_of(model, area="left"):
    return [stack["tabs"] for stack in layout_of(model)["areas"][area]["stacks"]]


class DockLayoutModelTests(unittest.TestCase):
    def setUp(self):
        self.model = make_model()

    def test_toolbars_reorder_change_line_and_change_area(self):
        self.model.dock_toolbar("c", "top", 0, "a")
        self.assertEqual(lines_of(self.model), [["c", "a", "b"]])
        self.model.dock_toolbar("a", "top", 0)
        self.assertEqual(lines_of(self.model), [["c", "b", "a"]])
        self.model.dock_toolbar("b", "top", 1, new_line=True)
        self.assertEqual(lines_of(self.model), [["c", "a"], ["b"]])
        self.model.dock_toolbar("b", "right", 0, new_line=True)
        self.assertEqual(self.model.area("b"), "right")
        self.assertEqual(lines_of(self.model), [["c", "a"]])
        self.assertEqual(lines_of(self.model, "right"), [["b"]])

    def test_a_line_that_empties_does_not_shift_the_target_line(self):
        self.model.dock_toolbar("a", "top", 0, new_line=True)
        self.assertEqual(lines_of(self.model), [["a"], ["b", "c"]])
        self.model.dock_toolbar("a", "top", 1, "c")
        self.assertEqual(lines_of(self.model), [["b", "a", "c"]])

    def test_floating_toolbars_return_to_their_exact_place_in_any_order(self):
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(first=first):
                self.model.float_items(["a"], (10, 10, 90, 30), SCREEN)
                self.model.float_items(["b"], (10, 60, 90, 30), SCREEN)
                self.assertEqual(self.model.mode("a"), "floating")
                self.model.redock([first])
                self.model.redock([second])
                self.assertEqual(lines_of(self.model), [["a", "b", "c"]])
                self.assertEqual(self.model.mode("b"), "docked")

    def test_panels_stack_tab_and_split(self):
        self.model.tab_panels(["q"], "p")
        self.assertEqual(stacks_of(self.model), [["p", "q"]])
        self.model.dock_panels(["q"], "left", 0)
        self.assertEqual(stacks_of(self.model), [["q"], ["p"]])
        self.model.dock_panels(["p", "r"], "bottom", 0)
        self.assertEqual(stacks_of(self.model, "bottom"), [["p", "r"]])
        self.assertEqual(stacks_of(self.model, "right"), [])

    def test_a_floating_tab_group_forms_moves_and_returns_home(self):
        self.model.float_items(["p"], (10, 10, 200, 200), SCREEN)
        self.model.tab_panels(["r"], "p")
        self.assertEqual(layout_of(self.model)["floats"][0]["tabs"], ["p", "r"])
        self.model.float_items(["p", "r"], (400, 10, 200, 200), SCREEN)
        floats = layout_of(self.model)["floats"]
        self.assertEqual(len(floats), 1)
        self.assertEqual(floats[0]["rect"], [400, 10, 200, 200])
        self.assertEqual(floats[0]["current"], "r")
        self.model.redock(["p", "r"])
        self.assertEqual(stacks_of(self.model), [["p"], ["q"]])
        self.assertEqual(stacks_of(self.model, "right"), [["r"]])

    def test_a_panel_hides_at_its_edge_and_comes_back(self):
        self.model.set_auto_hidden("q", True)
        self.assertEqual(self.model.mode("q"), "auto_hidden")
        self.assertEqual(self.model.area("q"), "left")
        self.model.set_auto_hidden("q", False)
        self.assertEqual(self.model.mode("q"), "docked")
        self.assertEqual(stacks_of(self.model), [["p"], ["q"]])

    def test_hidden_items_keep_their_place(self):
        self.model.set_visible("b", False)
        self.assertFalse(self.model.shown("b"))
        self.model.dock_toolbar("c", "top", 0, "a")
        self.model.set_visible("b", True)
        self.assertEqual(lines_of(self.model), [["c", "a", "b"]])

    def test_an_unavailable_item_is_not_saved_as_hidden(self):
        self.model.set_available("b", False)
        self.assertFalse(self.model.shown("b"))
        self.assertTrue(layout_of(self.model)["items"]["b"]["visible"])
        self.model.reset()
        self.assertFalse(self.model.shown("b"))
        self.model.restore(self.model.save())
        self.assertFalse(self.model.shown("b"))

    def test_reset_returns_to_the_default_from_anywhere(self):
        default = self.model.save()
        self.model.float_items(["a"], (10, 10, 90, 30), SCREEN)
        self.model.set_auto_hidden("p", True)
        self.model.set_visible("r", False)
        self.model.reset()
        self.assertEqual(self.model.save(), default)

    def test_wrong_requests_are_refused_and_change_nothing(self):
        before = self.model.save()
        for name, request in (
            ("unknown item", lambda: self.model.redock(["nobody"])),
            ("kind", lambda: self.model.dock_toolbar("p", "top", 0)),
            ("panel kind", lambda: self.model.dock_panels(["a"], "left", 0)),
            ("area", lambda: self.model.dock_toolbar("a", "middle", 0)),
            ("line", lambda: self.model.dock_toolbar("a", "top", 9)),
            ("neighbour", lambda: self.model.dock_toolbar("a", "top", 0, "z")),
            ("itself", lambda: self.model.tab_panels(["p"], "p")),
            ("repeated", lambda: self.model.dock_panels(["p", "p"], "left", 0)),
            ("two bars", lambda: self.model.float_items(["a", "b"], (0, 0, 9, 9))),
            ("no size", lambda: self.model.float_items(["a"], (0, 0, 0, 9))),
            ("same id", lambda: self.model.add_toolbar("a", "top")),
            ("weights", lambda: self.model.set_weights("left", [1])),
        ):
            with self.subTest(name), self.assertRaises(ValueError):
                request()
            self.assertEqual(self.model.save(), before)

    def test_random_layouts_keep_every_item_once_and_round_trip(self):
        for seed in range(400):
            generator = NonCryptographicRandom(seed)
            model = make_model()
            default = model.save()
            steps = []
            for _ in range(20):
                steps.append(self._random_step(model, generator))
                self.assertEqual(model.problems(), [], f"seed {seed}: {steps}")
            saved = model.save()
            other = make_model()
            other.restore(saved)
            self.assertEqual(other.save(), saved, f"seed {seed}: {steps}")
            model.reset()
            self.assertEqual(model.save(), default, f"seed {seed}: {steps}")

    def _random_step(self, model, generator):
        toolbar = generator.choice(TOOLBARS)
        panels = generator.sample(PANELS, generator.randint(1, 3))
        area = generator.choice(AREAS)
        flag = generator.choice((True, False))
        name, call = generator.choice(
            (
                ("line", lambda: model.dock_toolbar(toolbar, area, 0, new_line=True)),
                ("order", lambda: model.dock_toolbar(toolbar, area, 0, "b")),
                ("float", lambda: model.float_items([toolbar], (5, 5, 90, 30))),
                ("group", lambda: model.float_items(panels, (5, 5, 90, 90))),
                ("stack", lambda: model.dock_panels(panels, area, 1)),
                ("tab", lambda: model.tab_panels(panels[:1], panels[-1])),
                ("home", lambda: model.redock([toolbar, panels[0]])),
                ("edge", lambda: model.set_auto_hidden(panels[0], flag)),
                ("show", lambda: model.set_visible(toolbar, flag)),
            )
        )
        try:
            call()
        except ValueError:
            return (name, "refused")
        return (name, toolbar, panels, area, flag)


class DockLayoutTextTests(unittest.TestCase):
    def setUp(self):
        self.model = make_model()
        self.model.float_items(["a"], (10, 20, 90, 30), SCREEN)
        self.saved = self.model.save()

    def assert_refused(self, text):
        model = make_model()
        before = model.save()
        with self.assertRaisesRegex(ValueError, "saved dock layout cannot be read"):
            model.restore(text)
        self.assertEqual(model.save(), before)

    def test_every_truncation_is_refused_without_touching_the_layout(self):
        for length in range(len(self.saved)):
            self.assert_refused(self.saved[:length])

    def test_damaged_values_are_refused(self):
        def damaged(change):
            data = json.loads(self.saved)
            change(data)
            return json.dumps(data)

        changes = {
            "newer version": lambda d: d.update(version=2),
            "older version": lambda d: d.update(version=0),
            "extra entry": lambda d: d.update(other=1),
            "lost item": lambda d: d["areas"]["top"]["lines"].clear(),
            "doubled item": lambda d: d["areas"]["left"]["lines"].append(["a"]),
            "float twice": lambda d: d["floats"].append(d["floats"][0]),
            "float missing": lambda d: d["floats"].clear(),
            "mode": lambda d: d["items"]["a"].update(mode="flying"),
            "kind": lambda d: d["items"]["a"].update(kind="panel"),
            "rect": lambda d: d["floats"][0].update(rect=[1, 2, 3]),
            "size": lambda d: d["floats"][0].update(rect=[1, 2, 0, 4]),
            "huge": lambda d: d["floats"][0].update(rect=[10**12, 2, 3, 4]),
            "text": lambda d: d["areas"]["left"].update(extent="wide"),
            "null": lambda d: d.update(floats=None),
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.assert_refused(damaged(change))
        for text in ("", "null", "[]", "{}", self.saved + "x", "[" * 5000):
            with self.subTest(text[:8]):
                self.assert_refused(text)

    def test_ordinary_json_formatting_is_accepted(self):
        model = make_model()
        model.restore(json.dumps(json.loads(self.saved), indent=4))
        self.assertEqual(model.save(), self.saved)

    def test_names_outside_ascii_survive(self):
        name = 'Pantalla "ñ" \\ 屏 😀\t'
        self.model.float_items(["a"], (1, 2, 3, 4), (name, (0, 0, 9, 9), 125))
        for text in (self.model.save(), json.dumps(json.loads(self.model.save()))):
            model = make_model()
            model.restore(text)
            self.assertEqual(layout_of(model)["floats"][0]["screen"]["name"], name)

    def test_removed_items_are_dropped_and_new_ones_join_their_default_place(self):
        older = ost_dock.LayoutModel()
        older.add_toolbar("a", "bottom")
        older.add_toolbar("gone", "bottom")
        older.add_toolbar("c", "top")
        older.add_panel("p", "right")
        model = make_model()
        model.restore(older.save())
        self.assertEqual(model.problems(), [])
        self.assertEqual(lines_of(model, "bottom"), [["a"]])
        self.assertEqual(model.area("b"), "top")
        self.assertEqual(stacks_of(model, "right"), [["p"], ["r"]])
        self.assertEqual(stacks_of(model, "left"), [["q"]])

    def test_a_new_item_is_as_visible_as_in_the_default(self):
        older = ost_dock.LayoutModel()
        older.add_toolbar("a", "top")
        model = make_model()
        for hidden, shown in (("p", "q"), ("b", "c")):
            model.set_visible(hidden, False)
            model.remember_default()
            model.set_visible(hidden, True)
            model.set_visible(shown, False)
            model.restore(older.save())
            self.assertFalse(model.shown(hidden))
            self.assertTrue(model.shown(shown))

    def test_sizes_that_no_screen_has_stay_readable(self):
        self.model.set_extent("left", 2_000_000_000)
        self.model.set_weight("p", 2_000_000_000)
        self.model.set_weight("q", -5)
        saved = self.model.save()
        make_model().restore(saved)
        left = json.loads(saved)["areas"]["left"]
        self.assertEqual(left["extent"], 100_000)
        self.assertEqual([s["weight"] for s in left["stacks"]], [100_000, 1])
        with self.assertRaises(ValueError):
            self.model.set_weight("a", 5)


class PanelLengthTests(unittest.TestCase):
    """Fixed panels keep their length; the stretching ones take the rest."""

    PAN, CONDITIONS, LAYERS = (220, 100, 0), (540, 119, 2), (221, 119, 1)

    def test_the_strongest_stretch_takes_the_rest(self):
        for panels, room, sizes in (
            ([self.PAN, self.CONDITIONS, self.LAYERS], 757, [220, 316, 221]),
            ([self.CONDITIONS, self.LAYERS], 761, [540, 221]),
            ([self.PAN, self.LAYERS], 761, [220, 541]),
            ([self.PAN], 765, [765]),
            ([(100, 0, 0), (300, 0, 0)], 800, [200, 600]),
            ([(1, 50, 0), (99, 0, 0)], 100, [50, 50]),
            ([], 500, []),
        ):
            with self.subTest(panels=panels):
                self.assertEqual(ost_dock.arrange_panels(panels, room), sizes)

    def test_too_little_room_shrinks_the_fixed_panels_down_to_their_minimum(self):
        panels = [self.PAN, self.CONDITIONS, self.LAYERS]
        self.assertEqual(ost_dock.arrange_panels(panels, 400)[1], 119)
        self.assertEqual(ost_dock.arrange_panels(panels, 338), [100, 119, 119])
        self.assertEqual(sum(ost_dock.arrange_panels(panels, 100)), 100)
        self.assertEqual(ost_dock.arrange_panels(panels, -5), [0, 0, 0])

    def test_any_panels_fill_the_room_and_keep_their_minimum(self):
        random = NonCryptographicRandom(7)
        for case in range(3000):
            panels = [
                (
                    random.randrange(1, 900),
                    random.randrange(0, 200),
                    random.randrange(3),
                )
                for _ in range(random.randrange(1, 6))
            ]
            room = random.randrange(0, 1500)
            sizes = ost_dock.arrange_panels(panels, room)
            with self.subTest(case=case, panels=panels, room=room):
                self.assertEqual(sum(sizes), room)
                self.assertGreaterEqual(min(sizes), 0)
                if sum(panel[1] for panel in panels) <= room:
                    for size, panel in zip(sizes, panels, strict=True):
                        self.assertGreaterEqual(size, panel[1])
                    again = [
                        (max(size, 1), panel[1], panel[2])
                        for size, panel in zip(sizes, panels, strict=True)
                    ]
                    self.assertEqual(ost_dock.arrange_panels(again, room), sizes)


class DockGeometryTests(unittest.TestCase):
    def test_a_line_wraps_and_a_wide_toolbar_shrinks_to_the_width(self):
        placed = ost_dock.arrange_lines(
            [[(100, 30, 40), (100, 34, 40), (100, 30, 40)], [(500, 30, 40)]], 220
        )
        self.assertEqual(
            placed,
            [
                (0, 0, 0, 100, 0, 34),
                (0, 0, 100, 100, 0, 34),
                (0, 1, 0, 100, 34, 30),
                (1, 2, 0, 220, 64, 30),
            ],
        )

    def test_a_line_without_shown_toolbars_takes_no_room(self):
        self.assertEqual(
            ost_dock.arrange_lines([[], [(50, 30, 20)]], 200),
            [(1, 0, 0, 50, 0, 30)],
        )

    def test_a_reachable_window_on_the_same_screen_is_not_moved(self):
        for rect in ((100, 100, 300, 200), (1800, 900, 300, 200)):
            with self.subTest(rect):
                self.assertEqual(ost_dock.place_float(rect, SCREEN, [SCREEN]), rect)

    def test_an_unreachable_window_comes_back(self):
        for rect in (
            (5000, 100, 300, 200),
            (100, -500, 300, 200),
            (-299, 10, 300, 200),
        ):
            with self.subTest(rect):
                x, y, width, height = ost_dock.place_float(rect, SCREEN, [SCREEN])
                self.assertTrue(0 <= x <= 1920 - width and 0 <= y <= 1040 - height)
                self.assertEqual((width, height), (300, 200))

    def test_a_removed_screen_maps_to_the_remaining_one(self):
        rect = (1920 + 640, 360, 300, 200)
        self.assertEqual(
            ost_dock.place_float(rect, SECOND, [SCREEN]), (960, 520, 300, 200)
        )

    def test_a_resized_or_rescaled_screen_rescales_the_position(self):
        smaller = ("one", (0, 0, 960, 520), 200)
        self.assertEqual(
            ost_dock.place_float((960, 520, 300, 200), SCREEN, [smaller]),
            (480, 260, 300, 200),
        )
        self.assertEqual(
            ost_dock.place_float((0, 0, 5000, 5000), SCREEN, [smaller]),
            (0, 0, 960, 520),
        )

    def test_toolbar_drop_zones(self):
        host = (0, 0, 800, 600)
        bars = [("a", "top", 0, (0, 0, 100, 32)), ("b", "top", 0, (100, 0, 100, 32))]
        cases = {
            "before a": ((20, 16), ("line", "top", 0, "a")),
            "before b": ((90, 16), ("line", "top", 0, "b")),
            "end": ((700, 16), ("line", "top", 0, "")),
            "above": ((300, 2), ("new_line", "top", 0, "")),
            "below": ((300, 30), ("new_line", "top", 1, "")),
            "left edge": ((5, 300), ("new_line", "left", 0, "")),
            "right edge": ((795, 300), ("new_line", "right", 0, "")),
            "bottom edge": ((400, 595), ("new_line", "bottom", 0, "")),
            "middle": ((400, 300), ("float", "top", 0, "")),
            "far away": ((2000, 300), ("float", "top", 0, "")),
        }
        for name, ((x, y), expected) in cases.items():
            with self.subTest(name):
                target = ost_dock.toolbar_target(host, bars, "c", x, y)
                self.assertEqual(target[:4], expected)
        self.assertEqual(ost_dock.toolbar_target(host, bars, "a", 20, 16)[0], "stay")


if __name__ == "__main__":
    unittest.main()
