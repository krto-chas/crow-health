from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from secrets import compare_digest
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from crow_health.analytics import AnalyticsService
from crow_health.apple_health.intake import AppleHealthManifestIntake
from crow_health.catalog import CatalogQuery, ObservationCatalog
from crow_health.registry import UnknownMetricError, default_metric_registry
from crow_health.secrets import secret
from crow_health.snapshot import SnapshotQuery, SnapshotService
from crow_health.statistics import DescriptiveStatistics, StatisticsQuery
from crow_health.storage import JsonlObservationIndex, JsonlObservationStore, ObservationStore
from crow_health.storage.postgres import PostgresStore
from crow_health.timeline import ObservationTimeline, QuerySource, TimelineQuery

API_VERSION = "crow-health.api.v1"
ObservedFromQuery = Annotated[datetime | None, Query(alias="from")]
ObservedToQuery = Annotated[datetime | None, Query(alias="to")]
WindowDaysQuery = Annotated[int, Query(ge=1)]


def create_app(
    *,
    read_token: str | None = None,
    database_url: str | None = None,
    store_path: Path | None = None,
    index_path: Path | None = None,
    apple_health_intake_root: Path | None = None,
    apple_health_intake_token: str | None = None,
) -> FastAPI:
    store = store_path or Path(os.getenv("CROW_HEALTH_STORE", "data/observations.jsonl"))
    configured_index = index_path or _optional_path(os.getenv("CROW_HEALTH_INDEX"))
    intake_root = apple_health_intake_root or Path(
        os.getenv("CROW_HEALTH_APPLE_MANIFEST_ROOT", "data/evidence/apple-health-manifests")
    )
    intake_token = apple_health_intake_token or secret("CROW_HEALTH_APPLE_MANIFEST_TOKEN")
    intake = AppleHealthManifestIntake(intake_root, intake_token) if intake_token else None
    registry = default_metric_registry()
    access = read_token or secret("CROW_HEALTH_READ_TOKEN")
    if access and access == intake_token:
        raise ValueError("Separate read and intake credentials required")
    dsn = database_url or secret("CROW_HEALTH_DATABASE_URL")
    observation_store: ObservationStore
    observation_index: QuerySource
    if dsn:
        pg = PostgresStore(dsn)
        observation_store = pg
        observation_index = pg
    else:
        observation_store = JsonlObservationStore(store)
        observation_index = JsonlObservationIndex(store, configured_index)
    timeline = ObservationTimeline(observation_index)
    statistics = DescriptiveStatistics(timeline)
    analytics = AnalyticsService(statistics)
    snapshots = SnapshotService(statistics, analytics, registry)

    app = FastAPI(
        title="Crow Health API",
        version=API_VERSION,
        description="Read access to Crow Health data plus authenticated evidence intake.",
    )

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.scope["path"] not in ("/health", "/v1/apple-health/manifests"):
            if not access:
                return JSONResponse({"detail": "Read access disabled"}, status_code=503)
            if not compare_digest(
                request.headers.get("authorization", "").encode(), f"Bearer {access}".encode()
            ):
                return JSONResponse(
                    {"detail": "Unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "api_version": API_VERSION}

    @app.post("/v1/apple-health/manifests", status_code=201)
    def ingest_apple_health_manifest(
        payload: dict[str, Any],
        authorization: Annotated[str | None, Header()] = None,
    ) -> Any:
        if intake is None:
            raise HTTPException(status_code=503, detail="Apple Health manifest intake is disabled")
        try:
            intake.authorize(authorization)
            result = intake.ingest(payload)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return jsonable_encoder(result.to_dict())

    @app.get("/v1/registry")
    def metric_registry(category: str | None = None, metric: str | None = None) -> Any:
        definitions = registry.list(category=category, metric=metric)
        if metric is not None and not definitions:
            raise HTTPException(status_code=404, detail=f"Unknown metric: {metric}")
        return jsonable_encoder([asdict(item) for item in definitions])

    @app.get("/v1/catalog")
    def catalog(
        metric_prefix: str | None = None,
        source_evidence_id: str | None = None,
        parser_name: str | None = None,
    ) -> Any:
        result = ObservationCatalog(observation_store).build(
            CatalogQuery(
                metric_prefix=metric_prefix,
                source_evidence_id=source_evidence_id,
                parser_name=parser_name,
            )
        )
        return jsonable_encoder(asdict(result))

    @app.get("/v1/timeline")
    def timeline_query(
        day: date | None = None,
        observed_from: ObservedFromQuery = None,
        observed_to: ObservedToQuery = None,
        source_evidence_id: str | None = None,
        parser_name: str | None = None,
        metric_prefix: str | None = None,
    ) -> Any:
        result = timeline.query(
            TimelineQuery(
                day=day,
                observed_from=observed_from,
                observed_to=observed_to,
                source_evidence_id=source_evidence_id,
                parser_name=parser_name,
                metric_prefix=metric_prefix,
            )
        )
        return jsonable_encoder(asdict(result))

    @app.get("/v1/statistics/{metric}")
    def metric_statistics(
        metric: str,
        observed_from: ObservedFromQuery = None,
        observed_to: ObservedToQuery = None,
        source_evidence_id: str | None = None,
        parser_name: str | None = None,
    ) -> Any:
        _require_metric(metric)
        result = statistics.summarize(
            StatisticsQuery(
                metric=metric,
                observed_from=observed_from,
                observed_to=observed_to,
                source_evidence_id=source_evidence_id,
                parser_name=parser_name,
            )
        )
        return jsonable_encoder(asdict(result))

    @app.get("/v1/snapshot")
    def snapshot(
        metric: Annotated[list[str], Query()],
        observed_from: ObservedFromQuery = None,
        observed_to: ObservedToQuery = None,
        source_evidence_id: str | None = None,
        parser_name: str | None = None,
        window_days: WindowDaysQuery = 7,
    ) -> Any:
        try:
            result = snapshots.build(
                SnapshotQuery(
                    metrics=tuple(metric),
                    observed_from=observed_from,
                    observed_to=observed_to,
                    source_evidence_id=source_evidence_id,
                    parser_name=parser_name,
                    moving_average_window_days=window_days,
                )
            )
        except UnknownMetricError as exc:
            raise HTTPException(status_code=404, detail=f"Unknown metric: {exc.args[0]}") from exc
        return jsonable_encoder(result.to_dict())

    def _require_metric(metric: str) -> None:
        try:
            registry.get(metric)
        except UnknownMetricError as exc:
            raise HTTPException(status_code=404, detail=f"Unknown metric: {metric}") from exc

    return app


def _optional_path(value: str | None) -> Path | None:
    return Path(value) if value else None


app = create_app()
