"""
sports/nrl/scraper.py — NRL draw / schedule scraper.

Inherits from ``core.base_collector.BaseSportScraper`` and uses
CSS-selector targeting to extract match data from NRL fixture pages.

Techniques:
- CSS selector targeting with BeautifulSoup.
- Table / div row navigation (.find_all, .select).
- Regular expression for round-name extraction.
- Team-name normalisation via internal config registry.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.base_collector import BaseSportScraper
from core.utils import normalize_team_name, parse_sport_datetime, utc_now

logger = logging.getLogger(__name__)


class NRLScheduleScraper(BaseSportScraper):
    """Scrape NRL draw / fixtures from the official website.

    Parameters
    ----------
    sport_name: ``"nrl"``.
    base_url: NRL draw page (default ``https://www.nrl.com/draw``).
    config_path: path to ``sports/nrl/config.yaml`` for team registry.
    rate_limit_s: delay between requests (default 2.0s).
    session: optional SQLAlchemy Session.
    """

    def __init__(
        self,
        sport_name: str = "nrl",
        base_url: str = "https://www.nrl.com/draw",
        *,
        config_path: Optional[str] = None,
        rate_limit_s: float = 2.0,
        session: Any = None,
    ):
        super().__init__(sport_name, base_url, rate_limit_s=rate_limit_s, session=session)
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent / "config.yaml")
        self._config = self._load_config(config_path)
        self._teams: Dict[int, Dict] = {}
        self._team_by_name: Dict[str, int] = {}
        self._build_team_cache()

    # ------------------------------------------------------------------
    # config
    # ------------------------------------------------------------------

    @staticmethod
    def _load_config(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            return data.get("nrl", data)
        except FileNotFoundError:
            logger.warning("NRL config not found: %s — using empty defaults", path)
            return {}

    def _build_team_cache(self):
        for tid_str, info in self._config.get("teams", {}).items():
            tid = int(tid_str)
            self._teams[tid] = info
            for key in (info.get("name", "").lower(),
                        info.get("short", "").lower(),
                        info.get("abbr", "").lower()):
                if key:
                    self._team_by_name[key] = tid

    # ------------------------------------------------------------------
    # abstract methods
    # ------------------------------------------------------------------

    def fetch_schedule(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """Scrape NRL draw page and return normalised event dicts."""
        url = f"{self.base_url.rstrip('/')}/draw"
        soup = self.fetch_page(url)
        if soup is None:
            logger.error("Failed to fetch NRL draw page")
            return []

        events: List[Dict[str, Any]] = []
        # CSS selector targeting — NRL.com uses class-based sections
        round_sections = soup.find_all("div", class_=re.compile(r"(round|fixture)", re.I))
        if not round_sections:
            round_sections = soup.select("[class*='round'], [class*='fixture']")

        for section in round_sections:
            # Round name
            round_header = section.find(["h2", "h3"], class_=re.compile(r"(round|title)", re.I))
            round_text = round_header.get_text(strip=True) if round_header else "Unknown Round"

            # Match rows
            match_rows = section.find_all(["div", "tr"], class_=re.compile(r"match", re.I))
            for match in match_rows:
                event = self._extract_match(match, round_text, url)
                if event:
                    events.append(event)

        logger.info("NRL scraper: parsed %d matches", len(events))
        return events

    def _extract_match(
        self, match: Any, round_text: str, source_url: str
    ) -> Optional[Dict[str, Any]]:
        """Parse a single match element into a normalised event dict."""
        # Try common class patterns
        home_el = self._first(match, "span", r"(home|team-a)", fallback_tag="div")
        away_el = self._first(match, "span", r"(away|team-b)", fallback_tag="div")
        venue_el = self._first(match, "span", r"(venue|location)", fallback_tag="div")
        time_el = match.find("time") or match.find("span", class_=re.compile(r"time|date|kickoff", re.I))

        home = self._safe_text(home_el) if home_el else ""
        away = self._safe_text(away_el) if away_el else ""
        if not home or not away:
            # fallback: try all spans
            spans = match.find_all("span")
            teams = [s.get_text(strip=True) for s in spans if len(s.get_text(strip=True)) > 2]
            if len(teams) >= 2:
                home, away = teams[0], teams[1]

        venue = self._safe_text(venue_el) if venue_el else "TBA"
        match_time = time_el.get("datetime") if time_el and time_el.has_attr("datetime") else ""
        parsed_dt = parse_sport_datetime(match_time) if match_time else None
        dt_str = match_time or (parsed_dt.isoformat() if parsed_dt else utc_now().isoformat())

        # Build a unique event id
        home_norm = self._resolve_team_name(home).lower().replace(" ", "_")
        away_norm = self._resolve_team_name(away).lower().replace(" ", "_")
        event_id = f"nrl_{home_norm}_{away_norm}_{round_text.lower().replace(' ','_')}"

        return {
            "external_id": event_id,
            "name": f"{away} @ {home}",
            "start_time": dt_str,
            "status": "scheduled",
            "venue": venue,
            "country_code": "AU",
            "round": round_text,
            "season": str(self._config.get("season", datetime.now().year)),
            "participants": [
                {"external_id": str(self._resolve_id(away)), "name": away, "type": "team", "home": False},
                {"external_id": str(self._resolve_id(home)), "name": home, "type": "team", "home": True},
            ],
            "raw_data": str(match)[:500],
        }

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        """Placeholder: scrape match detail page."""
        return {"external_id": event_id, "note": "detail scraping not yet implemented"}

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_text(el: Any, default: str = "") -> str:
        try:
            return el.get_text(strip=True) if el else default
        except Exception:
            return default

    @staticmethod
    def _first(
        soup: Any, tag: str, class_pattern: str, fallback_tag: Optional[str] = None
    ) -> Any:
        """Find first element matching *tag* with class regex, else try fallback."""
        el = soup.find(tag, class_=re.compile(class_pattern, re.I))
        if el:
            return el
        if fallback_tag:
            return soup.find(fallback_tag, class_=re.compile(class_pattern, re.I))
        return None

    def _resolve_team_name(self, raw_name: str) -> str:
        if not raw_name:
            return raw_name
        norm = normalize_team_name(raw_name, "nrl")
        tid = self._team_by_name.get(norm.lower())
        if tid and tid in self._teams:
            return self._teams[tid]["name"]
        return raw_name

    def _resolve_id(self, raw_name: str) -> int:
        norm = normalize_team_name(raw_name, "nrl").lower()
        tid = self._team_by_name.get(norm)
        return tid or 0
