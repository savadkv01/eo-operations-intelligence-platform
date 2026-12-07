"""Conform IEM UTC surface observations without inventing missing weather."""

from __future__ import annotations

from math import isfinite
from typing import Any

from ingestion.common.metar_weather import parse_present_weather
from transformation.cleaning.cleaning_rules import CleanResult, normalize_timestamp, to_float


def clean_surface_obs(record: dict[str, Any]) -> CleanResult:
    station = str(record.get("station") or "").strip().upper()
    event_ts = normalize_timestamp(record.get("valid"))
    raw_visibility = record.get("vsby")
    missing_visibility = raw_visibility is None or str(raw_visibility).strip().upper() in {"", "M"}
    visibility_miles = None if missing_visibility else to_float(raw_visibility)

    reasons = []
    if not station:
        reasons.append("null:station")
    if event_ts is None:
        reasons.append("timestamp:unparseable")
    if not missing_visibility and (
        visibility_miles is None or not isfinite(visibility_miles) or visibility_miles < 0
    ):
        reasons.append("visibility:invalid")
    if reasons or event_ts is None:
        return CleanResult.reject(reasons)

    codes = parse_present_weather(record.get("wxcodes"))
    aoi_id = record.get("aoi_id") or None
    return CleanResult.keep({
        "station": station,
        "event_ts": event_ts,
        "stat_date": event_ts[:10],
        "aoi_id": aoi_id,
        "dust_codes": codes,
        "visibility_km": visibility_miles * 1.609344 if visibility_miles is not None else None,
        "weather_raw": record.get("wxcodes"),
        "visibility_miles_raw": raw_visibility,
        "metar_raw": record.get("metar"),
        "wind_speed_knots_raw": record.get("sknt"),
        "wind_direction_raw": record.get("drct"),
        "quality_flag": "valid" if codes is not None and visibility_miles is not None
                        and aoi_id else "incomplete",
        "source": record.get("_source") or "METAR",
        "_ingest_id": record.get("_ingest_id"),
        "_ingest_ts": record.get("_ingest_ts"),
        "_batch_id": record.get("_batch_id"),
    })
