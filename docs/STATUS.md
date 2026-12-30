# RC1 status

The ZIP importer normalizes Garmin sleep records. JSONL remains the offline default. The API supports PostgreSQL after explicit migration. Catalog, timeline, descriptive statistics, trends, snapshots and MQTT message generation are available. Apple intake accepts manifests only.

| Pass | Implemented | Operational check |
| --- | --- | --- |
| 7 | Updated documentation and formatting | Run pytest, Ruff and mypy |
| 8 | Personal API feasibility v2 and per-day field inventory | Compare real responses with export |
| 9 | Fail-closed reads, separate intake and secret files | Provision secrets and TLS |
| 10 | PostgreSQL schema, migration, validation and API selection | Back up and verify isolated copy first |
| 11 | Calendar dates, intervals, timezone handling, duplicate checks and index fallback | Rebuild legacy nights separately if needed |
| 12 | Manual Garmin client and optional raw archive | Confirm device coverage |

Pass 13 will schedule synchronization. Normalization of Personal API payloads belongs to pass 14. There is no automatic delivery to MQTT, dashboard or background HealthKit export.
