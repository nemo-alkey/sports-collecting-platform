"""
sports/indycar/scraper.py — IndyCar Series schedule & race weekend scraper.

Handles oval vs road course distinction, double-header events,
Indy 500 special treatment (double points, special qualifying format),
and push-to-pass context.
"""

from __future__ import annotations

import logging, re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.base_collector import BaseSportScraper
from core.utils import normalize_driver_name, parse_sport_datetime, utc_now

logger = logging.getLogger(__name__)

INDYCAR_TRACK_TYPES = {"oval", "road_course", "street_circuit"}


class IndyCarScheduleScraper(BaseSportScraper):
    def __init__(self, sport_name="indycar", base_url="https://www.indycar.com/schedule",
                 *, config_path=None, rate_limit_s=2.0, session=None):
        super().__init__(sport_name, base_url, rate_limit_s=rate_limit_s, session=session)
        if config_path is None: config_path = str(Path(__file__).resolve().parent / "config.yaml")
        self._config = self._load_config(config_path)
        self._drivers: Dict[int, Dict] = {}
        self._driver_by_name: Dict[str, int] = {}
        self._build_driver_cache()
        self._double_points = set(self._config.get("double_points_races", []))

    @staticmethod
    def _load_config(p):
        try:
            with open(p) as f: return yaml.safe_load(f).get("indycar", {}) or {}
        except: return {}

    def _build_driver_cache(self):
        for did_str, info in self._config.get("drivers", {}).items():
            did = int(did_str)
            self._drivers[did] = info
            for key in (info.get("name","").lower(), str(info.get("number",""))):
                if key: self._driver_by_name[key] = did

    def _resolve_driver(self, raw):
        norm = normalize_driver_name(raw).lower()
        did = self._driver_by_name.get(norm)
        name = self._drivers.get(did, {}).get("name", raw) if did else raw
        return name, did or 0

    def _classify_track(self, track_name):
        tracks = self._config.get("tracks", {})
        key = track_name.lower().replace(" ","_")
        for tk, info in tracks.items():
            if tk in key or key in tk:
                return info.get("type", "road_course"), info.get("avg_cautions", 3.0)
        return "road_course", 3.0

    def _is_indy500(self, race_name):
        return "indy 500" in race_name.lower() or "indianapolis 500" in race_name.lower()

    def _is_double_points(self, race_name):
        for dp in self._double_points:
            if dp.lower().replace("_"," ") in race_name.lower():
                return True
        return False

    # ---- abstract methods ----

    def fetch_schedule(self, start_date="", end_date="") -> List[Dict[str, Any]]:
        url = f"{self.base_url.rstrip('/')}/schedule"
        soup = self.fetch_page(url)
        if not soup: return []

        events = []
        race_rows = soup.find_all(["div","tr"], class_=re.compile(r"race|event|round", re.I))
        for row in race_rows:
            ev = self._extract(row, url)
            if ev: events.append(ev)

        logger.info("IndyCar scraper: %d races", len(events))
        return events

    def _extract(self, row, source_url):
        name_el = row.find(["h3","span"], class_=re.compile(r"race|name|title", re.I))
        track_el = row.find(["span","div"], class_=re.compile(r"track|venue", re.I))
        date_el = row.find("time") or row.find("span", class_=re.compile(r"date|time", re.I))
        laps_el = row.find(["span","div"], class_=re.compile(r"laps|distance", re.I))

        race_name = name_el.get_text(strip=True) if name_el else "Unknown Race"
        track_name = track_el.get_text(strip=True) if track_el else ""
        race_date = ""
        if date_el:
            race_date = date_el.get("datetime") if date_el.has_attr("datetime") else date_el.get_text(strip=True)
        parsed = parse_sport_datetime(race_date) if race_date else None
        dt_str = race_date or (parsed.isoformat() if parsed else utc_now().isoformat())
        laps = int((laps_el.get_text(strip=True) if laps_el else "0").replace(" laps","").replace("L","")) or 0

        track_type, avg_cautions = self._classify_track(track_name)
        is_indy500 = self._is_indy500(race_name)
        double_pts = self._is_double_points(race_name)

        eid = f"indycar_{race_name.lower().replace(' ','_')}"
        return {
            "external_id": eid, "name": race_name,
            "start_time": dt_str, "status": "scheduled",
            "venue": track_name, "country_code": "US",
            "round": f"Round ??", "season": str(self._config.get("season", datetime.now().year)),
            "track_type": track_type, "scheduled_laps": laps,
            "avg_cautions": avg_cautions,
            "indy_500": is_indy500, "double_points": double_pts,
            "participants": [],
            "raw_data": str(row)[:500],
        }

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        base = self.base_url.rstrip("/")
        url = f"{base}/race/{event_id}"
        soup = self.fetch_page(url)
        if not soup: return {"external_id": event_id}

        entries = []
        driver_rows = soup.find_all(["div","tr"], class_=re.compile(r"driver|entry", re.I))
        for dr in driver_rows[:40]:
            name_el = dr.find("span", class_=re.compile(r"name", re.I))
            car_el = dr.find("span", class_=re.compile(r"car|number", re.I))
            if name_el:
                raw = name_el.get_text(strip=True)
                name, did = self._resolve_driver(raw)
                entries.append({"driver_id": did, "name": name, "number": car_el.get_text(strip=True) if car_el else ""})

        return {"external_id": event_id, "entries": entries, "qualifying": [], "raw_data": str(soup)[:1000]}
