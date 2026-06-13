"""
tests/test_nrl_collector.py â€” Unit tests for the NRL collector.

Mocks API responses to verify parsing, normalisation, storage, and
duplicate handling.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports.nrl.collector import NRLCollector, NRL_SPORT_CODE

# ---------------------------------------------------------------------------
# Mock API responses
# ---------------------------------------------------------------------------

MOCK_FIXTURES = {
    "matches": [
        {
            "match_id": "1001",
            "round": 1,
            "date": "2026-03-05T19:50:00+11:00",
            "home_team": {"id": 12, "name": "Penrith Panthers"},
            "away_team": {"id": 7, "name": "Melbourne Storm"},
            "venue": "BlueBet Stadium",
            "status": "scheduled",
        },
        {
            "match_id": "1002",
            "round": 1,
            "date": "2026-03-06T17:30:00+10:00",
            "home_team": {"id": 1, "name": "Brisbane Broncos"},
            "away_team": {"id": 13, "name": "South Sydney Rabbitohs"},
            "venue": "Suncorp Stadium",
            "status": "completed",
        },
    ]
}

MOCK_MATCH_DETAIL = {
    "match_id": "1002",
    "round": 1,
    "date": "2026-03-06T17:30:00+10:00",
    "home_team": {"id": 1, "name": "Brisbane Broncos"},
    "away_team": {"id": 13, "name": "South Sydney Rabbitohs"},
    "venue": "Suncorp Stadium",
    "status": "completed",
    "score": {
        "home": 26,
        "away": 18,
        "home_tries": 4,
        "away_tries": 3,
        "home_goals": 5,
        "away_goals": 3,
        "home_field_goals": 0,
        "away_field_goals": 0,
    },
    "scoring_plays": [
        {"team": "Broncos", "player": "Reece Walsh", "type": "try", "minute": 12},
        {"team": "Broncos", "player": "Adam Reynolds", "type": "goal", "minute": 13},
    ],
}

MOCK_ODDS_ENTRIES = [
    {
        "event_id": "1002",
        "market_type": "WIN",
        "market_name": "WIN (sportsbet)",
        "bookmaker": "sportsbet",
        "team_name": "Brisbane Broncos",
        "team_external_id": "1",
        "odds": 1.75,
        "line": None,
        "timestamp": "2026-03-06T10:00:00Z",
    },
    {
        "event_id": "1002",
        "market_type": "WIN",
        "market_name": "WIN (sportsbet)",
        "bookmaker": "sportsbet",
        "team_name": "South Sydney Rabbitohs",
        "team_external_id": "13",
        "odds": 2.10,
        "line": None,
        "timestamp": "2026-03-06T10:00:00Z",
    },
    {
        "event_id": "1002",
        "market_type": "SPREAD",
        "market_name": "SPREAD (sportsbet)",
        "bookmaker": "sportsbet",
        "team_name": "Brisbane Broncos",
        "team_external_id": "1",
        "odds": 1.90,
        "line": -4.5,
        "timestamp": "2026-03-06T10:00:00Z",
    },
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestNRLConfig(unittest.TestCase):
    def test_loads_teams(self):
        c = NRLCollector(session=None)
        self.assertGreater(len(c._teams), 0)

    def test_team_count(self):
        c = NRLCollector(session=None)
        self.assertEqual(len(c._teams), 17)

    def test_resolve_team_id_fuzzy(self):
        c = NRLCollector(session=None)
        tid = c._resolve_team_id("Storm")
        self.assertEqual(tid, 7)
        tid = c._resolve_team_id("Panthers")
        self.assertEqual(tid, 12)


class TestNRLScheduleParsing(unittest.TestCase):
    def setUp(self):
        self.c = NRLCollector(session=None)

    def test_parse_count(self):
        events = self.c._parse_schedule(MOCK_FIXTURES, "2026")
        self.assertEqual(len(events), 2)

    def test_parse_structure(self):
        events = self.c._parse_schedule(MOCK_FIXTURES, "2026")
        evt = events[0]
        self.assertEqual(evt["external_id"], "1001")
        self.assertEqual(evt["status"], "scheduled")
        self.assertEqual(evt["venue"], "BlueBet Stadium")
        self.assertEqual(evt["country_code"], "AU")

    def test_parse_finished_status(self):
        events = self.c._parse_schedule(MOCK_FIXTURES, "2026")
        self.assertEqual(events[1]["status"], "finished")

    def test_participant_split(self):
        events = self.c._parse_schedule(MOCK_FIXTURES, "2026")
        parts = events[0]["participants"]
        self.assertEqual(len(parts), 2)
        home = [p for p in parts if p["home"]][0]
        away = [p for p in parts if not p["home"]][0]
        self.assertEqual(home["name"], "Penrith Panthers")
        self.assertEqual(away["name"], "Melbourne Storm")


class TestNRLMatchDetailParsing(unittest.TestCase):
    def setUp(self):
        self.c = NRLCollector(session=None)

    def test_score_breakdown(self):
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL, "1002")
        score = detail["score"]
        self.assertEqual(score["home_score"], 26)
        self.assertEqual(score["away_score"], 18)
        self.assertEqual(score["home_tries"], 4)
        self.assertEqual(score["away_goals"], 3)

    def test_scoring_plays(self):
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL, "1002")
        plays = detail.get("scoring_plays", [])
        self.assertEqual(len(plays), 2)
        self.assertEqual(plays[0]["type"], "try")


class TestNRLResultParsing(unittest.TestCase):
    def setUp(self):
        self.c = NRLCollector(session=None)

    def test_result_winner(self):
        result = self.c._parse_result(MOCK_MATCH_DETAIL, "1002")
        self.assertIsNotNone(result)
        self.assertEqual(result["winner_team_id"], 1)  # Broncos won 26-18
        self.assertEqual(result["margin"], 8)

    def test_result_none_for_scheduled(self):
        scheduled = dict(MOCK_MATCH_DETAIL)
        scheduled["status"] = "scheduled"
        self.assertIsNone(self.c._parse_result(scheduled, "1002"))


class TestNRLStorage(unittest.TestCase):
    def setUp(self):
        self.mock_session = MagicMock()
        self.c = NRLCollector(session=self.mock_session)

    def test_store_event_insert(self):
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None
        self.c.store_event({
            "external_id": "1001",
            "name": "Storm @ Panthers",
            "start_time": "2026-03-05T19:50:00+11:00",
            "status": "scheduled",
            "venue": "BlueBet Stadium",
            "round": "Round 1",
            "season": "2026",
            "participants": [
                {"external_id": "7", "name": "Melbourne Storm", "type": "team", "home": False},
                {"external_id": "12", "name": "Penrith Panthers", "type": "team", "home": True},
            ],
        })
        self.mock_session.commit.assert_called()

    def test_store_odds_skips_without_session(self):
        collector = NRLCollector(session=None)
        collector.store_odds(MOCK_ODDS_ENTRIES)

    def test_store_result_skips_without_session(self):
        collector = NRLCollector(session=None)
        collector.store_result({"event_id": "1002", "winner_team_id": 1})


class TestNRLHTTPIntegration(unittest.TestCase):
    def setUp(self):
        self.c = NRLCollector(session=None)

    @patch.object(NRLCollector, "_get")
    def test_fetch_schedule(self, mock_get):
        mock_get.return_value = MOCK_FIXTURES
        events = self.c.fetch_schedule(NRL_SPORT_CODE, "2026")
        self.assertEqual(len(events), 2)

    @patch.object(NRLCollector, "_get")
    def test_fetch_event_details(self, mock_get):
        mock_get.return_value = MOCK_MATCH_DETAIL
        detail = self.c.fetch_event_details("1002")
        self.assertEqual(detail["external_id"], "1002")


if __name__ == "__main__":
    unittest.main()

