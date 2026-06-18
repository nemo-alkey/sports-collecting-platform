"""
Sterile Possession Detector — identifies teams that dominate the ball
without creating quality chances, and suggests fade strategies.

Reads ``data/team_possession.csv`` with columns:
  team, possession_pct, passes, shots, recent_results

Flags teams where:
  - possession > 60%
  - shots_per_pass < league median

These "sterile" teams hold the ball but don't convert possession into
shots.  They are prime fade candidates on the Asian Handicap, especially
when priced as heavy favourites.

Usage
-----
    python sterile_possession.py
"""

import csv
from dataclasses import dataclass
from typing import List

import numpy as np


@dataclass
class TeamPossession:
    team: str
    possession: float
    passes: int
    shots: int
    shots_per_pass: float
    recent: List[str]
    sterile: bool = False
    recommendation: str = ""


def detect_sterile(csv_path: str = "data/team_possession.csv") -> List[TeamPossession]:
    """Load data, compute shots_per_pass, flag sterile teams."""
    rows: List[TeamPossession] = []

    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            results = r["recent_results"].split("|")
            spp = float(r["shots"]) / float(r["passes"]) if float(r["passes"]) > 0 else 0
            rows.append(TeamPossession(
                team=r["team"],
                possession=float(r["possession_pct"]),
                passes=int(r["passes"]),
                shots=int(r["shots"]),
                shots_per_pass=round(spp, 5),
                recent=results,
            ))

    if not rows:
        return rows

    median_spp = np.median([r.shots_per_pass for r in rows])

    for r in rows:
        if r.possession > 60 and r.shots_per_pass < median_spp:
            r.sterile = True
            # Build recommendation
            loss_count = sum(1 for res in r.recent if res.startswith("L"))
            draw_count = sum(1 for res in r.recent if res.startswith("D"))
            if loss_count >= 3 or draw_count >= 3:
                r.recommendation = (
                    f"STRONG FADE — {r.team} averages {r.possession:.0f}% possession "
                    f"but only {r.shots_per_pass:.4f} shots/pass (median {median_spp:.4f}). "
                    f"Recent form: {', '.join(r.recent)}. "
                    f"LAY on Asian Handicap -0.5 when priced < 2.00."
                )
            else:
                r.recommendation = (
                    f"MODERATE FADE — {r.team} shows sterile possession pattern. "
                    f"Monitor for line movement toward the underdog. "
                    f"Consider LAY if odds < 1.80 on Asian Handicap -0.5."
                )

    # Sort: sterile first, then by possession desc
    rows.sort(key=lambda r: (-r.sterile, -r.possession))
    return rows


def print_report(results: List[TeamPossession]) -> None:
    median_spp = np.median([r.shots_per_pass for r in results])

    print("Sterile Possession Detector")
    print("=" * 70)
    print(f"  League median shots/pass: {median_spp:.4f}")
    print(f"  Threshold: possession > 60% AND shots/pass < {median_spp:.4f}")

    print(f"\n  {'Team':16s} {'Poss%':>6s} {'Pass':>6s} {'Shots':>6s} "
          f"{'S/P':>7s}  Recent Form")
    print(f"  {'─'*16} {'─'*6} {'─'*6} {'─'*6} {'─'*7}  {'─'*30}")

    for r in results:
        marker = "⚠ STERILE" if r.sterile else ""
        results_str = "  ".join(r.recent)
        print(f"  {r.team:16s} {r.possession:>5.1f}% {r.passes:>6d} {r.shots:>6d} "
              f"{r.shots_per_pass:>7.4f}  {results_str}  {marker}")

    sterile = [r for r in results if r.sterile]
    if not sterile:
        print(f"\n  No sterile possession teams detected.")
        return

    print(f"\n{'='*70}")
    print(f"  STERILE POSSESSION TEAMS — FADE CANDIDATES")
    print(f"{'='*70}")

    for i, r in enumerate(sterile, 1):
        print(f"\n  {i}. {r.team}")
        print(f"     Possession: {r.possession:.1f}%  |  "
              f"Shots/Pass: {r.shots_per_pass:.4f} (median {median_spp:.4f})")
        print(f"     Recent: {'  '.join(r.recent)}")
        print(f"     → {r.recommendation}")

    # Betting strategy summary
    print(f"\n  BETTING STRATEGY SUMMARY:")
    print(f"  {'─'*50}")
    for r in sterile:
        print(f"")
        print(f"  🔴 {r.team} — FADE on Asian Handicap")
        print(f"  ┌─────────────────────────────────────────────────────")
        print(f"  │ These teams hold the ball but create nothing.  When")
        print(f"  │ priced as favourites, the market overvalues possession")
        print(f"  │ and undervalues chance quality.")
        print(f"  │")
        print(f"  │ Recommended approach:")
        print(f"  │ 1. When {r.team} is a -0.5 AH favourite at odds < 2.00:")
        print(f"  │    → LAY {r.team} or BACK the underdog +0.5")
        print(f"  │ 2. Particularly effective AWAY from home, where sterile")
        print(f"  │    possession teams struggle to break down low blocks.")
        print(f"  │ 3. Combine with opponent analysis: counter-attacking teams")
        print(f"  │    (Newcastle, Brentford, West Ham) are ideal opponents.")
        print(f"  └─────────────────────────────────────────────────────")


if __name__ == "__main__":
    results = detect_sterile()
    print_report(results)
