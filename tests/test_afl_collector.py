"""
tests/test_afl_collector.py â€” Unit tests for the AFL collector.

Mocks API responses to verify parsing, normalisation, storage, and
duplicate handling.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports.afl.collector import AFLCollector, AFL_SPORT_CODE

# ---------------------------------------------------------------------------
# Mock API responses
# ---------------------------------------------------------------------------

MOCK_FIXTURES = {
    "matches": [
        {
            "match_id": "2001",
            "round": 1,
            "date": "2026-03-19T19:20:00+11:00",
            "home_team": {"id": 14, "name": "Richmond Tigers"},
            "away_team": {"id": 3, "name": "Carlton Blues"},
            "venue": "MCG",
            "status": "scheduled",
        },
        {
            "match_id": "2002",
            "round": 1,
            "date": "2026-03-20T14:10:00+10:00",
            "home_team": {"id": 2, "name": "Brisbane Lions"},
            "away_team": {"id": 7, "name": "Geelong Cats"},
            "venue": "The Gabba",
            "status": "completed",
        },
    ]
}

MOCK_MATCH_DETAIL = {
    "match_id": "2002",
    "round": 1,
    "date": "2026-03-20T14:10:00+10:00",
    "home_team": {"id": 2, "name": "Brisbane Lions"},
    "away_team": {"id": 7, "name": "Geelong Cats"},
    "venue": "The Gabba",
    "status": "completed",
    "score": {
        "home": 98,
        "away": 72,
        "home_goals": 15,
        "away_goals": 10,
        "home_behinds": 8,
        "away_behinds": 12,
    },
    "quarter_scores": [
        {"quarter": 1, "home_goals": 4, "home_behinds": 2, "away_goals": 2, "away_behinds": 3},
        {"quarter": 2, "home_goals": 3, "home_behinds": 3, "away_goals": 3, "away_behinds": 2},
        {"quarter": 3, "home_goals": 5, "home_behinds": 1, "away_goals": 2, "away_behinds": 4},
        {"quarter": 4, "home_goals": 3, "home_behinds": 2, "away_goals": 3, "away_behinds": 3},
    ],
}

MOCK_ODDS_ENTRIES = [
    {
        "event_id": "2002",
        "market_type": "WIN",
        "market_name": "WIN (tab)",
        "bookmaker": "tab",
        "team_name": "Brisbane Lions",
        "team_external_id": "2",
        "odds": 1.55,
        "line": None,
    },
    {
        "event_id": "2002",
        "market_type": "WIN",
        "market_name": "WIN (tab)",
        "bookmaker": "tab",
        "team_name": "Geelong Cats",
        "team_external_id": "7",
        "odds": 2.45,
        "line": None,
    },
    {
        "event_id": "2002",
        "market_type": "SPREAD",
        "market_name": "SPREAD (tab)",
        "bookmaker": "tab",
        "team_name": "Brisbane Lions",
        "team_external_id": "2",
        "odds": 1.90,
        "line": -12.5,
    },
    {
        "event_id": "2002",
        "market_type": "TOTAL",
        "market_name": "TOTAL (tab)",
        "bookmaker": "tab",
        "team_name": "Over",
        "team_external_id": "2",
        "odds": 1.88,
        "line": 165.5,
    },
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestAFLConfig(unittest.TestCase):
    def test_loads_teams(self):
        c = AFLCollector(session=None)
        self.assertGreater(len(c._teams), 0)

    def test_team_count(self):
        c = AFLCollector(session=None)
        self.assertEqual(len(c._teams), 18)

    def test_resolve_team_id_fuzzy(self):
        c = AFLCollector(session=None)
        tid = c._resolve_team_id("Cats")
        self.assertEqual(tid, 7)
        tid = c._resolve_team_id("Tigers")
        self.assertEqual(tid, 14)


class TestAFLScheduleParsing(unittest.TestCase):
    def setUp(self):
        self.c = AFLCollector(session=None)

    def test_parse_count(self):
        events = self.c._parse_schedule(MOCK_FIXTURES, "2026")
        self.assertEqual(len(events), 2)

    def test_parse_structure(self):
        events = self.c._parse_schedule(MOCK_FIXTURES, "2026")
        evt = events[0]
        self.assertEqual(evt["external_id"], "2001")
        self.assertEqual(evt["status"], "scheduled")
        self.assertEqual(evt["venue"], "MCG")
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
        self.assertEqual(home["name"], "Richmond Tigers")
        self.assertEqual(away["name"], "Carlton Blues")


class TestAFLMatchDetailParsing(unittest.TestCase):
    def setUp(self):
        self.c = AFLCollector(session=None)

    def test_score_breakdown(self):
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL, "2002")
        score = detail["score"]
        self.assertEqual(score["home_score"], 98)
        self.assertEqual(score["away_score"], 72)
        self.assertEqual(score["home_goals"], 15)
        self.assertEqual(score["away_behinds"], 12)

    def test_quarter_scores(self):
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL, "2002")
        quarters = detail.get("quarter_scores", [])
        self.assertEqual(len(quarters), 4)

    def test_goals_times_six_plus_behinds_equals_score(self):
        """Verify AFL scoring: home_goals*6 + home_behinds == home_score"""
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL, "2002")
        score = detail["score"]
        computed = score["home_goals"] * 6 + score["home_behinds"]
        self.assertEqual(computed, score["home_score"])


class TestAFLResultParsing(unittest.TestCase):
    def setUp(self):
        self.c = AFLCollector(session=None)

    def test_result_winner(self):
        result = self.c._parse_result(MOCK_MATCH_DETAIL, "2002")
        self.assertIsNotNone(result)
        self.assertEqual(result["winner_team_id"], 2)  # Lions won 98-72
        self.assertEqual(result["margin"], 26)

    def test_result_none_for_scheduled(self):
        scheduled = dict(MOCK_MATCH_DETAIL)
        scheduled["status"] = "scheduled"
        self.assertIsNone(self.c._parse_result(scheduled, "2002"))


class TestAFLStorage(unittest.TestCase):
    def setUp(self):
        self.mock_session = MagicMock()
        self.c = AFLCollector(session=self.mock_session)

    def test_store_event_insert(self):
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None
        self.c.store_event({
            "external_id": "2001",
            "name": "Blues @ Tigers",
            "start_time": "2026-03-19T19:20:00+11:00",
            "status": "scheduled",
            "venue": "MCG",
            "round": "Round 1",
            "season": "2026",
            "participants": [
                {"external_id": "3", "name": "Carlton Blues", "type": "team", "home": False},
                {"external_id": "14", "name": "Richmond Tigers", "type": "team", "home": True},
            ],
        })
        self.mock_session.commit.assert_called()

    def test_store_odds_skips_without_session(self):
        collector = AFLCollector(session=None)
        collector.store_odds(MOCK_ODDS_ENTRIES)

    def test_store_result_skips_without_session(self):
        collector = AFLCollector(session=None)
        collector.store_result({"event_id": "2002", "winner_team_id": 2})


class TestAFLHTTPIntegration(unittest.TestCase):
    def setUp(self):
        self.c = AFLCollector(session=None)

    @patch.object(AFLCollector, "_get")
    def test_fetch_schedule(self, mock_get):
        mock_get.return_value = MOCK_FIXTURES
        events = self.c.fetch_schedule(AFL_SPORT_CODE, "2026")
        self.assertEqual(len(events), 2)

    @patch.object(AFLCollector, "_get")
    def test_fetch_event_details(self, mock_get):
        mock_get.return_value = MOCK_MATCH_DETAIL
        detail = self.c.fetch_event_details("2002")
        self.assertEqual(detail["external_id"], "2002")


if __name__ == "__main__":
    unittest.main()

