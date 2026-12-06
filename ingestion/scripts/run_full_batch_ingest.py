"""Full-run batch API ingestion driver — lands every configured source in Bronze.

Manual/operator entry point for a full-platform live run (see OPERATIONS.md
§10). It is used by the manual batch DAG and remains available as a one-shot
"ingest everything now" helper for validating the platform end to end.

Run inside the ingestion runner container (needs Kafka+MinIO+internet):
    docker exec ingest-runner python -m ingestion.scripts.run_full_batch_ingest

The driver uses rolling recent windows for latency-sensitive sources
(NASA POWER, OpenAQ, TROPOMI, MODIS/VIIRS AOD). Real-time feeds (FIRMS NRT,
GFW) use live data. Optical scene metadata and indices
use Google Earth Engine.

The Airflow batch DAG supplies persistent per-source watermarks. Running this
module directly uses the bounded defaults and does not advance those watermarks.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from ingestion.batch.ingest_task import run_connector_to_bronze
from ingestion.config.settings import settings


def main(*, window_resolver: Callable[[str, int, int, int],
                                     tuple[date, date]] | None = None) -> dict:
    results: dict[str, dict] = {}

    # Keep manual full runs bounded; sources with publication latency can
    # still return their latest available observations within this window.
    today = datetime.now(timezone.utc).date()
    recent_start = (today - timedelta(days=14)).isoformat()
    recent_end = (today - timedelta(days=1)).isoformat()

    def resolve_window(unit_name: str, initial_days: int, overlap_days: int,
                       end_lag_days: int = 1) -> tuple[date, date]:
        if window_resolver is not None:
            return window_resolver(unit_name, initial_days, overlap_days, end_lag_days)
        return date.fromisoformat(recent_start), date.fromisoformat(recent_end)

    def with_window(result: dict, window: tuple[date, date]) -> dict:
        return {**result, "window_start": window[0].isoformat(),
                "window_end": window[1].isoformat()}

    # --- real-time / anonymous sources (Phase 8) -----------------------------
    from ingestion.api.nasa_power import PowerConnector
    for aoi_id, bbox in settings.climate.aois.items():
        latitude = (bbox[1] + bbox[3]) / 2
        longitude = (bbox[0] + bbox[2]) / 2
        result_key = "POWER" if aoi_id == "AOI-DXB" else f"POWER:{aoi_id}"
        watermark_unit = f"POWER:{aoi_id}"
        window = resolve_window(watermark_unit, initial_days=14, overlap_days=7)
        try:
            result = run_connector_to_bronze(
                PowerConnector(), latitude=latitude, longitude=longitude, aoi_id=aoi_id,
                start=window[0].strftime("%Y%m%d"), end=window[1].strftime("%Y%m%d"),
            )
            results[result_key] = (
                {**with_window(result, window), "watermark_unit": watermark_unit}
                if window_resolver else result
            )
        except Exception as exc:  # noqa: BLE001
            results[result_key] = {"error": str(exc)}

    # --- keyed MVP Earth-observation sources (Phase 8) -----------------------
    # UAE-GULF FIRMS stays one broad request (the regional envelope sits inside it).
    from ingestion.api.nasa_firms import FirmsConnector
    firms_unit = "FIRMS:AREA:MENA"
    try:
        if window_resolver is None:
            results["FIRMS"] = run_connector_to_bronze(
                FirmsConnector(), source=settings.climate.firms_source, area="30,10,60,40",
                days=settings.climate.firms_daily_day_range,
            )
        else:
            from ingestion.scripts.regional_ingest import firms_source_windows, firms_nrt_start

            window = resolve_window(firms_unit, initial_days=2, overlap_days=2, end_lag_days=0)
            requests = firms_source_windows(
                window[0], window[1],
                nrt_start=firms_nrt_start(settings.climate.firms_source),
                nrt_source=settings.climate.firms_source,
                archive_source=settings.climate.firms_archive_source,
            )
            landed = [
                run_connector_to_bronze(
                    FirmsConnector(), source=source, area="30,10,60,40", days=days,
                    date=request_date, max_records=settings.climate.firms_max_records_per_request,
                )
                for source, request_date, days in requests
            ]
            results["FIRMS"] = {
                **with_window({
                    "source": "FIRMS",
                    "records": sum(result.get("records", 0) for result in landed),
                    "keys": [result.get("key") for result in landed if result.get("key")],
                    "batch_ids": [result.get("batch_id") for result in landed
                                  if result.get("batch_id")],
                    "coverage": (
                        "capped" if any(result.get("coverage") == "capped" for result in landed)
                        else "complete"
                    ),
                    "coverage_notes": [note for result in landed
                                       for note in result.get("coverage_notes", [])],
                }, window),
                "watermark_unit": firms_unit,
            }
    except Exception as exc:  # noqa: BLE001
        results["FIRMS"] = {"error": str(exc)}

    from ingestion.api.gfw import GfwConnector
    try:
        results["GFW"] = run_connector_to_bronze(GfwConnector())
    except Exception as exc:  # noqa: BLE001
        results["GFW"] = {"error": str(exc)}

    from ingestion.api.gee_sentinel2 import GeeSentinel2SceneConnector
    scene_unit = "SENTINELHUB:SCENES"
    try:
        window = resolve_window(scene_unit, initial_days=14, overlap_days=14)
        scene_limit = min(1000, max(20, ((window[1] - window[0]).days + 1) * 2))
        result = run_connector_to_bronze(
            GeeSentinel2SceneConnector(), bbox=settings.climate.bbox("AOI-DXB"),
            datetime_range=(
                f"{window[0].isoformat()}T00:00:00Z/{window[1].isoformat()}T23:59:59Z"
            ), limit=scene_limit,
        )
        results["SENTINELHUB"] = (
            {**with_window(result, window), "watermark_unit": scene_unit}
            if window_resolver else result
        )
    except Exception as exc:  # noqa: BLE001
        results["SENTINELHUB"] = {"error": str(exc)}

    # --- climate + regional sources: one per-region plan for UAE-GULF and INDIA
    # (OpenAQ, TROPOMI and MODIS AOD via GEE, Sentinel-2 NDVI/NDWI, GFW 4Wings,
    # and per-AOI FIRMS). Each source unit resolves its own successful watermark.
    from ingestion.scripts.regional_ingest import ingest_region
    regional_options = {}
    if window_resolver is not None:
        from ingestion.scripts.regional_ingest import firms_nrt_start

        regional_options = {
            "firms_backfill": True,
            "firms_nrt_start_date": firms_nrt_start(settings.climate.firms_source),
            "window_resolver": window_resolver,
        }
    for region in settings.climate.region_sources:
        results.update(ingest_region(
            region, date.fromisoformat(recent_start), date.fromisoformat(recent_end),
            **regional_options))

    return results


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, default=str))
