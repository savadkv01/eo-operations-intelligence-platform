"""On-demand IEM METAR present-weather ingestion DAG."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:
    DAG = None
    PythonOperator = None

from ingestion.api.iem_metar import IemMetarConnector
from ingestion.batch.dags._defaults import DEFAULT_ARGS
from ingestion.batch.ingest_task import run_connector_to_bronze

METAR_STATIONS = {
    "AOI-DXB": ("OMDB", "OMDW"),
    "IN-DEL-NCR": ("VIDP",),
    "IN-GUJ-COAST": ("VAAH", "VABJ"),
    "IN-PB-HR": ("VIAR",),
    "IN-THAR": ("VIJO", "VIBK"),
    "AOI-IRAQ": ("ORBI",),
}


def _ingest(aoi_id: str, **context) -> dict:
    dag_run = context.get("dag_run")
    conf = getattr(dag_run, "conf", None) or {}
    start_value, end_value = conf.get("date_from"), conf.get("date_to")
    if start_value is None and end_value is None:
        end = datetime.now(timezone.utc).date()
        start = end - timedelta(days=2)
    elif not isinstance(start_value, str) or not isinstance(end_value, str):
        raise ValueError("date_from and date_to must both be ISO UTC dates")
    else:
        start, end = date.fromisoformat(start_value), date.fromisoformat(end_value)
    if not 1 <= (end - start).days <= 366:
        raise ValueError("METAR request must span 1 to 366 days with an exclusive date_to")
    result = run_connector_to_bronze(
        IemMetarConnector(),
        stations=list(METAR_STATIONS[aoi_id]),
        date_from=start.isoformat(),
        date_to=end.isoformat(),
        aoi_id=aoi_id,
    )
    if not result.get("records") or result.get("coverage") == "capped":
        raise RuntimeError(f"METAR request for {aoi_id} was empty or incomplete")
    return result


if DAG is not None:
    with DAG(
        dag_id="ingest_metar",
        description="IEM METAR dust present-weather observations -> Bronze",
        default_args=DEFAULT_ARGS,
        start_date=datetime(2024, 1, 1),
        schedule=None,
        catchup=False,
        is_paused_upon_creation=False,
        tags=["ingestion", "api", "climate", "dust", "metar"],
    ) as dag:
        for aoi_id in METAR_STATIONS:
            PythonOperator(
                task_id=f"metar_{aoi_id.lower().replace('-', '_')}",
                python_callable=_ingest,
                op_kwargs={"aoi_id": aoi_id},
            )
