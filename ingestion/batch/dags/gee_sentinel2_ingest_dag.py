"""DAG: recent Sentinel-2 scene metadata and daily index statistics via GEE."""

from __future__ import annotations

from datetime import datetime

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:
    DAG = None  # type: ignore
    PythonOperator = None  # type: ignore

from ingestion.api.gee_sentinel2 import (
    GeeSentinel2IndexConnector,
    GeeSentinel2SceneConnector,
)
from ingestion.batch.dags._defaults import DEFAULT_ARGS
from ingestion.batch.ingest_task import run_connector_to_bronze
from ingestion.config.settings import settings
from pipelines.common.watermarks import record_successful_window, resolve_dag_window


def _ingest_scenes(**context) -> dict:
    unit_name = "SENTINELHUB:SCENES"
    window = resolve_dag_window(
        "ingestion", unit_name, initial_days=14, overlap_days=14, end_lag_days=1,
        context=context,
    )
    scene_limit = min(1000, max(20, ((window.end - window.start).days + 1) * 2))
    result = run_connector_to_bronze(
        GeeSentinel2SceneConnector(),
        bbox=settings.climate.bbox("AOI-DXB"),
        datetime_range=(
            f"{window.start.isoformat()}T00:00:00Z/{window.end.isoformat()}T23:59:59Z"
        ),
        limit=scene_limit,
    )
    if result.get("coverage") != "capped":
        record_successful_window(
            "ingestion", unit_name, window.start, window.end, run_id=context.get("run_id"),
        )
    return {**result, "window_start": window.start.isoformat(),
            "window_end": window.end.isoformat()}


def _ingest_index(index: str, aoi_id: str = "AOI-DXB", **context) -> dict:
    unit_name = f"SENTINELHUB_STATS:{index.upper()}:{aoi_id}"
    window = resolve_dag_window(
        "ingestion", unit_name, initial_days=14, overlap_days=14, end_lag_days=1,
        context=context,
    )
    result = run_connector_to_bronze(
        GeeSentinel2IndexConnector(),
        index=index,
        bbox=settings.climate.bbox(aoi_id),
        datetime_range=(
            f"{window.start.isoformat()}T00:00:00Z/{window.end.isoformat()}T23:59:59Z"
        ),
    )
    if result.get("coverage") != "capped":
        record_successful_window(
            "ingestion", unit_name, window.start, window.end, run_id=context.get("run_id"),
        )
    return {**result, "window_start": window.start.isoformat(),
            "window_end": window.end.isoformat()}


if DAG is not None:
    with DAG(
        dag_id="ingest_gee_sentinel2",
        description="Sentinel-2 scene metadata and indices via Google Earth Engine",
        default_args=DEFAULT_ARGS,
        start_date=datetime(2024, 1, 1),
        schedule=None,
        catchup=False,
        is_paused_upon_creation=False,
        tags=["ingestion", "earth-observation", "sentinel-2", "earth-engine"],
    ) as dag:
        scenes = PythonOperator(
            task_id="sentinel2_scenes",
            python_callable=_ingest_scenes,
        )
        ndvi = PythonOperator(
            task_id="sentinel2_ndvi",
            python_callable=_ingest_index,
            op_kwargs={"index": "NDVI"},
        )
        ndwi = PythonOperator(
            task_id="sentinel2_ndwi",
            python_callable=_ingest_index,
            op_kwargs={"index": "NDWI"},
        )
        evi = PythonOperator(
            task_id="sentinel2_evi",
            python_callable=_ingest_index,
            op_kwargs={"index": "EVI", "aoi_id": "IN-PB-HR"},
        )
        scenes >> ndvi >> ndwi >> evi
