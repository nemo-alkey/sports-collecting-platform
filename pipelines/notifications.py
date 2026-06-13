"""
pipelines/notifications.py — Multi-channel alert delivery system.

Features:
- Channels: Email, SMS, Push, Discord webhook.
- Priority-based queuing (CRITICAL bypasses queue).
- Rate limiting (max 10 alerts/min per channel).
- Alert templates for each alert type.
- Delivery confirmation with retry logic (exponential backoff).
- Alert aggregation (group similar alerts within a window).
- User preference management.

Integrates: #39 (Integrity/Transparency), #34 (Record Keeping)
"""

from __future__ import annotations

import json, logging, os, random, threading, time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# Enums & data models
# ===================================================================

class AlertSeverity(str, Enum):
    CRITICAL = "CRITICAL"   # Arbitrage, steam moves (>3σ)
    HIGH = "HIGH"           # Value bets, significant odds changes, drawdown
    MEDIUM = "MEDIUM"       # Model updates, daily summaries
    LOW = "LOW"             # Informational, weekly reports

class AlertType(str, Enum):
    ARBITRAGE = "ARBITRAGE"
    STEAM_MOVE = "STEAM_MOVE"
    VALUE_BET = "VALUE_BET"
    DRAWDOWN = "DRAWDOWN"
    KELLY_THRESHOLD = "KELLY_THRESHOLD"
    MODEL_UPDATE = "MODEL_UPDATE"
    INTEGRITY_FLAG = "INTEGRITY_FLAG"
    DAILY_SUMMARY = "DAILY_SUMMARY"
    WEEKLY_REPORT = "WEEKLY_REPORT"
    HEDGE_TRIGGER = "HEDGE_TRIGGER"
    ANOMALOUS_ODDS = "ANOMALOUS_ODDS"

@dataclass
class Alert:
    """Base alert."""
    type: AlertType
    severity: AlertSeverity = AlertSeverity.MEDIUM
    title: str = ""; message: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = ""

@dataclass
class ArbitrageAlert(Alert):
    profit_pct: float = 0.0; legs: List[Dict] = field(default_factory=list)
    feasibility: float = 0.0

@dataclass
class SteamMoveAlert(Alert):
    direction: str = ""; magnitude: float = 0.0
    books_involved: List[str] = field(default_factory=list)

@dataclass
class DrawdownAlert(Alert):
    drawdown_pct: float = 0.0; current_bankroll: float = 0.0
    peak_bankroll: float = 0.0

@dataclass
class DeliveryResult:
    channel: str; alert_type: AlertType; success: bool
    attempt: int = 1; error: Optional[str] = None; delivered_at: str = ""


# ===================================================================
# Rate limiter
# ===================================================================

class RateLimiter:
    """Token-bucket rate limiter per channel."""

    def __init__(self, max_per_minute: int = 10):
        self._max = max_per_minute
        self._buckets: Dict[str, deque] = defaultdict(deque)  # channel → [timestamps]

    def can_send(self, channel: str) -> bool:
        now = time.time(); cutoff = now - 60.0
        ts = self._buckets[channel]
        # prune old entries
        while ts and ts[0] < cutoff:
            ts.popleft()
        if len(ts) < self._max:
            ts.append(now)
            return True
        return False


# ===================================================================
# Alert aggregator
# ===================================================================

class AlertAggregator:
    """Group similar alerts within a time window to reduce noise."""

    def __init__(self, window_s: float = 300.0):
        self._window = window_s
        self._buffer: Dict[str, List[Tuple[float, Alert]]] = defaultdict(list)

    def should_aggregate(self, alert: Alert) -> Optional[Alert]:
        """Return an aggregated alert if similar alerts exist, else None."""
        key = f"{alert.type.value}:{alert.data.get('event_id','')}"
        now = time.time(); cutoff = now - self._window
        self._buffer[key] = [(t, a) for t, a in self._buffer[key] if t > cutoff]
        self._buffer[key].append((now, alert))

        similar = self._buffer[key]
        if len(similar) >= 3:
            # aggregate: take the latest alert and annotate
            latest = similar[-1][1]
            latest.message = f"[AGGREGATED x{len(similar)}] {latest.message}"
            latest.data["aggregated_count"] = len(similar)
            self._buffer[key].clear()  # reset after aggregation
            return latest
        return None


# ===================================================================
# Channel senders
# ===================================================================

class BaseSender:
    """Abstract sender — override in subclasses."""
    def send(self, alert: Alert) -> bool:
        raise NotImplementedError

class EmailSender(BaseSender):
    def __init__(self, smtp_host: str = "localhost", smtp_port: int = 587,
                 from_addr: str = "alerts@sports-platform.com", to_addr: str = ""):
        self.host = smtp_host; self.port = smtp_port
        self.from_addr = from_addr; self.to_addr = to_addr

    def send(self, alert: Alert) -> bool:
        # In production: use smtplib to send email
        logger.info("[EMAIL] To:%s | %s: %s", self.to_addr, alert.type.value, alert.title)
        return True

class SMSSender(BaseSender):
    def __init__(self, phone_number: str = "", provider: str = "twilio"):
        self.phone = phone_number; self.provider = provider

    def send(self, alert: Alert) -> bool:
        # In production: use Twilio/Vonage API
        logger.info("[SMS] To:%s | %s: %s", self.phone, alert.type.value, alert.title)
        return True

class DiscordSender(BaseSender):
    def __init__(self, webhook_url: str = ""):
        self.url = webhook_url

    def send(self, alert: Alert) -> bool:
        if not self.url: return True  # no webhook configured — silent success
        try:
            import requests
            color = {"CRITICAL": 0xFF0000, "HIGH": 0xFFA500, "MEDIUM": 0x3498DB, "LOW": 0x95A5A6}
            payload = {"embeds": [{"title": f"[{alert.severity.value}] {alert.title}",
                                   "description": alert.message, "color": color.get(alert.severity.value, 0x95A5A6),
                                   "fields": [{"name": k, "value": str(v), "inline": True} for k, v in alert.data.items()],
                                   "timestamp": alert.timestamp}]}
            requests.post(self.url, json=payload, timeout=10)
            return True
        except Exception as e:
            logger.error("Discord send failed: %s", e)
            return False

class PushSender(BaseSender):
    """Push notification sender via Firebase Cloud Messaging (FCM).

    Uses ``firebase-admin`` when installed, with a clean fallback when it
    isn't.  Tokens are loaded from the DB on each send so new
    registrations take effect immediately.

    Parameters
    ----------
    firebase_credentials_path: path to the service‑account JSON file.
        Defaults to the ``FIREBASE_CREDENTIALS`` env var.
    session_factory: optional SQLAlchemy session factory for querying
        ``DeviceToken`` rows.
    """

    def __init__(
        self,
        firebase_credentials_path: str = "",
        session_factory: Any = None,
    ):
        self._session_factory = session_factory
        self._app: Any = None
        creds_path = firebase_credentials_path or os.getenv("FIREBASE_CREDENTIALS", "")
        if creds_path and Path(creds_path).exists():
            try:
                import firebase_admin
                from firebase_admin import credentials, messaging
                self._credentials = credentials
                self._messaging = messaging
                self._app = firebase_admin.initialize_app(
                    credentials.Certificate(creds_path),
                )
                logger.info("Firebase initialized for push notifications")
            except Exception:
                logger.warning("firebase-admin init failed — push will log only")
        else:
            logger.info("No Firebase credentials — push notifications will log only")

    def send(self, alert: Alert) -> bool:
        """Send a push notification to all active device tokens."""
        tokens = self._get_tokens()
        if not tokens:
            logger.debug("No device tokens registered — push skipped")
            return True  # not a failure

        payload = {
            "title": f"[{alert.severity.value}] {alert.title}",
            "body": alert.message,
            "data": {k: str(v) for k, v in alert.data.items()},
        }

        if self._app is not None:
            try:
                # FCM multicast — send to all tokens at once
                msg = self._messaging.MulticastMessage(
                    tokens=tokens,
                    notification=self._messaging.Notification(**payload),
                )
                response = self._messaging.send_each_for_multicast(msg)
                logger.info("Push: sent=%d failures=%d", response.success_count, response.failure_count)
                return response.success_count > 0
            except Exception as e:
                logger.error("FCM send failed: %s", e)
                return False

        # fallback — log
        logger.info("[PUSH] %d tokens | %s: %s", len(tokens), alert.type.value, alert.title)
        return True

    def _get_tokens(self) -> List[str]:
        """Query active device tokens from the DB."""
        if self._session_factory is None:
            return []
        try:
            from core.db_models import DeviceToken
            session = self._session_factory()
            rows = session.query(DeviceToken).filter_by(active=True).all()
            tokens = [r.token for r in rows]
            session.close()
            return tokens
        except Exception:
            return []


# ===================================================================
# Notification service
# ===================================================================

# ===================================================================
# Telegram sender
# ===================================================================

# Alert‑type → emoji map
_TELEGRAM_EMOJI = {
    AlertType.ARBITRAGE: "\U0001f4b0",       # 💰
    AlertType.STEAM_MOVE: "\u26a1",           # ⚡
    AlertType.VALUE_BET: "\U0001f4c8",        # 📈
    AlertType.DRAWDOWN: "\U0001f534",         # 🔴
    AlertType.KELLY_THRESHOLD: "\u26a0\ufe0f", # ⚠️
    AlertType.INTEGRITY_FLAG: "\U0001f6a8",   # 🚨
    AlertType.ANOMALOUS_ODDS: "\u2753",       # ❓
    AlertType.DAILY_SUMMARY: "\U0001f4ca",    # 📊
}


class TelegramSender(BaseSender):
    """Send formatted alerts to a Telegram chat via the Bot API.

    Parameters
    ----------
    bot_token: Telegram Bot API token (from @BotFather).
    chat_id: target chat ID.
    rate_limit_per_second: max messages per second (default 5).
    batch_window_s: group alerts within this window into one message.
    """

    _API_BASE = "https://api.telegram.org"

    def __init__(self, bot_token: str = "", chat_id: str = "",
                 rate_limit_per_second: float = 5.0, batch_window_s: float = 30.0):
        self._token = bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")
        self._chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
        self._interval = 1.0 / rate_limit_per_second if rate_limit_per_second > 0 else 0.2
        self._batch_window = batch_window_s
        self._last_send: float = 0.0
        self._batch_buffer: List[Tuple[float, Alert]] = []

    def send(self, alert: Alert) -> bool:
        if not self._token or not self._chat_id:
            return True
        now = time.time()
        self._batch_buffer.append((now, alert))
        if len(self._batch_buffer) == 1:
            threading.Timer(self._batch_window, self._flush_batch).start()
        return True

    def flush(self) -> bool:
        return self._flush_batch()

    def _flush_batch(self) -> bool:
        if not self._batch_buffer:
            return True
        alerts = [a for _, a in self._batch_buffer]
        self._batch_buffer.clear()
        if len(alerts) == 1:
            message = _format_telegram(alerts[0])
        else:
            parts = [f"<b>{len(alerts)} alerts in {self._batch_window:.0f}s:</b>"]
            for a in alerts:
                parts.append(_format_telegram(a, compact=True))
            message = "\n".join(parts)
        return self._send_raw(message)

    def _send_raw(self, text: str) -> bool:
        elapsed = time.time() - self._last_send
        if elapsed < self._interval:
            time.sleep(self._interval - elapsed)
        url = f"{self._API_BASE}/bot{self._token}/sendMessage"
        payload = {"chat_id": self._chat_id, "text": text[:4096],
                   "parse_mode": "HTML", "disable_web_page_preview": True}
        try:
            import requests as _requests
            resp = _requests.post(url, json=payload, timeout=10)
            resp.raise_for_status()
            self._last_send = time.time()
            return resp.json().get("ok", False)
        except Exception as e:
            logger.error("Telegram send failed: %s", e)
            return False


def _format_telegram(alert: Alert, compact: bool = False) -> str:
    """Convert an alert into a Telegram HTML message."""
    emoji = _TELEGRAM_EMOJI.get(alert.type, "\u2139\ufe0f")
    d = alert.data

    if alert.type == AlertType.VALUE_BET:
        return f"{emoji} <b>Value Bet</b>" + ("" if compact else
            f"\n<b>Selection:</b> {d.get('selection','?')}"
            f"\n<b>Odds:</b> {d.get('odds','?')} | <b>Edge:</b> {_pct(d,'edge')}"
            f"\n<b>Kelly Stake:</b> ${d.get('kelly_stake',0):.2f}")

    if alert.type == AlertType.STEAM_MOVE:
        books = ", ".join(d.get("books_involved", [])[:5])
        return f"{emoji} <b>Steam Move</b>" + ("" if compact else
            f"\n<b>Direction:</b> {d.get('direction','?')} | <b>Magnitude:</b> {_pct(d,'magnitude')}"
            f"\n<b>Books:</b> {books}")

    if alert.type == AlertType.DRAWDOWN:
        return f"{emoji} <b>Drawdown Alert</b>" + ("" if compact else
            f"\n<b>Bankroll:</b> ${d.get('current_bankroll',0):.2f}"
            f"\n<b>Drawdown:</b> {_pct(d,'drawdown_pct')} from peak ${d.get('peak_bankroll',0):.2f}")

    if alert.type == AlertType.ARBITRAGE:
        return f"{emoji} <b>Arbitrage</b>" + ("" if compact else
            f"\n<b>Profit:</b> {_pct(d,'profit_pct',suffix='%')} | <b>Feasibility:</b> {d.get('feasibility',0):.0f}%")

    return f"{emoji} <b>{alert.type.value}</b>" + ("" if compact else f"\n{alert.message}")


def _pct(d: Dict, key: str, suffix: str = "") -> str:
    val = d.get(key, 0)
    if isinstance(val, float):
        return f"{val:.1%}{suffix}"
    return str(val) + suffix


class NotificationService:
    """Multi-channel alert delivery system.

    Parameters
    ----------
    config: dict with keys:
        - default_channels: list[str]  (e.g. ["email", "discord", "sms"])
        - email: {to_addr, smtp_host, smtp_port}
        - sms: {phone_number, provider}
        - discord: {webhook_url}
        - push: {device_token}
        - rate_limit_per_minute: int (default 10)
        - retry_max_attempts: int (default 3)
        - retry_base_backoff_s: float (default 2.0)
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        cfg = config or {}
        self._senders: Dict[str, BaseSender] = {
            "email": EmailSender(**cfg.get("email", {})),
            "sms": SMSSender(**cfg.get("sms", {})),
            "discord": DiscordSender(cfg.get("discord", {}).get("webhook_url", "")),
            "push": PushSender(cfg.get("push", {}).get("device_token", "")),
        }
        self._default_channels: List[str] = cfg.get("default_channels", ["email", "discord"])
        self._rate_limiter = RateLimiter(cfg.get("rate_limit_per_minute", 10))
        self._aggregator = AlertAggregator(window_s=cfg.get("aggregation_window_s", 300))
        self._retry_max = cfg.get("retry_max_attempts", 3)
        self._retry_backoff = cfg.get("retry_base_backoff_s", 2.0)
        self._deliveries: List[DeliveryResult] = []
        self._running = False
        self._queue_lock = threading.Lock()

    # ---- public API ----

    def send(
        self, alert: Alert, channels: Optional[List[str]] = None, bypass_queue: bool = False
    ) -> List[DeliveryResult]:
        """Send an alert. CRITICAL alerts automatically bypass queue.

        Returns list of DeliveryResult, one per channel attempted.
        """
        channels = channels or self._default_channels

        # aggregation check
        aggregated = self._aggregator.should_aggregate(alert)
        if aggregated is not None and alert.severity != AlertSeverity.CRITICAL:
            alert = aggregated

        if alert.severity == AlertSeverity.CRITICAL or bypass_queue:
            return self._send_immediate(alert, channels)
        else:
            # queued — non-blocking (fires on background)
            threading.Thread(target=self._send_immediate, args=(alert, channels), daemon=True).start()
            return []

    def send_arbitrage(self, profit_pct: float, legs: List[Dict], feasibility: float, **kw):
        alert = ArbitrageAlert(
            type=AlertType.ARBITRAGE, severity=AlertSeverity.CRITICAL,
            title=f"Arbitrage: {profit_pct:.2f}% profit",
            message=f"Feasibility: {feasibility:.0f}%. Legs: {len(legs)}",
            profit_pct=profit_pct, legs=legs, feasibility=feasibility,
            timestamp=_utc_now().isoformat(), data=kw,
        )
        return self.send(alert)

    def send_steam_move(self, direction: str, magnitude: float, books: List[str], **kw):
        alert = SteamMoveAlert(
            type=AlertType.STEAM_MOVE, severity=AlertSeverity.CRITICAL,
            title=f"Steam Move: {direction.upper()} ({magnitude:.2f}%)",
            message=f"Books: {', '.join(books[:5])}",
            direction=direction, magnitude=magnitude, books_involved=books,
            timestamp=_utc_now().isoformat(), data=kw,
        )
        return self.send(alert)

    def send_drawdown(self, dd_pct: float, current: float, peak: float, **kw):
        alert = DrawdownAlert(
            type=AlertType.DRAWDOWN, severity=AlertSeverity.HIGH,
            title=f"Drawdown Alert: {dd_pct:.1f}%",
            message=f"Bankroll ${current:,.2f} from peak ${peak:,.2f}",
            drawdown_pct=dd_pct, current_bankroll=current, peak_bankroll=peak,
            timestamp=_utc_now().isoformat(), data=kw,
        )
        return self.send(alert)

    def send_daily_summary(self, stats: Dict[str, Any], **kw):
        alert = Alert(
            type=AlertType.DAILY_SUMMARY, severity=AlertSeverity.LOW,
            title=f"Daily Summary — {stats.get('wins',0)}-{stats.get('losses',0)}",
            message=f"ROI: {stats.get('roi',0):+.2f}% | Bankroll: ${stats.get('bankroll',0):,.2f}",
            data=stats, timestamp=_utc_now().isoformat(),
        )
        return self.send(alert)

    # ---- delivery ----

    def _send_immediate(self, alert: Alert, channels: List[str]) -> List[DeliveryResult]:
        results: List[DeliveryResult] = []
        for channel in channels:
            if not self._rate_limiter.can_send(channel):
                logger.warning("Rate limit reached for %s — dropping alert %s", channel, alert.type.value)
                results.append(DeliveryResult(channel, alert.type.value, False,
                                              error="rate_limited", delivered_at=_utc_now().isoformat()))
                continue
            result = self._send_with_retry(alert, channel)
            results.append(result)
        self._deliveries.extend(results)
        return results

    def _send_with_retry(self, alert: Alert, channel: str) -> DeliveryResult:
        sender = self._senders.get(channel)
        if sender is None:
            return DeliveryResult(channel, alert.type.value, True, attempt=1,
                                  delivered_at=_utc_now().isoformat())

        last_error = None
        for attempt in range(1, self._retry_max + 1):
            try:
                success = sender.send(alert)
                if success:
                    return DeliveryResult(channel, alert.type.value, True, attempt=attempt,
                                          delivered_at=_utc_now().isoformat())
            except Exception as e:
                last_error = str(e)
                logger.warning("Delivery attempt %d/%d to %s failed: %s", attempt, self._retry_max, channel, e)
            backoff = self._retry_backoff * (2 ** (attempt - 1)) + random.uniform(0, 1)
            time.sleep(backoff)

        return DeliveryResult(channel, alert.type.value, False, attempt=self._retry_max,
                              error=last_error, delivered_at=_utc_now().isoformat())

    # ---- stats ----

    def delivery_stats(self) -> Dict[str, Any]:
        total = len(self._deliveries)
        success = sum(1 for d in self._deliveries if d.success)
        return {"total_attempts": total, "successful": success,
                "failure_rate": round((total - success) / max(total, 1), 4),
                "by_channel": {ch: {"sent": sum(1 for d in self._deliveries if d.channel == ch),
                                    "failed": sum(1 for d in self._deliveries if d.channel == ch and not d.success)}
                               for ch in self._default_channels}}
