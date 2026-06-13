"""
core/odds_provider.py — Shared odds-fetching interface for all sports collectors.

Extracted from the MLB collector pattern so NRL, AFL, and future sports
can reuse the same bookmaker-integration logic.  Currently targets
The Odds API (``the-odds-api.com``); swap in another provider by
subclassing and overriding ``_build_url`` / ``_parse_response``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import requests

from core.base_collector import SourceConfig
from core.utils import utc_now

logger = logging.getLogger(__name__)

# Default mapping from The Odds API market keys → internal market_type.
DEFAULT_MARKET_MAP: Dict[str, str] = {
    "h2h": "WIN",
    "spreads": "SPREAD",
    "totals": "TOTAL",
}


class OddsProvider:
    """Fetch and normalise betting odds from a bookmaker API.

    Parameters
    ----------
    source:
        ``SourceConfig`` for the odds API (base URL, API key, rate limit).
    market_map:
        Mapping from upstream market keys to internal ``market_type`` values
        (e.g. ``{"h2h": "WIN", "spreads": "SPREAD", "totals": "TOTAL"}``).
    env_api_key:
        Name of an environment variable that holds the API key.  Falls back
        to ``source.api_key`` when the env var is unset.
    """

    def __init__(
        self,
        source: SourceConfig,
        market_map: Optional[Dict[str, str]] = None,
        *,
        env_api_key: str = "ODDS_API_KEY",
    ) -> None:
        self.source = source
        self.market_map: Dict[str, str] = market_map or DEFAULT_MARKET_MAP
        self._env_key = env_api_key

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def fetch(
        self,
        sport_key: str,
        event_id: str,
        *,
        regions: Optional[List[str]] = None,
        market_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return normalised odds entries for *event_id* in *sport_key*.

        Returns an empty list on any error (network, auth, parse failure).
        """
        try:
            regions_str = ",".join(regions or ["au", "us"])
            api_key = os.getenv(self._env_key) or self.source.api_key or ""

            params: Dict[str, Any] = {
                "apiKey": api_key,
                "regions": regions_str,
                "markets": ",".join(self.market_map.keys()),
                "oddsFormat": "decimal",
            }
            if market_type:
                params["markets"] = market_type

            url = self._build_url(sport_key, event_id)
            resp = requests.get(url, params=params, timeout=self.source.timeout_s)
            resp.raise_for_status()
            raw = resp.json()
            return self._parse_response(raw, event_id)
        except Exception:
            logger.exception(
                "Odds fetch failed for sport=%s event=%s", sport_key, event_id
            )
            return []

    # ------------------------------------------------------------------
    # Hook points for subclasses
    # ------------------------------------------------------------------

    def _build_url(self, sport_key: str, event_id: str) -> str:
        """Construct the full odds-API URL.

        Default: ``{base}/sports/{sport_key}/events/{event_id}/odds``
        (The Odds API v4 convention).
        """
        base = self.source.base_url.rstrip("/")
        return f"{base}/sports/{sport_key}/events/{event_id}/odds"

    def _parse_response(
        self, raw: Any, event_id: str
    ) -> List[Dict[str, Any]]:
        """Normalise the odds-API JSON into the platform's odds schema.

        Each returned dict has keys:
        ``event_id``, ``market_type``, ``market_name``, ``bookmaker``,
        ``team_external_id``, ``selection``, ``odds``, ``line``,
        ``timestamp``, ``provider``.
        """
        if isinstance(raw, dict):
            raw = [raw]

        entries: List[Dict[str, Any]] = []
        for game_odds in raw if isinstance(raw, list) else []:
            for bookmaker in game_odds.get("bookmakers", []):
                bookie_key = bookmaker.get("key", "unknown")
                for market in bookmaker.get("markets", []):
                    api_key = market.get("key", "")
                    internal_type = self.market_map.get(api_key, api_key.upper())
                    for outcome in market.get("outcomes", []):
                        name = outcome.get("name", "")
                        odds_value = outcome.get("price")
                        if odds_value is None:
                            continue
                        entries.append({
                            "event_id": event_id,
                            "market_type": internal_type,
                            "market_name": f"{internal_type} ({bookie_key})",
                            "bookmaker": bookie_key,
                            "team_external_id": str(outcome.get("team_id", "")),
                            "selection": name,
                            "odds": float(odds_value),
                            "line": outcome.get("point"),
                            "timestamp": utc_now().isoformat(),
                            "provider": bookie_key,
                            "raw_data": outcome,
                        })
        return entries
