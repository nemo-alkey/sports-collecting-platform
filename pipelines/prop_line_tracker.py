"""
pipelines/prop_line_tracker.py — Player prop line movement tracker.

Tracks prop odds (strikeouts, try scorers, first goal kicker, etc.) across
sharp bookmakers and detects steam moves specific to player props.

Integrates with: pipelines/odds_updater.py (SteamMoveDetector),
pipelines/notifications.py (Telegram, etc.)
"""

from __future__ import annotations

import json, logging, threading, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# Data models
# ===================================================================

@dataclass
class PropSteamAlert:
    """A detected sharp-money move on a player prop."""
    sport: str; event_id: str; prop_type: str; player_name: str
    direction: str              # "shortened" | "drifted"
    magnitude_pct: float        # implied probability shift in %
    books_involved: List[str]
    weighted_confidence: float  # 0–1, based on bookmaker weights
    detected_at: str = ""


# ===================================================================
# Config
# ===================================================================

_PROP_SPORTS = {
    "mlb": ["Pitcher Strikeouts", "Player Hits", "Home Runs"],
    "nrl": ["Anytime Try Scorer", "Player Fantasy Points"],
    "afl": ["First Goal Kicker", "Most Goals"],
    "fifa": ["Anytime Goalscorer", "Player Assists"],
    "nascar": ["Fastest Lap", "Top 3 Finish"],
    "indycar": ["Fastest Lap", "Top 3 Finish"],
}

_BOOK_WEIGHTS = {"pinnacle": 1.5, "circa": 1.3, "bookmaker_eu": 1.2, "betcris": 1.2, "betfair_exchange": 1.5}


def _load_prop_config(path: Optional[str] = None) -> Dict[str, Any]:
    if path is None:
        path = str(Path(__file__).resolve().parent.parent / "config" / "prop_tracking.yaml")
    try:
        with open(path, "r") as f:
            data = yaml.safe_load(f) or {}
        return data.get("prop_tracking", {})
    except FileNotFoundError:
        return {}


# ===================================================================
# Prop line movement tracker
# ===================================================================

class PropLineMovementTracker:
    """Track prop odds and detect steam moves on player props.

    Parameters
    ----------
    poll_interval_s: seconds between odds snapshots (default 60).
    steam_window_s: look‑back window for steam detection (default 300).
    steam_threshold: minimum implied probability shift (default 0.015 = 1.5%).
    min_books: minimum sharp books required (default 3).
    enabled_sports: which sports to track (default all with prop definitions).
    sharp_books: bookmakers considered sharp (default from _BOOK_WEIGHTS).
    session: optional SQLAlchemy Session for DB writes.
    notification: optional NotificationService for alerts.
    """

    def __init__(
        self,
        *,
        poll_interval_s: float = 60.0,
        steam_window_s: float = 300.0,
        steam_threshold: float = 0.015,
        min_books: int = 3,
        enabled_sports: Optional[List[str]] = None,
        sharp_books: Optional[List[str]] = None,
        session: Any = None,
        notification: Any = None,
        config_path: Optional[str] = None,
    ):
        cfg = _load_prop_config(config_path)
        self.interval = cfg.get("poll_interval", poll_interval_s)
        self.window = cfg.get("steam_window", steam_window_s)
        self.threshold = cfg.get("steam_threshold", steam_threshold)
        self.min_books = cfg.get("min_books", min_books)
        self.sports = enabled_sports or cfg.get("enabled_sports", list(_PROP_SPORTS.keys()))
        self.sharp_books = sharp_books or cfg.get("bookmakers", list(_BOOK_WEIGHTS.keys()))
        self.session = session
        self.notification = notification

        # per‑prop snapshot buffer: key → [(timestamp, bookmaker, odds)]
        self._buffer: Dict[Tuple, List[Tuple[float, str, float]]] = defaultdict(list)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._alerts: List[PropSteamAlert] = []

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        if self._thread is not None:
            return
        logger.info("PropLineTracker starting (interval=%.0fs, sports=%s)", self.interval, ", ".join(self.sports))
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
                logger.exception("Prop tracker poll error")
            self._stop.wait(timeout=self.interval)

    # ------------------------------------------------------------------
    # polling
    # ------------------------------------------------------------------

    def poll_all(self):
        """Poll prop odds for all active events across enabled sports."""
        if self.session is None:
            return

        from core.db_models import Event
        active = (
            self.session.query(Event)
            .filter(Event.status.in_(["scheduled", "live"]))
            .all()
        )

        for evt in active:
            for sport in self.sports:
                for prop_type in _PROP_SPORTS.get(sport, []):
                    try:
                        self._poll_event_prop(sport, evt.external_id, prop_type)
                    except Exception:
                        pass

    def _poll_event_prop(self, sport: str, event_id: str, prop_type: str):
        """Fetch prop odds for one event from all sharp books and detect steam."""
        for bookmaker in self.sharp_books:
            # In production: call the odds provider for prop market data.
            # Stub: simulate an odds fetch.
            odds = self._fetch_prop_odds(sport, event_id, prop_type, bookmaker)
            if odds is None:
                continue
            self._store_snapshot(event_id, prop_type, odds["player_name"], bookmaker, odds["odds"])

            key = (event_id, prop_type, odds["player_name"])
            now = time.time()
            self._buffer[key].append((now, bookmaker, odds["odds"]))

            # prune old entries
            cutoff = now - self.window
            self._buffer[key] = [(t, b, o) for t, b, o in self._buffer[key] if t > cutoff]

            # detect steam
            alert = self._detect_steam(key)
            if alert:
                self._alerts.append(alert)
                self._send_alert(alert)

    # ------------------------------------------------------------------
    # steam detection
    # ------------------------------------------------------------------

    def _detect_steam(self, key: Tuple[str, str, str]) -> Optional[PropSteamAlert]:
        entries = self._buffer.get(key, [])
        if len(entries) < self.min_books:
            return None

        # only books in the sharp list
        sharp_entries = [(t, b, o) for t, b, o in entries if b in self.sharp_books]
        if len(sharp_entries) < self.min_books:
            return None

        # compute implied probability shift
        first_imp = 1.0 / sharp_entries[0][2] if sharp_entries[0][2] > 0 else 0
        last_imp = 1.0 / sharp_entries[-1][2] if sharp_entries[-1][2] > 0 else 0
        shift = abs(last_imp - first_imp)
        if shift < self.threshold:
            return None

        direction = "shortened" if last_imp > first_imp else "drifted"
        books = list({b for _, b, _ in sharp_entries})
        weight = sum(_BOOK_WEIGHTS.get(b, 1.0) for b in books) / len(books)

        return PropSteamAlert(
            sport=key[0], event_id=key[0], prop_type=key[1], player_name=key[2],
            direction=direction, magnitude_pct=round(shift * 100, 2),
            books_involved=books, weighted_confidence=round(weight, 2),
            detected_at=_utc_now().isoformat(),
        )

    # ------------------------------------------------------------------
    # storage + alerting
    # ------------------------------------------------------------------

    def _store_snapshot(self, event_id: str, prop_type: str, player_name: str, bookmaker: str, odds: float):
        if self.session is None:
            return
        try:
            from core.db_models import PropOddsSnapshot
            imp = 1.0 / odds if odds > 0 else 0
            self.session.add(PropOddsSnapshot(
                event_id=event_id, prop_type=prop_type, player_name=player_name,
                bookmaker=bookmaker, odds=odds, implied_probability=imp,
            ))
            self.session.commit()
        except Exception:
            pass

    def _send_alert(self, alert: PropSteamAlert):
        if self.notification is None:
            return
        try:
            self.notification.send(
                alert_type="PROP_STEAM",
                severity="HIGH",
                title=f"Prop Steam: {alert.player_name} ({alert.prop_type})",
                message=f"{alert.direction.upper()} | {alert.magnitude_pct:.1f}% shift | Books: {', '.join(alert.books_involved[:5])}",
                data={
                    "player": alert.player_name, "prop_type": alert.prop_type,
                    "direction": alert.direction, "magnitude": alert.magnitude_pct,
                    "books": alert.books_involved,
                },
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # stub: prop odds fetch (replace with real API calls)
    # ------------------------------------------------------------------

    def _fetch_prop_odds(self, sport: str, event_id: str, prop_type: str, bookmaker: str) -> Optional[Dict[str, Any]]:
        """Stub — in production, call The Odds API or scrape bookmaker pages."""
        # Simulate: return a random player + odds for testing
        players = {
            "Pitcher Strikeouts": "Shohei Ohtani",
            "Anytime Try Scorer": "Latrell Mitchell",
            "First Goal Kicker": "Tom Hawkins",
            "Fastest Lap": "Chase Elliott",
        }
        player = players.get(prop_type, "Player X")
        import random
        base_odds = 2.0 if prop_type in ("Pitcher Strikeouts", "Anytime Try Scorer") else 5.0
        odds = round(base_odds * (0.9 + 0.2 * random.random()), 2)
        return {"player_name": player, "odds": odds, "bookmaker": bookmaker}

    def get_alerts(self, clear: bool = False) -> List[PropSteamAlert]:
        alerts = list(self._alerts)
        if clear:
            self._alerts.clear()
        return alerts
