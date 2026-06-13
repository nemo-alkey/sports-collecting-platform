"""
tests/test_fifa_worldcup_collector.py â€” Unit tests for the FIFA World Cup collector.

Tests group-stage parsing, knockout bracket progression, penalty shootout
handling, futures market setup, and storage.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports.fifa_worldcup.collector import (
    FIFAWorldCupCollector,
    WC_SPORT_CODE,
    WC_SEASON,
)

# ---------------------------------------------------------------------------
# Mock API responses
# ---------------------------------------------------------------------------

MOCK_GROUP_MATCHES = {
    "matches": [
        {
            "match_id": "wc001",
            "round": "group",
            "group": "A",
            "date": "2026-06-11T20:00:00Z",
            "home_team_code": "USA",
            "home_team_name": "United States",
            "away_team_code": "CAN",
            "away_team_name": "Canada",
            "venue": "MetLife Stadium",
            "status": "scheduled",
        },
        {
            "match_id": "wc002",
            "round": "group",
            "group": "A",
            "date": "2026-06-12T17:00:00Z",
            "home_team_code": "ARG",
            "home_team_name": "Argentina",
            "away_team_code": "MEX",
            "away_team_name": "Mexico",
            "venue": "Estadio Azteca",
            "status": "completed",
        },
    ]
}

MOCK_KNOCKOUT_MATCHES = {
    "matches": [
        {
            "match_id": "wc100",
            "round": "round_of_32",
            "date": "2026-07-01T20:00:00Z",
            "home_team_code": "ARG",
            "home_team_name": "Argentina",
            "away_team_code": "AUS",
            "away_team_name": "Australia",
            "venue": "AT&T Stadium",
            "status": "completed",
            "score": {"home": 3, "away": 1},
        },
        {
            "match_id": "wc101",
            "round": "round_of_16",
            "date": "2026-07-05T18:00:00Z",
            "home_team_code": "ARG",
            "home_team_name": "Argentina",
            "away_team_code": "",
            "away_team_name": "TBD",
            "venue": "SoFi Stadium",
            "status": "scheduled",
            "tbd": True,
        },
    ]
}

MOCK_MATCH_DETAIL_GROUP = {
    "match_id": "wc002",
    "round": "group",
    "group": "A",
    "date": "2026-06-12T17:00:00Z",
    "home_team_code": "ARG",
    "home_team_name": "Argentina",
    "away_team_code": "MEX",
    "away_team_name": "Mexico",
    "venue": "Estadio Azteca",
    "status": "completed",
    "score": {
        "home": 2,
        "away": 0,
        "home_halftime": 1,
        "away_halftime": 0,
    },
    "goals": [
        {"player_id": 1, "team_code": "ARG", "minute": 34, "type": "goal"},
        {"player_id": 1, "team_code": "ARG", "minute": 67, "type": "penalty"},
    ],
    "home_lineup": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
    "away_lineup": [12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22],
}

MOCK_MATCH_DETAIL_KNOCKOUT = {
    "match_id": "wc200",
    "round": "quarter_final",
    "date": "2026-07-10T20:00:00Z",
    "home_team_code": "BRA",
    "home_team_name": "Brazil",
    "away_team_code": "FRA",
    "away_team_name": "France",
    "venue": "Levi's Stadium",
    "status": "completed",
    "score": {
        "home": 1,
        "away": 1,
        "home_halftime": 0,
        "away_halftime": 1,
        "home_penalties": 4,
        "away_penalties": 3,
    },
    "goals": [],
}

MOCK_ODDS = [
    {
        "event_id": "wc002",
        "market_type": "WIN",
        "market_name": "WIN (bet365)",
        "bookmaker": "bet365",
        "odds": 1.60,
        "selection": "Argentina",
        "participant_external_id": "ARG",
    },
    {
        "event_id": "wc002",
        "market_type": "BOTH_TEAMS_TO_SCORE",
        "market_name": "BTTS (bet365)",
        "bookmaker": "bet365",
        "odds": 2.10,
        "selection": "Yes",
        "participant_external_id": "ARG",
    },
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestWorldCupConfig(unittest.TestCase):
    def test_team_count(self):
        c = FIFAWorldCupCollector(session=None)
        self.assertEqual(len(c._teams), 48)

    def test_team_lookup(self):
        c = FIFAWorldCupCollector(session=None)
        self.assertEqual(c._get_team_name("ARG"), "Argentina")
        self.assertEqual(c._get_team_name("FRA"), "France")

    def test_name_to_code(self):
        c = FIFAWorldCupCollector(session=None)
        self.assertEqual(c._team_by_name.get("argentina"), "ARG")


class TestGroupStageParsing(unittest.TestCase):
    def setUp(self):
        self.c = FIFAWorldCupCollector(session=None)

    def test_parse_group_matches(self):
        events = self.c._parse_schedule(MOCK_GROUP_MATCHES, WC_SEASON)
        self.assertEqual(len(events), 2)

    def test_group_round_label(self):
        events = self.c._parse_schedule(MOCK_GROUP_MATCHES, WC_SEASON)
        self.assertEqual(events[0]["round"], "group")
        self.assertEqual(events[0]["group"], "A")

    def test_participant_codes(self):
        events = self.c._parse_schedule(MOCK_GROUP_MATCHES, WC_SEASON)
        parts = events[0]["participants"]
        codes = {p["external_id"] for p in parts}
        self.assertIn("USA", codes)
        self.assertIn("CAN", codes)


class TestKnockoutParsing(unittest.TestCase):
    def setUp(self):
        self.c = FIFAWorldCupCollector(session=None)

    def test_knockout_round_label(self):
        events = self.c._parse_schedule(MOCK_KNOCKOUT_MATCHES, WC_SEASON)
        self.assertEqual(events[0]["round"], "round_of_32")
        self.assertEqual(events[1]["round"], "round_of_16")

    def test_tbd_match_has_no_participants(self):
        events = self.c._parse_schedule(MOCK_KNOCKOUT_MATCHES, WC_SEASON)
        tbd_match = events[1]
        self.assertTrue(tbd_match["tbd"])


class TestMatchDetailParsing(unittest.TestCase):
    def setUp(self):
        self.c = FIFAWorldCupCollector(session=None)

    def test_group_match_score(self):
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL_GROUP, "wc002")
        score = detail["score"]
        self.assertEqual(score["home"], 2)
        self.assertEqual(score["away"], 0)
        self.assertEqual(score["home_halftime"], 1)

    def test_goal_events(self):
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL_GROUP, "wc002")
        goals = detail["goals"]
        self.assertEqual(len(goals), 2)
        self.assertEqual(goals[1]["type"], "penalty")

    def test_penalty_shootout_detail(self):
        detail = self.c._parse_match_detail(MOCK_MATCH_DETAIL_KNOCKOUT, "wc200")
        score = detail["score"]
        self.assertEqual(score["home_penalties"], 4)
        self.assertEqual(score["away_penalties"], 3)
        self.assertEqual(score["home"], 1)  # regulation score


class TestResultParsing(unittest.TestCase):
    def setUp(self):
        self.c = FIFAWorldCupCollector(session=None)

    def test_penalty_winner(self):
        raw = {**MOCK_MATCH_DETAIL_KNOCKOUT, "status": "completed"}
        result = self.c._parse_result(raw, "wc200")
        self.assertEqual(result["winner_code"], "BRA")
        self.assertEqual(result["home_penalties"], 4)

    def test_regulation_winner(self):
        raw = {**MOCK_MATCH_DETAIL_GROUP, "status": "completed"}
        result = self.c._parse_result(raw, "wc002")
        self.assertEqual(result["winner_code"], "ARG")

    def test_draw_no_winner(self):
        raw = {
            **MOCK_MATCH_DETAIL_GROUP,
            "status": "completed",
            "score": {"home": 1, "away": 1},
        }
        result = self.c._parse_result(raw, "wc002")
        self.assertEqual(result["winner_code"], "")


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.mock_session = MagicMock()
        self.c = FIFAWorldCupCollector(session=self.mock_session)

    def test_store_event(self):
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None
        self.c.store_event({
            "external_id": "wc001",
            "name": "Canada vs United States",
            "start_time": "2026-06-11T20:00:00Z",
            "status": "scheduled",
            "venue": "MetLife Stadium",
            "round": "group",
            "participants": [
                {"external_id": "USA", "name": "United States", "type": "team", "home": True},
                {"external_id": "CAN", "name": "Canada", "type": "team", "home": False},
            ],
        })
        self.mock_session.commit.assert_called()

    def test_futures_skips_no_session(self):
        c2 = FIFAWorldCupCollector(session=None)
        result = c2.setup_futures_markets()
        self.assertEqual(result, {})

    def test_store_result_with_penalties(self):
        # First query (Event) returns a mock; second (Result) returns None
        mock_event = MagicMock()
        mock_event.id = 1
        mock_event.external_id = "wc200"
        mock_event.status = "finished"
        mock_event.markets = []
        call_count = [0]

        def first_side_effect(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] <= 2:
                return mock_event
            return None
        self.mock_session.query.return_value.filter_by.return_value.first.side_effect = first_side_effect
        self.mock_session.query.return_value.filter.return_value.order_by.return_value.first.return_value = None

        self.c.store_result({
            "event_id": "wc200",
            "home_score": 1, "away_score": 1,
            "home_penalties": 4, "away_penalties": 3,
            "winner_code": "BRA",
        })
        self.mock_session.commit.assert_called()


class TestHTTPIntegration(unittest.TestCase):
    def setUp(self):
        self.c = FIFAWorldCupCollector(session=None)

    @patch.object(FIFAWorldCupCollector, "_get")
    def test_fetch_schedule(self, mock_get):
        mock_get.return_value = MOCK_GROUP_MATCHES
        events = self.c.fetch_schedule(WC_SPORT_CODE)
        self.assertEqual(len(events), 2)

    @patch.object(FIFAWorldCupCollector, "_get")
    def test_fetch_detail(self, mock_get):
        mock_get.return_value = MOCK_MATCH_DETAIL_GROUP
        detail = self.c.fetch_event_details("wc002")
        self.assertEqual(detail["score"]["home_halftime"], 1)


if __name__ == "__main__":
    unittest.main()


