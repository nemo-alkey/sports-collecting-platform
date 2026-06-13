"""
core/api_discovery.py — Find and exploit undocumented odds API endpoints.

Implements Chapter 15 patterns:
- Network-tab monitoring for XHR / JSON responses.
- API endpoint pattern recognition (URL structure heuristics).
- Direct API call replication (bypassing the browser entirely).
- Selenium-Wire integration for transparent request capture.
- Fallback to `requests` when Selenium-Wire is unavailable.

Use standalone or as a feeder for ``OddsProvider`` and ``AdvancedOddsScraper``.
"""

from __future__ import annotations

import json, logging, re, time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ---------------------------------------------------------------------------
# Optional dependency: selenium-wire (for transparent request capture)
# ---------------------------------------------------------------------------

try:
    from seleniumwire import webdriver as _wire_driver
    _WIRE_AVAILABLE = True
except ImportError:
    _wire_driver = None  # type: ignore
    _WIRE_AVAILABLE = False

# ---------------------------------------------------------------------------
# Optional dependency: requests (for direct API replication)
# ---------------------------------------------------------------------------

try:
    import requests as _requests
except ImportError:
    _requests = None  # type: ignore


# ===================================================================
# API candidate dataclasses (lightweight)
# ===================================================================

class APICandidate:
    """A discovered API endpoint with metadata."""
    __slots__ = ("url", "method", "response_mime", "sample_body",
                 "confidence", "contains_odds", "extracted_at")

    def __init__(self, url: str, method: str = "GET", response_mime: str = "",
                 sample_body: str = "", confidence: float = 0.0,
                 contains_odds: bool = False, extracted_at: str = ""):
        self.url = url
        self.method = method
        self.response_mime = response_mime
        self.sample_body = sample_body
        self.confidence = confidence
        self.contains_odds = contains_odds
        self.extracted_at = extracted_at or _utc_now().isoformat()


# ===================================================================
# Pattern recogniser — scores URLs for “odds API” likelihood
# ===================================================================

class APIPatternRecogniser:
    """Score URLs for likelihood of being an odds-data API endpoint."""

    # Keywords that suggest odds / price data
    _ODDS_KEYWORDS: Set[str] = {
        "odds", "price", "market", "selection", "outcome",
        "event", "bet", "line", "handicap", "spread",
        "live", "inplay", "in-play", "prematch",
        "api", "v1", "v2", "v3", "v4", "feed", "stream",
    }

    # Headers that signal an API (rather than a document page)
    _API_CONTENT_TYPES: Set[str] = {
        "application/json", "application/vnd.api+json",
        "text/json", "application/x-json",
    }

    @classmethod
    def score_url(cls, url: str) -> float:
        """Return a confidence score 0.0–1.0 for *url* being an odds API."""
        score = 0.0
        lower = url.lower()

        for kw in cls._ODDS_KEYWORDS:
            if kw in lower:
                score += 0.15

        # JSON / API path segments
        if "/api/" in lower or lower.endswith(".json"):
            score += 0.25

        # penalise static asset patterns
        for noise in (".js", ".css", ".png", ".svg", ".ico", ".woff"):
            if noise in lower:
                score -= 0.4
                break

        return min(1.0, max(0.0, score))

    @classmethod
    def is_api_response(cls, content_type: str) -> bool:
        """Return True if the content-type header suggests a machine-readable API response."""
        ct = content_type.lower().split(";")[0].strip()
        return ct in cls._API_CONTENT_TYPES


# ===================================================================
# API discoverer — monitor traffic, score, and extract endpoints
# ===================================================================

class APIOddsDiscoverer:
    """Find and replicate undocumented odds API endpoints.

    Parameters
    ----------
    max_pages: max number of pages to crawl during discovery (default 3).
    request_timeout_s: timeout for replicated API calls (default 30).
    """

    def __init__(self, max_pages: int = 3, request_timeout_s: float = 30.0):
        self.max_pages = max_pages
        self.request_timeout_s = request_timeout_s
        self.discovered: Dict[str, APICandidate] = {}
        self._visited_urls: Set[str] = set()  # breadth-first dedup

    # ------------------------------------------------------------------
    # network-traffic monitoring (selenium-wire)
    # ------------------------------------------------------------------

    def monitor_network_traffic(
        self, url: str, *, follow_links: bool = False
    ) -> Dict[str, APICandidate]:
        """Open *url* in a headless browser and capture all XHR/fetch requests.

        Requires ``selenium-wire``.  Returns a dict of ``url → APICandidate``
        for every discovered endpoint that scores above the confidence threshold.
        """
        if not _WIRE_AVAILABLE or _wire_driver is None:
            logger.warning("selenium-wire not installed — returning empty. "
                           "Install with: pip install selenium-wire")
            return {}

        logger.info("Monitoring network traffic on %s", url)
        options = {"headless": True, "no-sandbox": True, "disable-dev-shm-usage": True}

        try:
            driver = _wire_driver.Chrome(seleniumwire_options=options)
            driver.get(url)
            time.sleep(3)  # allow JS to fire XHRs

            # optionally follow internal links (breadth-first)
            if follow_links and len(self._visited_urls) < self.max_pages:
                self._crawl_depth(driver, url, depth=0)

            # Analyse captured requests
            for request in driver.requests:
                self._process_request(request)

            driver.quit()
        except Exception as e:
            logger.error("Network monitoring failed on %s: %s", url, e)
            return dict(self.discovered)

        logger.info("Discovered %d potential odds API endpoints", len(self.discovered))
        return dict(self.discovered)

    def _process_request(self, request: Any):
        """Score and store a single intercepted request."""
        if not request.response:
            return

        content_type = (request.response.headers or {}).get("Content-Type", "")
        req_url = request.url

        if req_url in self._visited_urls:
            return
        self._visited_urls.add(req_url)

        score = APIPatternRecogniser.score_url(req_url)
        is_api = APIPatternRecogniser.is_api_response(content_type)

        # decode body
        sample = ""
        try:
            raw = request.response.body
            if isinstance(raw, bytes):
                sample = raw.decode("utf-8", errors="replace")[:2000]
            else:
                sample = str(raw)[:2000]
        except Exception:
            pass

        contains_odds = bool(re.search(
            r'"odds"\s*:\s*[\d.]+', sample, re.IGNORECASE
        ))

        if is_api or contains_odds or score >= 0.5:
            self.discovered[req_url] = APICandidate(
                url=req_url,
                method=request.method or "GET",
                response_mime=content_type,
                sample_body=sample,
                confidence=round(score, 3),
                contains_odds=contains_odds,
            )

    def _crawl_depth(self, driver: Any, start_url: str, depth: int):
        """Follow internal links to discover more API endpoints."""
        if depth >= self.max_pages:
            return
        try:
            from selenium.webdriver.common.by import By
            links = driver.find_elements(By.TAG_NAME, "a")
            internal = [
                l.get_attribute("href")
                for l in links
                if l.get_attribute("href") and urlparse(l.get_attribute("href")).netloc == urlparse(start_url).netloc
            ]
            for link in internal:
                if link in self._visited_urls:
                    continue
                self._visited_urls.add(link)
                driver.get(link)
                time.sleep(2)
                # Process intercepted requests from this page load
                for request in driver.requests:
                    self._process_request(request)
                self._crawl_depth(driver, link, depth + 1)
                if len(self.discovered) >= 20:  # early exit
                    return
        except Exception:
            pass

    # ------------------------------------------------------------------
    # direct API replication
    # ------------------------------------------------------------------

    def replicate_api_call(
        self,
        api_url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        method: str = "GET",
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Replicate a discovered API call directly (faster than browser).

        Parameters
        ----------
        api_url: the full URL to call.
        params: query-string parameters.
        headers: optional custom headers. If omitted, defaults mimic an
            AJAX request from the bookmaker's origin.
        method: ``"GET"`` or ``"POST"``.
        json_body: for POST requests, the JSON payload.

        Returns
        -------
        dict with keys ``status``, ``data``, ``url``, and optional ``error``.
        """
        if _requests is None:
            return {"status": "error", "error": "requests is not installed", "url": api_url}

        default_headers: Dict[str, str] = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",  # mimic AJAX
            "Referer": self._referer_from_url(api_url),
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        if headers:
            default_headers.update(headers)

        try:
            callable_method = (
                _requests.post if method.upper() == "POST" else _requests.get
            )
            resp = callable_method(
                api_url,
                params=params,
                headers=default_headers,
                json=json_body,
                timeout=self.request_timeout_s,
            )
            resp.raise_for_status()

            try:
                data = resp.json()
            except ValueError:
                data = resp.text

            return {"status": "success", "data": data, "url": api_url}

        except Exception as e:
            logger.error("Direct API call to %s failed: %s", api_url, e)
            return {"status": "error", "error": str(e), "url": api_url}

    def replicate_all_discovered(
        self, *, params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None
    ) -> List[Dict[str, Any]]:
        """Replicate every discovered API call and return results."""
        results: List[Dict[str, Any]] = []
        for url in self.discovered:
            results.append(self.replicate_api_call(url, params=params, headers=headers))
        return results

    # ------------------------------------------------------------------
    # comfort helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _referer_from_url(api_url: str) -> str:
        try:
            parsed = urlparse(api_url)
            return f"{parsed.scheme}://{parsed.netloc}/"
        except Exception:
            return "https://www.bookmaker.com/"

    @property
    def odds_endpoints(self) -> List[APICandidate]:
        """Return only discovered endpoints that actually contain odds data."""
        return [c for c in self.discovered.values() if c.contains_odds]

    def clear(self):
        self.discovered.clear()
        self._visited_urls.clear()
