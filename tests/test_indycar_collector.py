"""
tests/test_indycar_collector.py â€” Unit tests for the IndyCar collector.

Mocks API responses for schedule, entry lists, qualifying, odds, results,
and futures integration.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports.indycar.collector import IndyCarCollector, INDYCAR_SPORT_CODE

# ---------------------------------------------------------------------------
# Mock API responses
# ---------------------------------------------------------------------------

MOCK_SCHEDULE = {
    "races": [
        {
            "race_id": "401",
            "race_name": "Indianapolis 500",
            "race_number": 6,
            "date": "2026-05-25T12:30:00-04:00",
            "track_name": "Indianapolis Motor Speedway",
            "track_type": "oval",
            "laps": 200,
            "status": "scheduled",
        },
        {
            "race_id": "402",
            "race_name": "Grand Prix of Long Beach",
            "race_number": 3,
            "date": "2026-04-13T15:00:00-07:00",
            "track_name": "Streets of Long Beach",
            "track_type": "street",
            "laps": 85,
            "status": "completed",
        },
    ]
}

MOCK_RACE_DETAIL = {
    "race_id": "402",
    "race_name": "Grand Prix of Long Beach",
    "race_number": 3,
    "date": "2026-04-13T15:00:00-07:00",
    "track_name": "Streets of Long Beach",
    "laps": 85,
    "status": "completed",
    "entries": [
        {"driver_id": 1, "driver_name": "Alex Palou", "car_number": "10"},
        {"driver_id": 3, "driver_name": "Josef Newgarden", "car_number": "2"},
        {"driver_id": 5, "driver_name": "Pato O'Ward", "car_number": "5"},
    ],
    "qualifying_results": [
        {"driver_id": 3, "position": 1, "time": "65.82"},
        {"driver_id": 1, "position": 2, "time": "65.95"},
        {"driver_id": 5, "position": 3, "time": "66.03"},
    ],
}

MOCK_RACE_RESULT = {
    "race_id": "402",
    "race_name": "Grand Prix of Long Beach",
    "status": "completed",
    "results": [
        {"driver_id": 1, "position": 1, "status": "Running", "laps_completed": 85, "laps_led": 52, "gap": 0.0},
        {"driver_id": 3, "position": 2, "status": "Running", "laps_completed": 85, "laps_led": 28, "gap": 1.85},
        {"driver_id": 5, "position": 3, "status": "Running", "laps_completed": 85, "laps_led": 5, "gap": 3.12},
    ],
    "cautions": 3,
    "lead_changes": 7,
}

MOCK_ODDS = [
    {
        "event_id": "402",
        "market_type": "WIN",
        "market_name": "WIN (betmgm)",
        "bookmaker": "betmgm",
        "driver_name": "Alex Palou",
        "driver_external_id": "1",
        "odds": 3.25,
    },
    {
        "event_id": "402",
        "market_type": "PLACE",
        "market_name": "PLACE (betmgm)",
        "bookmaker": "betmgm",
        "driver_name": "Josef Newgarden",
        "driver_external_id": "3",
        "odds": 1.80,
    },
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestIndyCarConfig(unittest.TestCase):
    def test_driver_count(self):
        c = IndyCarCollector(session=None)
        self.assertEqual(len(c._drivers), 20)

    def test_resolve_driver(self):
        c = IndyCarCollector(session=None)
        did = c._resolve_driver_id("Will Power")
        self.assertEqual(did, 4)

    def test_resolve_indy_winner(self):
        c = IndyCarCollector(session=None)
        did = c._resolve_driver_id("Josef Newgarden")
        self.assertEqual(did, 3)


class TestIndyCarScheduleParsing(unittest.TestCase):
    def setUp(self):
        self.c = IndyCarCollector(session=None)

    def test_parse_count(self):
        events = self.c._parse_schedule(MOCK_SCHEDULE, "2026")
        self.assertEqual(len(events), 2)

    def test_parse_structure(self):
        events = self.c._parse_schedule(MOCK_SCHEDULE, "2026")
        evt = events[0]
        self.assertEqual(evt["name"], "Indianapolis 500")
        self.assertEqual(evt["track_type"], "oval")

    def test_street_circuit(self):
        events = self.c._parse_schedule(MOCK_SCHEDULE, "2026")
        self.assertEqual(events[1]["track_type"], "street")


class TestIndyCarRaceDetail(unittest.TestCase):
    def setUp(self):
        self.c = IndyCarCollector(session=None)

    def test_driver_participants(self):
        detail = self.c._parse_race_detail(MOCK_RACE_DETAIL, "402")
        parts = detail["participants"]
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0]["type"], "driver")
        names = [p["name"] for p in parts]
        self.assertTrue(any("O'Ward" in n for n in names))

    def test_qualifying_grid(self):
        detail = self.c._parse_race_detail(MOCK_RACE_DETAIL, "402")
        self.assertEqual(detail["qualifying"][0]["driver_id"], 3)


class TestIndyCarResultParsing(unittest.TestCase):
    def setUp(self):
        self.c = IndyCarCollector(session=None)

    def test_winner(self):
        result = self.c._parse_result(MOCK_RACE_RESULT, "402")
        self.assertEqual(result["winner_driver_id"], 1)

    def test_none_for_scheduled(self):
        pending = dict(MOCK_RACE_RESULT)
        pending["status"] = "scheduled"
        self.assertIsNone(self.c._parse_result(pending, "402"))


class TestIndyCarStorage(unittest.TestCase):
    def setUp(self):
        self.mock_session = MagicMock()
        self.c = IndyCarCollector(session=self.mock_session)

    def test_store_event(self):
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None
        self.c.store_event({
            "external_id": "401",
            "name": "Indianapolis 500",
            "start_time": "2026-05-25T12:30:00-04:00",
            "status": "scheduled",
            "venue": "IMS",
            "season": "2026",
            "participants": [
                {"external_id": "1", "name": "Alex Palou", "type": "driver"},
            ],
            "qualifying": [],
        })
        self.mock_session.commit.assert_called()

    def test_futures_skips_no_session(self):
        c2 = IndyCarCollector(session=None)
        result = c2.setup_championship_market("2026")
        self.assertIsNone(result)


class TestIndyCarHTTPIntegration(unittest.TestCase):
    def setUp(self):
        self.c = IndyCarCollector(session=None)

    @patch.object(IndyCarCollector, "_get")
    def test_fetch_schedule(self, mock_get):
        mock_get.return_value = MOCK_SCHEDULE
        events = self.c.fetch_schedule(INDYCAR_SPORT_CODE, "2026")
        self.assertEqual(len(events), 2)

    @patch.object(IndyCarCollector, "_get")
    def test_fetch_details(self, mock_get):
        mock_get.return_value = MOCK_RACE_DETAIL
        detail = self.c.fetch_event_details("402")
        self.assertTrue(any("O'Ward" in p["name"] for p in detail["participants"]))


if __name__ == "__main__":
    unittest.main()

