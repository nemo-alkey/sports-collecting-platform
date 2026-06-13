"""sports/ufc/models.py — UFC data models."""

from dataclasses import dataclass
from typing import Optional, List, Dict
from enum import Enum


class UFCMarketType(Enum):
    WIN = "WIN"
    METHOD_OF_VICTORY = "METHOD_OF_VICTORY"
    TOTAL_ROUNDS = "TOTAL_ROUNDS"
    FIGHT_GOES_DISTANCE = "FIGHT_GOES_DISTANCE"


@dataclass
class UFCFighter:
    fighter_id: str
    name: str
    nickname: str = ""
    weight_class: str = ""
    record: str = ""             # "25-3-0"
    stance: str = ""             # "Orthodox", "Southpaw"
    height_cm: Optional[float] = None
    reach_cm: Optional[float] = None


@dataclass
class UFCEvent:
    event_id: str
    name: str
    date: str
    venue: str
    location: str
    is_ppv: bool = False
    bouts: List[Dict] = None

    def __post_init__(self):
        if self.bouts is None:
            self.bouts = []


@dataclass
class UFCBout:
    bout_id: str
    event_id: str
    fighter_a: UFCFighter
    fighter_b: UFCFighter
    weight_class: str
    scheduled_rounds: int = 3
    is_title_fight: bool = False
    is_main_event: bool = False
    winner: Optional[str] = None
    method: Optional[str] = None
    round_finished: Optional[int] = None
    time_finished: Optional[str] = None


@dataclass
class UFCOddsEntry:
    event_id: str
    bout_id: str
    fighter_name: str
    market_type: str               # WIN, METHOD_OF_VICTORY, etc.
    selection: str
    odds: float
    bookmaker: str
    timestamp: str


@dataclass
class UFCFight:
    """Flattened fight representation used by the collector pipeline."""
    event_id: str
    fighter1: str
    fighter2: str
    weight_class: str
    odds_win_1: Optional[float] = None
    odds_win_2: Optional[float] = None
    method_of_victory: Optional[Dict] = None
    total_rounds: Optional[float] = None
    result: Optional[Dict] = None
