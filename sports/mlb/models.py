"""
sports/mlb/models.py — MLB-specific data models.

Pydantic-style dataclasses used during parsing and normalisation of MLB
Stats API and Odds API responses.  These are *not* ORM models — they are
intermediate representations that get translated to ``core.db_models``
entities before storage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Schedule / event models
# ---------------------------------------------------------------------------


@dataclass
class MLBTeam:
    """Normalised team record pulled from the config or API."""
    team_id: int
    name: str
    short_name: str
    abbreviation: str
    league: str = ""
    division: str = ""


@dataclass
class MLBPitcher:
    """Starting pitcher for one team in a game."""
    player_id: int
    full_name: str
    throws: str = ""           # R / L
    era: Optional[float] = None
    wins: int = 0
    losses: int = 0


@dataclass
class MLBGameSummary:
    """Lightweight schedule entry returned by ``fetch_schedule``."""
    game_pk: int                      # MLB Stats API game primary key
    game_date: str                    # ISO-8601 date
    home_team_id: int
    away_team_id: int
    home_team_name: str
    away_team_name: str
    venue_name: str
    status: str                       # scheduled / live / final / postponed
    game_type: str = "R"              # R=regular, P=playoff, S=spring, etc.
    double_header: str = "N"          # N / Y


@dataclass
class MLBGameDetail(MLBGameSummary):
    """Full game detail including pitchers, linescore, and box score."""
    home_pitcher: Optional[MLBPitcher] = None
    away_pitcher: Optional[MLBPitcher] = None
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    home_hits: int = 0
    away_hits: int = 0
    home_errors: int = 0
    away_errors: int = 0
    innings: List[Dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Odds models
# ---------------------------------------------------------------------------


@dataclass
class MLBOddsEntry:
    """One odds line from The Odds API (normalised).

    Maps to a ``Selection`` row.
    """
    event_id: str                    # our internal event id (game_pk as string)
    market_type: str                 # WIN / SPREAD / TOTAL
    market_name: str                 # human-readable label
    bookmaker: str                   # e.g. "draftkings", "fanduel"
    team_name: str                   # participant name
    team_external_id: str            # MLB team id
    odds: float                      # decimal odds
    line: Optional[float] = None     # run-line handicap or total line
    timestamp: Optional[str] = None  # ISO-8601


@dataclass
class MLBOddsResponse:
    """Aggregated odds for one game across multiple bookmakers."""
    game_pk: int
    markets: List[MLBOddsEntry] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Result models
# ---------------------------------------------------------------------------


@dataclass
class MLBResult:
    """Final result of a game — maps to a ``Result`` row."""
    event_id: str                    # our internal event id
    home_team_id: int
    away_team_id: int
    home_score: int
    away_score: int
    home_hits: int
    away_hits: int
    home_errors: int
    away_errors: int
    winner_team_id: int
    margin: int                      # run difference
    status: str = "official"
    completed_at: Optional[str] = None  # ISO-8601
    innings_detail: str = ""            # JSON string of per-inning scores
