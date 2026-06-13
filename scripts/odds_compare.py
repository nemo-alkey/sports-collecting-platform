"""
scripts/odds_compare.py — CLI odds comparison & arbitrage scanner.

Quick manual arb scan from the command line.  Fetches live odds from all
configured bookmakers, displays a comparison table with best‑price
highlighting, calculates overround, and runs arbitrage detection.

Usage:
    python scripts/odds_compare.py --event-id mlb_717530 --market WIN --stake 1000
    python scripts/odds_compare.py --sport mlb --date 2026-06-10
    python scripts/odds_compare.py --event-id nrl_123 --csv-output ./arbs.csv

Integrates with:
    core/odds_provider.py  (OddsProvider)
    core/multi_bookmaker.py (MultiBookmakerAggregator)
    pipelines/odds_updater.py (MarketOddsAggregator, ArbScanner)
"""

from __future__ import annotations

import csv, logging, os, sys, time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# project root
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from core.base_collector import SourceConfig, SourceType
from core.odds_provider import OddsProvider
from core.multi_bookmaker import MultiBookmakerAggregator, OddsSource

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# CLI
# ===================================================================

def _parse_args():
    import argparse
    p = argparse.ArgumentParser(description="Odds comparison & arbitrage scanner")
    p.add_argument("--event-id", help="event external_id (e.g. mlb_717530)")
    p.add_argument("--sport", help="list events for this sport")
    p.add_argument("--date", help="date filter for --sport (YYYY-MM-DD)")
    p.add_argument("--market", default="WIN", help="market type (default WIN)")
    p.add_argument("--stake", type=float, default=1000.0, help="total stake for arb calc")
    p.add_argument("--min-profit", type=float, default=0.5, help="min arb profit %")
    p.add_argument("--csv-output", help="save results to CSV")
    p.add_argument("--api-key", help="override ODDS_API_KEY")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args()


# ===================================================================
# Bookmaker registry (from config/scrapers_config.yaml)
# ===================================================================

_DEFAULT_BOOKMAKERS: List[Dict[str, str]] = [
    {"name": "pinnacle", "type": "SHARP", "key": ""},
    {"name": "circa", "type": "SHARP", "key": ""},
    {"name": "betfair", "type": "EXCHANGE", "key": ""},
    {"name": "draftkings", "type": "SQUARE", "key": ""},
    {"name": "fanduel", "type": "SQUARE", "key": ""},
    {"name": "betmgm", "type": "SQUARE", "key": ""},
]


def _build_aggregator(api_key: str, sport_key: str = "") -> MultiBookmakerAggregator:
    """Create a MultiBookmakerAggregator wired to The Odds API for each bookmaker.

    Uses ``functools.partial`` to bind provider and sport_key so each
    ``OddsSource.fetch(event_id, market_type)`` call is forwarded
    correctly — no lambda closure bugs.
    """
    base = "https://api.the-odds-api.com/v4"
    agg = MultiBookmakerAggregator(default_market_type="WIN")

    for bm in _DEFAULT_BOOKMAKERS:
        cfg = SourceConfig(
            name=bm["name"],
            source_type=SourceType.API,
            base_url=base,
            api_key=api_key or bm.get("key", ""),
            rate_limit_rps=4.0,
            timeout_s=10.0,
        )
        provider = OddsProvider(cfg)
        # partial freezes provider + sport_key; caller supplies (event_id, market_type)
        fetcher = partial(
            _single_fetch, provider=provider, sport_key=sport_key, regions=["us"]
        )
        agg.add_source(OddsSource(
            name=bm["name"],
            fetcher=fetcher,
            bookmaker_type=bm["type"],
        ))
    return agg


def _single_fetch(
    event_id: str,
    market_type: Optional[str],
    *,
    provider: OddsProvider,
    sport_key: str,
    regions: List[str],
) -> List[Dict[str, Any]]:
    """Bridge: forward (event_id, market_type) → provider.fetch(sport_key, …).

    Defined at module level so ``functools.partial`` can bind keyword
    arguments without capturing a closure over a loop variable.
    """
    return provider.fetch(
        sport_key, event_id,
        regions=regions,
        market_type=market_type,
    )


# ===================================================================
# Output helpers (terminal‑friendly table)
# ===================================================================

def _print_table(best_odds: Dict[str, Dict[str, Any]], overround: float, all_odds: Dict[str, Dict[str, float]]):
    """Print a human‑readable odds comparison table."""
    selections = sorted(best_odds.keys())
    sources = sorted({s for src_odds in all_odds.values() for s in src_odds})

    # header
    header = f"{'Selection':<20}"
    for src in sources:
        header += f" {src:<14}"
    header += f" {'Best':<14} {'Bookmaker':<16}"
    print(header)
    print("-" * len(header))

    for sel in selections:
        row = f"{sel:<20}"
        best_val = best_odds.get(sel, {}).get("best_odds", 0)
        best_book = best_odds.get(sel, {}).get("bookmaker", "")

        for src in sources:
            val = (all_odds.get(src, {}).get(sel))
            if val is not None and abs(val - best_val) < 0.001:
                row += f" \033[1;32m{val:<13.2f}\033[0m"  # green highlight for best
            elif val is not None:
                row += f" {val:<14.2f}"
            else:
                row += f" {'N/A':<14}"

        row += f" {best_val:<13.2f} {best_book:<16}"
        print(row)

    print(f"\nOverround (best prices): {overround:+.4f} ({'arb opportunity!' if overround < 0 else 'no arb'})")


def _print_arb(arb: Dict[str, Any], stake: float):
    """Print an arbitrage opportunity."""
    print(f"\n{'='*60}")
    print(f"ARBITRAGE FOUND — profit: {arb.get('profit_pct', 0):.2f}%")
    print(f"{'='*60}")
    print(f"{'Selection':<20} {'Bookmaker':<16} {'Odds':<10} {'Stake':<10}")
    print("-" * 56)
    for leg in arb.get("legs", []):
        print(f"{leg.get('selection',''):<20} {leg.get('bookmaker',''):<16} {leg.get('odds',0):<10.2f} ${leg.get('stake',0):<9.2f}")
    total_staked = sum(l["stake"] for l in arb.get("legs", []))
    profit = stake * arb.get("profit_pct", 0) / 100.0
    print(f"{'TOTAL':<20} {'':<16} {'':<10} ${total_staked:<9.2f} (guaranteed ${profit:.2f})")
    if arb.get("feasibility_score"):
        print(f"Feasibility: {arb['feasibility_score']:.0f}/100")


def _save_csv(results: Dict[str, Any], path: str):
    """Write comparison + arb results to CSV."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Selection", "Bookmaker", "Odds", "Best", "Sources"])
        for sel, info in results.get("best_odds", {}).items():
            w.writerow([sel, info.get("bookmaker",""), info.get("best_odds",""), "YES", str(info.get("all_prices", {}))])

        arbs = results.get("arbs", [])
        if arbs:
            w.writerow([])
            w.writerow(["ARBITRAGE OPPORTUNITIES"])
            w.writerow(["Profit %", "Selection", "Bookmaker", "Odds", "Stake"])
            for arb in arbs:
                for leg in arb.get("legs", []):
                    w.writerow([arb.get("profit_pct",""), leg.get("selection",""),
                                leg.get("bookmaker",""), leg.get("odds",""), leg.get("stake","")])
    print(f"\nResults saved to {path}")


# ===================================================================
# Main
# ===================================================================

def main():
    args = _parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)

    api_key = args.api_key or os.getenv("ODDS_API_KEY", "")
    agg = _build_aggregator(api_key)

    # ---- list events mode ----
    if args.sport and not args.event_id:
        print(f"Listing events for {args.sport}" + (f" on {args.date}" if args.date else ""))
        print("(connect a DB session to query Event table — stub)")
        return

    if not args.event_id:
        print("Error: --event-id is required (or use --sport to list events)")
        sys.exit(1)

    # ---- comparison mode ----
    print(f"Fetching odds for {args.event_id} (market={args.market}) …")
    event_id = args.event_id
    market = args.market

    all_odds = agg.get_all_odds(event_id, market)
    if not all_odds:
        print("No odds found for this event.")
        sys.exit(1)

    best_odds = agg.get_best_odds(event_id, market)
    overround = sum(1.0 / info["best_odds"] for info in best_odds.values()) - 1.0 if best_odds else 0.0

    _print_table(best_odds, overround, all_odds)

    # ---- arb scan ----
    from pipelines.odds_updater import MarketOddsAggregator as MoA
    arb_agg = MoA()
    for sel, src_odds in all_odds.items():
        for book, odds in src_odds.items():
            arb_agg.add(sel, book, odds)

    arb = arb_agg.detect_arbitrage(total_stake=args.stake, min_profit_pct=args.min_profit)
    if arb:
        _print_arb({
            "profit_pct": arb.profit_pct,
            "legs": arb.legs,
            "feasibility_score": getattr(arb, "feasibility_score", 0),
        }, args.stake)
    else:
        print(f"\nNo arbitrage found (min profit: {args.min_profit}%)")

    # ---- CSV export ----
    results = {"best_odds": best_odds, "arbs": [{"profit_pct": arb.profit_pct, "legs": arb.legs}] if arb else []}
    if args.csv_output:
        _save_csv(results, args.csv_output)


if __name__ == "__main__":
    main()
