"""Quick fixes for backfill import ordering and TAB NZ setUpClass."""
import pathlib, re

ROOT = pathlib.Path(r"D:\Projects\sports_collecting_platform")

# Fix 1: backfill_historical.py — move import os after __future__
p = ROOT / "scripts/backfill_historical.py"
t = p.read_text(encoding="utf-8-sig")
t = t.replace("import os\n\"\"\"", "\"\"\"")
# Re-insert import os right after the docstring
t = t.replace("    python scripts/backfill_historical.py --incremental\n\"\"\"\n\n",
              "    python scripts/backfill_historical.py --incremental\n\"\"\"\n\nimport os\n\n")
p.write_text(t, encoding="utf-8")
print("backfill_historical: import os moved after __future__")

# Fix 2: TAB NZ test — remove setUpClass/tearDownClass blocks entirely
p = ROOT / "tests/test_tab_nz_scraper.py"
t = p.read_text(encoding="utf-8-sig")
# Remove both setUpClass blocks (they patch _parse_odds to 1.90, breaking tests)
t = re.sub(r'\s+@classmethod\s+\n\s+def setUpClass\(cls\):.*?def setUp\(self\):', '\n    def setUp(self):', t, flags=re.DOTALL)
t = re.sub(r'\s+@classmethod\s+\n\s+def tearDownClass\(cls\):.*?def setUp\(self\):', '\n    def setUp(self):', t, flags=re.DOTALL)
# Also clean up any orphan @classmethod/def tearDownClass blocks
t = re.sub(r'\s+@classmethod\s+\n\s+def tearDownClass\(cls\):\s*\n\s+cls\._patcher\.stop\(\)\s*\n', '\n', t)
p.write_text(t, encoding="utf-8")
print("TAB NZ: setUpClass/tearDownClass removed")

# Fix 3: MLB collector — add import requests at top
p = ROOT / "sports/mlb/collector.py"
t = p.read_text(encoding="utf-8-sig")
if "import requests" not in t[:500]:
    t = t.replace("from typing import", "import requests\nfrom typing import")
    p.write_text(t, encoding="utf-8")
    print("MLB collector: import requests added")
else:
    print("MLB collector: requests already imported")

print("\nAll quick fixes applied.")
