import unittest

from tests.helpers.msi_authoring import evaluate, format_text, parse_source, press

SOURCE = """<?xml version='1.0' encoding='utf-8'?>
<Wix xmlns="http://wixtoolset.org/schemas/v4/wxs">
  <Package>
    <UI>
      <Publish Dialog="A" Control="Next" Order="2" Property="X" Value="[Y]\\tail" Condition="Z = &quot;on&quot;" />
      <Publish Dialog="A" Control="Next" Order="1" Property="Z" Value="on" Condition="NOT Privileged" />
      <Publish Dialog="A" Control="Next" Order="3" Event="NewDialog" Value="B" Condition="X" />
      <Publish Dialog="A" Control="Next" Order="4" Event="NewDialog" Value="C" Condition="NOT X" />
      <Publish Dialog="A" Control="Back" Property="X" Value="{}" />
      <Publish Dialog="A" Control="Unset" Property="X" Value="[Missing]" />
      <Publish Dialog="A" Control="Twice" Event="NewDialog" Value="B" />
      <Publish Dialog="A" Control="Twice" Event="NewDialog" Value="C" />
    </UI>
  </Package>
</Wix>
"""


class EvaluateTests(unittest.TestCase):
    def test_properties_are_true_when_set_and_not_zero(self):
        self.assertTrue(evaluate("A", {"A": "x"}))
        self.assertFalse(evaluate("A", {}))
        self.assertFalse(evaluate("A", {"A": "0"}))
        self.assertTrue(evaluate("1", {}))
        self.assertTrue(evaluate(None, {}))

    def test_not_binds_tighter_than_and_which_binds_tighter_than_or(self):
        self.assertTrue(evaluate("NOT A AND B OR C", {"B": "1"}))
        self.assertFalse(
            evaluate("NOT (A AND B) AND C", {"A": "1", "B": "1", "C": "1"})
        )
        self.assertTrue(evaluate("A OR B AND C", {"A": "1"}))
        self.assertFalse(evaluate("(A OR B) AND C", {"A": "1"}))

    def test_comparisons_with_strings_and_integers(self):
        state = {"ALLUSERS": "2", "W": "WixPerUserFolder"}
        self.assertTrue(evaluate('W = "WixPerUserFolder"', state))
        self.assertTrue(evaluate("ALLUSERS = 2", state))
        self.assertTrue(evaluate("ALLUSERS <> 1", state))
        self.assertFalse(evaluate('LicenseAccepted = "1"', {}))

    def test_unsupported_text_is_refused(self):
        for condition in ("A >< B", "(A", "A B", "A ="):
            with self.subTest(condition=condition), self.assertRaises(ValueError):
                evaluate(condition, {})

    def test_property_references_are_formatted(self):
        self.assertEqual(
            format_text("[A]Programs\\[B]", {"A": "C:\\"}), "C:\\Programs\\"
        )


class PressTests(unittest.TestCase):
    def setUp(self):
        self.root = parse_source(SOURCE)

    def test_events_run_in_order_and_see_earlier_changes(self):
        state = {"Y": "head"}
        self.assertEqual(press(self.root, "A", "Next", state), "B")
        self.assertEqual(state, {"Y": "head", "Z": "on", "X": "head\\tail"})

    def test_a_false_condition_skips_its_event(self):
        state = {"Privileged": "1"}
        self.assertEqual(press(self.root, "A", "Next", state), "C")
        self.assertNotIn("X", state)

    def test_an_empty_value_removes_the_property(self):
        for control in ("Back", "Unset"):
            with self.subTest(control=control):
                state = {"X": "set"}
                self.assertIsNone(press(self.root, "A", control, state))
                self.assertEqual(state, {})

    def test_two_dialogs_opened_by_one_press_is_an_error(self):
        with self.assertRaises(AssertionError):
            press(self.root, "A", "Twice", {})


if __name__ == "__main__":
    unittest.main()
