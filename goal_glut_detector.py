"""
Goal Glut detector — Poisson variance analysis for Premier League teams.

For each team, computes the probability of scoring ≥ N goals in a rolling
5-match window given their season-average scoring rate λ.  Flags any team
where the observed streak is in the top 2% of unlikely outcomes — these are
random clusters (variance, not talent) and are prime regression candidates.

Usage
-----
    python goal_glut_detector.py
"""

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np


# ===================================================================
# Poisson PMF and CDF
# ===================================================================

def _poisson_pmf(lam: float, k: int) -> float:
    if lam < 0 or k < 0: return 0.0
    if lam == 0: return 1.0 if k == 0 else 0.0
    if k <= 170:
        try: return max((lam**k*math.exp(-lam))/math.factorial(k), 0.0)
        except OverflowError: pass
    ln_fact = (k*math.log(k)-k+0.5*math.log(2*math.pi*k)) if k>0 else 0.0
    return max(math.exp(k*math.log(lam)-lam-ln_fact), 0.0)

def _poisson_cdf(lam: float, k: int) -> float:
    return sum(_poisson_pmf(lam, i) for i in range(k+1))


# ===================================================================
# Data model
# ===================================================================

@dataclass
class GlutAlert:
    team: str
    season_lam: float          # season avg goals/game
    streak_goals: int           # goals in last 5
    expected_5: float           # lam × 5
    prob_at_least: float        # P(X ≥ streak_goals)
    percentile: float           # 100 - prob*100
    verdict: str                # HOT / NORMAL
    recommendation: str = ""


# ===================================================================
# Synthetic data
# ===================================================================

def generate_team_goal_histories() -> Dict[str, List[int]]:
    """Return {team: [goals_g1, goals_g2, ...]} for 20 PL teams, 12 matches each."""
    np.random.seed(2026)
    teams = {
        "Man City": 2.4, "Liverpool": 2.2, "Arsenal": 2.0,
        "Chelsea": 1.8, "Newcastle": 1.7, "Tottenham": 1.6,
        "Aston Villa": 1.5, "Brighton": 1.5, "West Ham": 1.4,
        "Crystal Palace": 1.3, "Fulham": 1.3, "Brentford": 1.4,
        "Wolves": 1.2, "Everton": 1.1, "Bournemouth": 1.2,
        "Nott'm Forest": 1.0, "Leeds": 1.1, "Leicester": 1.0,
        "Southampton": 0.9, "Burnley": 0.8,
    }
    histories: Dict[str, List[int]] = {}
    for team, lam in teams.items():
        goals = [np.random.poisson(lam) for _ in range(12)]
        # Inject a "goal glut" for one team
        if team == "Brentford":
            goals[-5:] = [4, 3, 3, 4, 2]  # 16 goals in 5 games vs expected ~7
        if team == "Chelsea":
            goals[-5:] = [0, 1, 1, 0, 0]  # 2 goals — cold streak
        histories[team] = goals
    return histories


# ===================================================================
# Detection logic
# ===================================================================

def detect_goal_gluts(
    histories: Dict[str, List[int]],
    window: int = 5,
    percentile_threshold: float = 98.0,
) -> List[GlutAlert]:
    """Flag teams whose recent goal output is in the top 2% of Poisson outcomes.

    Uses the team's baseline λ from matches BEFORE the window to avoid
    contamination — the streak itself shouldn't inflate its own benchmark.

    Returns alerts sorted by percentile descending (most extreme first).
    """
    alerts: List[GlutAlert] = []

    for team, goals in histories.items():
        if len(goals) < window * 2:
            continue  # need baseline + window

        # Baseline λ from pre-window matches (uncontaminated)
        baseline_goals = goals[:-window]
        baseline_lam = np.mean(baseline_goals)
        if baseline_lam == 0:
            continue

        # Recent window
        recent = goals[-window:]
        streak_total = sum(recent)

        # P(X ≥ streak_total) under Poisson(window × baseline_λ)
        window_lam = baseline_lam * window
        prob = 1.0 - _poisson_cdf(window_lam, streak_total - 1) if streak_total > 0 else 1.0
        prob = max(0.0, min(1.0, prob))
        percentile = (1.0 - prob) * 100

        # Hot streak: scoring MORE than expected, top 2% upper tail
        if streak_total > window_lam and prob < (1 - percentile_threshold / 100):
            alerts.append(GlutAlert(
                team=team,
                season_lam=round(baseline_lam, 2),
                streak_goals=streak_total,
                expected_5=round(window_lam, 1),
                prob_at_least=round(prob, 6),
                percentile=round(percentile, 1),
                verdict="HOT",
                recommendation=(f"🔥 OVER-PERFORMING: {streak_total} goals in 5 games "
                                f"vs {window_lam:.1f} expected. P={prob:.4f}. "
                                f"Expect goal output to REGRESS — bet UNDER in next match."),
            ))

        # Cold streak: scoring LESS than expected, bottom 2% lower tail
        prob_lower = _poisson_cdf(window_lam, streak_total)
        if streak_total < window_lam and prob_lower < (1 - percentile_threshold / 100):
            alerts.append(GlutAlert(
                team=team,
                season_lam=round(baseline_lam, 2),
                streak_goals=streak_total,
                expected_5=round(window_lam, 1),
                prob_at_least=round(prob_lower, 6),
                percentile=round((1 - prob_lower) * 100, 1),
                verdict="COLD",
                recommendation=(f"❄ UNDER-PERFORMING: {streak_total} goals in 5 games "
                                f"vs {window_lam:.1f} expected. P={prob_lower:.4f}. "
                                f"Expect goal output to IMPROVE — bet OVER in next match."),
            ))

    alerts.sort(key=lambda a: -a.percentile)
    return alerts


# ===================================================================
# Main
# ===================================================================

def main():
    print("Goal Glut Detector — Poisson Variance Analysis")
    print("=" * 65)

    histories = generate_team_goal_histories()
    alerts = detect_goal_gluts(histories, window=5, percentile_threshold=98.0)

    # All teams summary
    print(f"\n  {'Team':16s} {'λ':>5s} {'Last 5':>15s} {'Total':>5s} "
          f"{'Exp':>5s} {'P(≥X)':>8s} {'Pctl':>6s}")
    print(f"  {'─'*16} {'─'*5} {'─'*15} {'─'*5} {'─'*5} {'─'*8} {'─'*6}")

    for team, goals in sorted(histories.items()):
        if len(goals) < 10: continue
        bl = np.mean(goals[:-5])
        recent = goals[-5:]
        total = sum(recent)
        wl = bl * 5
        p = 1 - _poisson_cdf(wl, total-1) if total>0 else 1.0
        pctl = (1-p)*100
        marker = " ⚡" if pctl >= 98 else ""
        print(f"  {team:16s} {bl:>5.2f} {str(recent):>15s} {total:>5d} "
              f"{wl:>5.1f} {p:>8.4f} {pctl:>5.1f}%{marker}")

    # Regression Candidates
    print(f"\n{'='*65}")
    print("REGRESSION CANDIDATES (top 2% extreme outcomes)")
    print(f"{'='*65}")

    if not alerts:
        print("  No teams flagged — all streaks within expected variance.")
        return

    for a in alerts:
        icon = "🔥 HOT" if a.verdict == "HOT" else "❄ COLD"
        print(f"\n  {icon}: {a.team}")
        print(f"    Baseline λ:      {a.season_lam:.2f} goals/game")
        print(f"    Last 5 matches:  {a.streak_goals} goals (expected ~{a.expected_5:.1f})")
        print(f"    P(≥ X | λ):      {a.prob_at_least:.4f}  ({a.percentile:.1f}th percentile)")
        print(f"    → {a.recommendation}")

    # Betting summary
    hot = [a for a in alerts if a.verdict == "HOT"]
    cold = [a for a in alerts if a.verdict == "COLD"]
    print(f"\n  BETTING SUMMARY:")
    if hot:
        print(f"  {len(hot)} hot streak(s) → bet UNDER on team goals")
    if cold:
        print(f"  {len(cold)} cold streak(s) → bet OVER on team goals")
    if not alerts:
        print(f"  No actionable signals — variance within normal range.")


if __name__ == "__main__":
    main()
