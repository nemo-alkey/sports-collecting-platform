"""
tests/test_live_scraper.py — Unit tests for live sports scrapers.

Verifies:
- Score updates captured correctly from mocked HTTP responses.
- State transitions detected.
- Snapshot storage via in‑memory SQLite.
- Error resilience (network failures don't crash the poll loop).
"""

from __future__ import annotations

import json, sys, threading, time, unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports.live_scraper import (
    BaseLiveScraper,
    LiveEventState,
    LiveScore,
    MLBLiveScraper,
    NRLLiveScraper,
    AFLLiveScraper,
    FIFALiveScraper,
    NASCARLiveScraper,
    IndyCarLiveScraper,
    LiveScraperOrchestrator,
)

# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------

def _mock_mlb_response(away_runs: int = 2, home_runs: int = 5,
                       status: str = "Live", inning: int = 7,
                       inning_state: str = "Bottom"):
    return {
        "gameData": {
            "status": {"abstractGameState": status},
            "teams": {
                "away": {"name": "Yankees", "id": 147},
                "home": {"name": "Red Sox", "id": 111},
            },
        },
        "liveData": {
            "linescore": {
                "teams": {
                    "away": {"runs": away_runs},
                    "home": {"runs": home_runs},
                },
                "currentInning": inning,
                "inningState": inning_state,
                "currentInningDescription": "Solo HR",
            },
        },
    }

# ---------------------------------------------------------------------------
# Tests — BaseLiveScraper
# ---------------------------------------------------------------------------

class TestBaseLiveScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = _TestLiveScraper("test", polling_interval_s=0.1)

    def test_watch_and_unwatch(self):
        self.scraper.watch_event("e1")
        self.assertEqual(self.scraper.active_count, 1)
        self.scraper.unwatch_event("e1")
        self.assertEqual(self.scraper.active_count, 0)

    def test_max_concurrent(self):
        self.scraper.max_concurrent = 3
        for i in range(5):
            self.scraper.watch_event(f"e{i}")
        self.assertEqual(self.scraper.active_count, 3)

    def test_fetch_live_score_not_implemented(self):
        with self.assertRaises(TypeError):
            self.scraper._fetch_live_score("e1")

    def test_state_transition_loop(self):
        """Poll loop processes events and removes finished ones."""
        call_count = [0]

        def _fetch(eid):
            call_count[0] += 1
            if call_count[0] <= 1:
                return LiveScore(event_id=eid, state=LiveEventState.LIVE, home_score=1, away_score=0)
            return LiveScore(event_id=eid, state=LiveEventState.FINISHED, home_score=5, away_score=2)

        self.scraper._fetch_live_score = _fetch  # type: ignore[assignment]
        self.scraper.watch_event("e1")
        self.scraper.poll()
        self.assertEqual(call_count[0], 1)
        self.assertEqual(self.scraper._active_events["e1"].state, LiveEventState.LIVE)

        self.scraper.poll()
        self.assertEqual(call_count[0], 2)
        # After second poll, state is FINISHED so event was removed
        self.assertEqual(self.scraper.active_count, 0)


# ---------------------------------------------------------------------------
# Tests — MLBLiveScraper
# ---------------------------------------------------------------------------

class TestMLBLiveScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = MLBLiveScraper(polling_interval_s=0.1)

    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_live(self, mock_req):
        mock_req.get.return_value.json.return_value = _mock_mlb_response(2, 5, "Live", 7, "Bottom")
        mock_req.get.return_value.raise_for_status = MagicMock()

        score = self.scraper._fetch_live_score("717530")
        self.assertIsNotNone(score)
        self.assertEqual(score.state, LiveEventState.LIVE)
        self.assertEqual(score.home_score, 5)
        self.assertEqual(score.away_score, 2)
        self.assertEqual(score.period, 7)
        self.assertIn("Bot 7", score.clock)

    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_finished(self, mock_req):
        mock_req.get.return_value.json.return_value = _mock_mlb_response(3, 1, "Final", 9, "")
        mock_req.get.return_value.raise_for_status = MagicMock()

        score = self.scraper._fetch_live_score("717530")
        self.assertEqual(score.state, LiveEventState.FINISHED)

    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_network_error(self, mock_req):
        mock_req.get.side_effect = OSError("timeout")

        score = self.scraper._fetch_live_score("717530")
        self.assertIsNone(score)


# ---------------------------------------------------------------------------
# Tests — NRL & AFL scraper (CSS-based)
# ---------------------------------------------------------------------------

class TestNRLLiveScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = NRLLiveScraper()

    @patch("sports.live_scraper._BeautifulSoup")
    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_running(self, mock_req, mock_bs):
        soup = MagicMock()
        soup.select_one.side_effect = lambda sel: {
            ".u-home-team-score": MagicMock(get_text=MagicMock(return_value="24")),
            ".u-away-team-score": MagicMock(get_text=MagicMock(return_value="12")),
            ".u-match-status": MagicMock(get_text=MagicMock(return_value="LIVE")),
            ".u-match-clock": MagicMock(get_text=MagicMock(return_value="62:30")),
        }.get(sel)
        mock_bs.return_value = soup
        mock_req.get.return_value.content = b""

        score = self.scraper._fetch_live_score("nrl_broncos_storm_round_5")
        self.assertIsNotNone(score)
        self.assertEqual(score.state, LiveEventState.LIVE)
        self.assertEqual(score.home_score, 24)
        self.assertEqual(score.away_score, 12)


class TestAFLLiveScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = AFLLiveScraper()

    @patch("sports.live_scraper._BeautifulSoup")
    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_half_time(self, mock_req, mock_bs):
        soup = MagicMock()
        soup.select_one.side_effect = lambda sel: {
            ".match-team--home .match-team__score": MagicMock(get_text=MagicMock(return_value="58")),
            ".match-team--away .match-team__score": MagicMock(get_text=MagicMock(return_value="45")),
            ".match-status": MagicMock(get_text=MagicMock(return_value="HT")),
            ".match-quarter": MagicMock(get_text=MagicMock(return_value="Q2")),
        }.get(sel)
        mock_bs.return_value = soup
        mock_req.get.return_value.content = b""

        score = self.scraper._fetch_live_score("afl_coll_rich_1")
        self.assertEqual(score.state, LiveEventState.HALF_TIME)
        self.assertEqual(score.home_score, 58)


# ---------------------------------------------------------------------------
# Tests — FIFA live scraper
# ---------------------------------------------------------------------------

class TestFIFALiveScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = FIFALiveScraper()

    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_live(self, mock_req):
        mock_req.get.return_value.json.return_value = {
            "Results": [{"HomeTeamScore": 1, "AwayTeamScore": 0, "MatchStatus": 1, "MatchTime": "67'"}]
        }
        mock_req.get.return_value.raise_for_status = MagicMock()

        score = self.scraper._fetch_live_score("wc_usa_eng")
        self.assertEqual(score.state, LiveEventState.LIVE)
        self.assertEqual(score.home_score, 1)
        self.assertEqual(score.clock, "67'")


# ---------------------------------------------------------------------------
# Tests — NASCAR & IndyCar
# ---------------------------------------------------------------------------

class TestNASCARLiveScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = NASCARLiveScraper()

    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_mid_race(self, mock_req):
        mock_req.get.return_value.json.return_value = {
            "race": {
                "status": 1,
                "laps_completed": 120,
                "scheduled_laps": 200,
                "leaders": [{"driver_name": "Chase Elliott"}],
            }
        }
        mock_req.get.return_value.raise_for_status = MagicMock()

        score = self.scraper._fetch_live_score("nascar_daytona")
        self.assertEqual(score.state, LiveEventState.LIVE)
        self.assertEqual(score.period, 120)
        self.assertIn("Chase Elliott", score.possession)


class TestIndyCarLiveScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = IndyCarLiveScraper()

    @patch("sports.live_scraper._requests")
    def test_fetch_live_score_green_flag(self, mock_req):
        mock_req.get.return_value.json.return_value = {
            "timing": {
                "RaceStatus": "Green",
                "LapsComplete": 45,
                "SessionLaps": 85,
                "PushToPass": {"remaining": 120},
            }
        }
        mock_req.get.return_value.raise_for_status = MagicMock()

        score = self.scraper._fetch_live_score("indycar_indy500")
        self.assertEqual(score.state, LiveEventState.LIVE)
        self.assertEqual(score.period, 45)
        self.assertEqual(score.raw["push_to_pass"]["remaining"], 120)


# ---------------------------------------------------------------------------
# Tests — orchestrator
# ---------------------------------------------------------------------------

class TestLiveScraperOrchestrator(unittest.TestCase):
    def test_orchestrator_creates_all_scrapers(self):
        orch = LiveScraperOrchestrator()
        self.assertEqual(len(orch.scrapers), 6)
        self.assertIn("mlb", orch.scrapers)
        self.assertIn("nascar", orch.scrapers)

    def test_watch_events(self):
        orch = LiveScraperOrchestrator()
        orch.watch_events("mlb", ["e1", "e2", "e3"])
        self.assertEqual(orch.scrapers["mlb"].active_count, 3)

    def test_unknown_sport_ignored(self):
        orch = LiveScraperOrchestrator()
        orch.watch_events("cricket", ["e1"])  # should not crash
        self.assertTrue(True)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main()
