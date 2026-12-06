from __future__ import annotations

import importlib
import sys
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pipelines.common.watermarks import DateWindow


def test_firms_replay_stage_logs_replay_metadata(monkeypatch):
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")
    logger = Mock()
    producer = Mock(return_value=4)
    window = DateWindow(date(2026, 6, 1), date(2026, 6, 3), date(2026, 6, 2))
    record = Mock()
    monkeypatch.setitem(
        sys.modules,
        "ingestion.streaming.producers.api_bridge_producer",
        SimpleNamespace(run=producer),
    )
    monkeypatch.setattr(dag, "_logger", lambda _context: logger)
    monkeypatch.setattr(dag, "resolve_date_window", Mock(return_value=window))
    monkeypatch.setattr(dag, "record_successful_window", record)
    ti = Mock()

    sent = dag._fire_replay_produce(
        run_id="run-1", dag_run=SimpleNamespace(conf={}), ti=ti,
    )

    assert sent == 4
    producer.assert_called_once_with(
        source="firms", mode="replay",
        replay_start_date=window.start, replay_end_date=window.end,
    )
    record.assert_not_called()
    ti.xcom_push.assert_called_once_with(
        key="replay_window", value={"start": "2026-06-01", "end": "2026-06-03"},
    )
    assert logger.log_unit.call_args.args[0] == "fire_replay_produce"
    details = logger.log_unit.call_args.kwargs["details"]
    assert details["replay_start_date"] == "2026-06-01"
    assert details["replay_end_date"] == "2026-06-03"
    assert details["event_timestamps_preserved"] is True


def test_streaming_watermark_advances_only_at_successful_pipeline_finish(monkeypatch):
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")
    logger = Mock()
    record = Mock()
    ti = Mock()
    ti.xcom_pull.return_value = {"start": "2026-06-01", "end": "2026-06-03"}
    monkeypatch.setattr(dag, "_logger", lambda _context: logger)
    monkeypatch.setattr(dag, "record_successful_window", record)

    dag._streaming_finish(run_id="run-1", ti=ti)

    ti.xcom_pull.assert_called_once_with(
        task_ids="fire_replay_produce", key="replay_window",
    )
    record.assert_called_once_with(
        "streaming", "fire_replay_produce", "2026-06-01", "2026-06-03",
        run_id="run-1",
    )
    logger.finish.assert_called_once_with(status="SUCCESS")


def test_raw_ingest_stage_bounds_consumer_to_replay_count(monkeypatch):
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")
    logger = Mock()
    consume = Mock(return_value=205)
    monkeypatch.setitem(
        sys.modules,
        "ingestion.streaming.consumers.raw_ingest_consumer",
        SimpleNamespace(run=consume),
    )
    monkeypatch.setattr(dag, "_logger", lambda _context: logger)
    context = {"run_id": "run-1", "ti": SimpleNamespace(
        xcom_pull=lambda task_ids: 205 if task_ids == "fire_replay_produce" else None,
    )}

    assert dag._raw_ingest_consumer(**context) == 205

    consume.assert_called_once_with(
        batch_size=200,
        max_batches=2,
        consumer_timeout_ms=dag._RAW_CONSUMER_IDLE_TIMEOUT_MS,
    )
    assert logger.log_unit.call_args.args[0] == "raw_ingest_consumer"


def test_reconciliation_allows_documented_absolute_and_relative_tolerance():
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")

    report = dag._reconciliation_report(
        {("AOI-DXB", "2026-06-01"): 105, ("AOI-AUH", "2026-06-01"): 4},
        {("AOI-DXB", "2026-06-01"): 100, ("AOI-AUH", "2026-06-01"): 0,
         ("AOI-DXB", "2026-05-01"): 100},
    )

    assert report["matching_aoi_days"] == 2
    assert report["compared_aoi_days"] == 2
    assert report["mismatches"] == []
    assert report["tolerance"] == {"absolute_detections": 5, "relative_to_gold": 0.25}


def test_reconciliation_flags_large_daily_count_differences():
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")

    report = dag._reconciliation_report(
        {("AOI-DXB", "2026-06-01"): 130},
        {("AOI-DXB", "2026-06-01"): 100},
    )

    assert len(report["mismatches"]) == 1
    assert report["mismatches"][0]["absolute_difference"] == 30
    assert report["mismatches"][0]["tolerance"] == 25


def test_reconciliation_checks_missing_stream_rows_for_days_in_replay():
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")

    report = dag._reconciliation_report(
        {("AOI-DXB", "2026-06-01"): 10},
        {("AOI-DXB", "2026-06-01"): 10, ("AOI-AUH", "2026-06-01"): 9},
    )

    assert report["compared_aoi_days"] == 2
    assert report["mismatches"][0]["aoi_key"] == "AOI-AUH"


def test_stream_stage_logs_successful_aoi_reconciliation(monkeypatch):
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")
    logger = Mock()
    monkeypatch.setattr(dag, "_logger", lambda _context: logger)
    monkeypatch.setattr(dag.time, "sleep", Mock())
    monkeypatch.setattr(dag.subprocess, "run", Mock())
    from pipelines.common import lake_metrics

    monkeypatch.setattr(lake_metrics, "count_parquet_rows", lambda _path: 3)
    report = {"matching_aoi_days": 2, "mismatches": []}
    monkeypatch.setattr(dag, "_reconcile_fire_windows", lambda: report)

    dag._stream_fire_aoi_1h(run_id="run-1")

    assert logger.log_unit.call_args.args[0] == "stream_fire_aoi_1h"
    details = logger.log_unit.call_args.kwargs["details"]
    assert details["reconciliation"] == report
    assert "hours" in details["latency_note"]
    logger.finish.assert_not_called()


def test_stream_stage_fails_if_no_completed_event_time_window_exists(monkeypatch):
    dag = importlib.import_module("pipelines.dags.streaming_pipeline_dag")
    logger = Mock()
    monkeypatch.setattr(dag, "_logger", lambda _context: logger)
    monkeypatch.setattr(dag.time, "sleep", Mock())
    monkeypatch.setattr(dag.subprocess, "run", Mock())
    from pipelines.common import lake_metrics

    monkeypatch.setattr(lake_metrics, "count_parquet_rows", lambda _path: 0)
    monkeypatch.setattr(dag, "_reconcile_fire_windows", Mock())

    with pytest.raises(RuntimeError, match="produced 0 rows"):
        dag._stream_fire_aoi_1h(run_id="run-1")

    assert logger.log_unit.call_args.args[0] == "stream_fire_aoi_1h"
    assert logger.log_unit.call_args.kwargs["status"] == "FAILED"
    logger.finish.assert_called_once()
