import unittest

from ost_visualizer.presentation.components.project_filter import (
    BidFilterFields,
    ProjectFilter,
    distinct_choices,
)


def _fields(name="Hospital", job_no="J-100", estimator="Ann", status="Bidding"):
    return BidFilterFields(
        name=name, job_no=job_no, estimator=estimator, status=status, project_name=""
    )


class ProjectFilterTests(unittest.TestCase):
    def test_an_empty_filter_is_inactive_and_matches_everything(self):
        self.assertFalse(ProjectFilter().is_active())
        self.assertTrue(ProjectFilter().matches(_fields(estimator="", status="")))

    def test_text_filters_match_case_insensitive_parts_and_combine_with_and(self):
        self.assertTrue(ProjectFilter(name="hosp").matches(_fields()))
        self.assertTrue(ProjectFilter(name="PITAL").matches(_fields()))
        self.assertTrue(ProjectFilter(job_no="j-1").matches(_fields()))
        self.assertFalse(ProjectFilter(name="school").matches(_fields()))
        self.assertTrue(ProjectFilter(name="hosp", job_no="100").matches(_fields()))
        self.assertFalse(ProjectFilter(name="hosp", job_no="200").matches(_fields()))

    def test_combos_match_the_exact_value_and_combine_with_the_text(self):
        bid = _fields()
        self.assertTrue(ProjectFilter(estimator="Ann", status="Bidding").matches(bid))
        self.assertFalse(ProjectFilter(estimator="Bob").matches(bid))
        self.assertFalse(ProjectFilter(status="Won").matches(bid))
        self.assertFalse(ProjectFilter(name="hosp", estimator="Bob").matches(bid))

    def test_surrounding_spaces_in_the_filter_are_ignored(self):
        self.assertTrue(ProjectFilter(name="  hosp  ").matches(_fields()))
        self.assertFalse(ProjectFilter(name="   ").is_active())

    def test_regex_and_special_characters_are_plain_text(self):
        bid = _fields(name="Lot 4 (a+b) [phase] .*", job_no="25-051\\x")
        self.assertTrue(ProjectFilter(name="(a+b)").matches(bid))
        self.assertTrue(ProjectFilter(name="[phase] .*").matches(bid))
        self.assertTrue(ProjectFilter(job_no="51\\x").matches(bid))
        self.assertFalse(ProjectFilter(name=".*z").matches(bid))

    def test_unicode_matches_without_case(self):
        bid = _fields(name="École Straße Ⅳ")
        self.assertTrue(ProjectFilter(name="école").matches(bid))
        self.assertTrue(ProjectFilter(name="STRASSE").matches(bid))

    def test_the_project_folder_name_also_matches_the_name_filter(self):
        bid = BidFilterFields(
            name="Bid 1", job_no="", estimator="", status="", project_name="Marriott"
        )
        self.assertTrue(ProjectFilter(name="marri").matches(bid))

    def test_a_bid_without_estimator_or_status_matches_only_the_all_entries(self):
        bid = _fields(estimator="", status="")
        self.assertTrue(ProjectFilter(name="hosp").matches(bid))
        self.assertFalse(ProjectFilter(estimator="Ann").matches(bid))


class DistinctChoicesTests(unittest.TestCase):
    def test_choices_are_distinct_trimmed_non_empty_and_sorted_without_case(self):
        self.assertEqual(
            distinct_choices(["bob", "Ann", " Ann ", "", "  ", "carl", "Bob"]),
            ["Ann", "Bob", "bob", "carl"],
        )


if __name__ == "__main__":
    unittest.main()
