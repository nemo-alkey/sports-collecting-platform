"""
sports/afl/scraper.py — AFL fixture scraper.

CSS-selector targeting for AFL draw page, handling bye rounds
and extracting venue-specific home-field-advantage data from config.
"""

from __future__ import annotations

import logging, re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.base_collector import BaseSportScraper
from core.utils import normalize_team_name, parse_sport_datetime, utc_now

logger = logging.getLogger(__name__)


class AFLScheduleScraper(BaseSportScraper):
    def __init__(self, sport_name="afl", base_url="https://www.afl.com.au/fixture",
                 *, config_path=None, rate_limit_s=2.0, session=None):
        super().__init__(sport_name, base_url, rate_limit_s=rate_limit_s, session=session)
        if config_path is None: config_path = str(Path(__file__).resolve().parent / "config.yaml")
        self._config = self._load_config(config_path)
        self._teams: Dict[int, Dict] = {}
        self._team_by_name: Dict[str, int] = {}
        self._build_team_cache()
        self._byes: Dict[str, str] = {}  # round_str → team_name for bye detection

    @staticmethod
    def _load_config(p):
        try:
            with open(p) as f: return yaml.safe_load(f).get("afl", {}) or {}
        except: return {}

    def _build_team_cache(self):
        for tid_str, info in self._config.get("teams", {}).items():
            tid = int(tid_str)
            self._teams[tid] = info
            for key in (info.get("name","").lower(), info.get("short","").lower(), info.get("abbr","").lower()):
                if key: self._team_by_name[key] = tid

    def _get_hfa(self, venue: str, team_name: str) -> float:
        """Return venue HFA with tenant-specific bonuses from config."""
        gh = self._config.get("ground_hfa", {})
        key = venue.lower().replace(" ","_")
        ground = gh.get(key, {})
        if isinstance(ground, (int, float)):
            return float(ground)
        default = ground.get("default_hfa", 10.0) if isinstance(ground, dict) else 10.0
        norm = team_name.lower().replace(" ","_")
        return float(ground.get("tenants", {}).get(norm, default)) if isinstance(ground, dict) else default

    def _resolve_team(self, raw):
        norm = normalize_team_name(raw, "afl").lower()
        tid = self._team_by_name.get(norm)
        name = self._teams.get(tid, {}).get("name", raw) if tid else raw
        return name, tid or 0

    # ---- abstract methods ----

    def fetch_schedule(self, start_date="", end_date="") -> List[Dict[str, Any]]:
        url = f"{self.base_url.rstrip('/')}/fixture"
        soup = self.fetch_page(url)
        if not soup: return []

        events = []
        round_sections = soup.find_all("div", class_=re.compile(r"round", re.I))
        if not round_sections:
            round_sections = soup.select("[class*='round'], [class*='fixture']")

        for section in round_sections:
            header = section.find(["h2","h3"], class_=re.compile(r"round", re.I))
            round_text = header.get_text(strip=True) if header else "Unknown Round"
            matches = section.find_all(["div","tr"], class_=re.compile(r"match", re.I))

            for m in matches:
                ev = self._extract(m, round_text, url)
                if ev: events.append(ev)

            # detect bye: teams listed with no opponent
            byes = section.find_all("span", class_=re.compile(r"bye", re.I))
            for b in byes:
                team_name = b.get_text(strip=True)
                self._byes[round_text] = team_name
                logger.info("AFL bye detected: %s (round %s)", team_name, round_text)

        logger.info("AFL scraper: %d matches, %d byes", len(events), len(self._byes))
        return events

    def _extract(self, match, round_text, source_url):
        home_el = match.find("span", class_=re.compile(r"home", re.I)) or match.find("div", class_=re.compile(r"home", re.I))
        away_el = match.find("span", class_=re.compile(r"away", re.I)) or match.find("div", class_=re.compile(r"away", re.I))
        venue_el = match.find("span", class_=re.compile(r"venue|ground", re.I))
        time_el = match.find("time") or match.find("span", class_=re.compile(r"time|date", re.I))

        home_raw = home_el.get_text(strip=True) if home_el else ""
        away_raw = away_el.get_text(strip=True) if away_el else ""
        if not home_raw or not away_raw:
            spans = match.find_all("span")
            teams = [s.get_text(strip=True) for s in spans if len(s.get_text(strip=True)) > 2]
            if len(teams) >= 2: home_raw, away_raw = teams[0], teams[1]
            else: return None

        home_name, home_id = self._resolve_team(home_raw)
        away_name, away_id = self._resolve_team(away_raw)
        venue = venue_el.get_text(strip=True) if venue_el else "TBA"

        mt = time_el.get("datetime") if time_el and time_el.has_attr("datetime") else ""
        parsed = parse_sport_datetime(mt) if mt else None
        dt_str = mt or (parsed.isoformat() if parsed else utc_now().isoformat())

        eid = f"afl_{home_name.lower().replace(' ','_')}_{away_name.lower().replace(' ','_')}_{round_text.lower().replace(' ','_')}"
        return {
            "external_id": eid, "name": f"{away_name} @ {home_name}",
            "start_time": dt_str, "status": "scheduled", "venue": venue,
            "country_code": "AU", "round": round_text,
            "season": str(self._config.get("season", datetime.now().year)),
            "participants": [
                {"external_id": str(away_id), "name": away_name, "type": "team", "home": False},
                {"external_id": str(home_id), "name": home_name, "type": "team", "home": True},
            ],
            "hfa_boost": self._get_hfa(venue, home_name),
            "raw_data": str(match)[:500],
        }

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        return {"external_id": event_id, "note": "detail scraping not yet implemented"}
