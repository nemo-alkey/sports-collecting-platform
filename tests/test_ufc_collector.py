"""
tests/test_ufc_collector.py — Unit tests for the UFC collector.

Mocks API responses to verify parsing, normalisation, storage, and
configuration loading.  Follows the same pattern as test_nrl_collector.py.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports.ufc.collector import UFCCollector, UFC_SPORT_CODE
from sports.ufc.models import UFCFighter, UFCEvent, UFCBout, UFCOddsEntry, UFCFight
from sports.ufc.scraper import UFCScheduleScraper, _safe_slug, _event_id, _country_code

# ---------------------------------------------------------------------------
# Mock data
# ---------------------------------------------------------------------------

MOCK_UFC_SCHEDULE = {
    "events": [
        {
            "event_id": "ufc_303",
            "name": "UFC 303: McGregor vs Chandler",
            "date": "2026-06-29T22:00:00Z",
            "venue": "T-Mobile Arena",
            "status": "upcoming",
            "fights": [
                {
                    "fighter_a": "Conor McGregor",
                    "fighter_b": "Michael Chandler",
                    "weight_class": "Lightweight",
                },
            ],
        },
        {
            "event_id": "ufc_302",
            "name": "UFC 302: Makhachev vs Poirier",
            "date": "2026-06-01T22:00:00Z",
            "venue": "Prudential Center",
            "status": "finished",
            "fights": [
                {
                    "fighter_a": "Islam Makhachev",
                    "fighter_b": "Dustin Poirier",
                    "weight_class": "Lightweight",
                },
            ],
        },
    ]
}

MOCK_UFC_ODDS_DATA = {
    "bouts": [
        {
            "bout_id": "ufc_303_bout_1",
            "fighter_a": "Conor McGregor",
            "fighter_b": "Michael Chandler",
            "win_odds": {"fighter_a": 1.80, "fighter_b": 2.05},
            "method_of_victory": {
                "KO/TKO": 2.50,
                "Submission": 4.00,
                "Decision": 3.50,
            },
            "total_rounds": {"line": 2.5, "over": 1.91, "under": 1.91},
            "fight_goes_distance": {"yes": 2.50, "no": 1.50},
        },
    ]
}

MOCK_UFC_RESULT = {
    "event_id": "ufc_302",
    "status": "finished",
    "winner": "Islam Makhachev",
    "method": "Submission",
    "round": 5,
    "time": "4:25",
}

MOCK_UFC_DETAIL = {
    "event_id": "ufc_302",
    "method": "Submission",
    "round": 5,
    "time": "4:25",
    "significant_strikes": {"fighter_a": 67, "fighter_b": 41},
    "takedowns": {"fighter_a": 4, "fighter_b": 1},
}

# ===================================================================
# Models
# ===================================================================


class TestUFCModels(unittest.TestCase):
    def test_fighter_creation(self):
        f = UFCFighter(
            fighter_id="1", name="Israel Adesanya", nickname="The Last Stylebender",
            weight_class="Middleweight", record="24-3-0", stance="Orthodox",
        )
        self.assertEqual(f.name, "Israel Adesanya")
        self.assertEqual(f.weight_class, "Middleweight")

    def test_event_creation(self):
        e = UFCEvent(
            event_id="ufc_300", name="UFC 300", date="2026-07-04",
            venue="T-Mobile Arena", location="Las Vegas, NV", is_ppv=True,
        )
        self.assertEqual(e.name, "UFC 300")
        self.assertTrue(e.is_ppv)
        self.assertIsInstance(e.bouts, list)

    def test_bout_creation(self):
        a = UFCFighter("1", "Fighter A", weight_class="Lightweight")
        b = UFCFighter("2", "Fighter B", weight_class="Lightweight")
        bout = UFCBout(
            bout_id="b1", event_id="e1", fighter_a=a, fighter_b=b,
            weight_class="Lightweight", is_main_event=True,
        )
        self.assertFalse(bout.is_title_fight)
        self.assertIsNone(bout.winner)

    def test_odds_entry(self):
        entry = UFCOddsEntry(
            event_id="e1", bout_id="b1", fighter_name="Fighter A",
            market_type="WIN", selection="Fighter A", odds=1.85,
            bookmaker="tab_nz", timestamp="2026-07-04T00:00:00Z",
        )
        self.assertEqual(entry.market_type, "WIN")
        self.assertAlmostEqual(entry.odds, 1.85)

    def test_ufc_fight_creation(self):
        fight = UFCFight(
            event_id="ufc_303", fighter1="McGregor", fighter2="Chandler",
            weight_class="Lightweight", odds_win_1=1.80, odds_win_2=2.05,
            total_rounds=2.5,
        )
        self.assertEqual(fight.fighter1, "McGregor")
        self.assertAlmostEqual(fight.odds_win_1, 1.80)
        self.assertIsNone(fight.result)


# ===================================================================
# Scraper helpers
# ===================================================================


class TestUFCSlugHelpers(unittest.TestCase):
    def test_safe_slug(self):
        self.assertEqual(_safe_slug("UFC 300: Pereira vs Adesanya"), "ufc_300_pereira_vs_adesanya")

    def test_event_id(self):
        eid = _event_id("UFC 300", "2026-07-04T22:00:00Z")
        self.assertTrue(eid.startswith("ufc_ufc_300_"))
        self.assertIn("20260704", eid)

    def test_country_code_us(self):
        self.assertEqual(_country_code("Las Vegas, NV"), "US")

    def test_country_code_uk(self):
        self.assertEqual(_country_code("London, UK"), "GB")

    def test_country_code_au(self):
        self.assertEqual(_country_code("Sydney, AU"), "AU")

    def test_country_code_ae(self):
        self.assertEqual(_country_code("Abu Dhabi"), "AE")


# ===================================================================
# Scraper
# ===================================================================


class TestUFCScheduleScraper(unittest.TestCase):
    def setUp(self):
        self.scraper = UFCScheduleScraper()

    @patch.object(UFCScheduleScraper, "fetch_page")
    def test_fetch_schedule_returns_events(self, mock_fetch):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup("<div class='event-group'><h2>UFC 300</h2></div>", "html.parser")
        mock_fetch.return_value = soup
        events = self.scraper.fetch_schedule("", "")
        self.assertIsInstance(events, list)

    @patch.object(UFCScheduleScraper, "fetch_page")
    def test_fetch_schedule_empty_page(self, mock_fetch):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup("<div>No events</div>", "html.parser")
        mock_fetch.return_value = soup
        events = self.scraper.fetch_schedule("", "")
        self.assertIsInstance(events, list)

    def test_fetch_event_details(self):
        detail = self.scraper.fetch_event_details("ufc_300")
        self.assertEqual(detail["external_id"], "ufc_300")


# ===================================================================
# Collector — Config
# ===================================================================


class TestUFCConfig(unittest.TestCase):
    def setUp(self):
        self.c = UFCCollector(session=None)

    def test_ufc_sport_code(self):
        self.assertEqual(UFC_SPORT_CODE, "ufc")

    def test_config_loads_weight_classes(self):
        self.assertIn("Heavyweight", self.c._weight_classes)
        self.assertIn("Flyweight", self.c._weight_classes)
        self.assertIn("Women's Strawweight", self.c._weight_classes)

    def test_config_loads_method_categories(self):
        self.assertIn("KO/TKO", self.c._method_categories)
        self.assertIn("Submission", self.c._method_categories)
        self.assertIn("Decision", self.c._method_categories)

    def test_config_loads_market_types(self):
        self.assertIn("WIN", self.c._market_types)
        self.assertIn("METHOD_OF_VICTORY", self.c._market_types)


# ===================================================================
# Collector — Schedule parsing
# ===================================================================


class TestUFCScheduleParsing(unittest.TestCase):
    def setUp(self):
        self.c = UFCCollector(session=None)

    def test_parse_count(self):
        events = self.c._parse_schedule(MOCK_UFC_SCHEDULE, "2026")
        self.assertEqual(len(events), 2)

    def test_parse_structure(self):
        events = self.c._parse_schedule(MOCK_UFC_SCHEDULE, "2026")
        evt = events[0]
        self.assertEqual(evt["external_id"], "ufc_303")
        self.assertEqual(evt["name"], "UFC 303: McGregor vs Chandler")
        self.assertEqual(evt["venue"], "T-Mobile Arena")
        self.assertEqual(evt["status"], "upcoming")

    def test_parse_fights_list(self):
        events = self.c._parse_schedule(MOCK_UFC_SCHEDULE, "2026")
        fights = events[0]["fights"]
        self.assertEqual(len(fights), 1)
        self.assertEqual(fights[0]["fighter1"], "Conor McGregor")
        self.assertEqual(fights[0]["fighter2"], "Michael Chandler")
        self.assertEqual(fights[0]["weight_class"], "Lightweight")

    def test_parse_finished_status(self):
        events = self.c._parse_schedule(MOCK_UFC_SCHEDULE, "2026")
        self.assertEqual(events[1]["status"], "finished")

    def test_parse_date(self):
        events = self.c._parse_schedule(MOCK_UFC_SCHEDULE, "2026")
        self.assertEqual(events[0]["date"], "2026-06-29T22:00:00Z")

    def test_parse_empty_returns_fallback(self):
        events = self.c._parse_schedule({}, "2026")
        self.assertGreaterEqual(len(events), 2)
        self.assertIn("fights", events[0])


# ===================================================================
# Collector — Odds parsing
# ===================================================================


class TestUFCOddsParsing(unittest.TestCase):
    def setUp(self):
        self.c = UFCCollector(session=None)

    def test_parse_win_odds(self):
        markets = self.c._parse_fight_odds(MOCK_UFC_ODDS_DATA, "ufc_303")
        win_markets = [m for m in markets if m["market_type"] == "WIN"]
        self.assertEqual(len(win_markets), 1)
        self.assertEqual(len(win_markets[0]["selections"]), 2)
        self.assertAlmostEqual(win_markets[0]["selections"][0]["odds"], 1.80)

    def test_parse_method_of_victory(self):
        markets = self.c._parse_fight_odds(MOCK_UFC_ODDS_DATA, "ufc_303")
        mov = [m for m in markets if m["market_type"] == "METHOD_OF_VICTORY"]
        self.assertEqual(len(mov), 1)
        self.assertGreaterEqual(len(mov[0]["selections"]), 3)

    def test_parse_total_rounds(self):
        markets = self.c._parse_fight_odds(MOCK_UFC_ODDS_DATA, "ufc_303")
        tot = [m for m in markets if m["market_type"] == "TOTAL_ROUNDS"]
        self.assertEqual(len(tot), 1)
        self.assertEqual(len(tot[0]["selections"]), 2)

    def test_parse_fight_goes_distance(self):
        markets = self.c._parse_fight_odds(MOCK_UFC_ODDS_DATA, "ufc_303")
        fgd = [m for m in markets if m["market_type"] == "FIGHT_TO_GO_DISTANCE"]
        self.assertEqual(len(fgd), 1)
        self.assertEqual(len(fgd[0]["selections"]), 2)

    def test_parse_odds_empty_data(self):
        markets = self.c._parse_fight_odds({}, "ufc_303")
        self.assertEqual(markets, [])


# ===================================================================
# Collector — Result parsing
# ===================================================================


class TestUFCResultParsing(unittest.TestCase):
    def setUp(self):
        self.c = UFCCollector(session=None)

    def test_result_winner(self):
        result = self.c._parse_result(MOCK_UFC_RESULT, "ufc_302")
        self.assertIsNotNone(result)
        self.assertEqual(result["winner"], "Islam Makhachev")
        self.assertEqual(result["method"], "Submission")
        self.assertEqual(result["round"], 5)
        self.assertEqual(result["time"], "4:25")

    def test_result_none_for_scheduled(self):
        scheduled = dict(MOCK_UFC_RESULT)
        scheduled["status"] = "scheduled"
        self.assertIsNone(self.c._parse_result(scheduled, "ufc_302"))

    def test_result_none_for_upcoming(self):
        upcoming = dict(MOCK_UFC_RESULT)
        upcoming["status"] = "upcoming"
        self.assertIsNone(self.c._parse_result(upcoming, "ufc_302"))

    def test_result_missing_fields(self):
        result = self.c._parse_result({"status": "finished"}, "ufc_001")
        self.assertIsNotNone(result)
        self.assertEqual(result["winner"], "")


# ===================================================================
# Collector — Match detail parsing
# ===================================================================


class TestUFCMatchDetailParsing(unittest.TestCase):
    def setUp(self):
        self.c = UFCCollector(session=None)

    def test_method_detail(self):
        detail = self.c._parse_match_detail(MOCK_UFC_DETAIL, "ufc_302")
        self.assertEqual(detail["method"], "Submission")
        self.assertEqual(detail["round"], 5)

    def test_strikes_detail(self):
        detail = self.c._parse_match_detail(MOCK_UFC_DETAIL, "ufc_302")
        self.assertEqual(detail["significant_strikes"]["fighter_a"], 67)
        self.assertEqual(detail["significant_strikes"]["fighter_b"], 41)

    def test_takedowns_detail(self):
        detail = self.c._parse_match_detail(MOCK_UFC_DETAIL, "ufc_302")
        self.assertEqual(detail["takedowns"]["fighter_a"], 4)
        self.assertEqual(detail["takedowns"]["fighter_b"], 1)


# ===================================================================
# Collector — Storage
# ===================================================================


class TestUFCStorage(unittest.TestCase):
    def setUp(self):
        self.c = UFCCollector(session=None)

    def test_store_event_skips_without_session(self):
        evt = {
            "external_id": "ufc_001", "name": "UFC 300",
            "start_time": "2026-07-04T22:00:00Z",
            "status": "scheduled", "venue": "T-Mobile Arena", "country_code": "US",
        }
        self.c.store_event(evt)  # should not raise

    def test_store_odds_skips_without_session(self):
        self.c.store_odds([])  # should not raise

    def test_store_result_skips_without_session(self):
        self.c.store_result({})  # should not raise

    def test_store_event_with_session_commits(self):
        mock_session = MagicMock()
        c2 = UFCCollector(session=mock_session)
        c2.store_event({"external_id": "ufc_001", "name": "UFC 300"})
        mock_session.commit.assert_called()


# ===================================================================
# Collector — HTTP integration
# ===================================================================


class TestUFCIntegration(unittest.TestCase):
    def setUp(self):
        self.c = UFCCollector(session=None)

    def test_odds_disabled_returns_empty(self):
        odds = self.c.fetch_odds("ufc_001")
        self.assertEqual(odds, [])

    @patch.object(UFCCollector, "fetch_schedule", return_value=[])
    def test_collect_season_skips_no_session(self, mock_fetch):
        events = self.c.collect_season()
        self.assertEqual(events, [])

    def test_fetch_event_details_stub(self):
        detail = self.c.fetch_event_details("ufc_303")
        self.assertEqual(detail["external_id"], "ufc_303")
        self.assertIn("fights", detail)


if __name__ == "__main__":
    unittest.main()
