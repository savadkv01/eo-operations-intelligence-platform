"""Offline unit tests for pipelines.common.run_logger — no real Postgres or
Airflow needed. A fake connection/cursor records every executed statement so
we can assert on SQL shape + params without a database."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from pipelines.common import run_logger as rl


class _FakeCursor:
    def __init__(self, fetch_result=None):
        self.executed: list[tuple[str, tuple]] = []
        self._fetch_result = fetch_result

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), tuple(params) if params else ()))

    def fetchone(self):
        return self._fetch_result

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeConnection:
    def __init__(self, cursor: _FakeCursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def fake_db(monkeypatch):
    cursor = _FakeCursor(fetch_result=(3, 42))  # total_units=3, total_rows=42

    @contextmanager
    def _fake_get_connection():
        yield _FakeConnection(cursor)

    monkeypatch.setattr(rl, "get_connection", _fake_get_connection)
    return cursor


def test_start_inserts_running_header(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123", parent_run_id="batch-1", triggered_by="airflow")
    logger.start()

    sql, params = fake_db.executed[-1]
    assert "INSERT INTO metadata.ingestion_run" in sql
    assert "ON CONFLICT (run_id) DO UPDATE" in sql
    assert params == ("run-123", "batch-1", "airflow")


def test_log_unit_upserts_detail_row(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")
    logger.log_unit("FIRMS", status="SUCCESS", rows=57, duration_seconds=1.5, details={"batch_id": "abc"})

    sql, params = fake_db.executed[-1]
    assert "INSERT INTO metadata.ingestion_run_detail" in sql
    assert "ON CONFLICT (run_id, unit_name) DO UPDATE" in sql
    assert params[0] == "run-123"
    assert params[1] == "FIRMS"
    assert params[2] == "SUCCESS"
    assert params[5] == 57  # rows
    assert json.loads(params[7]) == {"batch_id": "abc"}


def test_log_unit_rejects_invalid_status(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")
    with pytest.raises(AssertionError):
        logger.log_unit("FIRMS", status="WEIRD")


def test_log_unit_rejects_header_only_stage(fake_db):
    logger = rl.StageRunLogger("batch", "run-123")
    with pytest.raises(AssertionError):
        logger.log_unit("x", status="SUCCESS")


def test_finish_aggregates_from_detail_table(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")
    logger.finish(status="SUCCESS")

    # First executed statement (in finish) is the aggregate SELECT.
    select_sql, select_params = fake_db.executed[-2]
    assert "SELECT count(*), COALESCE(sum(rows), 0)" in select_sql
    assert select_params == ("run-123",)

    update_sql, update_params = fake_db.executed[-1]
    assert update_sql.startswith("UPDATE metadata.ingestion_run SET")
    assert "total_units = %s" in update_sql
    assert "total_rows = %s" in update_sql
    assert update_params[-1] == "run-123"


def test_finish_header_only_stage_skips_aggregate(fake_db):
    logger = rl.StageRunLogger("master", "run-1")
    logger.finish(status="SUCCESS", extra_columns={"batch_run_id": "batch-1"})

    update_sql, update_params = fake_db.executed[-1]
    assert update_sql.startswith("UPDATE metadata.master_run SET")
    assert "batch_run_id = %s" in update_sql
    assert "batch-1" in update_params


def test_finish_rejects_invalid_status(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")
    with pytest.raises(AssertionError):
        logger.finish(status="NOPE")


def test_finish_accepts_partial_status(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")
    logger.finish(status="PARTIAL", error="OPENAQ:AOI-AUH")

    update_sql, update_params = fake_db.executed[-1]
    assert "status = %s" in update_sql
    assert update_params[0] == "PARTIAL"


def test_summarize_units_counts_failed_empty_success(fake_db):
    fake_db.executed.clear()
    fake_db._fetch_result = (2, 1, 4)
    logger = rl.StageRunLogger("ingestion", "run-123")

    summary = logger.summarize_units()

    assert summary == {"FAILED": 2, "EMPTY": 1, "SUCCESS": 4}


def test_timed_logs_success_with_rows(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")
    with rl.timed(logger, "FIRMS") as result:
        result["rows"] = 57
        result["batch_id"] = "abc"

    sql, params = fake_db.executed[-1]
    assert "INSERT INTO metadata.ingestion_run_detail" in sql
    assert params[2] == "SUCCESS"
    assert params[5] == 57
    assert json.loads(params[7]) == {"batch_id": "abc"}


def test_timed_logs_failure_and_reraises(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")
    with pytest.raises(RuntimeError):
        with rl.timed(logger, "FIRMS"):
            raise RuntimeError("boom")

    sql, params = fake_db.executed[-1]
    assert "INSERT INTO metadata.ingestion_run_detail" in sql
    assert params[2] == "FAILED"
    assert params[6] == "boom"  # error_message


def test_run_logged_returns_callable_result(fake_db):
    logger = rl.StageRunLogger("ingestion", "run-123")

    def _fn():
        return {"records": 24, "batch_id": "xyz"}

    out = rl.run_logged(logger, "GFW", _fn, rows_key="records")

    assert out == {"records": 24, "batch_id": "xyz"}
    sql, params = fake_db.executed[-1]
    assert params[2] == "SUCCESS"
    assert params[5] == 24


def test_gfw_four_wings_empty_needs_source_specific_evidence():
    from pipelines.dags.batch_pipeline_dag import _classify_empty_unit

    assert _classify_empty_unit("GFW_4WINGS:IN-MUM:fishing_effort") == "empty_unexpected"
    assert _classify_empty_unit("OPENAQ:AOI-AUH") == "empty_source_stale"


def test_ingestion_does_not_advance_incomplete_or_unverified_windows(monkeypatch):
    from ingestion.scripts import run_full_batch_ingest
    from pipelines.dags import batch_pipeline_dag as dag

    window = {"window_start": "2026-11-29", "window_end": "2026-12-05"}
    results = {
        "GFW_4WINGS:IN-MUM:fishing_effort": {**window, "records": 0, "coverage": "complete"},
        "OPENAQ:AOI-AUH": {**window, "records": 0, "coverage": "complete"},
        "OPENAQ:IN-DEL-NCR": {**window, "records": 3, "coverage": "capped"},
        "FIRMS": {**window, "records": 0, "coverage": "complete"},
        "OPENAQ:IN-PB-HR": {**window, "records": 2, "coverage": "complete"},
    }

    class Logger:
        def __init__(self):
            self.units = {}
            self.finished = None
        def start(self):
            pass
        def log_unit(self, name, **kwargs):
            self.units[name] = kwargs
        def finish(self, **kwargs):
            self.finished = kwargs

    logger = Logger()
    advances = []
    monkeypatch.setattr(dag, "_stage_logger", lambda *_args, **_kwargs: logger)
    monkeypatch.setattr(run_full_batch_ingest, "main", lambda **_kwargs: results)
    monkeypatch.setattr(dag, "record_successful_window", lambda *args, **kwargs: advances.append(args[1]))
    dag._run_ingestion(dag_run=type("DagRun", (), {"conf": {}})(), run_id="run")

    assert set(advances) == {"FIRMS", "OPENAQ:IN-PB-HR"}
    assert logger.finished["status"] == "PARTIAL"
    assert logger.units["OPENAQ:IN-DEL-NCR"]["status"] == "PARTIAL"
    assert logger.units["GFW_4WINGS:IN-MUM:fishing_effort"]["details"]["watermark_advanced"] is False
    assert logger.units["OPENAQ:AOI-AUH"]["details"]["watermark_advanced"] is False
