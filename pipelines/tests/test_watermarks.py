from __future__ import annotations

import ast
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

from pipelines.common import watermarks


class _Cursor:
    def __init__(self):
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((" ".join(sql.split()), tuple(params or ())))

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def _fake_db(monkeypatch):
    cursor = _Cursor()

    @contextmanager
    def get_connection():
        yield _Connection(cursor)

    monkeypatch.setattr(watermarks, "get_connection", get_connection)
    return cursor


def test_initial_window_uses_source_lookback_and_utc_end_lag(monkeypatch):
    monkeypatch.setattr(watermarks, "last_successful_window_end", lambda *_args: None)

    window = watermarks.resolve_date_window(
        "ingestion", "POWER:AOI-DXB", initial_days=8, overlap_days=7,
        end_lag_days=1, as_of=date(2026, 10, 31),
    )

    assert (window.start, window.end) == (date(2026, 10, 23), date(2026, 10, 30))
    assert window.last_successful_end is None


def test_next_window_repeats_overlap_from_last_successful_window(monkeypatch):
    monkeypatch.setattr(
        watermarks, "last_successful_window_end",
        lambda *_args: date(2026, 10, 28),
    )

    window = watermarks.resolve_date_window(
        "ingestion", "OPENAQ:AOI-DXB", initial_days=14, overlap_days=3,
        end_lag_days=0, as_of=date(2026, 10, 31),
    )

    assert (window.start, window.end) == (date(2026, 10, 26), date(2026, 10, 31))
    assert window.last_successful_end == date(2026, 10, 28)


def test_manual_dates_override_watermark_and_invalid_range_fails(monkeypatch):
    monkeypatch.setattr(
        watermarks, "last_successful_window_end",
        lambda *_args: date(2026, 10, 28),
    )

    window = watermarks.resolve_date_window(
        "streaming", "fire_replay_produce", initial_days=2, overlap_days=3,
        start_override="2026-09-01", end_override="2026-09-07",
    )
    assert (window.start, window.end) == (date(2026, 9, 1), date(2026, 9, 7))

    with pytest.raises(ValueError, match="window start .* is after end"):
        watermarks.resolve_date_window(
            "streaming", "fire_replay_produce", initial_days=2, overlap_days=3,
            start_override="2026-10-10", end_override="2026-10-01",
        )


def test_success_persists_window_and_does_not_regress_watermark(monkeypatch):
    cursor = _fake_db(monkeypatch)

    watermarks.record_successful_window(
        "ingestion", "POWER:AOI-DXB", date(2026, 10, 20), date(2026, 10, 31),
        run_id="run-1",
    )

    sql, params = cursor.statements[0]
    assert "INSERT INTO metadata.pipeline_watermark" in sql
    assert "WHERE EXCLUDED.last_window_end >=" in sql
    assert params == (
        "ingestion", "POWER:AOI-DXB", date(2026, 10, 20), date(2026, 10, 31), "run-1",
    )


def test_unknown_pipeline_is_rejected():
    with pytest.raises(ValueError, match="unknown watermark pipeline"):
        watermarks.resolve_date_window(
            "batch", "POWER:AOI-DXB", initial_days=7, overlap_days=3,
        )


def test_all_data_dags_are_manual_only():
    root = Path(__file__).resolve().parents[2]
    dag_paths = (
        "ingestion/batch/dags/nasa_firms_ingest_dag.py",
        "ingestion/batch/dags/openaq_ingest_dag.py",
        "ingestion/batch/dags/nasa_power_ingest_dag.py",
        "ingestion/batch/dags/tropomi_ingest_dag.py",
        "ingestion/batch/dags/modis_aod_ingest_dag.py",
        "ingestion/batch/dags/gee_sentinel2_ingest_dag.py",
        "transformation/orchestration/dags/transformation_pipeline_dag.py",
        "pipelines/dags/batch_pipeline_dag.py",
        "pipelines/dags/streaming_pipeline_dag.py",
        "pipelines/dags/master_pipeline_dag.py",
        "pipelines/dags/feature_store_materialization_dag.py",
    )

    for relative_path in dag_paths:
        tree = ast.parse((root / relative_path).read_text(encoding="utf-8"))
        dag_calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "DAG"
        ]
        assert dag_calls, f"{relative_path} does not declare a DAG"
        schedule_keywords = {
            keyword.arg: keyword.value
            for keyword in dag_calls[0].keywords
            if keyword.arg in {"schedule", "schedule_interval"}
        }
        assert schedule_keywords, f"{relative_path} does not set a schedule"
        assert any(
            isinstance(value, ast.Constant) and value.value is None
            for value in schedule_keywords.values()
        ), f"{relative_path} is not manual-only"
