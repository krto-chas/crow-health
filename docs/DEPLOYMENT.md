# Crow Health container deployment

This deployment keeps application code under `/opt/crow/health` and persistent health data under `/srv/crow-data/health`.

## Host prerequisites

- Debian server with Docker Engine and the Docker Compose plugin.
- `/srv/crow-data/health/observations`
- `/srv/crow-data/health/evidence`
- `/srv/crow-data/health/exports`
- `/srv/crow-data/health/backups`
- The host account running Docker must be able to write the Crow Health data directories.

## First deployment

Clone the repository into the deployment root:

```bash
cd /opt/crow/health
git clone https://github.com/krto-chas/crow-health.git crow-health
cd crow-health
```

Create the local environment file:

```bash
cp .env.example .env
```

Determine the host UID and GID used for persistent writes:

```bash
id -u
id -g
```

Set `CROW_HEALTH_UID` and `CROW_HEALTH_GID` in `.env` to those values. The defaults are `1000:1000`.

Keep the default loopback binding. Use a TLS reverse proxy for remote access. The read API and OpenAPI documentation return 503 until configured. Create /srv/crow-config/health/api for the container UID, mode 0700. Follow [credential and migration steps](PERSONAL.md) before switching backends. Keep the Garmin key outside the web container.

If Apple Health manifest intake is intentionally enabled, set a strong `CROW_HEALTH_APPLE_MANIFEST_TOKEN` in `.env`. Do not commit `.env`.

Build and start:

```bash
docker compose build
docker compose up -d
```

Verify:

```bash
docker compose ps
docker compose logs --tail=100 crow-health
curl http://127.0.0.1:8000/health
```

When a LAN bind address is configured, replace `127.0.0.1` with that address for the external verification request.

## Persistent paths

The container uses these host-backed paths:

```text
/srv/crow-data/health/observations/observations.jsonl
/srv/crow-data/health/observations/observations.index.jsonl
/srv/crow-data/health/evidence/apple-health-manifests/
```

Removing or rebuilding the container does not remove those files.

## Updating

After a reviewed change has been merged:

```bash
cd /opt/crow/health/crow-health
git pull --ff-only
docker compose build --pull
docker compose up -d
```

Then repeat the health and log checks before considering the deployment updated.

## Stopping

```bash
docker compose down
```

`docker compose down` removes the container and network but not the bind-mounted Crow Health data under `/srv/crow-data/health`.

## Evidence boundary

The health endpoint indicates process liveness only. Verify an authenticated statistics query after startup. Compose supplies the API, not the database server, TLS, backups or background collection.
