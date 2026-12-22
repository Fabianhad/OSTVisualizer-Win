"""Selection and playback of the 3D HTML export, run under Node: the store, the
click tracker, the selection and playback controllers and the timeline are plain
functions of viewer.html without DOM or three.js. The export-level tests check the
generated file itself."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.visualization.renderers.threejs.threejs_renderer import (
    _generate_html,
)
from tests.helpers import skips
from tests.presentation.visualization.exporters.boolean_rule_support import (
    export_html,
    same_type_negative_takeoffs,
)
from tests.presentation.visualization.renderers.threejs.test_threejs_renderer import (
    _MINIMAL_SCENE,
    _compact_code,
    _embedded_scene,
    _extract_js_function,
    _run_node,
)

_FUNCTIONS = (
    "clamp",
    "createViewerStore",
    "createSelectionController",
    "createPressTracker",
    "viewerKeyAction",
    "buildPlaybackGroups",
    "createPlaybackTimeline",
    "createPlaybackController",
    "playbackStatusParts",
    "playbackStatusText",
    "formatCubicYards",
    "sumGroupVolumes",
    "pickHighlightColor",
)
_CONSTANTS = (
    "INITIAL_VIEWER_STATE",
    "CLICK_MOVE_LIMIT",
    "TAP_MOVE_LIMIT",
    "TAP_TIME_LIMIT_MS",
    "PLAY_SPEEDS",
    "PLAY_STEP_SECONDS",
    "PLAY_MAX_FRAME_MS",
    "CUBIC_FEET_PER_CUBIC_YARD",
)
_KNOWN_ADDRESSES = {
    "https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600&family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600&display=swap",
    "https://unpkg.com/three@0.150.0/build/three.module.js",
    "https://unpkg.com/three@0.150.0/examples/jsm/",
    "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js",
    "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js",
    "http://www.w3.org/2000/svg",
}
_PLAYBACK_JS = """
const store = createViewerStore(INITIAL_VIEWER_STATE);
let groups = [
  { uid: "a", name: "Area A", ids: ["a1", "a2", "a3"], volume: 27 * 100 },
  { uid: "b", name: "Area B", ids: ["b1", "b2"], volume: 0 },
  { uid: "c", name: "Area C", ids: ["c1"], volume: 27 * 20.5 },
];
const playback = createPlaybackController(store, (uid) =>
  createPlaybackTimeline(groups.filter((group) => !uid || group.uid === uid)));
playback.rescope();
const all = ["a1", "a2", "a3", "b1", "b2", "c1"];
const shown = () => all.filter((id) => playback.isRevealed(id)).join(" ");
const snap = () => {
  const s = store.get();
  return [s.playStatus, s.playStep, shown()];
};
let clock = 1000;
const run = (ms, step = 50) => {
  for (let t = 0; t < ms; t += step) playback.advance((clock += step));
};
const start = () => playback.advance(clock);
"""


def _js_constant(source, name):
    match = re.search(rf"const {name} = (?:\{{.*?\}}|[^;]*);", source, re.DOTALL)
    if match is None:
        raise AssertionError(name)
    return match.group(0)


@skips.requires_node
class _ViewerLogicTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = _generate_html(_MINIMAL_SCENE, "Viewer")
        cls.logic = "\n".join(
            [_js_constant(cls.html, name) for name in _CONSTANTS]
            + [_extract_js_function(cls.html, name) for name in _FUNCTIONS]
        )

    def run_js(self, body):
        return json.loads(
            _run_node(
                f"{self.logic}\nconst out = [];\n{body}\nconsole.log(JSON.stringify(out));"
            )
        )

    def play_js(self, body):
        return self.run_js(_PLAYBACK_JS + body)


class ViewerStoreTests(_ViewerLogicTestCase):
    def test_subscribers_hear_real_changes_once_with_both_states(self):
        out = self.run_js(
            """
            const store = createViewerStore({ a: 1, b: 2 });
            store.subscribe((state, before) => out.push([state, before]));
            store.set({ a: 1 });
            store.set({ a: 3, b: 2 });
            out.push(store.get());
            """
        )
        self.assertEqual(out, [[{"a": 3, "b": 2}, {"a": 1, "b": 2}], {"a": 3, "b": 2}])

    def test_the_initial_state_is_not_shared_between_stores(self):
        out = self.run_js(
            """
            createViewerStore(INITIAL_VIEWER_STATE).set({ selectedId: "x" });
            out.push(createViewerStore(INITIAL_VIEWER_STATE).get());
            """
        )
        self.assertEqual(
            out[0],
            {
                "selectedId": "",
                "hovered": None,
                "playStatus": "stopped",
                "playPosition": 0,
                "playFirst": 0,
                "playStep": 0,
                "playCount": 0,
                "playSpeed": 1,
                "playBuildUp": True,
                "playGroupUid": "",
                "playGroupName": "",
                "playVolume": 0,
                "playTotalVolume": 0,
            },
        )


class SelectionTests(_ViewerLogicTestCase):
    def test_a_click_selects_switches_and_clears(self):
        out = self.run_js(
            """
            const store = createViewerStore(INITIAL_VIEWER_STATE);
            const selection = createSelectionController(store, () => true);
            for (const id of ["m1", "m2", "m2", "m1", "", ""]) {
              selection.click(id);
              out.push(store.get().selectedId);
            }
            selection.click("m1");
            selection.clear();
            out.push(store.get().selectedId);
            """
        )
        self.assertEqual(out, ["m1", "m2", "", "m1", "", "", ""])

    def test_selecting_or_clearing_drops_the_hover_info(self):
        out = self.run_js(
            """
            const store = createViewerStore(INITIAL_VIEWER_STATE);
            const selection = createSelectionController(store, () => true);
            store.set({ hovered: { name: "Pad" } });
            selection.click("m1");
            out.push(store.get().hovered);
            """
        )
        self.assertEqual(out, [None])

    def test_hover_info_is_ignored_while_something_is_selected(self):
        out = self.run_js(
            """
            const store = createViewerStore(INITIAL_VIEWER_STATE);
            const selection = createSelectionController(store, () => true);
            selection.hover({ name: "Pad" });
            out.push(store.get().hovered);
            selection.click("m1");
            selection.hover({ name: "Wall" });
            out.push(store.get().hovered);
            selection.clear();
            selection.hover({ name: "Wall" });
            out.push(store.get().hovered);
            selection.hover(null);
            out.push(store.get().hovered);
            """
        )
        self.assertEqual(out, [{"name": "Pad"}, None, {"name": "Wall"}, None])

    def test_a_selection_that_is_no_longer_shown_is_cleared(self):
        out = self.run_js(
            """
            const hidden = new Set();
            const store = createViewerStore(INITIAL_VIEWER_STATE);
            const selection = createSelectionController(store, (id) => !hidden.has(id));
            selection.click("m1");
            hidden.add("m2");
            selection.prune();
            out.push(store.get().selectedId);
            hidden.add("m1");
            selection.prune();
            out.push(store.get().selectedId);
            """
        )
        self.assertEqual(out, ["m1", ""])

    def test_the_highlight_is_the_theme_color_that_differs_most(self):
        out = self.run_js(
            """
            const orange = [0.9, 0.5, 0.3], blue = [0.1, 0.4, 0.8];
            out.push(pickHighlightColor([0.8, 0.5, 0.2], [orange, blue]));
            out.push(pickHighlightColor([0.1, 0.3, 0.7], [orange, blue]));
            """
        )
        self.assertEqual(out, [[0.1, 0.4, 0.8], [0.9, 0.5, 0.3]])


class PressTrackerTests(_ViewerLogicTestCase):
    def _press(self, events):
        return self.run_js(
            f"""
            const tracker = createPressTracker();
            for (const [kind, extra] of {json.dumps(events)}) {{
              const event = Object.assign({{ pointerId: 1, isPrimary: true, button: 0,
                pointerType: "mouse", clientX: 100, clientY: 50, timeStamp: 0 }}, extra);
              const result = tracker[kind](event);
              if (kind === "up") out.push(result);
            }}
            """
        )

    def test_a_still_click_gives_its_position(self):
        self.assertEqual(
            self._press(
                [("down", {}), ("move", {"clientX": 104}), ("up", {"clientX": 103})]
            ),
            [{"x": 103, "y": 50}],
        )

    def test_a_drag_is_not_a_click_even_when_it_returns(self):
        self.assertEqual(
            self._press(
                [
                    ("down", {}),
                    ("move", {"clientX": 105}),
                    ("move", {}),
                    ("up", {}),
                    ("down", {}),
                    ("up", {"clientY": 55}),
                ]
            ),
            [None, None],
        )

    def test_other_buttons_a_second_finger_and_a_cancel_are_not_clicks(self):
        self.assertEqual(
            self._press(
                [
                    ("down", {"button": 2}),
                    ("up", {"button": 2}),
                    ("down", {"pointerType": "touch"}),
                    (
                        "down",
                        {"pointerType": "touch", "pointerId": 2, "isPrimary": False},
                    ),
                    ("up", {"pointerType": "touch"}),
                    ("down", {"pointerType": "touch"}),
                    (
                        "down",
                        {"pointerType": "touch", "pointerId": 2, "isPrimary": False},
                    ),
                    ("up", {"pointerType": "touch", "pointerId": 2}),
                    ("down", {}),
                    ("cancel", {}),
                    ("up", {}),
                    ("down", {}),
                    ("up", {"pointerId": 9}),
                ]
            ),
            [None, None, None, None, None],
        )

    def test_one_press_is_one_click(self):
        self.assertEqual(
            self._press([("down", {}), ("up", {}), ("up", {})]),
            [{"x": 100, "y": 50}, None],
        )

    def test_a_tap_allows_more_movement_but_a_long_press_is_not_a_tap(self):
        touch = {"pointerType": "touch"}
        self.assertEqual(
            self._press(
                [
                    ("down", touch),
                    ("up", {**touch, "clientX": 108, "timeStamp": 499}),
                    ("down", touch),
                    ("up", {**touch, "clientX": 109}),
                    ("down", touch),
                    ("up", {**touch, "timeStamp": 500}),
                    ("down", {}),
                    ("up", {"timeStamp": 5000}),
                ]
            ),
            [{"x": 108, "y": 50}, None, None, {"x": 100, "y": 50}],
        )


class ViewerKeyTests(_ViewerLogicTestCase):
    def test_escape_clears_and_space_plays_unless_a_control_uses_the_key(self):
        out = self.run_js(
            """
            const key = (key, control = null, extra = {}) => viewerKeyAction(Object.assign(
              { key, target: { closest: (query) => control } }, extra));
            out.push(key("Escape"), key(" "), key("Escape", {}), key(" ", {}), key("a"));
            out.push(key(" ", null, { repeat: true }));
            for (const name of ["ctrlKey", "altKey", "metaKey", "shiftKey"])
              out.push(key(" ", null, { [name]: true }));
            out.push(viewerKeyAction({ key: " ", target: {} }));
            """
        )
        self.assertEqual(
            out,
            ["clear", "play", "clear", "", "", "", "", "", "", "", "play"],
        )

    def test_only_controls_with_their_own_space_key_keep_it(self):
        out = self.run_js(
            """
            viewerKeyAction({ key: " ", target: { closest: (q) => { out.push(q); return null; } } });
            """
        )
        self.assertEqual(
            out, ['button, a, select, textarea, input:not([type="range"])']
        )


class PlaybackGroupTests(_ViewerLogicTestCase):
    ELEMENTS = """
        const element = (id, areaUid, volume) => ({ id, areaUid, volume });
        const elements = [
          element("roof", "a2", null), element("wall", "a1", 5), element("loose", "", 1),
          element("pad", "a1", 7), element("odd", "gone", 2),
        ];
        const entries = [{ uid: "a1", name: "One" }, { uid: "empty", name: "Empty" }, { uid: "a2", name: "Two" }];
        const build = (selected, list = elements) =>
          buildPlaybackGroups(list, entries, (item) => item.areaUid, selected, "Unassigned",
            (item) => item.volume);
    """

    def test_groups_follow_the_list_without_empty_ones_and_unassigned_is_last(self):
        out = self.run_js(self.ELEMENTS + 'out.push(build(""));')
        self.assertEqual(
            out[0],
            [
                {"uid": "a1", "name": "One", "ids": ["wall", "pad"], "volume": 12},
                {"uid": "a2", "name": "Two", "ids": ["roof"], "volume": 0},
                {
                    "uid": "",
                    "name": "Unassigned",
                    "ids": ["loose", "odd"],
                    "volume": 3,
                },
            ],
        )

    def test_there_is_no_unassigned_group_when_every_item_has_one(self):
        out = self.run_js(
            self.ELEMENTS + 'out.push(build("", elements.slice(0, 2)), build("", []));'
        )
        self.assertEqual([group["uid"] for group in out[0]], ["a1", "a2"])
        self.assertEqual(out[1], [])

    def test_an_unassigned_group_without_a_volume_counts_as_zero(self):
        out = self.run_js(
            self.ELEMENTS
            + 'out.push(build("", [element("crane", "", null)])[0].volume);'
        )
        self.assertEqual(out, [0])

    def test_a_selected_group_plays_alone(self):
        out = self.run_js(self.ELEMENTS + 'out.push(build("a2"), build("empty"));')
        self.assertEqual(
            out, [[{"uid": "a2", "name": "Two", "ids": ["roof"], "volume": 0}], []]
        )

    def test_the_timeline_has_one_step_per_group(self):
        out = self.run_js(
            """
            const timeline = createPlaybackTimeline([
              { uid: "a", name: "A", ids: ["1", "2"], volume: 0.1 },
              { uid: "b", name: "B", ids: ["3"], volume: 0.2 }]);
            out.push(timeline.count, ["1", "2", "3", "x"].map((id) => timeline.stepOf(id)));
            out.push(["a", "b", "x"].map((uid) => timeline.stepOfGroup(uid)));
            out.push([1, 2].map((step) => timeline.groupAt(step).name));
            out.push([0, 1, 2].map((step) => timeline.volumeThrough(step)));
            const empty = createPlaybackTimeline([]);
            out.push(empty.count, empty.volumeThrough(0));
            """
        )
        self.assertEqual(
            out,
            [
                2,
                [1, 1, 2, 0],
                [1, 2, 0],
                ["A", "B"],
                [0, 0.1, 0.1 + 0.2],
                0,
                0,
            ],
        )


class PlaybackControllerTests(_ViewerLogicTestCase):
    """Three groups; a step lasts 2 s at 1x, so run(2100) enters the next one."""

    EVERYTHING = "a1 a2 a3 b1 b2 c1"

    def test_each_step_adds_a_whole_group_and_the_end_pauses(self):
        out = self.play_js(
            """
            out.push(snap());
            playback.play(); out.push(snap());
            start(); run(1900); out.push(snap());
            run(200); out.push(snap(), store.get().playGroupName);
            run(2000); out.push(snap(), store.get().playGroupName);
            run(1700); out.push(snap()[0]);
            run(300); out.push(snap());
            run(5000); out.push(snap());
            """
        )
        self.assertEqual(
            out,
            [
                ["stopped", 1, self.EVERYTHING],
                ["playing", 1, "a1 a2 a3"],
                ["playing", 1, "a1 a2 a3"],
                ["playing", 2, "a1 a2 a3 b1 b2"],
                "Area B",
                ["playing", 3, self.EVERYTHING],
                "Area C",
                "playing",
                ["paused", 3, self.EVERYTHING],
                ["paused", 3, self.EVERYTHING],
            ],
        )

    def test_one_group_at_a_time_hides_the_previous_group_until_the_end(self):
        out = self.play_js(
            """
            store.set({ playBuildUp: false });
            playback.play(); start(); out.push(snap());
            run(2100); out.push(snap());
            run(2000); out.push(snap());
            run(2000); out.push(snap());
            playback.seek(99); out.push(snap());
            playback.seek(1); out.push(snap());
            playback.stop(); out.push(snap());
            """
        )
        self.assertEqual(
            out,
            [
                ["playing", 1, "a1 a2 a3"],
                ["playing", 2, "b1 b2"],
                ["playing", 3, "c1"],
                ["paused", 3, self.EVERYTHING],
                ["paused", 3, "c1"],
                ["paused", 1, "a1 a2 a3"],
                ["stopped", 1, self.EVERYTHING],
            ],
        )

    def test_time_counts_not_frames(self):
        out = self.play_js(
            """
            for (const step of [10, 50, 125]) {
              playback.restart(); start(); run(3000, step);
              out.push(Number(store.get().playPosition.toFixed(6)));
            }
            """
        )
        self.assertEqual(out, [1.5, 1.5, 1.5])

    def test_a_long_gap_between_frames_moves_a_quarter_second_at_most(self):
        out = self.play_js(
            """
            playback.play(); start();
            playback.advance((clock += 3600000)); out.push(store.get().playPosition);
            playback.advance((clock -= 5000)); out.push(store.get().playPosition);
            """
        )
        self.assertEqual(out, [0.125, 0.125])

    def test_pause_keeps_the_place_and_the_paused_time_does_not_count(self):
        out = self.play_js(
            """
            playback.play(); start(); run(3000);
            playback.pause(); out.push(snap());
            run(9000); out.push(snap());
            playback.play(); start(); out.push(snap());
            run(900); out.push(snap());
            run(200); out.push(snap());
            """
        )
        self.assertEqual(
            out,
            [
                ["paused", 2, "a1 a2 a3 b1 b2"],
                ["paused", 2, "a1 a2 a3 b1 b2"],
                ["playing", 2, "a1 a2 a3 b1 b2"],
                ["playing", 2, "a1 a2 a3 b1 b2"],
                ["playing", 3, self.EVERYTHING],
            ],
        )

    def test_pause_does_nothing_unless_playing(self):
        out = self.play_js("playback.pause(); out.push(snap());")
        self.assertEqual(out, [["stopped", 1, self.EVERYTHING]])

    def test_stop_shows_the_whole_model_and_nothing_runs_afterwards(self):
        out = self.play_js(
            """
            playback.play(); start(); run(500);
            playback.stop(); out.push(snap());
            let changes = 0; store.subscribe(() => { changes += 1; });
            run(5000); out.push(snap(), changes);
            playback.play(); start(); out.push(snap());
            """
        )
        self.assertEqual(
            out,
            [
                ["stopped", 1, self.EVERYTHING],
                ["stopped", 1, self.EVERYTHING],
                0,
                ["playing", 1, "a1 a2 a3"],
            ],
        )

    def test_restart_plays_from_the_first_group_in_every_state(self):
        out = self.play_js(
            """
            playback.restart(); out.push(snap());
            start(); run(2500); playback.restart(); out.push(snap(), store.get().playPosition);
            playback.pause(); playback.seek(3); playback.restart(); out.push(snap());
            """
        )
        first = ["playing", 1, "a1 a2 a3"]
        self.assertEqual(out, [first, first, 0, first])

    def test_play_starts_over_once_everything_is_shown(self):
        out = self.play_js(
            """
            playback.play(); start(); run(7000); out.push(snap());
            playback.play(); out.push(snap());
            playback.pause(); playback.seek(3); playback.play(); out.push(snap());
            store.set({ playBuildUp: false });
            playback.pause(); playback.seek(3); playback.play(); out.push(snap());
            start(); run(2100); playback.play(); out.push(snap());
            """
        )
        first = ["playing", 1, "a1 a2 a3"]
        self.assertEqual(
            out,
            [
                ["paused", 3, self.EVERYTHING],
                first,
                first,
                ["playing", 3, "c1"],
                first,
            ],
        )

    def test_toggle_plays_and_pauses(self):
        out = self.play_js(
            """
            for (let i = 0; i < 3; i++) { playback.toggle(); out.push(store.get().playStatus); }
            """
        )
        self.assertEqual(out, ["playing", "paused", "playing"])

    def test_scrubbing_forward_adds_groups_and_back_removes_them(self):
        out = self.play_js(
            """
            for (const step of [2, 3, 1, 99, -5]) { playback.seek(step); out.push(snap()); }
            playback.play(); start(); run(1000); playback.seek(2); out.push(snap());
            run(1900); out.push(snap());
            run(200); out.push(snap());
            """
        )
        self.assertEqual(
            out,
            [
                ["paused", 2, "a1 a2 a3 b1 b2"],
                ["paused", 3, self.EVERYTHING],
                ["paused", 1, "a1 a2 a3"],
                ["paused", 3, self.EVERYTHING],
                ["paused", 1, "a1 a2 a3"],
                ["playing", 2, "a1 a2 a3 b1 b2"],
                ["playing", 2, "a1 a2 a3 b1 b2"],
                ["playing", 3, self.EVERYTHING],
            ],
        )

    def test_the_clock_waits_while_the_slider_is_held(self):
        out = self.play_js(
            """
            playback.play(); start();
            playback.setScrubbing(true); playback.seek(2); run(9000); out.push(snap());
            playback.setScrubbing(false); start(); run(2100); out.push(snap());
            playback.setScrubbing(true); playback.stop(); playback.play(); start(); run(2100);
            out.push(snap());
            """
        )
        self.assertEqual(
            out,
            [
                ["playing", 2, "a1 a2 a3 b1 b2"],
                ["playing", 3, self.EVERYTHING],
                ["playing", 2, "a1 a2 a3 b1 b2"],
            ],
        )

    def test_speed_steps_between_a_quarter_and_four_times(self):
        out = self.play_js(
            """
            for (const step of [-1, -1, -1]) { playback.changeSpeed(step); out.push(store.get().playSpeed); }
            playback.play(); start(); run(7900); out.push(store.get().playStep);
            run(200); out.push(store.get().playStep);
            for (const step of [1, 1, 1, 1, 1]) { playback.changeSpeed(step); out.push(store.get().playSpeed); }
            playback.restart(); start(); run(450); out.push(store.get().playStep);
            run(100); out.push(store.get().playStep);
            """
        )
        self.assertEqual(out, [0.5, 0.25, 0.25, 1, 2, 0.5, 1, 2, 4, 4, 1, 2])

    def test_a_chosen_group_is_one_step_that_ends_paused(self):
        out = self.play_js(
            """
            playback.setGroup("b"); playback.play(); out.push(snap(), store.get().playCount);
            start(); run(1900); out.push(snap());
            run(200); out.push(snap());
            """
        )
        self.assertEqual(
            out,
            [
                ["playing", 1, "b1 b2"],
                1,
                ["playing", 1, "b1 b2"],
                ["paused", 1, "b1 b2"],
            ],
        )

    def test_choosing_a_group_starts_from_the_beginning_in_the_same_state(self):
        out = self.play_js(
            """
            playback.play(); start(); run(2500);
            playback.setGroup("b"); out.push(snap(), store.get().playGroupName, store.get().playPosition);
            playback.pause(); playback.setGroup(""); out.push(snap(), store.get().playCount);
            playback.stop(); playback.setGroup("b"); out.push(snap(), store.get().playGroupUid);
            """
        )
        self.assertEqual(
            out,
            [
                ["playing", 1, "b1 b2"],
                "Area B",
                0,
                ["paused", 1, "a1 a2 a3"],
                3,
                ["stopped", 1, self.EVERYTHING],
                "b",
            ],
        )

    def test_a_filter_change_keeps_the_place_in_the_current_group(self):
        out = self.play_js(
            """
            playback.play(); start(); run(3000);
            const whole = groups;
            const filter = (...uids) => {
              groups = whole.filter((group) => uids.includes(group.uid)); playback.rescope();
              out.push([...snap(), Number(store.get().playPosition.toFixed(6))]);
            };
            filter("b", "c"); filter("a", "b", "c"); filter("a", "c"); filter("a", "b", "c"); filter("c");
            """
        )
        self.assertEqual(
            out,
            [
                ["playing", 1, "b1 b2", 0.5],
                ["playing", 2, "a1 a2 a3 b1 b2", 1.5],
                ["playing", 1, "a1 a2 a3", 0.5],
                ["playing", 1, "a1 a2 a3", 0.5],
                ["playing", 1, "c1", 0],
            ],
        )

    def test_a_filter_change_inside_a_group_and_after_the_end_moves_nothing(self):
        out = self.play_js(
            """
            playback.seek(2);
            const whole = groups;
            groups = [groups[0], { uid: "b", name: "Area B", ids: ["b2"] }, groups[2]];
            playback.rescope(); out.push(snap());
            playback.play(); start(); run(7000);
            groups = whole.slice(0, 2); playback.rescope(); out.push(snap(), store.get().playPosition);
            groups = whole; playback.rescope(); out.push(snap(), store.get().playPosition);
            """
        )
        self.assertEqual(
            out,
            [
                ["paused", 2, "a1 a2 a3 b2"],
                ["paused", 2, "a1 a2 a3 b1 b2"],
                2,
                ["paused", 3, self.EVERYTHING],
                3,
            ],
        )

    def test_nothing_to_play_stops_and_refuses_every_command(self):
        out = self.play_js(
            """
            playback.play(); start(); run(500);
            groups = []; playback.rescope(); out.push(snap());
            playback.play(); playback.restart(); playback.seek(3); playback.toggle(); out.push(snap());
            """
        )
        self.assertEqual(out, [["stopped", 0, self.EVERYTHING]] * 2)

    def test_objects_that_are_no_element_stay_during_playback(self):
        out = self.play_js(
            """
            playback.seek(1);
            out.push(playback.isRevealed(""), playback.isRevealed(undefined), playback.isRevealed("other"));
            """
        )
        self.assertEqual(out, [True, True, False])

    def test_the_status_text_names_the_group_and_its_step(self):
        out = self.run_js(
            """
            const text = (patch) => playbackStatusText(Object.assign({}, INITIAL_VIEWER_STATE, patch));
            out.push(text({ playCount: 0 }), text({ playCount: 1 }), text({ playCount: 8 }));
            out.push(text({ playStatus: "paused", playCount: 8, playStep: 2, playGroupName: "East" }));
            """
        )
        self.assertEqual(
            out, ["Nothing to play", "1 group", "8 groups", "East: 2 of 8"]
        )

    def test_the_volume_comes_three_spaces_before_the_step_label(self):
        out = self.run_js(
            """
            const text = (patch) => playbackStatusText(Object.assign({}, INITIAL_VIEWER_STATE,
              { playCount: 16, playStep: 4, playGroupName: "1st-PT4-SG #3",
                playVolume: 493 * 27, playTotalVolume: 3743 * 27 }, patch));
            out.push(text({ playStatus: "paused" }), text({ playStatus: "playing" }));
            out.push(text({ playCount: 3 }));
            out.push(text({ playStatus: "paused", playVolume: 0 }));
            out.push(text({ playStatus: "paused", playVolume: 0, playTotalVolume: 0 }));
            out.push(text({ playVolume: 0, playTotalVolume: 0 }));
            """
        )
        playing = "493.0 CY of 3,743.0 CY   1st-PT4-SG #3: 4 of 16"
        self.assertEqual(
            out,
            [
                playing,
                playing,
                "3,743.0 CY   3 groups",
                "0 CY of 3,743.0 CY   1st-PT4-SG #3: 4 of 16",
                "1st-PT4-SG #3: 4 of 16",
                "16 groups",
            ],
        )

    def test_only_the_group_name_is_the_part_that_may_be_cut(self):
        out = self.run_js(
            """
            const parts = (patch) => playbackStatusParts(Object.assign({}, INITIAL_VIEWER_STATE,
              { playCount: 2, playStep: 1, playGroupName: "East", playVolume: 27,
                playTotalVolume: 54 }, patch));
            out.push(parts({ playStatus: "playing" }), parts({}));
            """
        )
        self.assertEqual(
            out,
            [
                {"volume": "1.0 CY of 2.0 CY   ", "name": "East", "step": ": 1 of 2"},
                {"volume": "2.0 CY   ", "name": "", "step": "2 groups"},
            ],
        )


class PlaybackVolumeTests(_ViewerLogicTestCase):
    """The volumes are 100, 0 and 20.5 CY."""

    def volumes_js(self, body):
        return self.play_js(
            """
            const cy = () => [store.get().playVolume, store.get().playTotalVolume]
              .map((volume) => volume / 27);
            """
            + body
        )

    def test_each_step_adds_the_volume_of_its_group_in_both_modes(self):
        for mode in ("true", "false"):
            with self.subTest(build_up=mode):
                out = self.volumes_js(
                    f"""
                    store.set({{ playBuildUp: {mode} }});
                    playback.play(); start();
                    out.push(cy());
                    run(2100); out.push(cy());
                    run(2000); out.push(cy());
                    run(2000); out.push(cy(), store.get().playStatus);
                    out.push(store.get().playVolume === store.get().playTotalVolume);
                    """
                )
                self.assertEqual(
                    out,
                    [
                        [100, 120.5],
                        [100, 120.5],
                        [120.5, 120.5],
                        [120.5, 120.5],
                        "paused",
                        True,
                    ],
                )

    def test_scrubbing_restart_and_stop_recompute_the_progress(self):
        out = self.volumes_js(
            """
            playback.seek(3); out.push(cy());
            playback.seek(1); out.push(cy());
            playback.seek(3); playback.restart(); out.push(cy());
            playback.seek(3); playback.stop(); out.push(cy()[1], playbackStatusText(store.get()));
            """
        )
        self.assertEqual(
            out,
            [
                [120.5, 120.5],
                [100, 120.5],
                [100, 120.5],
                120.5,
                "120.5 CY   3 groups",
            ],
        )

    def test_a_chosen_group_has_its_own_total(self):
        out = self.volumes_js(
            """
            playback.seek(2);
            for (const uid of ["c", "b", ""]) {
              playback.setGroup(uid);
              out.push(cy(), playbackStatusText(store.get()));
            }
            """
        )
        self.assertEqual(
            out,
            [
                [20.5, 20.5],
                "20.5 CY of 20.5 CY   Area C: 1 of 1",
                [0, 0],
                "Area B: 1 of 1",
                [100, 120.5],
                "100.0 CY of 120.5 CY   Area A: 1 of 3",
            ],
        )

    def test_a_filter_change_recomputes_both_numbers_at_the_same_place(self):
        out = self.volumes_js(
            """
            playback.seek(3);
            groups = groups.map((group) => group.uid === "a"
              ? Object.assign({}, group, { ids: ["a1"], volume: 27 * 40 }) : group);
            playback.rescope();
            out.push(cy(), store.get().playStep);
            groups = groups.slice(1);
            playback.rescope();
            out.push(cy(), store.get().playGroupName);
            groups = [];
            playback.rescope();
            out.push(cy(), playbackStatusText(store.get()));
            """
        )
        self.assertEqual(
            out,
            [[60.5, 60.5], 3, [20.5, 20.5], "Area C", [0, 0], "Nothing to play"],
        )

    def test_the_text_does_not_change_between_two_steps(self):
        out = self.volumes_js(
            """
            playback.play(); start();
            let changes = 0;
            store.subscribe((state, before) => {
              if (playbackStatusText(state) !== playbackStatusText(before)) changes += 1;
            });
            run(1900); out.push(changes);
            run(300); out.push(changes);
            """
        )
        self.assertEqual(out, [0, 1])


_VOLUME_FUNCTIONS = (
    "elementHoverStats",
    "elementStats",
)
_PANEL_FUNCTIONS = (
    *_VOLUME_FUNCTIONS,
    "escapeHtml",
    "hoverTipHtml",
    "hoverInfo",
    "compareByName",
    "compareConditionEntries",
    "isGroupVisible",
    "isObjectVisible",
    "isObjectShown",
    "setRenderedObjectVisible",
    "renderObjectVisibility",
    "applyObjectVisibility",
    "updateVisibilityRows",
    "setGroupVisible",
    "setRegistryVisible",
    "getVisibilityGroupRegistry",
    "createVisibilityRow",
    "createGroupSelectButton",
    "renderGroupSelection",
    "renderVisibilitySection",
    "groupConditionEntries",
    "renderConditionSection",
    "getListedGroupEntries",
    "updateVisibilityGroupOptions",
    "buildLayerPanel",
    "setVisibilityGroup",
    "renderPlayer",
)
_BOX_MESH_JS = """
const boxMesh = (cubicYards, open = false) => {
  const w = 36, h = 36, d = 36 * cubicYards;
  const positions = [0,0,0, w,0,0, w,h,0, 0,h,0, 0,0,d, w,0,d, w,h,d, 0,h,d];
  const index = [0,2,1, 0,3,2, 4,5,6, 4,6,7, 0,1,5, 0,5,4, 3,6,2, 3,7,6,
    1,2,6, 1,6,5, 0,4,7, 0,7,3];
  return { positions, index: open ? index.slice(3) : index };
};
"""
_PANEL_JS = (
    _BOX_MESH_JS
    + """
class Node_ {
  constructor(tag) {
    Object.assign(this, { tag, children: [], attributes: {}, listeners: {},
      dataset: {}, style: {}, className: "", textContent: "" });
    this.classList = { toggle() {} };
  }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, run) { this.listeners[name] = run; }
  set innerHTML(_text) { this.children = []; }
  all() { return this.children.flatMap((node) => [node, ...node.all()]); }
  querySelectorAll(query) {
    return this.all().filter((node) => `.${node.className.split(" ")[0]}` === query);
  }
  querySelector(query) {
    return this.all().find((node) =>
      query.startsWith("input") ? node.tag === "input"
        : node.className.split(" ").includes(query.slice(1)));
  }
}
const document = { createElement: (tag) => new Node_(tag) };
const layerList = new Node_("div");
const visibilityGroupSelect = { value: "", options: VISIBILITY_GROUPS.map((value) => ({ value })) };
const layerShowAll = {}, layerHideAll = {};
const layerRows = new Map(), conditionRows = new Map(), areaRows = new Map();
const updatePageComboRows = () => {};
const refs = (names) => new Map(names.map(([uid, name], refNo) =>
  [uid, { uid, name, visible: true, refNo }]));
const layerVisibility = refs([["l1", "Concrete"], ["l2", "Cranes"], ["__unlayered__", "Unlayered"]]);
const conditionVisibility = refs([["c1", "Slab"], ["c2", "Wall"]]);
const areaVisibility = refs([["a1", "East"], ["a2", "West"]]);
const page3dVisibility = refs([["p1", "First"], ["p2", "Second"]]);
let towerCraneEnabled = true;
const visibilityObjects = [];
const sceneElements = new Map();
const add = (id, layerUid, conditionUid, areaUid, pageUid, mesh) => {
  const userData = { elementId: id, layerUid, conditionUid, areaUid, pageUid,
    usesPage3dVisibility: true, hoverName: id, hoverGeometry: mesh };
  const object = { isObject3D: true, visible: true, userData };
  visibilityObjects.push(object);
  sceneElements.set(id, { id, layerUid, conditionUid, areaUid, object });
};
add("m1", "l1", "c1", "a1", "p1", boxMesh(1000));
add("m2", "l1", "c2", "a1", "p2", boxMesh(234.56));
add("m3", "__unlayered__", "c2", "", "p1", boxMesh(2.25));
add("open", "l1", "c1", "a2", "p1", boxMesh(50, true));
add("crane", "l2", "c1", "a2", "p1", undefined);
let visibilityGroup = "layer";
let groupVolumes = new Map();
const viewerStore = createViewerStore(INITIAL_VIEWER_STATE);
const selection = createSelectionController(viewerStore, () => true);
PAGE_PLAYBACK
const rows = () => [...layerRows.values(), ...conditionRows.values(), ...areaRows.values()];
const texts = () => rows().map((row) => ["visibility-name", "visibility-volume"]
  .map((name) => row.querySelector(`.${name}`).textContent).join(": "));
buildLayerPanel();
"""
)
_LAYER_TEXTS = ["Concrete: 1,234.6 CY", "Cranes: 0 CY", "Unlayered: 2.3 CY"]


class GroupVolumeTests(_ViewerLogicTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.logic = "\n".join(
            [cls.logic]
            + [
                _js_constant(cls.html, name)
                for name in (
                    "VISIBILITY_GROUPS",
                    "FALLBACK_VISIBILITY_NAME",
                    "UNASSIGNED_CDN_TYPE_UID",
                    "UNASSIGNED_CDN_TYPE_NAME",
                )
            ]
            + [_extract_js_function(cls.html, name) for name in _PANEL_FUNCTIONS]
        )

    def panel_js(self, body):
        start = self.html.index("const playback = createPlaybackController(")
        playback = self.html[start : self.html.index("\n    );", start) + 7]
        return self.run_js(_PANEL_JS.replace("PAGE_PLAYBACK", playback) + body)

    def test_the_player_counts_the_visible_meshes_the_rows_count(self):
        out = self.panel_js(
            """
            const text = () => playbackStatusText(viewerStore.get());
            out.push(text());
            playback.seek(1); out.push(text());
            playback.seek(3); out.push(text());
            setVisibilityGroup("area"); out.push(text());
            playback.seek(3); out.push(text());
            page3dVisibility.get("p2").visible = false;
            applyObjectVisibility(); out.push(text());
            playback.setGroup("a1"); out.push(text());
            setGroupVisible(areaVisibility, "a1", false); out.push(text());
            playback.setGroup(""); out.push(text());
            """
        )
        self.assertEqual(
            out,
            [
                "1,236.8 CY   3 groups",
                "1,234.6 CY of 1,236.8 CY   Concrete: 1 of 3",
                "1,236.8 CY of 1,236.8 CY   Unlayered: 3 of 3",
                "1,234.6 CY of 1,236.8 CY   East: 1 of 3",
                "1,236.8 CY of 1,236.8 CY   Unassigned: 3 of 3",
                "1,002.3 CY of 1,002.3 CY   Unassigned: 3 of 3",
                "1,000.0 CY of 1,000.0 CY   East: 1 of 1",
                "Nothing to play",
                "2.3 CY   2 groups",
            ],
        )

    def test_the_page_shows_the_whole_text_and_updates_it_with_the_volume(self):
        out = self.panel_js(
            """
            const control = () => new Node_("control");
            const [player, playButton, restartButton, stopButton, slowerButton, fasterButton,
              playerSpeed, playerStatus, playerVolume, playerGroup, playerStep,
              playerPosition] = Array.from({ length: 12 }, control);
            playback.seek(1);
            renderPlayer(viewerStore.get());
            out.push([playerVolume, playerGroup, playerStep].map((part) => part.textContent));
            out.push(playerStatus.title, playerPosition.attributes["aria-valuetext"]);
            """
        )
        full = "1,234.6 CY of 1,236.8 CY   Concrete: 1 of 3"
        self.assertEqual(
            out,
            [["1,234.6 CY of 1,236.8 CY   ", "Concrete", ": 1 of 3"], full, full],
        )

    def test_a_volume_has_one_decimal_and_thousands_separators_and_zero_is_plain(self):
        out = self.run_js(
            "for (const yards of [0, 0.04, 0.06, 12, 124.46, 999.96, 1234567.89])"
            " out.push(formatCubicYards(yards * 27));"
        )
        self.assertEqual(
            out,
            [
                "0 CY",
                "0.0 CY",
                "0.1 CY",
                "12.0 CY",
                "124.5 CY",
                "1,000.0 CY",
                "1,234,567.9 CY",
            ],
        )

    def test_a_total_is_rounded_once_after_adding(self):
        out = self.run_js(
            """
            const items = [0.04, 0.04, 0.04].map((yards) => ({ uid: "a", cf: yards * 27 }));
            const total = sumGroupVolumes(items, (item) => item.uid, (item) => item.cf);
            out.push(formatCubicYards(total.get("a")));
            """
        )
        self.assertEqual(out, ["0.1 CY"])

    def test_items_without_a_volume_add_nothing(self):
        out = self.run_js(
            """
            const items = [["a", 5], ["a", null], ["a", undefined], ["a", NaN], ["b", null], ["", 7]];
            out.push(Array.from(sumGroupVolumes(items, (item) => item[0], (item) => item[1])));
            """
        )
        self.assertEqual(out, [[["a", 5], ["", 7]]])

    def test_each_mode_shows_the_totals_of_its_groups(self):
        out = self.panel_js(
            """
            out.push(texts());
            for (const mode of ["condition", "area", "layer"]) {
              setVisibilityGroup(mode);
              out.push(texts());
            }
            """
        )
        self.assertEqual(
            out,
            [
                _LAYER_TEXTS,
                ["Slab: 1,000.0 CY", "Wall: 236.8 CY"],
                ["East: 1,234.6 CY", "West: 0 CY"],
                _LAYER_TEXTS,
            ],
        )

    def test_the_mode_the_list_falls_back_to_gets_its_own_totals(self):
        out = self.panel_js(
            "layerVisibility.clear(); buildLayerPanel(); out.push(visibilityGroup, texts());"
        )
        self.assertEqual(out, ["condition", ["Slab: 1,000.0 CY", "Wall: 236.8 CY"]])

    def test_filters_pages_and_the_animation_do_not_change_the_totals(self):
        out = self.panel_js(
            """
            const check = () => { out.push(texts()); buildLayerPanel(); out.push(texts()); };
            playback.play();
            check();
            playback.stop();
            setGroupVisible(layerVisibility, "l1", false);
            check();
            setRegistryVisible(conditionVisibility, false);
            page3dVisibility.get("p1").visible = false;
            applyObjectVisibility();
            check();
            out.push(visibilityObjects.some((object) => object.visible));
            """
        )
        self.assertEqual(out, [_LAYER_TEXTS] * 6 + [False])

    def test_a_group_of_one_element_reads_as_the_info_box_does(self):
        out = self.panel_js(
            """
            setVisibilityGroup("condition");
            out.push(texts()[0]);
            out.push(hoverTipHtml(hoverInfo({ object: sceneElements.get("m1").object })));
            """
        )
        self.assertEqual(
            out,
            ["Slab: 1,000.0 CY", "<b>m1</b><span>9,000 SF   1,000.0 CY</span>"],
        )

    def test_an_element_is_measured_only_once(self):
        out = self.panel_js(
            """
            const before = sceneElements.get("m1").object.userData.hoverStats;
            setVisibilityGroup("area");
            hoverInfo({ object: sceneElements.get("m1").object });
            out.push(before !== undefined
              && before === sceneElements.get("m1").object.userData.hoverStats);
            """
        )
        self.assertEqual(out, [True])

    def test_a_row_reads_out_its_volume_and_keeps_its_tooltip_and_button(self):
        out = self.panel_js(
            """
            const row = rows()[0];
            const button = row.querySelector(".visibility-select");
            out.push(row.title, row.querySelector("input").attributes["aria-label"]);
            out.push(row.children.map((node) => node.className || node.tag));
            out.push(button.title, button.attributes["aria-label"]);
            button.listeners.click();
            out.push(viewerStore.get().playGroupUid, texts());
            """
        )
        self.assertEqual(
            out,
            [
                "Concrete",
                "Concrete, 1,234.6 CY",
                ["input", "visibility-name", "visibility-volume", "visibility-select"],
                "Play only Concrete",
                "Select Concrete",
                "l1",
                _LAYER_TEXTS,
            ],
        )

    def test_long_names_are_cut_and_the_volume_keeps_its_width(self):
        css = " ".join(self.html.split())
        name = css.split(".visibility-name {", 1)[1].split("}", 1)[0]
        volume = css.split(".visibility-volume {", 1)[1].split("}", 1)[0]
        for rule in (
            "flex: 1;",
            "min-width: 0;",
            "overflow: hidden;",
            "text-overflow: ellipsis;",
            "white-space: nowrap;",
        ):
            self.assertIn(rule, name)
        self.assertIn("flex: none;", volume)
        self.assertIn("white-space: nowrap;", volume)

    def test_an_exported_model_totals_the_cut_meshes_it_shows(self):
        takeoffs = [
            *same_type_negative_takeoffs(),
            Takeoff(uid="whole", condition_uid="count", position=[100.0, 0.0]),
        ]
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "export.html"
            self.assertEqual(export_html(takeoffs, target), str(target))
            scene = _embedded_scene(target.read_text(encoding="utf-8"))
        out = self.run_js(
            f"""
            const elements = {json.dumps(scene["geometries"])}.map((item) => ({{
              uid: item.condition_uid, object: {{ userData: {{
                hoverGeometry: {{ positions: item.vertices, index: item.indices }} }} }} }}));
            const volumes = elements.map((item) => elementStats(item.object).volumeCf * 1728);
            const totals = sumGroupVolumes(elements, (item) => item.uid,
              (item) => elementStats(item.object).volumeCf);
            out.push(volumes.map(Math.round), Array.from(totals.keys()),
              Math.round(totals.get("count") * 1728));
            """
        )
        self.assertEqual(out, [[2000, 4000], ["count"], 6000])


class ViewerWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = _generate_html(_MINIMAL_SCENE, "Viewer")

    def assertInFunction(self, name, *parts):
        body = _compact_code(_extract_js_function(self.html, name))
        for part in parts:
            self.assertIn(_compact_code(part), body)

    def test_the_drawing_loop_is_the_only_clock(self):
        self.assertInFunction(
            "animate", "requestAnimationFrame(animate)", "playback.advance(now)"
        )
        self.assertEqual(self.html.count("requestAnimationFrame("), 1)
        self.assertNotIn("setInterval(", self.html)

    def test_filters_playback_and_selection_share_one_visibility_path(self):
        self.assertInFunction(
            "isObjectShown",
            "isObjectVisible(object) && playback.isRevealed(object.userData.elementId)",
        )
        self.assertInFunction(
            "renderObjectVisibility", "isObjectShown(object)", "selection.prune()"
        )
        self.assertInFunction(
            "applyObjectVisibility", "playback.rescope()", "renderObjectVisibility()"
        )

    def test_every_change_of_the_shown_groups_is_drawn(self):
        self.assertInFunction(
            "renderViewerState",
            'if (changed("playStatus", "playFirst", "playStep", "playGroupUid")) {'
            " renderObjectVisibility(); }",
        )

    def test_the_player_text_follows_its_volumes_and_is_not_announced(self):
        self.assertInFunction(
            "renderViewerState",
            """if (changed("playStatus", "playStep", "playCount", "playSpeed",
            "playGroupName", "playVolume", "playTotalVolume",)) { renderPlayer(state); }""",
        )
        self.assertIn(
            _compact_code(
                """<output id="player-status" aria-live="off"><span id="player-volume"></span
                ><span id="player-label"><span id="player-group"></span
                ><span id="player-step"></span></span></output>"""
            ),
            _compact_code(self.html),
        )

    def test_the_player_cuts_the_group_name_but_never_a_number(self):
        css = " ".join(self.html.split())

        def rule(selector):
            return css.split(f"{selector} {{", 1)[1].split("}", 1)[0]

        for text in ("min-width: 0;", "overflow: hidden;", "text-overflow: ellipsis;"):
            self.assertIn(text, rule("#player-group"))
        self.assertEqual(rule("#player-volume, #player-step").strip(), "flex: none;")
        self.assertIn("flex: 1 1 100%;", rule("#player-status"))
        self.assertIn("flex-wrap: wrap;", rule("#player-status"))
        self.assertIn("white-space: pre;", rule("#player-status"))

    def test_a_wide_player_puts_its_text_at_the_right_of_the_button_row(self):
        css = " ".join(self.html.split())
        self.assertIn(
            "container-type: inline-size;",
            css.split("#player {", 1)[1].split("}", 1)[0],
        )
        wide = css.split("@container (min-width: 660px) {", 1)[1].split("} }", 1)[0]
        self.assertEqual(
            [rule.strip() for rule in wide.split("}")],
            [
                (
                    "#player-status { flex: 1 1 auto; flex-wrap: nowrap;"
                    " justify-content: flex-end;"
                ),
                "#player-label { display: contents;",
                "#player-group { flex: 0 1 max-content; width: 4ch;",
            ],
        )

    def test_the_player_keeps_buttons_speed_text_and_slider_in_this_order(self):
        markup = self.html.split('id="player"', 1)[1].split("</div>", 1)[0]
        self.assertEqual(
            re.findall(r'<(?:button|output|input)[^>]* id="player-([a-z]+)"', markup),
            [
                "play",
                "restart",
                "stop",
                "slower",
                "speed",
                "faster",
                "status",
                "position",
            ],
        )
        slider = " ".join(self.html.split()).split("#player-position {", 1)[1]
        self.assertIn("flex: 1 1 100%;", slider.split("}", 1)[0])

    def test_the_slider_moves_only_between_two_or_more_groups(self):
        self.assertInFunction(
            "renderPlayer",
            "playerPosition.disabled = state.playCount < 2;",
            "playerPosition.max = String(Math.max(state.playCount, 1));",
            "playerPosition.value = String(state.playStep);",
        )

    def test_selection_and_hover_share_picking_and_the_quantities_text(self):
        self.assertInFunction("updateHoverTip", "pickElement(pointer)")
        self.assertInFunction(
            "handleViewerClick", "pickElement(point)", "selection.click("
        )
        self.assertInFunction(
            "renderTip", "hoverTipHtml(", "hoverInfo({ object: selected.object })"
        )
        self.assertEqual(self.html.count("new THREE.Raycaster("), 1)

    def test_the_player_is_a_labelled_group_of_native_controls(self):
        markup = self.html.split('id="player"', 1)[1].split('<div id="plan-view"', 1)[0]
        for control in ("play", "restart", "stop", "slower", "faster"):
            self.assertIn(f'id="player-{control}"', markup)
        self.assertRegex(
            markup, r'<input id="player-position" type="range"[^>]*aria-label='
        )


class ExportedFileTests(unittest.TestCase):
    TAKEOFFS = (
        ("one", 0.0, "area-1"),
        ("two", 100.0, "area-2"),
        ("three", 200.0, "area-1"),
    )

    def _export(self, folder, name):
        takeoffs = [
            Takeoff(uid=uid, condition_uid="count", position=[x, 0.0], area_uid=area)
            for uid, x, area in self.TAKEOFFS
        ]
        target = Path(folder) / name
        self.assertEqual(export_html(takeoffs, target), str(target))
        return target.read_bytes()

    def test_the_same_model_gives_the_same_file(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self._export(folder, "first.html")
            second = self._export(folder, "second.html")
        self.assertEqual(first, second)
        scene = _embedded_scene(first.decode("utf-8"))
        self.assertEqual(
            [entry["takeoff_uid"] for entry in scene["geometries"]],
            ["one", "two", "three"],
        )

    def test_the_file_names_no_address_beyond_the_libraries_it_already_loads(self):
        with tempfile.TemporaryDirectory() as folder:
            text = self._export(folder, "export.html").decode("utf-8")
        addresses = set(re.findall(r"[a-z]+://[^\s\"'<>`]+", text))
        self.assertEqual(addresses, _KNOWN_ADDRESSES)
        for loader in (
            "fetch(",
            "XMLHttpRequest",
            "WebSocket",
            "sendBeacon",
            'src="//',
        ):
            self.assertNotIn(loader, text)


if __name__ == "__main__":
    unittest.main()
