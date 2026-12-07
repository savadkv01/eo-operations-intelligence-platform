"""Regional AOI ingestion (UAE-GULF and INDIA) for on-demand runs and backfills.

One plan per region (``settings.climate.region_sources``) keeps request volume
bounded: FIRMS per AOI box (not a national rectangle) with a fixed detection cap,
PM-only OpenAQ with station/page caps, and AOI-scoped GEE statistics. Any cap
that truncates data is returned as ``coverage = capped`` so incomplete coverage
is visible in run metadata instead of silently reading as complete.

Backfill (one-off, operator run inside the Airflow container):

    python -m ingestion.scripts.regional_ingest --region INDIA --days 30

FIRMS-only gap backfill (e.g. after a sensor switch), including extra boxes:

    python -m ingestion.scripts.regional_ingest --region INDIA --only firms \
        --start 2026-11-03 --end 2026-11-13 --extra-firms-area uae_gulf=30,10,60,40

Resumable deep backfill (12 months, newest-first 30-day chunks; completed chunks
are recorded in a state file and skipped on re-run, failed sources are retried):

    python -m ingestion.scripts.regional_ingest --region INDIA \
        --start 2025-11-20 --end 2026-10-13 --chunk-days 30 \
        --sources firms,aod,tropomi,ndvi,ndwi,power,openaq --openaq-resolution hours
"""

from __future__ import annotations

import argparse
import json
import math
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ingestion.batch.ingest_task import run_connector_to_bronze
from ingestion.config.settings import settings

#: OpenAQ per-AOI quota for dense station networks (laptop + rate-limit budget).
#: ``OPENAQ_MAX_PAGES`` is the newest-first request budget per sensor: 6 requests
#: of up to 1000 rows cover a 14-day window of 15-minute data (3-day windows).
OPENAQ_MAX_LOCATIONS = 25
OPENAQ_MONITOR_MAX_LOCATIONS = 100
OPENAQ_LIMIT = 1000
OPENAQ_MAX_PAGES = 6
#: Hourly averages: a 30-day window is <= 720 rows, i.e. one request per window.
OPENAQ_HOURLY_WINDOW_DAYS = 30

#: Backfill-only sources that are not part of the daily regional plan.
BACKFILL_ONLY_SOURCES = ("power",)

#: Result-key prefix -> plan source name (used to retry only failed sources).
_RESULT_PREFIX_SOURCE = {
    "FIRMS": "firms", "OPENAQ": "openaq", "TROPOMI": "tropomi", "MODIS_AOD": "aod",
    "SENTINELHUB_STATS:NDVI": "ndvi", "SENTINELHUB_STATS:NDWI": "ndwi",
    "SENTINELHUB_STATS:EVI": "evi",
    "GFW_4WINGS": "gfw", "POWER": "power",
}


def _run(results: dict[str, Any], key: str, fn: Callable[[], dict[str, Any]],
         *, window: tuple[date, date] | None = None) -> None:
    try:
        result = fn()
        if window is not None:
            result = {**result, "window_start": window[0].isoformat(),
                      "window_end": window[1].isoformat()}
        results[key] = result
    except Exception as exc:  # noqa: BLE001 - one bad source must not abort the region
        results[key] = {"error": str(exc)}


def firms_windows(start: date, end: date, max_days: int = 5) -> list[tuple[str, int]]:
    """Split ``[start, end]`` into FIRMS ``(date, day_range)`` request windows."""
    windows = []
    cursor = start
    while cursor <= end:
        days = min(max_days, (end - cursor).days + 1)
        windows.append((cursor.isoformat(), days))
        cursor += timedelta(days=days)
    return windows


def firms_source_windows(start: date, end: date, *, nrt_start: date | None,
                         nrt_source: str, archive_source: str,
                         max_days: int = 5) -> list[tuple[str, str, int]]:
    """``(source, date, day_range)`` windows; days before ``nrt_start`` use the archive.

    Windows never straddle the NRT/archive boundary, so each request names the
    one product that actually holds those days.
    """
    if nrt_start is None or start >= nrt_start:
        return [(nrt_source, d, n) for d, n in firms_windows(start, end, max_days)]
    if end < nrt_start:
        return [(archive_source, d, n) for d, n in firms_windows(start, end, max_days)]
    return ([(archive_source, d, n) for d, n in
             firms_windows(start, nrt_start - timedelta(days=1), max_days)]
            + [(nrt_source, d, n) for d, n in firms_windows(nrt_start, end, max_days)])


def firms_nrt_start(source: str) -> date | None:
    """First day held by the FIRMS NRT product (``None`` if unknown)."""
    from ingestion.api.nasa_firms import FirmsConnector

    try:
        availability = FirmsConnector().data_availability()
    except Exception:  # noqa: BLE001 - fall back to NRT-only routing
        return None
    window = availability.get(source)
    return date.fromisoformat(window[0]) if window else None


def firms_backfill_aois(region: str) -> tuple[str, ...]:
    """FIRMS request boxes for a historical backfill of ``region``.

    INDIA's daily plan already requests per AOI. UAE-GULF's daily feed uses the
    wide MENA box (ingest_nasa_firms); its backfill requests every UAE-GULF AOI
    box instead, which yields the same AOI attribution at a fraction of the
    volume (no Mediterranean/Levant detections that attribute to no AOI).
    """
    plan = settings.climate.region_sources.get(region, {})
    if plan.get("firms"):
        return tuple(plan["firms"])
    return tuple(sorted(aoi for aoi, owner in settings.climate.aoi_regions.items()
                        if owner == region))


def power_points(region: str) -> dict[str, tuple[float, float]]:
    """AOI centroids (lat, lon) for NASA POWER wind context in ``region``.

    Dust transport needs wind wherever aerosol or ground PM is measured.
    """
    plan = settings.climate.region_sources.get(region, {})
    aois = sorted(set(plan.get("aod", ())) | set(plan.get("openaq", ())))
    points = {}
    for aoi in aois:
        west, south, east, north = settings.climate.bbox(aoi)
        points[aoi] = ((south + north) / 2, (west + east) / 2)
    return points


def ingest_region(region: str, start: date, end: date, *,
                  firms_backfill: bool = False,
                  sources: tuple[str, ...] | None = None,
                  firms_nrt_start_date: date | None = None,
                  openaq_resolution: str = "measurements",
                  aois: tuple[str, ...] | None = None,
                  window_resolver: Callable[[str, int, int, int],
                                             tuple[date, date]] | None = None) -> dict[str, Any]:
    """Land one region's sources for ``[start, end]`` (UTC dates) in Bronze.

    ``firms_backfill=False`` requests the latest ``firms_daily_day_range`` days;
    ``True`` walks ``[start, end]`` in 5-day historical windows,
    routing days before ``firms_nrt_start_date`` to the FIRMS archive product.
    ``sources`` restricts the run to a subset of the plan's source names (and
    may add backfill-only sources such as ``power``); ``aois`` restricts every
    source to those AOIs (to split slow GEE backfills across workers).
    """
    plan = settings.climate.region_sources.get(region)
    if plan is None:
        raise KeyError(f"no source plan for region {region!r}")
    if firms_backfill and sources is not None and "firms" in sources and "firms" not in plan:
        plan = {**plan, "firms": firms_backfill_aois(region)}
    if sources is not None:
        plan = {name: aois for name, aois in plan.items() if name in sources}
    if aois is not None:
        plan = {name: tuple(a for a in plan_aois if a in aois)
                for name, plan_aois in plan.items()}
    climate = settings.climate
    results: dict[str, Any] = {}

    def source_window(unit_name: str, initial_days: int, overlap_days: int,
                      end_lag_days: int = 1) -> tuple[date, date]:
        if window_resolver is not None:
            return window_resolver(unit_name, initial_days, overlap_days, end_lag_days)
        return start, end

    from ingestion.api.nasa_firms import FirmsConnector
    for aoi in plan.get("firms", ()):
        area = climate.firms_area(aoi)
        unit_name = f"FIRMS:{aoi}"
        window = source_window(unit_name, initial_days=2, overlap_days=2, end_lag_days=0)
        use_backfill = firms_backfill or window_resolver is not None
        requests = (firms_source_windows(
            window[0], window[1], nrt_start=firms_nrt_start_date,
            nrt_source=climate.firms_source, archive_source=climate.firms_archive_source)
            if use_backfill else
            [(climate.firms_source, None, climate.firms_daily_day_range)])

        def ingest_firms_area(request_area: str = area,
                              request_windows: list[tuple[str, str | None, int]] = requests
                              ) -> dict[str, Any]:
            landed = [run_connector_to_bronze(
                FirmsConnector(), source=source, area=request_area, days=days,
                date=request_date, max_records=climate.firms_max_records_per_request)
                for source, request_date, days in request_windows]
            return {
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
            }

        _run(results, unit_name, ingest_firms_area,
             window=window if use_backfill else None)

    from ingestion.api.openaq import OpenAqConnector
    hourly = openaq_resolution == "hours"
    window_days = OPENAQ_HOURLY_WINDOW_DAYS if hourly else 3
    for aoi in plan.get("openaq", ()):
        unit_name = f"OPENAQ:{aoi}"
        window = source_window(unit_name, initial_days=14, overlap_days=3)
        max_pages = max(
            OPENAQ_MAX_PAGES,
            math.ceil(((window[1] - window[0]).days + 1) / window_days) + 2,
        )
        _run(results, unit_name, lambda a=aoi, w=window: run_connector_to_bronze(
            OpenAqConnector(), aoi_id=a, pollutants=list(climate.openaq_pm_pollutants),
            date_from=w[0].isoformat(), date_to=w[1].isoformat(),
            limit=OPENAQ_LIMIT, max_pages=max_pages,
            max_locations=(
                OPENAQ_MONITOR_MAX_LOCATIONS
                if a in climate.openaq_monitor_only_aois else OPENAQ_MAX_LOCATIONS
            ),
            window_days=window_days, resolution=openaq_resolution,
            monitors_only=a in climate.openaq_monitor_only_aois), window=window)

    from ingestion.api.gee_s5p import GeeS5pConnector
    for aoi in plan.get("tropomi", ()):
        for product in climate.tropomi_products:
            unit_name = f"TROPOMI:{aoi}:{product}"
            window = source_window(unit_name, initial_days=14, overlap_days=7)
            date_range = f"{window[0].isoformat()}T00:00:00Z/{window[1].isoformat()}T23:59:59Z"
            _run(results, unit_name, lambda a=aoi, p=product, dr=date_range:
                 run_connector_to_bronze(GeeS5pConnector(), aoi_id=a, product=p,
                                          datetime_range=dr), window=window)

    from ingestion.api.gee_aod import GeeAodConnector
    for aoi in plan.get("aod", ()):
        unit_name = f"MODIS_AOD:{aoi}"
        window = source_window(unit_name, initial_days=14, overlap_days=7)
        date_range = f"{window[0].isoformat()}T00:00:00Z/{window[1].isoformat()}T23:59:59Z"
        _run(results, unit_name, lambda a=aoi, dr=date_range: run_connector_to_bronze(
            GeeAodConnector(), aoi_id=a, sensor="MODIS", datetime_range=dr), window=window)

    from ingestion.api.gee_sentinel2 import GeeSentinel2IndexConnector
    for index in ("ndvi", "ndwi", "evi"):
        for aoi in plan.get(index, ()):
            unit_name = f"SENTINELHUB_STATS:{index.upper()}:{aoi}"
            window = source_window(unit_name, initial_days=14, overlap_days=14)
            date_range = f"{window[0].isoformat()}T00:00:00Z/{window[1].isoformat()}T23:59:59Z"
            _run(results, unit_name, lambda a=aoi, i=index, dr=date_range:
                 run_connector_to_bronze(GeeSentinel2IndexConnector(), index=i.upper(),
                                          bbox=climate.bbox(a), datetime_range=dr),
                 window=window)

    from ingestion.api.gfw_4wings import GFW_DATASETS, GfwAreaConnector
    for aoi in plan.get("gfw", ()):
        for dataset in GFW_DATASETS:
            unit_name = f"GFW_4WINGS:{aoi}:{dataset}"
            window = source_window(unit_name, initial_days=climate.gfw_lookback_days,
                                   overlap_days=7)
            if window_resolver is None:
                gfw_start = end - timedelta(
                    days=max(climate.gfw_lookback_days, (end - start).days + 1) - 1)
            else:
                gfw_start = window[0]
            _run(results, unit_name, lambda a=aoi, d=dataset, w=window, gs=gfw_start:
                 run_connector_to_bronze(GfwAreaConnector(), aoi_id=a, dataset=d,
                                          date_from=gs.isoformat(), date_to=w[1].isoformat()),
                 window=window)

    if sources is not None and "power" in sources:
        from ingestion.api.nasa_power import PowerConnector
        for aoi, (lat, lon) in power_points(region).items():
            if aois is not None and aoi not in aois:
                continue
            unit_name = f"POWER:{aoi}"
            window = source_window(unit_name, initial_days=14, overlap_days=7)
            _run(results, unit_name, lambda a=aoi, la=lat, lo=lon, w=window:
                 run_connector_to_bronze(
                     PowerConnector(), latitude=la, longitude=lo, aoi_id=a,
                     start=w[0].strftime("%Y%m%d"), end=w[1].strftime("%Y%m%d")),
                 window=window)
    return results


def backfill_chunks(start: date, end: date, chunk_days: int) -> list[tuple[date, date]]:
    """``[start, end]`` as newest-first ``chunk_days`` chunks (recent history lands first)."""
    if chunk_days < 1:
        raise ValueError("chunk_days must be positive")
    chunks = []
    cursor = end
    while cursor >= start:
        chunk_start = max(start, cursor - timedelta(days=chunk_days - 1))
        chunks.append((chunk_start, cursor))
        cursor = chunk_start - timedelta(days=1)
    return chunks


def _backfill_issue(key: str, value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    if "error" in value:
        return str(value["error"])
    if value.get("coverage") == "capped":
        return "; ".join(value.get("coverage_notes", [])) or "coverage capped"
    if (key.startswith("SENTINELHUB_STATS:EVI:")
            and value.get("records") == 0):
        return "zero EVI records; acquisition coverage not verified"
    return None


def failed_sources(results: dict[str, Any]) -> list[str]:
    """Plan source names with failed or unverified backfill requests."""
    failed = set()
    for key, value in results.items():
        if _backfill_issue(key, value) is not None:
            prefix = next((p for p in sorted(_RESULT_PREFIX_SOURCE, key=len, reverse=True)
                           if key.startswith(p + ":") or key == p), None)
            failed.add(_RESULT_PREFIX_SOURCE.get(prefix, key.split(":", 1)[0].lower()))
    return sorted(failed)


def _write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def run_chunked_backfill(region: str, start: date, end: date, *, chunk_days: int,
                         sources: tuple[str, ...], state_path: Path,
                         openaq_resolution: str = "measurements",
                         aois: tuple[str, ...] | None = None,
                         ingest: Callable[..., dict[str, Any]] = ingest_region,
                         ) -> dict[str, Any]:
    """Resumable backfill: skip completed chunks, retry only the sources that failed.

    Bronze landing is append-only and Silver deduplicates on natural keys, so a
    re-run of a partially failed chunk is safe.
    """
    state: dict[str, Any] = (json.loads(state_path.read_text(encoding="utf-8"))
                             if state_path.is_file() else {})
    chunks_state = state.setdefault("chunks", {})
    state.update({"region": region, "start": start.isoformat(), "end": end.isoformat(),
                  "chunk_days": chunk_days, "sources": list(sources)})
    nrt_start = firms_nrt_start(settings.climate.firms_source) if "firms" in sources else None
    summary = {"completed": 0, "skipped": 0, "partial": 0}
    for chunk_start, chunk_end in backfill_chunks(start, end, chunk_days):
        key = f"{chunk_start.isoformat()}/{chunk_end.isoformat()}"
        previous = chunks_state.get(key)
        if previous and previous.get("status") == "ok":
            summary["skipped"] += 1
            continue
        todo = tuple(previous["failed_sources"]) if previous else sources
        results = ingest(region, chunk_start, chunk_end, firms_backfill=True, sources=todo,
                         firms_nrt_start_date=nrt_start, openaq_resolution=openaq_resolution,
                         **({"aois": aois} if aois is not None else {}))
        failed = failed_sources(results)
        chunks_state[key] = {
            "status": "partial" if failed else "ok",
            "failed_sources": failed,
            "requests": len(results),
            "errors": {
                k: issue[:300]
                for k, v in results.items()
                if (issue := _backfill_issue(k, v)) is not None
            },
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        _write_state(state_path, state)
        summary["partial" if failed else "completed"] += 1
        print(json.dumps({"chunk": key, "status": chunks_state[key]["status"],
                          "failed_sources": failed, "requests": len(results)}), flush=True)
    return {"state_file": str(state_path), **summary}


def backfill_firms(areas: dict[str, str], start: date, end: date) -> dict[str, Any]:
    """FIRMS-only backfill of named request boxes over ``[start, end]`` (5-day windows)."""
    from ingestion.api.nasa_firms import FirmsConnector

    climate = settings.climate
    results: dict[str, Any] = {}
    for name, area in areas.items():
        for window_date, days in firms_windows(start, end):
            _run(results, f"FIRMS:{name}:{window_date}", lambda a=area, d=window_date, n=days:
                 run_connector_to_bronze(
                     FirmsConnector(), source=climate.firms_source, area=a, days=n, date=d,
                     max_records=climate.firms_max_records_per_request))
    return results


def main(argv: list[str] | None = None) -> dict[str, Any]:
    parser = argparse.ArgumentParser(description="Regional AOI ingestion / backfill")
    parser.add_argument("--region", default="INDIA")
    parser.add_argument("--days", type=int, default=30, help="backfill window ending yesterday (UTC)")
    parser.add_argument("--start", help="explicit start date (YYYY-MM-DD); overrides --days")
    parser.add_argument("--end", help="explicit end date (YYYY-MM-DD); default yesterday")
    parser.add_argument("--only", choices=("all", "firms", "gfw"), default="all")
    parser.add_argument("--sources", help="comma-separated plan sources to backfill "
                        "(e.g. aod,ndwi); default: every source in the region plan")
    parser.add_argument("--extra-firms-area", action="append", default=[], metavar="NAME=W,S,E,N",
                        help="additional FIRMS request box (FIRMS-only mode)")
    parser.add_argument("--chunk-days", type=int, default=0,
                        help="resumable newest-first chunks of N days (0 = single run)")
    parser.add_argument("--state-file", help="chunk state JSON (default: "
                        "$REGIONAL_BACKFILL_STATE_DIR/<region>.json)")
    parser.add_argument("--openaq-resolution", choices=("measurements", "hours"),
                        default="measurements")
    parser.add_argument("--aois", help="comma-separated AOI subset (split slow backfills)")
    args = parser.parse_args(argv)
    end = date.fromisoformat(args.end) if args.end else (
        datetime.now(timezone.utc).date() - timedelta(days=1))
    start = date.fromisoformat(args.start) if args.start else end - timedelta(days=args.days - 1)
    if args.only == "firms":
        plan = settings.climate.region_sources.get(args.region, {})
        areas = {aoi: settings.climate.firms_area(aoi) for aoi in plan.get("firms", ())}
        areas.update(dict(item.split("=", 1) for item in args.extra_firms_area))
        return backfill_firms(areas, start, end)
    if args.only == "gfw":
        plan = settings.climate.region_sources.get(args.region, {})
        return ingest_region(args.region, start, end, firms_backfill=False,
                             sources=("gfw",)) if plan.get("gfw") else {}
    sources = tuple(s.strip() for s in args.sources.split(",")) if args.sources else None
    aois = tuple(a.strip() for a in args.aois.split(",")) if args.aois else None
    if args.chunk_days:
        plan = settings.climate.region_sources.get(args.region, {})
        chunk_sources = sources or tuple(plan)
        state_dir = Path(os.environ.get("REGIONAL_BACKFILL_STATE_DIR",
                                        "/opt/airflow/logs/backfill"))
        state_path = (Path(args.state_file) if args.state_file
                      else state_dir / f"{args.region.lower()}.json")
        return run_chunked_backfill(args.region, start, end, chunk_days=args.chunk_days,
                                    sources=chunk_sources, state_path=state_path,
                                    openaq_resolution=args.openaq_resolution, aois=aois)
    nrt_start = firms_nrt_start(settings.climate.firms_source)
    return ingest_region(args.region, start, end, firms_backfill=True, sources=sources,
                         firms_nrt_start_date=nrt_start,
                         openaq_resolution=args.openaq_resolution, aois=aois)


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, default=str))
