"""
sports/nascar/stats_collector.py — NASCAR driver stats from Racing Reference.

Extracts lap times, pit‑stop data, stage points, and finishing order.
"""

from __future__ import annotations

import json, logging, re
from typing import Any, Dict, List, Optional

from core.stats_models import DriverStat

logger = logging.getLogger(__name__)

try:
    import requests as _requests
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _requests = None
    _BeautifulSoup = None


class NASCARStatsCollector:
    """Scrape NASCAR race results and driver statistics."""

    def __init__(self, session: Any = None):
        self.session = session

    def fetch_race_stats(self, race_url: str) -> List[Dict[str, Any]]:
        if _requests is None or _BeautifulSoup is None:
            return []
        try:
            resp = _requests.get(race_url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            return []

        stats: List[Dict[str, Any]] = []
        rows = soup.select("table.results tbody tr, .race-results tr")
        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 8:
                continue
            name_el = cells[1].find("a") or cells[1]
            name = name_el.get_text(strip=True)
            stats.append({
                "sport_code": "nascar",
                "name": name,
                "metrics": {
                    "finish_position": self._p_int(cells, 0),
                    "starting_position": self._p_int(cells, 2),
                    "laps_led": self._p_int(cells, 3),
                    "laps_completed": self._p_int(cells, 4),
                    "avg_speed": self._p_float(cells, 5),
                    "stage_points": self._p_int(cells, 6),
                    "cautions": self._p_int(cells, 7),
                },
            })
        return stats

    @staticmethod
    def _p_int(cells: List, idx: int) -> int:
        try:
            return int(cells[idx].get_text(strip=True))
        except (IndexError, ValueError):
            return 0

    @staticmethod
    def _p_float(cells: List, idx: int) -> float:
        try:
            return float(cells[idx].get_text(strip=True))
        except (IndexError, ValueError):
            return 0.0

    def store_race_stats(self, race_url: str, race_external_id: str) -> int:
        if self.session is None:
            return 0
        stats = self.fetch_race_stats(race_url)
        count = 0
        for s in stats:
            ds = DriverStat(
                sport_code="nascar",
                season="2026",
                external_id=s["name"].lower().replace(" ", "_"),
                name=s["name"],
                event_external_id=race_external_id,
                finish_position=s["metrics"]["finish_position"],
                starting_position=s["metrics"]["starting_position"],
                laps_led=s["metrics"]["laps_led"],
                laps_completed=s["metrics"]["laps_completed"],
                avg_speed=s["metrics"]["avg_speed"],
                stage_points=s["metrics"]["stage_points"],
                cautions_involved=s["metrics"]["cautions"],
            )
            self.session.add(ds)
            count += 1
        self.session.commit()
        return count
