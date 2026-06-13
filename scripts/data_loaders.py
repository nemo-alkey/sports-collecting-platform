"""
scripts/data_loaders.py — Historical data loaders for all six sports.

Each loader reads from a local CSV / JSON dataset (Kaggle, AFL Tables,
Racing Reference) and returns a list of normalised event dicts compatible
with ``ScheduleStorage.store_events``.

All loaders degrade gracefully when data files are missing — they return
an empty list and log a clear warning.
"""

from __future__ import annotations

import csv, json, logging, os, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# dataset root — override via DATA_DIR env var
# ---------------------------------------------------------------------------
_DATA_DIR = Path(os.getenv("SPORTS_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data")))


def _resolve(path: str) -> Optional[Path]:
    """Return *path* relative to DATA_DIR, or None if missing."""
    full = _DATA_DIR / path
    if full.exists():
        return full
    logger.warning("Dataset not found: %s", full)
    return None


# ===================================================================
# AFL Tables loader
# ===================================================================

def load_afltables_csv(years: List[int]) -> List[Dict[str, Any]]:
    """Load AFL match results from AFL Tables CSV files.

    Expects: ``data/afl/afl_matches_{year}.csv`` per season.
    Columns: Date, Round, Home Team, Away Team, Home Score, Away Score, Venue.
    """
    events: List[Dict[str, Any]] = []
    for year in years:
        path = _resolve(f"afl/afl_matches_{year}.csv")
        if path is None:
            continue
        with open(path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                events.append(_afl_row_to_event(row, year))
    logger.info("AFL Tables: loaded %d events from %d seasons", len(events), len(years))
    return events


def _afl_row_to_event(row: Dict[str, str], year: int) -> Dict[str, Any]:
    home = row.get("Home Team", row.get("home_team", "")).strip()
    away = row.get("Away Team", row.get("away_team", "")).strip()
    venue = row.get("Venue", row.get("venue", "")).strip()
    home_score = int(row.get("Home Score", row.get("home_score", 0)) or 0)
    away_score = int(row.get("Away Score", row.get("away_score", 0)) or 0)
    round_name = row.get("Round", row.get("round", "")).strip()
    date_str = row.get("Date", row.get("date", ""))
    dt = _parse_date(date_str)
    return {
        "external_id": f"afl_{home.lower().replace(' ','_')}_{away.lower().replace(' ','_')}_{year}_r{round_name}",
        "name": f"{away} @ {home}",
        "start_time": (dt or datetime(year, 1, 1)).isoformat(),
        "status": "finished",
        "venue": venue,
        "country_code": "AU",
        "round": f"Round {round_name}",
        "season": str(year),
        "participants": [
            {"external_id": away.lower().replace(" ", "_"), "name": away, "type": "team", "home": False},
            {"external_id": home.lower().replace(" ", "_"), "name": home, "type": "team", "home": True},
        ],
        "score": {"home": home_score, "away": away_score},
    }


# ===================================================================
# NRL Kaggle loader
# ===================================================================

def load_nrl_kaggle(years: List[int]) -> List[Dict[str, Any]]:
    """Load NRL match data from a local Kaggle dataset.

    Expects: ``data/nrl/nrl_matches.csv`` (all seasons in one file).
    Columns: season, round, date, home_team, away_team, home_score, away_score, venue.
    """
    path = _resolve("nrl/nrl_matches.csv")
    if path is None:
        return []

    events: List[Dict[str, Any]] = []
    year_set = set(years)
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            season = int(row.get("season", row.get("Season", 0)) or 0)
            if season not in year_set:
                continue
            events.append(_nrl_row_to_event(row, season))
    logger.info("NRL Kaggle: loaded %d events from %d seasons", len(events), len(years))
    return events


def _nrl_row_to_event(row: Dict[str, str], year: int) -> Dict[str, Any]:
    home = row.get("home_team", row.get("Home Team", "")).strip()
    away = row.get("away_team", row.get("Away Team", "")).strip()
    venue = row.get("venue", row.get("Venue", "")).strip()
    home_score = int(row.get("home_score", row.get("Home Score", 0)) or 0)
    away_score = int(row.get("away_score", row.get("Away Score", 0)) or 0)
    round_name = row.get("round", row.get("Round", "")).strip()
    date_str = row.get("date", row.get("Date", ""))
    dt = _parse_date(date_str)
    return {
        "external_id": f"nrl_{home.lower().replace(' ','_')}_{away.lower().replace(' ','_')}_{year}_r{round_name}",
        "name": f"{away} @ {home}",
        "start_time": (dt or datetime(year, 1, 1)).isoformat(),
        "status": "finished",
        "venue": venue,
        "country_code": "AU",
        "round": f"Round {round_name}",
        "season": str(year),
        "participants": [
            {"external_id": away.lower().replace(" ", "_"), "name": away, "type": "team", "home": False},
            {"external_id": home.lower().replace(" ", "_"), "name": home, "type": "team", "home": True},
        ],
        "score": {"home": home_score, "away": away_score},
    }


# ===================================================================
# FIFA World Cup Kaggle loader
# ===================================================================

def load_fifa_worldcup_kaggle() -> List[Dict[str, Any]]:
    """Load FIFA World Cup results from a Kaggle dataset.

    Expects: ``data/fifa/WorldCupMatches.csv``.
    Columns: Year, Stage, Home Team Name, Away Team Name, Home Team Goals,
    Away Team Goals, Stadium, City, …
    """
    path = _resolve("fifa/WorldCupMatches.csv")
    if path is None:
        return []

    events: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            year_str = row.get("Year", "")
            if not year_str:
                continue
            try:
                year = int(float(year_str))
            except ValueError:
                continue
            events.append(_fifa_row_to_event(row, year))
    logger.info("FIFA Kaggle: loaded %d events", len(events))
    return events


def _fifa_row_to_event(row: Dict[str, str], year: int) -> Dict[str, Any]:
    home = row.get("Home Team Name", "").strip()
    away = row.get("Away Team Name", "").strip()
    venue = row.get("Stadium", row.get("City", "")).strip()
    home_score = int(row.get("Home Team Goals", 0) or 0)
    away_score = int(row.get("Away Team Goals", 0) or 0)
    stage = row.get("Stage", row.get("Round", "")).strip()
    date_str = row.get("Datetime", row.get("Date", ""))
    dt = _parse_date(date_str)
    return {
        "external_id": f"fifa_{year}_{home.lower().replace(' ','_')}_{away.lower().replace(' ','_')}",
        "name": f"{away} vs {home}",
        "start_time": (dt or datetime(year, 6, 1)).isoformat(),
        "status": "finished",
        "venue": venue,
        "country_code": row.get("Home Team Initials", "")[:3] or "",
        "round": stage,
        "season": str(year),
        "participants": [
            {"external_id": away.lower().replace(" ", "_"), "name": away, "type": "team", "home": False},
            {"external_id": home.lower().replace(" ", "_"), "name": home, "type": "team", "home": True},
        ],
        "score": {"home": home_score, "away": away_score},
    }


# ===================================================================
# Racing Reference loader (NASCAR / IndyCar)
# ===================================================================

def load_racing_reference(sport: str, years: List[int]) -> List[Dict[str, Any]]:
    """Load motorsports results from Racing Reference CSV dumps.

    Expects: ``data/{sport}/races_{year}.csv``.
    Columns: Date, Track, Laps, Winner, Pole, …
    """
    events: List[Dict[str, Any]] = []
    for year in years:
        path = _resolve(f"{sport}/races_{year}.csv")
        if path is None:
            continue
        with open(path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                events.append(_racing_row_to_event(row, sport, year))
    logger.info("Racing Reference (%s): loaded %d events from %d seasons", sport, len(events), len(years))
    return events


def _racing_row_to_event(row: Dict[str, str], sport: str, year: int) -> Dict[str, Any]:
    track = row.get("Track", row.get("track", "")).strip()
    race_name = row.get("Race", row.get("race_name", track)).strip()
    laps = int(row.get("Laps", row.get("laps", 0)) or 0)
    winner = row.get("Winner", row.get("winner", "")).strip()
    pole = row.get("Pole", row.get("pole", "")).strip()
    date_str = row.get("Date", row.get("date", ""))
    dt = _parse_date(date_str)
    cc = "US"
    return {
        "external_id": f"{sport}_{year}_{track.lower().replace(' ','_').replace('/','_')}",
        "name": race_name,
        "start_time": (dt or datetime(year, 1, 1)).isoformat(),
        "status": "finished",
        "venue": track,
        "country_code": cc,
        "round": f"Race {(row.get('Round','') or row.get('race_number','')).strip()}",
        "season": str(year),
        "scheduled_laps": laps,
        "track_type": row.get("track_type", row.get("Track Type", "")).strip(),
        "participants": [],
        "result": {"winner": winner, "pole": pole},
    }


# ===================================================================
# Helpers
# ===================================================================

def _parse_date(raw: str) -> Optional[datetime]:
    """Try common date formats."""
    if not raw or not raw.strip():
        return None
    raw = raw.strip()
    for fmt in (
        "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y", "%m/%d/%Y",
        "%d-%b-%Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d %H:%M:%S",
        "%m/%d/%y", "%d/%m/%y",
    ):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None
