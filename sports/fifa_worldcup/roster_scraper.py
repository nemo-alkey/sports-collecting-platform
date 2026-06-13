"""
sports/fifa_worldcup/roster_scraper.py — FIFA World Cup squad list scraper.

Extracts the 26‑player roster per team from FIFA's official squad page
or a public JSON API, then stores entries in the ``PlayerRoster`` table.
"""

from __future__ import annotations

import json, logging, re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

try:
    import requests as _requests
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _requests = None
    _BeautifulSoup = None


class FIFARosterScraper:
    """Scrape FIFA World Cup squad lists from the official site or API.

    Parameters
    ----------
    session: SQLAlchemy Session (for DB writes).
    config_path: path to ``sports/fifa_worldcup/config.yaml``.
    """

    _FIFA_TEAMS_URL = "https://www.fifa.com/en/tournaments/mens/worldcup/canadamexicousa2026/teams"
    _FIFA_SQUAD_API = "https://api.fifa.com/api/v3/teams/{fifa_code}/squad"

    def __init__(
        self,
        session: Any = None,
        config_path: Optional[str] = None,
    ):
        self.session = session
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent / "config.yaml")
        self._team_codes = self._load_teams(config_path)

    # ------------------------------------------------------------------
    # config
    # ------------------------------------------------------------------

    @staticmethod
    def _load_teams(path: str) -> Dict[str, str]:
        """Return ``{country_name: fifa_code}`` from the YAML config."""
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            teams = data.get("fifa_worldcup", {}).get("teams", {})
            return {info.get("name", "").lower(): code for code, info in teams.items()}
        except FileNotFoundError:
            logger.warning("FIFA config not found: %s", path)
            return {}

    # ------------------------------------------------------------------
    # scraping
    # ------------------------------------------------------------------

    def fetch_roster_for_team(self, fifa_code: str) -> List[Dict[str, Any]]:
        """Fetch the squad list for *fifa_code*.

        Tries the JSON API first; falls back to scraping the HTML page.
        """
        # API path (if available)
        roster = self._try_api(fifa_code)
        if roster:
            return roster
        return self._scrape_html(fifa_code)

    def _try_api(self, fifa_code: str) -> List[Dict[str, Any]]:
        if _requests is None:
            return []
        url = self._FIFA_SQUAD_API.format(fifa_code=fifa_code)
        try:
            resp = _requests.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            return self._parse_api(data, fifa_code)
        except Exception:
            logger.debug("FIFA squad API failed for %s — falling back to HTML", fifa_code)
        return []

    def _scrape_html(self, fifa_code: str) -> List[Dict[str, Any]]:
        if _requests is None or _BeautifulSoup is None:
            return []
        try:
            resp = _requests.get(
                f"{self._FIFA_TEAMS_URL}/{fifa_code}",
                timeout=15,
            )
            soup = _BeautifulSoup(resp.content, "html.parser")
            return self._parse_html(soup, fifa_code)
        except Exception:
            logger.exception("FIFA roster HTML scrape failed for %s", fifa_code)
        return []

    # ------------------------------------------------------------------
    # parsing
    # ------------------------------------------------------------------

    def _parse_api(self, data: Dict, fifa_code: str) -> List[Dict[str, Any]]:
        players: List[Dict[str, Any]] = []
        for p in data.get("players", data.get("squad", [])):
            players.append({
                "name": p.get("name", p.get("playerName", "")).strip(),
                "position": p.get("position", p.get("playerPosition", "")).strip(),
                "jersey_number": int(p.get("jerseyNumber", p.get("shirtNumber", 0)) or 0),
                "team": fifa_code,
            })
        return players

    def _parse_html(self, soup: Any, fifa_code: str) -> List[Dict[str, Any]]:
        players: List[Dict[str, Any]] = []
        # FIFA.com squad page uses player cards or table rows
        rows = soup.select(".player-card, .squad-list__item, [data-player-id], table.squad tr")
        for row in rows:
            name_el = row.select_one(".player-name, [data-player-name], a")
            pos_el = row.select_one(".player-position, [data-position]")
            num_el = row.select_one(".player-number, [data-shirt-number], .jersey")
            players.append({
                "name": name_el.get_text(strip=True) if name_el else "",
                "position": pos_el.get_text(strip=True) if pos_el else "",
                "jersey_number": int(num_el.get_text(strip=True)) if num_el and num_el.get_text(strip=True).isdigit() else 0,
                "team": fifa_code,
            })
        return players

    # ------------------------------------------------------------------
    # storage
    # ------------------------------------------------------------------

    def store_roster(self, competition_id: int, fifa_code: str) -> int:
        """Fetch and persist the squad for *fifa_code* in *competition_id*."""
        if self.session is None:
            return 0

        from core.db_models import Participant, PlayerRoster

        players = self.fetch_roster_for_team(fifa_code)
        if not players:
            return 0

        count = 0
        for pdata in players:
            name = pdata["name"]
            if not name:
                continue

            # upsert Participant
            ext_id = f"player_{fifa_code}_{name.lower().replace(' ', '_')}"
            participant = (
                self.session.query(Participant)
                .filter_by(competition_id=competition_id, external_id=ext_id, participant_type="player")
                .first()
            )
            if participant is None:
                participant = Participant(
                    competition_id=competition_id,
                    participant_type="player",
                    name=name,
                    external_id=ext_id,
                )
                self.session.add(participant)
                self.session.flush()

            # upsert PlayerRoster
            existing = (
                self.session.query(PlayerRoster)
                .filter_by(participant_id=participant.id, competition_id=competition_id)
                .first()
            )
            if existing:
                existing.position = pdata["position"]
                existing.jersey_number = pdata["jersey_number"] or None
            else:
                self.session.add(PlayerRoster(
                    participant_id=participant.id,
                    competition_id=competition_id,
                    team=fifa_code,
                    position=pdata["position"],
                    jersey_number=pdata["jersey_number"] or None,
                ))
            count += 1

        self.session.commit()
        logger.info("Stored %d players for %s in comp %d", count, fifa_code, competition_id)
        return count

    def store_all_rosters(self, competition_id: int) -> int:
        """Store rosters for all 48 teams."""
        total = 0
        for code in self._team_codes.values():
            total += self.store_roster(competition_id, code)
        logger.info("Stored %d total players across all teams", total)
        return total
