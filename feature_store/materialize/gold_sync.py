from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pyarrow.dataset as ds
import pyarrow.fs as pafs

from feature_store.database import connect
from feature_store.materialize.temporal import add_temporal_features
from feature_store.governance import CLIMATE_FEATURE_VERSION as FEATURE_VERSION
from feature_store.quality.climate import (
    QualityAssessment,
    assess_climate_quality,
    climate_drift_report,
)
from feature_store.readiness import FEATURE_READINESS


@dataclass(frozen=True)
class GoldSyncResult:
    source: str
    status: str
    rows_written: int
    detail: str
    sync_id: str | None = None
    serving_run_id: str | None = None
    lineage_status: str = "unknown"
    observed_candidate_run_id: str | None = None
    observed_build_status: str | None = None


def _record_lineage(
    connection: Any, *, event_id: str, operation: str, view: str,
    source: str, status: str, rows: int, detail: str,
    observed_candidate_run_id: str | None = None,
    observed_build_status: str | None = None,
) -> None:
    # Neither a legacy manifest nor a dbt invocation certifies immutable Gold
    # inputs or excludes out-of-band writes to the serving database.
    connection.execute(
        """
        INSERT INTO feast.feature_lineage_event
          (event_id, operation, view_name, source, status, rows_count,
           serving_run_id, lineage_status, observed_candidate_run_id,
           observed_build_status, detail)
        VALUES (%s, %s, %s, %s, %s, %s, NULL, 'unknown', %s, %s, %s)
        ON CONFLICT (event_id) DO UPDATE SET
          recorded_at = now(), status = EXCLUDED.status,
          rows_count = EXCLUDED.rows_count, detail = EXCLUDED.detail,
          observed_candidate_run_id = EXCLUDED.observed_candidate_run_id,
          observed_build_status = EXCLUDED.observed_build_status
        """,
        (event_id, operation, view, source, status, rows,
         observed_candidate_run_id, observed_build_status, detail),
    )


def _record_sync_result(
    view: str, result: GoldSyncResult, *, event_id: str | None = None,
) -> GoldSyncResult:
    result = GoldSyncResult(
        result.source, result.status, result.rows_written, result.detail,
        sync_id=event_id or uuid4().hex, observed_candidate_run_id=result.observed_candidate_run_id,
        observed_build_status=result.observed_build_status,
    )
    with connect() as connection:
        _record_lineage(
            connection, event_id=result.sync_id, operation="sync", view=view,
            source=result.source, status=result.status, rows=result.rows_written,
            detail=result.detail,
            observed_candidate_run_id=result.observed_candidate_run_id,
            observed_build_status=result.observed_build_status,
        )
    return result


def _scene_files(filesystem: pafs.FileSystem) -> list[pafs.FileInfo]:
    try:
        entries = filesystem.get_file_info(
            pafs.FileSelector("gold/fact_scene_catalog", recursive=True)
        )
    except FileNotFoundError:
        return []
    return [
        entry
        for entry in entries
        if entry.type == pafs.FileType.File and entry.path.endswith(".parquet")
    ]


def sync_scene_catalog(*, sync_id: str | None = None) -> GoldSyncResult:
    filesystem = pafs.S3FileSystem(
        access_key=os.environ["MINIO_ROOT_USER"],
        secret_key=os.environ["MINIO_ROOT_PASSWORD"],
        endpoint_override=os.environ.get("FEATURE_STORE_S3_ENDPOINT", "minio:9000"),
        scheme=os.environ.get("FEATURE_STORE_S3_SCHEME", "http"),
        region=os.environ.get("AWS_REGION", "us-east-1"),
    )
    files = _scene_files(filesystem)
    if not files:
        return GoldSyncResult(
            source="gold/fact_scene_catalog",
            status="blocked",
            rows_written=0,
            detail="No Gold scene-catalog Parquet files were found; catalog features remain unavailable.",
        )

    table = ds.dataset(
        [entry.path for entry in files],
        filesystem=filesystem,
        format="parquet",
    ).to_table()
    required = {
        "scene_key",
        "date_key",
        "cloud_cover",
        "completeness_score",
        "is_searchable",
    }
    missing = required.difference(table.column_names)
    if missing:
        raise ValueError(f"Gold scene catalog is missing required columns: {sorted(missing)}")

    created_timestamp = datetime.now(timezone.utc)
    rows = []
    for record in table.to_pylist():
        scene_key = record["scene_key"]
        date_key = record["date_key"]
        if scene_key is None or date_key is None:
            continue
        feature_date = date_key.isoformat() if hasattr(date_key, "isoformat") else str(date_key)
        event_timestamp = datetime.fromisoformat(feature_date).replace(tzinfo=timezone.utc)
        rows.append(
            (
                str(scene_key),
                event_timestamp,
                created_timestamp,
                feature_date,
                record["cloud_cover"],
                record["completeness_score"],
                record["is_searchable"],
                "open_source_derived_catalog",
                "restricted",
                f"s3://gold/fact_scene_catalog/{scene_key}",
            )
        )

    result = GoldSyncResult(
        source="gold/fact_scene_catalog",
        status="restricted",
        rows_written=len(rows),
        detail="Catalog metadata only; no image-pixel or derived-index claims are enabled.",
        sync_id=sync_id,
    )
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.executemany(
                """
            INSERT INTO feast.source_scene_catalog (
                scene_key, event_timestamp, created_timestamp, feature_date,
                cloud_cover, completeness_score, is_searchable, data_nature,
                readiness_status, source_reference
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (scene_key, event_timestamp) DO UPDATE SET
                created_timestamp = EXCLUDED.created_timestamp,
                feature_date = EXCLUDED.feature_date,
                cloud_cover = EXCLUDED.cloud_cover,
                completeness_score = EXCLUDED.completeness_score,
                is_searchable = EXCLUDED.is_searchable,
                data_nature = EXCLUDED.data_nature,
                readiness_status = EXCLUDED.readiness_status,
                source_reference = EXCLUDED.source_reference
                """,
                rows,
            )
        if sync_id is not None:
            _record_lineage(connection, event_id=sync_id, operation="sync",
                            view="scene_catalog_metadata", source=result.source,
                            status=result.status, rows=result.rows_written, detail=result.detail)
    return result


# --- Phase 13b climate / EO-context views ------------------------------------
#
# Each spec maps one certified Phase 11 serving product to one Feast source
# table. Two views may share a product (surface PM vs TROPOMI columns) when
# their publication latency differs, because latency sets event_timestamp.

#: Rows older than this many days before the product's latest day are not synced
#: (12-month training history + 30-day rolling-window warm-up). Keeps isolated
#: legacy station fragments (e.g. 2022 OpenAQ rows) out of the training window.
DEFAULT_HISTORY_DAYS = 400
SERVING_DATA_NATURE = "phase_11b_serving_product"


def _has_any(*fields: str) -> Callable[[dict[str, Any]], bool]:
    return lambda row: any(row.get(name) is not None for name in fields)


def _wind_vector(row: dict[str, Any]) -> dict[str, Any]:
    """Meteorological wind (direction the wind blows FROM) -> u/v components.

    Models cannot use a circular 0-360 degree value directly (359 and 1 are
    neighbours); u (eastward) and v (northward) are linear and additive.
    """
    speed, direction = row.get("wind_speed_mean"), row.get("wind_dir_dominant")
    if speed is None or direction is None:
        return {"wind_u_ms": None, "wind_v_ms": None}
    radians = math.radians(float(direction))
    return {
        "wind_u_ms": -float(speed) * math.sin(radians),
        "wind_v_ms": -float(speed) * math.cos(radians),
    }


def _wildfire_reportable(row: dict[str, Any]) -> bool:
    return bool(row.get("rollup_eligible")) and row.get("publication_status") != "blocked"


@dataclass(frozen=True)
class ClimateViewSpec:
    view: str
    product: str
    table: str
    fields: tuple[str, ...]
    rolling: dict[str, tuple[int, ...]]
    sums: dict[str, tuple[int, ...]] = field(default_factory=dict)
    row_filter: Callable[[dict[str, Any]], bool] | None = None
    derive: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    #: Zero-fill a daily calendar per AOI (event-count products only).
    densify_zero_fields: tuple[str, ...] = ()


CLIMATE_VIEW_SPECS: tuple[ClimateViewSpec, ...] = (
    ClimateViewSpec(
        view="air_quality_aoi_daily",
        product="serving_air_quality_daily",
        table="source_air_quality_daily",
        fields=(
            "pm25_mean", "pm25_max", "pm10_mean", "pm10_max", "station_count",
            "pm_coverage", "aqi_standard", "aqi_pm25", "aqi_pm10", "aqi_band",
            "exceedance_flag", "pm25_7d_mean", "pm25_30d_mean", "pm25_change_per_day",
            "pm10_7d_mean", "pm10_30d_mean", "pm10_change_per_day",
        ),
        rolling={"pm25_mean": (7, 30), "pm10_mean": (7, 30)},
        row_filter=_has_any("pm25_mean", "pm10_mean"),
    ),
    ClimateViewSpec(
        view="trace_gas_column_aoi_daily",
        product="serving_air_quality_daily",
        table="source_trace_gas_daily",
        fields=(
            "no2_column_mean", "so2_column_mean", "co_column_mean", "o3_column_mean",
            "no2_column_7d_mean", "no2_column_change_per_day",
        ),
        rolling={"no2_column_mean": (7,)},
        row_filter=_has_any("no2_column_mean", "so2_column_mean", "co_column_mean",
                            "o3_column_mean"),
    ),
    ClimateViewSpec(
        view="dust_aoi_daily",
        product="serving_dust_event_daily",
        table="source_dust_daily",
        fields=(
            "aod_mean", "aod_max", "uv_aerosol_index_mean", "smoke_fraction",
            "dust_fraction", "aerosol_type", "wind_speed_mean", "wind_dir_dominant",
            "wind_u_ms", "wind_v_ms", "corridor_aod_max", "valid_fraction",
            "dust_severity_band", "dust_flag", "transport_flag", "aod_7d_mean",
            "aod_30d_mean", "aod_change_per_day", "wind_speed_7d_mean",
            "wind_speed_change_per_day", "dust_flag_7d_sum",
        ),
        rolling={"aod_mean": (7, 30), "wind_speed_mean": (7,)},
        sums={"dust_flag": (7,)},
        derive=_wind_vector,
    ),
    ClimateViewSpec(
        view="climate_indicator_aoi_daily",
        product="serving_climate_indicator_daily",
        table="source_climate_indicator_daily",
        fields=(
            "lst_c", "lst_anomaly_c", "sst_c", "sst_anomaly_c", "ndvi_mean", "evi_mean",
            "ndwi_mean", "tree_cover_loss_ha", "desertification_proxy",
            "lst_anomaly_band", "warming_flag", "desertification_flag",
            "lst_anomaly_7d_mean", "lst_anomaly_change_per_day", "ndvi_30d_mean",
            "ndvi_change_per_day",
        ),
        rolling={"lst_anomaly_c": (7,), "ndvi_mean": (30,)},
    ),
    ClimateViewSpec(
        view="vegetation_health_aoi_daily",
        product="serving_vegetation_health_daily",
        table="source_vegetation_health_daily",
        fields=(
            "ndvi_mean", "ndvi_max", "evi_mean", "ndvi_trend_30d",
            "valid_pixel_fraction", "ndvi_health_band", "crop_stress_flag",
            "crop_stress_applicable", "ndvi_30d_mean", "ndvi_change_per_day",
        ),
        rolling={"ndvi_mean": (30,)},
        row_filter=_has_any("ndvi_mean"),
    ),
    ClimateViewSpec(
        view="wildfire_aoi_daily",
        product="serving_wildfire_daily",
        table="source_wildfire_aoi_daily",
        fields=(
            "detections", "persistent_detections", "mean_frp", "max_frp",
            "ems_corroborated", "area_km2", "detections_7d_sum", "detections_30d_sum",
            "detections_change_per_day", "max_frp_7d_mean",
        ),
        rolling={"detections": (7,), "max_frp": (7,)},
        sums={"detections": (7, 30)},
        row_filter=_wildfire_reportable,
        densify_zero_fields=("detections", "persistent_detections"),
    ),
)

#: View -> source contract; multiple views may intentionally share a product.
_CLIMATE_VIEW_SPECS = {spec.view: spec for spec in CLIMATE_VIEW_SPECS}


def _serving_db_path() -> Path:
    return Path(
        os.environ.get(
            "FEATURE_STORE_SERVING_DB",
            str(Path(__file__).parents[2] / "serving" / "dbt" / "serving.duckdb"),
        )
    )


def _history_days() -> int:
    return int(os.environ.get("FEATURE_STORE_HISTORY_DAYS", str(DEFAULT_HISTORY_DAYS)))


def _feature_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)
    if len(text) == 8 and text.isdigit():
        return datetime.strptime(text, "%Y%m%d").date()
    return date.fromisoformat(text[:10])


def availability_timestamp(feature_date: date, lag_hours: int) -> datetime:
    """When a daily aggregate became knowable: day end + publication lag (UTC)."""
    return datetime.combine(feature_date + timedelta(days=1), time.min, timezone.utc) + timedelta(
        hours=lag_hours
    )


def _densify(rows: list[dict[str, Any]], zero_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    """One row per AOI per day across its region's observed calendar.

    A missing AOI-day in an event-count product means "no event detected" -
    provided the region was observed that day (the region's first..last day).
    """
    spans: dict[str, tuple[date, date]] = {}
    by_aoi: dict[str, dict[date, dict[str, Any]]] = {}
    region_of: dict[str, str] = {}
    for row in rows:
        day = _feature_date(row["date_key"])
        region = str(row.get("region") or "")
        low, high = spans.get(region, (day, day))
        spans[region] = (min(low, day), max(high, day))
        by_aoi.setdefault(row["aoi_key"], {})[day] = row
        region_of[row["aoi_key"]] = region
    dense = []
    for aoi_key, days in by_aoi.items():
        template = next(iter(days.values()))
        low, high = spans[region_of[aoi_key]]
        cursor = low
        while cursor <= high:
            dense.append(days.get(cursor) or {
                "aoi_key": aoi_key,
                "region": template.get("region"),
                "area_km2": template.get("area_km2"),
                "date_key": cursor.isoformat(),
                **dict.fromkeys(zero_fields, 0),
                "ems_corroborated": False,
            })
            cursor += timedelta(days=1)
    return dense


def prepare_climate_rows(
    spec: ClimateViewSpec,
    serving_rows: list[dict[str, Any]],
    *,
    history_days: int | None = None,
) -> list[dict[str, Any]]:
    """Filter, scope, densify, derive and window one product's rows for a view."""
    readiness = FEATURE_READINESS[spec.view]
    seen: set[tuple[str, date]] = set()
    rows = []
    for source_row in serving_rows:
        aoi_key = source_row.get("aoi_key")
        raw_date = source_row.get("date_key")
        if aoi_key in (None, "") or raw_date is None:
            raise ValueError(f"{spec.product} contains a null AOI/date key.")
        day = _feature_date(raw_date)
        grain = (str(aoi_key), day)
        if grain in seen:
            raise ValueError(f"{spec.product} contains duplicate AOI/date grain {grain!r}.")
        seen.add(grain)
        if spec.row_filter is not None and not spec.row_filter(source_row):
            continue
        if readiness.scope_aois and str(aoi_key) not in readiness.scope_aois:
            continue
        rows.append({**source_row, "aoi_key": str(aoi_key), "date_key": day.isoformat()})
    if not rows:
        return []
    latest = max(_feature_date(row["date_key"]) for row in rows)
    floor = latest - timedelta(days=(history_days or _history_days()) - 1)
    rows = [row for row in rows if _feature_date(row["date_key"]) >= floor]
    if spec.densify_zero_fields:
        rows = _densify(rows, spec.densify_zero_fields)
    if spec.derive is not None:
        rows = [{**row, **spec.derive(row)} for row in rows]
    enriched = add_temporal_features(rows, rolling_windows=spec.rolling, rolling_sums=spec.sums)
    for row in enriched:
        row["event_timestamp"] = availability_timestamp(
            _feature_date(row["date_key"]), readiness.availability_lag_hours
        )
    return sorted(enriched, key=lambda row: (row["aoi_key"], row["date_key"]))


def _record_quality(
    view: str,
    sync_status: str,
    rows_written: int,
    assessment: QualityAssessment,
    drift: dict[str, Any],
    *,
    connection: Any = None,
) -> None:
    if connection is None:
        with connect() as connection:
            _record_quality(view, sync_status, rows_written, assessment, drift,
                            connection=connection)
    else:
        connection.execute(
            """
            INSERT INTO feast.feature_quality_report (
                view_name, sync_status, rows_written, feature_version, assessment, drift
            ) VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb)
            """,
            (
                view,
                sync_status,
                rows_written,
                FEATURE_VERSION,
                json.dumps({"errors": assessment.errors[:50],
                            "warnings": assessment.warnings[:50],
                            "metrics": assessment.metrics}, default=str),
                json.dumps(drift, default=str),
            ),
        )


def _sync_climate_view(
    spec: ClimateViewSpec,
    serving_rows: list[dict[str, Any]],
    database_path: Path,
    *,
    sync_id: str | None = None,
    observed_candidate_run_id: str | None = None,
    observed_build_status: str | None = None,
) -> GoldSyncResult:
    readiness_status = FEATURE_READINESS[spec.view].status
    rows = prepare_climate_rows(spec, serving_rows)
    if not rows:
        return GoldSyncResult(
            source=f"{spec.product}->{spec.view}",
            status="no_data",
            rows_written=0,
            detail="No in-scope rows in the Phase 11 serving product.",
            observed_candidate_run_id=observed_candidate_run_id,
            observed_build_status=observed_build_status,
        )
    assessment = assess_climate_quality(spec.view, rows)
    drift = {
        mode: climate_drift_report(spec.view, rows, baseline=mode)
        for mode in ("previous_window", "seasonal")
    }
    if not assessment.passed:
        _record_quality(spec.view, "quality_failed", 0, assessment, drift)
        return GoldSyncResult(
            source=f"{spec.product}->{spec.view}",
            status="quality_failed",
            rows_written=0,
            detail="; ".join(assessment.errors[:10]),
            observed_candidate_run_id=observed_candidate_run_id,
            observed_build_status=observed_build_status,
        )

    source_published_at = datetime.fromtimestamp(
        database_path.stat().st_mtime, timezone.utc
    ).isoformat()
    source_reference = f"duckdb:///{database_path.as_posix()}#serving.{spec.product}"
    sync_timestamp = datetime.now(timezone.utc)
    history_start = min(_feature_date(row["date_key"]) for row in rows)
    columns = [
        "aoi_key", "event_timestamp", "created_timestamp", "feature_date",
        *spec.fields, "days_since_previous_observation", "region",
        "source_published_at", "data_nature", "readiness_status", "source_reference",
    ]
    # The online store keeps the newest created timestamp per entity. A
    # per-day microsecond tie-breaker makes the full snapshot's latest event win.
    values = [
        (
            row["aoi_key"],
            row["event_timestamp"],
            sync_timestamp
            + timedelta(
                microseconds=(_feature_date(row["date_key"]) - history_start).days
            ),
            row["date_key"],
            *(row.get(name) for name in spec.fields),
            row.get("days_since_previous_observation"), row.get("region"),
            source_published_at, SERVING_DATA_NATURE, readiness_status, source_reference,
        )
        for row in rows
    ]
    placeholders = ", ".join(["%s"] * len(columns))
    # Full refresh of the serving-derived rows: the serving product is the system
    # of record, and a changed availability lag moves event_timestamp (part of
    # the key), so an upsert would leave the old-timestamp rows behind.
    warnings = f" Warnings: {'; '.join(assessment.warnings[:5])}" if assessment.warnings else ""
    result = GoldSyncResult(
        source=f"{spec.product}->{spec.view}",
        status=readiness_status,
        rows_written=len(values),
        detail=(
            f"Synchronized from the Phase 11 serving product; readiness {readiness_status}."
            + warnings
        ),
        sync_id=sync_id,
        observed_candidate_run_id=observed_candidate_run_id,
        observed_build_status=observed_build_status,
    )
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"DELETE FROM feast.{spec.table} WHERE data_nature = %s",
                (SERVING_DATA_NATURE,),
            )
            cursor.executemany(
                f"INSERT INTO feast.{spec.table} ({', '.join(columns)}) VALUES ({placeholders})",
                values,
            )
        _record_quality(spec.view, readiness_status, len(values), assessment, drift,
                        connection=connection)
        if sync_id is not None:
            _record_lineage(connection, event_id=sync_id, operation="sync", view=spec.view,
                            source=result.source, status=result.status, rows=result.rows_written,
                            detail=result.detail,
                            observed_candidate_run_id=observed_candidate_run_id,
                            observed_build_status=observed_build_status)
    return result


def _read_serving_tables(
    database_path: Path,
) -> tuple[dict[str, list[dict[str, Any]] | None], str | None, str | None]:
    import duckdb

    database = duckdb.connect(str(database_path), read_only=True)
    try:
        database.execute("BEGIN TRANSACTION")
        catalog = database.execute("SELECT current_database()").fetchone()[0]
        metadata_tables = {
            row[0] for row in database.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }
        candidate, build_status = None, None
        if {"_build_lineage", "_build_manifest"} <= metadata_tables:
            latest = database.execute(
                """SELECT run_id, status, started_at FROM main._build_lineage
                   ORDER BY started_at DESC NULLS FIRST LIMIT 2"""
            ).fetchall()
            if latest and (
                latest[0][2] is None or
                (len(latest) > 1 and latest[0][2] == latest[1][2])
            ):
                build_status = "ambiguous"
            elif latest:
                run_id, build_status, _ = latest[0]
                if build_status == "complete" and run_id:
                    found = database.execute(
                        "SELECT 1 FROM main._build_manifest WHERE run_id = ? LIMIT 1",
                        [run_id],
                    ).fetchone()
                    if found:
                        candidate = run_id
        available = {
            row[0]
            for row in database.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'serving'"
            ).fetchall()
        }
        tables: dict[str, list[dict[str, Any]] | None] = {}
        for product in dict.fromkeys(spec.product for spec in CLIMATE_VIEW_SPECS):
            if product not in available:
                tables[product] = None
                continue
            cursor = database.execute(f'SELECT * FROM "{catalog}".serving."{product}"')
            names = [column[0] for column in cursor.description]
            tables[product] = [dict(zip(names, values, strict=True)) for values in cursor.fetchall()]
        return tables, candidate, build_status
    finally:
        database.close()


def sync_climate_serving_products() -> list[GoldSyncResult]:
    database_path = _serving_db_path()
    if not database_path.is_file():
        return [
            _record_sync_result(spec.view, GoldSyncResult(
                source=f"{spec.product}->{spec.view}",
                status="blocked",
                rows_written=0,
                detail=f"Serving DuckDB product file is unavailable: {database_path}",
            ))
            for spec in CLIMATE_VIEW_SPECS
        ]
    try:
        tables, candidate, build_status = _read_serving_tables(database_path)
    except Exception as exc:
        for spec in CLIMATE_VIEW_SPECS:
            _record_sync_result(spec.view, GoldSyncResult(
                source=f"{spec.product}->{spec.view}", status="failed", rows_written=0,
                detail=f"Could not read serving products: {type(exc).__name__}",
            ))
        raise
    results = []
    for spec in CLIMATE_VIEW_SPECS:
        serving_rows = tables.get(spec.product)
        if serving_rows is None:
            results.append(_record_sync_result(spec.view, GoldSyncResult(
                source=f"{spec.product}->{spec.view}",
                status="no_data",
                rows_written=0,
                detail="The Phase 11 serving product table is not present.",
                observed_candidate_run_id=candidate, observed_build_status=build_status,
            )))
            continue
        sync_id = uuid4().hex
        _record_sync_result(spec.view, GoldSyncResult(
            source=f"{spec.product}->{spec.view}", status="started", rows_written=0,
            detail="Sync started; completion is not yet known.",
            observed_candidate_run_id=candidate, observed_build_status=build_status,
        ), event_id=sync_id)
        try:
            result = _sync_climate_view(
                spec, serving_rows, database_path, sync_id=sync_id,
                observed_candidate_run_id=candidate, observed_build_status=build_status,
            )
        except Exception as exc:
            _record_sync_result(spec.view, GoldSyncResult(
                source=f"{spec.product}->{spec.view}", status="failed", rows_written=0,
                detail=f"Sync failed: {type(exc).__name__}",
                observed_candidate_run_id=candidate, observed_build_status=build_status,
            ), event_id=sync_id)
            raise
        if result.sync_id is None:
            result = _record_sync_result(spec.view, result, event_id=sync_id)
        results.append(result)
    return results


def sync_enabled_gold_sources() -> list[dict[str, object]]:
    scene_id = uuid4().hex
    _record_sync_result("scene_catalog_metadata", GoldSyncResult(
        source="gold/fact_scene_catalog", status="started", rows_written=0,
        detail="Sync started; completion is not yet known.",
    ), event_id=scene_id)
    try:
        scene = sync_scene_catalog(sync_id=scene_id)
    except Exception as exc:
        _record_sync_result("scene_catalog_metadata", GoldSyncResult(
            source="gold/fact_scene_catalog", status="failed", rows_written=0,
            detail=f"Sync failed: {type(exc).__name__}",
        ), event_id=scene_id)
        raise
    if scene.sync_id is None:
        scene = _record_sync_result("scene_catalog_metadata", scene, event_id=scene_id)
    return [
        asdict(result)
        for result in [
            scene,
            *sync_climate_serving_products(),
        ]
    ]
