from __future__ import annotations

import hmac
import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

import psycopg
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from feature_store.api.cache import FeatureResponseCache, cache_key
from feature_store.database import connect
from feature_store.materialize.gold_sync import sync_enabled_gold_sources
from feature_store.materialize.runner import materialize_report
from feature_store.readiness import FEATURE_READINESS, READINESS_AS_OF

app = FastAPI(title="Space Mission Feature Store", version="1.1.0")
_CLIMATE_FEATURE_VIEWS = {
    "air_quality_aoi_daily",
    "trace_gas_column_aoi_daily",
    "dust_aoi_daily",
    "climate_indicator_aoi_daily",
    "vegetation_health_aoi_daily",
    "wildfire_aoi_daily",
}
#: Readiness "use" values approved for online (serving-time) retrieval. Views
#: approved for training/research only are refused online (HTTP 409).
_ONLINE_USES = {"pipeline_validation", "catalog_discovery_only", "training_and_online_scoped"}
_MAX_TRAINING_ROWS = 5000
_cache = FeatureResponseCache(
    ttl_seconds=float(os.environ.get("FEATURE_STORE_CACHE_TTL_SECONDS", "2")),
    stale_seconds=float(os.environ.get("FEATURE_STORE_CACHE_STALE_SECONDS", "60")),
)


class OnlineFeatureRequest(BaseModel):
    feature_refs: list[str] = Field(min_length=1, max_length=50)
    entity_rows: list[dict[str, Any]] = Field(min_length=1, max_length=500)


class MaterializationRequest(BaseModel):
    start_date: datetime | None = None
    end_date: datetime | None = None
    incremental: bool = True


class HistoricalFeatureRequest(BaseModel):
    feature_refs: list[str] = Field(min_length=1, max_length=100)
    entity_rows: list[dict[str, Any]] = Field(min_length=1, max_length=_MAX_TRAINING_ROWS)


def _observation_end(raw_date: Any) -> datetime:
    """End of the observation period: a date-only feature_date closes at next midnight."""
    text = str(raw_date)
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if len(text) == 10:
        parsed += timedelta(days=1)
    return parsed.astimezone(timezone.utc)


@lru_cache(maxsize=1)
def _store():
    from feast import FeatureStore

    return FeatureStore(
        repo_path=os.environ.get(
            "FEAST_REPO_PATH",
            str(os.path.join(os.path.dirname(__file__), "..", "feature_repo")),
        )
    )


def _view_names(feature_refs: list[str]) -> list[str]:
    names = []
    for reference in feature_refs:
        view_name, separator, field_name = reference.partition(":")
        if not separator or not view_name or not field_name:
            raise HTTPException(
                status_code=422,
                detail=f"Feature references must use 'feature_view:field' format: {reference!r}",
            )
        if view_name not in FEATURE_READINESS:
            raise HTTPException(status_code=404, detail=f"Unknown feature view: {view_name}")
        if view_name not in names:
            names.append(view_name)
    return names


def _readiness_payload(view_names: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "view": (entry := FEATURE_READINESS[name]).view,
            "status": entry.status,
            "allowed_use": entry.use,
            "blocker": entry.blocker,
            "work_package": entry.work_package,
            "sla_hours": entry.max_age_hours,
            "publication_sla_minutes": entry.publication_sla_minutes,
            "availability_lag_hours": entry.availability_lag_hours,
            "online_serving": entry.status != "blocked" and entry.use in _ONLINE_USES,
        }
        for name in view_names
    ]


def _field_values(
    feature_values: dict[str, Any],
    *,
    view_name: str,
    field_name: str,
    allow_unqualified: bool,
) -> list[Any]:
    accepted_names = {
        f"{view_name}:{field_name}",
        f"{view_name}__{field_name}",
    }
    if allow_unqualified:
        accepted_names.add(field_name)
    return [
        value
        for result_name, values in feature_values.items()
        if result_name in accepted_names
        for value in values
    ]


def _freshness_payload(
    feature_refs: list[str],
    feature_values: dict[str, Any],
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    report = []
    view_names = _view_names(feature_refs)
    for name in view_names:
        entry = FEATURE_READINESS[name]
        dates = _field_values(
            feature_values,
            view_name=name,
            field_name="feature_date",
            allow_unqualified=len(view_names) == 1,
        )
        observation_ages = []
        for raw_date in dates:
            if raw_date is None:
                continue
            observation_ages.append(
                max(0.0, (now - _observation_end(raw_date)).total_seconds() / 3600)
            )
        publication_ages = []
        if entry.publication_sla_minutes is not None:
            publication_dates = _field_values(
                feature_values,
                view_name=name,
                field_name="source_published_at",
                allow_unqualified=len(view_names) == 1,
            )
            for raw_date in publication_dates:
                if raw_date is None:
                    continue
                parsed = datetime.fromisoformat(str(raw_date))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                publication_ages.append(
                    max(
                        0.0,
                        (now - parsed.astimezone(timezone.utc)).total_seconds() / 60,
                    )
                )
        max_observation_age = max(observation_ages) if observation_ages else None
        max_publication_age = max(publication_ages) if publication_ages else None
        report.append(
            {
                "view": name,
                "max_observed_age_hours": max_observation_age,
                "sla_hours": entry.max_age_hours,
                "status": (
                    "unknown"
                    if max_observation_age is None
                    else "stale"
                    if max_observation_age > entry.max_age_hours
                    else "within_sla"
                ),
                "max_source_publication_age_minutes": max_publication_age,
                "publication_sla_minutes": entry.publication_sla_minutes,
                "publication_status": (
                    "not_applicable"
                    if entry.publication_sla_minutes is None
                    else "unknown"
                    if max_publication_age is None
                    else "stale"
                    if max_publication_age > entry.publication_sla_minutes
                    else "within_sla"
                ),
            }
        )
    return report


@app.get("/health")
def health() -> dict[str, str]:
    try:
        with connect() as connection:
            connection.execute("SELECT 1")
    except psycopg.Error as error:
        raise HTTPException(status_code=503, detail="PostgreSQL feature store is unavailable.") from error
    return {"status": "ok", "feature_store": "feast"}


@app.get("/readiness")
def readiness() -> dict[str, Any]:
    return {
        "as_of": READINESS_AS_OF,
        "features": _readiness_payload(list(FEATURE_READINESS)),
    }


@app.post("/features/online")
def get_online_features(request: OnlineFeatureRequest) -> dict[str, Any]:
    view_names = _view_names(request.feature_refs)
    blocked = [
        FEATURE_READINESS[name]
        for name in view_names
        if FEATURE_READINESS[name].status == "blocked"
    ]
    if blocked:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Feature retrieval is blocked by the analysis-readiness gate.",
                "features": [
                    {
                        "view": entry.view,
                        "work_package": entry.work_package,
                        "blocker": entry.blocker,
                    }
                    for entry in blocked
                ],
            },
        )
    offline_only = [
        FEATURE_READINESS[name]
        for name in view_names
        if FEATURE_READINESS[name].use not in _ONLINE_USES
    ]
    if offline_only:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Feature view is approved for offline training/research only.",
                "features": [
                    {"view": entry.view, "allowed_use": entry.use} for entry in offline_only
                ],
            },
        )

    payload = request.model_dump(mode="json")
    key = cache_key(payload)
    cached, stale = _cache.get(key)
    if cached is not None:
        cached["cache"] = "hit"
        cached["degraded"] = False
        return cached

    requested_refs = set(request.feature_refs)
    hidden_refs = []
    for name in view_names:
        fields = ["feature_date"]
        if name in _CLIMATE_FEATURE_VIEWS:
            fields.append("source_published_at")
        hidden_refs.extend(
            f"{name}:{field_name}"
            for field_name in fields
            if f"{name}:{field_name}" not in requested_refs
        )
    try:
        values = _store().get_online_features(
            features=[*request.feature_refs, *hidden_refs],
            entity_rows=request.entity_rows,
            full_feature_names=True,
        ).to_dict()
    except (psycopg.Error, SQLAlchemyError) as error:
        fallback, is_stale = _cache.get(key, allow_stale=True)
        if fallback is None or not is_stale:
            raise HTTPException(
                status_code=503,
                detail="Online feature retrieval failed and no valid cached response is available.",
            ) from error
        fallback["cache"] = "stale_fallback"
        fallback["degraded"] = True
        fallback["fallback_reason"] = "PostgreSQL retrieval failed; cached response is explicitly stale."
        return fallback

    hidden_output_names = set()
    for reference in hidden_refs:
        view_name, _, field_name = reference.partition(":")
        hidden_output_names.update(
            {
                f"{view_name}__{field_name}",
                f"{view_name}:{field_name}",
            }
        )
        if len(view_names) == 1:
            hidden_output_names.add(field_name)
    visible_values = {
        field_name: field_values
        for field_name, field_values in values.items()
        if field_name not in hidden_output_names
    }
    response = {
        "features": visible_values,
        "readiness": _readiness_payload(view_names),
        "freshness": _freshness_payload(request.feature_refs, values),
        "served_at": datetime.now(timezone.utc).isoformat(),
        "cache": "miss",
        "degraded": False,
    }
    _cache.put(key, response)
    return response


_VIEW_TABLES = {
    "air_quality_aoi_daily": "source_air_quality_daily",
    "trace_gas_column_aoi_daily": "source_trace_gas_daily",
    "dust_aoi_daily": "source_dust_daily",
    "climate_indicator_aoi_daily": "source_climate_indicator_daily",
    "vegetation_health_aoi_daily": "source_vegetation_health_daily",
    "wildfire_aoi_daily": "source_wildfire_aoi_daily",
}


def _freshness_status(age_hours: float | None, sla_hours: int) -> str:
    if age_hours is None:
        return "no_data"
    return "stale" if age_hours > sla_hours else "within_sla"


@app.get("/features/freshness")
def climate_freshness() -> dict[str, Any]:
    """Per-view, per-AOI freshness of available (published) climate features vs SLA.

    Age is measured from the end of the newest observation day whose
    availability time has passed, i.e. what an online lookup can return now.
    """
    now = datetime.now(timezone.utc)
    report = []
    try:
        with connect() as connection:
            for view, table in _VIEW_TABLES.items():
                entry = FEATURE_READINESS[view]
                rows = connection.execute(
                    f"""
                    SELECT aoi_key, MAX(feature_date)
                    FROM feast.{table}
                    WHERE readiness_status = %s AND event_timestamp <= now()
                    GROUP BY aoi_key ORDER BY aoi_key
                    """,
                    (entry.status,),
                ).fetchall()
                aois = []
                for aoi_key, latest in rows:
                    age = (now - _observation_end(latest)).total_seconds() / 3600
                    aois.append({
                        "aoi_key": aoi_key,
                        "latest_feature_date": latest,
                        "age_hours": round(age, 1),
                        "status": _freshness_status(age, entry.max_age_hours),
                    })
                report.append({
                    "view": view,
                    "readiness": entry.status,
                    "sla_hours": entry.max_age_hours,
                    "availability_lag_hours": entry.availability_lag_hours,
                    "status": (
                        "no_data" if not aois
                        else "within_sla" if all(a["status"] == "within_sla" for a in aois)
                        else "stale"
                    ),
                    "aois": aois,
                })
    except psycopg.Error as error:
        raise HTTPException(status_code=503, detail="Freshness source is unavailable.") from error
    return {"evaluated_at": now.isoformat(), "views": report}


@app.get("/quality/climate")
def climate_quality() -> dict[str, Any]:
    """Latest coverage-aware quality assessment and drift report per climate view."""
    try:
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT ON (view_name)
                    view_name, generated_at, sync_status, rows_written,
                    feature_version, assessment, drift
                FROM feast.feature_quality_report
                ORDER BY view_name, generated_at DESC
                """
            ).fetchall()
    except psycopg.Error as error:
        raise HTTPException(status_code=503, detail="Quality reports are unavailable.") from error
    return {
        "reports": [
            {
                "view": view, "generated_at": generated_at.isoformat(),
                "sync_status": sync_status, "rows_written": rows_written,
                "feature_version": version, "assessment": assessment, "drift": drift,
            }
            for view, generated_at, sync_status, rows_written, version, assessment, drift
            in rows
        ]
    }


@app.get("/catalog/climate")
def climate_catalog() -> dict[str, Any]:
    from feature_store.governance import load_climate_catalog

    return load_climate_catalog()


@app.post("/training/historical")
def historical_features(request: HistoricalFeatureRequest) -> dict[str, Any]:
    """Point-in-time join for small training/backtest frames (<= 5000 entity rows).

    Each entity row needs ``aoi_key`` (or the view's join key) and an ISO-8601
    ``event_timestamp``. Larger datasets use ``python -m feature_store.training.climate``.
    """
    import pandas as pd

    from feature_store.governance import CLIMATE_FEATURE_VERSION
    from feature_store.training.climate import ReadinessViolation, check_training_readiness

    _view_names(request.feature_refs)
    try:
        readiness_disclosure = check_training_readiness(request.feature_refs)
    except ReadinessViolation as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    entity_frame = pd.DataFrame(request.entity_rows)
    if "event_timestamp" not in entity_frame.columns:
        raise HTTPException(status_code=422, detail="entity_rows need event_timestamp.")
    try:
        entity_frame["event_timestamp"] = pd.to_datetime(
            entity_frame["event_timestamp"], utc=True
        )
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=422, detail="Invalid event_timestamp.") from error
    try:
        frame = _store().get_historical_features(
            entity_df=entity_frame,
            features=request.feature_refs,
            full_feature_names=True,
        ).to_df()
    except (psycopg.Error, SQLAlchemyError) as error:
        raise HTTPException(status_code=503, detail="Offline store is unavailable.") from error
    frame = frame.sort_values(["event_timestamp", *[c for c in ("aoi_key",) if c in frame]])
    frame["event_timestamp"] = frame["event_timestamp"].map(lambda v: v.isoformat())
    records = frame.astype(object).where(frame.notna(), None).to_dict(orient="records")
    return {
        "rows": records,
        "row_count": len(records),
        "feature_version": CLIMATE_FEATURE_VERSION,
        "readiness_as_of": READINESS_AS_OF,
        "readiness": readiness_disclosure,
        "point_in_time_rule": "feature event_timestamp = day end + availability lag <= entity time",
    }


@app.post("/internal/materialize")
def run_materialization(
    request: MaterializationRequest,
    x_feature_job_token: str | None = Header(default=None),
) -> dict[str, Any]:
    expected_token = os.environ.get("FEATURE_STORE_JOB_TOKEN", "")
    if not expected_token:
        raise HTTPException(status_code=503, detail="Feature materialization trigger is disabled.")
    if x_feature_job_token is None or not hmac.compare_digest(
        x_feature_job_token, expected_token
    ):
        raise HTTPException(status_code=403, detail="Invalid feature job token.")
    if request.start_date and request.end_date and request.start_date >= request.end_date:
        raise HTTPException(status_code=422, detail="start_date must be earlier than end_date.")

    gold_sync = (
        sync_enabled_gold_sources()
        if os.environ.get("FEATURE_STORE_LOAD_GOLD", "false").lower() == "true"
        else []
    )
    report = materialize_report(
        start_date=request.start_date,
        end_date=request.end_date,
        incremental=request.incremental and request.start_date is None,
    )
    return {"gold_sync": gold_sync, "materialization": report}
