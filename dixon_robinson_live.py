"""
Dixon-Robinson in-play birth process — live match state simulator.

Models a football match as a time-inhomogeneous Poisson process where the
trailing team's scoring rate increases after conceding (urgency effect).
Given pre-match Poisson rates and a current scoreline + minute, computes
live win/draw/loss probabilities and identifies +EV bets vs live odds.

Reference: Dixon, M.J. & Robinson, M.E. (1998). A birth process model for
association football matches.

Usage
-----
    python dixon_robinson_live.py
"""

import math
import random
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np


# ===================================================================
# Poisson PMF
# ===================================================================

def _poisson_pmf(lam: float, k: int) -> float:
    if lam < 0 or k < 0: return 0.0
    if lam == 0: return 1.0 if k == 0 else 0.0
    if k <= 170:
        try: return max((lam**k*math.exp(-lam))/math.factorial(k), 0.0)
        except OverflowError: pass
    ln_fact = (k*math.log(k)-k+0.5*math.log(2*math.pi*k)) if k>0 else 0.0
    return max(math.exp(k*math.log(lam)-lam-ln_fact), 0.0)


# ===================================================================
# Data model
# ===================================================================

@dataclass
class LiveMatchState:
    home_team: str
    away_team: str
    minute: int
    home_score: int
    away_score: int
    minutes_remaining: int
    home_base_rate: float      # pre-match goals/90min
    away_base_rate: float
    home_adjusted_rate: float  # after urgency boost
    p_home_win: float
    p_draw: float
    p_away_win: float
    live_odds: Dict[str, float] = None
    edges: List[Tuple[str, float, float, float, str]] = None

    def __post_init__(self):
        if self.live_odds is None:
            self.live_odds = {}
        if self.edges is None:
            self.edges = []


# ===================================================================
# Dixon-Robinson simulation
# ===================================================================

def simulate_dixon_robinson(
    home_team: str = "Arsenal",
    away_team: str = "Everton",
    home_rate: float = 2.0,        # pre-match goals/90 min
    away_rate: float = 0.9,
    home_goals: int = 0,           # current score
    away_goals: int = 1,
    current_minute: int = 30,
    urgency_boost: float = 0.30,   # +30% to trailing team rate
    home_advantage: float = 1.15,  # HFA multiplier
    n_sims: int = 20000,
) -> LiveMatchState:
    """Simulate the match from the current state using a Dixon-Robinson
    time-inhomogeneous Poisson process.

    The trailing team's scoring rate is multiplied by (1 + urgency_boost).
    If scores become level, both rates return to their pre-match values.
    If the previously-trailing team takes the lead, the new trailing team
    gets the urgency boost.

    Parameters
    ----------
    home_rate, away_rate: pre-match scoring rates per 90 minutes.
    home_goals, away_goals: current score at *current_minute*.
    current_minute: elapsed minutes (1-90).
    urgency_boost: fractional increase in scoring rate when trailing.
    home_advantage: multiplier for home team's baseline rate.
    n_sims: number of Monte Carlo trials.

    Returns
    -------
    LiveMatchState with win/draw/loss probabilities and +EV edges.
    """
    remaining = 90 - current_minute
    rng = random.Random(2026)

    # Per-minute base rates
    h_base = home_rate / 90.0 * home_advantage
    a_base = away_rate / 90.0

    home_wins = draw = away_wins = 0
    goal_dist: Dict[int, int] = defaultdict(int)

    for _ in range(n_sims):
        h = home_goals
        a = away_goals
        t = 0.0
        total_goals_sim = h + a

        while t < remaining:
            # Determine who is trailing and apply urgency
            if h < a:
                h_rate = h_base * (1.0 + urgency_boost)
                a_rate = a_base
            elif a < h:
                h_rate = h_base
                a_rate = a_base * (1.0 + urgency_boost)
            else:
                h_rate = h_base
                a_rate = a_base

            total_rate = h_rate + a_rate
            # Time to next goal (exponential)
            t += rng.expovariate(total_rate)
            if t > remaining:
                break

            # Which team scored?
            if rng.random() < h_rate / total_rate:
                h += 1
            else:
                a += 1
            total_goals_sim += 1

        goal_dist[total_goals_sim] += 1

        if h > a:
            home_wins += 1
        elif h == a:
            draw += 1
        else:
            away_wins += 1

    p_home = home_wins / n_sims
    p_draw = draw / n_sims
    p_away = away_wins / n_sims

    # Typical live odds at this state
    live_odds = {
        "home_win": round(1.0 / max(p_home, 0.01) * 0.92, 2),  # 8% vig
        "draw":     round(1.0 / max(p_draw, 0.01) * 0.92, 2),
        "away_win": round(1.0 / max(p_away, 0.01) * 0.92, 2),
        "over_2_5": 1.85,
    }

    # Detect edges
    edges = _detect_edges(p_home, p_draw, p_away, live_odds, goal_dist, n_sims, home_goals+away_goals)

    return LiveMatchState(
        home_team=home_team,
        away_team=away_team,
        minute=current_minute,
        home_score=home_goals,
        away_score=away_goals,
        minutes_remaining=remaining,
        home_base_rate=home_rate,
        away_base_rate=away_rate,
        home_adjusted_rate=round(home_rate * (1+urgency_boost), 1),
        p_home_win=round(p_home, 4),
        p_draw=round(p_draw, 4),
        p_away_win=round(p_away, 4),
        live_odds=live_odds,
        edges=edges,
    )


def _detect_edges(p_home, p_draw, p_away, odds, goal_dist, n_sims, current_total) -> list:
    """Compare model probabilities to live odds and flag +EV bets."""
    edges = []

    # 1X2 markets
    for market, model_p, key in [
        ("Home Win", p_home, "home_win"),
        ("Draw", p_draw, "draw"),
        ("Away Win", p_away, "away_win"),
    ]:
        dec = odds.get(key, 0)
        if dec <= 1.0: continue
        implied = 1.0 / dec
        edge = model_p - implied
        if abs(edge) > 0.03:
            edges.append((market, model_p*100, implied*100, edge*100, "BACK" if edge>0 else "LAY"))

    # Over 2.5
    total_goals_over = sum(v for k, v in goal_dist.items() if k > 2)
    p_over25 = total_goals_over / n_sims
    dec_o25 = odds.get("over_2_5", 1.85)
    implied_o25 = 1.0 / dec_o25
    edge_o25 = p_over25 - implied_o25
    if abs(edge_o25) > 0.03:
        edges.append(("Over 2.5", p_over25*100, implied_o25*100, edge_o25*100, "BACK" if edge_o25>0 else "LAY"))

    edges.sort(key=lambda x: -abs(x[3]))
    return edges


# ===================================================================
# Main
# ===================================================================

def main():
    print("Dixon-Robinson In-Play Birth Process")
    print("=" * 60)

    # Scenario: Arsenal 0-1 Everton at 30'
    state = simulate_dixon_robinson(
        home_team="Arsenal",
        away_team="Everton",
        home_rate=2.0,
        away_rate=0.9,
        home_goals=0,
        away_goals=1,
        current_minute=30,
        urgency_boost=0.30,
    )

    print(f"\n  Match:  {state.home_team} vs {state.away_team}")
    print(f"  State:  {state.home_score}-{state.away_score} at {state.minute}' "
          f"({state.minutes_remaining}' remaining)")
    print(f"  Rates:  Home {state.home_base_rate} → {state.home_adjusted_rate} "
          f"(+30% urgency) | Away {state.away_base_rate} goals/90min")

    print(f"\n  Live Win/Draw/Loss ({20000:,} simulations):")
    print(f"    Home Win:  {state.p_home_win:.1%}  "
          f"{'█'*int(state.p_home_win*40)}")
    print(f"    Draw:      {state.p_draw:.1%}  "
          f"{'█'*int(state.p_draw*40)}")
    print(f"    Away Win:  {state.p_away_win:.1%}  "
          f"{'█'*int(state.p_away_win*40)}")

    # Live odds comparison
    print(f"\n  Live Odds vs Model:")
    print(f"    {'Market':12s} {'Live Odds':>10s} {'Implied':>8s} "
          f"{'Model':>7s} {'Edge':>7s}")
    print(f"    {'─'*12} {'─'*10} {'─'*8} {'─'*7} {'─'*7}")

    for market, model_p, key, label in [
        ("Home Win", state.p_home_win, "home_win", "HOME"),
        ("Draw", state.p_draw, "draw", "DRAW"),
        ("Away Win", state.p_away_win, "away_win", "AWAY"),
    ]:
        odds = state.live_odds.get(key, 0)
        implied = 1.0/odds if odds>0 else 0
        edge = model_p - implied
        arrow = "▲" if edge > 0.03 else "▼" if edge < -0.03 else " "
        print(f"    {market:12s} {odds:>10.2f} {implied:>7.1%} "
              f"{model_p:>6.1%} {edge:>+6.1%}  {arrow}")

    # +EV recommendations
    if state.edges:
        print(f"\n  ⚡ +EV BET OPPORTUNITIES:")
        for market, mp, ip, edge, action in state.edges:
            print(f"    {action} {market}: model {mp:.1f}% vs implied {ip:.1f}% "
                  f"(edge {edge:+.1f}%)")
    else:
        print(f"\n  No +EV bets at current live odds.")

    # Sensitivity: how win prob changes with concede time
    print(f"\n  Sensitivity: Home Win% by concede minute "
          f"(0-1 down, +30% urgency):")
    for minute in [5, 15, 30, 45, 60, 75]:
        s = simulate_dixon_robinson(
            home_rate=2.0, away_rate=0.9,
            home_goals=0, away_goals=1,
            current_minute=minute, n_sims=5000,
        )
        bar = "█" * int(s.p_home_win * 30)
        print(f"    {minute:>2d}':  {s.p_home_win:.1%}  {bar}")

    print(f"\n  Key insight: the earlier the goal against a strong favourite, "
          f"the larger the market overreaction.  The Dixon-Robinson urgency "
          f"boost means {state.home_team} still wins ~{state.p_home_win:.0%} "
          f"of the time from 0-1 at {state.minute}'.")


if __name__ == "__main__":
    main()
