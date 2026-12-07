"""On-demand MODIS/VIIRS AOD ingestion with per-AOI watermarks."""

from __future__ import annotations

from datetime import datetime

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:
    DAG = None  # type: ignore
    PythonOperator = None  # type: ignore

from ingestion.api.gee_aod import GeeAodConnector
from ingestion.batch.dags._defaults import DEFAULT_ARGS
from ingestion.batch.ingest_task import run_connector_to_bronze
from ingestion.config.settings import settings
from pipelines.common.watermarks import record_successful_window, resolve_dag_window

# Ordered union of all region AOD plans. IN-PB-HR and IN-MUM are kept in the
# schedule so India PM/AOD pairs refresh alongside their daily training data.
AOIS = list(dict.fromkeys(
    settings.climate.region_sources["UAE-GULF"]["aod"]
    + settings.climate.region_sources["INDIA"]["aod"]
))


def _ingest(aoi_id: str, **context) -> dict:
    unit_name = f"MODIS_AOD:{aoi_id}"
    window = resolve_dag_window(
        "ingestion", unit_name, initial_days=8, overlap_days=7, end_lag_days=0,
        context=context,
    )
    datetime_range = (
        f"{window.start.isoformat()}T00:00:00Z/{window.end.isoformat()}T23:59:59Z"
    )
    result = run_connector_to_bronze(
        GeeAodConnector(), aoi_id=aoi_id, sensor="MODIS", datetime_range=datetime_range
    )
    if result.get("coverage") != "capped":
        record_successful_window(
            "ingestion", unit_name, window.start, window.end, run_id=context.get("run_id"),
        )
    return {**result, "window_start": window.start.isoformat(),
            "window_end": window.end.isoformat()}


if DAG is not None:
    with DAG(
        dag_id="ingest_modis_aod",
        description="MODIS/VIIRS Aerosol Optical Depth -> Bronze",
        default_args=DEFAULT_ARGS,
        start_date=datetime(2024, 1, 1),
        schedule=None,
        catchup=False,
        is_paused_upon_creation=False,
        tags=["ingestion", "api", "climate", "dust", "earth-engine"],
    ) as dag:
        for _aoi in AOIS:
            PythonOperator(
                task_id=f"modis_aod_{_aoi.lower().replace('-', '_')}",
                python_callable=_ingest,
                op_kwargs={"aoi_id": _aoi},
            )
