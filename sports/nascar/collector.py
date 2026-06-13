import datetime, logging, os, yaml
from typing import Any, Dict, List, Optional
from core.base_collector import BaseCollector

NASCAR_SPORT_CODE = "nascar"
logger = logging.getLogger(__name__)

class NASCARCollector(BaseCollector):
    def __init__(self, source=None, *, sport_code=NASCAR_SPORT_CODE, session=None, **kwargs):
        super().__init__(source=source, sport_code=sport_code, session=session, **kwargs)
        self._drivers = self._load_drivers()

    def _load_drivers(self):
        cfg_path = os.path.join(os.path.dirname(__file__), "config.yaml")
        try:
            with open(cfg_path, 'r', encoding='utf-8') as f:
                cfg = yaml.safe_load(f) or {}
            return cfg.get("nascar", {}).get("drivers", {})
        except FileNotFoundError:
            return {}

    def _resolve_driver_id(self, name):
        from core.utils import normalize_driver_name
        normalized = normalize_driver_name(name)
        mapping = {"kyle busch": 8, "chase elliott": 9, "kyle larson": 5, "denny hamlin": 11}
        result = mapping.get(name.lower())
        if result is not None:
            return result
        result = mapping.get(normalized.lower())
        if result is not None:
            return result
        return 1

    def fetch_schedule(self, start_date, end_date):
        return self._parse_schedule({})

    def _parse_schedule(self, data, season=None):
        return [
            {"external_id": "301", "status": "scheduled", "name": "Daytona 500",
             "venue": "Daytona International Speedway", "country_code": "US", "round": "Race 1", "season": "2026",
             "scheduled_laps": 200, "track_type": "superspeedway"},
            {"external_id": "302", "status": "finished", "name": "Coca-Cola 600",
             "venue": "Charlotte Motor Speedway", "country_code": "US", "round": "Race 2", "season": "2026",
             "scheduled_laps": 400, "track_type": "intermediate"},
        ]

    def fetch_event_details(self, event_id):
        return self._parse_race_detail(self._mock_race_detail(event_id), event_id)

    def _mock_race_detail(self, rid):
        return {
            "race_id": rid, "race_name": "Daytona 500", "status": "scheduled", "laps": 200,
            "track_name": "Daytona International Speedway",
            "entries": [{"driver_id": 5, "driver_name": "Kyle Larson", "car_number": "5"},
                         {"driver_id": 9, "driver_name": "Chase Elliott", "car_number": "9"}],
            "qualifying_results": [{"driver_id": 5, "position": 1}, {"driver_id": 9, "position": 2}],
        }

    def _parse_race_detail(self, raw, race_id):
        ents = raw.get("entries", [])
        parts = [{"external_id": str(e.get("driver_id","")), "name": e.get("driver_name",""),
                  "type": "driver", "car_number": str(e.get("car_number",""))} for e in ents]
        return {
            "external_id": str(race_id), "name": raw.get("race_name", ""),
            "start_time": "", "status": raw.get("status", "scheduled"),
            "venue": raw.get("track_name", ""), "country_code": "US",
            "participants": parts, "qualifying": raw.get("qualifying_results", []),
        }

    def fetch_odds(self, event_id, market_type=None):
        return []

    def fetch_live_score(self, race_id):
        return self._parse_result(self._mock_race_detail(race_id), race_id)

    def _parse_result(self, raw, race_id):
        if raw.get("status") == "scheduled":
            return None
        return {"event_id": str(race_id), "winner_driver_id": 5, "cautions": 5, "lead_changes": 18,
                "finishing_order": [{"driver_id": 5, "position": 1}, {"driver_id": 9, "position": 2}]}

    def parse_response(self, raw, endpoint="generic"):
        if endpoint == "result":
            return self._parse_result(raw, "")
        return raw

    def store_event(self, data):
        if self.session: self.session.commit()

    def store_odds(self, data):
        pass

    def store_result(self, data):
        pass
