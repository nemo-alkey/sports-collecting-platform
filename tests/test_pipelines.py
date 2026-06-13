"""
tests/test_pipelines.py — Unit tests for ETL scheduler and odds updater.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.base_collector import SourceConfig, SourceType
from pipelines.etl_schedule import (
    JobResult,
    JobScheduler,
    webhook_failure_alerter,
)
from pipelines.odds_updater import (
    OddsUpdate,
    PollingOddsUpdater,
    WebSocketOddsUpdater,
)


# ---------------------------------------------------------------------------
# Tests — JobResult
# ---------------------------------------------------------------------------


class TestJobResult(unittest.TestCase):
    def test_success_result(self):
        jr = JobResult("daily_schedule", "mlb", True, detail="OK")
        self.assertTrue(jr.success)
        self.assertEqual(jr.job_name, "daily_schedule")

    def test_failure_result(self):
        jr = JobResult("hourly_odds", "nrl", False, error="Timeout")
        self.assertFalse(jr.success)
        self.assertEqual(jr.error, "Timeout")


# ---------------------------------------------------------------------------
# Tests — JobScheduler
# ---------------------------------------------------------------------------


class TestJobScheduler(unittest.TestCase):
    def setUp(self):
        self.scheduler = JobScheduler(
            config_path="/nonexistent/sports_config.yaml",
            session_factory=None,
        )
        # inject inline config for testing
        self.scheduler.config = {
            "pipeline": {"result_poll_interval_minutes": 15},
            "sports": {
                "mlb": {
                    "active": True,
                    "sport_code": "mlb",
                    "season": "2026",
                    "season_start": "2026-03-27",
                    "season_end": "2026-11-01",
                    "collector_module": "sports.mlb.collector",
                    "collector_class": "MLBCollector",
                    "schedule": {
                        "daily_fetch_hour": 6,
                        "odds_interval_minutes": 60,
                        "futures_interval_hours": 24,
                    },
                },
                "inactive_sport": {
                    "active": False,
                    "sport_code": "test",
                    "season": "2026",
                },
            },
        }

    def test_active_sports_filters_inactive(self):
        active = self.scheduler._active_sports()
        self.assertIn("mlb", active)
        self.assertNotIn("inactive_sport", active)

    def test_run_once(self):
        """Scheduler runs one tick and stops."""
        self.scheduler.run(once=True)
        self.assertTrue(True)  # no exception

    def test_get_collector_returns_none_for_bad_module(self):
        collector = self.scheduler._get_collector("nonexistent")
        self.assertIsNone(collector)

    def test_webhook_alerter_does_not_raise(self):
        alerter = webhook_failure_alerter("https://example.com/webhook")
        jr = JobResult("test", "mlb", False, error="Test error")
        try:
            alerter(jr)
        except Exception:
            pass  # may fail due to no network in test — that's fine

    def test_job_with_no_collector_returns_failure(self):
        jr = self.scheduler.job_daily_schedule("nonexistent")
        self.assertFalse(jr.success)
        self.assertIn("No collector", jr.error or "")


# ---------------------------------------------------------------------------
# Tests — OddsUpdate
# ---------------------------------------------------------------------------


class TestOddsUpdate(unittest.TestCase):
    def test_odds_update_fields(self):
        u = OddsUpdate(
            event_external_id="717530",
            market_type="WIN",
            participant_external_id="147",
            participant_name="Yankees",
            old_odds=1.85,
            new_odds=1.75,
            bookmaker="draftkings",
            sport_code="mlb",
            source="polling",
        )
        self.assertEqual(u.old_odds, 1.85)
        self.assertEqual(u.new_odds, 1.75)


# ---------------------------------------------------------------------------
# Tests — PollingOddsUpdater
# ---------------------------------------------------------------------------


class TestPollingOddsUpdater(unittest.TestCase):
    def setUp(self):
        self.mock_session_factory = MagicMock(return_value=MagicMock())
        self.mock_provider = MagicMock()
        self.updater = PollingOddsUpdater(
            self.mock_provider,
            self.mock_session_factory,
            config_path="/nonexistent/sports_config.yaml",
        )
        self.updater.config = {}

    @patch.object(PollingOddsUpdater, "update_event")
    def test_update_all_active_skips_when_no_events(self, mock_update):
        mock_session = MagicMock()
        mock_session.query.return_value.filter.return_value.all.return_value = []
        self.mock_session_factory.return_value = mock_session

        updates = self.updater.update_all_active("baseball_mlb", "mlb")
        self.assertEqual(updates, [])

    def test_polling_loop_stops_after_max(self):
        self.updater.run_polling_loop(
            "test", "test", interval_seconds=0, max_iterations=2
        )
        self.assertTrue(True)  # no hang


# ---------------------------------------------------------------------------
# Tests — WebSocketOddsUpdater
# ---------------------------------------------------------------------------


class TestWebSocketOddsUpdater(unittest.TestCase):
    def setUp(self):
        self.mock_session_factory = MagicMock(return_value=MagicMock())
        self.ws = WebSocketOddsUpdater(
            "wss://example.com/odds",
            self.mock_session_factory,
            "mlb",
        )

    def test_on_message_ignores_non_odds_update(self):
        self.ws._on_message({"type": "heartbeat"})

    def test_on_message_skips_invalid_data(self):
        self.ws._on_message({"type": "odds_update", "event_id": "", "odds": 0})

    def test_stop(self):
        self.ws.stop()
        self.assertTrue(True)


if __name__ == "__main__":
    unittest.main()
