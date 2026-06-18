"""
analytics/home_advantage_referee.py — Referee bias decomposition & VAR-era
penalty market exploitation.

Two betting-analytics tools for understanding home advantage through
officiating and rule changes:

1. **Home advantage decomposition (referee vs crowd)**
   Reads ``data/referee_bias.csv`` (attendance, fouls, cards) and tests
   whether crowd size correlates with the away-home card ratio — the
   "crowd noise" effect on refereeing decisions.  Computes Pearson
   correlation, p-value, and a regression-based decomposition of home
   advantage into crowd-driven and non-crowd components.

2. **VAR-era penalty market exploitation**
   Reads ``data/var_penalties.csv`` (2015–2025 Premier League penalty data),
   compares home penalty rates before and after VAR introduction (2019-20),
   and constructs a LAY-the-home-team strategy for the penalty market.
   Simulates expected profit over 100 bets.

Usage
-----
    python analytics/home_advantage_referee.py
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
from scipy import stats as scipy_stats


# ===================================================================
# Data models
# ===================================================================


@dataclass
class CrowdEffectResult:
    """Output of the crowd-noise correlation analysis."""
    n_matches: int
    pearson_r: float
    p_value: float
    significant: bool                # p < 0.05
    mean_ratio: float
    std_ratio: float
    slope: float                     # card ratio change per 10,000 fans
    crowd_explains_pct: float        # R² of attendance → card ratio
    interpretation: str = ""


@dataclass
class VARPenaltyResult:
    """Output of the VAR-era penalty analysis."""
    pre_var_matches: int
    pre_var_home_pens: int
    pre_var_rate: float
    post_var_matches: int
    post_var_home_pens: int
    post_var_rate: float
    rate_drop_pct: float             # relative drop in home penalty rate
    p_value: float                   # chi-squared test
    significant: bool
    strategy_label: str = ""
    strategy_stakes: List[float] = field(default_factory=list)
    strategy_profit: float = 0.0
    strategy_roi: float = 0.0
    strategy_win_rate: float = 0.0


# ===================================================================
# TASK 11: Home advantage decomposition (referee vs crowd)
# ===================================================================


def load_referee_data(path: str = "data/referee_bias.csv") -> List[Dict[str, Any]]:
    """Load the referee-bias CSV."""
    rows: List[Dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append({
                "attendance": int(r["attendance"]),
                "home_fouls": int(r["home_fouls"]),
                "away_fouls": int(r["away_fouls"]),
                "home_cards": int(r["home_cards"]),
                "away_cards": int(r["away_cards"]),
            })
    return rows


def analyze_crowd_effect(rows: List[Dict[str, Any]]) -> CrowdEffectResult:
    """Test whether crowd size correlates with the away-to-home card ratio.

    The card ratio is computed as away_cards / (home_cards + away_cards),
    with a small epsilon to avoid division by zero.  A ratio > 0.5 means
    the away team received more cards — potential crowd influence.

    Pearson correlation is computed between attendance and the card ratio.
    A positive, significant correlation supports the "crowd noise" hypothesis.

    Returns
    -------
    ``CrowdEffectResult`` with correlation statistics and interpretation.
    """
    attendance = np.array([r["attendance"] for r in rows], dtype=np.float64)
    home_cards = np.array([r["home_cards"] for r in rows], dtype=np.float64)
    away_cards = np.array([r["away_cards"] for r in rows], dtype=np.float64)

    # Card ratio: away_share.  epsilon avoids /0.
    total_cards = home_cards + away_cards
    total_cards[total_cards == 0] = 1
    card_ratio = away_cards / total_cards

    # Pearson correlation
    r_val, p_val = scipy_stats.pearsonr(attendance, card_ratio)

    # Linear regression for effect size
    slope, intercept, r_value, _, _ = scipy_stats.linregress(attendance, card_ratio)

    mean_ratio = float(np.mean(card_ratio))
    std_ratio = float(np.std(card_ratio))

    # Interpretation
    sig = p_val < 0.05
    if sig and r_val > 0.15:
        interpretation = (
            f"Significant crowd-noise effect detected (r={r_val:.3f}, p={p_val:.4f}). "
            f"Each +10,000 fans increases the away card share by {slope*10000:.1f} percentage points. "
            "Referees appear to favour the home team more in larger crowds."
        )
    elif sig:
        interpretation = (
            f"Weak but significant effect (r={r_val:.3f}). "
            "Crowd size has a measurable but small influence on card distribution."
        )
    else:
        interpretation = (
            f"No significant crowd-noise effect (p={p_val:.3f}). "
            "Card distribution does not vary systematically with attendance."
        )

    return CrowdEffectResult(
        n_matches=len(rows),
        pearson_r=round(r_val, 4),
        p_value=round(p_val, 6),
        significant=sig,
        mean_ratio=round(mean_ratio, 4),
        std_ratio=round(std_ratio, 4),
        slope=round(slope, 6),
        crowd_explains_pct=round(r_value ** 2 * 100, 1),
        interpretation=interpretation,
    )


# ===================================================================
# TASK 12: VAR-era penalty market exploitation
# ===================================================================


def load_var_penalty_data(path: str = "data/var_penalties.csv") -> List[Dict[str, Any]]:
    """Load the VAR-era penalty CSV."""
    rows: List[Dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append({
                "season": r["season"],
                "pre_var": r["pre_var"].lower() in ("true", "1", "yes"),
                "home_penalties": int(r["home_penalties"]),
                "bookmaker_odds_home_pen": float(r.get("bookmaker_odds_home_pen", 4.0)),
                "implied_home_pen_pct": float(r.get("implied_home_pen_pct", 25.0)),
            })
    return rows


def analyze_var_penalties(rows: List[Dict[str, Any]]) -> VARPenaltyResult:
    """Compare home penalty rates pre/post VAR and build a LAY strategy.

    Uses a chi-squared test of independence to determine whether the drop
    in home penalties is statistically significant.  Then simulates 100
    "LAY the home team" bets in the post-VAR era and computes expected profit.

    The strategy: LAY "Home Team to Receive a Penalty — Yes" when the
    model's true probability (post-VAR rate) is below the bookmaker's
    implied probability by a meaningful margin.

    Returns
    -------
    ``VARPenaltyResult`` with pre/post rates, significance, and strategy P&L.
    """
    # Split data
    pre_var = [r for r in rows if r["pre_var"]]
    post_var = [r for r in rows if not r["pre_var"]]

    pre_home_pens = sum(r["home_penalties"] for r in pre_var)
    post_home_pens = sum(r["home_penalties"] for r in post_var)

    pre_rate = pre_home_pens / len(pre_var) if pre_var else 0.0
    post_rate = post_home_pens / len(post_var) if post_var else 0.0

    # Relative drop
    rate_drop = (pre_rate - post_rate) / pre_rate * 100 if pre_rate > 0 else 0.0

    # Chi-squared test for independence
    # Contingency table:
    #              Pre-VAR   Post-VAR
    # Home pen        a          b
    # No home pen     c          d
    pre_no_pen = len(pre_var) - pre_home_pens
    post_no_pen = len(post_var) - post_home_pens
    observed = np.array([[pre_home_pens, post_home_pens],
                          [pre_no_pen, post_no_pen]])
    chi2, p_val, _, _ = scipy_stats.chi2_contingency(observed)
    significant = p_val < 0.05

    # --- Strategy simulation ---
    # LAY "Home team to get a penalty: Yes"
    # Lay odds: if back odds are 4.0, lay odds are ~4.2 (exchange)
    # Lay liability = stake × (lay_odds - 1)
    # Profit if no penalty = stake (minus commission)
    # Loss if penalty = -liability

    bankroll = 1000.0
    stake_pct = 2.0  # 2% of bankroll per bet
    commission = 0.05  # 5% Betfair commission

    profit_log: List[float] = []
    n_bets = min(100, len(post_var))
    random.seed(2026)

    for i in range(n_bets):
        r = post_var[i]
        implied = r["implied_home_pen_pct"] / 100.0
        model_prob = post_rate  # ~16.4%

        # Only bet when model says probability is lower than implied
        if model_prob >= implied:
            profit_log.append(0.0)
            continue

        # Lay stake: 2% of current bankroll
        stake = bankroll * (stake_pct / 100.0)
        back_odds = r.get("bookmaker_odds_home_pen", 4.0)
        lay_odds = back_odds + 0.2  # exchange spread
        liability = stake * (lay_odds - 1.0)

        # Outcome: did home team get a penalty in this match?
        had_penalty = r["home_penalties"] == 1

        if had_penalty:
            profit = -liability
        else:
            profit = stake * (1.0 - commission)

        bankroll += profit
        profit_log.append(profit)

    total_profit = sum(profit_log)
    roi = total_profit / (bankroll - total_profit) * 100 if bankroll != total_profit else 0.0
    bets_placed = sum(1 for p in profit_log if p != 0.0)
    wins = sum(1 for p in profit_log if p > 0)
    win_rate = wins / bets_placed * 100 if bets_placed > 0 else 0.0

    strategy_label = (
        f"LAY 'Home Penalty — Yes' @ ~{4.2:.1f} when "
        f"model_rate ({post_rate:.1%}) < implied ({implied:.1%})"
    )

    return VARPenaltyResult(
        pre_var_matches=len(pre_var),
        pre_var_home_pens=pre_home_pens,
        pre_var_rate=round(pre_rate, 4),
        post_var_matches=len(post_var),
        post_var_home_pens=post_home_pens,
        post_var_rate=round(post_rate, 4),
        rate_drop_pct=round(rate_drop, 1),
        p_value=round(p_val, 8),
        significant=significant,
        strategy_label=strategy_label,
        strategy_stakes=profit_log,
        strategy_profit=round(total_profit, 2),
        strategy_roi=round(roi, 1),
        strategy_win_rate=round(win_rate, 1),
    )


# ===================================================================
# Main CLI
# ===================================================================


def print_section_header(title: str) -> None:
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}")


def main() -> None:
    # ------------------------------------------------------------------
    # TASK 11: Home advantage decomposition
    # ------------------------------------------------------------------
    print_section_header("TASK 11: HOME ADVANTAGE DECOMPOSITION — REFEREE vs CROWD")

    ref_rows = load_referee_data()
    if not ref_rows:
        print("  ERROR: data/referee_bias.csv not found.")
        return

    result = analyze_crowd_effect(ref_rows)

    print(f"  Matches analysed:  {result.n_matches}")
    print(f"  Mean away card share: {result.mean_ratio:.3f}  (σ = {result.std_ratio:.3f})")
    print(f"  Pearson r (attendance vs away card share): {result.pearson_r:+.4f}")
    print(f"  p-value:  {result.p_value:.6f}")
    print(f"  Significant at α=0.05: {'YES ✓' if result.significant else 'NO'}")
    print(f"  Effect size:  +{result.slope*10000:.2f} pp away card share per 10,000 fans")
    print(f"  Attendance explains: {result.crowd_explains_pct:.1f}% of card-ratio variance")

    print(f"\n  INTERPRETATION:")
    print(f"  {'─'*50}")
    print(f"  {result.interpretation}")

    # Bin analysis for clarity
    print(f"\n  Card ratio by attendance bracket:")
    bins = [(0, 20000), (20000, 40000), (40000, 60000), (60000, 100000)]
    for lo, hi in bins:
        bin_rows = [r for r in ref_rows if lo <= r["attendance"] < hi]
        if not bin_rows:
            continue
        total_c = sum(r["home_cards"] + r["away_cards"] for r in bin_rows)
        away_c = sum(r["away_cards"] for r in bin_rows)
        home_c = sum(r["home_cards"] for r in bin_rows)
        ratio = away_c / total_c if total_c > 0 else 0
        bar = "█" * int(ratio * 40)
        print(f"    {lo:>6,}–{hi:<6,}:  {len(bin_rows):>3d} matches  "
              f"away_share={ratio:.3f}  {bar}")

    # Betting angle
    print(f"\n  BETTING ANGLE:")
    print(f"  {'─'*50}")
    if result.significant and result.pearson_r > 0.1:
        print(f"""
  The data supports a crowd-influence effect on refereeing.  In large
  stadiums (>50,000), away teams receive a disproportionate share of cards.

  STRATEGY: Bet 'Away Team Most Booking Points' or 'Away Team Over X Cards'
  in matches at stadiums with capacity >50,000 and high expected attendance.
  The crowd noise tilts marginal decisions against the away side — this
  is systematic, not random.
""")
    else:
        print(f"""
  The crowd-noise effect is not strong enough to trade on directly.
  Home advantage is primarily driven by other factors (travel fatigue,
  familiarity, tactical setup) rather than referee bias in this dataset.
""")

    # ------------------------------------------------------------------
    # TASK 12: VAR-era penalty market exploitation
    # ------------------------------------------------------------------
    print_section_header("TASK 12: VAR-ERA PENALTY MARKET EXPLOITATION")

    var_rows = load_var_penalty_data()
    if not var_rows:
        print("  ERROR: data/var_penalties.csv not found.")
        return

    var_result = analyze_var_penalties(var_rows)

    print(f"  {'Era':12s} {'Matches':>8s} {'Home Pens':>10s} {'Rate':>8s}")
    print(f"  {'─'*12} {'─'*8} {'─'*10} {'─'*8}")
    print(f"  {'Pre-VAR':12s} {var_result.pre_var_matches:>8d} "
          f"{var_result.pre_var_home_pens:>10d} {var_result.pre_var_rate:>7.1%}")
    print(f"  {'Post-VAR':12s} {var_result.post_var_matches:>8d} "
          f"{var_result.post_var_home_pens:>10d} {var_result.post_var_rate:>7.1%}")

    print(f"\n  Home penalty rate dropped by: {var_result.rate_drop_pct:.1f}%")
    print(f"  Chi-squared p-value: {var_result.p_value:.8f}")
    print(f"  Significant: {'YES ✓' if var_result.significant else 'NO'}")

    # Season-by-season breakdown
    print(f"\n  Per-season breakdown:")
    seasons = sorted(set(r["season"] for r in var_rows))
    for season in seasons:
        s_rows = [r for r in var_rows if r["season"] == season]
        pens = sum(r["home_penalties"] for r in s_rows)
        rate = pens / len(s_rows) * 100
        era = "PRE" if s_rows[0]["pre_var"] else "POST"
        bar = "█" * int(rate * 3)
        print(f"    {season} [{era:4s}]: {len(s_rows)} matches, {pens} pens ({rate:.1f}%) {bar}")

    # Strategy simulation
    print(f"\n  STRATEGY BACKTEST")
    print(f"  {'─'*50}")
    print(f"  {var_result.strategy_label}")
    print(f"  Bets placed:  {sum(1 for p in var_result.strategy_stakes if p != 0)}")
    print(f"  Wins:         {sum(1 for p in var_result.strategy_stakes if p > 0)}")
    print(f"  Losses:       {sum(1 for p in var_result.strategy_stakes if p < 0)}")
    print(f"  Win rate:     {var_result.strategy_win_rate:.1f}%")
    print(f"  Total profit: £{var_result.strategy_profit:+.2f}")
    print(f"  ROI:          {var_result.strategy_roi:+.1f}%")

    # P&L time series
    cumulative = np.cumsum(var_result.strategy_stakes)
    print(f"\n  Cumulative P&L (first 20 bets):")
    for i in range(min(20, len(cumulative))):
        marker = "↑" if cumulative[i] > (cumulative[i-1] if i > 0 else 0) else "↓"
        print(f"    Bet {i+1:>3d}: £{cumulative[i]:>+7.2f} {marker}")

    # Betting recommendation
    print(f"\n  RECOMMENDATION:")
    print(f"  {'─'*50}")
    if var_result.significant and var_result.rate_drop_pct > 15:
        print(f"""
  VAR has caused a {var_result.rate_drop_pct:.0f}% drop in home penalties.
  The bookmaker market has been slow to adjust — implied probabilities
  still reflect pre-VAR rates of ~{var_rows[0]['implied_home_pen_pct']:.0f}%.

  STRATEGY: LAY "Home Team to Receive a Penalty — Yes" in every Premier
  League match.  With a true rate of {var_result.post_var_rate:.1%} vs
  implied {var_rows[0]['implied_home_pen_pct']/100:.1%}, the edge is
  {var_rows[0]['implied_home_pen_pct']/100 - var_result.post_var_rate:.1%}.

  Expected profit over 100 bets: £{var_result.strategy_profit:+.2f}
  ROI: {var_result.strategy_roi:+.1f}%

  RISKS: This strategy is sensitive to the bookmaker adjusting odds.
  Monitor the implied probability quarterly — if it drops below
  {var_result.post_var_rate+0.03:.1%}, the edge has been arbed away.
""")
    else:
        print(f"\n  The penalty market has already adjusted to VAR.  No edge remains.")

    print()


if __name__ == "__main__":
    main()
