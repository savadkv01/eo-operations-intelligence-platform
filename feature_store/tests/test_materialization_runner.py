from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from feature_store.materialize import runner


def test_incremental_refresh_materializes_latest_climate_state_outside_cursor(
    monkeypatch,
):
    source_start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    request_end = datetime(2026, 2, 1, tzinfo=timezone.utc)

    class _Store:
        def __init__(self):
            self.full_refreshes = []
            self.incremental_refreshes = []

        def materialize(self, **kwargs):
            self.full_refreshes.append(kwargs)

        def materialize_incremental(self, **kwargs):
            self.incremental_refreshes.append(kwargs)

    store = _Store()
    monkeypatch.setattr(
        runner,
        "FEATURE_VIEWS",
        [SimpleNamespace(name="air_quality_aoi_daily")],
    )
    monkeypatch.setattr(
        runner,
        "_source_window",
        lambda view_name, readiness_status, *, latest_per_entity: (
            (1, source_start, datetime(2026, 1, 2, tzinfo=timezone.utc))
            if latest_per_entity
            else (0, source_start, source_start)
        ),
    )
    monkeypatch.setenv("FEATURE_STORE_ALLOW_RESTRICTED", "true")
    monkeypatch.setattr(runner, "_record_result", lambda result, **kwargs: result)

    result = runner.materialize_eligible(
        store,
        start_date=source_start,
        end_date=request_end,
        incremental=True,
    )

    assert result[0].status == "restricted"
    assert store.incremental_refreshes == []
    assert store.full_refreshes == [
        {
            "start_date": source_start,
            "end_date": request_end,
            "feature_views": ["air_quality_aoi_daily"],
        }
    ]


def test_source_window_starts_at_oldest_entity_latest_available_event(monkeypatch):
    source_start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    source_end = datetime(2026, 1, 5, tzinfo=timezone.utc)

    class _Connection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def execute(self, statement, params):
            assert "GROUP BY aoi_key" in statement
            assert params == ("restricted",)
            return self

        def fetchone(self):
            return (20, source_start, source_end)

    monkeypatch.setattr(runner, "connect", _Connection)

    count, start, end = runner._source_window(
        "air_quality_aoi_daily",
        "restricted",
        latest_per_entity=True,
    )

    assert count == 20
    assert start == source_start
    assert end == source_end + timedelta(microseconds=1)
