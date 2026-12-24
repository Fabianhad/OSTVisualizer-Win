import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest import mock

from ost_visualizer.application.services import ai_takeoff_tokens
from ost_visualizer.application.services.ai_takeoff_tokens import (
    DIGEST_MISSING,
    ProjectDataTokenReader,
)
from ost_visualizer.domain.entities.ai_changeset import ChangesetError
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.shared.texts import (
    AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
)

_TOKEN_LENGTH = 16


class FakeProjectData:
    def __init__(self):
        self.bid_ref = BidRef("C:/jobs/a.mdb", "7")
        self.pages = {
            "p1": Page(
                uid="p1",
                name="P1",
                image_path="C:/plans/a.pdf",
                scale_factor1=0.25,
                scale_factor2=12.0,
            ),
            "p2": Page(
                uid="p2",
                name="P2",
                image_path="C:/plans/b.pdf",
                scale_factor1=0.25,
                scale_factor2=12.0,
            ),
        }
        self.conditions = {"c1": Condition(uid="c1", name="Slab", thickness=8.0)}
        self.takeoffs = [
            Takeoff("t1", "c1", "p1", position=[0.0, 0.0, 10.0, 0.0, 10.0, 10.0]),
            Takeoff("t2", "c1", "p2", position=[1.0, 1.0, 2.0, 2.0]),
        ]

    def get_current_bid_ref(self):
        return self.bid_ref

    def get_page(self, uid):
        return self.pages.get(uid)

    def get_bid_conditions(self):
        return dict(self.conditions)

    def get_page_takeoffs(self, page_uid):
        return [takeoff for takeoff in self.takeoffs if takeoff.page_uid == page_uid]

    def get_all_takeoffs(self):
        return list(self.takeoffs)


class ProjectDataTokenReaderTests(unittest.TestCase):
    RESOURCES = ("condition:c1", "page:p1", "page_takeoffs:p1")

    def setUp(self):
        self.project = FakeProjectData()
        self.reader = ProjectDataTokenReader(self.project)

    def read(self):
        return self.reader("C:/jobs/a.mdb", "7", self.RESOURCES)

    def test_tokens_are_stable_while_nothing_changes(self):
        first = self.read()
        self.assertEqual(set(first), set(self.RESOURCES))
        self.assertTrue(all(len(token) == _TOKEN_LENGTH for token in first.values()))
        self.assertEqual(self.read(), first)

    def test_page_tokens_digest_the_scale_fields_as_canonical_key_sorted_json(self):
        page = self.project.pages["p1"]
        canonical = json.dumps(
            {
                "height_pts": page.height_pts,
                "image_path": page.image_path,
                "overlay_image_path": page.overlay_image_path,
                "page_index": page.page_index,
                "scale_factor1": page.scale_factor1,
                "scale_factor2": page.scale_factor2,
                "width_pts": page.width_pts,
            },
            separators=(",", ":"),
        )
        self.assertEqual(
            self.read()["page:p1"],
            hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16],
        )

    def test_each_touched_object_change_changes_only_its_token(self):
        cases = {
            "page:p1": lambda: self.project.pages.__setitem__(
                "p1", replace(self.project.pages["p1"], scale_factor1=0.125)
            ),
            "page_takeoffs:p1": lambda: self.project.takeoffs.__setitem__(
                0,
                replace(
                    self.project.takeoffs[0], position=[0.0, 0.0, 11.0, 0.0, 10.0, 10.0]
                ),
            ),
            "condition:c1": lambda: self.project.conditions.__setitem__(
                "c1", replace(self.project.conditions["c1"], thickness=10.0)
            ),
        }
        for resource, change in cases.items():
            with self.subTest(resource=resource):
                self.setUp()
                before = self.read()
                change()
                after = self.read()
                self.assertEqual(
                    {name for name in self.RESOURCES if before[name] != after[name]},
                    {resource},
                )

    def test_condition_membership_tokens_follow_which_takeoffs_use_a_condition(self):
        resources = ("condition_takeoffs:c1", "condition_takeoffs:c2")
        before = self.reader("C:/jobs/a.mdb", "7", resources)
        self.project.takeoffs[0] = replace(
            self.project.takeoffs[0], position=[5.0, 5.0, 6.0, 5.0, 6.0, 6.0]
        )
        self.assertEqual(self.reader("C:/jobs/a.mdb", "7", resources), before)
        self.project.takeoffs.append(
            Takeoff("t3", "c1", "p1", position=[0.0, 0.0, 1.0, 1.0])
        )
        after = self.reader("C:/jobs/a.mdb", "7", resources)
        self.assertNotEqual(
            after["condition_takeoffs:c1"], before["condition_takeoffs:c1"]
        )
        self.assertEqual(
            after["condition_takeoffs:c2"], before["condition_takeoffs:c2"]
        )
        self.project.takeoffs[2] = replace(self.project.takeoffs[2], condition_uid="c2")
        moved = self.reader("C:/jobs/a.mdb", "7", resources)
        self.assertEqual(
            moved["condition_takeoffs:c1"], before["condition_takeoffs:c1"]
        )
        self.assertNotEqual(
            moved["condition_takeoffs:c2"], before["condition_takeoffs:c2"]
        )

    def test_unrelated_objects_do_not_change_tokens(self):
        before = self.read()
        self.project.pages["p2"] = replace(self.project.pages["p2"], scale_factor1=1.0)
        self.project.takeoffs[1] = replace(
            self.project.takeoffs[1], position=[9.0, 9.0]
        )
        self.project.conditions["c2"] = Condition(uid="c2", name="Other")
        self.assertEqual(self.read(), before)

    def test_no_open_bid_or_another_database_or_another_bid_reads_every_resource_closed(
        self,
    ):
        wanted = set(self.RESOURCES)
        self.project.bid_ref = None
        self.assertEqual(self.read(), dict.fromkeys(wanted, "closed"))
        self.project.bid_ref = BidRef("C:/jobs/other.mdb", "7")
        self.assertEqual(self.read(), dict.fromkeys(wanted, "closed"))
        self.project.bid_ref = BidRef("C:/jobs/a.mdb", "8")
        self.assertEqual(self.read(), dict.fromkeys(wanted, "closed"))
        self.project.bid_ref = BidRef("C:/jobs/a.mdb", "7")
        self.assertNotIn("closed", set(self.read().values()))

    def test_another_open_bid_or_missing_objects_never_match(self):
        before = self.read()
        self.project.bid_ref = BidRef("C:/jobs/a.mdb", "8")
        self.assertEqual(set(self.read().values()), {"closed"})
        self.project.bid_ref = BidRef("C:/jobs/a.mdb", "7")
        del self.project.pages["p1"]
        del self.project.conditions["c1"]
        tokens = self.read()
        self.assertEqual(
            (tokens["page:p1"], tokens["condition:c1"]), ("missing", "missing")
        )
        self.assertNotEqual(tokens, before)
        self.assertEqual(
            self.reader("C:/jobs/a.mdb", "7", ("bogus:1",)), {"bogus:1": "unknown"}
        )

    def test_takeoff_tokens_follow_one_takeoff(self):
        before = self.reader("C:/jobs/a.mdb", "7", ("takeoff:t1", "takeoff:t2"))
        self.project.takeoffs[1] = replace(
            self.project.takeoffs[1], position=[3.0, 3.0]
        )
        after = self.reader(
            "C:/jobs/a.mdb", "7", ("takeoff:t1", "takeoff:t2", "takeoff:t9")
        )
        self.assertEqual(after["takeoff:t1"], before["takeoff:t1"])
        self.assertNotEqual(after["takeoff:t2"], before["takeoff:t2"])
        self.assertEqual(after["takeoff:t9"], "missing")

    def test_page_takeoff_token_ignores_list_order_but_follows_each_field_of_each_takeoff(
        self,
    ):
        extra = Takeoff("t3", "c2", "p1", position=[2.0, 2.0, 3.0, 3.0])
        self.project.takeoffs.append(extra)
        resource = ("page_takeoffs:p1",)
        before = self.reader("C:/jobs/a.mdb", "7", resource)
        self.project.takeoffs[0], self.project.takeoffs[2] = (
            self.project.takeoffs[2],
            self.project.takeoffs[0],
        )
        self.assertEqual(self.reader("C:/jobs/a.mdb", "7", resource), before)
        index = self.project.takeoffs.index(extra)
        for label, change in (
            ("uid", {"uid": "t4"}),
            ("condition_uid", {"condition_uid": "c3"}),
            ("position", {"position": [2.0, 2.0, 3.0, 4.0]}),
        ):
            with self.subTest(field=label):
                self.project.takeoffs[index] = replace(extra, **change)
                self.assertNotEqual(self.reader("C:/jobs/a.mdb", "7", resource), before)
        self.project.takeoffs[index] = extra
        self.assertEqual(self.reader("C:/jobs/a.mdb", "7", resource), before)

    def test_page_takeoff_token_is_the_canonical_digest_of_the_sorted_triples(self):
        canonical = '[["t1","c1",[0.0,0.0,10.0,0.0,10.0,10.0]],["t3","c2",[2.0,2.0]]]'
        self.project.takeoffs.insert(0, Takeoff("t3", "c2", "p1", position=[2.0, 2.0]))
        self.assertEqual(
            self.reader("C:/jobs/a.mdb", "7", ("page_takeoffs:p1",)),
            {
                "page_takeoffs:p1": hashlib.sha256(
                    canonical.encode("utf-8")
                ).hexdigest()[:16]
            },
        )

    def test_membership_and_takeoff_tokens_ignore_takeoff_list_order(self):
        self.project.takeoffs.append(Takeoff("t3", "c1", "p2", position=[4.0, 4.0]))
        resources = ("condition_takeoffs:c1", "takeoff:t1", "takeoff:t3")
        before = self.reader("C:/jobs/a.mdb", "7", resources)
        self.project.takeoffs.reverse()
        self.assertEqual(self.reader("C:/jobs/a.mdb", "7", resources), before)
        canonical = '["t1","t2","t3"]'
        self.assertEqual(
            before["condition_takeoffs:c1"],
            hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16],
        )

    def test_characterisation_non_string_ids_and_paths_are_compared_and_digested_as_text(
        self,
    ):
        """Pins the defensive str() coercion and the json default=str fallback."""
        self.project.bid_ref = BidRef("C:/jobs/a.mdb", 7)
        self.project.takeoffs.append(Takeoff(9, 5, "p3", position=[1.0, 2.0]))
        self.project.pages["p3"] = Page(uid="p3", name="P3")
        resources = ("takeoff:9", "condition_takeoffs:5", "page_takeoffs:p3")
        tokens = self.reader("C:/jobs/a.mdb", "7", resources)
        self.assertNotIn("closed", set(tokens.values()))
        self.assertNotEqual(tokens["takeoff:9"], "missing")
        self.assertEqual(
            tokens["condition_takeoffs:5"],
            hashlib.sha256(b'["9"]').hexdigest()[:16],
        )
        self.assertEqual(
            tokens["page_takeoffs:p3"],
            hashlib.sha256(b'[["9","5",[1.0,2.0]]]').hexdigest()[:16],
        )
        self.assertEqual(
            self.reader(PurePosixPath("C:/jobs/a.mdb"), 7, ("page:p1",)),
            {"page:p1": self.reader("C:/jobs/a.mdb", "7", ("page:p1",))["page:p1"]},
        )
        self.project.bid_ref = BidRef(PurePosixPath("C:/jobs/a.mdb"), 7)
        path_token = self.reader("C:/jobs/a.mdb", "7", ("page:p1",))
        self.project.bid_ref = BidRef("C:/jobs/a.mdb", 7)
        self.assertEqual(path_token, self.reader("C:/jobs/a.mdb", "7", ("page:p1",)))
        self.assertNotEqual(path_token["page:p1"], "closed")
        self.project.pages["p1"] = replace(
            self.project.pages["p1"], image_path=PurePosixPath("/plans/a.pdf")
        )
        as_text = replace(self.project.pages["p1"], image_path="/plans/a.pdf")
        self.project.pages["p4"] = as_text
        self.assertEqual(
            self.reader("C:/jobs/a.mdb", "7", ("page:p1",))["page:p1"],
            self.reader("C:/jobs/a.mdb", "7", ("page:p4",))["page:p4"],
        )

    def test_a_generator_of_resources_is_read_once(self):
        tokens = self.reader(
            "C:/jobs/a.mdb", "7", (name for name in ("page:p1", "condition:c1"))
        )
        self.assertEqual(set(tokens), {"page:p1", "condition:c1"})
        self.project.bid_ref = None
        self.assertEqual(
            self.reader("C:/jobs/a.mdb", "7", (name for name in ("page:p1",))),
            {"page:p1": "closed"},
        )

    def test_a_colon_inside_an_id_belongs_to_the_id_not_to_the_kind(self):
        project = self.project
        project.pages["a:b"] = replace(project.pages["p1"], uid="a:b")
        project.conditions["c:1"] = replace(project.conditions["c1"], uid="c:1")
        project.takeoffs.append(
            Takeoff("t:1", "c:1", "a:b", position=[1.0, 1.0, 2.0, 2.0])
        )
        resources = (
            "page:a:b",
            "page_takeoffs:a:b",
            "takeoff:t:1",
            "condition:c:1",
            "condition_takeoffs:c:1",
        )
        tokens = self.reader("C:/jobs/a.mdb", "7", resources)
        for name, token in tokens.items():
            with self.subTest(resource=name):
                self.assertNotIn(token, ("unknown", "missing", "closed"))
                self.assertEqual(len(token), 16)
        plain = self.reader("C:/jobs/a.mdb", "7", ("page:p1", "condition:c1"))
        self.assertEqual(tokens["page:a:b"], plain["page:p1"])
        self.assertEqual(
            tokens["condition:c:1"],
            hashlib.sha256(
                json.dumps(
                    asdict(replace(project.conditions["c1"], uid="c:1")),
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()[:16],
        )
        self.assertEqual(
            tokens["condition_takeoffs:c:1"],
            hashlib.sha256(b'["t:1"]').hexdigest()[:16],
        )
        project.pages["a:b"] = replace(project.pages["a:b"], scale_factor1=0.125)
        project.takeoffs[2] = replace(project.takeoffs[2], position=[7.0, 7.0])
        project.conditions["c:1"] = replace(project.conditions["c:1"], thickness=9.0)
        changed = self.reader("C:/jobs/a.mdb", "7", resources)
        for name in resources:
            if name != "condition_takeoffs:c:1":
                with self.subTest(changed=name):
                    self.assertNotEqual(changed[name], tokens[name])
        self.assertEqual(
            changed["condition_takeoffs:c:1"], tokens["condition_takeoffs:c:1"]
        )

    def test_a_path_with_unpaired_surrogates_or_non_ascii_text_still_gets_a_token(self):
        for image_path in ("C:/plans/caf\u00e9.pdf", "C:/plans/\udc80.pdf"):
            with self.subTest(image_path=image_path):
                self.project.pages["p1"] = replace(
                    self.project.pages["p1"], image_path=image_path
                )
                token = self.reader("C:/jobs/a.mdb", "7", ("page:p1",))["page:p1"]
                self.assertRegex(token, r"\A[0-9a-f]{16}\Z")
                self.assertEqual(
                    token, self.reader("C:/jobs/a.mdb", "7", ("page:p1",))["page:p1"]
                )


class DrawingFileTokenTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.drawing = Path(directory.name) / "a.pdf"
        self.drawing.write_bytes(b"%PDF-1.4")
        self.project = FakeProjectData()
        self.project.pages["p1"] = replace(
            self.project.pages["p1"], image_path=str(self.drawing)
        )
        self.reader = ProjectDataTokenReader(self.project)

    def token(self, uid="p1"):
        resource = f"page_drawing:{uid}"
        return self.reader("C:/jobs/a.mdb", "7", (resource,))[resource]

    def test_a_changed_drawing_file_changes_only_the_drawing_token(self):
        resources = ("page:p1", "page_drawing:p1")
        before = self.reader("C:/jobs/a.mdb", "7", resources)
        self.assertEqual(self.reader("C:/jobs/a.mdb", "7", resources), before)
        self.assertRegex(before["page_drawing:p1"], "^[0-9a-f]{16}$")
        stat = self.drawing.stat()
        changes = {
            "time": lambda: os.utime(
                self.drawing, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000)
            ),
            "size": lambda: (
                self.drawing.write_bytes(b"%PDF-1.4 more"),
                os.utime(self.drawing, ns=(stat.st_atime_ns, stat.st_mtime_ns)),
            ),
        }
        for name, change in changes.items():
            with self.subTest(name):
                change()
                after = self.reader("C:/jobs/a.mdb", "7", resources)
                self.assertEqual(after["page:p1"], before["page:p1"])
                self.assertNotEqual(after["page_drawing:p1"], before["page_drawing:p1"])

    def test_a_drawing_path_has_the_same_token_as_its_page_without_the_project(self):
        expected = self.token()
        look = ProjectDataTokenReader(None).look_at_drawing
        first = look(str(self.drawing))
        self.assertEqual(first(), expected)
        self.assertEqual(look("")(), "no_file")
        self.drawing.write_bytes(b"%PDF-1.4 another drawing")
        self.assertRegex(look(str(self.drawing))(), "^[0-9a-f]{16}$")
        self.assertNotEqual(look(str(self.drawing))(), expected)
        self.assertEqual(first(), expected)
        self.drawing.unlink()
        self.assertEqual(look(str(self.drawing))(), DIGEST_MISSING)

    def test_a_drawing_that_cannot_be_read_is_missing(self):
        self.assertEqual(self.token("nope"), DIGEST_MISSING)
        with mock.patch.object(
            ai_takeoff_tokens.os, "stat", side_effect=OSError(22, "gone", "x", 64)
        ):
            self.assertEqual(self.token(), DIGEST_MISSING)
        self.drawing.unlink()
        self.assertEqual(self.token(), DIGEST_MISSING)

    def test_a_page_without_a_drawing_has_nothing_to_look_up(self):
        for image_path in (None, ""):
            with self.subTest(image_path=image_path):
                self.project.pages["p1"] = replace(
                    self.project.pages["p1"], image_path=image_path
                )
                self.assertEqual(self.token(), "no_file")

    def test_pages_of_one_file_share_its_token(self):
        self.project.pages["p2"] = replace(self.project.pages["p1"], page_index=1)
        resources = ("page_drawing:p1", "page_drawing:p2")
        before = self.reader("C:/jobs/a.mdb", "7", resources)
        self.assertEqual(before["page_drawing:p1"], before["page_drawing:p2"])
        self.drawing.write_bytes(b"%PDF-1.4 another drawing")
        after = self.reader("C:/jobs/a.mdb", "7", resources)
        for resource in resources:
            self.assertNotEqual(after[resource], before[resource])

    def test_an_unreadable_drawing_stays_silent_and_does_not_hide_the_next_one(self):
        self.project.pages["p2"] = replace(
            self.project.pages["p2"], image_path=str(self.drawing)
        )
        self.project.pages["p1"] = replace(
            self.project.pages["p1"], image_path=str(self.drawing.with_name("gone.pdf"))
        )
        resources = ("page_drawing:gone", "page_drawing:p1", "page_drawing:p2")
        with (
            mock.patch.object(threading, "excepthook") as raised,
            self.assertNoLogs(ai_takeoff_tokens.__name__, "INFO"),
        ):
            tokens = self.reader("C:/jobs/a.mdb", "7", resources)
        raised.assert_not_called()
        self.assertEqual(tokens["page_drawing:gone"], DIGEST_MISSING)
        self.assertEqual(tokens["page_drawing:p1"], DIGEST_MISSING)
        self.assertRegex(tokens["page_drawing:p2"], "^[0-9a-f]{16}$")

    def test_a_share_that_does_not_answer_is_missing_and_not_waited_for(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def hang(_path):
            release.wait(20.0)
            raise OSError(22, "gone")

        resources = ("page_drawing:p1", "page_drawing:p2")
        started = time.monotonic()
        with (
            mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.05),
            mock.patch.object(ai_takeoff_tokens.os, "stat", hang),
        ):
            tokens = self.reader("C:/jobs/a.mdb", "7", resources)
            lookups = self.lookups()
        self.assertEqual([lookup.daemon for lookup in lookups], [True, True])
        release.set()
        self.join(lookups)
        self.assertLess(time.monotonic() - started, 10.0)
        self.assertEqual(tokens, dict.fromkeys(resources, DIGEST_MISSING))

    @staticmethod
    def lookups():
        return [
            thread
            for thread in threading.enumerate()
            if thread.name == "ai-drawing-lookup"
        ]

    def join(self, lookups):
        for lookup in lookups:
            lookup.join(10.0)
        self.assertFalse(any(lookup.is_alive() for lookup in lookups))

    def hanging_stat(self, *hung):
        release = threading.Event()
        self.addCleanup(lambda: self.join(self.lookups()))
        self.addCleanup(release.set)
        asked = []
        real = os.stat

        def stat(path):
            asked.append(path)
            if path in hung:
                release.wait(20.0)
            return real(path)

        patched = mock.patch.object(ai_takeoff_tokens, "os", SimpleNamespace(stat=stat))
        patched.start()
        self.addCleanup(patched.stop)
        return release, asked

    def test_a_drawing_that_does_not_answer_is_asked_for_only_once_at_a_time(self):
        expected = self.token()
        release, asked = self.hanging_stat(str(self.drawing))
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.02):
            tokens = [self.token() for _request in range(6)]
            lookups = self.lookups()
        self.assertEqual(tokens, [DIGEST_MISSING] * 6)
        self.assertEqual(asked, [str(self.drawing)])
        self.assertEqual(len(lookups), 1)
        release.set()
        self.join(lookups)
        self.assertEqual(asked, [str(self.drawing)] * 2)
        self.assertEqual(self.token(), expected)
        self.assertEqual(asked, [str(self.drawing)] * 3)

    def asking(self, answers):
        thread = threading.Thread(
            target=lambda: answers.append(self.token()), daemon=True
        )
        thread.start()
        return thread

    def late_stat(self):
        release = threading.Event()
        self.addCleanup(lambda: self.join(self.lookups()))
        self.addCleanup(release.set)
        asked = []
        real = os.stat

        def stat(path):
            asked.append(path)
            answer = real(path)
            if asked == [path]:
                release.wait(20.0)
            return answer

        patched = mock.patch.object(ai_takeoff_tokens, "os", SimpleNamespace(stat=stat))
        patched.start()
        self.addCleanup(patched.stop)
        return release, asked

    def waiting_threads(self):
        waiting = set()
        real = threading.Event.wait

        def wait(event, timeout=None):
            waiting.add(threading.current_thread())
            return real(event, timeout)

        patched = mock.patch.object(threading.Event, "wait", wait)
        patched.start()
        self.addCleanup(patched.stop)
        return waiting

    def wait_for(self, condition):
        deadline = time.monotonic() + 10.0
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertTrue(condition())

    def test_requests_that_join_a_running_lookup_share_the_next_one(self):
        old = self.token()
        release, asked = self.late_stat()
        waiting = self.waiting_threads()
        first, joined = [], []
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 30.0):
            threads = [self.asking(first)]
            self.wait_for(lambda: asked)
            self.drawing.write_bytes(b"%PDF-1.4 replaced")
            joining = [self.asking(joined) for _request in range(3)]
            self.wait_for(lambda: waiting.issuperset(joining))
            self.assertEqual(len(self.lookups()), 1)
            self.assertEqual(asked, [str(self.drawing)])
            release.set()
            self.join(threads + joining)
        self.assertEqual(first, [old])
        new = self.token()
        self.assertNotEqual(new, old)
        self.assertEqual(joined, [new] * 3)
        self.assertEqual(asked, [str(self.drawing)] * 3)

    def test_an_answer_from_before_a_replacement_is_not_used_after_a_refusal(self):
        old = self.token()
        release, _asked = self.late_stat()
        waiting = self.waiting_threads()
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.05):
            self.assertEqual(self.token(), DIGEST_MISSING)
        self.drawing.write_bytes(b"%PDF-1.4 replaced")
        answers = []
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 30.0):
            request = self.asking(answers)
            self.wait_for(lambda: request in waiting)
            release.set()
            self.join([request])
        self.assertNotEqual(answers, [old])
        self.assertEqual(answers, [self.token()])

    def test_a_request_that_joins_keeps_its_own_time_limit(self):
        self.hanging_stat(str(self.drawing))
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.05):
            self.assertEqual(self.token(), DIGEST_MISSING)
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.3):
            started = time.monotonic()
            self.assertEqual(self.token(), DIGEST_MISSING)
        self.assertGreater(time.monotonic() - started, 0.25)
        self.assertLess(time.monotonic() - started, 5.0)

    def test_a_joined_drawing_is_asked_again_while_another_one_still_hangs(self):
        expected = self.token()
        self.project.pages["p2"] = replace(self.project.pages["p2"], image_path="hung")
        resources = ("page_drawing:p2", "page_drawing:p1")
        release_first, _asked = self.late_stat()
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.05):
            self.assertEqual(self.token(), DIGEST_MISSING)
        self.hanging_stat("hung")
        waiting = self.waiting_threads()
        answers = []
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 1.5):
            request = threading.Thread(
                target=lambda: answers.append(
                    self.reader("C:/jobs/a.mdb", "7", resources)
                ),
                daemon=True,
            )
            request.start()
            self.wait_for(lambda: request in waiting)
            release_first.set()
            self.join([request])
        self.assertEqual(
            answers,
            [{"page_drawing:p2": DIGEST_MISSING, "page_drawing:p1": expected}],
        )

    def test_a_lookup_that_breaks_is_missing_and_the_next_one_works(self):
        expected = self.token()
        failing = SimpleNamespace(
            stat=mock.Mock(side_effect=RuntimeError("secret path"))
        )
        with (
            mock.patch.object(threading, "excepthook") as raised,
            mock.patch.object(ai_takeoff_tokens, "os", failing),
            self.assertLogs(ai_takeoff_tokens.__name__, "WARNING") as logs,
        ):
            self.assertEqual(self.token(), DIGEST_MISSING)
        raised.assert_not_called()
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("secret", logs.output[0])
        self.assertEqual(self.token(), expected)

    def test_a_drawing_that_does_not_answer_does_not_hide_another_one(self):
        expected = self.token()
        self.project.pages["p2"] = replace(self.project.pages["p2"], image_path="hung")
        self.hanging_stat("hung")
        resources = ("page_drawing:p2", "page_drawing:p1")
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.5):
            tokens = self.reader("C:/jobs/a.mdb", "7", resources)
        self.assertEqual(
            tokens, {"page_drawing:p2": DIGEST_MISSING, "page_drawing:p1": expected}
        )

    def test_several_drawings_that_do_not_answer_share_one_time_limit(self):
        paths = [f"hung{index}" for index in range(8)]
        for path in paths:
            self.project.pages[path] = replace(
                self.project.pages["p1"], image_path=path
            )
        self.hanging_stat(*paths)
        started = time.monotonic()
        with mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.5):
            self.reader(
                "C:/jobs/a.mdb", "7", [f"page_drawing:{path}" for path in paths]
            )
        self.assertLess(time.monotonic() - started, 2.0)

    def test_a_lookup_that_cannot_start_is_missing_and_the_next_one_works(self):
        expected = self.token()
        started = time.monotonic()
        with (
            mock.patch.object(
                threading.Thread, "start", side_effect=RuntimeError("secret path")
            ),
            self.assertLogs(ai_takeoff_tokens.__name__, "WARNING") as logs,
        ):
            self.assertEqual(self.token(), DIGEST_MISSING)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("secret", logs.output[0])
        self.assertNotIn(str(self.drawing), logs.output[0])
        self.assertEqual(self.token(), expected)

    def test_a_planned_lookup_no_longer_reads_the_project(self):
        self.project.pages["p2"] = replace(self.project.pages["p2"], image_path="")
        resources = tuple(f"page_drawing:{uid}" for uid in ("p1", "p2", "gone"))
        expected = self.reader("C:/jobs/a.mdb", "7", resources)
        _release, asked = self.hanging_stat()
        look_up = self.reader.plan_drawings("C:/jobs/a.mdb", "7", iter(resources))
        self.assertEqual(asked, [])
        self.reader._project_data = None
        self.assertEqual(look_up(), expected)
        self.assertEqual(asked, [str(self.drawing)])
        self.assertEqual(
            list(expected.values())[1:],
            ["no_file", DIGEST_MISSING],
        )

    def test_a_plan_for_a_bid_that_is_not_open_reads_no_file(self):
        _release, asked = self.hanging_stat()
        for name, bid_ref in (
            ("none", None),
            ("database", BidRef("C:/jobs/b.mdb", "7")),
            ("bid", BidRef("C:/jobs/a.mdb", "8")),
        ):
            with self.subTest(name):
                self.project.bid_ref = bid_ref
                look_up = self.reader.plan_drawings(
                    "C:/jobs/a.mdb", "7", iter(("page_drawing:p1",))
                )
                self.assertEqual(look_up(), {"page_drawing:p1": "closed"})
        self.assertEqual(asked, [])

    def test_a_project_that_cannot_be_read_refuses_with_the_unreadable_message(self):
        failure = RuntimeError("secret path")
        failure.__cause__ = OSError("secret cause")
        for name, reader in (
            ("get_current_bid_ref", "_is_open"),
            ("get_page", "_page_token"),
        ):
            with (
                self.subTest(name),
                mock.patch.object(self.project, name, side_effect=failure),
                self.assertLogs(ai_takeoff_tokens.__name__, "ERROR") as logs,
                self.assertRaises(ChangesetError) as raised,
            ):
                self.reader.read_or_refuse("C:/jobs/a.mdb", "7", ("page:p1",))
            self.assertEqual(raised.exception.code, "drawing_unreadable")
            self.assertEqual(
                raised.exception.message,
                AI_CHANGESET_STORE_MESSAGE_THE_DRAWING_FILE_OF_THIS_PROPOSAL,
            )
            (logged,) = logs.output
            for expected in ("RuntimeError", "ai_takeoff_tokens.py", f"in {reader}"):
                self.assertIn(expected, logged)
            for private in ("secret", "C:/jobs"):
                self.assertNotIn(private, logged)
            with (
                mock.patch.object(self.project, name, side_effect=failure),
                self.assertRaises(RuntimeError),
            ):
                self.reader("C:/jobs/a.mdb", "7", ("page:p1",))

    def test_a_readable_project_gives_the_same_tokens_either_way(self):
        resources = ("page:p1", "page_drawing:p1", "condition:c1")
        self.assertEqual(
            self.reader.read_or_refuse("C:/jobs/a.mdb", "7", resources),
            self.reader("C:/jobs/a.mdb", "7", resources),
        )

    def test_no_drawing_is_looked_up_without_a_drawing_resource(self):
        with mock.patch.object(ai_takeoff_tokens.threading, "Thread") as looked_up:
            self.reader("C:/jobs/a.mdb", "7", ("page:p1", "page_takeoffs:p1"))
        looked_up.assert_not_called()


if __name__ == "__main__":
    unittest.main()
