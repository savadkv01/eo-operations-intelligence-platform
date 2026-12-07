"""Synthetic, offline DG-5 baseline and leakage-control tests."""

from copy import deepcopy
from datetime import date, timedelta

import pytest

from transformation.batch.climate_silver_to_gold import gold_climate_indicator_daily
from transformation.batch.gold_lakehouse import build_marts
from transformation.batch.thermal_baseline import (
    candidate_sha256, climatology_day, prepare_thermal_baseline, validate_thermal_baselines,
)

AOI = {"aoi_key": "A", "bbox": [0, 0, 1, 1],
       "polygons": [[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]]}


def _observations():
    day, end = date(2003, 1, 1), date(2022, 12, 31)
    rows = []
    while day <= end:
        rows.append({
            "aoi_key": "A", "date": day.isoformat(), "measure": "LST",
            "source": "MODIS_LST", "quality_flag": "valid", "unit": "degC",
            "available_at": f"{day + timedelta(days=1)}T00:00:00Z",
            "value": 10.0,
        })
        day += timedelta(days=1)
    return rows


def _prepare(rows):
    return prepare_thermal_baseline(
        rows, aoi_key="A", measure="LST", version="v1",
        snapshot_id="synthetic-test-snapshot", source_cutoff="2023-02-01T00:00:00Z",
    )


@pytest.fixture(scope="module")
def candidate():
    return _prepare(_observations())


def _approved(candidate):
    return {
        "candidate": deepcopy(candidate),
        "review": {
            "reviewer": "test reviewer", "evidence_ref": "test-only",
            "candidate_sha256": candidate_sha256(candidate),
            "reviewed_at": "2023-03-01T00:00:00Z",
            "published_at": "2023-04-01T00:00:00Z",
        },
    }


def _observation(day="2024-06-01", value=15.0):
    return {"index_name": "LST", "event_ts": f"{day}T00:00:00Z",
            "bbox": "0,0,1,1", "mean": value, "source_code": "MODIS_LST",
            "quality_flag": "valid", "available_at": f"{date.fromisoformat(day) + timedelta(days=1)}T00:00:00Z"}


def test_366_day_calendar_and_window_wrap():
    assert climatology_day(date(2023, 3, 1)) == climatology_day(date(2024, 3, 1)) == 61
    assert climatology_day(date(2024, 2, 29)) == 60
    rows = _observations()
    # One value each at inclusive and exclusive edges around January 1.
    for row in rows:
        if row["date"] in ("2009-12-25", "2010-01-08"):
            row["value"] = 25.0
        if row["date"] in ("2009-12-24", "2010-01-09"):
            row["value"] = 10000.0
    baseline = _prepare(rows)
    jan1 = baseline["rows"][0]
    assert jan1["n_years"] == 20
    assert jan1["mean"] == pytest.approx(10 + 30 / jan1["n_observations"])
    assert len(baseline["rows"]) == 366
    feb29 = baseline["rows"][59]
    assert feb29["n_years"] == 20


def test_leap_day_window_includes_exact_seven_day_edges():
    rows = _observations()
    for row in rows:
        if row["date"] in ("2020-02-22", "2020-03-07"):
            row["value"] = 25.0
        if row["date"] in ("2020-02-21", "2020-03-08"):
            row["value"] = 10000.0
    feb29 = _prepare(rows)["rows"][59]
    assert feb29["mean"] == pytest.approx(10 + 30 / feb29["n_observations"])


def test_sst_fixed_period_is_independent_of_lst():
    day, end = date(1991, 1, 1), date(2020, 12, 31)
    rows = []
    while day <= end:
        rows.append({"aoi_key": "OCEAN", "date": day.isoformat(), "measure": "SST",
                     "source": "NOAA_OISST", "quality_flag": "valid", "unit": "degC",
                     "available_at": f"{day + timedelta(days=1)}T00:00:00Z", "value": 20.0})
        day += timedelta(days=1)
    baseline = prepare_thermal_baseline(
        rows, aoi_key="OCEAN", measure="SST", version="test",
        snapshot_id="test-only", source_cutoff="2021-01-01T00:00:00Z")
    assert baseline["period_start"] == "1991-01-01"
    assert baseline["period_end"] == "2020-12-31"
    assert baseline["rows"][59]["n_years"] == 30


def test_baseline_requires_fixed_period_complete_unique_and_available_data():
    rows = _observations()
    for bad in (
        rows + [rows[0]],
        rows[365:],
        [{**rows[0], "available_at": "2023-03-01T00:00:00Z"}] + rows[1:],
        [{**rows[0], "quality_flag": "suspect"}] + rows[1:],
        [{**rows[0], "value": float("nan")}] + rows[1:],
        [{**rows[0], "date": "2023-01-01"}] + rows[1:],
    ):
        with pytest.raises(ValueError):
            _prepare(bad)


def test_gold_accepts_reviewed_snapshot_and_persists_identity(candidate):
    artifact = _approved(candidate)
    marts = build_marts(
        {"index": [_observation()]}, [AOI], thermal_baselines=[artifact],
        thermal_as_of={("A", "2024-06-01"): "2024-06-02T00:00:00Z"},
    )
    row = marts["fact_climate_indicator_daily"][0]
    assert row["lst_anomaly_c"] == 5
    assert row["lst_baseline_version"] == "v1"
    assert row["lst_baseline_sha256"] == artifact["review"]["candidate_sha256"]
    assert len(marts["dim_climate_baseline"]) == 366
    assert marts["dim_climate_baseline"][0]["snapshot_id"] == "synthetic-test-snapshot"


def test_default_gold_writer_and_missing_baseline_fail_closed(candidate):
    with pytest.raises(ValueError, match="independent versioned baselines"):
        build_marts({"index": [_observation()]}, [AOI])
    with pytest.raises(ValueError, match="missing thermal baseline"):
        gold_climate_indicator_daily(
            [{**_observation(), "index_name": "SST", "source_code": "NOAA_OISST"}], [AOI],
            thermal_baselines=[_approved(candidate)],
            thermal_as_of={("A", "2024-06-01"): "2024-06-02T00:00:00Z"},
        )


@pytest.mark.parametrize("change", ["unreviewed", "tampered", "duplicate", "incomplete", "timeline"])
def test_review_and_artifact_validation_fail_closed(candidate, change):
    artifact = _approved(candidate)
    artifacts = [artifact]
    if change == "unreviewed":
        artifact["review"]["evidence_ref"] = ""
    elif change == "tampered":
        artifact["candidate"]["rows"][0]["mean"] = 99
    elif change == "duplicate":
        artifacts.append(deepcopy(artifact))
    elif change == "incomplete":
        artifact["candidate"]["rows"].pop()
        artifact["review"]["candidate_sha256"] = candidate_sha256(artifact["candidate"])
    else:
        artifact["review"]["published_at"] = "2023-02-15T00:00:00Z"
    with pytest.raises(ValueError):
        validate_thermal_baselines(artifacts)


@pytest.mark.parametrize("day,available,as_of", [
    ("2022-12-31", "2023-01-01T00:00:00Z", "2023-05-01T00:00:00Z"),
    ("2023-03-31", "2023-04-01T00:00:00Z", "2023-04-02T00:00:00Z"),
    ("2024-06-01", "2024-06-02T12:00:00Z", "2024-06-02T00:00:00Z"),
    ("2024-06-01", "2024-06-01T12:00:00Z", "2024-06-02T00:00:00Z"),
    ("2024-06-01", "2024-06-02T00:00:00Z", "2024-05-31T00:00:00Z"),
])
def test_gold_rejects_temporal_and_publication_leakage(candidate, day, available, as_of):
    with pytest.raises(ValueError):
        gold_climate_indicator_daily(
            [{**_observation(day), "available_at": available}], [AOI],
            thermal_baselines=[_approved(candidate)], thermal_as_of={("A", day): as_of},
        )


@pytest.mark.parametrize("change", [{"source_code": "OTHER"}, {"quality_flag": "suspect"},
                                   {"available_at": None}])
def test_gold_rejects_unverified_thermal_observation(candidate, change):
    with pytest.raises(ValueError):
        gold_climate_indicator_daily(
            [{**_observation(), **change}], [AOI], thermal_baselines=[_approved(candidate)],
            thermal_as_of={("A", "2024-06-01"): "2024-06-02T00:00:00Z"},
        )
