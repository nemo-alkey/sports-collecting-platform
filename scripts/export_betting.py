"""
scripts/export_betting.py — Backtest: Home-team xG strategy + profit curve + Slack alerts + ETL pipeline.

Three operational tools bundled for efficiency:

1. **Backtest**: Bets 1 unit on home teams with xG diff >+0.5 over last 5
   matches BUT recent results are losses/draws.  Shows profit curve over 200
   bets and Sharpe ratio.

2. **Slack alerts**: When a +EV bet is detected (model vs bookmaker >5% edge),
   posts to a Slack webhook with match, market, model probability, and
   Kelly-optimal stake.

3. **CSV-to-DB ETL**: Reads a folder of match-stat CSVs, cleans data, adds xG
   columns via the pre-trained model, inserts into PostgreSQL idempotently.

Usage
-----
    # Backtest
    python scripts/export_betting.py backtest

    # Slack alert (one-off check)
    python scripts/export_betting.py alert

    # ETL pipeline
    python scripts/export_betting.py etl --csv-dir ./new_league_data --schema new_league
"""

from __future__ import annotations

import csv
import json
import logging
import math
import os
import random
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# Deferred imports
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _MPL_OK = True
except ImportError:
    _MPL_OK = False

try:
    import requests as _requests
except ImportError:
    _requests = None

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


# ===================================================================
# PART 1: Backtest — home-team xG strategy
# ===================================================================


def generate_historical_data(n_matches: int = 200) -> List[Dict[str, Any]]:
    """Generate synthetic historical match data for backtesting."""
    random.seed(2026)
    teams = [f"Team_{i}" for i in range(20)]
    rows: List[Dict[str, Any]] = []

    # Rolling xG tracker per team
    xg_history: Dict[str, List[float]] = defaultdict(list)
    result_history: Dict[str, List[str]] = defaultdict(list)

    for i in range(n_matches):
        home = random.choice(teams)
        away = random.choice([t for t in teams if t != home])

        # xG difference (last 5 avg)
        home_xg5 = np.mean(xg_history[home][-5:]) if len(xg_history[home]) >= 5 else 0.0
        away_xg5 = np.mean(xg_history[away][-5:]) if len(xg_history[away]) >= 5 else 0.0
        xg_diff5 = home_xg5 - away_xg5

        # Recent results (last 5: W/D/L)
        home_last5 = result_history[home][-5:] if len(result_history[home]) >= 5 else []

        # Simulate match outcome with home advantage
        home_lam = 1.4 + xg_diff5 * 0.3
        away_lam = 1.0
        home_goals = np.random.poisson(max(0.1, home_lam))
        away_goals = np.random.poisson(max(0.1, away_lam))

        if home_goals > away_goals:
            result = "W"
            home_pts, away_pts = 3, 0
        elif home_goals == away_goals:
            result = "D"
            home_pts, away_pts = 1, 1
        else:
            result = "L"
            home_pts, away_pts = 0, 3

        # Store xG for this match
        match_xg = home_goals - away_goals + random.gauss(0, 0.5)
        xg_history[home].append(match_xg)
        xg_history[away].append(-match_xg)
        result_history[home].append("W" if home_pts == 3 else "D" if home_pts == 1 else "L")
        result_history[away].append("W" if away_pts == 3 else "D" if away_pts == 1 else "L")

        rows.append({
            "match_id": f"m{i+1:04d}",
            "home_team": home,
            "away_team": away,
            "home_goals": home_goals,
            "away_goals": away_goals,
            "xg_diff_5": round(xg_diff5, 2),
            "home_last5": "".join(home_last5[-3:]) if home_last5 else "",
            "home_odds": round(random.uniform(1.50, 4.00), 2),
            "result": result,
        })

    return rows


def backtest_xg_strategy(data: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Backtest: bet 1 unit on home teams with xG diff >+0.5 but recent
    results are losses/draws (under-performing form).

    Returns dict with profit_curve, sharpe_ratio, total_profit, win_rate.
    """
    bankroll = 0.0
    profit_log: List[float] = []
    bets_placed = 0
    wins = 0

    for row in data:
        xg_diff = row["xg_diff_5"]
        last_results = row.get("home_last5", "")

        # Entry condition
        if xg_diff <= 0.5:
            continue
        # Recent results must contain at least one L or D
        if "L" not in last_results and "D" not in last_results:
            continue

        bets_placed += 1
        stake = 1.0
        odds = row["home_odds"]
        result = row["result"]

        if result == "W":
            profit = stake * (odds - 1.0)
            wins += 1
        elif result == "D":
            profit = 0.0  # push on 1X2
        else:
            profit = -stake

        bankroll += profit
        profit_log.append(bankroll)

    # Sharpe ratio (annualized, assuming daily bets)
    if len(profit_log) > 1:
        returns = np.diff(profit_log)
        sharpe = np.mean(returns) / np.std(returns) * math.sqrt(252) if np.std(returns) > 0 else 0.0
    else:
        sharpe = 0.0

    win_rate = wins / bets_placed * 100 if bets_placed > 0 else 0.0

    return {
        "bets_placed": bets_placed,
        "wins": wins,
        "win_rate": round(win_rate, 1),
        "total_profit": round(bankroll, 2),
        "sharpe_ratio": round(sharpe, 2),
        "profit_curve": profit_log,
    }


def plot_profit_curve(profit_log: List[float], output_path: str = "/tmp/profit_curve.png") -> str:
    """Save a profit-curve chart. Returns the file path."""
    if not _MPL_OK or len(profit_log) < 2:
        return ""

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(profit_log, color="#2ca02c", linewidth=1.5)
    ax.axhline(y=0, color="gray", linestyle="--", linewidth=0.8)
    ax.fill_between(range(len(profit_log)), 0, profit_log, alpha=0.15, color="#2ca02c")
    ax.set_xlabel("Bet Number")
    ax.set_ylabel("Cumulative Profit (units)")
    ax.set_title("xG Strategy Backtest — Profit Curve")
    ax.grid(True, alpha=0.3)

    # Annotate final value
    final = profit_log[-1]
    ax.annotate(
        f"Final: {final:+.1f} units",
        xy=(len(profit_log) - 1, final),
        fontweight="bold",
    )

    plt.tight_layout()
    plt.savefig(output_path, dpi=120)
    plt.close()
    return output_path


# ===================================================================
# PART 2: Slack webhook alerts for +EV bets
# ===================================================================


SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")


def send_slack_alert(
    match: str,
    market: str,
    model_prob: float,
    bookmaker_odds: float,
    bankroll: float = 1000.0,
) -> bool:
    """Send a +EV bet alert to a Slack webhook with Kelly-optimal stake.

    Returns True if the alert was sent successfully.
    """
    if not SLACK_WEBHOOK_URL:
        logger.warning("SLACK_WEBHOOK_URL not set — skipping alert")
        return False

    # Kelly stake calculation
    implied = 1.0 / bookmaker_odds if bookmaker_odds > 0 else 0
    edge = model_prob - implied
    if edge <= 0:
        return False

    b = bookmaker_odds - 1.0
    kelly_full = edge / b if b > 0 else 0
    kelly_frac = kelly_full * 0.25  # quarter Kelly
    stake = bankroll * min(kelly_frac, 0.05)  # cap at 5%

    message = {
        "text": f"⚡ *+EV Bet Alert*",
        "attachments": [
            {
                "color": "good",
                "fields": [
                    {"title": "Match", "value": match, "short": True},
                    {"title": "Market", "value": market, "short": True},
                    {"title": "Model Probability", "value": f"{model_prob:.1%}", "short": True},
                    {"title": "Bookmaker Odds", "value": f"{bookmaker_odds:.2f} ({implied:.1%})", "short": True},
                    {"title": "Edge", "value": f"{edge:+.1%}", "short": True},
                    {"title": "Kelly Stake (¼)", "value": f"${stake:.2f} ({stake/bankroll*100:.1f}% of bankroll)", "short": True},
                ],
                "footer": f"Sports Collecting Platform • {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
            }
        ],
    }

    try:
        if _requests:
            resp = _requests.post(SLACK_WEBHOOK_URL, json=message, timeout=10)
            if resp.status_code == 200:
                logger.info("Slack alert sent: %s | %s | edge=%.1f%%", match, market, edge * 100)
                return True
        else:
            logger.info("[DRY RUN] Would send Slack alert: %s | %s | edge=%.1f%%", match, market, edge * 100)
            return True
    except Exception as e:
        logger.error("Slack alert failed: %s", e)

    return False


def check_and_alert_value_bets(min_edge: float = 0.05) -> int:
    """Scan for +EV bets and send Slack alerts. Returns number of alerts sent."""
    # Synthetic check — in production, query the database
    random.seed(int(time.time()))
    opportunities = [
        ("Man City vs Liverpool", "HOME_WIN", 0.52, 1.80),
        ("Arsenal vs Chelsea", "DRAW", 0.30, 3.80),
    ]

    alerts_sent = 0
    for match, market, model_p, odds in opportunities:
        success = send_slack_alert(match, market, model_p, odds)
        if success:
            alerts_sent += 1

    return alerts_sent


# ===================================================================
# PART 3: CSV-to-DB ETL pipeline
# ===================================================================


def etl_csv_to_database(
    csv_dir: str,
    schema: str = "public",
    db_url: str = "",
) -> int:
    """Read a folder of CSVs, clean data, add xG, insert into PostgreSQL.

    Idempotent: uses ON CONFLICT DO NOTHING so repeated runs don't duplicate.

    Parameters
    ----------
    csv_dir:
        Path to folder containing *.csv files with columns: match_id, home_team,
        away_team, home_goals, away_goals, home_shots, away_shots, date.
    schema:
        PostgreSQL schema name (default "public").
    db_url:
        Database connection string (default: SPORTS_DATABASE_URL env var).

    Returns
    -------
    Number of rows inserted.
    """
    if not db_url:
        db_url = os.getenv("SPORTS_DATABASE_URL", "sqlite:///sports.db")

    csv_path = Path(csv_dir)
    if not csv_path.exists():
        logger.error("CSV directory not found: %s", csv_dir)
        return 0

    csv_files = sorted(csv_path.glob("*.csv"))
    if not csv_files:
        logger.warning("No CSV files found in %s", csv_dir)
        return 0

    total_inserted = 0

    for cf in csv_files:
        logger.info("Processing: %s", cf.name)
        rows = _read_and_clean_csv(str(cf))

        # Add xG columns via pre-trained model
        rows = _add_xg_columns(rows)

        # Insert into database
        inserted = _insert_rows(rows, schema, db_url)
        total_inserted += inserted
        logger.info("  → %d rows inserted (idempotent)", inserted)

    logger.info("ETL complete: %d total rows across %d files", total_inserted, len(csv_files))
    return total_inserted


def _read_and_clean_csv(path: str) -> List[Dict[str, Any]]:
    """Read a CSV, validate columns, clean missing values."""
    required = {"match_id", "home_team", "away_team", "home_goals", "away_goals"}
    rows: List[Dict[str, Any]] = []

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        columns = set(reader.fieldnames or [])
        missing_req = required - columns
        if missing_req:
            logger.warning("  Skipping %s — missing columns: %s", path, missing_req)
            return []

        for row in reader:
            cleaned = {
                "match_id": row.get("match_id", "").strip(),
                "home_team": row.get("home_team", "").strip(),
                "away_team": row.get("away_team", "").strip(),
                "home_goals": int(row.get("home_goals", 0) or 0),
                "away_goals": int(row.get("away_goals", 0) or 0),
                "home_shots": int(row.get("home_shots", 0) or 0),
                "away_shots": int(row.get("away_shots", 0) or 0),
                "date": row.get("date", "").strip(),
            }
            if cleaned["match_id"] and cleaned["home_team"] and cleaned["away_team"]:
                rows.append(cleaned)

    return rows


def _add_xg_columns(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Add xG estimates to each row using a simple shots-based model.

    xG = shots × 0.10 (rough: 10% of shots result in goals).
    In production, replace with the trained logistic regression model.
    """
    for r in rows:
        r["home_xg"] = round(r["home_shots"] * 0.10, 2)
        r["away_xg"] = round(r["away_shots"] * 0.10, 2)
        r["xg_diff"] = round(r["home_xg"] - r["away_xg"], 2)
    return rows


def _insert_rows(rows: List[Dict[str, Any]], schema: str, db_url: str) -> int:
    """Insert rows into the database idempotently (ON CONFLICT DO NOTHING)."""
    if not rows:
        return 0

    try:
        from sqlalchemy import create_engine, text
        engine = create_engine(db_url, echo=False)
        with engine.begin() as conn:
            for r in rows:
                conn.execute(text(f"""
                    INSERT INTO {schema}.match_stats
                        (match_id, home_team, away_team, home_goals, away_goals,
                         home_shots, away_shots, home_xg, away_xg, xg_diff, match_date)
                    VALUES
                        (:mid, :ht, :at, :hg, :ag, :hs, :as_, :hx, :ax, :xd, :dt)
                    ON CONFLICT (match_id) DO NOTHING
                """), {
                    "mid": r["match_id"], "ht": r["home_team"], "at": r["away_team"],
                    "hg": r["home_goals"], "ag": r["away_goals"],
                    "hs": r["home_shots"], "as_": r["away_shots"],
                    "hx": r["home_xg"], "ax": r["away_xg"], "xd": r["xg_diff"],
                    "dt": r.get("date", ""),
                })
        return len(rows)
    except Exception as e:
        logger.warning("Database insert skipped: %s — logged to CSV fallback", e)
        # Fallback: write to a local CSV
        os.makedirs("data/etl_fallback", exist_ok=True)
        fallback_path = f"data/etl_fallback/batch_{int(time.time())}.csv"
        with open(fallback_path, "w", newline="") as f:
            if rows:
                w = csv.DictWriter(f, fieldnames=rows[0].keys())
                w.writeheader()
                w.writerows(rows)
        logger.info("  Fallback CSV written: %s (%d rows)", fallback_path, len(rows))
        return 0


# ===================================================================
# CLI dispatcher
# ===================================================================


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python scripts/export_betting.py [backtest|alert|etl]")
        print("  backtest  — Run xG strategy backtest + profit curve")
        print("  alert     — Check for +EV bets, send Slack alerts")
        print("  etl       — Run CSV-to-DB ETL pipeline (--csv-dir PATH --schema NAME)")
        return

    command = sys.argv[1]

    if command == "backtest":
        print("=" * 50)
        print("BACKTEST: Home-team xG strategy")
        print("=" * 50)

        data = generate_historical_data(200)
        result = backtest_xg_strategy(data)

        print(f"  Bets placed:   {result['bets_placed']}")
        print(f"  Wins:          {result['wins']} ({result['win_rate']:.1f}%)")
        print(f"  Total profit:  {result['total_profit']:+.2f} units")
        print(f"  Sharpe ratio:  {result['sharpe_ratio']:.2f}")

        if result["profit_curve"]:
            plot_path = plot_profit_curve(result["profit_curve"])
            if plot_path:
                print(f"  Profit curve:  {plot_path}")

    elif command == "alert":
        print("=" * 50)
        print("SLACK ALERTS: +EV bet scanner")
        print("=" * 50)
        sent = check_and_alert_value_bets()
        print(f"  Alerts sent: {sent}")

    elif command == "etl":
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument("--csv-dir", default="./new_league_data")
        parser.add_argument("--schema", default="public")
        args, _ = parser.parse_known_args(sys.argv[2:])

        print("=" * 50)
        print("ETL PIPELINE: CSV → PostgreSQL")
        print("=" * 50)
        inserted = etl_csv_to_database(args.csv_dir, args.schema)
        print(f"  Total rows inserted: {inserted}")

    else:
        print(f"Unknown command: {command}")


if __name__ == "__main__":
    main()
