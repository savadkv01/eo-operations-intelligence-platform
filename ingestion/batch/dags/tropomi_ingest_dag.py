"""On-demand TROPOMI trace-gas ingestion with per-AOI/product watermarks."""

from __future__ import annotations

from datetime import datetime

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:
    DAG = None  # type: ignore
    PythonOperator = None  # type: ignore

from ingestion.api.gee_s5p import GeeS5pConnector
from ingestion.batch.dags._defaults import DEFAULT_ARGS
from ingestion.batch.ingest_task import run_connector_to_bronze
from ingestion.config.settings import settings
from pipelines.common.watermarks import record_successful_window, resolve_dag_window

# Urban UAE-GULF AOIs for air-quality monitoring (region source plan, ADR-12).
AOIS = list(settings.climate.region_sources["UAE-GULF"]["tropomi"])


def _ingest(aoi_id: str, product: str, **context) -> dict:
    unit_name = f"TROPOMI:{aoi_id}:{product}"
    window = resolve_dag_window(
        "ingestion", unit_name, initial_days=2, overlap_days=7, end_lag_days=1,
        context=context,
    )
    datetime_range = (
        f"{window.start.isoformat()}T00:00:00Z/{window.end.isoformat()}T23:59:59Z"
    )
    result = run_connector_to_bronze(
        GeeS5pConnector(), aoi_id=aoi_id, product=product, datetime_range=datetime_range
    )
    if result.get("coverage") != "capped":
        record_successful_window(
            "ingestion", unit_name, window.start, window.end, run_id=context.get("run_id"),
        )
    return {**result, "window_start": window.start.isoformat(),
            "window_end": window.end.isoformat()}


if DAG is not None:
    with DAG(
        dag_id="ingest_tropomi",
        description="TROPOMI (Sentinel-5P) trace gases -> Bronze",
        default_args=DEFAULT_ARGS,
        start_date=datetime(2024, 1, 1),
        schedule=None,
        catchup=False,
        is_paused_upon_creation=False,
        tags=["ingestion", "api", "climate", "air-quality", "earth-engine"],
    ) as dag:
        for _aoi in AOIS:
            for _product in settings.climate.tropomi_products:
                PythonOperator(
                    task_id=f"tropomi_{_aoi.lower().replace('-', '_')}_{_product.lower()}",
                    python_callable=_ingest,
                    op_kwargs={"aoi_id": _aoi, "product": _product},
                )
