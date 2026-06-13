"""
sports/mlb/stats_collector.py — MLB player stats from Stats API.

Fetches batting, pitching, and fielding splits per game, computes
rolling averages, and stores to ``PlayerStat``.
"""

from __future__ import annotations

import json, logging, time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import yaml

from core.stats_models import PlayerStat

logger = logging.getLogger(__name__)

try:
    import requests as _requests
except ImportError:
    _requests = None

MLB_API = "https://statsapi.mlb.com/api/v1"


class MLBStatsCollector:
    """Fetch MLB player stats from Stats API.

    Parameters
    ----------
    session: SQLAlchemy Session.
    rate_limit_s: delay between API calls (default 1.0s).
    """

    def __init__(self, session: Any = None, rate_limit_s: float = 1.0):
        self.session = session
        self.rate_limit_s = rate_limit_s
        self._last_call: float = 0.0

    def _rate_limit(self):
        elapsed = time.monotonic() - self._last_call
        if elapsed < self.rate_limit_s:
            time.sleep(self.rate_limit_s - elapsed)
        self._last_call = time.monotonic()

    def fetch_game_stats(self, game_pk: int) -> List[Dict[str, Any]]:
        """Fetch player stats for one game via ``GET /game/{gamePk}/boxscore``."""
        if _requests is None:
            return []
        self._rate_limit()
        url = f"{MLB_API}/game/{game_pk}/boxscore"
        try:
            resp = _requests.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception:
            logger.exception("MLB boxscore fetch failed for game %d", game_pk)
            return []
        return self._parse_boxscore(data, str(game_pk))

    def _parse_boxscore(self, data: Dict, game_pk: str) -> List[Dict[str, Any]]:
        stats: List[Dict[str, Any]] = []
        teams = data.get("teams", {})
        for side_key in ("away", "home"):
            side = teams.get(side_key, {})
            team_name = side.get("team", {}).get("name", "")
            players = side.get("players", {})
            for player_id, info in players.items():
                person = info.get("person", {})
                batting = info.get("stats", {}).get("batting", {})
                pitching = info.get("stats", {}).get("pitching", {})
                stats.append({
                    "sport_code": "mlb",
                    "external_id": str(player_id),
                    "name": person.get("fullName", ""),
                    "team": team_name,
                    "event_external_id": game_pk,
                    "metrics": {
                        "batting": {
                            "avg": batting.get("avg"),
                            "hits": batting.get("hits", 0),
                            "atBats": batting.get("atBats", 0),
                            "homeruns": batting.get("homeRuns", 0),
                            "rbi": batting.get("rbi", 0),
                            "strikeOuts": batting.get("strikeOuts", 0),
                            "obp": batting.get("obp"),
                            "slg": batting.get("slg"),
                            "ops": batting.get("ops"),
                        },
                        "pitching": {
                            "era": pitching.get("era"),
                            "inningsPitched": pitching.get("inningsPitched"),
                            "strikeOuts": pitching.get("strikeOuts", 0),
                            "hits": pitching.get("hits", 0),
                            "runs": pitching.get("runs", 0),
                            "earnedRuns": pitching.get("earnedRuns", 0),
                            "walks": pitching.get("baseOnBalls", 0),
                        },
                    },
                })
        return stats

    def store_game_stats(self, game_pk: int) -> int:
        """Fetch and persist stats for one game."""
        if self.session is None:
            return 0
        stats = self.fetch_game_stats(game_pk)
        count = 0
        for s in stats:
            ps = PlayerStat(
                sport_code="mlb",
                season="2026",
                external_id=s["external_id"],
                name=s["name"],
                team=s["team"],
                event_external_id=s["event_external_id"],
            )
            ps.set_metrics(s["metrics"])
            self.session.add(ps)
            count += 1
        self.session.commit()
        logger.info("Stored %d player stats for MLB game %s", count, game_pk)
        return count
