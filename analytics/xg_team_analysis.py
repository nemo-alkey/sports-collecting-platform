"""
analytics/xg_team_analysis.py — Expected Points (xPTS) model & futures 'short'
detector.

Two betting-analytics tools for identifying regression candidates through
expected goals:

1. **Expected Points (xPTS) model**
   Calculates xPTS from xG difference over a 38-match season for each team.
   Compares xPTS to actual points, flags the largest over-performer and
   under-performer, and simulates their next 5 matches using Poisson
   distributions to predict likely point returns and regression.

2. **Season-long futures 'short' detector**
   Identifies "paper tiger" teams: those sitting in the top 4 by actual
   points but whose underlying xG difference ranks outside the top 6.
   These teams are running hot on variance and are primed to fall out of
   the top 4.  Recommends LAY odds in the "To Finish Top 4" market.

Usage
-----
    python analytics/xg_team_analysis.py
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


def _draw_poisson(lam: float, rng: random.Random) -> int:
    u = rng.random()
    cum = 0.0
    for k in range(20):
        cum += _poisson_pmf(lam, k)
        if u <= cum:
            return k
    return 20


# ===================================================================
# Data models
# ===================================================================


@dataclass
class TeamXPTStats:
    """One team's xPTS analysis."""
    team: str
    matches: int = 0
    goals_for: float = 0.0
    goals_against: float = 0.0
    xg_for: float = 0.0
    xg_against: float = 0.0
    xg_diff: float = 0.0
    xpts: float = 0.0
    actual_points: int = 0
    points_delta: float = 0.0        # actual - xPTS
    verdict: str = ""
    next5_sim_points: float = 0.0
    next5_sim_results: List[str] = field(default_factory=list)


@dataclass
class PaperTiger:
    """A top-4 team with weak underlying xG metrics."""
    team: str
    actual_position: int
    actual_points: int
    xg_diff: float
    xg_diff_rank: int
    xpts: float
    xpts_rank: int
    gap_to_5th: int                   # points above 5th place
    verdict: str = ""
    recommended_lay_odds: str = ""


# ===================================================================
# Synthetic data generator
# ===================================================================


def generate_season_data() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Generate a synthetic 38-match season for 20 Premier League-style teams.

    Returns (match_list, team_strength_dict).
    Each team has an attacking strength α and defensive strength β.
    Home advantage γ is applied.
    """
    random.seed(2026)

    teams = [
        ("Manchester City",      1.80, 0.60),   # name, attack, defence
        ("Liverpool",            1.65, 0.65),
        ("Arsenal",              1.50, 0.70),
        ("Manchester United",    1.00, 1.05),   # weak xG, paper tiger candidate
        ("Chelsea",              1.30, 0.78),   # strong xG, bad finishing luck
        ("Newcastle United",     0.95, 1.00),   # moderate xG, paper tiger candidate
        ("Tottenham",            1.05, 0.90),
        ("Aston Villa",          0.95, 0.95),
        ("Brighton",             0.90, 0.92),
        ("West Ham United",      0.85, 0.98),
        ("Crystal Palace",       0.80, 1.00),
        ("Fulham",               0.78, 1.02),
        ("Brentford",            0.75, 1.05),
        ("Wolves",               0.72, 1.08),
        ("Everton",              0.70, 1.10),
        ("Bournemouth",          0.65, 1.15),
        ("Nottingham Forest",    0.60, 1.20),
        ("Leeds United",         0.58, 1.22),
        ("Leicester City",       0.55, 1.25),
        ("Southampton",          0.50, 1.30),
    ]

    # Engineered: Chelsea has good xG but bad finishing luck (= paper tiger)
    # Brighton has great xG but mid-table points (= under-performer)
    # Manchester United has poor xG but good results (= over-performer)

    strength = {name: {"att": att, "def": df} for name, att, df in teams}
    matches: List[Dict[str, Any]] = []
    team_stats: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "goals_for": 0.0, "goals_against": 0.0,
        "xg_for": 0.0, "xg_against": 0.0,
        "points": 0, "matches": 0,
    })

    for home_i in range(20):
        for away_i in range(20):
            if home_i == away_i:
                continue
            home_name = teams[home_i][0]
            away_name = teams[away_i][0]
            home_att = teams[home_i][1]
            home_def = teams[home_i][2]
            away_att = teams[away_i][1]
            away_def = teams[away_i][2]

            # Expected goals
            home_xg = home_att * away_def * 1.25  # HFA +25%
            away_xg = away_att * home_def

            # Simulate actual goals with noise
            home_goals = _draw_poisson(home_xg, random.Random(random.randint(1, 99999)))
            away_goals = _draw_poisson(away_xg, random.Random(random.randint(1, 99999)))

            # Engineer good finishing luck for Man United (paper tiger:
            # poor xG but lots of points, sitting in top 4)
            if home_name == "Manchester United":
                home_goals += 1 if random.random() < 0.4 else 0
            if away_name == "Manchester United":
                away_goals += 1 if random.random() < 0.4 else 0

            # Engineer bad finishing luck for Chelsea (good xG, poor points)
            if home_name == "Chelsea":
                home_goals = max(0, home_goals - (1 if random.random() < 0.35 else 0))
            if away_name == "Chelsea":
                away_goals = max(0, away_goals - (1 if random.random() < 0.35 else 0))

            # Engineer good finishing luck for Newcastle (paper tiger #2)
            if home_name == "Newcastle United":
                home_goals += 1 if random.random() < 0.35 else 0
            if away_name == "Newcastle United":
                away_goals += 1 if random.random() < 0.35 else 0

            # Points
            if home_goals > away_goals:
                home_pts, away_pts = 3, 0
            elif home_goals == away_goals:
                home_pts, away_pts = 1, 1
            else:
                home_pts, away_pts = 0, 3

            matches.append({
                "home_team": home_name, "away_team": away_name,
                "home_goals": home_goals, "away_goals": away_goals,
                "home_xg": round(home_xg, 2), "away_xg": round(away_xg, 2),
                "home_points": home_pts, "away_points": away_pts,
            })

            team_stats[home_name]["goals_for"] += home_goals
            team_stats[home_name]["goals_against"] += away_goals
            team_stats[home_name]["xg_for"] += home_xg
            team_stats[home_name]["xg_against"] += away_xg
            team_stats[home_name]["points"] += home_pts
            team_stats[home_name]["matches"] += 1

            team_stats[away_name]["goals_for"] += away_goals
            team_stats[away_name]["goals_against"] += home_goals
            team_stats[away_name]["xg_for"] += away_xg
            team_stats[away_name]["xg_against"] += home_xg
            team_stats[away_name]["points"] += away_pts
            team_stats[away_name]["matches"] += 1

    return matches, dict(team_stats)


# ===================================================================
# TASK 13: xPTS model
# ===================================================================


def xg_to_xpts(xg_diff_per_match: float) -> float:
    """Convert xG difference per match to expected points.

    Based on the empirical relationship: P(win) increases with xG
    difference, P(draw) peaks near zero.

    Simplified model:
      xPTS = 3 * P(win) + 1 * P(draw)
    where P(win) and P(draw) are estimated from xG difference using
    a logistic transformation calibrated to Premier League data.
    """
    # Calibrated to Premier League: xG_diff of +1.0 → ~2.4 pts/game
    # P(win) ≈ 1 / (1 + exp(-2.0 * xg_diff))
    # P(draw) ≈ 0.26 * exp(-2.0 * |xg_diff|)  (peaks at 0)
    p_win = 1.0 / (1.0 + math.exp(-2.0 * xg_diff_per_match))
    p_draw = 0.26 * math.exp(-2.0 * abs(xg_diff_per_match))

    # Ensure probabilities sum to ≤ 1
    p_loss = 1.0 - p_win - p_draw
    if p_loss < 0:
        p_draw = max(0, 1.0 - p_win)
        p_loss = 1.0 - p_win - p_draw

    return 3.0 * p_win + 1.0 * p_draw


def calculate_xpts(
    team_stats: Dict[str, Dict[str, Any]],
    n_matches: int = 38,
) -> List[TeamXPTStats]:
    """Compute xPTS for each team from xG data.

    Parameters
    ----------
    team_stats:
        Dict mapping team_name → {"xg_for", "xg_against", "goals_for",
        "goals_against", "points", "matches"}.
    n_matches:
        Expected matches per team (default 38).

    Returns
    -------
    List of ``TeamXPTStats`` sorted by points_delta descending.
    """
    results: List[TeamXPTStats] = []

    for team, stats in team_stats.items():
        matches = stats["matches"]
        if matches == 0:
            continue

        xg_for = stats["xg_for"]
        xg_against = stats["xg_against"]
        xg_diff = xg_for - xg_against
        xg_diff_per = xg_diff / matches

        # Calculate xPTS
        total_xpts = 0.0
        for _ in range(matches):
            total_xpts += xg_to_xpts(xg_diff_per)

        actual = stats["points"]
        delta = actual - total_xpts

        # Verdict
        if delta > 5:
            verdict = "OVER-PERFORMER — points exceed xPTS by >5; expect regression"
        elif delta < -5:
            verdict = "UNDER-PERFORMER — points below xPTS by >5; expect improvement"
        elif abs(delta) <= 3:
            verdict = "IN-LINE — performance matches xPTS expectation"
        else:
            verdict = "MARGINAL — small deviation from xPTS"

        results.append(TeamXPTStats(
            team=team,
            matches=matches,
            goals_for=round(stats["goals_for"], 1),
            goals_against=round(stats["goals_against"], 1),
            xg_for=round(xg_for, 1),
            xg_against=round(xg_against, 1),
            xg_diff=round(xg_diff, 1),
            xpts=round(total_xpts, 1),
            actual_points=actual,
            points_delta=round(delta, 1),
            verdict=verdict,
        ))

    results.sort(key=lambda x: -x.points_delta)
    return results


def simulate_next_matches(
    team_stats: Dict[str, Dict[str, Any]],
    team_name: str,
    n_matches: int = 5,
    n_sims: int = 1000,
) -> Tuple[float, List[str]]:
    """Simulate the next *n_matches* for *team_name* using Poisson draws.

    Returns (expected_points, list_of_results_strings).
    """
    ts = team_stats.get(team_name)
    if not ts or ts["matches"] == 0:
        return 0.0, []

    # Estimated goal rates
    gf_rate = ts["goals_for"] / ts["matches"]
    ga_rate = ts["goals_against"] / ts["matches"]

    # Simulate against average opponent
    total_pts = 0.0
    rng = random.Random(2026)
    results_str: List[str] = []

    for _ in range(n_matches):
        sim_points = 0.0
        for _ in range(n_sims):
            g = _draw_poisson(gf_rate, rng)
            a = _draw_poisson(ga_rate, rng)
            if g > a:
                sim_points += 3
            elif g == a:
                sim_points += 1
        avg = sim_points / n_sims
        total_pts += avg

        if avg > 1.8:
            results_str.append("W")
        elif avg > 1.0:
            results_str.append("D")
        else:
            results_str.append("L")

    return round(total_pts, 1), results_str


# ===================================================================
# TASK 14: Paper tiger detector
# ===================================================================


def detect_paper_tigers(
    xpts_results: List[TeamXPTStats],
    top_n: int = 4,
    xg_rank_threshold: int = 6,
) -> List[PaperTiger]:
    """Find teams in the top *top_n* by actual points whose xG difference
    ranks outside the top *xg_rank_threshold*.

    Returns
    -------
    List of ``PaperTiger``, sorted by how extreme the mismatch is.
    """
    # Rank by actual points
    pts_sorted = sorted(xpts_results, key=lambda x: -x.actual_points)
    top4_by_pts = pts_sorted[:top_n]

    # Rank by xG difference
    xg_sorted = sorted(xpts_results, key=lambda x: -x.xg_diff)
    xg_ranks = {t.team: i + 1 for i, t in enumerate(xg_sorted)}

    # Rank by xPTS
    xpts_sorted = sorted(xpts_results, key=lambda x: -x.xpts)
    xpts_ranks = {t.team: i + 1 for i, t in enumerate(xpts_sorted)}

    # Find mismatches
    tigers: List[PaperTiger] = []
    fifth_place_pts = pts_sorted[top_n].actual_points if len(pts_sorted) > top_n else 0

    for t in top4_by_pts:
        xg_rank = xg_ranks.get(t.team, 99)
        if xg_rank <= xg_rank_threshold:
            continue  # xG supports the top-4 position

        xpts_rank = xpts_ranks.get(t.team, 99)
        gap = t.actual_points - fifth_place_pts

        # Recommended lay odds: based on gap
        if gap <= 2:
            lay_odds = "1.80 – 2.20"
            verdict = "TIGHT — small gap to 5th, high fall-out risk"
        elif gap <= 5:
            lay_odds = "1.50 – 1.80"
            verdict = "MODERATE — decent cushion but xG says vulnerable"
        else:
            lay_odds = "1.25 – 1.50"
            verdict = "POTENTIAL — large gap but xG suggests fragility"

        tigers.append(PaperTiger(
            team=t.team,
            actual_position=pts_sorted.index(t) + 1,
            actual_points=t.actual_points,
            xg_diff=t.xg_diff,
            xg_diff_rank=xg_rank,
            xpts=t.xpts,
            xpts_rank=xpts_rank,
            gap_to_5th=gap,
            verdict=verdict,
            recommended_lay_odds=lay_odds,
        ))

    tigers.sort(key=lambda x: x.xg_diff)
    return tigers


# ===================================================================
# Main CLI
# ===================================================================


def print_section_header(title: str) -> None:
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}")


def main() -> None:
    # Generate season data
    print("  Generating 38-match season for 20 teams …")
    matches, team_stats = generate_season_data()
    print(f"  Generated {len(matches)} matches, {len(team_stats)} teams")

    # ------------------------------------------------------------------
    # TASK 13: xPTS model
    # ------------------------------------------------------------------
    print_section_header("TASK 13: EXPECTED POINTS (xPTS) MODEL")

    xpts_results = calculate_xpts(team_stats)

    print(f"  {'Team':22s} {'M':>3s} {'GF':>5s} {'GA':>5s} "
          f"{'xGF':>6s} {'xGA':>6s} {'xGD':>7s} "
          f"{'xPTS':>6s} {'PTS':>5s} {'Δ':>6s}  Verdict")
    print(f"  {'─'*22} {'─'*3} {'─'*5} {'─'*5} {'─'*6} {'─'*6} {'─'*7} "
          f"{'─'*6} {'─'*5} {'─'*6}  {'─'*35}")

    for t in xpts_results:
        marker = ""
        if t.points_delta > 5:
            marker = "⚠ OVER"
        elif t.points_delta < -5:
            marker = "✅ UNDER"
        print(
            f"  {t.team:22s} {t.matches:>3d} {t.goals_for:>5.0f} {t.goals_against:>5.0f} "
            f"{t.xg_for:>6.1f} {t.xg_against:>6.1f} {t.xg_diff:>+7.1f} "
            f"{t.xpts:>6.1f} {t.actual_points:>5d} {t.points_delta:>+6.1f}  {marker}"
        )

    # Top over-performer and under-performer
    biggest_over = xpts_results[0]
    biggest_under = xpts_results[-1]

    print(f"\n  LARGEST OVER-PERFORMER: {biggest_over.team} "
          f"(Δ = {biggest_over.points_delta:+.1f})")
    print(f"  {biggest_over.verdict}")

    print(f"\n  LARGEST UNDER-PERFORMER: {biggest_under.team} "
          f"(Δ = {biggest_under.points_delta:+.1f})")
    print(f"  {biggest_under.verdict}")

    # Simulate next 5 matches for both
    for label, team_entry in [("OVER-PERFORMER", biggest_over),
                                ("UNDER-PERFORMER", biggest_under)]:
        pts, results = simulate_next_matches(team_stats, team_entry.team, n_matches=5)
        print(f"\n  {label}: {team_entry.team} — Next 5 matches (Poisson simulation):")
        print(f"    Predicted results: {' '.join(results)}")
        print(f"    Expected points:   {pts:.1f} from 5 games "
              f"({pts/15*100:.0f}% of maximum)")
        print(f"    xPTS per game:     {team_entry.xpts/team_entry.matches:.2f} "
              f"(season baseline)")

    # ------------------------------------------------------------------
    # TASK 14: Paper tiger detector
    # ------------------------------------------------------------------
    print_section_header("TASK 14: SEASON-LONG FUTURES 'SHORT' DETECTOR")

    tigers = detect_paper_tigers(xpts_results, xg_rank_threshold=5)

    if tigers:
        print(f"  {'Team':22s} {'Pos':>3s} {'PTS':>4s} {'xGD':>7s} "
              f"{'xGD Rk':>6s} {'xPTS':>6s} {'xPTS Rk':>7s} "
              f"{'Gap→5th':>8s}  Lay Odds Range")
        print(f"  {'─'*22} {'─'*3} {'─'*4} {'─'*7} {'─'*6} {'─'*6} {'─'*7} "
              f"{'─'*8}  {'─'*20}")

        for t in tigers:
            print(
                f"  {t.team:22s} {t.actual_position:>3d} {t.actual_points:>4d} "
                f"{t.xg_diff:>+7.1f} {t.xg_diff_rank:>6d} {t.xpts:>6.1f} "
                f"{t.xpts_rank:>7d} {t.gap_to_5th:>+8d}  {t.recommended_lay_odds}"
            )

        # Detailed report
        print(f"\n  DETAILED REPORT")
        print(f"  {'─'*50}")
        for t in tigers:
            print(f"""
  🔴 {t.team} — PAPER TIGER
  ┌─────────────────────────────────────────────────────────────
  │ Position:        {t.actual_position}th  (Top 4)
  │ Actual Points:   {t.actual_points}
  │ xG Difference:   {t.xg_diff:+.1f}  (ranks {t.xg_diff_rank}th in league)
  │ xPTS:            {t.xpts:.1f}  (ranks {t.xpts_rank}th in league)
  │ Gap to 5th:      {t.gap_to_5th} pts
  │
  │ VERDICT: {t.verdict}
  │
  │ WHY THEY WILL DROP OUT OF TOP 4:
  │ Their xG difference ranks only {t.xg_diff_rank}th — well outside the
  │ top 6.  They are collecting points that their underlying performance
  │ doesn't support.  Over a full 38-game season, this gap closes.
  │
  │ RECOMMENDED ACTION:
  │ LAY {t.team} in the "To Finish Top 4" market.
  │ Suggested lay odds: {t.recommended_lay_odds}
  │
  │ If the gap to 5th is tight (≤3 pts), make this a MAX STAKE lay.
  │ If the gap is wider, scale position size down and monitor for
  │ any improvement in xG metrics over the next 4–6 matches.
  └─────────────────────────────────────────────────────────────""")

        # Summary recommendation
        print(f"\n  SUMMARY — TOP 4 FUTURES MARKET")
        print(f"  {'─'*50}")
        for t in tigers:
            print(f"  LAY {t.team} @ {t.recommended_lay_odds} — "
                  f"xG rank {t.xg_diff_rank}th, xPTS rank {t.xpts_rank}th, "
                  f"gap to 5th = {t.gap_to_5th} pts")
    else:
        print(f"\n  No paper tigers detected — all top-4 teams have xG metrics "
              f"ranking inside the top 6.  The table reflects underlying performance.")

    print()


if __name__ == "__main__":
    main()
