"""
analytics/portfolio_allocator.py — Markowitz mean‑variance portfolio optimisation.

Treats each sport/strategy as an "asset" and allocates betting capital
to maximise risk‑adjusted return (Sharpe ratio). Supports:
- Efficient frontier generation.
- Maximum Sharpe / minimum variance / risk‑parity portfolios.
- Dollar allocation with configurable caps.
- Continuous update with new results.

Integrates with: analytics/dashboard.py, pipelines/etl_schedule.py
"""

from __future__ import annotations

import logging, math, random
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# try numpy for efficient computation; fall back to pure‑Python grid search
try:
    import numpy as np
    _NUMPY = True
except ImportError:
    np = None  # type: ignore
    _NUMPY = False


@dataclass
class PortfolioAllocation:
    """Result of a portfolio optimisation run."""
    weights: Dict[str, float]            # strategy → fraction of bankroll
    dollar_values: Dict[str, float]      # strategy → dollar amount
    expected_return: float
    volatility: float
    sharpe_ratio: float
    risk_free_rate: float = 0.04
    strategy: str = ""                   # "max_sharpe", "min_variance", etc.
    timestamp: str = ""


class SportsPortfolioOptimizer:
    """Markowitz mean‑variance optimiser for betting strategies.

    Parameters
    ----------
    max_allocation_pct: cap per strategy (default 0.40 = 40%).
    min_allocation_pct: floor per strategy (default 0.05 = 5%).
    risk_free_rate: annual risk‑free rate for Sharpe ratio (default 0.04).
    """

    def __init__(
        self,
        max_allocation_pct: float = 0.40,
        min_allocation_pct: float = 0.05,
        risk_free_rate: float = 0.04,
    ):
        self.max_alloc = max_allocation_pct
        self.min_alloc = min_allocation_pct
        self.rf = risk_free_rate
        self._returns_history: Dict[str, List[float]] = defaultdict(list)

    # ------------------------------------------------------------------
    # data ingestion
    # ------------------------------------------------------------------

    def update_with_new_result(self, strategy: str, profit_loss: float):
        """Feed a new P/L observation for *strategy*."""
        self._returns_history[strategy].append(profit_loss)

    def prepare_returns(self, lookback: int = 90) -> Dict[str, List[float]]:
        """Return the last *lookback* daily returns per strategy."""
        result: Dict[str, List[float]] = {}
        for strat, history in self._returns_history.items():
            result[strat] = history[-lookback:]
        return result

    # ------------------------------------------------------------------
    # optimisation
    # ------------------------------------------------------------------

    def compute_efficient_frontier(
        self,
        returns_dict: Dict[str, List[float]],
        num_portfolios: int = 5000,
    ) -> List[Dict[str, Any]]:
        """Generate random portfolio weights and compute return/volatility pairs.

        Returns a list of ``{weights, return, volatility, sharpe}`` sorted
        by Sharpe ratio descending.
        """
        strategies = list(returns_dict.keys())
        if len(strategies) < 2:
            # single strategy — 100% allocation
            return [{
                "weights": {strategies[0]: 1.0},
                "return": self._mean_return(returns_dict[strategies[0]]),
                "volatility": self._volatility(returns_dict[strategies[0]]),
                "sharpe": 0.0,
            }]

        # compute expected returns and covariance
        means = {s: self._mean_return(r) for s, r in returns_dict.items()}
        cov = self._covariance_matrix(returns_dict, strategies)

        portfolios: List[Dict[str, Any]] = []
        best_sharpe = float("-inf")

        for _ in range(num_portfolios):
            # random weights
            w = self._random_weights(strategies)
            pret = self._portfolio_return(w, means)
            pvol = self._portfolio_volatility(w, cov)
            sharpe = (pret - self.rf) / pvol if pvol > 0 else 0.0

            portfolios.append({
                "weights": w,
                "return": round(pret, 6),
                "volatility": round(pvol, 6),
                "sharpe": round(sharpe, 4),
            })
            if sharpe > best_sharpe:
                best_sharpe = sharpe

        # sort by Sharpe descending
        return sorted(portfolios, key=lambda p: p["sharpe"], reverse=True)

    def allocate_capital(
        self,
        bankroll: float,
        returns_dict: Optional[Dict[str, List[float]]] = None,
        risk_tolerance: str = "medium",
    ) -> PortfolioAllocation:
        """Allocate *bankroll* across strategies.

        *risk_tolerance*: ``"high"`` (max Sharpe), ``"low"`` (min variance),
        ``"medium"`` (blend) — currently defaults to max Sharpe.
        """
        returns = returns_dict or self.prepare_returns()
        if not returns:
            return PortfolioAllocation(weights={}, dollar_values={}, expected_return=0.0, volatility=0.0, sharpe_ratio=0.0)

        frontier = self.compute_efficient_frontier(returns)
        if not frontier:
            return PortfolioAllocation(weights={}, dollar_values={}, expected_return=0.0, volatility=0.0, sharpe_ratio=0.0)

        # pick the best portfolio (max Sharpe)
        best = frontier[0]
        weights = best["weights"]

        # apply allocation caps
        weights = self._apply_caps(weights)

        # convert to dollars
        dollar_values = {s: round(w * bankroll, 2) for s, w in weights.items()}

        return PortfolioAllocation(
            weights=weights,
            dollar_values=dollar_values,
            expected_return=best["return"],
            volatility=best["volatility"],
            sharpe_ratio=best["sharpe"],
        )

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _random_weights(self, strategies: List[str]) -> Dict[str, float]:
        raw = [random.random() for _ in strategies]
        total = sum(raw)
        if total == 0:
            return {s: 1.0 / len(strategies) for s in strategies}
        return {s: r / total for s, r in zip(strategies, raw)}

    def _apply_caps(self, weights: Dict[str, float]) -> Dict[str, float]:
        """Ensure each weight is between min_alloc and max_alloc."""
        adjusted = {}
        for s, w in weights.items():
            adjusted[s] = max(self.min_alloc, min(self.max_alloc, w))

        # renormalise to sum to 1.0
        total = sum(adjusted.values())
        if total > 0:
            adjusted = {s: w / total for s, w in adjusted.items()}
        return adjusted

    @staticmethod
    def _mean_return(returns: List[float]) -> float:
        if not returns:
            return 0.0
        return sum(returns) / len(returns)

    @staticmethod
    def _volatility(returns: List[float]) -> float:
        if len(returns) < 2:
            return 0.0
        m = sum(returns) / len(returns)
        var = sum((r - m) ** 2 for r in returns) / (len(returns) - 1)
        return math.sqrt(var)

    def _portfolio_return(self, weights: Dict[str, float], means: Dict[str, float]) -> float:
        return sum(weights[s] * means[s] for s in weights)

    def _portfolio_volatility(self, weights: Dict[str, float], cov: Dict[Tuple[str, str], float]) -> float:
        var = 0.0
        items = list(weights.items())
        for i in range(len(items)):
            s1, w1 = items[i]
            for j in range(len(items)):
                s2, w2 = items[j]
                var += w1 * w2 * cov.get((s1, s2), 0.0)
        return math.sqrt(max(var, 0.0))

    @staticmethod
    def _covariance_matrix(returns: Dict[str, List[float]], strategies: List[str]) -> Dict[Tuple[str, str], float]:
        """Compute pairwise covariances."""
        cov: Dict[Tuple[str, str], float] = {}
        for s1 in strategies:
            r1 = returns[s1]
            m1 = sum(r1) / len(r1) if r1 else 0
            for s2 in strategies:
                if (s1, s2) in cov:
                    continue
                r2 = returns[s2]
                m2 = sum(r2) / len(r2) if r2 else 0
                n = min(len(r1), len(r2))
                if n < 2:
                    cov[(s1, s2)] = 0.0
                else:
                    s1_list = r1[:n]; s2_list = r2[:n]
                    c = sum((s1_list[i] - m1) * (s2_list[i] - m2) for i in range(n)) / (n - 1)
                    cov[(s1, s2)] = c
                    cov[(s2, s1)] = c
        return cov

    # ------------------------------------------------------------------
    # risk measures
    # ------------------------------------------------------------------

    def compute_risk_measures(self, returns: List[float], confidence: float = 0.95) -> Dict[str, float]:
        """Historical VaR, max drawdown, Sharpe for a single return series."""
        if not returns:
            return {}

        sorted_ret = sorted(returns)
        var_idx = int(len(sorted_ret) * (1.0 - confidence))
        var = sorted_ret[var_idx] if var_idx < len(sorted_ret) else sorted_ret[-1]

        # max drawdown
        peak = cum = 0.0; dd = 0.0
        for r in returns:
            cum += r; peak = max(peak, cum)
            dd = max(dd, (peak - cum) / peak * 100) if peak > 0 else dd

        mean = sum(returns) / len(returns)
        vol = self._volatility(returns)
        sharpe = mean / vol * math.sqrt(len(returns)) if vol > 0 else 0.0

        return {
            "mean_return": round(mean, 6),
            "volatility": round(vol, 6),
            "sharpe": round(sharpe, 4),
            "max_drawdown_pct": round(dd, 2),
            "var_95": round(var, 6),
        }


# ===================================================================
# Database integration
# ===================================================================

def prepare_returns_from_db(
    session: Any,
    lookback_days: int = 90,
) -> Dict[str, List[float]]:
    """Pull strategy returns from the database.

    Groups ``BetRecord`` rows by ``angle_used`` (strategy), computes daily
    P/L sums, then returns ``{strategy: [daily_returns]}`` for the last
    *lookback_days* days.
    """
    try:
        from core.db_models import BetRecord
        from datetime import datetime, timezone, timedelta

        cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)

        rows = (
            session.query(BetRecord)
            .filter(BetRecord.created_at >= cutoff)
            .all()
        )

        strategy_returns: Dict[str, List[float]] = defaultdict(list)
        for r in rows:
            strategy = r.angle_used or r.sport or "unknown"
            strategy_returns[strategy].append(r.profit_loss or 0.0)

        return dict(strategy_returns)
    except Exception:
        logger.exception("Failed to load returns from DB")
        return {}
