from __future__ import annotations
import os
"""
tests/test_backfill_smoke.py — Smoke test for historical backfill pipeline.

Creates a tiny embedded CSV dataset and runs a micro‑backfill to verify
the full pipeline: data loader → store_events → row counts.
"""


import csv, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ---------------------------------------------------------------------------
# Embedded test CSV (3 NRL matches, 2023 season)
# ---------------------------------------------------------------------------

_NRL_CSV = """season,round,date,home_team,away_team,home_score,away_score,venue
2023,1,2023-03-03,Parramatta Eels,Melbourne Storm,16,12,CommBank Stadium
2023,1,2023-03-04,New Zealand Warriors,Newcastle Knights,20,12,Wellington Regional Stadium
2023,1,2023-03-04,Penrith Panthers,Brisbane Broncos,13,12,BlueBet Stadium
"""


class TestBackfillSmoke(unittest.TestCase):
    """End‑to‑end smoke test: write CSV → backfill → verify row count."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        # create data/nrl/nrl_matches.csv
        data_dir = Path(self.tmpdir) / "nrl"
        data_dir.mkdir(parents=True)
        self.csv_path = data_dir / "nrl_matches.csv"
        with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
            f.write(_NRL_CSV)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_nrl_backfill_from_csv(self):
        """Load the embedded CSV via the backfill pipeline."""
        # patch DATA_DIR to point to our temp directory
        with patch.dict(os.environ, {"SPORTS_DATA_DIR": self.tmpdir}):
            from scripts.backfill_historical import HistoricalBackfill
            from scripts.data_loaders import load_nrl_kaggle

            # 1. verify the loader works
            events = load_nrl_kaggle([2023])
            self.assertGreater(len(events), 0, "Expected at least 1 event from CSV")
            self.assertEqual(events[0]["season"], "2023")

            # 2. check _has_data detection
            bf = HistoricalBackfill(incremental=False)
            has = bf._has_data("nrl", [2023])
            self.assertTrue(has, "Backfill should detect the CSV file")

            # 3. run backfill (dry‑run mode — no DB)
            # reconfigure backfill to only do nrl
            with patch.object(bf._config, "enabled_sports", return_value={"nrl": [2023]}):
                bf.dry_run = True
                results = bf.run(sport_code="nrl", year=2023)
                self.assertIn("nrl", results)
                self.assertGreater(results["nrl"], 0)

    def test_missing_data_detection(self):
        """_has_data returns False when no CSV files exist."""
        with patch.dict(os.environ, {"SPORTS_DATA_DIR": "/nonexistent/path"}):
            from scripts.backfill_historical import HistoricalBackfill
            bf = HistoricalBackfill()
            has = bf._has_data("nrl", [2023])
            self.assertFalse(has, "Should return False for nonexistent data dir")


if __name__ == "__main__":
    unittest.main()

