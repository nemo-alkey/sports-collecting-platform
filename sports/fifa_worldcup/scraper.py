"""
sports/fifa_worldcup/scraper.py — FIFA World Cup schedule & standings scraper.

Handles group-stage vs knockout structure, group standings from tables,
and bracket progression (TBD slot detection).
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

WC_STAGES = {"group", "round_of_32", "round_of_16", "quarter_final", "semi_final", "third_place", "final"}


class FIFAWorldCupScraper(BaseSportScraper):
    def __init__(self, sport_name="fifa_worldcup", base_url="https://www.fifa.com/worldcup",
                 *, config_path=None, rate_limit_s=2.0, session=None):
        super().__init__(sport_name, base_url, rate_limit_s=rate_limit_s, session=session)
        if config_path is None: config_path = str(Path(__file__).resolve().parent / "config.yaml")
        self._config = self._load_config(config_path)
        self._teams: Dict[str, Dict] = {}
        self._build_team_cache()

    @staticmethod
    def _load_config(p):
        try:
            with open(p) as f: return yaml.safe_load(f).get("fifa_worldcup", {}) or {}
        except: return {}

    def _build_team_cache(self):
        for code, info in self._config.get("teams", {}).items():
            self._teams[code] = {"name": info.get("name",""), "group": info.get("group",""), "fifa_code": code}

    def _resolve(self, raw):
        norm = normalize_team_name(raw, "fifa_worldcup").lower()
        for code, info in self._teams.items():
            if norm in info["name"].lower() or code.lower() == norm:
                return info["name"], code
        return raw, ""

    # ---- abstract methods ----

    def fetch_schedule(self, start_date="", end_date="") -> List[Dict[str, Any]]:
        url = f"{self.base_url.rstrip('/')}/matches"
        soup = self.fetch_page(url)
        if not soup: return []

        events = []
        stage_sections = soup.find_all("div", class_=re.compile(r"(group-stage|knockout|round)", re.I))
        for section in stage_sections:
            # determine stage from heading
            header = section.find(["h2","h3"])
            stage = "group"
            if header:
                h_text = header.get_text(strip=True).lower()
                for s in WC_STAGES:
                    if s.replace("_"," ") in h_text:
                        stage = s; break
                if "final" in h_text and "semi" not in h_text and "quarter" not in h_text:
                    stage = "final"

            # group name (e.g. "Group A")
            group_name = ""
            if stage == "group":
                grp = section.find("span", class_=re.compile(r"group", re.I))
                group_name = grp.get_text(strip=True) if grp else ""

            matches = section.find_all(["div","tr"], class_=re.compile(r"match|game", re.I))
            for m in matches:
                ev = self._extract(m, stage, group_name, url)
                if ev: events.append(ev)

        logger.info("FIFA scraper: %d matches", len(events))
        return events

    def _extract(self, match, stage, group_name, source_url):
        home_el = match.find("span", class_=re.compile(r"home|team-a", re.I)) or match.find("div", class_=re.compile(r"home", re.I))
        away_el = match.find("span", class_=re.compile(r"away|team-b", re.I)) or match.find("div", class_=re.compile(r"away", re.I))
        venue_el = match.find("span", class_=re.compile(r"venue|stadium", re.I))
        time_el = match.find("time") or match.find("span", class_=re.compile(r"time|date", re.I))

        home_raw = home_el.get_text(strip=True) if home_el else ""
        away_raw = away_el.get_text(strip=True) if away_el else ""

        # TBD detection
        tbd = "tbd" in home_raw.lower() or "tbd" in away_raw.lower()
        if tbd:
            home_raw = home_raw if "tbd" not in home_raw.lower() else "TBD"
            away_raw = away_raw if "tbd" not in away_raw.lower() else "TBD"

        home_name, home_code = self._resolve(home_raw)
        away_name, away_code = self._resolve(away_raw)
        venue = venue_el.get_text(strip=True) if venue_el else "TBA"

        mt = time_el.get("datetime") if time_el and time_el.has_attr("datetime") else ""
        parsed = parse_sport_datetime(mt) if mt else None
        dt_str = mt or (parsed.isoformat() if parsed else utc_now().isoformat())

        eid_codes = f"{home_code or home_name}_{away_code or away_name}".lower().replace(" ","_")
        eid = f"wc_{stage}_{eid_codes}"

        participants = []
        if home_name and home_name != "TBD":
            participants.append({"external_id": home_code, "name": home_name, "type": "team", "home": True})
        if away_name and away_name != "TBD":
            participants.append({"external_id": away_code, "name": away_name, "type": "team", "home": False})

        return {
            "external_id": eid, "name": f"{away_name} vs {home_name}",
            "start_time": dt_str, "status": "scheduled", "venue": venue,
            "country_code": "", "round": stage, "group": group_name,
            "season": "2026", "tbd": tbd,
            "participants": participants,
            "raw_data": str(match)[:500],
        }

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        return {"external_id": event_id, "note": "detail scraping not yet implemented"}

    # ---- group standings ----

    def fetch_standings(self) -> Dict[str, List[Dict[str, Any]]]:
        """Scrape group standings tables. Returns {group_name: [team standings]}."""
        url = f"{self.base_url.rstrip('/')}/standings"
        soup = self.fetch_page(url)
        if not soup: return {}

        standings: Dict[str, List[Dict]] = {}
        for table in soup.find_all("table", class_=re.compile(r"standings|group", re.I)):
            caption = table.find("caption")
            group = caption.get_text(strip=True) if caption else "Unknown"
            rows = table.find_all("tr")[1:]  # skip header
            rows_data = []
            for row in rows:
                cells = row.find_all("td")
                if len(cells) < 4: continue
                rows_data.append({
                    "team": cells[0].get_text(strip=True),
                    "played": int(cells[1].get_text(strip=True)),
                    "points": int(cells[2].get_text(strip=True)) if len(cells) >= 3 else 0,
                })
            standings[group] = rows_data
        return standings
