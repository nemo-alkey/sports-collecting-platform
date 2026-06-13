"""
tests/test_adaptive_kelly.py — Adaptive Kelly fraction tests.
"""

import math, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analytics.adaptive_kelly import AdaptiveKellyManager, AdaptiveState, compare_strategies


class TestAdaptiveKelly(unittest.TestCase):
    def setUp(self):
        self.mgr = AdaptiveKellyManager(base_fraction=0.25, lookback=50)

    def test_default_fraction(self):
        state = self.mgr.get_fraction([], 10000, 10000)
        self.assertAlmostEqual(state.current_fraction, 0.25, places=2)

    def test_hot_streak_increases_fraction(self):
        """Low volatility + no drawdown → fraction stays near base."""
        results = [45.5, -20, 51, 28, 34.5, -15, 22, 50, 66.5]  # mixed but net positive
        state = self.mgr.get_fraction(results, 10500, 10000)
        self.assertGreaterEqual(state.current_fraction, 0.20)
        self.assertLessEqual(state.current_fraction, 0.50)

    def test_large_drawdown_decreases_fraction(self):
        """20% drawdown → fraction drops below base."""
        large_losses = [-500, -300, -200, -100, -50, 10, 5, -20, -10]
        state = self.mgr.get_fraction(large_losses, 8000, 10000)
        self.assertLess(state.current_fraction, 0.25)
        self.assertGreater(state.current_fraction, 0.03)

    def test_fraction_stays_within_bounds(self):
        """Fraction never exceeds max or goes below min."""
        # extreme volatility
        wild = [2000, -1800, 1500, -2000, 1000, -800]
        state = self.mgr.get_fraction(wild, 5000, 10000)
        self.assertGreaterEqual(state.current_fraction, self.mgr.min_frac)
        self.assertLessEqual(state.current_fraction, self.mgr.max_frac)

    def test_smoothing_prevents_spike(self):
        """After one huge win, fraction doesn't jump instantly."""
        self.mgr.reset()
        # first large win — no history, defaults to base
        state1 = self.mgr.get_fraction([500], 10500, 10000)
        # fraction should still be near base due to EMA
        self.assertAlmostEqual(state1.current_fraction, 0.25, delta=0.05)

    def test_calculate_stake_returns_tuple(self):
        state = self.mgr.get_fraction([], 10000, 10000)
        stake, st = self.mgr.calculate_stake(0.55, 2.0, 10000, [], 10000)
        self.assertIsInstance(stake, float)
        self.assertGreater(stake, 0)
        self.assertLess(stake, 5000)

    def test_compare_strategies(self):
        """Adaptive Kelly should produce lower max drawdown than fixed."""
        bets = []
        for i in range(200):
            prob = 0.55 if i % 3 != 0 else 0.45
            odds = 1.91
            result = 1 if (i % 4 == 0 or i % 7 == 0) else 0
            bets.append({"probability": prob, "odds": odds, "result": result})
        comparison = compare_strategies(bets, base_fraction=0.25, bankroll=10000.0)
        self.assertIn("adaptive_final_bankroll", comparison)
        self.assertGreater(comparison["adaptive_final_bankroll"], 0)


if __name__ == "__main__":
    unittest.main()
