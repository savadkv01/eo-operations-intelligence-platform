"""Manually backfill station-buffer AOD into a separate Bronze source."""

from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ingestion.api.gee_aod import GeeAodConnector
from ingestion.api.openaq import OpenAqConnector
from ingestion.common.envelope import build_envelope
from ingestion.common.minio_io import LandingZoneWriter, bronze_key
from ingestion.config.settings import settings

SOURCE = "MODIS_AOD_STATION"
PAGE_SIZE = 100
MAX_LOCATION_PAGES = 100


def fetch_pm_stations(connector: OpenAqConnector, aoi_id: str) -> list[dict[str, Any]]:
    bbox = settings.climate.bbox(aoi_id)
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    headers = {"X-API-Key": connector.api_key} if connector.api_key else {}
    for page in range(1, MAX_LOCATION_PAGES + 1):
        response = connector.http.get_json(
            connector.LOCATIONS_URL,
            params={"bbox": ",".join(map(str, bbox)), "limit": PAGE_SIZE, "page": page},
            headers=headers,
        )
        if not isinstance(response, dict) or not isinstance(response.get("results"), list):
            raise ValueError(f"Invalid OpenAQ locations response for {aoi_id}, page {page}")
        locations = response["results"]
        for station in locations:
            if not isinstance(station, dict):
                raise ValueError("Invalid OpenAQ station metadata")
            if not any((sensor.get("parameter") or {}).get("name") in {"pm25", "pm10"}
                       for sensor in station.get("sensors", [])):
                continue
            station_id = station.get("id")
            if station_id is None or str(station_id) in seen:
                raise ValueError(f"Missing or duplicate OpenAQ station ID in {aoi_id}")
            seen.add(str(station_id))
            selected.append({
                **station,
                "station_coordinate_source": "OpenAQ current location metadata",
                "monitor_status_source": "OpenAQ current location metadata",
            })
        if len(locations) < PAGE_SIZE:
            if not selected:
                raise ValueError(f"No PM stations returned for {aoi_id}")
            GeeAodConnector._normalize_station_metadata(selected, bbox)
            return selected
    raise ValueError(f"OpenAQ locations pagination exceeded {MAX_LOCATION_PAGES} pages")


def backfill(
    *, aoi_id: str, start: date, end: date, run_id: str,
    writer: LandingZoneWriter, openaq: OpenAqConnector, aod: GeeAodConnector,
    chunk_days: int = 7,
) -> None:
    if start > end or not 1 <= chunk_days <= 31:
        raise ValueError("Invalid backfill interval or chunk size")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("run_id must contain only letters, digits, underscores or hyphens")
    bbox = settings.climate.bbox(aoi_id)
    snapshot_key = f"{SOURCE}_META/{run_id}/{aoi_id}.json"
    from botocore.exceptions import ClientError
    try:
        response = writer.client.get_object(Bucket=writer.bucket, Key=snapshot_key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in {"NoSuchKey", "404", "NotFound"}:
            raise
        stations = fetch_pm_stations(openaq, aoi_id)
        snapshot = {
            "aoi_id": aoi_id,
            "stations": stations,
            "ingest_date": datetime.now(timezone.utc).date().isoformat(),
        }
        writer.write_raw_object(snapshot_key, json.dumps(snapshot).encode("utf-8"),
                                content_type="application/json")
    else:
        snapshot = json.loads(response["Body"].read())
        if snapshot.get("aoi_id") != aoi_id or not isinstance(snapshot.get("stations"), list):
            raise ValueError("Invalid persisted station metadata snapshot")
        stations = snapshot["stations"]
        if not stations:
            raise ValueError("Persisted station metadata snapshot is empty")
        GeeAodConnector._normalize_station_metadata(stations, bbox)

    ingest_date = date.fromisoformat(snapshot["ingest_date"]).isoformat()
    cursor = start
    while cursor <= end:
        last = min(end, cursor + timedelta(days=chunk_days - 1))
        part = f"{aoi_id}_{cursor.isoformat()}_{last.isoformat()}"
        key = bronze_key(SOURCE, run_id, part, ingest_date=ingest_date)
        try:
            existing = writer.client.get_object(Bucket=writer.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in {"NoSuchKey", "404", "NotFound"}:
                raise
        else:
            existing["Body"].close()
            print(json.dumps({"aoi": aoi_id, "start": cursor.isoformat(),
                              "end": last.isoformat(), "status": "already_landed",
                              "key": key}), flush=True)
            cursor = last + timedelta(days=1)
            continue
        records, fmt = aod.fetch_station_buffers(
            stations=stations, aoi_id=aoi_id, bbox=bbox,
            datetime_range=f"{cursor.isoformat()}/{last.isoformat()}",
        )
        expected = len(stations) * ((last - cursor).days + 1)
        if len(records) != expected or any(
            row.get("aod_observation_status") in {"missing_reduction_result", "missing_summary"}
            for row in records
        ):
            raise ValueError(f"Incomplete station-buffer result for {aoi_id} {cursor}..{last}")
        envelopes = [
            build_envelope(source=SOURCE, payload=row, batch_id=run_id, fmt=fmt,
                           event_ts=row["interval"]["from"])
            for row in records
        ]
        data = "".join(envelope.to_json() + "\n" for envelope in envelopes).encode("utf-8")
        writer.write_raw_object(key, data, content_type="application/x-ndjson")
        print(json.dumps({"aoi": aoi_id, "start": cursor.isoformat(),
                          "end": last.isoformat(), "status": "landed",
                          "station_count": len(stations), "records": len(records),
                          "key": key}), flush=True)
        cursor = last + timedelta(days=1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aoi", required=True)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--chunk-days", type=int, default=7)
    args = parser.parse_args()
    backfill(aoi_id=args.aoi, start=args.start, end=args.end, run_id=args.run_id,
             writer=LandingZoneWriter(), openaq=OpenAqConnector(), aod=GeeAodConnector(),
             chunk_days=args.chunk_days)


if __name__ == "__main__":
    main()
