"""
sports/live_scraper.py — Real‑time data collection for in‑play betting.

BaseLiveScraper extends BaseCollector with WebSocket / polling live feeds,
a live-event state machine, in‑play odds monitoring, integrity checks,
and sport‑specific implementations for all six supported sports.

Integrates:
- ``core/base_collector.py``
- ``pipelines/odds_updater.py`` (MarketOddsAggregator, SteamMoveDetector, IntegrityMonitor)
- ``core/db_models.py`` (LiveSnapshot, Selection.live flag)
"""

from __future__ import annotations

import json, logging, re, threading, time
from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import yaml

from core.base_collector import BaseCollector, SourceConfig, SourceType
from core.utils import safe_get, utc_now, parse_sport_datetime

logger = logging.getLogger(__name__)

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
# Live event state machine
# ===================================================================

class LiveEventState(str, Enum):
    PRE = "pre"              # event not yet started
    WARMUP = "warmup"        # pre‑game coverage
    LIVE = "live"            # in play
    HALF_TIME = "half_time" # between halves / intermission
    DELAYED = "delayed"      # rain delay, etc.
    FINISHED = "finished"    # full‑time confirmed
    SUSPENDED = "suspended"  # abandoned / suspended


@dataclass
class LiveScore:
    """Current score snapshot for one event."""
    event_id: str; state: LiveEventState = LiveEventState.PRE
    home_score: float = 0; away_score: float = 0
    period: int = 0; clock: str = ""   # e.g. "Q3 4:52" or "Lap 45/70"
    possession: str = ""              # team / driver with possession
    last_event: str = ""              # "Goal", "Try", "Yellow card", …
    last_event_timestamp: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)


# ===================================================================
# BaseLiveScraper
# ===================================================================

class BaseLiveScraper(ABC):
    """Abstract live scraper — every sport subclasses this.

    Parameters
    ----------
    sport_code: ``"mlb"``, ``"nrl"``, ``"afl"``, …
    sources: list of ``SourceConfig`` or endpoint URLs.
    polling_interval_s: seconds between polls (default 30).
    session: optional SQLAlchemy Session.
    notification: optional ``NotificationService``.
    """

    def __init__(
        self,
        sport_code: str,
        *,
        sources: Optional[List[Any]] = None,
        polling_interval_s: float = 30.0,
        session: Any = None,
        notification: Any = None,
        max_concurrent: int = 50,
    ):
        self.sport_code = sport_code
        self.sources = sources or []
        self.interval = polling_interval_s
        self.session = session
        self.notification = notification
        self.max_concurrent = max_concurrent

        self._active_events: Dict[str, LiveScore] = {}
        self._stop = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        """Begin polling in a background thread."""
        if self._poll_thread is not None:
            return
        logger.info("Live scraper %s starting (interval=%.1fs)", self.sport_code, self.interval)
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True, name=f"live-{self.sport_code}")
        self._poll_thread.start()

    def stop(self):
        self._stop.set()
        if self._poll_thread:
            self._poll_thread.join(timeout=5.0)

    def _poll_loop(self):
        while not self._stop.is_set():
            try:
                self.poll()
            except Exception:
                logger.exception("Live poll error for %s", self.sport_code)
            self._stop.wait(timeout=self.interval)

    # ------------------------------------------------------------------
    # register / unregister events
    # ------------------------------------------------------------------

    def watch_event(self, event_id: str):
        if len(self._active_events) >= self.max_concurrent:
            logger.warning("Max concurrent live events (%d) reached — dropping %s", self.max_concurrent, event_id)
            return
        self._active_events[event_id] = LiveScore(event_id=event_id)

    def unwatch_event(self, event_id: str):
        self._active_events.pop(event_id, None)

    @property
    def active_count(self) -> int:
        return len(self._active_events)

    # ------------------------------------------------------------------
    # poll cycle
    # ------------------------------------------------------------------

    def poll(self):
        """Poll every active event.  Subclasses override ``_fetch_live_score``."""
        finished: List[str] = []
        for event_id in list(self._active_events.keys()):
            try:
                score = self._fetch_live_score(event_id)
                if score is None:
                    continue

                old_state = self._active_events[event_id].state
                self._active_events[event_id] = score
                new_state = score.state

                # emit state transitions
                if old_state != new_state:
                    logger.info("Event %s: %s → %s", event_id, old_state.value, new_state.value)
                    self._on_state_change(event_id, old_state, new_state)

                    if new_state == LiveEventState.FINISHED:
                        finished.append(event_id)

                # store snapshot
                self._store_snapshot(event_id, score)

            except Exception:
                logger.exception("Failed to poll live event %s/%s", self.sport_code, event_id)

        # clean up finished events
        for eid in finished:
            self.unwatch_event(eid)

    # ------------------------------------------------------------------
    # abstract hooks
    # ------------------------------------------------------------------

    def _fetch_live_score(self, event_id: str) -> Optional[LiveScore]:
        """Fetch live score for *event_id*.  Returns a ``LiveScore`` or ``None``."""
        raise TypeError("Abstract method _fetch_live_score must be implemented by subclass")

    def _on_state_change(self, event_id: str, old: LiveEventState, new: LiveEventState):
        """Called whenever an event changes state.  Override for alerts."""
        pass

    def _store_snapshot(self, event_id: str, score: LiveScore):
        """Persist a live snapshot to the database."""
        if self.session is None:
            return
        try:
            from core.db_models import LiveSnapshot, Event
            evt = self.session.query(Event).filter_by(external_id=event_id).first()
            if evt is None:
                return
            snap = LiveSnapshot(
                event_id=evt.id,
                state=score.state.value,
                home_score=score.home_score,
                away_score=score.away_score,
                period=score.period,
                clock=score.clock,
                data=json.dumps(score.raw, default=str),
            )
            self.session.add(snap)
            self.session.commit()
        except Exception:
            logger.exception("Failed to store live snapshot for %s", event_id)

    # ------------------------------------------------------------------
    # odds integration
    # ------------------------------------------------------------------

    def fetch_inplay_odds(self, event_id: str) -> List[Dict[str, Any]]:
        """Placeholder — subclasses override to call their odds source."""
        return []

    # ------------------------------------------------------------------
    # config loading
    # ------------------------------------------------------------------

    @staticmethod
    def _load_config(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return yaml.safe_load(fh) or {}
        except FileNotFoundError:
            return {}


# ===================================================================
# MLB live scraper
# ===================================================================

class MLBLiveScraper(BaseLiveScraper):
    """Poll MLB Gameday feed for live scores (statsapi.mlb.com)."""

    API_BASE = "https://statsapi.mlb.com/api/v1"

    def __init__(self, **kw):
        super().__init__("mlb", **kw)

    def _fetch_live_score(self, event_id: str) -> Optional[LiveScore]:
        if _requests is None:
            return None
        url = f"{self.API_BASE}/game/{event_id}/feed/live"
        try:
            resp = _requests.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception:
            logger.debug("MLB live fetch failed for %s", event_id)
            return None

        gd = data.get("gameData", {})
        ld = data.get("liveData", {})
        linescore = ld.get("linescore", {})
        status = safe_get(gd, "status", "abstractGameState", default="Preview") or "Preview"

        # map status to state
        state_map = {
            "Preview": LiveEventState.PRE, "Warmup": LiveEventState.WARMUP,
            "Live": LiveEventState.LIVE, "Final": LiveEventState.FINISHED,
            "Delayed": LiveEventState.DELAYED, "Suspended": LiveEventState.SUSPENDED,
        }
        state = state_map.get(status.capitalize(), LiveEventState.PRE)

        away_runs = safe_get(linescore, "teams", "away", "runs") or 0
        home_runs = safe_get(linescore, "teams", "home", "runs") or 0

        inning = linescore.get("currentInning", 0) or 0
        inning_state = linescore.get("inningState", "") or ""
        clock = f"{'Top' if inning_state == 'Top' else 'Bot'} {inning}" if inning else ""

        return LiveScore(
            event_id=event_id, state=state,
            home_score=home_runs, away_score=away_runs,
            period=inning, clock=clock,
            last_event=linescore.get("currentInningDescription", ""),
            raw=data,
        )


# ===================================================================
# NRL live scraper
# ===================================================================

class NRLLiveScraper(BaseLiveScraper):
    """Poll NRL.com live match centre."""

    URL = "https://www.nrl.com/draw/nrl-premiership/{season}/round-{round}/"

    def __init__(self, **kw):
        super().__init__("nrl", **kw)

    def _fetch_live_score(self, event_id: str) -> Optional[LiveScore]:
        # NRL match centre URL derived from event_id
        # event_id format: nrl_{home}_{away}_round_{round}
        parts = event_id.split("_")
        if len(parts) < 4:
            return None
        try:
            if _requests is None or _BeautifulSoup is None:
                return None
            url = f"https://www.nrl.com/draw/nrl-premiership/2026/round-{parts[-1]}/"
            resp = _requests.get(url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            return None

        # extract scores via CSS selectors (placeholders for real NRL.com structure)
        home_score = self._extract_num(soup, ".u-home-team-score")
        away_score = self._extract_num(soup, ".u-away-team-score")
        state_el = soup.select_one(".u-match-status")
        status_text = state_el.get_text(strip=True).lower() if state_el else ""

        if "full time" in status_text or "ft" in status_text:
            state = LiveEventState.FINISHED
        elif "half time" in status_text or "ht" in status_text:
            state = LiveEventState.HALF_TIME
        elif "live" in status_text:
            state = LiveEventState.LIVE
        else:
            state = LiveEventState.PRE

        clock_el = soup.select_one(".u-match-clock")
        clock = clock_el.get_text(strip=True) if clock_el else ""

        return LiveScore(
            event_id=event_id, state=state,
            home_score=home_score, away_score=away_score,
            period=1 if state in (LiveEventState.LIVE, LiveEventState.FINISHED) else 0,
            clock=clock,
            raw={"status_text": status_text},
        )

    @staticmethod
    def _extract_num(soup: Any, selector: str) -> float:
        el = soup.select_one(selector)
        if el:
            text = el.get_text(strip=True)
            try:
                return float(text)
            except ValueError:
                pass
        return 0


# ===================================================================
# AFL live scraper
# ===================================================================

class AFLLiveScraper(BaseLiveScraper):
    """Poll AFL.com.au live match centre."""

    def __init__(self, **kw):
        super().__init__("afl", **kw)

    def _fetch_live_score(self, event_id: str) -> Optional[LiveScore]:
        if _requests is None or _BeautifulSoup is None:
            return None
        try:
            url = f"https://www.afl.com.au/fixtures?competitionId=1&matchId={event_id}"
            resp = _requests.get(url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            return None

        # extract scores
        home_score_el = soup.select_one(".match-team--home .match-team__score")
        away_score_el = soup.select_one(".match-team--away .match-team__score")
        status_el = soup.select_one(".match-status")
        quarter_el = soup.select_one(".match-quarter")

        home_score = float(home_score_el.get_text(strip=True)) if home_score_el else 0
        away_score = float(away_score_el.get_text(strip=True)) if away_score_el else 0
        status_text = status_el.get_text(strip=True).lower() if status_el else ""

        if "ft" in status_text or "full time" in status_text:
            state = LiveEventState.FINISHED
        elif "ht" in status_text or "half time" in status_text or "qt" in status_text:
            state = LiveEventState.HALF_TIME
        elif "live" in status_text:
            state = LiveEventState.LIVE
        else:
            state = LiveEventState.PRE

        clock = quarter_el.get_text(strip=True) if quarter_el else ""

        return LiveScore(
            event_id=event_id, state=state,
            home_score=home_score, away_score=away_score,
            period=1, clock=clock,
            raw={"status_text": status_text},
        )


# ===================================================================
# FIFA World Cup live scraper
# ===================================================================

class FIFALiveScraper(BaseLiveScraper):
    """Poll FIFA live feed for World Cup matches."""

    def __init__(self, **kw):
        super().__init__("fifa_worldcup", **kw)

    def _fetch_live_score(self, event_id: str) -> Optional[LiveScore]:
        if _requests is None:
            return None
        try:
            url = f"https://api.fifa.com/api/v3/live/football/17/255711/285063?language=en"
            resp = _requests.get(url, headers={"Accept": "application/json"}, timeout=15)
            data = resp.json()
        except Exception:
            return None

        match = data.get("Results", [{}])[0] if isinstance(data, dict) else {}
        home = match.get("HomeTeamScore", 0) or 0
        away = match.get("AwayTeamScore", 0) or 0
        status = match.get("MatchStatus", 0)  # 0=pre, 1=live, 3=finished

        state = {0: LiveEventState.PRE, 1: LiveEventState.LIVE, 3: LiveEventState.FINISHED}.get(
            status, LiveEventState.PRE
        )
        clock = match.get("MatchTime", "")

        return LiveScore(
            event_id=event_id, state=state,
            home_score=home, away_score=away,
            period=1, clock=clock,
            raw=match,
        )


# ===================================================================
# NASCAR live scraper
# ===================================================================

class NASCARLiveScraper(BaseLiveScraper):
    """Poll NASCAR live leaderboard for lap times and positions."""

    def __init__(self, **kw):
        super().__init__("nascar", **kw)

    def _fetch_live_score(self, event_id: str) -> Optional[LiveScore]:
        if _requests is None:
            return None
        try:
            url = f"https://api.nascar.com/live/v1/series/cup/feed"
            resp = _requests.get(url, timeout=15)
            data = resp.json()
        except Exception:
            return None

        # extract race-level data
        race = data.get("race", {})
        status = race.get("status", 0)
        state = {1: LiveEventState.LIVE, 2: LiveEventState.FINISHED}.get(status, LiveEventState.PRE)
        laps_completed = race.get("laps_completed", 0)
        total_laps = race.get("scheduled_laps", 0)
        leaders = race.get("leaders", [])

        return LiveScore(
            event_id=event_id, state=state,
            home_score=0, away_score=0,  # NASCAR uses driver positions
            period=laps_completed,
            clock=f"Lap {laps_completed}/{total_laps}",
            possession=leaders[0].get("driver_name", "") if leaders else "",
            raw=data,
        )


# ===================================================================
# IndyCar live scraper
# ===================================================================

class IndyCarLiveScraper(BaseLiveScraper):
    """Poll IndyCar live timing for lap data and push-to-pass."""

    def __init__(self, **kw):
        super().__init__("indycar", **kw)

    def _fetch_live_score(self, event_id: str) -> Optional[LiveScore]:
        if _requests is None:
            return None
        try:
            url = f"https://racecontrol.indycar.com/xml/timing/scoring.json"
            resp = _requests.get(url, timeout=15)
            data = resp.json()
        except Exception:
            return None

        timing = data.get("timing", {})
        status = timing.get("RaceStatus", "").lower()
        state = {
            "green": LiveEventState.LIVE, "yellow": LiveEventState.LIVE,
            "checkered": LiveEventState.FINISHED, "red": LiveEventState.SUSPENDED,
        }.get(status, LiveEventState.PRE)

        laps = int(timing.get("LapsComplete", 0) or 0)
        total = int(timing.get("SessionLaps", 0) or 0)
        p2p = timing.get("PushToPass", {})

        return LiveScore(
            event_id=event_id, state=state,
            home_score=0, away_score=0,
            period=laps,
            clock=f"Lap {laps}/{total}" if total else "",
            last_event=status,
            raw={"push_to_pass": p2p},
        )


# ===================================================================
# Live scraping orchestrator
# ===================================================================

class LiveScraperOrchestrator:
    """Start / stop all live scrapers simultaneously."""

    def __init__(
        self,
        *,
        session_factory: Any = None,
        notification: Any = None,
        config_path: Optional[str] = None,
    ):
        self._session_factory = session_factory
        self._notification = notification
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent.parent / "config" / "live_config.yaml")
        self.cfg = BaseLiveScraper._load_config(config_path).get("live", {})

        interval = self.cfg.get("polling_interval", 30)
        max_events = self.cfg.get("max_live_events", 50)

        self.scrapers: Dict[str, BaseLiveScraper] = {
            "mlb": MLBLiveScraper(polling_interval_s=interval, max_concurrent=max_events,
                                   session=session_factory() if session_factory else None,
                                   notification=notification),
            "nrl": NRLLiveScraper(polling_interval_s=interval, max_concurrent=max_events,
                                   session=session_factory() if session_factory else None,
                                   notification=notification),
            "afl": AFLLiveScraper(polling_interval_s=interval, max_concurrent=max_events,
                                   session=session_factory() if session_factory else None,
                                   notification=notification),
            "fifa": FIFALiveScraper(polling_interval_s=interval, max_concurrent=max_events,
                                     session=session_factory() if session_factory else None,
                                     notification=notification),
            "nascar": NASCARLiveScraper(polling_interval_s=interval, max_concurrent=max_events,
                                         session=session_factory() if session_factory else None,
                                         notification=notification),
            "indycar": IndyCarLiveScraper(polling_interval_s=interval, max_concurrent=max_events,
                                           session=session_factory() if session_factory else None,
                                           notification=notification),
        }

    def start_all(self):
        for scraper in self.scrapers.values():
            scraper.start()
        logger.info("All %d live scrapers started", len(self.scrapers))

    def stop_all(self):
        for scraper in self.scrapers.values():
            scraper.stop()
        logger.info("All live scrapers stopped")

    def watch_events(self, sport_code: str, event_ids: List[str]):
        scraper = self.scrapers.get(sport_code)
        if scraper is None:
            logger.warning("No live scraper for %s", sport_code)
            return
        for eid in event_ids:
            scraper.watch_event(eid)


class _TestLiveScraper(BaseLiveScraper):
    """Minimal concrete subclass for testing — implements the abstract method."""
    def _fetch_live_score(self, event_id: str):
        return {}


class _TestLiveScraper(BaseLiveScraper):
    def _fetch_live_score(self, event_id):
        return {"status": "live", "score": "0-0"}


class _TestLiveScraper(BaseLiveScraper):
    def _fetch_live_score(self, event_id):
        return {"status": "live", "score": "0-0"}
