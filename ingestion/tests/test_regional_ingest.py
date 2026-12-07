import json
from datetime import date

from ingestion.config.settings import settings
from ingestion.scripts import regional_ingest
from ingestion.scripts.regional_ingest import (
    backfill_chunks,
    failed_sources,
    firms_source_windows,
    firms_windows,
    run_chunked_backfill,
)


def test_firms_windows_cover_range_in_api_sized_chunks():
    windows = firms_windows(date(2026, 10, 15), date(2026, 11, 13))
    assert windows[0] == ("2026-10-15", 5)
    assert all(1 <= days <= 5 for _, days in windows)
    assert sum(days for _, days in windows) == 30


def test_every_aoi_has_one_region_and_regional_plans_use_known_aois():
    climate = settings.climate
    assert set(climate.aoi_regions) == set(climate.aois)
    for plan in climate.region_sources.values():
        for aois in plan.values():
            assert set(aois) <= set(climate.aois)


def test_pm_aod_backfill_aois_are_in_regional_plans():
    plans = settings.climate.region_sources
    assert "IN-PB-HR" in plans["INDIA"]["openaq"]
    assert "IN-MUM" in plans["INDIA"]["aod"]
    assert "AOI-NEM" in plans["UAE-GULF"]["aod"]
    assert "IN-PB-HR" in settings.climate.openaq_monitor_only_aois


def test_india_aois_do_not_overlap_uae_gulf_envelope():
    india = [climate_box for aoi, climate_box in settings.climate.aois.items()
             if settings.climate.aoi_regions[aoi] == "INDIA"]
    uae_max_lon = max(box[2] for aoi, box in settings.climate.aois.items()
                      if settings.climate.aoi_regions[aoi] == "UAE-GULF")
    assert min(box[0] for box in india) > uae_max_lon
def test_firms_source_windows_route_pre_nrt_days_to_archive_without_straddling():
    windows = firms_source_windows(date(2026, 7, 28), date(2026, 8, 3),
                                   nrt_start=date(2026, 8, 1),
                                   nrt_source="NRT", archive_source="SP")
    assert windows == [("SP", "2026-07-28", 4), ("NRT", "2026-08-01", 3)]
    assert firms_source_windows(date(2026, 8, 2), date(2026, 8, 3), nrt_start=date(2026, 8, 1),
                                nrt_source="NRT", archive_source="SP")[0][0] == "NRT"
    assert {s for s, _, _ in firms_source_windows(
        date(2026, 7, 1), date(2026, 7, 9), nrt_start=None,
        nrt_source="NRT", archive_source="SP")} == {"NRT"}


def test_backfill_chunks_are_newest_first_and_cover_range():
    chunks = backfill_chunks(date(2026, 1, 1), date(2026, 3, 1), 30)
    assert chunks[0] == (date(2026, 1, 31), date(2026, 3, 1))
    assert chunks[-1][0] == date(2026, 1, 1)
    assert sum((e - s).days + 1 for s, e in chunks) == 60


def test_chunked_backfill_skips_done_chunks_and_retries_only_failed_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(regional_ingest, "firms_nrt_start", lambda source: None)
    calls = []
    attempts = []

    def fake_ingest(region, start, end, **kwargs):
        calls.append((start, kwargs["sources"]))
        attempts.append(start)
        if len(attempts) == 1:
            return {"MODIS_AOD:AOI-DXB": {"error": "timeout"}, "FIRMS:AOI-DXB:x": {"rows": 1}}
        return {"MODIS_AOD:AOI-DXB": {"rows": 3}}

    state = tmp_path / "state.json"
    kwargs = dict(chunk_days=10, sources=("firms", "aod"), state_path=state, ingest=fake_ingest)
    first = run_chunked_backfill("UAE-GULF", date(2026, 1, 1), date(2026, 1, 20), **kwargs)
    assert first["partial"] == 1 and first["completed"] == 1
    calls.clear()
    second = run_chunked_backfill("UAE-GULF", date(2026, 1, 1), date(2026, 1, 20), **kwargs)
    assert second == {"state_file": str(state), "completed": 1, "skipped": 1, "partial": 0}
    assert calls == [(date(2026, 1, 11), ("aod",))]


def test_failed_sources_maps_result_keys_to_plan_sources():
    results = {"SENTINELHUB_STATS:NDWI:IN-ASSAM": {"error": "x"},
               "OPENAQ:IN-MUM": {"coverage": "capped"},
               "FIRMS:IN-THAR:2026-01-01": {"rows": 2}}
    assert failed_sources(results) == ["ndwi", "openaq"]


def test_evi_is_ingested_and_failed_chunks_retry_evi(monkeypatch):
    calls = []
    monkeypatch.setattr(
        regional_ingest, "run_connector_to_bronze",
        lambda connector, **kwargs: calls.append(kwargs) or {"records": 1},
    )
    results = regional_ingest.ingest_region(
        "INDIA", date(2026, 1, 1), date(2026, 1, 2), sources=("evi",)
    )
    assert set(results) == {"SENTINELHUB_STATS:EVI:IN-PB-HR"}
    assert calls[0]["index"] == "EVI"
    assert calls[0]["bbox"] == settings.climate.bbox("IN-PB-HR")
    assert failed_sources({"SENTINELHUB_STATS:EVI:IN-PB-HR": {"error": "failed"}}) == ["evi"]


def test_ingest_region_uses_per_source_window_and_scales_openaq_pages(monkeypatch):
    aoi = next(
        plan["openaq"][0] for plan in settings.climate.region_sources.values()
        if plan.get("openaq")
    )
    region = settings.climate.aoi_regions[aoi]
    captured = []

    def fake_ingest(connector, **kwargs):
        captured.append((connector.source_code, kwargs))
        return {"source": connector.source_code, "records": 1}

    monkeypatch.setattr(regional_ingest, "run_connector_to_bronze", fake_ingest)

    def resolve(unit_name, _initial_days, _overlap_days, _end_lag_days):
        assert unit_name.startswith("OPENAQ:")
        return date(2026, 10, 1), date(2026, 10, 30)

    results = regional_ingest.ingest_region(
        region, date(2026, 10, 1), date(2026, 10, 2),
        sources=("openaq",), window_resolver=resolve,
    )

    openaq_result = results[f"OPENAQ:{aoi}"]
    assert openaq_result["window_start"] == "2026-10-01"
    assert openaq_result["window_end"] == "2026-10-30"
    source, kwargs = next(
        (source, kwargs) for source, kwargs in captured if kwargs.get("aoi_id") == aoi
    )
    assert source == "OPENAQ"
    assert kwargs["date_from"] == "2026-10-01"
    assert kwargs["date_to"] == "2026-10-30"
    assert kwargs["max_pages"] == 12


def test_regional_openaq_backfill_filters_dense_aoi_to_monitors(monkeypatch):
    captured = []

    monkeypatch.setattr(regional_ingest, "run_connector_to_bronze",
                        lambda connector, **kwargs: captured.append(kwargs)
                        or {"source": connector.source_code, "records": 1})
    result = regional_ingest.ingest_region(
        "INDIA", date(2026, 1, 1), date(2026, 1, 30),
        sources=("openaq",), aois=("IN-PB-HR",), openaq_resolution="hours",
    )

    assert result["OPENAQ:IN-PB-HR"]["records"] == 1
    assert captured[0]["monitors_only"] is True
    assert captured[0]["max_locations"] == regional_ingest.OPENAQ_MONITOR_MAX_LOCATIONS
    assert captured[0]["resolution"] == "hours"


def test_chunked_backfill_keeps_capped_sources_incomplete(tmp_path, monkeypatch):
    monkeypatch.setattr(regional_ingest, "firms_nrt_start", lambda _source: None)
    state = tmp_path / "capped.json"

    def fake_ingest(*_args, **_kwargs):
        return {"OPENAQ:IN-PB-HR": {
            "coverage": "capped", "coverage_notes": ["monitor locations were capped"],
        }}

    result = run_chunked_backfill(
        "INDIA", date(2026, 1, 1), date(2026, 1, 30), chunk_days=30,
        sources=("openaq",), state_path=state, ingest=fake_ingest,
    )
    saved = json.loads(state.read_text(encoding="utf-8"))
    chunk = next(iter(saved["chunks"].values()))

    assert result["partial"] == 1
    assert chunk["failed_sources"] == ["openaq"]
    assert "monitor locations were capped" in chunk["errors"]["OPENAQ:IN-PB-HR"]


def test_empty_evi_chunk_remains_unverified_and_is_retried(tmp_path):
    state = tmp_path / "evi.json"
    calls = []

    def fake_ingest(*_args, **kwargs):
        calls.append(kwargs["sources"])
        return {"SENTINELHUB_STATS:EVI:IN-PB-HR": {"records": 0 if len(calls) == 1 else 1}}

    kwargs = dict(chunk_days=30, sources=("evi",), state_path=state, ingest=fake_ingest)
    first = run_chunked_backfill("INDIA", date(2026, 1, 1), date(2026, 1, 30), **kwargs)
    chunk = next(iter(json.loads(state.read_text(encoding="utf-8"))["chunks"].values()))
    assert first["partial"] == 1
    assert chunk["failed_sources"] == ["evi"]
    assert "coverage not verified" in chunk["errors"]["SENTINELHUB_STATS:EVI:IN-PB-HR"]
    second = run_chunked_backfill("INDIA", date(2026, 1, 1), date(2026, 1, 30), **kwargs)
    assert second["completed"] == 1
    assert calls == [("evi",), ("evi",)]


def test_firms_backfill_boxes_use_plan_or_every_region_aoi():
    assert regional_ingest.firms_backfill_aois("INDIA") == settings.climate.region_sources["INDIA"]["firms"]
    uae = regional_ingest.firms_backfill_aois("UAE-GULF")
    assert "AOI-IRAQ" in uae and all(settings.climate.aoi_regions[a] == "UAE-GULF" for a in uae)
