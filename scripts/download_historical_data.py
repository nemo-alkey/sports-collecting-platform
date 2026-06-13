"""
scripts/download_historical_data.py — Download minimal historical datasets.

Fetches one season per sport from public sources:
- MLB: Retrosheet or Stats API
- NRL: Kaggle (kagglehub)
- AFL: GitHub mirror of AFL Tables
- FIFA: Kaggle World Cup dataset
- NASCAR/IndyCar: Racing Reference exports (manual download)

Usage:
    python scripts/download_historical_data.py                    # all sports, confirm
    python scripts/download_historical_data.py --sport mlb --year 2023
    python scripts/download_historical_data.py --accept-license    # skip prompt
"""

import logging, os, sys, time
from pathlib import Path
from typing import Any, Dict, List, Optional

# project root
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

DATA_DIR = _PROJECT_ROOT / "data" / "historical"

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Download helpers
# ---------------------------------------------------------------------------

def _download_file(url: str, dest: Path, description: str = "") -> bool:
    """Download *url* to *dest*.  Returns True on success."""
    import requests
    logger.info("Downloading %s → %s", description or url, dest)
    try:
        resp = requests.get(url, timeout=120, stream=True)
        resp.raise_for_status()
        dest.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk); total += len(chunk)
        mb = total / (1024 * 1024)
        logger.info("  Downloaded %.1f MB", mb)
        return True
    except Exception as e:
        logger.error("  Failed: %s", e)
        return False


def _kaggle_dataset(dataset: str, filename: str, dest: Path, description: str = "") -> bool:
    """Download a single file from Kaggle via kagglehub."""
    try:
        import kagglehub
        logger.info("Downloading Kaggle %s → %s", description or dataset, dest)
        path = kagglehub.dataset_download(dataset)
        src = Path(path) / filename
        if src.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.copy(src, dest)
            logger.info("  Saved to %s", dest)
            return True
        else:
            logger.warning("  File %s not found in dataset %s", filename, dataset)
            return False
    except ImportError:
        logger.warning("kagglehub not installed — skipping Kaggle download")
        logger.warning("Install with: pip install kagglehub")
        return False
    except Exception as e:
        logger.error("  Kaggle download failed: %s", e)
        return False


# ===================================================================
# Per-sport downloaders
# ===================================================================

def download_mlb(year: int = 2023) -> bool:
    """Fetch MLB regular-season schedule from Stats API (JSON)."""
    import requests, json
    url = f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&season={year}&gameType=R"
    dest = DATA_DIR / "mlb" / f"schedule_{year}.json"
    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "w") as f:
            json.dump(resp.json(), f)
        logger.info("MLB schedule %d saved to %s (%d dates)", year, dest, resp.json().get("totalItems", 0))
        return True
    except Exception as e:
        logger.error("MLB download failed: %s", e)
        return False


def download_nrl(year: int = 2023) -> bool:
    """Fetch NRL match data from Kaggle."""
    return _kaggle_dataset(
        dataset="jaypeedevlin/nrl-match-data",
        filename=f"nrl_{year}.csv",
        dest=DATA_DIR / "nrl" / "nrl_matches.csv",
        description=f"NRL {year}",
    )


def download_afl(year: int = 2023) -> bool:
    """Fetch AFL match data from public GitHub mirror."""
    url = "https://raw.githubusercontent.com/jimmyday12/fitzRoy/main/data-raw/afl_tables_match_results.csv"
    dest = DATA_DIR / "afl" / f"afl_matches_{year}.csv"
    return _download_file(url, dest, f"AFL {year}")


def download_fifa() -> bool:
    """Fetch FIFA World Cup dataset from Kaggle."""
    return _kaggle_dataset(
        dataset="jfjelstul/worldcup",
        filename="matches.csv",
        dest=DATA_DIR / "fifa" / "WorldCupMatches.csv",
        description="FIFA World Cup",
    )


def download_motorsport(sport: str = "nascar", year: int = 2023) -> bool:
    """Fetch NASCAR/IndyCar from Racing Reference (manual download)."""
    dest = DATA_DIR / sport / f"races_{year}.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    logger.warning("Racing Reference CSV not directly downloadable — manual download needed")
    logger.info("  Visit: https://www.racing-reference.info/race-results/%d-01/", year)
    logger.info("  Save CSV to: %s", dest)
    return True  # not a failure — user must manually download


# ===================================================================
# Main orchestrator
# ===================================================================

def download_all(year: int = 2023, *, accept_license: bool = False) -> Dict[str, bool]:
    """Download one season for every sport. Returns {sport: success}."""
    if not accept_license:
        print("=" * 60)
        print("HISTORICAL DATA DOWNLOAD")
        print("=" * 60)
        print()
        print("This script downloads public sports data from:")
        print("  - MLB Stats API (free, no license)")
        print("  - Kaggle (requires Kaggle account + API key)")
        print("  - GitHub (AFL Tables mirror, CC-BY)")
        print("  - Racing Reference (manual download)")
        print()
        resp = input("Proceed? [y/N] ").strip().lower()
        if resp != "y":
            print("Aborted.")
            return {}

    results: Dict[str, bool] = {}
    results["mlb"] = download_mlb(year)
    results["nrl"] = download_nrl(year)
    results["afl"] = download_afl(year)
    results["fifa"] = download_fifa()
    results["nascar"] = download_motorsport("nascar", year)
    results["indycar"] = download_motorsport("indycar", year)

    # summary
    print()
    print("=" * 60)
    print("DOWNLOAD SUMMARY")
    print("=" * 60)
    for sport, ok in results.items():
        print(f"  {sport:10s}: {'✓ OK' if ok else '✗ FAILED'}")
    return results


# ===================================================================
# CLI
# ===================================================================

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    import argparse

    parser = argparse.ArgumentParser(description="Download historical sports data")
    parser.add_argument("--sport", default=None, help="single sport to download (mlb, nrl, afl, fifa, nascar, indycar)")
    parser.add_argument("--year", type=int, default=2023, help="season year (default 2023)")
    parser.add_argument("--accept-license", action="store_true", help="skip confirmation prompt")
    args = parser.parse_args()

    if args.sport:
        funcs = {
            "mlb": lambda: download_mlb(args.year),
            "nrl": lambda: download_nrl(args.year),
            "afl": lambda: download_afl(args.year),
            "fifa": download_fifa,
            "nascar": lambda: download_motorsport("nascar", args.year),
            "indycar": lambda: download_motorsport("indycar", args.year),
        }
        fn = funcs.get(args.sport.lower())
        if fn is None:
            print(f"Unknown sport: {args.sport}")
            sys.exit(1)
        success = fn()
        sys.exit(0 if success else 1)
    else:
        results = download_all(year=args.year, accept_license=args.accept_license)
        failed = sum(1 for ok in results.values() if not ok)
        sys.exit(0 if failed == 0 else 2)


if __name__ == "__main__":
    main()
