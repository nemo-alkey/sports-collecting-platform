"""
scripts/arb_forensics.py — Arb forensics & best‑price comparison CLI.

For a given event and market, prints a detailed bookmaker‑by‑bookmaker
table with odds, implied probabilities, and best available price.  Then
scans for arbitrage opportunities using the MarketOddsAggregator with
realistic bookmaker limits.

Usage:
    python scripts/arb_forensics.py --event-id mlb_717530 --market WIN
    python scripts/arb_forensics.py --event-id nrl_123 --market WIN --min-profit 0.5
    python scripts/arb_forensics.py --sport mlb --min-profit 0.0  (scans all active events)
    python scripts/arb_forensics.py --raw                       (dump raw odds dicts)
"""

from __future__ import annotations

import csv, logging, os, sys, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# project root
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from core.base_collector import SourceConfig, SourceType
from core.odds_provider import OddsProvider
from core.multi_bookmaker import MultiBookmakerAggregator, OddsSource

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ---------------------------------------------------------------------------
# Default bookmakers — same registry as the CLI
# ---------------------------------------------------------------------------
_DEFAULT_BOOKMAKERS: List[Dict[str, str]] = [
    {"name": "pinnacle",       "type": "SHARP",     "key": ""},
    {"name": "circa",          "type": "SHARP",     "key": ""},
    {"name": "bookmaker_eu",   "type": "SHARP",     "key": ""},
    {"name": "betfair",        "type": "EXCHANGE",  "key": ""},
    {"name": "draftkings",     "type": "SQUARE",    "key": ""},
    {"name": "fanduel",        "type": "SQUARE",    "key": ""},
    {"name": "betmgm",         "type": "SQUARE",    "key": ""},
]

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_args():
    import argparse
    p = argparse.ArgumentParser(description="Arb forensics & best‑price comparison")
    p.add_argument("--event-id", help="event external_id (e.g. mlb_717530)")
    p.add_argument("--sport", help="scan all active events for this sport")
    p.add_argument("--date", help="date filter for --sport (YYYY-MM-DD)")
    p.add_argument("--market", default="WIN", help="market type (default WIN)")
    p.add_argument("--stake", type=float, default=1000.0, help="total stake for arb calc")
    p.add_argument("--min-profit", type=float, default=0.5, help="min arb profit %")
    p.add_argument("--csv-output", help="save results to CSV")
    p.add_argument("--api-key", help="override ODDS_API_KEY")
    p.add_argument("--raw", action="store_true", help="dump raw odds dict instead of table")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args()


# ---------------------------------------------------------------------------
# Aggregator builder
# ---------------------------------------------------------------------------
def _build_aggregator(api_key: str) -> MultiBookmakerAggregator:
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
        agg.add_source(OddsSource(
            name=bm["name"],
            fetcher=lambda eid, mt, p=provider: p.fetch("", eid, regions=["us"], market_type=mt),
            bookmaker_type=bm["type"],
        ))
    return agg


# ---------------------------------------------------------------------------
# Column colours for terminal output
# ---------------------------------------------------------------------------
_BEST_COLOUR = "\033[1;32m"  # green bold
_RESET = "\033[0m"


def _print_forensics(all_odds, best_odds, overround):
    """Print a detailed bookmaker‑by‑bookmaker table."""
    if not all_odds:
        print("No odds available for this event / market.")
        return

    selections = sorted({s for src_odds in all_odds.values() for s in src_odds})
    sources = sorted(all_odds.keys())

    # ---- table header ----
    sep = "─" * (20 + 18 * len(sources) + 30)
    print(sep)
    header = f"{'Selection':<20}"
    for src in sources:
        header += f" {src:<17}"
    header += f" {'Best':>8} {'Bookmaker':<16}"
    print(header)
    print(sep)

    # ---- rows ----
    for sel in selections:
        best_val = best_odds.get(sel, {}).get("best_odds", 0)
        best_book = best_odds.get(sel, {}).get("bookmaker", "")
        row = f"{sel:<20}"
        for src in sources:
            val = all_odds.get(src, {}).get(sel)
            if val is not None and abs(val - best_val) < 0.001:
                row += f" {_BEST_COLOUR}{val:<16.2f}{_RESET}"
            elif val is not None:
                row += f" {val:<17.2f}"
            else:
                row += f" {'N/A':<17}"
        row += f" {best_val:>7.2f} {best_book:<16}"
        print(row)
    print(sep)

    # ---- implied probabilities section ----
    print(f"\n{'Selection':<20} {'Implied %':<12} {'Best Odds':<12} {'Bookmaker':<16}")
    print("─" * 60)
    for sel in selections:
        best_val = best_odds.get(sel, {}).get("best_odds", 0)
        imp = 1.0 / best_val * 100 if best_val > 0 else 0
        best_book = best_odds.get(sel, {}).get("bookmaker", "")
        print(f"{sel:<20} {imp:<11.1f}% {best_val:<11.2f} {best_book:<16}")

    # ---- imbalanced probabilities per bookmaker ----
    print(f"\n{'Bookmaker':<16} {'Implied Sum':<14} {'Overround':<12}")
    print("─" * 42)
    for src in sources:
        src_odds = all_odds.get(src, {})
        if not src_odds:
            continue
        imp_sum = sum(1.0 / o for o in src_odds.values() if o > 0)
        over = imp_sum - 1.0
        marker = " ★ ARB" if over < 0 else ""
        print(f"{src:<16} {imp_sum:<13.4f} {over:+.4f}{marker}")

    # ---- overall overround ----
    print("\n" + "═" * 42)
    arb_msg = " ★ ARBITRAGE OPPORTUNITY ★" if overround < 0 else ""
    print(f"OVERALL OVERROUND (best prices): {overround:+.4f}{arb_msg}")
    print("═" * 42)


def _print_arb(arb, stake):
    """Display one arbitrage opportunity with stake breakdown."""
    legs = arb.get("legs") or arb.legs if hasattr(arb, "legs") else []
    profit_pct = arb.get("profit_pct") or getattr(arb, "profit_pct", 0)
    feasibility = arb.get("feasibility_score") or getattr(arb, "feasibility_score", 0)

    print(f"\n{'='*60}")
    print(f"ARBITRAGE DETECTED — profit: {profit_pct:.2f}%")
    print(f"{'='*60}")
    print(f"{'Selection':<20} {'Bookmaker':<16} {'Odds':<10} {'Stake':<10}")
    print("-" * 56)
    total_staked = 0.0
    for leg in legs:
        sel = leg.get("selection", "") if isinstance(leg, dict) else str(leg)
        bk = leg.get("bookmaker", "") if isinstance(leg, dict) else "?"
        odds = leg.get("odds", 0) if isinstance(leg, dict) else 0
        leg_stake = leg.get("stake", 0) if isinstance(leg, dict) else 0
        print(f"{sel:<20} {bk:<16} {odds:<10.2f} ${leg_stake:<9.2f}")
        total_staked += leg_stake
    profit = stake * profit_pct / 100.0 if profit_pct else 0
    print(f"{'TOTAL':<20} {'':<16} {'':<10} ${total_staked:<9.2f} (guaranteed ${profit:.2f})")
    if feasibility:
        print(f"Feasibility score: {feasibility:.0f}/100")


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------
def _save_csv(best_odds, arbs, out_path):
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Selection", "Bookmaker", "Odds", "Best", "All Prices"])
        for sel, info in best_odds.items():
            w.writerow([
                sel, info.get("bookmaker", ""), info.get("best_odds", ""),
                "YES", str(info.get("all_prices", {}))
            ])
        if arbs:
            w.writerow([])
            w.writerow(["ARBITRAGE OPPORTUNITIES"])
            w.writerow(["Profit %", "Selection", "Bookmaker", "Odds", "Stake"])
            for arb in arbs:
                legs = arb.get("legs", [])
                profit = arb.get("profit_pct", "")
                for leg in legs:
                    w.writerow([profit, leg.get("selection", ""), leg.get("bookmaker", ""),
                                leg.get("odds", ""), leg.get("stake", "")])
                    profit = ""  # only first row gets profit
    print(f"\nResults saved to {out_path}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    args = _parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)

    api_key = args.api_key or os.getenv("ODDS_API_KEY", "")
    agg = _build_aggregator(api_key)

    print(f"ArbForensics v1.0 — {_utc_now().strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Bookmakers: {', '.join(agg.source_names)}")
    print()

    # ---- scan mode: all active events ----
    if args.sport and not args.event_id:
        try:
            from core.db_models import create_session_factory, Event, Sport, Competition
            session = create_session_factory("sqlite:///sports.db")()
            sport = session.query(Sport).filter(Sport.code == args.sport).first()
            if sport is None:
                print(f"Sport '{args.sport}' not found in database.")
                sys.exit(1)
            active_events = (
                session.query(Event)
                .join(Competition)
                .filter(Competition.sport_id == sport.id)
                .filter(Event.status.in_(["scheduled", "live"]))
                .all()
            )
            print(f"Scanning {len(active_events)} active {args.sport.upper()} events…")
            print()
            arb_count = 0
            for ev in active_events:
                eid = ev.external_id
                all_odds = agg.get_all_odds(eid, args.market)
                if not all_odds:
                    continue
                best_odds = agg.get_best_odds(eid, args.market)
                overround = sum(1.0 / info["best_odds"] for info in best_odds.values()) - 1.0 if best_odds else 0.0

                if args.raw:
                    print(f"\n{eid} — {ev.name}")
                    from pprint import pprint
                    pprint(all_odds)
                    continue

                # Run arb scan
                from pipelines.odds_updater import MarketOddsAggregator as MoA
                arb_agg = MoA()
                for sel, src_odds in all_odds.items():
                    for book, odds in src_odds.items():
                        arb_agg.add(sel, book, odds)
                arb = arb_agg.detect_arbitrage(total_stake=args.stake, min_profit_pct=args.min_profit)
                if arb and args.min_profit > 0:
                    _print_forensics(all_odds, best_odds, overround)
                    _print_arb({"profit_pct": arb.profit_pct, "legs": arb.legs, "feasibility_score": getattr(arb, "feasibility_score", 0)}, args.stake)
                    arb_count += 1

            print(f"\n{len(active_events)} events analysed, {arb_count} arb opportunities found "
                  f"(min profit: {args.min_profit}%)")
            session.close()
            return
        except Exception as e:
            print(f"Error querying database: {e}")
            print("(Use --event-id to specify a single event directly)")
            sys.exit(1)

    # ---- single event mode ----
    if not args.event_id:
        print("Error: --event-id is required (or use --sport to scan)")
        sys.exit(1)

    event_id = args.event_id
    market = args.market

    print(f"Fetching odds for {event_id} (market={market}) …")
    print()

    all_odds = agg.get_all_odds(event_id, market)
    if not all_odds:
        print("No odds found for this event.")
        sys.exit(1)

    best_odds = agg.get_best_odds(event_id, market)
    overround = sum(1.0 / info["best_odds"] for info in best_odds.values()) - 1.0 if best_odds else 0.0

    if args.raw:
        from pprint import pprint
        pprint(all_odds)
    else:
        _print_forensics(all_odds, best_odds, overround)

    # ---- arb scan ----
    from pipelines.odds_updater import MarketOddsAggregator as MoA
    arb_agg = MoA()
    for sel, src_odds in all_odds.items():
        for book, odds in src_odds.items():
            arb_agg.add(sel, book, odds)

    arb = arb_agg.detect_arbitrage(total_stake=args.stake, min_profit_pct=args.min_profit)
    if arb:
        _print_arb({"profit_pct": arb.profit_pct, "legs": arb.legs, "feasibility_score": getattr(arb, "feasibility_score", 0)}, args.stake)

    # ---- CSV export ----
    results = {"best_odds": best_odds}
    if arb:
        results["arbs"] = [{"profit_pct": arb.profit_pct, "legs": arb.legs}]
    if args.csv_output:
        _save_csv(best_odds, results.get("arbs", []), args.csv_output)

    print(f"\nDone at {_utc_now().strftime('%H:%M:%S')}")


if __name__ == "__main__":
    main()
