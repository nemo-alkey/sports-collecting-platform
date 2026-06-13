"""
analytics/adaptive_kelly.py — Adaptive Kelly fraction manager.

Dynamically adjusts the Kelly fraction based on recent volatility and
drawdown, mimicking professional risk management:
- Reduce after drawdowns (protect capital).
- Increase during low‑volatility streaks (within safe limits).
- Exponential smoothing prevents sudden jumps.

Integrates with: core/utils.py (kelly_criterion_full), analytics/dashboard.py
"""

from __future__ import annotations

import logging, math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class AdaptiveState:
    """Current state of the adaptive Kelly manager."""
    current_fraction: float
    base_fraction: float
    volatility: float
    drawdown: float
    vol_adjustment: float
    dd_adjustment: float
    reason: str = ""


class AdaptiveKellyManager:
    """Adjust the Kelly fraction based on recent performance.

    Parameters
    ----------
    base_fraction: default Kelly fraction (e.g. 0.25 = quarter Kelly).
    max_fraction: ceiling — never bet more than this fraction of bankroll.
    min_fraction: floor — always bet at least this fraction if edge exists.
    lookback: number of recent bets to use for volatility / drawdown.
    smoothing: EMA smoothing factor (0.0 = no smoothing, 0.5 = heavy smoothing).
    """

    def __init__(
        self,
        base_fraction: float = 0.25,
        max_fraction: float = 0.50,
        min_fraction: float = 0.05,
        lookback: int = 50,
        smoothing: float = 0.25,
    ):
        self.base = base_fraction
        self.max_frac = max_fraction
        self.min_frac = min_fraction
        self.lookback = lookback
        self.alpha = smoothing
        self._smoothed: Optional[float] = None

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def get_fraction(self, results: List[float], current_bankroll: float, peak_bankroll: float) -> AdaptiveState:
        """Return the adaptive Kelly fraction given recent bet results.

        Parameters
        ----------
        results: list of profit/loss values for recent bets (lookback window).
        current_bankroll: current bankroll.
        peak_bankroll: highest bankroll reached.

        Returns
        -------
        ``AdaptiveState`` with current_fraction and adjustment breakdown.
        """
        # ---- volatility (std dev of returns as fraction of bankroll) ----
        recent = results[-self.lookback:] if len(results) > self.lookback else results
        volatility = self._compute_volatility(recent, current_bankroll)

        # ---- drawdown ----
        drawdown = (peak_bankroll - current_bankroll) / peak_bankroll if peak_bankroll > 0 else 0.0

        # ---- adjustments ----
        vol_adj = max(0.5, min(1.0, 1.0 - 2.0 * (volatility - 0.10)))  # reduce if vol > 10%
        dd_adj = max(0.25, 1.0 - 3.0 * drawdown)                  # reduce sharply if dd > ~23%

        raw = self.base * vol_adj * dd_adj
        clamped = max(self.min_frac, min(self.max_frac, raw))

        # ---- exponential smoothing ----
        if self._smoothed is None:
            self._smoothed = clamped
        else:
            self._smoothed = self.alpha * clamped + (1.0 - self.alpha) * self._smoothed

        reason_parts = []
        if volatility > 0.10:
            reason_parts.append(f"volatility {volatility:.1%} above 10%")
        if drawdown > 0.05:
            reason_parts.append(f"drawdown {drawdown:.1%}")
        reason = "; ".join(reason_parts) if reason_parts else f"stable (vol={volatility:.1%})"

        return AdaptiveState(
            current_fraction=round(self._smoothed, 5),
            base_fraction=self.base,
            volatility=round(volatility, 4),
            drawdown=round(drawdown, 4),
            vol_adjustment=round(vol_adj, 4),
            dd_adjustment=round(dd_adj, 4),
            reason=reason,
        )

    def calculate_stake(
        self,
        probability: float,
        odds: float,
        bankroll: float,
        results: List[float],
        peak_bankroll: float,
    ) -> Tuple[float, AdaptiveState]:
        """Compute the recommended stake using the adaptive fraction.

        Returns ``(stake, state)``.
        """
        state = self.get_fraction(results, bankroll, peak_bankroll)
        from core.utils import kelly_criterion_full
        kelly_result = kelly_criterion_full(
            probability, odds, bankroll, fraction=state.current_fraction
        )
        return kelly_result.get("stake", 0.0), state

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_volatility(results: List[float], bankroll: float) -> float:
        """Standard deviation of returns (pnl / bankroll)."""
        if len(results) < 2:
            return 0.0
        returns = [r / max(bankroll, 1.0) for r in results]
        mean = sum(returns) / len(returns)
        var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
        return math.sqrt(var)

    def reset(self):
        """Clear the smoothed state (useful for backtests)."""
        self._smoothed = None


# ===================================================================
# Comparison: adaptive vs fixed Kelly
# ===================================================================

def compare_strategies(
    bets: List[Dict[str, Any]],
    base_fraction: float = 0.25,
    bankroll: float = 10000.0,
) -> Dict[str, Any]:
    """Simulate adaptive vs fixed Kelly on a list of bets.

    Each bet dict must have: ``probability, odds, result`` (1=win, 0=loss).
    Returns dict with ``fixed_pnl, adaptive_pnl, fixed_sharpe, adaptive_sharpe, max_dd_each``.
    """
    import math

    manager = AdaptiveKellyManager(base_fraction=base_fraction)
    fixed_bank = bankroll; adaptive_bank = bankroll
    fixed_peak = bankroll; adaptive_peak = bankroll
    fixed_results: List[float] = []; adaptive_results: List[float] = []
    adaptive_pnl_history: List[float] = []

    for bet in bets:
        prob = bet["probability"]
        odds = bet["odds"]
        won = bet["result"] == 1

        # ---- fixed Kelly ----
        from core.utils import kelly_criterion_full
        fixed_k = kelly_criterion_full(prob, odds, fixed_bank, fraction=base_fraction)
        fixed_stake = fixed_k["stake"]
        fixed_pnl = fixed_stake * (odds - 1) if won else -fixed_stake
        fixed_bank += fixed_pnl
        fixed_peak = max(fixed_peak, fixed_bank)
        fixed_results.append(fixed_pnl)

        # ---- adaptive Kelly ----
        state = manager.get_fraction(adaptive_pnl_history, adaptive_bank, adaptive_peak)
        adaptive_k = kelly_criterion_full(prob, odds, adaptive_bank, fraction=state.current_fraction)
        adaptive_stake = adaptive_k["stake"]
        adaptive_pnl = adaptive_stake * (odds - 1) if won else -adaptive_stake
        adaptive_bank += adaptive_pnl
        adaptive_peak = max(adaptive_peak, adaptive_bank)
        adaptive_results.append(adaptive_pnl)
        adaptive_pnl_history.append(adaptive_pnl)

    # metrics
    def _sharpe(pnls):
        if len(pnls) < 2: return 0.0
        m = sum(pnls) / len(pnls)
        var = sum((p - m) ** 2 for p in pnls) / (len(pnls) - 1)
        return m / math.sqrt(var) * math.sqrt(len(pnls)) if var > 0 else 0

    def _max_dd(pnls, start):
        peak = cum = start; dd = 0.0
        for p in pnls:
            cum += p; peak = max(peak, cum)
            dd = max(dd, (peak - cum) / peak * 100) if peak > 0 else dd
        return round(dd, 2)

    return {
        "fixed_final_bankroll": round(fixed_bank, 2),
        "adaptive_final_bankroll": round(adaptive_bank, 2),
        "fixed_sharpe": round(_sharpe(fixed_results), 4),
        "adaptive_sharpe": round(_sharpe(adaptive_results), 4),
        "fixed_max_dd_pct": _max_dd(fixed_results, bankroll),
        "adaptive_max_dd_pct": _max_dd(adaptive_results, bankroll),
    }
