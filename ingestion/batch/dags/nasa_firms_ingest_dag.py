"""On-demand NASA FIRMS active-fire ingestion with a successful watermark."""

from __future__ import annotations

from datetime import datetime

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:  # allows import/lint without Airflow installed
    DAG = None  # type: ignore
    PythonOperator = None  # type: ignore

from ingestion.api.nasa_firms import FirmsConnector
from ingestion.batch.dags._defaults import DEFAULT_ARGS
from ingestion.batch.ingest_task import run_connector_to_bronze
from ingestion.config.settings import settings
from ingestion.scripts.regional_ingest import firms_source_windows, firms_nrt_start
from pipelines.common.watermarks import record_successful_window, resolve_dag_window

# Request boxes (lon/lat). "mena" covers the UAE-GULF region; "med" lies outside
# every analysis region, so its detections stay unattributed (region = NULL).
# INDIA is requested per fire-relevant AOI box (settings.climate.region_sources).
REGIONS = {
    "MENA": "30,10,60,40",
    "MED": "-10,30,40,46",
    **{aoi: settings.climate.firms_area(aoi)
       for aoi in settings.climate.region_sources["INDIA"]["firms"]},
}


def _ingest_region(region: str, area: str, **context) -> dict:
    unit_name = f"FIRMS:AREA:{region}" if region in {"MENA", "MED"} else f"FIRMS:{region}"
    window = resolve_dag_window(
        "ingestion", unit_name, initial_days=2, overlap_days=2, end_lag_days=0,
        context=context,
    )
    requests = firms_source_windows(
        window.start, window.end,
        nrt_start=firms_nrt_start(settings.climate.firms_source),
        nrt_source=settings.climate.firms_source,
        archive_source=settings.climate.firms_archive_source,
    )
    landed = [
        run_connector_to_bronze(
            FirmsConnector(), source=source, area=area, days=days, date=request_date,
            max_records=settings.climate.firms_max_records_per_request,
        )
        for source, request_date, days in requests
    ]
    coverage = (
        "capped" if any(result.get("coverage") == "capped" for result in landed)
        else "complete"
    )
    if coverage != "capped":
        record_successful_window(
            "ingestion", unit_name, window.start, window.end, run_id=context.get("run_id"),
        )
    return {
        "source": "FIRMS",
        "records": sum(result.get("records", 0) for result in landed),
        "keys": [result.get("key") for result in landed if result.get("key")],
        "coverage": coverage,
        "window_start": window.start.isoformat(),
        "window_end": window.end.isoformat(),
    }


if DAG is not None:
    with DAG(
        dag_id="ingest_nasa_firms",
        description="NASA FIRMS / VIIRS active fire -> Bronze",
        default_args=DEFAULT_ARGS,
        start_date=datetime(2024, 1, 1),
        schedule=None,
        catchup=False,
        is_paused_upon_creation=False,
        tags=["ingestion", "api", "nasa", "fire"],
    ) as dag:
        for _region, _area in REGIONS.items():
            PythonOperator(
                task_id=f"firms_{_region}",
                python_callable=_ingest_region,
                op_kwargs={"region": _region, "area": _area},
            )
