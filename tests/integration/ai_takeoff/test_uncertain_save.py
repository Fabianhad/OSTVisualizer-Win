import time
import unittest

from tests.integration.ai_takeoff import test_m1b_golden_end_to_end as golden
from tests.integration.persistence import test_driver_refusals as refusals


class AiUncertainSaveTests(unittest.TestCase):
    """The commit of an AI change fails after the file has stored it."""

    base = golden.M1bGoldenEndToEndTests
    setUp, seed, window, call = base.setUp, base.seed, base.window, base.call
    token_path = base.token_path
    _find_fixture_region = base._find_fixture_region
    _propose_fixture_element = base._propose_fixture_element
    _approve_fixture_changeset = base._approve_fixture_changeset
    failing_commit = refusals.UncertainSaveTests.failing_commit
    told_in = refusals.DriverRefusalTests.told_in

    def wait_for_the_commit(self):
        deadline = time.monotonic() + 15
        while not self.commits and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertEqual(self.commits, 1)

    def propose(self, page_uid):
        self.call("list_sheets")
        region = self._find_fixture_region(golden.F1, page_uid)
        return self._propose_fixture_element(golden.F1, page_uid, region)

    def test_an_accepted_change_is_told_in_the_review_window_and_shown(self):
        if self.skip_body:
            return
        self.commits, told = 0, []
        bid_uid, page_uid = self.seed(golden.F1)
        before = golden.dump_tables(self.db_path)
        with self.window(bid_uid) as (win, _controller), self.told_in(told):
            proposed = self.propose(page_uid)
            with self.failing_commit(stored=True):
                self._approve_fixture_changeset(win, golden.F1, proposed, before)
                self.wait_for_the_commit()
            self.assertNotEqual(golden.dump_tables(self.db_path), before)
            self.assertIn(
                "It is not certain",
                win._ai_approval.last_error(proposed["data"]["changeset_id"]),
            )
            self.assertEqual(told, [])
            self.assertEqual(len(win._project_data_service.get_all_takeoffs()), 1)

    def test_an_undone_change_is_told_once_and_shown(self):
        if self.skip_body:
            return
        told = []
        bid_uid, page_uid = self.seed(golden.F1)
        before = golden.dump_tables(self.db_path)
        with self.window(bid_uid) as (win, _controller), self.told_in(told):
            self._approve_fixture_changeset(
                win, golden.F1, self.propose(page_uid), before
            )
            self.app.processEvents()
            data = win._project_data_service
            self.assertEqual(len(data.get_all_takeoffs()), 1)
            self.commits = 0
            with self.failing_commit(stored=True):
                win._undo_service.undo()
                self.wait_for_the_commit()
            self.assertEqual(len(told), 1, told)
            self.assertIn("It is not certain", told[0])
            self.assertEqual(data.get_all_takeoffs(), [])
            self.assertIs(win._undo_service.can_undo(), False)


if __name__ == "__main__":
    unittest.main()
