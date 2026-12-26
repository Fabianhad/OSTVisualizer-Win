"""The hunt is only worth its result when each of its checks can fail."""

import unittest
from unittest.mock import patch

from tests.helpers.sql import lock_hunt
from tests.helpers.sql.lock_hunt import (
    LOCK_OPERATIONS,
    lock_sequence,
    perform_lock_action,
    refusal_violations,
    release_violations,
    run_lock_sequence,
    step_violations,
)
from tests.helpers.sql.two_session_model import TwoSessionModel, entity


class LockHuntCheckTests(unittest.TestCase):
    def setUp(self):
        self.model = TwoSessionModel()
        self.addCleanup(self.model.close)
        self.model.seed_bid()
        self.alice = self.model.add_client("A")
        self.bob = self.model.add_client("B")
        for client in (self.alice, self.bob):
            self.model.open(client)
        self.assertTrue(self.model.settle())
        self.takeoff = ("takeoff", self.alice.local_uids("takeoff")[0])
        self.locks = self.model.database.server.locks

    def act(self, client, name, choice=0):
        perform_lock_action(self.model, client, name, choice)
        self.assertTrue(self.model.settle())

    def test_a_held_lease_without_its_lock_row_is_reported(self):
        self.act(self.alice, "select")
        self.assertIn(self.takeoff, self.alice.leases)
        self.assertEqual(step_violations(self.model), [])
        row = self.locks[self.takeoff]
        other = self.bob.runtime().session.session_id
        for change in ({"token": "other"}, {"owner": other}, {"expires": 0}):
            with self.subTest(change=change):
                self.locks[self.takeoff] = {**row, **change}
                self.assertIn(
                    f"A holds {self.takeoff} without its lock",
                    "".join(step_violations(self.model)),
                )
        self.locks[self.takeoff] = row

    def test_a_lease_that_ended_without_notice_is_reported(self):
        self.act(self.alice, "select")
        self.act(self.alice, "open_condition_dialog")
        with patch.object(self.alice.drafts, "get", return_value=None):
            found = "\n".join(step_violations(self.model))
        self.assertEqual(found.count("its lease ended without notice"), 2)

    def test_one_item_held_by_two_clients_is_reported(self):
        self.act(self.alice, "select")
        handle = self.alice.leases[self.takeoff]
        with patch.object(lock_hunt, "_held_handles", return_value=(handle,)):
            found = step_violations(self.model)
        self.assertIn(f"WRONG-STATE {self.takeoff} held by ['A', 'B'] at once", found)

    def test_a_refusal_must_be_a_known_sentence_and_justified(self):
        self.alice.refusals.append("This item is being edited by bob on PC-2.")
        self.assertEqual(refusal_violations(self.model), [])
        self.alice.refusals.append("KeyError: 'x'")
        self.alice.unjustified_refusals.append([self.takeoff])
        found = refusal_violations(self.model)
        self.assertEqual(
            [item.split()[0] for item in found], ["COSMETIC", "WRONG-STATE"]
        )

    def test_an_item_that_stays_locked_after_every_edit_closed_is_reported(self):
        clients = (self.alice, self.bob)
        self.assertEqual(release_violations(self.model, clients), [])
        server = self.model.database.server
        server.start("ghost")
        server.acquire("ghost", (entity(*self.takeoff),))
        self.locks[self.takeoff]["expires"] = float("inf")
        found = release_violations(self.model, clients)
        self.assertEqual([item[:7] for item in found], ["STUCK A", "STUCK B"])

    def test_the_actions_hold_edit_and_release_what_they_name(self):
        self.act(self.alice, "select_pair")
        self.assertEqual(len(self.alice.leases), 2)
        self.act(self.alice, "move_selected", 41)
        moved = [
            row["x"]
            for key, row in self.model.database.snapshot().items()
            if key in self.alice.leases
        ]
        self.assertEqual(moved, [41, 41])
        self.act(self.alice, "undo_selected", 7)
        self.assertEqual(self.model.database.rows[self.takeoff]["x"], 7)
        self.act(self.bob, "open_condition_dialog")
        self.act(self.bob, "save_condition_dialog", 3)
        names = [
            self.model.database.rows[("condition", uid)]["name"]
            for uid in self.model.database.live("condition")
        ]
        self.assertIn("C-3", names)
        self.act(self.bob, "close_condition_dialog")
        self.assertEqual(self.bob.dialogs, {})

    def test_a_replay_returns_what_each_check_found(self):
        quiet = [(0, "wait", 0, 0)]
        self.assertEqual(run_lock_sequence(quiet)[0], [])
        for name in (
            "step_violations",
            "release_violations",
            "convergence_violations",
            "residue_violations",
            "refusal_violations",
            "terminal_violations",
        ):
            with (
                self.subTest(check=name),
                patch.object(lock_hunt, name, return_value=["found"]),
            ):
                violations = run_lock_sequence(quiet)[0]
                self.assertIn("found", violations)
                if name == "step_violations":
                    self.assertIn("step 0 (wait): found", violations)

    def test_a_seed_repeats_its_sequence_and_the_range_uses_every_action(self):
        self.assertEqual(lock_sequence(3), lock_sequence(3))
        used = {step[1] for seed in range(12) for step in lock_sequence(seed)}
        self.assertEqual(used, {name for name, _weight in LOCK_OPERATIONS})


if __name__ == "__main__":
    unittest.main()
