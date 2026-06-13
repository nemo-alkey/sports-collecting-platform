"""
core/advanced_odds_scraper.py — Advanced odds scraper for static & JavaScript-rendered pages.

Handles:
- Static HTML via BeautifulSoup (fast path).
- JavaScript-rendered bookmaker pages via Selenium (Chrome headless).
- Integration with the platform's OddsProvider via the ``OddsScraperBridge``.
- Anti-detection measures (navigator.webdriver override, automation flags stripped).
- Multi-bookmaker parallel scraping via ThreadPoolExecutor.
- Dynamic content waiting (WebDriverWait + expected conditions).
- Normalised output compatible with the existing odds pipeline.

Integrates with: ``core/odds_provider.py``, ``core/base_collector.py``.
"""

from __future__ import annotations

import json, logging, random, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# Conditionally import Selenium (optional dependency)
# ===================================================================

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.common.exceptions import TimeoutException, NoSuchElementException, WebDriverException
    _SELENIUM_AVAILABLE = True
except ImportError:
    _SELENIUM_AVAILABLE = False
    # stub types for type-checking
    By = type("By", (), {"CSS_SELECTOR": "css selector", "XPATH": "xpath"})  # type: ignore
    WebDriverWait = None  # type: ignore
    EC = None  # type: ignore


# ===================================================================
# Deferred BeautifulSoup import
# ===================================================================

def _get_bs4():
    """Lazy-import BeautifulSoup (may not be installed)."""
    try:
        from bs4 import BeautifulSoup
        return BeautifulSoup
    except ImportError:
        return None


# ===================================================================
# Selenium odds scraper
# ===================================================================

class SeleniumOddsScraper:
    """Scrape odds from JavaScript-heavy bookmaker sites (Chapter 14).

    Features:
    - Headless Chrome for background operation.
    - WebDriverWait for dynamic content loading.
    - XPath / CSS selector support.
    - Anti-detection measures (Chapter 17).
    - Cookie management for authenticated sessions.
    - Automatic driver lifecycle management.

    Parameters
    ----------
    headless: run Chrome in headless mode (default True).
    window_size: browser viewport (default 1920×1080).
    page_load_timeout_s: max wait for page load (default 30).
    implicit_wait_s: implicit wait for element presence (default 10).
    """

    def __init__(
        self,
        headless: bool = True,
        window_size: str = "1920,1080",
        page_load_timeout_s: float = 30.0,
        implicit_wait_s: float = 10.0,
    ):
        if not _SELENIUM_AVAILABLE:
            raise RuntimeError(
                "Selenium is not installed. Install with: pip install selenium"
            )

        self.headless = headless
        self.window_size = window_size
        self.page_load_timeout_s = page_load_timeout_s
        self.implicit_wait_s = implicit_wait_s
        self._driver: Any = None
        self._wait: Any = None

    # ------------------------------------------------------------------
    # browser lifecycle
    # ------------------------------------------------------------------

    def _build_options(self) -> Any:
        opts = ChromeOptions()
        if self.headless:
            opts.add_argument("--headless=new")  # new headless for Chrome 112+
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-gpu")
        opts.add_argument(f"--window-size={self.window_size}")

        # Anti-detection measures (Chapter 17)
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("useAutomationExtension", False)

        # common user-data-dir for cookie persistence
        return opts

    def start_browser(self) -> Any:
        """Initialise the Chrome driver with anti-detection flags."""
        if self._driver is not None:
            return self._driver

        opts = self._build_options()
        self._driver = webdriver.Chrome(options=opts)
        self._driver.set_page_load_timeout(self.page_load_timeout_s)
        self._driver.implicitly_wait(self.implicit_wait_s)
        self._wait = WebDriverWait(self._driver, 20)

        # Override navigator.webdriver (anti-bot)
        self._driver.execute_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )

        logger.info("Selenium browser started (headless=%s)", self.headless)
        return self._driver

    def quit(self):
        """Gracefully shut down the browser."""
        if self._driver:
            try:
                self._driver.quit()
            except Exception:
                pass
            self._driver = None
            self._wait = None

    # ------------------------------------------------------------------
    # scraping methods
    # ------------------------------------------------------------------

    def scrape_odds_with_wait(
        self,
        url: str,
        odds_selector: str,
        *,
        by: str = "css",
        wait_timeout_s: float = 20.0,
        data_attrs: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Scrape odds waiting for JavaScript to render.

        Parameters
        ----------
        url: bookmaker page URL.
        odds_selector: CSS selector or XPath to the odds container elements.
        by: ``"css"`` (default) or ``"xpath"``.
        wait_timeout_s: max wait for elements to appear.
        data_attrs: list of ``data-*`` attributes to extract from each element.
            Default: ``["data-selection", "data-odds", "data-odds-frac"]``.

        Returns
        -------
        dict with keys ``status``, ``odds`` (list of dicts), and optional ``error``.
        """
        if data_attrs is None:
            data_attrs = ["data-selection", "data-odds", "data-odds-frac"]

        if self._driver is None:
            self.start_browser()

        by_strategy = By.CSS_SELECTOR if by == "css" else By.XPATH
        wait = WebDriverWait(self._driver, wait_timeout_s)

        try:
            self._driver.get(url)

            elements = wait.until(
                EC.presence_of_all_elements_located((by_strategy, odds_selector))
            )

            odds_data: List[Dict[str, Any]] = []
            for el in elements:
                entry: Dict[str, Any] = {"timestamp": _utc_now().isoformat()}
                for attr in data_attrs:
                    value = el.get_attribute(attr)
                    if value is not None:
                        # attempt numeric conversion for ods-like attributes
                        key = attr.replace("data-", "")
                        try:
                            entry[key] = float(value) if "." in value or value.isdigit() else value
                        except (ValueError, AttributeError):
                            entry[key] = value
                if el.text:
                    entry["text"] = el.text.strip()
                odds_data.append(entry)

            return {"status": "success", "odds": odds_data, "url": url, "count": len(odds_data)}

        except TimeoutException:
            logger.error("Timeout waiting for selector %r on %s", odds_selector, url)
            return {"status": "timeout", "odds": [], "url": url}
        except WebDriverException as e:
            logger.error("WebDriver error on %s: %s", url, e)
            return {"status": "error", "odds": [], "url": url, "error": str(e)}
        except Exception as e:
            logger.error("Unexpected error scraping %s: %s", url, e)
            return {"status": "error", "odds": [], "url": url, "error": str(e)}

    def scrape_multiple_pages(
        self,
        urls: List[str],
        odds_selector: str,
        *,
        by: str = "css",
        wait_timeout_s: float = 20.0,
        data_attrs: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Scrape odds from multiple URLs using the same browser instance."""
        results: List[Dict[str, Any]] = []
        for url in urls:
            result = self.scrape_odds_with_wait(
                url, odds_selector, by=by, wait_timeout_s=wait_timeout_s, data_attrs=data_attrs
            )
            results.append(result)
        return results

    # ------------------------------------------------------------------
    # authenticated sessions
    # ------------------------------------------------------------------

    def login_and_scrape(
        self,
        login_url: str,
        credentials: Dict[str, str],
        odds_url: str,
        odds_selector: str,
        *,
        username_selector: str = "input[name='username']",
        password_selector: str = "input[name='password']",
        submit_selector: str = "button[type='submit']",
        **kw,
    ) -> Dict[str, Any]:
        """Log into a bookmaker site, then scrape odds.

        Parameters
        ----------
        login_url: bookmaker login page URL.
        credentials: ``{"username": "...", "password": "..."}``.
        odds_url: page to scrape after login.
        odds_selector: CSS/XPath for odds elements on *odds_url*.
        username_selector, password_selector, submit_selector:
            CSS selectors for the login form fields.
        **kw: forwarded to ``scrape_odds_with_wait``.

        Returns
        -------
        same shape as ``scrape_odds_with_wait``.
        """
        if self._driver is None:
            self.start_browser()

        try:
            # navigate to login page
            self._driver.get(login_url)
            wait = WebDriverWait(self._driver, 10)

            # fill credentials
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, username_selector))).send_keys(credentials["username"])
            self._driver.find_element(By.CSS_SELECTOR, password_selector).send_keys(credentials["password"])
            self._driver.find_element(By.CSS_SELECTOR, submit_selector).click()

            # wait for redirect / post-login page load
            time.sleep(3)

            # scrape odds
            return self.scrape_odds_with_wait(odds_url, odds_selector, **kw)

        except Exception as e:
            logger.error("Login-scrape failed on %s: %s", login_url, e)
            return {"status": "error", "odds": [], "url": odds_url, "error": str(e)}

    # ------------------------------------------------------------------
    # comfort
    # ------------------------------------------------------------------

    def __enter__(self):
        self.start_browser()
        return self

    def __exit__(self, *args):
        self.quit()


# ===================================================================
# Multi-source scraper bridge
# ===================================================================

class OddsScraperBridge:
    """Integrate scraped odds with the platform's OddsProvider pipeline.

    Converts raw scraped odds entries into ``normalised_odds`` dicts
    compatible with ``core/odds_provider.OddsProvider._parse_response``
    and ``BaseCollector.store_odds``.

    Parameters
    ----------
    source_name: human-readable label (e.g. "bet365_scrape", "ladbrokes_selenium").
    market_map: mapping from scraped market labels → internal market_type
        (e.g. ``{"Match Result": "WIN", "Handicap": "SPREAD"}``).
    """

    def __init__(
        self,
        source_name: str,
        market_map: Optional[Dict[str, str]] = None,
    ):
        self.source_name = source_name
        self.market_map = market_map or {
            "match_result": "WIN",
            "h2h": "WIN",
            "handicap": "SPREAD",
            "spread": "SPREAD",
            "over_under": "TOTAL",
            "totals": "TOTAL",
        }

    def normalise(
        self,
        scraped_entries: List[Dict[str, Any]],
        event_id: str,
        *,
        bookmaker: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Convert raw scraped entries to the platform's odds schema.

        Each output dict contains:
        ``event_id``, ``market_type``, ``market_name``, ``bookmaker``,
        ``selection``, ``odds``, ``timestamp``, ``provider``.
        """
        bk = bookmaker or self.source_name
        normalised: List[Dict[str, Any]] = []

        for entry in scraped_entries:
            # determine market type
            raw_market = entry.get("market", entry.get("market_type", "WIN")).lower()
            internal_type = self.market_map.get(raw_market, raw_market.upper())

            # extract selection name and odds
            selection = entry.get("selection") or entry.get("text") or entry.get("name", "")
            odds_val = entry.get("odds") or entry.get("odds_decimal") or entry.get("price")

            if not selection or odds_val is None:
                continue

            try:
                odds_float = float(odds_val)
            except (ValueError, TypeError):
                continue

            normalised.append({
                "event_id": event_id,
                "market_type": internal_type,
                "market_name": f"{internal_type} ({bk})",
                "bookmaker": bk,
                "selection": selection,
                "odds": odds_float,
                "timestamp": entry.get("timestamp", _utc_now().isoformat()),
                "provider": bk,
                "raw_data": entry,
            })

        return normalised


# ===================================================================
# Static HTML scraper (fast path)
# ===================================================================

class StaticOddsScraper:
    """Scrape odds from static HTML bookmaker pages (no JavaScript).

    Uses BeautifulSoup for parsing. For JavaScript-heavy sites, use
    ``SeleniumOddsScraper`` instead.
    """

    def __init__(self, rate_limit_s: float = 2.0, user_agent: Optional[str] = None):
        self.rate_limit_s = rate_limit_s
        self._last_request_at: float = 0.0
        import requests as _requests
        self._session = _requests.Session()
        self._session.headers.setdefault(
            "User-Agent",
            user_agent or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        )

    def fetch(self, url: str, **kw) -> Any:
        """Fetch a page and return a BeautifulSoup object."""
        import requests as _requests
        BS = _get_bs4()
        if BS is None:
            raise RuntimeError("beautifulsoup4 is required for StaticOddsScraper")

        elapsed = time.time() - self._last_request_at
        if elapsed < self.rate_limit_s:
            time.sleep(self.rate_limit_s - elapsed)

        resp = self._session.get(url, timeout=kw.pop("timeout", 30), **kw)
        resp.raise_for_status()
        self._last_request_at = time.time()
        return BS(resp.content, "html.parser")

    def scrape_table(
        self,
        url: str,
        table_selector: str = "table.odds-table",
        *,
        row_selector: str = "tr",
        cell_selectors: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, str]]:
        """Scrape odds from a static HTML table.

        Parameters
        ----------
        url: page URL.
        table_selector: CSS selector for the target table.
        row_selector: CSS selector for each row (within the table).
        cell_selectors: dict mapping field names → CSS selectors for each cell.
            e.g. ``{"selection": "td.name", "odds": "td.price"}``.
            If omitted, defaults to ``td:nth-child(...)`` extraction.

        Returns
        -------
        list of dicts, one per row.
        """
        soup = self.fetch(url)
        table = soup.select_one(table_selector)
        if not table:
            logger.warning("Table %r not found on %s", table_selector, url)
            return []

        rows = table.select(row_selector)
        results: List[Dict[str, str]] = []

        for row in rows:
            if cell_selectors:
                entry: Dict[str, str] = {}
                for field, sel in cell_selectors.items():
                    cell = row.select_one(sel)
                    if cell:
                        entry[field] = cell.get_text(strip=True)
                if entry:
                    results.append(entry)
            else:
                # nth-child fallback: take all td text
                cells = row.find_all("td") or row.find_all("th")
                if len(cells) >= 2:
                    results.append({
                        "selection": cells[0].get_text(strip=True),
                        "odds": cells[1].get_text(strip=True),
                    })

        return results


# ===================================================================
# Parallel scraper executor
# ===================================================================

class ParallelScraper:
    """Run multiple scrapers (static or Selenium) in parallel.

    Each scraper is given its own thread; results are collated.
    """

    def __init__(self, max_workers: int = 4):
        self.max_workers = max_workers

    def scrape_all(
        self,
        tasks: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Execute a list of scraping tasks in parallel.

        Each task dict must have:
        - ``"scraper"``: instance of ``StaticOddsScraper`` or ``SeleniumOddsScraper``.
        - ``"method"``: ``"scrape_table"``, ``"scrape_odds_with_wait"``, or ``"fetch"``.
        - ``"args"``: positional args for the method.
        - ``"kwargs"``: keyword args for the method.
        """
        results: List[Dict[str, Any]] = []

        def _run(task: Dict[str, Any]) -> Any:
            scraper = task["scraper"]
            method_name = task["method"]
            args = task.get("args", [])
            kwargs = task.get("kwargs", {})
            method = getattr(scraper, method_name)
            return method(*args, **kwargs)

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(_run, t): i for i, t in enumerate(tasks)}
            for future in as_completed(futures):
                try:
                    results.append(future.result())
                except Exception as e:
                    logger.error("Parallel scraper task failed: %s", e)
                    results.append({"status": "error", "error": str(e)})

        return results
