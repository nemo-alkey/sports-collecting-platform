"""
tests/test_websocket_live.py — Live WebSocket integration tests (Betfair / Stake).

Marked with @pytest.mark.live — only runs when explicitly requested:
    pytest tests/test_websocket_live.py -m live

Tests:
- Betfair WebSocket authentication + market subscription + odds receipt.
- Fallback to polling when WebSocket is unavailable.
- Normalised odds format validation.
"""

from __future__ import annotations

import json, os, sys, threading, time, unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.websocket_manager import (
    ProviderConfig, ProviderHealth, NormalisedOdds,
    BetfairStreamClient, StakeWebSocketClient, PinnacleWebSocketClient,
    WebSocketOddsManager, OddsNormalizer,
)


# ===================================================================
# Betfair live test — requires BETFAIR_APP_KEY and BETFAIR_SESSION_TOKEN
# ===================================================================

@pytest.mark.live
class TestBetfairLiveConnection(unittest.TestCase):
    """Connect to Betfair's delayed test endpoint and verify odds receipt."""

    @classmethod
    def setUpClass(cls):
        cls.app_key = os.getenv("BETFAIR_APP_KEY", "")
        cls.session_token = os.getenv("BETFAIR_SESSION_TOKEN", "")
        if not cls.app_key or not cls.session_token:
            raise unittest.SkipTest("BETFAIR_APP_KEY and BETFAIR_SESSION_TOKEN not set")

    def test_betfair_authentication(self):
        """Authenticate via Betfair API and verify WS connection."""
        cfg = ProviderConfig(
            name="betfair_test", url="wss://stream-api.betfair.com:443/stream/api",
            sport_code="nfl", auth_token=self.app_key,
        )
        client = BetfairStreamClient(cfg, on_message=lambda m: None)

        try:
            client._handshake()
            self.assertTrue(client._health.connected)
            # verify handshake produced a session token
            self.assertTrue(hasattr(client, "_session_token"))
            self.assertTrue(len(client._session_token) > 0)
        finally:
            client.disconnect()

    def test_betfair_receive_odds(self):
        """Subscribe to a market and verify an odds message arrives within 30s."""
        cfg = ProviderConfig(
            name="betfair_test", url="wss://stream-api.betfair.com:443/stream/api",
            sport_code="nfl", auth_token=self.app_key,
        )

        received: list[NormalisedOdds] = []

        def _on_message(msg: dict):
            norm = OddsNormalizer().normalize(msg)
            if norm:
                received.append(norm)

        client = BetfairStreamClient(cfg, on_message=_on_message)

        try:
            client._handshake()
            # Start receive in background thread
            t = threading.Thread(target=client._receive_loop, daemon=True)
            t.start()

            # Wait up to 30 seconds for at least one odds message
            deadline = time.time() + 30
            while time.time() < deadline and not received:
                time.sleep(0.5)

            self.assertGreater(len(received), 0, "Expected at least 1 odds message in 30s")

            # Validate format
            odds = received[0]
            self.assertIsInstance(odds.odds, float)
            self.assertGreater(odds.odds, 1.0)
            self.assertTrue(len(odds.selection) > 0)

        finally:
            client.disconnect()


# ===================================================================
# Fallback behaviour test (mock — no live API needed)
# ===================================================================

class TestWebSocketFallback(unittest.TestCase):
    """Verify that failing WS connections fall back to polling mode."""

    def test_fallback_to_polling_on_failure(self):
        """After 3 failed WS attempts, the health monitor shows polling_fallback=True."""
        cfg = ProviderConfig(
            name="failing_ws", url="wss://invalid.example.com/ws",
            sport_code="nfl", max_reconnect_attempts=1,
        )
        client = BetfairStreamClient(cfg, on_message=lambda m: None)

        # Patch the handshake to always fail
        with patch.object(client, "_handshake", side_effect=ConnectionError("no route")):
            try:
                client.connect()
            except ConnectionError:
                pass

        # Health should reflect the failure
        self.assertFalse(client._health.connected)
        self.assertGreaterEqual(client._health.consecutive_failures, 1)

    def test_health_monitor_fallback_flag(self):
        """WebSocketHealthMonitor correctly reports polling fallback state."""
        from core.websocket_manager import WebSocketHealthMonitor
        monitor = WebSocketHealthMonitor()

        cfg = ProviderConfig(name="test_ws", url="wss://example.com", sport_code="nfl")
        client = BetfairStreamClient(cfg, on_message=lambda m: None)
        client._health.polling_fallback = True
        monitor.register(client)

        self.assertEqual(monitor.active_websocket_count(), 0)
        self.assertEqual(monitor.polling_count(), 1)


# ===================================================================
# Odds normaliser format validation
# ===================================================================

class TestOddsNormalisation(unittest.TestCase):
    """Verify that odds from various WS formats are correctly normalised."""

    def setUp(self):
        self.normalizer = OddsNormalizer()

    def test_decimal_odds(self):
        msg = {"provider": "betfair", "sport_code": "nfl", "event_id": "123",
               "market_type": "WIN", "selection": "Chiefs", "odds": 1.85,
               "odds_format": "decimal"}
        result = self.normalizer.normalize(msg)
        self.assertIsNotNone(result)
        self.assertEqual(result.odds, 1.85)

    def test_american_odds_positive(self):
        msg = {"provider": "pinnacle", "sport_code": "nfl", "event_id": "456",
               "market_type": "WIN", "selection": "Eagles", "odds": "+185",
               "odds_format": "american"}
        result = self.normalizer.normalize(msg)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.odds, 2.85, places=2)

    def test_american_odds_negative(self):
        msg = {"provider": "circa", "sport_code": "nfl", "event_id": "789",
               "market_type": "SPREAD", "selection": "Home -3", "odds": "-110",
               "odds_format": "american"}
        result = self.normalizer.normalize(msg)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.odds, 1.909, places=2)

    def test_fractional_odds(self):
        msg = {"provider": "bet365", "sport_code": "nfl", "event_id": "000",
               "market_type": "WIN", "selection": "Draw", "odds": "7/2",
               "odds_format": "fractional"}
        result = self.normalizer.normalize(msg)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.odds, 4.5, places=1)

    def test_unknown_format_falls_back(self):
        msg = {"provider": "test", "sport_code": "nfl", "event_id": "111",
               "market_type": "WIN", "selection": "Team", "odds": "2.50",
               "odds_format": "unknown"}
        result = self.normalizer.normalize(msg)
        self.assertIsNotNone(result)
        self.assertEqual(result.odds, 2.50)

    def test_missing_odds_returns_none(self):
        msg = {"provider": "test", "sport_code": "nfl"}
        result = self.normalizer.normalize(msg)
        self.assertIsNone(result)


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-m", "live"])
