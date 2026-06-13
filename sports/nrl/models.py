"""
sports/nrl/models.py — NRL-specific data models.

Dataclasses for NRL fixtures, match details, odds, and results.
These are intermediate representations translated to ``core.db_models``
before storage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class NRLTeam:
    """Normalised team record from the config or API."""
    team_id: int
    name: str
    short_name: str
    abbreviation: str


@dataclass
class NRLPlayerStat:
    """Key stats for one player in a match."""
    player_id: int
    name: str
    tries: int = 0
    goals: int = 0
    field_goals: int = 0
    tackles: int = 0
    run_metres: int = 0


@dataclass
class NRLMatchSummary:
    """Lightweight fixture entry from ``fetch_schedule``."""
    match_id: str
    round: int
    match_date: str              # ISO-8601
    home_team_id: int
    away_team_id: int
    home_team_name: str
    away_team_name: str
    venue_name: str
    status: str                  # scheduled / live / finished


@dataclass
class NRLMatchDetail(NRLMatchSummary):
    """Full match detail with scorers and stats."""
    # Score
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    home_tries: int = 0
    away_tries: int = 0
    home_goals: int = 0
    away_goals: int = 0
    home_field_goals: int = 0
    away_field_goals: int = 0
    # Player stats
    player_stats: List[NRLPlayerStat] = field(default_factory=list)
    # Scoring plays (try scorers, times)
    scoring_plays: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class NRLOddsEntry:
    """One odds line — maps to a ``Selection`` row."""
    event_id: str
    market_type: str             # WIN / SPREAD / TOTAL
    market_name: str
    bookmaker: str
    team_name: str
    team_external_id: str
    odds: float
    line: Optional[float] = None
    timestamp: Optional[str] = None


@dataclass
class NRLResult:
    """Final result of a match."""
    event_id: str
    home_team_id: int
    away_team_id: int
    home_score: int
    away_score: int
    home_tries: int
    away_tries: int
    home_goals: int
    away_goals: int
    home_field_goals: int = 0
    away_field_goals: int = 0
    winner_team_id: int = 0
    margin: int = 0
    status: str = "official"
    completed_at: Optional[str] = None
