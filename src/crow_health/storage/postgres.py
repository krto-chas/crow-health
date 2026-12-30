"""Single-owner observation database. Schema and migration are explicit operations."""

import argparse
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from crow_health.evidence.models import Observation
from crow_health.secrets import secret
from crow_health.storage import (
    JsonlObservationStore,
    ObservationConflictError,
    ObservationQuery,
    StoreResult,
)
from crow_health.storage.observations import _from_dict, _to_dict, same_observation

SCHEMA = """
CREATE TABLE IF NOT EXISTS crow_observations_v1(
    id text PRIMARY KEY, metric text NOT NULL, observed_at timestamptz,
    payload jsonb NOT NULL CHECK (payload->>'observation_id'=id)
);
CREATE INDEX IF NOT EXISTS crow_metric_time_v1 ON crow_observations_v1(metric,observed_at);
"""


class PostgresStore:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def initialize(self) -> None:
        with psycopg.connect(self._dsn) as db:
            db.execute(SCHEMA)

    def append(self, observations: tuple[Observation, ...]) -> StoreResult:
        count = 0
        with psycopg.connect(self._dsn) as db:
            for obs in observations:
                if obs.observed_at and obs.observed_at.tzinfo is None:
                    raise ValueError("Cannot migrate naive timestamp")
                payload = _to_dict(obs)
                inserted = db.execute(
                    "INSERT INTO crow_observations_v1(id,metric,observed_at,payload) VALUES (%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING",
                    (obs.observation_id, obs.metric, obs.observed_at, Jsonb(payload)),
                ).rowcount
                if not inserted:
                    row = db.execute(
                        "SELECT payload FROM crow_observations_v1 WHERE id=%s",
                        (obs.observation_id,),
                    ).fetchone()
                    if not row or not same_observation(_from_dict(row[0]), obs):
                        raise ObservationConflictError(
                            "Conflicting observation ID, transaction rolled back"
                        )
                count += inserted
        return StoreResult(count, len(observations) - count)

    def get(self, observation_id: str) -> Observation | None:
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT payload FROM crow_observations_v1 WHERE id=%s", (observation_id,)
            ).fetchone()
            return _from_dict(row[0]) if row else None

    def all(self) -> tuple[Observation, ...]:
        return self.query(ObservationQuery())

    def query(self, query: ObservationQuery) -> tuple[Observation, ...]:
        with psycopg.connect(self._dsn) as db:
            rows = db.execute(
                """SELECT payload FROM crow_observations_v1 WHERE
                (%(metric)s::text IS NULL OR metric=%(metric)s)
                AND (%(source)s::text IS NULL OR payload->>'source_evidence_id'=%(source)s)
                AND (%(parser)s::text IS NULL OR payload->>'parser_name'=%(parser)s)
                AND (%(start)s::timestamptz IS NULL OR observed_at >= %(start)s)
                AND (%(end)s::timestamptz IS NULL OR observed_at <= %(end)s)
                ORDER BY observed_at,id""",
                {
                    "metric": query.metric,
                    "source": query.source_evidence_id,
                    "parser": query.parser_name,
                    "start": query.observed_from,
                    "end": query.observed_to,
                },
            )
            return tuple(_from_dict(row[0]) for row in rows)


def migrate(path: Path, target: PostgresStore) -> StoreResult:
    if not path.is_file():
        raise ValueError("Missing JSONL source")
    rows = JsonlObservationStore(path).all()
    target.initialize()
    result = target.append(rows)
    check = {o.observation_id: o for o in target.all()}
    if any(check.get(o.observation_id) != o for o in rows):
        raise RuntimeError("Verification failed. Keep source active.")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    dsn = secret("CROW_HEALTH_DATABASE_URL")
    if not dsn:
        parser.error("Configure CROW_HEALTH_DATABASE_URL_FILE")
    try:
        print(migrate(args.source, PostgresStore(dsn)))
    except (OSError, ValueError, TypeError, psycopg.Error, RuntimeError):
        raise SystemExit(
            "Migration failed. Check source, schema and credentials before switching."
        ) from None
