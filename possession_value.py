"""
Possession Value (Expected Threat) calculator from pass data.

Reads ``data/passes.csv`` with columns:
  player, team, x_start, y_start, x_end, y_end, outcome

Defines pitch zones with simple goal probabilities:
  - Own half (x < 50):      0.5%
  - Final third (50 ≤ x < 83): 1.5%
  - Box (x ≥ 83):            3.0%

For each completed pass:
  PV_added = goal_prob(end_zone) − goal_prob(start_zone)

Outputs a player leaderboard and identifies "sterile" passers —
high pass volume with low net PV (safe, sideways, non-progressive).

Usage
-----
    python possession_value.py
"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List


# ===================================================================
# Zone model
# ===================================================================

def zone_goal_prob(x: float, _y: float = 0) -> float:
    """Return the base goal probability for the zone containing (x, y).

    Simplified 3-zone model:
    - Own half (x < 50):       0.005  (0.5%)
    - Final third (50 ≤ x < 83): 0.015  (1.5%)
    - Box (x ≥ 83):            0.030  (3.0%)
    """
    if x >= 83:
        return 0.030
    elif x >= 50:
        return 0.015
    else:
        return 0.005


def zone_name(x: float) -> str:
    if x >= 83: return "BOX"
    if x >= 50: return "FINAL_3RD"
    return "OWN_HALF"


# ===================================================================
# Data model
# ===================================================================

@dataclass
class PlayerPV:
    player: str
    team: str
    passes: int = 0
    completed: int = 0
    total_pv: float = 0.0          # sum of (end_prob - start_prob)
    pv_per_pass: float = 0.0       # efficiency
    forward_pct: float = 0.0       # % forward passes
    sterile: bool = False


# ===================================================================
# Analysis
# ===================================================================

def calculate_pv(csv_path: str = "data/passes.csv") -> List[PlayerPV]:
    """Compute Possession Value per player from pass data."""
    agg: Dict[str, Dict] = defaultdict(lambda: {
        "team": "", "passes": 0, "completed": 0,
        "total_pv": 0.0, "forward": 0,
    })

    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            player = row["player"]
            team = row.get("team", "")
            agg[player]["team"] = team
            agg[player]["passes"] += 1

            xs, ys = float(row["x_start"]), float(row["y_start"])
            xe, ye = float(row["x_end"]), float(row["y_end"])
            outcome = row["outcome"]

            # Forward check
            if xe > xs:
                agg[player]["forward"] += 1

            if outcome != "complete":
                continue

            agg[player]["completed"] += 1
            start_p = zone_goal_prob(xs)
            end_p = zone_goal_prob(xe)
            agg[player]["total_pv"] += end_p - start_p

    results: List[PlayerPV] = []
    for player, d in agg.items():
        p = d["passes"]
        comp = d["completed"]
        pv = d["total_pv"]
        results.append(PlayerPV(
            player=player,
            team=d["team"],
            passes=p,
            completed=comp,
            total_pv=round(pv, 4),
            pv_per_pass=round(pv / p, 6) if p > 0 else 0,
            forward_pct=round(d["forward"] / p * 100, 1) if p > 0 else 0,
        ))

    # Flag sterile passers: above-median passes, below-median PV/pass
    if results:
        med_passes = sorted(r.passes for r in results)[len(results)//2]
        med_pvpp = sorted(r.pv_per_pass for r in results)[len(results)//2]
        for r in results:
            if r.passes >= med_passes and r.pv_per_pass < med_pvpp:
                r.sterile = True

    results.sort(key=lambda r: -r.total_pv)
    return results


# ===================================================================
# Report
# ===================================================================

def print_report(results: List[PlayerPV]) -> None:
    print("Possession Value (Expected Threat) — Player Leaderboard")
    print("=" * 70)

    # Leaderboard
    print(f"\n  {'Player':18s} {'Team':12s} {'Pass':>4s} {'Cmp%':>5s} "
          f"{'Fwd%':>5s} {'PV':>8s} {'PV/p':>7s}")
    print(f"  {'─'*18} {'─'*12} {'─'*4} {'─'*5} {'─'*5} {'─'*8} {'─'*7}")

    for r in results:
        marker = "⚠ sterile" if r.sterile else ""
        print(f"  {r.player:18s} {r.team:12s} {r.passes:>4d} "
              f"{r.completed/r.passes*100:>4.0f}% "
              f"{r.forward_pct:>4.0f}% "
              f"{r.total_pv:>+8.4f} {r.pv_per_pass:>+7.4f}  {marker}")

    # Top and bottom
    print(f"\n  TOP 5 — Most Possession Value Added:")
    for i, r in enumerate(results[:5], 1):
        zone_desc = "progressive, attacking passes" if r.total_pv > 0 else ""
        print(f"    {i}. {r.player} ({r.team}): PV={r.total_pv:+.4f} "
              f"over {r.passes} passes ({r.forward_pct:.0f}% forward)")

    # Sterile passers
    sterile = [r for r in results if r.sterile]
    if sterile:
        print(f"\n  STERILE PASSERS (high volume, low PV):")
        for r in sterile:
            print(f"    • {r.player} ({r.team}): {r.passes} passes, "
                  f"PV/ pass={r.pv_per_pass:+.4f}, only {r.forward_pct:.0f}% forward")
            print(f"      These are safe, sideways passes that don't progress the ball. "
                  f"In live betting: when this player is on the ball in the opposition "
                  f"half, don't expect a chance-creating pass.")
    else:
        print(f"\n  No sterile passers detected.")

    # Zone transition summary
    print(f"\n  Zone transition stats:")
    zone_pv = defaultdict(lambda: {"count": 0, "pv": 0.0})
    # Re-read to get zone transitions
    with open("data/passes.csv", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row["outcome"] != "complete": continue
            xs = float(row["x_start"]); xe = float(row["x_end"])
            zs = zone_name(xs); ze = zone_name(xe)
            pv = zone_goal_prob(xe) - zone_goal_prob(xs)
            key = f"{zs} → {ze}"
            zone_pv[key]["count"] += 1
            zone_pv[key]["pv"] += pv

    for key in sorted(zone_pv.keys()):
        d = zone_pv[key]
        bar = "█" * int(d["count"] / 5)
        print(f"    {key:20s}: {d['count']:>3d} passes, "
              f"PV={d['pv']:+.2f}  {bar}")


if __name__ == "__main__":
    results = calculate_pv()
    print_report(results)
