"""
sports/fifa_worldcup/models.py — FIFA World Cup data models.

Dataclasses for group-stage matches, knockout bracket, team rosters,
player stats (goals/assists), odds, and tournament results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class WorldCupTeam:
    """Normalised team record from config or API."""
    fifa_code: str
    name: str
    group: str = ""


@dataclass
class WorldCupPlayer:
    """Player in a team roster."""
    player_id: int
    name: str
    team_fifa_code: str = ""
    position: str = ""           # GK / DEF / MID / FWD
    shirt_number: int = 0
    goals: int = 0               # accumulated in tournament
    assists: int = 0


@dataclass
class WorldCupMatchSummary:
    """Lightweight match entry from the schedule."""
    match_id: str
    round: str                   # group / round_of_32 / ... / final
    group: str = ""              # group letter for group stage
    match_date: str = ""         # ISO-8601
    home_team_code: str = ""
    away_team_code: str = ""
    home_team_name: str = ""
    away_team_name: str = ""
    venue: str = ""
    status: str = "scheduled"


@dataclass
class WorldCupMatchDetail(WorldCupMatchSummary):
    """Full match detail with lineups, stats, and score breakdown."""
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    home_halftime_score: Optional[int] = None
    away_halftime_score: Optional[int] = None
    # Penalty shootout (None if no shootout)
    home_penalties: Optional[int] = None
    away_penalties: Optional[int] = None
    # Goal events
    goals: List[Dict[str, Any]] = field(default_factory=list)
    # Each: {player_id, team_code, minute, type: "goal"/"penalty"/"own_goal"}
    # Lineups
    home_lineup: List[int] = field(default_factory=list)   # player_ids
    away_lineup: List[int] = field(default_factory=list)
    # Match stats
    home_possession: float = 0.0
    away_possession: float = 0.0


@dataclass
class WorldCupOddsEntry:
    """One odds line."""
    event_id: str
    market_type: str             # WIN / OVER_UNDER / BOTH_TEAMS_TO_SCORE
    market_name: str
    bookmaker: str
    odds: float
    selection: str               # team name or "Over" / "Under" / "Yes" / "No"
    participant_external_id: str
    line: Optional[float] = None
    timestamp: Optional[str] = None


@dataclass
class WorldCupResult:
    """Final result of a match, including penalty shootout if applicable."""
    event_id: str
    match_id: str = ""
    home_team_code: str = ""
    away_team_code: str = ""
    home_score: int = 0
    away_score: int = 0
    home_penalties: Optional[int] = None
    away_penalties: Optional[int] = None
    winner_code: str = ""        # team that advances
    stage: str = ""              # group / round_of_32 / ... / final
    status: str = "official"
    completed_at: Optional[str] = None
    goal_events: List[Dict[str, Any]] = field(default_factory=list)
