"""
core/base_collector.py — Abstract base collector for the sports data platform.

Every sport-specific collector (AFL, MLB, NRL, IndyCar, NASCAR, FIFA, racing)
inherits from ``BaseCollector``.  The base class provides:

* **Retry logic** — exponential back-off with jitter, configurable per-source.
* **Logging** — structured logger available to all subclasses.
* **Multi-source support** — API and scraping back-ends, configured via
  ``SourceConfig``.
* **Normalised odds schema** — consistent with the racing platform's
  win / place / exotics format, so every sport maps into the same pipeline.
* **Abstract storage hooks** — ``store_event`` and ``store_odds`` must be
  implemented by the subclass (database, file, or queue).
"""

from __future__ import annotations

import functools
import logging
import random
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Type, Union

# deferred imports (lazy-loaded for classes that don't need scraping)
try:
    from urllib.robotparser import RobotFileParser as _RobotFileParser
    from urllib.parse import urljoin as _urljoin
    _SCRAPE_IMPORTS = True
except ImportError:
    _SCRAPE_IMPORTS = False

try:
    import requests as _requests
except ImportError:
    _requests = None  # type: ignore

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _BeautifulSoup = None  # type: ignore

# ---------------------------------------------------------------------------
# Source configuration
# ---------------------------------------------------------------------------


class SourceType(str, Enum):
    """How data is fetched from the upstream provider."""

    API = "api"
    SCRAPE = "scrape"


# ---------------------------------------------------------------------------
# Sport metadata — single source of truth for Competition auto‑creation
# ---------------------------------------------------------------------------

@dataclass
class SportMeta:
    """Static metadata for one sport — drives auto‑creation of Sport/Competition."""
    code: str
    name: str
    country_code: str = ""
    is_team_sport: bool = True
    is_motorsport: bool = False
    competition_name_template: str = "{name} {season}"  # e.g. "MLB 2026 Regular Season"
    default_status: str = "active"


SPORT_META: Dict[str, SportMeta] = {
    "mlb": SportMeta(
        code="mlb", name="Major League Baseball", country_code="US",
        is_team_sport=True, competition_name_template="MLB {season} Regular Season",
    ),
    "nrl": SportMeta(
        code="nrl", name="National Rugby League", country_code="AU",
        is_team_sport=True, competition_name_template="NRL {season} Premiership",
    ),
    "afl": SportMeta(
        code="afl", name="Australian Football League", country_code="AU",
        is_team_sport=True, competition_name_template="AFL {season} Premiership",
    ),
    "nascar": SportMeta(
        code="nascar", name="NASCAR Cup Series", country_code="US",
        is_team_sport=False, is_motorsport=True,
        competition_name_template="NASCAR Cup Series {season}",
    ),
    "indycar": SportMeta(
        code="indycar", name="NTT IndyCar Series", country_code="US",
        is_team_sport=False, is_motorsport=True,
        competition_name_template="IndyCar Series {season}",
    ),
    "fifa_worldcup": SportMeta(
        code="fifa_worldcup", name="FIFA World Cup", country_code="",
        is_team_sport=True, competition_name_template="FIFA World Cup {season}",
        default_status="active",
    ),
}


@dataclass
class SourceConfig:
    """Configuration for one data source.

    Attributes
    ----------
    name:
        Human-readable label, e.g. ``"sportsradar"`` or ``"espn_scrape"``.
    source_type:
        ``SourceType.API`` or ``SourceType.SCRAPE``.
    base_url:
        Root URL for API calls or the landing page for scraping.
    api_key:
        Optional API key (injected via env-var reference in production).
    rate_limit_rps:
        Maximum requests per second.  The collector will sleep when the
        limit is approached.
    timeout_s:
        HTTP request timeout in seconds.
    headers:
        Extra HTTP headers to send with every request.
    """

    name: str
    source_type: SourceType
    base_url: str
    api_key: Optional[str] = None
    rate_limit_rps: float = 5.0
    timeout_s: float = 30.0
    headers: Dict[str, str] = field(default_factory=dict)

    def __repr__(self) -> str:
        key_display = "***" if self.api_key else None
        return (f"SourceConfig(name={self.name!r}, source_type={self.source_type}, "
                f"base_url={self.base_url!r}, api_key={key_display!r}, "
                f"rate_limit_rps={self.rate_limit_rps}, timeout_s={self.timeout_s})")

    # ---- computed helpers ----

    @property
    def min_interval_s(self) -> float:
        """Minimum interval between requests to honour the rate limit."""
        if self.rate_limit_rps <= 0:
            return 0.0
        return 1.0 / self.rate_limit_rps


# ---------------------------------------------------------------------------
# Retry decorator
# ---------------------------------------------------------------------------


def retry(
    max_attempts: int = 3,
    backoff_factor: float = 2.0,
    max_backoff_s: float = 60.0,
    jitter: bool = True,
    retryable_exceptions: tuple = (
        ConnectionError,
        TimeoutError,
        OSError,
    ),
    logger: Optional[logging.Logger] = None,
) -> Callable:
    """Decorator: retry a callable with exponential back-off.

    Parameters
    ----------
    max_attempts:
        Total attempts including the first call (minimum 1).
    backoff_factor:
        Multiplier for successive waits: ``delay = backoff_factor ** (n-1)``.
    max_backoff_s:
        Upper bound on the computed delay in seconds.
    jitter:
        When ``True``, multiply the computed delay by a random factor in
        [0.5, 1.5] to avoid thundering-herd effects.
    retryable_exceptions:
        Exception types that trigger a retry.  All others are re-raised
        immediately.
    """

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            _logger = logger or logging.getLogger(func.__module__)
            last_exc: Optional[Exception] = None

            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except retryable_exceptions as exc:
                    last_exc = exc
                    if attempt == max_attempts:
                        _logger.error(
                            "%s failed after %d attempts: %s",
                            func.__qualname__,
                            max_attempts,
                            exc,
                        )
                        raise
                    delay = min(backoff_factor ** (attempt - 1), max_backoff_s)
                    if jitter:
                        delay *= random.uniform(0.5, 1.5)
                    _logger.warning(
                        "%s attempt %d/%d failed (%s). Retrying in %.1fs …",
                        func.__qualname__,
                        attempt,
                        max_attempts,
                        exc,
                        delay,
                    )
                    time.sleep(delay)

            # Should be unreachable, but satisfy type-checkers.
            raise last_exc  # type: ignore[misc]

        return wrapper

    return decorator


# ---------------------------------------------------------------------------
# Abstract base collector
# ---------------------------------------------------------------------------


class BaseCollector(ABC):
    """Abstract collector that every sport sub-package must extend.

    Subclasses **must** implement:

    * ``store_event``
    * ``store_odds``

    They will typically **override**:

    * ``parse_response`` — sport-specific normalisation.
    * ``fetch_schedule`` / ``fetch_event_details`` / ``fetch_odds`` — if the
      default HTTP implementation is insufficient (e.g. pagination, scraping).
    """

    # ---- class-level logger (set in __init_subclass__) ----
    logger: logging.Logger

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls.logger = logging.getLogger(f"{cls.__module__}.{cls.__qualname__}")

    # ------------------------------------------------------------------
    # Competition auto‑creation (uniform across all sports)
    # ------------------------------------------------------------------

    def _ensure_competition_id(
        self,
        sport_code: str,
        season: str,
        *,
        create_if_missing: bool = True,
    ) -> Optional[int]:
        """Return the Competition id for *sport_code* in *season*.

        When *create_if_missing* is True (default) and no matching
        Competition row exists, a new row is created automatically
        using the metadata in ``SPORT_META``.

        Returns None when *create_if_missing* is False and the
        Competition row does not exist.
        """
        meta = SPORT_META.get(sport_code)
        if meta is None:
            self.logger.error("Unknown sport_code %r — cannot resolve Competition", sport_code)
            return None

        if self.session is None:
            self.logger.warning("No session — cannot resolve Competition for %s/%s", sport_code, season)
            return None

        # Lazy import to avoid circular dependency
        from core.db_models import Competition, Sport  # type: ignore[import-untyped]

        # ---- ensure Sport row exists ----
        sport_row = self.session.query(Sport).filter_by(code=meta.code).first()
        if sport_row is None:
            if not create_if_missing:
                return None
            sport_row = Sport(
                name=meta.name,
                code=meta.code,
                country_code=meta.country_code,
                is_team_sport=meta.is_team_sport,
                is_motorsport=meta.is_motorsport,
            )
            self.session.add(sport_row)
            self.session.flush()
            self.logger.info("Auto‑created Sport row for %s (%s)", meta.code, meta.name)

        # ---- ensure Competition row exists ----
        comp_name = meta.competition_name_template.format(name=meta.name, season=season)
        comp_row = (
            self.session.query(Competition)
            .filter_by(sport_id=sport_row.id, season=season, name=comp_name)
            .first()
        )
        if comp_row is None:
            if not create_if_missing:
                return None
            comp_row = Competition(
                sport_id=sport_row.id,
                name=comp_name,
                season=season,
                status=meta.default_status,
            )
            self.session.add(comp_row)
            self.session.flush()
            self.logger.warning(
                "Auto‑created Competition row: %s/%s (id=%d)",
                meta.code, season, comp_row.id,
            )

        return comp_row.id

    def __init__(
        self,
        sport_code: Optional[str] = None,
        *,
        config: Optional[Dict[str, Any]] = None,
        config_path: Optional[str] = None,
        session: Any = None,
        odds_source: Any = None,
        **kwargs: Any,
    ) -> None:
        self.source = kwargs.pop('source', None)
        self._retry_cfg = kwargs.pop('retry_config', {}) or {}
        self.sport_code = sport_code
        self.config = config or {}
        self.config_path = config_path
        self.session = session
        self.odds_source = odds_source
        self._last_request_at: float = 0.0

        # Avoid importing requests until needed — some subclasses may
        # use scraping-only and not need the HTTP stack.
        self._session: Any = None

    # ------------------------------------------------------------------
    # Session management
    # ------------------------------------------------------------------

    def _ensure_session(self) -> Any:
        """Lazily create and return a ``requests.Session``."""
        if self._session is None:
            import requests  # deferred import

            self._session = requests.Session()
            if self.source.api_key:
                self._session.headers.setdefault(
                    "Authorization", f"Bearer {self.source.api_key}"
                )
            for key, value in self.source.headers.items():
                self._session.headers.setdefault(key, value)
            self._session.headers.setdefault("Accept", "application/json")
            self._session.headers.setdefault("User-Agent", "SportsCollector/2.0")
        return self._session

    # ------------------------------------------------------------------
    # Rate limiting
    # ------------------------------------------------------------------

    def _rate_limit(self) -> None:
        """Sleep until the next request slot is available."""
        interval = self.source.min_interval_s
        if interval <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < interval:
            time.sleep(interval - elapsed)
        self._last_request_at = time.monotonic()

    # ------------------------------------------------------------------
    # Low-level HTTP helpers
    # ------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> Any:
        """Issue an HTTP request with rate-limiting and retry.

        Returns the parsed JSON body on success.  Subclasses can override
        to add custom error handling or non-JSON responses.
        """
        import requests  # deferred import

        self._rate_limit()
        session = self._ensure_session()
        url = f"{self.source.base_url.rstrip('/')}/{path.lstrip('/')}"

        timeout = kwargs.pop("timeout", self.source.timeout_s)

        @retry(
            max_attempts=self._retry_cfg.get("max_attempts", 3),
            backoff_factor=self._retry_cfg.get("backoff_factor", 2.0),
            max_backoff_s=self._retry_cfg.get("max_backoff_s", 60.0),
            logger=self.logger,
        )
        def _do_request() -> Any:
            self.logger.debug("HTTP %s %s", method.upper(), url)
            resp = session.request(
                method=method,
                url=url,
                timeout=timeout,
                **kwargs,
            )
            resp.raise_for_status()
            # Try JSON first; fall back to raw text for scraping paths.
            try:
                return resp.json()
            except ValueError:
                return resp.text

        return _do_request()

    def _get(self, path: str, **kwargs: Any) -> Any:
        """Convenience: ``GET`` request."""
        return self._request("GET", path, **kwargs)

    def _post(self, path: str, **kwargs: Any) -> Any:
        """Convenience: ``POST`` request."""
        return self._request("POST", path, **kwargs)

    # ------------------------------------------------------------------
    # Public API — data fetching
    # ------------------------------------------------------------------

    def fetch_schedule(
        self,
        sport: str,
        season: str,
    ) -> List[Dict[str, Any]]:
        """Return a list of event summaries for *sport* in *season*.

        The default implementation calls ``GET /{sport}/schedule?season={season}``
        on the configured API source.  Subclasses override this when the
        upstream schema differs (pagination, scraping, multiple calls).

        Each returned dict should contain at least:

        * ``event_id``
        * ``event_name``
        * ``start_time`` (ISO-8601)
        * ``status``
        * ``venue``
        """
        params: Dict[str, Any] = {"season": season}
        raw = self._get(f"{sport}/schedule", params=params)
        return self.parse_response(raw, endpoint="schedule")

    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        """Return full details for a single *event_id*.

        Default: ``GET /events/{event_id}``.

        The returned dict must contain all fields listed in
        :meth:`fetch_schedule` plus:

        * ``participants`` — list of ``{"name", "type", "home"}`` dicts.
        * ``country_code`` — ISO 3166-1 alpha-2.
        * ``season``
        """
        raw = self._get(f"events/{event_id}")
        return self.parse_response(raw, endpoint="event_details")

    def fetch_odds(
        self,
        event_id: str,
        market_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return odds entries for *event_id*, optionally filtered by *market_type*.

        Default: ``GET /events/{event_id}/odds``.

        The racing-compatible schema for each entry:

        * ``event_id``
        * ``market_type`` — ``"win"``, ``"place"``, or exotics
          (``"exacta"``, ``"trifecta"``, ``"quinella"``, ``"first4"``, etc.)
        * ``market_name`` — human-readable label (``"Win"``, ``"Top 3"``, …)
        * ``selection`` — participant name or saddle-cloth / car number
        * ``odds`` — decimal odds (float)
        * ``provider`` — bookmaker or feed name
        * ``timestamp`` — ISO-8601

        Returns an empty list when no odds are available.
        """
        params: Dict[str, Any] = {}
        if market_type:
            params["market_type"] = market_type
        raw = self._get(f"events/{event_id}/odds", params=params)
        return self.parse_response(raw, endpoint="odds")

    # ------------------------------------------------------------------
    # Response normalisation
    # ------------------------------------------------------------------

    def parse_response(
        self,
        raw: Any,
        endpoint: str = "generic",
    ) -> Any:
        """Convert raw upstream payload into the platform's normalised form.

        Subclasses **must** override this for sport-specific field mapping.
        The default implementation returns *raw* unchanged (pass-through).
        """
        return raw

    # ------------------------------------------------------------------
    # Abstract storage hooks
    # ------------------------------------------------------------------

    @abstractmethod
    def store_event(self, event_data: Dict[str, Any]) -> None:
        """Persist a normalised event record.

        Implementations write to the database, a message queue, or flat files.
        """

    @abstractmethod
    def store_odds(self, odds_data: List[Dict[str, Any]]) -> None:
        """Persist a batch of normalised odds entries.

        *odds_data* is a list of dicts matching the schema described in
        :meth:`fetch_odds`.
        """

    # ------------------------------------------------------------------
    # High-level orchestration
    # ------------------------------------------------------------------

    def collect_schedule(
        self,
        sport: str,
        season: str,
        *,
        store: bool = True,
    ) -> List[Dict[str, Any]]:
        """Fetch the schedule and persist each event.

        Returns the list of normalised event dicts.
        """
        self.logger.info("Collecting %s schedule for season %s", sport, season)
        events = self.fetch_schedule(sport, season)
        self.logger.info("Fetched %d events", len(events))
        if store:
            for evt in events:
                self.store_event(evt)
        return events

    def collect_odds(
        self,
        event_id: str,
        market_type: Optional[str] = None,
        *,
        store: bool = True,
    ) -> List[Dict[str, Any]]:
        """Fetch odds for one event and persist them.

        Returns the list of normalised odds entries.
        """
        self.logger.info(
            "Collecting odds for event %s (market=%s)",
            event_id,
            market_type or "all",
        )
        odds = self.fetch_odds(event_id, market_type)
        self.logger.info("Fetched %d odds entries", len(odds))
        if store and odds:
            self.store_odds(odds)
        return odds

    # ------------------------------------------------------------------
    # Betting-specific methods
    # ------------------------------------------------------------------

    def fetch_odds_with_bookmaker_type(
        self, event_id: str, bookmaker_type_filter: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Fetch odds, optionally filtered by bookmaker type (SHARP/SQUARE).

        Subclasses override to join against the Bookmaker table and return
        only odds from sharp books (for efficient-market pricing) or square
        books (for public-bias detection).
        """
        raw = self.fetch_odds(event_id)
        if not bookmaker_type_filter:
            return raw
        return [
            e for e in raw
            if e.get("bookmaker_type", "").upper() == bookmaker_type_filter.upper()
        ]

    def calculate_overround(self, market_odds_list: List[Dict[str, Any]]) -> float:
        """Sum implied probabilities for all selections in a market.

        Standard -110 two-way market → ~1.0454 (4.54% overround / vig).
        Returns the raw sum (1.0 = perfectly efficient, >1.0 = bookmaker edge).
        """
        total = 0.0
        for entry in market_odds_list:
            odds = entry.get("odds", 1.0)
            if odds > 0:
                total += 1.0 / odds
        return round(total, 6)

    def detect_arbitrage_opportunity(
        self, event_id: str, bookmakers_list: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """Scan odds across bookmakers for risk-free arbitrage.

        An arbitrage exists when you can bet on all outcomes at different
        bookmakers and guarantee profit (sum of inverse odds < 1.0).
        Returns a list of opportunities, each with the required stakes
        per outcome and the guaranteed profit percentage.
        """
        all_odds = self.fetch_odds(event_id)
        if not all_odds:
            return []

        # Group by market_type, then find best odds per selection across bookmakers
        from collections import defaultdict
        markets: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
        for entry in all_odds:
            mt = entry.get("market_type", "WIN")
            sel = entry.get("selection", entry.get("participant_name", ""))
            if sel not in markets[mt] or entry.get("odds", 0) > markets[mt][sel].get("odds", 0):
                markets[mt][sel] = entry

        opportunities = []
        for mt, selections in markets.items():
            if len(selections) < 2:
                continue
            inv_sum = sum(1.0 / s["odds"] for s in selections.values())
            if inv_sum < 1.0:
                profit_pct = (1.0 - inv_sum) * 100
                opportunities.append({
                    "event_id": event_id,
                    "market_type": mt,
                    "inverse_sum": round(inv_sum, 6),
                    "profit_pct": round(profit_pct, 4),
                    "selections": [
                        {
                            "selection": sel,
                            "odds": s["odds"],
                            "bookmaker": s.get("bookmaker", ""),
                            "stake_fraction": round((1.0 / s["odds"]) / inv_sum, 4),
                        }
                        for sel, s in selections.items()
                    ],
                })
        return opportunities

    def identify_key_numbers(
        self, sport: str, spread: float
    ) -> Dict[str, Any]:
        """Check if *spread* crosses a key number for the sport.

        NFL: 3, 7, 10, 14, 17.  NBA: 5, 7.  MLB: run line is usually ±1.5.
        Returns whether the spread is on/off a key number and the nearest ones.
        """
        key_numbers: Dict[str, List[float]] = {
            "nfl": [3, 7, 10, 14, 17],
            "ncaaf": [3, 7, 10, 14, 17, 21],
            "nba": [5, 7],
            "mlb": [1.5],
            "nrl": [4, 6, 8, 10, 12],
            "afl": [6, 12, 18, 24, 30, 36],
        }
        keys = key_numbers.get(sport.lower(), [3, 7])
        on_key = any(abs(abs(spread) - k) < 0.5 for k in keys)
        nearest = min(keys, key=lambda k: abs(abs(spread) - k))
        return {
            "sport": sport,
            "spread": spread,
            "on_key_number": on_key,
            "nearest_key": nearest,
            "key_numbers": keys,
        }

    def track_line_movement(
        self, event_id: str, time_window_hours: float = 1.0
    ) -> List[Dict[str, Any]]:
        """Return recent line movements for an event.

        Subclasses override to query the LineMovement table or compare
        snapshots from the odds provider.  Default returns empty.
        """
        return []

    def calculate_kelly_stake(
        self,
        bankroll: float,
        edge_estimate: float,
        odds: float,
        *,
        kelly_fraction: float = 0.25,
    ) -> Dict[str, float]:
        """Optimal bet size via the Kelly Criterion.

        Full Kelly: f* = (p*b - q) / b  where b = odds-1, p = edge_estimate, q = 1-p.
        Returns the stake amount (fraction of bankroll), expected growth, and full-Kelly
        fraction for reference.
        """
        b = odds - 1.0  # net odds
        if b <= 0:
            return {"stake": 0.0, "kelly_full": 0.0, "edge": edge_estimate}

        p = edge_estimate
        q = 1.0 - p
        kelly_full = max(0.0, (p * b - q) / b)
        kelly_fractional = kelly_full * kelly_fraction
        stake = bankroll * kelly_fractional

        return {
            "stake": round(stake, 2),
            "kelly_full": round(kelly_full, 6),
            "kelly_fractional": round(kelly_fractional, 6),
            "edge": round(edge_estimate, 6),
        }

    def assess_market_efficiency(self, market_id: int) -> Dict[str, Any]:
        """Compare a market's overround to Levitt's efficiency benchmarks.

        Levitt (2004) found NFL markets have ~2% overround (efficient),
        while horse racing can exceed 20% (inefficient).  Returns the
        overround, efficiency score, and a qualitative label.
        """
        return {
            "market_id": market_id,
            "efficiency_score": None,
            "overround": None,
            "label": "not_calculated",
        }

    def detect_public_bias(self, event_id: str) -> Dict[str, Any]:
        """Favorite-longshot bias detection.

        Compares implied probabilities from sharp books (efficient) vs square
        books (public money).  If the longshot's implied probability is
        significantly higher at square books, public bias is present.
        Returns the detected bias direction and magnitude.
        """
        return {
            "event_id": event_id,
            "bias_detected": False,
            "direction": "none",
            "magnitude": 0.0,
        }


# ===========================================================================
# Abstract base scraper — web scraping companion to BaseCollector
# ===========================================================================


class BaseSportScraper(ABC):
    """Abstract web scraper for sports data not available via APIs.

    Implements patterns from the web-scraping literature:
    - Exception handling (HTTPError, URLError, AttributeError).
    - Rate limiting with configurable delay.
    - User-Agent rotation (Chapter 17).
    - Session management for cookies / auth (Chapter 13).
    - Robots.txt checking (Chapter 2).

    Subclasses **must** implement:

    * ``fetch_schedule``
    * ``fetch_event_details``
    """

    _USER_AGENTS = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Safari/605.1.15",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    ]

    # cached rate-limit config — read once from YAML
    _RATE_LIMIT_CACHE: Optional[Dict[str, float]] = None

    @classmethod
    def _load_rate_limits(cls) -> Dict[str, float]:
        """Read per‑sport rate limits from ``config/scrapers_config.yaml``."""
        if cls._RATE_LIMIT_CACHE is not None:
            return cls._RATE_LIMIT_CACHE
        try:
            import yaml
            from pathlib import Path as _Path
            path = _Path(__file__).resolve().parent.parent / "config" / "scrapers_config.yaml"
            with open(path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            cls._RATE_LIMIT_CACHE = (data.get("scrapers", {}) or {}).get("rate_limits", {})
        except Exception:
            cls._RATE_LIMIT_CACHE = {}
        return cls._RATE_LIMIT_CACHE

    def __init__(
        self,
        sport_name: str,
        base_url: str,
        *,
        rate_limit_s: float = 2.0,
        respect_robots: bool = True,
        session: Any = None,   # SQLAlchemy Session
    ):
        self.sport_name = sport_name
        self.base_url = base_url.rstrip("/")

        # wire per‑sport rate limit from config (if available)
        limits = self._load_rate_limits()
        configured = limits.get(sport_name.lower())
        if configured is not None:
            rate_limit_s = float(configured)

        self.rate_limit_s = rate_limit_s
        self.respect_robots = respect_robots
        self.session = session
        self._last_request_at: float = 0.0
        self._robots_allowed: Optional[bool] = None
        self._http_session: Any = None

    # ------------------------------------------------------------------
    # robots.txt
    # ------------------------------------------------------------------

    def _check_robots(self) -> bool:
        """Check robots.txt before scraping (Chapter 2)."""
        if not self.respect_robots:
            return True
        if self._robots_allowed is not None:
            return self._robots_allowed

        if not _SCRAPE_IMPORTS or _RobotFileParser is None:
            self._robots_allowed = True  # cannot check — proceed cautiously
            return True

        try:
            rp = _RobotFileParser()
            rp.set_url(_urljoin(self.base_url, "/robots.txt"))
            rp.read()
            ua = self._USER_AGENTS[0]
            allowed = rp.can_fetch(ua, self.base_url)
            if not allowed:
                logger.warning("robots.txt disallows scraping %s", self.base_url)
            self._robots_allowed = allowed
            return allowed
        except Exception:
            self._robots_allowed = True
            return True

    # ------------------------------------------------------------------
    # rate limiting
    # ------------------------------------------------------------------

    def _rate_limit(self):
        """Polite delay between requests (Chapter 17)."""
        elapsed = time.time() - self._last_request_at
        if elapsed < self.rate_limit_s:
            time.sleep(self.rate_limit_s - elapsed)
        self._last_request_at = time.time()

    # ------------------------------------------------------------------
    # User-Agent rotation
    # ------------------------------------------------------------------

    def _random_ua(self) -> str:
        return random.choice(self._USER_AGENTS)

    # ------------------------------------------------------------------
    # HTTP session
    # ------------------------------------------------------------------

    def _ensure_http_session(self):
        """Lazy-init requests.Session with rotating User-Agent."""
        if self._http_session is None:
            if _requests is None:
                raise RuntimeError("requests is required for BaseSportScraper")
            self._http_session = _requests.Session()
            self._http_session.headers.update({"User-Agent": self._random_ua()})

    # ------------------------------------------------------------------
    # fetch_page — the core method
    # ------------------------------------------------------------------

    def fetch_page(self, url: str, **kwargs) -> Optional[Any]:
        """Fetch and parse a URL, returning a BeautifulSoup object.

        Handles: robots.txt, rate limiting, HTTP errors, encoding detection,
        and graceful degradation when BeautifulSoup is unavailable.
        """
        if _requests is None:
            raise RuntimeError("requests is required for fetch_page")

        # robots.txt check
        if not self._check_robots():
            logger.warning("Skipping %s — blocked by robots.txt", url)
            return None

        self._rate_limit()
        self._ensure_http_session()

        try:
            resp = self._http_session.get(
                url,
                timeout=kwargs.pop("timeout", 30),
                **kwargs,
            )
            resp.raise_for_status()

            # encoding detection (Chapter 10)
            if resp.encoding is None:
                resp.encoding = "utf-8"

            # parse with BeautifulSoup if available
            if _BeautifulSoup is not None:
                return _BeautifulSoup(resp.content, "html.parser")

            # fallback: return raw response
            return resp

        except _requests.HTTPError as e:
            code = e.response.status_code if hasattr(e, "response") else "?"
            logger.error("HTTP %s for %s: %s", code, url, e)
            if code == 403:
                logger.warning("Possible IP block — consider proxy rotation")
            return None
        except _requests.ConnectionError as e:
            logger.error("Connection error for %s: %s", url, e)
            return None
        except _requests.Timeout:
            logger.error("Timeout fetching %s", url)
            return None
        except Exception as e:
            logger.error("Unexpected error fetching %s: %s", url, e)
            return None

    # ------------------------------------------------------------------
    # abstract methods
    # ------------------------------------------------------------------

    @abstractmethod
    def fetch_schedule(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """Return normalised event summaries for a date range."""
        ...

    @abstractmethod
    def fetch_event_details(self, event_id: str) -> Dict[str, Any]:
        """Return full detail for a single event."""
        ...

    # ------------------------------------------------------------------
    # helper: text extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_text(soup: Any, selector: str, default: str = "") -> str:
        """Extract text from a BeautifulSoup element, safely."""
        if soup is None or _BeautifulSoup is None:
            return default
        try:
            el = soup.select_one(selector)
            return el.get_text(strip=True) if el else default
        except Exception:
            return default

    @staticmethod
    def _safe_attr(soup: Any, selector: str, attr: str, default: str = "") -> str:
        """Extract an attribute from a BeautifulSoup element, safely."""
        if soup is None or _BeautifulSoup is None:
            return default
        try:
            el = soup.select_one(selector)
            return el.get(attr, default) if el else default
        except Exception:
            return default


# ===========================================================================
# Anti-detection helper — stealth session + honeypots + human-behaviour sim
# ===========================================================================


class AntiDetectionScraper:
    """Advanced anti-detection for odds scraping (Chapter 17).

    Techniques:
    - Realistic browser headers (Sec-Fetch-* family, Accept-Language, DNT).
    - TLS fingerprinting awareness.
    - Human-behaviour simulation (random delays, long-pause bursts).
    - Honeypot detection (CSS-hidden traps for bots).
    - Header consistency validation.

    Intended as a composable wrapper around any `requests.Session`.
    Use inside ``BaseSportScraper.__init__``:

        self._http_session = AntiDetectionScraper.create_stealth_session()

    Or call ``enhance(existing_session)`` on an already-built session.
    """

    # ------------------------------------------------------------------
    # large pool of realistic User-Agent strings
    # ------------------------------------------------------------------

    _USER_AGENTS: List[str] = [
        # Windows Chrome
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        # macOS Chrome
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        # macOS Safari
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
        # Linux Chrome
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        # Windows Firefox
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
        # Windows Edge
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0",
    ]

    # ------------------------------------------------------------------
    # session creation
    # ------------------------------------------------------------------

    @classmethod
    def create_stealth_session(cls) -> Any:
        """Build a ``requests.Session`` with full browser-emulation headers.

        Returns a session pre-configured with:
        - Randomised User-Agent.
        - Accept / Accept-Language / Accept-Encoding.
        - Sec-Fetch-* headers (modern browser fingerprint).
        - Cache-Control / Connection / DNT.
        """
        if _requests is None:
            raise RuntimeError("requests is required for AntiDetectionScraper")

        session = _requests.Session()
        cls.enhance(session)
        return session

    @classmethod
    def enhance(cls, session: Any):
        """Inject realistic browser headers into an existing ``requests.Session``."""
        session.headers.update({
            "User-Agent": random.choice(cls._USER_AGENTS),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Cache-Control": "max-age=0",
        })

    @classmethod
    def refresh_ua(cls, session: Any):
        """Rotate the User-Agent on *session* (call periodically)."""
        session.headers["User-Agent"] = random.choice(cls._USER_AGENTS)

    # ------------------------------------------------------------------
    # honeypot detection
    # ------------------------------------------------------------------

    @staticmethod
    def detect_honeypots(soup: Any) -> bool:
        """Scan a BeautifulSoup tree for CSS-hidden honeypot traps (Chapter 17).

        Honeypots are links/forms hidden via CSS that trap automated scrapers
        — a real browser would never interact with them.

        Returns True if at least one honeypot pattern is detected.
        """
        if soup is None or _BeautifulSoup is None:
            return False

        honeypot_patterns = [
            {"style": "display:none"},
            {"style": "display: none"},
            {"style": "visibility:hidden"},
            {"style": "visibility: hidden"},
            {"class": "hidden"},
            {"aria-hidden": "true"},
        ]

        for pattern in honeypot_patterns:
            if soup.find_all(attrs=pattern):
                logger.warning("Potential honeypot detected: %s", pattern)
                return True

        return False

    @staticmethod
    def extract_visible_text(soup: Any, selector: str) -> str:
        """Extract text from only *visible* elements matching *selector*.

        Skips elements with ``display:none`` / ``visibility:hidden`` styles.
        """
        if soup is None or _BeautifulSoup is None:
            return ""
        visible = soup.select(selector)
        texts = []
        for el in visible:
            style = (el.get("style") or "").lower()
            aria = (el.get("aria-hidden") or "").lower()
            if "display:none" in style or "visibility:hidden" in style or aria == "true":
                continue
            t = el.get_text(strip=True)
            if t:
                texts.append(t)
        return " ".join(texts)

    # ------------------------------------------------------------------
    # human-behaviour simulation
    # ------------------------------------------------------------------

    @staticmethod
    def simulate_human_delays():
        """Insert random delays to mimic human browsing patterns."""
        # Base delay: 0.5–3.0 seconds between "page clicks"
        delay = random.uniform(0.5, 3.0)
        time.sleep(delay)

        # 10% of the time, add a longer "reading" pause
        if random.random() < 0.10:
            time.sleep(random.uniform(3.0, 12.0))

    @staticmethod
    def simulate_scroll_delay():
        """Mimic the pause a person takes after scrolling down."""
        time.sleep(random.uniform(0.3, 1.5))

    # ------------------------------------------------------------------
    # utilities
    # ------------------------------------------------------------------

    @classmethod
    def humanised_get(
        cls, session: Any, url: str, **kwargs
    ) -> Any:
        """Perform a GET request with human-like delays + UA rotation."""
        cls.simulate_human_delays()
        cls.refresh_ua(session)
        resp = session.get(url, timeout=kwargs.pop("timeout", 30), **kwargs)
        resp.raise_for_status()
        return resp

        self.session = session
