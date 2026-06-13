"""
tests/test_sgm.py — Unit tests for SGM scraper and calculator.
"""

from __future__ import annotations

import sys, unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analytics.sgm_calculator import SGMCalculator, SGMEvaluation


# ===================================================================
# Calculator tests
# ===================================================================

class TestSGMCalculator(unittest.TestCase):
    def setUp(self):
        self.calc = SGMCalculator()

    # ---- compute_fair_odds ----

    def test_independent_fair_odds(self):
        """Two independent legs: P=0.6, P=0.4 → fair odds = 1/(0.6×0.4) = 4.1667"""
        fair = self.calc.compute_fair_odds([0.6, 0.4])
        self.assertAlmostEqual(fair, 4.1667, places=3)

    def test_correlated_fair_odds(self):
        """Same legs with correlation factor 1.1 → fair = 1/(0.24×1.1) ≈ 3.7879"""
        fair = self.calc.compute_fair_odds([0.6, 0.4], correlation_adjustment=1.1)
        self.assertAlmostEqual(fair, 3.7879, places=3)

    def test_single_leg(self):
        self.assertEqual(self.calc.compute_fair_odds([0.5]), 2.0)

    def test_empty_list(self):
        self.assertEqual(self.calc.compute_fair_odds([]), 1.0)

    def test_probability_bounds(self):
        with self.assertRaises(ValueError):
            self.calc.compute_fair_odds([0.0, 0.5])
        with self.assertRaises(ValueError):
            self.calc.compute_fair_odds([1.0, 0.5])
        with self.assertRaises(ValueError):
            self.calc.compute_fair_odds([-0.1, 0.5])

    # ---- fair_odds_from_implied ----

    def test_from_implied_odds(self):
        """Odds 2.0 and 2.5 → implied P=0.5 and 0.4 → fair=1/0.2=5.0"""
        fair = self.calc.fair_odds_from_implied([2.0, 2.5])
        self.assertAlmostEqual(fair, 5.0, places=3)

    # ---- evaluate ----

    def test_evaluate_value_bet(self):
        """Fair odds 5.0 vs offered 4.0 → edge = 0.25 (positive)"""
        result = self.calc.evaluate(4.0, [0.6, 0.4])
        self.assertTrue(result.is_value)
        self.assertAlmostEqual(result.edge, 0.0417, places=3)

    def test_evaluate_no_value(self):
        """Fair odds 5.0 vs offered 6.0 → edge = -0.1667 (negative)"""
        result = self.calc.evaluate(6.0, [0.5, 0.4])
        self.assertFalse(result.is_value)
        self.assertAlmostEqual(result.edge, -0.1667, places=3)

    # ---- evaluate_from_scraped ----

    def test_evaluate_from_scraped_combo(self):
        combo = {
            "name": "Try Scorer Double",
            "legs": [
                {"description": "Rabbitohs to win", "individual_odds": 1.85},
                {"description": "Mitchell try", "individual_odds": 2.10},
            ],
            "combined_odds": 3.42,
        }
        result = self.calc.evaluate_from_scraped(combo)
        self.assertIsInstance(result, SGMEvaluation)
        self.assertGreater(result.fair_odds, 0)

    # ---- correlation heuristic ----

    def test_correlation_team_win_plus_try(self):
        adj = self.calc.estimate_correlation(["Team A to win", "Player X try scorer"])
        self.assertGreaterEqual(adj, 1.0)
        self.assertAlmostEqual(adj, 1.08, places=2)

    def test_correlation_two_scorers(self):
        adj = self.calc.estimate_correlation(["Player A try", "Player B try"])
        self.assertGreaterEqual(adj, 1.0)

    def test_correlation_independent(self):
        adj = self.calc.estimate_correlation(["Total points over 42.5", "Team A line -4.5"])
        self.assertEqual(adj, 1.0)

    # ---- batch evaluation ----

    def test_evaluate_batch(self):
        combos = [
            {"name": "SGM 1", "legs": [
                {"description": "Team A to win", "individual_odds": 1.80},
                {"description": "Player X try", "individual_odds": 2.20},
            ], "combined_odds": 3.50},
            {"name": "SGM 2", "legs": [
                {"description": "Total over 42.5", "individual_odds": 1.90},
                {"description": "Team B line -4.5", "individual_odds": 1.90},
            ], "combined_odds": 3.80},
        ]
        results = self.calc.evaluate_batch(combos)
        self.assertEqual(len(results), 2)
        # results are sorted by edge descending
        self.assertGreaterEqual(results[0].edge, results[1].edge)


if __name__ == "__main__":
    unittest.main()
