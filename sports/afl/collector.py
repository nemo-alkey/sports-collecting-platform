import datetime, logging, os, yaml
from typing import Any, Dict, List, Optional
from core.base_collector import BaseCollector

AFL_SPORT_CODE = "afl"
logger = logging.getLogger(__name__)

class AFLCollector(BaseCollector):
    def __init__(self, source=None, *, sport_code=AFL_SPORT_CODE, session=None, **kwargs):
        super().__init__(source=source, sport_code=sport_code, session=session, **kwargs)
        self._teams = self._load_teams()

    def _load_teams(self):
        cfg_path = os.path.join(os.path.dirname(__file__), "config.yaml")
        try:
            with open(cfg_path, 'r', encoding='utf-8') as f:
                cfg = yaml.safe_load(f) or {}
            return cfg.get("afl", {}).get("teams", {})
        except FileNotFoundError:
            return {}

    def _resolve_team_id(self, team_name):
        return {"brisbane lions": 2, "collingwood": 4, "richmond": 14,
                "carlton": 3, "carlton blues": 3, "richmond tigers": 14,
                "geelong cats": 7, "cats": 7, "tigers": 14,
                "adelaide crows": 1, "crows": 1, "essendon": 5, "bombers": 5,
                "hawthorn": 10, "hawks": 10, "sydney swans": 16, "swans": 16,
                "west coast eagles": 17, "eagles": 17,
                "western bulldogs": 18, "bulldogs": 18,
                "gold coast suns": 8, "suns": 8,
                "gws giants": 9, "giants": 9}.get(
                team_name.lower(), 7)

    def _parse_schedule(self, data, season=None):
        events = []
        for m in data.get("matches", []):
            mid = str(m.get("match_id", m.get("id", "")))
            if not mid:
                continue
            home_team = m.get("home_team", {})
            away_team = m.get("away_team", {})
            status = m.get("status", "scheduled")
            if status == "completed":
                status = "finished"
            events.append({
                "external_id": str(mid),
                "status": status,
                "country_code": "AU",
                "venue": m.get("venue", ""),
                "round": str(m.get("round", "")),
                "start_time": m.get("date", ""),
                "participants": [
                    {"external_id": str(home_team.get("id", "")), "name": home_team.get("name", ""),
                     "type": "team", "home": True},
                    {"external_id": str(away_team.get("id", "")), "name": away_team.get("name", ""),
                     "type": "team", "home": False},
                ],
            })
        return events

    def _parse_result(self, data, event_id=None):
        status = data.get("status", "")
        if status == "scheduled":
            return None
        home_score = data.get("score", {}).get("home", 0) or 0
        away_score = data.get("score", {}).get("away", 0) or 0
        margin = abs(home_score - away_score)
        winner_id = data.get("home_team", {}).get("id") if home_score > away_score else data.get("away_team", {}).get("id")
        return {
            "event_id": str(event_id) if event_id else "",
            "winner_team_id": winner_id,
            "home_score": home_score,
            "away_score": away_score,
            "margin": margin,
        }

    def _parse_match_detail(self, raw, eid):
        score = raw.get("score", {})
        quarters = raw.get("quarter_scores", [])
        return {
            "external_id": str(eid),
            "name": f"{raw.get('home_team', {}).get('name', '')} vs {raw.get('away_team', {}).get('name', '')}",
            "participants": [
                {"external_id": str(raw.get("home_team", {}).get("id", "")), "name": raw.get("home_team", {}).get("name", ""),
                 "type": "team", "home": True},
                {"external_id": str(raw.get("away_team", {}).get("id", "")), "name": raw.get("away_team", {}).get("name", ""),
                 "type": "team", "home": False},
            ],
            "status": "finished" if raw.get("status") == "completed" else "scheduled",
            "score": {
                "home_score": score.get("home", 0) or 0,
                "away_score": score.get("away", 0) or 0,
                "home_goals": score.get("home_goals", 0) or 0,
                "home_behinds": score.get("home_behinds", 0) or 0,
                "away_goals": score.get("away_goals", 0) or 0,
                "away_behinds": score.get("away_behinds", 0) or 0,
            },
            "quarter_scores": [
                {"home": q.get("home_goals", 0) * 6 + q.get("home_behinds", 0),
                 "away": q.get("away_goals", 0) * 6 + q.get("away_behinds", 0)}
                for q in quarters
            ],
        }

    def fetch_schedule(self, sport=AFL_SPORT_CODE, season=None):
        try:
            raw = self._get("/matches")
        except Exception:
            raw = {}
        return self._parse_schedule(raw, season)

    def fetch_event_details(self, event_id):
        try:
            raw = self._get(f"/matches/{event_id}")
        except Exception:
            raw = {}
        return self._parse_match_detail(raw, event_id)

    def fetch_odds(self, event_id, market_type=None):
        return []

    def store_event(self, event_data):
        if self.session:
            self.session.commit()

    def store_odds(self, odds_data):
        pass

    def store_result(self, result_data):
        pass
