"""Tests for the cleaning rules and the side-effect safety net.

    python -m unittest discover tests
"""
import unittest

from pipeline import clean
from pipeline.classify import apply_rules, safety_net_hit


class TestClean(unittest.TestCase):
    def test_all_date_formats(self):
        expected = "2026-01-04 18:49:00"
        for raw in ["2026-01-04 18:49:00", "2026-01-04T18:49:00Z", "04.01.2026 18:49",
                    "01/04/2026 06:49 PM"]:
            self.assertEqual(clean.parse_datetime(raw), expected, raw)
        self.assertEqual(clean.parse_datetime("1772068860"), "2026-02-26 01:21:00")
        self.assertIsNone(clean.parse_datetime(""))

    def test_numbers(self):
        self.assertEqual(clean.parse_int("86.073"), 86073)
        self.assertEqual(clean.parse_int("25.000"), 25000)
        self.assertIsNone(clean.parse_int(""))

    def test_ids_and_platforms(self):
        self.assertEqual(clean.normalize_product_id("P1"), "P01")
        self.assertEqual(clean.normalize_platform("FB"), "Facebook")
        self.assertEqual(clean.normalize_platform("Insta"), "Instagram")

    def test_ingredient(self):
        self.assertEqual(clean.ingredient_name("Diphenhydramine HCl 50 mg"), "diphenhydramine")
        self.assertEqual(clean.ingredient_name("Calcium Carbonate 680mg"), "calcium carbonate")
        self.assertEqual(clean.ingredient_name("hydrocortisone 1%"), "hydrocortisone")

    def test_text(self):
        self.assertEqual(clean.clean_text("  Saw this on TV! &lt;3 \n"), "Saw this on TV! <3")
        self.assertEqual(clean.clean_text("NULL"), "")
        self.assertEqual(clean.clean_text("n/a"), "")


class TestSideEffectRule(unittest.TestCase):
    def test_safety_net_words(self):
        self.assertTrue(safety_net_hit("Von Gastrelle hatte ich tagelang Verstopfung"))
        self.assertTrue(safety_net_hit("my mouth is like a desert every morning"))
        self.assertTrue(safety_net_hit("this cream burned like crazy"))
        # the heartburn coming back is not a side effect
        self.assertIsNone(safety_net_hit("Hilft 20 Minuten, dann brennt es wieder"))
        self.assertIsNone(safety_net_hit("Beste Creme für meine trockenen juckenden Hände"))

    def test_safety_net_overrides_llm(self):
        llm = {"topic": "effect", "sentiment": "positive", "side_effect_flag": False, "reason": "works"}
        result = apply_rules("Works, but I felt dizzy after", llm)
        self.assertTrue(result["side_effect_flag"])
        self.assertEqual(result["topic"], "side_effect")

    def test_flag_forces_topic(self):
        llm = {"topic": "spam", "sentiment": "neutral", "side_effect_flag": True, "reason": "x"}
        self.assertEqual(apply_rules("text", llm)["topic"], "side_effect")

    def test_broken_llm_answer_is_flagged(self):
        self.assertTrue(apply_rules("text", None)["side_effect_flag"])


if __name__ == "__main__":
    unittest.main()
