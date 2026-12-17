"""Minimal sequences from the seeded lock hunt (tests/helpers/sql/lock_hunt.py).
Each sequence is what the hunt shrank a failing seed to when the matching
root cause was put back in memory: a commit that deleted the selection's lock
row (bug 1), and another draft's dependencies blocking an edit (bug 2). The
sweep replays a fixed range of seeds with two to four sessions.
"""

import unittest

from tests.helpers.sql.lock_hunt import client_count, lock_sequence, run_lock_sequence


class LockHuntRegressionTests(unittest.TestCase):
    def assert_clean(self, sequence, clients):
        violations, _model = run_lock_sequence(sequence, clients=clients)
        self.assertEqual(violations, [])

    def test_a_move_keeps_the_lock_row_of_the_selection(self):
        self.assert_clean(
            [(1, "select", 408915, 3), (1, "move_selected", 749494, 1)], clients=3
        )

    def test_a_selected_takeoff_does_not_refuse_its_own_condition_dialog(self):
        self.assert_clean(
            [(1, "select", 543791, 2), (1, "open_condition_dialog", 322535, 3)],
            clients=2,
        )

    def test_a_fixed_range_of_seeds_keeps_every_lock_invariant(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                self.assert_clean(lock_sequence(seed), client_count(seed))


if __name__ == "__main__":
    unittest.main()
