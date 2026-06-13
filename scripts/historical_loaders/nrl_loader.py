"""scripts/historical_loaders/nrl_loader.py — NRL Kaggle CSV parser."""
import csv, logging, os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
_DATA_ROOT = Path(os.getenv("SPORTS_DATA_DIR", "data"))


def load_nrl(years: List[int]) -> List[Dict[str, Any]]:
    """Return NRL match events from ``data/nrl/nrl_matches.csv``."""
    p = _DATA_ROOT / "nrl" / "nrl_matches.csv"
    if not p.exists():
        logger.warning("NRL data missing: %s", p)
        return []
    year_set = set(years)
    events: List[Dict[str, Any]] = []
    with open(p, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            s = int(r.get("season", r.get("Season", 0)) or 0)
            if s not in year_set:
                continue
            events.append(_row(r, s))
    logger.info("NRL: %d events from %d seasons", len(events), len(years))
    return events


def _row(r: Dict[str, str], year: int) -> Dict[str, Any]:
    h = r.get("home_team", r.get("Home Team", "")).strip()
    a = r.get("away_team", r.get("Away Team", "")).strip()
    return {
        "external_id": f"nrl_{h.lower().replace(' ','_')}_{a.lower().replace(' ','_')}_{year}_r{r.get('round','').strip()}",
        "name": f"{a} @ {h}",
        "start_time": _dt(r.get("date", "")),
        "status": "finished",
        "venue": r.get("venue", r.get("Venue", "")).strip(),
        "country_code": "AU",
        "round": f"Round {r.get('round','').strip()}",
        "season": str(year),
        "participants": [
            {"external_id": a.lower().replace(" ", "_"), "name": a, "type": "team", "home": False},
            {"external_id": h.lower().replace(" ", "_"), "name": h, "type": "team", "home": True},
        ],
        "score": {"home": int(r.get("home_score", 0) or 0), "away": int(r.get("away_score", 0) or 0)},
    }


def _dt(raw: str) -> str:
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(raw.strip(), f).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue
    return raw.strip()
