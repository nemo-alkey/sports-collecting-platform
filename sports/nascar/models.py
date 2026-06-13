"""
sports/nascar/models.py — NASCAR-specific data models.

Dataclasses for race schedule, entry lists, qualifying, results, and odds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class NASCARDriver:
    """Normalised driver record from config or API."""
    driver_id: int
    name: str
    car_number: str = ""
    manufacturer: str = ""
    team: str = ""


@dataclass
class NASCARRaceSummary:
    """Lightweight schedule entry."""
    race_id: str
    race_name: str
    track_name: str
    race_date: str               # ISO-8601
    scheduled_laps: int = 0
    scheduled_distance: float = 0.0
    status: str = "scheduled"    # scheduled / live / finished / postponed
    track_type: str = ""         # oval / road / street


@dataclass
class NASCARRaceDetail(NASCARRaceSummary):
    """Full race detail with entry list, grid, practice/qualifying times."""
    entries: List[Dict[str, Any]] = field(default_factory=list)
    qualifying_results: List[Dict[str, Any]] = field(default_factory=list)
    practice_times: List[Dict[str, Any]] = field(default_factory=list)
    stage_lengths: List[int] = field(default_factory=list)  # stage 1, 2, final laps


@dataclass
class NASCAROddsEntry:
    """One odds line."""
    event_id: str
    market_type: str             # WIN / PLACE / HEAD_TO_HEAD / POLE_POSITION
    market_name: str
    bookmaker: str
    driver_name: str
    driver_external_id: str
    odds: float
    line: Optional[float] = None
    timestamp: Optional[str] = None


@dataclass
class NASCARResult:
    """Race result."""
    event_id: str
    race_name: str = ""
    # Per-driver results (list of dicts keyed by driver_id)
    finishing_order: List[Dict[str, Any]] = field(default_factory=list)
    # Each entry: {driver_id, position, status, laps_completed, laps_led, gap}
    winner_driver_id: int = 0
    cautions: int = 0
    lead_changes: int = 0
    status: str = "official"
    completed_at: Optional[str] = None
