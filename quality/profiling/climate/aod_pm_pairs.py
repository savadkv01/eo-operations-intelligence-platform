"""Descriptive PM/AOD pairing profile; never evaluates the owner-gated threshold.

Inputs are iterable OpenAQ-like PM records and station-buffer AOD Bronze records.
Only AOD rows explicitly marked ``spatial_support="station_buffer"`` are
eligible for a station-ID/UTC-day join. AOI-average AOD is excluded. Matches are
reported as candidates, not certified collocations: unknown historical station
coordinate validity and OpenAQ ``isMonitor`` status remain explicit.

The CLI accepts JSON arrays, single JSON objects, or JSON Lines. Example:

    python -m quality.profiling.climate.aod_pm_pairs --pm pm.jsonl --aod aod.jsonl
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Iterable, Mapping


PROFILE_VERSION = "1.0"
OWNER_GATE_STATUS = "not_evaluated_domain_owner_approval_required"


def build_pair_profile(
    pm_rows: Iterable[Mapping[str, Any]],
    aod_rows: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build descriptive station/day pairing counts, preserving missingness."""
    pm_input = [_unwrap(row) for row in pm_rows]
    aod_input = [_unwrap(row) for row in aod_rows]
    pm_groups: dict[tuple[str, str, str, str, str, str, str | None], dict[str, Any]] = {}
    aod_groups: dict[tuple[str, str, str, str, str, str], dict[str, Any]] = {}
    pm_rejections: defaultdict[str, int] = defaultdict(int)
    aod_rejections: defaultdict[str, int] = defaultdict(int)

    for row in pm_input:
        site = _site(row)
        if site is None:
            pm_rejections["missing_aoi_identity"] += 1
            continue
        station_id = _station_id(row)
        day = _utc_day(row)
        parameter_raw = _parameter(row)
        if station_id is None:
            pm_rejections["missing_station_id"] += 1
            continue
        if day is None:
            pm_rejections["missing_or_ambiguous_timestamp"] += 1
            continue
        if parameter_raw is None:
            pm_rejections["missing_parameter"] += 1
            continue
        parameter = _canonical_pm_parameter(parameter_raw)
        if parameter is None:
            pm_rejections["unsupported_parameter"] += 1
            continue
        key = (
            site, station_id, day, parameter, _pm_units(row),
            _monitor_proxy(row), _source_grade(row),
        )
        group = pm_groups.setdefault(key, {
            "row_count": 0,
            "valid_value_count": 0,
            "missing_value_count": 0,
        })
        group["row_count"] += 1
        if _pm_value(row) is None:
            group["missing_value_count"] += 1
        else:
            group["valid_value_count"] += 1

    for row in aod_input:
        if row.get("spatial_support") != "station_buffer":
            aod_rejections["not_station_buffer_support"] += 1
            continue
        site = _site(row)
        if site is None:
            aod_rejections["missing_aoi_identity"] += 1
            continue
        station_id = _station_id(row)
        day = _utc_day(row)
        if station_id is None:
            aod_rejections["missing_station_id"] += 1
            continue
        if day is None:
            aod_rejections["missing_or_ambiguous_timestamp"] += 1
            continue
        key = (
            site, station_id, day,
            str(row.get("sensor") or "unknown").upper(),
            str(row.get("unit") or "unitless"),
            str(row.get("station_coordinate_validity") or "unknown"),
        )
        group = aod_groups.setdefault(key, {
            "record_count": 0,
            "valid_value_count": 0,
            "missing_value_count": 0,
            "valid_fractions": [],
            "valid_fraction_missing_count": 0,
        })
        group["record_count"] += 1
        value = _aod_value(row)
        status = row.get("aod_observation_status")
        if value is not None and status in (None, "valid"):
            group["valid_value_count"] += 1
        else:
            group["missing_value_count"] += 1
        valid_fraction = _aod_valid_fraction(row)
        if valid_fraction is None:
            group["valid_fraction_missing_count"] += 1
        else:
            group["valid_fractions"].append(valid_fraction)

    aod_by_station_day: defaultdict[tuple[str, str, str], list[tuple[tuple, dict]]] = (
        defaultdict(list)
    )
    for key, group in aod_groups.items():
        site, station_id, day, _, _, _ = key
        aod_by_station_day[(site, station_id, day)].append((key, group))

    result_groups: dict[tuple[str, ...], dict[str, Any]] = {}
    matched_aod_keys: set[tuple] = set()

    def add_profile(
        *,
        site: str,
        day: str,
        grade_proxy: str,
        source_grade: str | None,
        parameter: str,
        pm_units: str,
        aod_sensor: str,
        aod_units: str,
        coordinate_status: str,
        pm_group: dict[str, Any] | None,
        aod_group: dict[str, Any] | None,
        matched: bool,
    ) -> None:
        key = (
            site, day[:7], grade_proxy, source_grade or "not_provided",
            parameter, pm_units, aod_sensor, aod_units, coordinate_status,
        )
        profile = result_groups.setdefault(key, {
            "site": site,
            "month": day[:7],
            "sensor_grade_proxy": grade_proxy,
            "source_sensor_grade_unverified": source_grade,
            "parameter": parameter,
            "pm_units": pm_units,
            "aod_sensor": aod_sensor,
            "aod_units": aod_units,
            "coordinate_validity_status": coordinate_status,
            "pm_measurement_count": 0,
            "pm_valid_value_count": 0,
            "pm_missing_value_count": 0,
            "aod_record_count": 0,
            "aod_valid_value_count": 0,
            "aod_missing_value_count": 0,
            "station_day_overlaps": 0,
            "overlaps_with_valid_aod": 0,
            "overlaps_with_missing_aod": 0,
            "overlaps_without_valid_pm": 0,
            "valid_station_day_pair_count": 0,
            "station_days_without_aod": 0,
            "aod_station_days_without_pm": 0,
            "valid_fraction_values": [],
            "valid_fraction_missing_count": 0,
        })
        if pm_group:
            profile["pm_measurement_count"] += pm_group["row_count"]
            profile["pm_valid_value_count"] += pm_group["valid_value_count"]
            profile["pm_missing_value_count"] += pm_group["missing_value_count"]
        if aod_group:
            profile["aod_record_count"] += aod_group["record_count"]
            profile["aod_valid_value_count"] += aod_group["valid_value_count"]
            profile["aod_missing_value_count"] += aod_group["missing_value_count"]
            profile["valid_fraction_values"].extend(aod_group["valid_fractions"])
            profile["valid_fraction_missing_count"] += (
                aod_group["valid_fraction_missing_count"]
            )
        if matched:
            profile["station_day_overlaps"] += 1
            pm_valid = bool(pm_group and pm_group["valid_value_count"])
            aod_valid = bool(aod_group and aod_group["valid_value_count"])
            if aod_valid:
                profile["overlaps_with_valid_aod"] += 1
            else:
                profile["overlaps_with_missing_aod"] += 1
            if pm_valid and aod_valid:
                profile["valid_station_day_pair_count"] += 1
            if not pm_valid:
                profile["overlaps_without_valid_pm"] += 1
        elif pm_group and not aod_group:
            profile["station_days_without_aod"] += 1
        elif aod_group and not pm_group:
            profile["aod_station_days_without_pm"] += 1

    for pm_key, pm_group in pm_groups.items():
        site, station_id, day, parameter, pm_units, grade_proxy, source_grade = pm_key
        matches = aod_by_station_day.get((site, station_id, day), [])
        if not matches:
            add_profile(
                site=site, day=day, grade_proxy=grade_proxy, source_grade=source_grade,
                parameter=parameter, pm_units=pm_units,
                aod_sensor="no_station_buffer_record", aod_units="unknown",
                coordinate_status="unknown", pm_group=pm_group, aod_group=None,
                matched=False,
            )
            continue
        for aod_key, aod_group in matches:
            _, _, _, sensor, aod_units, coordinate_status = aod_key
            matched_aod_keys.add(aod_key)
            add_profile(
                site=site, day=day, grade_proxy=grade_proxy, source_grade=source_grade,
                parameter=parameter, pm_units=pm_units, aod_sensor=sensor,
                aod_units=aod_units, coordinate_status=coordinate_status,
                pm_group=pm_group, aod_group=aod_group, matched=True,
            )

    for aod_key, aod_group in aod_groups.items():
        if aod_key in matched_aod_keys:
            continue
        site, _, day, sensor, aod_units, coordinate_status = aod_key
        add_profile(
            site=site, day=day, grade_proxy="unknown", source_grade=None,
            parameter="no_matching_pm", pm_units="unknown", aod_sensor=sensor,
            aod_units=aod_units, coordinate_status=coordinate_status,
            pm_group=None, aod_group=aod_group, matched=False,
        )

    profiles = []
    for key in sorted(result_groups):
        profile = result_groups[key]
        fractions = profile.pop("valid_fraction_values")
        profile["aod_valid_fraction_mean"] = (
            round(sum(fractions) / len(fractions), 6) if fractions else None
        )
        profile["aod_valid_fraction_missing_count"] = profile.pop(
            "valid_fraction_missing_count"
        )
        profiles.append(profile)

    return {
        "profile_version": PROFILE_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "pairing_key": ["aoi_id", "station_id", "UTC calendar day"],
        "pairing_semantics": (
            "Descriptive PM2.5/PM10 station-ID/day candidates only. A matching "
            "station ID does not establish historical coordinate validity, "
            "instrument certification, or model eligibility. A valid station-day "
            "pair requires at least one numeric PM value and one valid AOD value."
        ),
        "owner_gate": {
            "status": OWNER_GATE_STATUS,
            "reason": "No owner approval was supplied; proposed thresholds were not evaluated.",
        },
        "input_quality": {
            "pm_input_rows": len(pm_input),
            "aod_input_rows": len(aod_input),
            "pm_rejected_rows": dict(sorted(pm_rejections.items())),
            "aod_rejected_rows": dict(sorted(aod_rejections.items())),
            "pm_station_parameter_grade_groups": len(pm_groups),
            "aod_station_sensor_coordinate_groups": len(aod_groups),
        },
        "profiles": profiles,
    }


def _unwrap(record: Mapping[str, Any]) -> dict[str, Any]:
    payload = record.get("payload")
    if not isinstance(payload, Mapping):
        return dict(record)
    row = dict(payload)
    for key in ("_event_ts", "event_ts"):
        if key not in row and record.get(key) is not None:
            row[key] = record[key]
    return row


def _station_id(row: Mapping[str, Any]) -> str | None:
    value = row.get("station_id", row.get("location_id", row.get("locationId")))
    if value is None or str(value).strip() == "":
        return None
    return str(value)


def _site(row: Mapping[str, Any]) -> str | None:
    value = row.get("aoi_id")
    if value is None or not str(value).strip():
        return None
    return str(value).strip()


def _utc_day(row: Mapping[str, Any]) -> str | None:
    candidates: list[Any] = [
        row.get("stat_date"), row.get("event_ts"), row.get("_event_ts"),
        row.get("datetime_utc"), row.get("datetime"),
    ]
    for key in ("interval", "period", "date"):
        value = row.get(key)
        if isinstance(value, Mapping):
            if key == "interval":
                candidates.append(value.get("from"))
            elif key == "period":
                start = value.get("datetimeFrom")
                candidates.append(start.get("utc") if isinstance(start, Mapping) else start)
            else:
                candidates.append(value.get("utc"))
    for value in candidates:
        if not isinstance(value, str) or not value:
            continue
        if len(value) == 10:
            try:
                return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
            except ValueError:
                continue
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if timestamp.tzinfo is not None:
            return timestamp.astimezone(timezone.utc).date().isoformat()
    return None


def _parameter(row: Mapping[str, Any]) -> str | None:
    value = row.get("parameter", row.get("pollutant_code"))
    if isinstance(value, Mapping):
        value = value.get("name")
    if value is None or not str(value).strip():
        return None
    return str(value).strip().lower()


def _canonical_pm_parameter(value: str) -> str | None:
    return {
        "pm25": "pm25",
        "pm2.5": "pm25",
        "pm 2.5": "pm25",
        "pm10": "pm10",
    }.get(value)


def _pm_units(row: Mapping[str, Any]) -> str:
    parameter = row.get("parameter")
    units = parameter.get("units") if isinstance(parameter, Mapping) else None
    return str(units or row.get("unit") or row.get("units") or "unknown")


def _pm_value(row: Mapping[str, Any]) -> float | None:
    value = row.get("value", row.get("value_std", row.get("pm_value")))
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _monitor_proxy(row: Mapping[str, Any]) -> str:
    value = row.get("is_monitor", row.get("isMonitor"))
    if value is True or (isinstance(value, str) and value.strip().lower() == "true"):
        return "isMonitor_true_proxy"
    if value is False or (isinstance(value, str) and value.strip().lower() == "false"):
        return "isMonitor_false_proxy"
    return "unknown"


def _source_grade(row: Mapping[str, Any]) -> str | None:
    value = row.get("sensor_grade")
    if value is None or not str(value).strip():
        return None
    return str(value).strip().lower()


def _aod_stats(row: Mapping[str, Any]) -> Mapping[str, Any]:
    outputs = row.get("outputs")
    if isinstance(outputs, Mapping):
        index = outputs.get("index")
        if isinstance(index, Mapping):
            bands = index.get("bands")
            if isinstance(bands, Mapping):
                band = bands.get("B0")
                if isinstance(band, Mapping) and isinstance(band.get("stats"), Mapping):
                    return band["stats"]
    return {}


def _aod_value(row: Mapping[str, Any]) -> float | None:
    stats = _aod_stats(row)
    value = row.get("aod_550nm", row.get("aod", stats.get("mean")))
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _aod_valid_fraction(row: Mapping[str, Any]) -> float | None:
    value = row.get("valid_fraction")
    if value is None:
        stats = _aod_stats(row)
        valid = row.get("sample_count", stats.get("sampleCount"))
        missing = row.get("no_data_count", stats.get("noDataCount"))
        try:
            valid_number = float(valid)
            missing_number = float(missing)
        except (TypeError, ValueError):
            return None
        total = valid_number + missing_number
        value = valid_number / total if total > 0 else None
    try:
        fraction = float(value)
    except (TypeError, ValueError):
        return None
    return fraction if 0 <= fraction <= 1 else None


def _load_rows(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8-sig")
    return _decode_rows(text, str(path))


def _decode_rows(text: str, source: str = "input") -> list[dict[str, Any]]:
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError:
        decoded = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{source}:{line_number}: malformed JSON row") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{source}:{line_number}: JSON row must be an object")
            decoded.append(row)
    if isinstance(decoded, list):
        if any(not isinstance(row, dict) for row in decoded):
            raise ValueError(f"{source}: every JSON array row must be an object")
        return decoded
    if isinstance(decoded, dict):
        if "results" not in decoded:
            return [decoded]
        results = decoded["results"]
        if not isinstance(results, list):
            raise ValueError(f"{source}: 'results' must be an array of objects")
        if any(not isinstance(row, dict) for row in results):
            raise ValueError(f"{source}: every 'results' row must be an object")
        return results
    raise ValueError(f"{source}: JSON input must contain objects or object rows")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pm", required=True, type=Path, help="PM JSON or JSONL input")
    parser.add_argument("--aod", required=True, type=Path, help="AOD JSON or JSONL input")
    parser.add_argument("--output", type=Path, help="Write profile JSON here; default stdout")
    args = parser.parse_args(argv)
    profile = build_pair_profile(_load_rows(args.pm), _load_rows(args.aod))
    serialized = json.dumps(profile, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(serialized, encoding="utf-8")
    else:
        print(serialized, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
