"""
analytics/xg_model.py — Expected Goals (xG) model from shot-quality data.

Trains a logistic regression model on shot features to predict the
probability of a goal (xG).  Exports model coefficients to JSON, adds
an xG column to the shot data, and ranks Premier League players by
xG overperformance (actual goals minus xG).

Features
--------
* distance    — metres from goal (continuous)
* angle       — degrees from centre of goal (continuous)
* body_part   — categorical: "foot", "head", "other"
* big_chance  — binary: 1 if the shot was a clear-cut opportunity

If no CSV is provided, the script explains how to fetch data from
Understat (understat.com) or FBref (fbref.com) and generates synthetic
demo data to demonstrate the workflow.

Usage
-----
    # With real data
    python analytics/xg_model.py --csv data/shots.csv

    # Demo mode (generates synthetic PL data)
    python analytics/xg_model.py --demo
"""

from __future__ import annotations

import csv
import json
import math
import os
import random
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# Deferred sklearn import
try:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score, brier_score_loss
    from sklearn.model_selection import train_test_split
    from sklearn.preprocessing import StandardScaler
    _SKLEARN_OK = True
except ImportError:
    _SKLEARN_OK = False
    LogisticRegression = None  # type: ignore


# ===================================================================
# Data model
# ===================================================================


@dataclass
class PlayerXGRank:
    """One player's xG performance summary."""
    player: str
    team: str
    shots: int = 0
    goals: int = 0
    total_xg: float = 0.0
    xg_overperformance: float = 0.0   # goals - xG
    xg_per_shot: float = 0.0
    verdict: str = ""                 # OVER / IN_LINE / UNDER


# ===================================================================
# Synthetic data generator (PL-style)
# ===================================================================


def generate_pl_shot_data(n_shots: int = 800) -> List[Dict[str, Any]]:
    """Generate a realistic Premier League shot dataset.

    Returns a list of dicts with: player, team, distance, angle,
    body_part, big_chance, is_goal.
    """
    random.seed(2026)

    players = [
        ("Erling Haaland", "Manchester City"),
        ("Mohamed Salah", "Liverpool"),
        ("Bukayo Saka", "Arsenal"),
        ("Son Heung-min", "Tottenham"),
        ("Ollie Watkins", "Aston Villa"),
        ("Alexander Isak", "Newcastle"),
        ("Jarrod Bowen", "West Ham"),
        ("Bryan Mbeumo", "Brentford"),
        ("Cole Palmer", "Chelsea"),
        ("Matheus Cunha", "Wolves"),
        ("Darwin Nunez", "Liverpool"),
        ("Phil Foden", "Manchester City"),
        ("Dominic Solanke", "Tottenham"),
        ("Rasmus Hojlund", "Manchester United"),
        ("Marcus Rashford", "Manchester United"),
        ("Julian Alvarez", "Manchester City"),
        ("Gabriel Jesus", "Arsenal"),
        ("Leon Bailey", "Aston Villa"),
        ("Antoine Semenyo", "Bournemouth"),
        ("Chris Wood", "Nottingham Forest"),
    ]

    rows: List[Dict[str, Any]] = []
    for i in range(n_shots):
        player, team = random.choice(players)

        # Distance: most shots 5-30m, median ~16m
        distance = round(random.triangular(3, 35, 16), 1)

        # Angle: most central, some from wide
        angle = round(random.triangular(0, 60, 15), 1)

        # Body part
        body_part = random.choices(["foot", "head", "other"], weights=[0.70, 0.22, 0.08])[0]

        # Big chance: ~15% of shots
        big_chance = 1 if random.random() < 0.15 else 0

        # Goal probability model (logistic)
        log_odds = (
            -0.08 * distance
            - 0.015 * angle
            + (0.4 if body_part == "foot" else -0.2 if body_part == "head" else 0.0)
            + (0.8 if big_chance else 0.0)
            - 1.5  # intercept (~8% base rate)
        )
        prob = 1.0 / (1.0 + math.exp(-log_odds))
        prob = max(0.01, min(0.85, prob))

        is_goal = 1 if random.random() < prob else 0

        # Engineer: Haaland slightly overperforms, Nunez underperforms
        if player == "Erling Haaland" and is_goal == 0 and random.random() < 0.15:
            is_goal = 1  # +15% overperformance on non-goals
        if player == "Darwin Nunez" and is_goal == 1 and random.random() < 0.20:
            is_goal = 0  # -20% underperformance on goals

        rows.append({
            "player": player,
            "team": team,
            "distance": distance,
            "angle": angle,
            "body_part": body_part,
            "big_chance": big_chance,
            "is_goal": is_goal,
        })

    return rows


# ===================================================================
# Model training
# ===================================================================


FEATURE_NAMES = [
    "distance", "angle",
    "body_part_foot", "body_part_head",
    "big_chance",
]


def build_features(rows: List[Dict[str, Any]]) -> np.ndarray:
    """Convert shot dicts to feature matrix."""
    X = np.zeros((len(rows), len(FEATURE_NAMES)), dtype=np.float64)
    for i, r in enumerate(rows):
        X[i, 0] = r["distance"]
        X[i, 1] = r["angle"]
        bp = r["body_part"]
        X[i, 2] = 1.0 if bp == "foot" else 0.0
        X[i, 3] = 1.0 if bp == "head" else 0.0
        X[i, 4] = float(r["big_chance"])
    return X


def train_xg_model(
    rows: List[Dict[str, Any]],
    test_size: float = 0.2,
) -> Dict[str, Any]:
    """Train logistic regression xG model and return metrics + coefficients.

    Returns dict with: model, scaler, coefficients, intercept, auc, brier.
    """
    if not _SKLEARN_OK:
        raise ImportError("scikit-learn required. pip install scikit-learn")

    X = build_features(rows)
    y = np.array([r["is_goal"] for r in rows], dtype=np.int32)

    # Train/test split
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, random_state=42, stratify=y,
    )

    # Scale continuous features
    scaler = StandardScaler()
    X_train[:, :2] = scaler.fit_transform(X_train[:, :2])
    X_test[:, :2] = scaler.transform(X_test[:, :2])

    model = LogisticRegression(
        C=1.0, solver="lbfgs", max_iter=1000,
        random_state=42,
    )
    model.fit(X_train, y_train)

    # Evaluate
    y_prob = model.predict_proba(X_test)[:, 1]
    auc = roc_auc_score(y_test, y_prob) if len(set(y_test)) > 1 else 0.5
    brier = brier_score_loss(y_test, y_prob)

    # Coefficients
    coefs = {}
    for name, c in zip(FEATURE_NAMES, model.coef_[0]):
        coefs[name] = round(float(c), 6)

    return {
        "model": model,
        "scaler": scaler,
        "coefficients": coefs,
        "intercept": round(float(model.intercept_[0]), 6),
        "auc": round(auc, 4),
        "brier": round(brier, 4),
        "n_train": len(X_train),
        "n_test": len(X_test),
    }


def predict_xg(rows: List[Dict[str, Any]], model_info: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Add xG column to each row."""
    X = build_features(rows)
    X[:, :2] = model_info["scaler"].transform(X[:, :2])
    probs = model_info["model"].predict_proba(X)[:, 1]

    out = []
    for r, p in zip(rows, probs):
        r_copy = dict(r)
        r_copy["xG"] = round(float(p), 4)
        out.append(r_copy)
    return out


# ===================================================================
# Player ranking
# ===================================================================


def rank_players_by_xg_overperformance(
    rows_with_xg: List[Dict[str, Any]],
) -> List[PlayerXGRank]:
    """Aggregate per-player: goals, xG, overperformance. Sort by overperf desc."""
    agg: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "team": "", "shots": 0, "goals": 0, "xg_sum": 0.0,
    })

    for r in rows_with_xg:
        player = r["player"]
        agg[player]["team"] = r.get("team", "")
        agg[player]["shots"] += 1
        agg[player]["goals"] += r["is_goal"]
        agg[player]["xg_sum"] += r["xG"]

    results = []
    for player, d in agg.items():
        over = d["goals"] - d["xg_sum"]
        xgps = d["xg_sum"] / d["shots"] if d["shots"] > 0 else 0

        if over > 2.0:
            verdict = "OVER-PERFORMER — finishing above xG; may regress"
        elif over < -2.0:
            verdict = "UNDER-PERFORMER — finishing below xG; may improve"
        else:
            verdict = "IN-LINE — goals ≈ xG"

        results.append(PlayerXGRank(
            player=player,
            team=d["team"],
            shots=d["shots"],
            goals=d["goals"],
            total_xg=round(d["xg_sum"], 2),
            xg_overperformance=round(over, 2),
            xg_per_shot=round(xgps, 4),
            verdict=verdict,
        ))

    results.sort(key=lambda x: -x.xg_overperformance)
    return results


# ===================================================================
# How to fetch real data
# ===================================================================


DATA_FETCHING_GUIDE = """
HOW TO FETCH REAL xG DATA
==========================

Understat (understat.com) — free, no API key
--------------------------------------------
Understat provides xG data for every shot in the Big 5 European leagues.
To scrape it:

  1. Go to https://understat.com/league/EPL
  2. Click a match → "Shot Maps" tab
  3. The page loads JSON data via XHR.  Open DevTools → Network tab,
     filter by "XHR", and find the request to the "shotData" endpoint.
  4. Use `requests` in Python with the same URL pattern:
       https://understat.com/match/{match_id}
     Parse the <script> tag containing `var shotsData = JSON.parse('...')`
  5. Each shot has: X, Y (pitch coords), result (Goal/SavedMiss/etc.),
     player, situation (OpenPlay/SetPiece/etc.), shotType (LeftFoot/Head/etc.)

  Script snippet:
    import requests, json, re
    url = "https://understat.com/match/12345"
    html = requests.get(url).text
    data_str = re.search(r"var shotsData = JSON\\.parse\\('(.+?)'\\)", html)
    shots = json.loads(data_str.group(1).encode().decode('unicode_escape'))

FBref (fbref.com) — free, table-based
-------------------------------------
FBref has match shot logs as HTML tables.  Use pandas:

    import pandas as pd
    url = "https://fbref.com/en/matches/{match_id}/"
    df = pd.read_html(url)[-1]  # the "Shots" table
    # Columns: Minute, Player, xG, Outcome, Distance, Body Part, Notes

For both sources, you need to:
  - Convert pitch coordinates to distance + angle
  - Map shotType/body part to "foot"/"head"/"other"
  - Create `big_chance` from xG > 0.3 or explicit flags

Once you have the CSV with the columns this model expects, run:
    python analytics/xg_model.py --csv your_shots.csv
"""


# ===================================================================
# Main CLI
# ===================================================================


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="xG Model Trainer")
    parser.add_argument("--csv", help="Path to shots CSV")
    parser.add_argument("--demo", action="store_true", help="Generate demo data and train")
    parser.add_argument("--fetch-guide", action="store_true", help="Show data fetching guide")
    args = parser.parse_args()

    if args.fetch_guide:
        print(DATA_FETCHING_GUIDE)
        return

    # Load or generate data
    if args.csv and os.path.exists(args.csv):
        print(f"Loading shots from {args.csv} …")
        rows = _load_csv(args.csv)
    elif args.demo or not args.csv:
        print("Generating 800-shot Premier League demo dataset …")
        rows = generate_pl_shot_data(800)
    else:
        print(f"CSV not found: {args.csv}")
        print("Use --demo for synthetic data or --fetch-guide for real data sources.")
        return

    n_goals = sum(r["is_goal"] for r in rows)
    print(f"  {len(rows)} shots, {n_goals} goals ({n_goals/len(rows)*100:.1f}%)")

    # Train model
    print("\nTraining logistic regression xG model …")
    model_info = train_xg_model(rows)

    print(f"\n{'='*55}")
    print("MODEL SUMMARY")
    print(f"{'='*55}")
    print(f"  Training samples:  {model_info['n_train']}")
    print(f"  Test samples:      {model_info['n_test']}")
    print(f"  AUC:               {model_info['auc']:.4f}")
    print(f"  Brier score:       {model_info['brier']:.4f}")
    print(f"  Intercept:         {model_info['intercept']:.4f}")
    print(f"\n  Coefficients (log-odds):")
    for name, coef in sorted(model_info["coefficients"].items(), key=lambda x: -abs(x[1])):
        direction = "↑" if coef > 0 else "↓"
        print(f"    {direction} {name:20s} {coef:+.4f}")

    # Save coefficients
    os.makedirs("exports", exist_ok=True)
    coef_path = "exports/xg_model_coefficients.json"
    try:
        with open(coef_path, "w") as f:
            json.dump({
                "coefficients": model_info["coefficients"],
                "intercept": model_info["intercept"],
                "feature_names": FEATURE_NAMES,
                "auc": model_info["auc"],
                "brier": model_info["brier"],
            }, f, indent=2)
        print(f"\n  Coefficients saved → {coef_path}")
    except PermissionError:
        print(f"\n  Coefficients (could not write to {coef_path} — permissions)")

    # Predict and add xG
    print("\nAdding xG column …")
    rows_with_xg = predict_xg(rows, model_info)

    # Player ranking
    print(f"\n{'='*55}")
    print("PLAYER xG OVERPERFORMANCE RANKING")
    print(f"{'='*55}")

    rankings = rank_players_by_xg_overperformance(rows_with_xg)

    print(f"  {'Player':20s} {'Team':18s} {'Shots':>5s} {'G':>3s} "
          f"{'xG':>6s} {'Over':>7s}  Verdict")
    print(f"  {'─'*20} {'─'*18} {'─'*5} {'─'*3} {'─'*6} {'─'*7}  {'─'*30}")

    for r in rankings:
        over_str = f"{r.xg_overperformance:+.1f}"
        marker = "⚠ OVER" if r.xg_overperformance > 2 else "✅ UNDER" if r.xg_overperformance < -2 else ""
        print(f"  {r.player:20s} {r.team:18s} {r.shots:>5d} {r.goals:>3d} "
              f"{r.total_xg:>6.1f} {over_str:>7s}  {marker}")

    # Insights
    over = [r for r in rankings if r.xg_overperformance > 2]
    under = [r for r in rankings if r.xg_overperformance < -2]

    print(f"\n  INSIGHTS:")
    if over:
        print(f"  {len(over)} over-performers — may regress in goals:")
        for r in over:
            print(f"    • {r.player}: {r.goals} goals from {r.total_xg:.1f} xG (+{r.xg_overperformance:+.1f})")
    if under:
        print(f"  {len(under)} under-performers — may improve in goals:")
        for r in under:
            print(f"    • {r.player}: {r.goals} goals from {r.total_xg:.1f} xG ({r.xg_overperformance:+.1f})")

    print()


def _load_csv(path: str) -> List[Dict[str, Any]]:
    """Load any shots CSV, mapping columns to the expected names."""
    # Column aliases
    aliases = {
        "distance": ["distance", "dist", "shot_distance"],
        "angle": ["angle", "shot_angle"],
        "body_part": ["body_part", "bodypart", "shot_type", "shotType"],
        "big_chance": ["big_chance", "bigchance", "clear_cut", "is_big_chance"],
        "is_goal": ["is_goal", "goal", "result", "outcome"],
        "player": ["player", "player_name", "shooter"],
        "team": ["team", "club", "team_name"],
    }

    rows: List[Dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        columns = set(reader.fieldnames or [])

        # Build column mapping
        col_map: Dict[str, str] = {}
        for target, sources in aliases.items():
            for src in sources:
                if src in columns:
                    col_map[target] = src
                    break

        for row in reader:
            mapped = {
                "player": row.get(col_map.get("player", "player"), "Unknown"),
                "team": row.get(col_map.get("team", "team"), "Unknown"),
                "distance": float(row.get(col_map.get("distance", "distance"), 0) or 0),
                "angle": float(row.get(col_map.get("angle", "angle"), 0) or 0),
                "body_part": str(row.get(col_map.get("body_part", "body_part"), "foot")).lower(),
                "big_chance": int(row.get(col_map.get("big_chance", "big_chance"), 0) or 0),
                "is_goal": int(row.get(col_map.get("is_goal", "is_goal"), 0) or 0),
            }
            # Normalize body_part
            bp = mapped["body_part"]
            if bp in ("foot", "left_foot", "right_foot", "leftfoot", "rightfoot"):
                mapped["body_part"] = "foot"
            elif bp in ("head", "header"):
                mapped["body_part"] = "head"
            else:
                mapped["body_part"] = "other"

            rows.append(mapped)

    return rows


if __name__ == "__main__":
    main()
