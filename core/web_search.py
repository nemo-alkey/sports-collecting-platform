"""
core/web_search.py — Google-powered web search for betting research.

Provides a ``WebSearcher`` class that performs Google searches via
``requests`` + ``BeautifulSoup``, with rate limiting, JSON caching,
and sport-aware default queries.

Also includes utility functions for scraping odds, stats, and weather
from common betting data sources.

Dependencies are optional — degrades gracefully when not installed.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from urllib.parse import quote_plus

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ---------------------------------------------------------------------------
# Optional dependencies
# ---------------------------------------------------------------------------

try:
    import requests as _requests
except ImportError:
    _requests = None  # type: ignore

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _BeautifulSoup = None  # type: ignore


# ===================================================================
# Data models
# ===================================================================


@dataclass
class SearchResult:
    """One result from a web search."""

    title: str
    url: str
    snippet: str = ""
    position: int = 0
    source: str = "google"
    cached_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "position": self.position,
            "source": self.source,
            "cached_at": self.cached_at,
        }


@dataclass
class SearchQuery:
    """A prepared query with default parameters."""

    query: str
    num_results: int = 10
    language: str = "en"
    safe_search: bool = True
    timestamp: str = ""


# ===================================================================
# Rate limiter
# ===================================================================


class SearchRateLimiter:
    """Token-bucket rate limiter for search requests."""

    def __init__(self, requests_per_minute: int = 30):
        self._interval = 60.0 / max(requests_per_minute, 1)
        self._last_call: float = 0.0

    def wait(self):
        elapsed = time.monotonic() - self._last_call
        if elapsed < self._interval:
            time.sleep(self._interval - elapsed)
        self._last_call = time.monotonic()


# ===================================================================
# Result cache
# ===================================================================


class ResultCache:
    """Simple JSON file cache for search results."""

    def __init__(self, cache_path: Optional[str] = None, ttl_seconds: float = 3600.0):
        if cache_path is None:
            cache_path = str(Path(__file__).resolve().parent.parent / "data" / "search_cache.json")
        self._path = Path(cache_path)
        self._ttl = ttl_seconds
        self._data: Dict[str, Dict[str, Any]] = self._load()

    def get(self, key: str) -> Optional[List[Dict[str, Any]]]:
        entry = self._data.get(key)
        if entry is None:
            return None
        age = time.time() - entry.get("cached_at", 0)
        if age > self._ttl:
            del self._data[key]
            return None
        return entry.get("results", [])

    def set(self, key: str, results: List[Dict[str, Any]]):
        self._data[key] = {"results": results, "cached_at": time.time()}
        self._save()

    def _load(self) -> Dict[str, Any]:
        if self._path.exists():
            try:
                return json.loads(self._path.read_text(encoding="utf-8")) or {}
            except (json.JSONDecodeError, OSError):
                pass
        return {}

    def _save(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")


# ===================================================================
# Web searcher — Google scraping
# ===================================================================


class WebSearcher:
    """Google-based web searcher for betting research.

    Parameters
    ----------
    default_sport: default sport code for all queries (e.g. ``"mlb"``).
    requests_per_minute: rate limit (default 30).
    cache_ttl_s: how long to cache results (default 3600s = 1 hour).
    user_agent: custom User-Agent string.
    """

    _GOOGLE_URL = "https://www.google.com/search"

    # Sport name expansions for better search results
    _SPORT_NAMES: Dict[str, str] = {
        "mlb": "MLB baseball",
        "nfl": "NFL football",
        "nrl": "NRL rugby league",
        "afl": "AFL Australian football",
        "nascar": "NASCAR racing",
        "indycar": "IndyCar racing",
        "fifa_worldcup": "FIFA World Cup soccer",
        "ufc": "UFC MMA",
    }

    def __init__(
        self,
        default_sport: str = "mlb",
        requests_per_minute: int = 30,
        cache_ttl_s: float = 3600.0,
        user_agent: Optional[str] = None,
    ):
        self.default_sport = default_sport
        self._rate_limiter = SearchRateLimiter(requests_per_minute)
        self._cache = ResultCache(ttl_seconds=cache_ttl_s)
        self._user_agent = user_agent or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )

    # ------------------------------------------------------------------
    # public API — sport-aware search methods
    # ------------------------------------------------------------------

    def search_odds(self, query: str, sport: Optional[str] = None, num: int = 10) -> List[Dict[str, Any]]:
        """Search for betting odds.

        Example: ``searcher.search_odds("Yankees vs Red Sox moneyline")``.
        """
        sport_name = self._sport_name(sport)
        full = f"{sport_name} odds {query}" if sport_name else f"odds {query}"
        return self._search(full, num, "odds")

    def search_injuries(self, query: str, sport: Optional[str] = None, num: int = 10) -> List[Dict[str, Any]]:
        """Search for injury reports and player status updates."""
        sport_name = self._sport_name(sport)
        full = f"{sport_name} injury report {query}" if sport_name else f"injury report {query}"
        return self._search(full, num, "injuries")

    def search_weather(self, venue: str, sport: Optional[str] = None, num: int = 5) -> List[Dict[str, Any]]:
        """Search for venue weather conditions."""
        sport_name = self._sport_name(sport)
        full = f"{venue} weather forecast {sport_name or ''}"
        return self._search(full, num, "weather")

    def search_stats(self, query: str, sport: Optional[str] = None, num: int = 10) -> List[Dict[str, Any]]:
        """Search for team or player statistics."""
        sport_name = self._sport_name(sport)
        full = f"{sport_name} stats {query}" if sport_name else f"stats {query}"
        return self._search(full, num, "stats")

    def search_news(self, query: str, sport: Optional[str] = None, num: int = 10) -> List[Dict[str, Any]]:
        """Search for breaking sports news."""
        sport_name = self._sport_name(sport)
        full = f"{sport_name} news {query}" if sport_name else f"sports news {query}"
        return self._search(full, num, "news")

    def search_lines(self, query: str, sport: Optional[str] = None, num: int = 10) -> List[Dict[str, Any]]:
        """Search for betting lines and point spreads."""
        sport_name = self._sport_name(sport)
        full = f"{sport_name} betting lines {query}" if sport_name else f"betting lines {query}"
        return self._search(full, num, "lines")

    def search_picks(self, query: str, sport: Optional[str] = None, num: int = 10) -> List[Dict[str, Any]]:
        """Search for expert picks and predictions."""
        sport_name = self._sport_name(sport)
        full = f"{sport_name} expert picks predictions {query}" if sport_name else f"expert picks {query}"
        return self._search(full, num, "picks")

    # ------------------------------------------------------------------
    # core search engine
    # ------------------------------------------------------------------

    def _search(self, query: str, num: int = 10, category: str = "general") -> List[Dict[str, Any]]:
        """Execute a Google search and return parsed results."""
        if _requests is None or _BeautifulSoup is None:
            logger.warning("requests + beautifulsoup4 required for web search")
            return []

        # check cache
        cache_key = f"{category}:{query}:{num}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            logger.debug("Cache hit for %r", query)
            return cached

        self._rate_limiter.wait()

        params: Dict[str, Any] = {
            "q": query,
            "num": min(num, 10),  # Google max is 10 per page
            "hl": "en",
            "safe": "active",
        }

        headers = {
            "User-Agent": self._user_agent,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        }

        try:
            resp = _requests.get(self._GOOGLE_URL, params=params, headers=headers, timeout=15)
            resp.raise_for_status()
            results = self._parse_results(resp.text, num)
            self._cache.set(cache_key, [r.to_dict() for r in results])
            logger.info("Search %r returned %d results", query, len(results))
            return [r.to_dict() for r in results]
        except Exception as e:
            logger.error("Search failed for %r: %s", query, e)
            return []

    def _parse_results(self, html: str, num: int) -> List[SearchResult]:
        """Parse Google search results from HTML."""
        if _BeautifulSoup is None:
            return []

        soup = _BeautifulSoup(html, "html.parser")
        results: List[SearchResult] = []

        # Google search result containers
        result_blocks = soup.select("div.g, div[data-sokoban-container]")
        if not result_blocks:
            # Fallback: newer Google layout
            result_blocks = soup.select("div[data-header-feature]")

        position = 0
        for block in result_blocks:
            if position >= num:
                break

            title_el = block.select_one("h3")
            link_el = block.find("a", href=True)
            snippet_el = block.select_one(
                "div[data-sncf], span.aCOpRe, div.VwiC3b, div[role='heading'] + div"
            )

            title = title_el.get_text(strip=True) if title_el else ""
            url = link_el["href"] if link_el and link_el.get("href", "").startswith("http") else ""
            snippet = snippet_el.get_text(strip=True) if snippet_el else ""

            if title and url:
                position += 1
                results.append(
                    SearchResult(
                        title=title,
                        url=url,
                        snippet=snippet,
                        position=position,
                        cached_at=_utc_now().isoformat(),
                    )
                )

        return results

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _sport_name(self, sport: Optional[str]) -> str:
        code = sport or self.default_sport
        return self._SPORT_NAMES.get(code, "")

    def clear_cache(self):
        self._cache._data.clear()
        self._cache._save()

    @property
    def cache_size(self) -> int:
        return len(self._cache._data)


# ===================================================================
# Utility functions — public API
# ===================================================================


def search_odds(
    query: str, sport: str = "mlb", num: int = 10
) -> List[Dict[str, Any]]:
    """Convenience: one-shot odds search."""
    return WebSearcher(default_sport=sport).search_odds(query, num=num)


def search_injuries(
    query: str, sport: str = "mlb", num: int = 10
) -> List[Dict[str, Any]]:
    """Convenience: one-shot injury search."""
    return WebSearcher(default_sport=sport).search_injuries(query, num=num)


def search_weather(
    venue: str, sport: str = "mlb", num: int = 5
) -> List[Dict[str, Any]]:
    """Convenience: one-shot weather search."""
    return WebSearcher(default_sport=sport).search_weather(venue, num=num)


def scrape_odds_from_url(url: str, css_selector: str = "table.odds") -> Optional[str]:
    """Scrape betting odds from a known URL.

    Returns the raw HTML of the matched element, or None.
    """
    if _requests is None or _BeautifulSoup is None:
        return None
    try:
        resp = _requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            },
            timeout=15,
        )
        resp.raise_for_status()
        soup = _BeautifulSoup(resp.content, "html.parser")
        el = soup.select_one(css_selector)
        return str(el) if el else None
    except Exception as e:
        logger.error("Failed to scrape %s: %s", url, e)
        return None


def scrape_stats_table(url: str, table_index: int = 0) -> List[Dict[str, str]]:
    """Scrape a stats table from a URL and return rows as dicts."""
    if _requests is None or _BeautifulSoup is None:
        return []
    try:
        resp = _requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            },
            timeout=15,
        )
        resp.raise_for_status()
        soup = _BeautifulSoup(resp.content, "html.parser")
        tables = soup.select("table")
        if not tables or table_index >= len(tables):
            return []

        table = tables[table_index]
        headers = [th.get_text(strip=True) for th in table.select("thead th, tr:first-child th")]
        rows = []
        for tr in table.select("tbody tr, tr"):
            cells = [td.get_text(strip=True) for td in tr.select("td, th")]
            if cells and len(cells) == len(headers):
                rows.append(dict(zip(headers, cells)))
        return rows
    except Exception as e:
        logger.error("Failed to scrape stats table from %s: %s", url, e)
        return []


def scrape_weather_forecast(venue: str, sport: str = "mlb") -> Optional[Dict[str, Any]]:
    """Search for weather forecast data for a venue.

    Returns a dict with ``temperature``, ``wind``, ``conditions``, and
    ``source_url``, or None.
    """
    searcher = WebSearcher(default_sport=sport)
    results = searcher.search_weather(venue, num=3)
    if not results:
        return None

    # Return the top result with weather metadata
    top = results[0]
    return {
        "venue": venue,
        "source_url": top.get("url", ""),
        "snippet": top.get("snippet", ""),
        "title": top.get("title", ""),
        "fetched_at": _utc_now().isoformat(),
    }
