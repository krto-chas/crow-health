# Crow Health · RC1 passes 7–12

Single-owner health data tools for personal, non-commercial use. Import historical Garmin sleep exports, inspect current Personal API data manually and read statistics through an authenticated FastAPI service. No diagnosis or prediction.

See [status](docs/STATUS.md), [personal collection and migration](docs/PERSONAL.md) and [deployment](docs/DEPLOYMENT.md). Existing clients must configure a read credential before upgrading.

## Windows / Git Bash

```bash
python -m venv .venv
source .venv/Scripts/activate
python -m pip install -e '.[dev]'
pytest -q
crow-health archive-export "/c/path/to/garmin.zip"
crow-health inventory-export "/c/path/to/garmin.zip"
crow-health profile-export "/c/path/to/garmin.zip"
crow-health inspect-json "/c/path/to/garmin.zip" \
  "DI_CONNECT/DI-Connect-Wellness/<sleep-file>.json" \
  --output data/sleep_schema_profile.json
```

## Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
pytest -q
```

`inspect-json` records field paths, observed JSON types, occurrence counts and missing-field counts. It deliberately excludes source values. The output is a schema observation, not a parser contract.

Generated inventory/profile files may contain filenames or identifiers. Treat them as personal data and do not commit them.
