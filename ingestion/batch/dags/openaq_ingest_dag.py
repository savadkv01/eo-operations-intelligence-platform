"""On-demand OpenAQ ground-station ingestion with per-AOI watermarks."""

from __future__ import annotations

import math
from datetime import datetime

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:
    DAG = None  # type: ignore
    PythonOperator = None  # type: ignore

from ingestion.api.openaq import OpenAqConnector
from ingestion.batch.dags._defaults import DEFAULT_ARGS
from ingestion.batch.ingest_task import run_connector_to_bronze
from ingestion.config.settings import settings
from pipelines.common.watermarks import record_successful_window, resolve_dag_window

# UAE-GULF AOIs where ground stations exist (region source plan, ADR-12).
AOIS = list(settings.climate.region_sources["UAE-GULF"]["openaq"])


def _ingest(aoi_id: str, **context) -> dict:
    unit_name = f"OPENAQ:{aoi_id}"
    window = resolve_dag_window(
        "ingestion", unit_name, initial_days=2, overlap_days=3, end_lag_days=0,
        context=context,
    )
    max_pages = max(
        6, math.ceil(((window.end - window.start).days + 1) / 3) + 2,
    )
    result = run_connector_to_bronze(
        OpenAqConnector(), aoi_id=aoi_id,
        date_from=window.start.isoformat(), date_to=window.end.isoformat(),
        max_pages=max_pages, max_locations=25, window_days=3,
    )
    if result.get("coverage") != "capped":
        record_successful_window(
            "ingestion", unit_name, window.start, window.end, run_id=context.get("run_id"),
        )
    return {**result, "window_start": window.start.isoformat(),
            "window_end": window.end.isoformat()}


if DAG is not None:
    with DAG(
        dag_id="ingest_openaq",
        description="OpenAQ ground air quality -> Bronze",
        default_args=DEFAULT_ARGS,
        start_date=datetime(2024, 1, 1),
        schedule=None,
        catchup=False,
        is_paused_upon_creation=False,
        tags=["ingestion", "api", "climate", "air-quality"],
    ) as dag:
        for _aoi in AOIS:
            PythonOperator(
                task_id=f"openaq_{_aoi.lower().replace('-', '_')}",
                python_callable=_ingest,
                op_kwargs={"aoi_id": _aoi},
            )
