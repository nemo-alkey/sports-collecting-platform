#!/usr/bin/env python3
"""scripts/export_betting.py — CLI: export betting record to Excel."""

import argparse, sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from analytics.excel_exporter import BettingRecordExporter, BetRow


def main():
    parser = argparse.ArgumentParser(description="Export betting record to Excel")
    parser.add_argument("--output", default="betting_record.xlsx")
    parser.add_argument("--date-from")
    parser.add_argument("--date-to")
    args = parser.parse_args()

    # In production: load from DB. Here we generate sample data for demo.
    bets = [
        BetRow("2026-01-15", "NFL", "Chiefs vs Bills", "SPREAD", "Chiefs -3", 1.91, 50, "win", 45.5, 10045.5, "rest_advantage", ""),
        BetRow("2026-01-16", "NFL", "Eagles vs 49ers", "WIN", "Eagles", 2.10, 40, "loss", -40, 10005.5, "", ""),
        BetRow("2026-01-18", "NRL", "Storm vs Rabbitohs", "WIN", "Storm", 1.85, 60, "win", 51, 10056.5, "", ""),
        BetRow("2026-01-20", "AFL", "Pies vs Cats", "TOTAL", "Over 175.5", 1.90, 35, "loss", -35, 10021.5, "cold_weather_under", ""),
        BetRow("2026-01-22", "MLB", "Yankees vs Red Sox", "WIN", "Yankees", 2.25, 45, "win", 56.25, 10077.75, "kelly_quarter", ""),
        BetRow("2026-01-25", "NFL", "Lions vs Packers", "SPREAD", "Lions +4", 1.87, 55, "win", 47.85, 10125.6, "home_dog", ""),
        BetRow("2026-01-28", "NRL", "Panthers vs Broncos", "WINNING_MARGIN", "Panthers 1-12", 3.50, 20, "loss", -20, 10105.6, "tab_nz", ""),
        BetRow("2026-02-01", "AFL", "Swans vs Giants", "FIRST_GOAL_KICKER", "T. Papley", 9.0, 10, "loss", -10, 10095.6, "tab_nz", ""),
    ]

    exporter = BettingRecordExporter(bets)
    exporter.export_to_excel(args.output)
    print(f"Exported {len(bets)} bets to {args.output}")


if __name__ == "__main__":
    main()
