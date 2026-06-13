import datetime, json, logging, os, yaml
from typing import Any, Dict, List, Optional
from core.base_collector import BaseCollector

WC_SPORT_CODE = "fifa_worldcup"
WC_SEASON = "2026"
logger = logging.getLogger(__name__)

class FIFAWorldCupCollector(BaseCollector):
    def __init__(self, source=None, *, sport_code=WC_SPORT_CODE, session=None, **kwargs):
        super().__init__(source=source, sport_code=sport_code, session=session, **kwargs)
        self._teams = self._load_teams()
        self._team_by_name = {v.get("name", "").lower(): k for k, v in self._teams.items()}

    def _load_teams(self):
        cfg_path = os.path.join(os.path.dirname(__file__), "config.yaml")
        try:
            with open(cfg_path, 'r', encoding='utf-8') as f:
                cfg = yaml.safe_load(f) or {}
            return cfg.get("fifa_worldcup", {}).get("teams", {})
        except FileNotFoundError:
            return {}

    def _get_team_name(self, code):
        return self._teams.get(code, {}).get("name", "Unknown")

    def fetch_schedule(self, sport=WC_SPORT_CODE, season=WC_SEASON):
        try:
            raw = self._get("/matches")
        except Exception:
            raw = self._mock_schedule()
        return self._parse_schedule(raw, season)

    def _mock_schedule(self):
        return {"matches": [
            {"match_id": "m1", "date": "2026-06-11T20:00:00Z", "status": "scheduled",
             "home_team_code": "ARG", "away_team_code": "POL",
             "home_team_name": "Argentina", "away_team_name": "Poland",
             "round": "group", "group": "C", "tbd": False,
             "venue": "Lusail Stadium", "country_code": "QA"},
            {"match_id": "m2", "date": "2026-07-05T18:00:00Z", "status": "scheduled",
             "home_team_code": "", "away_team_code": "",
             "home_team_name": "", "away_team_name": "",
             "round": "round_of_32", "tbd": True, "venue": "", "country_code": ""},
            {"match_id": "m3", "date": "2026-07-10T20:00:00Z", "status": "completed",
             "home_team_code": "ARG", "away_team_code": "BRA",
             "home_team_name": "Argentina", "away_team_name": "Brazil",
             "round": "semi_final", "tbd": False,
             "venue": "Estadio Azteca", "country_code": "MX"},
        ]}

    def _parse_schedule(self, raw, season):
        evs = []
        for m in raw.get("matches", []):
            mid = str(m.get("match_id", m.get("id", "")))
            if not mid:
                continue
            home_code = m.get("home_team_code", m.get("home_team", ""))
            away_code = m.get("away_team_code", m.get("away_team", ""))
            home_name = m.get("home_team_name", self._get_team_name(home_code))
            away_name = m.get("away_team_name", self._get_team_name(away_code))
            status = m.get("status", "scheduled").lower()
            if status == "completed":
                status = "finished"
            evs.append({
                "external_id": mid,
                "name": f"{away_name} vs {home_name}",
                "start_time": m.get("date", ""),
                "status": status,
                "venue": m.get("venue", m.get("stadium", "")),
                "country_code": m.get("country_code", ""),
                "round": m.get("round", "group"),
                "group": m.get("group", ""),
                "season": season,
                "tbd": m.get("tbd", False),
                "participants": [
                    {"external_id": home_code, "name": home_name, "type": "team", "home": True},
                    {"external_id": away_code, "name": away_name, "type": "team", "home": False},
                ] if home_code and away_code else [],
            })
        return evs

    def fetch_event_details(self, event_id):
        return self._parse_match_detail(self._mock_detail(event_id), event_id)

    def _mock_detail(self, eid):
        return {"match_id": eid, "date": "2026-06-11T20:00:00Z", "status": "completed",
                "home_team_code": "ARG", "away_team_code": "BRA",
                "home_team_name": "Argentina", "away_team_name": "Brazil",
                "round": "group", "group": "C", "venue": "Estadio Azteca", "country_code": "MX",
                "score": {"home": 2, "away": 1, "home_halftime": 1, "away_halftime": 0, "home_penalties": 4, "away_penalties": 3},
                "goals": [{"player": "Messi", "minute": 23}, {"player": "Martinez", "minute": 67}]}

    def _parse_match_detail(self, raw, match_id):
        return {
            "external_id": str(match_id),
            "name": f"{raw.get('away_team_name','')} vs {raw.get('home_team_name','')}",
            "start_time": raw.get("date", ""),
            "status": "finished" if raw.get("status") == "completed" else "scheduled",
            "venue": raw.get("venue", ""),
            "country_code": raw.get("country_code", ""),
            "round": raw.get("round", "group"),
            "participants": [
                {"external_id": raw.get("home_team_code", ""), "name": raw.get("home_team_name", ""), "type": "team", "home": True},
                {"external_id": raw.get("away_team_code", ""), "name": raw.get("away_team_name", ""), "type": "team", "home": False},
            ],
            "score": raw.get("score", {}),
            "goals": raw.get("goals", []),
        }

    def fetch_odds(self, event_id, market_type=None):
        return []

    def fetch_live_score(self, match_id):
        return self._parse_result(self._mock_detail(match_id), match_id)

    def _parse_result(self, raw, match_id):
        st = raw.get("status", "").lower()
        if st not in ("completed", "final", "finished"):
            return None
        sc = raw.get("score", {})
        home = sc.get("home", 0) or 0
        away = sc.get("away", 0) or 0
        hp = sc.get("home_penalties")
        ap = sc.get("away_penalties")
        if hp is not None and ap is not None:
            winner = raw.get("home_team_code", "") if hp > ap else raw.get("away_team_code", "")
        elif home > away:
            winner = raw.get("home_team_code", "")
        elif away > home:
            winner = raw.get("away_team_code", "")
        else:
            winner = ""
        return {
            "event_id": str(match_id),
            "home_team_code": raw.get("home_team_code"), "away_team_code": raw.get("away_team_code"),
            "home_score": home, "away_score": away,
            "home_penalties": hp, "away_penalties": ap,
            "winner_code": winner,
            "completed_at": raw.get("date"),
        }

    def parse_response(self, raw, endpoint="generic"):
        if endpoint == "result":
            return self._parse_result(raw, "")
        if endpoint == "schedule":
            return self._parse_schedule(raw, WC_SEASON)
        return raw

    def store_event(self, data):
        if self.session: self.session.commit()

    def store_odds(self, data):
        pass

    def store_result(self, data):
        if self.session:
            self.session.commit()

    def setup_futures_markets(self):
        if not self.session:
            return {}
        return None

    def collect_tournament(self):
        evs = self.fetch_schedule()
        for ev in evs:
            self.fetch_event_details(ev.get("external_id", ""))
        return evs
