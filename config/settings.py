"""
config/settings.py — Platform-wide configuration for the sports betting system.

Override any setting via environment variables with the same name.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List


def _env(name: str, default: Any) -> Any:
    return os.getenv(name, default)


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

DATABASE_URL: str = _env("DATABASE_URL", "sqlite:///sports.db")

# ---------------------------------------------------------------------------
# Bankroll & money management
# ---------------------------------------------------------------------------

DEFAULT_BANKROLL: float = float(_env("DEFAULT_BANKROLL", "10000.0"))
MAX_KELLY_FRACTION: float = float(_env("MAX_KELLY_FRACTION", "0.25"))
MIN_UNIT_SIZE_PCT: float = float(_env("MIN_UNIT_SIZE_PCT", "0.01"))    # 1% of bankroll
MAX_UNIT_SIZE_PCT: float = float(_env("MAX_UNIT_SIZE_PCT", "0.02"))    # 2% of bankroll

# ---------------------------------------------------------------------------
# Statistical significance
# ---------------------------------------------------------------------------

MIN_SAMPLE_SIZE_SIGNIFICANCE: int = int(_env("MIN_SAMPLE_SIZE_SIGNIFICANCE", "100"))
CONFIDENCE_LEVEL: float = float(_env("CONFIDENCE_LEVEL", "0.95"))

# ---------------------------------------------------------------------------
# Arbitrage
# ---------------------------------------------------------------------------

ARBITRAGE_MIN_PROFIT_PERCENTAGE: float = float(_env("ARBITRAGE_MIN_PROFIT_PERCENTAGE", "0.5"))
ARBITRAGE_MAX_STAKE_FRACTION: float = float(_env("ARBITRAGE_MAX_STAKE_FRACTION", "0.10"))

# ---------------------------------------------------------------------------
# Key numbers by sport (Concept #24)
# ---------------------------------------------------------------------------

KEY_NUMBERS_BY_SPORT: Dict[str, List[float]] = json.loads(
    _env("KEY_NUMBERS_BY_SPORT", json.dumps({
        "nfl": [3, 7, 10, 14, 17],
        "ncaaf": [3, 7, 10, 14, 17, 21],
        "nba": [5, 7],
        "mlb": [1.5],
        "nrl": [4, 6, 8, 10, 12],
        "afl": [6, 12, 18, 24, 30, 36],
        "nhl": [1.5, 2.5],
    }))
)

# ---------------------------------------------------------------------------
# Bookmaker tiers
# ---------------------------------------------------------------------------

SHARP_BOOKMAKERS: List[str] = json.loads(
    _env("SHARP_BOOKMAKERS", json.dumps(["pinnacle", "circa", "bookmaker_eu", "betcris"]))
)
SQUARE_BOOKMAKERS: List[str] = json.loads(
    _env("SQUARE_BOOKMAKERS", json.dumps(["draftkings", "fanduel", "betmgm", "caesars"]))
)

# ---------------------------------------------------------------------------
# Market efficiency benchmarks (Levitt, 2004)
# ---------------------------------------------------------------------------

EFFICIENCY_BENCHMARKS: Dict[str, float] = {
    "nfl": 0.02,       # ~2% overround — highly efficient
    "nba": 0.03,       # ~3%
    "mlb": 0.03,       # ~3%
    "nhl": 0.04,       # ~4%
    "ncaaf": 0.04,     # ~4%
    "horse_racing": 0.18,  # ~18% — inefficient
    "soccer": 0.05,    # ~5%
    "tennis": 0.04,    # ~4%
}

# ---------------------------------------------------------------------------
# Line movement detection
# ---------------------------------------------------------------------------

STEAM_MOVE_THRESHOLD_PCT: float = float(_env("STEAM_MOVE_THRESHOLD_PCT", "2.0"))
REVERSE_LINE_MOVEMENT_THRESHOLD_PCT: float = float(_env("REVERSE_LINE_MOVEMENT_THRESHOLD_PCT", "1.5"))
LINE_MOVEMENT_WINDOW_MINUTES: int = int(_env("LINE_MOVEMENT_WINDOW_MINUTES", "60"))

# ---------------------------------------------------------------------------
# Bet types allowed
# ---------------------------------------------------------------------------

ALLOWED_BET_TYPES: List[str] = json.loads(
    _env("ALLOWED_BET_TYPES", json.dumps(["STRAIGHT", "TEASER", "ARBITRAGE", "MIDDLE"]))
)

# ---------------------------------------------------------------------------
# Emotional/psychological tracking (Concept #33)
# ---------------------------------------------------------------------------

TRACK_EMOTIONAL_STATE: bool = _env("TRACK_EMOTIONAL_STATE", "true").lower() == "true"
