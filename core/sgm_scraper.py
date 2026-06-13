"""
core/sgm_scraper.py — Same-Game Multi (SGM) odds scraper for TAB NZ.

Extracts pre-packaged SGM combinations: legs + combined odds, plus the
individual leg odds from normal markets so we can compare fair vs. offered.

Uses Selenium (headless Chrome) because TAB NZ loads SGMs dynamically.

Integrates with ``analytics/sgm_calculator.py`` for fair-odds evaluation.
"""

from __future__ import annotations

import json
import logging
import re
import time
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


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _load_sgm_config() -> Dict[str, Any]:
    """Load SGM selectors from ``config/tab_nz_config.yaml``."""
    try:
        config_path = (
            Path(__file__).resolve().parent.parent / "config" / "tab_nz_config.yaml"
        )
        with open(config_path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        sgm = data.get("tab_nz", {}).get("sgm", {})
        return sgm
    except Exception:
        return {}


class SGMOddsScraper:
    """Scrape Same-Game Multi odds from TAB NZ.

    Parameters
    ----------
    headless: run Chrome in headless mode (default True).
    page_load_timeout_s: max wait for page content (default 20).
    """

    def __init__(
        self,
        headless: bool = True,
        page_load_timeout_s: float = 20.0,
    ):
        self._headless = headless
        self._page_timeout = page_load_timeout_s
        self._driver: Any = None

        cfg = _load_sgm_config()
        self._sgm_selector = cfg.get(
            "sgm_container_selector", "#same-game-multi, .sgm-container"
        )
        self._leg_selector = cfg.get(
            "sgm_leg_selector", ".sgm-leg, .multi-leg-item"
        )
        self._combined_odds_selector = cfg.get(
            "sgm_combined_odds_selector", ".combined-odds, .sgm-price"
        )
        self._leg_odds_selector = cfg.get(
            "sgm_leg_odds_selector", ".leg-odds, .individual-odds"
        )

    # ------------------------------------------------------------------
    # Browser lifecycle
    # ------------------------------------------------------------------

    def _get_driver(self) -> Any:
        if self._driver is not None:
            return self._driver
        if SeleniumOddsScraper is None:
            raise RuntimeError(
                "Selenium is required for SGM scraping. "
                "Install with: pip install selenium"
            )
        self._driver = SeleniumOddsScraper(headless=self._headless)
        self._driver.start_browser()
        return self._driver

    def close(self):
        """Release the browser resources."""
        if self._driver:
            try:
                self._driver.quit()
            except Exception:
                pass
            self._driver = None

    def __enter__(self):
        self._get_driver()
        return self

    def __exit__(self, *args):
        self.close()

    # ------------------------------------------------------------------
    # Main scraping method
    # ------------------------------------------------------------------

    def fetch_sgm(self, event_url: str) -> List[Dict[str, Any]]:
        """Return all SGM combinations for *event_url*.

        Each dict::

            {
                "name": "Try Scorer Double",
                "legs": [
                    {"description": "Rabbitohs to win", "individual_odds": 1.85},
                    {"description": "Latrell Mitchell anytime try", "individual_odds": 2.10},
                ],
                "combined_odds": 3.42,
                "scraped_at": "2026-06-10T12:00:00Z",
            }
        """
        driver = self._get_driver()
        combinations: List[Dict[str, Any]] = []

        try:
            driver._driver.get(event_url)
            wait = WebDriverWait(driver._driver, self._page_timeout)

            # Wait for the SGM container to appear
            containers = wait.until(
                EC.presence_of_all_elements_located(
                    (By.CSS_SELECTOR, self._sgm_selector)
                )
            )

            for container in containers:
                combo = self._extract_combination(container)
                if combo:
                    combinations.append(combo)

            logger.info(
                "SGM scraper: extracted %d combinations from %s",
                len(combinations),
                event_url,
            )

        except TimeoutException:
            logger.warning(
                "SGM container not found on %s — market may not be posted yet",
                event_url,
            )
        except Exception:
            logger.exception("SGM scrape failed for %s", event_url)

        return combinations

    # ------------------------------------------------------------------
    # Extraction
    # ------------------------------------------------------------------

    def _extract_combination(self, container: Any) -> Optional[Dict[str, Any]]:
        """Parse one SGM combination container into a structured dict."""
        # Combination name
        name_el = container.find_element(
            By.CSS_SELECTOR,
            ".sgm-name, .multi-name, h3, .title, [data-sgm-name]",
        )
        name = name_el.text.strip() if name_el else "Unknown SGM"

        # Leg items
        leg_elements = container.find_elements(
            By.CSS_SELECTOR, self._leg_selector
        )
        legs: List[Dict[str, Any]] = []
        for leg_el in leg_elements:
            desc = leg_el.text.strip()

            # Individual odds per leg (may be nested)
            ind_odds = 0.0
            try:
                odds_el = leg_el.find_element(
                    By.CSS_SELECTOR, self._leg_odds_selector
                )
                ind_odds = self._parse_odds(odds_el.text)
            except (NoSuchElementException, Exception):
                pass

            if desc:
                legs.append(
                    {
                        "description": desc,
                        "individual_odds": ind_odds,
                    }
                )

        if not legs:
            return None

        # Combined odds for the multi
        combined_el = container.find_element(
            By.CSS_SELECTOR, self._combined_odds_selector
        )
        combined_odds = self._parse_odds(combined_el.text if combined_el else "0")

        return {
            "name": name,
            "legs": legs,
            "combined_odds": combined_odds,
            "scraped_at": _utc_now().isoformat(),
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_odds(raw: str) -> float:
        """Clean an odds string like ``"$4.50"`` or ``"4.50"`` → float."""
        cleaned = re.sub(r"[^\d.]", "", raw or "")
        try:
            return float(cleaned)
        except ValueError:
            return 0.0


# ===================================================================
# Convenience function
# ===================================================================


def scrape_sgm(event_url: str) -> List[Dict[str, Any]]:
    """Fetch SGM combinations for one event and auto-close the browser.

    Usage::

        from core.sgm_scraper import scrape_sgm
        combos = scrape_sgm("https://tab.co.nz/sports/nrl/match/12345")
        for c in combos:
            print(c["name"], c["combined_odds"])
    """
    scraper = SGMOddsScraper()
    try:
        return scraper.fetch_sgm(event_url)
    finally:
        scraper.close()
