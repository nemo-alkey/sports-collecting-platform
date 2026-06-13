"""
core/metrics.py — Prometheus instrumentation for the sports platform.

Metrics exposed:
- scrape_duration_seconds (histogram) per sport.
- odds_updates_total (counter).
- alerts_fired_total (counter).
- db_connections_active (gauge, approximate).
- events_collected_total (counter) per sport.
- pipeline_errors_total (counter).
"""

from __future__ import annotations

import threading, time
from typing import Any, Callable, Dict, Optional

try:
    from prometheus_client import (
        Counter, Gauge, Histogram, generate_latest,
        CollectorRegistry, REGISTRY,
    )
    _PROMETHEUS_AVAILABLE = True
except ImportError:
    _PROMETHEUS_AVAILABLE = False
    # stub types so code compiles without prometheus_client
    Counter = Gauge = Histogram = generate_latest = None  # type: ignore
    CollectorRegistry = REGISTRY = None  # type: ignore

import logging
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metric definitions (populated on first call if prometheus is available)
# ---------------------------------------------------------------------------

_SCRAPE_DURATION: Any = None        # Histogram
_ODDS_UPDATES: Any = None           # Counter
_ALERTS_FIRED: Any = None           # Counter
_DB_CONNECTIONS: Any = None         # Gauge
_EVENTS_COLLECTED: Any = None       # Counter
_PIPELINE_ERRORS: Any = None        # Counter

_INITIALIZED = False
_INIT_LOCK = threading.Lock()


def _ensure_metrics():
    global _INITIALIZED, _SCRAPE_DURATION, _ODDS_UPDATES, _ALERTS_FIRED, _DB_CONNECTIONS, _EVENTS_COLLECTED, _PIPELINE_ERRORS
    if not _PROMETHEUS_AVAILABLE:
        return
    if _INITIALIZED:
        return
    with _INIT_LOCK:
        if _INITIALIZED:
            return
        _SCRAPE_DURATION = Histogram(
            "scrape_duration_seconds", "Scrape duration per sport",
            ["sport"], buckets=(0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0),
        )
        _ODDS_UPDATES = Counter("odds_updates_total", "Total odds updates")
        _ALERTS_FIRED = Counter("alerts_fired_total", "Total alerts fired", ["severity"])
        _DB_CONNECTIONS = Gauge("db_connections_active", "Active DB connections (approximate)")
        _EVENTS_COLLECTED = Counter("events_collected_total", "Events collected", ["sport"])
        _PIPELINE_ERRORS = Counter("pipeline_errors_total", "Pipeline errors", ["sport", "error_type"])
        _INITIALIZED = True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def observe_scrape(sport: str, duration_s: float):
    _ensure_metrics()
    if _SCRAPE_DURATION:
        _SCRAPE_DURATION.labels(sport=sport).observe(duration_s)

def increment_odds_updates(count: int = 1):
    _ensure_metrics()
    if _ODDS_UPDATES:
        _ODDS_UPDATES.inc(count)

def increment_alerts(severity: str = "INFO"):
    _ensure_metrics()
    if _ALERTS_FIRED:
        _ALERTS_FIRED.labels(severity=severity).inc()

def set_db_connections(count: float):
    _ensure_metrics()
    if _DB_CONNECTIONS:
        _DB_CONNECTIONS.set(count)

def increment_events(sport: str, count: int = 1):
    _ensure_metrics()
    if _EVENTS_COLLECTED:
        _EVENTS_COLLECTED.labels(sport=sport).inc(count)

def increment_pipeline_errors(sport: str, error_type: str = "unknown"):
    _ensure_metrics()
    if _PIPELINE_ERRORS:
        _PIPELINE_ERRORS.labels(sport=sport, error_type=error_type).inc()

def metrics_bytes() -> bytes:
    """Return the Prometheus text format for all metrics."""
    _ensure_metrics()
    if generate_latest is not None:
        return generate_latest(REGISTRY)
    return b"# prometheus_client not installed\n"

def scrape_metrics() -> str:
    """Return metrics as a UTF-8 string (convenience)."""
    return metrics_bytes().decode("utf-8")


# ---------------------------------------------------------------------------
# Context manager for timing scrapes
# ---------------------------------------------------------------------------

class ScrapeTimer:
    """Timing context manager that records to Prometheus.

    Usage::

        with ScrapeTimer("mlb"):
            collector.fetch_schedule()
    """

    def __init__(self, sport: str):
        self.sport = sport
        self._start = 0.0

    def __enter__(self):
        self._start = time.monotonic()
        return self

    def __exit__(self, *args):
        duration = time.monotonic() - self._start
        observe_scrape(self.sport, duration)
