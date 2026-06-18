from __future__ import annotations
from selenium.webdriver.support.ui import WebDriverWait
"""
core/tab_nz_scraper.py — TAB NZ odds scraper for NRL & AFL margin / prop markets.

Uses Selenium (headless Chrome) because TAB NZ loads odds dynamically via
JavaScript.  Extracts:
- NRL: 5‑point winning margin, Powerplay (team to win + margin band).
- AFL: 10‑point winning margin, First Goal Kicker.

Each method returns a list of normalised odds dicts compatible with
``BaseCollector.store_odds`` and ``OddsScraperBridge.normalise``.
"""


import logging, re, time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# Deferred import — only needed when actually scraping
try:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.common.exceptions import TimeoutException, NoSuchElementException
    from core.advanced_odds_scraper import SeleniumOddsScraper
except ImportError:
    SeleniumOddsScraper = None  # type: ignore


# ===================================================================
# Config
# ===================================================================

@dataclass
class TABNZConfig:
    """Scraping selectors and URLs for TAB NZ."""
    base_url: str = "https://www.tab.co.nz/sports"
    nrl_margin_selector: str = ".margin-betting .outcome"
    afl_margin_selector: str = ".margin-betting .outcome"
    nrl_powerplay_selector: str = ".powerplay-market .selection"
    afl_first_goalkicker_selector: str = ".first-goal-kicker .runner"
    login_required: bool = False
    page_load_timeout_s: float = 20.0

    @classmethod
    def from_yaml(cls, path: Optional[str] = None) -> "TABNZConfig":
        if path is None:
            path = str(Path(__file__).resolve().parent.parent / "config" / "tab_nz_config.yaml")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            cfg = data.get("tab_nz", {})
            return cls(**{k: v for k, v in cfg.items() if k in cls.__dataclass_fields__})
        except FileNotFoundError:
            logger.warning("TAB NZ config not found: %s — using defaults", path)
            return cls()


# ===================================================================
# TAB NZ scraper
# ===================================================================

class TABNZScraper:
    """Scrape NRL & AFL margin and prop markets from TAB NZ.

    Uses ``SeleniumOddsScraper`` for JavaScript‑rendered content.

    Parameters
    ----------
    config: ``TABNZConfig`` (auto‑loaded from ``tab_nz_config.yaml``).
    headless: run Chrome in headless mode (default True).
    team_map: optional dict ``{tab_name: canonical_name}`` for normalisation.
    """

    def __init__(
        self,
        config: Optional[TABNZConfig] = None,
        headless: bool = True,
        team_map: Optional[Dict[str, str]] = None,
    ):
        self.cfg = config or TABNZConfig.from_yaml()
        self._team_map = team_map or {}
        self._headless = headless
        self._driver: Any = None

    # ------------------------------------------------------------------
    # browser lifecycle
    # ------------------------------------------------------------------

    def _get_driver(self) -> Any:
        if self._driver is not None:
            return self._driver
        if SeleniumOddsScraper is None:
            raise RuntimeError("Selenium is required for TAB NZ scraping")
        self._driver = SeleniumOddsScraper(headless=self._headless)
        self._driver.start_browser()
        return self._driver

    def close(self):
        if self._driver:
            self._driver.quit()
            self._driver = None

    # ------------------------------------------------------------------
    # NRL — 5‑point winning margin
    # ------------------------------------------------------------------

    def fetch_nrl_margins(self, event_url: str) -> List[Dict[str, Any]]:
        """Extract the 5‑point winning margin market for NRL.

        Returns list of::

            {
                "market_type": "WINNING_MARGIN",
                "selection": "Rabbitohs 1-5",
                "odds": 4.50,
                "team": "Rabbitohs",
                "band": "1-5",
            }
        """
        driver = self._get_driver()
        odds: List[Dict[str, Any]] = []

        try:
            driver._driver.get(event_url)
            wait = WebDriverWait(driver._driver, self.cfg.page_load_timeout_s)
            elements = wait.until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, self.cfg.nrl_margin_selector)
                )
            )

            for el in elements:
                text = el.text.strip()
                price_el = el.find_element(By.CSS_SELECTOR, ".price, .odds, [data-odds]")
                price = self._parse_odds(price_el.text if price_el else el.get_attribute("data-odds") or "0")

                # Parse "Rabbitohs 1-5" → team + band
                team, band = self._parse_margin_text(text)
                selection = f"{team} {band}"

                odds.append({
                    "market_type": "WINNING_MARGIN",
                    "market_name": "5 Point Winning Margin (TAB NZ)",
                    "selection": selection,
                    "team": team,
                    "band": band,
                    "odds": price,
                    "bookmaker": "tab_nz",
                    "timestamp": _utc_now().isoformat(),
                })

            logger.info("TAB NZ NRL margins: %d selections", len(odds))

        except TimeoutException:
            logger.warning("TAB NZ NRL margins not available yet for %s", event_url)
        except Exception:
            logger.exception("TAB NZ NRL margin scrape failed for %s", event_url)

        return odds

    # ------------------------------------------------------------------
    # AFL — 10‑point winning margin
    # ------------------------------------------------------------------

    def fetch_afl_margins(self, event_url: str) -> List[Dict[str, Any]]:
        """Extract the 10‑point winning margin market for AFL."""
        driver = self._get_driver()
        odds: List[Dict[str, Any]] = []

        try:
            driver._driver.get(event_url)
            wait = WebDriverWait(driver._driver, self.cfg.page_load_timeout_s)
            elements = wait.until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, self.cfg.afl_margin_selector)
                )
            )

            for el in elements:
                text = el.text.strip()
                price_el = el.find_element(By.CSS_SELECTOR, ".price, .odds, [data-odds]")
                price = self._parse_odds(price_el.text if price_el else el.get_attribute("data-odds") or "0")
                team, band = self._parse_margin_text(text)
                selection = f"{team} {band}"

                odds.append({
                    "market_type": "WINNING_MARGIN",
                    "market_name": "10 Point Winning Margin (TAB NZ)",
                    "selection": selection,
                    "team": team,
                    "band": band,
                    "odds": price,
                    "bookmaker": "tab_nz",
                    "timestamp": _utc_now().isoformat(),
                })

            logger.info("TAB NZ AFL margins: %d selections", len(odds))

        except TimeoutException:
            logger.warning("TAB NZ AFL margins not available yet for %s", event_url)
        except Exception:
            logger.exception("TAB NZ AFL margin scrape failed for %s", event_url)

        return odds

    # ------------------------------------------------------------------
    # NRL — Powerplay
    # ------------------------------------------------------------------

    def fetch_nrl_powerplay(self, event_url: str) -> List[Dict[str, Any]]:
        """Extract the Powerplay market: team to win + margin band (1-12 or 13+)."""
        driver = self._get_driver()
        odds: List[Dict[str, Any]] = []

        try:
            driver._driver.get(event_url)
            wait = WebDriverWait(driver._driver, self.cfg.page_load_timeout_s)
            elements = wait.until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, self.cfg.nrl_powerplay_selector)
                )
            )

            for el in elements:
                text = el.text.strip()
                price_el = el.find_element(By.CSS_SELECTOR, ".price, .odds, [data-odds]")
                price = self._parse_odds(price_el.text if price_el else el.get_attribute("data-odds") or "0")

                # Powerplay text is usually "Team Name 1-12" or "Team Name 13+"
                team, band = self._parse_margin_text(text)
                selection = f"{team} {band}"

                odds.append({
                    "market_type": "POWERPLAY",
                    "market_name": "Powerplay (TAB NZ)",
                    "selection": selection,
                    "team": team,
                    "band": band,
                    "odds": price,
                    "bookmaker": "tab_nz",
                    "timestamp": _utc_now().isoformat(),
                })

            logger.info("TAB NZ NRL Powerplay: %d selections", len(odds))

        except TimeoutException:
            logger.warning("TAB NZ Powerplay not available yet for %s", event_url)
        except Exception:
            logger.exception("TAB NZ Powerplay scrape failed for %s", event_url)

        return odds

    # ------------------------------------------------------------------
    # AFL — First Goal Kicker
    # ------------------------------------------------------------------

    def fetch_afl_first_goal_kicker(self, event_url: str) -> List[Dict[str, Any]]:
        """Extract the First Goal Kicker market: list of players with odds."""
        driver = self._get_driver()
        odds: List[Dict[str, Any]] = []

        try:
            driver._driver.get(event_url)
            wait = WebDriverWait(driver._driver, self.cfg.page_load_timeout_s)
            elements = wait.until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, self.cfg.afl_first_goalkicker_selector)
                )
            )

            for el in elements:
                player_name = el.find_element(By.CSS_SELECTOR, ".runner-name, .player-name, [data-player-name]").text.strip()
                price_el = el.find_element(By.CSS_SELECTOR, ".price, .odds, [data-odds]")
                price = self._parse_odds(price_el.text if price_el else el.get_attribute("data-odds") or "0")

                if not player_name:
                    continue

                odds.append({
                    "market_type": "FIRST_GOAL_KICKER",
                    "market_name": "First Goal Kicker (TAB NZ)",
                    "selection": player_name,
                    "team": "",  # unknown — could look up from roster
                    "band": "",
                    "odds": price,
                    "bookmaker": "tab_nz",
                    "timestamp": _utc_now().isoformat(),
                })

            logger.info("TAB NZ AFL First Goal Kicker: %d players", len(odds))

        except TimeoutException:
            logger.warning("TAB NZ First Goal Kicker not available yet for %s", event_url)
        except Exception:
            logger.exception("TAB NZ First Goal Kicker scrape failed for %s", event_url)

        return odds

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_margin_text(text: str) -> tuple:
        """Split "Rabbitohs 1-5" → ("Rabbitohs", "1-5").

        Handles common variations: "1-5", "6-10", "1-12", "13+", "13 Plus".
        """
        # try explicit band pattern first
        m = re.search(r"(\d+[-–]\d+|\d+\+|\d+\s*Plus)", text, re.IGNORECASE)
        if m:
            band = m.group(1).replace("–", "-").replace(" Plus", "+").replace(" plus", "+")
            team = text[:m.start()].strip()
            return team, band

        # fallback: split on last digit group
        parts = text.rsplit(" ", 1)
        if len(parts) == 2 and re.match(r"[\d+\-]+", parts[1]):
            return parts[0], parts[1]
        return text, ""

    @staticmethod
    def _parse_odds(raw) -> float:
        """Parse "$4.50" or "4.50" → 4.50."""
        raw = str(raw) if not isinstance(raw, str) else raw
        cleaned = re.sub(r"[^\d.]", "", raw)
        try:
            return float(cleaned)
        except ValueError:
            return 0.0

    def _normalize_team(self, tab_name: str) -> str:
        """Map TAB NZ team name to canonical internal name."""
        key = tab_name.lower().replace(" ", "_")
        return self._team_map.get(key, tab_name)


# ===================================================================
# Convenience: fetch all TAB NZ markets for one event
# ===================================================================

def fetch_tab_nz_markets(
    scraper: Optional[TABNZScraper] = None,
    event_url: str = "",
    sport: str = "",
) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch all applicable TAB NZ markets for a sport."""
    if scraper is None:
        scraper = TABNZScraper()

    result: Dict[str, List[Dict[str, Any]]] = {}
    try:
        if sport == "nrl":
            result["margins"] = scraper.fetch_nrl_margins(event_url)
            result["powerplay"] = scraper.fetch_nrl_powerplay(event_url)
        elif sport == "afl":
            result["margins"] = scraper.fetch_afl_margins(event_url)
            result["first_goal_kicker"] = scraper.fetch_afl_first_goal_kicker(event_url)
    finally:
        scraper.close()

    return result

def fetch_last_n_results(self, sport_code, url, n=10):
    """Scrape the last N completed results for a sport from a given URL."""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    import re, time

    self.start_browser()
    self.driver.get(url)
    time.sleep(2)

    results = []
    rows = self.driver.find_elements(By.CSS_SELECTOR, '[data-testid="match-row"], .event-row, .match-row')
    for row in rows[:n]:
        try:
            name = row.find_element(By.CSS_SELECTOR, '.event-name, .match-name').text
            date_str = row.find_element(By.CSS_SELECTOR, '.event-date, .match-date').get_attribute('data-date') or ''
            score_home = row.find_element(By.CSS_SELECTOR, '.score-home').text.strip()
            score_away = row.find_element(By.CSS_SELECTOR, '.score-away').text.strip()
            eid = re.sub(r'[^a-zA-Z0-9_-]', '_', name).lower()[:50]
            start = datetime.fromisoformat(date_str) if date_str else datetime.now(timezone.utc)
            results.append({
                'event_id': eid,
                'name': name,
                'start_time': start,
                'score_home': int(score_home) if score_home.isdigit() else 0,
                'score_away': int(score_away) if score_away.isdigit() else 0,
                'winner_id': None,  # can be derived if needed
                'venue': ''
            })
        except Exception as e:
            print(f'Error parsing row: {e}')
            continue
    self.close()
    return results

def fetch_last_n_results(self, sport_code, url, n=10):
    """Scrape the last N completed results for a sport from a given URL."""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    import re, time

    self.start_browser()
    self.driver.get(url)
    time.sleep(2)

    results = []
    rows = self.driver.find_elements(By.CSS_SELECTOR, '[data-testid="match-row"], .event-row, .match-row')
    for row in rows[:n]:
        try:
            name = row.find_element(By.CSS_SELECTOR, '.event-name, .match-name').text
            date_str = row.find_element(By.CSS_SELECTOR, '.event-date, .match-date').get_attribute('data-date') or ''
            score_home = row.find_element(By.CSS_SELECTOR, '.score-home').text.strip()
            score_away = row.find_element(By.CSS_SELECTOR, '.score-away').text.strip()
            eid = re.sub(r'[^a-zA-Z0-9_-]', '_', name).lower()[:50]
            start = datetime.fromisoformat(date_str) if date_str else datetime.now(timezone.utc)
            results.append({
                'event_id': eid,
                'name': name,
                'start_time': start,
                'score_home': int(score_home) if score_home.isdigit() else 0,
                'score_away': int(score_away) if score_away.isdigit() else 0,
                'winner_id': None,  # can be derived if needed
                'venue': ''
            })
        except Exception as e:
            print(f'Error parsing row: {e}')
            continue
    self.close()
    return results
