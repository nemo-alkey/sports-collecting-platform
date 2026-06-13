"""
pipelines/sentiment_scraper.py — Public betting percentages & social sentiment scraper.

Sources: Action Network, Sports Insights, Vegas Insider, Reddit r/sportsbook,
Twitter/X (snscrape or Tweepy).

Integrates with ``analytics/sentiment_analyzer.py`` for fade signals.

Concepts: #2 (Bet Numbers, Not Drivers), #22 (Public Betting Bias)
"""

from __future__ import annotations

import json, logging, re, threading, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

from core.utils import utc_now

logger = logging.getLogger(__name__)

try:
    import requests as _requests
except ImportError:
    _requests = None

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _BeautifulSoup = None


# ===================================================================
# Data models
# ===================================================================

@dataclass
class SentimentPoint:
    """One sentiment observation for a selection at a point in time."""
    event_id: str
    selection: str
    source: str                         # "actionnetwork", "reddit", "twitter", "vegasinsider"
    public_bet_pct: float = 50.0        # % of bets on this selection
    handle_pct: float = 50.0            # % of money on this selection
    sentiment_score: float = 0.0        # −1 (negative) … 0 (neutral) … +1 (positive)
    total_bets: int = 0                 # number of bets tracked
    total_handle: float = 0.0           # total money tracked
    timestamp: str = ""


@dataclass
class FadeSignal:
    """A contrarian alert generated when public is overwhelmingly on one side."""
    event_id: str
    selection: str                      # the side being faded (public side)
    public_bet_pct: float
    fade_direction: str                 # "FADE_HOME" | "FADE_AWAY" | "FADE_OVER" | "FADE_UNDER"
    confidence: float                   # 0–1
    reason: str = ""
    detected_at: str = ""


# ===================================================================
# Source config
# ===================================================================

class SentimentSourceConfig:
    """Load source URLs from ``config/sentiment_sources.yaml``."""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent.parent / "config" / "sentiment_sources.yaml")
        self._data = self._load(config_path)

    @staticmethod
    def _load(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return yaml.safe_load(fh) or {}
        except FileNotFoundError:
            return {}

    def get_sources(self) -> List[Dict[str, Any]]:
        return self._data.get("sources", [])

    def get_reddit_subreddits(self) -> List[str]:
        return self._data.get("reddit", {}).get("subreddits", ["sportsbook"])

    def get_reddit_ua(self) -> str:
        """Return the Reddit API User‑Agent string.

        Per Reddit's API terms (https://github.com/reddit/reddit/wiki/API):
        the UA must follow the pattern ``<platform>:<app_id>:<version>
        (by /u/<username>)``.  Generic browser UAs are blocked.
        """
        return self._data.get("reddit", {}).get(
            "user_agent",
            "SportsCollector/2.0 (by /u/sports_bettor)",
        )

    def get_twitter_handles(self) -> List[str]:
        return self._data.get("twitter", {}).get("handles", [])


# ===================================================================
# Sentiment scraper
# ===================================================================

class SentimentScraper:
    """Scrape public betting percentages and social sentiment from multiple sources.

    Parameters
    ----------
    session: SQLAlchemy Session (optional, for DB writes).
    notification: optional ``NotificationService`` for fade‑signal alerts.
    config_path: path to ``sentiment_sources.yaml``.
    poll_interval_minutes: how often to scan (default 30).
    """

    def __init__(
        self,
        session: Any = None,
        notification: Any = None,
        config_path: Optional[str] = None,
        poll_interval_minutes: float = 30.0,
    ):
        self.session = session
        self.notification = notification
        self._config = SentimentSourceConfig(config_path)
        self._reddit_ua = self._config.get_reddit_ua()
        self._interval = poll_interval_minutes * 60.0
        self._data: List[SentimentPoint] = []
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5.0)

    def _poll_loop(self):
        while not self._stop.is_set():
            try:
                self.poll_all()
            except Exception:
                logger.exception("SentimentScraper poll error")
            self._stop.wait(timeout=self._interval)

    # ------------------------------------------------------------------
    # polling
    # ------------------------------------------------------------------

    def poll_all(self) -> List[SentimentPoint]:
        new_points: List[SentimentPoint] = []
        new_points.extend(self._scrape_betting_percentages())
        new_points.extend(self._scrape_reddit())
        new_points.extend(self._scrape_twitter())
        self._data.extend(new_points)
        logger.info("SentimentScraper: collected %d new data points", len(new_points))
        return new_points

    # ------------------------------------------------------------------
    # betting percentage scraping
    # ------------------------------------------------------------------

    def _scrape_betting_percentages(self) -> List[SentimentPoint]:
        points: List[SentimentPoint] = []
        sources = self._config.get_sources()
        for src in sources:
            url = src.get("url", "")
            if not url:
                continue
            try:
                points.extend(self._scrape_url(url, src.get("name", "unknown")))
            except Exception:
                logger.exception("Betting % scrape failed for %s", url)
        return points

    def _scrape_url(self, url: str, source_name: str) -> List[SentimentPoint]:
        points: List[SentimentPoint] = []
        if _requests is None or _BeautifulSoup is None:
            return points

        resp = _requests.get(url, timeout=15)
        soup = _BeautifulSoup(resp.content, "html.parser")

        # Common patterns on Action Network / Vegas Insider
        rows = soup.select(
            ".public-betting__row, .betting-trends tr, "
            ".game-odds tr, [data-public-betting]"
        )
        for row in rows:
            text = row.get_text(" ", strip=True)
            # extract percentages: "65%", "35%"
            pcts = re.findall(r"(\d+)%", text)
            if len(pcts) >= 2:
                points.append(SentimentPoint(
                    event_id="", selection="", source=source_name,
                    public_bet_pct=float(pcts[0]), handle_pct=float(pcts[1]),
                    timestamp=utc_now().isoformat(),
                ))
        return points

    # ------------------------------------------------------------------
    # Reddit r/sportsbook
    # ------------------------------------------------------------------

    def _scrape_reddit(self) -> List[SentimentPoint]:
        points: List[SentimentPoint] = []
        subs = self._config.get_reddit_subreddits()
        for subreddit in subs:
            try:
                url = f"https://old.reddit.com/r/{subreddit}/new/.json?limit=25"
                if _requests is None:
                    continue
                resp = _requests.get(url, headers={"User-Agent": self._reddit_ua}, timeout=15)
                data = resp.json()
                for post in data.get("data", {}).get("children", []):
                    title = post["data"].get("title", "")
                    body = post["data"].get("selftext", "")[:500]
                    full = f"{title} {body}".lower()

                    # simple keyword sentiment
                    positive = len(re.findall(r"(hammer|lock|smash|max bet|all.in|no.doubt)", full))
                    negative = len(re.findall(r"(fade|trap|stay.away|avoid|pass)", full))
                    sentiment = min(1.0, max(-1.0, (positive - negative) * 0.33))

                    points.append(SentimentPoint(
                        event_id="", selection="",
                        source=f"reddit/r/{subreddit}",
                        sentiment_score=sentiment,
                        timestamp=utc_now().isoformat(),
                    ))
            except Exception:
                logger.debug("Reddit scrape failed for r/%s", subreddit)
        return points

    # ------------------------------------------------------------------
    # Twitter / X
    # ------------------------------------------------------------------

    def _scrape_twitter(self) -> List[SentimentPoint]:
        # stub — would use snscrape or Tweepy in production
        return []

    # ------------------------------------------------------------------
    # query
    # ------------------------------------------------------------------

    def get_points(self, event_id: Optional[str] = None, source: Optional[str] = None) -> List[SentimentPoint]:
        data = self._data
        if event_id:
            data = [p for p in data if p.event_id == event_id]
        if source:
            data = [p for p in data if p.source == source]
        return data

    def clear(self):
        self._data.clear()
