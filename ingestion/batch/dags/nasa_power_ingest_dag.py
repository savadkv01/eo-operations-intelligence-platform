"""On-demand NASA POWER weather ingestion with per-AOI watermarks."""

from __future__ import annotations

from datetime import datetime

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:
    DAG = None  # type: ignore
    PythonOperator = None  # type: ignore

from ingestion.api.nasa_power import PowerConnector
from ingestion.batch.dags._defaults import DEFAULT_ARGS
from ingestion.config.settings import settings
from ingestion.batch.ingest_task import run_connector_to_bronze
from pipelines.common.watermarks import record_successful_window, resolve_dag_window

# NASA POWER is a point product; AOI centroids are representative context, not
# spatially averaged wind measurements.
POINTS = {
    aoi_id: ((bbox[1] + bbox[3]) / 2, (bbox[0] + bbox[2]) / 2)
    for aoi_id, bbox in settings.climate.aois.items()
}


def _ingest(aoi_id: str, lat: float, lon: float, **context) -> dict:
    unit_name = f"POWER:{aoi_id}"
    window = resolve_dag_window(
        "ingestion", unit_name, initial_days=8, overlap_days=7, end_lag_days=0,
        context=context,
    )
    result = run_connector_to_bronze(
        PowerConnector(), latitude=lat, longitude=lon, aoi_id=aoi_id,
        start=window.start.strftime("%Y%m%d"), end=window.end.strftime("%Y%m%d"),
    )
    if result.get("coverage") != "capped":
        record_successful_window(
            "ingestion", unit_name, window.start, window.end, run_id=context.get("run_id"),
        )
    return {**result, "window_start": window.start.isoformat(),
            "window_end": window.end.isoformat()}


if DAG is not None:
    with DAG(
        dag_id="ingest_nasa_power",
        description="NASA POWER daily weather -> Bronze",
        default_args=DEFAULT_ARGS,
        start_date=datetime(2024, 1, 1),
        schedule=None,
        catchup=False,
        is_paused_upon_creation=False,
        tags=["ingestion", "api", "nasa", "weather"],
    ) as dag:
        for _aoi_id, (_lat, _lon) in POINTS.items():
            PythonOperator(
                task_id=f"power_{_aoi_id.lower().replace('-', '_')}",
                python_callable=_ingest,
                op_kwargs={"aoi_id": _aoi_id, "lat": _lat, "lon": _lon},
            )
