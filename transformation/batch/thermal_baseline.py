"""Offline preparation and point-in-time validation of thermal climatologies.

No artifact is loaded or published by the production Gold writer.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from statistics import mean, stdev
from typing import Any


PERIODS = {"LST": (2003, 2022), "SST": (1991, 2020)}
SOURCES = {"LST": "MODIS_LST", "SST": "NOAA_OISST"}
CALENDAR = "366-day-month-day-v1"


def _instant(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError
        return result.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("timestamp must include a UTC offset") from exc


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid ISO observation date") from exc


def climatology_day(value: date) -> int:
    """Map month/day to a leap-year calendar; March 1 is always day 61."""
    return date(2000, value.month, value.day).timetuple().tm_yday


def candidate_sha256(candidate: dict[str, Any]) -> str:
    """Canonical digest to bind an external review to this exact candidate."""
    return hashlib.sha256(json.dumps(
        candidate, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


def prepare_thermal_baseline(
    observations: list[dict[str, Any]], *, aoi_key: str, measure: str,
    version: str, snapshot_id: str, source_cutoff: str,
) -> dict[str, Any]:
    """Prepare an unapproved artifact from a separate, fixed-period snapshot.

    Inputs are one QA-valid AOI-day in degrees Celsius, with a source and the
    time the observation became available. All years must contribute to every
    15-calendar-day window; this is a completeness floor, not scientific QA.
    """
    if measure not in PERIODS or not all(
        isinstance(v, str) and v.strip() for v in (aoi_key, version, snapshot_id)
    ):
        raise ValueError("invalid baseline identity")
    cutoff = _instant(source_cutoff)
    first, last = PERIODS[measure]
    if cutoff < datetime(last + 1, 1, 1, tzinfo=timezone.utc):
        raise ValueError("source cutoff precedes baseline period end")
    bins: list[list[tuple[int, float]]] = [[] for _ in range(366)]
    seen: set[date] = set()
    for row in observations:
        day = _date(row.get("date"))
        if (row.get("aoi_key") != aoi_key or row.get("measure") != measure
                or row.get("source") != SOURCES[measure] or row.get("unit") != "degC"
                or row.get("quality_flag") != "valid" or not first <= day.year <= last):
            raise ValueError("baseline observation identity, quality or period mismatch")
        if day in seen:
            raise ValueError("duplicate baseline AOI-day")
        seen.add(day)
        published = _instant(row.get("available_at"))
        if published < datetime.combine(day + timedelta(days=1), time.min, tzinfo=timezone.utc) or published > cutoff:
            raise ValueError("baseline observation unavailable at source cutoff")
        value = row.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("invalid baseline value")
        center = climatology_day(day) - 1
        for offset in range(-7, 8):
            bins[(center + offset) % 366].append((day.year, float(value)))

    rows = []
    for i, samples in enumerate(bins, 1):
        years = {year for year, _ in samples}
        if years != set(range(first, last + 1)) or len(samples) < 2:
            raise ValueError(f"incomplete baseline coverage for day {i}")
        values = [value for _, value in samples]
        rows.append({"doy": i, "mean": mean(values), "std": stdev(values),
                     "n_years": len(years), "n_observations": len(values)})
    return {
        "aoi_key": aoi_key, "measure": measure, "version": version,
        "snapshot_id": snapshot_id, "source": SOURCES[measure], "unit": "degC",
        "period_start": f"{first}-01-01", "period_end": f"{last}-12-31",
        "source_cutoff": cutoff.isoformat(), "calendar": CALENDAR,
        "window_days": 7, "rows": rows,
    }


def validate_thermal_baselines(artifacts: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Require a reviewed, content-bound, complete artifact per AOI and measure."""
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for artifact in artifacts:
        candidate = artifact.get("candidate")
        review = artifact.get("review")
        if not isinstance(candidate, dict) or not isinstance(review, dict):
            raise ValueError("thermal baseline requires candidate and review")
        measure = candidate.get("measure")
        if measure not in PERIODS:
            raise ValueError("invalid thermal baseline measure")
        first, last = PERIODS[measure]
        for key in ("aoi_key", "version", "snapshot_id"):
            if not isinstance(candidate.get(key), str) or not candidate[key].strip():
                raise ValueError("invalid baseline identity")
        if (candidate.get("source") != SOURCES[measure] or candidate.get("unit") != "degC"
                or candidate.get("period_start") != f"{first}-01-01"
                or candidate.get("period_end") != f"{last}-12-31"
                or candidate.get("calendar") != CALENDAR or candidate.get("window_days") != 7):
            raise ValueError("invalid baseline specification")
        cutoff = _instant(candidate.get("source_cutoff"))
        reviewed = _instant(review.get("reviewed_at"))
        published = _instant(review.get("published_at"))
        if cutoff < datetime(last + 1, 1, 1, tzinfo=timezone.utc) or not cutoff <= reviewed <= published:
            raise ValueError("invalid baseline publication timeline")
        if not all(isinstance(review.get(k), str) and review[k].strip()
                   for k in ("reviewer", "evidence_ref")):
            raise ValueError("baseline review evidence required")
        if review.get("candidate_sha256") != candidate_sha256(candidate):
            raise ValueError("baseline review digest mismatch")
        rows = candidate.get("rows")
        if not isinstance(rows, list) or len(rows) != 366:
            raise ValueError("baseline must contain all 366 calendar days")
        by_day = {}
        for row in rows:
            doy = row.get("doy")
            if type(doy) is not int or not 1 <= doy <= 366 or doy in by_day:
                raise ValueError("invalid or duplicate baseline day")
            if (type(row.get("n_years")) is not int or row["n_years"] != last - first + 1
                    or type(row.get("n_observations")) is not int
                    or row["n_observations"] < row["n_years"]
                    or any(isinstance(row.get(k), bool) or not isinstance(row.get(k), (int, float))
                           or not math.isfinite(row[k]) for k in ("mean", "std"))
                    or row["std"] < 0):
                raise ValueError("invalid baseline statistics or coverage")
            by_day[doy] = row
        key = (candidate["aoi_key"], measure)
        if key in result:
            raise ValueError("ambiguous baseline versions")
        result[key] = {"candidate": candidate, "review": review, "published_at": published,
                       "by_day": by_day}
    return result


def thermal_baseline_dimension(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten reviewed artifacts to a versioned dimension; does not write data."""
    baselines = validate_thermal_baselines(artifacts)
    result = []
    for baseline in baselines.values():
        candidate, review = baseline["candidate"], baseline["review"]
        for row in candidate["rows"]:
            result.append({
                **row, **{k: candidate[k] for k in (
                    "aoi_key", "measure", "version", "snapshot_id", "source", "unit",
                    "period_start", "period_end", "source_cutoff", "calendar", "window_days",
                )},
                **{k: review[k] for k in (
                    "candidate_sha256", "reviewer", "evidence_ref", "reviewed_at", "published_at",
                )},
            })
    return result


def thermal_anomaly(value: float, day: str, baseline: dict[str, Any]) -> float:
    """Use only a baseline already published at the start of the observation day."""
    observation_day = _date(day)
    candidate = baseline["candidate"]
    if (observation_day <= _date(candidate["period_end"])
            or baseline["published_at"] > datetime.combine(observation_day, time.min, tzinfo=timezone.utc)):
        raise ValueError("thermal baseline is not independent or available at observation time")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("invalid thermal observation")
    return round(value - baseline["by_day"][climatology_day(observation_day)]["mean"], 6)
