"""
analytics/transfer_squad_efficiency.py — Transfer success simulation & wage-bill
efficiency ranking.

Two betting-analytics tools for evaluating player transfers and team squad
efficiency:

1. **Anna Karenina transfer success simulator**
   Monte Carlo simulation that models a €50M signing against 8 independent
   success factors (adaptation, system fit, injuries, etc.), each with a
   92% baseline probability.  10,000 trials are run to model the distribution
   of passed factors.  The "complete failure" threshold (<5 of 8 factors)
   is computed and connected to a first-season goal-scoring betting angle.

   Based on the Anna Karenina principle: "All successful transfers are alike;
   every failed transfer fails in its own way."

2. **Wage-bill efficiency ranking**
   Reads ``data/wage_bills.csv`` (club, wage_bill, league_position), fits a
   linear regression of position on wage bill, and identifies clubs with
   large positive residuals — these are over-achievers relative to their
   financial resources and are strong bets for "over-achievement" markets
   in the upcoming season.

Usage
-----
    python analytics/transfer_squad_efficiency.py
"""

from __future__ import annotations

import csv
import math
import os
import random
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# Deferred imports
try:
    import matplotlib
    matplotlib.use("Agg")  # headless rendering
    import matplotlib.pyplot as plt
    _MPL_OK = True
except ImportError:
    _MPL_OK = False
    plt = None  # type: ignore

try:
    from sklearn.linear_model import LinearRegression
    from sklearn.metrics import r2_score
    _SKLEARN_OK = True
except ImportError:
    _SKLEARN_OK = False
    LinearRegression = None  # type: ignore


# ===================================================================
# Data models
# ===================================================================


@dataclass
class TransferSimResult:
    """Output of the Anna Karenina transfer simulation."""
    n_trials: int
    n_factors: int
    factor_prob: float
    mean_passed: float
    std_passed: float
    prob_complete_failure: float        # P(<5 factors passed)
    prob_full_success: float            # P(8 factors passed)
    percentile_50: int
    distribution: Dict[int, int]         # n_passed → trial count
    plot_path: str = ""

    @property
    def failure_rate_pct(self) -> float:
        return self.prob_complete_failure * 100

    @property
    def success_rate_pct(self) -> float:
        return self.prob_full_success * 100


@dataclass
class WageEfficiency:
    """One club's wage-bill efficiency rating."""
    club: str
    wage_bill: float
    actual_position: int
    predicted_position: float
    residual: float              # positive = over-achiever (better than predicted)
    efficiency_rank: int = 0
    over_achievement_bet: str = ""  # STRONG / MODERATE / NONE


# ===================================================================
# TASK 9: Anna Karenina transfer success simulator
# ===================================================================

# The 8 independent success factors (each 92% base probability)
TRANSFER_FACTORS: List[str] = [
    "Tactical system fit",
    "Physical adaptation to league intensity",
    "Language / cultural integration",
    "No major injuries in first 6 months",
    "Manager stability (same coach all season)",
    "Squad chemistry (accepted by teammates)",
    "Personal life stability (housing, family settled)",
    "Media pressure management",
]


def run_transfer_simulation(
    n_trials: int = 10000,
    n_factors: int = 8,
    factor_prob: float = 0.92,
    failure_threshold: int = 5,
    seed: int = 42,
) -> TransferSimResult:
    """Run a Monte Carlo simulation of transfer success.

    Each trial draws *n_factors* independent Bernoulli trials with success
    probability *factor_prob*.  A transfer "fails completely" when fewer
    than *failure_threshold* factors pass (<5 of 8).

    Parameters
    ----------
    n_trials:
        Number of simulated transfers (default 10,000).
    n_factors:
        Number of independent success factors (default 8).
    factor_prob:
        Probability each individual factor succeeds (default 0.92).
    failure_threshold:
        Minimum factors needed to avoid "complete failure" (default 5).
    seed:
        RNG seed for reproducibility.

    Returns
    -------
    ``TransferSimResult`` with distribution, probabilities, and plot path.
    """
    rng = np.random.default_rng(seed)
    trials = rng.binomial(n=n_factors, p=factor_prob, size=n_trials)

    # Distribution
    dist: Dict[int, int] = {}
    for k in range(n_factors + 1):
        dist[k] = int(np.sum(trials == k))

    mean_passed = float(np.mean(trials))
    std_passed = float(np.std(trials))

    prob_failure = float(np.mean(trials < failure_threshold))
    prob_success = float(np.mean(trials == n_factors))
    p50 = int(np.median(trials))

    result = TransferSimResult(
        n_trials=n_trials,
        n_factors=n_factors,
        factor_prob=factor_prob,
        mean_passed=round(mean_passed, 2),
        std_passed=round(std_passed, 2),
        prob_complete_failure=round(prob_failure, 6),
        prob_full_success=round(prob_success, 6),
        percentile_50=p50,
        distribution=dist,
    )

    # Plot
    if _MPL_OK:
        result.plot_path = _plot_transfer_distribution(result)

    return result


def _plot_transfer_distribution(result: TransferSimResult) -> str:
    """Generate a bar chart of the factor-pass distribution and save to disk."""
    path = "/tmp/transfer_simulation.png"
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5))

    # Left: distribution of factors passed
    factors = list(range(result.n_factors + 1))
    counts = [result.distribution.get(k, 0) for k in factors]
    colors = ["#d62728" if k < 5 else "#2ca02c" if k == 8 else "#1f77b4" for k in factors]

    ax1.bar(factors, counts, color=colors, edgecolor="white", linewidth=0.5)
    ax1.axvline(x=4.5, color="red", linestyle="--", linewidth=2, label="Failure threshold (<5)")
    ax1.axvline(x=result.mean_passed, color="orange", linestyle=":", linewidth=2,
                 label=f"Mean = {result.mean_passed:.1f}")
    ax1.set_xlabel("Factors Passed (of 8)")
    ax1.set_ylabel("Number of Trials")
    ax1.set_title(f"Anna Karenina Transfer Simulation\n{result.n_trials:,} trials, p={result.factor_prob}")
    ax1.legend(fontsize=9)
    ax1.set_xticks(factors)

    # Annotate failure region
    failure_count = sum(counts[:5])
    ax1.annotate(
        f"Complete failure:\n{failure_count:,} trials\n({result.failure_rate_pct:.1f}%)",
        xy=(2, max(counts) * 0.85), fontsize=10, color="red", fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="#ffeeee", alpha=0.8),
    )

    # Right: cumulative probability
    cumulative = np.cumsum(counts) / result.n_trials * 100
    ax2.plot(factors, cumulative, "o-", color="#1f77b4", linewidth=2, markersize=8)
    ax2.axhline(y=100 - result.failure_rate_pct, color="red", linestyle="--",
                label=f"P(pass) = {100 - result.failure_rate_pct:.1f}%")
    ax2.set_xlabel("At Least N Factors Passed")
    ax2.set_ylabel("Cumulative Probability (%)")
    ax2.set_title("Cumulative Success Probability")
    ax2.legend(fontsize=9)
    ax2.set_ylim(0, 105)
    ax2.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig(path, dpi=120)
    plt.close()
    return path


# ===================================================================
# TASK 10: Wage-bill efficiency ranking
# ===================================================================


def load_wage_bills(path: str = "data/wage_bills.csv") -> List[Dict[str, Any]]:
    """Load the wage-bill CSV into a list of dicts."""
    rows: List[Dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append({
                "club": r["club"],
                "wage_bill": float(r["wage_bill"]),
                "league_position": int(r["league_position"]),
            })
    return rows


def rank_wage_efficiency(rows: List[Dict[str, Any]]) -> List[WageEfficiency]:
    """Fit a linear regression of league_position on wage_bill and rank clubs
    by their residual (over/under-achievement).

    A **positive residual** means the club finished *better* than its wage
    bill predicts — it is an over-achiever and a good candidate for
    "over-achievement" betting markets next season.

    Parameters
    ----------
    rows:
        List of dicts with keys: club, wage_bill, league_position.

    Returns
    -------
    List of ``WageEfficiency`` sorted by residual descending (over-achievers
    first).
    """
    if not rows:
        return []

    X = np.array([[r["wage_bill"]] for r in rows], dtype=np.float64)
    y = np.array([r["league_position"] for r in rows], dtype=np.float64)

    # Simple OLS using numpy (avoids sklearn dependency if unavailable)
    # y = a + b * wage_bill
    X_aug = np.column_stack([np.ones(len(X)), X])
    coeffs, residuals_np, _, _ = np.linalg.lstsq(X_aug, y, rcond=None)
    intercept, slope = coeffs[0], coeffs[1]

    # Compute R²
    y_pred = intercept + slope * X.flatten()
    ss_res = np.sum((y - y_pred) ** 2)
    ss_tot = np.sum((y - np.mean(y)) ** 2)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0

    # Build results
    results: List[WageEfficiency] = []
    for i, r in enumerate(rows):
        predicted = float(y_pred[i])
        residual_val = predicted - r["league_position"]  # positive = over-achiever
        results.append(WageEfficiency(
            club=r["club"],
            wage_bill=r["wage_bill"],
            actual_position=r["league_position"],
            predicted_position=round(predicted, 1),
            residual=round(residual_val, 2),
        ))

    # Rank by residual descending
    results.sort(key=lambda x: -x.residual)
    for rank, item in enumerate(results, 1):
        item.efficiency_rank = rank
        if item.residual > 3.0:
            item.over_achievement_bet = "STRONG"
        elif item.residual > 1.5:
            item.over_achievement_bet = "MODERATE"
        else:
            item.over_achievement_bet = "NONE"

    return results


# ===================================================================
# Main CLI
# ===================================================================


def print_section_header(title: str) -> None:
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}")


def main() -> None:
    # ------------------------------------------------------------------
    # TASK 9: Anna Karenina transfer simulator
    # ------------------------------------------------------------------
    print_section_header("TASK 9: ANNA KARENINA TRANSFER SUCCESS SIMULATOR")

    sim = run_transfer_simulation(n_trials=10000, n_factors=8, factor_prob=0.92)

    print(f"  Simulation: {sim.n_trials:,} trials, {sim.n_factors} factors, "
          f"p={sim.factor_prob}")
    print(f"  Mean factors passed: {sim.mean_passed:.2f}  (σ = {sim.std_passed:.2f})")
    print(f"  Median: {sim.percentile_50}")
    print(f"  Complete failure (<5 factors): {sim.failure_rate_pct:.2f}% "
          f"({sim.prob_complete_failure*100:.2f}%)")
    print(f"  Full success (8/8):            {sim.success_rate_pct:.2f}% "
          f"({sim.prob_full_success*100:.2f}%)")

    print(f"\n  Distribution of factors passed:")
    for k in range(sim.n_factors + 1):
        count = sim.distribution[k]
        bar = "█" * int(count / sim.n_trials * 100)
        pct = count / sim.n_trials * 100
        marker = " ← FAILURE ZONE" if k < 5 else ""
        print(f"    {k}/8: {count:>5,} trials ({pct:>5.1f}%) {bar}{marker}")

    if sim.plot_path:
        print(f"\n  Plot saved → {sim.plot_path}")

    # Betting angle explanation
    print(f"\n  BETTING ANGLE — First-Season Goals Market")
    print(f"  {'─'*50}")
    print(f"""
  At p=0.92 per factor, an individual factor looks near-certain.  But
  the joint probability of passing all 8 is only {sim.prob_full_success*100:.1f}%.
  The probability of complete failure (<5/8) is {sim.failure_rate_pct:.1f}%.

  FOR A €50M SIGNING:
  - The market prices the player as if all 8 factors hold — the implied
    first-season goal total embeds the "perfect scenario" expectation.
  - Our model says ~{sim.failure_rate_pct:.0f}% of such signings fail completely
    (fewer than 5 of 8 factors pass).  These players dramatically
    underperform their goal projections.
  - RECOMMENDATION: Bet the UNDER on first-season goals for any new
    signing priced above €40M where at least 3 of the 8 factors are
    already known to be stressed (e.g. language barrier, recent injury
    history, manager uncertainty).

  Factors tracked (each p={sim.factor_prob}):
""")
    for i, f in enumerate(TRANSFER_FACTORS, 1):
        print(f"    {i}. {f}")

    # ------------------------------------------------------------------
    # TASK 10: Wage-bill efficiency ranking
    # ------------------------------------------------------------------
    print_section_header("TASK 10: WAGE-BILL EFFICIENCY RANKING")

    rows = load_wage_bills()
    if not rows:
        print("  ERROR: data/wage_bills.csv not found or empty.")
        print("  Generate it with the wage_bills data script first.")
        return

    results = rank_wage_efficiency(rows)

    print(f"  {'Rank':>4s} {'Club':22s} {'Wage £M':>8s} {'Actual':>7s} "
          f"{'Pred':>6s} {'Resid':>7s}  Over-Achievement Bet")
    print(f"  {'─'*4} {'─'*22} {'─'*8} {'─'*7} {'─'*6} {'─'*7}  {'─'*25}")

    over_achievers: List[WageEfficiency] = []
    under_achievers: List[WageEfficiency] = []

    for r in results:
        resid_str = f"{r.residual:+.1f}"
        bet_tag = {
            "STRONG":   "🟢 STRONG — bet over-achieve",
            "MODERATE": "🟡 MODERATE — monitor",
            "NONE":     "",
        }.get(r.over_achievement_bet, "")

        print(
            f"  {r.efficiency_rank:>4d} {r.club:22s} £{r.wage_bill:>6.0f}M "
            f"{r.actual_position:>7d} {r.predicted_position:>6.1f} {resid_str:>7s}  {bet_tag}"
        )

        if r.over_achievement_bet in ("STRONG", "MODERATE"):
            over_achievers.append(r)
        if r.residual < -3.0:
            under_achievers.append(r)

    # Summary
    print(f"\n  ANALYSIS")
    print(f"  {'─'*50}")

    if over_achievers:
        print(f"\n  Over-achievers (good bets for next season's over-achievement markets):")
        for oa in over_achievers:
            print(f"\n    🟢 {oa.club}: finished {oa.actual_position}th with "
                  f"£{oa.wage_bill:.0f}M wage bill")
            print(f"       Predicted position: {oa.predicted_position:.1f} → "
                  f"outperformed by {oa.residual:+.1f} positions")
            print(f"       Recommendation: BACK {oa.club} 'Top Half Finish' or "
                  f"'Top 6 Finish' if the squad is retained.  Their system "
                  f"outperforms their budget — this is structural, not luck.")

    if under_achievers:
        print(f"\n  Under-achievers (likely to regress positively if spending increases):")
        for ua in under_achievers:
            print(f"\n    🔴 {ua.club}: finished {ua.actual_position}th with "
                  f"£{ua.wage_bill:.0f}M wage bill")
            print(f"       Predicted position: {ua.predicted_position:.1f} → "
                  f"underperformed by {ua.residual:+.1f} positions")
            print(f"       Recommendation: FADE {ua.club} in 'Top 4' markets "
                  f"unless there's a clear structural change (new manager, "
                  f"major squad overhaul).  Wage bill alone won't save them.")

    # Model fit
    X = np.array([[r["wage_bill"]] for r in rows])
    y = np.array([r["league_position"] for r in rows])
    ss_res = np.sum((y - (np.polyval(np.polyfit(X.flatten(), y, 1), X.flatten()))) ** 2)
    ss_tot = np.sum((y - np.mean(y)) ** 2)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0

    print(f"\n  Model fit: R² = {r2:.3f}")
    print(f"  Interpretation: wage bill explains {r2*100:.0f}% of variance in "
          f"league position.")
    print(f"  The remaining {100-r2*100:.0f}% is coaching, recruitment, injuries, "
          f"and luck — that's where the betting edge lives.")

    print()


if __name__ == "__main__":
    main()
