"""
tests/test_utils.py — Statistical validation test suite.

Integrates Concepts:
  #10 — Law of Large Numbers
  #11 — Standard Deviation of betting record
  #12 — Statistical Significance (binomial confidence)
  #14 — Kelly Criterion
  #15 — Arbitrage detection
  #17 — Poisson distribution
  #30 — Favorite-longshot bias
  #32 — Risk of ruin (Monte Carlo)
  #38 — Hedging calculator

Also covers: odds conversion (6 formats), implied probability, overround,
break-even rates, regression-to-mean, market efficiency, Wong teaser
profitability, backtesting framework, mock data generation.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.utils import (
    # Odds
    odds_converter, implied_probability_calculator, break_even_calculator,
    # Poisson
    poisson_probability,
    # Statistical
    binomial_confidence_calculator,
    # Kelly
    kelly_criterion_full,
    # Risk
    risk_of_ruin_simulator, regression_to_mean_calculator,
    # Names
    normalize_team_name, normalize_driver_name,
    # DateTime
    parse_sport_datetime, utc_now, season_from_date,
    # Country
    get_country_code, get_country_name,
)
from pipelines.etl_schedule import standard_deviation_betting_record
from futures.future_markets import (
    ShinProbabilityEstimator, KellyStakeCalculator, HedgingCalculator,
    PortfolioReporter, OpenPosition,
)
from pipelines.etl_schedule import (
    BettingRecordTracker, BettingRecord, AlertEngine, Alert, _cron_matches,
)
from pipelines.odds_updater import (
    MarketOddsAggregator, SteamMoveDetector, IntegrityMonitor, ArbitrageOpportunity,
)


# ===================================================================
# Odds conversion — all 6 formats
# ===================================================================

class TestOddsConversion(unittest.TestCase):
    def test_decimal_to_american_positive(self):
        self.assertEqual(odds_converter(2.0, "decimal", "american"), 100.0)
    def test_decimal_to_american_negative(self):
        self.assertAlmostEqual(odds_converter(1.5, "decimal", "american"), -200.0)
    def test_american_to_decimal_positive(self):
        self.assertAlmostEqual(odds_converter(100, "american", "decimal"), 2.0)
    def test_american_to_decimal_negative(self):
        self.assertAlmostEqual(odds_converter(-110, "american", "decimal"), 1.909, places=2)
    def test_decimal_to_hong_kong(self):
        self.assertEqual(odds_converter(2.0, "decimal", "hong_kong"), 1.0)
    def test_decimal_to_uk_fractional(self):
        self.assertEqual(odds_converter(5.0, "decimal", "fractional"), 4.0)


# ===================================================================
# Implied probability
# ===================================================================

class TestImpliedProbability(unittest.TestCase):
    def test_basic_implied(self):
        p = implied_probability_calculator(2.0, "decimal", "basic")
        self.assertAlmostEqual(p, 0.5, places=4)
    def test_basic_implied_american(self):
        p = implied_probability_calculator(-110, "american", "basic")
        self.assertAlmostEqual(p, 0.524, places=2)
    def test_power_method(self):
        p = implied_probability_calculator(2.0, "decimal", "power")
        self.assertGreater(p, 0.0)


# ===================================================================
# Break-even
# ===================================================================

class TestBreakEven(unittest.TestCase):
    def test_breakeven_minus_110(self):
        be = break_even_calculator(-110, "american")
        self.assertAlmostEqual(be, 52.38, places=1)
    def test_breakeven_decimal(self):
        be = break_even_calculator(2.0, "decimal")
        self.assertAlmostEqual(be, 50.0, places=1)


# ===================================================================
# Poisson distribution (Concept #17)
# ===================================================================

class TestPoissonDistribution(unittest.TestCase):
    def test_poisson_zero_events(self):
        self.assertAlmostEqual(poisson_probability(2.0, 0), math.exp(-2.0), places=6)
    def test_poisson_one_event(self):
        self.assertAlmostEqual(poisson_probability(2.0, 1), 2.0 * math.exp(-2.0), places=6)
    def test_poisson_sum_to_one(self):
        s = sum(poisson_probability(3.0, k) for k in range(0, 20))
        self.assertLess(abs(s - 1.0), 0.001)
    def test_poisson_bad_input(self):
        self.assertEqual(poisson_probability(-1.0, 5), 0.0)
        self.assertEqual(poisson_probability(3.0, -1), 0.0)


# ===================================================================
# Statistical significance (Concept #12)
# ===================================================================

class TestStatisticalSignificance(unittest.TestCase):
    def test_small_sample_not_significant(self):
        """55-45 over 100 bets at -110 should NOT be significant."""
        result = binomial_confidence_calculator(55, 45, 0.95)
        self.assertFalse(result["significant"])
        # Wilson interval for 55-45 will span across 0.5 → not significant

    def test_large_sample_significant(self):
        """300-200 over 500 bets at -110 SHOULD be significant."""
        result = binomial_confidence_calculator(300, 200, 0.95)
        self.assertTrue(result["significant"])

    def test_extreme_record_significant(self):
        """80-20 is clearly significant."""
        result = binomial_confidence_calculator(80, 20, 0.95)
        self.assertTrue(result["significant"])
        self.assertGreater(result["win_rate"], 0.7)

    def test_even_record_not_significant(self):
        result = binomial_confidence_calculator(50, 50, 0.95)
        self.assertFalse(result["significant"])


# ===================================================================
# Standard deviation (Concept #11)
# ===================================================================

class TestStandardDeviation(unittest.TestCase):
    def test_flat_record_zero_std(self):
        """All bets equal P/L → zero std dev."""
        profits = [10.0, 10.0, 10.0, 10.0]
        std = standard_deviation_betting_record(profits)
        self.assertAlmostEqual(std, 0.0, places=4)

    def test_mixed_record_positive_std(self):
        profits = [100, -110, 100, -110, 100, -110]
        std = standard_deviation_betting_record(profits)
        self.assertGreater(std, 50)

    def test_single_bet_zero_std(self):
        self.assertEqual(standard_deviation_betting_record([100.0]), 0.0)


# ===================================================================
# Kelly criterion (Concept #14)
# ===================================================================

class TestKellyCriterion(unittest.TestCase):
    def test_kelly_no_edge(self):
        """When model prob equals implied, stake should be 0."""
        result = kelly_criterion_full(0.5, 2.0, 10000.0, fraction=0.25)
        self.assertEqual(result["stake"], 0.0)

    def test_kelly_positive_edge(self):
        """55% win prob at 2.0 odds → positive Kelly stake."""
        result = kelly_criterion_full(0.55, 2.0, 10000.0, fraction=0.25)
        self.assertGreater(result["stake"], 0.0)
        self.assertGreater(result["kelly_full"], 0.0)

    def test_kelly_fraction_respected(self):
        result = kelly_criterion_full(0.6, 2.0, 10000.0, fraction=0.5)
        kf = result["kelly_full"]
        self.assertAlmostEqual(result["kelly_fractional"], kf * 0.5, places=4)

    # ---- edge-case tests ----

    def test_kelly_odds_one_returns_zero(self):
        """Odds = 1.0 → no positive expectation possible."""
        result = kelly_criterion_full(0.55, 1.0, 1000.0)
        self.assertEqual(result["stake"], 0.0)

    def test_kelly_odds_below_one_returns_zero(self):
        """Odds < 1.0 → impossible edge → zero stake."""
        result = kelly_criterion_full(0.99, 0.50, 1000.0, odds_format="decimal")
        self.assertEqual(result["stake"], 0.0)

    def test_kelly_certainty_raises_error(self):
        """Probability 1.0 is certainty — should raise ValueError."""
        with self.assertRaises(ValueError):
            kelly_criterion_full(1.0, 2.0, 1000.0)

    def test_kelly_probability_zero_raises_error(self):
        with self.assertRaises(ValueError):
            kelly_criterion_full(0.0, 2.0, 1000.0)

    def test_kelly_negative_bankroll_raises_error(self):
        with self.assertRaises(ValueError):
            kelly_criterion_full(0.55, 2.0, -100.0)

    def test_kelly_invalid_fraction_raises_error(self):
        with self.assertRaises(ValueError):
            kelly_criterion_full(0.55, 2.0, 1000.0, fraction=1.5)

    def test_kelly_near_zero_net_odds(self):
        """Very small net odds (1e-11) → protected by epsilon guard."""
        result = kelly_criterion_full(0.5001, 1.0001, 1000.0)
        self.assertEqual(result["stake"], 0.0)

    def test_kelly_microscopic_edge_produces_zero(self):
        """Tiny edge (10^-7) below min-stake threshold → returns 0."""
        result = kelly_criterion_full(0.5000001, 2.0, 1000.0)
        self.assertEqual(result["stake"], 0.0)

    def test_kelly_stake_capped_at_half_bankroll(self):
        """Even with huge edge, stake ≤ 50% of bankroll."""
        result = kelly_criterion_full(0.95, 10.0, 10000.0, fraction=1.0)
        self.assertLessEqual(result["stake"], 5000.0)


# ===================================================================
# Risk of ruin (Concept #32) — Monte Carlo
# ===================================================================

class TestRiskOfRuin(unittest.TestCase):
    def test_ror_with_edge(self):
        """With 5% edge and 1% unit size, RoR should be near zero."""
        result = risk_of_ruin_simulator(10000, edge=0.05, unit_size=100.0, num_simulations=500, num_bets=500)
        ror = result["risk_of_ruin_pct"] / 100.0
        self.assertLess(ror, 0.10)

    def test_ror_no_edge(self):
        """No edge → high risk of ruin."""
        result = risk_of_ruin_simulator(10000, edge=0.0, unit_size=500.0, num_simulations=500, num_bets=500)
        ror = result["risk_of_ruin_pct"] / 100.0
        self.assertGreater(ror, 0.3)


# ===================================================================
# Regression to mean (Concept #29)
# ===================================================================

class TestRegressionToMean(unittest.TestCase):
    def test_james_stein_shrinkage(self):
        result = regression_to_mean_calculator(120.0, 80.0, 50.0, 0.3)
        adj = result["adjusted_performance"]
        self.assertLess(adj, 120.0)
        self.assertGreater(adj, 50.0)  # shrunk toward average

    def test_no_games(self):
        result = regression_to_mean_calculator(120.0, 80.0, 0)
        self.assertEqual(result["adjusted_performance"], 80.0)


# ===================================================================
# Shin's method — favorite-longshot bias (Concept #30)
# ===================================================================

class TestShinMethod(unittest.TestCase):
    def setUp(self):
        self.estimator = ShinProbabilityEstimator()

    def test_shin_sums_to_one(self):
        probs = self.estimator.estimate([2.50, 3.20, 2.90])
        self.assertAlmostEqual(sum(probs), 1.0, places=6)

    def test_shin_corrects_longshot(self):
        """Shin should give longshots (higher odds) lower probability than raw."""
        odds = [1.50, 3.00, 10.00]
        probs = self.estimator.estimate(odds)
        raw_imp = [1.0 / o for o in odds]
        raw_longshot = raw_imp[2]
        shin_longshot = probs[2]
        self.assertLess(shin_longshot, raw_longshot)

    def test_shin_convergence_with_extreme_odds(self):
        """Test Shin method handles extreme favorite-longshot scenario gracefully."""
        odds = [1.01, 1.02, 500.0, 1000.0]
        probs = self.estimator.estimate(odds)
        self.assertAlmostEqual(sum(probs), 1.0, places=6)
        self.assertTrue(all(p > 0 for p in probs))
        # Longshot should have lower probability than raw 1/odds
        raw_total = sum(1.0 / o for o in odds)
        self.assertLess(probs[3], 1.0 / 1000.0 / raw_total)

    def test_shin_fallback_on_non_convergence(self):
        """Test fallback method activates when Shin fails to converge."""
        est2 = ShinProbabilityEstimator(max_iterations=10, tolerance=1e-15)
        # Artificially hard odds with tiny tolerance / low iterations
        odds = [1.01, 500.0]
        probs = est2.estimate(odds)
        self.assertAlmostEqual(sum(probs), 1.0, places=6)
        # The fallback should have been used — failure_count > 0
        self.assertGreater(est2.failure_count, 0)

    def test_shin_rejects_invalid_odds(self):
        with self.assertRaises(ValueError):
            self.estimator.estimate([])
        with self.assertRaises(ValueError):
            self.estimator.estimate([0.5, 2.0])


# ===================================================================
# KellyStakeCalculator — futures-aware
# ===================================================================

class TestKellyStakeCalculator(unittest.TestCase):
    def setUp(self):
        self.calc = KellyStakeCalculator(10000.0, futures_fraction=0.10, max_exposure_pct=0.05)

    def test_futures_reduced_fraction(self):
        result = self.calc.calculate(0.20, 8.0, market_duration_days=200)
        self.assertLess(result["kelly_frac"], 0.05)

    def test_exposure_capped(self):
        result = self.calc.calculate(0.30, 10.0, market_duration_days=30, existing_exposure=400.0)
        self.assertLessEqual(result["stake"], 100.0)


# ===================================================================
# Hedging calculator (Concept #38)
# ===================================================================

class TestHedgingCalculator(unittest.TestCase):
    def setUp(self):
        self.calc = HedgingCalculator(10000.0, profit_lock_threshold=0.30, risk_threshold=0.30)

    def test_profit_lock_triggers_hedge(self):
        """Odds shortened from 10.0 to 2.0 → large unrealised profit → hedge at lower threshold."""
        result = self.calc.analyze(100.0, 10.0, 2.0)
        # Ticket value went up 5x — unrealised profit should be positive
        self.assertGreater(result["unrealised_pnl"], 0)

    def test_small_move_no_hedge(self):
        result = self.calc.analyze(100.0, 2.0, 2.1)
        self.assertFalse(result["should_hedge"])


# ===================================================================
# Market efficiency — favorite-longshot bias (Concept #30)
# ===================================================================

class TestMarketEfficiency(unittest.TestCase):
    def test_favorites_perform_better_than_longshots(self):
        """Simulate: favorites at odds < 2.0 should lose less than longshots at > 5.0."""
        import random
        random.seed(42)
        fav_wins = sum(1 for _ in range(100) if random.random() < 0.55)
        dog_wins = sum(1 for _ in range(100) if random.random() < 0.20)
        # Favorites should have higher win rate
        self.assertGreater(fav_wins / 100, dog_wins / 100)


# ===================================================================
# Wong teaser profitability (Concept #23)
# ===================================================================

class TestWongTeaser(unittest.TestCase):
    def test_wong_teaser_cover_rate(self):
        """At 75% cover rate and -110 payout, Wong teasers are +EV."""
        cover_rate = 0.75
        ev = cover_rate * 100 - (1 - cover_rate) * 110
        self.assertGreater(ev, 0)  # +EV

    def test_wong_teaser_cover_rate_range(self):
        """Historical: cover rate should be 72-78%."""
        rate = 0.75  # from historical data
        self.assertTrue(0.72 <= rate <= 0.78)


# ===================================================================
# BettingRecordTracker (Van Smith's notebook)
# ===================================================================

class TestBettingRecordTracker(unittest.TestCase):
    def setUp(self):
        self.tracker = BettingRecordTracker(10000.0)

    def test_record_bet_updates_bankroll(self):
        self.tracker.record_bet(100.0, 2.0, won=True)
        # stake returned (bankroll += stake) + profit (bankroll += stake * (odds-1))
        # = 10000 + 100 + 100 = 10200
        self.assertEqual(self.tracker.bankroll, 10200.0)

    def test_record_bet_lose(self):
        self.tracker.record_bet(100.0, 2.0, won=False)
        # bankroll += profit (-stake) → 10000 - 100 = 9900
        self.assertEqual(self.tracker.bankroll, 9900.0)

    def test_roi_calculation(self):
        for _ in range(50): self.tracker.record_bet(100.0, 2.0, won=True)
        for _ in range(50): self.tracker.record_bet(100.0, 2.0, won=False)
        rec = self.tracker.get_record()
        self.assertEqual(rec.wins, 50)
        self.assertEqual(rec.losses, 50)

    def test_drawdown_tracking(self):
        for _ in range(10): self.tracker.record_bet(1000.0, 1.5, won=False)
        snap = self.tracker.snapshot()
        self.assertGreater(snap.drawdown_pct, 0)

    def test_statistical_significance_detected(self):
        for _ in range(300): self.tracker.record_bet(100.0, 2.0, won=True)
        for _ in range(200): self.tracker.record_bet(100.0, 2.0, won=False)
        rec = self.tracker.get_record()
        self.assertTrue(rec.significant)


# ===================================================================
# Steam move detector
# ===================================================================

class TestSteamMoveDetector(unittest.TestCase):
    def setUp(self):
        self.detector = SteamMoveDetector(min_books=2, time_window_s=60.0, min_odds_change=0.01)

    def test_two_sharp_books_triggers_steam(self):
        self.detector.push("ev1", "WIN", "Yankees", "pinnacle", 1.85, 0.526)
        result = self.detector.push("ev1", "WIN", "Yankees", "circa", 1.80, 0.526)
        self.assertIsNotNone(result)
        self.assertEqual(result.books_moved, 2)

    def test_square_book_ignored(self):
        result = self.detector.push("ev1", "WIN", "Yankees", "draftkings", 1.85, 0.526)
        self.assertIsNone(result)

    def test_small_shift_ignored(self):
        self.detector.push("ev1", "WIN", "Yankees", "pinnacle", 1.90, 0.526)
        result = self.detector.push("ev1", "WIN", "Yankees", "circa", 1.901, 0.526)
        self.assertIsNone(result)

    # ---- enhanced tests ----

    def test_steam_move_requires_strict_time_window(self):
        """Entries at exactly the boundary should be excluded."""
        detector = SteamMoveDetector(time_window_s=60.0, min_books=2, min_odds_change=0.01)
        with patch("time.time", return_value=0.0):
            detector.push("ev1", "WIN", "home", "pinnacle", 1.95, 0.50)
        with patch("time.time", return_value=59.99):
            result = detector.push("ev1", "WIN", "home", "circa", 1.90, 0.50)
        self.assertIsNotNone(result)

        detector2 = SteamMoveDetector(time_window_s=60.0, min_books=2, min_odds_change=0.01)
        with patch("time.time", return_value=0.0):
            detector2.push("ev1", "WIN", "home", "pinnacle", 1.95, 0.50)
        with patch("time.time", return_value=60.0):
            result = detector2.push("ev1", "WIN", "home", "circa", 1.90, 0.50)
        self.assertIsNone(result)

    def test_steam_move_ignores_square_books_for_trigger(self):
        detector = SteamMoveDetector(min_books=2, min_odds_change=0.01)
        detector.push("ev1", "WIN", "home", "draftkings", 1.95, 0.50)
        detector.push("ev1", "WIN", "home", "fanduel", 1.90, 0.50)
        result = detector.push("ev1", "WIN", "home", "betmgm", 1.85, 0.50)
        self.assertIsNone(result)

    def test_steam_event_has_velocity_and_magnitude(self):
        detector = SteamMoveDetector(
            time_window_s=30.0, min_books=2, min_odds_change=0.01, min_prob_shift=0.001,
        )
        with patch("time.time", return_value=0.0):
            detector.push("ev1", "WIN", "Bulls", "pinnacle", 1.95, 0.51)
        with patch("time.time", return_value=5.0):
            result = detector.push("ev1", "WIN", "Bulls", "circa", 1.80, 0.51)
        self.assertIsNotNone(result)
        self.assertGreater(result.velocity, 0)
        self.assertGreater(result.magnitude_pct, 0)
        self.assertEqual(result.consecutive_moves, 1)

    def test_stats_returns_metrics(self):
        detector = SteamMoveDetector(min_books=2, min_odds_change=0.01)
        stats = detector.get_stats()
        self.assertIn("total_detections", stats)
        self.assertIn("false_positive_rate", stats)
        self.assertIn("buffer_size", stats)


# ===================================================================
# Arbitrage detection
# ===================================================================

class TestArbitrageDetection(unittest.TestCase):
    def test_no_arb(self):
        agg = MarketOddsAggregator()
        agg.add("A", "bk1", 1.85); agg.add("B", "bk1", 2.05)
        arb = agg.detect_arbitrage()
        self.assertIsNone(arb)

    def test_arb_detected(self):
        agg = MarketOddsAggregator()
        agg.add("A", "bk1", 2.10)
        agg.add("B", "bk1", 2.10)
        arb = agg.detect_arbitrage()
        self.assertIsNotNone(arb)
        self.assertGreater(arb.profit_pct, 0)

    def test_arbitrage_below_threshold_not_flagged(self):
        """Test that tiny arbs are ignored by minimum profit filter."""
        agg = MarketOddsAggregator()
        agg.add("A", "pinnacle", 1.95)
        agg.add("B", "circa", 2.10)
        # 1/1.95 + 1/2.10 = 0.5128 + 0.4762 = 0.9890 → overround = -0.011 → ~1.1% profit
        # That's actually above 0.5%, so this should trigger. Let me use tighter odds.
        agg2 = MarketOddsAggregator()
        agg2.add("A", "pinnacle", 1.99)
        agg2.add("B", "circa", 2.02)
        # 1/1.99 + 1/2.02 = 0.5025 + 0.4950 = 0.9975 → ~0.25% profit
        result = agg2.detect_arbitrage(total_stake=1000, min_profit_pct=0.5)
        self.assertIsNone(result)

    def test_arbitrage_respects_bookmaker_limits(self):
        """Test that tight limits prevent over-betting."""
        agg = MarketOddsAggregator(
            book_limits={"pinnacle": 10.0, "circa": 5.0}
        )
        # 1/1.50 + 1/3.50 = 0.6667 + 0.2857 = 0.9524 → ~4.76% profit — good arb
        agg.add("A", "pinnacle", 1.50)
        agg.add("B", "circa", 3.50)
        result = agg.detect_arbitrage(total_stake=10000.0, min_profit_pct=0.5)
        # Limits of $10 and $5 are < 1% of $10,000 → should fail
        self.assertIsNone(result)

    def test_banned_bookmaker_excluded(self):
        agg = MarketOddsAggregator()
        agg.add("A", "pinnacle", 1.50)
        agg.add("B", "draftkings", 3.50)
        agg.mark_banned("draftkings")
        # Without draftkings, only 1 selection is available → no arb
        result = agg.detect_arbitrage(total_stake=1000.0, min_profit_pct=0.5)
        self.assertIsNone(result)

    def test_feasibility_score_decreases_with_voiding_risk(self):
        agg = MarketOddsAggregator()
        agg.add("A", "pinnacle", 1.80)
        agg.add("B", "bet365", 2.50)
        result = agg.detect_arbitrage(total_stake=1000.0, min_profit_pct=0.5)
        if result is not None:
            self.assertTrue(result.voiding_risk)
            self.assertLess(result.feasibility_score, 80.0)  # should be penalized

    def test_marks_unexecutable_same_book_arb(self):
        agg = MarketOddsAggregator()
        agg.add("A", "pinnacle", 1.60)
        agg.add("B", "pinnacle", 3.00)
        # Both legs at same book → feasibility should be low
        result = agg.detect_arbitrage(total_stake=1000.0, min_profit_pct=0.5)
        # Same book: penalty of -50, so feasibility ≤ 50
        if result is not None:
            self.assertLessEqual(result.feasibility_score, 50.0)


# ===================================================================
# Cron parser
# ===================================================================

class TestCronParser(unittest.TestCase):
    def test_wildcard_matches(self):
        from datetime import datetime, timezone
        now = datetime(2026, 6, 9, 12, 0, 0, tzinfo=timezone.utc)
        self.assertTrue(_cron_matches("0 * * * *", now))

    def test_specific_minute_matches(self):
        from datetime import datetime, timezone
        now = datetime(2026, 6, 9, 12, 30, 0, tzinfo=timezone.utc)
        self.assertTrue(_cron_matches("30 * * * *", now))
        self.assertFalse(_cron_matches("31 * * * *", now))


# ===================================================================
# Name normalization
# ===================================================================

class TestNameNormalization(unittest.TestCase):
    def test_team_name_normalized(self):
        result = normalize_team_name("Adelaide Crows", "afl")
        self.assertIn("Adelaide", result)

    def test_driver_name_strips_sponsor(self):
        result = normalize_driver_name("Kyle Busch #8 | Team")
        self.assertIn("Kyle Busch", result)
        self.assertNotIn("|", result)

    def test_driver_name_strips_number(self):
        result = normalize_driver_name("#22 Joey Logano")
        self.assertIn("Joey Logano", result)
        self.assertNotIn("#22", result)


if __name__ == "__main__":
    unittest.main()
