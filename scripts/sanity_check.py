"""
scripts/sanity_check.py — Manual pre‑deployment validation against live endpoints.

Tests connectivity to each external service without scraping:
- TAB NZ website (HTTP 200 check).
- The Odds API (free‑tier key: fetch one upcoming MLB game).
- OpenWeatherMap API (weather for Melbourne Cricket Ground).
- Reddit (read‑only): r/sportsbook top post title.
- Optional: Selenium scrape on a static page (--full flag).

Usage:
    python scripts/sanity_check.py                     # connectivity only
    python scripts/sanity_check.py --full              # add Selenium test
    python scripts/sanity_check.py --json              # machine‑readable output

Environment variables:
    ODDS_API_KEY          The Odds API key (free tier supported).
    OPENWEATHER_API_KEY   OpenWeatherMap API key.
"""

from __future__ import annotations

import json, logging, os, sys, time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# project root
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    name: str       # e.g. "TAB NZ connectivity"
    passed: bool
    detail: str = ""
    duration_ms: float = 0.0
    error: Optional[str] = None


# ===================================================================
# Individual checks
# ===================================================================

def _check_url(name: str, url: str, timeout: float = 15.0) -> CheckResult:
    """HTTP GET → 200 OK."""
    import requests
    t0 = time.monotonic()
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": "SportsCollector/2.0"})
        resp.raise_for_status()
        return CheckResult(name, True, f"HTTP {resp.status_code}", duration_ms=(time.monotonic() - t0) * 1000)
    except Exception as e:
        return CheckResult(name, False, error=str(e), duration_ms=(time.monotonic() - t0) * 1000)


def _check_odds_api() -> CheckResult:
    """Fetch one upcoming MLB game from The Odds API."""
    api_key = os.getenv("ODDS_API_KEY", "")
    if not api_key:
        return CheckResult("The Odds API", False, error="ODDS_API_KEY not set")

    import requests
    url = "https://api.the-odds-api.com/v4/sports/baseball_mlb/odds"
    t0 = time.monotonic()
    try:
        resp = requests.get(url, params={"apiKey": api_key, "regions": "us", "markets": "h2h", "oddsFormat": "decimal"}, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and len(data) > 0:
            game = data[0]
            home = game.get("home_team", "?")
            gid = game.get("id", "?")
            return CheckResult("The Odds API", True, f"Game {gid}: {home} — {len(data)} events available", duration_ms=(time.monotonic() - t0) * 1000)
        return CheckResult("The Odds API", False, error="Response contained no games")
    except Exception as e:
        return CheckResult("The Odds API", False, error=str(e), duration_ms=(time.monotonic() - t0) * 1000)


def _check_openweather() -> CheckResult:
    """Fetch current weather for Melbourne Cricket Ground."""
    api_key = os.getenv("OPENWEATHER_API_KEY", "")
    if not api_key:
        return CheckResult("OpenWeatherMap", False, error="OPENWEATHER_API_KEY not set")

    import requests
    # Melbourne Cricket Ground coordinates
    url = "https://api.openweathermap.org/data/3.0/onecall"
    t0 = time.monotonic()
    try:
        resp = requests.get(url, params={"lat": -37.82, "lon": 144.98, "appid": api_key, "units": "metric", "exclude": "minutely,hourly,daily"}, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        temp = data.get("current", {}).get("temp", "?")
        cond = data.get("current", {}).get("weather", [{}])[0].get("description", "?")
        return CheckResult("OpenWeatherMap", True, f"{temp}°C, {cond} @ MCG", duration_ms=(time.monotonic() - t0) * 1000)
    except Exception as e:
        return CheckResult("OpenWeatherMap", False, error=str(e), duration_ms=(time.monotonic() - t0) * 1000)


def _check_reddit() -> CheckResult:
    """Fetch top post from r/sportsbook (read‑only)."""
    import requests
    url = "https://www.reddit.com/r/sportsbook/top.json?limit=1&t=day"
    t0 = time.monotonic()
    try:
        resp = requests.get(url, headers={"User-Agent": "SportsCollector/2.0 (by /u/sports_bettor)"}, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        posts = data.get("data", {}).get("children", [])
        if posts:
            title = posts[0]["data"]["title"]
            return CheckResult("Reddit", True, f"Top post: {title[:80]}", duration_ms=(time.monotonic() - t0) * 1000)
        return CheckResult("Reddit", False, error="No posts found")
    except Exception as e:
        return CheckResult("Reddit", False, error=str(e), duration_ms=(time.monotonic() - t0) * 1000)


def _check_selenium() -> CheckResult:
    """Launch headless Chrome, navigate to example.com, check title (--full flag)."""
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except ImportError:
        return CheckResult("Selenium", False, error="selenium not installed")

    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")

    t0 = time.monotonic()
    try:
        driver = webdriver.Chrome(options=opts)
        driver.get("https://example.com")
        title = driver.title
        driver.quit()
        return CheckResult("Selenium", True, f"Page title: '{title}'", duration_ms=(time.monotonic() - t0) * 1000)
    except Exception as e:
        return CheckResult("Selenium", False, error=str(e), duration_ms=(time.monotonic() - t0) * 1000)


# ===================================================================
# Orchestrator
# ===================================================================

def run_all(*, full: bool = False) -> List[CheckResult]:
    """Run every check and return results."""
    results: List[CheckResult] = []

    # connectivity checks (no API key needed)
    results.append(_check_url("TAB NZ connectivity", "https://www.tab.co.nz/sports"))
    results.append(_check_url("MLB Stats API", "https://statsapi.mlb.com/api/v1/sports"))
    results.append(_check_url("ESPN (NFL)", "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"))

    # API‑key gated checks
    results.append(_check_odds_api())
    results.append(_check_openweather())
    results.append(_check_reddit())

    # Selenium (optional, slow)
    if full:
        results.append(_check_selenium())

    return results


# ===================================================================
# Output formatters
# ===================================================================

def _print_table(results: List[CheckResult]):
    """Print a human‑readable PASS/FAIL table."""
    GREEN = "\033[1;32m"; RED = "\033[1;31m"; YELLOW = "\033[1;33m"; RESET = "\033[0m"

    print()
    print("=" * 70)
    print("  SANITY CHECK RESULTS")
    print("=" * 70)
    print(f"  {'Check':<30} {'Status':<12} {'Detail':<30}")
    print("-" * 70)

    passed = 0; failed = 0
    for r in results:
        status = f"{GREEN}PASS{RESET}" if r.passed else f"{RED}FAIL{RESET}"
        detail = r.detail or r.error or ""
        print(f"  {r.name:<30} {status:<24} {detail[:30]:<30}")
        if r.passed: passed += 1
        else: failed += 1

    print("-" * 70)
    print(f"  {GREEN}{passed} passed{RESET}, {RED}{failed} failed{RESET}, {len(results)} total")
    print("=" * 70)
    if r.duration_ms:
        print(f"  Duration: {r.duration_ms:.0f}ms per check (avg)")

    return failed == 0


def _print_json(results: List[CheckResult]):
    """Print as JSON for machine consumption."""
    output = []
    for r in results:
        output.append({"name": r.name, "passed": r.passed, "detail": r.detail,
                       "error": r.error, "duration_ms": round(r.duration_ms)})
    print(json.dumps(output, indent=2))


# ===================================================================
# CLI
# ===================================================================

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Pre‑deployment sanity check against live endpoints")
    parser.add_argument("--full", action="store_true", help="include Selenium browser test")
    parser.add_argument("--json", action="store_true", help="machine‑readable JSON output")
    args = parser.parse_args()

    results = run_all(full=args.full)

    if args.json:
        _print_json(results)
    else:
        all_pass = _print_table(results)

    sys.exit(0 if all_pass else 1)


if __name__ == "__main__":
    main()
