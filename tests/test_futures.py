"""
tests/test_futures.py — Unit tests for the antepost futures collector.

Tests name normalisation, odds movement detection, config loading,
and the refresh pipeline with mocked API responses.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.base_collector import SourceConfig, SourceType
from futures.future_markets import (
    AntepostFuturesCollector,
    FuturesMarketManager,
    OddsMovement,
    _normalize_participant_name,
)

# ---------------------------------------------------------------------------
# Mock odds API response (outrights)
# ---------------------------------------------------------------------------

MOCK_OUTRIGHT_ODDS = [
    {
        "id": "abc",
        "sport_key": "baseball_mlb",
        "bookmakers": [
            {
                "key": "draftkings",
                "markets": [
                    {
                        "key": "outrights",
                        "outcomes": [
                            {"name": "New York Yankees", "price": 5.50},
                            {"name": "Los Angeles Dodgers", "price": 4.00},
                            {"name": "Atlanta Braves", "price": 8.00},
                        ],
                    }
                ],
            },
            {
                "key": "betmgm",
                "markets": [
                    {
                        "key": "outrights",
                        "outcomes": [
                            {"name": "New York Yankees", "price": 6.00},
                            {"name": "Los Angeles Dodgers", "price": 3.75},
                        ],
                    }
                ],
            },
        ],
    }
]

MOCK_SPORT_CFG = {
    "sport_key": "baseball_mlb",
    "sport_code": "mlb",
    "competition": "MLB 2026 Regular Season",
    "season": "2026",
    "participant_type": "team",
    "market_type": "CHAMPIONSHIP_WINNER",
    "market_name": "World Series Winner",
    "bookmakers": ["draftkings", "betmgm"],
    "regions": ["us"],
    "refresh_interval_minutes": 60,
    "movement_threshold_pct": 10.0,
}


# ---------------------------------------------------------------------------
# Tests — name normalisation
# ---------------------------------------------------------------------------


class TestNameNormalisation(unittest.TestCase):
    def test_team_normalisation(self):
        result = _normalize_participant_name("New York Yankees", "mlb", "team")
        self.assertIn("Yankees", result)

    def test_driver_normalisation(self):
        result = _normalize_participant_name("Kyle Busch #8", "nascar", "driver")
        self.assertIn("Kyle Busch", result)

    def test_driver_sport_auto_detect(self):
        result = _normalize_participant_name("Scott Dixon #9", "indycar", "team")
        self.assertIn("Scott Dixon", result)

    def test_strips_sponsor(self):
        # Sponsor regex matches "| Team", "| Racing", "- Motorsport", etc.
        result = _normalize_participant_name(
            "Chase Elliott | Team", "nascar", "driver"
        )
        self.assertIn("Chase Elliott", result)
        self.assertNotIn("Team", result)


# ---------------------------------------------------------------------------
# Tests — OddsMovement
# ---------------------------------------------------------------------------


class TestOddsMovement(unittest.TestCase):
    def test_pct_change(self):
        m = OddsMovement(
            participant_name="Yankees",
            participant_external_id="147",
            bookmaker="draftkings",
            old_odds=5.0,
            new_odds=4.0,
            market_type="WIN",
            sport_code="mlb",
        )
        self.assertAlmostEqual(m.pct_change, 20.0)

    def test_direction_shortened(self):
        m = OddsMovement("", "", "", old_odds=5.0, new_odds=4.0, market_type="", sport_code="")
        self.assertEqual(m.direction, "shortened")

    def test_direction_drifted(self):
        m = OddsMovement("", "", "", old_odds=4.0, new_odds=5.0, market_type="", sport_code="")
        self.assertEqual(m.direction, "drifted")

    def test_direction_unchanged(self):
        m = OddsMovement("", "", "", old_odds=4.0, new_odds=4.0, market_type="", sport_code="")
        self.assertEqual(m.direction, "unchanged")


# ---------------------------------------------------------------------------
# Tests — FuturesMarketManager (DB layer)
# ---------------------------------------------------------------------------


class TestFuturesMarketManager(unittest.TestCase):
    def setUp(self):
        self.mock_session = MagicMock()
        self.fmm = FuturesMarketManager(self.mock_session)

    def test_ensure_market_creates(self):
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None
        market = self.fmm.ensure_championship_market(1)
        self.mock_session.add.assert_called()
        self.assertIsNotNone(market)

    def test_ensure_market_returns_existing(self):
        mock_market = MagicMock()
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = mock_market
        result = self.fmm.ensure_championship_market(1)
        self.assertEqual(result, mock_market)

    def test_populate_selections(self):
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None
        count = self.fmm.populate_selections(1, [
            {"participant_id": 10, "odds": 5.0},
            {"participant_id": 20, "odds": 8.0},
        ])
        self.assertEqual(count, 2)
        self.mock_session.commit.assert_called()


# ---------------------------------------------------------------------------
# Tests — AntepostFuturesCollector
# ---------------------------------------------------------------------------


class TestAntepostCollector(unittest.TestCase):
    def setUp(self):
        self.mock_session = MagicMock()
        self.mock_odds_source = SourceConfig(
            name="odds",
            source_type=SourceType.API,
            base_url="https://api.the-odds-api.com/v4",
            api_key="test-key",
        )
        self.collector = AntepostFuturesCollector(
            self.mock_odds_source,
            self.mock_session,
            config_path="/nonexistent/futures_config.yaml",
        )
        # Override with inline config for testing
        self.collector.config = {"mlb_test": MOCK_SPORT_CFG}

    @patch("futures.future_markets.requests.get")
    def test_fetch_outright_odds(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = MOCK_OUTRIGHT_ODDS
        mock_resp.raise_for_status = MagicMock()
        mock_get.return_value = mock_resp

        raw = self.collector._fetch_outright_odds(MOCK_SPORT_CFG)
        self.assertEqual(len(raw), 1)
        self.assertIn("bookmakers", raw[0])

    @patch("futures.future_markets.requests.get")
    def test_refresh_sport_handles_missing_competition(self, mock_get):
        """When Competition is not in DB, refresh returns empty movements."""
        mock_resp = MagicMock()
        mock_resp.json.return_value = MOCK_OUTRIGHT_ODDS
        mock_resp.raise_for_status = MagicMock()
        mock_get.return_value = mock_resp

        # No Sport or Competition in DB
        self.mock_session.query.return_value.filter_by.return_value.first.return_value = None

        movements = self.collector.refresh_sport("mlb_test", MOCK_SPORT_CFG)
        self.assertEqual(movements, [])

    def test_refresh_skips_without_api_key(self):
        collector = AntepostFuturesCollector(
            SourceConfig(name="odds", source_type=SourceType.API,
                         base_url="https://example.com", api_key=""),
            self.mock_session,
            config_path="/nonexistent/futures_config.yaml",
        )
        collector.config = {"mlb_test": MOCK_SPORT_CFG}
        # Should not raise — just return empty
        result = collector._fetch_outright_odds(MOCK_SPORT_CFG)
        self.assertEqual(result, [])

    def test_config_not_found_returns_empty(self):
        collector = AntepostFuturesCollector(
            self.mock_odds_source, self.mock_session,
            config_path="/nonexistent/futures_config.yaml",
        )
        self.assertEqual(collector.config, {})


if __name__ == "__main__":
    unittest.main()
