"""
analytics/sgm_calculator.py — Same‑Game Multi probability calculator.

Computes fair multi odds from individual leg probabilities and evaluates
whether a bookmaker's SGM price offers value.
"""

from __future__ import annotations

import logging, math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class SGMEvaluation:
    """Result of evaluating one SGM combination."""
    name: str = ""
    combined_odds: float = 1.0
    fair_odds: float = 1.0
    edge: float = 0.0          # positive = value
    is_value: bool = False
    correlation_factor: float = 1.0
    leg_probs: List[float] = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.leg_probs is None:
            self.leg_probs = []


class SGMCalculator:
    """Compute fair SGM odds and evaluate bookmaker pricing.

    Parameters
    ----------
    default_correlation: base correlation adjustment factor (default 1.0 = no adjustment).
        Values > 1.0 reduce fair odds to account for correlated legs.
        Empirically, NRL SGM legs like "team to win" + "player try scorer"
        have correlation ~1.05‑1.082.
    """

    def __init__(self, default_correlation: float = 1.0):
        self.default_correlation = default_correlation

    # ------------------------------------------------------------------
    # fair odds calculation
    # ------------------------------------------------------------------

    def compute_fair_odds(
        self,
        probabilities: List[float],
        correlation_adjustment: Optional[float] = None,
    ) -> float:
        """Compute fair multi odds from independent leg probabilities.

        Fair odds = 1 / (∏ p_i)   (without correlation).
        With correlation: fair odds = 1 / (∏ p_i × corr_factor).

        Parameters
        ----------
        probabilities: list of true win probabilities per leg (0‑1).
        correlation_adjustment: multiplier applied to the product of
            probabilities to account for correlated legs. Default:
            ``self.default_correlation``.

        Raises
        ------
        ValueError: if any probability ≤ 0 or ≥ 1.
        """
        if not probabilities:
            return 1.0

        for p in probabilities:
            if not (0.0 < p < 1.0):
                raise ValueError(f"Probability must be in (0, 1), got {p}")

        product = math.prod(probabilities)
        corr = correlation_adjustment if correlation_adjustment is not None else self.default_correlation

        # With correlated legs, the joint probability is less than the product
        # of marginals — we multiply by corr > 1 to reflect the reduced payoff
        adjusted = product * corr
        if adjusted <= 0:
            return float("inf")

        return 1.0 / adjusted

    def fair_odds_from_implied(
        self,
        odds_list: List[float],
        correlation_adjustment: Optional[float] = None,
    ) -> float:
        """Compute fair odds from individual leg decimal odds.

        This is a convenience wrapper: converts odds → implied probabilities,
        then calls ``compute_fair_odds``.
        """
        probs = [1.0 / o for o in odds_list if o > 0]
        return self.compute_fair_odds(probs, correlation_adjustment)

    # ------------------------------------------------------------------
    # evaluation
    # ------------------------------------------------------------------

    def evaluate(
        self,
        combined_odds: float,
        probabilities: List[float],
        name: str = "",
        correlation_adjustment: Optional[float] = None,
    ) -> SGMEvaluation:
        """Compare a bookmaker SGM price to fair odds.

        Returns ``SGMEvaluation`` with edge = fair_odds / combined_odds − 1.
        Positive edge = value bet (fair odds higher than the offered price).
        """
        fair = self.compute_fair_odds(probabilities, correlation_adjustment)
        edge = (fair / combined_odds - 1.0) if combined_odds > 0 else 0.0
        return SGMEvaluation(
            name=name,
            combined_odds=combined_odds,
            fair_odds=round(fair, 4),
            edge=round(edge, 4),
            is_value=edge > 0,
            correlation_factor=correlation_adjustment or self.default_correlation,
            leg_probs=probabilities,
        )

    def evaluate_from_scraped(
        self,
        sgm_combo: Dict[str, Any],
        correlation_adjustment: Optional[float] = None,
    ) -> SGMEvaluation:
        """Evaluate an SGM combination scraped by ``SGMOddsScraper``.

        Uses the ``individual_odds`` from each leg as the probability source.
        """
        legs = sgm_combo.get("legs", [])
        probs = []
        for leg in legs:
            odds = leg.get("individual_odds", 0)
            if odds > 0:
                probs.append(1.0 / odds)
            else:
                logger.warning("Leg %r missing individual odds — using 0.5 default", leg.get("description"))
                probs.append(0.5)

        return self.evaluate(
            combined_odds=sgm_combo.get("combined_odds", 0),
            probabilities=probs,
            name=sgm_combo.get("name", ""),
            correlation_adjustment=correlation_adjustment,
        )

    # ------------------------------------------------------------------
    # correlation heuristic
    # ------------------------------------------------------------------

    @staticmethod
    def estimate_correlation(
        leg_descriptions: List[str],
        sport: str = "nrl",
    ) -> float:
        """Heuristic: estimate correlation factor from leg descriptions.

        For NRL:
        - "team to win" + "player try scorer" → 1.08 (moderately correlated)
        - "team to win" + "total points" → 1.03 (slightly correlated)
        - two player props → 1.02 (largely independent)

        Returns multiplier ≥ 1.0.
        """
        if not leg_descriptions or len(leg_descriptions) < 2:
            return 1.0

        text = " ".join(leg_descriptions).lower()
        score = 1.0

        # team win + player scorer = correlated
        if re.search(r"(win|to win)", text) and re.search(r"(try|goal|scorer|touchdown)", text):
            score += 0.08

        # team win + totals
        if re.search(r"(win|to win)", text) and re.search(r"(total|over|under|points)", text):
            score += 0.03

        # multiple player scorer legs = slightly correlated
        scorer_count = len(re.findall(r"(try scorer|goal scorer|try|goal|touchdown)", text))
        if scorer_count >= 2:
            score += 0.02 * (scorer_count - 1)

        return round(score, 3)

    # ------------------------------------------------------------------
    # batch evaluation
    # ------------------------------------------------------------------

    def evaluate_batch(
        self,
        sgm_combinations: List[Dict[str, Any]],
        correlation_adjustment: Optional[float] = None,
    ) -> List[SGMEvaluation]:
        """Evaluate all scraped SGM combinations and return sorted by edge."""
        results = []
        for combo in sgm_combinations:
            adj = correlation_adjustment or self.estimate_correlation(
                [leg.get("description", "") for leg in combo.get("legs", [])]
            )
            results.append(self.evaluate_from_scraped(combo, adj))
        return sorted(results, key=lambda r: r.edge, reverse=True)


# re imported at module level for estimate_correlation
import re
