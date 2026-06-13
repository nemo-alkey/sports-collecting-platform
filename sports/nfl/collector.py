"""
sports/nfl/collector.py — NFL data collector.

Inherits from ``core.base_collector.BaseCollector``.  Covers the full
pipeline: fixtures → game details → odds → results → storage.

Uses the shared ``core.odds_provider.OddsProvider`` for bookmaker odds.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.base_collector import BaseCollector, SourceConfig, SourceType
from core.odds_provider import OddsProvider
from core.utils import (
    normalize_team_name,
    parse_sport_datetime,
    utc_now,
)

logger = logging.getLogger(__name__)

NFL_SPORT_CODE = "nfl"
NFL_COUNTRY_CODE = "US"


class NFLCollector(BaseCollector):
    """Collector for National Football League data.

    Parameters
    ----------
    source:
        ``SourceConfig`` for the ESPN API.
    odds_provider:
        Optional ``OddsProvider``.  When *None*, odds are skipped.
    config_path:
        Path to ``sports/nfl/config.yaml``.
    session:
        SQLAlchemy ``Session`` for persistence (``None`` = dry run).
    """

    def __init__(
        self,
        source: Optional[SourceConfig] = None,
        *,
        odds_provider: Optional[OddsProvider] = None,
        config_path: Optional[str] = None,
        session: Any = None,
    ) -> None:
        if source is None:
            source = SourceConfig(
                name="nfl_espn_api",
                source_type=SourceType.API,
                base_url="https://site.api.espn.com/apis/site/v2/sports/football/nfl",
                rate_limit_rps=2.0,
                timeout_s=30.0,
            )
        super().__init__(source)
        self._odds = odds_provider
        self.session = session

        if config_path is None:
            config_path = str(Path(__file__).resolve().parent / "config.yaml")
        self.config = self._load_config(config_path)

        self._teams: Dict[int, Dict[str, str]] = {}
        self._team_by_name: Dict[str, int] = {}
        self._build_team_cache()

    # ------------------------------------------------------------------
    # Config & teams
    # ------------------------------------------------------------------

    @staticmethod
    def _load_config(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            return data.get("nfl", data)
        except FileNotFoundError:
            logger.warning("Config not found: %s", path)
            return {}

    def _build_team_cache(self) -> None:
        for tid_str, info in self.config.get("teams", {}).items():
            tid = int(tid_str)
            self._teams[tid] = info
            for key in (info.get("name", "").lower(),
                        info.get("short", "").lower(),
                        info.get("abbr", "").lower()):
                if key:
                    self._team_by_name[key] = tid

    def _resolve_team_id(self, name: str) -> Optional[int]:
        normalized = normalize_team_name(name, NFL_SPORT_CODE).lower()
        if normalized in self._team_by_name:
            return self._team_by_name[normalized]
        for tid, info in self._teams.items():
            if normalized in info["name"].lower():
                return tid
        return None

    # ------------------------------------------------------------------
    # fetch_schedule
    # ------------------------------------------------------------------

    def fetch_schedule(
        self, sport: str = NFL_SPORT_CODE, season: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        from sports.nfl.scraper import NFLScheduleScraper
        scraper = NFLScheduleScraper()
        try:
            # Use a broad date range for the season
            return scraper.fetch_schedule(f"{season or 2026}-09-01", f"{season or 2026}-02-01")
        finally:
            pass

    # ------------------------------------------------------------------
    # fetch_event_details
    # ------------------------------------------------------------------

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        from sports.nfl.scraper import NFLScheduleScraper
        scraper = NFLScheduleScraper()
        try:
            return scraper.fetch_event_details(event_id)
        finally:
            pass

    # ------------------------------------------------------------------
    # fetch_odds
    # ------------------------------------------------------------------

    def fetch_odds(
        self, event_id: str, market_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        if self._odds is None:
            return []
        odds_cfg = self.config.get("odds_api", {})
        sport_key = odds_cfg.get("sport_key", "americanfootball_nfl")
        regions = odds_cfg.get("regions", ["us"])
        return self._odds.fetch(sport_key, event_id, regions=regions, market_type=market_type)

    # ------------------------------------------------------------------
    # store_event
    # ------------------------------------------------------------------

    def store_event(self, event_data: Dict[str, Any]) -> None:
        if self.session is None:
            return
        from core.db_models import Event, Participant

        external_id = str(event_data.get("external_id", ""))
        if not external_id:
            return

        existing = self.session.query(Event).filter_by(external_id=external_id).first()
        start_time = parse_sport_datetime(event_data.get("start_time", "")) or utc_now()

        if existing:
            existing.name = event_data.get("name", existing.name)
            existing.start_time = start_time
            existing.status = event_data.get("status", existing.status)
            existing.venue = event_data.get("venue", existing.venue)
        else:
            event_orm = Event(
                competition_id=self._ensure_competition_id(event_data.get("season", "")),
                name=event_data.get("name", ""),
                start_time=start_time,
                status=event_data.get("status", "scheduled"),
                venue=event_data.get("venue"),
                country_code=event_data.get("country_code", NFL_COUNTRY_CODE),
                round=event_data.get("round"),
                external_id=external_id,
            )
            self.session.add(event_orm)
            self.session.flush()

        evt_id = existing.id if existing else event_orm.id
        for pdata in event_data.get("participants", []):
            self._upsert_participant(evt_id, pdata)
        self.session.commit()

    def _ensure_competition_id(self, season: str) -> int:
        from core.db_models import Competition, Sport

        sport = self.session.query(Sport).filter_by(code=NFL_SPORT_CODE).first()
        if not sport:
            sport = Sport(name="National Football League", code=NFL_SPORT_CODE,
                          country_code=NFL_COUNTRY_CODE, is_team_sport=True)
            self.session.add(sport)
            self.session.flush()

        comp_name = f"NFL {season} Regular Season"
        comp = self.session.query(Competition).filter_by(
            sport_id=sport.id, season=season, name=comp_name
        ).first()
        if not comp:
            comp = Competition(sport_id=sport.id, name=comp_name, season=season, status="active")
            self.session.add(comp)
            self.session.flush()
        return comp.id

    def _upsert_participant(self, event_id: int, pdata: Dict[str, Any]) -> None:
        from core.db_models import Participant
        ext_id = str(pdata.get("external_id", ""))
        existing = self.session.query(Participant).filter_by(
            event_id=event_id, external_id=ext_id
        ).first()
        if existing:
            existing.name = pdata.get("name", existing.name)
            existing.is_home = pdata.get("home", False)
        else:
            self.session.add(Participant(
                event_id=event_id, participant_type="team",
                name=pdata.get("name", ""), external_id=ext_id,
                is_home=pdata.get("home", False),
            ))

    # ------------------------------------------------------------------
    # store_odds
    # ------------------------------------------------------------------

    def store_odds(self, odds_data: List[Dict[str, Any]]) -> None:
        if self.session is None:
            return
        from core.db_models import Event, Market, Participant, Selection

        for entry in odds_data:
            evt = self.session.query(Event).filter_by(
                external_id=str(entry.get("event_id", ""))
            ).first()
            if not evt:
                continue

            mkt = self.session.query(Market).filter_by(
                event_id=evt.id, market_type=entry.get("market_type", "")
            ).first()
            if not mkt:
                mkt = Market(
                    event_id=evt.id,
                    market_type=entry.get("market_type", ""),
                    market_name=entry.get("market_name", ""),
                )
                self.session.add(mkt)
                self.session.flush()

            p = self.session.query(Participant).filter_by(
                event_id=evt.id, external_id=str(entry.get("team_external_id", ""))
            ).first()
            if not p:
                continue

            sel = self.session.query(Selection).filter_by(
                market_id=mkt.id, participant_id=p.id
            ).first()
            if sel:
                sel.odds = entry.get("odds", sel.odds)
                sel.line = entry.get("line", sel.line)
            else:
                self.session.add(Selection(
                    market_id=mkt.id, participant_id=p.id,
                    odds=entry.get("odds", 0.0), line=entry.get("line"),
                ))
        self.session.commit()

    # ------------------------------------------------------------------
    # store_result
    # ------------------------------------------------------------------

    def store_result(self, result_data: Dict[str, Any]) -> None:
        if self.session is None:
            return
        from core.db_models import Event, Market, Participant, Result, Selection

        evt = self.session.query(Event).filter_by(
            external_id=str(result_data.get("event_id", ""))
        ).first()
        if not evt:
            return

        if not self.session.query(Result).filter_by(
            event_id=evt.id, result_type="FINAL"
        ).first():
            self.session.add(Result(
                event_id=evt.id,
                result_type="FINAL",
                margin=result_data.get("margin"),
                score_home=result_data.get("home_score"),
                score_away=result_data.get("away_score"),
                completed_at=parse_sport_datetime(result_data.get("completed_at", "")),
            ))

        evt.status = "finished"
        self.session.commit()
