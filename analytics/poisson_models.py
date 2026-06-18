"""
analytics/poisson_models.py — Goalkeeper PSxG & Striker Shot-on-Target prop models.

Two player-prop betting tools built on post-shot expected goals (PSxG):

1. **Goalkeeper save probability by interception distance**
   Trains a logistic regression model on interception_distance → save
   probability.  Compares each goalkeeper's actual save% to expected save%
   to identify elite shot-stoppers (positive residual).  Recommends betting
   the Under on total goals in the elite keeper's next match.

2. **Shots on Target prop for high-PSxG strikers**
   Ranks strikers by PSxG per shot and finds those in the 90th percentile.
   For each, computes the Poisson probability of 2+ shots on target in their
   next home game, compares with average bookmaker implied odds, and flags
   +EV bets.

Usage
-----
    python analytics/poisson_models.py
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

# Deferred sklearn import
try:
    from sklearn.linear_model import LogisticRegression
    _SKLEARN_OK = True
except ImportError:
    _SKLEARN_OK = False
    LogisticRegression = None  # type: ignore


# ===================================================================
# Core Poisson helper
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


def _poisson_cdf(mean: float, k: int) -> float:
    return sum(_poisson_pmf(mean, i) for i in range(k + 1))


# ===================================================================
# Data models
# ===================================================================


@dataclass
class GoalkeeperRating:
    """One goalkeeper's PSxG-based rating."""
    name: str
    team: str
    shots_faced: int = 0
    goals_conceded: int = 0
    actual_save_pct: float = 0.0
    expected_save_pct: float = 0.0
    psxg_plus_minus: float = 0.0         # positive = better than expected
    elite: bool = False
    under_goals_recommendation: str = ""


@dataclass
class StrikerShotProp:
    """A striker's shot-on-target prop analysis."""
    name: str
    team: str
    psxg_per_shot: float
    percentile: float
    avg_sot_per_game: float               # shots on target per 90
    prob_2plus_sot: float                  # P(SoT ≥ 2) next match
    bookmaker_implied: float               # implied prob from odds
    edge: float                            # model - implied
    plus_ev: bool = False
    recommendation: str = ""


# ===================================================================
# Synthetic data generators
# ===================================================================


def generate_goalkeeper_shot_data(n_shots: int = 600) -> List[Dict[str, Any]]:
    """Generate synthetic shot data with interception_distance and goal flag.

    Returns list of dicts: goalkeeper, team, interception_distance, goal.
    """
    random.seed(2026)
    keepers = [
        ("Alisson", "Liverpool"), ("Ederson", "Manchester City"),
        ("Raya", "Arsenal"), ("Onana", "Manchester United"),
        ("Sanchez", "Chelsea"), ("Pope", "Newcastle"),
        ("Vicario", "Tottenham"), ("Martinez", "Aston Villa"),
        ("Verbruggen", "Brighton"), ("Areola", "West Ham"),
    ]

    # Keepers with elite shot-stopping (positive PSxG+/-)
    elite_bonus = {
        "Alisson": 0.12,   # +12% above expected
        "Martinez": 0.08,
        "Raya": 0.05,
        "Pope": 0.04,
    }
    poor_bonus = {
        "Onana": -0.06,     # -6% below expected
        "Sanchez": -0.08,
    }

    rows: List[Dict[str, Any]] = []
    for i in range(n_shots):
        keeper, team = random.choice(keepers)

        # Interception distance in metres (typical range 0.5–20m)
        dist = round(random.triangular(0.5, 20.0, 8.0), 1)

        # Base save probability from distance (logistic curve)
        log_odds = 1.5 - 0.15 * dist  # harder from further? No — closer = harder for keeper
        # Actually: intercept distance = how far keeper had to move.
        # Longer distance = harder save. Let's fix:
        log_odds = 2.0 - 0.20 * dist
        base_save_prob = 1.0 / (1.0 + math.exp(-log_odds))
        base_save_prob = max(0.05, min(0.98, base_save_prob))

        # Apply keeper-specific bonus
        bonus = elite_bonus.get(keeper, 0) + poor_bonus.get(keeper, 0)
        save_prob = min(0.98, max(0.02, base_save_prob + bonus))

        goal = 0 if random.random() < save_prob else 1

        rows.append({
            "goalkeeper": keeper,
            "team": team,
            "interception_distance": dist,
            "goal": goal,
            "expected_save_prob": round(base_save_prob, 4),
        })

    return rows


def generate_striker_psxg_data(n_strikers: int = 30) -> List[Dict[str, Any]]:
    """Generate synthetic striker PSxG and SoT data.

    Returns list of dicts: name, team, psxg_per_shot, sot_per_game, matches.
    """
    random.seed(2026)
    strikers = [
        ("Haaland", "Manchester City"), ("Salah", "Liverpool"),
        ("Saka", "Arsenal"), ("Son", "Tottenham"),
        ("Watkins", "Aston Villa"), ("Isak", "Newcastle"),
        ("Bowen", "West Ham"), ("Mbeumo", "Brentford"),
        ("Cunha", "Wolves"), ("Jackson", "Chelsea"),
        ("Nunez", "Liverpool"), ("Hojlund", "Manchester United"),
        ("Foden", "Manchester City"), ("Martinelli", "Arsenal"),
        ("Rashford", "Manchester United"), ("Toney", "Brentford"),
        ("Ferguson", "Brighton"), ("Solanke", "Tottenham"),
        ("Alvarez", "Manchester City"), ("Wilson", "Newcastle"),
        ("Richarlison", "Tottenham"), ("Diaby", "Aston Villa"),
        ("Diaz", "Liverpool"), ("Garnacho", "Manchester United"),
        ("Jesus", "Arsenal"), ("Pedro", "Brighton"),
        ("Calvert-Lewin", "Everton"), ("Jimenez", "Fulham"),
        ("Wood", "Nottingham Forest"), ("Adebayo", "Luton"),
    ]

    rows: List[Dict[str, Any]] = []
    for i, (name, team) in enumerate(strikers):
        # PSxG per shot: 90th percentile = top ~3 strikers
        # Base PSxG/shot ~0.18, elite ~0.28+
        if name in ("Haaland", "Salah", "Isak", "Watkins", "Son"):
            psxg = round(random.uniform(0.25, 0.35), 3)
        elif name in ("Saka", "Bowen", "Nunez", "Cunha", "Mbeumo"):
            psxg = round(random.uniform(0.20, 0.28), 3)
        else:
            psxg = round(random.uniform(0.12, 0.22), 3)

        # SoT per game: correlated with PSxG
        sot = round(random.uniform(0.8, 2.5), 1)

        rows.append({
            "name": name,
            "team": team,
            "psxg_per_shot": psxg,
            "sot_per_game": sot,
            "matches": random.randint(20, 38),
        })

    return rows


# ===================================================================
# TASK 17: Goalkeeper save probability (PSxG)
# ===================================================================


def train_save_probability_model(
    shot_data: List[Dict[str, Any]],
) -> Tuple[Any, Dict[str, float]]:
    """Train a logistic regression on interception_distance → save probability.

    Returns (fitted_model, coefficient_dict).
    """
    if not _SKLEARN_OK:
        # Fallback: manual logistic using simple sigmoid
        distances = np.array([s["interception_distance"] for s in shot_data], dtype=np.float64)
        goals = np.array([s["goal"] for s in shot_data], dtype=np.float64)
        log_odds = np.log((1 - goals + 0.01) / (goals + 0.01))
        slope, intercept = np.polyfit(distances, log_odds, 1)
        return None, {"intercept": round(intercept, 4), "distance_coef": round(slope, 4)}

    X = np.array([[s["interception_distance"]] for s in shot_data], dtype=np.float64)
    y = np.array([1 - s["goal"] for s in shot_data], dtype=np.int32)  # 1 = save

    model = LogisticRegression(C=1.0, solver="lbfgs", max_iter=1000, random_state=42)
    model.fit(X, y)

    coefs = {
        "intercept": round(float(model.intercept_[0]), 4),
        "distance_coef": round(float(model.coef_[0][0]), 4),
    }
    return model, coefs


def predict_save_prob(
    model: Any,
    coefs: Dict[str, float],
    distance: float,
) -> float:
    """Return P(save) for a given interception distance."""
    if model is not None:
        prob = model.predict_proba(np.array([[distance]]))[0, 1]
    else:
        log_odds = coefs["intercept"] + coefs["distance_coef"] * distance
        prob = 1.0 / (1.0 + math.exp(-log_odds))
    return round(float(prob), 4)


def rate_goalkeepers(
    shot_data: List[Dict[str, Any]],
    model: Any,
    coefs: Dict[str, float],
) -> List[GoalkeeperRating]:
    """Rate each goalkeeper by actual save% vs expected save% from the model.

    Returns list sorted by PSxG+/- descending.
    """
    keeper_stats: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "team": "", "shots": 0, "goals": 0, "expected_saves": 0.0,
    })

    for s in shot_data:
        gk = s["goalkeeper"]
        keeper_stats[gk]["team"] = s.get("team", "")
        keeper_stats[gk]["shots"] += 1
        keeper_stats[gk]["goals"] += s["goal"]
        keeper_stats[gk]["expected_saves"] += predict_save_prob(model, coefs, s["interception_distance"])

    results: List[GoalkeeperRating] = []
    for gk, stats in keeper_stats.items():
        n = stats["shots"]
        if n == 0:
            continue
        goals = stats["goals"]
        saves = n - goals
        actual_pct = saves / n
        expected_saves = stats["expected_saves"]
        expected_pct = expected_saves / n
        psxg_pm = actual_pct - expected_pct  # positive = elite

        elite = psxg_pm > 0.03

        if elite:
            rec = (f"ELITE — PSxG+/- = {psxg_pm:+.1%}. Back UNDER total goals "
                   f"in {gk}'s next match. Expected save% {expected_pct:.1%} → "
                   f"actual {actual_pct:.1%}.")
        elif psxg_pm > 0.01:
            rec = f"ABOVE AVG — monitor for UNDER bets against weak attacks."
        elif psxg_pm < -0.03:
            rec = f"BELOW AVG — consider OVER goals when {gk} starts."
        else:
            rec = "AVERAGE — no edge."

        results.append(GoalkeeperRating(
            name=gk,
            team=stats["team"],
            shots_faced=n,
            goals_conceded=goals,
            actual_save_pct=round(actual_pct, 4),
            expected_save_pct=round(expected_pct, 4),
            psxg_plus_minus=round(psxg_pm, 4),
            elite=elite,
            under_goals_recommendation=rec,
        ))

    results.sort(key=lambda r: -r.psxg_plus_minus)
    return results


# ===================================================================
# TASK 18: Shots on Target prop for high-PSxG strikers
# ===================================================================


def rank_strikers_by_psxg(
    striker_data: List[Dict[str, Any]],
    percentile_threshold: float = 90.0,
) -> List[StrikerShotProp]:
    """Find top-PSxG strikers and compute +EV SoT prop bets.

    Parameters
    ----------
    striker_data:
        List of striker records with psxg_per_shot, sot_per_game, name, team.
    percentile_threshold:
        Percentile cutoff for "elite" finishing quality (default 90th).

    Returns
    -------
    List of ``StrikerShotProp`` sorted by PSxG/shot descending.
    """
    psxg_values = np.array([s["psxg_per_shot"] for s in striker_data])
    threshold_val = np.percentile(psxg_values, percentile_threshold)

    # Bookmaker odds for "2+ Shots on Target" — typical ~2.50 (40% implied)
    typical_sot_odds = 2.50
    implied_prob = 1.0 / typical_sot_odds

    results: List[StrikerShotProp] = []

    for s in striker_data:
        psxg = s["psxg_per_shot"]
        percentile = scipy_stats.percentileofscore(psxg_values, psxg)

        # Poisson probability of 2+ SoT
        lam = s["sot_per_game"] * 1.05  # slight home boost
        prob_2plus = 1.0 - _poisson_cdf(lam, 1)

        edge = prob_2plus - implied_prob
        plus_ev = edge > 0.03

        if plus_ev:
            rec = (f"+EV — Back '2+ SoT' at odds > {1.0/prob_2plus:.1f}. "
                   f"Model prob {prob_2plus:.1%} vs implied {implied_prob:.1%}, "
                   f"edge {edge:+.1%}")
        elif edge > 0:
            rec = f"Marginal edge ({edge:+.1%}) — monitor for odds drift."
        else:
            rec = f"No edge — model prob {prob_2plus:.1%} below implied {implied_prob:.1%}."

        results.append(StrikerShotProp(
            name=s["name"],
            team=s["team"],
            psxg_per_shot=psxg,
            percentile=round(percentile, 1),
            avg_sot_per_game=s["sot_per_game"],
            prob_2plus_sot=round(prob_2plus, 4),
            bookmaker_implied=round(implied_prob, 4),
            edge=round(edge, 4),
            plus_ev=plus_ev,
            recommendation=rec,
        ))

    results.sort(key=lambda r: -r.psxg_per_shot)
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
    # TASK 17: Goalkeeper save probability
    # ------------------------------------------------------------------
    print_section_header("TASK 17: GOALKEEPER SAVE PROBABILITY (PSxG)")

    gk_data = generate_goalkeeper_shot_data(n_shots=600)
    print(f"  Generated {len(gk_data)} shots faced across 10 goalkeepers")

    model, coefs = train_save_probability_model(gk_data)

    print(f"\n  Logistic model: P(save) = σ(intercept + distance_coef × dist)")
    print(f"    Intercept:      {coefs['intercept']:.4f}")
    print(f"    Distance coef:  {coefs['distance_coef']:.4f}")
    print(f"    Interpretation: Each +1m interception distance → "
          f"{abs(coefs['distance_coef']):.4f} change in log-odds of a save.")

    # Show model curve
    print(f"\n  Save probability by interception distance:")
    for dist in [1, 3, 5, 8, 12, 16, 20]:
        prob = predict_save_prob(model, coefs, dist)
        bar = "█" * int(prob * 30)
        print(f"    {dist:>4.0f}m:  {prob:.3f}  {bar}")

    # Rate keepers
    gk_ratings = rate_goalkeepers(gk_data, model, coefs)

    print(f"\n  GOALKEEPER RATINGS (PSxG+/-)")
    print(f"  {'Keeper':15s} {'Team':20s} {'Shots':>6s} {'GA':>4s} "
          f"{'Act%':>7s} {'Exp%':>7s} {'PSxG+/-':>8s}  Rating")
    print(f"  {'─'*15} {'─'*20} {'─'*6} {'─'*4} {'─'*7} {'─'*7} {'─'*8}  {'─'*30}")

    for r in gk_ratings:
        tag = "⭐ ELITE" if r.elite else ""
        print(f"  {r.name:15s} {r.team:20s} {r.shots_faced:>6d} {r.goals_conceded:>4d} "
              f"{r.actual_save_pct:>6.1%} {r.expected_save_pct:>6.1%} "
              f"{r.psxg_plus_minus:>+7.1%}  {tag}")

    # Elite shot-stopper recommendation
    elite_keepers = [r for r in gk_ratings if r.elite]
    if elite_keepers:
        print(f"\n  ELITE SHOT-STOPPER — BETTING RECOMMENDATION:")
        for r in elite_keepers:
            print(f"\n    ⭐ {r.name} ({r.team})")
            print(f"       {r.under_goals_recommendation}")
            print(f"       PSxG+/-: {r.psxg_plus_minus:+.1%} over {r.shots_faced} shots")
            reduced_goals = int(r.goals_conceded * 0.92)  # rough goal suppression
            print(f"       Suggested UNDER line: {reduced_goals} goals")
    else:
        print(f"\n  No elite shot-stoppers detected (all within ±3% of expected).")

    # ------------------------------------------------------------------
    # TASK 18: Shots on Target prop for high-PSxG strikers
    # ------------------------------------------------------------------
    print_section_header("TASK 18: SHOTS ON TARGET PROP — HIGH-PSxG STRIKERS")

    striker_data = generate_striker_psxg_data()
    perc90 = np.percentile([s["psxg_per_shot"] for s in striker_data], 90)
    print(f"  {len(striker_data)} strikers analysed")
    print(f"  90th percentile PSxG/shot: {perc90:.3f}")

    prop_results = rank_strikers_by_psxg(striker_data)

    # Show top 10
    print(f"\n  TOP 10 STRIKERS BY PSxG/SHOT")
    print(f"  {'Player':15s} {'Team':18s} {'PSxG/s':>7s} {'Pctl':>6s} "
          f"{'SoT/g':>6s} {'P(≥2)':>7s} {'Implied':>8s} {'Edge':>7s}  +EV?")
    print(f"  {'─'*15} {'─'*18} {'─'*7} {'─'*6} {'─'*6} {'─'*7} {'─'*8} {'─'*7}  {'─'*5}")

    for r in prop_results[:10]:
        ev_tag = "✅ +EV" if r.plus_ev else ""
        print(f"  {r.name:15s} {r.team:18s} {r.psxg_per_shot:>7.3f} {r.percentile:>5.1f}% "
              f"{r.avg_sot_per_game:>6.1f} {r.prob_2plus_sot:>6.1%} "
              f"{r.bookmaker_implied:>7.1%} {r.edge:>+6.1%}  {ev_tag}")

    # +EV bets
    plus_ev_bets = [r for r in prop_results if r.plus_ev]
    if plus_ev_bets:
        print(f"\n  +EV SHOTS ON TARGET BETS (next home game):")
        for r in plus_ev_bets:
            fair_odds = 1.0 / r.prob_2plus_sot if r.prob_2plus_sot > 0 else 99
            print(f"\n    ✅ {r.name} ({r.team})")
            print(f"       PSxG/shot: {r.psxg_per_shot:.3f} ({r.percentile:.0f}th percentile)")
            print(f"       Avg SoT/game: {r.avg_sot_per_game:.1f}")
            print(f"       P(2+ SoT next home): {r.prob_2plus_sot:.1%}")
            print(f"       Fair odds: {fair_odds:.2f}")
            print(f"       Edge vs bookmaker 2.50: {r.edge:+.1%}")
            print(f"       RECOMMENDATION: Back '2+ Shots on Target' at any odds > {fair_odds:.1f}")
    else:
        print(f"\n  No +EV SoT props detected — model probabilities below bookmaker implied.")

    # Show the full distribution context
    print(f"\n  PSxG/shot distribution percentiles:")
    psxg_vals = sorted([s["psxg_per_shot"] for s in striker_data], reverse=True)
    for pct in [95, 90, 75, 50, 25]:
        val = np.percentile(psxg_vals, pct)
        print(f"    {pct}th: {val:.3f}")

    print()


if __name__ == "__main__":
    main()
