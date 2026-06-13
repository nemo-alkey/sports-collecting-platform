"""
sports/nrl/stats_collector.py — NRL player stats from match centre pages.

Scrapes fantasy points, tries, goals, tackles, run metres, etc.
"""

from __future__ import annotations

import json, logging, re
from typing import Any, Dict, List, Optional

from core.stats_models import PlayerStat

logger = logging.getLogger(__name__)

try:
    import requests as _requests
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _requests = None
    _BeautifulSoup = None


class NRLStatsCollector:
    """Scrape NRL player stats from NRL.com match centre."""

    def __init__(self, session: Any = None):
        self.session = session

    def fetch_match_stats(self, match_url: str) -> List[Dict[str, Any]]:
        """Scrape player stats from an NRL match centre page."""
        if _requests is None or _BeautifulSoup is None:
            return []

        try:
            resp = _requests.get(match_url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            logger.exception("NRL stats fetch failed for %s", match_url)
            return []

        stats: List[Dict[str, Any]] = []
        # NRL.com player-stat table rows
        rows = soup.select("table.player-stats tbody tr, .player-stats__table tr")
        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 8:
                continue
            name_el = row.select_one(".player-name, [data-player-name]")
            if not name_el:
                continue
            name = name_el.get_text(strip=True)
            stats.append({
                "sport_code": "nrl",
                "name": name,
                "metrics": {
                    "tries": self._parse_int(cells, 1),
                    "goals": self._parse_int(cells, 2),
                    "field_goals": self._parse_int(cells, 3),
                    "try_assists": self._parse_int(cells, 4),
                    "tackles": self._parse_int(cells, 5),
                    "run_metres": self._parse_int(cells, 6),
                    "fantasy_points": self._parse_int(cells, 7),
                },
            })
        return stats

    @staticmethod
    def _parse_int(cells: List, idx: int) -> int:
        try:
            return int(cells[idx].get_text(strip=True))
        except (IndexError, ValueError):
            return 0

    def store_match_stats(self, match_url: str, match_external_id: str) -> int:
        if self.session is None:
            return 0
        stats = self.fetch_match_stats(match_url)
        count = 0
        for s in stats:
            ps = PlayerStat(
                sport_code="nrl",
                season="2026",
                external_id=s["name"].lower().replace(" ", "_"),
                name=s["name"],
                event_external_id=match_external_id,
            )
            ps.set_metrics(s["metrics"])
            self.session.add(ps)
            count += 1
        self.session.commit()
        return count
