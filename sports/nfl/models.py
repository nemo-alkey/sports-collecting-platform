"""
sports/nfl/models.py — NFL data models.
"""

from dataclasses import dataclass
from typing import Optional, List, Dict


@dataclass
class NFLTeam:
    team_id: int
    name: str
    short: str = ""
    abbr: str = ""
    conference: str = ""
    division: str = ""
    power_rating: float = 1500.0


@dataclass
class NFLGameSummary:
    game_id: str
    week: int
    season: int
    home_team: NFLTeam
    away_team: NFLTeam
    status: str
    home_score: Optional[int] = None
    away_score: Optional[int] = None


@dataclass
class NFLGameDetail:
    game_id: str
    summary: NFLGameSummary
    scoring_plays: List[Dict]
    home_stats: Dict
    away_stats: Dict
    weather: Optional[Dict] = None


@dataclass
class NFLOddsEntry:
    event_id: str
    market_type: str
    selection: str
    odds: float
    bookmaker: str
    timestamp: str
