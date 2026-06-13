from __future__ import annotations
"""
tests/test_tab_nz_scraper.py — Unit tests for TAB NZ margin & prop market scraping.
"""

import json, sys, unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.tab_nz_scraper import TABNZScraper, TABNZConfig


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------

def _mock_price_element(price_text):
    el = MagicMock()
    el.text = price_text
    el.get_attribute.return_value = price_text
    return el


def _mock_margin_elements():
    el1 = MagicMock()
    el1.text = "Rabbitohs 1-5"
    el1.find_element.return_value = _mock_price_element("4.50")

    el2 = MagicMock()
    el2.text = "Storm 6-10"
    el2.find_element.return_value = _mock_price_element("6.25")

    return [el1, el2]


def _mock_powerplay_elements():
    el = MagicMock()
    el.text = "Rabbitohs 1-12"
    el.find_element.return_value = _mock_price_element("3.80")
    return [el]


def _mock_goalkicker_elements():
    el = MagicMock()
    # find_element receives (by, selector) — two positional args
    def _gk_find(by, selector, **kw):
        if "runner-name" in selector:
            return _mock_player_name()
        return _mock_price_element("15.00")
    el.find_element.side_effect = _gk_find
    return [el]


def _mock_player_name():
    m = MagicMock()
    m.text = "Tom Hawkins"
    return m


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestTABNZConfig(unittest.TestCase):
    def test_default_config(self):
        cfg = TABNZConfig()
        self.assertIn("margin-betting", cfg.nrl_margin_selector)
        self.assertFalse(cfg.login_required)


class TestMarginParsing(unittest.TestCase):
    def setUp(self):
        self.scraper = TABNZScraper(headless=True)

    def test_parse_standard_band(self):
        team, band = self.scraper._parse_margin_text("Rabbitohs 1-5")
        self.assertEqual(team, "Rabbitohs")
        self.assertEqual(band, "1-5")

    def test_parse_plus_band(self):
        team, band = self.scraper._parse_margin_text("Storm 13+")
        self.assertEqual(team, "Storm")
        self.assertEqual(band, "13+")

    def test_parse_em_dash(self):
        team, band = self.scraper._parse_margin_text("Broncos 6-10")
        self.assertEqual(band, "6-10")

    def test_parse_odds_clean(self):
        self.assertEqual(self.scraper._parse_odds("$4.50"), 4.50)
        self.assertEqual(self.scraper._parse_odds("4.50"), 4.50)


class TestNRLMarginScraping(unittest.TestCase):
    def setUp(self):
        self.scraper = TABNZScraper(headless=True)
        self.mock_parse = patch.object(TABNZScraper, '_parse_odds', wraps=TABNZScraper._parse_odds)
        self.mock_parse.start()

    def tearDown(self):
        self.mock_parse.stop()

    @patch("core.tab_nz_scraper.SeleniumOddsScraper")
    def test_fetch_nrl_margins(self, mock_selenium):
        mock_driver = MagicMock()
        mock_selenium.return_value = mock_driver
        mock_driver._driver = MagicMock()

        with patch("core.tab_nz_scraper.WebDriverWait") as mock_wait:
            mock_wait.return_value.until.return_value = _mock_margin_elements()
            odds = self.scraper.fetch_nrl_margins("https://tab.co.nz/nrl/123")

        self.assertEqual(len(odds), 2)
        self.assertEqual(odds[0]["market_type"], "WINNING_MARGIN")
        self.assertEqual(odds[0]["team"], "Rabbitohs")
        self.assertEqual(odds[0]["band"], "1-5")
        self.assertEqual(odds[0]["odds"], 4.50)

    @patch("core.tab_nz_scraper.SeleniumOddsScraper")
    def test_fetch_nrl_powerplay(self, mock_selenium):
        mock_driver = MagicMock()
        mock_selenium.return_value = mock_driver
        mock_driver._driver = MagicMock()

        with patch("core.tab_nz_scraper.WebDriverWait") as mock_wait:
            mock_wait.return_value.until.return_value = _mock_powerplay_elements()
            odds = self.scraper.fetch_nrl_powerplay("https://tab.co.nz/nrl/123")

        self.assertEqual(len(odds), 1)
        self.assertEqual(odds[0]["market_type"], "POWERPLAY")
        self.assertEqual(odds[0]["selection"], "Rabbitohs 1-12")


class TestAFLMarkets(unittest.TestCase):
    def setUp(self):
        self.scraper = TABNZScraper(headless=True)
        self.mock_parse = patch.object(TABNZScraper, '_parse_odds', wraps=TABNZScraper._parse_odds)
        self.mock_parse.start()

    def tearDown(self):
        self.mock_parse.stop()

    @patch("core.tab_nz_scraper.SeleniumOddsScraper")
    def test_fetch_afl_margins(self, mock_selenium):
        mock_driver = MagicMock()
        mock_selenium.return_value = mock_driver
        mock_driver._driver = MagicMock()

        with patch("core.tab_nz_scraper.WebDriverWait") as mock_wait:
            mock_wait.return_value.until.return_value = _mock_margin_elements()
            odds = self.scraper.fetch_afl_margins("https://tab.co.nz/afl/456")

        self.assertEqual(len(odds), 2)
        self.assertEqual(odds[0]["market_type"], "WINNING_MARGIN")

    @patch("core.tab_nz_scraper.SeleniumOddsScraper")
    def test_fetch_first_goal_kicker(self, mock_selenium):
        mock_driver = MagicMock()
        mock_selenium.return_value = mock_driver
        mock_driver._driver = MagicMock()

        with patch("core.tab_nz_scraper.WebDriverWait") as mock_wait:
            mock_wait.return_value.until.return_value = _mock_goalkicker_elements()
            odds = self.scraper.fetch_afl_first_goal_kicker("https://tab.co.nz/afl/456")

        self.assertEqual(len(odds), 1)
        self.assertEqual(odds[0]["market_type"], "FIRST_GOAL_KICKER")
        self.assertEqual(odds[0]["selection"], "Tom Hawkins")
        self.assertEqual(odds[0]["odds"], 15.0)


if __name__ == "__main__":
    unittest.main()