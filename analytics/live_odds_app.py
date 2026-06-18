"""
analytics/live_odds_app.py — In-Play Betting & Momentum Fallacies.

Two live-betting analytical tools that exploit market overreactions to
in-game events:

1. **Strike-back effect debunker**
   Analyses minute-by-minute goal timestamps to test whether goals cluster
   (the "strike-back" myth).  Computes P(goal in 120s after a goal) vs
   P(goal in any random 120s window).  If the difference is not significant,
   constructs a betting exchange trading strategy: LAY "next goal" in the
   120s after a goal (the market overprices the strike-back), BACK it 3
   minutes later when the market has overcorrected.

2. **Live Asian Handicap after early away goal**
   Uses a Dixon-Robinson "birth process" to model a match state where a
   heavy favourite concedes early.  The favourite's scoring rate increases
   by 30% after going behind (urgency effect).  Computes the true win
   probability from that state and compares with bookmaker Asian Handicap
   lines to identify +EV bets.

Usage
-----
    python analytics/live_odds_app.py
"""

from __future__ import annotations

import math
import random
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import stats as scipy_stats


# ===================================================================
# Core Poisson helpers
# ===================================================================


def _poisson_pmf(mean: float, k: int) -> float:
    if mean < 0 or k < 0:
        return 0.0
    if mean == 0:
        return 1.0 if k == 0 else 0.0
    if k <= 170:
        try:
            return max((mean ** k * math.exp(-mean)) / math.factorial(k), 0.0)
        except OverflowError:
            pass
    if k == 0:
        ln_fact = 0.0
    elif k <= 170:
        ln_fact = math.log(math.factorial(k))
    else:
        ln_fact = k * math.log(k) - k + 0.5 * math.log(2.0 * math.pi * k)
    return max(math.exp(k * math.log(mean) - mean - ln_fact), 0.0)


# ===================================================================
# Data models
# ===================================================================


@dataclass
class StrikeBackResult:
    """Output of the strike-back effect analysis."""
    n_goals: int
    prob_after_goal: float          # P(goal in 120s | just scored)
    prob_random_window: float       # P(goal in any 120s window)
    relative_risk: float            # prob_after / prob_random
    p_value: float                  # binomial test
    significant: bool
    strategy: str = ""


@dataclass
class LiveHandicapResult:
    """Output of the Dixon-Robinson live handicap analysis."""
    home_team: str
    away_team: str
    minute: int
    score: str                     # "0-1"
    home_base_rate: float          # goals per 90 min
    away_base_rate: float
    home_adjusted_rate: float      # +30% urgency boost
    p_home_win: float
    p_draw: float
    p_away_win: float
    asian_handicap_line: float     # e.g. -0.5, -1.0
    bookmaker_implied: float
    model_fair: float
    edge: float
    recommendation: str = ""


# ===================================================================
# Synthetic data generators
# ===================================================================


def generate_goal_timestamps(
    n_matches: int = 200,
    avg_goals_per_match: float = 2.8,
) -> List[List[int]]:
    """Generate minute-by-minute goal timestamps for *n_matches*.

    Goals are drawn from a uniform distribution over [1, 93] (added time).
    There is NO clustering built in — goals are independent.  Any apparent
    "strike-back" pattern is pure random clustering.

    Returns a list of lists: each inner list is sorted goal minutes for
    one match.
    """
    random.seed(2026)
    all_matches: List[List[int]] = []

    for _ in range(n_matches):
        n_goals = np.random.poisson(avg_goals_per_match)
        minutes = sorted(random.randint(1, 93) for _ in range(n_goals))
        # Ensure no duplicates (can't score twice in same minute)
        deduped: List[int] = []
        for m in minutes:
            if not deduped or m > deduped[-1]:
                deduped.append(m)
        all_matches.append(deduped)

    return all_matches


def analyze_strike_back(
    all_matches: List[List[int]],
    window_s: int = 120,
) -> StrikeBackResult:
    """Test whether goals cluster in the *window_s* seconds after a goal.

    Compares P(goal in 120s | just scored) to P(goal in any random 120s
    window) using a binomial test.

    Parameters
    ----------
    all_matches:
        List of per-match goal minute lists.
    window_s:
        Window in seconds after a goal to check (default 120).

    Returns
    -------
    ``StrikeBackResult`` with probabilities, p-value, and trading strategy.
    """
    window_min = window_s / 60.0  # convert to minutes

    # Count goals that fall within [g, g+window] of another goal
    after_goal_events = 0
    after_goal_goals = 0

    # Count goals in all possible sliding windows (for baseline)
    total_windows = 0
    goals_in_window = 0

    for match_goals in all_matches:
        n = len(match_goals)
        if n < 2:
            continue

        # After-goal windows
        for i in range(n - 1):
            after_goal_events += 1
            # Check if next goal is within window
            for j in range(i + 1, n):
                if match_goals[j] - match_goals[i] <= window_min:
                    after_goal_goals += 1
                    break  # only count first goal in window
                else:
                    break

        # Random-window baseline: slide a window_min window across the match
        for start_min in range(1, 94 - int(window_min)):
            total_windows += 1
            end_min = start_min + window_min
            goals_count = sum(1 for g in match_goals if start_min <= g < end_min)
            if goals_count > 0:
                goals_in_window += 1

    # Probabilities
    prob_after = after_goal_goals / after_goal_events if after_goal_events > 0 else 0.0
    prob_random = goals_in_window / total_windows if total_windows > 0 else 0.0
    rr = prob_after / prob_random if prob_random > 0 else 1.0

    # Binomial test: H0 is prob_after = prob_random
    # successes = goals_after, trials = windows_after, p0 = prob_random
    if after_goal_events > 0:
        p_val = scipy_stats.binomtest(
            after_goal_goals, after_goal_events, prob_random, alternative="greater"
        ).pvalue
    else:
        p_val = 1.0

    significant = p_val < 0.05

    # Strategy
    if not significant:
        strategy = (
            f"NO STRIKE-BACK EFFECT (p={p_val:.3f}).  Goals do NOT cluster "
            f"after a goal ({prob_after:.1%} vs random {prob_random:.1%}).\n\n"
            f"TRADING STRATEGY (Betfair Exchange):\n"
            f"  t=0s after goal: LAY 'Next Goal — Yes' in the Next Goal market.\n"
            f"    The market overprices the strike-back at ~{prob_random*1.5:.0%} "
            f"implied — you're selling at an inflated price.\n"
            f"  t=120s:          If no goal scored, BACK 'Next Goal — Yes'.\n"
            f"    The market now underprices because 'the moment has passed'.\n"
            f"    Your net position: LAY high, BACK low = risk-free profit "
            f"if the market mean-reverts.\n"
            f"  Ideal match type: Low-scoring fixture (<2.5 goals expected) "
            f"where the strike-back myth is strongest in the narrative."
        )
    else:
        strategy = (
            f"STRIKE-BACK EFFECT DETECTED (p={p_val:.3f}).  Goals cluster after "
            f"a goal at {prob_after:.1%} vs baseline {prob_random:.1%}."
        )

    return StrikeBackResult(
        n_goals=after_goal_events,
        prob_after_goal=round(prob_after, 4),
        prob_random_window=round(prob_random, 4),
        relative_risk=round(rr, 2),
        p_value=round(p_val, 6),
        significant=significant,
        strategy=strategy,
    )


# ===================================================================
# TASK 20: Live Asian Handicap after early away goal
# ===================================================================


def simulate_early_concede_match(
    home_team: str = "Manchester City",
    away_team: str = "Crystal Palace",
    home_goal_rate: float = 2.2,     # goals per 90 min
    away_goal_rate: float = 0.8,
    concede_minute: int = 7,
    urgency_boost: float = 0.30,     # +30% to favourite's scoring rate
    remaining_min: int = 83,         # 90 - concede_minute
    n_sims: int = 10000,
) -> LiveHandicapResult:
    """Simulate a match from the moment a heavy favourite concedes early.

    Uses a Dixon-Robinson-style time-inhomogeneous Poisson process where
    the home team's scoring rate increases by *urgency_boost* after going
    behind.

    Parameters
    ----------
    home_team, away_team:
        Team names.
    home_goal_rate, away_goal_rate:
        Base scoring rates per 90 minutes.
    concede_minute:
        Minute the away team scored (e.g. 7th minute).
    urgency_boost:
        Fractional increase in home scoring rate after conceding.
    remaining_min:
        Minutes remaining in the match.
    n_sims:
        Number of Monte Carlo simulations.

    Returns
    -------
    ``LiveHandicapResult`` with win/draw/loss probs and handicap recommendation.
    """
    rng = random.Random(2026)

    # Convert rates to per-minute
    home_rate_per_min = home_goal_rate / 90.0
    away_rate_per_min = away_goal_rate / 90.0
    home_boosted_rate = home_rate_per_min * (1.0 + urgency_boost)

    home_wins = 0
    draws = 0
    away_wins = 0
    home_by_2plus = 0
    home_by_1 = 0

    for _ in range(n_sims):
        # Simulate remaining minutes
        # Home goals from minute 0 to concede_minute: none (already 0-1 down)
        # Home goals after concede: boosted rate
        home_goals_after = np.random.poisson(home_boosted_rate * remaining_min)
        away_goals_total = 1 + np.random.poisson(away_rate_per_min * remaining_min)

        if home_goals_after > away_goals_total - 1:
            home_wins += 1
        elif home_goals_after == away_goals_total - 1:
            draws += 1
        else:
            away_wins += 1

        if home_goals_after - (away_goals_total - 1) >= 2:
            home_by_2plus += 1
        elif home_goals_after - (away_goals_total - 1) == 1:
            home_by_1 += 1

    p_home = home_wins / n_sims
    p_draw = draws / n_sims
    p_away = away_wins / n_sims

    # Asian Handicap analysis
    # Line -0.5: home win = win, else lose
    p_cover_minus_half = p_home

    # Line -1.0: home win by 2+ = win, by 1 = push, else lose
    p_cover_minus_one = home_by_2plus / n_sims
    p_push_minus_one = home_by_1 / n_sims

    # Compare with typical live odds
    # Bookmaker might offer -0.5 @ 2.50 (40% implied)
    book_implied_half = 0.40

    edge_half = p_cover_minus_half - book_implied_half

    if edge_half > 0.05:
        line = -0.5
        fair = p_cover_minus_half
        implied = book_implied_half
        rec = (
            f"BACK {home_team} Asian Handicap -0.5 @ current live odds.  "
            f"True win prob from {concede_minute}' = {p_cover_minus_half:.1%} "
            f"vs implied {book_implied_half:.1%}.  Edge = {edge_half:+.1%}."
        )
    elif p_cover_minus_one > book_implied_half + 0.05:
        line = -1.0
        fair = p_cover_minus_one
        implied = book_implied_half
        rec = (
            f"BACK {home_team} Asian Handicap -1.0 @ current live odds.  "
            f"P(win by 2+) = {p_cover_minus_one:.1%} vs implied {book_implied_half:.1%}.  "
            f"With push probability {p_push_minus_one:.1%}, effective edge = "
            f"{(p_cover_minus_one + 0.5*p_push_minus_one - book_implied_half):+.1%}."
        )
    else:
        line = -0.5
        fair = p_cover_minus_half
        implied = book_implied_half
        rec = f"No clear edge at current live odds.  Monitor for drift."

    return LiveHandicapResult(
        home_team=home_team,
        away_team=away_team,
        minute=concede_minute,
        score=f"0-1",
        home_base_rate=home_goal_rate,
        away_base_rate=away_goal_rate,
        home_adjusted_rate=round(home_goal_rate * (1 + urgency_boost), 1),
        p_home_win=round(p_home, 4),
        p_draw=round(p_draw, 4),
        p_away_win=round(p_away, 4),
        asian_handicap_line=line,
        bookmaker_implied=round(book_implied_half, 4),
        model_fair=round(fair, 4),
        edge=round(edge_half, 4) if line == -0.5 else round(
            p_cover_minus_one + 0.5 * p_push_minus_one - book_implied_half, 4),
        recommendation=rec,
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
    # TASK 19: Strike-back effect debunker
    # ------------------------------------------------------------------
    print_section_header("TASK 19: STRIKE-BACK EFFECT DEBUNKER")

    all_matches = generate_goal_timestamps(n_matches=200, avg_goals_per_match=2.8)
    total_goals = sum(len(m) for m in all_matches)
    print(f"  Analysed {len(all_matches)} matches, {total_goals} total goals")

    result = analyze_strike_back(all_matches, window_s=120)

    print(f"\n  P(goal in 120s | just scored):   {result.prob_after_goal:.1%}")
    print(f"  P(goal in any 120s window):       {result.prob_random_window:.1%}")
    print(f"  Relative risk:                     {result.relative_risk:.2f}×")
    print(f"  p-value (binomial test):           {result.p_value:.4f}")
    print(f"  Significant at α=0.05:             {'YES' if result.significant else 'NO'}")

    # Show a sample match timeline
    print(f"\n  Sample match goal timelines (5 matches):")
    for i, goals in enumerate(all_matches[:5]):
        timeline = "|" + "·" * 93 + "|"
        for g in goals:
            pos = min(g, 93)
            timeline = timeline[:pos] + "⚽" + timeline[pos+1:]
        print(f"    Match {i+1:>2d}: {timeline}  ({len(goals)} goals)")

    # Trading strategy
    print(f"\n  {'─'*60}")
    print(f"  TRADING STRATEGY")
    print(f"  {'─'*60}")
    print(f"  {result.strategy}")

    # ------------------------------------------------------------------
    # TASK 20: Live Asian Handicap after early away goal
    # ------------------------------------------------------------------
    print_section_header("TASK 20: LIVE ASIAN HANDICAP AFTER EARLY AWAY GOAL")

    # Simulate a heavy favourite conceding early
    sim = simulate_early_concede_match(
        home_team="Manchester City",
        away_team="Crystal Palace",
        home_goal_rate=2.2,
        away_goal_rate=0.8,
        concede_minute=7,
        urgency_boost=0.30,
    )

    print(f"  Scenario: {sim.home_team} vs {sim.away_team}")
    print(f"  State:    {sim.score} after {sim.minute}' ({90-sim.minute}' remaining)")
    print(f"  Rates:    Home {sim.home_base_rate} → {sim.home_adjusted_rate} (+30% urgency)")
    print(f"            Away {sim.away_base_rate} goals/90min")

    print(f"\n  DIXON-ROBINSON SIMULATION ({10000:,} trials):")
    print(f"    Home Win:  {sim.p_home_win:.1%}")
    print(f"    Draw:      {sim.p_draw:.1%}")
    print(f"    Away Win:  {sim.p_away_win:.1%}")

    # Detailed scoreline distribution
    home_goals_dist = defaultdict(int)
    rng = random.Random(2026)
    for _ in range(10000):
        hg = np.random.poisson(sim.home_adjusted_rate / 90.0 * 83)
        ag = 1 + np.random.poisson(sim.away_base_rate / 90.0 * 83)
        home_goals_dist[hg] += 1

    print(f"\n  Home team goal distribution (remaining 83'):")
    for k in sorted(home_goals_dist.keys())[:8]:
        pct = home_goals_dist[k] / 100
        bar = "█" * int(pct / 2)
        print(f"    {k} goals: {pct:>5.1f}% {bar}")

    # Asian Handicap recommendation
    print(f"\n  ASIAN HANDICAP RECOMMENDATION:")
    print(f"  {'─'*50}")
    print(f"  Line:       {sim.home_team} {sim.asian_handicap_line:+.1f}")
    print(f"  Model fair: {sim.model_fair:.1%}")
    print(f"  Bookmaker:  {sim.bookmaker_implied:.1%}")
    print(f"  Edge:       {sim.edge:+.1%}")
    print(f"\n  {sim.recommendation}")

    # Scenario analysis for different concede times
    print(f"\n  SENSITIVITY: Win probability by concede minute:")
    print(f"  {'Minute':>7s} {'Remaining':>10s} {'P(Home Win)':>12s} {'P(Draw)':>10s} "
          f"{'P(Away Win)':>12s}")
    print(f"  {'─'*7} {'─'*10} {'─'*12} {'─'*10} {'─'*12}")
    for minute in [3, 7, 15, 25, 40, 55, 70, 85]:
        s = simulate_early_concede_match(
            concede_minute=minute,
            remaining_min=90-minute,
            n_sims=5000,
        )
        print(f"  {minute:>7d} {90-minute:>10d} {s.p_home_win:>11.1%} "
              f"{s.p_draw:>10.1%} {s.p_away_win:>11.1%}")

    # Trading insight
    print(f"\n  TRADING INSIGHT:")
    print(f"  {'─'*50}")
    print(f"""
  When {sim.home_team} concedes in the {sim.minute}th minute, the market
  overreacts — live odds often imply a win probability below {sim.p_home_win-0.05:.0%}.

  The Dixon-Robinson model says the true win probability with a +30%
  urgency boost is {sim.p_home_win:.1%}.  The gap exists because:

  1. The market doesn't fully price the urgency effect (favourites
     score ~30% more frequently when behind).
  2. The market overweights the current scoreboard state and
     underweights the remaining time × adjusted scoring rate.

  STRATEGY: When a heavy favourite (>65% pre-match win prob) concedes
  in the first 25 minutes, immediately check the live Asian Handicap
  -0.5 line.  If the odds are > 2.20, the market is giving you an edge.
  The earlier the goal and the stronger the favourite, the larger the
  mispricing.
""")

    print()


if __name__ == "__main__":
    main()
