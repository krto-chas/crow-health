import os
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from crow_health.api import create_app
from crow_health.evidence.models import Observation
from crow_health.statistics import DescriptiveStatistics, StatisticsQuery
from crow_health.storage import (
    JsonlObservationIndex,
    JsonlObservationStore,
    ObservationConflictError,
    ObservationQuery,
)
from crow_health.storage.postgres import PostgresStore, migrate
from crow_health.timeline import ObservationTimeline, TimelineQuery

start = datetime(2026, 3, 28, 21, 30, tzinfo=UTC)
end = start + timedelta(hours=8)
day = date(2026, 3, 29)


def sample():
    return Observation(
        uuid4().hex,
        "proof",
        "sleep.json",
        "sleep.deep_seconds",
        4200,
        "s",
        start,
        end,
        "garmin-sleep",
        "2",
        start,
        end,
        day,
        "Europe/Stockholm",
    )


def test_night_and_stale_index(tmp_path):
    path = tmp_path / "rows"
    store = JsonlObservationStore(path)
    index = JsonlObservationIndex(path)
    index.rebuild()
    row = sample()
    store.append((row,))
    assert store.append((replace(row, imported_at=end + timedelta(days=1)),)).existing == 1
    assert store.all() == (row,)
    timeline = ObservationTimeline(index)
    assert timeline.query(TimelineQuery(day=day)).observation_count == 1
    assert timeline.query(TimelineQuery(day=start.date())).observation_count == 0
    assert (
        DescriptiveStatistics(timeline).summarize(StatisticsQuery(metric=row.metric)).daily[0].day
        == day
    )


@pytest.mark.parametrize(
    ("month", "date_number", "hour", "expected"),
    [(3, 28, 23, 29), (3, 29, 22, 30), (10, 24, 22, 25), (10, 25, 22, 25)],
)
def test_stockholm_dst(month, date_number, hour, expected):
    obs = replace(
        sample(),
        calendar_date=None,
        observed_at=datetime(2026, month, date_number, hour, tzinfo=UTC),
    )
    assert obs.analysis_day().day == expected


def test_read_boundary(monkeypatch):
    for suffix in ("", "_FILE"):
        monkeypatch.delenv("CROW_HEALTH_READ_TOKEN" + suffix, raising=False)
    assert TestClient(create_app()).get("/v1/catalog").status_code == 503
    client = TestClient(create_app(read_token="reader", apple_health_intake_token="writer"))
    assert "runtime" not in client.get("/health").json()
    for path in (
        "/v1/catalog",
        "/v1/snapshot",
        "/v1/statistics/sleep.deep_seconds",
        "/v1/registry",
        "/v1/timeline",
        "/openapi.json",
        "/docs",
    ):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer writer"}).status_code == 401
    assert (
        client.get("/v1/registry", headers={"Authorization": "Bearer reader"}).headers[
            "cache-control"
        ]
        == "no-store"
    )
    with pytest.raises(ValueError):
        create_app(read_token="same", apple_health_intake_token="same")


@pytest.mark.skipif(not os.getenv("CROW_TEST_DSN"), reason="requires isolated PostgreSQL")
def test_pg_roundtrip(tmp_path):
    dsn = os.environ["CROW_TEST_DSN"]
    target = PostgresStore(dsn)
    path = tmp_path / "rows"
    row = sample()
    JsonlObservationStore(path).append((row,))
    original = path.read_bytes()
    assert migrate(path, target).inserted == 1
    assert migrate(path, target).existing == 1
    assert target.get(row.observation_id) == row
    assert row in target.query(
        ObservationQuery(metric=row.metric, observed_from=start, observed_to=end)
    )
    other = sample()
    with pytest.raises(ObservationConflictError):
        target.append((other, replace(row, value=1)))
    assert target.get(other.observation_id) is None
    assert path.read_bytes() == original
    api = TestClient(create_app(database_url=dsn, read_token="reader"))
    assert (
        api.get(
            "/v1/timeline",
            params={"day": day.isoformat()},
            headers={"Authorization": "Bearer reader"},
        ).json()["observation_count"]
        >= 1
    )


def test_changed_prefix_is_not_an_append(tmp_path):
    path = tmp_path / "store.jsonl"
    row = sample()
    JsonlObservationStore(path).append((row,))
    index = JsonlObservationIndex(path)
    index.rebuild()
    path.write_bytes(
        path.read_bytes().replace(row.observation_id.encode(), b"different").replace(b"\n", b"\r\n")
    )
    with pytest.raises(ValueError, match="does not match"):
        index.query(ObservationQuery())


def test_valid_append_preserves_index_prefix(tmp_path):
    path = tmp_path / "store.jsonl"
    store = JsonlObservationStore(path)
    index = JsonlObservationIndex(path)
    first, second = sample(), sample()
    store.append((first,))
    index.rebuild()
    store.append((second,))
    assert index.query(ObservationQuery()) == (first, second)
