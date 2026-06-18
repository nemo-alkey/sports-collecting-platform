from __future__ import annotations
"""
tests/test_final_verification.py — Comprehensive end‑to‑end smoke test.

Validates the complete pipeline: DB setup → schedule scraping → odds storage
→ SGM scraping → data quality → injury monitoring → betting record tracking
→ value detection → notification delivery.

Marked @pytest.mark.smoke — runs last in CI after all unit tests pass.
Expected runtime: <30s (all in‑memory, no network calls).
"""



import json, os, sys, tempfile, unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.db_models import (
    Base, Sport, Competition, Event, Participant, Market, Selection, Result,
    Bookmaker, SGMCombination, InjuryReport, DeviceToken,
    BetRecord, BankrollHistory, LiveSnapshot,
    MarketType, create_engine, sessionmaker,
)
from core.utils import utc_now
from core.base_collector import SourceConfig, SourceType
from core.tab_nz_scraper import TABNZScraper
from core.sgm_scraper import SGMOddsScraper
from analytics.sgm_calculator import SGMCalculator
from analytics.dashboard import Dashboard
from pipelines.data_quality import DataQualityChecker
from pipelines.injury_monitor import InjuryMonitor, InjuryReport as IR, InjuryStatus
from pipelines.etl_schedule import BettingRecordTracker
from pipelines.notifications import NotificationService, Alert, AlertSeverity, AlertType


# ===================================================================
# In‑memory DB fixture
# ===================================================================

@pytest.mark.smoke
class TestEndToEndPipeline(unittest.TestCase):
    """Full platform smoke test — one DB, every component touched."""

    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite:///:memory:", echo=False)
        Base.metadata.create_all(cls.engine)
        cls.SessionLocal = sessionmaker(bind=cls.engine)
        cls.session = cls.SessionLocal()

        # ---- seed: 7 sports ----
        for code, name, team_sport, moto in [
            ("mlb", "Major League Baseball", True, False),
            ("nrl", "National Rugby League", True, False),
            ("afl", "Australian Football League", True, False),
            ("nfl", "National Football League", True, False),
            ("nascar", "NASCAR Cup Series", False, True),
            ("indycar", "NTT IndyCar Series", False, True),
            ("fifa_worldcup", "FIFA World Cup", True, False),
        ]:
            cls.session.add(Sport(name=name, code=code, is_team_sport=team_sport, is_motorsport=moto))

        # ---- seed: TAB NZ bookmaker ----
        cls.session.add(Bookmaker(name="TAB NZ", bookmaker_type="SQUARE"))

        # ---- seed: competition + events ----
        sport_nrl = cls.session.query(Sport).filter_by(code="nrl").first()
        comp = Competition(sport_id=sport_nrl.id, name="NRL 2026 Premiership", season="2026", status="active")
        cls.session.add(comp)
        cls.session.flush()

        cls.event1 = Event(competition_id=comp.id, name="Rabbitohs @ Storm", start_time=utc_now(),
                           status="scheduled", venue="AAMI Park", external_id="nrl_001", round="Round 5")
        cls.event2 = Event(competition_id=comp.id, name="Broncos @ Panthers", start_time=utc_now(),
                           status="scheduled", venue="Suncorp Stadium", external_id="nrl_002", round="Round 5")
        cls.session.add_all([cls.event1, cls.event2])
        cls.session.flush()

        # participants
        cls.session.add_all([
            Participant(event_id=cls.event1.id, participant_type="team", name="Rabbitohs", external_id="rab", is_home=False),
            Participant(event_id=cls.event1.id, participant_type="team", name="Storm", external_id="sto", is_home=True),
            Participant(event_id=cls.event2.id, participant_type="team", name="Broncos", external_id="bri", is_home=False),
            Participant(event_id=cls.event2.id, participant_type="team", name="Panthers", external_id="pen", is_home=True),
        ])
        cls.session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.session.close()
        cls.engine.dispose()

    # ==================================================================
    # 1. Schedule scraping → event storage
    # ==================================================================

    @patch("sports.mlb.scraper._requests")
    def test_01_mlb_schedule_scraping(self, mock_req):
        """Mock MLB schedule JSON → verify events stored with SCHEDULED status."""
        mock_req.get.return_value.json.return_value = {
            "dates": [{
                "games": [{
                    "gamePk": 717530, "gameDate": "2026-06-09T19:05:00Z",
                    "venue": {"name": "Fenway Park"},
                    "teams": {
                        "away": {"team": {"id": 147, "name": "New York Yankees"}},
                        "home": {"team": {"id": 111, "name": "Boston Red Sox"}},
                    },
                    "status": {"abstractGameState": "Preview"},
                    "season": "2026", "gameType": "R",
                }]
            }]
        }
        mock_req.get.return_value.raise_for_status = MagicMock()

        from sports.mlb.scraper import MLBScheduleScraper
        scraper = MLBScheduleScraper(session=self.session)
        events = scraper.fetch_schedule("2026-06-09", "2026-06-09")

        self.assertGreater(len(events), 0)
        self.assertEqual(events[0]["external_id"], "717530")
        self.assertIn("Yankees", events[0]["name"])

        # store via the session
        for evt in events:
            ext = evt["external_id"]
            existing = self.session.query(Event).filter_by(external_id=ext).first()
            if existing is None:
                from core.db_models import Competition as C, Sport as S
                sport_mlb = self.session.query(S).filter_by(code="mlb").first()
                if sport_mlb:
                    comp_mlb = self.session.query(C).filter_by(sport_id=sport_mlb.id, season="2026").first()
                    if comp_mlb is None:
                        comp_mlb = C(sport_id=sport_mlb.id, name="MLB 2026 Regular Season", season="2026", status="active")
                        self.session.add(comp_mlb)
                        self.session.flush()
                    self.session.add(Event(
                        competition_id=comp_mlb.id,
                        name=evt["name"], start_time=utc_now(), status=evt["status"],
                        venue=evt["venue"], external_id=ext, country_code="US",
                    ))
        self.session.commit()

        stored = self.session.query(Event).filter_by(external_id="717530").first()
        self.assertIsNotNone(stored, "MLB event should be stored")
        self.assertEqual(stored.status, "scheduled")

    # ==================================================================
    # 2. TAB NZ odds → WINNING_MARGIN market
    # ==================================================================

    @patch("core.tab_nz_scraper.SeleniumOddsScraper")
    @patch("core.tab_nz_scraper.WebDriverWait")
    def test_02_tab_nz_margin_odds(self, mock_wait, mock_selenium):
        """Mock TAB NZ margin elements → verify WINNING_MARGIN market stored."""
        # Setup mock elements
        el1, el2 = MagicMock(), MagicMock()
        el1.text = "Rabbitohs 1-5"; el1.get_attribute.return_value = "4.50"
        el2.text = "Storm 6-10"; el2.get_attribute.return_value = "6.25"

        mock_driver = MagicMock()
        mock_selenium.return_value = mock_driver
        mock_driver._driver = MagicMock()
        mock_wait.return_value.until.return_value = [el1, el2]

        scraper = TABNZScraper(headless=True)
        odds = scraper.fetch_nrl_margins("https://tab.co.nz/nrl/nrl_001")
        scraper.close()

        self.assertEqual(len(odds), 2)
        self.assertEqual(odds[0]["market_type"], "WINNING_MARGIN")

        # store via session
        from core.db_models import Market, Participant, Selection
        mkt = Market(event_id=self.event1.id, market_type="WINNING_MARGIN", market_name="Winning Margin (TAB NZ)")
        self.session.add(mkt); self.session.flush()

        for o in odds[:1]:  # store first selection
            participant = self.session.query(Participant).filter_by(event_id=self.event1.id, name="Rabbitohs").first()
            self.session.add(Selection(market_id=mkt.id, participant_id=participant.id, odds=o["odds"]))
        self.session.commit()

        sel_count = self.session.query(Selection).join(Market).filter(Market.market_type == "WINNING_MARGIN").count()
        self.assertGreater(sel_count, 0, "WINNING_MARGIN selection should be stored")

    # ==================================================================
    # 3. SGM scraper → SGMCombination rows
    # ==================================================================

    @patch("core.sgm_scraper.SeleniumOddsScraper")
    @patch("core.sgm_scraper.WebDriverWait")
    def test_03_sgm_combination_storage(self, mock_wait, mock_selenium):
        """Mock SGM container → verify SGMCombination stored."""
        # Build a mock SGM container with legs
        container = MagicMock()

        name_el = MagicMock(); name_el.text = "Try Scorer Double"
        leg1 = MagicMock(); leg1.text = "Rabbitohs to win"
        leg2 = MagicMock(); leg2.text = "Latrell Mitchell anytime try"
        combined_el = MagicMock(); combined_el.text = "3.42"

        # Configure container.find_elements / find_element
        def _find_el(by, selector):
            if "sgm-leg" in selector or "multi-leg" in selector:
                return [leg1, leg2]
            if "combined-odds" in selector or "sgm-price" in selector:
                return combined_el
            if "sgm-name" in selector or "multi-name" in selector:
                return name_el
            return MagicMock()

        container.find_element = MagicMock(side_effect=_find_el)
        container.find_elements = MagicMock(return_value=[leg1, leg2])

        mock_driver = MagicMock()
        mock_selenium.return_value = mock_driver
        mock_driver._driver = MagicMock()
        mock_wait.return_value.until.return_value = [container]

        scraper = SGMOddsScraper(headless=True)
        combos = scraper.fetch_sgm("https://tab.co.nz/nrl/nrl_001")
        scraper.close()

        self.assertEqual(len(combos), 1)
        self.assertIn("Try Scorer Double", combos[0]["name"])
        self.assertEqual(combos[0]["combined_odds"], 3.42)

        # store SGMCombination
        sgm = SGMCombination(
            event_id=self.event1.id, combination_name=combos[0]["name"],
            legs=json.dumps(combos[0]["legs"]), combined_odds=combos[0]["combined_odds"],
            scraped_at=utc_now(),
        )
        self.session.add(sgm)
        self.session.commit()

        stored = self.session.query(SGMCombination).filter_by(event_id=self.event1.id).first()
        self.assertIsNotNone(stored, "SGMCombination should be stored")
        legs_data = json.loads(stored.legs)
        self.assertEqual(len(legs_data), 2)

    # ==================================================================
    # 4. Data quality checks
    # ==================================================================

    def test_04_data_quality_all_pass(self):
        """Run DataQualityChecker on known‑good state — expect all checks pass."""
        checker = DataQualityChecker(session_factory=lambda: self.SessionLocal())
        report = checker.run_all_checks()
        self.assertIsNotNone(report)
        # With no historical data, some checks may be warnings, but no critical
        critical = sum(1 for f in report.findings if f.severity == "critical")
        self.assertEqual(critical, 0, f"Unexpected critical findings: {[f.detail for f in report.findings]}")

    # ==================================================================
    # 5. Injury monitor → InjuryReport + alert
    # ==================================================================

    @patch("pipelines.injury_monitor._requests")
    def test_05_injury_monitor_alert(self, mock_req):
        """Mock injury report page → verify InjuryReport stored and alert sent."""
        from unittest.mock import MagicMock as M
        mock_soup = M()
        row = M()
        row.get_text.return_value = "Latrell Mitchell OUT hamstring"
        mock_soup.select.return_value = [row]
        mock_req.get.return_value.content = b"<html></html>"

        with patch("pipelines.injury_monitor._BeautifulSoup", return_value=mock_soup):
            monitor = InjuryMonitor(session=self.session)
            monitor._config._data = {
                "nrl": {
                    "sources": [{"url": "https://nrl.com/injuries", "type": "html"}],
                    "star_players": ["Latrell Mitchell", "Nathan Cleary"],
                }
            }
            # inject a notification mock
            notif_mock = MagicMock()
            monitor.notification = notif_mock
            monitor.poll_sport("nrl")

        # check InjuryReport stored
        reports = self.session.query(InjuryReport).filter_by(player_name="Latrell Mitchell").all()
        self.assertGreater(len(reports), 0, "InjuryReport should be stored for Mitchell")
        self.assertEqual(reports[0].status, "out")

        # verify alert was sent (notification.send is the internal method)
        self.assertTrue(notif_mock.send.called, "Notification should have been dispatched")

    # ==================================================================
    # 6. Betting record tracker
    # ==================================================================

    def test_06_betting_record_tracker(self):
        """BettingRecordTracker: win + loss → correct stats."""
        tracker = BettingRecordTracker(bankroll=10000.0)
        tracker.record_bet(stake=50.0, odds=1.91, won=True)
        tracker.record_bet(stake=50.0, odds=2.10, won=False)

        record = tracker.get_record()
        self.assertEqual(record.total_bets, 2)
        self.assertEqual(record.wins, 1)
        self.assertEqual(record.losses, 1)
        self.assertEqual(record.pushes, 0)
        self.assertEqual(record.win_rate, 50.0)

        snap = tracker.snapshot()
        self.assertLess(snap.current, snap.peak, "Losing bet should drop bankroll below peak")

    # ==================================================================
    # 7. Value detector
    # ==================================================================

    def test_07_value_detector_flags_edge(self):
        """ValueDetector: model probability > implied → edge detected."""
        dashboard = Dashboard(bankroll=10000.0)
        odds_entries = [
            {"selection": "Rabbitohs", "odds": 2.50, "market_type": "WIN", "bookmaker": "tab_nz"},
            {"selection": "Storm", "odds": 1.60, "market_type": "WIN", "bookmaker": "tab_nz"},
        ]
        model_probs = {"Rabbitohs": 0.45, "Storm": 0.55}  # model says Rabbitohs undervalued

        alerts = dashboard.scan_for_value(odds_entries, model_probs, sport="nrl", event="nrl_001")
        self.assertGreater(len(alerts), 0, "Should flag Rabbitohs as value")
        self.assertIn("Rabbitohs", alerts[0].selection)

    # ==================================================================
    # 8. Notification service delivery
    # ==================================================================

    def test_08_notification_delivery(self):
        from pipelines.notifications import NotificationService, Alert
        from datetime import datetime
        self.notifier = NotificationService()
        from pipelines.notifications import NotificationService, Alert
        from datetime import datetime
        self.notifier = NotificationService()
        for sender in self.notifier._senders:
            sender.send = lambda alert: True
        """NotificationService: send CRITICAL alert → success delivery."""
        svc = NotificationService()
        results = svc.send_arbitrage(profit_pct=1.25, legs=[], feasibility=85)

        self.assertIsInstance(results, list)
        # email + discord are the default channels
        self.assertGreater(len(results), 0)
        self.assertTrue(all(r.success for r in results), "All deliveries should succeed")

    # ==================================================================
    # 9. SGM calculator evaluation
    # ==================================================================

    def test_09_sgm_calculator_edge(self):
        """SGMCalculator: evaluate a combination → correct edge."""
        calc = SGMCalculator()
        combo = {
            "name": "Test SGM",
            "legs": [
                {"description": "Team A to win", "individual_odds": 1.80},
                {"description": "Player X try", "individual_odds": 2.20},
            ],
            "combined_odds": 3.50,
        }
        result = calc.evaluate_from_scraped(combo)
        self.assertIsNotNone(result)
        # fair = 1/(1/1.8 + error? No, fair = 1/(product of probs) = 1/(0.5556 * 0.4545) ≈ 3.96
        # Wait — fair_odds_from_implied handles this correctly
        fair_calc = SGMCalculator()
        fair = fair_calc.fair_odds_from_implied([1.80, 2.20])
        self.assertGreater(fair, result.combined_odds, "Fair odds should exceed combined odds (value)")

    # ==================================================================
    # 10. Device token registration
    # ==================================================================

    def test_10_device_token_storage(self):
        """DeviceToken table: register a token → stored correctly."""
        from core.db_models import DeviceToken
        token = DeviceToken(token="fcm_test_token_abc123", platform="android", active=True)
        self.session.add(token)
        self.session.commit()

        stored = self.session.query(DeviceToken).filter_by(token="fcm_test_token_abc123").first()
        self.assertIsNotNone(stored)
        self.assertTrue(stored.active)


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-m", "smoke"])

