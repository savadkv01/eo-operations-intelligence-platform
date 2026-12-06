from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ingestion.batch.dags import nasa_power_ingest_dag
from pipelines.common.watermarks import DateWindow


def _capture_ingest(monkeypatch):
    calls = []

    def capture(connector, **kwargs):
        calls.append(kwargs)
        return {"status": "ok"}

    monkeypatch.setattr(nasa_power_ingest_dag, "run_connector_to_bronze", capture)
    return calls


def _stub_window(monkeypatch):
    def resolve(_pipeline, _unit_name, **kwargs):
        context = kwargs["context"]
        conf = getattr(context.get("dag_run"), "conf", None) or {}
        start = date.fromisoformat(conf.get("start", "2026-10-24"))
        end = date.fromisoformat(conf.get("end", "2026-10-31"))
        if start > end:
            raise ValueError(f"window start {start} is after end {end}")
        return DateWindow(start=start, end=end, last_successful_end=None)

    record = Mock()
    monkeypatch.setattr(nasa_power_ingest_dag, "resolve_dag_window", resolve)
    monkeypatch.setattr(nasa_power_ingest_dag, "record_successful_window", record)
    return record


def test_power_dag_uses_default_trailing_window(monkeypatch):
    calls = _capture_ingest(monkeypatch)
    record = _stub_window(monkeypatch)

    result = nasa_power_ingest_dag._ingest(
        "AOI-DXB", 25.1, 55.2, run_id="run-1"
    )

    assert result == {
        "status": "ok", "window_start": "2026-10-24", "window_end": "2026-10-31",
    }
    assert calls[0]["start"] == "20261024"
    assert calls[0]["end"] == "20261031"
    assert calls[0]["aoi_id"] == "AOI-DXB"
    record.assert_called_once_with(
        "ingestion", "POWER:AOI-DXB", date(2026, 10, 24), date(2026, 10, 31),
        run_id="run-1",
    )


def test_power_dag_accepts_historical_backfill_window(monkeypatch):
    calls = _capture_ingest(monkeypatch)
    _stub_window(monkeypatch)

    result = nasa_power_ingest_dag._ingest(
        "AOI-DXB", 25.1, 55.2,
        dag_run=SimpleNamespace(conf={"start": "2024-06-01", "end": "20240630"}),
    )

    assert calls[0]["start"] == "20240601"
    assert calls[0]["end"] == "20240630"
    assert result["window_start"] == "2024-06-01"
    assert result["window_end"] == "2024-06-30"


def test_power_dag_rejects_reversed_window(monkeypatch):
    calls = _capture_ingest(monkeypatch)
    _stub_window(monkeypatch)

    with pytest.raises(ValueError, match="window start .* is after end"):
        nasa_power_ingest_dag._ingest(
            "AOI-DXB", 25.1, 55.2,
            dag_run=SimpleNamespace(conf={"start": "2024-07-01", "end": "2024-06-30"}),
        )

    assert calls == []
