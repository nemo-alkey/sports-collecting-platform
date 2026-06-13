"""
sports/afl/stats_collector.py — AFL player stats from AFL Tables.

Scrapes disposals, goals, marks, tackles, hitouts, fantasy points.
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


class AFLStatsCollector:
    """Scrape AFL player stats from afltables.com or afl.com.au."""

    def __init__(self, session: Any = None):
        self.session = session

    def fetch_match_stats(self, match_url: str) -> List[Dict[str, Any]]:
        if _requests is None or _BeautifulSoup is None:
            return []
        try:
            resp = _requests.get(match_url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            return []

        stats: List[Dict[str, Any]] = []
        # AFL Tables uses wide tables with player stats
        rows = soup.select("table.statistics tr, table.player-stats tr")
        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 12:
                continue
            name_el = cells[0].find("a") or cells[0]
            name = name_el.get_text(strip=True)
            stats.append({
                "sport_code": "afl",
                "name": name,
                "metrics": {
                    "disposals": self._p_int(cells, 1),
                    "kicks": self._p_int(cells, 2),
                    "handballs": self._p_int(cells, 3),
                    "marks": self._p_int(cells, 4),
                    "tackles": self._p_int(cells, 5),
                    "hitouts": self._p_int(cells, 6),
                    "goals": self._p_int(cells, 7),
                    "behinds": self._p_int(cells, 8),
                    "fantasy_points": self._p_int(cells, 9),
                },
            })
        return stats

    @staticmethod
    def _p_int(cells: List, idx: int) -> int:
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
                sport_code="afl",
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
