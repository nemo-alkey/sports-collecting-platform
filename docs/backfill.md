# Historical Data Backfill

## Overview

The platform supports backfilling historical results from public datasets
for all six sports.  The backfill pipeline:

1. Downloads CSV/JSON files from public sources
2. Parses them into normalised event dicts
3. Upserts events into the database (insert-or-update via `external_id`)

## Downloading Data

### Automated download

```bash
# Download all sports (interactive prompt)
python scripts/download_historical_data.py

# Skip prompt
python scripts/download_historical_data.py --accept-license

# Single sport
python scripts/download_historical_data.py --sport mlb --year 2023
```

### Supported sources

| Sport | Source | Format | License |
|---|---|---|---|
| MLB | Stats API (`statsapi.mlb.com`) | JSON | Public domain |
| NRL | Kaggle "jaypeedevlin/nrl-match-data" | CSV | CC0 |
| AFL | GitHub `jimmyday12/fitzRoy` mirror | CSV | CC-BY |
| FIFA | Kaggle "jfjelstul/worldcup" | CSV | CC0 |
| NASCAR | Racing Reference (manual download) | CSV | Fair use |
| IndyCar | Racing Reference (manual download) | CSV | Fair use |

### Manual download locations

If automated download fails, place files in these locations:

```
data/historical/
├── mlb/
│   └── schedule_2023.json
├── nrl/
│   └── nrl_matches.csv          (or nrl_matches_2023.csv)
├── afl/
│   └── afl_matches.csv          (or afl_matches_2023.csv)
├── fifa/
│   └── WorldCupMatches.csv
├── nascar/
│   └── races_2023.csv
└── indycar/
    └── races_2023.csv
```

Set `SPORTS_DATA_DIR` environment variable to override the default
`data/historical/` path.

## Running the Backfill

### Full backfill

```bash
python scripts/backfill_historical.py
```

### Incremental mode

```bash
python scripts/backfill_historical.py --incremental
```
Skips seasons that have already been loaded (tracked via an internal
completed-set; resets on restart).

### Single sport / year

```bash
python scripts/backfill_historical.py --sport nrl --year 2023
```

### Dry run

```bash
python scripts/backfill_historical.py --dry-run
```
Prints what would be inserted without modifying the database.

### Verification

```bash
python scripts/backfill_historical.py --verify
```
After insertion, runs data quality checks and prints a report.

### Docker

```bash
docker compose exec app python scripts/backfill_historical.py --verify
```

## Expected Row Counts (per season)

| Sport | Expected events |
|---|---|
| MLB | ~2,430 (162 per team) |
| NRL | ~201 (24 rounds) |
| AFL | ~207 (23 rounds) |
| FIFA World Cup | 64 (single tournament) |
| NASCAR | ~36 (races per season) |
| IndyCar | ~17 (races per season) |

If your row counts are significantly below these (e.g., <80%), check
that the CSV files are complete and correctly formatted.

## CSV Format Requirements

### NRL / AFL (`nrl_matches.csv` / `afl_matches.csv`)

Required columns:
- `season` (integer)
- `round` (integer or string)
- `date` (YYYY-MM-DD)
- `home_team` (string)
- `away_team` (string)
- `home_score` (integer)
- `away_score` (integer)
- `venue` (string, optional)

### FIFA (`WorldCupMatches.csv`)

Required columns:
- `Year` (integer)
- `Stage` (string)
- `Home Team Name` (string)
- `Away Team Name` (string)
- `Home Team Goals` (integer)
- `Away Team Goals` (integer)

### Motorsports (`races_2023.csv`)

Required columns:
- `Date` (string)
- `Track` (string)
- `Laps` (integer)
- `Winner` (string)
- `Pole` (string)

## Troubleshooting

**"No historical data files found"**: Run `download_historical_data.py`
first or set `SPORTS_DATA_DIR` correctly.

**"Data loaders not available"**: The `scripts/data_loaders.py` module
imports may fail if dependencies are missing.  Ensure `kagglehub` is
installed for Kaggle datasets.

**Kaggle downloads fail**: Install `kagglehub` and set up your Kaggle
API credentials:
```bash
pip install kagglehub
kagglehub login
```
