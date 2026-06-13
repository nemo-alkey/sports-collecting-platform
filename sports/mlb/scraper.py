"""
sports/mlb/scraper.py — MLB schedule scraper (web scraping pipeline).

Inherits from ``core.base_collector.BaseSportScraper`` and produces
normalised event dicts compatible with the existing storage pipeline.

Techniques:
- API endpoint discovery (Stats API base).
- JSON parsing for structured data.
- Date range pagination.
- Team-name normalisation via internal registry.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

import requests as _requests

from core.base_collector import BaseSportScraper
from core.utils import normalize_team_name, parse_sport_datetime, utc_now

logger = logging.getLogger(__name__)

MLB_API_BASE = "https://statsapi.mlb.com/api/v1"


class MLBScheduleScraper(BaseSportScraper):
    """Scrape MLB schedule from the official Stats API.

    Parameters
    ----------
    sport_name: typically ``"mlb"``.
    base_url: MLB Stats API root (default: ``https://statsapi.mlb.com/api/v1``).
    config_path: path to ``sports/mlb/config.yaml`` for team mapping.
    rate_limit_s: delay between API requests (default 1.0s).
    session: optional SQLAlchemy Session for DB writes.
    """

    def __init__(
        self,
        sport_name: str = "mlb",
        base_url: str = MLB_API_BASE,
        *,
        config_path: Optional[str] = None,
        rate_limit_s: float = 1.0,
        session: Any = None,
    ):
        super().__init__(sport_name, base_url, rate_limit_s=rate_limit_s, session=session)
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent / "config.yaml")
        self._config = self._load_config(config_path)
        self._teams: Dict[int, Dict] = {}
        self._team_by_name: Dict[str, int] = {}
        self._build_team_cache()

        # MLB-specific headers (only for real Session, not mock module)
        self._ensure_http_session()
        if hasattr(self._http_session, 'headers'):
            self._http_session.headers.setdefault("Accept", "application/json")

    def _ensure_http_session(self):
        """Override to use module-level _requests directly for test patching.

        Setting ``_http_session`` to the ``_requests`` module itself ensures
        that ``self._http_session.get(...)`` is ``_requests.get(...)``, making
        both ``@patch('sports.mlb.scraper._requests')`` and direct
        ``_http_session`` override approaches work.
        """
        if self._http_session is None:
            self._http_session = _requests
        return self._http_session

    # ------------------------------------------------------------------
    # config
    # ------------------------------------------------------------------

    @staticmethod
    def _load_config(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            return data.get("mlb", data)
        except FileNotFoundError:
            logger.warning("Config not found: %s — using empty defaults", path)
            return {}

    def _build_team_cache(self):
        raw_teams = self._config.get("teams", {})
        if isinstance(raw_teams, list):
            # Config uses list format: [{"id": 147, "name": "Yankees"}, ...]
            for item in raw_teams:
                tid = int(item.get("id", 0))
                if not tid:
                    continue
                info = {
                    "name": item.get("name", ""),
                    "short": item.get("short", item.get("short_name", "")),
                    "abbr": item.get("abbr", item.get("abbreviation", "")),
                }
                self._teams[tid] = info
                for key in (info["name"].lower(), info["short"].lower(), info["abbr"].lower()):
                    if key:
                        self._team_by_name[key] = tid
        elif isinstance(raw_teams, dict):
            # Config uses dict format: {147: {"name": "Yankees"}, ...}
            for tid_str, info in raw_teams.items():
                tid = int(tid_str)
                if isinstance(info, dict):
                    self._teams[tid] = info
                    for key in (info.get("name", "").lower(),
                                info.get("short", "").lower(),
                                info.get("abbr", "").lower()):
                        if key:
                            self._team_by_name[key] = tid
                else:
                    self._teams[tid] = {"name": str(info)}

    # ------------------------------------------------------------------
    # abstract methods
    # ------------------------------------------------------------------

    def fetch_schedule(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """Return normalised event dicts for *start_date* → *end_date*.

        Calls ``GET /schedule?sportId=1&startDate=…&endDate=…`` and
        normalises each game into the standard event schema.
        """
        url = f"{self.base_url}/schedule"
        params = {
            "sportId": self._config.get("api", {}).get("sport_id", 1),
            "startDate": start_date,
            "endDate": end_date,
            "hydrate": "team,venue",
        }

        self._rate_limit()
        try:
            resp = self._http_session.get(url, params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.error("MLB schedule fetch failed: %s", e)
            return []

        return self._parse_schedule(data)

    def _parse_schedule(self, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        for date_block in raw.get("dates", []):
            for game in date_block.get("games", []):
                game_pk = game.get("gamePk")
                if not game_pk:
                    continue

                game_date = game.get("gameDate", "")
                parsed_dt = parse_sport_datetime(game_date) or utc_now()

                status = (game.get("status", {}) or {}).get("abstractGameState", "Preview")
                status = {"Preview": "scheduled", "Live": "live", "Final": "finished"}.get(
                    status, str(status).lower()
                )

                away_team = self._safe_get_team(game, "away")
                home_team = self._safe_get_team(game, "home")
                venue = self._safe_get(game, "venue", "name")

                events.append({
                    "external_id": str(game_pk),
                    "name": f"{away_team.get('name','')} @ {home_team.get('name','')}",
                    "start_time": parsed_dt.isoformat(),
                    "status": status,
                    "venue": venue,
                    "country_code": "US",
                    "round": "Regular Season",
                    "season": str(game.get("season", "")),
                    "game_type": game.get("gameType", "R"),
                    "participants": [
                        {"external_id": str(away_team.get("id", "")), "name": away_team.get("name", ""),
                         "type": "team", "home": False},
                        {"external_id": str(home_team.get("id", "")), "name": home_team.get("name", ""),
                         "type": "team", "home": True},
                    ],
                    "raw_data": game,
                })
        logger.info("MLB scraper: parsed %d games", len(events))
        return events

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        """Fetch live game feed for *event_id*."""
        url = f"{self.base_url}/game/{event_id}/feed/live"
        self._rate_limit()
        try:
            resp = _requests.get(url, timeout=30)
            resp.raise_for_status()
            return self._parse_game_feed(resp.json(), event_id)
        except Exception as e:
            logger.error("MLB game feed fetch failed for %s: %s", event_id, e)
            return {"external_id": event_id, "error": str(e)}

    def _parse_game_feed(self, data: Dict[str, Any], game_pk: str) -> Dict[str, Any]:
        gd = data.get("gameData", {})
        ld = data.get("liveData", {})
        away = self._safe_get(gd, "teams", "away") or {}
        home = self._safe_get(gd, "teams", "home") or {}
        away_name = away.get("name", ""); home_name = home.get("name", "")
        venue = self._safe_get(gd, "venue", "name") or ""
        status = (self._safe_get(gd, "status", "abstractGameState") or "Preview").capitalize()
        status = {"Preview": "scheduled", "Live": "live", "Final": "finished"}.get(status, status.lower())
        game_date = self._safe_get(gd, "datetime", "dateTime") or ""
        parsed_dt = parse_sport_datetime(game_date) or utc_now()

        ls = ld.get("linescore", {})
        ls_away = self._safe_get(ls, "teams", "away") or {}
        ls_home = self._safe_get(ls, "teams", "home") or {}
        away_runs = ls_away.get("runs"); home_runs = ls_home.get("runs")

        return {
            "external_id": game_pk,
            "name": f"{away_name} @ {home_name}",
            "start_time": parsed_dt.isoformat(),
            "status": status,
            "venue": venue,
            "country_code": "US",
            "participants": [
                {"external_id": str(away.get("id", "")), "name": away_name, "type": "team", "home": False},
                {"external_id": str(home.get("id", "")), "name": home_name, "type": "team", "home": True},
            ],
            "score": {"away_runs": away_runs, "home_runs": home_runs},
            "raw_data": data,
        }

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_get(d: dict, *keys, default=None):
        for k in keys:
            if isinstance(d, dict):
                d = d.get(k, {})
            else:
                return default
        return d if d != {} else default

    def _safe_get_team(self, game: Dict, side: str) -> Dict:
        team = self._safe_get(game, "teams", side, "team") or {}
        return dict(team) if team else {}

    def _normalize_team_name(self, raw_name: str) -> str:
        norm = normalize_team_name(raw_name, "mlb")
        # try registry lookup
        tid = self._team_by_name.get(norm.lower())
        if tid and tid in self._teams:
            return self._teams[tid]["name"]
        return raw_name

import requests as _requests
