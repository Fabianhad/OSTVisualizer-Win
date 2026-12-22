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
    "playbackStatusText",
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
  { uid: "a", name: "Area A", ids: ["a1", "a2", "a3"] },
  { uid: "b", name: "Area B", ids: ["b1", "b2"] },
  { uid: "c", name: "Area C", ids: ["c1"] },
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
        const element = (id, areaUid) => ({ id, areaUid });
        const elements = [
          element("roof", "a2"), element("wall", "a1"), element("loose", ""),
          element("pad", "a1"), element("odd", "gone"),
        ];
        const entries = [{ uid: "a1", name: "One" }, { uid: "empty", name: "Empty" }, { uid: "a2", name: "Two" }];
        const build = (selected, list = elements) =>
          buildPlaybackGroups(list, entries, (item) => item.areaUid, selected, "Unassigned");
    """

    def test_groups_follow_the_list_without_empty_ones_and_unassigned_is_last(self):
        out = self.run_js(self.ELEMENTS + 'out.push(build(""));')
        self.assertEqual(
            out[0],
            [
                {"uid": "a1", "name": "One", "ids": ["wall", "pad"]},
                {"uid": "a2", "name": "Two", "ids": ["roof"]},
                {"uid": "", "name": "Unassigned", "ids": ["loose", "odd"]},
            ],
        )

    def test_there_is_no_unassigned_group_when_every_item_has_one(self):
        out = self.run_js(
            self.ELEMENTS + 'out.push(build("", elements.slice(0, 2)), build("", []));'
        )
        self.assertEqual([group["uid"] for group in out[0]], ["a1", "a2"])
        self.assertEqual(out[1], [])

    def test_a_selected_group_plays_alone(self):
        out = self.run_js(self.ELEMENTS + 'out.push(build("a2"), build("empty"));')
        self.assertEqual(out, [[{"uid": "a2", "name": "Two", "ids": ["roof"]}], []])

    def test_the_timeline_has_one_step_per_group(self):
        out = self.run_js(
            """
            const timeline = createPlaybackTimeline([
              { uid: "a", name: "A", ids: ["1", "2"] }, { uid: "b", name: "B", ids: ["3"] }]);
            out.push(timeline.count, ["1", "2", "3", "x"].map((id) => timeline.stepOf(id)));
            out.push(["a", "b", "x"].map((uid) => timeline.stepOfGroup(uid)));
            out.push([1, 2].map((step) => timeline.groupAt(step).name));
            out.push(createPlaybackTimeline([]).count);
            """
        )
        self.assertEqual(out, [2, [1, 1, 2, 0], [1, 2, 0], ["A", "B"], 0])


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
