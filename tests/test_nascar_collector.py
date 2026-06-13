"""
tests/test_nascar_collector.py â€” Unit tests for the NASCAR collector.

Mocks API responses for schedule, entry lists, qualifying, odds, results,
and futures integration.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports.nascar.collector import NASCARCollector, NASCAR_SPORT_CODE

# ---------------------------------------------------------------------------
# Mock API responses
# ---------------------------------------------------------------------------

MOCK_SCHEDULE = {
    "races": [
        {
            "race_id": "301",
            "race_name": "Daytona 500",
            "race_number": 1,
            "date": "2026-02-16T14:30:00-05:00",
            "track_name": "Daytona International Speedway",
            "track_type": "oval",
            "laps": 200,
            "status": "scheduled",
        },
        {
            "race_id": "302",
            "race_name": "Coca-Cola 600",
            "race_number": 14,
            "date": "2026-05-25T18:00:00-04:00",
            "track_name": "Charlotte Motor Speedway",
            "track_type": "oval",
            "laps": 400,
            "status": "completed",
        },
    ]
}

MOCK_RACE_DETAIL = {
    "race_id": "302",
    "race_name": "Coca-Cola 600",
    "race_number": 14,
    "date": "2026-05-25T18:00:00-04:00",
    "track_name": "Charlotte Motor Speedway",
    "laps": 400,
    "status": "completed",
    "entries": [
        {"driver_id": 5, "driver_name": "Kyle Larson", "car_number": "5"},
        {"driver_id": 9, "driver_name": "Chase Elliott", "car_number": "9"},
        {"driver_id": 11, "driver_name": "Denny Hamlin", "car_number": "11"},
    ],
    "qualifying_results": [
        {"driver_id": 5, "position": 1, "time": "29.85"},
        {"driver_id": 9, "position": 2, "time": "29.92"},
        {"driver_id": 11, "position": 3, "time": "30.01"},
    ],
}

MOCK_RACE_RESULT = {
    "race_id": "302",
    "race_name": "Coca-Cola 600",
    "status": "completed",
    "results": [
        {"driver_id": 5, "position": 1, "status": "Running", "laps_completed": 400, "laps_led": 152, "gap": 0.0},
        {"driver_id": 9, "position": 2, "status": "Running", "laps_completed": 400, "laps_led": 88, "gap": 0.45},
        {"driver_id": 11, "position": 3, "status": "Running", "laps_completed": 400, "laps_led": 60, "gap": 1.20},
    ],
    "cautions": 5,
    "lead_changes": 18,
}

MOCK_ODDS = [
    {
        "event_id": "302",
        "market_type": "WIN",
        "market_name": "WIN (draftkings)",
        "bookmaker": "draftkings",
        "driver_name": "Kyle Larson",
        "driver_external_id": "5",
        "odds": 4.50,
    },
    {
        "event_id": "302",
        "market_type": "WIN",
        "market_name": "WIN (draftkings)",
        "bookmaker": "draftkings",
        "driver_name": "Chase Elliott",
        "driver_external_id": "9",
        "odds": 6.00,
    },
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestNASCARConfig(unittest.TestCase):
    def test_driver_count(self):
        c = NASCARCollector(session=None)
        self.assertGreater(len(c._drivers), 30)

    def test_resolve_driver(self):
        c = NASCARCollector(session=None)
        did = c._resolve_driver_id("Kyle Busch")
        self.assertEqual(did, 8)

    def test_resolve_by_nickname(self):
        c = NASCARCollector(session=None)
        # normalize_driver_name handles nicknames via utils
        did = c._resolve_driver_id("Rowdy")
        self.assertEqual(did, 8)  # Kyle Busch


class TestNASCARScheduleParsing(unittest.TestCase):
    def setUp(self):
        self.c = NASCARCollector(session=None)

    def test_parse_count(self):
        events = self.c._parse_schedule(MOCK_SCHEDULE, "2026")
        self.assertEqual(len(events), 2)

    def test_parse_structure(self):
        events = self.c._parse_schedule(MOCK_SCHEDULE, "2026")
        evt = events[0]
        self.assertEqual(evt["external_id"], "301")
        self.assertEqual(evt["name"], "Daytona 500")
        self.assertEqual(evt["venue"], "Daytona International Speedway")
        self.assertEqual(evt["status"], "scheduled")

    def test_finished_race_status(self):
        events = self.c._parse_schedule(MOCK_SCHEDULE, "2026")
        self.assertEqual(events[1]["status"], "finished")


class TestNASCARRaceDetail(unittest.TestCase):
    def setUp(self):
        self.c = NASCARCollector(session=None)

    def test_entries_become_participants(self):
        detail = self.c._parse_race_detail(MOCK_RACE_DETAIL, "302")
        parts = detail["participants"]
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0]["type"], "driver")
        self.assertEqual(parts[0]["name"], "Kyle Larson")

    def test_qualifying_present(self):
        detail = self.c._parse_race_detail(MOCK_RACE_DETAIL, "302")
        self.assertEqual(len(detail["qualifying"]), 3)
        self.assertEqual(detail["qualifying"][0]["position"], 1)


class TestNASCARResultParsing(unittest.TestCase):
    def setUp(self):
        self.c = NASCARCollector(session=None)

    def test_winner(self):
        result = self.c._parse_result(MOCK_RACE_RESULT, "302")
        self.assertIsNotNone(result)
        self.assertEqual(result["winner_driver_id"], 5)

    def test_race_stats(self):
        result = self.c._parse_result(MOCK_RACE_RESULT, "302")
        self.assertEqual(result["cautions"], 5)
        self.assertEqual(result["lead_changes"], 18)

    def test_none_for_scheduled(self):
        pending = dict(MOCK_RACE_RESULT)
        pending["status"] = "scheduled"
        self.assertIsNone(self.c._parse_result(pending, "302"))


class TestNASCARStorage(unittest.TestCase):
    def setUp(self):
        self.mock_session = MagicMock()
        self.c = NASCARCollector(session=self.mock_session)

    def test_store_event(self):
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None
        self.c.store_event({
            "external_id": "301",
            "name": "Daytona 500",
            "start_time": "2026-02-16T14:30:00-05:00",
            "status": "scheduled",
            "venue": "Daytona",
            "season": "2026",
            "participants": [
                {"external_id": "5", "name": "Kyle Larson", "type": "driver"},
                {"external_id": "9", "name": "Chase Elliott", "type": "driver"},
            ],
            "qualifying": [],
        })
        self.mock_session.commit.assert_called()

    def test_store_odds_skips_no_session(self):
        c2 = NASCARCollector(session=None)
        c2.store_odds(MOCK_ODDS)

    def test_store_result_skips_no_session(self):
        c2 = NASCARCollector(session=None)
        c2.store_result({"event_id": "302", "winner_driver_id": 5})


class TestNASCARHTTPIntegration(unittest.TestCase):
    def setUp(self):
        self.c = NASCARCollector(session=None)

    @patch.object(NASCARCollector, "_get")
    def test_fetch_schedule(self, mock_get):
        mock_get.return_value = MOCK_SCHEDULE
        events = self.c.fetch_schedule(NASCAR_SPORT_CODE, "2026")
        self.assertEqual(len(events), 2)

    @patch.object(NASCARCollector, "_get")
    def test_fetch_details(self, mock_get):
        mock_get.return_value = MOCK_RACE_DETAIL
        detail = self.c.fetch_event_details("302")
        self.assertEqual(detail["external_id"], "302")


if __name__ == "__main__":
    unittest.main()

