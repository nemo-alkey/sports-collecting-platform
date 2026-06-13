"""
sports/afl/models.py — AFL-specific data models.

Dataclasses for AFL fixtures, match details, odds, and results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class AFLTeam:
    """Normalised team record from the config or API."""
    team_id: int
    name: str
    short_name: str
    abbreviation: str


@dataclass
class AFLPlayerStat:
    """Key stats for one player in a match."""
    player_id: int
    name: str
    goals: int = 0
    behinds: int = 0
    disposals: int = 0
    marks: int = 0
    tackles: int = 0
    hitouts: int = 0


@dataclass
class AFLMatchSummary:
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
class AFLMatchDetail(AFLMatchSummary):
    """Full match detail with scorers and stats."""
    # Score (AFL: goals = 6 pts, behinds = 1 pt)
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    home_goals: int = 0
    away_goals: int = 0
    home_behinds: int = 0
    away_behinds: int = 0
    # Quarter-by-quarter scores
    quarter_scores: List[Dict[str, Any]] = field(default_factory=list)
    # Player stats
    player_stats: List[AFLPlayerStat] = field(default_factory=list)
    # Goal kickers
    goal_kickers: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class AFLOddsEntry:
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
class AFLResult:
    """Final result of a match."""
    event_id: str
    home_team_id: int
    away_team_id: int
    home_score: int
    away_score: int
    home_goals: int
    away_goals: int
    home_behinds: int
    away_behinds: int
    winner_team_id: int = 0
    margin: int = 0
    status: str = "official"
    completed_at: Optional[str] = None
    quarter_detail: str = ""     # JSON string of quarter scores
