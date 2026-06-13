"""
tests/test_mlb_collector.py â€” Unit tests for the MLB collector.

Uses mocked API responses to verify parsing, normalisation, storage, and
duplicate handling without hitting live endpoints.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
import time
from unittest.mock import MagicMock, patch

# Make core and sports importable from the test directory.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.base_collector import SourceConfig, SourceType
from sports.mlb.collector import MLBCollector, MLB_SPORT_CODE
from sports.mlb.models import (
    MLBGameDetail,
    MLBGameSummary,
    MLBOddsEntry,
    MLBPitcher,
    MLBResult,
    MLBTeam,
)


# ---------------------------------------------------------------------------
# Fixture: mock MLB Stats API responses
# ---------------------------------------------------------------------------

MOCK_SCHEDULE_RESPONSE = {
    "dates": [
        {
            "date": "2026-06-09",
            "games": [
                {
                    "gamePk": 717530,
                    "gameDate": "2026-06-09T23:10:00Z",
                    "status": {
                        "abstractGameState": "Preview",
                        "detailedState": "Scheduled",
                    },
                    "teams": {
                        "away": {
                            "team": {"id": 147, "name": "New York Yankees"},
                        },
                        "home": {
                            "team": {"id": 111, "name": "Boston Red Sox"},
                        },
                    },
                    "venue": {"id": 3, "name": "Fenway Park"},
                    "gameType": "R",
                    "doubleHeader": "N",
                },
                {
                    "gamePk": 717531,
                    "gameDate": "2026-06-09T23:40:00Z",
                    "status": {
                        "abstractGameState": "Final",
                        "detailedState": "Final",
                    },
                    "teams": {
                        "away": {
                            "team": {"id": 119, "name": "Los Angeles Dodgers"},
                        },
                        "home": {
                            "team": {"id": 137, "name": "San Francisco Giants"},
                        },
                    },
                    "venue": {"id": 2395, "name": "Oracle Park"},
                    "gameType": "R",
                    "doubleHeader": "N",
                },
            ],
        }
    ]
}

MOCK_GAME_FEED_RESPONSE = {
    "gamePk": 717530,
    "gameData": {
        "teams": {
            "away": {"id": 147, "name": "New York Yankees"},
            "home": {"id": 111, "name": "Boston Red Sox"},
        },
        "probablePitchers": {
            "away": {
                "id": 543037,
                "fullName": "Gerrit Cole",
                "pitchHand": {"code": "R"},
                "era": 2.63,
                "wins": 18,
                "losses": 5,
            },
            "home": {
                "id": 456789,
                "fullName": "Chris Sale",
                "pitchHand": {"code": "L"},
                "era": 3.16,
                "wins": 12,
                "losses": 8,
            },
        },
        "venue": {"id": 3, "name": "Fenway Park"},
        "datetime": {"dateTime": "2026-06-09T23:10:00Z"},
        "status": {"abstractGameState": "Final", "detailedState": "Final"},
    },
    "liveData": {
        "linescore": {
            "innings": [
                {"num": 1, "away": {"runs": 2}, "home": {"runs": 0}},
                {"num": 2, "away": {"runs": 0}, "home": {"runs": 1}},
                {"num": 3, "away": {"runs": 0}, "home": {"runs": 0}},
            ],
            "teams": {
                "away": {"runs": 5, "hits": 10, "errors": 1},
                "home": {"runs": 3, "hits": 7, "errors": 0},
            },
        }
    },
}

MOCK_ODDS_RESPONSE = [
    {
        "id": "abc123",
        "sport_key": "baseball_mlb",
        "home_team": "Boston Red Sox",
        "away_team": "New York Yankees",
        "bookmakers": [
            {
                "key": "draftkings",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "New York Yankees", "price": 1.85},
                            {"name": "Boston Red Sox", "price": 2.05},
                        ],
                    },
                    {
                        "key": "spreads",
                        "outcomes": [
                            {
                                "name": "New York Yankees",
                                "price": 1.91,
                                "point": -1.5,
                            },
                            {
                                "name": "Boston Red Sox",
                                "price": 1.91,
                                "point": 1.5,
                            },
                        ],
                    },
                    {
                        "key": "totals",
                        "outcomes": [
                            {"name": "Over", "price": 1.90, "point": 8.5},
                            {"name": "Under", "price": 1.90, "point": 8.5},
                        ],
                    },
                ],
            }
        ],
    }
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestMLBConfig(unittest.TestCase):
    """Config loading and team registry."""

    def test_load_config_defaults(self):
        """Collector initialises with defaults when config file is absent."""
        collector = MLBCollector(
            config_path="/nonexistent/mlb_config.yaml", session=None
        )
        self.assertIsNotNone(collector.config)
        self.assertFalse(collector._odds_enabled)

    def test_team_registry(self):
        """All 30 MLB teams are loaded into the cache."""
        collector = MLBCollector(session=None)
        self.assertEqual(len(collector._teams), 30)

    def test_team_lookup_by_id(self):
        """Fetch a team by its MLB Stats API id."""
        collector = MLBCollector(session=None)
        yankees = collector._get_team(147)
        self.assertIsNotNone(yankees)
        self.assertEqual(yankees.name, "New York Yankees")
        self.assertEqual(yankees.abbreviation, "NYY")
        self.assertEqual(yankees.league, "AL")

    def test_resolve_team_id_by_name(self):
        """Fuzzy-match a team name to its id."""
        collector = MLBCollector(session=None)
        tid = collector._resolve_team_id("Yankees")
        self.assertEqual(tid, 147)
        tid = collector._resolve_team_id("Red Sox")
        self.assertEqual(tid, 111)

    def test_default_source_config(self):
        """Collector creates a sensible default source when none provided."""
        collector = MLBCollector(session=None)
        self.assertEqual(collector.source.source_type, SourceType.API)
        self.assertIn("statsapi.mlb.com", collector.source.base_url)


class TestScheduleParsing(unittest.TestCase):
    """Parsing of the MLB /schedule endpoint."""

    def setUp(self):
        self.collector = MLBCollector(session=None)

    def test_parse_schedule_returns_correct_count(self):
        events = self.collector._parse_schedule(MOCK_SCHEDULE_RESPONSE, "2026")
        self.assertEqual(len(events), 2)

    def test_parse_schedule_event_structure(self):
        events = self.collector._parse_schedule(MOCK_SCHEDULE_RESPONSE, "2026")
        evt = events[0]
        self.assertEqual(evt["external_id"], "717530")
        self.assertEqual(evt["status"], "scheduled")
        self.assertEqual(evt["venue"], "Fenway Park")
        self.assertEqual(evt["country_code"], "US")
        self.assertEqual(evt["season"], "2026")
        self.assertIn("New York Yankees", evt["name"])
        self.assertIn("Boston Red Sox", evt["name"])

    def test_parse_schedule_participants(self):
        events = self.collector._parse_schedule(MOCK_SCHEDULE_RESPONSE, "2026")
        participants = events[0]["participants"]
        self.assertEqual(len(participants), 2)
        away = [p for p in participants if not p["home"]][0]
        home = [p for p in participants if p["home"]][0]
        self.assertEqual(away["external_id"], "147")
        self.assertEqual(away["name"], "New York Yankees")
        self.assertEqual(home["external_id"], "111")
        self.assertEqual(home["name"], "Boston Red Sox")

    def test_parse_final_game_status(self):
        events = self.collector._parse_schedule(MOCK_SCHEDULE_RESPONSE, "2026")
        self.assertEqual(events[1]["status"], "finished")


class TestGameDetailParsing(unittest.TestCase):
    """Parsing of the MLB game-feed endpoint."""

    def setUp(self):
        self.collector = MLBCollector(session=None)

    def test_parse_game_detail_basics(self):
        detail = self.collector._parse_game_detail(MOCK_GAME_FEED_RESPONSE, "717530")
        self.assertEqual(detail["external_id"], "717530")
        self.assertEqual(detail["venue"], "Fenway Park")
        self.assertEqual(detail["status"], "finished")

    def test_parse_pitchers(self):
        detail = self.collector._parse_game_detail(MOCK_GAME_FEED_RESPONSE, "717530")
        pitchers = detail.get("pitchers", {})
        self.assertEqual(pitchers["away"], "Gerrit Cole")
        self.assertEqual(pitchers["home"], "Chris Sale")
        self.assertEqual(pitchers["away_id"], 543037)

    def test_parse_score_summary(self):
        detail = self.collector._parse_game_detail(MOCK_GAME_FEED_RESPONSE, "717530")
        score = detail.get("score", {})
        self.assertEqual(score["away_runs"], 5)
        self.assertEqual(score["home_runs"], 3)
        self.assertEqual(score["away_hits"], 10)
        self.assertEqual(score["home_hits"], 7)
        self.assertEqual(score["away_errors"], 1)
        self.assertEqual(score["home_errors"], 0)

    def test_parse_innings_detail(self):
        detail = self.collector._parse_game_detail(MOCK_GAME_FEED_RESPONSE, "717530")
        innings = detail.get("innings_detail", "")
        parsed = json.loads(innings)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0]["num"], 1)
        self.assertEqual(parsed[0]["away"], 2)
        self.assertEqual(parsed[0]["home"], 0)


class TestOddsParsing(unittest.TestCase):
    """Parsing of The Odds API response."""

    def setUp(self):
        self.collector = MLBCollector(session=None)
        # Override team cache so _resolve_team_id works with test names.
        self.collector._team_by_name["new york yankees"] = 147
        self.collector._team_by_name["boston red sox"] = 111

    def test_parse_odds_entry_count(self):
        entries = self.collector._parse_odds(MOCK_ODDS_RESPONSE, "717530")
        # 3 markets Ã— 2 outcomes each = 6 entries
        self.assertEqual(len(entries), 6)

    def test_parse_odds_win_mapping(self):
        entries = self.collector._parse_odds(MOCK_ODDS_RESPONSE, "717530")
        win_entries = [e for e in entries if e["market_type"] == "WIN"]
        self.assertEqual(len(win_entries), 2)
        self.assertEqual(win_entries[0]["odds"], 1.85)
        self.assertEqual(win_entries[0]["bookmaker"], "draftkings")

    def test_parse_odds_spread_with_line(self):
        entries = self.collector._parse_odds(MOCK_ODDS_RESPONSE, "717530")
        spread_entries = [e for e in entries if e["market_type"] == "SPREAD"]
        self.assertEqual(len(spread_entries), 2)
        yankees_spread = [
            e for e in spread_entries if "Yankees" in e["selection"]
        ][0]
        self.assertEqual(yankees_spread["line"], -1.5)
        self.assertEqual(yankees_spread["odds"], 1.91)

    def test_parse_odds_total(self):
        entries = self.collector._parse_odds(MOCK_ODDS_RESPONSE, "717530")
        total_entries = [e for e in entries if e["market_type"] == "TOTAL"]
        self.assertEqual(len(total_entries), 2)

    def test_odds_disabled_returns_empty(self):
        collector = MLBCollector(session=None)
        result = collector.fetch_odds("717530")
        self.assertEqual(result, [])


class TestResultParsing(unittest.TestCase):
    """Parsing of final game results."""

    def setUp(self):
        self.collector = MLBCollector(session=None)

    def test_parse_result_final_game(self):
        result = self.collector._parse_result(MOCK_GAME_FEED_RESPONSE, "717530")
        self.assertIsNotNone(result)
        self.assertEqual(result["event_id"], "717530")
        self.assertEqual(result["away_score"], 5)
        self.assertEqual(result["home_score"], 3)
        self.assertEqual(result["margin"], 2)
        self.assertEqual(result["winner_team_id"], 147)  # Yankees

    def test_parse_result_returns_none_for_live(self):
        import copy
        live = copy.deepcopy(MOCK_GAME_FEED_RESPONSE)
        live["gameData"]["status"]["abstractGameState"] = "Live"
        result = self.collector._parse_result(live, "717530")
        self.assertIsNone(result)

    def test_parse_result_includes_hits_and_errors(self):
        result = self.collector._parse_result(MOCK_GAME_FEED_RESPONSE, "717530")
        self.assertEqual(result["away_hits"], 10)
        self.assertEqual(result["home_errors"], 0)


class TestResponseParser(unittest.TestCase):
    """The parse_response dispatcher."""

    def setUp(self):
        self.collector = MLBCollector(session=None)

    def test_dispatches_to_schedule_parser(self):
        result = self.collector.parse_response(MOCK_SCHEDULE_RESPONSE, endpoint="schedule")
        self.assertIsInstance(result, list)
        self.assertGreater(len(result), 0)

    def test_dispatches_to_game_detail_parser(self):
        result = self.collector.parse_response(MOCK_GAME_FEED_RESPONSE, endpoint="game_detail")
        self.assertIsInstance(result, dict)
        self.assertIn("pitchers", result)

    def test_dispatches_to_odds_parser(self):
        self.collector._team_by_name["new york yankees"] = 147
        self.collector._team_by_name["boston red sox"] = 111
        result = self.collector.parse_response(MOCK_ODDS_RESPONSE, endpoint="odds")
        self.assertIsInstance(result, list)
        self.assertGreater(len(result), 0)

    def test_unknown_endpoint_returns_raw(self):
        raw = {"custom": True}
        result = self.collector.parse_response(raw, endpoint="unknown")
        self.assertIs(result, raw)


class TestStorageWithMockedDB(unittest.TestCase):
    """Storage operations using a mocked SQLAlchemy session."""

    def setUp(self):
        self.mock_session = MagicMock()
        self.collector = MLBCollector(session=self.mock_session)

    def test_store_event_inserts_new_event(self):
        event_data = {
            "external_id": "717530",
            "name": "Yankees @ Red Sox",
            "start_time": "2026-06-09T23:10:00Z",
            "status": "scheduled",
            "venue": "Fenway Park",
            "country_code": "US",
            "round": "Regular Season",
            "season": "2026",
            "participants": [
                {"external_id": "147", "name": "New York Yankees", "type": "team", "home": False},
                {"external_id": "111", "name": "Boston Red Sox", "type": "team", "home": True},
            ],
        }
        # Mock: no existing event, no existing sport/competition
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None

        self.collector.store_event(event_data)
        self.mock_session.commit.assert_called()

    def test_store_odds_skips_without_session(self):
        collector = MLBCollector(session=None)
        collector.store_odds([{"event_id": "123", "odds": 1.5}])
        # Should not raise

    def test_store_result_skips_without_session(self):
        collector = MLBCollector(session=None)
        collector.store_result({"event_id": "123"})
        # Should not raise


class TestIntegrationWithMockedHTTP(unittest.TestCase):
    """End-to-end tests mocking the HTTP layer."""

    def setUp(self):
        self.collector = MLBCollector(session=None)

    @patch("sports.mlb.collector.MLBCollector._get")
    def test_fetch_schedule_integration(self, mock_get):
        mock_get.return_value = MOCK_SCHEDULE_RESPONSE
        events = self.collector.fetch_schedule(MLB_SPORT_CODE, "2026")
        self.assertEqual(len(events), 2)
        mock_get.assert_called_once()

    @patch("sports.mlb.collector.MLBCollector._get")
    def test_fetch_event_details_integration(self, mock_get):
        mock_get.return_value = MOCK_GAME_FEED_RESPONSE
        detail = self.collector.fetch_event_details("717530")
        self.assertEqual(detail["external_id"], "717530")
        self.assertIn("pitchers", detail)

    @patch("sports.mlb.collector.MLBCollector._get")
    def test_fetch_live_score_integration(self, mock_get):
        mock_get.return_value = MOCK_GAME_FEED_RESPONSE
        result = self.collector.fetch_live_score("717530")
        self.assertIsNotNone(result)
        self.assertEqual(result["margin"], 2)

    @patch("sports.mlb.collector.requests.get")
    def test_fetch_odds_with_enabled_api(self, mock_requests_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = MOCK_ODDS_RESPONSE
        mock_resp.raise_for_status = MagicMock()
        mock_requests_get.return_value = mock_resp

        odds_source = SourceConfig(
            name="odds_api",
            source_type=SourceType.API,
            base_url="https://api.the-odds-api.com/v4",
            api_key="test-key",
        )
        collector = MLBCollector(odds_source=odds_source, session=None)
        collector._team_by_name["new york yankees"] = 147
        collector._team_by_name["boston red sox"] = 111

        entries = collector.fetch_odds("717530")
        self.assertGreater(len(entries), 0)
        self.assertTrue(any(e["market_type"] == "WIN" for e in entries))


# ---------------------------------------------------------------------------
# MLB scraper tests (web scraping pipeline)
# ---------------------------------------------------------------------------


class TestMLBScheduleScraper(unittest.TestCase):
    """Test MLB scraper with mocked HTTP responses (Chapter 18)."""

    def setUp(self):
        from sports.mlb.scraper import MLBScheduleScraper
        self.scraper = MLBScheduleScraper()

    @patch("sports.mlb.scraper.MLBScheduleScraper._ensure_http_session")
    def test_fetch_schedule_returns_events(self, mock_session):
        """Test schedule parsing with sample API response."""
        raw = {
            "dates": [{
                "games": [{
                    "gamePk": 123456,
                    "gameDate": "2024-07-15T19:05:00Z",
                    "venue": {"name": "Fenway Park"},
                    "teams": {
                        "home": {"team": {"name": "Boston Red Sox", "id": 111}},
                        "away": {"team": {"name": "New York Yankees", "id": 147}},
                    },
                    "season": "2024",
                    "gameType": "R",
                    "status": {"abstractGameState": "Preview"},
                }]
            }]
        }
        mock_resp = MagicMock()
        mock_resp.json.return_value = raw
        mock_resp.raise_for_status = MagicMock()
        mock_session.return_value.get.return_value = mock_resp

        # Override _http_session so we don't need a real requests Session
        self.scraper._http_session = mock_session.return_value
        events = self.scraper.fetch_schedule("2024-07-15", "2024-07-15")

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["name"], "New York Yankees @ Boston Red Sox")
        self.assertEqual(events[0]["venue"], "Fenway Park")
        self.assertEqual(events[0]["status"], "scheduled")
        self.assertEqual(len(events[0]["participants"]), 2)

    def test_rate_limiting(self):
        """Test that consecutive calls are spaced by rate_limit_s."""
        self.scraper.rate_limit_s = 0.1
        # Use monotonic for consistency with the scraper internals.
        start = time.monotonic()
        self.scraper._rate_limit()
        self.scraper._rate_limit()
        elapsed = time.monotonic() - start
        self.assertGreaterEqual(elapsed, self.scraper.rate_limit_s * 0.5)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main()

