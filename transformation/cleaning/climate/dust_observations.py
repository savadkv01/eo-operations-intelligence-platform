"""Positive-only labels from independent IEM METAR surface observations."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from math import isfinite
from typing import Any

from ingestion.common.metar_weather import DUST_WEATHER_CODES


@dataclass(frozen=True)
class DustObservationPolicy:
    """Versioned candidate-positive rule; negative-label completeness is unapproved."""

    min_dust_reports: int = 1
    visibility_threshold_km: float = 5.0
    version: str = "iem-metar-positive-only-v1"

    def __post_init__(self) -> None:
        if (
            isinstance(self.min_dust_reports, bool)
            or not isinstance(self.min_dust_reports, int)
            or self.min_dust_reports < 1
        ):
            raise ValueError("min_dust_reports must be an integer of at least one")
        if isinstance(self.visibility_threshold_km, bool) or not isinstance(
            self.visibility_threshold_km, (int, float)
        ):
            raise ValueError("visibility_threshold_km must be numeric")
        if not isfinite(self.visibility_threshold_km) or self.visibility_threshold_km <= 0:
            raise ValueError("visibility_threshold_km must be finite and positive")
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("version must not be empty")

    @property
    def label_version(self) -> str:
        return (
            f"{self.version}:n={self.min_dust_reports}:"
            f"visibility_km={self.visibility_threshold_km:g}:positive-only"
        )


def _canonical_event_timestamp(value: Any) -> str | None:
    try:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        return None
    return timestamp.astimezone(timezone.utc).isoformat()


def _observation_date(row: dict[str, Any], event_ts: str) -> str | None:
    event_day = datetime.fromisoformat(event_ts).date().isoformat()
    value = row.get("stat_date")
    if value is None:
        return None
    try:
        stat_day = date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return None
    if stat_day != str(value):
        return None
    if stat_day != event_day:
        raise ValueError("Silver stat_date must match the UTC event_ts date")
    return stat_day


def _visibility_km(row: dict[str, Any]) -> float | None:
    value = row.get("visibility_km")
    try:
        visibility = float(value)
    except (TypeError, ValueError):
        return None
    if not isfinite(visibility) or visibility < 0:
        return None
    return visibility


def _dust_codes(row: dict[str, Any]) -> set[str] | None:
    value = row.get("dust_codes")
    if value is None:
        return None
    if isinstance(value, str):
        values = value.split()
    else:
        values = value
    try:
        return {str(code).strip().upper().lstrip("+-") for code in values} & DUST_WEATHER_CODES
    except TypeError:
        return set()


def build_dust_observation_daily(
    silver_surface_obs: list[dict[str, Any]],
    *,
    policy: DustObservationPolicy = DustObservationPolicy(),
) -> list[dict[str, Any]]:
    """Aggregate canonical Silver METAR rows without inferring negative days.

    A daily row is emitted only for an AOI/day represented by input observations.
    Rows without a qualifying dust-code/visibility report remain ``unknown``;
    no observation-completeness or owner-approved negative-label policy exists.
    """
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    seen: dict[tuple[str, str], tuple[str, str | None, float | None, frozenset[str] | None]] = {}

    for row in silver_surface_obs:
        station = str(row.get("station") or "").strip().upper()
        event_ts = _canonical_event_timestamp(row.get("event_ts"))
        if not station or event_ts is None:
            raise ValueError(
                "Silver METAR rows require station and timezone-aware event_ts natural-key fields"
            )
        aoi_value = row.get("aoi_id")
        if not isinstance(aoi_value, str) or not aoi_value.strip():
            raise ValueError("Silver METAR rows require a non-empty aoi_id")
        aoi = aoi_value.strip()
        day = _observation_date(row, event_ts)
        if day is None:
            raise ValueError("Silver METAR rows require a valid stat_date matching UTC event_ts")

        visibility = _visibility_km(row)
        codes = _dust_codes(row)
        natural_key = (station, event_ts)
        signature = (aoi, day, visibility, frozenset(codes) if codes is not None else None)
        previous = seen.get(natural_key)
        if previous is not None:
            if previous != signature:
                raise ValueError(f"Conflicting duplicate METAR natural key: {natural_key}")
            continue
        seen[natural_key] = signature
        grouped[(aoi, day)].append({
            "station": station,
            "visibility_km": visibility,
            "dust_codes": codes,
        })

    output: list[dict[str, Any]] = []
    for (aoi, day), rows in sorted(grouped.items()):
        qualifying = [
            row for row in rows
            if row["dust_codes"]
            and row["visibility_km"] is not None
            and row["visibility_km"] <= policy.visibility_threshold_km
        ]
        positive = len(qualifying) >= policy.min_dust_reports
        measured_visibility = [
            row["visibility_km"] for row in rows if row["visibility_km"] is not None
        ]
        output.append({
            "aoi_key": aoi,
            "date_key": day,
            "station_count": len({row["station"] for row in rows}),
            "report_count": len(rows),
            "dust_report_count": len(qualifying),
            "min_visibility_km": min(measured_visibility) if measured_visibility else None,
            "dust_observed": True if positive else None,
            "label_status": "positive" if positive else "unknown",
            "label_source": "IEM_METAR",
            "label_version": policy.label_version,
            "label_approval_status": "unapproved",
            "label_gate_status": "blocked",
        })
    return output
