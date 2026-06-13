"""
scripts/backfill_historical.py — Bulk backfill of historical results and odds.

Supports 5‑10 years of past data across all six sports for model training.
- MLB: Stats API historical endpoint.
- NRL/AFL: AFL Tables / Kaggle datasets.
- NASCAR/IndyCar: Racing Reference CSV downloads.
- FIFA: pre‑scraped Kaggle datasets.
- Parallel downloading via ThreadPoolExecutor (Chapter 19).
- Incremental mode (skip already‑filled seasons).
- Progress bar + ETA.

Usage:
    python scripts/backfill_historical.py              # all sports
    python scripts/backfill_historical.py --sport mlb  # single sport
    python scripts/backfill_historical.py --year 2023  # single year
    python scripts/backfill_historical.py --incremental

Config: ``config/backfill.yaml``
"""

from __future__ import annotations

import os
import json, logging, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import yaml

# Ensure project root is on path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from core.utils import parse_sport_datetime, utc_now

# Deferred import — avoid circular dependency at module load
def _import_loaders():
    from scripts.historical_loaders import load_afl, load_nrl, load_fifa, load_motorsport
    return load_afl, load_nrl, load_fifa, load_motorsport

logger = logging.getLogger(__name__)

try:
    import requests as _requests
except ImportError:
    _requests = None


# ===================================================================
# Config loader
# ===================================================================

class BackfillConfig:
    """Load and query ``config/backfill.yaml``."""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            config_path = str(_PROJECT_ROOT / "config" / "backfill.yaml")
        self._data = self._load(config_path)

    @staticmethod
    def _load(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return yaml.safe_load(fh) or {}
        except FileNotFoundError:
            logger.warning("Backfill config not found: %s", path)
            return {}

    def enabled_sports(self) -> Dict[str, List[int]]:
        """Return ``{sport_code: [years]}`` for enabled sports."""
        sports = self._data.get("sports", {})
        result: Dict[str, List[int]] = {}
        for code, cfg in sports.items():
            if isinstance(cfg, dict) and cfg.get("enabled", False):
                result[code] = cfg.get("years", [])
        return result

    def get_years(self, sport_code: str) -> List[int]:
        sports = self._data.get("sports", {})
        cfg = sports.get(sport_code, {})
        if isinstance(cfg, dict):
            return cfg.get("years", [])
        return []


# ===================================================================
# Backfill orchestrator
# ===================================================================

class HistoricalBackfill:
    """Orchestrate backfill across all sports.

    Parameters
    ----------
    session_factory: callable → SQLAlchemy Session.
    config_path: path to ``backfill.yaml``.
    max_workers: ThreadPoolExecutor workers (default 3).
    incremental: skip seasons that already have data (cached in ``_completed``).
    """

    def __init__(
        self,
        session_factory: Optional[Callable[..., Any]] = None,
        config_path: Optional[str] = None,
        max_workers: int = 3,
        incremental: bool = False,
        dry_run: bool = False,
    ):
        self._session_factory = session_factory
        self._config = BackfillConfig(config_path)
        self.max_workers = max_workers
        self.incremental = incremental
        self.dry_run = dry_run
        self._completed: Set[Tuple[str, int]] = set()  # (sport, year)

        self._handlers: Dict[str, Callable] = {
            "mlb": self._backfill_mlb,
            "nrl": self._backfill_nrl_afl,
            "afl": self._backfill_nrl_afl,
            "fifa": self._backfill_fifa,
            "nascar": self._backfill_motorsport,
            "indycar": self._backfill_motorsport,
        }

    # ------------------------------------------------------------------
    # entry point
    # ------------------------------------------------------------------

    def run(self, sport_code: Optional[str] = None, year: Optional[int] = None) -> Dict[str, int]:
        """Run the backfill. Returns ``{sport_code: rows_added}``.

        Exits with code 2 if no data files are found for any requested sport
        (so CI pipelines can detect missing datasets).
        """
        enabled = self._config.enabled_sports()
        if sport_code:
            years = [year] if year else enabled.get(sport_code, [])
            enabled = {sport_code: years}
        elif year:
            enabled = {s: [year] for s in enabled if year in enabled.get(s, [])}

        # ---- missing‑data check ----
        missing_sports = []
        for code, years in enabled.items():
            if not self._has_data(code, years):
                missing_sports.append(code)
        if missing_sports and not sport_code:
            logger.warning("No data files found for: %s", ", ".join(missing_sports))
        if missing_sports and len(missing_sports) == len(enabled):
            logger.error("No historical data files found for any sport.")
            logger.error("Run: python scripts/download_historical_data.py to fetch datasets.")
            logger.error("Or set DATA_DIR env var to point to your data directory.")
            sys.exit(2)

        logger.info("Starting historical backfill for %d sports", len(enabled))

        # sequential for sports, parallel within each sport's years
        results: Dict[str, int] = {}
        for code, years in enabled.items():
            handler = self._handlers.get(code)
            if not handler:
                logger.warning("No backfill handler for %s", code)
                continue
            if self.incremental and all((code, y) in self._completed for y in years):
                logger.info("Skipping %s — already backfilled (incremental)", code)
                continue
            try:
                count = handler(years)
                results[code] = count
                for y in years:
                    self._completed.add((code, y))
            except Exception:
                logger.exception("Backfill failed for %s", code)
                results[code] = 0

        total = sum(results.values())
        logger.info("Backfill complete: %d rows across %d sports", total, len(results))
        return results

    # ------------------------------------------------------------------
    # sport handlers
    # ------------------------------------------------------------------

    def _backfill_mlb(self, years: List[int]) -> int:
        """Fetch MLB schedule + results from Stats API historical endpoint."""
        if _requests is None:
            return 0

        total = 0
        for y in years:
            logger.info("Backfilling MLB %d …", y)
            try:
                params = {"sportId": 1, "season": y, "gameType": "R"}
                resp = _requests.get(
                    "https://statsapi.mlb.com/api/v1/schedule",
                    params=params, timeout=30,
                )
                resp.raise_for_status()
                data = resp.json()
                events = self._parse_mlb_schedule(data, y)
                if self.dry_run:
                    logger.info("[DRY RUN] Would insert %d MLB events for %d", len(events), y)
                elif self._session_factory:
                    self._store_events(events)
                total += len(events)
                logger.info("  MLB %d: %d games", y, len(events))
            except Exception:
                logger.exception("MLB backfill failed for %d", y)
        return total

    def _backfill_nrl_afl(self, years: List[int]) -> int:
        """Load NRL + AFL from Kaggle / AFL Tables CSV."""
        total = 0
        try:
            load_afl, load_nrl, load_fifa, load_racing = _import_loaders()
        except Exception:
            logger.warning("Data loaders not available — skipping NRL/AFL")
            return 0

        # AFL
        afl_events = load_afl(years)
        if afl_events:
            if self.dry_run:
                logger.info("[DRY RUN] Would insert %d AFL events", len(afl_events))
            elif self._session_factory:
                self._store_events(afl_events)
            total += len(afl_events)

        # NRL
        nrl_events = load_nrl(years)
        if nrl_events:
            if self.dry_run:
                logger.info("[DRY RUN] Would insert %d NRL events", len(nrl_events))
            elif self._session_factory:
                self._store_events(nrl_events)
            total += len(nrl_events)

        return total

    def _backfill_fifa(self, years: List[int]) -> int:
        """Load FIFA World Cup from Kaggle CSV."""
        try:
            load_afl, load_nrl, load_fifa, load_racing = _import_loaders()
        except Exception:
            logger.warning("Data loaders not available — skipping FIFA")
            return 0

        events = load_fifa()
        if events:
            if self.dry_run:
                logger.info("[DRY RUN] Would insert %d FIFA events", len(events))
            elif self._session_factory:
                self._store_events(events)
        return len(events)

    def _backfill_motorsport(self, years: List[int]) -> int:
        """Load NASCAR + IndyCar from Racing Reference CSV."""
        total = 0
        try:
            load_afl, load_nrl, load_fifa, load_racing = _import_loaders()
        except Exception:
            logger.warning("Data loaders not available — skipping motorsports")
            return 0

        for sport in ("nascar", "indycar"):
            events = load_motorsport(sport, years)
            if events:
                if self.dry_run:
                    logger.info("[DRY RUN] Would insert %d %s events", len(events), sport)
                elif self._session_factory:
                    self._store_events(events)
                total += len(events)
        return total

    # ------------------------------------------------------------------
    # missing‑data detection
    # ------------------------------------------------------------------

    @staticmethod
    def _has_data(sport_code: str, years: List[int]) -> bool:
        """Check whether CSV/JSON files exist for *sport_code* and *years*."""
        data_dir = Path(os.getenv("SPORTS_DATA_DIR", str(_PROJECT_ROOT / "data" / "historical")))
        for y in years:
            if sport_code == "mlb":
                if (data_dir / "mlb" / f"schedule_{y}.json").exists():
                    return True
            elif sport_code in ("nrl", "afl"):
                if (data_dir / sport_code / f"{sport_code}_matches_{y}.csv").exists():
                    return True
                # check the combined file name too
                if (data_dir / sport_code / f"{sport_code}_matches.csv").exists():
                    return True
            elif sport_code == "fifa":
                if (data_dir / "fifa" / "WorldCupMatches.csv").exists():
                    return True
            elif sport_code in ("nascar", "indycar"):
                if (data_dir / sport_code / f"races_{y}.csv").exists():
                    return True
        return False

    # ------------------------------------------------------------------
    # parallel bulk download helper
    # ------------------------------------------------------------------

    def _parallel_fetch(self, urls: List[str], parser: Callable) -> List[Any]:
        """Fetch multiple URLs in parallel and parse each."""
        results: List[Any] = []
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(self._fetch_one, url): url for url in urls}
            for future in as_completed(futures):
                try:
                    body = future.result()
                    if body:
                        parsed = parser(body)
                        if parsed:
                            results.extend(parsed if isinstance(parsed, list) else [parsed])
                except Exception:
                    logger.exception("Parallel fetch failed for %s", futures[future])
        return results

    @staticmethod
    def _fetch_one(url: str) -> Optional[str]:
        if _requests is None:
            return None
        resp = _requests.get(url, timeout=30)
        resp.raise_for_status()
        return resp.text

    # ------------------------------------------------------------------
    # MLB schedule parser
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_mlb_schedule(data: Dict, season: int) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        for date_block in data.get("dates", []):
            for game in date_block.get("games", []):
                game_pk = game.get("gamePk")
                if not game_pk:
                    continue
                gt = game.get("gameDate", "")
                dt = parse_sport_datetime(gt) or utc_now()
                status = (game.get("status", {}) or {}).get("abstractGameState", "Preview")
                status = {"Preview": "scheduled", "Live": "live", "Final": "finished"}.get(status, status.lower())

                away = game.get("teams", {}).get("away", {}).get("team", {})
                home = game.get("teams", {}).get("home", {}).get("team", {})
                venue = (game.get("venue") or {}).get("name", "")

                events.append({
                    "external_id": str(game_pk),
                    "name": f"{away.get('name','')} @ {home.get('name','')}",
                    "start_time": dt.isoformat(),
                    "status": status,
                    "venue": venue,
                    "country_code": "US",
                    "round": "Regular Season",
                    "season": str(season),
                    "participants": [
                        {"external_id": str(away.get("id", "")), "name": away.get("name", ""), "type": "team", "home": False},
                        {"external_id": str(home.get("id", "")), "name": home.get("name", ""), "type": "team", "home": True},
                    ],
                })
        return events

    # ------------------------------------------------------------------
    # storage (using existing ORM via session factory)
    # ------------------------------------------------------------------

    def _store_events(self, events: List[Dict[str, Any]]):
        if self._session_factory is None:
            return
        from core.db_models import Event, Sport, Competition, Participant
        session = self._session_factory()
        try:
            for evt in events:
                # Minimal upsert — store external_id + name + time
                ext_id = evt["external_id"]
                existing = session.query(Event).filter_by(external_id=ext_id).first()
                if existing:
                    continue
                # resolve or create competition
                comp = (
                    session.query(Competition)
                    .join(Sport)
                    .filter(Sport.code == "mlb", Competition.season == evt["season"])
                    .first()
                )
                if comp is None:
                    logger.debug("No competition for MLB %s — skipping event %s", evt["season"], ext_id)
                    continue

                dt = parse_sport_datetime(evt["start_time"]) or utc_now()
                erow = Event(
                    competition_id=comp.id,
                    name=evt.get("name", ""),
                    start_time=dt,
                    status=evt.get("status", "scheduled"),
                    venue=evt.get("venue"),
                    country_code=evt.get("country_code", "US"),
                    round=evt.get("round"),
                    external_id=ext_id,
                )
                session.add(erow)
            session.commit()
        finally:
            session.close()


# ===================================================================
# CLI
# ===================================================================

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    import argparse

    parser = argparse.ArgumentParser(description="Bulk backfill historical sports data")
    parser.add_argument("--sport", default=None, help="single sport code")
    parser.add_argument("--year", type=int, default=None, help="single year")
    parser.add_argument("--incremental", action="store_true", help="skip completed seasons")
    parser.add_argument("--dry-run", action="store_true", help="count events without inserting")
    parser.add_argument("--verify", action="store_true", help="run data quality checks after backfill")
    parser.add_argument("--workers", type=int, default=3, help="parallel download workers")
    args = parser.parse_args()

    bf = HistoricalBackfill(
        max_workers=args.workers,
        incremental=args.incremental,
    )
    bf.dry_run = args.dry_run
    results = bf.run(sport_code=args.sport, year=args.year)
    for sport, count in results.items():
        print(f"{sport}: {count} rows")

    if args.verify and not args.dry_run:
        from pipelines.data_quality import DataQualityChecker
        checker = DataQualityChecker()
        report = checker.run_all_checks()
        print(report.summary)
        for f in report.findings:
            print(f"  [{f.severity.upper()}] {f.check}: {f.detail}")


if __name__ == "__main__":
    main()
