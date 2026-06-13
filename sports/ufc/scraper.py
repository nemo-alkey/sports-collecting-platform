"""
sports/ufc/scraper.py — UFC schedule scraper for TAB NZ.

Inherits from ``core.base_collector.BaseSportScraper`` and uses
CSS-selector targeting to extract UFC event and bout data from TAB NZ.
"""

from __future__ import annotations

import logging, re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.base_collector import BaseSportScraper
from core.utils import parse_sport_datetime, utc_now

logger = logging.getLogger(__name__)

TAB_UFC_URL = "https://www.tab.co.nz/sports/mma/ufc"


class UFCScheduleScraper(BaseSportScraper):
    """Scrape UFC schedule and bout data from TAB NZ.

    Parameters
    ----------
    sport_name: ``"ufc"``.
    base_url: TAB NZ UFC page (default TAB_UFC_URL).
    rate_limit_s: delay between requests (default 3.0s).
    session: optional SQLAlchemy Session.
    """

    def __init__(
        self,
        sport_name: str = "ufc",
        base_url: str = TAB_UFC_URL,
        *,
        rate_limit_s: float = 3.0,
        session: Any = None,
    ):
        super().__init__(sport_name, base_url, rate_limit_s=rate_limit_s, session=session)

    # ------------------------------------------------------------------
    # abstract methods
    # ------------------------------------------------------------------

    def fetch_schedule(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """Scrape upcoming UFC events from TAB NZ."""
        soup = self.fetch_page(self.base_url)
        if soup is None:
            logger.error("Failed to fetch UFC page from TAB NZ")
            return []

        events: List[Dict[str, Any]] = []

        # TAB NZ groups bouts under event headers
        event_sections = soup.select(".event-group, .ufc-event, [data-event-id]")
        if not event_sections:
            # fallback: look for fight cards
            event_sections = soup.select("div[class*='event'], div[class*='fight-card']")

        for section in event_sections:
            event = self._parse_event_section(section)
            if event:
                events.append(event)

        logger.info("UFC scraper: parsed %d events", len(events))
        return events

    def _parse_event_section(self, section: Any) -> Optional[Dict[str, Any]]:
        """Parse one UFC event section into a normalised event dict."""
        # event name / header
        name_el = section.select_one("h2, h3, .event-name, .event-title")
        date_el = section.select_one(".event-date, time, [datetime]")
        venue_el = section.select_one(".event-venue, .venue")

        name = name_el.get_text(strip=True) if name_el else "UFC Event"
        date_str = date_el.get("datetime") if date_el and date_el.has_attr("datetime") else (date_el.get_text(strip=True) if date_el else "")
        venue = venue_el.get_text(strip=True) if venue_el else "TBA"

        parsed_dt = parse_sport_datetime(date_str) if date_str else utc_now()
        dt_str = date_str or parsed_dt.isoformat()

        event_id = _event_id(name, dt_str)

        # bouts within this event
        bout_rows = section.select(".bout, .fight, tr[class*='fight'], .match-row")
        bouts = []
        for row in bout_rows:
            bout = self._parse_bout(row, event_id)
            if bout:
                bouts.append(bout)

        return {
            "external_id": event_id,
            "name": name,
            "start_time": dt_str,
            "status": "scheduled",
            "venue": venue,
            "country_code": _country_code(venue),
            "bouts": bouts,
            "raw_data": str(section)[:500],
        }

    def _parse_bout(self, row: Any, event_id: str) -> Optional[Dict[str, Any]]:
        """Parse one UFC bout row into a normalised dict."""
        # fighter names — TAB NZ uses spans with fighter-name class
        fighter_a_el = row.select_one(".fighter-a, .fighter-home, .runner-a .runner-name")
        fighter_b_el = row.select_one(".fighter-b, .fighter-away, .runner-b .runner-name")
        weight_el = row.select_one(".weight-class, .weight")

        fighter_a = fighter_a_el.get_text(strip=True) if fighter_a_el else ""
        fighter_b = fighter_b_el.get_text(strip=True) if fighter_b_el else ""
        weight = weight_el.get_text(strip=True) if weight_el else ""

        if not fighter_a or not fighter_b:
            return None

        bout_id = f"{event_id}_{_safe_slug(fighter_a)}_vs_{_safe_slug(fighter_b)}"

        return {
            "bout_id": bout_id,
            "event_id": event_id,
            "fighter_a": fighter_a,
            "fighter_b": fighter_b,
            "weight_class": weight,
            "scheduled_rounds": 3,
        }

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        """Scrape detailed bout info (currently a stub)."""
        return {
            "external_id": event_id,
            "bouts": [],
            "note": "Detail fetching not yet implemented",
        }


# ------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------

def _safe_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _event_id(name: str, date_str: str) -> str:
    slug = _safe_slug(name)
    date_part = date_str[:10].replace("-", "") if date_str else "unknown"
    return f"ufc_{slug}_{date_part}"


def _country_code(venue: str) -> str:
    venue_lower = venue.lower()
    if any(city in venue_lower for city in ("las vegas", "new york", "los angeles", "houston", "miami", "chicago")):
        return "US"
    if any(city in venue_lower for city in ("london", "manchester", "birmingham")):
        return "GB"
    if any(city in venue_lower for city in ("abu dhabi", "dubai")):
        return "AE"
    if any(city in venue_lower for city in ("sydney", "melbourne", "perth")):
        return "AU"
    return "US"  # default to US for UFC
