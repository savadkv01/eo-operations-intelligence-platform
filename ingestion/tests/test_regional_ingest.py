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
               "OPENAQ:IN-MUM": {"error": "429"}, "FIRMS:IN-THAR:2026-01-01": {"rows": 2}}
    assert failed_sources(results) == ["ndwi", "openaq"]
def test_firms_backfill_boxes_use_plan_or_every_region_aoi():
    assert regional_ingest.firms_backfill_aois("INDIA") == settings.climate.region_sources["INDIA"]["firms"]
    uae = regional_ingest.firms_backfill_aois("UAE-GULF")
    assert "AOI-IRAQ" in uae and all(settings.climate.aoi_regions[a] == "UAE-GULF" for a in uae)
