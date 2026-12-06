"""Manual FIRMS replay pipeline with a bounded Spark Structured Streaming run.

The DAG replays recent Bronze FIRMS records through Kafka, writes hourly
event-time aggregates per AOI, and reconciles their daily counts with the batch
``kpi_wildfire_aoi_daily`` mart. FIRMS publication latency is measured in hours;
this demonstrates event-time processing, not sub-minute operations.
"""

from __future__ import annotations

import math
import os
import shlex
import subprocess
import time
from datetime import datetime, timedelta
from typing import Any

try:
    from airflow import DAG
    from airflow.operators.bash import BashOperator
    from airflow.operators.python import PythonOperator
    _AIRFLOW = True
except Exception:  # noqa: BLE001 - optional dependency
    DAG = None  # type: ignore
    BashOperator = None  # type: ignore
    PythonOperator = None  # type: ignore
    _AIRFLOW = False

from pipelines.common import kafka_py312_shim  # noqa: F401 - side effect
from pipelines.common.run_logger import StageRunLogger
from pipelines.common.watermarks import record_successful_window, resolve_date_window

DEFAULT_ARGS = {
    "owner": "data-platform",
    "retries": 1,
    "retry_delay": timedelta(minutes=1),
    "depends_on_past": False,
}

SPARK_CONTAINER = os.environ.get("SPARK_CONTAINER", "space-platform-spark-master-1")
_WORKDIR = "/opt/spark/work-dir"
_STREAM_SUBMIT = (
    "/opt/spark/bin/spark-submit"
    " --packages org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.9,org.apache.hadoop:hadoop-aws:3.3.4"
    " --conf spark.jars.ivy=/tmp/.ivy2 --conf spark.sql.extensions="
    " --conf spark.driver.host=localhost --conf spark.driver.bindAddress=127.0.0.1"
)
_STREAM_OUTPUT_PATH = "s3://silver/stream_fire_aoi_1h/*.parquet"
_GOLD_KPI_PATH = "s3://gold/kpi_wildfire_aoi_daily/*.parquet"
_REPLAY_DAYS = 2
_REPLAY_OVERLAP_DAYS = 3
_REPLAY_BATCH_SIZE = 200
_RAW_CONSUMER_IDLE_TIMEOUT_MS = 5_000
_WAIT_AFTER_REPLAY_SECONDS = 60
_STREAM_READY_TIMEOUT_SECONDS = 120
_MIN_STREAM_OUTPUT_ROWS = 1
_RECONCILIATION_ABSOLUTE_TOLERANCE = 5
_RECONCILIATION_RELATIVE_TOLERANCE = 0.25


def _in_spark(cmd: str) -> str:
    return f"docker exec -u root -w {_WORKDIR} {SPARK_CONTAINER} bash -lc {shlex.quote(cmd)}"


def _parent_run_id(context) -> str | None:
    conf = context["dag_run"].conf or {}
    return conf.get("parent_run_id")


def _logger(context) -> StageRunLogger:
    return StageRunLogger(
        "streaming", context["run_id"], parent_run_id=_parent_run_id(context), triggered_by="airflow",
    )


def _streaming_start(**context) -> None:
    _logger(context).start()


def _ensure_topics(**_context) -> None:
    from ingestion.scripts.create_topics import create_topics

    create_topics()


def _fire_replay_produce(**context) -> int:
    logger = _logger(context)
    start = time.monotonic()
    dag_run = context.get("dag_run")
    conf = getattr(dag_run, "conf", None) or {}
    try:
        from ingestion.streaming.producers.api_bridge_producer import run as produce_firms

        window = resolve_date_window(
            "streaming", "fire_replay_produce", initial_days=_REPLAY_DAYS,
            overlap_days=_REPLAY_OVERLAP_DAYS, end_lag_days=0,
            start_override=conf.get("start"), end_override=conf.get("end"),
        )
        sent = produce_firms(
            source="firms", mode="replay",
            replay_start_date=window.start, replay_end_date=window.end,
        )
    except Exception as exc:
        logger.log_unit("fire_replay_produce", status="FAILED",
                        duration_seconds=time.monotonic() - start, details={"error": str(exc)})
        logger.finish(status="FAILED", error=str(exc))
        raise
    context["ti"].xcom_push(
        key="replay_window",
        value={"start": window.start.isoformat(), "end": window.end.isoformat()},
    )
    logger.log_unit(
        "fire_replay_produce",
        status="SUCCESS",
        rows=sent,
        duration_seconds=time.monotonic() - start,
        details={"mode": "replay", "replay_start_date": window.start.isoformat(),
                 "replay_end_date": window.end.isoformat(),
                 "replay_overlap_days": _REPLAY_OVERLAP_DAYS,
                 "event_timestamps_preserved": True},
    )
    return sent


def _raw_ingest_consumer(**context) -> int:
    logger = _logger(context)
    sent = int(context["ti"].xcom_pull(task_ids="fire_replay_produce") or 0)
    if not sent:
        logger.log_unit("raw_ingest_consumer", status="SUCCESS", rows=0,
                        details={"reason": "no recent FIRMS Bronze records to replay"})
        return 0

    from ingestion.streaming.consumers.raw_ingest_consumer import run as consume_raw

    batch_size = min(_REPLAY_BATCH_SIZE, sent)
    max_batches = math.ceil(sent / batch_size)
    start = time.monotonic()
    try:
        written = consume_raw(
            batch_size=batch_size,
            max_batches=max_batches,
            consumer_timeout_ms=_RAW_CONSUMER_IDLE_TIMEOUT_MS,
        )
    except Exception as exc:
        logger.log_unit("raw_ingest_consumer", status="FAILED",
                        duration_seconds=time.monotonic() - start, details={"error": str(exc)})
        logger.finish(status="FAILED", error=str(exc))
        raise
    logger.log_unit(
        "raw_ingest_consumer", status="SUCCESS", rows=written,
        duration_seconds=time.monotonic() - start,
        details={"expected_records": sent, "source": "FIRMS"},
    )
    return written


def _validation_consumer(**context) -> dict[str, int]:
    logger = _logger(context)
    sent = int(context["ti"].xcom_pull(task_ids="fire_replay_produce") or 0)
    if not sent:
        stats = {"valid": 0, "invalid": 0}
    else:
        from ingestion.streaming.consumers.validation_consumer import run as validate

        start = time.monotonic()
        try:
            stats = validate(max_records=sent)
        except Exception as exc:
            logger.log_unit("validation_consumer", status="FAILED",
                            duration_seconds=time.monotonic() - start, details={"error": str(exc)})
            logger.finish(status="FAILED", error=str(exc))
            raise
        logger.log_unit(
            "validation_consumer", status="SUCCESS", rows=stats.get("valid", 0),
            duration_seconds=time.monotonic() - start,
            details={"invalid": stats.get("invalid", 0), "expected_records": sent},
        )
        return stats
    logger.log_unit("validation_consumer", status="SUCCESS", rows=0,
                    details={"invalid": 0, "reason": "no recent FIRMS Bronze records to replay"})
    return stats


def _clear_stale_sink(**_context) -> None:
    """Clear prior output and Spark metadata before this bounded replay."""
    from pipelines.common.minio_client import get_s3_client

    client = get_s3_client()
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket="silver", Prefix="stream_fire_aoi_1h/"):
        for obj in page.get("Contents", []):
            client.delete_object(Bucket="silver", Key=obj["Key"])


def _reconciliation_report(
    stream_counts: dict[tuple[str, str], int],
    gold_counts: dict[tuple[str, str], int],
) -> dict:
    """Compare the replay's represented days, excluding unrelated Gold history."""
    matching_keys = set(stream_counts) & set(gold_counts)
    replay_days = {date_key for _aoi_key, date_key in stream_counts}
    comparison_keys = set(stream_counts) | {
        key for key in gold_counts if key[1] in replay_days
    }
    comparisons = []
    for key in sorted(comparison_keys):
        stream_count = stream_counts.get(key, 0)
        gold_count = gold_counts.get(key, 0)
        tolerance = max(
            _RECONCILIATION_ABSOLUTE_TOLERANCE,
            math.ceil(gold_count * _RECONCILIATION_RELATIVE_TOLERANCE),
        )
        comparisons.append({
            "aoi_key": key[0],
            "date_key": key[1],
            "stream_detections": stream_count,
            "gold_detections": gold_count,
            "absolute_difference": abs(stream_count - gold_count),
            "tolerance": tolerance,
            "within_tolerance": abs(stream_count - gold_count) <= tolerance,
        })
    return {
        "compared_aoi_days": len(comparisons),
        "matching_aoi_days": len(matching_keys),
        "mismatches": [row for row in comparisons if not row["within_tolerance"]],
        "comparisons": comparisons,
        "tolerance": {
            "absolute_detections": _RECONCILIATION_ABSOLUTE_TOLERANCE,
            "relative_to_gold": _RECONCILIATION_RELATIVE_TOLERANCE,
        },
    }


def _daily_counts(connection, path: str, *, is_stream: bool) -> dict[tuple[str, str], int]:
    if is_stream:
        query = (
            "select aoi_key, cast(window_start as date) as date_key, sum(detections) "
            f"from read_parquet('{path}') group by 1, 2"
        )
    else:
        query = (
            "select aoi_key, cast(date_key as date) as date_key, sum(detections) "
            f"from read_parquet('{path}') group by 1, 2"
        )
    return {
        (str(aoi_key), date_key.isoformat() if hasattr(date_key, "isoformat") else str(date_key)):
        int(detections)
        for aoi_key, date_key, detections in connection.execute(query).fetchall()
    }


def _reconcile_fire_windows() -> dict:
    from pipelines.common.lake_metrics import _duckdb_connection

    connection = _duckdb_connection()
    try:
        report = _reconciliation_report(
            _daily_counts(connection, _STREAM_OUTPUT_PATH, is_stream=True),
            _daily_counts(connection, _GOLD_KPI_PATH, is_stream=False),
        )
    finally:
        connection.close()
    if not report["matching_aoi_days"]:
        raise RuntimeError("no AOI/day keys overlap between stream output and Gold wildfire KPI")
    if report["mismatches"]:
        raise RuntimeError(
            f"{len(report['mismatches'])}/{report['compared_aoi_days']} AOI/day counts "
            "exceed the documented FIRMS streaming tolerance"
        )
    return report


def _stream_fire_aoi_1h(**context) -> None:
    """Stop the bounded query, verify output, reconcile counts, and log the stage."""
    logger = _logger(context)
    time.sleep(_WAIT_AFTER_REPLAY_SECONDS)
    subprocess.run(
        ["docker", "exec", "-u", "root", SPARK_CONTAINER, "pkill", "-f", "SparkSubmit"],
        check=False,
    )

    from pipelines.common.lake_metrics import count_parquet_rows

    rows = count_parquet_rows(_STREAM_OUTPUT_PATH)
    if rows < _MIN_STREAM_OUTPUT_ROWS:
        error = (
            f"FIRMS streaming transform produced {rows} rows at {_STREAM_OUTPUT_PATH}; "
            "check recent Bronze FIRMS records and event-time watermark progress"
        )
        logger.log_unit(
            "stream_fire_aoi_1h", status="FAILED", rows=rows,
            details={"path": _STREAM_OUTPUT_PATH, "minimum_rows": _MIN_STREAM_OUTPUT_ROWS,
                     "reason": error},
        )
        logger.finish(status="FAILED", error=error)
        raise RuntimeError(error)

    try:
        report = _reconcile_fire_windows()
    except Exception as exc:
        logger.log_unit(
            "stream_fire_aoi_1h", status="FAILED", rows=rows,
            details={"path": _STREAM_OUTPUT_PATH, "reconciliation_error": str(exc)},
        )
        logger.finish(status="FAILED", error=str(exc))
        raise
    logger.log_unit(
        "stream_fire_aoi_1h", status="SUCCESS", rows=rows,
        details={"path": _STREAM_OUTPUT_PATH, "gold_path": _GOLD_KPI_PATH,
                 "reconciliation": report,
                 "latency_note": "FIRMS availability is typically delayed by hours"},
    )


def _streaming_finish(**context) -> None:
    logger = _logger(context)
    window = context["ti"].xcom_pull(task_ids="fire_replay_produce", key="replay_window")
    if not window:
        error = "successful streaming run has no replay window"
        logger.finish(status="FAILED", error=error)
        raise RuntimeError(error)
    try:
        record_successful_window(
            "streaming", "fire_replay_produce", window["start"], window["end"],
            run_id=context["run_id"],
        )
    except Exception as exc:
        logger.finish(status="FAILED", error=str(exc))
        raise
    logger.finish(status="SUCCESS")


def build_dag() -> Any | None:
    if not _AIRFLOW:
        return None

    dag = DAG(
        dag_id="platform_streaming_pipeline",
        description="Manual FIRMS Bronze replay -> Kafka validation -> hourly AOI stream and Gold reconciliation",
        default_args=DEFAULT_ARGS,
        schedule=None,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        max_active_runs=1,
        tags=["pipeline", "streaming", "earth-observation"],
    )

    with dag:
        start = PythonOperator(task_id="streaming_start", python_callable=_streaming_start)
        ensure_topics = PythonOperator(task_id="ensure_topics", python_callable=_ensure_topics)
        clear_sink = PythonOperator(task_id="clear_stale_sink", python_callable=_clear_stale_sink)
        clear_checkpoint = BashOperator(
            task_id="clear_checkpoint",
            bash_command=_in_spark("rm -rf /tmp/spark-checkpoints/stream_fire_aoi_1h"),
        )
        start_stream = BashOperator(
            task_id="start_spark_streaming",
            bash_command=(
                f"docker exec -u root -d -w {_WORKDIR} {SPARK_CONTAINER} bash -lc "
                + shlex.quote(f"{_STREAM_SUBMIT} transformation/scripts/run_stream.py > /tmp/run_stream.log 2>&1")
                + f" && for _ in $(seq 1 {_STREAM_READY_TIMEOUT_SECONDS}); do "
                + f"if docker exec -u root {SPARK_CONTAINER} grep -q 'FIRMS streaming query ready' /tmp/run_stream.log; then exit 0; fi; "
                + "sleep 1; "
                + "done; "
                + f"docker exec -u root {SPARK_CONTAINER} tail -n 80 /tmp/run_stream.log; "
                + "exit 1"
            ),
            retries=0,
        )
        fire_replay = PythonOperator(
            task_id="fire_replay_produce", python_callable=_fire_replay_produce, retries=0,
        )
        raw_ingest = PythonOperator(
            task_id="raw_ingest_consumer", python_callable=_raw_ingest_consumer, retries=0,
        )
        validation = PythonOperator(
            task_id="validation_consumer", python_callable=_validation_consumer, retries=0,
        )
        stream_stage = PythonOperator(
            task_id="stream_fire_aoi_1h", python_callable=_stream_fire_aoi_1h, retries=0,
        )
        finish = PythonOperator(task_id="streaming_finish", python_callable=_streaming_finish)

        (
            start >> ensure_topics >> clear_sink >> clear_checkpoint >> start_stream
            >> fire_replay >> raw_ingest >> validation >> stream_stage >> finish
        )

    return dag


dag = build_dag()
