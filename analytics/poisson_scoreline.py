"""
analytics/poisson_scoreline.py — Poisson scoreline probability calculator.

Provides ``poisson_match(home_avg, away_avg, max_goals=6)`` returning a
2D numpy array of P(home=i, away=j) scoreline probabilities using
independent Poisson distributions.  Extracts betting-market probabilities
(1X2, Over/Under, BTTS) and compares with bookmaker odds to flag edges.

Usage
-----
    from analytics.poisson_scoreline import poisson_match, match_market_probs

    matrix = poisson_match(1.7, 1.2, max_goals=6)
    probs = match_market_probs(matrix)
    print(f"Over 2.5: {probs['over_2_5']:.1%}")
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


# ===================================================================
# Core Poisson PMF
# ===================================================================


def _poisson_pmf(lam: float, k: int) -> float:
    """P(X = k) for Poisson(lam), stable for large k."""
    if lam < 0 or k < 0:
        return 0.0
    if lam == 0:
        return 1.0 if k == 0 else 0.0
    if k <= 170:
        try:
            return max((lam ** k * math.exp(-lam)) / math.factorial(k), 0.0)
        except OverflowError:
            pass
    ln_fact = (k * math.log(k) - k + 0.5 * math.log(2 * math.pi * k)) if k > 0 else 0.0
    return max(math.exp(k * math.log(lam) - lam - ln_fact), 0.0)


# ===================================================================
# Main function
# ===================================================================


def poisson_match(
    home_avg: float,
    away_avg: float,
    max_goals: int = 6,
) -> np.ndarray:
    """Return a (max_goals+1 × max_goals+1) 2D array of scoreline probabilities.

    ``matrix[h, a] = P(home scores h AND away scores a)`` assuming
    independent Poisson(home_avg) and Poisson(away_avg).

    Parameters
    ----------
    home_avg: expected goals for home team (λ_home).
    away_avg: expected goals for away team (λ_away).
    max_goals: grid upper bound (default 6 → 7×7 matrix).

    Returns
    -------
    np.ndarray of shape (max_goals+1, max_goals+1).

    Examples
    --------
    >>> m = poisson_match(1.7, 1.2)
    >>> m.shape
    (7, 7)
    >>> m[1, 1].round(3)  # 1-1 is the most likely scoreline
    0.112
    """
    size = max_goals + 1
    matrix = np.zeros((size, size), dtype=np.float64)

    for h in range(size):
        ph = _poisson_pmf(home_avg, h)
        for a in range(size):
            matrix[h, a] = ph * _poisson_pmf(away_avg, a)

    return matrix


# ===================================================================
# Market probability extraction
# ===================================================================


def match_market_probs(matrix: np.ndarray) -> Dict[str, float]:
    """Extract betting-market probabilities from a scoreline matrix.

    Returns dict with keys:
        home_win, draw, away_win,
        over_0_5, over_1_5, over_2_5, over_3_5,
        btts (Both Teams to Score), total_goals_mean.

    Probabilities are corrected for the truncation tail beyond max_goals.
    """
    size = matrix.shape[0]

    home_win = draw = away_win = 0.0
    over05 = over15 = over25 = over35 = 0.0
    btts = 0.0
    tmean = 0.0

    for h in range(size):
        for a in range(size):
            p = matrix[h, a]
            total = h + a
            tmean += total * p
            # Match outcome
            if h > a:
                home_win += p
            elif h == a:
                draw += p
            else:
                away_win += p
            # Totals
            if total > 0:
                over05 += p
            if total > 1:
                over15 += p
            if total > 2:
                over25 += p
            if total > 3:
                over35 += p
            # Both Teams to Score
            if h > 0 and a > 0:
                btts += p

    # Truncation correction: scale all probs by 1/matrix.sum()
    total_mass = matrix.sum()
    if total_mass > 0:
        scale = 1.0 / total_mass
        home_win *= scale
        draw *= scale
        away_win *= scale
        over05 *= scale
        over15 *= scale
        over25 *= scale
        over35 *= scale
        btts *= scale
        tmean *= scale

    return {
        "home_win": round(home_win, 4),
        "draw": round(draw, 4),
        "away_win": round(away_win, 4),
        "over_0_5": round(over05, 4),
        "over_1_5": round(over15, 4),
        "over_2_5": round(over25, 4),
        "over_3_5": round(over35, 4),
        "btts": round(btts, 4),
        "total_goals_mean": round(tmean, 2),
    }


# ===================================================================
# Bookmaker comparison
# ===================================================================


def compare_to_bookmaker(
    model_probs: Dict[str, float],
    bookmaker_odds: Dict[str, float],
    min_edge: float = 0.05,
) -> List[Tuple[str, float, float, float, str]]:
    """Flag markets where model probability differs from bookmaker implied
    by more than *min_edge*.

    Returns list of (market, model_pct, implied_pct, edge_pct, action) tuples.
    """
    edges: List[Tuple[str, float, float, float, str]] = []

    for market, model_p in model_probs.items():
        if market in ("total_goals_mean",):
            continue
        dec_odds = bookmaker_odds.get(market, 0)
        if dec_odds <= 1.0:
            continue
        implied = 1.0 / dec_odds
        edge = model_p - implied
        if abs(edge) > min_edge:
            edges.append((
                market,
                round(model_p * 100, 1),
                round(implied * 100, 1),
                round(edge * 100, 1),
                "BACK" if edge > 0 else "LAY",
            ))

    edges.sort(key=lambda x: -abs(x[3]))
    return edges


# ===================================================================
# CLI demo
# ===================================================================


def main() -> None:
    home_lam, away_lam = 1.7, 1.2

    print(f"Poisson Match: Home λ={home_lam}, Away λ={away_lam}")
    print("=" * 58)

    # Compute
    matrix = poisson_match(home_lam, away_lam, max_goals=6)
    probs = match_market_probs(matrix)

    # Scoreline matrix
    print(f"\n  Scoreline Probability Matrix ({matrix.shape[0]}×{matrix.shape[1]}):")
    print(f"    {'':>5s}", end="")
    for a in range(matrix.shape[1]):
        print(f"{'A'+str(a):>8s}", end="")
    print()
    for h in range(matrix.shape[0]):
        print(f"    {'H'+str(h):>5s}", end="")
        for a in range(matrix.shape[1]):
            p = matrix[h, a] * 100
            print(f"{p:>7.1f}%" if p >= 0.05 else f"{'':>7s}", end="")
        print()

    # Markets
    markets_display = [
        ("Home Win", "home_win"), ("Draw", "draw"), ("Away Win", "away_win"),
        ("Over 0.5", "over_0_5"), ("Over 1.5", "over_1_5"),
        ("Over 2.5", "over_2_5"), ("Over 3.5", "over_3_5"),
        ("BTTS", "btts"),
    ]
    print(f"\n  Market Probabilities:")
    for label, key in markets_display:
        pct = probs[key] * 100
        print(f"    {label:12s}: {pct:>5.1f}%  {'█' * int(pct / 2)}")

    # Bookmaker comparison
    bookmaker = {
        "home_win": 2.00, "draw": 3.75, "away_win": 3.50,
        "over_2_5": 1.75, "over_3_5": 2.50, "btts": 1.80, "over_1_5": 1.25,
    }
    edges = compare_to_bookmaker(probs, bookmaker, min_edge=0.05)

    print(f"\n  Bookmaker Edges (>5%):")
    if edges:
        print(f"    {'Market':12s} {'Model':>7s} {'Implied':>8s} {'Edge':>7s}  Action")
        print(f"    {'─'*12} {'─'*7} {'─'*8} {'─'*7}  {'─'*6}")
        for market, mp, ip, edge, action in edges:
            arrow = "▲" if action == "BACK" else "▼"
            print(f"    {market:12s} {mp:>6.1f}% {ip:>7.1f}% {edge:>+6.1f}%  {arrow} {action}")
    else:
        print("    No edges >5% at these odds.")

    # Requested markets
    o25_e = probs["over_2_5"] - 1.0 / bookmaker["over_2_5"]
    btts_e = probs["btts"] - 1.0 / bookmaker["btts"]
    print(f"\n  Over 2.5: model {probs['over_2_5']:.1%} vs {1/bookmaker['over_2_5']:.1%} → edge {o25_e:+.1%}")
    print(f"  BTTS:     model {probs['btts']:.1%} vs {1/bookmaker['btts']:.1%} → edge {btts_e:+.1%}")
    for label, edge in [("Over 2.5", o25_e), ("BTTS", btts_e)]:
        if abs(edge) > 0.05:
            print(f"  ⚡ {label}: EDGE {edge:+.1%} → {'BACK' if edge > 0 else 'LAY'}")


if __name__ == "__main__":
    main()
