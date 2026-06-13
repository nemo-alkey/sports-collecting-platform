"""
analytics/poisson_models.py — Poisson‑based player prop models.

Per‑sport calibrated Poisson distributions for prop bet evaluation:
- StrikeoutModel  — MLB pitcher K props.
- TryScorerModel   — NRL / AFL try‑scorer props.
- GoalScorerModel  — FIFA anytime / over‑under goal props.

Each model provides ``predict_probs()`` and ``detect_value()`` to compare
model probability to the implied odds of a prop market.
"""

from __future__ import annotations

import math, logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# Core Poisson distribution
# ===================================================================

def _poisson_pmf(mean: float, k: int, log_space: bool = False) -> float:
    """P(X = k) for Poisson(mean).  Uses log‑space for large k."""
    if mean < 0 or k < 0:
        return float("-inf") if log_space else 0.0
    if mean == 0:
        return 0.0 if log_space else (1.0 if k == 0 else 0.0)
    # small-k fast path
    if k <= 170:
        try:
            fact = math.factorial(k)
            p = (mean ** k * math.exp(-mean)) / fact
            return math.log(p) if log_space else max(p, 0.0)
        except OverflowError:
            pass
    # large-k: Stirling approximation
    if k == 0:
        ln_fact = 0.0
    elif k <= 170:
        ln_fact = math.log(math.factorial(k))
    else:
        ln_fact = k * math.log(k) - k + 0.5 * math.log(2.0 * math.pi * k)
    log_prob = k * math.log(mean) - mean - ln_fact
    return log_prob if log_space else math.exp(log_prob)


def _poisson_over(k: float, mean: float) -> float:
    """P(X > k)."""
    return 1.0 - sum(_poisson_pmf(mean, i) for i in range(int(k) + 1))


# ===================================================================
# Strikeout model (MLB)
# ===================================================================

@dataclass
class PitcherProfile:
    name: str
    k_per_9: float = 8.5       # career K/9
    opponent_k_pct: float = 0.22  # opponent team K%
    innings_expected: float = 6.0

DEFAULT_PITCHER = PitcherProfile("average")


class StrikeoutModel:
    """Poisson model for MLB pitcher strikeout props."""

    def __init__(self):
        self._pitchers: Dict[str, PitcherProfile] = {}

    def add_pitcher(self, name: str, profile: PitcherProfile):
        self._pitchers[name.lower()] = profile

    def expected_strikeouts(self, name: str = "", profile: Optional[PitcherProfile] = None) -> float:
        p = profile or self._pitchers.get(name.lower(), DEFAULT_PITCHER)
        return p.innings_expected * (p.k_per_9 / 9.0) * (p.opponent_k_pct / 0.22)

    def predict_probs(self, name: str = "", mean: Optional[float] = None, max_k: int = 15) -> Dict[int, float]:
        m = mean if mean is not None else self.expected_strikeouts(name)
        return {k: round(_poisson_pmf(m, k), 6) for k in range(0, max_k + 1)}

    def over_prob(self, line: float, name: str = "", mean: Optional[float] = None) -> float:
        m = mean if mean is not None else self.expected_strikeouts(name)
        return round(_poisson_over(line, m), 6)

    def detect_value(self, line: float, odds: float, name: str = "", mean: Optional[float] = None) -> Dict[str, Any]:
        m = mean if mean is not None else self.expected_strikeouts(name)
        over_p = self.over_prob(line, name, m)
        imp = 1.0 / odds if odds > 0 else 0
        return {
            "line": line, "odds": odds, "expected_k": round(m, 2),
            "model_prob": over_p, "implied_prob": round(imp, 6),
            "edge": round(over_p - imp, 6), "value": over_p > imp,
        }


# ===================================================================
# Try‑scorer model (NRL / AFL)
# ===================================================================

class TryScorerModel:
    """Poisson model for try‑scorer props (NRL/AFL).

    Each player has a try‑per‑game rate; team offensive rating scales
    expected tries up or down.
    """

    def __init__(self):
        self._players: Dict[str, float] = {}        # name → tries_per_game
        self._team_offense: Dict[str, float] = {}    # team → rating multiplier

    def add_player(self, name: str, tries_per_game: float):
        self._players[name.lower()] = tries_per_game

    def add_team_offense(self, team: str, rating: float):
        self._team_offense[team.lower()] = rating

    def expected_tries(self, player: str, team: str = "") -> float:
        base = self._players.get(player.lower(), 0.0)
        if not base:
            return 0.0
        mult = self._team_offense.get(team.lower(), 1.0)
        return base * mult

    def predict_probs(self, player: str, team: str = "", max_tries: int = 5) -> Dict[int, float]:
        mean = self.expected_tries(player, team)
        return {k: round(_poisson_pmf(mean, k), 6) for k in range(max_tries + 1)}

    def over_prob(self, line: float, player: str = "", team: str = "") -> float:
        return round(_poisson_over(line, self.expected_tries(player, team)), 6)

    def detect_value(self, line: float, odds: float, player: str = "", team: str = "") -> Dict[str, Any]:
        mean = self.expected_tries(player, team)
        over_p = _poisson_over(line, mean)
        imp = 1.0 / odds if odds > 0 else 0
        return {
            "player": player, "line": line, "odds": odds,
            "expected_tries": round(mean, 2), "model_prob": over_p,
            "implied_prob": round(imp, 6), "edge": round(over_p - imp, 6),
            "value": over_p > imp,
        }


# ===================================================================
# Goal‑scorer model (FIFA)
# ===================================================================

class GoalScorerModel:
    """Poisson model for FIFA goal‑scorer props.

    Goals per 90 minutes scaled by expected match minutes and opponent
    defensive rating.
    """

    def __init__(self):
        self._players: Dict[str, float] = {}       # name → goals_per_90
        self._def_rating: Dict[str, float] = {}     # team → defensive multiplier

    def add_player(self, name: str, goals_per_90: float):
        self._players[name.lower()] = goals_per_90

    def add_def_rating(self, team: str, rating: float):
        self._def_rating[team.lower()] = rating

    def expected_goals(self, player: str, opponent: str = "", minutes: float = 90.0) -> float:
        g90 = self._players.get(player.lower(), 0.0)
        if not g90:
            return 0.0
        def_m = self._def_rating.get(opponent.lower(), 1.0)
        return g90 * (minutes / 90.0) * def_m

    def predict_probs(self, player: str, opponent: str = "", minutes: float = 90.0, max_goals: int = 4) -> Dict[int, float]:
        mean = self.expected_goals(player, opponent, minutes)
        return {k: round(_poisson_pmf(mean, k), 6) for k in range(max_goals + 1)}

    def over_prob(self, line: float, player: str = "", opponent: str = "", minutes: float = 90.0) -> float:
        return round(_poisson_over(line, self.expected_goals(player, opponent, minutes)), 6)

    def detect_value(self, line: float, odds: float, player: str = "", opponent: str = "", minutes: float = 90.0) -> Dict[str, Any]:
        mean = self.expected_goals(player, opponent, minutes)
        over_p = _poisson_over(line, mean)
        imp = 1.0 / odds if odds > 0 else 0
        return {
            "player": player, "line": line, "odds": odds,
            "expected_goals": round(mean, 3), "model_prob": over_p,
            "implied_prob": round(imp, 6), "edge": round(over_p - imp, 6),
            "value": over_p > imp,
        }
