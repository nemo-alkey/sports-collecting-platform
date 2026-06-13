"""
core/multi_bookmaker.py — Aggregate odds from multiple bookmakers simultaneously.

Powers:
- Best-odds discovery (find the top price for each selection).
- Market efficiency analysis (overround per bookmaker, sharp vs square).
- Cross-bookmaker comparison (dispersion, sharp-sourced signals).
- Feeds into ``MarketOddsAggregator`` for arbitrage detection.

Integrates with: ``core/odds_provider.py``, ``core/advanced_odds_scraper.py``.
"""

from __future__ import annotations

import logging, time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# Odds source abstraction — unified interface for providers & scrapers
# ===================================================================

class OddsSource:
    """Wrap an OddsProvider, scraper, or callable behind a uniform ``fetch`` interface.

    Parameters
    ----------
    name: human-readable label (e.g. "pinnacle", "bet365_scrape").
    fetcher: callable ``(event_id, market_type) -> List[Dict]``.
    bookmaker_type: ``"SHARP"``, ``"SQUARE"``, ``"MIXED"``, or ``"EXCHANGE"``.
    """

    def __init__(
        self,
        name: str,
        fetcher: Callable[..., List[Dict[str, Any]]],
        *,
        bookmaker_type: str = "MIXED",
    ):
        self.name = name
        self._fetch = fetcher
        self.bookmaker_type = bookmaker_type

    def fetch(
        self, event_id: str, market_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Return normalised odds entries for *event_id*."""
        return self._fetch(event_id, market_type) or []


# ===================================================================
# Utility: normalise odds entries → {selection: odds}
# ===================================================================

def _normalise_odds(
    entries: List[Dict[str, Any]],
) -> Dict[str, float]:
    """Convert a list of odds-dict entries to ``{selection: odds}``."""
    result: Dict[str, float] = {}
    for e in entries:
        sel = e.get("selection", "")
        odds = e.get("odds", 0)
        if sel and odds > 0:
            # Keep the best odds for this selection from this source
            if sel not in result or odds > result[sel]:
                result[sel] = odds
    return result


def _union_selections(
    all_odds: Dict[str, Dict[str, float]]
) -> List[str]:
    """Return the sorted union of all selection names across all sources."""
    names: set = set()
    for source_odds in all_odds.values():
        names.update(source_odds.keys())
    return sorted(names)


# ===================================================================
# Multi-bookmaker aggregator
# ===================================================================

class MultiBookmakerAggregator:
    """Aggregate odds from multiple bookmakers simultaneously.

    Parameters
    ----------
    sources: list of ``OddsSource``, ``OddsProvider``, or callable
        ``(event_id, market_type) -> List[Dict]``.
    default_market_type: market_type to use when *market_type* is omitted
        from calls (e.g. ``"WIN"``).
    """

    def __init__(
        self,
        sources: Optional[List[Any]] = None,
        *,
        default_market_type: str = "WIN",
    ):
        self.default_market_type = default_market_type
        self._sources: List[OddsSource] = []
        if sources:
            for src in sources:
                self.add_source(src)

    # ------------------------------------------------------------------
    # source management
    # ------------------------------------------------------------------

    def add_source(self, source: Any):
        """Register a new odds source.

        Accepts:
        - ``OddsSource`` instances.
        - ``OddsProvider`` instances (wraps automatically).
        - Callables ``(event_id, market_type) -> List[Dict]``.
        """
        if isinstance(source, OddsSource):
            self._sources.append(source)
        elif hasattr(source, "fetch"):
            # OddsProvider-like
            name = getattr(source, "name", getattr(source, "source", {}).get("name", str(source)[:30]))
            bm_type = getattr(source, "bookmaker_type", "MIXED")
            self._sources.append(OddsSource(name, source.fetch, bookmaker_type=bm_type))
        elif callable(source):
            self._sources.append(OddsSource(
                getattr(source, "__name__", str(source)[:30]),
                source,
            ))
        else:
            logger.warning("Cannot add source of type %s", type(source).__name__)

    def remove_source(self, name: str):
        self._sources = [s for s in self._sources if s.name != name]

    @property
    def source_names(self) -> List[str]:
        return [s.name for s in self._sources]

    @property
    def sharp_sources(self) -> List[str]:
        return [s.name for s in self._sources if s.bookmaker_type in ("SHARP", "EXCHANGE")]

    @property
    def square_sources(self) -> List[str]:
        return [s.name for s in self._sources if s.bookmaker_type == "SQUARE"]

    # ------------------------------------------------------------------
    # core aggregation
    # ------------------------------------------------------------------

    def get_all_odds(
        self, event_id: str, market_type: Optional[str] = None
    ) -> Dict[str, Dict[str, float]]:
        """Fetch odds from every source and return ``{source_name: {sel: odds}}``.

        Errors are isolated per source.
        """
        mt = market_type or self.default_market_type
        all_odds: Dict[str, Dict[str, float]] = {}

        for source in self._sources:
            try:
                entries = source.fetch(event_id, mt)
                normalised = _normalise_odds(entries)
                if normalised:
                    all_odds[source.name] = normalised
            except Exception:
                logger.exception("Failed to fetch odds from %s for event %s", source.name, event_id)

        return all_odds

    def get_best_odds(
        self, event_id: str, market_type: Optional[str] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Return the best available odds for each selection.

        Each entry: ``{"best_odds": float, "bookmaker": str, "all_prices": {bm: odds, ...}}``.
        """
        all_odds = self.get_all_odds(event_id, market_type)
        best: Dict[str, Dict[str, Any]] = {}

        for selection in _union_selections(all_odds):
            prices: List[Tuple[str, float]] = []
            for src_name, src_odds in all_odds.items():
                if selection in src_odds:
                    prices.append((src_name, src_odds[selection]))

            if prices:
                best_book, best_price = max(prices, key=lambda x: x[1])
                best[selection] = {
                    "best_odds": best_price,
                    "bookmaker": best_book,
                    "all_prices": {b: p for b, p in prices},
                }

        return best

    def overround_by_bookmaker(
        self, event_id: str, market_type: Optional[str] = None
    ) -> Dict[str, float]:
        """Calculate overround for each bookmaker individually.

        Returns ``{bookmaker_name: overround}`` where overround < 0 means arb.
        """
        mt = market_type or self.default_market_type
        result: Dict[str, float] = {}

        for source in self._sources:
            try:
                entries = source.fetch(event_id, mt)
                odds_list = [e.get("odds", 0) for e in entries if e.get("odds", 0) > 0]
                if odds_list:
                    implied = sum(1.0 / o for o in odds_list)
                    result[source.name] = round(implied - 1.0, 6)
            except Exception:
                logger.exception("Overround calc failed for %s", source.name)

        return result

    def dispersion_analysis(
        self, event_id: str, market_type: Optional[str] = None
    ) -> Dict[str, Dict[str, float]]:
        """For each selection, compute standard deviation of odds across sources.

        Higher dispersion = more disagreement = potential value opportunity.
        """
        import math
        all_odds = self.get_all_odds(event_id, market_type)
        result: Dict[str, Dict[str, float]] = {}

        for selection in _union_selections(all_odds):
            vals = [odds for src_odds in all_odds.values() if selection in src_odds for _, odds in [(None, src_odds[selection])]]
            vals = [src_odds[selection] for src_odds in all_odds.values() if selection in src_odds]
            if len(vals) >= 2:
                mean = sum(vals) / len(vals)
                variance = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
                std = math.sqrt(variance)
                result[selection] = {
                    "mean_odds": round(mean, 4),
                    "std_dev": round(std, 4),
                    "min": round(min(vals), 4),
                    "max": round(max(vals), 4),
                    "sources": len(vals),
                }

        return result

    def sharp_vs_square_split(
        self, event_id: str, market_type: Optional[str] = None
    ) -> Dict[str, Any]:
        """Compare average odds between sharp and square bookmakers.

        Large differences may signal sharp-side value.
        """
        all_odds = self.get_all_odds(event_id, market_type)
        sharp_avg: Dict[str, float] = {}
        square_avg: Dict[str, float] = {}

        for src_name, src_odds in all_odds.items():
            source = next((s for s in self._sources if s.name == src_name), None)
            if source is None:
                continue
            target = sharp_avg if source.bookmaker_type in ("SHARP", "EXCHANGE") else square_avg

            for sel, odds in src_odds.items():
                if sel not in target:
                    target[sel] = []
                target[sel] = target[sel] if isinstance(target.get(sel), list) else [target.get(sel, odds)]
                # This is getting messy. Let me simplify.
        # Simplified implementation:
        sharp: Dict[str, List[float]] = defaultdict(list)
        square: Dict[str, List[float]] = defaultdict(list)

        for src_name, src_odds in all_odds.items():
            source = next((s for s in self._sources if s.name == src_name), None)
            bm_type = source.bookmaker_type if source else "MIXED"
            target = sharp if bm_type in ("SHARP", "EXCHANGE") else square
            for sel, odds in src_odds.items():
                target[sel].append(odds)

        comparison: Dict[str, Any] = {}
        all_sels = set(list(sharp.keys()) + list(square.keys()))
        for sel in all_sels:
            s_vals = sharp.get(sel, [])
            sq_vals = square.get(sel, [])
            s_avg = sum(s_vals) / len(s_vals) if s_vals else 0
            sq_avg = sum(sq_vals) / len(sq_vals) if sq_vals else 0
            comparison[sel] = {
                "sharp_avg": round(s_avg, 4),
                "square_avg": round(sq_avg, 4),
                "difference": round(s_avg - sq_avg, 4),
                "sharp_source_count": len(s_vals),
                "square_source_count": len(sq_vals),
            }

        return comparison
