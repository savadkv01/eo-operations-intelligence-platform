"""Coverage-aware quality and drift contracts for the Phase 13b climate views.

A naive whole-table null rate conflates two different things (ADR-FS-13b-04):

* **structural absence** - an AOI has no instrument for a field (UAE Abu Dhabi
  has no PM2.5 monitor on OpenAQ, only Dubai/NEM do); the feature is simply not
  applicable there and must be served as null with that reason disclosed;
* **degradation** - an AOI that does report a field stops reporting it.

The contract therefore measures null rates only over *applicable* AOI-days
(AOIs that reported the field at least once in the synced history), over the
most recent ``window_days`` (the gate cares about the current state, not a
sensor outage eleven months ago). ``required`` fields fail the sync when
degraded or unavailable; ``optional`` fields only warn.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from feature_store.quality.drift import drift_status, population_stability_index
from feature_store.quality.validation import validate_numeric_bounds, validate_rows

_US_EPA_BANDS = {
    "Good", "Moderate", "Unhealthy (sensitive)", "Unhealthy", "Very Unhealthy", "Hazardous",
}
_IN_NAQI_BANDS = {"Good", "Satisfactory", "Moderate", "Poor", "Very Poor", "Severe"}


@dataclass(frozen=True)
class ClimateQualityContract:
    #: field -> max null rate over applicable AOI-days in the window (error).
    required: Mapping[str, float]
    #: field -> max null rate over applicable AOI-days in the window (warning).
    optional: Mapping[str, float] = field(default_factory=dict)
    bounds: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    #: field -> allowed values (``None`` values are always allowed).
    enums: Mapping[str, set[str]] = field(default_factory=dict)
    #: field -> (scope field, {scope value -> allowed values}).
    scoped_enums: Mapping[str, tuple[str, Mapping[str, set[str]]]] = field(default_factory=dict)
    window_days: int = 30


CLIMATE_QUALITY_CONTRACTS: dict[str, ClimateQualityContract] = {
    "air_quality_aoi_daily": ClimateQualityContract(
        required={"pm25_mean": 0.2},
        optional={"pm10_mean": 0.5},
        bounds={
            "pm25_mean": (0.0, 1000.0), "pm25_max": (0.0, 1000.0),
            "pm10_mean": (0.0, 2000.0), "pm10_max": (0.0, 2000.0),
            "aqi_pm25": (0.0, 500.0), "aqi_pm10": (0.0, 500.0),
            "station_count": (0.0, 100000.0),
        },
        enums={"pm_coverage": {"pm25_only", "pm10_only", "pm25_and_pm10"}},
        scoped_enums={
            "aqi_band": ("aqi_standard", {
                "US_EPA_PRE2024": _US_EPA_BANDS,
                "IN_CPCB_NAQI_2014": _IN_NAQI_BANDS,
            }),
        },
    ),
    "trace_gas_column_aoi_daily": ClimateQualityContract(
        required={"no2_column_mean": 0.5},
        optional={"so2_column_mean": 0.6, "co_column_mean": 0.6, "o3_column_mean": 0.6},
        # mol/m2 columns; bounds are physical plausibility, not alert thresholds.
        bounds={
            "no2_column_mean": (-0.001, 0.01), "so2_column_mean": (-0.05, 0.1),
            "co_column_mean": (0.0, 1.0), "o3_column_mean": (0.0, 1.0),
        },
    ),
    "dust_aoi_daily": ClimateQualityContract(
        required={"aod_mean": 0.2, "wind_speed_mean": 0.1, "wind_dir_dominant": 0.1},
        optional={"uv_aerosol_index_mean": 0.5, "dust_fraction": 0.3, "smoke_fraction": 0.3},
        bounds={
            "aod_mean": (0.0, 5.0), "aod_max": (0.0, 5.0),
            "smoke_fraction": (0.0, 1.0), "dust_fraction": (0.0, 1.0),
            "valid_fraction": (0.0, 1.0), "wind_speed_mean": (0.0, 60.0),
            "wind_dir_dominant": (0.0, 360.0), "wind_u_ms": (-60.0, 60.0),
            "wind_v_ms": (-60.0, 60.0), "dust_severity_band": (0.0, 4.0),
        },
        enums={"aerosol_type": {"dust", "smoke", "mixed", "background", "unknown"}},
    ),
    "climate_indicator_aoi_daily": ClimateQualityContract(
        required={"lst_c": 0.2, "lst_anomaly_c": 0.2},
        optional={"sst_c": 0.5, "ndwi_mean": 0.5},
        bounds={
            "lst_c": (-100.0, 100.0), "lst_anomaly_c": (-100.0, 100.0),
            "sst_c": (-5.0, 50.0), "sst_anomaly_c": (-100.0, 100.0),
            "ndvi_mean": (-1.0, 1.0), "evi_mean": (-1.0, 1.0), "ndwi_mean": (-1.0, 1.0),
            "desertification_proxy": (0.0, 1.0), "tree_cover_loss_ha": (0.0, 1_000_000.0),
            "lst_anomaly_band": (-1.0, 3.0),
        },
    ),
    "vegetation_health_aoi_daily": ClimateQualityContract(
        required={"ndvi_mean": 0.2},
        optional={"evi_mean": 0.5},
        bounds={
            "ndvi_mean": (-1.0, 1.0), "ndvi_max": (-1.0, 1.0), "evi_mean": (-1.0, 1.0),
            "valid_pixel_fraction": (0.0, 1.0), "ndvi_health_band": (0.0, 4.0),
        },
    ),
    "wildfire_aoi_daily": ClimateQualityContract(
        required={"detections": 0.0, "persistent_detections": 0.0},
        bounds={
            "detections": (0.0, 1_000_000.0), "persistent_detections": (0.0, 1_000_000.0),
            "mean_frp": (0.0, 20_000.0), "max_frp": (0.0, 20_000.0),
        },
    ),
}


@dataclass
class QualityAssessment:
    view: str
    errors: list[str]
    warnings: list[str]
    metrics: dict[str, Any]

    @property
    def passed(self) -> bool:
        return not self.errors


def _row_date(row: Mapping[str, Any]) -> date:
    value = row.get("date_key") or row.get("feature_date") or row.get("event_timestamp")
    if value is None:
        raise ValueError("Climate quality row is missing date_key, feature_date, and event_timestamp.")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _field_coverage(
    rows: Sequence[Mapping[str, Any]],
    window_rows: Sequence[Mapping[str, Any]],
    field_name: str,
) -> dict[str, Any]:
    applicable = sorted({
        str(row["aoi_key"]) for row in rows if row.get(field_name) is not None
    })
    scoped = [row for row in window_rows if str(row["aoi_key"]) in applicable]
    nulls = sum(row.get(field_name) is None for row in scoped)
    return {
        "applicable_aois": applicable,
        "window_rows": len(scoped),
        "null_rate": (nulls / len(scoped)) if scoped else None,
    }


def assess_climate_quality(
    view_name: str,
    rows: Sequence[Mapping[str, Any]],
) -> QualityAssessment:
    if view_name not in CLIMATE_QUALITY_CONTRACTS:
        raise ValueError(f"No climate quality contract is defined for {view_name!r}.")
    contract = CLIMATE_QUALITY_CONTRACTS[view_name]
    errors = validate_rows(rows, entity_field="aoi_key", critical_fields=())
    warnings: list[str] = []
    metrics: dict[str, Any] = {"row_count": len(rows), "fields": {}}
    if not rows:
        return QualityAssessment(view_name, errors, warnings, metrics)

    latest = max(_row_date(row) for row in rows)
    window_start = latest - timedelta(days=contract.window_days - 1)
    window_rows = [row for row in rows if _row_date(row) >= window_start]
    metrics.update({
        "window_start": window_start.isoformat(),
        "window_end": latest.isoformat(),
        "window_rows": len(window_rows),
        "aois": sorted({str(row["aoi_key"]) for row in rows}),
    })

    for severity, limits in (("required", contract.required), ("optional", contract.optional)):
        for field_name, limit in limits.items():
            coverage = _field_coverage(rows, window_rows, field_name)
            null_rate = coverage["null_rate"]
            if not coverage["applicable_aois"]:
                status = "unavailable"
                message = f"{field_name} is unavailable for every AOI in the synced history"
            elif null_rate is None:
                status = "no_recent_rows"
                message = (f"{field_name} has no rows in the {contract.window_days}-day "
                           "gate window for its applicable AOIs")
            elif null_rate > limit:
                status = "degraded"
                message = (f"{field_name} null rate {null_rate:.4f} over applicable AOIs "
                           f"exceeds {limit:.4f}")
            else:
                status = "available"
                message = ""
            metrics["fields"][field_name] = {
                **coverage, "limit": limit, "severity": severity, "status": status,
            }
            if message:
                (errors if severity == "required" else warnings).append(message)

    errors.extend(validate_numeric_bounds(rows, contract.bounds))
    for field_name, allowed in contract.enums.items():
        bad = sorted({str(row[field_name]) for row in rows
                      if row.get(field_name) is not None and row[field_name] not in allowed})
        if bad:
            errors.append(f"{field_name} has values outside the contract: {bad}")
    for field_name, (scope_field, allowed_by_scope) in contract.scoped_enums.items():
        bad = sorted({
            f"{row.get(scope_field)}:{row[field_name]}"
            for row in rows
            if row.get(field_name) is not None
            and row[field_name] not in allowed_by_scope.get(row.get(scope_field), set())
        })
        if bad:
            errors.append(f"{field_name} has values outside its {scope_field} scale: {bad}")
    return QualityAssessment(view_name, errors, warnings, metrics)


def validate_climate_feature_rows(
    view_name: str,
    rows: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Blocking errors only (kept for callers that need a plain error list)."""
    return assess_climate_quality(view_name, rows).errors


def _skewness(values: Sequence[float]) -> float:
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    if variance == 0:
        return 0.0
    standard_deviation = math.sqrt(variance)
    third_moment = sum((value - mean) ** 3 for value in values) / len(values)
    return third_moment / standard_deviation**3


def climate_distribution_report(
    expected: Mapping[str, Sequence[float]],
    actual: Mapping[str, Sequence[float]],
    *,
    psi_warning_threshold: float = 0.2,
    skew_delta_warning_threshold: float = 1.0,
) -> dict[str, dict[str, float | str]]:
    if expected.keys() != actual.keys():
        raise ValueError("Expected and actual drift samples must have the same features.")
    if skew_delta_warning_threshold <= 0:
        raise ValueError("skew_delta_warning_threshold must be positive.")

    report: dict[str, dict[str, float | str]] = {}
    for feature in sorted(expected):
        baseline = expected[feature]
        current = actual[feature]
        psi = population_stability_index(baseline, current)
        skew_delta = _skewness(current) - _skewness(baseline)
        report[feature] = {
            "psi": psi,
            "psi_status": drift_status(psi, warning_threshold=psi_warning_threshold),
            "skew_delta": skew_delta,
            "skew_status": (
                "warn"
                if abs(skew_delta) >= skew_delta_warning_threshold
                else "pass"
            ),
        }
    return report


def _numeric(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def climate_drift_report(
    view_name: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    window_days: int = 30,
    baseline: str = "previous_window",
    min_samples: int = 20,
) -> dict[str, Any]:
    """PSI + skew drift of the contract's numeric features, current vs baseline window.

    ``previous_window`` compares the latest ``window_days`` with the
    ``window_days`` before them (short-term drift). ``seasonal`` compares with
    the same calendar window one year earlier, which is the right baseline for
    seasonal signals (dust season, stubble burning, monsoon NDVI) once a full
    year plus one window of history exists; otherwise it reports
    ``insufficient_history`` instead of a misleading score.
    """
    if baseline not in {"previous_window", "seasonal"}:
        raise ValueError("baseline must be 'previous_window' or 'seasonal'.")
    contract = CLIMATE_QUALITY_CONTRACTS[view_name]
    features = sorted({*contract.required, *contract.optional, *contract.bounds})
    if not rows:
        return {"view": view_name, "baseline": baseline, "status": "no_data", "features": {}}
    latest = max(_row_date(row) for row in rows)
    current_start = latest - timedelta(days=window_days - 1)
    if baseline == "previous_window":
        base_end = current_start - timedelta(days=1)
    else:
        base_end = latest - timedelta(days=365)
    base_start = base_end - timedelta(days=window_days - 1)
    earliest = min(_row_date(row) for row in rows)

    def _sample(start: date, end: date, name: str) -> list[float]:
        return [value for row in rows if start <= _row_date(row) <= end
                if (value := _numeric(row.get(name))) is not None]

    result: dict[str, Any] = {
        "view": view_name,
        "baseline": baseline,
        "current_window": [current_start.isoformat(), latest.isoformat()],
        "baseline_window": [base_start.isoformat(), base_end.isoformat()],
        "features": {},
    }
    if earliest > base_start:
        result["status"] = "insufficient_history"
        return result
    warned = False
    for name in features:
        expected = _sample(base_start, base_end, name)
        actual = _sample(current_start, latest, name)
        if len(expected) < min_samples or len(actual) < min_samples:
            result["features"][name] = {
                "status": "insufficient_data",
                "baseline_n": len(expected), "current_n": len(actual),
            }
            continue
        metrics = climate_distribution_report({name: expected}, {name: actual})[name]
        warned |= "warn" in (metrics["psi_status"], metrics["skew_status"])
        result["features"][name] = {
            **metrics, "status": "warn" if "warn" in (
                metrics["psi_status"], metrics["skew_status"]) else "pass",
            "baseline_n": len(expected), "current_n": len(actual),
        }
    result["status"] = "warn" if warned else "pass"
    return result
