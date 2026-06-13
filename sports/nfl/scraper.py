"""
sports/nfl/scraper.py — NFL schedule scraper using ESPN API.

Inherits from ``core.base_collector.BaseSportScraper``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.base_collector import BaseSportScraper

logger = logging.getLogger(__name__)

ESPN_NFL_API = "https://site.api.espn.com/apis/site/v2/sports/football/nfl"


class NFLScheduleScraper(BaseSportScraper):
    """Scrape NFL schedule from ESPN's public API.

    Parameters
    ----------
    sport_name: ``"nfl"``.
    base_url: ESPN NFL API root.
    rate_limit_s: delay between requests (default 1.0s).
    session: optional SQLAlchemy Session.
    """

    def __init__(
        self,
        sport_name: str = "nfl",
        base_url: str = ESPN_NFL_API,
        *,
        rate_limit_s: float = 1.0,
        session: Any = None,
    ):
        super().__init__(sport_name, base_url, rate_limit_s=rate_limit_s, session=session)
        self._ensure_http_session()
        self._http_session.headers.setdefault("Accept", "application/json")

    # ------------------------------------------------------------------
    # abstract methods
    # ------------------------------------------------------------------

    def fetch_schedule(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """Fetch NFL scoreboard for a date range via ESPN API."""
        import requests as _requests

        # ESPN scoreboard endpoint — accepts date params
        url = f"{self.base_url}/scoreboard"
        params = {"dates": start_date.replace("-", "")}

        self._rate_limit()
        try:
            resp = self._http_session.get(url, params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            return self._parse_scoreboard(data)
        except Exception as e:
            logger.error("ESPN NFL scoreboard fetch failed: %s", e)
            return []

    def _parse_scoreboard(self, data: Dict) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        for event in data.get("events", []):
            eid = event.get("id", "")
            if not eid:
                continue

            name = event.get("name", "")
            date_str = event.get("date", "")
            status_info = event.get("status", {}).get("type", {})
            status = status_info.get("name", "Scheduled").lower()
            status = {"status_scheduled": "scheduled", "status_in_progress": "live",
                      "status_final": "finished"}.get(status_info.get("id", ""), status)

            competitions = event.get("competitions", [{}])
            comp = competitions[0] if competitions else {}
            venue_info = comp.get("venue", {})

            # Extract team participants
            competitors = comp.get("competitors", [])
            participants = []
            for team in competitors:
                tid = str(team.get("id", ""))
                tname = team.get("team", {}).get("name", team.get("team", {}).get("displayName", ""))
                is_home = team.get("homeAway") == "home"
                participants.append({
                    "external_id": tid,
                    "name": tname,
                    "type": "team",
                    "home": is_home,
                })

            events.append({
                "external_id": str(eid),
                "name": name,
                "start_time": date_str,
                "status": status,
                "venue": venue_info.get("fullName", venue_info.get("name", "")),
                "country_code": "US",
                "round": f"Week {comp.get('week', {}).get('number', '')}" if comp.get("week") else "",
                "season": str(comp.get("season", {}).get("year", "")),
                "participants": participants,
                "raw_data": event,
            })

        logger.info("NFL scraper: parsed %d events", len(events))
        return events

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        """Fetch detailed game summary from ESPN."""
        import requests as _requests

        url = f"{self.base_url}/summary"
        params = {"event": event_id}

        self._rate_limit()
        try:
            resp = self._http_session.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return self._parse_summary(resp.json(), event_id)
        except Exception as e:
            logger.error("ESPN NFL summary fetch failed for %s: %s", event_id, e)
            return {"external_id": event_id, "error": str(e)}

    def _parse_summary(self, data: Dict, event_id: str) -> Dict[str, Any]:
        return {
            "external_id": event_id,
            "name": data.get("header", {}).get("name", ""),
            "status": "finished" if data.get("header", {}).get("completed", False) else "scheduled",
            "raw_data": data,
        }
