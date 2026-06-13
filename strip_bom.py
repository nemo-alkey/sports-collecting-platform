import pathlib

root = pathlib.Path(r"D:\Projects\sports_collecting_platform")
files = [
    "sports/afl/collector.py", "sports/nrl/collector.py",
    "sports/nascar/collector.py", "sports/fifa_worldcup/collector.py",
    "sports/mlb/collector.py",
    "tests/test_afl_collector.py", "tests/test_nrl_collector.py",
    "tests/test_nascar_collector.py", "tests/test_mlb_collector.py",
    "tests/test_fifa_worldcup_collector.py", "tests/test_indycar_collector.py",
    "tests/test_live_scraper.py", "tests/test_pipelines.py",
]

for f in files:
    p = root / f
    if p.exists():
        raw = p.read_bytes()
        if raw.startswith(b'\xef\xbb\xbf'):
            p.write_bytes(raw[3:])
            print(f"Stripped BOM: {f}")
        else:
            print(f"No BOM: {f}")
