# Private setup and verification

Install with Python 3.11+ and `python -m pip install -e ".[dev]"`. Use a private directory outside the checkout. Use mode 0700 for directories and 0600 for files, owned by the service account. On Windows restrict ACLs to the account running the commands. Set each credential by file or environment variable, never both. Never put secrets into shell arguments or version control.

## Configure API reads

On Debian, as the service account with the directory already provisioned, generate a unique read token once.

```bash
umask 077
python -c 'import secrets; open("/srv/crow-config/health/api/read-token","x").write(secrets.token_urlsafe(32))'
```

Set `CROW_HEALTH_READ_TOKEN_FILE=/run/crow/read-token` in the Compose .env file and recreate the container. Outside Compose use the actual host path. Send the value as an Authorization Bearer header over TLS or loopback. Missing configuration disables reads. Restart after rotation. The Apple POST uses its own secret. Never share credentials between services.

## Check a day before saving data

Review the [personal terms and FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/) and [Swagger](https://developer.garmin.com/gc-developer-program/personal/swagger-docs/). Place the personal key alone in a private file outside the API mount. Use dates on which your watch synced. The following example queries one day.

```bash
export CROW_HEALTH_GARMIN_KEY_FILE=/srv/crow-config/health/collector/garmin-key
crow-health-garmin 2026-12-29 sleep pulse hrv stress battery
crow-health-garmin 2026-12-29 sleep --archive /srv/crow-data/health/evidence/personal
```

Default output contains schema paths, types and counts. Treat field names as private. Compare a recent day, an older day and a night spanning midnight with the account export. Check missing fields and sample counts. An empty response cannot establish a history limit. No bulk download or scheduled retry occurs. On 429 stop and respect the wait interval. A 401 on a data request triggers one new token exchange. Revoke compromised keys in Connect and replace the file.

Archive mode stores successful JSON response bodies after HTTP decoding without reserialization. A SHA-256 filename identifies content. Each retrieval creates a manifest with source, day, capture time, size and digest. Use a filesystem supporting hard links. Protect the directory and backups with host encryption. The archive is not a normalized observation store.

## Move a frozen JSONL snapshot

Stop writers and back up the source. Provision a private PostgreSQL database and a role allowed to create the table and index. Use verified TLS for remote connections. Put its connection URI in a private file. Test on a copy first.

```bash
export CROW_HEALTH_DATABASE_URL_FILE=/srv/crow-config/health/api/database-url
crow-health-migrate /srv/crow-data/health/observations/observations.jsonl
```

The migration reads the snapshot into memory, creates the schema, copies the batch in one transaction and compares all source rows after commit. Conflicts roll back the batch. A failed verification requires investigation before cutover. The command leaves JSONL untouched. Repeating the same snapshot reports existing rows. For the API prefer a separate read-only connection file with SELECT permission. Set `CROW_HEALTH_DATABASE_URL_FILE=/run/crow/read-url` in Compose and recreate. Check catalog counts and a known night. To roll back, clear the database configuration and recreate while the JSONL snapshot is still current. Offline ZIP imports continue writing JSONL, so repeat migration after offline imports. No dual writes.

Day filters and daily summaries prefer the supplied calendar date, then the named zone, then the stored timestamp date. Explicit timestamp ranges filter by observation time. Old rows lack interval metadata. Migration preserves them as recorded. For corrected historical nights, reparse original ZIPs into a fresh store and compare before switching. Same IDs with changed measurements or metadata raise a conflict. Different evidence IDs remain separate for reconciliation.
