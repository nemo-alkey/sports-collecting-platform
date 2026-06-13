"""sports/mlb/collector.py — MLB data collector."""

from __future__ import annotations

import datetime, json, logging, os, re, yaml
from typing import Any, Dict, List, Optional

import requests

from core.base_collector import BaseCollector, SourceConfig, SourceType
from sports.mlb.models import MLBTeam

MLB_SPORT_CODE = "mlb"
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Hardcoded fallback — all 30 MLB teams
# ---------------------------------------------------------------------------
_MLB_TEAM_REGISTRY: Dict[int, Dict[str, str]] = {
    108: {"name": "Los Angeles Angels", "abbr": "LAA", "league": "AL", "division": "West"},
    109: {"name": "Arizona Diamondbacks", "abbr": "ARI", "league": "NL", "division": "West"},
    110: {"name": "Baltimore Orioles", "abbr": "BAL", "league": "AL", "division": "East"},
    111: {"name": "Boston Red Sox", "abbr": "BOS", "league": "AL", "division": "East"},
    112: {"name": "Chicago Cubs", "abbr": "CHC", "league": "NL", "division": "Central"},
    113: {"name": "Cincinnati Reds", "abbr": "CIN", "league": "NL", "division": "Central"},
    114: {"name": "Cleveland Guardians", "abbr": "CLE", "league": "AL", "division": "Central"},
    115: {"name": "Colorado Rockies", "abbr": "COL", "league": "NL", "division": "West"},
    116: {"name": "Detroit Tigers", "abbr": "DET", "league": "AL", "division": "Central"},
    117: {"name": "Houston Astros", "abbr": "HOU", "league": "AL", "division": "West"},
    118: {"name": "Kansas City Royals", "abbr": "KCR", "league": "AL", "division": "Central"},
    119: {"name": "Los Angeles Dodgers", "abbr": "LAD", "league": "NL", "division": "West"},
    120: {"name": "Washington Nationals", "abbr": "WSN", "league": "NL", "division": "East"},
    121: {"name": "New York Mets", "abbr": "NYM", "league": "NL", "division": "East"},
    133: {"name": "Oakland Athletics", "abbr": "OAK", "league": "AL", "division": "West"},
    134: {"name": "Pittsburgh Pirates", "abbr": "PIT", "league": "NL", "division": "Central"},
    135: {"name": "San Diego Padres", "abbr": "SDP", "league": "NL", "division": "West"},
    136: {"name": "Seattle Mariners", "abbr": "SEA", "league": "AL", "division": "West"},
    137: {"name": "San Francisco Giants", "abbr": "SFG", "league": "NL", "division": "West"},
    138: {"name": "St. Louis Cardinals", "abbr": "STL", "league": "NL", "division": "Central"},
    139: {"name": "Tampa Bay Rays", "abbr": "TBR", "league": "AL", "division": "East"},
    140: {"name": "Texas Rangers", "abbr": "TEX", "league": "AL", "division": "West"},
    141: {"name": "Toronto Blue Jays", "abbr": "TOR", "league": "AL", "division": "East"},
    142: {"name": "Minnesota Twins", "abbr": "MIN", "league": "AL", "division": "Central"},
    143: {"name": "Philadelphia Phillies", "abbr": "PHI", "league": "NL", "division": "East"},
    144: {"name": "Atlanta Braves", "abbr": "ATL", "league": "NL", "division": "East"},
    145: {"name": "Chicago White Sox", "abbr": "CHW", "league": "AL", "division": "Central"},
    146: {"name": "Miami Marlins", "abbr": "MIA", "league": "NL", "division": "East"},
    147: {"name": "New York Yankees", "abbr": "NYY", "league": "AL", "division": "East"},
    158: {"name": "Milwaukee Brewers", "abbr": "MIL", "league": "NL", "division": "Central"},
}


class MLBCollector(BaseCollector):
    """Collector for Major League Baseball data."""

    def __init__(self, source=None, *, sport_code=MLB_SPORT_CODE, config_path=None,
                 session=None, odds_source=None, **kwargs):
        if source is None:
            source = SourceConfig(
                name="mlb_statsapi",
                source_type=SourceType.API,
                base_url="https://statsapi.mlb.com/api/v1",
            )
        super().__init__(source=source, sport_code=sport_code, config_path=config_path,
                         session=session, odds_source=odds_source, **kwargs)
        self._odds_enabled = odds_source is not None
        self._teams: Dict[int, MLBTeam] = self._load_teams()
        self._team_by_name: Dict[str, int] = {}
        self._build_name_cache()

    # ------------------------------------------------------------------
    # Team registry
    # ------------------------------------------------------------------

    def _load_teams(self) -> Dict[int, MLBTeam]:
        """Load teams from config file, falling back to hardcoded registry."""
        cfg_path = self.config_path or os.path.join(os.path.dirname(__file__), "config.yaml")
        cfg_teams: Dict[int, Dict] = {}

        # Try loading from config file
        try:
            if os.path.exists(cfg_path):
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    cfg = yaml.safe_load(f) or {}
                raw_teams = cfg.get("teams", cfg.get("mlb", {}).get("teams", []))
                if isinstance(raw_teams, list):
                    for t in raw_teams:
                        tid = int(t.get("id", 0))
                        if tid:
                            cfg_teams[tid] = {
                                "name": t.get("name", ""),
                                "abbr": t.get("abbr", t.get("abbreviation", "")),
                                "league": t.get("league", ""),
                                "division": t.get("division", ""),
                            }
                elif isinstance(raw_teams, dict):
                    for tid_str, info in raw_teams.items():
                        tid = int(tid_str)
                        cfg_teams[tid] = {
                            "name": info.get("name", "") if isinstance(info, dict) else str(info),
                            "abbr": info.get("abbr", info.get("abbreviation", "")) if isinstance(info, dict) else "",
                            "league": info.get("league", "") if isinstance(info, dict) else "",
                            "division": info.get("division", "") if isinstance(info, dict) else "",
                        }
        except Exception:
            logger.warning("Failed to load MLB config from %s", cfg_path)

        # Merge with hardcoded fallback (config overrides hardcoded)
        teams: Dict[int, MLBTeam] = {}
        for tid, info in _MLB_TEAM_REGISTRY.items():
            merged = dict(info)
            if tid in cfg_teams:
                merged.update({k: v for k, v in cfg_teams[tid].items() if v})
            teams[tid] = MLBTeam(
                team_id=tid,
                name=merged.get("name", ""),
                short_name=merged.get("abbr", ""),
                abbreviation=merged.get("abbr", ""),
                league=merged.get("league", ""),
                division=merged.get("division", ""),
            )
        for tid, info in cfg_teams.items():
            if tid not in teams:
                teams[tid] = MLBTeam(
                    team_id=tid,
                    name=info.get("name", ""),
                    short_name=info.get("abbr", ""),
                    abbreviation=info.get("abbr", ""),
                    league=info.get("league", ""),
                    division=info.get("division", ""),
                )
        return teams

    def _build_name_cache(self):
        """Build name → id lookup from loaded teams."""
        self._team_by_name = {}
        for tid, team in self._teams.items():
            self._team_by_name[team.name.lower()] = tid
            if team.short_name:
                self._team_by_name[team.short_name.lower()] = tid
            if team.abbreviation:
                self._team_by_name[team.abbreviation.lower()] = tid

    def _resolve_team_id(self, name: str) -> int:
        """Resolve a team name to its MLB Stats API id."""
        key = name.lower()
        # Exact match first
        tid = self._team_by_name.get(key)
        if tid:
            return tid
        # Substring match: "Yankees" in "new york yankees"
        for cached_name, tid in self._team_by_name.items():
            if key in cached_name:
                return tid
        return 0

    def _get_team(self, team_id: int):
        """Return MLBTeam by id."""
        return self._teams.get(team_id)

    # ------------------------------------------------------------------
    # Parsing helpers
    # ------------------------------------------------------------------

    def _safe_get(self, d: dict, *keys, default=None):
        """Safely traverse nested dicts."""
        for k in keys:
            if isinstance(d, dict):
                d = d.get(k, {})
            else:
                return default
        return d if d != {} else default

    # ------------------------------------------------------------------
    # Schedule parsing
    # ------------------------------------------------------------------

    def _parse_schedule(self, data: dict, season: str = None) -> List[Dict[str, Any]]:
        events = []
        for date_block in data.get("dates", []):
            for game in date_block.get("games", []):
                game_pk = str(game.get("gamePk", ""))
                if not game_pk:
                    continue

                status_raw = (game.get("status", {}) or {}).get("abstractGameState", "Preview")
                status = {"Preview": "scheduled", "Live": "live", "Final": "finished"}.get(
                    status_raw, status_raw.lower())

                away_team = (game.get("teams", {}).get("away", {}).get("team", {}))
                home_team = (game.get("teams", {}).get("home", {}).get("team", {}))

                events.append({
                    "external_id": game_pk,
                    "name": f"{away_team.get('name', '')} @ {home_team.get('name', '')}",
                    "start_time": game.get("gameDate", ""),
                    "status": status,
                    "venue": (game.get("venue") or {}).get("name", ""),
                    "country_code": "US",
                    "round": "Regular Season",
                    "season": str(season or game.get("season", "")),
                    "game_type": game.get("gameType", "R"),
                    "participants": [
                        {"external_id": str(away_team.get("id", "")), "name": away_team.get("name", ""),
                         "type": "team", "home": False},
                        {"external_id": str(home_team.get("id", "")), "name": home_team.get("name", ""),
                         "type": "team", "home": True},
                    ],
                })
        return events

    # ------------------------------------------------------------------
    # Game detail parsing
    # ------------------------------------------------------------------

    def _parse_game_detail(self, data: dict, event_id: str) -> Dict[str, Any]:
        gd = data.get("gameData", {})
        ld = data.get("liveData", {})
        ls = ld.get("linescore", {})

        away_info = self._safe_get(gd, "teams", "away") or {}
        home_info = self._safe_get(gd, "teams", "home") or {}
        venue = self._safe_get(gd, "venue", "name") or ""
        status_raw = self._safe_get(gd, "status", "abstractGameState") or "Preview"
        status = {"Preview": "scheduled", "Live": "live", "Final": "finished"}.get(
            status_raw, status_raw.lower())

        # Pitchers
        pitchers_raw = gd.get("probablePitchers", {})
        away_pitcher = pitchers_raw.get("away", {})
        home_pitcher = pitchers_raw.get("home", {})
        pitchers = {
            "away": away_pitcher.get("fullName", ""),
            "home": home_pitcher.get("fullName", ""),
            "away_id": away_pitcher.get("id"),
        }

        # Score
        ls_away = self._safe_get(ls, "teams", "away") or {}
        ls_home = self._safe_get(ls, "teams", "home") or {}
        score = {
            "away_runs": ls_away.get("runs", 0) or 0,
            "home_runs": ls_home.get("runs", 0) or 0,
            "away_hits": ls_away.get("hits", 0) or 0,
            "home_hits": ls_home.get("hits", 0) or 0,
            "away_errors": ls_away.get("errors", 0) or 0,
            "home_errors": ls_home.get("errors", 0) or 0,
        }

        # Innings
        innings = ls.get("innings", [])
        innings_simple = []
        for inn in innings:
            innings_simple.append({
                "num": inn.get("num"),
                "away": (inn.get("away") or {}).get("runs", 0) or 0,
                "home": (inn.get("home") or {}).get("runs", 0) or 0,
            })

        return {
            "external_id": str(event_id),
            "venue": venue,
            "status": status,
            "pitchers": pitchers,
            "score": score,
            "innings_detail": json.dumps(innings_simple),
            "name": f"{away_info.get('name', '')} @ {home_info.get('name', '')}",
        }

    # ------------------------------------------------------------------
    # Odds parsing
    # ------------------------------------------------------------------

    def _parse_odds(self, data, event_id: str) -> List[Dict[str, Any]]:
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            return []

        entries = []
        MARKET_MAP = {"h2h": "WIN", "spreads": "SPREAD", "totals": "TOTAL"}

        for game in data:
            for bm in game.get("bookmakers", []):
                bk_name = bm.get("key", bm.get("name", "unknown"))
                for mkt in bm.get("markets", []):
                    api_key = mkt.get("key", "")
                    market_type = MARKET_MAP.get(api_key, api_key.upper())
                    for out in mkt.get("outcomes", []):
                        sel_name = out.get("name", "")
                        entries.append({
                            "event_id": event_id,
                            "market_type": market_type,
                            "bookmaker": bk_name,
                            "selection": sel_name,
                            "team_external_id": str(self._resolve_team_id(sel_name) or ""),
                            "odds": out.get("price", out.get("odds", 0.0)),
                            "line": out.get("point"),
                            "timestamp": datetime.datetime.now().isoformat(),
                        })
        return entries

    # ------------------------------------------------------------------
    # Result parsing
    # ------------------------------------------------------------------

    def _parse_result(self, data: dict, event_id: str = None):
        gd = data.get("gameData", {})
        status_raw = (gd.get("status", {}) or {}).get("abstractGameState", "")
        if status_raw != "Final":
            return None

        away_info = gd.get("teams", {}).get("away", {})
        home_info = gd.get("teams", {}).get("home", {})
        ls = data.get("liveData", {}).get("linescore", {})
        ls_away = ls.get("teams", {}).get("away", {})
        ls_home = ls.get("teams", {}).get("home", {})

        away_runs = ls_away.get("runs", 0) or 0
        home_runs = ls_home.get("runs", 0) or 0
        margin = abs(home_runs - away_runs)
        winner = home_info.get("id") if home_runs > away_runs else away_info.get("id")

        innings = ls.get("innings", [])
        innings_simple = []
        for inn in innings:
            innings_simple.append({
                "num": inn.get("num"),
                "away": (inn.get("away") or {}).get("runs", 0) or 0,
                "home": (inn.get("home") or {}).get("runs", 0) or 0,
            })

        return {
            "event_id": str(event_id) if event_id else "",
            "home_team_id": home_info.get("id"),
            "away_team_id": away_info.get("id"),
            "home_score": home_runs,
            "away_score": away_runs,
            "home_hits": ls_home.get("hits", 0) or 0,
            "away_hits": ls_away.get("hits", 0) or 0,
            "home_errors": ls_home.get("errors", 0) or 0,
            "away_errors": ls_away.get("errors", 0) or 0,
            "winner_team_id": winner,
            "margin": margin,
            "innings_detail": json.dumps(innings_simple),
        }

    # ------------------------------------------------------------------
    # Response dispatcher
    # ------------------------------------------------------------------

    def parse_response(self, raw, endpoint: str = "generic"):
        if endpoint == "schedule":
            return self._parse_schedule(raw)
        if endpoint == "game_detail":
            return self._parse_game_detail(raw, raw.get("gamePk", ""))
        if endpoint == "result":
            return self._parse_result(raw, raw.get("gamePk", ""))
        if endpoint == "odds":
            return self._parse_odds(raw, "")
        return raw

    # ------------------------------------------------------------------
    # Fetch methods (override base class for sport-specific signatures)
    # ------------------------------------------------------------------

    def fetch_schedule(self, sport: str = MLB_SPORT_CODE, season: str = None):
        raw = self._get(f"/schedule?sportId=1&season={season or '2026'}")
        return self.parse_response(raw, endpoint="schedule")

    def fetch_event_details(self, event_id: str):
        raw = self._get(f"/game/{event_id}/feed/live")
        return self._parse_game_detail(raw, event_id)

    def fetch_live_score(self, game_pk: str):
        raw = self._get(f"/game/{game_pk}/feed/live")
        return self._parse_result(raw, game_pk)

    def fetch_odds(self, event_id: str, market_type: Optional[str] = None):
        if not self._odds_enabled:
            return []
        if self.odds_source:
            try:
                url = f"{self.odds_source.base_url}/sports/baseball_mlb/events/{event_id}/odds"
                params = {"apiKey": self.odds_source.api_key, "regions": "us", "markets": "h2h,spreads,totals"}
                resp = requests.get(url, params=params, timeout=self.odds_source.timeout_s)
                resp.raise_for_status()
                data = resp.json()
                return self._parse_odds(data, event_id)
            except Exception as e:
                logger.error("Odds fetch failed for %s: %s", event_id, e)
        return []

    # ------------------------------------------------------------------
    # Storage
    # ------------------------------------------------------------------

    def store_event(self, event_data: dict):
        if not self.session:
            return
        from core.db_models import Event, Participant, Competition, Sport
        from datetime import datetime, timezone

        # Find or create Competition
        season = event_data.get("season", "2026")
        comp = self.session.query(Competition).filter_by(
            name=f"MLB {season} Regular Season",
            season=season,
        ).first()
        if not comp:
            sport = self.session.query(Sport).filter_by(code="mlb").first()
            if not sport:
                sport = Sport(name="MLB", code="mlb", country_code="US", is_team_sport=True)
                self.session.add(sport)
                self.session.flush()
            comp = Competition(
                sport_id=sport.id, name=f"MLB {season} Regular Season",
                season=season, status="active",
            )
            self.session.add(comp)
            self.session.flush()

        # Parse start_time
        start_str = event_data.get("start_time") or event_data.get("game_date", "")
        try:
            start_time = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            start_time = datetime.now(timezone.utc)

        # Check for existing event
        existing = self.session.query(Event).filter_by(
            competition_id=comp.id,
            external_id=event_data.get("external_id", ""),
        ).first()
        if existing:
            # Update existing
            existing.name = event_data.get("name", existing.name)
            existing.status = event_data.get("status", existing.status)
            existing.start_time = start_time
            existing.venue = event_data.get("venue", existing.venue)
            existing.country_code = event_data.get("country_code", existing.country_code)
            existing.round = event_data.get("round", existing.round)
            self.session.commit()
            return

        # Create Event
        evt = Event(
            competition_id=comp.id,
            name=event_data.get("name", ""),
            start_time=start_time,
            status=event_data.get("status", "scheduled"),
            venue=event_data.get("venue", ""),
            country_code=event_data.get("country_code", "US"),
            round=event_data.get("round", "Regular Season"),
            external_id=event_data.get("external_id", ""),
        )
        self.session.add(evt)
        self.session.flush()

        # Create Participants
        for p in event_data.get("participants", []):
            part = Participant(
                event_id=evt.id,
                participant_type="team",
                name=p.get("name", ""),
                external_id=p.get("external_id", p.get("team_id", "")),
                is_home=p.get("home", p.get("role") == "home"),
            )
            self.session.add(part)

        self.session.commit()

    def store_odds(self, odds_data):
        pass

    def store_result(self, result_data):
        if not self.session or not result_data:
            return
        from core.db_models import Event, Result
        from datetime import datetime, timezone

        eid = result_data.get("event_id", "")
        evt = self.session.query(Event).filter_by(external_id=eid).first()
        if not evt:
            return

        # Update event status
        evt.status = "finished"

        # Create Result
        winner_id = result_data.get("winner_team_id")
        res = Result(
            event_id=evt.id,
            winner_participant_id=winner_id,
            result_type="FINAL",
            margin=result_data.get("margin"),
            score_home=result_data.get("home_score"),
            score_away=result_data.get("away_score"),
            completed_at=datetime.now(timezone.utc),
            status="official",
        )
        self.session.add(res)
        self.session.commit()
